"""一将成名-2011·移动版：徐盛【破军】（yijiang-2011-xusheng-chunhua 票 01）。

牌面（移动版 = 用户资产 `D:\\SGS_HEROS\\一将成名-2011\\徐盛\\技能.txt`，用户 2026-11-20 签）：

    破军：出牌阶段，当你使用【杀】指定一名角色为目标后，你可以将该角色的至多X张牌
        置于其武将牌上（X为该角色的体力值），然后当前回合结束时，其获得武将牌上的牌。

本文件钉三件事：

1. **数据面 / 声明面**：独立移动版表（版本 `yijiang-2011-mobile`、显示名「徐盛移动版」）、
   放置三项声明（公开 / 回合末归还 / 无附加效果）、归还段是标记载体的效果定义、**激活档 =
   标记载体的默认武将档**（mo-realm 票 01 合档；票 91 那行显式 `dispatch_tier = HERO` 已清掉）
   ——与目标自己的回合末技能同面选先后。
2. **放置**：使用【杀】指定目标后 → 询问 → 选 1..X 张（X = **该目标**的体力值）→ 进**目标**的
   武将牌上（区键带目标座位）+ 一枚「破军」标记；判定区不铺进选牌面。
3. **归还**：当前回合结束时整批还回目标手里，标记被移去；`turn_after_end` 的整批兜底不会
   重复归还（区已空）。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sgs.data import (
    Identity,
    RuleConfig,
    hero_placement_decl,
    load_content_pack,
    load_heroes,
)
from sgs.effects import damage_amount, damage_base_amount
from sgs.engine import Engine
from sgs.skills import CATALOG
from sgs.skills.catalog import hero_card_zone_key
from sgs.skills.hero_yijiang_2011 import (
    CHENGONG,
    CHENGONG_ZHICHI,
    POJUN_MARK,
    XUSHENG_POJUN,
    ZHANGCHUNHUA_JUEQING,
    ZHANGCHUNHUA_SHANGSHI,
    _pojun_condition,
    _pojun_return_condition_for,
)
from sgs.skills.active import MINGCE, MINGCE_DRAW, MINGCE_SLASH
from sgs.skills.preactivation import preactivation_for
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    PlayCard,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing
from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
HERO = "xusheng_mobile"
ME = 0
TARGET = 1
SLASH = cards_of_type(PACK, "slash")
DODGE = cards_of_type(PACK, "dodge")
INDULGENCE = cards_of_type(PACK, "indulgence")[0]
"""一张延时锦囊（判定区里的牌——破军**不**该能拿走它）。"""


def _state(*specs: SeatSpec, turn_seat: int = ME, phase: Phase = Phase.PLAY):
    """两座局面：**第一个** ``specs`` 是座位 0（徐盛移动版，**手牌要写在这里**），其余顺延。

    手牌必须经 ``SeatSpec`` 给：手牌同时还在牌堆里的话 ``locate`` 会给出两个来源区
    （``move_card`` 直接拒绝），测试就测不到技能本身了。
    """
    seats = [replace(specs[0], hero=HERO) if specs else SeatSpec(hero=HERO)]
    seats.extend(specs[1:])
    while len(seats) < 2:
        seats.append(SeatSpec())
    used = [card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(first_seat=0),
    )


class _Pojun:
    """应答器：出牌阶段先打出去那张【杀】、能发动【破军】就发动、选牌取给定 id。"""

    def __init__(
        self,
        *,
        picks: tuple[int, ...] = (),
        activate: bool = True,
        slash: int | None = None,
        take_all: bool = False,
    ) -> None:
        self.picks = picks
        self.activate = activate
        self.slash = slash
        self.take_all = take_all
        self.played = False
        self.faces: list[tuple[str, ...]] = []
        self.selections: list[Any] = []

    def respond(self, query):
        if query.kind == "PLAY_PHASE" and self.slash is not None and not self.played:
            self.played = True
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and getattr(card, "card_id", None) == self.slash:
                    return action
        if query.kind == "SKILL_ACTIVATION":
            picks = tuple(
                action.skill_id
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
            self.faces.append(picks)
            if self.activate and XUSHENG_POJUN in picks:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, ActivateSkill)
                    and action.skill_id == XUSHENG_POJUN
                )
        if query.kind == "SELECT_CARDS":
            self.selections.append(query)
            wanted = frozenset(self.picks)
            for action in query.legal_actions:
                if not isinstance(action, SelectCards):
                    continue
                if self.take_all and len(action.picks) == len(query.slots):
                    # 隐藏手牌槽没有牌面：按**槽位数**选满整批（手牌 + 装备区）。
                    return action
                # ``picks`` 是**槽位下标**：可见槽（装备区）带牌面，隐藏槽（别人手牌）不带。
                picked = tuple(
                    int(query.slots[index].card.card_id)
                    for index in action.picks
                    if query.slots[index].card is not None
                )
                if len(picked) == len(action.picks) and frozenset(picked) == wanted:
                    return action
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _play_slash(engine: Engine, slash: int, target: int = TARGET):
    """从出牌阶段发一张【杀】：优先走 ``PlayCard``，没有就退回引擎入口。"""
    del target
    state = engine.state
    engine.start_use(state.card(slash), source=ME, targets=(TARGET,))


def _drive(engine: Engine, stop, *, limit: int = 900) -> Engine:
    for _ in range(limit):
        if stop(engine):
            return engine
        if engine.pending is not None:
            del engine.pending  # 由调用方的应答器处理（见各用例）
            return engine
        engine._step()
        if engine.finished:
            return engine
    raise AssertionError("步数上限内没有到达停止条件")


def _run(engine: Engine, player: _Pojun, stop, *, limit: int = 900) -> Engine:
    """推进引擎到 ``stop(engine)``；每个挂起询问交给 ``player`` 应答。"""
    for _ in range(limit):
        if stop(engine):
            return engine
        if engine.pending is not None:
            engine.submit(player.respond(engine.pending))
            continue
        engine._step()
        if engine.finished:
            return engine
    raise AssertionError("步数上限内没有到达停止条件")


# ---------------------------------------------------------------------------
# 数据面 / 声明面
# ---------------------------------------------------------------------------


def test_xusheng_mobile_is_in_the_mobile_table_with_pojun() -> None:
    hero = load_heroes("yijiang_2011_mobile").by_id(HERO)
    assert hero is not None, "徐盛移动版必须落在 heroes.yijiang_2011_mobile.json"
    assert hero.name == "徐盛移动版"
    assert hero.true_name == "徐盛"
    assert hero.kingdom.value == "wu" and hero.gender.value == "male"
    assert hero.hp_max == 4
    assert hero.version == "yijiang-2011-mobile"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["pojun"]


def test_pojun_declares_placement_and_a_hero_tier_return_segment() -> None:
    definition = CATALOG[XUSHENG_POJUN]
    assert definition.locked is False, "「可以」⇒ 每次问一次是否发动"
    assert definition.places_on_hero_card is True
    assert definition.preactivated is False, "首步读别人手牌（隐藏面）⇒ 不翻预发动"
    assert [hook.timing for hook in definition.hooks] == [
        Timing.USE_AFTER_DESIGNATE_TARGET
    ]
    decl = hero_placement_decl(XUSHENG_POJUN, pack_id=PACK.pack_id)
    assert decl is not None, "放置类技能必须在数据里声明三项"
    assert decl.visibility.value == "public"
    assert decl.return_timing.value == "turn_end"
    assert decl.extra_effect is False, "没有附加流程 ⇒ 引擎的回合末整批兜底也认它"

    back = CATALOG[f"{XUSHENG_POJUN}_return"]
    assert back.carrier.value == "MARKER", "归还段是**标记自身效果**（失效不影响）"
    assert int(back.activation_tier) == 0, (
        "标记载体的**激活档**缺省就是武将档（mo-realm 票 01 合档）⇒ 与目标自己的回合末技能同面"
    )
    assert back.dispatch_tier is None, (
        "不再显式写 dispatch_tier（票 91 那行合档后空转、2026-12-15 清掉；"
        "覆盖位仍留给'载体与它该排的那一档不是一回事'的场合）"
    )
    assert [hook.timing for hook in back.hooks] == [Timing.TURN_END]
    assert back.hooks[0].forced is True, "不问「是否发动」：到点就还"


# ---------------------------------------------------------------------------
# ① 使用【杀】指定目标后 → 扣牌进**目标**的武将牌上
# ---------------------------------------------------------------------------


def test_pojun_moves_the_target_cards_to_its_own_hero_card() -> None:
    equip_armor = cards_of_type(PACK, "eight_diagrams")[0]
    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[1],), equip=(equip_armor,)),
    )
    engine = Engine(state, seed=7)
    player = _Pojun(picks=(equip_armor,), slash=SLASH[0])

    _run(engine, player, lambda e: bool(state.player(TARGET).hero_cards))

    key = hero_card_zone_key(TARGET, XUSHENG_POJUN)
    assert state.hero_zone(TARGET, key) == (equip_armor,), "牌扣在**目标**的武将牌上"
    assert key in state.player(TARGET).hero_cards
    assert state.player(TARGET).hero_cards[key].owner == TARGET, (
        "区的归属 = 回合末的收件人 = 被扣牌的目标"
    )
    markers = [m for m in state.player(TARGET).markers if m.name == POJUN_MARK]
    assert len(markers) == 1, "扣牌同时挂一枚「破军」标记"
    assert markers[0].effect == f"{XUSHENG_POJUN}_return"
    assert markers[0].source_skill_id == XUSHENG_POJUN


def test_pojun_returns_the_cards_at_the_end_of_the_current_turn() -> None:
    equip_armor = cards_of_type(PACK, "eight_diagrams")[0]
    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[1], DODGE[2], DODGE[3]), equip=(equip_armor,)),
    )
    engine = Engine(state, seed=7)
    player = _Pojun(picks=(equip_armor,), slash=SLASH[0])

    _run(engine, player, lambda e: bool(state.player(TARGET).hero_cards))
    key = hero_card_zone_key(TARGET, XUSHENG_POJUN)
    assert state.hero_zone(TARGET, key) == (equip_armor,)

    # 过完座位 0 的整个回合（结束阶段 / 回合末都在里面）。
    _run(engine, player, lambda e: e.state.turn_seat != ME)

    assert state.hero_zone(TARGET, key) == (), "当前回合结束时整批还回去"
    assert equip_armor in state.player(TARGET).hand, "还给的是被扣牌的目标本人"
    assert not [m for m in state.player(TARGET).markers if m.name == POJUN_MARK], (
        "归还之后标记移去"
    )
    returns = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.from_zone == ZoneRef(Zone.HERO, TARGET, key)
        and record.to_zone == ZoneRef(Zone.HAND, TARGET)
    ]
    assert len(returns) == 1, "只有一条整批归还（引擎兜底没有重复归还）"


def test_pojun_cross_zone_batch_is_one_operation_and_one_loss_event() -> None:
    """票 10：目标的一次扣牌（手牌 + 装备区）是**一条操作、一次 MOVE_AFTER**。

    目标有一张手牌 + 一件装备：旧实现按来源区各开一条操作、各派发一次 ``MOVE_AFTER``，
    两条都只有 1 张 ⇒ 第三座位的【弘援】②（"一次性失去至少两张牌"）一次都不问；合并成
    一条操作后，一次失去 2 张 ⇒ ② 只问一次。逐区 ``card_move``、区序与"扣完才挂标记"的
    既有形状同时钉住。
    """
    equip_armor = cards_of_type(PACK, "eight_diagrams")[0]
    hand_card = DODGE[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, identity=Identity.LORD, hand=(SLASH[0], DODGE[0])),
            SeatSpec(identity=Identity.LOYALIST, hand=(hand_card,), equip=(equip_armor,)),
            SeatSpec(hero="mou_zhugejin", identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=deck_excluding(PACK, SLASH[0], DODGE[0], hand_card, equip_armor),
        turn_seat=ME,
        phase=Phase.PLAY,
        rule_config=RuleConfig(first_seat=0, player_count=4),
    )
    engine = Engine(state, seed=7)
    player = _Pojun(slash=SLASH[0], take_all=True)

    _run(
        engine,
        player,
        lambda e: any(m.name == POJUN_MARK for m in state.player(TARGET).markers),
    )

    key = hero_card_zone_key(TARGET, XUSHENG_POJUN)
    assert state.hero_zone(TARGET, key) == (hand_card, equip_armor), (
        "整批落在同一个区：手牌组在前、装备组在后"
    )
    assert state.player(TARGET).hand == [] and state.player(TARGET).equip == [], (
        "手牌与装备区都被扣空"
    )
    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.HERO
        and record.to_zone.seat == TARGET
    ]
    assert [
        (record.from_zone.zone, tuple(card.card_id for card in record.cards))
        for record in moves
    ] == [
        (Zone.HAND, (hand_card,)),
        (Zone.EQUIP, (equip_armor,)),
    ], "仍按来源区各一条 card_move（手牌 → 装备区）"
    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and any(card.card_id in {hand_card, equip_armor} for card in record.cards)
    ]
    assert len(dispatches) == 1, "整批一次 MOVE_AFTER 派发（旧实现按来源区派发两次）"
    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")).startswith(
            "hongyuan:activate_loss"
        )
    ]
    assert len(asks) == 1, "手牌 + 装备一次失去 2 张 ⇒ 弘援② 只问一次"


def test_pojun_declining_the_pick_is_no_action() -> None:
    """空批（放弃选牌）= 零动作：不建区、不搬牌、不挂标记（票 10 的"空批仍零动作"）。"""
    equip_armor = cards_of_type(PACK, "eight_diagrams")[0]
    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[1],), equip=(equip_armor,)),
    )
    engine = Engine(state, seed=7)
    player = _Pojun(picks=(), slash=SLASH[0])

    _run(engine, player, lambda e: e.state.turn_seat != ME)

    assert state.player(TARGET).hand == [DODGE[1]], "目标手牌没动"
    assert state.player(TARGET).equip == [equip_armor], "目标装备区没动"
    assert state.player(TARGET).hero_cards == {}, "空批不建区"
    assert not [m for m in state.player(TARGET).markers if m.name == POJUN_MARK], (
        "空批不挂标记"
    )
    assert [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.HERO
    ] == [], "空批不搬牌"


def test_pojun_never_offers_the_judge_zone() -> None:
    state = _state(SeatSpec(hand=(SLASH[0], DODGE[0])), SeatSpec(judge=(INDULGENCE,)))
    engine = Engine(state, seed=7)
    player = _Pojun(slash=SLASH[0])

    _run(engine, player, lambda e: e.state.turn_seat != ME)

    assert player.faces == [] or XUSHENG_POJUN not in player.faces[0], (
        "目标只有判定区的牌 ⇒ 没有可扣的牌，连「是否发动」都不问"
    )
    assert state.zone(ZoneRef(Zone.JUDGE, TARGET)) == [INDULGENCE], (
        "判定区的牌不属于「该角色的牌」（账本 L1008）"
    )


def test_pojun_x_is_the_target_hp_not_its_card_count() -> None:
    """X = **该目标**当前体力值：3 张手牌的 2 血目标最多只给 2 张。"""
    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[1], DODGE[2], DODGE[3]), hp=2, hp_max=4),
    )
    engine = Engine(state, seed=7)
    player = _Pojun(slash=SLASH[0])

    _run(engine, player, lambda e: bool(player.selections))

    query = player.selections[0]
    assert query.spec.total == (1, 2), "上限 = min(目标体力值, 它的牌数)"
    assert query.spec.optional is True, "「至多」= 上限 + 可放弃（账本）"
    assert any(isinstance(action, Pass) for action in query.legal_actions), (
        "放弃口在候选里（Pass）"
    )


def test_pojun_condition_requires_the_owners_own_play_phase() -> None:
    """徐盛版带「出牌阶段，」⇒ 别人的出牌阶段（借刀杀人逼出的【杀】）不触发。"""
    from sgs.resolution import Frame

    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[0],)),
        turn_seat=TARGET,
    )

    class _Host:
        def __init__(self, state):
            self.state = state

    frame = Frame(kind=Timing.USE_AFTER_DESIGNATE_TARGET, data={})
    frame.data["source"] = ME
    frame.data["card"] = state.card(SLASH[0])
    frame.data["targets"] = (TARGET,)
    frame.data["hook_owner"] = ME
    host = _Host(state)

    assert _pojun_condition(host, frame) is False, "回合角色不是我 ⇒ 不触发"
    state.turn_seat = ME
    assert _pojun_condition(host, frame) is True
    state.phase = Phase.DRAW
    assert _pojun_condition(host, frame) is False, "不在出牌阶段 ⇒ 不触发"


def test_pojun_return_segment_reads_the_zone_not_the_marker() -> None:
    """归还段的条件读**区**：标记被清掉（来源失去技能）时仍有牌可还，交给兜底。"""
    from sgs.resolution import Frame
    from sgs.state.models import HeroCardZone

    state = _state(SeatSpec(), SeatSpec(hand=(DODGE[0],)))
    key = hero_card_zone_key(TARGET, XUSHENG_POJUN)
    state.player(TARGET).hero_cards[key] = HeroCardZone(
        skill_id=XUSHENG_POJUN, owner=TARGET, cards=[DODGE[0]]
    )
    state.player(TARGET).hand = []

    class _Host:
        def __init__(self, state):
            self.state = state

    frame = Frame(kind=Timing.TURN_END, data={})
    frame.data["hook_owner"] = TARGET
    host = _Host(state)

    assert _pojun_return_condition_for(XUSHENG_POJUN)(host, frame) is True, "区里有牌 ⇒ 该还"
    assert not state.player(TARGET).markers, "条件不看标记"


# ---------------------------------------------------------------------------
# 票 03：界徐盛移动版【破军】①②（同一份代码的另一个版本）
# ---------------------------------------------------------------------------

JIE_XUSHENG = "jie_xusheng_mobile"
JIE_POJUN = "hero.jie_xusheng_mobile.pojun"


def test_jie_xusheng_mobile_is_in_its_own_mobile_table() -> None:
    hero = load_heroes("jie_yijiang_2011_mobile").by_id(JIE_XUSHENG)
    assert hero is not None, "界徐盛移动版必须落在 heroes.jie_yijiang_2011_mobile.json"
    assert hero.name == "界徐盛移动版"
    assert hero.true_name == "徐盛", "真名与徐盛共用 ⇒ 同一局只出一个"
    assert hero.kingdom.value == "wu" and hero.gender.value == "male"
    assert hero.hp_max == 4
    assert hero.version == "jie-yijiang-2011-mobile"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["pojun"]

    decl = hero_placement_decl(JIE_POJUN, pack_id=PACK.pack_id)
    assert decl is not None
    assert decl.return_timing.value == "turn_end" and decl.extra_effect is False


def test_jie_pojun_declares_the_second_clause_on_the_same_skill() -> None:
    """② 挂**本体**（不是归还段）：一个技能 id、两半效果（① 的钩子 + ② 的修饰器）。"""
    definition = CATALOG[JIE_POJUN]
    assert [hook.timing for hook in definition.hooks] == [
        Timing.USE_AFTER_DESIGNATE_TARGET
    ]
    assert [modifier.point.value for modifier in definition.modifiers] == [
        "DAMAGE_DEAL_AMOUNT"
    ], "② = 造成伤害时 +1（来源侧数值；与界【烈弓】② / 古锭刀同一挂点）"
    back = CATALOG[f"{JIE_POJUN}_return"]
    assert back.carrier.value == "MARKER" and int(back.activation_tier) == 0, (
        "归还段的激活档 = 标记载体的默认武将档（不靠 dispatch_tier）"
    )
    assert back.dispatch_tier is None
    assert back.modifiers == (), "归还段不带 ② 的修饰器"


def test_jie_pojun_bonus_reads_both_counts_at_damage_time() -> None:
    """②：目标的手牌数与装备区张数**均不大于我** ⇒ +1；任一更大 ⇒ 不加。"""
    from sgs.effects import ModifierContext, ModifierRole
    from sgs.skills.hero_yijiang_2011 import _jie_pojun_bonus

    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0], DODGE[1])),
        SeatSpec(hand=(DODGE[2], DODGE[3])),
    )
    slash = state.card(SLASH[0])

    def bonus() -> int:
        ctx = ModifierContext(
            subject=ME,
            target=TARGET,
            role=ModifierRole.SUBJECT,
            card=slash,
            owner=ME,
        )
        return _jie_pojun_bonus(state, ctx, 1)

    assert bonus() == 2, "1 + 1（目标 2 张手牌 ≤ 我 3 张、装备都空）"

    state.player(TARGET).hand = [DODGE[2]] * 4  # 目标手牌比我多
    assert bonus() == 1, "目标手牌更多 ⇒ 不加"

    state.player(TARGET).hand = []
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    state.player(TARGET).equip = [armor]
    assert bonus() == 1, "目标装备比我多 ⇒ 不加"


def test_jie_pojun_condition_has_no_play_phase_restriction() -> None:
    """A4：界徐盛没有「出牌阶段，」前缀 ⇒ 别人的回合里被【借刀杀人】逼出的【杀】也触发。"""
    from sgs.resolution import Frame
    from sgs.skills.hero_yijiang_2011 import _jie_pojun_condition, _pojun_condition

    state = _state(
        SeatSpec(hand=(SLASH[0], DODGE[0])),
        SeatSpec(hand=(DODGE[1],)),
        turn_seat=TARGET,
    )

    class _Host:
        def __init__(self, state):
            self.state = state

    frame = Frame(kind=Timing.USE_AFTER_DESIGNATE_TARGET, data={})
    frame.data["source"] = ME
    frame.data["card"] = state.card(SLASH[0])
    frame.data["targets"] = (TARGET,)
    frame.data["hook_owner"] = ME
    host = _Host(state)

    assert _pojun_condition(host, frame) is False, "徐盛版：回合角色不是我 ⇒ 不触发"
    assert _jie_pojun_condition(host, frame) is True, "界徐盛版：没有阶段限定 ⇒ 触发"


# ---------------------------------------------------------------------------
# 张春华移动版【绝情】【伤逝】（票 02）
#
# 移动版原文（`D:\SGS_HEROS\一将成名-2011\张春华\技能.txt` 逐字）：
#
#     绝情／锁定技，你即将造成的伤害均视为失去体力。
#     伤逝／当你的手牌数小于X时，你可以将手牌摸至X张（X为你已损失的体力值）。
#
# 口径 = 用户 2026-11-20 的逐条裁定（票面 §0 Q1–Q5）：
# - 绝情 = 伤害事件**整段不发生**，改为"失去等同于伤害值基数"（无来源 / 不碰护甲 /
#   不触发任何"造成 / 受到伤害"类技能 / 不传导）；
# - 金额 = 基数（含【酒】与"基础伤害值 +N"那一档，**不含**"造成伤害时 +N"）；
# - 伤逝的触发面 = 手牌数小于 X 的每一次状态变化后（失去手牌 / 体力真的降了 / 回复体力 /
#   加体力上限），可选、X 现算、摸至 X 张。
# ---------------------------------------------------------------------------

ZHANGCHUNHUA = "zhangchunhua_mobile"
JUEQING = ZHANGCHUNHUA_JUEQING
SHANGSHI = ZHANGCHUNHUA_SHANGSHI


class _Zhangchunhua:
    """应答器：可发动的技能一律按 ``answer`` 决定，其余询问走最小应答。"""

    def __init__(self, *, answer: bool = True, skill: str = SHANGSHI) -> None:
        self.answer = answer
        self.skill = skill
        self.offers: list[tuple[str, ...]] = []
        self.kinds: list[str] = []
        """每一条询问的 ``kind``，按出现顺序（`test_shangshi_asks_...` 用它钉先后）。"""

    def respond(self, query):
        self.kinds.append(query.kind)
        if query.kind == "SKILL_ACTIVATION":
            picks = tuple(
                action.skill_id
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
            self.offers.append(picks)
            if self.answer and self.skill in picks:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, ActivateSkill) and action.skill_id == self.skill
                )
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _zc_state(*specs: SeatSpec, turn_seat: int = ME, phase: Phase = Phase.PLAY):
    """两座局面：座位 0 = 张春华移动版（**手牌写在这里**），其余顺延。"""
    seats = [replace(specs[0], hero=ZHANGCHUNHUA) if specs else SeatSpec(hero=ZHANGCHUNHUA)]
    seats.extend(specs[1:])
    while len(seats) < 2:
        seats.append(SeatSpec())
    used = [card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(first_seat=0),
    )


def _damage_frame(*, source, target, amount, nature=None, channel=None):
    """与引擎在【杀】命中时压的 ``DAMAGE`` 子帧同形（渠道 / 属性按需给）。"""
    return {
        "source": source,
        "targets": (target,),
        "target": target,
        "card": None,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "channel": channel,
        "nature": nature,
        "chain": False,
        "amount": amount,
    }


def _run_until_idle(engine: Engine, player: _Zhangchunhua, *, limit: int = 900) -> Engine:
    """把引擎推到"没有结算栈且没有待答询问"（伤害帧 / 回复帧这类构造帧用）。"""
    for _ in range(limit):
        if not engine.stack and engine.pending is None:
            return engine
        if engine.pending is not None:
            engine.submit(player.respond(engine.pending))
            continue
        engine._step()
        if engine.finished:
            return engine
    raise AssertionError("步数上限内没有跑完构造帧")


# ---- 数据面 / 声明面 -------------------------------------------------------


def test_zhangchunhua_mobile_is_in_the_mobile_table_with_both_skills() -> None:
    hero = load_heroes("yijiang_2011_mobile").by_id(ZHANGCHUNHUA)
    assert hero is not None, "张春华移动版必须落在 heroes.yijiang_2011_mobile.json"
    assert hero.name == "张春华移动版"
    assert hero.true_name == "张春华"
    assert hero.kingdom.value == "wei" and hero.gender.value == "female"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2011-mobile"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["jueqing", "shangshi"]


def test_jueqing_is_locked_and_hooks_the_damage_window() -> None:
    """【绝情】= 锁定段，挂在「伤害结算开始前」（票 90 解封的派发点），不问「是否发动」。"""
    definition = CATALOG[JUEQING]
    assert definition.locked is True, "牌面写「锁定技」⇒ 不问"
    assert [hook.timing for hook in definition.hooks] == [Timing.DAMAGE_BEFORE_START]
    assert definition.hooks[0].forced is False, "锁定技由 ``locked`` 表达，不重复标 forced"
    assert definition.requirement == "锁定技，你即将造成的伤害均视为失去体力。"
    assert definition.preactivated is False


def test_shangshi_hooks_the_four_state_changes_with_one_zero_step_flow() -> None:
    """【伤逝】= 四条时机钩子共用**同一条**零步流水线（票面 §2 的形状）。"""
    definition = CATALOG[SHANGSHI]
    assert definition.locked is False, "「可以」⇒ 每次问一次是否发动"
    assert [hook.timing for hook in definition.hooks] == [
        Timing.MOVE_AFTER,
        Timing.LIFE_DECREASE_AFTER,
        Timing.RECOVER_AFTER,
        Timing.MAXLIFE_INCREASE_AFTER,
    ]
    assert all(hook.per_point is False for hook in definition.hooks), "逐事件，不逐点"
    assert len({id(hook.flow) for hook in definition.hooks}) == 1, "四条共用同一条流水线"
    assert definition.hooks[0].flow.steps == (), "零步：只有「是否发动」那一问"
    assert "摸至X张" in definition.requirement


# ---- 绝情 -----------------------------------------------------------------


def test_jueqing_rewrites_a_real_slash_hit_into_a_life_decrease() -> None:
    """真实使用链：【杀】命中 ⇒ **不是伤害**，是"失去 1 点体力"。

    `三国杀详细规则.txt:378–383`（§4.14 时机 0)）："触发后不再进行伤害结算，本该受到伤害的
    角色改为失去等同于伤害值基数的体力"。
    """
    state = _zc_state(SeatSpec(hand=(SLASH[0],)), SeatSpec(hp=4))
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.start_use(state.card(SLASH[0]), source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert state.player(TARGET).hp == 3, "按基数 1 点扣体力"
    assert tuple(engine.damage_events) == (), "伤害事件整段不发生 ⇒ 一条伤害事实都不许记"
    assert not ran_timing(engine, Timing.DAMAGE_AFTER_TAKE), "受到伤害后不派发"
    assert not ran_timing(engine, Timing.DAMAGE_AFTER_DEAL), "造成伤害后不派发"
    assert ran_timing(engine, Timing.DAMAGE_BEFORE_START), "改写落在时机 0)"
    assert ran_timing(engine, Timing.LIFE_DECREASE_AFTER), "换成失去体力的事件"


def test_jueqing_does_not_touch_armor() -> None:
    """失去体力**不碰护甲**（账本「护甲值 = 独立第二轴」）：2 点护甲、2 点伤害 ⇒ 掉 2 点体力。"""
    state = _zc_state(SeatSpec(hp=4, hp_max=4))
    state.player(TARGET).armor = 2
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(source=ME, target=TARGET, amount=2),
        timing=Timing.DAMAGE_DEAL,
    )

    _run_until_idle(engine, player)

    assert state.player(TARGET).armor == 2, "护甲一点不动（这不是伤害）"
    assert state.player(TARGET).hp == 2, "体力照扣基数 2 点"
    assert tuple(engine.damage_events) == ()


def test_jueqing_ignores_the_deal_amount_tier() -> None:
    """「造成伤害时 +1」（``DAMAGE_DEAL_AMOUNT``）**不算进基数**（用户 Q2）。

    载体用界徐盛移动版【破军】②（``hero.jie_xusheng_mobile.pojun`` 的第二个修饰器，
    与【古锭刀】同一个挂点）：给它一个 ``grant_skill``，目标的手牌数 / 装备数都不大于我
    ⇒ 那一段 +1 落在 ``DAMAGE_DEAL_AMOUNT`` 上；【绝情】只读基数，故目标只失去 1 点。
    112 张的标准档里没有【古锭刀】这张牌（它在军争档），而这一条判据要的只是"同一个挂点
    上有一个 +1"，用哪张牌不影响结论。
    """
    state = _zc_state(SeatSpec(hand=(SLASH[0], SLASH[1])), SeatSpec(hp=4))
    engine = Engine(state, seed=7)
    engine.grant_skill(ME, "hero.jie_xusheng_mobile.pojun")
    card = state.card(SLASH[0])
    # 先钉住"这一段 +1 真的挂在 ``DAMAGE_DEAL_AMOUNT`` 上"：否则下面的绿是假绿。
    assert damage_amount(
        state, source=ME, target=TARGET, card=card, base=1, chain=False
    ) == 2
    assert damage_base_amount(
        state, source=ME, target=TARGET, card=card, base=1, chain=False
    ) == 1
    player = _Zhangchunhua()
    engine.start_use(card, source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert state.player(TARGET).hp == 3, "只失去 1 点（破军② 的那 +1 不在基数里）"


def test_jueqing_counts_the_base_amount_tier() -> None:
    """「基础伤害值 +N」**算进基数**（用户 Q2 点名的【裸衣】那一档）。"""
    state = _zc_state(SeatSpec(hand=(SLASH[0],)), SeatSpec(hp=4))
    engine = Engine(state, seed=7)
    engine.grant_skill(ME, "hero.xuchu.luoyi")
    state.player(ME).luoyi_active = True
    card = state.card(SLASH[0])
    # 反向对照：这一档进的是**基数**（``DAMAGE_BASE_AMOUNT``），不是"造成伤害时"。
    assert damage_base_amount(
        state, source=ME, target=TARGET, card=card, base=1, chain=False
    ) == 2
    player = _Zhangchunhua()
    engine.start_use(card, source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert state.player(TARGET).hp == 2, "1 + 裸衣 1 = 基数 2 ⇒ 失去 2 点体力"


def test_jueqing_leaves_other_seats_damage_alone() -> None:
    """别人造成的伤害照旧是伤害（条件自校"这次伤害**我**即将造成"）。"""
    state = _zc_state(SeatSpec(hp=3, hp_max=3, hand=(SLASH[0], SLASH[1])), SeatSpec())
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(source=TARGET, target=ME, amount=1),
        timing=Timing.DAMAGE_DEAL,
    )

    _run_until_idle(engine, player)

    assert state.player(ME).hp == 2, "照常扣 1 点体力"
    assert len(engine.damage_events) == 1, "这是一次真伤害（绝情不改写别人的伤害）"


# ---- 伤逝 -----------------------------------------------------------------


def test_shangshi_draws_up_to_the_lost_hp_after_losing_a_hand_card() -> None:
    """时机 ①：失去手牌后、手牌数 0 < X = 1 ⇒ 摸至 1 张。"""
    state = _zc_state(SeatSpec(hp=2, hp_max=3, hand=(SLASH[0],)), SeatSpec(hp=4))
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.start_use(state.card(SLASH[0]), source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert any(SHANGSHI in offer for offer in player.offers), "条件成立时必须问一次"
    assert len(state.player(ME).hand) == 1, "摸至 X = 1 张"


def _drive_pending(engine: Engine, player: _Zhangchunhua, *, limit: int = 200) -> Engine:
    """把一次挂起的**移动派发**跑到收口（``end_operation`` 返回 ``"stay"`` 之后用）。

    与 :func:`_run_until_idle` 的分工：这里的承载帧是帧外操作（``engine._move_pending``），
    栈可能已经出空、只剩这一条待续跑的派发，故循环条件必须看它。
    """
    for _ in range(limit):
        if engine.pending is not None:
            engine.submit(player.respond(engine.pending))
            continue
        if not engine._move_pending:
            return engine
        engine._step()
    raise AssertionError("挂起的移动没有跑完")


def test_shangshi_reads_a_hand_loss_that_is_not_the_first_step() -> None:
    """票 04b：一条操作里"离开手牌"那一步不是首条移动时，伤逝照样被问、照样摸至 X。

    构造（引擎的 ``begin_operation`` / ``end_operation``，与票 03 的多步操作同形）：一条操作
    两条移动——先把自己的装备送进弃牌堆，再把手牌送进弃牌堆。操作末态手牌 0 < X = 1 ⇒
    条件成立。旧读法取 ``MoveEvent.from_zone``（首条 = 装备区）⇒ 这一问静默丢掉。
    """
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    hand_card = SLASH[0]
    state = _zc_state(
        SeatSpec(hp=2, hp_max=3, hand=(hand_card,), equip=(armor,)),
        SeatSpec(hp=4),
    )
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.begin_operation(None, ME)
    engine.move_in_frame(
        None,
        state.refs((armor,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        actor=ME,
    )
    engine.move_in_frame(
        None,
        state.refs((hand_card,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        actor=ME,
    )
    assert engine.end_operation() == "stay", "伤逝的「是否发动」把这条操作的派发挂起"

    _drive_pending(engine, player)

    assert any(SHANGSHI in offer for offer in player.offers), (
        "跨区分组的操作里手牌那一组也要问伤逝"
    )
    assert len(state.player(ME).hand) == 1, "摸至 X = 1 张"


def test_shangshi_no_offer_when_hand_reaches_x() -> None:
    """G1：失去一张后手牌数仍 ≥ X ⇒ **候选阶段就不问**（`edge-cases.md` 总纪律 1）。"""
    state = _zc_state(
        SeatSpec(hp=2, hp_max=3, hand=(SLASH[0], SLASH[1])), SeatSpec(hp=4)
    )
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.start_use(state.card(SLASH[0]), source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert player.offers == [], "手牌数 1 ≥ X = 1 ⇒ 一条询问都不该有"
    assert len(state.player(ME).hand) == 1, "没有摸牌"


def test_shangshi_triggers_after_losing_hp() -> None:
    """时机 ②：**体力真的降了**之后、手牌数 < X ⇒ 摸至 X 张。"""
    state = _zc_state(SeatSpec(hp=3, hp_max=3), SeatSpec())
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(source=TARGET, target=ME, amount=1),
        timing=Timing.DAMAGE_DEAL,
    )

    _run_until_idle(engine, player)

    assert state.player(ME).hp == 2, "先掉 1 点体力"
    assert len(state.player(ME).hand) == 1, "X 从 0 变 1 ⇒ 摸 1 张"


def test_shangshi_ignores_a_damage_frame_absorbed_by_armor() -> None:
    """用户 Q1 的口径「仅失去护甲时无影响」：护甲全吸收 ⇒ 体力没降 ⇒ **不问**。"""
    state = _zc_state(SeatSpec(hp=3, hp_max=3), SeatSpec())
    state.player(ME).armor = 1
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(source=TARGET, target=ME, amount=1),
        timing=Timing.DAMAGE_DEAL,
    )

    _run_until_idle(engine, player)

    assert state.player(ME).hp == 3, "体力一点没动（全被护甲吸收）"
    assert state.player(ME).armor == 0
    assert not any(SHANGSHI in offer for offer in player.offers), "这一帧不该问伤逝"


def test_shangshi_triggers_after_maxlife_increase() -> None:
    """时机 ④：加体力上限后 ⇒ X 变大 ⇒ 手牌数 < X 时摸至 X 张。"""
    state = _zc_state(SeatSpec(hp=3, hp_max=3), SeatSpec())
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine._step()  # L0 派发（GAME_START）：先让开局那一步过去
    engine.raise_hp_max(ME, 1)

    _run_until_idle(engine, player)

    assert state.player(ME).hp_max == 4, "上限 +1（不同步体力）"
    assert len(state.player(ME).hand) == 1, "X = 1 ⇒ 摸 1 张"


def test_shangshi_deck_out_draw() -> None:
    """G10：牌堆见底 ⇒ 摸牌短摸即平局（既有 ``draw_for_hand`` 语义，不另造判据）。

    **票 04a 的形状订正（用例的场景，不是判据）**：整条使用链是**一条操作**，「失去手牌」
    的 ``MOVE_AFTER`` 因此挪到**最终落点之后**。用【杀】时那张牌已经进了弃牌堆，伤逝的
    摸牌会把弃牌堆洗回牌堆 ⇒ 两堆不再皆空、平局不发生（旧形状在"手牌 → 处理区"就派发，
    那时两堆确实空）。要保持这条判据测的"两堆皆空的短摸"，用具名延时锦囊（终落点是判定区、
    弃牌堆仍空）走同一条真实使用链；断言一字未改。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2, hp_max=3, hand=(INDULGENCE,), hero=ZHANGCHUNHUA),
            SeatSpec(),
        ],
        deck=(),
        turn_seat=ME,
        phase=Phase.PLAY,
        rule_config=RuleConfig(first_seat=0),
    )
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.start_use(state.card(INDULGENCE), source=ME, targets=(TARGET,))

    _run_until_idle(engine, player)

    assert engine.finished, "两堆皆空 + 摸不够 ⇒ 平局"
    assert len(state.player(ME).hand) == 0, "一张都摸不到"


def test_shangshi_asks_before_near_death_and_caps_x_at_the_hp_max() -> None:
    """受**致命**伤害时：先问【伤逝】、再进濒死；X 封顶在体力上限（不是"上限 − 负体力"）。

    一口气钉两件事，取证都是《三國殺官方規則集 2018.3-16》的【伤逝】例（转载见
    `docs/agents/domain.md` 的 URL）：

        體力為2手牌數為1的張春華受到管道為【閃電】的3點雷電傷害，在扣減3點體力後能發動
        〖傷逝〗摸兩張牌，然後進入瀕死狀態，進行瀕死結算……

    - **先后**：`steps.LIFE_DECREASE_STEPS` 把濒死压帧排在「扣减体力后」之后 ⇒ 询问顺序
      是 `SKILL_ACTIVATION`（伤逝）→ `PEACH`（求桃）。旧顺序（濒死先问）会把这条钉红；
    - **X**：−1 体力时 X = 3（体力上限）而不是 4 ⇒ 手牌 1 摸到 3 张（摸 **2** 张）。
    """
    state = _zc_state(SeatSpec(hp=2, hp_max=3, hand=(SLASH[0],)), SeatSpec())
    engine = Engine(state, seed=7)
    player = _Zhangchunhua()
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(source=TARGET, target=ME, amount=3),
        timing=Timing.DAMAGE_DEAL,
    )

    # 跑到**求桃窗口**出现为止（她已 −1 体力、伤逝那一问在它前面）。
    for _ in range(400):
        if engine.pending is not None:
            if engine.pending.kind == "PEACH":
                # 求桃窗口**不答**（没人救）——只记下它的出现顺序。
                player.kinds.append("PEACH")
                break
            engine.submit(player.respond(engine.pending))
            continue
        engine._step()
        if engine.finished:
            break
    else:
        raise AssertionError("没有进入求桃窗口：致命伤害必须进濒死")

    assert player.kinds[:2] == ["SKILL_ACTIVATION", "PEACH"], (
        "官方规则集的【伤逝】例：先伤逝、然后进入濒死状态（求桃窗口在它之后）"
    )
    assert any(SHANGSHI in offer for offer in player.offers), "伤逝必须先问"
    assert state.player(ME).hp == -1, "3 点伤害打在 2 体力上 ⇒ −1"
    assert len(state.player(ME).hand) == 3, "X = 体力上限 3 ⇒ 手牌 1 摸到 3 张（摸 2 张）"


def test_shangshi_caps_x_at_the_hp_max_after_excess_damage() -> None:
    """同一条算式的单元面：体力 −2（4 点伤害打在 2 体力上）时 X 仍是体力上限。"""
    from sgs.skills.hero_yijiang_2011 import _shangshi_x

    state = _zc_state(SeatSpec(hp=2, hp_max=3), SeatSpec())
    assert _shangshi_x(state, ME) == 1, "2 / 3 ⇒ 已损失 1"
    state.player(ME).hp = 0
    assert _shangshi_x(state, ME) == 3, "0 体力 ⇒ 已损失 3"
    state.player(ME).hp = -2
    assert _shangshi_x(state, ME) == 3, "负体力不把 X 抬高到超过体力上限"


# ---------------------------------------------------------------------------
# 陈宫【明策】【智迟】（yijiang-2011-chengong-masu 票 01；用户 2026-12-04 签）
# ---------------------------------------------------------------------------


def _chengong_state(
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    *,
    other_hand: tuple[int, ...] = (),
    turn_seat: int = 0,
    first_seat: int = 0,
    hp: int = 3,
):
    """两座局面：座位 0 = 陈宫（3/3），座位 1 = 另一名角色（手牌写这里）。"""
    used = (*hand, *equip, *other_hand)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CHENGONG, hp=hp, hp_max=3, hand=hand, equip=equip),
            SeatSpec(hand=other_hand),
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=first_seat),
    )


def _pass_or_first(query):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _skill_frame_popped(engine) -> bool:
    return any(
        record.kind == "frame"
        and record.op == "pop"
        and record.frame_kind is FrameKind.SKILL
        for record in engine.records
    )


def _queries_of_kind(engine, kind: str) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and str(record.query.kind) == kind
    ]


def test_chengong_is_in_the_ol_table_with_mingce_and_zhichi() -> None:
    hero = load_heroes("yijiang_2011").by_id(CHENGONG)
    assert hero is not None, "陈宫必须落在 heroes.yijiang_2011.json（OL 表）"
    assert hero.name == "陈宫" and hero.true_name == "陈宫"
    assert hero.kingdom.value == "qun" and hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2011"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["mingce", "zhichi"]


def test_zhichi_declares_a_damage_after_hook_a_resolve_start_announce_hook_a_modifier_and_a_badge() -> None:
    """两条钩子：触发那一刻的公告（keep，R11）+ **每次取消的只公告钩子**（票 10 / R11 方案 A）。"""
    definition = CATALOG[CHENGONG_ZHICHI]
    assert definition.locked is True, "锁定技：不问「是否发动」"
    assert [hook.timing for hook in definition.hooks] == [
        Timing.DAMAGE_AFTER_TAKE,
        Timing.RESOLVE_START,
    ]
    announce_hook = definition.hooks[1]
    assert announce_hook.forced is True and announce_hook.announce is True
    assert announce_hook.announce_only is True, "纯表现段：空 handler + 只公告"
    assert announce_hook.condition is not None, "条件必须复用「这张牌会被智迟判无效」"
    assert [modifier.point.name for modifier in definition.modifiers] == ["EFFECTIVENESS"]
    assert definition.badge is not None and definition.badge.value == "window"


def test_zhichi_arms_after_damage_outside_its_own_turn() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    state = _chengong_state(other_hand=(slash,), turn_seat=1, first_seat=1)
    engine = Engine.from_state(state, seed=1)

    class _UseSlash:
        def __init__(self) -> None:
            self.used = False

        def respond(self, query):
            if query.kind == "PLAY_PHASE" and not self.used:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == slash:
                        self.used = True
                        return action
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            return _pass_or_first(query)

    driver = _UseSlash()
    run_queries(
        engine,
        [PassPlayer(), driver],
        lambda e: e.state.player(0).zhichi_active,
    )
    assert engine.state.player(0).hp == 2, "伤害照常结算"
    assert engine.state.player(0).zhichi_active is True, "回合外受伤后挂上「智迟」"


def test_zhichi_is_not_armed_in_its_own_turn() -> None:
    from types import SimpleNamespace

    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_yijiang_2011 import _zhichi_condition

    condition = _zhichi_condition

    def frame():
        return SimpleNamespace(data={MATCH_OWNER_KEY: 0, "target": 0})

    own = SimpleNamespace(state=SimpleNamespace(turn_seat=0))
    other = SimpleNamespace(state=SimpleNamespace(turn_seat=1))
    assert condition(own, frame()) is False, "自己的回合里不触发"
    assert condition(other, frame()) is True, "别人的回合里触发"
    assert condition(other, SimpleNamespace(data={MATCH_OWNER_KEY: 1, "target": 0})) is False, (
        "伤害没打在我身上：不触发"
    )


def test_zhichi_effectiveness_voids_slashes_and_normal_tricks_but_not_delayed_ones() -> None:
    from sgs.effects import ModifierContext, ModifierRole
    from sgs.skills.hero_yijiang_2011 import _zhichi_effectiveness

    state = _chengong_state()
    state.player(0).zhichi_active = True
    slash = state.card(cards_of_type(PACK, "slash")[0])
    duel = state.card(cards_of_type(PACK, "duel")[0])
    indulgence = state.card(cards_of_type(PACK, "indulgence")[0])

    def effective(card):
        ctx = ModifierContext(
            subject=0,
            target=0,
            role=ModifierRole.TARGET,
            card=card,
            owner=0,
        )
        return _zhichi_effectiveness(state, ctx, True)

    assert effective(slash) is False, "【杀】对你无效"
    assert effective(duel) is False, "普通锦囊对你无效"
    assert effective(indulgence) is True, "延时锦囊不在范围内"
    state.player(0).zhichi_active = False
    assert effective(slash) is True, "没挂上「智迟」时照常有效"


def test_zhichi_makes_an_opponents_slash_ineffective() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    state = _chengong_state(other_hand=(slash,), turn_seat=1, first_seat=1)
    state.player(0).zhichi_active = True
    engine = Engine.from_state(state, seed=1)

    class _UseSlash:
        def __init__(self) -> None:
            self.used = False

        def respond(self, query):
            if query.kind == "PLAY_PHASE" and not self.used:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == slash:
                        self.used = True
                        return action
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            return _pass_or_first(query)

    driver = _UseSlash()
    run_queries(
        engine,
        [PassPlayer(), driver],
        lambda e: driver.used and e.state.player(1).card_use_counts.get("slash") == 1
        and e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE",
    )

    assert engine.state.player(0).hp == 3, "【杀】对陈宫无效：不掉血"
    assert not _queries_of_kind(engine, "DODGE"), "无效 ⇒ 连【闪】都不问"
    assert engine.state.player(1).card_use_counts.get("slash") == 1, "牌仍算已使用"
    assert slash in engine.state.discard, "牌照常进弃牌堆"


def test_zhichi_expires_at_the_end_of_the_turn() -> None:
    state = _chengong_state(turn_seat=1, first_seat=1)
    state.player(0).zhichi_active = True
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer() for _ in range(2)],
        lambda e: e.state.turn_seat == 0,
    )
    assert engine.state.player(0).zhichi_active is False, "回合末清掉（本回合作用域）"


def test_mingce_is_not_offered_without_an_equipment_card_or_slash() -> None:
    state = _chengong_state(
        hand=(cards_of_type(PACK, "peach")[0], cards_of_type(PACK, "dodge")[0]),
    )
    assert preactivation_for(state, 0, MINGCE) == (), "付不起 ⇒ 清单渲不出来 ⇒ 不出现"


# ---------------------------------------------------------------------------
# 票 10 / R11：智迟「每次取消都有字」——只公告的 RESOLVE_START 钩子
# ---------------------------------------------------------------------------


def test_zhichi_announces_every_cancelled_card():
    """两张牌各结算一次 ⇒ **两条** ``skill_activations``，锚在各自那条 ``RESOLVE_START`` 上。

    【杀】与普通锦囊都在智迟的无效范围内；两条公告的墨字 = 技能中文名（前端从
    ``skill_events`` 的 ``name`` 读），语音由前端按事件逐条播（票 10 的合并闸门）。
    """
    slash = cards_of_type(PACK, "slash")[0]
    duel = cards_of_type(PACK, "duel")[0]
    state = _chengong_state(other_hand=(slash, duel), turn_seat=1, first_seat=1)
    state.player(0).zhichi_active = True
    engine = Engine.from_state(state, seed=1)

    class _UseBoth:
        def __init__(self) -> None:
            self.used: list[int] = []

        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                for wanted in (slash, duel):
                    if wanted in self.used:
                        continue
                    for action in query.legal_actions:
                        if isinstance(action, UseCard) and action.card.card_id == wanted:
                            self.used.append(wanted)
                            return action
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            return _pass_or_first(query)

    driver = _UseBoth()
    run_queries(
        engine,
        [PassPlayer(), driver],
        lambda e: len(driver.used) == 2 and duel in e.state.discard and slash in e.state.discard,
    )

    assert engine.state.player(0).hp == 3, "两张牌都被智迟取消：陈宫不掉血"
    activations = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == CHENGONG_ZHICHI
    ]
    assert len(activations) == 2, (
        f"每次取消一条公告（触发那一次公告也在这条缓冲里，但本局没有触发伤害）：{activations}"
    )
    assert all(activation.seat == 0 for activation in activations)
    assert all(activation.ink is True for activation in activations), "墨字要亮"
    anchors = [
        record.seq
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.RESOLVE_START
        and record.actor == 1
        and tuple(record.targets) == (0,)
    ]
    assert [activation.seq for activation in activations] == anchors, (
        "公告锚在那张牌自己的「使用结算开始时」记录上（前端回放到它才出字）"
    )


def test_zhichi_announce_condition_reuses_the_same_predicate():
    """条件复用 ``_zhichi_effectiveness``：【杀】/普通锦囊成立，【桃】/延时锦囊不成立。

    ``RESOLVE_START`` 的 emit 在真检查**之前**，条件与随后那次决议读的是同一帧事实。
    这是"零条公告"那一半的机械锚（【桃】/延时锦囊各一条）。
    """
    from types import SimpleNamespace

    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_yijiang_2011 import _zhichi_cancels_this_card

    state = _chengong_state()
    state.player(0).zhichi_active = True
    host = SimpleNamespace(state=state)

    def frame(card, *, targets=(0,)):
        return SimpleNamespace(
            data={
                MATCH_OWNER_KEY: 0,
                "source": 1,
                "targets": targets,
                "card": card,
            }
        )

    slash = state.card(cards_of_type(PACK, "slash")[0])
    duel = state.card(cards_of_type(PACK, "duel")[0])
    peach = state.card(cards_of_type(PACK, "peach")[0])
    indulgence = state.card(cards_of_type(PACK, "indulgence")[0])

    assert _zhichi_cancels_this_card(host, frame(slash)) is True
    assert _zhichi_cancels_this_card(host, frame(duel)) is True
    assert _zhichi_cancels_this_card(host, frame(peach)) is False, "桃不是杀、也不是锦囊"
    assert _zhichi_cancels_this_card(host, frame(indulgence)) is False, "延时锦囊不在范围内"
    assert _zhichi_cancels_this_card(host, frame(slash, targets=(1,))) is False, (
        "这张牌没打在我身上：不公告"
    )
    state.player(0).zhichi_active = False
    assert _zhichi_cancels_this_card(host, frame(slash)) is False, "没挂上智迟：一条都不公告"


def _park_at_mingce_play_phase(state):
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None and str(e.pending.kind) == "PLAY_PHASE",
    )
    return engine


def _manifest_options(step) -> tuple[str, ...]:
    seen: list[str] = []
    for row in step.pool:
        for option in row.options:
            if option not in seen:
                seen.append(option)
    return tuple(seen)


def test_mingce_manifest_exposes_the_card_and_receiver_steps() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    equip = cards_of_type(PACK, "jueying")[0]
    peach = cards_of_type(PACK, "peach")[0]
    state = _chengong_state((slash, peach), (equip,))
    engine = _park_at_mingce_play_phase(state)
    query = engine.pending

    assert MINGCE in query.preactivations
    first, second = tuple(query.preactivations[MINGCE])
    assert first.zones == (Zone.HAND, Zone.EQUIP)
    options = set(_manifest_options(first))
    assert str(slash) in options and str(equip) in options
    assert str(peach) not in options, "「装备牌或【杀】」= 析取，非装备非杀不在候选里"
    assert set(_manifest_options(second)) == {"seat:1"}


class _MingceDriver:
    """座位 0（陈宫）的应答：提交复合动作 + 选第二目标；其余询问放弃。"""

    def __init__(self, *, card: int, receiver: int = 1, target: int = 0) -> None:
        self.card = card
        self.receiver = receiver
        self.target = target
        self.activations = 0
        self.target_queries: list = []

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if MINGCE not in query.preactivations:
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            self.activations += 1
            return ActivateSkill(
                skill_id=MINGCE,
                picks=(self.card,),
                choices=(f"seat:{self.receiver}",),
                answers_seq=query.seq,
            )
        if kind == "SELECT_OPTION" and str(query.skill_id or "").endswith("mingce:target"):
            self.target_queries.append(query)
            wanted = f"seat:{self.target}"
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == wanted:
                    return action
        return _pass_or_first(query)


class _MingceReceiver:
    """座位 1（接收者）的应答：只答「选择一项」，其余放弃。"""

    def __init__(self, choice: str) -> None:
        self.choice = choice
        self.choice_queries: list = []

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTION" and str(query.skill_id or "").endswith("mingce:choice"):
            self.choice_queries.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
        return _pass_or_first(query)


def test_mingce_gives_the_card_and_the_receiver_uses_a_virtual_slash() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    state = _chengong_state((slash,))
    engine = Engine.from_state(state, seed=1)
    owner = _MingceDriver(card=slash, target=0)
    receiver = _MingceReceiver(MINGCE_SLASH)

    run_queries(engine, [owner, receiver], _skill_frame_popped)

    assert owner.activations == 1
    assert len(owner.target_queries) == 1
    assert tuple(owner.target_queries[0].options) == ("seat:0",), "第二目标 = 接收者的合法【杀】目标"
    assert len(receiver.choice_queries) == 1
    assert tuple(receiver.choice_queries[0].options) == (MINGCE_SLASH, MINGCE_DRAW)
    assert slash in engine.state.player(1).hand, "交出的牌进了接收者手牌"
    assert slash not in engine.state.player(0).hand
    assert engine.state.player(0).hp == 2, "接收者视为使用【杀】：陈宫吃 1 点"
    assert engine.state.player(1).card_use_counts.get("slash") == 1, "视为使用计入【杀】次数"


def test_mingce_lets_the_receiver_draw_instead() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    state = _chengong_state((slash,))
    engine = Engine.from_state(state, seed=1)
    owner = _MingceDriver(card=slash, target=0)
    receiver = _MingceReceiver(MINGCE_DRAW)

    run_queries(engine, [owner, receiver], _skill_frame_popped)

    assert engine.state.player(0).hp == 3, "选摸一张：陈宫不掉血"
    assert slash in engine.state.player(1).hand, "交出的牌留在接收者手里"
    assert len(engine.state.player(1).hand) == 2, "再摸一张"


# ---------------------------------------------------------------------------
# 马谡【散谣】【制蛮】（yijiang-2011-chengong-masu 票 02；Q1 = a 经典 2014 版）
# ---------------------------------------------------------------------------

MASU = "masu"
SANYAO = "hero.masu.sanyao"
ZHIMAN = "hero.masu.zhiman"


def _masu_state(
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    *,
    other_hp: int = 4,
    other_equip: tuple[int, ...] = (),
    other_judge: tuple[int, ...] = (),
    extra: tuple[SeatSpec, ...] = (),
    turn_seat: int = 0,
    hp: int = 3,
):
    """座位 0 = 马谡（3/3），座位 1 = 另一名角色（默认 4/4），其余按 ``extra`` 顺延。"""
    used = (*hand, *equip, *other_equip, *other_judge)
    used += tuple(card for spec in extra for card in (*spec.hand, *spec.equip, *spec.judge))
    seats = [
        SeatSpec(hero=MASU, hp=hp, hp_max=3, hand=hand, equip=equip,
                 identity=Identity.LORD),
        SeatSpec(
            hp=other_hp,
            hp_max=max(other_hp, 4),
            equip=other_equip,
            judge=other_judge,
            identity=Identity.REBEL,
        ),
        *extra,
    ]
    # 身份局没有 3 人档：补到 4 座（补位者 2 体力，不会顶掉「体力值最大」的目标池）。
    while len(seats) < 4:
        seats.append(SeatSpec(hp=2, hp_max=4, identity=Identity.REBEL))
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=len(seats), first_seat=0),
    )


def _park_at_masu_play_phase(state):
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer() for _ in range(len(state.players))],
        lambda e: e.pending is not None and str(e.pending.kind) == "PLAY_PHASE",
    )
    return engine


class _SanyaoDriver:
    """座位 0（马谡）的应答：提交复合动作（选牌 + 选人）；其余放弃。"""

    def __init__(self, *, card: int, seat: int) -> None:
        self.card = card
        self.seat = seat
        self.activations = 0

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if SANYAO not in query.preactivations:
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            self.activations += 1
            return ActivateSkill(
                skill_id=SANYAO,
                picks=(self.card,),
                choices=(f"seat:{self.seat}",),
                answers_seq=query.seq,
            )
        return _pass_or_first(query)


def test_masu_is_in_the_ol_table_with_sanyao_and_zhiman() -> None:
    hero = load_heroes("yijiang_2011").by_id(MASU)
    assert hero is not None, "马谡必须落在 heroes.yijiang_2011.json（OL 表）"
    assert hero.name == "马谡" and hero.true_name == "马谡"
    assert hero.kingdom.value == "shu" and hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2011"
    assert [skill.id for skill in hero.skills] == ["sanyao", "zhiman"]


def test_zhiman_declares_a_damage_deal_hook() -> None:
    definition = CATALOG[ZHIMAN]
    assert definition.locked is False, "「可以」⇒ 要问一次是否发动"
    assert [hook.timing for hook in definition.hooks] == [Timing.DAMAGE_DEAL]
    assert not definition.modifiers


def test_sanyao_is_not_offered_without_a_card() -> None:
    state = _masu_state()
    assert preactivation_for(state, 0, SANYAO) == (), "手牌 + 装备区都空 ⇒ 付不起"


def test_sanyao_targets_only_the_max_hp_seats() -> None:
    state = _masu_state(
        hand=(cards_of_type(PACK, "peach")[0],),
        extra=(SeatSpec(hp=2, hp_max=4),),
    )
    assert _sanyao_seats(state) == (1,), "只有座位 1 是 4 体力最大值"


def test_sanyao_offers_every_tied_maximum() -> None:
    state = _masu_state(
        hand=(cards_of_type(PACK, "peach")[0],),
        extra=(SeatSpec(hp=4, hp_max=4),),
    )
    assert _sanyao_seats(state) == (1, 2), "并列最大者都在候选里"


def _sanyao_seats(state) -> tuple[int, ...]:
    from sgs.skills.active import _sanyao_targets

    return _sanyao_targets(state, None, 0, ())


def test_sanyao_discards_a_card_and_deals_one_damage() -> None:
    peach = cards_of_type(PACK, "peach")[0]
    state = _masu_state((peach,))
    engine = Engine.from_state(state, seed=1)
    driver = _SanyaoDriver(card=peach, seat=1)
    engine._step()
    while engine.pending is None:
        engine._step()
    engine.submit(driver.respond(engine.pending))
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4,
    )
    assert peach in engine.state.discard, "弃置的牌进弃牌堆"
    assert engine.state.player(1).hp == 3, "目标吃 1 点伤害"
    assert engine.state.player(0).hp == 3, "马谡自己不掉血"


def test_sanyao_can_target_itself_when_it_is_the_maximum() -> None:
    peach = cards_of_type(PACK, "peach")[0]
    # 马谡 3/3 是全场最大（其他人 2 体力）⇒ 唯一目标是自己。
    state = _masu_state((peach,), other_hp=2, extra=(SeatSpec(hp=2, hp_max=4),))
    assert _sanyao_seats(state) == (0,)
    engine = Engine.from_state(state, seed=1)
    driver = _SanyaoDriver(card=peach, seat=0)
    while engine.pending is None:
        engine._step()
    engine.submit(driver.respond(engine.pending))
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: e.state.player(0).hp < 3,
    )
    assert engine.state.player(0).hp == 2, "可以指定自己：自伤 1 点"


class _ZhimanDriver:
    """座位 0（马谡）的应答：发动制蛮、选一张指定的场上牌；其余放弃。"""

    def __init__(self, *, card: int | None = None, activate: bool = True) -> None:
        self.card = card
        self.activate = activate
        self.activations = 0
        self.selections: list = []

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == ZHIMAN:
                    self.activations += 1
                    if self.activate:
                        return action
            return _pass_or_first(query)
        if kind == "SELECT_CARDS":
            self.selections.append(query)
            for action in query.legal_actions:
                if not isinstance(action, SelectCards):
                    continue
                slot = query.slots[action.picks[0]]
                if slot.card is not None and slot.card.card_id == self.card:
                    return action
            return _pass_or_first(query)
        return _pass_or_first(query)


def _zhiman_engine(*, other_equip=(), other_judge=(), turn_seat: int = 0, amount: int = 1):
    state = _masu_state(
        other_equip=other_equip, other_judge=other_judge, turn_seat=turn_seat
    )
    engine = Engine.from_state(state, seed=1)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "target": 1,
            "card": None,
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "nature": "NORMAL",
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_BEFORE_START,
    )
    return engine


def test_zhiman_prevents_the_damage_and_gains_a_field_card() -> None:
    horse = cards_of_type(PACK, "jueying")[0]
    driver = _ZhimanDriver(card=horse)
    engine = _zhiman_engine(other_equip=(horse,))
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: horse in e.state.player(0).hand,
    )
    assert driver.activations == 1, "制蛮被问了一次并发动"
    assert len(driver.selections) == 1
    # 用户 2026-12-04 实机报障：选牌面要**在场上直接点选**（公开区直选），不是提示区的选项。
    # 前端 ``isPublicZonePick`` 的判据 = ``spec.seats`` 非空 ∧ 槽位全在装备 / 判定区。
    query = driver.selections[0]
    assert tuple(query.spec.seats or ()) == (1,), "spec.seats 必须声明面铺的是目标的区"
    assert query.slots
    assert all(
        int(slot.ref.seat) == 1 and slot.ref.zone in (Zone.EQUIP, Zone.JUDGE)
        for slot in query.slots
    ), "槽位全是目标（座位 1）的装备 / 判定区"
    assert engine.state.player(1).hp == 4, "伤害被防止：目标不掉血"
    assert horse in engine.state.player(0).hand, "获得目标场上的一张牌"
    assert not engine.state.player(1).equip, "牌从目标装备区离开"


def test_zhiman_prevents_without_a_pick_when_the_target_has_no_field_cards() -> None:
    driver = _ZhimanDriver()
    engine = _zhiman_engine()
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: any(
            record.kind == "frame"
            and record.op == "pop"
            and record.frame_kind is FrameKind.DAMAGE
            for record in e.records
        ),
    )
    assert driver.activations == 1, "目标场上没牌也可以发动（防止照旧）"
    assert not driver.selections, "没有候选就不发选牌询问"
    assert engine.state.player(1).hp == 4, "伤害照样被防止"


def test_zhiman_is_not_offered_when_the_damage_is_already_prevented() -> None:
    from sgs.resolution import add_tag
    from sgs.resolution import Tag

    driver = _ZhimanDriver()
    engine = _zhiman_engine()
    frame = engine.stack.top
    add_tag(frame, Tag.PREVENTED)
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: e.pending is None and not e.stack.frames,
    )
    assert driver.activations == 0, "伤害已被防止 ⇒ 制蛮不问"


def test_zhiman_is_not_offered_for_self_inflicted_damage() -> None:
    state = _masu_state(turn_seat=0)
    engine = Engine.from_state(state, seed=1)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (0,),
            "target": 0,
            "card": None,
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_BEFORE_START,
    )
    driver = _ZhimanDriver()
    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer()],
        lambda e: e.state.player(0).hp == 2,
    )
    assert driver.activations == 0, "「其他角色」⇒ 打自己不触发"


class _OfferRecorder(PassPlayer):
    """记下每次发动询问里出现的 ``skill_id``，然后照 :class:`PassPlayer` 回最小合法应答。"""

    def __init__(self) -> None:
        self.offers: list[tuple[str, ...]] = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION":
            ids = tuple(
                action.skill_id
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
            if ids:
                self.offers.append(ids)
        return super().respond(query)


def test_zhiman_is_asked_before_the_frost_sword() -> None:
    """「造成伤害时」同档：武将技（制蛮，档 0）先于装备技（寒冰剑，档 1）。

    用户 2026-12-04 签的账本措辞④：「制蛮与寒冰剑同档，但是武将技能快于装备技能，所以
    会先问制蛮再问寒冰剑」（`开发文档/06` §5.34）。派发序 = 实例解析序 ``(priority_class,
    skill_id, owner)``；武将载体派生 0、装备派生 1（`skills/catalog.py:priority_class`）。
    """
    ice = cards_of_type(PACK, "ice_sword")[0]
    slash = cards_of_type(PACK, "slash")[0]
    horse = cards_of_type(PACK, "jueying")[0]
    state = _masu_state(equip=(ice,), other_equip=(horse,))
    engine = Engine.from_state(state, seed=1)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "target": 1,
            "card": state.card(slash),
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_BEFORE_START,
    )
    recorder = _OfferRecorder()
    run_queries(
        engine,
        [recorder, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is None and e.state.player(1).hp == 3,
    )
    offered = [skill for ids in recorder.offers for skill in ids]
    assert ZHIMAN in offered, f"马谡持寒冰剑用【杀】造成伤害 ⇒ 制蛮该被问：{offered}"
    assert "equip.ice_sword" in offered, f"同一时机寒冰剑也该被问：{offered}"
    assert offered.index(ZHIMAN) < offered.index("equip.ice_sword"), (
        f"武将技先于装备技：{offered}"
    )


# ---------------------------------------------------------------------------
# 曹植移动版 / 界曹植移动版（yijiang-2011-caozhi 票 01 / 02；用户 2026-12-16 一次签 G1–G12）
# ---------------------------------------------------------------------------

CAOZHI = "caozhi_mobile"
JIE_CAOZHI = "jie_caozhi_mobile"
CAOZHI_LUOYING_ID = "hero.caozhi_mobile.luoying"
CAOZHI_JIUSHI_ID = "hero.caozhi_mobile.jiushi"
JIE_LUOYING_ID = "hero.jie_caozhi_mobile.luoying"
JIE_JIUSHI_ID = "hero.jie_caozhi_mobile.jiushi"
CHENGZHANG_ID = "hero.jie_caozhi_mobile.chengzhang"

SI_CLUB = [
    index
    for index, card in enumerate(PACK.deck.cards)
    if card.suit.value == "club"
]
"""牌堆里全部**梅花**牌的 card_id（按牌堆序）。"""


def _caozhi_state(hero: str, *specs, turn_seat: int = ME, phase: Phase = Phase.PLAY):
    """两座局面：座位 0 = ``hero``（手牌写在第一个 spec 里），其余顺延。"""
    seats = [replace(specs[0], hero=hero) if specs else SeatSpec(hero=hero)]
    seats.extend(specs[1:])
    while len(seats) < 2:
        seats.append(SeatSpec())
    used = [card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(first_seat=0),
    )


def test_caozhi_mobile_is_in_the_mobile_table_with_luoying_and_jiushi() -> None:
    hero = load_heroes("yijiang_2011_mobile").by_id(CAOZHI)
    assert hero is not None, "曹植移动版必须落在 heroes.yijiang_2011_mobile.json（G1）"
    assert hero.name == "曹植移动版" and hero.true_name == "曹植"
    assert hero.kingdom.value == "wei" and hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2011-mobile"
    assert [skill.id for skill in hero.skills] == ["luoying", "jiushi"]


def test_jie_caozhi_mobile_declares_two_level_jiushi_and_awakening_chengzhang() -> None:
    hero = load_heroes("jie_yijiang_2011_mobile").by_id(JIE_CAOZHI)
    assert hero is not None, "界曹植移动版必须落在 heroes.jie_yijiang_2011_mobile.json（G1）"
    assert hero.name == "界曹植移动版" and hero.true_name == "曹植"
    assert hero.version == "jie-yijiang-2011-mobile"
    assert [(skill.id, skill.level_min, skill.level_max) for skill in hero.skills] == [
        ("luoying", 1, 1),
        ("jiushi", 1, 2),
        ("chengzhang", 1, 1),
    ], "【酒诗】数据侧 1/2 级（与声明的两半逐值对账）"


def test_luoying_is_a_same_text_pair_registered_in_the_reuse_table() -> None:
    from sgs.skills.reuse import REUSE, SAME_TEXT_TIER

    assert CATALOG[CAOZHI_LUOYING_ID].requirement == CATALOG[JIE_LUOYING_ID].requirement
    entry = REUSE[JIE_LUOYING_ID]
    assert entry.source == CAOZHI_LUOYING_ID
    assert entry.tier == SAME_TEXT_TIER, "标 / 界逐字同文 ⇒ C 档同文对"


def test_luoying_collects_other_seats_club_cards_of_judge_or_discard_only() -> None:
    from sgs.skills.hero_yijiang_2011 import _luoying_cards
    from sgs.skills.move_after import MoveEvent, MoveOperation, MoveStep

    club = SI_CLUB[0]
    club_ref = _state().card(club)
    red = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit.value == "heart"
    )
    red_ref = _state().card(red)

    def event(*steps):
        return MoveEvent(
            cards=steps[0].cards,
            from_zone=steps[0].from_zone,
            to_zone=steps[0].to_zone,
            reason=steps[0].reason,
            owner=steps[0].owner,
            after_holder=None,
            actor=steps[0].actor,
            operation=MoveOperation(
                cause=None, actor=None, moves=steps, facts=()
            ),
        )

    def step(card, *, reason, from_zone=None, owner=None, actor=None):
        return MoveStep(
            cards=(card,),
            from_zone=from_zone or ZoneRef(Zone.HAND, 1),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=reason,
            owner=owner,
            actor=actor,
        )

    # ① 别人直接弃置一张♣ ⇒ 可以拿
    assert _luoying_cards(
        event(step(club_ref, reason=MoveReason.DISCARD)), ME
    ) == (club,)
    # ② 自己弃置 ⇒ 不拿
    assert _luoying_cards(
        event(step(club_ref, reason=MoveReason.DISCARD, from_zone=ZoneRef(Zone.HAND, ME))),
        ME,
    ) == ()
    # ③ 红牌 ⇒ 不拿
    assert _luoying_cards(
        event(step(red_ref, reason=MoveReason.DISCARD)), ME
    ) == ()
    # ④ 重铸 / 拼点 ⇒ 不算弃置
    assert _luoying_cards(event(step(club_ref, reason=MoveReason.REFORGE)), ME) == ()
    assert _luoying_cards(event(step(club_ref, reason=MoveReason.PINDIAN)), ME) == ()
    # ⑤ 过河拆桥式（LOSE + 落点弃牌堆 + 有操使者）⇒ 算弃置，归属读 from_zone.seat
    assert _luoying_cards(
        event(step(club_ref, reason=MoveReason.LOSE, owner=ME, actor=ME)),
        ME,
    ) == (club,)
    # ⑥ 判定牌：reason=JUDGE、来源区是共享的处理区 ⇒ 归属读 owner（被判定者）
    assert _luoying_cards(
        event(
            step(
                club_ref,
                reason=MoveReason.JUDGE,
                from_zone=ZoneRef(Zone.PROCESSING),
                owner=1,
            )
        ),
        ME,
    ) == (club,)
    # ⑦ 判定牌但被判定者就是我 ⇒ 不拿
    assert _luoying_cards(
        event(
            step(
                club_ref,
                reason=MoveReason.JUDGE,
                from_zone=ZoneRef(Zone.PROCESSING),
                owner=ME,
            )
        ),
        ME,
    ) == ()


def test_luoying_gains_the_picked_club_cards_from_the_discard_pile() -> None:
    clubs = tuple(SI_CLUB[:2])
    state = _caozhi_state(
        CAOZHI,
        SeatSpec(hand=()),
        SeatSpec(hand=clubs),
    )
    engine = Engine(state, seed=5)
    engine.move_in_frame(
        None,
        state.refs(clubs),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=TARGET,
        actor=TARGET,
    )
    asked: list[Any] = []
    for _ in range(200):
        query = engine.pending
        if query is not None:
            asked.append(query)
            wanted = None
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and len(action.picks) == 2:
                    wanted = action
            engine.submit(wanted or query.legal_actions[-1])
            continue
        if all(card in state.player(ME).hand for card in clubs):
            break
        engine._step()
        if engine.finished:
            break
    assert asked, "落英必须在♣牌进弃牌堆时发一次询问"
    assert tuple(sorted(state.player(ME).hand)) == tuple(sorted(clubs)), (
        "一次触发里把这一批♣牌一起拿走（G2：任意张）"
    )
    assert all(card not in state.discard for card in clubs)


def test_jiushi_flips_back_after_taking_damage() -> None:
    state = _caozhi_state(CAOZHI, SeatSpec(hand=()), SeatSpec(hand=SLASH[:1]))
    state.player(ME).flipped = True
    engine = Engine(state, seed=11)
    channel = state.card(SLASH[0])
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": TARGET,
            "targets": (ME,),
            "card": channel,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": ME,
            "channel": channel,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    for _ in range(400):
        if not state.player(ME).flipped:
            break
        if engine.finished:
            break
        query = engine.pending
        if query is not None:
            engine.submit(_jiushi_answer(query))
            continue
        engine._step()
    assert state.player(ME).flipped is False, "②：受伤后翻回正面"
    assert not state.player(ME).flipped


def _jiushi_answer(query):
    """应答【酒诗】的"是否发动"（有 ActivateSkill 就点，没有就 Pass）。"""
    for action in query.legal_actions:
        if isinstance(action, ActivateSkill) and action.skill_id in (
            CAOZHI_JIUSHI_ID,
            JIE_JIUSHI_ID,
        ):
            return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def test_jiushi_active_offers_need_face_up_and_an_unused_wine() -> None:
    from sgs.skills.hero_yijiang_2011 import _jiushi_offers
    from sgs.effects import CandidateScope, ModifierContext

    state = _caozhi_state(CAOZHI, SeatSpec(hand=SLASH[:1]))
    ctx = ModifierContext(
        subject=ME,
        owner=ME,
        skill_id=CAOZHI_JIUSHI_ID,
        scope=CandidateScope.PLAY,
    )
    assert _jiushi_offers(state, ctx, ()) != (), "正面朝上 ⇒ 出牌阶段有入口（G6 主动半）"
    state.player(ME).flipped = True
    assert _jiushi_offers(state, ctx, ()) == (), "背面朝上 ⇒ 不再是「翻面」"
    state.player(ME).flipped = False
    state.player(ME).card_use_counts["wine"] = 1
    try:
        assert _jiushi_offers(state, ctx, ()) == (), "Q13：虚拟【酒】占用那一次"
    finally:
        state.player(ME).card_use_counts.pop("wine", None)


def test_jiushi_provider_only_answers_the_dying_owners_own_peach_window() -> None:
    from sgs.skills.hero_yijiang_2011 import _jiushi_peach_payable
    from sgs.effects import CandidateScope, ModifierContext

    state = _caozhi_state(CAOZHI, SeatSpec(hand=()))
    mine = ModifierContext(
        subject=ME,
        owner=ME,
        target=ME,
        skill_id=CAOZHI_JIUSHI_ID,
        scope=CandidateScope.PEACH,
    )
    assert _jiushi_peach_payable(state, mine, "peach") is True
    other = replace(mine, target=TARGET)
    assert _jiushi_peach_payable(state, other, "peach") is False, "酒只能自救"
    assert _jiushi_peach_payable(state, mine, "dodge") is False
    state.player(ME).flipped = True
    assert _jiushi_peach_payable(state, mine, "peach") is False, "正面朝上才可翻面"


def test_jie_jiushi_level_two_listens_to_every_flip() -> None:
    from types import SimpleNamespace

    from sgs.skills import skill_level
    from sgs.skills.catalog import MATCH_OWNER_KEY, STATE_CHANGE_KEY
    from sgs.state import FlippedChangeDelta

    state = _caozhi_state(JIE_CAOZHI, SeatSpec(hand=()))
    engine = Engine(state, seed=13)
    frame = SimpleNamespace(
        data={
            STATE_CHANGE_KEY: FlippedChangeDelta(seat=ME, flipped=True),
            MATCH_OWNER_KEY: ME,
        }
    )
    from sgs.skills.hero_yijiang_2011 import _jiushi_on_flip_condition

    assert skill_level(state, ME, JIE_JIUSHI_ID) == 1
    assert _jiushi_on_flip_condition(engine, frame) is False, "1 级没有常驻监听（G9）"
    state.player(ME).skill_levels[JIE_JIUSHI_ID] = 2
    assert _jiushi_on_flip_condition(engine, frame) is True, "2 级覆盖一切翻面（G7）"


def test_chengzhang_awakenes_at_prepare_phase_and_upgrades_jiushi() -> None:
    from sgs.skills import skill_level

    state = _caozhi_state(
        JIE_CAOZHI,
        SeatSpec(hand=()),
        phase=Phase.PREPARE,
    )
    state.player(ME).caozhi_damage_points = 7
    hp_max = state.player(ME).hp_max
    engine = Engine(state, seed=17)
    for _ in range(600):
        if skill_level(state, ME, JIE_JIUSHI_ID) >= 2:
            break
        if engine.finished:
            break
        query = engine.pending
        if query is not None:
            engine.submit(query.legal_actions[-1])
            continue
        engine._step()
    assert skill_level(state, ME, JIE_JIUSHI_ID) == 2, "成章：升级酒诗 1 → 2"
    assert state.player(ME).hp_max == hp_max, "觉醒不减体力上限（G11）"
    assert len(state.player(ME).hand) >= 1, "并摸一张牌"


def test_chengzhang_badge_shows_the_running_damage_sum() -> None:
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools",):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import seat_hero_tags

    state = _caozhi_state(JIE_CAOZHI, SeatSpec(hand=()))
    state.player(ME).caozhi_damage_points = 5
    tags = seat_hero_tags(state, ME)
    assert any(tag.get("label") == "成章：5" for tag in tags), tags


def test_chengzhang_does_not_awaken_below_the_threshold() -> None:
    from sgs.skills import skill_level

    state = _caozhi_state(JIE_CAOZHI, SeatSpec(hand=()), phase=Phase.PREPARE)
    state.player(ME).caozhi_damage_points = 6
    engine = Engine(state, seed=19)
    for _ in range(200):
        if engine.finished:
            break
        query = engine.pending
        if query is not None:
            engine.submit(query.legal_actions[-1])
            continue
        engine._step()
        if state.phase is not Phase.PREPARE:
            break
    assert skill_level(state, ME, JIE_JIUSHI_ID) == 1


# ---------------------------------------------------------------------------
# 窗口 1 报障的三条回归（用户 2026-12-16 实机；修完各留一条能红的断言）
# ---------------------------------------------------------------------------


def test_jiushi_is_offered_in_the_dying_peach_window() -> None:
    """报障 1：正面朝上、手上有【桃】的濒死曹植**看不到**【酒诗】。

    根因 = 声明的 `modifiers` 只挂了出牌阶段那一条 `CANDIDATES`（`_jiushi_offers` 只认
    `CandidateScope.PLAY`），`ProviderWindows.offers` 那条从来没被派发。
    """
    peach = cards_of_type(PACK, "peach")[0]
    state = _caozhi_state(
        CAOZHI,
        SeatSpec(hand=(peach,)),
        SeatSpec(hand=SLASH[:1]),
        turn_seat=TARGET,
    )
    state.player(ME).hp = 1
    engine = Engine(state, seed=3)
    channel = state.card(SLASH[0])
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": TARGET,
            "targets": (ME,),
            "card": channel,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": ME,
            "channel": channel,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    faces: list[tuple[Any, ...]] = []
    for _ in range(300):
        query = engine.pending
        if query is not None:
            if query.kind == "PEACH":
                faces.append(tuple(query.legal_actions))
            engine.submit(query.legal_actions[-1])
            continue
        if faces and state.player(ME).hp > 0:
            break
        engine._step()
        if engine.finished:
            break
    assert faces, "求桃窗口必须真的开出来"
    offered = {
        action.skill_id
        for action in faces[0]
        if isinstance(action, ActivateSkill)
    }
    assert CAOZHI_JIUSHI_ID in offered, "濒死窗口里必须出现【酒诗】（主动 + 被动两半）"


def test_luoying_asks_under_its_own_name_even_when_the_move_belongs_to_another_skill() -> None:
    """报障 2：落英的亮牌弹窗被【悲歌】一类**别的技能名**污染。

    根因 = 手写询问没有把 `skill_id` 传给 `ask_selection`，投影退回帧上的短 id / 起因技能；
    修法 = 显式传本技能的全限定 id（投影 `_skill_of_query` 的第一档）。
    """
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools",):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import query_context

    club = SI_CLUB[0]
    state = _caozhi_state(CAOZHI, SeatSpec(hand=()), SeatSpec(hand=(club,)))
    engine = Engine(state, seed=5)
    engine.move_in_frame(
        None,
        state.refs((club,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=TARGET,
        actor=TARGET,
    )
    query = engine.pending
    assert query is not None and query.kind == "SELECT_CARDS"
    assert query.skill_id == CAOZHI_LUOYING_ID, (
        "这一问必须归属【落英】，否则标题 / 提示条会读成移动的起因技能"
    )
    context = query_context(engine, query) or {}
    assert context.get("requirement") == CATALOG[CAOZHI_LUOYING_ID].requirement


def test_chengzhang_and_level_two_jiushi_announce_their_visible_effects() -> None:
    """报障 3：觉醒 / 2 级翻面摸锦囊没有墨字与语音。

    判据 = 引擎的发动缓冲（`Engine.skill_activations`，表现层唯一入口）里那一条带
    ``ink=True``（墨字）；语音与墨字共用这条事件。
    """
    state = _caozhi_state(JIE_CAOZHI, SeatSpec(hand=()), phase=Phase.PREPARE)
    state.player(ME).caozhi_damage_points = 7
    engine = Engine(state, seed=17)
    for _ in range(600):
        query = engine.pending
        if query is not None:
            engine.submit(query.legal_actions[-1])
            continue
        engine._step()
        if engine.finished or state.phase is not Phase.PREPARE:
            break
    noted = {
        (note.skill_id, bool(note.ink)) for note in engine.skill_activations
    }
    assert (CHENGZHANG_ID, True) in noted, "成章觉醒必须进发动缓冲并亮墨字"

    # 2 级的「当你翻面时」：换一个干净局面，翻面后由下一次 _step 派发，再看缓冲。
    state = _caozhi_state(JIE_CAOZHI, SeatSpec(hand=()))
    state.player(ME).skill_levels[JIE_JIUSHI_ID] = 2
    engine = Engine(state, seed=23)
    engine.set_flipped(None, ME, True)
    for _ in range(20):
        if engine.pending is None:
            engine._step()
        else:
            engine.submit(engine.pending.legal_actions[-1])
        if any(note.skill_id == JIE_JIUSHI_ID for note in engine.skill_activations):
            break
    noted = {(note.skill_id, bool(note.ink)) for note in engine.skill_activations}
    assert (JIE_JIUSHI_ID, True) in noted, "2 级翻面摸锦囊必须进发动缓冲并亮墨字"

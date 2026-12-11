"""星甘宁票 01：**手牌等价区**（``SkillDef.hand_equivalent_zone`` + ``hand_like_cards``）。

规则原文：`三国杀详细规则.txt` §十五 L1529–L1531（「默认不能使用或打出，除非技能明文授权」）、
L1533（「不占用手牌上限，也不计入距离、攻击范围等计算」）、L1535（失去技能时置入弃牌堆）。
规格与裁定：`.scratch/xing-ganning/spec.md` §2（Q1A / Q2A / Q5A / Q7=B）与 §3（引擎设计）。

本票落四件事（细节见票面 `.scratch/xing-ganning/issues/01-hand-equivalent-zone.md`）：

1. **声明面**：``SkillDef.hand_equivalent_zone``（构造期 fail-closed：必须同时
   ``places_on_hero_card=True``）；
2. **唯一读口**：``hand_like_cards(state, seat)``——只认**存活实例** + 区持有者 == 座位 +
   区键序；纯读、不搬牌；
3. **五个消费点**（全部是「追加」，不改任何 ``tuple[Zone, ...]`` 形参）：出牌阶段 /
   四扇需要牌窗口 / 「提供一张 B」/ 丈八蛇矛源池 / 转化清单的区序；
4. **可见性**：Q5A（公开）+ Q7=B（只给 ``hand_equivalent_zone`` 开口）——判据唯一
   ``is_public_hero_zone``；``PlacementDecl.visibility`` 继续不读（界陆逊【谦逊】不变）。

**铃不是手牌**（Q1A / Q2A）：手牌数 / 上限 / 弃牌阶段 / 拆顺 / ``from_hand`` 帧戳全都不变，
【义绝】/【雄乱】的「不能使用或打出手牌」挡不住铃。本文件逐条钉住「只扩大候选来源」。
"""

from __future__ import annotations

from types import MappingProxyType

import pytest

from sgs.agents import heuristic as heuristic_scoring
from sgs.data import RuleConfig, load_content_pack
from sgs.effects import CarrierKind, hand_like_cards, legal_actions_for
from sgs.engine.game import _card_from_hand
from sgs.skills import (
    CATALOG,
    SkillDef,
    conversion_preactivations,
    hero_card_zone_key,
    is_public_hero_zone,
    transform_candidates,
)
from sgs.skills import catalog as catalog_module
from sgs.state import (
    CardMoveDelta,
    HeroCardZone,
    MoveReason,
    PlayCard,
    QueryKind,
    RespondContext,
    RespondMode,
    SkillSuppression,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    project,
)
from sgs.state.projection import _hero_zone_facts

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

JIE_QIANXUN = "hero.jie_luxun.qianxun"
"""界陆逊【谦逊】：**真的**放置类技能，但**没有**声明手牌等价——Q7=B 的反面钉子。"""

ZONE_A = "hero.fake_alpha.jinfan"
ZONE_B = "hero.fake_beta.jinfan"
"""两个合成的手牌等价区载体（真载体是 03 票的星甘宁【锦帆】；本票只测框架）。"""

NON_EQUIVALENT = "hero.fake_gamma.other"
"""合成反例：``places_on_hero_card=True`` 但**不**声明手牌等价（铃里没有这种区）。"""


def _zone_skill(skill_id: str, *, hand_equivalent: bool = True) -> SkillDef:
    """一个**合成**放置技能定义；``carrier=HERO``、非锁定（可被 ``ALL_NON_LOCKED`` 失效）。"""
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        places_on_hero_card=True,
        hand_equivalent_zone=hand_equivalent,
    )


@pytest.fixture
def zone_catalog(monkeypatch: pytest.MonkeyPatch) -> dict[str, SkillDef]:
    """把三个合成定义注入 ``CATALOG``（``resolve_instances`` 按表对象身份整批失效缓存）。"""
    table = {
        **CATALOG,
        ZONE_A: _zone_skill(ZONE_A),
        ZONE_B: _zone_skill(ZONE_B),
        NON_EQUIVALENT: _zone_skill(NON_EQUIVALENT, hand_equivalent=False),
    }
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(table))
    return table


def _add_zone(
    state, host: int, owner: int, skill_id: str, cards: tuple[int, ...]
) -> str:
    """直接构造一个放置区（区是**状态**：构造局面允许直接写，与 ``state.skill_state`` 同姿态）。"""
    key = hero_card_zone_key(owner, skill_id)
    state.player(host).hero_cards[key] = HeroCardZone(
        skill_id=skill_id, owner=owner, cards=list(cards)
    )
    return key


def _state(
    *,
    hands: tuple[tuple[int, ...], ...] = ((), ()),
    zones: tuple[tuple[int, int, str, tuple[int, ...]], ...] = (),
    granted: tuple[tuple[int, str], ...] = (),
    equip: tuple[int, ...] = (),
    turn_seat: int = 0,
):
    """两人局：``zones`` = ``(宿主, 放置者, 技能 id, 牌)``；``granted`` = ``(座位, 技能 id)``。

    牌堆 = 全副牌去掉已发到手牌 / 装备区 / 区里的牌（守恒断言要 108 张全在桌上）。
    """
    used = [card for hand in hands for card in hand]
    used += [card for _host, _owner, _skill, cards in zones for card in cards]
    used += list(equip)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=tuple(hands[0]), equip=tuple(equip)),
            SeatSpec(hand=tuple(hands[1])),
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=2),
    )
    for host, owner, skill_id, cards in zones:
        _add_zone(state, host, owner, skill_id, cards)
    for seat, skill_id in granted:
        state.player(seat).granted_skills.append(skill_id)
    return state


def _spare(count: int) -> tuple[int, ...]:
    """牌堆序里的前 ``count`` 张（只当牌号用，不关心牌名）。"""
    return deck_excluding(PACK)[:count]


# ---------------------------------------------------------------------------
# ① 阅读口：hand_like_cards 的三条判据（声明 + 存活实例 + zone.owner == seat）
# ---------------------------------------------------------------------------


def test_hand_like_cards_reads_only_live_declaring_zones(zone_catalog) -> None:
    """只有「声明了 ``hand_equivalent_zone`` 的存活实例」开的区进读口；区键序拼接。

    四条判据逐条钉住：声明（未声明的区一律不收）/ 存活实例（失去、失效即空）/
    ``zone.owner == seat``（不是宿主座位；跨座位的区也算放置者）/ 区键序（不是宿主序、
    不是插入序）。纯读：整局状态在调用前后逐字节相同。
    """
    a0, a1, b0, other, qianxun, seat1_own, cross = _spare(7)
    state = _state(
        zones=(
            (0, 0, ZONE_A, (a0, a1)),
            (0, 0, ZONE_B, (b0,)),
            (0, 0, NON_EQUIVALENT, (other,)),
            (0, 0, JIE_QIANXUN, (qianxun,)),
            (1, 1, ZONE_A, (seat1_own,)),
            # 跨座位的区：座位 1 的技能扣在座位 0 的武将牌上（宿主 ≠ 放置者）。
            (0, 1, ZONE_B, (cross,)),
        ),
        granted=((0, ZONE_A), (0, ZONE_B), (1, ZONE_A), (1, ZONE_B)),
    )

    before = state.model_dump(mode="json")
    assert hand_like_cards(state, 0) == (a0, a1, b0), (
        "座位 0：只收自己两个已声明技能开的区（区键序 alpha < beta），"
        "未声明的 NON_EQUIVALENT / 【谦逊】都不收"
    )
    assert hand_like_cards(state, 1) == (seat1_own, cross), (
        "座位 1：宿主 1 的区（键 1:hero.fake_alpha…）在前、扣在座位 0 上的跨座位区"
        "（键 1:hero.fake_beta…）在后——按**区键**拼，不是按宿主"
    )
    assert state.model_dump(mode="json") == before, "纯读：不搬牌、不建区、不改任何状态"

    # 失效（仍存活、但被 ALL_NON_LOCKED 挡在解析之外）⇒ 该座位的等价区全部不可用。
    state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id="hero.fake.suppressor")
    )
    assert hand_like_cards(state, 0) == (), "失效 ⇒ 如手牌般使用是技能效果 ⇒ 不可用"
    assert hand_like_cards(state, 1) == (seat1_own, cross), "失效只作用于被失效的座位"

    # 恢复失效后 → 失去技能 ⇒ 同样为空（区与牌都还在，见 HeroCardZone 的账本）。
    state.player(0).suppressed_skills.clear()
    assert hand_like_cards(state, 0) == (a0, a1, b0)
    state.player(1).lost_skills.append(ZONE_A)
    assert hand_like_cards(state, 1) == (cross,), "失去一条技能 ⇒ 只剩另一条技能的区"


# ---------------------------------------------------------------------------
# ② 消费点 1：出牌阶段的候选来源（手牌在后追加，原序不动）
# ---------------------------------------------------------------------------


def _face_uses(state, card_id: int) -> list[tuple]:
    """这一问里"用 ``card_id`` 这张实体牌"的候选（构造子 + 目标），按候选原序。"""
    return [
        (action.kind, action.targets)
        for action in legal_actions_for(
            state, 0, QueryKind.PLAY_PHASE, answers_seq=1
        )
        if isinstance(action, UseCard) and action.card.card_id == card_id
    ]


def test_a_jinfan_style_zone_card_is_a_play_phase_candidate(zone_catalog) -> None:
    """铃里的【杀】进 ``PLAY_PHASE`` 候选；**同一次询问**里手牌候选一条不变。

    "追加"的判据落在**同一次询问**上：同一个手牌候选集合在"有铃 / 无铃"两局里逐条相同
    （把铃并进候选不能顺手改掉手牌那一半——例如把它挤到别的次数档 / 目标池里去）。
    """
    zone_slash, hand_slash = cards_of_type(PACK, "slash")[:2]
    with_zone = _state(
        hands=((hand_slash,), ()),
        zones=((0, 0, ZONE_A, (zone_slash,)),),
        granted=((0, ZONE_A),),
    )
    without_zone = _state(hands=((hand_slash,), ()))

    zone_uses = _face_uses(with_zone, zone_slash)
    assert zone_uses == [("UseCard", (1,))], (
        "铃里的【杀】必须像手牌一样出现在出牌阶段（唯一合法目标 = 座位 1）"
    )
    assert _face_uses(with_zone, hand_slash) == _face_uses(without_zone, hand_slash), (
        "同一次询问里手牌候选一条不变（铃只**追加**，不改既有候选的构造子 / 目标 / 顺序）"
    )
    # "手牌在前 + 铃在后"是**生成序**，不是候选列表的次序：``legal_actions_for`` 恒按票 05
    # 的稳定键排序（牌 id 升序），两处来源的先后在那里被抹平。生成序由提供面 / 清单区序钉
    # （见 ``test_the_serpent_spear_takes_two_hero_zone_cards_as_a_slash`` 的 ``Step.zones``
    # 与 ``test_a_hand_like_zone_card_can_provide_a_named_card`` 的槽位序）。


# ---------------------------------------------------------------------------
# ③ 消费点 2：四扇需要牌窗口（闪 / 打出 / 无懈 / 求桃）
# ---------------------------------------------------------------------------


def test_a_jinfan_style_zone_card_is_a_dodge_and_respond_candidate(zone_catalog) -> None:
    """四扇窗口各一条：铃里的【闪】/=【杀】/【无懈可击】/【桃】分别成为该窗口的候选。

    走的是 ``_required_hand``（``_dodge`` / ``_respond``）与 ``_usable_hand``（求桃）两个
    既有闸门——铃在**同一份**牌名 / 禁令判据下进候选，不是"手牌之外另开一条通道"。
    """
    dodge, slash, nullify, peach = (
        cards_of_type(PACK, "dodge")[0],
        cards_of_type(PACK, "slash")[0],
        cards_of_type(PACK, "nullify")[0],
        cards_of_type(PACK, "peach")[0],
    )
    state = _state(
        zones=((0, 0, ZONE_A, (dodge, slash, nullify, peach)),),
        granted=((0, ZONE_A),),
    )

    def offered(kind: QueryKind, **kwargs) -> list[int]:
        return [
            action.card.card_id
            for action in legal_actions_for(state, 0, kind, answers_seq=1, **kwargs)
            if isinstance(action, (UseCard, PlayCard))
        ]

    assert offered(QueryKind.DODGE) == [dodge], "需要【闪】：铃里的【闪】进候选"
    assert offered(
        QueryKind.RESPOND,
        payload=RespondContext(
            cause=WindowCause.BARBARIAN_INVASION,
            required="slash",
            mode=RespondMode.PLAY,
        ),
    ) == [slash], "需要打出【杀】（南蛮入侵一类）：铃里的【杀】进候选"
    assert offered(
        QueryKind.RESPOND,
        payload=RespondContext(
            cause=WindowCause.NULLIFY, required="nullify", mode=RespondMode.USE
        ),
    ) == [nullify], "无懈窗口：铃里的【无懈可击】进候选"
    assert offered(QueryKind.PEACH, dying=0) == [peach], "濒死求【桃】：铃里的【桃】进候选"


# ---------------------------------------------------------------------------
# ④ 消费点 3 / 4 / 5：提供一张 B / 丈八蛇矛源池 / 转化清单的区序
# ---------------------------------------------------------------------------


def test_a_hand_like_zone_card_can_provide_a_named_card(zone_catalog) -> None:
    """「提供一张 B」：实体 B 那一趟之后追加铃，槽坐标 = ``locate(card_id)``（HERO 面）。

    顺序也是契约：手牌槽在前、铃槽在后（生成序直接决定选择面的铺法）。
    """
    from sgs.skills.flow import provide_face

    hand_slash, zone_slash = cards_of_type(PACK, "slash")[:2]
    state = _state(
        hands=((hand_slash,), ()),
        zones=((0, 0, ZONE_A, (zone_slash,)),),
        granted=((0, ZONE_A),),
    )
    slots, card_ids = provide_face(state, 0, "slash", (Zone.HAND,))

    assert card_ids == (hand_slash, zone_slash), "手牌槽在前、铃槽在后"
    assert [slot.ref for slot in slots] == [
        ZoneRef(Zone.HAND, 0),
        ZoneRef(Zone.HERO, 0, hero_card_zone_key(0, ZONE_A)),
    ], "铃槽的 ref 必须是 HERO 坐标（带 skill_instance），否则选择面画不出来 / 点不动"
    assert [slot.card.card_id for slot in slots] == [hand_slash, zone_slash]


def test_the_serpent_spear_takes_two_hero_zone_cards_as_a_slash(zone_catalog) -> None:
    """丈八蛇矛的源池 = 手牌 ∪ 铃：两张铃、或铃 + 手牌各一张，都能出转化【杀】。

    ``Step.zones`` 必须含 ``hero``（漏了就是死路：options 里有那张铃、zones 里没有 ⇒
    前端座位槽那一路拒绝点击）。手牌 + 铃时区序 = ``(hand, hero)``（手牌在前）。
    """
    spear = cards_of_type(PACK, "serpent_spear")[0]
    zone_a, zone_b, hand_slash = cards_of_type(PACK, "slash")[:3]

    def manifest_for(*, hand: tuple[int, ...], zone: tuple[int, ...]):
        state = _state(
            hands=(hand, ()),
            zones=((0, 0, ZONE_A, zone),) if zone else (),
            granted=((0, ZONE_A),) if zone else (),
            equip=(spear,),
        )
        actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
        transformed = transform_candidates(QueryKind.PLAY_PHASE, actions)
        return transformed, conversion_preactivations(state, 0, transformed)

    # ① 两张铃当【杀】
    transformed, manifest = manifest_for(hand=(), zone=(zone_a, zone_b))
    virtual_slashes = [
        set(action.card.virtual_sources)
        for action in transformed
        if isinstance(action, UseCard) and action.card.type == "slash"
    ]
    assert virtual_slashes == [{zone_a, zone_b}], (
        "两张铃当【杀】：虚拟【杀】的来源 = 那两张铃"
    )
    step = manifest["equip.serpent_spear"][0]
    assert (step.min, step.max) == (2, 2), "来源步恒要两张"
    assert tuple(step.zones) == (Zone.HERO,), (
        "Step.zones 必须含 hero：`_SOURCE_ZONE_ORDER` 漏了 HERO ⇒ options 里有那张铃却"
        "不在 zones 里，前端座位槽会拒绝点击（死路）"
    )
    assert set(map(int, step.pool[0].options)) == {zone_a, zone_b}

    # ② 铃 + 手牌各一张
    transformed, manifest = manifest_for(hand=(hand_slash,), zone=(zone_a,))
    virtual_slashes = [
        set(action.card.virtual_sources)
        for action in transformed
        if isinstance(action, UseCard) and action.card.type == "slash"
    ]
    assert virtual_slashes == [{hand_slash, zone_a}], "铃 + 手牌各一张也能出转化【杀】"
    step = manifest["equip.serpent_spear"][0]
    assert tuple(step.zones) == (Zone.HAND, Zone.HERO), "区序 = 手牌在前、铃在后"


def test_a_conversion_takes_a_hand_like_zone_card_as_its_source(zone_catalog) -> None:
    """区域默认（【武圣】：只写"一张红色牌"）与"手牌"（【倾国】）都收手牌等价区的牌。

    sp12 复盘项 1（用户 2026-12-12 裁定）：此前 ``_hand_equip`` 只并了"可用的牌堆顶"
    一段，铃里的红牌点不出转化【杀】、借来的手牌点不出【翊赞】。判据收到
    :func:`~sgs.effects.hand_like_sources`：能当普通牌使用的牌，也能当转化来源。
    """
    from sgs.skills.heroes import _hand, _hand_equip

    red = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit in ("heart", "diamond")
    )
    black = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit in ("spade", "club")
    )
    state = _state(
        zones=((0, 0, ZONE_A, (red, black)),),
        granted=((0, ZONE_A), (0, "hero.guanyu.wusheng")),
    )

    assert red in _hand_equip(state, 0), "区域默认（手牌 ∪ 装备）之外还要收铃"
    assert black in _hand(state, 0), '牌面明写"手牌"的技能同样收铃'

    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    transformed = transform_candidates(QueryKind.PLAY_PHASE, actions)
    wusheng = [
        action
        for action in transformed
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and set(map(int, action.card.virtual_sources)) == {red}
    ]
    assert wusheng, "铃里的红牌能当【武圣】的来源（区域默认 + 三段额外来源）"
    step = conversion_preactivations(state, 0, transformed)["hero.guanyu.wusheng"][0]
    assert tuple(step.zones) == (Zone.HERO,), (
        "来源步的 zones 必须含 hero：否则前端座位槽拒绝点铃（与丈八同一条死路）"
    )


# ---------------------------------------------------------------------------
# ⑤ 铃**不是**手牌（Q1A / Q2A）：手牌数 / 义绝 / from_hand 帧戳
# ---------------------------------------------------------------------------


def test_the_hand_like_card_is_not_a_hand_card(zone_catalog) -> None:
    """Q1A / Q2A 的三条落点：不算手牌数、【义绝】不挡、``from_hand`` 为假。

    铃仍然能用（出牌阶段候选照常），只是它的身份不是手牌——三条各钉一条，避免下一个人
    把它"顺手"塞进 ``hand`` 或 ``_uses_hand_card``。
    """
    from sgs.effects import hand_count

    zone_slash, hand_slash = cards_of_type(PACK, "slash")[:2]

    # ① 手牌数为 0 时仍可用（铃不在 hand 里）。
    zone_only = _state(
        zones=((0, 0, ZONE_A, (zone_slash,)),), granted=((0, ZONE_A),)
    )
    assert hand_count(zone_only, zone_only.player(0)) == 0, "铃不计入手牌数"
    assert _face_uses(zone_only, zone_slash) == [("UseCard", (1,))], (
        "手牌数为 0 也要能用铃"
    )

    # ② 【义绝】的「不能使用或打出手牌」不挡铃（Q2A）：手牌候选消失、铃候选还在。
    both = _state(
        hands=((hand_slash,), ()),
        zones=((0, 0, ZONE_A, (zone_slash,)),),
        granted=((0, ZONE_A),),
    )
    both.player(0).hand_card_prohibition_sources = ("hero.jie_guanyu.yijue",)
    assert _face_uses(both, hand_slash) == [], "禁令生效时手牌照常被挡（对照臂）"
    assert _face_uses(both, zone_slash) == [("UseCard", (1,))], (
        "铃不在手牌区 ⇒ _uses_hand_card 判假 ⇒ 【义绝】/【雄乱】挡不住它"
    )

    # ③ `from_hand` 帧戳为 False（界【涯角】一类"从手牌"的钩子不看铃）。
    assert _card_from_hand(both, 0, both.card(zone_slash)) is False, "铃不是手牌"
    assert _card_from_hand(both, 0, both.card(hand_slash)) is True, "对照臂：真手牌为真"


# ---------------------------------------------------------------------------
# ⑥ 没声明 ⇒ 恒空（既有对局零变化的机械保证）
# ---------------------------------------------------------------------------


def test_a_named_card_zone_contributes_nothing_when_no_skill_declares_it(
    zone_catalog,
) -> None:
    """未声明 ``hand_equivalent_zone`` 的区一条候选都不追加：读口恒空、候选面照旧。

    两面都钉：合成的 ``places_on_hero_card=True`` 但未声明的区，与**真实**的【谦逊】区。
    这条是"既有 47 条金录像逐字节不变"的机械前提——没有载体时五个消费点各追加 0 条。
    """
    slash = cards_of_type(PACK, "slash")[0]

    synthetic = _state(
        zones=((0, 0, NON_EQUIVALENT, (slash,)),),
        granted=((0, NON_EQUIVALENT),),
    )
    assert is_public_hero_zone(NON_EQUIVALENT) is False
    assert hand_like_cards(synthetic, 0) == ()
    assert _face_uses(synthetic, slash) == [], "未声明的区不进任何使用候选"

    real = _state(zones=((0, 0, JIE_QIANXUN, (slash,)),))
    assert is_public_hero_zone(JIE_QIANXUN) is False
    assert hand_like_cards(real, 0) == ()
    assert _face_uses(real, slash) == []


# ---------------------------------------------------------------------------
# ⑦ 可见性（Q5A / Q7=B）：公开的铃对非宿主也给牌面；【谦逊】仍只给宿主
# ---------------------------------------------------------------------------


def test_a_hand_equivalent_zone_is_public_even_for_other_seats(zone_catalog) -> None:
    """``_hero_zone_facts`` 对**非宿主**也给出公开铃区的牌面；``PlayerView.hero_zone_cards`` 同步。

    同座位的【谦逊】区仍只给张数（Q7=B 只给铃开口），两条判据在同一份 facts 里并排出现。
    """
    from sgs.state.projection import _move_faces_public

    public = cards_of_type(PACK, "slash")[:2]
    qianxun_card = cards_of_type(PACK, "peach")[0]
    state = _state(
        zones=(
            (1, 1, ZONE_A, public),
            (1, 1, JIE_QIANXUN, (qianxun_card,)),
        ),
        granted=((1, ZONE_A),),
    )
    host = state.player(1)

    count, cards = _hero_zone_facts(state, host, with_faces=False)
    assert count == len(public) + 1, "张数照旧公开（跨实例求和）"
    assert {card.card_id for card in cards} == set(public), (
        "非宿主视角：公开铃区给牌面、同座位的【谦逊】区不给"
    )

    foreign = project(state, 0)
    assert foreign.players[1].hero_zone_count == len(public) + 1
    assert {card.card_id for card in foreign.hero_zone_cards} == set(public), (
        "PlayerView.hero_zone_cards 与非宿主 facts 同步（Q5A：铃的牌面是公开信息）"
    )
    own_view = project(state, 1)
    assert {card.card_id for card in own_view.hero_zone_cards} == {
        *public,
        qianxun_card,
    }, "宿主视角照旧看得见自己全部区"

    # 牌移动的公开性走同一判据：手牌 → 公开铃区 是公开的；→【谦逊】区 仍不公开。
    def placement(skill_id: str) -> bool:
        move = CardMoveDelta(
            cards=(),
            from_zone=ZoneRef(Zone.HAND, 1),
            to_zone=ZoneRef(Zone.HERO, 1, hero_card_zone_key(1, skill_id)),
            reason=MoveReason.PUT,
            owner=1,
        )
        return _move_faces_public(
            move,
            public[0],
            public_faces=frozenset(),
            concealed=frozenset(),
        )

    assert placement(ZONE_A) is True, "进公开铃区的移动，牌面对所有人公开（Q5A）"
    assert placement(JIE_QIANXUN) is False, "进【谦逊】区的移动照旧只给宿主（Q7=B 不改它）"


def test_a_suppressed_skill_keeps_the_zone_public_but_unusable(zone_catalog) -> None:
    """可见性 = 静态声明（失效后仍公开）；可用性 = 实例存活（失效后不可用）。两条判据分开。

    这正是票面 §1 的"失效只是不能用"：区还在牌上、牌面还是明置的，只是不能再当手牌用。
    """
    slash = cards_of_type(PACK, "slash")[0]
    state = _state(zones=((0, 0, ZONE_A, (slash,)),), granted=((0, ZONE_A),))
    state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id="hero.fake.suppressor")
    )

    assert is_public_hero_zone(ZONE_A) is True, "可见性不看实例存活（静态声明事实）"
    count, cards = _hero_zone_facts(state, state.player(0), with_faces=False)
    assert count == 1 and {card.card_id for card in cards} == {slash}, (
        "失效期间牌面对别人仍公开"
    )
    assert {card.card_id for card in project(state, 1).hero_zone_cards} == {slash}
    assert hand_like_cards(state, 0) == (), "可用性看实例存活：失效 ⇒ 不可用"
    assert _face_uses(state, slash) == [], "失效期间铃不进任何使用 / 打出的候选"

    state.player(0).suppressed_skills.clear()
    assert hand_like_cards(state, 0) == (slash,), "恢复失效后照常可用"
    assert _face_uses(state, slash) == [("UseCard", (1,))]


def test_qianxun_zone_stays_host_only(zone_catalog) -> None:
    """Q7=B 的反面钉子：数据里写着 ``public`` 的【谦逊】区**仍然只给宿主**。

    ``PlacementDecl.visibility`` 继续不读（2026-10 的"只认宿主"不变）。这条不是"顺手
    修好了谦逊"的证据：判据是 ``SkillDef.hand_equivalent_zone``，不是数据声明。
    """
    from sgs.data import PlacementVisibility, hero_placement_decl
    from sgs.state.projection import _move_faces_public

    slash = cards_of_type(PACK, "slash")[0]
    state = _state(zones=((1, 1, JIE_QIANXUN, (slash,)),))
    key = hero_card_zone_key(1, JIE_QIANXUN)

    assert hero_placement_decl(JIE_QIANXUN).visibility is PlacementVisibility.PUBLIC, (
        "数据里【谦逊】的放置区写着 public——但下面两条证明它**不决定**牌面可见性"
    )
    assert is_public_hero_zone(JIE_QIANXUN) is False
    assert _hero_zone_facts(state, state.player(1), with_faces=False) == (1, ()), (
        "非宿主视角：`(张数, ())`——牌面仍是本人的"
    )
    assert project(state, 0).hero_zone_cards == (), "他人视角不装【谦逊】区里的牌面"
    assert {card.card_id for card in project(state, 1).hero_zone_cards} == {slash}, (
        "宿主本人照常看得见"
    )

    move = CardMoveDelta(
        cards=(),
        from_zone=ZoneRef(Zone.HAND, 1),
        to_zone=ZoneRef(Zone.HERO, 1, key),
        reason=MoveReason.PUT,
        owner=1,
    )
    assert (
        _move_faces_public(
            move, slash, public_faces=frozenset(), concealed=frozenset()
        )
        is False
    ), "【谦逊】区里的牌面对第三方**不**公开（本票没有顺手改它）"


# ---------------------------------------------------------------------------
# ⑧ AI 信息通道：公开铃区的牌进守恒量的可见面（`docs/agents/ai-adaptation.md` §1 第 5 条）
# ---------------------------------------------------------------------------


def test_the_public_zone_cards_stay_inside_the_conserved_card_count(zone_catalog) -> None:
    """Q5A 的 AI 侧守恒量：公开区的牌面进"已出现的牌"，张数仍进守恒量 ⇒ 108 不掉。

    ``hero_zone_cards`` 是 ``exclude``（不进记录流），故**金录像不会替你报警**——这条断言
    是本票在 AI 信息通道上的唯一机械信号。同一次投影里【谦逊】区的牌面仍留在未知池里。
    """
    public = cards_of_type(PACK, "slash")[:2]
    qianxun_card = cards_of_type(PACK, "peach")[0]
    state = _state(
        zones=(
            (1, 1, ZONE_A, public),
            (1, 1, JIE_QIANXUN, (qianxun_card,)),
        ),
        granted=((1, ZONE_A),),
    )

    view = project(state, 0)
    assert heuristic_scoring._conserved_card_count(view) == 108, (
        "公开区的牌既在守恒量里（张数）、也在可见面里（牌面），不得重复计数或漏计"
    )
    faces = {card.card_id for card in heuristic_scoring._visible_card_faces(view)}
    assert set(public) <= faces, "公开铃区的牌是'已出现的牌'：AI 的未知池因此变小"
    assert qianxun_card not in faces, "【谦逊】区的牌面仍留在未知池里（Q7=B 只给铃开口）"

    host_view = project(state, 1)
    assert heuristic_scoring._conserved_card_count(host_view) == 108


# ---------------------------------------------------------------------------
# ⑨ 声明面 fail-closed
# ---------------------------------------------------------------------------


def test_hand_equivalent_zone_requires_a_placement_zone() -> None:
    """``hand_equivalent_zone=True`` 必须同时 ``places_on_hero_card=True``（构造期 ValueError）。"""
    with pytest.raises(ValueError, match="places_on_hero_card"):
        SkillDef(
            skill_id="hero.fake.bad",
            locked=False,
            carrier=CarrierKind.HERO,
            hand_equivalent_zone=True,
        )

    definition = _zone_skill(ZONE_A)
    assert definition.hand_equivalent_zone is True
    assert definition.places_on_hero_card is True

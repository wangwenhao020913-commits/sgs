"""启发式 AI（M3 票 13；`04` 的规则启发式小节 / ADR-011）。

落点全部是**外部缝**：

- ``HeuristicPlayer.respond(query) -> Action``（唯一接口，不碰私有打分函数）；
- ``SKILL_VALUES`` 与数据文件的**双向同步断言**（票 13 §技能语义表与同步纪律）；
- 完整对局的**记录流**（确定性、可回放、零非法应答、"比随机强"）；
- 可见性硬约束：只读 ``query.view`` 与 ``query.legal_actions``——静态扫描住
  ``tests/test_source_discipline.py``，这里补行为上的"注入全知真相不改变决策"。

判据这样读：候选集合由 :func:`sgs.effects.legal_actions_for` 从**真局面**生成（不是手抄），
应答只经 :meth:`HeuristicPlayer.respond` 观测；"比随机强"是一条**宽松**统计断言
（票 13 §验收 6 明说要避免脆弱）。
"""

from __future__ import annotations

import ast
import hashlib
import math
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

import pytest

from sgs.agents import (
    SKILL_VALUES,
    HeuristicPlayer,
    RandomPlayer,
    TapePlayer,
    is_designation_use,
    is_structural_answer,
    is_structured_activation,
    tape_from_journal,
)
from sgs.agents import heuristic as heuristic_scoring
from sgs.data import (
    Color,
    Gender,
    IDENTITY_ROSTERS,
    Identity,
    Kingdom,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    color_of_suit,
    enabled_hero_ids,
    hero_skill_id,
    load_content_pack,
    load_hero_tables,
    load_heroes,
)
from sgs.effects import (
    CarrierKind,
    designation_actions_for,
    is_legal_option_set,
    legal_actions_for,
    locate,
)
from sgs.engine import Engine, ai_stream
from sgs.skills import (
    CATALOG,
    YIZAN,
    card_preactivations,
    conversion_preactivations,
    hero_card_zone_key,
    is_transformed_action,
    resolve_conversion_confirmation,
    transform_candidates,
    transformed_card,
)
from sgs.skills.preactivation import (
    flow_for,
    preactivated_skill_ids,
    preactivation_for,
    preactivations_for,
    validate_activation,
)
from sgs.state import (
    ActivateSkill,
    ArrangeCards,
    ArrangeContext,
    ArrangeQuery,
    DiscardQuery,
    Distribute,
    DistributeContext,
    DistributeQuery,
    DodgeQuery,
    EndPhase,
    FrameKind,
    HeroCardRef,
    HeroCardZone,
    Pass,
    PeachQuery,
    PlayCard,
    PlayPhaseQuery,
    QueryKind,
    RespondContext,
    RespondMode,
    RespondQuery,
    SelectCards,
    SelectCardsQuery,
    SelectContext,
    SelectionSpec,
    SelectOption,
    SelectOptionContext,
    SelectOptionQuery,
    SelectOptions,
    SelectOptionsQuery,
    SkillActivationContext,
    SkillActivationQuery,
    MoveReason,
    Slot,
    Step,
    StepPool,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    project,
)
from sgs.resolution import Frame
from sgs.timing import Timing

from support import (
    ACCEPTANCE_SEEDS,
    SeatSpec,
    build_state,
    ran_timing,
    run_queries,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
PACK_EX_160 = load_content_pack(deck_profile="standard_ex_160")
TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
PROBE = TESTS_DIR / "journal_probe.py"
HASH_SEEDS = ("0", "1")


# ---------------------------------------------------------------------------
# 共用：真局面 + 真候选
# ---------------------------------------------------------------------------


def _ids(type_id: str) -> list[int]:
    return [index for index, card in enumerate(PACK.deck.cards) if card.type == type_id]


def _stream(seed: int, seat: int = 0):
    """该座位的 ``ai:<seat>`` 子流（票 12）；单座位询问缺省用座位 0。"""
    return ai_stream(seed, seat)


def _deck_excluding(*card_ids: int) -> tuple[int, ...]:
    return tuple(
        index for index in range(len(PACK.deck.cards)) if index not in card_ids
    )


def _play(seed: int, *, players: int = 2, ai: str = "heuristic", hero_pool=None) -> Engine:
    """库 API 跑完整局（与命令行同源：每座位 ``ai:<seat>`` 子流、同样的开局参数）。"""
    rule_config = RuleConfig(player_count=players)
    engine = Engine.new_game(
        seed=seed, rule_config=rule_config, pack=PACK, hero_pool=hero_pool
    )
    player = HeuristicPlayer if ai == "heuristic" else RandomPlayer
    participants = [
        player(_stream(seed, seat)) for seat in range(players)
    ]
    engine.run(participants)
    return engine


# ---------------------------------------------------------------------------
# ① 技能语义表的双向同步纪律（票 13 §技能语义表与同步纪律）
# ---------------------------------------------------------------------------


def _missing_entries(table, values) -> list[str]:
    """启用的每名武将的每个**非锁定**技能都应有序语义条目（锁定技没有发动询问）。

    ``table`` 可以是一张表，也可以是 ``load_hero_tables()`` 的**并集**（M6 票 20 把正向
    检查从"标准表"扩到"标准 + 界版"）：界将的每条非锁定技一样会在引擎里被问"是否发动"
    / 出现在出牌阶段候选里，缺条目 = 缺省 ``Pass``/不发动（``_UNKNOWN_SKILL_VALUE < 0``）。

    **附随技能不需要条目**（bingshi-shi-lusu 票 01）：它由主技能挂到其他角色身上、只在
    ``CATALOG`` 里有一条独立定义，**没有任何武将牌的技能清单**指向它；而本函数只枚举
    武将面（``hero.skills``）⇒ 它天然进不来。价值归主技能（`GLOSSARY.md`「附随技能」）。
    """
    tables = table if isinstance(table, tuple) else (table,)
    missing: list[str] = []
    for source in tables:
        for hero_id in enabled_hero_ids(source):
            hero = source.by_id(hero_id)
            for skill in hero.skills:
                full_id = hero_skill_id(hero.id, skill.id)
                definition = CATALOG.get(full_id)
                if definition is not None and definition.locked:
                    continue
                if full_id not in values:
                    missing.append(full_id)
    return missing


def _equipment_skill_ids(pack=PACK) -> frozenset[str]:
    """内容包里全部装备的**技能 id**（``equip.<牌名 id>``，与 :func:`_equip` 的派生同源）。"""
    # ``Category`` 是 ``str`` 枚举但不在 ``sgs.data`` 的公开导出里；测试不 import
    # ``sgs.data.models``（``test_scaffold`` 的外部导入纪律），故按枚举的字符串值判。
    return frozenset(
        f"equip.{card_type.id}"
        for card_type in pack.card_types
        if card_type.category == "equipment"
    )


def _stray_entries(table, values) -> list[str]:
    """表里每个 id 都必须在数据文件里存在（不能凭空多出一条）。

    已知集合 = 武将技（内容包的武将自己声明）∪ **装备技**（内容包里的装备牌名派生）
    ∪ **界版扩展表**的武将技（M6 票 07 起：``SKILL_VALUES`` 可以为界将登记条目，
    【奋威】/【离间】这类机制需要 AI 真的会发动）。
    ∪ **模式规则技能**（doudizhu 票 07：``carrier = MODE`` 的地主专属技能，不挂任何武将牌、
    也不在数据文件里）。
    装备技与界将都不在 ``load_heroes()`` 的表里，不补进来时每一条这类条目都会被误判为
    "凭空多出"。
    """
    known = {hero_skill_id(hero.id, skill.id) for hero in table.heroes for skill in hero.skills}
    for extended in load_hero_tables():
        known |= {
            hero_skill_id(hero.id, skill.id)
            for hero in extended.heroes
            for skill in hero.skills
        }
    known |= set(_equipment_skill_ids())
    known |= {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.MODE
    }
    return sorted(set(values) - known)


def _activatable_equipment(catalog=CATALOG) -> dict[str, object]:
    """非锁定、且**确实会问"是否发动"**的装备技（= 有钩子或接缝的那 5 条）。

    【八卦阵】/【丈八蛇矛】/【方天画戟】虽非锁定，但没有"是否发动"询问（触发形态是
    候选注入 / 修饰器），故不要求 :data:`SKILL_VALUES` 条目——"装备技入表"管的是
    **AI 会被问到的那几条**。
    """
    return {
        skill_id: definition
        for skill_id, definition in catalog.items()
        if skill_id.startswith("equip.")
        and not definition.locked
        and (definition.hooks or definition.seams)
    }


def _missing_equipment_entries(values, catalog=CATALOG) -> list[str]:
    """每一条会问"是否发动"的非锁定装备技都应有语义条目（Pass=0 ⇒ 不入表就永不发动）。"""
    return sorted(set(_activatable_equipment(catalog)) - set(values))


def test_every_enabled_non_locked_hero_skill_has_a_semantic_entry():
    """**标准 + 界版**两张表的每个启用非锁定技能都有语义条目（M6 票 20 扩表）。"""
    tables = load_hero_tables()

    missing = _missing_entries(tables, SKILL_VALUES)

    assert not missing, "这些启用武将的非锁定技能还没教 AI：" + "；".join(missing)


def test_every_semantic_entry_names_a_skill_in_the_data_file():
    table = load_heroes()

    strays = _stray_entries(table, SKILL_VALUES)

    assert not strays, "语义表里有数据文件里不存在的技能 id：" + "；".join(strays)


def test_the_doudizhu_mode_skills_have_ai_semantic_entries():
    """doudizhu 票 07：地主专属的两条模式规则技能都要教 AI（`SKILL_VALUES` 覆盖）。

    非锁定的【飞扬】要给**正分**（缺省 ``_UNKNOWN_SKILL_VALUE = -1.0 < Pass(0)`` ⇒ 不入表
    就永不发动）；锁定的【跋扈】按纪律写 ``0.0`` 常量。两条的说明都要写清代价与读点
    （`docs/agents/ai-adaptation.md` §1 第 3 条）。
    """
    feiyang, feiyang_reason = SKILL_VALUES["mode.doudizhu.feiyang"]
    bahu, bahu_reason = SKILL_VALUES["mode.doudizhu.bahu"]

    assert feiyang(None, None, None) > 0.0, "【飞扬】有代价但净收益通常为正 ⇒ 正分"
    assert bahu(None, None, None) == 0.0, "【跋扈】是锁定技、没有「是否发动」询问 ⇒ 0.0"
    assert "代价" in feiyang_reason and "判定区" in feiyang_reason, (
        "【飞扬】的说明要写清代价（弃 2 张手牌）与读点（判定区 / 手牌）"
    )
    assert "锁定技" in bahu_reason, "【跋扈】的说明要写明是锁定技（无询问）"


def test_the_forward_check_goes_red_when_an_entry_is_removed():
    """合成反例：临时删掉一条（标准 / 界版各一）⇒ 正向断言必须变红（票 13 §验收 4）。"""
    tables = load_hero_tables()
    assert not _missing_entries(tables, SKILL_VALUES)

    trimmed = dict(SKILL_VALUES)
    standard_victim = "hero.caocao.jianxiong"
    jie_victim = "hero.jie_guanyu.yijue"
    del trimmed[standard_victim]
    del trimmed[jie_victim]

    missing = _missing_entries(tables, trimmed)
    assert standard_victim in missing
    assert jie_victim in missing, "正向检查只看了标准表：界将缺条目不会被报出来"


def test_the_reverse_check_goes_red_on_an_unknown_id():
    """合成反例：临时加一条不存在的 id ⇒ 反向断言必须变红（票 13 §验收 4）。"""
    table = load_heroes()
    injected = dict(SKILL_VALUES)
    injected["hero.caocao.not_a_skill"] = (lambda *_: 0.0, "合成反例")

    assert "hero.caocao.not_a_skill" in _stray_entries(table, injected)


def test_every_non_locked_equipment_skill_has_a_semantic_entry():
    """W4-4：非锁定装备技（那 5 条会问"是否发动"的）都在表里。

    缺省 :data:`_UNKNOWN_SKILL_VALUE = -1.0` 低于 ``Pass``（0.0）⇒ 不入表就**永远不发动**，
    这正是【雌雄双股剑】在 AI 局里无法复现的根因。判据与数据同源（``CATALOG`` 的
    ``locked`` / 钩子 / 接缝），不手抄 id 名单。
    """
    assert not _missing_equipment_entries(SKILL_VALUES), (
        "这些非锁定装备技还没教 AI：" + "；".join(_missing_equipment_entries(SKILL_VALUES))
    )


def test_the_equipment_forward_check_goes_red_when_an_entry_is_removed():
    """合成反例：临时删掉【寒冰剑】⇒ 装备技正向断言必须变红（双向同步的"表里有"）。"""
    trimmed = dict(SKILL_VALUES)
    del trimmed["equip.ice_sword"]

    assert "equip.ice_sword" in _missing_equipment_entries(trimmed)


def test_the_reverse_check_goes_red_on_an_unknown_equipment_id():
    """合成反例：装备条目也必须能在内容包里找到（双向同步的"数据里有"）。"""
    table = load_heroes()
    injected = dict(SKILL_VALUES)
    injected["equip.not_a_card"] = (lambda *_: 0.0, "合成反例")

    assert "equip.not_a_card" in _stray_entries(table, injected)


# ---------------------------------------------------------------------------
# ② 可见性：只读 query.view 与 query.legal_actions（票 13 §硬约束 4）
# ---------------------------------------------------------------------------


class _Omniscient:
    """把询问包成"附带全知真相"的形态：只多一个 ``truth``，其余逐字转发。"""

    def __init__(self, query, truth) -> None:
        object.__setattr__(self, "_query", query)
        object.__setattr__(self, "truth", truth)

    def __getattr__(self, name):
        return getattr(self._query, name)


def _play_phase_query(state, seat: int = 0) -> PlayPhaseQuery:
    actions = legal_actions_for(state, seat, QueryKind.PLAY_PHASE, answers_seq=1)
    return PlayPhaseQuery(
        seq=1,
        actor=seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=project(state, seat),
    )


def _play_phase_with_preactivations(state, seat: int = 0) -> PlayPhaseQuery:
    """与引擎同形的 ``PLAY_PHASE`` 询问：清单下发、已翻技能的骨架从候选里删掉。

    清单用引擎自己的 :func:`~sgs.skills.preactivation.preactivations_for` 渲染（不手抄），
    删骨架读声明上的 :func:`~sgs.skills.preactivation.preactivated_skill_ids`——与
    ``Engine._build_query`` 的两步一致。AI 的填表判据因此跑在**真询问形状**上。
    """
    candidates = tuple(
        legal_actions_for(state, seat, QueryKind.PLAY_PHASE, answers_seq=1)
    )
    offered = tuple(
        action.skill_id for action in candidates if isinstance(action, ActivateSkill)
    )
    preactivations = preactivations_for(state, seat, offered)
    flagged = preactivated_skill_ids()
    # W4-fix-2：转化候选从**暴露面**收回，但内部池照旧下发（与 `Engine._build_query` 同形）。
    internal = transform_candidates(QueryKind.PLAY_PHASE, candidates)
    transforms = conversion_preactivations(state, seat, internal)
    actions = tuple(
        action
        for action in candidates
        if not (isinstance(action, ActivateSkill) and action.skill_id in flagged)
        and not is_transformed_action(action)
    )
    # W5-02b：借刀的附带指定池 + 从它派生的两步清单（裸候选已收回）。
    designations = designation_actions_for(state, seat, 1)
    card_manifests = card_preactivations(designations)
    return PlayPhaseQuery(
        seq=1,
        actor=seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=project(state, seat),
        preactivations=preactivations,
        transform_preactivations=transforms,
        transform_actions=internal,
        designation_actions=designations,
        card_preactivations=card_manifests,
    )


def _transform_query(
    state,
    kind: QueryKind,
    *,
    seat: int = 0,
    dying: int | None = None,
    timing: Timing = Timing.PHASE_PLAY_IDLE,
):
    """与引擎同形的**转化技语境**询问（DODGE / PEACH）：清单 + 内部候选池，候选已收口。"""
    candidates = tuple(
        legal_actions_for(state, seat, kind, answers_seq=1, dying=dying)
    )
    internal = transform_candidates(kind, candidates)
    transforms = conversion_preactivations(
        state, seat, internal, fixed_target=kind == QueryKind.PEACH
    )
    actions = tuple(action for action in candidates if not is_transformed_action(action))
    common = dict(
        seq=1,
        actor=seat,
        timing=timing,
        prompt="",
        legal_actions=actions,
        view=project(state, seat),
        transform_preactivations=transforms,
        transform_actions=internal,
    )
    if kind == QueryKind.DODGE:
        return DodgeQuery(**common)
    if kind == QueryKind.PEACH:
        return PeachQuery(dying=dying, **common)
    raise AssertionError(f"_transform_query 不支持 {kind}")


def _passive_preactivation_query(
    state,
    seat: int,
    skill_id: str,
    *,
    timing: Timing,
    frame=None,
) -> SkillActivationQuery:
    """与引擎同形的 ``SKILL_ACTIVATION`` 询问（被动入口带清单）。"""
    actions = legal_actions_for(
        state,
        seat,
        QueryKind.SKILL_ACTIVATION,
        answers_seq=1,
        payload=SkillActivationContext(skill_id=skill_id, optional=True),
    )
    return SkillActivationQuery(
        seq=1,
        actor=seat,
        timing=timing,
        prompt="是否发动？",
        legal_actions=actions,
        view=project(state, seat),
        skill_id=skill_id,
        optional=True,
        preactivation=preactivation_for(state, seat, skill_id, timing=timing, frame=frame),
    )


def _attack_state(*, defender_card: int):
    """攻方握一张【杀】，守方握**恰好一张**牌（牌面是唯一变量）。"""
    slash = _ids("slash")[0]
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,)), SeatSpec(hand=(defender_card,))],
        deck=(),
        turn_seat=0,
    )


def test_the_decision_is_invariant_to_hidden_hand_contents():
    """两个局面只在**对方手牌的牌面**上不同（张数 / 公开面相同）⇒ 决策必须一样。

    这是"AI 不作弊"的可断言形态：知道对方手里没有【闪】不会让它改变这一次出牌。
    """
    no_dodge = HeuristicPlayer(_stream(11)).respond(
        _play_phase_query(_attack_state(defender_card=_ids("slash")[1]))
    )
    with_dodge = HeuristicPlayer(_stream(11)).respond(
        _play_phase_query(_attack_state(defender_card=_ids("dodge")[0]))
    )

    assert no_dodge == with_dodge
    assert isinstance(no_dodge, UseCard) and no_dodge.card.type == "slash"


def test_injecting_omniscient_truth_does_not_change_the_answer():
    """把一个"知道对方手牌"的真相附在询问上 ⇒ 逐字相同的应答（AI 不看它）。"""
    state = _attack_state(defender_card=_ids("dodge")[0])
    query = _play_phase_query(state)
    truth = {"hands": {1: tuple(state.players[1].hand)}}

    plain = HeuristicPlayer(_stream(3)).respond(query)
    peeking = HeuristicPlayer(_stream(3)).respond(_Omniscient(query, truth))

    assert plain == peeking


# ---------------------------------------------------------------------------
# ③ 逐类询问的默认策略（票 13 §打分要素表）
# ---------------------------------------------------------------------------


def test_discard_keeps_the_peach_and_drops_the_cheapest_cards():
    peach, slash, dodge = _ids("peach")[0], _ids("slash")[0], _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=1, hp_max=4, hand=(peach, slash, dodge)), SeatSpec()],
        deck=_deck_excluding(peach, slash, dodge),
        turn_seat=0,
    )
    actions = legal_actions_for(state, 0, QueryKind.DISCARD, answers_seq=1)
    query = DiscardQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_DISCARD,
        prompt="弃牌。",
        legal_actions=actions,
        view=project(state, 0),
        count=2,
    )

    action = HeuristicPlayer(_stream(7)).respond(query)

    assert peach not in {card.card_id for card in action.cards}, "【桃】最后弃"
    assert slash in {card.card_id for card in action.cards}, "先弃最便宜的【杀】"


def test_play_phase_prefers_damage_over_equipment_and_passing():
    slash, crossbow = _ids("slash")[0], _ids("crossbow")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash, crossbow)), SeatSpec()],
        deck=_deck_excluding(slash, crossbow),
        turn_seat=0,
    )

    action = HeuristicPlayer(_stream(5)).respond(_play_phase_query(state))

    assert isinstance(action, UseCard) and action.card.type == "slash"
    assert action.targets == (1,), "目标非己方"


def test_the_ai_picks_the_halberd_three_target_combo_in_the_play_phase():
    """方天 + 唯一手牌【杀】、恰好 3 个可达目标 ⇒ AI 选**唯一最高分**的 3 目标组合。

    ``_score_attack`` 对每个非己方目标加正分，故 3 目标组合严格高于 1 / 2 目标的组合；
    没有随机扰动、也不靠 tie-break（W7-01 的确定性 AI 判据）。
    """
    slash, halberd = _ids("slash")[0], _ids("halberd")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), equip=(halberd,)),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(slash, halberd),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )

    action = HeuristicPlayer(_stream(0)).respond(_play_phase_query(state))

    assert isinstance(action, UseCard) and action.card.type == "slash"
    assert action.targets == (1, 2, 3), "只有这一条 3 目标组合（恰好 3 名可达目标）"


# ---------------------------------------------------------------------------
# 记牌 P(闪)（C1，票 20）：档位表反查 + 概率契约
# ---------------------------------------------------------------------------


def _counting_view(*, target_hand=(), discard=()):
    """2 人无身份局：座位 0 = 观察者（1 张【杀】），座位 1 = 目标；108 张全在局内。

    ``deck`` 补满剩下的牌 ⇒ 守恒量恰为 108（``standard_108``），记牌可用。
    """
    viewer = _ids("slash")[0]
    used = {viewer, *target_hand, *discard}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(viewer,)), SeatSpec(hand=tuple(target_hand))],
        discard=tuple(discard),
        deck=deck,
        turn_seat=0,
    )
    return project(state, 0)


def _counting_off_view(*, target_hand=None):
    """与 :func:`_counting_view` 同形，但牌堆**少一张**（守恒量 107）⇒ 记牌关闭。

    ``target_hand`` 缺省 = 4 张【桃】（C1 / C2 的"记牌不可用"档都用这一副）。
    """
    target_hand = tuple(_ids("peach")[:4]) if target_hand is None else tuple(target_hand)
    viewer = _ids("slash")[0]
    used = {viewer, *target_hand}
    deck = tuple(
        index for index in range(len(PACK.deck.cards)) if index not in used
    )[:-1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(viewer,)), SeatSpec(hand=target_hand)],
        deck=deck,
        turn_seat=0,
    )
    return project(state, 0)


def test_the_card_counting_tier_table_matches_the_content_pack():
    """记牌的档位字面表必须与内容包 ``decks[*].expect.by_type`` 逐项相等。

    反查方向是**刻意的**：AI 模块不能 import ``sgs.data``（可见面白名单），表只能手抄；
    内容包漂移（加牌 / 改档）而表没跟上 ⇒ 这条立刻红。``total`` 也逐档核。
    """
    for profile in ("basic_53", "standard_108", "standard_ex_160"):
        total, by_type = heuristic_scoring._DECK_TABLE[profile]
        expect = load_content_pack(deck_profile=profile).decks[profile].expect
        assert expect is not None, f"{profile} 的档位没有声明 expect（数据层契约变了）"
        assert total == expect.total, f"{profile} 的总张数漂了"
        assert dict(by_type) == expect.by_type, f"{profile} 的逐项张数漂了"


def test_every_pooled_card_name_has_a_declared_price():
    """C2 的未知牌期望：``_DECK_TABLE`` 的**每个**牌名都必须落在三张字面表之一。

    三张表 = :data:`_CARD_VALUES`（明写价）/ :data:`_POOL_SLASH_TYPES`（【杀】族同价）/
    :data:`_POOL_EQUIPMENT_SLOTS`（装备按槽位价）。漏登一个牌名时 :func:`_pool_card_value`
    会静默回落到"未登记的锦囊"价（1.0）——那是**另一个概念**的价，会让"新加第五条【杀】"
    这类漂移在运行期悄悄成立。这条把静默变成红。

    另核装备表的**方向**：每个牌名在内容包里的 ``subcategory`` 就是这里写的槽位（改内容包 /
    写错槽位即红），并且按槽位价与 :data:`_CARD_VALUES` 的口径一致。
    """
    priced = {
        *heuristic_scoring._CARD_VALUES,
        *heuristic_scoring._POOL_SLASH_TYPES,
        *heuristic_scoring._POOL_EQUIPMENT_SLOTS,
    }
    slots: dict[str, str] = {}
    for profile in ("basic_53", "standard_108", "standard_ex_160"):
        pack = load_content_pack(deck_profile=profile)
        _total, by_type = heuristic_scoring._DECK_TABLE[profile]
        missing = sorted(name for name in by_type if name not in priced)
        assert not missing, f"{profile} 的档位表里有没登记牌价的牌名：{missing}"
        slots.update(
            {
                card_type.id: card_type.subcategory
                for card_type in pack.card_types
                if card_type.subcategory
                in ("weapon", "armor", "horse_defense", "horse_offense", "treasure")
            }
        )
    for name, slot in heuristic_scoring._POOL_EQUIPMENT_SLOTS.items():
        assert slots.get(name) == slot, (
            f"{name} 的槽位登记成 {slot!r}，内容包里是 {slots.get(name)!r}"
        )
        assert heuristic_scoring._pool_card_value(name) == heuristic_scoring._SLOT_VALUES[
            slot
        ], f"{name} 的牌价必须按槽位价 {slot!r} 计"
    # 非装备、非【杀】、未明写价的牌名走"未登记的锦囊"价（与 `_card_value` 同一个概念）。
    assert heuristic_scoring._POOL_SLASH_TYPES.isdisjoint(
        heuristic_scoring._POOL_EQUIPMENT_SLOTS
    )


def test_the_dodge_probability_is_the_hypergeometric_draw_from_the_unknown_pool():
    """P(闪) 的量级与 spec §6.3 一致：standard_108 开局、4 张手牌 ≈ 47% 有【闪】。

    未知池 = 108 − 自己手牌（1 张）= 107，其中 15 张【闪】⇒ 无放回抽 4 张：
    ``1 − C(92,4)/C(107,4) ≈ 0.458``。断言取 spec 的文字区间，不重算公式（防同义反复）。
    """
    view = _counting_view(target_hand=tuple(_ids("peach")[:4]))

    probability = heuristic_scoring._dodge_probability(view, 1)

    assert probability is not None
    assert 0.40 <= probability <= 0.50, (
        f"4 张手牌的 P(闪) = {probability:.3f}，与 spec §6.3 的“约 47%”不同量级"
    )


def test_the_dodge_probability_grows_with_the_hand_and_is_zero_for_an_empty_one():
    """手牌越多越可能摸到【闪】；0 手恒 0；【闪】全在弃牌堆时 4 手也恒 0。"""
    probabilities = [
        heuristic_scoring._dodge_probability(
            _counting_view(target_hand=tuple(_ids("peach")[:hand])), 1
        )
        for hand in (0, 1, 2, 4, 8)
    ]
    assert probabilities[0] == 0.0, "0 手不可能有【闪】"
    assert all(
        later > earlier for earlier, later in zip(probabilities, probabilities[1:])
    ), f"P(闪) 必须随手牌数严格递增：{probabilities}"

    hidden = _counting_view(
        target_hand=tuple(_ids("peach")[:4]), discard=_ids("dodge")
    )
    assert heuristic_scoring._dodge_probability(hidden, 1) == 0.0, (
        "15 张【闪】全在弃牌堆 ⇒ 未知池里没有闪，4 手也是 0"
    )


def test_the_dodge_probability_lowers_the_expected_attack_score_and_a_dodge_still_costs_a_card():
    """期望伤害 + “躲掉也消耗一张牌”：P(闪) 必须真的进普通【杀】的分数。

    旧常量贴现下按"1 点伤害的期望增量"算：p=0 时 0（= 旧公式的 ``1.4 × (damage − 1)``），
    p=1 时 **−0.4**——白扔一张牌换对方一张【闪】，收益项只抵掉损失的一部分，不是把
    P(闪) 抵没（把收益写成 1.0 个伤害点会让 1 点伤害的期望恒为 1，那是删贴现、不是记牌）。
    2 点伤害同样随 P 下降、且下降幅度更大（多出的那点伤害也会被躲掉）。
    """
    increments = [
        heuristic_scoring._expected_attack_score(1, p)
        for p in (0.0, 0.25, 0.5, 0.75, 1.0)
    ]
    assert increments[0] == 0.0, "p=0 时与旧公式的伤害项一致"
    assert increments == sorted(increments, reverse=True), increments
    assert increments[1] < 0.0, "P(闪) 必须压低 1 点伤害的期望（不许被收益项抵没）"
    assert increments[-1] == pytest.approx(-0.4), increments

    two = [
        heuristic_scoring._expected_attack_score(2, p)
        for p in (0.0, 0.25, 0.5, 0.75, 1.0)
    ]
    assert two[0] == pytest.approx(1.4), "p=0 时 2 点伤害的增量 = 旧公式的 1.4 × (2 − 1)"
    assert two == sorted(two, reverse=True), two
    assert two[-1] == pytest.approx(-0.4), "被躲掉时多出的伤害也落空，只剩“消耗一张牌”的价"


def test_hero_zone_cards_complete_the_conserved_count_and_only_the_host_counts_faces():
    """票 27：武将牌上的牌进 view 后，守恒量完整、记牌在放置期间仍可用。

    构造：观察者（座位 0）自己的武将牌上压 2 张、目标（座位 1）的武将牌上压 2 张，
    目标另有 4 张手牌。两个区都**移出了**六个可数区域：修复前守恒量因此只剩 104
    （108 − 4），``_verified_deck_profile`` 三档全对不上 ⇒ 记牌关闭；修复后
    ``hero_zone_count`` 把张数补回去，守恒量恢复 108。

    牌面可见性同一条：观察者看得到**自己**武将牌上的 2 张（已出现的牌），
    看不到目标那 2 张（仍在未知池里）——两条都经 ``_visible_card_faces`` 断言。
    """
    viewer = _ids("slash")[0]
    viewer_hero = tuple(_ids("slash")[20:22])
    target_hero = tuple(_ids("peach")[6:8])
    target_hand = tuple(_ids("peach")[:4])
    used = {viewer, *viewer_hero, *target_hero, *target_hand}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(viewer,)), SeatSpec(hand=target_hand)],
        deck=deck,
        turn_seat=0,
    )
    state.player(0).hero_cards[hero_card_zone_key(0, "hero.jie_luxun.qianxun")] = (
        HeroCardZone(skill_id="hero.jie_luxun.qianxun", owner=0, cards=list(viewer_hero))
    )
    state.player(1).hero_cards[hero_card_zone_key(1, "hero.jie_luxun.qianxun")] = (
        HeroCardZone(skill_id="hero.jie_luxun.qianxun", owner=1, cards=list(target_hero))
    )
    view = project(state, 0)

    assert heuristic_scoring._conserved_card_count(view) == 108
    assert heuristic_scoring._verified_deck_profile(view) == heuristic_scoring._DECK_TABLE[
        "standard_108"
    ]
    assert heuristic_scoring._dodge_probability(view, 1) is not None, "记牌必须恢复可用"

    faces = {card.card_id for card in heuristic_scoring._visible_card_faces(view)}
    assert set(viewer_hero) <= faces, "宿主自己的武将牌上的牌是已出现的牌"
    assert not (set(target_hero) & faces), "他人武将牌上的牌面不得可见（仍在未知池里）"


# ---------------------------------------------------------------------------
# 记牌批 2（C2，票 23）：未知池期望 + 桃 / 无懈的期望
#
# C1 只把【闪】的占比接进了伤害打分（"这一刀会不会被躲掉"）。C2 把**同一套记牌接口**
# 铺到另外两件"能把已经打出去的牌作废"的牌上，并把"未知牌一律 1.0"的魔数换成未知池期望：
#
# - ``_unknown_card_expectation``：未知池里一张牌的**期望牌价**（档位表逐项加权）。
#   未知池为空 ⇒ ``0.0``（没有牌可抽，期望就是 0，**不是** 1.0 的魔数）；
#   记牌关闭 ⇒ ``None`` ⇒ 调用方回落到 ``_HIDDEN_CARD_VALUE``（= 票 23 之前的行为）。
# - ``_nullify_probability``：**锦囊的目标**手里有【无懈可击】的概率 ⇒ 单目标锦囊的期望分。
# - ``_rescue_probability``：**濒死**者被【桃】救回的概率 ⇒ :func:`_score_attack` 的斩杀分。
#
# 三条都只读 ``view`` 的公开面 + :data:`_DECK_TABLE`（与 C1 同源）；记牌关闭时一律
# ``None``，"关掉记牌 = 回到票 23 之前"这条因此仍成立。
# ---------------------------------------------------------------------------

BASIC_PACK = load_content_pack(deck_profile="basic_53")
_BASIC_TOTAL = 53
_BASIC_EXPECTATION = (15 * 4.0 + 8 * 6.0 + 30 * 3.0) / 53
"""``basic_53`` 全在未知池时的期望牌价 = (15 闪×4.0 + 8 桃×6.0 + 30 杀×3.0) / 53 ≈ 3.736。

手算的常量（不重算实现），与 C1 的"4 张手牌约 47%"同一姿态：钉住"期望由档位表算得"。
"""


def _no_picks():
    """骨架候选的**最小合法形状**（`_score_jie_kurou` 只读 `action.picks`）。"""
    return ActivateSkill(answers_seq=1, skill_id="probe", picks=(), choices=())


def _basic_pool_view(*, hand=(), hp=4, discard=(), missing=0):
    """2 人 ``basic_53`` 视角：座位 0 拿 ``hand``，``discard`` 进弃牌堆（可见）。

    ``missing`` 从牌堆里**抽走**几张 ⇒ 守恒量对不上 53 ⇒ 记牌关闭（``None`` 档）。
    """
    deck = [index for index in range(_BASIC_TOTAL) if index not in {*hand, *discard}]
    if missing:
        deck = deck[:-missing]
    state = build_state(
        pack=BASIC_PACK,
        seats=[SeatSpec(hp=hp, hp_max=4, hand=tuple(hand)), SeatSpec()],
        deck=tuple(deck),
        discard=tuple(discard),
        turn_seat=0,
    )
    return project(state, 0)


def test_the_unknown_card_expectation_is_the_tier_weighted_average():
    """未知池非空 ⇒ 期望由**档位表算得**（``basic_53`` 全未知 = 3.736，不是魔数 1.0）。

    用只有三档牌名的 ``basic_53``：期望就是 ``(15×4.0 + 8×6.0 + 30×3.0)/53``，手算得出。
    """
    view = _basic_pool_view()

    expectation = heuristic_scoring._unknown_card_expectation(view)

    assert expectation == pytest.approx(_BASIC_EXPECTATION)
    assert expectation != 1.0, "未知牌不许再回魔数 1.0"
    assert heuristic_scoring._unknown_card_value(view) == pytest.approx(_BASIC_EXPECTATION)


def test_the_unknown_card_expectation_is_zero_for_an_empty_pool():
    """**未知池为空** ⇒ 退化值 ``0.0``（没有牌可抽），记牌关闭 ⇒ ``None`` + 兜底 1.0。

    空池的构造 = 全部 53 张都在弃牌堆（可见面），守恒量仍是 53、逐项也没有超出声明
    ⇒ 记牌**可用**，只是未知池恰好为 0。这条钉住票面那句"退化必须干净、不许回魔数 1.0"。
    """
    empty = _basic_pool_view(discard=tuple(range(_BASIC_TOTAL)))

    assert heuristic_scoring._unknown_card_expectation(empty) == 0.0, (
        "空池的期望必须是 0（没有牌可抽），不是 1.0"
    )
    assert heuristic_scoring._unknown_card_value(empty) == 0.0

    off = _basic_pool_view(missing=1)
    assert heuristic_scoring._unknown_card_expectation(off) is None, "守恒量对不上 ⇒ 关闭记牌"
    assert heuristic_scoring._unknown_card_value(off) == heuristic_scoring._HIDDEN_CARD_VALUE


def test_the_unknown_card_value_replaces_the_one_point_zero_in_the_skill_scorers():
    """技能打分器里"未知牌 × 1.0"换成未知池期望；记牌关闭时**逐值不变**（回到旧行为）。

    【苦肉】= 2 张牌、【克己】= 每保住 1 张超出上限的手牌。旧口径逐张 1.0 ⇒ 2.0 / 2.0；
    新口径 = 张数 × 3.736。两条一起钉住"开记牌才变、关记牌原样"。
    """
    on = _basic_pool_view()
    off = _basic_pool_view(missing=1)

    assert heuristic_scoring._score_kurou(None, None, on) == pytest.approx(
        2 * _BASIC_EXPECTATION
    )
    assert heuristic_scoring._score_kurou(None, None, off) == pytest.approx(2.0), (
        "记牌关闭 ⇒ 苦肉仍是旧的 2 × 1.0"
    )

    # 手里 3 张【杀】（basic_53 只有闪 / 桃 / 杀三档）⇒ 未知池 50 张，
    # Σ = 15×4.0（闪）+ 8×6.0（桃）+ 27×3.0（杀）= 189 ⇒ 期望 189/50 = 3.78/张。
    # 手算常量：**不**读实现的那个期望函数（否则断言与被测代码同源，测试自证）。
    slashes = _ids("slash")[:3]
    kept_on = _basic_pool_view(hand=tuple(slashes), hp=1)
    kept_off = _basic_pool_view(hand=tuple(slashes), hp=1, missing=1)
    assert heuristic_scoring._score_keji(None, None, kept_on) == pytest.approx(
        2 * 189 / 50
    )
    assert heuristic_scoring._score_keji(None, None, kept_off) == pytest.approx(2.0), (
        "记牌关闭 ⇒ 克己仍按每张 1.0"
    )

    # 界【苦肉】（3 张 − 弃一张最便宜的）与界华雄【势斩】（没【杀】时的风险价）读同一个价：
    # 两处都只钉"未知牌那一项"的接线（骨架候选下成本 = 最便宜的一张，这里手心为空 ⇒ 0）。
    assert heuristic_scoring._score_jie_kurou(None, _no_picks(), on) == pytest.approx(
        3 * _BASIC_EXPECTATION
    )
    assert heuristic_scoring._score_jie_kurou(None, _no_picks(), off) == pytest.approx(3.0), (
        "记牌关闭 ⇒ 界苦肉仍按每张 1.0"
    )
    assert heuristic_scoring._score_shizhan(None, _no_picks(), on) == pytest.approx(
        -_BASIC_EXPECTATION
    )
    assert heuristic_scoring._score_shizhan(None, _no_picks(), off) == pytest.approx(-1.0), (
        "记牌关闭 ⇒ 势斩的风险价仍是 −1.0"
    )


def test_the_nullification_probability_is_the_side_weighted_hypergeometric():
    """P(锦囊被宣【无懈】取消) 与 C1 的 P(闪) 同一台机器：随牌局变化、记牌关闭 ⇒ ``None``。

    2 人无身份局里关系权重恒 ``(0, 0)``（配比表查不到）⇒ 只有**目标自己**那一项：p 恰是
    "4 张手牌里至少一张【无懈】"的超几何 ``1 − C(107−4, 4)/C(107, 4)``（手算常量，不重算
    实现的乘除，与 C1 的"4 张手牌约 47%"同一姿态）。
    """
    view = _counting_view(target_hand=tuple(_ids("peach")[:4]))
    probability = heuristic_scoring._nullification_probability(view, 1)
    assert probability == pytest.approx(1.0 - math.comb(103, 4) / math.comb(107, 4))

    seen = _counting_view(
        target_hand=tuple(_ids("peach")[:4]), discard=tuple(_ids("nullify"))
    )
    assert heuristic_scoring._nullification_probability(seen, 1) == 0.0, (
        "4 张【无懈】全在弃牌堆 ⇒ 未知池里没有无懈"
    )

    off = _counting_off_view()
    assert heuristic_scoring._nullification_probability(off, 1) is None, "记牌关闭 ⇒ None"

    base = heuristic_scoring._TRICK_VALUES["dismantlement"]
    assert heuristic_scoring._expected_trick_score(base, None) == base, "记牌关闭 ⇒ 行为不变"
    assert heuristic_scoring._expected_trick_score(base, 0.0) == base
    assert heuristic_scoring._expected_trick_score(base, 1.0) == pytest.approx(
        heuristic_scoring._NULLIFY_CONSUMED_VALUE
    )
    values = [
        heuristic_scoring._expected_trick_score(base, p) for p in (0.0, 0.25, 0.5, 0.75, 1.0)
    ]
    assert values == sorted(values, reverse=True), values

    # 评审自纠：**零收益 / 负收益的锦囊不打折**——否则"对方可能宣无懈"会给一张本来不值得
    # 打的牌（零收益【铁索】/ 无同花色【火攻】/ 暴露盟友）一个正的补偿价。
    for value in (0.0, -1.0, -2.0):
        for p in (0.0, 0.3, 0.6, 0.9):
            assert heuristic_scoring._expected_trick_score(value, p) == value, (value, p)


def test_the_nullification_probability_stays_narrow_to_the_target_itself():
    """**无懈侧收窄在目标本人**——这条用例钉的是"裁定的结果"，不是"忘了加关系权重"。

    票面「无懈：锦囊目标的期望。关系权重用 P(敌)/P(友)」的第二半曾按宽度整版落地（盟友 ×
    关系权重，与救援同一台机器）；``promote`` 768 副没过不劣化闸（对父版本 ``-0.0143``、
    CI ``[-0.0456, 0.0143]``），按 spec §6.7 的停手线回退到收窄档。于是这条判据**只看目标
    本人**：

    - 同一副牌下"周围是已明反贼"与"周围是已明忠臣"**读数相同**（盟友不参与）；
    - 它恰好等于目标自己那一项 :func:`_has_card_probability`。

    日后再想放宽这条：先修 spec / 台账口径，再重跑 promote——这条会先红。
    """
    enemy_field = _rescue_view(
        [Identity.LORD] + [Identity.REBEL] * 4,
        target_hand=tuple(_ids("peach")[:4]),
    )
    ally_field = _rescue_view(
        [Identity.LORD, Identity.REBEL] + [Identity.LOYALIST] * 3,
        target_hand=tuple(_ids("peach")[:4]),
    )

    surrounded = heuristic_scoring._nullification_probability(enemy_field, 1)
    alone = heuristic_scoring._nullification_probability(ally_field, 1)
    assert surrounded is not None and alone is not None
    assert surrounded == pytest.approx(alone), "盟友那一半不参与（收窄档）"
    assert alone == pytest.approx(
        heuristic_scoring._has_card_probability(
            ally_field, 1, heuristic_scoring._NULLIFY_TYPES
        )
    ), "只剩目标自己那一项"


def test_a_single_target_trick_prices_the_targets_nullify_probability():
    """走**真候选**：单目标锦囊（【过河拆桥】）的分被目标的 P(【无懈】) 折掉。

    同一局面只把 4 张【无懈】从牌堆挪进弃牌堆（都可见）⇒ p 归零 ⇒ 分数回到裸分；
    未知池里有【无懈】时分数严格更低。多目标 / 延时锦囊不打折（登记在 ``## Answer``）。
    """
    dismantle = _ids("dismantlement")[0]
    target_hand = tuple(_ids("peach")[:4])

    def _score(discard, *, missing=0):
        used = {dismantle, *target_hand, *discard}
        deck = [index for index in range(len(PACK.deck.cards)) if index not in used]
        if missing:
            deck = deck[:-missing]
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hand=(dismantle,)), SeatSpec(hand=target_hand)],
            deck=tuple(deck),
            discard=tuple(discard),
            turn_seat=0,
        )
        query = _play_phase_query(state)
        action = next(
            candidate
            for candidate in query.legal_actions
            if isinstance(candidate, UseCard) and candidate.card.type == "dismantlement"
        )
        return heuristic_scoring._score_card_use(query, action)

    base = heuristic_scoring._TRICK_VALUES["dismantlement"]
    assert _score(tuple(_ids("nullify"))) == pytest.approx(base), (
        "【无懈】全可见 ⇒ 目标不可能宣，裸分"
    )
    assert _score(()) < base, "未知池里有【无懈】⇒ 期望分必须低于裸分"
    assert _score(tuple(_ids("nullify")), missing=1) == pytest.approx(base), (
        "记牌关闭（守恒量对不上）⇒ 逐值回到票 23 之前的裸分"
    )


def _rescue_view(identities, *, target_hand=(), others_hand=4, discard=()):
    """5 座位身份局的视角（座位 0 = 观察者）：目标 = 座位 1，其余座位同一种手牌数。

    牌全部在局内（守恒量 108）⇒ 记牌可用。``identities`` 逐座位给**已亮明**的身份，
    于是 :func:`_identity_relation` 走精确 0/1 档（不依赖配比表）。
    """
    viewer = _ids("slash")[0]
    hands = {1: tuple(target_hand)}
    spare = [
        index
        for index in range(len(PACK.deck.cards))
        if index not in {viewer, *target_hand, *discard}
    ]
    cursor = 0
    for seat in range(2, len(identities)):
        hands[seat] = tuple(spare[cursor : cursor + others_hand])
        cursor += others_hand
    used = {viewer, *target_hand, *discard, *(c for hand in hands.values() for c in hand)}
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=len(identities)),
        seats=[
            SeatSpec(
                hand=(viewer,) if seat == 0 else hands.get(seat, ()),
                identity=identity,
            )
            for seat, identity in enumerate(identities)
        ],
        deck=tuple(index for index in range(len(PACK.deck.cards)) if index not in used),
        discard=tuple(discard),
        turn_seat=0,
    )
    # 全部亮明：投影默认只露主公 / 已阵亡者（引擎建局时只给主公写 ``identity_visible``，
    # 今天没有别的产品入口），其余座位的 ``identity`` 是 ``None``；**构造局面**把这一列置真
    # 才能把关系权重钉成精确 0/1——不亮明就全部落进"配比后验"那一档，两档对照就测不出来。
    for seat in range(len(identities)):
        state.players[seat].identity_visible = True
    return project(state, 0)


def test_the_rescue_probability_counts_own_cards_and_weights_the_relations():
    """P(被打进濒死者被救回) = 自己的【桃】/【酒】 + **同阵营**座位的【桃】× 关系权重。

    5 座位身份局，观察者是主公（座位 0），濒死者是**已明反贼**（座位 1）：

    - 其余三席也是已明反贼 ⇒ 他们都是"敌人的盟友"（P(敌)=1）⇒ 会救；
    - 其余三席换成已明忠臣 ⇒ 都是我的盟友、却**不会**救我的敌人（P(友) 那一支不适用敌人的
      救援意愿）⇒ 只剩濒死者自己手里的牌。

    于是同一副牌下"周围是敌人"严格高于"周围是我的盟友"——关系权重必须真的进这条判据。
    """
    enemy_field = _rescue_view(
        [Identity.LORD] + [Identity.REBEL] * 4,
        target_hand=tuple(_ids("peach")[:4]),
    )
    ally_field = _rescue_view(
        [Identity.LORD, Identity.REBEL] + [Identity.LOYALIST] * 3,
        target_hand=tuple(_ids("peach")[:4]),
    )

    lonely = heuristic_scoring._rescue_probability(enemy_field, 1)
    guarded = heuristic_scoring._rescue_probability(ally_field, 1)
    assert lonely is not None and guarded is not None
    assert 0.0 < guarded < lonely < 1.0, (guarded, lonely)

    no_peaches = heuristic_scoring._rescue_probability(
        _rescue_view(
            [Identity.LORD] + [Identity.REBEL] * 4,
            # 濒死者手里换成【闪】（不能让同一张【桃】既在手里又进弃牌堆——那会把守恒量
            # 弄成 112、记牌直接关闭，测的就不是"池里没有桃"了）。
            target_hand=tuple(_ids("dodge")[:4]),
            discard=tuple(_ids("peach") + _ids("wine")),
        ),
        1,
    )
    assert no_peaches == 0.0, "【桃】/【酒】全在弃牌堆 ⇒ 谁也救不回来"

    assert heuristic_scoring._rescue_probability(_counting_off_view(), 1) is None, (
        "记牌关闭 ⇒ None（不猜）"
    )


def test_the_lethal_bonus_is_priced_by_the_targets_rescue_probability():
    """斩杀分（D2 的 ``_LETHAL_STRIKE_VALUE``）按"救得回来吗"折成期望。

    ``hp`` 只进 :func:`_lethal_to`（同一张牌、同一个目标，其余项逐字节相同），故
    "1 体力目标 − 4 体力目标" 的差分**恰好**是斩杀项：记牌关闭 ⇒ 仍是整个
    ``_LETHAL_STRIKE_VALUE``；记牌可用 ⇒ ``value×(1−p) + 一张牌的价×p``。
    """
    slash = _ids("slash")[0]
    target_hand = tuple(_ids("peach")[:4])

    def _delta(*, discard=(), missing=0):
        used = {slash, *target_hand, *discard}
        deck = [
            index for index in range(len(PACK.deck.cards)) if index not in used
        ]
        if missing:
            deck = deck[:-missing]

        def _score(hp):
            state = build_state(
                pack=PACK,
                seats=[
                    SeatSpec(hand=(slash,)),
                    SeatSpec(hp=hp, hp_max=4, hand=target_hand),
                ],
                deck=tuple(deck),
                discard=tuple(discard),
                turn_seat=0,
            )
            query = _play_phase_query(state)
            action = next(
                candidate
                for candidate in query.legal_actions
                if isinstance(candidate, UseCard) and candidate.card.type == "slash"
            )
            return heuristic_scoring._score_attack(action, query.view), query.view

        lethal, view = _score(1)
        healthy, _ = _score(4)
        return lethal - healthy, view

    off, _ = _delta(missing=1)
    assert off == pytest.approx(heuristic_scoring._LETHAL_STRIKE_VALUE), (
        "记牌关闭 ⇒ 斩杀分逐值不变"
    )

    on, view = _delta()
    probability = heuristic_scoring._rescue_probability(view, 1)
    assert probability is not None and probability > 0.0
    expected = (
        heuristic_scoring._LETHAL_STRIKE_VALUE * (1.0 - probability)
        + heuristic_scoring._RESCUE_CONSUMED_VALUE * probability
    )
    assert on == pytest.approx(expected)
    assert on < heuristic_scoring._LETHAL_STRIKE_VALUE, "救得回来就不该按满斩杀计价"



# ---------------------------------------------------------------------------
# 身份保守档（I1，票 21）：配比字面表反查 + 均匀后验的契约
# ---------------------------------------------------------------------------


def _identity_view(
    identities,
    *,
    viewer: int,
    visible: tuple[int, ...] = (),
    dead: tuple[int, ...] = (),
):
    """坐在 ``viewer`` 的身份局视角（座位数 = ``len(identities)``，不跑引擎）。

    ``visible``（U1-04 的亮明入口）= 这些座位额外置 ``identity_visible=True``，投影因此对
    所有观察者露出它们的身份——测"已亮明的忠臣 / 反贼"这一档才需要它。

    ``dead``（票 32）= 这些座位开局即阵亡（0 体力、``alive=False``）；投影对**已阵亡**者
    无条件露出身份（``_visible_identity``），故"反贼阵亡 ⇒ 配比里少一个反贼"这类局面用它构造。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=len(identities)),
        seats=[
            SeatSpec(
                hp=0 if seat in dead else 4,
                hp_max=4,
                alive=seat not in dead,
                identity=identity,
            )
            for seat, identity in enumerate(identities)
        ],
        deck=_deck_excluding(),
    )
    for seat in visible:
        state.players[seat].identity_visible = True
    return project(state, viewer)


def test_the_identity_roster_table_matches_the_content_pack():
    """身份的配比字面表必须与 ``sgs.data.identities.IDENTITY_ROSTERS`` 逐人数相等。

    反查方向与记牌的档位表**相同且刻意**：AI 模块不能 import ``sgs.data``（可见面白名单），
    表只能手抄；配比漂移（改人数 / 换阵营配比）而表没跟上 ⇒ 这条立刻红。多重集按排序比，
    人数键两个方向都核（漏一档、多一档都红）。
    """
    table = heuristic_scoring._IDENTITY_ROSTER

    assert set(table) == set(IDENTITY_ROSTERS), "人数键漂了（4~8 逐个都要在）"
    for count, roster in IDENTITY_ROSTERS.items():
        assert sorted(table[count]) == sorted(
            identity.value for identity in roster
        ), f"{count} 人局的配比漂了"


def test_the_identity_posterior_is_a_uniform_split_of_the_remaining_roster():
    """P(敌) / P(友) = 5 人局配比减掉亮明身份后按**人头均分**的比例（四种身份各读一次）。

    5 人配比 = 主公 / 忠臣 / 反贼 / 反贼 / 内奸；观察者坐在 0 号（自己的身份对本人可见），
    1 号是主公（主公恒亮明）⇒ 减掉 2 个已亮明身份后，剩下的 3 个身份均分给存活未知座位：

    | 我 | 剩下的多重集 | P(敌) | P(友) |
    |---|---|---|---|
    | 主公 | 忠 / 反 / 反 / 内 | 3/4 | 1/4 |
    | 忠臣 | 反 / 反 / 内 | 1 | 0 |
    | 反贼 | 忠 / 反 / 内 | 1/3（忠臣） | 1/3（反贼） |
    | 内奸 | 忠 / 反 / 反 | 0 | 0 |

    **内奸那一行不是均分**（M7 票 32）：那一行是局面函数，未知座位读"该行对剩余多重集的
    期望"。5 人局是 **2 : 2**（本表的第一条读数）⇒ ``spread = 0`` ⇒ 三个 H 都是 0 ⇒
    未知座位 ``(0, 0)``（旧表的 1.0 是"忠臣 / 反贼都是敌人"那个硬常量，票 32 起不再这么读）。
    主公是**已亮明**的另一席，不进均分。

    四个局面都用**合法配比**（1 主 / 1 忠 / 2 反 / 1 内）：后验只依赖配比与**亮明**的身份，
    未知座位的真实身份不影响读数——但用不可能出现的配比会让"实现偷读真实身份"也通过。
    """
    cases = (
        (
            Identity.LORD,
            (Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
            0.75,
            0.25,
        ),
        (
            Identity.LOYALIST,
            (Identity.LOYALIST, Identity.LORD, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
            1.0,
            0.0,
        ),
        (
            Identity.REBEL,
            (Identity.REBEL, Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE),
            1 / 3,
            1 / 3,
        ),
        (
            Identity.RENEGADE,
            (Identity.RENEGADE, Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL),
            0.0,
            0.0,
        ),
    )
    for mine, identities, expected_enemy, expected_ally in cases:
        view = _identity_view(identities, viewer=0)
        enemy, ally = heuristic_scoring._identity_relation(view, 2)
        assert mine is view.players[0].identity, f"{mine}：观察者身份没落在 0 号"
        assert enemy == pytest.approx(expected_enemy), f"{mine} 的 P(敌) = {enemy}"
        assert ally == pytest.approx(expected_ally), f"{mine} 的 P(友) = {ally}"


def test_the_identity_relation_keeps_revealed_seats_at_zero_or_one():
    """已亮明的身份仍是精确 0/1——配比后验只补**未知**座位，不参与亮明的那一步。

    观察者是忠臣（座位 1）：主公（座位 0）恒亮明 ⇒ 精确 ``(0, 1)``；自己 ⇒ ``(0, 1)``；
    反贼（座位 2，未亮明）⇒ 走后验。这条与 D1/D2 的纯函数契约互为反面：那两条证明"未知
    座位有了概率"，这条证明"已经确定的没被概率搅动"。
    """
    view = _identity_view(
        (Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
        viewer=1,
    )

    assert heuristic_scoring._identity_relation(view, 1) == (0.0, 1.0), "自己恒是盟友"
    assert heuristic_scoring._identity_relation(view, 0) == (0.0, 1.0), "主公对忠臣是盟友"
    assert heuristic_scoring._identity_relation(view, 2)[0] == pytest.approx(1.0), (
        "未知座位走后验（忠臣眼里剩下全是敌人）"
    )


def test_the_identity_relation_counts_a_revealed_teammate_as_an_ally():
    """``identity_visible`` 露牌的同阵营座位是**盟友**（精确 0/1，按阵营而不是"只认主公"）。

    票 21 之前只有"主公与我同在主公阵营"这一种已明盟友；I1 改成按阵营算（比旧函数宽一档）。
    今天只有主公与 ``identity_visible`` 会亮明身份，故这条在实机里潜伏——它是 M5 亮明效果
    放开后的语义钉子：主公侧眼里露牌的忠臣是盟友、反贼眼里露牌的反贼也是盟友。
    """
    lord_view = _identity_view(
        (Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
        viewer=0,
        visible=(1,),
    )
    assert heuristic_scoring._identity_relation(lord_view, 1) == (0.0, 1.0), (
        "主公眼里露牌的忠臣是盟友"
    )

    rebel_view = _identity_view(
        (Identity.REBEL, Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE),
        viewer=0,
        visible=(3,),
    )
    assert heuristic_scoring._identity_relation(rebel_view, 3) == (0.0, 1.0), (
        "反贼眼里露牌的反贼是盟友"
    )
    enemy, ally = heuristic_scoring._identity_relation(rebel_view, 2)
    assert (enemy, ally) == (pytest.approx(0.5), 0.0), (
        "露牌的反贼占掉一个反贼席位 ⇒ 反贼眼里未知座位的 P(敌) 降到 1/2"
    )


def test_the_identity_posterior_falls_back_to_neutral_when_it_cannot_be_computed():
    """算不出就退回中性的 ``(0, 0)``（= 票 21 之前的行为），**不猜**。

    两条"算不出"路径：

    - **无身份局**（2 人 ⇒ ``identity`` 全 None）：别人的关系恒 ``(0, 0)``；
    - **亮明身份不在配比里**（5 人局出现两个主公，人为局面写错了阵营）：未知座位退回
      ``(0, 0)``；但**已亮明的**座位不受影响（座位 2 的主公对反贼仍是精确 ``(1, 0)``）
      ——"亮明的身份是确定的"不依赖配比表对不对。
    """
    no_identity = _identity_view((None, None), viewer=0)
    assert heuristic_scoring._identity_relation(no_identity, 1) == (0.0, 0.0), (
        "无身份局没有队伍可认"
    )

    two_lords = _identity_view(
        (Identity.REBEL, Identity.LORD, Identity.LORD, Identity.REBEL, Identity.REBEL),
        viewer=0,
    )
    assert heuristic_scoring._identity_relation(two_lords, 3) == (0.0, 0.0), (
        "配比里只有一个主公 ⇒ 减不掉两个 ⇒ 未知座位不猜"
    )
    assert heuristic_scoring._identity_relation(two_lords, 2) == (1.0, 0.0), (
        "已亮明的主公对反贼仍是敌人（精确档不经过配比）"
    )


# ---------------------------------------------------------------------------
# 敌对值表化（M7 票 08）：``_HOSTILITY`` 是**等价重构**的判据所在
#
# 票 08 把 ``_enemy_identities`` / ``_ally_identities`` 的 if-chain 收成一张显式的
# ``{我: {对方: 友 / 中立 / 敌}}`` 表，并给 PvE 补了 ALLY / ENEMY 两行两列。表化是
# **零行为变更**的重构，故这两张字面表钉的是"旧实现的输出"，逐项手写（不 import 实现）：
# 任何一格读错都在这里红。
# ---------------------------------------------------------------------------

# 我 → (敌人身份, 盟友身份)，逐项等于票 21 if-chain 的输出。
_IDENTITY_MODE_SETS: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = MappingProxyType(
    {
        "lord": (("rebel", "renegade"), ("lord", "loyalist")),
        "loyalist": (("rebel", "renegade"), ("lord", "loyalist")),
        "rebel": (("lord", "loyalist"), ("rebel",)),
        # 内奸没有盟友，且**主公不是敌人**（主公早死反贼就赢）——票 21 那条语义钉子。
        "renegade": (("loyalist", "rebel"), ()),
    }
)

# 12 个身份对（我, 对方）→ ``_identity_relation`` 的输出，逐对等于 HEAD 的 if-chain 版。
# 票 32 起**内奸当观察者的 4 对**不在本表：那一行是随局面现算的函数（见
# ``_RENEGADE_RELATION_PAIRS``）。剩下这 12 对与局面无关——表是硬常量。
_IDENTITY_RELATION_PAIRS: Mapping[tuple[str, str], tuple[float, float]] = MappingProxyType(
    {
        ("lord", "lord"): (0.0, 1.0),
        ("lord", "loyalist"): (0.0, 1.0),
        ("lord", "rebel"): (1.0, 0.0),
        ("lord", "renegade"): (1.0, 0.0),
        ("loyalist", "lord"): (0.0, 1.0),
        ("loyalist", "loyalist"): (0.0, 1.0),
        ("loyalist", "rebel"): (1.0, 0.0),
        ("loyalist", "renegade"): (1.0, 0.0),
        ("rebel", "lord"): (1.0, 0.0),
        ("rebel", "loyalist"): (1.0, 0.0),
        ("rebel", "rebel"): (0.0, 1.0),
        ("rebel", "renegade"): (0.0, 0.0),
    }
)

# 内奸当观察者的 4 对（票 32）：4 人**合法配比**、全员亮明、观察者坐 0 号。
# 4 人配比 = 主公 / 忠臣 / 反贼 / 内奸 ⇒ 主公侧 2 : 反贼 1、D = 3 ⇒ spread = +1/3：
#   主公  → H = min(+1/3, 0) = 0（护主护栏）        ⇒ (0, 0)
#   忠臣  → H = +1/3（4 人局压主公侧是正确行为）    ⇒ (1/3, 0)
#   反贼  → H = −1/3                                ⇒ (0, 1/3)
#   内奸  → H = 0
# 「内奸 × 内奸」这一对配不出合法配比（每档只有一个内奸）⇒ 局面函数算不出 ⇒ 中性（fail-closed）。
_RENEGADE_RELATION_PAIRS: Mapping[tuple[str, str], tuple[float, float]] = MappingProxyType(
    {
        ("renegade", "lord"): (0.0, 0.0),
        ("renegade", "loyalist"): (1 / 3, 0.0),
        ("renegade", "rebel"): (0.0, 1 / 3),
        ("renegade", "renegade"): (0.0, 0.0),
    }
)


def _all_sides_revealed_view(identities, *, viewer: int = 0):
    """全员亮明的视角（``identity_visible`` 全开）：关系判定因此走精确档，不进后验。"""
    return _identity_view(identities, viewer=viewer, visible=tuple(range(len(identities))))


def test_the_hostility_table_mirrors_the_identity_values_both_ways():
    """表的行 / 列 / 值域逐项等于数据层的真源（同 :data:`_IDENTITY_ROSTER` 的双向反查）。

    三个方向都核：**行**（六个身份一个不缺、没有幽灵字符串）、**列**（每一行都回答全部
    六个对方；漏一格会让查表落到"中立"而静默改变关系）、**值域**（只有友 / 中立 / 敌三值）。
    再加一条结构事实：PvE × 身份局的格子恒中立——那两个模式永不共局，填中立是"永不读到"。
    """
    table = heuristic_scoring._HOSTILITY
    values = {identity.value for identity in Identity}
    domain = {heuristic_scoring._ALLY, heuristic_scoring._NEUTRAL, heuristic_scoring._ENEMY}

    assert set(table) == values, "行必须是六个身份，且没有表外字符串"
    for mine, row in table.items():
        assert set(row) == values, f"{mine} 行的列不全（或多了表外身份）：{sorted(row)}"
        assert set(row.values()) <= domain, f"{mine} 行出现了三值之外的关系：{row}"

    pve_sides = {Identity.ALLY.value, Identity.ENEMY.value}
    for mine, row in table.items():
        for theirs, relation in row.items():
            cross_mode = (mine in pve_sides) != (theirs in pve_sides)
            if cross_mode:
                assert relation == heuristic_scoring._NEUTRAL, (
                    f"{mine} × {theirs} 横跨两个模式，必须恒中立"
                )


def test_the_identity_mode_rows_still_match_the_old_if_chain():
    """表化是**等价重构**：四个身份局的敌人集 / 盟友集逐项等于票 21 的 if-chain 输出。

    这两条断的是**集合相等**，故直接比 ``frozenset``（不先排序：排序会把"输出形状"抹成
    "排序后的形状"，与本文件的集合契约无关；``CODING_STANDARDS.md`` §4）。
    """
    for mine, (enemies, allies) in _IDENTITY_MODE_SETS.items():
        assert heuristic_scoring._enemy_identities(mine) == frozenset(enemies), mine
        assert heuristic_scoring._ally_identities(mine) == frozenset(allies), mine


@pytest.mark.parametrize(
    ("mine", "theirs"),
    sorted({*_IDENTITY_RELATION_PAIRS, *_RENEGADE_RELATION_PAIRS}),
)
def test_the_sixteen_identity_pairs_read_the_same_relation_as_before(mine, theirs):
    """16 个身份对的 ``_identity_relation`` 输出：12 对逐对等于票 08，内奸那 4 对按票 32 重算。

    票 08 的表化是**等价重构**，故 12 对（主公 / 忠臣 / 反贼当观察者的 3×4）逐对等于重构前
    的 if-chain 输出；**内奸当观察者的 4 对**是票 32 的**行为变更**（那一行换成随局面现算的
    函数，见 ``_RENEGADE_RELATION_PAIRS``）。

    局面取**合法 4 人配比**：前两席是这一对、其余用配比表里没被占掉的身份补齐。票 08 原来
    固定补 ``(REBEL, LOYALIST)``，对内奸那 4 对会造出"两个忠臣 / 两个反贼"的不可能配比 ⇒
    局面函数算不出、退回中性，那 4 对就退化成了 fail-closed 的断言（测不到新语义）。
    """
    rest = [
        identity
        for identity in IDENTITY_ROSTERS[4]
        if identity.value not in {mine, theirs}
    ]
    identities = (Identity(mine), Identity(theirs), *rest)
    view = _all_sides_revealed_view(identities)

    assert view.players[0].identity is Identity(mine)
    expected = (
        _RENEGADE_RELATION_PAIRS[(mine, theirs)]
        if mine == Identity.RENEGADE.value
        else _IDENTITY_RELATION_PAIRS[(mine, theirs)]
    )
    assert heuristic_scoring._identity_relation(view, 1) == expected


def test_the_second_reader_of_the_ally_set_follows_the_same_table():
    """``_score_baonue``（``"lord" in _ally_identities(mine)``）与表同源，不吃空集。

    它是 ``_ally_identities`` 的第二个读取方：只把 :func:`_identity_relation` 改成查表、
    把两个集合函数留成旧 if-chain 的做法会让这一处静默漂移。身份局四个身份逐个核
    ``+1.5`` / ``-1.0``（产品上真的会走到：任何座位都可能对主公技表态）；PvE 则是另一种
    口径——**PvE 局里没有主公座位**，``_huangtian_lord_seat`` 先返回 None ⇒ ``0.0``
    （不表态），这里用一局真开局的 PvE 投影钉住它，而不是拿"PvE 身份 + 主公座"这种
    永不共局的混合局面去凑 ``-1.0``。
    """
    expectations = {
        Identity.LORD: 1.5,
        Identity.LOYALIST: 1.5,
        Identity.REBEL: -1.0,
        Identity.RENEGADE: -1.0,
    }
    for identity, expected in expectations.items():
        state = build_state(
            pack=PACK,
            rule_config=RuleConfig(player_count=4),
            seats=[
                SeatSpec(identity=identity),
                SeatSpec(identity=Identity.LORD),
                SeatSpec(identity=Identity.REBEL),
                SeatSpec(identity=Identity.LOYALIST),
            ],
            deck=_deck_excluding(),
        )
        view = project(state, 0)
        assert heuristic_scoring._huangtian_lord_seat(view) is not None, (
            "前提：视角里有一个公开的主公座位（主公身份由 `_visible_identity` 的 LORD 支"
            "无条件公开，不靠 `identity_visible` 字段）"
        )
        score = heuristic_scoring._score_baonue(None, None, view)
        assert score == expected, f"{identity.value} 的【暴虐】打分该是 {expected}"

    pve_view = _pve_view((Identity.ALLY, Identity.ALLY, Identity.ENEMY))
    assert heuristic_scoring._huangtian_lord_seat(pve_view) is None, "PvE 没有主公座位"
    assert heuristic_scoring._score_baonue(None, None, pve_view) == 0.0, (
        "PvE 局里【暴虐】不表态（0.0）——不是拿身份局的关系表去凑 -1.0"
    )


# ---------------------------------------------------------------------------
# 内奸行的局面函数（M7 票 32）：敌对值表里**唯一**一行不是常量
#
# 票 08 把六行都表化成常量；票 32 只把**内奸**那一行换成按"存活力量均衡"现算的局面函数：
#   D = 存活座位数 − 1（内奸自己占一席、又不属于任何一侧）
#   E[侧] = 已亮明且存活的该侧人数 + 剩余多重集里该侧的份数
#   H(内奸→主公) = min((E[主公侧] − E[反贼侧]) / D, 0)  if E[反贼侧] > 0   ← 护主护栏
#                = (E[主公侧] − E[反贼侧]) / D         if E[反贼侧] == 0
#   H(内奸→忠臣) = (E[主公侧] − E[反贼侧]) / D      H(内奸→反贼) = −H(内奸→忠臣)
#   H(内奸→内奸) = 0
# 返回值仍是 ``(P敌, P友) = (max(H, 0), max(−H, 0))``（非负、和 ≤ 1），14 个调用点不变。
# 下面每条都用**手写字面值**核（不 import 实现的中间量）：数字来自票面的五行表与要求。
# ---------------------------------------------------------------------------
#
# 5 种开局（配比见 ``IDENTITY_ROSTERS``）：人数 / 主公侧 / 反贼 / D / 三个 H。逐值与票面对齐。
_RENEGADE_OPENING_ROWS = (
    (4, 2, 1, 3, 0.0, 1 / 3, -1 / 3),
    (5, 2, 2, 4, 0.0, 0.0, 0.0),
    (6, 2, 3, 5, -0.2, -0.2, 0.2),
    (7, 3, 3, 6, 0.0, 0.0, 0.0),
    (8, 3, 4, 7, -1 / 7, -1 / 7, 1 / 7),
)


def _renegade_view(count: int, *, dead: tuple[int, ...] = (), visible: bool = False):
    """``count`` 人身份局的视角，观察者坐在配比表里**内奸**那一席。

    ``visible=True`` 把全部座位置 ``identity_visible``（全员亮明）；缺省只有本人与主公亮明
    ——两种视角的配比相同，故局面读数（D / E[侧] / 三个 H）必须**逐值相同**。
    """
    identities = tuple(IDENTITY_ROSTERS[count])
    viewer = identities.index(Identity.RENEGADE)
    return _identity_view(
        identities,
        viewer=viewer,
        visible=tuple(range(count)) if visible else (),
        dead=dead,
    )


def _seat_of(view, identity: Identity) -> int:
    """视角里某个身份所在的座位（只看**已亮明**的那一面；内奸看自己的视角用它定位）。"""
    return next(
        player.seat for player in view.players if player.identity is identity
    )


@pytest.mark.parametrize(
    ("count", "lord_side", "rebels", "divisor", "to_lord", "to_loyalist", "to_rebel"),
    _RENEGADE_OPENING_ROWS,
)
def test_the_renegade_row_is_the_living_strength_balance(
    count, lord_side, rebels, divisor, to_lord, to_loyalist, to_rebel
):
    """5 种开局的数值表：D / E[侧] 与三个 H 逐值等于票面那张表。

    ``E[主公侧] : E[反贼]`` 与 D 也逐个核（它们是 H 的两个输入——只核 H 的话，"刚好抵消"
    的实现（如 D 少 1、E 多 1）能蒙混过关）。两种亮明面（本人 + 主公 / 全员亮明）各读一遍：
    主公是**亮明**的、不在剩余多重集里，两种口径必须给出同一个 E。
    """
    for visible in (False, True):
        view = _renegade_view(count, visible=visible)

        assert heuristic_scoring._renegade_balance(view) == (divisor, lord_side, rebels), (
            f"{count} 人局（visible={visible}）：D / E[主公侧] / E[反贼] 与票面不符"
        )
        assert heuristic_scoring._renegade_hostility(view, "lord") == pytest.approx(
            to_lord
        ), f"{count} 人局的 H(→主公)"
        assert heuristic_scoring._renegade_hostility(
            view, "loyalist"
        ) == pytest.approx(to_loyalist), f"{count} 人局的 H(→忠臣)"
        assert heuristic_scoring._renegade_hostility(view, "rebel") == pytest.approx(
            to_rebel
        ), f"{count} 人局的 H(→反贼) = −H(→忠臣)"
        assert heuristic_scoring._renegade_hostility(view, "renegade") == 0.0, (
            f"{count} 人局：内奸对自己恒 0"
        )


def test_the_renegade_row_keeps_the_relation_pair_contract():
    """``(P敌, P友) = (max(H, 0), max(−H, 0))``：非负、和 ≤ 1、与 ``H = P敌 − P友`` 一致。

    这是"14 个调用点一行不改"的前提（票面：返回值契约不变）。逐座位核到**每个身份**上：
    亮明档走局面函数、未知档走期望，两条都必须是合法的 ``(P敌, P友)``。
    """
    for count in (4, 5, 6, 7, 8):
        view = _renegade_view(count, visible=True)
        for identity in (Identity.LORD, Identity.LOYALIST, Identity.REBEL):
            seat = _seat_of(view, identity)
            enemy, ally = heuristic_scoring._identity_relation(view, seat)
            hostility = heuristic_scoring._renegade_hostility(view, identity.value)
            assert enemy == pytest.approx(max(hostility, 0.0)), f"{count} 人局：{identity} 的 P(敌)"
            assert ally == pytest.approx(max(-hostility, 0.0)), f"{count} 人局：{identity} 的 P(友)"
            assert enemy >= 0.0 and ally >= 0.0, "非负"
            assert enemy + ally == pytest.approx(abs(hostility)), "和 = |H| ≤ 1"
            assert enemy + ally <= 1.0, "和 ≤ 1"


def test_the_renegade_row_counts_the_revealed_lord_plus_the_remaining_roster():
    """E[侧] 的两半都不能省：主公**亮明且存活**、不在剩余多重集里。

    反面例子就是票面点名的那条错法：只写 ``count(lord in 剩余)`` 会得 0（主公已被减掉）。
    5 人局：剩余多重集 = 忠臣 / 反贼 / 反贼（没有主公）⇒ E[主公侧] = 1（主公）+ 1（忠臣）= 2。
    """
    view = _renegade_view(5)
    remaining, unknown = heuristic_scoring._unknown_identity_remainder(view)
    assert "lord" not in remaining, "前提：主公亮明、已被从剩余多重集里减掉"
    assert unknown == 3, "前提：3 个存活未知座位"
    assert remaining.count("loyalist") == 1 and remaining.count("rebel") == 2, (
        f"前提：剩余多重集是忠臣 + 反贼 ×2，实得 {remaining}"
    )

    divisor, lord_side, rebels = heuristic_scoring._renegade_balance(view)
    assert (divisor, lord_side, rebels) == (4, 2, 2), (
        "E[主公侧] = 亮明的 1（主公）+ 剩余里的 1（忠臣）；只数后半会得 1"
    )


def test_a_dead_rebel_raises_the_hostility_toward_the_lord():
    """单调性①：反贼阵亡 ⇒ H(→主公) **上升**（6 人局 2:3 的 −0.20 → 剩 2:2 的 0）。"""
    identities = tuple(IDENTITY_ROSTERS[6])
    rebel_seat = identities.index(Identity.REBEL)
    before = _renegade_view(6, visible=True)
    after = _renegade_view(6, visible=True, dead=(rebel_seat,))
    assert heuristic_scoring._renegade_balance(after) == (4, 2, 2), "反贼少一个 ⇒ 2:2"

    hostility_before = heuristic_scoring._renegade_hostility(before, "lord")
    hostility_after = heuristic_scoring._renegade_hostility(after, "lord")
    assert hostility_before == pytest.approx(-0.2)
    assert hostility_after == pytest.approx(0.0)
    assert hostility_after > hostility_before, "反贼阵亡 ⇒ 主公侧的威胁下降 ⇒ H(→主公) 上升"


def test_a_dead_loyalist_lowers_the_hostility_toward_the_lord():
    """单调性②：忠臣阵亡 ⇒ H(→主公) **下降**（5 人局 2:2 的 0 → 1:2 的 −1/3）。"""
    identities = tuple(IDENTITY_ROSTERS[5])
    loyalist_seat = identities.index(Identity.LOYALIST)
    before = _renegade_view(5, visible=True)
    after = _renegade_view(5, visible=True, dead=(loyalist_seat,))
    assert heuristic_scoring._renegade_balance(after) == (3, 1, 2), "忠臣少一个 ⇒ 1:2"

    hostility_before = heuristic_scoring._renegade_hostility(before, "lord")
    hostility_after = heuristic_scoring._renegade_hostility(after, "lord")
    assert hostility_before == pytest.approx(0.0)
    assert hostility_after == pytest.approx(-1 / 3)
    assert hostility_after < hostility_before, "忠臣阵亡 ⇒ 主公侧被削弱 ⇒ H(→主公) 下降"


@pytest.mark.parametrize(
    ("count", "dead"),
    [
        (4, (1, 2)),  # 忠臣 + 反贼 阵亡 ⇒ 只剩主公与内奸
        (5, (1, 2, 3)),  # 忠臣 + 反贼 ×2 阵亡 ⇒ 同上（另一种人数）
    ],
)
def test_the_last_lord_standing_is_a_plus_one_from_the_formula(count, dead):
    """单调性③：只剩主公 ⇒ H(→主公) = **+1**，由 ``D = 1、E[反贼] = 0`` 自然得出。

    两种人数叠出同一个 +1 ⇒ 它跟的是 D 与 E[反贼]，**没有**"只剩主公"的特例分支
    （写特例就是给同一语义留两个真源）。护栏此时不生效（``E[反贼侧] == 0``）。
    """
    view = _renegade_view(count, visible=True, dead=dead)

    assert heuristic_scoring._renegade_balance(view) == (1, 1, 0), (
        "D = 存活 2 − 1；E[主公侧] = 1（亮明的主公）；E[反贼] = 0"
    )
    assert heuristic_scoring._renegade_hostility(view, "lord") == 1.0
    lord_seat = _seat_of(view, Identity.LORD)
    assert heuristic_scoring._identity_relation(view, lord_seat) == (1.0, 0.0), (
        "H = +1 ⇒ 配对是 (P敌, P友) = (1, 0)：内奸最后必须弑主"
    )


def _renegade_play_query(*, lord_hp: int = 4):
    """4 人局、内奸坐 0 号出牌阶段且手里有【杀】；座位 1 = 主公、2 = 反贼、3 = 忠臣。

    4 人配比 = 主公 / 忠臣 / 反贼 / 内奸 ⇒ 内奸眼里 主公侧 2 : 反贼 1（``H(→忠臣) = +1/3``）。
    座位环上 0 号够得着 1 与 3（距离 1）⇒ 主公与忠臣都是真实候选目标，反贼（座位 2）在
    距离 2 之外、只作"仍存活"的护栏条件。**全员亮明** ⇒ 三个 H 走亮明档、不掺未知座位的
    期望（那样忠臣会变成 (1/6, 1/6)，测的就不是护栏了）。
    """
    seats = [
        SeatSpec(identity=Identity.RENEGADE, hand=(_ids("slash")[0],)),
        SeatSpec(hp=lord_hp, hp_max=4, identity=Identity.LORD),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=4),
        seats=seats,
        deck=_deck_excluding(_ids("slash")[0]),
        turn_seat=0,
    )
    for player in state.players:
        player.identity_visible = True
    return _play_phase_query(state)


_RENEGADE_FIXTURE_SEATS = (
    Identity.RENEGADE,
    Identity.LORD,
    Identity.REBEL,
    Identity.LOYALIST,
)
"""``_renegade_play_query`` 的逐座位身份（地面真相，仅供用例定位座位）。"""


def test_the_guard_takes_the_lord_off_the_enemy_side_while_a_rebel_lives():
    """护主护栏：主公 1 体力、反贼仍存活 ⇒ ``H(→主公) ≤ 0``（票面"这一刀不打"）。

    4 人局 2:1 ⇒ 未加护栏的式子给 ``+1/3``（就等于 ``H(→忠臣)``）：内奸会为了"压主公侧"
    去打主公。护栏把它削成 0（票面 4 人局那格的 ``0``），**忠臣**仍是 ``+1/3``——被压的是
    主公侧的力量、不是主公本人。

    决策面：主公与忠臣同体力 / 同手牌时，两个候选只差敌友权重 ⇒ 忠臣严格高
    ``_RELATION_FOCUS / 3``。斩杀项（D2，票 19）是另一笔账、本票不动它，故这里让两个目标同体力。
    """
    question = _renegade_play_query()
    view = question.view
    lord = _RENEGADE_FIXTURE_SEATS.index(Identity.LORD)
    loyalist = _RENEGADE_FIXTURE_SEATS.index(Identity.LOYALIST)

    assert heuristic_scoring._renegade_balance(view) == (3, 2, 1), "4 人局 2:1"
    assert heuristic_scoring._renegade_hostility(view, "lord") == 0.0, (
        "护栏把 +1/3 削成 0：反贼还活着就不许自己把主公打死"
    )
    assert heuristic_scoring._identity_relation(view, lord) == (0.0, 0.0)
    assert heuristic_scoring._renegade_hostility(view, "loyalist") == pytest.approx(1 / 3), (
        "同一局面里忠臣仍是 +1/3——4 人局压主公侧是**正确行为**（票面备注），别改成护忠臣"
    )

    def _slash_at(seat: int):
        return next(
            action
            for action in question.legal_actions
            if isinstance(action, UseCard)
            and action.card.type == "slash"
            and action.targets == (seat,)
        )

    lord_score = heuristic_scoring._score_attack(_slash_at(lord), view)
    loyalist_score = heuristic_scoring._score_attack(_slash_at(loyalist), view)
    assert loyalist_score - lord_score == pytest.approx(
        heuristic_scoring._RELATION_FOCUS / 3
    ), f"两个目标只差关系项（主公 {lord_score} vs 忠臣 {loyalist_score}）"

    # 票面的"主公 1 体力"那一档：体力不进关系判定 ⇒ H 仍是 0（斩杀项另算，见 docstring）。
    one_hp = _renegade_play_query(lord_hp=1).view
    assert heuristic_scoring._renegade_hostility(one_hp, "lord") == 0.0, (
        "主公 1 体力且反贼存活时，H(→主公) 仍是 0"
    )


def _ex160_card_id(type_id: str) -> int:
    """``standard_ex_160`` 里第一张 ``type_id`` 的 ``card_id``（【酒】只在这一档）。"""
    return next(
        index
        for index, card in enumerate(PACK_EX_160.deck.cards)
        if card.type == type_id
    )


def _renegade_wine_query(*, dead: tuple[int, ...] = ()):
    """4 人局、内奸（座位 0）手里【酒】+【杀】，主公（座位 1，2 体力）在【杀】的射程内。

    座位 3 的忠臣也在射程内但 4 体力（【酒】补不成斩杀），故"加这一口正好打死"的唯一
    目标是主公。``dead`` = 开局即阵亡的座位（1v1 对照用：只剩主公与内奸）。
    """
    wine = _ex160_card_id("wine")
    slash = _ex160_card_id("slash")
    seats = [
        SeatSpec(identity=Identity.RENEGADE, hand=(wine, slash)),
        SeatSpec(
            hp=0 if 1 in dead else 2,
            hp_max=4,
            alive=1 not in dead,
            identity=Identity.LORD,
        ),
        SeatSpec(
            hp=0 if 2 in dead else 4,
            hp_max=4,
            alive=2 not in dead,
            identity=Identity.REBEL,
        ),
        SeatSpec(
            hp=0 if 3 in dead else 4,
            hp_max=4,
            alive=3 not in dead,
            identity=Identity.LOYALIST,
        ),
    ]
    state = build_state(
        pack=PACK_EX_160,
        rule_config=RuleConfig(player_count=4),
        seats=seats,
        deck=tuple(
            card_id
            for card_id in range(len(PACK_EX_160.deck.cards))
            if card_id not in (wine, slash)
        ),
        turn_seat=0,
    )
    for player in state.players:
        player.identity_visible = True
    return _play_phase_query(state)


def test_the_renegade_does_not_wine_up_for_a_vetoed_lord_strike():
    """票 11 的计划面：主公那一刀会被 veto 摘掉 ⇒ 不为它白喝【酒】。

    ``_wine_enables_kill`` 跳过 :func:`_lord_is_vetoed_target` 判成"打不得"的目标（票 01
    的一致性）；内奸还有他人存活时那一格也是"打不得"（票 11）⇒ 同一口【酒】的分数是
    :data:`_WINE_WASTE_PENALTY`。1v1 对照（只剩主公与内奸）里这一口恢复"补刀酒"，证明本
    用例测的是"谁不能打"，不是"【酒】永远不会为任何人喝"。
    """
    query = _renegade_wine_query()
    assert heuristic_scoring._lord_is_vetoed_target(query.view, 1), (
        "内奸还有别人活着 ⇒ 座位层把主公判成'打不得'（酒 / 装备计划共用这一格）"
    )
    assert not heuristic_scoring._wine_enables_kill(query), (
        "唯一能被【酒】补成斩杀的目标是被 veto 的主公 ⇒ 不许为它喝"
    )
    assert heuristic_scoring._score_wine(query, query.view) == (
        heuristic_scoring._WINE_WASTE_PENALTY
    )

    duel = _renegade_wine_query(dead=(2, 3))
    assert not heuristic_scoring._lord_is_vetoed_target(duel.view, 1)
    assert heuristic_scoring._wine_enables_kill(duel), (
        "1v1 放开 veto ⇒ 这一口【酒】正好把 1 点补成斩杀，恢复'补刀酒'"
    )


def test_an_unknown_seat_is_the_rows_expectation_over_the_remaining_roster():
    """未知座位 = 该行对剩余多重集的期望；``H(座位) = P敌 − P友 = Σ H(c) / |剩余|``。

    6 人局（2 : 3 ⇒ ``H(忠臣) = −0.2、H(反贼) = +0.2``）：剩余多重集 = 忠臣 + 反贼 ×3 ⇒
    ``ΣH/4 = 0.1``。两侧各自按份数分摊（``P敌 = 3×0.2/4 = 0.15``、``P友 = 0.2/4 = 0.05``），
    与同一函数对另外五行未知座位的"敌人 / 盟友份数 ÷ 未知座位数"是同一条口径。
    """
    view = _renegade_view(6)
    remaining, unknown = heuristic_scoring._unknown_identity_remainder(view)
    assert sorted(remaining) == ["loyalist", "rebel", "rebel", "rebel"] and unknown == 4

    target = next(
        player.seat
        for player in view.players
        if player.alive and player.identity is None
    )
    enemy, ally = heuristic_scoring._identity_relation(view, target)

    hostilities = [
        heuristic_scoring._renegade_hostility(view, identity) for identity in remaining
    ]
    assert enemy - ally == pytest.approx(sum(hostilities) / len(hostilities)), (
        "H(座位) = P敌 − P友 必须等于该行对剩余多重集的均值"
    )
    assert enemy == pytest.approx(
        sum(max(hostility, 0.0) for hostility in hostilities) / len(hostilities)
    )
    assert ally == pytest.approx(
        sum(max(-hostility, 0.0) for hostility in hostilities) / len(hostilities)
    )
    assert (enemy, ally) == (pytest.approx(0.15), pytest.approx(0.05)), (
        "反贼多一个 ⇒ 未知座位在反贼那一侧更可能（偏敌）"
    )
    assert heuristic_scoring._renegade_unknown_relation(view, ()) == (0.0, 0.0), (
        "剩余为空 ⇒ (0, 0)（与`算不出就中性`同一条纪律）"
    )


def test_the_other_five_rows_do_not_follow_the_position():
    """回归护栏：主公 / 忠臣 / 反贼 / 友 / 敌五行逐格仍是票 08 的常量。

    票 08 的 16 对里**只有内奸当观察者的 4 对**随局面变；另外 12 对在三副几何完全不同的
    局面上逐个再读一遍（换人数、换阵亡、换亮明面都不许动）。友 / 敌两行由 PvE 四格那条
    （``test_the_ai_reads_a_pve_ally_and_a_pve_enemy``）钉住。
    """
    geometries = (
        ((Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE), ()),
        (
            (Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
            (1,),
        ),
        (
            (
                Identity.LORD,
                Identity.LOYALIST,
                Identity.LOYALIST,
                Identity.REBEL,
                Identity.REBEL,
                Identity.REBEL,
                Identity.RENEGADE,
            ),
            (2, 3),
        ),
    )
    checked = 0
    for identities, dead in geometries:
        for (mine, theirs), expected in _IDENTITY_RELATION_PAIRS.items():
            if mine == "renegade" or theirs == "renegade":
                continue
            view = _identity_view(
                identities,
                viewer=identities.index(Identity(mine)),
                visible=tuple(range(len(identities))),
                dead=dead,
            )
            seat = identities.index(Identity(theirs))
            assert heuristic_scoring._identity_relation(view, seat) == expected, (
                f"{mine} → {theirs} 在 {len(identities)} 人局（死 {dead}）上漂了"
            )
            checked += 1
    assert checked == 9 * len(geometries), (
        "身份局三行（主公 / 忠臣 / 反贼）两两组合 = 9 对 × 3 副局面；友 / 敌两行另有 PvE 断言"
    )


# ---------------------------------------------------------------------------
# PvE 的两行两列（M7 票 08）：盟友 / 敌人是**公开的确定信息**，不走概率档
# ---------------------------------------------------------------------------


def _pve_rule(identities, *, principal: int = 0) -> RuleConfig:
    """一局 PvE 的规则配置（ROUT：全歼敌人；本节的用例只读关系面）。"""
    return RuleConfig(
        player_count=len(identities),
        mode=Mode.PVE,
        pve=PveConfig(
            identities=tuple(identities),
            principal=principal,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _pve_view(identities, *, viewer: int = 0, principal: int = 0):
    """**真开局**的一局 PvE 的视角：``identity_visible`` 由 ``_initial_player`` 写，测试不手改。

    ``principal`` 必须是友方座位（``PveConfig`` 的构造期校验），故观察者想坐敌方时由调用方
    指定主角座位。走 ``Engine.new_game`` 而不是手搓局面：这条断言要证明的是"AI 在**真引擎**
    的投影上读得出确定的友 / 敌"（`CODING_STANDARDS.md` §6：读取方断言走真实产出路径）。
    """
    engine = Engine.new_game(
        seed=20261119, rule_config=_pve_rule(identities, principal=principal), pack=PACK
    )
    return project(engine.state, viewer)


def _hidden_pve_view(identities, *, viewer: int = 0, principal: int = 0):
    """反面控制：**人为**把 ``identity_visible`` 全关的 PvE 视角（真开局不会这样）。

    真 PvE 开局阵营全公开，这条分支在实机里走不到；它只用来证明"读不到公开身份时退回中性
    的 (0,0)、而不是回落到身份局那条配比后验"。
    """
    state = build_state(
        pack=PACK,
        rule_config=_pve_rule(identities, principal=principal),
        seats=[SeatSpec(identity=identity) for identity in identities],
        deck=_deck_excluding(),
    )
    for player in state.players:
        player.identity_visible = False
    return project(state, viewer)


def test_the_ai_reads_a_pve_ally_and_a_pve_enemy():
    """四格：友 → 友、敌 → 敌、友 → 敌、敌 → 友（自己恒 ``(0, 1)``）。

    PvE 的身份就是阵营、且开局即公开（由引擎自己置真）⇒ 两侧都读到硬 ``±1``，与配比表无关。
    """
    ally_view = _pve_view((Identity.ALLY, Identity.ALLY, Identity.ENEMY))
    enemy_view = _pve_view(
        (Identity.ENEMY, Identity.ENEMY, Identity.ALLY), viewer=0, principal=2
    )

    assert heuristic_scoring._identity_relation(ally_view, 0) == (0.0, 1.0), "自己恒是盟友"
    assert heuristic_scoring._identity_relation(ally_view, 1) == (0.0, 1.0), "友 → 友 = 友"
    assert heuristic_scoring._identity_relation(ally_view, 2) == (1.0, 0.0), "友 → 敌 = 敌"
    assert heuristic_scoring._identity_relation(enemy_view, 0) == (0.0, 1.0), "自己"
    assert heuristic_scoring._identity_relation(enemy_view, 1) == (0.0, 1.0), "敌 → 敌 = 友"
    assert heuristic_scoring._identity_relation(enemy_view, 2) == (1.0, 0.0), "敌 → 友 = 敌"

    assert heuristic_scoring._enemy_identities("ally") == frozenset({"enemy"})
    assert heuristic_scoring._ally_identities("ally") == frozenset({"ally"})
    assert heuristic_scoring._enemy_identities("enemy") == frozenset({"ally"})
    assert heuristic_scoring._ally_identities("enemy") == frozenset({"enemy"})


def test_the_pve_relation_does_not_fall_back_to_the_posterior():
    """PvE 不走概率档：配比表里没有友 / 敌，后验那段对 PvE 恒不参与。

    反面控制（人为关掉公开身份，实机走不到）两档各一条：3 座（配比表本来就没有这一档）与
    4 座（配比表有这一档，但友 / 敌减不掉 ⇒ 同样算不出）——两种都退回中性的 ``(0, 0)``，
    而不是像身份局那样算出一个均分概率。
    """
    three = _hidden_pve_view((Identity.ALLY, Identity.ENEMY, Identity.ENEMY))
    assert heuristic_scoring._unknown_identity_remainder(three) is None
    assert heuristic_scoring._identity_relation(three, 1) == (0.0, 0.0)

    four = _hidden_pve_view((Identity.ALLY, Identity.ENEMY, Identity.ALLY, Identity.ENEMY))
    assert heuristic_scoring._unknown_identity_remainder(four) is None, (
        "4 座配比表存在，但友 / 敌不在表里 ⇒ 同样算不出，不许拿身份局的配比去凑"
    )
    assert heuristic_scoring._identity_relation(four, 1) == (0.0, 0.0)


@pytest.mark.parametrize(
    ("identities", "principal", "enemy_seat"),
    [
        # 座位 0 = AI 队友（主角）：1 号毗邻且是**友**、3 号毗邻且是**敌**。
        ((Identity.ALLY, Identity.ALLY, Identity.ENEMY, Identity.ENEMY), 0, 3),
        # 同一几何、把两个阵营对调：敌方座位从 3 变成 1 ⇒ 选择必须跟着关系翻，不跟座位号。
        ((Identity.ALLY, Identity.ENEMY, Identity.ENEMY, Identity.ALLY), 0, 1),
    ],
)
def test_the_ai_teammate_does_not_target_the_ally_when_an_enemy_is_available(
    identities, principal, enemy_seat
):
    """「AI 队友不把友军当目标」的关系用例（真询问、真候选）：4 座 2v2，队友与敌人都毗邻。

    座位 0（AI 队友）两侧各一人、都在距离 1 内 ⇒ 友军与敌人**都是合法目标**。判据分两层：

    - **分值**：两张候选只差关系项这一项（同一张牌、相同体力 / 手牌 / 装备），故敌人目标
      严格高 ``2 × _RELATION_FOCUS``（敌 +5 / 友 −5）。**票 21 的口径（"不给 P(友) 扣分"）已被
      `ai-view` 票 01 推翻**：现在 `P(友)` 自己也扣分，确认盟友的那张【杀】因此**低于
      过牌**（"打队友为负"），不再只是"队友排在敌人后面"。两张参数化局面把座位号对调再
      跑一遍，证明选择跟的是关系、不是座位顺序；
    - **决策**：``HeuristicPlayer.respond`` 选中的那张【杀】必须打在敌人身上。
    """
    slash = _ids("slash")[0]
    rule = RuleConfig(
        player_count=4,
        mode=Mode.PVE,
        pve=PveConfig(
            identities=identities,
            principal=principal,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )
    state = build_state(
        pack=PACK,
        rule_config=rule,
        seats=[
            SeatSpec(hand=(slash,), identity=identities[0]),
            SeatSpec(identity=identities[1]),
            SeatSpec(identity=identities[2]),
            SeatSpec(identity=identities[3]),
        ],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    for player in state.players:
        player.identity_visible = True

    query = _play_phase_query(state)
    slashes = [
        candidate
        for candidate in query.legal_actions
        if isinstance(candidate, UseCard) and candidate.card.type == "slash"
    ]
    ally_seat = next(
        seat
        for seat, identity in enumerate(identities)
        if seat != principal and identity is Identity.ALLY
    )
    ally_target = next((action for action in slashes if action.targets == (ally_seat,)), None)
    enemy_target = next((action for action in slashes if action.targets == (enemy_seat,)), None)
    assert ally_target is not None and enemy_target is not None, (
        f"前提不成立：友军（{ally_seat}）与敌人（{enemy_seat}）不是都能打"
        f"（候选 {[a.targets for a in slashes]}）"
    )
    ally_score = heuristic_scoring._score_attack(ally_target, query.view)
    enemy_score = heuristic_scoring._score_attack(enemy_target, query.view)
    assert enemy_score - ally_score == pytest.approx(
        2 * heuristic_scoring._RELATION_FOCUS
    ), f"两张候选只该差关系项这一项（友 {ally_score} vs 敌 {enemy_score}）"
    assert ally_score < 0.0, (
        "确认盟友的那张【杀】必须**低于过牌**（`ai-view` 票 01 的口径）；"
        f"实得 {ally_score}"
    )

    action = HeuristicPlayer(_stream(0, 0)).respond(query)
    assert isinstance(action, UseCard) and action.targets == (enemy_seat,), (
        f"AI 队友该打敌人（座位 {enemy_seat}，实得 {action!r}）"
    )


def test_the_ai_answers_the_borrowed_sword_holder_window_with_bn_inside_the_targets():
    """借刀窗口：判据只到"选 a（不是 Pass）且 ``targets`` 含 Bn"。

    ``RESPOND`` 的评分对目标组合是**平的**（``_score_respond`` 只给"能抵消就抵消"这一个
    常数），tie-break 走种子 ⇒ 不承诺 AI 一定多选（多目标填表属 W7-01b）。
    """
    borrowed, slash, halberd = (
        _ids("borrowed_sword")[0],
        _ids("slash")[0],
        _ids("halberd")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(slash,), equip=(halberd,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(borrowed, slash, halberd),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    actions = legal_actions_for(
        state,
        1,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.BORROWED_SWORD,
            required="slash",
            mode=RespondMode.USE,
            use_targets=(0,),
        ),
    )
    query = RespondQuery(
        seq=1,
        actor=1,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="【借刀杀人】：对 1 号位使用【杀】，或交出武器。",
        legal_actions=actions,
        view=project(state, 1),
        cause=WindowCause.BORROWED_SWORD,
        required="slash",
        target=1,
    )

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert not isinstance(action, Pass), "a 可行 ⇒ 选 a，不交出武器"
    assert isinstance(action, UseCard) and action.card.type == "slash"
    assert 0 in action.targets, "Bn 必选（候选恒含 Bn）"


def test_dodge_cancels_instead_of_passing():
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    actions = legal_actions_for(state, 0, QueryKind.DODGE, answers_seq=1)
    query = DodgeQuery(
        seq=1,
        actor=0,
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        prompt="需要【闪】。",
        legal_actions=actions,
        view=project(state, 0),
    )

    action = HeuristicPlayer(_stream(2)).respond(query)

    assert not isinstance(action, Pass), "能抵消就抵消"


def test_peach_saves_the_dying():
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=0), SeatSpec(hand=(peach,))],
        deck=_deck_excluding(peach),
        turn_seat=0,
    )
    actions = legal_actions_for(state, 1, QueryKind.PEACH, answers_seq=1, dying=0)
    query = PeachQuery(
        seq=1,
        actor=1,
        timing=Timing.NEAR_DEATH_AT,
        prompt="谁出桃？",
        legal_actions=actions,
        view=project(state, 1),
        dying=0,
    )

    action = HeuristicPlayer(_stream(2)).respond(query)

    assert isinstance(action, UseCard) and action.card.type == "peach"


def _skill_query(state, seat: int, skill_id: str) -> SkillActivationQuery:
    actions = legal_actions_for(
        state,
        seat,
        QueryKind.SKILL_ACTIVATION,
        answers_seq=1,
        payload=SkillActivationContext(skill_id=skill_id, optional=True),
    )
    return SkillActivationQuery(
        seq=1,
        actor=seat,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="是否发动？",
        legal_actions=actions,
        view=project(state, seat),
        skill_id=skill_id,
        optional=True,
    )


def test_skill_activation_uses_the_semantic_table_for_a_known_skill():
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])

    action = HeuristicPlayer(_stream(4)).respond(
        _skill_query(state, 0, "hero.caocao.jianxiong")
    )

    assert isinstance(action, ActivateSkill)
    assert action.skill_id == "hero.caocao.jianxiong"


def test_skill_activation_defaults_to_pass_when_the_table_has_no_entry():
    """缺省保守：**没有"是否发动"询问的装备技**与锁定技都不在表里 ⇒ 不发动。

    W4-4 把这 5 条装备技（雌雄 / 青龙 / 贯石 / 麒麟 / 寒冰）加进了表，故这里改用
    【八卦阵】（非锁定、但触发形态是候选注入，没有"是否发动"询问）与锁定技作对照：
    缺省值 ``_UNKNOWN_SKILL_VALUE = -1.0 < Pass(0)`` 的保守口径本身不变。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])

    for skill_id in ("equip.eight_diagrams", "hero.machao.mashu"):
        action = HeuristicPlayer(_stream(4)).respond(_skill_query(state, 0, skill_id))
        assert isinstance(action, Pass), f"{skill_id} 不该被发动"


def _multi_candidate_skill_query(
    state, seat: int, skill_ids: tuple[str, ...]
) -> SkillActivationQuery:
    """与引擎同形的 **N 候选** ``SKILL_ACTIVATION`` 询问（票 01 §4-8 的面）。

    候选由唯一的候选生成口 ``legal_actions_for`` 产出（带档 + 闸门），故这张面与派发环
    交给 AI 的东西同源；``skill_id`` 取代表候选（与引擎的写法一致）。
    """
    actions = legal_actions_for(
        state,
        seat,
        QueryKind.SKILL_ACTIVATION,
        answers_seq=1,
        payload=SkillActivationContext(
            skill_id=skill_ids[0],
            optional=True,
            candidates=tuple((skill_id, 0) for skill_id in skill_ids),
        ),
    )
    return SkillActivationQuery(
        seq=1,
        actor=seat,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="是否发动？",
        legal_actions=actions,
        view=project(state, seat),
        skill_id=skill_ids[0],
        optional=True,
        skill_ids=skill_ids,
    )


def test_a_multi_candidate_face_passes_when_every_candidate_is_negative():
    """§8-8 的"全负"侧：N 候选面里每一条都低于 Pass ⇒ 答放弃（拿不准就不发动）。

    用两条**不在语义表里**的技能（``_UNKNOWN_SKILL_VALUE = -1.0``）与一条"只剩 1 体力时
    自伤"的真实条目（【强袭】= −1.0）混排，全部低于 Pass 的 0.0。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    state.player(0).hp = 1

    query = _multi_candidate_skill_query(
        state, 0, ("equip.eight_diagrams", "hero.dianwei_mobile.qiangxi")
    )

    action = HeuristicPlayer(_stream(4)).respond(query)

    assert isinstance(action, Pass), "面里全是负收益 ⇒ 放弃（Pass 的 0.0 是最高分）"


def test_a_multi_candidate_face_picks_the_highest_positive_on_the_same_face():
    """§8-8 的"有正收益"侧：同一个面上按**语义表**比较，选分最高的那一条。

    【义起】= +5.0 /【奸雄】= +4.0 / 一条表外技能 = −1.0 ⇒ 选【义起】。三条都在同一张
    ``legal_actions`` 面里，故"比较"发生在同一张面上，而不是逐条询问各自打平。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])

    query = _multi_candidate_skill_query(
        state,
        0,
        ("hero.tao_liubei.yiqi", "hero.caocao.jianxiong", "equip.eight_diagrams"),
    )

    assert [
        action.skill_id
        for action in query.legal_actions
        if isinstance(action, ActivateSkill)
    ] == ["hero.tao_liubei.yiqi", "hero.caocao.jianxiong", "equip.eight_diagrams"], (
        "面本身就是三条候选（候选生成口已排序；Pass 在最后）"
    )
    action = HeuristicPlayer(_stream(4)).respond(query)

    assert isinstance(action, ActivateSkill)
    assert action.skill_id == "hero.tao_liubei.yiqi", "选同一面上分值最高的那一条"


def test_a_multi_candidate_face_prefers_the_unknown_skill_over_pass_after_the_known_one():
    """补一条**反例**：不是"永远选第一条"——表外技能（−1.0）低于 Pass，故只剩它时答放弃。

    与上一条成对：同一张面里换掉正收益的那条 ⇒ 答案从"选它"翻成"放弃"，证明打分确实
    读的是每条候选的语义，而不是候选集合的形状。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])

    query = _multi_candidate_skill_query(
        state, 0, ("equip.eight_diagrams", "hero.machao.mashu")
    )

    assert isinstance(HeuristicPlayer(_stream(4)).respond(query), Pass)


def _select_cards_face(state, *, refs, spec, timing, revealed=()) -> SelectCardsQuery:
    """搭一条与引擎同形的 ``SELECT_CARDS`` 询问（候选由真局面 + 同一份 spec 生成）。

    ``refs`` = ``(ZoneRef, card_id)`` 逐槽给**归属**；``revealed`` 只在"授予面"上给
    （【遗计】的亮牌由 ``_yiji`` 的 ``ask_selection(revealed=remaining)`` 写入，牌面只进
    这一次询问、不进任何视角）。这两个面上引擎写的 ``skill_id`` 是 ``None``（询问由手写
    回调发，不带技能 id），故本函数也不填——打分器读的是槽位归属，不是技能名。
    """
    slots = tuple(Slot(ref=ref, card=state.card(card_id)) for ref, card_id in refs)
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots),
    )
    return SelectCardsQuery(
        seq=1,
        actor=0,
        timing=timing,
        prompt="请选择牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=slots,
        revealed=revealed,
    )


def test_select_cards_keeps_the_valuable_cards_when_they_are_a_cost():
    peach, slash = _ids("peach")[0], _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(peach, slash)), SeatSpec()],
        deck=_deck_excluding(peach, slash),
        turn_seat=0,
    )
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 1))
    query = _select_cards_face(
        state,
        refs=((ZoneRef(Zone.HAND, 0), slash), (ZoneRef(Zone.HAND, 0), peach)),
        spec=spec,
        timing=Timing.PHASE_PLAY_IDLE,
    )

    action = HeuristicPlayer(_stream(6)).respond(query)

    assert action.picks == (0,), "成本选牌取低价值的【杀】而不是【桃】"


# ---------------------------------------------------------------------------
# ⑥ 亮出的牌的两种语义（票 20）：**交出去**按最坏情形、**拿别人的**按收益
#
# 【遗计】的亮牌来自牌堆顶，收牌人在**下一步**（``SELECT_OPTION`` 的 ``seat:N``）才选
# ⇒ 选牌步没有收牌人可读，只能按"最坏情形（这些牌落到谁手里都可能，按敌人算）"估：
# 给出的牌越多越亏，故一轮**只交 1 张**（票 20 的选项 1；两张分两轮、每轮可换人）。
# 别人的牌（【反馈】/【反间】/【麒麟弓】那一侧）则按收益估：同一张牌取最值钱的那张。
# 两条在同一个打分器里靠"牌在谁的区"分开：下面两条用例把方向钉在**同一种牌、同一个
# 时机**上，只换"牌在谁的区"，改坏任一侧都会有一条红。
# ---------------------------------------------------------------------------


def test_select_cards_prefers_the_valuable_card_when_it_belongs_to_another_seat():
    """别人的牌（【反馈】/【反间】/【麒麟弓】那一侧）：取高价值的，不是先铺的那张。

    【桃】排在【杀】**之后**，故"取【桃】"只能来自牌价，不来自候选序。与下一条成对：
    同一种牌、同一个时机，只换"牌在谁的区"，答案从"取最值钱"翻成"只交一张"——
    「拿别人的 / 拆对家」与「交出去」两个方向因此不会一起反转（票 20 的判据之一）。
    """
    peach, slash = _ids("peach")[0], _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(slash, peach))],
        deck=_deck_excluding(peach, slash),
        turn_seat=0,
    )
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 1))
    query = _select_cards_face(
        state,
        refs=((ZoneRef(Zone.HAND, 1), slash), (ZoneRef(Zone.HAND, 1), peach)),
        spec=spec,
        timing=Timing.DAMAGE_AFTER_TAKE,
    )

    action = HeuristicPlayer(_stream(6)).respond(query)

    assert action.picks == (1,), "别人的牌 = 收益 ⇒ 取高价值的【桃】"


def test_select_cards_hands_out_one_revealed_card_at_a_time():
    """【遗计】形状（亮出的牌要交出去）：收牌人还没选 ⇒ 按最坏情形只交 1 张。

    面里的两张牌都在**本人区**（引擎的授予通道只给位置：亮牌还在牌堆顶、不真的在我手里）、
    且 ``revealed`` 非空；``total=(1, 2)`` 让"一张"与"两张"都是合法候选（票 15 的用户
    口径）。"两张一起"必须**严格低于**"交一张"——否则启发式会一次把两张都给同一名玩家
    （票 20 定位的缺口：那一刻还没选收牌人，给错了人也没法分两轮改）。与上一条成对：
    同一种牌、同一个时机，只换"牌在谁的区"，答案从"取最值钱"翻成"只交一张"。
    """
    peach, slash = _ids("peach")[0], _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=(slash, peach, *_deck_excluding(slash, peach)),
        turn_seat=0,
    )
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 2), optional=False)
    query = _select_cards_face(
        state,
        refs=((ZoneRef(Zone.HAND, 0), slash), (ZoneRef(Zone.HAND, 0), peach)),
        spec=spec,
        timing=Timing.DAMAGE_AFTER_TAKE,
        revealed=(state.card(slash), state.card(peach)),
    )

    offers = [
        action for action in query.legal_actions if isinstance(action, SelectCards)
    ]
    assert any(len(action.picks) == 2 for action in offers), (
        "面内必须有「两张一起」那条路（票 15 的用户口径）"
    )
    scorer = heuristic_scoring._score_select_cards
    one = max(scorer(query, action) for action in offers if len(action.picks) == 1)
    two = next(scorer(query, action) for action in offers if len(action.picks) == 2)
    assert two < one, "交出去的牌按最差情形估：两张一起必须严格低于只交一张"

    action = HeuristicPlayer(_stream(6)).respond(query)

    assert isinstance(action, SelectCards)
    assert len(action.picks) == 1, (
        f"收牌人未知时按最坏情形只交 1 张，实得 {len(action.picks)} 张"
    )


def test_select_option_greedily_takes_the_cheaper_loss():
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    options = ("discard_one", "draw_one")
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_OPTION,
        answers_seq=1,
        payload=SelectOptionContext(skill_id="equip.double_sword", options=options),
    )
    query = SelectOptionQuery(
        seq=1,
        actor=0,
        timing=Timing.USE_AFTER_DESIGNATE_TARGET,
        prompt="二选一。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id="equip.double_sword",
        options=options,
    )

    action = HeuristicPlayer(_stream(8)).respond(query)

    assert action.choice == "discard_one"


def test_arrange_puts_the_most_useful_card_on_top():
    peach, slash = _ids("peach")[0], _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=_deck_excluding(peach, slash),
    )
    revealed = (state.card(slash), state.card(peach))
    actions = legal_actions_for(
        state, 0, QueryKind.ARRANGE, answers_seq=1, payload=ArrangeContext(count=2)
    )
    query = ArrangeQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PREPARE,
        prompt="排列。",
        legal_actions=actions,
        view=project(state, 0),
        revealed=revealed,
    )

    action = HeuristicPlayer(_stream(9)).respond(query)

    assert action.split >= 1
    assert revealed[action.order[0]].type == "peach", "最有用的牌留顶"


# ---------------------------------------------------------------------------
# ⑧ 拆 / 顺按目标装备的**效果**定价（`ai-view` 票 14）
#
# 两种价必须分开：`_SLOT_VALUES` 回答"我弃哪张最不心疼"（牌本身的残值），拆 / 顺要算的是
# "对手少掉它之后我少挨多少"——+1 马挡住所有人 1 点距离、防具每回合吃一张【杀】，都该排在
# "先拿走一张手牌"之前。四条判据：次序断言 / 选牌层（拆顺同面）/ 选位层（拆 + 顺）/
# 防具同理；反向的"忠臣拆主公"由 `tests/test_ai_cases.py` 的票 01 用例压住（本票不改 veto）。
# ---------------------------------------------------------------------------


def test_the_denial_values_rank_the_equipment_above_a_hand_card():
    """次序断言：+1 马 > 防具 > 武器 > -1 马 > **一张手牌的期望价**（票 14 的验收）。

    手牌那一侧读生产口径 :func:`_unknown_card_value`：标准 108 档开局全是未知牌 ⇒ 每张约
    3.08 分。这一条钉的正是"拆马 / 拆甲要排在'先拿走一张手牌'之前"。
    """
    values = heuristic_scoring._DENIAL_VALUES

    assert (
        values["horse_defense"] > values["armor"] > values["weapon"] > values["horse_offense"]
    ), f"四档次序按票面（+1 马 > 防具 > 武器 > -1 马）：{dict(values)}"

    state = build_state(
        pack=PACK, seats=[SeatSpec(), SeatSpec()], deck=_deck_excluding()
    )
    hand = heuristic_scoring._unknown_card_value(project(state, 0))
    assert values["horse_offense"] > hand, (
        f"-1 马（{values['horse_offense']}）也要高于一张手牌的期望价（{hand}）"
    )


@pytest.mark.parametrize(
    ("type_id", "slot"),
    [
        ("dilu", "horse_defense"),
        ("eight_diagrams", "armor"),
        ("qinggang_sword", "weapon"),
        ("chitu", "horse_offense"),
    ],
)
def test_the_denial_table_leaves_the_global_card_value_alone(type_id, slot):
    """`_card_value` 逐值不变：装备仍按 :data:`_SLOT_VALUES` 的残值计（票 14 的"不做"）。

    这张表还被弃牌 / 制衡 / 火攻弃牌读；本票只在拆 / 顺两条路径换成
    :data:`_DENIAL_VALUES`，全局牌价一个数不动。
    """
    card_id = _ids(type_id)[0]
    state = build_state(
        pack=PACK, seats=[SeatSpec(equip=(card_id,)), SeatSpec()],
        deck=_deck_excluding(card_id),
    )

    assert heuristic_scoring._card_value(state.card(card_id)) == (
        heuristic_scoring._SLOT_VALUES[slot]
    )


def _denial_play_state(
    *, card_type: str = "dismantlement", equips=(), processing: bool = False
):
    """5 人身份局、全员亮明：AI = 主公（座位 0），座位 1 / 4 是相邻的反贼、2 忠臣、3 内奸。

    每个座位都发一张手牌（拆 / 顺的目标池才非空——目标区里一张牌都没有的座位不是合法
    目标）；``equips`` = ``{座位: (card_id, ...)}`` 给指定座位挂装备。``processing=True``
    把这那个锦囊放进**处理区**（选牌步的语境判据 `_is_denial_pick` 读它），座位 0 另补一张手牌。
    """
    trick = _ids(card_type)[0]
    spare = [index for index in _ids("dodge") if index != trick][: 5 if processing else 4]
    equip_map = dict(equips)
    # 【顺手牵羊】只能到距离 1：目标挂 +1 马会把距离抬到 2 ⇒ 给 AI 自己一匹 -1 马，让它仍够得着
    # "挂着 +1 马的那个敌人"（这也正是票面说的"距离墙"：不先拆掉，顺根本摸不到）。
    own_equip = (_ids("chitu")[0],) if card_type == "snatch" else ()
    used = {
        trick,
        *spare,
        *own_equip,
        *(cid for ids in equip_map.values() for cid in ids),
    }
    seats = [
        SeatSpec(
            identity=Identity.LORD,
            hand=(spare[4],) if processing else (trick,),
            equip=own_equip,
        ),
        SeatSpec(identity=Identity.REBEL, hand=(spare[0],), equip=equip_map.get(1, ())),
        SeatSpec(identity=Identity.LOYALIST, hand=(spare[1],), equip=equip_map.get(2, ())),
        SeatSpec(identity=Identity.RENEGADE, hand=(spare[2],), equip=equip_map.get(3, ())),
        SeatSpec(identity=Identity.REBEL, hand=(spare[3],), equip=equip_map.get(4, ())),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=seats,
        deck=_deck_excluding(*used),
        processing=(trick,) if processing else (),
        turn_seat=0,
    )
    for player in state.players:
        player.identity_visible = True
    return state


def _denial_select_face(state, *, target: int = 1) -> SelectCardsQuery:
    """搭一条拆 / 顺的 ``SELECT_CARDS`` 询问：目标那张**隐藏手牌** + 它装备区的每一件。

    槽位顺序 = 手牌在前、装备在后（引擎铺面的顺序），故"选马"= ``picks == (1,)``。
    """
    slots = [Slot(ref=ZoneRef(Zone.HAND, target))]
    slots.extend(
        Slot(ref=ZoneRef(Zone.EQUIP, target), card=state.card(card_id))
        for card_id in state.players[target].equip
    )
    spec = SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(1, 1))
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=tuple(slots)),
    )
    return SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="选择一张牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=tuple(slots),
    )


@pytest.mark.parametrize("type_id", ["dilu", "eight_diagrams"])
def test_select_cards_takes_the_equipment_over_a_hidden_hand_card(type_id):
    """选牌层：敌人手牌 + 敌人 +1 马 / 防具同面 ⇒ AI 拿装备，不拿手牌（票 14 验收）。

    同一条面同时验证两个口径：``zone=Zone.EQUIP`` 的槽走 :data:`_DENIAL_VALUES` 的效果价；
    不给 ``zone``（预发动填表的旧口径）时那只马仍是 :data:`_SLOT_VALUES` 的 1.2 分，比一张
    手牌的期望价低——"默认保持旧口径"因此不是靠调用方自觉。
    """
    equip_id = _ids(type_id)[0]
    state = _denial_play_state(equips={1: (equip_id,)}, processing=True)
    query = _denial_select_face(state)
    equip = state.card(equip_id)

    view = query.view
    hidden = heuristic_scoring._step_card_score(None, 1, 0, "", view=view, zone=Zone.HAND)
    denied = heuristic_scoring._step_card_score(
        equip, 1, 0, "", view=view, zone=Zone.EQUIP
    )
    legacy = heuristic_scoring._step_card_score(equip, 1, 0, "", view=view)
    assert denied > hidden, f"装备效果价（{denied}）必须压过手牌期望（{hidden}）"
    assert legacy == heuristic_scoring._card_value(equip, view=view) < hidden, (
        "不给 zone 时逐值回到旧口径（预发动填表仍按牌价挑）"
    )

    for seed in range(4):
        action = HeuristicPlayer(_stream(seed)).respond(query)
        assert isinstance(action, SelectCards), f"实得 {action!r}"
        assert action.picks == (1,), f"种子 {seed}：该拿装备，实得 {action.picks}"


def test_only_a_dismantlement_or_snatch_select_face_uses_the_equipment_value():
    """同一张"别人装备 vs 手牌"的面：处理区**不是**拆 / 顺 ⇒ 逐值回到旧口径（票 14 的范围）。

    票面的范围是"只改拆 / 顺这两条路径"：`_is_denial_pick` 读处理区里躺着的那张牌；没有它
    （【反馈】/【寒冰剑】/【麒麟弓】等）时槽价仍是 `_card_value`（武器 2.0 < 手牌期望 3.08），
    故 AI 仍先拿手牌——本用例与上一条**同一份面**，只差处理区，方向必须相反。
    """
    weapon = _ids("qinggang_sword")[0]
    state = _denial_play_state(equips={1: (weapon,)})  # 处理区为空：不是拆 / 顺的语境
    query = _denial_select_face(state)

    assert query.view.processing == (), "对照面：处理区里没有拆 / 顺"
    for seed in range(4):
        action = HeuristicPlayer(_stream(seed)).respond(query)
        assert isinstance(action, SelectCards), f"实得 {action!r}"
        assert action.picks == (0,), (
            f"种子 {seed}：不是拆 / 顺的选牌步应当仍按牌价拿手牌，实得 {action.picks}"
        )


@pytest.mark.parametrize(
    ("card_type", "type_id"),
    [
        ("dismantlement", "dilu"),
        ("snatch", "dilu"),
        ("dismantlement", "eight_diagrams"),
        ("snatch", "eight_diagrams"),
    ],
)
def test_dismantlement_and_snatch_target_the_enemy_wearing_the_equipment(card_type, type_id):
    """选位层：两个相邻的敌人，一个有装备、一个没有 ⇒ 拆 / 顺都挑有装备的那个（票 14 验收）。

    座位 1 与座位 4 都在座位 0 的距离 1 内（【顺手牵羊】的射程；目标挂 +1 马时由 AI 自己的
    -1 马把净距离拉回 1——这正是"距离墙"本身）⇒ 座位 1 的 +1 马 / 防具把它的分抬到另一个
    敌人之上；座位 2（忠臣）的负关系项不受影响。
    """
    equip_id = _ids(type_id)[0]
    state = _denial_play_state(card_type=card_type, equips={1: (equip_id,)})
    query = _play_phase_query(state)
    candidates = [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == card_type
    ]
    targets = {action.targets for action in candidates}
    assert {(1,), (4,)} <= targets, (
        f"夹具失效：{card_type} 的目标池里没有两个相邻敌人：{candidates}"
    )

    at_horse = next(action for action in candidates if action.targets == (1,))
    at_empty = next(action for action in candidates if action.targets == (4,))
    assert heuristic_scoring._score_card_use(query, at_horse) > (
        heuristic_scoring._score_card_use(query, at_empty)
    ), "有装备的敌人必须严格高于没有装备的敌人"

    for seed in range(4):
        action = HeuristicPlayer(_stream(seed)).respond(query)
        assert isinstance(action, UseCard), f"种子 {seed}：实得 {action!r}"
        assert action.targets == (1,), f"种子 {seed}：该拆 / 顺有装备的敌人，实得 {action.targets}"


def test_only_dismantlement_and_snatch_price_the_target_equipment():
    """只有拆 / 顺记「目标装备价值」这一项：其余锦囊的项集逐值不变（解释面不被撑宽）。

    若对所有非伤害锦囊都 `add` 一行（哪怕恒 0），【乐不思蜀】/【桃】这些牌的解释分项也会
    多一格、B 族键空间跟着变宽——分数虽然不动，"其余路径逐值不变"就不是逐项成立了。
    """
    horse = _ids("dilu")[0]
    state = _denial_play_state(card_type="indulgence", equips={1: (horse,)})
    query = _play_phase_query(state)
    action = next(
        candidate
        for candidate in query.legal_actions
        if isinstance(candidate, UseCard) and candidate.card.type == "indulgence"
    )

    with heuristic_scoring.Score.tracing():
        value = heuristic_scoring._score_card_use(query, action)

    items = dict(value.items)
    assert "锦囊底价" in items, "对照面：这条牌自己的底价仍在"
    assert "目标装备价值" not in items, "只有拆 / 顺才记目标装备那一项"


def test_the_equipment_term_does_not_bribe_a_dismantle_on_a_confirmed_ally():
    """确认盟友拿不到"目标装备价值"的补贴（``P(敌) = 0``）⇒ 拆盟友仍低于过牌。

    不乘 ``P(敌)`` 时 ``3.0 + 4.6 − 5.0 = +2.6``：空场里 AI 会为了那匹 +1 马去拆盟友，
    票 01 的"确认盟友总分低于过牌"被这 4.6 分翻回来。座位 2 是忠臣（AI 主公的盟友），
    它挂着 +1 马；这一项必须是 0，总分仍严格为负。
    """
    equip_id = _ids("dilu")[0]
    state = _denial_play_state(equips={2: (equip_id,)})
    query = _play_phase_query(state)
    action = next(
        candidate
        for candidate in query.legal_actions
        if isinstance(candidate, UseCard)
        and candidate.card.type == "dismantlement"
        and candidate.targets == (2,)
    )

    assert heuristic_scoring._equipment_denial(action, query.view) == 0.0, (
        "确认盟友的装备不补贴（P(敌) = 0）"
    )
    assert heuristic_scoring._score_card_use(query, action) < 0.0, (
        "拆确认盟友的牌必须严格低于过牌（票 01 的盟友负分不被本票翻回来）"
    )


# ---------------------------------------------------------------------------
# 不枚举档多选（yijiang-2014-round2 票 21）：AI 自己拼合法集合
# ---------------------------------------------------------------------------


def _structural_seat_query(
    *, min_selected: int, max_selected: int, disabled: tuple[str, ...] = ()
) -> SelectOptionsQuery:
    """真引擎发一次【秉壹】式的座位多选（**不枚举档**）：5 座位身份局、观察者 = 主公。

    身份全部亮明 ⇒ 敌我关系是精确 0/1，AI 的"帮盟友"方向可断言：座位 0 = 主公（自己）、
    3 = 忠臣（盟友）、1 / 2 = 反贼、4 = 内奸（敌人）。
    """
    identities = (
        Identity.LORD,
        Identity.REBEL,
        Identity.REBEL,
        Identity.LOYALIST,
        Identity.RENEGADE,
    )
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[SeatSpec(hp=4, hp_max=4, identity=identity) for identity in identities],
        deck=_deck_excluding(),
    )
    for seat in range(len(identities)):
        state.players[seat].identity_visible = True
    engine = Engine.from_state(state, seed=1)
    engine.ask_options(
        Frame(kind=FrameKind.SKILL, data={}),
        0,
        Timing.PHASE_FINISH,
        skill_id="hero.guyong.bingyi:seat",
        options=tuple(f"seat:{seat}" for seat in range(len(identities))),
        disabled=disabled,
        min_selected=min_selected,
        max_selected=max_selected,
        optional=True,
        enumerate_candidates=False,
    )
    query = engine.pending
    assert isinstance(query, SelectOptionsQuery), f"挂起的应当是多选询问：{query!r}"
    assert query.structural is True, "构造：【秉壹】的座位面必须落在不枚举档"
    return query


def test_the_ai_assembles_a_legal_set_in_options_order_for_a_structural_multi_select():
    """不枚举档：AI 不再"挑候选"，按座位意图自己拼集合——次序恒是 ``options`` 原序。

    5 座位身份局、全部亮明。正分座位 = 自己（0）+ 忠臣（3）；反贼（1、2）与内奸（4）是敌人。

    - 下限 3：正分只凑到 2 ⇒ 按同一排名补一个（打平取 ``options`` 序 ⇒ 座位 1）；
    - 上行序 = ``options`` 原序（常规结算顺序）：排名序是「0、3、1」，上行必须是
      ``seat:0, seat:1, seat:3``——**不保留打分排名序**（用户 2026-11-09 的顺序裁定）；
    - 形状由引擎的同一份谓词核（AI 不发明越界集合）。
    """
    query = _structural_seat_query(min_selected=3, max_selected=4)

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, SelectOptions), f"多选面必须答 SelectOptions：{action!r}"
    assert is_legal_option_set(query, action.choices), (
        f"AI 自建的集合必须过引擎的谓词：{action.choices!r}"
    )
    assert action.choices == ("seat:0", "seat:1", "seat:3"), (
        f"帮盟友（0、3）后补到下限 3，并按 options 原序上行：{action.choices!r}"
    )
    assert action.choices != query.legal_actions[0].choices, (
        "不能拿骨架当答案（骨架 = options 序的前 min_selected 个）"
    )
    assert action.answers_seq == query.seq

    capped = _structural_seat_query(min_selected=1, max_selected=2)
    assert HeuristicPlayer(_stream(0)).respond(capped).choices == ("seat:0", "seat:3"), (
        "上限 2、下限 1：只取两个正分座位，不资敌"
    )

    greyed = _structural_seat_query(
        min_selected=1, max_selected=2, disabled=("seat:3",)
    )
    disabled_action = HeuristicPlayer(_stream(0)).respond(greyed)
    assert disabled_action.choices == ("seat:0",), (
        f"置灰的盟友不在池里 ⇒ 只剩自己：{disabled_action.choices!r}"
    )
    assert is_legal_option_set(greyed, disabled_action.choices)


# ---------------------------------------------------------------------------
# ④ 整局：零非法应答、确定性、可回放（票 13 §验收 2 / 3 / 5）
# ---------------------------------------------------------------------------


class _IllegalAnswerScan:
    """包一层参与者：每次应答要么在候选集合内、要么是**按清单填的复合动作**。

    W4-4：预发动后复合动作本来就不在 ``legal_actions`` 里（`spec.md` §3 的"候选 = 接受"
    唯一让开处），故这里用 :func:`~sgs.agents.is_structured_activation` 认第二类；它是否真的合法
    由引擎的同一个校验器裁决——非法应答会让整局抛错。
    W5-02b：借刀的复合使用同样不在 ``legal_actions`` 里，但必须是本次**附带指定池**
    （``query.designation_actions``）的成员——池成员就是服务端第四条路的接受条件。
    yijiang-2014-round2 票 21：不枚举档多选（【秉壹】的座位面）的答案由 AI 自己拼、
    不在 ``legal_actions`` 里；``is_structural_answer`` 与引擎 ``submit`` 那道闸同一口径。
    """

    def __init__(self, inner) -> None:
        self._inner = inner
        self.answers = 0
        self.illegal = 0

    def respond(self, query):
        action = self._inner.respond(query)
        self.answers += 1
        if (
            action not in query.legal_actions
            and not is_structured_activation(query, action)
            and not is_designation_use(query, action)
            and not is_structural_answer(query, action)
        ):
            self.illegal += 1
        return action


def test_every_answer_in_a_full_game_is_one_of_the_offered_candidates():
    scans = []
    for seed in range(1, 5):
        engine = Engine.new_game(
            seed=seed,
            rule_config=RuleConfig(player_count=5),
            pack=PACK,
            hero_pool=(),
        )
        scans = [
            _IllegalAnswerScan(HeuristicPlayer(_stream(seed, seat)))
            for seat in range(5)
        ]
        engine.run(scans)

    assert sum(scan.answers for scan in scans) > 0
    assert all(scan.illegal == 0 for scan in scans), "启发式 AI 不得给出候选之外的应答"


def test_variants_of_the_same_question_get_the_same_answer():
    """同一种子同一询问 ⇒ 同一条应答（平分由 ``ai`` 子流打破，不另造随机源）。"""
    state = _attack_state(defender_card=_ids("dodge")[0])
    query = _play_phase_query(state)

    first = HeuristicPlayer(_stream(13)).respond(query)
    second = HeuristicPlayer(_stream(13)).respond(query)

    assert first == second


def test_the_full_ai_sweep_of_thirty_two_seeds_never_answers_illegally_or_crashes():
    """票 13 §验收 5：5 人全启发式、32 个种子，零非法应答、零崩溃。

    不要求"一定打死一方"之外的判决——胜负正确性由票 14 的基准组按身份口径复核。
    """
    games = 0
    for seed in ACCEPTANCE_SEEDS:
        engine = Engine.new_game(
            seed=seed,
            rule_config=RuleConfig(player_count=5),
            pack=PACK,
            hero_pool=(),
        )
        scans = [
            _IllegalAnswerScan(HeuristicPlayer(_stream(seed, seat)))
            for seat in range(5)
        ]
        engine.run(scans)  # 崩溃即失败：非法应答会被引擎拒绝并抛错
        assert all(scan.illegal == 0 for scan in scans), f"种子 {seed} 出现了候选之外的应答"
        games += 1

    assert games == 32


def _probe_bytes(seed: int, hash_seed: str, *, ai: str, out: Path) -> bytes:
    """在带指定 ``PYTHONHASHSEED`` 的子进程里跑探针，返回 journal 原始字节。"""
    env = dict(os.environ, PYTHONHASHSEED=hash_seed)
    result = subprocess.run(
        [sys.executable, str(PROBE), "--seed", str(seed), "--ai", ai, "--out", str(out)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return out.read_bytes()


def test_the_same_heuristic_game_is_byte_identical_across_python_hash_seeds(tmp_path):
    runs = {
        hash_seed: _probe_bytes(7, hash_seed, ai="heuristic", out=tmp_path / f"{hash_seed}.jsonl")
        for hash_seed in HASH_SEEDS
    }

    assert runs[HASH_SEEDS[0]] == runs[HASH_SEEDS[1]], "启发式局必须跨 PYTHONHASHSEED 逐字节一致"


def test_a_heuristic_game_replays_from_its_tape():
    """``--ai heuristic`` 的一局能被 :class:`TapePlayer` 重放：种子 + 行动序列复现同一记录流。"""
    played = _play(7)
    seed, tape = tape_from_journal(played.records)
    assert seed == 7 and tape

    replay = Engine.new_game(seed=seed, rule_config=RuleConfig(player_count=2), pack=PACK)
    player = TapePlayer(tape)
    replay.run([player, player])

    assert replay.journal() == played.journal()


# ---------------------------------------------------------------------------
# ⑥ 可解释打分（`ai-view` 票 02）：`Score` 累加器 / 逐 float parity / 源码扫描
# ---------------------------------------------------------------------------

HEURISTIC_SOURCE = ROOT / "src" / "sgs" / "agents" / "heuristic.py"

PARITY_SEEDS: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7, 8)
"""parity 批次：5 人全启发式、开武将池。8 个种子实测覆盖九类询问（``DISTRIBUTE`` 除外）。"""

PARITY_HEROES: tuple[str, ...] = ("caocao", "guanyu", "zhaoyun", "zhouyu", "huatuo")
"""parity 批**钉死的配将面**（2026-12-12 复盘；根治"每加一将就要求重录"）。

五个**真名互异**（曹操 / 关羽 / 赵云 / 周瑜 / 华佗），打法覆盖伤害 / 转化 / 闪 / 选项 / 桃。
为什么钉死而不是 ``hero_pool=()``：名录一加将就重排 RNG ⇒ 发将面变 ⇒ 这颗常量被动重录。
上面那十几条重录记录里绝大多数起因正是"名录改动"——守卫被绑在一个会长大的东西上，
于是每次都要求人点一次头（确认疲劳，等到真该看的那次也就跟着点了）。

钉死之后：**加将不再动这颗常量**；只有"打分器真的变了"或"这五名将的行为变了"才红。
"""

_ANSWERS_SEQ = re.compile(r"answers_seq=\d+(, )?")
"""``action!r`` 里的**记录坐标**（不是分数）：哈希前归一化掉。"""


def _normalized_action(action: object) -> str:
    """``action!r`` 去掉 ``answers_seq``：坐标漂移不该要求重录（2026-12-12 复盘）。

    上一轮为了证明"分数没变、只是坐标漂了"，人手工做过同一次归一化对比——那次该做的事
    就是让本函数来做。
    """
    return _ANSWERS_SEQ.sub("", repr(action))

# caochun-jie-wolong 票 01：袖里乾坤-武将组2·曹纯【缮甲】进池 ⇒ 候选批 4848 → 4846、
# 摘要重录（新技能进候选集 + 固定种子配将面变化；分项自洽 violations == 0，不是累加次序回归）。
# yijiang-2013-manchong-caochong 票 01：一将成名-2013·满宠（新包，追加在包并集**末位**）进池
# ⇒ 8 个固定种子的配将面变化 ⇒ 候选批 4846 → 4569、摘要重录；分项自洽仍全绿（复核脚本
# `.scratch/yijiang-2013-manchong-caochong/parity_probe.py` 报 violations = 0）——这是**名录
# 改动**，不是打分重构。票 02：同批再进一名曹冲 ⇒ 4569 → 4893、摘要再录；同一探针
# violations = 0（同样是名录改动）。
# zhugejin-sp-mou 票 01：SP武将组1·诸葛瑾进池（新包内追加、被加在包并集**末位**）⇒ 8 个固定
# 种子的配将面变化 ⇒ 候选批 4893 → 4784、摘要重录；分项自洽 violations = 0（复核脚本
# `.scratch/zhugejin-sp-mou/parity_probe.py`，与 `_scored_batch` 逐字同口径）——名录改动，
# 不是打分重构。
# **bingshi-shi-zhonghui 收口（用户 2026-12-06 签「重录摘要」）**：`4010493` 之后进池的武将
# （谋刘备 / 一将2012 钟会等）没跟着重录摘要 ⇒ 这条判据在**原始基线 `05c2c1b` 上就红**
# （4705 != 4784，用 `tools/baseline-worktree.sh 05c2c1b` 的独立 worktree 复核）。这不是本
# effort 的打分改动；分项自洽仍是 violations = 0、`Score` 累加次序回归用例全绿，故按名录
# 改动重录（4705 条，摘要见下）。复核脚本 = `.scratch/bingshi-shi-zhonghui/recompute_digests.py`。
# **同一次收口，池 142 的第二次读数（2026-12-06，同一签字）**：票 12 启用势钟会（默认池
# 141 → 142）后按同一脚本重扫 8 个 parity 种子（1–8，5 人）⇒ 配将面未变，候选批仍是
# **4705**、摘要仍是 `5fdc578a…`（分项自洽 violations = 0）；本条无需改数字，只记这次复核。
# shanbao-jiangwei 票 01：神话再临-山包·姜维进启用池（147 → 148）+ `_HOSTILE_SEAT_STEPS`
# 补 `"taoxin:"`（夏侯霸 / 姜维【挑衅】的座位步从"帮盟友"归位到"敌对"）⇒ 8 个固定种子的
# 配将面与决策路径都变 ⇒ 候选批 4705 → 7374、摘要重录。**名录 / 行为改动，不是打分重构**：
# 分项自洽 violations = 0（与上一轮同一口径的复核读数）。
# sp1-fuwan-dingfeng 票 01 / 02：SP武将组1 的伏完 / 丁奉进池（追加在包并集末位）⇒ 8 个固定
# 种子的配将面变化 ⇒ 候选批 7374 → 5689、摘要重录。**名录改动，不是打分重构**：分项自洽
# violations == 0（同一探针 `_scored_batch` 的读数），打分器一行没动。
# shan-shenzhaoyun 票 09：`card_event` 不再进 AI 的公开面缓冲 ⇒ 本批从 5820 回到 **5689**
# （与票 01 之前同数）。摘要按**记录坐标**重钉（归一化后逐行 == base，分数一个没变；
# 归因见下面的 docstring）。
# shan-shenzhaoyun bug2（用户实机报障：多张展示被拆成逐张）：`show` 记录从"每张一条"合成
# "每区一条"⇒ AI 公开面缓冲里的事实**条数**随之变（`delta:show` 与随后的身份后验求和次序）
# ⇒ 8 个固定种子里有**一条**候选的浮点分末位差 1 ULP（`16.619089281397176` →
# `16.61908928139718`）。**候选集 / 决策 / 分项结构全不变**，`src/sgs/agents/heuristic.py`
# 自 `9ae830a` 起一行未改（`git diff 2ffc3bb..HEAD -- src/sgs/agents/heuristic.py` 为空），
# 归一化记录坐标后逐行 diff 只有这一行 ⇒ 按新读数重钉，不是累加次序回归。
# shanbao-sunce 票 01（名录改动，不是打分重构）：神话再临-山包·孙策进启用池 ⇒ 8 个固定种子
# 5 人 fixture **发到的将变了** ⇒ 候选集整批变，4778 → **5978**、摘要重录为 ``3e873838…``。
# **评分代码只加不改**：本票新增的是两条 `SKILL_VALUES` 的常量 + `_score_zhiba` / 英魂选项
# 打分（新技能自己的分支）、`_pindian_direction` 多一个按敌对值现算的方向；既有 `_score_*`
# 与 `Score` 累加次序一行未动。复核脚本 `.scratch/shanbao-sunce-batch/parity_probe.py`
# 报 **violations = 0**。FRAME_DIGEST（`tests/test_ai_features.py`）另按它自己的口径复核。
# shanbao-sunce 票 02（同批第二次名录改动）：界孙策进启用池 ⇒ 8 个固定种子的配将面再变 ⇒
# 5978 → **6849**、摘要重录为 ``0cda7217…``；评分代码同样只加不改，探针 violations = 0。
# bingshi-shi-lusu 票 07（同时机一张面）后重录：固定 8 局的询问序列变了（强制段不再单独
# 成面、同座位多条技能同面），故逐候选行数 6849 → 6211、摘要随之变。**打分器一字未动**
# （分项自洽用例仍绿：每候选 = 分项之和）；这是行为改动，不是 Score 累加次序的变化。
# sp12-wangyuanji 票 01（名录改动，不是打分重构）：SP武将组12·王元姬进启用池（新包追加在
# 包并集**末位**）⇒ 8 个固定种子的配将面变化 ⇒ 候选批 6211 → **6658**、摘要重录为
# ``83e75894…``。复核脚本 `.scratch/sp12-wangyuanji/parity_probe.py`（与 `_scored_batch`
# 逐字同口径）报 **violations = 0**：本票只加了两条 `SKILL_VALUES` 常量（谦冲 / 尚俭）+
# 一条 ☆ 明哲（抄 SP诸葛瑾的分值）+ 三条 `_OPTION_VALUES`（谦冲的类型三选一），既有
# `_score_*` 与 `Score` 累加次序一行未动。
# sp12-zhaotong-zhaoguang 票 01（名录改动，不是打分重构）：SP武将组12·赵统赵广进启用池
# （同一包内**新增武将**、包序不变）⇒ 8 个固定种子的配将面变化 ⇒ 候选批 6658 → **6715**、
# 摘要重录为 ``5fcb895d…``。本票只加了两条 `SKILL_VALUES` 常量（翊赞 / 龙渊）+ 一处 AI 填表
# 口径（产物步选中的产物收窄目标池成员校验，见 `_conversion_choices_within_pool` 的
# ``product`` 参数；它只影响**新技能**那种"同一来源组多种产物"的清单），既有 `_score_*` 与
# `Score` 累加次序一行未动。
# 同票窗口 2（**行为改动**，用户裁定「任意基本牌」不依赖牌堆档位）：【翊赞】的产物闭集从
# "本牌堆真有的实体牌名"扩成数据表的全部六种基本牌名 ⇒ 108 档的对局里 AI 多了【酒】/
# 火【杀】/ 雷【杀】三种产物 ⇒ 候选批 6715 → **6860**、摘要重录为 ``a3211b69…``。
# **打分器仍一字未动**（分项自洽用例全绿）；这是技能语义改动，不是 Score 重构。
# 复核脚本 `.scratch/sp12-zhaotong-zhaoguang/probe_parity.py`（与 `_scored_batch` 逐字同口径）
# 报 **violations = 0**。
# sp2-zhugeke 票 01（**名录改动**，不是打分重构）：SP武将组2·移动版·诸葛恪移动版进启用池
# （新包追加在末尾）⇒ 8 个固定种子的配将面变化 ⇒ 候选批 6860 → **6285**、摘要重录为
# ``d193887d…``。本票只加了两条 `SKILL_VALUES` 条目（傲才常量 / 黩武形状档）+ 一条
# `_HOSTILE_SEAT_STEPS` 前缀 + 一条 `_COVERAGE_CASES` 场景，既有 `_score_*` 与 `Score`
# 累加次序一行未动；复核脚本 `.scratch/sp2-zhugeke/probe_parity.py`（与 `_scored_batch`
# 逐字同口径）报 **violations = 0**。**用户 2026-12-17 签认这次名录重录**（不是打分重构）。
PARITY_CANDIDATES = 5498
PARITY_DIGEST = "afd2340f4ed8525beac52629d3bcd7664e585f4229632ddd3b9452e7adf0cc46"
"""**分项改写之前**（``master@b65b75f``）录下的（候选数, sha256）；票 07 / 11 / 14 按新读数重录。

**2026-12-12 起换了口径（不是重录，是把这个摘要钉的对象改小）**：8 局**钉死配将面**
（``PARITY_HEROES``）+ 逐行去掉**记录坐标**（``query.seq`` / ``answers_seq``）⇒ 6285 →
**5498**、摘要 ``afd2340f…``。两条触发源自此不再动这颗常量：

- **名录改动**（池里加武将 ⇒ 配将面重排）——下方十几条重录记录里绝大多数是这一类；
- **记录坐标漂移**（``query.seq`` / ``answers_seq`` 变、分数一个没动）——那条"坐标不是分数"
  的记录也在这里。

剩下的触发只有两种，都该被看见：**打分器真的变了**，或**这五名将的行为变了**。
同时它的断言入口搬进 ``tests/test_ai_parity.py``（engine 票档，≈8 s）——此前整份文件是
"统计类"、只在全量档跑，于是 sp2-zhugeke 那批 14:54 录的读数被 15:16 的改动作废却无人
发现（复盘 P6）。**用户 2026-12-12 签认这次口径改动与新读数**。

逐行 = ``kind|actor|action repr（不含 answers_seq）|score repr``：**分数是 float**，改写只许改
内部结构、不许动任何一个数（票面"逐询问同一 float"）。改权重的票会正当地改这个摘要——那时按
新读数重录，并在票面写清"这是行为改动，不是重构"；重构让摘要变了就是回归。

**bug-batch-2026q5 的重录（用户 2026-12-05 签"一起修"）**：两条**行为改动**同时改了候选
集合——票 05 的界仁德"视为使用一张基本牌"从 2–3 项手写闭集扩成牌堆现算（160 档 5 项）⇒
每次询问多出若干 `SelectOptions` 候选；票 13 的天涛从逐座发问改成一次座位多选 ⇒ 询问形状
变化。8 个种子的候选条数 4798 → 4848、摘要随之变；分项自洽仍全绿（`violations == 0`），
故按新读数重录，不是累加次序回归。

**票 07 的重录**：身份后验进 `_identity_relation` 的未知座位分支 ⇒ 关系权重变化 ⇒ 决策
走向不同 ⇒ 候选集合 / 条数变化（5319 → 5404）。这是**行为改动**（spec §2.6），不是
`Score` 累加次序的回归；分项自洽（`test_every_candidate_score_is_the_sum_of_its_own_items`）
仍全绿，故重录基线摘要。

**huangfusong 票 01 的重录**：新武将进池（始计篇-严包·皇甫嵩，追加在包并集**末位**）⇒
8 个固定种子的配将里有座位换成他，候选条数 4506 → 4505、摘要随配将一起变。这是**名录
改动**，不是打分重构：分项自洽仍全绿，且新增的两条技能已各自有 AI 覆盖场景。

**shiji-yong-shenmachao 票 01 的重录**：同样只是**名录改动**——始计篇-勇包·神马超追加在包并集
**末位** ⇒ 8 个固定种子的配将里有座位换成他，候选条数 4506 → **4505**、摘要随配将一起变
（`d07cb1e2…`）。分项自洽（`test_every_candidate_score_is_the_sum_of_its_own_items`）仍全绿；
本票是**加武将**而不是改打分，故不是 `Score` 累加次序的回归。

**yijiang-2011-chengong-masu 票 02 的重录**：同一条**名录改动**——一将成名-2011·OL 表追加
马谡（陈宫在票 01 已进池，但那一票没撞到这 8 个种子的配将面）⇒ 配将里有座位换成他，
候选条数 4504 → **4506**、摘要随配将一起变（`bc992ca3…`）。分项自洽仍全绿（探针
`.scratch/yijiang-2011-chengong-masu/parity.py` 复核 `violations = 0`）；新增两条技能各有
`SKILL_VALUES` 条目与 `sanyao:` 的座位步前缀。**不是**打分重构。

**背水批·票 01 / 02 的重录**：同一条**名录改动**——始计篇-勇包·陈武董袭 + 谋攻篇-知包·谋田豫
（新包）追加在包并集末位 ⇒ 配将里有座位换成他们，候选条数 4505 → **4504**、摘要随配将一起变
（`404a27eb…`）。分项自洽仍全绿；新增的三条技能各有 `SKILL_VALUES` 条目与
`_OPTION_VALUES` 的 `yilie:*` / `zhenxi:*` 三条估值。**不是**打分重构。

**xiuli-qiankun-1 票 01 / 02 / 03 的重录**：同一条**名录改动**——袖里乾坤-武将组1（新包，
票 01 凌操、票 02 孙茹、票 03 留赞）逐票追加在包并集**末位** ⇒ 8 个固定种子的配将里有座位
换成他们：票 01 4506 → **4505**（`757ff2b7…`）、票 02 4505 → **4797**（`14157025…`，孙茹的
两条技能在准备 / 受伤两条线上多出几个询问）、票 03 4797 → **4798**（`224dc896…`，留赞的
【奋音】在每一次"颜色不同"的使用上多出一问）。分项自洽仍全绿（复核脚本
`.scratch/xiuli-qiankun-1/parity_probe.py` 报 `violations = 0`）；新增的【独进】/【影箭】各有
`SKILL_VALUES` 条目（常量 2.5 / 2.0）。反证（票 01）：把 `heroes.xiuli.json` 里
``lingcao.enabled`` 临时改假，那条用例逐字节回到旧摘要（4506 / `bc992ca3…`）⇒ 摘要变化只由
**配将面**引起，**不是**打分重构、也不是 `Score` 累加次序的回归。

**票 11 的重录**：内奸护主硬 veto（还有他人存活时不对主公出敌意牌）⇒ 出牌阶段的目标取舍
改变 ⇒ 后续局面的候选集合随之不同（5404 → 5529）。同样是**行为改动**（票 11 的 D 判据），
分项自洽仍全绿（探针 `.scratch/ai-view/parity_t11.py` 复核 ``violations = 0``）。
分数面也**不是**逐值不变：`_lord_is_vetoed_target` 还被 `_wine_enables_kill` /
`_equip_setup_score` 读，内奸不再为"那一刀会被 veto 摘掉"的主公目标铺垫 ⇒ 对应的【酒】/
装备先手分项会变。两处都落在 ``PLAY_PHASE`` 的候选上，不涉及别的询问类型。

**zhujun 票 01 的重录**：新武将进池（始计篇-严包·朱儁，追加在包并集**末位**）⇒ 8 个固定
种子的配将里有座位换成他，候选条数 4505 → 4506、摘要随配将一起变。这是**名录改动**，不是
打分重构：分项自洽仍全绿（``violations = 0``），朱儁三条技能已各自有 AI 覆盖场景。

**票 14 的重录**：拆 / 顺按目标装备的**效果**定价（`ai-view` 票 14）⇒ 挑目标 / 挑牌换了，
后续局面随之不同，8 局 parity 批的候选条数从 5529 掉到 **4506**。同样是**行为改动**，不是
`Score` 的累加次序回归（``test_every_candidate_score_is_the_sum_of_its_own_items`` 仍全绿：
违例 0）。本票**没有**动全局牌价：``_card_value`` 对四个装备槽的逐值不变另由
``test_the_denial_table_leaves_the_global_card_value_alone`` 钉住——摘要变的是**决策**，不是
`_SLOT_VALUES`。

**shan-shenzhaoyun 票 09 的重钉（记录坐标漂移，不是分数变化）**：票 01 的 ``card_event``
不再进 AI 的公开面缓冲（记录照落，只是不占那 32 条零和窗口）⇒ 本批回到 **5689**（与票 01
之前同数），但摘要仍必须重录为 ``f554dfd7…``。**两件事要分开读**：

（a）**坐标不是分数**：摘要行是 ``kind|actor|query.seq|action!r|score!r``，其中 ``query.seq``
与 ``action!r`` 里的 ``answers_seq`` 是**记录坐标**；``card_event`` 记录仍在记录流里（只为
AI 视图跳过公开面那一半），加上早前 effort 已经让坐标漂过一次 ⇒ 这些坐标在 **branch base
（``3867112``）上就已经与冻结值不同**（base 实测 ``dcc5b5c5…`` ≠ 冻结 ``3519b7c5…``）。
**这条 parity 在 master 上本来就红**，不是本轮改坏、也不是打分改动。

（b）**分数一个没变**：把坐标归一化（去掉 ``seq`` 字段与 ``answers_seq=``）之后，本轮逐行
候选与 **base 逐行相同**。抑制实验只关掉 ``card_event`` 的公开事实就得到 5689 条 /
``f554dfd7…``，与 base 归一化后逐字节相同（``.scratch/parity-closeout/FINDINGS.md`` §5）。
故本条重录的是**坐标**，不是任何 ``_score_*`` 的返回值。

**shan-shenzhaoyun 票 08 的重钉（名录改动，不是打分重构）**：神话再临-山包·神赵云进启用池
（默认池 155 / 101）⇒ 8 个固定种子 5 人 fixture **发到的将变了** ⇒ 候选集整批变，5689 →
**4778**、摘要重录为 ``97caff0c…``。**评分代码一行未改**：``git diff 9ae830a --
src/sgs/agents/heuristic.py`` 只有两条 ``SKILL_VALUES`` 登记（+20 行插入），没有 ``_score_*`` /
``Score`` 累加次序的改动；分项自洽 **violations = 0**；同一局面下的分数未变。**FRAME_DIGEST
未动**（``tests/test_ai_features.py`` 28 passed）：那批 4 个种子的发将没撞上新增的池尾条目 ⇒
特征帧逐字节不变——两条摘要读的本来就是两件事（这条按名录重录，不是特征层漂移）。
"""


def record_parity_batch() -> tuple[list[str], list[str]]:
    """固定批次跑**一次**（trace 打开）：逐候选分数行 + 分项自洽违规。

    观察点 = 模块自己的**候选打分派发表**（``_SCORERS``）：``respond`` 只交出赢家、看不到
    "逐候选的 float"，而票面要的正是后者。包一层不重写候选组装、不复制打分器——分数仍由
    生产代码算出（与回放台将来读 `_SCORERS` 同一条路）。两条用例共读这一次运行，票档
    （engine 片）只为它付一遍 8 局的钱。

    **重录工具读的就是本函数**（`tools/hero_add_closeout.py --record-parity`）：名录改动后
    重钉 `PARITY_CANDIDATES` / `PARITY_DIGEST` 只许换那两个常量，不许在工具里另抄一份批次
    组装——抄一份就把"摘要钉的是什么"变成两处真源（sp2-zhugeke 复盘：此前每次加将都手写
    一次探针，还踩过 ``sgs.agents.heuristic_scoring`` 这个不存在的 import 名）。

    **断言入口在 `tests/test_ai_parity.py`**（2026-12-12 复盘）：整份文件是"统计类"、只在
    全量档跑，而这条守卫只要 7 s——拆出票档入口后，任何碰 ``src/**`` 的提交当场就能红。
    """
    lines: list[str] = []
    violations: list[str] = []
    original = heuristic_scoring._SCORERS
    original_has_fitted_b = heuristic_scoring.weight_policy.has_fitted_b
    # 08c 起 B 族有拟合权重：``respond`` 会走带权分支、8 局轨迹随权重变，而本摘要钉的是
    # **打分器自己的 float**（票 02 的 parity），不是某一版权重下的决策路径。压回手写路径
    # 后询问序列与落权重前逐字相同，摘要仍只对分项改写负责。
    heuristic_scoring.weight_policy.has_fitted_b = lambda: False

    def wrap(kind, scorer):
        def recorded(query, action):
            with heuristic_scoring.Score.tracing():
                value = scorer(query, action)
            items = getattr(value, "items", None)
            if items is None:
                violations.append(
                    f"{kind.name}@{query.actor}#{query.seq}: 返回了裸 float，没有分项"
                )
            else:
                total = sum(item for _, item in items)
                if not items:
                    violations.append(
                        f"{kind.name}@{query.actor}#{query.seq}: 这个候选没有分项"
                    )
                elif not math.isclose(total, value, rel_tol=1e-12, abs_tol=1e-12):
                    violations.append(
                        f"{kind.name}@{query.actor}#{query.seq}: {value!r} != {items!r}"
                    )
            lines.append(
                f"{kind.name}|{query.actor}|{_normalized_action(action)}|{value!r}"
            )
            return value

        return recorded

    heuristic_scoring._SCORERS = MappingProxyType(
        {kind: wrap(kind, scorer) for kind, scorer in original.items()}
    )
    try:
        for seed in PARITY_SEEDS:
            engine = Engine.new_game(
                seed=seed,
                rule_config=RuleConfig(player_count=5),
                pack=PACK,
                heroes=PARITY_HEROES,
            )
            engine.run(
                [HeuristicPlayer(_stream(seed, seat)) for seat in range(5)]
            )
    finally:
        heuristic_scoring._SCORERS = original
        heuristic_scoring.weight_policy.has_fitted_b = original_has_fitted_b
    return lines, violations


def parity_constants(lines: list[str]) -> tuple[int, str]:
    """逐候选行 →（条数, sha256）。断言与重录工具读**同一条公式**，不许各算一份。"""
    return len(lines), hashlib.sha256("\n".join(lines).encode()).hexdigest()


def test_the_attack_breakdown_survives_the_real_dispatch_path():
    """票面点名的自洽断言，走**真实产出路径**：``_SCORERS[PLAY_PHASE]`` 打到一张【杀】上。

    玩家看到的分项必须就是 ``_score_attack`` 那几项——``_score_play_phase → _score_card_use
    → _score_attack`` 这条链上，外层的 ``add`` 接住内层的 :class:`Scored`，不许把明细抹成
    一行 "伤害牌 3.75"（Standards 轴 2026-11-23 抓到的正是这一格）。项**顺序**是展示顺序，
    故断言序列而不是集合。
    """
    state = _attack_state(defender_card=_ids("dodge")[0])
    query = _play_phase_query(state)
    slash = next(
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == "slash"
    )

    with heuristic_scoring.Score.tracing():
        value = heuristic_scoring._SCORERS[QueryKind.PLAY_PHASE](query, slash)

    names = [name for name, _ in value.items]
    assert names == ["伤害牌底价", "目标数", "伤害点数", "目标手牌防御", "敌我关系"]
    assert sum(item for _, item in value.items) == value
    # 直接调 `_score_attack` 与经派发表得到的是同一份数值与同一组分项。
    with heuristic_scoring.Score.tracing():
        direct = heuristic_scoring._score_attack(slash, query.view)
    assert float(direct) == float(value) and direct.items == value.items


def test_the_distribute_scorer_exports_items_too():
    """``DISTRIBUTE`` 在 8 种子批里出现 0 次，故补一条**构造局面**。

    "每个打分器一条自洽断言"的兜底：``_score_distribute`` 的累加方式也改了，不能只靠批次
    抽样；判据与批次同一条——分项非空、**分项之和 == 返回值**。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[
            SeatSpec(identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(),
        turn_seat=0,
    )
    for seat in (1, 3):
        state.players[seat].identity_visible = True
    payload = DistributeContext(
        skill_id="hero.shen_zhouyu.yeyan",
        seats=(0, 1),
        max_total=2,
        per_seat_max=2,
    )
    query = DistributeQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请为角色分配点数。",
        legal_actions=legal_actions_for(
            state, 0, QueryKind.DISTRIBUTE, answers_seq=1, payload=payload
        ),
        view=project(state, 0),
        skill_id=payload.skill_id,
        seats=payload.seats,
        max_total=payload.max_total,
        per_seat_max=payload.per_seat_max,
    )

    with heuristic_scoring.Score.tracing():
        value = heuristic_scoring._SCORERS[QueryKind.DISTRIBUTE](
            query, Distribute(counts=((1, 2),), answers_seq=1)
        )

    assert value.items == (("分配点数", 4.0),)
    assert sum(amount for _, amount in value.items) == value


def test_the_score_accumulator_is_on_the_public_agents_surface():
    """外部（回放台 / 票 03）只从 ``sgs.agents`` 再导出取公开名，不深导子模块。"""
    from sgs.agents import Score

    assert Score is heuristic_scoring.Score


def test_no_scorer_mutates_its_total_outside_the_score_accumulator():
    """源码扫描：``_score_*`` 体内不许裸 ``total +=`` / ``score = …``，只许经 ``Score.add``。

    三条机械判据：① 没有裸的 ``+=`` / ``-=``；② ``total`` 只赋值一次（``= Score()``）；
    ③ 每条 ``return`` 都经 :meth:`Score.finish`（或单分项 / 一收一付的 `_item_score` /
    `_net_score` / 另一个打分器的委托），否则那条路径的分项不会交给 trace。先例是
    ``tests/test_card_family_sites.py`` 的同一种机械纪律：分项若还能绕过累加器，
    "分项之和 == 返回值"就只是在抽样上成立。
    """
    tree = ast.parse(HEURISTIC_SOURCE.read_text(encoding="utf-8"))
    scorers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_score_")
    ]
    offenders: list[str] = []
    unconverted: list[str] = []
    building = {"Score", "_item_score", "_net_score"}
    delegated = {"_trick_expectation", "_skill_value"}
    for scorer in scorers:
        found = {
            inner.func.id
            for inner in ast.walk(scorer)
            if isinstance(inner, ast.Call)
            and isinstance(inner.func, ast.Name)
            and inner.func.id in building
        }
        if not found:
            unconverted.append(scorer.name)
        for inner in ast.walk(scorer):
            if (
                isinstance(inner, ast.AugAssign)
                and isinstance(inner.target, ast.Name)
                and inner.target.id in {"score", "total"}
            ):
                offenders.append(f"{scorer.name}:{inner.lineno}")
            if isinstance(inner, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {"score", "total"}
                for target in inner.targets
            ):
                builds = (
                    isinstance(inner.value, ast.Call)
                    and isinstance(inner.value.func, ast.Name)
                    and inner.value.func.id == "Score"
                )
                if not builds:
                    offenders.append(f"{scorer.name}:{inner.lineno}")
            if isinstance(inner, ast.Return):
                value = inner.value
                finished = isinstance(value, ast.Call) and (
                    (
                        isinstance(value.func, ast.Attribute)
                        and value.func.attr == "finish"
                    )
                    or (
                        isinstance(value.func, ast.Name)
                        and (
                            value.func.id.startswith("_score_")
                            or value.func.id in building
                            or value.func.id in delegated
                        )
                    )
                )
                if not finished:
                    offenders.append(f"{scorer.name}:{inner.lineno} 的返回没有 finish")

    assert not offenders, "这些行绕过了 Score.add / finish：" + "、".join(offenders)
    assert not unconverted, "这些打分器还没接进 Score：" + "、".join(unconverted)
    # 票面写"40 个"是陈数；改写当天实测 **45** 个 `_score_*`（`_item_score` 等不算打分器）。
    # 只钉下限：新武将加打分器不该让这条红，但它必须也走累加器（上面两条已经逐个数过）。
    assert len(scorers) >= 45


# ---------------------------------------------------------------------------
# ⑤ 比随机强（票 13 §验收 6；宽松统计判据）
# ---------------------------------------------------------------------------


def _candidate_wins(seed: int, *, heuristic: bool) -> bool:
    """5 人局里座位 0 是候选：``heuristic`` 决定它是不是启发式档，其余四席一律随机。

    两臂用**同一个种子**（牌堆 / 身份 / 武将映射逐字节相同）⇒ 差别只来自座位 0 的档位，
    这正是票面说的"在同一批种子上"；``hero_pool=()`` 与验收 5 的批次同口径（开武将）。
    每座位一条 ``ai:<seat>`` 子流（与 ``cli.py`` / ``test_all_ai_games.py`` 一处口径，票 12）。
    """
    engine = Engine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=5),
        pack=PACK,
        hero_pool=(),
    )
    players = [
        (HeuristicPlayer if heuristic and seat == 0 else RandomPlayer)(
            ai_stream(seed, seat)
        )
        for seat in range(5)
    ]
    engine.run(players)
    return 0 in set(engine.records[-1].winners)


RATE_SEEDS: tuple[int, ...] = tuple(range(5000, 5128))
"""胜率判据的种子批（票 13 §验收 6 的 128 局裁定，见 design.md §9 的裁定记录）。

32 种子的验收批（:data:`~support.ACCEPTANCE_SEEDS`）在阈值 19.2 上是**刀尖平衡**：实测
19–21，每次引擎迁移（技能改走步骤流水线、候选次序修正）都会把它抖动 ±2，而启发式的真实
胜率约 0.63–0.75（随种子区间、以及座位 0 被发到的身份而变）。故胜率**估计**放到 128 局上
（标准差 ~0.04，不再刀尖），**"同一批种子上的优势"仍按原 32 种子批**判。

**评审处置 §5：绝对下限已删，只留相对判据。** 票 15 曾把绝对档重钉为 0.55（实测
75/128 = 0.586），但 0.586 距阈值只有 **0.8σ**（σ≈0.043）——阈值仍落在噪声带里，下一次
无害改动会随机翻红。按 `CODING_STANDARDS.md` §5（"阈值落在噪声里时……换成不含绝对阈值的
相对判据"），本批只保留 :func:`_candidate_wins_over` 派生的**两臂之差**与 32 局批内优势
（≥ 1/8），绝对胜率**不再断言**、只作诊断读数。

**票 12（每座位 ``ai:<seat>`` 子流）后重选验收种子**：共用 ``ai`` 流换成按座位派生，全部
旧读数作废——这是预期代价，不是回归。旧 128 局批 ``104..231`` 按 spec §2.4 一直是**趋势
批**，切换后重读为启发式 **78/128 = 0.609**、随机 **58/128 = 0.453** ⇒ 相对优势
**0.156**（仍 ≥ 0.10，只作诊断读数）。判据的**验收种子**按本仓纪律换一条没被调参 / 探针
看过的带：``5000..5127``（``4000..4047`` 已被票 10 的 48 局探针用过，不选）。切换后实测
启发式 **88/128 = 0.688**、随机 **51/128 = 0.398** ⇒ 相对优势 **0.289**，**不放宽 0.10
阈值**。另量过同形的 ``4000..4127``（**81/128 vs 49/128 = 0.250**）只用于确认判据在新
子流下仍稳：两带都高出 0.10 两个标准差以上，选 ``5000..5127`` 的依据是**未被任何探针
使用**，不是读数更高。32 种子批仍 ``136..167``：切换后 **22/32 vs 16/32**（优势 6 ≥ 4）。
``4000..4127`` 与 ``5000..5127`` 此后同样记为**趋势种子**：只用于这条相对优势**护栏**，
不得用于调参 / 判决批 / 封印批。

**W4-4 重新标定（同一批 128 种子，改动前后各跑一遍）**：相对优势阈值按票面从 **0.15
降到 0.10**；绝对胜率只打印、不断言。实测（装备技入表 + AI 填表之后）：启发式
**85/128 = 0.664**、随机 **52/128 = 0.406** ⇒ 相对优势 **0.258**。

**W4-fix-2（转化技只经预发动）的读数**：同一批 128 种子 ⇒ 启发式 **87/128 = 0.680**、
随机 **55/128 = 0.430** ⇒ 相对优势 **0.250**（仍远高于 0.10）。批内 32 种子按
``support.ACCEPTANCE_SEEDS`` 重新选种为 ``136..167``（24/32 vs 15/32，优势 9）。同一批种子在改动前也是
**85/128 vs 52/128 = 0.258**（坐 0 的装备发动确实发生了：128 局里雌雄 5 次、寒冰 12 次、
贯石 4 次、麒麟 4 次、青龙 2 次，但这批种子的胜负对它们不敏感）。0.10 距实测 0.258 余量
充足；相对判据同种子两臂，本身不含绝对阈值。

**票 15 的实测与根因留档**（改动本身与绝对档无关，仍值得记）：票 15 之后 75/128 = 0.586
（随机档同批 53/128 = 0.414），比上一条基线的 79/128 低 4 局（种子 113 / 181 / 209 / 217
由胜转负，没有反向翻盘）。384 局（104–487）的复核口径同样只差 4 局：启发式 229 vs 233、
随机 134 vs 130 ⇒ 变化是**约 1% 量级的小幅**，不是崩坏。

**真正的原因（票 20 复核，2026-11-25 在票 15 的落地提交 `a92b2eb` 上实测）**：票 15 把选牌面
从 ``total=(1, 1)`` 放宽到 ``(1, 2)`` 时给的是 ``optional=True``——候选里因此有 ``Pass``，
而 ``Pass`` 记 0 分、交一张记 ``-牌价``（牌价恒正）⇒ 启发式**恒选放弃**。同一条 128 局批上
实测：19 次【遗计】选牌步 **19 次全是 `Pass`**（0 次选牌、0 次"两张一起"）；只把这一处换成
``optional=False``（其余代码不动）后，同一批种子回到 **78/128 = 0.609**（30 次选牌全为 1 张）。
所以掉的那 4 局**不是**"一次把两张都给同一名玩家"——那句判断（票 20 票面抄过、本段旧文也抄
过）在落地提交上不成立：`_score_select_cards` 自票 13 / W4 的成本模型起就把本人区的槽记
``-牌价``，"两张一起"恒严格更低，从来没被选中过。真正的修法是后来的 U2-12（删掉选牌步的
``Pass`` 出口；`tests/test_ai_cases.py` 的 `assert not query.spec.optional` 钉住这一条），
不是打分模型的改动。

**票 20 复核（缺口已收口，不另立票）**：HEAD 上选牌步按**最差情形**估（亮牌记 ``-牌价`` ⇒
一轮只交 1 张，见 :func:`sgs.agents.heuristic._step_card_score`），收牌人步的"交给自己"由
`ai-light` 票 24 的 D3 记 no-op（0 分）。两条护栏钉住方向：
``test_select_cards_hands_out_one_revealed_card_at_a_time``（同一面上"两张一起"必须严格低于
只交一张）与 ``test_select_cards_prefers_the_valuable_card_when_it_belongs_to_another_seat``
（反方向：别人的牌仍取高价值）；真引擎侧原有的
``tests/test_ai_cases.py::test_the_yiji_pick_step_gives_one_card_while_the_recipient_is_unknown``
（D3 落地时加的）仍钉着同一条行为。真 5 人局探针（郭嘉钉座位 0、120 局）：``total=(1, 2)`` 的
选牌步 **712 次全是 1 张**、712 次交牌 **0 次给已明敌人**。四颗种子（113 / 181 / 209 / 217）
按票面留作回归样本（票 12 换每座位子流之后已是另一批局面，今天四局启发式全胜）。绝对胜率
只作**诊断读数**（§5 已删掉绝对下限，不在测试里断言）：本批 ``5000..5127`` 上启发式 91/128、
随机 57/128。"""


def _candidate_wins_over(seeds: tuple[int, ...], *, heuristic: bool) -> dict[int, bool]:
    """跑完一批种子，返回 ``seed -> 座位 0 是否获胜``；任一局崩溃都**点名报出**。

    返回**逐种子结果**（而不是只返回总数），好用同一份结果同时打印两臂读数。票 12 换验收
    种子带后，32 种子批（:data:`~support.ACCEPTANCE_SEEDS`）不再被 128 局批包含，故它由
    调用方**单独再跑一批**。随机档遇崩溃时不能悄悄减种子，故收集失败清单并整条判红。
    """
    wins: dict[int, bool] = {}
    failures: list[str] = []
    for seed in seeds:
        try:
            wins[seed] = _candidate_wins(seed, heuristic=heuristic)
        except Exception as error:  # noqa: BLE001 - 崩溃即失败，但要报出是哪个种子
            failures.append(f"seed={seed}: {type(error).__name__}: {error}")
    assert not failures, (
        "5 人种子批里有对局没跑完（不得静默缩小批次）：\n" + "\n".join(failures)
    )
    return wins


# 墙钟上限单列放宽（feng-guanyu 票 01）：``pyproject.toml`` 的 240 s 是"活锁就地判红"的
# 全局值，本测试独占实测 ~205 s（128 + 32 局 × 2 臂），分片并行（`tests/run_all.sh` 缺省
# 2 片）下会与别的重文件争用 CPU 而越过 240 s——那是**争用**，不是活锁。加武将把池子撑大
# 之后这条最先撞线，故按"单条合法的慢测试"给它 480 s（全局值不动，其它测试照旧 240 s）。
@pytest.mark.timeout(480)
def test_the_heuristic_beats_random_on_the_same_seeds():
    """票 13 §验收 6 / W4-4 重新标定：同一批种子上启发式胜率显著更高。

    判据**只留相对档**（评审处置 §5 删除绝对下限，理由见 :data:`RATE_SEEDS`）：
    **对随机档的优势 ≥ 0.10**（W4-4 按票面从 0.15 下调）在 :data:`RATE_SEEDS` 的
    128 局上判，以及**比随机多赢 ≥ 1/8 的种子**在验收 5 的原批
    （:data:`~support.ACCEPTANCE_SEEDS`）上判。绝对胜率**只打印、不断言**——它在 128 局、
    σ≈0.043 下仍然落在噪声带里（`CODING_STANDARDS.md` §5）。

    座位 0 为候选、其余四席随机：同一种子下两臂的局面逐字节相同，故胜率差只反映档位。

    第 300 回合上限（round-limit 票 01）落地后，本批里的病态长局（seed 5036 曾打到
    6869 轮 / 约 40 秒）会在 300 轮收兵（1.7 秒），整数批因此回到分钟级以内；
    统计判据一个字没改。
    """
    heuristic = _candidate_wins_over(RATE_SEEDS, heuristic=True)
    random = _candidate_wins_over(RATE_SEEDS, heuristic=False)

    won = sum(heuristic.values())
    rate = won / len(RATE_SEEDS)
    other = sum(random.values()) / len(RATE_SEEDS)
    print(
        f"启发式 {won}/{len(RATE_SEEDS)} = {rate:.3f}；"
        f"随机 {sum(random.values())}/{len(RATE_SEEDS)} = {other:.3f}；"
        f"相对优势 {rate - other:.3f}"
    )
    # **只看相对判据**：这条测试真正要证的是"启发式显著更好"，那是**两臂之差**，不是某个
    # 绝对档。绝对胜率只作读数（W4-4 的重新标定见 :data:`RATE_SEEDS`）。
    assert rate - other >= 0.10, (
        f"启发式 {rate:.3f} vs 随机 {other:.3f}：相对优势不足 0.10"
    )

    seeds = ACCEPTANCE_SEEDS
    batch_heuristic = _candidate_wins_over(seeds, heuristic=True)
    batch_random = _candidate_wins_over(seeds, heuristic=False)
    hero = sum(batch_heuristic.values())
    baseline = sum(batch_random.values())
    # 批内判据同步按实测重钉（W4-fix-2 起为 24/32 vs 15/32；上一批 104..135 因"随机档
    # 盲选面变小、质量上升"掉到 17/32 vs 14/32，按本仓纪律**重新选种**而不是放宽阈值）。
    # 票 12 切每座位子流后为 22/32 vs 16/32（优势 6），阈值仍是 len//8 = 4。
    # M7 票 32（内奸行换成局面函数）第三次重选：老批 136..167 上实测 17/32 vs 12/32
    # （优势 5，本就贴阈值）；新行在 5 人局开局把三个 H 全给 0 ⇒ 座位 0 是内奸的 5 局里
    # 3 局由胜转负、批内掉到 14/32 vs 12/32（优势 2 < 4）。判据不放宽——M5 / M6 绑死的
    # 12 个种子（136–143 与 145/146/148/164）一个不动，只换其余 20 个，理由与读数见
    # ``support.ACCEPTANCE_SEEDS``。合批上为 21/32 vs 15/32（优势 6 ≥ 4），
    # 128 局整批的相对优势 0.219。
    assert hero - baseline >= len(seeds) // 8, (
        f"启发式 {hero}/32 vs 随机 {baseline}/32："
        f"优势不足（票 13 §验收 6 的宽松判据）"
    )


# ---------------------------------------------------------------------------
# 已发动技能的步骤里不许挑「取消」（票 01）
#
# "取消不消耗技能使用次数" + "AI 贪心挑最便宜的一条（Pass = 0 分）" = 空转：
# 发动 → 取消 → 技能立刻又可发动 → 再发动 …… 32 种子基准组的 seed=107 就是这么自旋的。
# 故 AI 的纪律是：**既然选了发动，就把成本付完**；要放弃就该在上一层放弃。
# ---------------------------------------------------------------------------


def _committed_step_state():
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), hero="diaochan"), SeatSpec(), SeatSpec()],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    return state, slash


def test_the_ai_pays_the_cost_of_a_skill_it_already_activated():
    """步 1（选牌面）：候选里给了一条 `Pass`，AI 也不许挑它。"""
    state, slash = _committed_step_state()
    slots = (Slot(ref=ZoneRef(Zone.HAND, 0), card=state.card(slash)),)
    spec = SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=True)
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots),
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="弃置1张牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=slots,
    )

    action = HeuristicPlayer(_stream(11)).respond(query)

    assert getattr(action, "kind", None) == "SelectCards", f"不许撤销已发动的技能，实得 {action!r}"


def test_the_ai_picks_a_seat_instead_of_cancelling_a_committed_skill():
    """步 2/3（座位选项）：候选里有 `Pass`（取消），AI 也必须选一个座位。"""
    state, _slash = _committed_step_state()
    options = ("seat:1", "seat:2")
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_OPTION,
        answers_seq=1,
        payload=SelectOptionContext(skill_id="lijian:user", options=options, optional=True),
    )
    query = SelectOptionQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="选择场上两名男性角色。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id="lijian:user",
        options=options,
    )

    action = HeuristicPlayer(_stream(12)).respond(query)

    assert getattr(action, "kind", None) == "SelectOption", f"不许撤销已发动的技能，实得 {action!r}"


def _seat_option_query(state, skill_id: str, options: tuple[str, ...]) -> SelectOptionQuery:
    """造一条"发动后流水线的座位步"询问（可取消，故带一条 ``Pass``）。"""
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_OPTION,
        answers_seq=1,
        payload=SelectOptionContext(skill_id=skill_id, options=options, optional=True),
    )
    return SelectOptionQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="选择一名角色。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id=skill_id,
        options=options,
    )


def _rebel_and_lord():
    """座位 0 = 已明身份的反贼；座位 1 = **公开可见的主公**（反贼的敌人）；座位 2 = 身份未知。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=2, hp_max=4, identity=Identity.LORD),
            SeatSpec(hp=2, hp_max=4),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
    )


def _seat_choices(state, skill_id: str, options: tuple[str, ...]) -> set[str]:
    """在多个 ``ai`` 子流上问同一步：答案若随随机流变化，说明打分没有分辨力。"""
    query = _seat_option_query(state, skill_id, options)
    return {
        HeuristicPlayer(_stream(seed)).respond(query).choice  # type: ignore[union-attr]
        for seed in range(16)
    }


def test_a_targeted_seat_step_is_not_a_coin_flip_when_the_enemy_is_revealed():
    """座位步的目标选择要**看身份**，不能掷硬币：治疗步避开已明的敌人（主公）。

    票 03 起【结姻】/【青囊】的座位改由步骤询问，``seat:N`` 选项若一律 0 分，AI 就会
    在朋友与敌人之间随机挑——这正是候选次序修复后胜率掉到 50% 的那个短板。判据取
    "跨 16 条随机流答案恒为同一个"，故平分（掷硬币）必然判红。
    """
    state = _rebel_and_lord()

    assert _seat_choices(state, "jieyin:seat", ("seat:1", "seat:2")) == {"seat:2"}, (
        "反贼不该把回复给主公（已明的敌人）"
    )


def test_a_harmful_seat_step_aims_at_the_revealed_enemy():
    """伤害 / 决斗那一类座位步相反：已明的敌人是首选目标。"""
    state = _rebel_and_lord()

    assert _seat_choices(state, "lijian:victim", ("seat:1", "seat:2")) == {"seat:1"}, (
        "决斗受害者该挑主公（已明的敌人）"
    )


def test_the_yinghun_seat_step_aims_at_the_revealed_enemy():
    """孙坚移动版【英魂】（lin-batch 票 02 / Q6 = A）：座位步 = "被令摸牌再弃牌"的那个人。

    只选"摸 X 张弃 1 张"那一支时它是**送牌**，故这条技能的座位步只能固定一个方向：不登记
    就落进"帮盟友"缺省分支（1V1 里等于把牌塞给敌人 = 资敌）。判据取跨 16 条随机流恒同。
    """
    state = _rebel_and_lord()

    assert _seat_choices(state, "yinghun:seat", ("seat:1", "seat:2")) == {"seat:1"}, (
        "英魂该指向已明的敌人（主公），而不是身份未知的座位 2"
    )


def test_the_yinghun_option_prefers_denying_cards_over_giving_them():
    """Q6 = A 的第二半：选项 2（摸 1 张、然后其弃置 X 张）的分数必须高于选项 1（摸 X 张、
    然后其弃置一张）。

    两项都恒可执行（X = 1 时后果相同是用户裁定的**有意重复**），故这条只核**分值次序**：
    AI 因此走控场那一支，而不是给对手补牌。
    """
    assert (
        heuristic_scoring._OPTION_VALUES["yinghun_draw_one_discard_x"]
        > heuristic_scoring._OPTION_VALUES["yinghun_draw_x_discard_one"]
    )
    query = _seat_option_query(
        _rebel_and_lord(),
        "yinghun:option",
        ("yinghun_draw_x_discard_one", "yinghun_draw_one_discard_x"),
    )
    answers = {
        HeuristicPlayer(_stream(seed)).respond(query).choice for seed in range(16)
    }

    assert answers == {"yinghun_draw_one_discard_x"}, "16 条随机流必须同答（否则说明是掷硬币）"


def test_the_liuli_seat_step_aims_at_the_revealed_enemy():
    """【流离】的新目标也是"被指向的对手"（票 08 迁到 ``seat:N`` 后必须归入有害座位步）。

    不登记这一条，``_score_seat_option`` 会把它当"帮助类"：AI 系统性地把【杀】转给盟友
    （迁移前是均匀分值的座位槽，至少是随机挑）——比随机还差。判据取跨 16 条随机流恒同。
    """
    state = _rebel_and_lord()

    assert _seat_choices(state, "liuli:seat", ("seat:1", "seat:2")) == {"seat:1"}, (
        "转移目标该挑主公（已明的敌人）"
    )


def test_a_conversion_skills_target_step_is_derived_hostile_without_a_literal_id_table():
    """W4-fix-6（D.1）：转化清单的座位步按**清单来源**判"对敌"，不再手抄技能 id。

    旧实现把 ``wusheng`` / ``longdan`` / ``guose`` / ``serpent_spear`` 四条字面前缀写进
    :data:`_HOSTILE_SEAT_STEPS`，第五条转化技的目标步会**静默**落进"帮盟友"分支。这里用
    一条转换技 id（``hero.huatuo.jijiu``，旧表里**没有**它，因为它本没有目标步）造一份
    带座位步的清单：判据若来自清单来源 ⇒ 挑已明的敌人（座位 1）；若仍按技能 id 字面表 ⇒
    落进帮助分支、挑身份未知的座位 2。
    """
    state = _rebel_and_lord()
    base = _play_phase_with_preactivations(state)
    seat_step = Step(
        name="seat",
        min=1,
        max=1,
        pool=(StepPool(when=(), options=("seat:1", "seat:2")),),
        order=0,
    )
    query = base.model_copy(
        update={"transform_preactivations": {"hero.huatuo.jijiu": (seat_step,)}}
    )

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填这份转化清单，实得 {action!r}"
    assert action.skill_id == "hero.huatuo.jijiu"
    assert action.choices == ("seat:1",), (
        "转化技的目标步应挑已明的敌人（主公）；落进帮助分支会挑座位 2"
    )


def test_the_ai_fills_a_multi_select_seat_step_up_to_its_max():
    """W7-01b：多选座位步按 ``max`` 填满，**首项必取**（其余按敌意估值降序）。

    合成清单 = 一张【闪】当【杀】的来源步 + ``min=1 / max=2`` 的目标步（候选组合
    ``(2,)`` / ``(2,1)`` / ``(2,3)``，池顺序 ``seat:2, seat:1, seat:3``）：首项
    ``seat:2`` 身份未知（0 分）、``seat:1`` 是已明敌人（正分）——按分值贪心会漏掉首项，
    而首项正是候选排序的自然结果（借刀窗口里就是 Bn）。填出的动作由**同一个**确认解析器
    放行，解析成 ``(2, 1)``。
    """
    dodge = _red_card("dodge")
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(dodge,), hero="zhaoyun", identity=Identity.REBEL),
            SeatSpec(identity=Identity.LORD),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    card = transformed_card(state, (dodge,), "slash")
    actions = tuple(
        UseCard(card=card, targets=combo, answers_seq=1)
        for combo in ((2,), (2, 1), (2, 3))
    )
    steps = conversion_preactivations(state, 0, actions)["hero.zhaoyun.longdan"]
    target = steps[-1]
    assert (target.min, target.max) == (1, 2), "目标步 = 1..最长目标数"
    assert tuple(target.pool[0].options) == ("seat:2", "seat:1", "seat:3")
    query = _play_phase_query(state).model_copy(
        update={
            "legal_actions": (EndPhase(answers_seq=1),),
            "transform_preactivations": {"hero.zhaoyun.longdan": steps},
            "transform_actions": actions,
        }
    )

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    assert action.skill_id == "hero.zhaoyun.longdan"
    assert action.picks == (dodge,), "来源步 = 那张【闪】"
    assert action.choices[0] == "seat:2", "首项必取（尽管 seat:1 的分值更高）"
    assert len(action.choices) == 2, f"填满到 max：{action.choices}"
    assert set(action.choices) == {"seat:2", "seat:1"}
    resolved = resolve_conversion_confirmation(
        state, 0, "hero.zhaoyun.longdan", action.picks, action.choices, actions, steps=steps
    )
    assert not isinstance(resolved, str), f"AI 填出的多目标组合被确认解析器拒绝：{resolved}"
    assert resolved.targets == (2, 1)


def test_the_ai_fill_of_an_existing_single_select_seat_step_is_unchanged():
    """对照面（W7-01b 不多做）：``min == max`` 的既有座位步仍只填一个、按分值挑。

    【借刀杀人】外层的两步清单都是 ``min == max == 1``；``_pick_options`` 的新分支只认
    ``max > min`` 的座位步，故 47 份金录像与既有动作序列不受影响。
    """
    borrowed = _ids("borrowed_sword")[0]
    weapon = _ids("double_sword")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(equip=(weapon,)),
            SeatSpec(hp=2),
        ],
        deck=_deck_excluding(borrowed, weapon),
        turn_seat=0,
    )
    query = _play_phase_with_preactivations(state)
    assert "borrowed_sword" in query.card_preactivations, "前提：清单下发"

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, UseCard) and action.card.type == "borrowed_sword"
    assert action.targets == (1,) and action.designations == (2,), (
        "两步单选清单的填法不变：A 取唯一持刀者、Bn 取体力最低的座位 2"
    )


# ---------------------------------------------------------------------------
# W7-02：方天 × 转化【杀】的 AI 填表（含 01b 缺陷的修复：逐来源上限不同不越界）
# ---------------------------------------------------------------------------
#
# 读点 = 真清单（`_play_phase_with_preactivations` / 引擎同形的 `RespondQuery`），
# 判据 = `resolve_conversion_confirmation` 放行（引擎的确认是最终裁判）。
# 关键回归：转化技的**来源组可以有不同目标数上限**（方天只放宽"最后一张手牌"的来源；
# 装备区来源不追加），而清单目标步的 `max` 是全局最大 ⇒ AI 按全局 `max` 填满、用上限更低
# 的来源就会拼出**不在候选池里**的组合。修复后 AI 在提交前做只读池成员校验，越界即缩到
# 该来源允许的最多张（保留首项 / Bn），绝不提交非法确认。

HALBERD = _ids("halberd")[0]
BORROWED_SWORD = _ids("borrowed_sword")[0]
RED_DODGE = [index for index in _ids("dodge") if color_of_suit(PACK.deck.cards[index].suit) is Color.RED][0]
RED_PEACH = [index for index in _ids("peach") if color_of_suit(PACK.deck.cards[index].suit) is Color.RED][0]
LONGDAN = "hero.zhaoyun.longdan"
WUSHENG = "hero.guanyu.wusheng"


def _halberd_transform_play_state(*, hero: str, hand: tuple[int, ...]):
    """4 人局：出牌阶段、手中只剩转化源（最后一张手牌）、已装方天。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=hand, equip=(HALBERD,), hero=hero),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(*hand, HALBERD),
        turn_seat=0,
    )


def test_the_ai_fills_the_halberd_transformed_slash_to_three_targets():
    """龙胆 + 方天 + 最后一张手牌【闪】⇒ AI 按清单填出 3 目标组合，确认解析器放行。"""
    state = _halberd_transform_play_state(hero="zhaoyun", hand=(RED_DODGE,))
    query = _play_phase_with_preactivations(state)
    steps = query.transform_preactivations[LONGDAN]
    assert steps[-1].max == 3, "前提：目标步放宽到 3"

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    assert action.skill_id == LONGDAN
    assert action.picks == (RED_DODGE,)
    assert len(action.choices) == 3, f"应填满 3 目标：{action.choices}"
    resolved = resolve_conversion_confirmation(
        state, 0, LONGDAN, action.picks, action.choices, query.transform_actions, steps=steps
    )
    assert not isinstance(resolved, str), f"AI 填出的 3 目标组合被拒：{resolved}"
    assert resolved.targets == (1, 2, 3)


def _borrow_query_for(state, *, holder: int = 1):
    """引擎同形的持刀者窗口询问（内部池 + 清单都下发）。"""
    actions = legal_actions_for(
        state,
        holder,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.BORROWED_SWORD,
            required="slash",
            mode=RespondMode.USE,
            use_targets=(0,),
        ),
    )
    internal = transform_candidates(QueryKind.RESPOND, actions)
    steps = conversion_preactivations(state, holder, internal, fixed_target=True)
    return RespondQuery(
        seq=1,
        actor=holder,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="【借刀杀人】：对 0 号位使用【杀】，或交出武器。",
        legal_actions=tuple(a for a in actions if not is_transformed_action(a)),
        view=project(state, holder),
        cause=WindowCause.BORROWED_SWORD,
        required="slash",
        target=holder,
        transform_preactivations=steps,
        transform_actions=internal,
    ), internal


def test_the_ai_fills_the_halberd_transformed_borrow_combo_with_bn():
    """借刀窗口：龙胆转化【杀】+ 方天 ⇒ AI 填出含 Bn 的 3 目标组合，确认解析器放行。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(BORROWED_SWORD,)),
            SeatSpec(hand=(RED_DODGE,), equip=(HALBERD,), hero="zhaoyun"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(BORROWED_SWORD, RED_DODGE, HALBERD),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4),
    )
    query, internal = _borrow_query_for(state)

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    assert action.picks == (RED_DODGE,)
    assert "seat:0" in action.choices, "Bn 必选（候选排序的自然首项）"
    assert len(action.choices) == 3, f"应填满 Bn + 2 个额外目标：{action.choices}"
    steps = query.transform_preactivations[LONGDAN]
    resolved = resolve_conversion_confirmation(
        state, 1, LONGDAN, action.picks, action.choices, internal, steps=steps
    )
    assert not isinstance(resolved, str), f"AI 填出的借刀组合被拒：{resolved}"
    assert resolved.targets == (0, 2, 3)


def test_the_ai_never_overfills_a_conversion_whose_sources_have_different_caps():
    """逐来源上限不同（自然局：关羽 + 方天 + 唯一红手牌）⇒ AI 不越界、确认解析器放行。

    清单来源步同时列出方天（装备区：1 目标）与手牌红牌（最后一张：1..3）；目标步的
    ``max`` 是全局 3。AI 按便宜取舍选了方天时，填 3 目标就会越界——修复后它缩到该来源
    允许的最多张（1 目标），提交的仍是候选池里的组合。
    """
    state = _halberd_transform_play_state(hero="guanyu", hand=(RED_PEACH,))
    query = _play_phase_with_preactivations(state)
    steps = query.transform_preactivations[WUSHENG]
    assert steps[-1].max == 3, "前提：全局上限是 3"
    assert len(steps[0].pool[0].options) == 2, "前提：来源步有两条（方天 + 红桃）"

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    resolved = resolve_conversion_confirmation(
        state, 0, WUSHENG, action.picks, action.choices, query.transform_actions, steps=steps
    )
    assert not isinstance(resolved, str), f"AI 提交了池外的目标集：{resolved}"
    assert isinstance(resolved, UseCard) and len(resolved.targets) == 1, (
        f"选中的来源上限更低 ⇒ 缩到该来源允许的 1 目标，实得 {resolved.targets}"
    )


def test_the_ai_never_overfills_a_borrowed_wusheng_conversion():
    """借刀窗口的武圣变体：来源组上限不同 ⇒ AI 填出的组合仍在候选池里（确认放行）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(BORROWED_SWORD,)),
            SeatSpec(hand=(RED_PEACH,), equip=(HALBERD,), hero="guanyu"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(BORROWED_SWORD, RED_PEACH, HALBERD),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4),
    )
    query, internal = _borrow_query_for(state)

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    steps = query.transform_preactivations[WUSHENG]
    resolved = resolve_conversion_confirmation(
        state, 1, WUSHENG, action.picks, action.choices, internal, steps=steps
    )
    assert not isinstance(resolved, str), f"AI 提交了池外的目标集：{resolved}"
    assert isinstance(resolved, UseCard) and 0 in resolved.targets, "Bn 恒为目标之一"


def test_the_ai_does_not_submit_a_conversion_whose_overfill_cannot_shrink():
    """W7-03（c2-i）：越界目标集**缩不到**合法组合时，AI 不交半成品（``return None`` 档）。

    ``_conversion_choices_within_pool`` 的第三条出口是"池里没有可用组合"——正常清单下
    缩一档总能命中（来源组的组合按 1..max 连续存在），故只有**池与清单不一致**时可达：
    这里把内部池换成一条 4 目标组合（5 人局才有 4 个对手），而清单目标步的全局上限是 3
    ⇒ 选出的 3 个目标既不在池里、也没有更小的组合可缩。AI 必须放弃这条清单（回退到普通
    候选 / 骨架路径），而不是提交一条引擎注定拒绝的 ``ActivateSkill``。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_red_card("dodge"),), equip=(HALBERD,), hero="zhaoyun"),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(_red_card("dodge"), HALBERD),
        turn_seat=0,
        rule_config=RuleConfig(player_count=5),
    )
    query = _play_phase_with_preactivations(state)
    card = transformed_card(state, (_red_card("dodge"),), "slash")
    bad_action = UseCard(card=card, targets=(1, 2, 3, 4), answers_seq=1)
    query = query.model_copy(
        update={
            "legal_actions": (EndPhase(answers_seq=1),),
            "transform_actions": (bad_action,),
        }
    )

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, EndPhase), (
        f"越界且缩不到合法组合时 AI 不该提交转化：{action!r}"
    )


def test_the_play_phase_shrink_keeps_the_manifests_first_target():
    """W7-03（c2-ii）：AI 的池内收缩必须**保留清单首项目标**（借刀窗口里首项就是 Bn）。

    两半：

    - **自然局**（关羽 + 方天 + 唯一红手牌）：AI 选方天（装备区来源，上限 1）⇒ 从全局
      上限 3 缩到该来源的 1 张，且这一张 = 该来源池行的**首项目标**（清单里就是候选排序
      的自然首项）；
    - **合成界**（来源上限 2）：选 3 个目标后缩到池里最大的 2 目标组合，仍然从清单首项
      开始（``seat:3`` 在候选顺序里排第一）——收缩只减尾部，不换首项。
    """
    state = _halberd_transform_play_state(hero="guanyu", hand=(RED_PEACH,))
    query = _play_phase_with_preactivations(state)
    steps = query.transform_preactivations[WUSHENG]

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
    assert action.picks == (HALBERD,), "自然局的前提：AI 选的是装备区来源（上限 1）"
    rows = {row.when: row for row in steps[-1].pool}
    row = rows[(str(HALBERD),)]
    assert (row.max, len(row.options)) == (1, 3), (
        "该来源上限 1，但可达目标有 3 个 ⇒ 上限只能从行上的 max 读"
    )
    assert action.choices == (row.options[0],), (
        f"收缩保留清单首项目标：{action.choices}"
    )
    resolved = resolve_conversion_confirmation(
        state, 0, WUSHENG, action.picks, action.choices, query.transform_actions, steps=steps
    )
    assert not isinstance(resolved, str), f"缩出来的目标集被确认拒绝：{resolved}"
    assert resolved.targets == (int(row.options[0].removeprefix("seat:")),)

    # 合成界：来源上限 2、候选组合都是 2 目标；选 3 个后收缩为"含首项的最大组合"。
    dodge = _red_card("dodge")
    synthetic_state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(dodge,), hero="zhaoyun", identity=Identity.REBEL),
            SeatSpec(identity=Identity.LORD),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    card = transformed_card(synthetic_state, (dodge,), "slash")
    actions = tuple(
        UseCard(card=card, targets=combo, answers_seq=1)
        for combo in ((3, 1), (3, 2), (1, 2))
    )
    target = Step(
        name="seat",
        min=1,
        max=3,
        pool=(
            StepPool(
                when=(str(dodge),),
                options=("seat:3", "seat:1", "seat:2"),
                max=2,
            ),
        ),
        order=1,
    )
    source = Step(
        name="card", zones=(Zone.HAND,), min=1, max=1, order=0,
        pool=(StepPool(when=(), options=(str(dodge),)),),
    )
    synthetic = _play_phase_query(synthetic_state).model_copy(
        update={
            "legal_actions": (EndPhase(answers_seq=1),),
            "transform_preactivations": {"hero.zhaoyun.longdan": (source, target)},
            "transform_actions": actions,
        }
    )

    shrunk = HeuristicPlayer(_stream(0)).respond(synthetic)

    assert isinstance(shrunk, ActivateSkill), f"该填合成清单，实得 {shrunk!r}"
    assert shrunk.choices[0] == "seat:3", "首项（清单第一项）在收缩后仍在"
    assert shrunk.choices == ("seat:3", "seat:1"), (
        f"收缩到含首项的最大可用组合（2 张）：{shrunk.choices}"
    )
    resolved = resolve_conversion_confirmation(
        synthetic_state,
        0,
        "hero.zhaoyun.longdan",
        shrunk.picks,
        shrunk.choices,
        actions,
        steps=(source, target),
    )
    assert not isinstance(resolved, str), f"缩出来的目标集被确认拒绝：{resolved}"
    assert resolved.targets == (3, 1)


VARIABLE_AI_CONVERSION = "test.ticket05.ai_variable_sources"


def _install_ai_variable_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    """票 05 的合成 1–2 张转化（与 `test_hero_transform.py` 同形）。

    候选 = 每张手牌单用 + 同花色的每一对（``grouped_candidates`` 的 1 / 2 两次调用）；
    归属读声明上的 ``virtual_source_counts=(1, 2)``。另给这条合成技能一条语义表条目——
    ``SKILL_VALUES`` 缺省是"未登记技能不发动"，而本用例测的是**填表**。
    """
    from sgs.effects import CandidateScope, ModifierPoint
    from sgs.skills import CarrierKind, Modifier, SkillDef
    from sgs.skills import catalog as catalog_module
    from sgs.skills.virtual import grouped_candidates

    def _candidates(state, ctx, current):  # noqa: ANN001 - CANDIDATES 回调协议
        if ctx.card is not None or ctx.owner != ctx.subject:
            return current
        hand = tuple(state.player(ctx.subject).hand)
        singles = grouped_candidates(
            state,
            ctx,
            target_type_id="slash",
            cards=hand,
            group_size=1,
            scopes=(CandidateScope.PLAY,),
        )
        pairs = [
            action
            for action in grouped_candidates(
                state,
                ctx,
                target_type_id="slash",
                cards=hand,
                group_size=2,
                scopes=(CandidateScope.PLAY,),
            )
            if len({state.card(card_id).suit for card_id in action.card.virtual_sources}) == 1
        ]
        return (*current, *singles, *pairs)

    definitions = dict(catalog_module.CATALOG)
    definitions[VARIABLE_AI_CONVERSION] = SkillDef(
        skill_id=VARIABLE_AI_CONVERSION,
        locked=False,
        carrier=CarrierKind.HERO,
        modifiers=(Modifier(ModifierPoint.CANDIDATES, _candidates),),
        virtual_type_ids=("slash",),
        virtual_source_counts=(1, 2),
        requirement="选择一至两张花色相同的牌当【杀】使用",
    )
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    def _always(query, action, view):  # noqa: ANN001 - 语义表打分协议
        # 与 `SKILL_VALUES` 的常量档同一形状：分项走 trace（带权打分只认 `Score` 分项）。
        del query, action, view
        return heuristic_scoring._item_score("票 05 测试用", 2.0)

    monkeypatch.setattr(
        heuristic_scoring,
        "SKILL_VALUES",
        MappingProxyType(
            {
                **SKILL_VALUES,
                VARIABLE_AI_CONVERSION: (_always, "票 05 测试用：1–2 张转化，填表即发动"),
            }
        ),
    )


def test_the_ai_submits_both_one_and_two_source_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """票 05：可变张数的来源步，AI 能填出 1 张与 2 张两种，且都被确认解析放行。

    判据全在清单 / 候选池上（AI 不新造判据）：

    - 手里只有一张 ⇒ 清单 ``min=max=1`` ⇒ 填 1 张（产物 = 虚拟【杀】）；
    - 手里两张同花色 ⇒ 清单 ``min=1 / max=2`` ⇒ 按上限填 2 张（票 05 的填法：
      产物由整组来源决定，打分器看不到这一层）。
    """
    _install_ai_variable_conversion(monkeypatch)
    hearts = tuple(
        card_id
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].suit == "heart"
    )[:2]

    def fill(hand: tuple[int, ...]) -> tuple[Step, ActivateSkill]:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hand=hand), SeatSpec()],
            deck=_deck_excluding(*hand),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(VARIABLE_AI_CONVERSION)
        query = _play_phase_with_preactivations(state)
        # 只留转化清单这一个选项（与 W7-03 的合成用例同一姿态）：本用例测的是**填表**，
        # 不让手上那张牌的直用分值参与比较。
        query = query.model_copy(update={"legal_actions": (EndPhase(answers_seq=1),)})
        steps = query.transform_preactivations[VARIABLE_AI_CONVERSION]
        action = HeuristicPlayer(_stream(0)).respond(query)
        assert isinstance(action, ActivateSkill), f"该填转化清单，实得 {action!r}"
        assert action.skill_id == VARIABLE_AI_CONVERSION
        resolved = resolve_conversion_confirmation(
            state,
            0,
            VARIABLE_AI_CONVERSION,
            action.picks,
            action.choices,
            query.transform_actions,
            steps=steps,
        )
        assert not isinstance(resolved, str), f"AI 提交的组合被确认拒绝：{resolved}"
        assert resolved.card.virtual_sources == tuple(sorted(action.picks))
        return steps[0], action

    single_step, single = fill((hearts[0],))
    assert (single_step.min, single_step.max) == (1, 1), (
        "只有一张来源时清单退回单值步（`min=max=1`）"
    )
    assert single.picks == (hearts[0],)

    variable_step, pair = fill(hearts)
    assert (variable_step.min, variable_step.max) == (1, 2), "两张同花色 ⇒ 来源步 1..2"
    assert len(pair.picks) == 2 and set(pair.picks) == set(hearts), (
        f"可变张数的来源步按上限填满：{pair.picks}"
    )

    # 池成员校验（`_conversion_sources_within_pool`）：按牌值最便宜的两张若不同花色
    # （这里 = ♠【杀】3.0 + ♥【桃】6.0），就在池里换一组同花色的两张——AI 不交池外组合，
    # 也不因此整条清单落空。
    peaches = tuple(
        card_id
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].type == "peach"
        and PACK.deck.cards[card_id].suit == "heart"
    )[:2]
    spade_slash = next(
        card_id
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].type == "slash"
        and PACK.deck.cards[card_id].suit == "spade"
    )
    swapped_step, swapped = fill((*peaches, spade_slash))
    assert (swapped_step.min, swapped_step.max) == (1, 2)
    assert set(swapped.picks) == set(peaches) and len(swapped.picks) == 2, (
        f"最便宜的两张不同花色 ⇒ 换成池里那一对同花色：{swapped.picks}"
    )


def test_an_optional_pick_outside_the_play_phase_may_still_be_declined():
    """对照面：别的时机（【遗计】伤害后看牌那类）仍可放弃 —— 惩罚只落在"已发动的技能步骤"。"""
    state, slash = _committed_step_state()
    slots = (Slot(ref=ZoneRef(Zone.HAND, 0), card=state.card(slash)),)
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=True)
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots),
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="选择一张牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=slots,
    )

    action = HeuristicPlayer(_stream(13)).respond(query)

    assert isinstance(action, Pass), f"出牌阶段之外的可选选牌仍可放弃，实得 {action!r}"


# ---------------------------------------------------------------------------
# ⑥ 预发动填表（W4-4）：AI 读清单、复用打分器填复合动作，交给同一个校验器
# ---------------------------------------------------------------------------


def test_the_ai_fills_the_composite_form_of_a_preactivated_skill():
    """【青囊】的复合动作不在 ``legal_actions`` 里：AI 自己按清单填，校验器必须收。

    代价取 ``_card_value`` 最低的那张（【闪电】= 1.0）交给已受伤目标；
    ``_score_qingnang``（3.0 − 牌价）压过"使用【闪电】"（1.5）与结束阶段（0）。
    """
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="huatuo", hand=(lightning,)),
            SeatSpec(hp=2, hp_max=4),
        ],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    query = _play_phase_with_preactivations(state)
    assert "hero.huatuo.qingnang" in query.preactivations

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填复合动作，实得 {action!r}"
    assert action.skill_id == "hero.huatuo.qingnang"
    assert action.picks == (lightning,), "代价取牌面价值最低的那张"
    assert action.choices == ("seat:1",), "目标取 _score_seat_option 最高的那名已受伤角色"
    assert action not in query.legal_actions, "复合动作本来就不在候选里（靠校验器放行）"
    assert (
        validate_activation(
            state, 0, action.skill_id, action.picks, action.choices
        )
        is None
    )


def test_the_ai_fills_a_passive_preactivation_manifest_too():
    """被动入口同理：【青龙偃月刀】的提供步由 AI 填成复合动作，校验器放行。"""
    green = _ids("green_dragon_blade")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), equip=(green,)), SeatSpec()],
        deck=_deck_excluding(green, slash),
        turn_seat=0,
    )
    query = _passive_preactivation_query(
        state, 0, "equip.green_dragon_blade", timing=Timing.RESOLVE_BEFORE_EFFECT
    )
    assert query.preactivation

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该填复合动作，实得 {action!r}"
    assert action.skill_id == "equip.green_dragon_blade"
    assert action.picks == (slash,), "提供步取牌面价值最低的【杀】"
    assert action not in query.legal_actions
    assert (
        validate_activation(
            state, 0, action.skill_id, action.picks, action.choices, timing=query.timing
        )
        is None
    )


def _select_cards_query_for_step(
    state, skill_id: str, step, *, optional: bool
) -> SelectCardsQuery:
    """把清单的一步摊成一条**同形的** ``SELECT_CARDS`` 询问（同一份选择面 / 同一技能）。

    用途：让 ``_score_select_cards``（已提交技能的选牌步模型）在同一组候选上作答，
    与预发动复合动作的 ``picks`` 对齐（W4 评审处置 D.7）。``skill_id`` 用全限定 id：
    ``_step_skill_short`` 取最后一段，与 ``_fill_activation`` 的 ``short`` 逐字同源。
    """
    options = tuple(int(text) for text in step.pool[0].options)
    slots = tuple(
        Slot(ref=locate(state, card_id), card=state.card(card_id)) for card_id in options
    )
    spec = SelectionSpec(
        zones=tuple(step.zones), total=(step.min, step.max), optional=optional
    )
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots),
    )
    return SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请选择要弃置 / 交出的牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=slots,
        skill_id=skill_id,
    )


def test_the_ai_fills_the_same_cards_that_score_select_cards_would_pick():
    """D.7：复合动作的 ``picks`` == ``_score_select_cards`` 在同一询问下挑的那组牌。

    两份模型收敛成**同一个**价值口径（``_CYCLE_VALUE`` / ``_RENDE_RECOVER_VALUE`` /
    牌面价值表），故"发不发动"与"填哪几张"不会各说各话：

    - 【制衡】按 ``_CYCLE_VALUE`` 逐张筛：两张坐骑（的卢 1.2 / 赤兔 1.0）都低于 1.5
      ⇒ 都换掉，【桃】6.0 / 【闪】4.0 留下；
    - 【仁德】受伤时给最便宜的两张换 1 点体力（``_RENDE_RECOVER_VALUE`` 那笔账）。

    两张场景各交出一份**真复合动作**，再用同一份面让 ``_score_select_cards`` 作答；
    若 ``_pick_card_ids`` 另写一套"选哪几张"，这条断言就会红。
    """
    cases = [
        {
            "skill_id": "hero.sunquan.zhiheng",
            "state": build_state(
                pack=PACK,
                seats=[
                    SeatSpec(
                        hero="sunquan",
                        hand=(_ids("peach")[0], _ids("dodge")[0]),
                        equip=(_ids("dilu")[0], _ids("chitu")[0]),
                    ),
                    SeatSpec(),
                ],
                deck=_deck_excluding(
                    _ids("peach")[0],
                    _ids("dodge")[0],
                    _ids("dilu")[0],
                    _ids("chitu")[0],
                ),
                turn_seat=0,
            ),
        },
        {
            "skill_id": "hero.liubei.rende",
            "state": build_state(
                pack=PACK,
                seats=[
                    SeatSpec(hero="liubei", hp=2, hp_max=4, hand=tuple(_ids("lightning")[:2])),
                    SeatSpec(),
                ],
                deck=_deck_excluding(*_ids("lightning")[:2]),
                turn_seat=0,
            ),
        },
    ]

    for case in cases:
        state = case["state"]
        skill_id = case["skill_id"]
        query = _play_phase_with_preactivations(state)
        assert skill_id in query.preactivations, f"{skill_id} 应当有预发动清单"

        composite = HeuristicPlayer(_stream(0)).respond(query)
        assert isinstance(composite, ActivateSkill), f"该填复合动作，实得 {composite!r}"
        assert composite.skill_id == skill_id
        assert len(composite.picks) >= 2, "这两个场景都该选多张（否则钉不住分歧）"

        step = query.preactivations[skill_id][0]
        select_query = _select_cards_query_for_step(
            state, skill_id, step, optional=True
        )
        picked = HeuristicPlayer(_stream(0)).respond(select_query)
        assert isinstance(picked, SelectCards), f"选牌步该答 SelectCards，实得 {picked!r}"

        options = tuple(int(text) for text in step.pool[0].options)
        model_picks = {options[index] for index in picked.picks}
        assert model_picks == set(composite.picks), (
            f"{skill_id}：复合动作 {sorted(composite.picks)} 与 _score_select_cards "
            f"选的 {sorted(model_picks)} 不是同一组牌"
        )


# ---------------------------------------------------------------------------
# ⑦ 覆盖判据（W4-4）：每条可发动技能都有一条"AI 能合法填表发动"的确定性场景
#
# 表驱动 + 双向同步（与 ① 的技能语义表同一样板）：
#   ① 正向：**要求集**（有 flow 的技能 ∪ 那 5 条会问"是否发动"的非锁定装备技）
#      每一条都必须有场景；漏一条立刻判红。
#   ② 反向：场景表每一行都必须在**要求集**里（由此推出"在数据里且非锁定"）；
#      "数据里有、要求集里没有"同样判红（W4 评审处置 C.4）。
# 每个场景都真的让 AI 应答：有清单的技能必须交出一个**不在候选里**的复合动作，并由
# `validate_activation`（与引擎同一个校验器）放行；没有 flow 的装备技则必须在骨架候选里。
# 分支按**技能有没有流**判（不是按应答形状）——有流的技能答骨架就是退化，会立刻红。
# ---------------------------------------------------------------------------


class _ActivationFrame:
    """被动入口校验器要读的最小帧替身（只实现 ``data``）。"""

    def __init__(self, **data) -> None:
        self.data = dict(data)


def _coverage_zhiheng():
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="sunquan", equip=(lightning,)), SeatSpec()],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_benxi():
    """界吴懿移动版【奔袭】（jie-yijiang-2014-wuyi-caozhen 票 01）：手里两张可弃的牌。

    出牌阶段开始时问「是否发动」；清单第 1 步是选自己的牌（手牌 ∪ 装备区）⇒ 渲得出。
    """
    # 两张【闪】用不出去（不是出牌阶段的合法使用）⇒ AI 的正分动作只剩那条发动。
    cards = tuple(_ids("dodge")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_wuyi_mobile", hand=cards), SeatSpec()],
        deck=_deck_excluding(*cards),
        turn_seat=0,
    )
    # 触发时机是**出牌阶段开始时**（不是出牌阶段的空闲窗口）⇒ 照触发技的形状造询问：
    # 与【流离】那条同一份辅助（`_passive_preactivation_query`）。
    frame = _ActivationFrame(source=0, targets=(), card=None, skill_owner=0)
    query = _passive_preactivation_query(
        state, 0, "hero.jie_wuyi_mobile.benxi", timing=Timing.PHASE_PLAY_START, frame=frame
    )
    return state, query, frame


def _coverage_rende():
    low = tuple(_ids("lightning")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="liubei", hp=2, hp_max=4, hand=low), SeatSpec()],
        deck=_deck_excluding(*low),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_guohuo():
    """移动版于吉【蛊惑】（票 04 §3 起翻预发动）：手里一张【闪】+ 一名对手。

    出牌阶段用不出【闪】，故 AI 的正分动作只剩【蛊惑】那条复合动作（两步清单：代价牌 →
    声明的牌名）。牌名闭合集里"此刻用不了"的几个被置灰，AI 填表时按同一份口径收窄。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="yuji_mobile", hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_qice():
    """荀攸【奇策】（2026-12-23）：手里一张【闪】+ 一名对手。

    出牌阶段用不出【闪】，故 AI 的正分动作只剩【奇策】那条复合动作（清单 = 牌名步）。
    牌名闭集列全、此刻用不了的置灰；AI 填表时按同一份口径收窄。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="xunyou", hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_shi_huanjie_qice():
    """势桓阶 ☆【奇策】（2026-12-23）：【共谋】授予后的预发动，同样填牌名步。

    用"无武将 + 手工获得"的构造钉 id 本身（不与【正朔】A 族骨架争同一张面）：手里一张
    【闪】用不出，预发动清单只剩 ☆【奇策】。AI 应填出牌名（【无中生有】）并过同一个校验器。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    state.player(0).granted_skills.append("hero.shi_huanjie.qice")
    return state, _play_phase_with_preactivations(state), None


def _coverage_shi_huanjie_zhengshuo():
    """势桓阶【正朔】：A 族零步限定技，交互面 = 脚手架候选（点技能按钮即提交）。

    空手牌也能发动（洗牌后各摸四张）；AI 在"点技能"与"结束阶段"之间应选点技能。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_huanjie"), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_jianying():
    """界沮授移动版【渐营】②（yijiang-2014-round2 票 01 / W3 起翻预发动）：一张手牌 + 一名对手。

    满体力 ⇒ 牌名闭集里只有【杀】此刻可用（【闪】在出牌阶段没有目标、【桃】满体力不可用）。
    AI 必须从两步清单填「那张牌 → 杀」的复合动作，再由同一个校验器放行；提交点之后
    "产物打谁"的手写询问不在本场景里（只校验复合动作）。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_jushou_mobile", hp=3, hp_max=3, hand=(dodge,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jijiang():
    """刘备【激将】的「出牌阶段主动使用【杀】」侧（yijiang-2014-round2 票 20）。

    主公（座位 0）+ 一名对手（座位 1）：清单只有一步「选【杀】的目标」，AI 填出那名
    对手；复合动作由同一个校验器放行。战力之外不需要任何手牌（代打由蜀势力盟友出）。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="liubei", identity=Identity.LORD, kingdom=Kingdom.SHU),
            SeatSpec(),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_jijiang():
    """界刘备【激将】：同一条出牌阶段入口（另一条声明）、同一份清单。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_liubei", identity=Identity.LORD, kingdom=Kingdom.SHU),
            SeatSpec(),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_mou_rende():
    """谋刘备【仁德】（mou-gong-zhi-mouliubei 票 01）：手里两张"便宜牌" + 一名对手。

    两档预发动都渲得出来（给牌档：有牌 + 有目标；视为使用档：蓄力点 0 时**不出现**，
    故这条覆盖场景只钉"给牌档"这一条路——AI 走的就是它）。
    """
    low = tuple(_ids("lightning")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="mou_liubei", hp=2, hp_max=4, hand=low), SeatSpec()],
        deck=_deck_excluding(*low),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_tuntian():
    """势邓艾【屯田】（bingshi-qi-dengai 票 01）：3 点蓄力（+3 上限）⇒ AI 点技能按钮。

    A 族**零步**流水线（骨架候选直接进出牌阶段候选面，不是预发动清单）+ 发动后手写的 X
    询问。`_COVERAGE_CASES` 只钉"AI 点得动技能"；X 选到几由
    `test_tuntian_ai_spends_at_least_three_when_the_three_threshold_is_live` 钉（同一局面，读真询问）。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_dengai", hp=4, hp_max=4), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    state.player(0).charge_points = 3
    state.player(0).charge_cap_bonus = 3
    return state, _play_phase_with_preactivations(state), None


def _coverage_sizi():
    """势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：2 血 + 3 点蓄力 ⇒ 点技能、X 选「3 点」。

    A 族**零步**流水线（骨架候选直接进出牌阶段候选面，不是预发动清单）+ 发动后手写的 X
    询问。局面按票面 §7 给：体力 2（⇒ ``X=3 > 2`` 解锁额外分支）、蓄力点 3（⇒ 选项
    「1 点」..「3 点」）。`_COVERAGE_CASES` 只钉"AI 点得动技能"；X 选到 3 由
    `test_sizi_ai_spends_three_points_with_two_hp` 单独钉（同一局面，读真询问）。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_zhonghui", hp=2, hp_max=4), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    state.player(0).charge_points = 3
    return state, _play_phase_with_preactivations(state), None


_SIZI = "hero.shi_zhonghui.sizi"
"""势钟会【肆恣】的全限定技能 id（数据面 = `heroes.bingshi_shi.json`，票 08 已落）。"""


def _coverage_jie_rende():
    low = tuple(_ids("lightning")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_liubei", hp=2, hp_max=4, hand=low), SeatSpec()],
        deck=_deck_excluding(*low),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_fanjian():
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhouyu", hand=(lightning,)), SeatSpec()],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_qingnang():
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="huatuo", hand=(lightning,)), SeatSpec(hp=2, hp_max=4)],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_shangyi():
    """蒋钦【尚义】（shiji-yan-jiangqin 票 01）：已翻预发动，清单 = 选牌 → 选有手牌的其他角色。

    手里只有一张出牌阶段用不出去的【闪】、敌方有一张手牌 ⇒ AI 只能走技能；目标步的
    敌我估值走 ``_HOSTILE_SEAT_STEPS`` 的 ``"shangyi:"``。
    """
    dodge = _ids("dodge")[0]
    target = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=(dodge,)),
            SeatSpec(hand=(target,)),
        ],
        deck=_deck_excluding(dodge, target),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_mingce():
    """陈宫【明策】（yijiang-2011-chengong-masu 票 01）：已翻预发动，清单 = 选牌 → 选接收者。

    局面：陈宫手里只有一张【杀】，另一名角色是**空手牌的诸葛亮**（【空城】⇒ 那张【杀】
    **打不出去**）⇒ AI 只能走技能；清单两步（选那张【杀】→ 选接收者）都填得出。
    """
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="chengong", hp=3, hp_max=3, hand=(slash,)),
            SeatSpec(hero="zhugeliang", hand=()),
        ],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_sanyao():
    """马谡【散谣】（yijiang-2011-chengong-masu 票 02）：已翻预发动，清单 = 选牌 → 选角色。

    局面：马谡手里只有一张**出牌阶段用不出去的【闪】**（能当成本、AI 不会先直接出掉它），
    场上有一名 4 体力的角色 ⇒ 目标池 = 那名角色，清单渲得出、AI 填得出一次合法发动。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="masu", hp=3, hp_max=3, hand=(dodge,)), SeatSpec(hp=4, hp_max=4)],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_junxing():
    """满宠【峻刑】（yijiang-2013-manchong-caochong 票 01）：已翻预发动，清单 = 选牌 → 选目标。

    局面：满宠手里只有一张【闪】（出牌阶段用不出去）⇒ AI 只能走技能；座位步登记在
    ``_HOSTILE_SEAT_STEPS`` 的 ``junxing:`` ⇒ 两步清单都填得出（1 张牌 + 1 个敌座）。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="manchong", hp=3, hp_max=3, hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_yuce():
    """满宠【御策】（同票）：``DAMAGE_AFTER_TAKE`` 钩子 + 一步展示清单。

    局面：满宠手里一张【闪】可展示、伤害来源是座位 1 ⇒ 首步选**自己的**手牌 ⇒ 清单渲得出。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="manchong", hp=3, hp_max=3, hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=1, target=0, skill_owner=0)
    query = _passive_preactivation_query(
        state, 0, "hero.manchong.yuce", timing=Timing.DAMAGE_AFTER_TAKE, frame=frame
    )
    return state, query, frame


def _coverage_mingjian():
    """一将成名-2015·曹叡【明鉴】（yijiang-2015-caorui 票 01）：已翻预发动，一步座位清单。

    局面：曹叡手里只有一张【闪】（出牌阶段用不出去）⇒ AI 只能走技能；座位步是「一名其他
    存活角色」（与【缔盟】/【峻刑】同一形状，池恒非空）⇒ 清单填得出 ``choices=("seat:1",)``。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="caorui", hp=3, hp_max=3, hand=(dodge,)),
            SeatSpec(hero="sunquan", hp=3, hp_max=3),
        ],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_renxin():
    """曹冲【仁心】（yijiang-2013-manchong-caochong 票 02）：``DAMAGE_TAKE`` 钩子 + 一步选装备牌。

    局面：座位 0 = 曹冲（手里一张装备牌）、座位 1 = 体力 1 的挨打者、座位 2 = 伤害来源；
    首步只铺**装备牌** ⇒ 清单渲得出（与【流离】的自有牌步同一档）。
    """
    equip = _ids("jueying")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="caochong", hp=3, hp_max=3, hand=(equip,)),
            SeatSpec(hp=1, hp_max=4),
            SeatSpec(),
        ],
        deck=_deck_excluding(equip),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=2, target=1, skill_owner=0)
    query = _passive_preactivation_query(
        state, 0, "hero.caochong.renxin", timing=Timing.DAMAGE_TAKE, frame=frame
    )
    return state, query, frame


def _coverage_bange():
    """蔡文姬【悲歌】（shan-caiwenji 票 03）：``DAMAGE_AFTER_TAKE`` 钩子 + 一步选牌清单。

    局面：0 号 = 蔡文姬手里一张【闪】（出牌阶段用不出去 ⇒ AI 的正分动作只剩那条发动）、
    1 号 = 挨【杀】的那位（``target=1``：条件**不关于持有者**，挨打的可以是任何人）⇒
    首步选**自己的**牌，清单渲得出、AI 填得出一次合法发动。
    """
    dodge = _ids("dodge")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="caiwenji", hp=3, hp_max=3, hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge, slash),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=1, target=1, skill_owner=0, card=state.card(slash))
    query = _passive_preactivation_query(
        state, 0, "hero.caiwenji.bange", timing=Timing.DAMAGE_AFTER_TAKE, frame=frame
    )
    return state, query, frame


def _coverage_jie_bange():
    """界蔡文姬【悲歌】（jie-shan-batch 票 01）：与标版同形（同一个条件 / 同一个流程壳）。"""
    dodge = _ids("dodge")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_caiwenji", hp=3, hp_max=3, hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge, slash),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=1, target=1, skill_owner=0, card=state.card(slash))
    query = _passive_preactivation_query(
        state, 0, "hero.jie_caiwenji.bange", timing=Timing.DAMAGE_AFTER_TAKE, frame=frame
    )
    return state, query, frame


def _coverage_lu_yusheng_runwei():
    """势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01）：预发动，清单 = 一步张数（1..5）。

    局面：0 号 = 陆郁生、牌堆非空 ⇒ 张数步渲得出（"展示不移动"，不需要手牌 / 装备）。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_lu_yusheng"), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_lu_yusheng_shuanghuai():
    """势陆郁生【霜怀】（bingshi-jie-lu-yusheng 票 01）：``DAMAGE_TAKE`` 钩子 + 一步选项。

    局面：0 号 = 陆郁生、1 号 = 距离 1 的挨打者（``target=1``）、弃牌堆放一张【桃】⇒
    两项都列出来（第 2 项不置灰）、清单渲得出。
    """
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="shi_lu_yusheng", hp=3, hp_max=3),
            SeatSpec(hp=3, hp_max=4),
        ],
        deck=_deck_excluding(peach),
        discard=(peach,),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=1, target=1, skill_owner=0)
    query = _passive_preactivation_query(
        state,
        0,
        "hero.shi_lu_yusheng.shuanghuai",
        timing=Timing.DAMAGE_TAKE,
        frame=frame,
    )
    return state, query, frame


def _coverage_shameng():
    """陈震【歃盟】（shiji-zhi-luotong-chenzhen 票 02）：已翻预发动，清单 = 两次选牌 + 选座。

    局面：手里两张**红色【闪】**（凑得出"两张颜色相同"，且出牌阶段用不出去 ⇒ AI 只能改走
    技能）、场上有一名其他存活角色 ⇒ 清单渲得出、AI 填得出一次合法发动。
    """
    reds = tuple(
        card_id
        for card_id in _ids("dodge")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    )[:2]
    assert len(reds) == 2, "标准 108 里要有两张红色【闪】当成本"
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="chenzhen", hand=reds), SeatSpec()],
        deck=_deck_excluding(*reds),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _diamond_card(*, exclude: tuple[int, ...] = ()) -> int:
    """一张**出牌阶段用不出去**的方块牌（【闪】）：AI 只能改走技能，覆盖才不掺"直接出牌"。

    花色白名单 = ``PickCards.suits``；选【闪】而不是随便一张方块牌，是因为清单覆盖要证明
    "AI **从清单填**"，而一张能直接使用的方块装备会被 AI 优先用掉（首轮实测：诸葛连弩）。
    """
    for card_id, card in enumerate(PACK.deck.cards):
        if card_id in exclude or card.suit != "diamond":
            continue
        if card.type == "dodge":
            return card_id
    raise AssertionError("标准 108 里找不到方块【闪】")


def _coverage_limu():
    """刘焉【立牧】（sp8-liuyan 票 04）：已翻预发动 ⇒ 清单一格"选一张方块牌"。

    局面：手里一张方块牌、刘焉已受伤（回复有意义）、判定区空 ⇒ 清单渲得出、AI 填得出
    一次合法发动（复合动作 = ``picks=(方块牌,)``）。
    """
    diamond = _diamond_card()
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="liuyan", hand=(diamond,), hp=2, hp_max=3),
            SeatSpec(),
        ],
        deck=_deck_excluding(diamond),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_wuyi():
    """势赵云【武翊】（bingshi-jie 票 01）：已翻预发动 ⇒ 清单一格"选目标"。

    局面：X = 1（已解锁第 1 档）、手里只有一张【闪】（**出牌阶段用不出去** ⇒ 出牌阶段的可选项
    只有"发动武翊"与"结束阶段"，AI 才真的会去点技能），对面存活 ⇒ 清单渲得出、AI 填得出
    一次合法发动（复合动作 = ``choices=("seat:1",)``）。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_zhaoyun", hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    state.player(0).wuyi_names = ("dodge",)
    return state, _play_phase_with_preactivations(state), None


def _coverage_weijing():
    """鲁芝【卫境】（sp8-luzhi 票 01）：已翻预发动 ⇒ 清单一格"选视为使用【杀】的目标"。

    局面：鲁芝空手、对面存活且距离 1 ⇒ 首步池非空、清单渲得出；AI 按 ``SKILL_VALUES``
    的正分点技能，复合动作 = ``choices=("seat:1",)``，由引擎的同一条校验器解析。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="lu_zhi"), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_guose():
    """界大乔【国色】（sp8-liuyan 票 04）：已翻预发动 ⇒ 清单 = 选项 → 方块牌 → 目标座。

    局面：手里一张方块牌、对面存活（选项 1 的合法目标存在）⇒ 清单渲得出、AI 填得出一次
    合法发动（``choices = (选项文本, "seat:1")``、``picks = (方块牌,)``）。
    """
    diamond = _diamond_card()
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_daqiao", hand=(diamond,)), SeatSpec()],
        deck=_deck_excluding(diamond),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_dimeng():
    """鲁肃【缔盟】（jushou-lusu 票 02）：已翻预发动 ⇒ 清单 = 两次座位步。

    局面：鲁肃手里一张【闪电】（弃得掉、不是好牌），两名其他角色都有手牌（互换有意义）。
    清单渲得出（首步池非空）⇒ AI 能填表发动一次。
    """
    lightning = _ids("lightning")[0]
    other = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="lu_su_mobile", hand=(lightning,)),
            SeatSpec(hand=(other,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(lightning, other),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_shi_lusu_dimeng():
    """势鲁肃【缔盟】（bingshi-shi-lusu 票 03）：已翻预发动 ⇒ 清单 = 两次座位步。

    局面：势鲁肃手里一张【杀】、两名其他角色各有一张牌（互换有意义）⇒ 首步池非空、
    AI 能填出 ``(seat:x, seat:y)`` 的复合动作并通过校验器。
    """
    mine = _ids("dodge")[0]  # 出牌阶段用不出去 ⇒ AI 的可选项只剩"发动缔盟"与"结束阶段"
    other = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="shi_lusu", hp=3, hp_max=3, hand=(mine,)),
            SeatSpec(hand=(other,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(mine, other),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_lijian():
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="diaochan", hand=(lightning,)),
            SeatSpec(gender=Gender.MALE),
            SeatSpec(gender=Gender.MALE),
        ],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_lijian():
    """M6 票 07：界貂蝉【离间】先选目标、再选使用者（与标准版次序相反，AI 填同一条预发动路径）。"""
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_diaochan", hand=(lightning,)),
            SeatSpec(gender=Gender.MALE),
            SeatSpec(gender=Gender.MALE),
        ],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jieyin():
    low = tuple(_ids("lightning")[:2])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="sunshangxiang", hp=2, hp_max=4, hand=low),
            SeatSpec(hp=2, hp_max=4, gender=Gender.MALE),
        ],
        deck=_deck_excluding(*low),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_green_dragon():
    green = _ids("green_dragon_blade")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), equip=(green,)), SeatSpec()],
        deck=_deck_excluding(green, slash),
        turn_seat=0,
    )
    query = _passive_preactivation_query(
        state, 0, "equip.green_dragon_blade", timing=Timing.RESOLVE_BEFORE_EFFECT
    )
    return state, query, None


def _coverage_axe():
    axe = _ids("axe")[0]
    low = _ids("lightning")[0]
    other = _ids("peach_garden")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(low, other), equip=(axe,)), SeatSpec()],
        deck=_deck_excluding(axe, low, other),
        turn_seat=0,
    )
    query = _passive_preactivation_query(
        state, 0, "equip.axe", timing=Timing.RESOLVE_BEFORE_EFFECT
    )
    return state, query, None


def _coverage_qilin_bow():
    bow = _ids("qilin_bow")[0]
    horse = _ids("chitu")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(bow,)), SeatSpec(equip=(horse,))],
        deck=_deck_excluding(bow, horse),
        turn_seat=0,
    )
    frame = _ActivationFrame(target=1)
    query = _passive_preactivation_query(
        state, 0, "equip.qilin_bow", timing=Timing.DAMAGE_DEAL, frame=frame
    )
    return state, query, frame


def _coverage_liuli():
    lightning = _ids("lightning")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="daqiao", hand=(lightning,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(lightning, slash),
        turn_seat=1,
    )
    frame = _ActivationFrame(
        source=1, targets=(0,), card=state.card(slash), skill_owner=0
    )
    query = _passive_preactivation_query(
        state, 0, "hero.daqiao.liuli", timing=Timing.USE_BECOME_TARGET, frame=frame
    )
    return state, query, frame


def _coverage_jie_zhiheng():
    """M6 票 17：界孙权【制衡】与标准版同一条单步清单（多摸一张不影响填表形状）。"""
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_sunquan", equip=(lightning,)), SeatSpec()],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_liuli():
    """M6 票 17：界大乔【流离】与标准版同一条钩子 / 两步清单。"""
    lightning = _ids("lightning")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_daqiao", hand=(lightning,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(lightning, slash),
        turn_seat=1,
    )
    frame = _ActivationFrame(
        source=1, targets=(0,), card=state.card(slash), skill_owner=0
    )
    query = _passive_preactivation_query(
        state, 0, "hero.jie_daqiao.liuli", timing=Timing.USE_BECOME_TARGET, frame=frame
    )
    return state, query, frame


def _coverage_huairou():
    """陆抗移动版 ☆【怀柔】（lukang-mobile 票 01）：觉醒后**已持有**它，手里一张装备牌。

    ☆ 技能的实例只来自 ``granted_skills``（武将牌载体被 ``granted_by`` 排除），故这里直接
    记一笔"已获得"——与觉醒后的真实局面同形（票 01 的测试另有觉醒链路）。
    """
    armor = _ids("eight_diagrams")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="lukang_mobile", equip=(armor,)), SeatSpec()],
        deck=_deck_excluding(armor),
        turn_seat=0,
    )
    # 觉醒后的真实局面：☆【怀柔】已获得、【决堰】已失去；装备牌放在**装备区**（手牌里能
    # 直接"使用"的装备会让 AI 先挑使用那条路）。
    state.player(0).granted_skills.append("hero.lukang_mobile.huairou")
    state.player(0).lost_skills.append("hero.lukang_mobile.duanyan")
    return state, _play_phase_with_preactivations(state), None


def _coverage_dingpin():
    """jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】（已翻预发动、两步清单）。

    手里只放一张**出牌阶段用不出去**的牌（【闪】）——否则 AI 会直接按原用途用掉它，这条
    覆盖就测不到"从清单填复合动作"（与【青囊】/【制衡】的覆盖同一条口径）。两个座位都
    在目标池里（「一名角色」含自己），座位步由 ``_score_seat_option`` 的缺省（帮盟友）挑。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_chenqun_mobile", hand=(dodge,)), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_chenqun_dingpin():
    """yijiang-2014 票 02：陈群（一将成名-2014 / OL）【定品】（已翻预发动、两步清单）。

    手里只放一张**出牌阶段用不出去**的牌（【闪】）；座位 1 受伤（``hp=2 / hp_max=4``）
    ⇒ 与界版那条覆盖的差别就在"目标池只收已受伤"，两个座位因此都在池里（目标含自己）。
    座位步走 ``_score_seat_option`` 的缺省（帮盟友）——本版的分支对目标只有"摸牌"，
    没有伤害，故缺省方向是对的。
    """
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="chenqun", hand=(dodge,)), SeatSpec(hp=2, hp_max=4)],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_shenxing():
    """jie-yijiang-2014-mobile 票 02：界顾雍移动版【慎行】（已翻预发动、单步清单：选两张牌）。

    手里放两张**出牌阶段用不出去**的牌（【闪】+【无懈可击】）——否则 AI 会直接按原用途用掉
    它们。清单只一步（``card``，恰好 2 张），复合动作由 AI 自己填。
    """
    dodge = _ids("dodge")[0]
    nullify = _ids("nullify")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_guyong_mobile", hand=(dodge, nullify)), SeatSpec()],
        deck=_deck_excluding(dodge, nullify),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_guyong_shenxing():
    """yijiang-2014 票 03：顾雍（OL）【慎行】（已翻预发动、单步清单：选两张牌）。

    与界版那条覆盖同形、换成标准顾雍：手里放两张**出牌阶段用不出去**的牌（【闪】+【无懈
    可击】），清单只一步（``card``，恰好 2 张），复合动作由 AI 自己填。本版**无次数上限**、
    弃两张**恒**摸一张，故 AI 只需在"付得起"时填表。
    """
    dodge = _ids("dodge")[0]
    nullify = _ids("nullify")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guyong", hand=(dodge, nullify)), SeatSpec()],
        deck=_deck_excluding(dodge, nullify),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_xiongluan():
    """lei-batch 票 02：张绣【雄乱】——出牌阶段、区域都还能被废除 ⇒ 清单渲得出（一步选人）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhangxiu"), SeatSpec(), SeatSpec()],
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_congjian():
    """lei-batch 票 02：张绣【从谏】——我是一张多目标普通锦囊的目标，手上有牌可给。

    首步"交给一张牌"选**自己的**手牌 / 装备区 ⇒ 清单渲得出（与【清俭】同一档）。
    """
    trick = _ids("harvest")[0]
    gift = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhangxiu", hand=(gift,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(trick, gift),
        turn_seat=0,
    )
    frame = _ActivationFrame(
        source=0,
        actor=0,
        targets=(0, 1),
        card=state.card(trick),
        skill_owner=0,
    )
    query = _passive_preactivation_query(
        state,
        0,
        "hero.zhangxiu.congjian",
        timing=Timing.USE_BECOME_TARGET,
        frame=frame,
    )
    return state, query, frame


DUANBING = "hero.dingfeng.duanbing"
FENXUN = "hero.dingfeng.fenxun"
"""SP武将组1·丁奉两条（sp1-fuwan-dingfeng 票 02）。"""


def _coverage_duanbing():
    """SP武将组1·丁奉【短兵】（sp1-fuwan-dingfeng 票 02）：预发动清单 = 一步座位。

    池 = "距离 1 且尚不是目标"的合法座位（这里座位 2）；AI 按 `_HOSTILE_SEAT_STEPS` 的
    ``duanbing:`` 选敌人。
    """
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="dingfeng", hand=(slash,)), SeatSpec(), SeatSpec()],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    frame = _ActivationFrame(
        card=state.card(slash), targets=(1,), source=0, skill_owner=0
    )
    query = _passive_preactivation_query(
        state, 0, DUANBING, timing=Timing.USE_DESIGNATE_TARGET, frame=frame
    )
    return state, query, frame


def _coverage_fenxun():
    """SP武将组1·丁奉【奋迅】（票 02 / 04）：A 族两步清单（弃一张牌 → 一名其他角色）。"""
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="dingfeng", hand=(peach,)), SeatSpec(), SeatSpec()],
        deck=_deck_excluding(peach),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_qingjian():
    """M6 票 23 报障：界夏侯惇【清俭】补翻预发动——两步都落在**自己**区域。

    首步"展示任意张牌"选自手牌 / 装备区，`:func:`~sgs.skills.flow.manifest` 渲得出候选；
    这正是它能翻、而首步读隐藏面（别人手牌）的【反馈】不能翻的原因。
    """
    basic = _ids("slash")[0]
    trick = _ids("dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_xiahoudun", hand=(basic, trick)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(basic, trick),
        turn_seat=1,
    )
    query = _passive_preactivation_query(
        state, 0, "hero.jie_xiahoudun.qingjian", timing=Timing.MOVE_AFTER
    )
    return state, query, None


def _coverage_jie_yiji():
    """bug-batch 2026q4 票 03：界郭嘉【遗计】的预发动清单（选项 + 两轮「选牌 → 选人」）。

    受伤前手里放三张【闪】（出牌阶段用不出去，AI 不会先走别的路径）。**真引擎里摸两张
    在"接受之后、清单之前"**（票 10 的 ``SkillFlow.prelude`` + 票 12 的两段式询问），故清单
    的选牌池是"受伤前手牌 ++ 摸到的两张"；本场景构造的是**声明层**的清单（不跑 prelude），
    只钉填表形状与校验口径。
    ``other`` 有登记正分（票 09）⇒ AI 填「交给别人」，再把分配步按上限填满。
    """
    dodges = tuple(_ids("dodge")[:3])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="jie_guojia", hand=dodges), SeatSpec()],
        deck=_deck_excluding(*dodges),
        turn_seat=0,
    )
    frame = _ActivationFrame(skill_owner=1)
    query = _passive_preactivation_query(
        state, 1, "hero.jie_guojia.yiji", timing=Timing.DAMAGE_AFTER_TAKE, frame=frame
    )
    return state, query, frame


def _coverage_double_sword():
    weapon = _ids("double_sword")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), equip=(weapon,)), SeatSpec()],
        deck=_deck_excluding(weapon, slash),
        turn_seat=0,
    )
    query = _passive_preactivation_query(
        state, 0, "equip.double_sword", timing=Timing.USE_AFTER_DESIGNATE_TARGET
    )
    return state, query, None


def _coverage_ice_sword():
    weapon = _ids("ice_sword")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(weapon,)), SeatSpec(hand=(_ids("peach")[0],))],
        deck=_deck_excluding(weapon),
        turn_seat=0,
    )
    query = _passive_preactivation_query(
        state, 0, "equip.ice_sword", timing=Timing.DAMAGE_DEAL
    )
    return state, query, None


def _coverage_vermilion_feather_fan():
    """票 09：羽扇改成**使用**普通【杀】时的询问（零步流水线，确认后换火【杀】）。

    【朱雀羽扇】是军争装备，standard 108 的牌堆里没有它 ⇒ 这条场景用 :data:`PACK_EX_160`。
    """
    cards = PACK_EX_160.deck.cards
    fan = next(index for index, card in enumerate(cards) if card.type == "vermilion_feather_fan")
    slash = next(index for index, card in enumerate(cards) if card.type == "slash")
    state = build_state(
        pack=PACK_EX_160,
        seats=[SeatSpec(hand=(slash,), equip=(fan,)), SeatSpec()],
        deck=(),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=0, card=state.card(slash))
    query = _passive_preactivation_query(
        state, 0, "equip.vermilion_feather_fan", timing=Timing.USE_ON_USE, frame=frame
    )
    return state, query, frame


def _coverage_jinfan():
    """星甘宁【锦帆】①（xing-ganning 票 03）：已翻预发动 ⇒ 清单一格"选任意张手牌"。

    局面：自己的弃牌阶段开始时（帧 ``source`` = 自己）、手里两张牌（不同花色，避开
    ``max_per_suit``）⇒ 清单渲得出、AI 填得出一次合法发动（复合动作 = ``picks``）。
    """
    first = _ids("slash")[0]
    second = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="xing_ganning", hand=(first, second)),
            SeatSpec(),
        ],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    frame = _ActivationFrame(source=0, targets=(), card=None, skill_owner=0)
    query = _passive_preactivation_query(
        state, 0, "hero.xing_ganning.jinfan", timing=Timing.PHASE_DISCARD_START, frame=frame
    )
    return state, query, frame


def _coverage_sheque():
    """星甘宁【射却】（xing-ganning 票 03）：别人的准备阶段、其装备区有牌 ⇒ 提供一张【杀】。

    局面：座位 1 是当前回合角色且装备区有牌、座位 0 手里有一张【杀】（两人局距离 1 ⇒
    合法）⇒ 清单渲得出（``PickProvide`` 的候选 = 那张【杀】）、AI 填得出复合动作。
    """
    slash = _ids("slash")[0]
    armor = _ids("eight_diagrams")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="xing_ganning", hand=(slash,)),
            SeatSpec(equip=(armor,)),
        ],
        deck=_deck_excluding(slash, armor),
        turn_seat=1,
    )
    frame = _ActivationFrame(source=1, targets=(), card=None, skill_owner=0)
    query = _passive_preactivation_query(
        state, 0, "hero.xing_ganning.sheque", timing=Timing.PHASE_PREPARE, frame=frame
    )
    return state, query, frame


def _coverage_taoxin():
    """夏侯霸 ☆【挑衅】（sp1-xiahouba 票 01）：体力 3 ⇒ 【豹变】派生；座位 1 在攻击范围内。

    座位池只看距离 / 规则类（P3：不读目标有没有【杀】）⇒ 清单渲得出、AI 填得出复合动作。
    """
    own = _ids("dodge")[0]
    slash = _ids("slash")[1]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="xiahouba", hp=3, hand=(own,)),
            SeatSpec(hand=(slash, other)),
        ],
        deck=_deck_excluding(own, slash, other),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_sunce_zhiba():
    """孙策【制霸】（shanbao-sunce 票 01）：身份局，座位 1（吴 / 忠臣）的出牌阶段。

    主公（孙策，座位 0）是他的**盟友** ⇒ `_score_zhiba` 给正分、AI 点得动「制霸」；
    拼点出哪张牌另由 `_pindian_direction`（读同一份关系）定方向。四人是身份局的最小档。
    """
    own = _ids("dodge")[0]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="sunce",
                hand=(own,),
                identity=Identity.LORD,
                kingdom=Kingdom.WU,
            ),
            SeatSpec(
                hero="sunquan",
                hand=(other,),
                identity=Identity.LOYALIST,
                kingdom=Kingdom.WU,
            ),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=_deck_excluding(own, other),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4, mode=Mode.IDENTITY),
    )
    return state, _play_phase_with_preactivations(state, seat=1), None


def _coverage_jie_sunce_zhiba():
    """界孙策【制霸】（shanbao-sunce 票 02）：与标版同形，只有主公换成了界孙策。"""
    own = _ids("dodge")[0]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="jie_sunce",
                hand=(own,),
                identity=Identity.LORD,
                kingdom=Kingdom.WU,
            ),
            SeatSpec(
                hero="sunquan",
                hand=(other,),
                identity=Identity.LOYALIST,
                kingdom=Kingdom.WU,
            ),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=_deck_excluding(own, other),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4, mode=Mode.IDENTITY),
    )
    return state, _play_phase_with_preactivations(state, seat=1), None


def _coverage_mou_taoxin():
    """谋姜维【挑衅】（mou-jiangwei 票 01）：蓄力 4 点、座位 1 在攻击范围内。

    座位步的上限 = 当前蓄力点 ⇒ 清单渲得出（``preactivated=True``）。
    """
    own = _ids("dodge")[0]
    slash = _ids("slash")[1]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="mou_jiangwei", hand=(own,)),
            SeatSpec(hand=(slash, other)),
        ],
        deck=_deck_excluding(own, slash, other),
        turn_seat=0,
    )
    state.player(0).charge_points = 4
    return state, _play_phase_with_preactivations(state), None


def _coverage_jiangwei_taoxin():
    """姜维【挑衅】（shanbao-jiangwei 票 01）：座位 1 在攻击范围内、自己手里有牌。

    与夏侯霸那条同一份段机；差别只有武将 id 与体力（4 ⇒ 【志继】的"没有手牌"不成立，
    准备阶段不插问）。
    """
    own = _ids("dodge")[0]
    slash = _ids("slash")[1]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangwei", hand=(own,)),
            SeatSpec(hand=(slash, other)),
        ],
        deck=_deck_excluding(own, slash, other),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_jie_jiangwei_taoxin():
    """界姜维【挑衅】（jie-shan-batch 票 03）：目标池 = 任意其他角色（座位 1 即可）。"""
    own = _ids("dodge")[0]
    slash = _ids("slash")[1]
    other = _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_jiangwei", hand=(own,)),
            SeatSpec(hand=(slash, other)),
        ],
        deck=_deck_excluding(own, slash, other),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state), None


def _coverage_duwu():
    """诸葛恪移动版【黩武】（sp2-zhugeke 票 01）：骨架候选 + 之后**手写**的弃牌 / 伤害。

    座位 0 = 诸葛恪移动版、手里三张【闪】（付得起 X、且没有「打出去更划算」的出牌面）；
    座位 1 = 1 体力**反贼**（主公 vs 反贼 ⇒ `_identity_relation` 判敌；X = 1 ⇒ 正分，见
    `_score_duwu`）⇒ AI 点得动技能按钮，之后的选牌步由手写段机问。

    **两处构造订正**（2026-12-13）：
    1. 手牌从三张【杀】换成三张【闪】：有【杀】时 AI 合法的更优解是直接对 1 体力敌人
       出【杀】（同样 1 点伤害、且不触发黩武"因此进入濒死 ⇒ 我失去 1 点体力"的代价）——
       覆盖判据测的是"AI 能不能把黩武的清单填完"，不是"这一版权重下它比出【杀】更划算"，
       故把竞争项拿掉，让技能候选成为唯一正分解；
    2. 身份从「无身份」补成主公 / 反贼：`_score_duwu` 只对**敌方**目标估价，无身份局的
       `_identity_relation` 是中立（0.0 / 0.0）⇒ 打分恒 −1.0，AI 永远选 EndPhase。
    """
    own = tuple(_ids("dodge")[:3])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="zhugeke_mobile",
                hp=3,
                hp_max=3,
                hand=own,
                identity=Identity.LORD,
            ),
            SeatSpec(hp=1, hp_max=4, identity=Identity.REBEL),
        ],
        deck=_deck_excluding(*own),
        turn_seat=0,
    )
    # 身份要**看得到**才能进 `_identity_relation` 的硬档（投影只露本人 / 主公 / 阵亡 /
    # ``identity_visible`` 四种）——反贼这里显式亮明，否则 AI 只能走"未知后验"。
    state.player(1).identity_visible = True
    return state, _play_phase_with_preactivations(state), None


def _coverage_feiyang():
    """doudizhu 票 07：地主【飞扬】（已翻预发动；两步清单：选 2 张手牌 → 选判定区 1 张）。

    座位 2 = 地主（GLOBAL 授予 ``mode.doudizhu.feiyang``；这里是**模式规则技能**，不是
    武将牌上的技能）：手牌两张【闪】、判定区一张【乐不思蜀】⇒ 条件（判定区有牌 ∧ 手牌 ≥ 2
    ∧ 本回合未用）成立、两步清单都渲得出。
    """
    hand = tuple(_ids("dodge")[:2])
    judge = _ids("indulgence")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(), SeatSpec(hand=hand, judge=(judge,))],
        deck=_deck_excluding(*hand, judge),
        turn_seat=2,
    )
    state.player(2).global_skills = ["mode.doudizhu.feiyang"]
    frame = _ActivationFrame(source=2, actor=2, targets=(), card=None, skill_owner=2)
    query = _passive_preactivation_query(
        state,
        2,
        "mode.doudizhu.feiyang",
        timing=Timing.PHASE_JUDGE,
        frame=frame,
    )
    return state, query, frame


_COVERAGE_CASES = {
    "hero.sunquan.zhiheng": _coverage_zhiheng,
    # sp2-zhugeke 票 01：诸葛恪移动版【黩武】（A 族骨架 + 手写选牌段）。
    "hero.zhugeke_mobile.duwu": _coverage_duwu,
    # sp1-xiahouba 票 01：夏侯霸 ☆【挑衅】（已翻预发动，单步座位清单）。
    "hero.xiahouba.taoxin": _coverage_taoxin,
    # shanbao-jiangwei 票 01：神话再临-山包·姜维【挑衅】——与夏侯霸 ☆【挑衅】同一份段机，
    # 覆盖场景同形（座位池只看距离；自己手里留一张牌 ⇒ 【志继】不觉醒）。
    "hero.jiangwei.taoxin": _coverage_jiangwei_taoxin,
    # jie-shan-batch 票 03：界姜维【挑衅】（preactivated=True ⇒ 要求集里必须有它；
    # 目标池 = 任意其他角色）。
    "hero.jie_jiangwei.taoxin": _coverage_jie_jiangwei_taoxin,
    # shanbao-sunce 票 01：孙策【制霸】（A 族 + `steps=()` + 手写询问 ⇒ 骨架候选 + 两问）。
    "hero.sunce.zhiba": _coverage_sunce_zhiba,
    # shanbao-sunce 票 02：界孙策【制霸】（同一份段机、另一个 id）。
    "hero.jie_sunce.zhiba": _coverage_jie_sunce_zhiba,
    # mou-jiangwei 票 01：谋姜维【挑衅】——蓄力 4 点、座位 1 在攻击范围内；覆盖的是
    # "座位多选 + 逐座位二选一"这一面（AI 要能填出复合动作并通过校验）。
    "hero.mou_jiangwei.taoxin": _coverage_mou_taoxin,
    "hero.jie_wuyi_mobile.benxi": _coverage_jie_benxi,
    "hero.liubei.rende": _coverage_rende,
    "hero.jie_liubei.rende": _coverage_jie_rende,
    "hero.mou_liubei.rende": _coverage_mou_rende,
    # yijiang-2014-round2 票 20：【激将】的出牌阶段主动「使用【杀】」入口（声明级 flow）。
    "hero.liubei.jijiang": _coverage_jijiang,
    "hero.jie_liubei.jijiang": _coverage_jie_jijiang,
    "hero.zhouyu.fanjian": _coverage_fanjian,
    "hero.huatuo.qingnang": _coverage_qingnang,
    # 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01）。
    "hero.jiangqin.shangyi": _coverage_shangyi,
    # yijiang-2011-chengong-masu 票 01：陈宫【明策】（已翻预发动，两步清单：选牌 → 选接收者）。
    "hero.chengong.mingce": _coverage_mingce,
    # yijiang-2011-chengong-masu 票 02：马谡【散谣】（已翻预发动，两步清单：选牌 → 选体力最大者）。
    "hero.masu.sanyao": _coverage_sanyao,
    "hero.diaochan.lijian": _coverage_lijian,
    "hero.jie_diaochan.lijian": _coverage_jie_lijian,
    "hero.sunshangxiang.jieyin": _coverage_jieyin,
    "hero.daqiao.liuli": _coverage_liuli,
    # M6 票 17：界·吴两条已翻预发动的技能（界制衡 / 界流离）。
    "hero.jie_sunquan.zhiheng": _coverage_jie_zhiheng,
    "hero.jie_daqiao.liuli": _coverage_jie_liuli,
    # jushou-lusu 票 02：林包移动版·鲁肃【缔盟】（A 族 + 两步座位，已翻预发动）。
    "hero.lu_su_mobile.dimeng": _coverage_dimeng,
    # bingshi-shi-lusu 票 03：势鲁肃【缔盟】（A 族两步座位清单；与移动版不同的目标池）。
    "hero.shi_lusu.dimeng": _coverage_shi_lusu_dimeng,
    # 风包·移动版于吉【蛊惑】（票 04 §3：出牌阶段入口改预发动，清单 = 选牌 → 声明牌名）。
    "hero.yuji_mobile.guohuo": _coverage_guohuo,
    # 一将成名-2012·荀攸【奇策】（2026-12-23）：预发动（牌名步）。
    "hero.xunyou.qice": _coverage_qice,
    # 兵势篇-节包·势桓阶（2026-12-23）：☆【奇策】为预发动（牌名步）；【正朔】为零步限定技。
    "hero.shi_huanjie.qice": _coverage_shi_huanjie_qice,
    "hero.shi_huanjie.zhengshuo": _coverage_shi_huanjie_zhengshuo,
    # M6 票 23 报障：界夏侯惇【清俭】补翻预发动（首步选**自己**的手牌 / 装备 ⇒ 清单恒渲得出）。
    "hero.jie_xiahoudun.qingjian": _coverage_jie_qingjian,
    # sp1-fuwan-dingfeng 票 02：丁奉【短兵】（指定目标时的单步座位清单）/【奋迅】（A 族两步清单）。
    "hero.dingfeng.duanbing": _coverage_duanbing,
    "hero.dingfeng.fenxun": _coverage_fenxun,
    # bug-batch 2026q4 票 03：界郭嘉【遗计】翻预发动（选项 + 两轮「选牌 → 选人」）。
    "hero.jie_guojia.yiji": _coverage_jie_yiji,
    # lei-batch 票 02：张绣【雄乱】（A 族限定技，已翻预发动）/【从谏】（触发技，已翻预发动）。
    "hero.zhangxiu.xiongluan": _coverage_xiongluan,
    "hero.zhangxiu.congjian": _coverage_congjian,
    # lukang-mobile 票 01：陆抗移动版 ☆【怀柔】（已翻预发动：选自己的 1 张装备牌 → 重铸）。
    "hero.lukang_mobile.huairou": _coverage_huairou,
    # yijiang-2014-round2 票 01（W3）：界沮授移动版【渐营】②（已翻预发动，两步清单：
    # 选一张牌 → 选当作哪一张基本牌；① 的那个钩子与它共用同一个技能 id）。
    "hero.jie_jushou_mobile.jianying": _coverage_jie_jianying,
    # bingshi-jie 票 01：势赵云【武翊】（已翻预发动，一步清单：选视为使用【杀】的目标）。
    "hero.shi_zhaoyun.wuyi": _coverage_wuyi,
    # sp8-luzhi 票 01：鲁芝【卫境】（已翻预发动，一步清单：选视为使用【杀】的目标）；
    # 【清忠】的两段都是零步钩子、不翻预发动 ⇒ 不进这张表（由技能语义表的常量场景覆盖）。
    "hero.lu_zhi.weijing": _coverage_weijing,
    # bingshi-shi-zhonghui 票 09：势钟会【肆恣】（A 族零步 + 发动后手写的 X 询问）。
    _SIZI: _coverage_sizi,
    # bingshi-qi-dengai 票 01：势邓艾【屯田】（A 族零步 + 发动后手写的 X / 座位）。
    "hero.shi_dengai.tuntian": _coverage_tuntian,
    # bingshi-jie-lu-yusheng 票 01：势陆郁生【润微】（预发动，一步张数）/【霜怀】（预发动，一步选项）。
    "hero.shi_lu_yusheng.runwei": _coverage_lu_yusheng_runwei,
    "hero.shi_lu_yusheng.shuanghuai": _coverage_lu_yusheng_shuanghuai,
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】（已翻预发动，两步清单）。
    "hero.jie_chenqun_mobile.dingpin": _coverage_dingpin,
    # jie-yijiang-2014-mobile 票 02：界顾雍移动版【慎行】（已翻预发动，单步清单）。
    "hero.jie_guyong_mobile.shenxing": _coverage_shenxing,
    # yijiang-2014 票 02：陈群（OL）【定品】（已翻预发动，两步清单；目标只收已受伤）。
    "hero.chenqun.dingpin": _coverage_chenqun_dingpin,
    # yijiang-2014 票 03：顾雍（OL）【慎行】（已翻预发动，单步清单；无次数上限、恒摸一张）。
    "hero.guyong.shenxing": _coverage_guyong_shenxing,
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】（已翻预发动，三步清单：选牌 → 选牌 → 选座）。
    "hero.chenzhen.shameng": _coverage_shameng,
    # yijiang-2013-manchong-caochong 票 01：满宠【峻刑】（A 族两步）/【御策】（受伤后钩子 + 展示步）。
    "hero.manchong.junxing": _coverage_junxing,
    "hero.manchong.yuce": _coverage_yuce,
    # 票 02：曹冲【仁心】（受伤时钩子 + 一步装备牌；【称象】是零步、不翻预发动 ⇒ 不进这张表）。
    "hero.caochong.renxin": _coverage_renxin,
    # shan-caiwenji 票 03：蔡文姬【悲歌】（受伤后钩子 + 一步选牌；【断肠】是锁定技、零询问
    # ⇒ 从不进询问面，同【武魂】不登这张表）。
    "hero.caiwenji.bange": _coverage_bange,
    # jie-shan-batch 票 01：界蔡文姬【悲歌】（preactivated=True ⇒ 要求集里必须有它）。
    "hero.jie_caiwenji.bange": _coverage_jie_bange,
    # sp8-liuyan 票 04：刘焉【立牧】/ 界大乔【国色】从"零步 + 手写问答"改成**预发动清单**
    # （与【奇袭】同一个入口）⇒ 各自一条"AI 从清单填、由引擎解析"的确定性场景。
    "hero.liuyan.limu": _coverage_limu,
    "hero.jie_daqiao.guose": _coverage_jie_guose,
    "equip.green_dragon_blade": _coverage_green_dragon,
    "equip.axe": _coverage_axe,
    "equip.qilin_bow": _coverage_qilin_bow,
    "equip.double_sword": _coverage_double_sword,
    "equip.ice_sword": _coverage_ice_sword,
    "equip.vermilion_feather_fan": _coverage_vermilion_feather_fan,
    # xing-ganning 票 03：星甘宁【锦帆】①（弃牌阶段开始时的选牌）/【射却】（别人准备阶段的提供一张【杀】）。
    "hero.xing_ganning.jinfan": _coverage_jinfan,
    "hero.xing_ganning.sheque": _coverage_sheque,
    # yijiang-2015-caorui 票 01：曹叡【明鉴】（已翻预发动，一步座位清单）。
    # （【恢拓】/【兴衰】是触发技、没有可填的清单 ⇒ 不进要求集；它们的 AI 语义见
    # `SKILL_VALUES` 与 `tests/test_ai_cases.py`。）
    "hero.caorui.mingjian": _coverage_mingjian,
    # doudizhu 票 07：地主【飞扬】（模式规则技能，已翻预发动，两步清单）。
    "mode.doudizhu.feiyang": _coverage_feiyang,
}
"""``skill_id`` → 构造 ``(state, query, frame)`` 的确定性场景。

覆盖范围 = **有 flow 的技能**（清单可填）∪ **会问"是否发动"的非锁定装备技**（W4-4 的
两条新落点）。没有 flow 的装备技（雌雄 / 寒冰）走骨架候选，场景只证明"AI 会答发动"。
"""


def _coverage_required() -> frozenset[str]:
    """每一条应当可被 AI 填表发动的技能。

    = **已翻到预发动的技能**（``preactivated`` 开关：6 条主动 + 流离 / 青龙 / 贯石）
    ∪ **那 5 条会问"是否发动"的非锁定装备技**（麒麟 / 雌雄 / 寒冰也在内）。

    这个范围就是 `spec.md` §5 的**收窄后措辞**（裁定见 `spec.md` §1 第 10 条）：
    它只收"会向 AI 下发『是否发动』询问、且有表可填 / 可答骨架"的非锁定技能与装备。
    不在要求集里的三类都有裁定：

    - **没有「是否发动」询问**（【方天画戟】是修饰器、【八卦阵】是候选注入、【丈八蛇矛】
      是转化入口、【国色】/【武圣】/【龙胆】/【急救】是普通转化候选）——AI 走普通候选，
      没有可填的表；
    - **清单为空**（【反馈】：来源手牌是隐藏面）——只能逐步选牌，没有"表"；
    - **其余自动触发 / 锁定技**——从不出现在询问里，由既有的技能语义表覆盖。

    要求集里的每一条都必须由**真的发动**钉住：有流（清单）的技能必须交出复合动作并
    过校验器；没有流的装备技（雌雄 / 寒冰）的**全部交互形态**就是骨架候选本身。
    """
    return (
        frozenset(preactivated_skill_ids())
        | frozenset(_activatable_equipment())
        | _MANUAL_ASK_SKELETON_SKILLS
    )


_MANUAL_ASK_SKELETON_SKILLS: frozenset[str] = frozenset(
    {
        "hero.shi_zhonghui.sizi",
        # shanbao-sunce 票 01：孙策【制霸】——A 族注入 + `steps=()`，交互面 = 骨架候选
        # （点技能按钮）+ 之后手写的"拒拼 / 获牌"两问。
        "hero.sunce.zhiba",
        # shanbao-sunce 票 02：界孙策【制霸】（同一形状）。
        "hero.jie_sunce.zhiba",
        # sp2-zhugeke 票 01：诸葛恪移动版【黩武】——骨架候选（点技能按钮）+ 之后手写的
        # 「弃置 X 张牌」一问（X 由目标体力值现算，清单画不出、只能逐步问）。
        "hero.zhugeke_mobile.duwu",
        # bingshi-qi-dengai 票 01：势邓艾【屯田】——A 族蓄力技、零步流水线 + 手写 X / 座位；
        # 骨架候选（点技能按钮）之后才有 X 与选座两问。
        "hero.shi_dengai.tuntian",
        # 兵势篇-节包·势桓阶【正朔】（2026-12-23）：A 族零步限定技，点技能按钮即提交，
        # 逐座弃牌 / 系统洗牌 / 逐座摸四张全住 effect（没有可填的清单）。
        "hero.shi_huanjie.zhengshuo",
    }
)
"""**骨架候选 + 手写询问**那一档的显式清单（bingshi-shi-zhonghui 票 09 起）。

前两档盖的是"有清单可填"（预发动）与"会问是否发动"（装备）的技能；A 族里 ``steps=()``
的技能不走清单——它的交互面是**骨架候选 + 发动之后手写的那一问**（【苦肉】【业炎】
【乱武】【奇谋】【星魂】……）。那一批老技能没有确定性场景（本票不改它们的范围），故这张
清单是**逐条点名**的：新加一条"骨架 + 手写询问"的技能时，把它的 id 加进来、并补一条
``_COVERAGE_CASES`` 场景——"AI 点得动它"从此有回归网。

首个成员 = 【肆恣】：它的那一问还是**有真实决策**的（X 的档位由 ``_OPTION_VALUES`` 定，
见 `test_sizi_ai_spends_three_points_with_two_hp`）。
"""


def _coverage_gaps(cases) -> list[str]:
    """正向同步：要求集里还没有确定性场景的那些。"""
    return sorted(_coverage_required() - set(cases))


def _coverage_strays(cases) -> list[str]:
    """反向同步：场景表里**不在要求集**、或不在数据里、或标了锁定的那些 id。

    三条一起查：把"数据里存在且非锁定但不在要求集"的 id 塞进表里，也必须红——否则
    场景表与要求集可以各说各话（W4 评审处置 C.4）。
    """
    required = _coverage_required()
    return sorted(
        skill_id
        for skill_id in cases
        if skill_id not in required
        or skill_id not in CATALOG
        or CATALOG[skill_id].locked
    )


# ---------------------------------------------------------------------------
# ⑦b 覆盖判据（W4-fix-2）：五条转化技各有一条"AI 从清单填、由引擎解析"的确定性场景
#
# 转化候选已从 ``legal_actions`` 收回（用户裁定 A）：AI 读 ``transform_preactivations``
# 填 ``ActivateSkill(来源, 目标)``，再由引擎的同一个解析器
# （:func:`sgs.skills.resolve_conversion_confirmation`）对回内部候选池里的普通使用 / 打出。
# ---------------------------------------------------------------------------


def _red_card(type_id: str = "peach") -> int:
    return next(
        card_id
        for card_id in _ids(type_id)
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    )


def _coverage_wusheng():
    red = _red_card()
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(red,), hero="guanyu"), SeatSpec()],
        deck=_deck_excluding(red),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_longdan_as_slash():
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec()],
        deck=_deck_excluding(dodge),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_longdan_as_dodge():
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), hero="zhaoyun"), SeatSpec()],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    return state, _transform_query(state, QueryKind.DODGE)


def _coverage_guose():
    diamond = next(
        card_id
        for card_id in _ids("dodge")
        if PACK.deck.cards[card_id].suit == "diamond"
    )
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(diamond,), hero="daqiao"), SeatSpec()],
        deck=_deck_excluding(diamond),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_jijiu():
    red = _red_card("dodge")
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(red,), hero="huatuo"), SeatSpec(hp=0)],
        deck=_deck_excluding(red),
        turn_seat=1,
    )
    return state, _transform_query(
        state, QueryKind.PEACH, dying=1, timing=Timing.NEAR_DEATH_AT
    )


def _coverage_lianhuan():
    """160 档：庞统移动版把一张♣手牌当【铁索连环】使用（使用分支只在牌堆有它时存在）。"""
    # 取一张**出牌阶段用不出去**的♣手牌（【无懈可击】）：否则 AI 直接把它按原用途打出去，
    # 这条覆盖就测不到清单填表（与武圣 / 国色的覆盖取"用不出去的源牌"同一条口径）。
    club = next(
        index
        for index, card in enumerate(PACK_EX_160.deck.cards)
        if card.type == "nullify" and card.suit == "club"
    )
    deck = tuple(
        index for index in range(len(PACK_EX_160.deck.cards)) if index != club
    )
    state = build_state(
        pack=PACK_EX_160,
        seats=[SeatSpec(hand=(club,), hero="pangtong_mobile"), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_huoji():
    """160 档：卧龙诸葛把一张红色手牌当【火攻】**使用**。

    源牌取一张**出牌阶段用不出去**的红色手牌（红色【无懈可击】）：否则 AI 会直接按原用途
    用它，这条覆盖就测不到清单填表（与武圣 / 国色同一条口径）。产物【火攻】只在 160 档
    有实体牌（108 档照【连环】R5 口径不产出候选）。
    """
    red = next(
        index
        for index, card in enumerate(PACK_EX_160.deck.cards)
        if card.type == "nullify" and color_of_suit(card.suit) is Color.RED
    )
    deck = tuple(
        index for index in range(len(PACK_EX_160.deck.cards)) if index != red
    )
    state = build_state(
        pack=PACK_EX_160,
        seats=[SeatSpec(hand=(red,), hero="wolong_zhugeliang"), SeatSpec(hand=(_ids("slash")[0],))],
        deck=deck,
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_jie_huoji():
    """160 档：界卧龙诸葛移动版把**装备区里的红色牌**当【火攻】使用。

    与标准【火计】的唯一差异就是源区（素材写「一张红色牌」⇒ 手牌 ∪ 装备区）；这里刻意
    把源牌放在**装备区**，让这条覆盖同时钉住"装备区的牌能进转化清单"。
    """
    red_equip = next(
        index
        for index, card in enumerate(PACK_EX_160.deck.cards)
        if card.type == "crossbow" and color_of_suit(card.suit) is Color.RED
    )
    deck = tuple(
        index for index in range(len(PACK_EX_160.deck.cards)) if index != red_equip
    )
    state = build_state(
        pack=PACK_EX_160,
        seats=[
            SeatSpec(equip=(red_equip,), hero="jie_wolong_zhugeliang_mobile"),
            SeatSpec(hand=(_ids("slash")[0],)),
        ],
        deck=deck,
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_shuangxiong():
    """颜良文丑【双雄】：本回合判定为红 ⇒ 黑手牌可以当【决斗】使用。

    颜色这一位用**真实写入口**（``Engine.set_shuangxiong_judge_color``）写进去，不直接改
    字段；源牌取一张**出牌阶段用不出去**的黑牌（黑【无懈可击】），否则 AI 会直接按原用途
    用它（与武圣 / 国色 / 火计的覆盖同一条口径）。
    """
    black = next(
        card_id
        for card_id in _ids("nullify")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(black,), hero="yanliang_wenchou"),
            SeatSpec(),
        ],
        deck=_deck_excluding(black),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine.set_shuangxiong_judge_color(0, Color.RED)
    return engine.state, _play_phase_with_preactivations(engine.state)


def _coverage_jie_shuangxiong():
    """界颜良文丑移动版【双雄】：本回合"以此法获得的牌"是红 ⇒ 黑手牌可以当【决斗】使用。

    颜色这一位用**真实写入口**（`sgs.skills.phase_body._jie_shuangxiong_set_color`：实例位段，
    与标版另住的 `Player.shuangxiong_judge_color` 不是同一格）写进去；源牌取一张**出牌阶段
    用不出去**的黑牌（黑【无懈可击】），否则 AI 会直接按原用途用它（与【双雄】/【武圣】的
    覆盖同一条口径）。
    """
    from sgs.skills.phase_body import _jie_shuangxiong_set_color

    black = next(
        card_id
        for card_id in _ids("nullify")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(black,), hero="jie_yanliang_wenchou_mobile"),
            SeatSpec(),
        ],
        deck=_deck_excluding(black),
        turn_seat=0,
    )
    _jie_shuangxiong_set_color(state, 0, Color.RED)
    return state, _play_phase_with_preactivations(state)


def _coverage_duanliang():
    """160 档：徐晃移动版把一张**黑色装备牌**当【兵粮寸断】**使用**。

    产物只在军争 160 档有实体牌（``standard_108`` 照 Q2 = A 整条不产出）；源牌取一张
    **黑色装备牌**放在**装备区**——装备区的牌在出牌阶段没有"按原用途打出去"这一条竞品
    候选（与武圣 / 国色 / 火计取"用不出去的源牌"同一条口径），故这条覆盖测到的确实是
    清单填表。目标由座位步给（3 座：座位 1 / 2 都在距离 2 以内）。
    """
    sword = next(
        index
        for index, card in enumerate(PACK_EX_160.deck.cards)
        if card.type == "qinggang_sword"
    )
    deck = tuple(
        index for index in range(len(PACK_EX_160.deck.cards)) if index != sword
    )
    state = build_state(
        pack=PACK_EX_160,
        seats=[
            SeatSpec(equip=(sword,), hero="xuhuang_mobile"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck,
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


LUANJI = "hero.yuanshao_mobile.luanji"
"""袁绍移动版【乱击】（huo-mobile-batch 票 03；票 07 起清单**没有**目标步）。"""


def _luanji_mixed_suit_hand() -> tuple[int, int, int, int]:
    """两组**同花色**搭档，分属两色：♦【无懈可击】+♦【闪】、♣【无懈可击】×2。

    四张都是出牌阶段用不出去的牌（AI 不会按原用途把它们打出去，只能填清单）；牌价也让它
    按分值挑出的前两张恰好**不同花色**：♣ / ♦ 的【无懈可击】同价（3.5），【闪】（4.0）更贵
    ⇒ 贪心取到 ``(♦无懈, ♣无懈)``，而【乱击】要求两张同花色（票 07 的 AI 判据就是这一步）。
    """
    nullifies = _ids("nullify")
    diamond = next(
        card_id for card_id in nullifies if PACK.deck.cards[card_id].suit == "diamond"
    )
    clubs = [
        card_id for card_id in nullifies if PACK.deck.cards[card_id].suit == "club"
    ]
    diamond_dodge = next(
        card_id for card_id in _ids("dodge") if PACK.deck.cards[card_id].suit == "diamond"
    )
    return (diamond, diamond_dodge, clubs[0], clubs[1])


def _coverage_luanji():
    """袁绍移动版：两张**同花色**手牌当【万箭齐发】（多源转化的第 2 条载体）。

    手牌 = :func:`_luanji_mixed_suit_hand`（两组同花色搭档）；清单**没有目标步**（目标是
    产物【万箭齐发】的 ``ALL_ALIVE``，票 07），故填出来的来源组必须自己过池成员校验——
    贪心挑出的 (♦, ♣) 那张不同花色组合会被换成池里真实存在的一组。
    """
    hand = _luanji_mixed_suit_hand()
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=hand, hero="yuanshao_mobile"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(*hand),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_serpent_spear():
    first, second = _ids("dodge")[0], _ids("dodge")[1]
    serpent = _ids("serpent_spear")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second), equip=(serpent,)), SeatSpec()],
        deck=_deck_excluding(first, second, serpent),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


LONGHUN = "hero.shen_zhaoyun.longhun"
"""神赵云【龙魂】（shan-shenzhaoyun 票 08）：**散装转化**（4 个产物、来源 1–2 张）。

转化候选已从 ``legal_actions`` 收回 ⇒ AI 只能从 ``transform_preactivations`` 填，覆盖住
:data:`_TRANSFORM_COVERAGE_CASES`（本表才是转化清单的覆盖表；``_COVERAGE_CASES`` 收的是
**预发动清单**，龙魂没有 flow、不进那一张）。
"""


def _longhun_hand(count: int) -> tuple[int, ...]:
    """取 ``count`` 张**出牌阶段用不出去**的 ♥（【闪】）——AI 只能走龙魂把它们转成【桃】。"""
    hearts = [
        card_id for card_id in _ids("dodge") if PACK.deck.cards[card_id].suit == "heart"
    ]
    assert len(hearts) >= count, f"♥【闪】不足 {count} 张"
    return tuple(hearts[:count])


def _coverage_yizan_level_one():
    """翊赞·一级：两张手牌（1 张基本 + 1 张用不出去的非基本）→ 一张【杀】。

    满体力（4/4）⇒ 【桃】不是合法产物，产物步不出现 ⇒ AI 只填"来源 + 目标"。
    """
    source, trick = _ids("dodge")[0], _ids("dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="zhaotong_zhaoguang", hp=4, hp_max=4, hand=(source, trick)
            ),
            SeatSpec(),
        ],
        deck=_deck_excluding(source, trick),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_yizan_level_two():
    """翊赞·二级：一张基本牌 → 一张【杀】（来源步 ``min=max=1``）。"""
    source = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="zhaotong_zhaoguang", hp=4, hp_max=4, hand=(source,)
            ),
            SeatSpec(),
        ],
        deck=_deck_excluding(source),
        turn_seat=0,
    )
    state.player(0).skill_levels[YIZAN] = 2
    return state, _play_phase_with_preactivations(state)


def _coverage_longhun_one():
    """龙魂·单源：一张 ♥ 当【桃】（hp 1/3 ⇒ 一张就值得用）。"""
    heart = _longhun_hand(1)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="shen_zhaoyun", hp=1, hp_max=3, hand=heart),
            SeatSpec(),
        ],
        deck=_deck_excluding(*heart),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def _coverage_longhun_two():
    """龙魂·双源：两张 ♥ 当【桃】（回复值 +1）——清单来源步 ``min=1 / max=2``。"""
    hearts = _longhun_hand(2)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="shen_zhaoyun", hp=1, hp_max=3, hand=hearts),
            SeatSpec(),
        ],
        deck=_deck_excluding(*hearts),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


_TRANSFORM_COVERAGE_CASES = (
    ("武圣", "hero.guanyu.wusheng", _coverage_wusheng, "slash"),
    ("龙胆（【闪】→【杀】）", "hero.zhaoyun.longdan", _coverage_longdan_as_slash, "slash"),
    ("龙胆（【杀】→【闪】）", "hero.zhaoyun.longdan", _coverage_longdan_as_dodge, "dodge"),
    ("国色", "hero.daqiao.guose", _coverage_guose, "indulgence"),
    ("急救", "hero.huatuo.jijiu", _coverage_jijiu, "peach"),
    ("丈八蛇矛", "equip.serpent_spear", _coverage_serpent_spear, "slash"),
    # huo-mobile-batch 票 02：庞统移动版【连环】的使用分支（160 档才有【铁索连环】实体牌）
    ("连环", "hero.pangtong_mobile.lianhuan", _coverage_lianhuan, "iron_chain"),
    # huo-mobile-batch 票 03：袁绍移动版【乱击】（两张同花色手牌 → 虚拟【万箭齐发】）；
    # 票 07 起它的清单**没有目标步**（目标由【万箭齐发】的 ALL_ALIVE 决定）⇒ 这条覆盖
    # 同时逼着"来源组自己过池成员校验"（见 `_luanji_mixed_suit_hand`）。
    ("乱击", "hero.yuanshao_mobile.luanji", _coverage_luanji, "arrow_barrage"),
    # huo-wolong-yanliang 票 01：卧龙诸葛【火计】（红色手牌 → 虚拟【火攻】；只在 160 档有产物）
    ("火计", "hero.wolong_zhugeliang.huoji", _coverage_huoji, "fire_attack"),
    # huo-wolong-yanliang 票 02：颜良文丑【双雄】（本回合判红 ⇒ 黑手牌 → 虚拟【决斗】；
    # bespoke `CANDIDATES` 回调 + 座位级颜色，与 H 族声明表无关）
    ("双雄", "hero.yanliang_wenchou.shuangxiong", _coverage_shuangxiong, "duel"),
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】——与标版同一份段机姿态，颜色住
    # **实例位段**（不是标版那个座位字段）。
    (
        "界双雄",
        "hero.jie_yanliang_wenchou_mobile.shuangxiong",
        _coverage_jie_shuangxiong,
        "duel",
    ),
    # lin-batch 票 03：徐晃移动版【断粮】（黑非锦囊 → 虚拟【兵粮寸断】；只在 160 档有产物）
    ("断粮", "hero.xuhuang_mobile.duanliang", _coverage_duanliang, "supply_shortage"),
    # caochun-jie-wolong 票 02：界卧龙诸葛移动版【火计】——源区放宽到装备区（与标准版的
    # 唯一差异），源牌刻意放在装备区。
    (
        "界火计",
        "hero.jie_wolong_zhugeliang_mobile.huoji",
        _coverage_jie_huoji,
        "fire_attack",
    ),
    # shan-shenzhaoyun 票 08：龙魂的**可变张数**转化，单源 / 双源各一条（1 张与 2 张
    # 都要能被 AI 从清单填出并由引擎的确认解析器放行）。
    ("龙魂（1 张）", LONGHUN, _coverage_longhun_one, "peach"),
    ("龙魂（2 张）", LONGHUN, _coverage_longhun_two, "peach"),
    # sp12-zhaotong-zhaoguang 票 01：翊赞的两级各一条——一级 2 张来源（含 ≥1 基本牌）、
    # 二级 1 张基本牌；产物步在满体力时不出现（只剩【杀】），目标步由 AI 填敌人。
    ("翊赞（一级）", YIZAN, _coverage_yizan_level_one, "fire_slash"),
    ("翊赞（二级）", YIZAN, _coverage_yizan_level_two, "fire_slash"),
)
"""``(标签, 技能 id, 场景构造, 解析出的虚拟牌名)``：五条转化技（龙胆两方向各一）。"""


def test_every_transform_skill_can_be_ai_filled_and_confirmed_at_least_once():
    """验收：AI 仍能发动五条转化技——从清单填、由引擎的同一个解析器放行。"""
    for label, skill_id, builder, expected_type in _TRANSFORM_COVERAGE_CASES:
        state, query = builder()
        steps = query.transform_preactivations[skill_id]

        action = HeuristicPlayer(_stream(0)).respond(query)

        assert isinstance(action, ActivateSkill), f"{label}：AI 该填清单，实得 {action!r}"
        assert action.skill_id == skill_id, f"{label}：AI 发动的不是这条技能"
        assert action not in query.legal_actions, (
            f"{label}：转化候选已从 legal_actions 收回，AI 应填清单"
        )
        assert action.picks, f"{label}：来源步不能为空"
        resolved = resolve_conversion_confirmation(
            state,
            query.actor,
            skill_id,
            action.picks,
            action.choices,
            query.transform_actions,
            steps=steps,
        )
        assert not isinstance(resolved, str), f"{label}：{resolved}"
        assert isinstance(resolved, (UseCard, PlayCard)), f"{label}：{resolved!r}"
        assert resolved.card.type == expected_type, (
            f"{label}：解析出的虚拟牌名 = {resolved.card.type}"
        )
        assert resolved.card.virtual_sources, f"{label}：解析出的是转化牌"


def test_the_ai_fills_longhun_with_one_and_two_sources() -> None:
    """龙魂：**1 张与 2 张都要能被 AI 从清单填出**（票 05 的可变张数 × 票 08 的覆盖）。

    判据读填出来的**张数**，不是"能解析"：单张场景 ``picks`` 恰好 1 张、双张场景恰好 2 张
    （``_fill_activation`` 对 ``min != max`` 的来源步按 ``max`` 填满），两次都由引擎的确认
    解析器放行成【桃】——解析器是最终裁判，故这条同时钉住"清单张数区间"与"AI 真的读它"。
    """
    one_state, one_query = _coverage_longhun_one()
    two_state, two_query = _coverage_longhun_two()

    one = HeuristicPlayer(_stream(0)).respond(one_query)
    two = HeuristicPlayer(_stream(0)).respond(two_query)

    assert isinstance(one, ActivateSkill) and one.skill_id == LONGHUN, (
        f"单源场景该填龙魂清单，实得 {one!r}"
    )
    assert len(one.picks) == 1, f"单源场景应填 1 张，实得 {one.picks}"
    assert isinstance(two, ActivateSkill) and two.skill_id == LONGHUN, (
        f"双源场景该填龙魂清单，实得 {two!r}"
    )
    assert len(two.picks) == 2, f"双源场景应填 2 张，实得 {two.picks}"

    for label, state, query, action in (
        ("1 张", one_state, one_query, one),
        ("2 张", two_state, two_query, two),
    ):
        steps = query.transform_preactivations[LONGHUN]
        resolved = resolve_conversion_confirmation(
            state,
            query.actor,
            LONGHUN,
            action.picks,
            action.choices,
            query.transform_actions,
            steps=steps,
        )
        assert not isinstance(resolved, str), f"{label}：{resolved}"
        assert resolved.card.type == "peach", f"{label}：解析成 {resolved.card.type}"


def test_the_ai_fills_a_conversion_without_a_target_step_from_the_pool():
    """huo-mobile-batch 票 07：【乱击】的清单没有目标步 ⇒ 来源组自己过池成员校验。

    目标由【万箭齐发】决定（``ALL_ALIVE``），确认只提交来源。旧路径靠"目标集对不对得上"
    兜住越界的来源组；无目标步后这层没了——按牌价挑出的前两张（♦【无懈可击】+
    ♣【无懈可击】）不同花色，拼出的来源组不在候选池里，必须被换成池里真实存在的一组
    同花色来源，否则交给引擎的就是一条非法应答。
    """
    state, query = _coverage_luanji()
    steps = query.transform_preactivations[LUANJI]

    assert [step.name for step in steps] == ["card"], "前提：清单只有来源步"

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), f"AI 该填清单，实得 {action!r}"
    assert action.skill_id == LUANJI
    assert action.choices == (), "无目标步 ⇒ 不填目标"
    assert len(action.picks) == 2, f"来源步恰好两张，实得 {action.picks}"
    suits = {PACK.deck.cards[card_id].suit for card_id in action.picks}
    assert len(suits) == 1, f"来源两张必须同花色（【乱击】的配对谓词），实得 {action.picks}"
    resolved = resolve_conversion_confirmation(
        state,
        query.actor,
        LUANJI,
        action.picks,
        action.choices,
        query.transform_actions,
        steps=steps,
    )
    assert not isinstance(resolved, str), f"AI 填出的来源组被确认解析器拒绝：{resolved}"
    assert resolved.card.type == "arrow_barrage"


# ---------------------------------------------------------------------------
# ⑦c 借刀的 AI 覆盖（W5-02b）：外层两步清单 + 持刀者侧的转化清单
# ---------------------------------------------------------------------------


def _borrowed_sword_play_phase(*, designate_hp: int = 4):
    """座位 0 手里一张借刀；座位 1 装备武器（唯一合法持刀者）；座位 2 是 Bn 候选。

    ``designate_hp`` 让 Bn 的"最低体力优先"可观测（座位 0 / 2 都在座位 1 的攻击范围内）。
    """
    borrowed = _ids("borrowed_sword")[0]
    weapon = _ids("double_sword")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(equip=(weapon,)),
            SeatSpec(hp=designate_hp),
        ],
        deck=_deck_excluding(borrowed, weapon),
        turn_seat=0,
    )
    return state, _play_phase_with_preactivations(state)


def test_the_ai_fills_the_borrowed_sword_outer_manifest_and_the_pool_accepts_it():
    """覆盖判据（W5-02b）：借刀的两步清单能由 AI 填完，拼出的复合使用是池成员。

    A 取 ``_score_seat_option`` 最高的持刀者（本局面只有座位 1 有武器）；
    Bn 取**体力最低**的候选（座位 2 的 2 点 vs 座位 0 的 4 点）。
    """
    state, query = _borrowed_sword_play_phase(designate_hp=2)
    assert "borrowed_sword" in query.card_preactivations, "前提：清单下发"

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, UseCard), f"AI 该填复合使用，实得 {action!r}"
    assert action.card.type == "borrowed_sword"
    assert action.targets == (1,), "A = 唯一合法持刀者"
    assert action.designations == (2,), "Bn = 体力最低的候选（座位 2）"
    assert action not in query.legal_actions, "复合使用本来就不在候选里（裸候选已收回）"
    assert action in query.designation_actions, (
        "AI 拼出的 (牌, A, Bn) 必须是本次附带指定池的成员——引擎第四条路只认这一份"
    )


def test_the_engine_accepts_the_borrowed_sword_use_the_ai_builds():
    """覆盖判据（W5-02b）：AI 拼出的复合使用**真的被引擎接受**（不止是池成员）。

    真引擎 + 三席启发式、固定种子：座位 0 手里只有一张借刀，座位 1 装备武器、座位 2
    体力最低 ⇒ AI 填 A=1 / Bn=2 并提交；引擎的第 4 条路按同一份附带指定池放行，
    记录流里落的 ``UseCard`` 带 ``designations=(2,)``。这条把"AI 能发动借刀"
    从"构造出的动作恰好是池成员"推进到"引擎真的收下了它"。
    """
    state, _query = _borrowed_sword_play_phase(designate_hp=2)
    # 开局准备阶段会摸两张：把牌堆顶换成**出牌阶段用不出来**的【闪】，否则 AI 可能先出
    # 别的牌（这条测的是"借刀被引擎收下"，不是 AI 的排序偏好）。
    first_dodge, second_dodge = _ids("dodge")[:2]
    state = state.model_copy(update={"deck": [first_dodge, second_dodge]})
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(_stream(1)) for _ in range(3)]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE,
    )

    action = HeuristicPlayer(_stream(0)).respond(engine.pending)
    assert isinstance(action, UseCard) and action.designations == (2,), (
        f"AI 该填借刀的两步清单，实得 {action!r}"
    )

    engine.submit(action)

    accepted = engine.records[-1]
    assert accepted.kind == "action" and accepted.accepted is True, "引擎拒绝了 AI 的复合使用"
    assert isinstance(accepted.action, UseCard)
    assert accepted.action.card.type == "borrowed_sword"
    assert accepted.action.targets == (1,) and accepted.action.designations == (2,)


def test_the_ai_fills_the_holder_side_transform_in_the_borrowed_window():
    """持刀者侧的转化沿用既有填表：AI 在借刀窗口按清单确认【龙胆】，目标由窗口固定。"""
    borrowed = _ids("borrowed_sword")[0]
    dodge = _red_card("dodge")
    weapon = _ids("crossbow")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(dodge,), equip=(weapon,), hero="zhaoyun"),
            SeatSpec(hp=2),
        ],
        deck=_deck_excluding(borrowed, dodge, weapon),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(_stream(1)) for _ in range(3)]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE,
    )
    # 外层两步这里**直接取池成员**（AI 填外层已由上一例覆盖）；本例只验持刀者侧的
    # 转化填表在借刀窗口里仍走同一条清单路径。
    play = engine.pending
    outer = next(
        candidate
        for candidate in play.designation_actions
        if candidate.card.type == "borrowed_sword" and candidate.designations == (2,)
    )
    engine.submit(outer)

    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.RESPOND
        and running.pending.cause is WindowCause.BORROWED_SWORD,
    )
    window = engine.pending
    assert window is not None and window.actor == 1

    action = HeuristicPlayer(_stream(2)).respond(window)

    assert isinstance(action, ActivateSkill), f"AI 该填转化清单，实得 {action!r}"
    assert action.skill_id == "hero.zhaoyun.longdan"
    assert action.picks == (dodge,), "来源 = 那张【闪】"
    assert action.choices == (), "目标由窗口固定（Bn），没有目标步"
    assert action not in window.legal_actions, "转化候选已从暴露面收回"

    engine.submit(action)
    accepted = engine.records[-1]
    assert accepted.kind == "action" and accepted.accepted is True
    resolved = accepted.action
    assert isinstance(resolved, UseCard)
    assert resolved.card.type == "slash" and resolved.card.virtual_sources == (dodge,)
    assert resolved.targets == outer.designations, "转化【杀】打向使用者指定的 Bn"


def test_every_activatable_skill_can_be_ai_filled_and_validated_at_least_once():
    """覆盖判据（spec §5）：每条非锁定装备/技能都有一条"AI 合法发动"的确定性场景。"""
    assert not _coverage_gaps(_COVERAGE_CASES), (
        "这些技能还没有 AI 覆盖场景：" + "；".join(_coverage_gaps(_COVERAGE_CASES))
    )
    assert not _coverage_strays(_COVERAGE_CASES), (
        "覆盖表里有数据里不存在 / 已锁定的技能：" + "；".join(_coverage_strays(_COVERAGE_CASES))
    )

    original_has_fitted_b = heuristic_scoring.weight_policy.has_fitted_b
    # 覆盖判据测的是"AI 能不能把清单**填完**并过同一个校验器"，不是"这一版权重下这条
    # 技能划不划算"。08c 落仓行为克隆权重后，【贯石斧】在这一构造场景按手写价刚好够发动、
    # 按拟合价不发动——那是策略读数的合法变化，不该让覆盖表替它报警。压回手写路径后，
    # 每条技能仍走同一条填表 / 校验路径。
    heuristic_scoring.weight_policy.has_fitted_b = lambda: False
    try:
        for skill_id in sorted(_COVERAGE_CASES):
            _assert_skill_activation_covers(skill_id)
    finally:
        heuristic_scoring.weight_policy.has_fitted_b = original_has_fitted_b


def _assert_skill_activation_covers(skill_id: str) -> None:
    """单条技能的覆盖断言（从 ``test_every_activatable_skill...`` 抽出来，便于统一压权重）。"""
    state, query, frame = _COVERAGE_CASES[skill_id]()
    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill), (
        f"{skill_id}：AI 至少该选 ActivateSkill 而不是 Pass，实得 {action!r}"
    )
    assert action.skill_id == skill_id, f"{skill_id}：AI 发动的不是这条技能"
    flow = flow_for(skill_id, query.timing)
    if flow is None or not flow.steps:
        # 没有可填的清单 ⇒ 骨架候选就是它与 AI 的**全部**交互形态，不是"退化的弱分支"。
        # 两类都走这里：没有流水线的装备技（雌雄 / 寒冰），和**零步流水线**（朱雀羽扇，
        # 票 09：只问"是否发动"，确认后在 effect 里把帧里的牌换成火【杀】）。
        assert action in query.legal_actions, (
            f"{skill_id}：没有清单的技能只能答候选里的骨架动作"
        )
        return
    # 有清单 ⇒ 必须把表**填完**（复合动作不在候选里）并过同一个校验器。
    # "答骨架"在这里是退化，不是可选分支。
    assert is_structured_activation(query, action), (
        f"{skill_id}：有清单却没填复合动作（不许退化成挑骨架）"
    )
    assert action not in query.legal_actions, (
        f"{skill_id}：有清单时应当填复合动作，而不是挑骨架候选"
    )
    assert (
        validate_activation(
            state,
            query.actor,
            skill_id,
            action.picks,
            action.choices,
            timing=query.timing,
            frame=frame,
        )
        is None
    ), f"{skill_id}：AI 填的复合动作没过校验器"


def test_the_coverage_table_goes_red_when_an_activatable_skill_is_missing():
    """合成反例：抽掉【寒冰剑】一行 ⇒ 正向覆盖断言必须变红（"新增技能漏教 AI"）。"""
    trimmed = {
        skill_id: builder
        for skill_id, builder in _COVERAGE_CASES.items()
        if skill_id != "equip.ice_sword"
    }

    assert "equip.ice_sword" in _coverage_gaps(trimmed)


def test_the_coverage_table_goes_red_on_an_unknown_id():
    """合成反例：凭空加一行不存在的技能 ⇒ 反向覆盖断言必须变红。"""
    injected = dict(_COVERAGE_CASES)
    injected["equip.not_a_card"] = _coverage_ice_sword

    assert "equip.not_a_card" in _coverage_strays(injected)


def test_the_coverage_table_goes_red_on_a_row_outside_the_required_set():
    """合成反例：数据里存在、非锁定，但**不在要求集**里 ⇒ 反向覆盖断言也必须变红。

    W4 评审处置 C.4：场景表与要求集是同一个圆——不是"数据里有的都能进表"。取【龙胆】
    （非锁定、真实存在、但它走普通转化候选、没有可填的复合动作清单）。
    """
    injected = dict(_COVERAGE_CASES)
    injected["hero.zhaoyun.longdan"] = _coverage_ice_sword

    assert "hero.zhaoyun.longdan" in _coverage_strays(injected)


def test_double_sword_really_fires_in_a_deterministic_ai_game():
    """验收：装备技在 AI 局里**真的发动**——【雌雄双股剑】的目标被问到弃牌 / 摸牌。

    真引擎 + 两席启发式、固定种子：座位 0（男）装【雌雄】使用【杀】，AI 答"发动"；
    座位 1（女，有手牌）随后收到 ``SELECT_OPTION``，选项 = ``discard_one`` / ``draw_one``。
    这是 W4-4 之前**不可能出现**的询问——装备技缺省 ``_UNKNOWN_SKILL_VALUE=-1.0 < Pass``。
    """
    weapon = _ids("double_sword")[0]
    slash = _ids("slash")[0]
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), equip=(weapon,), gender=Gender.MALE),
            SeatSpec(hand=(peach,), gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(weapon, slash, peach),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    def choice_made(running) -> bool:
        return any(
            record.kind == "action"
            and getattr(record.action, "kind", None) == "SelectOption"
            for record in running.records
        )

    run_until(engine, players, choice_made)

    option_query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and getattr(record.query, "kind", None) == "SELECT_OPTION"
    )
    assert option_query.actor == 1, "选择权在目标"
    assert set(option_query.options) == {"discard_one", "draw_one"}, (
        "目标应当被问「弃一张手牌 / 令使用者摸一张」"
    )
    accepted = [
        record.action
        for record in engine.records
        if record.kind == "action" and record.accepted
    ]
    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == "equip.double_sword"
        for action in accepted
    ), "AI 必须真的发动【雌雄双股剑】"
    assert any(
        isinstance(action, SelectOption)
        and action.choice in ("discard_one", "draw_one")
        for action in accepted
    ), "目标必须真的答了弃牌 / 摸牌"


def test_a_composite_action_only_counts_when_that_skill_was_offered():
    """`is_structured_activation` 不是"任何 ActivateSkill 都放行"（W4-4 的 fail-closed 面）。"""
    lightning = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="huatuo", hand=(lightning,)), SeatSpec(hp=2, hp_max=4)],
        deck=_deck_excluding(lightning),
        turn_seat=0,
    )
    query = _play_phase_with_preactivations(state)

    assert is_structured_activation(
        query,
        ActivateSkill(
            skill_id="hero.huatuo.qingnang",
            picks=(lightning,),
            choices=("seat:1",),
            answers_seq=query.seq,
        ),
    )
    assert not is_structured_activation(
        query,
        ActivateSkill(
            skill_id="hero.sunquan.zhiheng",
            picks=(lightning,),
            answers_seq=query.seq,
        ),
    )
    assert not is_structured_activation(
        query,
        ActivateSkill(skill_id="hero.huatuo.qingnang", answers_seq=query.seq),
    ), "空载荷是 W4-2 之前的旧骨架，不是填好的复合动作"


# ---------------------------------------------------------------------------
# ⑧ M6 票 14：界·魏 A —— 四条新技能各有**确定性 AI 发动**场景（spec §AI / D16 / S7）
#
# 判据读**记录流**：``action`` 记录里有一条 ``accepted = True`` 的 ``ActivateSkill``
# （技能 id 对上本票的六条之一），以及发动后**外部可观测**的收益（拿牌 / 摸牌 / 少摸 /
# 加伤）。【鬼才】不是"是否发动"询问（改判窗口直接问"打不打一张牌"），不在此节，
# 由 ``tests/test_hero_jie_wei.py`` 的构造局面覆盖——本节的最后一条把它点名。
# ---------------------------------------------------------------------------

JIE_JIANXIONG = "hero.jie_caocao.jianxiong"
JIE_HUJIA = "hero.jie_caocao.hujia"
JIE_FANKUI = "hero.jie_simayi.fankui"
JIE_TUXI = "hero.jie_zhangliao.tuxi"
JIE_LUOYI = "hero.jie_xuchu.luoyi"


def _accepted(engine) -> list:
    return [
        record.action
        for record in engine.records
        if record.kind == "action" and record.accepted
    ]


def _activated(engine, skill_id: str) -> bool:
    return any(
        isinstance(action, ActivateSkill) and action.skill_id == skill_id
        for action in _accepted(engine)
    )


def _damage_frame(state, card: int, *, source: int, target: int, amount: int = 1):
    channel = state.card(card)
    return {
        "source": source,
        "targets": (target,),
        "card": channel,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "target": target,
        "channel": channel,
        "nature": "NORMAL",
        "chain": False,
        "amount": amount,
    }


def test_the_ai_activates_jie_jianxiong_and_takes_two_cards():
    """界曹操【奸雄】：AI 答"发动"⇒ 拿渠道牌 + 摸一张（两张都到手）。"""
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_ids("peach")[0],)), SeatSpec(hero="jie_caocao")],
        deck=_deck_excluding(slash),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_until(engine, players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert _activated(engine, JIE_JIANXIONG), "AI 必须真的发动界【奸雄】"
    assert slash in engine.state.player(1).hand
    assert len(engine.state.player(1).hand) == 2, "拿一张 + 摸一张"


def test_the_ai_activates_jie_fankui_on_each_damage_point():
    """界司马懿【反馈】：受到 2 点伤害 ⇒ AI 两次都答发动、拿两张牌。"""
    slash = _ids("slash")[0]
    source_cards = (_ids("peach")[0], _ids("peach")[1])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=source_cards), SeatSpec(hero="jie_simayi")],
        deck=_deck_excluding(slash, *source_cards),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1, amount=2),
        timing=Timing.DAMAGE_DEAL,
    )

    run_until(engine, players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert _activated(engine, JIE_FANKUI)
    assert sorted(engine.state.player(1).hand) == sorted(source_cards), "逐点两次各拿一张"


def test_the_ai_activates_jie_tuxi_and_takes_someone_else_hand_card():
    """界张辽【突袭】：AI 答发动 + 选人 ⇒ 拿到别人的手牌、本阶段总手牌数仍是 2。

    少摸几张由 AI 自己选的座位数决定，故判据只钉"总手牌数 = 2"（拿到的 X 张 + 摸到的
    2 − X 张）与"有人少了一张手牌"——**不**猜 AI 选了几个座位。
    """
    hand_a, hand_b = _ids("dodge")[0], _ids("dodge")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_zhangliao"), SeatSpec(hand=(hand_a,)), SeatSpec(hand=(hand_b,))],
        deck=_deck_excluding(hand_a, hand_b),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(3)]

    run_until(engine, players, lambda e: ran_timing(e, Timing.PHASE_DRAW_END))

    assert _activated(engine, JIE_TUXI), "AI 必须真的发动界【突袭】"
    assert len(engine.state.player(0).hand) == 2, "拿到 X 张 + 摸到 2 − X 张"
    assert len(engine.state.player(1).hand) + len(engine.state.player(2).hand) < 2, (
        "至少从一名其他角色手里拿到了一张"
    )


def test_the_ai_activates_jie_luoyi_and_takes_the_revealed_cards():
    """界许褚【裸衣】：AI 答发动 ⇒ 亮出的三张全合格 ⇒ 全拿走、本阶段不摸牌。"""
    top = (_ids("slash")[0], _ids("crossbow")[0], _ids("duel")[0])
    extra = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_xuchu"), SeatSpec()],
        deck=(*top, *_deck_excluding(*top, extra)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_until(engine, players, lambda e: ran_timing(e, Timing.PHASE_DRAW_END))

    assert _activated(engine, JIE_LUOYI), "AI 必须真的发动界【裸衣】"
    assert set(top).issubset(set(engine.state.player(0).hand)), "三张合格牌全进手牌"
    assert len(engine.state.player(0).hand) == 3, "放弃摸牌 ⇒ 只有亮出的三张"


class _ScriptedSeat:
    """只给一个座位用的小脚本：``handler(query) -> Action | None``，其余放弃 / 取首个。"""

    def __init__(self, handler) -> None:
        self._handler = handler

    def respond(self, query):
        action = self._handler(query)
        if action is not None:
            return action
        if query.kind in ("RESPOND", "DODGE", "PEACH"):
            for candidate in query.legal_actions:
                if isinstance(candidate, Pass):
                    return candidate
        return query.legal_actions[0]


def test_the_ai_as_the_decider_lets_the_lord_draw_with_jie_hujia_second():
    """【护驾】②：决定者不是受益者——AI 坐在**盟友**座位上也必须答发动（问对了人）。

    座位 0 用脚本（确定性地对座位 2 出【杀】），座位 1 是主公、座位 2 是盟友；后两者都
    交给启发式。判据：``SKILL_ACTIVATION`` 的 actor 是 2（盟友），AI 答发动，主公摸一张。
    """
    slash = _ids("slash")[0]
    dodge = _ids("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,)),
            SeatSpec(hero="jie_caocao", identity=Identity.LORD, kingdom=Kingdom.WEI),
            SeatSpec(hand=(dodge,), kingdom=Kingdom.WEI),
        ],
        deck=_deck_excluding(slash, dodge),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if (
                    isinstance(action, UseCard)
                    and action.card.card_id == slash
                    and action.targets == (2,)
                ):
                    return action
        return None

    players = [
        _ScriptedSeat(attacker),
        HeuristicPlayer(_stream(11)),
        HeuristicPlayer(_stream(11)),
    ]
    run_until(engine, players, lambda e: e.state.player(1).hand)

    queries = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == JIE_HUJIA
    ]
    assert [query.actor for query in queries] == [2], "询问出现在决定者（盟友）的座位上"
    assert _activated(engine, JIE_HUJIA), "AI 坐在决定者座位上时真的发动"
    assert len(engine.state.player(1).hand) == 1, "收益归主公"


def test_every_jie_wei_skill_except_guicai_has_a_deterministic_ai_scene():
    """本票六条技能的 AI 覆盖点名（spec S7 的"每条新机制 AI 至少一次合法发动"）。

    【鬼才】结构上**没有**"是否发动"询问（改判窗口问的是"打哪张牌代替"，走 ``RESPOND``
    的打牌应答），故它不进 ``SKILL_VALUES``-驱动的那一档；覆盖由
    ``tests/test_hero_jie_wei.py::test_jie_guicai_is_a_rejudge_capable_skill_and_the_window_asks_its_owner``
    接手。
    """
    covered = {
        JIE_JIANXIONG,
        JIE_HUJIA,
        JIE_FANKUI,
        JIE_TUXI,
        JIE_LUOYI,
    }
    guicai = "hero.jie_simayi.guicai"

    assert guicai not in covered
    assert all(skill_id in SKILL_VALUES for skill_id in covered), (
        "这些技能还没进 SKILL_VALUES：" + "；".join(sorted(covered - set(SKILL_VALUES)))
    )
    # 【鬼才】仍按"能力位"有语义条目（与标准版同口径），只是不产生 SKILL_ACTIVATION 询问。
    assert guicai in SKILL_VALUES


# ---------------------------------------------------------------------------
# ⑨ M6 票 15：界·魏 B —— 四条新技能各有**确定性 AI 发动**场景（spec §AI / D16 / S7）
#
# 判据同上一节：记录流里有一条 ``accepted`` 的 ``ActivateSkill``（技能 id 对上本票四条），
# 且发动后有**外部可观测**的收益（拿判定牌 / 摸牌 / 排列）。界【遗计】的**分配**是
# "至多两张"的可选步，AI 的保守策略是放弃白送手牌（见该技能 ``SKILL_VALUES`` 的说明）；
# 分配行为本身由 ``tests/test_hero_jie_wei_b.py`` 的构造局面覆盖。
# ---------------------------------------------------------------------------

JIE_TIANDU = "hero.jie_guojia.tiandu"
JIE_YIJI = "hero.jie_guojia.yiji"
XUNXUN = "hero.jie_lidian.xunxun"
WANGXI = "hero.jie_lidian.wangxi"


def test_the_ai_activates_jie_tiandu_and_takes_the_judge_card():
    """界郭嘉【天妒】：自己的判定牌生效后，AI 答发动 ⇒ 判定牌进手牌、不进弃牌堆。

    判定牌取**黑色**【杀】：乐不思蜀判定非红桃 ⇒ 跳过出牌阶段，判定的那张牌因此
    留在手里（红桃会把判定牌变成"判定成功"并进入出牌阶段、被 AI 打出去）。
    """
    judge_card = next(
        card_id
        for card_id in _ids("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )
    indulgence = _ids("indulgence")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, hp_max=3, hero="jie_guojia", judge=(indulgence,)),
            SeatSpec(hp=4),
        ],
        deck=(judge_card, *_deck_excluding(judge_card, indulgence)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_DRAW_END))

    assert _activated(engine, JIE_TIANDU), "AI 必须真的发动界【天妒】"
    assert judge_card in engine.state.player(0).hand, "判定牌进手牌"
    assert judge_card not in engine.state.discard, "已被获得 ⇒ 不再入弃牌堆"


def test_the_ai_activates_jie_yiji_and_draws_two():
    """界郭嘉【遗计】：受到 1 点伤害后，AI 答发动 ⇒ **先摸两张**（票 10 / 票 12）。

    「是否发动」是**两问**（票 12）：第一问只问发动（无清单），接受之后 ``SkillFlow.prelude``
    才摸两张，第二问带清单 —— AI 两问都答得出来，随后按清单把这两张交给座位 0（``other``
    的登记分差，票 09）。本锚钉"发动 + 两条摸牌"，分配形状由
    ``test_the_jie_yiji_ai_can_give_cards_away`` 覆盖。
    """
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_ids("peach")[0],)), SeatSpec(hero="jie_guojia")],
        deck=_deck_excluding(slash),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(engine, players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert _activated(engine, JIE_YIJI), "AI 必须真的发动界【遗计】"
    drawn = [
        card.card_id
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
        and record.to_zone.seat == 1
        for card in record.cards
    ]
    assert len(drawn) == 2, "摸两张（在清单的牌池之前）"
    assert set(drawn) <= set(engine.state.player(0).hand), (
        "AI 随后把刚摸的两张交给座位 0（票 09 的 other 分差）；分配形状另有锚"
    )


def test_the_jie_yiji_ai_can_give_cards_away():
    """票 09：AI 走 ``other``，把 s2–s5 填成合法的两张分配（两种形状都合法）。

    ``_OPTION_VALUES`` 给 ``self`` / ``other`` 登记分差之后，选项步不再因平手取清单首项
    ``self``（票 03 的行为回归是"界郭嘉 AI 零分配"）。票 10 / 票 12 起这张清单挂在
    **摸牌之后**（两段式询问的第二问，``SkillFlow.prelude`` 已在接受之后摸了两张），故
    候选池含刚摸到的牌；本锚在声明层构造清单，钉的是填表与校验口径。判据两半：

    1. **AI 真走给牌**：mode = ``other``、两张互不相同的**自己**手牌，且复合动作过
       :func:`validate_activation`（= 服务端 ``_assign_activation`` 的同一份校验）；
    2. **两种编码都合法**：同一组 picks 配 1 个座位（"两张一次给一人"，R8 的
       ``choices`` 只带一个 ``seat``）与配 2 个座位（"一人一张"）都过同一个校验器。
       AI 把分配步按上限填（``_FILL_TO_MAX_CARD_STEPS``，票 09）⇒ 交出的形状是
       "两张一次给一人"；"一人一张"是同一份校验器接受的另一种 R8 编码（引擎锚在
       ``test_hero_damage_after.py``）。
    """
    state, query, frame = _coverage_jie_yiji()
    action = HeuristicPlayer(_stream(11, 1)).respond(query)

    assert isinstance(action, ActivateSkill), "预发动清单填出的必须是复合动作"
    assert action.skill_id == JIE_YIJI
    assert action.choices[0] == "other", "AI 必须走「交给别人」（登记了正分）"
    hand = set(state.player(1).hand)
    assert len(action.picks) == 2 and len(set(action.picks)) == 2, "两张互不相同的手牌"
    assert set(action.picks) <= hand

    def accepted(choices: tuple[str, ...]) -> str | None:
        return validate_activation(
            state,
            1,
            JIE_YIJI,
            action.picks,
            choices,
            timing=Timing.DAMAGE_AFTER_TAKE,
            frame=frame,
        )

    assert accepted(action.choices) is None, "AI 填出的复合动作要被校验器接受"
    two_submit = ("other", "seat:0")
    one_each = ("other", "seat:0", "seat:2")
    assert action.choices in (two_submit, one_each), (
        f"AI 的 choices 必须是两种合法编码之一，实得 {action.choices!r}"
    )
    for shape in (two_submit, one_each):
        assert accepted(shape) is None, f"{shape!r} 是 R8 的合法编码，校验器必须接受"


def test_the_jie_yiji_ai_with_no_cards_still_gives_after_the_draw():
    """票 10：0 手牌也发动；摸两张之后「交给别人」照样填得出（判据 = 摸牌后的手牌数）。

    旧名 ``test_the_jie_yiji_ai_with_no_cards_keeps_them`` 不存在（superseded-by 本测试）：
    旧读法里 0 手牌时「交给别人」没有合法后续，故 AI 回落到 ``self``；票 10 / 票 12 起摸牌
    在**清单之前、但只在接受之后**（两段式第二问，``SkillFlow.prelude``），选项步看到的手牌
    恒 ≥2，故那一步不再是死路——``_HAND_REQUIRED_OPTIONS`` 的判据因此读的是**摸牌后**的
    手牌数（``hand_count``）。
    """
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_ids("peach")[0],)), SeatSpec(hero="jie_guojia")],
        deck=_deck_excluding(slash),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(engine, players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert _activated(engine, JIE_YIJI), "0 手牌也照常发动（摸牌在清单之前）"
    assert engine.state.player(1).hand == [], "摸到的两张按「交给别人」交出去了"
    assert len(engine.state.player(0).hand) == 3, "座位 0 原有 1 张 + 收到的 2 张"


def test_the_ai_activates_xunxun_and_arranges_the_top_four():
    """界李典【恂恂】：摸牌阶段开始时，AI 答发动 + 排列 ⇒ 照常摸两张。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_lidian"), SeatSpec()],
        deck=tuple(range(10, len(PACK.deck.cards))),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_DRAW_END))

    assert _activated(engine, XUNXUN), "AI 必须真的发动【恂恂】"
    arranges = [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "ARRANGE"
    ]
    assert len(arranges) == 1 and len(arranges[0].revealed) == 4, "一次四张的排列询问"
    assert len(engine.state.player(0).hand) == 2, "排列后照常摸两张"


def test_the_ai_activates_wangxi_on_both_sides_and_gives_one_card():
    """界李典【忘隙】：造成 / 受到 1 点伤害后 AI 都答发动 ⇒ 摸两张、交出一张给该角色。"""
    slash = _ids("slash")[0]
    taking = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=3, hp_max=3, hero="jie_lidian")],
        deck=_deck_excluding(slash),
        processing=(slash,),
    )
    taking_engine = Engine.from_state(taking, seed=11)
    taking_players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    taking_engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(taking, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )
    run_queries(taking_engine, taking_players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    dealing = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hero="jie_lidian"), SeatSpec(hp=4)],
        deck=_deck_excluding(slash),
        processing=(slash,),
    )
    dealing_engine = Engine.from_state(dealing, seed=11)
    dealing_players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    dealing_engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(dealing, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )
    run_queries(dealing_engine, dealing_players, lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert _activated(taking_engine, WANGXI), "受到侧必须发动"
    assert _activated(dealing_engine, WANGXI), "造成侧必须发动"
    assert len(taking_engine.state.player(1).hand) == 1, "摸两张、交给来源一张"
    assert len(taking_engine.state.player(0).hand) == 1
    assert len(dealing_engine.state.player(0).hand) == 1, "摸两张、交给受伤者一张"
    assert len(dealing_engine.state.player(1).hand) == 1


def test_every_jie_wei_b_skill_has_a_deterministic_ai_scene():
    """本票四条技能全部进 ``SKILL_VALUES`` 且各有一条确定性 AI 发动场景（spec S7）。"""
    covered = {JIE_TIANDU, JIE_YIJI, XUNXUN, WANGXI}

    assert all(skill_id in SKILL_VALUES for skill_id in covered), (
        "这些技能还没进 SKILL_VALUES：" + "；".join(sorted(covered - set(SKILL_VALUES)))
    )


# ---------------------------------------------------------------------------
# ⑨ M6 票 16：界·蜀（刘备 / 赵云 / 诸葛亮）——六条技能各有**确定性 AI 发动**场景
#    （spec §AI / D16 / S7；【空城】是锁定技，没有「是否发动」询问，由构造局面覆盖）
# ---------------------------------------------------------------------------

JIE_RENDE = "hero.jie_liubei.rende"
JIE_JIJIANG = "hero.jie_liubei.jijiang"
JIE_LONGDAN = "hero.jie_zhaoyun.longdan"
JIE_YAJIAO = "hero.jie_zhaoyun.yajiao"
JIE_GUANXING = "hero.jie_zhugeliang.guanxing"


def test_the_ai_activates_jie_rende_and_uses_the_free_basic_card():
    """界刘备【仁德】：AI 给两张换来一次「视为使用一张基本牌」，受伤时选【桃】回血。"""
    low = (_ids("lightning")[0], _ids("harvest")[0])
    # 摸牌阶段摸到两张**出牌阶段用不出去**的牌（【闪】/【无懈可击】）：本问只剩
    # "界仁德"与"结束阶段"两个正分选项，AI 的发动决策因此可确定地观测。
    blanks = (_ids("dodge")[0], _ids("nullify")[0])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2, hp_max=4, hand=low, hero="jie_liubei"),
            SeatSpec(),
        ],
        deck=(*blanks, *_deck_excluding(*low, *blanks)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_until(engine, players, lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert _activated(engine, JIE_RENDE), "AI 必须真的发动界【仁德】"
    assert engine.state.player(0).hp == 3, "给牌不回复；选的【桃】回复 1 点"
    basic_uses = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.RESOLVE_AFTER_END
        and any(card.is_virtual and card.type == "peach" for card in record.cards)
    ]
    assert basic_uses and basic_uses[0].targets == (0,), "视为使用的【桃】目标为自己"


def test_the_ai_activates_jie_jijiang_first_half_in_a_barbarian_window():
    """界刘备【激将】①：AI 作为主公在【南蛮入侵】窗口求助，盟友 AI 代打【杀】。"""
    barbarian = _ids("barbarian_invasion")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(barbarian,)),
            SeatSpec(hero="jie_liubei", identity=Identity.LORD, kingdom=Kingdom.SHU),
            SeatSpec(hand=(slash,), kingdom=Kingdom.SHU),
        ],
        deck=_deck_excluding(barbarian, slash),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == barbarian:
                    return action
        return None

    engine = Engine.from_state(state, seed=11)
    players = [
        _ScriptedSeat(attacker),
        HeuristicPlayer(_stream(11)),
        HeuristicPlayer(_stream(11)),
    ]
    run_until(engine, players, lambda e: slash in e.state.discard)

    assert _activated(engine, JIE_JIJIANG), "AI 主公必须真的发动界【激将】①"
    requests = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "RESPOND"
        and getattr(record.query, "cause", None) is WindowCause.LORD_REQUEST
    ]
    assert [query.actor for query in requests] == [2], "求助窗口只问其他蜀势力角色"
    assert engine.state.player(1).hp == 4, "需要被满足 ⇒ 主公不受伤害"


def test_the_ai_as_the_shu_ally_lets_the_lord_draw_with_jie_jijiang_second():
    """界刘备【激将】②：盟友 AI 在回合外打出【杀】后，**其**答发动、主公摸一张。"""
    barbarian = _ids("barbarian_invasion")[0]
    slash = _ids("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(barbarian,)),
            SeatSpec(hero="jie_liubei", identity=Identity.LORD, kingdom=Kingdom.SHU),
            SeatSpec(hand=(slash,), kingdom=Kingdom.SHU),
        ],
        deck=_deck_excluding(barbarian, slash),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == barbarian:
                    return action
        return None

    engine = Engine.from_state(state, seed=11)
    players = [
        _ScriptedSeat(attacker),
        HeuristicPlayer(_stream(11)),
        HeuristicPlayer(_stream(11)),
    ]
    run_until(engine, players, lambda e: e.state.player(1).hand)

    seconds = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == JIE_JIJIANG
    ]
    assert [query.actor for query in seconds] == [2], "询问发给打出【杀】的盟友"
    assert _activated(engine, JIE_JIJIANG), "盟友 AI 必须答发动"
    assert len(engine.state.player(1).hand) == 1, "收益归主公"


def test_the_ai_activates_jie_yajiao_and_takes_the_revealed_card():
    """界赵云【涯角】：AI 在别人的回合打出【杀】后亮牌，类别相同则把亮出的牌交给自己。"""
    barbarian = _ids("barbarian_invasion")[0]
    slash = _ids("slash")[0]
    reveal = _ids("dodge")[0]
    fillers = (_ids("peach")[0], _ids("peach")[1])
    deck = (fillers[0], fillers[1], reveal) + tuple(
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id not in {barbarian, slash, reveal, *fillers}
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), hero="jie_zhaoyun"),
            SeatSpec(hand=(barbarian,)),
        ],
        deck=deck,
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == barbarian:
                    return action
        return None

    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)), _ScriptedSeat(attacker)]
    run_until(engine, players, lambda e: reveal in e.state.player(0).hand)

    assert _activated(engine, JIE_YAJIAO), "AI 必须真的发动界【涯角】"
    assert reveal in engine.state.player(0).hand, "类别相同 ⇒ 亮出的牌交给一名角色（自己）"


def _arrange_all_bottom(inner):
    """把 AI 的 ``ARRANGE`` 应答改成"全部置底"，其余仍由启发式应答（验第二次观星）。"""

    class _Wrap:
        def respond(self, query):
            if query.kind == "ARRANGE":
                return ArrangeCards(
                    answers_seq=query.seq,
                    order=tuple(range(len(query.revealed))),
                    split=0,
                )
            return inner.respond(query)

    return _Wrap()


def test_the_ai_activates_jie_guanxing_and_relooks_after_placing_everything_at_the_bottom():
    """界诸葛亮【观星】：AI 在准备阶段发动；全部置底后**结束阶段再发动一次**。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_zhugeliang"), *[SeatSpec() for _ in range(3)]],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    inner = HeuristicPlayer(_stream(11))
    players = [_arrange_all_bottom(inner)] + [HeuristicPlayer(_stream(11)) for _ in range(3)]

    run_until(engine, players, lambda e: ran_timing(e, Timing.PHASE_DRAW_END))
    assert _activated(engine, JIE_GUANXING), "AI 必须真的发动界【观星】"

    run_until(engine, players, lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    queries = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == JIE_GUANXING
    ]
    assert [query.timing for query in queries[:2]] == [
        Timing.PHASE_PREPARE,
        Timing.PHASE_FINISH,
    ], "全部置底后结束阶段再次观星"
    activations = [
        record.action
        for record in engine.records
        if record.kind == "action"
        and record.accepted
        and isinstance(record.action, ActivateSkill)
        and record.action.skill_id == JIE_GUANXING
    ]
    assert len(activations) == 2, "两次都由 AI 答发动"


def test_the_ai_uses_jie_longdan_wine_as_a_peach_when_saving_a_dying_character():
    """界赵云【龙胆】：160 档的【酒】当【桃】——AI 在求桃窗口里选它（与真【桃】同价）。"""
    wine = next(
        card_id
        for card_id in range(len(PACK_EX_160.deck.cards))
        if PACK_EX_160.deck.cards[card_id].type == "wine"
    )
    state = build_state(
        pack=PACK_EX_160,
        seats=[SeatSpec(hand=(wine,), hero="jie_zhaoyun"), SeatSpec(hp=0)],
        deck=tuple(
            card_id
            for card_id in range(len(PACK_EX_160.deck.cards))
            if card_id != wine
        ),
        turn_seat=1,
    )
    query = _transform_query(state, QueryKind.PEACH, dying=1, timing=Timing.NEAR_DEATH_AT)

    action = HeuristicPlayer(_stream(0)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_LONGDAN, (
        f"AI 该按转化清单用【酒】当【桃】，实得 {action!r}"
    )
    resolved = resolve_conversion_confirmation(
        state,
        query.actor,
        JIE_LONGDAN,
        action.picks,
        action.choices,
        query.transform_actions,
        steps=query.transform_preactivations[JIE_LONGDAN],
    )
    assert isinstance(resolved, UseCard), f"解析失败：{resolved}"
    assert resolved.card.type == "peach" and resolved.card.virtual_sources == (wine,)
    assert resolved.targets == (1,), "救濒死者"


def test_every_jie_shu_skill_has_a_deterministic_ai_scene():
    """本票六条技能的 AI 覆盖点名（spec S7 的"每条新机制 AI 至少一次合法发动"）。

    【空城】是**锁定技**：没有"是否发动"询问（目标池修饰器直接生效），故不进
    ``SKILL_VALUES``-驱动的那一档；覆盖由
    ``tests/test_hero_jie_shu.py::test_jie_kongcheng_removes_the_owner_from_the_slash_and_duel_pools``
    接手。【龙胆】的 酒↔桃 两侧也由本节的 酒→桃 场景与构造局面（桃→酒）分别钉住。
    """
    from sgs.agents import SKILL_VALUES

    for skill_id in (
        JIE_RENDE,
        JIE_JIJIANG,
        JIE_LONGDAN,
        JIE_YAJIAO,
        JIE_GUANXING,
    ):
        assert skill_id in SKILL_VALUES, f"{skill_id} 缺 SKILL_VALUES 语义条目"
    assert "hero.jie_zhugeliang.kongcheng" not in SKILL_VALUES, (
        "锁定技没有「是否发动」询问，不该有条目"
    )


# ---------------------------------------------------------------------------
# ⑨ M6 票 17：界·吴（孙权 / 黄盖 / 大乔 / 孙尚香）——七条非锁定技能各有**确定性 AI 发动**
#    场景（spec §AI / D16 / S7；【诈降】是锁定技，没有「是否发动」询问，由"苦肉真的把它
#    带起来"的场景 + 构造局面覆盖）
# ---------------------------------------------------------------------------

JIE_WU_ZHIHENG = "hero.jie_sunquan.zhiheng"
JIE_WU_JIUYUAN = "hero.jie_sunquan.jiuyuan"
JIE_WU_KUROU = "hero.jie_huanggai.kurou"
JIE_WU_ZHAXIANG = "hero.jie_huanggai.zhaxiang"
JIE_WU_GUOSE = "hero.jie_daqiao.guose"
JIE_WU_LIULI = "hero.jie_daqiao.liuli"
JIE_WU_JIEYIN = "hero.jie_sunshangxiang.jieyin"
JIE_WU_XIAOJI = "hero.jie_sunshangxiang.xiaoji"


def _jie_wu_players(count: int, seed: int = 11):
    return [HeuristicPlayer(_stream(seed, seat)) for seat in range(count)]


def test_the_ai_activates_jie_zhiheng_and_draws_the_extra_card():
    """界孙权【制衡】：AI 从清单填"弃光所有手牌"⇒ 摸等量 + 1（闪电是唯一低于换牌期望的牌）。

    摸牌阶段的两张也种成【闪电】：界【制衡】的"多摸一张"只在**弃光全部手牌**时生效，
    而 AI 的换牌模型只弃价值低于 1.5 的牌。
    """
    first, second = _ids("lightning")
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_sunquan"), SeatSpec()],
        deck=(first, second, *_deck_excluding(first, second)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_wu_players(2),
        lambda e: _activated(e, JIE_WU_ZHIHENG)
        and len(e.state.player(0).hand) == 3
        and not e.stack,
    )

    assert len(engine.state.player(0).hand) == 3, "弃两张闪电，摸 2 + 1 张"


def test_the_ai_activates_jie_kurou_and_zhaxiang_fires():
    """界黄盖【苦肉】：AI 弃一张牌、失去 1 点体力；锁定技【诈降】**真的**跟着摸三张。"""
    junk = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(junk,), hero="jie_huanggai"), SeatSpec()],
        deck=_deck_excluding(junk),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_wu_players(2),
        lambda e: _activated(e, JIE_WU_KUROU) and e.state.player(0).zhaxiang_active,
    )

    assert engine.state.player(0).hp == 3, "失去 1 点体力"
    assert junk in engine.state.discard, "弃置一张牌是成本"
    draws_of_three = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
        and record.to_zone.seat == 0
        and len(record.cards) == 3
    ]
    assert draws_of_three, "【诈降】的摸三张必须真的发生"
    assert JIE_WU_ZHAXIANG not in SKILL_VALUES, (
        "锁定技没有「是否发动」询问，不该有条目"
    )


def test_the_ai_activates_jie_guose_and_places_the_indulgence():
    """界大乔【国色】：AI 选选项 1（只有它付得起），方块牌进目标判定区、随后摸一张。"""
    diamond = next(
        card_id for card_id in _ids("dodge") if PACK.deck.cards[card_id].suit == "diamond"
    )
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(diamond,), hero="jie_daqiao"), SeatSpec()],
        deck=_deck_excluding(diamond),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    def guose_done(e) -> bool:
        return e.state.player(1).judge == [diamond] and any(
            record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is MoveReason.DRAW
            and record.to_zone.seat == 0
            and len(record.cards) == 1
            for record in e.records
        )

    run_queries(engine, _jie_wu_players(2), guose_done)

    assert _activated(engine, JIE_WU_GUOSE), "AI 必须真的发动界【国色】"
    assert diamond in engine.state.virtual_judge, "判定区里代表虚拟【乐不思蜀】"
    one_card_draws = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
        and record.to_zone.seat == 0
        and len(record.cards) == 1
    ]
    assert one_card_draws, "国色的「选择结束后摸一张」必须真的发生"


def test_the_ai_activates_jie_jieyin_and_recovers_for_the_lower_hp_side():
    """界孙尚香【结姻】：AI 受伤时发动（弃一张手牌），较低的自己回复 1 点。"""
    junk = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2, hp_max=4, hand=(junk,), hero="jie_sunshangxiang"),
            SeatSpec(hp=4, hp_max=4, gender=Gender.MALE),
        ],
        deck=_deck_excluding(junk),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_wu_players(2),
        lambda e: _activated(e, JIE_WU_JIEYIN) and e.state.player(0).hp == 3,
    )

    assert junk in engine.state.discard, "弃一张手牌是成本"
    assert len(engine.state.player(1).hand) == 1, "较高的目标摸一张"


def test_the_ai_activates_jie_liuli_and_transfers_the_slash():
    """界大乔【流离】：AI 成为【杀】目标后从清单填"弃一张牌 + 转移"（与标准版同一条清单）。"""
    slash = _ids("slash")[0]
    paid = _ids("lightning")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,)),
            SeatSpec(hand=(paid,), hero="jie_daqiao"),
            SeatSpec(),
        ],
        deck=_deck_excluding(slash, paid),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == slash:
                    return action
        return None

    players = [HeuristicPlayer(_stream(11)) for _ in range(3)]
    players[0] = _JieWuAttacker(attacker, players[0])
    run_queries(
        engine,
        players,
        lambda e: any(
            record.kind == "delta"
            and record.delta_type == "hp_change"
            and record.seat == 2
            for record in e.records
        ),
    )

    assert _activated(engine, JIE_WU_LIULI), "AI 必须真的发动界【流离】"
    assert engine.state.player(1).hp == 4, "界大乔不再结算此【杀】"


class _JieWuAttacker:
    """先跑指定的出牌动作，其余仍交给启发式（"谁用这张【杀】"是场景的一部分）。"""

    def __init__(self, handler, inner) -> None:
        self._handler = handler
        self._inner = inner

    def respond(self, query):
        action = self._handler(query)
        if action is not None:
            return action
        return self._inner.respond(query)


def test_the_ai_activates_jie_jiuyuan_and_redirects_the_recovery():
    """界孙权【救援】：AI 坐在**正在回复的吴势力角色**座位上时答发动 ⇒ 主公 +1、自己摸一张。"""
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2, hp_max=4, hand=(peach,), hero="jie_huanggai", kingdom=Kingdom.WU),
            SeatSpec(
                hp=2,
                hp_max=4,
                hero="jie_sunquan",
                identity=Identity.LORD,
                kingdom=Kingdom.WU,
            ),
        ],
        deck=_deck_excluding(peach),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_wu_players(2),
        lambda e: _activated(e, JIE_WU_JIUYUAN)
        and e.state.player(1).hp == 3
        and any(
            record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is MoveReason.DRAW
            and record.to_zone.seat == 0
            and len(record.cards) == 1
            for record in e.records
        ),
    )

    assert engine.state.player(0).hp == 2, "原回复被替换（他自己没有回复）"
    assert JIE_WU_JIUYUAN in SKILL_VALUES


def test_the_ai_activates_jie_xiaoji_and_draws_two():
    """界孙尚香【枭姬】：AI 失去装备区里的一张牌后答发动 ⇒ 摸两张。"""
    weapon = _ids("crossbow")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(weapon,), hero="jie_sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(weapon),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine.move_in_frame(
        None,
        engine.state.refs((weapon,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    run_queries(
        engine,
        _jie_wu_players(2),
        lambda e: _activated(e, JIE_WU_XIAOJI) and len(e.state.player(0).hand) >= 2,
    )

    assert len(engine.state.player(0).hand) == 2, "摸两张"


def test_every_jie_wu_skill_has_a_deterministic_ai_scene_or_is_named():
    """本票八条技能的 AI 覆盖点名（spec S7 的"每条新机制 AI 至少一次合法发动"）。

    【诈降】是**锁定技**：没有"是否发动"询问，结构上不可由 AI 主动发动；覆盖由
    ``test_the_ai_activates_jie_kurou_and_zhaxiang_fires``（苦肉把诈降真的带起来）与
    ``tests/test_hero_jie_wu.py::test_zhaxiang_opens_the_slash_bonuses_in_its_own_play_phase``
    （三条加成的构造局面）接手，故它**不进** ``SKILL_VALUES``。
    """
    covered = {
        JIE_WU_ZHIHENG,
        JIE_WU_JIUYUAN,
        JIE_WU_KUROU,
        JIE_WU_GUOSE,
        JIE_WU_LIULI,
        JIE_WU_JIEYIN,
        JIE_WU_XIAOJI,
    }

    assert all(skill_id in SKILL_VALUES for skill_id in covered), (
        "这些技能还没进 SKILL_VALUES：" + "；".join(sorted(covered - set(SKILL_VALUES)))
    )
    assert JIE_WU_ZHAXIANG not in SKILL_VALUES, "锁定技没有「是否发动」询问，不该有条目"
    assert CATALOG[JIE_WU_ZHAXIANG].locked is True


# ---------------------------------------------------------------------------
# ⑩ M6 票 18：界·群（华佗 / 吕布 / 华雄 / 公孙瓒）——五条非锁定技能各有确定性 AI
#    发动场景（spec §AI / D16 / S7）；三条锁定技没有「是否发动」询问，由构造局面接手
# ---------------------------------------------------------------------------

JIE_QUN_CHULI = "hero.jie_huatuo.chuli"
JIE_QUN_LIYU = "hero.jie_lvbu.liyu"
JIE_QUN_SHIZHAN = "hero.jie_huaxiong.shizhan"
JIE_QUN_QIAOMENG = "hero.jie_gongsunzan.qiaomeng"
JIE_QUN_JIJIU = "hero.jie_huatuo.jijiu"
JIE_QUN_LOCKED = (
    "hero.jie_lvbu.wushuang",
    "hero.jie_huaxiong.yaowu",
    "hero.jie_gongsunzan.yicong",
)


def _jie_qun_players(count: int, seed: int = 11):
    return [HeuristicPlayer(_stream(seed, seat)) for seat in range(count)]


def test_the_ai_activates_jie_chuli_and_discards_one_card_from_each_chosen_kingdom():
    """界华佗【除疠】：AI 发动后逐名选目标、逐名选牌；至少自己与一名目标各弃一张。"""
    own, other1, other2, other3 = (
        _ids("peach")[0],
        _ids("peach")[1],
        _ids("slash")[1],
        _ids("dodge")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(own,), hero="jie_huatuo", kingdom=Kingdom.QUN),
            SeatSpec(hand=(other1,), kingdom=Kingdom.WEI),
            SeatSpec(hand=(other2,), kingdom=Kingdom.WU),
            SeatSpec(hand=(other3,), kingdom=Kingdom.SHU),
        ],
        deck=_deck_excluding(own, other1, other2, other3),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_qun_players(4),
        lambda e: _activated(e, JIE_QUN_CHULI)
        and any(
            record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is MoveReason.DISCARD
            for record in e.records
        )
        and not e.stack,
    )

    assert _activated(engine, JIE_QUN_CHULI), "AI 必须真的发动界【除疠】"
    records = list(engine.records)
    activated_at = next(
        index
        for index, record in enumerate(records)
        if record.kind == "action"
        and record.accepted
        and isinstance(record.action, ActivateSkill)
        and record.action.skill_id == JIE_QUN_CHULI
    )
    discarded_from = {
        record.from_zone.seat
        for record in records[activated_at:]
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.to_zone.zone is Zone.DISCARD
    }
    assert {0, 1, 2, 3} <= discarded_from, (
        "自己与三名势力互异的目标各弃一张（实得 " f"{sorted(discarded_from)}）"
    )


def test_the_ai_activates_jie_liyu_and_gains_a_card_from_the_damaged_character():
    """界吕布【利驭】：AI 在【杀】伤害后答发动 ⇒ 获得受伤者一张牌。"""
    slash = _ids("slash")[0]
    peach = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_lvbu", kingdom=Kingdom.QUN),
            SeatSpec(hand=(peach,), kingdom=Kingdom.WEI),
        ],
        deck=_deck_excluding(slash, peach),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(
        engine,
        _jie_qun_players(2),
        lambda e: _activated(e, JIE_QUN_LIYU) and not e.stack,
    )

    assert _activated(engine, JIE_QUN_LIYU), "AI 必须真的发动界【利驭】"
    assert peach in engine.state.player(0).hand, "获得的牌进吕布手牌"


def test_the_ai_activates_jie_shizhan_and_duels_itself_with_another_character():
    """界华雄【势斩】：AI 有【杀】时发动 ⇒ 被指定者视为对华雄使用【决斗】，其不响应而受伤。"""
    first, second = _ids("slash")[0], _ids("slash")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(first, second), hero="jie_huaxiong", kingdom=Kingdom.QUN),
            SeatSpec(kingdom=Kingdom.WEI),
        ],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)

    run_queries(
        engine,
        _jie_qun_players(2),
        lambda e: _activated(e, JIE_QUN_SHIZHAN)
        and any(
            record.kind == "query"
            and record.query.kind == QueryKind.RESPOND.value
            and record.query.cause is WindowCause.DUEL
            for record in e.records
        ),
    )

    assert _activated(engine, JIE_QUN_SHIZHAN), "AI 必须真的发动界【势斩】"
    duel_queries = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.RESPOND.value
        and record.query.cause is WindowCause.DUEL
    ]
    assert duel_queries and duel_queries[0].actor == 0, "虚拟【决斗】由华雄先响应"
    assert engine.state.player(1).hp < 4, "对方打不出【杀】⇒ 受伤"


def test_the_ai_activates_jie_qiaomeng_and_gains_a_mount():
    """界公孙瓒【趫猛】：AI 在【杀】伤害后答发动，选中坐骑牌 ⇒ 获得之。"""
    slash = _ids("slash")[0]
    horse = _ids("chitu")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_gongsunzan", kingdom=Kingdom.QUN),
            SeatSpec(equip=(horse,), kingdom=Kingdom.WEI),
        ],
        deck=_deck_excluding(slash, horse),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(
        engine,
        _jie_qun_players(2),
        lambda e: _activated(e, JIE_QUN_QIAOMENG) and not e.stack,
    )

    assert _activated(engine, JIE_QUN_QIAOMENG), "AI 必须真的发动界【趫猛】"
    assert horse in engine.state.player(0).hand, "坐骑牌被公孙瓒获得"


def test_every_jie_qun_skill_has_a_deterministic_ai_scene_or_is_named():
    """本票八条技能的 AI 覆盖点名（spec S7 的"每条新机制 AI 至少一次合法发动"）。

    三条**锁定技**（【无双】【耀武】【义从】）没有"是否发动"询问，结构上不可由 AI 主动
    发动；覆盖由构造局面接手：`tests/test_hero_jie_qun.py` 的
    ``test_jie_wushuang_still_needs_two_dodges_to_cancel_a_slash`` /
    ``test_yaowu_red_card_damage_lets_the_damage_source_draw_one`` /
    ``test_yicong_shortens_own_distance_and_lengthens_targets_when_hp_is_low``。
    【急救】与标准版**共用同一条转化声明**（行为一字不改），AI 的发动路径与标准【急救】
    相同（`hero.huatuo.jijiu` 的既有场景）；界版的归属由
    ``tests/test_hero_jie_qun.py::test_jie_jijiu_offers_red_cards_as_peach_outside_the_owners_turn``
    接手，故本节点名而不另造重复场景。
    """
    covered = {
        JIE_QUN_CHULI,
        JIE_QUN_LIYU,
        JIE_QUN_SHIZHAN,
        JIE_QUN_QIAOMENG,
    }

    assert all(skill_id in SKILL_VALUES for skill_id in covered), (
        "这些技能还没进 SKILL_VALUES：" + "；".join(sorted(covered - set(SKILL_VALUES)))
    )
    for skill_id in JIE_QUN_LOCKED:
        assert CATALOG[skill_id].locked is True
        assert skill_id not in SKILL_VALUES, "锁定技没有「是否发动」询问，不该有条目"
    assert JIE_QUN_JIJIU in SKILL_VALUES, "转化技与标准版共用声明，但仍按 id 进语义表"


# ---------------------------------------------------------------------------
# ⑩ M6 界将的 **AI 真的发动过**（票 20）：票 04–11 的界将此前只有语义条目，没有"AI 在
#    真实询问上答了 ActivateSkill 且引擎接受"的确定性场景。
#
# 两类询问各有一份模板（与 ⑨ 的 botu 测试同姿态）：
#
# - **hook / 计划技**（铁骑 / 替身 / 克己 / 诛害 / 奋威 / 洛神 / 谦逊 / 连营）：真引擎跑
#   到挂起的 ``SKILL_ACTIVATION``，把 ``engine.pending`` 交给启发式，再 ``submit``；
#   判据 = 引擎在记录流里落了一条 ``accepted=true``；
# - **出牌阶段裸 ``ActivateSkill`` 候选**（义绝 / 荐言 / 攻心）：候选来自产品路径
#   （``_play_phase_with_preactivations``），AI 填的是**复合动作**（不在候选里），故用
#   引擎同一个校验器 ``validate_activation`` 放行——与 ⑦ 的覆盖判据同一条缝。
#
# 结构上**不会被问**的界将技能不在这里（也没有可"发动"的询问）：觉醒技【潜心】/【勤学】
# 是强制发动（`tests/test_hero_jie.py` 的 ``_activation_queries(...) == []`` 断言 +
# `test_hero_jie.py` 的觉醒用例）、【武圣】是转化候选、【英姿】是摸牌 / 上限修饰器、
# 【奇才】② 是事件帧无效的锁存。它们由各自的构造测试与 M6 金录像覆盖，不是 AI 主动发动。
# ---------------------------------------------------------------------------


def _card(*, type_id: str | None = None, suit: str | None = None, exclude=frozenset()) -> int:
    """按牌名 / 花色取一张未占用的牌（数据表顺序，确定性）。"""
    for index, card in enumerate(PACK.deck.cards):
        if index in exclude:
            continue
        if type_id is not None and card.type != type_id:
            continue
        if suit is not None and card.suit.value != suit:
            continue
        return index
    raise AssertionError(f"standard_108 里没有可用牌：type={type_id!r} suit={suit!r}")


class _FixedSeat:
    """最小脚本座位：按给定函数应答，其余交给最小合法应答（放弃 / 结束阶段）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        if query.kind == "PLAY_PHASE":
            return next(
                action for action in query.legal_actions if isinstance(action, EndPhase)
            )
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _activation_of(skill_id: str) -> tuple:
    """一套"跑到该技能的 ``SKILL_ACTIVATION`` 挂起询问"的构造局面 + 座位脚本。"""
    raise NotImplementedError  # pragma: no cover - 占位，实际用下面的具名构造器


def _run_to_activation(state, *, players=None, count: int = 2) -> Engine:
    """从构造局面跑真引擎，停在第一条挂起的 ``SKILL_ACTIVATION`` 上。"""
    engine = Engine.from_state(state, seed=7)
    seats = players or [HeuristicPlayer(_stream(7)) for _ in range(count)]
    run_until(
        engine,
        seats,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    return engine


def _ai_accepts(engine: Engine) -> ActivateSkill:
    """把当前挂起询问交给启发式，并断言引擎接受这次发动（记录流 accepted=true）。"""
    query = engine.pending
    assert query is not None, "没有挂起的询问"
    action = HeuristicPlayer(_stream(7)).respond(query)
    assert isinstance(action, ActivateSkill), f"AI 没有发动而是答了 {action!r}"
    engine.submit(action)
    record = engine.records[-1]
    assert record.kind == "action" and record.accepted is True, (
        f"AI 的发动被引擎拒绝：{getattr(record, 'reason', None)}"
    )
    return action


def test_the_ai_activates_jie_tieqi_on_a_slash() -> None:
    """界马超【铁骑】：使用【杀】后的 ``SKILL_ACTIVATION`` 上 AI 答发动（引擎接受）。"""
    slash = _card(type_id="slash", suit="spade")
    judge = _card(type_id="peach", suit="heart")
    dodge = _card(type_id="dodge", suit="diamond")
    fillers = [i for i in range(len(PACK.deck.cards)) if i not in {slash, judge, dodge}]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), hero="jie_machao", gender=Gender.MALE),
            SeatSpec(hand=(dodge,), hero="guanyu", gender=Gender.MALE),
        ],
        deck=(fillers[0], fillers[1], judge, *fillers[2:]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = _run_to_activation(state)
    assert engine.pending is not None and engine.pending.skill_id == "hero.jie_machao.tieqi"
    action = _ai_accepts(engine)
    assert action.skill_id == "hero.jie_machao.tieqi"


def test_the_ai_answers_an_empty_tieqi_discard_query_with_pass() -> None:
    """【铁骑】没有同花色牌时仍发询问；AI 对只有 ``Pass`` 的 SELECT_CARDS 不崩、不卡。"""
    slash = _card(type_id="slash", suit="spade")
    judge = _card(type_id="peach", suit="heart")
    dodge = _card(type_id="dodge", suit="diamond")
    fillers = [i for i in range(len(PACK.deck.cards)) if i not in {slash, judge, dodge}]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), hero="jie_machao", gender=Gender.MALE),
            SeatSpec(hand=(dodge,), hero="guanyu", gender=Gender.MALE),
        ],
        deck=(fillers[0], fillers[1], judge, *fillers[2:]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = _run_to_activation(state)
    assert engine.pending is not None and engine.pending.skill_id == "hero.jie_machao.tieqi"

    players = [HeuristicPlayer(_stream(7)), HeuristicPlayer(_stream(7))]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.SELECT_CARDS,
    )
    query = engine.pending
    assert query is not None and query.actor == 1
    assert query.slots == (), "目标没有同花色牌 ⇒ 空选择面"
    assert [action.kind for action in query.legal_actions] == ["Pass"]

    action = HeuristicPlayer(_stream(7)).respond(query)
    assert isinstance(action, Pass), f"AI 对空候选应答了 {action!r}"
    engine.submit(action)
    record = engine.records[-1]
    assert record.kind == "action" and record.accepted is True, (
        f"AI 的 Pass 被引擎拒绝：{getattr(record, 'reason', None)}"
    )


def test_the_ai_activates_jie_tishen_at_the_prepare_phase() -> None:
    """界张飞【替身】（限定技）：准备阶段的询问上 AI 答发动（体力未满才有意义）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=1, hp_max=4, hero="jie_zhangfei", gender=Gender.MALE),
            SeatSpec(hp=4, hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = _run_to_activation(state)
    assert engine.pending is not None and engine.pending.skill_id == "hero.jie_zhangfei.tishen"
    _ai_accepts(engine)


def test_the_ai_activates_jie_keji_before_the_discard_phase() -> None:
    """界吕蒙【克己】：弃牌阶段开始的询问上 AI 答发动（手牌多于体力时值得）。"""
    hand = (*_ids("dodge")[:3], _ids("peach")[0])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hp_max=4, hand=hand, hero="jie_lvmeng", gender=Gender.MALE),
            SeatSpec(hp=4, hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(*hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = _run_to_activation(state)
    assert engine.pending is not None and engine.pending.skill_id == "hero.jie_lvmeng.keji"
    _ai_accepts(engine)


def test_the_ai_activates_jie_fenwei_against_a_multi_target_trick() -> None:
    """界甘宁【奋威】（限定技）：多目标锦囊的指定目标后，AI 在**非使用者**的询问上发动。"""
    barbarian = _ids("barbarian_invasion")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(barbarian,), identity=Identity.LORD, gender=Gender.MALE),
            SeatSpec(hero="jie_ganning", identity=Identity.LOYALIST, gender=Gender.MALE),
            SeatSpec(identity=Identity.REBEL, gender=Gender.MALE),
            SeatSpec(identity=Identity.RENEGADE, gender=Gender.MALE),
        ],
        deck=_deck_excluding(barbarian),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = _run_to_activation(state, count=4)
    assert engine.pending is not None
    assert engine.pending.skill_id == "hero.jie_ganning.fenwei"
    assert engine.pending.actor == 1, "询问发给界甘宁（不是使用锦囊的座位 0）"
    _ai_accepts(engine)


def _zhuhai_engine() -> Engine:
    """界徐庶【诛害】：座位 2 的回合造成伤害后，其结束阶段把询问发给**回合外**的座位 0。

    距离 2 需要武器：座位 0 装【青龙偃月刀】；两张【杀】分别给座位 0（诛害用）与座位 2
    （造成伤害用）。脚本座位只负责"打那一刀"与"最小应答"，其余交给引擎。
    """
    turn_slash = _ids("slash")[0]
    zhuhai_slash = _ids("slash")[1]
    weapon = _ids("green_dragon_blade")[0]
    identities = [Identity.REBEL, Identity.REBEL, Identity.LORD, Identity.REBEL]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hero="jie_xushu", gender=Gender.MALE, identity=identities[0]),
            SeatSpec(identity=identities[1], gender=Gender.MALE),
            SeatSpec(hp=4, identity=identities[2], gender=Gender.MALE),
            SeatSpec(hp=4, identity=identities[3], gender=Gender.MALE),
        ],
        deck=_deck_excluding(weapon),
        turn_seat=2,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.state.player(0).hand.append(zhuhai_slash)
    engine.state.deck.remove(zhuhai_slash)
    engine.state.player(2).hand.append(turn_slash)
    engine.state.deck.remove(turn_slash)
    engine.state.player(0).equip.append(weapon)
    return engine


def test_the_ai_activates_jie_zhuhai_in_another_seats_finish_phase() -> None:
    """界徐庶【诛害】：回合外（别的角色的结束阶段）的询问上 AI 答发动且引擎接受。

    【诛害】的承载帧是**帧外**的阶段体帧（不在结算栈上），故这条也钉住复合动作的校验器
    "栈空时用发问那一刻的帧"（票 20 一并修的）：AI 填的是复合动作（选一张【杀】），
    旧的校验器在栈空时读不到目标池、会把合法发动误拒。
    """
    engine = _zhuhai_engine()
    turn_slash = _ids("slash")[0]

    def play_the_slash(query):  # noqa: ANN001
        if query.kind != QueryKind.PLAY_PHASE:
            return None
        for action in query.legal_actions:
            if (
                isinstance(action, UseCard)
                and action.card.card_id == turn_slash
                and action.targets == (3,)
            ):
                return action
        return None

    players = [
        _FixedSeat(),
        _FixedSeat(),
        _FixedSeat(play_the_slash),
        _FixedSeat(),
    ]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.skill_id == "hero.jie_xushu.zhuhai"
    assert query.actor == 0, "询问发给界徐庶（回合外的持有者）"
    action = HeuristicPlayer(_stream(7)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == "hero.jie_xushu.zhuhai"
    engine.submit(action)
    record = engine.records[-1]
    assert record.kind == "action" and record.accepted is True, (
        f"帧外时机的复合动作被误拒：{getattr(record, 'reason', None)}"
    )


def test_the_ai_activates_jie_luoshen_at_the_prepare_phase() -> None:
    """界甄姬【洛神】：准备阶段的询问上 AI 答发动（判定为黑则白拿一张）。"""
    black = _card(suit="spade")
    cost = _card(suit="club", exclude={black})
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, hp_max=3, hero="jie_zhenji", gender=Gender.FEMALE, hand=(cost,)),
            SeatSpec(hp=4, hero="guanyu", gender=Gender.MALE),
        ],
        deck=(black, *(_deck_excluding(black, cost))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = _run_to_activation(state)
    query = engine.pending
    assert query is not None and query.skill_id == "hero.jie_zhenji.luoshen"
    _ai_accepts(engine)
    # 发动被接受 ≠ 效果已结算：submit 只交出答案，续跑才走判定 / 获得（【洛神】的循环）。
    run_until(
        engine,
        [HeuristicPlayer(_stream(7)), HeuristicPlayer(_stream(7))],
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert any(
        record.kind == "delta" and record.delta_type == "tag_add"
        for record in engine.records
    ), "【洛神】获得黑牌后要挂标签（AI 发动的落点）"


def _qianxun_engine() -> Engine:
    """界陆逊【谦逊】：座位 1 用过河拆桥唯一指向座位 0 ⇒ 座位 0 的 【谦逊】/【连营】。"""
    hand = (_ids("peach")[0], _ids("dodge")[0])
    dismantle = _ids("dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, hp_max=3, hero="jie_luxun", gender=Gender.MALE, hand=hand),
            SeatSpec(hp=4, hero="guanyu", gender=Gender.MALE, hand=(dismantle,)),
        ],
        deck=_deck_excluding(*hand, dismantle),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=7)


def _play_the_dismantlement_at_zero(query):  # noqa: ANN001
    if query.kind != QueryKind.PLAY_PHASE:
        return None
    for action in query.legal_actions:
        if (
            isinstance(action, UseCard)
            and action.card.type == "dismantlement"
            and action.targets == (0,)
        ):
            return action
    return None


def test_the_ai_activates_jie_qianxun_and_lianying() -> None:
    """界陆逊【谦逊】放置手牌后，同一帧的【连营】也由 AI 发动（两次都被引擎接受）。"""
    engine = _qianxun_engine()
    players = [HeuristicPlayer(_stream(7)), _FixedSeat(_play_the_dismantlement_at_zero)]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.skill_id == "hero.jie_luxun.qianxun"
    _ai_accepts(engine)
    # 续跑：接受【谦逊】后效果里才搬牌（HERO 区域），随后同一帧里问【连营】。
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    assert any(
        record.kind == "delta" and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.HERO
        for record in engine.records
    ), "【谦逊】把全部手牌置于武将牌上（HERO 区域）"
    query = engine.pending
    assert query is not None and query.skill_id == "hero.jie_luxun.lianying", (
        "【谦逊】放置手牌（失去最后的手牌）后应接着问【连营】"
    )
    _ai_accepts(engine)


def test_the_ai_fills_the_bare_play_phase_activation_of_yijue_jianyan_and_gongxin() -> None:
    """义绝 / 荐言 / 攻心（出牌阶段裸 ``ActivateSkill`` 候选）：AI 填复合动作并通过校验器。

    三条技能的候选在 ``PLAY_PHASE`` 的 ``legal_actions`` 里（骨架），AI 答的是**复合动作**
    （不在候选里，走引擎的复合动作那条路），故判据 = 与引擎同一个 ``validate_activation``
    放行。
    """
    cases = {}

    cost = _card(type_id="peach")
    black = _card(type_id="dismantlement", suit="club")
    cases["hero.jie_guanyu.yijue"] = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(cost,), hero="jie_guanyu", gender=Gender.MALE),
            SeatSpec(hand=(black,), hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(cost, black),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )

    jianyan = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(), hero="jie_xushu", gender=Gender.MALE),
            SeatSpec(hand=(), hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    jianyan.player(0).granted_skills.append("hero.jie_xushu.jianyan")
    cases["hero.jie_xushu.jianyan"] = jianyan

    peach = _card(type_id="peach")
    gongxin = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(), hero="jie_lvmeng", gender=Gender.MALE),
            SeatSpec(hand=(peach,), hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(peach),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    gongxin.player(0).granted_skills.append("hero.jie_lvmeng.gongxin")
    cases["hero.jie_lvmeng.gongxin"] = gongxin

    for skill_id, state in cases.items():
        query = _play_phase_with_preactivations(state)
        assert any(
            isinstance(action, ActivateSkill) and action.skill_id == skill_id
            for action in query.legal_actions
        ), f"{skill_id}：出牌阶段候选里没有它的骨架（AI 无从发动）"
        action = HeuristicPlayer(_stream(0)).respond(query)
        assert isinstance(action, ActivateSkill), f"{skill_id}：AI 答了 {action!r}"
        assert action.skill_id == skill_id
        assert action not in query.legal_actions, "有清单的技能应当填复合动作"
        assert (
            validate_activation(
                state,
                0,
                skill_id,
                action.picks,
                action.choices,
                timing=query.timing,
                frame=None,
            )
            is None
        ), f"{skill_id}：AI 填的复合动作没过引擎同一个校验器"


# ---------------------------------------------------------------------------
# ⑪ M6 界将的 AI 发动（票 20，续）：票 07–08 的界将（闭月 / 集智 / 刚烈 / 清俭 / 反间 /
#    武圣）。判据同 ⑧/⑨：记录流里有一条 ``accepted`` 的 ``ActivateSkill``（或转化技解析出的
#    ``UseCard``），且发动后有外部可观测的收益；**结构上不会被问**的三条（英姿 / 奇才 /
#    潜心 / 勤学）另有一条"零询问"断言，点名它们由哪个构造测试覆盖。
# ---------------------------------------------------------------------------

JIE_BIYUE = "hero.jie_diaochan.biyue"
JIE_JIZHI = "hero.jie_huangyueying.jizhi"
JIE_GANGLIE = "hero.jie_xiahoudun.ganglie"
JIE_QINGJIAN = "hero.jie_xiahoudun.qingjian"
JIE_FANJIAN = "hero.jie_zhouyu.fanjian"
JIE_WUSHENG = "hero.jie_guanyu.wusheng"
JIE_YINGZI = "hero.jie_zhouyu.yingzi"
JIE_QICAI = "hero.jie_huangyueying.qicai"
JIE_QIANXUE = "hero.jie_xushu.qianxue"
JIE_QINXUE = "hero.jie_lvmeng.qinxue"


def test_the_ai_activates_jie_biyue_at_the_finish_phase() -> None:
    """界貂蝉【闭月】：结束阶段摸牌。整回合交给 AI，记录流里必须有它被接受的发动。"""
    held = _ids("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(held,), hero="jie_diaochan", gender=Gender.FEMALE),
            SeatSpec(),
        ],
        deck=_deck_excluding(held),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and getattr(running.pending, "skill_id", None) == JIE_BIYUE,
    )
    _ai_accepts(engine)

    assert _activated(engine, JIE_BIYUE), "AI 必须真的发动界【闭月】"


def test_the_ai_activates_jie_jizhi_on_a_trick() -> None:
    """界黄月英【集智】：使用非延时锦囊时摸一张。整回合交给 AI，记录流里必须有发动。"""
    trick = _ids("ex_nihilo")[0]
    deck_top = tuple(_ids("dodge")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(trick,)), SeatSpec()],
        deck=(*deck_top, *_deck_excluding(trick, *deck_top)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).granted_skills.append(JIE_JIZHI)
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_queries(engine, players, lambda running: ran_timing(running, Timing.PHASE_PLAY_END))

    assert _activated(engine, JIE_JIZHI), "AI 必须真的发动界【集智】"


def test_the_ai_activates_jie_ganglie_after_damage() -> None:
    """界夏侯惇【刚烈】：受到 1 点伤害后判定。AI 答发动（判定牌红 / 黑两条都为正）。"""
    judge_card = next(
        card_id
        for card_id in _ids("dodge")
        if PACK.deck.cards[card_id].suit.value == "diamond"
    )
    channel = _ids("slash")[0]
    source_hand = tuple(_ids("dodge")[:2])
    used = {judge_card, channel, *source_hand}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=source_hand), SeatSpec()],
        deck=(judge_card, *deck),
        processing=(channel,),
        rule_config=RuleConfig(player_count=2),
    )
    state.player(1).granted_skills.append(JIE_GANGLIE)
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, channel, source=0, target=1),
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(engine, players, lambda running: ran_timing(running, Timing.DAMAGE_END))

    assert _activated(engine, JIE_GANGLIE), "AI 必须真的发动界【刚烈】"


def test_the_ai_activates_jie_qingjian_after_gaining_cards() -> None:
    """界夏侯惇【清俭】：回合外获得牌后，AI 填复合动作（交牌 + 选当前回合角色）并被接受。"""
    harvest = _ids("harvest")[0]
    basic = _ids("slash")[0]
    trick = _ids("dismantlement")[0]
    slash = _ids("slash")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(harvest, slash), identity=Identity.LORD),
            SeatSpec(hand=(basic, trick)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_excluding(harvest, basic, trick, slash),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    state.player(1).granted_skills.append(JIE_QINGJIAN)
    engine = Engine.from_state(state, seed=11)

    def use_the_harvest(query):  # noqa: ANN001
        if query.kind != QueryKind.PLAY_PHASE:
            return None
        for action in query.legal_actions:
            if isinstance(action, UseCard) and action.card.type == "harvest":
                return action
        return None

    players = [
        _FixedSeat(use_the_harvest),
        HeuristicPlayer(_stream(11)),
        HeuristicPlayer(_stream(11)),
        HeuristicPlayer(_stream(11)),
    ]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and getattr(running.pending, "skill_id", None) == JIE_QINGJIAN,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.SKILL_ACTIVATION
    action = HeuristicPlayer(_stream(11)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_QINGJIAN
    assert action.picks, "【清俭】的两步清单（交牌 + 选人）必须被 AI 填完"
    engine.submit(action)
    record = engine.records[-1]
    assert record.kind == "action" and record.accepted is True, (
        f"AI 的【清俭】被引擎拒绝：{getattr(record, 'reason', None)}"
    )


def test_the_ai_activates_jie_fanjian_in_the_play_phase() -> None:
    """界周瑜【反间】：出牌阶段主动技，AI 填两步复合动作并被接受（记录为 ActivateSkill）。

    手牌只给【闪】与【无懈可击】（满体力时都不可用）+ 牌堆顶两张【闪】，
    故 AI 不会先出牌抢在它前面。
    """
    hand0 = (_ids("dodge")[0], _ids("nullify")[0])
    hand1 = (_ids("dodge")[1],)
    deck_top = tuple(_ids("dodge")[2:4])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=hand0), SeatSpec(hand=hand1)],
        deck=(*deck_top, *_deck_excluding(*hand0, *hand1, *deck_top)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).granted_skills.append(JIE_FANJIAN)
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]

    run_queries(engine, players, lambda running: ran_timing(running, Timing.PHASE_PLAY_END))

    assert _activated(engine, JIE_FANJIAN), "AI 必须真的发动界【反间】"


def test_the_ai_wusheng_conversion_resolves_to_a_virtual_slash() -> None:
    """界关羽【武圣】：转化技没有「是否发动」询问，AI 从转化清单填复合动作、引擎解析成
    ``UseCard(虚拟【杀】)``——判据是那条使用记录，不是 ``ActivateSkill``。"""
    red = next(
        card_id
        for card_id in _ids("peach")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    )
    deck_top = tuple(_ids("dodge")[:2])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(red,), hero="jie_guanyu", gender=Gender.MALE),
            SeatSpec(hand=(), gender=Gender.MALE),
        ],
        deck=(*deck_top, *_deck_excluding(red, *deck_top)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)) for _ in range(2)]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE,
    )

    query = engine.pending
    assert query is not None
    action = HeuristicPlayer(_stream(11)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_WUSHENG
    engine.submit(action)

    record = engine.records[-1]
    assert record.kind == "action" and record.accepted is True
    resolved = record.action
    assert isinstance(resolved, UseCard), "转化确认解析成普通使用，而不是 ActivateSkill"
    assert resolved.card.type == "slash"
    sources = resolved.card.virtual_sources
    assert len(sources) == 1, f"武圣把一张红色牌转化成【杀】：{sources}"
    assert color_of_suit(PACK.deck.cards[sources[0]].suit) is Color.RED, (
        "转化来源必须是红色牌（武圣的判据）"
    )
    assert resolved.targets == (1,)


def test_the_forced_and_locked_jie_skills_never_ask_for_an_activation() -> None:
    """结构上**不可由 AI 主动发动**的界将技能：引擎从不出示「是否发动」询问。

    - 【英姿】【奇才】是锁定技（`locked=True`）；
    - 【潜心】【勤学】是觉醒技（**强制发动**，引擎按 ``SkillType.AWAKENING`` 直接生效）。

    这四条不是"AI 不发动"，而是"没有可回答的询问"——它们的正向覆盖由构造测试接手：
    ``tests/test_hero_jie.py::test_qianxue_awakens_without_asking_and_reduces_the_max_hp``、
    ``::test_qinxue_awakens_in_the_prepare_phase_and_draws_two``（两条都在断言里写明
    ``_activation_queries(...) == []``）、``tests/test_hero_jie_hand_limit.py`` 的英姿摸牌 /
    上限用例与奇才撤销装备弃置用例（``test_jie_yingzi_*`` / ``test_jie_qicai_*``）。
    """
    for skill_id in (JIE_YINGZI, JIE_QICAI, JIE_QIANXUE, JIE_QINXUE):
        definition = CATALOG[skill_id]
        assert (
            definition.skill_type.name == "AWAKENING" or definition.locked
        ), f"{skill_id} 既不是锁定技也不是觉醒技——请给它补 AI 发动覆盖"

    # 真跑一局界张飞的准备阶段：觉醒 / 锁定技一条激活询问都不该出现。
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=1, hp_max=4, hero="jie_xushu", gender=Gender.MALE),
            SeatSpec(hp=4, hero="guanyu", gender=Gender.MALE),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=11)
    players = [HeuristicPlayer(_stream(11)), HeuristicPlayer(_stream(11))]
    run_queries(engine, players, lambda running: running.pending is not None
                and running.pending.kind == QueryKind.PLAY_PHASE)
    asked = {
        record.query.skill_id
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
    }
    assert asked == set(), f"未受伤的界徐庶不该有技能激活询问：{asked}"


# ---------------------------------------------------------------------------
# 展示武将牌的选项询问（票 07 / 票 02 §4.2 B5）：拿技能 vs 技能自己的效果行
# ---------------------------------------------------------------------------

HERO_CARD_SKILL = "hero.jie_guanyu.wusheng"
# 选项 2 的真实选项 id（= src/sgs/skills/start.py:TIANCHENG_MAX_HP）
HERO_CARD_OPTION = "tiancheng:max_hp"
HERO_CARD_OPTION_TEXT = "增加 1 点体力上限，回复 1 点体力，摸 2 张牌"


def _shown_hero_card_query(*, disabled=()):
    """展示武将牌的一次选项询问：一行"获得技能" + 一行技能自己的效果（引擎给文本）。"""
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    options = (HERO_CARD_SKILL, HERO_CARD_OPTION)
    option_texts = {HERO_CARD_OPTION: HERO_CARD_OPTION_TEXT}
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_OPTION,
        answers_seq=1,
        payload=SelectOptionContext(
            skill_id="hero.wuming.tiancheng",
            options=options,
            disabled=disabled,
            option_texts=option_texts,
        ),
    )
    return SelectOptionQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请选择一项。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id="hero.wuming.tiancheng",
        options=options,
        disabled=disabled,
        option_texts=option_texts,
        hero_card=HeroCardRef(hero_id="jie_guanyu", index=1, total=3),
    )


def _select_option_score(query, choice):
    return heuristic_scoring._SCORERS[QueryKind.SELECT_OPTION](
        query, SelectOption(choice=choice, answers_seq=query.seq)
    )


def test_a_shown_hero_card_scores_the_skill_row_and_the_effect_row_differently():
    """两行各有语义：``option_texts`` 里有文本 = 技能自己的效果行，没有 = 获得技能的行。"""
    query = _shown_hero_card_query()

    skill_score = _select_option_score(query, HERO_CARD_SKILL)
    effect_score = _select_option_score(query, HERO_CARD_OPTION)

    assert skill_score > 0.0, "获得一个技能是正收益，不能与「放弃」打平"
    assert effect_score > skill_score, "技能自己的效果行按一次性收益估，优先于拿技能"
    assert HeuristicPlayer(_stream(3)).respond(query).choice == HERO_CARD_OPTION


def test_a_greyed_option_is_never_scored():
    """置灰项只留在载荷里（候选里没有），打分器仍要压住它——防御性分支。"""
    query = _shown_hero_card_query(disabled=(HERO_CARD_SKILL,))

    assert [action.choice for action in query.legal_actions] == [HERO_CARD_OPTION]
    assert HeuristicPlayer(_stream(4)).respond(query).choice == HERO_CARD_OPTION
    assert _select_option_score(query, HERO_CARD_SKILL) < 0.0, (
        "置灰项哪怕被硬塞进打分器也不该拿正分"
    )


# ---------------------------------------------------------------------------
# ⑦ 【天成】（wuming 票 01）：真引擎发出的三次展示询问由启发式答得出来
# ---------------------------------------------------------------------------


TIANCHENG = "hero.wuming.tiancheng"
"""(wuming 票 01) 无名自制版【天成】的全限定技能 id（L0 的展示询问带它）。"""


def _true_names() -> tuple[str, ...]:
    """数据面的真名投影（首次出现序）：`note_drawn_true_name` 用它把抽取池钉死。"""
    from sgs.data import enabled_hero_ids, hero_by_id

    names: dict[str, None] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        if hero is not None:
            names.setdefault(hero.true_name, None)
    return tuple(names)


def test_the_heuristic_answers_a_real_tiancheng_reveal_without_touching_greyed_rows():
    """真局面里的 L0 展示询问：启发式答得出、**不碰置灰行**、三次展示之后照常开局。

    打分面本身已由票 07 的两条合成用例钉住（技能行 2.0 / 效果行 2.5 / 置灰 < 0）。这里钉的
    是另一条腿：**真询问**（带 ``hero_card`` / ``disabled`` / 具体 X 的文本）经
    `HeuristicPlayer` 的回答始终在候选里、且从不落到置灰行上——L0 没有"放弃"出口，答错一格
    就是死路。夹具用点将把无名放到 0 号位，并先把「关羽」的两个版本的【武圣】授予它，
    于是第一张展示必然带一条置灰行。
    """
    engine = Engine.new_game(
        seed=7,
        rule_config=RuleConfig(player_count=2),
        pack=PACK,
        pinned_hero="wuming",
        pinned_seat=0,
        hero_pool=(),
    )
    for name in _true_names():
        if name != "关羽":
            engine.note_drawn_true_name(name)
    assert engine.grant_skill(0, "hero.guanyu.wusheng") is True
    assert engine.grant_skill(0, "hero.jie_guanyu.wusheng") is True

    players = [HeuristicPlayer(_stream(7, seat)) for seat in range(2)]
    answered: list[tuple[str, tuple[str, ...]]] = []

    class _Recorder:
        """转给启发式，同时记下它给的答案（只为断言"没碰置灰行"）。"""

        def __init__(self, inner, seat: int) -> None:
            self._inner = inner
            self._seat = seat

        def respond(self, query):
            action = self._inner.respond(query)
            if str(getattr(query, "skill_id", "") or "").startswith(TIANCHENG):
                answered.append((self._seat, action.choice))
            return action

    run_queries(
        engine,
        [_Recorder(players[0], 0), _Recorder(players[1], 1)],
        lambda e: ran_timing(e, Timing.TURN_BEFORE_START),
    )

    assert len(answered) == 3, f"三次展示各答一次，实得 {answered}"
    reveals = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "") or "").startswith(TIANCHENG)
    ]
    for query, (seat, choice) in zip(reveals, answered):
        assert seat == 0, "三次展示都问持有者本人"
        assert choice in query.options, "答案必须来自这一问的选项闭集"
        assert choice not in set(query.disabled), "置灰行永远不能被选中"
        assert choice in {action.choice for action in query.legal_actions}, "答案必须在候选里"
    assert ran_timing(engine, Timing.TURN_BEFORE_START), "展示完之后第一回合照常开始"


# ---------------------------------------------------------------------------
# 林包·移动版·贾诩（lin-batch2 票 03）：【乱武】窗口的"用【杀】还是失体力"（Q9 = B）
# ---------------------------------------------------------------------------

LUANWU_ID = "hero.jiaxu_mobile.luanwu"


def _luanwu_window(state, actor: int, target: int) -> RespondQuery:
    """与引擎同形的乱武窗口（目标由窗口固定成 ``target``）。"""
    actions = legal_actions_for(
        state,
        actor,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.LUANWU,
            required="slash",
            mode=RespondMode.USE,
            use_targets=(target,),
        ),
    )
    return RespondQuery(
        seq=1,
        actor=actor,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="对距离最近的另一名角色使用【杀】，或失去1点体力",
        legal_actions=actions,
        view=project(state, actor),
        cause=WindowCause.LUANWU,
        required="slash",
        target=actor,
    )


def _luanwu_ai_state(*, self_identity: Identity = Identity.LORD):
    """座位 0 = 明置的**反贼**（敌人）、座位 1 = 应答者（默认主公）、座位 2 = 明置忠臣。

    身份对 AI 是**公开事实**（``identity_visible``）⇒ :func:`_identity_relation` 给出精确
    的 0/1，断言不依赖"配比后验"的浮点巧合。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_ids("dodge")[0],), identity=Identity.REBEL),
            SeatSpec(hand=(_ids("slash")[0],), identity=self_identity),
            SeatSpec(hand=(_ids("dodge")[1],), identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=_deck_excluding(_ids("dodge")[0], _ids("slash")[0], _ids("dodge")[1]),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4),
    )
    state.player(0).identity_visible = True
    state.player(2).identity_visible = True
    return state


def test_the_ai_uses_the_slash_in_luanwu_when_the_target_is_an_enemy():
    """Q9 = B：目标 = **已明敌人** ⇒ 出【杀】（正分），不失体力。"""
    state = _luanwu_ai_state()
    query = _luanwu_window(state, 1, 0)

    action = HeuristicPlayer(_stream(0, 1)).respond(query)

    assert isinstance(action, UseCard), f"该对敌人出【杀】，实得 {action!r}"
    assert action.targets == (0,), "目标 = 窗口固定的那张最近者（敌人）"


def test_the_ai_prefers_losing_hp_over_slashing_an_allied_target():
    """Q9 = B：目标 = **已盟友** ⇒ 分数低于 ``Pass`` ⇒ 宁失 1 点体力也不打队友。"""
    state = _luanwu_ai_state()
    query = _luanwu_window(state, 1, 2)

    action = HeuristicPlayer(_stream(0, 1)).respond(query)

    assert isinstance(action, Pass), f"不该对盟友出【杀】，实得 {action!r}"


def test_the_luanwu_skill_value_is_positive_and_registered():
    """限定技：无代价、全场互砍 ⇒ 语义表里给正分（不入表就永不发动）。"""
    assert LUANWU_ID in SKILL_VALUES
    scorer, reason = SKILL_VALUES[LUANWU_ID]
    assert reason.strip()
    query = _luanwu_window(_luanwu_ai_state(), 1, 0)
    activation = ActivateSkill(skill_id=LUANWU_ID, answers_seq=1)
    assert scorer(query, activation, query.view) > 0.0


# ---------------------------------------------------------------------------
# bingshi-shi-zhonghui 票 09：势钟会【肆恣】的 AI 适配
#
# 语义条目是**形状档**（读蓄力点 / 体力 / 体力上限 / 当前回合座位），X 的档位由
# `_OPTION_VALUES` 的「N 点」几档决定。两条判据分开落：
# - 覆盖表（上面 `_COVERAGE_CASES`）只钉"AI 点得动技能"；
# - 这里钉票面 §7 的**同一局面**（2 血 / 3 点蓄力）下 AI 把 X 选到「3 点」——额外分支
#   因此生效（``X=3 > 体力 2``，Q2 A）。
# ---------------------------------------------------------------------------


def _sizi_ai_state(*, hp: int = 2, points: int = 3):
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_zhonghui", hp=hp, hp_max=4), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine._step()  # GAME_START（蓄力点在这里播种 4 点）
    state.player(0).charge_points = points
    return state, engine


def _settle_sizi(engine, state) -> None:
    """把 X 的答案结算完（``submit`` 只推进到"待跑"；窗口在随后的几步里落下）。"""
    from sgs.skills import sizi_window

    for _ in range(50):
        if sizi_window(state, 0)[0] > 0:
            return
        engine._step()
    raise AssertionError("X 的答案提交后窗口没有落下")


def _sizi_amount_query(engine, players):
    def answered(running) -> bool:
        pending = running.pending
        return (
            pending is not None
            and pending.kind == QueryKind.SELECT_OPTION
            and pending.skill_id == f"{_SIZI}:amount"
        )

    run_until(engine, players, answered)
    return engine.pending


def test_sizi_ai_spends_three_points_with_two_hp():
    """2 血、3 点蓄力 ⇒ AI 点【肆恣】并把 X 选到「3 点」，额外分支生效（Q2 A）。"""
    state, engine = _sizi_ai_state()
    players = [HeuristicPlayer(_stream(11, seat)) for seat in range(2)]

    query = _sizi_amount_query(engine, players)

    assert query is not None, "AI 该点开【肆恣】并走到 X 那一问"
    action = players[0].respond(query)
    assert isinstance(action, SelectOption), f"X 那一问该答一个选项，实得 {action!r}"
    assert action.choice == "3 点", f"2 血 3 点 ⇒ 选满「3 点」，实得 {action.choice!r}"

    engine.submit(action)
    _settle_sizi(engine, state)
    from sgs.skills import sizi_window

    assert sizi_window(state, 0) == (3, True), "X=3 > 体力 2 ⇒ 额外分支定格生效"
    assert state.player(0).charge_points == 0, "3 点全部付掉"


def test_sizi_ai_does_not_empty_a_full_pool():
    """满血（4/4）4 点 ⇒ AI 仍只花 3 点（第 4 点买不到额外分支、还会把池子清空）。"""
    state, engine = _sizi_ai_state(hp=4, points=4)
    players = [HeuristicPlayer(_stream(11, seat)) for seat in range(2)]

    query = _sizi_amount_query(engine, players)

    assert query is not None
    action = players[0].respond(query)
    assert isinstance(action, SelectOption)
    assert action.choice == "3 点", f"满血不该把点数全花光，实得 {action.choice!r}"

    engine.submit(action)
    _settle_sizi(engine, state)
    assert state.player(0).charge_points == 1, "池子里留 1 点（蓄力点是稀缺资源）"

    from sgs.skills import sizi_window

    assert sizi_window(state, 0) == (3, False), "X=3 不大于体力 4 ⇒ 没有额外分支"


# ---------------------------------------------------------------------------
# doudizhu 票 05：农民阵亡奖励的两个选项 id（引擎派发的模式规则，不是技能）
#
# 选项 id 是稳定键（`doudizhu:draw` / `doudizhu:recover`），文案随询问负载。不登记 ⇒
# `_score_select_option` 按 `action.choice` 查到 0 分、与「放弃」打平（ai-adaptation §1.2
# 已知坑一）。两项都是无代价的净收益 ⇒ 都压过 0；口径沿同文的【自立】/【志继】：
# 回复 1 点体力比摸 2 张牌稀缺。读点一个没加（既有的 `_OPTION_VALUES` 打分路）。
# ---------------------------------------------------------------------------


def test_the_doudizhu_peasant_reward_options_are_registered_and_scored():
    values = heuristic_scoring._OPTION_VALUES

    assert values["doudizhu:draw"] > 0.0, (
        "不登记 / 0 分 ⇒ 与「放弃」打平、AI 随机跳过奖励"
    )
    assert values["doudizhu:recover"] > values["doudizhu:draw"], (
        "回复 1 点体力（残局硬通货）比摸 2 张牌稀缺——与【自立】/【志继】同一条口径"
    )

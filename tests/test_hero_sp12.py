"""SP武将组12·王元姬（sp12-wangyuanji 票 01）：【谦冲】/【尚俭】+ 两条 ☆ 派生。

口径 = 用户 2026-12-16 签的 Q1–Q5（票面 ``.scratch/sp12-wangyuanji/issues/01-wangyuanji.md``
§0.2）：

- **Q1 = 本阶段**：② 的豁免只在本出牌阶段内有效（`PHASE_PLAY_END` 簿记段清零）；
- **Q2 = 本仓「失去牌」判据**：用装备牌**不算**失去、被顶掉的旧装备算 1 张；
- **Q3 = 锁定技 + 强制摸牌**：【尚俭】不问、满足条件直接摸；
- **Q4 = 「无次数限制」也放开【酒】**：挂 `COUNT_LIMIT` ⇒ `None`；
- **Q5 = 空装备区**：① 两个条件都不成立、② 照常触发。

三条断言的形状：**声明面**（锁定 / 钩子 / 步骤 / 修饰点 / 派生）、**引擎真路径**
（`Engine` + 脚本参与者，不手写结算）、**产品读口**（`visible_snapshot` 的 `hero_tags`、
`sgs_web.descriptions` 的文案、`sgs.skills.reuse.REUSE` 的登记）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（幂等；与 `test_web.py` 同一写法）。"""
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    Identity,
    RuleConfig,
    card_category,
    load_content_pack,
    load_heroes,
)
from sgs.effects import check_count, check_targets  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.skills import (  # noqa: E402
    CATALOG,
    QIANCHONG,
    SHANGJIAN,
    WANGYUANJI_MINGZHE,
    WANGYUANJI_WEIMU,
    qianchong_chosen_type,
    resolve_instances,
    shangjian_lost_count,
)
from sgs.skills import hero_sp12  # noqa: E402
from sgs.skills.reuse import REUSE, SAME_TEXT_TIER  # noqa: E402
from sgs.skills.move_after import MoveEvent  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    EndPhase,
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
from sgs.timing import Timing  # noqa: E402
from sgs_web.descriptions import SKILL_DESCRIPTIONS  # noqa: E402
from sgs_web.projection import visible_snapshot  # noqa: E402

from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
HERO = "wangyuanji"

SLASH = cards_of_type(PACK, "slash")[0]
SNATCH = cards_of_type(PACK, "snatch")[0]
DODGES = tuple(cards_of_type(PACK, "dodge")[:4])

# 装备牌：一张黑（双股剑）、一张红（麒麟弓）——颜色判据只读数据面
BLACK_EQUIP = 29
RED_EQUIP = 8
assert card_category(PACK.pack_id, PACK.deck.cards[BLACK_EQUIP].type).value == "equipment"
assert card_category(PACK.pack_id, PACK.deck.cards[RED_EQUIP].type).value == "equipment"


# ---------------------------------------------------------------------------
# 公共垫片
# ---------------------------------------------------------------------------


def _seats(
    count: int,
    *,
    hand=(),
    equip=(),
    hp: int = 3,
    others_hand=(),
    lord_seat: int = 0,
) -> list[SeatSpec]:
    """座位 0 = 王元姬，其余是普通武将（身份按 4 人构成表给，否则引擎扫不到主公）。

    4 人局在身份模式里，距离 0↔2 为 2 ⇒ 出牌阶段能测"够不着"。``lord_seat`` 决定先手
    （身份局的先手 = 主公座位），用来测"别人的回合里触发"那一档。
    """
    heroes = ("guanyu", "zhangfei", "caocao")
    fillers = (Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE)
    identities: list[Identity] = []
    rest = iter(fillers)
    for index in range(count):
        identities.append(Identity.LORD if index == lord_seat else next(rest))
    specs: list[SeatSpec] = []
    for index in range(count):
        if index == 0:
            specs.append(
                SeatSpec(
                    hero=HERO,
                    hp=hp,
                    hp_max=max(hp, 3),
                    hand=tuple(hand),
                    equip=tuple(equip),
                    identity=identities[0],
                )
            )
            continue
        specs.append(
            SeatSpec(
                hero=heroes[(index - 1) % len(heroes)],
                hp=4,
                hp_max=4,
                hand=tuple(others_hand),
                identity=identities[index],
            )
        )
    return specs


def _state(*, seats, turn_seat: int = 0, phase=None):
    used = {
        card
        for spec in seats
        for card in (*spec.hand, *spec.equip, *spec.judge)
    }
    return build_state(
        pack=PACK,
        seats=list(seats),
        deck=deck_excluding(PACK, *sorted(used)),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=len(seats)),
    )


def _derived_ids(state, seat: int = 0) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == seat
    }


def _write_type(state, label: str, seat: int = 0) -> None:
    """把"本阶段所选大类"直接写进位段（引擎路径见 `test_qianchong_asks_...`）。"""
    code = hero_sp12._QIANCHONG_TYPE_CODES[label]
    hero_sp12._write(
        state,
        seat,
        QIANCHONG,
        set_mask=code << hero_sp12._QIANCHONG_TYPE_SHIFT,
        clear_mask=hero_sp12._QIANCHONG_TYPE_MASK,
    )


class _Yuanji:
    """王元姬这一桌的脚本参与者：记询问，只开"答题 / 用这张牌 / 弃牌"三个开关。"""

    def __init__(
        self,
        *,
        choice: str | None = None,
        use_card: int | None = None,
        use_target: int | None = None,
    ) -> None:
        self.choice = choice
        self.use_card = use_card
        self.use_target = use_target
        self.queries: list = []
        self.type_queries: list = []
        self.play_queries: list = []
        self.used = False

    def respond(self, query):
        self.queries.append(query)
        kind = str(getattr(query.kind, "value", query.kind))
        skill = str(getattr(query, "skill_id", "") or "")
        if kind == "SELECT_OPTION" and skill.endswith(":type"):
            self.type_queries.append(query)
            if self.choice is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and str(action.choice) == self.choice:
                        return action
        if kind == "PLAY_PHASE":
            self.play_queries.append(query)
            if self.use_card is not None:
                for action in query.legal_actions:
                    if (
                        not isinstance(action, UseCard)
                        or action.card.card_id != self.use_card
                    ):
                        continue
                    if self.use_target is not None and action.targets != (self.use_target,):
                        continue
                    self.use_card = None
                    self.used = True
                    return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
            return query.legal_actions[0]
        if kind == "DISCARD":
            picks = [
                action for action in query.legal_actions if isinstance(action, SelectCards)
            ]
            if picks:
                return max(picks, key=lambda action: len(action.cards))
        for action in query.legal_actions:
            if isinstance(action, (EndPhase, Pass)):
                return action
        return query.legal_actions[0]


class _Scripted:
    """先跑自己的 handler，返回 ``None`` 时退到最小应答。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = PassPlayer()
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _drive(
    seats,
    *,
    players=None,
    stop=None,
    choice: str | None = None,
    use_card: int | None = None,
    use_target: int | None = None,
    other_use_card: int | None = None,
    other_target: int | None = None,
):
    """跑到**第一个回合结束**（引擎的回合环总从「回合开始」跑，构造的 ``phase`` 不跳阶段）。"""
    state = _state(seats=seats)
    engine = Engine.from_state(state, seed=7)
    if players is None:
        players = [
            _Yuanji(choice=choice, use_card=use_card, use_target=use_target)
            for _ in seats
        ]
    if other_use_card is not None:
        lord = next(
            player.seat for player in state.players if player.identity is Identity.LORD
        )
        assert lord != 0, "前提：先手（主公）不是王元姬，用来测「别人的回合」"
        players[lord] = _Yuanji(use_card=other_use_card, use_target=other_target)
    run_queries(
        engine,
        players,
        stop or (lambda e: ran_timing(e, Timing.TURN_END) or e.finished),
        limit=20_000,
    )
    return engine, players


def _session(engine) -> SimpleNamespace:
    return SimpleNamespace(engine=engine, human_seat=0, pack=PACK)


def _tags(engine, seat: int = 0) -> list[dict]:
    return visible_snapshot(_session(engine))["players"][seat]["hero_tags"]


# ---------------------------------------------------------------------------
# 声明面 + 数据面
# ---------------------------------------------------------------------------


def test_wangyuanji_is_in_the_sp12_table_with_two_skills_and_two_derived() -> None:
    heroes = {hero.id: hero for hero in load_heroes("sp12").heroes}
    assert HERO in heroes, "sp12 表里没有王元姬"
    hero = heroes[HERO]
    assert (hero.name, hero.true_name, hero.hp_max) == ("王元姬", "王元姬", 3)
    assert str(hero.kingdom) == "Kingdom.WEI" and str(hero.gender) == "Gender.FEMALE"
    assert hero.version == "sp12" and hero.enabled is True
    granted = {skill.id: skill.granted_by for skill in hero.skills}
    assert granted == {
        "qianchong": None,
        "shangjian": None,
        "weimu": "qianchong",
        "mingzhe": "qianchong",
    }, "两条 ☆ 派生必须挂 granted_by（源 = 谦冲），否则武将牌自己就产出它们"


def test_qianchong_is_a_locked_derivation_plus_one_option_step() -> None:
    definition = CATALOG[QIANCHONG]
    assert definition.locked is True, "牌面写锁定技 ⇒ 不问「是否发动」"
    assert [(hook.timing, hook.bookkeeping) for hook in definition.hooks] == [
        (Timing.PHASE_PLAY_START, False),
        (Timing.PHASE_PLAY_END, True),
    ], "② 在出牌阶段开始时问、阶段末用簿记段清"
    assert [derived.skill_id for derived in definition.derived_skills] == [
        WANGYUANJI_WEIMU,
        WANGYUANJI_MINGZHE,
    ]
    flow = hero_sp12.QIANCHONG_FLOW
    assert len(flow.steps) == 1
    step = flow.steps[0]
    assert type(step).__name__ == "PickOption" and step.key == "type"
    assert step.options == hero_sp12.QIANCHONG_TYPE_OPTIONS == ("基本牌", "锦囊牌", "装备牌")
    assert step.optional is False, "牌面没有「可以」⇒ 必答、没有放弃出口"
    assert [modifier.point.name for modifier in definition.modifiers] == [
        "COUNT_LIMIT",
        "TARGET_RANGE_EXEMPT",
    ]


def test_shangjian_is_a_locked_forced_segment_with_two_bookkeeping_hooks() -> None:
    definition = CATALOG[SHANGJIAN]
    assert definition.locked is True, "Q3：按素材实现为锁定技"
    hooks = {hook.timing: hook for hook in definition.hooks}
    assert set(hooks) == {Timing.MOVE_AFTER, Timing.PHASE_FINISH, Timing.TURN_START}
    assert hooks[Timing.PHASE_FINISH].forced is True
    assert hooks[Timing.PHASE_FINISH].bookkeeping is False, "真效果不进簿记档（要进顺序面）"
    assert hooks[Timing.MOVE_AFTER].bookkeeping is True
    assert hooks[Timing.TURN_START].bookkeeping is True
    assert definition.flow is None, "强制段没有流水线：满足条件直接摸"


def test_the_descriptions_cover_the_four_skills() -> None:
    for skill_id in (QIANCHONG, SHANGJIAN, WANGYUANJI_WEIMU, WANGYUANJI_MINGZHE):
        assert skill_id in SKILL_DESCRIPTIONS, f"descriptions.json 缺 {skill_id}"
    assert "空装备区" in SKILL_DESCRIPTIONS[QIANCHONG]
    assert "强制摸牌" in SKILL_DESCRIPTIONS[SHANGJIAN]


def test_the_two_derived_skills_are_registered_as_same_text_reuse() -> None:
    assert REUSE[WANGYUANJI_WEIMU].source == "hero.jiaxu_mobile.weimu"
    assert REUSE[WANGYUANJI_WEIMU].tier == SAME_TEXT_TIER
    assert REUSE[WANGYUANJI_MINGZHE].source == "hero.zhugejin.mingzhe"
    assert REUSE[WANGYUANJI_MINGZHE].tier == SAME_TEXT_TIER


# ---------------------------------------------------------------------------
# §1 谦冲 ① —— 视为拥有（Q5：空集两个条件都不成立）
# ---------------------------------------------------------------------------


def test_qianchong_derives_weimu_while_every_equipment_card_is_black() -> None:
    state = _state(seats=_seats(4, equip=(BLACK_EQUIP,)))
    assert WANGYUANJI_WEIMU in _derived_ids(state)
    assert WANGYUANJI_MINGZHE not in _derived_ids(state)


def test_qianchong_derives_mingzhe_while_every_equipment_card_is_red() -> None:
    state = _state(seats=_seats(4, equip=(RED_EQUIP,)))
    assert WANGYUANJI_MINGZHE in _derived_ids(state)
    assert WANGYUANJI_WEIMU not in _derived_ids(state)


def test_qianchong_derives_nothing_while_the_equip_zone_is_empty() -> None:
    """Q5：空装备区 ⇒ 两个条件**都不成立**（一手：移动版官方攻略）。"""
    state = _state(seats=_seats(4))
    assert WANGYUANJI_WEIMU not in _derived_ids(state)
    assert WANGYUANJI_MINGZHE not in _derived_ids(state)


def test_qianchong_derives_nothing_while_the_colours_are_mixed() -> None:
    state = _state(seats=_seats(4, equip=(BLACK_EQUIP, RED_EQUIP)))
    assert WANGYUANJI_WEIMU not in _derived_ids(state)
    assert WANGYUANJI_MINGZHE not in _derived_ids(state)


def test_the_derived_skills_follow_the_equipment_continuously() -> None:
    """① 是连续型（没有触发时机）：装备区一变，派生立刻在 / 不在。"""
    state = _state(seats=_seats(4, equip=(BLACK_EQUIP,)))
    assert WANGYUANJI_WEIMU in _derived_ids(state)
    state.player(0).equip.append(RED_EQUIP)
    assert WANGYUANJI_WEIMU not in _derived_ids(state), "混色 ⇒ 帷幕当场消失"
    state.player(0).equip.remove(RED_EQUIP)
    assert WANGYUANJI_WEIMU in _derived_ids(state), "回到全黑 ⇒ 又回来"


# ---------------------------------------------------------------------------
# §1 谦冲 ② —— 出牌阶段开始时三选一（引擎真路径）
# ---------------------------------------------------------------------------


def test_qianchong_asks_the_card_type_when_the_equip_zone_is_empty() -> None:
    engine, players = _drive(_seats(4, hand=(SLASH,)), choice="基本牌")

    queries = players[0].type_queries
    assert len(queries) == 1, f"空装备区 ⇒ 出牌阶段开始时问一次：{queries}"
    assert [str(a.choice) for a in queries[0].legal_actions if isinstance(a, SelectOption)] == [
        "基本牌",
        "锦囊牌",
        "装备牌",
    ]
    assert not any(isinstance(a, Pass) for a in queries[0].legal_actions), "必答、没有放弃"
    # Q1：本阶段结束后豁免消失
    assert qianchong_chosen_type(engine.state, 0) is None


def test_qianchong_asks_the_card_type_when_the_colours_are_mixed() -> None:
    engine, players = _drive(
        _seats(4, hand=(SLASH,), equip=(BLACK_EQUIP, RED_EQUIP)), choice="锦囊牌"
    )
    assert len(players[0].type_queries) == 1


def test_qianchong_does_not_ask_while_the_equip_is_single_coloured() -> None:
    engine, players = _drive(_seats(4, hand=(SLASH,), equip=(BLACK_EQUIP,)), choice="基本牌")
    assert players[0].type_queries == [], "① 成立 ⇒ ② 连选项步都不产生"


def test_qianchong_basic_cards_reach_a_target_outside_the_attack_range() -> None:
    """Q1 的正面：选了基本牌 ⇒ 本阶段【杀】能打到距离 2 的座位（引擎真候选）。"""
    engine, players = _drive(_seats(4, hand=(SLASH,)), choice="基本牌")

    play = players[0].play_queries
    assert play, "出牌阶段真的开过"
    far = [
        action
        for action in play[0].legal_actions
        if isinstance(action, UseCard)
        and action.card.card_id == SLASH
        and action.targets == (2,)
    ]
    assert far, "【杀】必须能指向距离 2 的座位（无距离限制）"


def test_qianchong_equipment_type_grants_nothing() -> None:
    """对照：选装备牌 ⇒ 距离照样够不着（装备牌本来就没有距离与次数限制）。"""
    engine, players = _drive(_seats(4, hand=(SLASH,)), choice="装备牌")
    play = players[0].play_queries
    far = [
        action
        for action in play[0].legal_actions
        if isinstance(action, UseCard) and action.card.card_id == SLASH and action.targets == (2,)
    ]
    assert not far, "选装备牌不该让【杀】够得着"


def test_qianchong_lifts_the_slash_count_and_the_wine_limit() -> None:
    """Q4：【杀】与【酒】同属基本牌 ⇒ 次数上限一起放开（`check_count` 读同一条修饰器）。"""
    state = _state(seats=_seats(4, hand=(SLASH,)), turn_seat=0, phase=Phase.PLAY)
    slash = state.card(SLASH)
    state.player(0).card_use_counts["slash"] = 1
    assert check_count(state, 0, slash) is True, "前提：没有豁免时第二次【杀】超上限"

    _write_type(state, "基本牌")
    assert check_count(state, 0, slash) is False, "选了基本牌 ⇒ 不再受次数上限约束"
    assert qianchong_chosen_type(state, 0) == "基本牌"


def test_qianchong_trick_type_lifts_the_rated_distance() -> None:
    """锦囊 ⇒ 额定距离 1 的【顺手牵羊】能指向距离 2 的座位。"""
    state = _state(
        seats=_seats(4, hand=(SNATCH,), others_hand=(DODGES[0],)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    snatch = state.card(SNATCH)
    assert 2 not in check_targets(state, 0, snatch), "前提：额定的距离 1 够不着 2 号位"

    _write_type(state, "锦囊牌")
    assert 2 in check_targets(state, 0, snatch), "选了锦囊牌 ⇒ 无距离限制"


def test_qianchong_does_not_leak_to_other_seats() -> None:
    """修饰器链遍历全体实例 ⇒ 必须自校"是我的使用"（否则替别人放行）。"""
    state = _state(
        seats=_seats(4, hand=(SLASH,), equip=(BLACK_EQUIP,)),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    _write_type(state, "基本牌")
    state.player(1).card_use_counts["slash"] = 1
    assert check_count(state, 1, state.card(SLASH)) is True, "别人没有这条豁免"


# ---------------------------------------------------------------------------
# §2 尚俭 —— 计数 / 强制摸牌 / 门槛
# ---------------------------------------------------------------------------


def _no_loss() -> None:
    """占位：`_drive` 的默认参与者已经是最小应答。"""


def test_shangjian_draws_the_number_of_cards_lost_this_turn() -> None:
    """一整个回合：手牌 3 → 摸 2 → 弃 2 → 结束阶段摸 2（N = 本回合失去的牌数）。"""
    engine, _players = _drive(_seats(4, hand=DODGES[:3], hp=3))

    assert shangjian_lost_count(engine.state, 0) == 2, (
        "摸牌后 5 张、体力 3 ⇒ 弃 2 张，两张都算「本回合失去的牌」"
    )
    assert len(engine.state.player(0).hand) == 5, "弃 2 张之后又摸回 2 张"


def test_shangjian_is_silent_when_nothing_was_lost() -> None:
    engine, _players = _drive(_seats(4, hand=DODGES[:1], hp=3))
    assert shangjian_lost_count(engine.state, 0) == 0
    assert len(engine.state.player(0).hand) == 3, "N = 0 ⇒ 整段不发生（连摸 0 张都没有）"


def test_shangjian_is_silent_when_the_losses_exceed_the_hp() -> None:
    engine, _players = _drive(_seats(4, hand=DODGES[:3], hp=1))
    assert shangjian_lost_count(engine.state, 0) == 4, "摸牌后 5 张、体力 1 ⇒ 弃 4 张"
    assert len(engine.state.player(0).hand) == 1, "N > 体力 ⇒ 不摸"


def test_shangjian_does_not_count_using_an_equipment_card() -> None:
    """Q2：使用装备牌**不算**失去（整条使用链末态仍在自己装备区）⇒ 只数弃掉的 1 张。"""
    engine, players = _drive(
        _seats(4, hand=(BLACK_EQUIP, DODGES[0], DODGES[1]), hp=3),
        players=None,
        use_card=BLACK_EQUIP,
    )
    assert players[0].used, "前提：真的把那张装备牌用掉了"
    assert engine.state.player(0).equip == [BLACK_EQUIP], "前提：装备牌进了装备区"
    assert shangjian_lost_count(engine.state, 0) == 1, (
        "用装备牌不算失去 ⇒ 只有弃牌阶段弃的那 1 张；算的话这里会是 2"
    )
    assert len(engine.state.player(0).hand) == 4, "弃 1 张后摸回 1 张"


def test_shangjian_counts_a_replaced_equipment_as_one_loss() -> None:
    """Q2 的另一半：被顶掉的旧装备**算** 1 张（新装备离开手牌不算）。"""
    engine, players = _drive(
        _seats(4, hand=(RED_EQUIP, DODGES[0]), equip=(BLACK_EQUIP,), hp=3),
        use_card=RED_EQUIP,
    )
    assert players[0].used, "前提：真的用第二件装备顶掉了第一件"
    assert engine.state.player(0).equip == [RED_EQUIP]
    assert shangjian_lost_count(engine.state, 0) == 1, (
        "旧装备离开装备区 ⇒ 1 张；用装备牌本身不算 ⇒ 一共就是 1"
    )
    assert len(engine.state.player(0).hand) == 4, "摸 2 用 1 弃 0 ⇒ 3，再摸 1 ⇒ 4"


def test_shangjian_triggers_in_another_seats_turn() -> None:
    """「任一角色的结束阶段」：别人回合里我被拆掉一张，轮到**别人的结束阶段**照样摸。"""
    engine, _players = _drive(
        _seats(
            4,
            hand=DODGES[:3],
            others_hand=(SNATCH,),
            lord_seat=1,
        ),
        players=None,
        other_use_card=SNATCH,
        other_target=0,
    )
    assert shangjian_lost_count(engine.state, 0) == 1, (
        "座位 1 的【顺手牵羊】拿走我一张手牌 ⇒ 算我本回合失去 1 张"
    )
    assert len(engine.state.player(0).hand) == 3, "被拿走 1 张（3 → 2），结束阶段摸回 1 张"


# ---------------------------------------------------------------------------
# 显示组件（用户点名的三个）
# ---------------------------------------------------------------------------


def test_badge_shows_the_derived_skill_while_the_equip_is_single_coloured() -> None:
    engine, _players = _drive(
        _seats(4, hand=(SLASH,), equip=(BLACK_EQUIP,)),
        stop=lambda e: ran_timing(e, Timing.PHASE_PLAY_START) or e.finished,
    )
    tags = _tags(engine)
    assert {"tag": "qianchong_weimu", "label": "谦冲：帷幕"} in tags
    assert all(tag["tag"] != "qianchong_mingzhe" for tag in tags)


def test_badge_shows_the_chosen_type_after_the_answer() -> None:
    engine = Engine.from_state(_state(seats=_seats(4, hand=(SLASH,))), seed=7)
    player = _Yuanji(choice="锦囊牌")
    players = [player] + [_Yuanji() for _ in range(3)]
    run_queries(
        engine,
        players,
        lambda e: qianchong_chosen_type(e.state, 0) is not None or e.finished,
        limit=20_000,
    )
    assert player.type_queries, "前提：真的问了类型"
    assert {"tag": "qianchong_type", "label": "锦囊牌：无次数距离限制"} in _tags(engine)
    assert all(tag["tag"] != "qianchong_weimu" for tag in _tags(engine))


def test_badge_hides_the_type_chip_when_the_play_phase_ends() -> None:
    """Q1：本阶段一结束，那条 chip 当场消失（派生段清空 ⇒ 下一次投影不画）。"""
    engine, _players = _drive(_seats(4, hand=(SLASH,)), choice="基本牌")
    assert qianchong_chosen_type(engine.state, 0) is None
    assert all(tag["tag"] != "qianchong_type" for tag in _tags(engine))


def test_badge_shows_the_lost_count_of_this_turn() -> None:
    engine = Engine.from_state(_state(seats=_seats(4, hand=DODGES[:3], hp=3)), seed=7)
    assert {"tag": "shangjian", "label": "尚俭：0"} in _tags(engine), "开局恒显 0"
    players = [_Yuanji() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    assert {"tag": "shangjian", "label": "尚俭：2"} in _tags(engine)


def test_the_ai_picks_a_positive_card_type_for_qianchong() -> None:
    """AI 读点（`docs/agents/ai-adaptation.md` §1 第 3 条）：三选一拿到**正的选项分**。

    选项 id 是中文，分数住在 `_OPTION_VALUES` 的三条（基本牌 1.5 / 锦囊牌 1.2 / 装备牌 0.2）。
    不登记的话它落 0 分、与"放弃"打平，AI 会静默不选——本用例钉住"AI 真的选得出"。
    """
    from sgs.agents import HeuristicPlayer
    from sgs.engine import ai_stream

    engine = Engine.from_state(_state(seats=_seats(4, hand=(SLASH,))), seed=7)
    players = [_Yuanji() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(getattr(e.pending, "skill_id", "")).endswith(":type"),
        limit=20_000,
    )
    action = HeuristicPlayer(ai_stream(7, 0)).respond(engine.pending)
    assert isinstance(action, SelectOption), f"AI 该答选项步，实得 {action!r}"
    assert str(action.choice) == "基本牌", "基本牌那一档分最高（【杀】同时解距离与次数）"


# ---------------------------------------------------------------------------
# ☆【明哲】：回合外才生效 / 在「进入处理区」那一刻问 / 顶替按新装备的颜色判
# ---------------------------------------------------------------------------


def _red(*, card_type: str | None = None) -> int:
    from sgs.data import color_of_suit

    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit).value == "red"
        and (card_type is None or card.type == card_type)
    )


class _MingzheDriver:
    """明哲这一桌的脚本：按需用一张牌 / 打出这张牌 / 对指定技能答"发动"。"""

    def __init__(self, *, use_card=None, play_card=None, activate=()) -> None:
        self.use_card = use_card
        self.play_card = play_card
        self.activate = tuple(activate)
        self.queries: list = []
        self.activated: list[str] = []
        self.used = False
        self.played = False

    def respond(self, query):
        self.queries.append(query)
        kind = str(getattr(query.kind, "value", query.kind))
        skill = str(getattr(query, "skill_id", "") or "")
        if kind == "SKILL_ACTIVATION" and skill in self.activate:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    self.activated.append(skill)
                    return action
        if kind == "PLAY_PHASE" and self.use_card is not None:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.use_card:
                    self.use_card = None
                    self.used = True
                    return action
        if kind == "RESPOND" and self.play_card is not None:
            for action in query.legal_actions:
                if isinstance(action, PlayCard) and action.card.card_id == self.play_card:
                    self.play_card = None
                    self.played = True
                    return action
        for action in query.legal_actions:
            if isinstance(action, (EndPhase, Pass)):
                return action
        return query.legal_actions[0]


def test_mingzhe_does_not_fire_inside_my_own_turn() -> None:
    """2026-12-16 报障：回合内用红色牌**不该**问【明哲】（「回合外」= 自己的回合外）。"""
    red_slash = _red(card_type="slash")
    seats = _seats(4, hand=(red_slash,), equip=(RED_EQUIP,))
    engine = Engine.from_state(_state(seats=seats), seed=7)
    players = [_MingzheDriver(use_card=red_slash)] + [_MingzheDriver() for _ in range(3)]
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    assert players[0].used, "前提：王元姬真的在自己的出牌阶段用出了一张红【杀】"
    asked = [
        query
        for query in players[0].queries
        if str(getattr(query, "skill_id", "")) == WANGYUANJI_MINGZHE
    ]
    assert asked == [], "回合内不触发（旧实现漏了「回合外」那道闸，回合内也会问）"


def test_mingzhe_asks_when_the_card_enters_processing() -> None:
    """回合外**打出**一张红【杀】⇒ 在「进入处理区」那一刻问，而不是等【南蛮】结算完。"""
    barbarian = tuple(cards_of_type(PACK, "barbarian_invasion"))[0]
    red_slash = _red(card_type="slash")
    seats = [
        SeatSpec(hero="guanyu", hp=4, hp_max=4, hand=(barbarian,), identity=Identity.LORD),
        SeatSpec(hero=HERO, hp=3, hp_max=3, hand=(red_slash,), equip=(RED_EQUIP,),
                 identity=Identity.LOYALIST),
        SeatSpec(hero="zhangfei", hp=4, hp_max=4, identity=Identity.REBEL),
        SeatSpec(hero="caocao", hp=4, hp_max=4, identity=Identity.RENEGADE),
    ]
    engine = Engine.from_state(_state(seats=seats, turn_seat=0), seed=7)
    players = [_MingzheDriver(use_card=barbarian), _MingzheDriver(
        play_card=red_slash, activate=(WANGYUANJI_MINGZHE,)
    ), _MingzheDriver(), _MingzheDriver()]
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    yu = players[1]
    assert yu.played, "前提：王元姬在回合外打出了那张红【杀】"
    asked = [
        query
        for query in yu.queries
        if str(getattr(query, "skill_id", "")) == WANGYUANJI_MINGZHE
    ]
    assert asked, "回合外打出红色牌 ⇒【明哲】必须被问"
    assert yu.activated == [WANGYUANJI_MINGZHE], "真的发动了（摸一张）"
    damage = [
        record.seq
        for record in engine.records
        if getattr(record, "delta_type", None) == "hp_change"
    ]
    assert damage, "前提：【南蛮】真的造成了伤害"
    assert asked[0].seq < min(damage), (
        "【明哲】要打出的牌**进处理区**那一刻就问；旧实现等到整次结算跑完才问"
    )


def test_the_replacement_counts_the_new_equipments_colour() -> None:
    """顶替那一档（2026-12-16 用户口径）：只按**新用出的那张装备牌**的颜色判。

    - 红装备（朱雀羽扇那一档 ⇒ 这里取任意红色装备）⇒ 算「因使用而失去一张红色牌」；
    - 黑装备（古锭刀那一档）⇒ 不算；
    - **被顶掉的旧装备**（红色）不算：它的移动原因是 ``LOSE`` 且没有操使者 = 顶替，
      不是弃置。
    """
    from sgs.data import color_of_suit
    from sgs.skills import move_after as ma
    from sgs.skills.catalog import MATCH_OWNER_KEY

    state = _state(seats=_seats(4, equip=(RED_EQUIP,), hand=(BLACK_EQUIP,)))
    state.turn_seat = 1  # 回合外
    host = SimpleNamespace(state=state)

    def frame_for(card_id: int) -> SimpleNamespace:
        return SimpleNamespace(
            data={
                MATCH_OWNER_KEY: 0,
                "source": 0,
                "from_hand": True,
                "card": state.card(card_id),
            }
        )

    assert ma._mingzhe_use_condition(host, frame_for(RED_EQUIP))

    black_equip = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card_category(PACK.pack_id, card.type).value == "equipment"
        and color_of_suit(card.suit).value == "black"
    )
    assert not ma._mingzhe_use_condition(host, frame_for(black_equip)), (
        "黑色装备（古锭刀那一档）顶替 ⇒ 不触发"
    )

    # 被顶掉的旧装备：LOSE + 落点弃牌堆 + **没有操使者** ⇒ 不是弃置，明哲不算它。
    old_equip = state.card(RED_EQUIP)
    replaced = MoveEvent(
        cards=(old_equip,),
        from_zone=ZoneRef(Zone.EQUIP, 0),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.LOSE,
        owner=0,
        after_holder=None,
        actor=None,
    )
    assert ma._mingzhe_discard_losses(state, replaced, 0) == ()


# ---------------------------------------------------------------------------
# 文案面（数据 / 描述 / 表）
# ---------------------------------------------------------------------------


def test_the_card_text_is_written_verbatim() -> None:
    assert CATALOG[QIANCHONG].requirement == (
        "锁定技，若你的装备区的牌均为黑色，你视为拥有技能“帷幕”；"
        "若你的装备区的牌均为红色，你视为拥有技能“明哲”。"
        "出牌阶段开始时，若你不满足上述条件，你选择一种牌的类型，"
        "然后你于此阶段内使用此类型的牌无距离与次数限制。"
    )
    assert CATALOG[SHANGJIAN].requirement == (
        "锁定技，任一角色的结束阶段，若你于此回合失去的牌不大于你的体力值，"
        "你可以摸等同于失去数量的牌。"
    )
    assert CATALOG[QIANCHONG].step_requirements == {"type": "选择一种牌的类型"}


def test_the_web_description_file_holds_all_four_entries() -> None:
    payload = json.loads(
        (REPO_ROOT / "tools" / "sgs_web" / "descriptions.json").read_text(encoding="utf-8")
    )
    skills = payload["skills"]
    for skill_id in (QIANCHONG, SHANGJIAN, WANGYUANJI_WEIMU, WANGYUANJI_MINGZHE):
        assert skill_id in skills

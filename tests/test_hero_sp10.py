"""SP武将组10·张翼（sp10-zhangyi 票 01）：【执义】。

口径 = 用户 2026-12-17 签的 Q1–Q6（票面 ``.scratch/sp10-zhangyi/issues/01-zhangyi.md``
§0.2）：

- **Q1 = 任一角色的结束阶段**：每个座位的结束阶段都评估（含别人的回合）；
- **Q2 = 记录口径**：按牌名记、含**打出**、含「视为使用 / 视为打出」的虚拟牌、每个回合
  开始清零；
- **Q3 = 牌名池**：只列"此刻走得通完整使用规则"的牌名，用不了的**列出来置灰**；只打过
  【闪】时选项 1 置灰、只能摸一张；
- **Q4 = 结束阶段的牌型规则照常**（【桃】= 仅自己且已受伤、【酒】= 本回合未用过）；
- **Q5 = 不计次数**（``counts=False``）；
- **Q6 = 素材**：立绘 + 执义语音（本文件只管数据 / 文案两行，素材见票面 Answer）。

三条断言的形状：**声明面**（锁定 / 钩子 / 步骤 / 置灰位）、**引擎真路径**（`Engine` +
脚本参与者，不手写结算）、**产品读口**（`sgs_web.descriptions` 的文案、`options.js` 的
按钮标签、AI 的三张表）。
"""

from __future__ import annotations

import re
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

from sgs.agents import heuristic  # noqa: E402
from sgs.data import Identity, RuleConfig, load_content_pack, load_heroes  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.skills import CATALOG  # noqa: E402
from sgs.skills import hero_sp10  # noqa: E402
from sgs.skills.catalog import MATCH_OWNER_KEY  # noqa: E402
from sgs.skills.hero_sp10 import ZHIYI, zhiyi_used_types  # noqa: E402
from sgs.skills.virtual import pure_virtual_card  # noqa: E402
from sgs.state import (  # noqa: E402
    CardRef,
    EndPhase,
    Pass,
    PlayCard,
    SelectCards,
    SelectOption,
    UseCard,
)
from sgs.timing import Timing  # noqa: E402
from sgs_web.descriptions import SKILL_DESCRIPTIONS  # noqa: E402

from support import (  # noqa: E402
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
HERO = "zhangyi"

SLASH = cards_of_type(PACK, "slash")[0]
DODGE = cards_of_type(PACK, "dodge")[0]
PEACH = cards_of_type(PACK, "peach")[0]
NANMAN = cards_of_type(PACK, "barbarian_invasion")[0]
FILLERS = tuple(cards_of_type(PACK, "dodge")[:4])
assert len({SLASH, DODGE, PEACH, NANMAN, *FILLERS}) >= 7


# ---------------------------------------------------------------------------
# 公共垫片
# ---------------------------------------------------------------------------


def _seats(
    count: int,
    *,
    hand=(),
    hp: int = 4,
    others_hand=(),
    lord_seat: int = 0,
) -> list[SeatSpec]:
    """座位 0 = 张翼，其余是普通武将；``lord_seat`` 决定先手（身份局的先手 = 主公座位）。"""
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
                    hp_max=4,
                    hand=tuple(hand),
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


def _state(*, seats, turn_seat: int = 0):
    used = {card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)}
    return build_state(
        pack=PACK,
        seats=list(seats),
        deck=deck_excluding(PACK, *sorted(used)),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=len(seats)),
    )


class _Zhiyi:
    """张翼这一桌的脚本参与者：记询问，按构造好的计划作答。"""

    def __init__(
        self,
        *,
        uses: tuple[int, ...] = (),
        use_target: int | None = None,
        option: str | None = None,
        name: str | None = None,
        dodge: int | None = None,
        respond_card: int | None = None,
    ) -> None:
        self.uses = list(uses)
        self.use_target = use_target
        self.option = option
        self.name = name
        self.dodge = dodge
        self.respond_card = respond_card
        self.queries: list = []
        self.option_queries: list = []
        self.name_queries: list = []
        self.seat_queries: list = []

    def _pick_option(self, query, want: str | None):
        if want is None:
            return None
        for action in query.legal_actions:
            if isinstance(action, SelectOption) and str(action.choice) == want:
                return action
        return None

    def respond_query(self, query):
        self.queries.append(query)
        kind = str(getattr(query.kind, "value", query.kind))
        skill = str(getattr(query, "skill_id", "") or "")
        if kind == "PLAY_PHASE":
            if self.uses:
                card_id = self.uses[0]
                for action in query.legal_actions:
                    if not isinstance(action, UseCard) or action.card.card_id != card_id:
                        continue
                    if self.use_target is not None and action.targets != (self.use_target,):
                        continue
                    self.uses.pop(0)
                    return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        elif kind == "DODGE" and self.dodge is not None:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.dodge:
                    self.dodge = None
                    return action
        elif kind == "RESPOND" and self.respond_card is not None:
            for action in query.legal_actions:
                if isinstance(action, PlayCard):
                    self.respond_card = None
                    return action
        elif kind == "SELECT_OPTION" and skill.endswith(":option"):
            self.option_queries.append(query)
            picked = self._pick_option(query, self.option)
            if picked is not None:
                return picked
        elif kind == "SELECT_OPTION" and skill.endswith(":name"):
            self.name_queries.append(query)
            picked = self._pick_option(query, self.name)
            if picked is not None:
                return picked
        elif kind == "SELECT_OPTION" and skill.endswith(":seat"):
            self.seat_queries.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectOption):
                    return action
        elif kind == "DISCARD":
            picks = [
                action for action in query.legal_actions if isinstance(action, SelectCards)
            ]
            if picks:
                return max(picks, key=lambda action: len(action.cards))
        for action in query.legal_actions:
            if isinstance(action, (EndPhase, Pass)):
                return action
        return query.legal_actions[0]

    # 兼容 `run_queries` 的参与者协议（`respond` 是它读的名字）。
    respond = respond_query


def _drive(
    seats,
    *,
    players=None,
    stop=None,
) -> tuple[Engine, list]:
    """跑到**第一个回合结束**（引擎的回合环总从「回合开始」跑，构造的 ``turn_seat`` 只定先手）。"""
    turn_seat = next(
        index for index, spec in enumerate(seats) if spec.identity is Identity.LORD
    )
    state = _state(seats=seats, turn_seat=turn_seat)
    engine = Engine.from_state(state, seed=7)
    if players is None:
        players = [_Zhiyi() for _ in range(len(seats))]
    run_queries(
        engine,
        players,
        stop or (lambda e: ran_timing(e, Timing.TURN_END) or e.finished),
        limit=20_000,
    )
    return engine, players


class _Frame:
    """只带 ``data`` 的最小帧（`Hook.handler` / `SkillFlow.effect` 的输入面）。"""

    def __init__(self, **data) -> None:
        self.data = data


class _Host:
    """只带技能回调用到的那几个宿主角色的最小宿主（按询问位置分别作答）。"""

    def __init__(self, state, *, answers: dict[str, str] | None = None) -> None:
        self.state = state
        self.answers = dict(answers or {})
        self.calls: list[tuple] = []

    def suspended(self, value) -> bool:
        return False

    def cancelled(self, value) -> bool:
        return False

    def draw_for_hand(self, frame, seat: int, n: int):
        self.calls.append(("draw", seat, n))
        return False

    def ask_option(self, frame, actor, timing, **kwargs):
        skill_id = kwargs["skill_id"]
        self.calls.append(("ask", skill_id, tuple(kwargs["options"])))
        choice = self.answers.get(skill_id)
        return None if choice is None else SimpleNamespace(choice=choice)

    def announce_skill(self, seat: int, skill_id: str, targets=(), **kwargs):
        self.calls.append(("announce", seat, skill_id))

    def start_use(self, card, **kwargs):
        self.calls.append(("use", card.type, kwargs))
        return None


# ---------------------------------------------------------------------------
# 数据面 / 声明面
# ---------------------------------------------------------------------------


def test_zhangyi_is_in_the_sp10_table_with_one_skill() -> None:
    heroes = {hero.id: hero for hero in load_heroes("sp10").heroes}
    assert HERO in heroes, "sp10 表里没有张翼"
    hero = heroes[HERO]
    assert (hero.name, hero.true_name, hero.hp_max) == ("张翼", "张翼", 4)
    assert str(hero.kingdom) == "Kingdom.SHU" and str(hero.gender) == "Gender.MALE"
    assert hero.version == "sp10" and hero.enabled is True
    assert [(skill.id, skill.name) for skill in hero.skills] == [("zhiyi", "执义")]


def test_zhiyi_is_a_locked_phase_finish_flow_with_three_bookkeeping_hooks() -> None:
    definition = CATALOG[ZHIYI]
    assert definition.locked is True, "Q1：牌面写「锁定技」⇒ 不问「是否发动」"
    hooks = {hook.timing: hook for hook in definition.hooks}
    assert set(hooks) == {
        Timing.USE_ON_USE,
        Timing.PLAY_ON_PLAY,
        Timing.TURN_START,
        Timing.PHASE_FINISH,
    }
    for timing in (Timing.USE_ON_USE, Timing.PLAY_ON_PLAY, Timing.TURN_START):
        assert hooks[timing].bookkeeping is True, f"{timing} 是簿记段（静默、不进可见面）"
        assert hooks[timing].forced is True
        assert hooks[timing].flow is None and hooks[timing].handler is not None
    finish = hooks[Timing.PHASE_FINISH]
    assert finish.forced is False, "阶段体的真效果不声明簿记 / 强制段：锁定由 locked 承担"
    assert finish.condition is not None
    flow = finish.flow
    assert flow is not None
    steps = {step.key: step for step in flow.steps}
    assert set(steps) == {"option"}, (
        "牌名 / 目标两步住 effect（演出要在选项一答完就放，排不进定长步骤）"
    )
    assert steps["option"].optional is False, "「选择一项」没有放弃出口"
    assert steps["option"].show_disabled is True, (
        "Q3：选项 1 此刻用不了时**列出来置灰**（不是删掉）"
    )
    assert definition.step_requirements and set(definition.step_requirements) == {
        "option",
        "name",
        "seat",
    }


def test_the_description_and_the_button_labels_cover_every_option_id() -> None:
    assert ZHIYI in SKILL_DESCRIPTIONS, "descriptions.json 缺【执义】"
    assert "视为使用" in SKILL_DESCRIPTIONS[ZHIYI]
    source = (REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js").read_text(
        encoding="utf-8"
    )
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))
    expected = {
        "zhiyi:use": "视为使用一张基本牌",
        "zhiyi:draw": "摸一张牌",
        "zhiyi:slash": "杀",
        "zhiyi:dodge": "闪",
        "zhiyi:peach": "桃",
        "zhiyi:fire_slash": "火杀",
        "zhiyi:thunder_slash": "雷杀",
        "zhiyi:wine": "酒",
    }
    for option, text in expected.items():
        assert labels.get(option) == text, f"options.js 的 {option!r} 必须是 {text!r}"


def test_the_ai_tables_cover_the_skill_and_every_option_id() -> None:
    assert ZHIYI in heuristic.SKILL_VALUES, "SKILL_VALUES 缺【执义】（语义锚）"
    for option in (
        "zhiyi:use",
        "zhiyi:draw",
        "zhiyi:slash",
        "zhiyi:dodge",
        "zhiyi:peach",
        "zhiyi:fire_slash",
        "zhiyi:thunder_slash",
        "zhiyi:wine",
    ):
        assert option in heuristic._OPTION_VALUES, f"_OPTION_VALUES 缺 {option}"
    assert "hero.zhangyi.zhiyi:" in heuristic._HOSTILE_SEAT_STEPS, (
        "那张虚拟【杀】打谁 ⇒ 必须按敌人估值（缺省会去砍队友）"
    )


# ---------------------------------------------------------------------------
# Q2：记录口径（使用 / 打出 / 每回合清零 / 牌名）
# ---------------------------------------------------------------------------


def test_zhiyi_records_the_basic_card_used_in_the_turn() -> None:
    engine, players = _drive(_seats(4, hand=(SLASH, DODGE), hp=4), players=[_Zhiyi(uses=(SLASH,)), _Zhiyi(), _Zhiyi(), _Zhiyi()])
    assert players[0].option_queries, "前提：结束阶段真的发问了"
    assert zhiyi_used_types(engine.state, 0) == ("slash",)


def test_zhiyi_records_a_card_played_as_a_response() -> None:
    """Q2 的「打出」那一半：南蛮入侵要求张翼**打出**一张【杀】。"""
    players = [
        _Zhiyi(option="zhiyi:draw", respond_card=SLASH),
        _Zhiyi(uses=(NANMAN,)),
        _Zhiyi(),
        _Zhiyi(),
    ]
    engine, _players = _drive(
        _seats(4, hand=(SLASH, DODGE), others_hand=(NANMAN,), lord_seat=1),
        players=players,
    )
    assert players[0].queries, "前提：张翼真的被要求响应"
    assert zhiyi_used_types(engine.state, 0) == ("slash",), (
        "打出也算「使用或打出过基本牌」"
    )


def test_zhiyi_records_a_fire_slash_as_its_own_name() -> None:
    """Q2 的「按牌名记」：火【杀】≠【杀】（位段按内容包的基本牌名逐个占一位）。"""
    state = _state(seats=_seats(2, hand=(SLASH,), hp=4))
    hero_sp10._zhiyi_note(
        _Host(state),
        _Frame(
            **{
                MATCH_OWNER_KEY: 0,
                "source": 0,
                "card": pure_virtual_card(state, "fire_slash"),
            }
        ),
    )
    assert zhiyi_used_types(state, 0) == ("fire_slash",)


def test_zhiyi_ignores_another_seats_use_and_then_resets_every_turn() -> None:
    state = _state(seats=_seats(2, hand=(SLASH,), hp=4))
    host = _Host(state)
    card = pure_virtual_card(state, "slash")
    hero_sp10._zhiyi_note(
        host, _Frame(**{MATCH_OWNER_KEY: 0, "source": 1, "card": card})
    )
    assert zhiyi_used_types(state, 0) == (), "别人用的牌不记在我头上"
    hero_sp10._zhiyi_note(
        host, _Frame(**{MATCH_OWNER_KEY: 0, "source": 0, "card": card})
    )
    assert zhiyi_used_types(state, 0) == ("slash",)
    hero_sp10._zhiyi_reset(host, _Frame(**{MATCH_OWNER_KEY: 0}))
    assert zhiyi_used_types(state, 0) == (), "TURN_START 清零（作用域 = 一个回合）"


# ---------------------------------------------------------------------------
# Q1 / Q3：任一角色的结束阶段、选项 1 的可用性
# ---------------------------------------------------------------------------


def test_zhiyi_asks_in_the_holders_own_end_phase_and_draws_one() -> None:
    engine, players = _drive(
        _seats(4, hand=(SLASH, DODGE), hp=4),
        players=[_Zhiyi(uses=(SLASH,), option="zhiyi:draw"), _Zhiyi(), _Zhiyi(), _Zhiyi()],
    )
    query = players[0].option_queries[-1]
    assert [action.choice for action in query.legal_actions if isinstance(action, SelectOption)] == [
        "zhiyi:use",
        "zhiyi:draw",
    ], "选项 1 此刻可用（【杀】有合法目标）⇒ 两项都在候选里"
    # 手牌 2 → 摸牌阶段 +2 = 4 → 用【杀】= 3 → 结束阶段摸 1 = 4。
    assert len(engine.state.player(0).hand) == 4


def test_zhiyi_asks_in_another_seats_end_phase_and_uses_the_recorded_card() -> None:
    """Q1 + Q4：别人回合的结束阶段也能发动；那张虚拟【杀】按牌型规则选目标。"""
    players = [
        _Zhiyi(option="zhiyi:use", name="zhiyi:slash", respond_card=SLASH),
        _Zhiyi(uses=(NANMAN,)),
        _Zhiyi(),
        _Zhiyi(),
    ]
    engine, _players = _drive(
        _seats(4, hand=(SLASH, DODGE), others_hand=(NANMAN,), lord_seat=1),
        players=players,
    )
    assert players[0].name_queries[-1].options == ("zhiyi:slash",)
    assert players[0].seat_queries, "杀族要问目标（座位步）"
    assert engine.state.player(1).hp == 3, "牌桌上点了座位 1 ⇒ 那张虚拟【杀】打中了它"
    assert len(engine.state.player(0).hand) == 1, (
        "打出 1 张【杀】（0 张过）、结束阶段用的是**虚拟牌** ⇒ 不再消耗手牌"
    )


def test_zhiyi_greys_out_the_use_option_when_only_a_dodge_was_used() -> None:
    """Q3：只打出过【闪】⇒ 【闪】用不了 ⇒ 选项 1 置灰、只能摸一张。"""
    players = [
        _Zhiyi(option="zhiyi:draw", dodge=DODGE),
        _Zhiyi(uses=(SLASH,), use_target=0),
        _Zhiyi(),
        _Zhiyi(),
    ]
    engine, _players = _drive(
        _seats(4, hand=(DODGE,), others_hand=(SLASH,), lord_seat=1),
        players=players,
    )
    query = players[0].option_queries[-1]
    assert tuple(query.disabled) == ("zhiyi:use",), "置灰而不是删掉（用户要看得出原因）"
    assert [action.choice for action in query.legal_actions if isinstance(action, SelectOption)] == [
        "zhiyi:draw"
    ]
    assert len(engine.state.player(0).hand) == 1, "1 张【闪】打出去（0 张）→ 摸一张 = 1"


def test_zhiyi_lists_only_the_names_used_this_turn_and_greys_the_unusable_ones() -> None:
    """选项 1 的牌名池 = 本回合用过的那几张；【桃】治疗后**当下**不可用 ⇒ 置灰。"""
    players = [
        _Zhiyi(uses=(PEACH, SLASH), option="zhiyi:use", name="zhiyi:slash"),
        _Zhiyi(),
        _Zhiyi(),
        _Zhiyi(),
    ]
    engine, _players = _drive(
        _seats(4, hand=(PEACH, SLASH, DODGE, FILLERS[0]), hp=3), players=players
    )
    name_query = players[0].name_queries[-1]
    assert tuple(name_query.options) == ("zhiyi:slash", "zhiyi:peach"), (
        "只列本回合用过的那两张；【闪】没在本回合出现过，也就不在列表里"
    )
    assert tuple(name_query.disabled) == ("zhiyi:peach",), (
        "出牌阶段的【桃】把体力治到满 ⇒ 结束阶段它已经走不通完整使用规则（Q3 现算）"
    )
    assert engine.state.player(0).hp == 4


def test_zhiyi_peach_and_wine_follow_the_card_rules() -> None:
    """Q4 的单元面：牌型规则交给 `check_count` / `check_targets`（不另抄一份）。"""
    full = _state(seats=_seats(2, hand=(SLASH,), hp=4))
    assert hero_sp10._zhiyi_usable(full, 0, "peach") is False, "满体力不能用【桃】"
    assert hero_sp10._zhiyi_usable(full, 0, "dodge") is False, "结束阶段没有'使用【闪】'这一档"
    assert hero_sp10._zhiyi_usable(full, 0, "slash") is True
    wounded = _state(seats=_seats(2, hand=(SLASH, DODGE), hp=3))
    assert hero_sp10._zhiyi_usable(wounded, 0, "peach") is True, "受伤的【桃】可用"


# ---------------------------------------------------------------------------
# 重入 / 次数
# ---------------------------------------------------------------------------


def test_zhiyi_does_not_draw_or_use_twice_when_the_effect_re_enters() -> None:
    state = _state(seats=_seats(2, hand=(SLASH,), hp=4))
    hero_sp10._write(
        state, 0, ZHIYI, set_mask=1 << hero_sp10._ZHIYI_BASIC_SHIFT
    )
    host = _Host(
        state,
        answers={
            "hero.zhangyi.zhiyi:name": "zhiyi:slash",
            "hero.zhangyi.zhiyi:seat": "seat:1",
        },
    )
    draw_frame = _Frame(**{"skill_owner": 0})
    hero_sp10._zhiyi_effect(host, draw_frame, {"option": "zhiyi:draw"})
    hero_sp10._zhiyi_effect(host, draw_frame, {"option": "zhiyi:draw"})
    assert [call[0] for call in host.calls].count("draw") == 1, "摸牌挂起续跑不重摸"
    assert [call[0] for call in host.calls].count("announce") == 1, "演出挂起续跑不重念"

    use_frame = _Frame(**{"skill_owner": 0})
    answers = {"option": "zhiyi:use"}
    hero_sp10._zhiyi_effect(host, use_frame, answers)
    hero_sp10._zhiyi_effect(host, use_frame, answers)
    uses = [call for call in host.calls if call[0] == "use"]
    assert len(uses) == 1, "使用挂起续跑不重复 start_use"
    assert uses[0][2]["use_timing"] is Timing.PHASE_FINISH and uses[0][2]["counts"] is False, (
        "Q5：结束阶段 + 不计次数"
    )


def test_zhiyi_announces_the_skill_once_when_an_option_is_executed() -> None:
    """演出口径（用户 2026-12-17 窗口）：**选项被真的执行之后**念一句，一次发动只念一次。"""
    engine, _players = _drive(
        _seats(4, hand=(SLASH, DODGE), hp=4),
        players=[_Zhiyi(uses=(SLASH,), option="zhiyi:draw"), _Zhiyi(), _Zhiyi(), _Zhiyi()],
    )
    fired = [item for item in engine.skill_activations if item.skill_id == ZHIYI]
    assert len(fired) == 1, "一次发动只念一次（挂起续跑不重念）"
    assert fired[0].seat == 0 and fired[0].ink is True, "墨字 + 语音都走这一条发动事实"
    assert fired[0].variant is None, "执义没有台词变体目录"


def test_zhiyi_does_not_announce_when_the_skill_never_runs() -> None:
    engine, _players = _drive(_seats(4, hand=(DODGE,), hp=4))
    assert [item for item in engine.skill_activations if item.skill_id == ZHIYI] == [], (
        "本回合没使用 / 打出过基本牌 ⇒ 连询问都没有 ⇒ 一条发动事实都不该有"
    )


def test_zhiyi_does_not_announce_for_a_pass_like_answer() -> None:
    """演出挂在"选项被真的执行"之后：答 `Pass` / 取消都进不到 effect。"""
    state = _state(seats=_seats(2, hand=(SLASH,), hp=4))
    hero_sp10._write(state, 0, ZHIYI, set_mask=1 << hero_sp10._ZHIYI_BASIC_SHIFT)
    host = _Host(state)
    hero_sp10._zhiyi_effect(host, _Frame(**{"skill_owner": 0}), {"option": "pass"})
    assert not [call for call in host.calls if call[0] == "announce"]


def test_zhiyi_never_asks_whether_to_activate() -> None:
    """锁定技：全程没有一条「是否发动【执义】」的骨架候选（ActivateSkill）。"""
    _engine, players = _drive(
        _seats(4, hand=(SLASH, DODGE), hp=4),
        players=[_Zhiyi(uses=(SLASH,), option="zhiyi:draw"), _Zhiyi(), _Zhiyi(), _Zhiyi()],
    )
    activates = [
        type(action).__name__
        for query in players[0].queries
        for action in query.legal_actions
        if type(action).__name__ == "ActivateSkill"
    ]
    assert activates == [], f"锁定技不该出「是否发动」候选：{activates}"

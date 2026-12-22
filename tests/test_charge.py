"""框架：**蓄力点池**（zhugejin-sp-mou 票 00；用户 2026-12-05 的三条定义）。

本文件只钉框架件（声明面 / 派生上限 / 两个写入口 / 开局播种 / 技能得失的调整 / 公开面），
不依赖任何真实武将：用合成 ``SkillDef`` 临时并入 ``CATALOG`` 走与生产同一条解析链。

用户给的三条定义（票 00 §0，逐字要点）：

1. 所有蓄力技共用**一个**「蓄力点」池，不分来源、不分技能、不分消耗；
2. 每条蓄力技声明 ``x/y``：初值 ``x``、上限贡献 ``y``；**上限 = 存活蓄力技的 ``sum(y)``**；
3. 获得一条蓄力技 ⇒ 立刻得到它的 ``x`` 点、上限 +``y``；失去一条 ⇒ 上限重算、点数
   **夹到新上限**；失去全部 ⇒ 池归零、组件不显示。

判据落点：``sgs.skills.charge_capability``（派生池）、``Engine.gain_charge`` /
``spend_charge``（唯一两个写入口，同一道 ``min(points, cap)`` 夹取）、``Engine._start``
（播种，无 delta）、``grant_skill`` / ``_skill_gone``（运行期调整）。
"""

from __future__ import annotations

from contextlib import contextmanager
from types import MappingProxyType

from sgs.data import ChargeDecl, load_content_pack
from sgs.engine import Engine
from sgs.effects import CarrierKind
from sgs.skills import (
    CATALOG,
    CHARGE_SPENT_KEY,
    ChargeSpent,
    MATCH_OWNER_KEY,
    Seam,
    SeamKind,
    SkillDef,
    charge_capability,
)
from sgs.resolution import Frame
from sgs.state import ChargePointDelta, FrameKind, SelectOption, project
from sgs.timing import Timing

from support import SeatSpec, build_state
from support.scripts import run_queries

PACK = load_content_pack(deck_profile="standard_108")

CHARGE_A = "hero.fake.charge_a"
"""合成蓄力技 A：x=1 / y=3 / cost=1。"""

CHARGE_B = "hero.fake.charge_b"
"""合成蓄力技 B：x=2 / y=2 / cost=1（与 A 求和 ⇒ 初值 3、上限 5）。"""

CHARGE_C = "hero.fake.charge_c"
"""合成蓄力技 C：x=1 / y=1 / cost=2（更贵的消耗：池的 ``cost`` 取最小值）。"""

CHARGE_ZERO = "hero.fake.charge_zero"
"""合成蓄力技：x=0 / y=4 / cost=1（首个真实载体 = 谋刘备【仁德】；授予以 0 点为 no-op）。"""

CHARGE_VOID = "hero.fake.charge_void"
"""合成蓄力技：x=0 / y=0 / cost=1（纯占位：上限 0 时池仍存在；bingshi-qi-dengai 票 03）。"""

CHARGE_SEAM = "hero.fake.charge_seam"
"""合成蓄力技 + ``CHARGE_SPENT`` 接缝（bingshi-qi-dengai 票 02 的框架夹具）。"""

_SEAM_CALLS: list[ChargeSpent] = []
_SEAM_DONE: list[bool] = []

PLAIN = "hero.fake.plain"
"""合成普通技：没有 ``charge`` 声明。"""

_DECLS = {
    CHARGE_A: (1, 3, 1),
    CHARGE_B: (2, 2, 1),
    CHARGE_C: (1, 1, 2),
    CHARGE_ZERO: (0, 4, 1),
    CHARGE_VOID: (0, 0, 1),
    CHARGE_SEAM: (1, 3, 1),
}


def _definition(skill_id: str) -> SkillDef:
    if skill_id == PLAIN:
        return SkillDef(skill_id=skill_id, locked=False, carrier=CarrierKind.HERO)
    x, y, cost = _DECLS[skill_id]
    if skill_id == CHARGE_SEAM:
        return SkillDef(
            skill_id=skill_id,
            locked=False,
            carrier=CarrierKind.HERO,
            charge=ChargeDecl(x=x, y=y, cost=cost),
            seams=(
                Seam(
                    SeamKind.CHARGE_SPENT,
                    handler=_seam_handler,
                    forced=True,
                    condition=_seam_condition,
                ),
            ),
        )
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        charge=ChargeDecl(x=x, y=y, cost=cost),
    )


def _seam_condition(host, frame):
    event = frame.data.get(CHARGE_SPENT_KEY)
    owner = frame.data.get(MATCH_OWNER_KEY)
    if not isinstance(event, ChargeSpent) or owner is None:
        return False
    return int(event.seat) == int(owner) and int(event.amount) >= 2


def _seam_handler(host, frame):
    event = frame.data.get(CHARGE_SPENT_KEY)
    if isinstance(event, ChargeSpent):
        _SEAM_CALLS.append(event)
    return None


class _SeamPlayer:
    """用给定选项应答接缝里的 ``ask_option``；其余询问取第一个候选。"""

    def __init__(self, choice: str) -> None:
        self.choice = choice

    def respond(self, query):
        for action in query.legal_actions:
            if isinstance(action, SelectOption) and action.choice == self.choice:
                return action
        return query.legal_actions[0]


class _SeamAskHandler:
    """带一个询问的接缝 handler：用来钉「子帧挂起后续跑、不重付」（票 02）。"""

    @staticmethod
    def handler(host, frame):
        if not frame.data.get("seam_asked"):
            frame.data["seam_asked"] = True
            host.ask_option(
                frame,
                int(frame.data[MATCH_OWNER_KEY]),
                Timing.RESOLVE_BEFORE_EFFECT,
                skill_id="fake:seam:ask",
                options=("ok",),
                optional=False,
            )
        _SEAM_DONE.append(True)
        return None


@contextmanager
def _with_skills(*skill_ids: str):
    """临时把合成技能并进 ``CATALOG``（替换即让 ``resolve_instances`` 的缓存作废）。"""
    saved = CATALOG
    injected = MappingProxyType(
        {**saved, **{skill_id: _definition(skill_id) for skill_id in skill_ids}}
    )
    import sgs.skills.catalog as catalog_module

    catalog_module.CATALOG = injected
    import sgs.skills as skills_module

    skills_module.CATALOG = injected
    try:
        yield
    finally:
        catalog_module.CATALOG = saved
        skills_module.CATALOG = saved


def _engine(*, seats: int = 2, skills: tuple[str, ...] = (), holder: int = 1):
    """两个座位、``holder`` 预置 ``skills``；**不跑** ``_start``（调用方自己 ``_step``）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4) for _ in range(seats)],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    for skill_id in skills:
        assert engine.grant_skill(holder, skill_id) is True
    return engine


def _charge_deltas(engine) -> list[ChargePointDelta]:
    """记录流里的蓄力点变化（记录类**继承**自 ``ChargePointDelta``，故直接判 isinstance）。"""
    return [record for record in engine.records if isinstance(record, ChargePointDelta)]


def test_charge_capability_returns_none_for_a_seat_without_a_charge_skill():
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        assert charge_capability(engine.state, 1) is not None
        assert charge_capability(engine.state, 0) is None


def test_a_charge_pool_sums_x_and_y_across_the_live_charge_skills():
    """一个座位**一个**池：两条蓄力技的 x / y 分别相加（``cost`` 取最便宜的那条）。"""
    with _with_skills(CHARGE_A, CHARGE_B, CHARGE_C):
        engine = _engine(skills=(CHARGE_A, CHARGE_B, CHARGE_C))
        pool = charge_capability(engine.state, 1)
        assert pool is not None
        assert (pool.points, pool.cap, pool.cost) == (1 + 2 + 1, 3 + 2 + 1, 1)


def test_the_initial_pool_is_seeded_at_game_start_and_is_not_double_counted():
    """开局播种 ``sum(x)`` **一次**：``grant_skill`` 已加过的那一点不会被重播成两点。

    播种与 ``hp_max`` 同姿态——不压帧、不发 delta ⇒ ``charge_point`` 记录仍只有
    ``grant_skill`` 那一条。
    """
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A, CHARGE_B))
        before = engine.state.player(1).charge_points
        engine._step()  # L0：GAME_START 派发（会调 _seed_charge_pools）
        after = engine.state.player(1).charge_points
        assert before == after == 1 + 2
        assert [delta.after for delta in _charge_deltas(engine)] == [1, 3], (
            "两条 grant 各一条 delta；播种不另发"
        )


def test_gaining_a_charge_skill_mid_game_adds_x_points_and_y_cap():
    """运行期获得一条蓄力技：立刻 +x 点、上限 +y（定义 3）。"""
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        assert charge_capability(engine.state, 1).cap == 3
        assert engine.grant_skill(1, CHARGE_B) is True
        pool = charge_capability(engine.state, 1)
        assert pool is not None and (pool.points, pool.cap) == (3, 5)


def test_gaining_a_point_at_the_cap_changes_nothing_and_returns_false():
    """已到上限 ⇒ 零变化、``False``、不发 delta（用户硬约束）。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        assert engine.gain_charge(None, 1, 2) is True  # 1 → 3（正好到上限）
        assert engine.state.player(1).charge_points == 3
        count = len(_charge_deltas(engine))
        assert engine.gain_charge(None, 1) is False
        assert engine.state.player(1).charge_points == 3
        assert len(_charge_deltas(engine)) == count


def test_spending_a_point_below_zero_is_refused_and_changes_nothing():
    """付不起 ⇒ 拒绝（``False``、零变化、不发 delta），不是把点数写成负数。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        assert engine.spend_charge(None, 1) is True
        assert engine.state.player(1).charge_points == 0
        count = len(_charge_deltas(engine))
        assert engine.spend_charge(None, 1) is False
        assert engine.state.player(1).charge_points == 0
        assert len(_charge_deltas(engine)) == count


def test_losing_one_charge_skill_lowers_the_cap_and_trims_the_points():
    """失去一条蓄力技：上限按剩下的重算，**超出部分削到上限**（定义 3 / Q2）。"""
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A, CHARGE_B))
        engine._step()
        engine.gain_charge(None, 1, 2)  # 3 → 5（满）
        assert engine.state.player(1).charge_points == 5
        assert engine.lose_skill(1, CHARGE_B) is True
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 3
        assert engine.state.player(1).charge_points == 3, "5 点被夹到新上限 3"
        assert _charge_deltas(engine)[-1].after == 3


def test_losing_the_last_charge_skill_zeroes_the_pool_and_hides_the_component():
    """失去**所有**蓄力技 ⇒ 池归零、``charge_capability`` 返回 ``None``（组件不显示）。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        assert engine.spend_charge(None, 1) is True  # 只有 1 点，花掉
        assert engine.state.player(1).charge_points == 0
        assert engine.lose_skill(1, CHARGE_A) is True
        assert charge_capability(engine.state, 1) is None
        assert engine.state.player(1).charge_points == 0
        assert _charge_deltas(engine)[-1].after == 0


def test_charge_points_are_public_in_the_player_view():
    """``PlayerPublic.charge_points`` 是公开事实（座位卡读它），但 ``exclude`` 不进记录流。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        view = project(engine.state, 0)
        assert view.players[1].charge_points == 1
        assert "charge_points" not in view.players[1].model_dump(), (
            "exclude=True：记录流里的询问视图不该多字节（47 条金录像靠它）"
        )


# ---------------------------------------------------------------------------
# 蓄力点上限的**效果修正**（mou-gong-zhi-mouliubei 票 03 的 F1；用户 2026-12-06 裁 Q1 = A）
#
# 依据（02 票 §8 Q1）：减半**可累积、实时按当前 Σy 重算** —— ``cap = ceil(Σy / 2**k)``，
# 唯一写入口 = ``Engine.reduce_charge_cap``；``k`` 落在 ``Player.charge_cap_halvings``，
# **不发 delta、不进公开载荷**。
# ---------------------------------------------------------------------------


def test_halving_the_charge_cap_drops_the_cap_and_trims_the_points():
    """上限减半（向上取整）⇒ 点数**同一道夹取**削到新上限，并落一条 ``charge_point``。"""
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A, CHARGE_B))  # Σy = 5
        engine._step()
        engine.gain_charge(None, 1, 2)  # 3 → 5（满）
        assert charge_capability(engine.state, 1).cap == 5

        assert engine.reduce_charge_cap(None, 1) is True, "点数 5 超出新上限 3 ⇒ 夹取发生"
        pool = charge_capability(engine.state, 1)
        assert pool is not None and (pool.points, pool.cap) == (3, 3), "ceil(5 / 2) = 3"
        assert _charge_deltas(engine)[-1].after == 3
        assert engine.state.player(1).charge_cap_halvings == 1

        view = project(engine.state, 0)
        assert "charge_cap_halvings" not in view.players[1].model_dump(), (
            "02 票 Q2：减半次数不公开（上限本身已经显示在「蓄力点：X/Y」里）"
        )


def test_repeated_halvings_round_the_cap_up_to_one_and_never_reach_zero():
    """反复减半：5 ⇒ 3 ⇒ 2 ⇒ 1 ⇒ 1 …（ceil 恒 ≥ 1；**有蓄力技就减不到 0**）。"""
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A, CHARGE_B))
        engine._step()
        caps: list[int] = []
        for _ in range(5):
            engine.reduce_charge_cap(None, 1)
            cap = charge_capability(engine.state, 1)
            assert cap is not None
            caps.append(cap.cap)
        assert caps == [3, 2, 1, 1, 1], "ceil(5 / 2, 4, 8, 16, 32) = 3 / 2 / 1 / 1 / 1"
        assert engine.state.player(1).charge_points == 1, "点数跟着夹到 1"


def test_halving_without_a_charge_skill_changes_nothing_but_is_still_counted():
    """没有蓄力技：点数 / 池都不变（零 delta），但 ``k`` 照加——将来获得蓄力技按它重算。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=())
        engine._step()
        assert charge_capability(engine.state, 1) is None
        before = len(_charge_deltas(engine))

        assert engine.reduce_charge_cap(None, 1) is False
        assert charge_capability(engine.state, 1) is None
        assert len(_charge_deltas(engine)) == before, "零变化不发 delta"
        assert engine.state.player(1).charge_cap_halvings == 1

        assert engine.grant_skill(1, CHARGE_A) is True  # x = 1 点、y = 3
        pool = charge_capability(engine.state, 1)
        assert pool is not None and (pool.points, pool.cap) == (1, 2), "ceil(3 / 2) = 2"


def test_gaining_a_charge_skill_after_halving_still_uses_the_scale():
    """减半之后**再获得**一条蓄力技：上限按新的 Σy 与同一个 k 重算，不重放减半动作。"""
    with _with_skills(CHARGE_A, CHARGE_B):
        engine = _engine(skills=(CHARGE_A,))  # Σy = 3
        engine._step()
        engine.reduce_charge_cap(None, 1)
        assert charge_capability(engine.state, 1).cap == 2, "ceil(3 / 2) = 2"

        assert engine.grant_skill(1, CHARGE_B) is True  # Σy = 3 + 2 = 5
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 3, "ceil(5 / 2) = 3（同一个 k = 1）"


def test_granting_a_charge_skill_whose_x_is_zero_does_not_raise():
    """``x = 0`` 的蓄力技被授予时拿 **0** 点（不是抛 `ValueError`）。

    sp1-fuwan-dingfeng 票 05 的报障：左慈【化身】复制到谋刘备【仁德】（``ChargeDecl(x=0)``）
    时，``grant_skill`` 无条件 ``gain_charge(x)`` ⇒ 引擎抛错、整局崩。上限照常 +y。
    """
    with _with_skills(CHARGE_ZERO):
        engine = _engine(skills=(CHARGE_ZERO,))
        pool = charge_capability(engine.state, 1)
        assert pool is not None
        assert (pool.points, pool.cap) == (0, 4), "拿 0 点、上限照常 +4"
        assert _charge_deltas(engine) == [], "0 点不落 delta"


# ---------------------------------------------------------------------------
# 蓄力点上限的**加式修正**（bingshi-qi-dengai 票 03；势邓艾【屯田】③ 的首个载体，
# 用户 2026-12-23 签 Q2 / Q5）：``cap = ceil(Σy / 2**k) + bonus``；bonus 加在最终值上、
# 整局保留、不发 delta、不进公开载荷。
# ---------------------------------------------------------------------------


def test_charge_cap_bonus_adds_to_the_cap_and_stacks() -> None:
    """+1 后上限立刻 +1；再 +1 累积；点数不动（只改上限）。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))  # Σy = 3
        engine._step()
        assert charge_capability(engine.state, 1).cap == 3
        before_points = engine.state.player(1).charge_points

        assert engine.increase_charge_cap(None, 1, 1) is True
        assert charge_capability(engine.state, 1).cap == 4
        assert engine.state.player(1).charge_points == before_points

        assert engine.increase_charge_cap(None, 1, 1) is True
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 5
        assert engine.state.player(1).charge_cap_bonus == 2


def test_increase_charge_cap_returns_false_for_zero_and_clamps_a_negative_bonus() -> None:
    """amount=0 ⇒ False；负数压到 0 并按同一道夹取削点数；夹到 0 之后再减 ⇒ False。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        assert engine.increase_charge_cap(None, 1, 0) is False

        engine.gain_charge(None, 1, 2)  # 1 → 3（满）
        assert engine.increase_charge_cap(None, 1, 2) is True  # cap 3 → 5
        assert charge_capability(engine.state, 1).cap == 5
        assert engine.state.player(1).charge_points == 3

        assert engine.increase_charge_cap(None, 1, -99) is True  # bonus 2 → 0
        assert charge_capability(engine.state, 1).cap == 3
        assert engine.state.player(1).charge_cap_bonus == 0
        assert engine.state.player(1).charge_points == 3
        # 已经 0 后再减：bonus 没变 ⇒ False，点数不动
        before = engine.state.player(1).charge_points
        assert engine.increase_charge_cap(None, 1, -1) is False
        assert engine.state.player(1).charge_points == before


def test_the_cap_bonus_is_added_after_halving() -> None:
    """A1 次序：bonus **不参与减半**（``ceil(Σy/2**k) + bonus``）。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))  # Σy = 3
        engine._step()
        engine.increase_charge_cap(None, 1, 2)  # 3 + 2 = 5
        engine.reduce_charge_cap(None, 1)  # ceil(3/2) + 2 = 2 + 2 = 4
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 4, "不是 ceil((3 + 2) / 2) = 3"


def test_the_cap_bonus_survives_losing_the_charge_skill_and_reapplies() -> None:
    """失去全部蓄力技 ⇒ 池 ``None``、bonus 仍在；重新获得 ⇒ 上限带同一个 bonus。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        engine.increase_charge_cap(None, 1, 2)
        assert engine.lose_skill(1, CHARGE_A) is True
        assert charge_capability(engine.state, 1) is None
        assert engine.state.player(1).charge_cap_bonus == 2, "失去技能不回退"

        assert engine.grant_skill(1, CHARGE_A) is True  # y = 3
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 5, "3 + 2"


def test_a_zero_y_charge_skill_with_a_bonus_still_has_a_pool() -> None:
    """``y = 0`` 的蓄力技 + bonus > 0：池不是 ``None``（``None`` 只表示没有蓄力技）。"""
    with _with_skills(CHARGE_VOID):
        engine = _engine(skills=(CHARGE_VOID,))
        engine._step()
        pool = charge_capability(engine.state, 1)
        assert pool is not None and pool.cap == 0, "0/0 的池存在"
        assert engine.increase_charge_cap(None, 1, 2) is True
        pool = charge_capability(engine.state, 1)
        assert pool is not None and (pool.points, pool.cap) == (0, 2)


def test_the_cap_bonus_is_not_public_and_does_not_emit_a_delta() -> None:
    """bonus 与 ``k`` 同姿态：不进公开载荷、不发它自己的 delta。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))
        engine._step()
        before = len(_charge_deltas(engine))
        assert engine.increase_charge_cap(None, 1, 1) is True
        assert len(_charge_deltas(engine)) == before, "加上限不改点数 ⇒ 不发 delta"
        view = project(engine.state, 0)
        assert "charge_cap_bonus" not in view.players[1].model_dump(), (
            "与 charge_cap_halvings 同姿态：不进 PlayerView / 记录流"
        )


def test_lowering_the_cap_bonus_below_the_points_trims_the_points() -> None:
    """负增量把上限压到点数之下 ⇒ 同一道夹取削点数，并落一条 ``charge_point``。"""
    with _with_skills(CHARGE_A):
        engine = _engine(skills=(CHARGE_A,))  # Σy = 3
        engine._step()
        engine.gain_charge(None, 1, 2)  # 3 点（满）
        engine.increase_charge_cap(None, 1, 4)  # cap 7
        engine.gain_charge(None, 1, 4)  # points 7
        assert engine.state.player(1).charge_points == 7
        before = len(_charge_deltas(engine))
        assert engine.increase_charge_cap(None, 1, -3) is True  # cap 4、bonus 1
        assert charge_capability(engine.state, 1).cap == 4
        assert engine.state.player(1).charge_points == 4
        assert len(_charge_deltas(engine)) == before + 1
        assert _charge_deltas(engine)[-1].after == 4


# ---------------------------------------------------------------------------
# 消耗蓄力点事件（bingshi-qi-dengai 票 02）：``SeamKind.CHARGE_SPENT`` +
# ``FrameKind.CHARGE_SPENT`` 子帧；首个载体 = 势邓艾【凿险】。
# ---------------------------------------------------------------------------


def _drain_frames(engine) -> None:
    """把当前栈上的（无询问的）子帧跑完；用于框架夹具。"""
    for _ in range(20):
        if not engine.stack:
            return
        engine._step()
    raise AssertionError("子帧没有在 20 步内出栈")


def test_charge_spent_seam_runs_when_the_owner_spends_and_condition_matches() -> None:
    """条件成立（本人 ∧ amount≥2）⇒ 子帧派发接缝；消耗者不是持有者 ⇒ 不派发。"""
    _SEAM_CALLS.clear()
    with _with_skills(CHARGE_SEAM):
        engine = _engine(skills=(CHARGE_SEAM,))  # x=1 / y=3
        engine._step()
        engine.gain_charge(None, 1, 2)  # 3 点
        frame = Frame(kind=FrameKind.SKILL, data={"source": 1}, frame_id=0)
        assert engine.spend_charge(frame, 1, 1) == "stay", "有监听者 ⇒ 压子帧"
        _drain_frames(engine)
        assert _SEAM_CALLS == [], "amount=1 条件不成立 ⇒ 接缝不出现"
        assert engine.spend_charge(frame, 1, 2) == "stay"
        _drain_frames(engine)
    assert _SEAM_CALLS == [ChargeSpent(seat=1, amount=2, before=2, after=0)]


def test_charge_spent_seam_does_not_fire_for_another_seats_spend() -> None:
    """别人消耗蓄力点：``seam_present(seat=...)`` 为假 ⇒ 不压子帧、不触发。"""
    _SEAM_CALLS.clear()
    with _with_skills(CHARGE_SEAM, CHARGE_A):
        engine = _engine(skills=(CHARGE_SEAM,))
        engine._step()
        engine.grant_skill(0, CHARGE_A)  # 座位 0 有蓄力技、但没有 CHARGE_SPENT 接缝
        frame = Frame(kind=FrameKind.SKILL, data={"source": 0}, frame_id=0)
        assert engine.spend_charge(frame, 0, 1) is True
        assert not engine.stack, "别人消耗不压 CHARGE_SPENT 子帧"
        engine._step()
    assert _SEAM_CALLS == []


def test_charge_spent_seam_suspends_and_resumes_through_its_subframe() -> None:
    """接缝 handler 提问 ⇒ 子帧挂起；应答后续跑、handler 只收一次（不重付）。"""
    _SEAM_DONE.clear()
    with _with_skills(CHARGE_SEAM):
        # 把 handler 换成会提问的版本（同名 SkillDef 临时替换）。
        engine = _engine(skills=(CHARGE_SEAM,))
        engine._step()
        engine.gain_charge(None, 1, 2)  # 3 点
        saved = engine.spend_charge
        # 直接给 CATALOG 里的合成技能换 handler：_definition 里塞进来的 Seam 是 static；
        # 这里用一个局部定义的 SkillDef 替换（与生产同一条解析链）。
        import sgs.skills.catalog as catalog_module
        import sgs.skills as skills_module

        definition = SkillDef(
            skill_id=CHARGE_SEAM,
            locked=False,
            carrier=CarrierKind.HERO,
            charge=ChargeDecl(x=1, y=3, cost=1),
            seams=(
                Seam(
                    SeamKind.CHARGE_SPENT,
                    handler=_SeamAskHandler.handler,
                    forced=True,
                    condition=_seam_condition,
                ),
            ),
        )
        injected = MappingProxyType({**CATALOG, CHARGE_SEAM: definition})
        catalog_module.CATALOG = injected
        skills_module.CATALOG = injected
        try:
            frame = Frame(kind=FrameKind.SKILL, data={"source": 1}, frame_id=0)
            assert saved(frame, 1, 2) == "stay"
            players = [_SeamPlayer("ok"), _SeamPlayer("ok")]
            run_queries(engine, players, lambda e: not e.stack)
            assert engine.state.player(1).charge_points == 1
        finally:
            catalog_module.CATALOG = CATALOG
            skills_module.CATALOG = CATALOG
    assert _SEAM_DONE == [True], "handler 只跑完一次（挂起续跑不重复）"

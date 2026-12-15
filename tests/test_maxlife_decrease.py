"""框架票 06：体力上限**减少**的「前 / 后」派发（`MAXLIFE_DECREASE_*`）。

规则出处 = `三国杀详细规则.txt` §4.15 L429–L439：**加 / 减体力上限是两个独立流程**，
各只有「前 / 后」两个时机（没有「增减体力上限时」）。wuming 票 04 把「加」侧迁进了
`FrameKind.MAXLIFE` 事件帧；本票把「减」侧（`Engine.reduce_hp_max`）也迁进来：

- `reduce_hp_max` 变成**压帧入口**（`direction = MAXLIFE_DECREASE`）：不再同步返回
  `HpMaxChangeDelta`，而是返回 ``Control``——压完帧就 ``"stay"``（目标已阵亡 ⇒ ``None``、
  不压帧）；调用点必须让出、重入由**帧私有游标**保证不重复减上限。
- `maxlife_apply` 的减侧分支走内部实现 `_apply_hp_max_decrease`（不递归压帧）：
  写 `hp_max` + `hp_max_change` → 0 档 `apply_hp_change(0)` + 直接死亡（不进濒死）→
  夹 HP 到新上限；「实际掉了几点」写帧私有 :data:`sgs.state.MAXLIFE_HP_LOSS_KEY`。
- `MAXLIFE_DECREASE_AFTER` **在 DEATH 帧之前**派发（0 档也一样）：死亡一旦结束对局，
  `finish()` 会清栈，排在 DEATH 下面的步骤**永远不会再跑**——「后」派发必须抢在它前面。

本文件只走**外部缝**：压帧 / 记录流（帧生命周期、时机、delta 的 `frame_id` 与序）、
帧私有载荷（经合成技能的 `MAXLIFE_DECREASE_AFTER` 钩子读）、终局状态（体力 / 上限 /
存活）、以及「提问挂起 → 应答 → 续跑」的副作用次数。12 个调用点的静态覆盖见
:func:`test_every_reduce_hp_max_call_site_handles_stay`，行为面各一条见
:func:`test_the_existing_awakening_and_active_skills_still_reduce_max_hp`。
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import MappingProxyType

import pytest

from sgs.data import Identity, RuleConfig, Suit, load_content_pack
from sgs.effects import CarrierKind
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.skills import QINXUE_DRAW, Hook, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.state import EndPhase, FrameKind, Pass, Phase, SelectOption
from sgs.timing import Timing

from support import PassPlayer, SeatSpec, build_state, run_queries

import test_hero_jie as jie
import test_hero_lei as lei
import test_hero_lin as lin
import test_hero_shiji_zhi as shiji
import test_hero_yijiang_2012 as yijiang

PACK = load_content_pack(deck_profile="basic_53")

AFTER_SKILL = "hero.fake.maxlife_decrease_after"
"""合成技能 id（只活在 ``CATALOG`` 注入里）：一条挂在 ``MAXLIFE_DECREASE_AFTER`` 的锁定技。"""

LOSS_KEY = "maxlife_hp_loss"
"""帧私有键名的**字面**契约；引擎侧的常量 = :data:`sgs.state.MAXLIFE_HP_LOSS_KEY`。"""

FAKE_ASK = "fake.maxlife_decrease_after:ask"


# ---------------------------------------------------------------------------
# 构造与驱动
# ---------------------------------------------------------------------------


def _state(*, hp: int = 4, hp_max: int = 4, seats: int = 2):
    """``seats`` 人局：座位 0 是被减上限的角色（无武将），其余座位空手牌。

    身份局（≥4 人）需要主公座位 ⇒ 座位 1 是主公，**不是**被测的座位 0：0 档死亡因此
    不会结束对局（那一档另在两人局里覆盖）。
    """
    specs = [SeatSpec(hp=hp, hp_max=hp_max), *(SeatSpec() for _ in range(seats - 1))]
    if seats >= 4:
        specs[1] = SeatSpec(identity=Identity.LORD)
        specs[0] = SeatSpec(hp=hp, hp_max=hp_max, identity=Identity.REBEL)
        # 至少留一个活着的反贼：杀光反贼会让对局立刻结束，MAXLIFE 帧就被清栈而不是出栈。
        specs[2] = SeatSpec(identity=Identity.REBEL)
        for index in range(3, seats):
            specs[index] = SeatSpec(identity=Identity.LOYALIST)
    return build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(range(10)),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=seats),
    )


def _engine(*, hp: int = 4, hp_max: int = 4, seats: int = 2) -> Engine:
    """构造局面并先把 L0「游戏开始时」那一步跑掉（帧因此压在"游戏内"的时点上）。"""
    engine = Engine.from_state(_state(hp=hp, hp_max=hp_max, seats=seats), seed=7)
    engine._step()
    return engine


def _records(engine: Engine, kind: str) -> list:
    return [record for record in engine.records if record.kind == kind]


def _frames(engine: Engine, frame_kind: FrameKind, op: str) -> list:
    return [
        record
        for record in _records(engine, "frame")
        if record.frame_kind is frame_kind and record.op == op
    ]


def _timings(engine: Engine, prefix: str = "MAXLIFE_") -> list:
    return [
        record
        for record in _records(engine, "timing")
        if record.timing.value.startswith(prefix)
    ]


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in _records(engine, "delta")
        if record.delta_type == delta_type
    ]


def _maxlife_frame_id(engine: Engine) -> int:
    pushes = _frames(engine, FrameKind.MAXLIFE, "push")
    assert len(pushes) == 1, "一次减上限 = 恰好一个 MAXLIFE 帧"
    return pushes[0].frame_id


def _step_until_the_maxlife_frame_closes(engine: Engine, *, limit: int = 100) -> None:
    """推进到 ``MAXLIFE`` 帧 pop（合成钩子不发问时一路 ``_step`` 即可）。"""
    for _ in range(limit):
        if _frames(engine, FrameKind.MAXLIFE, "pop"):
            return
        assert engine.pending is None, "这一步不该发问"
        engine._step()
    raise AssertionError("步数上限内 MAXLIFE 帧没有跑完")


def _install_after_hook(monkeypatch, handler) -> None:
    """把一条只挂在 ``MAXLIFE_DECREASE_AFTER`` 上的合成锁定技注入 ``CATALOG``。

    注入后仍要 ``engine.grant_skill(<seat>, AFTER_SKILL)``：实例只来自"获得"来源
    （``granted_skills``），与 wuming 票 04 的合成夹具同一姿态。锁定 ⇒ 不问"是否发动"。
    """
    definition = SkillDef(
        skill_id=AFTER_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MAXLIFE_DECREASE_AFTER, handler=handler),),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, AFTER_SKILL: definition}),
    )


def _reduce(engine: Engine, seat: int = 0, amount: int = 1) -> str:
    """用一条游离的承载帧调唯一减上限入口（返回 ``Control``）。"""
    carrier = Frame(kind=FrameKind.SKILL, frame_id=0)
    control = engine.reduce_hp_max(carrier, seat, amount)
    assert control in (None, "stay")
    return control


# ---------------------------------------------------------------------------
# 1. 压帧 + 两次派发 + 记录坐标
# ---------------------------------------------------------------------------


def test_reducing_max_hp_pushes_a_maxlife_frame_and_dispatches_before_and_after():
    """``reduce_hp_max`` = 压一个 ``MAXLIFE`` 帧（减侧），前 / 后两个时机各派发一次。

    记录流形状：``MAXLIFE_DECREASE_BEFORE`` → ``hp_max_change`` → ``hp_change``（夹取）→
    ``MAXLIFE_DECREASE_AFTER``；帧 push / pop 同号；三条记录的 ``frame_id`` 都指向该帧
    （既有技能里 ``hp_max_change`` 原本挂在**调用帧**上，本票把它迁到 MAXLIFE 帧——E1）。
    """
    engine = _engine(hp=4, hp_max=4)

    assert _reduce(engine, 0, 1) == "stay", "压帧 ⇒ 调用方必须让出（返回 stay）"
    _step_until_the_maxlife_frame_closes(engine)

    pushes = _frames(engine, FrameKind.MAXLIFE, "push")
    pops = _frames(engine, FrameKind.MAXLIFE, "pop")
    assert len(pushes) == 1 and len(pops) == 1, "帧生命周期在记录流里没有缺口"
    frame_id = pushes[0].frame_id
    assert pops[0].frame_id == frame_id, "pop 与 push 同一个帧号"

    timings = _timings(engine)
    assert [record.timing for record in timings] == [
        Timing.MAXLIFE_DECREASE_BEFORE,
        Timing.MAXLIFE_DECREASE_AFTER,
    ], "减侧两个时机各一次（既有「加」侧时机一条都不落）"
    assert [record.frame_id for record in timings] == [frame_id, frame_id]
    assert [record.actor for record in timings] == [0, 0], "时机记录的主体 = 被减上限的座位"
    assert [record.targets for record in timings] == [(0,), (0,)]

    hp_max_deltas = _deltas(engine, "hp_max_change")
    assert len(hp_max_deltas) == 1
    delta = hp_max_deltas[0]
    assert delta.frame_id == frame_id, "hp_max_change 指向 MAXLIFE 帧（E1 的坐标变化）"
    assert (delta.seat, delta.before, delta.after, delta.amount) == (0, 4, 3, 1)

    hp_deltas = _deltas(engine, "hp_change")
    assert len(hp_deltas) == 1, "满体力减上限 ⇒ 另一条 hp_change 夹到新上限"
    assert hp_deltas[0].frame_id == frame_id, "夹取也发生在 MAXLIFE 帧里"
    assert (hp_deltas[0].before, hp_deltas[0].after) == (4, 3)

    assert timings[0].seq < delta.seq < hp_deltas[0].seq < timings[1].seq, (
        "① 派发前 → ② 落上限 → ③ 夹体力 → ④ 派发后"
    )
    player = engine.state.player(0)
    assert (player.hp, player.hp_max) == (3, 3)


# ---------------------------------------------------------------------------
# 2 / 3. 「后」钩子读帧私有的实际 HP 损失
# ---------------------------------------------------------------------------


def test_the_after_hook_reads_the_actual_hp_loss(monkeypatch):
    """上限 4 / 体力 4，减 1 ⇒ 体力 3，「后」钩子读到的 loss = 1。

    键名是**对外契约**（票 10 的【挟志】直接读它）：引擎导出
    :data:`sgs.state.MAXLIFE_HP_LOSS_KEY`，值 = ``"maxlife_hp_loss"``。
    """
    from sgs.state import MAXLIFE_HP_LOSS_KEY

    assert MAXLIFE_HP_LOSS_KEY == LOSS_KEY, "帧私有键名对外契约（票 10 按常量读）"

    seen: list[tuple[int, int, int, int]] = []

    def handler(host, frame):
        target = int(frame.data["target"])
        player = host.state.player(target)
        seen.append(
            (
                int(frame.data[MAXLIFE_HP_LOSS_KEY]),
                player.hp,
                player.hp_max,
                int(frame.data["hook_owner"]),
            )
        )
        return None

    _install_after_hook(monkeypatch, handler)
    engine = _engine(hp=4, hp_max=4)
    engine.grant_skill(1, AFTER_SKILL)  # 观察者坐在别的座位：钩子不应按"自己"过滤

    assert _reduce(engine, 0, 1) == "stay"
    _step_until_the_maxlife_frame_closes(engine)

    assert seen == [(1, 3, 3, 1)], "钩子读到的是实际下降量 1（不是上限幅度）"


def test_reducing_max_hp_when_hp_is_below_the_new_max_has_zero_hp_loss(monkeypatch):
    """体力 2 / 上限 5，减 1 ⇒ 上限 4、体力**不动**、「后」钩子读到 loss = 0（键仍在）。"""
    from sgs.state import MAXLIFE_HP_LOSS_KEY

    seen: list[tuple[object, int, int]] = []

    def handler(host, frame):
        player = host.state.player(0)
        seen.append(
            (frame.data.get(MAXLIFE_HP_LOSS_KEY, "MISSING"), player.hp, player.hp_max)
        )
        return None

    _install_after_hook(monkeypatch, handler)
    engine = _engine(hp=2, hp_max=5)
    engine.grant_skill(1, AFTER_SKILL)

    assert _reduce(engine, 0, 1) == "stay"
    _step_until_the_maxlife_frame_closes(engine)

    assert seen == [(0, 2, 4)], "没夹到体力时 loss = 0（键存在、值为 0，不是缺键）"
    assert _deltas(engine, "hp_change") == [], "体力没动 ⇒ 没有 hp_change"
    assert [record.timing for record in _timings(engine)] == [
        Timing.MAXLIFE_DECREASE_BEFORE,
        Timing.MAXLIFE_DECREASE_AFTER,
    ], "没有体力下降**也**派发「后」（时机在、delta 可以没有）"


# ---------------------------------------------------------------------------
# 4. 0 档：直接死亡、不进濒死、「后」在 DEATH 帧之前
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seats", [2, 4])
def test_reducing_max_hp_to_zero_still_dies_without_near_death(monkeypatch, seats):
    """上限 2 减 2 ⇒ 上限 0、体力置 0、直接死亡（规则 L431–433）；不经过任何濒死节点。

    **次序**：``MAXLIFE_DECREASE_AFTER`` 记录必须排在 DEATH 帧的 push **之前**——0 档死亡
    若结束对局，``finish()`` 会清栈，DEATH 下面的步骤永远不会再跑。
    **尸体不是活目标**：「后」派发时目标已经 ``alive = False``；0 档**不写**
    ``MAXLIFE_HP_LOSS_KEY``（票 10 读不到 ⇒ 该次不触发）。

    两种局型都钉：**两人局**里这次死亡结束对局 ⇒ MAXLIFE 帧被 ``finish()`` 清栈（记录流里
    是 ``discard`` 而不是 ``pop``）——「后」若排在 DEATH 之后就再也派发不出去；**三人局**里
    对局继续 ⇒ DEATH 出栈、MAXLIFE 随后正常 ``pop``。
    """
    seen: list[tuple[bool, bool, int, int]] = []

    def handler(host, frame):
        target = int(frame.data["target"])
        player = host.state.player(target)
        seen.append(
            (
                LOSS_KEY in frame.data,
                player.alive,
                player.hp,
                player.hp_max,
            )
        )
        return None

    _install_after_hook(monkeypatch, handler)
    engine = _engine(hp=2, hp_max=2, seats=seats)
    engine.grant_skill(1, AFTER_SKILL)  # 观察者活着；死者自己的钩子不该被派发

    assert _reduce(engine, 0, 2) == "stay"
    if seats == 2:
        run_queries(engine, [PassPlayer() for _ in range(seats)], lambda e: e.finished)
        assert _frames(engine, FrameKind.MAXLIFE, "pop") == [], (
            "两人局：死亡结束对局 ⇒ 清栈把 MAXLIFE 帧丢弃（记录流里是 discard）"
        )
        assert len(_frames(engine, FrameKind.MAXLIFE, "discard")) == 1
    else:
        _step_until_the_maxlife_frame_closes(engine)

    player = engine.state.player(0)
    assert (player.alive, player.hp, player.hp_max) == (False, 0, 0), (
        "上限归零 ⇒ 体力置 0 + 直接死亡"
    )
    assert seen == [(False, False, 0, 0)], (
        "「后」派发时目标已是尸体（alive=False），0 档不写 loss 键"
    )

    delta_order = [
        (record.delta_type, record.before, record.after)
        for record in _records(engine, "delta")
        if record.delta_type in ("hp_max_change", "hp_change")
    ]
    assert delta_order == [("hp_max_change", 2, 0), ("hp_change", 2, 0)], (
        "上限先落、体力随后置 0"
    )

    death_pushes = _frames(engine, FrameKind.DEATH, "push")
    assert len(death_pushes) == 1, "直接死亡：DEATH 帧压了一次"
    after = [
        record
        for record in _timings(engine)
        if record.timing is Timing.MAXLIFE_DECREASE_AFTER
    ]
    assert len(after) == 1
    assert after[0].seq < death_pushes[0].seq, (
        "「后」派发抢在 DEATH 帧之前（否则死亡结束对局时它会被清栈吞掉）"
    )
    assert _frames(engine, FrameKind.NEAR_DEATH, "push") == [], "0 档不进濒死"
    assert not _timings(engine, "NEAR_DEATH_"), "没有一个濒死时机节点被经过"


# ---------------------------------------------------------------------------
# 5. 提问挂起 → 应答 → 续跑：调用点只减一次、续跑不重复
# ---------------------------------------------------------------------------


class _MaxlifePlayer:
    """座位 0 = 界吕蒙（勤学）；座位 1 = 合成的「后」钩子（会发一次问）。"""

    def respond(self, query):
        if query.kind == "SELECT_OPTION":
            skill_id = str(getattr(query, "skill_id", ""))
            want = {FAKE_ASK: "ok", "qinxue:choice": QINXUE_DRAW}.get(skill_id)
            if want is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == want:
                        return action
        if query.kind == "PLAY_PHASE":
            return next(
                action for action in query.legal_actions if isinstance(action, EndPhase)
            )
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_a_questioning_after_hook_suspends_and_callers_resume_without_repeating(
    monkeypatch,
):
    """合成的「后」钩子提问 ⇒ MAXLIFE 帧挂起；续跑后【勤学】只减 1 点上限并跑完剩余段。

    「重入不重复」不能只看终局状态（终局对"减了两次"也可能碰巧一样），还要看：
    询问恰好一次、``hp_max_change`` 恰好一条、授予的 ☆ 技能恰好一次。调用点用
    **帧私有游标先落、再压帧**的纪律（`CODING_STANDARDS.md` §3.1）。
    """
    asked: list[str] = []
    seen: list[int] = []

    def handler(host, frame):
        actor = int(frame.data["hook_owner"])
        answer = host.ask_option(
            frame,
            actor,
            Timing.MAXLIFE_DECREASE_AFTER,
            skill_id=FAKE_ASK,
            options=("ok",),
        )
        if host.suspended(answer):
            return "stay"
        asked.append(str(answer.choice))
        seen.append(int(frame.data[LOSS_KEY]))
        return None

    _install_after_hook(monkeypatch, handler)
    hand = tuple(jie._cards("dodge")[:3])  # 3 - 1 = 2 ≥ 2 ⇒ 准备阶段觉醒
    engine = Engine.from_state(jie._lvmeng_state(hp=1, hand=hand), seed=7)
    engine.grant_skill(1, AFTER_SKILL)

    run_queries(
        engine,
        [_MaxlifePlayer(), _MaxlifePlayer()],
        lambda e: e.state.player(0).hp_max == 3
        and jie.LVMENG_GONGXIN in e.state.player(0).granted_skills,
    )

    player = engine.state.player(0)
    assert asked == ["ok"], "「后」钩子的提问只发一次（挂起 → 应答 → 续跑）"
    assert seen == [0], "体力 1 / 上限 4 ⇒ 没夹到体力，实际损失 0"
    assert (player.hp, player.hp_max) == (1, 3), "上限只减 1 点（续跑没有重复减）"
    assert len(_deltas(engine, "hp_max_change")) == 1, "hp_max_change 恰好一条"
    assert len(_deltas(engine, "skill_gain")) == 2, "合成技能 + ☆【攻心】各一次授予"
    assert player.granted_skills == [jie.LVMENG_GONGXIN], "剩余段（授予）在续跑后照常跑完"
    assert len(player.hand) == len(hand) + 2, "选项 = 摸两张，重入没有多摸"


# ---------------------------------------------------------------------------
# 6. 所有调用点的静态覆盖（表驱动审计）
# ---------------------------------------------------------------------------

SKILLS_ROOT = Path(__file__).resolve().parent.parent / "src" / "sgs" / "skills"

CALL_SITES: frozenset[tuple[str, str]] = frozenset(
    {
        ("active.py", "_poxi_tier"),
        ("active.py", "_huishi_effect"),
        ("active.py", "_hui_shi_effect"),
        ("active.py", "_zuoxing_effect"),
        ("awakening.py", "_qianxue_effect"),
        ("awakening.py", "_qinxue_effect"),
        ("awakening.py", "_poshi_effect"),
        # feng-simayi 票 01：【鹰视】②「受到伤害后，失去 1 点体力上限并升级」——
        # 先落帧私有游标、再压 ``MAXLIFE`` 帧，``"stay"`` 原样让出（调用点已异步安全）。
        ("hero_feng_simayi.py", "_yingshi_after_damage"),
        ("hero_lin.py", "_bengkuai_effect"),
        # mou-jiangwei 票 01 / shanbao-jiangwei 票 01：两版【志继】觉醒的固定减上限段
        # （「若如此做，你减少 1 点体力上限」）——同样先落游标再压帧、``"stay"`` 让出。
        ("hero_mou_gong_neng.py", "_zhiji_effect"),
        ("hero_shan.py", "_zhiji_effect"),
        # shanbao-sunce 票 01 / 02：【魂姿】觉醒的固定减上限段（演出 → 减上限 → 授予 ☆ 技能）；
        # 游标在压帧之前落，``"stay"`` 原样让出（行为用例见 tests/test_hero_shan.py）。
        ("hero_shan.py", "_hunzi_effect"),
        # shan-dengai 票 01：【凿险】觉醒的固定减上限段（演出 → 减上限 → 授予 ☆【急袭】）；
        # 游标在压帧之前落、``"stay"`` 原样让出（行为用例见 tests/test_hero_shan.py）。
        ("hero_shan.py", "_zaoxian_effect"),
        ("hero_yijiang_2012.py", "_zili_effect_for.effect"),
        # mo-guanyu 票 01：【陷围】"若你仍有“凶”，你减 1 点体力上限"——游标先落
        # （``:stage = "maxlife"``）再压帧、``"stay"`` 原样让出，续跑不重复减上限。
        ("hero_mo_guanyu.py", "_xianwei_turn_end"),
    }
)
"""`grep -rn "reduce_hp_max" src/sgs/skills` 的**权威清单**（本票实测 9 处；feng-simayi /
mou-jiangwei / shanbao-jiangwei / shanbao-sunce / shan-dengai 五个自制包各 +1 ⇒ 今天 14 处；
mo-guanyu 票 01 的【陷围】再 +1 ⇒ 15 处）。

新增调用点必须同时改这里——否则下一行的"发现集合 == 清单"判红。
"""


def _is_stay_test(node: ast.AST) -> bool:
    """``<expr> == "stay"`` / ``"stay" == <expr>`` 形状。"""
    return isinstance(node, ast.Compare) and any(
        isinstance(item, ast.Constant) and item.value == "stay"
        for item in (node.left, *node.comparators)
    )


def _mentions(node: ast.AST, name: str) -> bool:
    return any(isinstance(item, ast.Name) and item.id == name for item in ast.walk(node))


def _enclosing_function(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST | None:
    current = parents.get(node)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return current
        current = parents.get(current)
    return None


def _handles_stay(
    call: ast.Call, parents: dict[ast.AST, ast.AST]
) -> bool:
    """调用点是否把返回值当成「要不要让出」来读（直接比较 / 先赋值后比较）。"""
    parent = parents.get(call)
    if isinstance(parent, ast.Compare) and _is_stay_test(parent):
        guarded = parents.get(parent)
        if isinstance(guarded, ast.If):
            return True  # if host.reduce_hp_max(...) == "stay":
    name: str | None = None
    if isinstance(parent, ast.Assign) and len(parent.targets) == 1:
        target = parent.targets[0]
        if isinstance(target, ast.Name):
            name = target.id
    elif isinstance(parent, (ast.AnnAssign, ast.NamedExpr)):
        target = parent.target
        if isinstance(target, ast.Name):
            name = target.id
    if name is None:
        return False
    function = _enclosing_function(call, parents)
    if function is None:
        return False
    for node in ast.walk(function):
        if (
            isinstance(node, ast.If)
            and _is_stay_test(node.test)
            and _mentions(node.test, name)
            and any(
                isinstance(stmt, ast.Return)
                and isinstance(stmt.value, ast.Constant)
                and stmt.value.value == "stay"
                for stmt in ast.walk(node)
            )
        ):
            return True
    return False


def _reduce_hp_max_sites() -> list[tuple[str, str, ast.Call, dict, ast.Module]]:
    found = []
    for path in sorted(SKILLS_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "reduce_hp_max"
            ):
                names: list[str] = []
                current: ast.AST | None = node
                while current in parents:
                    current = parents[current]
                    if isinstance(current, ast.FunctionDef):
                        names.append(current.name)
                found.append(
                    (path.name, ".".join(reversed(names)), node, parents, tree)
                )
    return found


def test_every_reduce_hp_max_call_site_handles_stay():
    """12 个调用点一个不漏，且每处都把 ``reduce_hp_max`` 的 ``"stay"`` 当让出处理。

    ``reduce_hp_max`` 现在压 ``MAXLIFE`` 帧（可能派发会提问的「后」钩子）⇒ 调用方必须先读
    返回值再动下一步副作用；「先落帧私有游标、再压帧」保证续跑不重复减上限。
    """
    sites = _reduce_hp_max_sites()
    discovered = {(path, func) for path, func, _call, _parents, _tree in sites}

    assert discovered == CALL_SITES, (
        "调用点集合变了：新增 / 删除 reduce_hp_max 的调用都要同步本清单（与调用点一并改成异步安全）"
    )
    unhandled = [
        f"{path}:{func}" for path, func, call, parents, _tree in sites
        if not _handles_stay(call, parents)
    ]
    assert unhandled == [], (
        "这些调用点没有把 `\"stay\"` 当成让出（压帧后继续动副作用会漏结算 / 重复减上限）："
        + "、".join(unhandled)
    )


# ---------------------------------------------------------------------------
# 7. 既有减上限技能的行为不回退（9 个既有调用点各一条真实路径；新登记的 3 处只有静态覆盖）
# ---------------------------------------------------------------------------


def _qianxue_engine() -> Engine:
    slash = jie._cards("slash")[0]
    engine = Engine.from_state(jie._xushu_state(hp=3, hand=(slash,)), seed=7)
    run_queries(
        engine,
        [jie._slash_owner([slash]), jie.Scripted()],
        lambda e: e.state.player(0).hp_max == 3,
    )
    return engine


def _qinxue_engine() -> Engine:
    hand = tuple(jie._cards("dodge")[:3])
    engine = Engine.from_state(jie._lvmeng_state(hp=1, hand=hand), seed=7)
    run_queries(
        engine,
        [jie._qinxue_player(QINXUE_DRAW), PassPlayer()],
        lambda e: jie.LVMENG_GONGXIN in e.state.player(0).granted_skills,
    )
    return engine


def _poshi_engine() -> Engine:
    return lei._lukang_awaken(hp=1)


def _bengkuai_engine() -> Engine:
    engine, _players = lin._bengkuai_engine(
        lin._bengkuai_seats(3, 4, 2), option=lin.BENGKUAI_REDUCE_MAX
    )
    return engine


def _hui_shi_engine() -> Engine:
    state = shiji._state(
        shiji._seats(hp=3, hp_max=4, other_hero="jie_xushu"), deck=shiji._deck_with()
    )
    engine = Engine.from_state(state, seed=7)
    shiji._drive_until_done(
        engine,
        shiji.HUI_SHI,
        [shiji.Script({"activate": shiji.HUI_SHI, "seat": "seat:1"}), shiji.Script()],
    )
    return engine


def _huishi_engine() -> Engine:
    judged = shiji._of_suit(Suit.HEART, 1)
    other_hand = tuple(shiji._of_suit(Suit.SPADE, 3))
    state = shiji._state(
        shiji._seats(other_hand=other_hand),
        deck=shiji._deck_with(*judged, exclude=other_hand),
    )
    engine = Engine.from_state(state, seed=7)
    shiji._drive_until_done(
        engine,
        shiji.HUISHI,
        [
            shiji.Script(
                {
                    "activate": shiji.HUISHI,
                    "more": None,
                    "give": "huishi_give",
                    "give-seat": "seat:1",
                }
            ),
            shiji.Script(),
        ],
    )
    return engine


def _zuoxing_engine() -> Engine:
    club = shiji._of_suit(Suit.CLUB)[0]
    state = shiji._state(
        shiji._seats(other_hero="guojia", other_hand=(club,)),
        deck=shiji._deck_with(exclude=(club,)),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, shiji.ZUOXING)
    shiji._drive_until_done(
        engine,
        shiji.ZUOXING,
        [
            shiji.Script(
                {"activate": shiji.ZUOXING, "name": "过河拆桥", "target": "seat:1"}
            ),
            shiji.Script(),
        ],
    )
    return engine


def _poxi_engine() -> Engine:
    cards = lei._cards()
    state = lei._ganning_state(theirs=cards)
    engine, player = lei._poxi_engine(state, picks=cards)
    run_queries(
        engine,
        [player, PassPlayer()],
        lambda e: e.state.player(0).hp_max == 5,
    )
    return engine


def _zili_engine() -> Engine:
    engine, _players = yijiang._zili_ready(choice=yijiang.ZILI_DRAW)
    return engine


@pytest.mark.parametrize(
    "label, builder, expected",
    [
        ("潜心（造成伤害后 -1）", _qianxue_engine, (3, 3)),
        ("勤学（准备阶段 -1）", _qinxue_engine, (1, 3)),
        ("破势（准备阶段 -1）", _poshi_engine, (1, 3)),
        ("崩坏（结束阶段 -1）", _bengkuai_engine, (3, 7)),
        ("辉逝（限定技 -2）", _hui_shi_engine, (2, 2)),
        ("慧识（交给后 -1）", _huishi_engine, (3, 3)),
        ("佐幸（代价 -1，夹体力）", _zuoxing_engine, (2, 2)),
        ("魄袭（0 档 -1，夹体力）", _poxi_engine, (5, 5)),
        ("自立（觉醒 -1）", _zili_engine, (3, 3)),
    ],
)
def test_the_existing_awakening_and_active_skills_still_reduce_max_hp(
    label, builder, expected
):
    """既有 9 个调用点各走一条既有路径：上限照减、该夹体力时夹住（不是只写上限）。"""
    engine = builder()
    player = engine.state.player(0)
    assert (player.hp, player.hp_max) == expected, f"{label} 的减上限没有落地或落错了"
    deltas = _deltas(engine, "hp_max_change")
    assert deltas, f"{label} 没落 hp_max_change"
    assert all(delta.frame_id > 0 for delta in deltas), "hp_max_change 必须挂在真实帧上"

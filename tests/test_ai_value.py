"""局势打分 V 读数（ai-value 票 01 + 票 02 / spec §1 ①②③④ / §2.1–2.4 / §4）。

票 01（V 读数核心）：

1. **公式 / 版本**：``V(s) = sigmoid((b + Σ_{s|} w_f·f(s)) / T)``，``w_f`` 逐个键读
   ``q-eval-v1`` 的 ``s|`` 行（``Q_EVAL_V1.weight`` 语义，**不复制权重表**），
   ``b = -1.362``、``T = 5.0``；权重来源 sha 钉住当前 ``qweights_data.py`` 的字节 sha。
2. **阵营折算**：``p_actor_side`` 按行动者是否地主（同源 ``s|actor_landlord``）折成
   ``p_landlord`` / ``p_farmer``，和 = 1；极端概率有定义。
3. **纯 / 确定 / 边界**：同输入同输出、跨 ``PYTHONHASHSEED`` 逐字节一致；无 IO / 时钟 /
   随机 / numpy；只读 ``PlayerView``（改他人隐藏手牌 / 牌堆顺序读数不变）；非法输入
   fail-closed。
4. **源码纪律**：``vreadout`` 不 import ``sgs.engine`` / 不引用 ``GameState``；
   ``heuristic.py`` 不 import ``vreadout``；``s|`` 与 ``qreadout.q_state_features`` 同源。

票 02（``vval-1`` 批 + 校准报告）：

5. **批登记**：``vval-1`` 256 副、名字派生、与 Q 五批 + 全部已登记带互斥（断言在
   ``tests/test_doudizhu_shared.py``）；本文件只验 ``collect_batch`` / ``load_samples``
   的 V 验证批入口与「全参照 + 默认 fit 白名单不放松」（1 副小步，不跑 256 副）。
6. **校准报告**：``run_vreadout`` / ``build_vreport`` / ``render_vreport_md`` 的字段
   （批次 / 种子 sha / 样本 sha / 两套参照 sha / V 版本 + 权重来源 sha / 样本量 / 全体 +
   地主 + 农民 log loss / Brier / ECE + 恒先验 + V0b 参考读数）、同输入逐字节一致、
   缺文件 / 批名不符 / 批名白名单 fail-closed、不跑对局 / 不重新采集。
7. **小夹具**：报告测试只用 2 局合成的 ``sgs.qeval.samples.v1``（partial），不跑真实局。

本文件登记在 ``tests/run_all.sh`` 的 ``web`` 票档；重活（256 副采集 / 完整报告）不进票档。
"""

from __future__ import annotations

import ast
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _entry in (ROOT / "tools", ROOT / "src"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from ai_eval import (  # noqa: E402
    AiEvalSpecError,
    Q_EVAL_V1,
    Q_EVAL_V1_META,
    V_EVAL_V1,
    VREPORT_SCHEMA,
    VVAL_BATCH,
    VModel,
    VReading,
    build_vreport,
    derive_qeval_batch,
    derive_veval_batch,
    doudizhu_spec,
    q_features,
    q_state_features,
    render_vreport_md,
    run_vreadout,
    v_readout,
    v_value,
)
from ai_eval import qreadout  # noqa: E402
from ai_eval.cli import main as ai_eval_main  # noqa: E402
from ai_eval.qreadout import QModel  # noqa: E402
from sgs.agents import HeuristicPlayer  # noqa: E402
from sgs.data import Identity, load_content_pack  # noqa: E402
from sgs.engine import Engine, ai_stream  # noqa: E402
from sgs.state import Phase, PlayerPublic, PlayerView, project  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE  # noqa: E402
from sgs_train import qeval as qeval_train  # noqa: E402

VREADOUT_PATH = ROOT / "tools" / "ai_eval" / "vreadout.py"
VREPORT_PATH = ROOT / "tools" / "ai_eval" / "vreport.py"
WEIGHTS_PATH = ROOT / "tools" / "ai_eval" / "qweights_data.py"
HEURISTIC_PATH = ROOT / "src" / "sgs" / "agents" / "heuristic.py"
PACK = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
SEED = 20261217
"""固定种子：只做测试夹具（产品发牌 + 斗地主 3 人；不属于任何命名批）。"""


def _sigmoid(value: float) -> float:
    """与 ``qreadout`` / ``sgs_train.qeval`` 同式的数值稳定 sigmoid（测试侧独立一份）。"""
    if value >= 0.0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


# ---------------------------------------------------------------------------
# 夹具：一局斗地主（真实询问流）+ 只用公开面的最小三座位视角
# ---------------------------------------------------------------------------


class _Recorder:
    """委托启发式；记录每条询问与被选动作（读数测试用）。"""

    def __init__(self, seed: int, seat: int) -> None:
        self.inner = HeuristicPlayer(ai_stream(seed, seat))
        self.queries: list[tuple[object, object]] = []

    def respond(self, query):
        action = self.inner.respond(query)
        self.queries.append((query, action))
        return action


def _play(seed: int):
    spec = doudizhu_spec(seed)
    recorders = [_Recorder(seed, seat) for seat in range(3)]
    engine = Engine.new_game(seed=seed, rule_config=spec.rule_config, pack=PACK)
    engine.run(recorders)
    return engine, recorders


@pytest.fixture(scope="module")
def captured():
    """一局固定种子的斗地主：每条询问 + 被选动作（含地主 / 农民两种行动者）。"""
    engine, recorders = _play(SEED)
    assert engine.finished, "夹具局必须先跑完（否则后面的覆盖断言会空转）"
    queries = tuple(pair for recorder in recorders for pair in recorder.queries)
    assert len(queries) >= 30, f"夹具局只抓到 {len(queries)} 个询问"
    return {"engine": engine, "queries": queries}


def _view_for(
    actor_identity: Identity | None,
    *,
    actor_hp: int = 4,
    enemy_hp: int = 4,
    enemy_hand: int = 1,
) -> PlayerView:
    """只用公开面构造的 3 人视角；seat 0 = 行动者（地主时 seat 1 / 2 都是农民）。"""
    if actor_identity is Identity.ENEMY:
        identities: tuple[Identity | None, ...] = (Identity.ENEMY, Identity.ALLY, Identity.ALLY)
    else:
        identities = (actor_identity, Identity.ENEMY, Identity.ALLY)
    hps = (actor_hp, enemy_hp, 4)
    hands = (1, enemy_hand, 1)
    players = tuple(
        PlayerPublic(
            seat=seat,
            hp=hps[seat],
            hp_max=hps[seat],
            hand_count=hands[seat],
            alive=True,
            equip=(),
            judge=(),
            identity=identities[seat],
        )
        for seat in range(3)
    )
    return PlayerView(
        seat=0,
        players=players,
        self_hand=(),
        deck_count=10,
        discard=(),
        processing=(),
        turn_seat=0,
        phase=Phase.PLAY,
    )


# ---------------------------------------------------------------------------
# ① 公式 / 版本 / 权重来源（不复制 Q 的权重表）
# ---------------------------------------------------------------------------


def test_v_readout_matches_the_q_eval_v1_s_row_formula(captured) -> None:
    """``V(s) = sigmoid((b + Σ_{s|} w_f·f(s)) / T)``；b / T / 来源 / 权重 sha 钉死。"""
    assert V_EVAL_V1.name == "v-eval-v1"
    assert V_EVAL_V1.source == "q-eval-v1" == Q_EVAL_V1.name
    assert V_EVAL_V1.intercept == -1.362 == Q_EVAL_V1.intercept
    assert V_EVAL_V1.temperature == 5.0 == Q_EVAL_V1.temperature
    assert V_EVAL_V1.weights_source_sha256 == hashlib.sha256(
        WEIGHTS_PATH.read_bytes()
    ).hexdigest()
    assert not hasattr(V_EVAL_V1, "weights"), "V 版本不带权重表（权重只读 Q_EVAL_V1）"
    checked = 0
    for query, _action in captured["queries"]:
        state = q_state_features(query.view)
        assert state and list(state) == sorted(state), "s| 特征必须按字典序、非空"
        assert all(key.startswith("s|") for key in state), "V 只用 s| 局面项"
        reading = v_readout(query.view)
        total = V_EVAL_V1.intercept
        for key, value in sorted(state.items()):
            total += Q_EVAL_V1.weight(key) * value
        expected = _sigmoid(total / V_EVAL_V1.temperature)
        assert reading.p_actor_side == pytest.approx(expected, rel=1e-12, abs=1e-12)
        assert reading.p_actor_side == v_value(state)
        assert math.isfinite(reading.p_actor_side)
        assert 0.0 <= reading.p_actor_side <= 1.0
        checked += 1
    assert checked >= 30, f"只算了 {checked} 个询问"


def test_v_readout_reads_the_q_eval_v1_weights_through_qmodel(
    monkeypatch: pytest.MonkeyPatch, captured
) -> None:
    """每个 ``s|`` 键恰好经 ``Q_EVAL_V1.weight`` 读一次——权重不是 V 自带的副本。"""
    query, _action = captured["queries"][0]
    state = q_state_features(query.view)
    seen: list[str] = []
    original = QModel.weight

    def spy(self: QModel, key: str) -> float:
        seen.append(key)
        return original(self, key)

    monkeypatch.setattr(QModel, "weight", spy)
    reading = v_readout(query.view)
    assert seen == sorted(state), "每个 s| 键按字典序经 Q_EVAL_V1.weight 读一次"
    assert reading == v_readout(query.view)


# ---------------------------------------------------------------------------
# ② 阵营分布折算（地主 / 农民 / 极端概率）
# ---------------------------------------------------------------------------


def test_the_reading_converts_actor_side_to_the_camp_distribution(captured) -> None:
    """地主行动者 ⇒ ``p_landlord = p_actor_side``；农民 ⇒ ``p_farmer = p_actor_side``；和 = 1。"""
    views = [query.view for query, _action in captured["queries"]]
    landlord_views = [
        view for view in views if view.players[view.seat].identity is Identity.ENEMY
    ]
    farmer_views = [
        view for view in views if view.players[view.seat].identity is Identity.ALLY
    ]
    assert landlord_views and farmer_views, "夹具局要同时覆盖地主 / 农民行动者"
    for view, is_landlord in ((landlord_views[0], True), (farmer_views[0], False)):
        state = q_state_features(view)
        assert ("s|actor_landlord" in state) is is_landlord
        reading = v_readout(view)
        assert reading.p_landlord + reading.p_farmer == 1.0
        assert all(
            math.isfinite(value) and 0.0 <= value <= 1.0
            for value in (reading.p_actor_side, reading.p_landlord, reading.p_farmer)
        )
        if is_landlord:
            assert reading.p_landlord == reading.p_actor_side
        else:
            assert reading.p_farmer == reading.p_actor_side
        assert reading.p_actor_side == v_value(state)


def test_extreme_probabilities_are_defined_and_converted() -> None:
    """极端 logit ⇒ 0 / 1 也有定义；三值仍自洽、和 = 1。"""
    cases = (
        # (读数, 期望的 (p_actor_side, p_landlord, p_farmer))
        (
            v_readout(_view_for(Identity.ENEMY, actor_hp=10**6)),
            (1.0, 1.0, 0.0),
        ),
        (
            v_readout(_view_for(Identity.ENEMY, enemy_hp=10**6, enemy_hand=10**6)),
            (0.0, 0.0, 1.0),
        ),
        (
            v_readout(_view_for(Identity.ALLY, actor_hp=10**6)),
            (1.0, 0.0, 1.0),
        ),
        (
            v_readout(_view_for(Identity.ALLY, enemy_hp=10**6, enemy_hand=10**6)),
            (0.0, 1.0, 0.0),
        ),
    )
    for reading, expected in cases:
        assert (reading.p_actor_side, reading.p_landlord, reading.p_farmer) == expected
        assert reading.p_landlord + reading.p_farmer == 1.0


# ---------------------------------------------------------------------------
# ③ 纯函数 / 确定性 / 无 IO / 信息边界 / 边界输入
# ---------------------------------------------------------------------------


def test_v_readout_is_pure_and_does_not_mutate_the_view(captured) -> None:
    for query, _action in captured["queries"]:
        view = query.view
        before = view.model_dump()
        first = v_readout(view)
        second = v_readout(view)
        assert first == second, "同输入两次读数不等"
        assert view.model_dump() == before, "V 读数改了传入的 PlayerView"
        assert first.p_actor_side == v_value(q_state_features(view))


def test_the_v_readout_is_byte_identical_across_python_hash_seeds(tmp_path: Path) -> None:
    """跨 ``PYTHONHASHSEED`` 逐字节：子进程各跑一遍，摘要必须相同。"""
    script = tmp_path / "probe_vreadout.py"
    script.write_text(
        """
import hashlib, json, sys
from sgs.agents import HeuristicPlayer
from sgs.data import load_content_pack
from sgs.engine import Engine, ai_stream
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE
from ai_eval import doudizhu_spec, v_readout

seed = int(sys.argv[1])
spec = doudizhu_spec(seed)
pack = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
rows = []

class Capture:
    def __init__(self, seat):
        self.inner = HeuristicPlayer(ai_stream(seed, seat))
        self.kept = 0
    def respond(self, query):
        if self.kept < 4:
            self.kept += 1
            reading = v_readout(query.view)
            rows.append([
                query.kind, query.actor, query.seq,
                reading.p_actor_side, reading.p_landlord, reading.p_farmer,
            ])
        return self.inner.respond(query)

engine = Engine.new_game(seed=seed, rule_config=spec.rule_config, pack=pack)
engine.run([Capture(seat) for seat in range(3)])
text = json.dumps(rows, ensure_ascii=False, sort_keys=True)
print(hashlib.sha256(text.encode("utf-8")).hexdigest())
""".lstrip(),
        encoding="utf-8",
    )
    digests = []
    for hash_seed in ("0", "20261216"):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools"), str(ROOT / "src")])
        env["PYTHONHASHSEED"] = hash_seed
        completed = subprocess.run(
            [sys.executable, str(script), str(SEED)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        digests.append(completed.stdout.strip())
    assert len(digests[0]) == 64, digests
    assert digests[0] == digests[1], "跨 PYTHONHASHSEED 的 V 读数不一致"


def test_v_readout_ignores_other_hands_and_deck_order() -> None:
    """改他人隐藏手牌 / 牌堆顺序 ⇒ 同一座位投影视图与 V 读数都不变。"""
    spec = doudizhu_spec(SEED)
    engine = Engine.new_game(seed=SEED, rule_config=spec.rule_config, pack=PACK)
    state = engine.state
    seat = 0
    baseline_view = project(state, seat)
    baseline = v_readout(baseline_view)
    before = (
        tuple(state.deck),
        tuple(state.players[1].hand),
        tuple(state.players[2].hand),
    )
    state.players[1].hand[0], state.players[2].hand[0] = (
        state.players[2].hand[0],
        state.players[1].hand[0],
    )
    state.deck.reverse()
    after = (
        tuple(state.deck),
        tuple(state.players[1].hand),
        tuple(state.players[2].hand),
    )
    assert before != after, "前置：隐藏面确实变了"
    mutated_view = project(state, seat)
    assert mutated_view == baseline_view, "前置：只改隐藏面时投影视图应不变"
    assert v_readout(mutated_view) == baseline
    with pytest.raises(TypeError):
        v_readout(state)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        v_readout(baseline_view.players)  # type: ignore[arg-type]


def test_v_reading_rejects_impossible_probabilities() -> None:
    """``VReading`` 做有限性 / [0, 1] / 和 = 1 校验；只读（frozen）。"""
    valid = VReading(p_actor_side=0.4, p_landlord=0.4, p_farmer=0.6)
    with pytest.raises(FrozenInstanceError):
        valid.p_landlord = 0.5  # type: ignore[misc]
    for kwargs in (
        {"p_actor_side": float("nan"), "p_landlord": 0.4, "p_farmer": 0.6},
        {"p_actor_side": float("inf"), "p_landlord": 0.4, "p_farmer": 0.6},
        {"p_actor_side": 0.4, "p_landlord": 1.1, "p_farmer": -0.1},
        {"p_actor_side": 0.4, "p_landlord": 0.4, "p_farmer": 0.4},
        {"p_actor_side": 0.4, "p_landlord": 0.5, "p_farmer": 0.6},
        {"p_actor_side": True, "p_landlord": 0.4, "p_farmer": 0.6},
    ):
        with pytest.raises(ValueError):
            VReading(**kwargs)


def test_v_model_rejects_bad_version_constants() -> None:
    good = {
        "name": "v-eval-test",
        "source": "q-eval-v1",
        "intercept": 0.0,
        "temperature": 5.0,
        "weights_source_sha256": "0" * 64,
    }
    assert VModel(**good).name == "v-eval-test"
    for update in (
        {"name": ""},
        {"source": ""},
        {"intercept": float("nan")},
        {"temperature": 0.0},
        {"temperature": float("inf")},
        {"weights_source_sha256": "0" * 63},
        {"weights_source_sha256": "A" * 64},
    ):
        with pytest.raises(ValueError):
            VModel(**{**good, **update})


def test_v_readout_fails_closed_on_illegal_views() -> None:
    """非 PlayerView / 人数不符 / 座位越界 / 身份局 ⇒ fail-closed。"""
    view = _view_for(Identity.ALLY)
    with pytest.raises(TypeError):
        v_readout(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        v_readout({"seat": 0})  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        v_readout(view.model_copy(update={"seat": 5}))
    with pytest.raises(ValueError):
        v_readout(view.model_copy(update={"players": ()}))
    with pytest.raises(ValueError):
        v_readout(view.model_copy(update={"players": view.players[:2]}))
    with pytest.raises(ValueError):
        v_readout(_view_for(Identity.LORD))
    with pytest.raises(ValueError):
        v_readout(_view_for(None))


@pytest.mark.parametrize(
    "features",
    [
        {},
        {"q|kind|PLAY_PHASE": 1.0},
        {"s|hp|self": float("nan")},
        {"s|hp|self": float("inf")},
        {"s|hp|self": "1"},
        {"s|hp|self": True},
        {"s|hp|self": 1.0, 7: 1.0},
    ],
)
def test_v_value_fails_closed_on_bad_state_features(features) -> None:
    with pytest.raises((TypeError, ValueError)):
        v_value(features)


def test_v_readout_fails_closed_on_bad_state_features(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = _view_for(Identity.ALLY)
    monkeypatch.setattr(
        qreadout, "q_state_features", lambda _view: {"q|kind|PLAY_PHASE": 1.0}
    )
    with pytest.raises(ValueError):
        v_readout(view)
    monkeypatch.setattr(qreadout, "q_state_features", lambda _view: {"s|hp|self": float("nan")})
    with pytest.raises(ValueError):
        v_readout(view)
    # s|actor_landlord 与行动者身份不一致（数据形状坏了）⇒ fail-closed。
    monkeypatch.setattr(qreadout, "q_state_features", lambda _view: {"s|hp|self": 1.0})
    with pytest.raises(ValueError):
        v_readout(_view_for(Identity.ENEMY))


# ---------------------------------------------------------------------------
# ④ 源码纪律：无引擎 / 无隐藏状态 / 无决策路径 / s| 同源
# ---------------------------------------------------------------------------


def test_the_v_readout_never_imports_the_engine_or_hidden_state() -> None:
    """源码扫描：不 import ``sgs.engine``；不引用 ``GameState``；无 IO / 时钟 / 随机 / numpy。"""
    source = VREADOUT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: dict[str, tuple[str, ...]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported[alias.name] = ()
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            imported[module] = tuple(alias.name for alias in node.names)
    forbidden = {
        "sgs.engine",
        "os",
        "sys",
        "time",
        "random",
        "subprocess",
        "numpy",
        "pathlib",
        "json",
        "hashlib",
    }
    assert not (forbidden & set(imported)), (
        f"V 读数 import 了禁止项：{sorted(forbidden & set(imported))}"
    )
    for module, names in imported.items():
        if module == "sgs.state":
            assert "GameState" not in names, "V 读数不得 import GameState"
            assert "project" not in names, "V 读数只拿 PlayerView，不自己投影上帝状态"
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    }
    assert "GameState" not in names, "V 读数不得引用 GameState（哪怕只是名字）"
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "open"
        for node in ast.walk(tree)
    ), "V 读数不得做文件 IO"
    assert "qweights_data" not in source, "V 读数不得直接读 / 复制权重模块"
    assert "Q_EVAL_V1_ROWS" not in source and "Q_WEIGHT_SCALE" not in source
    assert "Q_EVAL_V1.weight(" in source, "权重必须逐个键读 Q_EVAL_V1.weight"
    assert "q_state_features(" in source, "s| 特征必须走 qreadout 的同一条提取路径"


def test_the_heuristic_never_imports_the_v_readout() -> None:
    """决策路径（``heuristic.py``）不 import V 读数：源码里没有这条边。"""
    source = HEURISTIC_PATH.read_text(encoding="utf-8")
    assert "vreadout" not in source
    assert "v_eval" not in source
    assert "v-eval" not in source
    assert "v_readout" not in source
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert not {module for module in modules if module.startswith("ai_eval")}


def test_v_readout_takes_the_s_row_features_from_qreadout(
    monkeypatch: pytest.MonkeyPatch, captured
) -> None:
    """``s|`` 只从 ``qreadout.q_state_features`` 取；与 ``q_features`` 的 ``s|`` 子集等价。

    样本里存的是 ``q_features`` 的被选动作特征（票 02 的校准报告从 ``s|`` 子集重算 V），
    所以这条同时钉住「样本特征重算 = ``v_readout(view)``」的逐位一致。
    """
    query, action = captured["queries"][0]
    view = query.view
    state = q_state_features(view)
    s_only = {
        key: value
        for key, value in q_features(query, action).items()
        if key.startswith("s|")
    }
    assert s_only == state, "q_features 的 s| 部分必须与 q_state_features 逐键相等"
    total = V_EVAL_V1.intercept
    for key, value in s_only.items():
        total += Q_EVAL_V1.weight(key) * value
    expected = _sigmoid(total / V_EVAL_V1.temperature)

    calls: list[PlayerView] = []
    original = qreadout.q_state_features

    def spy(target: PlayerView) -> dict[str, float]:
        calls.append(target)
        return original(target)

    monkeypatch.setattr(qreadout, "q_state_features", spy)
    reading = v_readout(view)
    assert calls == [view], "V 读数必须经 qreadout.q_state_features 取 s|（且只取一次）"
    assert reading.p_actor_side == expected, (
        "样本的 s| 子集重算 V 必须与 v_readout(view) 逐位相等（票 02 报告同一公式）"
    )


# ---------------------------------------------------------------------------
# ⑤ 票 02：vval-1 批入口 + 校准报告（小夹具，不跑 256 副采集 / 真实对局）
# ---------------------------------------------------------------------------


def _write_named_fixture(path: Path, *, batch: str, named) -> dict[str, object]:
    """写一个小型 ``sgs.qeval.samples.v1`` 文件（2 局 × 3 询问；partial；只做夹具）。"""
    seeds = named.seeds[:2]
    header: dict[str, object] = {
        "schema": qeval_train.DATASET_SCHEMA,
        "batch": batch,
        "batch_deals": named.deals,
        "batch_sha256": named.sha256,
        "deals": len(seeds),
        "seed_sha256": hashlib.sha256(
            "".join(f"{seed}\n" for seed in seeds).encode("utf-8")
        ).hexdigest(),
        "partial": True,
        "players": 3,
        "mode": "pve",
        "profile": "doudizhu",
        "deck_profile": "standard_ex_160",
        "random_seats": False,
        "random_seat_rate": 0.0,
        "random_seat_stream": qeval_train.RANDOM_SEAT_STREAM,
        "reference": {
            "commit": "1" * 40,
            "heuristic_sha256": "2" * 64,
            "weights_sha256": "3" * 64,
            "features_sha256": "4" * 64,
            "weights_module_sha256": "5" * 64,
            "manifest_v1_sha256": "6" * 64,
        },
    }
    lines: list[dict[str, object]] = [header]
    sample_count = 0
    for index, seed in enumerate(seeds):
        landlord = index
        sides = ["enemy" if seat == landlord else "ally" for seat in range(3)]
        won = [True, False, True] if index == 0 else [False, True, True]
        lines.append(
            {
                "t": "game",
                "s": seed,
                "l": landlord,
                "sides": sides,
                "heroes": ["hero.a", "hero.b", "hero.c"],
                "policies": ["heuristic"] * 3,
                "won": won,
            }
        )
        for seat in range(3):
            role = "landlord" if seat == landlord else "farmer"
            flat: list[object] = [
                "s|hp|self",
                4.0 + seat,
                "s|deck_count",
                10.0 - index,
                "q|kind|PLAY_PHASE",
                1.0,
            ]
            if role == "landlord":
                flat += ["s|actor_landlord", 1.0]
            lines.append(
                {
                    "t": "samp",
                    "s": seed,
                    "p": seat,
                    "q": seat,
                    "k": "PLAY_PHASE",
                    "y": 1 if won[seat] else 0,
                    "side": sides[seat],
                    "role": role,
                    "f": flat,
                }
            )
            sample_count += 1
    lines.append(
        {"t": "end", "games": len(seeds), "samples": sample_count, "errors": 0}
    )
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(
                json.dumps(line, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            handle.write("\n")
    return header


def _write_vval_fixture(path: Path) -> dict[str, object]:
    return _write_named_fixture(path, batch="vval-1", named=derive_veval_batch("vval-1"))


def test_the_vval_report_fields_match_v0a_and_v0b(tmp_path: Path) -> None:
    """报告字段齐全（批 / sha / 两套参照 / V 版本 / 样本量 / 三片校准 + V0b 参考）。"""
    samples = tmp_path / "vval-1.samples.jsonl.gz"
    header = _write_vval_fixture(samples)
    report_path = tmp_path / "v-eval-v1.report.json"
    summary_path = tmp_path / "v-eval-v1.md"
    report = run_vreadout(
        batch="vval-1",
        samples=samples,
        report_path=report_path,
        summary_path=summary_path,
    )
    stored = json.loads(report_path.read_text(encoding="utf-8"))
    assert stored == report
    assert report["schema"] == VREPORT_SCHEMA
    assert report["version"] == V_EVAL_V1.name == "v-eval-v1"
    assert report["source"] == "q-eval-v1"
    assert report["v_model"] == {
        "name": V_EVAL_V1.name,
        "source": V_EVAL_V1.source,
        "intercept": -1.362,
        "temperature": 5.0,
        "weights_source_sha256": V_EVAL_V1.weights_source_sha256,
        "weights_source": "tools/ai_eval/qweights_data.py",
    }
    assert report["v_model"]["weights_source_sha256"] == hashlib.sha256(
        WEIGHTS_PATH.read_bytes()
    ).hexdigest()
    assert report["q_model"]["weights_source_sha256"] == V_EVAL_V1.weights_source_sha256
    assert report["q_model"]["training_reference"] == {
        "commit": Q_EVAL_V1_META["reference_commit"],
        "heuristic_sha256": Q_EVAL_V1_META["heuristic_sha256"],
        "weights_data_sha256": Q_EVAL_V1_META["reference_weights_sha256"],
        "features_sha256": Q_EVAL_V1_META["features_sha256"],
    }
    named = derive_veval_batch("vval-1")
    batch = report["batch"]
    assert batch["name"] == "vval-1" == VVAL_BATCH
    assert batch["deals"] == 256 and batch["deals_collected"] == 2
    assert batch["partial"] is True
    assert batch["sha256"] == named.sha256
    assert batch["seed_sha256"] == header["seed_sha256"]
    assert batch["file"] == str(samples)
    assert batch["file_sha256"] == hashlib.sha256(samples.read_bytes()).hexdigest()
    assert batch["samples"] == 6 and batch["games"] == 2 and batch["errors"] == 0
    assert batch["random_seats"] is False
    assert batch["policies"] == {"heuristic": 6, "random": 0}
    assert report["reference"] == header["reference"]
    assert report["counts"] == {
        "games": 2,
        "samples": 6,
        "positive": 4,
        "negative": 2,
        "errors": 0,
    }
    assert report["complete"] is False, "小夹具是 partial，报告不得冒充完整"

    dataset = qeval_train.load_samples(samples, allowed_batches=("vval-1",))
    labels = [sample.y for sample in dataset.samples]
    roles = [sample.role for sample in dataset.samples]
    v_probs = [
        v_value(
            {
                key: value
                for key, value in sample.features.items()
                if key.startswith("s|")
            }
        )
        for sample in dataset.samples
    ]
    q_probs = qeval_train.predict_probs(
        dataset,
        {key: Q_EVAL_V1.weight(key) for key in dataset.all_keys()},
        intercept=Q_EVAL_V1.intercept,
        temperature=Q_EVAL_V1.temperature,
    )

    def expected(probs: list[float]) -> dict[str, object]:
        return {
            "overall": qeval_train.calibration_metrics(probs, labels),
            "landlord": qeval_train.calibration_metrics(
                [p for p, role in zip(probs, roles, strict=True) if role == "landlord"],
                [y for y, role in zip(labels, roles, strict=True) if role == "landlord"],
            ),
            "farmer": qeval_train.calibration_metrics(
                [p for p, role in zip(probs, roles, strict=True) if role == "farmer"],
                [y for y, role in zip(labels, roles, strict=True) if role == "farmer"],
            ),
        }

    assert report["calibration"]["v0a_s"] == expected(v_probs)
    assert report["calibration"]["v0b"] == expected(q_probs)
    assert (
        report["calibration"]["v0a_s"]["overall"]["log_loss"]
        != report["calibration"]["v0b"]["overall"]["log_loss"]
    ), "V0b 是完整 Q(s, 被选动作) 参考读数，不是 V0a_s 的副本"
    assert report["calibration"]["v0a_s"]["overall"]["n"] == 6
    assert report["calibration"]["v0a_s"]["landlord"]["n"] == 2
    assert report["calibration"]["v0a_s"]["farmer"]["n"] == 4
    for name in ("v0a_s", "v0b"):
        for slice_name in ("overall", "landlord", "farmer"):
            metrics = report["calibration"][name][slice_name]
            for field in (
                "n",
                "base_rate",
                "log_loss",
                "brier",
                "ece",
                "base_log_loss",
                "base_brier",
                "base_ece",
                "delta_log_loss",
                "delta_brier",
            ):
                assert field in metrics, f"{name}.{slice_name} 缺 {field}"

    text = summary_path.read_text(encoding="utf-8")
    assert text == render_vreport_md(report)
    for needle in (
        "v-eval-v1",
        "vval-1",
        named.sha256,
        batch["file_sha256"],
        header["reference"]["commit"],
        Q_EVAL_V1_META["reference_commit"],
        "V0a_s",
        "V0b",
        "恒先验",
        "overall",
        "landlord",
        "farmer",
        "b = -1.362",
        "T = 5.0",
    ):
        assert needle in text, f"人读稿缺 {needle!r}"


def test_the_vreport_regeneration_is_byte_identical(tmp_path: Path) -> None:
    """同输入重生成逐字节一致（不写时间戳）；JSON 与 Markdown 都钉住。"""
    samples = tmp_path / "vval-1.samples.jsonl.gz"
    _write_vval_fixture(samples)
    outputs = []
    for index in range(2):
        report_path = tmp_path / f"report-{index}.json"
        summary_path = tmp_path / f"report-{index}.md"
        run_vreadout(
            batch="vval-1",
            samples=samples,
            report_path=report_path,
            summary_path=summary_path,
        )
        outputs.append((report_path.read_bytes(), summary_path.read_bytes()))
    assert outputs[0] == outputs[1]
    text = outputs[0][0].decode("utf-8")
    assert "generated_at" not in text and "timestamp" not in text


def test_vreadout_fails_closed_on_missing_file_bad_batch_and_non_v_batches(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.jsonl.gz"
    with pytest.raises(AiEvalSpecError):
        run_vreadout(
            batch="vval-1",
            samples=missing,
            report_path=tmp_path / "r.json",
            summary_path=tmp_path / "r.md",
        )
    samples = tmp_path / "vval-1.samples.jsonl.gz"
    _write_vval_fixture(samples)
    with pytest.raises(AiEvalSpecError, match="V 验证批"):
        run_vreadout(
            batch="qeval-dev-1",
            samples=samples,
            report_path=tmp_path / "r.json",
            summary_path=tmp_path / "r.md",
        )
    other = tmp_path / "qeval-dev-1.samples.jsonl.gz"
    _write_named_fixture(
        other, batch="qeval-dev-1", named=derive_qeval_batch("qeval-dev-1")
    )
    with pytest.raises(AiEvalSpecError):
        run_vreadout(
            batch="vval-1",
            samples=other,
            report_path=tmp_path / "r.json",
            summary_path=tmp_path / "r.md",
        )
    dataset = qeval_train.load_samples(other, allowed_batches=("qeval-dev-1",))
    with pytest.raises(AiEvalSpecError, match="V 验证批"):
        build_vreport(dataset, file_sha256="0" * 64)


def test_the_cli_vreadout_command_writes_the_report_and_enforces_the_whitelist(
    tmp_path: Path,
) -> None:
    samples = tmp_path / "vval-1.samples.jsonl.gz"
    _write_vval_fixture(samples)
    report_path = tmp_path / "v-eval-v1.report.json"
    summary_path = tmp_path / "v-eval-v1.md"
    code = ai_eval_main(
        [
            "vreadout",
            "--batch",
            "vval-1",
            "--samples",
            str(samples),
            "--report",
            str(report_path),
            "--summary",
            str(summary_path),
        ]
    )
    assert code == 0
    assert report_path.is_file() and summary_path.is_file()
    assert json.loads(report_path.read_text(encoding="utf-8"))["schema"] == VREPORT_SCHEMA
    bad = ai_eval_main(
        [
            "vreadout",
            "--batch",
            "qeval-dev-1",
            "--samples",
            str(samples),
            "--report",
            str(tmp_path / "bad.json"),
            "--summary",
            str(tmp_path / "bad.md"),
        ]
    )
    assert bad == 2
    assert not (tmp_path / "bad.json").exists()


def test_the_vreport_never_collects_or_runs_games() -> None:
    """报告只读样本：源码里没有采集 / 对局入口；样本加载走 sgs_train.qeval 同一 loader。"""
    source = VREPORT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert "sgs.engine" not in modules
    assert "collect_batch" not in source
    assert "run_one(" not in source
    assert "Engine.new_game" not in source
    assert not {"time", "random", "numpy"} & modules
    assert "load_samples(" in source, "报告必须走 sgs_train.qeval 的 loader"
    assert "sgs_train" in source


def test_qeval_collects_vval_all_reference_and_default_loader_still_rejects_it(
    tmp_path: Path,
) -> None:
    """collect_batch 允许 vval-1（缺省全参照）；load_samples 缺省 fit 白名单不放松。"""
    out = tmp_path / "vval-1.samples.jsonl.gz"
    summary = qeval_train.collect_batch(
        "vval-1", out_path=out, limit=1, workers=1, progress=False
    )
    assert summary["partial"] is True
    assert summary["games"] == 1 and summary["errors"] == []
    dataset = qeval_train.load_samples(out, allowed_batches=("vval-1",))
    seed = derive_veval_batch("vval-1").seeds[0]
    assert dataset.header["schema"] == qeval_train.DATASET_SCHEMA
    assert dataset.header["batch"] == "vval-1"
    assert dataset.header["random_seats"] is False
    assert dataset.games[0].seed == seed
    assert dataset.games[0].policies == ("heuristic", "heuristic", "heuristic")
    with pytest.raises(qeval_train.QEvalError):
        qeval_train.load_samples(out)
    with pytest.raises(qeval_train.QEvalError, match="全参照"):
        qeval_train.collect_batch(
            "vval-1",
            out_path=tmp_path / "bad.jsonl.gz",
            limit=1,
            workers=1,
            random_seats=True,
            progress=False,
        )

"""Q 读数 + 斗地主 profile + 行为 Q 训练（ai-qeval 票 03 / 04；spec §2.1 / §2.3 / §2.4）。

票面判据：

1. **Q 读数**（`tools/ai_eval/qreadout.py`）：纯函数、确定（同输入同输出 / 跨
   `PYTHONHASHSEED`）；B / A / C **同源** `features.frame`（不另算第二份）；锚 = 票 01
   manifest v1（本文件钉住规则与代表值）；**不 import `sgs.engine`**、不读隐藏状态。
2. **不改变决策**：`heuristic.py` 不 import Q；同种子斗地主逐决策不变（跑一遍带 Q 读数
   的游戏、与不带的逐条比）；47 条金录像逐字节不变（真源仍是 `tools/check_goldens.sh`）。
3. **斗地主 profile**（`tools/ai_eval/doudizhu.py` + `qexam` 子命令骨架）：产品发牌
   （`sgs_doudizhu` 一份）、两侧标签（友 / 敌）、版本加载复用 `load_version`、命名批复用
   `derive_qeval_batch`；**不改身份局路径**（`quick` / `promote` / `seal` 的常量钉住）。
4. **票 04**：`tools/sgs_train/qeval.py` 的斗地主采集 / 行为 Q 拟合 / 校准（只记被选动作，
   不读 sealed / gold）；`tools/ai_eval/qweights_data.py` + `qmodels.py` 是 ``q-eval-v1``
   草稿的 tool 侧落点，不进决策路径。

本文件登记在 `web` 票档（`tests/run_all.sh`）：改动面是 `tools/ai_eval/*` / `tools/sgs_train/*`；
500 局采集与拟合数据落 `runs/`（gitignored），不进票档；本文件只跑 1 局小样本。
"""

from __future__ import annotations

import ast
import copy
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _entry in (ROOT / "tools", ROOT / "src"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from ai_eval import (  # noqa: E402
    ANCHOR_MODEL,
    AiEvalError,
    AiEvalSpecError,
    Point,
    Q_EVAL_V1,
    QModel,
    build_report,
    canonical_action,
    continuation_seed,
    derive_qeval_batch,
    directed_engine,
    directed_game,
    doudizhu_deal,
    doudizhu_spec,
    gold_pool,
    load_gold,
    point_query,
    q_anchor,
    q_features,
    q_model,
    q_value,
    reference_game,
    run_qexam,
    run_qgold,
    sample_points,
    seat_side,
    seat_won,
    select_gold_points,
)
from ai_eval import director as director_profile  # noqa: E402
from ai_eval import doudizhu as doudizhu_profile  # noqa: E402
from ai_eval import qcanary, qreadout, qreport, qsealed, qthresholds, run as identity_run  # noqa: E402
from ai_eval import watch as watch_profile  # noqa: E402
from ai_eval.qmodels import Q_EVAL_V1_META  # noqa: E402
from ai_eval.versions import DEFAULT_VERSIONS_DIR, load_version, repository_root  # noqa: E402
from sgs.agents import HeuristicPlayer, features  # noqa: E402
from sgs.agents import weights as weight_module  # noqa: E402
from sgs.data import Identity, load_content_pack  # noqa: E402
from sgs.engine import Engine, ai_stream, dump_journal, read_journal  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    Cause,
    EndPhase,
    FactKind,
    Pass,
    PeachQuery,
    Phase,
    PlayerPublic,
    PlayerView,
    PublicEvent,
    SelectOption,
    SelectOptionQuery,
    SelectOptions,
    SelectOptionsQuery,
    UseCard,
    Zone,
)
from sgs.timing import Timing  # noqa: E402
from sgs_batch import run_one  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE, doudizhu_all_ai_config  # noqa: E402
from sgs_train import qeval as qeval_train  # noqa: E402

READOUT_PATH = ROOT / "tools" / "ai_eval" / "qreadout.py"
HEURISTIC_PATH = ROOT / "src" / "sgs" / "agents" / "heuristic.py"
PACK = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
SEED = derive_qeval_batch("qeval-gold-1").seeds[0]
"""固定种子：票 02 的 qeval 命名批第一副（产品发牌 + 斗地主 3 人）。"""


# ---------------------------------------------------------------------------
# 夹具：一局斗地主（真实询问流）
# ---------------------------------------------------------------------------


class _Recorder:
    """委托启发式；记录每条决策，并保留前 `keep` 个询问供特征测试。"""

    def __init__(self, seed: int, seat: int, *, keep: int = 4, probe: bool = False) -> None:
        self.inner = HeuristicPlayer(ai_stream(seed, seat))
        self.keep = keep
        self.probe = probe
        self.queries: list[tuple[object, object]] = []
        self.decisions: list[tuple[object, int, object]] = []
        self._kept = 0

    def respond(self, query):
        if self.probe:
            for action in query.legal_actions:
                q_value(query, action)
        action = self.inner.respond(query)
        self.decisions.append((query.kind, query.actor, action))
        if self._kept < self.keep:
            self._kept += 1
            self.queries.append((query, action))
        return action


def _play(seed: int, *, probe: bool = False, keep: int = 0):
    spec = doudizhu_spec(seed)
    recorders = [_Recorder(seed, seat, keep=keep, probe=probe) for seat in range(3)]
    engine = Engine.new_game(seed=seed, rule_config=spec.rule_config, pack=PACK)
    engine.run(recorders)
    return engine, recorders


@pytest.fixture(scope="module")
def captured():
    """一局固定种子的斗地主：只留前 4 个询问 / 座位，但记录整局决策。"""
    engine, recorders = _play(SEED, keep=4)
    assert engine.finished, "夹具局必须先跑完（否则后面的覆盖断言会空转）"
    return {
        "engine": engine,
        "decisions": tuple(
            decision for recorder in recorders for decision in recorder.decisions
        ),
        "queries": tuple(
            pair for recorder in recorders for pair in recorder.queries
        ),
    }


def _families(feature_map: dict[str, float]) -> set[str]:
    return {key.partition("|")[0] for key in feature_map}


# ---------------------------------------------------------------------------
# ① Q 读数：纯、确定、同源
# ---------------------------------------------------------------------------


def test_the_q_readout_is_pure_deterministic_and_bounded(captured) -> None:
    """同输入同输出；只留非零；Q ∈ (0,1)；公式 = sigmoid((b+Σwf)/T)。"""
    assert len(captured["queries"]) >= 6, "夹具没抓到足够询问"
    families: set[str] = set()
    checked = 0
    for query, _chosen in captured["queries"]:
        for action in query.legal_actions:
            first = q_features(query, action)
            second = q_features(query, action)
            assert first == second, "同输入两次特征不等"
            assert list(first) == sorted(first), "特征键必须按字典序（累加顺序确定）"
            assert all(value != 0.0 for value in first.values()), "只留非零值"
            families |= _families(first)
            value = q_value(query, action)
            assert value == q_value(query, action), "Q 读数不纯"
            assert 0.0 < value < 1.0 and math.isfinite(value)
            total = ANCHOR_MODEL.intercept + sum(
                ANCHOR_MODEL.weight(key) * weight_value
                for key, weight_value in first.items()
            )
            expected = 1.0 / (1.0 + math.exp(-total / ANCHOR_MODEL.temperature))
            assert value == pytest.approx(expected, rel=1e-12, abs=1e-12)
            checked += 1
    assert checked >= 8, f"只算了 {checked} 个候选"
    assert {"s", "b", "q", "k"} <= families, f"只见到特征族 {sorted(families)}"


def test_q_features_come_from_the_existing_feature_frame(captured) -> None:
    """B / A / C 三族逐键逐值等于 ``features.frame``——Q 不另算第二份。"""
    checked = 0
    for query, _chosen in captured["queries"]:
        for action in query.legal_actions:
            frame = features.frame(query, action)
            got = q_features(query, action)
            sources = (frame.b(), frame.a, frame.c)
            expected = {
                key: value for source in sources for key, value in source.items()
            }
            got_family = {
                key: value
                for key, value in got.items()
                if key.partition("|")[0] in ("b", "a", "c")
            }
            assert got_family == {
                key: value for key, value in expected.items() if value != 0.0
            }, f"{query.kind}: B/A/C 族与 features.frame 不一致"
            checked += 1
    assert checked >= 8, f"只对了 {checked} 个候选"


def test_q_features_call_features_frame_exactly_once(
    monkeypatch: pytest.MonkeyPatch, captured
) -> None:
    """同源不是"看起来像"：每次 Q 特征都走 ``features.frame`` 这一条提取路径。"""
    calls: list[tuple[object, object]] = []
    real = features.frame

    def spy(query, action):
        calls.append((query, action))
        return real(query, action)

    monkeypatch.setattr(features, "frame", spy)
    query, _chosen = captured["queries"][0]
    action = query.legal_actions[0]
    q_features(query, action)
    assert calls == [(query, action)]


def test_q_features_depend_only_on_the_query_and_the_action(captured) -> None:
    """候选顺序 / 其它候选不影响一个候选的特征（Q 是单步读数，不是列表排序）。"""
    query, _chosen = captured["queries"][0]
    action = query.legal_actions[0]
    reordered = query.model_copy(
        update={"legal_actions": tuple(reversed(query.legal_actions))}
    )
    assert q_features(reordered, action) == q_features(query, action)
    assert q_value(reordered, action) == q_value(query, action)


def _three_seat_view(*, public_history=()) -> PlayerView:
    """最小的 2 友 + 1 敌视角（seat 0 = 友；座位 1 = 敌 / 地主；座位 2 = 友）。"""
    return PlayerView(
        seat=0,
        players=(
            PlayerPublic(
                seat=0,
                hp=4,
                hp_max=4,
                hand_count=1,
                alive=True,
                equip=(),
                judge=(),
                identity=Identity.ALLY,
            ),
            PlayerPublic(
                seat=1,
                hp=4,
                hp_max=4,
                hand_count=1,
                alive=True,
                equip=(),
                judge=(),
                identity=Identity.ENEMY,
            ),
            PlayerPublic(
                seat=2,
                hp=4,
                hp_max=4,
                hand_count=1,
                alive=True,
                equip=(),
                judge=(),
                identity=Identity.ALLY,
            ),
        ),
        self_hand=(),
        deck_count=10,
        discard=(),
        processing=(),
        turn_seat=0,
        phase=Phase.PLAY,
        public_history=public_history,
    )


def test_manifest_v1_context_option_and_public_answer_keys() -> None:
    """``q|`` / ``k|`` / ``o|option|`` / ``q|answer|`` 的键语法与锚（manifest v1）。"""
    cause = Cause(
        owner=1,
        skill_id="hero.yuji_mobile.guohuo",
        source="hero:yuji_mobile",
        trigger="t",
        order=0,
    )
    view = _three_seat_view(
        public_history=(
            PublicEvent(
                seq=1,
                kind=FactKind.ANSWER,
                fact_class="answer:SelectOption",
                actor=1,
                targets=(),
                window=None,
                cause=cause,
                payload=SelectOption(answers_seq=1, choice="杀"),
            ),
        )
    )
    query = SelectOptionQuery(
        seq=2,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="质疑还是相信？",
        legal_actions=(
            SelectOption(answers_seq=2, choice="guohuo_trust"),
            SelectOption(answers_seq=2, choice="guohuo_doubt"),
        ),
        view=view,
        skill_id="hero.yuji_mobile.guohuo:doubt",
        options=("guohuo_trust", "guohuo_doubt"),
        ask_skill="hero.yuji_mobile.guohuo",
    )
    trust = q_features(query, query.legal_actions[0])
    doubt = q_features(query, query.legal_actions[1])

    assert trust["q|kind|SELECT_OPTION"] == 1.0
    assert trust["q|skill|hero.yuji_mobile.guohuo"] == 1.0
    assert trust["q|step|hero.yuji_mobile.guohuo:doubt"] == 1.0
    assert trust["k|action|SelectOption"] == 1.0
    assert trust["o|option|guohuo_trust"] == 1.0
    assert "o|option|guohuo_doubt" not in trust
    assert doubt["o|option|guohuo_doubt"] == 1.0
    assert "o|option|guohuo_trust" not in doubt
    assert trust["q|answer|known_enemy|hero.yuji_mobile.guohuo|杀"] == 1.0
    assert trust["s|hp|known_enemy"] == 4.0
    assert trust["s|hp|known_ally"] == 4.0
    # 蛊惑的质疑 / 相信锚 0（manifest v1）——特征能区分，数值等数据 / 金标。
    assert q_anchor("o|option|guohuo_trust") == 0.0
    assert q_anchor("o|option|guohuo_doubt") == 0.0


def test_manifest_v1_multi_options_seat_options_and_peach_target() -> None:
    """多选选项的每个选项各一条 ``o|option|``；``seat:N`` 进 ``x|target``；求桃进 ``q|target``。"""
    view = _three_seat_view()
    select_options = SelectOptionsQuery(
        seq=3,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="令哪些角色各摸一张？",
        legal_actions=(SelectOptions(answers_seq=3, choices=("seat:1",)),),
        view=view,
        skill_id="hero.test.seats",
        options=("seat:1",),
        ask_skill="hero.test",
    )
    feats = q_features(select_options, select_options.legal_actions[0])
    assert feats["q|kind|SELECT_OPTIONS"] == 1.0
    assert feats["q|step|hero.test.seats"] == 1.0
    assert feats["k|action|SelectOptions"] == 1.0
    assert feats["o|option|seat:1"] == 1.0
    # 座位选项进**目标集合**（x|target），不是询问级 q|target。
    assert "q|target|known_enemy" not in feats
    x_target = {
        key: value for key, value in feats.items() if key.startswith("x|target|known_enemy|")
    }
    assert x_target, "seat:N 选项的座位必须进目标集合"
    for key, value in x_target.items():
        name = key.rsplit("|", 1)[1]
        assert value == feats[f"b|{name}"]

    peach = PeachQuery(
        seq=4,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="是否对濒死角色使用【桃】？",
        legal_actions=(Pass(answers_seq=4),),
        view=view,
        dying=1,
    )
    peach_feats = q_features(peach, peach.legal_actions[0])
    assert peach_feats["q|kind|PEACH"] == 1.0
    assert peach_feats["q|target|known_enemy"] == 1.0
    assert peach_feats["k|action|Pass"] == 1.0


def test_manifest_v1_interaction_keys_follow_the_target_relation(captured) -> None:
    """``x|role|landlord|<b_item>`` / ``x|target|<relation>|<b_item>`` / ``x|skill|``。"""
    checked = 0
    for query, _chosen in captured["queries"]:
        for action in query.legal_actions:
            feats = q_features(query, action)
            frame = features.frame(query, action)
            b_items = {key: value for key, value in frame.b().items() if value != 0.0}
            if isinstance(action, SelectOption):
                assert feats[f"o|option|{action.choice}"] == 1.0
            if action.kind == "ActivateSkill":
                assert feats[f"x|skill|{action.skill_id}"] == 1.0
            if action.kind == "UseCard" and action.targets:
                for b_key, value in b_items.items():
                    name = b_key.partition("|")[2]
                    target_relations = {
                        features.relation_class(query.view, seat)
                        for seat in action.targets
                    }
                    for relation in target_relations:
                        assert feats[f"x|target|{relation}|{name}"] == value
            actor = query.view.players[query.view.seat]
            if actor.identity is Identity.ENEMY and b_items:
                for b_key, value in b_items.items():
                    name = b_key.partition("|")[2]
                    assert feats[f"x|role|landlord|{name}"] == value
            checked += 1
    assert checked >= 8, f"只对了 {checked} 个候选"


# ---------------------------------------------------------------------------
# ② 锚（票 01 manifest v1）与 QModel
# ---------------------------------------------------------------------------


def test_q_anchors_match_manifest_v1_regions() -> None:
    """锚是票 01 清单的那一套（B 1.0 / C 关系系数 / 状态因子 / 牌价 / 选项 / 其余 0）。"""
    assert q_anchor("s|hp|self") == 1.0
    assert q_anchor("s|hp|known_ally") == 1.0
    assert q_anchor("s|hp|known_enemy") == -1.0
    assert q_anchor("s|hp|unknown") == 0.0
    assert q_anchor("s|armor|known_enemy") == -1.0
    assert q_anchor("s|equip_count|known_ally") == 0.2
    assert q_anchor("s|equip_count|known_enemy") == -0.2
    assert q_anchor("s|alive|known_enemy") == -1.0
    assert q_anchor("s|hand_count|known_ally") == 0.7
    assert q_anchor("s|hand_count|known_enemy") == -0.7
    assert q_anchor("s|hand_count|unknown") == 0.0
    assert q_anchor("s|actor_landlord") == 0.0
    assert q_anchor("s|deck_count") == 0.0
    assert q_anchor("s|phase|play") == 0.0
    assert q_anchor("s|own_hand|peach") == 6.0
    assert q_anchor("s|own_hand|slash") == 3.0
    assert q_anchor("s|own_hand|eight_diagrams") == 2.2
    assert q_anchor("b|期望伤害") == 1.0
    assert q_anchor("c|move:DRAW|known_enemy") == 5.0
    assert q_anchor("c|move:DRAW|known_ally") == -5.0
    # A 族：常量档读 SKILL_VALUES 的手写值，形状档回落典型价 2.0。
    assert q_anchor("a|mode.doudizhu.feiyang|PHASE_JUDGE|0|move:DRAW|known_enemy") == 1.6
    assert q_anchor("a|hero.liubei.rende|t|0|f|known_enemy") == 2.0
    assert q_anchor("o|option|moukui:discard") == 1.4
    assert q_anchor("o|option|guohuo_trust") == 0.0
    assert q_anchor("o|option|未登记") == 0.0
    assert q_anchor("q|kind|PLAY_PHASE") == 0.0
    assert q_anchor("k|action|UseCard") == 0.0
    assert q_anchor("x|target|known_enemy|期望伤害") == 0.0
    assert q_anchor("x|skill|mode.doudizhu.feiyang") == 0.0
    for bad in ("s|hp|bogus", "s|hand_count|self", "s|phase|nope", "o|option", "z|x", ""):
        with pytest.raises(ValueError):
            q_anchor(bad)


def test_the_anchor_model_is_all_anchors_and_a_fitted_row_wins() -> None:
    """``ANCHOR_MODEL`` 空表 ⇒ 读锚；拟合表给了行 ⇒ 读拟合值（票 04 的读法入口）。"""
    assert ANCHOR_MODEL.name == "q-eval-anchors-v1"
    assert ANCHOR_MODEL.weights == {}
    assert ANCHOR_MODEL.weight("b|期望伤害") == 1.0
    assert ANCHOR_MODEL.weight("s|hp|known_enemy") == -1.0
    fitted = QModel(
        name="q-eval-test",
        weights={"b|期望伤害": 2.5, "q|kind|PLAY_PHASE": 1.0},
        temperature=4.0,
        intercept=-0.5,
    )
    assert fitted.weight("b|期望伤害") == 2.5
    assert fitted.weight("b|牌价") == 1.0
    assert fitted.weight("s|hp|known_enemy") == -1.0


# ---------------------------------------------------------------------------
# ③ 不改变决策 / 无隐藏读
# ---------------------------------------------------------------------------


def test_the_q_readout_never_imports_the_engine_or_hidden_state() -> None:
    """源码扫描：不 import ``sgs.engine``；不读 ``GameState``；无 IO / 时钟 / 随机 / numpy。"""
    tree = ast.parse(READOUT_PATH.read_text(encoding="utf-8"))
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
    }
    assert not (forbidden & set(imported)), f"Q 读数 import 了禁止项：{sorted(forbidden & set(imported))}"
    for module, names in imported.items():
        if module == "sgs.state":
            assert "GameState" not in names, "Q 读数不得 import GameState"
            assert "project" not in names, "Q 读数不得从 GameState 投影（它只拿 query.view）"
    names = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
    } | {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
    }
    assert "GameState" not in names, "Q 读数不得引用 GameState（哪怕只是名字）"
    source = READOUT_PATH.read_text(encoding="utf-8")
    assert "features.frame" in source, "B/A/C 必须走 features.frame（同源）"


def test_the_heuristic_never_imports_the_q_readout() -> None:
    """决策路径（``heuristic.py``）不 import Q 读数：源码里没有这条边。"""
    source = HEURISTIC_PATH.read_text(encoding="utf-8")
    assert "qreadout" not in source
    assert "q_eval" not in source
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert not {module for module in modules if module.startswith("ai_eval")}
    attributes = {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    }
    assert "qreadout" not in attributes


def test_q_readout_does_not_move_a_same_seed_doudizhu_game(captured) -> None:
    """同种子斗地主：每个询问都跑一遍 Q 读数，决策与记录流逐条等于不带的基线。"""
    probed_engine, recorders = _play(SEED, probe=True)
    probed = tuple(
        decision for recorder in recorders for decision in recorder.decisions
    )
    plain = captured["decisions"]
    assert len(plain) >= 30, f"基线局只有 {len(plain)} 条决策"
    assert probed == plain, "Q 读数改变了决策（不该——它只读查询、不改状态）"
    assert probed_engine.journal() == captured["engine"].journal(), (
        "Q 读数改了记录流（不该——它不写任何状态）"
    )


def test_the_golden_replays_are_byte_identical_after_the_q_readout_lands() -> None:
    """47 条标准 108 金录像逐字节不变（真源 = `tools/check_goldens.sh`，本票不另抄判据）。"""
    completed = subprocess.run(
        ["bash", "tools/check_goldens.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "逐字节不变" in completed.stdout, completed.stdout


def test_the_q_readout_is_byte_identical_across_python_hash_seeds(tmp_path: Path) -> None:
    """跨 ``PYTHONHASHSEED`` 逐字节：子进程各跑一遍，摘要必须相同。"""
    script = tmp_path / "probe_qreadout.py"
    script.write_text(
        """
import hashlib, json, sys
from sgs.agents import HeuristicPlayer
from sgs.data import load_content_pack
from sgs.engine import Engine, ai_stream
from sgs_doudizhu import doudizhu_all_ai_config
from ai_eval import q_features, q_value

seed = int(sys.argv[1])
config = doudizhu_all_ai_config(seed)
pack = load_content_pack(deck_profile="standard_ex_160")
rows = []

class Capture:
    def __init__(self, seat):
        self.inner = HeuristicPlayer(ai_stream(seed, seat))
        self.kept = 0
    def respond(self, query):
        if self.kept < 3:
            self.kept += 1
            for action in query.legal_actions:
                rows.append([
                    query.kind, query.actor, query.seq,
                    sorted(q_features(query, action).items()),
                    q_value(query, action),
                ])
        return self.inner.respond(query)

engine = Engine.new_game(seed=seed, rule_config=config, pack=pack)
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
    assert digests[0] == digests[1], "跨 PYTHONHASHSEED 的 Q 特征 / 读数不一致"


# ---------------------------------------------------------------------------
# ④ 斗地主 profile 与 Q 考卷骨架
# ---------------------------------------------------------------------------


def test_the_doudizhu_profile_uses_the_product_deal_and_two_sides() -> None:
    """发牌 = 票 02 共享纯函数；两侧标签 = 友 / 敌（`PveConfig.identities` 原值）。"""
    deal = doudizhu_deal(SEED)
    assert deal.rule_config == doudizhu_all_ai_config(SEED)
    pve = deal.rule_config.pve
    assert pve is not None and pve.variant == "doudizhu"
    assert deal.sides.count("ally") == 2 and deal.sides.count("enemy") == 1
    assert deal.landlord_seat == deal.sides.index("enemy")
    assert deal.rule_config.first_seat == deal.landlord_seat
    assert pve.identities[deal.landlord_seat] is Identity.ENEMY
    for seat in range(3):
        assert seat_side(deal.rule_config, seat) == deal.sides[seat]
    with pytest.raises(AiEvalSpecError):
        seat_side(deal.rule_config, 3)

    spec = doudizhu_spec(SEED)
    assert spec.mode is doudizhu_profile.MODE
    assert spec.players == 3
    assert spec.rule_config == deal.rule_config
    assert spec.deck_profile == "standard_ex_160"
    assert spec.hero_pool is None


def test_the_doudizhu_profile_runs_a_product_game_and_labels_the_two_sides() -> None:
    """``doudizhu_spec`` 可直接过 ``sgs_batch.run_one``；终局标签读 seats[].won。"""
    spec = doudizhu_spec(SEED)
    result = run_one(spec, pack=PACK)
    assert result.finished and result.error is None, result.error
    outcome = result.outcome
    assert outcome is not None
    assert outcome["side"] in ("ally", "enemy")
    winners = set(outcome["winners"])
    for seat in range(3):
        assert seat_won(result, seat) is (seat in winners)
        assert seat_won(result, seat) is result.seats[seat].won
        assert seat_side(spec.rule_config, seat) in ("ally", "enemy")
    assert sum(1 for seat in range(3) if seat_won(result, seat)) in (1, 2)


def _canonical(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def test_qexam_skeleton_is_the_named_batch_deal_sheet_plus_version_metadata() -> None:
    """qexam 骨架：命名批 + 产品建局表摘要 + 版本元数据；未知批 / 重复版本 fail-closed。"""
    result = run_qexam(batch="qeval-gold-1", versions=("HEAD",))
    assert set(result) == {
        "schema",
        "tier",
        "profile",
        "mode",
        "players",
        "deck_profile",
        "seed_batch",
        "exam",
        "versions",
        "errors",
    }
    assert result["schema"] == "sgs.ai_eval.v1"
    assert result["tier"] == "qexam"
    assert result["profile"] == "doudizhu"
    assert result["mode"] == "pve"
    assert result["players"] == 3
    assert result["deck_profile"] == "standard_ex_160"
    assert result["errors"] == 0
    named = derive_qeval_batch("qeval-gold-1")
    assert result["seed_batch"] == named.to_dict()
    assert result["exam"]["deals"] == named.deals
    assert sum(result["exam"]["landlord_seats"]) == named.deals
    rows = []
    for seed in named.seeds:
        config = doudizhu_all_ai_config(seed)
        rows.append(
            _canonical(
                {
                    "seed": seed,
                    "landlord_seat": doudizhu_deal(seed).landlord_seat,
                    "sides": list(doudizhu_deal(seed).sides),
                    "rule_config": config.model_dump(mode="json"),
                }
            )
        )
    expected = hashlib.sha256(
        "".join(f"{row}\n" for row in rows).encode("utf-8")
    ).hexdigest()
    assert result["exam"]["sha256"] == expected

    entry = result["versions"][0]
    assert entry["ref"] == "HEAD"
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert entry["commit"] == head
    heuristic = subprocess.run(
        ["git", "-C", str(ROOT), "show", "HEAD:src/sgs/agents/heuristic.py"],
        capture_output=True,
        check=True,
    ).stdout
    assert entry["heuristic_sha256"] == hashlib.sha256(heuristic).hexdigest()
    assert entry["weights_frozen"] is True

    again = run_qexam(batch="qeval-gold-1")
    assert again["exam"] == result["exam"], "同批同树必须得到同一张建局表"
    assert again["versions"] == []

    with pytest.raises(AiEvalSpecError):
        run_qexam(batch="qeval-train-2")
    with pytest.raises(AiEvalSpecError):
        run_qexam(batch="qeval-gold-1", versions=("HEAD", "HEAD"))
    with pytest.raises(AiEvalSpecError):
        run_qexam(batch="qeval-gold-1", versions="HEAD")  # type: ignore[arg-type]


def test_the_qexam_cli_runs_the_skeleton_and_leaves_the_identity_path_alone(
    tmp_path: Path,
) -> None:
    """CLI ``qexam`` 走得通；身份局三档的常量与参数面一字不动。"""
    out = tmp_path / "qexam.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "tools")
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ai_eval",
            "qexam",
            "--batch",
            "qeval-gold-1",
            "--versions",
            "HEAD",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["tier"] == "qexam"
    assert payload["exam"]["deals"] == 25
    assert "qexam batch=qeval-gold-1" in completed.stderr
    assert "version=HEAD" in completed.stderr

    bad = subprocess.run(
        [sys.executable, "-m", "ai_eval", "qexam", "--batch", "nope"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert bad.returncode == 2
    assert "参数错误" in bad.stderr

    # 身份局路径的固定口径（`run.py` 的常量 / 缺省副数）——本票不改它。
    assert identity_run.MODE == "identity"
    assert identity_run.PLAYERS == 5
    assert identity_run.SEAL_DEALS == 1024
    from ai_eval import cli

    args = cli._parser().parse_args(["quick", "--baseline", "HEAD"])
    assert args.command == "quick"
    assert args.deals == 128
    assert cli._parser().parse_args(["qexam", "--batch", "qeval-gold-1"]).command == "qexam"


# ---------------------------------------------------------------------------
# ⑤ 票 04：斗地主采集 / 行为 Q 拟合 / q-eval-v1 草稿
# ---------------------------------------------------------------------------


def _write_qeval_dataset(
    path: Path,
    *,
    batch: str,
    landlord: int,
    won: tuple[bool, bool, bool],
    rows: list[tuple[int, float]],
) -> int:
    """写一个 1 局的最小 ``sgs.qeval.samples.v1`` 文件（测试用；不做真实对局）。"""
    named = derive_qeval_batch(batch)
    seed = named.seeds[0]
    sides = ["enemy" if seat == landlord else "ally" for seat in range(3)]
    header = {
        "schema": qeval_train.DATASET_SCHEMA,
        "batch": batch,
        "batch_deals": named.deals,
        "batch_sha256": named.sha256,
        "deals": 1,
        "seed_sha256": hashlib.sha256(f"{seed}\n".encode("utf-8")).hexdigest(),
        "partial": True,
        "players": 3,
        "mode": "pve",
        "profile": "doudizhu",
        "deck_profile": "standard_ex_160",
        "random_seats": batch == qeval_train.TRAIN_BATCH,
        "random_seat_rate": 0.2 if batch == qeval_train.TRAIN_BATCH else 0.0,
        "random_seat_stream": qeval_train.RANDOM_SEAT_STREAM,
        "reference": {
            "commit": "0" * 40,
            "heuristic_sha256": "0" * 64,
            "weights_sha256": "0" * 64,
        },
    }
    lines: list[dict[str, object]] = [
        header,
        {
            "t": "game",
            "s": seed,
            "l": landlord,
            "sides": sides,
            "heroes": ["hero.a", "hero.b", "hero.c"],
            "policies": ["heuristic"] * 3,
            "won": list(won),
        },
    ]
    for index, (seat, value) in enumerate(rows):
        lines.append(
            {
                "t": "samp",
                "s": seed,
                "p": seat,
                "q": index,
                "k": "PLAY_PHASE",
                "y": 1 if won[seat] else 0,
                "side": sides[seat],
                "role": "landlord" if seat == landlord else "farmer",
                "f": ["s|deck_count", float(value)],
            }
        )
    lines.append({"t": "end", "games": 1, "samples": len(rows), "errors": 0})
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(
                json.dumps(line, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            handle.write("\n")
    return seed


def test_qeval_reference_facts_pin_the_reference_commit_and_files() -> None:
    """「先钉参照」：commit + heuristic / weights_data / features / weights 的 sha 都能复核。"""
    facts = qeval_train.reference_facts()
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert facts["commit"] == head
    for key, relative in (
        ("heuristic_sha256", "src/sgs/agents/heuristic.py"),
        ("weights_sha256", "src/sgs/agents/weights_data.py"),
        ("features_sha256", "src/sgs/agents/features.py"),
        ("weights_module_sha256", "src/sgs/agents/weights.py"),
    ):
        assert facts[key] == hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
    manifest = ROOT / ".scratch" / "ai-qeval" / "manifest-v1.json"
    if manifest.exists():
        assert facts["manifest_v1_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()


def test_qeval_seat_policies_are_seed_deterministic_and_about_twenty_percent() -> None:
    """train 的随机席位：按种子确定性、约 20%；dev 全参照启发式。"""
    seeds = derive_qeval_batch(qeval_train.TRAIN_BATCH).seeds[:200]
    first = [qeval_train.seat_policies(seed, random_seats=True) for seed in seeds]
    again = [qeval_train.seat_policies(seed, random_seats=True) for seed in seeds]
    assert first == again
    assert all(len(policy) == 3 for policy in first)
    assert all(item in ("heuristic", "random") for policy in first for item in policy)
    random_count = sum(item == "random" for policy in first for item in policy)
    assert 60 <= random_count <= 180, f"200 局 × 3 座位的随机席位 {random_count} 偏离 20% 太远"
    assert qeval_train.seat_policies(seeds[0], random_seats=False) == ("heuristic",) * 3
    # 子流按名字派生：先算策略不改变产品发牌。
    spec = doudizhu_spec(seeds[0])
    qeval_train.seat_policies(seeds[0], random_seats=True)
    assert doudizhu_spec(seeds[0]).rule_config == spec.rule_config


def test_qeval_collection_records_only_the_chosen_action_features_and_label(
    tmp_path: Path,
) -> None:
    """采集入口：产品发牌、只记被选动作的可见面特征 + 终局 seat.won，不记未选候选。"""
    out = tmp_path / "train.jsonl.gz"
    summary = qeval_train.collect_batch(
        qeval_train.TRAIN_BATCH,
        out_path=out,
        limit=1,
        workers=1,
        random_seats=False,
        progress=False,
    )
    assert summary["partial"] is True
    assert summary["deals"] == 1 and summary["games"] == 1 and summary["errors"] == []
    dataset = qeval_train.load_samples(out)
    seed = derive_qeval_batch(qeval_train.TRAIN_BATCH).seeds[0]
    assert len(dataset.games) == 1 and len(dataset.samples) == summary["samples"]
    assert dataset.header["reference"] == qeval_train.reference_facts()
    game = dataset.games[0]
    assert game.seed == seed
    assert game.policies == ("heuristic", "heuristic", "heuristic")
    assert dataset.header["seed_sha256"] == hashlib.sha256(
        f"{seed}\n".encode("utf-8")
    ).hexdigest()
    for sample in dataset.samples:
        assert sample.y == (1 if game.won[sample.seat] else 0)
        assert sample.side == game.sides[sample.seat]
        assert sample.role == ("landlord" if sample.seat == game.landlord else "farmer")
        assert f"q|kind|{sample.kind}" in sample.features
        assert any(key.startswith("k|action|") for key in sample.features)
    # 样本行只有「被选中的那一个动作」的 f；没有候选列表 / 其它候选字段。
    with gzip.open(out, "rt", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle]
    sample_rows = [row for row in rows if row.get("t") == "samp"]
    assert sample_rows and len(sample_rows) == summary["samples"]
    assert all(
        set(row) == {"t", "s", "p", "q", "k", "y", "side", "role", "f"}
        for row in sample_rows
    )
    assert all(len(row["f"]) % 2 == 0 and row["f"] for row in sample_rows)
    assert rows[-1] == {
        "t": "end",
        "games": 1,
        "samples": summary["samples"],
        "errors": 0,
    }


def test_qeval_loader_and_entry_reject_sealed_gold_and_bad_rows(tmp_path: Path) -> None:
    """sealed / gold 不进训练 / 校准；坏行 / 半截文件 fail-closed。"""
    with pytest.raises(qeval_train.QEvalError):
        qeval_train.collect_batch(
            qeval_train.SEALED_BATCH,
            out_path=tmp_path / "sealed.jsonl.gz",
            limit=1,
            workers=1,
            progress=False,
        )
    sealed = tmp_path / "sealed-header.jsonl.gz"
    sealed_header = {
        "schema": qeval_train.DATASET_SCHEMA,
        "batch": qeval_train.SEALED_BATCH,
    }
    with gzip.open(sealed, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(sealed_header) + "\n")
    with pytest.raises(qeval_train.QEvalError):
        qeval_train.load_samples(sealed)

    valid = tmp_path / "valid.jsonl.gz"
    _write_qeval_dataset(
        valid,
        batch=qeval_train.DEV_BATCH,
        landlord=0,
        won=(False, True, True),
        rows=[(0, 0.1), (1, 2.0), (2, 3.0)],
    )
    dataset = qeval_train.load_samples(valid)
    assert [sample.role for sample in dataset.samples] == ["landlord", "farmer", "farmer"]

    bad = tmp_path / "bad.jsonl.gz"
    with gzip.open(valid, "rt", encoding="utf-8") as source:
        lines = source.readlines()
    broken = json.loads(lines[2])
    broken["y"] = 1 - broken["y"]
    lines[2] = json.dumps(broken) + "\n"
    with gzip.open(bad, "wt", encoding="utf-8") as handle:
        handle.writelines(lines)
    with pytest.raises(qeval_train.QEvalError):
        qeval_train.load_samples(bad)


def test_qeval_calibration_metrics_compare_to_the_constant_prior() -> None:
    """log loss / Brier / ECE 的口径 + 恒先验基线（ECE 恒先验为 0）。"""
    metrics = qeval_train.calibration_metrics([0.95, 0.05, 0.9, 0.1], [1, 0, 1, 0])
    assert metrics["n"] == 4
    assert metrics["base_rate"] == pytest.approx(0.5)
    assert metrics["base_log_loss"] == pytest.approx(math.log(2.0))
    assert metrics["base_brier"] == pytest.approx(0.25)
    assert metrics["base_ece"] == 0.0
    assert metrics["log_loss"] < metrics["base_log_loss"]
    assert metrics["brier"] < metrics["base_brier"]
    assert metrics["delta_log_loss"] > 0
    assert metrics["delta_brier"] > 0
    assert metrics["ece"] == pytest.approx(0.075)
    empty = qeval_train.calibration_metrics([], [])
    assert empty["n"] == 0 and empty["log_loss"] is None


def test_qeval_fit_learns_a_signal_and_is_reproducible_without_numpy() -> None:
    """纯 Python 后端也能收敛：拟合出的权重让 log loss / Brier 优于恒先验，整数量化确定。"""
    samples = []
    for index in range(120):
        value = (index % 12) / 11.0 * 4.0 + 0.01
        label = 1 if value > 2.0 else 0
        samples.append(
            qeval_train.Sample(
                seed=1,
                seat=0,
                seq=index,
                kind="PLAY_PHASE",
                side="ally",
                role="farmer",
                y=label,
                features={"s|deck_count": value},
            )
        )
    dataset = qeval_train.Dataset(
        header={"batch": qeval_train.TRAIN_BATCH},
        games=(),
        samples=tuple(samples),
        errors=(),
    )
    fit = qeval_train.fit_behavior_q(
        dataset,
        lambda_weight=1.0,
        max_iterations=200,
        use_numpy=False,
    )
    assert fit.converged
    assert fit.keys == ("s|deck_count",)
    assert fit.rows == (
        ("s|deck_count", int(round(fit.weights["s|deck_count"] * qeval_train.Q_WEIGHT_SCALE))),
    )
    assert fit.intercept_milli == int(
        round(fit.intercept * qeval_train.Q_WEIGHT_SCALE)
    )
    again = qeval_train.fit_behavior_q(
        dataset,
        lambda_weight=1.0,
        max_iterations=200,
        use_numpy=False,
    )
    assert (again.rows, again.intercept_milli) == (fit.rows, fit.intercept_milli)
    metrics = qeval_train.evaluate_dataset(
        dataset,
        {"s|deck_count": fit.rows[0][1] / qeval_train.Q_WEIGHT_SCALE},
        intercept=fit.intercept_milli / qeval_train.Q_WEIGHT_SCALE,
        temperature=qeval_train.Q_TEMPERATURE,
    )["overall"]
    assert metrics["log_loss"] < metrics["base_log_loss"]
    assert metrics["brier"] < metrics["base_brier"]


def test_qeval_run_fit_produces_a_draft_report_and_byte_identical_weights(
    tmp_path: Path,
) -> None:
    """train / dev 文件 → 草稿报告 + 可重渲染权重源码；partial 批不能 --emit。"""
    train_path = tmp_path / "train.jsonl.gz"
    dev_path = tmp_path / "dev.jsonl.gz"
    _write_qeval_dataset(
        train_path,
        batch=qeval_train.TRAIN_BATCH,
        landlord=0,
        won=(False, True, True),
        rows=[
            (0, 0.5),
            (0, 0.6),
            (1, 4.0),
            (1, 4.2),
            (2, 3.8),
            (2, 4.1),
        ],
    )
    _write_qeval_dataset(
        dev_path,
        batch=qeval_train.DEV_BATCH,
        landlord=0,
        won=(False, True, True),
        rows=[
            (0, 0.4),
            (0, 0.7),
            (1, 3.9),
            (1, 4.3),
            (2, 3.7),
            (2, 4.0),
        ],
    )
    report = qeval_train.run_fit(
        train_path,
        dev_path,
        lambda_grid=(1.0, 10.0),
        max_iterations=100,
        use_numpy=False,
        require_full=False,
    )
    assert report["schema"] == qeval_train.REPORT_SCHEMA
    assert report["version"] == "q-eval-v1"
    assert report["status"] == "draft"
    assert report["data"]["train"]["partial"] is True
    assert report["data"]["train"]["random_seats"] is True
    assert report["data"]["dev"]["random_seats"] is False
    assert set(report["calibration"]["dev"]) == {"overall", "landlord", "farmer"}
    assert report["coverage"]["summary"]["keys_seen"] == 1
    assert report["leakage"]["ok"] is True
    assert report["weights"]["rows"] == [["s|deck_count", report["weights"]["rows"][0][1]]]
    source = qeval_train.render_weights_data(report)
    assert source == qeval_train.render_weights_data(report)
    assert "Q_EVAL_V1_ROWS" in source and "s|deck_count" in source
    assert report["weights_source_sha256"] == hashlib.sha256(
        source.encode("utf-8")
    ).hexdigest()
    assert "q-eval-v1 草稿报告" in qeval_train.render_summary_md(report)
    assert "s|deck_count" in qeval_train.render_coverage_md(report)

    emitted = tmp_path / "qweights_data.py"
    code = qeval_train.main(
        [
            "fit",
            "--train",
            str(train_path),
            "--dev",
            str(dev_path),
            "--report",
            str(tmp_path / "report.json"),
            "--emit",
            str(emitted),
            "--allow-partial",
            "--lambda-grid",
            "1",
            "--max-iterations",
            "20",
            "--tolerance",
            "0.01",
        ]
    )
    assert code == 2
    assert not emitted.exists()


def test_qeval_weights_module_is_a_tool_side_draft_outside_the_decision_path() -> None:
    """``q-eval-v1`` 草稿在 tool 侧；决策路径不 import 它（源码扫描）。"""
    assert Q_EVAL_V1.name == "q-eval-v1"
    assert Q_EVAL_V1_META["status"] == "draft"
    assert Q_EVAL_V1.weight("s|hp|unknown") == 0.0
    assert Q_EVAL_V1.weights, "q-eval-v1 必须有拟合权重行"
    assert all("|" in key for key in Q_EVAL_V1.weights)
    assert all(math.isfinite(value) for value in Q_EVAL_V1.weights.values())
    assert q_model("q-eval-v1") is Q_EVAL_V1
    with pytest.raises(ValueError):
        q_model("q-eval-nope")
    source = HEURISTIC_PATH.read_text(encoding="utf-8")
    for token in ("qmodels", "qweights_data", "q_model", "Q_EVAL_V1"):
        assert token not in source


# ---------------------------------------------------------------------------
# ai-qeval 票 05：50 点金标 rollout + 导演（spec §2.5 / §2.6 / §2.8）
# ---------------------------------------------------------------------------


def _gold_point(
    seed: int,
    seq: int,
    *,
    role: str = "farmer",
    kind: str = "PLAY_PHASE",
    candidates: int = 2,
) -> Point:
    """合成一个决定点（只给选点测试用；不进引擎）。"""
    texts = tuple(
        _canonical({"answers_seq": seq, "kind": "Pass", "n": index})
        for index in range(candidates)
    )
    return Point(
        seed=seed,
        seq=seq,
        seat=0,
        kind=kind,
        role=role,
        side="ally",
        candidates=texts,
        chosen=0,
        chosen_action=texts[0],
    )


def test_gold_sampling_is_stratified_deterministic_and_only_from_the_gold_batch() -> None:
    """选点：角色 × 询问类型分层、按规模比例、非空层至少 1；只开 qeval-gold-1。"""
    pool: list[Point] = []
    for index in range(10):
        pool.append(_gold_point(1000 + index, 10 + index, role="farmer", kind="PLAY_PHASE"))
    for index in range(5):
        pool.append(_gold_point(2000 + index, 20 + index, role="landlord", kind="PLAY_PHASE"))
    pool.append(_gold_point(3000, 30, role="farmer", kind="RESPOND"))
    picks = sample_points(pool, total=6)
    assert len(picks) == 6
    assert len({(point.seed, point.seq) for point in picks}) == 6
    assert sample_points(pool, total=6) == picks, "同池同参数必须恒取同一批点"
    strata = {(point.role, point.kind) for point in picks}
    assert strata == {
        ("farmer", "PLAY_PHASE"),
        ("landlord", "PLAY_PHASE"),
        ("farmer", "RESPOND"),
    }, "非空层至少 1（稀有询问类型也要覆盖）"
    sizes = {
        key: sum(1 for point in picks if (point.role, point.kind) == key) for key in strata
    }
    assert sizes[("farmer", "PLAY_PHASE")] > sizes[("landlord", "PLAY_PHASE")]
    assert sizes[("farmer", "PLAY_PHASE")] == 3
    assert sizes[("landlord", "PLAY_PHASE")] == 2
    assert sizes[("farmer", "RESPOND")] == 1
    assert [point.seq for point in picks] == sorted(point.seq for point in picks)
    for point in picks:
        original = next(entry for entry in pool if entry.seed == point.seed)
        assert point.candidates == original.candidates, "每个点取全部合法候选（原序、原串）"
    with pytest.raises(AiEvalSpecError):
        sample_points(pool, total=len(pool) + 1)
    with pytest.raises(AiEvalSpecError):
        sample_points(pool, total=0)

    gold = set(derive_qeval_batch("qeval-gold-1").seeds)
    for other in ("qeval-train-1", "qeval-dev-1", "qeval-sealed-1"):
        assert gold.isdisjoint(derive_qeval_batch(other).seeds), f"金标与 {other} 必须互斥"
    with pytest.raises(AiEvalSpecError):
        select_gold_points(batch="qeval-sealed-1")
    with pytest.raises(AiEvalSpecError):
        select_gold_points(batch="qeval-train-1")
    with pytest.raises(AiEvalSpecError):
        run_qgold(batch="qeval-sealed-1", out=Path("unused.jsonl.gz"))
    with pytest.raises(AiEvalSpecError):
        run_qgold()  # 既没有 --out 也没有 --from


def test_gold_director_replays_injects_and_reproduces_the_reference_game() -> None:
    """导演：重放到决定点 → 注入候选 → 参照策略打完；参照自己那一手复现参照终局。"""
    game = reference_game(SEED)
    assert game.seed == SEED
    assert game.sides.count("ally") == 2 and game.sides.count("enemy") == 1
    assert game.landlord_seat == game.sides.index("enemy")
    assert [point.seq for point in game.points] == sorted(
        point.seq for point in game.points
    )
    assert all(point.seed == SEED for point in game.points)
    assert all(
        point.role == ("landlord" if point.seat == game.landlord_seat else "farmer")
        for point in game.points
    )
    assert all(point.side == game.sides[point.seat] for point in game.points)
    assert all(
        point.candidates and len(set(point.candidates)) == len(point.candidates)
        for point in game.points
    )
    assert any(point.chosen is not None for point in game.points)
    probe = next(
        point for point in game.points if point.chosen is not None and len(point.candidates) >= 2
    )
    query = point_query(SEED, seq=probe.seq, seat=probe.seat)
    assert int(query.seq) == probe.seq and int(query.actor) == probe.seat
    assert tuple(canonical_action(action) for action in query.legal_actions) == probe.candidates, (
        "点上的候选表 = 那一问 legal_actions 的原序整集（全候选）"
    )
    for candidate in probe.candidates:
        result = directed_game(SEED, seq=probe.seq, seat=probe.seat, answer=candidate)
        assert result.finished and result.injected
        assert result.winners and result.side in ("ally", "enemy")
        assert (probe.seat in result.winners) == (result.side == probe.side), (
            "标签 = 终局该座位所在方胜负（winners 与胜方一侧一致）"
        )
    replay = directed_game(
        SEED, seq=probe.seq, seat=probe.seat, answer=probe.candidates[probe.chosen]
    )
    assert replay.winners == game.winners, "注入参照策略自己那一手 + 不重采样 ⇒ 复现参照终局"

    with pytest.raises(AiEvalSpecError):  # 不在候选里的答案要 fail-closed
        directed_game(
            SEED, seq=probe.seq, seat=probe.seat, answer='{"answers_seq":-1,"kind":"Pass"}'
        )
    with pytest.raises(AiEvalSpecError):
        directed_game(SEED, seq=10**9, seat=0, answer=probe.candidates[0])
    with pytest.raises(AiEvalSpecError):
        directed_game(
            SEED, seq=probe.seq, seat=(probe.seat + 1) % 3, answer=probe.candidates[0]
        )


def test_gold_continuation_seeds_are_shared_and_change_the_future() -> None:
    """续播种子：确定 / 按 (seq, r) 派发 / 只换序不清空；换种子真的会改未来。"""
    first = continuation_seed(SEED, 28, 0)
    assert first == continuation_seed(SEED, 28, 0)
    assert first != continuation_seed(SEED, 28, 1), "同一询问的不同续播序号 = 不同种子"
    assert first != continuation_seed(SEED, 29, 0), "不同询问 = 不同种子"
    assert 0 <= first < 1 << 64
    with pytest.raises(AiEvalSpecError):
        continuation_seed(SEED, 28, -1)
    deck = tuple(range(60))
    shuffled = director_profile.resample_deck(deck, first)
    assert shuffled == director_profile.resample_deck(deck, first)
    assert sorted(shuffled) == list(deck), "重采样只是换序，不增不减牌"
    assert shuffled != director_profile.resample_deck(deck, continuation_seed(SEED, 28, 1))

    game = reference_game(SEED)
    found = False
    for point in [point for point in game.points if len(point.candidates) >= 2][:8]:
        answer = point.candidates[0]
        base = directed_game(
            SEED,
            seq=point.seq,
            seat=point.seat,
            answer=answer,
            continuation_seed=continuation_seed(SEED, point.seq, 0),
        )
        again = directed_game(
            SEED,
            seq=point.seq,
            seat=point.seat,
            answer=answer,
            continuation_seed=continuation_seed(SEED, point.seq, 0),
        )
        assert (base.winners, base.side) == (again.winners, again.side), (
            "同 (seed, seq, 候选, 续播种子) 的分支必须逐条复现"
        )
        for index in (1, 2, 3):
            other = directed_game(
                SEED,
                seq=point.seq,
                seat=point.seat,
                answer=answer,
                continuation_seed=continuation_seed(SEED, point.seq, index),
            )
            if (other.winners, other.side) != (base.winners, base.side):
                found = True
                break
        if found:
            break
    assert found, "换续播种子后 8 个决定点 × 4 颗种子都没改变未来（续播重采样没生效？）"

    pool = gold_pool(derive_qeval_batch("qeval-gold-1").seeds[:1])
    picks = sample_points(pool, total=8)
    assert len(picks) == 8
    assert [point.seq for point in picks] == sorted(point.seq for point in picks)


def test_continuation_resample_keeps_the_exposed_deck_prefix() -> None:
    """续播重采样保住**已暴露的牌堆顶**（2026-12-19 验收 P1 回改）。

    - ``resample_deck(deck, seed, keep=k)`` 保前 k 张、只洗后面；缺省 0 = 洗整副（旧行为）；
    - ``continuation_keep_prefix(state, query)``：**普通局面 0 张**（不钉死下一张摸到的牌）；
      空牌堆 0；【舌剑】公开顶牌期间 / 舌剑之杀在结算 / 询问带舌剑清单 ⇒ 1 张；【鹰视】的
      可见张数照算（1 级 1 张 / 3 级 2 张）；多条同时成立取最大、夹在牌堆张数内；技能失效 ⇒
      不算公开。
    """
    from support import SeatSpec, build_state, deck_excluding
    from sgs.data import RuleConfig
    from sgs.state import SkillSuppression

    SHEJIAN = "hero.qunying_niheng.shejian"
    YINGSHI = "hero.feng_simayi.yingshi"
    pack = load_content_pack(deck_profile="standard_108")

    def keep_state(*, grants=(), turn_seat=0, phase=Phase.PLAY, deck=None, seats=2):
        state = build_state(
            pack=pack,
            seats=[SeatSpec() for _ in range(seats)],
            deck=deck_excluding(pack) if deck is None else tuple(deck),
            turn_seat=turn_seat,
            phase=phase,
            rule_config=RuleConfig(player_count=seats),
        )
        for seat, skill in grants:
            state.player(seat).granted_skills.append(skill)
        return state

    # 普通局面（无人知道牌堆顶）：0 —— 整副重采样，不许钉死下一张摸到的牌
    plain_state = keep_state()
    before = tuple(plain_state.deck)
    assert director_profile.continuation_keep_prefix(plain_state) == 0
    assert tuple(plain_state.deck) == before, "判据是纯读：不搬牌、不改输入"
    # 空牌堆：0
    assert director_profile.continuation_keep_prefix(keep_state(deck=())) == 0
    # 【舌剑】持有者自己的出牌阶段：牌堆顶公开 ⇒ 1；别的时机 / 失效 ⇒ 0
    assert director_profile.continuation_keep_prefix(keep_state(grants=((0, SHEJIAN),))) == 1
    assert director_profile.continuation_keep_prefix(
        keep_state(grants=((0, SHEJIAN),), turn_seat=1)
    ) == 0
    assert director_profile.continuation_keep_prefix(
        keep_state(grants=((0, SHEJIAN),), phase=Phase.DRAW)
    ) == 0
    suppressed = keep_state(grants=((0, SHEJIAN),))
    suppressed.player(0).suppressed_skills.append(SkillSuppression(skill_id="hero.fake.suppressor"))
    assert director_profile.continuation_keep_prefix(suppressed) == 0
    # 舌剑之【杀】正在结算（目标可用舌剑方式出闪）：即便不在持有人出牌阶段也算暴露
    resolving = keep_state(grants=((0, SHEJIAN),), turn_seat=1)
    resolving.player(0).shejian_slash_card = 7
    resolving.player(0).shejian_slash_targets = (1,)
    assert director_profile.continuation_keep_prefix(resolving) == 1
    # 询问自己带舌剑的预发动清单 / 就是舌剑那类问（只看询问，不看选了哪个动作）
    plain = keep_state()
    manifest_query = type("Q", (), {"preactivations": {SHEJIAN: ()}})()
    assert director_profile.continuation_keep_prefix(plain, manifest_query) == 1
    skill_query = type("Q", (), {"skill_id": SHEJIAN})()
    assert director_profile.continuation_keep_prefix(plain, skill_query) == 1
    # 【鹰视】的可见张数：1 级可见 1 张但**可用 0 张**（可见但未必可用也要保住）、3 级 2 张；
    # 与舌剑同时成立取最大；夹在牌堆张数以内
    from sgs.effects import deck_top_cards, deck_top_playable_cards

    level1 = keep_state(grants=((0, YINGSHI),))
    assert len(deck_top_cards(level1, 0)) == 1
    assert deck_top_playable_cards(level1, 0) == (), "1 级只可见、不可当手牌用"
    assert director_profile.continuation_keep_prefix(level1) == 1
    level3 = keep_state(grants=((0, YINGSHI),))
    level3.player(0).skill_levels[YINGSHI] = 3
    assert director_profile.continuation_keep_prefix(level3) == 2
    both = keep_state(grants=((0, YINGSHI), (1, SHEJIAN)), turn_seat=1)
    both.player(0).skill_levels[YINGSHI] = 3
    assert director_profile.continuation_keep_prefix(both) == 2
    short = keep_state(grants=((0, YINGSHI),), deck=deck_excluding(pack)[:1])
    short.player(0).skill_levels[YINGSHI] = 3
    assert director_profile.continuation_keep_prefix(short) == 1


def test_continuation_resample_keeps_the_requested_prefix_and_shuffles_the_rest() -> None:
    """``resample_deck(..., keep=k)``：保前 k 张、只洗后面；缺省 0 = 洗整副；非法 keep 拒收。

    - 缺省 ``keep=0`` 与**旧的全洗函数**产物逐张一致（金值按 2026-12-19 的
      ``CONTINUATION_DECK_STREAM`` 冻结）；跨 8 个固定 r 顶牌在变（普通局不钉死下一张摸牌）；
    - 只洗后缀、不增不减、不改输入；前缀覆盖整副 ⇒ 原样返回；``keep`` 非法 fail-closed。
    """
    deck = tuple(range(60))
    seed = continuation_seed(SEED, 28, 0)
    whole = director_profile.resample_deck(deck, seed)
    assert sorted(whole) == list(deck)
    assert director_profile.resample_deck(deck, seed, keep=0) == whole

    # 旧的全洗口径金值（`RESAMPLE` 的 keep=0 分支必须与它逐张一致；顶牌跨 r 会变）
    deck20 = tuple(range(20))
    expected_full = [13, 7, 11, 4, 10, 6, 14, 2, 3, 17, 9, 16, 8, 1, 12, 19, 15, 5, 0, 18]
    tops = []
    for r in range(8):
        full = director_profile.resample_deck(deck20, continuation_seed(SEED, 28, r))
        assert full == director_profile.resample_deck(
            deck20, continuation_seed(SEED, 28, r), keep=0
        )
        tops.append(full[0])
    full0 = director_profile.resample_deck(deck20, continuation_seed(SEED, 28, 0))
    assert list(full0) == expected_full
    assert tops == [13, 3, 18, 17, 4, 9, 13, 6], "同一 seed 下与旧全洗逐张一致，且顶牌随 r 变化"
    assert len(set(tops)) > 1

    source = list(range(60))
    kept = director_profile.resample_deck(source, seed, keep=2)
    assert source == list(range(60)), "不改输入"
    assert kept[:2] == deck[:2], "保住的牌堆顶必须原位不动"
    assert sorted(kept[2:]) == list(deck[2:]), "只洗后面的部分，不增不减"
    assert kept != whole, "保住前缀之后的洗法与洗整副不同"
    assert kept == director_profile.resample_deck(source, seed, keep=2)  # 确定性
    assert director_profile.resample_deck(deck, seed, keep=len(deck)) == deck, (
        "前缀覆盖整副 ⇒ 原样返回，不越界"
    )
    # 两次调用之间夹一次别的重采样，结果不互扰（没有共享的隐藏随机状态）
    assert director_profile.resample_deck(deck, seed, keep=2) == kept
    director_profile.resample_deck(tuple(range(30)), continuation_seed(SEED, 29, 0), keep=1)
    assert director_profile.resample_deck(deck, seed, keep=2) == kept
    with pytest.raises(AiEvalSpecError):
        director_profile.resample_deck(deck, seed, keep=-1)
    with pytest.raises(AiEvalSpecError):
        director_profile.resample_deck(deck, seed, keep=len(deck) + 1)
    with pytest.raises(AiEvalSpecError):
        director_profile.resample_deck(deck, seed, keep=True)


def test_continuation_keeps_the_deck_top_so_a_deck_top_manifest_accepts_the_injection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """报告 §3 点名分支（2026-12-19）：``3935325596100679116 / 1518 / 1``。

    【舌剑】的预发动代价池现算 ``state.deck[0]``。分叉的续播重采样把牌堆顶洗掉 ⇒ 引擎提交时
    按**新**牌堆顶重验（``validate_activation``）报「步骤 cost 的牌 101 不在可选范围内」。
    本测试固定：

    - 实动 ``ActivateSkill(picks=[101])`` 与 ``EndPhase`` 使用 ``r = 100…107``（重点查
      ``r = 104 / 106``——修复前实动在这两支报错）；16 支都合法、能打到终局；
    - **注入动作生效前**采集分叉牌堆：同一询问、同一 r、不同动作得到**同一副分叉牌堆**，
      ``keep = 1``（只在后缀上洗、牌堆顶原样）；同 (r, 动作) 复跑复现；
    - 无续播种子 ⇒ 不重采样，沿用原重放。
    """
    seed, seq, seat = 3935325596100679116, 1518, 1
    game = reference_game(seed)
    point = next(p for p in game.points if p.seq == seq)
    assert point.seat == seat and point.kind == "PLAY_PHASE"

    actual = ActivateSkill(
        answers_seq=seq,
        skill_id="hero.qunying_niheng.shejian",
        picks=(101,),
    )
    assert canonical_action(actual) == point.chosen_action
    end = EndPhase(answers_seq=seq)
    assert canonical_action(end) in point.candidates
    answers = {"actual": actual, "end": end}

    # `resample_deck` 就在注入动作返回之前调用：在包装里记录，即「注入生效前」的分叉牌堆
    real_resample = director_profile.resample_deck
    calls: list[tuple[tuple[int, ...], int, int, tuple[int, ...]]] = []

    def spy(deck, continuation_seed, *, keep=0):
        result = tuple(real_resample(deck, continuation_seed, keep=keep))
        calls.append((tuple(deck), int(continuation_seed), int(keep), result))
        return result

    monkeypatch.setattr(director_profile, "resample_deck", spy)

    decks: dict[tuple[int, str], tuple[int, ...]] = {}
    inputs: dict[tuple[int, str], tuple[int, ...]] = {}
    outcomes: dict[tuple[int, str], tuple[tuple[int, ...], str | None]] = {}
    for r in range(100, 108):
        for label, answer in answers.items():
            calls.clear()
            result = directed_game(
                seed,
                seq=seq,
                seat=seat,
                answer=answer,
                continuation_seed=continuation_seed(seed, seq, r),
            )
            assert result.finished and result.injected
            assert result.winners and result.side in ("ally", "enemy")
            assert len(calls) == 1, "注入那一答只重采样一次"
            source_deck, derived_seed, keep, deck = calls[0]
            assert derived_seed == continuation_seed(seed, seq, r)
            assert keep == 1, "舌剑公开顶牌：至少保住 1 张"
            assert deck[:keep] == source_deck[:keep], "保住的牌堆顶必须原样留在原位"
            assert sorted(deck[keep:]) == sorted(source_deck[keep:]), "只洗后缀，不增不减"
            inputs[r, label] = source_deck
            decks[r, label] = deck
            outcomes[r, label] = (result.winners, result.side)
    for r in range(100, 108):
        assert inputs[r, "actual"] == inputs[r, "end"], "分叉前的牌堆与动作无关"
        assert decks[r, "actual"] == decks[r, "end"], (
            f"同一询问、同一 r、不同动作必须得到同一副分叉牌堆（r={r}）"
        )
    # 复跑同一支：分叉牌堆与终局都复现
    calls.clear()
    again = directed_game(
        seed,
        seq=seq,
        seat=seat,
        answer=actual,
        continuation_seed=continuation_seed(seed, seq, 104),
    )
    assert calls and calls[-1][3] == decks[104, "actual"]
    assert (again.winners, again.side) == outcomes[104, "actual"]
    # 无续播种子 ⇒ 不重采样（沿用原重放；注入参照动作复现参照终局）
    calls.clear()
    replay = directed_game(seed, seq=seq, seat=seat, answer=actual)
    assert calls == [], "continuation_seed=None 时不许重采样"
    assert replay.winners == game.winners


def _drawn_after_injection(seed: int, seq: int, seat: int, answer: str, r: int) -> list[int]:
    """注入那一答之后**第一次**从牌堆摸进手牌的牌 id（读记录流；重铸 = 摸一张）。"""
    engine = directed_engine(
        seed, seq=seq, seat=seat, answer=answer, continuation_seed=continuation_seed(seed, seq, r)
    )
    records = engine.records
    start = next(
        index
        for index, record in enumerate(records)
        if getattr(record, "kind", None) == "action" and getattr(record, "answers_seq", None) == seq
    )
    for record in records[start + 1:]:
        if getattr(record, "delta_type", None) != "card_move":
            continue
        source = getattr(record, "from_zone", None)
        target = getattr(record, "to_zone", None)
        if source is not None and target is not None and source.zone == Zone.DECK and target.zone == Zone.HAND:
            return [int(card.card_id) for card in record.cards]
    raise AssertionError("注入之后没有摸牌（铁索连环重铸应当摸一张）")


def test_continuation_does_not_pin_the_deck_top_when_nobody_knows_it() -> None:
    """验收 P1 反例（2026-12-19 第二轮）：普通局面必须**整副**重采样。

    `seed 123456 / seq 21 / seat 0`：三名玩家都没有可见顶牌（场上没有舌剑、没有鹰视），
    注入 **铁索连环重铸**（候选 6）后重铸摸到的那张牌在 8 条续播里应当就是原来的重采样结果
    （[158, 157, 104, 36, 60, 66, 112, 30]）；旧「无条件保 1 张」版 8 条全都摸到 112。
    """
    seed, seq, seat = 123456, 21, 0
    point = next(p for p in reference_game(seed).points if p.seq == seq)
    assert point.seat == seat
    answer = point.candidates[6]
    assert '"kind":"Reforge"' in answer and "铁索连环" in answer
    drawn = [_drawn_after_injection(seed, seq, seat, answer, r)[0] for r in range(100, 108)]
    assert drawn == [158, 157, 104, 36, 60, 66, 112, 30], "普通局面要整副重采样（不是钉死 112）"
    assert len(set(drawn)) > 1


_GOLD_HEADER = {
    "t": "header",
    "schema": "sgs.qeval.gold.v1",
    "batch": "qeval-gold-1",
    "batch_deals": 25,
    "batch_sha256": "a" * 64,
    "seed_sha256": "b" * 64,
    "points": 3,
    "rollouts": 2,
    "partial": True,
    "players": 3,
    "mode": "pve",
    "profile": "doudizhu",
    "deck_profile": "standard_ex_160",
    "q_model": {"name": "q-eval-v1", "status": "draft"},
    "reference": {"commit": "abc"},
    "selection": {},
    "continuation": {},
}
"""合成样本 header（只给报告 / 样本往返测试用）。"""


def _gold_row(
    seed: int,
    seq: int,
    seat: int,
    *,
    role: str = "farmer",
    side: str = "ally",
    kind: str = "PLAY_PHASE",
    entries: list[tuple[float, list[int]]],
    reference_winners: list[int],
    reference_y: int,
) -> dict:
    """一条合成金标 point 行：``entries = [(q, [y, ...]), ...]``。"""
    candidates = []
    for index, (q, labels) in enumerate(entries):
        branches = [
            {
                "r": r,
                "winners": [seat] if y else [(seat + 1) % 3],
                "win_side": side if y else ("enemy" if side == "ally" else "ally"),
                "y": y,
            }
            for r, y in enumerate(labels)
        ]
        candidates.append(
            {"i": index, "chosen": index == 0, "q": q, "branches": branches}
        )
    return {
        "t": "point",
        "seed": seed,
        "seq": seq,
        "seat": seat,
        "kind": kind,
        "role": role,
        "side": side,
        "candidates": candidates,
        "reference": {"winners": reference_winners, "y": reference_y},
    }


def test_gold_report_metrics_are_the_plain_q_vs_rollout_arithmetic() -> None:
    """读数：top-1 / 候选对方向 / MAE / 差 —— 手算例子逐项对上。"""
    row = _gold_row(
        1,
        10,
        0,
        entries=[(0.8, [1, 1]), (0.2, [0, 0])],
        reference_winners=[0, 2],
        reference_y=1,
    )
    report = build_report(_GOLD_HEADER, [row])
    assert report["schema"] == "sgs.qeval.gold.report.v1"
    assert report["counts"] == {"points": 1, "candidates": 2, "branches": 4, "errors": 0}
    point = report["points"][0]
    assert point["q_top"] == [0] and point["rollout_top"] == [0]
    assert point["top1_agree"] is True
    assert point["pairs"] == {"concordant": 1, "discordant": 0, "tied": 0}
    assert point["mae"] == pytest.approx(0.2)
    assert point["gap_q"] == pytest.approx(0.6)
    assert point["gap_rollout"] == pytest.approx(1.0)
    assert point["gap_diff"] == pytest.approx(0.4)
    assert report["agreement"]["points_with_choice"] == 1
    assert report["agreement"]["top1"] == {"agree": 1, "total": 1, "rate": 1.0}
    assert report["agreement"]["top1_distinct"] == {"agree": 1, "total": 1, "rate": 1.0}
    assert report["agreement"]["pairwise"]["rate"] == 1.0
    assert report["agreement"]["mae"]["mean"] == pytest.approx(0.2)
    assert report["errors"] == 0

    # 单候选点（强制应答）：算 MAE / 校准，不进 top-1 / 候选对
    single = _gold_row(
        2,
        20,
        1,
        role="landlord",
        side="enemy",
        kind="RESPOND",
        entries=[(0.6, [0, 0])],
        reference_winners=[0, 2],
        reference_y=0,
    )
    report = build_report(_GOLD_HEADER, [row, single])
    assert report["agreement"]["points"] == 2
    assert report["agreement"]["points_with_choice"] == 1
    assert report["agreement"]["top1"]["total"] == 1
    assert report["agreement"]["mae"]["count"] == 3
    assert report["agreement"]["mae"]["mean"] == pytest.approx((0.2 + 0.2 + 0.6) / 3)
    assert report["by_role"]["farmer"]["points"] == 1
    assert report["by_role"]["landlord"]["points"] == 1

    # 分歧 / 并列：Q 的最高与 rollout 的最高不一致
    discordant_row = _gold_row(
        3,
        30,
        2,
        entries=[(0.9, [0, 0]), (0.5, [0, 0]), (0.1, [0, 1])],
        reference_winners=[0, 2],
        reference_y=1,
    )
    report = build_report(_GOLD_HEADER, [discordant_row])
    point = report["points"][0]
    assert point["q_top"] == [0] and point["rollout_top"] == [2]
    assert point["top1_agree"] is False
    assert point["pairs"] == {"concordant": 0, "discordant": 2, "tied": 1}
    assert report["agreement"]["top1"] == {"agree": 0, "total": 1, "rate": 0.0}
    assert report["agreement"]["top1_distinct"] == {"agree": 0, "total": 1, "rate": 0.0}
    assert report["agreement"]["pairwise"]["rate"] == 0.0

    # rollout 全并列（所有候选胜率一样）的点：top-1 一致按定义成立，但不进「分得开」那一列
    flat = _gold_row(
        4,
        40,
        0,
        entries=[(0.7, [1, 1]), (0.3, [1, 1])],
        reference_winners=[0, 2],
        reference_y=1,
    )
    report = build_report(_GOLD_HEADER, [flat])
    point = report["points"][0]
    assert point["top1_agree"] is True and point["gap_rollout"] == 0.0
    assert report["agreement"]["top1"] == {"agree": 1, "total": 1, "rate": 1.0}
    assert report["agreement"]["top1_distinct"] == {"agree": 0, "total": 0, "rate": None}
    assert report["agreement"]["pairwise"] == {
        "concordant": 0,
        "discordant": 0,
        "tied": 1,
        "rate": None,
    }


def test_gold_report_fails_closed_on_bad_labels_and_counts_branch_errors() -> None:
    """标签两处（winners / 侧）不自洽 ⇒ 拒绝；分支 error 计数、该点不进一致性读数。"""
    row = _gold_row(
        1,
        10,
        0,
        entries=[(0.8, [1, 1]), (0.2, [0, 0])],
        reference_winners=[0, 2],
        reference_y=1,
    )
    bad_y = json.loads(json.dumps(row))
    bad_y["candidates"][0]["branches"][0]["y"] = 0
    with pytest.raises(AiEvalSpecError):
        build_report(_GOLD_HEADER, [bad_y])
    bad_side = json.loads(json.dumps(row))
    bad_side["candidates"][0]["branches"][0]["win_side"] = "enemy"
    with pytest.raises(AiEvalSpecError):
        build_report(_GOLD_HEADER, [bad_side])

    with_error = json.loads(json.dumps(row))
    with_error["candidates"][1]["branches"][0] = {"r": 0, "error": "boom"}
    report = build_report(_GOLD_HEADER, [with_error])
    assert report["errors"] == 1
    assert report["counts"] == {"points": 1, "candidates": 2, "branches": 4, "errors": 1}
    candidate = report["points"][0]["candidates"][1]
    assert (candidate["wins"], candidate["rollouts"], candidate["errors"]) == (0, 1, 1), (
        "分支 error 不静默当输：分母只数跑成的分支，失败单列"
    )
    assert report["points"][0]["mae"] == pytest.approx(0.2)

    all_broken = json.loads(json.dumps(row))
    for branch in all_broken["candidates"][1]["branches"]:
        branch.clear()
        branch.update({"r": 0, "error": "boom"})
    report = build_report(_GOLD_HEADER, [all_broken])
    assert report["errors"] == 2
    point = report["points"][0]
    assert point["mae"] is None and point["top1_agree"] is None
    assert report["agreement"]["top1"]["total"] == 0
    assert report["agreement"]["mae"]["count"] == 0


def test_gold_samples_roundtrip_and_rebuild_the_report_from_the_file(tmp_path: Path) -> None:
    """样本文件往返：header / point / end；end 点数不符即 fail-closed；``--from`` 只重算报告。"""
    row = _gold_row(
        1,
        10,
        0,
        entries=[(0.8, [1, 1]), (0.2, [0, 0])],
        reference_winners=[0, 2],
        reference_y=1,
    )
    path = tmp_path / "gold.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for payload in (_GOLD_HEADER, row, {"t": "end", "points": 1, "branches": 4, "errors": 0}):
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    header, rows = load_gold(path)
    assert header["schema"] == "sgs.qeval.gold.v1"
    assert rows == [row]
    report_path = tmp_path / "report.json"
    summary_path = tmp_path / "summary.md"
    report = run_qgold(
        source=path, report=report_path, summary=summary_path
    )
    assert report["cost"] is None, "从样本重建的报告没有当次成本记录"
    assert json.loads(report_path.read_text(encoding="utf-8"))["agreement"] == report["agreement"]
    text = summary_path.read_text(encoding="utf-8")
    assert "金标 rollout 读数" in text and "top-1 一致" in text

    truncated = tmp_path / "truncated.jsonl.gz"
    with gzip.open(truncated, "wt", encoding="utf-8") as handle:
        for payload in (_GOLD_HEADER, {"t": "end", "points": 2, "branches": 4, "errors": 0}):
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    with pytest.raises(AiEvalSpecError):
        load_gold(truncated)
    wrong_schema = dict(_GOLD_HEADER, schema="sgs.qeval.gold.v0")
    broken = tmp_path / "broken.jsonl.gz"
    with gzip.open(broken, "wt", encoding="utf-8") as handle:
        for payload in (wrong_schema, row, {"t": "end", "points": 1, "branches": 4, "errors": 0}):
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    with pytest.raises(AiEvalSpecError):
        load_gold(broken)


# ---------------------------------------------------------------------------
# ⑥ 票 06：sealed 考卷 + 双读数 + 胜率护栏
# ---------------------------------------------------------------------------


def _passing_quality() -> dict[str, object]:
    """三件质量读数的合成通过样例（只测阈值判定；真实读数来自 runs/）。"""

    def slice_row() -> dict[str, float]:
        return {
            "log_loss": 0.50,
            "base_log_loss": 0.69,
            "brier": 0.16,
            "base_brier": 0.25,
            "ece": 0.04,
        }

    return {
        "calibration": {
            "slices": {name: slice_row() for name in ("overall", "landlord", "farmer")}
        },
        "gold": {
            "partial": False,
            "counts": {"errors": 0},
            "agreement": {
                "pairwise": {"rate": 0.61},
                "mae": {"mean": 0.24},
                "top1_distinct": {"rate": 0.39},
            },
            "calibration": {"log_loss": 0.61, "constant_log_loss": 0.68},
        },
        "canary": {
            "partial": False,
            "errors": 0,
            "readings": {
                metric: {
                    "overall": {"mean_diff": 0.04, "ci95": [0.03, 0.05]},
                    "landlord": {"mean_diff": 0.03},
                    "farmer": {"mean_diff": 0.04},
                }
                for metric in ("heuristic_vs_random", "heuristic_vs_decline")
            },
        },
    }


def _deal_row(
    seed: int,
    *,
    candidate_stats: dict[str, dict[str, float]],
    baseline_stats: dict[str, dict[str, float]],
    candidate_valid: bool = True,
    baseline_valid: bool = True,
) -> dict[str, object]:
    return {
        "t": "deal",
        "seed": seed,
        "landlord": 0,
        "sides": ["enemy", "ally", "ally"],
        "winners": [0],
        "points": 4,
        "points_by_role": {"landlord": 2, "farmer": 2},
        "role_stats": {"HEAD": candidate_stats, "ai-v14": baseline_stats},
        "valid": {"HEAD": candidate_valid, "ai-v14": baseline_valid},
        "errors": {"HEAD": 0, "ai-v14": 0},
        "off_sheet": {"HEAD": 0, "ai-v14": 0},
        "ref_agree": {"HEAD": 4, "ai-v14": 3},
        "exam_digest": f"{seed:064x}",
    }


def _stats(
    *, landlord_n: int, landlord_selected: float, landlord_regret: float,
    farmer_n: int, farmer_selected: float, farmer_regret: float,
) -> dict[str, dict[str, float]]:
    return {
        "landlord": {"n": landlord_n, "selected": landlord_selected, "regret": landlord_regret},
        "farmer": {"n": farmer_n, "selected": farmer_selected, "regret": farmer_regret},
    }


def test_the_reference_game_observer_sees_every_point_without_changing_the_game() -> None:
    """考卷旁路只读：observer 看见全部决定点，参照局的点 / 终局一字不变。"""
    seen: list[tuple[int, int, str, str]] = []
    plain = reference_game(SEED)
    observed = reference_game(
        SEED,
        observer=lambda query, action, point: seen.append(
            (point.seq, point.seat, point.kind, point.chosen_action)
        ),
    )
    assert plain.points == observed.points
    assert plain.winners == observed.winners
    assert plain.landlord_seat == observed.landlord_seat
    assert seen == [
        (point.seq, point.seat, point.kind, point.chosen_action) for point in plain.points
    ]


def test_the_reference_game_state_observer_gets_the_branch_point_state() -> None:
    """`state_observer` 多给一份**分叉点**的引擎 state；同样只读、不改参照局（ai-v18-pilot2 票 02）。"""
    seen: list[tuple[int, int, str, int]] = []
    states: list[int] = []

    plain = reference_game(SEED)
    observed = reference_game(
        SEED,
        state_observer=lambda query, action, point, state: (
            seen.append((point.seq, point.seat, point.kind, int(query.seq))),
            states.append(id(state)),
        ),
    )
    assert plain.points == observed.points
    assert plain.winners == observed.winners
    assert plain.landlord_seat == observed.landlord_seat
    assert seen == [
        (point.seq, point.seat, point.kind, point.seq) for point in plain.points
    ]
    # 每次交出去的都是同一份活 state（不是快照 / 副本）。
    assert len(states) == len(plain.points) and len(set(states)) == 1
    captured: list[object] = []
    reference_game(
        SEED,
        state_observer=lambda query, action, point, state: captured.append(state),
    )
    state = captured[0]
    assert len(state.deck) > 0
    assert len(state.players) == 3
    # observer 与 state_observer 可同时给（同一串点、同一份应答）。
    both: list[int] = []
    reference_game(
        SEED,
        observer=lambda query, action, point: both.append(point.seq),
        state_observer=lambda query, action, point, state: both.append(-point.seq),
    )
    assert len(both) == 2 * len(plain.points)


def test_top_dependency_declarations_catalog_deck_arrange_and_rejudge_deck_top() -> None:
    """`top_dependency_declarations(state)`：三类未覆盖声明；【鹰视】/【舌剑】不在其中。"""
    from support import SeatSpec, build_state, deck_excluding
    from sgs.data import RuleConfig
    from sgs.state import Phase
    from sgs_train import ddz_fit

    pack = load_content_pack(deck_profile="standard_108")

    def state_with(*grants):
        state = build_state(
            pack=pack,
            seats=[SeatSpec() for _ in range(2)],
            deck=deck_excluding(pack),
            turn_seat=0,
            phase=Phase.PLAY,
            rule_config=RuleConfig(player_count=2),
        )
        for seat, skill in grants:
            state.player(seat).granted_skills.append(skill)
        return state

    empty = {"deck_arrange": (), "rejudge_deck_top": (), "rejudge_original_deck_top": ()}
    assert director_profile.top_dependency_declarations(state_with()) == empty
    assert director_profile.top_dependency_declarations(
        state_with((0, "hero.zhugeliang.guanxing"))
    ) == {**empty, "deck_arrange": ("hero.zhugeliang.guanxing",)}
    huanshi = director_profile.top_dependency_declarations(
        state_with((0, "hero.mou_zhugejin.huanshi"))
    )
    assert huanshi == {
        "deck_arrange": (),
        "rejudge_deck_top": ("hero.mou_zhugejin.huanshi",),
        "rejudge_original_deck_top": ("hero.mou_zhugejin.huanshi",),
    }
    # 【鹰视】的 SkillDef.deck_top 与【舌剑】公开顶牌由 continuation_keep_prefix 覆盖 ⇒ 不在三类里。
    assert (
        director_profile.top_dependency_declarations(
            state_with((0, "hero.feng_simayi.yingshi"))
        )
        == empty
    )
    assert (
        director_profile.top_dependency_declarations(
            state_with((0, "hero.qunying_niheng.shejian"))
        )
        == empty
    )
    # 已登记声明不排除；新未登记声明 ⇒ unclassified_top_dependency（整询问排除）。
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="PLAY_PHASE", declarations=huanshi)
        is None
    )
    assert (
        ddz_fit.pilot2_top_dependency_reason(
            kind="PLAY_PHASE",
            declarations={"rejudge_deck_top": ("hero.new.huanshi",)},
        )
        == "unclassified_top_dependency"
    )


def test_pilot2_known_top_declarations_mirror_the_engine_catalog() -> None:
    """选点器冻结的已登记声明 = 引擎目录里今天的三类声明（多一条 ⇒ 先登记 / 审计）。"""
    from sgs.skills.catalog import CATALOG, RejudgeOriginal
    from sgs.state.protocol import RejudgeSource
    from sgs_train import ddz_fit

    expected = {
        "deck_arrange": {
            skill_id
            for skill_id, definition in CATALOG.items()
            if getattr(definition, "deck_arrange", None) is not None
        },
        "rejudge_deck_top": {
            skill_id
            for skill_id, definition in CATALOG.items()
            if RejudgeSource.DECK_TOP
            in tuple(getattr(definition, "rejudge_sources", ()) or ())
        },
        "rejudge_original_deck_top": {
            skill_id
            for skill_id, definition in CATALOG.items()
            if RejudgeSource.DECK_TOP
            in tuple(getattr(definition, "rejudge_sources", ()) or ())
            or getattr(definition, "rejudge_original_to_deck_top", RejudgeOriginal.DISCARD)
            is not RejudgeOriginal.DISCARD
        },
    }
    assert set(ddz_fit.PILOT2_KNOWN_TOP_DECLARATIONS) == set(expected)
    for key, skill_ids in expected.items():
        assert set(ddz_fit.PILOT2_KNOWN_TOP_DECLARATIONS[key]) == skill_ids
    assert (
        "hero.feng_simayi.yingshi"
        not in ddz_fit.PILOT2_KNOWN_TOP_DECLARATIONS["deck_arrange"]
    )


def test_qsealed_q_readouts_are_paired_by_deal_and_role_with_bootstrap() -> None:
    """每副取均值、再对副做配对 bootstrap；按角色分报；坏的一副整副退出分母。"""
    deal_one = _deal_row(
        1,
        candidate_stats=_stats(
            landlord_n=2, landlord_selected=1.0, landlord_regret=0.2,
            farmer_n=2, farmer_selected=0.5, farmer_regret=0.2,
        ),
        baseline_stats=_stats(
            landlord_n=2, landlord_selected=0.8, landlord_regret=0.4,
            farmer_n=2, farmer_selected=0.4, farmer_regret=0.2,
        ),
    )
    deal_two = _deal_row(
        2,
        candidate_stats=_stats(
            landlord_n=1, landlord_selected=0.6, landlord_regret=0.0,
            farmer_n=3, farmer_selected=0.9, farmer_regret=0.3,
        ),
        baseline_stats=_stats(
            landlord_n=1, landlord_selected=0.4, landlord_regret=0.1,
            farmer_n=3, farmer_selected=0.6, farmer_regret=0.5,
        ),
    )
    broken = _deal_row(
        3,
        candidate_stats=_stats(
            landlord_n=1, landlord_selected=0.9, landlord_regret=0.0,
            farmer_n=1, farmer_selected=0.9, farmer_regret=0.0,
        ),
        baseline_stats=_stats(
            landlord_n=1, landlord_selected=0.1, landlord_regret=0.0,
            farmer_n=1, farmer_selected=0.1, farmer_regret=0.0,
        ),
        baseline_valid=False,
    )
    report = qsealed._q_report([deal_one, deal_two, broken], candidate="HEAD", baseline="ai-v14")
    overall = report["comparison"]["overall"]
    from ai_eval.stats import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, bootstrap_mean_ci

    selected_diffs = [0.375 - 0.3, 0.375 - 0.25]
    expected_low, expected_high = bootstrap_mean_ci(
        selected_diffs, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED
    )
    assert overall["selected_q"]["deals"] == 2
    assert overall["selected_q"]["diff"] == pytest.approx(0.1)
    assert overall["selected_q"]["ci95"] == [
        round(expected_low, 6),
        round(expected_high, 6),
    ]
    assert overall["regret"]["diff"] == pytest.approx(-0.0625)
    assert report["comparison"]["landlord"]["selected_q"]["diff"] == pytest.approx(0.15)
    assert report["comparison"]["landlord"]["selected_q"]["deals"] == 2
    assert report["by_version"]["HEAD"]["overall"]["selected_q_mean"] == pytest.approx(0.375)
    assert report["by_version"]["ai-v14"]["overall"]["deals"] == 2


def test_qsealed_winrate_guardrail_is_paired_by_deal_with_delta() -> None:
    """胜率护栏：抽签席 0 的赢指示逐副配对；CI 下界 ≥ −δ；按角色分报。"""
    rows = [
        {
            "t": "win",
            "seed": 1,
            "role": "landlord",
            "candidate_won": True,
            "baseline_won": False,
            "candidate_error": None,
            "baseline_error": None,
        },
        {
            "t": "win",
            "seed": 2,
            "role": "farmer",
            "candidate_won": False,
            "baseline_won": False,
            "candidate_error": None,
            "baseline_error": None,
        },
        {
            "t": "win",
            "seed": 3,
            "role": "farmer",
            "candidate_won": True,
            "baseline_won": True,
            "candidate_error": None,
            "baseline_error": None,
        },
        {
            "t": "win",
            "seed": 4,
            "role": "farmer",
            "candidate_won": None,
            "baseline_won": True,
            "candidate_error": "boom",
            "baseline_error": None,
        },
    ]
    report = qsealed._win_report(
        rows, candidate="HEAD", baseline="ai-v14", delta=qthresholds.WINRATE_DELTA
    )
    overall = report["overall"]
    assert overall["deals"] == 3
    assert (overall["candidate_wins"], overall["baseline_wins"]) == (2, 1)
    assert overall["diff"] == pytest.approx(1 / 3, abs=1e-4)
    assert report["by_role"]["landlord"]["diff"] == pytest.approx(1.0)
    assert report["by_role"]["farmer"]["diff"] == pytest.approx(0.0)
    assert report["error_count"] == 1
    assert report["errors"][0]["seed"] == 4
    assert overall["non_inferior"] is True  # [0, 1] 的下界 0 ≥ −0.0251


def test_qsealed_reaction_points_are_top_n_deterministic_and_carry_both_actions() -> None:
    """top-N 反应点：排序确定、截 20 条；每条带候选 / 基线动作、Q、悔值、是否不同。"""
    records = []
    for index in range(25):
        action_head = json.dumps({"kind": "Pass", "index": index})
        action_base = json.dumps({"kind": "Pass", "index": 1000 - index})
        records.append(
            {
                "seed": 7,
                "seq": index,
                "seat": 0,
                "role": "landlord",
                "side": "enemy",
                "kind": "PLAY_PHASE",
                "n_candidates": 2,
                "best_q": 0.5 if index == 3 else 0.8,
                "ref_q": 0.77,
                "versions": {
                    "HEAD": {
                        "action": action_head,
                        "index": 0,
                        "q": 0.1 + index / 100,
                        "regret": index / 100,
                        "changed": True,
                    },
                    "ai-v14": {
                        "action": action_base,
                        "index": 1,
                        "q": 0.9 - index / 100,
                        "regret": (25 - index) / 100,
                        "changed": True,
                    },
                },
            }
        )
    top = {
        "by_version": {
            "HEAD": {"regret": list(records), "low_confidence": list(records)},
            "ai-v14": {"regret": list(records), "low_confidence": list(records)},
        },
        "comparisons": {"q_diff": list(records), "differs": list(records)},
    }
    rows = qsealed._reaction_rows(top=top, candidate="HEAD", baseline="ai-v14")
    assert rows == qsealed._reaction_rows(top=top, candidate="HEAD", baseline="ai-v14")
    groups = {}
    for row in rows:
        groups.setdefault((row["category"], row["version"]), []).append(row)
    assert len(groups[("regret", "HEAD")]) == 20
    assert len(groups[("q_diff", "comparison")]) == 20
    regret = groups[("regret", "HEAD")]
    assert [row["rank"] for row in regret] == list(range(1, 21))
    assert regret[0]["candidate"]["regret"] >= regret[1]["candidate"]["regret"]
    assert regret[0]["candidate"]["action"] == {"kind": "Pass", "index": 24}
    assert regret[0]["baseline"]["action"] == {"kind": "Pass", "index": 976}
    low = groups[("low_confidence", "HEAD")]
    assert low[0]["candidate"]["action"] == {"kind": "Pass", "index": 3}
    assert "q_diff" in regret[0] and isinstance(regret[0]["differs"], bool)


def test_qsealed_thresholds_are_frozen_and_fail_closed_on_missing_or_failing_readings() -> None:
    """阈值冻结：缺读 / 坏读数一律 False；δ 用斗地主实测因子（不是身份局 0.408）。"""
    assert qthresholds.WINRATE_DELTA == pytest.approx(0.0251)
    assert qthresholds.THRESHOLDS["winrate"]["paired_variance_factor"] != 0.408
    assert qthresholds.thresholds_digest() == qthresholds.thresholds_digest()

    quality = _passing_quality()
    q_readout = {
        "comparison": {
            "overall": {
                "selected_q": {"ci_lower": 0.001, "deals": 768},
                "regret": {"ci_upper": -0.001, "deals": 768},
            }
        }
    }
    winrate = {"overall": {"ci95": [-0.01, 0.05], "deals": 768}}
    kwargs = {
        "quality": quality,
        "q_readout": q_readout,
        "winrate": winrate,
        "exam_errors": 0,
        "winrate_errors": 0,
        "total_deals": 768,
        "scored_deals": 768,
    }
    verdict = qthresholds.evaluate(**kwargs)
    assert verdict["all_passed"] is True
    assert all(
        verdict[key]
        for key in (
            "calibration",
            "gold",
            "canary",
            "q_selected",
            "q_regret",
            "winrate_guardrail",
            "errors_zero",
        )
    )

    missing = copy.deepcopy(quality)
    missing.pop("canary")
    assert qthresholds.evaluate(**{**kwargs, "quality": missing})["canary"] is False
    no_selected = copy.deepcopy(q_readout)
    no_selected["comparison"]["overall"]["selected_q"]["ci_lower"] = 0.0
    verdict = qthresholds.evaluate(**{**kwargs, "q_readout": no_selected})
    assert verdict["q_selected"] is False and verdict["all_passed"] is False
    bad_win = {"overall": {"ci95": [-0.031, 0.05], "deals": 768}}
    verdict = qthresholds.evaluate(**{**kwargs, "winrate": bad_win})
    assert verdict["winrate_guardrail"] is False and verdict["all_passed"] is False
    verdict = qthresholds.evaluate(**{**kwargs, "exam_errors": 1})
    assert verdict["errors_zero"] is False and verdict["all_passed"] is False
    verdict = qthresholds.evaluate(**{**kwargs, "scored_deals": 767})
    assert verdict["all_scored"] is False and verdict["all_passed"] is False


def test_qsealed_entry_is_sealed_only_and_one_use(tmp_path: Path) -> None:
    """只开 qeval-sealed-1；已用标记存在即退役；canary / δ pilot 不碰 sealed。"""
    with pytest.raises(AiEvalSpecError):
        qsealed.run_qsealed(batch="qeval-dev-1")
    with pytest.raises(AiEvalSpecError):
        qcanary.run_qcanary(batch="qeval-sealed-1")
    with pytest.raises(AiEvalSpecError):
        qsealed.run_qguardrail_pilot(batch="qeval-sealed-1")
    marker = tmp_path / "used.json"
    marker.write_text("{}", encoding="utf-8")
    with pytest.raises(AiEvalSpecError, match="退役"):
        qsealed._assert_batch_unused(marker)
    qsealed._assert_batch_unused(tmp_path / "none.json")


def test_qcanary_slice_summary_is_deal_weighted_with_bootstrap() -> None:
    """canary 聚合：每副均值再平均；点均值单列；胜 / 平 / 负按点计数。"""
    deals = []
    for seed, first, second in ((1, 0.2, 0.1), (2, 0.4, 0.3)):
        deals.append(
            {
                "seed": seed,
                "stats": {
                    "heuristic_vs_random": {
                        "landlord": {"sum": first, "n": 2, "win": 2, "tie": 0, "loss": 0},
                        "farmer": {"sum": second, "n": 1, "win": 1, "tie": 0, "loss": 0},
                    },
                    "heuristic_vs_decline": {
                        "landlord": {"sum": 0.0, "n": 0, "win": 0, "tie": 0, "loss": 0},
                        "farmer": {"sum": 0.0, "n": 0, "win": 0, "tie": 0, "loss": 0},
                    },
                },
            }
        )
    overall = qcanary._slice_summary(deals, "heuristic_vs_random", None)
    assert overall["deals"] == 2
    assert overall["points"] == 6
    assert overall["mean_diff"] == pytest.approx((0.1 + 0.233333) / 2, abs=1e-4)
    assert overall["point_mean_diff"] == pytest.approx((0.3 + 0.7) / 6, abs=1e-4)
    assert (overall["win"], overall["tie"], overall["loss"]) == (6, 0, 0)
    landlord = qcanary._slice_summary(deals, "heuristic_vs_random", "landlord")
    assert landlord["mean_diff"] == pytest.approx((0.2 / 2 + 0.4 / 2) / 2, abs=1e-4)


def test_qsealed_one_deal_exam_report_and_sample_roundtrip(tmp_path: Path) -> None:
    """1 副留出种子的整条考卷链：考卷点 → 双版作答 → Q 读数 → 胜率 → 样本往返重建。"""
    named = derive_qeval_batch("qeval-dev-1")
    seed = named.seeds[0]
    quality = _passing_quality()
    thresholds = qsealed._thresholds_payload()
    bundle = qsealed.run_exam(
        [seed],
        candidate_ref="HEAD",
        baseline_ref="ai-v14",
        workers=1,
        quality=quality,
        thresholds=thresholds,
        batch_name=named.name,
        batch_deals=1,
        batch_sha256=named.sha256,
        partial=True,
    )
    report = bundle["report"]
    assert report["schema"] == qsealed.SEALED_REPORT_SCHEMA
    assert report["counts"]["deals"] == 1
    assert report["exam"]["points"] > 0
    deal = next(row for row in bundle["rows"] if row["t"] == "deal")
    assert deal["valid"] == {"HEAD": True, "ai-v14": True}
    assert deal["ref_agree"]["HEAD"] == deal["points"]
    comparison = report["q_readout"]["comparison"]["overall"]
    assert comparison["selected_q"]["deals"] == 1
    assert report["winrate"]["overall"]["deals"] == 1
    assert report["reactions"]["top_n"] == qsealed.SEALED_TOP_N
    assert report["reactions"]["groups"]
    assert all(
        len(entries) <= qsealed.SEALED_TOP_N
        for entries in report["reactions"]["groups"].values()
    )
    assert report["thresholds"]["sha256"] == qthresholds.thresholds_digest()

    sample = tmp_path / "sealed.jsonl.gz"
    qsealed._write_samples(sample, bundle["header"], bundle["rows"], counts=bundle["counts"])
    header, rows = qsealed.load_sealed(sample)
    rebuilt = qsealed.build_report(header, rows)
    assert rebuilt["q_readout"] == report["q_readout"]
    assert rebuilt["winrate"] == report["winrate"]
    assert rebuilt["verdict"] == report["verdict"]
    assert rebuilt["reactions"] == report["reactions"]


def test_qsealed_uses_transform_actions_when_legal_actions_is_empty() -> None:
    """票 12：强制转化窗口 `legal_actions` 为空时，考卷候选池回落 `transform_actions`。"""
    seed = 2117903263789196581
    root = repository_root()
    result = qsealed._deal(
        seed,
        refs=("HEAD", "ai-v14"),
        root=root,
        versions_dir=root / DEFAULT_VERSIONS_DIR,
    )
    assert result["error"] is None
    assert result["empty_legal_points"] >= 1, "该留出种子必须走到空 legal_actions 的窗口"
    assert result["valid"] == {"HEAD": True, "ai-v14": True}
    assert result["points"] > 0
    assert result["ref_agree"]["HEAD"] == result["points"], (
        "参照策略在这些窗口的复合应答也应能匹配（index 走展开后的候选池）"
    )


# ---------------------------------------------------------------------------
# ai-qeval 票 07：版本报告 HTML + JSON（spec §2.7）
# ---------------------------------------------------------------------------


def _qreport_inputs(
    tmp_path: Path,
    *,
    gate1_status: str = "pending",
    manifest: Path | None = None,
    calibration_sha_override: str | None = None,
) -> dict[str, Path]:
    """合成 qreport 的落盘读数（权重行用真的 q-eval-v1；coverage 只改样本数以测状态分类）。"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    weights_file = ROOT / "tools" / "ai_eval" / "qweights_data.py"
    manifest_file = manifest or (ROOT / "tools" / "ai_eval" / "qmanifest_v1.json")
    weights_sha = hashlib.sha256(weights_file.read_bytes()).hexdigest()
    rows = [
        [key, int(round(value * 1000))]
        for key, value in sorted(Q_EVAL_V1.weights.items())
    ]
    anchors = {key: q_anchor(key) for key in Q_EVAL_V1.weights}
    learned_key = "a|equip.axe|seam:SLASH_CANCELED|0|answer:SelectCards|known_enemy"
    assert Q_EVAL_V1.weights[learned_key] != anchors[learned_key]
    anchor_key = next(
        key for key, value in Q_EVAL_V1.weights.items() if value == anchors[key]
    )
    direction_key = "s|alive|self"
    assert Q_EVAL_V1.weights[direction_key] * anchors[direction_key] < 0
    low_key = next(
        key
        for key, value in Q_EVAL_V1.weights.items()
        if abs(value - anchors[key]) >= 1.0
        and key not in (learned_key, anchor_key, direction_key)
    )
    samples = {
        low_key: 2,
        "x|target|known_enemy|伤害点数": 1,
        "x|target|known_ally|伤害点数": 0,
        "x|target|known_enemy|拆掉对手若干张": 28,
        "x|target|known_ally|拆掉对手若干张": 7,
        "x|target|known_enemy|让两人决斗": 19,
        "x|target|known_ally|让两人决斗": 16,
        "x|target|known_ally|回复": 6,
        "x|target|known_enemy|回复": 12,
        "s|armor|known_ally": 108,
    }
    games = {
        "x|target|known_enemy|伤害点数": 1,
        "x|target|known_ally|伤害点数": 0,
        "x|target|known_enemy|拆掉对手若干张": 7,
        "x|target|known_ally|拆掉对手若干张": 5,
        "x|target|known_enemy|让两人决斗": 9,
        "x|target|known_ally|让两人决斗": 8,
        "x|target|known_ally|回复": 2,
        "x|target|known_enemy|回复": 4,
        "s|armor|known_ally": 5,
    }
    coverage_keys = []
    for key in sorted(Q_EVAL_V1.weights):
        anchor = anchors[key]
        fitted = Q_EVAL_V1.weights[key]
        coverage_keys.append(
            {
                "key": key,
                "samples": samples.get(key, 50),
                "games": games.get(key, 100),
                "anchor": anchor,
                "fitted": fitted,
                "delta": fitted - anchor,
                "status": "fitted",
            }
        )
    skill_id = "mode.doudizhu.feiyang"
    skill_keys = sorted(
        key for key in Q_EVAL_V1.weights if key.startswith(f"a|{skill_id}|")
    )
    assert skill_keys
    calibration = {
        "schema": "sgs.qeval.report.v1",
        "version": "q-eval-v1",
        "status": "draft",
        "complete": True,
        "formula": "Q(s,a) = sigmoid((b + sum_f w_f * f(s,a)) / T)",
        "generated_by": "tools/sgs_train/qeval.py",
        "reference": {"commit": "1" * 40},
        "data": {
            "train": {
                "batch": "qeval-train-1",
                "deals": 500,
                "games": 500,
                "samples": 89794,
                "seed_sha256": "a" * 64,
                "file_sha256": "b" * 64,
                "errors": [],
                "complete": True,
                "partial": False,
                "random_seat_count": 311,
                "random_seat_fraction": 0.207,
            },
            "dev": {
                "batch": "qeval-dev-1",
                "deals": 128,
                "games": 128,
                "samples": 23455,
                "seed_sha256": "c" * 64,
                "file_sha256": "d" * 64,
                "errors": [],
                "complete": True,
                "partial": False,
                "random_seat_count": 0,
                "random_seat_fraction": 0.0,
            },
        },
        "model": {
            "temperature": Q_EVAL_V1.temperature,
            "intercept": Q_EVAL_V1.intercept,
            "intercept_milli": -1362,
            "weight_scale": 1000,
            "lambda": 1.0,
            "lambda_grid": [0.1, 1.0, 10.0],
            "intercept_lambda": Q_EVAL_V1_META["intercept_lambda"],
            "keys_seen": len(rows),
            "keys_fitted": len(rows),
            "samples": 89794,
            "games": 500,
            "optimizer": {"backend": "test", "iterations": 1, "converged": True},
        },
        "selection": [],
        "calibration": {
            "dev": {
                name: {
                    "n": 100,
                    "base_rate": 0.5,
                    "log_loss": 0.50,
                    "brier": 0.16,
                    "ece": 0.04,
                    "base_log_loss": 0.69,
                    "base_brier": 0.25,
                    "delta_log_loss": 0.19,
                    "delta_brier": 0.09,
                    "reliability": [],
                }
                for name in ("overall", "landlord", "farmer")
            }
        },
        "coverage": {
            "keys": coverage_keys,
            "dev_only_keys": ["q|step|dev-only-step", "b|a<b & c"],
            "skills": [
                {
                    "skill": skill_id,
                    "samples": 50 * len(skill_keys),
                    "games": 1,
                    "keys": skill_keys,
                    "known": True,
                }
            ],
            "heroes": [],
            "summary": {
                "keys_seen": len(coverage_keys),
                "keys_with_fitted": len(coverage_keys),
                "heroes_seen": 181,
                "heroes_total": 181,
                "skills_seen": 1,
                "skills_total": 423,
            },
        },
        "leakage": {
            "ok": True,
            "train_sealed_overlap": 0,
            "train_gold_overlap": 0,
            "dev_sealed_overlap": 0,
            "dev_gold_overlap": 0,
            "train_dev_overlap": 0,
        },
        "weights": {"scale": 1000, "intercept_milli": -1362, "rows": rows},
        "weights_source_sha256": calibration_sha_override or weights_sha,
    }
    gold = {
        "schema": "sgs.qeval.gold.report.v1",
        "tier": "qgold",
        "errors": 0,
        "partial": False,
        "batch": {"name": "qeval-gold-1", "deals": 25, "sha256": "e" * 64},
        "q_model": {"name": "q-eval-v1", "status": "draft", "weights_sha256": weights_sha},
        "agreement": {
            "points": 50,
            "points_with_choice": 31,
            "top1": {"agree": 20, "total": 31, "rate": 20 / 31},
            "top1_distinct": {"agree": 7, "total": 18, "rate": 7 / 18},
            "pairwise": {"concordant": 70, "discordant": 45, "tied": 284, "rate": 70 / 115},
            "mae": {"count": 144, "mean": 0.245},
            "gap": {"points": 31, "mean_abs_diff": 0.166},
        },
        "calibration": {
            "branches": 2304,
            "log_loss": 0.613,
            "brier": 0.208,
            "constant_log_loss": 0.680,
            "constant_brier": 0.243,
            "base_rate": 0.582,
        },
        "counts": {"points": 50, "candidates": 144, "branches": 2304, "errors": 0},
    }
    canary = {
        "schema": "sgs.qeval.canary.v1",
        "tier": "qcanary",
        "partial": False,
        "errors": [],
        "batch": {"name": "qeval-dev-1", "deals": 128, "sha256": "f" * 64},
        "q_model": {"name": "q-eval-v1", "status": "draft"},
        "counts": {"deals": 128, "choice_points": 13217, "forced_points": 10238, "points": 23455},
        "readings": {
            metric: {
                "overall": {"mean_diff": 0.04, "ci95": [0.03, 0.05], "win": 10, "tie": 5, "loss": 1, "points": 100, "deals": 4},
                "landlord": {"mean_diff": 0.03, "ci95": [0.02, 0.04], "win": 10, "tie": 5, "loss": 1, "points": 50, "deals": 2},
                "farmer": {"mean_diff": 0.04, "ci95": [0.03, 0.05], "win": 10, "tie": 5, "loss": 1, "points": 50, "deals": 2},
            }
            for metric in ("heuristic_vs_random", "heuristic_vs_decline")
        },
    }
    sealed = {
        "schema": "sgs.qeval.sealed.report.v1",
        "tier": "qsealed",
        "q_model": {"name": "q-eval-v1", "status": "draft", "weights_sha256": weights_sha},
        "thresholds": {
            "sha256": qthresholds.thresholds_digest(),
            "source": "tools/ai_eval/qthresholds.py",
            "winrate": {"delta": qthresholds.WINRATE_DELTA},
            "values": qthresholds.THRESHOLDS,
        },
        "batch": {"name": "qeval-sealed-2", "deals": 1, "sha256": "9" * 64},
        "candidate": "HEAD",
        "baseline": "ai-v14",
        "reference": {"commit": "2" * 40},
        "exam": {"points": 2, "errors": 0, "deals": 1, "sha256": "8" * 64},
        "verdict": {
            "all_passed": True,
            "q_selected": True,
            "q_regret": True,
            "winrate_guardrail": True,
            "errors_zero": True,
        },
        "q_readout": {
            "bootstrap": {"note": "每副取均值再配对 bootstrap"},
            "comparison": {
                name: {
                    "selected_q": {
                        "mean_candidate": 0.55,
                        "mean_baseline": 0.54,
                        "diff": 0.01,
                        "ci95": [0.005, 0.02],
                        "deals": 1,
                    },
                    "regret": {"diff": -0.01, "ci95": [-0.02, -0.005]},
                }
                for name in ("overall", "landlord", "farmer")
            },
        },
        "winrate": {
            "design": "换座配对",
            "candidate": "HEAD",
            "baseline": "ai-v14",
            "overall": {
                "win_rate_candidate": 0.57,
                "win_rate_baseline": 0.54,
                "diff": 0.03,
                "ci95": [0.004, 0.057],
                "non_inferior": True,
                "deals": 1,
            },
            "by_role": {
                "landlord": {"non_inferior": False, "deals": 1},
                "farmer": {"non_inferior": True, "deals": 1},
            },
            "error_count": 0,
            "errors": [],
        },
        "reactions": {
            "top_n": 20,
            "groups": {
                "regret::HEAD": [
                    {
                        "rank": 1,
                        "seed": 7,
                        "seq": 3,
                        "seat": 1,
                        "role": "farmer",
                        "kind": "PLAY_PHASE",
                        "best_q": 0.5,
                        "q_diff": 0.1,
                        "differs": True,
                        "category": "regret",
                        "version": "HEAD",
                        "candidate": {"action": {"kind": "Pass"}, "q": 0.4, "regret": 0.1, "index": None},
                        "baseline": {"action": {"kind": "Pass"}, "q": 0.4, "regret": 0.1, "index": None},
                    }
                ]
            },
        },
    }
    review = {
        "schema": "sgs.qeval.review.v1",
        "version": "q-eval-v1",
        "note": "测试 review 字段",
        "anchor_overrides": {"s|hp|self": {"anchor": 2.0, "note": "测试改锚"}},
        "constraints": [
            {
                "id": "sign-check",
                "statement": "方向与锚同号",
                "kind": "sign",
                "keys": ["s|alive|self", "s|hp|self", "s|armor|known_ally"],
                "note": "n",
            },
            {
                "id": "pair-check",
                "statement": "打敌 ≥ 打友",
                "kind": "pair_order",
                "pairs": [
                    {"left": "x|target|known_enemy|期望伤害", "right": "x|target|known_ally|期望伤害"},
                    {"left": "x|target|known_enemy|伤害牌底价", "right": "x|target|known_ally|伤害牌底价"},
                    {"left": "x|target|known_enemy|斩杀", "right": "x|target|known_ally|斩杀"},
                    {"left": "x|target|known_enemy|伤害点数", "right": "x|target|known_ally|伤害点数"},
                    {"left": "x|target|known_enemy|拆掉对手若干张", "right": "x|target|known_ally|拆掉对手若干张"},
                    {"left": "x|target|known_enemy|让两人决斗", "right": "x|target|known_ally|让两人决斗"},
                ],
                "note": "n",
            },
            {
                "id": "help-check",
                "statement": "帮友 ≥ 帮敌",
                "kind": "pair_order",
                "pairs": [
                    {"left": "x|target|known_ally|救人", "right": "x|target|known_enemy|救人", "left_value": 6, "right_value": -6},
                    {"left": "x|target|known_ally|回复", "right": "x|target|known_enemy|回复"},
                    {"left": "x|target|known_ally|帮助座位", "right": "x|target|known_enemy|帮助座位", "left_value": 2, "right_value": -2},
                ],
                "note": "n",
            },
            {
                "id": "disabled-check",
                "statement": "停用",
                "kind": "sign",
                "keys": ["s|hp|known_enemy"],
                "enabled": False,
            },
        ],
        "gate1": {
            "status": gate1_status,
            "scope": "q-eval-v1 冻结前审报告",
            "approver": "",
            "date": "",
            "decision": "",
            "user_words": "",
            "note": "",
        },
        "gate2": {"status": "passed", "decision": "过", "user_words": "签,过，收", "date": "2026-12-17"},
    }
    samples_path = tmp_path / "train-samples.jsonl.gz"
    with gzip.open(samples_path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"t": "game", "seed": 1}, ensure_ascii=False) + "\n")
        for _ in range(2):
            handle.write(
                json.dumps(
                    {"t": "samp", "f": ["s|alive|self", 1.0]}, ensure_ascii=False
                )
                + "\n"
            )
    files = {
        "calibration": tmp_path / "calibration.report.json",
        "gold": tmp_path / "gold.report.json",
        "canary": tmp_path / "canary.report.json",
        "sealed": tmp_path / "sealed.report.json",
        "review": tmp_path / "review.json",
        "samples": samples_path,
        "manifest": manifest_file,
        "weights": weights_file,
    }
    files["calibration"].write_text(json.dumps(calibration, ensure_ascii=False), encoding="utf-8")
    files["gold"].write_text(json.dumps(gold, ensure_ascii=False), encoding="utf-8")
    files["canary"].write_text(json.dumps(canary, ensure_ascii=False), encoding="utf-8")
    files["sealed"].write_text(json.dumps(sealed, ensure_ascii=False), encoding="utf-8")
    files["review"].write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    return files


def _build_qreport(files: dict[str, Path], **kwargs) -> dict:
    return qreport.build_qreport(
        calibration_report=files["calibration"],
        gold_report=files["gold"],
        canary_report=files["canary"],
        sealed_report=files["sealed"],
        manifest_path=files["manifest"],
        review_path=files["review"],
        weights_module=files["weights"],
        train_samples=files["samples"],
        **kwargs,
    )


def test_qreport_factors_carry_anchor_fit_delta_coverage_and_status(tmp_path: Path) -> None:
    """每个出现的键都能在因素总表里找到：锚 / 拟合 / Δ / 覆盖 / 状态；分类按口径。"""
    files = _qreport_inputs(tmp_path)
    report = _build_qreport(files)
    assert report["schema"] == qreport.REPORT_SCHEMA
    assert report["version"] == "q-eval-v1"
    assert report["status"] == "draft"
    factors = report["factors"]
    by_key = {factor["key"]: factor for factor in factors}
    assert len(by_key) == len(factors)
    calibration = json.loads(files["calibration"].read_text(encoding="utf-8"))
    coverage_keys = {entry["key"] for entry in calibration["coverage"]["keys"]}
    assert coverage_keys <= set(by_key)
    # 静态清单里没出现的键也要在表里（不藏 0 样本键）
    assert "s|hp|self" in by_key and "o|option|guohuo_doubt" in by_key
    assert "q|step|dev-only-step" in by_key and "b|a<b & c" in by_key
    for factor in factors:
        for field in ("key", "group", "anchor", "fitted", "delta", "samples", "games", "status"):
            assert field in factor
        assert factor["anchor"] == pytest.approx(q_anchor(factor["key"]))
        assert factor["fitted_in_table"] is bool(factor["key"] in Q_EVAL_V1.weights)
        if not factor["fitted_in_table"]:
            assert factor["fitted"] == pytest.approx(factor["anchor"])
            assert factor["delta"] == 0.0
    learned = by_key["a|equip.axe|seam:SLASH_CANCELED|0|answer:SelectCards|known_enemy"]
    assert learned["status"] == "learned"
    assert learned["samples"] == 50
    assert learned["delta"] == pytest.approx(
        Q_EVAL_V1.weights[learned["key"]] - q_anchor(learned["key"])
    )
    anchor_key = next(
        key
        for key, value in Q_EVAL_V1.weights.items()
        if value == q_anchor(key) and key in by_key
    )
    assert by_key[anchor_key]["status"] == "anchor"
    direction = by_key["s|alive|self"]
    assert direction["constant"] is True
    assert direction["status"] == "learned"
    assert "direction_flip" not in direction["reasons"], "恒定 / 共线键不判方向"
    collinearity = report["collinearity"]
    assert collinearity["checked"] is True
    assert collinearity["total_samples"] == 2
    assert [entry["key"] for entry in collinearity["keys"]] == ["s|alive|self"]
    assert collinearity["keys"][0]["value"] == 1.0
    assert report["factor_summary"]["collinear"] == 1
    assert all(
        factor["key"] != "s|alive|self"
        for factor in report["suspicious"]["items"]["direction_flip"]
    )
    low = next(
        factor for factor in factors if factor["reasons"] == ["low_coverage"]
    )
    assert low["status"] == "suspicious" and low["samples"] == 2
    dev_only = by_key["q|step|dev-only-step"]
    assert dev_only["status"] == "anchor" and dev_only["samples"] == 0
    assert report["factor_summary"]["by_status"]["suspicious"] == sum(
        1 for factor in factors if factor["status"] == "suspicious"
    )
    assert report["suspicious"]["top_n"] == qreport.TOP_N
    assert report["suspicious"]["items"]["direction_flip"][0]["status"] == "suspicious"
    no_samples = _build_qreport({**files, "samples": tmp_path / "no-train-samples.gz"})
    assert no_samples["collinearity"]["checked"] is False
    assert no_samples["collinearity"]["keys"] == []
    assert all(factor["constant"] is False for factor in no_samples["factors"])
    # 技能表：A 拟合 = 该技能 A 键的样本加权均值；学不动的列仍在锚上
    skills = {entry["skill"]: entry for entry in report["skills"]}
    assert len(skills) == 423
    feiyang = skills["mode.doudizhu.feiyang"]
    assert feiyang["status"] in ("learned", "suspicious")
    assert feiyang["fitted"] is not None
    unseen = skills["equip.ancient_scimitar"]
    assert unseen["samples"] == 0 and unseen["status"] == "still_on_anchor"


def test_qreport_quality_and_review_constraints_are_reported_not_enforced(tmp_path: Path) -> None:
    """质量三件按冻结阈值判；约束违反项标红但不改拟合值；改锚不静默应用。"""
    files = _qreport_inputs(tmp_path)
    report = _build_qreport(files)
    assert report["quality"]["verdict"] == {
        "calibration": True,
        "gold": True,
        "canary": True,
        "all_passed": True,
    }
    assert report["quality"]["thresholds"]["sha256"] == qthresholds.thresholds_digest()
    constraints = {entry["id"]: entry for entry in report["review"]["constraints"]}
    sign_check = constraints["sign-check"]
    assert sign_check["status"] == "pass"
    assert sign_check["checked"] == 1
    assert sign_check["violations"] == []
    assert {entry["key"] for entry in sign_check["skipped"]} == {
        "s|alive|self",
        "s|armor|known_ally",
    }
    assert any("共线" in entry["reason"] for entry in sign_check["skipped"])
    assert any("覆盖太薄" in entry["reason"] for entry in sign_check["skipped"])
    pair_check = constraints["pair-check"]
    assert pair_check["status"] == "violated"
    assert pair_check["checked"] == 3
    assert [check["pair"][0] for check in pair_check["violations"]] == [
        "x|target|known_enemy|期望伤害",
        "x|target|known_enemy|伤害牌底价",
    ]
    first = pair_check["violations"][0]
    assert first["left_total"] == pytest.approx(
        Q_EVAL_V1.weights["b|期望伤害"]
        + Q_EVAL_V1.weights["x|target|known_enemy|期望伤害"]
    )
    assert first["right_total"] == pytest.approx(
        Q_EVAL_V1.weights["b|期望伤害"]
        + Q_EVAL_V1.weights["x|target|known_ally|期望伤害"]
    )
    assert first["diff"] < 0
    assert {check["pair"][0] for check in pair_check["skipped"]} == {
        "x|target|known_enemy|伤害点数",
        "x|target|known_enemy|拆掉对手若干张",
        "x|target|known_enemy|让两人决斗",
    }
    help_check = constraints["help-check"]
    assert help_check["status"] == "pass", "B 值带符号的项按总效应比，不再假阳性"
    assert help_check["checked"] == 2
    assert help_check["violations"] == []
    assert [check["pair"][0] for check in help_check["skipped"]] == [
        "x|target|known_ally|回复"
    ]
    save_check = next(
        check
        for check in help_check["checks"]
        if check["pair"][0] == "x|target|known_ally|救人"
    )
    assert save_check["left_value"] == 6 and save_check["right_value"] == -6
    assert save_check["left_total"] > save_check["right_total"]
    assert help_check["pairs"][0]["left_value"] == 6
    assert help_check["pairs"][0]["right_value"] == -6, "导出 review 时符号配置要原样保留"
    assert report["review"]["coverage_gate"]["min_games"] == qreport.THIN_COVERAGE_GAMES
    assert constraints["disabled-check"]["status"] == "disabled"
    assert report["review"]["anchor_overrides"]["s|hp|self"] == {
        "anchor": 2.0,
        "note": "测试改锚",
    }
    factor = {entry["key"]: entry for entry in report["factors"]}["s|hp|self"]
    assert factor["anchor"] == 1.0, "改锚不静默应用到当前版本（要新 q-eval 版本）"
    assert report["review"]["gate1"]["status"] == "pending"
    assert report["review"]["gate2"]["status"] == "passed"

    signed = _build_qreport(_qreport_inputs(tmp_path / "signed", gate1_status="passed"))
    assert signed["status"] == "signed"
    no_sealed = _build_qreport({**files, "sealed": tmp_path / "no-such-sealed.json"})
    assert no_sealed["reactions"]["available"] is False
    assert no_sealed["quality"]["verdict"]["all_passed"] is True


def test_qreport_html_is_single_file_readonly_and_escapes_keys(tmp_path: Path) -> None:
    """HTML 单文件、无外链、只读；键里的 < & 转义；重渲染逐字节一致；含 reaction / 入口键。"""
    files = _qreport_inputs(tmp_path / "ok")
    report = _build_qreport(files)
    page = qreport.render_qreport_html(report)
    assert page.startswith("<!DOCTYPE html>")
    for token in (
        "元数据",
        "怎么读分",
        "因素总表",
        "技能表",
        "质量读数",
        "要你判断的几条",
        "考试反应",
        "review",
        "恒定 / 共线键",
        "左总效",
        "低覆盖不判",
    ):
        assert token in page
    # 票 08：报告仍是单文件只读（无外链脚本 / 样式 / 图）；唯一允许的 http(s) 链接是本机
    # 牌桌只读观战入口（每行「看候选 / 看基线」；`--watch-base` 可换基址）。
    outside = page.replace("http://127.0.0.1:8100/", "")
    assert "http://" not in outside and "https://" not in outside
    assert "http://127.0.0.1:8100/?watch=7:3:1&amp;version=HEAD" in page
    assert "<script src" not in page and "<link" not in page
    assert "b|a&lt;b &amp; c" in page and "b|a<b & c" not in page
    assert "7:3:1" in page, "reaction 的 seed:seq:seat 入口键应可见"
    assert "Pass" in page
    assert page == qreport.render_qreport_html(report), "同输入重渲染必须逐字节相同"
    signed = _build_qreport(_qreport_inputs(tmp_path / "signed", gate1_status="passed"))
    assert "已签" in qreport.render_qreport_html(signed)


def test_qreport_cli_writes_json_and_html_and_json_flag_prints_the_same(
    tmp_path: Path,
) -> None:
    """CLI：写 JSON + HTML；--json 打印的全量与落盘 JSON 相同；重跑逐字节相同。"""
    files = _qreport_inputs(tmp_path)
    report_path = tmp_path / "out" / "q-eval-v1.report.json"
    html_path = tmp_path / "out" / "q-eval-v1.html"
    argv = [
        "-m",
        "ai_eval",
        "qreport",
        "--report",
        str(report_path),
        "--html",
        str(html_path),
        "--calibration-report",
        str(files["calibration"]),
        "--gold-report",
        str(files["gold"]),
        "--canary-report",
        str(files["canary"]),
        "--sealed-report",
        str(files["sealed"]),
        "--review",
        str(files["review"]),
        "--manifest",
        str(files["manifest"]),
        "--train-samples",
        str(files["samples"]),
    ]
    env = {**os.environ, "PYTHONPATH": str(ROOT / "tools")}
    first = subprocess.run(
        [sys.executable, *argv], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert first.returncode == 0, first.stderr
    assert report_path.exists() and html_path.exists()
    written = report_path.read_bytes()
    html_bytes = html_path.read_bytes()
    again = subprocess.run(
        [sys.executable, *argv, "--json"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert again.returncode == 0, again.stderr
    assert again.stdout.encode("utf-8") == written
    assert report_path.read_bytes() == written
    assert html_path.read_bytes() == html_bytes
    summary = again.stderr
    assert "qreport version=q-eval-v1" in summary and "all_passed=True" in summary
    payload = json.loads(written.decode("utf-8"))
    assert payload["schema"] == qreport.REPORT_SCHEMA


def test_qreport_fails_closed_on_mismatched_inputs(tmp_path: Path) -> None:
    """证据对不上就点名失败：权重 sha / manifest sha / 缺校准报告 / 坏 review 约束。"""
    files = _qreport_inputs(tmp_path / "bad-sha", calibration_sha_override="0" * 64)
    with pytest.raises(AiEvalSpecError, match="weights_source_sha256"):
        _build_qreport(files)

    broken = _qreport_inputs(tmp_path / "bad-manifest")
    manifest = json.loads(files["manifest"].read_text(encoding="utf-8"))
    manifest["note"] = "改过的清单"
    tampered = tmp_path / "tampered-manifest.json"
    tampered.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(AiEvalSpecError, match="manifest"):
        _build_qreport({**broken, "manifest": tampered})

    missing = _qreport_inputs(tmp_path / "missing")
    missing["calibration"] = tmp_path / "nope.json"
    with pytest.raises(AiEvalSpecError, match="不存在"):
        _build_qreport(missing)

    extra = _qreport_inputs(tmp_path / "bad-gold-sha")
    gold = json.loads(extra["gold"].read_text(encoding="utf-8"))
    gold["q_model"]["weights_sha256"] = "f" * 64
    extra["gold"].write_text(json.dumps(gold, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(AiEvalSpecError, match="金标报告"):
        _build_qreport(extra)


def test_qreport_manifest_and_review_are_in_git_and_pinned() -> None:
    """feature manifest 进 git 且字节对得上 q-eval-v1 自证；review 字段合法。"""
    manifest = ROOT / "tools" / "ai_eval" / "qmanifest_v1.json"
    assert manifest.exists()
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == Q_EVAL_V1_META["manifest_v1_sha256"]
    review = json.loads((ROOT / "tools" / "ai_eval" / "qreview.json").read_text(encoding="utf-8"))
    assert review["schema"] == qreport.REVIEW_SCHEMA
    assert review["version"] == "q-eval-v1"
    assert review["gate1"]["status"] in ("pending", "passed", "rejected")
    for constraint in review["constraints"]:
        assert constraint["kind"] in ("sign", "pair_order")
        if constraint["kind"] == "sign":
            for key in constraint["keys"]:
                q_anchor(key)
        else:
            for pair in constraint["pairs"]:
                if isinstance(pair, dict):
                    left, right = pair["left"], pair["right"]
                    for field in ("left_value", "right_value", "left_sign", "right_sign"):
                        if field in pair:
                            assert isinstance(pair[field], (int, float))
                else:
                    left, right = pair
                q_anchor(left)
                q_anchor(right)
    assert qreport.REVIEW_PATH == Path("tools/ai_eval/qreview.json")
    assert qreport.MANIFEST_PATH == Path("tools/ai_eval/qmanifest_v1.json")


# ---------------------------------------------------------------------------
# ai-qeval 票 08：牌桌只读观战 —— 导演（版本答案 → 普通 run）
# ---------------------------------------------------------------------------

_WATCH_POINT: Point | None = None


def _watch_probe_point() -> Point:
    """有得选（≥2 候选）的一个金标批询问（整文件共用一次参照局，别每测再答一遍）。"""
    global _WATCH_POINT
    if _WATCH_POINT is None:
        game = reference_game(SEED)
        _WATCH_POINT = next(
            point for point in game.points if point.chosen is not None and len(point.candidates) >= 2
        )
    return _WATCH_POINT


def test_qwatch_plan_takes_the_version_answer_and_fails_closed() -> None:
    """票 08：版本在**每个询问上叫一次**（与 sealed 旁路同一条随机流）→ 考试 seq 的答案 + Q 题注。"""
    point = _watch_probe_point()
    loaded = load_version("HEAD")
    players = [loaded.player_class(ai_stream(SEED, seat)) for seat in range(3)]
    captured: dict[str, object] = {}

    def observer(query, _action, probe) -> None:
        if int(probe.seq) == int(point.seq):
            captured["query"] = query
            captured["answer"] = players[probe.seat].respond(query)
        elif int(probe.seq) < int(point.seq):
            players[probe.seat].respond(query)

    reference_game(SEED, observer=observer)
    query = captured["query"]
    answer = captured["answer"]
    plan = watch_profile.plan_watch(SEED, seq=point.seq, seat=point.seat, version="HEAD")
    assert plan.action == answer.model_dump(mode="json"), (
        "版本的答案必须与 sealed 旁路（逐询问叫同一个玩家）逐字一致"
    )
    assert plan.caption.startswith("考卷作答：HEAD 选了 ")
    assert plan.log_line.startswith("【考卷作答】")
    assert plan.detail.startswith(f"座位 {point.seat} · Q ")
    assert plan.q == pytest.approx(float(q_value(query, answer, model=Q_EVAL_V1)))
    legal_q = [float(q_value(query, item, model=Q_EVAL_V1)) for item in query.legal_actions]
    assert plan.best_q == pytest.approx(max(legal_q))
    assert plan.regret == pytest.approx(plan.best_q - plan.q)
    seed_value, seq_value, seat_value = watch_profile.parse_watch_key(
        f"{SEED}:{point.seq}:{point.seat}"
    )
    assert (seed_value, seq_value, seat_value) == (SEED, point.seq, point.seat)
    # 种子是 19 位整数（超出 JS 的 2^53-1）：入口键按字符串解析，一个数字都不能丢
    assert watch_profile.parse_watch_key("11180427505710402780:595:1") == (
        11180427505710402780,
        595,
        1,
    )
    meta = plan.to_meta()
    assert meta["schema"] == watch_profile.WATCH_SCHEMA
    assert meta["answers_seq"] == point.seq and meta["action"] == plan.action
    assert meta["version_commit"] == loaded.commit
    # fail-closed：座位对不上 / seq 不在这局里 / 版本不存在
    with pytest.raises(AiEvalSpecError):
        watch_profile.plan_watch(SEED, seq=point.seq, seat=(point.seat + 1) % 3, version="HEAD")
    with pytest.raises(AiEvalSpecError):
        watch_profile.plan_watch(SEED, seq=10**9, seat=point.seat, version="HEAD")
    with pytest.raises(AiEvalError):
        watch_profile.plan_watch(SEED, seq=point.seq, seat=point.seat, version="no-such-ref")
    with pytest.raises(AiEvalSpecError):
        watch_profile.parse_watch_key("7:3")


def test_qwatch_run_is_a_normal_run_and_only_replaces_the_exam_step(tmp_path: Path) -> None:
    """票 08：检查点 run = 普通 .jsonl + .meta.json（侧车多一格 watch）；只换考试那一手。"""
    from datetime import datetime

    from sgs_web.replay import list_runs, load_run, read_run_meta, replay_journal

    point = _watch_probe_point()
    run = watch_profile.watch_run(
        SEED,
        seq=point.seq,
        seat=point.seat,
        version="HEAD",
        out_dir=tmp_path,
        when=datetime(2026, 12, 17, 0, 0, 0),
    )
    assert run.name == watch_profile.watch_name(SEED, point.seq, point.seat, "HEAD")
    assert run.reused is False and run.plan is not None
    meta = read_run_meta(tmp_path, run.name)
    watch = meta["watch"]
    assert watch["schema"] == watch_profile.WATCH_SCHEMA
    assert watch["action"] == run.plan.action
    assert watch["answers_seq"] == point.seq
    assert watch["caption"] == f"考卷作答：HEAD 选了 {run.plan.action_text}"
    assert watch["log_line"] == f"【考卷作答】{run.plan.action_text}"
    assert meta["human_seat"] == point.seat
    assert meta["ask_policy"] == {"auto_skip": False}
    assert [entry["name"] for entry in list_runs(tmp_path)] == [run.name]
    payload = load_run(tmp_path, run.name)
    assert payload["pve_variant"] == "doudizhu"
    assert any(
        record.get("kind") == "action"
        and record.get("accepted")
        and record.get("answers_seq") == point.seq
        and record.get("action") == run.plan.action
        for record in payload["records"]
    ), "注入的版本答案必须作为一条被接受的应答记录落在记录流里"
    # 普通 run 的闭环：meta 的 tape 重跑 = 记录流本身
    records = read_journal(tmp_path / f"{run.name}.jsonl")
    assert dump_journal(replay_journal(meta)) == dump_journal(records)
    # 参考局 + 仅该步替换：考试点那一问（含）之前与参照对局逐字节相同
    reference = directed_engine(
        SEED, seq=point.seq, seat=point.seat, answer=point.chosen_action
    )
    reference_lines = dump_journal(reference.records).splitlines()
    watch_lines = dump_journal(records).splitlines()

    def _query_line(lines: list[str], seq: int) -> int:
        for index, line in enumerate(lines):
            raw = json.loads(line)
            if raw.get("kind") == "query" and raw.get("seq") == seq:
                return index
        raise AssertionError(f"记录流里找不到 seq={seq} 的询问记录")

    cut_reference = _query_line(reference_lines, point.seq)
    cut_watch = _query_line(watch_lines, point.seq)
    assert cut_reference == cut_watch
    assert reference_lines[: cut_reference + 1] == watch_lines[: cut_watch + 1], (
        "考试点之前必须是同一份参考局（只换那一手）"
    )
    # 复用：同 (seed, seq, seat, version) 已落盘 ⇒ 不再重跑参照局
    again = watch_profile.watch_run(
        SEED, seq=point.seq, seat=point.seat, version="HEAD", out_dir=tmp_path
    )
    assert again.reused is True and again.name == run.name and again.plan is None
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        f"{run.name}.jsonl",
        f"{run.name}.meta.json",
    ]
    # 版本身份变了（HEAD 前进 / 权重变了）⇒ 不复用、换 -2 后缀、不覆盖旧 run
    loaded = load_version("HEAD")
    base = watch_profile.watch_name(SEED, point.seq, point.seat, "HEAD")
    name, existing, journal_path = watch_profile._find_run(
        tmp_path, base=base, loaded=loaded, seed=SEED, seq=point.seq, seat=point.seat
    )
    assert name == run.name and existing is not None and journal_path is not None
    tampered = json.loads(
        (tmp_path / f"{run.name}.meta.json").read_text(encoding="utf-8")
    )
    tampered["watch"]["version_commit"] = "0" * 40
    (tmp_path / f"{run.name}.meta.json").write_text(
        json.dumps(tampered, ensure_ascii=False), encoding="utf-8"
    )
    name, existing, journal_path = watch_profile._find_run(
        tmp_path, base=base, loaded=loaded, seed=SEED, seq=point.seq, seat=point.seat
    )
    assert name == f"{run.name}-2" and existing is None and journal_path is None


def test_qwatch_cli_writes_the_run_and_prints_the_revisit_key(
    tmp_path: Path, capsys
) -> None:
    """CLI ``qwatch``：写一对普通 run；stdout 给入口键（``?watch=seed:seq:seat&version=``）。"""
    from ai_eval.cli import main as cli_main

    point = _watch_probe_point()
    out = tmp_path / "runs"
    code = cli_main(
        [
            "qwatch",
            "--seed",
            str(SEED),
            "--seq",
            str(point.seq),
            "--seat",
            str(point.seat),
            "--version",
            "HEAD",
            "--out-dir",
            str(out),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["run"] == watch_profile.watch_name(SEED, point.seq, point.seat, "HEAD")
    assert Path(payload["journal"]).is_file() and Path(payload["meta"]).is_file()
    assert payload["revisit"] == f"?watch={SEED}:{point.seq}:{point.seat}&version=HEAD"
    assert payload["watch"]["caption"].startswith("考卷作答：HEAD 选了 ")
    assert f"qwatch run={payload['run']}" in captured.err
    assert "watch caption=" in captured.err


def test_qreport_reaction_rows_link_to_the_table_watch(tmp_path: Path) -> None:
    """票 08：报告「考试反应」每行给候选 / 基线两条观战链接（JSON + HTML 同一份基址）。"""
    files = _qreport_inputs(tmp_path / "watch")
    report = _build_qreport(files)
    watch = report["reactions"]["watch"]
    assert watch["locator"] == ["seed", "seq", "seat"]
    assert watch["base"] == qreport.WATCH_BASE == "http://127.0.0.1:8100/"
    assert watch["url_template"] == (
        "http://127.0.0.1:8100/?watch={seed}:{seq}:{seat}&version={version}"
    )
    page = qreport.render_qreport_html(report)
    assert (
        '<a class="watch" href="http://127.0.0.1:8100/?watch=7:3:1&amp;version=HEAD">看候选</a>'
        in page
    )
    assert (
        '<a class="watch" href="http://127.0.0.1:8100/?watch=7:3:1&amp;version=ai-v14">看基线</a>'
        in page
    )
    custom = _build_qreport(files, watch_base="http://127.0.0.1:9999")
    assert custom["reactions"]["watch"]["base"] == "http://127.0.0.1:9999/"
    assert "http://127.0.0.1:9999/?watch=7:3:1&amp;version=HEAD" in (
        qreport.render_qreport_html(custom)
    )


D4_EXAM_POINTS = (
    (15870054787486221840, 613, 1),
    (16671711209839824509, 1051, 0),
)
"""sealed-2 的两个 D4 公开身份考试点（``seed:seq:seat``；票 13）。"""


def test_the_d4_exam_points_equip_the_scimitar_before_the_lethal_slash(monkeypatch) -> None:
    """票 13：真实考卷的两个 D4 点在新权重下先装【古锭刀】（a1p0 / a0p0 各一）。

    重放到考试点用 **ai-v14 的冻结权重**（考卷生成时的参照策略；当前 HEAD 启发式 + 旧权重
    逐条复现那一局），所以权重换版后 `seed:seq:seat` 仍落在同一个局面上；作答那一步换回
    主树**当前**权重。同形状的构造回归在 ``tests/test_ai_cases.py``。
    """
    loaded = load_version("ai-v14", repo_root=ROOT)
    old_policy = sys.modules[loaded.player_class.__module__].weight_policy
    current = weight_module.SHARED_B
    old = weight_module.WeightTable(
        name="ai-v14-b",
        families=(weight_module.FAMILY_B,),
        rows=old_policy.SHARED_B.rows,
    )
    weight_module.b_weight_cached.cache_clear()
    monkeypatch.setattr(weight_module, "SHARED_B", old)
    try:
        queries = [
            (seed, seq, seat, point_query(seed, seq=seq, seat=seat))
            for seed, seq, seat in D4_EXAM_POINTS
        ]
    finally:
        monkeypatch.setattr(weight_module, "SHARED_B", current)
        weight_module.b_weight_cached.cache_clear()

    for seed, seq, seat, query in queries:
        action = HeuristicPlayer(ai_stream(seed, seat)).respond(query)
        assert isinstance(action, UseCard), action
        assert action.card.type == "ancient_scimitar", (
            f"seed={seed} seq={seq} seat={seat} 应选【古锭刀】，实得 {action!r}"
        )
        assert action.targets == (seat,), "装备的使用目标应是本人"

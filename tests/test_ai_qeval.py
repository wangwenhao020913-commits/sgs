"""Q 读数 + 斗地主 profile（ai-qeval 票 03 / spec §2.1 / §2.4 / §2.9）。

票面三组判据：

1. **Q 读数**（`tools/ai_eval/qreadout.py`）：纯函数、确定（同输入同输出 / 跨
   `PYTHONHASHSEED`）；B / A / C **同源** `features.frame`（不另算第二份）；锚 = 票 01
   manifest v1（本文件钉住规则与代表值）；**不 import `sgs.engine`**、不读隐藏状态。
2. **不改变决策**：`heuristic.py` 不 import Q；同种子斗地主逐决策不变（跑一遍带 Q 读数
   的游戏、与不带的逐条比）；47 条金录像逐字节不变（真源仍是 `tools/check_goldens.sh`）。
3. **斗地主 profile**（`tools/ai_eval/doudizhu.py` + `qexam` 子命令骨架）：产品发牌
   （`sgs_doudizhu` 一份）、两侧标签（友 / 敌）、版本加载复用 `load_version`、命名批复用
   `derive_qeval_batch`；**不改身份局路径**（`quick` / `promote` / `seal` 的常量钉住）。

本文件登记在 `web` 票档（`tests/run_all.sh`）：改动面是 `tools/ai_eval/*`；不跑 500 局 /
金标 / sealed（那是票 04–06，进 `runs/`，不进票档）。
"""

from __future__ import annotations

import ast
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
    AiEvalSpecError,
    QModel,
    derive_qeval_batch,
    doudizhu_deal,
    doudizhu_spec,
    q_anchor,
    q_features,
    q_value,
    run_qexam,
    seat_side,
    seat_won,
)
from ai_eval import doudizhu as doudizhu_profile  # noqa: E402
from ai_eval import qreadout, run as identity_run  # noqa: E402
from sgs.agents import HeuristicPlayer, features  # noqa: E402
from sgs.data import Identity, load_content_pack  # noqa: E402
from sgs.engine import Engine, ai_stream  # noqa: E402
from sgs.state import (  # noqa: E402
    Cause,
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
)
from sgs.timing import Timing  # noqa: E402
from sgs_batch import run_one  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE, doudizhu_all_ai_config  # noqa: E402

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

"""评估基础设施（票 13；spec §2.1–§2.9）：判决批派生、三档命令、版本加载、台账。

落点 = **工具包的公开面**：``tools/ai_eval`` 的派生 / 配比 / 统计 / 漏动作计数 /
版本加载 / 三档命令（``run_quick`` / ``run_promote`` / ``run_seal`` / ``main``）与它发布
的 JSON、stdout 与退出码。不碰内部函数，也不跑 128 / 768 / 1024 副的真实批次——
门禁只付 4 副极小批的钱（spec §Testing「门禁成本有界」）。

``quick`` 的那条用例走 ``python -m ai_eval``：它同时钉住 ``PYTHONPATH=tools`` 的必要性
（漏写 = 响亮失败，不是静默打错版本）与 §2.8 / §2.9 的 JSON 字段 / 退出码。
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import itertools
import multiprocessing
import os
import json
import subprocess
import sys
from pathlib import Path

import pytest

from sgs.agents import weights as weight_module
from sgs.data import RuleConfig, load_content_pack
from sgs.effects import legal_actions_for
from sgs.engine import Engine, ai_stream
from sgs.state import (
    QueryKind,
    SelectOptionsContext,
    SelectOptionsQuery,
    parse_action,
    project,
)
from support import SeatSpec, build_state

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from ai_eval import (  # noqa: E402 - 测试在 import 前把 tools/ 放上 sys.path
    AiEvalRunError,
    AiEvalSpecError,
    AiVersionError,
    DecisionFact,
    by_identity,
    compare_pairs,
    count_misses,
    decision_diff,
    derive_batch,
    derive_sealed_batch,
    diff_decisions,
    fact_from_query,
    identity_quota,
    is_reserved_seed,
    load_version,
    noise_floor,
    paired_diff_ci,
    run_cases,
    run_seal,
    seat_zero_identity,
)

# 按 seeds.py 的**成文口径**（§2.7 的 LCG / 间距 / 排序摘要 + 本实现裁定的"抽号时定额
# 配比"，见 seeds.py docstring）独立转写后得到的**金值**；改派生规则必须重录，不是
# "跑一遍实现再抄回来"（那样永远绿）。
GOLDEN_COMMIT = "a" * 40
GOLDEN_DEALS = 8
GOLDEN_SEEDS = (
    574949586672070296,
    580498417623970468,
    3112483297551320946,
    5460844476121400355,
    10500129897309247501,
    13150798029228579335,
    13734283150621669538,
    14788835692124869577,
)
GOLDEN_SHA256 = "dc8a29e8cac389f19f59d6a1f5c0f70ac044a1ff8bc6ac0bf926c55bbc2e9cb0"


# ---------------------------------------------------------------------------
# §2.7 判决批派生：对固定 commit 稳定、对改一个字节敏感、1:1:2:1 额度正确
# ---------------------------------------------------------------------------


def test_a_commit_derives_the_same_batch_every_time() -> None:
    first = derive_batch(GOLDEN_COMMIT, GOLDEN_DEALS)
    second = derive_batch(GOLDEN_COMMIT, GOLDEN_DEALS)

    assert first.seeds == second.seeds == GOLDEN_SEEDS
    assert first.sha256 == second.sha256 == GOLDEN_SHA256
    assert first.kind == "commit_derived"
    assert first.deals == GOLDEN_DEALS


def test_the_sha_is_the_sha256_of_the_sorted_seed_lines() -> None:
    batch = derive_batch(GOLDEN_COMMIT, GOLDEN_DEALS)

    expected = hashlib.sha256(
        "".join(f"{seed}\n" for seed in sorted(batch.seeds)).encode("utf-8")
    ).hexdigest()

    assert batch.sha256 == expected


def test_the_batch_is_sorted_unique_and_spaced_by_at_least_97() -> None:
    batch = derive_batch(GOLDEN_COMMIT, 32)

    assert list(batch.seeds) == sorted(batch.seeds)
    assert len(set(batch.seeds)) == 32
    assert all(seed >= 97 for seed in batch.seeds)
    gaps = [later - earlier for earlier, later in itertools.pairwise(batch.seeds)]
    assert min(gaps) >= 97, gaps


def test_one_changed_byte_changes_the_whole_batch() -> None:
    """判决批随提交而换：改动一个字节 ⇒ 种子与摘要都不同（spec §2.4 A）。"""
    same = derive_batch("a" * 40, 16)
    changed = derive_batch("a" * 39 + "b", 16)

    assert same.seeds != changed.seeds
    assert same.sha256 != changed.sha256


def test_the_identity_quota_is_one_to_one_to_two_to_one() -> None:
    """1:1:2:1 的 768 副额度与 spec §10 的例子逐值相同（最大余数法）。"""
    assert identity_quota(768) == {"lord": 154, "loyalist": 154, "rebel": 307, "renegade": 153}
    assert identity_quota(128) == {"lord": 26, "loyalist": 26, "rebel": 51, "renegade": 25}
    for deals in (4, 8, 128, 768, 1024, 2048):
        quota = identity_quota(deals)
        assert sum(quota.values()) == deals
        assert quota["rebel"] == pytest.approx(2 * quota["lord"], abs=1)


def test_the_derived_batch_fills_exactly_the_quota() -> None:
    batch = derive_batch("c" * 40, 32)

    quota = identity_quota(32)
    counted = {identity: 0 for identity in quota}
    for seed in batch.seeds:
        counted[seat_zero_identity(seed)] += 1

    assert counted == quota
    assert batch.allocation == quota


def test_the_offline_seat_zero_identity_matches_the_engine() -> None:
    """配比按座位 0 的身份凑；离线算法必须与引擎发身份逐个相等（否则整批配比是错的）。"""
    pack = load_content_pack(deck_profile="standard_108")
    for seed in (136, 137, 138, 1400, 5000, 7001):
        engine = Engine.new_game(
            seed=seed,
            rule_config=RuleConfig(player_count=5),
            pack=pack,
        )
        assert seat_zero_identity(seed) == engine.state.players[0].identity.value


def test_the_live_band_is_reserved_and_never_derived() -> None:
    """spec §5.6：派生的判决种子落进实机带（7001–7099）就重派生。"""
    assert is_reserved_seed(7001)
    assert is_reserved_seed(7099)
    assert not is_reserved_seed(7000)
    assert not is_reserved_seed(7100)

    batch = derive_batch("d" * 40, 128)
    assert not any(is_reserved_seed(seed) for seed in batch.seeds)


def test_seed_derivation_rejects_nonsense_sizes() -> None:
    for deals in (0, -1):
        with pytest.raises(AiEvalSpecError) as error:
            derive_batch("e" * 40, deals)
        assert "deals" in str(error.value)


# ---------------------------------------------------------------------------
# §2.3 / §2.5 统计纯函数：配对差、bootstrap CI、噪声底、分身份聚合
# ---------------------------------------------------------------------------


def test_the_paired_bootstrap_ci_is_deterministic_and_brackets_the_mean() -> None:
    differences = [1, 0, 1, -1, 0, 1, 1, 0, 0, -1, 1, 0, 1, 1, 0, -1, 0, 1, 0, 1]

    first = paired_diff_ci(differences, resamples=400)
    second = paired_diff_ci(differences, resamples=400)

    assert first == second
    assert first[0] <= sum(differences) / len(differences) <= first[1]
    assert -1.0 <= first[0] <= first[1] <= 1.0


def test_a_uniform_paired_difference_has_a_degenerate_interval() -> None:
    assert paired_diff_ci([1] * 32, resamples=200) == (1.0, 1.0)
    assert paired_diff_ci([0] * 32, resamples=200) == (0.0, 0.0)


def test_the_noise_floor_shrinks_with_deals() -> None:
    """δ = 该 N 下的噪声底（spec §2.3）：768 副约 3pp，且随 N 单调变小。"""
    assert noise_floor(768) == pytest.approx(0.032, abs=0.001)
    assert noise_floor(128) > noise_floor(768) > noise_floor(2048)


def test_by_identity_groups_matched_games_by_the_focus_seat_identity() -> None:
    pairs = [
        ("lord", True, False),
        ("lord", False, False),
        ("rebel", True, True),
        ("rebel", False, False),
        ("renegade", False, False),
    ]

    breakdown = by_identity(pairs)

    assert breakdown["lord"] == {
        "deals": 2,
        "candidate_wins": 1,
        "baseline_wins": 0,
        "candidate_rate": 0.5,
        "baseline_rate": 0.0,
        "diff": 0.5,
    }
    assert breakdown["rebel"]["deals"] == 2
    assert breakdown["rebel"]["diff"] == 0.0
    assert breakdown["renegade"]["diff"] == 0.0
    assert "renegade" in breakdown


def test_compare_pairs_publishes_the_documented_shape() -> None:
    pairs = [
        ("lord", True, False),
        ("lord", False, False),
        ("rebel", True, True),
        ("rebel", True, False),
    ]

    comparison = compare_pairs(pairs)
    payload = comparison.to_dict()

    assert set(payload) == {
        "win_rate_candidate",
        "win_rate_baseline",
        "diff",
        "ci95",
        "by_identity",
    }
    assert payload["win_rate_candidate"] == 0.75
    assert payload["win_rate_baseline"] == 0.25
    assert payload["diff"] == 0.5
    assert payload["ci95"][0] <= payload["diff"] <= payload["ci95"][1]
    assert payload["by_identity"]["lord"]["diff"] == 0.5


def test_compare_pairs_ignores_nothing_but_reports_the_paired_deals() -> None:
    """配对差只数**两臂都打完**的副数：一臂报错就整副退出分母（不静默缩成别的批）。"""
    comparison = compare_pairs([("lord", True, False), ("lord", None, False), (None, True, None)])

    assert comparison.deals == 1
    assert comparison.diff == 1.0


# ---------------------------------------------------------------------------
# §2.11 漏动作口径：Pass-with-options 与 composite 清单（票 15 的 live 同源）
# ---------------------------------------------------------------------------


def test_pass_with_options_counts_pass_answers_among_queries_with_an_option() -> None:
    """§2.11 的字面读法：分母 = 含非 Pass 选项的询问，分子 = 其中答了 Pass 的。"""
    counts = count_misses(
        [
            # 有别的选项，AI 却选了 Pass ⇒ 漏 1
            DecisionFact(kind="DODGE", answered_pass=True, non_pass_legal=True),
            # 有别的选项，AI 选了别的 ⇒ 只在分母
            DecisionFact(kind="DODGE", answered_pass=False, non_pass_legal=True),
            # 只剩 Pass 可答（无牌响应的窗口）⇒ 不在分母
            DecisionFact(kind="DODGE", answered_pass=True, non_pass_legal=False),
            # 强制弃牌：候选全是非 Pass ⇒ 在分母，但应答是弃牌不是 Pass
            DecisionFact(kind="DISCARD", answered_pass=False, non_pass_legal=True),
        ]
    )

    assert counts.pass_with_options == 1
    assert counts.pass_denominator == 3
    assert counts.pass_rate == round(1 / 3, 4)


def test_unknown_offer_facts_are_excluded_instead_of_guessed() -> None:
    counts = count_misses(
        [
            DecisionFact(
                kind="SKILL_ACTIVATION",
                answered_pass=True,
                non_pass_legal=None,
            )
        ]
    )

    assert counts.pass_with_options == 0
    assert counts.pass_denominator == 0
    assert counts.pass_rate is None


def test_unfilled_composite_offers_are_misses_and_filled_ones_are_not() -> None:
    counts = count_misses(
        [
            DecisionFact(
                kind="PLAY_PHASE",
                answered_pass=False,
                composite_offered=True,
                composite_filled=False,
            ),
            DecisionFact(
                kind="PLAY_PHASE",
                answered_pass=False,
                composite_offered=True,
                composite_filled=True,
            ),
            DecisionFact(
                kind="PLAY_PHASE",
                answered_pass=False,
                composite_offered=False,
                composite_filled=True,
            ),
        ]
    )

    assert counts.unfilled_composite == 1
    assert counts.composite_denominator == 2
    assert counts.composite_rate == 0.5


def test_a_decision_fact_reads_a_real_play_phase_query() -> None:
    query, action = _a_real_play_phase_query()

    fact = fact_from_query(query, action)

    assert fact.kind == "PLAY_PHASE"
    assert fact.answered_pass is False
    assert fact.non_pass_legal is True
    assert fact.composite_offered is False


def test_a_decision_fact_sees_a_real_transform_offer() -> None:
    """复合清单不进记录流（``exclude``），但引擎交给参与者的**询问对象**上有。

    这一支必须是引擎产出的真清单（关羽【武圣】的转化），不能靠 ``model_copy`` 注一个
    引擎永远不写的空清单——否则"读到了清单"只是测试自己造出来的事实（CODING_STANDARDS §6）。
    """
    query, action = _a_real_play_phase_query(heroes=("guanyu", "zhangfei"))

    assert query.transform_preactivations, "关羽的出牌阶段应下发转化清单"
    assert fact_from_query(query, action).composite_offered is True


def _a_real_play_phase_query(*, heroes: tuple[str, ...] = ()):
    """真实引擎产出的第一次出牌阶段询问 + 记录玩家实际给出的应答（不手抄候选）。

    ``heroes`` 给两名武将时用**真对局**制造转化 / 预发动清单（关羽【武圣】的
    ``transform_preactivations``），不给则是一个没有复合清单的普通出牌阶段。
    """
    from support.positions import RecordingPlayer, run_until

    from sgs.agents import RandomPlayer
    from sgs.engine import ai_stream

    pack = load_content_pack(deck_profile="basic_53")
    engine = Engine.new_game(
        seed=7, rule_config=RuleConfig(), pack=pack, heroes=heroes
    )
    recorder = RecordingPlayer()
    participants = [recorder, *(RandomPlayer(ai_stream(7, seat)) for seat in range(1, 2))]
    run_until(
        engine,
        participants,
        lambda current: any(q.kind == "PLAY_PHASE" for q in recorder.seen),
    )
    query = next(q for q in recorder.seen if q.kind == "PLAY_PHASE")
    return query, _end_phase_or_first(query)


def _end_phase_or_first(query):
    for candidate in query.legal_actions:
        if candidate.kind == "EndPhase":
            return candidate
    return query.legal_actions[0]


# ---------------------------------------------------------------------------
# §2.6 版本加载：git show → runs 副本 → importlib；缺 tag 响亮失败、不许回退 HEAD
# ---------------------------------------------------------------------------

STUB_HEURISTIC = '''\
"""测试用的假启发式模块：只验证加载面，不参与任何对局。"""


class HeuristicPlayer:
    def __init__(self, stream=None):
        self.stream = stream

    def respond(self, query):
        raise NotImplementedError
'''


def _stub_weights(
    rows: tuple[tuple[str, int], ...] = (),
    *,
    correction_rows: tuple[tuple[str, int], ...] | None = None,
) -> str:
    """测试用 ``weights_data.py``：整数字面量，与生成文件同形（票 15）。

    ``correction_rows`` **不给**（``None``）⇒ 不写 ``DOUDIZHU_ROWS`` 那一行 = `ai-v18` 票 01
    **之前**的版本形状（旧版本没有斗地主修正表）；给了（含空元组）⇒ 写出这一行。
    """
    text = (
        "from __future__ import annotations\n\n"
        f"SHARED_B_ROWS: tuple[tuple[str, int], ...] = {rows!r}\n"
        "IDENTITY_AC_ROWS: tuple[tuple[str, int], ...] = ()\n"
    )
    if correction_rows is not None:
        text += (
            f"DOUDIZHU_ROWS: tuple[tuple[str, int], ...] = {correction_rows!r}\n"
        )
    return text


WEIGHT_PROBE_HEURISTIC = '''\
"""测试用假启发式：把版本局部权重读口的读数原样交出来（票 15）。"""

from . import weights as weight_policy


class HeuristicPlayer:
    def __init__(self, stream=None):
        self.stream = stream

    def respond(self, query):
        table = weight_policy.SHARED_B
        return (
            table.name,
            weight_policy.has_fitted_b(),
            weight_policy.b_weight_cached("探针"),
        )
'''


CORRECTION_PROBE_HEURISTIC = '''\
"""测试用假启发式：把版本局部**斗地主修正表**的读数交出来（ai-v18 票 01）。"""

from . import weights as weight_policy


class HeuristicPlayer:
    def __init__(self, stream=None):
        self.stream = stream

    def respond(self, query):
        return (
            weight_policy.DOUDIZHU_CORRECTION.name,
            weight_policy.has_correction(),
            weight_policy.correction_weight_cached("g1_slash", "lord"),
        )
'''


FAILING_HEURISTIC = '''\
"""测试用假启发式：在加载期就抛（票 15 的还原路径）。"""

from . import weights as weight_policy

raise RuntimeError("load-time boom")
'''


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _git_bytes(root: Path, *args: str) -> bytes:
    """``_git`` 的字节版：不用 ``strip()`` 动副本（票 15 的"逐字节"判据）。"""
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def _commit_version(
    root: Path,
    *,
    source: str,
    tag: str,
    weights: str | None = None,
) -> None:
    """把一版启发式（+ 可选 weights_data.py）提交并打 tag。"""
    agents = root / "src" / "sgs" / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "heuristic.py").write_text(source, encoding="utf-8")
    weights_file = agents / "weights_data.py"
    if weights is None:
        weights_file.unlink(missing_ok=True)
    else:
        weights_file.write_text(weights, encoding="utf-8")
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=ai-eval-test",
        "-c",
        "user.email=ai-eval-test@example.com",
        "commit",
        "-qm",
        tag,
    )
    _git(root, "tag", tag)


def _concurrent_load_version_worker(
    index: int,
    repo: str,
    versions: str,
    barrier,
    queue,
) -> None:
    barrier.wait()
    try:
        loaded = load_version(
            "v1",
            repo_root=Path(repo),
            versions_dir=Path(versions),
        )
        queue.put((index, "ok", loaded.heuristic_sha256, loaded.commit))
    except BaseException as error:  # noqa: BLE001 - 把子进程失败带回父进程断言
        queue.put((index, "error", f"{type(error).__name__}: {error}"))


def _make_version_repo(
    tmp_path: Path,
    *,
    source: str = STUB_HEURISTIC,
    tag: str = "v1",
    weights: str | None = None,
) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _commit_version(root, source=source, tag=tag, weights=weights)
    return root


def test_the_loader_loads_a_tag_from_a_copy_under_runs(tmp_path: Path) -> None:
    repo = _make_version_repo(tmp_path)
    versions = tmp_path / "runs" / "ai-versions"

    loaded = load_version("v1", repo_root=repo, versions_dir=versions)

    assert loaded.commit == _git(repo, "rev-parse", "v1^{commit}")
    assert loaded.heuristic_sha256 == hashlib.sha256(STUB_HEURISTIC.encode()).hexdigest()
    assert loaded.path.parent == versions
    assert loaded.path.read_bytes() == STUB_HEURISTIC.encode()
    # __file__ 指回副本（不是主树）：inspect 读的是 sys.modules[cls.__module__].__file__
    assert Path(inspect.getfile(loaded.player_class)).resolve() == loaded.path.resolve()
    # 票 07：副本注册在 `sgs.agents.` 下（相对导入要能解析到当前兄弟模块）。
    assert loaded.player_class.__module__.startswith("sgs.agents._sgs_ai_version_")


def test_parallel_workers_load_the_same_fresh_version_without_racing(tmp_path: Path) -> None:
    """票 03 压力测试回归：8 个独立进程加载同一新版本，不得互相截断副本。"""
    source = STUB_HEURISTIC + ("# 并发加载回归填充\n" * 80_000)
    repo = _make_version_repo(tmp_path, source=source)
    versions = tmp_path / "runs" / "ai-versions"
    expected_sha = hashlib.sha256(source.encode()).hexdigest()
    expected_commit = _git(repo, "rev-parse", "v1^{commit}")
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(8)
    queue = context.Queue()
    workers = [
        context.Process(
            target=_concurrent_load_version_worker,
            args=(index, str(repo), str(versions), barrier, queue),
        )
        for index in range(8)
    ]
    for worker in workers:
        worker.start()
    try:
        for worker in workers:
            worker.join(timeout=60)
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
    assert all(worker.exitcode == 0 for worker in workers), [
        worker.exitcode for worker in workers
    ]
    results = sorted(queue.get(timeout=10) for _ in workers)
    failures = [row for row in results if row[1] != "ok"]
    assert not failures, failures
    assert all(row[2] == expected_sha for row in results), results
    assert all(row[3] == expected_commit for row in results), results
    assert (versions / "v1.py").read_bytes() == source.encode()


def test_a_missing_tag_fails_loudly_and_never_falls_back_to_head(tmp_path: Path) -> None:
    repo = _make_version_repo(tmp_path)
    versions = tmp_path / "runs" / "ai-versions"

    with pytest.raises(AiVersionError) as error:
        load_version("no-such-tag", repo_root=repo, versions_dir=versions)

    assert "no-such-tag" in str(error.value)
    assert "不静默回退 HEAD" in str(error.value)
    assert not list(versions.glob("*.py")), "缺 tag 时不该落下任何（HEAD 的）副本"


def test_a_corrupted_copy_is_refused_instead_of_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ai_eval.versions as versions_module

    repo = _make_version_repo(tmp_path)
    versions = tmp_path / "runs" / "ai-versions"

    def _write_tampered(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# tampered\n")

    monkeypatch.setattr(versions_module, "_write_copy", _write_tampered)

    with pytest.raises(AiVersionError) as error:
        load_version("v1", repo_root=repo, versions_dir=versions)

    assert "字节不一致" in str(error.value)


# ---------------------------------------------------------------------------
# 票 15：按版本冻结 weights_data.py（B 表 + 版本局部读口）
# ---------------------------------------------------------------------------


def test_the_loader_freezes_weights_data_next_to_the_heuristic(tmp_path: Path) -> None:
    """票 15 点 1：ref 里有权重文件 ⇒ 原字节落副本、读回比对、字段可进 manifest。"""
    rows = (("b|探针", 1000),)
    repo = _make_version_repo(
        tmp_path, source=WEIGHT_PROBE_HEURISTIC, weights=_stub_weights(rows)
    )
    versions = tmp_path / "runs" / "ai-versions"

    loaded = load_version("v1", repo_root=repo, versions_dir=versions)

    expected = _git_bytes(repo, "show", "v1:src/sgs/agents/weights_data.py")
    assert loaded.weights_frozen is True
    assert loaded.weights_sha256 == hashlib.sha256(expected).hexdigest()
    assert loaded.weights_path == versions / "v1-weights.py"
    assert loaded.weights_path.read_bytes() == expected
    policy = sys.modules[loaded.player_class.__module__].weight_policy
    assert policy.SHARED_B.name == "shared_b@v1"
    assert policy.SHARED_B.rows == rows
    assert policy.has_fitted_b() is True
    assert policy.b_weight_cached("探针") == 1.0
    assert policy.weight(weight_module.b_key("探针")) == 1.0


def test_the_same_ref_freezes_byte_identical_weights_twice(tmp_path: Path) -> None:
    """票 15 判据 1：同一 ref 两次加载，sha256 与读数逐字节一致（两个副本目录各写一次）。"""
    repo = _make_version_repo(
        tmp_path,
        source=WEIGHT_PROBE_HEURISTIC,
        weights=_stub_weights((("b|探针", 1234),)),
    )

    first = load_version("v1", repo_root=repo, versions_dir=tmp_path / "a")
    first_policy = sys.modules[first.player_class.__module__].weight_policy
    reading = first_policy.b_weight_cached("探针")
    second = load_version("v1", repo_root=repo, versions_dir=tmp_path / "b")

    assert reading == 1.234
    assert first.weights_sha256 == second.weights_sha256
    assert first.weights_path is not None and second.weights_path is not None
    assert first.weights_path.read_bytes() == second.weights_path.read_bytes()
    assert first_policy is not sys.modules[second.player_class.__module__].weight_policy
    assert sys.modules[second.player_class.__module__].weight_policy.b_weight_cached(
        "探针"
    ) == reading


def test_two_versions_loaded_together_answer_from_their_own_tables(tmp_path: Path) -> None:
    """票 15 判据 2：一低一高两版同进程，各自的 ``respond`` 读各自的 B 表（互不污染）。"""
    repo = _make_version_repo(
        tmp_path,
        source=WEIGHT_PROBE_HEURISTIC,
        tag="v-low",
        weights=_stub_weights((("b|探针", 1000),)),
    )
    _commit_version(
        repo,
        source=WEIGHT_PROBE_HEURISTIC,
        tag="v-high",
        weights=_stub_weights((("b|探针", 3000),)),
    )
    versions = tmp_path / "runs" / "ai-versions"

    low = load_version("v-low", repo_root=repo, versions_dir=versions)
    high = load_version("v-high", repo_root=repo, versions_dir=versions)

    assert low.player_class().respond(None) == ("shared_b@v-low", True, 1.0)
    assert high.player_class().respond(None) == ("shared_b@v-high", True, 3.0)
    # 交错再问一遍：两边的 ``weight_policy`` 都还是各自的代理。
    assert high.player_class().respond(None) == ("shared_b@v-high", True, 3.0)
    assert low.player_class().respond(None) == ("shared_b@v-low", True, 1.0)
    assert weight_module.SHARED_B.name == "shared_b"
    assert weight_module.SHARED_B.value(weight_module.b_key("探针")) is None


def test_a_ref_without_weights_data_gets_an_explicit_empty_table(tmp_path: Path) -> None:
    """票 15 点 1 的回落：08b 结构件之前没有权重文件 ⇒ 显式空表，**不读主树**。"""
    repo = _make_version_repo(tmp_path, source=WEIGHT_PROBE_HEURISTIC)

    loaded = load_version(
        "v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions"
    )

    assert loaded.weights_frozen is False
    assert loaded.weights_sha256 is None
    assert loaded.weights_path is None
    # 判别前提：主树此刻确实有拟合值（ai-v13 的 69 行）——若有"偷读主树"的缝，
    # 副本会读到 True / 1.0，而不是空表。
    assert weight_module.has_fitted_b() is True
    assert loaded.player_class().respond(None) == ("shared_b@v1", False, 1.0)


def test_the_version_local_policy_refuses_the_unfrozen_ac_tables(tmp_path: Path) -> None:
    """票 15「只冻结决策路径」：代理不提供 A/C 块，``weight`` 对 A/C 键显式拒绝。"""
    repo = _make_version_repo(
        tmp_path,
        source=WEIGHT_PROBE_HEURISTIC,
        weights=_stub_weights((("b|探针", 1000),)),
    )
    loaded = load_version(
        "v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions"
    )

    policy = sys.modules[loaded.player_class.__module__].weight_policy
    assert not hasattr(policy, "IDENTITY_AC")
    assert not hasattr(policy, "MODE_BLOCKS")
    assert not hasattr(policy, "table_for")
    with pytest.raises(ValueError) as error:
        policy.weight(weight_module.c_key("move:DRAW", "self"))
    assert "只冻结决策路径的 B 族" in str(error.value)


# ---------------------------------------------------------------------------
# ai-v18 票 01：斗地主修正表随版本冻结（旧版本 ⇒ 显式空表）
# ---------------------------------------------------------------------------


def test_the_loader_freezes_the_doudizhu_correction_table(tmp_path: Path) -> None:
    """`ai-v18` 票 01：``DOUDIZHU_ROWS`` 随版本冻结；代理给的是**这一版**那张表。"""
    rows = (("ddz|shared|g1_slash", 2000), ("ddz|lord|g1_slash", 3000))
    repo = _make_version_repo(
        tmp_path,
        source=CORRECTION_PROBE_HEURISTIC,
        weights=_stub_weights(correction_rows=rows),
    )
    versions = tmp_path / "runs" / "ai-versions"

    loaded = load_version("v1", repo_root=repo, versions_dir=versions)

    policy = sys.modules[loaded.player_class.__module__].weight_policy
    assert policy.DOUDIZHU_CORRECTION.name == "doudizhu_correction@v1"
    assert policy.DOUDIZHU_CORRECTION.rows == rows
    assert policy.has_correction() is True
    # 共用修正 + 身份修正：2.0 + 3.0 = 5.0 分（旧版那两把钥匙一个都不读）。
    assert loaded.player_class().respond(None) == ("doudizhu_correction@v1", True, 5.0)


def test_an_old_version_without_the_correction_table_reads_it_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ai-v18` 票 01：旧版本的 ``weights_data.py`` 没有 ``DOUDIZHU_ROWS`` ⇒ **显式空表**。

    判别前提：把**主树**那张表换成非零行——若有"偷读主树"的缝，旧版会读到 8.0 / True。
    """
    repo = _make_version_repo(
        tmp_path,
        source=CORRECTION_PROBE_HEURISTIC,
        weights=_stub_weights((("b|探针", 1000),)),
    )
    monkeypatch.setattr(
        weight_module,
        "DOUDIZHU_CORRECTION",
        weight_module.CorrectionTable(
            name="主树探针", rows=(("ddz|shared|g1_slash", 8000),)
        ),
    )
    weight_module.correction_weight_cached.cache_clear()
    try:
        loaded = load_version(
            "v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions"
        )

        assert weight_module.has_correction() is True
        assert weight_module.correction_weight_cached("g1_slash", "lord") == 8.0
        assert loaded.player_class().respond(None) == (
            "doudizhu_correction@v1",
            False,
            0.0,
        )
    finally:
        weight_module.correction_weight_cached.cache_clear()


def test_a_tampered_weights_copy_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """票 15 判据 3：权重副本字节与 git 不一致 ⇒ 响亮失败并点名 ref。"""
    import ai_eval.versions as versions_module

    repo = _make_version_repo(tmp_path, weights=_stub_weights((("b|探针", 1000),)))
    versions = tmp_path / "runs" / "ai-versions"
    original = versions_module._write_copy

    def _tamper(path: Path, data: bytes) -> None:
        original(path, b"# tampered\n" if path.name.endswith("-weights.py") else data)

    monkeypatch.setattr(versions_module, "_write_copy", _tamper)

    with pytest.raises(AiVersionError) as error:
        load_version("v1", repo_root=repo, versions_dir=versions)

    text = str(error.value)
    assert "v1" in text
    assert "weights_data.py" in text
    assert "字节不一致" in text


BAD_WEIGHTS_DATA = {
    "missing table": "SHARED_B_ROWS = (('b|x', 1000),)\n",
    "syntax error": "SHARED_B_ROWS: tuple = (\n",
    "not a literal": "SHARED_B_ROWS = tuple()\nIDENTITY_AC_ROWS = ()\n",
    "not a tuple": "SHARED_B_ROWS = [('b|x', 1000)]\nIDENTITY_AC_ROWS = ()\n",
    "wrong family": "SHARED_B_ROWS = (('c|move:DRAW|self', 1000),)\nIDENTITY_AC_ROWS = ()\n",
    "not an int": "SHARED_B_ROWS = (('b|x', '1000'),)\nIDENTITY_AC_ROWS = ()\n",
    "duplicate key": "SHARED_B_ROWS = (('b|x', 1000), ('b|x', 1000))\nIDENTITY_AC_ROWS = ()\n",
    # ai-v18 票 01：斗地主修正表是**可选**表，但桌上有它时形状同样 fail-closed。
    "bad correction key": (
        "SHARED_B_ROWS = ()\nIDENTITY_AC_ROWS = ()\n"
        "DOUDIZHU_ROWS = (('b|x', 1000),)\n"
    ),
    "correction not a tuple": (
        "SHARED_B_ROWS = ()\nIDENTITY_AC_ROWS = ()\n"
        "DOUDIZHU_ROWS = [('ddz|shared|g1_slash', 1000)]\n"
    ),
    # 验收 2026-12-19：盒子（单块 ±8000 / 合成 ±8000）在**加载时**也要挡住。
    "correction out of box": (
        "SHARED_B_ROWS = ()\nIDENTITY_AC_ROWS = ()\n"
        "DOUDIZHU_ROWS = (('ddz|shared|g1_slash', 9000),)\n"
    ),
    "correction sum out of box": (
        "SHARED_B_ROWS = ()\nIDENTITY_AC_ROWS = ()\n"
        "DOUDIZHU_ROWS = (('ddz|shared|g1_slash', 5000), ('ddz|lord|g1_slash', 5000))\n"
    ),
}


@pytest.mark.parametrize(
    "label, source", list(BAD_WEIGHTS_DATA.items()), ids=list(BAD_WEIGHTS_DATA)
)
def test_a_malformed_weights_file_fails_loudly(
    tmp_path: Path, label: str, source: str
) -> None:
    """票 15 判据 3：行格式坏 ⇒ 响亮失败并点名 ref（label 只进用例名）。"""
    repo = _make_version_repo(tmp_path, weights=source)

    with pytest.raises(AiVersionError) as error:
        load_version(
            "v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions"
        )

    text = str(error.value)
    assert "v1" in text
    assert "weights_data.py" in text


def test_loading_a_version_leaves_the_global_weights_module_untouched(tmp_path: Path) -> None:
    """票 15 判据 3：只读冻结——主树模块逐字段（对象身份）不变，两处引用都还原。"""
    repo = _make_version_repo(tmp_path, weights=_stub_weights((("b|探针", 1000),)))
    before = dict(weight_module.__dict__)

    load_version("v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions")

    after = dict(weight_module.__dict__)
    assert set(after) == set(before)
    assert all(after[name] is value for name, value in before.items())
    assert sys.modules["sgs.agents.weights"] is weight_module
    assert sys.modules["sgs.agents"].weights is weight_module


def test_a_failing_copy_still_restores_the_global_weights(tmp_path: Path) -> None:
    """``exec_module`` 抛错时 ``finally`` 也要还原（不留半截 monkeypatch）。"""
    repo = _make_version_repo(
        tmp_path, source=FAILING_HEURISTIC, weights=_stub_weights()
    )
    before = dict(weight_module.__dict__)

    with pytest.raises(AiVersionError) as error:
        load_version(
            "v1", repo_root=repo, versions_dir=tmp_path / "runs" / "ai-versions"
        )

    text = str(error.value)
    assert "v1" in text
    assert "加载失败" in text and "boom" in text
    assert sys.modules["sgs.agents.weights"] is weight_module
    assert sys.modules["sgs.agents"].weights is weight_module
    assert all(weight_module.__dict__[name] is value for name, value in before.items())


def test_the_ai_v0_tag_loads_and_only_touches_the_public_engine_surface() -> None:
    """`ai-v0` 是原点基线（spec §2.6）：它必须仍可加载，且只依赖 sgs.effects / sgs.state。"""
    loaded = load_version("ai-v0", repo_root=ROOT)

    assert loaded.commit == _git(ROOT, "rev-list", "-n", "1", "ai-v0")
    assert loaded.path.parent == ROOT / "runs" / "ai-versions"
    source = loaded.path.read_text(encoding="utf-8")
    imported_modules = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert {"sgs.effects", "sgs.state"} <= imported_modules, "扫描目标可能指错了"
    assert _engine_surface_offenders(source) == []


def test_the_ai_v13_tag_freezes_its_fitted_weights() -> None:
    """票 15 判据 1（真实 tag）：``ai-v13`` 的 69 行 B 表按 tag 字节冻结，不读主树。"""
    loaded = load_version("ai-v13", repo_root=ROOT)
    expected = _git_bytes(ROOT, "show", "ai-v13:src/sgs/agents/weights_data.py")

    assert loaded.weights_frozen is True
    assert loaded.weights_sha256 == hashlib.sha256(expected).hexdigest()
    assert loaded.weights_path == ROOT / "runs" / "ai-versions" / "ai-v13-weights.py"
    assert loaded.weights_path.read_bytes() == expected
    policy = sys.modules[loaded.player_class.__module__].weight_policy
    assert policy is not weight_module
    assert policy.has_fitted_b() is True
    assert len(policy.SHARED_B.rows) == 69
    assert policy.b_weight_cached("斩杀") == 1.002
    assert policy.SHARED_B is not weight_module.SHARED_B
    # 主树可以已经走到下一版（ai-v14）：这里不再断言主树与 ai-v13 同值——冻结副本的
    # 1.002 与 `is not` 的隔离判据已经够；把旧版数值钉在主树上会在每次落新版时假红。


def test_the_ai_v0_tag_needs_no_weights_file_and_reads_no_main_tree() -> None:
    """票 15 的回落（真实 tag）：``ai-v0`` 早于 08b ⇒ 空表、``weights_frozen=False``。"""
    loaded = load_version("ai-v0", repo_root=ROOT)

    assert loaded.weights_frozen is False
    assert loaded.weights_sha256 is None
    assert loaded.weights_path is None


def test_the_ledger_records_the_frozen_weights_manifest() -> None:
    """票 15 点 4：台账的 manifest 字段可机械读（``weights_sha256`` 列 + 该版的值）。"""
    loaded = load_version("ai-v13", repo_root=ROOT)
    ledger = (ROOT / "docs" / "agents" / "ai-versions.md").read_text(encoding="utf-8")

    assert loaded.weights_sha256 is not None
    assert "weights_sha256" in ledger
    assert loaded.weights_sha256 in ledger
    assert "weights_frozen=False" in ledger


SELECT_OPTIONS_DEAL_SEED = 8770129969592996311
"""`derive_sealed_batch("sealed-test-14", 2)` 的第二副：**ai-v0 在这副上撞到 `SELECT_OPTIONS`**
（神姜维【天涛】的座位选择面 ``tiantao:seat``，本次读数 5 次）。字面值照 `BROKEN_SEEDS` 的先例
写死——本组用例判"旧版本 + 打 tag 之后才新增的询问类型"，与当前 HEAD 漂不漂无关。兼容层之前
这副是 `KeyError: <QueryKind.SELECT_OPTIONS: 'SELECT_OPTIONS'>`（票 32 的 446 errors 的单副样本）。

批名 **2026-12 重画过两次**：

1. 旧名 ``sealed-test`` 的第二副原是 ``14777593171243393873``
   （将面 = 荀彧 / 界赵云 / 潘濬 / 界甘宁 / 界黄盖；唯一的缺口是界甘宁【奋威】的
   ``fenwei:seat``，不是界夏侯渊【神速】——后者只是这一类询问的首个载体）。``a3f7f14``
   （袖里乾坤-武将组1，池 129→132 版本 / 87→90 真名）让固定种子的配将面换成标准甘宁 / 孙茹
   以后，整批一个 ``SELECT_OPTIONS`` / ``DISTRIBUTE`` 都不再发。
2. doudizhu 票 01：产品默认牌堆档位从 ``standard_108`` 翻到 ``standard_ex_160`` ⇒ 固定种子的
   **牌堆**换了（不是配将面），``sealed-test-11`` 的第二副（``14897998470341255857``，界张辽
   【突袭】``tuxi:seat``）整批不再发 ``SELECT_OPTIONS`` / ``DISTRIBUTE``（``gaps.total == 0``）。

两次的旧种子都随之退役（理由记在 ``docs/agents/ai-versions.md`` §3 的"测试夹具批"一条）。
"""


def _select_options_query() -> SelectOptionsQuery:
    """真询问：三选项、区间 0..3 ⇒ 空集是**第一条**合法候选（引擎自己的枚举）。"""
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="caocao"), SeatSpec(hero="liubei")],
    )
    context = SelectOptionsContext(
        skill_id="hero.jie_xiahouyuan_mobile.shensu",
        options=("a", "b", "c"),
        min_selected=0,
    )
    actions = legal_actions_for(
        state, 0, QueryKind.SELECT_OPTIONS, answers_seq=7, payload=context
    )
    return SelectOptionsQuery(
        seq=7,
        actor=0,
        timing="TURN_START",
        prompt="请选择若干项（可多选）。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id="hero.jie_xiahouyuan_mobile.shensu",
        options=("a", "b", "c"),
        min_selected=0,
    )


def test_an_unknown_query_kind_is_a_legal_decline_not_a_keyerror() -> None:
    """票 36 的红-绿：冻结副本自己答不了（红），加载器交出的类回一条合法放弃（绿）。

    "红"读的是 ``raw_player_class``（副本原样的类）——兼容层在**加载侧**，副本字节仍是
    ``git show`` 那一份；"绿"读的是 ``player_class``，答案必须**在这一问的候选里**、
    且能过 :func:`sgs.state.parse_action`（合法性由引擎的枚举兜底，不靠兼容层猜）。
    """
    loaded = load_version("ai-v0", repo_root=ROOT)
    query = _select_options_query()

    assert loaded.raw_player_class is not None
    raw = loaded.raw_player_class(ai_stream(1, 0))
    with pytest.raises(KeyError):
        raw.respond(query)

    wrapped = loaded.player_class(ai_stream(1, 0))
    answer = wrapped.respond(query)
    assert answer in query.legal_actions, "放弃答案必须就是引擎枚举出的候选之一"
    assert parse_action(answer) == answer, "放弃答案必须过 parse_action"
    assert (answer.kind, answer.choices) == ("SelectOptions", ())
    # 版本级静态缺口：这两个类型是 ai-v0 打 tag 之后才进仓的（另一个是 DISTRIBUTE）。
    assert {"SELECT_OPTIONS", "DISTRIBUTE"} <= set(loaded.capability_gap_kinds)


def test_the_current_version_is_never_wrapped() -> None:
    """当前版本选路表完整 ⇒ 兼容层不插手（``player_class`` 就是副本原样的类）。"""
    loaded = load_version("HEAD", repo_root=ROOT)

    assert loaded.capability_gap_kinds == ()
    assert loaded.player_class is loaded.raw_player_class


def test_the_old_baseline_finishes_the_deal_that_used_to_crash(tmp_path: Path) -> None:
    """票 36 的验收判据：旧版本 + 未知询问类型 ⇒ ``errors == 0`` 且 ``capability_gaps > 0``。

    批是 ``derive_sealed_batch("sealed-test-14", 2)``（写死两支），第二支就是
    :data:`SELECT_OPTIONS_DEAL_SEED`——神姜维【天涛】的座位选择面 ``tiantao:seat`` 发
    ``SELECT_OPTIONS``；兼容层之前它整副报错，现在跑完、放弃次数只记进 ``capability_gaps``。
    旧批 ``sealed-test-11`` 的退役理由见 :data:`SELECT_OPTIONS_DEAL_SEED` 的注释与
    ``docs/agents/ai-versions.md`` §3。
    """
    assert SELECT_OPTIONS_DEAL_SEED in derive_sealed_batch("sealed-test-14", 2).seeds
    result = run_seal(
        batch="sealed-test-14",
        versions=["ai-v0"],
        deals=2,
        versions_dir=tmp_path / "ai-versions",
    )

    assert result["errors"] == 0, "旧版本的未知询问类型不该再计入 errors"
    gaps = result["capability_gaps"]
    assert gaps["policy"] == "legal_decline+drop_incompatible"
    assert gaps["total"] >= 1
    assert gaps["by_version"]["ai-v0"]["queries"]["SELECT_OPTIONS"] >= 1
    assert {"SELECT_OPTIONS", "DISTRIBUTE"} <= set(gaps["by_version"]["ai-v0"]["kinds"])
    assert isinstance(gaps["incompatible_deals"], dict)
    assert all(isinstance(count, int) and count >= 0 for count in gaps["incompatible_deals"].values())
    assert result["versions"][0]["deals"] == 2


def test_the_ledger_records_the_origin_row_and_the_seed_bands() -> None:
    """spec §2.6 / §7.1：台账首行 = ai-v0，且四类种子带都有登记。"""
    loaded = load_version("ai-v0", repo_root=ROOT)
    ledger = (ROOT / "docs" / "agents" / "ai-versions.md").read_text(encoding="utf-8")

    assert "ai-v0" in ledger
    assert loaded.commit in ledger
    assert loaded.heuristic_sha256 in ledger
    for needle in ("7001–7099", "判决批", "封印批", "趋势"):
        assert needle in ledger, needle


# ---------------------------------------------------------------------------
# 决策 diff：可复算、按询问类型归因（spec §2.3 条件④）
# ---------------------------------------------------------------------------


def _decision(
    index: int, query_kind: str, actor: int, action_kind: str = "Pass", **payload
) -> dict:
    action = {"answers_seq": index + 1, "kind": action_kind}
    action.update(payload)
    return {
        "index": index,
        "kind": query_kind,
        "actor": actor,
        "legal_count": 2,
        "action": action,
    }


def test_identical_decision_sequences_have_no_divergence() -> None:
    decisions = [_decision(0, "PLAY_PHASE", 0), _decision(1, "DODGE", 1)]

    assert diff_decisions(decisions, list(decisions)) is None


def test_the_first_divergence_is_attributed_to_its_query_kind() -> None:
    candidate = [
        _decision(0, "PLAY_PHASE", 0),
        _decision(
            1,
            "DODGE",
            1,
            action_kind="UseCard",
            card={"card_id": 3, "virtual_sources": []},
        ),
        _decision(2, "PLAY_PHASE", 2),
    ]
    baseline = [
        _decision(0, "PLAY_PHASE", 0),
        _decision(1, "DODGE", 1),
        _decision(2, "PLAY_PHASE", 2),
    ]

    divergence = diff_decisions(candidate, baseline)

    assert divergence is not None
    assert divergence.index == 1
    assert divergence.kind == "DODGE"
    assert divergence.actor == 1
    assert divergence.candidate_action["kind"] == "UseCard"
    assert divergence.baseline_action["kind"] == "Pass"


def test_a_truncated_shorter_arm_is_still_a_divergence() -> None:
    """前缀相同但一边提前终局：diff 不能因为 zip 截断而报"没变"。"""
    candidate = [_decision(0, "PLAY_PHASE", 0)]
    baseline = [_decision(0, "PLAY_PHASE", 0), _decision(1, "DODGE", 1)]

    divergence = diff_decisions(candidate, baseline)

    assert divergence is not None
    assert divergence.index == 1
    assert divergence.candidate_action is None


# ---------------------------------------------------------------------------
# cases：D 类用例的机械读数（spec §2.2；票 14 落地 tests/test_ai_cases.py）
# ---------------------------------------------------------------------------

CASES_MODULE = '''\
import pytest


def test_a_real_case_passes():
    assert True


@pytest.mark.xfail(strict=True, reason="已知蠢点 票 24")
def test_a_known_dumb_point_is_still_red():
    assert False


def test_a_regressed_case_fails():
    assert False
'''


def _make_cases_root(tmp_path: Path, source: str) -> Path:
    root = tmp_path / "repo"
    target = root / "tests" / "test_ai_cases.py"
    target.parent.mkdir(parents=True)
    target.write_text(source, encoding="utf-8")
    return root


def test_the_cases_runner_counts_passed_known_red_and_failed(tmp_path: Path) -> None:
    root = _make_cases_root(tmp_path, CASES_MODULE)

    cases = run_cases(root)

    assert cases.measured is True
    assert cases.total == 3
    assert cases.passed == 1
    assert len(cases.failed) == 1
    assert cases.known_red == 1
    assert cases.green is False
    assert cases.to_dict()["failed"] and "regressed" in cases.to_dict()["failed"][0]


def test_a_fully_green_case_module_is_green(tmp_path: Path) -> None:
    root = _make_cases_root(tmp_path, "def test_ok():\n    assert True\n")

    cases = run_cases(root)

    assert cases.measured is True
    assert cases.total == 1
    assert cases.passed == 1
    assert cases.failed == ()
    assert cases.known_red == 0
    assert cases.green is True


def test_a_missing_case_module_is_unmeasured_not_green(tmp_path: Path) -> None:
    root = tmp_path / "empty-repo"
    root.mkdir()

    cases = run_cases(root)

    assert cases.measured is False
    assert cases.green is None
    assert cases.to_dict() == {"total": 0, "passed": 0, "failed": []}


# ---------------------------------------------------------------------------
# §2.8 / §2.9 三档命令：JSON 字段齐备、退出码、A/A 恒空、封印只出聚合
# ---------------------------------------------------------------------------

RESULT_KEYS = {
    "schema",
    "tier",
    "candidate",
    "baseline",
    "anchor",
    "engine_ref",
    "deck_profile",
    "players",
    "mode",
    "seed_batch",
    "design",
    "vs_baseline",
    "vs_anchor",
    "decision_diff",
    "cases",
    "miss_rate",
    "verdict",
    "errors",
    "capability_gaps",
}
"""§2.8 的顶层字段 + 本实现追加的 ``tier`` / ``errors``（均见 `docs/agents/ai-versions.md`）。"""

VERDICT_KEYS = {
    "cases_green",
    "non_inferior",
    "anchor_non_inferior",
    "diff_attributed",
    "human_decision",
}


def _run_ai_eval(*argv: str, with_pythonpath: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if with_pythonpath:
        env["PYTHONPATH"] = str(ROOT / "tools")
    else:
        env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-m", "ai_eval", *argv],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_quick_runs_the_main_entry_point_on_four_deals(tmp_path: Path) -> None:
    """spec §2.9 的最小验收：4 副走完 ``__main__``，JSON / 退出码符合 §2.8。"""
    out = tmp_path / "quick.json"

    completed = _run_ai_eval(
        "quick", "--baseline", "HEAD", "--deals", "4", "--no-cases", "--out", str(out)
    )

    assert completed.returncode == 0, completed.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    head = _git(ROOT, "rev-parse", "HEAD")
    assert payload["schema"] == "sgs.ai_eval.v1"
    assert payload["tier"] == "quick"
    assert payload["candidate"] == {
        "ref": head,
        "heuristic_sha256": hashlib.sha256(
            subprocess.run(
                ["git", "-C", str(ROOT), "show", "HEAD:src/sgs/agents/heuristic.py"],
                capture_output=True,
                check=True,
            ).stdout
        ).hexdigest(),
    }
    assert payload["baseline"]["ref"] == "HEAD"
    assert payload["engine_ref"] == head
    assert payload["deck_profile"] == "standard_ex_160"
    assert payload["players"] == 5
    assert payload["mode"] == "identity"
    assert payload["seed_batch"] == derive_batch(head, 4).to_dict()
    assert sum(payload["seed_batch"]["identity_allocation"].values()) == 4
    assert payload["design"] == {"duplicate_play": True, "per_seat_streams": "ai:<seat>"}
    assert payload["vs_baseline"] is None
    assert payload["vs_anchor"] is None
    # A/A（候选与基线同版本）：决策 diff 恒为空（spec §2.5 的装置无偏判据）
    assert payload["decision_diff"] == {
        "deals_differing": 0,
        "first_divergence_by_kind": {},
        "examples": [],
    }
    assert payload["cases"] == {"total": 0, "passed": 0, "failed": []}
    assert payload["miss_rate"]["unfilled_composite"] is None
    assert payload["errors"] == 0
    assert set(payload) == RESULT_KEYS
    assert set(payload["verdict"]) == VERDICT_KEYS
    assert payload["verdict"]["cases_green"] is None
    assert payload["verdict"]["non_inferior"] is None
    assert payload["verdict"]["anchor_non_inferior"] is None
    assert payload["verdict"]["diff_attributed"] is None
    assert payload["verdict"]["human_decision"] is None


def test_quick_without_pythonpath_fails_loudly() -> None:
    """spec §2.9：``PYTHONPATH=tools`` 漏写 ⇒ ``No module named ai_eval``，不是静默打错版本。"""
    completed = _run_ai_eval("quick", "--baseline", "HEAD", "--deals", "2", with_pythonpath=False)

    assert completed.returncode != 0
    assert "No module named ai_eval" in completed.stderr


def test_promote_publishes_both_paired_comparisons_and_the_five_verdict_fields(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from ai_eval import main

    out = tmp_path / "promote.json"

    code = main(
        [
            "promote",
            "--baseline",
            "HEAD",
            "--anchor",
            "HEAD",
            "--deals",
            "2",
            "--no-cases",
            "--predicted-kind",
            "DODGE",
            "--out",
            str(out),
        ]
    )

    assert code == 0, capsys.readouterr().err
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["tier"] == "promote"
    assert set(payload) == RESULT_KEYS
    assert set(payload["vs_baseline"]) == {
        "win_rate_candidate",
        "win_rate_baseline",
        "diff",
        "ci95",
        "by_identity",
    }
    assert set(payload["vs_anchor"]) == {"diff", "ci95"}
    # A/A：配对差恰为 0，CI 退化成一个点（spec §2.5：装置确定、无偏）
    assert payload["vs_baseline"]["diff"] == 0.0
    assert payload["vs_baseline"]["ci95"] == [0.0, 0.0]
    assert payload["vs_anchor"] == {"diff": 0.0, "ci95": [0.0, 0.0]}
    assert payload["decision_diff"]["deals_differing"] == 0
    assert payload["verdict"]["non_inferior"] is True
    assert payload["verdict"]["anchor_non_inferior"] is True
    assert payload["verdict"]["cases_green"] is None
    assert payload["verdict"]["diff_attributed"] is True  # 空 diff ⊆ 预测集
    assert payload["verdict"]["human_decision"] is None
    assert payload["errors"] == 0


def test_seal_prints_only_aggregate_readings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import ai_eval.cli as cli
    import ai_eval.run as run

    out = tmp_path / "seal.json"
    # sp5-mayunlu-panjun 票 01 / 02（池 98 → 100）后 "sealed-test" 的两副里有一副换到了
    # ai-v0 不认识的 SELECT_OPTIONS 询问（【神速】）⇒ 封印名字重画（判据不变：CLI 只出聚合）。
    # 2026-12-12（全量门禁抓出来的红）：默认池加入张翼【执义】/ 麹义之后，``ai-v0`` 在
    # ``sealed-test-2`` 的第二副上答不了新技能的"转化清单"询问（返回 ``ActivateSkill`` ⇒
    # ``IllegalActionError``）⇒ 那一副不进分母（``deals`` 1 ≠ 2）。按"只换失效的那一颗"
    # 换一批（断言一个字不改）：``sealed-test-1/3/4/5`` 都是两臂各 2/2。
    batch = derive_sealed_batch("sealed-test-1", 2)
    real_run_seal = run.run_seal
    # CLI 不暴露副数（1024 写死，spec §2.4 B）；测试只缩小库参数，其余走真 CLI 路径。
    monkeypatch.setattr(
        cli, "run_seal", lambda **kwargs: real_run_seal(**kwargs, deals=2)
    )

    code = cli.main(
        [
            "seal",
            "--batch",
            "sealed-test-1",
            "--versions",
            "HEAD",
            "ai-v0",
            "--out",
            str(out),
        ]
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["tier"] == "seal"
    assert set(payload) == RESULT_KEYS | {"versions"}
    assert payload["seed_batch"]["kind"] == "sealed"
    assert payload["seed_batch"]["batch"] == "sealed-test-1"
    assert payload["seed_batch"]["sha256"] == batch.sha256
    assert payload["design"] == {"duplicate_play": False, "per_seat_streams": "ai:<seat>"}
    assert payload["candidate"] is None and payload["baseline"] is None
    assert payload["vs_baseline"] is None and payload["vs_anchor"] is None
    assert payload["decision_diff"] is None
    assert set(payload["verdict"]) == VERDICT_KEYS
    assert set(payload["verdict"].values()) == {None}
    versions = payload["versions"]
    assert [entry["ref"] for entry in versions] == ["HEAD", "ai-v0"]
    for entry in versions:
        assert set(entry) == {
            "ref",
            "commit",
            "heuristic_sha256",
            "deals",
            "win_rate",
            "ci95",
            "by_identity",
            "miss_rate",
        }
        assert entry["deals"] == 2
        assert 0.0 <= entry["win_rate"] <= 1.0
        assert entry["ci95"][0] <= entry["win_rate"] <= entry["ci95"][1]
    # 只出聚合：stdout / stderr 都不出现逐种子行，JSON 也不带 games / seeds
    text = captured.out + captured.err
    assert "seed=" not in text
    for seed in batch.seeds:
        assert f"seed={seed}" not in text
    serialized = json.dumps(payload)
    assert '"games"' not in serialized
    assert '"seeds"' not in serialized


def test_the_seal_command_is_fixed_at_1024(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """spec §2.4 B：封印批 1024 副**写死**——CLI 不传副数（库参数只给测试缩小批）。"""
    import ai_eval.cli as cli
    import ai_eval.run as run

    calls: dict[str, object] = {}

    def _fake(**kwargs):
        calls.update(kwargs)
        return {
            "tier": "seal",
            "seed_batch": {"sha256": "0" * 64, "deals": run.SEAL_DEALS, "batch": "sealed-1"},
            "errors": 0,
            "capability_gaps": {"policy": "legal_decline", "total": 0, "by_version": {}},
            "versions": [],
        }

    monkeypatch.setattr(cli, "run_seal", _fake)

    code = cli.main(
        [
            "seal",
            "--batch",
            "sealed-1",
            "--versions",
            "HEAD",
            "ai-v0",
            "--out",
            str(tmp_path / "seal.json"),
        ]
    )

    assert code == 0
    assert "deals" not in calls
    assert run.SEAL_DEALS == 1024


def test_a_run_error_exits_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """用例子进程崩 / 超时是"这次没测成"（退出码 1），不是参数错（2）。"""
    import ai_eval.cli as cli

    def _raise(**kwargs):
        raise AiEvalRunError("D 类用例起不来")

    monkeypatch.setattr(cli, "run_quick", _raise)

    assert cli.main(["quick", "--baseline", "HEAD", "--no-cases"]) == 1


def test_a_batch_with_game_errors_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.9 的第三个退出码：结论不可用（有对局报错 / worker 崩溃）⇒ 1，不是 2。"""
    import ai_eval.cli as cli

    fake = {
        "tier": "quick",
        "seed_batch": {"sha256": "0" * 64, "deals": 1},
        "errors": 1,
        "decision_diff": {"deals_differing": 0, "first_divergence_by_kind": {}},
        "cases": {"passed": 0, "total": 0},
        "candidate": {"ref": "0" * 40},
        "baseline": {"ref": "HEAD"},
        "miss_rate": {"pass_with_options": None},
        "capability_gaps": {"policy": "legal_decline", "total": 0, "by_version": {}},
    }
    monkeypatch.setattr(cli, "run_quick", lambda **kwargs: fake)

    code = cli.main(
        ["quick", "--baseline", "HEAD", "--no-cases", "--out", str(tmp_path / "q.json")]
    )

    assert code == 1


def test_spec_errors_exit_with_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from ai_eval import main

    assert main(["quick", "--baseline", "HEAD", "--deals", "0"]) == 2
    assert "deals" in capsys.readouterr().err

    assert main(["quick", "--baseline", "no-such-tag", "--deals", "2"]) == 2
    assert "no-such-tag" in capsys.readouterr().err

    with pytest.raises(SystemExit) as error:
        main(["quick", "--deals", "2"])
    assert error.value.code == 2


# ---------------------------------------------------------------------------
# 评审修订补的机械面：分类型的漏动作、逐副 diff 计数、空数据的"未测"、
# 用例运行期错误、非空 diff 的真链路、ai-v0 的 import 面（含合成反例）
# ---------------------------------------------------------------------------


def test_miss_counts_are_broken_down_by_query_kind() -> None:
    from ai_eval.misses import KindMisses

    counts = count_misses(
        [
            DecisionFact(kind="DODGE", answered_pass=True, non_pass_legal=True),
            DecisionFact(kind="DODGE", answered_pass=False, non_pass_legal=True),
            DecisionFact(kind="DISCARD", answered_pass=False, non_pass_legal=True),
            DecisionFact(
                kind="PLAY_PHASE",
                answered_pass=False,
                composite_offered=True,
                composite_filled=False,
            ),
        ]
    )

    assert counts.pass_denominator == 3
    assert counts.by_kind["DODGE"] == KindMisses(
        pass_with_options=1, pass_denominator=2
    )
    assert counts.by_kind["DISCARD"] == KindMisses(pass_denominator=1)
    assert counts.by_kind["PLAY_PHASE"] == KindMisses(
        unfilled_composite=1, composite_denominator=1
    )


def test_merging_chunk_counts_keeps_the_per_kind_breakdown() -> None:
    from ai_eval.misses import merge_misses

    first = count_misses(
        [DecisionFact(kind="DODGE", answered_pass=True, non_pass_legal=True)]
    )
    second = count_misses(
        [
            DecisionFact(kind="DODGE", answered_pass=False, non_pass_legal=True),
            DecisionFact(kind="DISCARD", answered_pass=False, non_pass_legal=True),
        ]
    )

    merged = merge_misses(first, second)

    assert merged.pass_with_options == 1
    assert merged.pass_denominator == 3
    assert merged.by_kind["DODGE"].pass_denominator == 2
    assert merged.by_kind["DISCARD"].pass_denominator == 1


def test_decision_diff_counts_every_deal_and_attributes_the_first_divergence() -> None:
    identical = (
        _decision(0, "PLAY_PHASE", 0),
        _decision(1, "DODGE", 1),
    )
    candidate = (
        _decision(0, "PLAY_PHASE", 0),
        _decision(
            1,
            "DODGE",
            1,
            action_kind="UseCard",
            card={"card_id": 3, "virtual_sources": []},
        ),
    )
    baseline = (
        _decision(0, "PLAY_PHASE", 0),
        _decision(1, "DODGE", 1),
    )

    result = decision_diff([(11, identical, identical), (12, candidate, baseline)])

    assert result["deals_differing"] == 1
    assert result["first_divergence_by_kind"] == {"DODGE": 1}
    assert result["examples"] == [
        {
            "seed": 12,
            "index": 1,
            "kind": "DODGE",
            "actor": 1,
            "candidate": candidate[1]["action"],
            "baseline": baseline[1]["action"],
        }
    ]


def test_no_matched_deal_is_unmeasured_not_a_zero_diff() -> None:
    """一副有效配对都没有 ⇒ 显示全部 null；全零会被 non_inferior 读成"没变差"。"""
    comparison = compare_pairs([])

    assert comparison.measured is False
    assert comparison.to_dict() == {
        "win_rate_candidate": None,
        "win_rate_baseline": None,
        "diff": None,
        "ci95": None,
        "by_identity": {},
    }
    assert comparison.anchor_view() == {"diff": None, "ci95": None}


def test_promote_with_no_finished_deal_reports_unmeasured_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真走 run_promote 的装配：四臂全是空结果时五条件不许"真空通过"。"""
    import ai_eval.run as run

    empty = run.ArmRun(label="empty", games=(), miss=run.MissCounts(0, 0, 0, 0))
    monkeypatch.setattr(run, "_run_arm", lambda *args, **kwargs: empty)

    result = run.run_promote(
        baseline="HEAD",
        anchor="HEAD",
        candidate_ref="HEAD",
        deals=4,
        measure_cases=False,
    )

    assert result["vs_baseline"]["diff"] is None
    assert result["vs_anchor"] == {"diff": None, "ci95": None}
    assert result["verdict"]["non_inferior"] is None
    assert result["verdict"]["anchor_non_inferior"] is None
    assert result["verdict"]["diff_attributed"] is None
    assert result["decision_diff"]["deals_differing"] == 0
    assert result["errors"] == 0


def test_an_old_versions_illegal_action_is_a_capability_gap_not_an_error() -> None:
    """票 36 的第二种缺口：旧版返回的动作形状落后于引擎（``IllegalActionError``）。

    这类失败只发生在**旧版本臂**：记 ``incompatible_deals``，从两臂配对里退出，
    但**不进** ``errors`` —— ``errors`` 只数真正的崩溃。
    """
    import ai_eval.run as run

    stale = run.ArmGame(
        seed=11,
        identity=None,
        won=None,
        finished=False,
        # 批量侧的错误串带 seed 前缀（真实形状），兼容层按"含 IllegalActionError"判。
        error="seed=11: IllegalActionError: [IllegalAction] 步骤 seat 的目标 1 不在可选范围内",
    )
    arm = run.ArmRun(
        label="candidate_vs_baseline",
        games=(stale,),
        miss=run.MissCounts(0, 0, 0, 0),
        version_gaps=True,
    )

    assert run._errors([arm]) == 0
    gaps = run._capability_gaps([arm], {})
    assert gaps["incompatible_deals"] == {"candidate_vs_baseline": 1}


def test_a_current_versions_illegal_action_is_still_an_error() -> None:
    """候选臂（版本完整）的非法应答仍是真错误——兼容层不许把真 bug 藏起来。"""
    import ai_eval.run as run

    broken = run.ArmGame(
        seed=12,
        identity=None,
        won=None,
        finished=False,
        error="IllegalActionError: [IllegalAction] 候选臂自己答错了",
    )
    arm = run.ArmRun(
        label="candidate_vs_baseline",
        games=(broken,),
        miss=run.MissCounts(0, 0, 0, 0),
        version_gaps=False,
    )

    assert run._errors([arm]) == 1
    assert run._capability_gaps([arm], {})["incompatible_deals"] == {}


def test_a_case_runner_timeout_is_a_run_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ai_eval.cases as cases_module

    root = _make_cases_root(tmp_path, "def test_ok():\n    assert True\n")

    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="pytest", timeout=1)

    monkeypatch.setattr(cases_module.subprocess, "run", _timeout)

    with pytest.raises(AiEvalRunError) as error:
        cases_module.run_cases(root)

    assert "未结束" in str(error.value)


def _one_shot_deviation(real_class):
    """一个只在**第一次有得选**时故意换答案的启发式子类（其余时刻原样）。

    这样两臂在第一个不同步之前逐条相同，而不同步**一定**出现（候选与基线在同一个询问上
    给了不同答案）；之后回到正常启发式，对局仍会终局。
    """

    class OneShotDeviation(real_class):
        def __init__(self, stream=None):
            super().__init__(stream)
            self._deviated = False

        def respond(self, query):
            action = super().respond(query)
            if not self._deviated and len(query.legal_actions) > 1:
                self._deviated = True
                return next(
                    candidate for candidate in query.legal_actions if candidate != action
                )
            return action

    return OneShotDeviation


def _install_deviating_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 ``deviating`` 臂接到 HEAD 的启发式 + "首次有得选就换答案" 的子类上。

    先抓住**未打补丁**的 ``run.load_version``，补丁只替换模块属性；``_load`` 直接调抓住的
    那一个，故不需要一个只为测试存在的 ``run.load_version_original``。
    """
    import ai_eval.run as run
    from ai_eval.versions import LoadedVersion

    original = run.load_version

    def _load(ref, *, repo_root=None, versions_dir=None):
        if ref != "deviating":
            return original(ref, repo_root=repo_root, versions_dir=versions_dir)
        real = original("HEAD", repo_root=repo_root, versions_dir=versions_dir)
        return LoadedVersion(
            ref="deviating",
            commit=real.commit,
            heuristic_sha256="deviating" * 8,
            path=real.path,
            player_class=_one_shot_deviation(real.player_class),
        )

    monkeypatch.setattr(run, "load_version", _load)


def _run_quick_against_the_deviating_arm(tmp_path: Path) -> dict:
    """2 副：baseline = ``deviating``（HEAD 启发式 + 一次偏离），candidate = HEAD。"""
    import ai_eval.run as run

    return run.run_quick(
        baseline="deviating",
        candidate_ref="HEAD",
        deals=2,
        measure_cases=False,
        versions_dir=tmp_path,
    )


def _assert_a_decision_diff_is_attributed(result: dict, *, label: str) -> None:
    """两臂对比的四条共用断言：errors / ``deals_differing`` / 类型归因 / 首个例子。

    ``label`` 只进失败消息（HEAD 派生批与固定种子批共用同一份判据，票 02）。
    """
    assert result["errors"] == 0, f"{label}：有一副没打完"
    diff = result["decision_diff"]
    assert diff["deals_differing"] >= 1, f"{label}：两臂没有产生决策差异"
    assert diff["first_divergence_by_kind"], f"{label}：非空 diff 必须有类型归因"
    assert diff["examples"][0]["candidate"] != diff["examples"][0]["baseline"], (
        f"{label}：首个例子必须记录两臂的不同应答"
    )


def test_a_deal_with_different_decisions_is_counted_and_attributed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """非空 diff 的真链路：真批次 → 焦点座位决策 → `deals_differing` / 归因。"""
    _install_deviating_arm(monkeypatch)
    result = _run_quick_against_the_deviating_arm(tmp_path)
    _assert_a_decision_diff_is_attributed(result, label="HEAD 派生批")


# ---------------------------------------------------------------------------
# 票 02：固定种子批（不随 HEAD 漂）—— 无懈窗口吞掉上一问应答的那条路
# ---------------------------------------------------------------------------

BROKEN_COMMIT = "9de4b6824730d0c192a9c3eecc45ba574cefc505"
"""出问题的那次提交（`../nullify-provider-gap/spec.md` 的已核事实表）。"""

BROKEN_SEEDS = (7541351177654252955, 12557545414948025534)
"""`derive_batch(BROKEN_COMMIT, 2)` 的字面值：**第二副**触发那条
`NotImplementedError`（界司马懿【反馈】的应答被无懈窗口吞下）。

门禁的判决批按 `derive_batch(HEAD, 2)` 派生 ⇒ 那条 bug 只在撞上的 commit 上现身。
这条用例把种子**写死**，于是"修没修好"与当前 HEAD 无关。
"""


def test_the_fixed_broken_batch_finishes_without_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """固定种子批（不随 HEAD 漂）：与上面那条**跑同一份断言**，只把批次换成固定两副。

    修前：第二副在无懈收集式窗口抛 `NotImplementedError`（`ai_eval` 记 1 副没打完 / 臂，
    共 2 个 errors）；修后：应答被交还给接受它的那一问，正常终局。spec §DoD 第 2 条点名的
    是"`test_a_deal_with_different_decisions_is_counted_and_attributed` 在这批种子上不再报
    error"，故四条断言（errors / diff / 归因 / 首个例子）一条不少地复用，只是批次固定。
    """
    import ai_eval.run as run
    import ai_eval.seeds as seeds_mod

    batch = seeds_mod.derive_batch(BROKEN_COMMIT, 2)
    assert batch.seeds == BROKEN_SEEDS, "固定批的字面值变了：先查 derive_batch 的纪律"

    _install_deviating_arm(monkeypatch)
    monkeypatch.setattr(run, "derive_batch", lambda commit, deals: batch)

    result = _run_quick_against_the_deviating_arm(tmp_path)
    _assert_a_decision_diff_is_attributed(result, label=f"固定种子批 {BROKEN_SEEDS}")
    assert result["seed_batch"]["deals"] == 2


def _engine_surface_offenders(source: str) -> list[str]:
    """旧版启发式里出现 `sgs.effects` / `sgs.state` 之外的 `sgs.*` import 即列名。"""
    tree = ast.parse(source)
    allowed = {"sgs.effects", "sgs.state"}
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("sgs.") and node.module not in allowed:
                offenders.append(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("sgs.") and alias.name not in allowed:
                    offenders.append(alias.name)
    return offenders


def test_the_ai_v0_import_scan_flags_omniscient_imports() -> None:
    """合成反例：扫描本身不是空转（import 形态与 from 形态都要抓）。"""
    red = (
        "import sgs.engine\n"
        "from sgs.skills import CATALOG\n"
        "from sgs.effects import Randomness\n"
    )
    green = "from sgs.effects import Randomness\nfrom sgs.state import Query\n"

    assert set(_engine_surface_offenders(red)) == {"sgs.engine", "sgs.skills"}
    assert _engine_surface_offenders(green) == []

"""票 04 独立审查。使用临时目录、模拟模型与模拟调度，不跑对局、训练或正式批次。
SGS 根目录下 PYTHONPATH=tools:src .venv/bin/python -B -m pytest -q -p no:cacheprovider 本文件
前四项覆盖真实训练入口的控制流，内层计算和正式种子均用替身。
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import eval as ev, ppo, registry, stats, storage

class Injected(Exception):
    pass

@pytest.fixture
def harness(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    source = tmp_path / "source"
    (source / "bc-plus").mkdir(parents=True)
    (source / "bc-plus" / "schedule.json").write_text('{"decision_count": 1}')
    digest = "a"*64
    model = NS(weights_sha256=lambda: digest)
    cache = NS(rows=1, close=lambda: None)
    monkeypatch.setattr(ppo, "line_seed_batch", lambda line: NS(seeds=tuple(range(48)), sha256="c"*64))
    monkeypatch.setattr(ppo, "load_ticket03_models", lambda *a, **k: {"models":{"bc":{"dir":"dummy","sha256":digest}}})
    monkeypatch.setattr(ppo.bc,"configure_single_thread",lambda: None)
    monkeypatch.setattr(ppo.bc,"validate_aux_schedule",lambda *a: None)
    monkeypatch.setattr(ppo.bc,"load_feature_cache",lambda *a,**k: cache)
    monkeypatch.setattr(ppo,"load_model",lambda *a: model)
    monkeypatch.setattr(ppo,"_new_ppo_optimizer",lambda *a: None)
    monkeypatch.setattr(ppo,"optimizer_state_sha256",lambda *a: "b"*64)
    monkeypatch.setattr(ppo,"load_ppo_feature_cache",lambda *a,**k: cache)
    monkeypatch.setattr(ppo,"make_aux_provider",lambda *a,**k: None)
    monkeypatch.setattr(ppo,"train_ppo_on_cache",lambda *a,**k: {"updates":1})
    monkeypatch.setattr(ppo,"save_snapshot_model",lambda *a,**k: {"dir":"mock","sha256":digest})
    monkeypatch.setattr(storage,"git_state",lambda *a,**k: {"commit":"d"*40,"dirty":False})
    monkeypatch.setattr(storage,"environment_summary",lambda *a,**k: {"test":True})
    monkeypatch.setattr(ppo,"discard_block_artifacts",lambda *a,**k: {})
    monkeypatch.setattr(ppo,"PPO_BLOCK_GAMES",2)
    def build(*a,output_dir,**k):
        output_dir.mkdir()
        (output_dir / "manifest.json").write_text("{}")
        return {"rows":1,"candidates":1}
    monkeypatch.setattr(ppo,"build_ppo_feature_cache",build)
    saved = {}
    def save(path,*a,binding,**k):
        saved[str(path)] = {"binding":dict(binding),"optimizer_sha256":"b"*64}
        return saved[str(path)]
    monkeypatch.setattr(ppo,"save_ppo_checkpoint",save)
    monkeypatch.setattr(ppo,"load_ppo_checkpoint",lambda path,**k: {"checkpoint":saved[str(path)],"model":model,"optimizer":None})
    h = NS(path=runs/"synthetic"/"line-manifest.json", blocks=[], evals=[], fail_task=None, fail_dev=None)
    def submit(tasks,*,on_result,**kw):
        i = tasks[0]["games"][0]["game_index"]//2
        h.blocks.append(i)
        count=1 if i==h.fail_task else 2
        result=dict(games_started=count,games_completed=count,task_id=tasks[0]["task_id"],decisions=[{"candidate_count":1}]*count)
        on_result(result)
        if i==h.fail_task:
            raise Injected("task")
        return {"results":[result],"tasks_completed":1}
    monkeypatch.setattr(ppo,"run_ppo_tasks",submit)
    def evaluate(*,completed_blocks,**kw):
        h.evals.append(completed_blocks)
        if completed_blocks==h.fail_dev:
            raise Injected("dev")
        if hasattr(h,"on_dev"):
            h.on_dev(completed_blocks)
        return {"mean_pp":float(completed_blocks)}
    def invoke(**kw):
        return ppo.run_ppo_line(line="ppo-1",bc_run_dir=source,run_root=runs,run_name="synthetic",
                 ledger_root=tmp_path/"ledger",checkpoint_evaluator=evaluate,
                 planned_seconds=18000,cap_seconds=28800,planned_remaining_seconds=0,**kw)
    h.run=invoke
    h.ledger_root=tmp_path/"ledger"
    h.resume=lambda **kw: invoke(resume=True,allow_rerun=True,rerun_reason="isolated synthetic fault test",**kw)
    return h

def test_normal(harness):
    h=harness
    assert h.run()["status"]=="completed"
    assert h.evals==[4,8,12,16,20,24]

def test_explicit_restart_first_block(harness):
    h=harness
    h.fail_task=0
    with pytest.raises(Injected,match="task"):
        h.run()
    h.fail_task=None
    h.resume()
    assert h.blocks[:2]==[0,0]

def test_cannot_skip_failed_dev(harness):
    h=harness
    h.fail_dev=4
    with pytest.raises(Injected,match="dev"):
        h.run()
    h.fail_dev=None
    try:
        h.resume()
    except ppo.PPOError:
        pass
    assert h.blocks==[0,1,2,3] or h.evals[:2]==[4,4], (h.evals,h.blocks)

def test_resume_after_partial_block_requires_explicit_rerun(harness):
    h=harness
    h.fail_task=1
    with pytest.raises(Injected,match="task"):
        h.run()
    h.fail_task=None
    try:
        h.run(resume=True)
    except (ppo.PPOError,storage.StorageError):
        pass
    assert h.blocks==[0,1], "the failed dispatch should not be replayed without permission"

def test_direct_counts_relative_farmer_position(monkeypatch):
    # 仅用 4 个假座次，总是交替优先分配两个农民位置。
    def facts(seed):
        return {"landlord_seat":seed%2,"seat_positions":("landlord","first_farmer","second_farmer")
            if seed%2==0 else ("second_farmer","landlord","first_farmer")}
    monkeypatch.setattr(ev,"whiteboard_facts",facts)
    positions=[facts(i)["seat_positions"][ev.direct_deal_seats(i,i)["v16_seat"]] for i in range(4)]
    assert positions.count("first_farmer")==positions.count("second_farmer"),positions

def test_nested_eval_charged_once(harness,monkeypatch):
    # 模拟评测在父训练调用内用时 10 秒，子评测独立写账。
    h=harness
    clock=NS(now=0.0)
    monkeypatch.setattr(ppo,"time",NS(perf_counter=lambda:clock.now))
    ledger=storage.ExecutionLedger(h.ledger_root)
    def dev(completed):
        handle=ledger.begin(identity={"block":completed},stage="dev-checkpoint",
            run_name="fake-dev",run_dir=h.path.parent,planned_seconds=300,cap_seconds=600)
        clock.now+=10
        ledger.finish(handle,status="completed",wall_seconds=10)
    h.on_dev=dev
    h.run(max_blocks=4)
    assert ledger.committed_seconds()==pytest.approx(10), "10s 评测在累计预算中只能记一次"

@pytest.fixture
def eval_pair(tmp_path,monkeypatch):
    # 用两个假种子和模拟返回行走高层入口，禁止游戏驱动。
    root=tmp_path/"runs"
    root.mkdir()
    monkeypatch.setattr(ev,"_seed_batch",lambda name:NS(seeds=(0,1),sha256="1"*64))
    monkeypatch.setattr(storage,"git_state",lambda *a,**k: {"commit":"d"*40,"dirty":False})
    monkeypatch.setattr(storage,"environment_summary",lambda *a,**k: {"test":True})
    monkeypatch.setattr(ppo.bc,"configure_single_thread",lambda:None)
    monkeypatch.setattr(ppo,"load_ticket03_models",lambda *a,**k: {"models":{
        "bc":{"dir":"dummy","sha256":"a"*64},"bc_plus":{"dir":"other","sha256":"b"*64}}})
    calls=[]
    def evaluate(*,arms,seeds,on_result,**kw):
        calls.append(set(arms))
        rows=[dict(seed=seed,arm=name,focus_seat=0,non_focus_policy="ai-v16",
            non_focus_seats=[1,2],role="landlord" if seed==0 else "farmer",
            position="landlord" if seed==0 else "second_farmer",
            policy_version=spec["policy_version"],weights_sha256=spec["sha256"],
            outcome="win",metrics={},queries_by_kind={}) for seed in seeds for name,spec in arms.items()]
        on_result(dict(games_started=len(rows),games_completed=len(rows)))
        return dict(scheduler=dict(tasks_completed=1,tasks_total=1),rows=rows)
    monkeypatch.setattr(ev,"evaluate_arms",evaluate)
    kw=dict(run_root=root,ledger_root=tmp_path/"ledger",planned_remaining_seconds=0)
    base=ev.run_development_baseline(bc_run_dir="fake",**kw)
    path=Path(base["games_file"]["path"])
    def checkpoint():
        return ev.run_development_checkpoint(line="ppo-1",completed_blocks=4,checkpoint_dir="fake",
            policy_version="v",weights_sha256="c"*64,baseline_rows_path=path,resamples=10,**kw)
    return calls,path,checkpoint

def test_dev_baseline_intact(eval_pair):
    calls,path,checkpoint=eval_pair
    assert checkpoint()["summary"]["checkpoints"][0]["mean_pp"]==0.0
    assert len(calls)==2

def test_dev_baseline_tamper_rejected_before_dispatch(eval_pair):
    calls,path,checkpoint=eval_pair
    rows=[json.loads(line) for line in path.read_text().splitlines()]
    next(row for row in rows if row["arm"]=="bc")["outcome"]="loss"
    path.write_text("".join(storage.canonical_json(row)+chr(10) for row in rows))
    try:
        result=checkpoint()
    except (ev.EvaluationError,storage.StorageError,ppo.PPOError):
        assert len(calls)==1, "缓存基线变化必须在派发新评测前拒绝"
    else:
        pytest.fail("修改一条 BC 胜负后仍得到有效选模分数 "+str(result["summary"]["checkpoints"][0]["mean_pp"])+"pp")

def test_direct_both_sides_and_paired_delta():
    # 每副各一胜一负，PPO 胜率 50%，BC 胜率 50%，差值 0pp。
    rows=[dict(line="ppo-1",deal_index=i,seed=i,game=k,
               ppo_outcome="win" if k==1 else "loss",bc_outcome="loss" if k==1 else "win")
          for i in (0,1) for k in (1,2)]
    summary=ev.summarize_direct(rows,lines=("ppo-1",),resamples=10)["lines"]["ppo-1"]
    def pairs(x):
        if isinstance(x,dict):
            if "mean_pp" in x and "ci95_pp" in x:
                yield (x["mean_pp"],tuple(x["ci95_pp"]))
            for v in x.values():
                yield from pairs(v)
    observed=set(pairs(summary))
    assert (50,(50,50)) in observed, "原始 PPO 胜率"
    assert (0,(0,0)) in observed, "需另报相对 BC 的配对差和区间，用项目既有 mean_pp、ci95_pp 字段"


# ---------------------------------------------------------------------------
# 本次复审额外补的合成集成测试（不跑对局 / 不读 D 盘 / 不消耗种子）
# ---------------------------------------------------------------------------


def test_block_game_rows_duplicate_missing_rejected(monkeypatch):
    """总数不变但重复一局并漏一局，必须因逐局账本被拒绝。"""
    monkeypatch.setattr(ppo, "PPO_BLOCK_GAMES", 2)
    batch = NS(seeds=(101, 202), sha256="b" * 64)
    specs = ppo.line_block_game_specs("ppo-1", 0, batch=batch)
    task = {
        "task_id": "train/0000/00000",
        "group": "train",
        "games": specs,
        "model": {"dir": "m", "sha256": "m" * 64},
        "frozen_models": {},
        "policy_version": "pv",
    }
    rows = [
        {
            "seed": int(spec["seed"]),
            "game_index": int(spec["game_index"]),
            "learning_seat": int(spec["learning_seat"]),
            "frozen_seat": spec.get("frozen_seat"),
            "frozen_snapshot": spec.get("frozen_snapshot"),
            "frozen_policy_version": None,
            "frozen_weights_sha256": None,
            "policy_version": "pv",
            "policy_weights_sha256": "m" * 64,
            "outcome": "win",
            "teacher_only": False,
            "metrics": {"learning_decisions": 0, "frozen_decisions": 0},
            "queries_by_kind": {},
        }
        for spec in specs
    ]

    def result(rows_for_result):
        return {
            "task_id": task["task_id"],
            "status": "complete",
            "group": "train",
            "games_started": 2,
            "games_completed": 2,
            "game_rows": rows_for_result,
            "decisions": [],
            "elapsed_seconds": 0.0,
            "peak_rss_mib": 0.0,
        }

    good = ppo._validate_block_game_results(
        task_results=[result(rows)],
        tasks=[task],
        block_index=0,
        line="ppo-1",
        batch=batch,
    )
    assert good["strict"] is True
    assert good["group_counts"] == {"B": 2}
    assert len(good["game_rows"]) == 2
    with pytest.raises(ppo.PPOError):
        ppo._validate_block_game_results(
            task_results=[result([rows[0], rows[0]])],
            tasks=[task],
            block_index=0,
            line="ppo-1",
            batch=batch,
        )


def test_line_completed_artifacts_verifies_game_ledger(tmp_path, monkeypatch):
    """恢复时逐块复核 checkpoint / 块报告 / 摘要 / 逐局账本 / 紧凑账本。"""
    monkeypatch.setattr(ppo, "PPO_BLOCK_GAMES", 2)
    batch = NS(seeds=(101, 202), sha256="b" * 64)
    monkeypatch.setattr(ppo, "line_seed_batch", lambda line: batch)
    specs = ppo.line_block_game_specs("ppo-1", 0, batch=batch)
    behavior_sha = "u" * 64
    behavior_policy = f"ppo-1-b0000-{behavior_sha[:12]}"
    after_policy = "ppo-1-a0000-" + "w" * 12
    weights_after = "w" * 64
    optimizer = "o" * 64
    run_dir = tmp_path / "line"
    block_dir = run_dir / "blocks" / "block-0000-inv-01"
    block_dir.mkdir(parents=True)
    rows = [
        {
            "schema_version": 1,
            "line": "ppo-1",
            "block_index": 0,
            "task_id": "train/0000/00000",
            "game_index": int(spec["game_index"]),
            "seed": int(spec["seed"]),
            "learning_seat": int(spec["learning_seat"]),
            "frozen_seat": None,
            "frozen_snapshot": None,
            "frozen_policy_version": None,
            "frozen_weights_sha256": None,
            "group": "B",
            "outcome": "win",
            "policy_version": behavior_policy,
            "policy_weights_sha256": behavior_sha,
            "learning_decisions": 0,
            "frozen_decisions": 0,
            "metrics": {"learning_decisions": 0},
            "queries_by_kind": {},
        }
        for spec in specs
    ]
    game_ledger = ppo._write_game_ledger(block_dir / "games.jsonl", rows)
    compact_path = block_dir / "ledger.jsonl.gz"
    compact_path.write_bytes(b"")
    compact = {
        "schema_version": 1,
        "kind": "ppo_compact_ledger",
        "path": str(compact_path),
        "count": 0,
        "bytes": 0,
        "sha256": storage.sha256_file(compact_path),
        "binding": {},
    }
    cache_path = block_dir / "cache-manifest.json"
    cache_path.write_text(storage.canonical_json({"rows": 0, "candidates": 0}))
    cache_sha = storage.sha256_file(cache_path)
    block_digest = storage.sha256_text(
        storage.canonical_json(
            ppo._block_digest_payload(
                line="ppo-1",
                batch_name="neural-ppo-1",
                batch_seeds_sha256=batch.sha256,
                block_index=0,
                behavior_policy_version=behavior_policy,
                policy_version=after_policy,
                weights_before=behavior_sha,
                weights_after=weights_after,
                cache_manifest_sha256=cache_sha,
                cache_manifest_copy_sha256=cache_sha,
                game_ledger_sha256=game_ledger["sha256"],
                group_counts={"B": 2},
                update={"updates": 1},
            )
        )
    )
    block_report = {
        "line": "ppo-1",
        "block_index": 0,
        "completed_blocks": 1,
        "games": 2,
        "weights_after": weights_after,
        "policy_version": after_policy,
        "behavior_policy_version": behavior_policy,
        "weights_before": behavior_sha,
        "cache_manifest_sha256": cache_sha,
        "cache_manifest_copy_sha256": cache_sha,
        "game_ledger_sha256": game_ledger["sha256"],
        "game_groups": {"B": 2},
        "game_ledger": game_ledger,
        "game_validation_strict": True,
        "update": {"updates": 1},
        "block_digest_sha256": block_digest,
        "compact_ledger": compact,
    }
    report_path = block_dir / "block-report.json"
    report_path.write_text(storage.canonical_json(block_report))
    binding = registry.checkpoint_binding(
        weights_sha256=weights_after,
        optimizer_sha256=optimizer,
        batch_seeds_sha256=batch.sha256,
        completed_blocks=1,
        completed_blocks_digest=registry.completed_blocks_digest([block_digest]),
        policy_version=after_policy,
    )
    binding.update(
        {"line": "ppo-1", "batch": "neural-ppo-1", "protocol": "ticket04-ppo-line-v1"}
    )
    checkpoint_dir = run_dir / "checkpoints" / "block-0000"
    checkpoint_dir.mkdir(parents=True)
    checkpoint = {
        "weights_sha256": weights_after,
        "optimizer_sha256": optimizer,
        "binding": binding,
    }
    entry = {
        "dir": str(checkpoint_dir),
        "block_dir": str(block_dir),
        "weights_sha256": weights_after,
        "optimizer_sha256": optimizer,
        "policy_version": after_policy,
        "binding": binding,
        "block_report_sha256": storage.sha256_file(report_path),
    }
    manifest = {
        "line": "ppo-1",
        "batch": "neural-ppo-1",
        "batch_seeds_sha256": batch.sha256,
        "bc_weights_sha256": behavior_sha,
        "completed_blocks": 1,
        "block_digests": [block_digest],
        "checkpoints": {"0": entry},
        "snapshots": {},
        "dev_history": [],
        "best_checkpoint": None,
    }
    monkeypatch.setattr(
        ppo, "load_ppo_checkpoint", lambda path, **k: {"checkpoint": checkpoint}
    )
    ppo._verify_line_completed_artifacts(
        manifest,
        run_dir=run_dir,
        line="ppo-1",
        batch_name="neural-ppo-1",
        batch_seeds_sha256=batch.sha256,
        completed_blocks=1,
    )
    (block_dir / "games.jsonl").write_text(
        (block_dir / "games.jsonl").read_text() + "\n"
    )
    with pytest.raises(ppo.PPOError):
        ppo._verify_line_completed_artifacts(
            manifest,
            run_dir=run_dir,
            line="ppo-1",
            batch_name="neural-ppo-1",
            batch_seeds_sha256=batch.sha256,
            completed_blocks=1,
        )


def test_frozen_optimizer_config_rejects_tamper():
    model = NS(parameters={"w1": None, "w2": None})
    manifest = {
        "lr": ppo.PPO_LR,
        "weight_decay": ppo.PPO_WEIGHT_DECAY,
        "betas": list(ppo.PPO_ADAMW_BETAS),
        "eps": ppo.PPO_ADAMW_EPS,
        "max_grad_norm": ppo.PPO_MAX_GRAD_NORM,
        "parameters": ["w1", "w2"],
    }
    config = ppo._validate_frozen_optimizer_config(manifest, model)
    assert config["lr"] == ppo.PPO_LR
    for field, value in (
        ("lr", 0.03),
        ("weight_decay", 0.1),
        ("eps", 1e-4),
        ("max_grad_norm", 10.0),
        ("betas", [0.8, 0.99]),
        ("parameters", ["w1"]),
    ):
        bad = dict(manifest)
        bad[field] = value
        with pytest.raises(ppo.PPOError):
            ppo._validate_frozen_optimizer_config(bad, model)


def test_line_lock_rejects_concurrent_resume(tmp_path):
    run_dir = tmp_path / "line"
    run_dir.mkdir()
    fd = ppo._acquire_line_lock(run_dir)
    try:
        with pytest.raises(ppo.PPOError):
            ppo._acquire_line_lock(run_dir)
    finally:
        ppo._release_line_lock(fd)
    fd2 = ppo._acquire_line_lock(run_dir)
    ppo._release_line_lock(fd2)


def test_dirty_worktree_rejected(harness, monkeypatch):
    monkeypatch.setattr(
        storage,
        "git_state",
        lambda *a, **k: {"commit": "d" * 40, "dirty": True},
    )
    with pytest.raises(ppo.PPOError, match="dirty"):
        harness.run()


def test_formal_model_resolution_requires_line_manifests(tmp_path, monkeypatch):
    env = {"test": True}
    code = "c" * 40
    env_sha = storage.sha256_text(storage.canonical_json(env))
    monkeypatch.setattr(storage, "git_state", lambda *a, **k: {"commit": code, "dirty": False})
    monkeypatch.setattr(storage, "environment_summary", lambda *a, **k: env)

    def best(path, line):
        return {
            "model": {
                "dir": str(tmp_path / line / "model"),
                "sha256": "a" * 64,
                "policy_version": "v",
            },
            "code_commit": code,
            "environment_sha256": env_sha,
        }

    monkeypatch.setattr(ppo, "best_checkpoint_model_from_line", best)
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(line_run_dirs=None, ppo_models=None)
    models = ev._resolve_formal_ppo_models(
        line_run_dirs={"ppo-1": "r1", "ppo-2": "r2"}, ppo_models=None
    )
    assert set(models) == {"ppo-1", "ppo-2"}
    supplied = {
        line: {"dir": models[line]["dir"], "sha256": "z" * 64, "policy_version": "v"}
        for line in models
    }
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(
            line_run_dirs={"ppo-1": "r1", "ppo-2": "r2"}, ppo_models=supplied
        )
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": code, "dirty": True}
    )
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(
            line_run_dirs={"ppo-1": "r1", "ppo-2": "r2"}, ppo_models=None
        )


def _make_line_manifest(
    root,
    *,
    dev_values,
    completed_blocks,
    status,
    omit=(),
):
    run_dir = Path(root) / "line"
    run_dir.mkdir(parents=True)
    batch_sha = "b" * 64
    weights = "w" * 64
    optimizer = "o" * 64
    checkpoint_dir = Path(root) / "checkpoint"
    model_dir = checkpoint_dir / "model"
    model_dir.mkdir(parents=True)
    (model_dir / "manifest.json").write_text(
        storage.canonical_json({"weights_sha256": weights})
    )
    block_digests = [
        storage.sha256_text(f"block-{index}") for index in range(completed_blocks)
    ]
    checkpoints = {}
    dev_history = []
    dev_results = {}
    for cp in ppo.PPO_DEV_CHECKPOINT_BLOCKS:
        if cp > completed_blocks or cp in omit:
            continue
        policy = f"ppo-1-a{cp - 1:04d}-{weights[:12]}"
        binding = registry.checkpoint_binding(
            weights_sha256=weights,
            optimizer_sha256=optimizer,
            batch_seeds_sha256=batch_sha,
            completed_blocks=cp,
            completed_blocks_digest=registry.completed_blocks_digest(
                block_digests[:cp]
            ),
            policy_version=policy,
        )
        binding.update(
            {"line": "ppo-1", "batch": "neural-ppo-1", "protocol": "ticket04-ppo-line-v1"}
        )
        checkpoint_entry = {
            "dir": str(checkpoint_dir),
            "weights_sha256": weights,
            "optimizer_sha256": optimizer,
            "policy_version": policy,
            "binding": binding,
        }
        checkpoints[str(cp - 1)] = checkpoint_entry
        value = float(dev_values[cp])
        dev_history.append({"checkpoint": cp, "mean_pp": value})
        _metric, dev_entry = ppo._dev_result_entry(
            line="ppo-1",
            completed_blocks=cp,
            batch_seeds_sha256=batch_sha,
            checkpoint_entry=checkpoint_entry,
            payload={"mean_pp": value},
        )
        dev_results[str(cp)] = dev_entry
    values = [float(item["mean_pp"]) for item in dev_history]
    best_position = stats.select_best_checkpoint(values) if values else 0
    best_checkpoint = int(dev_history[best_position]["checkpoint"]) if dev_history else None
    manifest = {
        "line": "ppo-1",
        "batch": "neural-ppo-1",
        "batch_seeds_sha256": batch_sha,
        "status": status,
        "completed_blocks": completed_blocks,
        "block_in_progress": None,
        "pending_dev_checkpoint": None,
        "block_digests": block_digests,
        "checkpoints": checkpoints,
        "snapshots": {},
        "dev_history": dev_history,
        "dev_results": dev_results,
        "best_checkpoint": best_checkpoint,
        "status_detail": (
            {
                "stop": True,
                "stop_reason": "consecutive_below_threshold",
                "best_index": best_checkpoint,
            }
            if status == "early_stopped"
            else None
        ),
        "code_commit": "c" * 40,
        "environment_sha256": "e" * 64,
    }
    return manifest, run_dir


def test_best_checkpoint_binds_history_and_weights(tmp_path, monkeypatch):
    manifest, run_dir = _make_line_manifest(
        tmp_path,
        dev_values={4: 0.0, 8: 1.0, 12: 2.0, 16: 3.0, 20: 4.0, 24: 5.0},
        completed_blocks=24,
        status="completed",
    )
    manifest_path = run_dir / "line-manifest.json"
    manifest_path.write_text(storage.canonical_json(manifest))
    monkeypatch.setattr(ppo, "_verify_line_completed_artifacts", lambda *a, **k: None)
    info = ppo.best_checkpoint_model_from_line(run_dir, "ppo-1")
    assert info["best_checkpoint"] == 24
    assert info["model"]["sha256"] == "w" * 64
    bad = dict(manifest)
    bad["best_checkpoint"] = 4
    manifest_path.write_text(storage.canonical_json(bad))
    with pytest.raises(ppo.PPOError):
        ppo.best_checkpoint_model_from_line(run_dir, "ppo-1")


def test_line_final_eligibility_cases(tmp_path):
    legal_early, _run_dir = _make_line_manifest(
        tmp_path / "early",
        dev_values={4: 0.0, 8: -6.0, 12: -7.0},
        completed_blocks=12,
        status="early_stopped",
    )
    eligibility = ppo._validate_line_final_eligibility(
        legal_early, line="ppo-1", batch_seeds_sha256="b" * 64
    )
    assert eligibility["best_checkpoint"] == 4
    missing = _make_line_manifest(
        tmp_path / "missing",
        dev_values={4: 0.0, 8: 1.0, 12: 2.0, 16: 3.0, 20: 4.0, 24: 5.0},
        completed_blocks=24,
        status="completed",
        omit=(12,),
    )[0]
    with pytest.raises(ppo.PPOError):
        ppo._validate_line_final_eligibility(
            missing, line="ppo-1", batch_seeds_sha256="b" * 64
        )
    fake_early, _run_dir = _make_line_manifest(
        tmp_path / "fake-early",
        dev_values={4: 0.0, 8: 1.0},
        completed_blocks=8,
        status="early_stopped",
    )
    with pytest.raises(ppo.PPOError):
        ppo._validate_line_final_eligibility(
            fake_early, line="ppo-1", batch_seeds_sha256="b" * 64
        )
    truncated = _make_line_manifest(
        tmp_path / "truncated",
        dev_values={4: 0.0},
        completed_blocks=4,
        status="completed",
    )[0]
    with pytest.raises(ppo.PPOError):
        ppo._validate_line_final_eligibility(
            truncated, line="ppo-1", batch_seeds_sha256="b" * 64
        )


@pytest.fixture
def eval_context(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    root.mkdir()
    monkeypatch.setattr(ev, "_seed_batch", lambda name: NS(seeds=(0, 1), sha256="1" * 64))
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "d" * 40, "dirty": False}
    )
    monkeypatch.setattr(storage, "environment_summary", lambda *a, **k: {"test": True})
    monkeypatch.setattr(ppo.bc, "configure_single_thread", lambda: None)
    monkeypatch.setattr(
        ppo,
        "load_ticket03_models",
        lambda *a, **k: {
            "models": {
                "bc": {"dir": "dummy", "sha256": "a" * 64},
                "bc_plus": {"dir": "other", "sha256": "b" * 64},
            }
        },
    )
    calls = []

    def evaluate(*, arms, seeds, on_result, **kw):
        calls.append(set(arms))
        rows = [
            dict(
                seed=seed,
                arm=name,
                focus_seat=0,
                non_focus_policy="ai-v16",
                non_focus_seats=[1, 2],
                role="landlord" if seed == 0 else "farmer",
                position="landlord" if seed == 0 else "second_farmer",
                policy_version=spec["policy_version"],
                weights_sha256=spec["sha256"],
                outcome="win",
                metrics={},
                queries_by_kind={},
            )
            for seed in seeds
            for name, spec in arms.items()
        ]
        on_result(dict(games_started=len(rows), games_completed=len(rows)))
        return dict(
            scheduler=dict(tasks_completed=1, tasks_total=1), rows=rows
        )

    monkeypatch.setattr(ev, "evaluate_arms", evaluate)
    kw = dict(run_root=root, ledger_root=tmp_path / "ledger", planned_remaining_seconds=0)
    base = ev.run_development_baseline(bc_run_dir="fake", **kw)
    baseline_path = Path(base["games_file"]["path"])
    reports = {
        completed: ev.run_development_checkpoint(
            line="ppo-1",
            completed_blocks=completed,
            checkpoint_dir="fake",
            policy_version="v",
            weights_sha256="c" * 64,
            baseline_rows_path=baseline_path,
            resamples=10,
            **kw,
        )
        for completed in (4, 12, 24)
    }
    return NS(
        root=root,
        ledger_root=tmp_path / "ledger",
        baseline_path=baseline_path,
        report=reports[4],
        reports=reports,
        calls=calls,
    )


def test_dev_checkpoint_recover_reuses_verified_report(eval_context):
    before = len(eval_context.calls)
    evaluator = ev.DevCheckpointEvaluator(
        baseline_rows_path=eval_context.baseline_path,
        run_root=eval_context.root,
        ledger_root=eval_context.ledger_root,
        planned_remaining_seconds={4: 100.0},
    )
    payload = evaluator.recover(
        line="ppo-1",
        block_index=3,
        completed_blocks=4,
        checkpoint_dir="fake",
        checkpoint_binding={"weights_sha256": "c" * 64},
        policy_version="v",
    )
    assert payload is not None
    assert payload["mean_pp"] == 0.0
    assert len(eval_context.calls) == before, "验真复用不能再派发评测"


def test_dev_checkpoint_recover_first_middle_last(eval_context):
    before = len(eval_context.calls)
    evaluator = ev.DevCheckpointEvaluator(
        baseline_rows_path=eval_context.baseline_path,
        run_root=eval_context.root,
        ledger_root=eval_context.ledger_root,
    )
    for completed in (4, 12, 24):
        payload = evaluator.recover(
            line="ppo-1",
            block_index=completed - 1,
            completed_blocks=completed,
            checkpoint_dir="fake",
            checkpoint_binding={"weights_sha256": "c" * 64},
            policy_version="v",
        )
        assert payload is not None
        assert payload["mean_pp"] == 0.0
    assert len(eval_context.calls) == before


def test_dev_checkpoint_recover_rejects_tampered_games(eval_context):
    path = Path(eval_context.report["games_file"]["path"])
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["outcome"] = "loss"
    path.write_text(
        "".join(storage.canonical_json(row) + "\n" for row in rows)
    )
    evaluator = ev.DevCheckpointEvaluator(
        baseline_rows_path=eval_context.baseline_path,
        run_root=eval_context.root,
        ledger_root=eval_context.ledger_root,
    )
    with pytest.raises(ev.EvaluationError):
        evaluator.recover(
            line="ppo-1",
            block_index=3,
            completed_blocks=4,
            checkpoint_dir="fake",
            checkpoint_binding={"weights_sha256": "c" * 64},
            policy_version="v",
        )


def test_value_diagnostics_by_role_and_resolution():
    rows = []
    for seed, role, position in ((0, "landlord", "landlord"), (1, "farmer", "second_farmer")):
        for arm in ev.FINAL_ARMS:
            outcome = "win" if arm in ("ppo-1", "ppo-2") else "loss"
            rows.append(
                {
                    "seed": seed,
                    "arm": arm,
                    "outcome": outcome,
                    "role": role,
                    "position": position,
                    "focus_seat": 0,
                    "non_focus_policy": "ai-v16",
                    "non_focus_seats": [1, 2],
                    "value_stats": ev._value_stats_for_game([0.5, 0.5], outcome),
                }
            )
    summary = ev.summarize_final(rows, guardrail_status="not_triggered", resamples=10)
    assert summary["value_diagnostics"]["available"] is True
    assert set(summary["value_diagnostics"]["by_role"]) == {"landlord", "farmer"}
    assert summary["value_diagnostics"]["overall"]["n"] == 16
    comparison = summary["role_risk"]["groups"]["landlord"]["comparisons"]["ppo_minus_bc"]
    assert "variance_pp2" in comparison
    assert "standard_error_pp" in comparison
    assert summary["resolution"]["target_pp"] == 2.0
    assert "448" in summary["resolution"]["note"]
    assert "票 03" in summary["resolution"]["note"]


def test_direct_seed_and_seat_swap_validated_by_actual_rows():
    seeds = (0, 1)
    plan = ev.direct_game_plan(seeds, ("ppo-1",))
    rows = []
    for item in plan:
        facts = ev.whiteboard_facts(int(item["seed"]))
        ppo_outcome = "win" if item["game"] == 1 else "loss"
        rows.append(
            {
                "seed": int(item["seed"]),
                "deal_index": int(item["deal_index"]),
                "line": item["line"],
                "game": int(item["game"]),
                "ppo_seat": int(item["ppo_seat"]),
                "bc_seat": int(item["bc_seat"]),
                "v16_seat": int(item["v16_seat"]),
                "ppo_role": facts["seat_roles"][int(item["ppo_seat"])],
                "bc_role": facts["seat_roles"][int(item["bc_seat"])],
                "v16_role": facts["seat_roles"][int(item["v16_seat"])],
                "ppo_position": facts["seat_positions"][int(item["ppo_seat"])],
                "bc_position": facts["seat_positions"][int(item["bc_seat"])],
                "ppo_policy_version": "pv",
                "ppo_weights_sha256": "p" * 64,
                "bc_policy_version": "bv",
                "bc_weights_sha256": "b" * 64,
                "ppo_outcome": ppo_outcome,
                "bc_outcome": "loss" if ppo_outcome == "win" else "win",
            }
        )
    completed = ev._validated_direct_deals(
        rows,
        seed_tuple=seeds,
        lines={"ppo-1": {"sha256": "p" * 64, "policy_version": "pv"}},
        bc_spec={"sha256": "b" * 64, "policy_version": "bv"},
        label="direct",
    )
    assert completed == [0, 1]
    bad = [dict(row) for row in rows]
    bad[0]["seed"] = 999
    with pytest.raises(ev.EvaluationError):
        ev._validated_direct_deals(
            bad,
            seed_tuple=seeds,
            lines={"ppo-1": {"sha256": "p" * 64, "policy_version": "pv"}},
            bc_spec={"sha256": "b" * 64, "policy_version": "bv"},
            label="direct",
        )


def test_ticket03_sensitivity_reference(tmp_path):
    path = tmp_path / "reference" / "results.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "summary": {
                    "n_deals": 1000,
                    "comparisons": {
                        "bc_plus_minus_bc": {
                            "mean_pp": 0.7,
                            "ci95_pp": [-1.2, 2.6],
                            "n": 1000,
                            "resamples": 10000,
                            "seed": 20261220,
                        }
                    },
                }
            }
        )
    )
    sensitivity = ev._ticket03_sensitivity_reference(tmp_path)
    assert sensitivity["label"] == "ticket03_reference_sensitivity_only"
    assert sensitivity["n_games"] == 2000
    assert sensitivity["bc_plus_minus_bc"]["mean_pp"] == 0.7
    assert "448" in sensitivity["note"]


def test_dynamic_checkpoint_budget_mapping(monkeypatch):
    captured = []

    def fake(**kwargs):
        captured.append(kwargs)
        return {
            "summary": {
                "checkpoints": [
                    {"arm": "ppo-1-4k", "mean_pp": 0.0, "ci95_pp": [0.0, 0.0]}
                ]
            }
        }

    monkeypatch.setattr(ev, "run_development_checkpoint", fake)
    evaluator = ev.DevCheckpointEvaluator(
        baseline_rows_path="baseline.jsonl",
        planned_remaining_seconds={4: 123.0, 8: 45.0},
    )
    payload = evaluator(
        line="ppo-1",
        block_index=3,
        completed_blocks=4,
        checkpoint_dir="ckpt",
        checkpoint_binding={"weights_sha256": "w" * 64},
        policy_version="v",
    )
    assert captured[0]["planned_remaining_seconds"] == 123.0
    assert payload["mean_pp"] == 0.0


def test_frozen_input_preflight(tmp_path, monkeypatch):
    bc_manifest = tmp_path / "bc" / "model" / "manifest.json"
    bc_plus_manifest = tmp_path / "bc-plus" / "model" / "manifest.json"
    for path, weights in ((bc_manifest, "b" * 64), (bc_plus_manifest, "c" * 64)):
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"weights_sha256": weights}))
    files = {
        "collection_manifest": tmp_path / "collection" / "manifest.json",
        "train_cache_manifest": tmp_path / "cache" / "train" / "manifest.json",
        "aux_schedule": tmp_path / "bc-plus" / "schedule.json",
        "reference_results": tmp_path / "reference" / "results.json",
    }
    for path in files.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fixture": path.name}))
    expected = {
        "bc_weights": "b" * 64,
        "bc_plus_weights": "c" * 64,
        "bc_model_manifest": storage.sha256_file(bc_manifest),
        "bc_plus_model_manifest": storage.sha256_file(bc_plus_manifest),
        **{key: storage.sha256_file(path) for key, path in files.items()},
    }
    monkeypatch.setattr(ppo, "TICKET03_FROZEN_INPUT_SHA256", expected)
    monkeypatch.setattr(
        ppo,
        "load_ticket03_models",
        lambda *a, **k: {"models": {}, "guardrail": {"status": "not_triggered"}},
    )
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "c" * 40, "dirty": False}
    )
    result = ppo.verify_formal_preflight(tmp_path)
    assert result["sha256"] == dict(sorted(expected.items()))
    files["collection_manifest"].write_text(json.dumps({"tampered": True}))
    with pytest.raises(ppo.PPOError):
        ppo.verify_ticket03_frozen_inputs(tmp_path)

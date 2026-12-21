"""SGS 票 04 第二轮独立检查。仅合成数据，所有写入均在 pytest 临时目录。
从 SGS 根目录执行 PYTHONPATH=tools:src:tests .venv/bin/python -B -m pytest -q -p no:cacheprovider 这个文件
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS
import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src", ROOT / "tests"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from test_sgs_neural_ticket04_review import harness, eval_pair, Injected
from sgs_neural import ppo, storage, eval as ev

# 仓库副本说明：外部原复现文件保留。这里把旧的 test_order_parent_assumption（直接给
# RuntimeGuard 传 51663.45 的旧前提）替换为实际新入口 test_order_parent_accounting_new_entry，
# 并补部分子账本失败 / 父线超计划 / 临近 24h 边界与双线环境 / 改提交回归。

REAL_ENV = storage.environment_summary


@pytest.fixture
def line(harness, monkeypatch):
    # 只替换对局/训练/模型 I/O。用带明细的 2 局小块走逐局账本、快照文件和恢复真校验。
    h = harness
    monkeypatch.setattr(storage, "environment_summary", REAL_ENV)
    save = ppo.save_ppo_checkpoint
    def dummy_model(path):
        path.mkdir(parents=True)
        (path/"manifest.json").write_text(json.dumps({"weights_sha256":"a"*64}))
    def save_checkpoint(path,*a,**k):
        dummy_model(Path(path)/"model")
        return save(path,*a,**k)
    def save_snapshot(model,path,**kw):
        dummy_model(Path(path))
        return dict(dir=str(path),sha256="a"*64)
    def submit(tasks,*,on_result,**kw):
        results=[]
        for task in tasks:
            rows,decisions=[],[]
            for g in task["games"]:
                f = (task.get("frozen_models") or {}).get(str(g.get("frozen_snapshot")), {})
                common=dict(policy_version=task["policy_version"],policy_weights_sha256=task["model"]["sha256"])
                rows.append({**g,**common,"frozen_policy_version":f.get("policy_version"),
                    "frozen_weights_sha256":f.get("sha256"),"teacher_only":False,
                    "metrics":{"learning_decisions":1, "frozen_decisions":0},"queries_by_kind":{}, "outcome":"win"})
                decisions.append(dict(**common, game_seed=g["seed"],game_index=g["game_index"],
                    learning_seat=g["learning_seat"],actor=g["learning_seat"],candidate_count=1))
            result=dict(games_started=len(rows),games_completed=len(rows),task_id=task["task_id"],
                        decisions=decisions,game_rows=rows,status="complete",group="train")
            on_result(result)
            results.append(result)
        return dict(results=results,tasks_completed=len(results))
    monkeypatch.setattr(ppo,"run_ppo_tasks",submit)
    monkeypatch.setattr(ppo,"save_ppo_checkpoint",save_checkpoint)
    monkeypatch.setattr(ppo,"save_snapshot_model",save_snapshot)
    return h


def test_complete_line_control(line):
    assert line.run()["status"]=="completed"
    info=ppo.best_checkpoint_model_from_line(line.path.parent,"ppo-1")
    assert info["best_checkpoint"]==24


def test_real_env_roundtrip(line):
    # 同一进程、同一次运行，同一 commit，不把 environment_summary(extra) 替换成常量。
    line.run()
    models=ev._resolve_formal_ppo_models(line_run_dirs={"ppo-1":line.path.parent},
                                        ppo_models=None,expected_lines=("ppo-1",))
    assert set(models)=={"ppo-1"}


def test_changed_env_must_still_fail(line,monkeypatch):
    line.run()
    monkeypatch.setattr(storage, "environment_summary",
                        lambda *a,**k: {**REAL_ENV(*a,**k), "python":"changed"})
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(line_run_dirs={"ppo-1":line.path.parent},
                                     ppo_models=None,expected_lines=("ppo-1",))


def test_real_env_two_lines_and_changed_commit(monkeypatch):
    current = {"commit": "c" * 40, "dirty": False}
    monkeypatch.setattr(storage, "git_state", lambda *a, **k: current)
    hashes = {
        line: storage.sha256_text(
            storage.canonical_json(
                REAL_ENV(
                    {
                        "mode": "ppo-train-line",
                        "line": line,
                        "same_face_policy": ppo.SAME_FACE_POLICY_SEMANTIC_V2,
                    }
                )
            )
        )
        for line in ("ppo-1", "ppo-2")
    }
    assert hashes["ppo-1"] != hashes["ppo-2"]

    def fake(path, line):
        return {
            "model": {
                "dir": f"/tmp/{line}/model",
                "sha256": "a" * 64,
                "policy_version": "v",
            },
            "code_commit": "c" * 40,
            "environment_sha256": hashes[line],
        }

    monkeypatch.setattr(ppo, "best_checkpoint_model_from_line", fake)
    models = ev._resolve_formal_ppo_models(
        line_run_dirs={"ppo-1": "r1", "ppo-2": "r2"},
        ppo_models=None,
    )
    assert set(models) == {"ppo-1", "ppo-2"}
    changed = {"commit": "e" * 40, "dirty": False}
    monkeypatch.setattr(storage, "git_state", lambda *a, **k: changed)
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(
            line_run_dirs={"ppo-1": "r1", "ppo-2": "r2"},
            ppo_models=None,
        )


@pytest.mark.parametrize("fake_early",[False,True])
def test_short_line_cannot_enter_final(line,fake_early):
    # 4/24 块，只评了一次，无早停依据。允许生产端直接拒绝这种完成状态。
    try:
        line.run(max_blocks=4)
    except ppo.PPOError:
        return
    m=json.loads(line.path.read_text())
    if fake_early:
        m.update(status="early_stopped", status_detail={"stopped":True})
        line.path.write_text(storage.canonical_json(m))
    with pytest.raises(ppo.PPOError):
        ppo.best_checkpoint_model_from_line(line.path.parent,"ppo-1")


def test_rejected_resume_cannot_write_manifest(harness):
    h=harness
    h.fail_task=0
    with pytest.raises(Injected):
        h.run()
    before=h.path.read_bytes()
    fd=ppo._acquire_line_lock(h.path.parent)
    try:
        with pytest.raises(ppo.PPOError,match="锁"):
            h.resume()
    finally:
        ppo._release_line_lock(fd)
    old,new=json.loads(before),json.loads(h.path.read_bytes())
    assert before==h.path.read_bytes(), {k:(v,new.get(k)) for k,v in old.items() if new.get(k)!=v}


def test_budget_before_child_ledger(harness,monkeypatch):
    clock=NS(now=0.0)
    monkeypatch.setattr(ppo,"time",NS(perf_counter=lambda:clock.now))
    def before_child(k):
        clock.now+=10
        raise Injected("dev preflight")
    harness.on_dev=before_child
    with pytest.raises(Injected):
        harness.run(max_blocks=4)
    ledger=storage.ExecutionLedger(harness.ledger_root)
    assert ledger.committed_seconds()==pytest.approx(10)


def test_partial_child_ledger_failure_charges_once(harness, monkeypatch):
    clock = NS(now=0.0)
    monkeypatch.setattr(ppo, "time", NS(perf_counter=lambda: clock.now))
    ledger = storage.ExecutionLedger(harness.ledger_root)

    def partial_child(k):
        handle = ledger.begin(
            identity={"block": k, "case": "partial"},
            stage="dev-checkpoint",
            run_name="fake-dev",
            run_dir=harness.path.parent,
            planned_seconds=300,
            cap_seconds=330,
        )
        clock.now += 4
        ledger.finish(handle, status="failed", wall_seconds=4)
        clock.now += 6
        raise Injected("dev partial")

    harness.on_dev = partial_child
    with pytest.raises(Injected):
        harness.run(max_blocks=4)
    assert ledger.committed_seconds() == pytest.approx(10)


def test_order_parent_accounting_new_entry(tmp_path, monkeypatch):
    # 旧表假定 committed_other 不含父线；现在保留父线实际，由 DevCheckpointEvaluator 从
    # 未来表扣掉父线已用时间。这里验收真正传给 guard 的 projected_total。
    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    run_root = tmp_path / "runs"
    run_root.mkdir()

    def begin(stage, planned):
        return ledger.begin(
            identity={"stage": stage, "case": stage},
            stage=stage,
            run_name=stage,
            run_dir=tmp_path,
            planned_seconds=planned,
            cap_seconds=planned * 1.1,
        )

    parent = begin("ppo-train", 18000)
    child = begin("dev-checkpoint", 300)
    captured = {}

    def fake_run_development_checkpoint(**kwargs):
        captured.update(kwargs)
        return {
            "summary": {
                "checkpoints": [
                    {"arm": "ppo-1-4k", "mean_pp": 0.0, "ci95_pp": [0.0, 0.0]}
                ]
            }
        }

    monkeypatch.setattr(ev, "run_development_checkpoint", fake_run_development_checkpoint)
    try:
        evaluator = ev.DevCheckpointEvaluator(
            baseline_rows_path="baseline.jsonl",
            run_root=run_root,
            ledger_root=ledger.root,
            planned_remaining_seconds={4: 51663.45},
            resamples=10,
        )
        ledger.update(parent, wall_seconds=6000)
        evaluator(
            line="ppo-1",
            block_index=3,
            completed_blocks=4,
            checkpoint_dir="fake",
            checkpoint_binding={"weights_sha256": "c" * 64},
            policy_version="v",
            parent_wall_seconds=6000,
            parent_ledger_root=str(ledger.root),
            parent_execution_key=parent.execution_key,
        )
        assert captured["planned_remaining_seconds"] == pytest.approx(45663.45)
        guard = storage.RuntimeGuard(
            ledger,
            child,
            stage="dev-checkpoint",
            planned_seconds=300,
            cap_seconds=330,
            planned_remaining_seconds=captured["planned_remaining_seconds"],
            clock=lambda: 0.0,
        )
        result = guard.check(completed=0, total=512, label="start")
        assert result["projected_total_seconds"] == pytest.approx(51963.45)
        # 父线超计划：只扣冻结投影，超出部分仍留在 committed_other 中计数。
        ledger.update(parent, wall_seconds=20000)
        evaluator(
            line="ppo-1",
            block_index=3,
            completed_blocks=4,
            checkpoint_dir="fake",
            checkpoint_binding={"weights_sha256": "c" * 64},
            policy_version="v",
            parent_wall_seconds=20000,
            parent_ledger_root=str(ledger.root),
            parent_execution_key=parent.execution_key,
        )
        assert captured["planned_remaining_seconds"] == pytest.approx(
            51663.45 - ppo.PPO_LINE_PROJECTED_SECONDS
        )
        guard = storage.RuntimeGuard(
            ledger,
            child,
            stage="dev-checkpoint",
            planned_seconds=300,
            cap_seconds=330,
            planned_remaining_seconds=captured["planned_remaining_seconds"],
            clock=lambda: 0.0,
        )
        result = guard.check(completed=0, total=512, label="start")
        assert result["projected_total_seconds"] == pytest.approx(54346.60030801167)
        # 临近 24h 边界：动态输入使总投影越界，必须拒绝。
        evaluator_high = ev.DevCheckpointEvaluator(
            baseline_rows_path="baseline.jsonl",
            run_root=run_root,
            ledger_root=ledger.root,
            planned_remaining_seconds={4: 90000.0},
            resamples=10,
        )
        evaluator_high(
            line="ppo-1",
            block_index=3,
            completed_blocks=4,
            checkpoint_dir="fake",
            checkpoint_binding={"weights_sha256": "c" * 64},
            policy_version="v",
            parent_wall_seconds=20000,
            parent_ledger_root=str(ledger.root),
            parent_execution_key=parent.execution_key,
        )
        guard = storage.RuntimeGuard(
            ledger,
            child,
            stage="dev-checkpoint",
            planned_seconds=300,
            cap_seconds=330,
            planned_remaining_seconds=captured["planned_remaining_seconds"],
            clock=lambda: 0.0,
        )
        with pytest.raises(storage.BudgetError):
            guard.check(completed=0, total=512, label="start")
    finally:
        if not child.finished:
            ledger.finish(child, status="failed", wall_seconds=0)
        if not parent.finished:
            ledger.finish(parent, status="failed", wall_seconds=20000)


def test_dispatched_missing_report_boundary(eval_pair,monkeypatch):
    # 复现当前 allow_rerun 通过父层校验后，调用的是同一个没有授权参数的子入口。
    # 若改为停止并另签新授权，保留此项作为防覆盖对照，并单测授权入口。
    calls,path,checkpoint=eval_pair
    real_stub=ev.evaluate_arms
    def fail(**kw):
        raise Injected("dev worker")
    monkeypatch.setattr(ev,"evaluate_arms",fail)
    with pytest.raises(Injected):
        checkpoint()
    root=path.parents[1]
    evaluator=ev.DevCheckpointEvaluator(baseline_rows_path=path,run_root=root,
        ledger_root=root.parent/"ledger",planned_remaining_seconds={4:51663.45},resamples=10)
    args=dict(line="ppo-1",block_index=3,completed_blocks=4,checkpoint_dir="fake",
              checkpoint_binding={"weights_sha256":"c"*64},policy_version="v")
    assert evaluator.recover(**args) is None
    monkeypatch.setattr(ev,"evaluate_arms",real_stub)
    with pytest.raises(ev.EvaluationError,match="目录已存在"):
        evaluator(**args)
    assert len(calls)==1



def test_authorized_resume_after_dispatched_dev_failure(line, monkeypatch):
    # 合成 2 副评测。真实入口及父层授权、真实磁盘登记、真实账本，第二次模拟派发才会返回结果。
    root=line.path.parents[1]
    monkeypatch.setattr(ev,"_seed_batch",lambda name:NS(seeds=(0,1),sha256="1"*64))
    monkeypatch.setattr(ppo,"load_ticket03_models",lambda *a,**k: {"models":{
        "bc":{"dir":"dummy","sha256":"a"*64},"bc_plus":{"dir":"other","sha256":"b"*64}}})
    dispatched=[]
    def arms_stub(*, arms, seeds, on_result, **kw):
        dispatched.append(sorted(arms))
        if len(dispatched)==2:
            raise Injected("dev worker")
        rows=[dict(seed=s,arm=name,focus_seat=0,non_focus_policy="ai-v16",non_focus_seats=[1,2],
                   role="landlord" if s==0 else "farmer",position="landlord" if s==0 else "second_farmer",
                   policy_version=spec["policy_version"],weights_sha256=spec["sha256"],
                   outcome="win",metrics={},queries_by_kind={})
              for s in seeds for name,spec in arms.items()]
        on_result(dict(games_started=len(rows),games_completed=len(rows)))
        return dict(scheduler=dict(tasks_completed=1,tasks_total=1),rows=rows)
    monkeypatch.setattr(ev,"evaluate_arms",arms_stub)
    base=ev.run_development_baseline(bc_run_dir="fake", run_root=root, ledger_root=line.ledger_root,
                                      planned_remaining_seconds=51919.53)
    dev=ev.DevCheckpointEvaluator(baseline_rows_path=base["games_file"]["path"],run_root=root,
        ledger_root=line.ledger_root,planned_remaining_seconds={4:51663.45,8:51407.38,12:51151.30,
        16:50895.22,20:50639.14,24:50383.07},resamples=10)
    run=ppo.run_ppo_line
    def run_with_dev(**kw):
        return run(**{**kw,"checkpoint_evaluator":dev,"planned_remaining_seconds":34302.68,
                      "cap_seconds":19800})
    monkeypatch.setattr(ppo,"run_ppo_line",run_with_dev)
    with pytest.raises(Injected,match="dev worker"):
        line.run()
    assert json.loads(line.path.read_text())["completed_blocks"]==4
    assert len(dispatched)==2
    # 若另设独立补测授权入口，用那个入口替换这里的旧调用。不得让普通重启覆盖已登记的失败。
    result=line.resume()
    assert result["status"]=="completed" and result["completed_blocks"]==24
    assert len(dispatched)==8 and dispatched[1]==dispatched[2]
    manifest=json.loads(line.path.read_text())
    checkpoint_entry=manifest["checkpoints"]["3"]
    args=dict(line="ppo-1",block_index=3,completed_blocks=4,
              checkpoint_dir=checkpoint_entry["dir"],
              checkpoint_binding=checkpoint_entry["binding"],
              policy_version=checkpoint_entry["policy_version"])
    recovered=dev.recover(**args)
    assert recovered is not None
    dev.verify_result(manifest["dev_results"]["4"],**args)
    assert len(dispatched)==8

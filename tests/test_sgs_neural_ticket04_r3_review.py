"""SGS 票 04 复核。只用临时账本、两副合成记录与模拟调度，不启动引擎或训练。
在仓库根目录 PYTHONPATH=tools:src:tests .venv/bin/python -B -m pytest -p no:cacheprovider -q 本文件
"""
import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src", ROOT / "tests"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import eval as ev, ppo, storage, registry
from test_sgs_neural_ticket04_review import eval_pair, harness, Injected

CANON = "dev-ppo-1-00004"

def dev_for(path):
    return ev.DevCheckpointEvaluator(
        baseline_rows_path=path,run_root=path.parents[1],ledger_root=path.parents[2]/"ledger",
        planned_remaining_seconds={4:51663.45},resamples=10)

def args():
    return dict(line="ppo-1",block_index=3,completed_blocks=4,checkpoint_dir="fake",
                checkpoint_binding={"weights_sha256":"c"*64},policy_version="v")

def dispatch_failure(checkpoint, monkeypatch):
    def fail(**kw):
        raise Injected("synthetic worker failed")
    with monkeypatch.context() as patch:
        patch.setattr(ev,"evaluate_arms",fail)
        with pytest.raises(Injected):
            checkpoint()

def test_real_budget_path_with_previous_spend(eval_pair,monkeypatch):
    # 不替换 run_development_checkpoint。临时登记、父线心跳、真实子 guard、模拟两副返回。
    calls,path,_=eval_pair
    root=path.parents[1]
    ledger=storage.ExecutionLedger(path.parents[2]/"ledger")
    prev=ledger.committed_seconds()
    parent=ledger.begin(identity={"line":"ppo-1"},stage="ppo-train",run_name="ppo-1",
        run_dir=root/"ppo-1",planned_seconds=18000,cap_seconds=19800)
    starts=[]
    check=storage.RuntimeGuard.check
    def observe(guard,**kw):
        result=check(guard,**kw)
        if guard.stage=="dev-checkpoint" and kw["label"]=="start":
            starts.append((guard.planned_remaining,result["projected_total_seconds"]))
        return result
    monkeypatch.setattr(storage.RuntimeGuard,"check",observe)
    try:
        ledger.update(parent,wall_seconds=6000.0)
        out=dev_for(path)(**args(),parent_wall_seconds=6000.0,
                            parent_execution_key=parent.execution_key, parent_ledger_root=str(ledger.root))
        assert len(starts)==1 and len(calls)==2
        assert starts[0][0]==pytest.approx(45663.45,abs=0.00001)
        assert starts[0][1]==pytest.approx(prev+51963.45,abs=0.00001)
        assert out["dev_report"]["status"]=="complete"
    finally:
        ledger.finish(parent,status="failed",wall_seconds=6000.0)

def test_authorized_after_failure_and_no_duplicate_replay(eval_pair,monkeypatch):
    calls,path,checkpoint=eval_pair
    dispatch_failure(checkpoint,monkeypatch)
    dev=dev_for(path)
    with pytest.raises(ev.EvaluationError):
        dev(**args(),parent_wall_seconds=0.0)
    assert len(calls)==1
    data=dev(**args(),parent_wall_seconds=0.0,allow_rerun=True,rerun_reason="local recovery fixture")
    assert data["dev_report"]["run_name"]==CANON+"-retry-01"
    assert len(calls)==2
    assert dev.recover(**args())["mean_pp"]==data["mean_pp"]
    try:
        dev(**args(),parent_wall_seconds=0.0,allow_rerun=True,rerun_reason="local duplicate fixture")
    except ev.EvaluationError:
        pass
    assert len(calls)==2

@pytest.mark.parametrize("state",["completed","absent","skip_prior"])
def test_public_retry_must_not_dispatch_if_chain_invalid(eval_pair,monkeypatch,state):
    calls,path,checkpoint=eval_pair
    attempt=1
    if state=="completed":
        assert checkpoint()["status"]=="complete"
    if state=="skip_prior":
        dispatch_failure(checkpoint,monkeypatch)
        attempt=2
    before=len(calls)
    name=f"{CANON}-retry-{attempt:02d}"
    root=path.parents[1]
    ledger=storage.ExecutionLedger(path.parents[2]/"ledger")
    n=len(ledger.attempt_records())
    fn=ev.run_development_checkpoint
    params=inspect.signature(fn).parameters
    # 修复可以将补测入口收回为内部实现，公开函数不再提供 retry 参数。
    if "retry_of" not in params:
        assert "retry_attempt" not in params
        return
    opts={"allow_rerun":True} if "allow_rerun" in params else {}
    try:
        returned=fn(line="ppo-1",completed_blocks=4,checkpoint_dir="fake",
            policy_version="v",weights_sha256="c"*64,baseline_rows_path=path,
            run_root=root,ledger_root=ledger.root,planned_remaining_seconds=51663.45,
            resamples=10,run_name=name,retry_of=CANON,retry_attempt=attempt,
            rerun_reason="synthetic invalid predecessor check",**opts)
    except (ev.EvaluationError,registry.RegistryError,storage.StorageError):
        returned=None
    assert len(calls)==before, (state, "unexpected dispatch",before,len(calls),
                                (returned or {}).get("status"), name)
    assert len(ledger.attempt_records())==n
    assert not (root/name).exists()

def test_other_parents_record_must_not_be_deducted(harness,monkeypatch):
    # 运行单 §6.6。回调自身开账前失败，同时同根出现了明确归属别的父线的子记录。
    clock=SimpleNamespace(now=0.0)
    monkeypatch.setattr(ppo,"time",SimpleNamespace(perf_counter=lambda:clock.now))
    ledger=storage.ExecutionLedger(harness.ledger_root)
    def fail_before_own_child(k):
        handle=ledger.begin(identity={"block":k,"owner":"other"},stage="dev-checkpoint",
            run_name="other-dev",run_dir=harness.path.parents[1]/"other-dev",
            planned_seconds=300,cap_seconds=330,
            metadata={"budget_parent_execution_key":"f"*64})
        ledger.finish(handle,status="failed",wall_seconds=4)
        clock.now+=10
        raise Injected("own-dev-preflight")
    harness.on_dev=fail_before_own_child
    with pytest.raises(Injected,match="own-dev-preflight"):
        harness.run(max_blocks=4)
    manifest=json.loads(harness.path.read_text())
    assert manifest["nested_eval_seconds"]==0, (manifest["nested_eval_seconds"],manifest["accounted_wall_seconds"])
    assert manifest["accounted_wall_seconds"]==10


def test_public_entry_has_no_retry_identity():
    params = inspect.signature(ev.run_development_checkpoint).parameters
    for name in ("retry_of", "retry_attempt", "rerun_reason", "allow_rerun"):
        assert name not in params


def test_public_entry_cannot_rerun_or_use_retry_name(eval_pair):
    calls, path, checkpoint = eval_pair
    assert checkpoint()["status"] == "complete"
    before = len(calls)
    with pytest.raises(ev.EvaluationError):
        checkpoint()
    with pytest.raises(ev.EvaluationError):
        ev.run_development_checkpoint(
            line="ppo-1",
            completed_blocks=4,
            checkpoint_dir="fake",
            policy_version="v",
            weights_sha256="c" * 64,
            baseline_rows_path=path,
            run_name=CANON + "-retry-01",
            run_root=path.parents[1],
            ledger_root=path.parents[2] / "ledger",
            planned_remaining_seconds=0,
            resamples=10,
        )
    assert len(calls) == before


def test_public_entry_cannot_rerun_after_failed_canonical(eval_pair, monkeypatch):
    calls, path, checkpoint = eval_pair
    dispatch_failure(checkpoint, monkeypatch)
    before = len(calls)
    with pytest.raises(ev.EvaluationError):
        checkpoint()
    assert len(calls) == before


def test_authorized_evaluator_reuses_completed_canonical(eval_pair):
    calls, path, checkpoint = eval_pair
    assert checkpoint()["status"] == "complete"
    before = len(calls)
    dev = dev_for(path)
    reused = dev(
        **args(),
        allow_rerun=True,
        rerun_reason="completed canonical reuse regression",
    )
    assert reused["dev_report"]["run_name"] == CANON
    assert len(calls) == before


@pytest.mark.parametrize("state", ["completed", "absent", "skip_prior"])
def test_internal_retry_guard_rejects_invalid_predecessor(
    eval_pair, monkeypatch, state
):
    calls, path, checkpoint = eval_pair
    attempt = 1
    if state == "completed":
        assert checkpoint()["status"] == "complete"
    if state == "skip_prior":
        dispatch_failure(checkpoint, monkeypatch)
        attempt = 2
    before = len(calls)
    name = f"{CANON}-retry-{attempt:02d}"
    root = path.parents[1]
    ledger = storage.ExecutionLedger(path.parents[2] / "ledger")
    attempt_count = len(ledger.attempt_records())
    with pytest.raises((ev.EvaluationError, registry.RegistryError, storage.StorageError)):
        ev._run_development_checkpoint_impl(
            line="ppo-1",
            completed_blocks=4,
            checkpoint_dir="fake",
            policy_version="v",
            weights_sha256="c" * 64,
            baseline_rows_path=path,
            run_root=root,
            ledger_root=ledger.root,
            planned_remaining_seconds=51663.45,
            resamples=10,
            run_name=name,
            allow_rerun=True,
            retry_of=CANON,
            retry_attempt=attempt,
            rerun_reason="invalid predecessor regression",
        )
    assert len(calls) == before
    assert len(ledger.attempt_records()) == attempt_count
    assert not (root / name).exists()

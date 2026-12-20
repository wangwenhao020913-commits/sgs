"""D 盘批量存储根、余量门与 run 元数据（ai-neural-pilot 票 03）。

本机 WSL 的 ``/home`` 在 C 盘的 ``ext4.vhdx`` 里；C 盘只有约 12 GiB 余量，而 12k 示范
快照 + 特征缓存约 12 GB。票 03 的正式产物因此统一写 D 盘：

    /mnt/d/sgs-neural/ai-neural-pilot/runs/<run>/

本模块只做三件事，**不 import NumPy**：

1. 解析批量根：CLI > 环境变量 ``SGS_NEURAL_RUN_ROOT`` > 默认 D 盘；**不**创建 C 盘回退。
2. 检查根目录存在、可写与可用空间（采集 ≥ 25 GiB、写特征缓存 ≥ 10 GiB）。
3. 写 manifest 时记录解析后的绝对路径、设备 / 挂载点与可用 / 已用字节；提供同目录
   临时文件 + fsync + ``os.replace`` 的原子写。

D 盘是 WSL 的 v9fs（9p）：顺序大文件可用，**不要**按决策写小文件。快照与缓存的分片、
片级 sha 由 ``collect.py`` / ``bc.py`` 记录在本模块写的 manifest 里。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import platform
import re
import resource
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "CACHE_MIN_FREE_BYTES",
    "COLLECTION_MIN_FREE_BYTES",
    "DEFAULT_LEDGER_ROOT",
    "DEFAULT_RUN_ROOT",
    "FUTURE_PLANNED_SECONDS",
    "MAX_WORKERS",
    "PARENT_MEMORY_LIMIT_MIB",
    "TICKET02_PLANNED_SECONDS",
    "TICKET03_PROTOCOL",
    "TICKET03_STAGE_CAPS",
    "TICKET03_STAGE_OVERHEAD_SECONDS",
    "TICKET03_STAGE_PLANS",
    "TOTAL_BUDGET_SECONDS",
    "TOTAL_MEMORY_LIMIT_MIB",
    "WORKER_MEMORY_LIMIT_MIB",
    "GIB",
    "RUN_ROOT_ENV",
    "BudgetError",
    "DuplicateExecutionError",
    "ExecutionHandle",
    "ExecutionLedger",
    "ExecutionLedgerError",
    "ExecutionLockError",
    "MemoryLimitError",
    "RuntimeGuard",
    "StorageError",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "canonical_json",
    "current_rss_mib",
    "environment_summary",
    "filesystem_identity",
    "git_state",
    "make_execution_key",
    "now_iso",
    "peak_rss_mib",
    "require_free_space",
    "require_ledger_root",
    "require_run_root",
    "resolve_run_root",
    "run_directory",
    "resolve_ledger_root",
    "sha256_file",
    "sha256_text",
]

GIB = 1024**3
DEFAULT_RUN_ROOT = Path("/mnt/d/sgs-neural/ai-neural-pilot/runs")
RUN_ROOT_ENV = "SGS_NEURAL_RUN_ROOT"
COLLECTION_MIN_FREE_BYTES = 25 * GIB
CACHE_MIN_FREE_BYTES = 10 * GIB

_RUN_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class StorageError(RuntimeError):
    """批量存储根 / 余量 / 原子写失败；调用方必须停机，不能静默换目录。"""


# ---------------------------------------------------------------------------
# 根目录解析与检查
# ---------------------------------------------------------------------------


def resolve_run_root(
    cli_root: str | os.PathLike[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> Path:
    """解析批量根：CLI > 环境变量 > 默认 D 盘。

    默认根不存在时这里不抛错（也**不**创建任何目录）；调用方须再调
    :func:`require_run_root`。这样缺 D 盘时是响亮失败，而不是把数据悄悄写回 C 盘。
    """
    if cli_root is not None:
        chosen: str | os.PathLike[str] = cli_root
    else:
        environ = os.environ if env is None else env
        value = environ.get(RUN_ROOT_ENV)
        chosen = value if value else DEFAULT_RUN_ROOT
    text = str(chosen).strip()
    if not text:
        raise StorageError("批量存储根不能为空")
    path = Path(os.path.expanduser(text))
    if not path.is_absolute():
        path = Path.cwd() / path
    return path.resolve(strict=False)


def require_run_root(root: str | os.PathLike[str]) -> Path:
    """要求批量根已经存在且可写；不存在即 fail-closed（不创建 C 盘回退）。"""
    path = Path(root).resolve(strict=False)
    if not path.exists():
        raise StorageError(
            f"批量存储根不存在：{path}；不会回退到 /home 或 C 盘；"
            "请先挂载 / 创建目标根，或显式传 --run-root"
        )
    if not path.is_dir():
        raise StorageError(f"批量存储根不是目录：{path}")
    if not os.access(path, os.W_OK):
        raise StorageError(f"批量存储根不可写：{path}")
    return path


def run_directory(root: str | os.PathLike[str], run_name: str) -> Path:
    """返回 ``<root>/<run_name>``；run 名只许一层安全字符，防止逃出批量根。"""
    if not isinstance(run_name, str) or not _RUN_NAME_PATTERN.fullmatch(run_name):
        raise StorageError(f"非法 run 名：{run_name!r}（只许 [A-Za-z0-9][A-Za-z0-9._-]*）")
    return Path(root).resolve(strict=False) / run_name


def _unescape_mount(value: str) -> str:
    """``/proc/mounts`` 用 ``\\040`` 等八进制转义空格 / 换行。"""
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        value = value.replace(code, char)
    return value


def _mount_info(path: Path) -> tuple[str | None, str | None, str | None]:
    """从 ``/proc/self/mounts`` 找最长前缀挂载点（仅信息记录，找不到不报错）。"""
    try:
        lines = Path("/proc/self/mounts").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None, None, None
    path_text = str(path)
    best: tuple[int, str, str, str] | None = None
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        source = _unescape_mount(parts[0])
        mount = _unescape_mount(parts[1])
        fstype = parts[2]
        if mount == "/":
            matches = True
        else:
            prefix = mount.rstrip("/")
            matches = path_text == prefix or path_text.startswith(prefix + "/")
        if not matches:
            continue
        if best is None or len(mount) > best[0]:
            best = (len(mount), mount, fstype, source)
    if best is None:
        return None, None, None
    return best[1], best[2], best[3]


def filesystem_identity(path: str | os.PathLike[str]) -> dict[str, Any]:
    """目标路径的物理身份与容量读数（票面 / manifest 的存储账本）。"""
    target = Path(path).resolve(strict=False)
    try:
        stat = target.stat()
        vfs = os.statvfs(target)
    except OSError as error:
        raise StorageError(f"无法读取存储读数：{target}：{error}") from error
    total_bytes = int(vfs.f_blocks * vfs.f_frsize)
    free_bytes = int(vfs.f_bfree * vfs.f_frsize)
    available_bytes = int(vfs.f_bavail * vfs.f_frsize)
    used_bytes = total_bytes - free_bytes
    mount_point, fs_type, source = _mount_info(target)
    return {
        "path": str(target),
        "device": int(stat.st_dev),
        "mount_point": mount_point,
        "filesystem": fs_type,
        "source": source,
        "total_bytes": total_bytes,
        "used_bytes": used_bytes,
        "free_bytes": free_bytes,
        "available_bytes": available_bytes,
        "available_gib": round(available_bytes / GIB, 3),
    }


def require_free_space(
    path: str | os.PathLike[str],
    required_bytes: int,
    *,
    label: str = "",
) -> dict[str, Any]:
    """可用空间不足就抛 :class:`StorageError`；返回检查时的 :func:`filesystem_identity`。"""
    if isinstance(required_bytes, bool) or not isinstance(required_bytes, int) or required_bytes < 0:
        raise StorageError(f"required_bytes 必须是非负整数：{required_bytes!r}")
    identity = filesystem_identity(path)
    available = int(identity["available_bytes"])
    if available < required_bytes:
        name = f"{label} " if label else ""
        raise StorageError(
            f"{name}可用空间不足：{identity['path']} 可用 {available} B"
            f"（{available / GIB:.3f} GiB），至少需要 {required_bytes} B"
            f"（{required_bytes / GIB:.3f} GiB）"
        )
    return identity


# ---------------------------------------------------------------------------
# 原子写 / 摘要
# ---------------------------------------------------------------------------


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        # v9fs / 某些文件系统不支持目录 fsync；os.replace 仍是同目录原子改名。
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: str | os.PathLike[str], payload: bytes) -> None:
    """同目录临时文件 → fsync → ``os.replace``；不写跨盘临时文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    _fsync_directory(target.parent)


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def canonical_json(payload: Any) -> str:
    """canonical JSON（sort_keys + 紧凑分隔符 + 非 ASCII 原样）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_write_json(
    path: str | os.PathLike[str], payload: Any, *, indent: int | None = 2
) -> None:
    if indent is None:
        text = canonical_json(payload)
    else:
        text = (
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=indent)
            + "\n"
        )
    atomic_write_text(path, text)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 可复现账本用的运行元数据
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def git_state(repo_root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """代码 commit / dirty / status 摘要（记录进 manifest；不修改工作树）。"""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        return {"commit": None, "dirty": None, "status_sha256": None, "error": str(error)}
    return {
        "commit": commit,
        "dirty": bool(status.strip()),
        "status_sha256": sha256_text(status),
    }


def _current_python() -> str:
    return sys.version.replace("\n", " ")


def environment_summary(extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """不 import NumPy 的环境摘要；NumPy 版本用 metadata 读（若已安装）。"""
    threads = {
        key: os.environ.get(key)
        for key in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "NUMEXPR_NUM_THREADS",
        )
    }
    try:
        from importlib.metadata import version as package_version

        numpy_version: str | None = package_version("numpy")
    except Exception:  # noqa: BLE001 - 版本只是审计信息，读不到不阻止运行
        numpy_version = None
    summary: dict[str, Any] = {
        "python": _current_python(),
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "numpy": numpy_version,
        "threads": threads,
    }
    if extra:
        summary.update(dict(extra))
    return summary


def peak_rss_mib() -> float:
    """当前进程峰值 RSS（Linux ru_maxrss 单位 KiB）。"""
    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == "darwin":  # pragma: no cover - WSL 不用
        value /= 1024.0 * 1024.0
    else:
        value /= 1024.0
    return round(value, 2)


# ---------------------------------------------------------------------------
# 运行预算、内存上限与执行账本（票 03 的正式批次保护）
# ---------------------------------------------------------------------------

DEFAULT_LEDGER_ROOT = Path("/mnt/d/sgs-neural/ai-neural-pilot/ledger")
TICKET03_PROTOCOL = "ai-neural-pilot-ticket03"
TICKET02_PLANNED_SECONDS = 56187.12650865088
"""票 02 签收的 cached-features 成本投影（含预留；正式计划）。"""

TICKET03_STAGE_PLANS: dict[str, float] = {
    "collect": 4201.933389005717,
    "build-cache": 548.3901023774403,
    "train": 3592.215141471714,
    "quality": 120.0,
    "reference": 941.0619364183125,
}
"""票 03 各阶段在票 02 投影中的预算（秒）；quality 为未列的保守估计。"""

TICKET03_STAGE_CAPS: dict[str, float] = {
    "collect": 2.0 * TICKET03_STAGE_PLANS["collect"],
    "build-cache": 2.5 * TICKET03_STAGE_PLANS["build-cache"],
    "train": 3.5 * TICKET03_STAGE_PLANS["train"],
    "quality": 600.0,
    "reference": 2.0 * TICKET03_STAGE_PLANS["reference"],
}
"""单阶段安全上限（秒）；到限即停，不改实验设计。"""

TICKET03_STAGE_OVERHEAD_SECONDS: dict[str, float] = {
    "collect": 60.0,
    "build-cache": 120.0,
    "train": 180.0,
    "quality": 30.0,
    "reference": 120.0,
}
"""各阶段一次性开销的保守预算估计（秒）；实际开销由 RuntimeGuard.begin_work() 观测。

这些值只用于判断阶段/24h 预算，不属于实验参数。票 02 投影仍按 TICKET03_STAGE_PLANS 不变。
"""

FUTURE_PLANNED_SECONDS = TICKET02_PLANNED_SECONDS - sum(
    TICKET03_STAGE_PLANS.values()
)
"""票 03 之后（票 04/05）在票 02 投影中的剩余预算（秒）。"""

TOTAL_BUDGET_SECONDS = 86_400.0
MAX_WORKERS = 8
PARENT_MEMORY_LIMIT_MIB = 2048.0
WORKER_MEMORY_LIMIT_MIB = 1024.0
TOTAL_MEMORY_LIMIT_MIB = 10_240.0


class BudgetError(StorageError):
    """累计 24h / 单阶段预测 / 硬上限超限。"""


class MemoryLimitError(StorageError):
    """parent / worker 内存超限。"""


class ExecutionLedgerError(StorageError):
    """执行账本读写错误。"""


class DuplicateExecutionError(ExecutionLedgerError):
    """同一批次 / 阶段已有执行记录；未获重跑授权。"""


class ExecutionLockError(ExecutionLedgerError):
    """同一执行键正被另一个进程持有。"""


def current_rss_mib() -> float:
    """当前进程常驻集（Linux /proc/self/statm；读不到退回峰值）。"""
    try:
        fields = Path("/proc/self/statm").read_text(encoding="ascii").split()
        pages = int(fields[1])
        return round(
            pages * os.sysconf("SC_PAGE_SIZE") / (1024.0 * 1024.0), 2
        )
    except (OSError, ValueError, IndexError):
        return peak_rss_mib()


def resolve_ledger_root(override: str | os.PathLike[str] | None = None) -> Path:
    """执行账本根；正式固定 D 盘，不随 run-name / run-root 改变。"""
    root = Path(override) if override is not None else DEFAULT_LEDGER_ROOT
    return root.expanduser().resolve(strict=False)


def require_ledger_root(root: str | os.PathLike[str]) -> Path:
    path = Path(root).resolve(strict=False)
    if not path.exists():
        if not path.parent.is_dir():
            raise StorageError(
                f"执行账本根的父目录不存在：{path.parent}；拒绝在 C 盘 / 根分区创建回退"
            )
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StorageError(f"无法创建执行账本根：{path}：{error}") from error
    if not path.is_dir():
        raise StorageError(f"执行账本根不是目录：{path}")
    if not os.access(path, os.W_OK):
        raise StorageError(f"执行账本根不可写：{path}")
    return path


def make_execution_key(
    protocol: str, stage: str, identity: Mapping[str, Any]
) -> str:
    """执行键只看协议 / 阶段 / 身份摘要，不看 run-name / run-dir。"""
    if not isinstance(protocol, str) or not protocol:
        raise ExecutionLedgerError("protocol 必须是非空字符串")
    if not isinstance(stage, str) or not stage:
        raise ExecutionLedgerError("stage 必须是非空字符串")
    if not isinstance(identity, Mapping):
        raise ExecutionLedgerError("identity 必须是对象")
    payload = {
        "protocol": protocol,
        "stage": stage,
        "identity": dict(identity),
    }
    return sha256_text(canonical_json(payload))


def _safe_component(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", text).strip("._")
    if not cleaned:
        raise ExecutionLedgerError(f"账本目录名非法：{text!r}")
    return cleaned


@dataclass
class ExecutionHandle:
    ledger: "ExecutionLedger"
    protocol: str
    stage: str
    execution_key: str
    attempt: int
    record_path: Path
    lock_fd: int
    record: dict[str, Any]
    finished: bool = False


class ExecutionLedger:
    """D 盘上的最小执行账本：不可变身份 + 尝试记录 + flock 互斥。"""

    def __init__(
        self,
        root: str | os.PathLike[str] | None = None,
        *,
        protocol: str = TICKET03_PROTOCOL,
    ) -> None:
        self.root = require_ledger_root(resolve_ledger_root(root))
        self.protocol = protocol
        self.protocol_dir = self.root / _safe_component(protocol)
        self.protocol_dir.mkdir(parents=True, exist_ok=True)

    # -- 读取 ---------------------------------------------------------------

    def attempt_records(self) -> list[tuple[Path, dict[str, Any]]]:
        records: list[tuple[Path, dict[str, Any]]] = []
        for path in sorted(self.protocol_dir.glob("*/attempt-*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise ExecutionLedgerError(f"尝试记录损坏：{path}：{error}") from error
            if not isinstance(payload, dict):
                raise ExecutionLedgerError(f"尝试记录不是对象：{path}")
            if payload.get("protocol") != self.protocol:
                raise ExecutionLedgerError(f"尝试记录 protocol 不符：{path}")
            records.append((path, payload))
        return records

    def committed_seconds(
        self, *, exclude_attempt_path: str | os.PathLike[str] | None = None
    ) -> float:
        exclude = (
            Path(exclude_attempt_path).resolve(strict=False)
            if exclude_attempt_path is not None
            else None
        )
        total = 0.0
        for path, record in self.attempt_records():
            if exclude is not None and path.resolve(strict=False) == exclude:
                continue
            value = record.get("wall_seconds", 0.0)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ExecutionLedgerError(f"尝试记录 wall_seconds 非法：{path}")
            total += float(value)
        return total

    def stages_with_attempts(
        self, *, exclude_attempt_path: str | os.PathLike[str] | None = None
    ) -> set[str]:
        exclude = (
            Path(exclude_attempt_path).resolve(strict=False)
            if exclude_attempt_path is not None
            else None
        )
        stages: set[str] = set()
        for path, record in self.attempt_records():
            if exclude is not None and path.resolve(strict=False) == exclude:
                continue
            stage = record.get("stage")
            if isinstance(stage, str):
                stages.add(stage)
        return stages

    # -- 写入 ---------------------------------------------------------------

    def begin(
        self,
        *,
        identity: Mapping[str, Any],
        stage: str,
        run_name: str,
        run_dir: str | os.PathLike[str],
        planned_seconds: float,
        cap_seconds: float,
        allow_rerun: bool = False,
        rerun_reason: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> ExecutionHandle:
        if allow_rerun and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
            raise ExecutionLedgerError("重跑必须给出非空 rerun_reason")
        if not allow_rerun and rerun_reason:
            raise ExecutionLedgerError("未允许重跑时不能提交 rerun_reason")
        key = make_execution_key(self.protocol, stage, identity)
        key_dir = self.protocol_dir / key
        key_dir.mkdir(parents=True, exist_ok=True)
        lock_path = key_dir / "active.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ExecutionLockError(
                    f"执行键正在运行（锁被占用）：{key}；拒绝并发执行"
                ) from error
            existing = sorted(key_dir.glob("attempt-*.json"))
            if existing and not allow_rerun:
                names = ", ".join(path.name for path in existing)
                raise DuplicateExecutionError(
                    f"该批次 / 阶段已有执行记录（{names}）；更换 run-name 不能绕过；"
                    "重跑须单独授权并显式 --allow-rerun --rerun-reason"
                )
            attempt = 1
            for path in existing:
                match = re.fullmatch(r"attempt-(\d+)\.json", path.name)
                if match:
                    attempt = max(attempt, int(match.group(1)) + 1)
            record_path = key_dir / f"attempt-{attempt:04d}.json"
            if record_path.exists():
                raise ExecutionLedgerError(f"尝试记录已存在：{record_path}")
            record = {
                "kind": "execution_attempt",
                "schema_version": 1,
                "protocol": self.protocol,
                "stage": stage,
                "execution_key": key,
                "identity": dict(identity),
                "attempt": attempt,
                "status": "started",
                "authorized_rerun": bool(allow_rerun),
                "rerun_reason": rerun_reason,
                "run_name": run_name,
                "run_dir": str(run_dir),
                "started_utc": now_iso(),
                "finished_utc": None,
                "host": socket.gethostname(),
                "pid": os.getpid(),
                "code": git_state(),
                "planned_seconds": float(planned_seconds),
                "cap_seconds": float(cap_seconds),
                "wall_seconds": 0.0,
                "worker_seconds": 0.0,
                "games_started": 0,
                "games_completed": 0,
                "heartbeat_utc": now_iso(),
                "metadata": dict(metadata or {}),
                "error": None,
            }
            atomic_write_json(record_path, record)
            return ExecutionHandle(
                ledger=self,
                protocol=self.protocol,
                stage=stage,
                execution_key=key,
                attempt=attempt,
                record_path=record_path,
                lock_fd=lock_fd,
                record=record,
            )
        except BaseException:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)
            raise

    def update(self, handle: ExecutionHandle, **fields: Any) -> dict[str, Any]:
        if handle.finished:
            raise ExecutionLedgerError("执行已结束，不能再更新尝试记录")
        try:
            record = json.loads(handle.record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ExecutionLedgerError(f"尝试记录读不回：{handle.record_path}：{error}") from error
        if not isinstance(record, dict):
            raise ExecutionLedgerError(f"尝试记录不是对象：{handle.record_path}")
        protected = {"protocol", "stage", "execution_key", "attempt", "kind", "schema_version"}
        if protected & set(fields):
            raise ExecutionLedgerError(f"不能改写尝试记录的身份字段：{sorted(protected & set(fields))}")
        record.update(fields)
        record["heartbeat_utc"] = now_iso()
        atomic_write_json(handle.record_path, record)
        handle.record = record
        return record

    def finish(
        self,
        handle: ExecutionHandle,
        *,
        status: str,
        wall_seconds: float,
        worker_seconds: float = 0.0,
        games_started: int = 0,
        games_completed: int = 0,
        error: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if handle.finished:
            raise ExecutionLedgerError("执行已结束，不能重复 finish")
        if status not in {"completed", "failed"}:
            raise ExecutionLedgerError(f"未登记的执行状态：{status!r}")
        try:
            record = json.loads(handle.record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as read_error:
            record = dict(handle.record)
        if not isinstance(record, dict):
            record = dict(handle.record)
        record.update(
            {
                "status": status,
                "finished_utc": now_iso(),
                "wall_seconds": float(wall_seconds),
                "worker_seconds": float(worker_seconds),
                "games_started": int(games_started),
                "games_completed": int(games_completed),
                "error": None if error is None else str(error),
            }
        )
        if extra:
            record["extra"] = dict(extra)
        try:
            atomic_write_json(handle.record_path, record)
        finally:
            try:
                fcntl.flock(handle.lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(handle.lock_fd)
            handle.finished = True
            handle.record = record
        return record


class RuntimeGuard:
    """运行中的 24h 预算 / 单阶段预计完成时间 / 父进程内存检查。

    预测模型把时间拆成：

    - 一次性开销：``begin_work()`` 之前（或在 ``planned_overhead_seconds`` 内的）实际耗时；
      不按完成比例放大；
    - 实际工作量：``begin_work()`` 之后按（已完成 + 在途进度）计算的吞吐；
    - 并行在途：调用方传入 ``in_flight_units``；在途任务按 ``in_flight_fraction`` 计入
      已完成工作量，避免多个 worker 同时跑时把在途时间当成“没有进度”；
    - 预热：``warmup=True`` 时不使用线性速率预测，仍执行实际累计时间、阶段上限、24h
      总预算与内存硬限制。并行阶段至少等首轮 worker 完成后才进入速率预测。

    ``planned_seconds`` / ``cap_seconds`` 的实验含义与票面不变；预算仍是 24h。
    """

    def __init__(
        self,
        ledger: ExecutionLedger,
        handle: ExecutionHandle,
        *,
        stage: str,
        planned_seconds: float,
        cap_seconds: float,
        planned_overhead_seconds: float = 0.0,
        planned_remaining_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
        memory_reader: Callable[[], float] | None = None,
        total_budget_seconds: float = TOTAL_BUDGET_SECONDS,
        parent_memory_limit_mib: float = PARENT_MEMORY_LIMIT_MIB,
    ) -> None:
        self.ledger = ledger
        self.handle = handle
        self.stage = stage
        self.planned_seconds = float(planned_seconds)
        self.cap_seconds = float(cap_seconds)
        self.planned_overhead_seconds = float(planned_overhead_seconds)
        if self.planned_seconds < 0.0 or self.cap_seconds < 0.0:
            raise StorageError("阶段 planned / cap 秒数不能为负")
        if self.planned_overhead_seconds < 0.0 or self.planned_overhead_seconds > self.planned_seconds:
            raise StorageError(
                f"planned_overhead_seconds 必须在 [0, planned_seconds]："
                f"{self.planned_overhead_seconds} / {self.planned_seconds}"
            )
        self.planned_work_seconds = max(
            0.0, self.planned_seconds - self.planned_overhead_seconds
        )
        self.clock = clock or time.perf_counter
        self.memory_reader = memory_reader or current_rss_mib
        self.total_budget_seconds = float(total_budget_seconds)
        self.parent_memory_limit_mib = float(parent_memory_limit_mib)
        self.started = self.clock()
        self.work_started: float | None = None
        self.committed_other = ledger.committed_seconds(
            exclude_attempt_path=handle.record_path
        )
        if planned_remaining_seconds is None:
            attempted = ledger.stages_with_attempts(
                exclude_attempt_path=handle.record_path
            )
            self.planned_remaining = sum(
                plan
                for name, plan in TICKET03_STAGE_PLANS.items()
                if name != stage and name not in attempted
            ) + FUTURE_PLANNED_SECONDS
        else:
            self.planned_remaining = float(planned_remaining_seconds)
        self.max_rss_mib = 0.0
        self.last_summary: dict[str, Any] | None = None

    def elapsed(self) -> float:
        return max(0.0, self.clock() - self.started)

    def begin_work(self) -> float:
        """标记一次性开销结束、实际工作量开始；可重复调用（第一次生效）。"""
        if self.work_started is None:
            self.work_started = self.clock()
        return self.observed_overhead()

    def observed_overhead(self) -> float:
        if self.work_started is None:
            return 0.0
        return max(0.0, self.work_started - self.started)

    def work_elapsed(self) -> float:
        if self.work_started is None:
            return 0.0
        return max(0.0, self.clock() - self.work_started)

    def check(
        self,
        *,
        completed: float,
        total: float,
        label: str,
        counts: Mapping[str, Any] | None = None,
        in_flight_units: float = 0.0,
        in_flight_fraction: float = 0.5,
        warmup: bool = False,
    ) -> dict[str, Any]:
        if isinstance(completed, bool) or not isinstance(completed, (int, float)) or not math.isfinite(float(completed)) or float(completed) < 0:
            raise StorageError(f"completed 必须是非负有限数：{completed!r}")
        if isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(float(total)) or float(total) < 0:
            raise StorageError(f"total 必须是非负有限数：{total!r}")
        if isinstance(in_flight_units, bool) or not isinstance(in_flight_units, (int, float)) or not math.isfinite(float(in_flight_units)) or float(in_flight_units) < 0:
            raise StorageError(f"in_flight_units 必须是非负有限数：{in_flight_units!r}")
        if isinstance(in_flight_fraction, bool) or not isinstance(in_flight_fraction, (int, float)) or not 0.0 <= float(in_flight_fraction) <= 1.0:
            raise StorageError(f"in_flight_fraction 必须在 [0,1]：{in_flight_fraction!r}")
        if not isinstance(warmup, bool):
            raise StorageError(f"warmup 必须是布尔值：{warmup!r}")
        memory = float(self.memory_reader())
        self.max_rss_mib = max(self.max_rss_mib, memory)
        if memory > self.parent_memory_limit_mib:
            raise MemoryLimitError(
                f"parent 当前 RSS {memory:.1f} MiB 超过上限 "
                f"{self.parent_memory_limit_mib:.1f} MiB（stage={self.stage} label={label}）"
            )
        now = self.clock()
        elapsed = max(0.0, now - self.started)
        if elapsed > self.cap_seconds + 1e-9:
            raise BudgetError(
                f"阶段实际累计 {elapsed:.1f}s 超过安全上限 "
                f"{self.cap_seconds:.1f}s（stage={self.stage} label={label}）"
            )
        if self.work_started is None:
            if completed > 0 or in_flight_units > 0:
                raise StorageError(
                    "work 进度已出现但尚未 begin_work()；必须先标记一次性开销结束"
                )
            overhead_elapsed = elapsed
            work_elapsed = 0.0
            predicted_remaining_work = self.planned_work_seconds
            predicted_stage = (
                max(self.planned_overhead_seconds, elapsed)
                + self.planned_work_seconds
            )
            effective_completed = 0.0
        else:
            overhead_elapsed = self.observed_overhead()
            work_elapsed = max(0.0, now - self.work_started)
            if total > 0:
                effective_completed = min(
                    float(total),
                    float(completed) + float(in_flight_units) * float(in_flight_fraction),
                )
            else:
                effective_completed = 0.0
            use_rate = (
                not warmup
                and total > 0
                and effective_completed > 0
                and work_elapsed > 0
            )
            if use_rate:
                rate = work_elapsed / effective_completed
                predicted_remaining_work = max(
                    0.0, rate * (float(total) - effective_completed)
                )
            else:
                predicted_remaining_work = max(
                    0.0, self.planned_work_seconds - work_elapsed
                )
            predicted_stage = (
                overhead_elapsed + work_elapsed + predicted_remaining_work
            )
        predicted_remaining_stage = max(0.0, predicted_stage - elapsed)
        if predicted_stage > self.cap_seconds + 1e-9:
            raise BudgetError(
                f"阶段预计总时长 {predicted_stage:.1f}s 超过安全上限 "
                f"{self.cap_seconds:.1f}s（stage={self.stage} label={label} "
                f"completed={completed}/{total} in_flight={in_flight_units} "
                f"warmup={warmup}）"
            )
        projected_total = (
            self.committed_other + predicted_stage + self.planned_remaining
        )
        if projected_total > self.total_budget_seconds + 1e-9:
            raise BudgetError(
                f"预计实验总时长 {projected_total:.1f}s 超过 24h 上限 "
                f"{self.total_budget_seconds:.1f}s（stage={self.stage} label={label}）"
            )
        summary = {
            "stage": self.stage,
            "label": label,
            "elapsed_seconds": round(elapsed, 6),
            "overhead_seconds": round(overhead_elapsed, 6),
            "work_elapsed_seconds": round(work_elapsed, 6),
            "predicted_remaining_seconds": round(predicted_remaining_stage, 6),
            "predicted_remaining_work_seconds": round(predicted_remaining_work, 6),
            "predicted_stage_seconds": round(predicted_stage, 6),
            "projected_total_seconds": round(projected_total, 6),
            "parent_rss_mib": round(memory, 2),
            "completed": float(completed),
            "total": float(total),
            "effective_completed_units": round(effective_completed, 6),
            "in_flight_units": round(float(in_flight_units), 6),
            "in_flight_fraction": round(float(in_flight_fraction), 6),
            "warmup": bool(warmup),
            "planned_overhead_seconds": round(self.planned_overhead_seconds, 6),
            "planned_work_seconds": round(self.planned_work_seconds, 6),
        }
        fields: dict[str, Any] = {
            "wall_seconds": round(elapsed, 6),
            "overhead_seconds": round(overhead_elapsed, 6),
            "work_elapsed_seconds": round(work_elapsed, 6),
            "predicted_remaining_work_seconds": round(predicted_remaining_work, 6),
            "projected_stage_seconds": round(predicted_stage, 6),
            "projected_total_seconds": round(projected_total, 6),
            "parent_rss_mib": round(memory, 2),
            "max_parent_rss_mib": round(self.max_rss_mib, 2),
            "progress_completed": float(completed),
            "progress_total": float(total),
            "progress_label": label,
            "progress_in_flight_units": round(float(in_flight_units), 6),
            "progress_in_flight_fraction": round(float(in_flight_fraction), 6),
            "progress_warmup": bool(warmup),
            "progress_effective_completed_units": round(effective_completed, 6),
            "planned_overhead_seconds": round(self.planned_overhead_seconds, 6),
            "planned_work_seconds": round(self.planned_work_seconds, 6),
        }
        if counts:
            fields.update(counts)
        self.ledger.update(self.handle, **fields)
        self.last_summary = summary
        return summary

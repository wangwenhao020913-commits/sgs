#!/usr/bin/env python3
"""H1/02a：H0 冻结证据来源核验（只读，不跑 H0 分支）。

- 3024 条原始短支：attempt-1 `work-p3/p3-short-worker-*.json`，覆盖 189 个非计时槽；
- 48 条计时短支：仅允许 `work-p3/consistency/p3-short-worker-*.json` 的一致性副本，且其
  语义摘要必须等于 `pricing.consistency.short.digest_formal`；明确标记来源；
- 冻结 choices 的 d / C / C0 / 回退逐点核对；不额外运行 H0、不使用 attempt-2。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from sgs_train import vteacher as V


def canonical_digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def semantic_branch(branch: Mapping[str, Any] | None) -> Any:
    if branch is None:
        return None
    keys = (
        "kind",
        "reason",
        "u",
        "u0",
        "u0_reason",
        "v",
        "direct_terminal",
        "boundary_hit",
        "boundary_dirty",
        "dirty_problems",
        "limit_exceeded",
        "limit_kind",
        "root_actor_dead",
        "camp_extinct_unfinished",
        "root_side",
        "root_camp",
        "root_v",
        "root_reading_failure",
        "slot",
        "action",
        "action_index",
        "j",
        "r",
        "steps",
        "asks",
        "prefix_steps",
        "prefix_asks",
        "won",
        "outcome",
        "draw_reason",
        "continuation_seed",
        "continuation_keep",
        "flags",
        "terminal",
        "readout",
    )
    return {key: branch.get(key) for key in keys if key in branch}


def branch_digest(entries: Sequence[Mapping[str, Any]]) -> str:
    rows = []
    for entry in entries:
        rows.append(
            {
                "key": [
                    entry.get("slot_no"),
                    entry.get("action_slot"),
                    entry.get("j"),
                    entry.get("r"),
                ],
                "branch": semantic_branch(entry.get("branch")),
                "error": entry.get("error"),
            }
        )
    rows.sort(key=lambda row: json.dumps(row["key"], sort_keys=True))
    return canonical_digest(rows)


def verify_self_digest(data: Mapping[str, Any], key: str) -> None:
    if key not in data:
        raise ValueError(f"缺冻结摘要字段 {key}")
    body = {name: value for name, value in data.items() if name != key}
    expected = canonical_digest(body)
    if data[key] != expected:
        raise ValueError(f"{key} 与载荷不一致")


def verify_pricing_links(
    manifest: Mapping[str, Any],
    choices: Mapping[str, Any],
    pricing: Mapping[str, Any],
) -> None:
    checks = (
        ("pricing.manifest_sha256", pricing.get("manifest_sha256"), manifest.get("manifest_sha256")),
        ("choices.manifest_sha256", choices.get("manifest_sha256"), manifest.get("manifest_sha256")),
        ("pricing.choices_sha256", pricing.get("choices_sha256"), choices.get("choices_sha256")),
        ("pricing.environment_sha256", pricing.get("environment_sha256"), manifest.get("environment_sha256")),
        ("choices.environment_sha256", choices.get("environment_sha256"), manifest.get("environment_sha256")),
    )
    for label, got, want in checks:
        if got != want:
            raise ValueError(f"{label} 摘要关联失败")


def short_expected_keys(slots: set[int] | Sequence[int]) -> set[tuple[int, str, int]]:
    slots_set = set(slots)
    if not slots_set:
        raise ValueError("预期槽集合不能为空")
    return {
        (int(slot), label, j)
        for slot in slots_set
        for j in range(V.VTEACHER_SHORT_SAMPLES)
        for label in ("A", "B")
    }


def validate_h0_entries(
    entries: Sequence[Mapping[str, Any]],
    manifest: Mapping[str, Any],
    *,
    source: str,
    expected_slots: set[int],
) -> dict[tuple[int, str, int], Mapping[str, Any]]:
    """逐支校验外层 entry 与 branch 任务绑定、error、唯一键和完整配对。"""
    points = {point["slot_no"]: point for point in manifest["points"]}
    branches: dict[tuple[int, str, int], Mapping[str, Any]] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise ValueError(f"{source}[{index}] 不是对象")
        if "error" not in entry:
            raise ValueError(f"{source}[{index}] 缺 error 字段")
        if entry.get("error") is not None:
            raise ValueError(f"{source}[{index}] 带 error：{entry.get('error')!r}")
        for name in ("seed", "seq", "seat", "role", "r"):
            if name not in entry:
                raise ValueError(f"{source}[{index}] 外层缺 {name}")
        slot = entry.get("slot_no")
        action_slot = entry.get("action_slot")
        j = entry.get("j")
        if type(slot) is not int or slot not in points or slot not in expected_slots:
            raise ValueError(f"{source}[{index}] slot_no 非法：{slot!r}")
        if action_slot not in ("A", "B"):
            raise ValueError(f"{source}[{index}] action_slot 非法：{action_slot!r}")
        if type(j) is not int or not 0 <= j < V.VTEACHER_SHORT_SAMPLES:
            raise ValueError(f"{source}[{index}] j 非法：{j!r}")
        key = (slot, str(action_slot), j)
        if key in branches:
            raise ValueError(f"{source} 重复键 {key}")
        branch = entry.get("branch")
        if not isinstance(branch, Mapping):
            raise ValueError(f"{source}[{index}] 缺 branch")
        point = points[slot]
        if V.vteacher_seed_int(entry["seed"]) != V.vteacher_seed_int(point["seed"]):
            raise ValueError(f"{source} {key} 外层 seed 与 manifest 不一致")
        for name in ("seq", "seat"):
            if type(entry[name]) is not int or entry[name] != point[name]:
                raise ValueError(f"{source} {key} 外层 {name} 与 manifest 不一致")
        if entry["role"] != point["role"]:
            raise ValueError(f"{source} {key} 外层 role 与 manifest 不一致")
        if entry["r"] is not None:
            raise ValueError(f"{source} {key} 外层 r 非 None")
        action_text = point["actual"]["action"] if action_slot == "A" else point["challenge"]["action"]
        expected_index = list(point["candidates"]).index(action_text)
        for name, want in (
            ("slot", action_slot),
            ("j", j),
            ("seed", point["seed"]),
            ("seq", point["seq"]),
            ("seat", point["seat"]),
            ("role", point["role"]),
            ("r", None),
            ("action", action_text),
            ("action_index", expected_index),
            ("sample_hidden", True),
        ):
            if branch.get(name) != want:
                raise ValueError(
                    f"{source} {key} branch.{name} 任务绑定失败：{branch.get(name)!r} != {want!r}"
                )
        if type(branch.get("root_actor_dead")) is not bool:
            raise ValueError(f"{source} {key} root_actor_dead 非布尔")
        branches[key] = branch
    got_slots = {key[0] for key in branches}
    if got_slots != expected_slots:
        raise ValueError(f"{source} 槽覆盖失败：缺 {sorted(expected_slots - got_slots)}")
    for slot in sorted(expected_slots):
        for j in range(V.VTEACHER_SHORT_SAMPLES):
            for action_slot in ("A", "B"):
                if (slot, action_slot, j) not in branches:
                    raise ValueError(f"{source} 缺配对槽 {slot} j={j} {action_slot}")
    return branches


def verify_h1_h0_checkpoints(
    h1_entries: Sequence[Mapping[str, Any]],
    h0_branches: Mapping[tuple[int, str, int], Mapping[str, Any]],
    *,
    expected_keys: set[tuple[int, str, int]],
) -> dict[str, Any]:
    """H1 经过 H0 时逐支 U/U0/原因回证；显式预期键集合，缺支/重复/错绑都停。"""
    if not expected_keys:
        raise ValueError("H1 回证必须给非空预期键集合")
    if not h1_entries:
        raise ValueError("H1 回证输入为空")
    seen: set[tuple[int, str, int]] = set()
    for index, entry in enumerate(h1_entries):
        if not isinstance(entry, Mapping):
            raise ValueError(f"H1 回证[{index}] 不是对象")
        for name in ("slot_no", "action_slot", "j", "seed", "seq", "seat", "role", "r", "error"):
            if name not in entry:
                raise ValueError(f"H1 回证[{index}] 外层缺 {name}")
        if entry.get("error") is not None:
            raise ValueError(f"H1 回证[{index}] 带 error：{entry.get('error')!r}")
        key = (entry.get("slot_no"), str(entry.get("action_slot")), entry.get("j"))
        if key not in expected_keys:
            raise ValueError(f"H1 回证出现预期外键 {key}")
        if key in seen:
            raise ValueError(f"H1 回证重复键 {key}")
        if key not in h0_branches:
            raise ValueError(f"H1 回证缺 H0 键 {key}")
        h1_branch = entry.get("branch")
        if not isinstance(h1_branch, Mapping):
            raise ValueError(f"H1 回证 {key} 缺 branch")
        if not isinstance(h1_branch.get("h1"), Mapping):
            raise ValueError(f"H1 回证 {key} 缺 h1 子对象")
        h0_branch = h0_branches[key]
        for name in ("slot", "j", "action", "action_index", "sample_hidden", "seed", "seq", "seat", "role", "r"):
            if name not in h1_branch:
                raise ValueError(f"H1 回证 {key} branch 缺 {name}")
            if h1_branch.get(name) != h0_branch.get(name):
                raise ValueError(f"H1 回证 {key} 任务 {name} 与 H0 不一致")
        if h1_branch.get("slot") != entry.get("action_slot"):
            raise ValueError(f"H1 回证 {key} branch.slot 与外层 action_slot 不一致")
        if h1_branch.get("j") != entry.get("j"):
            raise ValueError(f"H1 回证 {key} branch.j 与外层 j 不一致")
        if h1_branch.get("sample_hidden") is not True:
            raise ValueError(f"H1 回证 {key} branch.sample_hidden 非 True")
        for name in ("seed", "seq", "seat", "role", "r"):
            if h1_branch.get(name) != entry.get(name):
                raise ValueError(f"H1 回证 {key} 外层/branch {name} 不一致")
        for name in ("kind", "reason", "u", "u0", "u0_reason", "direct_terminal", "boundary_hit", "root_actor_dead", "root_v"):
            if name not in h1_branch or name not in h0_branch:
                raise ValueError(f"H1 回证 {key} 缺字段 {name}")
            if h1_branch.get(name) != h0_branch.get(name):
                raise ValueError(
                    f"H1 经过 H0 的 {key} 字段 {name} 回证失败："
                    f"{h1_branch.get(name)!r} != {h0_branch.get(name)!r}"
                )
        seen.add(key)
    if seen != expected_keys:
        missing = sorted(expected_keys - seen)
        raise ValueError(f"H1 回证缺支：{missing[:8]}（共 {len(missing)}）")
    return {"checked": len(seen), "matches": True, "expected": len(expected_keys)}


def verify_h1_h0_stages(
    *,
    timing_entries: Sequence[Mapping[str, Any]],
    formal_entries: Sequence[Mapping[str, Any]],
    h0_branches: Mapping[tuple[int, str, int], Mapping[str, Any]],
) -> dict[str, Any]:
    """计时 48 与正式 3,024 分别核对预期集合，最后合计 3,072 支。"""
    timing_slots = {0, 64, 128}
    timing_keys = short_expected_keys(timing_slots)
    formal_keys = short_expected_keys(set(range(V.VTEACHER_SLOT_TOTAL)) - timing_slots)
    timing = verify_h1_h0_checkpoints(timing_entries, h0_branches, expected_keys=timing_keys)
    formal = verify_h1_h0_checkpoints(formal_entries, h0_branches, expected_keys=formal_keys)
    if timing_keys | formal_keys != short_expected_keys(set(range(V.VTEACHER_SLOT_TOTAL))):
        raise ValueError("H1 计时/正式阶段未完整覆盖 3,072 支")
    return {
        "timing": timing,
        "formal": formal,
        "covered": timing["checked"] + formal["checked"],
        "expected_total": len(timing_keys) + len(formal_keys),
    }


def load_entries(directory: Path, pattern: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in sorted(directory.glob(pattern)):
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries.extend(payload.get("results", []))
    return entries


def verify_h0_sources(attempt_dir: Path) -> dict[str, Any]:
    work = attempt_dir / "work-p3"
    manifest_path = attempt_dir / "manifest.json"
    choices_path = attempt_dir / "choices.json"
    pricing_path = attempt_dir / "pricing.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    choices = json.loads(choices_path.read_text(encoding="utf-8"))
    pricing = json.loads(pricing_path.read_text(encoding="utf-8"))
    verify_self_digest(manifest, "manifest_sha256")
    verify_self_digest(choices, "choices_sha256")
    verify_self_digest(pricing, "pricing_sha256")
    verify_pricing_links(manifest, choices, pricing)
    timing_digest = pricing.get("consistency", {}).get("short", {}).get("digest_formal")
    if not timing_digest:
        raise ValueError("pricing 缺 consistency.short.digest_formal")

    raw = load_entries(work, "p3-short-worker-*.json")
    timing = load_entries(work / "consistency", "p3-short-worker-*.json")
    raw_slots = {entry.get("slot_no") for entry in raw}
    timing_slots = {entry.get("slot_no") for entry in timing}
    expected_timing = {0, 64, 128}
    if len(raw) != 3024 or raw_slots != set(range(192)) - expected_timing:
        raise ValueError(f"原始短支覆盖异常：{len(raw)} 条 / {len(raw_slots)} 槽")
    if len(timing) != 48 or timing_slots != expected_timing:
        raise ValueError(f"计时一致性副本异常：{len(timing)} 条 / {sorted(timing_slots)}")
    raw_branches = validate_h0_entries(
        raw, manifest, source="primary_raw", expected_slots=set(range(192)) - expected_timing
    )
    timing_branches = validate_h0_entries(
        timing, manifest, source="consistency_timing_copy", expected_slots=expected_timing
    )
    computed_timing = branch_digest(timing)
    raw_digest = branch_digest(raw)
    if computed_timing != timing_digest:
        raise ValueError(
            f"计时副本语义摘要不符：{computed_timing[:12]}… != {timing_digest[:12]}…"
        )

    branches: dict[int, list[dict[str, Any]]] = {}
    source: dict[int, str] = {}
    for (slot, _action_slot, _j), branch in raw_branches.items():
        branches.setdefault(slot, []).append(dict(branch))
        source[slot] = "primary_raw"
    for (slot, _action_slot, _j), branch in timing_branches.items():
        branches.setdefault(slot, []).append(dict(branch))
        source[slot] = "consistency_timing_copy"

    manifest_by_slot = {point["slot_no"]: point for point in manifest["points"]}
    choices_by_slot = {point["slot_no"]: point for point in choices["points"]}
    if set(branches) != set(range(192)):
        raise ValueError("合并后的 H0 槽不是 0…191")
    point_reports: list[dict[str, Any]] = []
    for slot in range(192):
        point = manifest_by_slot[slot]
        frozen = choices_by_slot[slot]
        branch_rows = branches[slot]
        if len(branch_rows) != 16:
            raise ValueError(f"槽 {slot} H0 分支不是 16 支")
        rebuilt = V.vteacher_short_point_from_branches(
            slot_no=slot,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=list(point["candidates"]),
            action_a=point["actual"]["action"],
            action_b=point["challenge"]["action"],
            branches=branch_rows,
            role=point["role"],
        )
        comparisons = {
            "d": (rebuilt["d"], frozen.get("d")),
            "m1": (rebuilt["C_choice"]["m1"] if rebuilt.get("C_choice") else None, frozen.get("m1")),
            "m2": (rebuilt["C_choice"]["m2"] if rebuilt.get("C_choice") else None, frozen.get("m2")),
            "m1_c0": (rebuilt["C0_choice"]["m1"] if rebuilt.get("C0_choice") else None, frozen.get("m1_c0")),
            "m2_c0": (rebuilt["C0_choice"]["m2"] if rebuilt.get("C0_choice") else None, frozen.get("m2_c0")),
            "half_agree": (rebuilt["C_choice"]["half_agree"] if rebuilt.get("C_choice") else None, frozen.get("half_agree")),
            "half_agree_c0": (rebuilt["C0_choice"]["half_agree"] if rebuilt.get("C0_choice") else None, frozen.get("half_agree_c0")),
            "d0": (rebuilt.get("d0"), frozen.get("d0")),
            "C": (rebuilt["C"], frozen.get("C")),
            "C0": (rebuilt["C0"], frozen.get("C0")),
            "C_raw": (rebuilt.get("C_raw"), frozen.get("C_raw")),
            "C0_raw": (rebuilt.get("C0_raw"), frozen.get("C0_raw")),
            "z": (1 if rebuilt["C"] == "B" else 0, frozen.get("z")),
            "z0": (1 if rebuilt["C0"] == "B" else 0, frozen.get("z0")),
            "fallback_reasons": (rebuilt.get("fallback_reasons"), frozen.get("fallback_reasons")),
            "c0_fallback_reasons": (rebuilt.get("c0_fallback_reasons"), frozen.get("c0_fallback_reasons")),
            "root_actor_dead": (rebuilt.get("root_actor_dead"), frozen.get("root_actor_dead")),
            "forced_a": (rebuilt.get("forced_a"), frozen.get("forced_a")),
            "root_v": (rebuilt.get("root_v"), frozen.get("root_v")),
        }
        for name, (got, want) in comparisons.items():
            if got != want:
                raise ValueError(f"槽 {slot} H0 {name} 与冻结 choices 不一致")
        kinds = {
            "terminal": sum(1 for branch in branch_rows if branch["kind"] == "terminal"),
            "boundary": sum(1 for branch in branch_rows if branch["kind"] == "boundary"),
            "fallback": sum(1 for branch in branch_rows if branch["kind"] == "fallback"),
        }
        if kinds != frozen.get("short_branch_kinds"):
            raise ValueError(f"槽 {slot} H0 short_branch_kinds 与冻结 choices 不一致")
        if kinds["terminal"] != frozen.get("short_terminal_branches"):
            raise ValueError(f"槽 {slot} H0 short_terminal_branches 与冻结 choices 不一致")
        if (kinds["terminal"] > 0) != frozen.get("short_direct_terminal"):
            raise ValueError(f"槽 {slot} H0 short_direct_terminal 与冻结 choices 不一致")
        point_reports.append(
            {
                "slot_no": slot,
                "source": source[slot],
                "branches": len(branch_rows),
                "d_ok": True,
                "m1_m2_ok": True,
                "C_ok": True,
                "C0_ok": True,
                "fallback_ok": True,
                "c0_fallback_ok": True,
                "kinds_ok": True,
            }
        )
    return {
        "expected_formal_keys": len(raw_branches),
        "expected_timing_keys": len(timing_branches),
        "expected_total_keys": len(raw_branches) + len(timing_branches),
        "primary_raw_branches": len(raw),
        "primary_raw_slots": len(raw_slots),
        "timing_copy_branches": len(timing),
        "timing_copy_slots": sorted(timing_slots),
        "timing_digest_formal": timing_digest,
        "timing_digest_computed": computed_timing,
        "raw_source_digest": raw_digest,
        "timing_source_digest": computed_timing,
        "points": point_reports,
        "note": "计时短支只使用经 digest_formal 验证的一致性副本；未额外运行 H0，未使用 attempt-2。",
    }



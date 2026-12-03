#!/usr/bin/env python3
"""武将语音缺口报告：技能 / 阵亡 / 胜利 三栏（只读，不写盘）。

口径（``.scratch/skills-voice/spec.md`` §7 / §9）：素材与"今天会不会响"是两件事，报告要能
分开看出**没素材**、**搬运漏了**、**暂缓/没锚点**，否则会把自己忘了拷文件误当成引擎不响。

- 读**落盘后的** ``pic/portraits/**/voice/``（不是素材盘）——它同时能发现"搬运漏了"。
- 技能一栏按仓内每个 (武将, 技能中文名) 判；阵亡 / 胜利 按武将判。
- ``--json`` 给机读；``--strict`` 有缺口即非零退出（默认只报告、退出 0）。

用法::

    python3 tools/voice-gap.py
    python3 tools/voice-gap.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # SGS/
OUT = ROOT / "pic" / "portraits"

DEFERRED: frozenset[str] = frozenset({"hero.jiaxu_mobile.weimu"})
"""**暂缓**（用户 2026-12-04 裁定）：有素材但本批整条不做（不亮字不出声），单开一张票。"""

CATEGORIES = ("阵亡", "胜利")
"""非技能语音的子目录名（与 spec §3 的目录形状一致）。"""


def load_heroes() -> list[dict]:
    """仓内全部武将（与 ``build-portraits.py`` 同源）。"""
    heroes: list[dict] = []
    for path in sorted((ROOT / "src" / "sgs" / "data" / "files").glob("heroes.*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        heroes.extend(document.get("heroes") or [])
    return heroes


def files_in(folder: Path) -> list[str]:
    """这个语音目录下的全部 mp3（含变体子目录，相对 ``folder`` 的 posix 路径）。"""
    if not folder.is_dir():
        return []
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*.mp3"))


def collect() -> dict[str, object]:
    """把三栏缺口算成一份可打印 / 可序列化的表。"""
    heroes = load_heroes()
    silent_heroes: list[str] = []
    missing_skills: list[dict[str, str]] = []
    deferred: list[dict[str, str]] = []
    missing_categories: dict[str, list[str]] = {name: [] for name in CATEGORIES}
    covered_skills = 0
    for hero in heroes:
        name = str(hero["name"])
        true_name = str(hero.get("true_name") or name)
        voice = OUT / true_name / name / "voice"
        any_file = bool(files_in(voice))
        if not any_file:
            silent_heroes.append(name)
        for skill in hero.get("skills") or []:
            skill_id = f"hero.{hero['id']}.{skill['id']}"
            found = files_in(voice / str(skill["name"]))
            if skill_id in DEFERRED:
                deferred.append({"hero": name, "skill": str(skill["name"]), "id": skill_id})
                continue
            if found:
                covered_skills += 1
            else:
                missing_skills.append({"hero": name, "skill": str(skill["name"]), "id": skill_id})
        for category in CATEGORIES:
            if not files_in(voice / category):
                missing_categories[category].append(name)
    return {
        "heroes": len(heroes),
        "covered_skills": covered_skills,
        "silent_heroes": silent_heroes,
        "missing_skills": missing_skills,
        "deferred": deferred,
        "missing_categories": missing_categories,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="voice-gap",
        description="报告 pic/portraits/**/voice/ 下 技能 / 阵亡 / 胜利 三栏缺口。",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON（机读）")
    parser.add_argument("--strict", action="store_true", help="有缺口即非零退出")
    args = parser.parse_args(argv)

    report = collect()
    missing_categories = report["missing_categories"]
    gaps = (
        len(report["missing_skills"])
        + sum(len(seats) for seats in missing_categories.values())
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1 if args.strict and gaps else 0

    print(
        f"武将 {report['heroes']} 个；技能有台词 {report['covered_skills']} 条；"
        f"整只没有声音的武将 {len(report['silent_heroes'])} 个"
    )
    print(f"\n一、技能缺素材（{len(report['missing_skills'])} 条）")
    for row in report["missing_skills"]:
        print(f"  {row['hero']:<12}{row['skill']:<8}{row['id']}")
    print(f"\n二、阵亡 / 胜利（每栏逐武将）")
    for category in CATEGORIES:
        seats = missing_categories[category]
        print(f"  {category}：缺 {len(seats)} / {report['heroes']} —— {', '.join(seats[:10])}"
              + (" …" if len(seats) > 10 else ""))
    print(f"\n三、暂缓（有素材但本批不做，{len(report['deferred'])} 条）")
    for row in report["deferred"]:
        print(f"  {row['hero']:<12}{row['skill']:<8}{row['id']}（文件已落盘，引擎不亮字不出声）")
    print(f"\n合计缺口 {gaps} 条")
    return 1 if args.strict and gaps else 0


if __name__ == "__main__":
    raise SystemExit(main())

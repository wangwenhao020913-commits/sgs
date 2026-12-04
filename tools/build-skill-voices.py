#!/usr/bin/env python3
"""把用户素材盘里的**原皮**技能台词搬进 ``pic/portraits/**/voice/``（只读素材盘，只写 pic/）。

口径（``.scratch/skills-voice/spec.md`` §3 / §8）：

- 只搬**原皮**：文件名是两段式 ``<武将>_<技能>_<n>.mp3``；带皮肤段的
  ``<武将>_<皮肤>_<技能>_<n>.mp3`` **跳过**（玩家自己丢进目录才生效）。
- **第二个来源 = 武将素材目录**（用户 2026-12-04）：``<素材盘>/<包>/<武将>√/台词/`` 下的
  ``<技能>_<n>_<台词文本>.mp3``（标了 √ 的目录名去掉角标再匹配）。这一档只**补空档**：
  同一 ``<武将>_<技能>_<n>`` 已在 ``skill_audio`` 里有 ⇒ 以它为准，不重复搬、不覆盖。
  落点文件名统一成 ``<显示名>_<技能>_<n>.mp3``（与 ``skill_audio`` 那一档同形）。
- 武将匹配：显示名优先、``true_name`` 回退，**大小写不敏感**（素材盘里是
  ``sp庞统_展骥_1.mp3``，仓里的显示名是 ``SP庞统``）。真名复用不算借嗓
  （``吕布_无双`` 同时喂界吕布）。
- 落点 ``<真名>/<显示名>/voice/<技能中文名>/<原文件名>``；**文件名不改**，从素材盘直接复制。
- 幂等：已存在且字节相同 ⇒ 跳过；字节不同 ⇒ 默认**不覆盖**（``--force`` 才覆盖）。
- ``--check`` 只报差集（缺 / 多 / 不一致），不写盘，不一致即非零退出。

用法::

    python3 tools/build-skill-voices.py                 # 搬
    python3 tools/build-skill-voices.py --dry-run       # 只看计划
    python3 tools/build-skill-voices.py --check         # CI / 提交前核一遍
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # SGS/
DEFAULT_SRC = Path("/mnt/d/SGS_HEROS/skill_audio")  # Windows 上是 D:\SGS_HEROS\skill_audio
OUT = ROOT / "pic" / "portraits"

# 原皮：`<武将>_<技能>_<n>.mp3`，允许后面跟 `_160CBR` 与 ` (432_11066_1)` 这类来源后缀。
ORIGINAL = re.compile(
    r"^(?P<hero>[^_]+)_(?P<skill>[^_]+)_(?P<index>\d+)(?: \([^()]*\))?(?:_160CBR)?\.mp3$"
)

VARIANTS: dict[str, dict[int, str]] = {
    # 台词变体：**同一个技能按效果分支念不同的话**（spec §3 / 票 02 的整军）。
    # 键 = 武将数据里的全限定技能 id（`heroes.*.json`，不是引擎的 `…_mark` 段），
    # 值 = {序号: 变体目录名}；不在表里的技能平铺在 `voice/<技能>/`。
    # 皇甫嵩【整军】（用户 2026-12-04）：1、2 = 整肃成功（随机抽），3 = 整肃失败。
    "hero.huangfusong.zhengjun": {1: "成功", 2: "成功", 3: "失败"},
}

SUFFIXES: tuple[str, ...] = ("移动版", "标准版", "自制版", "OL版", "版")
"""版字尾（与 ``tools/build-portraits.py`` 同一份）：素材盘的键是**去版字尾**的 OL 武将名
（``界徐盛`` / ``神关羽`` / ``势赵云``），而仓里的显示名常带 ``移动版``（``界徐盛移动版``）。"""

HERO_LINES_DIR = "台词"
"""武将素材目录里的台词子目录名（``<素材盘>/<包>/<武将>/台词/``）。"""

HERO_LINES = re.compile(r"^(?P<skill>[^_]+)_(?P<index>\d+)(?:_[^.]*)?\.mp3$")
"""武将素材目录的命名：``<技能>_<n>_<台词文本>.mp3``（文本段可缺省）。"""

DONE_MARKERS: tuple[str, ...] = ("√", "✓", "✅")
"""用户给"这个武将填完了"打的角标（``神姜维√``）——匹配前去掉。"""

CATEGORIES: tuple[str, ...] = ("阵亡", "胜利")
"""非技能语音的类别目录：文件名里的"技能段"是它们时，落到 ``voice/<类别>/``。

它们不属于任何一条技能，所以不查武将数据里的技能表，直接按类别匹配。
"""

MANUAL_NOTE = "手动新增（自制武将 / 皮肤台词 / 自录）——不算多余，--check 不判红"
"""``voice/`` 里素材盘没有的文件：那是用户手丢的，属于预期形态（spec §8）。"""


@dataclass(frozen=True)
class Plan:
    """一个待搬文件的计划行。"""

    hero_name: str
    true_name: str
    skill: str
    source: Path
    target: Path
    via: str = "显示名"
    """文件是按哪个名字匹配到的：``显示名`` / ``真名``（后者 = 真名复用，值得人核对一眼）。"""


def load_heroes() -> list[dict]:
    """仓内全部武将（与 ``build-portraits.py`` 同源：``heroes.*.json`` 的数据顺序）。"""
    heroes: list[dict] = []
    for path in sorted((ROOT / "src" / "sgs" / "data" / "files").glob("heroes.*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        heroes.extend(document.get("heroes") or [])
    return heroes


SKIN = re.compile(
    r"^(?P<hero>[^_]+)_(?P<skin>[^_]+)_(?P<skill>[^_]+)_(?P<index>\d+)"
    r"(?: \([^()]*\))?(?:_160CBR)?\.mp3$"
)
"""皮肤段：``<武将>_<皮肤>_<技能>_<n>.mp3``。``SKILL_687_400_1.mp3`` 这类原始名不匹配。"""


def scan_source(
    src: Path,
) -> tuple[dict[str, dict[str, list[Path]]], dict[str, dict[str, list[tuple[str, Path]]]]]:
    """素材盘 → ``(原皮表, 皮肤表)``。

    原皮表 = ``{武将 casefold: {技能: [文件]}}``；皮肤表 = ``{武将 casefold: {技能:
    [(皮肤名, 文件)]}}``。皮肤段**不进原皮池**（spec Q4），只在"这条技能一条原皮线都没有"
    时兜底（用户 2026-12-04：标黄月英的【集智】全盘只有皮肤「奇智女杰」那一条）。
    """
    original: dict[str, dict[str, list[Path]]] = {}
    skins: dict[str, dict[str, list[tuple[str, Path]]]] = {}
    for path in sorted(src.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".mp3":
            continue
        matched = ORIGINAL.match(path.name)
        if matched:
            hero = matched.group("hero").casefold()
            original.setdefault(hero, {}).setdefault(matched.group("skill"), []).append(path)
            continue
        skin = SKIN.match(path.name)
        if skin:
            hero = skin.group("hero").casefold()
            skins.setdefault(hero, {}).setdefault(skin.group("skill"), []).append(
                (skin.group("skin"), path)
            )
    return original, skins


def _folder_hero_name(name: str) -> str:
    """武将素材目录名 → 武将名（去掉用户打的"已完成"角标与首尾空白）。"""
    cleaned = name.strip()
    for marker in DONE_MARKERS:
        if cleaned.endswith(marker):
            cleaned = cleaned[: -len(marker)].strip()
    return cleaned


def scan_hero_folders(root: Path) -> dict[str, dict[str, list[tuple[int, Path]]]]:
    """武将素材目录 → ``{武将 casefold: {技能: [(序号, 文件)]}}``。

    目录形状 = ``<素材盘>/<包>/<武将>√/台词/<技能>_<n>_<台词文本>.mp3``。只收**台词**子目录
    （立绘在同一个武将目录里、由 `build-portraits.py` 管）。序号取整数，落点文件名按
    ``<显示名>_<技能>_<n>.mp3`` 重新拼（与 ``skill_audio`` 那一档同形，才能按同一格去重）。
    """
    table: dict[str, dict[str, list[tuple[int, Path]]]] = {}
    if not root.is_dir():
        return table
    for pack_dir in sorted(root.iterdir()):
        if not pack_dir.is_dir():
            continue
        for hero_dir in sorted(pack_dir.iterdir()):
            lines_dir = hero_dir / HERO_LINES_DIR
            if not hero_dir.is_dir() or not lines_dir.is_dir():
                continue
            hero_key = _folder_hero_name(hero_dir.name).casefold()
            if not hero_key:
                continue
            for path in sorted(lines_dir.glob("*.mp3")):
                matched = HERO_LINES.match(path.name)
                if matched is None:
                    continue
                table.setdefault(hero_key, {}).setdefault(
                    matched.group("skill"), []
                ).append((int(matched.group("index")), path))
    return table


def plan_for(
    heroes: list[dict],
    source: dict[str, dict[str, list[Path]]],
    skins: dict[str, dict[str, list[tuple[str, Path]]]] | None = None,
    folder_source: dict[str, dict[str, list[tuple[int, Path]]]] | None = None,
) -> list[Plan]:
    """按"显示名 → 真名"**逐技能**匹配出全部待搬文件。

    两个名字的素材表要**合并**而不是二选一：素材盘里 `界华雄` 目录存在（只有恃勇），
    而「耀武」的台词挂在 `华雄` 名下（真名复用）——按"显示名命中就整个用它"会把耀武漏掉。
    """
    plans: list[Plan] = []
    for hero in heroes:
        name = str(hero["name"])
        true_name = str(hero.get("true_name") or name)
        candidates = _candidate_keys(name, true_name)
        # ``source`` 的键是小写（素材盘的武将段统一 casefold），查表必须同样 casefold：
        # ``sp庞统_展骥`` 才吃得到显示名 ``SP庞统``。
        tables = [(label, source.get(key.casefold()) or {}) for label, key in candidates]

        def pick(key: str) -> tuple[list[Path], str]:
            """按**显示名 → 去版字尾 → 真名**的顺序找；返回 ``(文件, 来源标签)``。

            顺序是硬口径（skills-voice 匹配修复）：素材盘的键是 OL 武将名，仓里的显示名常带
            版字尾。少了"去版字尾"这一档，``界徐盛移动版`` 会直接掉到真名 ``徐盛``——
            于是**界版用了标版的嗓**（全仓曾一次错 15 条技能对）。
            """
            for label, table in tables:
                hit = table.get(key)
                if hit:
                    return hit, label
            if skins:
                # 皮肤兜底（**只在原皮一条都没有时**）：取字典序第一个皮肤，结果确定。
                # 注意变量名：``pick`` 的参数 ``key`` 是**技能名**，这里的 ``hero_key`` 才是
                # 武将键——两者混用过一次，结果是兜底永远取不到（黄月英【集智】曾因此静音）。
                for _label, hero_key in candidates:
                    table = skins.get(hero_key.casefold()) or {}
                    hit = table.get(key)
                    if hit:
                        skin_name, _path = sorted(hit)[0]
                        return [path for _skin, path in sorted(hit)], f"皮肤兜底（{skin_name}）"
            return [], "显示名"

        def fill_from_folders(key: str, category_label: str) -> list[Plan]:
            """武将素材目录的**空档补**：只有这一格在 ``skill_audio`` 里一条都没有时才用。"""
            if not folder_source:
                return []
            for _label, hero_key in candidates:
                rows = (folder_source.get(hero_key.casefold()) or {}).get(key)
                if rows:
                    folder = OUT / true_name / name / "voice" / category_label
                    return [
                        Plan(
                            name,
                            true_name,
                            category_label,
                            path,
                            folder / f"{name}_{key}_{index}.mp3",
                            "武将素材目录",
                        )
                        for index, path in sorted(rows)
                    ]
            return []

        for category in CATEGORIES:
            files, via = pick(category)
            folder = OUT / true_name / name / "voice" / category
            if files:
                for path in files:
                    plans.append(Plan(name, true_name, category, path, folder / path.name, via))
            else:
                plans.extend(fill_from_folders(category, category))
        for skill in hero.get("skills") or []:
            files, via = pick(str(skill["name"]))
            if not files:
                # `skill_audio` 里没有 ⇒ 看武将素材目录（只补空档，见 docstring）。
                plans.extend(fill_from_folders(str(skill["name"]), str(skill["name"])))
                continue
            folder = OUT / true_name / name / "voice" / str(skill["name"])
            variants = VARIANTS.get(f"hero.{hero['id']}.{skill['id']}") or {}
            for path in files:
                matched = ORIGINAL.match(path.name)
                index = int(matched.group("index")) if matched else 0
                variant = variants.get(index)
                target = folder / variant / path.name if variant else folder / path.name
                plans.append(Plan(name, true_name, str(skill["name"]), path, target, via))
    return plans


def _candidate_keys(name: str, true_name: str) -> list[tuple[str, str]]:
    """解析顺序：(标签, 键)。**显示名 → 去版字尾 → 真名**，去重保序（全小写比较）。"""
    ordered: list[tuple[str, str]] = [("显示名", name)]
    stripped = name
    for suffix in SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            stripped = name[: -len(suffix)]
            ordered.append(("去版字尾", stripped))
            break
    ordered.append(("真名", true_name))
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for label, key in ordered:
        folded = key.casefold()
        if not key or folded in seen:
            continue
        seen.add(folded)
        unique.append((label, key))
    return unique


def existing_voice_files() -> set[Path]:
    """``pic/portraits/**/voice/`` 下今天的全部 mp3（相对 ``OUT``，posix 形式）。"""
    found: set[Path] = set()
    for folder in OUT.glob("*/*/voice"):
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.mp3"):
            found.add(path.relative_to(OUT))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build-skill-voices",
        description="把素材盘里的原皮技能台词整理成 pic/portraits/<真名>/<显示名>/voice/<技能>/。",
    )
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help=f"素材盘（缺省 {DEFAULT_SRC}）")
    parser.add_argument(
        "--folder-src",
        type=Path,
        default=DEFAULT_SRC.parent,
        help=f"武将素材目录（``<包>/<武将>√/台词/``；缺省 {DEFAULT_SRC.parent}）",
    )
    parser.add_argument("--check", action="store_true", help="只核差集、不写盘（不一致即非零退出）")
    parser.add_argument("--dry-run", action="store_true", help="打印计划、不写盘")
    parser.add_argument("--force", action="store_true", help="目标字节不同也覆盖")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="删掉 voice/ 里不在本次计划内的 mp3（改过匹配规则后清旧拷贝；先 --dry-run 看清单）",
    )
    parser.add_argument(
        "--list-borrowed",
        action="store_true",
        help="列出\"借真名\"的条目（显示名没有这条台词、回落到真名）",
    )
    args = parser.parse_args(argv)

    if not args.src.is_dir():
        print(f"素材盘不存在：{args.src}（未改动 {OUT}）", file=sys.stderr)
        return 1
    heroes = load_heroes()
    source, skins = scan_source(args.src)
    folder_source = scan_hero_folders(args.folder_src)
    plans = plan_for(heroes, source, skins, folder_source)
    # 两个来源可能指向**同一个**落点（同一技能同序号）：去重保序，先到先得（`skill_audio` 在前）。
    seen_targets: set[Path] = set()
    unique_plans: list[Plan] = []
    for plan in plans:
        if plan.target in seen_targets:
            continue
        seen_targets.add(plan.target)
        unique_plans.append(plan)
    plans = unique_plans
    planned = {plan.target.relative_to(OUT) for plan in plans}
    current = existing_voice_files()

    missing = sorted(planned - current)
    extra = sorted(current - planned)
    stale = [p for p in plans if p.target.exists() and p.target.read_bytes() != p.source.read_bytes()]
    skills = {(plan.hero_name, plan.skill) for plan in plans if plan.skill not in CATEGORIES}
    no_voice = [
        (hero["name"], skill["name"])
        for hero in heroes
        for skill in (hero.get("skills") or [])
        if (str(hero["name"]), str(skill["name"])) not in skills
        and (str(hero.get("true_name") or hero["name"]), str(skill["name"])) not in skills
    ]
    total = sum(plan.source.stat().st_size for plan in plans if not plan.target.exists())
    skill_plans = [plan for plan in plans if plan.skill not in CATEGORIES]
    print(
        f"素材盘 {sum(len(files) for rows in source.values() for files in rows.values())} 个原皮 mp3；"
        f"仓内武将 {len(heroes)} 个；技能文件 {len(skill_plans)} 个 / "
        f"类别文件 {len(plans) - len(skill_plans)} 个（{'、'.join(CATEGORIES)}）"
    )
    print(
        f"待搬 {len(missing)} / 已在位 {len(planned) - len(missing)} / "
        f"手动新增 {len(extra)} / 字节不同 {len(stale)}"
    )
    print(f"没素材的技能对 {len(no_voice)} 条（详见 tools/voice-gap.py）")
    skin_fallback = [plan for plan in plans if str(plan.via).startswith("皮肤兜底")]
    if skin_fallback:
        print(
            f"皮肤兜底 {len(skin_fallback)} 个文件（原皮一条都没有，用皮肤名下那一条；"
            f"{sorted({plan.skill for plan in skin_fallback})}）"
        )
    borrowed = [plan for plan in plans if plan.via == "真名"]
    print(f"借真名 {len(borrowed)} 个文件（显示名 / 去版字尾 都没有、回落到真名；--list-borrowed 看清单）")
    if args.list_borrowed:
        for plan in borrowed:
            print(f"  {plan.hero_name:<14}{plan.skill:<8}← {plan.source.name}")

    if args.check:
        for relative in extra:
            print(f"  {MANUAL_NOTE}：{relative.as_posix()}")
        for plan in stale:
            print(f"  不一致：{plan.target.relative_to(OUT).as_posix()}")
        print(f"  待搬：{len(missing)} 个文件")
        if missing or stale:
            return 1
        print("一致：素材盘的每一条都已在位（手动新增不影响判定）")
        return 0

    if args.dry_run:
        for plan in plans:
            if plan.target.relative_to(OUT) in missing:
                print(f"  {plan.source.name} → {plan.target.relative_to(ROOT).as_posix()}")
        print(f"（dry-run：未写盘，待搬 {len(missing)} 个，约 {total / 1048576:.2f} MB）")
        return 0

    pruned = 0
    if args.prune:
        for relative in sorted(current - planned):
            target = OUT / relative
            try:
                target.unlink()
                pruned += 1
                print(f"  剪掉：{relative.as_posix()}")
            except OSError:
                print(f"  剪不动（跳过）：{relative.as_posix()}", file=sys.stderr)
    copied = skipped = 0
    for plan in plans:
        if plan.target.exists():
            same = plan.target.read_bytes() == plan.source.read_bytes()
            if same or not args.force:
                skipped += 1
                continue
        plan.target.parent.mkdir(parents=True, exist_ok=True)
        plan.target.write_bytes(plan.source.read_bytes())
        copied += 1
    print(f"复制 {copied} / 跳过 {skipped} / 剪掉 {pruned}" + ("" if args.force else "（其中字节不同的一律未覆盖，加 --force 才盖）"))
    print(f"落点 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

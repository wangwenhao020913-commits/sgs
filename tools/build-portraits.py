#!/usr/bin/env python3
"""生成武将立绘资源文件夹（只读外部资源包，只写 ``pic/``）。

口径（用户 2026-11-21 裁决，见 ``.scratch/hero-portraits/DECISIONS.md``）：

- 匹配规则 A+B+C：名字精确 → 去掉「移动版 / 标准版 / 自制版 / OL版 / 版」字尾 →
  「·」前缀只取末段。**不借真名**（界 / 神 / SP 缺图就是缺图，不拿标准版的图顶）。
- 目录形状：``<真名>/<显示名称>/<显示名称>.<扩展名>``；没图也建**空目录**（立绘空位的槽）。
  扩展名按**魔数**定（资源包里有 5 个 ``.jpg`` 实为 PNG 容器）。
- 落点：``SGS/pic/portraits/``（**随仓分发**；版权与移除口径见仓库根 ``NOTICE`` 第 2 节）。
  没图的空目录与 ``index.json`` **不入库**（git 不收空目录；``index.json`` 含本机绝对路径）。
- **默认只增不删**（票 09）：仓内已有的文件一个都不动——源盘没有这张图 ⇒ 仓里那张**保留**；
  源盘那张与仓内那张**字节不同** ⇒ 也**不覆盖**，只列进"冲突"（``--force`` 才换）。
  删除是**显式动作**：``--prune`` 先打印「将删除 N 张」的清单，``--prune --force`` 才落删。
- **只碰自己命名规则内的文件**（``<显示名称>.<jpg|jpeg|png>``）：用户手编的 ``作者.txt`` 与
  ``build-skill-voices.py`` 的地盘 ``voice/**``，连 ``--prune --force`` 都不会碰——两个工具
  因此**互不清场**，跑的顺序不影响结果。
- 幂等：连跑两次产出逐字节相同（第二跑全部落在"未变"）。
- ``pic/portraits/index.json`` 是**生成期快照**（人看用；服务端每次现扫目录，不读它）。
  ``portrait`` 记的是**服务端实际会发的那张**（可能是仓里保留的旧图），``portrait_from``
  区分它来自本次资源包（``pack``）还是仓里保留的（``repo``）。

用法::

    .venv/bin/python tools/build-portraits.py                      # 只增不删（默认）
    .venv/bin/python tools/build-portraits.py --pack /mnt/d/SGS_HEROS
    .venv/bin/python tools/build-portraits.py --force              # 同意覆盖字节不同的那张
    .venv/bin/python tools/build-portraits.py --prune              # 只打印删除清单，不删
    .venv/bin/python tools/build-portraits.py --prune --force      # 真删（清单照样先打印）
"""

from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # SGS/
DEFAULT_PACK = Path("/mnt/d/SGS_HEROS")  # 外部资源包（Windows 上是 D:\SGS_HEROS）
OUT = ROOT / "pic" / "portraits"

sys.path.insert(0, str(ROOT / "tools"))
from sgs_web import descriptions as desc_mod  # noqa: E402  （描述文案的唯一来源）

KINGDOM_LABELS = {
    "wei": "魏",
    "shu": "蜀",
    "wu": "吴",
    "qun": "群",
    "shen": "神",
    # mo-caozhi 票 01 / FW01：魔势力（用户裁定 F6）。
    "mo": "魔",
}
SUFFIXES = ("移动版", "标准版", "自制版", "OL版", "版")

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
"""本工具认的立绘扩展名；**顺序即服务端取值顺序**（``sgs_web/portraits.py`` 同序）：
同一武将目录里同时有 ``X.jpg`` 与 ``X.png`` 时，服务端发出去的是 ``.jpg``。"""


def noise(text: str) -> str:
    """目录名的噪音：``√`` 后缀、空白与**间隔号**（``·``）。

    mo-guanyu 票 01 / 素材接入（用户 2026-12-15）：素材盘目录叫 ``魔关羽``（无间隔号），
    仓里的显示名是 ``魔·关羽`` —— 归一化去掉 ``·`` 后两边相等（A 档精确匹配）。
    既有带 ``·`` 的目录（``锋·关羽√``）同口径，A 档照旧命中。
    """
    return re.sub(r"[√\s·]", "", text)


def _pack_image(hero_dir: Path) -> Path | None:
    """这个武将目录里的形象图：``形象.jpg`` 优先；再认 ``<目录名>.<扩展名>``。

    第二种命名是素材盘里的另一写法（mo-guanyu 票 01：``魔关羽/魔关羽.png``；
    锋·司马懿：``锋·司马懿√/锋·司马懿.jpg``）——目录名去角标 / 间隔号就是文件名本身。
    """
    image = hero_dir / "形象.jpg"
    if image.is_file():
        return image
    name = noise(hero_dir.name)
    for suffix in IMAGE_SUFFIXES:
        candidate = hero_dir / f"{name}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def load_heroes() -> list[dict]:
    """仓内全部武将（标准表 + 各版本包，文件顺序即数据顺序）。"""
    heroes: list[dict] = []
    for path in sorted((ROOT / "src" / "sgs" / "data" / "files").glob("heroes.*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        heroes.extend(document.get("heroes") or [])
    return heroes


def build_pack_index(pack: Path) -> dict[str, Path]:
    """规范目录名 → 形象图路径（443 个目录里 427 个有图）。

    **两种目录形状**（mo-caozhi 票 01 / §0 G）：

    - ``<素材盘>/<包>/<武将>√/形象.jpg``（既有，绝大多数）；
    - ``<素材盘>/<武将>/形象.jpg``（**根目录直放**：魔曹植这一档），故根目录也扫一层。

    根目录那一层放在**后**扫：``setdefault`` 让包目录里的同名胜出，既有匹配结果一个字不改。
    """
    index: dict[str, Path] = {}
    for hero_dir in sorted(pack.glob("*/*")):
        if not hero_dir.is_dir():
            continue
        image = _pack_image(hero_dir)
        if image is not None:
            index.setdefault(noise(hero_dir.name), image)
    if pack.is_dir():
        # 素材盘整个不在（`--pack` 指错 / 盘没挂）不是错误路径：**一张都不动**，
        # 由 `main` 那边按"没有可做的"收尾（否则根目录这一层会把 FileNotFoundError 抛出去）。
        for hero_dir in sorted(pack.iterdir()):
            if not hero_dir.is_dir():
                continue
            image = _pack_image(hero_dir)
            if image is not None:
                index.setdefault(noise(hero_dir.name), image)
    return index


def match(hero: dict, pack: dict[str, Path]) -> tuple[Path | None, str]:
    """A+B+C 匹配；返回 ``(图路径, 规则)``（规则写进快照，供人核对）。

    ``noise`` 已去掉「·」，故 A/B 对「魔·关羽 ↔ 魔关羽」「锋·关羽 ↔ 锋·关羽」两种写法
    都按精确名命中；C 仍是旧口径（带「·」时只取末段）。
    """
    raw = str(hero["name"])
    name = noise(raw)
    if name in pack:
        return pack[name], "A"
    for suffix in SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            stripped = name[: -len(suffix)]
            if stripped in pack:
                return pack[stripped], "B"
            break
    if "·" in raw:
        tail = noise(raw.split("·")[-1])
        if tail in pack:
            return pack[tail], "C"
    return None, "-"


def sniff_ext(path: Path) -> str:
    """按魔数定扩展名（资源包里有 5 个 ``.jpg`` 实为 PNG 容器）。"""
    head = path.read_bytes()[:8]
    if head.startswith(b"\x89PNG"):
        return ".png"
    return ".jpg"


@dataclass(frozen=True)
class Plan:
    """一个武将的落盘计划行（写入与 ``--prune`` 读的是**同一份**）。"""

    hero: dict
    source: Path | None
    rule: str
    hero_dir: Path
    target: Path | None


def portrait_files(hero_dir: Path) -> list[Path]:
    """目录里**本工具命名规则内**的文件：``<显示名称>.<jpg|jpeg|png>``。

    ``作者.txt``（用户手编）、``index.json``（快照）与 ``voice/**``（语音工具的地盘）
    都不合这条规则，所以它们永远进不了"要删"的那份清单。
    """
    if not hero_dir.is_dir():
        return []
    return sorted(
        path
        for path in hero_dir.iterdir()
        if path.is_file()
        and path.stem == hero_dir.name
        and path.suffix.lower() in IMAGE_SUFFIXES
    )


def served_portrait(hero_dir: Path) -> Path | None:
    """服务端**实际会发**的那一张（同族多扩展名时按 :data:`IMAGE_SUFFIXES` 取第一张）。"""
    present = {path.suffix.lower(): path for path in portrait_files(hero_dir)}
    for suffix in IMAGE_SUFFIXES:
        if suffix in present:
            return present[suffix]
    return None


def planned_prune(out: Path, targets: set[str]) -> list[Path]:
    """``out/`` 里**本工具命名规则内**、且不在 ``targets``（本次目标，相对路径）里的那批。

    只扫 ``<out>/<真名>/<显示名称>/`` 这一层：``voice/**`` 在更深一层、``作者.txt`` 不合
    命名规则，两者都进不了这份清单。是否真删由 ``--prune --force`` 决定。
    """
    if not out.is_dir():
        return []
    return sorted(
        path
        for path in out.glob("*/*/*")
        if path.is_file()
        and path.stem == path.parent.name
        and path.suffix.lower() in IMAGE_SUFFIXES
        and path.relative_to(out).as_posix() not in targets
    )


def print_prune(stale: list[Path], out: Path) -> None:
    """打印「将删除」清单（空清单明说一句，不留白）。"""
    if not stale:
        print("没有要删的立绘：仓内每个立绘文件都在本次目标里。")
        return
    print(f"将删除 {len(stale)} 张立绘（本工具命名规则内、且不在本次目标里）：")
    for path in stale:
        print(f"  {path.relative_to(out).as_posix()}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build-portraits",
        description=(
            "把外部资源包里的武将形象图整理成 pic/portraits/<真名>/<显示名称>/。"
            "默认**只增不删**。"
        ),
    )
    parser.add_argument(
        "--pack",
        type=Path,
        default=DEFAULT_PACK,
        help=f"外部资源包根目录（缺省 {DEFAULT_PACK}；里面是 <组>/<武将>/形象.jpg）。",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="列出并删除「不在本次目标里」的立绘：先打印清单，不带 --force 时只打印不删。",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="同意动仓内已有的文件：覆盖与源盘字节不同的那张；配合 --prune 才真删。",
    )
    args = parser.parse_args(argv)

    pack = build_pack_index(args.pack)
    if not pack:
        # **先判后删**：资源包不在（换机器忘挂盘）时绝不能把已有立绘树清空。
        print(f"资源包里没有形象图：{args.pack}（未改动 {OUT}）", file=sys.stderr)
        return 1
    heroes = load_heroes()
    print(f"资源包目录 {len(pack)} 个有图；仓库武将 {len(heroes)} 个")

    # 先把本次目标算完（纯函数于资源包 + 武将表）：写入与 --prune 用的是同一份结果。
    plan: list[Plan] = []
    for hero in heroes:
        source, rule = match(hero, pack)
        hero_dir = OUT / hero["true_name"] / hero["name"]
        target = None if source is None else hero_dir / f"{hero['name']}{sniff_ext(source)}"
        plan.append(Plan(hero, source, rule, hero_dir, target))

    stale = planned_prune(
        OUT, {row.target.relative_to(OUT).as_posix() for row in plan if row.target}
    )
    if args.prune:
        print_prune(stale, OUT)
        if not args.force:
            print("未删除任何文件，也没有写入（要真删：--prune --force）。")
            return 0
        for path in stale:
            path.unlink()
        if stale:
            print(f"已删除 {len(stale)} 张。")

    counts = {"新增": 0, "覆盖": 0, "未变": 0, "冲突": 0, "保留": 0, "空位": 0}
    conflicts: list[str] = []
    shadowed: list[str] = []
    rows = []
    for row in plan:
        hero, target = row.hero, row.target
        row.hero_dir.mkdir(parents=True, exist_ok=True)  # 没图也建空目录（立绘空位的槽）
        served = served_portrait(row.hero_dir)  # 动手前：仓里现在会发的那张
        from_pack = False
        if row.source is None:
            counts["空位" if served is None else "保留"] += 1
        elif not target.exists():
            shutil.copyfile(row.source, target)  # 只增：仓里没有才写
            counts["新增"] += 1
            from_pack = True
            if served is None:
                served = target
        elif filecmp.cmp(row.source, target, shallow=False):
            counts["未变"] += 1
            from_pack = True
        elif args.force:
            shutil.copyfile(row.source, target)  # 覆盖要显式 --force
            counts["覆盖"] += 1
            from_pack = True
        else:
            counts["冲突"] += 1
            conflicts.append(target.relative_to(OUT).as_posix())
        if target is not None and served is not None and served != target:
            shadowed.append(served.relative_to(OUT).as_posix())
        rows.append(
            {
                "id": hero["id"],
                "name": hero["name"],
                "true_name": hero["true_name"],
                "kingdom": hero["kingdom"],
                "kingdom_label": KINGDOM_LABELS.get(hero["kingdom"], ""),
                "hp_max": hero["hp_max"],
                "gender": hero.get("gender"),
                "version": hero.get("version"),
                "enabled": bool(hero.get("enabled", True)),
                "skills": [
                    {
                        "id": skill["id"],
                        "name": skill["name"],
                        "skill_type": skill.get("skill_type", "NORMAL"),
                        "desc": desc_mod.skill_description(
                            f"hero.{hero['id']}.{skill['id']}"
                        ),
                        "desc_trim": desc_mod.display_skill_description(
                            f"hero.{hero['id']}.{skill['id']}"
                        ),
                    }
                    for skill in hero.get("skills") or []
                ],
                "portrait": None if served is None else served.relative_to(OUT).as_posix(),
                "portrait_from": (
                    None
                    if served is None
                    else ("pack" if from_pack and served == target else "repo")
                ),
                "rule": row.rule,
            }
        )

    (OUT / "index.json").write_text(
        json.dumps(
            {"schema_version": 1, "root": str(OUT), "heroes": rows},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    total = sum(
        (OUT / row["portrait"]).stat().st_size for row in rows if row["portrait"]
    )
    print(" / ".join(f"{key} {value}" for key, value in counts.items()) + f" / 共 {len(rows)}")
    if conflicts:
        print(f"冲突 {len(conflicts)}：源盘那张与仓内那张字节不同，仓内那张**保留**（加 --force 才覆盖）：")
        for relative in conflicts:
            print(f"  {relative}")
    if shadowed:
        print(f"遮罩 {len(shadowed)}：同目录另有同族文件会先被服务端选中（--prune 会把它列进清单）：")
        for relative in shadowed:
            print(f"  {relative}")
    if counts["保留"]:
        print("「保留」= 源盘没有形象图、仓内已有立绘 ⇒ 一张都没动（--prune 会列出它们）。")
    if stale and not args.prune:
        print(f"另有 {len(stale)} 张立绘不在本次目标里；--prune 先打印清单，删除要 --force。")
    print(f"落盘 {total / 1048576:.1f} MB → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""牌面插图生成：`D:/素材` 的「卡框 + 插图」整图 → `tools/sgs_web/static/cards/<type>.png`。

口径（用户 2026-11-30）
---------------------
- 源图 = `<素材目录>/<牌名>+框.png`（352×496，卡框与插图已由用户合成在同一张图里）。
  牌名取 `src/sgs/data/files/standard.json` 的 `card_types[].name`；两处**已知写法差异**
  住 :data:`ASSET_ALIASES`（素材写「青钢剑」= 项目牌名「青釭剑」；「八卦阵」的框用的是
  全角 `＋`）。
- 产物尺寸 = **显示尺寸 × DENSITY**（缺省 114×161 × 2 = **228×322**）。显示尺寸的**唯一
  真源**是 `style.css` 里 `--card-w` / `--card-h`；`--check` 会把两边核一遍，别在这里另抄
  一份常数。
- 源图的外框贴着画布四边（不是"图里留白边"），故**不裁边**、只做等比缩放；高密度只是让
  右缘那 1–2px 的细框不至于被插值抹成纸色（1× 时它就是"卡牌右侧空了一块"）。

用法
----
    python3 tools/build-card-art.py                 # 生成（需要系统 Python 的 Pillow）
    python3 tools/build-card-art.py --check         # 只核：清单 ↔ 磁盘 ↔ 尺寸 ↔ CSS
    python3 tools/build-card-art.py --assets /mnt/d/素材 --density 2

仓内 venv 没装 Pillow —— 这是**开发机专用**工具（素材不随仓走），CI / 门禁都不跑它；
仓里已提交生成好的 PNG，`tests/test_web_static.py` 只核清单与像素尺寸。
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STATIC = REPO / "tools/sgs_web/static"
CARDS = STATIC / "cards"
STYLE = STATIC / "style.css"
CARD_VIEW = STATIC / "card-view.js"
STANDARD = REPO / "src/sgs/data/files/standard.json"
DEFAULT_ASSETS = Path("/mnt/d/素材")
DENSITY = 2

#: 素材文件名与项目牌名不一致的两处（README「牌名 ↔ 牌型 id ↔ 文件名」同一张表）。
#: 值 = 文件名去掉 `.png` 的整段（青钢剑 = 项目牌名「青釭剑」；八卦阵的框是全角 `＋`）。
ASSET_FILES = {
    "qinggang_sword": "青钢剑+框",
    "eight_diagrams": "八卦阵＋框",
}


def display_size() -> tuple[int, int]:
    css = STYLE.read_text(encoding="utf-8")
    w = re.search(r"--card-w:\s*(\d+)\s*;", css)
    h = re.search(r"--card-h:\s*(\d+)\s*;", css)
    if not w or not h:
        raise SystemExit("style.css 里找不到 --card-w / --card-h")
    return int(w.group(1)), int(h.group(1))


def declared_types() -> list[str]:
    js = CARD_VIEW.read_text(encoding="utf-8")
    block = re.search(r"const CARD_ART_TYPES\s*=\s*new Set\(\[(.*?)\]\);", js, re.S)
    if not block:
        raise SystemExit("card-view.js 里找不到 CARD_ART_TYPES 清单")
    return re.findall(r'"([a-z_]+)"', block.group(1))


def type_names() -> dict[str, str]:
    data = json.loads(STANDARD.read_text(encoding="utf-8"))
    return {entry["id"]: entry["name"] for entry in data["card_types"]}


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit(f"{path.name} 不是 PNG")
    return struct.unpack(">II", head[16:24])


def asset_path(assets: Path, card_type: str, names: dict[str, str]) -> Path:
    stem = ASSET_FILES.get(card_type)
    if stem is None:
        name = names.get(card_type)
        if not name:
            raise SystemExit(f"standard.json 里没有牌型 {card_type} 的牌名")
        stem = f"{name}+框"
    return assets / f"{stem}.png"


def check(assets: Path, width: int, height: int, density: int) -> int:
    names = type_names()
    types = declared_types()
    problems: list[str] = []
    for card_type in types:
        path = CARDS / f"{card_type}.png"
        if not path.exists():
            problems.append(f"缺文件：{path.name}（素材 {asset_path(assets, card_type, names)}）")
            continue
        if png_size(path) != (width * density, height * density):
            problems.append(
                f"{path.name} 尺寸 {png_size(path)} ≠ 显示 {width}×{height} × {density}"
            )
    on_disk = {p.stem for p in CARDS.glob("*.png")}
    for extra in sorted(on_disk - set(types)):
        problems.append(f"磁盘上有清单外的文件：{extra}.png")
    if problems:
        for item in problems:
            print(f"✗ {item}")
        return 1
    print(f"✓ {len(types)} 张卡图 = 显示 {width}×{height} × {density} = {width * density}×{height * density}")
    return 0


def build(assets: Path, width: int, height: int, density: int) -> int:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - 开发机环境问题
        raise SystemExit("需要 Pillow：/usr/bin/python3 -m pip install --user pillow")
    names = type_names()
    target = (width * density, height * density)
    done = 0
    for card_type in declared_types():
        source = asset_path(assets, card_type, names)
        if not source.exists():
            raise SystemExit(f"素材缺失：{source}")
        image = Image.open(source).convert("RGB")
        if image.size == (352, 496):
            pass  # 用户素材的既定尺寸；别的尺寸也照等比缩（不在这里拒）
        image.resize(target, Image.LANCZOS).save(CARDS / f"{card_type}.png", optimize=True)
        done += 1
    print(f"✓ 生成 {done} 张 → {CARDS}（{target[0]}×{target[1]}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="牌面插图生成 / 校验")
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS, help="素材目录（含 <牌名>+框.png）")
    parser.add_argument("--density", type=int, default=DENSITY, help=f"像素密度倍数（缺省 {DENSITY}）")
    parser.add_argument("--width", type=int, default=None, help="显示宽（缺省读 style.css 的 --card-w）")
    parser.add_argument("--height", type=int, default=None, help="显示高（缺省读 style.css 的 --card-h）")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)
    css_w, css_h = display_size()
    width = args.width or css_w
    height = args.height or css_h
    if (width, height) != (css_w, css_h):
        print(f"！显示尺寸 {width}×{height} 与 style.css 的 {css_w}×{css_h} 不一致", file=sys.stderr)
    if args.check:
        return check(args.assets, width, height, args.density)
    return build(args.assets, width, height, args.density)


if __name__ == "__main__":
    raise SystemExit(main())

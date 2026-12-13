#!/usr/bin/env python3
"""牌面卡图生成：`D:/素材` 的**无框原型图** → `tools/sgs_web/static/cards/<type>.png`。

口径（2026-12-04 卡面 v2）
---------------------------
- 源图 = `<素材目录>/<牌名>.png|.jpg`（无框原型，300×360 / 320×400 / 480×600 等混合尺寸）。
  牌名取 `src/sgs/data/files/standard.json` 的 `card_types[].name`；两处**已知写法差异**
  住 :data:`ASSET_FILES`（素材写「青钢剑」、项目牌名「青釭剑」；【八卦阵】的源图只有
  `八卦阵.png`）。
- 产物 = **一整张卡底**（纸框 + 画窗 + 金色角线），尺寸 = 显示尺寸 × DENSITY
  （缺省 114×161 × 2 = **228×322**）。**文字不烘进图**：牌名 / 花色点数 / 类别朱印 /
  底行全部由 `card-view.js` 的 DOM + `battle-ui.css` 叠上去，保证任意缩放下都是矢量字。
- 分类只影响**顶边一道细色条 / 朱印底色**：基本朱、锦囊靛、延时紫、装备铜——
  `standard.json` 的 `category` / `subcategory` 是唯一判据，不按牌名猜。
- 版式常量（按卡宽 / 卡高的比例写，改 `--card-w` / `--card-h` 不用改这里）：

      ┌────────────────────────┐
      │ 0.7%..99.3% 外框（墨）    │
      │ ┌─ 上边框带（牌名层）───┐ │  ← 0..23% 高
      │ │ 左上玉牌 / 顶部牌名 / 右朱印 │
      │ ├─ 画窗 7%..93% × 23%..92.5% ─┤
      │ │        原型图（裁 4.5% 画边） │
      │ └────────────────────────┘ │
      │ 底行（类别 / 属性 / 范围）       │  ← 92.5%..99%
      └────────────────────────┘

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
import random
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
#: 值 = 文件名去掉扩展名的整段（青钢剑 = 项目牌名「青釭剑」，源图是 `.jpg`）。
ASSET_FILES = {
    "qinggang_sword": "青钢剑",
    "eight_diagrams": "八卦阵",
}

#: 素材扩展名（用户素材混着 png / jpg）。
ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

#: 分类 → 顶边细色条（RGB）。基本朱 / 锦囊靛 / 延时紫 / 装备铜；未知走金色。
CATEGORY_COLORS = {
    "basic": (163, 49, 31),
    "trick": (53, 71, 107),
    "delayed": (86, 63, 107),
    "equip": (138, 90, 43),
    "none": (176, 132, 68),
}

PAPER = (247, 239, 222)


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


def type_facts() -> dict[str, dict[str, str]]:
    data = json.loads(STANDARD.read_text(encoding="utf-8"))
    return {
        entry["id"]: {
            "name": entry["name"],
            "category": entry.get("category") or "",
            "subcategory": entry.get("subcategory") or "",
        }
        for entry in data["card_types"]
    }


def category_key(facts: dict[str, str]) -> str:
    category = facts.get("category") or ""
    if category == "basic":
        return "basic"
    if category == "equip":
        return "equip"
    if category == "trick":
        return "delayed" if facts.get("subcategory") == "delayed" else "trick"
    return "none"


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit(f"{path.name} 不是 PNG")
    return struct.unpack(">II", head[16:24])


def asset_path(assets: Path, card_type: str, facts: dict[str, dict[str, str]]) -> Path:
    stem = ASSET_FILES.get(card_type)
    if stem is None:
        name = facts.get(card_type, {}).get("name")
        if not name:
            raise SystemExit(f"standard.json 里没有牌型 {card_type} 的牌名")
        stem = name
    for suffix in ASSET_SUFFIXES:
        path = assets / f"{stem}{suffix}"
        if path.exists():
            return path
    return assets / f"{stem}.png"


def check(assets: Path, width: int, height: int, density: int) -> int:
    facts = type_facts()
    types = declared_types()
    problems: list[str] = []
    for card_type in types:
        path = CARDS / f"{card_type}.png"
        if not path.exists():
            problems.append(f"缺文件：{path.name}（素材 {asset_path(assets, card_type, facts)}）")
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


# ---------------------------------------------------------------- 画面（Pillow）


def paper_texture(width: int, height: int) -> "object":
    """生宣底：低幅度噪点 + 稀疏纤维。固定种子 ⇒ 同一张牌每次生成逐字节一致。"""
    from PIL import Image, ImageDraw

    paper = Image.new("RGB", (width, height), PAPER)
    noise = Image.effect_noise((width, height), 16).convert("L")
    tint = Image.new("RGB", (width, height), (232, 219, 194))
    mask = noise.point(lambda value: int(value * 0.10))
    paper = Image.composite(tint, paper, mask)
    draw = ImageDraw.Draw(paper)
    rng = random.Random(20261204)
    for _ in range(max(24, (width * height) // 900)):
        y = rng.randrange(height)
        x = rng.randrange(width)
        length = rng.randint(max(4, width // 20), max(6, width // 7))
        draw.line((x, y, x + length, y + rng.choice((0, 1))), fill=(210, 195, 168), width=1)
    return paper


def cover(image: "object", width: int, height: int) -> "object":
    """等比铺满 + 居中裁切（原型图比例 0.80~0.83，画窗约 0.875，左右各裁一点）。"""
    from PIL import Image

    scale = max(width / image.width, height / image.height)
    size = (max(width, round(image.width * scale)), max(height, round(image.height * scale)))
    image = image.resize(size, Image.LANCZOS)
    left = (image.width - width) // 2
    top = (image.height - height) // 2
    return image.crop((left, top, left + width, top + height))


def art_window(width: int, height: int, density: int) -> tuple[int, int, int, int]:
    """画窗矩形（像素，左闭右开）。与 CSS 的唯一版式表对齐：
    7%..93% 宽、23%..92.5% 高（114×161 显示 ⇒ 8..106 × 37..149）。"""
    return (
        round(width * 0.070),
        round(height * 0.230),
        round(width * 0.930),
        round(height * 0.925),
    )


def compose(source: Path, target: tuple[int, int], category: str) -> "object":
    from PIL import Image, ImageDraw

    width, height = target
    density = 2
    outer = max(2, round(width * 0.013))
    gold = max(1, round(width * 0.018))
    art = Image.open(source).convert("RGB")
    # 原型图的画边（约 4.5%）是手绘毛边：裁掉，画窗自己有一圈金线。
    crop = int(min(art.size) * 0.045)
    art = art.crop((crop, crop, art.width - crop, art.height - crop))

    left, top, right, bottom = art_window(width, height, density)
    art = cover(art, right - left, bottom - top)
    # 原型图本身是淡彩；纸框 + 画窗之后会更淡，烘图时补一点对比 / 饱和（CSS 不加 filter）。
    from PIL import ImageEnhance

    art = ImageEnhance.Contrast(art).enhance(1.06)
    art = ImageEnhance.Color(art).enhance(1.08)

    canvas = paper_texture(width, height)
    draw = ImageDraw.Draw(canvas)
    # 外框（墨）+ 内金线
    draw.rectangle((0, 0, width - 1, height - 1), outline=(42, 33, 24), width=outer)
    inset = outer + 1
    draw.rectangle((inset, inset, width - 1 - inset, height - 1 - inset),
                   outline=(170, 124, 62), width=gold)
    # 顶边分类色条（在外框内侧、避开左右金线）
    band = max(2, round(width * 0.009))
    draw.rectangle((inset + gold, inset, width - 1 - inset - gold, inset + band - 1),
                   fill=CATEGORY_COLORS.get(category, CATEGORY_COLORS["none"]))
    # 画窗（细墨线 + 一圈纸色内衬）
    draw.rectangle((left - 1, top - 1, right, bottom), outline=(42, 33, 24), width=max(2, outer - 1))
    # 四角金色「装裱角」
    tick = max(7, round(width * 0.045))
    for x, y, dx, dy in (
        (left - 3, top - 3, 1, 1),
        (right + 2, top - 3, -1, 1),
        (left - 3, bottom + 2, 1, -1),
        (right + 2, bottom + 2, -1, -1),
    ):
        draw.line((x, y, x + dx * tick, y), fill=(176, 132, 68), width=max(2, gold))
        draw.line((x, y, x, y + dy * tick), fill=(176, 132, 68), width=max(2, gold))
    # 画窗内阴影（让图「嵌」进纸里，不是贴上去）
    shadow = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    shade = ImageDraw.Draw(shadow)
    for index in range(max(4, round(width * 0.035))):
        alpha = int(58 * (1 - index / max(4, round(width * 0.035))) ** 2)
        shade.rectangle((index, index, right - left - 1 - index, bottom - top - 1 - index),
                        outline=(20, 16, 12, alpha), width=1)
    art = Image.alpha_composite(art.convert("RGBA"), shadow).convert("RGB")
    canvas.paste(art, (left, top))
    # 画窗内衬（贴在图上，压住图边那圈裁切痕）+ 底行上方的细线（底行文字由 CSS 叠）
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((left + 1, top + 1, right - 2, bottom - 2), outline=(246, 238, 222), width=1)
    draw.line((left - 1, bottom, right, bottom), fill=(120, 94, 58), width=1)
    return canvas


def build(
    assets: Path,
    width: int,
    height: int,
    density: int,
    only: tuple[str, ...] = (),
) -> int:
    try:
        from PIL import Image  # noqa: F401 - 只用于导入检查
    except ImportError:  # pragma: no cover - 开发机环境问题
        raise SystemExit("需要 Pillow：/usr/bin/python3 -m pip install --user pillow")
    facts = type_facts()
    target = (width * density, height * density)
    done = 0
    # `--only`（2026-12-13 复盘）：纸纹是随机烘的 ⇒ 不带它重跑一次会把**所有**卡图重写一遍，
    # 真发生过"只想补一张、顺手改了 37 张已跟踪 PNG"。收口只补新牌时点名即可。
    wanted = declared_types()
    if only:
        unknown = sorted(set(only) - set(wanted))
        if unknown:
            raise SystemExit(f"--only 里有清单外的牌型：{unknown}")
        wanted = [card_type for card_type in wanted if card_type in set(only)]
    if not only and (CARDS / "README.md").exists():
        print("（没有 --only：本次会重烘**全部**卡图；只想补新牌请 `--only <牌型>`）")
    for card_type in wanted:
        source = asset_path(assets, card_type, facts)
        if not source.exists():
            raise SystemExit(f"素材缺失：{source}")
        canvas = compose(source, target, category_key(facts[card_type]))
        canvas.save(CARDS / f"{card_type}.png", optimize=True)
        done += 1
    print(f"✓ 生成 {done} 张 → {CARDS}（{target[0]}×{target[1]}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="牌面卡图生成 / 校验")
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS, help="素材目录（含 <牌名>.png/.jpg）")
    parser.add_argument("--density", type=int, default=DENSITY, help=f"像素密度倍数（缺省 {DENSITY}）")
    parser.add_argument("--width", type=int, default=None, help="显示宽（缺省读 style.css 的 --card-w）")
    parser.add_argument("--height", type=int, default=None, help="显示高（缺省读 style.css 的 --card-h）")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    parser.add_argument(
        "--only",
        nargs="+",
        default=(),
        metavar="TYPE",
        help="只生成这些牌型（如 `--only chouli`）。不带它会把清单里**全部**卡图重烘一遍"
        "（纸纹随机 ⇒ 已跟踪的 PNG 会全变）",
    )
    args = parser.parse_args(argv)
    css_w, css_h = display_size()
    width = args.width or css_w
    height = args.height or css_h
    if (width, height) != (css_w, css_h):
        print(f"！显示尺寸 {width}×{height} 与 style.css 的 {css_w}×{css_h} 不一致", file=sys.stderr)
    if args.check:
        return check(args.assets, width, height, args.density)
    return build(args.assets, width, height, args.density, tuple(args.only))


if __name__ == "__main__":
    raise SystemExit(main())

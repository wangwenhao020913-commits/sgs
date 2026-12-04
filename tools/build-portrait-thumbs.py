#!/usr/bin/env python3
"""生成立绘**缩略图**（用户 2026-12-04 第四轮：牌桌 8 个座位块不要再各解一张 530×750）。

牌桌的武将块只有 ~100×140 CSS px，却一直在用**原图**（530×750，解码后约 1.6 MB/张）：
8 个座位 = 8 张全尺寸位图常驻 + 开局那次集中解码。缩略图把这两笔都砍掉一个数量级。

约定（与 ``sgs_web/portraits.py:thumb_filename`` 同源）：

- 落点 ``state/thumbs/``（**gitignored**，与 ``runs/`` 分家）；
- 文件名 = ``w<宽>-<压平的原相对路径>``，例如 ``w240-曹操__曹操__曹操.jpg``；
- 服务端 ``GET /art/...?w=240`` 先找这张；**找不到就回落原图**——
  没跑过本工具的机器行为与以前逐字节一致，故这步是**纯优化、可跳过**。

工具本身依赖 Pillow（**只在生成期**用；服务端运行时不需要它，`pyproject.toml` 的
``dependencies`` 也不加）：

    python3 -m pip install --python .venv/bin/python pillow
    .venv/bin/python tools/build-portrait-thumbs.py            # 缺什么补什么
    .venv/bin/python tools/build-portrait-thumbs.py --check    # 只报差集，不写盘
    .venv/bin/python tools/build-portrait-thumbs.py --force    # 全量重生成

原图换了（mtime 变新）会被重生成；宽度改了会生成另一套文件名（旧的不删，自己清）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from sgs_web.portraits import (  # noqa: E402
    THUMBS_DIRNAME,
    portraits_root,
    thumb_filename,
)

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png"})
"""立绘根里会被做成缩略图的扩展名（``作者.txt`` / ``index.json`` 不是图，跳过）。"""

DEFAULT_WIDTH = 240
"""缺省宽度：座位块 ~100×140 CSS px，1.25 倍画布（`damageFxDpr` 同一档）也只要 ~125 宽，
240 给足余量，同时仍比原图小一个数量级。"""

DEFAULT_QUALITY = 82


def _thumbs_dir(width: int) -> Path:
    """缩略图目录：``<仓根>/state/thumbs``（宽度写在文件名里，不分子目录）。"""
    return ROOT / "state" / THUMBS_DIRNAME


def _images(root: Path) -> list[Path]:
    """立绘根下的全部图片（递归；排序后返回，工具的输出是确定的）。"""
    if not root.is_dir():
        return []
    found = [
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    ]
    return sorted(found)


def build(width: int, quality: int, *, force: bool = False, check: bool = False) -> int:
    """生成 / 核对缩略图；返回进程退出码（0 = 齐了，1 = 有缺）。"""
    try:
        from PIL import Image
    except ImportError:
        print(
            "FAIL: 需要 Pillow（只在生成期用）：\n"
            "  python3 -m pip install --python .venv/bin/python pillow",
            file=sys.stderr,
        )
        return 2
    root = portraits_root()
    target_dir = _thumbs_dir(width)
    images = _images(root)
    if not images:
        print(f"FAIL: 立绘根没有图片：{root}")
        return 1
    missing: list[Path] = []
    written = 0
    for source in images:
        relative = source.relative_to(root).as_posix()
        target = target_dir / thumb_filename(relative, width)
        fresh = (
            target.is_file()
            and not force
            and target.stat().st_mtime >= source.stat().st_mtime
        )
        if fresh:
            continue
        missing.append(source)
        if check:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            image = image.convert("RGB")
            height = max(1, round(image.height * width / max(1, image.width)))
            # LANCZOS：缩放质量与浏览器自己缩图相当，肉眼分不出是缩略图。
            image = image.resize((width, height), Image.LANCZOS)
            image.save(target, "JPEG", quality=quality, optimize=True)
        written += 1
    if check:
        print(f"{'缺' if missing else '齐'}：{len(images)} 张立绘，宽 {width}，缺 {len(missing)} 张")
        return 1 if missing else 0
    print(f"完成：{len(images)} 张立绘，宽 {width}，新写 {written} 张 ⇒ {target_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成立绘缩略图（state/thumbs/）")
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH, help=f"宽（缺省 {DEFAULT_WIDTH}）")
    parser.add_argument("--quality", type=int, default=DEFAULT_QUALITY, help="JPEG 质量（缺省 82）")
    parser.add_argument("--force", action="store_true", help="全量重生成（不看 mtime）")
    parser.add_argument("--check", action="store_true", help="只报差集，不写盘")
    args = parser.parse_args(argv)
    if args.width <= 0:
        print("FAIL: --width 必须是正整数", file=sys.stderr)
        return 2
    return build(args.width, args.quality, force=args.force, check=args.check)


if __name__ == "__main__":  # pragma: no cover - 入口
    raise SystemExit(main())

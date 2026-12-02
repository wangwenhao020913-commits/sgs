#!/usr/bin/env python3
"""棋盘 UI 与原型的一致性检查（**只读、默认只报告**，不进 tests/run_all.sh）。

为什么要有它：照抄原型这件事，靠口头约束会退化成"照着做一份相似的"（2026-12-02 实机
返工四轮的直接原因）。这个脚本把"像不像"变成可跑读数：从原型抽**规范块**，在 SGS 的
对应文件里逐条找类名 / 选择器 / 关键常量，缺的、名字不同的都列出来。

用法：
    .venv/bin/python tools/check_board_parity.py             # 只报告，退出码恒 0
    .venv/bin/python tools/check_board_parity.py --strict    # 有差异即退出 1（将来接票档用）

默认原型路径 = 同级 workspace 的 `prototypes/script-mode-ui/`，可用 --proto 覆盖。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def selectors(css: str, patterns: list[str]) -> list[str]:
    """抽出匹配这些前缀的选择器（原型的"规范块"名单）。"""
    found: list[str] = []
    for selector in re.findall(r"(?m)^([.#][^{/\n]+)\{", css):
        name = selector.strip()
        if any(name.startswith(p) or re.match(p, name) for p in patterns):
            if name not in found:
                found.append(name)
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--proto", default=str(ROOT.parent / "prototypes" / "script-mode-ui"))
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    proto = Path(args.proto)
    css = read(proto / "proto.css")
    js = read(proto / "proto.js")
    own_css = read(ROOT / "tools" / "sgs_web" / "static" / "style.css")
    own_js = read(ROOT / "tools" / "sgs_web" / "static" / "script-board.js")

    problems: list[str] = []
    if not css or not js:
        print(f"SKIP 原型不在 {proto}（这不是失败）")
        return 0

    # 1) 节点 / 连线 / 纸 / 木牍的类名：原型有的，SGS 要么同名、要么在 checklist 里注明。
    # 只比**已移植的四个面**：节点 / 连线 / 纸 / 木牍 A 档。原型的 res-b、res-c 是备选顶栏，
    # 我们不搬——把它们算进来只会制造噪音（第一次跑就 65 条假红）。
    wanted = selectors(css, [".node", ".edge", ".paper-head", ".paper-foot", ".res-a .res", ".scroll-rod"])
    for name in wanted:
        key = name.lstrip(".").split(":")[0].split(" ")[0]
        if key and key not in own_css:
            problems.append(f"CSS 缺原型选择器：{name}")

    # 2) 原型的图标路径表与关键常量必须原样出现。
    for token in ("flag", "swords", "book", "purse", "question"):
        if token not in js:
            problems.append(f"原型 proto.js 少了预期记号 {token}")
    if "ICON_PATHS" not in own_js:
        problems.append("script-board.js 没有搬原型的 ICON_PATHS（图标是重画的）")
    else:
        # 搬了表还不够：抽原型 flag 路径的头一段，逐字核它真的被搬过来了。
        datum = re.search(r"flag:\s*'([^']+)'", js)
        if datum and datum.group(1) not in own_js:
            problems.append("ICON_PATHS.flag 的路径与原型的字面值不同")
    # 节点的硬几何（原型 `.node` 的 52dsu / 中心定位）必须原样出现。
    for needle in ("width: calc(52 * var(--dsu))", "transform: translate(-50%, -50%)"):
        if needle not in own_css:
            problems.append(f"节点 CSS 缺原型硬值：{needle}")

    if not problems:
        print("PASS 棋盘 UI 与原型一致（抽样：节点/连线/纸/木牍类名 + 图标表）")
        return 0
    print(f"DIFF 与原型有 {len(problems)} 处不一致：")
    for line in problems:
        print("  -", line)
    print("\n(默认只报告；--strict 才退出 1。接票档前先让这份清单清零。)")
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())

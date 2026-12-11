#!/usr/bin/env python3
"""`06`（§5「程序化约定与偏离一手」）的账本行索引（W5-03 retro）。

账本是 §5 的**一整张**长表，票面说「U-27-1 行」时靠手翻很容易翻空。本工具只读，
打印「行号 / 票号 / 裁定标题」，可按关键词或票号过滤：

    .venv/bin/python tools/ledger_index.py --grep U-27-1
    .venv/bin/python tools/ledger_index.py --ticket W5-02b
    .venv/bin/python tools/ledger_index.py --grep 借刀

只列**表行**；§5 里的非裁定注记（如 B1 的实现缺陷）不在此表。

**要看某一条的全文用 ``--line <行号>``**（2026-12-16 retro）：账本单行 1–3 KB，直接读
``06`` 的原文（``sed -n``）会一次打进来几千字节、还容易读串行；本工具的 ``--grep`` 标题默认
截到 120 字，``--brief`` 再收到 40 字（扫一批候选时用）。

    .venv/bin/python tools/ledger_index.py --grep 失去牌 --brief
    .venv/bin/python tools/ledger_index.py --line 2208
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

__all__ = ["parse_rows", "format_rows", "main"]

ROOT = Path(__file__).resolve().parent.parent
DOC06 = ROOT / "开发文档" / "06-里程碑与风险.md"
SECTION5_HEADING = "## 5. 程序化约定与偏离一手"
_TITLE_LIMIT = 120


def table_cells(line: str) -> list[str]:
    """按 Markdown 表格拆单元格，忽略反引号里的 ``|``（账本里有 ``|id|``）。"""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    cells: list[str] = []
    current: list[str] = []
    in_code = False
    for char in text:
        if char == "`":
            in_code = not in_code
        if char == "|" and not in_code:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip())
    return cells


def parse_rows(text: str | None = None) -> list[tuple[int, list[str]]]:
    """返回 §5 表行 ``(真实行号, 5 列)``；表头 / 分隔行 / 非 5 列行跳过。

    扫描范围 = §5 标题之后的全部行，直到**下一个二级标题**（``## ``）为止：§5 内部既有
    ``---`` 分节线、也有 ``### 5.xx`` 子节，两者都不是表尾——按 ``---`` 截断会让 §5.12
    之后的裁定行整段检索不到（``--grep`` 给出**错误的 "no match"**，比没有工具更危险）。
    """
    lines = (text if text is not None else DOC06.read_text(encoding="utf-8")).splitlines()
    try:
        start = next(
            i for i, line in enumerate(lines) if line.startswith(SECTION5_HEADING)
        )
    except StopIteration:
        return []
    rows: list[tuple[int, list[str]]] = []
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith("## "):
            break
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        if line.startswith("| 裁定"):
            continue
        cells = table_cells(line)
        if len(cells) == 5:
            rows.append((index + 1, cells))
    return rows


def _title(cell: str) -> str:
    plain = re.sub(r"[`*]", "", cell).strip()
    return plain if len(plain) <= _TITLE_LIMIT else plain[: _TITLE_LIMIT - 1] + "…"


def format_rows(
    rows: list[tuple[int, list[str]]],
    *,
    pattern: str | None = None,
    ticket: str | None = None,
    title_limit: int = _TITLE_LIMIT,
) -> str:
    selected: list[tuple[int, list[str]]] = []
    for line_no, cells in rows:
        if ticket is not None and ticket.lower() not in cells[3].lower():
            continue
        if pattern is not None and not re.search(pattern, " ".join(cells), re.IGNORECASE):
            continue
        selected.append((line_no, cells))
    if not selected:
        return "no match"
    lines = ["line\tticket\ttitle"]
    for line_no, cells in selected:
        title = _title(cells[0])
        if title_limit < len(title):
            title = title[: max(title_limit - 1, 1)] + "…"
        lines.append(f"{line_no}\t{cells[3]}\t{title}")
    return "\n".join(lines)


ROW_COLUMNS = ("裁定", "来源类型", "一手出处与偏离点", "票号", "落地位置")
"""§5 表行的五列（`--line` 的字段名；顺序 = 表头）。"""


def format_row(row: tuple[int, list[str]] | None) -> str:
    """一条账本行的**全文**（``--line`` 的输出）：字段名 + 原文，不截断。"""
    if row is None:
        return "no match"
    line_no, cells = row
    lines = [f"line {line_no}"]
    for name, cell in zip(ROW_COLUMNS, cells):
        lines.append(f"{name}：{cell}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="06 §5 账本行索引：按关键词 / 票号定位裁定行（只读）。"
    )
    parser.add_argument("--grep", default=None, help="正则（忽略大小写），匹配整行")
    parser.add_argument("--ticket", default=None, help="票号子串，匹配票号列")
    parser.add_argument(
        "--brief", action="store_true", help=f"标题截到 40 字（缺省 {_TITLE_LIMIT}；扫候选时用）"
    )
    parser.add_argument(
        "--line", type=int, default=None, metavar="N", help="打印第 N 行的全文（不截断）"
    )
    args = parser.parse_args(argv)
    rows = parse_rows()
    if args.line is not None:
        match = next((row for row in rows if row[0] == args.line), None)
        print(format_row(match))
        return 0 if match is not None else 1
    try:
        limit = 40 if args.brief else _TITLE_LIMIT
        print(
            format_rows(
                rows, pattern=args.grep, ticket=args.ticket, title_limit=limit
            )
        )
    except re.error as exc:
        parser.error(f"无效正则：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

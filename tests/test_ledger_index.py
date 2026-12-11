"""账本行索引工具的行为测试（W5-03 retro）。"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "ledger_index", ROOT / "tools" / "ledger_index.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_parse_rows_finds_the_whole_ledger() -> None:
    tool = _load_tool()
    rows = tool.parse_rows()
    assert len(rows) >= 60
    assert all(cells[3] for _line, cells in rows), "每行都应有票号列"


def test_table_cells_keeps_a_backticked_pipe_in_one_cell() -> None:
    """`|id| < 2**53` 在反引号里，不能被当成列分隔符。"""
    tool = _load_tool()
    cells = tool.table_cells(
        "| **虚拟牌 id**：`|id| < 2**53` | 程序化约定 | 说明 | W4 | 落点 |"
    )
    assert len(cells) == 5
    assert cells[1] == "程序化约定"


def test_ticket_filter_finds_the_u27_row() -> None:
    tool = _load_tool()
    output = tool.format_rows(tool.parse_rows(), ticket="U-27-1")
    assert "U-27-1" in output
    assert "no match" not in output


def test_grep_filter_finds_borrowed_sword_rows() -> None:
    tool = _load_tool()
    output = tool.format_rows(tool.parse_rows(), pattern="借刀")
    assert "借刀" in output
    assert "no match" not in output


def _charge_rows(rows):
    """§5.42 的蓄力点池那一行（票号「票 00」、裁定列含「蓄力点池」）。"""
    return [
        (line_no, cells)
        for line_no, cells in rows
        if cells[3] == "票 00" and "蓄力点池" in cells[0]
    ]


def test_parse_rows_reaches_the_late_ledger_sections() -> None:
    """§5 内部的 ``---`` 分节线不是表尾：§5.12 起的裁定行同样要被索引到。

    截断的旧实现只索引到 §5.11（``06`` 第 1549 行的分节线），§5.42 的蓄力点池一行明明
    在文件里却检索不到 —— 这里按**内容**找那一行，不写死行号。
    """
    tool = _load_tool()
    lines = tool.DOC06.read_text(encoding="utf-8").splitlines()
    late_heading = next(
        index + 1 for index, line in enumerate(lines) if line.startswith("### 5.41")
    )

    charge = _charge_rows(tool.parse_rows())

    assert charge, "§5.42 的蓄力点池一行没有被索引到（parse_rows 又在 §5 内部截断了）"
    assert min(line_no for line_no, _cells in charge) > late_heading


def test_grep_filter_finds_the_charge_rows() -> None:
    """``--grep 蓄力`` 命中 §5.42（截断的旧实现给出的是**错误的** ``no match``）。"""
    tool = _load_tool()
    output = tool.format_rows(tool.parse_rows(), pattern="蓄力")

    assert "蓄力点池" in output
    assert "no match" not in output


def test_ticket_filter_reaches_the_charge_ticket() -> None:
    """``--ticket "票 00"`` 同样走得进 §5.42（票号列的过滤对晚段一并成立）。"""
    tool = _load_tool()
    output = tool.format_rows(tool.parse_rows(), ticket="票 00")

    assert "蓄力点池" in output
    assert "no match" not in output


def test_cli_invalid_regex_is_a_usage_error() -> None:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ledger_index.py"), "--grep", "["],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 2
    assert "无效正则" in completed.stderr


def test_cli_no_match_is_zero_exit() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "ledger_index.py"),
            "--grep",
            "绝不可能匹配的裁定",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "no match"


def test_cli_grep_reaches_the_late_ledger_sections() -> None:
    """CLI 冒烟：``--grep 蓄力`` 的 stdout 里真的出现 §5.42 的标题。"""
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ledger_index.py"), "--grep", "蓄力"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "蓄力点池" in completed.stdout
    assert "no match" not in completed.stdout


def test_brief_truncates_titles_for_scanning() -> None:
    """``--brief``：标题收到 40 字（扫一批候选时省上下文；缺省 120 字）。"""
    tool = _load_tool()
    rows = tool.parse_rows()
    full = tool.format_rows(rows, pattern="失去牌")
    brief = tool.format_rows(rows, pattern="失去牌", title_limit=40)
    assert len(brief) < len(full), "brief 必须更短"
    for line in brief.splitlines()[1:]:
        assert len(line.split("\t")[2]) <= 40, line


def test_line_prints_one_full_row_with_field_names() -> None:
    """``--line N``：一行**全文**（不截断）+ 五列字段名——看账本不必再读 06 的原文。

    2026-12-16 retro：账本单行 1–3 KB，``sed -n`` 读原文会把相邻几行一起打进来。
    """
    tool = _load_tool()
    rows = tool.parse_rows()
    line_no, cells = next(
        (line_no, cells) for line_no, cells in rows if "失去牌" in cells[0]
    )
    output = tool.format_row((line_no, cells))
    assert output.startswith(f"line {line_no}")
    for name in tool.ROW_COLUMNS:
        assert f"{name}：" in output
    assert cells[0] in output, "全文：裁定那一列一个字都不许截"
    assert tool.format_row(None) == "no match"


def test_cli_line_round_trips_and_misses_are_nonzero() -> None:
    """CLI：``--line <命中行>`` 退出 0 且印出全文；不存在的行号退出 1。"""
    tool = _load_tool()
    line_no, cells = tool.parse_rows()[0]
    hit = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ledger_index.py"), "--line", str(line_no)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert hit.returncode == 0, hit.stderr
    assert cells[0] in hit.stdout

    miss = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ledger_index.py"), "--line", "1"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert miss.returncode == 1
    assert miss.stdout.strip() == "no match"

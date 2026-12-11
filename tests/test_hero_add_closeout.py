"""加将收口工具（`tools/hero_add_closeout.py`）的判据（用户 2026-12-16 裁定 Q10）。

它把「只有加武将 / 改技能才会变」的站点合成一条命令——孙策那批正是在门禁里**逐个**暴露
（4 处站点 → 4 轮门禁 ≈21 min）。这里钉四件事：

1. 每个站点点名的文件真的存在（工具不能指向一个已经不存在的测试）；
2. 映射表覆盖每个站点、且每句"红了改哪里"都不空（报告空话 = 工具没用）；
3. **慢站点缺省不跑**（`plan(False)` 里必须是 `skip-slow`）——否则每次收口都背上 AI 打分批；
4. 输出解析真的认得 pytest 的失败行（否则"跑完了"会静默当绿）。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
"""仓根（`tools/` 不是包，只能按目录导入）。"""


def _tool():
    """导入 `tools/hero_add_closeout.py`。"""
    tools_dir = str(REPO_ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import hero_add_closeout

    return hero_add_closeout


def test_every_site_points_at_real_files() -> None:
    """站点点名的文件必须都在仓里——工具最坏的形态是指向一个已删除的测试然后静默跳过。

    ``target`` 允许带 ``::用例名``（慢站点只跑那一条），故存在性只看 ``::`` 之前那段。
    """
    tool = _tool()
    missing = sorted(
        f"{site.key}: {site.target[0]}"
        for site in tool.SITES
        if not (REPO_ROOT / site.target[0].split("::", 1)[0]).exists()
    )
    assert not missing, "站点指向了不存在的文件：\n" + "\n".join(f"  - {name}" for name in missing)


def test_the_report_covers_every_site_with_a_real_fix_hint() -> None:
    """`--report` 是给人看的那一半：每个站点都要出现，且"改哪里"不许是空话。"""
    tool = _tool()
    text = "\n".join(tool.report_lines())
    for site in tool.SITES:
        assert site.key in text, f"映射表漏了 {site.key}"
        assert len(site.fix.strip()) >= 8, f"{site.key} 的 fix 说明太短（等于没说）"


def test_slow_sites_are_skipped_unless_all() -> None:
    """慢站点（AI 打分批 / 特征摘要）缺省不跑；`--all` 才跑。"""
    tool = _tool()
    fast = {site.key: action for site, action in tool.plan(include_slow=False)}
    full = {site.key: action for site, action in tool.plan(include_slow=True)}
    slow_keys = sorted(site.key for site in tool.SITES if site.slow)
    assert slow_keys, "一个慢站点都没有：这条判据空转"
    for key in slow_keys:
        assert fast[key] == "skip-slow", f"{key} 在缺省档里没有被跳过"
        assert full[key] == "run", f"{key} 在 --all 档里没有被跑"
    for site, action in tool.plan(include_slow=False):
        if not site.slow:
            assert action in ("run", "manual"), f"{site.key} 既不是跑也不是人改：{action}"


def test_the_output_parser_recognizes_pytest_failures() -> None:
    """解析器必须认得 `FAILED …` 与 `E   …`——认不出就等于把红读成绿。"""
    tool = _tool()
    output = (
        "....................F                                                   [ 95%]\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_hero_catalog.py::test_the_counts - AssertionError: 348 != 358\n"
        "E   AssertionError: 348 != 358\n"
        "1 failed, 20 passed in 1.20s\n"
    )
    site = tool.SITES_BY_KEY["hero-catalog"]
    picked = tool.failures(site, output)
    assert any(line.startswith("FAILED tests/test_hero_catalog.py") for line in picked), picked
    assert any("348 != 358" in line for line in picked), picked


def test_the_parser_does_not_invent_failures_on_a_green_run() -> None:
    """全绿输出不许被解析出失败行（否则每次收口都假红）。"""
    tool = _tool()
    site = tool.SITES_BY_KEY["hero-catalog"]
    assert tool.failures(site, "....................                                    [100%]\n20 passed in 1.20s\n") == []


def test_the_command_uses_the_project_venv() -> None:
    """命令必须落 `.venv/bin/pytest` / `.venv/bin/python`——门禁只认项目虚拟环境。"""
    tool = _tool()
    pytest_site = tool.SITES_BY_KEY["hero-catalog"]
    tool_site = tool.SITES_BY_KEY["pool-census"]
    assert tool._command_for(pytest_site)[0].endswith("/.venv/bin/pytest")
    assert tool._command_for(tool_site)[0].endswith("/.venv/bin/python")
    assert "tests/test_hero_catalog.py" in tool._command_for(pytest_site)


def test_report_is_read_only(capsys) -> None:
    """`--report` 只打印、退出 0：它是收口前的"看一眼"，不许跑命令也不许写文件。"""
    tool = _tool()
    assert tool.main(["--report"]) == 0
    out = capsys.readouterr().out
    assert "站点映射" in out
    assert "ai-parity" in out

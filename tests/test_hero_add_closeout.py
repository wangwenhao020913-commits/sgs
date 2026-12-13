"""加将收口工具（`tools/hero_add_closeout.py`）的判据（用户 2026-12-16 裁定 Q10）。

它把「只有加武将 / 改技能才会变」的站点合成一条命令——孙策那批正是在门禁里**逐个**暴露
（4 处站点 → 4 轮门禁 ≈21 min）。这里钉四件事：

1. 每个站点点名的文件真的存在（工具不能指向一个已经不存在的测试）；
2. 映射表覆盖每个站点、且每句"红了改哪里"都不空（报告空话 = 工具没用）；
3. **慢站点缺省不跑**（`plan(False)` 里必须是 `skip-slow`）——否则每次收口都背上 AI 打分批；
4. 输出解析真的认得 pytest 的失败行（否则"跑完了"会静默当绿）。

2026-12-12 复盘 P6 追加两组：**重录类读数读的是测试自己的实现**（`--record-parity` /
`--next-seed` 不许在工具里抄一份批次组装或摘要公式；写回只动那两个常量、形状不符即
fail-closed），以及 **M6 种子站点指向只看发将面的那条用例**（秒级，进得了 `--check`）。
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


def test_every_site_key_is_unique() -> None:
    """站点 key 必须唯一——`SITES_BY_KEY` 是字典推导，重复的 key 会**静默吞掉**一条站点。"""
    tool = _tool()
    keys = [site.key for site in tool.SITES]
    dupes = sorted({key for key in keys if keys.count(key) > 1})
    assert not dupes, f"站点 key 重复（后者会盖掉前者）：{dupes}"


def test_the_gate_only_registration_sites_are_wired() -> None:
    """2026-12-13 复盘：这一轮被门禁**逐个**抓到的登记站，必须都在 SITES 里。

    它们不是行为回归，是"复述派生量"的登记（加包 / 加 delta / 加询问字段 / 加选项 /
    加流水线步骤 / 加势力 / 引擎侧字面量）——正是本工具存在的理由。少一条，下一张票就会
    再被门禁打回一次（那一轮 5 次被拒 ≈13 min 纯等待）。
    """
    tool = _tool()
    required = {
        "pack-order",
        "step-visibility",
        "ai-read-points",
        "ai-option-values",
        "public-surface",
        "source-discipline",
        "kingdom-count",
        "agent-skills",
    }
    missing = sorted(required - set(tool.SITES_BY_KEY))
    assert not missing, f"收口站点漏了这些登记站：{missing}"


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


# ---------------------------------------------------------------------------
# 重录类读数（2026-12-12 复盘 P6）：算的是**测试自己的实现**，工具只打印 / 按需写回
# ---------------------------------------------------------------------------


def test_reuse_readings_delegate_to_the_test_modules() -> None:
    """两份读数都必须读测试里的实现，不许在工具里再抄一份。

    抄一份的代价是"摘要钉的是什么"变成两处真源：sp2-zhugeke 那轮手写了两支探针
    （`probe_parity.py` / `probe_seed.py`），其中一支还踩了 import 名。故这里用源码扫描
    钉住接线：三个名字必须在场，而**打分派发表 / 哈希**不许出现在工具里。
    """
    source = (REPO_ROOT / "tools" / "hero_add_closeout.py").read_text(encoding="utf-8")
    for name in ("record_parity_batch", "parity_constants", "closeout_seed_criterion"):
        assert name in source, f"工具没有接线到 {name}（读数会各算各的）"
    assert "_SCORERS" not in source, "工具里出现了打分派发表的包装逻辑——那是测试模块的事"
    assert "hashlib" not in source, "工具自己算摘要了——摘要公式只许住在测试模块里"


def test_the_parity_record_text_prints_old_and_new() -> None:
    """`--record-parity` 的正文：两边的条数与摘要都要出现（只报新值，人没法核对）。"""
    tool = _tool()
    text = "\n".join(
        tool.parity_record_text(
            old=(6285, "d193887d" + "0" * 56),
            new=(6301, "9f1c0a3e" + "1" * 56),
            violations=[],
        )
    )
    assert "6285" in text and "6301" in text
    assert "d193887d" in text and "9f1c0a3e" in text
    assert "违例 0" in text


def test_the_parity_record_text_notices_a_clean_rerun() -> None:
    """读数与冻结值相同时要明说"一致"——否则人会去猜为什么没打箭头。"""
    tool = _tool()
    same = (6285, "ab" * 32)
    text = "\n".join(tool.parity_record_text(old=same, new=same, violations=[]))
    assert "一致" in text


def test_applying_the_parity_record_touches_only_the_two_constants(tmp_path) -> None:
    """写回只改那两行：上面的长注释、下面的用例，一个字都不许动。"""
    tool = _tool()
    target = tmp_path / "test_heuristic_ai.py"
    unchanged = [
        "# 名录改动，不是打分重构（注释要保住）",
        'PARITY_CANDIDATES = 6285',
        'PARITY_DIGEST = "' + "d" * 64 + '"',
        "",
        "def test_the_score_refactor():",
        "    assert True",
    ]
    target.write_text("\n".join(unchanged) + "\n", encoding="utf-8")

    changed = tool.apply_parity_record(target, count=6301, digest="e" * 64)

    assert len(changed) == 2
    after = target.read_text(encoding="utf-8").splitlines()
    assert after[0] == unchanged[0], "注释被动了"
    assert after[1] == "PARITY_CANDIDATES = 6301"
    assert after[2] == 'PARITY_DIGEST = "' + "e" * 64 + '"'
    assert after[3:] == unchanged[3:], "常量之外的行被动了"


def test_applying_the_parity_record_fails_closed_on_a_foreign_shape(tmp_path) -> None:
    """常量换过写法（0 或 2 处声明）⇒ 直接退出，不许硬写。"""
    tool = _tool()
    target = tmp_path / "test_heuristic_ai.py"
    target.write_text("PARITY_CANDIDATES: int = 6285\n", encoding="utf-8")
    try:
        tool.apply_parity_record(target, count=1, digest="f" * 64)
    except SystemExit as exc:
        assert "命中 0 次" in str(exc)
    else:  # pragma: no cover - 只会走上面那条
        raise AssertionError("形状不符时没有 fail-closed")
    assert target.read_text(encoding="utf-8") == "PARITY_CANDIDATES: int = 6285\n"


def test_apply_is_only_accepted_with_record_parity() -> None:
    """`--apply` 只跟 `--record-parity` 配：其余模式一律不写文件（`--report` 也不）。"""
    tool = _tool()
    try:
        tool.main(["--report", "--apply"])
    except SystemExit as exc:
        assert exc.code == 2, f"--report --apply 应当被参数解析拒绝，实际 {exc.code!r}"
    else:  # pragma: no cover - 只会走上面那条
        raise AssertionError("--report --apply 没有被拒")


def test_the_m6_seed_site_runs_the_fast_deal_only_test() -> None:
    """M6 种子站点必须指向**只看发将面**的那条用例（整局那条要 8 局全打，进不了 --check）。"""
    tool = _tool()
    site = tool.SITES_BY_KEY["m6-seeds"]
    assert site.kind == "pytest"
    assert not site.slow, "发将面只读开局，不该被算成慢站点"
    assert site.target[0].endswith("::test_the_m6_closeout_seeds_deal_a_mixed_pool")
    assert "--next-seed" in site.fix

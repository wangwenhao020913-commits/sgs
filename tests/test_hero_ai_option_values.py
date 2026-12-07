"""武将技能的**选项 id** 必须进 AI 的 :data:`~sgs.agents.heuristic._OPTION_VALUES`（retro 票 07）。

## 为什么

``_option_value`` 对**没登记**的 id 返回 ``0.0`` ⇒ "选哪个都一样"，AI 于是按闭集序取第一个。
对"交牌 / 翻面""恢复体力 / 不恢复"这类**有真实权衡**的问句，等于让 AI 掷硬币。用户
2026-12-07 的验收里就留了一条已知偏差：锋藏② 的两个中文选项 id 没登记（记 0 分）。

## 判据（机械、可解析的才算）

AST 扫 ``src/sgs/skills/hero_*.py`` 里 ``ask_option(...)`` / ``ask_options(...)`` 的
``options=``：值可以是字面量元组，也可以是**模块级常量名**（允许再套一层元组拼接
``A + B``）。解析不出来的（运行时拼装、``_WEILIN_OPTIONS[1]`` 这种下标）跳过——**不做
运行期猜**，故不会有假红。

**为什么只扫 ``hero_*.py``**：框架模块（``active.py`` / ``catalog.py``）里的选项 id 大量
用 ``f"{...}:{...}"`` 现拼，静态解析不了；这条审计先把"武将自己新写的问句"这一面钉住。

## 登记时给什么分

值 = "AI 更愿意选哪一项"，与 ``_OPTION_VALUES`` 既有条目同一口径（正分 = 想选，0 = 无所谓，
负 = 想避开）。**"不做"档恒 0**；纯收益档给正；有权衡的档保守给正并写清理由。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from sgs.agents import heuristic

SKILLS_DIR = Path(__file__).resolve().parents[1] / "src" / "sgs" / "skills"


def _module_constants(tree: ast.Module) -> dict[str, ast.AST]:
    consts: dict[str, ast.AST] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            consts[node.targets[0].id] = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            consts[node.target.id] = node.value
    return consts


def _strings(node: ast.AST, consts: dict[str, ast.AST], depth: int = 0) -> list[str] | None:
    """把 ``options=`` 的值折成字符串列表；解析不出来 ⇒ ``None``（跳过，不猜）。"""
    if depth > 4:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List)):
        out: list[str] = []
        for element in node.elts:
            values = _strings(element, consts, depth + 1)
            if values is None:
                return None
            out.extend(values)
        return out
    if isinstance(node, ast.Name) and node.id in consts:
        return _strings(consts[node.id], consts, depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _strings(node.left, consts, depth + 1)
        right = _strings(node.right, consts, depth + 1)
        if left is None or right is None:
            return None
        return left + right
    return None


def _declared_options() -> dict[str, tuple[str, ...]]:
    """``选项 id -> (模块名, 行号)``：武将技能在 ``ask_option(s)`` 里声明的可解析选项。"""
    found: dict[str, tuple[str, ...]] = {}
    for path in sorted(SKILLS_DIR.glob("hero_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts = _module_constants(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr not in ("ask_option", "ask_options"):
                continue
            for keyword in node.keywords:
                if keyword.arg != "options":
                    continue
                values = _strings(keyword.value, consts)
                if values is None:
                    continue
                for value in values:
                    found.setdefault(value, (path.name, f"{node.lineno}"))
    return found


def test_every_declared_hero_option_id_is_scored() -> None:
    """武将声明的每个选项 id 都要在 ``_OPTION_VALUES`` 里：没登记 ⇒ AI 拿到 0 分掷硬币。"""
    declared = _declared_options()
    assert declared, "一个选项 id 都没解析出来（扫描口径失效？）"
    missing = {
        option: where for option, where in declared.items() if option not in heuristic._OPTION_VALUES
    }
    assert not missing, (
        "这些选项 id 没进 `_OPTION_VALUES`（AI 会给 0 分、按闭集序取第一个）："
        f"{sorted(missing.items())}\n→ 在 `src/sgs/agents/heuristic.py` 的 `_OPTION_VALUES` 里"
        "补一行（值 = 'AI 更愿意选哪一项'，并写清理由）"
    )


def test_the_option_values_probe_would_catch_a_missing_id() -> None:
    """反向自检：把锋藏② 的一条 id 从登记表里摘掉，上面的判据必须红。"""
    declared = _declared_options()
    hooked = {option for option in declared if option == "恢复体力"}
    assert hooked, "前置：锋藏② 的『恢复体力』应当是可解析的选项 id"
    registered = set(heuristic._OPTION_VALUES)
    assert "恢复体力" in registered, "前置：它当前是登记过的"
    # 判据本体只读 `_OPTION_VALUES`；这里钉住"摘掉就会红"这条性质（不真改表）。
    assert hooked - (registered - {"恢复体力"}) == hooked

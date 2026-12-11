"""复用登记表审计（``docs/agents/skill-authoring.md`` §3.4；用户 2026-12-16 裁定 Q9 / Q12）。

两层判据：

1. **表本身自洽**：键与源都是 ``CATALOG`` 里的真技能、无自指、无环、档位是三档之一；
2. **档位与代码相符**：A 档必须与源**形状同构**（钩子 / 接缝 / 修饰点 / 步骤序列 / 锁定位），
   C 档还要**文案逐字同**，B 档必须把差异写进 ``note``。

第 2 层是这张表存在的理由：一张"说自己复用了某条技能"却跟那条形状对不上的表，比没有表更坏
——它会把"新机制"在评审眼里看成"一行改动"。所以每条反向探针都在证明这层判据真的会咬。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from sgs.skills import CATALOG
from sgs.skills.reuse import (
    REUSE,
    REUSE_TIER,
    SAME_TEXT_TIER,
    TIERS,
    TWEAK_TIER,
    Reuse,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
"""仓根（`tools/` 不在包里，只能按目录导入）。"""


def _shapes() -> dict[str, object]:
    """`tools/dump_catalog.collect()` 的形状指纹（缺省面 = 装备之外的全部载体）。"""
    tools_dir = str(REPO_ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import dump_catalog

    return {shape.skill_id: shape for shape in dump_catalog.collect(include_equipment=False)}


def _cycles(table: Mapping[str, Reuse]) -> list[str]:
    """复用链成环（A → B → A）：形状判据对它没有意义，必须单独拦。"""
    out: list[str] = []
    for start in sorted(table):
        seen = [start]
        cursor = table[start].source
        while cursor and cursor in table:
            if cursor in seen:
                out.append(f"{start}: 复用链成环（{' → '.join([*seen, cursor])}）")
                break
            seen.append(cursor)
            cursor = table[cursor].source
    return out


def problems(table: Mapping[str, Reuse]) -> list[str]:
    """把整张表核一遍，返回人话问题清单（空 = 通过）。"""
    shapes = _shapes()
    out: list[str] = []
    for skill_id in sorted(table):
        entry = table[skill_id]
        if entry.tier not in TIERS:
            out.append(f"{skill_id}: 档位 {entry.tier!r} 不在三档 {TIERS} 里")
        if skill_id not in CATALOG:
            out.append(f"{skill_id}: 表里的新 id 不在 CATALOG 里")
            continue
        if entry.source == skill_id:
            out.append(f"{skill_id}: 源指向自己")
            continue
        if entry.source not in CATALOG:
            out.append(f"{skill_id}: 源 {entry.source!r} 不在 CATALOG 里")
            continue
        fresh, base = shapes.get(skill_id), shapes.get(entry.source)
        if fresh is None or base is None:
            out.append(f"{skill_id}: dump_catalog 没盘点到形状")
            continue
        if entry.tier in (REUSE_TIER, SAME_TEXT_TIER):
            if fresh.fingerprint() != base.fingerprint():
                out.append(
                    f"{skill_id}: 登记为「{entry.tier}」但与 {entry.source} 形状不同构"
                    f"（{fresh.fingerprint()} ≠ {base.fingerprint()}）"
                )
            if CATALOG[skill_id].locked != CATALOG[entry.source].locked:
                out.append(f"{skill_id}: 锁定位与源不同（「{entry.tier}」要求相同）")
        if entry.tier == SAME_TEXT_TIER:
            if CATALOG[skill_id].requirement != CATALOG[entry.source].requirement:
                out.append(f"{skill_id}: 登记为同文对、文案却与源不同")
        if entry.tier == TWEAK_TIER and not entry.note.strip():
            out.append(f"{skill_id}: 「{TWEAK_TIER}」必须把差异写进 note")
    out.extend(_cycles(table))
    return out


# ---------------------------------------------------------------------------
# 1. 真表：自洽 + 每条复用都真的有文案可展示
# ---------------------------------------------------------------------------


def test_the_registry_is_consistent_with_the_catalog() -> None:
    """整张表一遍核：源存在 / 无自指 / 无环 / 档位合法 / 形状与档位相符。"""
    found = problems(REUSE)
    assert not found, "复用登记表与代码不一致：\n" + "\n".join(f"  - {p}" for p in found)


def test_the_registry_starts_from_the_shance_batch() -> None:
    """初始样本 = 孙策 / 界孙策那批 7 条（用户 2026-12-16 裁定 Q15：存量不回填）。

    存量不回填是有意的：更早的同源对各自有测试，扫全仓只会换来"整齐"。这条钉住"别顺手
    把别人的技能扫进来"——真要扩表，先改这条断言的理由。
    """
    # sp12-wangyuanji 票 01（用户 2026-12-16）：王元姬【谦冲】① 的「视为拥有」把两条别人家
    # 的技能搬过来（【帷幕】= 贾诩移动版 / 【明哲】= SP诸葛瑾），两条都是**逐字同文 + 同一份
    # 回调** ⇒ 登记为 C 档同文对（7 → 9）。这是扩表的第二个理由：新武将带来的同文对。
    assert len(REUSE) == 9, f"复用登记表应恰 9 条（孙策那批 7 + 王元姬 ☆ 2），实得 {len(REUSE)}"


@pytest.mark.parametrize("skill_id", sorted(REUSE))
def test_every_reused_skill_has_text_to_show(skill_id: str) -> None:
    """每条复用技能都得有一句可展示的文案（前端只印服务端给的那一句，§3.3）。"""
    assert CATALOG[skill_id].requirement.strip(), f"{skill_id} 没有 requirement，前端会印 id"


# ---------------------------------------------------------------------------
# 2. 反向探针：每条判据都证明自己会咬
# ---------------------------------------------------------------------------


def test_the_audit_bites_on_a_source_that_does_not_exist() -> None:
    """源 id 打错一个字就该红——这是这张表最常见的人为错误。"""
    found = problems({"hero.sunce.yingzi": Reuse("hero.zhouyu.yingz", REUSE_TIER)})
    assert any("源" in item and "不在 CATALOG" in item for item in found), found


def test_the_audit_bites_on_a_shape_mismatch() -> None:
    """把一条摸牌阶段的技能登记成"复用了受伤后的技能" ⇒ 形状不同构，必须红。"""
    found = problems({"hero.sunce.yingzi": Reuse("hero.guojia.yiji", REUSE_TIER)})
    assert any("形状不同构" in item for item in found), found


def test_the_audit_bites_on_a_same_text_entry_whose_text_differs() -> None:
    """「同文对」是**逐字**同：文案差一个字就不是同文对，档位该降成 A。"""
    found = problems({"hero.jie_sunce.yingzi": Reuse("hero.jie_zhouyu.yingzi", SAME_TEXT_TIER)})
    assert any("同文对" in item and "文案" in item for item in found), found


def test_the_audit_bites_on_a_tweak_without_a_note() -> None:
    """「小改」的全部价值在 note：没写差异 = 评审看不到改了什么，必须红。"""
    found = problems({"hero.jie_sunce.hunzi": Reuse("hero.sunce.hunzi", TWEAK_TIER)})
    assert any("note" in item for item in found), found


def test_the_audit_bites_on_a_cycle() -> None:
    """两条技能互相当源 ⇒ 成环，形状判据对它没有意义。"""
    found = problems(
        {
            "hero.sunce.yingzi": Reuse("hero.sunce.yinghun", REUSE_TIER),
            "hero.sunce.yinghun": Reuse("hero.sunce.yingzi", REUSE_TIER),
        }
    )
    assert any("成环" in item for item in found), found


def test_the_audit_bites_on_a_self_reference() -> None:
    """源指向自己是最容易混进来的手滑。"""
    found = problems({"hero.sunce.yingzi": Reuse("hero.sunce.yingzi", REUSE_TIER)})
    assert any("源指向自己" in item for item in found), found


def test_the_audit_bites_on_an_unknown_tier() -> None:
    """档位拼错（例如「复用型」）不该静默通过。"""
    found = problems({"hero.sunce.yingzi": Reuse("hero.zhouyu.yingzi", "复用型")})
    assert any("档位" in item for item in found), found

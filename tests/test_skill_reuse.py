"""复用登记表审计（``docs/agents/skill-authoring.md`` §3.4；用户 2026-12-16 裁定 Q9 / Q12）。

两层判据：

1. **表本身自洽**：键与源都是 ``CATALOG`` 里的真技能、无自指、无环（沿主体段 + 机制段走）、
   档位是三档之一；多源条目另核 M1–M6（只许小改 / ``note`` 必填 / 每段源存在 /
   ``parts[0].source == source`` / 每段 ``anchor`` 可解析 / 成环沿所有段走）；
2. **档位与代码相符**（单源）：A 档必须与源**形状同构**（钩子 / 接缝 / 修饰点 / 步骤序列 /
   锁定位），C 档还要**文案逐字同**，B 档必须把差异写进 ``note``。多源条目的形状**不对同构
   负责**（机制段常带新钩子 / 新步骤），门禁在 M1–M6。

第 2 层是这张表存在的理由：一张"说自己复用了某条技能"却跟那条形状对不上的表，比没有表更坏
——它会把"新机制"在评审眼里看成"一行改动"。所以每条反向探针都在证明这层判据真的会咬。
"""

from __future__ import annotations

import re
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
    Part,
    Reuse,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
"""仓根（`tools/` 不在包里，只能按目录导入）。"""

_ANCHOR_RE = re.compile(r"^(?P<path>[A-Za-z0-9_./-]+\.py):(?P<symbol>[A-Za-z_][A-Za-z0-9_.]*)$")
"""多源落点：``<仓内路径>:<符号>``（路径相对仓根；符号按 def / class / 赋值 / import 解析）。"""

_MAIN_ANCHOR = "src/sgs/skills/active.py:_qiangxi_effect"
"""探针用的**真**落点：主体段（【强袭】的提交点）。"""

_MECH_ANCHOR = "src/sgs/skills/active.py:_gave_to"
"""探针用的**真**落点：机制段（逐目标记账）。"""


def _shapes() -> dict[str, object]:
    """`tools/dump_catalog.collect()` 的形状指纹（缺省面 = 装备之外的全部载体）。"""
    tools_dir = str(REPO_ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import dump_catalog

    return {shape.skill_id: shape for shape in dump_catalog.collect(include_equipment=False)}


def _sources(entry: Reuse) -> list[str]:
    """一条登记引用的**全部**源：主体段 + 机制段（成环检查沿这些边走）。

    去重保序：``parts[0].source`` 按约定与 ``source`` 相同（M4），不去重会让同一条边被走两遍。
    """
    out: list[str] = []
    for source in (entry.source, *(part.source for part in entry.parts)):
        if source and source not in out:
            out.append(source)
    return out


def _symbol_defined(source: str, symbol: str) -> bool:
    """``source`` 里有没有这个符号（def / class / 顶层赋值 / import；口径同文档落点审计）。"""
    head = symbol.split(".", 1)[0]
    return any(
        pattern.search(source) is not None
        for pattern in (
            re.compile(rf"^\s*(?:async\s+)?def {re.escape(head)}\b", re.MULTILINE),
            re.compile(rf"^\s*class {re.escape(head)}\b", re.MULTILINE),
            re.compile(rf"^{re.escape(head)}\s*[:=]", re.MULTILINE),
            re.compile(rf"^from\s+\S+\s+import\s+.*\b{re.escape(head)}\b", re.MULTILINE),
            re.compile(rf"^import\s+.*\b{re.escape(head)}\b", re.MULTILINE),
        )
    )


def _anchor_problem(anchor: str) -> str | None:
    """``<仓内路径>:<符号>`` 解析不了就返回人话原因（解析成功 = None）。"""
    match = _ANCHOR_RE.match(anchor.strip())
    if match is None:
        return f"落点 {anchor!r} 不是 `<仓内路径>:<符号>`（例：{_MECH_ANCHOR}）"
    target = REPO_ROOT / match["path"]
    if not target.is_file():
        return f"落点路径不存在：{match['path']}"
    if not _symbol_defined(target.read_text(encoding="utf-8"), match["symbol"]):
        return f"{match['path']} 里没有符号 {match['symbol']}"
    return None


def _multi_source_problems(skill_id: str, entry: Reuse) -> list[str]:
    """多源（组合复用 = 多源 B 档）的 5 条判据 M1–M5：单源条目直接放行。"""
    out: list[str] = []
    if not entry.parts:
        return out
    if entry.tier != TWEAK_TIER:
        out.append(f"{skill_id}: 多源只许「{TWEAK_TIER}」，实为「{entry.tier}」")
    if not entry.note.strip():
        out.append(f"{skill_id}: 多源必须把差异写进 note（差异行是签字对象）")
    if entry.parts[0].source != entry.source:
        out.append(
            f"{skill_id}: parts[0].source {entry.parts[0].source!r} 与 source "
            f"{entry.source!r} 不一致（主体段必须与主体源同一 id）"
        )
    for index, part in enumerate(entry.parts):
        segment = "主体段" if index == 0 else f"机制 {index} 段"
        if part.source not in CATALOG:
            out.append(f"{skill_id}: {segment}的源 {part.source!r} 不在 CATALOG 里")
        problem = _anchor_problem(part.anchor)
        if problem is not None:
            out.append(f"{skill_id}: {segment}落点不可解析——{problem}")
    return out


def _cycles(table: Mapping[str, Reuse]) -> list[str]:
    """复用链成环（A → B → A）：形状判据对它没有意义，必须单独拦。

    多源表里一次登记有**多条出边**（主体段 + 机制段），故沿全部 ``_sources`` 走。
    """
    out: list[str] = []
    for start in sorted(table):
        stack: list[tuple[str, tuple[str, ...]]] = [(start, (start,))]
        while stack:
            cursor, path = stack.pop()
            for source in _sources(table[cursor]):
                if source in path:
                    out.append(f"{start}: 复用链成环（{' → '.join([*path, source])}）")
                elif source in table:
                    stack.append((source, (*path, source)))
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
        out.extend(_multi_source_problems(skill_id, entry))
        fresh, base = shapes.get(skill_id), shapes.get(entry.source)
        if fresh is None or base is None:
            out.append(f"{skill_id}: dump_catalog 没盘点到形状")
            continue
        if entry.parts:
            # 多源：形状 / 锁定位 / 文案**不对同构负责**（§3.4「组合复用」）——机制段常带新
            # 钩子 / 新步骤，与主体源不同构是允许的；门禁在 M1–M6，不在形状。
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
    # jie-huo-dianwei 票 02（用户 2026-12-13 签 Q1=A / Q2=A）：界典韦移动版【强袭】= **首个真实
    # 多源登记**（主体 = 典韦移动版【强袭】+ 机制段 = 界刘备【仁德】的逐目标记账）——扩表的
    # 第三个理由：把仓里**已有的机制**拼起来（§3.4「组合复用（多源 B 档）」）。
    # jie-huo-pangde 票 01（用户 2026-12-13 签）：界庞德移动版【马术】= 第五条同形实例（A 档
    # 复用，源 = 庞德移动版【马术】）——扩表的第四个理由：同一份牌面再来一个武将归属。
    # jie-lin-batch 票 01（用户 2026-12-13 签）：界曹丕移动版三条 —— 【颂威】A 档同形实例、
    # 【行殇】B 档多源（搬牌体 + RECOVER 帧）、【放逐】B 档四源多源（选座 / 换应答者 /
    # 目标自选弃置 / 失体力帧）⇒ 11 → 14。
    # jie-lin-batch 票 02（用户 2026-12-13 签）：界董卓移动版四条 —— 【酒池】B 档多源
    # （同一转化 + 单技能失效）、【肉林】/【崩坏】/【暴虐】A 档同形实例 ⇒ 14 → 18。
    # yijiang-2011-caozhi 票 02（用户 2026-12-16 签 G1/G2）：曹植 / 界曹植【落英】**逐字同文**
    # ⇒ C 档同文对（18 → 19）。第五个扩表理由：同一句牌面在新包上再来一次归属。
    # jie-shan-batch 票 01（用户 2026-12-15 签「同意」）：界蔡文姬两条 —— 【悲歌】B 档小改、
    # 【断肠】C 档同文对 ⇒ 19 → 21（同批票 02 / 03 各自再 +3）。
    # jie-shan-batch 票 02（用户 2026-12-15 签「同意」）：界邓艾三条 —— 【屯田】B 档小改、
    # 【凿险】B 档小改、★【急袭】C 档同文对 ⇒ 21 → 24。
    # jie-shan-batch 票 03（用户 2026-12-15 签「同意」）：界姜维三条 —— 【挑衅】B 档小改、
    # 【志继】B 档小改、★【观星】C 档同文对 ⇒ 24 → 27。
    # jie-shan-batch 票 04（用户 2026-12-15 全签认）：界左慈两条 —— 【化身】B 档小改、
    # 【新生】C 档同文对 ⇒ 27 → 29。
    # 兵势篇-节包·势桓阶 ☆【奇策】（xunyou-shi-huanjie 票，2026-12-23）：与荀攸【奇策】
    # 逐字同文、共用同一个 `QICE_FLOW` / 回调（独立 id；势桓阶由普通技【共谋】授予）
    # ⇒ C 档同文对（29 → 30）。第六个扩表理由：同一份牌面跨武将的 ☆ 归属。
    assert len(REUSE) == 30, (
        "复用登记表应恰 30 条（孙策那批 7 + 王元姬 ☆ 2 + 界典韦 1 + 界庞德 1 + 界曹丕 3 + "
        "界董卓 4 + 界蔡文姬 2 + 界邓艾 3 + 界姜维 3 + 界左慈 2 + 势桓阶 ☆奇策 1），"
        f"实得 {len(REUSE)}"
    )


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


# ---------------------------------------------------------------------------
# 3. 反向探针：多源（组合复用 = 多源 B 档）的 5 条判据 M1–M5 各咬一次 + M6
# ---------------------------------------------------------------------------


def _multi_entry(
    *,
    source: str = "hero.zhouyu.yingzi",
    tier: str = TWEAK_TIER,
    note: str = "主体段：借候选与结算；机制段：借逐目标记账",
    parts: tuple[Part, ...] | None = None,
) -> Reuse:
    """合成一条多源登记（缺省形态合法：主体段 = 源技能，机制段 = 真符号落点）。"""
    return Reuse(
        source,
        tier,
        note,
        parts=parts
        if parts is not None
        else (Part(source, _MAIN_ANCHOR, "主体的结算落点"), Part("hero.jie_liubei.rende", _MECH_ANCHOR)),
    )


def test_a_well_formed_multi_source_entry_passes() -> None:
    """正例：合法的多源条目不该被 M1–M6 误伤（否则下面五条探针只能证明"永远红"）。"""
    found = problems({"hero.sunce.yingzi": _multi_entry()})
    assert not found, found


def test_the_audit_bites_on_a_multi_source_entry_outside_the_tweak_tier() -> None:
    """M1：多源必然是「小改」——A / C 的免签建立在"差异只有 id 与文案"上。"""
    found = problems({"hero.sunce.yingzi": _multi_entry(tier=REUSE_TIER)})
    assert any("多源只许" in item for item in found), found


def test_the_audit_bites_on_a_multi_source_entry_without_a_note() -> None:
    """M2：多源沿用 B 档规则——差异行是签字对象，没写就得红。"""
    found = problems({"hero.sunce.yingzi": _multi_entry(note="")})
    assert any("多源必须把差异写进 note" in item for item in found), found


def test_the_audit_bites_on_a_multi_source_part_source_that_does_not_exist() -> None:
    """M3：机制段的源 id 打错一个字（多源最常见的人为错误）。"""
    found = problems(
        {
            "hero.sunce.yingzi": _multi_entry(
                parts=(
                    Part("hero.zhouyu.yingzi", _MAIN_ANCHOR),
                    Part("hero.jie_liubei.rend", _MECH_ANCHOR),
                ),
            )
        }
    )
    assert any("机制 1 段的源" in item and "不在 CATALOG" in item for item in found), found


def test_the_audit_bites_on_parts_whose_head_is_not_the_main_source() -> None:
    """M4：``parts[0]`` 是主体段——两处写真话会漂，这条把它变成红。"""
    found = problems(
        {
            "hero.sunce.yingzi": _multi_entry(
                parts=(Part("hero.jie_liubei.rende", _MAIN_ANCHOR), Part("hero.jie_liubei.rende", _MECH_ANCHOR)),
            )
        }
    )
    assert any("parts[0].source" in item and "不一致" in item for item in found), found


def test_the_audit_bites_on_an_anchor_that_does_not_resolve() -> None:
    """M5：**本票的核心**——落点打错（符号不存在）就是注释，必须红。"""
    found = problems(
        {
            "hero.sunce.yingzi": _multi_entry(
                parts=(Part("hero.zhouyu.yingzi", _MAIN_ANCHOR), Part("hero.jie_liubei.rende", "src/sgs/skills/active.py:_gave_to_typo")),
            )
        }
    )
    assert any("落点不可解析" in item and "_gave_to_typo" in item for item in found), found


def test_the_audit_bites_on_a_cycle_through_a_mechanism_part() -> None:
    """M6：成环检查沿 ``source`` + 所有 ``part.source`` 走——只走单链会漏掉机制段这条边。"""
    found = problems(
        {
            "hero.sunce.yingzi": _multi_entry(
                source="hero.zhouyu.yingzi",
                parts=(
                    Part("hero.zhouyu.yingzi", _MAIN_ANCHOR),
                    Part("hero.sunce.yinghun", _MECH_ANCHOR),
                ),
            ),
            "hero.sunce.yinghun": Reuse(
                "hero.sunce.yingzi", TWEAK_TIER, note="合成环的另一端"
            ),
        }
    )
    assert any("成环" in item and "yinghun" in item for item in found), found


def test_the_similarity_tool_reports_multi_source_parts(capsys, monkeypatch) -> None:
    """`--reuse … --as …` 遇到多源登记：只对主体段判档、逐段打落点，且不关闭快速通道。

    单源「不可复用」返回 3 是既有口径；多源若也返回 3，就等于说"机制段不许有差异"——
    与 §3.4「组合复用」相反。这条钉住工具的这一分支真的走到（否则 CLI 输出只是没改）。
    """
    tools_dir = str(REPO_ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import similar_skills

    entry = _multi_entry(
        source="hero.sunce.yingzi",
        note="主体段与机制段的差异逐字",
        parts=(
            Part("hero.sunce.yingzi", _MAIN_ANCHOR),
            Part("hero.jie_liubei.rende", _MECH_ANCHOR),
        ),
    )
    monkeypatch.setattr(similar_skills, "REUSE", {"hero.sunce.hunzi": entry})
    code = similar_skills.main(["--reuse", "hero.sunce.yingzi", "--as", "hero.sunce.hunzi"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "多源：2 段（主体 1 + 机制 1）" in out, out
    assert _MECH_ANCHOR in out, out
    assert "机制段不做形状判定" in out, out

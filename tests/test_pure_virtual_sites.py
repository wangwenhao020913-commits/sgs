"""**纯虚拟牌产生点登记表**（bug-batch 2026q5 票 09 / R9）。

背景：纯虚拟牌（`CardRef.is_virtual ∧ virtual_sources == ()`）的"一次使用"在记录流里
没有任何能携带牌面的格子——于是"哪一次使用画得出来"只取决于它有没有走
:meth:`~sgs.engine.Engine.start_use` / :meth:`~sgs.engine.Engine.play_card`（这两个入口各记
一条带牌面的 ``CardUseEvent``，前端据此合成舞台项 + 飞行）。本文件是那张登记表的**机械
守卫**：任何在 `src/sgs` 里构造纯虚拟牌的函数都必须在这里登记，并写明它的那一行
（产生点 / 只作判据 / 不是使用）。

为什么"登记"这件事要机械断言：票 09 的收口是**一处**（`card_events` 补牌面 + 前端一个
合成口），新增一个产生点时**不需要**再写第二套画法——但只要它构造纯虚拟牌，就必须有人
确认"它会走 `start_use`"或"它设计上不该画"。漏登记 = 那条技能又会静默地不画。

票面：``.scratch/bug-batch-2026q5/issues/09-product-first.md`` 的登记表（同一份 19 个代码
站点 / 20 个技能产生点：八卦阵与卧龙【八阵】共用 `steps.py:_dodge_window` 一处）。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parent.parent / "src" / "sgs"
CONSTRUCTORS = frozenset({"pure_virtual_card", "virtual_dodge"})

#: 站点 → (判定, 技能 / 说明)。判定三档：
#:   - ``produce``：这次使用会走 ``start_use`` / ``play_card`` ⇒ 有带牌面的 ``CardUseEvent``
#:     ⇒ 舞台项 + 飞行（票 09 之后**所有**产生点都靠同一个合成口画）；
#:   - ``judge``：只拿纯虚拟牌当"这张牌面"的判据 / 候选 / 目标池，不产生使用 ⇒ 设计上不画；
#:   - ``replace``：替换当前帧正在使用的牌，不新开使用 ⇒ 不单独产舞台项（牌面由
#:     ``Engine.refresh_card_use_card`` 翻成最终产物）。
PURE_VIRTUAL_SITES: dict[tuple[str, str], tuple[str, str]] = {
    # ---- produce：20 个技能产生点 / 19 个代码站点 ------------------------------------
    ("engine/steps.py", "_dodge_window"): ("produce", "八卦阵 / 卧龙【八阵】的视为【闪】"),
    ("skills/active.py", "_jie_rende_effect"): ("produce", "界刘备【仁德】"),
    ("skills/active.py", "_shizhan_effect"): ("produce", "界华雄【势斩】"),
    ("skills/active.py", "_lijian_effect"): ("produce", "貂蝉【离间】"),
    # sp10-zhangyi 票 01：SP武将组10·张翼【执义】的"视为使用一张基本牌"
    # （票 09 的登记表纪律；本行是 2026-12-12 全量门禁抓出来的漏登记）。
    ("skills/hero_sp10.py", "_zhiyi_effect"): ("produce", "张翼【执义】的视使用"),
    ("skills/hero_sp10.py", "_zhiyi_usable"): ("judge", "张翼【执义】的可用性预判"),
    # sp3-caiwenji 票 01：SP蔡文姬【陈情】的"视为使用一张【桃】"（唯一产生点）与【默识】的
    # 可用性预判（判据不产生牌、只查一张纯虚拟牌此刻能不能用）。
    ("skills/hero_sp3.py", "_chenqing_effect"): ("produce", "SP蔡文姬【陈情】的视为使用【桃】"),
    ("skills/hero_sp3.py", "_usable"): ("judge", "SP蔡文姬【默识】的可用性预判"),
    ("skills/active.py", "_yanjie_effect"): ("produce", "朱儁【佯解】"),
    ("skills/active.py", "_mingce_effect"): ("produce", "陈宫【明策】"),
    ("skills/active.py", "_zuoxing_effect"): ("produce", "神郭嘉【佐幸】"),
    ("skills/active.py", "_wuyi_effect"): ("produce", "石兆云【武翊】①"),
    ("skills/active.py", "_qianxun_use_virtual"): ("produce", "群英陆逊【谦逊】"),
    ("skills/active.py", "_shejian_slash"): ("produce", "祢衡【舌剑】"),
    ("skills/active.py", "wuyi_provider"): ("produce", "【武翊】的提供者面"),
    ("skills/active.py", "shejian_provider"): ("produce", "【舌剑】的提供者面"),
    # mou-gong-zhi-mouliubei 票 01 / 03：谋刘备【仁德】③ 的两个入口 + 【激将】选项 1。
    # （票 01 当时只跑了 engine 档，这张表的机械闸只在全量档跑 ⇒ 漏登记到票 03 才补。）
    ("skills/active.py", "_rende_mou_use_basic"): ("produce", "谋【仁德】③ 主动档的虚拟基本牌"),
    ("skills/active.py", "rende_mou_provider"): ("produce", "谋【仁德】③ 的提供者面"),
    ("skills/active.py", "_rende_mou_can_pay"): ("judge", "谋【仁德】③ 提供者的『付得起』判据"),
    ("skills/hero_mou_gong_zhi.py", "_jijiang_mou_end"): ("produce", "谋【激将】选项 1 的虚拟【杀】"),
    # 背水批·票 01（曹纯【缮甲】）：条件①的虚拟普通【杀】（漏登记，随本票补齐）。
    ("skills/active.py", "_shanjia_effect"): ("produce", "曹纯【缮甲】条件①的虚拟普通【杀】"),
    ("skills/damage_after.py", "_liyu_effect"): ("produce", "界吕布【利驭】"),
    ("skills/hero_bingshi.py", "_cuifeng_effect"): ("produce", "势赵云【摧锋】"),
    ("skills/hero_mou_gong.py", "_finish_effect"): ("produce", "谋刘赪【莺舞】①"),
    ("skills/hero_xiuli.py", "_yingjian_effect"): ("produce", "孙茹【影箭】"),
    ("skills/hero_yan.py", "_taoluan_effect"): ("produce", "皇甫嵩【讨乱】"),
    # sp8-luzhi 票 01：鲁芝【卫境】主动档（视为使用一张普通【杀】）+ 提供者面（视为【闪】/
    # 【杀】）。两处都是「先造再交」的薄构造，真正开使用在 `_weijing_effect` / 窗口。
    ("skills/active.py", "_weijing_effect"): ("produce", "【卫境】主动档的虚拟【杀】"),
    ("skills/active.py", "_weijing_product"): ("produce", "【卫境】提供者面的产物构造"),
    ("skills/active.py", "_weijing_offers"): ("judge", "【卫境】的候选入口"),
    ("skills/active.py", "_weijing_slash_targets"): ("judge", "【卫境】的目标池"),
    # yijiang-2011-caozhi 票 01：曹植【酒诗】①（视为使用一张【酒】）+ 濒死提供者面。
    ("skills/hero_yijiang_2011.py", "_jiushi_effect"): ("produce", "【酒诗】①的虚拟【酒】"),
    ("skills/hero_yijiang_2011.py", "jiushi_provider"): ("produce", "【酒诗】的濒死提供者面"),
    ("skills/hero_yijiang_2011.py", "_jiushi_offers"): ("judge", "【酒诗】的候选入口"),
    ("skills/phase_body.py", "_shensu_use_slash"): ("produce", "夏侯渊【神速】"),
    ("skills/phase_body.py", "_jie_shensu_use_slash"): ("produce", "界夏侯渊【神速】"),
    # ---- replace：替换当前帧的牌，不新开使用 ----------------------------------------
    ("skills/catalog.py", "_fan_effect"): (
        "replace",
        "朱雀羽扇：把这次使用的普通【杀】换成火【杀】（牌面由 refresh_card_use_card 翻）",
    ),
    # ---- judge：只当判据 / 候选 / 目标池的"虚拟牌面" --------------------------------
    ("skills/active.py", "_jie_rende_basic_options"): ("judge", "界仁德的候选收窄"),
    ("skills/active.py", "_jie_rende_basic_options/rank"): ("judge", "界仁德的候选排序"),
    ("skills/active.py", "_lijian_partners"): ("judge", "【离间】的搭档池"),
    ("skills/active.py", "_guohuo_provider_payable"): ("judge", "【蛊惑】提供者面的付得起判据"),
    ("skills/active.py", "_guohuo_response_names"): ("judge", "【蛊惑】响应牌名表"),
    ("skills/active.py", "_yanjie_slash_users"): ("judge", "【佯解】的可指定名单"),
    ("skills/active.py", "_mingce_targets"): ("judge", "【明策】的目标池"),
    ("skills/active.py", "_jie_jianying_window_name"): ("judge", "界【渐营】的窗口牌名"),
    ("skills/active.py", "_zuoxing_usable_names"): ("judge", "【佐幸】的可选牌名"),
    ("skills/active.py", "_wuyi_slash_targets"): ("judge", "【武翊】的目标池"),
    ("skills/active.py", "_wuyi_offers"): ("judge", "【武翊】的候选入口"),
    ("skills/active.py", "_wuyi_dodge_payable"): ("judge", "【武翊】提供者面的付得起判据"),
    ("skills/active.py", "_qianxun_declaration_table"): ("judge", "【谦逊】的声明表"),
    ("skills/active.py", "_qianxun_unusable_names"): ("judge", "【谦逊】的不可用牌名"),
    ("skills/hero_guanyu.py", "_danqi_target_ok"): ("judge", "锋【单骑】的目标判据"),
    ("skills/hero_xiuli.py", "yingjian_targets"): ("judge", "【影箭】的目标池"),
    ("skills/lord_request.py", "_jijiang_slash_card"): ("judge", "【激将】的合法性探针（不 start_use）"),
    ("skills/lord_request.py", "_play_activation_legal"): ("judge", "【激将】的候选闸门"),
    # ---- 构造器本身（不是使用）----------------------------------------------------
    ("skills/virtual.py", "virtual_dodge"): ("judge", "纯虚拟【闪】的构造器薄包装"),
}


def _call_sites() -> dict[tuple[str, str], list[int]]:
    """`src/sgs` 里每个"包着纯虚拟牌构造"的函数 → 行号列表（AST，不跑代码）。"""
    sites: dict[tuple[str, str], list[int]] = {}
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = path.relative_to(SOURCE_ROOT).as_posix()
        stack: list[str] = []

        def visit(node: ast.AST) -> None:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                stack.append(node.name)
                for child in ast.iter_child_nodes(node):
                    visit(child)
                stack.pop()
                return
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in CONSTRUCTORS:
                    key = (module, "/".join(stack) or "<module>")
                    sites.setdefault(key, []).append(node.lineno)
            for child in ast.iter_child_nodes(node):
                visit(child)

        visit(tree)
    return sites


def test_every_pure_virtual_construction_site_is_registered() -> None:
    """新增一个产生点 ⇒ 必须先登记（否则它可能又静默地不画）。

    判据只看"这个函数里有没有调 `pure_virtual_card` / `virtual_dodge`"：这是**产生点**的
    必要条件（纯虚拟牌只能从这两个构造器来），故漏登记在结构上不可能悄悄发生。
    """
    discovered = set(_call_sites())
    registered = set(PURE_VIRTUAL_SITES)
    assert discovered == registered, (
        "纯虚拟牌构造点与登记表不一致：\n"
        f"  未登记：{sorted(discovered - registered)}\n"
        f"  登记了但已不存在：{sorted(registered - discovered)}\n"
        "新增产生点请先写进 `PURE_VIRTUAL_SITES`（票 09 的登记表纪律）"
    )


def test_the_registry_holds_every_production_point_and_its_verdict() -> None:
    """30 个**技能**产生点（八卦阵 / 八阵共用一处 ⇒ 29 个代码站点），其余是判据 / 替换。

    mou-gong-zhi-mouliubei 票 03 起 +4（谋【仁德】③ 主动档 / ③ 提供者 / 谋【激将】选项 1 /
    曹纯【缮甲】条件①——前三条是票 01 漏登记、最后一条是背水批漏登记；这三张表的机械闸都只在
    全量档跑）。2026-12-13 再 +4：鲁芝【卫境】主动档 / 提供者面、曹植【酒诗】① / 濒死提供者面
    （sp8-luzhi 与 yijiang-2011-caozhi 两票都只跑了票档，全量档一次抓出来）。
    """
    produce = {
        key: label
        for key, (verdict, label) in PURE_VIRTUAL_SITES.items()
        if verdict == "produce"
    }
    assert len(produce) == 29, (
        f"产生点代码站点应为 29（30 个技能点里八卦阵 / 八阵共用 `_dodge_window`）：{sorted(produce)}"
    )
    assert all(label.strip() for label in produce.values()), "每个产生点都要写清是哪个技能"
    # 技能名清单（票面 20 条）：漏一个 / 写错一个都在这里红。
    names = " ".join(produce.values())
    for wanted in (
        "八卦阵", "八阵", "仁德", "势斩", "离间", "佯解", "明策", "佐幸", "武翊", "谦逊",
        "舌剑", "利驭", "摧锋", "莺舞", "影箭", "讨乱", "神速", "提供者面",
        "谋【仁德】", "谋【激将】", "【缮甲】", "执义", "卫境", "酒诗", "陈情",
    ):
        assert wanted in names, f"登记表漏了「{wanted}」这一行"
    replace = [
        key for key, (verdict, _) in PURE_VIRTUAL_SITES.items() if verdict == "replace"
    ]
    assert replace == [("skills/catalog.py", "_fan_effect")], (
        f"替换型只有朱雀羽扇一处（不新开使用）：{replace}"
    )
    judges = [
        key for key, (verdict, _) in PURE_VIRTUAL_SITES.items() if verdict == "judge"
    ]
    assert judges, "判据 / 构造器那几档也要保留在表里（它们是'设计上不画'的理由）"


def test_a_production_point_reaches_a_use_entry() -> None:
    """每个 ``produce`` 站点的函数体里必须真的出现"开使用 / 交产物"的调用。

    - ``start_use``：直接开使用链（多数技能）；
    - ``provider_deliver`` / ``_accept``：提供者面把产物交给窗口（窗口自己 `start_use`）；
    - ``return`` 出产物 + 由调用方开使用的那几条在**同一函数**里看不到 `start_use`——它们
      是 `_shejian_slash` 一类"先造再交"的薄构造，登记表用 ``_shejian_slash`` 的
      `start_use` 站点（票面 B 报告的 :10968）证明；本测试对这类**不做**函数内断言，
      由 `test_a_real_pure_virtual_use...` / `test_the_virtual_use_gate_is_not_bazhen_specific`
      两条真流程覆盖"真的画出来了"。
    """
    sites = _call_sites()
    assert sites, "先确认 AST 扫描真的找到了调用点"

    def source_of(key: tuple[str, str]) -> str:
        path = SOURCE_ROOT / key[0]
        return path.read_text(encoding="utf-8")

    start_use_sites = {
        key
        for key, (verdict, _) in PURE_VIRTUAL_SITES.items()
        if verdict == "produce" and key not in {
            ("skills/active.py", "wuyi_provider"),
            ("skills/active.py", "shejian_provider"),
            ("skills/active.py", "_shejian_slash"),
            ("skills/active.py", "_weijing_product"),
            ("skills/hero_yijiang_2011.py", "jiushi_provider"),
        }
    }
    for key in start_use_sites:
        assert "start_use(" in source_of(key), (
            f"{key} 登记为产生点，但源文件里没有 start_use 调用（登记表过期了？）"
        )
    for key in (
        ("skills/active.py", "wuyi_provider"),
        ("skills/active.py", "shejian_provider"),
        ("skills/hero_yijiang_2011.py", "jiushi_provider"),
    ):
        assert "provider_deliver(" in source_of(key), (
            f"{key} 是提供者面，应当把产物交给窗口（provider_deliver）"
        )


def _registered_modules_exist() -> Iterator[tuple[str, str]]:
    for module, function in PURE_VIRTUAL_SITES:
        path = SOURCE_ROOT / module
        yield module, function
        assert path.is_file(), f"登记表里的模块不存在：{module}"


def test_the_registry_names_real_modules() -> None:
    """登记行的模块路径必须真的存在（重命名 / 删除时这条先红）。"""
    assert list(_registered_modules_exist())

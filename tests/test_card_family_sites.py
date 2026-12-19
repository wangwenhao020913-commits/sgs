"""【杀】家族站点的**全树审计**（M5 retro：族判据只做了一半）。

M5 的 05b / bugfix 两次修的都是同一错型：某处仍在用 ``card.type == "slash"`` 判族，于是
火【杀】/ 雷【杀】/ 转化与虚拟【杀】被漏掉。修一处漏一处的原因是——"哪些地方会决定一张牌
是不是【杀】"从来没有一份可机械核对的清单。

本测试把清单变成门禁：

1. 扫 ``src/sgs`` 里**所有**非 docstring 的字符串字面量 ``"slash"``（比较 / 参数 / 数据表
   的键都算），按"所属函数 / 类 / 模块级常量"归组；
2. 每一个站点都必须在 :data:`ALLOWLIST` 里登记，并二选一：
   - :data:`FAMILY`：判族处（直接或下游调用 ``is_slash`` / ``satisfies_required``）；
   - :data:`NORMAL`：**有意**只认普通【杀】（如朱雀羽扇的源筛选、藤甲免疫、转化产物），
     每条必须写一行理由；
3. 新站点（含"同一函数里多出第二处"）⇒ 红；allowlist 里的条目消失（函数改名 / 代码搬走）
   ⇒ 也红——清单与源码必须同步；
4. 合成探针证明审计真的会咬：未登记的 ``card.type == "slash"`` 被报出，已登记的同一片段
   不报，函数里多一处同片段时报计数不符。

判据只读 AST + 源码文本：不 import ``src/sgs``（否则扫描对象会被运行时副作用污染）。
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src" / "sgs"

FAMILY = "family-aware"
NORMAL = "normal-only"

TARGET = "slash"
"""家族键：与 :data:`sgs.effects.behaviors.SLASH_FAMILY_KEY` 同一个线上取值。"""


@dataclass(frozen=True)
class Rule:
    """一条登记：``count`` = 该片段在同一所属处出现的次数（防"同函数多一处"漏网）。"""

    kind: str
    count: int
    reason: str


Site = tuple[str, str, str]
"""``(相对路径, 所属函数 / 类 / 模块级常量, 归一化源码行)``。"""


# ---------------------------------------------------------------------------
# 扫描器
# ---------------------------------------------------------------------------


def _docstring_constants(tree: ast.AST) -> set[int]:
    """模块 / 类 / 函数的 docstring 节点 id——docstring 里的提及**不算**落点。"""
    out: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            out.add(id(body[0].value))
    return out


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }


def _owner(node: ast.AST, tree: ast.AST) -> str:
    """站点所属的**稳定名字**：函数 / 类的点分名；模块级取最近的赋值目标名。

    模块级常量（``_VINE_ARMOR_IMMUNE_CARD_TYPES`` / ``CARD_BEHAVIORS`` / ``GREEN_DRAGON_FLOW``
    / ``CONVERSION_SKILLS``……）是"族判据"最常见的住址；若统一记成 ``<module>``，同一文件里
    新增一个模块级站点就会被已有的 ``<module>`` 条目遮住。故模块级下沉到赋值目标名。
    """
    parent = _parent_map(tree)
    parts: list[str] = []
    cursor: ast.AST = node
    while cursor in parent:
        holder = parent[cursor]
        if isinstance(holder, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parts.append(holder.name)
        cursor = holder
    if parts:
        return ".".join(reversed(parts))
    cursor = node
    while cursor in parent:
        holder = parent[cursor]
        if isinstance(holder, ast.Assign):
            target = holder.targets[0]
            if isinstance(target, ast.Name):
                return target.id
        if isinstance(holder, ast.AnnAssign):
            target = holder.target
            if isinstance(target, ast.Name):
                return target.id
        cursor = holder
    return "<module>"


def scan_source(source: str, path: str) -> Counter[Site]:
    """扫一份源码，返回 ``{(路径, 所属, 片段): 次数}``。"""
    tree = ast.parse(source)
    docstrings = _docstring_constants(tree)
    lines = source.splitlines()
    hits: Counter[Site] = Counter()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Constant)
            and node.value == TARGET
            and id(node) not in docstrings
        ):
            continue
        snippet = " ".join(lines[node.lineno - 1].split())
        hits[(path, _owner(node, tree), snippet)] += 1
    return hits


def scan_tree(root: Path = SRC_ROOT) -> Counter[Site]:
    """扫整个源码树（``.py``，跳过 ``__pycache__``）。"""
    hits: Counter[Site] = Counter()
    for file in sorted(root.rglob("*.py")):
        if "__pycache__" in file.parts:
            continue
        rel = file.relative_to(REPO_ROOT).as_posix()
        hits.update(scan_source(file.read_text(encoding="utf-8"), rel))
    return hits


def audit(hits: Counter[Site], allowlist: dict[Site, Rule]) -> list[str]:
    """把扫描结果与登记表对照；返回**全部**问题（不 fail-fast，一次看全）。"""
    problems: list[str] = []
    for site, count in sorted(hits.items()):
        rule = allowlist.get(site)
        label = f"{site[0]} :: {site[1]} :: {site[2]}"
        if rule is None:
            problems.append(
                f"未分类的 【杀】族站点：{label}（出现 {count} 次）——"
                f"登记为 {FAMILY}（判族走 is_slash / satisfies_required）或 {NORMAL}（写一行理由）"
            )
        elif rule.kind not in (FAMILY, NORMAL):
            problems.append(f"{label} 的分类 {rule.kind!r} 不是 {FAMILY!r} / {NORMAL!r}")
        elif not rule.reason.strip():
            problems.append(f"{label} 缺少一行理由")
        elif rule.count != count:
            problems.append(
                f"{label} 的站点数变了：登记 {rule.count} 处，实得 {count} 处——"
                "这多半是同一处又加了一行判族代码（或删了一处）"
            )
    for site in sorted(set(allowlist) - set(hits)):
        problems.append(
            f"allowlist 条目已不存在：{site[0]} :: {site[1]} :: {site[2]}——"
            "函数改名 / 代码搬走时请同步这一份清单"
        )
    return problems


# ---------------------------------------------------------------------------
# 登记表：当前全树 28 处 / 26 组（M5 05b + bugfix 之后的真实状态）
# ---------------------------------------------------------------------------

ALLOWLIST: dict[Site, Rule] = {
    # ---- ai-v18-pilot2 票 01（S1）：g4 的「普通【杀】」有意只认普通杀牌型 ----
    # 属性【杀】由 g4_elemental_slash 单列（同一函数里两条判据分工），不是漏了族判据。
    (
        "src/sgs/agents/features.py",
        "doudizhu_features",
        'if card_type == "slash" and identity == "farmer":',
    ): Rule(NORMAL, 1, "g4_normal_slash：农民侧普通【杀】的 0/1 特征；属性杀另走 g4_elemental_slash，有意 normal-only"),
    # ---- zhujun 票 01：朱儁【佯解】的三处 "slash" 字面量（**都不是判族**）----
    (
        "src/sgs/skills/active.py",
        "ACTIVE_SKILLS",
        '"slash": "令另一名其他角色视为对与你拼点的角色使用一张火【杀】",',
    ): Rule(NORMAL, 1, "分步文案的**步骤键**（`step_requirements` 的 `slash` 那一行），不是牌型判据；火【杀】的族判据走产物行为表"),
    (
        "src/sgs/skills/active.py",
        "_yanjie_effect",
        'frame.data[_YANJIE_STAGE_KEY] = "won" if won else "slash"',
    ): Rule(NORMAL, 1, "帧私有游标的**段名**（`slash` = 「是否令其使用火【杀】」那一段），与牌型无关"),
    (
        "src/sgs/skills/active.py",
        "_yanjie_effect",
        'if stage == "slash":',
    ): Rule(NORMAL, 1, "同上：读段名，不是判族"),

    # yijiang-2011-chengong-masu 票 01：陈宫【明策】的**产物**是**普通【杀】**（牌面逐字
    # 「使用一张普通【杀】」；纯虚拟牌无属性）⇒ 两处都有意 normal-only。若哪天改成"任意
    # 【杀】族"，这两处要跟着换判据并改登记。
    (
        "src/sgs/skills/active.py",
        "_mingce_effect",
        'pure_virtual_card(state, "slash"),',
    ): Rule(NORMAL, 1, "【明策】的产物：牌面写「普通【杀】」⇒ 纯虚拟普通杀，有意 normal-only"),
    (
        "src/sgs/skills/active.py",
        "_mingce_targets",
        'card = pure_virtual_card(state, "slash")',
    ): Rule(NORMAL, 1, "【明策】第二目标的合法性判据 = 它要使用的那张产物（普通【杀】），同 normal-only"),

    # sp3-caiwenji 票 01：SP蔡文姬【默识】的可记录牌名表——`"slash"` 是**牌名 id 表**的一项
    # （记录 / 回放用），不是判族；产物族判据走产物行为表（fire_slash / thunder_slash 各占
    # 自己的一项），故有意 normal-only。
    (
        "src/sgs/skills/hero_sp3.py",
        "_MOSHI_TYPE_IDS",
        '"slash",',
    ): Rule(NORMAL, 1, "【默识】可记录牌名表的一项（牌名 id，不是判族）"),
    # ---- agents/heuristic.py：估值与藤甲建模 ----
    # bug-batch-2026q5 票 05：界【仁德】"视为使用一张基本牌"的选项 id 改成了**牌名 id**
    # ⇒ 这里出现裸的 `"slash"` 键。它只是分值表的键，不是判族（三项杀族各一行、同分）。
    (
        "src/sgs/agents/heuristic.py",
        "_OPTION_VALUES",
        '"slash": 2.0,',
    ): Rule(NORMAL, 1, "界【仁德】选项分值表的键（选项 id = 牌名 id）；判族在技能侧 is_slash，不在这里"),
    (
        "src/sgs/agents/heuristic.py",
        "_CARD_VALUES",
        '"slash": 3.0,',
    ): Rule(FAMILY, 1, "杀族兜底价：_card_value 对火 / 雷 / 转化杀读这一档（_is_slash_card）"),
    (
        "src/sgs/agents/heuristic.py",
        "_card_value",
        'return _CARD_VALUES["slash"]',
    ): Rule(FAMILY, 1, "族判据已知是【杀】后回落到族价，不逐牌名抄表"),
    (
        "src/sgs/agents/heuristic.py",
        "_damage_to",
        'if card.type == "slash":',
    ): Rule(NORMAL, 1, "藤甲只免疫**普通**杀（火杀 +1 / 雷杀照常）——有意 normal-only，与 _VINE_ARMOR_IMMUNE 同口径"),
    (
        "src/sgs/agents/heuristic.py",
        "_DECK_TABLE",
        '"slash": 30,',
    ): Rule(NORMAL, 3, "记牌的牌堆档位表按**牌名**逐项记数：'slash' 就是普通【杀】，火 / 雷各有自己的一行（三档各一处，不是判族站点）"),
    (
        "src/sgs/agents/heuristic.py",
        "_POOL_SLASH_TYPES",
        '_POOL_SLASH_TYPES = frozenset({"slash", "fire_slash", "thunder_slash"})',
    ): Rule(
        FAMILY,
        1,
        "C2（票 23）的未知牌期望把档位表的**牌名**折成族价：这一行就是族登记表"
        "（火 / 雷杀与普通杀同价），新加第五条【杀】时它与 _DECK_TABLE 的反查一起红",
    ),
    # xiuli-qiankun-1 票 02：孙茹【影箭】的产物 = **普通【杀】**（牌面逐字「普通【杀】」，
    # 纯虚拟牌无属性）⇒ 两处都有意 normal-only（与【明策】/【神速】同一口径）。
    (
        "src/sgs/skills/hero_xiuli.py",
        "yingjian_targets",
        'card = pure_virtual_card(state, "slash")',
    ): Rule(NORMAL, 1, "【影箭】的目标池判据 = 那张**普通**【杀】产物的合法性，有意 normal-only"),
    (
        "src/sgs/skills/hero_xiuli.py",
        "_yingjian_effect",
        'pure_virtual_card(host.state, "slash"),',
    ): Rule(NORMAL, 1, "【影箭】的产物：牌面写「普通【杀】」⇒ 纯虚拟普通杀，有意 normal-only"),

    # caochun-jie-wolong 票 01：曹纯【缮甲】的"视为使用一张**普通**【杀】"（牌面逐字
    # 「普通【杀】」，纯虚拟牌无属性）⇒ 两处都有意 normal-only（与【影箭】/【明策】同口径）。
    (
        "src/sgs/skills/active.py",
        "_shanjia_effect",
        'slash = pure_virtual_card(state, "slash")',
    ): Rule(NORMAL, 1, "【缮甲】的目标池判据 = 那张**普通**【杀】产物的合法性，有意 normal-only"),
    (
        "src/sgs/skills/active.py",
        "_shanjia_effect",
        'pure_virtual_card(state, "slash"),',
    ): Rule(NORMAL, 1, "【缮甲】的产物：牌面写「普通【杀】」⇒ 纯虚拟普通杀，有意 normal-only"),

    # sp8-luzhi 票 01：鲁芝【卫境】的"视为使用一张**普通**【杀】"（牌面逐字「普通【杀】」，
    # 纯虚拟牌无属性；被动窗口的产物牌名闸门另走 `satisfies_required`）⇒ 四处都有意
    # normal-only（与【影箭】/【缮甲】同口径）。
    (
        "src/sgs/skills/active.py",
        "_weijing_product",
        'slash = pure_virtual_card(state, "slash")',
    ): Rule(NORMAL, 1, "【卫境】的产物：牌面写「普通【杀】」⇒ 纯虚拟普通杀，有意 normal-only"),
    (
        "src/sgs/skills/active.py",
        "_weijing_offers",
        'card = pure_virtual_card(state, "slash")',
    ): Rule(NORMAL, 1, "【卫境】主动档的次数 / 目标池判据 = 那张**普通**【杀】产物，有意 normal-only"),
    (
        "src/sgs/skills/active.py",
        "_weijing_slash_targets",
        'return check_targets(state, owner, pure_virtual_card(state, "slash"))',
    ): Rule(NORMAL, 1, "【卫境】主动档的目标池 = 那张**普通**【杀】产物的合法性，有意 normal-only"),
    (
        "src/sgs/skills/active.py",
        "_weijing_effect",
        'pure_virtual_card(host.state, "slash"),',
    ): Rule(NORMAL, 1, "【卫境】主动档的产物：纯虚拟普通【杀】⇒ 有意 normal-only"),

    (
        "src/sgs/agents/heuristic.py",
        "_pool_card_value",
        'return _CARD_VALUES["slash"]',
    ): Rule(FAMILY, 1, "档位表牌名经族登记判定是【杀】后回落到族价（与 _card_value 同一口径）"),
    # ---- agents/identity.py：行为推断的敌意牌型闭集 ----
    (
        "src/sgs/agents/identity.py",
        "HARMFUL_CARD_TYPES",
        '"slash",',
    ): Rule(
        FAMILY,
        1,
        "ai-view 票 07 的敌意牌型闭集：普通 / 火 / 雷杀与转化、虚拟产物按 card.type 同权"
        "（与 heuristic._NULLIFY_HARMFUL_TRICKS ∪ is_slash 同一份真源，"
        "tests/test_identity_belief.py 双向核）",
    ),
    # ---- effects/actions.py：响应候选的语境分派 ----
    # 票 03 起那一行改成按 `SLASH_FAMILY_KEY` 选 `CandidateScope`（不再有 "slash" 字面量，
    # 故本清单里没有对应站点）：请求牌名仍是**族请求**，成员判定仍在下游 `satisfies_required`。
    # ---- effects/behaviors.py：杀族计数键与行为表 ----
    (
        "src/sgs/effects/behaviors.py",
        "SLASH_FAMILY_KEY",
        'SLASH_FAMILY_KEY = "slash"',
    ): Rule(FAMILY, 1, "杀族共享计数键的**定义处**；is_slash 只读这个键"),
    (
        "src/sgs/effects/behaviors.py",
        "CARD_BEHAVIORS",
        '"slash": CardBehavior(',
    ): Rule(FAMILY, 1, "普通杀的行为条目：同一块的 count_key='slash' 使它加入家族（族登记处）"),
    (
        "src/sgs/effects/behaviors.py",
        "CARD_BEHAVIORS",
        'card_type_id="slash",',
    ): Rule(FAMILY, 1, "普通杀条目的牌型 id；族归属由同一块的 count_key 声明，不是靠这个 id 认族"),
    (
        "src/sgs/effects/behaviors.py",
        "_slash_variant",
        'rated=1, extra=0, counts=True, ignore_distance=False, count_key="slash"',
    ): Rule(FAMILY, 1, "火 / 雷杀条目声明同一计数键 ⇒ 与普通杀共享使用次数（家族成员）"),
    (
        "src/sgs/effects/behaviors.py",
        "CARD_BEHAVIORS",
        'rated=1, extra=0, counts=True, ignore_distance=False, count_key="slash"',
    ): Rule(FAMILY, 1, "普通杀条目的计数键声明（与 _slash_variant 同一个键）"),
    # ---- effects/ops.py：响应请求（成员判定走 satisfies_required）----
    (
        "src/sgs/effects/ops.py",
        "resolve_duel",
        'required="slash",',
    ): Rule(
        FAMILY,
        1,
        "决斗的响应请求是杀族请求；ask_respond 的候选成员判定走 satisfies_required。"
        "票 05 的预筛口与真询问共用**同一份** `RespondContext`（`Engine.respond_context`）"
        "⇒ 这个字面量在源码里只出现一次（票 13 的评审 R2 把重复的参数表收成一个对象）",
    ),
    # 借刀的两处请求（offers 预检 / 真询问）票 03 起读 `SLASH_FAMILY_KEY`（同一个线上取值，
    # 不再写字面量），故本清单里没有对应站点；提供者那条分支读同一份常量。
    (
        "src/sgs/effects/ops.py",
        "resolve_barbarian_invasion",
        'required="slash",',
    ): Rule(FAMILY, 1, "南蛮的响应请求是杀族请求；成员判定走 satisfies_required"),
    # ---- skills/catalog.py ----
    (
        "src/sgs/skills/catalog.py",
        "_VINE_ARMOR_IMMUNE_CARD_TYPES",
        '_VINE_ARMOR_IMMUNE_CARD_TYPES = frozenset({"slash", "barbarian_invasion", "arrow_barrage"})',
    ): Rule(NORMAL, 1, "藤甲只免疫普通杀（火 / 雷按属性另行结算）——有意 normal-only，方向与族判据相反"),
    (
        "src/sgs/skills/catalog.py",
        "_normal_slash",
        'return state.card(card_id).type == "slash"',
    ): Rule(NORMAL, 1, "朱雀羽扇的**触发条件**（实体牌侧）：只收普通杀，避免产物属性按来源递归漂移（题面点名的 normal-only）"),
    (
        "src/sgs/skills/catalog.py",
        "_fan_is_normal_slash",
        'return card.type == "slash"',
    ): Rule(NORMAL, 1, "朱雀羽扇的触发条件（虚拟 / 转化牌侧）：产物牌型必须是普通【杀】"),
    (
        "src/sgs/skills/catalog.py",
        "_SKILL_DEFS",
        'virtual_type_ids=("slash",),',
    ): Rule(NORMAL, 1, "丈八蛇矛的转化**产物**是普通杀牌型——有意产出普通 target_type_id"),
    (
        "src/sgs/skills/catalog.py",
        "_green_dragon_plan",
        'provide_face(state, instance.owner, "slash", (Zone.HAND,))[0]',
    ): Rule(FAMILY, 1, "provide_face 用 satisfies_required 筛面 ⇒ 05b-fix 后含火 / 雷 / 转化杀"),
    (
        "src/sgs/skills/catalog.py",
        "_serpent_spear_candidate",
        'target_type_id="slash",',
    ): Rule(NORMAL, 1, "转化候选的**产物**是普通杀牌型（与虚拟 id 段一致），源两张手牌不按族筛"),
    (
        "src/sgs/skills/catalog.py",
        "GREEN_DRAGON_FLOW",
        'type_id="slash",',
    ): Rule(FAMILY, 1, "PickProvide 的面同样经 satisfies_required 过滤（与 _green_dragon_plan 同源）"),
    # ---- skills/phase_body.py：夏侯渊【神速】的虚拟【杀】（feng-xiahouyuan 票 01）----
    (
        "src/sgs/skills/phase_body.py",
        "_shensu_use_slash",
        'card = pure_virtual_card(host.state, "slash")',
    ): Rule(NORMAL, 1, "【神速】每选一项视为使用一张**普通**【杀】——这是**产物**牌型（牌面逐字），有意 normal-only；族判据走产物行为表，不在这里判"),
    # ---- skills/phase_body.py：界夏侯渊移动版【神速】的虚拟【杀】（jie-feng-batch2 票 01）----
    (
        "src/sgs/skills/phase_body.py",
        "_jie_shensu_use_slash",
        'card = pure_virtual_card(host.state, "slash")',
    ): Rule(NORMAL, 1, "界【神速】每勾一项视为使用一张**普通**【杀】——同上，产物牌型 normal-only；族判据走产物行为表"),
    # ---- skills/heroes.py：转化产物 ----
    # ---- mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】③ / 激将 ----
    # ③ 的名字闭集是**数据**（三个杀族牌名各是一个可选产物名），判族不在这里：
    # "这个窗口要不要【杀】"由窗口的 `required` 给，"产物是不是杀族"由产物行为表判。
    (
        "src/sgs/skills/active.py",
        "_RENDE_MOU_SLASH_NAMES",
        '_RENDE_MOU_SLASH_NAMES: tuple[str, ...] = ("slash", "thunder_slash", "fire_slash")',
    ): Rule(NORMAL, 1, "③ 提供者的**牌名闭集**（让玩家挑普通 / 雷 / 火），不是判族"),
    (
        "src/sgs/skills/active.py",
        "_rende_mou_response_names",
        'if required == "slash" or required in _RENDE_MOU_SLASH_NAMES:',
    ): Rule(NORMAL, 1, "窗口的 `required` 是**窗口事实**（要【杀】族时窗口自己给 `slash`）；这里只决定「哪些名字给玩家挑」，产物族判据走 `pure_virtual_card` 的行为表"),
    # mou-gong-neng-zhangliao-guanyu 票 04：谋关羽【武圣】① 的**产物闭集**（一张手牌当
    # "任意一种【杀】"⇒ 普通 / 火 / 雷三选一）。与【仁德】③ 同一姿态：这是"让玩家挑哪个
    # 产物名"的清单，判族（这张牌是不是杀族）走产物行为表，不在这里判。
    (
        "src/sgs/skills/hero_mou_gong_neng.py",
        "_WUSHENG_PRODUCTS",
        '_WUSHENG_PRODUCTS: tuple[str, ...] = ("slash", "fire_slash", "thunder_slash")',
    ): Rule(NORMAL, 1, "【武圣】① 的产物名字闭集（三选一），不是判族；产物族判据走 `CANDIDATES` / 产物行为表"),
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【翊赞】的**产物名字闭集**（六种基本牌名）
    # 与产物 → 语境映射。两处都是"让玩家挑哪个基本牌名 / 哪个窗口收哪种产物"，不是判族：
    # 产物族判据（这张牌当不当得了窗口要的【杀】）走 `virtual_candidates` 的
    # `satisfies_required` / 产物行为表，`virtual.py` 里只有那一处。
    (
        "src/sgs/skills/hero_sp12.py",
        "_YIZAN_BASIC_TYPES",
        '"slash",',
    ): Rule(NORMAL, 1, "【翊赞】的产物名字闭集（六种基本牌名之一），不是判族；族判据走 `virtual_candidates` 的 `satisfies_required`"),
    (
        "src/sgs/skills/hero_sp12.py",
        "_YIZAN_PRODUCT_SCOPES",
        '"slash": (CandidateScope.PLAY, CandidateScope.RESPOND),',
    ): Rule(NORMAL, 1, "【翊赞】的产物 → 语境表（普通【杀】在哪几扇窗口产出），不是判族；窗口的 `required` 由窗口自己给，族判据走 `satisfies_required`"),
    # 【激将】选项 1 的产物：牌面写「视为对其使用一张【杀】」⇒ 纯虚拟**普通**【杀】
    # （无属性），有意 normal-only。
    (
        "src/sgs/skills/hero_mou_gong_zhi.py",
        "_jijiang_mou_end",
        'pure_virtual_card(state, "slash"),',
    ): Rule(NORMAL, 1, "【激将】的产物 = 纯虚拟普通【杀】（牌面无火 / 雷），有意 normal-only"),

    # ---- skills/active.py：界刘备【仁德】的"视为使用一张基本牌"（M6 票 16 / q5 票 05）----
    # bug-batch-2026q5 票 05：候选从牌堆现算（`card_category is BASIC`），那张"普通杀牌型"
    # 的选项 id 已不是手写表项——三个杀族牌名各自是一个选项（普通 / 火 / 雷）。
    (
        "src/sgs/skills/active.py",
        "_jie_rende_basic_options.rank",
        'return (0, "" if type_id == "slash" else type_id)',
    ): Rule(NORMAL, 1, "只是**显示序**：普通【杀】排在同族最前，火 / 雷按牌名序跟后面；判族本身在下面那处 is_slash"),
    # mou-gong-tong 票 01：谋刘赪【莺舞】① 的**产物**牌名（`pure_virtual_card(state, "slash")`）。
    (
        "src/sgs/skills/hero_mou_gong.py",
        "SLASH",
        'SLASH = "slash"',
    ): Rule(NORMAL, 1, "【莺舞】① 视为使用一张**普通**【杀】——这是**产物**牌名（牌面逐字「一张无次数限制的【杀】」），有意 normal-only；族判据走产物行为表（is_slash），不在这里判"),
    (
        "src/sgs/skills/active.py",
        "LUANWU_RESPONSE_CARD",
        'LUANWU_RESPONSE_CARD = "slash"',
    ): Rule(
        FAMILY,
        1,
        "贾诩移动版【乱武】（lin-batch2 票 03）的窗口**请求牌名**是【杀】族（与 "
        "SLASH_FAMILY_KEY 同值；本模块不许深层导入 sgs.effects.behaviors 而公开面未导出该键）"
        "——成员判定走 satisfies_required，转化 / 提供者产物同窗",
    ),
    # ---- skills/heroes.py：转化产物 ----
    (
        "src/sgs/skills/heroes.py",
        "CONVERSION_SKILLS",
        'target_type_id="slash",',
    ): Rule(
        NORMAL,
        4,
        "武圣（标准 / 界）/ 龙胆 / 神关羽【武神】的转化**产物**是普通杀牌型；源谓词才用 is_slash（方向相反）",
    ),
    # ---- skills/lord_request.py ----
    (
        "src/sgs/skills/lord_request.py",
        "JIJIANG",
        'required="slash",',
    ): Rule(FAMILY, 1, "激将的请求牌名是杀族；候选 / 响应成员判定走 satisfies_required"),
    (
        "src/sgs/skills/lord_request.py",
        "_lord_request_definition",
        'requirement = {"dodge": f"打出【{card}】", "slash": f"使用或打出【{card}】"}[',
    ): Rule(FAMILY, 1, "按 required 取文案（请求牌名，不筛牌面；护驾 / 激将各一档）"),
    (
        "src/sgs/skills/lord_request.py",
        "_LORD_REQUEST_CARD_NAMES",
        '_LORD_REQUEST_CARD_NAMES: dict[str, str] = {"slash": "杀", "dodge": "闪"}',
    ): Rule(
        FAMILY,
        1,
        "``required``（请求牌名）→ 牌面显示名：只取文案，不筛牌面；判族在下游 "
        "satisfies_required（评审 P2-e 把写死的【杀】改成由声明派生）",
    ),
    # ---- skills/lord_request.py：【激将】的「出牌阶段主动使用【杀】」侧（票 20）----
    (
        "src/sgs/skills/lord_request.py",
        "_JIJIANG_CARD",
        '_JIJIANG_CARD = "slash"',
    ): Rule(
        NORMAL,
        1,
        "【激将】代打的**产物**是一张普通【杀】（无属性 / 无花色点数）——只用来读使用规则"
        "（check_usable / 目标池），有意 normal-only；族判据在下游行为表的 count_key"
        "（评审 P2-a / P2-e 把字面量收进这个常量，产物与目标池都读它）",
    ),
    (
        "src/sgs/skills/lord_request.py",
        "_jijiang_slash_unlock_condition",
        'return card is not None and satisfies_required(card, "slash")',
    ): Rule(
        FAMILY, 1, "机械锁的**解锁事件**按族判：持有者使用 / 打出的火【杀】/ 雷【杀】/ 转化"
        "【杀】与普通【杀】一样解锁（satisfies_required，与界【激将】② 同一判据）",
    ),
    (
        "src/sgs/skills/lord_request.py",
        "_jijiang_use_effect",
        'required="slash",',
    ): Rule(
        FAMILY,
        1,
        "使用侧的求助窗口**请求牌名**是【杀】族（与 ``JIJIANG.required`` 同值）——"
        "成员判定走 satisfies_required，转化 / 提供者产物同窗",
    ),
    # ---- skills/lord_request.py：界【激将】①②（M6 票 16）----
    (
        "src/sgs/skills/lord_request.py",
        "JIE_JIJIANG_LORD",
        'required="slash",',
    ): Rule(FAMILY, 1, "界【激将】①的请求牌名是杀族；候选 / 响应成员判定走 satisfies_required"),
    (
        "src/sgs/skills/lord_request.py",
        "JIE_JIJIANG_ECHO",
        'card_type="slash",',
    ): Rule(FAMILY, 1, "界【激将】②的牌面判据走 satisfies_required（火 / 雷 / 转化杀同族）"),
    (
        "src/sgs/skills/lord_request.py",
        "_lord_echo_requirement",
        '"slash": f"当你需要使用或打出【{card}】时，你可以令其他蜀势力角色依次选择是否打出一张【{card}】",',
    ): Rule(FAMILY, 1, "按 required 取 ① 的文案（请求牌名，不筛牌面）"),
    # ---- skills/response_window.py / target_pool.py：声明闭集 ----
    (
        "src/sgs/skills/response_window.py",
        "WUSHUANG",
        'card_types=("slash", "duel"),',
    ): Rule(FAMILY, 1, "声明闭集按 satisfies_required 逐项匹配（05b-fix：火 / 雷杀也求两张）"),
    (
        "src/sgs/skills/response_window.py",
        "ResponseCountSkill.response_count",
        'if "slash" in self.card_types and satisfies_required(ctx.card, "slash"):',
    ): Rule(
        FAMILY,
        2,
        "票 23 把牌名闭集拆成【杀】/【决斗】两条分支（两半改的是不同的一方）；"
        "这一行本身出现两个字面量（成员测试 + 判族实参），故计数为 2；"
        "【杀】这一支仍走 satisfies_required ⇒ 火 / 雷 / 转化杀同族",
    ),
    # lin-batch2 票 02：董卓移动版【肉林】（`RESPONSE_COUNT` 的第二个回调）——牌名闭集同样走
    # `satisfies_required` ⇒ 火【杀】/ 雷【杀】/ 转化【杀】一样要求两张【闪】（账本 L720）。
    (
        "src/sgs/skills/response_window.py",
        "_roulin_response_count",
        'if ctx.card is None or not satisfies_required(ctx.card, "slash"):',
    ): Rule(
        FAMILY,
        1,
        "【肉林】的牌名闭集按**家族**判（与【无双】同一处判据 satisfies_required）："
        "火 / 雷 / 转化【杀】同族，只差「另一侧是不是女性」这一条",
    ),
    (
        "src/sgs/skills/target_pool.py",
        "TARGET_POOL_SKILLS",
        'card_types=("slash", "duel"),',
    ): Rule(
        FAMILY,
        2,
        "空城（标准 / 界）的牌名闭集同样走 satisfies_required（火 / 雷杀也进不了目标池）",
    ),
    # ---- skills/awakening.py：界徐庶【诛害】（M6 票 06） ----
    (
        "src/sgs/skills/awakening.py",
        "ZHUHAI_FLOW",
        'card_types=("slash",),',
    ): Rule(FAMILY, 1, "【诛害】可用的【杀】按**家族**判（PickCards 的 card_types 走 satisfies_required：火 / 雷 / 转化杀同族）"),
    (
        "src/sgs/skills/awakening.py",
        "_zhuhai_illegal_cards",
        'if not satisfies_required(card, "slash"):',
    ): Rule(FAMILY, 1, "距离 / 次数闸门逐张判「是不是【杀】」同样按家族（火 / 雷 / 转化杀与普通杀同一条使用规则）"),
    (
        "src/sgs/skills/awakening.py",
        "_zhuhai_plan",
        'and satisfies_required(state.card(card_id), "slash")',
    ): Rule(FAMILY, 1, "available 判据与选择面同源（family-aware，避免「计划问、步骤却付不起」）"),
    # ---- skills/active.py：势赵云【武翊】（bingshi-jie 票 01）----
    (
        "src/sgs/skills/active.py",
        "_wuyi_name_of",
        'return "slash"',
    ): Rule(
        FAMILY,
        1,
        "武翊的 X 数的是**牌名**：属性【杀】并入【杀】（用户 2026-11-18 签 Q1 = A）——"
        "这一行就是族判据的出口（上游 `is_slash` 判族后再落到这里）",
    ),
    (
        "src/sgs/skills/active.py",
        "_wuyi_offers",
        'card = pure_virtual_card(state, "slash")',
    ): Rule(
        NORMAL,
        1,
        "① 的**产物**是普通【杀】牌型（牌面逐字「视为使用一张【杀】」）；合法目标的族判据"
        "在下游 `check_targets` / 行为表，不在这里判",
    ),
    (
        "src/sgs/skills/active.py",
        "_wuyi_slash_targets",
        'return check_targets(state, owner, pure_virtual_card(state, "slash"))',
    ): Rule(NORMAL, 1, "同一产物牌型：目标池 = 普通【杀】的常规规则（距离由 ③ 的修饰器决定要不要查）"),
    (
        "src/sgs/skills/active.py",
        "_wuyi_effect",
        'pure_virtual_card(host.state, "slash"),',
    ): Rule(NORMAL, 1, "提交点开出的也是同一张普通【杀】产物（normal-only 产物，非族判据）"),
    # ---- skills/virtual.py：虚拟牌命名空间与产物 ----
    (
        "src/sgs/skills/virtual.py",
        "_KIND_BY_TYPE",
        '"slash": VirtualKind.SLASH,',
    ): Rule(NORMAL, 1, "虚拟牌命名空间按**产物牌名**登记普通杀段，不是族判据（火杀另有 FIRE_SLASH 段）"),
    (
        "src/sgs/skills/virtual.py",
        "transformed_slash",
        'return transformed_card(state, sources, "slash")',
    ): Rule(NORMAL, 1, "丈八的**产物**是普通杀牌型（有意 normal-only 产物）"),
    # xing-ganning 票 03：星甘宁【射却】的两处 "slash" 都是**窗口请求牌名**（要【杀】**族**），
    # 判族走同一份 provide_face → satisfies_required（与【青龙】/【诛害】同一口径）⇒ family-aware。
    (
        "src/sgs/skills/hero_jiangxing.py",
        "SHECUE_FLOW",
        'type_id="slash",',
    ): Rule(FAMILY, 1, "【射却】的 PickProvide 请求名 = 【杀】**族**（provide_face 内按 satisfies_required 判族：火 / 雷 / 转化 / 虚拟杀都收）"),
    (
        "src/sgs/skills/hero_jiangxing.py",
        "_sheque_card_legal",
        'slots, _card_ids = provide_face(state, owner, "slash", (Zone.HAND,))',
    ): Rule(FAMILY, 1, "「提交复核」的成员维：同一个 provide_face 按 satisfies_required 判族"),
    (
        "src/sgs/skills/hero_jiangxing.py",
        "_sheque_legal_providers",
        'slots, _card_ids = provide_face(state, owner, "slash", (Zone.HAND,))',
    ): Rule(FAMILY, 1, "「付得起」遍历同一份 provide_face 的面：两条读同一条 family-aware 判据"),
    # ---- sp10-zhangyi 票 01：张翼【执义】的**基本牌名闭集**（选项 1 的牌名步）----
    (
        "src/sgs/skills/hero_sp10.py",
        "_ZHIYI_BASIC_TYPES",
        '"slash",',
    ): Rule(
        NORMAL,
        1,
        "牌名闭集里的普通【杀】一项（选项 1 要把「本回合用过杀」报成一个牌名）；"
        "判族不在这里——`_zhiyi_effect` 按 `is_slash(behavior_for(card))` 分叉目标步，"
        "火 / 雷【杀】走同一个杀族分支",
    ),
}


def test_every_slash_literal_in_the_source_tree_is_classified() -> None:
    """全树审计：未登记 / 计数不符 / 登记失效都红。"""
    problems = audit(scan_tree(), ALLOWLIST)
    assert not problems, (
        "【杀】家族站点与登记表不同步：\n"
        + "\n".join(f"  - {problem}" for problem in problems)
        + "\n\n新增站点时：先判断它是不是**家族判据**——是 ⇒ 改调 "
        "`is_slash` / `satisfies_required` 并登记为 family-aware；确实只认普通【杀】"
        "（源筛选 / 产物 / 免疫）⇒ 登记为 normal-only 并写一行理由。"
    )


# ---------------------------------------------------------------------------
# 合成探针：证明审计会咬
# ---------------------------------------------------------------------------

PROBE_SOURCE = '''\
"""模块 docstring 里的 "slash" 不算站点。"""


def probe(card):
    return card.type == "slash"
'''


def test_a_synthetic_unclassified_slash_site_is_reported() -> None:
    """探针①：未登记的 ``card.type == "slash"`` 必须被报出（且不是靠空转）。"""
    hits = scan_source(PROBE_SOURCE, "src/sgs/probe.py")
    assert sum(hits.values()) == 1, f"探针源码应恰好扫出 1 处：{hits}"
    problems = audit(hits, ALLOWLIST)
    assert problems, "未登记站点没有被报出——审计空转"
    assert any("未分类" in problem for problem in problems), problems

    # 反面自检：把同一站点登记进临时表后必须变绿（否则"红"可能只是格式错）。
    site = next(iter(hits))
    assert audit(hits, {site: Rule(FAMILY, 1, "探针：判族")}) == []


def test_a_second_slash_site_in_the_same_function_is_reported() -> None:
    """探针②：同一函数里**多一处**同片段不能靠"所属同名"蒙混——计数要变红。"""
    source = PROBE_SOURCE + '''\
def probe(card, other):
    return card.type == "slash"
'''
    hits = scan_source(source, "src/sgs/probe.py")
    site = next(iter(hits))
    assert hits[site] == 2
    problems = audit(hits, {site: Rule(FAMILY, 1, "探针：只登记一处")})
    assert any("站点数变了" in problem for problem in problems), problems


def test_the_allowlist_itself_does_not_drift_silently() -> None:
    """allowlist 里的站点必须仍逐字存在（防函数改名后清单变成死账）。"""
    hits = scan_tree()
    for site, rule in ALLOWLIST.items():
        assert site in hits, (
            f"登记条目在源码里找不到：{site}——函数改名 / 代码搬走时请同步 allowlist"
        )
        assert rule.reason.strip(), f"{site} 缺理由"
        assert rule.kind in (FAMILY, NORMAL)


# ---------------------------------------------------------------------------
# M5 两次族修复的**回归锚点**：这些站点必须按此分类存在
# ---------------------------------------------------------------------------

M5_FIX_ANCHORS: tuple[tuple[str, str, str], ...] = (
    # 05b（3c1a399）：青龙的"提供一张【杀】"面走 satisfies_required，含火 / 雷 / 转化杀。
    ("src/sgs/skills/catalog.py", "_green_dragon_plan", FAMILY),
    # 05b：青龙流程的 PickProvide 面与上面的判据同源。
    ("src/sgs/skills/catalog.py", "GREEN_DRAGON_FLOW", FAMILY),
    # 05b：无双 / 空城的牌名闭集逐项走 satisfies_required。
    ("src/sgs/skills/response_window.py", "WUSHUANG", FAMILY),
    ("src/sgs/skills/target_pool.py", "TARGET_POOL_SKILLS", FAMILY),
    # 05b：朱雀羽扇的**源筛选**有意只收普通【杀】（产物属性不递归漂移）。
    ("src/sgs/skills/catalog.py", "_normal_slash", NORMAL),
    # 票 09：询问式触发后，虚拟 / 转化牌侧同样只认普通【杀】。
    ("src/sgs/skills/catalog.py", "_fan_is_normal_slash", NORMAL),
    # 藤甲只免疫普通【杀】——有意 normal-only。
    ("src/sgs/skills/catalog.py", "_VINE_ARMOR_IMMUNE_CARD_TYPES", NORMAL),
    # 转化**产物**有意是普通【杀】牌型（武圣 / 龙胆 / 丈八 / 蛇矛）。
    ("src/sgs/skills/heroes.py", "CONVERSION_SKILLS", NORMAL),
    ("src/sgs/skills/catalog.py", "_serpent_spear_candidate", NORMAL),
    ("src/sgs/skills/catalog.py", "_SKILL_DEFS", NORMAL),
    ("src/sgs/skills/virtual.py", "transformed_slash", NORMAL),
)


def test_the_two_m5_slash_fixes_are_classified() -> None:
    """05b（3c1a399）与 bugfix（846eeeb）涉及的站点全部在册、分类正确。

    846eeeb 把雌雄双股剑的 ``card.type == "slash"`` 换成 ``is_slash(...)``——那处**不再含**
    字面量，故审计天然看不到；它的"家族化"由下面这条"普通杀比较只剩有意站点"的断言兜住。
    """
    for path, owner, expected in M5_FIX_ANCHORS:
        matching = [
            (site, rule)
            for site, rule in ALLOWLIST.items()
            if site[0] == path and site[1] == owner
        ]
        assert matching, f"M5 修复站点未登记：{path} :: {owner}"
        assert any(rule.kind == expected for _, rule in matching), (
            f"{path} :: {owner} 的分类应为 {expected}，实得 "
            f"{[rule.kind for _, rule in matching]}"
        )


def test_no_comparison_against_the_bare_slash_literal_remains_unclassified() -> None:
    """所有 ``<expr>.type == / != "slash"`` 的比较只剩两处**有意**的普通杀判据。

    05b 之后仍保留牌型相等比较的地方只有：朱雀羽扇的源筛选（``_normal_slash``）与
    AI 对藤甲的普通【杀】免疫建模（``_damage_to``）。其余任何新的 ``.type == "slash"``
    都应改用 ``is_slash``——这条断言把"审计只看字面量、不看比较形态"的缝补上。
    """
    hits = scan_tree()
    comparisons = {
        (site, count)
        for site, count in hits.items()
        if ".type ==" in site[2] or ".type !=" in site[2]
    }
    assert comparisons, "全树扫不到任何牌型比较——扫描器失效"
    owners = {site[1] for site, _ in comparisons}
    assert owners == {"_normal_slash", "_fan_is_normal_slash", "_damage_to"}, (
        "牌型相等比较只许出现在朱雀羽扇的源筛选与藤甲免疫建模里，实得："
        f"{sorted(owners)}"
    )


def test_the_jie_rende_target_branch_is_family_aware() -> None:
    """票 05（bug-batch-2026q5）：界【仁德】"视为使用一张基本牌"的目标分叉必须按**杀族**判。

    候选从牌堆现算之后，火【杀】/ 雷【杀】也进那一问；旧的 ``if type_id == "slash":``
    会让它们落到"对自己"的分支（**打自己**）。这一处**不含** ``"slash"`` 字面量，故审计
    本身看不见它——用源码文本把"换成了族判据"钉住（与 846eeeb 的"不再含字面量 ⇒ 审计天然
    看不到"同一处理）。
    """
    source = (REPO_ROOT / "src" / "sgs" / "skills" / "active.py").read_text(encoding="utf-8")
    start = source.index("def _jie_rende_effect(")
    body = source[start : source.index("\nJIE_RENDE_FLOW = SkillFlow(", start)]
    assert "if is_slash(behavior_for(card)):" in body, "目标分叉要走 is_slash（杀族）"
    assert 'if type_id == "slash":' not in body, "旧的字面量判据必须已经换掉"


def test_the_bange_damage_branch_is_family_aware() -> None:
    """shan-caiwenji 票 03：蔡文姬【悲歌】"受到【杀】造成的伤害后"必须按**杀族**判。

    火【杀】/ 雷【杀】/ 转化与虚拟【杀】都算「【杀】造成的伤害」；写成牌名相等会把它们
    漏掉（正是 M5 那两次修过的错型）。这一处用的是 ``is_slash(behavior_for(card))``、
    **不含** ``"slash"`` 字面量，故本文件的全树审计看不见它 ⇒ 与【仁德】那条同一处理：
    用源码文本把"判的是族、不是一个牌名"钉住。

    行为面的"该拦 / 不该拦"各一条住 `tests/test_hero_shan.py`
    （`test_bange_triggers_once_per_damage_event_and_only_for_slash_damage`：普通【杀】的
    伤害触发、【决斗】的伤害不触发）。
    """
    source = (REPO_ROOT / "src" / "sgs" / "skills" / "hero_shan.py").read_text(
        encoding="utf-8"
    )
    start = source.index("def _bange_condition(")
    body = source[start : source.index("\n\n\n", start)]
    assert "is_slash(behavior_for(card))" in body, "牌族判据要走 is_slash（杀族）"
    assert '== "slash"' not in body, "牌名字面量的判据不许回来"

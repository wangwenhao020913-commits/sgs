"""前端静态清单（U1-00）：页面与烟测共用 `index.html` 的脚本顺序。

U1-00 把单文件 `tools/sgs_web/static/app.js` 拆成一组按职责命名、按顺序加载的普通脚本。
**唯一清单**是 `index.html` 里的 `<script src>` 顺序：

- 页面按它逐个加载（不引入 npm / 打包 / ES module 加载器）；
- `tests/support/ui_smoke.mjs` 按它逐份加载（同一份清单，脚本边界与浏览器一致）；
- `tests/test_web.sh` 按它取静态资源，并逐份 `node --check`。

本文件钉两件**跨文件契约**：

1. **清单契约**（存在、完整、无 `app.js`、每份都 strict）；
2. **身份配比的显示副本**：`table.js` 的 `IDENTITY_RATIOS` 必须与
   `src/sgs/data/identities.py:IDENTITY_ROSTERS` 一致（前端没有构建步骤，
   显示表只能复制一份；漂移由本测试拦住）。

不钉 DOM 行为——行为归 `tests/support/ui_smoke.mjs`（真脚本 + 真服务端响应）。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "tools" / "sgs_web" / "static"
INDEX_HTML = STATIC_DIR / "index.html"

# `"use strict";` 必须出现在文件**第一条语句**的位置：前面只允许空白与注释。
_LEADING_COMMENT = re.compile(r"\A(?:\s|/\*.*?\*/|//[^\n]*\n)*", re.S)


class _ScriptCollector(HTMLParser):
    """按出现顺序收集 `<script src="…">`（行内脚本没有 src，不在此列）。"""

    def __init__(self) -> None:
        super().__init__()
        self.srcs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "script":
            return
        src = dict(attrs).get("src")
        if src:
            self.srcs.append(src)


def _script_srcs() -> list[str]:
    collector = _ScriptCollector()
    collector.feed(INDEX_HTML.read_text(encoding="utf-8"))
    collector.close()
    return collector.srcs


def test_index_html_lists_the_split_scripts() -> None:
    """页面引用的是**多份**同目录普通脚本，而不是单文件 `app.js`。

    顺序由 `ui_smoke.mjs` 按这份清单拼接来真正走一遍；这里只钉清单本身的形状。
    """
    srcs = _script_srcs()
    assert len(srcs) >= 2, f"应拆成多份脚本，实际清单：{srcs}"
    assert "app.js" not in srcs, "拆分后不得再加载 app.js（唯一清单里不应出现旧单文件）"
    assert len(srcs) == len(set(srcs)), f"同一份脚本被重复加载：{srcs}"
    assert srcs[-1] == "main.js", f"启动脚本 main.js 必须最后加载（wire() 在它末尾）：{srcs}"
    for src in srcs:
        assert "/" not in src and "\\" not in src, f"脚本应是与 index.html 同目录的相对名：{src}"
        assert src.endswith(".js"), f"清单里混进了非 JS 资源：{src}"


def test_every_static_script_is_listed_and_present() -> None:
    """静态目录里的每份脚本都在清单里；清单里的每份脚本都真实存在（无孤儿、无缺件）。"""
    listed = set(_script_srcs())
    on_disk = {path.name for path in STATIC_DIR.glob("*.js")}
    assert listed == on_disk, (
        "index.html 的脚本清单与 static/*.js 不一致："
        f"清单缺 {sorted(on_disk - listed)}；文件缺 {sorted(listed - on_disk)}"
    )
    assert not (STATIC_DIR / "app.js").exists(), "旧的单文件 app.js 应已删除，不留转发壳"


def test_every_script_is_a_classic_strict_script() -> None:
    """每份脚本都能单独按普通脚本运行：首条语句是 `"use strict";`，且没有 ESM 语法。"""
    for name in _script_srcs():
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        body = _LEADING_COMMENT.sub("", text, count=1)
        assert body.startswith('"use strict";'), f"{name} 的首条语句必须是 \"use strict\";（保持拆分前的严格模式）"
        assert not re.search(r"^\s*(?:import|export)\b", text, re.M), (
            f"{name} 使用了 ES module 语法；U1-00 只允许按顺序加载的普通脚本"
        )


_RATIO_BLOCK = re.compile(r"const IDENTITY_RATIOS = \{(?P<body>.*?)\n\};", re.S)
_RATIO_LINE = re.compile(
    r"^\s*(?P<count>\d+):\s*\[\s*(?P<lord>\d+),\s*(?P<loyalist>\d+),"
    r"\s*(?P<rebel>\d+),\s*(?P<renegade>\d+)\s*\],\s*$",
    re.M,
)


def test_identity_ratio_display_copy_matches_the_engine_rosters() -> None:
    """`table.js` 的公开配比表是**显示副本**，但不得与引擎真源漂移。

    前端没有构建步骤（U1-00：普通脚本顺序加载），顶栏的公开身份配比只能在 JS 里
    再写一份；这里把那份字面量解析出来，与 `src/sgs/data/identities.py` 的
    :data:`IDENTITY_ROSTERS` 逐人数比对。改配比时两边必须同批改。
    """
    from sgs.data.identities import IDENTITY_ROSTERS, Identity

    text = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    block = _RATIO_BLOCK.search(text)
    assert block is not None, "table.js 里找不到 `const IDENTITY_RATIOS = { ... };`"
    display = {
        int(match.group("count")): [
            int(match.group("lord")),
            int(match.group("loyalist")),
            int(match.group("rebel")),
            int(match.group("renegade")),
        ]
        for match in _RATIO_LINE.finditer(block.group("body"))
    }
    order = (Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE)
    expected = {
        count: [sum(1 for identity in roster if identity is label) for label in order]
        for count, roster in IDENTITY_ROSTERS.items()
    }
    assert display == expected, (
        "table.js:IDENTITY_RATIOS 与 identities.py:IDENTITY_ROSTERS 漂移："
        f"界面 {display} / 引擎 {expected}"
    )


# ---------------------------------------------------------------------------
# U3-01：舞台三组的**设计单位**（spec D3 / D4；票 01 的验收把 CSS 算式钉在这里）
# ---------------------------------------------------------------------------

_CSS_TEXT = (STATIC_DIR / "style.css").read_text(encoding="utf-8")


def _css_rule(selector: str) -> str:
    """取一条 CSS 规则的正文（选择器按字面量匹配；找不到即失败）。"""
    match = re.search(rf"{re.escape(selector)}\s*\{{(?P<body>[^}}]*)\}}", _CSS_TEXT)
    assert match is not None, f"style.css 里找不到规则 {selector}"
    return match.group("body")


def _css_rules() -> list[tuple[str, str]]:
    """按出现顺序取**全部**规则（先剥注释；选择器原样，含逗号分组）。"""
    text = re.sub(r"/\*.*?\*/", "", _CSS_TEXT, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text)]


_STAGE_CARD_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* bug-batch 票 01 §要做什么 4：**舞台卡画不画牌面标签**（R11）。
 *
 * 只起一个够 `cardFaceNode` 用的最小 DOM 垫片（牌面是纯节点树：createElement /
 * className / classList / setAttribute / appendChild），脚本从 `static/` 读**真文件**，
 * 按 `index.html` 的同一份顺序加载 `core.js` → `card-view.js` → `table.js`。
 */
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    style: {},
    attrs: {},
    children: [],
    classList: {
      add(...names) {
        for (const name of names) {
          if (!el.classList.contains(name)) el.className = `${el.className} ${name}`.trim();
        }
      },
      remove(...names) {
        el.className = el.className.split(/\s+/)
          .filter((name) => name && !names.includes(name)).join(" ");
      },
      contains(name) { return String(el.className || "").split(/\s+/).includes(name); },
      toggle(name, on) {
        if (on) el.classList.add(name);
        else el.classList.remove(name);
      },
    },
    appendChild(child) { el.children.push(child); child.parentNode = el; return child; },
    removeChild(child) { el.children = el.children.filter((item) => item !== child); },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute(name) { return el.attrs[name]; },
    removeAttribute(name) { delete el.attrs[name]; },
    addEventListener() {},
    removeEventListener() {},
  };
  return el;
}

const context = vm.createContext({
  console,
  document: {
    getElementById: () => null,
    createElement: makeEl,
    documentElement: { setAttribute() {} },
  },
  location: { search: "" },
});
context.globalThis = context;
context.window = context;
for (const name of ["core.js", "card-view.js", "table.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}

/* 服务端**已下发**的定乱牌（`serve.py` 的 `card.tags`：`{skill_id, label}`）进展示组。 */
const card = {
  card_id: 950,
  type: "indulgence",
  name: "乐不思蜀",
  display_name: "乐不思蜀",
  kind: "normal",
  attribute: "普通",
  description: "【乐不思蜀】的全文描述",
  tags: [{ skill_id: "hero.feng_yujin.dingluan", label: "定乱" }],
};
const item = {
  ...card,
  stage: { lane: "showcase", frameId: 0, enteredAt: 1, fadeAt: null, batch: 1 },
};
const node = vm.runInContext(
  `(() => {
     globalThis.__item = ${JSON.stringify(item)};
     return stageCardNode(__item, () => "周瑜");
   })()`,
  context,
  { filename: "stage_card_probe.js" },
);
const walk = (root, out = []) => {
  for (const child of root.children || []) {
    out.push(child);
    walk(child, out);
  }
  return out;
};
const nodes = walk(node);
process.stdout.write(JSON.stringify({
  className: String(node.className || ""),
  tagBoxes: nodes.filter((child) => child.classList.contains("card-tags")).length,
  chips: nodes.filter((child) => child.classList.contains("card-tag"))
    .map((child) => child.textContent),
  chipSkillIds: nodes.filter((child) => child.classList.contains("card-tag"))
    .map((child) => child.getAttribute("data-skill-id")),
  bottomLine: (nodes.find((child) => child.classList.contains("ctype")) || {}).textContent,
  hasZoneLabel: nodes.some((child) => child.getAttribute("data-zone-label") !== undefined),
}));
"""


def _stage_card_probe() -> dict:
    """跑真 `core.js` + `card-view.js` + `table.js` 画一张带 `card.tags` 的舞台卡。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "stage_card_probe.mjs"
        probe.write_text(_STAGE_CARD_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"舞台卡探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_stage_card_draws_its_tags() -> None:
    """舞台卡也要画服务端下发的 ``card.tags`` chip（bug-batch 票 01 §要做什么 4 / R11）。

    报障：服务端早就给 ``card["tags"]``（``serve.py``），断点在渲染——``table.js`` 的
    ``stageCardNode`` 硬编码 ``tags: false`` ⇒ 定乱牌在**展示组**上看不见「定乱」。
    修法只去掉这一格：``bottomLine: ""`` 的既有口径保留，也**不**恢复"手牌可用性"那类角标
    （标签只来自服务端，前端不按技能名 / 牌名做分支）。

    行为断言走真脚本（真 ``cardFaceNode`` 打出的节点树），不是对源码做 grep。
    """
    shown = _stage_card_probe()
    assert shown["tagBoxes"] == 1, f"舞台卡要画出牌面标签块：{shown}"
    assert shown["chips"] == ["定乱"], f"定乱牌在展示组上要有「定乱」chip：{shown}"
    assert shown["chipSkillIds"] == ["hero.feng_yujin.dingluan"], (
        f"chip 的 data-skill-id 取服务端 tags：{shown}"
    )
    assert "stage-card" in str(shown["className"]).split(), (
        f"这条仍是舞台卡（类名不变）：{shown}"
    )
    assert shown["bottomLine"] == "", (
        f"底行仍不画（手牌信息不上舞台）：{shown}"
    )
    assert shown["hasZoneLabel"] is False, f"来源区已退役，不该有 data-zone-label：{shown}"


def test_the_stage_chrome_stays_in_dom_but_is_hidden() -> None:
    """2026-11-30：舞台只留牌面。「当前动作」层 / 分隔线 / 「舞台」小标题 / 张数行都还在 DOM 里
    （`resetAskSurface`、回放页与烟测都按 id / 类名读），但一条 CSS 规则把它们全部藏掉。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert re.search(r'class="stage-title">\s*舞台\s*<', html), "舞台小标题节点仍要在（稳定读取口）"
    hidden = [rule for rule in _css_rules() if "#t-action-layer" in rule[0]]
    assert hidden, "找不到隐藏舞台题外行的规则"
    selectors, body = hidden[0]
    assert re.search(r"display:\s*none", body), body
    for selector in (".stage-divider", ".stage-title", ".context"):
        assert selector in selectors, f"舞台题外行必须一起隐藏（{selector}）"


# ---------------------------------------------------------------------------
# U3-03：使用牌目标线 / 行动者高亮 / 体力闪（spec D8.1 / D13；票 03 的验收把
# CSS 设计单位与层级钉在这里）
# ---------------------------------------------------------------------------

_EFFECTS_JS = STATIC_DIR / "effects.js"
# damage-fx 票 09：伤害排播（队列 / 排播闸门 / 座位几何 / 画布生命周期）从 `effects.js`
# 搬进这份脚本；`effects.js` 只剩动效层（目标线 / 高亮 / 体力闪 / 技能名 / 白光）。
_DAMAGE_FX_JS = STATIC_DIR / "damage-fx.js"


# ---------------------------------------------------------------------------
# U3-04：技能名飘字 / 白光（spec D9；票 04 的 CSS 设计单位钉在这里）
#
# 目标线复用 U3-03 的线层与 `drawTargetLines`，这里只钉新增的两件演出：
# 飘字（16 设计单位字、2s 上浮 20、同块 2s 内叠加 14）与白光（0.6s、粗 8 / 细 3、
# 间隔 0.12s、左上 → 右下、裁在武将块内）。
# ---------------------------------------------------------------------------

_KEYFRAMES_RE = re.compile(r"@keyframes\s+(?P<name>[\w-]+)\s*\{(?P<body>.*?)\n\}", re.S)


def _keyframes(name: str) -> str:
    """取一段 `@keyframes` 的完整正文（`_css_rule` 的 `[^}]*` 进不了嵌套块）。"""
    for match in _KEYFRAMES_RE.finditer(_CSS_TEXT):
        if match.group("name") == name:
            return match.group("body")
    raise AssertionError(f"style.css 里找不到 @keyframes {name}")


# ---------------------------------------------------------------------------
# U3-07 实机验收缺陷（CODING_STANDARDS.md §6 的机械那一半）：真 DOM 的
# `element.children` 是 **HTMLCollection**——只有 `length` / `item()` / 索引，
# **没有** `find` / `filter` / `map` / `forEach` / `some` / `every` / `reduce`。
#
# 舞台卡更新曾写成 `(node.children || []).find(...)`：真浏览器里每次更新都抛
# `TypeError`、舞台与表体重绘中断；烟测垫片的 `children` 是数组，故常规门禁没抓到。
# 这里扫产品脚本里的**直接调用点**（注释不算行为；`Array.from(...)` / 展开 / 下标 /
# `.length` 都是允许的写法）。**真实浏览器验收仍是这类缺陷的最终裁判**，本检查只是
# 把"同一个错型再写回来"变成机械红。
# ---------------------------------------------------------------------------

_CHILDREN_ARRAY_METHOD_RE = re.compile(
    r"\.children\s*(?:\|\|\s*\[\s*\]\s*\))?\s*\.\s*"
    r"(?P<method>find|filter|map|forEach|some|every|reduce)\b"
)

# 允许的写法：方法调用的接收者是 `Array.from(...)` 的结果，不是 `children` 本身。
# 只挖这一种精确形状——`Array.from(node.children.find(...))` 这种嵌套违规仍会被抓到。
_ALLOWED_ARRAY_FROM_CHILDREN_RE = re.compile(
    r"Array\.from\(\s*[\w.$]+\.children\s*(?:\|\|\s*\[\s*\]\s*)?\)\s*\.\s*\w+"
)


def _strip_js_comments(source: str) -> str:
    """去掉 `//` 与 `/* … */` 注释，字符串 / 模板串原样保留。

    注释里的旧写法是历史说明，不是调用点；字符串里的 `http://` 也不是注释起点。
    产品脚本里没有含 `//` 或 `/*` 的正则字面量，故扫描器不区分正则字面量。
    注释按原换行数换行，报错行号仍指向原文。
    """
    out: list[str] = []
    index = 0
    quote: str | None = None
    while index < len(source):
        char = source[index]
        if quote is not None:
            out.append(char)
            if char == "\\" and index + 1 < len(source):
                out.append(source[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "\"'`":
            quote = char
            out.append(char)
            index += 1
            continue
        if source.startswith("//", index):
            newline = source.find("\n", index)
            if newline < 0:
                break
            out.append("\n")
            index = newline + 1
            continue
        if source.startswith("/*", index):
            end = source.find("*/", index + 2)
            if end < 0:
                break
            out.extend("\n" * source.count("\n", index, end + 2))
            index = end + 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _children_array_method_hits(source: str) -> list[str]:
    """`element.children` 上直接调数组方法的每一处（`行 N: 片段`）。"""
    allowed = _ALLOWED_ARRAY_FROM_CHILDREN_RE.sub("", _strip_js_comments(source))
    return [
        f"行 {allowed.count(chr(10), 0, match.start()) + 1}: {match.group(0).strip()}"
        for match in _CHILDREN_ARRAY_METHOD_RE.finditer(allowed)
    ]


def test_product_scripts_never_call_array_methods_on_children() -> None:
    """产品 `static/*.js` 不得在 `element.children` 上直接调数组方法。

    真 DOM 的 `children` 是 HTMLCollection（活集合），数组方法只存在于真数组上；
    需要遍历 / 查找时先 `Array.from(...)` 或展开。旧写法在真浏览器里抛
    `TypeError: … .find is not a function`，烟测垫片（children 是数组）看不见。
    """
    offenders: list[str] = []
    for path in sorted(STATIC_DIR.glob("*.js")):
        for hit in _children_array_method_hits(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.name}:{hit}")
    assert not offenders, (
        "`element.children` 是 HTMLCollection（只有 length / item / 索引），没有数组方法；"
        "请先 `Array.from(...)` / 展开成数组再调用：\n" + "\n".join(offenders)
    )


def test_the_children_guard_catches_the_old_bug_and_allows_array_forms() -> None:
    """守卫自身正反两面：旧写法判红；`Array.from` / 展开 / 下标 / `.length` / 注释放行。"""
    bug = (
        "const line = (node.children || []).find(f);"
        " node.children.filter(g); box.children.map(h);"
    )
    assert len(_children_array_method_hits(bug)) == 3, _children_array_method_hits(bug)

    allowed = (
        "Array.from(node.children || []).find(f);"
        " [...node.children].filter(g);"
        " node.children[0]; box.children.length;"
        " for (const child of (root && root.children) || []) {}"
    )
    assert _children_array_method_hits(allowed) == []

    commented = "// node.children.find(f)\n/* (node.children || []).map(g) */\n"
    assert _children_array_method_hits(commented) == []

    nested = "Array.from(node.children.find(f))"
    assert len(_children_array_method_hits(nested)) == 1, (
        "`Array.from(...)` 里嵌套的直接调用仍是违规，守卫不得整段放行"
    )


def test_ui_bridge_exposes_the_raw_view_and_submit_entries() -> None:
    """烟测桥必须同时挂 `applyViewRaw` / `submitActionRaw`（文件头承诺的两个中间态入口）。

    `applyView` / `submitAction` 默认先把回放冲刷完；要观察"提交之后、整批还没播完"的中间态
    （M6 报障 1 的五谷亮窗、报障 2 的开局批）只能走 raw 入口。`submitActionRaw` 曾只活在
    桥的注释里、实际没挂——红命令第一次跑就崩在 `ui.submitActionRaw is not a function`。
    """
    source = (REPO_ROOT / "tests" / "support" / "ui_bridge.js").read_text(encoding="utf-8")
    assert "out.applyViewRaw = out.applyView;" in source, (
        "ui_bridge.js 要把原始 applyView 挂成 applyViewRaw"
    )
    assert re.search(r"out\.submitActionRaw\s*=\s*rawSubmit;", source), (
        "ui_bridge.js 要把原始 submitAction 挂成 submitActionRaw（与 applyViewRaw 同姿态）"
    )


# ---------------------------------------------------------------------------
# U4-01：飞行层（spec D1 / D2 / D3 / D5 / D6；原型 anim-proto.* 提升为产品文件）
#
# 机械的两半：
# 1. **原型残渣**：`anim.js` / `anim.ini` 是产品文件，不得再带 `?proto=1` 门、demo 循环、
#    `__animProto` 探针、`debug_scale`，也不得再用全局 monkey-patch 接管 `applyEffectDelta` /
#    `stepPlayback` / `commitView`（钩子只有一个显式入口，见 `session.js:stepPlayback`）。
# 2. **钩子次序**：源点在 `applyEffectDelta` 之后、重绘之前量；飞行器在重绘之后同步起飞。
#    次序断言直接比 `stepPlayback` 函数体里的**位置**，不排序、不归一化（CODING_STANDARDS §4）。
# ---------------------------------------------------------------------------

_ANIM_JS = STATIC_DIR / "anim.js"
_SESSION_JS = STATIC_DIR / "session.js"
_ANIM_INI = STATIC_DIR / "anim.ini"

# 住在同一份 `anim.ini` 里、但**默认值与钳制都不在本文件**的外来键前缀（`anim.js` 只搬数字）：
# damage-fx 的三族 + chain-death-voices 的铁索。`test_anim_ini_lists_the_d8_durations_...` 用
# 它把"不属于任何演出家族的键"过滤出来，逐族键表归各自的用例钉。
_ANIM_FOREIGN_PREFIXES = (
    "damage_fx_", "chain_fx_", "death_fx_", "hp_loss_fx_", "heal_fx_", "immune_fx_",
    # mo-caozhi 票 02：魔境「幽思境」开启演出（`realm_fx_total` / `realm_fx_hold`）。
    "realm_fx_",
)

_D8_INI_KEYS = {
    # 2026-12-02 剧本棋盘 UI 专项：进节点的墨圈 / 渐黑 / 黑场保持（同一份 anim.ini）。
    "script_map_fade_ms",
    "script_map_enso_ms",
    "script_map_hold_ms",
    "base_step",
    # shan-shenzhaoyun 票 07：展示 / 亮出硬停的速率因子（同一份 anim.ini）。
    "hold_rate",
    "flight_use",
    "flight_judge_reveal",
    "flight_draw",
    "flight_gain",
    "flight_discard",
    "flight_place_equip",
    "flight_place_judge",
    "flight_replace_out",
    "flight_stage_out",
    "fan_ms",
    "fan_px",
    "phase_float_ms",
    # 2026-12-14 手感批（B+C）：飞行时长的绝对值上下限 + 无飞行记录的垫料上限。
    "flight_min_ms",
    "flight_max_ms",
    "beat_min_ms",
}

_MONKEY_PATCH_RE = re.compile(r"\b(applyEffectDelta|stepPlayback|commitView)\s*=")
_STEP_PLAYBACK_RE = re.compile(r"function stepPlayback\(immediate\) \{(?P<body>.*?)\n\}", re.S)


def test_pindian_popup_is_a_read_only_overlay_driven_by_the_record_stream() -> None:
    """拼点弹窗（huo-taishici-xunyu 票 04）：新脚本进清单、停留 3 秒、只由记录流驱动。

    这条钉的是**接线**（渲染行为与 1v1 / 1vN / 平点三态由 `ui_smoke.mjs` 的票 04 组钉）：
    `pindian.js` 在 `index.html` 清单里、排在 `main.js` 之前；停留常量是 3000；入口只有
    `session.js:stepPlayback` 里的一次 `applyPindianDelta(record)`；它是**只读展示面**，
    不进询问面的种类表（`modal.js:DIALOG_KINDS` 里没有 `pindian`）。
    """
    srcs = _script_srcs()
    assert "pindian.js" in srcs, f"index.html 必须加载拼点弹窗脚本：{srcs}"
    assert srcs.index("pindian.js") < srcs.index("main.js"), "pindian.js 必须排在 main.js 之前"
    # `cardFaceNode` 是它唯一的卡面来源（card-view.js），故必须排在 card-view.js 之后。
    assert srcs.index("card-view.js") < srcs.index("pindian.js"), "pindian.js 要用 cardFaceNode"

    pindian = (STATIC_DIR / "pindian.js").read_text(encoding="utf-8")
    assert "const PINDIAN_HOLD_MS = 3000;" in pindian, "停留时长必须是 3 秒（R7 用户口径）"
    assert 'record.delta_type !== "pindian"' in pindian, "判据只看 delta_type"
    # 生效点数（tao-caocao 票 03）：`ranks` 只读服务端给的数字、不比较、不自己加。
    assert "pindian-point" in pindian, "被技能调过点数时要画出生效点数"
    assert "Number(" not in pindian and "parseInt(" not in pindian, (
        "前端不解析 / 不比较点数：点数原样来自 delta 的 ranks"
    )
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".pindian-point" in style, "生效点数的那一行要有样式"

    session = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    assert body.count("applyPindianDelta(record)") == 1, (
        "拼点弹窗只该由 stepPlayback 的记录流驱动一次："
        f"{body.count('applyPindianDelta(record)')}"
    )

    modal = (STATIC_DIR / "modal.js").read_text(encoding="utf-8")
    start = modal.find("const DIALOG_KINDS = Object.freeze({")
    assert start >= 0, "modal.js 里找不到 DIALOG_KINDS"
    kinds = modal[start : modal.find("});", start)]
    assert "pindian" not in kinds, "拼点弹窗不是询问面：不得进 DIALOG_KINDS"


def test_anim_scripts_are_wired_and_the_prototype_is_gone() -> None:
    """`anim.js` 进清单、排在 `main.js` 之前；原型文件与运行时接管全部移除。"""
    srcs = _script_srcs()
    assert "anim.js" in srcs, f"index.html 必须加载飞行层 anim.js：{srcs}"
    assert srcs.index("anim.js") < srcs.index("main.js"), "anim.js 必须排在 main.js 之前"
    assert "anim-proto.js" not in srcs, f"index.html 不得再加载原型：{srcs}"
    assert not (STATIC_DIR / "anim-proto.js").exists(), "原型 anim-proto.js 应已删除"
    assert not (STATIC_DIR / "anim-proto.ini").exists(), "原型 anim-proto.ini 应已更名"
    assert _ANIM_INI.is_file(), "产品时间表 anim.ini 缺失"

    body = _strip_js_comments(_ANIM_JS.read_text(encoding="utf-8"))
    assert "__animProto" not in body, "原型探针 __animProto 不进产品文件"
    assert "proto=1" not in body, "不得保留 ?proto=1 门（产品文件常态生效）"
    assert "debug_scale" not in body, "debug_scale（调试倍率）必须整体移除"
    assert "eventDelayMs" not in body, (
        "节奏（state.eventDelayMs）住 core.js / main.js / session.js；anim.js 只发布 ini 表，"
        "不碰播放步长（票 02 的裁定，见 U4-02 的静态断言）"
    )
    hits = _MONKEY_PATCH_RE.findall(body)
    assert not hits, f"飞行层不得再 monkey-patch 全局入口（实际：{hits}）"


def test_session_playback_hook_measures_source_before_render_and_launches_after() -> None:
    """唯一的钩子：源点先量、重绘后量落点并同步起飞（D2）。"""
    text = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(text)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    plan = body.find("animPlanFlight(")
    launch = body.find("animLaunchFlight(")
    assert plan >= 0, "stepPlayback 里没有显式调用 animPlanFlight(...)"
    assert launch >= 0, "stepPlayback 里没有显式调用 animLaunchFlight(...)"
    # 锚点只认 `applyEffectDelta(record, state.effectCards` 这一段前缀：入口现在带第 4 个
    # 实参（同一条记录共用一次 `stageNow()`，见 U3-01t 的抖动修复），尾部括号不再是契约。
    delta = body.find("applyEffectDelta(record, state.effectCards")
    assert delta >= 0 and plan > delta, (
        "起点必须在 applyEffectDelta 之后量（此时舞台卡 / 手牌 / 槽位还在原处）"
    )
    assert plan < body.find("applyLiveDelta(record"), "起点必须在重绘（applyLiveDelta / render）之前量"
    assert plan < body.find("renderTable()"), "起点必须在 renderTable 之前量"
    assert launch > body.find("renderTable()"), "落点必须在 renderTable 重绘之后量"
    assert launch > body.find("renderProcessing()"), "落点必须在 renderProcessing 重绘之后量"


# ---------------------------------------------------------------------------
# damage-fx 票 03：剑光演出的两个纯静态脚本进清单
#
# 参考实现（`.scratch/damage-fx/reference/`）搬进 `static/` 时只有两处必须变：
# 1. `"use strict";` 从 IIFE **内部**挪到文件第一条语句（U1-00 的清单契约）；
# 2. 全局名照旧（`window.SgsDamageFX` / `window.SgsSfx`），不改成 ESM。
# 两份都必须是**纯静态**脚本：零依赖、零外部资源、不改 DOM、不发请求——它们是画布 / 声音
# 生成器，接管牌桌是票 05 的事（`effects.js`）。
# ---------------------------------------------------------------------------

_DAMAGE_FX_GLOBALS = {
    "fx-core.js": "SgsDamageFX",
    "sfx.js": "SgsSfx",
    # damage-fx-natures 票 01：雷电家族与剑光同姿态（普通脚本、全局名、不碰 DOM）。
    "fx-thunder.js": "SgsThunderFX",
    "sfx-thunder.js": "SgsThunderSfx",
    # damage-fx-natures 票 03：火焰家族逐字同形。
    "fx-fire.js": "SgsFireFX",
    "sfx-fire.js": "SgsFireSfx",
}


def test_damage_fx_scripts_keep_their_global_names_and_stay_static() -> None:
    """两份脚本都在清单里、排在 `main.js` 之前、按普通脚本导出全局名，且不发请求。"""
    srcs = _script_srcs()
    assert srcs[-1] == "main.js", "清单契约的先决条件：main.js 仍是最后一份"
    for name, global_name in _DAMAGE_FX_GLOBALS.items():
        assert name in srcs, f"index.html 必须加载 {name}：{srcs}"
        assert srcs.index(name) < srcs.index("main.js"), f"{name} 必须排在 main.js 之前"
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        assert re.search(rf"global\.{global_name}\s*=\s*\{{", text), (
            f"{name} 必须把入口挂在 window.{global_name}（参考实现的全局名，不改成 ESM）"
        )
        assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", text), (
            f"{name} 是纯静态脚本：不发请求（素材库那套壳子不进牌桌）"
        )
        assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", text), (
            f"{name} 不接管 DOM（覆盖层与挂载是票 05 / effects.js 的事）"
        )
    fx_core = (STATIC_DIR / "fx-core.js").read_text(encoding="utf-8")
    block = re.search(r"var VARIANTS = \{(?P<body>.*?)\n  \};", fx_core, re.S)
    assert block is not None, "fx-core.js 里找不到 VARIANTS 表"
    keys = {int(match.group(1)) for match in re.finditer(r"^    (\d): \{$", block.group("body"), re.M)}
    assert keys == {1, 2, 3, 4}, f"VARIANTS 必须恰好四档（1~4），实际：{sorted(keys)}"


def _ini_entries() -> dict[str, str]:
    """`anim.ini` 的 `key = value` 全表（剥注释；缺 `=` 即红）。"""
    entries: dict[str, str] = {}
    for raw in _ANIM_INI.read_text(encoding="utf-8").splitlines():
        line = re.sub(r"\s*[#;].*$", "", raw).strip()
        if not line:
            continue
        key, separator, value = line.partition("=")
        assert separator, f"anim.ini 行不是 key = value：{raw}"
        entries[key.strip()] = value.strip()
    return entries


def test_anim_ini_lists_the_d8_durations_without_debug_scale() -> None:
    """`anim.ini` = D8 的键（含票 07 的 `hold_rate`；外加各演出家族的外来键）；`debug_scale` 不进产品。"""
    text = _ANIM_INI.read_text(encoding="utf-8")
    assert "debug_scale" not in text, "debug_scale 必须从 anim.ini 整体移除（含键与注释）"
    entries = _ini_entries()
    # 同一份 ini 也住着各演出家族的外来键（用户改一份文件就能调所有时长），这里只钉 D8
    # 那一族：伤害（19 + 雷电 20 + 火焰 20 + 三条并发表）由下面的用例钉，铁索的两个键由
    # `test_the_chain_fx_module_shape_and_its_two_timing_keys` 钉。
    shared = {key for key in entries if not key.startswith(_ANIM_FOREIGN_PREFIXES)}
    assert shared == _D8_INI_KEYS, (
        f"anim.ini 的 D8 键必须与 D8 表一致：缺 {sorted(_D8_INI_KEYS - shared)}；"
        f"多 {sorted(shared - _D8_INI_KEYS)}"
    )
    for key, value in entries.items():
        float(value)  # 解析失败即红（页面此时会退回默认）
    assert float(entries["flight_stage_out"]) == 0, (
        "处理区 → 弃牌堆不飞：flight_stage_out 必须是 0"
    )


_HOLD_RATE_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;
const diskIni = readFileSync(staticPath("anim.ini"), "utf8");

function makeSandbox(iniText) {
  const noteNode = { textContent: "", hidden: true };
  const context = vm.createContext({
    console,
    setTimeout,
    clearTimeout,
    fetch: async () => ({ ok: true, text: async () => iniText }),
    document: {
      getElementById: (id) => (id === "t-anim-note" ? noteNode : null),
      createElement: () => ({
        style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        appendChild() {},
        setAttribute() {},
      }),
    },
  });
  context.globalThis = context;
  context.window = context;
  context.$ = (id) => context.document.getElementById(id);
  return context;
}

/* 与页面同一加载方式：每份脚本单独编译、同一 context 的全局词法作用域跨脚本可见。 */
async function probe(iniText) {
  const context = makeSandbox(iniText);
  for (const name of ["anim.js", "session.js"]) {
    vm.runInContext(readFileSync(staticPath(name), "utf8"), context, { filename: name });
  }
  await vm.runInContext("animReady", context);
  return JSON.parse(await vm.runInContext(
    `JSON.stringify({
       rate: holdRate(),
       hold: recordHoldMs({ hold_ms: 2000 }),
       noHold: recordHoldMs({}),
       zeroHold: recordHoldMs({ hold_ms: 0 }),
       note: $("t-anim-note").textContent,
     })`,
    context,
  ));
}

const withRate = (value) => diskIni.replace(/^hold_rate\s*=.*$/m, `hold_rate = ${value}`);
const withoutRate = () => diskIni.replace(/^hold_rate\s*=.*$/m, "");

/* log.js 的完整档叙事（describeRecord）：展示 / 亮出分开，旧 card_reveal 仍读「亮牌」。 */
const logContext = vm.createContext({ console });
vm.runInContext(readFileSync(staticPath("log.js"), "utf8"), logContext, { filename: "log.js" });
const described = JSON.parse(vm.runInContext(
  `JSON.stringify({
     handShow: describeRecord({ kind: "delta", delta_type: "show", seq: 5, seat: 0,
       from_zone: { zone: "hand" },
       cards: [{ name: "杀" }, { name: "闪" }] }),
     deckShow: describeRecord({ kind: "delta", delta_type: "show", seq: 6, seat: 0,
       from_zone: { zone: "deck" }, cards: [{ name: "桃" }] }),
     revealMove: describeRecord({ kind: "delta", delta_type: "card_move", seq: 7, seat: 0,
       reason: "JUDGE", from_zone: { zone: "deck" }, to_zone: { zone: "processing" },
       cards: [{ name: "闪电" }] }),
     useMove: describeRecord({ kind: "delta", delta_type: "card_move", seq: 8, seat: 0,
       reason: "USE", from_zone: { zone: "hand" }, to_zone: { zone: "processing" },
       cards: [{ name: "杀" }] }),
     oldReveal: describeRecord({ kind: "delta", delta_type: "card_reveal", seq: 9, seat: 0,
       card: { name: "桃" } }),
   })`,
  logContext,
));

const defaultIni = await probe(diskIni);
process.stdout.write(JSON.stringify({
  defaultIni,
  half: await probe(withRate(0.5)),
  clampedLow: await probe(withRate(0.01)),
  clampedHigh: await probe(withRate(99)),
  junk: await probe(withRate("abc")),
  missing: await probe(withoutRate()),
  described,
}));
"""


def _hold_rate_probe() -> dict:
    """跑真 `anim.js` + `session.js`（`hold_rate` / `recordHoldMs`）与真 `log.js`（措辞）。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "hold_rate_probe.mjs"
        probe.write_text(_HOLD_RATE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"hold_rate 探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_display_hold_rate_comes_from_anim_ini_and_clamps_at_the_reader() -> None:
    """票 07（spec D8）：`hold_rate` 从 `anim.ini` 读、缺省 1、夹 `0.1..5`、坏值退回 1 并提示一行。

    判据走真解析器（`anim.js:animLoadConfig`）与真读者（`session.js:holdRate` /
    `recordHoldMs`），不是对源码做 grep——用户改文件 + 刷新页面即生效，这一条必须能红。

    **磁盘上那个值本身不钉**（用户 2026-11-12 裁定 A：数值可自由改；2026-12-15 因"火攻
    展示牌有卡顿感"从 1 调到 0.4）：本条只核"读到的就是磁盘上写的那个数"与读者侧钳制。
    """
    probed = _hold_rate_probe()
    default_ini = probed["defaultIni"]
    disk_rate = float(_ini_entries()["hold_rate"])
    assert default_ini["rate"] == disk_rate, (
        f"磁盘 anim.ini 的 hold_rate = {disk_rate} 必须原样生效：{default_ini}"
    )
    assert default_ini["hold"] == round(2000 * disk_rate), (
        f"hold_ms=2000 × {disk_rate} = {round(2000 * disk_rate)}：{default_ini}"
    )
    assert default_ini["noHold"] == 0 and default_ini["zeroHold"] == 0, (
        f"没有 hold_ms / 0 的记录不进入展示队列：{default_ini}"
    )
    assert default_ini["note"] == "", f"正常 ini 不该有页面提示：{default_ini}"

    assert probed["half"]["rate"] == 0.5, f"改 hold_rate=0.5 ⇒ 速率减半：{probed['half']}"
    assert probed["half"]["hold"] == 1000, f"2000ms × 0.5 = 1000ms：{probed['half']}"
    assert probed["clampedLow"]["rate"] == 0.1, f"下界夹 0.1：{probed['clampedLow']}"
    assert probed["clampedHigh"]["rate"] == 5, f"上界夹 5：{probed['clampedHigh']}"
    assert probed["junk"]["rate"] == 1, f"解析失败退回 1：{probed['junk']}"
    assert "不是数字" in probed["junk"]["note"], (
        f"解析失败要留一行页面提示（与既有缺键同形）：{probed['junk']}"
    )
    assert "\n" not in probed["junk"]["note"], "页面提示只占一行"
    assert probed["missing"]["rate"] == 1, f"缺键退回 1：{probed['missing']}"
    assert "缺" in probed["missing"]["note"], f"缺键照既有规矩提示缺项：{probed['missing']}"


_SWAP_PLAN_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;
const iniText = readFileSync(staticPath("anim.ini"), "utf8");
const rect = { left: 100, top: 200, right: 180, bottom: 324, width: 80, height: 124 };

function makeNode(className = "", children = [], attrs = {}) {
  return {
    className,
    children,
    style: {},
    textContent: "",
    setAttribute() {},
    removeAttribute() {},
    getAttribute: (name) => (name in attrs ? attrs[name] : null),
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains: (name) => String(className).split(/\s+/).includes(name),
    },
    getBoundingClientRect: () => rect,
    appendChild() {},
  };
}

const nodes = {
  "t-hand": makeNode("hand"),
  "t-self-seat": makeNode("seat"),
  "t-seats": makeNode("seats", [1, 2].map((seat) => makeNode(
    "seat", [makeNode("seat-foot", [makeNode("small")])], { "data-seat": String(seat) },
  ))),
  "t-anim-flights": makeNode("layer"),
  "t-processing": makeNode("processing"),
};
const context = vm.createContext({
  console,
  setTimeout,
  clearTimeout,
  fetch: async () => ({ ok: true, text: async () => iniText }),
  document: {
    getElementById: (id) => nodes[id] || null,
    createElement: () => makeNode(),
  },
});
context.globalThis = context;
context.window = context;
context.$ = (id) => context.document.getElementById(id);
// `nodeHasClass` 是 `table.js` 的 DOM 小工具（与 `anim.js` 同一全局作用域）；本探针只喂
// `anim.js`，故按它的实现补一个同语义的：只看 `classList.contains` / `className` 分词。
context.nodeHasClass = (node, name) => Boolean(
  node
  && ((node.classList && node.classList.contains(name))
    || String(node.className || "").split(/\s+/).includes(name)),
);
context.state = { liveView: null, view: null };
vm.runInContext(readFileSync(staticPath("anim.js"), "utf8"), context, { filename: "anim.js" });

const record = {
  kind: "delta",
  delta_type: "hand_swap",
  seq: 9,
  a: 1,
  b: 2,
  a_lost: 2,
  a_gained: 1,
  b_lost: 1,
  b_gained: 2,
  swap_out: [{ card_id: 11 }, { card_id: 12 }],
  swap_in: [{ card_id: 21 }],
};
const spectatorRecord = {
  kind: "delta", delta_type: "hand_swap", seq: 9, a: 1, b: 2,
  a_lost: 2, a_gained: 1, b_lost: 1, b_gained: 2,
};

function planFor(seat, payload) {
  context.state = {
    liveView: { snapshot: { seat, self_hand: [{ card_id: 11 }, { card_id: 12 }] } },
    view: null,
  };
  return vm.runInContext(`animPlanSwap(${JSON.stringify(payload)}, 100)`, context);
}

function summarize(plan) {
  return plan.legs.map((leg) => ({
    from: leg.fromSeat,
    to: leg.toSeat,
    cards: leg.cards.map((card) => card && card.card_id),
    hidden: leg.hidden,
    reveals: leg.reveals,
  }));
}

const spectator = planFor(0, spectatorRecord);
process.stdout.write(JSON.stringify({
  spectator: summarize(spectator),
  participantA: summarize(planFor(1, record)),
  participantB: summarize(planFor(2, record)),
  duration: spectator.duration,
}));
"""


def _swap_plan_probe() -> dict:
    """跑真 `anim.js` 的 `animPlanSwap`（三种视角的腿：牌面 / 牌背 / 落地翻开）。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "swap_plan_probe.mjs"
        probe.write_text(_SWAP_PLAN_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"交换飞行探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_swap_flight_shows_faces_only_to_the_two_participants() -> None:
    """票 04 的交换动画：**严格按可见性**画两条腿（牌面 / 牌背 / 落地翻开）。

    - **旁观者**：两条腿全是牌背（`hidden` 且没有牌面）——"双方未知手牌同时移动到另一方"；
    - **参与方**：自己交出的那一腿是自己的**名牌**；换进来的那一腿仍是牌背，`reveals`
      为真（落地那一刻才用服务端只发给本人的 `swap_in` 把牌面补进手牌）；
    - 第三人拿到的记录里没有 `swap_out` / `swap_in`（服务端裁剪），故连一张正面都画不出。
    """
    probed = _swap_plan_probe()
    spectator = probed["spectator"]
    assert [(leg["from"], leg["to"]) for leg in spectator] == [(1, 2), (2, 1)], spectator
    assert all(leg["hidden"] and leg["cards"] == [] for leg in spectator), spectator
    assert not any(leg["reveals"] for leg in spectator), "旁观者的交换不翻牌"

    for seat, name, outward in ((1, "participantA", (1, 2)), (2, "participantB", (2, 1))):
        legs = probed[name]
        assert [(leg["from"], leg["to"]) for leg in legs] == [(1, 2), (2, 1)], legs
        mine = [leg for leg in legs if leg["from"] == seat][0]
        theirs = [leg for leg in legs if leg["from"] != seat][0]
        assert mine["hidden"] is False and mine["cards"] == [11, 12], (
            f"座位 {seat} 自己交出的牌要画名牌：{mine}"
        )
        assert theirs["hidden"] is True and theirs["cards"] == [], (
            f"对面交出的牌对座位 {seat} 是未知的（牌背）：{theirs}"
        )
        assert mine["reveals"] is False and theirs["reveals"] is True, (
            f"只有换**进**来的那一腿落地翻开：{legs}"
        )


def test_the_full_log_tells_show_from_reveal_and_keeps_old_card_reveal_readable() -> None:
    """票 07：完整档 `describeRecord`——`show` 写「展示」、进处理区的亮出写「亮出」。

    三条边界：牌堆展示写「展示牌堆顶」；**使用段**（`reason = USE` 的 hand → processing）
    仍写「牌移动」不是「亮出」（否则每张【杀】【桃】都会多一条亮出）；旧 `card_reveal`
    照旧读「亮牌」（旧录像不改口径）。
    """
    described = _hold_rate_probe()["described"]
    assert "展示" in described["handShow"] and "亮出" not in described["handShow"], described
    assert "杀" in described["handShow"] and "闪" in described["handShow"], described
    assert "展示牌堆顶" in described["deckShow"], described
    assert "亮出" in described["revealMove"] and "闪电" in described["revealMove"], described
    assert "亮出" not in described["useMove"] and "牌移动" in described["useMove"], described
    assert "亮牌" in described["oldReveal"], described



# ---------------------------------------------------------------------------
# damage-fx 票 04：四档各自的游戏内时长（anim.ini 的 19 个键 + fx-core 的 game 档）
#
# 票面要求：每档的四个时长（total / flight / impact / fade）**必须能各自独立改**，
# 不许用一条公式把四档绑死；单档总时长上限 2.2s。这里钉三件：
# 1. `anim.ini` 的键集合与不变式（`flight ≤ impact ≤ total ≤ 2200`、`impact + fade ≤ total`）；
# 2. 真 `anim.js` 解析器把 19 个键读进 `animConfig`、**不**报"未知键"（否则用户改了没生效）；
# 3. 真 `fx-core.js` 的 `SgsDamageFX.gameTiming` 解算与四条钳制（含缺键 / 非法值回默认）。
#
# **票 10 起键表不再写在测试里**：`SgsDamageFX.TIMING_KEYS`（= `DEFAULT_TIMING` 的键）是
# 唯一真源，这些用例一律从上面那个 node 探针（`damage_fx_probe`）派生期望值，再与磁盘上的
# `anim.ini` 对表。三处各写一份名单的时代，加字段漏改一处只会静默不生效。
# ---------------------------------------------------------------------------

_DAMAGE_FX_VARIANTS = (1, 2, 3, 4)


# 剑光的键：`damage_fx_<档>_<字段>`（雷电是 `damage_fx_thunder_<档>_<字段>`，不在此列）。
_SWORD_TIMING_KEY = re.compile(r"^damage_fx_\d+_")
# 雷的键同理：`damage_fx_thunder_<档>_<字段>`——**不带档位号**的 `damage_fx_thunder_concurrency`
# （票 02 的并发表）不是时长键，别混进这张对照表。
_THUNDER_TIMING_KEY = re.compile(r"^damage_fx_thunder_\d+_")
# 火的键同理：`damage_fx_fire_<档>_<字段>`（`damage_fx_fire_concurrency` 是并发表，不是时长键）。
_FIRE_TIMING_KEY = re.compile(r"^damage_fx_fire_\d+_")


def _sword_ini_entries() -> dict[str, str]:
    """`anim.ini` 里**剑光**那一族的键（雷电的 `damage_fx_thunder_*` 由自己那条用例钉）。"""
    return {key: value for key, value in _ini_entries().items() if _SWORD_TIMING_KEY.match(key)}


def test_anim_ini_lists_the_damage_fx_durations_per_variant(damage_fx_probe: dict) -> None:
    """19 个键齐全、可解析，且每档都满足 `flight ≤ impact ≤ total ≤ 2200`、`impact + fade ≤ total`。

    键表**不是**写在测试里的第二份清单：期望值来自 `fx-core.js` 的 `DEFAULT_TIMING`
    （票 10 的单一真源），这里只把它与磁盘上的 `anim.ini` 对表。
    """
    damage = _sword_ini_entries()
    expected = set(damage_fx_probe["timingKeys"])
    assert set(damage) == expected, (
        f"damage-fx 的时长键必须与 fx-core 的 `DEFAULT_TIMING` 一致："
        f"缺 {sorted(expected - set(damage))}；多 {sorted(set(damage) - expected)}"
    )
    values = {key: float(value) for key, value in damage.items()}
    for variant in _DAMAGE_FX_VARIANTS:
        total = values[f"damage_fx_{variant}_total"]
        flight = values[f"damage_fx_{variant}_flight"]
        impact = values[f"damage_fx_{variant}_impact"]
        fade = values[f"damage_fx_{variant}_fade"]
        assert 0 < impact < total <= 2200, (
            f"{variant} 点档：命中必须落在演出之内、总时长 ≤ 2200（挡住牌桌），"
            f"实际 impact={impact} / total={total}"
        )
        assert 0 < flight < impact, f"{variant} 点档：剑光必须在命中之前飞完"
        assert impact + fade <= total, (
            f"{variant} 点档：刀痕必须在摘层之前散尽（impact + fade ≤ total），"
            f"实际 {impact} + {fade} > {total}"
        )
    # 四档总时长各自独立：一条公式绑死的话四个值会相等（票 04 的核心交付）。
    totals = [values[f"damage_fx_{variant}_total"] for variant in _DAMAGE_FX_VARIANTS]
    # 2026-11-12 用户裁定（表现层白名单 A）：四档时长是**可自由调的表现层数值**，门禁只验"点数越大，演出不得更短"
    # （原先"四档互异"是代理判据，不是目的）。
    assert totals == sorted(totals), f"点数越大，总时长不得更短：{totals}"
    assert values["damage_fx_3_strobe"] > 0 and values["damage_fx_4_strobe"] > values["damage_fx_3_strobe"], (
        "屏闪只有 3 / 4 点有，且 4 点更长（spec §演出口径）"
    )
    assert values["damage_fx_4_split"] > 0, "只有 4 点有劈屏错位"


_DAMAGE_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ini = readFileSync("tools/sgs_web/static/anim.ini", "utf8");
const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 每份脚本单独编译、同一个 context 的全局词法作用域跨脚本可见——与页面一致的加载方式。
 * 每次都起**新的** sandbox：`fx-core.js` 全是 `var` / 函数声明，同一 context 载两遍会互相
 * 覆盖，而下面那条反证必须从零起一份打过补丁的。 */
function makeSandbox(iniText = ini) {
  const noteNode = { textContent: "", hidden: true };
  const context = vm.createContext({
    console,
    setTimeout,
    clearTimeout,
    fetch: async () => ({ ok: true, text: async () => iniText }),
    document: {
      getElementById: (id) => (id === "t-anim-note" ? noteNode : null),
      createElement: () => ({
        style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        appendChild() {},
        setAttribute() {},
      }),
    },
  });
  context.globalThis = context;
  context.window = context;
  context.$ = (id) => context.document.getElementById(id);
  return context;
}

function load(context, name, source) {
  vm.runInContext(source ?? readFileSync(staticPath(name), "utf8"), context, { filename: name });
}

/* ------------------------------------------------- ① 真脚本：正常那一份 ---- */
const context = makeSandbox();
for (const name of ["anim.js", "fx-core.js", "fx-thunder.js", "fx-fire.js", "effects.js", "damage-fx.js"]) load(context, name);
const report = await vm.runInContext(
  `(async () => {
     await animReady;
     const fx = SgsDamageFX;
     const resolved = {};
     for (const variant of [1, 2, 3, 4]) resolved[variant] = fx.gameTiming(variant, {});
     const clamps = {
       total: fx.gameTiming(1, { damage_fx_1_total: 9999 }).ms.total,
       impact: fx.gameTiming(2, { damage_fx_2_total: 400, damage_fx_2_impact: 900 }).ms.impact,
       flight: fx.gameTiming(3, { damage_fx_3_impact: 300, damage_fx_3_flight: 800 }).ms.flight,
       fade: fx.gameTiming(4, { damage_fx_4_total: 1000, damage_fx_4_impact: 800, damage_fx_4_fade: 900 }).ms.fade,
       missing: fx.gameTiming(1, { damage_fx_1_total: 1600 }).ms,
       junk: fx.gameTiming(2, { damage_fx_2_total: "abc", damage_fx_2_flight: -5 }).ms,
       tunedTotal: fx.gameTiming(4, { damage_fx_4_total: 1600 }).timeline.DURATION,
       exportUntouched: fx.TIMELINE.DURATION,
     };
     return JSON.stringify({
       note: $("t-anim-note").textContent,
       animConfigKeys: Object.keys(animConfig),
       defaults: fx.DEFAULT_TIMING,
       maxTotal: fx.MAX_TOTAL_MS,
       // 票 10：字段名名单的单一真源（由 DEFAULT_TIMING 的键生成，冻结数组）。
       timingFields: fx.TIMING_FIELDS,
       timingKeys: fx.TIMING_KEYS,
       timingFrozen: [Object.isFrozen(fx.TIMING_FIELDS), Object.isFrozen(fx.TIMING_KEYS)],
       resolved,
       clamps,
       damageFxTiming: {
         1: damageFxTiming(null, 1),
         4: damageFxTiming(null, 4),
         resolvedFromDamageFx: fx.gameTiming(4, damageFxTiming(null, 4)).timeline.DURATION,
       },
       // 票 03：三个家族全开——null / 缺字段 / NORMAL / THUNDER / FIRE / 未登记属性都播。
       naturePlayable: {
         null: damageFxNaturePlayable(null),
         undefined: damageFxNaturePlayable(undefined),
         NORMAL: damageFxNaturePlayable("NORMAL"),
         FIRE: damageFxNaturePlayable("FIRE"),
         THUNDER: damageFxNaturePlayable("THUNDER"),
         ICE: damageFxNaturePlayable("ICE"),
       },
       // 票 01：属性 → 画面模块（分派查表只住 damage-fx.js）。
       rendererFor: {
         thunder: damageFxRendererFor("THUNDER") === SgsThunderFX,
         fire: damageFxRendererFor("FIRE") === SgsFireFX,
         normal: damageFxRendererFor(null) === SgsDamageFX,
         explicitNormal: damageFxRendererFor("NORMAL") === SgsDamageFX,
         unknown: damageFxRendererFor("ICE") === SgsDamageFX,
       },
       fieldsFor: {
         sword: damageFxTimingFields(null),
         thunder: damageFxTimingFields("THUNDER"),
         fire: damageFxTimingFields("FIRE"),
       },
       timingThunder: {
         1: damageFxTiming("THUNDER", 1),
         3: damageFxTiming("THUNDER", 3),
         4: damageFxTiming("THUNDER", 4),
       },
       timingFire: {
         1: damageFxTiming("FIRE", 1),
         3: damageFxTiming("FIRE", 3),
       },
       cap: damageFxCapFor("THUNDER"),
       // §1 / §6：逐属性**驱动真函数**（不是整段源码 grep），供服务端枚举那条用例读。
       natureDispatch: (() => {
         const out = {};
         for (const name of ["NORMAL", "FIRE", "THUNDER"]) {
           const api = damageFxRendererFor(name);
           const spec = damageFxFlashSpec(name);
           out[name] = {
             kind: damageFxNatureKind(name),
             playable: damageFxNaturePlayable(name),
             renderer: api === SgsThunderFX ? "SgsThunderFX"
               : api === SgsFireFX ? "SgsFireFX"
               : api === SgsDamageFX ? "SgsDamageFX" : "none",
             flash: spec ? spec.className : null,
           };
         }
         return out;
       })(),
       // 雷电 / 火焰都是已接的家族：模块缺件时不回落剑光（fail-open 只给未登记属性）。
       thunderWithoutModule: (() => {
         const saved = window.SgsThunderFX;
         window.SgsThunderFX = undefined;
         const missing = damageFxRendererFor("THUNDER");
         window.SgsThunderFX = saved;
         return missing === null;
       })(),
       fireWithoutModule: (() => {
         const saved = window.SgsFireFX;
         window.SgsFireFX = undefined;
         const missing = damageFxRendererFor("FIRE");
         window.SgsFireFX = saved;
         return missing === null;
       })(),
     });
   })()`,
  context,
  { filename: "damage_fx_probe.js" },
);

/* ------------- ② 票 02：并发表走**真 ini 文本** → `animLoadConfig`（每个变体一份新 sandbox） ---- */
/* 每次都从零起一份 sandbox（= 用户改完 ini 刷新页面）：`animLoadConfig` 只做 `Object.assign`，
 * 上一份表里留下的键不会因为这一份删了而消失，所以"缺键回退"只能从零解析。这条链同时证明：
 * 新键没被 `anim.js` 的未知键过滤器删掉、解析出的就是生效值、钳制落在读者侧。 */
const iniPatch = (patch) => {
  let text = ini;
  for (const [key, value] of Object.entries(patch)) {
    const line = new RegExp("^" + key + "\\s*=.*$", "m");
    text = text.replace(line, value === null ? "" : key + " = " + value);
  }
  return text;
};

async function capsWithIni(text) {
  const ctx = makeSandbox(text);
  for (const name of ["anim.js", "fx-core.js", "fx-thunder.js", "fx-fire.js", "effects.js", "damage-fx.js"]) {
    load(ctx, name);
  }
  return JSON.parse(await vm.runInContext(`(async () => {
    await animReady;
    return JSON.stringify({
      caps: {
        normal: damageFxCapFor(null),
        explicitNormal: damageFxCapFor("NORMAL"),
        thunder: damageFxCapFor("THUNDER"),
        fire: damageFxCapFor("FIRE"),
        unknown: damageFxCapFor("ICE"),
      },
      keys: Object.keys(animConfig),
      note: $("t-anim-note").textContent,
    });
  })()`, ctx, { filename: "caps_probe.js" }));
}

const capsReal = {
  ini: await capsWithIni(ini),
  fireFive: await capsWithIni(iniPatch({ damage_fx_fire_concurrency: 5 })),
  clampedLow: await capsWithIni(iniPatch({
    damage_fx_concurrency: 0,
    damage_fx_thunder_concurrency: -2,
  })),
  clampedHigh: await capsWithIni(iniPatch({
    damage_fx_concurrency: 9,
    damage_fx_thunder_concurrency: 2.6,
  })),
  junk: await capsWithIni(iniPatch({ damage_fx_thunder_concurrency: "abc" })),
  missing: await capsWithIni(iniPatch({
    damage_fx_concurrency: null,
    damage_fx_thunder_concurrency: null,
    damage_fx_fire_concurrency: null,
  })),
};

/* ------------------- ② 反证：把 fx-core 的一个字段删掉，读取面必须跟着少一个 ---- */
/* `damage_fx_4_split` 是 `split` 字段**唯一**的键：删掉它，`DEFAULT_TIMING` 里就没有
 * `split`，由键生成的 `TIMING_FIELDS` 随之少一个 —— `damage-fx.js` 也就不再去读
 * `damage_fx_4_split`。这正是票 10 要证明的"真的收成了一处"。 */
const source = readFileSync(staticPath("fx-core.js"), "utf8");
const patchedSource = source.replace(/(\n|,)\s*damage_fx_4_split:\s*\d+/, "");
const patched = makeSandbox();
load(patched, "anim.js");
load(patched, "fx-core.js", patchedSource);
load(patched, "fx-thunder.js");
load(patched, "fx-fire.js");
load(patched, "effects.js");
load(patched, "damage-fx.js");
const negative = await vm.runInContext(
  `(async () => {
     await animReady;
     return JSON.stringify({
       fields: SgsDamageFX.TIMING_FIELDS,
       keys: SgsDamageFX.TIMING_KEYS,
       four: damageFxTiming(null, 4),
       // 缺键的画面并不会变：split 退回 VARIANTS[4].split。所以"静默不生效"只能靠名单比对抓。
       resolvedSplit: SgsDamageFX.gameTiming(4, damageFxTiming(null, 4)).ms.split,
     });
   })()`,
  patched,
  { filename: "damage_fx_negative.js" },
);

process.stdout.write(JSON.stringify({
  ...JSON.parse(report),
  capsReal,
  negative: { patched: patchedSource !== source, ...JSON.parse(negative) },
}));
"""


def _damage_fx_probe() -> dict:
    """跑真 `anim.js` + 真 `fx-core.js` + `effects.js` + `damage-fx.js`（node vm），拿回实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "damage_fx_probe.mjs"
        probe.write_text(_DAMAGE_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"damage-fx 探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def damage_fx_probe() -> dict:
    """一次探针跑完，两条用例共用（node 启动约 100ms，不必跑两遍）。"""
    return _damage_fx_probe()


def test_the_damage_fx_durations_reach_anim_config_without_unknown_key_notes(damage_fx_probe: dict) -> None:
    """`anim.js` 的解析器把 19 个键读进 `animConfig`，**不**把它们当未知键删掉 / 报错。

    这是用户改 ini 能不能生效的判据：`anim.js:animLoadConfig` 对不在默认表里的键会
    `delete` + 弹一行"未知键"，`damage_fx_*` 必须走前缀登记那条路。
    """
    probe = damage_fx_probe
    assert "未知键" not in probe["note"], (
        f"damage_fx_* 不得被当成未知键（页面提示：{probe['note']}）"
    )
    missing = set(probe["timingKeys"]) - set(probe["animConfigKeys"])
    assert not missing, f"这些键必须进 animConfig（否则用户改了不生效），缺：{sorted(missing)}"


def test_effects_hands_the_damage_fx_timing_over_from_the_live_ini_table(damage_fx_probe: dict) -> None:
    """`damage-fx.js:damageFxTiming` 只搬数字：有键的档给全六个量，没键的档不硬造。

    票 09 起这个函数住 `damage-fx.js`（测试函数名保留原名：票 04 的 `## Answer` 与
    acceptance-map 都引用它，重命名会让 `check_acceptance` 红）。

    这一层不兜底、不钳制（默认与钳制都在 `fx-core.js`）：缺 `damage_fx_1_strobe` 时返回的
    表里就**没有**这个键，fx-core 退 `VARIANTS[1].strobe = 0`。票 05 的播放器读它。
    """
    probe = damage_fx_probe
    ini = {key: float(value) for key, value in _sword_ini_entries().items()}
    four = probe["damageFxTiming"]["4"]
    # 期望值 = fx-core 导出的字段名名单（票 10 的单一真源），测试里不再另写一份六个名字。
    assert set(four) == {f"damage_fx_4_{field}" for field in probe["timingFields"]}, (
        f"4 点档的六个量都要搬过去（名单 = SgsDamageFX.TIMING_FIELDS）：{sorted(four)}"
    )
    for key, value in four.items():
        assert value == ini[key], f"{key} 必须原样来自 anim.ini"
    one = probe["damageFxTiming"]["1"]
    assert set(one) == {key for key in ini if key.startswith("damage_fx_1_")}, (
        f"1 点档没有 strobe / split 的键，就不该硬造：{sorted(one)}"
    )
    assert probe["damageFxTiming"]["resolvedFromDamageFx"] == pytest.approx(
        ini["damage_fx_4_total"] / 1000
    ), "把搬过来的表交给 fx-core，解算出同一段 4 点档时长"


def test_the_damage_fx_timing_field_names_have_a_single_source(damage_fx_probe: dict) -> None:
    """票 10：六个字段名的名单只有 `fx-core.js` 一份，读取面与测试都从它派生。

    三件事：
    1. 名单确实由 `DEFAULT_TIMING` 的键生成，且是冻结数组（读方只许读）；
    2. 读取面（票 09 起住 `damage-fx.js`）里**没有**第二份手写清单——它完全等于导出的
       字段名；
    3. **反证**：把 `DEFAULT_TIMING` 里的 `damage_fx_4_split` 删掉，读取面随之少一个
       `damage_fx_4_split`，而磁盘上的 `anim.ini` 仍有这一行 ⇒ 键表比对会红。
       缺键时画面照样是 `VARIANTS[4].split = 44`——正是这种"静默不生效"，只能靠名单兜住。
    """
    probe = damage_fx_probe
    fields = probe["timingFields"]
    defaults = probe["defaults"]

    # 1) 由 `DEFAULT_TIMING` 的键生成（`damage_fx_<档>_<字段>`），次序按首次出现。
    derived: list[str] = []
    for key in defaults:
        field = key.split("_", 3)[3]
        if field not in derived:
            derived.append(field)
    assert list(fields) == derived, (
        f"`TIMING_FIELDS` 必须由 `DEFAULT_TIMING` 的键生成：期望 {derived}，实际 {list(fields)}"
    )
    assert list(probe["timingKeys"]) == list(defaults), (
        "`TIMING_KEYS` 必须就是 `DEFAULT_TIMING` 的键"
    )
    assert probe["timingFrozen"] == [True, True], (
        "两个导出必须是冻结数组（读方只许读，不许再各改一份）"
    )

    # 2) 读取面那一侧没有第二份手写清单：任何数组字面量里都凑不出两个字段名。
    #    票 09 起读取面住 `damage-fx.js`（`damageFxTimingFields` / `damageFxTiming`）。
    reader = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    assert re.search(r"\.TIMING_FIELDS\b", reader), (
        "damage-fx.js 必须从 `SgsDamageFX.TIMING_FIELDS` 读字段名，而不是自己写一份"
    )
    for array in re.findall(r"\[[^\[\]]*\]", reader):
        repeated = [field for field in fields if f'"{field}"' in array]
        assert len(repeated) < 2, f"damage-fx.js 里又手写了一份字段名清单：{array.strip()}"

    # 3) 反证：删掉 fx-core 里唯一的 `split` 键 ⇒ 读取面跟着少一个。
    negative = probe["negative"]
    assert negative["patched"] is True, (
        "反证没生效：补丁正则没匹配到 `damage_fx_4_split`（`DEFAULT_TIMING` 的排版变了？）"
    )
    assert "split" in fields and "damage_fx_4_split" in probe["timingKeys"], (
        "前提：`split` 在导出的名单里"
    )
    assert "split" not in negative["fields"], (
        "删掉唯一的 `split` 键后，由键生成的字段名单必须少一个"
    )
    assert "damage_fx_4_split" not in negative["keys"], "键表也必须跟着少一个"
    assert "damage_fx_4_split" not in negative["four"], (
        "damage-fx.js 的读取面必须跟着 fx-core 走：键删了就不该再去读它"
    )
    ini_keys = set(_sword_ini_entries())
    assert "damage_fx_4_split" in ini_keys, "前提：磁盘 anim.ini 仍有这一行（否则反证无意义）"
    assert negative["resolvedSplit"] == 44, (
        "缺键时画面仍是 VARIANTS[4].split = 44：这种失败不报错，只能由键表比对抓住"
    )


# ---------------------------------------------------------------------------
# damage-fx-natures 票 02：节奏参数可配（三属性并发表）
#
# 牌桌要的不是"同时播 3 条"这个数，而是**这个数可以随时长一起调**：演出时长住在 `anim.ini`
# 且可改，"时长变长了、还能同时播几条"必须跟着能改。分属性是 spec 的选择（Q8B）：火 2.0s 的
# 天陨与剑光 1.5s 的一刀，答案本来就不该相同；一个全局值会把三者绑死。
#
# 本条钉**读的一侧**（键表 / 钳制 / 读口唯一）；排播与声道池的行为归烟测 `U-DMG-12/13`、
# `U-SFX-06`。
# ---------------------------------------------------------------------------

# `anim.ini` 的三个并发表键（缺一即"某个家族悄悄回到写死的 3"）。
_CAP_KEYS = (
    ("damage_fx_concurrency", "无属性"),
    ("damage_fx_thunder_concurrency", "雷电"),
    ("damage_fx_fire_concurrency", "火焰"),
)


def test_the_concurrency_cap_is_read_per_nature_from_anim_ini(damage_fx_probe: dict) -> None:
    """票 02 §1：三键齐全、按属性读、钳在读者侧；`damageFxCapFor` 是唯一的 cap 口。

    每个变体都是**一份真 ini 文本 → 全新 sandbox → `animLoadConfig()`**（= 用户改完文件刷新
    页面），所以这条链同时证明：新键没被 `anim.js` 的未知键过滤器删掉、解析出的就是生效值、
    钳制确实在读者侧（`animTiming` 只搬数字）。

    - 初值 3、各带一行注释；缺键 / 非数字 → 3（解析器跳过非法值，读取侧再兜一层）；
      `0` / 负数 → 1；`> 8` → 8；小数取整（`cap` 是条数，`2.6` ⇒ 3）；
    - **分属性**：火调到 5 ⇒ 火 5 条、无属性仍 3 条（一个全局值会把三者绑死）；
    - 读口唯一：三个键名只在家族表里出现一次；`animTiming(...)` 只被 `damageFxCapFor` /
      `damageFxTiming` 两个函数读，且都在**调用时**解析（`anim.ini` 是异步加载的）。
    """
    ini_text = _ANIM_INI.read_text(encoding="utf-8")
    entries = _ini_entries()
    header = ini_text.index("并发表")
    # 三个键都在「并发表」那一块里，且各带一行注释（用户改得动，改完刷新即生效）。
    start = ini_text.rindex("# ====", 0, header)
    last_key_at = max(ini_text.index(key) for key, _family in _CAP_KEYS)
    block = ini_text[start:ini_text.index("# ====", last_key_at)]
    for key, family in _CAP_KEYS:
        assert key in entries, f"anim.ini 缺少并发表键 {key}（{family}的 cap）"
        assert re.search(rf"^{key}\s*=\s*3\s+#\s*\S+", ini_text, re.M), (
            f"{key} 必须初值 3 且带一行注释（{family}）：{entries[key]}"
        )
        assert key in block, f"{key} 要住在「并发表」那一块里"
    for phrase in ("1~8", "缺省", "钳"):
        assert phrase in block, f"并发表的注释要写清钳制口径（找 {phrase}）：\n{block}"

    caps = damage_fx_probe["capsReal"]
    base = {"normal": 3, "explicitNormal": 3, "thunder": 3, "fire": 3, "unknown": 3}
    # 主路径：真 ini 的三个键**活着**（没被当成未知键删掉），且就是生效值。
    assert caps["ini"]["caps"] == base, f"三键初值都是 3：{caps['ini']['caps']}"
    for key, family in _CAP_KEYS:
        assert key in caps["ini"]["keys"], f"{key}（{family}）必须进 animConfig（否则用户改了不生效）"
    assert "未知键" not in caps["ini"]["note"], caps["ini"]["note"]

    assert caps["fireFive"]["caps"] == {**base, "fire": 5}, (
        f"火调到 5：火 5 条、无属性仍 3 条（分属性的意义）：{caps['fireFive']['caps']}"
    )
    low = caps["clampedLow"]["caps"]
    assert (low["normal"], low["explicitNormal"], low["unknown"]) == (1, 1, 1), (
        f"0 / 负数 → 1（不能把演出关死）：{low}"
    )
    assert low["thunder"] == 1 and low["fire"] == 3, f"钳制按属性各自生效：{low}"
    high = caps["clampedHigh"]["caps"]
    assert high["normal"] == 8 and high["unknown"] == 8, f"9 → 8（spec §多目标 1–8）：{high}"
    assert high["thunder"] == 3, f"2.6 取整到 3（cap 是条数）：{high}"
    assert caps["junk"]["caps"] == base, (
        f"非数字 → 解析器跳过该行 ⇒ 缺键 ⇒ 3（ini 里写错不该让伤害不演）：{caps['junk']['caps']}"
    )
    assert "不是数字" in caps["junk"]["note"], caps["junk"]["note"]
    for key in ("damage_fx_concurrency", "damage_fx_fire_concurrency"):
        assert key in caps["junk"]["keys"], "前提：非法值只跳过那一行，另两个键照旧"
    assert "damage_fx_thunder_concurrency" not in caps["junk"]["keys"], (
        "非法值不该进 animConfig（读取侧因此走缺键兜底）"
    )
    assert caps["missing"]["caps"] == base, "三个键都缺 ⇒ 全部回退缺省 3（不报错、不静音）"
    for key, _family in _CAP_KEYS:
        assert key not in caps["missing"]["keys"], f"缺行时 animConfig 里不该有 {key}"

    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    for key, family in _CAP_KEYS:
        assert damage_fx.count(key) == 1, (
            f"cap 键名只在家族表里写一次（{family}）——读的一侧统一走 damageFxCapFor"
        )
    readers = [
        name for name in _DAMAGE_FX_FUNCTIONS
        if "animTiming(" in _js_function_with_defaults(damage_fx, name)
    ]
    assert readers == ["damageFxTiming", "damageFxCapFor"], (
        f"只有这两个函数读 anim.ini 的时长 / 并发表（都在**调用时**解析）：{readers}"
    )
    # 计数口径按**家族**归一（null / NORMAL / 未登记属性同族），闸门只认这一个计数。
    live = _js_function(damage_fx, "damageFxLiveOf")
    assert "damageFxNatureKind(" in live and "damagePlays" in live, (
        "在播计数走 damageFxNatureKind 归一、只数 damagePlays"
    )
    gate = _js_function(damage_fx, "pumpDamageQueue")
    assert "damageFxLiveOf(" in gate and "damageFxCapFor(" in gate, (
        "闸门按属性判满：liveOf(nature) < capFor(nature) 才开演（行为归烟测 U-DMG-12/12b/13）"
    )
    # 票 08：cap 改成**该家族的排队上限**（在播 + 排队），判在**入队**处；闸门只判"能不能上"。
    fire = _js_function(damage_fx, "fireDamageEventsThrough")
    assert "damageFxPendingOf(" in fire and "damageFxCapFor(" in fire, (
        "超出该家族排队上限的事件在入队处就丢掉（串行后 live 恒为 1，按 live 判 cap 等于失效）"
    )
    pending = _js_function(damage_fx, "damageFxPendingOf")
    assert "damageFxLiveOf(" in pending and "damageQueue" in pending, (
        "排队计数 = 在播 + 队列（damageFxLiveOf 归一，队列按同一判据分类）"
    )


def test_the_game_profile_honours_anim_ini_and_clamps_its_numbers(damage_fx_probe: dict) -> None:
    """`SgsDamageFX.gameTiming`：默认值 = `DEFAULT_TIMING` = ini；四条钳制与缺键 / 垃圾值兜底。"""
    probe = damage_fx_probe
    ini = {key: float(value) for key, value in _sword_ini_entries().items()}
    # **键集**仍与磁盘对照（形状），数值不再要求相等：`resolved` 是"不传表"时的解算，
    # 走的是 fx-core 的内置默认（下面用 defaults 比），而"ini 真的生效"由
    # `probe["damageFxTiming"]` / line ~1162 的 `resolvedFromDamageFx` 那条钉。
    assert set(probe["defaults"]) == set(ini), (
        "fx-core 的内置默认必须恰好覆盖 anim.ini 的 damage_fx_* 键："
        f"缺 {sorted(set(ini) - set(probe['defaults']))}；"
        f"多 {sorted(set(probe['defaults']) - set(ini))}"
    )
    defaults = {key: float(value) for key, value in probe["defaults"].items()}
    # 2026-11-12 用户裁定（表现层白名单 A）：不再要求「磁盘值 == 前端内置默认」——ini 的数值由用户自由调，
    # 这里只钉键集与"解算值原样来自磁盘"（下面的 timeline / variant 断言逐条从 ini 现算）。
    assert probe["maxTotal"] == 2200

    for variant in _DAMAGE_FX_VARIANTS:
        entry = probe["resolved"][str(variant)]
        total = defaults[f"damage_fx_{variant}_total"] / 1000
        flight = defaults[f"damage_fx_{variant}_flight"] / 1000
        impact = defaults[f"damage_fx_{variant}_impact"] / 1000
        fade = defaults[f"damage_fx_{variant}_fade"] / 1000
        timeline = entry["timeline"]
        assert timeline["DURATION"] == pytest.approx(total), "整段寿命 = total（到点摘层）"
        assert timeline["IMPACT"] == pytest.approx(impact)
        assert timeline["LAUNCH"] == pytest.approx(impact - flight), "出鞘 = 命中 - 飞行"
        assert timeline["NUM_LIFE"] == pytest.approx(total - impact), "飘字活到整段结束"
        assert 0 < timeline["CHARGE"] < timeline["LAUNCH"], "剑意凝聚必须在出鞘之前"
        assert entry["variant"]["flight"] == pytest.approx(flight)
        assert entry["variant"]["fadeStart"] == pytest.approx(impact + 0.25 * fade), (
            "淡出起点 = 命中 + fade 的 25%"
        )
        assert entry["variant"]["fadeEnd"] == pytest.approx(impact + fade), (
            "刀痕散尽 = 命中 + fade（不能照搬 export 档的 4.6 → 9.2 秒）"
        )
    # 屏闪窗口 / 劈屏像素也来自 anim.ini（2026-11-12 用户裁定（表现层白名单 A））：判据是"解算值 = 磁盘值"，
    # 不是写死 160 / 440 / 44。
    assert probe["resolved"]["3"]["variant"]["strobe"] == pytest.approx(
        defaults["damage_fx_3_strobe"] / 1000
    )
    assert probe["resolved"]["4"]["variant"]["strobe"] == pytest.approx(
        defaults["damage_fx_4_strobe"] / 1000
    )
    assert probe["resolved"]["4"]["variant"]["split"] == int(defaults["damage_fx_4_split"])
    assert probe["resolved"]["1"]["variant"]["strobe"] == 0
    assert probe["resolved"]["2"]["variant"]["split"] == 0

    clamps = probe["clamps"]
    assert clamps["total"] == 2200, "单档总时长上限 2200（超过会挡住牌桌）"
    assert clamps["impact"] == 400, "impact ≤ total"
    assert clamps["flight"] == 300, "flight ≤ impact"
    assert clamps["fade"] == 200, "impact + fade ≤ total（否则层摘了刀痕还没散）"
    assert clamps["missing"] == {
        "total": 1600,
        "flight": 130,
        "impact": 330,
        "fade": 700,
        "strobe": 0,
        "split": 0,
    }, "只改一个键，其余退回内置默认"
    assert clamps["junk"]["total"] == 1650 and clamps["junk"]["flight"] == 125, (
        "非法值（非数字 / 负数）退回内置默认"
    )
    assert clamps["tunedTotal"] == pytest.approx(1.6), "把 4 点档 total 改成 1600 ⇒ 整段 1.6s"
    assert clamps["exportUntouched"] == 12, "export 档的 12 秒链一字不动（截图 / 导片依赖它）"


# ---------------------------------------------------------------------------
# U4-02：节奏公式与五档步长（spec D7 / D8）
#
# 机械的三半：
# 1. 档位表 = 30/50/100/200/300，缺省 100（旧的 50–500 作废）；
# 2. `stepPlayback` 的收尾排程读 `delayOf(record)`，不再直接用固定步长；
# 3. 回放页 D15 不接飞行 / 不接按记录时长的节奏公式，仍只用基准步长。
# 行为（纯函数语义 / 按钮循环 / ini 只决定初始档）归 `ui_smoke`。
# ---------------------------------------------------------------------------

_CORE_JS = STATIC_DIR / "core.js"
_REPLAY_JS = STATIC_DIR / "replay.js"


def test_delay_steps_are_the_five_step_table_with_a_100ms_default() -> None:
    core = _strip_js_comments(_CORE_JS.read_text(encoding="utf-8"))
    steps = re.search(r"const DELAY_STEPS_MS = \[([^\]]*)\]", core)
    assert steps is not None, "core.js 里找不到 DELAY_STEPS_MS 档位表"
    values = [int(item.strip()) for item in steps.group(1).split(",") if item.strip()]
    assert values == [30, 50, 100, 200, 300], f"五档步长必须按 30/50/100/200/300 排：{values}"
    default = re.search(r"eventDelayMs:\s*(\d+)", core)
    assert default is not None, "core.js 里找不到 state.eventDelayMs 的缺省值"
    assert int(default.group(1)) == 100, f"事件回放缺省步长必须是 100ms：{default.group(1)}"
    assert "50, 100, 200, 300, 400, 500" not in core, "旧的 50–500 六档口径必须作废"


def test_playback_schedules_the_next_step_from_delay_of_the_record() -> None:
    """收尾的**唯一出口**是 `schedulePlaybackStep(...)`（票 07 起暂停门就在那儿）。

    票 07 把"排下一步"从 `stepPlayback` 里挪进 `schedulePlaybackStep`（那一步才有机会先问
    "演出要不要冻住记录流"）：这里只钉出口唯一、仍读 `delayOf(record)`、且 `immediate` 分支
    绕开暂停门。暂停的行为归烟测 `U-DMG-14*`；展示硬停（票 07）与 `delayOf` 取大后仍是同一个
    出口（`holdRemaining` 来自展示队列，行为归烟测 `票 07-H*`）。
    """
    text = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(text)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    schedule = [
        line.strip() for line in body.splitlines()
        if "schedulePlaybackStep(" in line and not line.strip().startswith("//")
    ]
    assert schedule == [
        "schedulePlaybackStep(Math.max(delayOf(virtualUse || record), holdRemaining));"
    ], (
        "stepPlayback 的排程只剩一个出口：`delayOf(record)`（票 09：纯虚拟牌按合成记录等）"
        "与展示硬停的 `holdRemaining`（票 07）取大；且只在非 immediate 侧"
        f"（`immediate === true` 永远不暂停、不等硬停）：{schedule}"
    )
    # `immediate` 路径不许被暂停拖住：flushPlayback 的连跑 / 烟测的 step() 都走这条。
    assert "setTimeout" not in _strip_js_comments(body), (
        "stepPlayback 收尾不许自己排计时器：出口只有 schedulePlaybackStep（票 07）"
    )
    # 首步也要过暂停门：用户口径是"动画**演出期间**暂停"，上一批的演出还有尾巴时新批照样要等。
    # 2026-12-14 手感批（B）：首步的**等待本身**取消（旧口径是回包后再空等 `eventDelayMs`），
    # 但排程口不变——`schedulePlaybackStep(0)` 仍会唤醒 `stepPlaybackWhenFree` 过暂停门。
    apply_view = _js_function(text, "applyView")
    assert "schedulePlaybackStep(0)" in apply_view, (
        "applyView 的新批首步仍走同一个排程口（否则演出尾巴里送来的新记录照旧推进），"
        "但不再空等一个基准步长"
    )
    assert "setTimeout(() => stepPlayback(false)" not in _strip_js_comments(text), (
        "整个 session.js 里不许再有绕开暂停门的排程（两个出口都归 schedulePlaybackStep）"
    )

    body = _strip_js_comments(text)
    assert re.search(r"function delayOf\(record, base = state\.eventDelayMs\)", body), (
        "session.js 必须提供纯函数 delayOf(record, base = state.eventDelayMs)"
    )
    # D7 的结构不变：飞行记录 = base + 飞行时长；飞行时长过 `animFlightClampMs` 同一钳口
    # （2026-12-14 手感批 C）；无飞行的记录只吃 `beat_min_ms`（手感批 B）。
    assert "animFlightClampMs(raw)" in body and "beatMinMs()" in body, (
        "delayOf 必须按 2026-12-14 手感批：飞行时长过 animFlightClampMs、"
        "无飞行记录只吃 beat_min_ms"
    )
    assert "durationOf(record) * base / 100" in body, (
        "delayOf 的飞行时长仍由 durationOf(record) × (base / 100) 缩放出来"
    )


def test_replay_page_keeps_using_the_base_step_without_flight_pacing() -> None:
    replay = _strip_js_comments(_REPLAY_JS.read_text(encoding="utf-8"))
    assert "state.eventDelayMs" in replay, "回放页（D15 不接飞行）仍按基准步长排程"
    assert "delayOf(" not in replay, "回放页不接飞行，不得读按记录时长的节奏公式"


# ---------------------------------------------------------------------------
# doudizhu 票 10：回放页的身份标签副本（主 / 民）——归属 + 不漂移
#
# 回放页没有服务端下发的 `identity_label` 可读（记录流里只有 `ally` / `enemy`），只能
# 把斗地主的显示映射抄一份。判据两条：
#
# 1. **不漂移**：抄的那份 `DOUDIZHU_IDENTITY_LABELS` 必须与 `sgs_web.display` 的唯一
#    映射逐字相等（与 `test_identity_ratio_display_copy_matches_the_engine_rosters`
#    同一条纪律：前端没有构建步骤，副本漂了只能靠测试拦）；
# 2. **归属**：副本只住 `replay.js` 一处；四身份共用的 `interaction.js:identityLabel`
#    一个斗地主键都不加；变体从回放载荷的 `pve_variant` 进 `state.replay.variant`，
#    座位行的身份标签经 `replayIdentityLabel` 渲染。
#
# 这一节只钉**静态归属**（东西住哪、字面量抄得对不对）。**行为**（服务端 `load_run` 的
# 真回放载荷 → 真 `openReplay` → 座位行画出 民 / 主）归 `tests/test_doudizhu_web.py::
# test_the_replay_page_shows_min_and_zhu_through_the_real_open_replay`：那边不 grep 源码，
# `openReplay` 忘传 `variant` 或座位行不走变体映射都会当场红。
# ---------------------------------------------------------------------------

_DOUDIZHU_LABELS_BLOCK = re.compile(r"const DOUDIZHU_IDENTITY_LABELS = \{(?P<body>[^}]*)\};")
_DOUDIZHU_LABEL_ENTRY = re.compile(r"(?P<key>[A-Za-z_$][\w$]*):\s*\"(?P<label>[^\"]+)\"")


def _replay_doudizhu_labels() -> dict[str, str]:
    """解析 `replay.js` 的 `const DOUDIZHU_IDENTITY_LABELS = { … };`（去注释后的字面量）。"""
    text = _strip_js_comments(_REPLAY_JS.read_text(encoding="utf-8"))
    block = _DOUDIZHU_LABELS_BLOCK.search(text)
    assert block is not None, "replay.js 里找不到 `const DOUDIZHU_IDENTITY_LABELS = { ... };`"
    return {
        match.group("key"): match.group("label")
        for match in _DOUDIZHU_LABEL_ENTRY.finditer(block.group("body"))
    }


def test_the_doudizhu_identity_labels_copy_matches_the_display_table() -> None:
    """`replay.js` 的 主 / 民 副本必须等于 `display.py` 的唯一映射（spec §2.6 / Q11）。

    期望值先由 **spec 的 Q11 字面量**（农民 = 友 → 民、地主 = 敌 → 主）钉一次——两侧
    一起写错也照样红；再与服务端 `sgs_web.display.DOUDIZHU_IDENTITY_LABELS` 比对。
    """
    if str(REPO_ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "tools"))
    from sgs_web.display import DOUDIZHU_IDENTITY_LABELS

    spec = {"ally": "民", "enemy": "主"}  # Q11：农民 = 友（显示 民）、地主 = 敌（显示 主）
    expected = {identity.value: label for identity, label in DOUDIZHU_IDENTITY_LABELS.items()}
    assert expected == spec, (
        f"服务端映射表被改了？display.DOUDIZHU_IDENTITY_LABELS 实得 {expected}"
    )
    assert _replay_doudizhu_labels() == spec, (
        "replay.js:DOUDIZHU_IDENTITY_LABELS 与 sgs_web.display.DOUDIZHU_IDENTITY_LABELS "
        f"漂移：前端 {_replay_doudizhu_labels()} / 规范 {spec}"
    )


def test_the_doudizhu_identity_mapping_has_one_home_and_rides_the_replay_variant() -> None:
    """归属：斗地主的主 / 民映射只住 `replay.js`；变体只从回放载荷的 `pve_variant` 来。

    行为（斗地主显示 民 / 主、身份局四身份不动、普通 PVE 旧回落）归
    `tests/test_doudizhu_web.py::test_the_replay_page_shows_min_and_zhu_through_the_real_open_replay`
    ——那条走真 `load_run` 载荷 + 真 `openReplay`；这里只钉跨文件的静态归属。
    """
    replay_text = _strip_js_comments(_REPLAY_JS.read_text(encoding="utf-8"))
    owners = [
        path.name
        for path in sorted(STATIC_DIR.glob("*.js"))
        if "DOUDIZHU_IDENTITY_LABELS" in _strip_js_comments(path.read_text(encoding="utf-8"))
    ]
    assert owners == ["replay.js"], f"斗地主标签副本只住 replay.js 一处（被抄了？）：{owners}"
    labels_sites = [
        path.name
        for path in sorted(STATIC_DIR.glob("*.js"))
        if re.search(r'(?:ally|enemy)\s*:\s*"[民主]"', _strip_js_comments(path.read_text(encoding="utf-8")))
    ]
    assert labels_sites == ["replay.js"], (
        f"`ally: \"民\"` / `enemy: \"主\"` 的字面量只许出现在 replay.js：{labels_sites}"
    )

    # 四身份共用的翻译点不动：`identityLabel` 仍是四值，斗地主映射不许混进去
    # （活牌桌的四身份读服务端 `identity_label`，回放的四身份读这一份）。
    interaction = _strip_js_comments((STATIC_DIR / "interaction.js").read_text(encoding="utf-8"))
    identity_label_fn = _js_function(interaction, "identityLabel")
    for needle in ('lord: "主公"', 'loyalist: "忠臣"', 'rebel: "反贼"', 'renegade: "内奸"'):
        assert needle in identity_label_fn, f"身份局四身份的中文表被动了：{needle}"
    assert "doudizhu" not in identity_label_fn and '"民"' not in identity_label_fn, (
        "斗地主映射不许混进四身份共用的 identityLabel（回放另有 replayIdentityLabel）"
    )

    # 变体的读法：服务端回放载荷的 `pve_variant` → `state.replay.variant` → 座位行。
    replay_py = (REPO_ROOT / "tools" / "sgs_web" / "replay.py").read_text(encoding="utf-8")
    assert '"pve_variant"' in replay_py, "回放载荷要在 replay.py 一侧派生 pve_variant"
    open_replay = _js_function(replay_text, "openReplay")
    assert "variant: body.pve_variant" in open_replay, (
        "回放页的变体只读服务端回放载荷的 pve_variant（不从头字段 or 人数去猜）"
    )
    seats = _js_function(replay_text, "renderReplaySeats")
    assert "replayIdentityLabel(seatState.identity, replay.variant)" in seats, (
        "座位行的身份标签必须走变体感知的 replayIdentityLabel（斗地主 民 / 主）"
    )


# ---------------------------------------------------------------------------
# damage-fx-natures 票 07：3 / 4 档演出期间暂停前端记录回放
#
# 判据 = 在播表（`damage-fx.js:damagePlays`），暂停门 = 回放排程（`session.js` 的
# `schedulePlaybackStep`）。两件机械事实：
# 1. **缝的方向**：`session.js` 不认识伤害层（不读 `damagePlays`、不认档位号），伤害层也
#    不推进回放——它在文件末尾往登记表里放一条**只读**判据 `damageFxPlaybackHold`；
# 2. **"该暂停"是登记表，不是写死"只有伤害 3 档"**（用户 2026-11-10：以后 回复体力 3 档、
#    以及可能的其它重演出同形）。`session.js` 只认"有没有人要求暂停 + 原因串"。
# 行为（3 / 4 档冻住、1 / 2 档照走、作废 / 换局解除）归烟测 `U-DMG-14*`。
# ---------------------------------------------------------------------------


def test_the_playback_hold_is_a_registry_not_a_hardcoded_damage_tier() -> None:
    session = _strip_js_comments(_SESSION_JS.read_text(encoding="utf-8"))
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))

    assert re.search(r"^const PLAYBACK_HOLD_POLL_MS = 120;$", session, re.M), (
        "暂停期间的轮询间隔必须是 120ms 的具名常量（与演出的错开 120ms 只是同值巧合）"
    )
    # 用户 2026-11-10（票 09）：**上限取消**——3 / 4 档在播期间不许"等够久就放行"，也不许在
    # 暂停路径里读墙钟（墙钟 = 上限的实现方式，留个口子就会被重新加回来）。
    for gone in (
        "PLAYBACK_HOLD_MAX_MS", "playbackHoldExpired", "playbackHoldAbandoned",
        "playbackHoldTimeouts", "playback_hold_timeout", "data-playback-hold-timeouts",
        "playbackHoldStartedAt",
    ):
        assert gone not in session, f"暂停上限必须整体移除（票 09）：{gone}"
    wake = _js_function(session, "stepPlaybackWhenFree")
    for clock in ("stageNow", "Date.now", "performance.now"):
        assert clock not in wake, f"没有上限就不该在暂停路径里读墙钟（票 09）：{clock}"
    assert "console.warn" not in wake, "超时告警随上限一起删掉（票 09）"

    # 登记表：任何脚本都能登记一条只读判据；重名就地替换，取首条非空原因。
    register = _js_function(session, "registerPlaybackHold")
    assert "playbackHoldProbes[name] = probe;" in register, (
        "登记就落在排播侧的那张表里（同名就地替换）"
    )
    reason = _js_function(session, "playbackHoldReason")
    assert "Object.keys(playbackHoldProbes)" in reason, "判据表是唯一的问答处（逐条问过去）"
    assert "return String(reason);" in reason, (
        "命中就返回**原因串**（实机 / 烟测读数用），排播侧不解读它"
    )
    assert "playbackHoldProbes[name]();" in reason, "每次被问都重读判据（不缓存在排计时器那一刻）"

    # 唤醒体：先问判据再生效，暂停 / 超时 / 放空三条分支都在这一处。
    wake = _js_function(session, "stepPlaybackWhenFree")
    assert wake.index("playbackHoldReason()") < wake.index("stepPlayback(false)"), (
        "每次被唤醒都要**重新读**判据，再决定推不推进（不是在排计时器那一刻算一次）"
    )
    assert "schedulePlaybackStep(PLAYBACK_HOLD_POLL_MS)" in wake, (
        "仍要暂停 ⇒ 走**同一个**排程口再等一轮（不另抄一行 setTimeout）"
    )
    # 唤醒体只有两条分支：放行 / 继续等（票 09 删掉了第三条"到点放弃"）。
    assert wake.count("stepPlayback(false)") == 1, (
        "暂停分支不许自己推进记录：唯一放行点在判据为空那一支"
    )
    schedule = _js_function(session, "schedulePlaybackStep")
    assert "window.setTimeout(stepPlaybackWhenFree" in schedule, (
        "排下一步只排这一个唤醒体（暂停门在它的开头）"
    )

    # 读数：通用一份（页面根）、伤害侧一份（覆盖层）。两份都读 DOM，不开 DevTools 作用域。
    mark = _js_function(session, "markPlaybackHold")
    assert 'setAttribute("data-playback-hold"' in mark, (
        "排播侧把「为什么暂停」写进 `<html data-playback-hold>`（与 `?audiotest` 的 data-audio 同姿态）"
    )
    assert mark.count("setAttribute(") == 1, "暂停读数只有原因串一条（票 09 删掉了计数）"
    damage_mark = _js_function(damage_fx, "damageFxMark")
    assert 'setAttribute("data-damage-fx-hold"' in damage_mark, (
        "伤害侧在覆盖层上标「我在要求暂停」（实机 / 烟测一眼读）"
    )
    for name in ("flushPlayback", "finishPlayback"):
        assert "resetPlaybackHold()" in _js_function(session, name), (
            f"{name} 要连暂停状态与读数一起收掉（否则换局 / 冲刷后读数挂在页面上）"
        )

    # 缝的方向：session.js 不读伤害层的在播表、也不认档位；伤害侧只登记一条只读判据。
    assert "damagePlays" not in session, (
        "session.js 不许读伤害层的在播表：判据由登记表给（票 07 的通用口）"
    )
    assert "damageFxPlaybackHold" not in session, (
        "session.js 连伤害侧判据的名字都不该认识（按名直呼就等于写死了伤害这一个来源）"
    )
    assert "DAMAGE_FX_HOLD_MIN_VARIANT" not in session, (
        "档位阈值住伤害层；排播侧不许出现任何档位号"
    )
    hold = _js_function(damage_fx, "damageFxPlaybackHold")
    assert "damagePlays" in hold and "damageQueue" in hold, (
        "判据读在播表**与排队**（票 08 起重演出串行：队列没播完窗口就没结束）"
    )
    assert "damageFxVariantOf(" in hold, "档位换算读唯一的口（damageFxVariantOf）"
    assert "DAMAGE_FX_HOLD_MIN_VARIANT" in hold, "档位阈值读具名常量"
    assert re.search(r"^const DAMAGE_FX_HOLD_MIN_VARIANT = 3;$", damage_fx, re.M), (
        "3 / 4 档才要暂停（1 / 2 档 1.5 / 1.65s 窗口短，普通伤害不该被冻住）"
    )
    assert damage_fx.count('registerPlaybackHold("damage", damageFxPlaybackHold);') == 1, (
        "伤害侧只在文件末尾登记一条；同名重复登记会就地替换（页面里本文件只加载一遍）"
    )
    # 登记是**加载时**的一次动作，所以清单次序就是这条缝的前提（缺了要喊，不能悄悄失效）。
    srcs = _script_srcs()
    assert srcs.index("session.js") < srcs.index("damage-fx.js"), (
        "damage-fx.js 在加载时就调 registerPlaybackHold ⇒ session.js 必须排在它之前"
    )
    assert "没有排播侧的 registerPlaybackHold" in damage_fx, (
        "排播侧缺失时要喊一声（否则切了脚本次序 ⇒ 暂停悄悄失效，没人看见）"
    )
    assert "registerPlaybackHold" not in _strip_js_comments(
        _EFFECTS_JS.read_text(encoding="utf-8")
    ), "动效层不参与回放暂停（它没有要冻住记录流的重演出）"


def test_delay_button_titles_describe_the_new_five_step_range() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    for button_id in ("btn-delay", "btn-r-delay"):
        tag = re.search(rf'<button\b[^>]*\bid="{button_id}"[^>]*>', html)
        assert tag is not None, f"index.html 里找不到 #{button_id}"
        assert "0.03–0.3" in tag.group(0), (
            f"#{button_id} 的 title 必须写新的 0.03–0.3 秒五档：{tag.group(0)}"
        )


# ---------------------------------------------------------------------------
# U4-04：阶段 / 回合飘字（spec D10）
#
# 机械的三半：
# 1. **层与飘字**：整壳覆盖、不吃指针、裁在壳内；层级夹在技能名飘字（16）与飞行器（18）
#    之间（弹窗 60 仍在最上）。尺寸 / 内边距 / 圆角走设计单位（`--dsu`），不新造光晕（D12）。
# 2. **建法**：层由 `anim.js` 动态建出（不动 `index.html`）；寿命读**同一份** `animConfig`
#    （`phase_float_ms`，内置缺省 1200），启动时只调一次 `animLoadConfig()`。
# 3. **钩子**：`stepPlayback` 在重绘之前调一次 `animPlanPhase(record)`，与
#    `animPlanFlight(record)` 相邻两行（CODING_STANDARDS §4：直接比函数体里的位置）。
# 行为（六个标签 / 锚点 / 夹边 / 不占步长 / 与技能飘字共存）归烟测 `U4-04-*`。
# ---------------------------------------------------------------------------


def test_anim_js_builds_the_phase_layer_and_reuses_the_single_ini_load() -> None:
    """层由 `anim.js` 建（不改 index.html）；寿命读同一份 `animConfig`，不第二次载入 ini。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="t-anim-phase"' not in html, "阶段飘字层应由 anim.js 动态建出，不进 index.html"
    anim = _strip_js_comments(_ANIM_JS.read_text(encoding="utf-8"))
    assert 'id = "t-anim-phase"' in anim, "anim.js 必须建出稳定的层 id #t-anim-phase"
    assert 'className = "anim-phase-layer"' in anim, "层必须带 class=anim-phase-layer"
    assert "PHASE_FLOAT_LABELS" in anim, "六个阶段标签应是 anim.js 里的一张表（D10）"
    assert "phase_float_ms" in anim, "寿命必须读 animConfig.phase_float_ms"
    assert anim.count("animLoadConfig();") == 1, (
        "阶段飘字不得第二次载入 ini：复用启动时的那一次 animLoadConfig()"
    )
    assert re.search(r"phase_float_ms:\s*1200", anim), "内置缺省 phase_float_ms 必须是 1200"


def test_session_playback_plans_the_phase_float_next_to_the_flight_hook() -> None:
    """`stepPlayback` 里 `animPlanPhase(record)` 恰好一处，与 `animPlanFlight(record, …)` 相邻。"""
    text = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(text)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    assert body.count("animPlanPhase(") == 1, (
        f"stepPlayback 里的阶段飘字入口应只有一处：{body.count('animPlanPhase(')}"
    )
    lines = [line.strip() for line in body.splitlines()]
    flight_at = [index for index, line in enumerate(lines) if "animPlanFlight(" in line]
    phase_at = [index for index, line in enumerate(lines) if "animPlanPhase(record)" in line]
    assert len(flight_at) == 1 and len(phase_at) == 1, (
        f"两个动效入口各应有一处：flight={flight_at} phase={phase_at}"
    )
    assert phase_at[0] == flight_at[0] + 1, (
        "阶段飘字必须与飞行层**相邻**规划（同一处、同一时机）："
        f"flight@{flight_at[0]} phase@{phase_at[0]}"
    )
    # 锚点与上一条同源：只认前缀，不认尾部括号（入口现在带第 4 个实参 `now`）。
    delta = body.find("applyEffectDelta(record, state.effectCards")
    phase = body.find("animPlanPhase(record)")
    assert delta >= 0 and phase > delta, "飘字规划必须在 applyEffectDelta 之后（与飞行层同一时机）"
    assert phase < body.find("applyLiveDelta(record"), "飘字必须在重绘之前规划（读旧布局的锚点）"
    assert phase < body.find("renderTable()"), "飘字必须在 renderTable 之前规划"


# ---------------------------------------------------------------------------
# U4-05：弃牌堆面板（spec D11）
#
# 机械的两半：
# 1. **顶栏与挂载**：「弃牌 N」是 button（计数口仍是内层 `#t-discard`，顶栏顺序 /
#    样式不变）；面板有自己的窗口 + 遮罩 + 标题 + 关闭按钮。`#t-modal-backdrop`
#    仍是那个**没有** click 的暗化层（U2 的固定断言），"点背景 = 关闭"只属于这里。
# 2. **读取方**：面板正文从与表体**同一份**视图画（`tableViewForRender()`），挂在
#    `renderTable()` 末尾自动重画；牌面只读（`cardFaceNode(..., { static: true })`），
#    不读来源座位 / 区域。
# 行为（行数 / 倒序 / 空态 / 关闭出口 / live 数据源 / 自动刷新）归 `ui_smoke`。
# ---------------------------------------------------------------------------

_MODAL_JS = STATIC_DIR / "modal.js"
_TABLE_JS = STATIC_DIR / "table.js"


def test_discard_panel_has_its_own_button_backdrop_and_modal_mount() -> None:
    """顶栏按钮 + 独立遮罩 + 独立窗口；旧 `#t-modal-backdrop` 的点击语义不被改写。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    button = re.search(
        r'<button\b[^>]*\bid="btn-discard"[^>]*>(?P<body>.*?)</button>', html, re.S)
    assert button is not None, "index.html 里缺少顶栏按钮 #btn-discard（D11）"
    assert re.search(r'\btype="button"', button.group(0)), (
        f"#btn-discard 必须是 type=\"button\"（不提交表单）：{button.group(0)}"
    )
    assert 'id="t-discard"' in button.group("body"), (
        "计数口必须仍是内层 #t-discard（renderTable 只写这个 span）"
    )

    topbar = html[html.index('id="table-topbar"'):html.index('id="table-stage"')]
    order = ["t-deck", "btn-discard", "t-discard", "btn-settings",
             "nav-lobby", "nav-table", "nav-replay"]
    positions = [topbar.index(f'id="{name}"') for name in order]
    assert positions == sorted(positions), (
        "顶栏右端顺序必须保持 牌堆 / 弃牌 / 设置 / 导航三键："
        f"{dict(zip(order, positions))}"
    )

    backdrop = re.search(r'<div\b[^>]*\bid="t-discard-backdrop"[^>]*>', html)
    assert backdrop is not None, "index.html 里缺少弃牌堆自己的遮罩 #t-discard-backdrop"
    modal = re.search(r'<div\b[^>]*\bid="t-discard-modal"[^>]*>', html)
    assert modal is not None, "index.html 里缺少弃牌堆面板 #t-discard-modal"
    assert re.search(r'class="[^"]*\bmodal\b', modal.group(0)), (
        f"面板必须复用 modal.js 的壳（.modal / .modal-window CSS）：{modal.group(0)}"
    )
    for node_id in ("t-discard-title", "t-discard-close", "t-discard-body"):
        assert re.search(rf'\bid="{node_id}"', html), f"index.html 里缺少 #{node_id}"
    body = re.search(r'<div\b[^>]*\bid="t-discard-body"[^>]*>', html)
    assert body is not None and re.search(r'class="[^"]*\bmodal-body\b', body.group(0)), (
        "面板正文必须复用 .modal-body（可滚正文）"
    )
    assert html.index('id="t-discard-backdrop"') < html.index('id="t-discard-modal"'), (
        "遮罩必须在窗口之前（窗口压在遮罩上）"
    )

    modal_js = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))
    assert '$("btn-discard")' in modal_js and re.search(
        r'addEventListener\("click", openDiscardPanel\)', modal_js), (
        "modal.js 必须把 #btn-discard 接到 openDiscardPanel"
    )
    assert '$("t-discard-backdrop")' in modal_js and re.search(
        r'addEventListener\("click", closeDiscardPanel\)', modal_js), (
        "弃牌堆自己的遮罩必须接 click → closeDiscardPanel"
    )
    assert '$("t-discard-close")' in modal_js and re.search(
        r'addEventListener\("click", closeDiscardPanel\)', modal_js), (
        "关闭按钮必须接 closeDiscardPanel"
    )
    assert not re.search(r'\$\("t-modal-backdrop"\)\.addEventListener\(', modal_js), (
        "#t-modal-backdrop 必须保持没有 click（U2 断言：点背景不是询问弹窗 / 详情的出口）"
    )
    assert "discardPanelOpen" in modal_js, "开合状态必须住 modal.js（U4-05 的裁定）"


def test_discard_panel_reads_the_table_view_and_refreshes_from_render_table() -> None:
    """正文读 `tableViewForRender().snapshot.discard`；`renderTable()` 末尾自动重画。"""
    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))
    render_panel = re.search(
        r"function renderDiscardPanel\(\) \{(?P<body>.*?)\n\}", table, re.S)
    assert render_panel is not None, "table.js 里找不到 renderDiscardPanel()"
    body = render_panel.group("body")
    assert "tableViewForRender()" in body, (
        "面板必须与表体读同一份视图（回放期 = live view，其余 = 权威视图）"
    )
    assert re.search(r"snapshot\.discard", body), "面板必须读 snapshot.discard"
    assert re.search(r"cardFaceNode\(card, \{ static: true \}\)", body), (
        "每行必须是只读牌面（cardFaceNode(card, { static: true })），不接点击"
    )
    assert re.search(r"\.reverse\(\)", body), "时间倒序 = 反转 snapshot 的置入序"

    render_table = re.search(r"function renderTable\(\) \{(?P<body>.*?)\n\}", table, re.S)
    assert render_table is not None, "table.js 里找不到 renderTable()"
    table_body = render_table.group("body")
    assert table_body.count("renderDiscardPanel();") == 1, (
        "renderTable 末尾必须恰好调一次 renderDiscardPanel()（关着时 no-op，不轮询）"
    )
    assert table_body.index("renderDiscardPanel();") > table_body.index("renderSkills(view);"), (
        "自动刷新的接缝必须在 renderTable 的末尾"
    )


# ---------------------------------------------------------------------------
# U4-06（spec D13）：判定 / 装备槽放得下四字牌名；用户 2026-11-07 起装备槽有牌时不写槽名，
# qunying 票 08 起**判定槽有牌时也不写「判定」**（用户 2026-11-22 第三轮：「转」与「判定」
# 挤在一格里看不清）。
# ---------------------------------------------------------------------------
# 1258px 视口（--dsu = 0.786）下：对手装备槽内容宽 ≈ 36 设计单位（侧栏 100 的两列），
# 四字牌名 @10 = 40 ⇒ 必须允许折行（两行 = 22 设计单位）；判定槽内容宽 ≈ 21（侧栏三等分），
# 四字牌名折两行 @9。hero-portraits 票 03 把 7 格改成 3 + 2 + 2
# 三行铺满之后，槽高不再写死（36 / 42、自己的 52 / 60 都删了），改由行的 flex 均分：
# 对手每行 ≈ (188 − 10 − 8) / 3 ≈ 56.7、自己 ≈ (238 − 16 − 12) / 3 = 70，都比旧预算宽。
# 槽名与牌名都在 DOM 里（`tests/support/ui_smoke.mjs` 的 U1-02h2 / U4-06e / Q08-*），
# 这里钉不靠 tooltip 的机械条件。


def test_mini_slot_labels_are_drawn_only_on_empty_slots() -> None:
    """槽名**只画在空槽**：装备槽（用户 2026-11-07）+ 判定槽（qunying 票 08，2026-11-22）。

    装备槽有牌时不写武器 / 防具 / 攻马 / 防马；判定槽有牌时不写「判定」——用户第三轮裁定
    原文「对于已有判定牌的判定槽，不显示"判定"二字，现在"转"太挤了看不清」。空槽照旧写。
    行为断言在 `tests/support/ui_smoke.mjs` 的 U1-02h2 / U4-06e / Q08-01；这里钉源码里的
    分支形状，防止"顺手把 label 又挂回满槽"。
    """
    seat_view = _strip_js_comments((STATIC_DIR / "seat-view.js").read_text(encoding="utf-8"))
    node = re.search(r"function miniSlotNode\(options\) \{(?P<body>.*?)\n\}", seat_view, re.S)
    assert node is not None, "seat-view.js 里找不到 miniSlotNode()"
    body = node.group("body")
    assert "if (!card) node.appendChild(label);" in body, (
        "槽名的挂载条件必须只剩「空槽」（判定槽有牌时也不写「判定」）"
    )
    assert "judge || !card" not in body, (
        "不许退回「判定槽常显」的旧条件（qunying 票 08 [G1]）"
    )
    assert body.count("node.appendChild(label)") == 1, (
        "槽名只能有这一个挂载点（多一处就会在满槽上画出来）"
    )
    empty_branch = body.find("if (!card) {")
    assert empty_branch >= 0, "空槽分支必须存在（票 26 起它还要给坐骑槽补本侧读数）"
    assert body.find("node.appendChild(label)") < empty_branch, (
        "空槽仍要画出槽名（判定 / 武器 / 防具 / 攻马 / 防马）"
    )
    assert 'const mount = slot === "horse_offense" || slot === "horse_defense";' in body, (
        "坐骑槽的判据必须只按这两个槽名（票 26 的牌名例外）"
    )
    assert "if (!mount) {" in body, (
        "坐骑槽不画牌名（票 26：坐骑槽只画花色点数 + 本侧读数）"
    )
    assert 'label.textContent = judge ? "判定" : EQUIP_SLOT_LABELS[slot] || "空"' in body, (
        "槽名的文字必须来自「判定」/ 装备槽标签（不新建一份映射）"
    )


def test_selectable_cards_share_one_pickable_class_on_the_table_and_in_hand() -> None:
    """qunying 票 08 [G2] / [G3]：**此刻能点**的牌高亮，一个类管两张面。

    用户 2026-11-22 第三轮：「不可选择的卡牌都置灰了，同时也让能选择的卡牌绘制高亮（尤其是
    场上的可选择的卡牌…）」。牌桌槽位由 `miniSlotNode` 的 `face.selectable` 给类，手牌面由
    `interaction.js:cardChip` 的 `usable` 给类（手牌 = `cardFace().selectable`，回放期恒
    false）——同一个 `.is-pickable`，样式只有 `style.css` 一处。置灰项保持 `.dis`、**不加**
    这个类；无询问 / 静态牌两边都不算。行为断言：`tests/support/ui_smoke.mjs` 的
    Q08-02…Q08-05。
    """
    seat_view = _strip_js_comments((STATIC_DIR / "seat-view.js").read_text(encoding="utf-8"))
    node = re.search(r"function miniSlotNode\(options\) \{(?P<body>.*?)\n\}", seat_view, re.S)
    assert node is not None, "seat-view.js 里找不到 miniSlotNode()"
    slot_body = node.group("body")
    assert "if (face.selectable) node.classList.add(\"is-pickable\");" in slot_body, (
        "牌桌槽位的可点态必须按 face.selectable 给 .is-pickable"
    )
    assert "else node.classList.add(\"dis\");" in slot_body, (
        "点不动的槽位必须照旧置灰（.dis），且与高亮互斥"
    )
    assert seat_view.count('"is-pickable"') == 1, (
        "槽位的高亮类只能有一个挂载点（样式与判据都不许分叉）"
    )

    # 手牌面：类挂在 `cardChip`（手牌 / 舞台共用那一份卡面工厂），判据是调用方给的
    # `usable`——**不是** `cardFaceNode` 自己按"非静态"猜一个（那样所有弹窗牌面都会被点亮，
    # 而它们的可点态各有各的形状，本票不替它们裁决）。
    interaction = _strip_js_comments((STATIC_DIR / "interaction.js").read_text(encoding="utf-8"))
    chip = re.search(
        r"function cardChip\((?P<signature>.*?)\) \{(?P<body>.*?)\n\}", interaction, re.S)
    assert chip is not None, "interaction.js 里找不到 cardChip()"
    assert "usable = true" in chip.group("signature"), (
        "cardChip 的第四个参数必须是 usable（手牌 = cardFace().selectable）"
    )
    assert 'if (!isStatic && usable !== false) node.classList.add("is-pickable");' in chip.group("body"), (
        "手牌面必须按 usable 给同一个 .is-pickable"
    )
    assert interaction.count('"is-pickable"') == 1, (
        "手牌的高亮类只能有一个挂载点"
    )
    card_view = _strip_js_comments((STATIC_DIR / "card-view.js").read_text(encoding="utf-8"))
    assert '"is-pickable"' not in card_view, (
        "卡面工厂不自己判可点：判据来自调用方的 usable，别在 cardFaceNode 里再猜一份"
    )

    # 样式住一处：两条规则都给出可见的描边 / 外晕，且与 `.dis` 的置灰相对（不是隐藏）。
    slot_pickable = _css_rule(".mini-slot.is-pickable")
    assert re.search(r"box-shadow:[^;]*var\(--accent\)", slot_pickable), (
        f"场上可点槽位必须有可见的高亮环：{slot_pickable}"
    )
    card_pickable = _css_rule(".card.face.is-pickable")
    assert re.search(r"border-color:\s*var\(--accent\)", card_pickable), card_pickable
    # 2026-11-30 实机验收两轮：环**必须是 outset**（`0 0 0 Npx`）——
    # ① `inset` 阴影画在子孙之下，被绝对定位的 `.card-art` 整圈盖掉（"卡牌高亮框不见了"）；
    # ② `outline` + 负 offset 虽画在子孙之上，但贴在卡图那圈深色画框上，2px 细线在实机上读不出来。
    # 卡图恰好贴满盒子，outset 环的内沿 = 卡图外沿 ⇒ 既清楚又不留空。
    assert re.search(r"box-shadow:\s*0 0 0 \d+px var\(--accent\)", card_pickable), (
        f"可点卡面的环必须是 outset 阴影（0 0 0 Npx --accent）：{card_pickable}"
    )
    assert "inset" not in card_pickable, (
        f"环不能用 inset（会被卡图盖住）：{card_pickable}"
    )
    assert re.search(r"box-shadow:[^;]*rgba", card_pickable), (
        f"可点卡面还要有外晕（不能只改底色）：{card_pickable}"
    )

    # 用户 2026-12-07 验收口径（hand-stack 票 03）：不可用 = **不透明置灰**，但灰度档
    # 用**改动前那一档**（卡面 `grayscale(.4) contrast(.92)`，不是全黑白 `grayscale(1)`）；
    # 半透明（opacity .42 / .4）去掉。仍是 `.dis` 这一个机制，不新增类。
    for selector in (".mini-slot.dis", ".card.face.dis"):
        body = _css_rule(selector)
        assert re.search(r"filter:\s*grayscale\(\.4\)", body), (
            f"{selector} 置灰必须用改动前那一档 filter: grayscale(.4)：{body}"
        )
        if selector == ".card.face.dis":
            assert re.search(r"contrast\(\.92\)", body), (
                f"{selector} 的灰度档还要带 contrast(.92)（原样）：{body}"
            )
        opacity = re.search(r"opacity:\s*([0-9.]+)", body)
        assert opacity is None or float(opacity.group(1)) == 1.0, (
            f"{selector} 不许半透明（opacity 缺失或 1）：{body}"
        )
        assert re.search(r"cursor:\s*not-allowed", body), body

    # 牌桌皮肤（battle-ui.css）覆盖同名规则：真正生效的那两条也必须同一档灰度、不半透明。
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    for selector in ("#table-shell .mini-slot.dis", "#table-shell .card.face.dis"):
        match = re.search(rf"{re.escape(selector)}\s*\{{(?P<body>[^}}]*)\}}", battle)
        assert match is not None, f"battle-ui.css 里找不到 {selector}"
        body = match.group("body")
        assert re.search(r"filter:\s*grayscale\(\.4\)", body), (
            f"{selector} 必须 filter: grayscale(.4)（改动前那一档）：{body}"
        )
        if selector.endswith(".card.face.dis"):
            assert re.search(r"contrast\(\.92\)", body), (
                f"{selector} 的灰度档还要带 contrast(.92)（原样）：{body}"
            )
        opacity = re.search(r"opacity:\s*([0-9.]+)", body)
        assert opacity is None or float(opacity.group(1)) == 1.0, (
            f"{selector} 不许半透明（opacity 缺失或 1）：{body}"
        )

    # 次序：可点态是**常亮底**，选中 / 已选（`.sel` / `.picked`）必须排在它后面压过去。
    order = [selector for selector, _body in _css_rules()]
    for highlight, selected in (
        (".mini-slot.is-pickable", ".mini-slot.sel"),
        (".mini-slot.is-pickable", ".mini-slot.picked"),
        (".card.face.is-pickable", ".card.face.sel"),
        (".card.face.is-pickable", ".card.face.picked"),
    ):
        assert order.index(highlight) < order.index(selected), (
            f"{highlight} 必须排在 {selected} 之前（选中 / 已选的高亮压过可点态）"
        )


def test_skill_bar_is_a_three_by_six_grid_of_equal_cells_with_name_only() -> None:
    """报障（2026-11-01）：技能按钮区放不下，技能一多就"显示不全"。

    旧形态是 `display:flex; flex-wrap:wrap`：按钮按名字宽度自己撑、逐行换行，面板只有
    10.5% 宽 ⇒ 技能多起来后面的被挤出可视区。现在钉死成**固定 3 列 × 6 行**的等大网格
    （用户口径：这一块要显示 3×6）：
      * 列宽 `repeat(3, minmax(0, 1fr))`、行高 `repeat(6, minmax(0, 1fr))` ⇒ 每格等宽等高；
      * `min-width: 0` 是省略号的前提（网格项默认 `min-width:auto`，长内容会顶宽列）；
      * 格子里**只放技能名**（前 4 个字，超出省略）：`.kind` 副行在这里隐藏，
        `renderSkills` 用 `shortSkillName` 截断名字（完整名字走 `aria-label` / `title`）。
    """
    bar = _css_rule("#t-skills")
    assert re.search(r"display:\s*grid", bar), f"技能区必须是网格：{bar}"
    assert re.search(r"grid-template-columns:\s*repeat\(3, minmax\(0, 1fr\)\)", bar), (
        f"列数钉死 3 列、等宽：{bar}"
    )
    assert re.search(r"grid-template-rows:\s*repeat\(6, minmax\(0, 1fr\)\)", bar), (
        f"行数钉死 6 行、等高（3×6 = 18 格）：{bar}"
    )
    assert re.search(r"overflow-y:\s*auto", bar), "超过 18 条要能滚动，而不是被裁掉"
    assert not re.search(r"flex-wrap:\s*wrap", bar), (
        f"网格路线不再用 flex 换行（换行会按名字宽度撑格子）：{bar}"
    )

    cell = _css_rule("#t-skills .skill")
    assert re.search(r"min-width:\s*0", cell), f"省略号的前提被拿掉了：{cell}"
    assert re.search(r"width:\s*100%", cell) and re.search(r"height:\s*100%", cell), (
        f"每格必须填满自己的网格单元（等大）：{cell}"
    )
    assert re.search(r"overflow:\s*hidden", cell), cell
    assert re.search(r"font-size:\s*calc\(\d+ \* var\(--dsu\)\)", cell), (
        f"字号走设计单位（随壳宽缩放）：{cell}"
    )
    kind_line = _css_rule("#t-skills .skill .kind")
    assert re.search(r"display:\s*none", kind_line), (
        f"类别 / 徽标副行在按钮格子里隐藏（只显示技能名）：{kind_line}"
    )

    # 截断住 `renderSkills`：名字走 `shortSkillName`，副行仍在节点里（读屏 / 悬停不丢信息）。
    table_js = _strip_js_comments((STATIC_DIR / "table.js").read_text(encoding="utf-8"))
    render = re.search(r"function renderSkills\(view\) \{(?P<body>.*?)\n\}", table_js, re.S)
    assert render is not None, "table.js 里找不到 renderSkills()"
    body = render.group("body")
    assert "shortSkillName(skill.name)" in body, (
        "按钮上的名字必须过 shortSkillName（前 4 个字 + 省略号）"
    )
    # 2026-12-04：副行不再用 innerHTML 拼，改成建节点 + appendChild（DOM 垫片没有 append），
    # CSS 仍然把它 display:none —— 节点在、文字不在格子里。
    assert 'kindNode.className = "kind"' in body, (
        "`.kind` 副行仍要下发（CSS 隐藏它，而不是 JS 删掉它）"
    )
    assert "button.appendChild(kindNode)" in body, (
        "`.kind` 副行仍要挂进按钮（读屏 / aria-label 的载体）"
    )
    assert 'button.setAttribute("aria-label"' in body, (
        "截断之后完整名字 / 类别 / 徽标必须进 aria-label（读屏与悬停读得到）"
    )

    core_js = _strip_js_comments((STATIC_DIR / "core.js").read_text(encoding="utf-8"))
    helper = re.search(r"function shortSkillName\(name\) \{(?P<body>.*?)\n\}", core_js, re.S)
    assert helper is not None, "core.js 里找不到 shortSkillName()"
    assert "SKILL_NAME_MAX_CHARS = 4" in core_js, "截断长度必须是 4 个字（用户口径）"
    assert "Array.from" in helper.group("body"), (
        "按**字**切（Array.from），不按 UTF-16 码元——代理对不会被切一半"
    )


# ---------------------------------------------------------------------------
# 票 08（B-ui / 票 02 §4.2 B7–B8）：展示武将牌的选项弹窗 = 选择型外壳的**新正文段**
# ---------------------------------------------------------------------------


def _js_function(source: str, name: str) -> str:
    """取一个顶层函数的正文（产品脚本的函数都以行首 `}` 收尾）。"""
    match = re.search(rf"function {name}\((?P<args>[^)]*)\) \{{(?P<body>.*?)\n\}}", source, re.S)
    assert match is not None, f"找不到函数 {name}()"
    return match.group("body")


def _function_definition_order(
    source: str, names: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """按**源码里的出现位置**返回这些顶层函数的真实次序，以及缺失的那些。

    `[name for name in 期望表 if re.search(...)]` 那种写法是**从期望表过滤**：把文件里的函数
    顺序重排它照样绿——`CODING_STANDARDS.md` §4「断次序的断言不许先把次序归一化」正是禁止这个。
    这里排序键取源码下标，比较的就是次序本身。
    """
    found: list[tuple[int, str]] = []
    missing: list[str] = []
    for name in names:
        at = source.find(f"function {name}(")
        if at < 0:
            missing.append(name)
        else:
            found.append((at, name))
    return [name for _at, name in sorted(found)], missing


def test_the_hero_card_dialog_is_a_new_body_section_of_the_choice_shell() -> None:
    """新 DOM 形状的静态部分（行为归 `ui_smoke.mjs`，真浏览器归票面「复现配方」）。

    票 08 的硬约束是**只加正文段**（后续票各加自己的种类名）：

    - 本票不新增外壳：展示武将牌这一步判成 `choice`（第七条 / 第八条由后续票加）；
    - 判据只看载荷形状：`isShowHeroCardStep` 读 `pending.hero_card`（不认技能 id）；
      `hero_id=null` 的"这一次没有武将牌"也有这个键 ⇒ 仍进弹窗，只是不画武将块；
    - 新正文段的节点 / 类名：`.hero-card`（段）→ `.hero-card-sub`（第 k/m 张）+
      `.hero-card-block`（势力徽记 / `.hero-name` / 体力点数条）+ 逐行
      `.hero-card-row`（`.hero-card-desc` 原文、置灰 `.dis`）。形状参照
      `seat-view.js:heroBlockNode`，点数条因此**复用** `hpBarNode`；
    - 标题读既有技能名（`context.name` 优先、`build_skills` 的同一 `skill_id` 兜底），
      不新增标题键；正文里没有「放弃」（这一步没有 Pass）。
    """
    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))

    kinds = re.search(r"const DIALOG_KINDS = Object\.freeze\(\{(?P<body>.*?)\}\)", modal, re.S)
    assert kinds is not None, "modal.js 里找不到 DIALOG_KINDS"
    keys = re.findall(r"^\s*(\w+):\s*\"", kinds.group("body"), re.M)
    assert keys == [
        "arrange", "choice", "unknown", "reveal", "suit", "distribution",
        # jie-feng-batch2 票 01a：多选勾选面（界夏侯渊【神速】「至多三项」）——第七条。
        "multiChoice",
        # huo-shenzhugeliang 票 02：武将牌上的牌点选（星牌弹窗）——第八条。
        "heroPick",
        # lei-shenganning 票 93：两行观看手牌（上行目标 / 下行自己，四色各一）——第九条。
        "watchTwoRows",
        # shan-baozuoci 票 05：技能外观组件（化身）——第十条。它不是"又一种选项壳"：
        # 载荷里带 `appearance` 才走到它，正文是一个**两行面**（化身牌 + 技能全文）。
        "avatar",
    ], (
        "票 08 只加正文段（展示武将牌复用 choice）；第七条由 jie-feng-batch2 票 01a 加"
        "（多选勾选面）；第八条由 huo-shenzhugeliang 票 02 加（武将牌上的牌点选）；"
        "第九条由 lei-shenganning 票 93 加（两行观看手牌）；"
        f"第十条由 shan-baozuoci 票 05 加（技能外观组件 · 化身）：{keys}"
    )

    predicate = _js_function(modal, "isShowHeroCardStep")
    assert 'pending.kind !== "SELECT_OPTION"' in predicate, (
        f"武将牌正文段只属于选项询问：{predicate}"
    )
    assert "pending.hero_card" in predicate, (
        f"判据必须读载荷的 hero_card（不认技能 id）：{predicate}"
    )
    assert re.search(r"isShowHeroCardStep\(pending\)\) return DIALOG_KINDS\.choice", modal), (
        "stepDialogKind 必须把展示武将牌这一步判成既有 choice 外壳"
    )

    title = _js_function(modal, "heroCardTitle")
    assert "pending.context" in title and "context.name" in title, (
        f"标题优先读 query_context 的技能名：{title}"
    )
    assert "skill_id === skillId" in title or "item.skill_id === skillId" in title, (
        f"没有 context（409 裸 Query / 合成载荷）时退回 build_skills 的同一 skill_id：{title}"
    )
    assert '"选择"' in title, "两个来源都没有时退回中性文案，不留空标题"
    assert re.search(r"isShowHeroCardStep\(pending\)\) return heroCardTitle\(pending\)", modal), (
        "选择型的标题分支必须接上 heroCardTitle（不新增标题键）"
    )

    content_mode = _js_function(modal, "applyDialogContentMode")
    assert re.search(
        r"kind === DIALOG_KINDS\.choice && isShowHeroCardStep\(pending\)", content_mode
    ), f"applyDialogContentMode 必须只为展示武将牌加新正文段：{content_mode}"
    assert "renderHeroCardBody(pending)" in content_mode, content_mode
    assert re.search(r"body\.appendChild\(options\)", content_mode), (
        "新正文段画进共享的 #t-options 后仍整体搬进 #t-dialog-body（不改正文归属）"
    )

    render = _js_function(modal, "renderHeroCardBody")
    assert '"hero-card"' in render, f"新正文段的根节点类名 .hero-card：{render}"
    assert '"hero-card-sub"' in render, f"副标题「第 k/m 张」：{render}"
    assert "heroCardBlockNode(card)" in render, "有武将牌时画武将块"
    assert "heroCardRowNode(pending, row)" in render, "逐行画选项（顺序 = option_details 顺序）"
    assert "pending.option_details" in render, (
        f"选项行读服务端派生的 option_details（不自己拼技能名 / 描述）：{render}"
    )
    assert "放弃" not in render and "Pass" not in render, (
        "正文段不画「放弃」：这一步没有 Pass（右端的收起由既有 choice 判据负责）"
    )

    block = _js_function(modal, "heroCardBlockNode")
    assert '"hero-card-block"' in block and '"hero-card-head"' in block, block
    assert "kingdom" in block and "kingdom_label" in block, (
        f"势力徽记 = .kingdom + 服务端 kingdom_label：{block}"
    )
    assert '"hero-name"' in block and "card.name" in block, (
        f"名称读服务端下发的 name：{block}"
    )
    assert "hpBarNode({ hp: hpMax, hp_max: hpMax })" in block, (
        "体力点数条复用 seat-view.js:heroBlockNode 的同一形状（hp_max/hp_max）："
        f"{block}"
    )
    assert "hero-card-desc" not in block, "武将块**不含**技能清单（技能在下面的选项行里）"

    row = _js_function(modal, "heroCardRowNode")
    assert '"hero-card-row' in row, row
    assert '"hero-card-desc"' in row and "row.description" in row, (
        f"技能行要画描述正文（服务端原文、不截断）：{row}"
    )
    assert '"hero-card-row dis"' in row, f"置灰行画 .dis：{row}"
    assert "node.disabled = disabled" in row, f"置灰行同时 disabled：{row}"
    assert re.search(
        r"if \(disabled\) \{.*?return node;\s*\}\s*node\.addEventListener\(\"click\"",
        row,
        re.S,
    ), f"置灰行**不接** click（可点行才绑处理器）：{row}"
    # qunying 票 04：一击提交的行要把**被点的节点**一起交出去——选择型弹窗靠它当场画
    # 统一的 `.is-selected`（请求结束再摘），没有重绘可等。
    assert "submitDialogChoice(pending, index, node)" in row, (
        f"可点行 = 选中 legal_actions 里那条候选（一击提交；节点交给选中态）：{row}"
    )
    assert "dialogChoiceIndex(pending, choice)" in row, (
        "候选下标从 legal_actions 里按 choice 找（置灰项不在候选里）；查找口与外观组件的"
        "技能行共用一处（`dialogChoiceIndex`，票 05 收口重复谓词）"
    )

    # CSS：新正文段的类名都要有自己的规则；描述不截断（没有 line-clamp / ellipsis）。
    section = _css_rule(".hero-card")
    assert re.search(r"display:\s*flex", section), f"正文段竖向铺：{section}"
    sub = _css_rule(".hero-card-sub")
    assert re.search(r"font-size:", sub) and re.search(r"color:\s*var\(--dim\)", sub), (
        f"副标题是弱化的一行：{sub}"
    )
    block_rule = _css_rule(".hero-card-block")
    assert re.search(r"border", block_rule), f"武将块要有自己的框（与座位块同形）：{block_rule}"
    name_rule = _css_rule(".hero-card .hero-name")
    assert re.search(r"font-size:", name_rule), (
        f"`.seat .hero-name` 的样式不覆盖弹窗，名称要自己的字号：{name_rule}"
    )
    row_rule = _css_rule(".hero-card-row")
    assert re.search(r"text-align:\s*left", row_rule), f"选项行左对齐：{row_rule}"
    assert re.search(r"cursor:\s*pointer", row_rule), f"可点行显示可点：{row_rule}"
    dis_rule = _css_rule(".hero-card-row.dis")
    assert re.search(r"cursor:\s*not-allowed", dis_rule), f"置灰行不可点：{dis_rule}"
    desc_rule = _css_rule(".hero-card-desc")
    assert re.search(r"white-space:\s*pre-wrap", desc_rule), (
        f"描述按原文换行铺（不截断）：{desc_rule}"
    )
    assert "line-clamp" not in desc_rule and "text-overflow" not in desc_rule, (
        f"描述不许省略 / 截断：{desc_rule}"
    )


# ---------------------------------------------------------------------------
# 票 93（lei-shenganning）：两行观看手牌的静态判据
# ---------------------------------------------------------------------------


def test_the_two_row_watch_face_reads_the_shape_and_max_per_suit_from_the_payload() -> None:
    """行为归 `ui_smoke.mjs`（票 93-W1..W14 / B1 / B2），这里只钉静态判据：

    - `DIALOG_KINDS` 的第八种 `watchTwoRows`，`stepDialogKind` 只加一条分支；
    - 判据读载荷形状：`SELECT_CARDS` + `spec.max_per_suit` + 恰好两个座位（含自己）；
      正常面的观看授予证据 = `revealed` 非空 **或** 服务端显式标记 `dialog`（非应答者的
      `revealed` 已被抹空，§3 B4）；空槽位只认显式标记（凑不出四色的空选择面，fail-closed）；
    - 置暗 / 上限**复用**涉猎的 `suitSlotState`，它读 `spec.max_per_suit`——前端不写死
      "同花色一张"（票面 §2.2 / DoD）；提交下限读 `spec.total`；
    - 空面 / 重复槽位的两句提示**只写一份**（`WATCH_EMPTY_MESSAGE` /
      `WATCH_DUPLICATE_MESSAGE`，`pending.js:refreshSubmit` 与步骤提示共用）；
    - 正文 = 两行（`.watch-row`，行序目标在上、自己在下）+ `cardFaceNode`（自带 `tags`）；
      空选择面画 `revealed` 的整副手牌；行内横向滚动（`flex-wrap: nowrap`）。
    """
    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))
    reveal = _strip_js_comments((STATIC_DIR / "reveal.js").read_text(encoding="utf-8"))
    pending = _strip_js_comments((STATIC_DIR / "pending.js").read_text(encoding="utf-8"))

    predicate = _js_function(modal, "isWatchTwoRowsStep")
    assert 'pending.kind !== "SELECT_CARDS"' in predicate, predicate
    assert "spec.max_per_suit" in predicate, f"判据读面自己的花色上限：{predicate}"
    assert "seats.size !== 2" in predicate, f"两行 = 恰好两个座位：{predicate}"
    assert "seats.has(Number(pending.actor))" in predicate, (
        f"两行里必须有一行是自己的手牌：{predicate}"
    )
    assert "pending.dialog === DIALOG_KINDS.watchTwoRows" in predicate, (
        f"空选择面只认服务端显式标记（fail-closed）：{predicate}"
    )
    assert "(pending.revealed || []).length" in predicate, (
        f"正常面仍要观看授予的证据（revealed 非空或显式标记）：{predicate}"
    )
    assert re.search(
        r"isWatchTwoRowsStep\(pending\)\) return DIALOG_KINDS\.watchTwoRows", modal
    ), "stepDialogKind 必须在涉猎 / 亮牌之前加这一条分支"

    suit_state = _js_function(reveal, "suitSlotState")
    assert "max_per_suit" in suit_state, (
        f"置暗 / 上限读服务端 spec.max_per_suit，不写死：{suit_state}"
    )
    toggle = _js_function(reveal, "toggleWatchPick")
    assert "suitSlotState(pending, index)" in toggle, (
        f"点选 / 置灰复用涉猎那一份（不另写一套）：{toggle}"
    )

    required = _js_function(reveal, "watchRequiredCount")
    assert "spec" in required and "total" in required, (
        f"提交下限读 spec.total，不写死：{required}"
    )
    assert "WATCH_DEFAULT_TOTAL" in required, (
        f"缺省兜底也要是一个具名常量（当前面的 4 张），不在函数体里裸写：{required}"
    )

    render = _js_function(reveal, "renderWatchRows")
    assert '"watch-row"' in render, f"两行各自一个 .watch-row 段：{render}"
    assert '"data-watch-row"' in render, "行角色写进 data-watch-row（测垫片按它找行）"
    assert "cardFaceNode(" in render, "牌面走 cardFaceNode（tags 由它照画）"
    assert "unknownSlotNode()" in render, "非应答者的槽位画「?」、不接 click"
    assert "suitSlotState(pending, index)" in render, render
    assert "toggleWatchPick(pending, index)" in render, "点牌 = 切换选中（不是一击提交）"
    assert "row.entries" in render and "row.cards" in render, (
        "正常面读槽位、空选择面读 revealed 的整副手牌"
    )

    rows = _js_function(reveal, "watchRows")
    assert "revealed" in rows, f"空选择面的整副手牌来自 revealed：{rows}"
    assert '"target"' in rows and '"self"' in rows, "行角色 = 目标 / 自己"
    assert "Number(pending.actor)" in rows, "自己那一行按询问者认"
    assert "return [{" in rows, (
        "空选择面仍要返回上行的行数据（非应答者牌面被抹空时只留行标签，不能整个不画）："
        f"{rows}"
    )

    # 文案只住一处：两句提示都是常量，`pending.js:refreshSubmit` 与步骤提示都读它们。
    assert 'const WATCH_EMPTY_MESSAGE = "凑不出四种花色' in reveal, reveal
    assert 'const WATCH_DUPLICATE_MESSAGE = "选择面里出现了重复的牌' in reveal, reveal
    assert "WATCH_EMPTY_MESSAGE" in pending and "WATCH_DUPLICATE_MESSAGE" in pending, (
        "页脚 t-choice 与步骤提示必须读同一组常量（不各写一份文案）"
    )
    assert reveal.count("凑不出四种花色") == 1, (
        "空面文案在产品脚本里只允许出现在常量定义那一处"
    )

    hint = _js_function(reveal, "watchRowsHint")
    assert "WATCH_EMPTY_MESSAGE" in hint, f"空选择面必须明说只能放弃：{hint}"
    assert "已选" in hint, f"提示条给已选计数：{hint}"

    rule = _css_rule(".watch-row .cards")
    assert re.search(r"flex-wrap:\s*nowrap", rule), f"行内不换行：{rule}"
    assert re.search(r"overflow-x:\s*auto", rule), f"超过一屏横向滚动：{rule}"


def test_the_self_panel_ships_the_flipped_layer_node() -> None:
    """lin-batch2 票 04（用户 2026-11-08 签）：自己的武将块带与环上座位同一套翻面蒙灰层。

    环上的层由 `seat-view.js:flippedLayerNode` 在 `heroBlockNode` 里**动态**建出；自己的
    底部面板是**常驻静态节点**（与 `#t-self-chain` / `#t-self-dead` 同姿态），故节点必须在
    `index.html` 里、且默认 `hidden` —— 渲染时只切 `hidden`（`table.js:renderSelfSeat`）。
    三态（横置虚线 / 翻面蒙灰 / 阵亡牌）按 z-index 分层，互不遮挡。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    block = html[html.index('id="t-self-hero"'):html.index('id="t-self-zones"')]
    tag = re.search(r'<div\b[^>]*\bid="t-self-flipped"[^>]*>', block)
    assert tag is not None, "自己的武将块里缺少翻面蒙灰层 #t-self-flipped"
    assert re.search(r'class="flipped-layer"', tag.group(0)), tag.group(0)
    assert re.search(r"\bhidden\b", tag.group(0)), tag.group(0)
    assert re.search(r'title="[^"]*翻面', tag.group(0)), tag.group(0)
    assert (
        html.index('id="t-self-chain"')
        < html.index('id="t-self-flipped"')
        < html.index('id="t-self-dead"')
    ), "翻面层应排在横置虚线之后、阵亡牌之前（三态 CSS 分层互不遮挡）"


def test_the_table_hero_blocks_use_the_cropped_portrait_layer() -> None:
    """2026-12-04 用户改判（原 hero-portraits 票 08 的「牌桌不出立绘」作废）：

    牌桌武将块**要**立绘，而且是**局部放大的特写**；取景在开局页调、按武将以
    `localStorage['sgs.heroCrops.v1']` 保持。判据四条：

    1. `index.html` 自己的武将块里有 `#t-self-portrait.hero-portrait`，排在上下边框带**之前**
       （立绘在底、带子压在它上面）；
    2. 环上 / 自己的武将块都调 `core.js:applyHeroPortrait`（不是首页 / 详情用的
       `fillPortraitBox`——那两个落点仍恰好两处）；
    3. `core.js` 是特写参数的唯一读写口（`HERO_CROP_KEY` / `heroCropFor` / `saveHeroCrop` /
       `applyHeroPortrait`），`lobby.js` 有开局页的「特写」入口与拖动 / 缩放绑定；
    4. 样式住 `battle-ui.css`：`.hero-portrait` 用 `background-size` + `background-position`
       （不靠 transform 缩放），缺图走 `data-empty` + 姓氏单字。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    markup = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    tag = re.search(r'<div\b[^>]*\bid="t-self-portrait"[^>]*>', markup)
    assert tag is not None, "自己的武将块缺少立绘层 #t-self-portrait"
    assert 'class="hero-portrait"' in tag.group(0), tag.group(0)
    assert markup.index('id="t-self-portrait"') < markup.index('class="hb-frame hb-top"'), (
        "立绘层必须排在上下边框带之前（DOM 在底，z-index 分层）"
    )

    seat = (STATIC_DIR / "seat-view.js").read_text(encoding="utf-8")
    assert "applyHeroPortrait(portrait, heroNameOf(player, view))" in seat, (
        "环上的武将块必须调 core.js 的立绘口"
    )
    assert 'block.setAttribute("data-portrait"' in seat, "武将块要标有图 / 无图"
    table = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    assert "applyHeroPortrait(portrait, heroName)" in table, (
        "自己的武将块必须调 core.js 的立绘口"
    )
    assert 'selfHero.setAttribute("data-portrait"' in table, "自己的武将块要标有图 / 无图"

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    for needle in (
        "HERO_CROP_KEY",
        "function heroCropFor",
        "function saveHeroCrop",
        "function applyHeroPortrait",
        "background-image",
        "HERO_CROP_DEFAULT",
    ):
        assert needle in core, f"core.js 缺少特写参数口：{needle}"
    lobby = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    for needle in ("renderLobbyCrop", "lobbyCropPointerMove", "lobbyCropWheel", "saveHeroCrop"):
        assert needle in lobby, f"开局页缺少特写调整：{needle}"

    # 2026-12-05 用户选 A：源图不够大时按源图像素封顶——请求倍率照存，`--crop-zoom` 写的是
    # 有效倍率；读数（请求 → 实际 + 源图宽）走同一条纯函数，牌桌与开局页预览各读各的读数。
    for needle in (
        "function heroCropEffectiveZoom",
        "function heroCropReadoutText",
        "heroPortraitNaturalWidth(path)",
        'heroPortraitStyleSet(box, "--crop-zoom", String(effective))',
        '"data-crop-zoom"',
    ):
        assert needle in core, f"core.js 缺少特写封顶口：{needle}"
    assert "heroCropReadoutText(value, zoom, natural)" in lobby, (
        "开局页特写读数必须走 core.js:heroCropReadoutText（封顶时写出请求 → 实际）"
    )

    # `fillPortraitBox` 仍是首页 / 详情两个落点；牌桌走 `applyHeroPortrait`，不混用。
    call_sites: dict[str, int] = {}
    call_re = re.compile(r"(?<!function )fillPortraitBox\s*\(")
    for path in sorted(STATIC_DIR.glob("*.js")):
        count = len(call_re.findall(path.read_text(encoding="utf-8")))
        if count:
            call_sites[path.name] = count
    assert call_sites == {"lobby.js": 1, "hero-detail.js": 1}, (
        f"造图的两个落点必须仍恰好两处：首页 + 详情：{call_sites}"
    )

    css = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    assert "#table-shell .hero-portrait" in css
    assert "background-size: calc(var(--crop-zoom" in css, "特写必须用 background-size 取景"
    assert "background-position: var(--crop-x" in css, "特写必须用 background-position 取景"
    assert 'content: attr(data-initial)' in css, "缺图要有姓氏单字的纸色回退"
    assert "transform" not in css.split("#table-shell .hero-portrait", 1)[1].split("}", 1)[0], (
        "特写层不许用 transform 缩放（会重采样发糊）"
    )


def test_the_hero_crop_cap_reference_width_matches_the_self_seat_css() -> None:
    """2026-12-05 用户选 A：特写按**源图像素**封顶（`core.js:heroCropEffectiveZoom`）。

    封顶要一个「框宽」——三种特写面（牌桌自己 / 环上对手 / 开局页预览）里取**最宽的那一档**
    （牌桌自己的武将块）：它够 1:1，小面自然也不会被放大，而且三处共用同一个有效倍率 ⇒ 同一
    张源图在牌桌与开局页预览上取景一致。这个宽由两条 CSS 决定，JS 只存换算后的 183.08：

    * `.seat.self` 宽 330 dsu（`style.css`）；
    * `.self .side-block` 占 44.52%（武将块 = 剩下的 55.48%）⇒ 330 × 55.48% = 183.08 dsu。

    `--dsu` 的设计画布宽（1600）也一并钉住——参考框宽的 CSS px 数 = 壳宽 × 183.08 / 1600。
    任一条 CSS 改了口径而 JS 没跟上，这条会红，不会悄悄封错档。
    """
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    seat = re.search(r"\.seat\.self\s*\{[^}]*flex:\s*0 0 calc\(([\d.]+) \* var\(--dsu\)\)", style)
    assert seat is not None, "找不到 `.seat.self` 的座位宽（330 dsu）"
    side = re.search(r"\.self \.side-block\s*\{[^}]*flex:\s*0 0 ([\d.]+)%", style)
    assert side is not None, "找不到 `.self .side-block` 的分隔比例（44.52%）"
    design = re.search(r"--dsu:\s*calc\(100cqw / ([\d.]+)\)", style)
    assert design is not None, "找不到 `--dsu` 的设计画布宽"

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    constant = re.search(r"const HERO_CROP_REFERENCE_DSUS = ([\d.]+);", core)
    assert constant is not None, "core.js 缺少封顶参考宽 HERO_CROP_REFERENCE_DSUS"
    design_constant = re.search(r"const HERO_CROP_DESIGN_WIDTH = ([\d.]+);", core)
    assert design_constant is not None, "core.js 缺少设计画布宽 HERO_CROP_DESIGN_WIDTH"
    assert float(design_constant.group(1)) == float(design.group(1)), (
        f"设计画布宽与 `--dsu` 对不上：JS={design_constant.group(1)} CSS={design.group(1)}"
    )

    want = float(seat.group(1)) * (1 - float(side.group(1)) / 100)
    assert abs(float(constant.group(1)) - want) < 0.01, (
        "封顶参考宽与 CSS 对不上："
        f"JS={constant.group(1)} CSS={seat.group(1)}×(1−{side.group(1)}%)={want:.2f}"
    )


# ---------------------------------------------------------------------------
# damage-fx 票 05：前端消费 —— 覆盖层、队列 / 排播、座位矩形映射
#
# 机械的四半：
# 1. **覆盖层**：`index.html` 的 `#t-damage-fx` 铺满牌桌壳、不吃指针、层级夹在飞行层
#    （18）与弹窗（60）之间；可见 canvas 归共享层 `#t-fx-stage`（fx-layer-merge 票 01），
#    CSS 只负责铺满。
# 2. **触发点**：只有 `seq` 游标——`stepPlayback` 里紧挨 `fireSkillEventsThrough(record.seq)`
#    的下一行；`applyLiveDelta` / `commitView` 里**没有**（硬约束：不许在回放派生里触发）。
# 3. **排播口径**：相邻错开 120ms、同时在播上限 3 条、只挂 `NORMAL`（spec §演出口径）。
# 4. **两处 fx-core 缺口**（票 04 收口时登记的）：飘字用服务端 `amount` 而不是档位；
#    座位矩形换算成舞台坐标（`u` / 航线 / 两张牌的落点），且**缺省舞台逐字节不变**。
#
# 行为（层寿命 / 错开 / 上限 / 版式作废）归烟测 `U-DMG-01..06`。
# ---------------------------------------------------------------------------

def _layer_z_index(selector: str) -> int:
    found = re.search(r"z-index:\s*(\d+)", _css_rule(selector))
    assert found is not None, f"{selector} 里找不到 z-index：{_css_rule(selector)}"
    return int(found.group(1))


def test_damage_fx_playback_is_scheduled_from_the_seq_cursor_with_the_spec_numbers() -> None:
    """票面 §1 / §4：队列进 `applyView`、触发点紧挨技能事件、口径 120ms / 按属性的 cap。

    票 09 起排播住 `damage-fx.js`：常量与 `startDamagePlay` / `finishDamagePlay` 从那里读，
    触发点与清场仍在 `session.js`（调用方）。

    票 02 起"同时在播上限 3 条"不是常量的全部故事：生效值按属性读 `anim.ini` 的并发表。
    这里只钉两件机械事实——**缺省常量仍是 3**、cap 在**调用时**才解析（键表 / 钳制 / 分属性
    归 `test_the_concurrency_cap_is_read_per_nature_from_anim_ini`）。
    """
    damage_fx = _DAMAGE_FX_JS.read_text(encoding="utf-8")
    effects = _EFFECTS_JS.read_text(encoding="utf-8")
    session = _SESSION_JS.read_text(encoding="utf-8")

    assert re.search(r"^const DAMAGE_FX_STAGGER_MS = 120;$", damage_fx, re.M), (
        "相邻开演错开 120ms（spec §演出口径）"
    )
    assert re.search(r"^const DAMAGE_FX_CONCURRENCY = 3;$", damage_fx, re.M), (
        "缺省 cap 仍是 3：并发表缺键 / 非数字时回退到它（生效值按属性读 anim.ini）"
    )
    assert "animTiming(" in _js_function(damage_fx, "damageFxCapFor"), (
        "cap 的读取入口唯一（damageFxCapFor）且**调用时**才解析 anim.ini"
    )
    assert re.search(r"^const DAMAGE_FX_CAP_MIN = 1;$", damage_fx, re.M), (
        "钳制范围 1–8：0 / 负数 → 1（票 02）"
    )
    assert re.search(r"^const DAMAGE_FX_CAP_MAX = 8;$", damage_fx, re.M), "> 8 → 8（票 02）"
    assert re.search(r'^const DAMAGE_FX_NATURE = "NORMAL";$', damage_fx, re.M), (
        "无属性的规范名（null / 缺字段也是它；家族表用它当 NORMAL 的键）"
    )

    apply_view = _js_function(session, "applyView")
    assert "body.damage_events" in apply_view, "applyView 必须把载荷收进队列"
    assert "state.damageEvents" in apply_view, "队列住 state.damageEvents"

    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    skill = body.find("fireSkillEventsThrough(record.seq)")
    damage = body.find("fireDamageEventsThrough(record.seq)")
    assert skill >= 0 and damage > skill, (
        "伤害演出必须挂在**同一条 seq 游标**上，且紧挨技能事件的下一行（票面 §1）"
    )
    assert ";" not in body[skill + len("fireSkillEventsThrough(record.seq)") : damage].replace(
        "fireSkillEventsThrough(record.seq);", ""
    ).replace(";", ""), "两行之间不留别的语句（只有注释）"
    for name in ("applyLiveDelta", "commitView"):
        assert "fireDamageEventsThrough" not in _js_function(session, name), (
            f"{name} 里不许触发伤害演出（触发点只能是 seq 游标）"
        )

    # 换局清场（票 09）：原来藏在 `effects.js:clearTransientEffects` 的最后两行——那是
    # 「动效 → 伤害」的反向钩子；现在由换局的调用方 `commitView` 显式说。
    # 结构断言读**剥掉注释**的源码：注释里提到旧调用点不算调用点。
    effects_code = _strip_js_comments(effects)
    clear = _js_function(effects_code, "clearTransientEffects")
    assert "clearDamageFx()" not in clear, (
        "动效层不许再调伤害层的清理（票 09 的反向钩子已挪到 session.js:commitView）"
    )
    assert "state.damageEvents" not in clear, "伤害队列不归动效层清"
    commit = _js_function(session, "commitView")
    assert "clearTransientEffects();" in commit, "换局先发动效层自己的清理"
    assert "clearDamageFx();" in commit, "换局必须连同伤害覆盖层一起摘掉（票 05 的硬约束）"
    assert "state.damageEvents = []" in commit, (
        "换局清空队列（照 state.skillEvents 的姿态）；顺序不敏感，但必须同一处"
    )

    # 版式重检（票 09）：由重绘的调用方说，且**在**动效层的座位补类之后（原来住在
    # `syncTransientEffects` 里）。
    sync = _js_function(effects_code, "syncTransientEffects")
    assert "damageDropStalePlays()" not in sync, (
        "动效层不许再调伤害层（票 09）：版式重检挪到 table.js:renderTable"
    )
    table = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    render = _js_function(table, "renderTable")
    assert "damageDropStalePlays();" in render, (
        "renderTable 重建座位后要按矩形判一次：版式变了就摘层（别演在半空）"
    )
    assert render.index("syncTransientEffects();") < render.index("damageDropStalePlays();"), (
        "版式重检排在座位补类之后（座位节点必须先建好，矩形才是新的）"
    )
    window_actions = _js_function(damage_fx, "startDamagePlay")
    assert "damageFxTiming(nature, plan.variant)" in window_actions, (
        "时长从 anim.ini 那一份搬过来（按属性取字段表），不在 JS 里硬编码"
    )
    assert "setTimeout(() => finishDamagePlay(play), play.duration)" in window_actions, (
        "摘层用 create() 返回的 duration 定时，不靠 rAF 自然停（票 04 的交接）"
    )
    assert "fx.draw(" not in _js_function(damage_fx, "finishDamagePlay"), (
        "摘层不靠再画一帧"
    )


_DAMAGE_FX_STAGE_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const calls = [];
/* 画字的**实际位置**：`drawNumber` 是 translate 到字心再 fillText(0,0)，故要跟一下原点
 * （`save` / `restore` 成栈；`scale` / `rotate` 不改原点）。R3 的验收要靠它把
 * "分析出来的包围盒"与"真的画到哪"对上。 */
let origin = { x: 0, y: 0 };
const originStack = [];
const gradient = { addColorStop() {} };
/* 属性要**真的**记下来：`effects.js` 的牌桌档靠"有没有全屏不透明填充"判，
 * 而那是 `fillStyle` / `globalCompositeOperation` 决定的（方法调用看不出来）。 */
const props = { globalCompositeOperation: "source-over", globalAlpha: 1, fillStyle: "" };
const ctx = new Proxy({}, {
  get(_target, prop) {
    if (prop in props) return props[prop];
    if (prop === "measureText") return () => ({ width: 10 });
    if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
    if (prop === "save") return () => { originStack.push({ ...origin }); };
    if (prop === "restore") return () => { origin = originStack.pop() || { x: 0, y: 0 }; };
    if (prop === "setTransform") return () => { origin = { x: 0, y: 0 }; };
    if (prop === "translate") {
      return (x, y) => { origin.x += Number(x) || 0; origin.y += Number(y) || 0; };
    }
    if (prop === "fillText" || prop === "strokeText") {
      return (text) => calls.push({ op: prop, text, font: props.font, x: origin.x, y: origin.y });
    }
    if (prop === "drawImage") {
      return (image, ...args) => calls.push({ op: "drawImage", w: image && image.width, args });
    }
    if (prop === "fillRect") {
      return (_x, _y, w, h) => calls.push({
        op: "fillRect", w, h, fill: props.fillStyle,
        composite: props.globalCompositeOperation, alpha: props.globalAlpha,
      });
    }
    return () => {};
  },
  set(_target, prop, value) { props[prop] = value; return true; },
});
const makeCanvas = () => ({ width: 0, height: 0, getContext: () => ctx });
const context = vm.createContext({
  __calls: calls,
  console, Date, JSON, Object, Array, Number, String, Math, isFinite, parseInt,
  document: { createElement: () => makeCanvas() },
  Path2D: class { moveTo() {} lineTo() {} closePath() {} },
});
context.globalThis = context;
context.window = context;
vm.runInContext(readFileSync("tools/sgs_web/static/fx-core.js", "utf8"), context,
                { filename: "fx-core.js" });

const report = vm.runInContext(`(() => {
  const stage = {
    src: { cx: 620, cy: 360, w: 230, h: 320 },
    dst: { cx: 1080, cy: 360, w: 230, h: 320 },
  };
  const timing1 = {
    damage_fx_1_total: 1500, damage_fx_1_flight: 130,
    damage_fx_1_impact: 330, damage_fx_1_fade: 700,
  };
  const timing4 = {
    damage_fx_4_total: 2100, damage_fx_4_flight: 110,
    damage_fx_4_impact: 340, damage_fx_4_fade: 950,
  };
  const draw = (opts, at) => {
    __calls.length = 0;
    const fx = SgsDamageFX.create(document.createElement("canvas"), opts);
    fx.draw(at);
    return { fx, calls: __calls.slice() };
  };
  const cards = (calls) => calls.filter((call) => call.op === "drawImage" && call.w !== 1920);
  /** 全屏填充（铺满 1920×1080 的那一张）：牌桌档一次都不许有"不透明"的。 */
  const fullScreen = (calls) => calls.filter(
    (call) => call.op === "fillRect" && call.w >= 1920 && call.h >= 1080);

  /* 票 06：命中后 1ms 那一帧。刀痕的长度 cutLen = max(3, floor(111 × k))、
   * k = eOut(age / 0.15) ⇒ 命中后约 1.8ms 内 cutLen 只有 3；命中白闪的 0.16s 窗口也从
   * 这一帧算起。两件事都靠这一帧读。包一层 try/catch：修前这里会抛 TypeError，要把那句
   * 错误当**读数**带回去，而不是让整份探针 exit 非零（那样红的信息只剩 stderr 一行）。 */
  const impactFrame = (opts) => {
    __calls.length = 0;
    try {
      const fx = SgsDamageFX.create(document.createElement("canvas"), opts);
      fx.draw(fx.timeline.IMPACT + 0.001);
      return { calls: __calls.slice(), error: null };
    } catch (error) {
      return { calls: [], error: String((error && error.message) || error) };
    }
  };
  /** 白色整屏填充（命中白闪 / 屏闪亮帧）：fillStyle 是 rgba(255,255,255,…) 或 #ffffff。 */
  const whiteFullScreen = (calls) => fullScreen(calls).filter((call) => {
    const fill = String(call.fill).toLowerCase();
    return /^rgba?\\(\\s*255\\s*,\\s*255\\s*,\\s*255/.test(fill) || fill === "#ffffff";
  });
  /** 只认命中白闪那一笔（postProcess 的 rgba(255,255,255,…)）；3 / 4 点档的灰阶屏闪
   *  亮帧是 #ffffff + globalAlpha，两套效果在读数上分开。 */
  const hitFlashOnly = (fills) => fills.filter(
    (call) => String(call.fill).toLowerCase().startsWith("rgba(255,255,255,"));
  const tableImpact = {};
  for (const id of [1, 2, 3, 4]) {
    const frame = impactFrame({ variant: id, profile: "game", dpr: 1, stage, bare: true });
    const white = whiteFullScreen(frame.calls);
    tableImpact[id] = { error: frame.error, white, hitFlash: hitFlashOnly(white) };
  }
  // 导出档（bare: false）：12 秒链的冻结面，1 点档的白闪照旧。
  const exportImpact = impactFrame({ variant: 1, dpr: 1 });
  const exportWhite = whiteFullScreen(exportImpact.calls);

  // 参考舞台（不传 stage / amount / bare）：素材库那条链的回归钉。
  const plain = draw({ variant: 1, dpr: 1 }, 0.70);
  // 牌桌档：只出特效（不画纸底 / 样例武将牌），飘字仍是服务端真实值。
  const bare1 = draw({
    variant: 1, profile: "game", timing: timing1, amount: 3, dpr: 1, stage, bare: true,
  }, 0.80);
  // 实机验收 R2 的**真机读数**：武将块约 250×240 CSS px、覆盖层约 660×371 CSS px、dpr 1.5。
  // 牌桌档的坐标就是覆盖层的 CSS px，故几何直接按这两块算（不再有 1920→目标 的缩小）。
  const screenStage = {
    src: { cx: 180, cy: 190, w: 250, h: 240 },
    dst: { cx: 480, cy: 190, w: 250, h: 240 },
  };
  // 派发者真机读数：体力条（.hp-bar）在牌高的 34.7%~42.3% 之间 ⇒ 下沿 101.5px。
  const hpBar = { top: 0.347 * 240, bottom: 0.423 * 240 };
  const screen = draw({
    variant: 1, profile: "game", timing: timing1, amount: 1, dpr: 1.5,
    stage: screenStage, bare: true, view: { width: 660, height: 371 },
    numberKeepOut: hpBar.bottom,
  }, 0.80);
  // 大牌桌（1920 宽、武将块 630×600）：构图比例应跟着牌走，不受落屏下限牵动。
  const big = draw({
    variant: 1, profile: "game", timing: timing1, amount: 1, dpr: 1,
    stage: { src: { cx: 400, cy: 500, w: 630, h: 600 }, dst: { cx: 1400, cy: 500, w: 630, h: 600 } },
    bare: true, view: { width: 1920, height: 1080 },
  }, 0.80);
  // 评审修复：无来源（source == null）的"从画面外飞入"形状——覆盖层把来源矩形整块挪到
  // 画面左外（cx = -dst.w / 2 - 200，与 effects.js:damageFxPlanFor 同形）。这里读解出来的
  // 航线起点 stage.a.x，看它是不是真的在画面外。
  const view660 = { width: 660, height: 371 };
  const onscreen = draw({
    variant: 1, profile: "game", timing: timing1, amount: 1, dpr: 1, bare: true,
    view: view660, stage: screenStage,
  }, 0.80);
  const offstage = draw({
    variant: 1, profile: "game", timing: timing1, amount: 1, dpr: 1, bare: true,
    view: view660,
    stage: {
      src: {
        cx: -screenStage.dst.w / 2 - 200, cy: screenStage.dst.cy,
        w: screenStage.dst.w, h: screenStage.dst.h,
      },
      dst: screenStage.dst,
    },
  }, 0.80);

  // 牌高的扫掠（R3 的两条不变式必须在任何牌高下都成立，不只是真机那一档）：
  const sweep = [];
  for (const h of [60, 87, 105, 150, 240, 400, 644]) {
    const w = Math.round(h * 0.75);
    const base = {
      variant: 1, profile: "game", timing: timing1, amount: 1, dpr: 1, bare: true,
      view: { width: 800, height: 700 },
      stage: { src: { cx: 200, cy: 350, w, h }, dst: { cx: 600, cy: 350, w, h } },
    };
    // 一次不带硬线（走兜底比例），一次带 DOM 硬线（体力条下沿 = 42.3% 牌高）
    for (const [kind, keepOut] of [["fallback", null], ["hpBar", 0.423 * h]]) {
      const opts = { ...base };
      if (keepOut !== null) opts.numberKeepOut = keepOut;
      sweep.push({ h, kind, hpBarBottom: keepOut, metrics: SgsDamageFX.create(
        document.createElement("canvas"), opts).metrics });
    }
  }
  // 牌桌：座位矩形 + 服务端的真实伤害值（7 点仍按 4 档演）
  const tuned = draw({
    variant: 4, profile: "game", timing: timing4, amount: 7, dpr: 1, stage,
  }, 0.50);
  // 4 点档的屏闪 + 劈屏窗口：素材库档会铺纸底 / 黑缝 / 整屏去色，牌桌档一样都不许有
  const plain4 = draw({ variant: 4, profile: "game", timing: timing4, amount: 3, dpr: 1 }, 0.39);
  const bare4 = draw({
    variant: 4, profile: "game", timing: timing4, amount: 3, dpr: 1, stage, bare: true,
  }, 0.39);

  const texts = (calls) => calls.filter((call) => call.op === "fillText").map((call) => call.text);
  /** 飘字那一笔的**实际字号**（font = '700 <N>px …'），用来看落屏是否 1:1。 */
  const numberFont = (calls, text) => {
    const hit = calls.filter(
      (call) => call.op === "fillText" && call.text === text && /\\d+px/.test(String(call.font)));
    if (!hit.length) return null;
    return Number(/(\\d+(?:\\.\\d+)?)px/.exec(String(hit[hit.length - 1].font))[1]);
  };
  /** 画到画布上的最后一笔某个文案的位置（字心）。 */
  const drawnAt = (calls, text) => {
    const hit = calls.filter((call) => call.op === "fillText" && call.text === text);
    return hit.length ? { x: hit[hit.length - 1].x, y: hit[hit.length - 1].y } : null;
  };
  const fallback = SgsDamageFX.create(document.createElement("canvas"), { variant: 2, dpr: 1 });
  const degenerate = SgsDamageFX.create(document.createElement("canvas"), {
    variant: 1, dpr: 1, stage: { src: { w: 0, h: 0 } },
  });

  return JSON.stringify({
    plain: {
      stage: plain.fx.stage, number: plain.fx.number, duration: plain.fx.duration,
      bare: plain.fx.bare, cards: cards(plain.calls).map((call) => call.args),
      width: plain.fx.width, height: plain.fx.height,
      numberOffset: plain.fx.numberOffset, metrics: plain.fx.metrics,
    },
    bare: {
      stage: bare1.fx.stage, number: bare1.fx.number, duration: bare1.fx.duration,
      bare: bare1.fx.bare, draws: bare1.calls.filter((call) => call.op === "drawImage").length,
      cards: cards(bare1.calls).length, texts: texts(bare1.calls),
      fullScreen: fullScreen(bare1.calls),
    },
    bare4: { fullScreen: fullScreen(bare4.calls), cards: cards(bare4.calls).length },
    plain4: { fullScreen: fullScreen(plain4.calls) },
    hitFlash: {
      table: tableImpact,
      exportOne: {
        error: exportImpact.error, white: exportWhite, hitFlash: hitFlashOnly(exportWhite),
      },
    },
    tuned: {
      stage: tuned.fx.stage, number: tuned.fx.number, duration: tuned.fx.duration,
      timeline: tuned.fx.timeline, cards: cards(tuned.calls).map((call) => call.args),
      texts: texts(tuned.calls),
    },
    screen: {
      width: screen.fx.width, height: screen.fx.height,
      stage: screen.fx.stage, metrics: screen.fx.metrics, bare: screen.fx.bare,
      numberOffset: screen.fx.numberOffset, duration: screen.fx.duration,
      numberFont: numberFont(screen.calls, "-1"),
      numberDraw: drawnAt(screen.calls, "-1"),
      hpBar: hpBar,
      cardTop: screen.fx.stage.dst.cy - screen.fx.stage.dst.h / 2,
      floor: SgsDamageFX.COMPOSITION_FLOOR, screenMin: SgsDamageFX.SCREEN_MIN,
    },
    sweep: sweep,
    onscreen: { stage: onscreen.fx.stage },
    offstage: { stage: offstage.fx.stage },
    big: { stage: big.fx.stage, metrics: big.fx.metrics, floor: SgsDamageFX.COMPOSITION_FLOOR },
    fallback: { number: fallback.number, bare: fallback.bare, numberOffset: fallback.numberOffset },
    degenerate: degenerate.stage,
  });
})()`, context);
process.stdout.write(report);
"""


@pytest.fixture(scope="module")
def damage_fx_stage_probe() -> dict:
    """真 `fx-core.js`（node vm）跑一遍：座位矩形映射 + `amount` 飘字 + 参考舞台不变。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "damage_fx_stage_probe.mjs"
        probe.write_text(_DAMAGE_FX_STAGE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"damage-fx 座位探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_damage_fx_number_comes_from_the_server_amount(damage_fx_stage_probe: dict) -> None:
    """票面 §6.1：档位只决定强度，飘字画**服务端**的 `amount`（`amount ≥ 5` 仍按 4 档演）。"""
    probe = damage_fx_stage_probe
    assert probe["tuned"]["number"] == "-7", (
        f"7 点伤害要画 -7（档位封顶在 4 档，数字不封顶）：{probe['tuned']['number']}"
    )
    assert "-7" in probe["tuned"]["texts"], (
        f"真的画到了画布上：{sorted(set(probe['tuned']['texts']))[:8]}"
    )
    assert probe["tuned"]["duration"] == pytest.approx(2.1), "4 点档的时长仍来自 anim.ini"
    assert probe["tuned"]["timeline"]["DURATION"] == pytest.approx(2.1)
    assert probe["fallback"]["number"] == "-2", (
        "不传 amount ⇒ 与参考实现一致（该档的 dmg）"
    )
    assert probe["plain"]["number"] == "-1"
    assert probe["plain"]["bare"] is False, "缺省不是牌桌档：素材库 / 截图仍是完整舞台"
    assert probe["bare"]["number"] == "-3", "牌桌档（bare）的飘字同样用服务端 amount"


def test_the_damage_fx_stage_maps_the_two_seat_rects_without_touching_the_export_chain(
    damage_fx_stage_probe: dict,
) -> None:
    """票面 §6.2：两张牌的矩形换成量出来的座位矩形，画布铺满、内部缩放；缺省舞台不变。"""
    probe = damage_fx_stage_probe
    plain = probe["plain"]
    assert plain["duration"] == 12, "export 档的 12 秒链一字不动"
    assert plain["stage"]["src"] == {"cx": 520, "cy": 545, "w": 460, "h": 644}
    assert plain["stage"]["dst"] == {"cx": 1400, "cy": 545, "w": 460, "h": 644}
    assert plain["stage"]["u"] == 1
    assert plain["stage"]["a"] == {"x": 752, "y": 582}
    assert plain["stage"]["b"] == {"x": 1332, "y": 516}
    assert plain["cards"] == [
        [216, 149, 608, 792],
        [1096, 149, 608, 792],
    ], f"参考舞台的贴图位置 / 尺寸不许漂：{plain['cards']}"

    tuned = probe["tuned"]["stage"]
    stage = {"src": {"cx": 620, "cy": 360, "w": 230, "h": 320},
             "dst": {"cx": 1080, "cy": 360, "w": 230, "h": 320}}
    assert tuned["src"] == stage["src"] and tuned["dst"] == stage["dst"], (
        "两张牌的矩形原样就是覆盖层量出来的那两块"
    )
    # 构图比例 = 按参考牌 460×644 contain 的最小比例（320 / 644）
    assert tuned["u"] == pytest.approx(320 / 644), f"构图比例按参考牌等比缩：{tuned['u']}"
    # 剑光航线跟着两张牌走（参考舞台的比例：A 在出剑牌右缘外、B 在中剑牌内偏左上）
    assert tuned["a"]["x"] == pytest.approx(620 + 0.5043 * 230, abs=0.02)
    assert tuned["a"]["y"] == pytest.approx(360 + 0.05745 * 320, abs=0.02)
    assert tuned["b"]["x"] == pytest.approx(1080 - 0.14783 * 230, abs=0.02)
    assert tuned["b"]["y"] == pytest.approx(360 - 0.04503 * 320, abs=0.02)

    pad_x = 74 * 230 / 460
    pad_y = 74 * 320 / 644
    expected = [
        [620 - 115 - pad_x, 360 - 160 - pad_y, 230 + pad_x * 2, 320 + pad_y * 2],
        [1080 - 115 - pad_x, 360 - 160 - pad_y, 230 + pad_x * 2, 320 + pad_y * 2],
    ]
    cards = probe["tuned"]["cards"]
    assert len(cards) == 2, f"两张武将牌各贴一次：{cards}"
    for drawn, want in zip(cards, expected):
        assert drawn == pytest.approx(want, abs=0.02), (
            f"两张牌要贴进量出来的矩形（阴影按同一比例外扩）：{cards}"
        )

    assert probe["degenerate"]["src"] == {"cx": 520, "cy": 545, "w": 460, "h": 644}, (
        "量不到布局（0 宽 / 缺字段）⇒ 退回参考舞台，不让页面报错"
    )


def test_the_table_profile_draws_the_effects_only_without_covering_the_table(
    damage_fx_stage_probe: dict,
) -> None:
    """票 05 返工（实机验收）：牌桌档 `bare` 只出特效——牌桌全程透得出来。

    实机（Edge 156 + bsk 0.4.2）上被打回的是**不透明覆盖**：宣纸底铺满整个牌桌壳、
    真牌上叠了两张参考实现的样例武将牌（关羽 / 吕布）。故 `bare: true` 时：

    - 一次 `drawImage` 都不做（纸底与两张样例牌都不画）；
    - 4 点档的"缝隙黑底"与"整屏去色"这两张不透明度 1 的全屏填充也一并免掉
      （`saturation` 合成喂给透明层只会得到一张不透明的灰，等于盖住牌桌）；
    - 剑光 / 刀痕 / 墨点 / 飘字照旧，座位矩形与飘字数值不受影响。

    `?still` / `?export` 那条素材库链**逐字节不变**（缺省不 bare，见上面两条用例）。
    """
    probe = damage_fx_stage_probe
    bare = probe["bare"]
    assert bare["bare"] is True
    assert bare["draws"] == 0, f"牌桌档一次贴图都不该做（纸底 / 样例武将牌）：{bare['draws']}"
    assert bare["cards"] == 0, "参考实现的样例武将牌不许画到真实武将块上"
    assert bare["texts"] and "-3" in bare["texts"], "飘字照旧画（数值来自服务端 amount）"
    assert bare["stage"]["src"] == {"cx": 620, "cy": 360, "w": 230, "h": 320}
    assert bare["stage"]["dst"] == {"cx": 1080, "cy": 360, "w": 230, "h": 320}
    assert bare["duration"] == pytest.approx(1.5), "摘层时长仍来自 anim.ini 的 total"

    def opaque_full_screen(fills: list[dict]) -> list[dict]:
        """判定"盖住牌桌"的那两张：缝隙黑底（`#0d0c0b`）与整屏去色（`saturation`）。"""
        return [
            fill for fill in fills
            if fill["fill"] == "#0d0c0b" or fill["composite"] == "saturation"
        ]

    assert opaque_full_screen(bare["fullScreen"]) == [], (
        f"牌桌档不许有全屏不透明填充：{bare['fullScreen']}"
    )
    assert opaque_full_screen(probe["bare4"]["fullScreen"]) == [] and probe["bare4"]["cards"] == 0, (
        "4 点档（屏闪 + 劈屏窗口）同样不许有全屏填充、不许贴样例牌"
    )
    # 反过来钉住素材库档：同一时刻它**应该**有那两张全屏填充（否则就是两档串了）。
    kinds = {
        "split" if fill["fill"] == "#0d0c0b" else "strobe"
        for fill in opaque_full_screen(probe["plain4"]["fullScreen"])
    }
    assert kinds == {"split", "strobe"}, (
        f"?still / ?export 那条链必须保持原样（缝隙黑底 + 整屏去色）：{kinds}"
    )


def test_the_table_profile_renders_at_target_size_with_legible_sizes(
    damage_fx_stage_probe: dict,
) -> None:
    """票 05 R2（实机返工）：渲染尺度按**目标设备尺寸**，且落屏尺寸有下限。

    真机读数：武将块约 250×240 CSS px、覆盖层约 660×371 CSS px、dpr 1.5。旧实现把
    1920×1080 舞台整块缩到 660 宽（≈ 3 倍降采样）再叠上构图比例 0.37，1 点档的刀痕
    落屏只剩 ~2 设备 px，被抹成一条灰铅笔线。现在：

    - 画布直接按覆盖层的 CSS 尺寸建（内部 1:1 合成，没有整块降采样）；
    - 座位矩形就是覆盖层坐标，不再做 `1920 → 目标` 的换算；
    - 构图比例 `u` 有**落屏下限**（`COMPOSITION_FLOOR`），保证刀痕墨身 ≥ 4 CSS px、
      飘字字高 ≥ 40 CSS px、剑光主体一眼认得出；
    - 飘字从牌心略下起飘，不压真实武将块顶部的体力条；素材库那份偏移一个数都不动。
    """
    probe = damage_fx_stage_probe
    screen = probe["screen"]

    # 1) 画布 = 覆盖层的 CSS 尺寸（内部 1:1，无整块缩放）
    assert (screen["width"], screen["height"]) == (660, 371), (
        f"牌桌档按目标尺寸建画布：{screen['width']}×{screen['height']}"
    )
    assert screen["bare"] is True, "牌桌档必须只出特效"

    # 2) 座位矩形就是覆盖层的 CSS px，构图比例抬到落屏下限
    assert screen["stage"]["src"] == {"cx": 180, "cy": 190, "w": 250, "h": 240}
    assert screen["stage"]["dst"] == {"cx": 480, "cy": 190, "w": 250, "h": 240}
    card_scale = min(250 / 460, 240 / 644)
    assert screen["stage"]["u"] == pytest.approx(screen["floor"]), (
        f"小牌上构图比例必须抬到落屏下限：u={screen['stage']['u']} floor={screen['floor']}"
    )
    assert screen["floor"] > card_scale, "下限必须真的抬起来（否则 1 点档还是铅笔线）"
    assert screen["screenMin"]["scar"] >= 4, "下限尺寸不许低于验收线（刀痕 4 CSS px）"
    assert screen["screenMin"]["number"] >= 40, "下限尺寸不许低于验收线（飘字字高 40 CSS px）"

    # 3) 三样落屏尺寸都达线
    metrics = screen["metrics"]
    assert metrics["scar"] >= 4, f"刀痕墨身 ≥ 4 CSS px：{metrics['scar']}"
    assert metrics["number"] >= 40, f"飘字字高 ≥ 40 CSS px：{metrics['number']}"
    assert metrics["sword"] >= 5, f"剑光主体 ≥ 5 CSS px：{metrics['sword']}"

    # 4) 飘字的**实际绘制字号**与落屏尺寸同源（画布即目标尺寸 ⇒ 1:1，不再被缩小）
    assert screen["numberFont"] == pytest.approx(metrics["number"] / 0.7, rel=0.01), (
        f"画到画布上的字号 = numSize：{screen['numberFont']} vs {metrics['number'] / 0.7}"
    )

    # 5) R4：飘字的**包围盒**与中剑方 `.hp-bar`（体力条）**不相交**，且留 ≥2% 牌高的余量。
    #    判据是 DOM 真值（覆盖层量 `.hp-bar` 的下沿传进来），不是"牌高百分之几"。
    card = screen["metrics"]["card"]
    box = screen["metrics"]["numberBox"]
    bar = screen["hpBar"]
    assert screen["metrics"]["keepOut"] == pytest.approx(bar["bottom"]), (
        f"硬线必须就是体力条下沿（DOM 真值）：{screen['metrics']['keepOut']} vs {bar['bottom']}"
    )
    assert box["top"] >= bar["bottom"] + 0.02 * card["h"] - 1e-6, (
        f"飘字包围盒必须与体力条矩形不相交且留 2% 牌高余量：top={box['top']:.2f} "
        f"< 体力条下沿 {bar['bottom']:.2f} + {0.02 * card['h']:.2f}（牌高 {card['h']}）"
    )
    assert box["bottom"] > bar["top"], "飘字必须在体力条**下面**（不是从上面压下来）"

    assert box["bottom"] <= card["h"], f"包围盒不许溢出牌底：{box}"
    assert box["height"] <= 0.35 * card["h"] + 1e-6, (
        f"字高 ≤ 牌高 35%：{box['height']:.2f} > {0.35 * card['h']:.2f}（牌高 {card['h']}）"
    )
    assert box["height"] >= 40 - 1e-6, f"真机这一档字高仍 ≥ 40 CSS px：{box['height']}"

    # 5b) 分析出来的包围盒必须与**真的画到哪**对得上（否则判据是自说自话）
    drawn = screen["numberDraw"]
    assert drawn is not None, "牌桌档必须真的把飘字画出来"
    assert screen["cardTop"] + box["top"] - 1e-6 <= drawn["y"] <= screen["cardTop"] + box["bottom"] + 1e-6, (
        f"画出来的字心 {drawn['y']:.1f} 必须落在包围盒里 "
        f"[{screen['cardTop'] + box['top']:.1f}, {screen['cardTop'] + box['bottom']:.1f}]"
    )

    # 5c) 牌高扫掠：两条不变式在任何牌高下都成立（上限在小牌上优先于 40px 下限，
    #     否则小牌块上必然二选一：这是 R3 明确的口径，写在 `create` 的注释里）。
    #     每档跑两次：不带硬线（走兜底比例）与带 DOM 硬线（体力条下沿 = 42.3% 牌高）。
    assert {entry["kind"] for entry in probe["sweep"]} == {"fallback", "hpBar"}
    for entry in probe["sweep"]:
        card_h = entry["h"]
        box = entry["metrics"]["numberBox"]
        keep_out = entry["metrics"]["keepOut"]
        assert keep_out is not None and keep_out > 0, f"牌高 {card_h}：硬线必须算得出来"
        if entry["kind"] == "hpBar":
            assert keep_out == pytest.approx(entry["hpBarBottom"]), (
                f"牌高 {card_h}：量到体力条就必须用它（不被兜底比例覆盖）：{keep_out}"
            )
        else:
            assert keep_out == pytest.approx(0.45 * card_h), (
                f"牌高 {card_h}：量不到体力条时才走兜底（牌高 45%）：{keep_out}"
            )
        assert box["top"] >= keep_out + 0.02 * card_h - 1e-6, (
            f"牌高 {card_h}：包围盒顶 {box['top']:.2f} 越过了硬线 {keep_out:.2f} + 2%"
        )
        assert box["bottom"] <= card_h + 1e-6, f"牌高 {card_h}：包围盒溢出牌底 {box}"
        assert box["height"] <= 0.35 * card_h + 1e-6, (
            f"牌高 {card_h}：字高 {box['height']:.2f} > 35% 上限 {0.35 * card_h:.2f}"
        )
        floor = 40 if 40 <= 0.35 * card_h else 0.35 * card_h
        assert box["height"] >= floor - 1e-6, (
            f"牌高 {card_h}：字高 {box['height']:.2f} 低于可用下限 {floor:.2f}"
        )

    # 6) 大牌桌（1920 宽、630×600 的武将块）：构图跟着牌走，不受下限牵动
    assert probe["big"]["stage"]["u"] == pytest.approx(min(630 / 460, 600 / 644))
    assert probe["big"]["metrics"]["scar"] > screen["metrics"]["scar"]

    # 7) 素材库那条链：画布仍是 1920×1080，飘字偏移一个数都不动
    assert (probe["plain"]["width"], probe["plain"]["height"]) == (1920, 1080)
    assert probe["plain"]["numberOffset"]["dy"] == pytest.approx(55 / 644)
    assert probe["plain"]["numberOffset"]["rise"] == pytest.approx(92 / 644)


def test_the_sword_first_hit_flash_starts_at_two_damage(damage_fx_stage_probe: dict) -> None:
    """票 06 §1：牌桌档 1 点**没有**整屏白闪（2 点起才有）；导出档照旧。

    判据是命中后 1ms（白闪 0.16s 窗口的第一帧）那一帧的 `fillRect(0, 0, w, h)` + 白色
    填充：1 点档一次都不许有；2 点档必须有；`bare: false` 的导出档（12 秒链 / 静帧哈希
    是参考素材的冻结面）1 点档也照旧有。
    """
    probe = damage_fx_stage_probe["hitFlash"]
    table = probe["table"]
    assert table["1"]["white"] == [], (
        f"1 点档不许有整屏白闪（掉 1 点血整块牌桌亮一下过头了）：{table['1']['white']}"
    )
    assert table["2"]["hitFlash"], (
        f"2 点档的命中白闪必须还在（0.16s 内衰减）；这一帧读数：{table['2']}"
    )
    # 3 / 4 点档另有一套灰阶屏闪（亮帧也是整屏白），这里只认命中白闪那一笔：
    # 它不许跟着 1 点档一起被砍掉。
    for variant in ("3", "4"):
        assert table[variant]["hitFlash"], (
            f"{variant} 点档的命中白闪不许跟着 1 点档一起消失：{table[variant]}"
        )
    assert probe["exportOne"]["error"] is None, probe["exportOne"]["error"]
    assert probe["exportOne"]["hitFlash"], (
        f"导出档（bare: false）是冻结面：1 点档的白闪照旧，不许跟着牌桌档一起改："
        f"{probe['exportOne']}"
    )


def test_the_sword_scar_survives_the_growth_window(damage_fx_stage_probe: dict) -> None:
    """票 06 §2：命中后 ~2ms 的 `cutLen = 3` 窗口里，刀痕毛刺的下标不许越界。

    `cutLen = max(3, floor(111 × k))`、`k = eOut(age / 0.15)` ⇒ `cutLen = 3` 只在命中后
    约 1.8ms 内；而 `r = rng(seed × 7 + 13)` 与 `seed = 1700 + vId × 977` 都是确定的 ⇒
    四档在这一帧全崩（`Cannot read properties of undefined`），不是概率测试那种偶发。
    """
    table = damage_fx_stage_probe["hitFlash"]["table"]
    assert sorted(table) == ["1", "2", "3", "4"], sorted(table)
    for variant, frame in table.items():
        assert frame["error"] is None, (
            f"{variant} 点档在命中后 1ms 画一帧就崩了：{frame['error']}"
        )


# ---------------------------------------------------------------------------
# damage-fx 票 06：伤害音效 —— 解锁、对齐、静音缺省
#
# 票 08 把这套状态机从 `effects.js` 抽进 `sfx-ui.js`（定义 / 记忆 / 声道池 / `?audiotest`），
# `effects.js` 只留四个调用点。下面的用例按**搬走后的落点**读脚本：行为断言不动，
# 只把读取源从 `effects.js` 换成 `sfx-ui.js`（另有一条单向缝用例，见 §票 08）。
#
# 票面只要求三件可机械判的事：
# 1. **静音缺省**：`localStorage['sgs.sfx']` 缺省 `'off'`，顶栏「♪」是唯一开关；
# 2. **解锁**：一次性 `pointerdown`，`resume()` 与手势**同一个 tick**（不许经过 await / 计时器）；
# 3. **对齐**：`tick` 的 `t` 就是 `fx.draw(t)` 的那个 `seconds`，cue 时刻取该档的 `fx.timeline`；
#    导出链（`renderAt(t)`）与素材库那条链一声不响。
#
# 行为（按钮 / 记忆 / 同一秒 / 摘层即收声 / 无 AudioContext 降级）归烟测 `U-SFX-01..05`；
# 电平（真的出声）归 `?audiotest=1` + `OfflineAudioContext`（`SgsSfx.renderOffline`）。
# ---------------------------------------------------------------------------

_MAIN_JS = STATIC_DIR / "main.js"
# damage-fx 票 08：音效 UI（开关 / 记忆 / 声道池 / ?audiotest）从 `effects.js` 搬进这份脚本。
_SFX_UI_JS = STATIC_DIR / "sfx-ui.js"


def _js_function_with_defaults(source: str, name: str) -> str:
    """同 :func:`_js_function`，但容得下带默认值的形参（`now = stageNow()`）。

    `_js_function` 的 `[^)]*` 会在默认值里的那个 `)` 上提前收口；`renderDamageFrame` 与
    `stageNow` 这类哨兵默认值是全仓写法，故这里按"行首 `}` 收尾"取正文。
    """
    start = source.find(f"function {name}(")
    assert start >= 0, f"找不到函数 {name}()"
    end = source.find("\n}", start)
    assert end >= 0, f"函数 {name}() 没有行首收尾的 }}"
    return source[start:end]


def test_the_sfx_toggle_is_the_single_topbar_switch_and_defaults_to_off() -> None:
    """顶栏「♪ 音效 关」：`type=button`、`aria-pressed=false`、位置在设置之后导航之前。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    button = re.search(r'<button\b[^>]*\bid="btn-sfx"[^>]*>(?P<body>.*?)</button>', html, re.S)
    assert button is not None, "index.html 里缺少顶栏音效开关 #btn-sfx（票 06 §做法 2）"
    assert re.search(r'\btype="button"', button.group(0)), (
        f"#btn-sfx 必须是 type=\"button\"：{button.group(0)}"
    )
    assert 'aria-pressed="false"' in button.group(0), "缺省关：aria-pressed 必须是 false"
    assert "♪" in button.group("body") and "音效 关" in button.group("body"), (
        f"缺省文案必须是「♪ 音效 关」：{button.group('body')}"
    )
    assert html.count('id="btn-sfx"') == 1, "音效开关只许有一枚（不做角落 chip，不做第二处开关）"
    assert "sfx-chip" not in html, "参考实现的右下角 chip 不进牌桌"

    topbar = html[html.index('id="table-topbar"'):html.index('id="table-stage"')]
    order = [
        "t-deck", "btn-discard", "t-discard", "btn-settings", "btn-sfx",
        "nav-lobby", "nav-table", "nav-replay",
    ]
    positions = [topbar.index(f'id="{name}"') for name in order]
    assert positions == sorted(positions), (
        f"顶栏右端顺序必须是 牌堆 / 弃牌 / 设置 / 音效 / 导航三键：{dict(zip(order, positions))}"
    )

    rule = _css_rule(".sfx-btn")
    assert re.search(r"opacity:\s*\.?\d", rule), f"关着时要收着（半透明）：{rule}"
    assert re.search(r"\.sfx-btn\.on\s*\{", _CSS_TEXT), "开着要有独立的 .on 档（亮起）"


def test_the_damage_sfx_state_machine_is_gesture_unlocked_and_remembers_the_switch() -> None:
    """缺省静音 / 一次性手势解锁 / 开关记忆：三条都在代码结构上钉住。

    damage-fx 票 08 起这套状态机住 `sfx-ui.js`（原来是 `effects.js` 的尾巴）；`main.js` 那侧的
    接线不动——跨文件全局函数，调用时解析。

    票 02 补第四条结构口径：**声道池随 cap 增长**（起始 = 该属性 cap，槽位超出时就地补建），
    行为归烟测 `U-SFX-06`。
    """
    sfx_ui = _strip_js_comments(_SFX_UI_JS.read_text(encoding="utf-8"))
    main = _strip_js_comments(_MAIN_JS.read_text(encoding="utf-8"))

    assert re.search(r'^const DAMAGE_SFX_KEY = "sgs\.sfx";$', sfx_ui, re.M), (
        "持久化键必须是 localStorage['sgs.sfx']（票面 §做法 2）"
    )
    assert re.search(r'^const DAMAGE_SFX_OFF = "off";$', sfx_ui, re.M), "缺省值必须是 'off'"
    assert re.search(r'^const DAMAGE_SFX_ON = "on";$', sfx_ui, re.M), "开着记 'on'"

    remembered = _js_function(sfx_ui, "damageSfxRemembered")
    assert "=== DAMAGE_SFX_ON" in remembered, (
        "只有 'on' 算开；缺键 / 'off' / 别的值一律静音（缺省静音不许被杂值绕过）"
    )
    sync = _js_function(sfx_ui, "damageSfxSync")
    assert "damageSfxRemembered()" in sync, "启动时读一次记忆"
    assert "damageSfxRemember(" not in sync, "启动时**不写**记忆（没点过就不留键）"
    assert "damageSfxSyncButton()" in sync, "启动时把文案刷成记忆里的状态"

    wire_body = _js_function(main, "wire")
    assert 'document.addEventListener("pointerdown", unlockAudio, { once: true })' in wire_body, (
        "解锁挂在**一次性** pointerdown 上（票面 §做法 1：点哪里都算手势）"
    )
    assert '$("btn-sfx").addEventListener("click", damageSfxToggle)' in wire_body, (
        "顶栏「♪」是唯一开关"
    )
    assert "damageSfxSync()" in wire_body, "wire() 里先读记忆再接线"
    assert "damageSfxAudiotestRequested()" in wire_body and "damageSfxAudiotest()" in wire_body, (
        "?audiotest=1 在装配末尾触发（离线电平自检）"
    )

    unlock = _js_function(main, "unlockAudio")
    assert "damageSfxUnlock()" in unlock, "手势处理器同步交给 sfx-ui.js"
    assert "removeEventListener" in unlock, "一次性：跑过就把自己摘掉"
    assert "await" not in unlock and "setTimeout" not in unlock and "fetch" not in unlock, (
        "resume() 必须在手势的**同一个 tick**：不许经过 await / 计时器 / 回调"
    )

    unlock_fx = _js_function(sfx_ui, "damageSfxUnlock")
    assert "if (!damageSfxOn) return false;" in unlock_fx, (
        "开关关着时连 AudioContext 都不建（缺省静音是零代价的）"
    )
    ensure = _js_function(sfx_ui, "damageSfxEnsureLanes")
    assert "damageFxCapFor(" in ensure, (
        "池的起始长度 = 该属性的在播上限（票 02：cap 按属性读 anim.ini 的并发表）"
    )
    assert "player.start()" in ensure, "建声道的那一次就要 start()（同一个 tick 里 resume）"
    # 票 02 §4：池要能**按需增长**——槽号是跨家族的，本族的槽可能比本族 cap 大。
    assert re.search(r"^function damageSfxEnsureLanes\(engine, need\) \{", sfx_ui, re.M), (
        "damageSfxEnsureLanes 必须接受「至少要几条」（旧签名只按 cap 建一次就定长）"
    )
    assert re.search(r"while \(lanes\.length < (?:want|Math\.max)", ensure), (
        "按所需条数增长（cap 只是起始长度）"
    )
    start = _js_function(sfx_ui, "damageSfxStart")
    assert "damageSfxEnsureLanes(engine, slot + 1)" in start, (
        "槽位超出池长时**就地补建**（旧代码在这里 return null ⇒ 静默无声）"
    )
    assert "damageFxCapFor(" in ensure and "damageSfxOn" in start, (
        "开关关着时只复用已有声道，不凭空建 AudioContext"
    )
    set_enabled = _js_function(sfx_ui, "damageSfxSetEnabled")
    assert "if (damageSfxOn) damageSfxEnsureModules();" in set_enabled, (
        "点开「♪」本身就是手势：给页面上**已加载**的音效模块各建一套声道"
    )
    assert "damageSfxRemember(damageSfxOn)" in set_enabled, "开关状态写进 localStorage"
    assert "damageSfxSyncButton()" in set_enabled, "文案 / aria-pressed / .on 同处更新"


def test_the_damage_sfx_tick_shares_the_play_clock_and_the_export_chain_stays_silent() -> None:
    """`tick` 吃演出自己的 `seconds`（与 `fx.draw` 同一个变量）；导出 / 素材库链一声不响。

    票 08 起音效函数住 `sfx-ui.js`；票 09 起驱动点（`renderDamageFrame`）与两个收声点
    （`finishDamagePlay` / `clearDamageFx`）住 `damage-fx.js`——断言分两份读。
    """
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    sfx_ui = _strip_js_comments(_SFX_UI_JS.read_text(encoding="utf-8"))

    frame = _js_function_with_defaults(damage_fx, "renderDamageFrame")
    assert "play.fx.draw(seconds)" in frame, "画面用 `seconds`（一次性算好的演出秒数）"
    assert "damageSfxTick(play, seconds)" in frame, (
        "音效必须吃**同一个** `seconds`——另起墙钟会漂（票面 §做法 3）"
    )
    assert "Date.now" not in frame and "performance.now" not in frame, (
        "演出帧里不许再读墙钟"
    )

    tick = _js_function(sfx_ui, "damageSfxTick")
    assert "lane.player.tick(seconds, voice)" in tick, "tick 的 t 就是演出秒数"
    for wall_clock in ("Date.now", "stageNow", "performance.now", "requestAnimationFrame"):
        assert wall_clock not in tick, f"音效时钟里不许出现 {wall_clock}（不另起墙钟）"
    assert damage_fx.count("damageSfxTick(") == 1, (
        "tick 只有一个驱动点（damage-fx.js:renderDamageFrame 里那一次）；定义在 sfx-ui.js"
    )
    assert sfx_ui.count("damageSfxTick(") == 1, (
        "sfx-ui.js 里只有 damageSfxTick 的定义，不许有第二个驱动点"
    )

    voice = _js_function(sfx_ui, "damageSfxVoice")
    assert "play.fx && play.fx.timing" in voice, (
        "档位参数取 anim.ini 解算出来的毫秒表（票 04），不另写一份数字"
    )
    for field in ("flight", "strobe", "split"):
        assert f'timing.{field}' in voice, f"sfx.js 要的 {field} 必须从 timing 折算"

    start = _js_function(sfx_ui, "damageSfxStart")
    assert "damageSfxTimeline(play.fx && play.fx.timeline)" in start, (
        "cue 时刻取**这一档**的 fx.timeline（anim.ini 解算出来的那一份）"
    )
    assert "play.slot" in start, "一条并发演出一条声道（槽位唯一）"

    assert "damageSfxStop(play)" in _js_function(damage_fx, "finishDamagePlay"), (
        "摘层即收声"
    )
    assert "damageSfxStopAll()" in _js_function(damage_fx, "clearDamageFx"), (
        "换局 / 版式作废：在播的演出一起收声"
    )

    # 导出链（`renderAt(t)` / `?export=1` / 素材库）一声不响：fx-core 根本不认识 SgsSfx，
    # 牌桌也不提供 `renderAt` 这条路。
    fx_core = (STATIC_DIR / "fx-core.js").read_text(encoding="utf-8")
    assert "SgsSfx" not in fx_core, "画面那份脚本不许碰音效（导出链只驱动画面）"
    assert "renderAt" not in damage_fx, "排播不提供 renderAt（导出是素材库那条链的事）"

    audiotest = _js_function(sfx_ui, "damageSfxAudiotest")
    assert "renderOffline" in audiotest, "自检走 SgsSfx.renderOffline（纯函数式）"
    assert "gameTiming(" in audiotest, "四档各自的时间轴都渲染一遍"
    assert 'setAttribute("data-audio"' in audiotest, "电平写进 <html data-audio>"
    assert "unavailable" in audiotest, "没有 OfflineAudioContext ⇒ unavailable（不抛错）"
    requested = _js_function(sfx_ui, "damageSfxAudiotestRequested")
    assert "audiotest=1" in requested, "只认 ?audiotest=1"


# 票 08 的四个调用点（伤害排播 → 音效）：函数名不变，跨文件全局调用（调用时才解析）。
_SFX_UI_CALL_SITES = (
    "damageSfxStart(play)",
    "damageSfxStop(play)",
    "damageSfxTick(play, seconds)",
    "damageSfxStopAll()",
)

# 票 08 搬走的 20 个函数 + 票 01 的按模块分池（顺序与文件一致）。
_SFX_UI_FUNCTIONS = (
    "damageSfxStore",
    "damageSfxRemembered",
    "damageSfxRemember",
    "damageSfxButtonText",
    "damageSfxSyncButton",
    "damageSfxEngineFor",
    "damageSfxBaseTimeline",
    "damageSfxTimeline",
    "damageSfxEnsureLanes",
    "damageSfxEnsureModules",
    "damageSfxMute",
    "damageSfxSync",
    "damageSfxUnlock",
    "damageSfxSetEnabled",
    "damageSfxToggle",
    "damageSfxVoice",
    "damageSfxStart",
    "damageSfxTick",
    "damageSfxStop",
    "damageSfxStopAll",
    "damageSfxAudiotestRequested",
    "damageSfxAudiotest",
)


def test_the_sfx_ui_module_is_a_one_way_seam_out_of_the_damage_playback() -> None:
    """票 08：音效 UI 独立成一份脚本，缝只朝一个方向（伤害排播 → 音效）。

    - 22 个函数与四个调用点**分家**：定义在 `sfx-ui.js`；票 09 把调用点连同排播一起搬到
      `damage-fx.js`，`effects.js` 一侧一个都不剩；票 01 的声道池按**音效模块**分组
      （`damageSfxLanes[engine.key]`），池长读 `damageFxCapFor(nature)`；
    - 加载次序：`sfx.js` 之后、`damage-fx.js` 之后、`main.js` 之前（票面写「`sfx.js` 之后、
      `effects.js` 之前」，但 `effects.js` 原本就排在 `sfx.js` 之前，见 `index.html`；
      实际落点是音效组末尾——两个常量这时已就位，比「之前」更稳）；
    - 反方向**只许读常量**：`sfx-ui.js` 不读伤害排播层的在播表（`damagePlays`），
      也不出现伤害排播的函数名；`effects.js` 里不再留任何音效实现。
    """
    srcs = _script_srcs()
    assert "sfx-ui.js" in srcs, f"index.html 的脚本清单里必须有 sfx-ui.js：{srcs}"
    assert srcs.index("sfx.js") < srcs.index("sfx-ui.js"), "音效 UI 必须排在 sfx.js 之后"
    assert srcs.index("damage-fx.js") < srcs.index("sfx-ui.js") < srcs.index("main.js"), (
        "音效 UI 排在 damage-fx.js 之后、main.js 之前（它读 damage-fx.js 的两个常量）"
    )

    effects = _strip_js_comments(_EFFECTS_JS.read_text(encoding="utf-8"))
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    sfx_ui = _strip_js_comments(_SFX_UI_JS.read_text(encoding="utf-8"))

    # 次序按**源码下标**排，不从期望表过滤（CODING_STANDARDS §4）：表里写的"顺序与文件一致"
    # 必须真的被断到，否则重排文件也照样绿。
    moved, missing = _function_definition_order(sfx_ui, _SFX_UI_FUNCTIONS)
    assert not missing, f"这些音效函数必须住在 sfx-ui.js：缺 {sorted(missing)}"
    assert moved == list(_SFX_UI_FUNCTIONS), (
        "定义的**次序**必须与这张表一致（表就是文件里的出现次序）："
        f"实际 {moved}"
    )
    for owner, text in (("effects.js", effects), ("damage-fx.js", damage_fx)):
        left = [name for name in _SFX_UI_FUNCTIONS if re.search(rf"^function {name}\(", text, re.M)]
        assert not left, f"这些音效函数还留在 {owner}（票 08 要求搬走）：{left}"

    for site in _SFX_UI_CALL_SITES:
        assert site in damage_fx, (
            f"damage-fx.js 的调用点必须原样保留（只换定义位置）：{site}"
        )
        assert site not in effects, f"effects.js 里不该再有音效调用点（票 09 已搬走）：{site}"

    assert "damagePlays" not in sfx_ui, (
        "sfx-ui.js 不许读伤害排播层的在播表 damagePlays（换局清场收自己的 damageSfxBound）"
    )
    for damage_name in (
        "startDamagePlay",
        "finishDamagePlay",
        "pumpDamageQueue",
        "fireDamageEventsThrough",
        "damageDropStalePlays",
        "clearDamageFx",
    ):
        assert damage_name not in sfx_ui, (
            f"sfx-ui.js 不许调伤害排播层（{damage_name}）：缝只朝一个方向"
        )
    # 唯一的例外是**纯读**的 cap 口：池长必须与排播层同源（票 01 收进 `damageFxCapFor`，
    # 票 02 让它按属性读 anim.ini 的并发表）。它不是运行状态，也不反向驱动排播。
    assert "damageFxCapFor(" in sfx_ui, "声道池长读 damage-fx.js 的 cap 口（唯一真源）"
    assert "damageFxNatureKind(" in sfx_ui, "属性归类读 damage-fx.js 的唯一判据"
    # 只有这两个**纯读**助手可以跨过来：它们不接受 play、不读写排播状态，也不反向驱动。
    _PURE_READS = {"damageFxCapFor", "damageFxNatureKind"}
    for name in _DAMAGE_FX_FUNCTIONS:
        if name in _PURE_READS:
            continue
        assert name not in sfx_ui, f"sfx-ui.js 不许出现伤害层的其它函数（{name}）"
    # 池按模块分组：一个模块一套（`{SgsSfx: [...], SgsThunderSfx: [...]}`），
    # 不能再假设"一个数组装完三套"。
    assert "damageSfxLanes[engine.key]" in sfx_ui, "声道池必须按键 = 音效模块名"
    assert "damageSfxLanes.length" not in sfx_ui, "声道池不再是单个数组"
    ensure_modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "Object.keys(DAMAGE_SFX_ENGINES)" in ensure_modules, (
        "家族清单只有 DAMAGE_SFX_ENGINES 一张表（不再写第三份 NORMAL/THUNDER/FIRE 字面量）"
    )
    assert "if (!engine.sfx) continue;" in ensure_modules, (
        "只给**已加载**的模块建池（没有 SgsFireSfx 就跳过，不凭空建）"
    )
    assert 'THUNDER: { key: "SgsThunderSfx", fx: "SgsThunderFX" }' in sfx_ui, (
        "雷的音效模块与画面模块成对登记（表是唯一真源）"
    )
    ensure_lanes = _js_function(sfx_ui, "damageSfxEnsureLanes")
    assert "damageSfxBaseTimeline(engine.fx)" in ensure_lanes, (
        "占位时间轴按该属性的**画面模块**取（SgsThunderFX / SgsDamageFX）"
    )
    base = _js_function(sfx_ui, "damageSfxBaseTimeline")
    assert "gameTiming(1).timeline" in base, "占位时间轴 = 该画面模块 1 点档的 game 时间轴"
    for leaked in ("localStorage", "btn-sfx", "audiotest", "SgsSfx"):
        assert leaked not in effects, (
            f"effects.js 里不该再有音效实现（{leaked}）：开关 / 记忆 / 自检都搬去 sfx-ui.js"
        )


# ---------------------------------------------------------------------------
# damage-fx 票 09：伤害排播独立成 `damage-fx.js`（拆分第二步）
#
# 票 08 把音效搬走后 `effects.js` 还剩"伤害排播 + 座位几何 + 画布生命周期"（~590 行），
# 它与动效层**双向耦合**。本票先解耦、再搬文件：
#   - 两个反向钩子挪到调用方：`table.js:renderTable` → `damageDropStalePlays()`；
#     `session.js:commitView` → `clearDamageFx()`（+ 清 `state.damageEvents`）；
#   - 排播整体搬进 `damage-fx.js`，它只借 `effects.js` 三个"读真实布局"的小工具
#     （`rectOf` / `heroBlockFor` / `descendantWithClass`）与 `session.js:stageNow`。
# 下面这条用例钉的是**缝的方向**：搬走的清单、调用点留在哪、以及反向零调用。
# 行为（错开 / 上限 / 版式作废 / 换局无残影）归烟测 `U-DMG-01..06`。
# ---------------------------------------------------------------------------

# 票面 §3 的"剩余部分" + 票 01 的属性分派 / 着色闪：按 `damage-fx.js` 里的出现次序。
# fx-layer-merge 票 01 起：`damageFxMountCanvas` / `damageClearCanvas` / `damageRequestFrame` /
# `damageStopFrame` 退役（可见画布与 rAF 归 `fx-stage.js`），换成"报到 / 销号 / 合成 / 绘制口"
# 四个函数——次序仍是文件里的真实次序。
_DAMAGE_FX_FUNCTIONS = (
    "damageFxNatureKind",
    "damageFxFamilyFor",
    "damageFxRendererFor",
    "damageFxTimingFields",
    "damageFxTiming",
    "damageFxNaturePlayable",
    "damageFxCapFor",
    "damageFxVariantOf",
    "damageFxLayer",
    "damageFxDpr",
    "damageFxView",
    "damageFxBoxOf",
    "damageFxHpBar",
    "damageFxNumberKeepOut",
    "damageFxNumberKeepOutTop",
    "damageFxBoxKey",
    "damageFxPlanFor",
    "damageFxStageFor",
    "damageFxSlot",
    "damageFxHoldStage",
    "damageFxDropStage",
    "damageFxMark",
    "damageFxFlashSpec",
    "damageFlashSync",
    "damageFlashPush",
    "damageFlashPop",
    "damageGrayscaleSync",
    "damageGrayscalePush",
    "damageGrayscalePop",
    "startDamagePlay",
    "damageDropPlayTimers",
    "finishDamagePlay",
    "renderDamageFrame",
    "damageFxComposite",
    "damageFxPaint",
    "damageFxLiveOf",
    "damageFxPlaybackHold",
    "damageFxPendingOf",
    "damageFxHeavyLive",
    "pumpDamageQueue",
    "fireDamageEventsThrough",
    "damageDropStalePlays",
    "clearDamageFx",
)

# 反向不许出现的动效层入口（伤害层不认识动效层的任何内部结构）。
_EFFECTS_LAYER_ENTRIES = (
    "syncTransientEffects",
    "clearTransientEffects",
    "applyRecordEffects",
    "playSkillEvent",
    "drawTargetLines",
    "markActing",
    "flashHeroHp",
)


def test_the_damage_playback_module_is_a_one_way_seam_out_of_the_effects_layer() -> None:
    """票 09：排播独立成一份脚本，缝只朝一个方向（伤害 → 动效）。

    - 36 个函数与全部模块级状态都在 `damage-fx.js`，`effects.js` 里一个都不剩；
    - 加载次序：`effects.js` 之后（它借三个布局小工具）、`sfx-ui.js` 之前（音效读它的纯读口
      `DAMAGE_FX_MAX_VARIANT` / `damageFxCapFor` / `damageFxNatureKind`）、`main.js` 之前；
    - 反向**零调用**：`effects.js` 不出现伤害层的任何函数名 / 状态名；`damage-fx.js` 不出现
      动效层的入口名；
    - 两个反向钩子（票面 §2）确实住在调用方，而不是换了个文件名继续互调。
    """
    srcs = _script_srcs()
    assert "damage-fx.js" in srcs, f"index.html 的脚本清单里必须有 damage-fx.js：{srcs}"
    assert srcs.index("effects.js") < srcs.index("damage-fx.js") < srcs.index("main.js"), (
        "damage-fx.js 排在 effects.js 之后（依赖方向）、main.js 之前"
    )
    assert srcs.index("damage-fx.js") < srcs.index("sfx-ui.js"), (
        "sfx-ui.js 读 damage-fx.js 的纯读口（DAMAGE_FX_MAX_VARIANT / damageFxCapFor / "
        "damageFxNatureKind）"
    )

    effects = _strip_js_comments(_EFFECTS_JS.read_text(encoding="utf-8"))
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    table = _strip_js_comments((STATIC_DIR / "table.js").read_text(encoding="utf-8"))
    session = _strip_js_comments(_SESSION_JS.read_text(encoding="utf-8"))

    # 同 §4：次序按源码下标排，不从期望表过滤。
    moved, missing = _function_definition_order(damage_fx, _DAMAGE_FX_FUNCTIONS)
    assert not missing, f"这些排播函数必须住在 damage-fx.js：缺 {sorted(missing)}"
    assert moved == list(_DAMAGE_FX_FUNCTIONS), (
        "定义的**次序**必须与这张表一致（表就是文件里的出现次序）："
        f"实际 {moved}"
    )
    left = [
        name for name in _DAMAGE_FX_FUNCTIONS
        if re.search(rf"^function {name}\(", effects, re.M)
    ]
    assert not left, f"这些排播函数还留在 effects.js（票 09 要求搬走）：{left}"

    for constant in (
        "const DAMAGE_FX_STAGGER_MS = 120;",
        "const DAMAGE_FX_CONCURRENCY = 3;",
        'const DAMAGE_FX_NATURE = "NORMAL";',
        "const DAMAGE_FX_MAX_VARIANT = 4;",
        "let damageQueue = [];",
        "const damagePlays = [];",
    ):
        assert constant in damage_fx, f"模块级状态 / 口径常量必须跟着搬：{constant}"
        assert constant not in effects, f"effects.js 里不该再留：{constant}"

    # 反方向零调用：动效层不认识伤害层。
    for name in _DAMAGE_FX_FUNCTIONS:
        assert name not in effects, (
            f"effects.js 不许调伤害层（{name}）：缝只朝一个方向（票 09 的解耦）"
        )
    for state_name in ("damagePlays", "damageQueue", "damageGrayPlays", "state.damageEvents"):
        assert state_name not in effects, (
            f"effects.js 不许读伤害层的运行状态（{state_name}）"
        )
    # 伤害层也不许反过来认动效层的入口（它只许用 rectOf / heroBlockFor / descendantWithClass）。
    for name in _EFFECTS_LAYER_ENTRIES:
        assert name not in damage_fx, (
            f"damage-fx.js 不许调动效层（{name}）：缝只朝一个方向"
        )
    for helper in ("rectOf(", "heroBlockFor(", "descendantWithClass("):
        assert helper in damage_fx, f"伤害层只借这三个布局小工具（走 effects.js）：{helper}"

    # 票面 §2 的两个反向钩子：住在调用方，且调用点在重绘 / 换局那一侧。
    render = _js_function(table, "renderTable")
    assert "syncTransientEffects();" in render and "damageDropStalePlays();" in render, (
        "renderTable 里先补动效层的类、再让伤害层按矩形重检版式（两个都是显式的）"
    )
    commit = _js_function(session, "commitView")
    assert "clearTransientEffects();" in commit and "clearDamageFx();" in commit, (
        "换局时两个清理都由 commitView 显式调（谁的状态谁收，不再互调）"
    )


# ---------------------------------------------------------------------------
# fx-layer-merge 票 01：伤害 / 体力 / 技能墨字三张特效层合并成**一张**画布
#
# 机械的四半（行为归烟测 `U-FXSTAGE-*`；画面观感归人验收）：
# 1. **清单**：`fx-stage.js` 在 `session.js` 之前、在三个特效模块之前——三家加载时就要
#    `fxStageRegister(...)` 登记绘制口；
# 2. **次序是一张表**：`FX_STAGE_ORDER = ["damage", "vital", "immune", "ink"]`（= 合并前的
#    DOM 次序；immune-fx 票 03 把免疫插在体力与墨字之间，墨字排最后 = 仍压在最上），
#    帧循环**按表走**、不迭代注册表（插入顺序 = 脚本顺序）；
# 3. **引用计数式挂 / 摘**：`fxStageAcquire` / `fxStageRelease` + 层上两枚读数；
# 4. **三家不再自己挂可见画布**：伤害 / 体力的可见 canvas 与 rAF 退役（离屏舞台还在），
#    墨字也不再往 DOM 里 appendChild 画布。
# ---------------------------------------------------------------------------

_FX_STAGE_JS = STATIC_DIR / "fx-stage.js"


def test_fx_stage_owns_one_canvas_and_a_fixed_compositing_order() -> None:
    """`fx-stage.js`：一张画布、一条 rAF、一张固定的合成次序表、引用计数式挂 / 摘。

    次序**不按注册顺序**：注册发生在各家脚本末尾（清单顺序），而画面次序是产品口径；
    换成一枚举 `fxStageRegistry` 就会随脚本次序漂。
    """
    srcs = _script_srcs()
    assert "fx-stage.js" in srcs, f"index.html 必须加载 fx-stage.js：{srcs}"
    assert (STATIC_DIR / "fx-stage.js").is_file(), "static/ 里缺少 fx-stage.js"
    assert srcs.index("fx-stage.js") < srcs.index("session.js"), (
        "fx-stage.js 要排在 session.js 之前（票面 §2 的加载口径）"
    )
    for module in ("damage-fx.js", "vital-fx.js", "skill-ink-fx.js"):
        assert srcs.index("fx-stage.js") < srcs.index(module), (
            f"{module} 加载时就要登记绘制口 ⇒ fx-stage.js 必须排在它之前"
        )

    text = _FX_STAGE_JS.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
        "fx-stage.js 的首条语句必须是 \"use strict\";"
    )
    body = _strip_js_comments(text)
    assert not re.search(r"^\s*(?:import|export)\b", text, re.M), "fx-stage.js 是普通脚本"
    assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", body), "fx-stage.js 不发请求"
    assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", body), (
        "fx-stage.js 不自己取 DOM：层用 `$(\"t-fx-stage\")`"
    )
    assert re.search(
        r'^const FX_STAGE_ORDER = \["damage", "vital", "immune", "ink"\];$', body, re.M
    ), (
        "合成次序必须是这一行（= 合并前的 DOM 次序：伤害 → 体力 → 免疫 → 墨字，后画的在上）"
    )
    paint = _js_function(body, "fxStagePaint")
    assert "for (const name of FX_STAGE_ORDER)" in paint, (
        f"帧循环按次序表走（不按注册顺序）：{paint}"
    )
    for wrong in ("fxStageRegistry.values()", "fxStageRegistry.entries()",
                  "for (const [name, painter]"):
        assert wrong not in paint, f"不许迭代注册表来决定画面次序（{wrong}）"
    for name in ("fxStageRegister", "fxStageAcquire", "fxStageRelease", "fxStagePaintNow"):
        assert re.search(rf"^function {name}\(", body, re.M), f"缺共享画布的口：{name}"
    assert "data-fx-stage-live" in body and "data-fx-stage-paint" in body, (
        "共享层要留两枚读数（在演的家族数 / 这一帧的绘制次序）"
    )
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="t-fx-stage"' in html and 'class="fx-stage-layer"' in html, (
        "共享层节点在 index.html 里（三个旧层节点保留）"
    )
    for node in ('id="t-damage-fx"', 'id="t-vital-fx"', 'id="t-skill-ink"'):
        assert node in html, f"三个旧层节点必须保留（清场 / 读数按它们找）：{node}"

    # 三家各自登记一次，名字与次序表对得上。
    for module, name in (("damage-fx.js", "damage"), ("vital-fx.js", "vital"),
                         ("skill-ink-fx.js", "ink")):
        source = _strip_js_comments((STATIC_DIR / module).read_text(encoding="utf-8"))
        assert f'fxStageRegister("{name}"' in source, f"{module} 没把绘制口登记进共享层"


def test_the_three_fx_modules_no_longer_mount_a_visible_canvas() -> None:
    """可见画布只剩共享层那一张：三家自己的 canvas / rAF 生命周期全部退役。

    **离屏舞台不算**（伤害 / 体力按槽建、墨字按场建）：它们不进 DOM，是合成的输入。
    """
    damage = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    vital = _strip_js_comments(_VITAL_FX_JS.read_text(encoding="utf-8"))
    ink = _strip_js_comments((STATIC_DIR / "skill-ink-fx.js").read_text(encoding="utf-8"))

    for source, who in ((damage, "damage-fx.js"), (vital, "vital-fx.js")):
        for dead in ("damageCanvas", "damageFxMountCanvas", "damageClearCanvas",
                     "damageRequestFrame", "damageStopFrame",
                     "vitalCanvas", "vitalFxMountCanvas", "vitalClearCanvas",
                     "vitalRequestFrame", "vitalStopFrame"):
            assert dead not in source, f"{who} 里不该再有自己那套可见画布生命周期（{dead}）"
        assert "fxStageAcquire()" in source and "fxStageRelease()" in source, (
            f"{who} 要按引用计数报进 / 报出共享画布"
        )
        assert "fxStagePaintNow()" in source, f"{who} 开演时补一帧（不再自己起 rAF）"

    # 伤害 / 体力的一帧：推进在本文件、合成在共享画布（本文件不许自己 clearRect）。
    frame = _js_function_with_defaults(damage, "renderDamageFrame")
    assert "clearRect" not in frame, "伤害帧不再清可见画布（共享层统一清）"
    assert "damageFxComposite" in damage and "vitalFxComposite" in vital, (
        "合成那一段单独成函数（共享画布的绘制口 = 推进 + 合成）"
    )

    # 墨字：不再建可见 canvas / 不再写 style.opacity / 不再 appendChild 画布。
    assert '"skill-ink-canvas"' not in ink and "skill-ink-canvas" not in ink, (
        "墨字不再往 DOM 里挂按块的 canvas（改成离屏舞台 + 合成）"
    )
    assert "appendChild" not in ink, "墨字不再往层里挂节点"
    assert "style.opacity" not in ink, (
        "不透明度改成合成时的 globalAlpha（层上 `data-skill-ink-alpha` 才是读数）"
    )
    assert "data-skill-ink-names" in ink and "data-skill-ink-alpha" in ink, (
        "没有每场的 canvas 之后，名字 / 不透明度读数挪到层上"
    )


def test_the_sfx_mixer_table_is_on_top_with_six_separate_voices_and_no_audio_files() -> None:
    """调音台：`VOICE` 表在文件顶部单独一段，六个声音是六个独立函数；**音频文件只在白名单里**。

    chain-death-voices 票 03 改了后半条**口径**（用户给了 SGS OL 的卡牌语音素材）：

    - 伤害音效（`sfx.js` / `sfx-thunder.js` / `sfx-fire.js` / 铁索 / 阵亡）仍**全部现场合成**，
      一行音频文件都不读——六声音调音台那半因此**原样保留**；
    - 卡牌语音是**用户素材**（本仓新增的资产类）：mp3 只许落在
      `tools/sgs_web/static/voices/`，其余目录（`src/` / `tests/` / `docs/` / `开发文档/`
      照旧全扫）出现音频文件仍判红；
    - `voices/` 目录里的每条都被映射表引用、表里的每个文件名都有文件——那两条由
      `test_the_card_voice_table_covers_the_160_deck_and_the_assets_match_it` 钉。

    battle-letter-fx 票 01 再加第二类用户素材（战斗字效的三幕音轨）：`static/media/*.wav`
    （`sfx-letter-fx.js` 读，原型 `media/` 原样搬进来）——白名单因此是**两个目录、各收各的
    格式**：`voices/` 只收 `.mp3`、`media/` 只收 `.wav`。
    """
    text = (STATIC_DIR / "sfx.js").read_text(encoding="utf-8")
    block = re.search(r"var VOICE = \{(?P<body>.*?)\n  \};", text, re.S)
    assert block is not None, "sfx.js 顶部必须有一张 `var VOICE = { … }` 调音台"
    keys = re.findall(r"^    (\w+):", block.group("body"), re.M)
    assert keys == ["riser", "shing", "whoosh", "impact", "strobe", "split"], (
        f"调音台必须是这六行（六个声音各一行）：{keys}"
    )
    for voice in keys:
        assert re.search(rf"^  function {voice}\(", text, re.M), (
            f"{voice} 必须是独立函数（用户要逐一替换，不许合并成一个大函数）"
        )
    assert text.index("var VOICE") < text.index("function riser("), (
        "调音台必须在六个函数**之前**（改一个数就生效，不用碰合成代码）"
    )
    assert text.index("function scheduleAll(") > text.index("function split("), (
        "排播在六个声音之后（表 → 声音 → 排播 → 播放器的次序）"
    )

    audio_suffixes = {".mp3", ".ogg", ".wav", ".m4a", ".flac", ".aac"}
    # 白名单 = 用户素材的两个目录（battle-letter-fx 票 01：战斗字效的三幕音轨是第二类用户素材）。
    # 每个目录只收自己的格式：`voices/` = 卡牌语音 mp3（映射表与 MIME 都只认它）；
    # `media/` = 战斗字效的 wav（`sfx-letter-fx.js` 的三幕音轨，48kHz/16bit）。
    whitelist = {STATIC_DIR / "voices": ".mp3", STATIC_DIR / "media": ".wav"}
    found: list[Path] = []
    for root in (
        REPO_ROOT / "tools", REPO_ROOT / "src", REPO_ROOT / "tests",
        REPO_ROOT / "docs", REPO_ROOT / "开发文档",
    ):
        if not root.exists():
            continue
        found.extend(
            path for path in root.rglob("*")
            if path.is_file() and path.suffix.lower() in audio_suffixes
        )
    outside = [
        path for path in found
        if not any(directory in path.parents for directory in whitelist)
    ]
    assert not outside, (
        "伤害音效仍**全部现场合成**：白名单之外不得出现音频文件"
        f"（只许 `static/voices/` 与 `static/media/`，用户素材）：{[str(p) for p in outside[:5]]}"
    )
    assert found, "白名单里应当有卡牌语音素材（40 条）——本条不是把「有音频」也禁掉"
    for path in found:
        allowed = next(
            (suffix for directory, suffix in whitelist.items() if directory in path.parents),
            None,
        )
        assert path.suffix.lower() == allowed, (
            f"`{allowed}` 目录只收 {allowed}（各自的读法都只认它）：{path}"
        )


def test_the_heavy_damage_plays_are_serialized_and_exclusive() -> None:
    """票 08：3 / 4 档（= 会暂停回放的那些）**串行且独占牌桌**，轻演出照旧错开 120ms。

    用户 2026-11-10 原话："我的演出彻底结束后（4 档 2000ms）才继续下一个事件，期间都是暂停的"。
    三件机械事实：闸门里有"重演出在播 ⇒ 一个都不开"；摘层处**续泵**（交接 = 同一 tick，不是
    再等一个错开）；档位换算只有一个口（开演 / 闸门 / 暂停判据读同一个函数）。
    行为归烟测 `U-DMG-15*`（两条 3 档雷串行）与 `U-DMG-03*`（轻演出照旧错开）。
    """
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))

    gate = _js_function(damage_fx, "pumpDamageQueue")
    assert "damageFxHeavyLive()" in gate, (
        "闸门先看「有没有重演出在播」：有就一个都不开（轻演出也不许抢跑）"
    )
    assert "if (heavy && damagePlays.length) break;" in gate, (
        "重演出独占牌桌：它在播时下一条排队等摘层"
    )
    assert "DAMAGE_FX_HOLD_MIN_VARIANT" in gate, "重演出的档位阈值读具名常量（与暂停判据同一个）"
    assert "DAMAGE_FX_STAGGER_MS" in gate, "轻演出仍按 120ms 错开（票 08 没动它们）"
    assert "heavy ? 0 : DAMAGE_FX_STAGGER_MS" in gate, (
        "重演出不排错开：它要等摘层，错开只会让下一段窗口白等"
    )

    finish = _js_function(damage_fx, "finishDamagePlay")
    assert "pumpDamageQueue();" in finish, (
        "摘层那一刻续泵——串行的交接点（否则队列里剩下的重演出永远不开演）"
    )

    hold = _js_function(damage_fx, "damageFxPlaybackHold")
    assert "damageQueue" in hold, "串行窗口内回放一直冻着：排队里的重演出也算"
    plan = _js_function(damage_fx, "damageFxPlanFor")
    assert "damageFxVariantOf(" in plan, "开演的档位读唯一换算口"
    assert "Math.min(DAMAGE_FX_MAX_VARIANT" not in plan, (
        "档位换算只剩 damageFxVariantOf 一处（plan 里不再手写第二份）"
    )
    variant_of = _js_function(damage_fx, "damageFxVariantOf")
    assert "DAMAGE_FX_MAX_VARIANT" in variant_of and "Math.round" in variant_of, (
        "damageFxVariantOf：取整 + 封顶 4"
    )
    assert damage_fx.count("DAMAGE_FX_MAX_VARIANT") >= 2, "封顶常量仍只有一处定义"


def test_the_damage_nature_check_treats_null_as_normal(damage_fx_probe: dict) -> None:
    """`nature: null` ≡ 无属性 ⇒ 必须播；票 01 / 03 起 `THUNDER`、`FIRE` 也播。

    三层文档同一句话：`game.py:note_damage`「`None` = 牌面没声明，等同无属性」、
    `projection.py:damage_events_after`「缺声明保持 `None`，与"无属性"同义」、
    `active.py:_quhu_burn`「无渠道牌、无属性」显式写 `"nature": None`。

    早先的 `event.nature !== DAMAGE_FX_NATURE` 把 `null` 当成"火焰 / 雷电"一起丢了——
    【驱虎】拼点那 1 点无属性伤害永远不演剑光。这里读的是**真 `damage-fx.js` 的判定函数**
    （探针按页面顺序加载 `anim.js` + `fx-core.js` + `fx-thunder.js` + `fx-fire.js` +
    `effects.js` + `damage-fx.js`），不是另抄一份。
    """
    playable = damage_fx_probe["naturePlayable"]
    assert playable["null"] is True, f"`null` 必须视同无属性（会播）：{playable}"
    assert playable["undefined"] is True, f"缺字段同样是无属性：{playable}"
    assert playable["NORMAL"] is True, f"显式 NORMAL 照旧播：{playable}"
    assert playable["THUNDER"] is True, f"雷电票 01 接进来了，必须播：{playable}"
    assert playable["FIRE"] is True, f"火焰票 03 接进来了，必须播：{playable}"
    assert playable["ICE"] is True, f"未登记属性 fail-open 回落无属性：{playable}"


def test_the_damage_fx_nature_dispatch_is_single_sourced(damage_fx_probe: dict) -> None:
    """票 01 / 03：属性 → 画面模块的查表只有 `damageFxRendererFor` 一处，未知属性 fail-open。

    顺带钉住字段表：剑 6 个 / 雷 6 个 / 火 6 个，各自由自己的 `DEFAULT_TIMING` 生成——
    `damage-fx.js` 里不许再写第二份名单（`damageFxTiming` 只按 `TIMING_PREFIX` + 字段名拼键）。
    """
    probe = damage_fx_probe
    renderer = probe["rendererFor"]
    assert renderer["thunder"] is True, "THUNDER 必须交给 SgsThunderFX"
    assert renderer["fire"] is True, "FIRE 必须交给 SgsFireFX（票 03 开闸）"
    assert renderer["normal"] is True and renderer["explicitNormal"] is True, (
        "null / NORMAL 都回 SgsDamageFX"
    )
    assert renderer["unknown"] is True, "未登记属性 fail-open 回落剑光（spec §2）"
    assert probe["thunderWithoutModule"] is True, (
        "雷电是已接家族：SgsThunderFX 缺件时**不**回落剑光（fail-open 只给未登记属性）"
    )
    assert probe["fireWithoutModule"] is True, (
        "火焰同理：SgsFireFX 缺件就不播，不把火杀演成无属性剑光"
    )

    fields = probe["fieldsFor"]
    assert fields["sword"] == ["total", "flight", "impact", "fade", "strobe", "split"]
    assert fields["thunder"] == [
        "total", "flight", "impact", "fade", "boom", "strobe", "flash",
    ], (
        f"雷电的字段集由它自己的 DEFAULT_TIMING 推导（票 11：4 档多一个 boom）："
        f"{fields['thunder']}"
    )
    assert fields["fire"] == [
        "total", "flight", "impact", "fade", "boom", "strobe", "flash",
    ], (
        f"火的字段集由它自己的 DEFAULT_TIMING 推导（不需要剑光的 split，但多一个 boom）："
        f"{fields['fire']}"
    )
    thunder = probe["timingThunder"]
    assert set(thunder["1"]) == {
        "damage_fx_thunder_1_total", "damage_fx_thunder_1_flight",
        "damage_fx_thunder_1_impact", "damage_fx_thunder_1_fade",
    }, f"1 点雷没有 strobe / flash / boom，不该硬造：{sorted(thunder['1'])}"
    assert set(thunder["3"]) == {
        f"damage_fx_thunder_3_{field}" for field in fields["thunder"] if field != "boom"
    }, f"3 点雷没有 boom（只有 4 档有）：{sorted(thunder['3'])}"
    assert set(thunder["4"]) == {f"damage_fx_thunder_4_{field}" for field in fields["thunder"]}, (
        f"4 点雷的键块 = 整套字段（含 boom）：{sorted(thunder['4'])}"
    )
    fire = probe["timingFire"]
    assert set(fire["1"]) == {
        "damage_fx_fire_1_total", "damage_fx_fire_1_flight",
        "damage_fx_fire_1_impact", "damage_fx_fire_1_fade",
    }, f"1 点火没有爆燃 / 屏闪，不该硬造 strobe / flash / boom：{sorted(fire['1'])}"
    assert set(fire["3"]) == {
        "damage_fx_fire_3_total", "damage_fx_fire_3_flight",
        "damage_fx_fire_3_impact", "damage_fx_fire_3_boom",
        "damage_fx_fire_3_strobe", "damage_fx_fire_3_flash",
    }, f"3 点火有爆燃 / 屏闪，但尾段是 boom 不是 fade：{sorted(fire['3'])}" 
    assert probe["cap"] == 3, "cap 缺省 3（生效值按属性读 anim.ini，见票 02）"


def test_the_server_damage_natures_are_the_ones_the_frontend_dispatches(
    damage_fx_probe: dict,
) -> None:
    """服务端的 `DamageNature` = 前端分派表认识的属性名（`null` 另算"无属性"）。

    `api/damage_events_after` 原样下发 `Engine.damage_events` 的 `nature`（`None` 保持
    `None`）；属性名的真源是 `src/sgs/effects/behaviors.py:DamageNature`。这条把两边对在
    一起：前端分派表每加一族，服务端枚举里必须真有这个值（反之枚举加值也逼前端跟上）。
    """
    behaviors = (REPO_ROOT / "src" / "sgs" / "effects" / "behaviors.py").read_text(encoding="utf-8")
    start = behaviors.find("class DamageNature(str, Enum):")
    assert start >= 0, "behaviors.py 里找不到 DamageNature 枚举"
    end = behaviors.find("\nclass ", start + 1)
    body = behaviors[start:] if end < 0 else behaviors[start:end]
    natures = set(re.findall(r'=\s*"([A-Z]+)"', body))
    assert natures == {"NORMAL", "FIRE", "THUNDER"}, f"服务端的伤害属性取值变了：{sorted(natures)}"

    # 每个枚举值都**调一次真函数**（不是 grep 源码）：家族归一、能不能播、画面模块、闪档。
    dispatch = damage_fx_probe["natureDispatch"]
    expected = {
        "NORMAL": {
            "kind": "NORMAL", "playable": True,
            "renderer": "SgsDamageFX", "flash": None,
        },
        "THUNDER": {
            "kind": "THUNDER", "playable": True,
            "renderer": "SgsThunderFX", "flash": "fx-flash-thunder",
        },
        "FIRE": {
            "kind": "FIRE", "playable": True,
            "renderer": "SgsFireFX", "flash": "fx-flash-fire",
        },
    }
    for nature in natures:
        assert nature in dispatch, f"前端分派表不认识服务端属性 {nature}"
        assert dispatch[nature] == expected[nature], (
            f"{nature} 的分派结果与期望不一致：{dispatch[nature]} != {expected[nature]}"
        )


def test_the_damage_fx_offstage_sword_path_starts_outside_the_screen(
    damage_fx_stage_probe: dict,
) -> None:
    """评审修复：`source == null` 的"从画面外飞入"补**几何断言**（不只有代码路径）。

    覆盖层在无来源时把来源矩形整块挪到画面左外（`cx = -dst.w / 2 - 200`，与
    `effects.js:damageFxPlanFor` 同形），fx-core 解出的航线起点 `stage.a.x` 必须 < 0；
    有来源时起点在画面内。烟测 `U-DMG-06` / `U-DMG-06b` 从**真实产出路径**读
    `#t-damage-fx` 的 `data-damage-fx-sword-x` 钉同一件事。
    """
    probe = damage_fx_stage_probe
    offstage = probe["offstage"]
    onstage = probe["onscreen"]
    assert offstage["stage"]["a"]["x"] < 0, (
        f"无来源 ⇒ 航线起点在画面外：a.x = {offstage['stage']['a']['x']}"
    )
    assert offstage["stage"]["src"]["cx"] < 0, (
        f"来源块的矩形整块在画面外：src.cx = {offstage['stage']['src']['cx']}"
    )
    assert onstage["stage"]["a"]["x"] > 0, (
        f"有来源 ⇒ 起点在画面内：a.x = {onstage['stage']['a']['x']}"
    )
    assert onstage["stage"]["a"]["x"] > offstage["stage"]["a"]["x"], "两者必须真的不同"


# ---------------------------------------------------------------------------
# damage-fx-natures 票 01：属性家族（第一族 = 雷电）
#
# 三件事分开钉：
# 1. **清单 / 静态契约**：两份新脚本进清单、按家族顺序、仍是严格模式普通脚本（上面两条
#    用例已按 `_DAMAGE_FX_GLOBALS` 覆盖），雷的键块住进 `anim.ini`；
# 2. **画面模块的形状**：`SgsThunderFX` 与 `SgsDamageFX` 同形（`create` / `gameTiming` /
#    `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS`），双时间轴、四条钳制、`bare` 只出
#    特效、无来源走「天降」；
# 3. **整屏着色闪**：`.fx-flash` 是着色绝对定位子层，**不是** `#table-shell` 的 `filter`。
#
# 行为（层出现 / 天降 / 混批 / 屏闪窗口 / 音效）归烟测 `U-DMG-02*` / `U-DMG-09*`。
# ---------------------------------------------------------------------------

_THUNDER_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 记录型 2D 上下文：雷的 `create()` / `draw()` 全走真代码，像素不参与断言。 */
function makeCtx() {
  const gradient = { addColorStop() {} };
  return new Proxy({}, {
    get(target, prop) {
      if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
      if (prop === "measureText") return () => ({ width: 10 });
      if (prop in target) return target[prop];
      const fn = () => {};
      target[prop] = fn;
      return fn;
    },
    set(target, prop, value) { target[prop] = value; return true; },
  });
}

function makeCanvas() {
  const ctx = makeCtx();
  return { width: 0, height: 0, getContext: () => ctx };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout,
  document: {
    getElementById: () => null,
    createElement: (tag) => (tag === "canvas" ? makeCanvas() : {
      style: {}, setAttribute() {}, appendChild() {},
    }),
  },
});
context.globalThis = context;
context.window = context;

vm.runInContext(readFileSync(staticPath("fx-thunder.js"), "utf8"), context,
                { filename: "fx-thunder.js" });

const report = vm.runInContext(`(() => {
  const th = SgsThunderFX;
  const dst = { cx: 600, cy: 300, w: 240, h: 160 };
  const src = { cx: 200, cy: 300, w: 240, h: 160 };
  const make = (opts) => th.create(document.createElement("canvas"), opts);
  const game = (id, extra) => make(Object.assign({
    variant: id, profile: "game", amount: id, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src, dst }, numberKeepOut: 70,
  }, extra || {}));
  const shapes = {};
  const drawn = { sky: "ok", export: "ok" };
  for (const id of [1, 2, 3, 4]) {
    const fx = game(id);
    shapes[id] = {
      keys: Object.keys(fx).sort(),
      duration: fx.duration,
      profile: fx.profile,
      timing: fx.timing,
      timeline: fx.timeline,
      metrics: fx.metrics,
      stage: { sky: fx.stage.sky, a: fx.stage.a, b: fx.stage.b, u: fx.stage.u },
    };
    drawn[id] = "ok";
    try {
      for (const t of [0, 0.1, 0.3, 0.6, 1.0, 1.4, 1.7, 1.99]) fx.draw(t);
    } catch (error) { drawn[id] = String(error && error.stack || error); }
  }
  const sky = game(3, { stage: { src: null, dst } });
  try { for (const t of [0, 0.3, 0.9, 1.6]) sky.draw(t); } catch (error) { drawn.sky = String(error); }
  const onstage = game(1);
  const six = make({
    variant: 4, profile: "game", amount: 6, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src, dst },
  });
  const exported = make({ variant: 4, profile: "export", amount: 6, dpr: 1 });
  try {
    for (const t of [0, 0.5, 1.0, 2.0, 2.2, 3.0, 5.0]) exported.draw(t);
  } catch (error) { drawn.export = String(error && error.stack || error); }
  return JSON.stringify({
    fields: th.TIMING_FIELDS, keys: th.TIMING_KEYS, defaults: th.DEFAULT_TIMING,
    maxTotal: th.MAX_TOTAL_MS, prefix: th.TIMING_PREFIX,
    frozen: [Object.isFrozen(th.TIMING_FIELDS), Object.isFrozen(th.TIMING_KEYS)],
    shapes,
    sky: { sky: sky.stage.sky, a: sky.stage.a, src: sky.stage.src },
    onstage: { sky: onstage.stage.sky, a: onstage.stage.a, b: onstage.stage.b },
    six: { amount: six.amount, variant: six.variant, timeline: six.timeline },
    export: { duration: exported.duration, profile: exported.profile, timeline: exported.timeline },
    clamps: {
      total: th.gameTiming(1, { damage_fx_thunder_1_total: 9999 }).ms.total,
      impact: th.gameTiming(2, { damage_fx_thunder_2_total: 400, damage_fx_thunder_2_impact: 900 }).ms.impact,
      flight: th.gameTiming(3, { damage_fx_thunder_3_impact: 300, damage_fx_thunder_3_flight: 800 }).ms.flight,
      fade: th.gameTiming(4, { damage_fx_thunder_4_total: 1000, damage_fx_thunder_4_impact: 800, damage_fx_thunder_4_fade: 900 }).ms.fade,
      boom: th.gameTiming(4, { damage_fx_thunder_4_total: 1000, damage_fx_thunder_4_impact: 800, damage_fx_thunder_4_boom: 900 }).ms.boom,
      flash: th.gameTiming(3, { damage_fx_thunder_3_flash: 2 }).ms.flash,
      junk: th.gameTiming(2, { damage_fx_thunder_2_total: "abc", damage_fx_thunder_2_flight: -5 }).ms,
      missing: th.gameTiming(1, { damage_fx_thunder_1_total: 1600 }).ms,
    },
    drawn,
  });
})()`, context, { filename: "thunder_probe.js" });
process.stdout.write(report);
"""


def _thunder_probe() -> dict:
    """跑真 `fx-thunder.js`（node vm + 记录型 2D 上下文），拿回解算 / 实例 / 天降的实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "thunder_probe.mjs"
        probe.write_text(_THUNDER_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"雷电探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def thunder_probe() -> dict:
    """一次探针跑完，四条用例共用。"""
    return _thunder_probe()


def test_the_thunder_family_scripts_are_listed_next_to_their_sword_twins() -> None:
    """票 01 §7：清单插两行——`fx-thunder.js` 紧跟 `fx-core.js`、`sfx-thunder.js` 紧跟
    `sfx.js`，两份都在 `sfx-ui.js` 之前（音效 UI 的声道池要读它们的 `gameTiming`）。"""
    srcs = _script_srcs()
    for name in ("fx-thunder.js", "sfx-thunder.js"):
        assert name in srcs, f"index.html 的脚本清单里必须有 {name}：{srcs}"
    assert srcs.index("fx-core.js") < srcs.index("fx-thunder.js") < srcs.index("sfx.js"), (
        "画面家族：fx-core.js → fx-thunder.js，都排在音效组之前"
    )
    assert srcs.index("sfx.js") < srcs.index("sfx-thunder.js") < srcs.index("sfx-ui.js"), (
        "音效家族：sfx.js → sfx-thunder.js → sfx-ui.js（音效 UI 最后）"
    )
    assert srcs.index("fx-thunder.js") < srcs.index("sfx-ui.js") < srcs.index("main.js")


def test_the_thunder_renderer_keeps_the_sword_renderer_shape(thunder_probe: dict) -> None:
    """`SgsThunderFX` 与 `SgsDamageFX` 同形：排播层不认第二种形状。

    - 五件导出（`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` /
      `TIMING_KEYS`）与剑光同名；字段名由 `DEFAULT_TIMING` 生成，`flash` 取代 `split`；
    - `create()` 返回 `draw / duration / timeline / timing / metrics.*`；
    - 每档：`duration = total`（秒）、`LAUNCH = impact − flight`、`IMPACT = impact`；
    - 牌桌档的飘字：字高 ≤ 35% 牌高、包围盒顶 ≥ 体力条下沿 + 2% 牌高（与剑光同一判据）。
    """
    probe = thunder_probe
    assert probe["prefix"] == "damage_fx_thunder_"
    assert probe["maxTotal"] == 4500, "4+ 档扩到 4.5 s（票 11 / R12）"
    assert probe["fields"] == [
        "total", "flight", "impact", "fade", "boom", "strobe", "flash",
    ], (
        "雷电不需要剑光的 split（劈屏），但要有 flash（整屏着色闪的强度）；"
        "4 档的第二段由 boom 给（与火同形）"
    )
    assert probe["keys"] == list(probe["defaults"]), "TIMING_KEYS 必须就是 DEFAULT_TIMING 的键"
    assert probe["frozen"] == [True, True], "两个导出是冻结数组（读方只许读）"
    derived: list[str] = []
    for key in probe["defaults"]:
        field = key[len(probe["prefix"]):].split("_", 1)[1]
        if field not in derived:
            derived.append(field)
    assert list(probe["fields"]) == derived, (
        f"`TIMING_FIELDS` 必须由 `DEFAULT_TIMING` 的键生成：期望 {derived}，实际 {list(probe['fields'])}"
    )

    for variant in ("1", "2", "3", "4"):
        shape = probe["shapes"][variant]
        for key in (
            "draw", "duration", "timeline", "timing", "metrics", "stage",
            "variant", "profile", "amount", "bare", "width", "height",
        ):
            assert key in shape["keys"], f"{variant} 档的实例缺少 {key}：{shape['keys']}"
        timing = shape["timing"]
        timeline = shape["timeline"]
        assert timing["total"] <= probe["maxTotal"], (
            f"{variant} 档总时长必须 ≤ SgsFireFX.MAX_TOTAL_MS（{probe['maxTotal']}）"
        )
        assert shape["duration"] == pytest.approx(timing["total"] / 1000)
        assert timeline["DURATION"] == pytest.approx(shape["duration"])
        assert timeline["IMPACT"] == pytest.approx(timing["impact"] / 1000)
        assert timeline["LAUNCH"] == pytest.approx((timing["impact"] - timing["flight"]) / 1000)
        assert 0 < timeline["LAUNCH"] < timeline["IMPACT"] < timeline["DURATION"]
        assert timing["strobe"] >= 0
        assert 0 < timing["flash"] <= 1
        metrics = shape["metrics"]
        assert metrics["number"] > 0
        assert metrics["numberBox"]["height"] == pytest.approx(metrics["number"])
        assert metrics["number"] <= 0.35 * metrics["card"]["h"] + 0.05, (
            "字高不得超过牌高 35%（压住体力读数）"
        )
        assert metrics["numberBox"]["top"] >= metrics["keepOut"] + 0.02 * metrics["card"]["h"] - 0.05, (
            "飘字包围盒的顶边不得压到体力条（留 2% 牌高余量）"
        )
        assert probe["drawn"][variant] == "ok", f"{variant} 档逐帧绘制抛错：{probe['drawn'][variant]}"

    assert probe["shapes"]["1"]["timing"]["strobe"] == 0, "1 / 2 档没有整屏闪"
    assert probe["shapes"]["2"]["timing"]["strobe"] == 0
    assert probe["shapes"]["3"]["timing"]["strobe"] == 160
    assert probe["shapes"]["4"]["timing"]["strobe"] == 260
    # 档位只决定强度，飘字写真实点数（amount ≥ 5 仍播 4 档）。
    assert probe["six"]["variant"] == 4
    assert probe["six"]["amount"] == 6, "飘字数字来自服务端 amount，不是档位号"


def test_anim_ini_lists_the_thunder_durations_per_variant(thunder_probe: dict) -> None:
    """雷键块与 `SgsThunderFX.DEFAULT_TIMING` 逐键同值，且四条不变式成立。

    键表**不在测试里写第二份**：`SgsThunderFX.TIMING_KEYS` 是唯一真源，这里只与磁盘上的
    `anim.ini` 对表（同剑光票 10 的姿态）。
    """
    entries = {
        key: value for key, value in _ini_entries().items()
        if _THUNDER_TIMING_KEY.match(key)
    }
    expected = set(thunder_probe["keys"])
    assert set(entries) == expected, (
        f"雷的时长键必须与 fx-thunder 的 DEFAULT_TIMING 一致："
        f"缺 {sorted(expected - set(entries))}；多 {sorted(set(entries) - expected)}"
    )
    values = {key: float(value) for key, value in entries.items()}
    for variant in _DAMAGE_FX_VARIANTS:
        total = values[f"damage_fx_thunder_{variant}_total"]
        flight = values[f"damage_fx_thunder_{variant}_flight"]
        impact = values[f"damage_fx_thunder_{variant}_impact"]
        fade = values[f"damage_fx_thunder_{variant}_fade"]
        assert 0 < impact < total <= 4500, (
            f"{variant} 点雷：命中必须落在演出之内、总时长 ≤ 4500，实际 impact={impact} / total={total}"
        )
        assert 0 < flight < impact, f"{variant} 点雷：雷光必须在命中之前飞到"
        assert impact + fade <= total, (
            f"{variant} 点雷：墨痕必须在摘层之前散尽（impact + fade ≤ total），"
            f"实际 {impact} + {fade} > {total}"
        )
    totals = [values[f"damage_fx_thunder_{variant}_total"] for variant in _DAMAGE_FX_VARIANTS]
    # 四档**不必互异**：2026-11-12 用户裁定 3 档与 4 档同为 2000（3 档拉长余电、4 档拉长飞行，
    # 两条都落在同一总时长上），"四档各自独立可改"是当初的代理判据、不是目的。留下真正的不变式：
    # 点数越大，演出不得更短。
    assert totals == sorted(totals), f"点数越大，总时长不得更短：{totals}"
    # 票 11 / R12：4+ 档扩到 4.5 s 两段；**1–3 档一个字不动**（磁盘值仍是 1400 / 1500 / 2000）。
    assert totals == [1400, 1500, 2000, 4500], (
        f"1–3 档不动、4 档 4500：{totals}"
    )
    boom = values["damage_fx_thunder_4_boom"]
    assert 0 < boom <= values["damage_fx_thunder_4_total"] - values["damage_fx_thunder_4_impact"], (
        "4 档第二段（boom）是独立时长，且不得越过摘层："
        f"impact={values['damage_fx_thunder_4_impact']} + boom={boom} "
        f"> total={values['damage_fx_thunder_4_total']}"
    )
    assert "damage_fx_thunder_3_boom" not in values, "boom 只有 4 档有（1–3 档不硬造）"
    assert values["damage_fx_thunder_3_strobe"] > 0
    assert values["damage_fx_thunder_4_strobe"] > values["damage_fx_thunder_3_strobe"], (
        "4 点雷的整屏闪比 3 点更长"
    )
    for variant in (3, 4):
        flash = values[f"damage_fx_thunder_{variant}_flash"]
        assert 0 < flash <= 1, f"{variant} 点雷的 flash 是 0..1 的强度（不是毫秒）：{flash}"
    # 2026-11-12 用户裁定（表现层白名单 A）：雷的时长数值由用户自由调（内置默认只作缺键兜底），不比对。


def test_the_thunder_export_chain_keeps_the_material_package_timeline(
    thunder_probe: dict,
) -> None:
    """导出档（profile 缺省）照抄素材页的 5~6 秒链——node 探针逐帧导静帧靠它。

    牌桌档（game）只改**秒数**，不改画法：同一个 `draw(t)`，时间轴上的关键点由 `gameTiming`
    解出来。这条只钉导出档与四条钳制。
    """
    export = thunder_probe["export"]
    assert export["profile"] == "export"
    assert export["duration"] == pytest.approx(6.0), "4 档的素材页时长 6.0s"
    timeline = export["timeline"]
    assert timeline["DURATION"] == pytest.approx(6.0)
    assert timeline["LAUNCH"] == pytest.approx(0.84)
    assert timeline["IMPACT"] == pytest.approx(1.00)
    assert timeline["NUM_AT"] == pytest.approx(1.24)
    assert timeline["SKY_AT"] == pytest.approx(2.10)
    assert timeline["EXPLODE"] == pytest.approx(2.20)
    assert timeline["NUM2_AT"] == pytest.approx(2.48)
    assert timeline["STORM_IN"] == pytest.approx(1.04)
    assert timeline["STORM_OUT1"] == pytest.approx(5.80)
    assert thunder_probe["drawn"]["export"] == "ok"

    clamps = thunder_probe["clamps"]
    assert clamps["total"] == 4500, "单档总时长上限 4500（4+ 档 4.5 s；与火同档）"
    assert clamps["impact"] == 400, "impact ≤ total"
    assert clamps["flight"] == 300, "flight ≤ impact"
    assert clamps["fade"] == 200, "impact + fade ≤ total（否则层摘了墨痕还没散）"
    assert clamps["boom"] == 200, "boom ≤ total - impact（第二段不得越过摘层）"
    assert clamps["flash"] == 1, "flash 钳在 0..1"
    assert clamps["junk"]["total"] == 1500 and clamps["junk"]["flight"] == 115, (
        "非法值（非数字 / 负数）退回内置默认"
    )
    assert clamps["missing"] == {
        "total": 1600, "flight": 110, "impact": 300, "fade": 700,
        "boom": 0, "strobe": 0, "flash": 0.6,
    }, "只改一个键，其余退回内置默认（1 档没有 boom ⇒ 0）"


def test_the_thunder_sky_branch_starts_above_the_screen(thunder_probe: dict) -> None:
    """无来源（`src === null`）⇒「天降」：不画来源雷印，起笔锚在**画面上方**。

    与剑光的"从画面左侧外飞入"是两种形状：剑光的 `a.x < 0`（烟测 `U-DMG-06`），雷的
    `a.y < 0`（烟测 `U-DMG-09`）。默认 108 牌堆那 2 张【闪电】就是这个形状。
    """
    sky = thunder_probe["sky"]
    assert sky["sky"] is True, "无来源必须走天降分支（stage.sky）"
    assert sky["src"] is None, "天降不猜来源座位（src 保持 null）"
    assert sky["a"]["y"] < 0, f"雷从画面上方进入：a.y = {sky['a']['y']}"
    assert sky["a"]["x"] > 0, f"起笔落在目标牌正上方：a.x = {sky['a']['x']}"
    assert thunder_probe["drawn"]["sky"] == "ok"

    onstage = thunder_probe["onstage"]
    assert onstage["sky"] is False, "有来源时不走天降"
    assert onstage["a"]["y"] > 0 and onstage["b"]["y"] > 0, "两个锚点都在画面内"


# ---------------------------------------------------------------------------
# damage-fx-natures 票 03：属性家族（第二族 = 火焰）
#
# 与票 01 的雷电拆成同样的三块：
# 1. **清单 / 静态契约**：两份新脚本进清单、按家族顺序、仍是严格模式普通脚本（上面
#    `_DAMAGE_FX_GLOBALS` 那条用例已覆盖全局名与"不发请求 / 不碰 DOM"），火的键块进 `anim.ini`；
# 2. **画面模块的形状**：`SgsFireFX` 与 `SgsThunderFX` / `SgsDamageFX` 同形（`create` /
#    `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS`），双时间轴、四条钳制、
#    `bare` 只出特效、`src === null` 走"画面外进场"；
# 3. **整屏暖白闪**：`.fx-flash-fire`（票 01 已建的着色子层通道，本票只开火那一档）。
#
# 行为（层出现 / 混批 / 屏闪窗口 / 音效）归烟测 `U-DMG-17*` / `U-SFX-07*`。
# ---------------------------------------------------------------------------

_FIRE_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 记录型 2D 上下文：火的 `create()` / `draw()` 全走真代码，像素不参与断言；只把
 * `fillText` 的文本记下来——"飘字在正确的那一段画面里才出现"是行为判据，不是像素判据。 */
function makeCtx() {
  const gradient = { addColorStop() {} };
  const target = { texts: [] };
  return new Proxy(target, {
    get(obj, prop) {
      if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
      if (prop === "measureText") return () => ({ width: 10 });
      if (prop === "fillText") return (text) => { obj.texts.push(String(text)); };
      if (prop in obj) return obj[prop];
      const fn = () => {};
      obj[prop] = fn;
      return fn;
    },
    set(obj, prop, value) { obj[prop] = value; return true; },
  });
}

function makeCanvas() {
  const ctx = makeCtx();
  return { width: 0, height: 0, getContext: () => ctx };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout,
  document: {
    getElementById: () => null,
    createElement: (tag) => (tag === "canvas" ? makeCanvas() : {
      style: {}, setAttribute() {}, appendChild() {},
    }),
  },
});
context.globalThis = context;
context.window = context;

vm.runInContext(readFileSync(staticPath("fx-fire.js"), "utf8"), context,
                { filename: "fx-fire.js" });

const report = vm.runInContext(`(() => {
  const fx = SgsFireFX;
  const dst = { cx: 600, cy: 300, w: 240, h: 160 };
  const src = { cx: 200, cy: 300, w: 240, h: 160 };
  const make = (opts) => fx.create(document.createElement("canvas"), opts);
  const game = (id, extra) => make(Object.assign({
    variant: id, profile: "game", amount: id, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src, dst }, numberKeepOut: 70,
  }, extra || {}));
  const shapes = {};
  const drawn = { export: "ok", offstage: "ok" };
  for (const id of [1, 2, 3, 4]) {
    const inst = game(id);
    shapes[id] = {
      keys: Object.keys(inst).sort(),
      duration: inst.duration,
      profile: inst.profile,
      timing: inst.timing,
      timeline: inst.timeline,
      metrics: inst.metrics,
      stage: { a: inst.stage.a, b: inst.stage.b, u: inst.stage.u, offstage: inst.stage.offstage },
    };
    drawn[id] = "ok";
    try {
      const dur = inst.duration;
      for (let step = 0; step <= 16; step += 1) inst.draw((dur * step) / 16);
    } catch (error) { drawn[id] = String(error && error.stack || error); }
  }
  const off = game(1, { stage: { src: null, dst } });
  try { for (const t of [0, 0.2, 0.6, 1.2]) off.draw(t); } catch (error) { drawn.offstage = String(error); }
  /* 3 点档：飘字只该在"最后一击 → 收尾"那一段出现（画面内部按素材页秒数画，靠 warp 对齐；
   * 单位一旦错位，飘字就会跑到爆炸之前——票 03 实机目视时真踩过这一条）。
   * 采样点从**时间轴自己**算（命中前 / 最后一击到飘字之间 / 飘字之后），不写死秒数：
   * 改 anim.ini 或排期比例时，这条断言不跟着红。 */
  const numCanvas = document.createElement("canvas");
  const numClock = fx.gameTiming(3);
  const threeT = numClock.timeline;
  const numFx = fx.create(numCanvas, {
    variant: 3, profile: "game", amount: 3, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src, dst }, numberKeepOut: 70,
  });
  const numCtx = numCanvas.getContext("2d");
  const marks = {
    beforeImpact: Math.max(0, threeT.IMPACT - Math.max(0.02, threeT.IMPACT * 0.4)),
    beforeNumber: (threeT.LAST_IMPACT + threeT.NUM_AT) / 2,
    afterNumber: (threeT.NUM_AT + threeT.DURATION) / 2,
  };
  const numberAt = {};
  for (const key of Object.keys(marks)) {
    numCtx.texts = [];
    numFx.draw(marks[key]);
    numberAt[key] = numCtx.texts.indexOf("-3") >= 0;
  }
  const six = make({
    variant: 4, profile: "game", amount: 6, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src, dst },
  });
  const exported = make({ variant: 4, profile: "export", amount: 6, dpr: 1 });
  try {
    for (const t of [0, 0.5, 1.0, 1.5, 2.2, 3.0, 5.0, 6.1]) exported.draw(t);
  } catch (error) { drawn.export = String(error && error.stack || error); }
  return JSON.stringify({
    fields: fx.TIMING_FIELDS, keys: fx.TIMING_KEYS, defaults: fx.DEFAULT_TIMING,
    maxTotal: fx.MAX_TOTAL_MS, prefix: fx.TIMING_PREFIX,
    frozen: [Object.isFrozen(fx.TIMING_FIELDS), Object.isFrozen(fx.TIMING_KEYS)],
    shapes,
    offstage: { stage: { a: off.stage.a, b: off.stage.b, offstage: off.stage.offstage }, drawn: drawn.offstage },
    six: { amount: six.amount, variant: six.variant, timeline: six.timeline },
    numberAt: numberAt,
    export: { duration: exported.duration, profile: exported.profile, timeline: exported.timeline },
    clamps: {
      total: fx.gameTiming(1, { damage_fx_fire_1_total: 9999 }).ms.total,
      impact: fx.gameTiming(2, { damage_fx_fire_2_total: 400, damage_fx_fire_2_impact: 900 }).ms.impact,
      flight: fx.gameTiming(3, { damage_fx_fire_3_impact: 300, damage_fx_fire_3_flight: 800 }).ms.flight,
      fade: fx.gameTiming(2, { damage_fx_fire_2_total: 1000, damage_fx_fire_2_impact: 800, damage_fx_fire_2_fade: 900 }).ms.fade,
      boom: fx.gameTiming(3, { damage_fx_fire_3_total: 3000, damage_fx_fire_3_impact: 300, damage_fx_fire_3_boom: 2000 }).ms.boom,
      boomClamped: fx.gameTiming(3, { damage_fx_fire_3_total: 1200, damage_fx_fire_3_impact: 300, damage_fx_fire_3_boom: 5000 }).ms.boom,
      flash: fx.gameTiming(3, { damage_fx_fire_3_flash: 2 }).ms.flash,
      junk: fx.gameTiming(2, { damage_fx_fire_2_total: "abc", damage_fx_fire_2_flight: -5 }).ms,
      missing: fx.gameTiming(1, { damage_fx_fire_1_total: 1600 }).ms,
    },
    drawn,
  });
})()`, context, { filename: "fire_probe.js" });
process.stdout.write(report);
"""


def _fire_probe() -> dict:
    """跑真 `fx-fire.js`（node vm + 记录型 2D 上下文），拿回解算 / 实例 / 画面外进场的实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "fire_probe.mjs"
        probe.write_text(_FIRE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"火焰探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def fire_probe() -> dict:
    """一次探针跑完，四条用例共用。"""
    return _fire_probe()


def test_the_fire_family_scripts_are_listed_next_to_their_thunder_twins() -> None:
    """票 03 §4：清单插两行，顺序 = 画面 `fx-core → fx-thunder → fx-fire`、音效
    `sfx → sfx-thunder → sfx-fire`，全部在 `sfx-ui.js` 之前（音效 UI 的声道池要读它们的
    `gameTiming`）。spec §硬约束把这条顺序逐名列出来了。"""
    srcs = _script_srcs()
    for name in ("fx-fire.js", "sfx-fire.js"):
        assert name in srcs, f"index.html 的脚本清单里必须有 {name}：{srcs}"
    order = [
        "fx-core.js", "fx-thunder.js", "fx-fire.js",
        "sfx.js", "sfx-thunder.js", "sfx-fire.js",
        "sfx-ui.js", "main.js",
    ]
    positions = [srcs.index(name) for name in order]
    assert positions == sorted(positions), (
        f"家族脚本必须按 {order} 的顺序加载，实际：{srcs}"
    )


def test_the_fire_renderer_keeps_the_sword_renderer_shape(fire_probe: dict) -> None:
    """`SgsFireFX` 与 `SgsDamageFX` / `SgsThunderFX` 同形：排播层不认第二种形状。

    - 五件导出（`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` /
      `TIMING_KEYS`）与剑、雷同名；字段名由 `DEFAULT_TIMING` 生成；
    - `create()` 返回 `draw / duration / timeline / timing / metrics.*`；
    - 每档：`duration = total`（秒）、`IMPACT = impact`、`LAUNCH = IMPACT − FLIGHT`，
      火羽串与爆炸的时刻按 spec 的三档 / 四档形状落在命中之后；
    - 牌桌档的飘字：字高 ≤ 35% 牌高、包围盒顶 ≥ 体力条下沿 + 2% 牌高（同剑 / 雷的判据）。
    """
    probe = fire_probe
    assert probe["prefix"] == "damage_fx_fire_"
    assert probe["maxTotal"] == 4500
    assert probe["fields"] == [
        "total", "flight", "impact", "fade", "boom", "strobe", "flash",
    ], (
        "火焰不需要剑光的 split（劈屏），但要有 flash（整屏着色闪的强度）与 boom"
        "（3 / 4 档爆炸 / 陨星那一段；1 / 2 档只有 fade）"
    )
    assert probe["keys"] == list(probe["defaults"]), "TIMING_KEYS 必须就是 DEFAULT_TIMING 的键"
    assert probe["frozen"] == [True, True], "两个导出是冻结数组（读方只许读）"
    derived: list[str] = []
    for key in probe["defaults"]:
        field = key[len(probe["prefix"]):].split("_", 1)[1]
        if field not in derived:
            derived.append(field)
    assert list(probe["fields"]) == derived, (
        f"`TIMING_FIELDS` 必须由 `DEFAULT_TIMING` 的键生成：期望 {derived}，实际 {list(probe['fields'])}"
    )

    # 箭数来自素材包 README §二 的四档表（独立于 `TIERS.count` 的第二处真源）。
    counts = {"1": 3, "2": 6, "3": 9, "4": 12}
    for variant in ("1", "2", "3", "4"):
        shape = probe["shapes"][variant]
        for key in (
            "draw", "duration", "timeline", "timing", "metrics", "stage",
            "variant", "profile", "amount", "bare", "width", "height",
        ):
            assert key in shape["keys"], f"{variant} 档的实例缺少 {key}：{shape['keys']}"
        timing = shape["timing"]
        timeline = shape["timeline"]
        assert timing["total"] <= probe["maxTotal"], (
            f"{variant} 档总时长必须 ≤ SgsFireFX.MAX_TOTAL_MS（{probe['maxTotal']}）"
        )
        assert shape["duration"] == pytest.approx(timing["total"] / 1000)
        assert timeline["DURATION"] == pytest.approx(shape["duration"])
        assert timeline["IMPACT"] == pytest.approx(timing["impact"] / 1000)
        assert timeline["LAUNCH"] == pytest.approx(timeline["IMPACT"] - timeline["FLIGHT"])
        assert 0 < timeline["LAUNCH"] < timeline["IMPACT"] < timeline["LAST_IMPACT"] < timeline["DURATION"], (
            f"{variant} 档的火羽串必须落在演出之内：{timeline}"
        )
        assert timeline["COUNT"] == counts[variant], "箭数来自四档表"
        assert timeline["GAP"] > 0, "相邻两支箭之间有间隔（不是同时落地）"
        assert timeline["NUM_AT"] > timeline["LAST_IMPACT"], "飘字在最后一击之后"
        assert timeline["NUM_AT"] < timeline["DURATION"]
        metrics = shape["metrics"]
        assert metrics["number"] > 0
        assert metrics["numberBox"]["height"] == pytest.approx(metrics["number"])
        assert metrics["number"] <= 0.35 * metrics["card"]["h"] + 0.05, (
            "字高不得超过牌高 35%（压住体力读数）"
        )
        assert metrics["numberBox"]["top"] >= metrics["keepOut"] + 0.02 * metrics["card"]["h"] - 0.05, (
            "飘字包围盒的顶边不得压到体力条（留 2% 牌高余量）"
        )
        assert probe["drawn"][variant] == "ok", f"{variant} 档逐帧绘制抛错：{probe['drawn'][variant]}"
        if variant in ("3", "4"):
            # 3 / 4 档是时停窗口：`boom` 就是爆炸 / 陨星那一段，必须真的占满这么长
            # （票 03 返工的直接判据——用户实机后嫌这一段太短）。
            assert timing["boom"] > 0, f"{variant} 档必须有 boom（爆炸 / 陨星段时长）"
            assert timing["fade"] == 0, f"{variant} 档的尾段由 boom 管，不再读 fade"
            tail_ms = (timeline["DURATION"] - timeline["LAST_IMPACT"]) * 1000
            assert tail_ms >= 0.9 * timing["boom"], (
                f"{variant} 档的爆炸 / 陨星段必须真的占满 boom："
                f"尾段 {tail_ms:.0f}ms / boom {timing['boom']}ms"
            )
            blast_ms = (timeline["DURATION"] - timeline["BLAST"]) * 1000
            assert blast_ms >= 1500, (
                f"{variant} 档的爆炸本身太短（返工后应 ≥1.5s）：{blast_ms:.0f}ms"
            )
        else:
            assert timing["boom"] == 0, f"{variant} 档没有爆炸段，不该有 boom"
            assert timing["fade"] > 0, f"{variant} 档的尾段是焦痕淡出（fade）"

    # 飘字只在"最后一击 → 收尾"那一段出现：画面按素材页秒数画、`draw()` 把牌桌秒数映射回去，
    # 单位一旦错位（把牌桌秒数写进 `numAt`）飘字就会跑到爆炸之前——这条从 public `draw()` 读。
    # 三个采样点由时间轴自己算（见探针）：命中前 / 最后一击到飘字之间 / 飘字之后。
    number = probe["numberAt"]
    assert number["beforeImpact"] is False, f"命中之前不许有飘字：{number}"
    assert number["beforeNumber"] is False, f"最后一击之后、飘字时刻之前仍然没有：{number}"
    assert number["afterNumber"] is True, f"飘字时刻之后到收尾之间必须出现：{number}"

    # 只有 3 / 4 档爆燃 / 天陨；1 / 2 档只有火羽与火星。
    for variant in ("1", "2"):
        assert probe["shapes"][variant]["timeline"]["BLAST"] == 0, "1 / 2 档没有爆炸"
        assert probe["shapes"][variant]["timeline"]["SKY_AT"] == 0, "1 / 2 档没有流星"
    three = probe["shapes"]["3"]["timeline"]
    assert three["BLAST"] > 0 and three["BLAST"] == pytest.approx(three["LAST_IMPACT"]), (
        "3 档：最后一支箭落地即爆燃"
    )
    assert three["EXPLODE"] == 0, "3 档没有流星"
    four = probe["shapes"]["4"]["timeline"]
    assert four["LAST_IMPACT"] < four["SKY_AT"] < four["BLAST"], (
        f"4 档：十二箭钉住 → 火云流星 → 天陨爆炸：{four}"
    )
    assert four["BLAST"] == pytest.approx(four["EXPLODE"]), "4 档的爆炸就是流星命中"
    assert probe["shapes"]["1"]["timing"]["strobe"] == 0, "1 / 2 档没有整屏闪"
    assert probe["shapes"]["2"]["timing"]["strobe"] == 0
    assert probe["shapes"]["3"]["timing"]["strobe"] == 120
    assert probe["shapes"]["4"]["timing"]["strobe"] == 160
    # 档位只决定强度，飘字写真实点数（amount ≥ 5 仍播 4 档）。
    assert probe["six"]["variant"] == 4
    assert probe["six"]["amount"] == 6, "飘字数字来自服务端 amount，不是档位号"


def test_anim_ini_lists_the_fire_durations_per_variant(fire_probe: dict) -> None:
    """火键块与 `SgsFireFX.DEFAULT_TIMING` 逐键同值，且两套不变式成立。

    键表**不在测试里写第二份**：`SgsFireFX.TIMING_KEYS` 是唯一真源，这里只与磁盘上的
    `anim.ini` 对表（同剑光票 10 / 雷电票 01 的姿态）。

    字段集是**分档**的（模块级的 `TIMING_FIELDS`）：1 / 2 档是轻演出（总时长 + 焦痕淡出
    `fade`），3 / 4 档是**时停演出**（总时长 + 爆炸 / 陨星段 `boom`）。票 03 返工的核心判据
    就在 3 / 4 档的 `boom` 与 `total` 上：尾段必须真的给足（用户实机后嫌 1.7 / 2.0s 太短）。
    """
    entries = {
        key: value for key, value in _ini_entries().items()
        if _FIRE_TIMING_KEY.match(key)
    }
    expected = set(fire_probe["keys"])
    assert set(entries) == expected, (
        f"火的时长键必须与 fx-fire 的 DEFAULT_TIMING 一致："
        f"缺 {sorted(expected - set(entries))}；多 {sorted(set(entries) - expected)}"
    )
    values = {key: float(value) for key, value in entries.items()}
    max_total = fire_probe["maxTotal"]
    for variant in _DAMAGE_FX_VARIANTS:
        total = values[f"damage_fx_fire_{variant}_total"]
        flight = values[f"damage_fx_fire_{variant}_flight"]
        impact = values[f"damage_fx_fire_{variant}_impact"]
        assert 0 < impact < total <= max_total, (
            f"{variant} 点火：命中必须落在演出之内、总时长 ≤ {max_total}，"
            f"实际 impact={impact} / total={total}"
        )
        assert 0 < flight < impact, f"{variant} 点火：火羽必须在命中之前飞到"
        if variant in (3, 4):
            boom = values[f"damage_fx_fire_{variant}_boom"]
            assert boom >= 1500, (
                f"{variant} 点火：爆炸 / 陨星段（boom）必须给足（返工下限 1500ms），实际 {boom}"
            )
            assert impact + boom <= total, (
                f"{variant} 点火：爆炸段必须在摘层之前结束（impact + boom ≤ total），"
                f"实际 {impact} + {boom} > {total}"
            )
            assert f"damage_fx_fire_{variant}_fade" not in values, (
                f"{variant} 点火由 boom 管尾段，不该再留一个 fade 键（两处真源）"
            )
        else:
            fade = values[f"damage_fx_fire_{variant}_fade"]
            assert fade > 0, f"{variant} 点火：焦痕总得有个淡出窗口"
            # 上界不在这里判：给得比剩下的时间还长时由**读者侧**钳到 `total − impact`，
            # 有效的钳制由 `test_the_fire_export_chain…` 的 `clamps["fade"]` 钉。
            assert f"damage_fx_fire_{variant}_boom" not in values, (
                f"{variant} 点火没有爆炸段，不该有 boom 键"
            )
    totals = [values[f"damage_fx_fire_{variant}_total"] for variant in _DAMAGE_FX_VARIANTS]
    # 2026-11-12 用户裁定（表现层白名单 A）：四档时长可自由调，门禁只验"点数越大，演出不得更短"。
    assert totals == sorted(totals), f"点数越大，总时长不得更短：{totals}"
    assert values["damage_fx_fire_3_strobe"] > 0
    assert values["damage_fx_fire_4_strobe"] > values["damage_fx_fire_3_strobe"], (
        "4 点火的整屏闪比 3 点更长"
    )
    for variant in (3, 4):
        flash = values[f"damage_fx_fire_{variant}_flash"]
        assert 0 < flash <= 1, f"{variant} 点火的 flash 是 0..1 的强度（不是毫秒）：{flash}"
    # 2026-11-12 用户裁定（表现层白名单 A）：火焰的时长数值由用户自由调（内置默认只作缺键兜底），不比对。


def test_the_fire_export_chain_keeps_the_material_package_timeline(fire_probe: dict) -> None:
    """导出档（profile 缺省）照抄素材页的 4.9~6.2 秒链——node 探针逐帧导静帧靠它。

    牌桌档（game）只换**节拍**：`gameTiming` 把同一批关键点（第一箭命中 / 最后一击 /
    爆炸 / 飘字 / 收尾）压到 `anim.ini` 的秒数上，画法一行不改。这条钉导出档与四条钳制。
    """
    export = fire_probe["export"]
    assert export["profile"] == "export"
    assert export["duration"] == pytest.approx(6.2), "4 档的素材页时长 6.2s"
    timeline = export["timeline"]
    assert timeline["DURATION"] == pytest.approx(6.2)
    assert timeline["LAUNCH"] == pytest.approx(0.58)
    assert timeline["IMPACT"] == pytest.approx(0.85)
    assert timeline["LAST_IMPACT"] == pytest.approx(1.51)
    assert timeline["COUNT"] == 12
    assert timeline["GAP"] == pytest.approx(0.06)
    assert timeline["SKY_AT"] == pytest.approx(1.70)
    assert timeline["BLAST"] == pytest.approx(2.14)
    assert timeline["EXPLODE"] == pytest.approx(2.14)
    assert timeline["NUM_AT"] == pytest.approx(2.52)
    assert fire_probe["drawn"]["export"] == "ok"

    clamps = fire_probe["clamps"]
    assert clamps["total"] == 4500, (
        "单档总时长上限 4500（火比雷宽：3 / 4 档是时停窗口里的两段戏；仍有上限）"
    )
    assert clamps["impact"] == 400, "impact ≤ total"
    assert clamps["flight"] == 300, "flight ≤ impact"
    assert clamps["fade"] == 200, "1 / 2 档：impact + fade ≤ total（否则层摘了焦痕还没散）"
    assert clamps["boom"] == 2000, "3 / 4 档：boom 装得下就照给定值放行"
    assert 0 < clamps["boomClamped"] < 1200, (
        f"boom 给过头时被钳到「total − 最后一击」之内：{clamps['boomClamped']}"
    )
    assert clamps["flash"] == 1, "flash 钳在 0..1"
    assert clamps["junk"]["total"] == 2200 and clamps["junk"]["flight"] == 220, (
        "非法值（非数字 / 负数）退回内置默认"
    )
    assert clamps["missing"] == {
        # 只改 total：其余字段退回内置默认；1 档的 fade（1500）被钳到剩下的 1300。
        "total": 1600, "flight": 240, "impact": 300, "fade": 1300,
        "boom": 0, "strobe": 0, "flash": 0.6,
    }, "只改一个键，其余退回内置默认（fade 按剩下的时间钳）"


def test_the_fire_without_source_starts_outside_the_screen(fire_probe: dict) -> None:
    """`source == null` 的火 ⇒ 沿用剑光先例：来源整块挪到画面左外（不猜来源，也不做"天降"）。

    票面 §1：库里三个火焰生产者（火杀 / 火攻 / 业炎）都带来源，`source: null` 的火焰不存在
    ——这条路径只为"真遇到 null"不抛错；几何判据与剑光一致（起笔 `a.x < 0`、落点仍在牌上）。
    牌桌的真实入口由 `damage-fx.js:damageFxPlanFor` 合成那块画面外矩形（`U-DMG-06` 同一条）。
    """
    offstage = fire_probe["offstage"]
    stage = offstage["stage"]
    assert stage["offstage"] is True, "无来源必须被认出来（stage.offstage）"
    assert stage["a"]["x"] < 0, f"火羽从画面左外射入：a.x = {stage['a']['x']}"
    assert stage["b"]["x"] > 0 and stage["b"]["y"] > 0, "落点仍在目标牌上"
    assert offstage["drawn"] == "ok", f"无来源那一分支逐帧绘制抛错：{offstage['drawn']}"


_FIRE_SFX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 假 Web Audio：node 没有 AudioContext，而 `SgsFireSfx` 的排程代码必须整条走一遍。
 * 每个节点只有 connect / start / stop 与参数 setter；顺手数一数**建了多少个音源**——
 * 四档的 cue 表差别很大（箭数 + 爆燃 + 天陨），节点数能把"排程真的按档展开"读出来。 */
function makeParam() {
  const p = {
    value: 0,
    setValueAtTime(v) { p.value = v; return p; },
    exponentialRampToValueAtTime(v) { p.value = v; return p; },
    linearRampToValueAtTime(v) { p.value = v; return p; },
    setTargetAtTime(v) { p.value = v; return p; },
  };
  return p;
}

function makeNode(kind, graph) {
  const node = {
    kind,
    connect() { return node; },
    disconnect() {},
    start() { graph.started += 1; },
    stop() {},
  };
  if (kind === "gain") node.gain = makeParam();
  if (kind === "oscillator") { node.frequency = makeParam(); node.type = "sine"; }
  if (kind === "bufferSource") { node.buffer = null; node.loop = false; }
  if (kind === "filter") { node.frequency = makeParam(); node.Q = makeParam(); node.type = "lowpass"; }
  if (kind === "compressor") {
    node.threshold = makeParam(); node.knee = makeParam(); node.ratio = makeParam();
    node.attack = makeParam(); node.release = makeParam();
  }
  if (kind === "panner") node.pan = makeParam();
  return node;
}

function makeGraph() {
  const graph = { nodes: 0, started: 0 };
  const ctx = {
    sampleRate: 44100,
    currentTime: 0,
    state: "running",
    destination: { connect() {} },
    resume() { return Promise.resolve(); },
    createGain() { graph.nodes += 1; return makeNode("gain", graph); },
    createOscillator() { graph.nodes += 1; return makeNode("oscillator", graph); },
    createBufferSource() { graph.nodes += 1; return makeNode("bufferSource", graph); },
    createBiquadFilter() { graph.nodes += 1; return makeNode("filter", graph); },
    createDynamicsCompressor() { graph.nodes += 1; return makeNode("compressor", graph); },
    createStereoPanner() { graph.nodes += 1; return makeNode("panner", graph); },
    createBuffer(channels, length) {
      const data = new Float32Array(Math.max(1, length));
      return {
        numberOfChannels: channels, length: data.length, sampleRate: 44100,
        getChannelData: () => data,
      };
    },
  };
  return { ctx, graph };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout, Math, Array, Float32Array, Object, JSON,
  document: { createElement: () => ({ width: 0, height: 0, getContext: () => null }) },
});
context.globalThis = context;
context.window = context;
/* 假图的构造器在外面写，但要在沙箱里调（vm 的脚本看不到外层变量）。 */
context.makeGraph = makeGraph;
vm.runInContext(readFileSync(staticPath("fx-fire.js"), "utf8"), context, { filename: "fx-fire.js" });
vm.runInContext(readFileSync(staticPath("sfx-fire.js"), "utf8"), context, { filename: "sfx-fire.js" });

const report = vm.runInContext(`(() => {
  const fx = window.SgsFireFX;
  const sfx = window.SgsFireSfx;
  const out = {};
  /* 模块级的 AudioContext 图只建一次（GRAPH 是缓存的），故四档共用一张假图、
   * 按每个档开始前的节点数取**增量**。 */
  const made = makeGraph();
  window.AudioContext = function AudioContext() { return made.ctx; };
  for (const id of [1, 2, 3, 4]) {
    const before = { nodes: made.graph.nodes, sources: made.graph.started };
    const clock = fx.gameTiming(id);
    const timeline = Object.assign({}, clock.timeline);
    const lane = sfx.create(timeline);
    let error = null;
    let started = false;
    try {
      started = lane.start();
      const frames = 24;
      for (let step = 1; step <= frames; step += 1) {
        lane.tick((clock.timeline.DURATION * step) / frames, { dmg: id });
      }
      lane.mute(true);
      lane.mute(false);
      lane.stop();
    } catch (e) { error = String(e && e.stack || e); }
    out[id] = {
      started, error,
      nodes: made.graph.nodes - before.nodes,
      sources: made.graph.started - before.sources,
      clock: {
        count: clock.timeline.COUNT,
        blast: clock.timeline.BLAST,
        explode: clock.timeline.EXPLODE,
        duration: clock.timeline.DURATION,
      },
    };
  }
  return JSON.stringify(out);
})()`, context, { filename: "fire_sfx_probe.js" });
process.stdout.write(report);
"""


def _fire_sfx_probe() -> dict:
    """跑真 `sfx-fire.js` 的排程（node vm + 假 Web Audio），四档各走一整段 tick。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "fire_sfx_probe.mjs"
        probe.write_text(_FIRE_SFX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"火焰音效探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_fire_sfx_lane_schedules_every_tier_without_a_real_audio_context() -> None:
    """`SgsFireSfx` 的排程代码整条可跑：四档都能建图、排完、收声，且档位越高音源越多。

    垫片里没有 Web Audio，烟测的 `U-SFX-07` 用的是**桩模块**（只验接线）；这条补上
    **真模块**这一侧：真 `create` / `start` / `tick` / `stop` 在假图（记录型
    `AudioContext`）上跑一遍，抓 11 个音色函数里的拼写 / 参数错误。声音本身（听感）仍只能
    在浏览器里听——`renderOffline` 接进 `?audiotest=1` 不在本票（见票 03 §已知缺口）。
    """
    probe = _fire_sfx_probe()
    for variant in ("1", "2", "3", "4"):
        tier = probe[variant]
        assert tier["error"] is None, f"{variant} 档排程抛错：{tier['error']}"
        assert tier["started"] is True, f"{variant} 档 start() 建出了共享图"
        assert tier["nodes"] > 0 and tier["sources"] > 0, f"{variant} 档一个音源都没排出来"
    assert probe["4"]["sources"] > probe["1"]["sources"], (
        "4 档（十二箭 + 火云 + 天陨）排出的音源必须明显多于 1 档（三箭）："
        f"{probe['4']['sources']} vs {probe['1']['sources']}"
    )
    assert probe["3"]["clock"]["blast"] > 0 and probe["3"]["clock"]["explode"] == 0, (
        "3 档：排出了爆燃、没有流星"
    )
    assert probe["4"]["clock"]["explode"] > probe["4"]["clock"]["blast"] - 1e-9, (
        "4 档：流星的命中就是爆炸时刻"
    )

# ---------------------------------------------------------------------------
# damage-fx-natures 票 04：真会话夹具（闪电 → 连环传导；Python 产出 / JS 消费）
#
# 夹具是**证据**，不是可以随手改的输入：由 `tools/gen_damage_fixture.py` 跑真引擎产出。
# 本文件只钉"夹具 = 今天的引擎产出"这一件事：夹具存在 / 是合法 JSON（`records` 与
# `damage_events` 两键）+ 重跑生成器**逐字节**相等。剧本形状（同批多条 / 无来源 / 雷电 /
# 事件锚点 / `hp_change`）归生成器自己的自检，消费侧（层出现 / 串行 / 时停）归烟测
# `U-DMG-18*`——两边都不在这里抄第二份。
#
# 重录只走 `--update`（默认只打印，不写盘）。
# ---------------------------------------------------------------------------

THUNDER_FIXTURE = REPO_ROOT / "tests" / "support" / "fixtures" / "thunder-conduction.json"


def test_the_thunder_conduction_fixture_is_what_todays_engine_produces() -> None:
    """夹具存在、是合法 JSON（`records` + `damage_events` 两键），且重跑生成器**逐字节**相等。

    夹具是"今天的引擎会产出什么"的冻结证据：引擎行为（判定区间 / 传导名单 / 事件字段）变了
    就这里红——先判断是"行为真的变了"（照票面改判据）还是"夹具该重录"
    （`tools/gen_damage_fixture.py --update`）。剧本形状（3 条无来源雷电 / 一目标一帧 / 事件
    锚点落在窗口里 / 三条 `hp_change`）由生成器自己的自检钉住，不在这里抄第二份。
    """
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "gen_damage_fixture.py")],
        cwd=REPO_ROOT,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    committed = THUNDER_FIXTURE.read_bytes()
    payload = json.loads(committed)
    assert isinstance(payload.get("records"), list) and payload["records"], "夹具缺 records"
    assert isinstance(payload.get("damage_events"), list), "夹具缺 damage_events"
    assert completed.stdout == committed, (
        "重跑生成器与提交的夹具不一致：先判断是引擎行为变了（那就照着改判据 / 票面），"
        "还是夹具该重录（tools/gen_damage_fixture.py --update）"
    )


# ---------------------------------------------------------------------------
# chain-death-voices 票 01：铁索连环（常态铁索贴图 + link / break 演出，**无时停**）
#
# 机械的四半：
# 1. **脚本清单 / 严格脚本 / 顺序 / 全局名**：`fx-chain.js` 跟 `fx-fire.js`、`sfx-chain.js` 跟
#    `sfx-fire.js`、两份都在 `sfx-ui.js` 之前；全局名 `SgsChainFX` / `SgsChainSfx`；不发请求、
#    不自己取 DOM（纯画布 / 声音生成器）。
# 2. **`SgsChainFX` 的形状与双时间轴**：`create` / `bakeStatic` / `MODES` / `STATIC` /
#    `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS` / `MAX_TOTAL_MS` 都在；
#    字段名由 `DEFAULT_TIMING` **生成**；`anim.ini` 的两个键与它逐键同值；钳制 800–2400。
# 3. **`.chain-line` 被整体替换成 `.chain-mark`**（虚线 ⇒ 铁索贴图画布）：全仓静态脚本里
#    不再有 `.chain-line`；`#t-self-chain` 是常驻 canvas 且 `hidden` 协议不变；CSS 四条
#    （absolute / 外扩 / pointer-events / z-index 4）+ 入链期间的抑制规则。
# 4. **排播钩子**：`stepPlayback` 里四条演出钩子的真实次序是
#    **伤害 → 卡牌语音 → 铁索 → 阵亡**（跨票次序由
#    `::test_the_playback_hooks_fire_in_damage_card_chain_death_order` 一次钉住）；
#    `renderTable` 末尾 `chainFxSync()`；
#    `commitView` 换会话时 `clearChainFx()`；`state.chainSeq` 游标 / 120ms 错开 / 200ms 同座位
#    / 在播上限 8；**两个文件里都没有 `registerPlaybackHold`**（无时停）。
#
# 行为（入链 / 解锁 / 重播保护 / 同批两条 / 版式作废 / 音效）归烟测 `U-CHAIN-01..`。
# ---------------------------------------------------------------------------

_FX_CHAIN_JS = STATIC_DIR / "fx-chain.js"
_SFX_CHAIN_JS = STATIC_DIR / "sfx-chain.js"

# chain-death-voices 票 01：本 effort 新加的两个全局名（票 02 / 03 会往这张表继续加）。
# 票 02 追加阵亡的两份（`SgsDeathFX` / `SgsDeathSfx`）；票 03 追加卡牌语音（`SgsCardVoice`）。
_FX_EXTRA_GLOBALS = {
    "fx-chain.js": "SgsChainFX",
    "sfx-chain.js": "SgsChainSfx",
    "fx-death.js": "SgsDeathFX",
    "sfx-death.js": "SgsDeathSfx",
    "sfx-voices.js": "SgsCardVoice",
}


def test_the_fx_extra_globals_are_listed_in_order_and_stay_static() -> None:
    """新演出家族的脚本：清单里有、顺序对、导全局名、不发请求、不自己取 DOM。"""
    srcs = _script_srcs()
    for name, global_name in _FX_EXTRA_GLOBALS.items():
        assert name in srcs, f"index.html 必须加载 {name}：{srcs}"
        assert (STATIC_DIR / name).is_file(), f"static/ 里缺少 {name}"
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        # 首条语句仍是 `"use strict";`（总清单用例也扫，这里就近再说一次）。
        assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
            f"{name} 的首条语句必须是 \"use strict\";"
        )
        assert re.search(rf"global\.{global_name}\s*=\s*\{{", text), (
            f"{name} 必须把入口挂在 window.{global_name}（与素材包 / 伤害家族同一姿态）"
        )
        assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", text), (
            f"{name} 是纯静态脚本：不发请求"
        )
        assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", text), (
            f"{name} 不接管 DOM（覆盖层与挂载是排播层的事）"
        )
    # 顺序：画面跟 fx-fire.js、音效跟 sfx-fire.js，两份都在 sfx-ui.js 之前。
    assert srcs.index("fx-fire.js") < srcs.index("fx-chain.js"), (
        f"fx-chain.js 必须排在 fx-fire.js 之后：{srcs}"
    )
    assert srcs.index("sfx-fire.js") < srcs.index("sfx-chain.js"), (
        f"sfx-chain.js 必须排在 sfx-fire.js 之后：{srcs}"
    )
    assert srcs.index("fx-chain.js") < srcs.index("sfx-ui.js") < srcs.index("main.js"), (
        "fx-chain.js 要在 sfx-ui.js 之前（音效读画面模块的时间表）"
    )
    assert srcs.index("sfx-chain.js") < srcs.index("sfx-ui.js"), (
        "sfx-chain.js 要在 sfx-ui.js 之前（后者按名惰性建声道）"
    )
    assert srcs.index("fx-chain.js") < srcs.index("sfx-chain.js"), (
        "画面在前、音效在后（音效的 cue 时刻从画面模块的 MODES 读）"
    )
    # 票 02：阵亡的画面紧挨 fx-chain（都在 sfx.js 之前）、音效紧挨 sfx-chain。
    assert srcs.index("fx-chain.js") < srcs.index("fx-death.js") < srcs.index("sfx.js"), (
        f"fx-death.js 必须紧跟 fx-chain.js、排在 sfx.js 之前：{srcs}"
    )
    assert srcs.index("sfx-chain.js") < srcs.index("sfx-death.js") < srcs.index("sfx-ui.js"), (
        f"sfx-death.js 必须紧跟 sfx-chain.js、排在 sfx-ui.js 之前：{srcs}"
    )
    assert srcs.index("fx-death.js") < srcs.index("sfx-death.js"), (
        "画面在前、音效在后（阵亡的音效报点从 SgsDeathFX.PARAMS 读）"
    )
    # 票 03：卡牌语音紧跟 sfx-death.js、排在 sfx-ui.js 之前（后者在同一手势 / 开关里
    # 把 unlock / mute 单向灌进来）。
    assert srcs.index("sfx-death.js") < srcs.index("sfx-voices.js") < srcs.index("sfx-ui.js"), (
        f"sfx-voices.js 必须紧跟 sfx-death.js、排在 sfx-ui.js 之前：{srcs}"
    )


def test_the_chain_fx_family_never_registers_a_playback_hold() -> None:
    """用户口径：铁索的入链 / 解锁**都没有时停**（与素材包 / 阵亡那套建议相反）。

    逐文件扫 `registerPlaybackHold`：出现即红。这条与伤害家族（3 / 4 档才登记一条）是
    **两条相反的口径**，所以必须各钉各的——不能靠"登记表里只有伤害"这种间接事实。
    """
    for name in ("fx-chain.js", "sfx-chain.js"):
        text = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        assert "registerPlaybackHold" not in text, (
            f"{name} 不许登记回放暂停：铁索演出无时停（spec §硬约束）"
        )
        assert "playbackHold" not in text, f"{name} 连暂停判据的名字都不该认识"
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    assert 'registerPlaybackHold("damage"' in damage_fx, (
        "反向对照：伤害家族仍只登记自己那一条（本条不是把登记表整个禁掉）"
    )


_CHAIN_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ini = readFileSync("tools/sgs_web/static/anim.ini", "utf8");
const noteNode = { textContent: "", hidden: true };
const context = vm.createContext({
  console,
  setTimeout,
  clearTimeout,
  fetch: async () => ({ ok: true, text: async () => ini }),
  document: {
    getElementById: (id) => (id === "t-anim-note" ? noteNode : null),
    createElement: () => ({
      style: {},
      classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      appendChild() {},
      setAttribute() {},
    }),
  },
});
context.globalThis = context;
context.window = context;
context.$ = (id) => context.document.getElementById(id);
for (const name of ["anim.js", "fx-chain.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, { filename: name });
}

const report = await vm.runInContext(
  `(async () => {
     await animReady;
     const FX = SgsChainFX;
     const g = (mode, raw) => FX.gameTiming(mode, raw || {});
     return JSON.stringify({
       note: $("t-anim-note").textContent,
       animConfigKeys: Object.keys(animConfig),
       chainFromIni: {
         link: animTiming("chain_fx_link_total"),
         break: animTiming("chain_fx_break_total"),
       },
       shape: {
         create: typeof FX.create,
         bakeStatic: typeof FX.bakeStatic,
         gameTiming: typeof FX.gameTiming,
         cues: typeof FX.cues,
         modes: Object.keys(FX.MODES || {}),
         static: FX.STATIC,
         geom: typeof FX.GEOM,
         colors: typeof FX.COLORS,
       },
       durations: { link: FX.MODES.link.duration, break: FX.MODES.break.duration },
       defaults: FX.DEFAULT_TIMING,
       timingFields: FX.TIMING_FIELDS,
       timingKeys: FX.TIMING_KEYS,
       frozen: [Object.isFrozen(FX.TIMING_FIELDS), Object.isFrozen(FX.TIMING_KEYS)],
       prefix: FX.TIMING_PREFIX,
       maxTotal: FX.MAX_TOTAL_MS,
       minTotal: FX.MIN_TOTAL_MS,
       resolved: {
         link: g("link").total,
         break: g("break").total,
         linkSeconds: g("link").seconds,
         breakSeconds: g("break").seconds,
         fromIni: g("link", { chain_fx_link_total: animTiming("chain_fx_link_total") }).total,
       },
       clamps: {
         low: g("link", { chain_fx_link_total: 100 }).total,
         high: g("break", { chain_fx_break_total: 9000 }).total,
         junk: g("link", { chain_fx_link_total: "abc" }).total,
         missing: g("break", {}).total,
       },
     });
   })()`,
  context,
  { filename: "chain_fx_probe.js" },
);
console.log(report);
"""


def _chain_fx_probe() -> dict:
    """跑真 `anim.js` + 真 `fx-chain.js`（node vm），拿回形状 / 时间轴 / 钳制的实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "chain_fx_probe.mjs"
        probe.write_text(_CHAIN_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"铁索探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def chain_fx_probe() -> dict:
    """一次探针跑完，形状 / 时间轴 / 钳制几条用例共用。"""
    return _chain_fx_probe()


_CHAIN_MODES = ("link", "break")


def test_the_chain_fx_module_shape_and_its_two_timing_keys(chain_fx_probe: dict) -> None:
    """`SgsChainFX` 的形状、双时间轴的单一真源与钳制（spec §演出口径·牌桌档缺省）。

    行为的一半在 node 探针里驱动真函数（`gameTiming` 的钳制 / 缺键 / 垃圾值），另一半与磁盘上的
    `anim.ini` 对表。字段名**不是**写在测试里的第二份清单：期望值来自 `DEFAULT_TIMING`。
    """
    probe = chain_fx_probe
    shape = probe["shape"]
    for key in ("create", "bakeStatic", "gameTiming", "cues"):
        assert shape[key] == "function", f"SgsChainFX 缺 {key}()"
    assert set(_CHAIN_MODES) <= set(shape["modes"]), f"MODES 缺 link / break：{shape['modes']}"
    assert "hold" in shape["modes"], (
        "hold = 常态（入链末帧）那一档：`bakeStatic` 与它共用 frameHold，不是另一套画法"
    )
    assert shape["geom"] == "object" and shape["colors"] == "object", "GEOM / COLORS 要导出"
    static = shape["static"]
    for field in ("overL", "overR", "entry", "deg", "cardRatio"):
        assert isinstance(static.get(field), (int, float)), f"STATIC 缺 {field}：{static}"
    assert abs(float(static["overL"]) - 0.105) < 1e-9, f"左沿外扩 10.5%：{static}"
    assert abs(float(static["overR"]) - 0.092) < 1e-9, f"右沿外扩 9.2%：{static}"
    assert probe["durations"] == {"link": 1.36, "break": 1.24}, (
        f"素材页基准时长：{probe['durations']}"
    )

    # `DEFAULT_TIMING`：每模式一张子表，键就是 anim.ini 的字段名。
    defaults = probe["defaults"]
    assert set(defaults) == set(_CHAIN_MODES), f"DEFAULT_TIMING 的模式：{sorted(defaults)}"
    assert defaults["link"] == {"total": 1360}, f"link 缺省 1360ms：{defaults['link']}"
    assert defaults["break"] == {"total": 1240}, f"break 缺省 1240ms：{defaults['break']}"
    # 字段名由 `DEFAULT_TIMING` 生成（票面：字段名只有一处真源）。**次序就是契约**：
    # `TIMING_FIELDS` / `TIMING_KEYS` 是冻结**数组**、消费方按它迭代，故这里直接比序列，
    # 不先 `sorted()`（`CODING_STANDARDS.md` §4：断次序的断言不许先把次序归一化）。
    from_defaults = list(
        dict.fromkeys(field for mode in defaults.values() for field in mode)
    )
    assert list(probe["timingFields"]) == from_defaults, (
        "TIMING_FIELDS 必须按 DEFAULT_TIMING 的模式 / 字段声明次序生成（不是集合相等）："
        f"{probe['timingFields']} vs {from_defaults}"
    )
    expected_keys = [
        f"{probe['prefix']}{mode}_{field}"
        for mode, fields in defaults.items()
        for field in fields
    ]
    assert list(probe["timingKeys"]) == expected_keys, (
        "TIMING_KEYS 必须按前缀 + 模式 + 字段的声明次序生成（不是集合相等）："
        f"{probe['timingKeys']} vs {expected_keys}"
    )
    assert probe["frozen"] == [True, True], "TIMING_FIELDS / TIMING_KEYS 冻结（别被就地改写）"
    assert probe["prefix"] == "chain_fx_", f"anim.ini 前缀：{probe['prefix']}"
    assert probe["maxTotal"] == 2400 and probe["minTotal"] == 800, (
        f"钳制 800–2400ms：min={probe['minTotal']} max={probe['maxTotal']}"
    )

    # 磁盘上的 `anim.ini` 与 `DEFAULT_TIMING` **逐键同值**（用户改一份文件调时长）。
    ini = {
        key: float(value)
        for key, value in _ini_entries().items()
        if key.startswith("chain_fx_")
    }
    assert set(ini) == set(probe["timingKeys"]), (
        f"anim.ini 的键必须与 TIMING_KEYS 一致：缺 {sorted(set(probe['timingKeys']) - set(ini))}；"
        f"多 {sorted(set(ini) - set(probe['timingKeys']))}"
    )
    # 2026-11-12 用户裁定（表现层白名单 A）：铁索两个时长键的**数值**由用户自由调，这里只钉键集与规格范围。
    # 新键真的进了 animConfig，且没被当成未知键删掉 / 报错。
    anim_js = _ANIM_JS.read_text(encoding="utf-8")
    prefixes = re.search(r"^const ANIM_FOREIGN_KEY_PREFIXES = \[(?P<body>[^\]]*)\];$", anim_js, re.M)
    assert prefixes is not None, "anim.js 里找不到 ANIM_FOREIGN_KEY_PREFIXES"
    assert '"chain_fx_"' in prefixes.group("body"), (
        f"anim.js 必须把 chain_fx_ 登记成外来键（否则用户的改动被当未知键删掉）：{prefixes.group('body')}"
    )
    assert "未知键" not in probe["note"], f"chain_fx_* 不得被当成未知键（页面提示：{probe['note']}）"
    for key in probe["timingKeys"]:
        assert key in probe["animConfigKeys"], f"anim.js 没把 {key} 读进 animConfig"
    for mode in _CHAIN_MODES:
        assert probe["chainFromIni"][mode] == defaults[mode]["total"], (
            f"animTiming(chain_fx_{mode}_total) 应等于缺省值：{probe['chainFromIni']}"
        )

    # `gameTiming`：缺省 = DEFAULT_TIMING，ini 值活着，越界被夹（800–2400），垃圾值退默认。
    resolved = probe["resolved"]
    assert resolved["link"] == 1360 and resolved["break"] == 1240, f"缺省解算：{resolved}"
    assert abs(resolved["linkSeconds"] - 1.36) < 1e-9 and abs(resolved["breakSeconds"] - 1.24) < 1e-9
    assert resolved["fromIni"] == 1360, "带真 ini 值的解算也要落到 1360"
    clamps = probe["clamps"]
    assert clamps["low"] == 800, f"低于 800ms 被夹到 800：{clamps['low']}"
    assert clamps["high"] == 2400, f"高于 2400ms 被夹到 2400：{clamps['high']}"
    assert clamps["junk"] == 1360, f"非法值退回 DEFAULT_TIMING：{clamps['junk']}"
    assert clamps["missing"] == 1240, f"缺键退回 DEFAULT_TIMING：{clamps['missing']}"


def test_the_chain_playback_is_scheduled_from_the_seq_cursor_without_holding() -> None:
    """票面 §做法 1：触发点、游标、三条排播口径、两个重绘 / 换局钩子。

    「无时停」已由 `test_the_chain_fx_family_never_registers_a_playback_hold` 逐文件钉住；
    这里钉的是**反过来**的那一半：演出之外的三处次序必须由排播层自己兜住。
    """
    chain = _strip_js_comments(_FX_CHAIN_JS.read_text(encoding="utf-8"))
    session = _SESSION_JS.read_text(encoding="utf-8")
    table = (STATIC_DIR / "table.js").read_text(encoding="utf-8")

    # 排播口径（spec §演出口径·铁索连环）：错开 120ms、同座位 200ms、在播上限 8。
    assert re.search(r"^  var CHAIN_FX_MAX = 8;$", chain, re.M), "在播上限 8（超出丢队尾）"
    assert re.search(r"^  var CHAIN_FX_STAGGER_MS = 120;$", chain, re.M), "相邻错开 120ms"
    assert re.search(r"^  var CHAIN_FX_SAME_SEAT_MS = 200;$", chain, re.M), (
        "同座位 200ms 内的新一条先收掉旧的"
    )
    assert "chainQueue.length >= CHAIN_FX_MAX" in chain or "chainPlays.length >= CHAIN_FX_MAX" in chain, (
        "上限判在入队 / 排播闸门上（超出丢队尾）"
    )

    # 排播函数住在 IIFE 里（比顶层多缩进两格）：剥掉那一层再按顶层函数的形状取正文。
    body_src = re.sub(r"^  ", "", chain, flags=re.M)

    # 判据只看 delta_type（不认技能 id、不认座位之外的东西），座位取 record.seat。
    fire = _js_function(body_src, "fireChainEventsThrough")
    assert 'record.delta_type !== "chained_change"' in fire, fire
    assert "record.seat" in fire, "座位 = record.seat"
    assert "kind !== \"delta\"" in fire, "只看 delta 记录"

    # seq 游标：`state.chainSeq` 首批初始化成该批最大 seq（只切常态、不演）。
    prime = _js_function(body_src, "chainPrimeSeq")
    assert "stateRef.chainSeq" in prime and "playback.records" in prime, prime
    assert "seq > max" in prime, "取该批最大 seq"
    assert "seq > Number(state.chainSeq)" in fire, "之后只演 seq 更大的那几条"
    clear = _js_function(body_src, "clearChainFx")
    assert "state.chainSeq = null" in clear, "换局把游标清回 null（新局首批仍是历史）"

    # 入链"演完才挂常态"：开演时清掉常态贴图、同步时按抑制态重贴。
    start = _js_function(body_src, "startChainPlay")
    assert "chainClearMark" in start, "入链开演时先清常态贴图（演完才挂）"
    sync = _js_function(body_src, "chainFxSyncBody") if re.search(
        r"function chainFxSyncBody\(", chain
    ) else _js_function(chain, "chainFxSync")
    assert "chainLinkLive(seat)" in sync and "chainClearMark(mark)" in sync, (
        "入链期间不挂常态，收尾后由同一条同步补上"
    )
    assert "chainPaintMark(mark, block)" in sync, "平时按当前矩形画常态贴图"
    # 每次重绘都重贴：`renderTable` 末尾显式调（座位的调用方，不是本文件反向抓事件）。
    step_at = table.index("damageDropStalePlays();")
    sync_at = table.index("chainFxSync();")
    assert step_at < sync_at, "chainFxSync() 排在 damageDropStalePlays() 之后（同一处重绘钩子）"
    assert "chainFxSync" in table, "renderTable 必须重贴常态贴图"

    # 触发点：在伤害演出**之后**（与卡牌语音 / 阵亡的相邻次序由跨票次序用例一次钉住）。
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    damage_at = body.find("fireDamageEventsThrough(record.seq)")
    chain_at = body.find("fireChainEventsThrough(record)")
    assert damage_at >= 0 and chain_at > damage_at, (
        "铁索演出必须挂在伤害演出之后（票面 §做法 1）；真实相邻次序是 伤害 → 卡牌语音 → 铁索，"
        "见 ::test_the_playback_hooks_fire_in_damage_card_chain_death_order"
    )
    commit = _js_function(session, "commitView")
    assert "clearChainFx()" in commit, "换局要清铁索的队列 / 画布 / 计时器 / 声音"
    assert "clearDamageFx();" in commit and commit.index("clearDamageFx();") < commit.index("clearChainFx();"), (
        "两层各清各的（铁索紧跟着伤害层的清场）"
    )


def test_the_chain_sfx_is_a_one_shot_scheduler_behind_the_same_switch() -> None:
    """票面 §做法 3：`SgsChainSfx` 是**一次性排程器**，由 `sfx-ui.js` 在同一手势 / 开关里
    惰性建 **1 路**；`fx-chain.js` 只调 `chainSfxPlay` / `chainSfxStop` / `chainSfxMute`。

    三条既有口径不动：缺省静音 / `localStorage['sgs.sfx']` / 静音时不建 `AudioContext`。
    `?audiotest=1` 不扩（spec §不做）——铁索是排程器，没有逐档电平可听。
    """
    sfx_ui = (STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8")
    sfx_chain = (STATIC_DIR / "sfx-chain.js").read_text(encoding="utf-8")
    chain = _FX_CHAIN_JS.read_text(encoding="utf-8")

    # 排程器的接口（与素材包一致）。
    for name in ("unlock", "play", "stop", "mute"):
        assert re.search(rf"^\s+{name}: function", sfx_chain, re.M), (
            f"SgsChainSfx 的播放器缺 {name}()"
        )
    assert re.search(r"global\.SgsChainSfx = \{", sfx_chain), "音效入口挂 window.SgsChainSfx"
    assert "renderOffline" in sfx_chain, "离线电平读数照素材包留着（?audiotest 不扩，但仍可单跑）"

    # 一路声道：惰性建、跟着同一个手势 / 开关。
    assert re.search(r"^let chainSfxLane = null;$", sfx_ui, re.M), "铁索只有一路声道（惰性建）"
    ensure = _js_function(sfx_ui, "chainSfxEnsure")
    assert 'window.SgsChainSfx' in ensure, "按全局名惰性取模块（缺件就跳过，不报错）"
    assert "unlock" in ensure, "解锁必须走模块自己的 unlock()（手势同一个 tick）"
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "chainSfxEnsure" in modules, (
        "铁索声道要在**同一个**手势 / 开关里建（damageSfxEnsureModules 顺手建它）"
    )
    play = _js_function(sfx_ui, "chainSfxPlay")
    assert "damageSfxOn" in play and "return null" in play, (
        "「♪」关着时一声都不出、也不建 AudioContext（`SgsChainSfx.create` 都不许走到）"
    )
    assert "lane.player.play(" in play, "开着一场一声（play(mode, 0, 1)）"
    # 收尾停声认主人（评审修复）：一个 bus、后开的一声顶掉前一条 ⇒ 同批两条链差 120ms 时，
    # 先收尾的那条不许把后一条还在演的那声掐断。
    stop = _js_function(sfx_ui, "chainSfxStop")
    assert "chainSfxOwnerToken" in stop and "owner !== undefined" in stop, (
        "chainSfxStop(owner) 必须带 owner 守卫；不带参 = 换局 / 关「♪」的强制收声"
    )
    assert "play.sfxToken = chainSfxPlay(play.mode)" in chain, (
        "开演时记下这一声的主人（chainSfxPlay 返回的 owner token）"
    )
    assert "chainSfxStop(play.sfxToken)" in chain, (
        "fx-chain.js 收尾必须交回 token（只有当前声音的主人能停）"
    )
    assert "chainSfxStop();" in chain, (
        "换局 / 关「♪」的强制收声仍不带 owner（clearChainFx 走那一档）"
    )
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "chainSfxMute" in mute, "开关要灌到铁索那一路（与伤害声道同一次静音）"
    assert "SgsChainSfx" not in sfx_ui.split("DAMAGE_SFX_ENGINES = {")[1].split("};")[0], (
        "铁索**不进**伤害声道池：它是排程器，不是逐帧 tick 的播放器"
    )
    audio = _js_function(sfx_ui, "damageSfxAudiotest")
    assert "ChainSfx" not in audio and "chainSfx" not in audio, (
        "?audiotest=1 不扩到铁索（spec §不做）"
    )

    # 画面侧只调这三个口（单向缝），不自己碰 AudioContext。
    for name in ("chainSfxPlay", "chainSfxStop"):
        assert f"typeof {name} === \"function\"" in chain, (
            f"fx-chain.js 要按 typeof 守卫调 {name}（缺 sfx-ui.js 的探针里仍是一份独立排播）"
        )
    assert "AudioContext" not in chain, "画面侧不碰音频 API（音效层的事）"


# ---------------------------------------------------------------------------
# chain-death-voices 票 02：阵亡演出（`fx-death.js` / `sfx-death.js`）
#
# 判据来自票面 §验收断言 2 与 spec §演出口径「阵亡：三条覆盖规则 + 三条反向钩子」：
# 1. **`SgsDeathFX` 的形状与单时间轴**：`create` / `PARAMS` / `gameTiming` /
#    `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS` / `MAX_TOTAL_MS` 都在；
#    `PARAMS.duration = 3.05` 是基准；`anim.ini` 的 `death_fx_total` 与 `DEFAULT_TIMING`
#    逐键同值；钳制 1200–3200；各节拍按 `k = total / 3050` 等比缩放。
# 2. **两个文件里都没有 `registerPlaybackHold`**（用户口径：阵亡无时停；素材包 §3 的 hold
#    建议**不采纳**）。
# 3. **三条覆盖规则是加法**：`.seat.dead` / `.seat.dead .hero-block::after` / `.dead-tag`
#    三条基线**逐字未改**；`data-death-fx="hold"/"gone"` 只覆盖。
# 4. **`#t-death-fx` 是独立覆盖层**：与 `#t-damage-fx` 同 z-index 档，且不复用伤害层。
# 5. **排播钩子**：`stepPlayback` 里 `fireDeathEventsThrough(record.seq)` 在
#    `fireDamageEventsThrough(record.seq)` 之后；`renderTable` 末尾 `deathFxSync()`；
#    `commitView` 换会话时 `clearDeathFx()`；在播上限 2、第 3 条丢队尾；每条开演前重测 stage。
# 6. **音效**：`SgsDeathSfx` 是一次性排程器，`sfx-ui.js` 在同一个手势 / 开关里惰性建 1 路。
#
# 行为（hold / gone / 收尾 / 无时停 / 两条同批 / 第 3 条丢掉 / 轻伤害叠播 / 自己的座位 /
# 版式作废 / 换局 / 音效）归烟测 `U-DEATH-01..`。
# ---------------------------------------------------------------------------

_FX_DEATH_JS = STATIC_DIR / "fx-death.js"
_SFX_DEATH_JS = STATIC_DIR / "sfx-death.js"


def test_the_death_fx_family_never_registers_a_playback_hold() -> None:
    """用户口径：阵亡**无时停**（素材包 `SGS-INTEGRATION.md` §3 的 hold 建议**不采纳**）。

    逐文件扫 `registerPlaybackHold`：出现即红。与铁索那条同形，但**各钉各的**——两张票
    改的是不同的文件，"另一份也没登记"不是这一份的证据。反向对照仍是伤害家族（3 / 4 档
    登记一条），避免把登记表整个禁掉。
    """
    for name in ("fx-death.js", "sfx-death.js"):
        text = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        assert "registerPlaybackHold" not in text, (
            f"{name} 不许登记回放暂停：阵亡演出无时停（spec §硬约束 / 用户口径）"
        )
        assert "playbackHold" not in text, f"{name} 连暂停判据的名字都不该认识"
    damage_fx = _strip_js_comments(_DAMAGE_FX_JS.read_text(encoding="utf-8"))
    assert 'registerPlaybackHold("damage"' in damage_fx, (
        "反向对照：伤害家族仍只登记自己那一条（本条不是把登记表整个禁掉）"
    )


_DEATH_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ini = readFileSync("tools/sgs_web/static/anim.ini", "utf8");
const noteNode = { textContent: "", hidden: true };
/* `fx-death.js` 的 `create()` 要一张**真 canvas + 2D 上下文**（烘焙碎片贴图 / 画每一帧）。
 * 这里给一个记录型的空实现（与伤害舞台探针同一套）：方法全在、不画像素，但把 `fillText`
 * 记下来——"牌桌档不落印（label: ''）"这条只能靠它读。 */
const calls = [];
const originStack = [];
let origin = { x: 0, y: 0 };
const gradient = { addColorStop() {} };
const props = { globalCompositeOperation: "source-over", globalAlpha: 1, fillStyle: "" };
const ctx = new Proxy({}, {
  get(_target, prop) {
    if (prop in props) return props[prop];
    if (prop === "measureText") return () => ({ width: 10 });
    if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
    if (prop === "save") return () => { originStack.push({ ...origin }); };
    if (prop === "restore") return () => { origin = originStack.pop() || { x: 0, y: 0 }; };
    if (prop === "setTransform") return () => { origin = { x: 0, y: 0 }; };
    if (prop === "translate") {
      return (x, y) => { origin.x += Number(x) || 0; origin.y += Number(y) || 0; };
    }
    if (prop === "scale") return () => {};
    if (prop === "fillText") return (text) => calls.push({ op: "fillText", text, font: props.font });
    if (prop === "drawImage") return (image) => calls.push({ op: "drawImage", w: image && image.width });
    return () => {};
  },
  set(_target, prop, value) { props[prop] = value; return true; },
});
const makeCanvas = () => ({ width: 0, height: 0, getContext: () => ctx });
const context = vm.createContext({
  __calls: calls,
  console, Date, JSON, Object, Array, Number, String, Math, isFinite, parseInt,
  fetch: async () => ({ ok: true, text: async () => ini }),
  document: {
    getElementById: (id) => (id === "t-anim-note" ? noteNode : null),
    createElement: () => makeCanvas(),
  },
});
context.globalThis = context;
context.window = context;
context.$ = (id) => context.document.getElementById(id);
for (const name of ["anim.js", "fx-death.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, { filename: name });
}

const report = await vm.runInContext(
  `(async () => {
     await animReady;
     const FX = SgsDeathFX;
     const g = (raw) => FX.gameTiming(raw || {});
     const textsOf = (fx, at) => {
       __calls.length = 0;
       fx.draw(at);
       return __calls.filter((call) => call.op === "fillText").map((call) => call.text);
     };
     /* 落印是**烘成贴图**的（bakeStamp 在 create 时画一次），所以"有没有印"要在建实例
      * 那一步读：牌桌档 label 传空串 ⇒ 一次都不烘。 */
     const creationTexts = (opts) => {
       __calls.length = 0;
       const fx = make(opts);
       return { fx, texts: __calls.filter((call) => call.op === "fillText").map((call) => call.text) };
     };
     const tableStage = { cx: 720, cy: 405, w: 250, h: 240 };
     const view = { w: 1440, h: 810 };
     const make = (opts) => FX.create(document.createElement("canvas"), opts);
     /* 牌桌档：bare + radius 0 + label '' + 2200ms。 */
     const tableSetup = creationTexts({
       bare: true, radius: 0, label: "", dpr: 1, view, stage: tableStage,
       timing: { death_fx_total: animTiming("death_fx_total") },
     });
     const table = tableSetup.fx;
     /* 素材页档：3.05s（不压时间）+ 默认 label（会落印）。 */
     const materialSetup = creationTexts({ dpr: 1, timing: { death_fx_total: 3050 } });
     const material = materialSetup.fx;
     const defaults = make({ dpr: 1 });
     return JSON.stringify({
       note: $("t-anim-note").textContent,
       animConfigKeys: Object.keys(animConfig),
       deathFromIni: animTiming("death_fx_total"),
       shape: {
         create: typeof FX.create,
         gameTiming: typeof FX.gameTiming,
         seatOf: typeof FX.deathSeatOf,
         fire: typeof FX.fireDeathEventsThrough,
         sync: typeof FX.deathFxSync,
         clear: typeof FX.clearDeathFx,
         params: typeof FX.PARAMS,
         colors: typeof FX.COLORS,
         maxPlays: FX.MAX_PLAYS,
         defaults: FX.DEFAULT_TIMING,
         fields: FX.TIMING_FIELDS,
         keys: FX.TIMING_KEYS,
         frozen: [Object.isFrozen(FX.TIMING_FIELDS), Object.isFrozen(FX.TIMING_KEYS)],
         prefix: FX.TIMING_PREFIX,
         minTotal: FX.MIN_TOTAL_MS,
         maxTotal: FX.MAX_TOTAL_MS,
       },
       params: {
         duration: FX.PARAMS.duration,
         waves: FX.PARAMS.waves,
         holdAt: FX.PARAMS.holdAt,
         burstAt: FX.PARAMS.burstAt,
         labelAt: FX.PARAMS.labelAt,
         label: FX.PARAMS.label,
       },
       resolved: {
         plain: g(),
         fromIni: g({ death_fx_total: animTiming("death_fx_total") }),
         basis: g().basis,
         speed: g().speed,
       },
       clamps: {
         low: g({ death_fx_total: 100 }).total,
         high: g({ death_fx_total: 9000 }).total,
         junk: g({ death_fx_total: "abc" }).total,
         missing: g({}).total,
       },
       table: {
         duration: table.duration,
         total: table.total,
         speed: table.speed,
         width: table.width,
         height: table.height,
         burstAt: table.burstAt,
         holdAt: table.holdAt,
         labelAt: table.labelAt,
         pause: table.burstAt - table.holdAt,
         shards: table.shardCount,
         cracks: table.crackCount,
         label: table.tier.label,
         noStamp: tableSetup.texts.includes("阵亡") === false,
         drawsToEnd: (textsOf(table, table.duration + 10), true),
         drawsAtZero: (textsOf(table, 0), true),
       },
       material: {
         duration: material.duration,
         burstAt: material.burstAt,
         holdAt: material.holdAt,
         labelAt: material.labelAt,
         width: material.width,
         height: material.height,
         stamp: materialSetup.texts.includes("阵亡"),
       },
       defaultCreate: { duration: defaults.duration, total: defaults.total },
     });
   })()`,
  context,
  { filename: "death_fx_probe.js" },
);
console.log(report);
"""


def _death_fx_probe() -> dict:
    """跑真 `anim.js` + 真 `fx-death.js`（node vm），拿回形状 / 时间轴 / 钳制 / 缩放实测值。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "death_fx_probe.mjs"
        probe.write_text(_DEATH_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    assert result.returncode == 0, (
        f"阵亡探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def death_fx_probe() -> dict:
    """一次探针跑完，形状 / 时间轴 / 钳制 / 缩放几条用例共用。"""
    return _death_fx_probe()


def test_the_death_fx_module_shape_and_its_timing_key(death_fx_probe: dict) -> None:
    """`SgsDeathFX` 的形状、单时间轴的单一真源与钳制（spec §演出口径·牌桌档缺省）。

    一半在 node 探针里驱动真函数（`gameTiming` 的钳制 / 缺键 / 垃圾值、`create` 的缩放），
    另一半与磁盘上的 `anim.ini` 对表。字段名**不是**写在测试里的第二份清单：期望值来自
    `DEFAULT_TIMING`。
    """
    probe = death_fx_probe
    shape = probe["shape"]
    for key in ("create", "gameTiming", "seatOf", "fire", "sync", "clear"):
        assert shape[key] == "function", f"SgsDeathFX 缺 {key}()"
    assert shape["params"] == "object" and shape["colors"] == "object", "PARAMS / COLORS 要导出"
    assert shape["maxPlays"] == 2, f"在播上限 2（spec §演出口径）：{shape['maxPlays']}"

    # 素材页基准：3.05s 与四个节拍（票面 §做法 1：`PARAMS.duration = 3.05` 作基准）。
    params = probe["params"]
    assert params["duration"] == pytest.approx(3.05), f"素材页基准 3.05s：{params['duration']}"
    assert params["waves"] == [0.16, 0.52, 0.98], f"三波裂缝：{params['waves']}"
    assert params["holdAt"] == pytest.approx(1.40)
    assert params["burstAt"] == pytest.approx(1.74)
    assert params["labelAt"] == pytest.approx(2.26)
    assert params["label"] == "阵亡", "素材页缺省落印（牌桌档才传空串）"

    # `DEFAULT_TIMING`：字段名由它生成（票面：字段名只有一处真源）。
    defaults = shape["defaults"]
    assert defaults == {"total": 2200}, f"缺省 2200ms：{defaults}"
    assert list(shape["fields"]) == sorted(defaults), (
        f"TIMING_FIELDS 必须由 DEFAULT_TIMING 生成：{shape['fields']}"
    )
    expected_keys = sorted(f"{shape['prefix']}{field}" for field in defaults)
    assert sorted(shape["keys"]) == expected_keys, (
        f"TIMING_KEYS 必须由前缀 + 字段生成：{shape['keys']} vs {expected_keys}"
    )
    assert shape["frozen"] == [True, True], "TIMING_FIELDS / TIMING_KEYS 冻结（别被就地改写）"
    assert shape["prefix"] == "death_fx_", f"anim.ini 前缀：{shape['prefix']}"
    assert shape["maxTotal"] == 3200 and shape["minTotal"] == 1200, (
        f"钳制 1200–3200ms：min={shape['minTotal']} max={shape['maxTotal']}"
    )

    # 磁盘上的 `anim.ini` 与 `DEFAULT_TIMING` **逐键同值**（用户改一份文件调时长）。
    ini = {
        key: float(value)
        for key, value in _ini_entries().items()
        if key.startswith("death_fx_")
    }
    assert set(ini) == set(shape["keys"]), (
        f"anim.ini 的键必须与 TIMING_KEYS 一致：缺 {sorted(set(shape['keys']) - set(ini))}；"
        f"多 {sorted(set(ini) - set(shape['keys']))}"
    )
    # 2026-11-12 用户裁定（表现层白名单 A）：阵亡总时长由用户自由调（内置默认只作缺键兜底），不比对。
    # 新键真的进了 animConfig，且没被当成未知键删掉 / 报错。
    anim_js = _ANIM_JS.read_text(encoding="utf-8")
    prefixes = re.search(r"^const ANIM_FOREIGN_KEY_PREFIXES = \[(?P<body>[^\]]*)\];$", anim_js, re.M)
    assert prefixes is not None, "anim.js 里找不到 ANIM_FOREIGN_KEY_PREFIXES"
    assert '"death_fx_"' in prefixes.group("body"), (
        f"anim.js 必须把 death_fx_ 登记成外来键（否则用户的改动被当未知键删掉）："
        f"{prefixes.group('body')}"
    )
    assert "未知键" not in probe["note"], f"death_fx_* 不得被当成未知键（页面提示：{probe['note']}）"
    for key in shape["keys"]:
        assert key in probe["animConfigKeys"], f"anim.js 没把 {key} 读进 animConfig"
    # 2026-11-12 白名单 A：ini 的 death_fx_total 由用户自由调，只核"读进来的就是磁盘值"。
    assert probe["deathFromIni"] == ini["death_fx_total"], (
        f"animTiming(death_fx_total) 应等于磁盘值：{probe['deathFromIni']}"
    )

    # `gameTiming`：缺省 = DEFAULT_TIMING，ini 值活着，越界被夹（1200–3200），垃圾值退默认。
    resolved = probe["resolved"]
    assert resolved["plain"]["total"] == 2200, f"缺省解算：{resolved['plain']}"
    assert resolved["plain"]["seconds"] == pytest.approx(2.2)
    assert resolved["plain"]["timing"] == {"death_fx_total": 2200}
    assert resolved["basis"] == pytest.approx(3.05), "basis = 素材页基准 3.05s"
    assert resolved["fromIni"]["total"] == ini["death_fx_total"], (
        "带真 ini 值的解算要落到磁盘值（2026-11-12 白名单 A：可自由调）"
    )
    clamps = probe["clamps"]
    assert clamps["low"] == 1200, f"低于 1200ms 被夹到 1200：{clamps['low']}"
    assert clamps["high"] == 3200, f"高于 3200ms 被夹到 3200：{clamps['high']}"
    assert clamps["junk"] == 2200, f"非法值退回 DEFAULT_TIMING：{clamps['junk']}"
    assert clamps["missing"] == 2200, f"缺键退回 DEFAULT_TIMING：{clamps['missing']}"


def test_the_table_death_profile_scales_every_beat_by_the_same_k(death_fx_probe: dict) -> None:
    """票面 §做法 1：牌桌档压到 2.2s 时各节拍**等比缩放**（`k = total / 3050`）。

    素材页 3.05s 那一档逐拍不变（`burstAt` 1.74 / `holdAt` 1.40 / `labelAt` 2.26）；
    牌桌档三个节拍同乘 `k`，于是 `hold → burst` 的停顿约 0.25s（素材包 §8 的 0.2s 下限仍守）。
    牌桌档的另外三条口径也在这一条里：`bare`（不画纸底 / 样例牌）、`radius: 0`（直角武将块）、
    `label: ""`（**不落印**——游戏自己已经有「阵亡」标签）。
    """
    probe = death_fx_probe
    table = probe["table"]
    material = probe["material"]
    # 2026-11-12 用户裁定（表现层白名单 A）：`death_fx_total` 可自由调 ⇒ 节拍基准从磁盘
    # 现算，不写死 2200；3.05s 素材档是画面模块的基准（代码常量，不随 ini 变）。
    ini_total = float(_ini_entries()["death_fx_total"])
    table_seconds = ini_total / 1000
    k = ini_total / 3050
    assert table["duration"] == pytest.approx(table_seconds), (
        f"牌桌档整段 {table_seconds}s：{table['duration']}"
    )
    assert table["total"] == pytest.approx(ini_total)
    assert table["speed"] == pytest.approx(3.05 / table_seconds), (
        f"speed = 基准 / 牌桌秒：{table['speed']}"
    )
    assert table["burstAt"] == pytest.approx(1.74 * k), f"burstAt 等比缩：{table['burstAt']}"
    assert table["holdAt"] == pytest.approx(1.40 * k), f"holdAt 等比缩：{table['holdAt']}"
    assert table["labelAt"] == pytest.approx(2.26 * k), f"labelAt 等比缩：{table['labelAt']}"
    assert table["pause"] == pytest.approx(0.34 * k), f"停顿 = 0.34s × k：{table['pause']}"
    assert table["pause"] >= 0.2, f"素材包 §8：停顿不许低于 0.2s（实际 {table['pause']}）"
    assert table["label"] == "", "牌桌档 label 传空串（不落印）"
    assert table["noStamp"] is True, "牌桌档一笔「阵亡」都不许画（标签是游戏自己那份）"
    assert table["drawsAtZero"] and table["drawsToEnd"], "draw(t) 在两端都要能跑（不抛错）"
    # 画布按覆盖层的 CSS 尺寸建（内部 1:1 合成）：牌桌档的两块读数来自 view。
    assert (table["width"], table["height"]) == (1440, 810), (
        f"画布尺寸 = 覆盖层尺寸：{table['width']}x{table['height']}"
    )
    assert table["shards"] > 0 and table["cracks"] > 0, "碎片 / 裂缝都烘出来了（自检读数）"

    # 素材页那一档：3.05s，节拍**逐拍不动**，默认落印。
    assert material["duration"] == pytest.approx(3.05)
    assert material["burstAt"] == pytest.approx(1.74)
    assert material["holdAt"] == pytest.approx(1.40)
    assert material["labelAt"] == pytest.approx(2.26)
    assert (material["width"], material["height"]) == (1920, 1080), "缺省舞台仍是 1920×1080"
    assert material["stamp"] is True, "素材页档照旧落印（label 缺省 = 阵亡）"

    # 不传 timing ⇒ 牌桌档缺省（2200ms），不是素材页的 3.05s。
    assert probe["defaultCreate"]["total"] == 2200
    assert probe["defaultCreate"]["duration"] == pytest.approx(2.2)


# 三条基线样式**逐字**冻结（票面：演出只做覆盖、不改基线；摘属性后必须回到原样）。
_BASELINE_DEATH_RULES = (
    ".seat.dead, .seat.flipped { opacity: .72; }",
    ".seat.dead .hero-block::after,\n"
    ".flipped-layer {\n"
    "  position: absolute; inset: 0; z-index: 1;\n"
    "  background: rgba(120, 116, 108, .35); pointer-events: none;\n"
    "}",
    '.seat.dead .hero-block::after { content: ""; }',
    ".dead-tag {\n"
    "  position: absolute; inset: 0; z-index: 4;\n"
    "  display: flex; align-items: center; justify-content: center;\n"
    "  pointer-events: none;\n"
    "}",
)


def test_the_death_override_rules_are_additive_and_the_baseline_stays_verbatim() -> None:
    """票面 §做法 2：三条覆盖规则是**加法**，基线三条**逐字未改**。

    `renderTable` 在演出之前就把牌画成"已阵亡"，而这套演出前 1.7s 牌还得是活的 ⇒
    `hold` 压住置灰与标签、`gone` 藏掉牌本身，收尾摘属性回到基线。
    覆盖规则**不许**依赖 `.seat .hero-block { overflow: hidden }` 的裁切（那条被白光烟测钉着）。
    """
    css = _CSS_TEXT
    for rule in _BASELINE_DEATH_RULES:
        assert rule in css, f"阵亡的基线样式被改了（必须逐字保留）：{rule!r}"

    # 保持式：牌看着还活着。
    hold = _css_rule('.seat[data-death-fx="hold"]')
    assert re.search(r"opacity:\s*1\b", hold), f"hold 期间席位不置灰：{hold}"
    hidden = _css_rule('.seat[data-death-fx="hold"] .dead-tag')
    assert re.search(r"display:\s*none", hidden), f"hold 期间「阵亡」标签藏掉：{hidden}"
    # 蒙灰伪元素与标签写在**同一条**规则里（两个选择器共用 `display: none`）。
    assert '.seat[data-death-fx="hold"] .hero-block::after,' in css, (
        "hold 期间蒙灰伪元素也要藏掉（与标签同一条规则）"
    )
    assert re.search(r"display:\s*none", hidden), f"hold 期间蒙灰伪元素藏掉：{hidden}"
    # 碎了之后：牌本身藏掉（不靠"盖一张纸色矩形"）。
    gone = _css_rule('.seat[data-death-fx="gone"] .hero-block')
    assert re.search(r"visibility:\s*hidden", gone), f"gone 期间牌本身藏掉：{gone}"
    assert "overflow" not in gone and "display" not in gone, (
        f"gone 不许改裁切 / 显示方式（`overflow: hidden` 是白光那条基线）：{gone}"
    )
    # 白光那条基线一个字不动（它被烟测的白闪用例钉着）。
    assert re.search(r"overflow:\s*hidden", _css_rule(".seat .hero-block")), (
        "既有口径：白光仍裁在武将块内（这一条不许改）"
    )
    # 属性由排播层贴 / 摘；两个方向都要有（贴 = 开演 / 重绘，摘 = 收尾 / 作废 / 换局）。
    death = _strip_js_comments(_FX_DEATH_JS.read_text(encoding="utf-8"))
    assert '"data-death-fx"' in death, "排播层要贴这个属性"
    assert "setAttribute(\"data-death-fx\", phase)" in death, "贴属性（hold / gone）"
    assert "removeAttribute(\"data-death-fx\")" in death, "摘属性（收尾 / 作废 / 换局）"


def test_the_death_playback_is_scheduled_from_the_seq_cursor_without_holding() -> None:
    """票面 §做法 1：触发判据、游标、排播口径、三个钩子。

    「无时停」已由 `test_the_death_fx_family_never_registers_a_playback_hold` 逐文件钉住；
    这里钉的是**反过来**的那一半：演出之外的三处次序必须由排播层自己兜住。
    """
    death = _strip_js_comments(_FX_DEATH_JS.read_text(encoding="utf-8"))
    session = _SESSION_JS.read_text(encoding="utf-8")
    table = (STATIC_DIR / "table.js").read_text(encoding="utf-8")

    # 排播口径（spec §演出口径·阵亡）：在播上限 2、第 3 条丢队尾（不排队等）。
    assert re.search(r"^  var DEATH_FX_MAX = 2;$", death, re.M), "在播上限 2（超出丢队尾）"
    assert "deathPlays.length >= DEATH_FX_MAX" in death, "超限判在触发点上（不排队）"

    # 排播函数住在 IIFE 里（比顶层多缩进两格）：剥掉那一层再按顶层函数的形状取正文。
    body_src = re.sub(r"^  ", "", death, flags=re.M)

    # 判据只看记录（kind / timing / actor），**不认 hp_change**。
    seat = _js_function(body_src, "deathSeatOf")
    assert 'record.kind !== "timing"' in seat, seat
    assert 'record.timing !== "DEATH_BEFORE_START"' in seat, seat
    assert "record.actor" in seat, "座位 = record.actor（两种死法同形）"
    assert "hp_change" not in death, "不许用 hp_change 到 0 去猜（护甲全吸收 / 濒死被救会猜错）"
    fire = _js_function(body_src, "fireDeathEventsThrough")
    assert "deathSeatOf(record)" in fire, fire
    assert "deathCursor" in fire, "seq 游标（同一条记录只演一次）"
    assert "startDeathPlay" in fire, "交给排播闸门"

    # 每条开演前**重新量**一次 stage（版式可能刚变；量不到就不演）。
    start = _js_function(body_src, "startDeathPlay")
    assert "deathStageOf(seat, layerRect)" in start, start
    assert "deathDroppedCount += 1" in start, "量不到就丢，并记一笔读数"
    assert 'setAttribute("data-death-fx", phase)' in body_src, "开演 / 到 burstAt 都贴属性"
    assert "window.setTimeout(function () { finishDeathPlay(play); }, play.duration)" in start, (
        "摘层挂在**演出自己的计时器**上（不能等 commit / 下一批：无时停）"
    )
    assert "deathSfxPlay(0, " in start, "开演时同一声（单向缝：只调 sfx-ui 的口）"

    # 到 `burstAt` 换 `gone`：牌本身藏掉。
    gone = _js_function(body_src, "deathMarkGone")
    assert "deathSetSeatFlag(play.seat, \"gone\")" in gone, gone

    # 三个反向钩子。
    sync_at = table.index("damageDropStalePlays();")
    assert sync_at < table.index("deathFxSync();"), (
        "deathFxSync() 排在 damageDropStalePlays() 之后（同一处重绘钩子）"
    )
    commit = _js_function(session, "commitView")
    assert "clearDeathFx()" in commit, "换局要清阵亡的队列 / 画布 / 计时器 / 属性 / 声音"
    assert "clearDamageFx();" in commit and commit.index("clearDamageFx();") < commit.index("clearDeathFx();"), (
        "两层各清各的（阵亡紧跟着伤害层的清场）"
    )

    # 触发点：紧挨伤害演出的后面（同一条 seq 游标）。
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    damage_at = body.find("fireDamageEventsThrough(record.seq)")
    death_at = body.find("fireDeathEventsThrough(record.seq)")
    assert damage_at >= 0 and death_at > damage_at, (
        "阵亡演出必须挂在伤害演出之后（票面 §做法 1）"
    )
    # 属性必须**清得干净**：收尾 / 作废 / 换局三处都有摘属性的路径。
    finish = _js_function(body_src, "finishDeathPlay")
    assert "deathSetSeatFlag(play.seat, null)" in finish, finish
    assert "deathDropTimers(play)" in finish, "收尾要把两个计时器都摘掉（不留残留）"
    clear = _js_function(body_src, "clearDeathFx")
    assert "removeAttribute(\"data-death-fx\")" in clear, "换局把所有座位的属性都清掉"
    assert "deathDropTimers(play)" in clear, "换局也要摘计时器（不然还有一拍会回来）"


def test_the_death_sfx_is_a_one_shot_scheduler_behind_the_same_switch() -> None:
    """票面 §做法 3：`SgsDeathSfx` 是**一次性排程器**，由 `sfx-ui.js` 在同一手势 / 开关里
    惰性建 **1 路**；`fx-death.js` 只调 `deathSfxPlay` / `deathSfxStop` / `deathSfxMute`。

    三条既有口径不动：缺省静音 / `localStorage['sgs.sfx']` / 静音时不建 `AudioContext`。
    `?audiotest=1` 不扩（spec §不做）——阵亡是排程器，没有逐档电平可听。
    """
    sfx_ui = (STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8")
    sfx_death = (STATIC_DIR / "sfx-death.js").read_text(encoding="utf-8")
    death = _FX_DEATH_JS.read_text(encoding="utf-8")

    # 排程器的接口（与素材包一致）。
    for name in ("unlock", "play", "stop", "mute"):
        assert re.search(rf"^\s+{name}: function", sfx_death, re.M), (
            f"SgsDeathSfx 的播放器缺 {name}()"
        )
    assert re.search(r"global\.SgsDeathSfx = \{", sfx_death), "音效入口挂 window.SgsDeathSfx"
    assert "renderOffline" in sfx_death, "离线电平读数照素材包留着（?audiotest 不扩，但仍可单跑）"
    assert "SgsDeathFX" in sfx_death, "报点从画面模块的 PARAMS 读（不另抄一份时间表）"

    # 一路声道：惰性建、跟着同一个手势 / 开关。
    assert re.search(r"^let deathSfxLane = null;$", sfx_ui, re.M), "阵亡只有一路声道（惰性建）"
    ensure = _js_function(sfx_ui, "deathSfxEnsure")
    assert 'window.SgsDeathSfx' in ensure, "按全局名惰性取模块（缺件就跳过，不报错）"
    assert "unlock" in ensure, "解锁必须走模块自己的 unlock()（手势同一个 tick）"
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "deathSfxEnsure" in modules, (
        "阵亡声道要在**同一个**手势 / 开关里建（damageSfxEnsureModules 顺手建它）"
    )
    play = _js_function(sfx_ui, "deathSfxPlay")
    assert "damageSfxOn" in play and "return null" in play, (
        "「♪」关着时一声都不出、也不建 AudioContext（`SgsDeathSfx.create` 都不许走到）"
    )
    assert "lane.player.play(" in play, "开演一声（play(fromT, speed)）"
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "deathSfxMute" in mute, "开关要灌到阵亡那一路（与伤害声道同一次静音）"
    assert "SgsDeathSfx" not in sfx_ui.split("DAMAGE_SFX_ENGINES = {")[1].split("};")[0], (
        "阵亡**不进**伤害声道池：它是排程器，不是逐帧 tick 的播放器"
    )
    audio = _js_function(sfx_ui, "damageSfxAudiotest")
    assert "DeathSfx" not in audio and "deathSfx" not in audio, (
        "?audiotest=1 不扩到阵亡（spec §不做）"
    )

    # 画面侧只调这三个口（单向缝），不自己碰 AudioContext。
    for name in ("deathSfxPlay", "deathSfxStop"):
        assert f"typeof {name} === \"function\"" in death, (
            f"fx-death.js 要按 typeof 守卫调 {name}（缺 sfx-ui.js 的探针里仍是一份独立排播）"
        )
    assert "AudioContext" not in death, "画面侧不碰音频 API（音效层的事）"


def test_the_new_families_never_touch_the_full_screen_flash() -> None:
    """spec §硬约束：铁索 / 阵亡 / 卡牌语音**都没有整屏闪**——不碰 `.fx-flash` / 表壳 `filter`。

    `.fx-flash` 是**属性伤害**的整屏闪通道（ADR-021 的着色子层）；`#table-shell` 的 `filter`
    是**无属性** 3 / 4 档的灰阶窗口。两张新覆盖层与语音各占一条通道，把它们接到整屏闪上
    等于让一次横置 / 一次阵亡顺手闪一下全屏——三套演出都不做，故逐文件钉住零引用。
    """
    for name in (
        "fx-chain.js",
        "sfx-chain.js",
        "fx-death.js",
        "sfx-death.js",
        "sfx-voices.js",
    ):
        text = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        for token in ("fx-flash", "table-shell", "style.filter"):
            assert token not in text, (
                f"{name} 不许碰整屏闪 / 表壳 filter（spec §硬约束：这三套演出都没有整屏闪）："
                f"命中 {token!r}"
            )


# ---------------------------------------------------------------------------
# chain-death-voices 票 03：卡牌语音（`sfx-voices.js` + `static/voices/` + 三条接线）
#
# 机械的四半：
# 1. **映射表是唯一真源**：`CARD_VOICES` 覆盖 160 档全部 43 类（期望牌型清单从 `sgs.data` 读，
#    不手抄），有素材的恰好 20 类、`null` 的恰好 23 类（22 种装备是预期终态 + 【桃】待补）；
#    108 档的 32 类全在表内（160 是超集，两份 profile 各跑一次）。
# 2. **资产对表**：表里每个文件名都在 `static/voices/` 下存在；目录里没有孤儿（每条都被引用）；
#    `voices/README.md` 是同一张表（逐行比对）。
# 3. **接线**（单向缝 + 同一游标）：`session.js` 收进 `state.cardEvents`、在
#    `fireDamageEventsThrough` 之后调 `fireCardEventsThrough`、换局 `SgsCardVoice.stopAll()`；
#    `sfx-ui.js` 把 `unlock` / `mute` 单向灌进去，语音模块不读开关的内部状态。
# 4. **播放口径的静态半边**：静音先于建 `Audio`、每条 `new Ctor(src)` 自起一路、`stopAll`
#    才 `pause`；`.mp3` 的 MIME 在 `serve.py` 的 `_CONTENT_TYPES` 里。
#
# 行为（到点播 / 两条重叠 / 转化与虚拟 / 开关 / 未知与 null / 换局）归烟测 `U-VOICE-01..`。
# ---------------------------------------------------------------------------

_SFX_VOICES_JS = STATIC_DIR / "sfx-voices.js"
_VOICES_DIR = STATIC_DIR / "voices"

# 目录里**不是卡牌语音**的两条素材（都不进 `CARD_VOICES` 的 43 类表）：
#   `equip.mp3`      票 06 的装备置入音效（`sfx-voices.js:playPlaceEquip`）；
#   `start_bang.mp3` 票 03 D 的棋盘开幕声（`sfx-board-open.js:bang`，用户 2026-12-09 的素材）。
_EQUIP_SOUND_ASSET = "equip.mp3"
_BOARD_OPEN_SOUND_ASSET = "start_bang.mp3"
_NON_VOICE_ASSETS = {_EQUIP_SOUND_ASSET, _BOARD_OPEN_SOUND_ASSET}

# 期望牌型清单**从数据读**（`sgs.data` 的牌型表 + 各牌堆档的 `expect.by_type`），不在测试里
# 手抄一份 43 行的名单——漂了就是这条用例红，而不是"测试跟着抄"。
_DECK_PROFILES = ("standard_108", "standard_ex_160")

_VOICE_README_ROW = re.compile(
    r"^\| `(?P<type>[a-z_]+)` \| (?P<name>[^|]+?) \| (?P<male>[^|]+?) \| (?P<female>[^|]+?) "
    r"\| (?P<note>[^|]+?) \|\s*$",
    re.M,
)


def _inner_js_function(source: str, name: str) -> str:
    """取**缩进一层**的函数正文（`sfx-voices.js` 的函数都住在 IIFE 里，收尾是行首两个空格 + `}`）。"""
    match = re.search(rf"^  function {name}\((?P<args>[^)]*)\) \{{(?P<body>.*?)\n  \}}", source, re.S | re.M)
    assert match is not None, f"sfx-voices.js 里找不到 IIFE 内的函数 {name}()"
    return match.group("body")


def _readme_voices() -> dict[str, dict[str, str | None]]:
    """`voices/README.md` 那张表（`—` = `null`）；形状与 `CARD_VOICES` 逐键可比。"""
    def cell(text: str) -> str | None:
        value = text.strip().strip("`")
        return None if value in ("—", "-", "") else value

    rows: dict[str, dict[str, str | None]] = {}
    for match in _VOICE_README_ROW.finditer(
        (_VOICES_DIR / "README.md").read_text(encoding="utf-8")
    ):
        if match.group("type") == "card_type":  # 表头那一行
            continue
        rows[match.group("type")] = {
            "male": cell(match.group("male")),
            "female": cell(match.group("female")),
        }
    return rows


_CARD_VOICE_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const played = [];
class FakeAudio {
  constructor(src) {
    this.src = src;
    this.volume = 1;
    this.paused = false;
    played.push(this);
  }
  play() { return Promise.resolve(); }
  pause() { this.paused = true; }
  addEventListener() {}
}

const window = { Audio: FakeAudio };
const context = vm.createContext({ window, console, Date });
context.globalThis = context;
vm.runInContext(readFileSync("tools/sgs_web/static/sfx-voices.js", "utf8"), context, {
  filename: "sfx-voices.js",
});
const report = vm.runInContext(`(() => {
  const V = SgsCardVoice;
  const mutedByDefault = V.play({ card_type: "slash", gender: "male" }) === null;
  V.unlock();
  V.mute(false);
  const noGender = V.play({ card_type: "slash" });
  const noGenderSrc = noGender && noGender.src;
  const female = V.play({ card_type: "slash", gender: "female" });
  const femaleSrc = female && female.src;
  /* 评审修复 FIX 6：card_name / virtual 的读取方 = last() 读数（不只是载荷测试）。
   * 这一条是转化 / 纯虚拟的产物事实（闪当杀），触发仍只按 type / gender 查表。 */
  const product = V.play({
    card_type: "slash", gender: "male", card_name: "杀（龙胆）", virtual: true,
  });
  const productSrc = product && product.src;
  const last = V.last();
  const silentRow = V.play({ card_type: "peach", gender: "male" });
  const unknownType = V.play({ card_type: "no_such_card_type" });
  const counted = V.count();
  /* 票 06：装备置入音效——与卡牌语音同一条开关纪律；读数多一格来源（last().source /
   * count("equip")）。这里在**同一份模块实例**上真的驱动一次，再关「♪」验一次静默。 */
  const equipAudio = V.playPlaceEquip();
  const equipSrc = equipAudio && equipAudio.src;
  const equipLast = V.last();
  const equipVolume = equipAudio && equipAudio.volume;
  const equipTotal = V.count();
  const equipCount = V.count("equip");
  V.mute(true);
  const equipMuted = V.playPlaceEquip() === null;
  V.mute(false);
  V.mute(true);
  return JSON.stringify({
    table: V.CARD_VOICES,
    types: Object.keys(V.CARD_VOICES),
    volume: V.VOLUME,
    api: ["play", "stopAll", "mute", "unlock", "last", "count"].map((k) => typeof V[k]),
    apiAll: ["play", "playPlaceEquip", "stopAll", "mute", "unlock", "last", "count"]
      .map((k) => typeof V[k]),
    bareGlobal: typeof SgsCardVoice,
    fallback: {
      mutedByDefault: mutedByDefault,
      noGenderSrc: noGenderSrc,
      femaleSrc: femaleSrc,
      silentRowIsNull: silentRow === null,
      unknownTypeIsNull: unknownType === null,
      counted: counted,
    },
    product: {
      src: productSrc,
      last: last,
      lastKeys: last ? Object.keys(last).sort() : [],
    },
    equip: {
      src: equipSrc,
      volume: equipVolume,
      last: equipLast,
      lastKeys: equipLast ? Object.keys(equipLast).sort() : [],
      total: equipTotal,
      count: equipCount,
      muted: equipMuted,
      inCardVoices: Object.keys(V.CARD_VOICES).some(
        (key) => V.CARD_VOICES[key]
          && (V.CARD_VOICES[key].male === "equip.mp3" || V.CARD_VOICES[key].female === "equip.mp3")),
    },
  });
})()`, context);
console.log(report);
"""


def _card_voice_probe() -> dict:
    """跑真 `sfx-voices.js`（node vm + 假 `Audio`），拿回映射表与模块形状。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "card_voice_probe.mjs"
        probe.write_text(_CARD_VOICE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"卡牌语音探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def card_voice_probe() -> dict:
    """一次探针跑完，映射表 / 资产 / README 三条用例共用。"""
    return _card_voice_probe()


def test_the_card_voice_table_covers_the_160_deck_and_the_assets_match_it(
    card_voice_probe: dict,
) -> None:
    """映射表 = 牌型表全部 44 类；有素材恰 21 类（含愁醴复用酒）、`null` 恰 23 类；资产与表一一对应。"""
    from sgs.data import load_content_pack

    pack = load_content_pack(deck_profile="standard_108")
    card_types = {card_type.id for card_type in pack.card_types}
    equipment = {
        card_type.id
        for card_type in pack.card_types
        if str(getattr(card_type.category, "value", card_type.category)) == "equipment"
    }
    table = card_voice_probe["table"]
    assert set(table) == card_types, (
        "映射表必须覆盖牌型表的全部 43 类（不许漏项）："
        f"缺 {sorted(card_types - set(table))}；多 {sorted(set(table) - card_types)}"
    )
    assert len(equipment) == 22, f"装备牌型应为 22 种：{sorted(equipment)}"

    # 每份牌堆档的牌型都落在表内（160 是超集；108 的 32 类也必须全在）。
    for profile in _DECK_PROFILES:
        deck_types = set(pack.decks[profile].expect.by_type)
        assert deck_types <= set(table), (
            f"{profile} 的牌型里有 {sorted(deck_types - set(table))} 不在映射表里"
        )
    assert len(set(pack.decks["standard_108"].expect.by_type)) == 32
    assert len(set(pack.decks["standard_ex_160"].expect.by_type)) == 43

    voiced = {
        type_id
        for type_id, row in table.items()
        if isinstance(row.get("male"), str) or isinstance(row.get("female"), str)
    }
    silent = set(table) - voiced
    # mo-caozhi 票 01（用户 2026-12-13）：【愁醴】由**别的角色**使用时按【酒】的声音播，
    # 故它的两格直接引用酒的素材（文件名不是 `<type>_<gender>.mp3` 的规矩，是唯一的复用档）；
    # 魔曹植本人用【愁醴】走专属台词（`voice/愁醴/`），服务端把那条卡牌事件标 `voice: false`。
    assert table["chouli"] == {"male": "wine_male.mp3", "female": "wine_female.mp3"}, (
        f"【愁醴】复用【酒】的素材：{table['chouli']}"
    )
    assert len(voiced) == 21, f"有素材的必须恰好 21 类（20 × 男/女 + 愁醴复用酒）：{sorted(voiced)}"
    assert len(silent) == 23, f"null 的必须恰好 23 类：{sorted(silent)}"
    # `null` 的 23 类 = 22 种装备（**预期终态**，SGS OL 本就没有装备卡语音）+ 【桃】（待补素材）。
    assert silent == equipment | {"peach"}, (
        "静默的只有「22 种装备 + 【桃】」两类：装备是预期终态、桃是待补素材；"
        f"多出来的静默项：{sorted(silent - equipment - {'peach'})}"
    )
    assert "peach" in silent, "【桃】先静默等素材（用户 2026-11-11）"
    for type_id in voiced - {"chouli"}:
        row = table[type_id]
        assert row["male"] == f"{type_id}_male.mp3", f"{type_id} 的男声文件名：{row['male']}"
        assert row["female"] == f"{type_id}_female.mp3", f"{type_id} 的女声文件名：{row['female']}"
    for type_id in silent:
        assert table[type_id] == {"male": None, "female": None}, (
            f"{type_id} 没有素材 ⇒ 两格都显式 null（不许漏项）：{table[type_id]}"
        )

    # 资产对表：表里每个文件名都存在；目录里没有孤儿（每条 mp3 都被表引用）。
    # 票 06 起目录里多一个**不是卡牌语音**的 `equip.mp3`（装备置入音效）：它不进 `CARD_VOICES`，
    # 由 `test_the_place_equip_sound_is_a_separate_source_behind_the_same_switch` 单独钉；
    # 票 03 D 又加一条 `start_bang.mp3`（棋盘开幕声），由
    # `test_the_board_opening_fade_in_has_its_own_bang` 单独钉。
    referenced = {
        row[gender] for row in table.values() for gender in ("male", "female") if row[gender]
    }
    on_disk = {path.name for path in _VOICES_DIR.glob("*.mp3")}
    assert _NON_VOICE_ASSETS <= on_disk, (
        f"非卡牌语音的两条素材必须在 {_VOICES_DIR.name}/ 下：{sorted(on_disk)}"
    )
    card_voice_assets = on_disk - _NON_VOICE_ASSETS
    assert referenced <= card_voice_assets, (
        f"映射表引用了不存在的素材：{sorted(referenced - card_voice_assets)}"
    )
    assert card_voice_assets <= referenced, (
        f"目录里的孤儿素材（没被表引用）：{sorted(card_voice_assets - referenced)}"
    )
    assert len(card_voice_assets) == 40, (
        f"卡牌语音素材必须恰好 40 条（20 类 × 男 / 女；另加 2 条一次性音效："
        f"装备置入 / 棋盘开幕）：{len(card_voice_assets)}"
    )

    # README 是同一张表（逐键比对，漂移即红）。
    readme = _readme_voices()
    assert readme == table, (
        "voices/README.md 的覆盖表必须与 sfx-voices.js 的 CARD_VOICES 逐格相同："
        f"README 缺 {sorted(set(table) - set(readme))}；多 {sorted(set(readme) - set(table))}；"
        f"值不同 {sorted(k for k in set(table) & set(readme) if table[k] != readme[k])}"
    )


def test_the_card_voice_module_plays_each_asset_on_its_own_behind_the_switch(
    card_voice_probe: dict,
) -> None:
    """模块形状与播放口径的静态半边：静音先于建 `Audio`、每条自起一路、`stopAll` 才 `pause`。"""
    assert card_voice_probe["api"] == ["function"] * 6, (
        f"模块的六个入口都要导出：{card_voice_probe['api']}"
    )
    assert card_voice_probe["bareGlobal"] == "object", (
        "顶层的 `var SgsCardVoice = window.SgsCardVoice;` 桥接要在（session.js 按裸名调它）"
    )
    voices = _SFX_VOICES_JS.read_text(encoding="utf-8")
    assert voices.index("var CARD_VOICES") < voices.index("function play("), (
        "映射表必须在播放函数**之前**（表 → 查表 → 播的次序）"
    )
    play = _inner_js_function(voices, "play")
    muted_at = play.index("if (muted) return null;")
    build_at = play.index("new Ctor(src)")
    assert muted_at < build_at, "静音检查必须在建 `Audio` 之前（关「♪」⇒ 一条都不建、不发请求）"
    assert "stopAudio" not in play and "stopAll" not in play, (
        "播放里不许停任何一条：后一条从不打断前一条（用户口径「可以重复、不会被打断」）"
    )
    assert "pending.catch(function () {})" in play, "自动播放被拒的 Promise 要静默吞掉"
    assert "audio.volume = VOLUME" in play, "音量只有一个数（响度归一不在本票）"
    stop = _inner_js_function(voices, "stopAll")
    assert "stopAudio(" in stop, "`stopAll` 才 pause 存活的那几路"
    mute = _inner_js_function(voices, "mute")
    assert "stopAll()" in mute, "关「♪」= 停掉全部存活语音并清表"

    # `gender` 空（无武将模式 / 老载荷）⇒ 前端回落 `male`：服务端**不猜**（`card_events` 下发
    # `null`），回落只发生在选文件名这一处（spec §Solution 3 / §演出口径「卡牌语音」）。
    # 探针驱动真 `play()`：缺省静音不建、无性别走男声、`female` 走女声、空表项 / 未知类型静默。
    fallback = card_voice_probe["fallback"]
    assert fallback["mutedByDefault"] is True, "缺省静音：第一条 `play()` 连 Audio 都不建"
    assert fallback["noGenderSrc"] == "voices/slash_male.mp3", (
        f"gender 空必须回落 male：{fallback['noGenderSrc']}"
    )
    assert fallback["femaleSrc"] == "voices/slash_female.mp3", (
        f"gender=female 走女声：{fallback['femaleSrc']}"
    )
    assert fallback["silentRowIsNull"] is True, "表项 null（【桃】待补）⇒ 一声不出、返回 null"
    assert fallback["unknownTypeIsNull"] is True, "未知牌型 ⇒ 静默，不退回别的牌型"
    assert fallback["counted"] == 3, (
        f"count() 只数真的出了声的三条（无性别 + 女声 + 产物读数那条）：{fallback['counted']}"
    )

    # 评审修复 FIX 6：`card_name` / `virtual` 的**读取方**就是 `last()` 读数（不再只是载荷
    # 测试在读）；形状即 `{source, type, gender, name, virtual, src, at}`（票 06 多了 `source`
    # 一格：卡牌语音 `"card"` / 装备置入音效 `"equip"`），触发仍只按 type / gender。
    product = card_voice_probe["product"]
    assert product["src"] == "voices/slash_male.mp3", (
        f"产物那条按产物牌型 + 性别查表（不读来源）：{product['src']}"
    )
    assert product["lastKeys"] == ["at", "gender", "name", "source", "src", "type", "virtual"], (
        f"last() 的读数形状必须是 {{source, type, gender, name, virtual, src, at}}："
        f"{product['lastKeys']}"
    )
    assert product["last"]["source"] == "card", (
        f"卡牌语音那条的 last().source 是 \"card\"：{product['last']}"
    )
    assert (product["last"]["type"], product["last"]["gender"]) == ("slash", "male")
    assert product["last"]["name"] == "杀（龙胆）", (
        f"last().name 要带出事件里的产物牌名（card_name）：{product['last']}"
    )
    assert product["last"]["virtual"] is True, (
        f"last().virtual 要带出事件里的转化 / 虚拟事实：{product['last']}"
    )
    assert isinstance(product["last"]["at"], int) and product["last"]["at"] > 0, (
        f"last().at 仍是毫秒时间戳：{product['last']}"
    )

    # `.mp3` 的 MIME（缺了会回 `application/octet-stream`）。
    if str(REPO_ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "tools"))
    from sgs_web.serve import _CONTENT_TYPES

    assert _CONTENT_TYPES.get(".mp3") == "audio/mpeg", (
        f"serve.py 的 _CONTENT_TYPES 必须给 .mp3 一个 audio/mpeg：{_CONTENT_TYPES}"
    )


def test_the_card_voice_wiring_is_one_way_from_sfx_ui_and_rides_the_same_seq_cursor() -> None:
    """接线（票面 §做法 3）：同一 seq 游标、换局收声、开关与手势**单向**从 `sfx-ui.js` 灌入。"""
    session = _SESSION_JS.read_text(encoding="utf-8")
    sfx_ui = (STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8")
    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    voices = _SFX_VOICES_JS.read_text(encoding="utf-8")

    # 1. 待触发队列（与 `state.damageEvents` 同姿态）与它的两处生命周期。
    assert re.search(r"^  cardEvents: \[\],", core, re.M), "core.js 的 state 要有 cardEvents: []"
    apply_view = _js_function(session, "applyView")
    assert "for (const event of body.card_events || []) state.cardEvents.push(event);" in apply_view, (
        "applyView 必须把载荷收进队列"
    )
    assert "state.cardEvents = [];" in apply_view, "换会话要清空（上一局的事实不属于新局）"
    commit = _js_function(session, "commitView")
    assert "SgsCardVoice.stopAll();" in commit, "换局收声：上一局的语音不拖进新局"
    assert "state.cardEvents = [];" in commit

    # 2. 触发点 = 与伤害演出**同一条 seq 游标**（紧挨它的下一行）。
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    damage_at = body.find("fireDamageEventsThrough(record.seq)")
    voice_at = body.find("fireCardEventsThrough(record.seq)")
    assert damage_at >= 0 and voice_at > damage_at, (
        "卡牌语音必须挂在伤害演出的下一行（同一游标、同一批记录）"
    )

    # 3. 排播钩子住在语音模块（与伤害 / 铁索同姿态）：到点逐条播、其余留队。
    hook = re.search(
        r"^var fireCardEventsThrough = function \(seq\) \{(?P<body>.*?)\n\};", voices, re.S | re.M
    )
    assert hook is not None, "sfx-voices.js 要提供顶层 `var fireCardEventsThrough` 排播钩子"
    hook_body = hook.group("body")
    assert "state.cardEvents" in hook_body and "SgsCardVoice.play(event)" in hook_body
    assert "setTimeout" not in hook_body, "语音不排播：到点直接播，可重叠"

    # 4. 单向缝：开关 / 手势从 sfx-ui.js 灌进去；语音模块不读它的内部状态。
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "cardVoiceUnlock()" in modules, "手势要在同一个 tick 里灌进去"
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "cardVoiceMute(" in mute, "开关要灌进去（关 = 停掉全部存活语音）"
    unlock = _js_function(sfx_ui, "damageSfxUnlock")
    assert "cardVoiceUnlock()" in unlock, "手势解锁在同一处（缺省静音时的第一次点击也算）"
    for leaked in ("damageSfxOn", "damageSfxMute", "damageSfxSetEnabled", "localStorage"):
        assert leaked not in _strip_js_comments(voices), (
            f"语音模块不许读 sfx-ui.js 的内部状态（{leaked}）：缝只朝一个方向"
        )


# ---------------------------------------------------------------------------
# shan-shenzhaoyun 票 06（spec D9）：装备牌表现——不飞处理区 + 置入播 `equip.mp3`
#
# 机械的三半：
# 1. **判据是载荷牌面**（`CardRef.slot` 非空 = 装备，且不是转化来源组），**不是牌名名单**：
#    `anim.js:animEquipmentUse` 只读这两个事实；`session.js:stageSuppressedUse` 读同一条裁定
#    （分类表的顺序与抑制由 `tests/test_anim_registry.py` 核）。
# 2. **起点记忆**：被抑制的那一段记下"手牌锚点 + 座位"（`card_id → anchor`），置入装备区
#    与取消收尾那一条用它起跑，落位 / 弃置即清；寿命只按会话 / `seq` 判，不读墙钟。
# 3. **装备置入音效**：`playPlaceEquip()` 读 `voices/equip.mp3`、与卡牌语音同一套开关纪律、
#    **不进** `CARD_VOICES` 的 43 类表；调用点只有 `anim.js` 的落位飞行发起处**一处**。
# ---------------------------------------------------------------------------


def _equipment_card_types() -> list[str]:
    """牌型表里的大类 = 装备（22 种）；期望面从 `sgs.data` 读，不在测试里手抄。"""
    from sgs.data import load_content_pack

    pack = load_content_pack(deck_profile="standard_108")
    return [
        card_type.id
        for card_type in pack.card_types
        if str(getattr(card_type.category, "value", card_type.category)) == "equipment"
    ]


def test_the_place_equip_sound_is_a_separate_source_behind_the_same_switch(
    card_voice_probe: dict,
) -> None:
    """票 06 §4：`playPlaceEquip()` 与卡牌语音同一套开关 / 手势纪律，读数多一格来源。"""
    assert card_voice_probe["apiAll"] == ["function"] * 7, (
        f"语音模块的入口要含 playPlaceEquip：{card_voice_probe['apiAll']}"
    )
    equip = card_voice_probe["equip"]
    assert equip["src"] == f"voices/{_EQUIP_SOUND_ASSET}", (
        f"playPlaceEquip() 必须读 voices/{_EQUIP_SOUND_ASSET}：{equip['src']}"
    )
    assert equip["volume"] == card_voice_probe["volume"], "与卡牌语音同一个音量数"
    assert equip["inCardVoices"] is False, (
        "装备置入音效**不是卡牌语音**：不许进 CARD_VOICES 的 43 类表"
    )
    assert equip["lastKeys"] == ["at", "gender", "name", "source", "src", "type", "virtual"], (
        f"last() 的读数形状与卡牌语音同一份（多一格 source）：{equip['lastKeys']}"
    )
    assert equip["last"]["source"] == "equip" and equip["last"]["type"] == "equip", (
        f"last().source = \"equip\"：{equip['last']}"
    )
    assert equip["last"]["gender"] is None, "装备置入音效没有性别变体（不看武将性别）"
    assert equip["last"]["name"] == "装备置入", f"读数里的名字：{equip['last']['name']}"
    assert equip["last"]["virtual"] is False
    assert equip["last"]["src"] == f"voices/{_EQUIP_SOUND_ASSET}"
    assert isinstance(equip["last"]["at"], int) and equip["last"]["at"] > 0, (
        f"last().at 仍是毫秒时间戳：{equip['last']}"
    )
    assert equip["count"] == 1, f"count('equip') 只数装备置入那一声：{equip['count']}"
    assert equip["total"] == 4, (
        "count() 合计两个来源（3 条卡牌语音 + 1 条装备置入）："
        f"{equip['total']}"
    )
    assert equip["muted"] is True, "关「♪」⇒ playPlaceEquip() 返回 null（连 Audio 都不建）"

    voices = _SFX_VOICES_JS.read_text(encoding="utf-8")
    place = _inner_js_function(voices, "playPlaceEquip")
    muted_at = place.index("if (muted) return null;")
    build_at = place.index("new Ctor(src)")
    assert muted_at < build_at, "静音检查必须在建 Audio 之前（关「♪」⇒ 零请求）"
    assert "EQUIP_SRC" in place, "素材路径只住 EQUIP_SRC 一处（与 CARD_VOICES 分离）"
    assert "stopAudio" not in place and "stopAll" not in place, (
        "与 play 同一姿态：播放里不自停、不打断任何一条"
    )
    assert "pending.catch(function () {})" in place, "自动播放被拒的 Promise 要静默吞掉"
    assert re.search(r'^  var EQUIP_SRC = BASE \+ "equip\.mp3";$', voices, re.M), (
        "EQUIP_SRC 必须是 voices/equip.mp3（与 BASE 同一个目录口径）"
    )
    table_body = re.search(r"var CARD_VOICES = \{(?P<body>.*?)\n  \};", voices, re.S)
    assert table_body is not None, "sfx-voices.js 顶部必须有一张 `var CARD_VOICES = { … }`"
    assert _EQUIP_SOUND_ASSET not in table_body.group("body"), (
        "equip.mp3 **不**进 CARD_VOICES（它不是卡牌语音）"
    )


def test_the_place_equip_sound_has_exactly_one_call_site_at_the_landing_flight() -> None:
    """票 06 §4：调用点**只一处** = 落位飞行发起处（`animLaunchFlight`），一次落位 = 一声。"""
    bearers = [
        path.name
        for path in sorted(STATIC_DIR.glob("*.js"))
        if "SgsCardVoice.playPlaceEquip(" in path.read_text(encoding="utf-8")
    ]
    assert bearers == ["anim.js"], f"只有 anim.js 的落位飞行发起处调它：{bearers}"
    anim = (STATIC_DIR / "anim.js").read_text(encoding="utf-8")
    assert anim.count("SgsCardVoice.playPlaceEquip(") == 1, "调用点只能出现一次"
    launch = _js_function(anim, "animLaunchFlight")
    assert "if (spawned > 0) animPlayPlaceEquip(plan);" in launch, (
        "那一处必须住在 `animLaunchFlight`：重绘之后、那颗牌真的起飞了才响（一次一声）"
    )
    helper = _js_function(anim, "animPlayPlaceEquip")
    assert 'plan.kind !== "place_equip"' in helper and 'to !== "equip"' in helper, (
        "只有落点是**装备区**的那一条才播（武将牌上的放置区 / 取消收尾都不播）"
    )


def test_the_voices_readme_says_the_equip_sound_is_not_a_card_voice() -> None:
    """票 06 §5：README 加一行——"装备置入音效"，不是卡牌语音，不进 43 类表。"""
    readme = (_VOICES_DIR / "README.md").read_text(encoding="utf-8")
    assert _EQUIP_SOUND_ASSET in readme, "README 要提到 equip.mp3"
    assert "装备置入音效" in readme, "README 要写明它是「装备置入音效」"
    assert "CARD_VOICES" in readme and "44" in readme, (
        "README 要写明它**不**进 `CARD_VOICES` 的 44 类表"
    )
    # 覆盖表仍是 44 行卡牌语音（说明行不混进表里）。44 = 43 + 【愁醴】（mo-caozhi 票 01）。
    assert len(_readme_voices()) == 44, "README 的覆盖表仍是 44 类卡牌语音"


def test_the_equipment_use_criterion_reads_the_payload_card_face_not_a_name_list() -> None:
    """票 06 §1–3：判据 = 载荷牌面（`CardRef.slot` 非空，且不是转化来源组），**不按牌名**。"""
    anim = (STATIC_DIR / "anim.js").read_text(encoding="utf-8")
    session = _SESSION_JS.read_text(encoding="utf-8")

    # 1. 判据住在 anim.js 的唯一一处：牌面 + 转化来源组，两个事实都来自载荷。
    criterion = _js_function(anim, "animEquipmentUse")
    assert "card.slot" in criterion, (
        "判据必须读载荷的牌面（`CardRef.slot` 非空 = 装备），不是牌名名单"
    )
    assert "processingProductFor" in criterion, (
        "同一条判据还要排除转化来源组（装备牌当虚拟牌的来源不是『使用装备牌』）"
    )
    equipment_types = _equipment_card_types()
    assert len(equipment_types) == 22, f"装备牌型应为 22 种：{sorted(equipment_types)}"
    for name in ("anim.js", "session.js"):
        text = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        hit = [
            type_id
            for type_id in equipment_types
            if re.search(rf"[\"']{re.escape(type_id)}[\"']", text)
        ]
        assert not hit, f"{name} 里出现了装备牌型名（= 按牌名名单特判）：{hit}"

    # 2. 舞台侧：同一判据（问飞行层那张裁定表），真的挡在"进处理区"的建项之前。
    stage = _js_function(session, "stageSuppressedUse")
    assert "animRuleForRecord" in stage, "舞台侧必须读同一条裁定（不另抄一份牌面判据）"
    assert "rule.kind === null" in stage and "rule.equipment === true" in stage
    # `applyEffectDelta` 的签名带 `stageNow()`（`_js_function` 取不到带调用的默认参数），
    # 直接在整份源码上钉那一个建项闸门。
    assert 'to.zone === "processing" && !stageSuppressedUse(record, products)' in session, (
        "装备牌的使用段不许建处理中舞台项（其余牌的舞台项照旧）"
    )

    # 3. 起点记忆（票 06 §3）：量出来的手牌锚点 + 座位；取一次就消费；寿命不读墙钟。
    remember = _js_function(anim, "animRememberHandAnchor")
    assert "animHandAnchor" in remember and "animRect" in remember, (
        "记忆里存的是**量出来的**手牌锚点（+ 座位），不是牌名"
    )
    take = _js_function(anim, "animTakeHandAnchor")
    assert "ANIM_HAND_ANCHORS.delete(key)" in take, "落位 / 弃置后要清（取一次就消费）"
    plan = _js_function(anim, "animPlanFlight")
    assert "animRememberHandAnchor(record)" in plan, "被抑制的那一段要记下锚点"
    assert "animTakeHandAnchor(record)" in plan, (
        "置入装备区 / 取消收尾那一条要从记忆里的手牌锚点起跑"
    )
    for name in ("animRememberHandAnchor", "animTakeHandAnchor", "animHandAnchorFresh"):
        assert "Date.now" not in _js_function(anim, name), f"{name} 不读墙钟"


# ---------------------------------------------------------------------------
# skills-voice 票 04：技能语音声道（`sfx-skill-voice.js`）+ `ink` 分流 + 墨字取消上限
#
# 机械的四半：
# 1. **清单 / 顺序 / 全局名 / 桥接**：新脚本紧跟卡牌语音、排在 `sfx-ui.js` 之前（后者在同一
#    手势 / 开关里单向灌 `unlock` / `mute`）；顶层 `var SgsSkillVoice = window.SgsSkillVoice;`
#    桥接在（`session.js` / `effects.js` 按裸名调它）。
# 2. **索引**：`/api/skill_voices` 惰性取一次；任何一步失败只记 `failed`，不抛错、不重试。
# 3. **播放口径**（node 探针驱动真模块）：一条事件一路 `Audio`、种子确定性选条、变体回退、
#    阵亡 / 胜利走同一条 `play`、关「♪」一条都不建。
# 4. **三条接线**：`effects.js` 的 `ink === false` 分流、`fx-death.js` 的阵亡、`session.js`
#    的终局（本地赢）与换局 `stopAll` + `setSeed`；墨字音效主音量 0.4、上限删除。
# ---------------------------------------------------------------------------

_SFX_SKILL_VOICE_JS = STATIC_DIR / "sfx-skill-voice.js"

_SKILL_VOICE_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const SOURCE = readFileSync("tools/sgs_web/static/sfx-skill-voice.js", "utf8");
const INDEX = {
  heroes: {
    "关羽": {
      skills: {
        "武圣": { "": [
          "关羽/关羽/voice/武圣/关羽_武圣_1.mp3",
          "关羽/关羽/voice/武圣/关羽_武圣_2.mp3",
        ] },
      },
      "阵亡": { "": ["关羽/关羽/voice/阵亡/关羽_阵亡_1.mp3"] },
      "胜利": { "": ["关羽/关羽/voice/胜利/关羽_胜利_1.mp3"] },
    },
    "锋·关羽": {
      skills: {},
      "阵亡": {
        "觉醒前": ["关羽/锋·关羽/voice/阵亡/觉醒前/锋·关羽_阵亡_1.mp3"],
        "觉醒后": ["关羽/锋·关羽/voice/阵亡/觉醒后/锋·关羽_阵亡_2.mp3"],
      },
    },
    "皇甫嵩": {
      skills: {
        "整军": {
          "成功": ["皇甫嵩/皇甫嵩/voice/整军/成功/皇甫嵩_整军_1.mp3"],
        },
        "治军": { "": ["皇甫嵩/皇甫嵩/voice/治军/皇甫嵩_治军_1.mp3"] },
      },
    },
  },
};

function makeWindow(options = {}) {
  const played = [];
  class FakeAudio {
    constructor(src) {
      this.src = src;
      this.volume = 1;
      this.paused = false;
      this.listeners = {};
      played.push(this);
    }
    play() { return Promise.resolve(); }
    pause() { this.paused = true; }
    addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); }
  }
  const window = {};
  if (options.audio !== false) window.Audio = FakeAudio;
  const fetchCalls = [];
  if (options.fetch !== null) {
    window.fetch = options.fetch || (async (path) => {
      fetchCalls.push(path);
      return { ok: true, json: async () => (options.payload || INDEX) };
    });
  }
  const context = vm.createContext({ window, console, Date, encodeURIComponent });
  context.globalThis = context;
  vm.runInContext(SOURCE, context, { filename: "sfx-skill-voice.js" });
  return { context, played, fetchCalls };
}

const settle = async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };

const out = {};

const shapes = makeWindow();
out.api = vm.runInContext(
  `["create", "unlock", "play", "mute", "stopAll", "last", "count", "setSeed"]
     .map((key) => typeof SgsSkillVoice[key])`, shapes.context);
out.bareGlobal = vm.runInContext("typeof SgsSkillVoice", shapes.context);
out.sameObject = vm.runInContext("SgsSkillVoice === window.SgsSkillVoice", shapes.context);

/* 缺省静音：连 fetch 都不发。 */
const muted = makeWindow();
out.muted = {
  playNull: vm.runInContext(
    `SgsSkillVoice.play({seat: 0, hero: "关羽", skill: "武圣"}) === null`, muted.context),
  fetchCalls: muted.fetchCalls.length,
};

/* 没有 fetch / 请求失败 / 坏响应：全部静默、不抛错，之后也不重试。 */
const noFetch = makeWindow({ fetch: null });
vm.runInContext(`SgsSkillVoice.create({muted: false}); SgsSkillVoice.unlock();`, noFetch.context);
await settle();
out.noFetch = {
  playNull: vm.runInContext(
    `SgsSkillVoice.play({seat: 0, hero: "关羽", skill: "武圣"}) === null`, noFetch.context),
  diag: JSON.parse(vm.runInContext("JSON.stringify(SgsSkillVoice.diag())", noFetch.context)),
  threw: false,
};
try {
  const fail = makeWindow({ fetch: () => Promise.reject(new Error("boom")) });
  vm.runInContext(`SgsSkillVoice.create({muted: false}); SgsSkillVoice.unlock();`, fail.context);
  await settle();
  out.failFetch = JSON.parse(vm.runInContext(
    `JSON.stringify({ diag: SgsSkillVoice.diag(),
       playNull: SgsSkillVoice.play({seat: 0, hero: "关羽", skill: "武圣"}) === null })`,
    fail.context));
  const bad = makeWindow({ payload: { nope: true } });
  vm.runInContext(`SgsSkillVoice.create({muted: false}); SgsSkillVoice.unlock();`, bad.context);
  await settle();
  out.badPayload = JSON.parse(vm.runInContext(
    `JSON.stringify({ diag: SgsSkillVoice.diag(),
       playNull: SgsSkillVoice.play({seat: 0, hero: "关羽", skill: "武圣"}) === null })`,
    bad.context));
} catch (error) {
  out.threw = String((error && error.stack) || error);
}

/* 正常一路：同局种子 + 同 (seat, skill) 计数 ⇒ 同一条；变体命中 / 回退 / 查不到。 */
const happy = makeWindow();
vm.runInContext(
  `SgsSkillVoice.create({muted: false}); SgsSkillVoice.setSeed(20261204); SgsSkillVoice.unlock();`,
  happy.context);
await settle();
const firstRun = JSON.parse(vm.runInContext(`(() => {
  const V = SgsSkillVoice;
  const out = { srcs: [], count: 0, last: null, diag: null };
  for (let i = 0; i < 3; i += 1) {
    const audio = V.play({seat: 0, hero: "关羽", skill: "武圣"});
    out.srcs.push(audio && audio.src);
  }
  out.count = V.count();
  out.last = V.last();
  out.diag = V.diag();
  return JSON.stringify(out);
})()`, happy.context));
const secondRun = JSON.parse(vm.runInContext(`(() => {
  const V = SgsSkillVoice;
  V.setSeed(20261204);
  const srcs = [];
  for (let i = 0; i < 3; i += 1) {
    const audio = V.play({seat: 0, hero: "关羽", skill: "武圣"});
    srcs.push(audio && audio.src);
  }
  return JSON.stringify(srcs);
})()`, happy.context));
const variants = JSON.parse(vm.runInContext(`(() => {
  const V = SgsSkillVoice;
  const ok = V.play({seat: 1, hero: "皇甫嵩", skill: "整军", variant: "成功"});
  const missing = V.play({seat: 1, hero: "皇甫嵩", skill: "整军", variant: "失败"});
  const fallback = V.play({seat: 1, hero: "皇甫嵩", skill: "治军", variant: "成功"});
  const unknown = V.play({seat: 1, hero: "皇甫嵩", skill: "没有这个技能"});
  const death = V.play({seat: 0, hero: "关羽", skill: "阵亡"});
  const victory = V.play({seat: 0, hero: "关羽", skill: "胜利"});
  // homebrew-voice-awakened 票 04：阵亡按座位的 awakened 选组；没有该组 ⇒ 回退 ""。
  const deathBefore = V.play({seat: 2, hero: "锋·关羽", skill: "阵亡", awakened: false});
  const deathAfter = V.play({seat: 2, hero: "锋·关羽", skill: "阵亡", awakened: true});
  const deathNoFlag = V.play({seat: 2, hero: "锋·关羽", skill: "阵亡"});
  const deathMissingGroup = V.play({seat: 0, hero: "关羽", skill: "阵亡", awakened: true});
  return JSON.stringify({
    ok: ok && ok.src,
    missingNull: missing === null,
    fallback: fallback && fallback.src,
    unknownNull: unknown === null,
    death: death && death.src,
    victory: victory && victory.src,
    deathBefore: deathBefore && deathBefore.src,
    deathAfter: deathAfter && deathAfter.src,
    deathNoFlagNull: deathNoFlag === null,
    deathMissingGroupFallback: deathMissingGroup && deathMissingGroup.src,
    last: V.last(),
    count: V.count(),
    diag: V.diag(),
  });
})()`, happy.context));
const mutedAfter = JSON.parse(vm.runInContext(`(() => {
  const V = SgsSkillVoice;
  const before = V.count();
  V.mute(true);
  const silent = V.play({seat: 0, hero: "关羽", skill: "武圣"});
  const live = V.diag().live;
  V.mute(false);
  const back = V.play({seat: 0, hero: "关羽", skill: "武圣"});
  const backSrc = back && back.src;
  V.stopAll();
  return JSON.stringify({
    before: before,
    silentNull: silent === null,
    liveAfterMute: live,
    back: backSrc,
    liveAfterStopAll: V.diag().live,
    last: V.last(),
  });
})()`, happy.context));

/* 没有 Audio：静默降级（不抛错、不建实例），索引照常可取。 */
const noAudio = makeWindow({ audio: false });
vm.runInContext(`SgsSkillVoice.create({muted: false}); SgsSkillVoice.unlock();`, noAudio.context);
await settle();
out.noAudio = JSON.parse(vm.runInContext(`(() => {
  const V = SgsSkillVoice;
  let threw = false;
  let result = null;
  try {
    result = V.play({seat: 0, hero: "关羽", skill: "武圣"});
  } catch (error) {
    threw = true;
  }
  return JSON.stringify({ threw, playNull: result === null, diag: V.diag() });
})()`, noAudio.context));

out.happy = {
  firstRun,
  secondRun,
  deterministic: JSON.stringify(firstRun.srcs) === JSON.stringify(secondRun),
  variants,
  mutedAfter,
  built: happy.played.length,
};

console.log(JSON.stringify(out));
"""


def _skill_voice_probe() -> dict:
    """跑真 `sfx-skill-voice.js`（node vm + 假 `Audio` / 假索引），拿回模块形状与播放读数。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "skill_voice_probe.mjs"
        probe.write_text(_SKILL_VOICE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"技能语音探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def skill_voice_probe() -> dict:
    """一次探针跑完，模块形状 / 索引降级 / 播放口径三条用例共用。"""
    return _skill_voice_probe()


def test_the_skill_voice_is_listed_after_card_voice_and_stays_a_strict_script() -> None:
    """新声道进清单、紧跟卡牌语音、排在 `sfx-ui.js` 之前；普通严格脚本 + 裸全局名桥接。"""
    srcs = _script_srcs()
    assert "sfx-skill-voice.js" in srcs, f"index.html 必须加载 sfx-skill-voice.js：{srcs}"
    assert (STATIC_DIR / "sfx-skill-voice.js").is_file(), "static/ 里缺少 sfx-skill-voice.js"
    assert srcs.index("sfx-voices.js") < srcs.index("sfx-skill-voice.js") < srcs.index("sfx-ui.js"), (
        "sfx-skill-voice.js 必须紧跟卡牌语音、排在 sfx-ui.js 之前（后者在同一手势 / 开关里"
        f"单向灌 unlock / mute）：{srcs}"
    )
    text = _SFX_SKILL_VOICE_JS.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
        "sfx-skill-voice.js 的首条语句必须是 \"use strict\";"
    )
    assert "global.SgsSkillVoice = API;" in text, "入口要挂在 window.SgsSkillVoice 上"
    assert "var SgsSkillVoice = window.SgsSkillVoice;" in text, (
        "顶层的裸全局桥接要在（session.js / effects.js 按裸名调它）"
    )
    assert not re.search(r"^\s*(?:import|export)\b", text, re.M), "只允许普通脚本"
    assert "Math.random" not in _strip_js_comments(text), (
        "选条必须用确定性哈希，不许 Math.random（spec Q13）"
    )
    assert 'var INDEX_PATH = "/api/skill_voices";' in text, "索引接口是 /api/skill_voices"
    assert "encodeURIComponent" in text and 'split("/")' in text, (
        "路径要逐段 encodeURIComponent 拼到 /art/ 下"
    )
    assert "404" not in _strip_js_comments(text), "索引里没有 = 没声音：不许探测 404"


def test_the_skill_voice_index_is_lazy_and_degrades_silently(
    skill_voice_probe: dict,
) -> None:
    """缺省静音 / 没有 fetch / 请求失败 / 坏响应 / 没有 Audio ⇒ 全部静默，不抛错。"""
    assert skill_voice_probe["api"] == ["function"] * 8, (
        f"create / unlock / play / mute / stopAll / last / count / setSeed 都要导出："
        f"{skill_voice_probe['api']}"
    )
    assert skill_voice_probe["bareGlobal"] == "object", "裸全局名桥接要指向同一个对象"
    assert skill_voice_probe["sameObject"] is True, "window 与裸名必须是同一个单例"

    muted = skill_voice_probe["muted"]
    assert muted["playNull"] is True, "缺省静音：连一条 Audio 都不建"
    assert muted["fetchCalls"] == 0, "缺省静音时连索引都不取（零请求）"

    no_fetch = skill_voice_probe["noFetch"]
    assert no_fetch["playNull"] is True and no_fetch["threw"] is False
    assert no_fetch["diag"]["index"] == "failed", f"没有 fetch ⇒ failed：{no_fetch['diag']}"
    for name in ("failFetch", "badPayload"):
        row = skill_voice_probe[name]
        assert row["playNull"] is True, f"{name}：失败后一声不出、不抛错"
        assert row["diag"]["index"] == "failed", f"{name} 必须记 failed（不重试）：{row['diag']}"

    no_audio = skill_voice_probe["noAudio"]
    assert no_audio["threw"] is False, "没有 Audio 不许抛错"
    assert no_audio["playNull"] is True and no_audio["diag"]["noAudio"] == 1
    assert no_audio["diag"]["index"] == "ready", (
        "没有 Audio 不影响索引：静默降级只发生在建 Audio 这一步"
    )


def test_the_skill_voice_plays_one_line_per_event_with_a_seeded_pick(
    skill_voice_probe: dict,
) -> None:
    """一条事件一句台词 / 种子选条可复现 / 变体回退 / 阵亡与胜利同一条 `play`。"""
    happy = skill_voice_probe["happy"]
    first = happy["firstRun"]
    assert len(first["srcs"]) == 3 and all(first["srcs"]), (
        f"三条同一技能的事件必须各起一路（不做同回合去重）：{first['srcs']}"
    )
    for src in first["srcs"]:
        assert src.startswith("/art/%E5%85%B3%E7%BE%BD/%E5%85%B3%E7%BE%BD/voice/"
                               "%E6%AD%A6%E5%9C%A3/"), f"路径拼错了：{src}"
    assert first["count"] == 3, f"count() 只数真的出了声的条数：{first['count']}"
    assert first["last"]["seat"] == 0 and first["last"]["hero"] == "关羽"
    assert first["last"]["skill"] == "武圣" and first["last"]["variant"] is None
    assert first["diag"]["index"] == "ready"

    assert happy["deterministic"] is True, (
        "同局种子 + 同 (seat, skill) 计数 ⇒ 两次重放选同一条："
        f"{happy['firstRun']['srcs']} vs {happy['secondRun']}"
    )

    variants = happy["variants"]
    assert variants["ok"].endswith("/voice/%E6%95%B4%E5%86%9B/%E6%88%90%E5%8A%9F/"
                                    "%E7%9A%87%E7%94%AB%E5%B5%A9_%E6%95%B4%E5%86%9B_1.mp3"), (
        f"有变体目录时走变体那一层：{variants['ok']}"
    )
    assert variants["missingNull"] is True, (
        "给了变体、那一层没有、且没有 \"\" 层 ⇒ 一声不出（不猜别的变体）"
    )
    assert variants["fallback"].endswith(
        "/voice/%E6%B2%BB%E5%86%9B/%E7%9A%87%E7%94%AB%E5%B5%A9_%E6%B2%BB%E5%86%9B_1.mp3"
    ), f"给了变体、那一层没有、但有 \"\" 层 ⇒ 回退 \"\"：{variants['fallback']}"
    assert variants["unknownNull"] is True, "索引里没有该技能 ⇒ 一声不出"
    assert variants["death"].endswith(
        "/voice/%E9%98%B5%E4%BA%A1/%E5%85%B3%E7%BE%BD_%E9%98%B5%E4%BA%A1_1.mp3"
    ), f"阵亡走同一条 play（skill=阵亡）：{variants['death']}"
    assert variants["victory"].endswith(
        "/voice/%E8%83%9C%E5%88%A9/%E5%85%B3%E7%BE%BD_%E8%83%9C%E5%88%A9_1.mp3"
    ), f"胜利走同一条 play（skill=胜利）：{variants['victory']}"

    # homebrew-voice-awakened 票 04：`awakened` 翻成 `觉醒前` / `觉醒后` 去查同一张表。
    assert variants["deathBefore"].endswith(
        "/voice/%E9%98%B5%E4%BA%A1/%E8%A7%89%E9%86%92%E5%89%8D/"
        "%E9%94%8B%C2%B7%E5%85%B3%E7%BE%BD_%E9%98%B5%E4%BA%A1_1.mp3"
    ), f"未觉醒 ⇒ 阵亡走 觉醒前 那一层：{variants['deathBefore']}"
    assert variants["deathAfter"].endswith(
        "/voice/%E9%98%B5%E4%BA%A1/%E8%A7%89%E9%86%92%E5%90%8E/"
        "%E9%94%8B%C2%B7%E5%85%B3%E7%BE%BD_%E9%98%B5%E4%BA%A1_2.mp3"
    ), f"已觉醒 ⇒ 阵亡走 觉醒后 那一层：{variants['deathAfter']}"
    assert variants["deathNoFlagNull"] is True, (
        "没给 awakened、也没有 \"\" 层 ⇒ 一声不出（不猜是觉醒前还是后）"
    )
    assert variants["deathMissingGroupFallback"].endswith(
        "/voice/%E9%98%B5%E4%BA%A1/%E5%85%B3%E7%BE%BD_%E9%98%B5%E4%BA%A1_1.mp3"
    ), f"给了觉醒变体但那一层没有 ⇒ 回退 \"\" 那一层：{variants['deathMissingGroupFallback']}"

    muted_after = happy["mutedAfter"]
    assert muted_after["silentNull"] is True, "关「♪」⇒ 一条都不建"
    assert muted_after["liveAfterMute"] == 0, "关「♪」⇒ 停掉全部存活台词"
    assert muted_after["back"], "从关到开：下一条照常自起一路"
    assert muted_after["liveAfterStopAll"] == 0, "stopAll 清空存活表"


def test_the_ink_branch_death_and_victory_are_wired_one_way() -> None:
    """`ink === false` 分流、阵亡 / 胜利的接点、换局清理、墨字音量与上限。"""
    effects = _strip_js_comments(_EFFECTS_JS.read_text(encoding="utf-8"))
    session = _strip_js_comments(_SESSION_JS.read_text(encoding="utf-8"))
    death = _strip_js_comments((STATIC_DIR / "fx-death.js").read_text(encoding="utf-8"))
    sfx_ui = _strip_js_comments((STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8"))
    ink = _strip_js_comments((STATIC_DIR / "skill-ink-fx.js").read_text(encoding="utf-8"))
    ink_sfx = _strip_js_comments((STATIC_DIR / "sfx-skill-ink.js").read_text(encoding="utf-8"))

    # 1. `ink === false` ⇒ 墨字 / 白光 / 目标线都不走；语音在末尾照播。
    play = _js_function_with_defaults(effects, "playSkillEvent")
    assert "const ink = event.ink !== false;" in play, "判据是 `!== false`（缺省仍为亮）"
    assert "if (ink && typeof skillInkFxPlay" in play, "ink=false 不许调墨字层"
    assert "if (ink) flashSkillSweep" in play, "ink=false 不许扫白光"
    assert "const targets = ink && Array.isArray(event.targets)" in play, (
        "ink=false 不许画目标线"
    )
    assert "playSkillVoice(event, seat, name);" in play, "语音在函数末尾（与亮不亮字无关）"
    assert play.index("playSkillVoice(event, seat, name);") > play.index("drawTargetLines("), (
        "语音排在墨字 / 线之后（票面「末尾调新声道」）"
    )
    voice = _js_function(effects, "playSkillVoice")
    assert "window.SgsSkillVoice" in voice and "hero_name" in _js_function(effects, "heroNameForSeat"), (
        "查表键 = 武将显示名（hero_name）+ 事件里的技能中文名"
    )

    # 2. 墨字上限删除，同座顶替与 120ms 同窗合并保留。
    assert "SKILL_INK_MAX" not in ink, "同屏上限已取消（spec Q16）"
    assert "skillInkPlays.length >=" not in ink, "`while (… length >= …)` 已删除"
    assert "if (old.seat === seat) skillInkDrop(old);" in ink, "同座顶替仍保留"
    assert "const SKILL_EVENT_MERGE_MS = 120;" in effects, "120ms 同窗合并仍保留"

    # 3. 阵亡：起动那一刻念该座位（谁死念谁），且**不受画面在播上限**约束。
    assert "deathVoicePlay(seat);" in death, "阵亡语音要接在阵亡的触发点"
    assert death.index("deathVoicePlay(seat);") < death.index(
        "if (deathPlays.length >= DEATH_FX_MAX)"
    ), "语音排在视觉上限之前：第 3 条死亡不能被画面的丢队尾一起静音"
    assert 'skill: "阵亡"' in death and 'skill: "胜利"' not in death, (
        "fx-death.js 只念阵亡；胜利在 session.js"
    )
    assert "hero_name" in death, "阵亡语音的键 = 该座位 hero_name"
    # homebrew-voice-awakened 票 04：阵亡必须带上座位的觉醒位（觉醒前 / 觉醒后分声），
    # 且它读的是**显示事实** `player.awakened`，不是 `skills[].awakened`（后者只在技能 delta
    # 时刷新，觉醒不增删技能 ⇒ 回放期会是旧值）。
    assert "awakened: deathSeatAwakened(seat)" in death, (
        "阵亡语音要按座位觉醒位选变体"
    )
    awakened_fn = _js_function(death, "deathSeatAwakened")
    assert "players[i].awakened === true" in awakened_fn, (
        "觉醒位取自快照的 `players[].awakened`（缺键按未觉醒）"
    )

    # 4. 胜利：消费 game_end 记录，只在本地位于 winners 时播；换局 stopAll + setSeed。
    victory = _js_function(session, "fireVictoryVoice")
    assert 'record.kind !== "game_end"' in victory, "判据只看 game_end 记录"
    assert "winners.includes(localSeat)" in victory, "只有本地座位在 winners 里才播"
    assert 'skill: "胜利"' in victory
    step_body = _STEP_PLAYBACK_RE.search(session)
    assert step_body is not None
    assert "fireVictoryVoice(record);" in step_body.group("body"), (
        "终局记录在 stepPlayback 里消费"
    )
    apply_view = _js_function(session, "applyView")
    assert "window.SgsSkillVoice.stopAll();" in apply_view, "换局要 stopAll（上一局的台词）"
    assert "window.SgsSkillVoice.setSeed(body.seed);" in apply_view, (
        "换局要把局种子灌进去（回放开始前就立起来）"
    )

    # 5. sfx-ui 单向灌：手势 / 开关同一个「♪」，模块不读开关内部状态。
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "skillVoiceEnsure();" in modules, "手势要在同一个 tick 里灌进去（并预取索引）"
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "skillVoiceMute(Boolean(muted));" in mute, "开关要灌到技能语音那一路"
    unlock = _js_function(sfx_ui, "damageSfxUnlock")
    assert "skillVoiceEnsure();" in unlock, "缺省静音时的第一次点击也算手势（顺手取索引）"
    voice_text = _strip_js_comments(_SFX_SKILL_VOICE_JS.read_text(encoding="utf-8"))
    for leaked in ("damageSfxOn", "damageSfxMute", "damageSfxSetEnabled", "localStorage"):
        assert leaked not in voice_text, (
            f"技能语音模块不许读 sfx-ui.js 的内部状态（{leaked}）：缝只朝一个方向"
        )

    # 6. 技能墨字音效压低到 0.4（只改音量，不改时间表）。
    assert "var MASTER_GAIN = 0.4;" in ink_sfx, "墨字音效主音量 0.4"
    assert ink_sfx.count("MASTER_GAIN") == 3, (
        "常量 + buildGraph 初值 + mute(false) 恢复目标，三处都读它"
    )
    assert "opts && opts.muted ? 0 : 0.9" not in ink_sfx, "旧的 0.9 初值必须消失"


def test_the_playback_hooks_fire_in_damage_card_chain_death_order() -> None:
    """`stepPlayback` 的演出钩子次序 = **回复 → 伤害 → 失去体力 → 卡牌语音 → 铁索 → 阵亡**。

    票 01 / 票 03 落笔时各自写过「紧挨 `fireDamageEventsThrough(record.seq)` 的下一行」；
    后来卡牌语音插在伤害与铁索之间、阵亡又接在铁索之后——于是「下一行」只对卡牌语音成立。
    这里按**真实相邻次序**一次钉住，并禁止相邻两条之间再插别的 `fire*EventsThrough`
    钩子（acceptance-map §1.1 的载体）：次序被改、或又插一条演出钩子，这条就红。

    vital-fx 票 02 有意加了两条（这是本票的交付，不是漂移）：**回复**的钩子接在
    `applyRecordEffects` 之后（它读记录本身），**失去体力**的钩子紧挨伤害那条（同一个 seq
    游标）。两条都钉进来，下一次再插钩子照样红。
    """
    session = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    # 注释不算调用点（`CODING_STANDARDS.md` §1）：先剥注释，再数真实的 `fire*EventsThrough(`。
    body = _strip_js_comments(match.group("body"))

    calls = [
        found.group(1) for found in re.finditer(r"(fire[A-Za-z]+EventsThrough)\(", body)
    ]
    assert "fireDamageEventsThrough" in calls, (
        f"伤害演出的钩子不在 stepPlayback 里：{calls}"
    )
    # 从**回复**那一条起切（技能演出钩子排在它之后、伤害之前，不在这条的契约里）。
    order = calls[calls.index("fireVitalEventsThrough"):]
    assert order == [
        "fireVitalEventsThrough",
        "fireSkillEventsThrough",
        "fireDamageEventsThrough",
        "fireHpLossEventsThrough",
        "firePreventedEventsThrough",
        "fireCardEventsThrough",
        "fireChainEventsThrough",
        "fireDeathEventsThrough",
    ], (
        "stepPlayback 的演出钩子必须依次是 回复 → 技能 → 伤害 → 失去体力 → 免疫 → 卡牌语音 → "
        f"铁索 → 阵亡，且相邻两条之间不许插别的 `fire*EventsThrough`，实际：{calls}"
    )


# ---------------------------------------------------------------------------
# vital-fx 票 01：失去体力事实只落进前端 state（本票不排播、不画）
# ---------------------------------------------------------------------------


def test_life_loss_facts_land_in_the_frontend_state_without_any_playback() -> None:
    """`applyView` 收 `body.life_loss_events` ⇒ `state.lifeLossEvents`；换局清空。

    票面 §做法 5：本票**只做事件源**——不排播、不画、不加演出钩子（排播层 `vital-fx.js`
    是票 02，本票不许凭空多出消费方）。所以这里钉三处接线，再反向钉住"伤害 / 舞台两层都
    不认识这个队列"与"session.js 里没有第二个读它的地方"。

    **票 02 已经接上消费方**（`vital-fx.js:fireHpLossEventsThrough`），但消费方**不在**
    `session.js` 里读这张表（钩子只传 seq），所以这条用例一个字不用改：它钉的仍是
    "事实落进 state 这几处接线"与"伤害 / 动效 / 舞台三层不认识这个队列"。
    """
    session = _SESSION_JS.read_text(encoding="utf-8")
    apply_view = _js_function(session, "applyView")

    assert "if (!Array.isArray(state.lifeLossEvents)) state.lifeLossEvents = [];" in apply_view, (
        "`applyView` 要照 `state.damageEvents` 的姿态惰性初始化队列"
    )
    assert (
        "for (const event of body.life_loss_events || []) state.lifeLossEvents.push(event);"
        in apply_view
    ), "`applyView` 必须把载荷里的 `body.life_loss_events` 收进队列"
    assert "state.lifeLossEvents = [];" in apply_view, (
        "换会话要清空（上一局的事实不属于新局）"
    )

    commit = _js_function(session, "commitView")
    assert "state.lifeLossEvents = [];" in commit, (
        "换局的另一处同样清空（与 `state.damageEvents` 同一块，别只在 applyView 清一半）"
    )

    body = _strip_js_comments(session)
    touched = [line.strip() for line in body.splitlines() if "lifeLossEvents" in line]
    assert len(touched) == 4, (
        "`session.js` 里只许有这几处读写（换会话复位 / 惰性初始化 + push / commit 清空）："
        f"本票不排播、不画，多出来的引用就是提前接上了还没到的层：{touched}"
    )

    for name in ("effects.js", "damage-fx.js", "fx-core.js", "table.js"):
        source = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        assert "lifeLossEvents" not in source, (
            f"{name} 不认识 `state.lifeLossEvents`：失去体力的排播 / 画面是票 02 / 03，"
            "伤害 / 动效两层一个字都不动"
        )


# ---------------------------------------------------------------------------
# vital-fx 票 02：体力演出的排播缝（`vital-fx.js`）
#
# 机械的四半（行为归烟测 `U-VITAL-02..`）：
# 1. **脚本清单 / 层 / 样式**：`vital-fx.js` 紧挨 `damage-fx.js`（且排在 `sfx-ui.js` 之前，
#    后者要读 `vitalFxCapFor` 定声道池长）；`#t-vital-fx.vital-fx-layer` 是壳里又一张透明
#    覆盖层（z 与伤害层同档、DOM 在后 ⇒ 画在伤害层之上），**不挂 `filter`、不碰 `.fx-flash`**。
# 2. **家族表 + 三个只读口**（node 探针驱动真函数）：`vitalFxRendererFor` /
#    `vitalFxCapFor`（1–8、缺省 2、钳在读者侧）/ `vitalFxHoldFor`（HP_LOSS 恒 false、
#    HEAL 3+ true）。
# 3. **两条事件源 + 一把闸门 + 时停登记**：`stepPlayback` 里
#    `fireHpLossEventsThrough(record.seq)` 紧挨伤害那条、`fireVitalEventsThrough(record)`
#    在 `applyRecordEffects` 之后；`registerPlaybackHold("vital", vitalFxPlaybackHold)`；
#    三处收尾钩子（`renderTable` / `commitView` / 换局清 `state.lifeLossEvents`）。
# 4. **音效接缝**：`VITAL_SFX_ENGINES` + 四个 `vitalSfx*` 调用点，缺件静默（票 03 / 04 之前
#    两个模块都不存在，这一条今天就生效）。
# ---------------------------------------------------------------------------

_VITAL_FX_JS = STATIC_DIR / "vital-fx.js"

# vital-fx 票 03 / 04 的四个模块（画面 / 音效各两份）。这张表是"新模块必须登记"的落点：
# 它逐行断言"清单里有、磁盘上有、挂了全局名、不发请求、不接管 DOM"。
# 票 03 追加失去体力两行；票 04 追加回复体力两行（spec §硬约束把四个全局名逐名列了出来）。
_VITAL_FX_GLOBALS: dict[str, str] = {
    "fx-hp-loss.js": "SgsHpLossFX",
    "sfx-hp-loss.js": "SgsHpLossSfx",
    "fx-heal.js": "SgsHealFX",
    "sfx-heal.js": "SgsHealSfx",
}


def test_the_vital_fx_playback_layer_is_listed_next_to_damage_fx() -> None:
    """`vital-fx.js` 进清单、紧挨 `damage-fx.js`，且仍是一份**独立**的普通严格脚本。

    「独立」是 spec §硬约束：它有自己的家族表 / cap 口 / 队列 / 时停判据，**不许**借伤害
    家族的三个函数（`damageFxNatureKind` / `damageFxRendererFor` / `damageFxCapFor`）——
    那样两条家族的 cap / 错开 / 灰阶口径会互相打架。三个借来的只读小工具（布局 / 时钟）
    都按 `typeof` 在**调用时**解析，与 `damage-fx.js` 同一个方向。
    """
    srcs = _script_srcs()
    assert "vital-fx.js" in srcs, f"index.html 必须加载 vital-fx.js：{srcs}"
    assert (STATIC_DIR / "vital-fx.js").is_file(), "static/ 里缺少 vital-fx.js"
    assert srcs.index("vital-fx.js") == srcs.index("damage-fx.js") + 1, (
        f"vital-fx.js 必须紧挨 damage-fx.js（同姿态的独立排播层）：{srcs}"
    )
    assert srcs.index("vital-fx.js") < srcs.index("sfx-ui.js"), (
        "vital-fx.js 要排在 sfx-ui.js 之前（后者读 vitalFxCapFor 定声道池长）"
    )

    text = _VITAL_FX_JS.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
        "vital-fx.js 的首条语句必须是 \"use strict\";"
    )
    assert not re.search(r"^\s*(?:import|export)\b", text, re.M), (
        "vital-fx.js 是普通脚本：不许 ESM"
    )
    body = _strip_js_comments(text)
    assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", body), "vital-fx.js 不发请求"
    assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", body), (
        "vital-fx.js 不自己取 DOM：层用 `$(\"t-vital-fx\")`，布局工具借 effects.js"
    )
    for name in ("damageFxNatureKind", "damageFxRendererFor", "damageFxCapFor"):
        assert name not in body, (
            f"vital-fx.js 不许调 {name}：两条家族不共用户口（spec §硬约束）"
        )
    assert re.search(r'^const VITAL_FX_FAMILIES = \{$', body, re.M), (
        "家族表必须是这一份文件里的唯一查表处（`const VITAL_FX_FAMILIES = {`）"
    )
    assert re.search(r'^  HP_LOSS:\s+\{', body, re.M) and re.search(r'^  HEAL:\s+\{', body, re.M), (
        "家族表有且只有 HP_LOSS / HEAL 两行"
    )
    assert 'registerPlaybackHold("vital", vitalFxPlaybackHold);' in body, (
        "文件末尾要把 `vitalFxPlaybackHold` 登记进排播侧的暂停表（登记名 = vital）"
    )
    assert '$("t-vital-fx")' in body, "层节点按 id 取（`$` 是 core.js 的读取口）"


def test_vital_fx_scripts_keep_their_global_names_and_stay_static() -> None:
    """票 03 / 04 的四个模块（画面 / 音效）逐行登记在 `_VITAL_FX_GLOBALS` 里。

    票 02 建这张表时它是空的（四个模块还不存在）；票 03 补上失去体力的两行、票 04 补上回复体力
    的两行之后，它逐行断言"清单里有、磁盘上有、顺序在 `sfx-ui.js` 之前、挂了全局名、不发请求、
    不接管 DOM"。四个模块现在都在清单里（票 04 起 `fx-heal.js` / `sfx-heal.js` 允许且必须加载）。
    """
    srcs = _script_srcs()
    for name, global_name in _VITAL_FX_GLOBALS.items():
        assert name in srcs, f"index.html 必须加载 {name}：{srcs}"
        assert (STATIC_DIR / name).is_file(), f"static/ 里缺少 {name}"
        assert srcs.index(name) < srcs.index("sfx-ui.js"), (
            f"{name} 必须在 sfx-ui.js 之前（音效 / 声道池按名取它）"
        )
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
            f"{name} 的首条语句必须是 \"use strict\";"
        )
        assert re.search(rf"global\.{global_name}\s*=\s*\{{", text), (
            f"{name} 必须把入口挂在 window.{global_name}"
        )
        assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", text), (
            f"{name} 是纯静态脚本：不发请求"
        )
        assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", text), (
            f"{name} 不接管 DOM（覆盖层与挂载是排播层的事）"
        )


def test_anim_ini_registers_the_vital_fx_concurrency_keys() -> None:
    """`hp_loss_fx_concurrency` / `heal_fx_concurrency`（1–8、缺省 2）进 `anim.ini`。

    两份键与三个伤害并发表同一口径：缺键 / 非数字回退缺省 2、`0` / 负数钳到 1、`> 8` 钳到 8
    ——钳制在**读者侧**（`vitalFxCapFor`），`anim.js` 只搬数字。新前缀必须同批登记为外来键，
    否则 `anim.js` 会把它们当未知键删掉、用户改了不生效。
    """
    entries = _ini_entries()
    for key, family in (("hp_loss_fx_concurrency", "HP_LOSS"), ("heal_fx_concurrency", "HEAL")):
        assert key in entries, f"anim.ini 缺少并发表键 {key}（{family} 的 cap）"
        assert float(entries[key]) == 2, f"{key} 的缺省是 2（spec §多目标）：{entries[key]}"
    ini_text = _ANIM_INI.read_text(encoding="utf-8")
    for key, family in (("hp_loss_fx_concurrency", "HP_LOSS"), ("heal_fx_concurrency", "HEAL")):
        assert re.search(rf"^{key}\s*=\s*2\s+#\s*\S+", ini_text, re.M), (
            f"{key} 必须带一行注释（用户改得动）：{entries[key]}"
        )
    assert "并发表" in ini_text, "并发表那一块的口径要写清（1–8 / 缺省 2 / 钳在读者侧）"

    anim_js = _ANIM_JS.read_text(encoding="utf-8")
    prefixes = re.search(r"^const ANIM_FOREIGN_KEY_PREFIXES = \[(?P<body>[^\]]*)\];$", anim_js, re.M)
    assert prefixes is not None, "anim.js 里找不到 ANIM_FOREIGN_KEY_PREFIXES"
    for prefix in ("hp_loss_fx_", "heal_fx_"):
        assert f'"{prefix}"' in prefixes.group("body"), (
            f"anim.js 必须把 {prefix} 登记成外来键（默认值 / 钳制在票 03 / 04 的模块里）"
        )


# ---------------------------------------------------------------------------
# immune-fx 票 03：「免疫伤害」演出的前端接线（画面 / 排播 / 清单 / anim.ini）
#
# 事实面由票 01（引擎只增缓冲）+ 票 02（载荷键 `prevented_events`）定死：形状
# `{seq, source, target}`，一次免疫恰好一条，`source` 可为 `null`（不猜来源），
# **不带**伤害值 / 属性（用户裁定 Q4 / Q6：所有免疫同一个画面）。本票只做 UI。
# 观感归人验收（素材包 `outputs/sgs-immune-fx/`），这里只钉机械锚：
# 三条事件接线、三个 `Infinity` 冲刷点、`renderTable` / `commitView` 的收尾两行、
# 合成次序、以及"排播层不借伤害 / 体力的口"。
# ---------------------------------------------------------------------------

_IMMUNE_FX_JS = STATIC_DIR / "immune-fx.js"
_IMMUNE_FX_RENDERER = STATIC_DIR / "fx-immune.js"
_IMMUNE_FX_GLOBALS: dict[str, str] = {
    "fx-immune.js": "SgsImmuneFX",
    "sfx-immune.js": "SgsImmuneSfx",
}
_IMMUNE_FX_SFX = STATIC_DIR / "sfx-immune.js"


def test_the_immune_playback_layer_hangs_off_the_prevented_channel() -> None:
    """`prevented_events` → `state.preventedEvents` → `firePreventedEventsThrough` → 演出。

    **三个冲刷点一个都不能漏**（票 02 的 UI 契约第 1 条）：纯刷新（`applyView` 的
    `Infinity`）、批尾兜底（`finishPlayback` 的 `Infinity`）、逐条回放（`stepPlayback`
    的 `record.seq`）。漏一处就是"第一批与收尾不播"，而且不报错。
    """
    srcs = _script_srcs()
    assert "immune-fx.js" in srcs and "fx-immune.js" in srcs, f"index.html 必须加载两层：{srcs}"
    assert srcs.index("immune-fx.js") == srcs.index("vital-fx.js") + 1, (
        f"免疫排播层紧挨体力排播层（同姿态的独立一层）：{srcs}"
    )
    assert srcs.index("fx-immune.js") > srcs.index("fx-heal.js"), (
        "免疫画面模块排在体力画面之后（同一套 create / gameTiming / TIMING_* 形状）"
    )

    session = _SESSION_JS.read_text(encoding="utf-8")
    apply_view = _js_function(session, "applyView")
    assert "if (!Array.isArray(state.preventedEvents)) state.preventedEvents = [];" in apply_view, (
        "`applyView` 要照 `state.damageEvents` 的姿态惰性初始化队列（静态 jsonl ⇒ 空数组）"
    )
    assert (
        "for (const event of body.prevented_events || []) state.preventedEvents.push(event);"
        in apply_view
    ), "`applyView` 必须把载荷里的 `body.prevented_events` 收进队列"
    assert "state.preventedEvents = [];" in apply_view, "换会话要清空（上一局的事实不属于新局）"

    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = _strip_js_comments(match.group("body"))
    hp_call = "fireHpLossEventsThrough(record.seq);"
    prevented_call = "firePreventedEventsThrough(record.seq);"
    assert prevented_call in body, "免疫演出必须挂在同一条 seq 游标上"
    assert body[body.index(hp_call) + len(hp_call):body.index(prevented_call)].strip() == "", (
        "`firePreventedEventsThrough(record.seq)` 紧挨 `fireHpLossEventsThrough(record.seq)` 的下一行"
    )
    assert "firePreventedEventsThrough(Infinity);" in apply_view, (
        "纯刷新没有回放时，免疫事实按响应立即消费（三个 Infinity 冲刷点之一）"
    )
    finish = _js_function(session, "finishPlayback")
    assert "firePreventedEventsThrough(Infinity);" in finish, (
        "批尾兜底同样消费到点的事实（三个 Infinity 冲刷点之二）"
    )

    commit = _js_function(session, "commitView")
    assert "clearImmuneFx();" in commit, "换局要清免疫演出的队列 / 画布 / 计时器"
    assert "state.preventedEvents = [];" in commit, "换局的另一处同样清空事实队列"
    assert commit.index("clearVitalFx();") < commit.index("clearImmuneFx();"), (
        "三层各清各的（免疫层挨着体力层那一段）"
    )

    table = _TABLE_JS.read_text(encoding="utf-8")
    render = _strip_js_comments(_js_function(table, "renderTable"))
    assert "immuneDropStalePlays();" in render, "`renderTable` 末尾要按矩形作废免疫在播演出"
    assert render.index("vitalDropStalePlays();") < render.index("immuneDropStalePlays();"), (
        "免疫的作废钩子排在体力之后（不挤伤害 / 体力的既有相邻关系）"
    )

    # 排播层：独立一层、独立 cap 口、没有时停（免疫不是重演出）。
    text = _IMMUNE_FX_JS.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", text, count=1).startswith('"use strict";'), (
        "immune-fx.js 的首条语句必须是 \"use strict\";"
    )
    assert not re.search(r"^\s*(?:import|export)\b", text, re.M), "immune-fx.js 是普通脚本"
    core = _strip_js_comments(text)
    assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", core), "immune-fx.js 不发请求"
    assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", core), (
        "immune-fx.js 不自己取 DOM：层用 `$(\"t-immune-fx\")`"
    )
    for name in ("damageFxNatureKind", "damageFxRendererFor", "damageFxCapFor",
                 "vitalFxCapFor", "vitalFxFamilyFor"):
        assert name not in core, f"免疫层不许借 {name}：它是自己的 cap 口 / 家族表"
    assert 'const IMMUNE_FX_CAP_KEY = "immune_fx_concurrency";' in core, "cap 键只写一处"
    assert "const IMMUNE_FX_VARIANT = 2;" in core, (
        "载荷没有伤害值 ⇒ 牌桌档固定一个档位（素材包「交辉」）"
    )
    assert 'fxStageRegister("immune"' in core, "要把绘制口登记进共享画布"
    assert 'registerPlaybackHold' not in core, "免疫不冻回放（没有时停）"
    assert '$("t-immune-fx")' in core, "层节点按 id 取（`$` 是 core.js 的读取口）"

    renderer = _IMMUNE_FX_RENDERER.read_text(encoding="utf-8")
    assert re.search(r"global\.SgsImmuneFX\s*=\s*\{", renderer), (
        "fx-immune.js 必须把入口挂在 window.SgsImmuneFX"
    )
    assert 'var TIMING_PREFIX = "immune_fx_";' in renderer, "时间轴前缀与 anim.ini 一致"
    assert 'text: "免疫"' in renderer or '"免疫"' in renderer, "牌桌档画的是「免疫」二字"

    # 音效：一份车道适配器（`SgsImmuneSfx`）+ 四个单向调用点，与体力同一套开关 / 手势 /
    # 缺件静默；cue 只读画面时间轴（不在音效里另写秒数）。
    assert "sfx-immune.js" in srcs, f"index.html 必须加载 sfx-immune.js：{srcs}"
    assert srcs.index("sfx-heal.js") < srcs.index("sfx-immune.js") < srcs.index("sfx-ui.js"), (
        f"sfx-immune.js 排在体力音效之后、sfx-ui.js 之前（声道池按名取它）：{srcs}"
    )
    sfx = _IMMUNE_FX_SFX.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", sfx, count=1).startswith('"use strict";'), (
        "sfx-immune.js 的首条语句必须是 \"use strict\";"
    )
    assert re.search(r"global\.SgsImmuneSfx\s*=\s*\{", sfx), (
        "sfx-immune.js 必须把入口挂在 window.SgsImmuneSfx"
    )
    assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", sfx), "音效是纯静态脚本：不发请求"
    assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", sfx), (
        "sfx-immune.js 不接管 DOM"
    )
    assert "function create(timeline)" in sfx and "tick: function (t" in sfx, (
        "音效要与 SgsHealSfx 同形（create(timeline) → start/stop/mute/tick）"
    )
    sfx_ui = (STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8")
    assert 'const IMMUNE_SFX_ENGINE = { key: "SgsImmuneSfx", fx: "SgsImmuneFX" };' in sfx_ui, (
        "免疫音效 / 画面模块名只写在 sfx-ui.js 这一张表里"
    )
    lanes = _js_function(sfx_ui, "immuneSfxEnsureLanes")
    assert "damageSfxLanes[key]" in lanes and "immuneFxCapFor()" in lanes, (
        "复用按模块分桶的声道池；池长 = 免疫层的 cap（唯一读口）"
    )
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "immuneSfxEnsureModule()" in modules, "免疫音效要在**同一个手势**里建"
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "immuneSfxMute" in mute, "开关要灌到免疫那一路（同一次静音）"
    for name in ("immuneSfxStart", "immuneSfxTick", "immuneSfxStop", "immuneSfxStopAll"):
        assert re.search(rf"^function {name}\(", sfx_ui, re.M), f"sfx-ui.js 缺 {name}()"
        assert name in core, f"immune-fx.js 要在对应点调 {name}（单向缝：它只接 play 对象）"

    entries = _ini_entries()
    assert "immune_fx_concurrency" in entries and float(entries["immune_fx_concurrency"]) == 2, (
        "anim.ini 要登记并发表（缺省 2）"
    )
    for field in ("total", "word", "sweep"):
        assert f"immune_fx_2_{field}" in entries, f"牌桌档唯一活键 immune_fx_2_{field} 必须在 anim.ini"
    anim_js = _ANIM_JS.read_text(encoding="utf-8")
    prefixes = re.search(r"^const ANIM_FOREIGN_KEY_PREFIXES = \[(?P<body>[^\]]*)\];$", anim_js, re.M)
    assert prefixes is not None, "anim.js 里找不到 ANIM_FOREIGN_KEY_PREFIXES"
    assert '"immune_fx_"' in prefixes.group("body"), (
        "anim.js 必须把 immune_fx_ 登记成外来键（默认值 / 钳制在画面模块里）"
    )
    stage = (STATIC_DIR / "fx-stage.js").read_text(encoding="utf-8")
    assert re.search(
        r'^const FX_STAGE_ORDER = \["damage", "vital", "immune", "ink"\];$', stage, re.M
    ), "合成次序里 immune 排在墨字之前（技能名仍压在整牌光效上）"


_VITAL_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ini = readFileSync("tools/sgs_web/static/anim.ini", "utf8");

/* 每份脚本单独编译、同一个 context 的全局词法作用域跨脚本可见——与页面一致的加载方式。
 * 每个 ini 变体起**新的** sandbox（= 用户改完文件刷新页面）：`animLoadConfig` 只做
 * `Object.assign`，上一份表里留下的键不会因为这一份删了而消失。 */
function makeSandbox(iniText = ini) {
  const noteNode = { textContent: "", hidden: true };
  const context = vm.createContext({
    console,
    setTimeout,
    clearTimeout,
    fetch: async () => ({ ok: true, text: async () => iniText }),
    document: {
      getElementById: (id) => (id === "t-anim-note" ? noteNode : null),
      createElement: () => ({
        style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        appendChild() {},
        setAttribute() {},
      }),
    },
  });
  context.globalThis = context;
  context.window = context;
  context.$ = (id) => context.document.getElementById(id);
  for (const name of ["anim.js", "vital-fx.js"]) {
    vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, { filename: name });
  }
  return context;
}

const context = makeSandbox();
const report = await vm.runInContext(
  `(async () => {
     await animReady;
     const row = (name) => {
       const spec = VITAL_FX_FAMILIES[name];
       return {
         renderer: spec.renderer,
         fallback: spec.fallback,
         holdsAt: String(spec.holdsAt),
         cap: spec.cap,
         stagger: spec.stagger,
       };
     };
     // 画面模块按**全局名**调用时解析：缺件 ⇒ null（不播，事件仍被消费）。
     const missing = vitalFxRendererFor("HP_LOSS");
     const unknownFamily = vitalFxFamilyFor("POISON");
     const stub = {
       create() {},
       TIMING_PREFIX: "hp_loss_fx_",
       TIMING_FIELDS: ["total", "fade"],
     };
     window.SgsHpLossFX = stub;
     const resolvedAtCallTime = vitalFxRendererFor("HP_LOSS") === stub;
     // 时间轴字段表：前缀 / 字段名都从画面模块读，缺键不硬造，非数字跳过。
     Object.assign(animConfig, {
       hp_loss_fx_3_total: 1800,
       hp_loss_fx_3_fade: 250,
       hp_loss_fx_2_total: "abc",
     });
     const timing = {
       three: vitalFxTiming("HP_LOSS", 3),
       two: vitalFxTiming("HP_LOSS", 2),
     };
     delete window.SgsHpLossFX;
     const afterDelete = vitalFxRendererFor("HP_LOSS");
     const withoutModule = vitalFxTiming("HP_LOSS", 3);
     // 时停判据：在播表 + 队列都算（回复 3+ 档串行，交接缝隙也不许漏冻）。
     const holdEmpty = vitalFxPlaybackHold();
     vitalPlays.push({ family: "HEAL", variant: 3 });
     const holdLiveHeal = vitalFxPlaybackHold();
     vitalPlays.length = 0;
     vitalQueue.push({ family: "HEAL", amount: 3 });
     const holdQueuedHeal = vitalFxPlaybackHold();
     vitalQueue.length = 0;
     vitalPlays.push({ family: "HP_LOSS", variant: 3 });
     const holdLiveHpLoss = vitalFxPlaybackHold();
     vitalPlays.length = 0;
     vitalQueue.push({ family: "HEAL", amount: 2 });
     const holdQueuedHealLight = vitalFxPlaybackHold();
     vitalQueue.length = 0;
     return JSON.stringify({
       families: Object.keys(VITAL_FX_FAMILIES),
       hpLoss: row("HP_LOSS"),
       heal: row("HEAL"),
       missing,
       unknownFamily,
       resolvedAtCallTime,
       afterDelete,
       timing,
       withoutModule,
       hold: {
         empty: holdEmpty,
         liveHeal: holdLiveHeal,
         queuedHeal: holdQueuedHeal,
         liveHpLoss: holdLiveHpLoss,
         queuedHealLight: holdQueuedHealLight,
         hpLossAlways: [vitalFxHoldFor("HP_LOSS", 1), vitalFxHoldFor("HP_LOSS", 3)],
         healByTier: [
           vitalFxHoldFor("HEAL", 1),
           vitalFxHoldFor("HEAL", 2),
           vitalFxHoldFor("HEAL", 3),
           vitalFxHoldFor("HEAL", 4),
         ],
         unknown: vitalFxHoldFor("POISON", 3),
       },
       variant: {
         one: vitalFxVariantOf(1),
         two: vitalFxVariantOf(2),
         three: vitalFxVariantOf(3),
         four: vitalFxVariantOf(4),
         zero: vitalFxVariantOf(0),
         junk: vitalFxVariantOf("abc"),
       },
       caps: {
         hpLoss: vitalFxCapFor("HP_LOSS"),
         heal: vitalFxCapFor("HEAL"),
         unknown: vitalFxCapFor("POISON"),
       },
       constants: {
         stagger: VITAL_FX_STAGGER_MS,
         concurrency: VITAL_FX_CONCURRENCY,
         capMin: VITAL_FX_CAP_MIN,
         capMax: VITAL_FX_CAP_MAX,
         maxVariant: VITAL_FX_MAX_VARIANT,
       },
       note: $("t-anim-note").textContent,
       animConfigKeys: Object.keys(animConfig),
     });
   })()`,
  context,
  { filename: "vital_fx_probe.js" },
);
console.log(report);
"""


def _vital_fx_probe() -> dict:
    """跑真 `anim.js` + 真 `vital-fx.js`（node vm），拿回家族表 / 三个只读口 / 时停判据。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "vital_fx_probe.mjs"
        probe.write_text(_VITAL_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"vital-fx 探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def vital_fx_probe() -> dict:
    """一次探针跑完，家族表 / cap / 时停几条用例共用。"""
    return _vital_fx_probe()


def test_the_vital_fx_family_table_is_the_only_lookup_and_its_rows_say_everything(
    vital_fx_probe: dict,
) -> None:
    """票面 §1：家族表两行、字段齐全；`holdsAt` 是时停的唯一真源。

    - `renderer` / `fallback` 存**全局名**（调用时解析）——两个画面模块是票 03 / 04 的文件，
      今天都不存在；
    - `holdsAt`：失去体力 `Infinity`（永不冻）、回复 `3`（3+ 档冻）；
    - `cap`：`anim.ini` 的键名，只在这张表里写一次；
    - `fallback: null` = 模块缺件就不播（与雷 / 火同姿态），事件仍被消费。
    """
    probe = vital_fx_probe
    assert probe["families"] == ["HP_LOSS", "HEAL"], f"家族表只有两行：{probe['families']}"
    assert probe["hpLoss"] == {
        "renderer": "SgsHpLossFX", "fallback": None, "holdsAt": "Infinity",
        "cap": "hp_loss_fx_concurrency", "stagger": True,
    }, f"失去体力那一行：{probe['hpLoss']}"
    assert probe["heal"] == {
        "renderer": "SgsHealFX", "fallback": None, "holdsAt": "3",
        "cap": "heal_fx_concurrency", "stagger": True,
    }, f"回复那一行：{probe['heal']}"

    # 全局名调用时解析：现在都没有模块 ⇒ 不播；装上就是它；卸掉又变回 null。
    assert probe["missing"] is None, "缺件必须返回 null（不播，事件仍被消费）"
    assert probe["unknownFamily"] is None, "未登记的家族没有 fallback"
    assert probe["resolvedAtCallTime"] is True, "`vitalFxRendererFor` 必须在调用时解析全局名"
    assert probe["afterDelete"] is None, "模块不在时不许记缓存（缺件 → 不播）"

    # 三条硬口径常量（票面 §1 / §2 / §3）。
    assert probe["constants"] == {
        "stagger": 120, "concurrency": 2, "capMin": 1, "capMax": 8, "maxVariant": 3,
    }, f"常量：{probe['constants']}"
    assert probe["variant"] == {
        "one": 1, "two": 2, "three": 3, "four": 3, "zero": 1, "junk": 1,
    }, f"档位换算（3+ 一律 3 档）：{probe['variant']}"
    # cap 键名只在家族表里写一次（读的一侧是 `vitalFxCapFor`）。
    body = _strip_js_comments(_VITAL_FX_JS.read_text(encoding="utf-8"))
    for key in ("hp_loss_fx_concurrency", "heal_fx_concurrency"):
        assert body.count(f'"{key}"') == 1, f"{key} 只许在家族表里出现一次：{body.count(key)}"


def test_the_vital_fx_hold_is_per_family_and_counts_plays_and_queue(vital_fx_probe: dict) -> None:
    """票面 §3：`vitalFxHoldFor(family, variant)` 的矩阵 + 原因串。

    - `HP_LOSS` **恒 false**（用户口径：失去体力不冻回放），1 档到 3+ 档都一样；
    - `HEAL` **3+ 档 true**、1 / 2 档 false；
    - `vitalFxPlaybackHold()` 返回原因串 `"heal:3"`，**在播表与队列都算**（票面 §3 / trap：
      重演出串行后"上一条摘层、下一条还没起"的缝隙也不许漏冻）。
    """
    hold = vital_fx_probe["hold"]
    assert hold["hpLossAlways"] == [False, False], f"失去体力永不冻：{hold['hpLossAlways']}"
    assert hold["healByTier"] == [False, False, True, True], (
        f"回复 1 / 2 档不冻、3+ 档冻：{hold['healByTier']}"
    )
    assert hold["unknown"] is False, "未登记家族不冻"
    assert hold["empty"] == "", "没有在播 / 排队 ⇒ 空串（不要求暂停）"
    assert hold["liveHeal"] == "heal:3", f"3+ 档回复在播：{hold['liveHeal']}"
    assert hold["queuedHeal"] == "heal:3", (
        f"排队里的 3+ 档回复也算（串行交接的缝隙不许漏冻）：{hold['queuedHeal']}"
    )
    assert hold["liveHpLoss"] == "", (
        f"失去体力在播也不许要求暂停（`hp-loss` 这个原因串永远不返回）：{hold['liveHpLoss']}"
    )
    assert hold["queuedHealLight"] == "", "排队的 2 档回复不冻"
    # 原因串里的数字来自家族表（不另写一份 3）。
    body = _strip_js_comments(_VITAL_FX_JS.read_text(encoding="utf-8"))
    reason = _js_function(body, "vitalFxHoldReason")
    assert "spec.holdsAt" in reason, f"原因串必须从家族表取阈值：{reason}"
    assert "heal:3" not in body, "别在别处硬写 `heal:3`（唯一真源是家族表的 holdsAt）"


def test_the_vital_fx_cap_is_read_per_family_from_anim_ini(vital_fx_probe: dict) -> None:
    """票面 §1：cap 键只写在家族表里、读的一侧是 `vitalFxCapFor`，**钳在读者侧**。

    每个变体都是**一份真 ini 文本 → 全新 sandbox → `animLoadConfig()`**（= 用户改完文件刷新
    页面），这条链同时证明：新键没被 `anim.js` 的未知键过滤器删掉、解析出的就是生效值。
    缺键 / 非数字 → 2；`0` / 负数 → 1；`> 8` → 8；小数取整（cap 是条数）。
    """
    caps = vital_fx_probe["caps"]
    assert caps == {"hpLoss": 2, "heal": 2, "unknown": 2}, (
        f"真 ini 的缺省都是 2（spec §多目标）；未登记家族也走缺省：{caps}"
    )
    # 静态口径：读口唯一、调 animTiming（不是自己缓存一份数字）。
    cap_for = _js_function(_VITAL_FX_JS.read_text(encoding="utf-8"), "vitalFxCapFor")
    assert "animTiming(" in cap_for, "cap 的读取入口必须**调用时**解析 anim.ini"
    assert "VITAL_FX_CONCURRENCY" in cap_for, "缺键 / 非数字回退缺省 2"
    assert "VITAL_FX_CAP_MIN" in cap_for and "VITAL_FX_CAP_MAX" in cap_for, "钳制在读者侧"
    assert "Math.round" in cap_for, "cap 是条数：小数取整"


def test_the_vital_fx_timing_reader_derives_fields_from_the_renderer_module(
    vital_fx_probe: dict,
) -> None:
    """票面 §1：`vitalFxTiming` 只搬数字，字段名 / 前缀来自画面模块（票 03 / 04 的 `DEFAULT_TIMING`）。

    缺键不硬造、非数字跳过；画面模块缺件 ⇒ 空表（`create()` 根本不会被调到）。
    """
    timing = vital_fx_probe["timing"]
    assert timing["three"] == {"hp_loss_fx_3_total": 1800, "hp_loss_fx_3_fade": 250}, (
        f"字段名从前缀 + TIMING_FIELDS 得来、值原样搬：{timing['three']}"
    )
    assert timing["two"] == {}, f"非数字跳过、缺键不硬造：{timing['two']}"
    assert vital_fx_probe["withoutModule"] == {}, (
        "画面模块缺件 ⇒ 时间轴空表（与 `renderer: null` 一致：不播）"
    )


def test_the_vital_fx_playback_hooks_are_wired_into_session_and_table() -> None:
    """票面 §2 / §4：两条事件源的触发点 + 三处收尾钩子。

    - **失去体力**：`fireHpLossEventsThrough(record.seq)` 与伤害事件**共用同一条 seq 游标**，
      紧挨 `fireDamageEventsThrough(record.seq)` 的下一行；两条盲刷路径（无记录 / 批尾兜底）
      也照伤害那两处写成 `Infinity`；
    - **回复**：`fireVitalEventsThrough(record)` 在 `applyRecordEffects(record, …)` **之后**
      （一条 `hp_change` 记录就是回复的事实源）；
    - **收尾**：`table.js:renderTable` 末尾 `vitalDropStalePlays()`（紧挨伤害那条）、
      `session.js:commitView` 换会话时 `clearVitalFx()`，`state.lifeLossEvents = []` 仍由
      `commitView` 自己清（票 01 落的那一行）。
    """
    session = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(session)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = _strip_js_comments(match.group("body"))

    damage_call = "fireDamageEventsThrough(record.seq);"
    hp_call = "fireHpLossEventsThrough(record.seq);"
    assert damage_call in body and hp_call in body, (
        "失去体力的排播钩子必须挂在伤害事件同一条 seq 游标上"
    )
    damage_at = body.index(damage_call)
    hp_at = body.index(hp_call)
    assert body[damage_at + len(damage_call):hp_at].strip() == "", (
        "`fireHpLossEventsThrough(record.seq)` 必须紧挨 `fireDamageEventsThrough(record.seq)` 的下一行"
    )
    apply_at = body.index("applyRecordEffects(record")
    heal_at = body.index("fireVitalEventsThrough(record);")
    assert apply_at < heal_at, "回复的排播钩子在 `applyRecordEffects` 之后调"
    assert heal_at < body.index("fireSkillEventsThrough(record.seq);"), (
        "回复钩子与其它演出钩子同一段（`applyRecordEffects` 之后、别的演出之前）"
    )

    # 两条盲刷路径照伤害层的姿态（无记录时的纯刷新 / 批尾兜底）。
    apply_view = _js_function(session, "applyView")
    assert "fireHpLossEventsThrough(Infinity);" in apply_view, (
        "纯刷新没有回放时，失去体力事实按响应立即消费（照 fireDamageEventsThrough 的姿态）"
    )
    finish = _js_function(session, "finishPlayback")
    assert "fireHpLossEventsThrough(Infinity);" in finish, "批尾兜底同样消费到点的事实"

    # 收尾钩子（反向零调用：排播层不自己挂到动效层里）。
    table = _TABLE_JS.read_text(encoding="utf-8")
    render = _strip_js_comments(_js_function(table, "renderTable"))
    drop = "damageDropStalePlays();"
    vital_drop = "vitalDropStalePlays();"
    assert drop in render and vital_drop in render, "`renderTable` 末尾要按矩形作废体力在播演出"
    assert render[render.index(drop) + len(drop):render.index(vital_drop)].strip() == "", (
        "`vitalDropStalePlays()` 紧挨 `damageDropStalePlays()`（两层各判各的，两行挨着）"
    )

    commit = _js_function(session, "commitView")
    assert "clearVitalFx();" in commit, "换局要清体力演出的队列 / 画布 / 计时器 / 声音"
    assert commit.index("clearDamageFx();") < commit.index("clearVitalFx();"), (
        "两层各清各的（体力层的清场挨着伤害层那一段）"
    )
    assert commit.index("clearVitalFx();") < commit.index("state.lifeLossEvents = [];"), (
        "先清演出、再清事实队列（与 `state.damageEvents` 同姿态）"
    )


def test_the_vital_sfx_seam_sits_behind_the_same_switch_and_degrades_silently() -> None:
    """票面 §5：`VITAL_SFX_ENGINES` + 四个 `vitalSfx*` 调用点，三条既有口径逐字沿用。

    「同一套开关」= **缺省静音** / **一次性手势** / **没有 `AudioContext` 就静默降级**；
    声道池按模块分组的机制复用伤害那张表（`damageSfxLanes` 按 key 分桶、池长 = `vitalFxCapFor`、
    槽位超出补建）。本票交付时两个音效模块（票 03 / 04）**都还不存在**：`vitalSfxEnsureModules`
    必须逐行走 `if (!engine.sfx) continue;`——不抛错、不建 `AudioContext`、也不留空桶
    （行为由烟测 `U-VITAL-08` 钉，这里钉接线与缺件分支的位置）。
    """
    sfx_ui = (STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8")
    vital = (STATIC_DIR / "vital-fx.js").read_text(encoding="utf-8")

    # 1) 引擎表：全局名照票面（票 03 / 04 的文件名不在这张表里）。
    assert re.search(r"^const VITAL_SFX_ENGINES = \{$", sfx_ui, re.M), (
        "sfx-ui.js 里缺少 `const VITAL_SFX_ENGINES = {`"
    )
    assert 'HP_LOSS: { key: "SgsHpLossSfx", fx: "SgsHpLossFX" },' in sfx_ui, "失去体力的音效 / 画面模块名"
    assert 'HEAL: { key: "SgsHealSfx", fx: "SgsHealFX" },' in sfx_ui, "回复的音效 / 画面模块名"

    # 2) 四个调用点 + 池长读唯一的 cap 口（不另写一份 2）。
    lanes = _js_function(sfx_ui, "vitalSfxEnsureLanes")
    assert "damageSfxLanes[key]" in lanes, "复用伤害那张按模块分桶的声道池"
    assert "vitalFxCapFor(engine.family)" in lanes, "池的起始长度 = 该家族的 cap（唯一读口）"
    assert "engine.sfx.create(timeline)" in lanes, "没有模块就一条声道都不建"
    for name in ("vitalSfxStart", "vitalSfxTick", "vitalSfxStop", "vitalSfxStopAll"):
        assert re.search(rf"^function {name}\(", sfx_ui, re.M), f"sfx-ui.js 缺 {name}()"
        assert name in vital, f"vital-fx.js 要在四个点调 {name}（单向缝：它只接 play 对象）"
    # 3) 缺件静默：`vitalSfxEnsureModules` 先跳过没加载的模块，`damageSfxEnsureModules` 顺手调它。
    ensure = _js_function(sfx_ui, "vitalSfxEnsureModules")
    assert "if (!engine.sfx) continue;" in ensure, (
        "模块缺件必须**先跳过**再谈声道（本票两个模块都不存在，这条是今天唯一的分支）"
    )
    assert ensure.index("if (!engine.sfx) continue;") < ensure.index("vitalSfxEnsureLanes"), (
        "跳过要发生在建声道之前（不许先建池再跳过）"
    )
    modules = _js_function(sfx_ui, "damageSfxEnsureModules")
    assert "vitalSfxEnsureModules()" in modules, (
        "体力两个模块要在**同一个手势**里建（damageSfxEnsureModules 顺手调它）"
    )
    mute = _js_function(sfx_ui, "damageSfxMute")
    assert "vitalSfxMute" in mute, "开关要灌到体力那两路（与伤害声道同一次静音）"

    # 4) 单向缝：排播层不碰音频 API，也不读开关的内部状态。
    body = _strip_js_comments(vital)
    assert "AudioContext" not in body, "vital-fx.js 不碰音频 API（音效层的事）"
    assert "localStorage" not in body, "开关的记忆归 sfx-ui.js（排播层不认识 sgs.sfx）"


# ---------------------------------------------------------------------------
# vital-fx 票 03：失去体力家族（画面 `SgsHpLossFX` + 音效 `SgsHpLossSfx`，**无时停**）
#
# 与 damage-fx-natures 票 01 / 03 同样的三块：
# 1. **清单 / 静态契约**：两份新脚本进清单（画面紧跟 `fx-fire.js`、音效紧跟 `sfx-fire.js`），
#    都是严格模式普通脚本（`_VITAL_FX_GLOBALS` 那条用例已覆盖全局名 / 不发请求 / 不碰 DOM）；
# 2. **画面模块的形状与双时间轴**：`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` /
#    `TIMING_KEYS` / `MAX_TOTAL_MS` 与剑 / 雷 / 火同形；字段名由 `DEFAULT_TIMING` 生成；导出档
#    照素材页的 2.65 / 2.90 / 3.35 秒链；牌桌档把素材页的四个拍子（`spotAt` / 第一次 `detachAt` /
#    `numAt` / `duration`）按**锚点**压到 ini 的 `spot` / `break` / `num` / `total` 上（`warp`），
#    钳制 `spot ≤ break ≤ num ≤ total ≤ 2200` 在模块内部；
# 3. **音效车道适配器**：`create(timeline)` → `{start, stop, mute, tick}`（与 `SgsSfx` 同形），
#    cue 时刻从时间轴读，四档排程在假 Web Audio 上整条走一遍。
#
# **档位判据只有一处**（spec §档位）：`vital-fx.js:vitalFxVariantOf(amount)`。素材包的
# `SgsHpLossFX.tierFor()` 不许作为第二份判据活下来——画面模块只认排播层交给它的 `variant`。
# 行为（层出现 / 三档读数 / 飘字 / 摘层时刻 / 全程不冻 / 伤害不漏墨）归烟测 `U-VITAL-09*`。
# ---------------------------------------------------------------------------

_HP_LOSS_JS = STATIC_DIR / "fx-hp-loss.js"
_HP_LOSS_SFX_JS = STATIC_DIR / "sfx-hp-loss.js"

# `hp_loss_fx_<档>_<字段>`。**不带档位号**的 `hp_loss_fx_concurrency`（票 02 的并发表）不是
# 时长键，别混进这张对照表。
_HP_LOSS_TIMING_KEY = re.compile(r"^hp_loss_fx_\d+_")

_HP_LOSS_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 记录型 2D 上下文：`create()` / `draw()` 全走真代码，像素不参与断言。所有离屏画布的
 * `fillText` 收进**同一份**日志：飘字是烘在贴图上的（`bakeNumber` 用 fillText 烘、`draw()`
 * 只 drawImage），所以"飘字写真实点数"只能从这份日志读。 */
const texts = [];
function makeCtx() {
  const gradient = { addColorStop() {} };
  const target = { texts };
  return new Proxy(target, {
    get(obj, prop) {
      if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
      if (prop === "measureText") return () => ({ width: 10 });
      if (prop === "fillText") return (text) => { texts.push(String(text)); };
      if (prop in obj) return obj[prop];
      const fn = () => {};
      obj[prop] = fn;
      return fn;
    },
    set(obj, prop, value) { obj[prop] = value; return true; },
  });
}

function makeCanvas() {
  const ctx = makeCtx();
  return { width: 0, height: 0, getContext: () => ctx };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout,
  document: {
    getElementById: () => null,
    createElement: (tag) => (tag === "canvas" ? makeCanvas() : {
      style: {}, setAttribute() {}, appendChild() {},
    }),
  },
});
context.globalThis = context;
context.window = context;
/* 外层变量在 vm 的脚本里看不见：把文本日志挂到沙箱全局上（探针里叫 `texts`）。 */
context.texts = texts;

vm.runInContext(readFileSync(staticPath("fx-hp-loss.js"), "utf8"), context,
                { filename: "fx-hp-loss.js" });

const report = vm.runInContext(`(() => {
  const fx = SgsHpLossFX;
  const dst = { cx: 600, cy: 300, w: 240, h: 160 };
  const make = (opts) => fx.create(document.createElement("canvas"), opts);
  const game = (id, amount, extra) => make(Object.assign({
    variant: id, profile: "game", amount, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src: null, dst }, numberKeepOut: 70,
  }, extra || {}));
  const shapes = {};
  const drawn = {};
  for (const id of [1, 2, 3]) {
    const inst = game(id, id);
    shapes[id] = {
      keys: Object.keys(inst).sort(),
      duration: inst.duration,
      profile: inst.profile,
      timing: inst.timing,
      timeline: inst.timeline,
      metrics: inst.metrics,
      variant: inst.variant,
      amount: inst.amount,
      bare: inst.bare,
      width: inst.width,
      height: inst.height,
    };
    try {
      for (let step = 0; step <= 24; step += 1) inst.draw((inst.duration * step) / 24);
      drawn[id] = "ok";
    } catch (error) { drawn[id] = String(error && error.stack || error); }
  }
  /* 不传 stage（覆盖层量不到布局 / node 探针）：退参考舞台，不抛错。 */
  const fallback = make({
    variant: 3, profile: "game", amount: 3, bare: true, dpr: 1,
    view: { width: 1440, height: 810 },
  });
  const fallbackStage = fallback.stage;
  try {
    for (const t of [0, 0.4, 0.9, 1.5, 1.8]) fallback.draw(t);
    drawn.fallback = "ok";
  } catch (error) { drawn.fallback = String(error && error.stack || error); }
  /* 导出档：照素材页的 2.65 / 2.90 / 3.35 秒链（node 探针逐帧导静帧靠它）。 */
  const exported = {};
  for (const id of [1, 2, 3]) {
    const inst = make({ variant: id, profile: "export", amount: id + 1, dpr: 1 });
    exported[id] = { duration: inst.duration, timeline: inst.timeline, profile: inst.profile };
    try {
      for (let step = 0; step <= 24; step += 1) inst.draw((inst.duration * step) / 24);
      drawn["export" + id] = "ok";
    } catch (error) { drawn["export" + id] = String(error && error.stack || error); }
  }
  /* 真实点数：amount = 4 仍按 3 档演，飘字是 −4（不是档位号 3 / 也不是 1）。 */
  texts.length = 0;
  const four = game(3, 4);
  const fourTexts = texts.slice();
  four.draw(four.timeline.NUM + 0.02);
  function ordered(ms) {
    return ms.spot >= 0 && ms.spot <= ms.break && ms.break <= ms.num
      && ms.num <= ms.total && ms.total <= fx.MAX_TOTAL_MS;
  }
  const messy = (id) => ({
    ["hp_loss_fx_" + id + "_spot"]: 5000,
    ["hp_loss_fx_" + id + "_break"]: 5000,
    ["hp_loss_fx_" + id + "_num"]: 5000,
    ["hp_loss_fx_" + id + "_total"]: 9000,
  });
  return JSON.stringify({
    prefix: fx.TIMING_PREFIX,
    maxTotal: fx.MAX_TOTAL_MS,
    fields: fx.TIMING_FIELDS,
    keys: fx.TIMING_KEYS,
    defaults: fx.DEFAULT_TIMING,
    frozen: [Object.isFrozen(fx.TIMING_FIELDS), Object.isFrozen(fx.TIMING_KEYS)],
    surface: Object.keys(fx).sort(),
    hasTierFor: Object.prototype.hasOwnProperty.call(fx, "tierFor"),
    tiers: { 1: fx.TIERS[1].duration, 2: fx.TIERS[2].duration, 3: fx.TIERS[3].duration },
    shapes: shapes,
    exported: exported,
    fallback: {
      stage: fallbackStage,
      duration: fallback.duration,
      timeline: fallback.timeline,
    },
    four: {
      variant: four.variant,
      amount: four.amount,
      texts: fourTexts,
      numberText: four.metrics.numberText,
    },
    clamps: {
      total: fx.gameTiming(1, { hp_loss_fx_1_total: 9999 }).ms.total,
      spot: fx.gameTiming(1, { hp_loss_fx_1_total: 1000, hp_loss_fx_1_spot: 5000 }).ms.spot,
      breakBelowSpot: fx.gameTiming(1, { hp_loss_fx_1_break: 10 }).ms.break,
      numAboveTotal: fx.gameTiming(1, { hp_loss_fx_1_total: 900, hp_loss_fx_1_num: 5000 }).ms.num,
      junk: fx.gameTiming(2, { hp_loss_fx_2_total: "abc", hp_loss_fx_2_spot: -1 }).ms,
      missing: fx.gameTiming(1, { hp_loss_fx_1_total: 900 }).ms,
      three: fx.gameTiming(3).ms,
    },
    ordered: [1, 2, 3].map((id) => ordered(fx.gameTiming(id).ms)),
    orderedMessy: [1, 2, 3].map((id) => ordered(fx.gameTiming(id, messy(id)).ms)),
    warp: {
      1: fx.gameTiming(1).warp,
      2: fx.gameTiming(2).warp,
      3: fx.gameTiming(3).warp,
    },
    drawn: drawn,
  });
})()`, context, { filename: "hp_loss_probe.js" });
process.stdout.write(report);
"""


def _hp_loss_fx_probe() -> dict:
    """跑真 `fx-hp-loss.js`（node vm + 记录型 2D 上下文），拿回解算 / 实例 / 导出链的实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "hp_loss_probe.mjs"
        probe.write_text(_HP_LOSS_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"失去体力画面探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def hp_loss_fx_probe() -> dict:
    """一次探针跑完，形状 / 钳制 / 导出链几条用例共用。"""
    return _hp_loss_fx_probe()


def test_the_hp_loss_family_scripts_are_listed_next_to_their_fire_twins() -> None:
    """票 03 §4：`fx-hp-loss.js` 紧跟 `fx-fire.js`、`sfx-hp-loss.js` 紧跟 `sfx-fire.js`，
    两份都在 `sfx-ui.js` 之前（音效 UI 的声道池按名取它们的 `gameTiming`）。

    spec §硬约束把这条次序逐名列出来了（损伤组 → 体力组 → 音效组 → `sfx-ui.js` → `main.js`）。
    """
    srcs = _script_srcs()
    for name in ("fx-hp-loss.js", "sfx-hp-loss.js"):
        assert name in srcs, f"index.html 的脚本清单里必须有 {name}：{srcs}"
    assert srcs.index("fx-hp-loss.js") == srcs.index("fx-fire.js") + 1, (
        f"fx-hp-loss.js 必须紧跟 fx-fire.js（画面组按家族顺序）：{srcs}"
    )
    assert srcs.index("sfx-hp-loss.js") == srcs.index("sfx-fire.js") + 1, (
        f"sfx-hp-loss.js 必须紧跟 sfx-fire.js（音效组按家族顺序）：{srcs}"
    )
    assert srcs.index("fx-hp-loss.js") < srcs.index("sfx.js"), (
        "画面组整组排在音效组之前（总谱对：fx-core / fx-thunder / fx-fire / fx-hp-loss）"
    )
    assert srcs.index("sfx-hp-loss.js") < srcs.index("sfx-ui.js"), (
        "sfx-ui.js 的声道池读它的 gameTiming ⇒ 必须排在它之前"
    )
    assert srcs.index("fx-hp-loss.js") < srcs.index("sfx-hp-loss.js"), (
        "画面在音效之前（spec §硬约束的清单顺序）"
    )


def test_the_hp_loss_renderer_keeps_the_fire_renderer_shape(hp_loss_fx_probe: dict) -> None:
    """`SgsHpLossFX` 与 `SgsFireFX` / `SgsThunderFX` 同形：排播层不认第二种形状。

    - 导出面：`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_PREFIX` / `TIMING_FIELDS` /
      `TIMING_KEYS` / `MAX_TOTAL_MS`，字段名由 `DEFAULT_TIMING` 生成；
    - **没有 `tierFor`**（档位判据只有 `vital-fx.js:vitalFxVariantOf` 一处）；
    - `create()` 返回 `draw / duration / timeline / timing / metrics / stage`；
    - 牌桌档：`duration = total`（秒）、`SPOT < BREAK < IMPACT < NUM < DURATION`（牌脚凝墨 →
      断开 → 落地 → 飘字 → 摘层），`COUNT` = 该档的墨珠数；
    - 真实点数：`amount: 4` 按 3 档演，飘字是 `−4`；
    - 量不到座位矩形 ⇒ 退参考舞台，逐帧 draw 不抛错。
    """
    probe = hp_loss_fx_probe
    assert probe["prefix"] == "hp_loss_fx_"
    assert probe["maxTotal"] == 2200, "单档总时长上限 2200（失去体力不冻回放，压在 2s 级）"
    assert probe["fields"] == ["total", "spot", "break", "num"], (
        f"四个字段（都是**从开演算的绝对毫秒**，不是间隔）：{probe['fields']}"
    )
    assert probe["keys"] == list(probe["defaults"]), "TIMING_KEYS 必须就是 DEFAULT_TIMING 的键"
    assert probe["frozen"] == [True, True], "TIMING_FIELDS / TIMING_KEYS 是冻结数组"
    derived: list[str] = []
    for key in probe["defaults"]:
        field = key[len(probe["prefix"]):].split("_", 1)[1]
        if field not in derived:
            derived.append(field)
    assert list(probe["fields"]) == derived, (
        f"`TIMING_FIELDS` 必须由 `DEFAULT_TIMING` 的键生成：期望 {derived}，实际 {list(probe['fields'])}"
    )
    for name in (
        "create", "gameTiming", "DEFAULT_TIMING", "TIMING_PREFIX",
        "TIMING_FIELDS", "TIMING_KEYS", "MAX_TOTAL_MS",
    ):
        assert name in probe["surface"], f"SgsHpLossFX 缺少导出 {name}：{probe['surface']}"
    assert probe["hasTierFor"] is False, (
        "档位判据只有 `vitalFxVariantOf` 一处：模块不许再导出一份 tierFor（spec §档位）"
    )
    source = _strip_js_comments(_HP_LOSS_JS.read_text(encoding="utf-8"))
    assert "tierFor" not in source, "画面模块里不许残留 tierFor（素材包的第二份判据）"

    counts = {"1": 1, "2": 2, "3": 3}
    for variant in ("1", "2", "3"):
        shape = probe["shapes"][variant]
        for key in (
            "draw", "duration", "timeline", "timing", "metrics", "stage",
            "variant", "profile", "amount", "bare", "width", "height",
        ):
            assert key in shape["keys"], f"{variant} 档的实例缺少 {key}：{shape['keys']}"
        timing = shape["timing"]
        timeline = shape["timeline"]
        assert shape["profile"] == "game" and shape["bare"] is True
        assert shape["width"] == 1440 and shape["height"] == 810, "牌桌档按 view 建画布"
        assert timing["total"] <= probe["maxTotal"], (
            f"{variant} 档总时长必须 ≤ SgsHpLossFX.MAX_TOTAL_MS（{probe['maxTotal']}）"
        )
        assert shape["duration"] == pytest.approx(timing["total"] / 1000)
        assert timeline["DURATION"] == pytest.approx(shape["duration"])
        assert timeline["COUNT"] == counts[variant], "墨珠数来自三档表"
        assert timeline["SPOT"] == pytest.approx(timing["spot"] / 1000)
        assert timeline["BREAK"] == pytest.approx(timing["break"] / 1000)
        assert timeline["NUM"] == pytest.approx(timing["num"] / 1000)
        assert 0 < timeline["SPOT"] < timeline["BREAK"] < timeline["IMPACT"] < timeline["NUM"], (
            f"{variant} 档的拍子必须按「湿 → 断 → 坠 → 数」排：{timeline}"
        )
        assert timeline["IMPACT"] <= timeline["NUM"] < timeline["DURATION"]
        metrics = shape["metrics"]
        assert metrics["number"] > 0
        assert metrics["numberBox"]["height"] == pytest.approx(metrics["number"])
        assert metrics["number"] <= 0.35 * metrics["card"]["h"] + 0.05, (
            "字高不得超过牌高 35%（压住体力读数）"
        )
        assert metrics["numberBox"]["top"] >= metrics["keepOut"] + 0.02 * metrics["card"]["h"] - 0.05, (
            "飘字包围盒的顶边不得压到体力条（留 2% 牌高余量）"
        )
        assert 0 < metrics["inkAlpha"] < 1, (
            "bare 下墨是实色（透明覆盖层上的 multiply）：必须有一个 < 1 的起始透明度"
            f"（最终值以实机为准）：{metrics['inkAlpha']}"
        )
        assert probe["drawn"][variant] == "ok", f"{variant} 档逐帧绘制抛错：{probe['drawn'][variant]}"

    four = probe["four"]
    assert four["variant"] == 3, "amount ≥ 3 按 3 档演"
    assert four["amount"] == 4, "飘字数字来自服务端 amount，不是档位号"
    assert four["numberText"] in ("-4", "\u22124"), (
        f"飘字必须是真实点数（amount = 4 ⇒ −4）：{four['numberText']!r}"
    )
    assert "4" in four["texts"], (
        f"字身要用 fillText 画出来（负号是另外一笔短横）：{four['texts']}"
    )
    assert "3" not in four["texts"], (
        f"不许把档位号当点数写（amount = 4 时写 -3 是错的）：{four['texts']}"
    )

    fallback = probe["fallback"]
    assert fallback["stage"]["dst"]["w"] > 0 and fallback["stage"]["dst"]["h"] > 0
    assert probe["drawn"]["fallback"] == "ok", f"退参考舞台那一分支绘制抛错：{probe['drawn']['fallback']}"


def test_the_hp_loss_export_chain_keeps_the_material_package_beats(hp_loss_fx_probe: dict) -> None:
    """导出档照素材页的 2.65 / 2.90 / 3.35 秒链（`numAt` 不变）；牌桌档只把**拍子**压到 ini 上。

    「比例不变」的判据是 `warp` 的锚点：素材页的 `spotAt` / 第一次 `detachAt` / `numAt` /
    `duration` 各自对到 ini 的 `spot` / `break` / `num` / `total` 上，**段内线性**——墨珠
    「湿 → 挂 → 断 → 坠 → 洇 → 数」的相对节奏因此跟着一起压，不是逐拍各压一个系数。
    """
    probe = hp_loss_fx_probe
    assert probe["tiers"] == {"1": 2.65, "2": 2.90, "3": 3.35}, (
        f"导出档三档时长照素材页：{probe['tiers']}"
    )
    expected = {
        "1": {"duration": 2.65, "SPOT": 0.06, "BREAK": 0.60, "NUM": 0.86, "COUNT": 1},
        "2": {"duration": 2.90, "SPOT": 0.05, "BREAK": 0.56, "NUM": 0.92, "COUNT": 2},
        "3": {"duration": 3.35, "SPOT": 0.04, "BREAK": 0.52, "NUM": 0.90, "COUNT": 3},
    }
    for variant, want in expected.items():
        export = probe["exported"][variant]
        assert export["profile"] == "export"
        assert export["duration"] == pytest.approx(want["duration"])
        timeline = export["timeline"]
        assert timeline["DURATION"] == pytest.approx(want["duration"])
        assert timeline["SPOT"] == pytest.approx(want["SPOT"])
        assert timeline["BREAK"] == pytest.approx(want["BREAK"])
        assert timeline["NUM"] == pytest.approx(want["NUM"]), "导出档的 numAt 不变"
        assert timeline["COUNT"] == want["COUNT"]
        assert timeline["BREAK"] < timeline["IMPACT"] < timeline["NUM"] < timeline["DURATION"]
        assert probe["drawn"]["export" + variant] == "ok", (
            f"导出档 {variant} 逐帧绘制抛错：{probe['drawn']['export' + variant]}"
        )

    # 牌桌档的锚点：素材页秒 → 牌桌秒（段内线性，端点精确落在 ini 的毫秒上）。
    anchors = {"1": (0.06, 0.60, 0.86, 2.65), "2": (0.05, 0.56, 0.92, 2.90), "3": (0.04, 0.52, 0.90, 3.35)}
    for variant in ("1", "2", "3"):
        ms = probe["shapes"][variant]["timing"]
        pairs = probe["warp"][variant]
        assert pairs[0] == {"e": 0, "g": 0}, f"{variant} 档锚点从 (0, 0) 开始：{pairs}"
        spot_at, detach_at, num_at, duration = anchors[variant]
        want = [
            {"e": spot_at, "g": pytest.approx(ms["spot"] / 1000)},
            {"e": detach_at, "g": pytest.approx(ms["break"] / 1000)},
            {"e": num_at, "g": pytest.approx(ms["num"] / 1000)},
            {"e": duration, "g": pytest.approx(ms["total"] / 1000)},
        ]
        assert len(pairs) == len(want) + 1, f"{variant} 档锚点对：{pairs}"
        for got, expected_pair in zip(pairs[1:], want):
            assert got["e"] == pytest.approx(expected_pair["e"]), (
                f"{variant} 档的素材页端点必须逐拍对上：{pairs}"
            )
            assert got["g"] == expected_pair["g"], f"{variant} 档的牌桌端点：{pairs}"


def test_the_hp_loss_timing_table_clamps_inside_the_module(hp_loss_fx_probe: dict) -> None:
    """缺键 / 非法值退 `DEFAULT_TIMING`；钳制在**模块内部**：`spot ≤ break ≤ num ≤ total ≤ 2200`。

    三档缺省 = spec §游戏档缺省时长（绝对毫秒，不是间隔）：1 = 1200 / 80 / 320 / 560，
    2 = 1500 / 80 / 360 / 640，3 = 1800 / 80 / 380 / 720。
    """
    probe = hp_loss_fx_probe
    assert probe["clamps"]["three"] == {"total": 1800, "spot": 80, "break": 380, "num": 720}, (
        f"3 档缺省按 spec：{probe['clamps']['three']}"
    )
    assert probe["ordered"] == [True, True, True], "三档缺省都在钳制范围内"
    assert probe["orderedMessy"] == [True, True, True], (
        "四个字段全给非法大数时仍须守住 spot ≤ break ≤ num ≤ total ≤ 2200"
    )
    clamps = probe["clamps"]
    assert clamps["total"] == 2200, "total 超出 MAX_TOTAL_MS 即钳到 2200"
    assert clamps["spot"] == 1000, "spot ≤ total"
    assert clamps["breakBelowSpot"] == 80, "break 小于 spot 时被抬到 spot（不是退默认）"
    assert clamps["numAboveTotal"] == 900, "num ≤ total"
    assert clamps["junk"] == {"total": 1500, "spot": 80, "break": 360, "num": 640}, (
        f"非法值（非数字 / 负数）退回内置默认：{clamps['junk']}"
    )
    assert clamps["missing"] == {"total": 900, "spot": 80, "break": 320, "num": 560}, (
        f"只改 total，其余退回内置默认：{clamps['missing']}"
    )
    # 缺省值本身是 spec 的压缩表（改 ini 等于改用户可见的节奏；换掉缺省先改 spec）。
    defaults = probe["defaults"]
    assert [defaults[f"hp_loss_fx_{v}_total"] for v in (1, 2, 3)] == [1200, 1500, 1800]
    assert [defaults[f"hp_loss_fx_{v}_spot"] for v in (1, 2, 3)] == [80, 80, 80]
    assert [defaults[f"hp_loss_fx_{v}_break"] for v in (1, 2, 3)] == [320, 360, 380]
    assert [defaults[f"hp_loss_fx_{v}_num"] for v in (1, 2, 3)] == [560, 640, 720]


def test_anim_ini_lists_the_hp_loss_durations_per_variant(hp_loss_fx_probe: dict) -> None:
    """`anim.ini` 的 `hp_loss_fx_<档>_<字段>` 键块与 `SgsHpLossFX.DEFAULT_TIMING` 逐键同值。

    键表**不在测试里写第二份**：`SgsHpLossFX.TIMING_KEYS` 是唯一真源，这里只与磁盘上的
    `anim.ini` 对表（同剑光 / 雷电 / 火焰 / 铁索 / 阵亡的姿态）。
    """
    entries = {
        key: value for key, value in _ini_entries().items()
        if _HP_LOSS_TIMING_KEY.match(key)
    }
    expected = set(hp_loss_fx_probe["keys"])
    assert set(entries) == expected, (
        f"失去体力的时长键必须与 fx-hp-loss 的 DEFAULT_TIMING 一致："
        f"缺 {sorted(expected - set(entries))}；多 {sorted(set(entries) - expected)}"
    )
    values = {key: float(value) for key, value in entries.items()}
    max_total = hp_loss_fx_probe["maxTotal"]
    for variant in (1, 2, 3):
        total = values[f"hp_loss_fx_{variant}_total"]
        spot = values[f"hp_loss_fx_{variant}_spot"]
        break_at = values[f"hp_loss_fx_{variant}_break"]
        num = values[f"hp_loss_fx_{variant}_num"]
        assert 0 < spot < break_at < num < total <= max_total, (
            f"{variant} 档的四个绝对毫秒必须递增且 total ≤ {max_total}："
            f"spot={spot} / break={break_at} / num={num} / total={total}"
        )
    totals = [values[f"hp_loss_fx_{variant}_total"] for variant in (1, 2, 3)]
    # 2026-11-12 用户裁定（表现层白名单 A）：三档总时长可自由调，只验"档位越高，总时长不得更短"。
    assert totals == sorted(totals), f"档位越高，总时长不得更短：{totals}"
    ini_text = _ANIM_INI.read_text(encoding="utf-8")
    assert "体力演出 · 失去体力" in ini_text, "键块要有自己的标题（用户改得动）"
    # 2026-11-12 用户裁定（表现层白名单 A）：失去体力的时长数值由用户自由调（内置默认只作缺键兜底），不比对。


def test_the_hp_loss_module_never_freezes_playback_and_has_no_screen_flash() -> None:
    """失去体力**永不冻回放**（用户口径），也没有整屏闪——两者都是"这一层不该有的东西"。

    - 不登记 `registerPlaybackHold`（时停真源是家族表的 `holdsAt: Infinity`）；
    - 不碰 `.fx-flash` / `#table-shell` / 任何 CSS `filter`（素材页也没有）；
    - `bare` 下的墨用**一个 < 1 的起始透明度**（`BARE_INK_ALPHA`）：透明覆盖层上的
      `multiply` 只对画布内已画的东西生效，墨会变实色——**最终色值以实机为准**，
      票面不预设数字，所以这里只钉"有一个可调的单一常量、注释写明了要实机校"。
    """
    source = _strip_js_comments(_HP_LOSS_JS.read_text(encoding="utf-8"))
    assert "registerPlaybackHold" not in source, "失去体力永不冻回放：不登记暂停判据"
    assert "fx-flash" not in source, "不能碰整屏闪的着色子层"
    assert "table-shell" not in source, "不碰表壳（也就不会有 filter / containing block）"
    assert not re.search(r"\.style\.filter\b", source), "不许给任何节点挂 CSS filter"
    match = re.search(r"var BARE_INK_ALPHA = ([0-9.]+);", source)
    assert match is not None, "bare 下的墨色必须是一个**命名常量**（可调、可实机校）"
    assert 0 < float(match.group(1)) < 1, (
        f"BARE_INK_ALPHA 必须在 (0, 1) 之间（1 = 不透明的实色墨）：{match.group(1)}"
    )
    assert "实机" in _HP_LOSS_JS.read_text(encoding="utf-8"), (
        "注释里要写明最终色值以实机为准（票面 §1 的 bare 口径）"
    )


_HP_LOSS_SFX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 假 Web Audio：node 没有 AudioContext / OfflineAudioContext，而排程代码必须整条走一遍。
 * 每个节点只有 connect / start / stop 与参数 setter；`start(when)` 的**时刻**记下来——
 * "cue 从时间轴读"就靠它判（不是在音效模块里再写死一份秒数）。
 * 两个入口各用一张图：实时车道（`start` / `tick`）与离线渲染（`renderOffline`，`exact` 模式
 * 会给出精确的 `when`）。 */
function makeParam() {
  const p = {
    value: 0,
    setValueAtTime(v) { p.value = v; return p; },
    exponentialRampToValueAtTime(v) { p.value = v; return p; },
    linearRampToValueAtTime(v) { p.value = v; return p; },
    setTargetAtTime(v) { p.value = v; return p; },
  };
  return p;
}

function makeNode(kind, graph) {
  const node = {
    kind,
    connect() { return node; },
    disconnect() {},
    start(when) {
      graph.started += 1;
      if (typeof when === "number" && isFinite(when)) graph.whens.push(when);
    },
    stop() {},
  };
  if (kind === "gain") node.gain = makeParam();
  if (kind === "oscillator") { node.frequency = makeParam(); node.type = "sine"; }
  if (kind === "bufferSource") { node.buffer = null; node.loop = false; }
  if (kind === "filter") { node.frequency = makeParam(); node.Q = makeParam(); node.type = "lowpass"; }
  if (kind === "compressor") {
    node.threshold = makeParam(); node.knee = makeParam(); node.ratio = makeParam();
    node.attack = makeParam(); node.release = makeParam();
  }
  return node;
}

function makeGraph() {
  const graph = { nodes: 0, started: 0, whens: [] };
  const ctx = {
    sampleRate: 44100,
    currentTime: 0,
    state: "running",
    destination: { connect() {} },
    resume() { return Promise.resolve(); },
    createGain() { graph.nodes += 1; return makeNode("gain", graph); },
    createOscillator() { graph.nodes += 1; return makeNode("oscillator", graph); },
    createBufferSource() { graph.nodes += 1; return makeNode("bufferSource", graph); },
    createBiquadFilter() { graph.nodes += 1; return makeNode("filter", graph); },
    createDynamicsCompressor() { graph.nodes += 1; return makeNode("compressor", graph); },
    createBuffer(channels, length) {
      const data = new Float32Array(Math.max(1, length));
      return {
        numberOfChannels: channels, length: data.length, sampleRate: 44100,
        getChannelData: () => data,
      };
    },
  };
  return { ctx, graph };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout, Math, Array, Float32Array, Object, JSON, Promise,
  document: { createElement: () => ({ width: 0, height: 0, getContext: () => null }) },
});
context.globalThis = context;
context.window = context;
/* 假图的构造器在外面写，但要在沙箱里调（vm 的脚本看不到外层变量）。 */
context.makeGraph = makeGraph;
vm.runInContext(readFileSync(staticPath("fx-hp-loss.js"), "utf8"), context, { filename: "fx-hp-loss.js" });
vm.runInContext(readFileSync(staticPath("sfx-hp-loss.js"), "utf8"), context, { filename: "sfx-hp-loss.js" });

const report = await vm.runInContext(`(async () => {
  const fx = window.SgsHpLossFX;
  const sfx = window.SgsHpLossSfx;

  /* 离线渲染的假图：start(when) 记的就是时间轴上的绝对秒数（exact 模式）。 */
  let offline = null;
  window.OfflineAudioContext = function OfflineAudioContext() {
    const made = makeGraph();
    made.ctx.startRendering = () => Promise.resolve({
      numberOfChannels: 2,
      length: 128,
      sampleRate: 44100,
      /* 填一个常数：renderOffline 的电平统计要跑通（"有波形、未削波"这一层由真
       * OfflineAudioContext 在浏览器里证；垫片只证**链路**与窗口口径）。 */
      getChannelData: () => new Float32Array(128).fill(0.1),
    });
    offline = made.graph;
    return made.ctx;
  };

  /* 实时车道：假 AudioContext + 逐帧 tick（抓排程代码里的拼写 / 参数错误）。 */
  const live = makeGraph();
  window.AudioContext = function AudioContext() { return live.ctx; };

  const out = {};
  for (const id of [1, 2, 3]) {
    const clock = fx.gameTiming(id);
    const timeline = Object.assign({}, clock.timeline);
    const lane = sfx.create(timeline);
    let error = null;
    let started = false;
    const before = { nodes: live.graph.nodes, sources: live.graph.started };
    try {
      started = lane.start();
      const frames = 24;
      for (let step = 1; step <= frames; step += 1) {
        lane.tick((clock.timeline.DURATION * step) / frames, { dmg: id });
      }
      lane.mute(true);
      lane.mute(false);
      lane.stop();
    } catch (e) { error = String(e && e.stack || e); }

    /* 离线：同一份时间轴，exact 模式给出精确 cue 时刻。 */
    let offlineError = null;
    let levels = null;
    try {
      levels = await sfx.renderOffline(id, timeline, clock.timeline.DURATION + 0.3);
    } catch (e) { offlineError = String(e && e.stack || e); }

    out[id] = {
      started, error,
      nodes: live.graph.nodes - before.nodes,
      sources: live.graph.started - before.sources,
      offlineError,
      offlinePeak: levels ? levels.total.peak : null,
      whens: (offline ? offline.whens.slice().sort((a, b) => a - b) : []),
      timeline: {
        spot: clock.timeline.SPOT,
        break: clock.timeline.BREAK,
        impact: clock.timeline.IMPACT,
        num: clock.timeline.NUM,
        duration: clock.timeline.DURATION,
        count: clock.timeline.COUNT,
      },
    };
    offline = null;
  }
  return JSON.stringify({
    surface: Object.keys(sfx).sort(),
    tiers: out,
  });
})()`, context, { filename: "hp_loss_sfx_probe.js" });
process.stdout.write(report);
"""


def test_the_hp_loss_sfx_lane_schedules_every_tier_without_a_real_audio_context() -> None:
    """`SgsHpLossSfx` 是**车道适配器**（`create(timeline)` → `{start, stop, mute, tick}`）：
    三档都能建图、按时间轴排完、收声，且 cue 时刻**跟着时间轴走**。

    烟测里没有 `AudioContext`（垫片故意不建），所以这条补上**真模块**这一侧：真
    `create` / `start` / `tick` / `stop` 在假图（记录型 `AudioContext`）上跑一遍，抓音色函数里
    的拼写 / 参数错误。声音本身（听感）仍只能在浏览器里听——`renderOffline` 接进
    `?audiotest=1` 不在本票（见 spec §已知缺口 5）。
    """
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "hp_loss_sfx_probe.mjs"
        probe.write_text(_HP_LOSS_SFX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"失去体力音效探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    probe = json.loads(result.stdout)
    for name in ("create", "renderOffline"):
        assert name in probe["surface"], f"SgsHpLossSfx 缺少 {name}：{probe['surface']}"
    for variant in ("1", "2", "3"):
        tier = probe["tiers"][variant]
        assert tier["error"] is None, f"{variant} 档排程抛错：{tier['error']}"
        assert tier["started"] is True, f"{variant} 档 start() 建出了共享图"
        assert tier["nodes"] > 0 and tier["sources"] > 0, f"{variant} 档一个音源都没排出来"
        assert tier["offlineError"] is None, f"{variant} 档离线排程抛错：{tier['offlineError']}"
        assert tier["offlinePeak"] and tier["offlinePeak"] > 0, (
            f"{variant} 档离线渲染一个采样都没有（峰值 {tier['offlinePeak']}）"
        )
        timeline = tier["timeline"]
        whens = tier["whens"]
        assert whens, f"{variant} 档没有任何 start(when) 时刻"
        assert whens[0] == pytest.approx(timeline["spot"], abs=0.02), (
            f"{variant} 档的第一声是纸吸水（在时间轴的 SPOT）：{whens[:3]}"
        )
        assert any(
            timeline["impact"] - 0.02 <= when <= timeline["impact"] + 0.04 for when in whens
        ), f"{variant} 档缺少落地那一声（IMPACT = {timeline['impact']}）：{whens}"
        assert any(
            timeline["num"] - 0.02 <= when <= timeline["num"] + 0.02 for when in whens
        ), f"{variant} 档缺少飘字那一声（NUM = {timeline['num']}）：{whens}"
        assert max(whens) <= timeline["duration"] + 0.05, (
            f"{variant} 档不许排到摘层之后（DURATION = {timeline['duration']}）：{max(whens)}"
        )
    assert probe["tiers"]["3"]["sources"] > probe["tiers"]["1"]["sources"], (
        "3 档（三颗墨珠 + 墨气）排出的音源必须多于 1 档（一颗）："
        f"{probe['tiers']['3']['sources']} vs {probe['tiers']['1']['sources']}"
    )


# ---------------------------------------------------------------------------
# vital-fx 票 04：回复体力家族（画面 `SgsHealFX` + 音效 `SgsHealSfx`，**3+ 档时停**）
#
# 与票 03 同样的三块（画面模块与音效模块是同两个形状，只换素材与字段）：
# 1. **清单 / 静态契约**：两份新脚本进清单（画面紧跟 `fx-hp-loss.js`、音效紧跟
#    `sfx-hp-loss.js`），都是严格模式普通脚本（`_VITAL_FX_GLOBALS` 那条用例覆盖全局名 /
#    不发请求 / 不碰 DOM）；
# 2. **画面模块的形状与双时间轴**：`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_FIELDS` /
#    `TIMING_KEYS` / `MAX_TOTAL_MS` 与雷 / 火 / 失去体力同形；字段名由 `DEFAULT_TIMING` 生成；
#    导出档照素材页的 3.20 / 3.55 / 4.45 秒链；牌桌档把素材页的拍子按**锚点**压到 ini 的
#    `total` / `gather` / `hold` / `burst` / `num` 上（`warp`），钳制
#    `gather + hold ≤ burst ≤ num ≤ total ≤ 4500` 在模块内部；
# 3. **音效车道适配器**：`create(timeline)` → `{start, stop, mute, tick}`（与 `SgsSfx` 同形），
#    cue 时刻从时间轴读，三档排程在假 Web Audio 上整条走一遍。
#
# **只 3+ 档有 `gather` / `hold` / `burst`**（与 `fx-thunder.js` 的 `strobe` / `flash` 同姿态：
# 1 / 2 档不硬造这三个键），`TIMING_FIELDS` 由 `DEFAULT_TIMING` 的键生成、没有第二处名单。
# **档位判据只有一处**（spec §档位）：`vital-fx.js:vitalFxVariantOf(amount)`——画面模块只认
# 排播层交给它的 `variant`，素材包的 `tierFor()` 不许作为第二份判据活下来。
# 行为（层出现 / 三档读数 / 飘字 / 摘层时刻 / **3+ 档时停** / 兜底绿闪）归烟测 `U-VITAL-1x`；
# 时停的真源是家族表的 `holdsAt: 3`（票 02 的用例已逐档钉死），本块只钉"模块自己不登记暂停"。
# ---------------------------------------------------------------------------

_HEAL_JS = STATIC_DIR / "fx-heal.js"
_HEAL_SFX_JS = STATIC_DIR / "sfx-heal.js"

# `heal_fx_<档>_<字段>`。**不带档位号**的 `heal_fx_concurrency`（票 02 的并发表）不是时长键，
# 别混进这张对照表。
_HEAL_TIMING_KEY = re.compile(r"^heal_fx_\d+_")

_HEAL_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 记录型 2D 上下文（与票 03 的探针同一张垫片）：`create()` / `draw()` 全走真代码，像素不参与
 * 断言。所有离屏画布的 `fillText` 收进**同一份**日志：飘字是烘在贴图上的（`bakeNumber` 用
 * fillText 烘、`draw()` 只 drawImage），所以"飘字写真实点数"只能从这份日志读。 */
const texts = [];
function makeCtx() {
  const gradient = { addColorStop() {} };
  const target = { texts };
  return new Proxy(target, {
    get(obj, prop) {
      if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => gradient;
      if (prop === "measureText") return () => ({ width: 10 });
      if (prop === "fillText") return (text) => { texts.push(String(text)); };
      if (prop in obj) return obj[prop];
      const fn = () => {};
      obj[prop] = fn;
      return fn;
    },
    set(obj, prop, value) { obj[prop] = value; return true; },
  });
}

function makeCanvas() {
  const ctx = makeCtx();
  return { width: 0, height: 0, getContext: () => ctx };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout,
  document: {
    getElementById: () => null,
    createElement: (tag) => (tag === "canvas" ? makeCanvas() : {
      style: {}, setAttribute() {}, appendChild() {},
    }),
  },
});
context.globalThis = context;
context.window = context;
context.texts = texts;

vm.runInContext(readFileSync(staticPath("fx-heal.js"), "utf8"), context,
                { filename: "fx-heal.js" });

const report = vm.runInContext(`(() => {
  const fx = SgsHealFX;
  const dst = { cx: 600, cy: 300, w: 240, h: 160 };
  const make = (opts) => fx.create(document.createElement("canvas"), opts);
  const game = (id, amount, extra) => make(Object.assign({
    variant: id, profile: "game", amount, bare: true, dpr: 1,
    view: { width: 1440, height: 810 }, stage: { src: null, dst }, numberKeepOut: 70,
  }, extra || {}));
  const shapes = {};
  const drawn = {};
  for (const id of [1, 2, 3]) {
    const inst = game(id, id);
    shapes[id] = {
      keys: Object.keys(inst).sort(),
      duration: inst.duration,
      profile: inst.profile,
      timing: inst.timing,
      timeline: inst.timeline,
      metrics: inst.metrics,
      variant: inst.variant,
      amount: inst.amount,
      bare: inst.bare,
      width: inst.width,
      height: inst.height,
    };
    try {
      for (let step = 0; step <= 24; step += 1) inst.draw((inst.duration * step) / 24);
      drawn[id] = "ok";
    } catch (error) { drawn[id] = String(error && error.stack || error); }
  }
  /* 不传 stage（覆盖层量不到布局 / node 探针 / 导出档）：退参考舞台，不抛错。 */
  const fallback = make({
    variant: 3, profile: "game", amount: 3, bare: true, dpr: 1,
    view: { width: 1440, height: 810 },
  });
  try {
    for (const t of [0, 0.4, 0.9, 1.5, 1.8]) fallback.draw(t);
    drawn.fallback = "ok";
  } catch (error) { drawn.fallback = String(error && error.stack || error); }
  /* 导出档：照素材页的 3.20 / 3.55 / 4.45 秒链（node 探针逐帧导静帧靠它）。 */
  const exported = {};
  for (const id of [1, 2, 3]) {
    const inst = make({ variant: id, profile: "export", amount: id + 1, dpr: 1 });
    exported[id] = { duration: inst.duration, timeline: inst.timeline, profile: inst.profile };
    try {
      for (let step = 0; step <= 24; step += 1) inst.draw((inst.duration * step) / 24);
      drawn["export" + id] = "ok";
    } catch (error) { drawn["export" + id] = String(error && error.stack || error); }
  }
  /* 真实点数：amount = 4 仍按 3 档演，飘字是 +4（不是档位号 3 / 也不是 1）。 */
  texts.length = 0;
  const four = game(3, 4);
  const fourTexts = texts.slice();
  four.draw(four.timeline.NUM + 0.02);
  const fourDrawnTexts = texts.slice();
  function ordered(ms) {
    if (!(ms.total >= 0 && ms.total <= fx.MAX_TOTAL_MS)) return false;
    if (!(ms.num >= 0 && ms.num <= ms.total)) return false;
    if (ms.gather === undefined) return true;
    return ms.gather >= 0 && ms.gather + ms.hold <= ms.burst && ms.burst <= ms.num;
  }
  function messy(id) {
    const out = {};
    out["heal_fx_" + id + "_total"] = 9000;
    out["heal_fx_" + id + "_num"] = 5000;
    if (id === 3) {
      out["heal_fx_3_gather"] = 5000;
      out["heal_fx_3_hold"] = 5000;
      out["heal_fx_3_burst"] = 5000;
    }
    return out;
  }
  const clamps = {
    total: fx.gameTiming(1, { heal_fx_1_total: 9999 }).ms.total,
    numAboveTotal: fx.gameTiming(1, { heal_fx_1_total: 900, heal_fx_1_num: 5000 }).ms.num,
    junk: fx.gameTiming(2, { heal_fx_2_total: "abc", heal_fx_2_num: -1 }).ms,
    missing: fx.gameTiming(1, { heal_fx_1_total: 900 }).ms,
    three: fx.gameTiming(3).ms,
    one: fx.gameTiming(1).ms,
    two: fx.gameTiming(2).ms,
    oneKeys: Object.keys(fx.gameTiming(1).ms),
    twoKeys: Object.keys(fx.gameTiming(2).ms),
    threeKeys: Object.keys(fx.gameTiming(3).ms),
    gatherOverTotal: fx.gameTiming(3, { heal_fx_3_total: 1000, heal_fx_3_gather: 5000 }).ms,
    holdOverTotal: fx.gameTiming(3, { heal_fx_3_gather: 600, heal_fx_3_hold: 5000 }).ms,
    burstBelow: fx.gameTiming(3, {
      heal_fx_3_total: 2000, heal_fx_3_gather: 500, heal_fx_3_hold: 100, heal_fx_3_burst: 10,
    }).ms,
    numBelowBurst: fx.gameTiming(3, { heal_fx_3_burst: 900, heal_fx_3_num: 100 }).ms,
    zero: fx.gameTiming(3, { heal_fx_3_total: 0 }).timeline,
  };
  return JSON.stringify({
    prefix: fx.TIMING_PREFIX,
    maxTotal: fx.MAX_TOTAL_MS,
    fields: fx.TIMING_FIELDS,
    keys: fx.TIMING_KEYS,
    defaults: fx.DEFAULT_TIMING,
    frozen: [Object.isFrozen(fx.TIMING_FIELDS), Object.isFrozen(fx.TIMING_KEYS)],
    surface: Object.keys(fx).sort(),
    hasTierFor: Object.prototype.hasOwnProperty.call(fx, "tierFor"),
    hasVariantOf: Object.prototype.hasOwnProperty.call(fx, "variantOf"),
    tiers: { 1: fx.TIERS[1].duration, 2: fx.TIERS[2].duration, 3: fx.TIERS[3].duration },
    shapes: shapes,
    exported: exported,
    fallback: {
      stage: fallback.stage,
      duration: fallback.duration,
      timeline: fallback.timeline,
    },
    four: {
      variant: four.variant,
      amount: four.amount,
      texts: fourTexts,
      drawnTexts: fourDrawnTexts,
      numberText: four.metrics.numberText,
    },
    clamps: clamps,
    ordered: [1, 2, 3].map((id) => ordered(fx.gameTiming(id).ms)),
    orderedMessy: [1, 2, 3].map((id) => ordered(fx.gameTiming(id, messy(id)).ms)),
    warp: {
      1: fx.gameTiming(1).warp,
      2: fx.gameTiming(2).warp,
      3: fx.gameTiming(3).warp,
    },
    drawn: drawn,
  });
})()`, context, { filename: "heal_probe.js" });
process.stdout.write(report);
"""


def _heal_fx_probe() -> dict:
    """跑真 `fx-heal.js`（node vm + 记录型 2D 上下文），拿回解算 / 实例 / 导出链的实测结果。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "heal_probe.mjs"
        probe.write_text(_HEAL_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"回复体力画面探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def heal_fx_probe() -> dict:
    """一次探针跑完，形状 / 钳制 / 导出链几条用例共用。"""
    return _heal_fx_probe()


def test_the_heal_family_scripts_are_listed_next_to_their_hp_loss_twins() -> None:
    """票 04 §3：`fx-heal.js` 紧跟 `fx-hp-loss.js`、`sfx-heal.js` 紧跟 `sfx-hp-loss.js`。

    spec §硬约束把这条次序逐名列出来了（`fx-fire` → `fx-hp-loss` → `fx-heal` → 音效组 →
    `sfx-ui.js` → `main.js`）。"跟着失去体力那一份"而不是"跟着火那一份"：两个体力家族是
    **并列**的两份，画面 / 音效各自按家族顺序排，票 03 的
    `srcs.index("fx-hp-loss.js") == srcs.index("fx-fire.js") + 1` 因此仍然成立。
    """
    srcs = _script_srcs()
    for name in ("fx-heal.js", "sfx-heal.js"):
        assert name in srcs, f"index.html 的脚本清单里必须有 {name}：{srcs}"
    assert srcs.index("fx-heal.js") == srcs.index("fx-hp-loss.js") + 1, (
        f"fx-heal.js 必须紧跟 fx-hp-loss.js（画面组按家族顺序）：{srcs}"
    )
    assert srcs.index("sfx-heal.js") == srcs.index("sfx-hp-loss.js") + 1, (
        f"sfx-heal.js 必须紧跟 sfx-hp-loss.js（音效组按家族顺序）：{srcs}"
    )
    assert srcs.index("fx-fire.js") < srcs.index("fx-hp-loss.js") < srcs.index("fx-heal.js"), (
        f"spec §硬约束的画面顺序：fx-fire → fx-hp-loss → fx-heal：{srcs}"
    )
    assert srcs.index("fx-heal.js") < srcs.index("sfx.js"), (
        "画面组整组排在音效组之前（总谱对：fx-core / fx-thunder / fx-fire / fx-hp-loss / fx-heal）"
    )
    assert srcs.index("sfx-heal.js") < srcs.index("sfx-ui.js"), (
        "sfx-ui.js 的声道池读它的 gameTiming ⇒ 必须排在它之前"
    )
    assert srcs.index("fx-heal.js") < srcs.index("sfx-heal.js"), (
        "画面在音效之前（spec §硬约束的清单顺序）"
    )


def test_the_heal_renderer_keeps_the_hp_loss_renderer_shape(heal_fx_probe: dict) -> None:
    """`SgsHealFX` 与 `SgsHpLossFX` / `SgsFireFX` 同形：排播层不认第二种形状。

    - 导出面：`create` / `gameTiming` / `DEFAULT_TIMING` / `TIMING_PREFIX` / `TIMING_FIELDS` /
      `TIMING_KEYS` / `MAX_TOTAL_MS`，字段名由 `DEFAULT_TIMING` 生成（唯一真源）；
    - **没有 `tierFor` / `variantOf`**（档位判据只有 `vital-fx.js:vitalFxVariantOf` 一处）；
    - `create()` 返回 `draw / duration / timeline / timing / metrics / stage`；
    - 牌桌档：`duration = total`（秒）；`total / num` 全档都有，`gather / hold / burst`
      **只有 3 档**（1 / 2 档不硬造这三个键）；
    - 真实点数：`amount: 4` 按 3 档演，飘字是 `+4`；
    - 量不到座位矩形 ⇒ 退参考舞台，逐帧 draw 不抛错。
    """
    probe = heal_fx_probe
    assert probe["prefix"] == "heal_fx_"
    assert probe["maxTotal"] == 4500, "单档总时长上限 4500（3+ 档是时停窗口，4.5s 是它的窗口）"
    assert probe["fields"] == ["total", "num", "gather", "hold", "burst"], (
        f"字段名由 DEFAULT_TIMING 的键生成（`total / num` 全档、`gather / hold / burst` 只 3 档）："
        f"{probe['fields']}"
    )
    assert probe["keys"] == list(probe["defaults"]), "TIMING_KEYS 必须就是 DEFAULT_TIMING 的键"
    assert probe["frozen"] == [True, True], "TIMING_FIELDS / TIMING_KEYS 是冻结数组"
    derived: list[str] = []
    for key in probe["defaults"]:
        field = key[len(probe["prefix"]):].split("_", 1)[1]
        if field not in derived:
            derived.append(field)
    assert list(probe["fields"]) == derived, (
        f"`TIMING_FIELDS` 必须由 `DEFAULT_TIMING` 的键生成：期望 {derived}，实际 {list(probe['fields'])}"
    )
    for name in (
        "create", "gameTiming", "DEFAULT_TIMING", "TIMING_PREFIX",
        "TIMING_FIELDS", "TIMING_KEYS", "MAX_TOTAL_MS",
    ):
        assert name in probe["surface"], f"SgsHealFX 缺少导出 {name}：{probe['surface']}"
    assert probe["hasTierFor"] is False and probe["hasVariantOf"] is False, (
        "档位判据只有 `vitalFxVariantOf` 一处：模块不许再导出一份 tierFor / variantOf（spec §档位）"
    )
    source = _strip_js_comments(_HEAL_JS.read_text(encoding="utf-8"))
    assert "tierFor" not in source and "variantOf" not in source, (
        "画面模块里不许残留第二份档位判据（素材包的 tierFor / 自造的 variantOf）"
    )

    fields_of_tier = {
        "1": {"total", "num"},
        "2": {"total", "num"},
        "3": {"total", "num", "gather", "hold", "burst"},
    }
    for variant in ("1", "2", "3"):
        shape = probe["shapes"][variant]
        for key in (
            "draw", "duration", "timeline", "timing", "metrics", "stage",
            "variant", "profile", "amount", "bare", "width", "height",
        ):
            assert key in shape["keys"], f"{variant} 档的实例缺少 {key}：{shape['keys']}"
        timing = shape["timing"]
        timeline = shape["timeline"]
        assert shape["profile"] == "game" and shape["bare"] is True
        assert shape["width"] == 1440 and shape["height"] == 810, "牌桌档按 view 建画布"
        assert set(timing) == fields_of_tier[variant], (
            f"{variant} 档的字段集：`total / num` 全档、3 档才多 gather / hold / burst —— "
            f"{sorted(timing)}"
        )
        assert timing["total"] <= probe["maxTotal"], (
            f"{variant} 档总时长必须 ≤ SgsHealFX.MAX_TOTAL_MS（{probe['maxTotal']}）"
        )
        assert shape["duration"] == pytest.approx(timing["total"] / 1000)
        assert timeline["DURATION"] == pytest.approx(shape["duration"])
        assert timeline["TIER"] == int(variant), "时间轴带上档位号（音效按档选音色）"
        assert 0 < timeline["GLOW"] < timeline["NUM"] < timeline["DURATION"]
        assert timeline["NUM"] == pytest.approx(timing["num"] / 1000, abs=1e-3), (
            "飘字时刻读 ini 的 num；3+ 档 `num` 与 `burst` 同刻（票 07）时 `warpPairs` "
            f"把牌桌锚点抬 0.1ms（严格递增），读数差 ≤ 1ms：{timeline['NUM']} vs {timing['num']}"
        )
        if variant == "3":
            assert timeline["GATHER"] == pytest.approx(timing["gather"] / 1000), "聚气**结束**时刻"
            assert timeline["BURST"] == pytest.approx(timing["burst"] / 1000), "迸发时刻"
            assert timeline["HOLD"] == pytest.approx(timing["hold"] / 1000), "白住时长"
            assert timeline["GATHER"] + timeline["HOLD"] == pytest.approx(timeline["BURST"]), (
                f"聚气结束 + 白住时长 = 迸发时刻：{timeline}"
            )
            assert timeline["GATHER"] < timeline["BURST"] <= timeline["NUM"], (
                f"拍子必须按「聚气 → 白住 → 迸发 → 飘字」排：{timeline}"
            )
        else:
            assert timeline["GATHER"] == 0 and timeline["BURST"] == 0 and timeline["HOLD"] == 0, (
                f"{variant} 档没有聚气 / 白住 / 迸发这三拍：{timeline}"
            )
        metrics = shape["metrics"]
        assert metrics["number"] > 0
        assert metrics["numberBox"]["height"] == pytest.approx(metrics["number"])
        assert metrics["number"] <= 0.35 * metrics["card"]["h"] + 0.05, (
            "字高不得超过牌高 35%（压住体力读数）"
        )
        assert metrics["numberBox"]["top"] >= metrics["keepOut"] + 0.02 * metrics["card"]["h"] - 0.05, (
            "飘字包围盒的顶边不得压到体力条（留 2% 牌高余量）"
        )
        assert 0 < metrics["whiteAlpha"] < 1, (
            "白化的峰值必须是**半透明白**叠在覆盖层上（1 = 不透明板，牌桌被盖住）："
            f"{metrics['whiteAlpha']}"
        )
        assert probe["drawn"][variant] == "ok", f"{variant} 档逐帧绘制抛错：{probe['drawn'][variant]}"

    four = probe["four"]
    assert four["variant"] == 3, "amount ≥ 3 按 3 档演"
    assert four["amount"] == 4, "飘字数字来自服务端 amount，不是档位号"
    assert four["numberText"] == "+4", f"飘字必须是真实点数（amount = 4 ⇒ +4）：{four['numberText']!r}"
    assert "+4" in four["texts"], f"字身要用 fillText 画出来：{four['texts']}"
    assert "3" not in four["texts"], (
        f"不许把档位号当点数写（amount = 4 时写 +3 是错的）：{four['texts']}"
    )

    fallback = probe["fallback"]
    assert fallback["stage"]["dst"]["w"] > 0 and fallback["stage"]["dst"]["h"] > 0
    assert probe["drawn"]["fallback"] == "ok", f"退参考舞台那一分支绘制抛错：{probe['drawn']['fallback']}"


def test_the_heal_export_chain_keeps_the_material_package_beats(heal_fx_probe: dict) -> None:
    """导出档照素材页的 3.20 / 3.55 / 4.45 秒链（`gather` 0.22→1.24、`hold` 0.30、`burst` 1.54）。

    牌桌档只把**拍子**压到 ini 上：「比例不变」的判据是 `warp` 的锚点——素材页的
    `gather.at` / 聚气结束 / `burst.at` / `numAt` / `duration` 各自对到 ini 的
    `gather` / `burst` / `num` / `total` 上，**段内线性**。
    """
    probe = heal_fx_probe
    assert probe["tiers"] == {"1": 3.20, "2": 3.55, "3": 4.45}, (
        f"导出档三档时长照素材页：{probe['tiers']}"
    )
    expected = {
        "1": {"duration": 3.20, "GLOW": 0.16, "NUM": 0.54, "TIER": 1},
        "2": {"duration": 3.55, "GLOW": 0.16, "NUM": 0.54, "TIER": 2},
        "3": {
            "duration": 4.45, "GLOW": 0.16, "NUM": 1.60, "TIER": 3,
            "GATHER_START": 0.22, "GATHER": 1.24, "HOLD": 0.30, "BURST": 1.54,
        },
    }
    for variant, want in expected.items():
        export = probe["exported"][variant]
        assert export["profile"] == "export"
        assert export["duration"] == pytest.approx(want["duration"])
        timeline = export["timeline"]
        assert timeline["DURATION"] == pytest.approx(want["duration"])
        for key in ("GLOW", "NUM", "TIER"):
            assert timeline[key] == pytest.approx(want[key]), f"{variant} 档导出档的 {key}: {timeline}"
        if variant == "3":
            for key in ("GATHER_START", "GATHER", "HOLD", "BURST"):
                assert timeline[key] == pytest.approx(want[key]), (
                    f"3 档导出档的 {key}：{timeline}"
                )
            assert timeline["GATHER"] == pytest.approx(timeline["GATHER_START"] + 1.02), (
                "素材页的聚气段是 0.22 → 1.24（1.02s）"
            )
            assert timeline["GATHER"] + timeline["HOLD"] == pytest.approx(timeline["BURST"])
        else:
            assert timeline["BURST"] == 0 and timeline["GATHER"] == 0 and timeline["HOLD"] == 0
        assert probe["drawn"]["export" + variant] == "ok", (
            f"导出档 {variant} 逐帧绘制抛错：{probe['drawn']['export' + variant]}"
        )

    # 牌桌档的锚点：素材页秒 → 牌桌秒（段内线性，端点精确落在 ini 的毫秒上）。
    anchors = {
        "1": [(0.54, 0.350), (3.20, 1.100)],
        "2": [(0.54, 0.350), (3.55, 1.300)],
        # 牌桌端点读 ini 的缺省（票 07：gather 2000 / burst 2500 / num 2500 / total 4500）。
        # 聚气起点按素材页的比例压成 2000 × 0.22 / 1.24 ≈ 355ms；burst 与 num 同刻时
        # `warpPairs` 仍把牌桌端点抬 0.1ms（游戏侧锚点必须严格递增）⇒ 1.60 对 2.5001。
        "3": [
            (0.22, 2000 * (0.22 / 1.24) / 1000),
            (1.24, 2.000), (1.54, 2.500), (1.60, 2500 / 1000 + 1e-4), (4.45, 4.500),
        ],
    }
    for variant in ("1", "2", "3"):
        pairs = probe["warp"][variant]
        assert pairs[0] == {"e": 0, "g": 0}, f"{variant} 档锚点从 (0, 0) 开始：{pairs}"
        want_pairs = anchors[variant]
        assert len(pairs) == len(want_pairs) + 1, f"{variant} 档锚点对：{pairs}"
        for got, (export_at, game_at) in zip(pairs[1:], want_pairs):
            assert got["e"] == pytest.approx(export_at), (
                f"{variant} 档的素材页端点必须逐拍对上：{pairs}"
            )
            assert got["g"] == pytest.approx(game_at), f"{variant} 档的牌桌端点：{pairs}"

    # 聚气起点的口径：`gather` 是聚气**结束**的时刻，起点的比例与素材页一致。
    source = _HEAL_JS.read_text(encoding="utf-8")
    assert "gather" in source and "聚气" in source, "聚气起点的换算要在注释里写清（票面 §1）"


def test_the_heal_timing_table_clamps_inside_the_module(heal_fx_probe: dict) -> None:
    """缺键 / 非法值退 `DEFAULT_TIMING`；钳制在**模块内部**：
    `gather + hold ≤ burst ≤ num ≤ total ≤ 4500`。

    三档缺省 = 用户 2026-11-11 实机手调的口径（票 07；spec §游戏档缺省时长）：1 = 1100
    （num 350）、2 = 1300（num 350）、3 = 4500（gather 2000 / hold 500 / burst 2500 /
    num 2500；聚气 44.4% / 白住 11.1% / 迸发 55.6% / 余韵 44.4%，尾巴与聚气等长）。
    `SGS-INTEGRATION` §6.2 的示例表仍是不动比例的参考；失去体力与伤害的 2200 不动。
    `gather` 是聚气**结束**的时刻、`hold` 是白住**时长**、`burst` 是迸发**时刻** —— 所以
    `2000 + 500 = 2500 = burst` 是这张表自洽的判据（票面 §1 的"聚气 ≤ 白住起点 ≤ 迸发"）。
    """
    probe = heal_fx_probe
    clamps = probe["clamps"]
    assert clamps["one"] == {"total": 1100, "num": 350}, f"1 档缺省：{clamps['one']}"
    assert clamps["two"] == {"total": 1300, "num": 350}, f"2 档缺省：{clamps['two']}"
    assert clamps["three"] == {
        "total": 4500, "gather": 2000, "hold": 500, "burst": 2500, "num": 2500,
    }, f"3 档缺省按用户实机手调的口径（票 07）：{clamps['three']}"
    assert clamps["three"]["gather"] + clamps["three"]["hold"] == clamps["three"]["burst"], (
        f"2000 + 500 = 2500 = 迸发时刻（`gather` 是聚气结束、`hold` 是白住时长）：{clamps['three']}"
    )
    assert clamps["oneKeys"] == ["total", "num"] and clamps["twoKeys"] == ["total", "num"], (
        "1 / 2 档**只有** total / num（不硬造 gather / hold / burst）："
        f"{clamps['oneKeys']} / {clamps['twoKeys']}"
    )
    assert clamps["threeKeys"] == ["total", "num", "gather", "hold", "burst"], (
        f"3 档五个字段齐全：{clamps['threeKeys']}"
    )
    assert probe["ordered"] == [True, True, True], "三档缺省都在钳制范围内"
    assert probe["orderedMessy"] == [True, True, True], (
        "五个字段全给非法大数时仍须守住 gather + hold ≤ burst ≤ num ≤ total ≤ 4500"
    )
    assert clamps["total"] == 4500, "total 超出 MAX_TOTAL_MS 即钳到 4500（票 06 的新上限）"
    assert clamps["numAboveTotal"] == 900, "num ≤ total"
    assert clamps["junk"] == {"total": 1300, "num": 350}, (
        f"非法值（非数字 / 负数）退回内置默认：{clamps['junk']}"
    )
    assert clamps["missing"] == {"total": 900, "num": 350}, (
        f"只改 total，其余退回内置默认：{clamps['missing']}"
    )
    assert clamps["gatherOverTotal"] == {
        "total": 1000, "gather": 1000, "hold": 0, "burst": 1000, "num": 1000,
    }, f"gather 超上限时钳到 total，白住与迸发跟着收在 total：{clamps['gatherOverTotal']}"
    assert clamps["holdOverTotal"] == {
        "total": 4500, "gather": 600, "hold": 3900, "burst": 4500, "num": 4500,
    }, f"hold 不许把迸发顶出 total：{clamps['holdOverTotal']}"
    assert clamps["burstBelow"] == {
        "total": 2000, "gather": 500, "hold": 100, "burst": 600, "num": 2000,
    }, f"burst 小于聚气结束时被抬到 gather + hold（不是退默认）；num 的缺省 2500 超过 total ⇒ 钳到 total：{clamps['burstBelow']}"
    assert clamps["numBelowBurst"] == {
        "total": 4500, "gather": 2000, "hold": 500, "burst": 2500, "num": 2500,
    }, f"num 不许早于迸发：{clamps['numBelowBurst']}"
    assert clamps["zero"]["DURATION"] == 0, "total = 0（用户关掉这一档）⇒ 一条空时间轴"
    # 缺省值本身是实机手感的口径（票 07；改 ini 等于改用户可见的节奏；换掉缺省先改 spec）。
    defaults = probe["defaults"]
    assert [defaults[f"heal_fx_{v}_total"] for v in (1, 2, 3)] == [1100, 1300, 4500]
    assert [defaults[f"heal_fx_{v}_num"] for v in (1, 2, 3)] == [350, 350, 2500]
    assert defaults["heal_fx_3_gather"] == 2000
    assert defaults["heal_fx_3_hold"] == 500
    assert defaults["heal_fx_3_burst"] == 2500
    assert not any(key.startswith(("heal_fx_1_gather", "heal_fx_2_gather")) for key in defaults), (
        f"1 / 2 档不许有 gather / hold / burst 的键：{sorted(defaults)}"
    )


def test_anim_ini_lists_the_heal_durations_per_variant(heal_fx_probe: dict) -> None:
    """`anim.ini` 的 `heal_fx_<档>_<字段>` 键块与 `SgsHealFX.DEFAULT_TIMING` 逐键同值。

    键表**不在测试里写第二份**：`SgsHealFX.TIMING_KEYS` 是唯一真源，这里只与磁盘上的
    `anim.ini` 对表（同剑光 / 雷电 / 火焰 / 铁索 / 阵亡 / 失去体力的姿态）。
    """
    entries = {
        key: value for key, value in _ini_entries().items()
        if _HEAL_TIMING_KEY.match(key)
    }
    expected = set(heal_fx_probe["keys"])
    assert set(entries) == expected, (
        f"回复体力的时长键必须与 fx-heal 的 DEFAULT_TIMING 一致："
        f"缺 {sorted(expected - set(entries))}；多 {sorted(set(entries) - expected)}"
    )
    values = {key: float(value) for key, value in entries.items()}
    max_total = heal_fx_probe["maxTotal"]
    for variant in (1, 2):
        total = values[f"heal_fx_{variant}_total"]
        num = values[f"heal_fx_{variant}_num"]
        assert 0 < num < total <= max_total, (
            f"{variant} 档的绝对毫秒必须递增且 total ≤ {max_total}：num={num} / total={total}"
        )
    total = values["heal_fx_3_total"]
    gather = values["heal_fx_3_gather"]
    hold = values["heal_fx_3_hold"]
    burst = values["heal_fx_3_burst"]
    num = values["heal_fx_3_num"]
    assert 0 < gather < burst <= num < total <= max_total, (
        f"3 档的四个绝对毫秒必须递增（迸发与飘字同刻允许相等）且 total ≤ {max_total}："
        f"gather={gather} / burst={burst} / num={num} / total={total}"
    )
    assert gather + hold == burst, (
        f"聚气结束 + 白住时长 = 迸发时刻（2000 + 500 = 2500）：{gather} + {hold} != {burst}"
    )
    # 2026-11-12 用户裁定（表现层白名单 A）：白住 / 聚气占整段的比例是票 07 实机手调的**缺省值**，随用户调时长
    # 自然变化 ⇒ 不再按比例钉（上面的绝对毫秒递增不变式已兜住结构）。
    totals = [values[f"heal_fx_{variant}_total"] for variant in (1, 2, 3)]
    # 2026-11-12 用户裁定（表现层白名单 A）：三档总时长与内部节拍由用户自由调，只验"档位越高，总时长不得更短"。
    assert totals == sorted(totals), f"档位越高，总时长不得更短：{totals}"
    ini_text = _ANIM_INI.read_text(encoding="utf-8")
    assert "体力演出 · 回复体力" in ini_text, "键块要有自己的标题（用户改得动）"
    # 2026-11-12 用户裁定（表现层白名单 A）：回复体力的时长数值由用户自由调（内置默认只作缺键兜底），不比对。


def test_the_heal_module_never_freezes_playback_itself_and_has_no_screen_flash() -> None:
    """回复的 3+ 档时停**不写在这份文件里**：真源是家族表的 `holdsAt: 3`（票 02）。

    - 画面模块不登记 `registerPlaybackHold`（登记在 `vital-fx.js` 文件末尾）；
    - 没有整屏闪：不碰 `.fx-flash`、不碰 `#table-shell`、不挂 CSS `filter`；
    - `bare` 下的白化是**半透明白**叠在覆盖层上（不隐藏牌面），峰值是**具名常量**
      `BARE_WHITE_PEAK`（导出档另有一个同值的 `EXPORT_WHITE_PEAK`：两条路径各一具名常量，
      不是散落的字面量），注释写明素材页的 α 是照浅色样例牌调的、**最终值以实机为准**。
    """
    source = _strip_js_comments(_HEAL_JS.read_text(encoding="utf-8"))
    assert "registerPlaybackHold" not in source, (
        "回复 3+ 档的时停登记在 vital-fx.js（家族表 holdsAt），画面模块不碰暂停表"
    )
    assert "PlaybackHold" not in source, "画面模块不认识排播侧的暂停判据"
    assert "fx-flash" not in source, "不能碰整屏闪的着色子层"
    assert "table-shell" not in source, "不碰表壳（也就不会有 filter / containing block）"
    assert not re.search(r"\.style\.filter\b", source), "不许给任何节点挂 CSS filter"
    assert "getComputedStyle" not in source, "不读 DOM 样式（覆盖层与布局是排播层的事）"
    match = re.search(r"var BARE_WHITE_PEAK = ([0-9.]+);", source)
    assert match is not None, "bare 下的白化峰值必须是一个**命名常量**（可调、可实机校）"
    assert 0 < float(match.group(1)) < 1, (
        f"BARE_WHITE_PEAK 必须在 (0, 1) 之间（1 = 不透明的白板）：{match.group(1)}"
    )
    raw = _HEAL_JS.read_text(encoding="utf-8")
    assert "实机" in raw, "注释里要写明最终白化的 α 以实机为准（票面 §1 的 bare 口径）"
    assert "样例牌" in raw or "真实牌面" in raw, "注释里要写明素材页的 α 是照样例牌调的"
    # 牌桌档不画宣纸底与样例牌（bare 口径）：两份贴图只在导出档取。
    assert "bare ? null" in source, "宣纸 / 样例牌必须按 bare 分支跳过"


_HEAL_SFX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staticPath = (name) => `tools/sgs_web/static/${name}`;

/* 假 Web Audio（与票 03 那张垫片同源，多一个 `createDelay`：回复的磬 / 泛音要一条反馈延迟
 * 留尾）。每个节点只有 connect / start / stop 与参数 setter；`start(when)` 的**时刻**记下来
 * ——"cue 从时间轴读"就靠它判。 */
function makeParam() {
  const p = {
    value: 0,
    setValueAtTime(v) { p.value = v; return p; },
    exponentialRampToValueAtTime(v) { p.value = v; return p; },
    linearRampToValueAtTime(v) { p.value = v; return p; },
    setTargetAtTime(v) { p.value = v; return p; },
  };
  return p;
}

function makeNode(kind, graph) {
  const node = {
    kind,
    connect() { return node; },
    disconnect() {},
    start(when) {
      graph.started += 1;
      if (typeof when === "number" && isFinite(when)) graph.whens.push(when);
    },
    stop() {},
  };
  if (kind === "gain") node.gain = makeParam();
  if (kind === "oscillator") { node.frequency = makeParam(); node.type = "sine"; }
  if (kind === "bufferSource") { node.buffer = null; node.loop = false; }
  if (kind === "filter") { node.frequency = makeParam(); node.Q = makeParam(); node.type = "lowpass"; }
  if (kind === "delay") node.delayTime = makeParam();
  if (kind === "compressor") {
    node.threshold = makeParam(); node.knee = makeParam(); node.ratio = makeParam();
    node.attack = makeParam(); node.release = makeParam();
  }
  return node;
}

function makeGraph() {
  const graph = { nodes: 0, started: 0, whens: [] };
  const ctx = {
    sampleRate: 44100,
    currentTime: 0,
    state: "running",
    destination: { connect() {} },
    resume() { return Promise.resolve(); },
    createGain() { graph.nodes += 1; return makeNode("gain", graph); },
    createOscillator() { graph.nodes += 1; return makeNode("oscillator", graph); },
    createBufferSource() { graph.nodes += 1; return makeNode("bufferSource", graph); },
    createBiquadFilter() { graph.nodes += 1; return makeNode("filter", graph); },
    createDelay() { graph.nodes += 1; return makeNode("delay", graph); },
    createDynamicsCompressor() { graph.nodes += 1; return makeNode("compressor", graph); },
    createBuffer(channels, length) {
      const data = new Float32Array(Math.max(1, length));
      return {
        numberOfChannels: channels, length: data.length, sampleRate: 44100,
        getChannelData: () => data,
      };
    },
  };
  return { ctx, graph };
}

const context = vm.createContext({
  console, setTimeout, clearTimeout, Math, Array, Float32Array, Object, JSON, Promise,
  document: { createElement: () => ({ width: 0, height: 0, getContext: () => null }) },
});
context.globalThis = context;
context.window = context;
context.makeGraph = makeGraph;
vm.runInContext(readFileSync(staticPath("fx-heal.js"), "utf8"), context, { filename: "fx-heal.js" });
vm.runInContext(readFileSync(staticPath("sfx-heal.js"), "utf8"), context, { filename: "sfx-heal.js" });

const report = await vm.runInContext(`(async () => {
  const fx = window.SgsHealFX;
  const sfx = window.SgsHealSfx;

  let offline = null;
  window.OfflineAudioContext = function OfflineAudioContext() {
    const made = makeGraph();
    made.ctx.startRendering = () => Promise.resolve({
      numberOfChannels: 2,
      length: 128,
      sampleRate: 44100,
      getChannelData: () => new Float32Array(128).fill(0.1),
    });
    offline = made.graph;
    return made.ctx;
  };

  const live = makeGraph();
  window.AudioContext = function AudioContext() { return live.ctx; };

  const out = {};
  for (const id of [1, 2, 3]) {
    const clock = fx.gameTiming(id);
    const timeline = Object.assign({}, clock.timeline);
    const lane = sfx.create(timeline);
    let error = null;
    let started = false;
    const before = { nodes: live.graph.nodes, sources: live.graph.started };
    try {
      started = lane.start();
      const frames = 24;
      for (let step = 1; step <= frames; step += 1) {
        lane.tick((clock.timeline.DURATION * step) / frames, { dmg: id });
      }
      lane.mute(true);
      lane.mute(false);
      lane.stop();
    } catch (e) { error = String(e && e.stack || e); }

    let offlineError = null;
    let levels = null;
    try {
      levels = await sfx.renderOffline(id, timeline, clock.timeline.DURATION + 0.3);
    } catch (e) { offlineError = String(e && e.stack || e); }

    out[id] = {
      started, error,
      nodes: live.graph.nodes - before.nodes,
      sources: live.graph.started - before.sources,
      offlineError,
      offlinePeak: levels ? levels.total.peak : null,
      offlineRms: levels ? levels.total.rms : null,
      whens: (offline ? offline.whens.slice().sort((a, b) => a - b) : []),
      timeline: {
        glow: clock.timeline.GLOW,
        gatherStart: clock.timeline.GATHER_START,
        gather: clock.timeline.GATHER,
        hold: clock.timeline.HOLD,
        burst: clock.timeline.BURST,
        num: clock.timeline.NUM,
        duration: clock.timeline.DURATION,
        tier: clock.timeline.TIER,
      },
    };
    offline = null;
  }
  return JSON.stringify({
    surface: Object.keys(sfx).sort(),
    tiers: out,
  });
})()`, context, { filename: "heal_sfx_probe.js" });
process.stdout.write(report);
"""


def test_the_heal_sfx_lane_schedules_every_tier_without_a_real_audio_context() -> None:
    """`SgsHealSfx` 是**车道适配器**（`create(timeline)` → `{start, stop, mute, tick}`）：
    三档都能建图、按时间轴排完、收声，且 cue 时刻**跟着时间轴走**。

    素材页的 3+ 档是「吸气（1.02s）→ 留白（~0.3s）→ 落点 → 长余韵」；牌桌档压到牌桌时长
    （3+ 档 4.5s，票 06）之后，这三拍的位置**由 `SgsHealFX.create()` 写进时间轴**（`GATHER_START / GATHER / HOLD / BURST`），
    音效模块不另写一份秒数——所以判据是"吸气落在聚气起点、落点落在迸发、飘字落在 NUM"。
    烟测里没有 `AudioContext`（垫片故意不建），这一条补上**真模块**这一侧。
    """
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "heal_sfx_probe.mjs"
        probe.write_text(_HEAL_SFX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"回复体力音效探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    probe = json.loads(result.stdout)
    for name in ("create", "renderOffline"):
        assert name in probe["surface"], f"SgsHealSfx 缺少 {name}：{probe['surface']}"
    for variant in ("1", "2", "3"):
        tier = probe["tiers"][variant]
        assert tier["error"] is None, f"{variant} 档排程抛错：{tier['error']}"
        assert tier["started"] is True, f"{variant} 档 start() 建出了共享图"
        assert tier["nodes"] > 0 and tier["sources"] > 0, f"{variant} 档一个音源都没排出来"
        assert tier["offlineError"] is None, f"{variant} 档离线排程抛错：{tier['offlineError']}"
        assert tier["offlinePeak"] and tier["offlinePeak"] > 0, (
            f"{variant} 档离线渲染一个采样都没有（峰值 {tier['offlinePeak']}）"
        )
        timeline = tier["timeline"]
        whens = tier["whens"]
        assert whens, f"{variant} 档没有任何 start(when) 时刻"
        assert whens[0] == pytest.approx(timeline["glow"], abs=0.02), (
            f"{variant} 档的第一声是起光（在时间轴的 GLOW）：{whens[:3]}"
        )
        assert any(
            timeline["num"] - 0.02 <= when <= timeline["num"] + 0.02 for when in whens
        ), f"{variant} 档缺少飘字那一声（NUM = {timeline['num']}）：{whens}"
        assert max(whens) <= timeline["duration"] + 0.05, (
            f"{variant} 档不许排到摘层之后（DURATION = {timeline['duration']}）：{max(whens)}"
        )
        if variant == "3":
            assert any(
                timeline["gatherStart"] - 0.02 <= when <= timeline["gatherStart"] + 0.02
                for when in whens
            ), f"3 档缺少吸气的起点（GATHER_START = {timeline['gatherStart']}）：{whens}"
            assert any(
                timeline["burst"] - 0.02 <= when <= timeline["burst"] + 0.06 for when in whens
            ), f"3 档缺少迸发那一声（BURST = {timeline['burst']}）：{whens}"
    assert probe["tiers"]["3"]["sources"] > probe["tiers"]["1"]["sources"], (
        "3 档（吸气 + 停顿 + 落点 + 余韵）排出的音源必须多于 1 档（一声清磬）："
        f"{probe['tiers']['3']['sources']} vs {probe['tiers']['1']['sources']}"
    )


# ---------------------------------------------------------------------------
# table-ux-overhaul 票 07：提示区单一 reset + 可编辑文案模板
# ---------------------------------------------------------------------------

_PENDING_JS = STATIC_DIR / "pending.js"
_PROMPTS_JS = STATIC_DIR / "prompts.js"
_PROMPTS_JSON = STATIC_DIR / "prompts.json"

# 询问面的七件套 + 归属说明：resetAskSurface 必须**每一格**都负责（票面 A 的第一条）。
_ASK_SURFACE_NODES = (
    "t-prompt",
    "t-target-hint",
    "t-dialog-hint",
    "t-skill-hints",
    "t-choice",
    "t-options",
    "t-prompt-skills",
    "t-context",
)

# `#t-choice`（页脚）唯一写入口是 `setAskChoice`（带寿命），唯一清除点是 `resetAskChoice`。
# 这三份文件里不许再有直写——`answer.js` 的七处与 `core.js:showPageNotice` 那一处是票面点名的。
_ASK_CHOICE_WRITERS = ("pending.js", "answer.js", "core.js")


def _js_function_body(text: str, name: str) -> str:
    """截出 `function <name>(…) {…}` 的函数体（花括号配对；找不到 / 没闭合即失败）。"""
    marker = f"function {name}("
    start = text.find(marker)
    assert start >= 0, f"找不到 function {name}(…)"
    brace = text.find("{", text.find(")", start))
    assert brace > start, f"function {name}(…) 没有函数体"
    depth = 0
    for at in range(brace, len(text)):
        char = text[at]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[brace : at + 1]
    raise AssertionError(f"function {name}(…) 的花括号没闭合")


def test_the_ask_surface_is_cleared_by_one_single_function() -> None:
    """票 07 A：清询问面收敛成**一个实现**、**三个调用点**，`#t-choice` 只剩一个带寿命的口。

    四类残留（spec §1 #5）都是"清除点分散"造成的：起播只清一两样、弹窗镜像没人清、
    终局分支在 `renderPending` 之前 return、`#t-choice` 七处只写不清。这里把"清"钉成
    结构事实：`resetAskSurface()` 是唯一实现，`blankAskSurface`（起播）/ `renderPending`
    （每次重绘之前）/ 终局分支三处都走它，别处一个字都不写。
    """
    pending = _PENDING_JS.read_text(encoding="utf-8")
    session = _SESSION_JS.read_text(encoding="utf-8")

    assert pending.count("function resetAskSurface(") == 1, (
        "清询问面只能有**一个**实现（票面 A 的第一条）"
    )
    reset_body = _js_function_body(pending, "resetAskSurface")
    # `#t-dialog-hint` 是 `#t-target-hint` 的**镜像**（写入住 `modal.js:syncDialogHint`）：
    # 它的清除口也留在 `modal.js:resetDialogHint`，由 reset 触发——两边各写一份就是票面
    # 第二类缺欠（清的是另一个元素）的翻版。
    assert "resetDialogHint(" in reset_body, "弹窗标题条镜像必须由 reset 一起撤掉"
    hint_body = _js_function_body((STATIC_DIR / "modal.js").read_text(encoding="utf-8"), "resetDialogHint")
    assert '"t-dialog-hint"' in hint_body, "resetDialogHint 必须真的清掉 #t-dialog-hint"
    # `#t-choice` 有自己的寿命口（`resetAskChoice` 作废在飞的超时），clear 也在那一处。
    assert "resetAskChoice(" in reset_body, "页脚的清除必须走带寿命的口（resetAskChoice）"
    choice_body = _js_function_body(pending, "resetAskChoice")
    assert '"t-choice"' in choice_body, "resetAskChoice 必须真的清掉 #t-choice"
    assert '$("t-choice").textContent =' not in pending, (
        "pending.js 自己也不许再直写 #t-choice：唯一写入口是 setAskChoice"
    )
    for node in _ASK_SURFACE_NODES:
        if node in ("t-dialog-hint", "t-choice"):
            continue
        assert f'"{node}"' in reset_body, (
            f"resetAskSurface 必须负责 #{node}（七件套 + `#t-context` 归属说明）"
        )
    assert "resetAskChoice(" in reset_body, (
        "`#t-choice` 的清除必须走带寿命的那个口（resetAskChoice），不许另写一句 textContent = \"\""
    )

    # 调用点 ①：起播（blankAskSurface 自己不再逐格清）。
    blank = _js_function_body(pending, "blankAskSurface")
    assert blank.count("resetAskSurface(") == 1, "起播必须走同一个 reset"
    for node in _ASK_SURFACE_NODES:
        if node in ("t-dialog-hint", "t-options", "t-prompt-skills"):
            continue  # 镜像 / 选项格 / 技能组要读父节点判断保留态，见函数体
        assert f'"{node}"' not in blank, (
            f"blankAskSurface 里不许再出现 #{node}：清除实现只有 resetAskSurface 一处"
        )

    # 调用点 ②：每次 renderPending 之前（且在花色结果态那条捷径**之前**）。
    render = _js_function_body(pending, "renderPending")
    assert render.count("resetAskSurface(") == 1, "renderPending 必须从清空的询问面开始"
    assert render.find("resetAskSurface(") < render.find("suitResultActive()"), (
        "reset 必须在花色结果态的分支之前（否则结果态会把上一问的残片一起画出来）"
    )

    # 调用点 ③：终局分支（`commitView` 在 `renderPending` 之前 return 的那一段）。
    assert session.count("resetAskSurface(") == 1, "终局分支是唯一的第三处调用点"
    finished_at = session.find("if (body.finished) {")
    assert finished_at >= 0, "session.js 里找不到终局分支"
    finished = session[finished_at : finished_at + 1500]
    assert "resetAskSurface(" in finished, (
        "终局分支在 return 之前必须先 reset（否则技能串 / 页脚 / 描述停在上一问）"
    )
    assert finished.find("resetAskSurface(") < finished.find("return;"), (
        "reset 必须早于终局分支的 return"
    )

    # `#t-choice` 只有一个写入口：直写一处都不剩（七处 answer.js + core.js 的页脚提示）。
    for name in _ASK_CHOICE_WRITERS:
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        assert '$("t-choice").textContent =' not in text, (
            f"{name} 里还有直写 #t-choice 的地方：写入必须走 pending.js:setAskChoice（带寿命）"
        )
    writer = _js_function_body(pending, "setAskChoice")
    assert "seq" in writer and "setTimeout" in writer, (
        "setAskChoice 必须给 `#t-choice` **显式寿命**（序号 + 超时），不许再靠下一次 renderPending 兜"
    )


# ---------------------------------------------------------------------------
# table-ux-overhaul 票 16：预发动「能不能交」只有一处判据 + 步骤不再画成按钮
# ---------------------------------------------------------------------------

_PREACTIVATION_JS = STATIC_DIR / "preactivation.js"
_OPTIONS_JS = STATIC_DIR / "options.js"


def test_the_preactivation_submit_verdict_has_one_single_implementation() -> None:
    """票 16：提交判据**单源**——提示行 / 页脚 / 实际提交三处同读 `preactivationSubmitAllowed`。

    实机报障：提示行写「清单已填完，可以确认发动。」、「确认发动」也亮着，页脚却写
    「预发动清单还没填完。」、按下去什么都不发生。根因是**两份判据**：票 08 让光标停在
    最后一步之后，另一份"光标要**越过**清单末尾才算填完"的旧谓词恒假。
    这里把"只有一处实现"钉成结构事实，防它再长回来：

    ① 旧谓词（`preactivationReady`）在静态源码里一个字都不剩（注释里也不留，好让
       "再长出来"永远是一条显式的红）；
    ② 判据只有一个定义，其本地兜底是"**最后一步**填满"（`steps.length - 1`），
       不是"光标越过末尾"（`cursor < pa.steps.length`）；
    ③ 页脚那句未就绪原因（`options.js:selectionError`）与真正拼动作的
       `buildPreativationAction` 读**同一个**函数；
    ④ 全站再没有第二个 `preactivation…Ready(…)` 式谓词；
    ⑤ 步骤不再画成按钮：`renderPreativation` 不铺 `data-step`，跳步入口已删（无生产调用方）。
    """
    pre = _PREACTIVATION_JS.read_text(encoding="utf-8")
    options = _OPTIONS_JS.read_text(encoding="utf-8")

    assert "preactivationReady" not in pre, (
        "旧的 `preactivationReady` 判据必须删净（票 08 之后它恒假，正是本票的症状来源）"
    )
    assert pre.count("function preactivationSubmitAllowed(") == 1, (
        "「能不能交」只能有**一个**实现（`preactivationSubmitAllowed`）"
    )
    verdict = _js_function_body(pre, "preactivationSubmitAllowed")
    assert "steps.length - 1" in verdict, (
        "本地兜底必须是「**最后一步**填满即可交」（票 08：光标停在最后一步等提交）"
    )
    assert "cursor < pa.steps.length" not in verdict, (
        "判据里不许再出现「光标必须越过清单末尾」的旧语义（那样它恒假）"
    )
    assert "preactivationSubmitAllowed(" not in verdict, "判据不许转发到第二份实现"

    assert not re.findall(r"function preactivation[A-Za-z]*Ready\(", pre), (
        "别给这份判据再起第二个名字：单源才能保证提示行 / 页脚 / 提交三处一致"
    )

    footer = _js_function_body(options, "selectionError")
    assert "preactivationSubmitAllowed(" in footer, (
        "页脚那句未就绪原因（`selectionError`）必须读同一个判据，否则会与提示行打架"
    )
    assert "预发动清单还没填完。" in footer, "页脚仍要说清「还没填完」这条未就绪原因"
    submit = _js_function_body(pre, "buildPreativationAction")
    assert "preactivationSubmitAllowed(" in submit, (
        "真正拼动作的那一处也必须读同一个判据（不然按钮亮着却发不出去）"
    )
    hint = _js_function_body(pre, "preactivationStepHint")
    assert "preactivationSubmitAllowed(" in hint, (
        "提示行的「清单已填完」也读它：三处一个来源"
    )

    assert "data-step" not in pre, "步骤不再画成按钮（`data-step` 的 chip 行已删）"
    assert "jumpPreativationStep" not in pre, (
        "跳步入口失去生产调用方 ⇒ 删掉（不留只有测试在调的死代码）；回第一步走「取消」"
    )
    render = _js_function_body(pre, "renderPreativation")
    assert "preactivationStepLabel" not in render, (
        "步骤条已删：渲染器不再把每一步画成带标签的按钮"
    )


_PROMPT_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const STATIC = "tools/sgs_web/static";
const read = (name) => readFileSync(`${STATIC}/${name}`, "utf8");
const fileText = read("prompts.json");

/* 一份最小的 DOM / Storage 垫片：`prompts.js` 只碰 `$`（core.js）、`state`（core.js）、
 * 卡面纯函数（card-view.js）与 `preactivationStepKind`（preactivation.js）——四份都是
 * **真脚本**，垫片只补环境，不替它们实现任何判据。 */
function makeSandbox({ promptsText = fileText, overlay = null, serverOverlay = null } = {}) {
  const nodes = new Map();
  const makeNode = (tag, id = "") => {
    const node = {
      tagName: String(tag || "div").toUpperCase(),
      id,
      textContent: "",
      innerHTML: "",
      hidden: false,
      disabled: false,
      className: "",
      children: [],
      parentNode: null,
      classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      appendChild(child) { this.children.push(child); child.parentNode = this; return child; },
      addEventListener() {},
      setAttribute() {},
      getAttribute() { return null; },
      querySelector() { return null; },
    };
    if (id) nodes.set(id, node);
    return node;
  };
  // index.html 里 prompts.js 会碰到的静态节点：动作行 + 提交键（按钮挂进 `.prompt-actions`）
  // + 主提示行（2026-11-30：那一行也归「改这段文案」管，种子取它现在显示的那句）。
  const actions = makeNode("div");
  const promptLine = makeNode("p", "t-prompt");
  const submit = makeNode("button", "btn-submit");
  nodeParent(submit, actions);
  function nodeParent(child, parent) { child.parentNode = parent; parent.children.push(child); }
  const storage = new Map();
  if (overlay) storage.set("sgs.prompts", JSON.stringify(overlay));
  /* 两条 fetch 口分开：`prompts.json` 是静态文件（回夹具 / 磁盘文本），`/api/prompts`
   * 是**服务端覆盖层**（bug-batch 票 14）。POST 记进 `__promptPosts` 并原样回显
   * （服务端整表保存 → 返回落盘后那份），探针据此断言「保存按钮调的是保存接口」。 */
  const promptPosts = [];
  const context = vm.createContext({
    console,
    setTimeout: () => 0,
    clearTimeout: () => {},
    fetch: async (path, options = {}) => {
      if (path === "/api/prompts") {
        if ((options.method || "GET") === "POST") {
          const saved = options.body ? JSON.parse(options.body) : {};
          promptPosts.push(saved);
          return {
            ok: true, status: 200,
            text: async () => JSON.stringify(saved),
            json: async () => saved,
          };
        }
        const text = JSON.stringify(serverOverlay || {});
        return { ok: true, status: 200, text: async () => text, json: async () => JSON.parse(text) };
      }
      return { ok: true, status: 200, text: async () => promptsText, json: async () => ({}) };
    },
    document: { getElementById: (id) => nodes.get(id) || makeNode("div", id), createElement: (tag) => makeNode(tag) },
    JSON, Object, Array, Number, String, Math, Date, RegExp,
    localStorage: {
      getItem: (key) => (storage.has(String(key)) ? storage.get(String(key)) : null),
      setItem: (key, value) => storage.set(String(key), String(value)),
      removeItem: (key) => storage.delete(String(key)),
    },
  });
  context.globalThis = context;
  context.window = context;
  // 页面里这些纯函数来自前面几份脚本（加载顺序见 index.html）；探针按同一顺序载入。
  for (const name of ["core.js", "card-view.js", "preactivation.js"]) {
    vm.runInContext(read(name), context, { filename: name });
  }
  vm.runInContext(read("prompts.js"), context, { filename: "prompts.js" });
  context.__nodes = nodes;
  context.__storage = storage;
  context.__promptPosts = promptPosts;
  // `state` 是 core.js 顶层 `const`（global lexical，不是 globalThis 的属性）：从同一个
  // context 里取一次引用，夹具构造器与用例脚本都只通过它读写（与页面同一个对象）。
  context.__state = vm.runInContext("state", context);
  context.setup = () => setup(context.__state);
  return context;
}

/* 一份**界【离间】**的三步清单（步骤名 / wording 取自 `src/sgs/skills/active.py` 的
 * `JIE_LIJIAN_FLOW` 与 `step_requirements`），界版的顺序是 card → victim → user。 */
const LIJIAN_STEPS = [
  { name: "card", kind: "card", zones: ["hand", "equip"], min: 1, max: 1, order: 0,
    wording: "弃置1张牌（手牌 / 装备区）" },
  { name: "victim", kind: "seat", min: 1, max: 1, order: 1,
    wording: "选择决斗目标（场上的一名男性角色；先点他，【决斗】打向他）" },
  { name: "user", kind: "seat", min: 1, max: 1, order: 2,
    wording: "选择决斗使用者（另一名男性角色；由他对目标使用【决斗】）" },
];

function setup(state) {
  state.view = {
    heroes: { 0: "diaochan", 1: "guanyu", 2: "zhangfei", 3: "luxun" },
    snapshot: {
      self_hand: [{ card_id: 7, name: "桃", suit: "heart", rank: 7, type: "peach", color: "red", virtual_sources: [] }],
      players: [],
    },
    pending: null,
  };
  state.heroCatalog = [
    { true_name: "陆逊", versions: [{ id: "luxun", name: "陆逊", version: "standard" }] },
  ];
  state.preactivation = {
    skillId: "hero.jie_diaochan.lijian",
    name: "界离间",
    composite: true,
    steps: LIJIAN_STEPS.map((step) => ({ ...step })),
    answers: [{ values: [], texts: [] }, { values: [], texts: [] }, { values: [], texts: [] }],
    cursor: 0,
  };
  return state.preactivation;
}

const report = {};

/* ① 文件层：真的 prompts.json 读进来之后的形状。 */
{
  const context = makeSandbox();
  report.file = await vm.runInContext(`(async () => {
    await promptReady;
    const keys = Object.keys(promptFileTemplates).sort();
    const ok = promptFileLoaded;
    const problems = promptProblems();
    return JSON.stringify({
      ok,
      keys,
      problems,
      lijian: promptTemplateFor("hero.jie_diaochan.lijian"),
      steps: promptFileTemplates["hero.jie_diaochan.lijian"],
    });
  })()`, context).then(JSON.parse);
}

/* ② 逐级累加：界【离间】三级的文案（用户给的三句，逐字）。 */
{
  const context = makeSandbox();
  report.chain = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    const levels = [promptComposedText(pa, 0)];
    pa.answers[0] = { values: [7], texts: ["7"] };
    levels.push(promptComposedText(pa, 1));
    pa.answers[1] = { values: [3], texts: ["seat:3"] };
    levels.push(promptComposedText(pa, 2));
    return JSON.stringify({ levels, joined: levels.join(" → ") });
  })()`, context).then(JSON.parse);
}

/* ③ 三层回退：模板层缺键 → `Step.wording` → 前端通用文案。 */
{
  const context = makeSandbox({ promptsText: "{}" });
  report.levels = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    const step = pa.steps[0];
    const wordingStep = { name: "card", kind: "card", zones: ["hand"], min: 2, max: 2, wording: "服务端那句" };
    const bareCard = { name: "card", kind: "card", zones: ["hand"], min: 2, max: 2 };
    const bareSeat = { name: "seat", kind: "seat", min: 1, max: 1 };
    const bareOption = { name: "option", kind: "option", min: 1, max: 1 };
    return JSON.stringify({
      // 空表 ⇒ 模板层什么都没有
      composedWhenMissing: promptComposedText(pa, 0),
      // ② 服务端 wording
      wording: promptQuestionForStep(pa, step, 0),
      // ③ 前端通用文案（wording 也没有）
      genericCard: promptQuestionForStep(null, bareCard, 0),
      genericSeat: promptQuestionForStep(null, bareSeat, 0),
      genericOption: promptQuestionForStep(null, bareOption, 0),
      // 第二层优先于第三层
      wordingWins: promptQuestionForStep(null, wordingStep, 0),
    });
  })()`, context).then(JSON.parse);
}

/* ④ 占位符白名单：写错即回退（不把 {…} 原样印出来）；值取不到也回退。 */
{
  const bad = { "hero.jie_diaochan.lijian": { steps: { card: { ask: "弃置{who}的牌" } } } };
  const context = makeSandbox({ promptsText: JSON.stringify(bad) });
  report.whitelist = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    return JSON.stringify({
      allowed: PROMPT_SLOT_WHITELIST,
      badComposed: promptComposedText(pa, 0),
      badQuestion: promptQuestionForStep(pa, pa.steps[0], 0),
      rawBad: promptRenderTemplate("弃置{who}的牌", { who: "郭嘉" }),
      missingValue: promptRenderTemplate("弃置【{card}】", {}),
      filled: promptRenderTemplate("【{card}】【{name}】{suit}{rank} {seat} {hero} {n}",
        { card: "桃♥7", name: "桃", suit: "♥", rank: "7", seat: "3号位陆逊", hero: "陆逊", n: "1" }),
      emptyTemplate: promptRenderTemplate("   ", {}),
    });
  })()`, context).then(JSON.parse);
}

/* ⑤ 覆盖层（`localStorage['sgs.prompts']`）：键级叠加 + 导出 + 清除。 */
{
  const overlay = {
    "hero.jie_diaochan.lijian": { steps: { card: { ask: "覆盖层：选一张牌弃置" } } },
  };
  const context = makeSandbox({ overlay });
  report.overlay = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    const merged = promptTemplateFor("hero.jie_diaochan.lijian");
    const composed = promptComposedText(pa, 0);
    const saved = promptSaveOverride("hero.jie_diaochan.lijian", "card", "ask", "游戏内改过的问句");
    const stored = JSON.parse(window.localStorage.getItem("sgs.prompts"));
    const exported = promptExportOverlay();
    const editTarget = promptEditTarget();
    promptClearOverlay();
    const cleared = window.localStorage.getItem("sgs.prompts");
    return JSON.stringify({
      merged, composed, saved, stored, exported, editTarget, cleared,
      afterClear: promptComposedText(setup(), 0),
    });
  })()`, context).then(JSON.parse);
}

/* ⑥ 2026-11-30：没有模板的预发动步、以及主提示行（技能 requirement）也能改。 */
{
  const context = makeSandbox({ promptsText: "{}" });
  report.editExtra = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    state.preactivation = pa;                       // 预发动分支（prompts.json 为空 ⇒ 无模板）
    const stepTarget = promptEditTarget();
    state.preactivation = null;
    const pending = { kind: "SKILL_ACTIVATION", skill_id: "hero.maliang.yingyuan",
                      context: { requirement: "（服务端那句）" } };
    state.view = { ...state.view, pending };
    $("t-prompt").textContent = "当你于回合内使用牌结算结束置入弃牌堆时，你可以将之交一名其他角色。";
    const mainTarget = promptEditTarget();
    const before = promptAskForPending(pending);
    const saved = promptSaveOverride("hero.maliang.yingyuan", null, "ask", "改过的主提示行");
    const stored = JSON.parse(window.localStorage.getItem("sgs.prompts"));
    const applied = promptAskForPending(pending);
    // 没有 skill_id 的询问（打出【闪】这类窗口）不给入口，也不认任何覆盖。
    state.view = { ...state.view, pending: { kind: "RESPOND", cause: "DODGE" } };
    const noSkillTarget = promptEditTarget();
    return JSON.stringify({ stepTarget, mainTarget, before, saved, stored, applied, noSkillTarget });
  })()`, context).then(JSON.parse);
}

/* ⑦ bug-batch 票 14：**服务端覆盖层**参与启动合并；「保存文案」= 一键 `POST /api/prompts`。
 *
 * 合并顺序 = 文件层 ⊕ 服务端层 ⊕ 本地层：服务端存的问句盖住文件层；玩家新改的那一格
 * 又盖住服务端层。「保存」送的是**服务端层 ⊕ 本地层**的整表（服务端整表替换，只发本地
 * 会冲掉之前存下的其它键）。
 */
{
  const serverOverlay = {
    "hero.jie_diaochan.lijian": { steps: { card: { ask: "服务端存下的问句" } } },
    "window:dodge": { ask: "服务端的闪问法" },
  };
  const context = makeSandbox({ promptsText: fileText, serverOverlay });
  report.server = await vm.runInContext(`(async () => {
    await promptReady;
    const pa = setup();
    const merged = promptTemplateFor("hero.jie_diaochan.lijian");
    const composed = promptComposedText(pa, 0);
    const savedLocal = promptSaveOverride("hero.jie_diaochan.lijian", "card", "ask", "本地临时问句");
    const localComposed = promptComposedText(setup(), 0);
    const buttonHiddenBefore = $("btn-prompt-export").hidden;
    const saved = await promptExportCurrent();
    const posts = __promptPosts.slice();
    return JSON.stringify({
      merged, composed, localComposed, savedLocal, buttonHiddenBefore, saved, posts,
      serverAfter: promptTemplateFor("hero.jie_diaochan.lijian"),
    });
  })()`, context).then(JSON.parse);
}

process.stdout.write(JSON.stringify(report));
"""


def _prompt_probe() -> dict:
    """跑真 `core.js` + `card-view.js` + `preactivation.js` + `prompts.js`（node vm），拿回实测读数。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "prompt_probe.mjs"
        probe.write_text(_PROMPT_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"提示区文案模板探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def prompt_probe() -> dict:
    """一次探针跑完，两条用例共用。"""
    return _prompt_probe()


def test_the_prompt_templates_are_loaded_with_a_documented_fallback_chain(
    prompt_probe: dict,
) -> None:
    """票 07 B：`prompts.json` 与 `anim.ini` 同姿态载入，缺键逐级回退（三层）。"""
    srcs = _script_srcs()
    assert "prompts.js" in srcs, f"index.html 必须加载文案模板脚本：{srcs}"
    assert srcs.index("core.js") < srcs.index("prompts.js") < srcs.index("main.js"), (
        "prompts.js 只借 core.js 的 `$` / `state` / 卡面纯函数，且必须早于 wire()"
    )
    assert _PROMPTS_JSON.is_file(), "文案模板初稿 prompts.json 缺失（与 anim.ini 同目录）"
    text = _PROMPTS_JS.read_text(encoding="utf-8")
    for level in ("prompts.json", "Step.wording", "选择{n}张牌", "选择{n}名角色"):
        assert level in text, f"三层回退里少了「{level}」这一层（票面要求逐级回退写清楚）"
    assert "Query.prompt" in text, (
        "硬约束（spec §6 #3）必须写进实现：模板只做显示覆盖，绝不写进 Query.prompt"
    )

    # 文件层：载入成功、键族合规、至少覆盖到界【离间】的三步。
    file = prompt_probe["file"]
    assert file["ok"] is True, "prompts.json 没载入成功"
    assert not file["problems"], f"prompts.json 有解析问题：{file['problems']}"
    assert len(file["keys"]) >= 34, f"初稿键太少（{len(file['keys'])}）：由 step_requirements 反推"
    pattern = re.compile(r"^(?:hero|equip|lord)\.[a-z0-9_]+\.[a-z0-9_]+$|^window:[A-Za-z_]+$")
    for key in file["keys"]:
        assert pattern.match(key), f"模板键不合形状（技能 id / window:<cause>）：{key}"
    lijian = file["steps"] or {}
    assert set(lijian) >= {"steps"}, f"界离间必须有一对以上的 ask/done：{lijian}"
    assert set((lijian["steps"] or {})) >= {"card", "victim", "user"}, (
        f"界离间的三步都要有模板：{sorted((lijian['steps'] or {}))}"
    )

    # ① 模板层：逐级累加 = 用户 2026-11-11 给的三句（逐字）。
    levels = prompt_probe["chain"]["levels"]
    assert levels[0] == "选择1张牌弃置", f"第 1 级不对：{levels[0]!r}"
    assert levels[1] == "弃置一张【桃♥7】，选择1名男性角色成为决斗目标", (
        f"第 2 级不对：{levels[1]!r}"
    )
    assert levels[2] == "弃置一张【桃♥7】，选择1名男性角色对【3号位陆逊】使用决斗", (
        f"第 3 级不对：{levels[2]!r}"
    )

    # ② 缺键 → 服务端 `Step.wording`；③ 连 wording 都没有 → 前端通用文案。
    fallback = prompt_probe["levels"]
    assert fallback["composedWhenMissing"] is None, "空表时模板层必须让位（返回 null）"
    assert fallback["wording"] == "弃置1张牌（手牌 / 装备区）", fallback["wording"]
    assert fallback["wordingWins"] == "服务端那句", "第二层必须优先于第三层"
    assert fallback["genericCard"] == "选择2张牌", fallback["genericCard"]
    assert fallback["genericSeat"] == "选择1名角色", fallback["genericSeat"]
    assert fallback["genericOption"] == "选一项", fallback["genericOption"]

    # 覆盖层：键级叠加（覆盖层只改它写的那一格，文件层的 done 仍在）。
    overlay = prompt_probe["overlay"]
    assert overlay["merged"]["steps"]["card"] == {
        "ask": "覆盖层：选一张牌弃置",
        "done": "弃置一张【{card}】",
    }, f"覆盖层不是键级叠加：{overlay['merged']['steps']['card']}"
    assert overlay["composed"] == "覆盖层：选一张牌弃置", overlay["composed"]
    assert overlay["saved"] is True and overlay["stored"]["hero.jie_diaochan.lijian"]["steps"]["card"]["ask"] == (
        "游戏内改过的问句"
    ), "游戏内编辑必须写进 localStorage['sgs.prompts']"
    assert "游戏内改过的问句" in overlay["exported"], "「导出 JSON」要给出能贴回仓里的覆盖层"
    assert overlay["editTarget"]["key"] == "hero.jie_diaochan.lijian", overlay["editTarget"]
    assert overlay["cleared"] is None, "清覆盖层要真的从 localStorage 里删掉"
    assert overlay["afterClear"] == "选择1张牌弃置", "清掉覆盖层后回到文件层"


def test_the_prompt_save_button_writes_the_server_layer(prompt_probe: dict) -> None:
    """bug-batch 票 14 / R15：服务端覆盖层参与合并，「保存文案」= 一键 ``POST /api/prompts``。

    判据全在真脚本上（探针按 `index.html` 顺序载入 `prompts.js`）：合并顺序 文件层 ⊕
    服务端层 ⊕ 本地层、保存报文 = 服务端层 ⊕ 本地层的整表（服务端整表替换，不能把已存
    的其它键冲掉）、保存成功后前端把"服务端已认下"的那份换成落盘结果。
    """
    server = prompt_probe["server"]

    # 启动合并：服务端层盖住文件层的**同一格**，文件层没被写到的 done 仍在。
    assert server["merged"]["steps"]["card"] == {
        "ask": "服务端存下的问句",
        "done": "弃置一张【{card}】",
    }, f"服务端层不是键级叠加：{server['merged']['steps']['card']}"
    assert server["composed"] == "服务端存下的问句", server["composed"]

    # 本地临时层再盖住服务端层（localStorage 只留临时覆盖）。
    assert server["savedLocal"] is True
    assert server["localComposed"] == "本地临时问句", server["localComposed"]

    # 「保存文案」= 一条 POST，报文是两层合并后的整表。
    assert len(server["posts"]) == 1, f"保存只该发一条 POST：{server['posts']}"
    body = server["posts"][0]
    assert body["hero.jie_diaochan.lijian"]["steps"]["card"]["ask"] == "本地临时问句"
    assert body["window:dodge"] == {"ask": "服务端的闪问法"}, (
        f"服务端已存的其它键必须原样带上（整表替换）：{body}"
    )

    # 保存成功后：服务端层换成回包那份（本地层清掉也还在 = 重开页面文案在）。
    assert server["serverAfter"]["steps"]["card"]["ask"] == "本地临时问句"
    # 有服务端层 ⇒ 按钮就该出现（重开页面还能接着改 / 再存）。
    assert server["buttonHiddenBefore"] is False, "保存按钮在服务端层非空时必须可见"


def test_the_prompt_editor_also_covers_untemplated_steps_and_the_main_prompt_line(
    prompt_probe: dict,
) -> None:
    """2026-11-30：没有模板的步骤 / 单句技能询问也要能「改这段文案」。

    用户实机：prompts.json 只收录 82 条技能，【应援】这类没有键的技能永远拿不到按钮
    （`promptEditTarget` 原来"没有模板 ⇒ null"）。现在两条路都开：
    - 预发动步没有模板 ⇒ 种子 = 这一步本来显示的那句（`Step.wording`）；
    - 主提示行（SKILL_ACTIVATION 的 requirement）⇒ 键 = `<skill_id>.ask`（顶层字段），
      渲染时由 `promptAskForPending` 覆盖；没有 `skill_id` 的窗口（打出【闪】）不给入口。
    """
    extra = prompt_probe["editExtra"]
    step = extra["stepTarget"]
    assert step["key"] == "hero.jie_diaochan.lijian" and step["step"] == "card", step
    assert step["current"] == "弃置1张牌（手牌 / 装备区）", (
        f"没有模板的步骤要以 `Step.wording` 为种子（不是空串）：{step}"
    )
    main = extra["mainTarget"]
    assert main["key"] == "hero.maliang.yingyuan" and main["step"] is None, main
    assert main["current"].startswith("当你于回合内使用牌结算结束置入弃牌堆时"), (
        f"主提示行的种子必须是现在显示的那句：{main}"
    )
    assert extra["before"] is None, "还没有覆盖时不该凭空冒出一句"
    assert extra["saved"] is True
    assert extra["stored"] == {"hero.maliang.yingyuan": {"ask": "改过的主提示行"}}, (
        f"主提示行的覆盖写 `<skill_id>.ask`（顶层字段）：{extra['stored']}"
    )
    assert extra["applied"] == "改过的主提示行", extra["applied"]
    assert extra["noSkillTarget"] is None, (
        f"没有 skill_id 的窗口（打出【闪】）不给编辑入口：{extra['noSkillTarget']}"
    )


def test_a_template_slot_whitelist_rejects_unknown_placeholders(prompt_probe: dict) -> None:
    """票 07 B：占位符白名单只有七个；写错 / 取不到都**整条回退**，绝不原样印出来。"""
    whitelist = prompt_probe["whitelist"]
    assert whitelist["allowed"] == ["card", "seat", "name", "n", "suit", "rank", "hero"], (
        f"占位符白名单必须逐字是票面那七个：{whitelist['allowed']}"
    )
    assert whitelist["badComposed"] is None, "带未知占位符的模板必须整条作废"
    assert whitelist["badQuestion"] == "弃置1张牌（手牌 / 装备区）", (
        f"未知占位符要回退到服务端文案：{whitelist['badQuestion']!r}"
    )
    assert whitelist["rawBad"] is None, "未知占位符不许被渲染成字面量"
    assert whitelist["missingValue"] is None, (
        "白名单内的槽取不到值也必须回退（不许把 {card} 原样印到界面上）"
    )
    assert whitelist["filled"] == "【桃♥7】【桃】♥7 3号位陆逊 陆逊 1", whitelist["filled"]
    assert whitelist["emptyTemplate"] is None, "空模板不算模板（否则会把问句清成空）"


def test_the_prompt_template_keys_are_real_skill_ids_and_real_step_names() -> None:
    """初稿的键 / 步骤名与**引擎声明**对得上（跨语言副本纪律，同 `IDENTITY_RATIOS` 那条）。

    `prompts.json` 是前端唯一的一份文案副本，键 = 服务端 `view.skills[].skill_id`、步骤名 =
    `Step.name`。手改一个字（技能 id 打错 / 步骤名打错）**不会报错**，只会让那一整条模板
    永远不生效——用户改完字以为生效了，界面上其实还是服务端那句。故这里拿真声明核一遍：
    `sgs.skills.catalog.CATALOG[skill_id]` 存在，且每个步骤名都出现在该技能的
    `step_requirements` 或 `SkillFlow` 的步骤键里。
    """
    from sgs.skills.catalog import CATALOG  # 只读声明，不跑引擎、不进记录流

    draft = json.loads(_PROMPTS_JSON.read_text(encoding="utf-8"))
    assert draft, "prompts.json 是空表"
    window_keys = [key for key in draft if key.startswith("window:")]
    for key in window_keys:
        assert re.fullmatch(r"window:[A-Za-z_]+", key), f"窗口键不合形状：{key}"
    for key, entry in draft.items():
        if key.startswith("window:"):
            assert isinstance(entry.get("ask"), str), f"{key} 只有一句 ask（窗口没有步骤）"
            continue
        definition = CATALOG.get(key)
        assert definition is not None, f"prompts.json 的键不是真技能 id：{key}"
        known = set(getattr(definition, "step_requirements", None) or ())
        flow = getattr(definition, "flow", None)
        if flow is not None:
            known |= {step.key for step in flow.steps}
        steps = entry.get("steps") or {}
        assert steps, f"{key} 没有任何步骤模板"
        for step in steps:
            assert step in known, f"{key} 的步骤名 {step} 不在声明里：{sorted(known)}"


# ---------------------------------------------------------------------------
# 票 09（table-ux-overhaul）：自家手牌直选三例的静态判据
# ---------------------------------------------------------------------------


def test_the_own_zone_suit_cap_reads_the_pick_preview_instead_of_counting_suits() -> None:
    """票 15：自家手牌面的置灰 = **读预览回包的** ``disabled``，前端**零花色推导**。

    行为归 `ui_smoke.mjs`（`U-YS-01a..e` + `U-YS-02`），这里钉结构。票 09 的止损
    （`candidates.js:ownZoneSuitTaken` + `reveal.js:suitSlotState`）在本票**退役**，
    故这四条同时成立：

    - `ownZoneSuitTaken` 在 `static/` 里**一处都不剩**，`max_per_suit` / `suitSlotState`
      这三个自家区域文件里也不再出现（否则就是"前端又数了一遍花色"）；
    - 判据只有一处实现：`candidates.js:ownPickSlotDisabled`，读预览回包的
      `ownPickPreview.disabled`（服务端现算的 `slot:N` 禁用集）；
    - 两个消费者共用它：`card-face.js:cardFace`（手牌置灰）与 `options.js:toggleSlotPick`
      （拒点——置灰不能只在样式上）；
    - **fail-closed**：没有当前这一问的回包（还没回来 / 失败）⇒ 一律 `true`（点不动），
      **不许**退回"全都点得动"（`spec §6` 不变量 5）。这条与前者是同一函数的两个分支，
      故本断言同时是"别在这里长出第二份规则"的闸门。
    """
    static_dir = STATIC_DIR
    candidates_all = (static_dir / "candidates.js").read_text(encoding="utf-8")
    candidates = _strip_js_comments(candidates_all)
    card_face = _strip_js_comments((static_dir / "card-face.js").read_text(encoding="utf-8"))
    options = _strip_js_comments((static_dir / "options.js").read_text(encoding="utf-8"))

    # ① 止损一处都不剩：三个文件的**源码**里没有花色推导的入口。
    for name in ("candidates.js", "card-face.js", "options.js"):
        source = _strip_js_comments((static_dir / name).read_text(encoding="utf-8"))
        assert "ownZoneSuitTaken" not in source, f"{name} 还留着票 09 的止损判据"
        assert "max_per_suit" not in source, (
            f"{name} 还在读 spec.max_per_suit（前端不许自己推导花色上限）"
        )
        assert "suitSlotState" not in source, (
            f"{name} 还在数花色（`suitSlotState` 是涉猎 / 两行观看手牌那一份，不是自家手牌面）"
        )

    # ② 唯一判据读的是**回包**：`disabled` 是服务端现算的 `slot:N` 集合。
    disabled = _js_function(candidates, "ownPickSlotDisabled")
    assert "ownPickPreviewEnabled(pending)" in disabled, f"先在通道之外不拦：{disabled}"
    assert "ownPickPreview.disabled" in disabled, f"读的是预览回包的禁用集：{disabled}"
    assert "`slot:${index}`" in disabled or "slot:${index}" in disabled, (
        f"回包与请求同一套文本口径（slot:N）：{disabled}"
    )
    assert "state.picks.indexOf(index) >= 0" in disabled, (
        f"已选的槽位恒可点（再点 = 取消，否则退不出来）：{disabled}"
    )
    assert "return true" in disabled, (
        f"fail-closed：没有当前这一问的回包就是「点不动」：{disabled}"
    )

    # ③ 两个消费者共用同一条判据（置灰与拒点同源）。
    face = _js_function(card_face, "cardFace")
    assert "ownPickSlotDisabled(pending, slotIndex)" in face, f"手牌置灰读同一条判据：{face}"
    assert "taken" in face, face
    toggle = _js_function(options, "toggleSlotPick")
    assert "ownPickSlotDisabled(pending, index)" in toggle, (
        f"拒点读同一条判据（置灰不能只在样式上）：{toggle}"
    )

    # ④ 预览客户端是票 11 那一套姿态：去抖 + 版本号 + 墙钟超时 + 失败话术。
    for literal in (
        "OWN_PICK_PREVIEW_DEBOUNCE_MS",
        "OWN_PICK_PREVIEW_TIMEOUT_MS",
        "OWN_PICK_PREVIEW_ERROR",
        "ownPickPreview.version",
        "ownPickPreview.retryAt",
    ):
        assert literal in candidates, f"预览客户端缺 {literal}（去抖 / 版本号 / 超时 / 重问）"
    schedule = _js_function(candidates, "ownPickPreviewSchedule")
    assert "answers_seq: seq" in schedule and "picks:" in schedule, (
        f"请求体 = 询问序号 + 已选槽位（没有 skill_id）：{schedule}"
    )
    assert "setTimeout" in schedule, f"变化要**去抖**，不是点一下就发：{schedule}"
    request = _js_function(candidates, "requestOwnPickPreview")
    assert "ownPickPreview.version !== version" in request, (
        f"过期的回包一律丢弃（版本号只增）：{request}"
    )

    # ⑤ 通道 = 载荷的 `pick_preview`（键的缺席是保证：合成 / 旧载荷逐行为不变），
    #    且只服务**多张**的自己区域面（单张面点一张即提交，没有"凑组合"可算）。
    supported = _js_function(candidates, "ownPickPreviewSupported")
    assert "pick_preview === true" in supported, f"读服务端的能力声明：{supported}"
    enabled = _js_function(candidates, "ownPickPreviewEnabled")
    assert "isOwnZonePick(pending)" in enabled and "isOwnHandSinglePick(pending)" in enabled, (
        f"只服务多张的自己区域面：{enabled}"
    )


def test_the_own_zone_direct_pick_shape_is_one_predicate_without_a_dialog_deadlock() -> None:
    """票 09 ①②：直选判据与亮牌否决共用**同一份形状**，且否决不读 `stepDialogKind`。

    - `ownZoneSlotsVisible` 是形状的唯一实现（槽位全在应答者自己的手牌 / 装备区、牌面可见），
      `isOwnZonePick` 与 `isRevealStep` 的否决都调它；
    - 它**不许**读 `stepDialogKind`：那个函数会调亮牌判据，读它会绕成死循环（本文件读源码钉死）；
    - 亮牌否决另加一条 `ownHandSlotsKnown`：面里的牌必须在**本人手牌快照**里——【遗计】/
      【从讨】的观看授予也把牌摆在 `zone:"hand"` 的可见槽上（那几张牌不在手里），
      它们必须继续开亮牌窗；
    - 否决排在 `pending.dialog === DIALOG_KINDS.reveal` **之前**（排在后面等于不否决）。
    """
    candidates = _strip_js_comments((STATIC_DIR / "candidates.js").read_text(encoding="utf-8"))
    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))

    shape = _js_function(candidates, "ownZoneSlotsVisible")
    assert "SELECT_CARDS" in shape, shape
    assert "stepDialogKind" not in shape, (
        f"形状判据不许读弹窗种类（会被亮牌判据反过来调用 ⇒ 死循环）：{shape}"
    )
    assert "slot.card" in shape, f"牌面可见是判据的一半：{shape}"

    own_pick = _js_function(candidates, "isOwnZonePick")
    assert "ownZoneSlotsVisible(pending)" in own_pick, (
        f"直选判据复用同一份形状（不再自己抄一遍槽位循环）：{own_pick}"
    )

    known = _js_function(candidates, "ownHandSlotsKnown")
    assert "ownZoneSlotsVisible(pending)" in known, known
    assert "self_hand" in known, f"「已经在我手里」才是「不是观看授予」的事实依据：{known}"

    reveal = _js_function(modal, "isRevealStep")
    assert "ownHandSlotsKnown(pending)" in reveal, (
        f"亮牌判据要有对称否决（旧载荷 / 合成载荷兜底）：{reveal}"
    )
    assert reveal.index("ownHandSlotsKnown(pending)") < reveal.index(
        "pending.dialog === DIALOG_KINDS.reveal"
    ), f"否决必须排在模板标记之前，否则等于不否决：{reveal}"


# ---------------------------------------------------------------------------
# 表体重建判据 ↔ `applyLiveDelta` 的 delta 分支同步（table-ux-overhaul 票 01 的评审 R4）
#
# `recordTouchesTableView`（回放期"这一条记录要不要整桌重建"）是一个**负判据**：
# `NON_TABLE_DELTAS` 只列"不写快照"的那几类，其余 delta 一律 `true`。它和
# `applyLiveDelta` 的分支是同一件事的两面（"有没有派生进 live view"），但两边没有共享
# 代码——正确性此前只靠 `recordTouchesTableView` 的注释（"那边没有分支的 delta 就改不了
# 快照"）。本测试把两侧与**服务端**的 delta 闭集对起来：多一类 delta 而它不在任何一侧
# ⇒ 红（要么补 live 派生 + 加进 NON_TABLE，要么登记成"只触发保守重建"）。
# ---------------------------------------------------------------------------

_LIVE_DELTA_BRANCH = re.compile(r'record\.delta_type\s*(?:===|!==)\s*"(?P<name>[a-z_]+)"')
"""`applyLiveDelta` 函数体里的 ``record.delta_type === "x"`` / ``!==`` 比较。"""

_NON_TABLE_BLOCK = re.compile(r"const NON_TABLE_DELTAS = new Set\(\[(?P<body>.*?)\]\);", re.S)
_NON_TABLE_ENTRY = re.compile(r'"(?P<name>[a-z_]+)"')

_SERVER_DELTA_TYPE = re.compile(r'delta_type: Literal\["(?P<name>[a-z_]+)"\]')
"""服务端 delta 类型的**闭集**（`src/sgs/state/deltas.py` 的判别字段声明）。"""

REBUILD_ONLY_DELTAS = frozenset(
    {"skill_gain", "skill_lose", "skill_suppress", "skill_level_change"}
)
"""**只触发保守重建**的 delta：技能三态（获得 / 失去 / 失效）与技能等级变化不从 delta 派生。

`applyLiveDelta` 的口径是"不可派生的字段一律不猜"（技能可用性只在快照里），故这四条既不
进 `NON_TABLE_DELTAS`（它们**要**重建）、也没有 live 分支；其余 delta 必须二选一地落在
`applyLiveDelta`（派生进 live view）或 `NON_TABLE_DELTAS`（不写快照，纯展示）里。

`skill_level_change`（bingshi-shi-zhonghui 票 05）与技能三态同一族：等级是**技能条目**
上的只读字段，由服务端 `seat_skill_display` / `build_skills` 每帧现算、随快照整份重建；
在 JS 里派生它等于把"这条技能几级"做成第二份真源（而且前端拿不到 `level_max`），故按
"登记为只重建"处理 —— 与 `skill_gain` / `skill_lose` 完全同一条纪律。
"""


def _live_delta_branches() -> set[str]:
    """`session.js:applyLiveDelta` 认得的 delta 类型（只扫**函数体**，不扫整个文件）。"""
    text = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    assert "function applyLiveDelta(" in text
    body = text.split("function applyLiveDelta(", 1)[1].split("\nfunction ", 1)[0]
    names = {match.group("name") for match in _LIVE_DELTA_BRANCH.finditer(body)}
    assert names, "没扫到 applyLiveDelta 的任何 delta 分支（扫描失效）"
    return names


def _non_table_deltas() -> set[str]:
    """`session.js:NON_TABLE_DELTAS` 的分类（"不写快照"的 delta 类型）。"""
    text = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    block = _NON_TABLE_BLOCK.search(text)
    assert block is not None, "session.js 里找不到 `const NON_TABLE_DELTAS = new Set([...]);`"
    names = {match.group("name") for match in _NON_TABLE_ENTRY.finditer(block.group("body"))}
    assert names, "NON_TABLE_DELTAS 是空的（分类失效）"
    return names


def _server_delta_types() -> set[str]:
    """服务端 delta 类型的闭集（改 `state/deltas.py` 加一类 ⇒ 这里自动跟着变）。"""
    from sgs.state import deltas as deltas_module

    text = Path(deltas_module.__file__).read_text(encoding="utf-8")
    names = {match.group("name") for match in _SERVER_DELTA_TYPE.finditer(text)}
    assert len(names) >= 15, f"只扫到 {len(names)} 类 delta；扫描疑似失效"
    return names


def test_the_delta_kinds_apply_live_delta_handles_and_non_table_deltas_stay_in_sync() -> None:
    """每一类服务端 delta 都必须落在"派生进 live view"或"不写快照"里（或登记为只重建）。

    新增一类 delta 而两侧都没登记 ⇒ 回放期它会被当成"要重建的表体记录"白重建一次（性能
    问题），或者更糟：以为它不写快照却其实要写。判据是**三集合的划分**，不是逐个对照。
    """
    handled = _live_delta_branches()
    non_table = _non_table_deltas()
    server = _server_delta_types()

    assert handled.isdisjoint(non_table), (
        "同一类 delta 既派生进 live view、又被标成「不写快照」（自相矛盾）："
        f"{sorted(handled & non_table)}"
    )
    assert handled.isdisjoint(REBUILD_ONLY_DELTAS)
    assert non_table.isdisjoint(REBUILD_ONLY_DELTAS)
    assert REBUILD_ONLY_DELTAS <= server, (
        "登记成只重建的 delta 在服务端已不存在（改名 / 删类后忘了同步这张名单）："
        f"{sorted(REBUILD_ONLY_DELTAS - server)}"
    )

    uncovered = server - handled - non_table - REBUILD_ONLY_DELTAS
    assert not uncovered, (
        "这些 delta 类型既不在 `applyLiveDelta` 的分支里、也不在 `NON_TABLE_DELTAS` 里"
        f"（新加一类 delta 时两侧都要想清楚）：{sorted(uncovered)}\n"
        "· 它改快照 ⇒ 在 `applyLiveDelta` 里加分支（回放期逐事件画出来）；\n"
        "· 它只做展示（舞台 / 弹窗）⇒ 加进 `NON_TABLE_DELTAS`；\n"
        "· 它不可派生（如技能三态）⇒ 登记进本文件的 `REBUILD_ONLY_DELTAS` 并写理由。"
    )
    ghosts = handled - server
    assert not ghosts, (
        f"`applyLiveDelta` 里有服务端不存在的 delta 分支（改名 / 删类后忘了改前端）：{sorted(ghosts)}"
    )
    dead = non_table - server
    assert not dead, f"`NON_TABLE_DELTAS` 里有服务端不存在的 delta 类型：{sorted(dead)}"


# ---------------------------------------------------------------------------
# table-ux-overhaul 票 18：五谷亮牌面——目标条在正文流里 + `renderReveal` 是唯一渲染器
# ---------------------------------------------------------------------------

_REVEAL_JS = STATIC_DIR / "reveal.js"
_MODAL_JS = STATIC_DIR / "modal.js"
_SESSION_JS = STATIC_DIR / "session.js"

# 亮牌正文里"被拿走的牌 / 目标条"这两类节点的全部写点（属性 / 类名 / 文案）。
_REVEAL_PAINT_MARKERS = ("taken-by", "reveal-targets", "reveal-target ", "data-taken-by")


def test_render_reveal_is_the_only_painter_of_taken_badges_and_the_target_bar() -> None:
    """`renderReveal` 是亮牌唯一的渲染器：没有第二份"taken 徽标 / 目标条"实现（票 18）。

    票面的约束是"每个新输入都用**同一份**渲染器重画"，不是再写一条"谁拿了牌"的判据。
    这里按**写点**钉：`taken-by` / `reveal-targets` / `data-taken-by` 这些节点只在
    `reveal.js` 里被创建，且都在 `renderReveal` 的正文里；别的脚本只许读（选择器 / 测试）。
    """
    for name in ("modal.js", "session.js", "pending.js", "options.js", "table.js"):
        source = _strip_js_comments((STATIC_DIR / name).read_text(encoding="utf-8"))
        for marker in _REVEAL_PAINT_MARKERS:
            assert marker not in source, (
                f"{name} 里出现了亮牌节点的第二份写点 `{marker}`——"
                "被拿走的牌 / 目标条只许由 reveal.js:renderReveal 画"
            )
    reveal = _strip_js_comments(_REVEAL_JS.read_text(encoding="utf-8"))
    render = _js_function(reveal, "renderReveal")
    for marker in ("taken-by", "reveal-targets", "data-taken-by"):
        assert marker in render, f"renderReveal 才是唯一的写点，缺 `{marker}`"
    assert reveal.count('className = "taken-by"') == 1, "taken 徽标只许有一份实现"
    assert reveal.count('className = "reveal-targets"') == 1, "目标条只许有一份实现"


def test_the_view_level_harvest_channel_is_repainted_but_never_resets_the_selection() -> None:
    """服务端 D 方案（票 18）的前端接线：`view.harvest` 变了就重画，**不**清本地选择。

    判据只看三件事：
      - `revealData` 优先读视图级 `view.harvest`（同一份派生，链键一致才认）；
      - 空转轮询有一个专门的重画口（`applyIdleHarvest` → `repaintRevealFromHarvest`），
        它走同一条 `renderReveal`，且**不调用** `resetSelection`；
      - 链键对不上（别的模板 / 别的局）就拒绝动手。
    """
    reveal = _strip_js_comments(_REVEAL_JS.read_text(encoding="utf-8"))
    data = _js_function(reveal, "revealData")
    assert "viewHarvestState(pending) || own" in data, (
        f"视图级 harvest 是优先来源（询问载荷兜底）：{data}"
    )
    view_harvest = _js_function(reveal, "viewHarvestState")
    assert "state.view" in view_harvest and "harvest.key" in view_harvest, (
        f"链键不一致时必须不认（不猜链）：{view_harvest}"
    )
    session = _strip_js_comments(_SESSION_JS.read_text(encoding="utf-8"))
    idle = _js_function(session, "applyIdleHarvest")
    assert "repaintRevealFromHarvest" in idle
    assert "resetSelection" not in idle, "空转重画不许清本地选择（与 applyIdleRepaint 同一条纪律）"
    assert "applyIdleHarvest(body)" in _js_function(session, "poll"), (
        "空转轮询必须接上视图级五谷状态的重画口"
    )
    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))
    repaint = _js_function(modal, "repaintRevealFromHarvest")
    assert "renderReveal(" in repaint, "重画必须走唯一的渲染器 renderReveal"
    assert "state.dialog.key !== `reveal:${harvest.key}`" in repaint, (
        f"链键对不上（别的模板 / 别的局）就拒绝动手：{repaint}"
    )
    assert "resetSelection" not in repaint, "重画不许清本地选择"


# ---------------------------------------------------------------------------
# shan-baozuoci 票 05：技能外观组件（化身）的固定尺寸与两条滑块
# ---------------------------------------------------------------------------


def test_the_avatar_appearance_script_is_listed_right_after_the_dialog_shell() -> None:
    """组件脚本排在 `modal.js` **之后**：询问弹窗按载荷选面时要调它的渲染器。

    `index.html` 的 `<script src>` 顺序是脚本清单的唯一真源；这里只钉**相邻关系**
    （`modal.js` → `avatar-appearance.js` → `hero-detail.js`），不重抄整张清单。
    """
    srcs = _script_srcs()
    assert "avatar-appearance.js" in srcs, f"外观组件的脚本不在清单里：{srcs}"
    at = srcs.index("avatar-appearance.js")
    assert srcs[at - 1] == "modal.js", "外观组件紧跟 modal.js（询问弹窗的选面点在这里）"
    assert srcs[at + 1] == "hero-detail.js", "外观组件排在 hero-detail.js 之前（检视窗族相邻）"


# ---------------------------------------------------------------------------
# M7 票 20：剧本开局页三态是**增量**一段，坏档那行是**红字**
# ---------------------------------------------------------------------------


_LOBBY_TOOL_KEYS = ("btn-lobby-script", "btn-lobby-pool", "btn-lobby-runs")
"""开局页常驻工具行的三颗入口键（剧本 / 将池预设 / 录像；位置永不变）。"""

_LOBBY_WINDOW_PANELS = {
    "script": "script-panel",
    "pool": "hero-pool-panel",
    "runs": "run-list",
}
"""三颗工具键各自搬进窗口的那块面板（id 一个都不许改名：票 20 的判据与烟测以它们为锚点）。"""

_LOBBY_WINDOW_SIZES = {"script": "S", "pool": "L", "runs": "M"}
"""三扇窗的档位（spec A2 的三档字面尺寸；确认框仍是默认 S）。"""


def _lobby_toolrow_html(html: str) -> str:
    """工具行那一段（`#lobby-toolrow` → 正文两栏 `#lobby-body` 之前）。"""
    return html[html.index('id="lobby-toolrow"'):html.index('id="lobby-body"')]


_LOBBY_HERO_HTML = """\
<section id="lobby-hero" class="panel lobby-herohead" aria-label="我的武将">
        <div class="herocard-head">
          <span id="lobby-hero-kingdom" class="kingdom"></span>
          <span id="lobby-hero-name" class="lobby-hero-name">—</span>
          <span id="lobby-hero-hp-label" class="tag"></span>
          <span id="lobby-hero-hp" class="lobby-hp" aria-label="体力点"></span>
        </div>
        <p id="lobby-hero-hint" class="herocard-sub dim"></p>
      </section>"""
"""`#lobby-hero` 的冻结 markup（hero-portraits 票 02 的硬约束：**用户明令一个字不动**）。

它不是"又一个快照"：上格与下格的分工（spec §3.1 / 裁决 §7①）就是「上格原样、布局只在下格
做」。冻结成字面量之后，谁再顺手重排上格都会红——要改先改这条约束本身。
"""


def _lobby_row_bounds(html: str) -> tuple[int, int]:
    """`index.html` 里 `<div class="lobby-row">` 的 [start, end) 区间（按 div / section 配平）。"""
    start = html.index('<div class="lobby-row">')
    depth = 0
    for match in re.finditer(r"<(/?)(div|section)\b[^>]*>", html[start:]):
        depth += -1 if match.group(1) else 1
        if depth == 0:
            return start, start + match.end()
    raise AssertionError("index.html 里的 `.lobby-row` 没有闭合")


def test_the_lobby_panels_open_in_the_shared_window_shell() -> None:
    """三颗工具键各自以 S / L / M 打开**同一扇**面板窗（spec A2 / 票 03 §2）。

    判据分三段：

    1. 三个面板 id 都还在，且都在**所有 `<main>` 之外**（窗壳的姿势：不随哪个 view 的显隐
       被一起藏掉）；也**不**落进牌桌视图与回放视图之间（烟测两处字符串切片的锚点）；
    2. 三颗键挂**同一份档位表**：`LOBBY_WINDOWS` 里三条尺寸是字面 `"S"` / `"L"` / `"M"`，
       `lobby.js` 里只有**一个** `panelOpen(` 调用点（不新造第二套模态）；
    3. `#script-confirm` 仍是**唯一**那扇窗（`id="script-confirm"` 与 `role="dialog"` 各只有
       一份），三块由工具行三键打开（每颗键各开自己那一扇）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    last_main = html.rindex("</main>")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    between = html[table_start:replay_start]

    for kind, panel_id in _LOBBY_WINDOW_PANELS.items():
        at = html.index(f'id="{panel_id}"')
        assert at > last_main, (
            f"`#{panel_id}` 必须住在所有 `<main>` 之外（{kind} 窗的内容是搬过去的）"
        )
        assert f'id="{panel_id}"' not in between, (
            f"`#{panel_id}` 不许落进牌桌视图与回放视图之间（烟测切片的锚点在那里）"
        )
    assert html.count('id="script-confirm"') == 1, "全局面板窗只有一份壳（`#script-confirm`）"
    assert html.count('id="script-confirm-window"') == 1, "只有一扇 `.pw`"
    stash_html = re.sub(
        r"<!--.*?-->", "",
        html[html.index('id="lobby-window-stash"'):html.index('id="script-confirm-backdrop"')],
        flags=re.S,
    )
    assert 'role="dialog"' not in stash_html and "aria-modal" not in stash_html, (
        "三块只是窗的**内容**：不许自己再声明一扇模态（R2：沿用既有壳，不新造第二套）"
    )

    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    table = re.search(r"const LOBBY_WINDOWS = \{(?P<body>.*?)\n\};", lobby_js, re.S)
    assert table is not None, "lobby.js 里找不到三扇窗的档位表 `LOBBY_WINDOWS`"
    for kind, size in _LOBBY_WINDOW_SIZES.items():
        entry = re.search(rf"\b{kind}:\s*\{{(?P<entry>[^}}]*)\}}", table.group("body"))
        assert entry is not None, f"档位表里缺 {kind} 那一扇：{table.group('body')}"
        assert re.search(rf'size:\s*"{size}"', entry.group("entry")), (
            f"{kind} 窗的档位必须是字面 \"{size}\"：{entry.group('entry')}"
        )
        assert re.search(rf'panel:\s*"{_LOBBY_WINDOW_PANELS[kind]}"',
                         entry.group("entry")), (
            f"{kind} 窗搬的是 `#{_LOBBY_WINDOW_PANELS[kind]}`：{entry.group('entry')}"
        )
    assert lobby_js.count("panelOpen(") == 1, (
        "三扇窗共用同一个 `panelOpen` 调用点（单槽位不叠；不新造第二套模态）"
    )
    for kind in _LOBBY_WINDOW_SIZES:
        assert re.search(
            rf'on\("btn-lobby-{kind}",\s*\(\)\s*=>\s*openLobbyWindow\("{kind}"\)\)', lobby_js
        ), f"工具行的「{kind}」键必须打开自己那一扇窗"
    assert re.search(r'on\("btn-pool-open",\s*\(\)\s*=>\s*openLobbyWindow\("pool"\)\)', lobby_js), (
        "将池面板里要有「打开将池预设」的第二个入口（同一扇窗）"
    )
    stash = html.index('id="lobby-window-stash"')
    assert last_main < stash < html.index('id="script-confirm"'), (
        "三块窗内容住在寄存格里：所有 `<main>` 之后、窗壳之前"
    )
    assert stash < html.index('id="script-panel"') < html.index('id="hero-pool-panel"'), (
        "寄存格里按 剧本 / 将池 / 录像 的顺序放三块"
    )


# ---------------------------------------------------------------------------
# ui-one-screen 票 04：将池预设窗（spec A6 / A6b、§8 R3–R5）
# ---------------------------------------------------------------------------

_POOL_KINGDOM_KEYS = ("wei", "shu", "wu", "qun", "shen", "mo")
"""势力枚举值的界面顺序（= `KINGDOM_LABELS` 的键序；中文标签全仓只有那一张表）。"""

_POOL_KINGDOM_LABELS = ("魏", "蜀", "吴", "群", "神", "魔")
"""那六个汉字：**不许**出现在窗口的静态 markup 里（标签由 `lobby.js` 按表填）。"""

def _pool_panel_html(html: str) -> str:
    """将池窗那一块（`#hero-pool-panel` → 下一块 `#run-list` 之前，注释也留着判）。"""
    start = html.index('id="hero-pool-panel"')
    return html[start:html.index('id="run-list"', start)]


def _lobby_js_function(name: str) -> str:
    """按名字取 `lobby.js` 里一个函数的正文（含函数头；大括号配平后闭合）。"""
    text = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    start = text.index(f"function {name}(")
    depth = 0
    for at in range(text.index("{", start), len(text)):
        if text[at] == "{":
            depth += 1
        elif text[at] == "}":
            depth -= 1
            if depth == 0:
                return text[start:at + 1]
    raise AssertionError(f"lobby.js 里 {name} 的函数体没有闭合")


def test_the_script_lobby_panel_is_an_increment_inside_the_lobby_page() -> None:
    """spec §4「开局页增量叠加」——票 03 推翻了它的**前提**：三块不再排在开局页正文里。

    保留的 judgement 一条都不放宽：既有三块一个都没删（三个 id 都在）、`#script-panel`
    不在牌桌视图与回放视图之间、坏档 / 撞旧档的五个挂载点都还在、`script-lobby.js` 仍在
    脚本清单里且 `main.js` 最后。新的判据：三块由**工具行三键**打开，窗壳住在
    `#view-lobby` 之后（`#lobby-window-stash` 在所有 `<main>` 之外）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    lobby_start = html.index('id="view-lobby"')
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    last_main = html.rindex("</main>")

    # 既有三块一个都没删：三个 id 都还在，且都搬到了所有 `<main>` 之外。
    panel_positions = {}
    for kind, panel_id in _LOBBY_WINDOW_PANELS.items():
        panel_positions[kind] = html.index(f'id="{panel_id}"')
        assert panel_positions[kind] > last_main, (
            f"`#{panel_id}` 属于窗壳区（所有 `<main>` 之外），不许留在页面视图里"
        )
    assert panel_positions["script"] < panel_positions["pool"] < panel_positions["runs"], (
        f"寄存格里三块的顺序：{panel_positions}"
    )
    assert last_main > lobby_start, "窗壳区在 `#view-lobby` 之后"

    # 位置纪律：不插在牌桌视图与回放视图之间（烟测有两处字符串切片以那两个 id 为锚点）。
    between = html[table_start:replay_start]
    assert "script-panel" not in between and "script-confirm" not in between
    for needle in ('id="script-confirm"', 'id="script-confirm-backdrop"',
                   'id="script-broken-reason"', 'id="btn-script-restore"',
                   'id="btn-script-discard"'):
        assert needle in html, f"坏档 / 撞旧档的修复面缺挂载点：{needle}"

    # 三块由工具行三键打开：键在开局页的工具行里，每颗各开自己那一扇。
    toolrow = _lobby_toolrow_html(html)
    for key in _LOBBY_TOOL_KEYS:
        assert f'id="{key}"' in toolrow, f"工具行缺入口键 `#{key}`"
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    for kind in _LOBBY_WINDOW_PANELS:
        assert re.search(
            rf'on\("btn-lobby-{kind}",\s*\(\)\s*=>\s*openLobbyWindow\("{kind}"\)\)', lobby_js
        ), f"`#btn-lobby-{kind}` 必须把 `#{_LOBBY_WINDOW_PANELS[kind]}` 搬进窗"

    srcs = _script_srcs()
    assert "script-lobby.js" in srcs, f"剧本开局页的脚本不在清单里：{srcs}"
    at = srcs.index("script-lobby.js")
    assert srcs[at - 1] == "lobby.js", "剧本开局页与 lobby.js 同属开局页，紧挨它加载"
    assert srcs[-1] == "main.js", "wireScriptLobby() 在 main.js 末尾调，故清单仍是 main.js 最后"


# ---------------------------------------------------------------------------
# M7 票 21：棋盘视图 + **共用**节点图渲染器（D26：节点图只有一份画法）
# ---------------------------------------------------------------------------

_BOARD_JS = STATIC_DIR / "script-board.js"
"""棋盘与编辑器共用的节点图渲染器（唯一一份）。"""

_BOARD_LIBRARY_FIXTURE = (
    REPO_ROOT / "tests" / "support" / "fixtures" / "script-board-library.json"
)
"""烟测棋盘进料：五类房间 + 两个入口 / 两个出口 + 两个 Boss + 一条死路。"""


def test_the_script_board_view_sits_after_the_replay_view() -> None:
    """spec §4「位置纪律」：棋盘视图在回放视图**之后**，绝不插在牌桌与回放之间。

    烟测有两处字符串切片以牌桌视图 / 回放视图那两个 `main` 的 id 为锚点，故连注释里都不
    写它们的字面量——这里断言的是**结构**位置，与烟测的 `M7-21a` / `M7-21b` 同源。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    board_start = html.index('id="view-script-board"')

    assert replay_start < board_start, "棋盘视图必须排在回放视图之后（位置纪律）"
    between = html[table_start:replay_start]
    assert "script-board" not in between, (
        "棋盘的节点不许插在牌桌视图与回放视图之间（两处字符串切片断言的锚点在那里）"
    )

    for needle in (
        'id="script-board-graph"',
        'id="script-node-card"',
        'id="script-board-error"',
        'id="btn-script-board-refresh"',
        'id="btn-script-board-exit"',
        'id="script-board-nav-lobby"',
    ):
        assert needle in html, f"棋盘视图缺挂载点：{needle}"

    srcs = _script_srcs()
    assert "script-board.js" in srcs, f"节点图渲染器不在脚本清单里：{srcs}"
    at = srcs.index("script-board.js")
    assert srcs[at - 1] == "script-lobby.js", (
        "棋盘脚本紧挨剧本开局页（同一张票族、同为 M7 前端；棋盘的入口由开局页的开档 / 继续接上）"
    )
    assert srcs[-1] == "main.js", "wireScriptBoard() 在 main.js 的 wire() 里调，清单仍是 main.js 最后"


def test_the_node_graph_renderer_has_exactly_one_implementation() -> None:
    """D26：节点图（图标 + 标题 + SVG 连线 + 边条件标签）**只有一份实现**。

    三条机械判据（实现者选的是「唯一导出名 + 唯一画法」这一种可核写法）：

    1. `scriptGraphRender` 在整个 `static/*.js` 里只**定义**一次，且定义在
       `script-board.js`——票 25 的编辑器只能调同一个全局名；
    2. **节点图的**连线画法只有一处：连线元素带 `class="edge script-edge"`（2026-12-02 起
       照原型画成二次贝塞尔 `<path>`；座位卡上那些 16×16 的禁止角标也画 `<line>`，不属于
       节点图，故判据认的是这个类名，不是元素类型），它在整个目录里恰好出现一次、且就住在
       这份渲染器里；
    3. 棋盘自己的渲染口调用这个入口（定义之外至少还有一处调用），不是"长得像"。
    """
    assert _BOARD_JS.exists(), f"缺少共用渲染器脚本：{_BOARD_JS}"

    definitions: dict[str, int] = {}
    graph_edge_owners: list[str] = []
    svg_root_owners: list[str] = []
    for path in sorted(STATIC_DIR.glob("*.js")):
        text = path.read_text(encoding="utf-8")
        count = text.count("function scriptGraphRender(")
        if count:
            definitions[path.name] = count
        if "edge script-edge" in text:
            graph_edge_owners.append(path.name)
        if "script-graph-svg" in text:
            svg_root_owners.append(path.name)

    assert definitions == {"script-board.js": 1}, (
        "节点图渲染入口必须只有一处定义、且在 script-board.js 里："
        f"{definitions}"
    )
    assert graph_edge_owners == ["script-board.js"], (
        "节点图的连线只能有一份画法（`class=\"edge script-edge\"` 的连线元素）："
        f"{graph_edge_owners}"
    )
    assert svg_root_owners == ["script-board.js"], (
        f"节点图的 SVG 根也只能由这份渲染器出：{svg_root_owners}"
    )
    renderer = _BOARD_JS.read_text(encoding="utf-8")
    assert renderer.count("edge script-edge") == 1, (
        "连线绘制在 script-board.js 里也应只有一处（实得 "
        f"{renderer.count('edge script-edge')} 处）"
    )
    assert renderer.count("function scriptGraphEdgeMarkup(") == 1, (
        "连线 + 条件标签只有一个画法函数（`scriptGraphEdgeMarkup`）"
    )
    assert renderer.count("scriptGraphEdgeMarkup(") == 2, (
        "`scriptGraphEdgeMarkup` 只该在定义处与 `scriptGraphRender` 的调用处各出现一次"
    )
    assert renderer.count("scriptGraphRender(") >= 2, (
        "棋盘渲染口必须调用共用入口（定义之外还要有调用点）——否则它可能是第二份画法"
    )
    assert '"use strict";' in renderer, "新脚本必须是经典严格脚本（首条语句由清单用例钉）"
    assert not re.search(r"^\s*(?:import|export)\b", renderer, re.M), (
        "不得使用 ESM：本仓只允许按 index.html 顺序加载的普通脚本"
    )


def test_the_board_smoke_library_is_a_valid_script_library() -> None:
    """烟测的棋盘进料必须过**真**库校验器：否则烟测红在 400 上，看不出是布局还是进料坏了。

    同时钉住烟测要的那几个结构事实：五类房间各至少一次、两个入口、两个出口、两个 Boss、
    一条死路（col 2 的 e1 没有出边 ⇒ 结算它之后服务端给 `board_error`）、一条带标签条件的边。
    """
    from sgs.data import RoomKind, load_script_library
    from sgs.script.board import exit_nodes

    library = load_script_library(
        _BOARD_LIBRARY_FIXTURE.read_bytes(), file=str(_BOARD_LIBRARY_FIXTURE)
    )
    script = library.scripts[0]
    layer = script.layers[0]

    kinds = {library_room.kind for library_room in library.rooms}
    assert kinds == {
        RoomKind.STORY,
        RoomKind.ELITE,
        RoomKind.EVENT,
        RoomKind.SHOP,
        RoomKind.UNKNOWN,
    }, f"烟测要五类房间各至少一次：{kinds}"
    entries = [node for node in layer.nodes if node.col == 0]
    assert len(entries) == 2, f"烟测要两个入口（多入口的棋盘）：{entries}"
    assert len(exit_nodes(layer)) == 2, "烟测要多出口"
    bosses = [room for room in library.rooms if room.is_boss]
    assert len(bosses) == 2, "烟测要多 Boss"

    dead_ends = [
        node
        for node in layer.nodes
        if node.col != layer.grid.cols - 1
        and not any(edge.from_ == node.id for edge in layer.edges)
    ]
    assert [node.id for node in dead_ends] == ["e1"], (
        f"死路位必须是唯一的 e1（结算它之后 board_error 才有得看）：{dead_ends}"
    )
    conditional = [
        edge for edge in layer.edges if edge.requires.flags or edge.requires.not_flags
    ]
    assert [edge.to for edge in conditional] == ["d2"], (
        "边条件标签要有一条可断言的边（c2 → d2）"
    )


# ---------------------------------------------------------------------------
# M7 票 22：整备面（3×8 / 出战槽 / 遗物栏 / 铜钱）+ 结算弹窗 + 事件 / 商店 / 问号揭晓
# ---------------------------------------------------------------------------

_LOADOUT_JS = STATIC_DIR / "script-loadout.js"
"""整备面 + 结算 / 选择弹窗 + 三个节点面（票 22 的唯一实现文件）。"""


def _loadout_source() -> str:
    assert _LOADOUT_JS.exists(), "票 22 的脚本必须是单独一份（spec §4 的脚本表）"
    return _LOADOUT_JS.read_text(encoding="utf-8")


def _function_source(source: str, name: str) -> str:
    """截出 `function <name>(…) { … }` 的那一段（缩进 / 行尾按源码原样）。"""
    start = source.index(f"function {name}(")
    end = source.index("\n}", start)
    return source[start:end]


def _const_array_source(source: str, name: str) -> str:
    """截出 `const <name> = [ … ];` 的那一段（逐条登记的映射表要靠它读条目）。"""
    start = source.index(f"const {name} = [")
    end = source.index("\n];", start) + 3
    return source[start:end]


def test_the_script_loadout_script_is_listed_right_after_the_board_renderer() -> None:
    """脚本清单的唯一真源仍是 `index.html`：整备面紧挨棋盘（它读棋盘体的 `run` / `catalog`）。"""
    srcs = _script_srcs()
    assert "script-loadout.js" in srcs, f"整备面的脚本不在清单里：{srcs}"
    at = srcs.index("script-loadout.js")
    assert srcs[at - 1] == "script-board.js", "整备面紧跟棋盘（同一份棋盘体、同一张票族）"
    assert srcs[-1] == "main.js", "wireScriptLoadout() 在 main.js 末尾调，故清单仍是 main.js 最后"


class _TreeBuilder(HTMLParser):
    """把 `index.html` 收成一棵**只含标签与属性**的浅树（测试只需要结构，不要文本）。

    票 05 起棋盘页要判「两栏是不是同一个 flex 行里的兄弟」与「整备面是不是住在窗的挂载区」，
    这两条都是**结构**判据；字符串切片会把注释与相邻段落一起扫进来，判不出父子关系。
    """

    _VOID = {"input", "img", "br", "hr", "meta", "link", "source"}

    def __init__(self) -> None:
        super().__init__()
        self.root: dict = {"tag": "#root", "attrs": {}, "children": []}
        self.stack: list[dict] = [self.root]

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        node: dict = {"tag": tag, "attrs": dict(attrs), "children": []}
        self.stack[-1]["children"].append(node)
        if tag not in self._VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        # 自闭标签 / 未闭合段落不许把栈弄坏：向上找最近的同名开标签再截断。
        for at in range(len(self.stack) - 1, 0, -1):
            if self.stack[at]["tag"] == tag:
                del self.stack[at:]
                return


def _element(
    node: dict, *, element_id: str | None = None, class_name: str | None = None
) -> dict | None:
    """在树里按 id / 类名找**第一个**元素（深度优先，与 DOM 的查找口同序）。"""
    if element_id is not None and node["attrs"].get("id") == element_id:
        return node
    if class_name is not None and class_name in (node["attrs"].get("class") or "").split():
        return node
    for child in node["children"]:
        found = _element(child, element_id=element_id, class_name=class_name)
        if found is not None:
            return found
    return None


def _subtree_ids(node: dict) -> set[str]:
    """子树里所有静态 id（含根）。"""
    found = {node["attrs"]["id"]} if "id" in node["attrs"] else set()
    for child in node["children"]:
        found |= _subtree_ids(child)
    return found


_BOARD_HUD_IDS = (
    "script-board-main",
    "script-hud",
    "script-hud-coins",
    "script-hud-relic-count",
    "script-hud-equipped",
    "script-hud-relic-grid",
    "script-hud-actions",
)
"""棋盘页两栏与只读 HUD 的挂载点（票 05 的目标形状 / spec A7）。"""


def test_the_loadout_panel_lives_in_the_board_view_as_a_three_by_eight_grid() -> None:
    """整备面住在**面板窗的挂载区**（票 05 改的**唯一**前提）：24 格 = **4×6**、遗物栏 ≤6、铜钱 HUD。

    票 22 写这条时整备面还是 `#view-script-board` 正文里的一段；票 05 把它搬进面板窗
    （HUD 的「背包」键打开，M 档）。故这里**只换"住在哪"这个前提**——八个挂载点不再待在
    棋盘视图的 `<main>` 里，而是与节点面一起住在窗的寄存格 `#board-window-stash` 里
    （仍在**所有 `<main>` 之外**，与窗壳同一个姿势：不会随哪个 view 的显隐被藏掉）。
    judged 项（2026-12-02 改档）：`data-rows="6"` / `data-cols="4"` / CSS `repeat(4` /
    24 / 4 / 6 / 6 四个常量 / 出战徽标写法。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    board_start = html.index('id="view-script-board"')
    board_end = html.index("</main>", board_start)
    view = html[board_start:board_end]

    needles = (
        'id="script-loadout"',
        'id="script-loadout-grid"',
        'id="script-loadout-relics"',
        'id="script-loadout-coins"',
        'id="btn-script-loadout-close"',
        'id="btn-script-loadout-close-foot"',
        'id="script-face"',
        'data-rows="6"',
        'data-cols="4"',
    )
    for needle in needles:
        assert needle not in view, (
            f"票 05 起整备面 / 节点面不再住在棋盘视图正文里（改前提的唯一一条）：{needle}"
        )

    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    stash = _element(builder.root, element_id="board-window-stash")
    assert stash is not None, (
        "整备面 / 节点面要住在窗的寄存格 `#board-window-stash`（窗没开时的家）"
    )
    stash_ids = _subtree_ids(stash)
    for element_id in (
        "script-loadout",
        "script-loadout-grid",
        "script-loadout-relics",
        "script-loadout-coins",
        "btn-script-loadout-close",
        "btn-script-loadout-close-foot",
        "script-face",
    ):
        assert element_id in stash_ids, f"整备 / 节点面的挂载点缺件：{element_id}"
    for needle in ('data-rows="6"', 'data-cols="4"'):
        assert needle in html, f"整备面 4×6 的静态标注缺件：{needle}"
    assert html.index('id="board-window-stash"') > html.rindex("</main>"), (
        "寄存格仍在**所有 <main> 之外**（与窗壳同一个姿势；否则会被 display:none 的祖先藏掉）"
    )

    grid = _css_rule(".bag-grid")
    assert "repeat(4" in grid, f"24 格是 4 列 × 6 行（判据在 CSS 的这一行）：{grid}"

    source = _loadout_source()
    for needle in (
        "const SCRIPT_BACKPACK_SLOTS = 24;",
        "const SCRIPT_LOADOUT_COLS = 4;",
        "const SCRIPT_LOADOUT_ROWS = 6;",
        "const SCRIPT_RELIC_SLOTS = 6;",
        'scriptNode("span", "equip-badge", "出战")',
        # script-batch-2 票 02（ADR-041）：兵法槽的标记（格子是格子的标记，空格也画）。
        'scriptNode("span", "equip-badge bagua-badge", "兵法")',
        "function scriptLoadoutBagua()",
        "const bagua = scriptLoadoutBagua();",
    ):
        assert needle in source, f"整备面的机械常量 / 出战徽标写法变了：{needle}"


_BOARD_OVERRIDE_PROBE = r"""
import fs from "node:fs";
import vm from "node:vm";
const src = fs.readFileSync("tools/sgs_web/static/script-board.js", "utf8");
const context = vm.createContext({
  document: { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] },
  window: {}, console, Math, Number, String, Object, Array, JSON, Promise,
  setTimeout: () => 0, clearTimeout: () => {},
});
vm.runInContext(src, context, { filename: "script-board.js" });
const spec = {
  compact: true, width: 1280, height: 640, rows: 2, cols: 4,
  nodes: [
    { id: "a", row: 0, col: 0, current: true },
    { id: "b", row: 0, col: 1, available: true },
    { id: "c", row: 1, col: 1, available: true },
  ],
  edges: [{ from: "a", to: "b" }],
};
const compact = vm.runInContext(`scriptGraphLayout(${JSON.stringify(spec)})`, context);
const editor = vm.runInContext(`scriptGraphLayout(${JSON.stringify({ ...spec, compact: false, mode: "editor" })})`, context);
process.stdout.write(JSON.stringify({
  compactOverrides: (compact.overrides || []).map((row) => row.to),
  compactLines: compact.lines.length,
  editorOverrides: (editor.overrides || []).length,
}));
"""


def test_a_reachable_island_gets_a_gold_override_path() -> None:
    """2026-12-02：可达性覆盖不往图里加边——「可走但没有入边」的下一列孤岛画一条金色覆盖线。

    仙人指路 / 大雾迷途就是 `run.reach` 在棋盘上的形状：节点被放成 `available`，但边上
    没有它。判据：同一份 spec 下，compact 生成 1 条覆盖线（指向孤岛 `c`），编辑器 0 条。
    """
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "board_override_probe.mjs"
        probe.write_text(_BOARD_OVERRIDE_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)], cwd=REPO_ROOT, capture_output=True, text=True,
            timeout=60, check=False,
        )
    assert result.returncode == 0, f"覆盖路径探针失败：\n{result.stderr}\n{result.stdout}"
    data = json.loads(result.stdout)
    assert data["compactLines"] == 1, f"普通边仍是 1 条：{data}"
    assert data["compactOverrides"] == ["c"], f"孤岛 c 要有一条金色覆盖线：{data}"
    assert data["editorOverrides"] == 0, f"编辑器语境不画覆盖线：{data}"


_BOARD_MAP_FX_PROBE = r"""
import fs from "node:fs";
import vm from "node:vm";
const src = fs.readFileSync("tools/sgs_web/static/script-board.js", "utf8");
const context = vm.createContext({
  document: { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] },
  window: {}, console, Math, Number, String, Object, Array, JSON, Promise,
  setTimeout: () => 0, clearTimeout: () => {},
});
vm.runInContext(src, context, { filename: "script-board.js" });
const base = {
  compact: true, width: 1280, height: 640, rows: 2, cols: 4,
  nodes: [
    { id: "a", row: 0, col: 0, current: true },
    { id: "b", row: 0, col: 1, available: true },
    { id: "c", row: 1, col: 1, available: true },
  ],
  edges: [{ from: "a", to: "b" }],
};
const layout = (mapFx, extra) => vm.runInContext(
  `scriptGraphLayout(${JSON.stringify({ ...base, ...(extra || {}), mapFx })})`, context,
);
const markup = (spec) => vm.runInContext(
  `scriptGraphEdgeMarkup(${JSON.stringify(spec)})`, context,
);
const guide = layout({ kind: "guide", from: "a", opened: ["b", "c"], targets: ["b", "c"] });
const fog = layout({ kind: "fog", from: "a", opened: ["c"], targets: ["b", "c"] });
const fogMarkup = markup(fog);
/* 走过之后：b 已经变成「在此」——金线加深（walked），底下那条普通边仍然让位（covered），
   而不是再画一条黑线；被雾封住的边在雾散后继续变浅（faded）。 */
const walkedNodes = base.nodes.map((node) => (node.id === "b" ? { ...node, current: true, available: false } : node));
const walkedGuide = layout(
  { kind: "guide", from: "a", opened: ["b", "c"], targets: ["b", "c"] }, { nodes: walkedNodes },
);
const walkedFog = layout(
  { kind: "fog", from: "a", opened: ["c"], targets: ["b", "c"] }, { nodes: walkedNodes },
);
const fogStripped = layout(
  { kind: "fog", from: "a", opened: ["c"], targets: ["b", "c"], stripped: true },
);
process.stdout.write(JSON.stringify({
  plainOverrides: (vm.runInContext(
    `scriptGraphLayout(${JSON.stringify(base)})`, context,
  ).overrides || []).length,
  guideOverrides: (guide.overrides || []).map((row) => [row.to, row.delay]),
  guideReplaced: guide.lines.filter((line) => line.replaced).map((line) => line.to),
  guideEdgePaths: (markup(guide).match(/edge script-edge(?! override)/g) || []).length,
  guideDelays: [...markup(guide).matchAll(/animation-delay:(\d+)ms,(\d+)ms/g)]
    .map((match) => match[1]),
  fogOverrides: (fog.overrides || []).map((row) => row.to),
  fogFogged: fog.lines.filter((line) => line.fogged).map((line) => line.to),
  fogReplaced: fog.lines.filter((line) => line.replaced).map((line) => line.to),
  fogEdgePaths: (fogMarkup.match(/edge script-edge(?! override)/g) || []).length,
  fogMarkupFogged: (fogMarkup.match(/edge script-edge[^"]*fogged/g) || []).length,
  walkedFogFogged: walkedFog.lines.filter((line) => line.fogged).length,
  walkedGuideOverride: (walkedGuide.overrides || []).filter((row) => row.walked).map((row) => row.to),
  walkedGuideReplaced: walkedGuide.lines.filter((line) => line.replaced).map((line) => line.to),
  walkedGuideHasClass: /override walked/.test(markup(walkedGuide)),
  walkedGuideAllSettled: (markup(walkedGuide).match(/override[^"]*settled/g) || []).length,
  guideSettled: (markup(guide).match(/settled/g) || []).length,
  fogStrippedFogged: fogStripped.lines.filter((line) => line.fogged).map((line) => line.to),
  fogStrippedFaded: fogStripped.lines.filter((line) => line.faded).map((line) => line.to),
  fogStrippedHasClass: /edge script-edge[^"]*fogged[^"]*faded/.test(markup(fogStripped)),
  fogFreshHasFaded: /faded/.test(markup(fog)),
}));
"""


def test_map_fx_bends_the_edges_and_grows_the_override_paths_like_the_prototype() -> None:
    """2026-12-03：地图特效挂边类 + 覆盖路逐条生长，照原型 `proto.js:renderEdges` 846–872。

    原型把 `state.mapFx` 读成两件事（`applyMapFx` 2535 写、`renderEdges` 846 读）：
    - `guide`：被打开的那几条边让位给金色覆盖路径（`.covered`，opacity .10），金色路径
      **逐条**挂 `animation-delay: index*110ms`（`proto.js` 870）；
    - `fog`：从当前节点出发的**所有**边断成稀疏虚线（`.fogged`）。

    两处按用户 2026-12-03 的口径收窄（原型没有这两种情形）：
    - **大雾那格也画金色路**：`reach` 的「覆盖取代边」让它根本没有入边，不画就只剩一个金圈，
      看不出路是怎么开的（用户：「新开辟的也要保留显示」）；
    - **走过的边不压暗**：`toState` 已是 completed / current 的那条不算「被盖住 / 被雾封住」
      （人都走过去了，再画成断的/淡的就是假的）。

    判据全落在纯函数上（`scriptGraphLayout` 产出的 `overrides` / 边上的两个类 + SVG 里的
    `animation-delay`），不碰 DOM；没有特效时孤岛金线仍是 1 条的旧口径（上一条测试钉着）。
    """
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "board_map_fx_probe.mjs"
        probe.write_text(_BOARD_MAP_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)], cwd=REPO_ROOT, capture_output=True, text=True,
            timeout=60, check=False,
        )
    assert result.returncode == 0, f"地图特效探针失败：\n{result.stderr}\n{result.stdout}"
    data = json.loads(result.stdout)
    assert data["plainOverrides"] == 1, f"没有特效时仍是孤岛金线 1 条：{data}"
    assert data["guideOverrides"] == [["b", 0], ["c", 110]], (
        f"仙人指路给每个被打开的节点画一条金色路径（逐条错开 110ms）：{data}"
    )
    assert data["guideReplaced"] == ["b"], (
        f"被金色路径接替的那条普通边整条不画（一条路只许一条线）：{data}"
    )
    assert data["guideEdgePaths"] == 0, (
        f"guide 的两条边都被金线接替 ⇒ SVG 里一条普通边都不该有：{data}"
    )
    assert data["guideDelays"] == ["0", "110"], (
        f"金色路径逐条生长（animation-delay 照原型写两值）：{data}"
    )
    assert data["fogOverrides"] == ["c"] and data["fogReplaced"] == [], (
        f"大雾也给自己开辟的那一格画金色路：{data}"
    )
    assert data["fogEdgePaths"] == 1, (
        f"0→b 那条被雾废掉，以**同一条线**（.fogged）留在 SVG 里：{data}"
    )
    assert data["fogFogged"] == ["b"], (
        f"大雾把从当前节点出发的边都断成稀疏虚线（.fogged）：{data}"
    )
    assert data["fogMarkupFogged"] == 1, (
        f"`.fogged` 要真的写进 SVG 的 class 里：{data}"
    )
    assert data["walkedFogFogged"] == 0, (
        f"已经走过去的边不再画成被雾封住：{data}"
    )
    # 2026-12-03 用户口径：走过的金色路**加深这一条**，不在它上面另画黑线；
    # 被废掉的路在雾散之后**继续变浅**（还是同一条线）。
    assert data["walkedGuideOverride"] == ["b"], (
        f"走过的金线自己带 `walked`（交给 CSS 加深）：{data}"
    )
    assert data["walkedGuideReplaced"] == ["b"], (
        f"走过之后那条原边仍然整条不画（不许露出一条灰线）：{data}"
    )
    assert data["walkedGuideHasClass"], f"`.edge.override.walked` 要写进 class：{data}"
    # 2026-12-03 第 1 条：走了其中一条，**另外两条也得停**（同一笔开辟的三条路一起定住）。
    assert data["guideSettled"] == 0, f"还没走过任何一条时三条都在流动：{data}"
    assert data["walkedGuideAllSettled"] == 2, (
        f"走过一条之后三条都挂 `settled`（定住），走过的另有 `walked`（加深）：{data}"
    )
    assert data["fogStrippedFogged"] == ["b"], (
        f"雾散之后被废掉的边还是那一条 `.fogged`（同一根线淡成浅灰）：{data}"
    )
    assert data["fogStrippedFaded"] == ["b"] and data["fogStrippedHasClass"], (
        f"雾散之后重画直接落浅灰（`.fogged.faded` 静态档）：{data}"
    )
    assert not data["fogFreshHasFaded"], (
        f"雾刚起的那一拍要让它从灰**动画**淡下去，不能一上来就浅灰：{data}"
    )

    # 2026-12-03 实机四条（用户回执）落成的两条结构判据：
    board = _BOARD_JS.read_text(encoding="utf-8")
    sync = _function_source(board, "scriptBoardMapFxSync")
    assert "runId" in sync and "layerId" in sync, (
        "特效随「这一轮 / 这一大节」活：换局或换大节才收（进下一个节点不丢）"
    )
    assert "scriptBoardMapFxStrip" in sync, (
        "进下一个节点只收雾层与说明签，路径标记留在图上（用户 2026-12-03 口径）"
    )
    strip = _function_source(board, "scriptBoardMapFxStrip")
    for needle in ("fog-layer", "fog-seal", "fx-label"):
        assert needle in strip, f"雾散时收的是这三样：{strip}"
    play = _function_source(board, "scriptBoardMapFxPlay")
    assert "scriptBoardPanToFx" in play, (
        "播特效之前要把纸挪到看得见的地方（13 列的大节里当前格常被拖出视口）"
    )
    pan = _function_source(board, "scriptPaperCenterPan")
    assert "runId" in pan, "同一轮重画保留玩家拖到的位置（每拍拉回正中会把特效甩出屏幕）"


def test_event_options_mark_costs_and_gains_with_chips() -> None:
    """事件选项的后果分「代价 / 收益」两色 chip（任一数值为负或断路 = 朱，其余 = 绿）。

    判据只落在**显示层**：`scriptFaceEffectIsCost` 读的就是 `option.effects` 的数值符号
    （ADR-044 起"凡是有正负的数值型，负数 = 代价"，士气上限 / 升级兵的负增量也进朱色）；
    文案由服务端 `effect.text` 给（`scriptFaceEffectText` 只印那一句），前后端不在这里算账。
    """
    source = _loadout_source()
    face = _function_source(source, "scriptFaceRenderEvent")
    assert "event-chip" in face and "is-cost" in face and "is-gain" in face, (
        "事件选项的后果要包成 `event-chip`（代价 / 收益两色）"
    )
    cost = _function_source(source, "scriptFaceEffectIsCost")
    assert '"close_node"' in cost and "SCRIPT_FACE_COST_KEYS" in cost, (
        f"代价判形 = 负数值或断路：{cost}"
    )
    keys = _const_array_source(source, "SCRIPT_FACE_COST_KEYS")
    for key in ('"amount"', '"delta"', '"d_hp_max"', '"d_armor"', '"d_start_hand"'):
        assert key in keys, f"带正负号的字段都在判形表里：少 {key}"
    text = _function_source(source, "scriptFaceEffectText")
    assert "value.text" in text, "chip 文案印服务端那一句（ADR-044：文案只有一份，在服务端）"
    assert "未知后果" in text, "缺 text 时的兜底也不许把英文 kind 露给玩家"
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".event-chip.is-cost" in style and ".event-chip.is-gain" in style, (
        "两色 chip 要有自己的样式"
    )


def test_event_effect_details_hang_on_the_shared_hover_layer() -> None:
    """ADR-044：有 `details` 的 chip（升级兵）走**同一层**浮层，一行一项。

    判据只钉接线与版式钩子：`scriptFaceRenderEvent` 读 `effect.details` 并挂
    `data-effect-detail` + `.has-detail`；`skill-tip.js` 的**同一条**委托认这个宿主
    （`skillTipShowLines` + `is-lines`），不新开第二层浮层。
    """
    source = _loadout_source()
    face = _function_source(source, "scriptFaceRenderEvent")
    assert "effect.details" in face and "data-effect-detail" in face, (
        "服务端给的 details 要挂到 chip 上"
    )
    assert "has-detail" in face, "可悬浮的 chip 要有自己的类（虚线下划线 + help 光标）"
    tip = (STATIC_DIR / "skill-tip.js").read_text(encoding="utf-8")
    assert "function skillTipShowLines(" in tip and '"[data-effect-detail]"' in tip, (
        "浮层委托要认 `data-effect-detail` 宿主"
    )
    assert 'classList.add("is-lines")' in tip, "纯文本档加 `is-lines`（收窄版式）"
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for needle in (".skilltip .tt-line", ".skilltip.is-lines", ".event-chip.has-detail"):
        assert needle in style, f"缺样式钩子：{needle}"


def test_a_pick_chain_keeps_intermediate_receipts_and_hands_the_rail_to_the_server() -> None:
    """ADR-044 的 X1 / X2：连选多拍时中间回执不丢，右栏交给服务端棋盘体（不再乐观预览）。

    X1：`scriptSettleSubmit` 在 `pick` / `convert` / 进入战斗这三条提前 return 的分支把
    `response.events` 攒进回执队列，结果窗按发生顺序一起印；"直接回地图"的两个出口清空它。
    X2：`pick` 分支把右栏交给回包棋盘体占的那枚 token（票 06c）——右栏已经吃过服务端事实，
    彗星落定时不该再插一份乐观预览（那会多出一条重复的技能）。
    """
    source = _loadout_source()
    submit = _function_source(source, "scriptSettleSubmit")
    assert submit.count("scriptSettleCarryEvents(response.events)") >= 2, (
        "pick / convert 两条提前 return 的分支都要攒回执"
    )
    assert "scriptSettleEnterBattle(response.board, response.events)" in submit, (
        "进入事件内战斗那一拍的回执也要带走"
    )
    assert "scriptRailAfterLandHold(response.board)" in submit, (
        "pick 分支要先把右栏交给服务端棋盘体（X2，按轮次独占 token）"
    )
    assert submit.count("scriptSettleClearCarry()") >= 2, (
        "转化台放弃 / 商店收摊两个回地图出口要清空回执队列"
    )
    result = _function_source(source, "scriptSettleShowResult")
    assert "scriptSettleCarry()" in result and "scriptSettleClearCarry()" in result, (
        "结果窗把攒下的回执接在自己那一批前面，用过即清（X1）"
    )
    assert "scriptRailAfterLandHold(board)" in result and "scriptRailAfterLandLater(" in result, (
        "结果窗也要按本轮独占的 token 等落定（票 06c）"
    )


_SCRIPT_PREVIEW_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 票 06c：装**真** `script-loadout.js` 进 vm（顶层只有常量与函数声明），只把两处渲染换成
 * 空壳；`scriptSettlePreviewPick` 读的棋盘体 / 流程 / 满包判据全部走真函数。 */
const state = {
  script: {
    board: null,
    loadout: { flow: { kind: "battle" } },
    runId: null,
    revision: 0,
  },
};
const context = vm.createContext({
  console,
  state,
  document: { getElementById: () => null, createElement: () => ({}) },
  $: () => null,
});
context.globalThis = context;
context.window = context;
vm.runInContext(readFileSync("tools/sgs_web/static/script-loadout.js", "utf8"), context, {
  filename: "script-loadout.js",
});
context.scriptHudRender = () => {};
context.scriptLoadoutRender = () => {};

const slotsOf = (...items) => {
  const slots = Array.from({ length: 24 }, () => null);
  items.forEach((item, index) => { slots[index] = item; });
  return slots;
};
const board = (slots) => ({
  run_id: "run-preview",
  revision: 4,
  run: { coins: 10, relics: [], backpack: { slots, equipped_slots: [0, 1, 2, 3] } },
});

state.script.board = board(slotsOf("A"));
context.scriptSettlePreviewPick("A");
const alreadyOwned = state.script.board.run.backpack.slots.slice(0, 3);

state.script.board = board(slotsOf());
context.scriptSettlePreviewPick("B");
context.scriptSettlePreviewPick("B");
const repeated = state.script.board.run.backpack.slots.slice(0, 3);

console.log(JSON.stringify({ alreadyOwned, repeated }));
"""


def _script_preview_probe() -> dict:
    """跑真 `scriptSettlePreviewPick`：板子已有 / 重复预览同一条技能时槽位怎么变。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "script_preview_probe.mjs"
        probe.write_text(_SCRIPT_PREVIEW_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"技能预览探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_settle_preview_pick_does_not_append_a_skill_the_board_already_has() -> None:
    """票 06c：中间轮乐观预览必须按当前 `slots` 幂等。

    服务端回包棋盘体已经拥有那条技能（或上一轮预览 / 迟到的旧彗星已经放过）时，
    `scriptSettlePreviewPick` 不许再追加第二份；未拥有的技能仍按原规则落进第一个空格，
    重复调用也只落一份。判据走真函数（node vm），不是对源码做 grep。
    """
    shown = _script_preview_probe()
    assert shown["alreadyOwned"] == ["A", None, None], (
        f"棋盘体已含 A：预览不许再把 A 追加一份：{shown}"
    )
    assert shown["repeated"] == ["B", None, None], (
        f"连续两次预览 B：只许落一份：{shown}"
    )


_SCRIPT_RAIL_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 票 06c：`scriptRailAfterLand` 是每轮独占的 token，不再是单一全局可变 flag。
 * 真 `script-loadout.js` + 打桩计时器 / 彗星；渲染口换计数器（只数有没有刷，不碰 DOM）。 */
const timers = [];
const cleared = [];
let timerSeq = 0;
const state = {
  script: {
    board: null,
    loadout: { flow: { kind: "battle" } },
    runId: null,
    revision: 0,
  },
};
const context = vm.createContext({
  console,
  state,
  document: { getElementById: () => null, createElement: () => ({}) },
  $: () => null,
});
context.globalThis = context;
context.window = context;
context.setTimeout = (fn, ms) => {
  timerSeq += 1;
  timers.push({ id: timerSeq, fn, ms });
  return timerSeq;
};
context.clearTimeout = (id) => { cleared.push(id); };
vm.runInContext(readFileSync("tools/sgs_web/static/script-loadout.js", "utf8"), context, {
  filename: "script-loadout.js",
});

const renders = { hud: 0, loadout: 0 };
context.scriptHudRender = () => { renders.hud += 1; };
context.scriptLoadoutRender = () => { renders.loadout += 1; };
context.scriptFaceRender = () => {};
context.scriptLoadoutTagReceiptHint = () => {};

const slotsOf = (...items) => {
  const slots = Array.from({ length: 24 }, () => null);
  items.forEach((item, index) => { slots[index] = item; });
  return slots;
};
const board = (slots, revision) => ({
  run_id: "run-rail",
  revision,
  run: { coins: 10, relics: [], backpack: { slots, equipped_slots: [0, 1, 2, 3] } },
});

/* 旧 token 不能消费新 token；当前 token 仍能落地并刷一次右栏。 */
const b1 = board(slotsOf("A"), 4);
const b2 = board(slotsOf("A", "B"), 5);
state.script.board = b1;
const t1 = context.scriptRailAfterLandHold(b1);
state.script.board = b2;
const t2 = context.scriptRailAfterLandHold(b2);
const beforeStale = renders.hud;
context.scriptRailAfterLandApply(t1);
const staleApply = {
  boardKept: state.script.board === b2,
  rendered: renders.hud - beforeStale,
};
const beforeFresh = renders.hud;
context.scriptRailAfterLandApply(t2);
const freshApply = {
  boardKept: state.script.board === b2,
  rendered: renders.hud - beforeFresh,
};

/* 换棋盘会走 `scriptLoadoutSync`（`scriptBoardShow` 每次都调）⇒ 在途 token 作废。 */
const b3 = board(slotsOf("D"), 6);
state.script.board = b3;
const t3 = context.scriptRailAfterLandHold(b3);
context.scriptLoadoutSync();
const beforeSyncApply = renders.hud;
context.scriptRailAfterLandApply(t3);
const syncDrop = {
  boardKept: state.script.board === b3,
  rendered: renders.hud - beforeSyncApply,
};

/* 定时器到点只认自己那一枚 token；Drop 要清掉还没触发的定时器，排队的回调也只是空转。 */
const b4 = board(slotsOf("E"), 7);
state.script.board = b4;
const t4 = context.scriptRailAfterLandHold(b4);
const beforeScheduled = timers.length;
const timerId = context.scriptRailAfterLandLater(t4, 1200);
const scheduled = timers.slice(beforeScheduled).map((item) => item.ms);
context.scriptRailAfterLandDrop();
const beforeQueued = renders.hud;
const queued = timers.find((item) => item.id === timerId);
if (queued) queued.fn();
const timer = {
  scheduled,
  cleared: cleared.includes(timerId),
  rendered: renders.hud - beforeQueued,
  boardKept: state.script.board === b4,
};

const flown = [];
context.SgsComet = { fly(from, to, options) { flown.push(options); } };
context.SgsStreak = { toast() {} };
context.scriptCloseConfirm = () => {};
context.scriptSettleNextStage = () => null;

/* 起飞时还没有 token 的旧彗星：到点时棋盘已换，只许在**起飞时那块**棋盘上预览。 */
const b5 = board(slotsOf("X", "Y"), 8);
state.script.board = b5;
context.scriptRailAfterLandDrop();
state.script.loadout.flow = {
  kind: "battle", rounds: [["A"]], picks: [], round: 0, catalog: {},
};
context.scriptSettleChoose("A", null);
const noTokenLaunch = flown[flown.length - 1];
const b6 = board(slotsOf("Y"), 9);
state.script.board = b6;
state.script.loadout.flow = { kind: "battle" };
noTokenLaunch.onDone();
const oldComet = {
  slots: b6.run.backpack.slots.slice(0, 3),
  boardKept: state.script.board === b6,
};

/* 起飞时带着旧 token：新轮次已立新 token，旧 onDone 不得把它消费掉。 */
const b7 = board(slotsOf("Y"), 10);
state.script.board = b7;
context.scriptRailAfterLandDrop();
context.scriptRailAfterLandHold(b7);
state.script.loadout.flow = {
  kind: "battle", rounds: [["B"]], picks: [], round: 0, catalog: {},
};
context.scriptSettleChoose("B", null);
const tokenLaunch = flown[flown.length - 1];
const b8 = board(slotsOf("Z"), 11);
state.script.board = b8;
const t8 = context.scriptRailAfterLandHold(b8);
const beforeOld = renders.hud;
tokenLaunch.onDone();
const staleComet = {
  oldRendered: renders.hud - beforeOld,
  boardKeptAfterOld: state.script.board === b8,
  newRendered: 0,
};
const beforeNew = renders.hud;
context.scriptRailAfterLandApply(t8);
staleComet.newRendered = renders.hud - beforeNew;

console.log(JSON.stringify({ staleApply, freshApply, syncDrop, timer, oldComet, staleComet }));
"""


def _script_rail_probe() -> dict:
    """跑真 `scriptRailAfterLand*` / `scriptSettleChoose`：过期回调、换棋盘、定时器与旧彗星。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "script_rail_probe.mjs"
        probe.write_text(_SCRIPT_RAIL_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"右栏落定探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_rail_after_land_token_is_per_round_and_old_callbacks_cannot_consume_it() -> None:
    """票 06c：`scriptRailAfterLand` 的所有权收口为每轮 / 每棋盘体独占的 token。

    - 旧 token 的 `scriptRailAfterLandApply` 不许消费新 token、也不许刷右栏；
    - 换棋盘（`scriptLoadoutSync`，即 `scriptBoardShow` 的路径）立即作废在途 token；
    - `Drop` 清掉未触发的定时器，已经排队的回调传到旧 token 也是空转；
    - 旧彗星：起飞时没有 token ⇒ 不许把上一轮技能预览到新棋盘；起飞时带旧 token ⇒
      新轮次立 token 后旧 onDone 不能把新 token 消费掉。
    """
    shown = _script_rail_probe()
    assert shown["staleApply"] == {"boardKept": True, "rendered": 0}, (
        f"旧 token 的应用调用必须落空：{shown}"
    )
    assert shown["freshApply"] == {"boardKept": True, "rendered": 1}, (
        f"当前 token 仍要落地并刷一次右栏：{shown}"
    )
    assert shown["syncDrop"] == {"boardKept": True, "rendered": 0}, (
        f"换棋盘后旧 token 必须作废：{shown}"
    )
    assert shown["timer"] == {
        "scheduled": [1200], "cleared": True, "rendered": 0, "boardKept": True,
    }, f"离开 / 换棋盘要清掉未触发定时器，排队的回调也不能再刷：{shown}"
    assert shown["oldComet"] == {
        "slots": ["Y", None, None], "boardKept": True,
    }, f"旧彗星不许把上一轮技能叠到新棋盘：{shown}"
    assert shown["staleComet"] == {
        "oldRendered": 0, "boardKeptAfterOld": True, "newRendered": 1,
    }, f"旧 token 的 onDone 不许消费新轮次 token：{shown}"

    source = _loadout_source()
    sync = _function_source(source, "scriptLoadoutSync")
    assert "scriptRailAfterLandDrop()" in sync, (
        "`scriptBoardShow` 每次都会走 `scriptLoadoutSync`，换棋盘要在这里作废旧 token"
    )
    fly = _function_source(source, "scriptSettleFlyGains")
    assert "scriptRailAfterLandApply(railToken)" in fly, (
        "入包流光的 onDone 要交回结果窗那一轮的 token"
    )


def test_the_shop_is_a_scene_with_the_prototype_shelf_and_price_tags() -> None:
    """剧本商店票 02：商店是**棋盘左区的整屏摊位**（原型 `#shop-stage`），不是 M 窗。

    判据分四层（全部机械锚，不写观感断言）：
    - 静态壳 `#script-board-shop` 在 `#script-board-main` 里，原型的类名逐个在（篷布 / 木柱 /
      灯笼 / 招牌 / 货架 / 遗物 / 货箱 / 陶罐 / 布捆 / 吊秤 / 墙牌 / 柜台道具 / 货单 / 钱袋）；
    - `scriptFaceRender` 的 shop 分支走 `scriptShopSceneRender`、**不**调
      `scriptBoardFaceWindowOpen`；`scriptBoardFaceWindowOpen` 自己也有 shop 闸；
    - 货架一格 = 技能价值表同一张卡（`skillCardPaint`）+ 价签 + 售罄章；遗物格有原型图标；
    - CSS 作用域与令牌（`#script-board-shop` 的 `--font-kai` / `--f30` / `--grain` / 卡面尺寸）。
    """
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="script-board-shop"' in html and 'class="shop-stage"' in html, (
        "商店场景要有静态壳（照原型 `#shop-stage`）"
    )
    # 壳在棋盘左区里（`#script-board-main` 之后、右栏之前）
    main = html.index('id="script-board-main"')
    hud = html.index('id="script-hud"')
    stage_at = html.index('id="script-board-shop"')
    assert main < stage_at < hud, "摊位要住在棋盘左区（右栏战备栏常驻）"
    for needle in (
        "shop-awning", "awning-cloth", "shop-pole left", "shop-pole right",
        "shop-lantern l1", "shop-lantern l2", "shop-sign", "s-kai", "s-seal",
        "shop-shelf", "shop-relic-shelf", "shop-crates", "crate", "shop-jar",
        "shop-bale", "shop-scale", "scale-pan", "wall-plaque", "童叟无欺",
        "shop-counter", "prop abacus", "prop coins", "prop ledger",
        "receipt", "receipt-head", "shop-purse", "shop-leave", "shop-collapse",
        "收 摊 离 开", "收起 · 看地图",
    ):
        assert needle in html, f"商店静态壳照原型少了一件：{needle}"

    source = _loadout_source()
    face = _function_source(source, "scriptFaceRender")
    assert "scriptShopSceneRender(" in face and "scriptBoardWindowClose()" in face, (
        "商店走场景、并把节点窗收掉：{face}"
    )
    assert "scriptFaceRenderShop" not in source, "旧的 M 窗行式货架面要退役"
    assert "scriptBoardFaceWindowOpen()" in face, "别的面仍要开窗（只有 shop 分支提前 return）"
    guard = _function_source(
        _BOARD_JS.read_text(encoding="utf-8"), "scriptBoardFaceWindowOpen",
    )
    assert 'innerSpec.kind === "shop"' in guard or "=== \"shop\"" in guard, (
        f"开窗入口要自己拦商店（续档 / 刷新也不许开空窗）：{guard}"
    )

    goods = _function_source(source, "scriptShopGoodsNode")
    assert "skillCardPaint(" in goods, "货架卡面走唯一那份 skillCardPaint"
    assert "scriptShopTagNode(" in goods and '"sold-stamp"' in goods and "售罄" in goods
    assert 'data-skill' in goods, "卡面仍挂浮层宿主属性"
    price_tag = _function_source(source, "scriptShopTagNode")
    assert '"price-tag"' in price_tag and '"em"' in price_tag and '"i"' in price_tag
    relic = _function_source(source, "scriptShopRelicNode")
    assert "SCRIPT_SHOP_RELIC_ICON" in relic and "rg-ico" in relic and "rg-body" in relic
    receipt = _function_source(source, "scriptShopRenderReceipt")
    assert "r-name" in receipt and "r-price" in receipt and "已售" in receipt
    assert "已拥有" not in receipt, "用户 2026-12-03：不提示已拥有"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    stage_rule = re.search(r"#script-board-shop\s*\{([^}]*)\}", style)
    assert stage_rule is not None, "商店作用域要有自己的规则"
    for token in ("--font-kai", "--f30", "--grain", "--card-w", "--card-h"):
        assert token in stage_rule.group(1), f"商店作用域要补原型令牌：{token}"
    for needle in (
        "#script-board-shop .shop-awning", "#script-board-shop .awning-cloth",
        "#script-board-shop .shop-sign", "#script-board-shop .shop-lantern",
        "#script-board-shop .shop-shelf", "#script-board-shop .price-tag",
        "#script-board-shop .sold-stamp", "#script-board-shop .shop-relic-shelf",
        "#script-board-shop .receipt", "#script-board-shop .shop-leave",
        "#script-board-shop .shop-crates", "#script-board-shop .shop-counter",
        "#script-board-shop .prop.abacus",
    ):
        assert needle in style, f"商店 CSS 照原型缺一段：{needle}"
    assert ".script-shop-scene" not in style, "旧的简化篷檐要退役"


def test_the_shop_buys_on_click_without_a_cart_or_a_blocking_busy_gate() -> None:
    """剧本商店票 02 + 票 01：点一下立刻买；请求串行、动效不互阻、收摊才完成节点。

    用户 2026-12-03 原话：「每次购买之间不互相阻断」「关闭这个界面时，在飞的动效也不要清除」。
    机械判据：
    - `scriptShopBuy` 先记已售 / 起铜钱与彗星，再 `scriptShopEnqueue`（源码次序）；
      没有 `shopBusy`；队列读**当前** `revision`；
    - 买不起 = 价签抖 + 大纸签「缺 · 还差 N 文」+ 放大 toast；满包 = 同款纸签显示「背包已满」
      （朱印换「满」），价签 `data-full` 置灰但仍可点出提示；
    - 收起不销毁 DOM、只 `hidden`；FX 层仍在 `document.body`；收摊等队列清空后发
      `settle {purchases: []}`，回包到了直接回地图、不弹结果窗；
    - 六段音效（`sfx-shop.js`）与铜钱 / 彗星的落点。
    """
    source = _loadout_source()
    buy = _function_source(source, "scriptShopBuy")
    order = [
        buy.index("scriptShopBought().push"),
        buy.index("SgsStreak"),
        buy.index("SgsComet.fly"),
        buy.index("scriptShopEnqueue("),
    ]
    assert order == sorted(order), "先记已售 / 起动效，再把请求排进队列（不等动画）"
    assert "shopBusy" not in buy, "购买之间不许有 busy 闸"
    assert "已拥有" not in _function_source(source, "scriptShopItemState"), (
        "用户 2026-12-03：不提示已拥有（买过就按售罄画）"
    )
    assert 'state.script.board' in source and "current.revision" in source, (
        "队列每次出队要读当前 revision"
    )
    short = _function_source(source, "scriptShopShortfall")
    assert "is-short" in short and "is-full" in short, "缺钱 / 满包共用同一张纸签"
    tag = _function_source(source, "scriptShopTagNode")
    assert "data-full" in tag and "is-full" in tag and "背包已满（买不了）" not in tag
    assert "scriptShopBackpackFull" in _function_source(source, "scriptShopItemState"), (
        "满包判据要算在飞（连续点不会把最后几格点爆）"
    )

    collapse = _function_source(source, "scriptShopCollapse")
    assert "scriptShopSceneHide()" in collapse and "scriptShopFloatShow()" in collapse
    assert "removeChild" not in collapse and "innerHTML" not in collapse, (
        "收起不销毁摊位 DOM（在飞的 FX 源元素还在）"
    )
    hide = _function_source(source, "scriptShopSceneHide")
    assert "stage.hidden = true" in hide and "scriptBoardRender()" in hide, (
        "收起后地图显形并重画（隐藏期间 clientWidth 是 0）"
    )
    expand = _function_source(source, "scriptShopExpand")
    assert "scriptShopSceneRender(" in expand and "scriptShopFloatHide()" in expand

    leave = _function_source(source, "scriptShopLeave")
    assert "SCRIPT_SHOP_BUY_CHAIN" in leave and "scriptSettleSubmit(" in leave, (
        "收摊前要等购买队列清空"
    )
    assert "purchases: []" in leave, "收摊不再带 purchases（每件已在点击时落账）"
    submit = _function_source(source, "scriptSettleSubmit")
    shop_branch = submit[submit.index('target.kind === "shop" && response.board'):]
    assert "scriptShopSceneHide({ render: false })" in shop_branch
    assert "scriptBoardShow(response.board)" in shop_branch
    assert "scriptSettleShowResult(response, target)" in shop_branch, (
        "只有整轮真的走完（board 为空）才落回结果窗"
    )

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".fx-coin" in style, "铜钱飞行要有小圆片"
    assert ".floating-num.is-short" in style and 'content: "满"' in style, (
        "满包复用同一张纸签，朱印换「满」"
    )
    assert ".script-board-toast.is-big" in style, "放大 toast"
    assert '.resbar-res[data-res="coins"].is-landed .resbar-tag' in style, (
        "铜钱牌闪光要挂在真 DOM 上（旧的 .resbar-count 是死选择器）"
    )
    streak = (STATIC_DIR / "fx-streak.js").read_text(encoding="utf-8")
    coins = _function_source(streak, "flyCoins")
    assert "fx-coin" in coins and "document.body" not in coins, (
        "铜钱挂全局层（收起商店 / 回地图都不清）"
    )
    assert "script-streak-layer" in streak and "document.body.appendChild" in streak, (
        "FX 层仍挂 document.body（收起商店 / 回地图都不清）"
    )

    sfx = (STATIC_DIR / "sfx-shop.js").read_text(encoding="utf-8")
    for name in ("tick", "coin", "bag", "chime", "paper", "denied"):
        assert f"function {name}(" in sfx, f"商店六段音效缺 {name}"
    assert "sfx-shop.js" in _script_srcs(), "音效脚本要进 index.html 清单"
    assert "SgsShopSfx.tick" in buy and "SgsShopSfx.coin" in buy, (
        "点价签 = tick + 铜钱声"
    )
    assert "SgsShopSfx.bag" in buy and "SgsShopSfx.chime" in buy, "落定 = 布褶 + 风铃"


def test_shop_settlement_flies_coins_to_the_topbar() -> None:
    """（2026-12-03 重锚）商店的铜钱反馈搬到**每次点击**：旧版「结算正文 → 顶栏」那道流光
    随购物车退役；这里只钉那两条旧读数的退出与新的落点入口。
    """
    source = _loadout_source()
    result = _function_source(source, "scriptSettleShowResult")
    assert "cartSpent" not in result and "SgsStreak.flyTo" not in result, (
        "购物车结算的铜钱回流要退役（钱在点击时已经飞过）"
    )
    buy = _function_source(source, "scriptShopBuy")
    assert "scriptShopCoinTarget()" in buy, "铜钱落点 = 顶栏铜钱牌（读 data-res）"
    target = _function_source(source, "scriptShopCoinTarget")
    assert 'getAttribute("data-res")' in target and '"coins"' in target
    board = _BOARD_JS.read_text(encoding="utf-8")
    assert '["override", "覆盖路"]' in board and '["fog", "雾中"]' in board, (
        "纸尾图例要有「覆盖路 / 雾中」两个点"
    )
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert '[data-state="override"]' in style and '[data-state="fog"]' in style, (
        "两个新图例点要有样式"
    )



def test_fog_is_a_presentation_hint_from_the_chosen_event_option() -> None:
    """2026-12-02：棋盘体不回显 `run.reach`，雾只认「刚选了 open_reach{random_one}」这一次提示。

    - 事件选项 `scriptFaceChooseEvent` 记下 scope 与来源节点（表现层提示，不碰服务端）；
    - 棋盘 `scriptBoardMapFxSync` 把 `random_one` 折成原型的 `fog`（`applyMapFx` 的 kind），
      没有提示 / 还在节点里（`pending`）/ 棋盘体自己报死路时不铺；
    - `scriptBoardFogBlobs` 是原型 `addFogBlobs` 的搬运：`.fog-layer` + `.fog-wash` + `.fog-seal`；
    - 进下一个节点清空提示（`scriptBoardEnterNodeApply`），刷新后没有提示就不画。

    2026-12-03 重锚：探针由自造的 `scriptBoardReachFog` / `.script-fog-*` 换成原型那套
    （`proto.js:applyMapFx` 2535 / `addFogBlobs` 2607 + `proto.css` 1670–1720）——
    断言的对象变了，判据（雾只在 `random_one` 下、只在有提示时）不变。
    """
    loadout = _loadout_source()
    choose = _function_source(loadout, "scriptFaceChooseEvent")
    assert '"open_reach"' in choose and "reachHint" in choose, (
        f"事件选项要把 open_reach 记成提示：{choose}"
    )
    # 2026-12-03 实机：载荷的 `pending.spec` 只有 `{kind, event_id}`，**没有 options**；
    # 选项的真源是房间里的那条事件（`scriptFaceEvent(spec, room)`，事件面自己也是这么取的）。
    assert "scriptFaceEvent(" in choose and "scriptLoadoutInnerRoom(" in choose, (
        f"选项要从房间里的那条事件取，不能读 pending.spec.options：{choose}"
    )
    board = _BOARD_JS.read_text(encoding="utf-8")
    sync = _function_source(board, "scriptBoardMapFxSync")
    assert '"random_one"' in sync and '"fog"' in sync and "scriptBoardApplyMapFx" in sync, (
        f"random_one 要折成原型的 fog 特效：{sync}"
    )
    assert "board.pending" in sync, "还在节点里（pending）时不铺特效"
    fog = _function_source(board, "scriptBoardFogBlobs")
    for needle in ("fog-layer", "fog-wash", "fog-seal", "fog-blob"):
        assert needle in fog, f"雾层照原型 addFogBlobs：缺 {needle}：{fog}"
    # 2026-12-02：进节点拆成 fetch / apply 两段（黑场之后才 apply）；清提示那一行在 apply 里。
    enter = _function_source(board, "scriptBoardEnterNodeApply")
    assert "state.script.reachHint = null" in enter, "进下一个节点要清掉提示"
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for needle in (".fog-layer", ".fog-blob", ".fog-wash", ".fog-seal",
                   ".fx-label", "@keyframes fogIn", "@keyframes fogWashIn",
                   ".edge.override.walked", "@keyframes foggedFade", ".edge.fogged.faded"):
        assert needle in style, f"雾 / 说明签的样式要照原型（proto.css 1670–1720）：缺 {needle}"
    assert ".script-fog-layer" not in style, "自造的雾层已整段换成原型那套，不留第二份"
    # 2026-12-03：「被走过的路段…固定下来，不再流动」——走过的那条不许挂 edgeFlow / overrideIn。
    walked_rule = re.search(r"\.edge\.override\.walked\s*\{([^}]*)\}", style)
    assert walked_rule is not None, "要有 `.edge.override.walked` 这条规则"
    assert "animation: none" in walked_rule.group(1), (
        f"走过的路段要定住（animation: none），不许继续流动：{walked_rule.group(1)}"
    )
    settled_rule = re.search(r"\.edge\.override\.settled\s*\{([^}]*)\}", style)
    assert settled_rule is not None and "animation: none" in settled_rule.group(1), (
        "同一组里没走过去的那几条也要定住（`.edge.override.settled { animation: none }`）"
    )


def test_the_enso_ring_is_stamped_on_the_node_when_the_brush_lifts() -> None:
    """2026-12-03：进节点的墨圈**落笔即留痕**——照原型 `proto.js:enterNode` 1016–1023。

    原型在 `await Enso.play(...)` 之后把 `Enso.bake(84, hash, {label:"入", opacity:0.82})`
    挂成 `.node-ring`；少了这一步，画布一撤的那 400ms（渐黑之前）节点是光的，
    用户看到的就是「墨字圈在进入前消失」。

    判据落在两处：`scriptBoardPlayEnso` 的收尾里有 stamp（`.node-ring` + 烘好的「入」圈）；
    `scriptNodeRingUrl` 能按 `label / opacity` 烘第二种圈（走过的是「过」/0.78）。

    票 03 A（用户 2026-12-09）：**演出画布挂进纸面**（`.script-paper`）而不是舞台——
    墨圈与节点同一个坐标系，760ms 演出里拖纸 / 居中 / 镜头补间都不需要重算；量的是
    `paper.getBoundingClientRect()`，舞台的 `scrollLeft` 那一项（恒 0 的假修正）随之删掉。
    """
    board = _BOARD_JS.read_text(encoding="utf-8")
    play = _function_source(board, "scriptBoardPlayEnso")
    assert '"node-ring"' in play and "scriptNodeRingUrl" in play, (
        f"墨圈画完要把圈烙在节点上（`.node-ring`）：{play}"
    )
    assert '"入"' in play and "0.82" in play, (
        f"烙的是原型那一档（朱印「入」、0.82）：{play}"
    )
    # 票 03 A：画布在纸面容器里，坐标是纸内坐标（一次量完，平移不用重算）。
    assert 'SgsEnso.play(paper,' in play, (
        f"演出画布要挂进纸面（`.script-paper`）——挂舞台上拖纸就错位：{play}"
    )
    assert "getBoundingClientRect()" in play and "paperRect" in play, (
        f"墨圈坐标要相对纸面量（`paperRect`）：{play}"
    )
    assert "scrollLeft" not in play and "scrollTop" not in play, (
        f"平移走的是纸的 `transform`，舞台的 `scrollLeft` 项已恒 0（假修正，删掉）：{play}"
    )
    ring = _function_source(board, "scriptNodeRingUrl")
    assert "label" in ring and "opacity" in ring, (
        f"烘圈要能区分「过」/「入」两档：{ring}"
    )
    assert 'const text = label || "过";' in ring and "0.78" in ring, (
        f"缺省仍是走过的那一档（「过」/0.78）：{ring}"
    )


def test_the_board_camera_homes_to_the_current_node_within_the_map_bounds() -> None:
    """票 03 D（用户 2026-12-09 两次重述）：镜头 = **当前位置 → 完美位置**的一段归位。

    - **完美位置** = 当前节点居中（点进节点就跟着重设），且**吃地图边界**：抵住边就停在地图
      边界上，不把最右列的节点硬摆到正中（"右半边屏幕超出地图"是 bug）；
    - **当前位置** = 首次进入这一轮时定在**最右节点居中**；之后每次进棋盘都保留（玩家拖到哪
      就在哪）；**退出节点**（上一拍在节点里、这一拍回到地图）时重设为当前节点；
    - **归位** = 从当前位置**匀减速 2s** 到完美位置；只有**首次进入**先停 **3s**（看全貌），
      其余时候直接移动；拖纸即停；
    - 只有**进棋盘**那一拍、且两处相距 **>150px** 才归位。

    观感（速度曲线、停止位置）由用户实机判；这里钉机械事实：一张参数表 + 四条裁决 + 夹取。
    """
    board = _BOARD_JS.read_text(encoding="utf-8")
    table = re.search(r"const SCRIPT_BOARD_CAMERA = \{[^}]*\};", board, re.S)
    assert table is not None, "镜头的时长 / 缓动 / 阈值要写成一张表（`SCRIPT_BOARD_CAMERA`）"
    for needle, why in (
        ("fadeInMs: 2000", "首次进入先**渐入** 2s（整屏由黑转亮）"),
        ("holdMs: 3000", "首次进入停 3s = 2s 渐亮 + 1s 纯静止"),
        ("glideMs: 2000", "归位是 2s"),
        ('"easeOutCubic"', "归位是**匀减速**（ease-out 那一档）"),
        ("homeMinPx: 150", "只有相距超过 150px 才归位"),
    ):
        assert needle in table.group(0), f"{why}：{table.group(0)}"

    sync = _function_source(board, "scriptBoardCameraSync")
    assert "scriptBoardCameraPerfect" in sync, f"完美位置只有一个算法（当前节点居中）：{sync}"
    assert "SCRIPT_BOARD_CAMERA.homeMinPx" in sync, (
        f"4. 相距不超过阈值就不归位：{sync}"
    )
    assert "opts.entering" in sync, (
        f"4. 只有**进棋盘**那一拍才判归位（页内重画 / 刷新不重播）：{sync}"
    )
    assert "SCRIPT_BOARD_CAMERA_STATE.runId !== runId" in sync, (
        f"2. 「首次进入这一轮」按 run 判（换一轮才重新切最右）：{sync}"
    )
    assert "scriptBoardCameraRightest" in sync, (
        f"2. 首次进入时当前位置 = **最右节点**居中：{sync}"
    )
    assert "opts.hadPending && !board.pending" in sync, (
        f"2. 「退出节点」= 上一拍在节点里、这一拍回到地图：{sync}"
    )
    assert "first ? SCRIPT_BOARD_CAMERA.holdMs : 0" in sync, (
        f"3. 只有首次进入才先停 3s，其余时候直接移动：{sync}"
    )
    assert "scriptBoardFadeIn" in sync and "SCRIPT_BOARD_CAMERA.fadeInMs" in sync, (
        f"首次进入那 3s 空档：先渐入（2s 由黑转亮）+ 1s 静止，与镜头的停顿同起点：{sync}"
    )
    assert sync.index("scriptBoardFadeIn") < sync.index("scriptBoardCameraHome("), (
        f"渐入要排在起镜头之前（同一拍开始，2s 渐亮恰好盖住 3s 停顿的前 2s）：{sync}"
    )

    fade = _function_source(board, "scriptBoardFadeIn")
    assert "scriptBoardTransitionElement" in fade, (
        f"渐入用**既有**那层全视口黑场（`#script-transition`），不新增第二层遮罩：{fade}"
    )
    assert re.search(r'style\.pointerEvents\s*=\s*"none"', fade), (
        f"渐入全程不吃指针（不阻任何操作）：{fade}"
    )
    assert '"1"' in fade and '"0"' in fade, f"由黑（1）转亮（0）：{fade}"
    assert "requestAnimationFrame" in fade, (
        f"先提交一帧黑、再起过渡（同一帧里改两次会直接跳到全亮）：{fade}"
    )

    home = _function_source(board, "scriptBoardCameraHome")
    assert "SCRIPT_BOARD_CAMERA.glideMs" in home, f"归位只读那张表的时长：{home}"
    assert "scriptBoardCameraEase" in home, "匀减速走唯一实现 `scriptBoardCameraEase`"
    assert "scriptPaperApplyPan" in home, (
        f"整段只经 `scriptPaperApplyPan` 写 `transform`（拖拽的基准因此一直是最新的）：{home}"
    )
    assert "pointer-events" not in home and "overflow" not in home, (
        f"不阻操作（不挂 `pointer-events`、不锁滚动）：{home}"
    )
    assert "requestAnimationFrame" in home, "归位走 rAF，不靠定时器串"

    ease = _function_source(board, "scriptBoardCameraEase")
    assert "rest * rest * rest" in ease and "1 - " in ease, (
        f"匀减速就是 `1-(1-t)^3`（收尾慢），别写成线性：{ease}"
    )

    # 地图边界：完美位置与"最右节点"都过同一道夹取（纸必须盖满舞台）。
    bounds = _function_source(board, "scriptPaperCameraPanBounds")
    assert "half - pad" in bounds and "stageW - paperW + half - pad" in bounds, (
        f"镜头范围 = 纸盖满舞台（两侧各让出一个 `pad`，比手拖范围更紧）：{bounds}"
    )
    pan = _function_source(board, "scriptBoardCameraPan")
    assert "scriptPaperPanToCell" in pan and "scriptPaperCameraPanBounds" in pan, (
        f"镜头的落点 = 节点居中 → 夹进地图边界：{pan}"
    )
    perfect = _function_source(board, "scriptBoardCameraPerfect")
    assert "scriptBoardCameraPan" in perfect, (
        f"完美位置也要吃地图边界（最右列不硬摆正中）：{perfect}"
    )
    target = _function_source(board, "scriptBoardCameraTargetId")
    assert "pending" in target and "current" in target, (
        f"当前节点：`pending.node_id` 优先，没有 pending 读棋盘体的 `current`：{target}"
    )
    assert "Number(node.col) === 0" in target, (
        f"刚开档时服务端没有 `current`（还没进过大节）⇒ 兜底到**开始节点**（第 0 列）：{target}"
    )

    # 拖纸即停（停在第一件，免得 rAF 和手指抢 `transform`）。
    grab = _function_source(board, "wireScriptBoardPan")
    assert "scriptBoardCameraCancel()" in grab, (
        f"拖纸要停下归位（否则 rAF 会和手指抢 `transform`）：{grab}"
    )
    assert grab.index("scriptBoardCameraCancel()") < grab.index("SCRIPT_BOARD_PAN.dragging = true"), (
        f"停表必须排在 pointerdown 的**第一件事**：{grab}"
    )
    cancel = _function_source(board, "scriptBoardCameraCancel")
    assert "cancelAnimationFrame" in cancel, f"停表要摘掉在跑的 rAF：{cancel}"

    show = _function_source(board, "scriptBoardShow")
    for needle, why in (
        ("scriptBoardCameraSync(", "进棋盘要过镜头裁决（排在画完之后——它读 `scriptGraphRender` 的量）"),
        ("entering", "「进棋盘」= 棋盘页由藏到显"),
        ("hadPending", "「退出节点」要看上一拍在不在节点里"),
    ):
        assert needle in show, f"{why}：{show}"


def test_the_board_opening_fade_in_has_its_own_bang() -> None:
    """票 03 D（用户 2026-12-09）：首次进棋盘的渐入配一声开幕音效（`start_bang.mp3`）。

    判据四段，都是**结构事实**（听感由用户实机判）：

    1. 素材在 `static/voices/` 下（本仓音频文件的白名单目录，与 `equip.mp3` 同一个家）；
    2. 播放器是单文件 `sfx-board-open.js`，挂 `window.SgsBoardOpenSfx`，`SRC` 就指向那一个文件；
       与棋盘音效一族同姿态（`sfx-enso.js` / `sfx-shop.js`）：**不经顶栏「♪」开关**、没有
       `Audio` 就静默降级；
    3. `scriptBoardCameraSync` 在**首次进入**那一支里、与渐入**同起点**调它（不是每拍都响）；
    4. 清单：排在 `sfx-shop.js` 之后、`main.js` 之前。
    """
    module_path = STATIC_DIR / "sfx-board-open.js"
    assert module_path.is_file(), f"缺少开幕声模块：{module_path}"
    srcs = _script_srcs()
    assert "sfx-board-open.js" in srcs, f"index.html 必须加载 sfx-board-open.js：{srcs}"
    assert srcs.index("sfx-shop.js") < srcs.index("sfx-board-open.js") < srcs.index("main.js"), (
        f"sfx-board-open.js 排在棋盘音效（sfx-shop.js）之后、main.js 之前：{srcs}"
    )

    text = module_path.read_text(encoding="utf-8")
    assert 'window.SgsBoardOpenSfx = (function (global) {' in text, (
        "开幕声要把入口挂在 window.SgsBoardOpenSfx（与墨圈 / 商店音效同一姿态）"
    )
    assert 'const SRC = "voices/start_bang.mp3";' in text, (
        f"SRC 必须就是那一条素材：{text[:400]}"
    )
    assert (STATIC_DIR / "voices" / _BOARD_OPEN_SOUND_ASSET).is_file(), (
        f"素材文件必须在 static/voices/ 下：{_BOARD_OPEN_SOUND_ASSET}"
    )
    assert "return { SRC, VOLUME, bang, last };" in text, "对外只有 bang()（外加两个读数）"
    assert not re.search(r"\b(?:fetch|XMLHttpRequest)\s*\(", text), "纯静态脚本：不发请求"
    assert not re.search(r"\bdocument\.(?:querySelector|getElementById)\b", text), (
        "不接管 DOM"
    )

    board = _BOARD_JS.read_text(encoding="utf-8")
    sync = _function_source(board, "scriptBoardCameraSync")
    assert "scriptBoardOpenSfx()" in sync, f"首次进入要响一声开幕：{sync}"
    assert sync.index("scriptBoardFadeIn") < sync.index("scriptBoardOpenSfx()"), (
        f"声音与渐入同起点（渐入在前一行）：{sync}"
    )
    open_sfx = _function_source(board, "scriptBoardOpenSfx")
    assert "SgsBoardOpenSfx" in open_sfx and "bang" in open_sfx, (
        f"调用口要按裸全局名取模块、调 bang()（缺件静默）：{open_sfx}"
    )


def test_the_pending_node_can_be_reentered_and_its_window_can_be_closed() -> None:
    """票 03 B：**「重开这一场」点得动 + 节点窗关得掉**（2026-12-03 实机：卡在弹窗上）。

    根因是两处结构性互锁：① 服务端 `pending` 非空时把 `available` 恒置空，而
    `scriptBoardEnterNode` 只在 `node.available` 时发请求 ⇒ 待结算节点永远进不去；
    ② 节点窗 `dismissible: !pending` ⇒ 待结算期间连关都关不掉。判据因此落在三处：

    1. 放行判据是**进度键**（`pending.node_id === "<layer_id>/<node_id>"`），与可到达集无关；
    2. 「重开这一场」**先关窗再请求**（失败只剩地图 + 一句 toast，不靠成功路径收窗）；
    3. 节点窗的"能不能关"与"能不能进"**解耦**：不再按 `pending` 决定关闭键。
    """
    board = _BOARD_JS.read_text(encoding="utf-8")
    key = _function_source(board, "scriptBoardNodeKey")
    assert "layer.id" in key and "node.id" in key, (
        f"进度键 = `<layer_id>/<node_id>`（服务端 `progress_key` 的同一串）：{key}"
    )
    assert "${layerId}/${nodeId}" in key, f"拼法要和服务端逐字一致：{key}"

    pending = _function_source(board, "scriptBoardIsPendingNode")
    assert "pending.node_id" in pending and "scriptBoardNodeKey" in pending, (
        f"放行判据 = `pending.node_id` 与进度键相等：{pending}"
    )

    enter = _function_source(board, "scriptBoardEnterNode")
    assert "!node.available && !scriptBoardIsPendingNode(node)" in enter, (
        f"可到达集之外的**唯一放行**是「当前待结算节点」：{enter}"
    )

    loadout = _loadout_source()
    reopen = _function_source(loadout, "scriptFaceReopenBattle")
    assert "scriptBoardWindowClose()" in reopen and "scriptBoardEnterNode(node)" in reopen, (
        f"「重开这一场」要先关窗再请求：{reopen}"
    )
    assert reopen.index("scriptBoardWindowClose()") < reopen.index("scriptBoardEnterNode(node)"), (
        f"关窗必须排在请求之前（失败路径不再依赖成功收窗）：{reopen}"
    )

    face = _function_source(board, "scriptBoardFaceWindowOpen")
    assert re.search(r"dismissible:\s*true", face), (
        f"待结算期间节点窗也要有关闭出口（能不能进 ≠ 能不能关）：{face}"
    )
    assert "!pending" not in face, (
        f"关闭键不许再由 `pending` 决定（关窗只回地图、不清 `pending`）：{face}"
    )


def test_overwrite_new_script_deletes_the_save_and_then_creates() -> None:
    """票 03 C：**「覆盖新开」= 删主档 + 备份再建**（用户 2026-12-09 裁定）。

    旧写法拿旧 `revision` 硬造覆盖，而且窗关掉之后只置 `pickerOpen` 不重开 ⇒ 屏幕零变化。
    判据四段：

    1. 「覆盖新开」走 `scriptOverwriteNewScript`（不再直接 `scriptOpenPicker`）；
    2. 那两条请求有**固定次序**：先 `scriptAbandonSave`（= 既有删档端点，主档 + `.bak`），
       再 `scriptOpenPicker`（`POST /api/script-roster` 起的两步）——不另开第二条删档端点；
    3. 失败即中止，提示落在**刚重开的**窗里；成败都重开开局页 S 窗、都把 `overwrite` 复位；
    4. 建档载荷里**没有** `expected_revision`（旧档已经不在了），且进棋盘之前先关窗。
    """
    lobby = (STATIC_DIR / "script-lobby.js").read_text(encoding="utf-8")
    new = _function_source(lobby, "scriptNewScript")
    assert "scriptOverwriteNewScript" in new, (
        f"「覆盖新开」要换成先删档再建档的那条路：{new}"
    )
    assert "state.script.overwrite = true" not in new, (
        "覆盖不再靠 `overwrite` 标记造 `expected_revision`（那是旧口径）"
    )

    overwrite = _function_source(lobby, "scriptOverwriteNewScript")
    assert "scriptAbandonSave" in overwrite, (
        f"覆盖的第一步是删档（复用「放弃剧本」那一条端点）：{overwrite}"
    )
    assert "api/script-save" not in overwrite, (
        f"删档端点只有一处（`scriptAbandonSave`），别在这里再发一条 DELETE：{overwrite}"
    )
    assert "scriptOpenPicker" in overwrite, f"删完之后走「新剧本」那两步：{overwrite}"
    assert overwrite.index("scriptAbandonSave") < overwrite.index("scriptOpenPicker"), (
        f"次序是**先删后建**：{overwrite}"
    )
    assert "scriptLobbyWindowReopen" in overwrite, (
        f"收尾要重开开局页 S 窗（否则屏幕零变化）：{overwrite}"
    )
    assert overwrite.index("scriptLobbyWindowReopen") < overwrite.index(
        "覆盖新开已中止"
    ), "失败提示要写在窗**重开之后**（否则提示落在隐藏的面板里，看不见）"
    assert overwrite.count("state.script.overwrite = false") >= 2, (
        f"`overwrite` 无论成败都复位：{overwrite}"
    )

    reopen = _function_source(lobby, "scriptLobbyWindowReopen")
    assert 'openLobbyWindow("script")' in reopen, (
        f"重开的唯一入口是开局页那个开窗口（它顺手重画那一块）：{reopen}"
    )

    create = _function_source(lobby, "scriptCreateRun")
    assert "expected_revision" not in create, (
        f"旧档已经删掉 ⇒ 建档不再带覆盖凭据：{create}"
    )
    assert "panelClose()" in create and "restashLobbyWindows()" in create, (
        f"进棋盘之前要关掉「剧本」S 窗（否则它浮在棋盘上）：{create}"
    )
    assert create.index("panelClose()") < create.index("scriptBoardShow(board)"), (
        f"关窗必须在进棋盘之前：{create}"
    )


def test_the_shop_collapse_keeps_the_float_and_the_progress_in_flight() -> None:
    """用户 2026-12-03：收起键**保留**（原型没有这枚组件，已签字批准）。

    - 收起 = 摊位移开（`hidden`）+ 地图显形 + 右下角「行商」木牌；DOM 不销毁；
    - 展开 = 木牌收起 + 摊位按当前棋盘体重铺；
    - 木牌样式仍是既有的 `.script-shop-float`（不新造第二套）。
    """
    source = _loadout_source()
    collapse = _function_source(source, "scriptShopCollapse")
    assert "shopCollapsed = true" in collapse
    assert "scriptShopSceneHide()" in collapse and "scriptShopFloatShow()" in collapse
    expand = _function_source(source, "scriptShopExpand")
    assert "shopCollapsed = false" in expand
    assert "scriptShopFloatHide()" in expand and "scriptShopSceneRender(" in expand
    float_show = _function_source(source, "scriptShopFloatShow")
    assert '"script-shop-float"' in float_show and "行商" in float_show
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".script-shop-float" in style, "木牌要有自己的样式（右下角）"
    # 「收起 · 看地图」在摊位右列（用户在 Q1 上签的落点），不是浮在 action 区。
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    side = html[html.index('class="shop-side"'):html.index('class="shop-counter"')]
    assert "shop-leave" in side and "shop-collapse" in side and "收起 · 看地图" in side



def test_the_bag_button_stays_but_is_locked_while_a_node_is_in_progress() -> None:
    """2026-12-03 用户裁定（改掉 spec §8 R6 的「DOM 里少一个节点」）。

    节点进行中那只麻布包**还在**——它是入包流光的落点（用户：「不应该是飞到右下角背包吗」）
    与背包读数；但**锁住**：`data-locked="1"`、点它不开窗（连开窗的定时器都不排）。
    判据仍是服务端棋盘体的 `pending`（不是本地旗标），**不是** `disabled` / `hidden`
    （那两档只是"点不动"，用户要的是"看得出它锁着、还能当落点"）。
    """
    source = _loadout_source()
    actions = _function_source(source, "scriptHudActions")
    assert "scriptLoadoutPending()" in actions, (
        f"动作区的判据必须是服务端棋盘体的 `pending`：{actions}"
    )
    assert "disabled" not in actions, (
        "节点进行中不是「置灰」——锁的是动作，不是这颗键（不许写 disabled）"
    )
    assert "removeChild" not in actions, (
        "2026-12-03 起不再把那颗键摘掉：它是入包流光的落点与背包读数"
    )
    assert 'setAttribute("data-locked"' in actions, "锁住要给 `data-locked`（CSS 与烟测都按它读）"
    assert "insertBefore" in actions, "动作区仍负责把它挂回动作里"
    button = _function_source(source, "scriptHudBagButton")
    start = button.index("if (scriptLoadoutPending()) {")
    end = button.index("\n    }", start)
    blocked = button[start:end]
    assert "return" in blocked, "锁住那一支要直接返回（不许再往下走开窗那条路）"
    assert "scriptBoardLoadoutWindowOpen" not in blocked, "节点里点它不许开背包窗"
    assert "scriptBoardLoadoutWindowOpen" in button, "节点之外点它仍然开背包窗"


def test_the_backpack_edit_entry_points_do_not_exist_inside_a_node() -> None:
    """编辑窗口 = **节点之间**：`pending` 非空时连监听都不挂、丢弃键收起（不是"点了无效"）。"""
    source = _loadout_source()
    editable = _function_source(source, "scriptLoadoutEditable")
    assert "scriptLoadoutPending()" in editable and "!" in editable, (
        f"可编辑判据必须读服务端的 `pending`：{editable}"
    )
    slot = _function_source(source, "scriptLoadoutSlotNode")
    # 三个编辑入口（点选 / 拖动起点 / 落下）都只挂在 `if (editable)` 里面。
    guard = slot.index("if (editable) {")
    for needle in ('addEventListener("click"', 'addEventListener("dragstart"', 'addEventListener("drop"'):
        assert slot.index(needle) > guard, f"编辑监听必须在 `if (editable)` 里：{needle}"
    detail = _function_source(source, "scriptLoadoutDetailRender")
    assert "discard.disabled = !editable" in detail, "节点内「丢弃」是 disabled（入口不可点）"
    assert 'if (editable) discard.addEventListener("click"' in detail, (
        f"节点内连监听都不挂（不是「点了无效」）：{detail}"
    )


def test_event_option_grey_state_and_reason_are_read_from_the_server_payload() -> None:
    """M8 票 14 / 评审口径 §1：**读取方**真的读服务端下发的那两个键。

    条件读整份 ``RunState`` 的判据与原因文案都在服务端（``requirement_unmet_reason``，
    结算校验与载荷共用）；前端只做两件事：把 ``disabled`` 落成真 ``disabled``、把
    ``disabled_reason`` 印成一行。这条静态断言钉的是键名与"不拼原因"——服务端换键名而
    前端没跟上、或前端自己算「缺几条」时它会红。
    """
    source = _loadout_source()
    face = _function_source(source, "scriptFaceRenderEvent")
    assert "option.disabled" in face, face
    assert "option.disabled_reason" in face, face
    assert "row.disabled = true" in face, "条件不满足 = 真 disabled（不只是加样式）"
    assert 'row.setAttribute("data-disabled", "1")' in face, face
    assert "缺" not in face, (
        f"灰显原因只能来自服务端（前端不拼「缺几条 / 缺多少」）：{face}"
    )


_PANEL_WINDOW_SIZES = {
    "S": (480, 300), "P": (480, 380), "M": (800, 560), "L": (1180, 700), "R": (640, 392),
}
"""面板窗的登记档位（字面 dsu）：S / M / L 是 ui-one-screen 票 02 的三档（spec §2.2 / A2）；
P 480×380 是 M7 打磨批后续新增的第四档；R 640×392 是 2026-12-02 剧本棋盘 UI 专项新增的
选卡档（3 张卡横排，带 `data-count`）。"""


def test_the_settle_dialogs_share_the_ticket_20_modal_shell() -> None:
    """结算 / 选择一律弹窗，且只有**一个**模态壳（票 22 备注：不新造一套模态）。

    ui-one-screen 票 02 加两条判据：(a) 窗上有 `data-size`、三档都由 CSS 定义；
    (b) 壳住在所有 `<main>` 之外。另钉 (c) `[hidden]` 的唯一真源：全局 `!important`
    一条，面板窗家族不再写 `display` 补丁（spec A3）。原有判据一条没删：唯一壳 / 正文槽 /
    三个结算弹窗都走 `scriptConfirm` / 整备面不造第二层遮罩 / 不开原生 `<dialog>`。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert html.count('id="script-confirm"') == 1, "模态壳只有一份（票 20 交出来的那个）"
    assert html.count('id="script-confirm-backdrop"') == 1, "遮罩也只有一份"
    assert 'id="script-confirm-body"' in html, "票 22 的正文槽要在同一个壳里"
    lobby = (STATIC_DIR / "script-lobby.js").read_text(encoding="utf-8")
    confirm = _function_source(lobby, "scriptConfirm")
    assert "panelOpen(" in confirm, "`scriptConfirm` 是面板窗的薄封装（票 02 §3：不另造第二套壳）"
    panel = (STATIC_DIR / "panel-window.js").read_text(encoding="utf-8")
    assert "script-confirm-body" in panel, "正文槽由同一个面板窗填（票 22 只加槽）"
    source = _loadout_source()
    assert "scriptConfirm({" in source, "三选一 / 遗物 / 结果都走 `scriptConfirm`"
    for name in ("scriptSettlePickDialog", "scriptSettleRelicDialog", "scriptSettleShowResult"):
        assert "scriptConfirm({" in _function_source(source, name), (
            f"{name} 必须复用票 20 的那个模态壳"
        )
    assert "script-confirm-backdrop" not in source, "整备面不许再造一层遮罩"
    assert "createElement(\"dialog\")" not in source, "不开原生 <dialog>（无构建、经典脚本）"

    # (a) 窗上有 `data-size`（默认 S），三档都是 CSS 定义的 `.pw[data-size]`。
    window_at = html.index('id="script-confirm-window"')
    window_tag = html[window_at:html.index(">", window_at)]
    assert 'data-size="S"' in window_tag, (
        f"面板窗默认 S 档（spec R2：确认框就是 S 档的一扇窗）：{window_tag}"
    )
    for size in _PANEL_WINDOW_SIZES:
        assert re.search(r"width:\s*calc\(", _css_rule(f'.pw[data-size="{size}"]')), (
            f".pw[data-size=\"{size}\"] 必须由 CSS 定义固定尺寸"
        )
    # (b) 壳住在所有 `<main>` **之外**（它在页面级，不随哪个 view 的显隐一起被藏掉）。
    last_main = html.rindex("</main>")
    assert html.index('id="script-confirm-backdrop"') > last_main, "遮罩必须在所有 <main> 之后"
    assert html.index('id="script-confirm"') > last_main, "面板窗必须在所有 <main> 之后"
    # (c) `[hidden]` 的唯一真源是全局那条 `!important`；面板窗家族不另写 display 补丁。
    assert re.search(r"(?m)^\[hidden\]\s*\{[^}]*display:\s*none\s*!important", _CSS_TEXT), (
        "style.css:429 的全局 `[hidden] { display: none !important; }` 是唯一真源"
    )
    assert not re.search(r"\.script-confirm[\w-]*\[hidden\]", _CSS_TEXT), (
        "面板窗家族不许再写 `[hidden]` 的 display 补丁（原型缺陷 3：被 display 盖掉）"
    )


def test_the_panel_window_close_key_is_only_for_dismissible_windows() -> None:
    """关闭键只画在**允许关**的窗上（票 10 / review 修复 C）。

    背景：票 02 顺手给面板窗加了 `#script-confirm-close`，但票 04 / R2 没要——三选一 /
    遗物 / 结算结果这些面**必须选一个**才能继续。关掉它们只是清 DOM：`panelClose()` 不动
    `state.script.confirm`，也没有任何路径会重新打开那一面 ⇒ 流程卡死到刷新。
    判据因此必须落在「谁显式说自己可以关」上，**不许**靠 `data-dialog` 字符串猜（新面一进来
    猜法就默认把它变成可关，缺陷会以同一形状回来）。

    三段：
    1. `panelOpen` 有显式的 `dismissible`，关闭键的显隐由它写；缺省 = **可关**（开局页三扇窗
       与棋盘那两块面直连 `panelOpen`、不传参，屏幕上的关窗键不许因为这一票消失）；
    2. `scriptConfirm` 是剧本层确认框的**唯一**出口，它缺省 = **不可关**：要关必须显式传
       `dismissible: true`（撞旧档 / 退出确认这类本来就有「取消」语义的窗）；
    3. 三处强制选择面（三选一 / 遗物 / 结算结果）的调用**不带**这个标记；静态 markup 的缺省
       也不画关闭键（`hidden`），JS 没跑起来时窗壳也不会露出一颗能关掉流程的键。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    close_at = html.index('id="script-confirm-close"')
    close_tag = html[html.rindex("<button", 0, close_at):html.index(">", close_at)]
    assert re.search(r"\bhidden\b", close_tag), (
        f"关闭键的静态缺省是**不画**（每扇窗开的时候由 panelOpen 按 dismissible 写）：{close_tag}"
    )

    panel = (STATIC_DIR / "panel-window.js").read_text(encoding="utf-8")
    open_source = _function_source(panel, "panelOpen")
    assert "dismissible" in open_source, (
        "`panelOpen` 要有显式的 `dismissible` 参数（判据别靠 `data-dialog` 字符串猜）；"
        f"实际：{open_source}"
    )
    assert re.search(r"options\.dismissible !== false", open_source), (
        "缺省 = 可关：开局页三扇窗与棋盘那两块面直连 `panelOpen`、不传参，关窗键不能没了："
        f"{open_source}"
    )
    assert re.search(r"close\.hidden\s*=\s*!dismissible", open_source), (
        f"关闭键的显隐要由 `dismissible` 一处写死（不另写第二条 display 补丁）：{open_source}"
    )

    lobby = (STATIC_DIR / "script-lobby.js").read_text(encoding="utf-8")
    confirm = _function_source(lobby, "scriptConfirm")
    assert "dismissible" in confirm, (
        f"`scriptConfirm` 要把 `dismissible` 转给面板窗（屏幕上的判据只有这一处）：{confirm}"
    )
    assert re.search(r"options\.dismissible === true", confirm), (
        "剧本层的确认框缺省**不可关**（强制选择面是多数）；要关必须显式传 "
        f"`dismissible: true`：{confirm}"
    )

    # 3a. 三处强制选择面：不传标记 ⇒ 不画关闭键。
    loadout = _loadout_source()
    for name in ("scriptSettlePickDialog", "scriptSettleRelicDialog", "scriptSettleShowResult"):
        body = _function_source(loadout, name)
        assert "scriptConfirm({" in body, f"{name} 必须复用剧本层唯一的模态壳"
        assert "dismissible" not in body, (
            f"`{name}` 是**强制选择面**（必须选一个才能继续）：不许带可关闭标记，"
            "否则关掉窗就卡死（`state.script.confirm` 不重开、只能刷新）"
        )

    # 3b. 本来就有「取消」语义的确认框：显式可关。判据是**统一的**——凡是自己画了「取消」的
    #     确认框都保留关窗键；只有强制选择面没有（编辑器的删除确认也在这条规则里，不是例外）。
    for name in ("scriptNewScript", "scriptExitConfirm"):
        body = _function_source(lobby, name)
        assert re.search(r"dismissible:\s*true", body), (
            f"`{name}` 本来就有「取消」语义：显式传 `dismissible: true` 保留关窗键"
        )
    editor = (STATIC_DIR / "script-editor.js").read_text(encoding="utf-8")
    editor_delete = _function_source(editor, "scriptEditorConfirmDelete")
    assert "scriptConfirm({" in editor_delete, "编辑器的删除确认复用剧本层唯一的模态壳（票 25）"
    assert re.search(r"dismissible:\s*true", editor_delete), (
        "编辑器的删除确认也有「取消」（= 什么都不删）：它同样保留关窗键——"
        "否则「有取消的确认框都能关」这条规则会多出一个说不清的例外"
    )

    # 3c. 开局页三扇窗（剧本 / 将池 / 录像）：直连 `panelOpen`、不传参 ⇒ 吃上面的缺省（可关）。
    lobby_page = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    open_lobby = _function_source(lobby_page, "openLobbyWindow")
    assert "panelOpen(" in open_lobby, "开局页三扇窗共用一个 `panelOpen` 调用点"
    assert "dismissible" not in open_lobby, (
        "开局页三扇窗是**可关**的，走 `panelOpen` 的缺省（不传 = 可关）；"
        f"别在这里和缺省反向：{open_lobby}"
    )


def test_the_detail_and_the_lobby_show_the_same_trimmed_skill_description() -> None:
    """hero-portraits 票 05：**消灭**「描述文本两处不同源」（首页裁切 / 详情全文）。

    三段判据，任一段都独立可核：

    1. **服务端只有一个裁切口**：`projection._skill_entry`（详情清单与可操作清单的共同条目）
       的 `description` 就是 `display_skill_description`——不是原文、也不是前端第二次裁；
    2. 取样技能（界关羽【武圣】）的原文带「本仓实现」注记，裁完的文本**不含注记**且是原文前缀；
    3. **前端零正则**：skill-detail-ux 票 04 起 `hero-detail.js` 读服务端那两把读口
       （`skillShownText(skill)` 选当前级文本 / 默认完整描述、`skillShownSegments(skill)` 取
       同一份文本的术语分段，各**一次**），文件里没有「本仓」、没有 `slice` / `replace` /
       正则——裁切规则不入前端第二份。
    """
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.descriptions import (
        display_skill_description,
        skill_description,
        trimmed_description,
    )
    from sgs_web.projection import CATALOG, _skill_entry

    skill_id = "hero.jie_guanyu.wusheng"
    raw = skill_description(skill_id)
    trimmed = display_skill_description(skill_id)
    assert "本仓" in raw, f"取样技能 `{skill_id}` 的原文应当带实现注记（裁切口才有读数）"
    assert trimmed == trimmed_description(raw) and "本仓" not in trimmed, (
        f"服务端裁切后不许带注记：{trimmed!r}"
    )

    definition = CATALOG[skill_id]
    entry = _skill_entry(definition, "武圣")
    assert entry["description"] == trimmed, (
        "详情 / 可操作清单共用的 `_skill_entry` 必须下发**裁切版**（这就是「两处同源」的实现）："
        f"实际 {entry['description']!r}"
    )
    assert entry["description"] != raw, "不许再下发全文（首页右栏与详情会再差一次）"
    assert entry["description"].endswith("你使用方块“杀”无距离限制。"), (
        f"裁到第一个「本仓」注记处、前文逐字保留：{entry['description']!r}"
    )

    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    assert detail_js.count("skillShownText(skill)") == 1, (
        "`skillShownText(skill)` 是「当前级文本 or 默认完整描述」的唯一读口（票 03 立的，"
        "详情行读一次；技能名是否挂悬停宿主拿它与 `description` 比）"
    )
    assert detail_js.count("skillShownSegments(skill)") == 1, (
        "`skillShownSegments(skill)` 是行内正文分段的唯一读口（票 03 立的，详情行读一次）"
    )
    for banned in ("本仓", ".slice(", ".replace(", ".match("):
        assert banned not in detail_js, (
            f"前端不裁技能描述（裁切口只有 `descriptions.py` 一处）：出现 {banned!r}"
        )
    session_js = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    for name in ("skillShownText", "skillShownSegments", "skillLevelKey"):
        assert f"function {name}(skill)" in session_js, (
            f"票 03 / 04 的读口 `{name}` 必须住在 `session.js`（前端只查表，不解析等级文案）"
        )


def test_the_battle_ui_wires_the_theme_skill_tip_layer() -> None:
    """skill-detail-ux 票 04：详情窗 / 技能按钮 / 徽标 / 武将块标签都走主题浮层 `#skilltip`。

    判据分四层（票面 §1–§4 / §6）：

    1. **宿主属性名写死一处**：`skill-tip.js:skillTipHost` 是唯一写 `data-skilltip*` 的地方，
       委托只在 document 上挂 mouseover / mousemove / mouseout 三条（不新开第二层、不挂逐节点
       监听）；既有 `data-skill` / `data-effect-detail` 两条通道不动（剧本模式回归）；
    2. **详情行**（`hero-detail.js:detailSkillRow`）：普通段 textContent、术语段
       `span.skill-term` + 宿主；技能名只在「行内文本 ≠ 默认完整描述」时挂 `has-tip`；
       徽标（☆ / 已用 / 已觉醒 / N级 / 失效 / 失去）全部换成主题浮层宿主，原生 `title` 退休；
    3. **技能按钮**（`table.js:renderSkills` / `applySkillState`）：去掉 `title`、改挂主题浮层，
       `aria-label` 保留；正文读 `skillShownText`（与详情行逐字相同）；
    4. **武将块标签**（`seat-view.js:fillHeroTags`）：有 `description` 的换主题浮层，没有的
       原样（`markerRows` 本轮不动）；
    5. **样式钩子**：术语点线 / 技能名实线 / `pre-line` / 徽标字号（`battle-ui.css` 里
       `#table-shell .hero-detail .skill-life.level` 12 / 22 dsu）。
    """
    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    table_js = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    seat_js = (STATIC_DIR / "seat-view.js").read_text(encoding="utf-8")
    tip_js = (STATIC_DIR / "skill-tip.js").read_text(encoding="utf-8")
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")

    # 1. 浮层：一次委托仍是三条 document 监听；宿主属性名只住 skillTipHost 一处。
    assert tip_js.count("document.addEventListener(") == 3, (
        "浮层只在 document 上挂三条监听（mouseover / mousemove / mouseout）——一次委托"
    )
    for event in ("mouseover", "mousemove", "mouseout"):
        assert tip_js.count(f'document.addEventListener("{event}"') == 1, (
            f"`{event}` 只该有一条 document 监听"
        )
    host = _function_source(tip_js, "skillTipHost")
    for attr in ("data-skilltip", "data-skilltip-name", "data-skilltip-kind", "data-skilltip-desc"):
        assert f'"{attr}"' in host, (
            f"宿主属性 `{attr}` 只该在 `skillTipHost` 里写死一处（票 05 共用）：{host}"
        )
        assert attr not in detail_js and attr not in table_js and attr not in seat_js, (
            f"其它脚本不许各写一套宿主属性 `{attr}`（统一走 skill-tip.js:skillTipHost）"
        )
    dispatch = tip_js[tip_js.index('document.addEventListener("mouseover"'):]
    assert '"[data-skilltip]"' in tip_js and "skillTipThemeHostOf(" in dispatch, (
        "委托要认票 04 的主题宿主 `[data-skilltip]`（同一个 `closest` 帮手，三条监听共用）"
    )
    assert '"data-skill"' in tip_js and '"[data-effect-detail]"' in tip_js, (
        "既有 `data-skill` / `data-effect-detail` 两条通道不许被票 04 拆掉（剧本模式回归）"
    )

    # 2. 详情行：两个读口各一次、术语段 span + 宿主、技能名条件宿主、徽标 title 退休。
    row = _function_source(detail_js, "detailSkillRow")
    assert row.count("skillShownSegments(skill)") == 1, (
        f"详情行正文只读 `skillShownSegments(skill)` 一处（普通段 textContent、术语段 span）：{row}"
    )
    assert 'setAttribute("title"' not in row, (
        f"徽标 / 技能名不再用原生 title（改主题浮层宿主，aria-label 保留）：{row}"
    )
    assert "skillTipHost(" in row, f"详情行的宿主统一走 `skillTipHost`：{row}"
    assert '"skill-term"' in row, f"术语段要挂点线下划线的类 `.skill-term`：{row}"
    assert '"skill" ' in row or '"skill",' in row, (
        f"技能名宿主走 `skillTipHost(name, \"skill\", …)`：{row}"
    )
    assert "has-tip" in row, f"技能名只在文本不同时挂 `.has-tip` 实线下划线：{row}"
    badge_tip = _function_source(detail_js, "detailBadgeTip")
    assert "aria-label" in badge_tip and "skillTipHost(" in badge_tip, (
        f"徽标换成主题浮层后 aria-label 仍保留（读屏有说明），宿主走同一口：{badge_tip}"
    )
    assert "detailBadgeTip(" in row, f"☆ / 已用 / 已觉醒 / N级 / 失效 / 失去 都走同一个徽标宿主：{row}"
    lifecycle = _function_source(detail_js, "detailSkillLifecycle")
    assert "title" not in lifecycle, (
        f"`detailSkillLifecycle` 不再造原生 `title`（解释文本改喂主题浮层 / aria-label）：{lifecycle}"
    )

    # 3. 技能按钮：渲染与三态写入都不再写 title，改挂主题浮层；aria-label 仍在。
    render = _function_source(table_js, "renderSkills")
    assert 'setAttribute("title"' not in render, (
        f"底部技能按钮去掉原生 title（换主题浮层宿主）：{render}"
    )
    assert "skillButtonTip(" in render or "skillTipHost(" in render, (
        f"技能按钮走主题浮层宿主（名 + 类别 + 与详情行逐字相同的正文）：{render}"
    )
    assert "aria-label" in render, "按钮的 aria-label 仍保留"
    state = _function_source(table_js, "applySkillState")
    assert 'setAttribute("title"' not in state, (
        f"`applySkillState` 写 title 的那条也换成主题浮层宿主：{state}"
    )
    assert "skillButtonTip(" in state or "skillTipHost(" in state, (
        f"`applySkillState` 同样走主题浮层宿主：{state}"
    )
    assert "aria-label" in state, "失效态的 aria-label 仍保留"
    assert "skillShownText(skill)" in table_js, (
        "技能按钮正文读 `skillShownText(skill)`（与详情行同一份当前级文本，前端不拼）"
    )

    # 4. 武将块标签：有 description 的换主题浮层；没有说明的原样；markerRows 不动。
    tags = _function_source(seat_js, "fillHeroTags")
    assert "skillTipHost(" in tags and "tag.description" in tags, (
        f"有 description 的标签（整肃任务 / 术语标签）改挂主题浮层：{tags}"
    )
    assert "chip.title" not in tags and 'setAttribute("title"' not in tags, (
        f"标签不再写原生 title：{tags}"
    )
    markers = _function_source(seat_js, "markerRows")
    assert "skillTipHost(" not in markers and '"title"' in markers, (
        f"标记行（凶×N）本轮不动（仍是原生 title）：{markers}"
    )

    # 5. 样式钩子：术语点线 / 技能名实线 / pre-line / 徽标字号（两份 CSS 各写各的）。
    def rule_of(text: str, selector: str) -> str:
        match = re.search(rf"{re.escape(selector)}\s*\{{(?P<body>[^}}]*)\}}", text)
        assert match is not None, f"找不到规则 {selector}"
        return match.group("body")

    detail_p = rule_of(style, ".hero-detail .detail-skill p")
    assert "white-space: pre-line" in detail_p, f"详情行正文按换行渲染（spec §2.4）：{detail_p}"
    term_rule = rule_of(style, ".hero-detail .skill-term")
    assert "underline dotted" in term_rule and "cursor: help" in term_rule, (
        f"术语 = 点线下划线 + 可悬停光标：{term_rule}"
    )
    name_rule = rule_of(style, ".hero-detail .skill-name.has-tip")
    assert "text-decoration: underline;" in name_rule and "dotted" not in name_rule, (
        f"技能名 = 实线下划线（与术语点线区分）：{name_rule}"
    )
    assert "cursor: help" in name_rule, f"技能名宿主也要提示可悬停：{name_rule}"
    tip_desc = rule_of(style, ".skilltip .tt-desc")
    assert "white-space: pre-line" in tip_desc, f"浮层正文按换行渲染：{tip_desc}"

    battle_p = rule_of(battle, "#table-shell .hero-detail .detail-skill p")
    assert "white-space: pre-line" in battle_p, f"牌桌壳的详情行正文也要 pre-line：{battle_p}"
    battle_term = rule_of(battle, "#table-shell .hero-detail .skill-term")
    assert "underline dotted" in battle_term, f"牌桌壳的术语点线：{battle_term}"
    battle_name = rule_of(battle, "#table-shell .hero-detail .skill-name.has-tip")
    assert "text-decoration: underline;" in battle_name and "dotted" not in battle_name, (
        f"牌桌壳的技能名实线：{battle_name}"
    )
    badge = rule_of(battle, "#table-shell .hero-detail .skill-life.level")
    assert "font-size: calc(12 * var(--dsu))" in badge, (
        f"N级 徽标字号 9→12 dsu（spec §2.4）：{badge}"
    )
    assert "line-height: calc(22 * var(--dsu))" in badge, (
        f"N级 徽标行高 16→22 dsu（spec §2.4）：{badge}"
    )
    for selector in ("#table-shell .skilltip .tt-desc", "#skilltip .tt-desc"):
        assert "white-space: pre-line" in rule_of(battle, selector), (
            f"牌桌壳的浮层正文也要 pre-line：{selector}"
        )


def test_the_open_detail_window_refreshes_from_the_render_table_fingerprint() -> None:
    """skill-detail-ux 票 04 / spec §2.5：已开的详情窗随 `renderTable` 按指纹刷新。

    判据（票面 §5 的 `modal.js` / `hero-detail.js` / `table.js` 三处接线）：

    - `renderTable` 末尾（`renderDiscardPanel` / `syncAvatarAppearance` 附近）显式调
      `syncHeroDetail()`——重画由调用方说，浮层 / 图层不反向调；
    - `syncHeroDetail` 读 `tableViewForRender()`（回放期是 live view），关着时 no-op，
      指纹没变不动 DOM，变了才走 `syncHeroModal()`（沿用同座位保留 `.detail-text` 滚动）；
    - 指纹含：座位 + 玩家名 / 存活 / 体力 / 手牌 + 每技能动态字段 / 描述 / 等级 + 本轮资源；
    - `renderHeroDetailBody` 每次落 DOM 后记下指纹（同一份算式，两处不各写一套）。
    """
    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    table_js = (STATIC_DIR / "table.js").read_text(encoding="utf-8")

    render = _function_source(table_js, "renderTable")
    assert "syncHeroDetail()" in render, (
        f"renderTable 末尾要给已开的详情窗一次按指纹的刷新：{render[-400:]}"
    )
    assert render.index("renderDiscardPanel()") < render.index("syncHeroDetail()"), (
        "刷新点排在 `renderDiscardPanel` 之后（与 `syncAvatarAppearance` 同一档收尾）"
    )
    assert render.index("syncAvatarAppearance()") < render.index("syncHeroDetail()"), (
        "刷新点排在 `syncAvatarAppearance` 之后（同一族检视窗的收尾处）"
    )

    sync = _function_source(detail_js, "syncHeroDetail")
    assert "state.modal.heroSeat === null" in sync, f"详情窗关着 ⇒ no-op：{sync}"
    assert "tableViewForRender()" in sync, f"回放期也读 live view（同一份视图）：{sync}"
    assert "HERO_DETAIL_FINGERPRINT" in sync, f"指纹没变不动 DOM：{sync}"
    assert "syncHeroModal()" in sync, f"指纹变了才重画详情（走 syncHeroModal）：{sync}"

    fingerprint = _function_source(detail_js, "heroDetailFingerprint")
    for needle in (
        "playerAt(",
        "heroNameOf(",
        "player.alive",
        "player.hp",
        "handReading(",
        "detailSkillsFor(",
        "skill.description",
        "skill.level",
        "skill.awakened",
        "skill.limited_used",
        "skill.state",
    ):
        assert needle in fingerprint, (
            f"详情刷新指纹要含 {needle!r}（票面 §5：座位 + 名 / 存活 / 体力 / 手牌 + "
            f"技能动态字段 / 描述 / 等级）：{fingerprint}"
        )
    assert "run.relics" in fingerprint or "board.run" in fingerprint, (
        f"指纹还要含本轮资源（遗物 / 副本全局技能 / 标签）：{fingerprint}"
    )
    assert "HERO_DETAIL_FINGERPRINT = heroDetailFingerprint(view, seat)" in detail_js, (
        "详情正文落盘后记下同一份指纹（不在另一处重算）"
    )


# ---------------------------------------------------------------------------
# skill-detail-ux 票 05：开局页技能编辑 / 术语右键 / 换行（spec §2.4、§2.6）
#
# 开局页右栏的技能全文是**另一份载荷**（`/api/heroes`），票 03 的对战读口
# （`session.js:skillShown*`）不在这条路上：`lobby.js` 自己读 `description_segments` /
# `description` / `levels` / `level_max`，仍守「零正则、零裁切、零第二份文案」——分段与
# 术语解释都只来自服务端，前端只照段铺 DOM。落盘只有一个口：`/api/skill-texts` 的
# **整表覆盖**（每次先 GET 当前表再合并，绝不拿缓存旧表覆盖别人的改动）。
# ---------------------------------------------------------------------------

_TERM_MENU_ID = "lobby-term-menu"
"""右键术语的自定义菜单节点（静态节点，住所有 `<main>` 之外、与 `#skilltip` 同区）。"""

_LOBBY_TEXT_TERMS = ("setAttribute", "textContent")
"""`lobby.js` 铺文案 / 造节点只用这两口（不拼 HTML、不写属性名）。"""


def _css_rule_for(selector: str, *, positional: bool = False) -> str:
    """`style.css` 里选择器组**逐项等于** `selector` 的那条规则体（按逗号分组逐项比对）。

    `positional=True` 时再按「带 `position:` 声明」筛一次（`.ctxmenu` 与 `.skilltip` 一样
    也出现在共用 `--f*` 的分组里，别取错那一条）。
    """
    matches = [
        body
        for selectors, body in _css_rules()
        if selector in [one.strip() for one in selectors.split(",")]
    ]
    if positional:
        matches = [body for body in matches if re.search(r"(?m)^\s*position:", body)]
    assert len(matches) == 1, (
        f"style.css 里 `{selector}` 的规则应当恰好一条，实得 {len(matches)} 条"
    )
    return matches[0]


def test_the_lobby_skill_text_renders_the_server_segments_only() -> None:
    """票 05 §1 / spec §2.1–§2.4：开局页右栏的技能全文**只**按服务端分段渲染。

    判据：
    1. `renderLobbySkills` 把每条技能的 `description_segments` 交给 `lobbySkillSegments`，
       不再把整段 `skill.description` 一次 `textContent` 印完（那样会丢掉术语点线）；
    2. 普通段 = 纯文本节点（`createTextNode`），术语段 = `span.skill-term` + 主题浮层宿主
       `skillTipHost(term, "term", { name, desc: segment.description })`——宿主属性名只住
       `skill-tip.js`（本文件一个都不许拼），术语解释就是服务端挂在段上的 `description`；
    3. 分段这条路上**零正则 / 零裁切 / 零拼字**；
    4. 「编辑」键挂在每条技能的名字行旁，且只在有版本时（`!version` 那一支先 return 空态
       说明）；空态 / 换版本都把开着的文案窗收掉（不串人）；
    5. 样式钩子：`.sd` 按换行渲染（`white-space: pre-line`）、术语段点线下划线 + 可悬停光标。
    """
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    panel = _js_function(lobby_js, "renderLobbySkills")
    assert "lobbySkillSegments(desc, skill)" in panel, (
        "技能描述要按服务端分段铺（`description_segments`），不是整段 textContent"
    )
    assert 'className = "sd"' in panel, "描述仍是 `.sd`（不另起类名：既有读法照旧）"
    assert 'className = "sn"' in panel, "名字仍是 `.sn`（「编辑」键不许挤进这一格）"
    segments = _js_function(lobby_js, "lobbySkillSegments")
    assert "skill.description_segments" in segments, (
        "分段只来自服务端载荷的 `description_segments`（前端不切段）"
    )
    assert 'segment.kind === "term"' in segments and "lobbyTermSpan(segment)" in segments, (
        "术语段单独造 span（普通段走文本节点）"
    )
    assert "createTextNode(" in segments, "普通段走 textContent（不拼 HTML）"
    assert "skill.description" in segments, (
        "分段缺失（旧载荷 / 夹具）时回落整段 description（与票 04 的详情行同一条读法）"
    )
    span = _js_function(lobby_js, "lobbyTermSpan")
    assert 'skillTipHost(term, "term", { name, desc: explanation })' in span, (
        "术语段挂主题浮层宿主（统一走 skill-tip.js:skillTipHost）"
    )
    assert "segment.text" in span and "segment.description" in span, (
        "术语名与解释都只来自服务端分段（不查表、不写第二份文案）"
    )
    assert '"skill-term"' in span, "术语段挂 `.skill-term`（点线下划线的钩子）"
    for source, where in ((segments, "lobbySkillSegments"), (span, "lobbyTermSpan")):
        for banned in (".replace(", ".match(", ".split(", ".slice(", ".trim(", "RegExp"):
            assert banned not in source, (
                f"`{where}` 里出现 `{banned}`：开局页分段只照抄服务端，零正则 / 零裁切 / 零拼字"
            )
    for attr in ("data-skilltip", "data-skilltip-name", "data-skilltip-kind", "data-skilltip-desc"):
        assert attr not in lobby_js, (
            f"宿主属性 `{attr}` 只住 skill-tip.js:skillTipHost（开局页共用同一口，不各拼一套）"
        )

    empty_at = panel.index("if (!version)")
    edit_at = panel.index('"skill-edit"')
    assert empty_at < edit_at, "空态（点将关着 / 没选版本）先 return：不挂「编辑」键"
    assert '"编辑"' in panel, "每条技能头旁的键文案 = 「编辑」"
    assert 'setAttribute("data-skill-id"' in panel, "「编辑」键带 data-skill-id（委托按它找技能）"
    assert "closeLobbyTextEditor()" in panel[empty_at:edit_at], (
        "空态 / 换版本要把开着的文案窗收掉（不串人）"
    )

    sd_rule = _css_rule_for(".design-canvas .skillblock .sd")
    assert "white-space: pre-line" in sd_rule, f"技能全文按换行渲染（spec §2.4）：{sd_rule}"
    term_rule = _css_rule_for(".design-canvas .skilllist .skill-term")
    assert "underline dotted" in term_rule and "cursor: help" in term_rule, (
        f"开局页的术语 = 点线下划线 + 可悬停光标：{term_rule}"
    )
    assert "text-decoration: underline;" not in term_rule, "术语是**点线**，不是技能名那条实线"


def test_the_lobby_skill_editor_saves_by_merging_the_current_overlay_table() -> None:
    """票 05 §2 / spec §2.6：一条技能一个编辑器（默认完整描述 + 可升级技能的逐级），
    保存 = **先 GET 当前整表再合并** → 整表 POST → 成功后重取 `/api/heroes` 并重绘。

    判据：
    1. 字段：默认完整描述 textarea（可多行）；`level_max > 1` 才有 1..`level_max` 各级
       textarea——文本自带「N级：」前缀（前端不加前缀），初值取覆盖层 `levels`、没填过就是
       空（**不预填**默认描述）；「保存」「取消」「恢复默认」三颗键；
    2. 保存接线：`api("/api/skill-texts")`（GET）在前、`post("/api/skill-texts", table)`（整表）
       在后，**每次现取**；「恢复默认」（或空文本）走 `delete table.skills[...]`；
       成功后 `loadHeroCatalog()` 重取 `/api/heroes` 并重绘本面板；
    3. 失败只写窗内可读提示（`lobbyTextEditorError`），不改本地显示、不收窗；
    4. 只改描述：保存体只写 `description` / `levels` 两格（不写技能名）；
    5. 编辑器与术语小窗共用 `panelOpen` 的**唯一**调用点（`openLobbyWindow` 那一处）。
    """
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")

    editor = _js_function(lobby_js, "openLobbySkillEditor")
    assert '"默认完整描述"' in editor, "字段一：默认完整描述"
    assert "skill.description" in editor, "默认完整描述的初值 = 服务端下发的 description"
    assert "skill.level_max" in editor and "skill.levels" in editor, (
        "逐级字段只在 `level_max > 1` 时出现，初值来自覆盖层 `levels`"
    )
    assert 'levels[String(level)] || ""' in editor, (
        "没填过的级就是空（不预填默认描述，也不从别的级借文案）"
    )
    for label in ("保存", "取消", "恢复默认"):
        assert f'label: "{label}"' in editor, f"编辑器要有「{label}」那一颗键"
    assert "openLobbyWindow({" in editor, "编辑器走全局面板窗的唯一打开口"
    fields = _js_function(lobby_js, "lobbyEditorField")
    assert '"textarea"' in fields and "input.value = value" in fields, (
        "字段是普通 textarea（多行，原样保留 `\\n`）"
    )
    assert 'setAttribute("data-level"' in fields, "逐级字段带 data-level（保存时按级收值）"

    commit = _js_function(lobby_js, "lobbySkillCommit")
    assert 'const current = await api("/api/skill-texts")' in commit, (
        "保存前先 GET 当前覆盖层（整表替换：拿缓存的旧表会抹掉别人的改动）"
    )
    assert "lobbyOverlayTable(current)" in commit, "合并到刚从服务端取回的那张表上"
    assert 'await post("/api/skill-texts", table)' in commit, "整表 POST 回去"
    assert commit.index('api("/api/skill-texts")') < commit.index('post("/api/skill-texts"'), (
        "先取后写（读 current → 合并 → 整表保存）"
    )
    assert "delete table.skills[state.skillId]" in commit, (
        "恢复默认（或空文本）= 把这条从覆盖层移除后整表保存（空文本不写）"
    )
    assert "table.skills[state.skillId] = entry" in commit, "保存只覆盖这一条技能的条目"
    assert 'description !== ""' in commit and 'field.input.value !== ""' in commit, (
        "空文本不写（description / 各级各自判空）"
    )
    assert "entry.description = description" in commit and "entry.levels = levels" in commit, (
        "保存体只写 description / levels 两格（不改技能名）"
    )
    assert "entry.name" not in commit and "name:" not in commit, "保存体不许带技能名"
    assert "lobbyTextEditorError(state, `保存失败：${error.message}`)" in commit, (
        "失败显示可读提示（不改本地显示）"
    )
    assert commit.index("lobbyTextEditorError(") < commit.index("closeLobbyTextEditor()"), (
        "失败那一支在收窗 / 重绘之前 return：本地显示原样不动"
    )
    assert "loadHeroCatalog()" in commit, "成功后重取 `/api/heroes` 并重绘技能全文"
    report = _js_function(lobby_js, "lobbyTextEditorError")
    assert "state.error.textContent = message" in report and "state.error.hidden = false" in report, (
        "可读提示写在窗内那一格（不弹原生 alert、不写别处）"
    )
    table = _js_function(lobby_js, "lobbyOverlayTable")
    for needle in ("source.skills", "source.terms", "return { skills, terms }"):
        assert needle in table, (
            f"合并用的整表只认 skills / terms 两格（别的键不往服务端带）：缺 {needle}"
        )

    assert lobby_js.count("panelOpen(") == 1, (
        "票 05 的两扇文案窗仍走 `panelOpen` 的**唯一**调用点（不新造第二套模态）"
    )
    opener = _js_function(lobby_js, "openLobbyWindow")
    assert "panelOpen(" in opener and "dismissible" not in opener, (
        "文案窗与三扇开局页窗共用同一扇壳、同一份缺省（可关）"
    )


def test_the_term_context_menu_offers_only_change_description() -> None:
    """票 05 §3 / spec §2.1、§2.6：右键点线下划线的术语 → 自定义菜单只出「更改描述」。

    判据：
    1. 菜单节点住所有 `<main>` 之外（与 `#skilltip` 同区），**只有一颗**「更改描述」；全仓
       静态文件里**没有**「屏蔽之」（spec §2.1 / §6：不做屏蔽与上下文锚）；
    2. 右键委托在 `#lobby-skill-list` 容器上：只认 `closest(".skill-term")`，命中才
       `preventDefault()`（别处浏览器菜单原样保留），没命中先把菜单收起来；
    3. 小窗：只读术语名 + 当前解释 textarea（可换行）+ 保存 / 取消 / 恢复默认；当前解释来自
       服务端分段（`description`）；
    4. 保存只写覆盖层的 `terms`（**不碰** `skills`），同样先 GET 再整表 POST、成功后重取
       `/api/heroes`；「恢复默认」把这条术语从 `terms` 里删掉。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")

    last_main = html.rindex("</main>")
    menu_at = html.index(f'id="{_TERM_MENU_ID}"')
    assert menu_at > last_main, "术语菜单节点必须住在所有 `<main>` 之外（与 `#skilltip` 同区）"
    assert menu_at > html.index('id="skilltip"'), "菜单与 `#skilltip` 同一区（排在它之后）"
    menu_html = html[menu_at:html.index("</div>", menu_at)]
    assert menu_html.count("<button") == 1, f"菜单**只有一项**「更改描述」：{menu_html}"
    assert "更改描述" in menu_html
    for path in sorted(STATIC_DIR.iterdir()):
        if path.suffix not in (".js", ".css", ".html", ".json", ".ini") or not path.is_file():
            continue
        assert "屏蔽之" not in path.read_text(encoding="utf-8"), (
            f"{path.name} 里出现「屏蔽之」：spec §2.1 / §6 明确不做屏蔽与上下文锚"
        )

    handler = _js_function(lobby_js, "lobbyTermContextMenu")
    assert 'closest(".skill-term")' in handler, "右键只认渲染出来的术语 span"
    assert handler.index('closest(".skill-term")') < handler.index("preventDefault()"), (
        "先认宿主、再拦默认菜单：非术语处不许 preventDefault"
    )
    assert "hideLobbyTermMenu()" in handler[:handler.index("preventDefault()")], (
        "没命中术语 ⇒ 收起自定义菜单、不拦浏览器默认菜单"
    )
    wire = _js_function(lobby_js, "wireLobbySkillPanel")
    assert 'addEventListener("contextmenu"' in wire and "lobbyTermContextMenu" in wire, (
        "右键委托挂在 `#lobby-skill-list` 容器上（列表每次重绘换节点，容器不换）"
    )
    assert 'addEventListener("click"' in wire and 'closest(".skill-edit")' in wire, (
        "「编辑」键同样走容器上的点击委托"
    )
    edit = _js_function(lobby_js, "lobbyTermEdit")
    assert "openLobbyTermEditor(" in edit and "hideLobbyTermMenu()" in edit, (
        "点「更改描述」= 收起菜单 + 开术语小窗"
    )
    term_editor = _js_function(lobby_js, "openLobbyTermEditor")
    assert '"术语（只读）"' in term_editor and "termName.textContent = name" in term_editor, (
        "术语名是只读文本（不是输入框）"
    )
    assert "lobbyEditorField(" in term_editor, (
        "当前解释是一个可换行的 textarea（与技能编辑器共用同一个字段口）"
    )
    for label in ("保存", "取消", "恢复默认"):
        assert f'label: "{label}"' in term_editor, f"术语小窗也要「{label}」那一颗键"
    assert "openLobbyWindow({" in term_editor, "术语小窗走全局面板窗的唯一打开口"
    commit = _js_function(lobby_js, "lobbyTermCommit")
    assert 'const current = await api("/api/skill-texts")' in commit
    assert 'await post("/api/skill-texts", table)' in commit
    assert "table.terms[state.name] = text" in commit, "保存写覆盖层的 `terms`（术语自己的解释）"
    assert "delete table.terms[state.name]" in commit, "恢复默认 = 把这条术语从 `terms` 里删掉"
    assert "table.skills[" not in commit, "术语小窗**不动**技能 / 牌描述"
    assert "lobbyTextEditorError(state," in commit and "loadHeroCatalog()" in commit


def test_the_lobby_editor_and_term_menu_styles_live_in_style_css() -> None:
    """票 05 §4：编辑器 / 右键菜单 / 术语点线 / 换行的样式住 `style.css`；不新增颜色变量。

    判据：
    1. 编辑器字段 / 错误行 / 菜单 / 菜单项 / 名字行 / 「编辑」键都在 `style.css` 里各有一条
       规则；
    2. 这些新规则里**不声明**任何颜色变量（只允许 `--dsu` 自给——几何 token，不是调色）；
       菜单住在所有 `<main>` 之外 ⇒ 与 `.skilltip` 同一个姿势自带 `--dsu`，字号 token 复用
       共用那一组（`.ctxmenu` 进那一组的名单，不另写一份 `--f*`）；
    3. 浮层的三条 document 监听没被本票碰（宿主属性 / 委托仍只住 `skill-tip.js`）。
    """
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    tip_js = (STATIC_DIR / "skill-tip.js").read_text(encoding="utf-8")

    selectors = (
        ".design-canvas .skillblock-head",
        ".design-canvas .skillblock .skill-edit",
        ".skill-editor",
        ".skill-editor-field textarea",
        ".skill-editor-error",
        ".ctxmenu",
        ".ctxmenu .ctxitem",
    )
    for selector in selectors:
        body = _css_rule_for(selector, positional=selector == ".ctxmenu")
        declared = set(re.findall(r"(--[a-z0-9-]+)\s*:", body))
        assert declared <= {"--dsu"}, (
            f"`{selector}` 声明了新的变量 {sorted(declared - {'--dsu'})}：本票不新增颜色变量"
        )
    menu = _css_rule_for(".ctxmenu", positional=True)
    assert "position: fixed" in menu, f"菜单按指针定位（JS 写 left/top）：{menu}"
    assert "--dsu: calc(min(100vw, 100vh * 16 / 9) / 1600)" in menu, (
        "菜单住在所有 `<main>` 之外 ⇒ 与 `.skilltip` 同姿势自带 `--dsu`"
    )
    assert re.search(r"\.design-canvas, \.script-confirm, \.skilltip, \.ctxmenu \{", style), (
        "菜单的字号 token 复用共用那一组（把 `.ctxmenu` 加进名单，不另写一份 `--f*`）"
    )
    assert tip_js.count("document.addEventListener(") == 3, (
        "票 05 不碰浮层的三条 document 监听（一次委托照旧）"
    )


_SCROLL_CONTAINERS = {
    ".hero-pool": (
        "将池窗的版本格列表：窗高按 `.pw[data-size=\"L\"]` 写死，版本格多时只有列表滚"
        "（票 03 把它从开局页正文搬进 L 窗，46vh 随之删掉）"
    ),
    ".promptbar .prompt-main": (
        "提示条正文槽：提示条自 2026-11-30 起**定高** 90dsu（长技能文案不再把它撑高压住手牌），"
        "超出的正文只在正文槽里滚，右端倒计时 / 动作键不动"
    ),
    # 2026-12-15 手感批：舞台中央处理区**不再是滚动容器**——用户实机口径是"舞台本来就在
    # 变动，上下滑块没法用"，改成固定一行 + 重叠步长（`table.js:applyStageStack`）。
    # 于是它从本表退休：这里少一格，`style.css` 那边也不许再有 `overflow-y: auto`。
    "#t-skills": "牌桌技能栏：给定高度比例，技能多了在这条竖条里滚，不撑高牌桌",
    ".modal-body": (
        "共享模态正文槽：标题 / 底栏固定，只有正文滚（弃牌堆仍靠它；武将详情窗覆盖成 "
        "`overflow: hidden`，改由 `.hero-detail .detail-text` 滚——票 05）"
    ),
    ".hero-detail .detail-text": (
        "武将详情正文的**文字栏**：立绘满高不滚，技能多 / 描述长时只有这一栏滚（票 05 起，"
        "登记项 `.modal-body` 保留给弃牌堆）"
    ),
    ".dialog-body": "询问弹窗正文槽：标题 / 提示条固定，只有正文滚",
    ".avatar-skills": "武将牌面技能栏：牌面高度固定，技能多时在栏内滚",
    ".dialog-reveal": "五谷整段结算的持久展示：询问正文收起，亮牌内容在它自己的槽里滚",
    ".pw-body": "面板窗正文槽：窗高按 data-size 档位写死，正文超出由它自己滚（split 布局时改由列表滚）",
    ".win-body": (
        "背包窗（原型 `.win-paper`）的正文槽：窗高 742dsu 写死，第一折是 24 格 + 详情，"
        "往下滚才是遗物 / 副本全局技能两组（用户 2026-12-03）；窗头 / 窗脚不动"
    ),
    ".design-canvas .skilllist": "开局页右栏技能全文区：描述原样印、再长也只在这块里滚（表 C 的判据）",
    ".design-canvas .hud-columns": (
        "棋盘右侧三栏（遗物 / 副本全局技能 / 标签）的共用容器：遗物 6 格与剧本级技能 ≤2 是"
        "固定格数，标签数量由库里的规则条数决定；三栏区吃读数区与动作区剩下的高度、超出时"
        "只在这里滚，HUD 的读数与「背包 / 离开棋局」不动（M8 票 35）"
    ),
    ".script-editor-list": (
        "编辑器左栏实体列表：左栏是字面 260dsu，列表吃剩余高度自己滚（票 07 把旧的 42vh 删掉）"
    ),
    ".ed-pane": (
        "编辑器右栏的页签正文：三块 pane 一次只显示一块，各自吃右栏剩余高度并内滚；"
        "页签头与五个动作键不动（票 07 / spec A10）"
    ),
    ".script-editor-skill-results": (
        "编辑器技能选择器的结果列表：内联在表单里、最多 30 条，超出在列表内滚（票 01）"
    ),
    ".script-editor-hero-results": (
        "编辑器「初始角色」武将选择器的结果列表：与技能选择器同形、最多 30 条，超出在列表内滚"
        "（M7 打磨批后续）"
    ),
    ".script-values-list": (
        "技能价值表的格子列表：顶部筛选区固定，225 格技能 + 6 条遗物只在这块里滚（票 02）"
    ),
}
"""滚动区登记表（spec A4）：`style.css` 里每个 `overflow-y: auto` 都必须在这里登记。

值是一句「为什么它可以滚 / 谁管它的高度」——允许随内容变的只有登记过的这几只盒子，
这就是「版式不因内容变」的机械判据。**新增滚动区必须显式登记**（未登记即红）。
"""


def test_the_scroll_containers_are_registered() -> None:
    """`style.css` 里每一条 `overflow-y: auto` 都在登记表里；登记表里也不留幽灵条目。"""
    actual: set[str] = set()
    for selector, body in _css_rules():
        if not re.search(r"overflow-y:\s*auto", body):
            continue
        actual.update(one.strip() for one in selector.split(","))
    registered = set(_SCROLL_CONTAINERS)
    assert actual == registered, (
        "滚动容器登记表与 style.css 漂移："
        f"未登记 {sorted(actual - registered)}；登记了但已不是滚动区 {sorted(registered - actual)}"
    )
    for selector, why in _SCROLL_CONTAINERS.items():
        assert isinstance(why, str) and len(why.strip()) >= 12, (
            f"滚动区登记要写清「为什么它可以滚 / 谁管它的高度」：{selector}"
        )


_CANVAS_VIEW_IDS = (
    "view-lobby",
    "view-script-board",
    "view-script-editor",
    "view-script-values",
)
"""四个 page view 吃设计画布（spec A1）；牌桌页与回放页不在其中（R8）。"""

_VH_VW_GEOMETRY = re.compile(r"\b(?:vh|vw)\b")
"""几何属性里不许出现的视口单位（`line-height` 不在此列）。"""


def test_the_boss_lose_four_is_automatic_and_has_no_confirmation() -> None:
    """Boss「失去 4 条出战技能」是规则效果：只读块 + 无按钮 + 结算体里没有确认字段。"""
    source = _loadout_source()
    block = _function_source(source, "scriptLoseBlock")
    assert 'data-auto' in block and '"1"' in block, f"自动段要能机械读出来：{block}"
    assert "无需确认" in block, "界面上要明说「无需确认」"
    assert "addEventListener" not in block, "自动段不接任何点击（不是选项）"
    assert "scriptDataButton" not in block, "自动段没有按钮"
    submit = _function_source(source, "scriptSettleSubmit")
    assert '"confirm' not in submit and "'confirm'" not in submit, (
        "结算请求里不许有确认字段（失去 4 条不可确认、不可关掉）"
    )
    pick = _function_source(source, "scriptSettlePickDialog")
    # 2026-12-03：那段「失去 4 条」从选卡窗里搬出来、独占一扇窗（用户实机：挤在选卡纸里会把
    # 三张卡推到窗脚下面、挡住后续选卡）。判据跟着挪到流程那一级。
    stage = _function_source(source, "scriptSettleNextStage")
    assert "flow.boss && !flow.loseShown" in stage, "Boss 先弹「失去」那扇窗，说完才进选卡"
    assert "scriptSettleLoseDialog(flow)" in stage, "那一扇窗的入口是 `scriptSettleLoseDialog`"
    assert "scriptLoseBlock" not in pick, "失去块不许再放回选卡纸"


def test_the_prices_and_coins_are_only_printed_from_the_server_payload() -> None:
    """票 22 的备注：铜钱 / 价格 / 折价数字**一律服务端下发**，前端不重算（避免第二份真相）。

    机械判据：价格表的名字（`RARITY_PRICES`）与四个价（3 / 6 / 15 / 30）都不在脚本里；
    前端对 `price` 只有赋值与比较，没有乘除；铜钱只读 `run.coins` / 结算事件里的数。
    """
    source = _loadout_source()
    assert "RARITY_PRICES" not in source, "价格表只有一份真源（`sgs.data`），前端不许再抄"
    assert not re.search(r"\bprice\s*[*/]", source), "前端不许按稀有度乘价"
    assert not re.search(r"[*/]\s*\bprice\b", source), "前端不许按稀有度乘价"
    assert not re.search(r"\bcoins\s*[-+*/]=", source), "铜钱记账在服务端（前端只印数）"
    # 价的读取口只有服务端下发的 `catalog[id].price` 与结算事件里的 `coins`。
    assert "raw.price" in source and "Number.isInteger(raw.price)" in source
    assert "event.coins" in source and "run.coins" in source
    # 三个价常量的字面量不许出现在脚本里（`15 铜钱` / `折 10` 之类也是第二份真相）。
    for literal in ("折 10 ", "折 3 ", "15 铜钱", "30 铜钱"):
        assert literal not in source, f"价格字面量不许写进前端：{literal!r}"


_LOADOUT_LIBRARY_FIXTURE = (
    REPO_ROOT / "tests" / "support" / "fixtures" / "script-loadout-library.json"
)
"""烟测整备 / 结算面的进料（票 22）：入口事件房 → 商店 / 战斗 / 问号房 → 出口。"""


def test_the_loadout_smoke_library_is_a_valid_script_library() -> None:
    """票 22 的进料先过**真**库校验器：烟测不再自己判断"这份库能不能跑"。

    判据是烟测那几条断言的**前置**：入口事件房（+9 铜钱 / 一个被标签锁住的选项 / 一个
    给技能的选项）、一个商店、一个问号房（揭晓事件房 = 内层玩家流程）、一个出口商店。
    """
    from sgs.data import RoomKind, load_script_library

    library = load_script_library(
        _LOADOUT_LIBRARY_FIXTURE.read_bytes(), file=str(_LOADOUT_LIBRARY_FIXTURE)
    )
    script = library.scripts[0]
    layer = script.layers[0]
    nodes = {node.id: node for node in layer.nodes}

    assert [node.id for node in layer.nodes if node.col == 0] == ["e1", "b1"], (
        "两个入口：事件（拿钱 / 折价）与战斗（满包三选一）各一条路"
    )
    assert nodes["e1"].room == "room.event.coins"
    assert nodes["o1"].col == layer.grid.cols - 1, "出口商店落在最后一列（结算即通关）"

    rooms = {room.id: room for room in library.rooms}
    assert rooms["room.event.coins"].kind is RoomKind.EVENT
    assert rooms["room.shop"].kind is RoomKind.SHOP
    assert rooms["room.unknown.event"].kind is RoomKind.UNKNOWN
    assert rooms["room.unknown.event"].pool[0].room == "room.reveal.event", (
        "问号房要揭晓一个事件房（烟测据此断「按内层房间的流程走」）"
    )
    assert rooms["room.reveal.event"].kind is RoomKind.EVENT
    assert rooms["room.battle"].battle.victory.kind.value == "survive_rounds", (
        "战斗房的胜负条件要能两轮内收口（烟测只摆 pending，不打这一场）"
    )

    event = next(item for item in library.events if item.id == "ev.coins")
    assert [option.text for option in event.options] == [
        "收下铜钱",
        "帮他们修寨",
        "领一本技能书",
        # M8 票 37：转化台要有一条**真端点**的进料（事件选项先发三条同势力技能、再开台），
        # 烟测据此走「事件 → 转化台 → 取消（回地图）」整条路，不靠克隆的假 pending。
        "把三条技能交给神秘商人（开转化台）",
    ]
    assert event.options[1].requires.flags == ("flag.never",), "锁住的选项（服务端判）"
    assert [(effect.kind, effect.skill) for effect in event.options[2].effects] == [
        ("grant_skill", "hero.zhangfei.paoxiao")
    ], "满包时这条会被服务端折成铜钱（烟测读那个数）"
    assert [(effect.kind, getattr(effect, "skill", None)) for effect in event.options[3].effects] == [
        ("grant_skill", "hero.liubei.rende"),
        ("grant_skill", "hero.guanyu.wusheng"),
        ("grant_skill", "hero.zhangfei.paoxiao"),
        ("open_convert", None),
    ], "开台前先发三条（同一批效果按顺序结算），再 open_convert（票 37 的进料）"


def test_the_convert_face_is_the_prototype_paper_with_the_abandon_exit() -> None:
    """M8 票 37（2026-12-03 追加裁定 1 / 2）：转化台照原型 `showConvert` / `.convert-*` 整段搬。

    - markup / 类名 / 文案 / 键序逐字照原型（`.convert-paper` + `.room-seal`「化」+ kicker +
      标题 + `.convert-slots`（3 张真技能卡 + 箭头 + 问号）+ `.convert-rules` +
      `.convert-range` + `.convert-actions`）；卡面走 `skillCardPaint` 这一份唯一绘制。
    - 「取消（回地图）」= 放弃：一条 `settle {abandon: true}`，回包到了 `scriptBoardShow`
      回大节网格，**不**弹「结算结果」面（原型 `#convert-cancel` 的 `backToMap()`）。
    - 旧行式面板（`.script-convert*` / 背包行选择器）与「取消（回事件选项）」的回看面整体退役。
    - 续档缺口：`scriptContinueRun` 在进棋盘之前关掉「剧本」窗（否则节点面被占着的模态挡回）。
    - 2026-12-03 验收第二轮：投入确认窗吃同款纸壳（R 档）；三条投入各自从卡位飞向产物槽，
      产物再从产物槽飞进背包（结算清单不再把 `converted` 的四个名字一起飞成 4 束）。
    - 2026-12-03 验收第三轮：产物槽揭晓成真技能卡（与投入卡同一份 `skillCardPaint`：
      稀有度材质 / 炫彩 / 名字 / 拥有者 / 服务端价），不是一直挂「？」。
    """
    source = _loadout_source()
    face = _function_source(source, "scriptFaceRenderConvert")
    for needle in (
        "convert-paper", "room-seal", "convert-kicker", "convert-slots", "convert-arrow",
        "convert-result", "convert-rules", "convert-range", "convert-actions",
        "SCRIPT_CONVERT_RULES", "scriptConvertCoinRange",
        "取消（回地图）", "投入并转化",
    ):
        assert needle in face, f"转化台要有 {needle!r}（原型 showConvert 2427–2482）"
    slot = _function_source(source, "scriptConvertSlot")
    assert "skillCardPaint" in slot, "槽里是技能价值表那一份真卡面（不是名字 + 拥有的文字行）"
    assert face.index('"btn-ghost"') < face.index('"btn-primary"'), (
        "动作区顺序照原型：取消（回地图）在前、投入并转化在后"
    )
    assert '"convert-cancel"' in face and '"convert-go"' in face, (
        "id 照原型（`#convert-cancel` / `#convert-go`）"
    )
    picked = _function_source(source, "scriptConvertPicks")
    assert "scriptLoadoutSlots" in picked and "scriptConvertEligible" in picked, (
        "照原型 `state.bag.slice(0, 3)`：按格序取背包前三条（无势力技能跳过）"
    )
    abandon = _function_source(source, "scriptConvertAbandon")
    assert "abandon: true" in abandon and "scriptSettleSubmit" in abandon, (
        "「取消（回地图）」发票 36 的 abandon 出口"
    )
    submit = _function_source(source, "scriptSettleSubmit")
    assert "body.abandon = true" in submit, "端点体里要显式带 abandon（不拿空 picks 冒充）"
    assert "target.abandon && response.board" in submit and "scriptBoardShow(response.board)" in submit, (
        "放弃回包到了就回大节网格；不经过 `scriptSettleShowResult`"
    )
    for retired in (
        "script-convert-picks", "script-convert-bag", "script-convert-slot",
        "function scriptConvertToggle", "function scriptConvertCancel",
        "function scriptFaceRenderEventBack", "取消（回事件选项）",
    ):
        assert retired not in source, f"旧行式面板 / 回看面随票 37 退役：{retired!r}"
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for needle in (
        ".convert-paper", ".convert-kicker", ".convert-slots", ".convert-slot",
        ".convert-arrow", ".convert-result", ".convert-rules", ".convert-range",
        ".convert-actions", ".room-seal", ".btn-primary",
    ):
        assert needle in style, f"style.css 要照 proto.css 搬 {needle}"
    # 2026-12-03 验收第二轮：确认窗同款纸壳 + 产物槽落定闪。
    assert '[data-dialog="convert-confirm"]' in style, (
        "投入确认窗吃结算那套纸壳（同款纸 / 朱印 / 窗头窗脚）"
    )
    assert ".convert-result.is-landed" in style, (
        "三束投入落到产物槽时按品质色亮一下（与麻布包的落定同一个语言）"
    )
    confirm = _function_source(source, "scriptConvertConfirm")
    assert 'size: "R"' in confirm and '"convert-confirm"' in confirm, (
        "确认窗与三选一 / 遗物 / 结果同款纸壳（R 档）"
    )
    action = confirm[confirm.index('label: "确认投入"'):]
    assert action.index("scriptFaceRender") < action.index("scriptConvertSubmit"), (
        "确认之后先把转化台铺回来（三张卡要有起飞点），再提交"
    )
    invest = _function_source(source, "scriptConvertInvestFlight")
    assert all(needle in invest for needle in (
        "scriptConvertSlotCards", "scriptConvertResultNode", "SgsComet.fly",
    )), f"三条投入要各自从卡位飞向产物槽：{invest}"
    commit = _function_source(source, "scriptConvertSubmit")
    assert "scriptConvertInvestFlight" in commit and "investAt" in commit, (
        "提交时三束投入先起飞，并记下起飞时刻（回包那边等它们落定）"
    )
    finish = _function_source(source, "scriptConvertFinish")
    assert all(needle in finish for needle in (
        "scriptConvertResultNode", "SgsComet.fly", "scriptSettleShowResult",
        "scriptConvertRevealProduct",
    )), f"产物要从产物槽飞进背包，落定后才铺结果窗：{finish}"
    reveal = _function_source(source, "scriptConvertRevealProduct")
    assert "skillCardPaint" in reveal and '"is-got"' in reveal, (
        "产物槽揭晓成真技能卡（与投入卡同一份卡面 UI），不是一直挂着「？」"
    )
    assert ".convert-result.is-got" in style, (
        "产物槽里的卡与投入卡同宽同高（外框让位给卡的稀有度边框）"
    )
    assert "scriptConvertFinish" in submit, "转化（非放弃）回包走产物那一束的收尾"
    gains = _function_source(source, "scriptSettleFlyGains")
    assert "skills" in gains and "converted" not in gains, (
        "结算清单只飞 skills；converted 由产物槽那一束负责（否则投入三条 + 产物 = 4 束）"
    )
    lobby = (STATIC_DIR / "script-lobby.js").read_text(encoding="utf-8")
    cont = _function_source(lobby, "scriptContinueRun")
    assert "panelClose" in cont and "restashLobbyWindows" in cont, (
        "续档进棋盘前关「剧本」窗 + 把三块送回寄存格"
    )
    assert cont.index("panelClose") < cont.index("scriptBoardShow"), (
        "关窗必须在 `scriptBoardShow`（节点面开窗）之前"
    )


# ---------------------------------------------------------------------------
# M7 票 23：战斗侧三处显示（友 / 敌 + 敌人模板名 + 副本全局技能标签）+ 只读遗物栏
#
# 战斗界面**零新增**：剧本局的战斗就是现有身份局牌桌（D27）。这一节钉的是静态面——
# 显示位住在那张牌桌里、换场只有一份实现、烟测进料先过真库校验器；行为归
# `ui_smoke.mjs` 的 M7-23a–m，载荷 / 投影归 `tests/test_web.py`。
# ---------------------------------------------------------------------------

_BATTLE_LIBRARY_FIXTURE = (
    REPO_ROOT / "tests" / "support" / "fixtures" / "script-battle-library.json"
)
"""烟测战斗显示的进料（票 23）：入口事件房（给遗物）+ 入口 2v3 战斗房（敌方全局技能）+ 出口。"""


def test_the_battle_smoke_library_is_a_valid_script_library() -> None:
    """票 23 的进料先过**真**库校验器：烟测不再自己判断"这份库能不能跑"。

    判据是烟测那几条断言的**前置**：一个给遗物的事件房、一场 2v3（主角 + 1 名 AI 队友 vs
    3 名模板敌人，敌方带一条副本全局技能）、一个出口。
    """
    from sgs.data import GlobalSkillSide, RoomKind, load_script_library

    library = load_script_library(
        _BATTLE_LIBRARY_FIXTURE.read_bytes(), file=str(_BATTLE_LIBRARY_FIXTURE)
    )
    script = library.scripts[0]
    layer = script.layers[0]
    nodes = {node.id: node for node in layer.nodes}
    rooms = {room.id: room for room in library.rooms}

    assert [node.id for node in layer.nodes if node.col == 0] == ["g1"], (
        "一个入口（事件房拿遗物）；战斗房在它之后（列 = 进度轴）"
    )
    assert nodes["g1"].room == "room.gift"
    assert nodes["o1"].col == layer.grid.cols - 1, "出口落在最后一列"
    assert rooms["room.gift"].kind is RoomKind.EVENT
    assert rooms["room.exit"].kind is RoomKind.SHOP

    battle = rooms["room.battle"].battle
    assert rooms["room.battle"].kind is RoomKind.STORY
    assert len(battle.allies) == 1 and len(battle.enemies) == 3, "2v3：主角 + 1 名 AI 队友 vs 3 名敌人"
    assert battle.victory.kind.value == "survive_rounds", (
        "胜负条件要能在两轮内收口（烟测用真端点把这一场打到终局）"
    )
    assert [reference.skill for reference in battle.global_skills] == ["gs.enemy"]
    assert battle.global_skills[0].scale is None, "房间级引用只点名技能（区间取库内定义）"

    global_skill = next(item for item in library.global_skills if item.id == "gs.enemy")
    assert global_skill.side is GlobalSkillSide.ENEMY, "只对敌方生效（烟测断友方座位没有标签）"
    assert (global_skill.scale.hp, global_skill.scale.draw, global_skill.scale.slash) == (
        (1, 1),
        (0, 0),
        (1, 1),
    ), "三档区间要**定值**：物化进 header 的数值是烟测断言的唯一真源"

    event = next(item for item in library.events if item.id == "ev.relic")
    assert [(effect.kind, effect.relic) for effect in event.options[0].effects] == [
        ("grant_relic", "equip.crossbow"),
        # 票 34：第二件是 `relic.*`（不是 `equip.*`）——烟测据此断"遗物栏印中文、不印 id"。
        ("grant_relic", "relic.extra_draw"),
    ], "入口事件房给的两件遗物就是战斗 grants 的来源（烟测断遗物栏）"


def test_the_pve_display_slots_live_inside_the_identity_table() -> None:
    """三处显示 + 遗物栏 + 战斗中的退出入口是**牌桌表面**的增量，不是第四个战斗 view。

    本用例只断言**静态结构**（票 35：不在这里假装断言运行时行为）：

    - 结构：新节点全部住在 `#view-table` 与 `#view-replay` 之间那一段里（牌桌页内部），
      `VIEW_NAMES` 仍是四页、没有第二个战斗页；
    - 缺省收起：四个节点都带 `hidden`（只是**初始态**，不是"运行期由谁决定"）；
    - 文案只住一处：副本全局技能标签的拼法只有 `seat-view.js:pveGlobalText` 一份。

    **"显隐只由服务端载荷决定"不在这里判**（静态 HTML 读不出运行时行为）——它由已有的
    `tests/support/ui_smoke.mjs` 钉住：**M7-23g**（遗物栏按载荷里的遗物打开、全局技能标签
    在载荷没有时收起）、**M7-23i**（「回棋盘结算」恒隐藏：终局出口改由 `battle-end`
    面板窗接管，battle-letter-fx 票 02）、
    **M7-29a**（战斗退出键缺省收起）。"退出确认框 / `suspend` 只有票 20 那一份"由
    `test_the_board_to_table_jump_has_exactly_one_implementation` 的入口唯一性断言兜住。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    inside = html[table_start:replay_start]

    for needle, label in (
        ('id="t-self-global"', "副本全局技能标签"),
        ('id="t-self-relics"', "只读遗物栏"),
        ('id="btn-t-pve-return"', "回棋盘结算的出口"),
        ('id="btn-t-pve-exit"', "战斗中的退出入口"),
    ):
        assert needle in inside, f"牌桌视图里缺少{label}的挂载点：{needle}"
        tag = inside[inside.index(needle) - 120 : inside.index(needle) + 200]
        assert re.search(r"\bhidden\b", tag), f"{label}缺省必须收起（数据决定显示）：{tag}"

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    view_names = re.search(r"const VIEW_NAMES = \[(.*?)\]", core, re.S)
    assert view_names is not None, "找不到 VIEW_NAMES"
    assert [name.strip().strip('"') for name in view_names.group(1).split(",") if name.strip()] == [
        "lobby",
        "table",
        "replay",
        "script-board",
        "script-editor",
        "script-values",
    ], "六页：三视图 + 棋盘 + 编辑器 + 价值表，**没有**第二个战斗页（D27：不新增战斗 view）"

    seat_view = (STATIC_DIR / "seat-view.js").read_text(encoding="utf-8")
    assert seat_view.count("function pveGlobalText(") == 1, "标签文案只许有一份实现"
    for path in sorted(STATIC_DIR.glob("*.js")):
        text = path.read_text(encoding="utf-8")
        if path.name == "seat-view.js":
            continue
        assert "副本全局技能（" not in text, f"标签文案在 {path.name} 里又拼了一份"


def test_the_board_to_table_jump_has_exactly_one_implementation() -> None:
    """棋盘 ↔ 牌桌只有一条换场实现（不复制 `table.js`、不把会话重置抄第二遍）。

    - 一份新会话的首屏：`session.js:startSessionView` 定义一次，两个调用点
      （开局页建局 / 剧本战斗进牌桌）都调它；`applyView(body)` + `show("table")` 那一对
      只许出现在它里面；
    - 换场：`script-loadout.js:scriptBattleEnter` 定义一次，`script-board.js` 的
      `scriptBoardEnterNode` 在拿到 `session_id` 时调它一次（进节点 = 换到牌桌）。
    """
    session_js = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    loadout_js = (STATIC_DIR / "script-loadout.js").read_text(encoding="utf-8")
    board_js = (STATIC_DIR / "script-board.js").read_text(encoding="utf-8")

    assert session_js.count("function startSessionView(") == 1
    entry = _js_function(session_js, "startSessionView")
    assert 'show("table")' in entry and "applyView(body)" in entry, (
        "换会话的入口必须在 startSessionView 里（切页与回放只有这一条路）"
    )
    assert 'show("table")' not in lobby_js, "开局页不许再抄一份切页"
    assert "startSessionView(body)" in lobby_js, "开局页建局成功之后走同一个入口"
    assert "startSessionView(view)" in loadout_js, "剧本战斗进牌桌走同一个入口"

    assert loadout_js.count("async function scriptBattleEnter(") == 1
    # 2026-12-02：`scriptBoardEnterNode` 拆成「表现包装 + Now（网络 / 切视图）」，
    # 换牌桌那一跳仍在 Now 里（唯一一处）。
    board_entry = _js_function(board_js, "scriptBoardEnterNodeApply")
    assert board_entry.count("scriptBattleEnter(body)") == 1, (
        "进战斗节点之后必须换到牌桌（写在 scriptBoardEnterNodeApply 里，黑场之后）"
    )
    assert "session_id" in board_entry, "判据是服务端棋盘体的 session_id（不前端造会话）"
    # 牌桌脚本本身不许被复制一份（剧本层的显示位是"调用时解析"的钩子，不是第二份牌桌）。
    assert "function renderTable(" not in loadout_js and "function renderTable(" not in board_js
    assert loadout_js.count("function scriptBattleTableSync(") == 1
    table_js = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    assert table_js.count("scriptBattleTableSync(view)") == 1, (
        "自己的武将块渲染之后要调剧本层的显示位同步（调用时解析）"
    )


# ---------------------------------------------------------------------------
# M7 票 25：剧本编辑器视图（实体列表 / 网格拖放 / 画边 / 解除连线 / 校验面板）
# ---------------------------------------------------------------------------

_EDITOR_JS = STATIC_DIR / "script-editor.js"
"""编辑器的唯一实现文件（spec §4 的脚本表：`script-editor.js`）。

节点图**不在这里画**：它调 `script-board.js:scriptGraphRender` 的 `mode: "editor"` 分支
（D26 / 票 21 的唯一性断言继续盯着 `class="script-edge"` 与 `scriptGraphRender` 的定义处）。
"""

_EDITOR_LIBRARY_FIXTURE = (
    REPO_ROOT / "tests" / "support" / "fixtures" / "script-editor-library.json"
)
"""烟测编辑器进料：两个大节、五类房间、七张表都非空、一条带条件的边、一条死路。"""


def test_the_script_editor_view_sits_after_the_replay_view() -> None:
    """spec §4「位置纪律」：编辑器视图在两个新视图的**最后**（回放视图之后）。

    与 M7-21a / M7-25a 同源：烟测有两处字符串切片以牌桌视图 / 回放视图那两个 `main` 的
    id 为锚点，故连注释里都不写它们的字面量——这里断言的是**结构**位置。

    另钉两件事：
    - `core.js:VIEW_NAMES` 是 `show()` 的遍历面，新页必须进它，否则 `show("view-script-editor")`
      会把编辑器页显示出来却**不收起**上一页（叠页）；
    - 编辑器脚本必须**复用** `script-board.js` 的渲染入口（`scriptGraphRender`），
      自己不再写一份连线 / SVG（`script-edge` / `script-graph-svg` 只许出现在渲染器里）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    board_start = html.index('id="view-script-board"')
    editor_start = html.index('id="view-script-editor"')

    assert replay_start < board_start < editor_start, (
        "两个新视图都排在回放视图之后，且编辑器在棋盘之后（位置纪律）"
    )
    between = html[table_start:replay_start]
    assert "script-editor" not in between, (
        "编辑器的节点不许插在牌桌视图与回放视图之间（两处字符串切片断言的锚点在那里）"
    )

    for needle in (
        'id="script-editor-kinds"',
        'id="script-editor-list"',
        'id="script-editor-form"',
        'id="script-editor-tree"',
        'id="script-editor-layer"',
        'id="script-editor-graph"',
        'id="script-editor-grid-rows"',
        'id="script-editor-grid-cols"',
        'id="btn-script-editor-grid-save"',
        'id="script-editor-edge-from"',
        'id="script-editor-edge-to"',
        'id="btn-script-editor-edge-draw"',
        'id="script-editor-edges"',
        'id="script-editor-errors"',
        'id="btn-script-editor-new"',
        'id="btn-script-editor-edit"',
        'id="btn-script-editor-clone"',
        'id="btn-script-editor-rename"',
        'id="btn-script-editor-delete"',
        'id="btn-script-editor"',
        'id="btn-script-editor-reload"',
        'id="script-editor-nav-lobby"',
    ):
        assert needle in html, f"编辑器视图缺挂载点：{needle}"

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    view_names = re.search(r"const VIEW_NAMES = \[(.*?)\]", core, re.S)
    assert view_names is not None, "找不到 VIEW_NAMES"
    names = [name.strip().strip('"') for name in view_names.group(1).split(",") if name.strip()]
    assert names == [
        "lobby", "table", "replay", "script-board", "script-editor", "script-values",
    ], (
        "六页：三视图 + 棋盘 + 编辑器 + 技能价值表（`show()` 的遍历面必须与 index.html 的视图次序一致）"
    )
    nav = re.search(r"const NAV_BUTTONS = \{(.*?)\n\};", core, re.S)
    assert nav is not None, "找不到 NAV_BUTTONS"
    assert '"script-editor": [' in nav.group(0), "编辑器页要有自己的导航三键（顶栏同一组）"

    srcs = _script_srcs()
    assert "script-editor.js" in srcs, f"编辑器的脚本不在清单里：{srcs}"
    at = srcs.index("script-editor.js")
    assert srcs[at - 1] == "script-loadout.js", (
        "编辑器脚本接在剧本族脚本的最后（棋盘渲染器已在它之前加载）"
    )
    assert srcs[-1] == "main.js", "wireScriptEditor() 在 main.js 的 wire() 里调，清单仍是 main.js 最后"

    assert _EDITOR_JS.exists(), "票 25 的编辑器必须是单独一份脚本（spec §4 的脚本表）"
    editor = _EDITOR_JS.read_text(encoding="utf-8")
    assert editor.count("scriptGraphRender(") >= 1, "编辑器必须调棋盘那一份共用渲染器（D26）"
    assert 'mode: "editor"' in editor, '编辑器语境必须显式走 `mode: "editor"`（不画状态色）'
    assert "function scriptGraphRender(" not in editor, "渲染入口只许有一处定义（在 script-board.js）"
    assert "script-edge" not in editor and "script-graph-svg" not in editor, (
        "编辑器不许另画一份连线 / SVG（第二份画法会在唯一性断言上红）"
    )
    assert not re.search(r"[`\"']st-", editor), (
        "编辑器不画玩家状态色（`st-*` 类只由 script-board.js 的状态派生拼出）"
    )
    assert "function scriptConfirm(" not in editor, "确认框只许有票 20 那一个壳（script-lobby.js）"
    assert "scriptConfirm(" in editor, "编辑器的删除确认要复用剧本层唯一的模态壳"
    assert '"use strict";' in editor, "新脚本必须是经典严格脚本（清单用例钉首条语句）"
    assert not re.search(r"^\s*(?:import|export)\b", editor, re.M), (
        "不得使用 ESM：本仓只允许按 index.html 顺序加载的普通脚本"
    )


def test_the_editor_smoke_library_is_a_valid_script_library() -> None:
    """烟测的编辑器进料先过**真**库校验器：红要在断言上，不在 400 上。

    同时钉住烟测要用的结构事实：两个大节（验「删被剧本挂着的大节」）、`b2` 有入边也有出边
    （验「删节点连带删连线」）、`tpl.grunt` 被 `room.story` 引用（验共享引用的删除确认框）、
    `room.unknown` 的问号池两项（验加权池编辑）。
    """
    from sgs.data import load_script_library

    library = load_script_library(
        _EDITOR_LIBRARY_FIXTURE.read_bytes(), file=str(_EDITOR_LIBRARY_FIXTURE)
    )
    assert len(library.scripts) == 1
    script = library.scripts[0]
    assert [layer.id for layer in script.layers] == ["L1", "L2"], "两个大节"
    layer = script.layers[0]
    assert len(layer.nodes) == 10 and len(layer.edges) == 17, "第一层：10 个节点 / 17 条边"
    nodes = {node.id: node for node in layer.nodes}
    assert nodes["b2"].row == 1 and nodes["b2"].col == 1
    incident = [edge for edge in layer.edges if "b2" in (edge.from_, edge.to)]
    assert len(incident) == 5, "b2 有入边也有出边（删它要连带删 5 条）"
    rooms = {room.id: room for room in library.rooms}
    assert rooms["room.unknown"].pool and len(rooms["room.unknown"].pool) == 2
    templates = {template.id: template for template in library.templates}
    assert templates["tpl.grunt"].random.count == (1, 2), "随机池那一路（与固定对手并列展示）"
    assert templates["tpl.brute"].random.count == (0, 0), "固定对手那一路（count = [0, 0]）"
    story = rooms["room.story"].battle
    assert story is not None
    assert [seat.template for seat in story.enemies] == ["tpl.grunt", "tpl.brute"], (
        "tpl.grunt 被共享引用：删它之后校验面板必须立刻出现悬空条目"
    )


# ---------------------------------------------------------------------------
# ui-one-screen 票 06：技能详情浮层（spec A8 / §8 R7）
#
# 三层判据，各自落在唯一真源上：
# 1. **一次委托**：`skill-tip.js` 里对浮层只挂一组 document 级监听（mouseover /
#    mousemove / mouseout），宿主侧只靠 `data-skill` 属性——没有逐节点监听这回事。
# 2. **正文只来自目录行的 `desc`**（spec §8 R7）：真目录行喂进 `skillTipShow`，逐字断言；
#    没有目录行 ⇒ 这一层不弹（票 08 拍板的读法），前端零正则、零 `slice`、零第二份文案。
# 3. **翻转判据是纯函数**：`skillTipPlace(...)` 吃数字（设计单位），喂四种情形到 node 里
#    直接算——右上 / 左下 / 右下角 / **窗内宿主**（bounds = 那扇窗）。
# 行为（覆盖七处面 / 重绘后仍工作 / 收起 / 无目录行不弹）归烟测 `UI1-30..33`。
# ---------------------------------------------------------------------------

_SKILL_TIP_JS = STATIC_DIR / "skill-tip.js"
_SKILL_TIP_CSS_SELECTOR = ".skilltip"
_DESCRIPTIONS_JSON = Path("tools") / "sgs_web" / "descriptions.json"


def _skill_tip_rule() -> str:
    """`.skilltip` **自己**那条规则（它的选择器也出现在共用 `--f*` 的分组里，别取错）。

    取法：按逗号拆选择器，只要 `.skilltip` 单独出现在某一组里就算；再挑带 `position:`
    的那条（浮层的位置 / 尺寸 / 层级住这一条）。找不到 / 多于一条都算红。
    """
    groups = [
        body
        for selector, body in _css_rules()
        if _SKILL_TIP_CSS_SELECTOR in [one.strip() for one in selector.split(",")]
    ]
    assert groups, f"style.css 里找不到 `{_SKILL_TIP_CSS_SELECTOR}` 自己的规则"
    positional = [body for body in groups if re.search(r"(?m)^\s*position:", body)]
    assert len(positional) == 1, (
        f"`{_SKILL_TIP_CSS_SELECTOR}` 的位置规则应当只有一条：{groups}"
    )
    return positional[0]


def _skill_tip_source() -> str:
    assert _SKILL_TIP_JS.exists(), (
        "票 06 的浮层必须是单独一份脚本 `tools/sgs_web/static/skill-tip.js`（票面 Touches）"
    )
    return _SKILL_TIP_JS.read_text(encoding="utf-8")


def _run_skill_tip_probe(source: str, name: str) -> dict:
    """跑一份 node 探针（`cwd` = 仓根，探针自己 `readFileSync` 真脚本），拿它的 JSON 读数。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / name
        probe.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"{name} 探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


_SKILL_TIP_PAYLOAD_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 载荷 = 一份**真目录行**（形状与 `sgs_web/script_runs.py:_catalog_item` 下发的一致），
 * 外加一份快照：同 id 的技能对象里放的是**未裁**全文（票 08 要断的就是浮层不读它）。 */
const payload = __PAYLOAD__;

/* 最小 DOM：浮层的形状口只有 `$("skilltip")` 与 `document.createElement`（见 `skillTipLine`）。 */
const tip = {
  hidden: true, className: "", textContent: "", children: [], style: {},
  appendChild(child) { this.children.push(child); return child; },
  set innerHTML(value) { if (value === "") this.children = []; },
  get innerHTML() { return ""; },
};
const icon = (tag) => ({
  tag, className: "", textContent: "", children: [], style: {},
  appendChild(child) { this.children.push(child); return child; },
});
const document = { addEventListener() {}, createElement: icon };
const context = vm.createContext({
  console, JSON, Object, Array, Number, String, Math,
  document,
  $: (id) => (id === "skilltip" ? tip : null),
  state: payload.state,
  /* 名字 / 类别的读口是整备面那一份（`scriptItemRow` 真实现读的也是同一个 `catalog`）。 */
  scriptItemRow: (id) => {
    const raw = payload.catalog[id];
    if (!raw) return { id: String(id), name: String(id), kind: "skill", rarity: null, price: null };
    return {
      id: String(id),
      name: String(raw.name || id),
      kind: raw.kind === "relic" ? "relic" : "skill",
      rarity: raw.rarity || null,
      price: Number.isInteger(raw.price) ? raw.price : null,
    };
  },
  scriptPriceText: (row) => (row && row.price ? `${row.price} 铜钱` : ""),
  SCRIPT_ITEM_KIND_LABELS: { skill: "技能", relic: "遗物" },
});
vm.runInContext(readFileSync("tools/sgs_web/static/skill-tip.js", "utf8"), context, {
  filename: "skill-tip.js",
});

const flatten = (node, out = []) => {
  for (const child of node.children) {
    out.push([child.className, child.textContent]);
    flatten(child, out);
  }
  return out;
};
const show = (skillId) => {
  tip.children = [];
  tip.hidden = true;
  const returned = vm.runInContext(`skillTipShow(${JSON.stringify(skillId)}, {})`, context);
  const parts = flatten(tip);
  const desc = parts.filter(([className]) => className === "tt-desc");
  return {
    returned: returned === null ? null : returned.desc,
    visible: tip.hidden !== true,
    desc: desc.length ? desc[0][1] : null,
    text: parts.map(([, text]) => text).join(" | "),
  };
};
process.stdout.write(JSON.stringify({
  withRow: show(payload.withRowId),
  withoutRow: show(payload.withoutRowId),
  rowWithoutDesc: show(payload.rowWithoutDescId),
}));
"""


def _skill_tip_payload_probe(payload: dict) -> dict:
    """把 `payload` 嵌进探针源码跑一遍（同一份脚本，换载荷 = 换读数）。"""
    source = _SKILL_TIP_PAYLOAD_PROBE.replace(
        "__PAYLOAD__", json.dumps(payload, ensure_ascii=False)
    )
    return _run_skill_tip_probe(source, "skill_tip_payload_probe.mjs")


def test_the_skill_tip_reads_the_description_from_the_payload() -> None:
    """正文只来自目录行的 `desc`（spec §8 R7）——判据走**真载荷路径**，不是 grep 源码。

    喂给 `skillTipShow` 的是一份**真目录行**：`id / name / kind / rarity / price / desc`，
    其中 `desc` 取自服务端同一条口（`display_skill_description`），同 id 的未裁全文
    （`skill_description`，带「本仓…：」注记）同时放进快照。四条读数：

    1. **有目录行** ⇒ 浮层显示，正文**逐字等于**那条 `desc`，注记一个字都不出现；
    2. **没有目录行**（但有快照里的未裁全文）⇒ 这一层**不弹**：`skillTipShow` 返回 `null`，
       `#skilltip` 仍是 hidden，正文一个字都不印（票 08 拍板的读法，见 `## Answer`）；
    3. **有目录行但 `desc` 空** ⇒ 只印名字 / 类别，不印正文（也不编「暂无描述」）；
    4. **反证**：只把目录行的 `desc` 换掉，浮层正文必须逐字跟着换——硬编码 / 从别处抄
       都会让这条红。

    源码侧的否定判据只留"不许裁 / 不许有第二份文案"那一半：没有 `本仓`、没有
    `slice` / `replace` / 正则、没有「暂无描述」，也不读快照里那条未裁的描述。
    """
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.descriptions import display_skill_description, skill_description
    from sgs_web.script_runs import _skill_label

    skill_id = "hero.liubei.rende"
    raw_text = skill_description(skill_id)
    trimmed = display_skill_description(skill_id)
    assert "本仓" in raw_text, f"取样技能 `{skill_id}` 的原文应当带实现注记（裁切口才有读数）"
    assert trimmed and "本仓" not in trimmed, f"服务端裁过的 `desc` 不该带注记：{trimmed!r}"

    row = {
        "name": _skill_label(skill_id),
        "kind": "skill",
        "rarity": "rare",
        "price": 12,
        "desc": trimmed,
    }
    no_desc_id = "hero.sample.nodesc"
    bare_id = "hero.sample.norow"
    no_desc_row = {"name": "只有名字的技能", "kind": "skill", "rarity": "common",
                   "price": 6, "desc": ""}
    payload = {
        "withRowId": skill_id,
        "withoutRowId": bare_id,
        "rowWithoutDescId": no_desc_id,
        "catalog": {skill_id: dict(row), no_desc_id: dict(no_desc_row)},
        "state": {
            "script": {"board": {"catalog": {skill_id: dict(row),
                                             no_desc_id: dict(no_desc_row)}}},
            "view": {"skills": [
                {"skill_id": skill_id, "name": row["name"],
                 "description": raw_text},
                {"skill_id": bare_id, "name": "没有目录行的技能",
                 "description": "未裁全文（本仓注记：这一段只能由服务端裁）"},
            ]},
        },
    }
    first = _skill_tip_payload_probe(payload)
    assert first["withRow"]["visible"] is True, "有目录行 ⇒ 浮层显示"
    assert first["withRow"]["desc"] == trimmed, (
        f"浮层正文必须逐字等于目录行的 `desc`：期望 {trimmed!r}，实得 {first['withRow']['desc']!r}"
    )
    assert "本仓" not in first["withRow"]["text"], "注记不许印上屏（裁切只在服务端）"

    assert first["withoutRow"]["visible"] is False, (
        "没有目录行 ⇒ 这一层不弹（票 08 的读法：绝不退回未裁的描述）"
    )
    assert first["withoutRow"]["returned"] is None, "`skillTipShow` 无目录行时返回 `null`"
    assert first["withoutRow"]["desc"] is None, "无目录行时不许印正文"
    assert "本仓" not in first["withoutRow"]["text"], "无目录行时也不许露出未裁全文"

    assert first["rowWithoutDesc"]["visible"] is True, "目录行在（只是没有 desc）⇒ 名字照印"
    assert first["rowWithoutDesc"]["desc"] is None, "没有 `desc` 就不印正文"

    # 反证：只换目录行的 `desc`，浮层正文必须逐字跟着换（否则说明它没在读载荷）。
    changed = "换过的正文，只可能来自载荷"
    for holder in (payload["catalog"][skill_id], payload["state"]["script"]["board"]["catalog"][skill_id]):
        holder["desc"] = changed
    second = _skill_tip_payload_probe(payload)
    assert second["withRow"]["desc"] == changed != first["withRow"]["desc"], (
        f"换掉 `desc` 之后浮层正文必须跟着换：{second['withRow']['desc']!r}"
    )

    source = _skill_tip_source()
    assert re.search(r"\bdesc\b", source), "目录行的 `desc` 是正文的唯一来源"
    assert "本仓" not in source, (
        "前端不许出现注记标记 `本仓`（裁切规则的唯一实现在 `descriptions.py`，浮层不抄）"
    )
    for banned in ("slice(", "substr", "substring(", "replace(", "match(", "RegExp", "trim("):
        assert banned not in source, (
            f"前端不许裁 / 拼描述：`{banned}` 出现在 skill-tip.js 里"
        )
    assert "state.view" not in source and ".description" not in source, (
        "浮层不许读快照里那条未裁的描述（票 08 删掉的兜底）"
    )

    descriptions = json.loads(_DESCRIPTIONS_JSON.read_text(encoding="utf-8"))
    texts = list((descriptions.get("skills") or {}).values())
    long_texts = [text for text in texts if isinstance(text, str) and len(text) >= 20]
    assert long_texts, "descriptions.json 里应当有技能全文（票 01 的数据源）"
    copied = [text[:20] for text in long_texts if text[:20] in source]
    assert not copied, f"浮层抄了描述文案：{copied[:2]}"

    assert "SCRIPT_ITEM_KIND_LABELS" in source, (
        "类别文案复用整备面那张表（不写第二份「技能 / 遗物」）"
    )
    assert "scriptPriceText(" in source, "价格文案复用整备面那个口（不写第二份「N 铜钱」）"
    assert "暂无描述" not in source, (
        "「暂无描述」是服务端 `descriptions.py` 的措辞，前端不自己编兜底"
    )


_SKILL_TIP_PLACE_PROBE = """
import { readFileSync } from "node:fs";
import vm from "node:vm";

// 真浏览器里 `document` 一定有：模块顶层挂的就是那三条委托监听，桩一条就够。
const added = [];
const document = { addEventListener: (name, fn) => added.push([name, fn]) };
const context = vm.createContext({ console, document });
vm.runInContext(readFileSync("tools/sgs_web/static/skill-tip.js", "utf8"), context, {
  filename: "skill-tip.js",
});
const cases = {
  // 右上：越右边 ⇒ 翻到光标左侧（纵向照常落在光标下方）
  right: [1500, 400, 340, 220, { width: 1600, height: 900 }],
  // 左下：越下边 ⇒ 翻到光标上方（横向照常落在光标右侧）
  bottom: [300, 860, 340, 220, { width: 1600, height: 900 }],
  // 右下角：两边都越 ⇒ 两边都翻
  corner: [1580, 880, 340, 220, { width: 1600, height: 900 }],
  // 窗内宿主：bounds = 那扇窗（S 档 480×300 dsu）⇒ 同一光标在壳里不翻、在窗里必须翻
  window: [420, 60, 340, 180, { width: 480, height: 300 }],
  sameInShell: [420, 60, 340, 180, { width: 1600, height: 900 }],
};
const out = {};
for (const [name, args] of Object.entries(cases)) {
  out[name] = vm.runInContext(
    `skillTipPlace(${args.map((arg) => JSON.stringify(arg)).join(", ")})`,
    context,
  );
}
process.stdout.write(JSON.stringify(out));
"""


def _skill_tip_place_probe() -> dict:
    """跑真 `skill-tip.js`（node vm），拿 `skillTipPlace` 的四种情形读数。"""
    return _run_skill_tip_probe(_SKILL_TIP_PLACE_PROBE, "skill_tip_place_probe.mjs")


def test_the_skill_tip_flips_at_the_shell_and_the_window_edge() -> None:
    """翻转判据是**纯函数**（吃数字，不量 DOM）：两种边各自翻、两边都越就两边翻。

    期望值全部由票面的三条规则手算（光标偏移 14 / 18 dsu、内缩 8 dsu）：

    - 右上（光标 x=1500, y=400，浮层 340×220，壳 1600×900）⇒ x 翻到左：
      1500 − 14 − 340 = 1146；y = 400 + 18 = 418；
    - 左下（光标 300, 860）⇒ y 翻到上：860 − 18 − 220 = 622；x = 300 + 14 = 314；
    - 右下角（1580, 880）⇒ 两边都翻：1226 / 642；
    - 窗内宿主（S 窗 480×300，光标相对窗 420, 60，浮层 340×180）⇒ 按**窗**翻：
      420 − 14 − 340 = 66（壳 1600 宽时同一光标不翻，x 仍是 434）——这一对读数就是
      "bounds 不是永远等于壳"的判据；
    - 五种情形都不越出 bounds（含 8dsu 内缩）。
    """
    probe = _skill_tip_place_probe()
    cases = {
        "right": ((1500, 400, 340, 220, (1600, 900)), (1146, 418)),
        "bottom": ((300, 860, 340, 220, (1600, 900)), (314, 622)),
        "corner": ((1580, 880, 340, 220, (1600, 900)), (1226, 642)),
        "window": ((420, 60, 340, 180, (480, 300)), (66, 78)),
        "sameInShell": ((420, 60, 340, 180, (1600, 900)), (434, 78)),
    }
    for name, (args, expected) in cases.items():
        parsed = probe[name]
        assert (parsed["x"], parsed["y"]) == expected, (
            f"{name} 的落点不对：期望 {expected}，实得 ({parsed['x']}, {parsed['y']})"
        )
        _, _, tip_w, tip_h, bounds = args
        assert parsed["x"] >= 8 and parsed["y"] >= 8, f"{name} 越出 8dsu 内缩：{parsed}"
        assert parsed["x"] + tip_w <= bounds[0] - 8, f"{name} 越出右边界：{parsed}"
        assert parsed["y"] + tip_h <= bounds[1] - 8, f"{name} 越出下边界：{parsed}"
    assert probe["window"]["x"] != probe["sameInShell"]["x"], (
        "同一光标在窗里翻、在壳里不翻——两条 bounds 必须真的分开"
    )


# ---------------------------------------------------------------------------
# M7 票 01：技能目录（`GET /api/skill-catalog`）与浮层的第二目录来源
#
# 判据分三层：
# 1. **正文只有一处来源**：`skill-tip.js` 只读目录行的 `desc`（先棋盘体、后编辑器目录），
#    前端零正则 / 零截断 / 不出现「本仓」；
# 2. **第二来源只由编辑器 / 价值表写**：`state.script.catalog` 的赋值只许出现在
#    `script-editor.js`（本票）与 `script-values.js`（票 02）；`skill-tip.js` 只读不写；
# 3. **编辑器不再有裸 id 输入口**：两处表单共用 `scriptEditorSkillPicker`，0~4 / 上限 30 条
#    / `data-skill` 都住同一个选择器（不造第二条写入路径）。
# ---------------------------------------------------------------------------

_CATALOG_WRITE = re.compile(
    r"state\.script\.catalog(?:\.[A-Za-z_$][\w$]*|\[[^\]]+\])?\s*="
)
"""写 `state.script.catalog` 的赋值（含 `state.script.catalog[id] = …` 的逐条写）。"""

_CATALOG_WRITERS = {"script-editor.js", "script-values.js"}
"""允许写第二目录来源的两份脚本（票 01 编辑器 / 票 02 价值表）。"""


def test_the_skill_tip_reads_the_board_catalog_first_then_the_editor_catalog() -> None:
    """浮层的两级目录：棋盘体目录优先，编辑器目录（`state.script.catalog`）作第二来源。"""
    source = _skill_tip_source()
    row = _function_source(source, "skillTipCatalogRow")

    assert "board.catalog" in row, "第一级来源 = 棋盘体目录（棋盘 / 牌桌行为不变）"
    assert "state.script" in row and "script.catalog" in row, (
        "第二级来源 = 编辑器技能目录 `state.script.catalog`（票 01 立的字段）"
    )
    assert row.index("board.catalog") < row.index("script.catalog"), (
        "两级目录的次序：先读棋盘体目录，再读编辑器目录（棋盘 / 牌桌仍以棋盘体为准）"
    )
    assert "desc" in source and "raw.desc" in source, "正文仍只认目录行的 `desc`（服务端裁过）"
    data = _function_source(source, "skillTipData")
    assert 'raw.kind === "relic"' in data and 'raw.kind === "skill"' in data, (
        "类别优先取目录行自己的 `kind`（价值表的遗物只有第二目录来源带这个字段）"
    )
    assert data.index('raw.kind === "relic"') < data.index("SCRIPT_ITEM_KIND_LABELS[kind]"), (
        "先判目录行的 kind，再翻中文类别表"
    )
    assert "state.view" not in source and ".description" not in source, (
        "浮层不许读快照里那条未裁的描述（第二来源也只是目录行）"
    )
    for banned in ("本仓", "slice(", "substr", "substring(", "replace(", "match(", "RegExp", "trim("):
        assert banned not in source, (
            f"前端不许裁 / 拼描述：`{banned}` 出现在 skill-tip.js 里"
        )


def test_only_the_editor_and_the_value_table_write_the_second_catalog_source() -> None:
    """`state.script.catalog` 的写入方只有编辑器与价值表；`skill-tip.js` 只读。"""
    writers = {
        path.name
        for path in STATIC_DIR.glob("*.js")
        if _CATALOG_WRITE.search(path.read_text(encoding="utf-8"))
    }
    assert writers <= _CATALOG_WRITERS, (
        f"`state.script.catalog` 只许编辑器 / 价值表写，实得 {sorted(writers)}"
    )
    assert "script-editor.js" in writers, "编辑器进页要填 `state.script.catalog`（本票）"
    assert "skill-tip.js" not in writers, "浮层只读目录（不写第二目录来源）"

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    start = core.index("script: {")
    block = core[start : core.index("editor: null,", start)]
    assert re.search(r"catalog:\s*null", block), (
        "`core.js` 的 `state.script` 初值必须有 `catalog: null`（未取到 / 取失败）"
    )

    editor = _EDITOR_JS.read_text(encoding="utf-8")
    assert 'api("/api/skill-catalog")' in editor, "编辑器进页要取一次 `GET /api/skill-catalog`"
    assert "state.script.catalog = catalog" in editor, "取到后填进 `state.script.catalog`"


def test_the_editor_skill_picker_is_the_only_skill_write_path() -> None:
    """两处表单共用一套「中文名检索 + 左键加入」：没有裸 id 输入框 / 添加按钮。"""
    source = _EDITOR_JS.read_text(encoding="utf-8")

    assert "SCRIPT_EDITOR_INITIAL_SKILL_LIMIT = 4" in source, "初始技能上限 4 条（客户端挡板）"
    assert "SCRIPT_EDITOR_SKILL_RESULT_LIMIT = 30" in source, "结果列表一次最多 30 条"
    for gone in ("script-editor-field-skill", "btn-script-editor-skill-add"):
        assert gone not in source, f"旧的裸 id 输入口必须删掉（不造第二条写入路径）：{gone}"
    assert len(re.findall(r'scriptEditorSkillPicker\(\s*\n?\s*"', source)) == 2, (
        "模板 initial_skills 与技能池 skills 两处共用同一个选择器"
    )
    assert 'scriptEditorSkillList("templates"' in source, "模板的已加行走同一份列表渲染"
    assert 'scriptEditorSkillList("skill_pools"' in source, "技能池的已加行走同一份列表渲染"
    assert 'data-skill-target' in source, "两处选择器的检索态按 kind + 目标区分"
    assert 'row.owner' in source and 'row.id' in source, (
        "检索匹配的字段：中文名 / 拥有者 / id（同名靠拥有者区分）"
    )
    assert 'row.kind === "relic"' in _function_source(source, "scriptEditorSkillMatches"), (
        "选择器要跳过价值表填进来的遗物行（`kind:\"relic\"`）"
    )
    assert "function scriptEditorDraftSkillIds(" in source, (
        "「就地规范化并返回草稿技能数组」的函数名要说出这一点"
    )
    assert "scriptEditorSkillArray" not in source, "旧名字（看不出会就地写回）必须改掉"
    assert len(re.findall(r"scriptEditorDraftSkillIds\(kind, ed\.draft\)", source)) == 2, (
        "加入 / 删除两条路径都走同一个规范化口"
    )
    assert 'data-skill' in source and 'SkillLabel' in source, (
        "已加行保留 `data-skill`（浮层宿主），文案 = 中文名 · 拥有者"
    )
    assert "×" in source and "skill-count" in source, "技能池行尾写 ×N（允许重复）"
    assert "scriptEditorSkillResultsRender(" in source, "结果列表是独立重铺口（不重铺整页）"
    assert ".focus()" in source, "加完一条后焦点回检索框"


# ---------------------------------------------------------------------------
# M7 票 02：技能价值表编辑面（视图 / 入口 / 状态 / 价与权重纪律）
#
# 端点与数据面在 `tests/test_web_script.py` / `tests/test_script_growth.py`；本节只钉静态
# 结构：位置与脚本清单、`VIEW_NAMES` 六页、入口键在剧本面板、状态只有一个读写方、
# 前端**没有第二份价 / 权重常数**（数字全来自服务端 `prices` / `weights`）。
# ---------------------------------------------------------------------------

_VALUES_JS = STATIC_DIR / "script-values.js"
"""价值表视图的唯一实现文件（spec §4 的脚本表：`script-values.js`）。"""


def test_the_script_values_view_sits_after_the_script_editor_view() -> None:
    """位置纪律：价值表视图在编辑器视图**之后**，且绝不插在牌桌与回放之间。

    另钉：`VIEW_NAMES` 六页（`show()` 的遍历面）、脚本清单接在编辑器之后且 `main.js` 仍最后、
    入口键在开局页「剧本」面板里紧挨「剧本编辑器」。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    board_start = html.index('id="view-script-board"')
    editor_start = html.index('id="view-script-editor"')
    values_start = html.index('id="view-script-values"')

    assert replay_start < board_start < editor_start < values_start, (
        "价值表视图必须排在编辑器视图之后（位置纪律）"
    )
    between = html[table_start:replay_start]
    assert "script-values" not in between, (
        "价值表的节点不许插在牌桌视图与回放视图之间（两处字符串切片断言的锚点在那里）"
    )

    for needle in (
        'id="script-values-search"',
        'id="script-values-kings"',
        'id="btn-script-values-toggle"',
        'id="script-values-count"',
        'id="script-values-slots"',
        'id="btn-script-values-save"',
        'id="script-values-grid"',
        'id="script-values-relics"',
        'id="script-values-legend"',
        'id="script-values-banner"',
        'id="btn-script-values-unlock"',
        'id="btn-script-values"',
        'id="script-values-nav-lobby"',
        'id="script-values-nav-table"',
        'id="script-values-nav-replay"',
    ):
        assert needle in html, f"价值表视图缺挂载点：{needle}"
    for kingdom in ("wei", "shu", "wu", "qun", "shen", "mo"):
        assert f'id="script-values-kingdom-{kingdom}"' in html, (
            f"六颗势力复选键缺一颗：{kingdom}"
        )
    for index in range(5):
        assert f'id="script-values-slot-{index}"' in html, "五个槽位键缺一颗"

    # 入口键在剧本面板里、紧挨「剧本编辑器」（作者面那两颗，不占导航三键）。
    panel_start = html.index('id="script-panel"')
    panel_end = html.index('id="hero-pool-panel"')
    entry = html.index('id="btn-script-values"')
    editor_entry = html.index('id="btn-script-editor"')
    assert panel_start < editor_entry < entry < panel_end, "入口键要在剧本面板里"
    assert "</div>" not in html[editor_entry:entry], (
        "「技能价值表」与「剧本编辑器」要在同一行（旁边），不另起一行"
    )

    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    view_names = re.search(r"const VIEW_NAMES = \[(.*?)\]", core, re.S)
    assert view_names is not None, "找不到 VIEW_NAMES"
    names = [name.strip().strip('"') for name in view_names.group(1).split(",") if name.strip()]
    assert names == [
        "lobby", "table", "replay", "script-board", "script-editor", "script-values",
    ], f"六页（三视图 + 棋盘 + 编辑器 + 价值表）：{names}"
    nav = re.search(r"const NAV_BUTTONS = \{(.*?)\n\};", core, re.S)
    assert nav is not None, "找不到 NAV_BUTTONS"
    assert '"script-values": [' in nav.group(0), "价值表页要有自己的导航三键（顶栏同一组）"

    srcs = _script_srcs()
    assert "script-values.js" in srcs, f"价值表的脚本不在清单里：{srcs}"
    assert srcs.index("script-values.js") > srcs.index("script-editor.js"), (
        "价值表脚本接在编辑器之后（同一张票族；目录写入方登记只许这两份）"
    )
    assert srcs[-1] == "main.js", "wireScriptValues() 在 main.js 的 wire() 里调，清单仍是 main.js 最后"

    assert _VALUES_JS.exists(), "票 02 的价值表必须是单独一份脚本"
    source = _VALUES_JS.read_text(encoding="utf-8")
    assert _LEADING_COMMENT.sub("", source, count=1).startswith('"use strict";'), (
        "新脚本必须是经典严格脚本（首条语句 `\"use strict\";`）"
    )
    assert not re.search(r"^\s*(?:import|export)\b", source, re.M), (
        "不得使用 ESM：本仓只允许按 index.html 顺序加载的普通脚本"
    )
    for needle in (
        "function scriptValuesShow(",
        "function wireScriptValues(",
        "function scriptValuesLoad(",
        "function scriptValuesSave(",
        "function scriptValuesToggle(",
        "function scriptValuesCycle(",
        "GET /api/script-values",
        "/api/script-values/preset",
        "contextmenu",
    ):
        assert needle in source, f"script-values.js 缺件：{needle}"


def test_the_values_view_state_is_owned_by_one_file_and_never_drifts_to_disk() -> None:
    """`state.script.values` 住 `core.js` 初值、唯一读写方 = `script-values.js`；筛选态不落盘。"""
    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    start = core.index("script: {")
    block = core[start : core.index("values: null", start) + len("values: null")]
    assert re.search(r"values:\s*null", block), (
        "`core.js` 的 `state.script` 初值必须有 `values: null`"
    )

    source = _VALUES_JS.read_text(encoding="utf-8")
    assert "state.script.values" in source, "视图状态住 `state.script.values`"
    for key in ("payload", "slot", "search", "kings", "busy", "hint", "error"):
        assert re.search(rf"\b{key}:", source), f"状态字段缺 `{key}`"
    assert "localStorage" not in source, "筛选态 / 编辑态不落盘"


def test_the_values_view_fills_the_second_catalog_source_with_the_trimmed_desc() -> None:
    """浮层第二目录来源：进页把 `rows + relics` 按 id 填进 `state.script.catalog`，`desc` 原样。

    前端零正则、零截断：`desc` 是服务端 `descriptions.py` 裁过的结果（票 01 立的纪律）。
    """
    source = _VALUES_JS.read_text(encoding="utf-8")
    assert "state.script.catalog = catalog" in source, (
        "取到载荷后要填 `state.script.catalog`（浮层的第二目录来源）"
    )
    assert "desc: row.desc" in source, "目录行的正文 = 服务端裁过的 `desc`，前端不重拼"
    for banned in ("本仓", "slice(", "substr", "substring(", "replace(", "match(", "RegExp"):
        assert banned not in source, (
            f"价值表前端不许裁 / 拼描述：`{banned}` 出现在 script-values.js 里"
        )


def test_the_values_view_reads_prices_and_weights_from_the_server() -> None:
    """价 / 权重**只展示**：前端没有第二份常数，也不做乘法（数字来自服务端回包）。"""
    source = _VALUES_JS.read_text(encoding="utf-8")

    for forbidden in (
        "RARITY_PRICES",
        "RARITY_WEIGHTS",
        "RELIC_PRICE",
        "3, 6, 15, 30",
        "60, 25, 12, 3",
        "common: 3",
        "legendary: 30",
    ):
        assert forbidden not in source, (
            f"前端不许抄第二份价 / 权重常数：出现 `{forbidden}`"
        )
    assert not re.search(r"\bprice\s*\*", source), "前端不许按稀有度乘价"
    assert ".prices" in source, "价要读服务端回包的 `prices`（或行上的 `price`）"
    assert ".weights" in source, "抽取权重要读服务端回包的 `weights`"
    assert "row.price" in source, "格子上的售价印服务端现算的 `row.price`"


def test_the_values_view_reads_the_slot_count_from_the_server() -> None:
    """槽数由服务端 `payload.slot_count` 决定（静态壳仍铺 5 颗，渲染隐藏多出的并说明差异）。

    行为（改成 3 ⇒ 3/4 隐藏 + 提示行说明）归烟测 `VT-01c`；这里只钉读法存在。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    for index in range(5):
        assert f'id="script-values-slot-{index}"' in html, (
            "静态壳仍按 SCRIPT_VALUES_SLOT_BUTTONS 铺 5 颗槽位键（顶栏不重铺）"
        )
    assert 'id="script-values-hint"' in html, "槽数不一致的说明要写进既有的提示行"

    source = _strip_js_comments(_VALUES_JS.read_text(encoding="utf-8"))
    assert "payload.slot_count" in source, (
        "渲染必须真的读服务端回包的 `slot_count`（不是只写在注释里）"
    )
    assert source.index("payload.slot_count") < source.index("function scriptValuesRenderTop("), (
        "读数口在渲染路径上（`scriptValuesSlotCount` 先读，渲染再用）"
    )
    assert "服务端提供" in source and "界面壳固定" in source, (
        "槽数对不上时提示行要明说「服务端 N 个 / 壳 5 个」"
    )


def test_the_skill_search_predicate_lives_once_and_both_views_call_it() -> None:
    """「技能名 / 拥有者 / id 子串，大小写不敏感」只有一份实现：`core.js:skillRowMatchesQuery`。

    价值表的筛选（空串 = 全部）与编辑器选择器（空串 / 无目录 = 零结果）各自只补策略，
    不再各写一份字段形状。
    """
    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    shared = _function_source(core, "skillRowMatchesQuery")
    for needle in ("row.name", "row.owner", "row.id", "toLowerCase", "includes"):
        assert needle in shared, f"共享检索判据缺字段 / 操作：{needle}"

    values = _function_source(
        (STATIC_DIR / "script-values.js").read_text(encoding="utf-8"), "scriptValuesMatches")
    editor = _function_source(
        (STATIC_DIR / "script-editor.js").read_text(encoding="utf-8"), "scriptEditorSkillMatches")
    for body in (values, editor):
        assert "skillRowMatchesQuery(" in body, "两处都要调共享判据"
        assert "row.owner" not in body, "字段形状不许在调用方再抄一份"


def test_the_hero_search_predicate_lives_once_and_the_editor_picker_calls_it() -> None:
    """「武将名 / 真名 / id 子串」只有一份实现：`core.js:heroRowMatchesQuery`。

    M7 打磨批后续：剧本编辑器的「初始角色」选择器与敌人模板的技能选择器同形——中文名 /
    真名 / id 检索、左键加入。开局页将池的筛选**不走这一份**（它的口径是只查版本显示名，
    `lobby.js:poolVisibleRows`），两条判据不许合并。
    """
    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    shared = _function_source(core, "heroRowMatchesQuery")
    for needle in ("row.name", "row.true_name", "row.id", "toLowerCase", "includes"):
        assert needle in shared, f"共享检索判据缺字段 / 操作：{needle}"

    editor = (STATIC_DIR / "script-editor.js").read_text(encoding="utf-8")
    matches = _function_source(editor, "scriptEditorHeroMatches")
    assert "heroRowMatchesQuery(" in matches, "选择器要调共享判据"
    assert "row.true_name" not in matches, "字段形状不许在调用方再抄一份"

    lobby = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    assert "heroRowMatchesQuery" not in lobby, (
        "开局页将池的筛选口径不同（只查版本显示名），不许改调这一份"
    )


# ---------------------------------------------------------------------------
# 技能卡面（M7 打磨批后续：价值表 / 三选一 / 背包共用一份绘制）
#
# 用户口径：「三选一 / 二选一 / 一选一的技能奖励与背包里的技能，按技能价值表的 UI 画」。
# 本节钉三件事：
# 1. **唯一绘制处**：特效层 / 稀有度类只有 `skill-card.js` 建，三处宿主都调 `skillCardPaint`
#    （静态目录里再出现第二份 `sv-prism` 的造法就判红）；
# 2. **闸门与成本**：`skillCardMountFx` 用 `IntersectionObserver` 只给可见格加 `.is-live`；
#    三段动画只碰 `transform` / `opacity`；
# 3. **收口**：`.off` / 宿主隐藏 / 价值表锁定 / `prefers-reduced-motion` 全部停。
# ---------------------------------------------------------------------------

_SKILL_CARD_JS = STATIC_DIR / "skill-card.js"
"""技能卡面的唯一实现文件（价值表 225 格 / 三选一候选行 / 背包 24 格共用）。"""


def test_the_editor_roster_is_a_search_picker_not_a_bare_id_input() -> None:
    """M7 打磨批后续：剧本「初始角色」与敌人模板 `initial_skills` 同一套检索选择器。

    - 目录 = `GET /api/hero-catalog`（**跨全部武将表、不看 enabled**；内置剧本「讨伐黄巾军」
      的 roster 里就有未启用的 `nengren`，用 `/api/heroes`（启用并集）会点不到它）；
    - 左键一条 = 加入第一个空槽（最多 3 名、不重复），每行行尾「删」；**没有**手打武将 id 的
      输入框（不造第二条写入路径）；
    - 保存时 roster 从**草稿**读（DOM 里没有可读的输入框），`data-field-path` 仍住每一行上
      （校验面板 `/scripts/N/roster/<i>` 落到那一位）。
    """
    editor = (STATIC_DIR / "script-editor.js").read_text(encoding="utf-8")
    assert 'api("/api/hero-catalog")' in editor, "编辑器要取一次 `GET /api/hero-catalog`"
    assert "script-editor-field-roster-" not in editor, "手打武将 id 的输入框已退役"
    for name in (
        "scriptEditorHeroCatalogLoad",
        "scriptEditorHeroMatches",
        "scriptEditorRosterAdd",
        "scriptEditorRosterRemove",
        "scriptEditorRosterSection",
        "scriptEditorRosterListRender",
        "scriptEditorHeroResultsRender",
        "scriptEditorHeroPicker",
    ):
        assert f"function {name}(" in editor, f"初始角色选择器缺 {name}"

    add = _function_source(editor, "scriptEditorRosterAdd")
    assert "SCRIPT_EDITOR_ROSTER_SLOTS" in add and "includes(id)" in add, (
        "加入要挡「已满 3 名」与「同一 id 重复」"
    )
    collect = _function_source(editor, "scriptEditorCollect")
    assert "scriptEditorRosterIds(draft)" in collect, (
        "保存时 roster 从草稿读（DOM 里没有输入框，改读 DOM 会把 roster 清空）"
    )
    assert "heroCatalogError" in editor, "目录取不到 ⇒ 选择器禁用 + 提示（不退回手打 id）"
    assert 'button.setAttribute("data-hero-id"' in editor, "结果行带 data-hero-id（烟测按它点）"
    assert 'row.setAttribute("data-field-path"' in editor, (
        "已选行带 data-field-path：校验 loc 要落回那一位"
    )
    # 开局页将池的筛选是另一套口径，别把这份检索判据夹带过去。
    lobby = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    assert "api/hero-catalog" not in lobby


def test_the_skill_card_is_painted_in_one_place_and_all_three_hosts_call_it() -> None:
    """卡面只有一份实现：`skill-card.js`；三处宿主各自只补自己的 `data-*` 与点击。"""
    srcs = _script_srcs()
    assert "skill-card.js" in srcs, f"技能卡面脚本不在 index.html 清单里：{srcs}"
    assert srcs.index("skill-card.js") < srcs.index("script-loadout.js"), (
        "卡面脚本要排在两个调用方（script-loadout / script-values）之前"
    )
    assert srcs.index("skill-card.js") < srcs.index("script-values.js")

    card = _SKILL_CARD_JS.read_text(encoding="utf-8")
    for class_name in (
        "sv-halo", "sv-prism", "sv-prism-spin", "sv-prism-veil", "sv-sheen", "sv-ring",
    ):
        assert f'"{class_name}"' in card, f"skill-card.js 没建 {class_name}"
    assert 'rarity === "legendary"' in card
    assert 'rarity === "epic"' in card
    assert 'opts.kind === "relic"' in card, "遗物没有稀有度，不许挂特效层"
    assert "source.enabled === false" in card, "被禁的格（价值表 `.off`）由卡面判"

    # 三处宿主都调同一份绘制 / 同一份可见性闸门，静态目录里不许出现第二份造法。
    hosts = {
        "script-values.js": ("skillCardPaint(cell, row", "skillCardMountFx(grid"),
        "script-loadout.js": ("skillCardPaint(slot", "skillCardMountFx(grid"),
    }
    for name, needles in hosts.items():
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, f"{name} 没走共用卡面：缺 `{needle}`"
        for banned in ('"sv-prism"', '"sv-halo"', "IntersectionObserver"):
            assert banned not in text, f"{name} 又写了一份卡面 / 闸门实现：`{banned}`"

    loadout = (STATIC_DIR / "script-loadout.js").read_text(encoding="utf-8")
    # 三选一候选行也走同一份卡面 + 同一份可见性闸门（2026-12-03 照原型 `openReward` 搬：
    # 卡外面多了一层 `.reward-item`（「候选 N」+ 卡），故闸门逐列装在那个 wrapper 上）。
    pick_row = _function_source(loadout, "scriptPickRewardRow")
    assert "skillCardPaint(" in pick_row, "三选一候选行也要走共用卡面"
    assert "skillCardMountFx(" in pick_row, (
        "三选一弹窗里的候选行也要装可见性闸门（卡住在 `.reward-item` 里，逐列装）"
    )


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# ui-one-screen 票 07：编辑器两栏定幅 + 右栏三页签（spec §5 A10）
#
# 判据分两层：
# 1. **结构**（`index.html`）：左 `.ed-left` / 右 `.ed-right` 是同一个 flex 行里的**直接**
#    兄弟；右栏 = 标题 + 五键 + 三个页签键 + 三块 `.ed-pane`（`data-pane` = detail / layer /
#    valid），初始**只有一块** pane 不带 `hidden`；三块 pane 各自装着今天的挂载点 id
#    （`#script-editor-form` / `#script-editor-layer` / `#script-editor-errors` 一个都不改名）。
# 2. **样式**（`style.css`）：左栏字面 260dsu、右栏弹性；页签头固定高度；三块 pane 各自内滚，
#    并与左栏实体列表一起登记进票 02 的滚动区表（`_SCROLL_CONTAINERS`，spec A4）。
#
# 页签互斥的**行为**归烟测 `UI1-41`；"跳转同时切页签"的行为归 `UI1-40`，其静态判据在本节
# 的第二条测试（同一个函数体里既有页签切换又有字段定位）。
# ---------------------------------------------------------------------------

_EDITOR_TABS = ("detail", "layer", "valid")
"""右栏三页签的键（票面：详情 / 大节 / 校验）。"""


def _editor_view() -> dict:
    """`index.html` 里 `#view-script-editor` 的浅树（结构判据走树，不走字符串切片）。"""
    builder = _TreeBuilder()
    builder.feed(INDEX_HTML.read_text(encoding="utf-8"))
    builder.close()
    view = _element(builder.root, element_id="view-script-editor")
    assert view is not None, "index.html 里找不到编辑器视图 `#view-script-editor`"
    return view


def _descendants(node: dict) -> list[dict]:
    found = [node]
    for child in node["children"]:
        found.extend(_descendants(child))
    return found


def _by_class(node: dict, name: str) -> list[dict]:
    return [one for one in _descendants(node) if name in (one["attrs"].get("class") or "").split()]


def test_the_backpack_panel_opens_bigger_and_the_hud_equip_rows_stack() -> None:
    """用户 2026-12-01 第三轮：背包详情页放大（L 档）；HUD 出战槽 2×2（卡面同价值表）。

    - `scriptBoardWindowOpen` 缺省 M（节点面），整备面显式传 `size: "L"`；
    - `.hud-equip` 是 **2 列**栅格（2×2）、行高写死；每格画成价值表那一格。
      （2026-12-02 剧本棋盘 UI 专项：HUD 加宽到 390dsu，出战从单列改两列。）
    """
    board = (STATIC_DIR / "script-board.js").read_text(encoding="utf-8")
    opener = _function_source(board, "scriptBoardWindowOpen")
    assert 'size: (spec && spec.size) || "M"' in opener, "窗口档位可由调用方指定（缺省 M）"
    loadout = _function_source(board, "scriptBoardLoadoutWindowOpen")
    assert 'size: "L"' in loadout, "背包详情页 L 档（1180×700，24 格每格更接近价值表格子）"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    equip = _css_rule(".design-canvas .hud-equip")
    assert re.search(r"grid-template-columns:\s*repeat\(2", equip), (
        f"HUD 出战槽必须 2 列（2×2）：{equip}"
    )
    assert re.search(r"grid-auto-rows:\s*calc\(", equip), "行高写死（HUD 固定几何）"

def test_the_question_pool_table_and_the_layer_default_pool_have_mount_points() -> None:
    """M8 票 17：左栏第十类（`question_pools`）与大节页的默认池下拉各有静态挂载点。

    - 左栏**两块**挂载点：`#script-editor-kinds`（v1 九类）与 `#script-editor-pool-kinds`
      （M8 的库级扩展表：问号池 + 票 35 的标签规则；同一套 `.script-editor-kinds` 样式）。
      第二块独立，是因为 `ui_smoke.mjs` 的 M7-25c 按类名钉死那九类、本票不动烟测——这些表
      的操作仍走**同一套**实现（`sListHasKind` = 两份登记的并集）；
    - 大节页：`#script-editor-layer-question-pool`（`<select>`，可空 = 不设默认池）+
      `#btn-script-editor-layer-pool-save`（与「改网格」同一姿态：一条 PUT 整份大节）；
    - 脚本侧：第十类进 `sListHasKind`、渲染读第二块挂载点、大节页下拉的来源是库里的
      `question_pools` 表、静态键在 `wireScriptEditor` 里接上；
    - 新建**事件池**的缺省 `events` 取事件表（票 17 的 bug 回归：不许再读 `firstEventPool`）。
    """
    view = _editor_view()
    left = _by_class(view, "ed-left")
    assert len(left) == 1, f"左栏只有一个 `.ed-left`：{len(left)}"
    kinds = _element(left[0], element_id="script-editor-kinds")
    pool_kinds = _element(left[0], element_id="script-editor-pool-kinds")
    assert kinds is not None, "左栏 v1 九类的挂载点 `#script-editor-kinds` 不见了"
    assert pool_kinds is not None, (
        "问号池表的挂载点 `#script-editor-pool-kinds` 不在左栏（票 17：左栏加 `question_pools`）"
    )
    assert "script-editor-kinds" in (pool_kinds["attrs"].get("class") or "").split(), (
        "第二块挂载点沿用同一套 `.script-editor-kinds` 样式（不另立版式）"
    )
    assert kinds["children"] == [] and pool_kinds["children"] == [], (
        "两块挂载点都是空的（按钮由脚本现铺）"
    )

    layer_pane = _element(view, element_id="script-editor-pane-layer")
    assert layer_pane is not None, "「大节」页签那块 pane 不见了"
    pool_select = _element(layer_pane, element_id="script-editor-layer-question-pool")
    pool_save = _element(layer_pane, element_id="btn-script-editor-layer-pool-save")
    assert pool_select is not None and pool_select["tag"] == "select", (
        "大节页要有默认问号池的下拉（spec §2 的 `Layer.question_pool`）"
    )
    assert pool_save is not None and pool_save["tag"] == "button", (
        "下拉旁边要有「保存默认池」键（空档 = 不设默认池）"
    )

    source = _EDITOR_JS.read_text(encoding="utf-8")
    # 票 17 起第二块挂载点住"库级扩展表"（票 35 把标签规则并进同一份登记）：判据读的是
    # 同一张表的两个条目，别让它退回"只登记问号池"。
    extra_kinds_src = _const_array_source(source, "SCRIPT_EDITOR_EXTRA_KINDS")
    assert 'key: "question_pools"' in extra_kinds_src, (
        f"左栏第十类的登记处：{extra_kinds_src}"
    )
    assert 'key: "tag_rules"' in extra_kinds_src, (
        f"M8 票 35 的标签规则与问号池同一套登记（通用实体接口）：{extra_kinds_src}"
    )
    has_kind = _function_source(source, "sListHasKind")
    assert "SCRIPT_EDITOR_EXTRA_KINDS" in has_kind, (
        f"第十类要与 v1 九类走同一套判据（列表 / 新建 / 编辑 / 副本 / 重命名 / 删除 / 跳转）：{has_kind}"
    )
    render_kinds = _function_source(source, "scriptEditorRenderKinds")
    assert '"script-editor-pool-kinds"' in render_kinds, (
        f"渲染要读第二块挂载点：{render_kinds}"
    )
    layer_page = _function_source(source, "scriptEditorRenderLayerPage")
    assert 'scriptEditorOptions("question_pools")' in layer_page, (
        "大节页的下拉来源 = 库里的 `question_pools` 表（不是第二次读别的端点）"
    )
    assert "script-editor-layer-question-pool" in layer_page, (
        "下拉按静态 id 填（同网格输入框的姿态）"
    )
    save = _function_source(source, "scriptEditorSaveLayerPool")
    assert '"PUT"' in save and "question_pool" in save, (
        f"「保存默认池」= 一条 PUT 整份大节：{save}"
    )
    wire = _function_source(source, "wireScriptEditor")
    assert '"btn-script-editor-layer-pool-save"' in wire, "静态键要在接线里接上"

    default = _function_source(source, "scriptEditorDefaultDraft")
    assert "firstEventPool" not in default, (
        "新建事件池的缺省 `events` 不许再读事件池表（票 17 的 bug：那会把 `ep.*` 写进事件行）"
    )
    assert "firstEvent" in default, f"缺省 `events` 取第一个**事件**：{default}"

    entries = _function_source(source, "scriptEditorQuestionEntries")
    for needle in ('"script-editor-pool-source"', '"script-editor-pool-weight"',
                   "script-editor-pool-value-"):
        assert needle in entries, f"三源条目行缺控件 `{needle}`：{entries}"
    assert "script-editor-pool-room" in entries, (
        "房间源那一档仍保留旧类名 `.script-editor-pool-room`（v1 池的行判据还在读它）"
    )


def test_the_editor_validation_jump_switches_the_tab() -> None:
    """票 09（review 修复 B 的第 1 条）：页签由**字段所在的 pane** 决定，命中的落点必须在那块里。

    静态判据（`script-editor.js`）：

    - `.script-editor-error` 的点击处理器只调 `scriptEditorJump(error.loc)`，且全文里
      `scriptEditorJump(` 只出现**两次**（定义 + 这一个调用点）——跳转口只有一个；
    - `scriptEditorJump` 的**同一个函数体**里：先重绘（目标实体的字段 / 节点才会在 DOM 里）
      → 再 `ed.tab = scriptEditorTabForLoc(...)` → 落 DOM（`scriptEditorSyncTabs`）→ 才
      `scriptEditorFindField(` + `.on` + `scrollIntoView(`；
    - **命中的落点还要过 pane 判据**：`scriptEditorPaneOf(落点) !== ed.tab` 就不标 / 不滚——
      藏着的 pane 里标 `.on` / 滚字段是票 09 的原缺陷，形状上要堵死；
    - 页签的派生**不再读 `loc` 字符串前缀**：`scriptEditorTabForLoc` 问的是"这个字段 / 节点
      住哪块 pane"（`scriptEditorFindLocAnchor` 的 `pane`；没有字段但有图上的节点 ⇒ `layer`）；
    - 字段挂载根 → pane 是逐条登记的映射 `SCRIPT_EDITOR_PANE_ROOTS`，且与 `index.html` 里
      三块 `.ed-pane[data-pane]` 的真实归属一致（`#script-editor-form` ⇒ 详情、
      `#script-editor-graph` / `#script-editor-edges` ⇒ 大节、`#script-editor-errors` ⇒ 校验）；
    - 页签落到 DOM 的唯一落点仍是 `scriptEditorSyncTabs()`（`ed.tab` → 三块 pane 的 `hidden`
      与页签键的 `.on`），`scriptEditorRender()` 每帧都调它；
    - `state.script.editor.tab` 的初值是 `detail`（首屏就是「详情」）。
    """
    source = _EDITOR_JS.read_text(encoding="utf-8")

    assert source.count("scriptEditorJump(") == 2, (
        "跳转口只有一个：定义 + 校验条目处理器那一处调用（别处再写一个就是两处各写一半）"
    )
    assert 'row.addEventListener("click", () => scriptEditorJump(error.loc));' in source, (
        "校验条目（读它的 `loc`）走的就是这一个跳转口"
    )

    jump = _function_source(source, "scriptEditorJump")
    assert re.search(r"ed\.tab\s*=", jump), (
        f"跳转函数体里必须真的切页签（`ed.tab = …`）：{jump}"
    )
    assert "scriptEditorTabForLoc(" in jump, "跳转到哪个页签由字段 / 节点的家机械派生（不猜语义）"
    assert "scriptEditorFindField(" in jump and "scrollIntoView(" in jump, (
        f"同一个函数体里还要定位 / 高亮字段：{jump}"
    )
    assert jump.index("scriptEditorRender(") < jump.index("ed.tab"), (
        "次序判据：先重绘把目标实体的字段 / 节点铺进各自的 pane，再判页签"
        "（反了就是拿上一帧的旧字段判 —— 正是票 09 的原缺陷）"
    )
    assert jump.index("ed.tab") < jump.index("scriptEditorFindField("), (
        "次序判据：先切页签、再定位（切页签在前，定位才在看得见的那一块里）"
    )
    assert jump.index("scriptEditorSyncTabs(") < jump.index("scrollIntoView("), (
        "次序判据：页签先落 DOM（那一块才真的可见），再滚字段"
    )
    assert re.search(r"scriptEditorPaneOf\([^)]*\)\s*!==\s*ed\.tab", jump), (
        f"命中的落点必须在**当前页签那一块**里（藏着的 pane 里不标 `.on` / 不滚）：{jump}"
    )

    tab_for_loc = _function_source(source, "scriptEditorTabForLoc")
    assert "segments" not in tab_for_loc and "startsWith" not in tab_for_loc, (
        f"页签不许再按 `loc` 字符串前缀猜（review 修复 B 的原缺陷）：{tab_for_loc}"
    )
    assert "scriptEditorFindLocAnchor(" in tab_for_loc, (
        f"页签由字段所在的 pane 决定（先找到字段，再问它的家）：{tab_for_loc}"
    )
    assert "scriptEditorFindNode(" in tab_for_loc and 'return "layer"' in tab_for_loc, (
        f"没有字段可锚、但有图上的节点 ⇒ 节点住「大节」：{tab_for_loc}"
    )

    roots = re.findall(
        r'\[\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\]',
        _const_array_source(source, "SCRIPT_EDITOR_PANE_ROOTS"),
    )
    assert roots, "字段挂载根 → pane 必须逐条写出来（一条映射，别在代码里零散地判）"
    owned = dict(roots)
    assert owned.get("script-editor-form") == "detail", (
        f"表单里的字段住「详情」：{owned}"
    )
    assert "layer" in owned.values(), f"大节的网格 / 连线控件住「大节」：{owned}"
    assert owned.get("script-editor-errors") == "valid", f"校验条目住「校验」：{owned}"
    assert all(pane in _EDITOR_TABS for _, pane in roots), (
        f"映射的落点只能是三个页签键之一：{roots}"
    )
    view = _editor_view()
    pane_ids = {
        pane["attrs"]["data-pane"]: _subtree_ids(pane)
        for pane in _by_class(view, "ed-pane")
    }
    for root_id, pane in roots:
        assert root_id in pane_ids.get(pane, set()), (
            f"字段挂载根 `#{root_id}` 必须真的住在 `data-pane=\"{pane}\"` 那一块 pane 里："
            f"{sorted(pane_ids.get(pane, set()))}"
        )

    find = _function_source(source, "scriptEditorFindField")
    assert "scriptEditorFindLocAnchor(" in find, (
        f"定位口在**所有**字段挂载根里找 `loc`，不再只认表单：{find}"
    )

    sync = _function_source(source, "scriptEditorSyncTabs")
    assert "SCRIPT_EDITOR_TABS" in sync and "ed.tab" in sync and "hidden" in sync, (
        f"页签落到 DOM 的唯一落点：`ed.tab` → 三块 pane 的 `hidden`：{sync}"
    )
    render = _function_source(source, "scriptEditorRender")
    assert "scriptEditorSyncTabs(" in render, "整屏重绘时页签状态与 pane 显隐必须一起重算"
    show_tab = _function_source(source, "scriptEditorShowTab")
    assert re.search(r"ed\.tab\s*=", show_tab) and "scriptEditorRender(" in show_tab, (
        f"点页签键 = 落 `ed.tab` 再重绘（互斥由同一条渲染路保证）：{show_tab}"
    )
    state = _function_source(source, "scriptEditorState")
    assert re.search(r'tab:\s*"detail"', state), "`state.script.editor.tab` 的初值是详情"


def test_switching_editor_tabs_keeps_the_unsaved_draft() -> None:
    """票 09（review 修复 B 的第 2 条）：切页签会整屏重绘，重绘用 `ed.draft` 铺表单；
    文本框的值只在保存时（`scriptEditorCollect`）才回写 draft ⇒ **切页签前**必须先把当前
    pane 的输入收进 draft（一个不落盘的收集口），否则「详情里改了字再点大节」会静默丢失。

    静态判据（`script-editor.js`）：

    - `scriptEditorShowTab`（点页签键的唯一入口）在落 `ed.tab` / 重绘**之前**调收集口；
    - 收集口 = `scriptEditorStashDraft`：它在有草稿（`edit` / `new`）时才 `scriptEditorCollect`，
      而且**不落盘**（保存仍是 `scriptEditorSave` 的事）。
    """
    source = _EDITOR_JS.read_text(encoding="utf-8")

    show_tab = _function_source(source, "scriptEditorShowTab")
    assert "scriptEditorStashDraft(" in show_tab, (
        f"切页签前必须先收下当前 pane 的输入（否则重绘把它们丢了）：{show_tab}"
    )
    assert show_tab.index("scriptEditorStashDraft(") < show_tab.index("ed.tab"), (
        f"次序判据：先收输入、再切页签 / 重绘：{show_tab}"
    )

    stash = _function_source(source, "scriptEditorStashDraft")
    assert "scriptEditorCollect(" in stash, (
        f"不落盘的收集口 = 把 DOM 收回草稿（与保存同一个 `scriptEditorCollect`）：{stash}"
    )
    assert "ed.mode" in stash and "ed.draft" in stash, (
        f"只在编辑 / 新建（有草稿）时收：别的态读出空值会把实体冲掉：{stash}"
    )
    for forbidden in ("scriptEditorSend(", "scriptEditorSave(", "fetch(", "api("):
        assert forbidden not in stash, (
            f"收集口不许落盘（半吊子的「记住草稿但保存时再读」不解决问题）：{stash}"
        )


# ---------------------------------------------------------------------------
# ui-live-refresh 票 04：新增显示组件的清单里必须有「刷新通道」这一步
# ---------------------------------------------------------------------------


def test_the_display_component_checklist_names_the_refresh_channel() -> None:
    """「加一档显示组件」的清单必须包含刷新通道（ui-live-refresh 票 04）。

    报障的**复发机制**就住在这份清单里：`shapes-registry.md §3.11` 原来只写"闭集加成员 / 声明面 /
    登记构造器 / 前端消费 / 账本 + 本表"，没有"刷新通道"这一格，而同一节又写死
    "生命周期是派生式：没有清除事件、没有新 delta"——清单被逐字执行，装备区废除 / 状态标签 /
    化身这三个显示面就都只能在 `commitView`（= 下一次询问）刷新。

    判据只钉**文档与代码同名**：清单点名 `projection.PAYLOAD_KEYS`（唯一登记处）与
    `display_facts`（通道），`frontend-map.md` 不再提退役的 `snapshotFingerprint`
    （改了实现却不改文档，下一个人就会照着旧名字改错地方）。
    """
    # 2026-12-16 retro：§3 封闭集登记表已从 `shapes.md` 拆到 `shapes-registry.md`
    # （编号不变）——清单正文跟着搬，判据仍只钉"文档与代码同名"。
    shapes = (
        REPO_ROOT / "docs" / "agents" / "skill-authoring" / "shapes-registry.md"
    ).read_text(encoding="utf-8")
    section = shapes.split("### 3.11 显示组件登记表", 1)[1].split("### 3.12", 1)[0]
    assert "PAYLOAD_KEYS" in section, (
        "§3.11 的「加一档要落齐哪几处」必须点名 `projection.PAYLOAD_KEYS`（刷新通道登记表）"
    )
    assert "display_facts" in section, (
        "§3.11 必须说明显示组件走 `display_facts` 通道（不登记就只能在 commitView 刷新）"
    )
    for level_key in ('("player", "hero_tags")', '("skill", "appearance")'):
        assert level_key in section, (
            f"两类显示组件的登记格要在清单里点名（现有组件读的是哪一格）：缺 {level_key}"
        )

    frontend_map = (REPO_ROOT / "docs" / "agents" / "frontend-map.md").read_text(
        encoding="utf-8"
    )
    assert "snapshotFingerprint" not in frontend_map, (
        "`snapshotFingerprint` 已退役（票 01 改成 `viewFingerprint` 的整份视图摘要）："
        "文档里留着旧名字会让下一个人去改一个不存在的函数"
    )
    assert "viewFingerprint" in frontend_map, "空转轮询的判据要在前端地图里写清新的名字"

    glossary = (REPO_ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    assert "**派生显示字段**：" in glossary, (
        "GLOSSARY 要有「派生显示字段」词条——它是这条路线的领域词（没有 delta、靠事实通道刷新）"
    )


# ---------------------------------------------------------------------------
# hero-portraits 票 06：测试垫片认得 `<img>`（立绘断言的先决条件）
# ---------------------------------------------------------------------------

_UI_SMOKE = REPO_ROOT / "tests" / "support" / "ui_smoke.mjs"
"""烟测的 DOM 垫片（`El` / 静态节点 / 读数口都在这一份里；行为面归 `bash tests/smoke-web.sh`）。"""

_SHIM_STATIC_TAGS = re.compile(r"const STATIC_NODE_PATTERN = /<\((?P<tags>[^)]+)\)")
"""垫片建静态节点的那条正则的标签交替（`STATIC_NODE_PATTERN` 第一组）。"""


def _shim_static_tags() -> set[str]:
    """垫片的静态节点正则认得的标签集合（`index.html` 里带 id 的标签按它建节点）。"""
    match = _SHIM_STATIC_TAGS.search(_UI_SMOKE.read_text(encoding="utf-8"))
    assert match is not None, (
        "ui_smoke.mjs 里找不到 `const STATIC_NODE_PATTERN = /<(input|…)/`——"
        "垫片的正则被改名 / 改写时，这条登记测试要一起改"
    )
    return {tag.strip() for tag in match.group("tags").split("|") if tag.strip()}


def test_the_ui_smoke_shim_knows_the_image_tag() -> None:
    """`<img>` 是仓里首例图片资源（hero-portraits 票 06，spec §3 硬约束 7）：四件登记一个不能少。

    缺陷的形状是**静默失明**，不是报错：垫片不认 `img` 时，静态 `<img id=...>` 根本不会被建，
    `$()` 命中垫片"缺 id 就造一个空 div"的兜底 ⇒ 立绘断言读到空串、照样报绿。四件登记缺任何
    一件，同一形状都会从另一条缝里回来：

    1. 静态节点正则认 `img`（`index.html` 的 `<img id=...>` 才会被建出来）；
    2. `El` 有 `src`（可写）/ `alt` / `complete` / `naturalWidth` / `naturalHeight` 读数件；
    3. 四处标签白名单（M7-20e / M7-21b / M7-25b / VT-01b）与正则一致——白名单是「新加的静态
       节点只用垫片认识的标签」的登记。M7-21b / M7-25b / VT-01b 各自还有
       `!section.includes("<img")`：棋盘 / 编辑器 / 价值表**不许用图**是它们自己的判据，
       白名单只说明垫片认不认得；
    4. `SGS_SMOKE_IMG` 读数按 `/art/` 前缀判「这是不是立绘」。

    行为面（`createElement("img")` 的读数三档、静态节点的 `$()` 可达性）由烟测自检
    `U-IMG-00a..c` 跑**真垫片**钉；这里只钉登记，不重跑 DOM。
    """
    text = _UI_SMOKE.read_text(encoding="utf-8")
    tags = _shim_static_tags()
    assert "img" in tags, f"垫片的静态节点正则不认 `img`：{sorted(tags)}"

    for member in (
        "get src()",
        "set src(",
        "get alt()",
        "get complete()",
        "get naturalWidth()",
        "get naturalHeight()",
    ):
        assert member in text, (
            f"垫片的 `El` 缺立绘读数件 `{member}`（`src` 必须可写 ⇒ 必须有 getter / setter 一对）"
        )

    whitelists = re.findall(r"const allowedTags = new Set\(\[(.*?)\]\)", text, re.S)
    assert len(whitelists) == 4, (
        f"标签白名单应为 4 处（M7-20e / M7-21b / M7-25b / VT-01b），实际 {len(whitelists)} 处"
    )
    for index, body in enumerate(whitelists, start=1):
        declared = {name.strip().strip('"') for name in body.split(",") if name.strip()}
        assert declared <= tags, (
            f"第 {index} 处标签白名单放行了垫片建不出节点的标签：{sorted(declared - tags)}"
        )
        assert "img" in declared, (
            f"第 {index} 处标签白名单没有 `img`（垫片已认得它；白名单是「只用垫片认识的标签」"
            f"的登记）：{sorted(declared)}"
        )

    assert "const SGS_SMOKE_IMG = {" in text, (
        "垫片缺 `SGS_SMOKE_IMG` 读数口（票 06 的可核读数：区分「建出来了没 src」与「src 指向 /art/」）"
    )
    assert 'const SMOKE_IMG_ART = "/art/"' in text, (
        "读数要按 `/art/` 前缀判「这是不是立绘」，否则断言只能读到空串（读数就没意义了）"
    )


# ---------------------------------------------------------------------------
# hero-portraits 票 04：环桌几何（贴边马蹄 + 块放大 + 底栏）
#
# 环区 = 1600 × (900 − 顶栏 56 − 底栏 291) = **1600×553** 设计单位；座位外矩形 = **263×188**
# （210×150 的 +25%，裁决 Q16），马蹄内边距 16。这三样数字**只住 `table.js`**：
# `ringSeatPositions(n)` 用它们算座位中心，`seat-view.js` 用同一份常量把座位盒写成百分比——
# CSS 里不再有座位尺寸（旧的 `.ring .seat { width: 13.125%; aspect-ratio: 210 / 150 }` 已删）。
#
# 探针跑真 `table.js`（node vm，**不建 DOM**）并调用纯函数；缺函数 / 缺常量**不抛**，
# 让红落在下面的断言上。跑法沿用 damage-fx / thunder / fire 那几支探针的同一套
# （`shutil.which("node")` + 临时目录 + `json.loads`），没有第二套 runner。
# ---------------------------------------------------------------------------

_RING_GEOMETRY_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 只载真 `table.js`：环桌排法是纯函数，**没有任何 DOM 依赖**（票面的「不读 DOM」）。
 * 这个 context 里连 `$` 都没有——函数体若偷偷摸 DOM，探针会当场炸。 */
const context = vm.createContext({ console });
context.globalThis = context;
vm.runInContext(readFileSync("tools/sgs_web/static/table.js", "utf8"), context, {
  filename: "table.js",
});

const report = vm.runInContext(`(() => {
  const defined = (name) => { try { return typeof eval(name) !== "undefined"; } catch { return false; } };
  const missing = ["ringSeatPositions", "RING_STAGE", "RING_SEAT"].filter((name) => !defined(name));
  if (missing.length) return JSON.stringify({ missing });
  const counts = {};
  for (let count = 2; count <= 8; count += 1) counts[count] = ringSeatPositions(count);
  return JSON.stringify({
    missing: [],
    stage: RING_STAGE,
    seat: RING_SEAT,
    counts,
    degenerate: [0, 1].map((count) => ringSeatPositions(count)),
  });
})()`, context);
process.stdout.write(report);
"""


def _ring_geometry_probe() -> dict:
    """跑真 `table.js`（node vm，无 DOM），拿回 2~8 人局的座位中心 + 两个几何常量。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "ring_geometry_probe.mjs"
        probe.write_text(_RING_GEOMETRY_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"环桌几何探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def ring_geometry_probe() -> dict:
    """2~8 人局一次跑完（node 启动约 100ms，不必逐个人数各跑一遍）。"""
    return _ring_geometry_probe()


def test_the_ring_seats_never_overlap_from_two_to_eight_players(ring_geometry_probe: dict) -> None:
    """票 04 的判据：2~8 人局逐个人数，任意两席不重叠、每席都在环区内、沿周长等距。

    断的是**几何性质**，不是把期望坐标抄一遍（抄一遍就是同义反复）：

    - 不重叠 = 轴对齐盒的票面原式 `|dx| >= w 或 |dy| >= h`；
    - 在环区内 = 盒子的四条边都落在 `[内边距, 环区 − 内边距]` 里；
    - 等距 = 沿周长相邻两席的位移相等（`周长 / 对手数`），第一席在半个档距处；
    - 8 人局额外钉「横向吃满」：最左 / 最右的盒子边正好压在内边距上（裁决 §4 的 x 16…1584）。

    期望值一律从独立算式（周长、档距）现算，不从被测函数的结果反推。
    """
    assert not ring_geometry_probe["missing"], (
        f"table.js 缺环桌几何的公开口：{ring_geometry_probe['missing']}"
        "（排法必须是纯函数 ringSeatPositions(n)；尺寸只在 RING_STAGE / RING_SEAT 一处）"
    )
    stage = ring_geometry_probe["stage"]
    seat = ring_geometry_probe["seat"]
    # 环区高必须与 CSS 的三项闭合：900 − 顶栏 6.2%（≈56）− 底栏（`.table-bottom` 的 flex 基准）。
    bar = re.search(r"flex:\s*0 0 calc\((\d+(?:\.\d+)?) \* var\(--dsu\)\)", _css_rule(".table-bottom"))
    assert bar is not None, "底栏高度必须写成 dsu 算式"
    expected_stage = {"width": 1600, "height": 900 - 56 - int(float(bar.group(1)))}
    assert stage == expected_stage, (
        f"环区 = 1600 × (900 − 顶栏 56 − 底栏 {bar.group(1)}) = {expected_stage}，实得 {stage}"
    )
    assert (seat["width"], seat["height"], seat["margin"]) == (263, 188, 16), (
        f"座位外矩形 = 263×188（210×150 的 +25%，裁决 Q16）+ 马蹄内边距 16，实得 {seat}"
    )
    assert ring_geometry_probe["degenerate"] == [[], []], (
        f"少于 2 人不排（自己不在环上），实得 {ring_geometry_probe['degenerate']}"
    )

    w, h, margin = seat["width"], seat["height"], seat["margin"]
    vertical = stage["height"] - h - margin * 2
    horizontal = stage["width"] - w - margin * 2
    perimeter = vertical * 2 + horizontal

    for count in range(2, 9):
        positions = ring_geometry_probe["counts"][str(count)]
        opponents = count - 1
        assert len(positions) == opponents, (
            f"{count} 人局：环上应有 {opponents} 个对手席，实得 {len(positions)}"
        )
        assert [p["seatOffset"] for p in positions] == list(range(1, opponents + 1)), (
            f"{count} 人局：座号必须是自己 +1、+2 …（实得 {[p['seatOffset'] for p in positions]}）"
        )
        for index, first in enumerate(positions):
            for second in positions[index + 1:]:
                dx = abs(first["x"] - second["x"])
                dy = abs(first["y"] - second["y"])
                assert dx >= w or dy >= h, (
                    f"{count} 人局：座位 {first['seatOffset']} 与 {second['seatOffset']} 重叠"
                    f"（dx={dx:.2f} < {w} 且 dy={dy:.2f} < {h}）"
                )
        for seat_position in positions:
            label = f"{count} 人局座位 {seat_position['seatOffset']}"
            assert seat_position["x"] - w / 2 >= margin - 1e-6, f"{label} 越出环区左沿"
            assert seat_position["x"] + w / 2 <= stage["width"] - margin + 1e-6, f"{label} 越出右沿"
            assert seat_position["y"] - h / 2 >= margin - 1e-6, f"{label} 越出上沿"
            assert seat_position["y"] + h / 2 <= stage["height"] - margin + 1e-6, f"{label} 越出下沿"
        step = perimeter / opponents
        gaps = [positions[i + 1]["t"] - positions[i]["t"] for i in range(opponents - 1)]
        assert all(abs(gap - step) < 1e-6 for gap in gaps), (
            f"{count} 人局：沿周长必须等距（档距 {step:.3f}，实得 {[round(g, 3) for g in gaps]}）"
        )
        assert abs(positions[0]["t"] - step / 2) < 1e-6, (
            f"{count} 人局：第一席应在半个档距处（{step / 2:.3f}），实得 {positions[0]['t']:.3f}"
        )
        # 拐角净空（票 04 对原型算法唯一的一处补丁）：原型的等距走法在 6 人局（5 个对手）把臂上
        # 那一席放在 y=266.7，与顶排最近那席差 dx=247.9 / dy=156.7（都小于 263×188 ⇒ 重叠）。
        # 修法是把它往下让到顶排 + 一整块高（留 8 dsu 空气），`t` 仍是等距值。
        # 2026-11-30：底栏 265 → 291，环区 579 → 553 —— 7 人局也进同一处净空（同一份判据，
        # 不是新算法）；2–5 人局仍原样照原型走法排。
        clamped = [p for p in positions if p.get("clamped")]
        if count in (6, 7):
            assert len(clamped) == 2, (
                f"6 人局应有对称的一对被拐角净空推下去，实得 {[(c['x'], c['y']) for c in clamped]}"
            )
            assert abs(clamped[0]["x"] + clamped[1]["x"] - stage["width"]) < 1e-6, (
                "拐角净空只许推 `y`，左右两席必须仍对称"
            )
            top_y = min(p["y"] for p in positions if not p.get("clamped"))
            assert all(c["y"] - top_y > h for c in clamped), (
                f"被推下去的座位要真的让开顶排一整块高（顶排 y={top_y}，实得 "
                f"{[c['y'] for c in clamped]}）"
            )
        else:
            assert not clamped, (
                f"{count} 人局不该触发拐角净空（原型读数在这一档是不重叠的），"
                f"实得 {[(c['x'], c['y']) for c in clamped]}"
            )
        if count == 8:
            left = min(p["x"] for p in positions) - w / 2
            right = max(p["x"] for p in positions) + w / 2
            assert abs(left - margin) < 1e-6 and abs(right - (stage["width"] - margin)) < 1e-6, (
                f"8 人局：马蹄要横向吃满（x {margin}…{stage['width'] - margin}），"
                f"实得 x {left:.2f}…{right:.2f}"
            )


def test_the_ring_seat_size_lives_in_one_module_and_the_bottom_bar_grew_with_the_blocks(
    ring_geometry_probe: dict,
) -> None:
    """票 04 的另外三件：一个数只许一处、自己的座位、底栏与底部面板次序。

    - **单一真源**：`.ring .seat` 里不许再写 width / aspect-ratio。旧版 CSS 的 `13.125%`
      与 JS 的 `210` 是同一个数的两处重复（210/1600），本票把它收进 `table.js:RING_SEAT`。
    - **自己的座位** 330×238（`264×190` 的 +25%，裁决 Q18）：底栏只有 265 dsu，238 装得下。
    - **底栏** 27.5%（≈247.5 dsu）→ `calc(265 * var(--dsu))` → **291**（用户 2026-11-30：
      卡面 +30% 之后「手牌 159 + 定高提示条 90 + 缝」装不进 265 的内容高）。
    - **底部面板次序 = DOM 次序**（`记录` → 提示 / 手牌 → 技能 → **自己的块在最右**，
      裁决 §7②）：CSS 里没有 `order:` / `row-reverse` 反着排。
    """
    # 注释里可以写"旧版这里是 width: 13.125%"，判据只看**声明**（先剥注释，与 `_css_rules()` 同一口径）。
    css = re.sub(r"/\*.*?\*/", "", _CSS_TEXT, flags=re.S)
    ring_seat = re.sub(r"/\*.*?\*/", "", _css_rule(".ring .seat"), flags=re.S)
    assert not re.search(r"(?:^|;)\s*width\s*:", ring_seat), (
        f"座位尺寸不许在 CSS 里再写一份（真源是 table.js:RING_SEAT）：{ring_seat}"
    )
    assert "aspect-ratio" not in ring_seat, (
        f"座位尺寸不许在 CSS 里再写一份（真源是 table.js:RING_SEAT）：{ring_seat}"
    )
    assert "13.125" not in css, (
        "13.125%（= 210/1600）是旧座位宽的第二份副本，已随 RING_SEAT 收进 table.js"
    )

    self_seat = _css_rule(".seat.self")
    assert re.search(r"flex:\s*0 0 calc\(330 \* var\(--dsu\)\)", self_seat), (
        f"自己的座位宽 = 330 dsu（264×190 的 +25%），实得：{self_seat}"
    )
    assert re.search(r"aspect-ratio:\s*330 / 238", self_seat), (
        f"自己的座位高 238 dsu（同一份 +25%），实得：{self_seat}"
    )
    assert not re.search(r"aspect-ratio:\s*292 / 210", _CSS_TEXT), "旧的 292×210 自己座位已替换"

    bottom = _css_rule(".table-bottom")
    assert re.search(r"flex:\s*0 0 calc\(291 \* var\(--dsu\)\)", bottom), (
        f"底栏 = 291 dsu（2026-11-30 卡面放大后的内容高），实得：{bottom}"
    )
    assert not re.search(r"flex:\s*0 0 27\.5%", bottom), f"旧的 27.5% 底栏已替换：{bottom}"
    # 三个数必须闭合：环区高 = 900 − 顶栏 − 底栏。环区高**读产品常量**（`table.js:RING_STAGE`，
    # 探针现跑真源码），不是把 579 再抄一遍——抄一遍就是同义反复。顶栏 CSS 是
    # `.table-topbar { flex: 0 0 6.2% }`（壳高 6.2% ⇒ **55.8** dsu），闭合算式按整数 **56** 折算：
    # 0.2 dsu 看不出来，票 04 的「环区高取 579，不取 579.2」就是这么定的。
    topbar = _css_rule(".table-topbar")
    assert re.search(r"flex:\s*0 0 6\.2%", topbar), (
        f"牌桌顶栏必须是壳高的 6.2%（≈56 dsu，闭合算式的另一项）：{topbar}"
    )
    stage_height = ring_geometry_probe["stage"]["height"]
    assert stage_height + 291 + 56 == 900, (
        f"环区 {stage_height} + 顶栏 56 + 底栏 291 = 设计画布 900"
    )

    html = INDEX_HTML.read_text(encoding="utf-8")
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    bar = _element(builder.root, element_id="table-bottom")
    assert bar is not None, 'index.html 里找不到 <div id="table-bottom">'
    order = [
        child["attrs"].get("id") or (child["attrs"].get("class") or "").split()[0]
        for child in bar["children"]
        if child["tag"] in {"button", "div"}
    ]
    assert order == ["t-log-toggle", "hand-area", "t-skills", "t-self-seat"], (
        f"底部面板的次序 = DOM 次序（记录 → 提示 / 手牌 → 技能 → 自己的块在最右），实得 {order}"
    )
    assert not re.search(r"(?:^|[;{\s])order\s*:", _CSS_TEXT), (
        "底部面板的次序不许靠 CSS `order:` 反着排（次序的真源只有 DOM 一处："
        "`记录` → 提示 / 手牌 → 技能 → 自己的块在最右，裁决 §7②）"
    )
    assert "row-reverse" not in _CSS_TEXT, "底部面板不许用 row-reverse 反着排"


# ---------------------------------------------------------------- qunying 票 04

_PICK_ONE_FILES = ("options.js", "pending.js", "modal.js", "table.js", "seat-view.js")


def _pick_one_sources() -> dict[str, str]:
    return {name: (STATIC_DIR / name).read_text(encoding="utf-8") for name in _PICK_ONE_FILES}


def test_every_pick_one_face_paints_the_same_selected_class() -> None:
    """qunying 票 04：五条「选一项」的渲染路径共用**同一个**选中类 `.is-selected`。

    用户 2026-11-21 实机验收：「现在很多选项界面我选择一个选项后没有高亮」。判据是
    **形状驱动**的（不认技能 id），落点是五处：

    ① 牌桌小选项按钮组（`options.js:renderOptionButtons`）——渲染按 `state.selectedOption`
       画、点击后重铺同一份状态；
    ② 选座位（`table.js:seatInteraction` 的 `option_seats` 档）——选中武将带高亮环；
    ③ 单选项确认（`pending.js:isSingleOptionalOption`）——直提态不需要选中态，但要有
       "进行中"反馈（下一条测试钉它）；
    ④ 选择型弹窗（`modal.js:stepDialogKind` 的 `choice`）——一击即提交，点击当场画；
    ⑤ 多选勾选面（`options.js:renderMultiSelect`）是参考面，**不改**（它仍用 `.sel`）。

    这里钉的是**跨文件接线**（行为归 `tests/support/ui_smoke.mjs` 的 `Q04-*`）：类名只有
    一份、清点只有一处、每一击即提交的行都把被点的节点交出去。
    """
    sources = _pick_one_sources()
    options = sources["options.js"]
    # ① 类名的唯一定义处（别处引用常量 / 同一个字面量，不再发明第二个类名）。
    assert 'const OPTION_SELECTED_CLASS = "is-selected";' in options
    assert options.count('"is-selected"') == 1, (
        "选中类的字面量只许出现在 OPTION_SELECTED_CLASS 的定义里（其余走常量）"
    )
    # ② 渲染与点击共用同一个画 / 摘口。
    assert "function paintOptionSelected(" in options
    assert "function clearOptionSelected(" in options
    # ③ 一击即提交的面（选择型弹窗 / 激活面 / 武将牌选项行）必须把**被点的节点**交出去：
    #    没有重绘可等，只能就地画；请求结束再摘（[G3] 的回滚）。
    assert "paintOptionSelected(node, true);" in options
    assert "clearOptionSelected();\n}" in options
    assert "submitDialogChoice(pending, index, node)" in sources["modal.js"]
    assert "submitDialogChoice(pending, actions.indexOf(action), row)" in sources["pending.js"]
    # ④ 选座位面：统一类进了座位交互态，也登记进座位状态类全集（否则 applySeatState 不 toggle）。
    assert 'classes.push("is-selected");' in sources["table.js"]
    assert '"is-selected",' in sources["seat-view.js"]
    # ⑤ 清点只有一处实现（`classList.remove("is-selected")` 只该出现在 clearOptionSelected 里）。
    assert options.count("classList.remove(OPTION_SELECTED_CLASS)") == 1, (
        "回滚必须只有 clearOptionSelected 一处实现"
    )
    # ⑥ 样式只住 style.css：选项按钮与座位各一条。
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".opt.is-selected {" in style
    assert ".seat.is-selected {" in style


def test_the_selected_state_is_cleared_on_submit_reject_and_never_on_disabled_or_replay() -> None:
    """qunying 票 04 §2 的四条边界 → 落到代码里的**那一行**。

    - [G1] 直提态：请求在飞时询问面挂 `is-submitting`（`提交中…`），结束后摘；
    - [G2] 置灰项：点击前的 `index < 0` 守卫 + 画的条件，两处都不给选中态；
    - [G3] 提交 / 取消 / 超时 / 服务端拒收后回滚：`submitLeftAction` / `cancelOrClear` 在
      `await submitAction(...)` **之后**清，一击即提交的面在 `submitDialogChoice` 里清；
    - [G4] 回放：画的条件带 `!state.playback`，点击口也拒绝。

    行为证据在 `tests/support/ui_smoke.mjs` 的 `Q04-05 / Q04-06 / Q04-10 / Q04-10b / Q04-12`；
    这里钉住"清点没有被挪走"（重绘式清理在这两条面上不成立：失败时没有新的一面可画）。
    """
    sources = _pick_one_sources()
    options = sources["options.js"]
    pending = sources["pending.js"]
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    # [G2] / [G4]：渲染条件（置灰项 `index < 0` 永不等于选中下标；回放期恒不画）。
    assert "index >= 0 && !state.playback && state.selectedOption === index" in options
    # [G2] / [G4]：点击口的同一对守卫。
    assert "if (index < 0) return;" in options
    assert "if (state.playback || state.submitBusy) return;" in options

    # [G1]：进行中反馈的判据是 **submitBusy**（请求真的在飞），不是"点了按钮"。
    assert "function markSubmitInFlight(" in pending
    assert "if (state.submitBusy) markSubmitInFlight();" in pending
    assert "function clearSubmitInFlight(" in pending
    # 提交键路径：请求结束后摘掉旧的选中态（成功时已重铺；失败时这一行就是回滚）。
    submit_body = pending.split("async function submitLeftAction()", 1)[1].split("\n}", 1)[0]
    assert "await request;" in submit_body
    assert "clearOptionSelected();" in submit_body
    # 取消 / 放弃（送 Pass）那条路同样在请求结束后清。
    cancel_body = pending.split("async function cancelOrClear()", 1)[1].split("\n}", 1)[0]
    assert "clearOptionSelected();" in cancel_body
    # 一击即提交的弹窗：请求一结束就摘（成功 / 400 拒收 / 409 过期都走这一行）。
    dialog_body = options.split("async function submitDialogChoice(", 1)[1].split("\n}", 1)[0]
    assert "paintOptionSelected(node, true);" in dialog_body
    assert "await submitAction(before);" in dialog_body
    assert "clearOptionSelected();" in dialog_body

    # 换面 / 起播时上一问的"提交中…"不跨问。
    assert 'options.classList.remove("is-submitting");' in pending
    assert ".options.is-submitting::after {" in style


def test_the_card_art_manifest_matches_the_files_on_disk() -> None:
    """牌面插图的清单**不许有死文件**（stage-caption 票 05，用户素材）。

    插图是用户素材（同 `pic/portraits/` 的姿态）：公开仓 / CI 可能一份都没有。故判据是
    **单向**的——"有文件却没声明"判红（永远画不出来）；"声明了但还没放图"不判红（用户会陆续
    放进来，流程写在 `static/cards/README.md`）。

    2026-12-04 卡面 v2 起，每张图是 **`tools/build-card-art.py` 从无框原型图烘出的卡底**
    （宣纸框 + 画窗 + 装裱角 + 顶边分类色条），尺寸 = 显示尺寸 × 2 密度（114×161 ⇒ 228×322）；
    牌名 / 花色点数 / 类别朱印 / 底行由 DOM 叠上去（`battle-ui.css`），生成脚本 `DENSITY = 2`。
    """
    art_dir = STATIC_DIR / "cards"
    assert art_dir.is_dir(), "static/cards/ 必须存在（牌面插图）"
    assert (art_dir / "README.md").is_file(), "目录约定必须写在 static/cards/README.md"
    source = (STATIC_DIR / "card-view.js").read_text(encoding="utf-8")
    block = source[source.index("const CARD_ART_TYPES"):]
    declared = set(re.findall(r'"([a-z_]+)"', block[: block.index("]);")]))
    on_disk = {path.stem for path in art_dir.glob("*.png")}
    stray = on_disk - declared
    assert not stray, f"有文件却没声明（永远画不出来）：{sorted(stray)}"

    import struct

    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    card_w = int(re.search(r"--card-w:\s*(\d+)\s*;", css).group(1))
    card_h = int(re.search(r"--card-h:\s*(\d+)\s*;", css).group(1))
    density = 2                                     # `tools/build-card-art.py:DENSITY`
    expected = (card_w * density, card_h * density)
    for path in sorted(art_dir.glob("*.png")):
        head = path.read_bytes()[:24]
        assert head[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} 必须是 PNG"
        width, height = struct.unpack(">II", head[16:24])
        assert (width, height) == expected, (
            f"{path.name} 必须是 {expected[0]}×{expected[1]}（显示 {card_w}×{card_h} × {density}），"
            f"实际 {width}×{height}"
        )
    assert 'url("cards/frame.png")' not in (STATIC_DIR / "style.css").read_text(encoding="utf-8"), (
        "不再有独立卡框：卡框已经合成在每张牌面插图里"
    )


def test_the_virtual_and_transformed_corner_badge_is_the_single_char_name_size() -> None:
    """bug-batch 票 16 / 用户 2026-12-05：「虚 / 转」角标放大到**单字牌名**的大小。

    判据是**同一个字号来源**（不写像素截图）：角标字号读 `--card-corner-fs`，而它直接引用
    牌名基准 `--card-name-fs`——而单字牌名在 `core.js:cardNameFontSize` 里恰好取基准号
    （`min(基准, 可读宽 / 字数)`，1 字恒 = 基准）。牌桌卡面与舞台卡面（都在 `#table-shell`
    下、共用同一条 `.card.face .corner`）因此逐字一致；44×62 的判定 / 装备槽缩略图按
    44 / 114 的比例缩（盒 12、字 9），不撑破槽位。
    """
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    core = (STATIC_DIR / "core.js").read_text(encoding="utf-8")

    # 单字牌名的实际字号 = 牌名基准（`cardNameFontSize` 的 1 字档）。
    name_base = int(re.search(r"--card-name-fs:\s*(\d+)\s*;", css).group(1))
    core_base = int(re.search(r"const CARD_NAME_BASE_FS = (\d+);", core).group(1))
    assert name_base == core_base == 23, (
        f"牌名基准漂了：style.css --card-name-fs={name_base} / core.js CARD_NAME_BASE_FS={core_base}"
    )
    assert re.search(
        r"return Math\.max\(CARD_NAME_MIN_FS, Math\.min\(CARD_NAME_BASE_FS, fitted\)\)",
        core,
    ), "单字牌名必须取基准字号（1 字时 fitted > 基准 ⇒ 落基准）"
    assert re.search(r"--card-corner-fs:\s*var\(--card-name-fs\)", css), (
        "角标字号必须直接引用牌名基准（同一个来源，不另抄一个数）"
    )

    # 两套卡面（通用 / 牌桌壳）读同一个字号变量；盒子用同一个 `--card-corner`。
    generic = re.search(r"\.card\.face \.corner\s*\{(?P<body>[^}]*)\}", css).group("body")
    table = re.search(
        r"#table-shell \.card\.face \.corner\s*\{(?P<body>[^}]*)\}", battle
    ).group("body")
    for name, body in (("style.css", generic), ("battle-ui.css", table)):
        assert "font-size: calc(var(--card-corner-fs) * var(--dsu))" in body, (
            f"{name} 的角标字号不是单字牌名档：{body}"
        )
        assert "calc(var(--card-corner) * var(--dsu))" in body, (
            f"{name} 的角标盒子没跟着放大：{body}"
        )

    # 44×62 缩略图按比例缩（44/114 ≈ 0.386 ⇒ 盒 12 / 字 9），不能撑破槽位。
    mini = re.search(
        r"\.cards\.mini \.card\.face \.corner\s*\{(?P<body>[^}]*)\}", css
    ).group("body")
    assert "min-width: calc(12 * var(--dsu))" in mini and "height: calc(12 * var(--dsu))" in mini
    assert "font-size: calc(9 * var(--dsu))" in mini
    assert not re.search(r"font-size: calc\((?:[2-9]\d|\d{3,})", mini), (
        f"缩略图的角标字号必须按比例缩小：{mini}"
    )


def test_the_graph_node_layer_does_not_swallow_the_empty_cells() -> None:
    """M8 票 22 的实机回归（用户 2026-12-01："大节页签 → 网格 → 点空格子（无反应）"）。

    节点层铺满整个网格（`inset: 0`、`z-index: 2`），它必须**不吃指针**，否则空格子的点击与
    拖放永远落不到下面那层 `.script-editor-cells`（`z-index: 0`）——"点格建房间"与"拖节点到
    别格"两条都会静默失效；吃回指针的只能是真正的节点盒子 `.script-node`（点击 / 拖动靠它）。

    这条只能静态断言：DOM 垫片没有布局引擎，票 22 的探针把点击直接派给格子，测得出"格子上有
    监听"，测不出"这格根本收不到事件"——实机就是这么漏的。
    """
    def bodies(selector: str) -> list[str]:
        """该选择器**单独成条**的规则正文（`_css_rule` 会先撞上 `.edges, .nodes` 那条分组规则）。"""
        return [body for sel, body in _css_rules() if sel == selector]

    assert bodies(".script-graph-nodes"), "style.css 里缺少单列的 .script-graph-nodes 规则"
    assert any(re.search(r"pointer-events:\s*none", body) for body in bodies(".script-graph-nodes")), (
        "节点层不能吃指针（否则点空格子 / 拖节点到别格都落不到格子层）"
    )
    assert any(re.search(r"pointer-events:\s*auto", body) for body in bodies(".script-node")), (
        "节点盒子必须吃回指针（节点的点击 / 拖动靠它）"
    )
    assert any(re.search(r"z-index:\s*0", body) for body in bodies(".script-editor-cells")), (
        "格子层仍在节点层之下（z-index 0），靠节点层不吃指针才收得到事件"
    )


# ---------------------------------------------------------------------------
# M8 票 28：副本全局技能按普通技能（名字 + 说明）显示，并单独分组
# ---------------------------------------------------------------------------


def test_the_loadout_global_skills_are_cards_with_the_shared_skill_tooltip() -> None:
    """用户 2026-12-03：遗物 / 副本全局技能排在背包**下面**，卡片与背包同一份卡面，
    悬停出**同一个**技能浮层。

    - 全局技能读棋盘体 `run.global_skills`（`{id, name, desc}`），不读只有名字的
      `global_skill_names`（那一列留给棋盘右侧 HUD）；
    - 格子上挂 `data-skill` = `gs.*` 的 id（浮层的宿主判据），画法与背包同一份
      `skillCardPaint(..., {kind: "global"})`；
    - 全局技能不在价值表目录里 ⇒ `skill-tip.js` 的最后一级来源就是 `run.global_skills`，
      类别文案 = 「副本全局技能」。
    """
    source = _loadout_source()
    render = _function_source(source, "scriptLoadoutRender")
    block = render[
        render.index("scriptLoadoutGlobalSkills()"):
        render.index('const relicHint = $("script-loadout-relic-hint");')
    ]
    assert "scriptLoadoutGlobalSkills()" in block, (
        f"整备面的全局技能行必须读新载荷 `run.global_skills`：{block}"
    )
    assert "scriptLoadoutGlobalCell(" in block, (
        f"全局技能要经同一格卡面铺出来（与背包同款）：{block}"
    )
    assert "global_skill_names" not in block, (
        "整备面不再只印名字列——名字列留给棋盘右侧 HUD（spec §10）"
    )

    cell = _function_source(source, "scriptLoadoutGlobalCell")
    assert 'cell.setAttribute("data-skill", id)' in cell, (
        f"全局技能格是浮层宿主（`data-skill` = gs.* 的 id）：{cell}"
    )
    assert "skillCardPaint(" in cell and 'kind: "global"' in cell, (
        f"卡面与背包同一份（`skillCardPaint` 的 global 档）：{cell}"
    )
    assert 'global: "副本全局技能"' in source, (
        "类别文案只住 `SCRIPT_ITEM_KIND_LABELS`（浮层的 `.tt-kind` 读它）"
    )

    tip = (STATIC_DIR / "skill-tip.js").read_text(encoding="utf-8")
    assert "run.global_skills" in tip, (
        "浮层要能用棋盘体的 `run.global_skills` 兜底（全局技能不在价值表目录里）"
    )
    assert 'kind: "global"' in tip, f"兜底行要标类别 global：{tip[:0]}"
    assert "var(--line)" in _css_rule(".skill-card.sv-relic"), "遗物卡仍是无稀有度材质"
    assert "#b58b2a" in _css_rule(".skill-card.sv-global"), (
        "副本全局技能卡只差左缘那一档暗金（用户口径：和技能卡同一个形状）"
    )


def test_the_detail_page_separates_the_global_skill_group_with_the_existing_divider() -> None:
    """详情页的「副本全局技能」组在技能区之后，用**同一条** `.detail-divider` 分开。

    判据分两段读真源码：① `renderHeroDetailBody` 在装备技能之后先造分割线、再挂
    `detailRunColumnsSection`；② 该组函数写出 `.run-globals` 分组类、说明节点，并读
    棋盘体的 `run.global_skills`（不是前端第二份文案）。
    """
    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    render = _function_source(detail_js, "renderHeroDetailBody")
    after_equip = render[render.index('"装备技能"'):]
    assert 'runDivider.className = "detail-divider"' in after_equip, (
        f"副本全局技能组前要复用 `.detail-divider`（不新造第二种分隔线）：{after_equip}"
    )
    assert after_equip.index("runDivider.className") < after_equip.index(
        "text.appendChild(runResources)"
    ), "先画分割线、再挂「副本全局技能」组（DOM 次序）"
    group = _function_source(detail_js, "detailRunColumnsSection")
    assert '"run-globals"' in group, f"分组类写在真脚本里：{group}"
    assert '"run-resource-desc"' in group, f"每行要写出说明节点：{group}"
    assert "global_skills" in group, (
        f"说明读服务端下发的 `run.global_skills`（与名字列同源同序）：{group}"
    )


# ---------------------------------------------------------------------------
# M8 票 35：标签栏（棋盘右侧 / 整备面 / 角色详情页）与进节点回执（ADR-037）
# ---------------------------------------------------------------------------
#
# 票 34 已经把 `run.tags`（`[{id, name, text}]`）与顶层 `tag_events` 放进棋盘体；本票只做
# 显示。判据分三层：① `index.html` 的静态挂载点；② 真的 `script-loadout.js` 在 node `vm`
# 里画出来的格子 / 回执（DOM 垫片，不抄 JS）；③ 角色详情页的第三栏（静态读真源码）。

_TAG_DISPLAY_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 只够 `script-loadout.js` 的标签那几个口用的垫片（节点树 + `data-*` 属性表）。 */
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    style: {},
    attrs: {},
    children: [],
    classList: {
      add(...names) {
        for (const name of names) {
          if (!el.classList.contains(name)) el.className = `${el.className} ${name}`.trim();
        }
      },
      remove(...names) {
        el.className = el.className.split(/\s+/)
          .filter((name) => name && !names.includes(name)).join(" ");
      },
      contains(name) { return String(el.className || "").split(/\s+/).includes(name); },
      toggle(name, on) {
        if (on) el.classList.add(name);
        else el.classList.remove(name);
      },
    },
    appendChild(child) { el.children.push(child); child.parentNode = el; return child; },
    removeChild(child) { el.children = el.children.filter((item) => item !== child); },
    insertBefore(child) { el.children.unshift(child); child.parentNode = el; return child; },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(el.attrs, name) ? el.attrs[name] : null;
    },
    removeAttribute(name) { delete el.attrs[name]; },
    addEventListener() {},
    removeEventListener() {},
  };
  return el;
}

const context = vm.createContext({
  console,
  document: {
    getElementById: () => null,
    createElement: makeEl,
    documentElement: { setAttribute() {} },
    addEventListener() {},
  },
  location: { search: "" },
});
context.globalThis = context;
context.window = context;

/* 棋盘体：`run.tags` 两行（顺序 = 库里规则顺序）+ 两条进节点回执。第二条的 `applied`
 * 故意写一条**前端不认识**的摘要（前端只印服务端原话，不按效果种类解释）。 */
const board = {
  run: {
    tags: [
      { id: "tag.baoquan", name: "宝券", text: "进入商店时消耗：随机获得一件商品" },
      { id: "tag.shouming", name: "受命开荒", text: "进入问号房 +5 铜钱" },
    ],
  },
  tag_events: [
    {
      tag: "flag.baoquan",
      name: "宝券",
      text: "进入商店时消耗",
      applied: ["获得遗物 relic.extra_draw", "消耗标签 宝券"],
    },
    {
      tag: "flag.shouming",
      name: "受命开荒",
      text: "进入问号房 +5 铜钱",
      applied: ["铜钱 +5", "服务端原话 kind=whatever"],
    },
  ],
};
context.state = { script: { board } };
vm.runInContext(
  readFileSync("tools/sgs_web/static/script-loadout.js", "utf8"),
  context,
  { filename: "script-loadout.js" },
);

const result = vm.runInContext(`(() => {
  const tags = scriptLoadoutTags();
  const hud = scriptHudTagCell(0, tags[0]);
  const emptyHud = scriptHudTagCell(1, null);
  const receipt = scriptLoadoutTagReceipt();
  return JSON.stringify({
    tags,
    hud: { text: String(hud.textContent), className: String(hud.className), attrs: hud.attrs },
    emptyHud: { text: String(emptyHud.textContent), attrs: emptyHud.attrs },
    receipt,
  });
})()`, context, { filename: "tag_display.js" });
process.stdout.write(result);
"""


def _tag_display_probe() -> dict:
    """跑真的 `script-loadout.js`：标签行 / HUD 格 / 整备面格 / 进节点回执。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "tag_display_probe.mjs"
        probe.write_text(_TAG_DISPLAY_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"标签显示探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def _static_view() -> dict:
    """`index.html` 的整棵浅树（标签栏的静态挂载点按结构读）。"""
    builder = _TreeBuilder()
    builder.feed(INDEX_HTML.read_text(encoding="utf-8"))
    builder.close()
    return builder.root


def test_the_board_hud_and_loadout_have_a_tag_column_mount_point() -> None:
    """2026-12-02（剧本棋盘 UI 专项）：标签从棋盘右栏搬到**木牍资源条**（令牌）。

    - 棋盘：`#script-board-tags`（`.resbar-tokens`）在资源条里，令牌由脚本现铺；
    - 右栏：只留遗物 / 副本全局技能两栏（`#script-hud-columns`），不再有标签栏；
    - 整备面：**不再有标签栏**（用户 2026-12-03：「标签不用显示了，棋盘顶部有」——
      资源条令牌 + 进节点时的提示行回执就是它的落点）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    root = _static_view()
    resbar = _element(root, element_id="script-board-resbar")
    assert resbar is not None, "棋盘页少了木牍资源条 `#script-board-resbar`"
    tokens = _element(resbar, element_id="script-board-tags")
    assert tokens is not None, "资源条里少了标签令牌挂载点 `#script-board-tags`"
    assert "resbar-tokens" in (tokens["attrs"].get("class") or "").split(), (
        f"标签令牌沿用资源条那一套行形状（`.resbar-tokens`）：{tokens['attrs']}"
    )
    assert tokens["children"] == [], "挂载点是空的（令牌由脚本现铺）"

    hud = _element(root, element_id="script-hud")
    assert hud is not None, "棋盘右栏 `#script-hud` 不见了"
    assert _element(hud, element_id="script-hud-tag-grid") is None, (
        "标签已搬到木牍资源条，右栏不再有标签栏"
    )
    columns = _element(hud, element_id="script-hud-columns")
    assert columns is not None, "两栏（遗物 / 副本技能）要住同一块可滚区 `#script-hud-columns`"
    nested = {child["attrs"].get("id") for child in _descendants(columns)}
    assert {"script-hud-relic-grid", "script-hud-global-grid"} <= nested, (
        f"遗物 / 副本技能两栏都在 `#script-hud-columns` 里：{sorted(nested)}"
    )

    loadout = _element(root, element_id="script-loadout")
    assert loadout is not None, "整备面 `#script-loadout` 不见了"
    assert _element(loadout, element_id="script-loadout-tags") is None, (
        "标签不进背包窗（用户 2026-12-03）：整备面不该再有 `#script-loadout-tags`"
    )
    assert "script-loadout-tags" not in html, "静态壳里也不该再留标签栏"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    token_rule = _css_rule(".resbar-token")
    assert "vertical-rl" in token_rule, (
        f"标签令牌是竖排（中文令牌的形状）：{token_rule}"
    )
    assert ".script-tag {" not in style, "整备面的标签格样式已随标签栏删掉"


def test_the_tag_cells_print_the_name_and_carry_the_hover_text() -> None:
    """票 35 验收：真的 `script-loadout.js` 写出的标签读数与悬停属性。

    - 棋盘右侧 HUD：只印名字（与 spec §10 的遗物 / 副本技能两栏同一条口径），不挂说明；
    - **整备面不再有标签格**（用户 2026-12-03：标签不进背包窗，棋盘顶部木牍资源条播报）；
    - 空栏画一格占位「无」，版式不随数量变。
    """
    probe = _tag_display_probe()
    assert probe["tags"] == [
        {"id": "tag.baoquan", "name": "宝券", "text": "进入商店时消耗：随机获得一件商品"},
        {"id": "tag.shouming", "name": "受命开荒", "text": "进入问号房 +5 铜钱"},
    ], f"标签行只从棋盘体 `run.tags` 读（服务端已按规则顺序排好）：{probe['tags']}"

    hud = probe["hud"]
    assert hud["text"] == "宝券", f"棋盘右侧只印名字：{hud}"
    assert hud["attrs"].get("data-tag-id") == "tag.baoquan", hud
    assert "data-tag-desc" not in hud["attrs"], (
        f"棋盘右侧不挂悬停说明（只有名字那一栏）：{hud}"
    )
    assert probe["emptyHud"]["text"] == "无", probe["emptyHud"]
    assert probe["emptyHud"]["attrs"].get("data-empty") == "1", probe["emptyHud"]

    assert "cell" not in probe, (
        "整备面不再铺标签格（用户 2026-12-03；`scriptLoadoutTagCell` 已随这一条删掉）"
    )


def test_the_entry_receipt_prints_the_server_tag_events_verbatim() -> None:
    """票 35：进节点回执**只印服务端 `tag_events` 的摘要**，前端不解释效果。

    判据：`scriptLoadoutTagReceipt` 把每条回执拼成「名字：applied…」（多条用「；」），
    第二条里那条**前端不认识**的 `applied` 原话也一字不改地出现（前端零效果种类分支）。
    """
    receipt = _tag_display_probe()["receipt"]
    assert receipt == (
        "宝券：获得遗物 relic.extra_draw、消耗标签 宝券；"
        "受命开荒：铜钱 +5、服务端原话 kind=whatever"
    ), f"回执 = 服务端摘要逐字：{receipt}"


def test_the_detail_page_third_column_carries_the_tag_hover_text() -> None:
    """角色详情页的「本轮资源」加**第三栏「标签」**：名字 + `title` / `data-tag-desc`。

    判据读真源码：`detailRunColumnsSection` 读棋盘体 `run.tags`、写出 `run-tags` 分组与
    `data-tag-desc`（与整备面同一份作者文案）；样式在 `.hero-detail .run-tags` 下。
    """
    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    group = _function_source(detail_js, "detailRunColumnsSection")
    assert "run.tags" in group, f"标签那一栏读服务端下发的 `run.tags`：{group}"
    assert '"run-tags"' in group, f"分组类写在真脚本里：{group}"
    assert '"标签"' in group, f"栏头是「标签」：{group}"
    assert 'row.setAttribute("data-tag-desc"' in group, (
        f"悬停说明住 `data-tag-desc`（整备面同一份）：{group}"
    )
    assert 'row.setAttribute("title"' in group, f"悬停用 `title`：{group}"
    rule = _css_rule(".hero-detail .run-tags .run-resource-row")
    assert "cursor: help" in rule, f"详情页的标签行也要提示可悬停：{rule}"


# ---------------------------------------------------------------------------
# 覆盖层契约（用户 2026-12-02 裁定 R2：观感断言整批退役，只留"点得到"这一半）
# ---------------------------------------------------------------------------
# 全屏覆盖层最容易出的**不是**难看，而是**把整张牌桌的点击吃掉**：壳内一个 `inset: 0` 的
# `<svg>` / `<div>` 只要丢了 `pointer-events: none`，座位、手牌、按钮就整片点不动——而它平时
# 是透明的，看不出来。弹窗层级反向同理：覆盖层压到弹窗之上，弹窗里的按钮也点不到。
# 所以这一条只钉"不吃指针 / 让位给弹窗"；尺寸、颜色、时长一律归人验收。

_CLICK_THROUGH_SELECTORS = (
    ".target-lines",
    ".ink-bg",
    ".skill-ink-layer",
    ".fx-stage-layer",
    ".fx-stage-layer canvas",
    ".anim-layer",
    ".anim-flight",
    ".anim-phase-layer",
    ".anim-phase-float",
    ".damage-fx-layer",
    ".fx-flash",
    ".chain-mark",
    ".chain-fx-layer",
    ".death-fx-layer",
    ".vital-fx-layer",
    ".modal-backdrop",
)

_CLICKABLE_BACKDROPS = (".discard-backdrop", ".avatar-backdrop")

_BELOW_MODAL = (
    ".target-lines",
    ".anim-layer",
    ".anim-phase-layer",
    ".fx-stage-layer",
    ".damage-fx-layer",
    ".chain-fx-layer",
    ".death-fx-layer",
    ".vital-fx-layer",
)


def test_overlays_stay_click_through_and_below_the_modals() -> None:
    """全屏覆盖层不许吃指针；演出层一律让位给询问弹窗。

    删掉观感断言之后，这一条是**唯一的**覆盖层机械判据：它守的不是好看，是"点得到"。
    """
    for selector in _CLICK_THROUGH_SELECTORS:
        rule = _css_rule(selector)
        assert re.search(r"pointer-events:\s*none", rule), (
            f"{selector} 必须 pointer-events: none —— 全屏覆盖层一旦吃指针，"
            f"牌桌就整片点不动（实际：{rule}）"
        )

    for selector in _CLICKABLE_BACKDROPS:
        rule = _css_rule(selector)
        assert re.search(r"pointer-events:\s*auto", rule), (
            f"{selector} 是自家遮罩，必须自己吃指针（点它是关闭）：{rule}"
        )

    modal_z = _layer_z_index(".modal")
    for selector in _BELOW_MODAL:
        z = _layer_z_index(selector)
        assert z < modal_z, f"{selector}（z{z}）必须让位给询问弹窗（z{modal_z}）"


def test_the_described_choice_body_reuses_the_hero_card_rows() -> None:
    """zhujun 票 03：**带解释的选项步**（整肃三选一）复用「展示武将牌」的行渲染。

    判据（票面 §2.3 / §5 第二条）：

    - 前端**唯一**判据 `isDescribedChoiceStep` 只读载荷形状（`SELECT_OPTION` ∧ 无
      `option_seats` ∧ 无 `hero_card` ∧ `option_details` 至少一行有非空 `description`），
      **不认技能 id / 选项值**；
    - `stepDialogKind` 把它落到既有 `choice` 外壳（**不新增 kind**）；
    - 正文用 `renderDescribedChoiceBody`，容器 `.hero-card` + 逐行 `heroCardRowNode`
      ——与展示武将牌那一档同一套 DOM（不新增形状 / 不新增 CSS）；
    - 行文本 `row.text || optionText(row.choice, pending)`：服务端把声明行的 `text` 留空，
      中文名仍只住 `options.js:OPTION_LABELS`；
    - 标题读 `pending.context.requirement`（服务端已下发"选择一项整肃"）。
    """
    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))

    predicate = _js_function(modal, "isDescribedChoiceStep")
    assert 'pending.kind !== "SELECT_OPTION"' in predicate, predicate
    assert "pending.option_seats" in predicate, (
        f"座位选项面走牌桌点人，不进弹窗：{predicate}"
    )
    assert "pending.hero_card" in predicate, (
        f"展示武将牌那一档归 isShowHeroCardStep（不抢）：{predicate}"
    )
    assert "pending.option_details" in predicate, predicate
    assert "row.description" in predicate and "length > 0" in predicate, (
        f"判据 = 至少一行有非空 description：{predicate}"
    )
    assert "skill_id" not in predicate, f"判据不认技能 id：{predicate}"

    assert re.search(
        r"isDescribedChoiceStep\(pending\)\) return DIALOG_KINDS\.choice", modal
    ), "stepDialogKind 把它判成既有 choice 外壳（不新增 DIALOG_KINDS 成员）"

    render = _js_function(modal, "renderDescribedChoiceBody")
    assert '"hero-card"' in render, f"复用 .hero-card 容器：{render}"
    assert "heroCardRowNode(pending, row)" in render, f"逐行复用武将牌的行渲染：{render}"
    assert "pending.option_details" in render, render
    assert '"hero-card-sub"' not in render, "这一步不展示第 k/m 张武将牌（没有副标题）"
    assert "heroCardBlockNode" not in render, "这一步不展示武将块"
    assert "放弃" not in render and "Pass" not in render, "正文不画「放弃」"

    mode = _js_function(modal, "applyDialogContentMode")
    assert re.search(
        r"kind === DIALOG_KINDS\.choice && isDescribedChoiceStep\(pending\)", mode
    ), f"applyDialogContentMode 必须为它加一条正文分支：{mode}"
    assert "renderDescribedChoiceBody(pending)" in mode, mode

    row = _js_function(modal, "heroCardRowNode")
    assert "optionText(choice, pending)" in row, (
        f"声明行 text 留空 ⇒ 回落到 OPTION_LABELS（中文名不住后端）：{row}"
    )

    title = _js_function(modal, "dialogTitleFor")
    assert "pending.context" in title and "context.requirement" in title, (
        f"标题读服务端下发的这一步文案：{title}"
    )


def test_the_activation_face_rows_prefer_the_server_side_activation_names() -> None:
    """「选一条发动」那一面的行名读 `pending.activation_names`（zhujun 票 05 报障修复）。

    候选 id 不一定是武将面上的技能（标记自身效果 `*_mark`、破军归还 `*_return`），它们不在
    `view.skills` 里（服务端刻意不列标记载体）⇒ 服务端在同一份载荷里另发
    `activation_names`（与详情页 / 舞台题名**同一份**展示名）。前端只读这一份，优先级 =
    `activation_names` → `view.skills` → `skillActionName`（`action.skill_name` 那一档是旧
    遗留的快照字段）→ skill id 原文。
    """
    pending_js = _strip_js_comments((STATIC_DIR / "pending.js").read_text(encoding="utf-8"))
    render = _js_function(pending_js, "renderActivationFace")

    assert "pending.activation_names" in render, (
        f"行名必须优先读服务端下发的 activation_names：{render}"
    )
    assert "named.name" in render, render
    assert "named.description" in render, (
        f"行描述同样优先读它（缺省回落到 view.skills 的描述）：{render}"
    )
    # 回落链仍在（老载荷 / 合成载荷没有这个键时逐字节同前）。
    assert "skills.find(" in render, render
    assert "skillActionName(action)" in render, render


# ---------------------------------------------------------------------------
# 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01，Q13=A）
# ---------------------------------------------------------------------------


def test_the_unknown_zone_dialog_accepts_a_seatless_deck_group() -> None:
    """Q13=A：未知区域弹窗**多认一组「牌堆」槽**（无座位），既有四类面判据一字不变。

    【星魂】的五问让**目标**从「神姜维的手牌 ∪ 牌堆顶」里盲挑：手牌槽是
    `ref = {zone:"hand", seat:0}`、牌堆槽是 `ref = {zone:"deck", seat:null}`
    （牌面未知）。同一条 `unknown-zone` section 形状早就按 `(座位, 区域)` 分组
    （`options.js:unknownSlotGroups` 的 `seat ?? "?"` 键 + `zoneLabel` 的 `deck → 牌堆`），
    故只放宽**判据**一档：认 `zone === "deck" && seat == null`，渲染与点击链路一个字不改。

    三条机械判据：
    1. `isUnknownZoneStep` 里有这条分支，且分支条件是"牌堆 + 无座位"（不认别的无座位区）；
    2. `UNKNOWN_ZONE_NAMES` **仍是三区**——`spec.zones` 的白名单因此不扩宽，既有四类
       未知区域面（反间 / 反馈 / 拆 / 顺 / 寒冰剑 / 麒麟弓）的判据逐字节不变；
    3. 座位组与牌堆组并存：有座位的槽仍要求"全来自同一个别的座位"，只有牌堆槽全无座位
       时（持牌者无手牌）也认。
    """
    modal = _strip_js_comments((STATIC_DIR / "modal.js").read_text(encoding="utf-8"))

    assert 'isDeckSlotRef' in modal, "判据缺「牌堆 + 无座位」那一档（Q13=A 不成立）"
    deck_ref = _js_function(modal, "isDeckSlotRef")
    assert 'ref.zone === "deck"' in deck_ref, deck_ref
    assert "ref.seat === null" in deck_ref and "ref.seat === undefined" in deck_ref, (
        f"牌堆槽必须**没有座位**才算这一组：{deck_ref}"
    )

    names = re.search(r"const UNKNOWN_ZONE_NAMES = Object\.freeze\(\[(?P<items>[^\]]*)\]\)", modal)
    assert names is not None
    assert [item.strip().strip('"') for item in names.group("items").split(",") if item.strip()] == [
        "hand",
        "equip",
        "judge",
    ], "三区白名单不扩宽：`spec.zones` 的判据（四类既有面）逐字节不变"

    step = _js_function(modal, "isUnknownZoneStep")
    assert "isDeckSlotRef(ref)" in step, step
    assert "if (seat !== null) return seat !== actor;" in step, (
        f"有座位组时仍要求「同一个别的座位」：{step}"
    )
    assert "return deck > 0;" in step, "全是牌堆槽（持牌者无手牌）也要认"


def test_the_rank_sum_pick_face_reads_max_rank_sum_from_the_payload() -> None:
    """【称象】的点数和选牌面（框架票 00）：前端只读载荷形状，不认技能 id。

    - `isSuitPickStep` 认 `spec.max_rank_sum`（与 `max_per_suit` 同一个亮牌面）；
    - `suitSlotState` 在点数上限下把"加上它会超过"的槽位置灰（判据读 spec，不写死 13）；
    - 提示文案按上限种类分派（`suitCapKind`）。

    行为归 `ui_smoke.mjs` 的票 00-S1..S4；服务端候选收窄归
    `tests/test_hero_yijiang_2013.py::test_chengxiang_rejects_the_subsets_over_thirteen` 与
    `::test_pick_completions_grey_the_card_that_would_exceed_the_sum`。
    """
    reveal = _strip_js_comments((STATIC_DIR / "reveal.js").read_text(encoding="utf-8"))

    predicate = _js_function(reveal, "isSuitPickStep")
    assert "max_rank_sum" in predicate and "max_per_suit" in predicate, (
        f"判据要同时认两种上限（同一个面）：{predicate}"
    )

    slot_state = _js_function(reveal, "suitSlotState")
    assert "max_rank_sum" in slot_state, f"置灰读 spec.max_rank_sum：{slot_state}"
    assert "slotRank" in slot_state, f"点数从槽位牌面现算（不写死 13）：{slot_state}"

    rank_helper = _js_function(reveal, "slotRank")
    assert "card.rank" in rank_helper, rank_helper

    cap_kind = _js_function(reveal, "suitCapKind")
    assert "max_rank_sum" in cap_kind, cap_kind

    hint = _js_function(reveal, "suitPickHint")
    assert "suitCapKind(pending)" in hint, f"提示文案按上限种类分派：{hint}"


def test_the_rank_sum_pick_face_does_not_keep_a_result_overlay_after_submit() -> None:
    """【称象】提交后立刻随新视图清除（用户 2026-12-05 报障：窗口一直留到下一次询问）。

    2.5 秒结果态（`state.suitResult`）是【涉猎】**按花色取牌**面的本地演出；点数和面
    （`max_rank_sum`）没有那份"哪几张被拿走"的结果语义 ⇒ 只有 `max_per_suit` 才定格。
    """
    answer = _strip_js_comments((STATIC_DIR / "answer.js").read_text(encoding="utf-8"))

    assert "isSuitPickStep(pending) && (pending.spec || {}).max_per_suit" in answer, (
        "结果态只属于按花色取牌面（max_per_suit）；称象的点数和面不许留屏"
    )
    assert "state.suitResult = { ...suitSettle" in answer, (
        "断言读的是真正的定格语句（不是注释 / 失效分支）"
    )


# ---------------------------------------------------------------------------
# 2026-12-06 手牌堆叠（hand-stack 票 01）：密度律是运行时量、层级阶梯次序固定
# ---------------------------------------------------------------------------


def test_the_hand_stack_step_is_measured_at_runtime_not_a_card_count_breakpoint() -> None:
    """步长是**运行时量**：可用宽 = `#t-hand.clientWidth − padding`，卡宽取首张牌面的 rect。

    spec §6-2 的机械锚：8 张 → 120（不重叠）/ 20 张 → 连续压缩 / >39 张 → 下限 22 全靠
    **同一道公式**，不许写死"8 张起重叠"这类分界——日志键是固定 px、其余是 dsu，窄壳
    （<≈1215px）只放得下 7 张。行为读数归 `ui_smoke.mjs` 的 U-HS-01..03 / U1-02c12。
    """
    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))

    step = _js_function(table, "handStackStep")
    assert "Math.min(" in step and "Math.max(" in step and "MIN_STEP" in step, (
        f"步长律 = min(卡宽 + 缝, max(MIN_STEP, (可用宽 − 卡宽) / (张数 − 1)))：{step}"
    )
    assert "cardWidth" in step and "available" in step, step
    assert not re.search(r"\bcount\b\s*[<>=]=?\s*\d+", step), (
        "步长函数里不许出现按张数分界的比较（阈值必须是量出来的宽度）：" + step
    )

    measure = _js_function(table, "handStackMeasure")
    assert "clientWidth" in measure, f"可用宽读运行时量：{measure}"
    assert "getBoundingClientRect" in measure, f"卡宽取首张牌面的 rect：{measure}"
    assert "paddingLeft" in measure and "paddingRight" in measure, (
        f"可用宽 = clientWidth − padding（padding 也来自运行时）：{measure}"
    )

    apply_stack = _js_function(table, "applyHandStack")
    assert "handStackMeasure()" in apply_stack, apply_stack
    assert "handStackStep(" in apply_stack, apply_stack
    assert 'setAttribute("data-hand-step"' in apply_stack, (
        "烟测 / 实机共用的读数口 = `#t-hand[data-hand-step]`（dsu，1 位小数）"
    )

    # 步长公式里的两个常数是 `style.css` 参数表的**显示副本**（前端没有构建步骤）：卡宽跟着
    # `--card-w`、缝跟着旧 `.hand` 的 gap 走。改参数表时两处必须同批改，否则 px → dsu 的
    # 反解会把整条步长律算歪。
    card_w = re.search(r"--card-w:\s*(\d+)\s*;", _CSS_TEXT)
    assert card_w is not None, "style.css 的 `:root` 里找不到 --card-w"
    js_card_w = re.search(r"const HAND_CARD_W = (\d+);", table)
    assert js_card_w is not None and js_card_w.group(1) == card_w.group(1), (
        f"table.js:HAND_CARD_W 与 style.css:--card-w 漂移："
        f"{js_card_w.group(1) if js_card_w else '缺件'} / {card_w.group(1)}"
    )
    hand_gap = re.search(r"\.hand\s*\{[^}]*gap:\s*calc\((\d+) \* var\(--dsu\)\)", _CSS_TEXT)
    assert hand_gap is not None, "style.css 的 `.hand` 找不到 gap"
    js_gap = re.search(r"const HAND_GAP = (\d+);", table)
    assert js_gap is not None and js_gap.group(1) == hand_gap.group(1), (
        "table.js:HAND_GAP 与 style.css 的 `.hand` gap 漂移："
        f"{js_gap.group(1) if js_gap else '缺件'} / {hand_gap.group(1)}"
    )


def test_the_hand_stack_keeps_the_z_ladder_and_the_one_row_layout() -> None:
    """堆叠的落法与层级阶梯（spec §3.1 / Q2 / Q3 / Q12）。

    三条 z 选择器**存在且源码次序正确**：悬停与已选同特异度，靠"悬停在后"才赢得过已选；
    未选 1 < 已选 2 < 悬停 3 < 翻页键 6（控件优先）。相邻牌的外边距 = `(step − 114) × --dsu`，
    `gap` 归零 ⇒ `step = 120` 时与旧排版逐像素一致（8 张以内零变化）。
    """
    rules = _css_rules()
    ladder = ["#t-hand .card.face", "#t-hand .card.face.picked", "#t-hand .card.face:hover"]
    found = [
        (index, selector, body)
        for index, (selector, body) in enumerate(rules)
        if selector in ladder
    ]
    assert [selector for _index, selector, _body in found] == ladder, (
        "z 阶梯的三条规则缺失或次序不对（同特异度的悬停要排在已选之后）："
        f"{[selector for _index, selector, _body in found]}"
    )
    z_of: dict[str, int] = {}
    for _index, selector, body in found:
        match = re.search(r"z-index:\s*(\d+)", body)
        assert match is not None, f"{selector} 缺 z-index：{body}"
        z_of[selector] = int(match.group(1))
    assert (
        z_of["#t-hand .card.face"],
        z_of["#t-hand .card.face.picked"],
        z_of["#t-hand .card.face:hover"],
    ) == (1, 2, 3), f"层级阶梯 = 未选 1 / 已选 2 / 悬停 3：{z_of}"

    margin = next(
        (body for selector, body in rules if selector == "#t-hand .card.face + .card.face"),
        "",
    )
    assert "margin-left: calc((var(--hand-step, 120) - var(--card-w)) * var(--dsu))" in margin, (
        "相邻两张的外边距 = (step − 114) × dsu（step = 120 时与旧 gap: 6 逐像素一致）：" + margin
    )
    gap = next((body for selector, body in rules if selector == "#t-hand.is-overlap"), "")
    assert re.search(r"\bgap:\s*0\s*;", gap), f"堆叠落法要把 `.hand` 的 gap 归零：{gap}"

    nav = _css_rule(".hand-nav")
    assert re.search(r"bottom:\s*calc\(\(var\(--card-h\)", nav), (
        "翻页键的 bottom 仍读 --card-h（跟着卡高走，不写死）：" + nav
    )
    assert re.search(r"z-index:\s*6\s*;", nav), f"翻页键层级 6（控件优先）：{nav}"

    # 牌桌皮肤（battle-ui.css）覆盖 style.css 的 bottom 值，但同样是"卡高的一半 + 偏移"。
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    battle_nav = re.search(r"#table-shell \.hand-nav\s*\{(?P<body>[^}]*)\}", battle)
    assert battle_nav is not None, "battle-ui.css 里找不到 #table-shell .hand-nav"
    assert re.search(r"bottom:\s*calc\(\(var\(--card-h\)", battle_nav.group("body")), (
        "牌桌上的翻页键 bottom 同样读 --card-h：" + battle_nav.group("body")
    )


# ---------------------------------------------------------------------------
# 2026-12-07 额外手牌区（星甘宁票 02）：`#t-hand` 一字不改 / 标签同姿 / 弃牌询问不透传小字
# ---------------------------------------------------------------------------


def test_the_extra_hand_zone_keeps_hand_untouched() -> None:
    """（a）`#t-hand` 仍是 `.hand` 的**滚动容器**，`--hand-step` 的读写点没被搬走。

    本票把 `#t-hand` 套进 `.hand-row` > `.hand-main`、右侧加一个兄弟。硬约束是"手牌区
    一个字不改"——它只是可用宽变小了（步长读 `clientWidth` 自动跟上）。所以这里钉三件：

    - `index.html`：`#t-hand` 的标签 / 类名逐字未变，且它住在 `.hand-main` 里（翻页键
      跟着搬，否则右键会压到额外区上）；
    - `table.js`：`applyHandStack` 仍然操作 `$("t-hand")` 的 `--hand-step` 与
      `data-hand-step`；`handStackMeasure()` 仍是**手牌区**的度量（clientWidth − padding）；
    - 额外区**另有一个变量** `--extra-hand-step`（共用会让两块互相覆盖）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<div id="t-hand" class="cards hand"></div>' in html, (
        "`#t-hand` 的 id / 类必须一字不改（hand-stack 那批断言全靠它）"
    )
    row_at = html.index('<div class="hand-row">')
    main_at = html.index('<div class="hand-main">')
    hand_at = html.index('<div id="t-hand" class="cards hand"></div>')
    extra_at = html.index('id="t-hand-extra"')
    assert row_at < main_at < hand_at < extra_at, (
        "DOM 次序 = .hand-row > .hand-main > #t-hand，额外区是 .hand-main 的兄弟："
        f"row={row_at} main={main_at} hand={hand_at} extra={extra_at}"
    )
    for nav in ('id="t-hand-prev"', 'id="t-hand-next"'):
        assert html.index(nav) < extra_at, f"{nav} 要住在 .hand-main 里、额外区之前"

    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))
    apply_stack = _js_function(table, "applyHandStack")
    assert 'const hand = $("t-hand");' in apply_stack, (
        f"步长仍写在手牌区上（`#t-hand` 的读取口没被搬走）：{apply_stack}"
    )
    assert 'handStyleSet(hand, "--hand-step", step.toFixed(2))' in apply_stack
    assert 'setAttribute("data-hand-step"' in apply_stack
    assert "--extra-hand-step" not in apply_stack, (
        "额外区的步长不许写在手牌区（两个变量分开）"
    )
    measure = _js_function(table, "handStackMeasure")
    assert 'const hand = container || $("t-hand");' in measure, (
        f"度量缺省仍量手牌区（额外区才传容器）：{measure}"
    )

    extra_apply = _js_function(table, "applyExtraHandStack")
    assert 'handStyleSet(extra, "--extra-hand-step"' in extra_apply, (
        f"额外区用自己的变量：{extra_apply}"
    )
    assert '"--hand-step"' not in extra_apply, "额外区不许碰 --hand-step（会覆盖手牌区）"
    extra_margin = _css_rule("#t-hand-extra .extra-slot + .extra-slot")
    assert "var(--extra-hand-step, 120)" in extra_margin, (
        "额外区的相邻外边距读自己的变量、缺省 120：" + extra_margin
    )
    overlap = _css_rule("#t-hand-extra.is-overlap")
    assert re.search(r"\bgap:\s*0\s*;", overlap), f"额外区也要把 gap 归零：{overlap}"

    # 牌桌皮肤把 `.hand` 的负下边距撤成 0 ⇒ 额外区必须跟着撤（两块同一个底沿）。
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    battle_hand = re.search(r"#table-shell \.hand\s*\{(?P<body>[^}]*)\}", battle)
    assert battle_hand is not None and re.search(
        r"margin-bottom:\s*0", battle_hand.group("body")), "battle-ui 的 .hand 仍是 margin-bottom: 0"
    battle_extra = re.search(r"#table-shell #t-hand-extra\s*\{(?P<body>[^}]*)\}", battle)
    assert battle_extra is not None and re.search(
        r"margin-bottom:\s*0", battle_extra.group("body")), (
        "牌桌皮肤要给 #t-hand-extra 同一条 margin-bottom: 0（否则铃比手牌低 6dsu）"
    )


def test_the_extra_tag_does_not_add_a_second_chip_style() -> None:
    """（b）`.extra-tag` 与 `.hero-zone-tag` **同姿态**：chip 样式一份、定位只补「右上角」。

    落法 = 节点同时带两个类（`hero-zone-tag extra-tag`）：chip 的边框 / 底色 / 字号全部
    来自既有的 `.hero-zone-tag`，`.extra-tag` 只补"压牌面**右上角** + 不吃点击"两件事。这样
    "第二套 chip 样式"在源码里根本无从写起；改回裸 `.extra-tag` 就会红。

    **右上角**是用户 2026-12-07 窗口① 第 1 条（"现在挡住花色了"）：牌面左上角是花色 + 点数
    那枚玉牌（`.cmark`，`battle-ui.css` 钉在 `left: 4dsu` / `top: 2.5dsu`），标签压左上正好
    盖住它 ⇒ 只改定位（`left` → `right`，垂直沿用同一档），chip 样式一个字不动。

    机械锚选**CSS 规则断言**、不选 `getBoundingClientRect` 几何断言：烟测垫片
    （`tests/support/ui_smoke.mjs`）**不排版**——矩形来自 `RECT_TABLE` 里写死的夹具，
    `.extra-tag` 根本不在那张表里，在那里比较标签与玉牌的矩形只能拿编出来的数作证；
    而"标签只写 `right`、不写 `left`"+"玉牌钉在左上"这两条源码事实**就是**布局契约本身。
    """
    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))
    render = _js_function(table, "renderExtraHand")
    assert 'tag.className = "hero-zone-tag extra-tag"' in render, (
        "来源标签要复用既有的 `.hero-zone-tag` chip 样式（节点同时带两个类）：" + render
    )

    chip = _css_rule(".hero-zone-tag")
    assert re.search(r"border:\s*1px solid", chip), f"chip 的框来自 .hero-zone-tag：{chip}"
    assert re.search(r"background:", chip) and re.search(r"font-size:", chip), chip

    extra = _css_rule(".extra-tag")
    assert re.search(r"position:\s*absolute", extra), f"标签压牌面（定位）：{extra}"
    # 用户 2026-12-07 窗口① 第 1 条：挂**右上角**（左上是玉牌花色 / 点数）。
    assert re.search(r"right:\s*calc\(2 \* var\(--dsu\)\)", extra), (
        "标签要钉在牌面右上角（压左上会盖住花色 / 点数）：" + extra
    )
    assert re.search(r"top:\s*calc\(2 \* var\(--dsu\)\)", extra), (
        "垂直沿用同一档（只把 left 换成 right，不动上下）：" + extra
    )
    assert not re.search(r"(?<![\w-])left:", extra), (
        "左定位必须撤掉——它正是盖住左上玉牌的那一条：" + extra
    )
    assert re.search(r"pointer-events:\s*none", extra), f"标签不吃点击：{extra}"
    for forbidden in ("border:", "background:", "font-size:", "padding:", "border-radius:"):
        assert forbidden not in extra, (
            f".extra-tag 不许再写一套 chip 样式（{forbidden} 会与 .hero-zone-tag 打架）：{extra}"
        )

    # 交叉核（这条让"右上"不是随口一说）：花色 / 点数的玉牌**钉在左上角**，牌桌皮肤里
    # 明写 `left: 4dsu` / `top: 2.5dsu` / 宽 18dsu / 高 35dsu —— 标签只要回到左边就会命中它。
    battle = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    cmark = re.search(r"#table-shell \.card\.face \.cmark\s*\{(?P<body>[^}]*)\}", battle)
    assert cmark is not None, "battle-ui.css 里找不到左上玉牌 `#table-shell .card.face .cmark`"
    cmark_body = cmark.group("body")
    assert re.search(r"\bleft:\s*calc\(4 \* var\(--dsu\)\)", cmark_body), (
        "花色 / 点数玉牌仍钉在牌面左上角（标签因此不许回到左边）：" + cmark_body
    )
    assert re.search(r"\btop:\s*calc\(2\.5 \* var\(--dsu\)\)", cmark_body), (
        "玉牌上沿与标签同一行高（这正是「挡花色」的几何理由）：" + cmark_body
    )


def test_the_extra_hand_cards_do_not_inherit_the_discard_keep_note() -> None:
    """（c）额外区的 `cardChip` 传了 `inactive`，且 `note` 是**字面空串**（不透传 `face.note`）。

    铃**不在** `pending.pickable` 里（它根本不进弃牌询问）⇒ `cardFace` 的 DISCARD 分支会把
    它算成"自动留下"并回 `DISCARD_AUTO_KEEP_NOTE`，照直透传就会给铃挂一条只属于**手牌**的
    「不计入上限」小字（§8，用户 2026-12-07 口径）。回放期那一档与手牌同一行：第 8 个参数
    传 `Boolean(state.playback)` ⇒ `.inactive`（不画 `.dis`、不挂 `.is-pickable`）。
    """
    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))
    render = _js_function(table, "renderExtraHand")
    call = re.search(r"cardChip\((?P<args>.*?)\);", render, re.S)
    assert call is not None, f"额外区要调 cardChip：{render}"
    args = call.group("args")
    assert "face.note" not in args and "face.note" not in render, (
        "note 不许透传 face.note（弃牌询问会给铃挂上「不计入上限」小字）：" + args
    )
    assert re.search(r'"",\s*Boolean\(state\.playback\),?\s*$', args.strip()), (
        "第 8 个参数（inactive）传 Boolean(state.playback)，note 是字面空串：" + args
    )
    assert "DISCARD_AUTO_KEEP_NOTE" not in render, (
        "额外区不认那条理由串（它只属于手牌）"
    )


# ---------------------------------------------------------------------------
# 2026-12-07 弃牌保留模式（hand-stack 票 03）：唯一派生 / 选项位入口 / 常规置灰
# ---------------------------------------------------------------------------

_ANSWER_JS = STATIC_DIR / "answer.js"
_CARD_FACE_JS = STATIC_DIR / "card-face.js"
_INTERACTION_JS = STATIC_DIR / "interaction.js"


def _css_specificity(selector: str) -> tuple[int, int, int]:
    """选择器特异度（id, class/属性/伪类, 元素）——只够比较本文件里这几条简单选择器。"""
    ids = len(re.findall(r"#[\w-]+", selector))
    classes = len(re.findall(r"\.[\w-]+", selector)) + len(
        re.findall(r":[\w-]+(?:\([^)]*\))?", selector)
    )
    elements = len(
        re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", selector)
    )
    return ids, classes, elements


def test_the_discard_keep_plan_has_one_implementation_and_three_readers() -> None:
    """`discardPlan` 是两种模式的**唯一派生**，三个消费者 + 提交前置闸同读
    （spec §3.2 / §6-3，Q8 / Q9-1）。

    弃置模式 `discard = picks ∩ 可弃池`、`cap = count`；保留模式 `discard = 可弃池 − picks`、
    `cap = 可弃数 − count`（= 手牌上限）。若再长出第二份"留几张 / 送哪几条"的算术，
    置灰、封顶、提交三处就会各说一套——照 `preactivationSubmitAllowed` 的单实现先例钉住。
    验收修复（2026-12-07）：`submitAction` 的前置闸 `selectionError` 也是读取方（保留模式
    送补集时它若另数 `picks.length`，点「提交」会在发请求前被拦下）。
    """
    answer = _ANSWER_JS.read_text(encoding="utf-8")
    card_face = _CARD_FACE_JS.read_text(encoding="utf-8")
    interaction = _INTERACTION_JS.read_text(encoding="utf-8")
    options = _OPTIONS_JS.read_text(encoding="utf-8")
    core = _strip_js_comments(_CORE_JS.read_text(encoding="utf-8"))
    session = _SESSION_JS.read_text(encoding="utf-8")

    definitions = sum(
        path.read_text(encoding="utf-8").count("function discardPlan(")
        for path in STATIC_DIR.glob("*.js")
    )
    assert definitions == 1, "`discardPlan` 只能有**一个**实现（三个消费者同读这一份）"

    plan = _js_function_body(answer, "discardPlan")
    assert "discardPickable(pending)" in plan, (
        f"池只认票 02 的 `pending.pickable`（键缺席 = 没有保证）：{plan}"
    )
    # 两种模式的集合派生都在这一处：弃置 = 已选 ∩ 池；保留 = 池 − 已选。
    assert "clickedSet.has" in plan and "!clickedSet.has" in plan, (
        "两种模式都必须归到「最终要弃置的集合」：" + plan
    )
    # 封顶：弃置 = count；保留 = 可弃数 − count。
    assert "poolIds.length - count" in plan, f"保留模式的 cap = 可弃数 − count：{plan}"
    assert re.search(r"\bcap\b", plan) and "need:" in plan and "ok:" in plan, plan

    for source, name in (
        (card_face, "cardFace"),
        (interaction, "toggleDiscardPick"),
        (answer, "buildAction"),
        # 验收修复（2026-12-07）：`submitAction` 会**无条件**先问 `selectionError`。它若是
        # 另拿 `picks.length` 比 `action.cards.length`，保留模式（补集 8 / 已留 4）会在
        # 发请求前被判"要弃 8 张牌（已选 4）"——点「提交」毫无反应。它也读同一份派生。
        (options, "selectionError"),
    ):
        body = _js_function_body(source, name)
        assert body.count("discardPlan(") == 1, (
            f"{name} 必须读同一份派生（恰好一次 `discardPlan(`）：{name} 里出现 "
            f"{body.count('discardPlan(')} 次"
        )

    # 旧实现的两句（按 action.cards 长度另数一遍）不许长回来。
    verdict = _js_function_body(options, "selectionError")
    assert "plan.ok" in verdict, f"selectionError 的弃牌分支必须读 plan.ok：{verdict}"
    assert "chosen !== need" not in verdict and "const chosen = state.picks.length" not in verdict, (
        "不许再拿 picks.length 与 action.cards.length 另数一遍（保留模式送的是补集）："
        + verdict
    )

    # 状态：keepMode 住 core.js 的 state，resetSelection 里与 picks 同生共死。
    assert re.search(r"\bkeepMode:\s*false\b", core), "core.js 的 state 必须新增 `keepMode: false`"
    reset = _js_function_body(session, "resetSelection")
    assert re.search(r"state\.keepMode\s*=\s*false", reset), (
        "resetSelection 必须清掉 state.keepMode（换询问 / 提交成功 / 清空选择都复位）"
    )


def test_the_discard_keep_button_lives_in_the_options_slot_with_both_counts() -> None:
    """入口住在提示区选项位 `#t-options`（不是右端按钮堆），条件 = `0 < 留 < 弃`。

    `pending.pickable` 缺席 ⇒ **不出按钮**（fail-closed，行为与今天逐字一致）。
    两种文案的张数都取自同一份派生（`discardPlan(...).cap`），不另算。
    """
    pending = _PENDING_JS.read_text(encoding="utf-8")
    card_face = _CARD_FACE_JS.read_text(encoding="utf-8")
    render = _js_function_body(pending, "renderDiscard")

    assert 'const box = $("t-options")' in render, (
        "保留按钮必须挂在提示区的选项格 `#t-options`（与选项按钮同组）：" + render
    )
    assert "box.appendChild(button)" in render, render
    assert "prompt-actions" not in render, "保留按钮不是右端按钮堆（spec §2 Q9-3）"
    assert "proto-keep" in render, render
    assert "改为选要保留的牌（${keepers} 张）" in render, render
    assert "改为选要弃置的牌（${count} 张）" in render, render
    assert "state.keepMode = !state.keepMode" in render, (
        "点按钮 = 切换模式；切换模式必须清空已选（4 张「留下」不能原地变成 4 张「弃置」）"
    )
    assert re.search(r"state\.picks\s*=\s*\[\]", render), render
    assert "discardKeepCap(" in render, render

    offer = _js_function_body(card_face, "discardKeepCap")
    assert "discardPickable(pending) === null" in offer, (
        "`pending.pickable` 缺席 ⇒ 不提供保留模式（键的缺席是保证）：" + offer
    )
    assert re.search(r"cap\s*>\s*0\s*&&\s*cap\s*<\s*count", offer), (
        f"出现条件 = `0 < 留 < 弃`（spec §2 Q9-1）：{offer}"
    )
    assert "discardPlan(" in offer, "「留几张」也走同一份派生（不另算 pickable.length − count）"


def test_the_discard_keep_button_inverts_over_the_prompt_options_without_important() -> None:
    """反白必须压过 `#table-shell .promptbar .options > .opt`（提高特异度，不用 `!important`）。"""
    base_selector = "#table-shell .promptbar .options > .opt"
    battle_css = (STATIC_DIR / "battle-ui.css").read_text(encoding="utf-8")
    base_match = re.search(
        rf"{re.escape(base_selector)}\s*\{{(?P<body>[^}}]*)\}}", battle_css
    )
    assert base_match is not None, f"battle-ui.css 里找不到基础规则 {base_selector}"
    base = base_match.group("body")
    assert base

    matches = [
        (selector, body)
        for selector, body in _css_rules()
        if "proto-keep.is-on" in selector and ":hover" not in selector
    ]
    assert len(matches) == 1, f"保留模式的反白规则缺件或重复：{[s for s, _b in matches]}"
    selector, body = matches[0]
    assert "#table-shell" in selector and "#t-options" in selector, (
        f"反白选择器要同时锚定牌桌壳与选项格（才压得过 battle-ui 的基础档）：{selector}"
    )
    assert "!important" not in body, "不许用 !important 压样式"
    assert _css_specificity(selector) > _css_specificity(base_selector), (
        f"特异度不足：{selector} {_css_specificity(selector)} "
        f"vs {base_selector} {_css_specificity(base_selector)}"
    )
    hover = [s for s, _b in _css_rules() if "proto-keep.is-on:hover" in s]
    assert hover, "反白态也要有 hover 档（否则 hover 被基础档的 hover 规则整键改回浅色）"
    base_hover = "#table-shell .promptbar .options > .opt:hover:not(.dis)"
    assert _css_specificity(hover[0]) > _css_specificity(base_hover), hover[0]


def test_the_auto_kept_discard_cards_stay_plain_dis_with_a_bottom_note() -> None:
    """保留模式下"不计入上限、自动留下"的牌：**常规** `.dis` + 底部 9 号小字 + 悬停理由。

    spec §2 Q15：只画常规 `.dis`，不叠加第二套"自动留下"的表达（原型变体 A 的灰牌面 +
    说明条不搬）。用户 2026-12-07 验收口径：`.dis` 本身 = **改动前那档灰度**
    （`grayscale(.4) contrast(.92)`）、**不半透明**（由
    `test_selectable_cards_share_one_pickable_class_on_the_table_and_in_hand` 钉住）；
    这里钉的是额外那一行**不被压暗**的小字，以及 JS 侧不新增类 / 滤镜。
    小字只住 `style.css` 一条规则：绝对定位贴牌面底部（不盖左上花色点数与牌名）、9 号字、
    `pointer-events: none`；文案由 `interaction.js:cardChip` 按**唯一判据**（理由串）挂上。
    """
    card_face = _CARD_FACE_JS.read_text(encoding="utf-8")
    interaction = _INTERACTION_JS.read_text(encoding="utf-8")

    assert "DISCARD_AUTO_KEEP_NOTE" in card_face, "悬停理由要有唯一定义（不在两处各写一句）"
    face = _js_function_body(card_face, "cardFace")
    assert "const autoKept = keep && !allowed" in face, (
        "只有保留模式下池外的牌才挂理由（弃置模式仍是常规 `.dis`）：" + face
    )
    assert "note: autoKept ? DISCARD_AUTO_KEEP_NOTE : \"\"" in face, face
    chip = _js_function_body(interaction, "cardChip")
    assert "discard-auto-mark" in chip and "DISCARD_AUTO_KEEP_MARK" in chip, (
        "底部小字由 `cardChip` 按同一判据挂上：" + chip
    )
    assert "proto-auto" not in interaction and "grayscale" not in interaction, (
        "不要搬原型变体 A 的第二套表达（灰牌面 + 说明条）；`.dis` 本身是改动前那档灰度、"
        "不半透明，JS 不额外加类 / 滤镜：" + chip
    )

    rules = _css_rules()
    mark = [body for selector, body in rules if selector.endswith(".discard-auto-mark")]
    assert len(mark) == 1, f"`.discard-auto-mark` 只能有一条规则：{mark}"
    body = mark[0]
    assert "position: absolute" in body, body
    assert re.search(r"font-size:\s*calc\(9 \* var\(--dsu\)\)", body), f"9 号字：{body}"
    assert re.search(r"bottom:\s*calc\(22 \* var\(--dsu\)\)", body), (
        f"贴牌面底部（底行上方，不盖左上花色点数 / 牌名）：{body}"
    )
    assert "pointer-events: none" in body, body
    assert "opacity" not in body and "filter" not in body, (
        "小字这一条不参与 `.dis` 的置灰（牌面规则是改动前那档灰度、不半透明），"
        "本身也不该被压暗：" + body
    )


# ---------------------------------------------------------------------------
# script-batch-2 票 01：编辑面三块（轨道 / 模板三属性 / 房间两份奖惩）
# ---------------------------------------------------------------------------


def test_the_col_and_row_tracks_are_siblings_of_the_editor_grid() -> None:
    """Q21：列插入 / 删除在网格顶部同一水平线，行插入 / 删除在左侧同一垂直线。

    两只轨道是网格的**兄弟节点**（同一个 `.script-editor-board` grid 容器）：`scriptGraphRender`
    与 `scriptEditorWireGraph` 的命中数学因此一行都不用改（几何仍由 `scriptGraphLayout` 那一份算）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    board_start = html.index('id="script-editor-board"')
    graph_start = html.index('id="script-editor-graph"')
    board = html[board_start:html.index("</div>", html.index('id="script-editor-edges"'))]
    assert board_start < html.index('id="script-editor-col-track"') < graph_start, (
        "列轨道要在网格之前、同一个容器里"
    )
    assert board_start < html.index('id="script-editor-row-track"') < graph_start, (
        "行轨道同样在网格之前（左侧那一列）"
    )
    assert "script-editor-board" in board

    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    board_css = css[css.index(".script-editor-board {"):]
    board_css = board_css[:board_css.index("}")]
    assert "display: grid" in board_css, board_css
    assert "grid-template-columns: 40px minmax(0, 1fr)" in board_css, board_css
    assert "grid-template-rows: 40px auto" in board_css, board_css

    editor_js = _EDITOR_JS.read_text(encoding="utf-8")
    for needle in (
        "function scriptEditorRenderGridTracks(",
        "script-editor-col-insert-",
        "script-editor-col-delete-",
        "script-editor-row-insert-",
        "script-editor-row-delete-",
    ):
        assert needle in editor_js, f"轨道渲染口缺 {needle}"
    assert editor_js.count("scriptEditorRenderGridTracks(layer, result") == 1, (
        "轨道只在 `scriptEditorRenderLayerPage` 里铺一次（调用点读的就是同一个 layout）"
    )
    # 几何只读同一份 layout：不许在轨道里另算一套 cell 宽高（也不许再量一次 DOM）。
    track_fn = editor_js[editor_js.index("function scriptEditorRenderGridTracks("):]
    track_fn = track_fn[:track_fn.index("/** 网格长宽")]
    for needle in ("(layout || {}).left", "(layout || {}).top",
                   "(layout || {}).cellW", "(layout || {}).cellH"):
        assert needle in track_fn, f"轨道几何缺 {needle}"
    assert "getBoundingClientRect" not in track_fn, "轨道不许每帧量 DOM"


def test_the_grid_shift_is_a_frontend_transform_with_refusals() -> None:
    """行列插删 = 前端整份变换（一条既有 PUT），删非空行列在**客户端**就拒绝。"""
    editor_js = _EDITOR_JS.read_text(encoding="utf-8")
    shift = editor_js[editor_js.index("function scriptEditorGridShift("):]
    shift = shift[:shift.index("\nfunction ")]
    assert "default_scaling" in shift, "插删列要同步同层的 from_col"
    assert "还有 ${occupied.length} 个节点，请先挪走或删掉" in shift, shift
    assert "script-editor-layer" not in shift, "纯函数不碰 DOM"

    put = editor_js[editor_js.index("async function scriptEditorShiftGrid("):]
    put = put[:put.index("\nasync function ")]
    assert 'scriptEditorPath("layers", layer.id)' in put, put
    assert "expected_revision" in put, put
    # 拒绝路径：写提示、不发请求。
    assert "if (!plan.ok)" in put and "return null" in put, put


def test_the_grid_size_inputs_can_only_grow() -> None:
    """旧「改网格」两个数字框只能变大：调小等于绕过"删除非空行列被拒"（票面签认的第 1 条）。"""
    editor_js = _EDITOR_JS.read_text(encoding="utf-8")
    save = editor_js[editor_js.index("async function scriptEditorSaveGrid("):]
    save = save[:save.index("\nasync function ")]
    assert "Math.max(typedRows, Number(layer.grid.rows) || 1)" in save, save
    assert "Math.max(typedCols, Number(layer.grid.cols) || 1)" in save, save
    assert "删空行 / 空列请用网格顶部 / 左侧的轨道" in save, save


def test_the_template_form_has_the_three_enemy_attributes() -> None:
    """敌人模板三属性：势力（复用 `KINGDOM_LABELS`）、性别三档（"未知"= `null`）、护甲 0~5。"""
    editor_js = _EDITOR_JS.read_text(encoding="utf-8")
    for needle in (
        'script-editor-field-kingdom',
        'script-editor-field-gender',
        'script-editor-field-armor',
        'value: "male"',
        'value: "female"',
    ):
        assert needle in editor_js, f"模板表单缺 {needle}"
    assert "Object.keys(KINGDOM_LABELS)" in editor_js, "势力下拉要复用 lobby.js 的唯一一张表"
    for line in (
        'draft.kingdom = value("script-editor-field-kingdom") || null;',
        'draft.gender = value("script-editor-field-gender") || null;',
        'draft.armor = Math.max(0, Math.round(number("script-editor-field-armor"',
    ):
        assert line in editor_js, f"模板收集口缺 {line}"


def test_the_room_form_carries_completion_and_failure_rewards() -> None:
    """房间两份奖惩（ADR-042）：同一套效果编辑器铺两列；非战斗房的失败时整段置灰。"""
    editor_js = _EDITOR_JS.read_text(encoding="utf-8")
    assert "function scriptEditorFillRoomEffects(" in editor_js
    fill = editor_js[editor_js.index("function scriptEditorFillRoomEffects("):]
    fill = fill[:fill.index("\n}")]
    assert 'scriptEditorRoomEffectsHost("on_clear"' in fill, fill
    assert 'scriptEditorRoomEffectsHost("on_fail"' in fill, fill
    assert "scriptEditorDisableTree(fail)" in fill, fill
    assert 'draft.kind === "story" || draft.kind === "elite"' in fill, fill
    # 收集口：两组都从**同一个** `scriptEditorCollectEffects` 读回（同一份宿主构造函数）。
    assert editor_js.count(
        'draft.on_clear = scriptEditorCollectEffects('
    ) == 1, "房间完成时奖惩要走同一个效果收集口"
    assert editor_js.count(
        'draft.on_fail = scriptEditorCollectEffects('
    ) == 1, "房间失败时奖惩要走同一个效果收集口"
    assert editor_js.count('scriptEditorRoomEffectsHost("on_') == 4, (
        "两组宿主各被表单与收集口用一次（不许只剩摆设）"
    )
    # 房间表单里挂上这两组（不是只在 JS 里定义）。
    room_form = editor_js[editor_js.index("function scriptEditorFillRoomForm("):]
    room_form = room_form[:room_form.index("\nfunction ")]
    assert "scriptEditorFillRoomEffects(body, draft, path)" in room_form, room_form


# ---------------------------------------------------------------------------
# mo-caozhi 票 01 / FW02 / F1：私有瞬时提示（`notices.js` 与 `#t-notice` 锚点）
# ---------------------------------------------------------------------------

_NOTICES_PROBE = r"""
"use strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = readFileSync("tools/sgs_web/static/notices.js", "utf8");

/* 最小 DOM / 计时器垫片：`notices.js` 只碰 `$`（core.js）、`window.setTimeout` /
 * `window.clearTimeout` 与节点的 `textContent` / `classList`。计时器**只登记**，
 * 由探针显式推进（与本仓 `ui_smoke.mjs` 同一条"不读真实时钟"的口径）。 */
const classes = new Set();
const node = {
  textContent: "",
  classList: {
    add: (...names) => names.forEach((name) => classes.add(name)),
    remove: (...names) => names.forEach((name) => classes.delete(name)),
    contains: (name) => classes.has(name),
  },
};
const pending = new Map();
let nextId = 1;
const context = vm.createContext({
  $: (id) => (id === "t-notice" ? node : null),
  window: {
    setTimeout: (fn, ms) => {
      const id = nextId;
      nextId += 1;
      pending.set(id, { fn, ms });
      return id;
    },
    clearTimeout: (id) => { pending.delete(id); },
  },
});
context.globalThis = context;
vm.runInContext(source, context);

const runLast = () => {
  const ids = Array.from(pending.keys());
  if (!ids.length) return 0;
  const id = ids[ids.length - 1];
  const { fn, ms } = pending.get(id);
  pending.delete(id);
  fn();
  return ms;
};

const out = {
  text: node.textContent,
  strictSource: source.trimStart().startsWith('"use strict";'),
};
/* ① 第一条：显示、文案是 F1、进 `.show`、排一次 2 秒。 */
out.firstShown = context.applyNotices([
  { seq: 3, notice_id: 1, seat: 0, wanted: 1, taken: 0, zones: ["deck", "discard"] },
]);
out.firstText = node.textContent;
out.firstShow = classes.has("show");
out.holdMs = runLast();
/* ③ 停留结束后渐淡（`.fade`），渐淡时长与 CSS 过渡同值；再走完就清空。 */
out.faded = classes.has("fade") && !classes.has("show");
/* ② 同一个 `notice_id` 再来一条：去重、不重排计时器（去重不闪两次）。 */
out.duplicateShown = context.applyNotices([
  { seq: 3, notice_id: 1, seat: 0, wanted: 1, taken: 0, zones: ["deck"] },
]);
out.timersAfterDuplicate = pending.size;
out.fadeMs = runLast();
out.clearedText = node.textContent;
out.clearedClass = classes.has("fade");
/* ④ 新号照常显示；`resetNotices`（换会话）把去重表清掉 ⇒ 旧号也能再显示。 */
out.secondShown = context.applyNotices([
  { seq: 9, notice_id: 2, seat: 0, wanted: 2, taken: 1, zones: ["deck"] },
]);
context.resetNotices();
out.resetText = node.textContent;
out.resetCleared = !classes.has("show") && !classes.has("fade");
out.replayShown = context.applyNotices([{ seq: 9, notice_id: 2, seat: 0, wanted: 2, taken: 1 }]);
console.log(JSON.stringify(out));
"""


def _notices_probe() -> dict:
    """跑真 `notices.js`（node vm + 最小垫片），拿回实测读数。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "notices_probe.mjs"
        probe.write_text(_NOTICES_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"私有提示探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_private_notice_is_a_line_above_the_promptbar() -> None:
    """锚点 = `#t-promptbar` **上方**的一行红字；避开 `#t-choice`（那是"当前选择"读数）。

    节点是常驻静态节点（`index.html`）：`notices.js` 只改文案与两个类，不新建 / 不搬家。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    notice_at = html.index('id="t-notice"')
    promptbar_at = html.index('id="t-promptbar"')
    assert notice_at < promptbar_at, "`#t-notice` 必须在 `#t-promptbar` **之前**（视觉上在其上方）"
    assert "class=\"prompt-notice\"" in html[notice_at:promptbar_at], "节点要带 `.prompt-notice`"
    assert 'role="status"' in html[notice_at:promptbar_at], "瞬时反馈是状态提示（读屏友好）"
    assert 'aria-live="polite"' in html[notice_at:promptbar_at], "不打断当前朗读"
    choice_at = html.index('id="t-choice"')
    assert not promptbar_at < notice_at < choice_at, "不许把提示塞进 `#t-choice`"


def test_the_notice_script_is_listed_before_its_caller() -> None:
    """`notices.js` 在清单里、且排在 `session.js` **之前**（只被它调用）。"""
    srcs = _script_srcs()
    assert "notices.js" in srcs, f"index.html 必须加载 notices.js：{srcs}"
    assert srcs.index("notices.js") < srcs.index("session.js"), (
        "notices.js 是 session.js 的直接依赖，必须更早加载"
    )
    assert (STATIC_DIR / "notices.js").is_file()


def test_apply_view_feeds_the_private_notices() -> None:
    """`session.js:applyView` 把载荷里的 `notices` 喂给提示层，换会话时重置去重表。"""
    source = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    apply_view = _js_function(source, "applyView")
    assert "applyNotices(body.notices || [])" in apply_view, (
        "applyView 必须把 `view.notices` 交给提示层（服务端已经按查看者过滤）"
    )
    assert "resetNotices()" in apply_view, "换会话（新局 / 读档 / 回放另一局）要清去重表"


def test_the_notice_never_blocks_a_submission_or_enters_the_log() -> None:
    """不阻塞提交、不进事件流：模块里没有提交 / 请求 / 日志入口。"""
    source = (STATIC_DIR / "notices.js").read_text(encoding="utf-8")
    body = _strip_js_comments(source)
    for forbidden in ("submitAction", "fetch(", "pendingSubmits", "logEntry", "appendLog"):
        assert forbidden not in body, f"私有提示不许走 `{forbidden}`（它只是一行字）"


def test_the_notice_shows_once_and_fades_after_two_seconds() -> None:
    """行为读数（真 `notices.js`）：去重 / 文案 / 2 秒渐淡 / 换会话重置。"""
    shown = _notices_probe()
    assert shown["strictSource"] is True
    assert shown["firstShown"] == 1, f"第一条必须显示：{shown}"
    assert shown["firstText"] == "区域中指定牌不足，获取失败", "F1 文案逐字"
    assert shown["firstShow"] is True
    assert shown["holdMs"] == 2000, "停留 2 秒后才渐淡（票面 F1）"
    assert shown["duplicateShown"] == 0, "同一个 notice_id 不许闪两次"
    assert shown["timersAfterDuplicate"] == 1, "去重的那条不许重排计时器"
    assert shown["fadeMs"] == 350, "渐淡时长与 style.css 的过渡同值"
    assert shown["faded"] is True, "2 秒后进 `.fade`（红字渐淡）"
    assert shown["clearedText"] == "", "渐淡结束后清空"
    assert shown["clearedClass"] is False, "清空后不留 `.fade`"
    assert shown["secondShown"] == 1, "新号照常显示"
    assert shown["resetText"] == "" and shown["resetCleared"] is True, "换会话要收掉在挂的字"
    assert shown["replayShown"] == 1, "重置之后同一个号能再显示（新引擎重新发号）"



# ---------------------------------------------------------------------------
# mo-caozhi 票 01（2026-12-13 窗口报障）：愁醴的分类标签 + 【维清】的点牌选记录
# ---------------------------------------------------------------------------


def test_chouli_is_drawn_as_a_basic_card() -> None:
    """窗口报障①：愁醴是**基本牌**（`standard.json` 的 category = basic），牌面不许画成锦囊。

    分类只用于显示（`card-view.js:cardCategory`）：装备读槽位、基本 / 延时锦囊读**展示清单**、
    其余一律兜底成锦囊。前一轮漏登记 `chouli` ⇒ 掉进兜底，牌面右上角印「锦」。
    """
    source = (STATIC_DIR / "card-view.js").read_text(encoding="utf-8")
    body = _strip_js_comments(source)
    block = re.search(r"const CARD_BASIC_TYPES = new Set\(\[(.*?)\]\);", body, re.S)
    assert block is not None, "CARD_BASIC_TYPES 的声明形状变了"
    assert '"chouli"' in block.group(1), "愁醴必须进基本牌展示清单（否则牌面画成锦囊牌）"
    assert "CARD_DELAYED_TYPES" in body, "延时锦囊那一档保持不变"


def test_the_card_category_sets_match_the_content_pack() -> None:
    """窗口报障①的通用护栏：`card-view.js` 的两张分类清单必须与内容包的 `category` 逐类相等。

    牌面「基本 / 锦囊 / 延时锦囊 / 装备」的分类**只用于显示**，但它的真源是
    `standard.json` 的 `category` / `delayed`；`card-view.js` 抄了一份封闭集，漏一个牌型就
    掉进"其余一律锦囊"的兜底（【愁醴】就是这么被画成锦囊牌的）。这条把两份**逐类**对齐：
    新牌型只要进了内容包，这里就会红，直到它在清单里露面。
    """
    from sgs.data import load_content_pack

    pack = load_content_pack(deck_profile="standard_ex_160")
    basic = {
        card_type.id
        for card_type in pack.card_types
        if str(getattr(card_type.category, "value", card_type.category)) == "basic"
    }
    delayed = {card_type.id for card_type in pack.card_types if card_type.delayed}
    source = (STATIC_DIR / "card-view.js").read_text(encoding="utf-8")
    body = _strip_js_comments(source)

    def listed(name: str) -> set[str]:
        block = re.search(rf"const {name} = new Set\(\[(.*?)\]\);", body, re.S)
        assert block is not None, f"{name} 的声明形状变了"
        return set(re.findall(r'"([a-z0-9_]+)"', block.group(1)))

    drawn_basic = listed("CARD_BASIC_TYPES")
    drawn_delayed = listed("CARD_DELAYED_TYPES")
    assert drawn_basic == basic, (
        "基本牌展示清单与内容包不一致："
        f"清单多 {sorted(drawn_basic - basic)}；缺 {sorted(basic - drawn_basic)}"
    )
    assert drawn_delayed == delayed, (
        "延时锦囊展示清单与内容包不一致："
        f"清单多 {sorted(drawn_delayed - delayed)}；缺 {sorted(delayed - drawn_delayed)}"
    )


_PENDING_OPTION_CARD_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 【维清】② 选记录：`option_cards` 那一档（每个选项绑一张牌）**只有一条记录时**
 * 不能掉进「单选项确认」。探针跑真 `options.js`（optionCardChoices / selectionCap）+
 * 真 `pending.js`（renderKind / isSingleOptionalOption）。
 *
 * `renderKind` 路上的外部谓词按形状给桩：这一问是 `SELECT_OPTION`，那几个
 * `SELECT_CARDS` / 座位 / 激活面判据不会命中；`isChoiceStep` 的桩值 = "没有
 * option_labels、选项 1 条"（真函数由 modal.js 提供，读数见 `hasServerOptionLabels`）。
 */
const context = vm.createContext({
  console,
  state: { view: null, preactivation: null, selectedOption: null },
});
context.globalThis = context;
context.isOwnHandSinglePick = () => false;
context.isOwnZonePick = () => false;
context.isPublicZonePick = () => false;
context.isSeatMultiStep = () => false;
context.isActivationFace = () => false;
context.isPassivePreativation = () => false;
context.isChoiceStep = () => false;
context.preactivationManifest = () => null;
for (const name of ["options.js", "pending.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}

const choice = "3号位 · ♠Q【杀】";
const withCards = {
  kind: "SELECT_OPTION",
  actor: 0,
  seq: 1,
  options: [choice],
  revealed: [{ card_id: 7, type: "slash", name: "杀", suit: "spade", rank: 12 }],
  option_cards: { [choice]: 7 },
  legal_actions: [
    { kind: "SelectOption", choice, answers_seq: 0 },
    { kind: "Pass", answers_seq: 1 },
  ],
};
/* 反证：同样的"1 个选项 + Pass"但没有 option_cards ⇒ 仍是「单选项确认」那一档。 */
const plain = {
  kind: "SELECT_OPTION",
  actor: 0,
  seq: 2,
  options: ["确认"],
  revealed: [],
  legal_actions: [
    { kind: "SelectOption", choice: "确认", answers_seq: 0 },
    { kind: "Pass", answers_seq: 1 },
  ],
};
const read = (payload) => {
  context.__pending = payload;
  return vm.runInContext(
    `({ kind: renderKind(__pending, __pending.legal_actions),
        single: isSingleOptionalOption(__pending),
        cards: optionCardChoices(__pending) ? optionCardChoices(__pending).length : 0 })`,
    context,
  );
};
process.stdout.write(JSON.stringify({ withCards: read(withCards), plain: read(plain) }));
"""


def _pending_option_card_probe() -> dict:
    """跑真 `options.js` + `pending.js`：一条记录的 `option_cards` 询问落到哪条渲染路径。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "pending_option_card_probe.mjs"
        probe.write_text(_PENDING_OPTION_CARD_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"pending 选项探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_a_single_record_option_step_still_takes_the_card_face_route() -> None:
    """用户报障①：**只有 1 张【维清】记录时弹窗里没有牌**。

    `isSingleOptionalOption` 的判据是「恰 1 个 `SelectOption` + 一条 `Pass`」，它对
    `option_cards` 那一档同样成立；`renderKind` 若先走 `option-confirm`，`renderPending`
    只会设选中态（不画牌、不画选项按钮）⇒ 弹窗正文空。修法是让"选项绑着牌"这一档
    先认领成 `options`（`renderOptionButtons` 再去画可点卡面）。

    反证：没有 `option_cards` 的「1 个选项 + Pass」（洛神 / 涯角那一类）仍是
    `option-confirm`，行为一字不变。
    """
    shown = _pending_option_card_probe()
    assert shown["withCards"]["cards"] == 1, f"前提：这一问确实绑着一张牌：{shown}"
    assert shown["withCards"]["single"] is True, (
        f"前提：它同时命中「单选项 + Pass」的形状：{shown}"
    )
    assert shown["withCards"]["kind"] == "options", (
        "只有 1 张记录时也必须走 options（画牌面），不能落进 option-confirm："
        f"{shown['withCards']}"
    )
    assert shown["plain"]["kind"] == "option-confirm", (
        f"没有 option_cards 的单选项确认不受影响：{shown['plain']}"
    )


_OPTION_CARD_RENDER_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 【维清】② 的「取哪一条记录」画成**可点卡面**（用户报障：现在是文字选项）。
 * 跑真 `core.js` + `card-view.js` + `options.js`，DOM 垫片与 `_STAGE_CARD_PROBE` 同一套
 * （只多存一份事件监听，用来点牌）；`submitAction` / `cancelAction` 等外部入口给读数桩。
 */
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    style: {},
    attrs: {},
    children: [],
    listeners: [],
    classList: {
      add(...names) {
        for (const name of names) {
          if (!el.classList.contains(name)) el.className = `${el.className} ${name}`.trim();
        }
      },
      remove(...names) {
        el.className = el.className.split(/\s+/)
          .filter((name) => name && !names.includes(name)).join(" ");
      },
      contains(name) { return String(el.className || "").split(/\s+/).includes(name); },
      toggle(name, on) {
        if (on) el.classList.add(name);
        else el.classList.remove(name);
      },
    },
    appendChild(child) { el.children.push(child); child.parentNode = el; return child; },
    removeChild(child) { el.children = el.children.filter((item) => item !== child); },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute(name) { return el.attrs[name]; },
    removeAttribute(name) { delete el.attrs[name]; },
    addEventListener(type, handler) { el.listeners.push({ type, handler }); },
    removeEventListener() {},
  };
  return el;
}

const nodes = {
  "t-options": makeEl("div"),
  "t-target-hint": makeEl("div"),
  "btn-cancel": makeEl("button"),
};
const context = vm.createContext({
  console,
  document: {
    getElementById: (id) => nodes[id] || null,
    createElement: makeEl,
    documentElement: { setAttribute() {} },
  },
  location: { search: "" },
});
context.globalThis = context;
context.window = context;
context.__probe = { submitted: null };
vm.runInContext(`
  globalThis.isRightAction = (action) => !!action
    && (action.kind === "Pass" || action.kind === "EndPhase");
  globalThis.cancelAction = () => null;
  globalThis.hasPassAction = (pending) => ((pending && pending.legal_actions) || [])
    .some((action) => action.kind === "Pass");
  globalThis.selectionSnapshot = () => null;
  globalThis.submitAction = async () => { globalThis.__probe.submitted = state.selectedOption; };
  globalThis.renderPending = () => {};
  globalThis.DIALOG_KINDS = { choice: "choice", unknown: "unknown" };
  globalThis.stepDialogKind = () => "choice";
`, context);
for (const name of ["core.js", "card-view.js", "options.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}
vm.runInContext('state.sessionId = "probe"; state.playback = null;', context);

const card = (id, type, name, suit, rank) => ({
  card_id: id, type, name, display_name: name, kind: "normal",
  suit, rank, color: "black", attribute: "普通", description: `【${name}】`,
});
const slashChoice = "3号位 · ♠Q【杀】";
const dismantleChoice = "1号位 · ♣3【过河拆桥】";
const slash = card(7, "slash", "杀", "spade", 12);
const dismantle = card(8, "dismantlement", "过河拆桥", "club", 3);
const twoCards = {
  kind: "SELECT_OPTION",
  actor: 0,
  seq: 1,
  options: [slashChoice, dismantleChoice],
  revealed: [slash, dismantle],
  option_cards: { [slashChoice]: 7, [dismantleChoice]: 8 },
  legal_actions: [
    { kind: "SelectOption", choice: slashChoice, answers_seq: 0 },
    { kind: "SelectOption", choice: dismantleChoice, answers_seq: 1 },
    { kind: "Pass", answers_seq: 2 },
  ],
};
const oneCard = {
  kind: "SELECT_OPTION",
  actor: 0,
  seq: 2,
  options: [slashChoice],
  revealed: [slash],
  option_cards: { [slashChoice]: 7 },
  legal_actions: [
    { kind: "SelectOption", choice: slashChoice, answers_seq: 0 },
    { kind: "Pass", answers_seq: 1 },
  ],
};
const cardRows = (box) => box.children.filter((node) => node.classList.contains("option-cards"));
const describe = (pending) => {
  context.__pending = pending;
  nodes["t-options"].children = [];
  nodes["t-target-hint"].children = [];
  vm.runInContext("renderOptionButtons(__pending)", context);
  const cards = cardRows(nodes["t-options"]).flatMap((row) => row.children);
  return {
    rowCount: cardRows(nodes["t-options"]).length,
    cards: cards.map((node) => ({
      option: node.getAttribute("data-option"),
      cardId: node.getAttribute("data-card-id"),
      optionCard: node.classList.contains("option-card"),
    })),
    optionButtons: nodes["t-options"].children
      .filter((node) => node.classList.contains("opt")).length,
    hint: nodes["t-target-hint"].textContent,
  };
};
const many = describe(twoCards);
const single = describe(oneCard);
/* 没有 `Pass` 的同一档：提示仍要写「这一步不能放弃」（文案必须跟着候选走）。 */
const noPass = describe({
  ...oneCard,
  seq: 3,
  legal_actions: [{ kind: "SelectOption", choice: slashChoice, answers_seq: 0 }],
});
/* 点第二张卡 = 提交第二个 `SelectOption`（选项 id ≠ 下标，故按候选里那条的下标读）。 */
context.__pending = twoCards;
nodes["t-options"].children = [];
vm.runInContext("renderOptionButtons(__pending)", context);
const row = cardRows(nodes["t-options"])[0];
const clickable = row ? row.children[1] : null;
if (clickable) {
  const click = clickable.listeners.find((entry) => entry.type === "click");
  click.handler({ stopPropagation() {} });
  await new Promise((resolve) => setTimeout(resolve, 0));
}
process.stdout.write(JSON.stringify({
  many,
  single,
  noPass,
  clicked: context.__probe.submitted,
  clickedOption: clickable ? clickable.getAttribute("data-option") : null,
}));
"""


def _option_card_render_probe() -> dict:
    """跑真 `core.js` + `card-view.js` + `options.js`：`option_cards` 档画成什么、点牌提交什么。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "option_card_render_probe.mjs"
        probe.write_text(_OPTION_CARD_RENDER_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"选项卡面探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_record_choice_draws_clickable_card_faces() -> None:
    """用户报障②：【维清】② 的记录选择要**直接点卡牌**（像七星那样），不是文字选项。

    行为读数（真 `renderOptionButtons` 打出的节点树）：

    - `option_cards` 这一档在一个 `.option-cards` 行里画**卡面按钮**（`cardFaceNode`，
      `option-card` 类、`data-option` = 选项 id、`data-card-id` = 实体牌）；
    - **不铺**文字选项按钮（`.opt` 个数为 0）——这条正是报障里"现在是选项"；
    - 1 张记录也画出那 1 张卡（报障①的弹窗空，在渲染侧再钉一遍）；
    - 点第二张卡 = 提交第二个 `SelectOption`（选项 id 不是下标，读数按候选下标核）。
    """
    shown = _option_card_render_probe()
    assert shown["many"]["rowCount"] == 1, f"两卡：要有一条卡面行：{shown['many']}"
    assert shown["many"]["optionButtons"] == 0, (
        f"`option_cards` 档不再铺文字选项按钮：{shown['many']}"
    )
    assert [entry["option"] for entry in shown["many"]["cards"]] == [
        "3号位 · ♠Q【杀】", "1号位 · ♣3【过河拆桥】",
    ], f"两张卡要按候选原序画出、各绑自己的选项 id：{shown['many']}"
    assert [entry["cardId"] for entry in shown["many"]["cards"]] == ["7", "8"]
    assert all(entry["optionCard"] for entry in shown["many"]["cards"]), (
        f"每张都是可点卡面（option-card）：{shown['many']}"
    )
    assert shown["single"]["rowCount"] == 1, f"单卡：同样要画出卡面行：{shown['single']}"
    assert shown["single"]["optionButtons"] == 0, (
        f"单卡也不能退回文字选项按钮：{shown['single']}"
    )
    assert shown["single"]["cards"] == [
        {"option": "3号位 · ♠Q【杀】", "cardId": "7", "optionCard": True},
    ], f"只有 1 张记录时那张牌必须真的画出来：{shown['single']}"
    assert shown["clicked"] == 1, (
        f"点第二张卡要提交第二个候选（下标 1）：{shown['clicked']}"
    )
    assert shown["clickedOption"] == "1号位 · ♣3【过河拆桥】"


def test_the_card_choice_hint_matches_its_pass_button() -> None:
    """顺手修：卡面档的提示文案要和右端「放弃」用**同一判据**。

    `option_cards` 这一档落在选择型弹窗上：右端「放弃」由 `modal.js:dialogDisablesPass`
    看候选里有没有 `Pass`。提示却读 `cancelAction(pending)`——它对弹窗表面恒返回
    `null` ⇒ 明明有「放弃」按钮，提示仍写"这一步不能放弃"（用户本轮确认一并修）。
    现在读 `hasPassAction(pending)`：有 `Pass` 写「也可以点右端「放弃」」，没有才写
    "不能放弃"。
    """
    shown = _option_card_render_probe()
    assert "也可以点右端「放弃」" in shown["many"]["hint"], (
        f"两张记录 + Pass ⇒ 提示要允许放弃：{shown['many']['hint']!r}"
    )
    assert "也可以点右端「放弃」" in shown["single"]["hint"], (
        f"单张记录 + Pass ⇒ 同样允许放弃：{shown['single']['hint']!r}"
    )
    assert shown["noPass"]["hint"] == "点一张牌即提交；这一步不能放弃。", (
        f"没有 Pass ⇒ 才说不能放弃：{shown['noPass']['hint']!r}"
    )


_MODAL_STEP_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 位置窗口兜底判据的**行为**读数：跑真 `candidates.js` + 真 `modal.js`。
 * `stepDialogKind` 路上会碰到别的文件的谓词（亮牌 / 花色 / 选项），这一次的形状用不到，
 * 给同样形状的桩；`ownZoneSlotsVisible` / `publicZoneSlotsVisible` 用真实现（不另抄）。 */
const context = vm.createContext({
  console,
  state: { view: null, preactivation: null, ownPickPreview: {} },
});
context.globalThis = context;
context.isProvide = (pending) => Boolean(pending && pending.provide_type);
context.optionCardChoices = () => null;
context.isSingleOptionalOption = () => false;
context.isSuitPickStep = () => false;
context.isHarvestActive = () => false;
context.isAvatarAppearanceStep = () => false;
for (const name of ["candidates.js", "modal.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}
const base = {
  kind: "SELECT_CARDS", actor: 0, dialog: null, revealed: null, harvest: null,
  provide_type: null, arrange: null, spec: { total: [1, 1], seats: [] },
};
const payloads = {
  hiddenOwnHand: {
    ...base,
    slots: [{ ref: { seat: 0, zone: "hand" }, card: null }],
    spec: { ...base.spec, zones: ["hand"] },
  },
  visibleOwnHand: {
    ...base,
    slots: [{ ref: { seat: 0, zone: "hand" }, card: { card_id: 1, name: "桃" } }],
    spec: { ...base.spec, zones: ["hand"] },
  },
  visibleOtherEquip: {
    ...base,
    slots: [{ ref: { seat: 1, zone: "equip" }, card: { card_id: 2, name: "赤兔" } }],
    spec: { ...base.spec, zones: ["equip"], seats: [1] },
  },
  hiddenOtherHand: {
    ...base,
    slots: [{ ref: { seat: 1, zone: "hand" }, card: null }],
    spec: { ...base.spec, zones: ["hand"] },
  },
};
const out = {};
for (const [name, pending] of Object.entries(payloads)) {
  context.__pending = pending;
  out[name] = vm.runInContext(
    `({
       dialog: stepDialogKind(__pending),
       own: isOwnZonePick(__pending),
       pub: isPublicZonePick(__pending),
     })`,
    context,
  );
}
process.stdout.write(JSON.stringify(out));
"""


def _modal_step_probe() -> dict:
    """跑真 `candidates.js` + `modal.js`：四种 `SELECT_CARDS` 形状落到哪条渲染路径。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "modal_step_probe.mjs"
        probe.write_text(_MODAL_STEP_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"modal 探测失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_a_card_face_that_cannot_be_picked_on_the_table_opens_the_position_window() -> None:
    """用户 2026-12-19：**提示区不再铺卡牌选项**——不能直选的选择面开位置窗口。

    四档形状一次钉住（判据只读载荷形状，不认技能 id）：
    - 自己手牌 / 装备区**可见** ⇒ `own-zone-pick`（牌桌直选，`dialog` 为 null）；
    - 跨座位公开区可见 ⇒ `public-zone-pick`（牌桌直选）；
    - 其余（例如自己的手牌槽是隐藏槽的旧形状、别人的隐藏手牌）⇒ `unknown` 位置窗口。
    """
    shown = _modal_step_probe()
    assert shown["visibleOwnHand"] == {"dialog": None, "own": True, "pub": False}, (
        f"自己区域的可见槽仍走牌桌直选：{shown['visibleOwnHand']}"
    )
    assert shown["visibleOtherEquip"] == {"dialog": None, "own": False, "pub": True}, (
        f"跨座位公开区仍走牌桌直选：{shown['visibleOtherEquip']}"
    )
    assert shown["hiddenOwnHand"] == {"dialog": "unknown", "own": False, "pub": False}, (
        f"不能直选的隐藏槽开位置窗口（不再落提示区选项）：{shown['hiddenOwnHand']}"
    )
    assert shown["hiddenOtherHand"] == {"dialog": "unknown", "own": False, "pub": False}, (
        f"别人的隐藏手牌同样是位置窗口：{shown['hiddenOtherHand']}"
    )

    # 提示区的卡牌选项块（白框 + 牌名 / 问号）整段删除。
    options = _strip_js_comments((STATIC_DIR / "options.js").read_text(encoding="utf-8"))
    assert "隐藏区域的槽位只有位置" not in options, "提示区不再画「隐藏区域只有位置」的卡牌选项"
    assert "chip.innerHTML" not in options, "不再铺卡牌 chip 按钮"

    modal = _strip_js_comments(_MODAL_JS.read_text(encoding="utf-8"))
    position = _js_function(modal, "isSlotPositionPick")
    assert "ownZoneSlotsVisible(pending)" in position and "publicZoneSlotsVisible(pending)" in position, (
        f"兜底判据必须排除两档牌桌直选：{position}"
    )
    step = _js_function(modal, "stepDialogKind")
    assert step.index("isSlotPositionPick(pending)") > step.index("isRevealStep(pending)"), (
        "位置窗口兜底排在全部专用模板之后（不抢亮牌 / 花色 / 两行观看）"
    )


# ---------------------------------------------------------------------------
# skill-detail-ux 票 03：等级读口（前端零解析）+ 批首装终态只换清单结构
# ---------------------------------------------------------------------------

_SKILL_SHOWN_TEXT_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const context = vm.createContext({
  console,
  document: {
    getElementById: () => null,
    documentElement: { setAttribute() {} },
    createElement: () => ({}),
  },
  $: () => null,
});
context.globalThis = context;
vm.runInContext(readFileSync("tools/sgs_web/static/session.js", "utf8"), context, {
  filename: "session.js",
});

const result = vm.runInContext(`(() => {
  const leveled = {
    skill_id: "hero.mo_guanyu.wumo",
    description: "默认完整描述：弃置「凶」。",
    description_segments: [
      { kind: "text", text: "默认完整描述：弃置「" },
      { kind: "term", text: "凶", description: "凶的解释" },
      { kind: "text", text: "」。" },
    ],
    levels: { "1": "1级：弃置一张牌", "2": "2级：弃置两张牌" },
    level_segments: {
      "1": [{ kind: "text", text: "1级：弃置一张牌" }],
      "2": [{ kind: "text", text: "2级：弃置两张牌" }],
    },
    level: 1,
    level_max: 2,
  };
  const pick = (skill) => ({
    text: skillShownText(skill),
    segments: skillShownSegments(skill),
  });
  return {
    atOne: pick(leveled),
    atTwo: pick({ ...leveled, level: 2 }),
    plain: pick({
      skill_id: "hero.x.plain",
      description: "默认完整描述",
      description_segments: [{ kind: "text", text: "默认完整描述" }],
    }),
    overMax: pick({ ...leveled, level: 3 }),
    emptyLevel: pick({ ...leveled, levels: { 1: "" } }),
    noSegments: pick({ skill_id: "hero.x.plain", description: "只有文案" }),
    levelNoSegments: pick({
      ...leveled,
      level_segments: { "2": [{ kind: "text", text: "2级：弃置两张牌" }] },
    }),
  };
})()`, context, { filename: "skill_shown_probe.js" });
process.stdout.write(JSON.stringify(result));
"""


def _skill_shown_text_probe() -> dict:
    """跑真 `session.js`：按 `level` 选当前级文案 / 分段（服务端给好的那一份）。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "skill_shown_probe.mjs"
        probe.write_text(_SKILL_SHOWN_TEXT_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"技能读口探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_frontend_read_port_picks_the_current_level_text_without_parsing() -> None:
    """票 03 §1（spec §3）：`skillShownText` / `skillShownSegments` 按 `level` 选服务端给好的
    那一份文案与分段——**零解析 / 零裁切**；`levels[level]` 没有就回落默认完整描述。

    这是票 04 的读口：`level` 一变（显示事实写回），文案与分段按同一把 key 一起换。
    """
    probed = _skill_shown_text_probe()
    assert probed["atOne"]["text"] == "1级：弃置一张牌", probed["atOne"]
    assert probed["atOne"]["segments"] == [{"kind": "text", "text": "1级：弃置一张牌"}]
    assert probed["atTwo"]["text"] == "2级：弃置两张牌", "level 变 ⇒ 文案跟着换"
    assert probed["atTwo"]["segments"] == [{"kind": "text", "text": "2级：弃置两张牌"}], (
        "level 变 ⇒ 分段也跟着换（同一把 key）"
    )
    assert probed["plain"] == {
        "text": "默认完整描述",
        "segments": [{"kind": "text", "text": "默认完整描述"}],
    }, "没有逐级文案 ⇒ 默认完整描述 + 它的分段"
    assert probed["overMax"]["text"] == "默认完整描述：弃置「凶」。", (
        f"levels 里没有本级 ⇒ 回落默认完整描述（不猜下一级）：{probed['overMax']}"
    )
    assert probed["overMax"]["segments"] == [
        {"kind": "text", "text": "默认完整描述：弃置「"},
        {"kind": "term", "text": "凶", "description": "凶的解释"},
        {"kind": "text", "text": "」。"},
    ], f"回落时文本与分段要一起回落到默认那两份：{probed['overMax']}"
    assert probed["emptyLevel"]["text"] == "默认完整描述：弃置「凶」。", (
        f"空白的本级文案按缺省处理（不把行内正文写空）：{probed['emptyLevel']}"
    )
    assert probed["noSegments"] == {"text": "只有文案", "segments": []}, (
        f"分段缺省 = 空表（前端不自己切）：{probed['noSegments']}"
    )
    assert probed["levelNoSegments"] == {"text": "1级：弃置一张牌", "segments": []}, (
        "当前级有文案而这一级没有分段 ⇒ 空表（整段文本原样印），**不**回落默认描述的分段："
        f"{probed['levelNoSegments']}"
    )

    source = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    assert "function skillShownText(" in source, "读口名字 = 票 04 的共用入口"
    for name in ("skillLevelKey", "skillShownText", "skillShownSegments"):
        body = _js_function(source, name)
        for banned in (".replace(", ".match(", ".split(", ".slice(", "RegExp", "indexOf("):
            assert banned not in body, (
                f"`{name}` 里出现 `{banned}`：读口只许按 `level` 查表，不许解析 / 裁文本"
            )


def test_the_skill_dynamic_field_list_agrees_with_the_client() -> None:
    """票 03：`SKILL_DYNAMIC_FIELDS` 是**同一份名单的两端**（服务端事实的字段 ↔ 前端
    `adoptSkillLists` 要兜住的那几格）。

    两边分开抄一份的话，服务端加一格动态字段 → 前端名单里没有它 ⇒ `adoptSkillEntries`
    照抄批末值 = 票 03 要修的那条"动态字段提前显示"。故这里核两边**逐字相等**。
    """
    if str(REPO_ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "tools"))
    from sgs_web.projection import SKILL_DYNAMIC_FIELDS

    source = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    literal = "const SKILL_DYNAMIC_FIELDS = [" + ", ".join(
        json.dumps(name, ensure_ascii=False) for name in SKILL_DYNAMIC_FIELDS
    ) + "];"
    assert literal in source, (
        f"`session.js` 的 SKILL_DYNAMIC_FIELDS 与服务端不一致：要有 {literal}"
    )


# ---------------------------------------------------------------------------
# mo-realm 票 05：常驻魔境层按「最近仍在生效」切换 / 回落（无画面不挂 veil）
#
# 规范 = `.scratch/mo-realm/spec.md` §2.1（常驻特效）/ §1 Q2、Q11 A、Q18。
# 判据是投影的统一魔境标签 `{tag: "realm", realm_id, realm_order}`（02 票的契约：
# `tests/test_web.py` 已钉载荷形状）；本文件只测前端读该契约后的行为：
#   - 所有存活座位的魔境里取 `realm_order` 最大的一份；
#   - 它有画面（今天只有幽思境 `SgsRealmFX`）就画它的 veil；没有画面（鸷烈境）不挂 veil；
#   - 它结束 / 被替换 ⇒ 回落 / 摘掉；鸷烈境退出后仍在生效的幽思境 veil 重新画出；
#   - 入境一次性演出按「座位 × 魔境」的进入事件触发（换境也算进新境），首次同步不补演。
# 行为用真 `realm-fx.js`（node vm + 最小 DOM 垫片）驱动，不是对源码做 grep。
# ---------------------------------------------------------------------------

_REALM_FX_JS = STATIC_DIR / "realm-fx.js"
_REALM_YOUSIJING = "hero.mo_caozhi.yousijing"
_REALM_ZHELIE = "hero.mo_guanyu.zhelie"

_REALM_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const YOUSI = "hero.mo_caozhi.yousijing";
const ZHELIE = "hero.mo_guanyu.zhelie";

/* 最小 DOM：两层节点 + canvas。realm-fx 只用 classList / style / setAttribute /
 * appendChild / removeChild / parentNode。 */
function makeNode(id, tagName) {
  const node = {
    id,
    tagName,
    className: "",
    style: {},
    attrs: {},
    children: [],
    parentNode: null,
    classList: { contains: () => false },
    appendChild(child) {
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const at = node.children.indexOf(child);
      if (at >= 0) node.children.splice(at, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(name, value) { node.attrs[name] = String(value); },
    getAttribute(name) { return node.attrs[name]; },
  };
  return node;
}

const layerFx = makeNode("t-realm-fx", "DIV");
const layerVeil = makeNode("t-realm-veil", "DIV");
const nodes = { "t-realm-fx": layerFx, "t-realm-veil": layerVeil };

const clock = { now: 1000 };
const timers = new Map();
let nextTimer = 1;
const rafs = new Map();
let nextRaf = 1;
const state = { view: null };

function arm(fn, ms) {
  const id = nextTimer++;
  timers.set(id, { fn, due: clock.now + (Number(ms) || 0) });
  return id;
}

function advance(ms) {
  clock.now += Number(ms) || 0;
  for (const [id, timer] of [...timers]) {
    if (timer.due <= clock.now) {
      timers.delete(id);
      timer.fn();
    }
  }
}

const context = vm.createContext({
  console,
  devicePixelRatio: 1,
  document: {
    getElementById: (id) => nodes[id] || null,
    createElement: (tag) => makeNode("", String(tag).toUpperCase()),
  },
  $: (id) => nodes[id] || null,
  setTimeout: arm,
  clearTimeout: (id) => { timers.delete(id); },
  requestAnimationFrame: (fn) => {
    const id = nextRaf++;
    rafs.set(id, fn);
    return id;
  },
  cancelAnimationFrame: (id) => { rafs.delete(id); },
  stageNow: () => clock.now,
  rectOf: () => ({ left: 0, top: 0, width: 1440, height: 810 }),
  heroBlockFor: (seat) => ({ seat }),
  tableViewForRender: () => state.view,
  /* 画面模块替身：只记下接口被调用，不画画。 */
  SgsRealmFX: {
    TIMING_KEYS: ["realm_fx_total", "realm_fx_hold"],
    create() {
      return { timing: { total: 1000, hold: 500 }, speed: 1, draw() {} };
    },
    createVeil() { return { draw() {} }; },
  },
});
context.globalThis = context;
context.window = context;
vm.runInContext(readFileSync("tools/sgs_web/static/realm-fx.js", "utf8"), context, {
  filename: "realm-fx.js",
});

const player = (seat, realmId, order, alive = true) => ({
  seat,
  alive,
  hero_tags: realmId ? [{ tag: "realm", realm_id: realmId, realm_order: order }] : [],
});
const viewOf = (...players) => ({ snapshot: { seat: 0, players } });
const sync = (...players) => {
  state.view = viewOf(...players);
  context.realmFxSync();
  return JSON.parse(JSON.stringify(context.realmFxState()));
};

const report = {};

/* ① 首次同步只建档、不补演；幽思境 veil 照挂。 */
context.clearRealmFx();
report.firstSync = {
  state: sync(player(0, YOUSI, 1)),
  playCanvases: layerFx.children.length,
  veilCanvases: layerVeil.children.length,
};

/* ② 幽思境入境一次性演出仍触发；同一份再同步不重演。 */
context.clearRealmFx();
sync(player(0, YOUSI, 1));
report.yousijingEntry = {
  sameAgain: sync(player(0, YOUSI, 1)),
  entered: sync(player(0, YOUSI, 1), player(1, YOUSI, 2)),
  playCanvases: layerFx.children.length,
};

/* ③ 更晚入境的鸷烈境没有画面 ⇒ 不挂 veil（即使座 0 还挂着幽思境）；它退出 ⇒ 幽思境 veil 重新画出。 */
context.clearRealmFx();
sync(player(0, YOUSI, 1));
const zhelie = sync(player(0, YOUSI, 1), player(1, ZHELIE, 2));
const fadePending = layerVeil.children.length;
advance(600);
report.zhelieOverYousijing = {
  zhelie,
  fadePending,
  faded: layerVeil.children.length,
  fallback: sync(player(0, YOUSI, 1)),
  veilCanvases: layerVeil.children.length,
};

/* ④ 淡出还没走完就回落：旧的 canvas 收掉、只留新画的那一张（Q18 的快速路径）。 */
context.clearRealmFx();
sync(player(0, YOUSI, 1));
sync(player(0, YOUSI, 1), player(1, ZHELIE, 2));
const midFade = layerVeil.children.length;
const quick = sync(player(0, YOUSI, 1));
const quickCanvases = layerVeil.children.length;
advance(600);
report.fallbackDuringFade = {
  midFade,
  quick,
  quickCanvases,
  idleCanvases: layerVeil.children.length,
};

/* ⑤ 座位直接换境（A → B）算退 A + 进 B：换到鸷烈境 veil 消失；换回幽思境立刻画回并演一次。 */
context.clearRealmFx();
sync(player(0, YOUSI, 1));
report.switchInPlace = {
  toZhelie: sync(player(0, ZHELIE, 2)),
  toYousijing: sync(player(0, YOUSI, 3)),
  veilCanvases: layerVeil.children.length,
};

/* ⑥ 最新的有画面魔境被替换 / 结束：幽思境（序 2）被鸷烈境（序 3）顶掉 ⇒ veil 退；再回幽思境 ⇒ 画回；
 *   最新那份结束 ⇒ 回落座 0 的幽思境（同一张 veil 继续挂、不重挂）。 */
context.clearRealmFx();
sync(player(0, YOUSI, 1), player(1, YOUSI, 2));
report.latestVisual = {
  replaced: sync(player(0, YOUSI, 1), player(1, ZHELIE, 3)),
  reentered: sync(player(0, YOUSI, 1), player(1, YOUSI, 4)),
  ended: sync(player(0, YOUSI, 1)),
  veilCanvases: layerVeil.children.length,
};

/* ⑦ 死者的魔境标签不参与常驻选择 / 不演出。 */
context.clearRealmFx();
report.deadSeats = {
  deadOnly: sync(player(0, YOUSI, 1, false)),
  living: sync(player(0, YOUSI, 1, false), player(1, ZHELIE, 2, true)),
};

/* ⑧ 验收入口 realmFxPreview 仍可用；窗口到点后按真实标签重算。 */
context.clearRealmFx();
state.view = viewOf(player(0, null, 0));
report.preview = {
  preview: context.realmFxPreview(0, 8),
  previewState: JSON.parse(JSON.stringify(context.realmFxState())),
};
advance(9000);
report.preview.expired = sync(player(0, null, 0));

/* ⑨ 纯函数读口：`realm_order` 最大的那份（跳过死者）。 */
const latestView = viewOf(
  player(0, YOUSI, 5),
  player(1, ZHELIE, 9, false),
  player(2, ZHELIE, 7),
);
report.readings = {
  latest: context.realmLatestOf(latestView),
  seats: context.realmSeatsIn(latestView),
  seatRealm: context.seatRealm(player(0, YOUSI, 5)),
  seatRealmNone: context.seatRealm(player(0, null, 0)),
  inRealm: context.seatInRealm(player(0, YOUSI, 5)),
  notInRealm: context.seatInRealm(player(0, null, 0)),
};

process.stdout.write(JSON.stringify(report));
"""


def _realm_fx_probe() -> dict:
    """跑真 `realm-fx.js`（node vm + 最小 DOM 垫片），驱动常驻 veil 的切换 / 回落与入境演出。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "realm_fx_probe.mjs"
        probe.write_text(_REALM_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"魔境排播探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def realm_fx_probe() -> dict:
    """一次探针跑完，几条常驻层的用例共用。"""
    return _realm_fx_probe()


def test_the_realm_fx_maps_realm_ids_to_visuals_in_one_table() -> None:
    """票 05 §实现要点 4：魔境 id → 画面模块只有 `REALM_VISUALS` 一张表（今天只有幽思境）。

    鸷烈境的素材不在本票（`outputs/sgs-zhilie-realm-fx/` 仍在仓外）⇒ 表里不能多出一条；
    判据也不再读旧的 `in_realm` 布尔（02 票已换成统一魔境标签）。
    """
    source = _strip_js_comments(_REALM_FX_JS.read_text(encoding="utf-8"))
    assert "in_realm" not in source, "判据换成统一魔境标签 `realm`，不再读 in_realm 布尔"
    assert re.search(r"^  var REALM_VISUALS = \{\};$", source, re.M), (
        "魔境 id → 画面模块要有且只有一张映射表"
    )
    assert re.search(
        r'^  REALM_VISUALS\[REALM_YOUSIJING_ID\] = "SgsRealmFX";$', source, re.M
    ), "映射表今天只接幽思境这一份画面（鸷烈境素材另票）"
    assert len(re.findall(r"REALM_VISUALS\[[^\]]*\]\s*=", source)) == 1, "只允许这一处写入映射表"
    assert "tag.realm_order" in source, "常驻层按入境序号（realm_order）选最近仍在生效的一份"
    # 既有接口 / 排播上限 / 时停登记都不许被这次改动改掉。
    assert re.search(r"^  var REALM_FX_MAX = 1;$", source, re.M), "在播上限仍是 1"
    for name in (
        "realmFxSync",
        "clearRealmFx",
        "realmFxPlaybackHold",
        "realmFxState",
        "realmFxPreview",
        "realmSeatsIn",
        "seatInRealm",
    ):
        assert f"global.{name} = {name};" in source, f"{name} 仍是全局入口"
    assert 'registerPlaybackHold("realm", realmFxPlaybackHold);' in source, "时停判据仍是这一条"


def test_the_persistent_realm_layer_follows_the_latest_active_realm(realm_fx_probe: dict) -> None:
    """常驻单槽：最近入境且有画面 ⇒ 挂；最近入境无画面 ⇒ 不挂；它退 ⇒ 回落到仍在生效的幽思境。"""
    probe = realm_fx_probe
    first = probe["firstSync"]
    assert first["playCanvases"] == 0 and first["veilCanvases"] == 1, (
        f"首次同步只建档：不演、veil 照挂：{first}"
    )
    assert first["state"]["plays"] == 0 and first["state"]["started"] == 0
    assert first["state"]["veil"] is True
    assert first["state"]["veilRealm"] == _REALM_YOUSIJING

    entry = probe["yousijingEntry"]
    assert entry["sameAgain"]["started"] == 0, "同一份魔境再同步不重演"
    assert entry["entered"]["plays"] == 1 and entry["entered"]["seats"] == [1], (
        f"幽思境入境一次性演出仍触发：{entry['entered']}"
    )
    assert entry["entered"]["started"] == 1 and entry["entered"]["entered"] == 1
    assert entry["entered"]["veil"] is True and entry["entered"]["veilRealm"] == _REALM_YOUSIJING
    assert entry["playCanvases"] == 1

    zhelie = probe["zhelieOverYousijing"]
    over = zhelie["zhelie"]
    assert over["veil"] is False and over["veilRealm"] is None, (
        f"更晚入境的鸷烈境没有画面 ⇒ 不挂 veil（即使座 0 还挂着幽思境）：{over}"
    )
    assert zhelie["fadePending"] == 1 and zhelie["faded"] == 0, (
        "veil 是先淡出（420ms + 60）再摘点，不是立刻删节点"
    )
    fallback = zhelie["fallback"]
    assert fallback["veil"] is True and fallback["veilRealm"] == _REALM_YOUSIJING, (
        f"鸷烈境退出 ⇒ 仍在生效的幽思境 veil 重新画出：{fallback}"
    )
    assert zhelie["veilCanvases"] == 1, "回落只挂一张新画布"
    assert fallback["plays"] == 0 and fallback["started"] == 0, (
        "回落只重画 veil，不补演入境（座 0 没换境）"
    )


def test_the_veil_fallback_replaces_the_fading_node_without_leaking_canvases(
    realm_fx_probe: dict,
) -> None:
    """Q18 的快速路径：淡出没走完就回落 —— 旧的 `opacity: 0` 画布要收掉，只留新画的那一张。"""
    quick = realm_fx_probe["fallbackDuringFade"]
    assert quick["midFade"] == 1, "淡出中旧 canvas 还在（等定时器摘）"
    assert quick["quick"]["veil"] is True and quick["quick"]["veilRealm"] == _REALM_YOUSIJING
    assert quick["quickCanvases"] == 1, (
        f"回落重画时旧节点没被收掉，层里叠了多张 canvas：{quick}"
    )
    assert quick["idleCanvases"] == 1, "被取消的旧淡出定时器不能在之后误摘新画布"


def test_a_seat_switching_realms_counts_as_exit_and_entry(realm_fx_probe: dict) -> None:
    """同一座位从魔境 A 直接换成 B = 退 A + 进 B；常驻层同步按最新一份重算。"""
    switched = realm_fx_probe["switchInPlace"]
    to_zhelie = switched["toZhelie"]
    assert to_zhelie["veil"] is False, (
        f"同一座位 幽思境 → 鸷烈境：常驻层按最新一份重算，veil 不挂：{to_zhelie}"
    )
    assert to_zhelie["entered"] == 1 and to_zhelie["started"] == 0, (
        f"换境算一次入境事件；鸷烈境无画面 ⇒ 不演：{to_zhelie}"
    )
    back = switched["toYousijing"]
    assert back["veil"] is True and back["veilRealm"] == _REALM_YOUSIJING
    assert back["plays"] == 1 and back["seats"] == [0], "换回幽思境（新入境序）⇒ 演一次"
    assert back["entered"] == 2 and switched["veilCanvases"] == 1


def test_the_latest_visual_realm_replaced_or_ended_repaints_correctly(
    realm_fx_probe: dict,
) -> None:
    """最新的有画面魔境被替换 ⇒ veil 退；换回 ⇒ 画回并演；它结束 ⇒ 回落仍在生效的幽思境。"""
    latest = realm_fx_probe["latestVisual"]
    assert latest["replaced"]["veil"] is False, (
        f"最新的幽思境被鸷烈境替换 ⇒ veil 淡出（座 0 的幽思境在它后面）：{latest['replaced']}"
    )
    reentered = latest["reentered"]
    assert reentered["veil"] is True and reentered["veilRealm"] == _REALM_YOUSIJING
    assert reentered["plays"] == 1 and reentered["seats"] == [1], (
        "座 1 换回幽思境 ⇒ 画回 veil + 演一次"
    )
    ended = latest["ended"]
    assert ended["veil"] is True and ended["veilRealm"] == _REALM_YOUSIJING
    assert ended["veilOn"] == reentered["veilOn"], (
        f"最新那份结束时回落到座 0 的幽思境：同一张 veil 继续挂，不重挂：{ended} vs {reentered}"
    )
    assert latest["veilCanvases"] == 1


def test_dead_seats_do_not_keep_a_realm_alive_and_preview_still_works(
    realm_fx_probe: dict,
) -> None:
    """死者的魔境标签不参与常驻选择 / 不演出；验收入口 `realmFxPreview` 的窗口仍可用。"""
    dead = realm_fx_probe["deadSeats"]
    assert dead["deadOnly"]["veil"] is False and dead["deadOnly"]["plays"] == 0
    assert dead["deadOnly"]["entered"] == 0, "死者的魔境标签不建档、不演出"
    assert dead["living"]["veil"] is False, "活着的是鸷烈境（无画面）⇒ 不挂 veil"
    assert dead["living"]["entered"] == 1 and dead["living"]["started"] == 0

    preview = realm_fx_probe["preview"]
    assert preview["preview"]["played"] is True, "realmFxPreview 仍能演一次"
    assert preview["preview"]["veilOn"] is True
    assert preview["previewState"]["veil"] is True
    assert preview["previewState"]["veilRealm"] == _REALM_YOUSIJING
    assert preview["expired"]["veil"] is False and preview["expired"]["veilRealm"] is None, (
        "预览窗口到点后按真实标签重算（没有人有画面的魔境）⇒ 摘掉 veil"
    )


def test_the_realm_readings_pick_the_latest_order_and_skip_dead_seats(
    realm_fx_probe: dict,
) -> None:
    """纯函数读口：`realmLatestOf` 取入境序最大的存活座位；`realmSeatsIn` 只列存活座位。"""
    readings = realm_fx_probe["readings"]
    assert readings["latest"] == {"seat": 2, "id": _REALM_ZHELIE, "order": 7}, readings
    assert readings["seats"] == [0, 2], "死者（座 1）即使标签更大也不列"
    assert readings["seatRealm"] == {"id": _REALM_YOUSIJING, "order": 5}
    assert readings["seatRealmNone"] is None
    assert readings["inRealm"] is True and readings["notInRealm"] is False


# ---------------------------------------------------------------------------
# mo-guanyu 票 05：魔境「鸷烈境」特效接入（V4 流墨）
#
# 规范 = 作者交接单 `鸷烈境-SGS接入交接-DeepSeek.md`（2026-12-15）§2–§5。
# 判据是投影的统一魔境标签 `{tag: "realm", realm_id: "hero.mo_guanyu.zhelie"}`（mo-realm 票 02
# 起旧 `zhelie` 标签并成这一条；旧写法仍兼容）。行为用真 `zhelie-fx.js`（node vm + 最小 DOM /
# Canvas 垫片 + 假画面模块）驱动：
#   - 首次同步只建档、直接常驻（不补爆发、不占等待）；
#   - 新入境从 0 秒起、占 `timing.edge`（5150ms）的等待，重复同步沿用原实例；
#   - 低帧率补帧（跨吞没 / 短闪各留一帧，闪 = `flash + 0.010`）、大间隔跳时刻；
#   - 退境 / 阵亡释放等待并摘画布（最后一人），再次入境可重播；换局清基线；
#   - 多位拥有者只画一份完整画面（其余裁剪到各自武将块附近）。
# ---------------------------------------------------------------------------

_ZHELIE_FX_JS = STATIC_DIR / "zhelie-fx.js"
_ZHELIE_VISUAL_JS = STATIC_DIR / "fx-zhiliejing.js"

_ZHELIE_FX_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ZHELIE = "hero.mo_guanyu.zhelie";
const YOUSI = "hero.mo_caozhi.yousijing";
const TIMING = Object.freeze({
  engulf: 2, pull: 2.75, cut: 3, flash: 3.075, shock: 3.15, edge: 5.15, ambient: 7.25,
});

/* 最小 DOM：两张层 + view-table + 动态 canvas（zhelie-fx 只用这些）。 */
function makeNode(id, tagName) {
  const node = {
    id,
    tagName,
    className: "",
    style: {},
    attrs: {},
    children: [],
    parentNode: null,
    hidden: false,
    classList: { contains: () => false },
    appendChild(child) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const at = node.children.indexOf(child);
      if (at >= 0) node.children.splice(at, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(name, value) { node.attrs[name] = String(value); },
    getAttribute(name) { return node.attrs[name]; },
  };
  return node;
}

class Ctx2D {
  constructor() { this.stack = []; this.clipDepth = 0; }
  setTransform() {}
  clearRect() {}
  save() { this.stack.push(this.clipDepth); }
  restore() { if (this.stack.length) this.clipDepth = this.stack.pop(); }
  beginPath() {}
  rect() {}
  clip() { this.clipDepth += 1; }
}

const layerFx = makeNode("t-zhelie-fx", "DIV");
const layerVeil = makeNode("t-zhelie-veil", "DIV");
const table = makeNode("view-table", "SECTION");
const nodes = { "t-zhelie-fx": layerFx, "t-zhelie-veil": layerVeil, "view-table": table };

const clock = { now: 1000 };
let rafs = new Map();
let nextRaf = 1;
const draws = [];
const holds = {};
const state = { view: null, createOptions: [], failSeat: null };

const context = vm.createContext({
  console,
  devicePixelRatio: 1,
  document: {
    hidden: false,
    getElementById: (id) => nodes[id] || null,
    createElement: (tag) => {
      if (String(tag).toLowerCase() !== "canvas") return makeNode("", String(tag).toUpperCase());
      const node = makeNode("", "CANVAS");
      node.width = 0;
      node.height = 0;
      node._ctx = new Ctx2D();
      node.getContext = () => node._ctx;
      return node;
    },
    addEventListener() {},
  },
  $: (id) => nodes[id] || null,
  requestAnimationFrame: (fn) => { const id = nextRaf++; rafs.set(id, fn); return id; },
  cancelAnimationFrame: (id) => { rafs.delete(id); },
  stageNow: () => clock.now,
  rectOf: (node) => (node === layerFx || node === layerVeil)
    ? { left: 0, top: 0, width: 1000, height: 600 }
    : (node && node.rect) || { left: 0, top: 0, width: 0, height: 0 },
  heroBlockFor: (seat) => ({ rect: { left: 100 + seat * 50, top: 100, width: 100, height: 150 } }),
  tableViewForRender: () => state.view,
  registerPlaybackHold: (name, probe) => { holds[name] = probe; },
  SgsZhiliejingFX: {
    create(options) {
      state.createOptions.push({ flash: options && options.flash });
      return {
        timing: TIMING,
        draw(ctx, view, block, t) {
          const seat = Math.round((block.x - 100) / 50);
          if (state.failSeat === seat) throw new Error("boom");
          draws.push({ seat, t, clip: ctx.clipDepth > 0 });
        },
      };
    },
  },
});
context.globalThis = context;
context.window = context;
vm.runInContext(readFileSync("tools/sgs_web/static/zhelie-fx.js", "utf8"), context, {
  filename: "zhelie-fx.js",
});

const player = (seat, realmId, alive = true, order = seat + 1) => ({
  seat,
  alive,
  hero_tags: realmId ? [{ tag: "realm", realm_id: realmId, realm_order: order }] : [],
});
const viewOf = (...players) => ({ snapshot: { seat: 0, players } });
const sync = (...players) => {
  state.view = viewOf(...players);
  context.zhelieFxSync();
  return JSON.parse(JSON.stringify(context.zhelieFxState()));
};
const drain = () => draws.splice(0);
function frames(count, ms) {
  for (let i = 0; i < count; i++) {
    clock.now += ms;
    const batch = [...rafs.values()];
    rafs = new Map();
    for (const fn of batch) fn();
  }
}

const report = {};
report.holds = Object.keys(holds);
report.tags = {
  unified: context.seatInZhelie({ hero_tags: [{ tag: "realm", realm_id: ZHELIE }] }),
  legacyObject: context.seatInZhelie({ hero_tags: [{ tag: "zhelie" }] }),
  legacyString: context.seatInZhelie({ hero_tags: ["zhelie"] }),
  otherRealm: context.seatInZhelie({ hero_tags: [{ tag: "realm", realm_id: YOUSI }] }),
  deadSeat: context.zhelieSeatsOf(viewOf(player(0, ZHELIE, false), player(1, ZHELIE))),
};

/* ① 首次同步：只建档、直接常驻（不补爆发、不占等待）。 */
context.clearZhelieFx();
drain();
report.firstSync = {
  /* 鸷烈境入境序 5 > 幽思境 2 ⇒ 常驻单槽归鸷烈境（另一条幽思境座不画它的常驻）。 */
  state: sync(player(0, ZHELIE, true, 5), player(1, YOUSI, true, 2)),
  fxLayer: layerFx.children.length,
  veilLayer: layerVeil.children.length,
  draws: drain().map((call) => ({ seat: call.seat, t: call.t })),
  hold: holds.zhelie(),
};

/* ② 新入境：从 0 秒起、占等待；重复同步沿用原实例；edge 一过放行。 */
context.clearZhelieFx();
sync(player(0, null));
const entry = sync(player(0, null), player(1, ZHELIE));
report.entry = {
  state: entry,
  drawT: drain().map((call) => call.t),
  hold: holds.zhelie(),
  fxLayer: layerFx.children.length,
  again: sync(player(0, null), player(1, ZHELIE)),
};
clock.now += 5200;
report.entry.released = holds.zhelie();

/* ③ 低帧率补帧：100ms 一帧跨短闪 ⇒ 恰好落在 flash + 0.010 一次；60ms 一帧跨吞没 ⇒ 停在 2.0。 */
function runCatchup(stepMs) {
  context.clearZhelieFx();
  sync(player(0, null));
  sync(player(0, ZHELIE));
  drain();
  const seen = [];
  for (let i = 0; i < 120; i++) {
    frames(1, stepMs);
    for (const call of drain()) seen.push(call.t);
  }
  return seen;
}
const slow100 = runCatchup(100);
const slow60 = runCatchup(60);
report.catchup = {
  flashHits: slow100.filter((t) => t >= TIMING.flash && t < TIMING.flash + 0.045).length,
  flashAt: slow100.find((t) => t >= TIMING.flash && t < TIMING.flash + 0.045) || null,
  engulfAt: slow60.find((t) => Math.abs(t - TIMING.engulf) < 1e-9) || null,
  maxStep: Math.max(...slow60.slice(1).map((t, i) => t - slow60[i])),
};

/* ④ 后台恢复：帧间隔大 ⇒ 直接跳到真实时刻，已过期的闪光不补。 */
context.clearZhelieFx();
sync(player(0, null));
sync(player(0, ZHELIE));
drain();
clock.now += 4000;
frames(1, 0);
const resumed = drain();
report.resume = {
  t: resumed.length ? resumed[resumed.length - 1].t : null,
  skippedFlash: resumed.every((call) => !(call.t >= TIMING.flash && call.t < TIMING.flash + 0.045)),
};

/* ⑤ 退境：释放等待、摘画布；再次入境可重播；换局清场只建常驻。 */
context.clearZhelieFx();
sync(player(0, null));
sync(player(0, ZHELIE));
const beforeExit = holds.zhelie();
report.exit = {
  before: beforeExit,
  state: sync(player(0, null)),
  hold: holds.zhelie(),
  fxLayer: layerFx.children.length,
  veilLayer: layerVeil.children.length,
};
report.reenter = { state: sync(player(0, ZHELIE)), hold: holds.zhelie() };
context.clearZhelieFx();
report.afterClear = { state: sync(player(0, ZHELIE)), hold: holds.zhelie() };

/* ⑥ 多拥有者：只画一份完整画面，其余裁剪；画布始终只有一张。 */
context.clearZhelieFx();
sync(player(0, null));
sync(player(0, ZHELIE), player(1, ZHELIE));
drain();
frames(1, 16);
const multi = drain();
report.multi = {
  state: JSON.parse(JSON.stringify(context.zhelieFxState())),
  unclipped: multi.filter((call) => !call.clip).length,
  clipped: multi.filter((call) => call.clip).length,
  seats: multi.map((call) => call.seat).sort(),
  canvases: layerFx.children.length + layerVeil.children.length,
};

/* ⑦ 缺少有效快照：保留原基线 / 原记录。 */
context.clearZhelieFx();
sync(player(0, ZHELIE));
const kept = JSON.parse(JSON.stringify(context.zhelieFxState()));
state.view = { snapshot: null };
context.zhelieFxSync();
report.noSnapshot = {
  kept,
  after: JSON.parse(JSON.stringify(context.zhelieFxState())),
};

/* ⑧ 绘制异常：清残帧、释放那一段的等待（其余记录不受影响）。 */
context.clearZhelieFx();
sync(player(0, null));
state.failSeat = 1;
const failed = sync(player(1, ZHELIE));
state.failSeat = null;
report.drawFailure = {
  state: failed,
  hold: holds.zhelie(),
  canvases: layerFx.children.length + layerVeil.children.length,
};

/* ⑨ 常驻单槽（用户 2026-12-16 报障）：更晚入境的幽思境接走常驻 ⇒ 鸷烈境常驻整层不画，
 *    记录 / 时间线保留；幽思境退掉、鸷烈境再成为最新 ⇒ 常驻画回来。 */
context.clearZhelieFx();
sync(player(0, ZHELIE, true, 1));
drain();
const slotHeld = JSON.parse(JSON.stringify(context.zhelieFxState()));
const slotTaken = sync(player(0, ZHELIE, true, 1), player(1, YOUSI, true, 2));
const slotTakenNodes = layerVeil.children.length;
const slotBack = sync(player(0, ZHELIE, true, 1));
const slotBackCanvas = layerVeil.children[0] || null;
report.slot = {
  held: slotHeld,
  taken: slotTaken,
  takenNodes: slotTakenNodes,
  back: slotBack,
  backNodes: layerVeil.children.length,
  backOpacity: slotBackCanvas && slotBackCanvas.style ? slotBackCanvas.style.opacity : null,
};

/* ⑩ 开场不受单槽限制：开场中更晚的幽思境入境（反超）⇒ 开场照播；到 ambient 后让位。 */
context.clearZhelieFx();
sync(player(0, null));
sync(player(0, ZHELIE, true, 1));
const openingBefore = JSON.parse(JSON.stringify(context.zhelieFxState()));
const overturned = sync(player(0, ZHELIE, true, 1), player(1, YOUSI, true, 2));
drain();
frames(1, 16);
const openingDraws = drain();
for (let i = 0; i < 700; i++) {
  frames(1, 16);
  drain();
}
report.openingSlot = {
  before: openingBefore,
  overturned,
  openingDraws: openingDraws.length,
  after: JSON.parse(JSON.stringify(context.zhelieFxState())),
  canvases: layerFx.children.length + layerVeil.children.length,
};

process.stdout.write(JSON.stringify(report));
"""


def _zhelie_fx_probe() -> dict:
    """跑真 `zhelie-fx.js`（node vm + 最小 DOM / Canvas 垫片 + 假画面模块）。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "zhelie_fx_probe.mjs"
        probe.write_text(_ZHELIE_FX_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"鸷烈境排播探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def zhelie_fx_probe() -> dict:
    """一次探针跑完，几条鸷烈境用例共用。"""
    return _zhelie_fx_probe()


def test_the_zhelie_fx_script_layers_and_hooks_are_registered() -> None:
    """加载次序 / 两层层级 / 三个反向钩子 / 画面文件原样移入 —— 都是静态可判的接入面。"""
    srcs = _script_srcs()
    assert "fx-zhiliejing.js" in srcs and "zhelie-fx.js" in srcs, f"清单缺鸷烈境脚本：{srcs}"
    assert srcs.index("realm-fx.js") < srcs.index("fx-zhiliejing.js") < srcs.index("zhelie-fx.js"), (
        "先载入 V4 画面，再载入排播脚本（且排在幽思境那对之后）"
    )
    assert srcs.index("zhelie-fx.js") < srcs.index("sfx.js"), "鸷烈境排播排在 sfx.js 之前"
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="t-zhelie-veil" class="zhelie-veil-layer"' in html, "缺常驻层（z 21）"
    assert 'id="t-zhelie-fx" class="zhelie-fx-layer"' in html, "缺入境演出层（z 22）"
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    veil_rule = re.search(r"\.zhelie-veil-layer\s*\{(?P<body>[^}]*)\}", css)
    fx_rule = re.search(r"\.zhelie-fx-layer\s*\{(?P<body>[^}]*)\}", css)
    assert veil_rule and "z-index: 21" in veil_rule.group("body"), "常驻层层级 21（同 realm-veil）"
    assert fx_rule and "z-index: 22" in fx_rule.group("body"), "入境演出层层级 22（同 realm-fx）"
    for body in (veil_rule.group("body"), fx_rule.group("body")):
        assert "pointer-events: none" in body, "两层都透明且不吃指针"

    table_js = _strip_js_comments((STATIC_DIR / "table.js").read_text(encoding="utf-8"))
    assert table_js.index("realmFxSync()") < table_js.index("zhelieFxSync()"), (
        "鸷烈境同步紧挨幽思境同步之后，保留原调用"
    )
    session_js = _strip_js_comments((STATIC_DIR / "session.js").read_text(encoding="utf-8"))
    assert session_js.index("clearRealmFx()") < session_js.index("clearZhelieFx()"), (
        "换局清场：鸷烈境紧挨幽思境之后清"
    )
    core_js = _strip_js_comments((STATIC_DIR / "core.js").read_text(encoding="utf-8"))
    assert "clearZhelieFx()" in core_js, "离桌（show 切走 table）也清场"
    main_js = _strip_js_comments((STATIC_DIR / "main.js").read_text(encoding="utf-8"))
    assert '"zhelieFxSync"' in main_js, "?perf=1 分段计时登记新入口"

    source = _strip_js_comments(_ZHELIE_FX_JS.read_text(encoding="utf-8"))
    assert 'registerPlaybackHold("zhelie", zhelieFxPlaybackHold);' in source, "独立名登记回放闸门"
    assert 'registerPlaybackHold("realm"' not in source, "不覆盖幽思境的 realm 闸门"
    assert "realmSfxPlay" not in source, "不调幽思境音效，也不额外合成音效"
    assert "hero.mo_guanyu.zhelie" in source, "按魔境 id 认鸷烈境（SGS 拼 zhelie）"
    assert "var AMBIENT_OPACITY = 0.5;" in source, "常驻整层的合成透明度（可一改就调）"
    assert "zhelieLatestIsZhelie(view)" in source, "常驻单槽归属按 realm_order 取最新魔境"
    for name in ("zhelieFxSync", "clearZhelieFx", "zhelieFxPlaybackHold", "zhelieFxState"):
        assert f"global.{name} = {name};" in source, f"{name} 仍是全局入口"

    visual = _ZHELIE_VISUAL_JS.read_text(encoding="utf-8")
    assert "root.SgsZhiliejingFX=Object.freeze({create});" in visual, "V4 的导出名原样保留"
    assert (
        "const timing=Object.freeze({engulf:2, pull:2.75, cut:3, flash:3.075, "
        "shock:3.15, edge:5.15, ambient:7.25});"
    ) in visual, "定稿时间轴六个点原样"


def test_the_zhelie_fx_starts_ambient_on_first_sync_and_tracks_the_realm_label(
    zhelie_fx_probe: dict,
) -> None:
    """首次同步 / 重连 / 读档：只建档、直接从 ambient 常驻，不补一场爆发、不占等待。"""
    probe = zhelie_fx_probe
    assert probe["holds"] == ["zhelie"], f"回放闸门登记在独立名字下：{probe['holds']}"
    tags = probe["tags"]
    assert tags["unified"] is True, "统一魔境标签按 realm_id 认"
    assert tags["legacyObject"] is True and tags["legacyString"] is True, "旧 zhelie 标签 / 字符串兼容"
    assert tags["otherRealm"] is False, "幽思境的标签不归鸷烈境"
    assert tags["deadSeat"] == [1], "死者不参与鸷烈境"

    first = probe["firstSync"]
    assert first["state"]["plays"] == 1 and first["state"]["seats"] == [0]
    assert first["state"]["opening"] == 0 and first["state"]["ambient"] == 1
    assert first["state"]["started"] == 0 and first["state"]["ambientStarts"] == 1, "不补爆发"
    assert first["state"]["holding"] == 0 and first["hold"] == "", "常驻不占回放等待"
    assert first["state"]["layer"] == "t-zhelie-veil", "常驻画布住在 z 21 的状态层"
    assert first["veilLayer"] == 1 and first["fxLayer"] == 0
    assert len(first["draws"]) == 1 and first["draws"][0]["t"] == 7.25, (
        f"首帧就是 timings.ambient：{first['draws']}"
    )


def test_the_zhelie_fx_plays_once_on_entry_and_releases_the_hold_at_edge(
    zhelie_fx_probe: dict,
) -> None:
    """同局从无到有：从 0 秒起、占 `timing.edge` 的等待；重复同步不重新起刀。"""
    entry = zhelie_fx_probe["entry"]
    state = entry["state"]
    assert state["plays"] == 1 and state["seats"] == [1]
    assert state["opening"] == 1 and state["started"] == 1, "新入境从 0 秒起"
    assert state["layer"] == "t-zhelie-fx", "开场时画布在 z 22 的演出层"
    assert entry["fxLayer"] == 1
    assert entry["hold"] == "zhelie", "入境开场占住回放等待（独立名）"
    assert entry["drawT"] and entry["drawT"][0] == 0, f"首帧是 0 秒：{entry['drawT']}"
    again = entry["again"]
    assert again["plays"] == 1 and again["started"] == 1 and again["entered"] == 1, (
        "标签持续存在时沿用原实例与起点（不重新起刀 / 不屏闪）"
    )
    assert entry["released"] == "", "edge（5150ms）过后放行"


def test_the_zhelie_fx_keeps_key_frames_on_low_fps_and_skips_expired_flash(
    zhelie_fx_probe: dict,
) -> None:
    """低帧率补帧照原型 `frame()`：短闪落在 `flash + 0.010` 恰好一次；大间隔直接跳时刻。"""
    catchup = zhelie_fx_probe["catchup"]
    assert catchup["flashHits"] == 1, f"屏闪只出现一次：{catchup}"
    assert catchup["flashAt"] == pytest.approx(3.075 + 0.010, abs=1e-6), (
        f"低帧率下短闪钉在 flash + 0.010：{catchup}"
    )
    assert catchup["engulfAt"] == pytest.approx(2.0, abs=1e-6), (
        f"跨吞没时保留一帧 t = 2.0：{catchup}"
    )
    assert catchup["maxStep"] <= 0.10 + 1e-6, f"单帧推进不超过 0.10s：{catchup}"
    resume = zhelie_fx_probe["resume"]
    assert resume["t"] is not None and resume["t"] >= 4.0, f"后台恢复直接到真实时刻：{resume}"
    assert resume["skippedFlash"] is True, "已过期的闪光不补"


def test_the_zhelie_fx_releases_exited_seats_and_replays_after_clear(
    zhelie_fx_probe: dict,
) -> None:
    """退境 / 阵亡立刻释放等待并收牌沿，最后一人时摘画布；再次入境可重播；换局只建常驻。"""
    exit_info = zhelie_fx_probe["exit"]
    assert exit_info["before"] == "zhelie"
    state = exit_info["state"]
    assert state["plays"] == 0 and state["seats"] == []
    assert state["dropped"] == 1
    assert exit_info["hold"] == "", "退境立刻释放该段回放等待"
    assert exit_info["fxLayer"] == 0 and exit_info["veilLayer"] == 0, "最后一人退境清除全屏层"

    reenter = zhelie_fx_probe["reenter"]
    assert reenter["state"]["plays"] == 1 and reenter["state"]["opening"] == 1, "再次入境重新播放"
    assert reenter["hold"] == "zhelie"

    after_clear = zhelie_fx_probe["afterClear"]
    assert after_clear["state"]["opening"] == 0 and after_clear["state"]["ambientStarts"] == 1, (
        "换局清基线：下一次同步只建常驻基线，不补演"
    )
    assert after_clear["hold"] == ""


def test_the_zhelie_fx_draws_one_full_frame_for_multiple_owners(
    zhelie_fx_probe: dict,
) -> None:
    """多位拥有者：全屏墨边 / 血雪只画一份（最近入境的），其余裁剪到各自武将块附近。"""
    multi = zhelie_fx_probe["multi"]
    assert multi["state"]["plays"] == 2 and multi["state"]["seats"] == [0, 1]
    assert multi["unclipped"] == 1, f"只允许一份完整画面：{multi}"
    assert multi["clipped"] == 1, f"其余牌沿单独裁剪绘制：{multi}"
    assert multi["seats"] == [0, 1]
    assert multi["canvases"] == 1, "整层只有一张画布"

    no_snapshot = zhelie_fx_probe["noSnapshot"]
    assert no_snapshot["after"] == no_snapshot["kept"], "缺少有效快照时保留原基线 / 原记录"

    failure = zhelie_fx_probe["drawFailure"]
    assert failure["state"]["plays"] == 0 and failure["state"]["failed"] == 1, (
        f"绘制异常清掉那一段并释放等待：{failure}"
    )
    assert failure["hold"] == "" and failure["canvases"] == 0, "异常后不留残画布 / 不占等待"


def test_the_zhelie_ambient_yields_the_single_persistent_slot_to_a_later_realm(
    zhelie_fx_probe: dict,
) -> None:
    """常驻单槽（mo-realm Q2 / 用户 2026-12-16 报障）：更晚入境的幽思境接走常驻 ⇒ 鸷烈境常驻
    整层不画、记录保留；幽思境退掉 / 鸷烈境再成为最新 ⇒ 常驻画回。开场不受单槽限制。"""
    slot = zhelie_fx_probe["slot"]
    held = slot["held"]
    assert held["visible"] is True and held["canvas"] is True
    assert held["layer"] == "t-zhelie-veil"
    assert slot["backOpacity"] == "0.5", f"常驻整层按 AMBIENT_OPACITY 合成：{slot}"

    taken = slot["taken"]
    assert taken["plays"] == 1 and taken["seats"] == [0], "记录 / 时间线保留（等回落）"
    assert taken["visible"] is False, "更晚的幽思境接走常驻单槽"
    assert taken["canvas"] is False and taken["layer"] is None, "鸷烈境常驻整层不画（画布摘掉）"
    assert slot["takenNodes"] == 0, "不带画布留在层里"

    back = slot["back"]
    assert back["visible"] is True and back["canvas"] is True
    assert back["layer"] == "t-zhelie-veil", "幽思境退掉 / 鸷烈境再成为最新 ⇒ 常驻画回"
    assert slot["backNodes"] == 1

    opening = zhelie_fx_probe["openingSlot"]
    assert opening["before"]["opening"] == 1 and opening["before"]["visible"] is True
    assert opening["overturned"]["visible"] is False
    assert opening["overturned"]["opening"] == 1, "开场不受单槽限制，继续播"
    assert opening["openingDraws"] > 0, "反超后开场帧仍在画"
    after = opening["after"]
    assert after["opening"] == 0 and after["ambient"] == 1
    assert after["visible"] is False and after["canvas"] is False, "开场播到 ambient 后让位（整层不画）"
    assert opening["canvases"] == 0


# ---------------------------------------------------------------------------
# doudizhu 票 09：开局页 3 人 = 斗地主模式的 5 选 1（spec §3.2–3.3 + 用户验收 2026-12 两轮）
#
# 归属判据两段：
#   1. 静态形状：5 选 1 走开局页唯一的 `panelOpen` 调用点（`openLobbyWindow`）；窗用 L 档 +
#      `[data-dialog="doudizhu-pick"]` 的 1240×760 dsu 覆盖（用户验收 2「大一点」）；候选卡只留
#      立绘 + 最小元数据（`heroVersionById` / `lobbyPortraitBox`），技能全文住网格里那一个共享
#      宽详情 `#doudizhu-detail`（`doudizhuDetailRender`，`lobbySkillSegments`，绝对定位 +
#      `pointer-events: none`、宽 800 dsu、无 overflow/max-height —— 不撑大窗、不出滑块、允许出框）；
#      窗里明示**玩家自己的身份**（`你的身份：地主 / 农民`，读候选拍回包的 `identities` +
#      `human_seat`；身份全员明置）；
#   2. 真 `lobby.js` 探针（node:vm + 最小 DOM 垫片 + 假 `post`）：3 人开局先打候选拍、
#      **不建局**；点一格才 `POST /api/sessions`（带 `chosen_hero` + 候选拍的种子）；
#      取消只回开局页（零建局请求）；卡面不铺技能描述，悬停 / 聚焦一格时那一个共享详情才有全文。
# ---------------------------------------------------------------------------


def test_the_doudizhu_five_pick_chooser_rides_the_shared_panel_window() -> None:
    """5 选 1 的形状归属（spec §3.3 + 用户验收 2）：大窗 + 五格立绘卡 + 窗内共享宽详情。

    - 面板窗走开局页唯一的 `panelOpen` 调用点（`openLobbyWindow` 的现拼规格），不新造第二套模态；
      窗用 `L` 档并加 `[data-dialog="doudizhu-pick"]` 的 `1240 × 760 dsu` 覆盖（用户验收 2：
      「选武将界面大一点」），五张立绘卡并排；
    - 候选卡只留立绘 + 最小元数据（**不铺技能描述**）；技能全文住网格里那**一个共享宽详情**
      `#doudizhu-detail`（`doudizhuDetailRender` / `doudizhuDetailShow` / `doudizhuDetailHide`，
      悬停 / 聚焦一格由 `lobby.js` 填内容），内容仍是 `/api/heroes` 的 `skills[]` 服务端分段
      （不新开数据通道）；
    - 详情是**真浮层**：`.doudizhu-detail` `position: absolute`（出流）+ `pointer-events: none`
      + 宽 `800 dsu`，不带 `overflow` / `max-height`（不滚、不分页）；父层 `overflow: visible`
      且窗尺寸固定 ⇒ **不撑大窗 / 不改窗大小 / 不出滑块**，浮层长了**允许出框**；
    - 窗里明示**玩家自己的身份**（`你的身份：地主 / 农民`，读候选拍回包的 `identities` +
      `human_seat`；身份全员明置，spec §1.1），不印座位号、不泄 `landlord_seat`。
    """
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    assert lobby_js.count("panelOpen(") == 1, (
        "5 选 1 不新造第二套模态：`panelOpen` 仍只有 `openLobbyWindow` 一个调用点"
    )

    chooser = _js_function(lobby_js, "openDoudizhuChooser")
    assert "openLobbyWindow(" in chooser, "5 选 1 走开局页现有的面板窗（单槽位不叠）"
    assert "doudizhu-pick" in chooser or "DOUDIZHU_PICK_DIALOG" in chooser
    assert 'size: "L"' in chooser, "用户验收 2：候选窗不再用 M 档，改用 L 档（外加 1240×760 覆盖）"
    assert "取消" in chooser, "5 选 1 要有取消动作（回开局页，不建局）"
    assert "doudizhuChooserCard(" in chooser, "五格候选各造一张卡"
    assert "你的身份" in chooser, "候选窗要明示玩家自己的身份（用户验收：地主 / 农民）"
    assert "doudizhuMyIdentityLabel(" in chooser, "身份标签从候选拍回包派生（不另猜）"
    assert "doudizhu-detail" in chooser, "窗里要放那一个共享宽详情节点（不每格各造）"
    assert "choices.appendChild(detail)" in chooser, "共享详情住在候选网格里"
    assert "data-pop" not in chooser, "旧的左右展开机制已撤（共享宽详情居中盖在网格上）"
    assert "landlord_seat" not in chooser, "候选窗不印地主席位号（只报自己这一边）"

    identity = _js_function(lobby_js, "doudizhuMyIdentityLabel")
    assert '"enemy"' in identity and "地主" in identity, "敌（地主）→ 地主"
    assert '"ally"' in identity and "农民" in identity, "友（农民）→ 农民"
    assert "identities" in identity and "human_seat" in identity, (
        "身份标签读候选拍回包的 `identities` + `human_seat`（全员明置，不是泄露）"
    )

    card = _js_function(lobby_js, "doudizhuChooserCard")
    for needle in ("heroVersionById(", "lobbyPortraitBox(", "doudizhuDetailShow(", "doudizhuDetailHide("):
        assert needle in card, f"候选卡只留立绘 + 悬停详情，缺 `{needle}`"
    assert "mouseenter" in card and "focus" in card, "悬停 / 键盘聚焦都要出详情"
    assert "data-hero-id" in card, "每格带 `data-hero-id`（版本 id）"
    assert "doudizhuChooseHero(" in card, "点一格 = 提交（没有第二步确认）"
    assert "lobbySkillSegments(" not in card and '"sd"' not in card, (
        "候选卡本体不铺技能描述（技能全文只在共享宽详情里）"
    )
    assert "doudizhuChoicePopup(" not in card, "旧的每格一个浮层已撤（改成窗内共享节点）"

    detail = _js_function(lobby_js, "doudizhuDetailRender")
    for needle in ("lobbySkillSegments(", "version.skills", "doudizhu-detail-name"):
        assert needle in detail, f"共享宽详情要装 `/api/heroes` 的技能全文：缺 `{needle}`"
    show = _js_function(lobby_js, "doudizhuDetailShow")
    assert "$(\"doudizhu-detail\")" in show and "hidden = false" in show, (
        "悬停 / 聚焦一格 ⇒ 填内容并去掉 hidden"
    )
    hide = _js_function(lobby_js, "doudizhuDetailHide")
    assert "$(\"doudizhu-detail\")" in hide and "hidden = true" in hide, "移开 / 失焦 ⇒ 收起"

    portrait = _js_function(lobby_js, "lobbyPortraitBox")
    assert "fillPortraitBox(" in portrait, (
        "首页与 5 选 1 共用 lobby.js 唯一的 `fillPortraitBox` 调用点（「造图两处」清单不破）"
    )
    assert lobby_js.count("fillPortraitBox(") == 1, "`fillPortraitBox` 在 lobby.js 只许一处"

    submit = _js_function(lobby_js, "doudizhuChooseHero")
    assert '"/api/sessions"' in submit, "只有点中候选才建局"
    assert "chosen_hero" in submit
    assert "startSessionView(" in submit

    cancel = _js_function(lobby_js, "doudizhuCancelPick")
    assert "panelClose(" in cancel, "取消要收起面板窗"
    assert "doudizhuPending = null" in cancel, "取消把待提交候选作废"
    assert "/api/sessions" not in cancel and "startSessionView" not in cancel, (
        "取消不许建局（一个会话都不建）"
    )

    draft = _js_function(lobby_js, "startDoudizhuDraft")
    assert '"/api/doudizhu/draft"' in draft, "候选拍打 `POST /api/doudizhu/draft`"
    assert "/api/sessions" not in draft and "startSessionView" not in draft, (
        "候选拍只抽签：5 选 1 之前不建局"
    )

    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".doudizhu-choices" in css and ".doudizhu-choice" in css, (
        "五格候选的版式样式住 `style.css`（窗住在 `<main>` 之外，前缀不带 `.design-canvas`）"
    )
    assert ".doudizhu-pick-identity" in css, "身份那一行的样式要住 style.css"
    window_rule = css.split('.script-confirm[data-dialog="doudizhu-pick"] .pw {', 1)[1].split(
        "}", 1
    )[0]
    assert "width: calc(1240 * var(--dsu))" in window_rule, (
        "用户验收 2：候选窗固定 1240 dsu 宽（比 L 档 1180 还宽）"
    )
    assert "height: calc(760 * var(--dsu))" in window_rule, "候选窗固定 760 dsu 高（比 L 档 700 高）"
    assert "overflow: visible" in window_rule, "浮层允许出框（用户追加）：窗不裁它"
    assert '.script-confirm[data-dialog="doudizhu-pick"] .pw-body { overflow: visible; }' in css, (
        "正文不滚（不出现横向 / 纵向滑块）；浮层出流，不撑大窗"
    )
    assert "position: relative" in css.split(".doudizhu-choices {", 1)[1].split("}", 1)[0], (
        "共享详情以候选网格为定位锚（absolute）"
    )
    detail_rule = css.split(".doudizhu-detail {", 1)[1].split("}", 1)[0]
    assert "position: absolute" in detail_rule, "详情是出流的真浮层（不改窗大小 / 不出滑块）"
    assert "pointer-events: none" in detail_rule, "浮层不吸指针（悬停 / 点击仍落在卡上）"
    assert "width: calc(800 * var(--dsu))" in detail_rule, (
        "用户验收 2：详情浮层放宽到 800 dsu（约窗宽三分之二，长描述按自然行长折行）"
    )
    assert "overflow" not in detail_rule and "max-height" not in detail_rule, (
        "浮层不许带 overflow / max-height（不分页、不滚）"
    )
    assert "overflow: auto" not in css.split(".doudizhu-picker {", 1)[0].split("/* 斗地主 5 选 1")[-1], (
        "5 选 1 那一块 CSS 里不许有滚动条样式"
    )
    assert ".doudizhu-detail-name" in css and ".doudizhu-detail .sd" in css, (
        "共享宽详情的名字 / 描述样式要住 style.css"
    )
    assert ".doudizhu-choice-pop" not in css and ".doudizhu-choice-pop" not in lobby_js, (
        "旧的每格浮层 `.doudizhu-choice-pop` 已撤"
    )
    assert "data-pop" not in css and "data-pop" not in lobby_js, (
        "旧的 `data-pop` 左右展开机制已撤（共享宽详情居中）"
    )


_DOUDIZHU_PICK_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* doudizhu 票 09 / spec §3.2–3.3：真 `lobby.js` 的 3 人开局流程（5 选 1 两拍）。
 *
 * 最小 DOM 垫片：节点只记 children / attrs / listeners / textContent；`post` 按路径回假
 * 回包并记账；`panelOpen` 只收 spec（5 选 1 的面板规格）。**不加载其它前端脚本**：
 * `lobby.js` 依赖的 `fillPortraitBox` / `portraitEntryFor` / `skillTipHost` 用最小桩，
 * 于是"哪一步发了什么请求 / 建了几个局"就是这次流程的全部事实。
 */
const dynamicIds = new Map();
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    hidden: false,
    children: [],
    attrs: {},
    listeners: {},
    classList: {
      add(...names) { for (const n of names) el.className = `${el.className} ${n}`.trim(); },
      remove() {},
      contains(name) { return String(el.className).split(/\s+/).includes(name); },
      toggle() {},
    },
    appendChild(child) { el.children.push(child); child.parentNode = el; return child; },
    setAttribute(name, value) {
      el.attrs[name] = String(value);
      if (name === "id") el.id = String(value);
    },
    getAttribute(name) { return el.attrs[name]; },
    removeAttribute(name) { delete el.attrs[name]; },
    addEventListener(name, fn) { (el.listeners[name] = el.listeners[name] || []).push(fn); },
    trigger(name) {
      let out = null;
      for (const fn of el.listeners[name] || []) out = fn({ preventDefault() {} });
      return out;
    },
    click() { return el.trigger("click"); },
  };
  // 动态 id（`el.id = ...`）也登记进 `$()` 的查找表（`lobby.js` 用 `$("doudizhu-detail")` 找共享详情）。
  let id = "";
  Object.defineProperty(el, "id", {
    get() { return id; },
    set(value) {
      id = String(value || "");
      if (id) dynamicIds.set(id, el);
    },
  });
  // `innerHTML = ""` 要真的清空 children（`doudizhuDetailRender` 每次从空开始填）。
  let html = "";
  Object.defineProperty(el, "innerHTML", {
    get() { return html; },
    set(value) {
      html = String(value || "");
      if (!html) el.children.length = 0;
    },
  });
  return el;
}
const walk = (root, out = []) => {
  for (const child of (root && root.children) || []) {
    out.push(child);
    walk(child, out);
  }
  return out;
};
const textOf = (node) => {
  if (!node) return "";
  if (node.children && node.children.length) return node.children.map(textOf).join("");
  return String(node.textContent || "");
};

const catalog = [
  { true_name: "甲", versions: [{
    id: "a1", name: "甲将", version: "standard", kingdom: "wei", hp: 4, hp_max: 4,
    skills: [{ id: "s.a1", name: "甲技", description: "甲的技能全文",
      description_segments: [{ kind: "text", text: "甲的技能全文" }] }],
  }] },
  { true_name: "乙", versions: [{ id: "b1", name: "乙将", kingdom: "shu", hp: 3, hp_max: 3, skills: [] }] },
  { true_name: "丙", versions: [{ id: "c1", name: "丙将", kingdom: "wu", hp: 4, hp_max: 4, skills: [] }] },
  { true_name: "丁", versions: [{ id: "d1", name: "丁将", kingdom: "qun", hp: 4, hp_max: 4, skills: [] }] },
  { true_name: "戊", versions: [{ id: "e1", name: "戊将", kingdom: "shen", hp: 5, hp_max: 5, skills: [] }] },
  // 两个 AI 位真名也在目录里：3 人的 `5+1+1` 客户端门要可用真名 ≥ 7（5 候选 + 2 AI）。
  { true_name: "己", versions: [{ id: "f1", name: "己将", kingdom: "wei", hp: 4, hp_max: 4, skills: [] }] },
  { true_name: "庚", versions: [{ id: "g1", name: "庚将", kingdom: "shu", hp: 4, hp_max: 4, skills: [] }] },
];
const candidates = ["a1", "b1", "c1", "d1", "e1"];
const draft = {
  seed: 424242, player_count: 3, human_seat: 0, landlord_seat: 2,
  identities: ["ally", "ally", "enemy"], candidates, ai_heroes: ["f1", "g1"],
};

const form = {
  "in-players": { value: "3" },
  "in-ai": { value: "random" },
  "in-seat": { value: "0" },
  "in-timeout": { value: "0" },
  "in-seed": { value: "" },
  "in-deck-profile": { value: "standard_ex_160" },
  "in-pointjiang": { checked: false },
  "in-my-hero": { value: "", disabled: false },
  "lobby-hint": { textContent: "" },
};
const calls = [];
const portraits = [];
let sessionView = null;
let panelSpec = null;
let panelClosed = 0;

const context = vm.createContext({
  console,
  // `$()` 也认 `dynamicIds`：共享宽详情是运行时造出来的动态节点（`#doudizhu-detail`）。
  $: (id) => form[id] || dynamicIds.get(id) || null,
  state: {
    heroCatalog: catalog,
    heroPools: { slots: [[]], active: 0, selected: 0 },
    portraits: {},
  },
  document: {
    addEventListener() {},
    createElement: makeEl,
    createTextNode: (text) => ({ textContent: String(text) }),
  },
  post: async (path, payload) => {
    calls.push({ path, payload: JSON.parse(JSON.stringify(payload || {})) });
    if (path === "/api/doudizhu/draft") return { ...draft };
    if (path === "/api/sessions") return { session_id: "s1", player_count: 3, seed: payload.seed };
    throw new Error(`unexpected POST ${path}`);
  },
  startSessionView: (body) => { sessionView = body; return body; },
  panelOpen: (spec) => { panelSpec = spec; return spec.actions || []; },
  panelClose: () => { panelClosed += 1; return null; },
  fillPortraitBox: (box, name, cls) => {
    if (box) { box.className = cls; box.setAttribute("data-portrait", String(name || "")); }
    portraits.push(String(name || ""));
    return null;
  },
  portraitEntryFor: () => null,
  skillTipHost: () => null,
});
context.globalThis = context;
vm.runInContext(readFileSync("tools/sgs_web/static/lobby.js", "utf8"), context, {
  filename: "lobby.js",
});

const run = async () => {
  await context.startGame({ preventDefault() {} });
  const afterDraft = {
    calls: calls.map((call) => ({ path: call.path, payload: call.payload })),
    sessionCalls: calls.filter((call) => call.path === "/api/sessions").length,
    sessionView: sessionView ? { session_id: sessionView.session_id } : null,
    panelDialog: panelSpec ? panelSpec.dialog : null,
    panelHint: panelSpec ? panelSpec.hint : null,
    actions: panelSpec ? (panelSpec.actions || []).map((a) => a.label) : [],
  };
  const body = panelSpec && panelSpec.body ? panelSpec.body[0] : null;
  const pickHintNode = walk(body).find((node) => node.id === "doudizhu-pick-hint");
  afterDraft.pickHint = pickHintNode ? textOf(pickHintNode) : "";
  const pickIdentityNode = walk(body).find((node) => node.id === "doudizhu-pick-identity");
  afterDraft.pickIdentity = pickIdentityNode ? textOf(pickIdentityNode) : "";
  afterDraft.identityBySide = {
    ally: context.doudizhuMyIdentityLabel({ human_seat: 0, identities: ["ally", "ally", "enemy"] }),
    enemy: context.doudizhuMyIdentityLabel({ human_seat: 2, identities: ["ally", "ally", "enemy"] }),
  };
  const cards = walk(body).filter((node) => node.attrs && node.attrs["data-hero-id"]);
  const choicesNode = walk(body).find(
    (node) => String(node.className || "").split(/\s+/).includes("doudizhu-choices"),
  );
  const detail = dynamicIds.get("doudizhu-detail") || null;
  const cardInfo = cards.map((node) => ({
    id: node.attrs["data-hero-id"],
    ownText: textOf(node),
    hasDetail: walk(node).some((child) => child.id === "doudizhu-detail"),
    portrait: (walk(node).find((child) => child.attrs && child.attrs["data-portrait"]) || { attrs: {} })
      .attrs["data-portrait"] || "",
  }));
  // 悬停 / 聚焦一格 ⇒ 窗内那**一个**共享宽详情填内容并去掉 hidden；移开 / 失焦 ⇒ 收起。
  const detailInfo = {
    exists: Boolean(detail),
    parentIsGrid: Boolean(detail && choicesNode && detail.parentNode === choicesNode),
    choicesChildren: choicesNode ? choicesNode.children.length : 0,
    hiddenBefore: detail ? detail.hidden === true : null,
  };
  cards[0].trigger("mouseenter");
  detailInfo.hoverText = detail ? textOf(detail) : "";
  detailInfo.hiddenOnHover = detail ? detail.hidden === true : null;
  cards[0].trigger("mouseleave");
  detailInfo.hiddenAfterLeave = detail ? detail.hidden === true : null;
  cards[3].trigger("focus");
  detailInfo.focusText = detail ? textOf(detail) : "";
  detailInfo.hiddenOnFocus = detail ? detail.hidden === true : null;
  cards[3].trigger("blur");
  detailInfo.hiddenAfterBlur = detail ? detail.hidden === true : null;
  const picked = cards[2] ? cards[2].attrs["data-hero-id"] : null;
  await cards[2].click();
  const afterPick = {
    calls: calls.filter((call) => call.path === "/api/sessions").map((call) => call.payload),
    sessionView: sessionView ? { session_id: sessionView.session_id } : null,
    panelClosed,
    lobbyHint: form["lobby-hint"].textContent,
  };

  // 第二轮：再开一次 5 选 1，点「取消」——零建局请求、会话视图不变。
  sessionView = null;
  calls.length = 0;
  panelSpec = null;
  panelClosed = 0;
  form["in-seed"].value = "777";
  await context.startGame({ preventDefault() {} });
  const cancelAction = (panelSpec.actions || []).find((action) => action.label === "取消");
  await cancelAction.run();
  const afterCancel = {
    calls: calls.map((call) => call.path),
    sessionView,
    panelClosed,
    lobbyHint: form["lobby-hint"].textContent,
    seedSent: calls.find((call) => call.path === "/api/doudizhu/draft").payload.seed,
  };
  return { afterDraft, cardInfo, detailInfo, picked, afterPick, afterCancel };
};

run().then((result) => {
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
"""


def _doudizhu_pick_probe() -> dict:
    """跑真 `lobby.js` 的 3 人开局 / 5 选 1 / 取消流程（node 探针）。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "doudizhu_pick_probe.mjs"
        probe.write_text(_DOUDIZHU_PICK_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"5 选 1 探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_doudizhu_five_pick_flow_drafts_first_and_builds_only_on_a_pick() -> None:
    """真 `lobby.js`：3 人开局先候选拍（不建局）→ 弹 5 选 1 → 点一格才建局；取消不建局。

    - 候选拍的请求体 = 开局表单（`player_count=3`、空的 `seed`、`my_hero`、`banned_heroes`、
      牌堆档位）；回包里的种子要回填进提交拍（两拍同一粒种子）；
    - 面板窗的正文里 5 格候选 = 回包的 5 个版本（顺序照回包：点将的首位留在首位），每格
      只画 `/api/heroes` 的立绘 + 名字 / 势力 / 体力，**卡里不铺技能描述**；技能全文在网格里
      那一个共享宽详情 `#doudizhu-detail`（悬停 / 聚焦一格才填内容并去掉 `hidden`，移开 /
      失焦收起）；
    - 窗里明示**玩家自己的身份**（候选拍回包的 `identities[human_seat]`：此处 `ally` ⇒
      `你的身份：农民`；`enemy` ⇒ `地主`；身份全员明置，spec §1.1）；
    - 点一格 = 一条 `POST /api/sessions`（带 `chosen_hero` + 候选拍的 `seed`）→ 进牌桌；
    - 取消 = 零建局请求、候选作废、面板收起。
    """
    seen = _doudizhu_pick_probe()

    after_draft = seen["afterDraft"]
    assert [call["path"] for call in after_draft["calls"]] == ["/api/doudizhu/draft"], (
        "第一拍只能是一条候选拍：5 选 1 之前一个会话都不许建"
    )
    assert after_draft["sessionCalls"] == 0 and after_draft["sessionView"] is None
    draft_payload = after_draft["calls"][0]["payload"]
    assert draft_payload["player_count"] == 3
    assert draft_payload["seed"] is None, "种子留空 ⇒ 候选拍现生成（回包带回来）"
    assert draft_payload["my_hero"] is None and draft_payload["banned_heroes"] == []
    assert draft_payload["deck_profile"] == "standard_ex_160"
    assert after_draft["panelDialog"] == "doudizhu-pick"
    assert after_draft["panelHint"] == "你的身份：农民 · 候选 5 名", (
        "窗头报「自己的身份 + 候选数」（用户验收：候选窗里看得到自己站哪边；不印座位号）"
    )
    assert "你的身份：农民" in after_draft["pickIdentity"], "正文里同样明示玩家自己的身份"
    assert after_draft["identityBySide"] == {"ally": "农民", "enemy": "地主"}, (
        "身份标签读候选拍回包的 identities + human_seat（敌 = 地主、友 = 农民）"
    )
    assert "座位" not in str(after_draft["panelHint"]), "不印地主席位号（只报自己这一边）"
    assert "5 选 1" in after_draft["pickHint"], "窗里的提示行照 3 选 1 的样子写明 5 选 1"
    assert after_draft["actions"] == ["取消"], "5 选 1 只有一个取消动作（点候选即提交）"

    cards = seen["cardInfo"]
    assert [card["id"] for card in cards] == ["a1", "b1", "c1", "d1", "e1"], (
        "五格 = 候选拍回包的 5 个版本（点将的首位保留）"
    )
    assert cards[0]["portrait"] == "甲将", "每格用 /api/heroes 的名字调立绘"
    assert "甲将" in cards[0]["ownText"] and "4 / 4 体力" in cards[0]["ownText"], (
        "卡面只留立绘 + 名字 / 势力 / 体力（/api/heroes 的展示面）"
    )
    assert "甲技" not in cards[0]["ownText"] and "甲的技能全文" not in cards[0]["ownText"], (
        "用户验收 2：候选卡本体不铺技能描述（技能全文只在共享宽详情里）"
    )
    assert all(card["hasDetail"] is False for card in cards), (
        "浮层不再是每格一个孩子（窗内只有那一个共享详情节点）"
    )

    detail = seen["detailInfo"]
    assert detail["exists"], "窗里要有那一个共享宽详情节点 #doudizhu-detail"
    assert detail["parentIsGrid"], "共享详情住在候选网格里（CSS 以它为定位锚）"
    assert detail["choicesChildren"] == 6, "网格里 = 5 张候选卡 + 1 个共享详情"
    assert detail["hiddenBefore"] is True, "没悬停时详情默认收起（hidden）"
    assert detail["hiddenOnHover"] is False, "悬停一格 ⇒ 共享详情打开"
    assert "甲技" in detail["hoverText"] and "甲的技能全文" in detail["hoverText"], (
        "悬停详情装 /api/heroes 的技能全文（名字 + 描述）"
    )
    assert "甲将" in detail["hoverText"], "悬停详情带武将名"
    assert detail["hiddenAfterLeave"] is True, "移开 ⇒ 详情收起"
    assert detail["hiddenOnFocus"] is False, "键盘聚焦一格也打开同一份共享详情"
    assert "丁将" in detail["focusText"] and "甲的技能全文" not in detail["focusText"], (
        "聚焦另一格 ⇒ 共享详情换人（只讲这一格）"
    )
    assert detail["hiddenAfterBlur"] is True, "失焦 ⇒ 详情收起"

    picked = seen["picked"]
    after_pick = seen["afterPick"]
    assert len(after_pick["calls"]) == 1, "点一格 = 一条建局请求"
    submit = after_pick["calls"][0]
    assert submit["chosen_hero"] == picked == "c1", "提交的是点中的那一个版本"
    assert submit["seed"] == 424242, "提交拍带候选拍返回的同一粒种子"
    assert submit["player_count"] == 3 and submit["my_hero"] is None
    assert after_pick["sessionView"] == {"session_id": "s1"}, "建局成功才上牌桌"
    assert after_pick["panelClosed"] == 1, "上牌桌前收掉 5 选 1 的窗"

    after_cancel = seen["afterCancel"]
    assert after_cancel["calls"] == ["/api/doudizhu/draft"], "取消只可能有一条候选拍"
    assert after_cancel["sessionView"] is None, "取消不建局"
    assert after_cancel["panelClosed"] == 1, "取消收起面板窗"
    assert "取消" in after_cancel["lobbyHint"] and "没有建局" in after_cancel["lobbyHint"]
    assert after_cancel["seedSent"] == 777, "表单里填的种子照旧送进候选拍"


# ======================= battle-letter-fx（票 01 / 02）战斗字效 =======================
# 开战 / 大捷 / 惜败三幕（原型 `wei/outputs` 那套）接进牌桌：三份脚本上清单、一层 z 23 的
# 透明画布、开战钉「开局批」、结局钉 `game_end` 记录（本地座位在 `winners` 里才大捷）、
# 淡出之后给**终局出口**（面板窗 `battle-end`；剧本战斗只有「返回棋盘」）。
# **只钉结构**——版式 / 节奏 / 观感由窗口卡人验（AGENTS.md §流程 5）。

_LETTER_FX_JS = STATIC_DIR / "letter-fx.js"
_LETTER_SFX_JS = STATIC_DIR / "sfx-letter-fx.js"
_LETTER_SFX_TRACKS = {
    "start": "media/kaizhan.wav",
    "win": "media/dajie.wav",
    "lose": "media/xibai.wav",
}


def test_the_three_letter_fx_scripts_are_listed_in_order_before_the_sfx_ui() -> None:
    srcs = _script_srcs()
    for name in ("sgs-letter-fx.js", "letter-fx.js", "sfx-letter-fx.js"):
        assert name in srcs, f"战斗字效的脚本 {name} 不在页面清单里"
        assert (STATIC_DIR / name).is_file(), f"{name} 不在 static/ 下"
    assert srcs.index("sgs-letter-fx.js") < srcs.index("letter-fx.js"), (
        "画面本体要先于排播脚本加载（排播载入时就读 `SGSLetterFX.warmup`）"
    )
    assert srcs.index("letter-fx.js") < srcs.index("sfx-ui.js"), (
        "排播要排在 sfx-ui.js 之前（后者在同一手势里惰性建那一路音效）"
    )
    assert srcs.index("sfx-letter-fx.js") < srcs.index("sfx-ui.js"), (
        "三幕音轨模块要排在 sfx-ui.js 之前（`letterSfxEnsure` 按名字取它）"
    )


def test_the_letter_fx_layer_sits_above_the_fx_layers_and_below_the_preview() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    table_start = html.index('id="view-table"')
    replay_start = html.index('id="view-replay"')
    inside = html[table_start:replay_start]
    assert 'id="t-letter-fx"' in inside, "牌桌视图里缺少战斗字效层的挂载点"
    tag_match = re.search(r'<div\b[^>]*\bid="t-letter-fx"[^>]*>', inside)
    assert tag_match is not None, "找不到 `#t-letter-fx` 那个 div"
    tag = tag_match.group(0)
    assert "letter-fx-layer" in tag, f"层要带 `letter-fx-layer` 类：{tag}"
    assert not re.search(r"(?<![-\w])hidden\b", tag), f"层是常驻空 div（不给 hidden）：{tag}"

    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    layer_rule = re.search(r"\.letter-fx-layer\s*\{[^}]*\}", css, re.S)
    assert layer_rule is not None, "style.css 缺 `.letter-fx-layer` 的层规则"
    body = layer_rule.group(0)
    assert "z-index: 23;" in body, "战斗字效层要压在所有演出层（19）与魔境（21 / 22）之上：z 23"
    assert "pointer-events: none;" in body, "字效不阻断操作：层不吃指针"
    assert "inset: 0;" in body and "overflow: hidden;" in body, "层铺满牌桌壳、裁在壳内"

    canvas_rule = re.search(r"\.letter-fx-layer\s+canvas\s*\{[^}]*\}", css, re.S)
    assert canvas_rule is not None, "style.css 缺 `.letter-fx-layer canvas` 的几何规则"
    geo = canvas_rule.group(0)
    assert "width: 39%;" in geo and "left: 50%;" in geo and "top: 44.5%;" in geo, (
        f"字效几何照原型（壳宽 39% / 水平居中 / 垂直 44.5%）：{geo}"
    )
    assert "translate(-50%, -50%)" in geo, "原型 `#fx` 用 translate(-50%, -50%) 居中"


def test_letter_fx_is_a_pure_show_that_lands_on_the_opening_batch_and_game_end() -> None:
    source = _strip_js_comments(_LETTER_FX_JS.read_text(encoding="utf-8"))
    assert "registerPlaybackHold" not in source and "queuePlaybackHold" not in source, (
        "战斗字效是纯演出：不占记录流、不登记回放等待"
    )
    for name in ("letterFxPlay", "letterFxGameEnd", "letterFxSync", "clearLetterFx"):
        assert re.search(rf"^function {name}\(", source, re.M), f"letter-fx.js 缺 {name}()"

    session = _strip_js_comments((STATIC_DIR / "session.js").read_text(encoding="utf-8"))
    apply_view = _js_function(session, "applyView")
    assert 'letterFxPlay("start")' in apply_view, "「开战」必须钉在 applyView 的开局批那一拍"
    assert apply_view.index("if (opening) {") < apply_view.index('letterFxPlay("start")'), (
        "开战只在 opening 分支里放（换会话 + 带 header 记录）"
    )
    step = _js_function(session, "stepPlayback")
    assert "letterFxGameEnd(record)" in step, "结局字效要挂在 game_end 记录那一步"
    assert step.index("fireVictoryVoice(record)") < step.index("letterFxGameEnd(record)"), (
        "结局字效紧挨「胜利」语音那一行（同一份判据、同一拍）"
    )
    commit = _js_function(session, "commitView")
    assert "clearLetterFx()" in commit, "换局要清场（字效 + 终局出口）"
    assert "letterFxSync(body)" in commit, "终局出口按 `finished` 兜底（没有字效在播就立刻开）"
    core = _strip_js_comments((STATIC_DIR / "core.js").read_text(encoding="utf-8"))
    assert "clearLetterFx()" in _js_function(core, "show"), "切走牌桌页要清场"

    game_end = _js_function(source, "letterFxGameEnd")
    assert 'record.kind !== "game_end"' in game_end, "判据只认 game_end 记录（不按 finished 补播字效）"
    assert 'winners.includes(seat) ? "win" : "lose"' in game_end, (
        "主视角在获胜方里（含已阵亡者）→ 大捷，其余（含平局）→ 惜败"
    )
    assert "local_seat" not in game_end and "alive" not in game_end, (
        "判据只看本地座位在不在 winners 里，不看本人是否存活"
    )


def test_letter_fx_visual_finish_does_not_cut_off_the_audio() -> None:
    """画面收场 ≠ 收声：三幕 wav 比画面 `clear` 长，画面淡出完时音轨必须继续播。

    用户 2026-12-22 报障：开战 / 大捷 / 惜败的声音被画面计时器截断。根因是
    `letterFxFinish → letterFxStop()` 顺手调了 `letterSfxStop()`；这里钉住只有
    **换幕 / 换局** 才收声，画面自然收场不收声。
    """
    source = _strip_js_comments(_LETTER_FX_JS.read_text(encoding="utf-8"))
    stop = _js_function(source, "letterFxStop")
    assert "letterSfxStop" not in stop, "letterFxStop 只清画面，不能再收声"
    finish = _js_function(source, "letterFxFinish")
    assert "letterFxStopSound" not in finish, "画面自然收场不收声"
    assert "letterFxStop()" in finish, "画面收场仍要清画布 / 计时器"
    clear = _js_function(source, "clearLetterFx")
    assert "letterFxStopSound" in clear, "换局 / 离桌必须收声"
    play = _js_function(source, "letterFxPlay")
    assert "letterFxStopSound" in play, "换幕前必须收掉上一幕的声音"
    assert "letterSfxPlay(kind)" in play, "新一幕照常起声"


def test_the_terminal_exit_is_a_battle_end_panel_with_only_the_board_for_script_battles() -> None:
    source = _strip_js_comments(_LETTER_FX_JS.read_text(encoding="utf-8"))
    assert 'LETTER_FX_EXIT_DIALOG = "battle-end"' in source, (
        "终局出口那一面的 `data-dialog` 值必须是 battle-end"
    )
    open_exit = _js_function(source, "letterFxOpenExit")
    assert "dismissible: false" in open_exit, "终局出口是强制选择面：不画关闭键"
    assert "body: []" in open_exit and "title: \"\"" in open_exit, "面板不写正文、标题留空"
    actions = _js_function(source, "letterFxExitActions")
    labels = (
        ("返回棋盘", "letterFxExitToBoard"),
        ("新开一局", "letterFxExitNewGame"),
        ("返回开局", "letterFxExitToLobby"),
    )
    for label, handler in labels:
        assert f'label: "{label}"' in actions, f"终局出口缺「{label}」"
        assert re.search(rf"^function {handler}\(", source, re.M), f"缺 {handler}()"
    assert actions.index('"返回棋盘"') < actions.index('"新开一局"'), (
        "剧本战斗那一支（只有「返回棋盘」）要排在普通对战之前"
    )
    lobby = _js_function(source, "letterFxExitToLobby")
    assert 'show("lobby")' in lobby, "「返回开局」= 回开局页（与顶栏「开局」同一条路）"
    board = _js_function(source, "letterFxExitToBoard")
    assert "scriptBattleReturnToBoard()" in board, "「返回棋盘」走剧本既有的那一条（含结算）"

    lobby_js = _strip_js_comments((STATIC_DIR / "lobby.js").read_text(encoding="utf-8"))
    start = _js_function(lobby_js, "startGame")
    assert "event && typeof event.preventDefault" in start, (
        "startGame 要能不传事件（终局出口的「新开一局」直接调它）"
    )
    assert "return blocked" in start and "return `建局失败" in start, (
        "建局失败要把原因**返回**给调用方（终局出口写进面板脚注，不静默）"
    )
    loadout = _strip_js_comments((STATIC_DIR / "script-loadout.js").read_text(encoding="utf-8"))
    sync = _js_function(loadout, "scriptBattleTableSync")
    assert "back.hidden = true;" in sync, (
        "武将块上的「回棋盘结算」恒隐藏（由终局出口面板接管）"
    )
    assert "exit.hidden = !inBattle || scriptBattleFinished(view);" in sync, (
        "「退出战斗」照旧（本轮不动它）"
    )


def test_letter_sfx_hangs_on_the_same_sfx_switch_and_ships_the_three_wavs() -> None:
    voice = (STATIC_DIR / "sfx-letter-fx.js").read_text(encoding="utf-8")
    for kind, name in _LETTER_SFX_TRACKS.items():
        assert f'"{name}"' in voice, f"三幕音轨表里缺 {kind} → {name}"
        assert (STATIC_DIR / name).is_file(), f"素材缺件：{name}"
    assert "SgsLetterSfx" in voice and "create" in voice, "模块要挂 `SgsLetterSfx.create`"
    assert "typeof global.Audio" in voice, "没有 Audio 要静默降级（node 垫片同一条路）"
    assert "if (muted) return null;" in voice, "缺省静音：关着连 Audio 都不建"

    sfx_ui = _strip_js_comments((STATIC_DIR / "sfx-ui.js").read_text(encoding="utf-8"))
    for name in ("letterSfxEnsure", "letterSfxPlay", "letterSfxStop", "letterSfxMute"):
        assert re.search(rf"^function {name}\(", sfx_ui, re.M), f"sfx-ui.js 缺 {name}()"
    assert "letterSfxEnsure();" in _js_function(sfx_ui, "damageSfxEnsureModules"), (
        "三幕音效要在同一个手势 / 开关里惰性建那一路"
    )
    assert "letterSfxMute(Boolean(muted));" in _js_function(sfx_ui, "damageSfxMute"), (
        "战斗字效跟顶栏「♪」同一个开关"
    )

    if str(REPO_ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "tools"))
    from sgs_web.serve import _CONTENT_TYPES
    assert _CONTENT_TYPES.get(".wav") == "audio/wav", (
        f"serve.py 的 _CONTENT_TYPES 必须给 .wav 一个 audio/wav：{_CONTENT_TYPES.get('.wav')}"
    )


# ---------------------------------------------------------------------------
# ai-qeval 票 08：牌桌只读观战（入口面板 / 题注条 /「继续」/ 只读门）
# ---------------------------------------------------------------------------


def test_the_table_watch_bar_and_entry_are_wired() -> None:
    """观战 UI 的静态锚：入口面板 / 题注条 /「继续」/ 只读门 / 脚本清单。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    for needle in (
        'id="btn-lobby-watch"',
        'id="watch-panel"',
        'id="watch-seed"',
        'id="watch-seq"',
        'id="watch-seat"',
        'id="watch-version"',
        'id="btn-watch-start"',
        'id="t-watch"',
        'id="t-watch-caption"',
        'id="t-watch-detail"',
        'id="t-watch-continue"',
    ):
        assert needle in html, f"index.html 缺观战 UI 锚：{needle}"
    assert "watch.js" in _script_srcs(), "index.html 脚本清单要加载 watch.js"
    lobby = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    assert re.search(r"\bwatch:\s*\{[^}]*panel:\s*\"watch-panel\"", lobby), (
        "lobby.js 的 LOBBY_WINDOWS 要有 watch 那一扇（开局页工具行「观战」键打开它）"
    )
    watch_js = (STATIC_DIR / "watch.js").read_text(encoding="utf-8")
    for name in (
        "syncWatchBar",
        "renderWatchPaused",
        "watchContinue",
        "watchStart",
        "watchBootFromQuery",
    ):
        assert re.search(rf"^(?:async )?function {name}\(", watch_js, re.M), (
            f"watch.js 缺 {name}()"
        )
    watch_start = _js_function(_strip_js_comments(watch_js), "watchStart")
    assert "Number(seed)" not in watch_start, (
        "种子是 19 位整数（超出 JS 安全整数 2^53-1）：不许 Number(seed)——那会把末几位四舍五入"
        "（11180427505710402780 → …04000）⇒ 重放出另一局、报「没有 seq 的考试点」"
    )
    assert "const key = `${seed}:${seq}:${seat}`;" in watch_start, (
        "POST /api/watch 走入口键（seed:seq:seat 的三个数字串），与报告链接同一形状"
    )
    assert 'post("/api/watch", { key, version })' in watch_start
    session_js = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    assert "state.watch = body.watch || null;" in session_js, (
        "session.js 的 applyView / commitView 要把视图的 watch 块记进 state.watch"
    )
    assert "syncWatchBar()" in session_js, "session.js 要重画题注条（提交 / 回放起止）"
    pending_js = (STATIC_DIR / "pending.js").read_text(encoding="utf-8")
    assert "renderWatchPaused" in _js_function(pending_js, "renderPending"), (
        "只读观战的询问面要在 renderPending 头部让位（不铺可点控件）"
    )
    modal_js = (STATIC_DIR / "modal.js").read_text(encoding="utf-8")
    assert "if (view && view.watch) return false;" in _js_function(
        modal_js, "selectionEnabled"
    ), "只读观战要关掉全部选择入口"
    assert "watchView" in _js_function(modal_js, "syncDialog"), "只读观战不弹询问窗"
    main_js = (STATIC_DIR / "main.js").read_text(encoding="utf-8")
    assert "watchBootFromQuery" in main_js, "启动时接上 `?watch=` URL 入口"


# ---------------------------------------------------------------------------
# bug-batch 2026q6 票 04（用户 2026-12-22）：额外手牌区（鹰视 / 借牌 / 铃）刷新滞后
# ---------------------------------------------------------------------------


def test_the_extra_hand_zone_refreshes_through_one_derived_plan_and_its_own_key() -> None:
    """额外手牌区的条目只有一个派生、指纹只认那一份计划，且与真手牌指纹解耦。

    票面根因：`handRenderKey` 只序列化真手牌 / 宽度 / `hero_zones`，没带
    `deck_top` / `borrowed_hand` / 每张牌的 `cardFace`；`renderExtraHand` 又只挂在真手牌
    重建分支里 ⇒ 只改鹰视顶牌或借牌时额外区停在旧 DOM。修法是一个**单一派生**：

    - `extraHandEntries` = `hero_zones` 的 `hand_equivalent` 区 + `deck_top` +
      `borrowed_hand`（三个显示来源只在这里出现一次）；
    - `extraHandPlan` 把条目配上 `cardFace` 现算的四态（渲染与指纹共用这一份计划）；
    - `renderExtraHand` 只画计划（不再自己读来源）；`extraHandRenderKey` 只给计划 +
      `state.playback` / pending 身份 / `state.preactivation` 做指纹（标签 / 牌面 /
      cardFace 四态都在计划里，新增显示来源只要进 `extraHandEntries` 就自动进指纹）；
    - `renderTable` 按额外区自己的 `extraRenderKey` 独立重画，并同步两份堆叠步长（额外区
      宽度会改变真手牌可用宽）；
    - 真手牌的 `handRenderKey` 不再携带额外区内容（否则额外区一变就重建整行手牌、丢悬停）。
    """
    table = _strip_js_comments(_TABLE_JS.read_text(encoding="utf-8"))

    entries = _js_function_body(table, "extraHandEntries")
    for needle in ("hero_zones", "hand_equivalent", "deck_top", "borrowed_hand"):
        assert needle in entries, (
            f"额外区条目派生必须覆盖 {needle}（三个显示来源只有这一处）：{entries}"
        )

    plan = _js_function_body(table, "extraHandPlan")
    assert "extraHandEntries(" in plan, f"额外区渲染计划必须读那份唯一派生：{plan}"
    assert "cardFace(" in plan, (
        f"每张额外牌的四态（selectable / selected / picked / slotIndex）要进计划、供指纹共用：{plan}"
    )

    render = _js_function_body(table, "renderExtraHand")
    for forbidden in ("hero_zones", "deck_top", "borrowed_hand"):
        assert forbidden not in render, (
            f"renderExtraHand 只画计划、不许再各读一份显示来源（{forbidden}）：{render}"
        )

    key = _js_function_body(table, "extraHandRenderKey")
    for needle in ("state.playback", "state.preactivation", "pendingNow", "seq"):
        assert needle in key, f"额外区指纹必须覆盖 {needle}：{key}"
    assert "JSON.stringify(plan)" in key, (
        "标签 / 每张牌内容 / cardFace 四态都随计划整体进指纹（新增来源免登记）：" + key
    )

    render_table = _js_function_body(table, "renderTable")
    for needle in (
        "extraHandPlan(view, pendingNow)",
        "extraHandRenderKey(extraPlan, pendingNow)",
        "extra.dataset.extraRenderKey",
        "renderExtraHand(extraPlan, pendingNow)",
        "applyExtraHandStack()",
        "applyHandStack()",
    ):
        assert needle in render_table, f"renderTable 缺额外区独立刷新的一环：{needle}"
    assert render_table.index("renderExtraHand(extraPlan, pendingNow)") < render_table.index(
        "applyHandStack()"
    ), "量序单向：额外区先铺好，再量真手牌可用宽"

    hand_key = _js_function_body(table, "handRenderKey")
    assert "hero_zones" not in hand_key, (
        "真手牌指纹不许再携带额外区内容（会把额外区刷新变成整行手牌重建）：" + hand_key
    )


def test_the_answer_and_watch_posts_carry_the_display_delivery_cursor() -> None:
    """`/answer` 与观战「继续」也要带 `display=<state.displaySeq>`（与 `fetchView` 对齐）。

    服务端 `serve.py:_display_after` 按**投递计数**切片；请求不带 `display` ⇒ 缺省
    `display_after=0` ⇒ 每次提交都把本局全部历史 `display_facts` 重发一遍，旧事实被挂到
    本批第一条记录重复应用。`fetchView` 已经带这个游标，缺的是 `answer.js:submitAction`
    与 `watch.js:watchContinue` 这两条手写的 POST URL。
    """
    session = _strip_js_comments((STATIC_DIR / "session.js").read_text(encoding="utf-8"))
    answer = _strip_js_comments((STATIC_DIR / "answer.js").read_text(encoding="utf-8"))
    watch = _strip_js_comments((STATIC_DIR / "watch.js").read_text(encoding="utf-8"))
    expected = "?after=${state.cursor}&logs=${state.logSeq}&display=${Number(state.displaySeq) || 0}"

    submit = _js_function(answer, "submitAction")
    assert expected in submit, (
        "普通提交 /answer 的 URL 要带显示事实投递游标（与 fetchView 同一条）：" + submit
    )
    continuing = _js_function(watch, "watchContinue")
    assert expected in continuing, (
        "观战「继续」/answer 的 URL 也要带显示事实投递游标：" + continuing
    )
    fetch_view = _js_function(session, "fetchView")
    assert "Number(state.displaySeq) || 0" in fetch_view, (
        "取增量的游标仍从 state.displaySeq 读（三处同一口径）：" + fetch_view
    )

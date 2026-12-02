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


def test_the_stage_is_a_bare_wider_card_area_without_the_action_layer() -> None:
    """用户 2026-11-30：舞台只留牌面 —— 去面板底色 / 边框 / 投影，宽 40% → 48%（一行 6 张），
    「当前动作」层与「处理中 N 张」行不再显示；两行封顶跟着卡高走（不再抄 260）。

    几何不变式（D3「不压顶座」）仍要成立：环区 = 900 − 顶栏 56 − 底栏 291 = 553；舞台中心
    67.6% × 553 = 373.8，两行上限 = 2 × 卡高 161 + 14 = 336 ⇒ 顶边 205.8 > 204（顶排座位下沿），
    刚好让得开。
    """
    stage = _css_rule(".stage-center")
    assert re.search(r"width:\s*48%", stage), (
        f"舞台宽必须是 48%（768 设计单位；一行 6 张 6×114 + 5×12 = 744 ≤ 748）：{stage}"
    )
    assert re.search(r"min-height:\s*0", stage), f"面板的 min-height 22% 已撤：{stage}"
    assert re.search(r"max-height:\s*none", stage), f"面板的 360 上限已撤：{stage}"
    assert re.search(r"overflow:\s*visible", stage), stage
    assert re.search(r"background:\s*none", stage), f"舞台不再有面板底色：{stage}"
    assert re.search(r"(?:^|;)\s*border:\s*0", stage), f"舞台不再有边框：{stage}"
    assert re.search(r"box-shadow:\s*none", stage), f"舞台不再有投影：{stage}"
    assert re.search(r"padding:\s*0", stage), stage
    assert re.search(r"top:\s*67\.6%", stage), stage

    # 「当前动作」整层 / 分隔线 / 舞台小标题 / 「处理中 N 张」行：一条规则里全部隐藏。
    hidden = [rule for rule in _css_rules() if "#t-action-layer" in rule[0]]
    assert hidden, "找不到隐藏舞台题外行的规则（#t-action-layer …）"
    selectors, body = hidden[0]
    assert re.search(r"display:\s*none", body), body
    for selector in (".stage-divider", ".stage-title", ".context"):
        assert selector in selectors, f"舞台题外行必须一起隐藏（{selector}）：{selectors}"

    card_h = re.search(r"--card-h:\s*(\d+)\s*;", _CSS_TEXT)
    assert card_h is not None, "找不到 :root 的 --card-h"
    row = _css_rule(".stage-center .processing")
    assert "var(--card-h)" in row, f"两行封顶必须跟着卡高走（不再是 260 的副本）：{row}"
    assert re.search(r"overflow-y:\s*auto", row), "超过两行必须纵向滚动，不折叠"
    assert re.search(r"align-content:\s*flex-start", row), "行从顶部排（滚动而不是把行压扁）"

    height = int(card_h.group(1))
    limit = 2 * height + 14                      # 两行卡面 + 行间距 12 + 2 余量
    center_y = 0.676 * (900 - 56 - 291)          # 900 − 顶栏 − 底栏（底栏 291 见环桌用例）
    assert center_y - limit / 2 > 16 + 188, (
        f"舞台顶边 {center_y - limit / 2:.1f} 压住了顶排座位下沿 204（D3 的几何判据）"
    )


def test_stage_lanes_have_the_four_unit_bars_and_discard_is_desaturated() -> None:
    """左侧 4 设计单位色条区分三组、弃牌降饱和；旧的金色描边已删除（D4）。"""
    bar = _css_rule(".stage-card")
    assert re.search(r"border-left:\s*calc\(4 \* var\(--dsu\)\)", bar), (
        f"舞台卡左侧必须是 4 设计单位色条，实际：{bar}"
    )
    lanes = {
        "processing": "#d9b45c",
        "showcase": "#3f8f8a",
        "discard": "#9a9188",
    }
    for lane, color in lanes.items():
        rule = _css_rule(f'.stage-card[data-stage-lane="{lane}"]')
        assert color in rule.lower(), f"{lane} 组色条必须是 {color}，实际：{rule}"
    assert re.search(
        r'\.stage-card\[data-stage-lane="discard"\][^{]*\{[^}]*saturate\(\.55\)',
        _CSS_TEXT,
    ), "弃牌组卡面必须降饱和 saturate(.55)"
    assert ".revealed-card" not in _CSS_TEXT, (
        "旧的亮牌金色描边（.revealed-card）必须删除——色条取代它，不新增角标"
    )
    assert ".fading" in _CSS_TEXT, "淡出必须有一个可断言的类（.stage-card.fading）"


def test_stage_card_fade_is_a_one_second_keyframe_animation_matching_the_js_constant() -> None:
    """D5 / D15：舞台卡淡出 1s，且必须由 @keyframes 驱动（新节点也能从 1 播到 0）。

    舞台项可能在**首次渲染时就已进入淡出**（回放缓冲 / 帧 pop 与产生它的记录同批）：
    新节点没有"opacity 1 → 0"的两个已生效计算值，`transition` 不会播放，卡面直接跳没。
    `animation` 从关键帧的 `from { opacity: 1 }` 起播，故对新建节点同样成立。

    时长常量在 `session.js:STAGE_FADE_MS`；CSS 与 JS 必须相等（D15）。
    目标线的 0.8s `transition` 是另一处，不动
    （`test_target_line_lifetime_is_1200_hold_plus_800_fade` 钉它）。
    """
    session_js = (STATIC_DIR / "session.js").read_text(encoding="utf-8")
    fade_ms = re.search(r"const\s+STAGE_FADE_MS\s*=\s*(\d+)\b", session_js)
    assert fade_ms is not None, "session.js 里找不到 `const STAGE_FADE_MS = ...;`"

    fade = _css_rule(".stage-card.fading")
    assert "transition" not in fade, (
        f"舞台卡淡出不能用 transition（新节点没有起点），实际：{fade}"
    )
    animation = re.search(r"animation:\s*([A-Za-z0-9_-]+)\s+([\d.]+)s", fade)
    assert animation is not None, f".stage-card.fading 必须用 animation，实际：{fade}"
    name, seconds = animation.group(1), float(animation.group(2))
    assert round(seconds * 1000) == int(fade_ms.group(1)), (
        f"CSS 动画 {seconds}s 必须等于 session.js:STAGE_FADE_MS={fade_ms.group(1)}"
    )

    keyframes = re.search(
        rf"@keyframes\s+{re.escape(name)}\s*\{{(?P<body>[^{{}}]*(?:\{{[^{{}}]*\}}[^{{}}]*)*)\}}",
        _CSS_TEXT,
    )
    assert keyframes is not None, f"找不到 @keyframes {name}"
    body = keyframes.group("body")
    assert re.search(r"(?:from|0%)\s*\{[^}]*opacity:\s*1", body), (
        f"关键帧必须从 opacity 1 开始（新节点才有起点），实际：{body}"
    )
    assert re.search(r"(?:to|100%)\s*\{[^}]*opacity:\s*0", body), (
        f"关键帧必须在 opacity 0 结束，实际：{body}"
    )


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


def test_target_line_layer_is_full_shell_above_seats_below_modals() -> None:
    """目标线层 = 覆盖整个牌桌壳的 SVG：`inset: 0`、无 viewBox、不吃指针、层级正确。

    D8.1 的层级要求「在座位之上、弹窗之下」；自己的武将块住底部面板（z-index 10），
    故线层还要在它之上，否则连到自己的线会被面板背景盖住。端点只在画线时读一次布局
    （JS 注释 / `ui_smoke` 的“窗口尺寸变化不影响已在播的线”），这里只钉静态几何。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<svg\b[^>]*\bid=\"t-target-lines\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少目标线层的 SVG（id=t-target-lines）"
    assert "viewBox" not in tag.group(0), (
        f"目标线层不能有 viewBox（坐标就是壳内 CSS 像素），实际：{tag.group(0)}"
    )
    assert re.search(r'class="target-lines"', tag.group(0)), "目标线层必须带 class=target-lines"
    assert html.index('id="table-shell"') < html.index('id="t-target-lines"'), (
        "目标线层的 SVG 必须住在 .table-shell 里面"
    )

    layer = _css_rule(".target-lines")
    assert re.search(r"position:\s*absolute", layer), f"线层必须绝对定位，实际：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"线层必须铺满壳（inset: 0），实际：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"线层不能吃指针，实际：{layer}"

    def z_index(selector: str) -> int:
        body = _css_rule(selector)
        found = re.search(r"z-index:\s*(\d+)", body)
        assert found is not None, f"{selector} 里找不到 z-index，实际：{body}"
        return int(found.group(1))

    seat_z = z_index(".ring .seat")
    bottom_z = z_index(".table-bottom")
    line_z = z_index(".target-lines")
    modal_z = z_index(".modal")
    assert seat_z < line_z < modal_z, (
        f"线层必须在环上座位（{seat_z}）之上、弹窗（{modal_z}）之下，实际 {line_z}"
    )
    assert bottom_z < line_z, (
        f"线层必须在自己的底部面板（{bottom_z}）之上，否则连到自己的线被面板盖住，实际 {line_z}"
    )


def test_ink_table_skin_layers_and_paper_are_wired() -> None:
    """ink-table-skin 票 01/02：水墨底在壳里、底让得开、椭圆删干净。

    结构断言放这里（`ui_smoke.mjs` 的垫片没有父子关系，断不了 DOM 顺序）；
    行为（起停 / 定帧）归烟测。**只钉形状**，不钉像素与观感。
    """
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert html.count('id="ink-bg"') == 1, "牌桌壳里应当恰好有一块 #ink-bg 画布"
    shell_at = html.index('id="table-shell"')
    ink_at = html.index('id="ink-bg"')
    topbar_at = html.index('id="table-topbar"')
    bottom_at = html.index('id="table-bottom"')
    assert shell_at < ink_at < topbar_at < bottom_at, (
        f"水墨底必须是壳的第一个子节点（壳 {shell_at} < 画布 {ink_at} < 顶栏 {topbar_at}）"
        "——DOM 顺序就是同 z 档里的压层顺序，排到顶栏之后就盖住顶栏了"
    )

    rule = _css_rule(".ink-bg")
    assert re.search(r"position:\s*absolute", rule), f"水墨底必须绝对定位，实际：{rule}"
    assert re.search(r"inset:\s*0\b", rule), f"水墨底必须铺满壳（inset: 0），实际：{rule}"
    assert re.search(r"pointer-events:\s*none", rule), f"水墨底不能吃指针，实际：{rule}"
    assert not re.search(r"filter\s*:", rule), f"水墨底上不许挂 CSS filter（会重锚 fixed 层）：{rule}"

    shell = _css_rule(".table-shell")
    assert not re.search(r"background:\s*radial-gradient", shell), (
        f"壳的底色已经让给水墨底，不该再留 radial-gradient 底色（注释里提到它不算）：{shell}"
    )
    assert re.search(r"width:\s*min\(100%,\s*calc\(100vh \* 16 / 9\)\)", shell), (
        f"壳的 16:9 宽度是 U2-01/D6 的判据，换底色不许动它：{shell}"
    )

    bottom = _css_rule(".table-bottom")
    assert not re.search(r"background:\s*linear-gradient", bottom), (
        f"底栏的底色已经让给水墨底，不该再留 linear-gradient 底色（注释里提到它不算）：{bottom}"
    )
    # 底栏高度：U1-01 当年钉的是 `flex: 0 0 27.5%`，hero-portraits 票 04 换成 `265 dsu`
    # （≈29.4%）。换的理由**不是**"内容长了"，是**块长了**：自己的座位 +25% 之后 238 dsu 高，
    # 27.5% × 900 = 247.5 减掉上下内边距装不下。这条判据仍然钉"底栏高度不许被顺手动"
    # （换底色 / 换皮肤时高度口径要原样留着），只是数字换成新的那一份。
    assert re.search(r"flex:\s*0\s+0\s+calc\(291 \* var\(--dsu\)\)", bottom), (
        f"底栏高度是票 04 的判据（2026-11-30 由 265 → 291 dsu），换底色不许动它：{bottom}"
    )
    assert not re.search(r"flex:\s*0\s+0\s+27\.5%", bottom), (
        f"旧的 27.5% 已由票 04 替换成 265 dsu：{bottom}"
    )

    stage = _CSS_TEXT
    assert ".table-stage::before" not in stage, (
        "装饰椭圆（.table-stage::before）已整块删除；座位几何的真源是 table.js:RING_STAGE，"
        "CSS 里不该再留一份"
    )


def test_target_line_is_gold_two_and_half_units_with_ten_unit_arrow() -> None:
    """D8.1 的样式：线宽 2.5 设计单位、箭头 10 设计单位、统一金色 `#d9b45c`。"""
    assert _EFFECTS_JS.is_file(), "缺少 effects.js（目标线 / 高亮 / 体力闪的渲染口）"
    line = _css_rule(".target-line line")
    assert re.search(r"stroke:\s*#d9b45c", line), f"目标线必须统一金色，实际：{line}"
    assert re.search(r"stroke-width:\s*calc\(2\.5 \* var\(--dsu\)\)", line), (
        f"线宽必须是 2.5 设计单位（不是 CSS px），实际：{line}"
    )
    arrow = _css_rule(".target-line polygon")
    assert "#d9b45c" in arrow.lower(), f"箭头必须同色，实际：{arrow}"

    js = _EFFECTS_JS.read_text(encoding="utf-8")
    assert re.search(r"const\s+TARGET_ARROW_SIZE\s*=\s*10\b", js), (
        "箭头尺寸常量必须是 10 设计单位"
    )
    assert re.search(r"TARGET_ARROW_SIZE\s*\*\s*designUnit", js), (
        "箭头尺寸必须按设计单位换算（10 × 1 设计单位），不能写死 CSS px"
    )


def test_target_line_lifetime_is_1200_hold_plus_800_fade() -> None:
    """D8.1 / D15：2s = 保持 1.2s + 淡出 0.8s；淡出靠 `.fading` + 0.8s 过渡。"""
    assert _EFFECTS_JS.is_file(), "缺少 effects.js（目标线 / 高亮 / 体力闪的渲染口）"
    js = _EFFECTS_JS.read_text(encoding="utf-8")
    hold = re.search(r"const\s+TARGET_LINE_HOLD_MS\s*=\s*(\d+)\b", js)
    fade = re.search(r"const\s+TARGET_LINE_FADE_MS\s*=\s*(\d+)\b", js)
    assert hold is not None and int(hold.group(1)) == 1200, "线保持必须是 1.2 秒"
    assert fade is not None and int(fade.group(1)) == 800, "线淡出必须是 0.8 秒"
    style = _css_rule(".target-line")
    assert re.search(r"transition:\s*opacity\s*\.8s", style), (
        f"线淡出过渡必须是 0.8s，实际：{style}"
    )
    assert re.search(r"opacity:\s*0", _css_rule(".target-line.fading")), "淡出类必须把线画成透明"


def test_acting_highlight_and_hp_flash_use_the_d13_durations() -> None:
    """D13：行动者描边 0.5s；体力闪 0.4s，掉血红 / 回复绿。"""
    acting = _css_rule(".seat.acting")
    assert re.search(r"\.5s", acting), f"行动者描边必须是 0.5s，实际：{acting}"
    flash = _css_rule(".hero-block.hp-flash")
    assert re.search(r"\.4s", flash), f"体力闪必须是 0.4s，实际：{flash}"
    down = _css_rule(".hero-block.hp-flash-down")
    up = _css_rule(".hero-block.hp-flash-up")
    assert "#b3261e" in down.lower(), f"掉血必须红，实际：{down}"
    assert "#2e7d32" in up.lower(), f"回复必须绿，实际：{up}"

    js = _EFFECTS_JS.read_text(encoding="utf-8")
    for name, value in (("ACTING_HIGHLIGHT_MS", 500), ("HP_FLASH_MS", 400)):
        found = re.search(rf"const\s+{name}\s*=\s*(\d+)\b", js)
        assert found is not None and int(found.group(1)) == value, (
            f"{name} 必须是 {value}ms（CSS 时长与类移除共用一份）"
        )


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


def test_skill_sweep_is_a_thick_and_thin_white_band_clipped_inside_the_hero_block() -> None:
    """D9 的白光：武将块内 `overflow: hidden`、粗 8 / 细 3 设计单位、0.6s、间隔 0.12s。"""
    block = _css_rule(".seat .hero-block")
    assert re.search(r"overflow:\s*hidden", block), (
        f"白光必须裁在武将块内（.seat .hero-block 需要 overflow: hidden）：{block}"
    )

    thick = _css_rule(".hero-block.skill-sweep::before")
    thin = _css_rule(".hero-block.skill-sweep::after")
    assert re.search(r"content:\s*\"\"", thick), f"粗白光是伪元素，必须有 content：{thick}"
    assert re.search(r"position:\s*absolute", thick), f"白光必须绝对定位在武将块内：{thick}"
    assert re.search(r"width:\s*calc\(8 \* var\(--dsu\)\)", thick), (
        f"粗白光必须是 8 设计单位（不是 CSS px），实际：{thick}"
    )
    assert re.search(r"width:\s*calc\(3 \* var\(--dsu\)\)", thin), (
        f"细白光必须是 3 设计单位，实际：{thin}"
    )
    for name, body in (("粗", thick), ("细", thin)):
        assert re.search(r"animation:\s*skill-sweep\s+\S*\.6s\b[^;]*\b1\b", body), (
            f"{name}白光必须是 0.6s、只播一次，实际：{body}"
        )
    assert re.search(r"animation-delay:\s*(?:0?\.12s|120ms)", thin), (
        f"两条白光间隔 0.12s（细带延迟），实际：{thin}"
    )
    assert "#fff" in thick.lower() or "255, 255, 255" in thick, (
        f"白光的底色必须是白色，实际：{thick}"
    )

    frames = _keyframes("skill-sweep")
    lefts = [float(value) for value in re.findall(r"left:\s*(-?\d+(?:\.\d+)?)%", frames)]
    assert len(lefts) >= 2 and lefts[0] < 0 < lefts[-1], (
        f"扫光必须左上 → 右下（left 从负百分比走到正百分比），实际：{frames}"
    )
    assert "rotate(" in frames or "rotate(" in thick, (
        "扫光必须是斜带（左上 → 右下），直上直下不满足 D9"
    )


def test_skill_ink_layer_replaces_the_gold_skill_float() -> None:
    """ink-table-skin 票 03：金色技能名飘字整层退役，换成武将牌水墨艺术字的独立覆盖层。

    层序是本票的硬约束（用户 Q13A）：墨压在伤害数字 / 铁索 / 阵亡蒙灰之上——技能名本身是
    信息，置顶才读得懂"谁发动了什么"。故 `z-index: 19` 且 DOM 排在 `#t-death-fx` 之后。
    混色必须挂在**层**上（挂 canvas 上只能跟层内透明背景混，压不到牌面）。
    """
    layer = _css_rule(".skill-ink-layer")
    assert re.search(r"position:\s*absolute", layer), f"墨字层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"墨字层必须铺满壳：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"墨字层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"墨字层必须裁在壳内：{layer}"
    assert re.search(r"z-index:\s*19\b", layer), f"墨字层必须是 z19（与其它演出层同档）：{layer}"
    assert re.search(r"mix-blend-mode:\s*multiply", layer), (
        f"混色必须挂在层上（挂 canvas 混不到牌面）：{layer}"
    )
    canvas = _css_rule(".skill-ink-layer canvas")
    assert re.search(r"position:\s*absolute", canvas), f"每场的 canvas 绝对定位：{canvas}"
    assert re.search(r"pointer-events:\s*none", canvas), f"canvas 不吃指针：{canvas}"

    # 旧层必须真的没了：留一半（比如只删 CSS 不删节点）就是两套并存。
    assert ".skill-floats" not in _CSS_TEXT, "金色飘字层（.skill-floats）应已整块删除"
    assert ".skill-float " not in _CSS_TEXT and ".skill-float{" not in _CSS_TEXT, (
        "金色飘字（.skill-float）应已整块删除"
    )
    assert "skill-float-rise" not in _CSS_TEXT, "上浮关键帧应随飘字一起删除"
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="t-skill-floats"' not in html, "index.html 里不该再留 #t-skill-floats 层"
    assert html.index('id="t-death-fx"') < html.index('id="t-skill-ink"'), (
        "墨字层必须排在 #t-death-fx 之后（同 z 档里 DOM 顺序就是压层顺序）"
    )

    effects = _EFFECTS_JS.read_text(encoding="utf-8")
    for gone in ("showSkillFloat", "skillFloats", "SKILL_FLOAT_MS"):
        assert gone not in effects, f"金色飘字的实现（{gone}）应已从 effects.js 删除"
    assert "skillInkFxPlay(event)" in effects, "playSkillEvent 必须把发动交给墨字排播"

    player = (STATIC_DIR / "skill-ink-fx.js").read_text(encoding="utf-8")
    assert "1800" in player and "2050 / 1800" in player, (
        "整段演出必须是 1.8s，且按契约用 2050/1800 把秒数换算给素材（不改模块常数）"
    )
    assert re.search(r"SKILL_INK_FADE_AT\s*=\s*0\.53", player), "淡出必须从 0.53s 起（= 朱印落完）"
    assert not re.search(r"translate|top\s*\+=", player), (
        "墨字不许有位移：位置只在创建时量一次（不漂移、不缩放）"
    )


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
_ANIM_FOREIGN_PREFIXES = ("damage_fx_", "chain_fx_", "death_fx_", "hp_loss_fx_", "heal_fx_")

_D8_INI_KEYS = {
    # 2026-12-02 剧本棋盘 UI 专项：进节点的墨圈 / 渐黑 / 黑场保持（同一份 anim.ini）。
    "script_map_fade_ms",
    "script_map_enso_ms",
    "script_map_hold_ms",
    "base_step",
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
    plan = body.find("animPlanFlight(record")
    launch = body.find("animLaunchFlight(")
    assert plan >= 0, "stepPlayback 里没有显式调用 animPlanFlight(record, …)"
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
    """`anim.ini` = D8 的 13 个键（外加各演出家族的外来键）；`debug_scale` 不进产品。"""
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


def test_anim_flight_layer_is_a_full_shell_overlay_above_the_effect_layers() -> None:
    """D1 / D12：覆盖整个牌桌壳、不吃指针、裁在壳内、层级高于目标线与技能飘字；只加运动不加光。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<div\b[^>]*\bid=\"t-anim-flights\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少飞行层 #t-anim-flights"
    assert re.search(r'class="[^"]*anim-layer', tag.group(0)), (
        f"飞行层必须带 class=anim-layer：{tag.group(0)}"
    )
    assert "aria-hidden" in tag.group(0), "飞行层是纯视觉层，必须 aria-hidden"
    assert html.index('id="table-shell"') < html.index('id="t-anim-flights"'), (
        "飞行层必须住在 .table-shell 里"
    )
    note = re.search(r"<[^>]*\bid=\"t-anim-note\"[^>]*>", html)
    assert note is not None, "index.html 里缺少一行提示的 #t-anim-note（D8 的 ini 回退提示）"

    layer = _css_rule(".anim-layer")
    assert re.search(r"position:\s*absolute", layer), f"飞行层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"飞行层必须铺满壳（inset: 0）：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"飞行层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"飞行层必须裁在壳内：{layer}"

    def z_index(selector: str) -> int:
        found = re.search(r"z-index:\s*(\d+)", _css_rule(selector))
        assert found is not None, f"{selector} 里找不到 z-index"
        return int(found.group(1))

    assert z_index(".anim-layer") > z_index(".target-lines") > 0
    assert z_index(".skill-ink-layer") >= z_index(".anim-layer") > 0
    assert z_index(".anim-layer") < z_index(".modal")

    flight = _css_rule(".anim-flight")
    assert re.search(r"position:\s*absolute", flight), (
        f"飞行器位置写死成 left/top + translate，CSS 必须绝对定位：{flight}"
    )
    assert re.search(r"pointer-events:\s*none", flight), f"飞行器是牌面副本，不能吃指针：{flight}"
    # D12：飞行器只加运动、不加光。卡面自己的 `.card.face` 阴影是同一张牌面的既有样式；
    # 飞行器副本不得再叠 filter / box-shadow / text-shadow / outline（先剥掉 CSS 注释）。
    flight_decl = re.sub(r"/\*.*?\*/", "", flight, flags=re.S)
    assert not re.search(r"\b(?:box-shadow|filter|text-shadow|outline)\b", flight_decl), (
        f"飞行器只加运动、不加光（D12），不得新增阴影 / 滤镜 / 描边：{flight_decl}"
    )
    assert re.search(r"will-change:\s*transform,\s*opacity", flight), (
        f"飞行器只应声明 transform / opacity 的动画：{flight}"
    )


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
    """收尾的**唯一出口**是 `schedulePlaybackStep(delayOf(record))`（票 07 起暂停门就在那儿）。

    票 07 把"排下一步"从 `stepPlayback` 里挪进 `schedulePlaybackStep`（那一步才有机会先问
    "演出要不要冻住记录流"）：这里只钉出口唯一、仍读 `delayOf(record)`、且 `immediate` 分支
    绕开暂停门。暂停的行为归烟测 `U-DMG-14*`。
    """
    text = _SESSION_JS.read_text(encoding="utf-8")
    match = _STEP_PLAYBACK_RE.search(text)
    assert match is not None, "session.js 里找不到 stepPlayback(immediate) 的函数体"
    body = match.group("body")
    schedule = [
        line.strip() for line in body.splitlines()
        if "schedulePlaybackStep(" in line and not line.strip().startswith("//")
    ]
    assert schedule == ["if (!immediate) schedulePlaybackStep(delayOf(record));"], (
        "stepPlayback 的排程只剩 schedulePlaybackStep(delayOf(record)) 一个出口、"
        f"且只在非 immediate 侧（`immediate === true` 永远不暂停）：{schedule}"
    )
    # `immediate` 路径不许被暂停拖住：flushPlayback 的连跑 / 烟测的 step() 都走这条。
    assert "setTimeout" not in _strip_js_comments(body), (
        "stepPlayback 收尾不许自己排计时器：出口只有 schedulePlaybackStep（票 07）"
    )
    # 首步也要过暂停门：用户口径是"动画**演出期间**暂停"，上一批的演出还有尾巴时新批照样要等。
    apply_view = _js_function(text, "applyView")
    assert "schedulePlaybackStep(state.eventDelayMs)" in apply_view, (
        "applyView 的新批首步也走同一个排程口（否则演出尾巴里送来的新记录照旧推进）"
    )
    assert "setTimeout(() => stepPlayback(false)" not in _strip_js_comments(text), (
        "整个 session.js 里不许再有绕开暂停门的排程（两个出口都归 schedulePlaybackStep）"
    )

    body = _strip_js_comments(text)
    assert re.search(r"function delayOf\(record, base = state\.eventDelayMs\)", body), (
        "session.js 必须提供纯函数 delayOf(record, base = state.eventDelayMs)"
    )
    assert re.search(r"Math\.round\(base \+ durationOf\(record\) \* base / 100\)", body), (
        "delayOf 必须按 D7：base + dur × (base / 100)"
    )


def test_replay_page_keeps_using_the_base_step_without_flight_pacing() -> None:
    replay = _strip_js_comments(_REPLAY_JS.read_text(encoding="utf-8"))
    assert "state.eventDelayMs" in replay, "回放页（D15 不接飞行）仍按基准步长排程"
    assert "delayOf(" not in replay, "回放页不接飞行，不得读按记录时长的节奏公式"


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


def test_anim_phase_layer_sits_between_the_skill_floats_and_the_flight_layer() -> None:
    """D10 的层：与飞行层同形的整壳覆盖层，层级 16 与 18 之间。"""
    layer = _css_rule(".anim-phase-layer")
    assert re.search(r"position:\s*absolute", layer), f"阶段飘字层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"阶段飘字层必须铺满壳（inset: 0）：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"阶段飘字层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"阶段飘字层必须裁在壳内：{layer}"

    def z_index(selector: str) -> int:
        found = re.search(r"z-index:\s*(\d+)", _css_rule(selector))
        assert found is not None, f"{selector} 里找不到 z-index"
        return int(found.group(1))

    assert z_index(".anim-layer") > z_index(".anim-phase-layer") > 0
    assert z_index(".skill-ink-layer") >= z_index(".anim-layer")
    assert z_index(".anim-phase-layer") > z_index(".target-lines") > 0
    assert z_index(".anim-phase-layer") < z_index(".modal")


def test_anim_phase_float_is_a_design_unit_pill_without_a_new_glow() -> None:
    """飘字本身：位置由 JS 写死（left = 中心 / top = 底边），尺寸走 `--dsu`，不加光晕（D12）。

    配色（与技能名飘字同族的金色）是判断题，留给评审 / 票 07 的实机截图；这里只钉
    "有字色 + 有浅底 + 没有 box-shadow 这类新光"。
    """
    style = _css_rule(".anim-phase-float")
    assert re.search(r"position:\s*absolute", style), f"飘字必须绝对定位：{style}"
    assert re.search(r"transform:\s*translate\(-50%,\s*-100%\)", style), (
        f"left 读成水平中心、top 读成底边需要 translate(-50%, -100%)：{style}"
    )
    assert re.search(r"pointer-events:\s*none", style), f"飘字不能吃指针：{style}"
    assert re.search(r"font-size:\s*calc\(15 \* var\(--dsu\)\)", style), (
        f"字号必须走设计单位（15 × --dsu）：{style}"
    )
    assert re.search(r"padding:\s*calc\(2 \* var\(--dsu\)\) calc\(9 \* var\(--dsu\)\)", style), (
        f"内边距必须走设计单位（纵向 2 / 横向 9）：{style}"
    )
    assert re.search(r"border-radius:\s*calc\(\d+ \* var\(--dsu\)\)", style), (
        f"圆角必须走设计单位：{style}"
    )
    assert re.search(r"color:\s*#", style), f"飘字必须有字色：{style}"
    assert not re.search(r"box-shadow", style), f"D12 只加运动不加光：飘字不得加 box-shadow：{style}"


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
    flight_at = [index for index, line in enumerate(lines) if "animPlanFlight(record" in line]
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


def test_discard_panel_uses_the_shared_modal_shell_with_its_own_clickable_backdrop() -> None:
    """CSS：面板几何沿用 .modal；自己的遮罩可点（旧遮罩仍不可点），窗口在它之上。"""
    backdrop = _css_rule(".discard-backdrop")
    assert re.search(r"pointer-events:\s*auto", backdrop), (
        f"弃牌堆自己的遮罩必须吃指针（点是关闭出口），实际：{backdrop}"
    )
    assert re.search(r"position:\s*absolute", backdrop), f"遮罩必须绝对定位：{backdrop}"
    legacy = _css_rule(".modal-backdrop")
    assert re.search(r"pointer-events:\s*none", legacy), (
        f"#t-modal-backdrop 必须保持 pointer-events: none（U2 的固定断言）：{legacy}"
    )

    def z_index(selector: str) -> int:
        found = re.search(r"z-index:\s*(\d+)", _css_rule(selector))
        assert found is not None, f"{selector} 里找不到 z-index"
        return int(found.group(1))

    assert z_index(".discard-modal") > z_index(".modal"), (
        "弃牌堆面板是用户主动翻出来的顶层检视窗，必须叠在询问 / 详情窗之上"
    )
    assert z_index(".discard-backdrop") > z_index(".modal"), "遮罩也必须压住询问 / 详情窗"
    assert re.search(r"overflow-y:\s*auto", _css_rule(".modal-body")), (
        "N 多时必须纯滚动：正文沿用 .modal-body 的 overflow-y: auto"
    )
    body = _css_rule(".discard-body")
    assert re.search(r"flex-wrap:\s*wrap", body), f"牌面行必须换行铺（不做分组 / 分页）：{body}"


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


def test_slot_labels_leave_room_for_four_character_card_names() -> None:
    slot = _css_rule(".mini-slot")
    assert re.search(
        r"padding:\s*calc\(1 \* var\(--dsu\)\) calc\(1 \* var\(--dsu\)\)", slot
    ), f"槽内边距必须走设计单位（列宽预算是按设计单位算的）：{slot}"

    value = _css_rule(".mini-slot .slot-v")
    assert re.search(r"white-space:\s*normal", value), (
        f"牌名必须允许折行（四字 / 五字全名不能只截断）：{value}"
    )
    assert re.search(r"overflow-wrap:\s*anywhere", value), (
        f"中文没有空格，窄槽要能逐字折行：{value}"
    )
    assert re.search(r"text-wrap:\s*balance", value), (
        f"两行要均分（3+1 的「方天画/戟」不算可读）：{value}"
    )
    assert not re.search(r"font-size:", value), (
        f"装备槽牌名沿用槽字号（10 / 13），靠折行而不是缩字号：{value}"
    )

    # 行高预算（hero-portraits 票 03 起由 flex 均分，不再定宽定高）：侧栏 = 座位高 − 上下
    # 内边距 ×2 − 行距 ×2，三行均分。座位高是票 04 的 188 / 238（对手 150 → 188、自己 210 → 238，
    # +25% 那一档）；数字从 CSS 内边距现读，改座位高 / 内边距时这条会跟着红。
    def _row_budget(seat_height: int, side_selector: str) -> float:
        side = _css_rule(side_selector)
        pad = re.search(r"padding:\s*(\d+)px", side)
        gap = re.search(r"gap:\s*(\d+)px", side)
        assert pad is not None and gap is not None, side
        return (seat_height - int(pad.group(1)) * 2 - int(gap.group(1)) * 2) / 3

    assert _row_budget(188, ".seat .side-block") >= 36, (
        "对手每行 ≥ 36 设计单位（四字牌名折两行 + 槽名 + 内边距的旧预算）"
    )
    assert _row_budget(238, ".self .side-block") >= 52, (
        "自己每行 ≥ 52 设计单位（字 13 的两行 + 12 的槽名）"
    )
    judge_value = _css_rule(".mini-slot.judge-slot.filled .slot-v")
    assert re.search(r"font-size:\s*calc\(9 \* var\(--dsu\)\)", judge_value), judge_value
    assert re.search(r"line-height:\s*1\.15", judge_value), (
        f"折行的两行要有行距（line-height 1 会叠字）：{judge_value}"
    )

    self_value = _css_rule(".self .mini-slot.judge-slot.filled .slot-v")
    assert re.search(r"font-size:\s*calc\(13 \* var\(--dsu\)\)", self_value), self_value
    assert re.search(r"line-height:\s*1\.15", self_value), self_value

    # qunying 票 08 §2 [G1]：判定槽有牌时不再画「判定」⇒ 原来给那枚标签收字号的两条规则
    # 一起删掉（留着就是"给不存在的 DOM 量尺寸"的假断言）。
    filled_label_rules = [
        selector for selector, _body in _css_rules()
        if "judge-slot" in selector and "filled" in selector and ".slot-k" in selector
    ]
    assert filled_label_rules == [], (
        f"有牌判定槽不画「判定」，不该再有给它定字号的规则：{filled_label_rules}"
    )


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

    # 既有置灰原样：不可点仍是降透明度的 `.dis`（用户第三轮的"不可选择的卡牌都置灰了"）。
    assert re.search(r"opacity:\s*\.4\b", _css_rule(".mini-slot.dis")), (
        "槽位置灰必须保持 .dis 的降透明度"
    )
    assert re.search(r"opacity:\s*\.42\b", _css_rule(".card.face.dis")), (
        "卡面置灰必须保持 .dis 的降透明度"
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


def test_the_card_face_name_fits_four_characters_without_an_ellipsis() -> None:
    """牌名放得下：卡面宽、字号、字距、边框与内缩**都从真源读**，不再把 88 / 16 抄两份。

    用户 2026-11-30：卡面 88 → 114、牌名 16 → 21（`:root --card-w` / `--card-name-fs`）。
    可读内宽 = 卡面宽 − 左右边框；四字 + 四份字距必须 ≤ 它。五字及以上走 `.cname-long`
    （× .72）——`雌雄双股剑` 满幅会压住左上角的花色点数（用户实机报障）。
    """
    rule = _css_rule(".card.face .cname")
    face_rule = _css_rule(".card.face")
    width_match = re.search(r"--card-w:\s*(\d+)\s*;", _CSS_TEXT)
    font_match = re.search(r"--card-name-fs:\s*(\d+)\s*;", _CSS_TEXT)
    assert width_match is not None, "`:root` 里必须有 `--card-w`（卡面宽的唯一真源）"
    assert font_match is not None, "`:root` 里必须有 `--card-name-fs`"
    assert "calc(var(--card-name-fs) * var(--dsu))" in rule, (
        f"`.cname` 的字号必须读 `--card-name-fs`：{rule}"
    )
    spacing = re.search(r"letter-spacing:\s*([\d.]+)em", rule)
    assert spacing is not None, f"`.cname` 的字距必须是 em 值：{rule}"
    border = re.search(r"border:\s*([\d.]+)px", face_rule)
    assert border is not None, f"`.card.face` 的边框必须写具体 px（内宽要减掉它）：{face_rule}"
    width = int(width_match.group(1))
    font = int(font_match.group(1))
    em = float(spacing.group(1))
    inner = width - 2 * float(border.group(1))
    four_characters = 4 * font + 4 * em * font
    assert font <= 23, f"字号必须 ≤ 23 设计单位（114 卡面的上限），实际 {font}"
    assert em <= 0.02, f"字距必须 ≤ .02em，实际 {em}"
    assert four_characters <= inner, (
        f"四字牌名 {four_characters:.1f} 设计单位放不进卡面可读内宽 {inner:.0f}"
        f"（{width} 宽 / {font} 号 / {em}em / 边框 {border.group(1)}px）"
    )

    # 五字牌名必须缩号，且钩子住在卡面工厂里（按字数挂类，CSS 只给字号）。
    long_rule = _css_rule(".card.face .cname.cname-long")
    assert re.search(r"font-size:\s*calc\(var\(--card-name-fs\) \* \.7\d \* var\(--dsu\)\)", long_rule), (
        f"五字牌名必须缩到 0.7x 号：{long_rule}"
    )
    card_view = _strip_js_comments((STATIC_DIR / "card-view.js").read_text(encoding="utf-8"))
    assert 'classList.add("cname-long")' in card_view, (
        "五字牌名的钩子必须在 card-view.js:cardFaceNode 里（按牌名字数挂类）"
    )


def test_skill_bar_is_a_three_by_six_grid_of_equal_cells_with_name_only() -> None:
    """报障（2026-11-01）：技能按钮区放不下，技能一多就"显示不全"。

    旧形态是 `display:flex; flex-wrap:wrap`：按钮按名字宽度自己撑、逐行换行，面板只有
    10.5% 宽 ⇒ 技能多起来后面的被挤出可视区。现在钉死成**固定 3 列 × 6 行**的等大网格
    （用户口径：这一块要显示 3×6）：
      * 列宽 `repeat(3, minmax(0, 1fr))`、行高 `repeat(6, minmax(0, 1fr))` ⇒ 每格等宽等高；
      * `min-width: 0` 是省略号的前提（网格项默认 `min-width:auto`，长内容会顶宽列）；
      * 格子里**只放技能名**（前 3 个字，超出省略）：`.kind` 副行在这里隐藏，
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
        "按钮上的名字必须过 shortSkillName（前 3 个字 + 省略号）"
    )
    assert '<span class="kind">' in body, (
        "`.kind` 副行仍要下发（CSS 隐藏它，而不是 JS 删掉它）"
    )
    assert 'button.setAttribute("aria-label"' in body, (
        "截断之后完整名字 / 类别 / 徽标必须进 aria-label（读屏与悬停读得到）"
    )

    core_js = _strip_js_comments((STATIC_DIR / "core.js").read_text(encoding="utf-8"))
    helper = re.search(r"function shortSkillName\(name\) \{(?P<body>.*?)\n\}", core_js, re.S)
    assert helper is not None, "core.js 里找不到 shortSkillName()"
    assert "SKILL_NAME_MAX_CHARS = 3" in core_js, "截断长度必须是 3 个字（用户口径）"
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


def test_the_self_hero_block_paints_name_and_hp_on_the_two_bands() -> None:
    """hero-portraits 票 03 / 票 08（裁决 §7② / §9）：自己的武将块 = 「名称 / 势力 / 身份画在
    上边框带 + 体力条画在下边框带 + 读数药丸」，**没有立绘层**（票 08 按用户改判摘掉）。

    静态节点是**稳定读取口**：五个 id 一个都不许变，父节点 / 次序照票 03——
    `#t-self-kingdom` / `#t-hero` / `#t-self-identity` 进 `.hb-top`、`#t-self-hp` 进
    `.hb-bottom`、手牌 / 标记读数进 `.hb-chips`。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    block = html[html.index('id="t-self-hero"'):html.index('id="t-self-zones"')]
    top = block.index('class="hb-frame hb-top"')
    bottom = block.index('class="hb-frame hb-bottom"')
    chips = block.index('class="hb-chips"')
    assert top < bottom < chips, (
        "块内次序 = 上边框带 → 下边框带 → 读数药丸："
        f"top={top} bottom={bottom} chips={chips}"
    )
    # 结构判据只看**标记**：注释里允许写"这一层已按 §9 删掉"的历史说明。
    markup = re.sub(r"<!--.*?-->", "", block, flags=re.S)
    assert 'id="t-self-portrait"' not in markup, (
        "票 08：牌桌武将块**没有**立绘层（不是空位态——`#t-self-portrait` 整个摘掉）"
    )
    assert 'class="portrait"' not in markup, (
        "票 08：块内不许再有 `.portrait` 盒子（立绘 / 空位两态都不在牌桌上出现）"
    )
    top_seg = block[top:bottom]
    bottom_seg = block[bottom:chips]
    for name in ("t-self-kingdom", "t-hero", "t-self-identity"):
        assert f'id="{name}"' in top_seg, f"上边框带里缺 #{name}：{top_seg}"
    assert top_seg.index('id="t-self-kingdom"') < top_seg.index('id="t-hero"') < (
        top_seg.index('id="t-self-identity"')
    ), "上边框带的次序仍是 势力 → 名称 → 身份"
    assert 'id="t-self-hp"' in bottom_seg, f"下边框带里缺 #t-self-hp：{bottom_seg}"
    assert "hp-bar" in bottom_seg, "下边框带里的是 .hp-bar（动效的飘字硬线读它）"
    chips_seg = block[chips:]
    assert 'id="t-self-hand"' in chips_seg, (
        f"手牌读数搬进 .hb-chips（浅色药丸压在画上）：{chips_seg}"
    )
    assert 'id="t-self-tags"' in chips_seg and 'id="t-self-hero-zones"' in chips_seg, (
        "高亮文字 / 武将牌上的牌区与标记也压画（同一个 .hb-chips）"
    )
    for name in ("t-self-chain", "t-self-flipped", "t-self-dead"):
        assert block.index(f'id="{name}"') > chips, (
            f"#{name} 仍是块上的叠加层（排在内容之后，z-index 分层照旧）"
        )


def test_the_hero_block_bands_are_opaque_and_the_chips_sit_above_the_bottom_band() -> None:
    """票 03 的 CSS 半边（裁决 §7② / §9）：边框带不透明 + 一像素描线、压在块面上的药丸在
    边框带之下。高度变量走设计单位：对手 22 / 18，自己 30 / 24（只大一档，不用第二套结构）。

    票 08 摘掉立绘层之后，这条里**不再有** `.portrait` / `.portrait img` 的几何断言；
    外矩形（`.ring .seat` 的宽 / 比例）也不在这里——那是票 04。这里只钉块**内部**的几何。
    """
    seat_block = _css_rule(".seat .hero-block")
    assert re.search(r"position:\s*relative", seat_block), (
        f"边框带与药丸是块的绝对定位子节点：{seat_block}"
    )
    assert re.search(r"overflow:\s*hidden", seat_block), (
        f"白光 / 铁索的裁切依据（spec §3.4），本票只借不改：{seat_block}"
    )
    assert re.search(r"(?:^|;)\s*padding:\s*0(?:;|$)", seat_block), (
        f"块自己不留内边距（带子要横贯整块）：{seat_block}"
    )
    for name, value in (("--hb-top-h", 22), ("--hb-bottom-h", 18)):
        assert re.search(rf"{name}:\s*calc\({value} \* var\(--dsu\)\)", seat_block), (
            f"对手的 {name} 必须是 {value} dsu：{seat_block}"
        )
    self_block = _css_rule(".self .hero-block")
    for name, value in (("--hb-top-h", 30), ("--hb-bottom-h", 24)):
        assert re.search(rf"{name}:\s*calc\({value} \* var\(--dsu\)\)", self_block), (
            f"自己的座位沿用同一套、只大一档（{name} = {value} dsu）：{self_block}"
        )

    frame = _css_rule(".hb-frame")
    for declaration in (r"position:\s*absolute", r"left:\s*0", r"right:\s*0"):
        assert re.search(declaration, frame), f"边框带是横贯整块的绝对定位条：缺 {declaration}：{frame}"
    assert re.search(r"background:\s*linear-gradient\(", frame), (
        f"边框带必须**不透明**（文字不压在画上）：{frame}"
    )
    assert not re.search(r"background:\s*rgba\([^)]*,\s*0?\.\d+\s*\)", frame), (
        f"半透明就不算不透明了：{frame}"
    )
    top = _css_rule(".hb-top")
    assert re.search(r"top:\s*0", top), f"上边框带贴块顶：{top}"
    assert re.search(r"height:\s*var\(--hb-top-h\)", top), f"上边框带高度读变量：{top}"
    assert re.search(r"border-bottom:\s*1px solid", top), f"上边框带下沿一像素描线：{top}"
    bottom = _css_rule(".hb-bottom")
    assert re.search(r"bottom:\s*0", bottom), f"下边框带贴块底：{bottom}"
    assert re.search(r"height:\s*var\(--hb-bottom-h\)", bottom), (
        f"下边框带高度读变量（体力条画在这里）：{bottom}"
    )
    assert re.search(r"border-top:\s*1px solid", bottom), f"下边框带上沿一像素描线：{bottom}"

    chips = _css_rule(".hb-chips")
    assert re.search(r"position:\s*absolute", chips), (
        f"读数药丸压在块面上（不参与块的流式排版）：{chips}"
    )
    assert re.search(r"bottom:\s*calc\(var\(--hb-bottom-h\)", chips), (
        f"药丸列贴在下边框带**上方**：{chips}"
    )
    # 分层：药丸（2）< 边框带（3）。带子在最上，文字永远不会被药丸盖住。
    assert _layer_z_index(".hb-chips") < _layer_z_index(".hb-frame"), (
        "z-index 次序必须是 药丸 < 边框带"
    )


def test_the_table_hero_blocks_have_no_portrait_layer() -> None:
    """hero-portraits 票 08（裁决 §9：用户改判「牌桌不出立绘」）——**减法**。

    判据三条，各自独立可核：

    1. `index.html` 里自己的武将块没有 `#t-self-portrait`（不是空位态：这一层整个不存在）；
    2. 全前端造图的唯一口 `core.js:fillPortraitBox` 只剩**两个**调用点，且都不是牌桌文件
       （首页 `lobby.js` 的 `.portrait-box`、详情 `hero-detail.js` 的 `.detail-portrait`）；
    3. `style.css` 里没有牌桌立绘的整套规则（`.portrait` / `.portrait img` /
       `.portrait[data-empty="1"]` / `.portrait::after` / `.hero-block.hp-flash .portrait::after`），
       也没有只为立绘存在的 `--portrait-tint`（首页 `.portrait-box` / 详情 `.detail-portrait`
       不在这条选择器口径里，它们照旧）。

    立绘索引（`state.portraits` / `/api/portraits`）不在减法范围：首页与详情还要用它。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    markup = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    assert 'id="t-self-portrait"' not in markup, (
        "票 08：牌桌的立绘层整个摘掉（不是渲染成空位）——`index.html` 里不许再有 #t-self-portrait"
    )
    assert 'class="portrait"' not in markup, (
        "票 08：没有盒子再挂裸 `.portrait` class（首页是 `portrait-box`、详情是 `detail-portrait`）"
    )

    call_sites: dict[str, int] = {}
    call_re = re.compile(r"(?<!function )fillPortraitBox\s*\(")
    for path in sorted(STATIC_DIR.glob("*.js")):
        count = len(call_re.findall(path.read_text(encoding="utf-8")))
        if count:
            call_sites[path.name] = count
    assert call_sites == {"lobby.js": 1, "hero-detail.js": 1}, (
        "牌桌不出立绘之后，造图的调用点必须**恰好两处**：首页右栏 + 详情窗："
        f"{call_sites}"
    )
    for name in ("table.js", "seat-view.js"):
        raw = (STATIC_DIR / name).read_text(encoding="utf-8")
        # 只看**活代码**：注释里允许写"这一层已按 §9 删掉"的历史说明（含旧 id / 旧类名）。
        source = re.sub(r"(?m)//.*$", "", re.sub(r"/\*.*?\*/", "", raw, flags=re.S))
        assert "fillPortraitBox" not in source, f"牌桌文件不许再调立绘渲染口：{name}"
        for dead in ('"portrait"', "t-self-portrait"):
            assert dead not in source, (
                f"牌桌文件不许再引用立绘层（票 08 是减法，不留死引用）：{name} 里的 {dead}"
            )
    lobby_source = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    assert (
        'fillPortraitBox($("lobby-portrait"), version && version.name, "portrait-box")' in lobby_source
    ), "首页的调用点仍显式给 `portrait-box`（不靠函数默认值）"
    detail_source = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    assert (
        'fillPortraitBox(portrait, heroNameOf(player, view), "detail-portrait")' in detail_source
    ), "详情的调用点仍显式给 `detail-portrait`（不靠函数默认值）"
    fill_box = _function_source(
        (STATIC_DIR / "core.js").read_text(encoding="utf-8"), "fillPortraitBox"
    )
    assert re.search(r"function\s+fillPortraitBox\s*\(box,\s*name,\s*boxClass\)", fill_box), (
        f"共用渲染口不再有 `.portrait` 的默认 class（两个落点各自显式给）：{fill_box}"
    )
    assert '"portrait"' not in fill_box, (
        f"共用的盒子渲染口不再硬编码被删掉的 `.portrait` class：{fill_box}"
    )

    for selector, _body in _css_rules():
        assert re.search(r"\.portrait(?![\w-])", selector) is None, (
            f"牌桌立绘的 CSS 规则必须删干净（票 08）：{selector}"
        )
    assert "--portrait-tint" not in re.sub(r"/\*.*?\*/", "", _CSS_TEXT, flags=re.S), (
        "只为牌桌立绘镜像色 cue 存在的 `--portrait-tint` 必须删掉（cue 回到块自己身上）"
    )


def test_the_block_level_colour_cues_survive_the_portrait_removal() -> None:
    """hero-portraits 票 08（裁决 §9）：两个「整块上色」的 cue 摘掉立绘后必须**仍在块自己身上**。

    - 酒：`.seat.wine .hero-block` 的泛红底（票 03 曾把它复制到立绘上，因为立绘挡住了块底）；
    - 掉血 / 回复：`.hero-block.hp-flash` 的 0.4s 键帧（`U3-03j/k`、`U-VITAL-21` 钉的是类名，
      键帧与类名本票一个字不动）。

    这条同时是「立绘上的那份镜像已经删掉」的另一半：镜像（`.portrait::after` /
    `.hero-block.hp-flash .portrait::after`）由 `test_the_table_hero_blocks_have_no_portrait_layer`
    按选择器口径判死。
    """
    wine = _css_rule(".seat.wine .hero-block")
    assert re.search(r"background:\s*linear-gradient\(", wine), (
        f"酒泛红必须画在**块自己**的 background 上（立绘盖不住它了）：{wine}"
    )
    assert "#fbe4de" in wine.lower() and "#f6d9d2" in wine.lower(), (
        f"泛红的两个色档照票 03 不动：{wine}"
    )
    flash = _css_rule(".hero-block.hp-flash")
    assert re.search(r"animation:\s*hp-flash\s+\.4s\s+ease-out\s+1", flash), (
        f"掉血 / 回复闪仍是块级的 0.4s 键帧：{flash}"
    )
    frames = _keyframes("hp-flash")
    assert re.search(r"background:\s*var\(--flash-bg\)", frames), (
        f"键帧读的是块上的 `--flash-bg`（不是立绘上的叠色）：{frames}"
    )
    assert "--flash-edge" in frames, f"键帧仍读 `--flash-edge` 描边色：{frames}"
    for selector, colour in ((".hero-block.hp-flash-down", "#b3261e"),
                             (".hero-block.hp-flash-up", "#2e7d32")):
        assert colour in _css_rule(selector).lower(), (
            f"掉血红 / 回复绿两个修饰类只给颜色变量（票 08 不改类名）：{selector}"
        )


def test_the_judge_and_equip_slots_fill_their_area_in_three_rows() -> None:
    """票 03：判定 / 装备 7 格改成 3 + 2 + 2 三行铺满，槽尺寸由 flex 决定。

    旧口径是定宽定高（判定 36 / 装备 42，自己 52 / 60）——块放大到 263×188 之后那些
    数字装不满，故删掉，改由行的 flex 均分：判定行 1 份、装备区 2 份、区里两行各 1 份。
    卡名可读的预算因此仍成立（对手 ≈ 44 / 行 ≥ 36；自己 ≈ 60 / 行 ≥ 52），
    牌名折行 / balance 那几条判据留在 `test_slot_labels_leave_room_for_four_character_card_names`。
    """
    row = _css_rule(".slot-row")
    assert re.search(r"flex:\s*1 1 0", row), f".slot-row 均分行高：{row}"
    assert re.search(r"display:\s*flex", row), f".slot-row 是横向一行：{row}"
    assert not re.search(r"(?:^|;)\s*height\s*:", row), (
        f".slot-row 不许定高（高度由 flex 分）：{row}"
    )
    zone = _css_rule(".equip-rows")
    assert re.search(r"flex:\s*2 1 0", zone), f".equip-rows 吃掉两行的高度：{zone}"
    assert re.search(r"flex-direction:\s*column", zone), f".equip-rows 是两行叠起来：{zone}"
    # 旧的定宽定高必须从判定行上删掉（装备格的容器已换成两行 `.slot-row`）。
    for selector in (".seat .judge-row", ".self .judge-row"):
        rule = _css_rule(selector)
        assert not re.search(r"calc\((?:36|52) \* var\(--dsu\)\)", rule), (
            f"{selector} 的定高必须删掉（槽尺寸由 flex 决定）：{rule}"
        )
    assert not any("equip-grid" in selector for selector, _ in _css_rules()), (
        "装备格的定宽容器 `.equip-grid` 已被两行 `.slot-row` 取代"
    )
    slot = _css_rule(".mini-slot")
    assert not re.search(r"(?:^|;)\s*height\s*:", slot), (
        f".mini-slot 不许定高（高度由所在行给）：{slot}"
    )
    assert re.search(r"flex:\s*1 1 0", slot), f"槽在同排里均分宽度：{slot}"
    assert not any(
        re.search(r"\.mini-slot[^{,]*\{[^}]*\bheight\s*:", body)
        for selector, body in _css_rules()
        if ".mini-slot" in selector and ".slot-v" not in selector
    ), "判定槽 / 装备槽都不许定高（高度由所在行给）"
    # 行的预算还是从侧栏几何推出来的：对手 188 − 上下 5×2 − 行距 4×2 = 170，三行 ⇒ 56.7/行。
    side = _css_rule(".seat .side-block")
    assert re.search(r"padding:\s*5px", side) and re.search(r"gap:\s*4px", side), (
        f"对手侧栏的内边距 / 行距是行高预算的来源：{side}"
    )
    self_side = _css_rule(".self .side-block")
    assert re.search(r"padding:\s*8px", self_side) and re.search(r"gap:\s*6px", self_side), (
        f"自己的侧栏同理（238 − 16 − 12 = 210，三行 ⇒ 70/行）：{self_side}"
    )


# ---------------------------------------------------------------------------
# damage-fx 票 05：前端消费 —— 覆盖层、队列 / 排播、座位矩形映射
#
# 机械的四半：
# 1. **覆盖层**：`index.html` 的 `#t-damage-fx` 铺满牌桌壳、不吃指针、层级夹在飞行层
#    （18）与弹窗（60）之间；层里那张 canvas 由 `effects.js` 建 / 摘，CSS 只负责铺满。
# 2. **触发点**：只有 `seq` 游标——`stepPlayback` 里紧挨 `fireSkillEventsThrough(record.seq)`
#    的下一行；`applyLiveDelta` / `commitView` 里**没有**（硬约束：不许在回放派生里触发）。
# 3. **排播口径**：相邻错开 120ms、同时在播上限 3 条、只挂 `NORMAL`（spec §演出口径）。
# 4. **两处 fx-core 缺口**（票 04 收口时登记的）：飘字用服务端 `amount` 而不是档位；
#    座位矩形换算成舞台坐标（`u` / 航线 / 两张牌的落点），且**缺省舞台逐字节不变**。
#
# 行为（层寿命 / 错开 / 上限 / 版式作废）归烟测 `U-DMG-01..06`。
# ---------------------------------------------------------------------------

_DAMAGE_FX_LAYER_Z = 19


def _layer_z_index(selector: str) -> int:
    found = re.search(r"z-index:\s*(\d+)", _css_rule(selector))
    assert found is not None, f"{selector} 里找不到 z-index：{_css_rule(selector)}"
    return int(found.group(1))


def test_the_damage_fx_layer_is_a_full_shell_overlay_above_the_flight_layer() -> None:
    """票面 §2：整壳覆盖、`pointer-events:none`、层级在飞行层之上、弹窗之下。"""
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<div\b[^>]*\bid=\"t-damage-fx\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少伤害演出层 #t-damage-fx"
    assert re.search(r'class="[^"]*damage-fx-layer', tag.group(0)), (
        f"层必须带 class=damage-fx-layer：{tag.group(0)}"
    )
    assert "aria-hidden" in tag.group(0), "伤害演出是纯视觉层，必须 aria-hidden"
    assert html.index('id="table-shell"') < html.index('id="t-damage-fx"'), (
        "伤害演出层必须住在 .table-shell 里（座位矩形按壳内坐标量）"
    )

    layer = _css_rule(".damage-fx-layer")
    assert re.search(r"position:\s*absolute", layer), f"层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"层必须铺满壳（inset: 0）：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"层必须裁在壳内：{layer}"
    assert _layer_z_index(".damage-fx-layer") == _DAMAGE_FX_LAYER_Z, (
        "层级取 19：飞行层（18）之上、弹窗（60）之下"
    )
    assert _layer_z_index(".anim-layer") < _layer_z_index(".damage-fx-layer"), (
        "剑光要压在飞行层之上"
    )
    assert _layer_z_index(".damage-fx-layer") < _layer_z_index(".modal"), (
        "永远让位给询问弹窗"
    )

    canvas = _css_rule(".damage-fx-layer canvas")
    assert re.search(r"width:\s*100%", canvas) and re.search(r"height:\s*100%", canvas), (
        f"层里的 canvas 必须铺满整块壳（内部缩放由 JS 换算）：{canvas}"
    )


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
    "damageFxMountCanvas",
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
    "damageClearCanvas",
    "renderDamageFrame",
    "damageRequestFrame",
    "damageStopFrame",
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
    whitelist = STATIC_DIR / "voices"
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
    outside = [path for path in found if whitelist not in path.parents]
    assert not outside, (
        "伤害音效仍**全部现场合成**：白名单之外不得出现音频文件"
        f"（只许 `static/voices/`，用户素材）：{[str(p) for p in outside[:5]]}"
    )
    assert found, "白名单里应当有卡牌语音素材（40 条）——本条不是把「有音频」也禁掉"
    for path in found:
        assert path.suffix.lower() == ".mp3", (
            f"卡牌语音素材只收 mp3（映射表与 MIME 都只认它）：{path}"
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
    assert fields["thunder"] == ["total", "flight", "impact", "fade", "strobe", "flash"], (
        f"雷电的字段集由它自己的 DEFAULT_TIMING 推导：{fields['thunder']}"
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
    }, f"1 点雷没有 strobe / flash，不该硬造：{sorted(thunder['1'])}"
    assert set(thunder["3"]) == {f"damage_fx_thunder_3_{field}" for field in fields["thunder"]}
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
    assert probe["maxTotal"] == 2200
    assert probe["fields"] == ["total", "flight", "impact", "fade", "strobe", "flash"], (
        "雷电不需要剑光的 split（劈屏），但要有 flash（整屏着色闪的强度）"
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
        assert 0 < impact < total <= 2200, (
            f"{variant} 点雷：命中必须落在演出之内、总时长 ≤ 2200，实际 impact={impact} / total={total}"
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
    assert clamps["total"] == 2200, "单档总时长上限 2200（超过会挡住牌桌）"
    assert clamps["impact"] == 400, "impact ≤ total"
    assert clamps["flight"] == 300, "flight ≤ impact"
    assert clamps["fade"] == 200, "impact + fade ≤ total（否则层摘了墨痕还没散）"
    assert clamps["flash"] == 1, "flash 钳在 0..1"
    assert clamps["junk"]["total"] == 1500 and clamps["junk"]["flight"] == 115, (
        "非法值（非数字 / 负数）退回内置默认"
    )
    assert clamps["missing"] == {
        "total": 1600, "flight": 110, "impact": 300, "fade": 700,
        "strobe": 0, "flash": 0.6,
    }, "只改一个键，其余退回内置默认"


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

def test_the_attribute_flash_is_a_colored_sublayer_not_a_table_shell_filter() -> None:
    """spec §整屏效果：火 / 雷的整屏闪走**着色子层**，不是 `#table-shell` 的 `filter`。

    理由（既有注记）：`filter` 会在表壳上建 containing block，把两个 `position: fixed` 的
    子孙（`#t-anim-note` z 9999 / `#t-card-preview` z 55）重新锚定。子层必须：
    绝对定位铺满、不吃指针、`mix-blend-mode: screen`、层级在覆盖画布（19）之上、卡牌预览
    （55）之下；窗口时长复用该档 `strobe`，强度读 `flash`。
    """
    damage_fx = _DAMAGE_FX_JS.read_text(encoding="utf-8")
    sync = _js_function(damage_fx, "damageFlashSync")
    assert 'shell.appendChild(damageFlashNode)' in sync, (
        "着色子层必须挂进 #table-shell（`filter` 之外的合法做法）"
    )
    assert "filter" not in sync, "属性闪不许碰表壳的 filter"
    assert "document.createElement(\"div\")" in sync, "子层是一个普通 div"
    assert "aria-hidden" in sync, "纯视觉层不进无障碍树"
    assert "damageFxFlashSpec" in damage_fx
    spec = _js_function(damage_fx, "damageFxFlashSpec")
    assert "damageFxFamilyFor(nature).flash" in spec, (
        "着色档从家族表取（唯一真源），不在函数里再写一份 if"
    )
    assert "fx-flash-thunder" in damage_fx and "fx-flash-fire" in damage_fx, (
        "两族各有一个颜色档（雷 = 冷白、火 = 暖白）"
    )
    # 无属性那条链仍然是**唯一**写 `#table-shell` filter 的地方。
    assert damage_fx.count("shell.style.filter") == 1, (
        "表壳的 filter 只许灰阶窗口写（属性闪走子层）"
    )
    grayscale = _js_function(damage_fx, "damageGrayscaleSync")
    assert "DAMAGE_FX_GRAYSCALE" in grayscale
    start = _js_function(damage_fx, "startDamagePlay")
    assert "damageGrayscalePush" in start and "damageFlashPush" in start, (
        "两种窗口互斥：家族表挑灰阶 / 着色闪的推入函数（同一段计时器）"
    )
    assert "family.grayscale" in start, "互斥判据读家族表（不是再写一条 if）"
    assert "Number.isFinite(flashValue)" in start and "0.6" in start, (
        "强度读该档 flash（缺省 0.6；0 是合法的『不闪』，不许被 || 吃掉）"
    )
    # 闪的**时机**也住在家族表：剑 / 雷对准命中，火对准爆炸（3 档爆燃 / 4 档天陨）——
    # 用户 2026-11-11 实机反馈：火在箭串中途闪会让人以为伤害已经结算完了。
    assert 'screenAt: "BLAST"' in damage_fx, "火的整屏闪必须对准 BLAST（爆炸），不是 IMPACT"
    assert 'screenAt: "IMPACT"' in damage_fx, "剑 / 雷的窗口仍从命中开始（既有口径不动）"
    assert "family.screenAt" in start, "窗口起点读家族表（时机的唯一真源）"
    assert "screenMs + strobeMs" in start, "窗口长度仍是该档 strobe（起点换了、长度没换）"

    rule = _css_rule(".fx-flash")
    assert re.search(r"position:\s*absolute", rule), f"子层必须绝对定位：{rule}"
    assert re.search(r"inset:\s*0\b", rule), f"子层必须铺满表壳：{rule}"
    assert re.search(r"pointer-events:\s*none", rule), f"子层不能吃指针：{rule}"
    assert re.search(r"mix-blend-mode:\s*screen", rule), f"子层要透出牌桌：{rule}"
    assert _layer_z_index(".fx-flash") > _layer_z_index(".damage-fx-layer"), (
        "子层在覆盖画布之上"
    )
    assert _layer_z_index(".fx-flash") < _layer_z_index(".card-preview"), (
        "子层在卡牌预览（55）之下"
    )
    assert _css_rule(".fx-flash-thunder"), "缺冷白档的 CSS"
    assert _css_rule(".fx-flash-fire"), "缺暖白档的 CSS"
    assert "rgb(226, 240, 255)" in _css_rule(".fx-flash-thunder"), "雷 = 冷白"
    assert "rgb(255, 243, 224)" in _css_rule(".fx-flash-fire"), "火 = 暖白"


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


_CHAIN_MARK_Z = 4


def test_the_chain_mark_replaces_the_dashed_line_everywhere() -> None:
    """`.chain-line` **整体替换**成 `.chain-mark`（spec §硬约束）：不是"再画一条铁索"。

    三处一起换：`seat-view.js:chainMarkNode()`（对手座位）、`index.html` 的常驻
    `#t-self-chain`（自己的座位）、`style.css` 的两条虚线规则。也钉住**保留**的那几样：
    `.chained` 状态类、`#t-self-chain` 的常驻节点 + `hidden` 协议、`title="横置（连环状态）"`、
    z-index ≥ 3（铁索画在阵亡蒙灰之上）。
    """
    stray = []
    for path in sorted(STATIC_DIR.glob("*")):
        if path.suffix not in {".js", ".css", ".html", ".ini"}:
            continue
        if ".chain-line" in path.read_text(encoding="utf-8"):
            stray.append(path.name)
    assert not stray, f".chain-line 必须整体替换成 .chain-mark，这些文件里还有：{stray}"

    seat_view = (STATIC_DIR / "seat-view.js").read_text(encoding="utf-8")
    node = _js_function(seat_view, "chainMarkNode")
    assert 'createElement("canvas")' in node, f"chainMarkNode 必须造一块 canvas：{node}"
    assert '"chain-mark"' in node, f"class = chain-mark：{node}"
    assert '"横置（连环状态）"' in node, f"悬停全文照旧：{node}"
    assert "if (player.chained) block.appendChild(chainMarkNode());" in seat_view, (
        "武将块里仍按 `player.chained` 挂铁索画布（.chained 状态类保留）"
    )
    assert "chainLineNode" not in seat_view, "旧名字 chainLineNode 必须整体换掉"

    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<canvas\b[^>]*\bid=\"t-self-chain\"[^>]*>", html)
    assert tag is not None, "自己的座位：#t-self-chain 必须是常驻 <canvas>"
    assert re.search(r'class="chain-mark"', tag.group(0)), tag.group(0)
    assert re.search(r"\bhidden\b", tag.group(0)), f"节点常驻、只切 hidden：{tag.group(0)}"
    assert 'title="横置（连环状态）"' in tag.group(0), tag.group(0)

    table = (STATIC_DIR / "table.js").read_text(encoding="utf-8")
    assert 'if ($("t-self-chain")) $("t-self-chain").hidden = !player.chained;' in table, (
        "自己的座位仍只切 `hidden`（节点常驻的既有协议）"
    )

    rule = _css_rule(".chain-mark")
    assert re.search(r"position:\s*absolute", rule), f"铁索贴图必须绝对定位：{rule}"
    assert re.search(r"top:\s*0", rule) and re.search(r"bottom:\s*0", rule), (
        f"纵向铺满武将块：{rule}"
    )
    assert re.search(r"left:\s*-10\.5%", rule), f"左沿外扩 10.5%（STATIC.overL）：{rule}"
    assert re.search(r"width:\s*119\.7%", rule), (
        f"宽 = 1 + 10.5% + 9.2%（两端都探出牌沿）：{rule}"
    )
    assert re.search(r"pointer-events:\s*none", rule), f"不吃指针：{rule}"
    assert _layer_z_index(".chain-mark") == _CHAIN_MARK_Z, (
        f"铁索 z-index = 4：在阵亡蒙灰（1）之上、与「阵亡」标签同层（spec §演出口径）"
    )
    assert _layer_z_index(".chain-mark") >= 3, "spec §硬约束：z-index ≥ 3"

    suppress = _css_rule('.seat[data-chain-fx="link"] .chain-mark')
    assert re.search(r"visibility:\s*hidden", suppress), (
        f"入链演出期间藏掉常态铁索（用户口径：演完才挂）：{suppress}"
    )

    # 铁索要探出牌沿：武将块的 `overflow: hidden`（白光 / 牌区的既有裁切，别改那条规则）会把
    # 两端的链头正好切在牌沿上——横置的**对手**座位必须放开裁切，否则"两端都探出"永远不成立。
    assert re.search(r"overflow:\s*hidden", _css_rule(".seat .hero-block")), (
        "既有口径：白光仍裁在武将块内（这一条不许改）"
    )
    open_rule = _css_rule(".seat.opponent.chained .hero-block")
    assert re.search(r"overflow:\s*visible", open_rule), (
        f"横置的对手座位要放开裁切，铁索两端才探得出去：{open_rule}"
    )
    # 自己的武将块只有半个卡宽：外扩会被座位卡裁掉左端、并压到右边的装备槽上 ⇒ 贴图收回牌内。
    self_rule = _css_rule(".self .chain-mark")
    assert re.search(r"left:\s*0", self_rule) and re.search(r"width:\s*100%", self_rule), (
        f"自己的铁索贴图必须收在武将块内（不探出）：{self_rule}"
    )


def test_the_chain_layer_is_its_own_overlay_next_to_the_damage_layer() -> None:
    """`#t-chain-fx` / `.chain-fx-layer` 是**独立**的覆盖层（spec §硬约束）。

    不许往 `#t-damage-fx` 里塞画布：`U-DMG-01c` 正向断言"伤害层里只有一张 canvas"，两张
    演出共用一层会让那条断言失去意义，也会让两套排播互相摘层。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<div\b[^>]*\bid=\"t-chain-fx\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少铁索演出层 #t-chain-fx"
    assert re.search(r'class="[^"]*chain-fx-layer', tag.group(0)), tag.group(0)
    assert "aria-hidden" in tag.group(0), "铁索演出是纯视觉层，必须 aria-hidden"
    assert html.index('id="table-shell"') < html.index('id="t-chain-fx"'), (
        "铁索层必须住在 .table-shell 里（座位矩形按壳内坐标量）"
    )
    assert html.index('id="t-damage-fx"') < html.index('id="t-chain-fx"'), (
        "挨着 #t-damage-fx（排在它之后，两者同 z-index 档）"
    )
    # 伤害层仍是**空**的常驻 div：铁索层不在它里面（各自摘层，互不干扰）。
    assert re.search(r'<div\b[^>]*\bid="t-damage-fx"[^>]*></div>', html), (
        "伤害演出层必须仍是空的常驻 div（铁索层不许塞进它里面）"
    )

    layer = _css_rule(".chain-fx-layer")
    assert re.search(r"position:\s*absolute", layer), f"层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"层必须铺满壳：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"层必须裁在壳内：{layer}"
    assert _layer_z_index(".chain-fx-layer") == _layer_z_index(".damage-fx-layer"), (
        "铁索层与伤害层同一 z-index 档（spec §硬约束）"
    )
    assert _layer_z_index(".chain-fx-layer") < _layer_z_index(".modal"), "永远让位给询问弹窗"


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


def test_the_death_layer_is_its_own_overlay_next_to_the_damage_layer() -> None:
    """`#t-death-fx` / `.death-fx-layer` 是**独立**的覆盖层（spec §硬约束）。

    不许往 `#t-damage-fx` 里塞画布：`U-DMG-01c` 正向断言"伤害层里只有一张 canvas"；
    也不与铁索共层（两套排播各自摘层）。同一 z-index 档，永远让位给询问弹窗。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<div\b[^>]*\bid=\"t-death-fx\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少阵亡演出层 #t-death-fx"
    assert re.search(r'class="[^"]*death-fx-layer', tag.group(0)), tag.group(0)
    assert "aria-hidden" in tag.group(0), "阵亡演出是纯视觉层，必须 aria-hidden"
    assert html.index('id="table-shell"') < html.index('id="t-death-fx"'), (
        "阵亡层必须住在 .table-shell 里（座位矩形按壳内坐标量）"
    )
    assert html.index('id="t-damage-fx"') < html.index('id="t-death-fx"'), (
        "挨着 #t-damage-fx（排在它之后，两者同 z-index 档）"
    )
    # 伤害层仍是**空**的常驻 div：阵亡层不在它里面（各自摘层，互不干扰）。
    assert re.search(r'<div\b[^>]*\bid="t-damage-fx"[^>]*></div>', html), (
        "伤害演出层必须仍是空的常驻 div（阵亡层不许塞进它里面）"
    )

    layer = _css_rule(".death-fx-layer")
    assert re.search(r"position:\s*absolute", layer), f"层必须绝对定位：{layer}"
    assert re.search(r"inset:\s*0\b", layer), f"层必须铺满壳：{layer}"
    assert re.search(r"pointer-events:\s*none", layer), f"层不能吃指针：{layer}"
    assert re.search(r"overflow:\s*hidden", layer), f"层必须裁在壳内：{layer}"
    assert _layer_z_index(".death-fx-layer") == _layer_z_index(".damage-fx-layer"), (
        "阵亡层与伤害层同一 z-index 档（spec §硬约束）"
    )
    assert _layer_z_index(".death-fx-layer") == _layer_z_index(".chain-fx-layer"), (
        "三张演出层同档（互不摘层）"
    )
    assert _layer_z_index(".death-fx-layer") < _layer_z_index(".modal"), "永远让位给询问弹窗"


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
  V.mute(true);
  return JSON.stringify({
    table: V.CARD_VOICES,
    types: Object.keys(V.CARD_VOICES),
    api: ["play", "stopAll", "mute", "unlock", "last", "count"].map((k) => typeof V[k]),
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
    """映射表 = 160 档全部 43 类；有素材恰好 20 类、`null` 恰好 23 类；资产与表一一对应。"""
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
    assert len(voiced) == 20, f"有素材的必须恰好 20 类（40 条 = 20 × 男 / 女）：{sorted(voiced)}"
    assert len(silent) == 23, f"null 的必须恰好 23 类：{sorted(silent)}"
    # `null` 的 23 类 = 22 种装备（**预期终态**，SGS OL 本就没有装备卡语音）+ 【桃】（待补素材）。
    assert silent == equipment | {"peach"}, (
        "静默的只有「22 种装备 + 【桃】」两类：装备是预期终态、桃是待补素材；"
        f"多出来的静默项：{sorted(silent - equipment - {'peach'})}"
    )
    assert "peach" in silent, "【桃】先静默等素材（用户 2026-11-11）"
    for type_id in voiced:
        row = table[type_id]
        assert row["male"] == f"{type_id}_male.mp3", f"{type_id} 的男声文件名：{row['male']}"
        assert row["female"] == f"{type_id}_female.mp3", f"{type_id} 的女声文件名：{row['female']}"
    for type_id in silent:
        assert table[type_id] == {"male": None, "female": None}, (
            f"{type_id} 没有素材 ⇒ 两格都显式 null（不许漏项）：{table[type_id]}"
        )

    # 资产对表：表里每个文件名都存在；目录里没有孤儿（每条 mp3 都被表引用）。
    referenced = {
        row[gender] for row in table.values() for gender in ("male", "female") if row[gender]
    }
    on_disk = {path.name for path in _VOICES_DIR.glob("*.mp3")}
    assert referenced <= on_disk, (
        f"映射表引用了不存在的素材：{sorted(referenced - on_disk)}"
    )
    assert on_disk <= referenced, f"目录里的孤儿素材（没被表引用）：{sorted(on_disk - referenced)}"
    assert len(on_disk) == 40, f"素材必须恰好 40 条（20 类 × 男 / 女）：{len(on_disk)}"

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
    # 测试在读）；形状即 `{type, gender, name, virtual, src, at}`，触发仍只按 type / gender。
    product = card_voice_probe["product"]
    assert product["src"] == "voices/slash_male.mp3", (
        f"产物那条按产物牌型 + 性别查表（不读来源）：{product['src']}"
    )
    assert product["lastKeys"] == ["at", "gender", "name", "src", "type", "virtual"], (
        f"last() 的读数形状必须是 {{type, gender, name, virtual, src, at}}：{product['lastKeys']}"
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
        "fireCardEventsThrough",
        "fireChainEventsThrough",
        "fireDeathEventsThrough",
    ], (
        "stepPlayback 的演出钩子必须依次是 回复 → 技能 → 伤害 → 失去体力 → 卡牌语音 → "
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


def test_the_vital_fx_layer_is_its_own_overlay_next_to_the_damage_layer() -> None:
    """`#t-vital-fx` / `.vital-fx-layer` 是**独立**的覆盖层，且**没有**整屏闪。

    - 层：壳里的常驻空 div、`pointer-events: none`、z 与 `.damage-fx-layer` 同档（19）；
      DOM 排在 `#t-damage-fx` 之后 ⇒ 同 z 下画在伤害层之上（spec §做法 4）；
    - **不碰 `.fx-flash`、不挂 `filter`**：素材页这两套演出没有整屏闪（spec §硬约束）；
    - 层里只放**一张**可见 canvas（跨演出复用），离屏舞台按槽复用、数量随在播数增长。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    tag = re.search(r"<div\b[^>]*\bid=\"t-vital-fx\"[^>]*>", html)
    assert tag is not None, "index.html 里缺少体力演出层 #t-vital-fx"
    assert re.search(r'class="[^"]*vital-fx-layer', tag.group(0)), tag.group(0)
    assert "aria-hidden" in tag.group(0), "体力演出是纯视觉层，必须 aria-hidden"
    assert html.index('id="table-shell"') < html.index('id="t-vital-fx"'), (
        "体力层必须住在 .table-shell 里（座位矩形按壳内坐标量）"
    )
    assert html.index('id="t-damage-fx"') < html.index('id="t-vital-fx"'), (
        "层排在 #t-damage-fx 之后（同 z-index 档 ⇒ 体力画在伤害之上）"
    )
    assert re.search(r'<div\b[^>]*\bid="t-vital-fx"[^>]*></div>', html), (
        "层必须仍是空的常驻 div（画布由排播层挂 / 摘）"
    )

    rule = _css_rule(".vital-fx-layer")
    for pattern, why in (
        (r"position:\s*absolute", "绝对定位"),
        (r"inset:\s*0", "铺满表壳"),
        (r"pointer-events:\s*none", "不吃指针"),
        (r"overflow:\s*hidden", "画布裁在壳内"),
    ):
        assert re.search(pattern, rule), f"层必须{why}：{rule}"
    assert _layer_z_index(".vital-fx-layer") == _layer_z_index(".damage-fx-layer") == 19, (
        "体力层与伤害层同 z-index 档（19）：DOM 在后 ⇒ 画在上面"
    )
    assert _layer_z_index(".vital-fx-layer") < _layer_z_index(".card-preview"), (
        "层在卡牌预览（55）之下"
    )
    assert re.search(r"\.vital-fx-layer canvas\s*\{[^}]*width:\s*100%", _CSS_TEXT), (
        "层里那张 canvas 按层的 CSS 尺寸铺满（view 与 dpr 由 JS 算）"
    )

    body = _strip_js_comments(_VITAL_FX_JS.read_text(encoding="utf-8"))
    assert "fx-flash" not in body, "这两套演出没有整屏闪：不碰 `.fx-flash`"
    assert not re.search(r"\.style\.filter\b|\bfilter\s*:", body), (
        "这两套演出没有整屏闪：不挂 `filter`（spec §硬约束；`Array.filter` 不算）"
    )
    assert "grayscale" not in body, "没有整屏灰阶"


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
function makeSandbox({ promptsText = fileText, overlay = null } = {}) {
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
  const context = vm.createContext({
    console,
    setTimeout: () => 0,
    clearTimeout: () => {},
    fetch: async () => ({ ok: true, status: 200, text: async () => promptsText }),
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

REBUILD_ONLY_DELTAS = frozenset({"skill_gain", "skill_lose", "skill_suppress"})
"""**只触发保守重建**的 delta：技能三态（获得 / 失去 / 失效）不从 delta 派生。

`applyLiveDelta` 的口径是"不可派生的字段一律不猜"（技能可用性只在快照里），故这三条既不
进 `NON_TABLE_DELTAS`（它们**要**重建）、也没有 live 分支；其余 delta 必须二选一地落在
`applyLiveDelta`（派生进 live view）或 `NON_TABLE_DELTAS`（不写快照，纯展示）里。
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


def test_the_target_bar_sits_in_the_reveal_flow_instead_of_over_the_cards() -> None:
    """目标条**不许**绝对定位，正文也**不许**靠固定下内边距给它让位（票 18）。

    旧的 `.reveal-targets { position: absolute; left/bottom }` + `.dialog-body.reveal-body
    { padding-bottom: 52px }` 是"牌面行高度恒定"的假设：牌一换行 / 一滚动，绝对定位的条就
    压在牌面底部（用户实机截图：5 张牌被条切去底部）。修法是让它成为 `.reveal` 的普通弹性
    子项——高度由内容决定，滚动归外层正文槽；**不许**用更大的固定 padding 掩盖。
    """
    bar = re.search(r"\.reveal-targets\s*\{(?P<body>[^}]*)\}", _CSS_TEXT)
    assert bar is not None, "style.css 里找不到 .reveal-targets 规则"
    assert "position" not in bar.group("body"), (
        f"目标条不许再绝对定位（它是 .reveal 正文流里的一行）：{bar.group('body')}"
    )
    assert "padding-bottom: 52px" not in _CSS_TEXT, (
        "给目标条预留的固定下内边距必须删除（牌面行高度不定，固定 padding 一定会再撞）"
    )
    pane = re.search(r"\.dialog-reveal\s*\{(?P<body>[^}]*)\}", _CSS_TEXT)
    assert pane is not None, "style.css 里找不到 .dialog-reveal 规则"
    assert "52px" not in pane.group("body"), (
        f"持久展示正文同样不再给绝对定位的条留高度：{pane.group('body')}"
    )
    assert ".dialog-body.reveal-body" not in _CSS_TEXT, (
        "`reveal-body` 内边距预留随绝对定位一起退役（牌面高度不定）"
    )
    assert ".reveal {\n  display: flex; flex-direction: column" in _CSS_TEXT or re.search(
        r"\.reveal\s*\{[^}]*flex-direction:\s*column", _CSS_TEXT
    ), "目标条要作为 `.reveal` 的弹性子项排在牌面行**下面**"
    # 页面 / 脚本里也不该再出现这个退役的类名（退役要退干净，别留半截接线）。
    for name in ("reveal.js", "modal.js", "pending.js"):
        source = (STATIC_DIR / name).read_text(encoding="utf-8")
        assert "reveal-body" not in source, f"{name} 里还留着已退役的 reveal-body 类"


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


def test_the_avatar_appearance_pins_the_window_size_and_keeps_both_sliders() -> None:
    """用户 2026-11-13 逐字："窗口大小钉死，避免切换化身时频繁改变窗口大小，容易误触"。

    两行面的几何全是**常量**：`.avatar-view` 有固定高度，第一行（化身牌）`overflow-x: auto`
    横向滑块、第二行（技能 + 详细介绍）`overflow-y: auto` 纵向滑块，且两行自己**不设**高度
    ⇒ 切换化身牌只换第二行的内容，容器高度一个字都不变。只读检视窗另有一层**自己的遮罩**
    （可点关闭）与高于询问弹窗（60）的层级。
    """
    view = _css_rule(".avatar-view")
    height = re.search(r"height:\s*calc\((\d+(?:\.\d+)?) \* var\(--dsu\)\)", view)
    assert height is not None, f".avatar-view 必须有固定高度（钉死窗口大小），实际：{view}"
    assert not re.search(r"max-height", view), "钉死的是 height，不是会随内容变的 max-height"

    cards = _css_rule(".avatar-cards")
    assert re.search(r"overflow-x:\s*auto", cards), f"第一行必须是横向滑块：{cards}"
    assert re.search(r"flex:\s*0 0 auto", cards), "第一行高度由内容定（不吃第二行的空间）"
    assert not re.search(r"height:\s*calc", cards), "固定高度只写在 `.avatar-view` 上（两行各让各的）"

    skills = _css_rule(".avatar-skills")
    assert re.search(r"overflow-y:\s*auto", skills), f"第二行必须是纵向滑块：{skills}"
    assert re.search(r"flex:\s*1 1 auto", skills) and re.search(r"min-height:\s*0", skills), (
        "第二行吃掉剩下的高度并自己滚（min-height: 0 是 flex 子项能缩的前提）"
    )
    assert not re.search(r"height:\s*calc", skills)

    backdrop = _css_rule(".avatar-backdrop")
    assert re.search(r"pointer-events:\s*auto", backdrop), "只读窗的遮罩自己吃指针（点是关闭）"
    z_backdrop = re.search(r"z-index:\s*(\d+)", backdrop)
    z_modal = re.search(r"z-index:\s*(\d+)", _css_rule(".avatar-modal"))
    assert z_backdrop is not None and z_modal is not None
    assert int(z_backdrop.group(1)) > 60, "只读窗要压在询问弹窗（z-index 60）之上"
    assert int(z_modal.group(1)) > int(z_backdrop.group(1)), "窗口在它自己的遮罩之上"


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


def test_the_lobby_page_is_a_one_screen_layout() -> None:
    """开局页一屏（spec §5 A5 / 票 03）：常驻工具行 + 左表单/将池摘要 + 右武将技能全文。

    判据分五段（不量几何，量的是"谁管高度"——内容长短只能改滚动区里的内容）：

    1. **工具行**：三颗常驻入口键在 `#view-lobby` 里、在正文两栏**之前**，行高 52 dsu，
       右端两句只读摘要（将池 / 剧本存档）；
    2. **两栏**：左 / 右栏在**同一个 flex 行**里，左栏 760 dsu 写死、右栏弹性；
    3. **开一局面板**：两列固定栅格（`1fr 1fr` + 78 dsu 固定行高），字段顺序（既有 id）
       一个不变，开始键与提示同一行；
    4. **技能全文区**：自己滚（`overflow-y: auto` 且**已登记**），不撑开两侧；
    5. 工具行与开一局面板里**没有** `vh` / `%` 高度（旧位置那三段流式内容已让位）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    lobby_start = html.index('id="view-lobby"')
    table_start = html.index('id="view-table"')

    # 1. 工具行：位置 / 三键顺序 / 行高 / 两句摘要
    toolrow = _lobby_toolrow_html(html)
    assert lobby_start < html.index('id="lobby-toolrow"') < html.index('id="lobby-body"') < table_start, (
        "工具行必须在开局页里、顶栏之后、正文两栏之前"
    )
    key_positions = [toolrow.index(f'id="{key}"') for key in _LOBBY_TOOL_KEYS]
    assert key_positions == sorted(key_positions), (
        f"工具行三键的顺序必须是 剧本 → 将池预设 → 录像：{key_positions}"
    )
    for summary_id in ("lobby-pool-summary", "lobby-script-summary"):
        assert f'id="{summary_id}"' in toolrow, (
            f"工具行右端缺一句只读摘要：#{summary_id}（摘要只是显示，不带动作）"
        )
    toolrow_rule = _css_rule(".design-canvas .toolrow")
    assert re.search(r"height:\s*calc\(52 \* var\(--dsu\)\)", toolrow_rule), (
        f"工具行 = 52 dsu 的常驻行（原型 `.toolrow`）：{toolrow_rule}"
    )
    assert re.search(r"display:\s*flex", toolrow_rule), f"工具行是三键一行：{toolrow_rule}"

    # 2. 两栏：同一个 flex 行；左 760 dsu 固定、右弹性
    body_rule = _css_rule(".design-canvas .lobby-body")
    assert re.search(r"display:\s*flex", body_rule), f"正文两栏必须是 flex 行：{body_rule}"
    left_rule = _css_rule(".design-canvas .lobby-left")
    assert re.search(r"flex:\s*0 0 calc\(760 \* var\(--dsu\)\)", left_rule), (
        f"左栏 = 760 dsu 固定（原型 `.lobby-left`）：{left_rule}"
    )
    right_rule = _css_rule(".design-canvas .lobby-right")
    assert re.search(r"flex:\s*1 1 auto", right_rule), f"右栏必须弹性：{right_rule}"
    assert re.search(r"min-width:\s*0", right_rule), (
        f"右栏要能缩（`min-width: 0`，否则技能全文把两栏一起撑宽）：{right_rule}"
    )
    left_html = html[html.index('id="lobby-left"'):html.index('id="lobby-right"')]
    right_end = html.index("</main>", html.index('id="lobby-right"'))
    right_html = html[html.index('id="lobby-right"'):right_end]
    for needle in ('id="lobby-form"', 'id="pool-summary"'):
        assert needle in left_html, f"左栏 = 开一局面板 + 将池摘要，缺 {needle}"
    for needle in ('id="lobby-hero"', 'id="lobby-heroskills"'):
        assert needle in right_html, f"右栏 = 我的武将 + 技能全文，缺 {needle}"
    # hero-portraits 票 02（裁决 §7①）：立绘挂在 `#lobby-heroskills` 的**左边**，下格那两件
    # 住在 `.lobby-row` 里；上格 `#lobby-hero` 仍在行**之前**（它一个字不动）。
    hero_at = right_html.index('id="lobby-hero"')
    row_at = right_html.index('<div class="lobby-row">')
    portrait_at = right_html.index('id="lobby-portrait"')
    skills_at = right_html.index('id="lobby-heroskills"')
    assert hero_at < row_at < portrait_at < skills_at, (
        "右栏结构必须是「#lobby-hero」→「.lobby-row{ #lobby-portrait → #lobby-heroskills }」："
        f"hero={hero_at} row={row_at} portrait={portrait_at} skills={skills_at}"
    )

    # 3. 开一局面板：两列固定栅格 + 字段顺序不变 + 开始键与提示同一行
    form_end = html.index("</form>", html.index('id="lobby-form"'))
    form = html[html.index('id="lobby-form"'):form_end]
    assert "formgrid" in form, "开一局面板必须是两列固定栅格（`.formgrid`，原型 `.formgrid`）"
    grid_rule = _css_rule(".design-canvas .formgrid")
    assert re.search(r"grid-template-columns:\s*1fr 1fr", grid_rule), (
        f"表单是两列固定栅格：{grid_rule}"
    )
    row_height = re.search(r"grid-auto-rows:\s*calc\((\d+(?:\.\d+)?) \* var\(--dsu\)\)", grid_rule)
    assert row_height is not None and float(row_height.group(1)) == 78.0, (
        f"表单行高是字面 78 dsu（不许按内容伸缩）：{grid_rule}"
    )
    order = ["in-players", "in-ai", "in-deck-profile", "in-seat", "in-timeout",
             "in-seed", "in-pointjiang", "in-my-hero"]
    positions = [form.index(f'id="{field}"') for field in order]
    assert positions == sorted(positions), (
        "字段顺序与既有 id 全不变（只是排版换成两列）：" + str(list(zip(order, positions)))
    )
    assert 'class="row startrow"' in form, "开始键与提示那条必须挂 `.startrow`（固定行高）"
    startrow_at = form.index('class="row startrow"')
    start_at = form.index('id="btn-start"')
    hint_at = form.index('id="lobby-hint"')
    assert startrow_at < start_at < hint_at, (
        "「开始对局」与 `#lobby-hint` 必须在同一条 `.startrow` 里、顺序不变"
    )
    assert "</div>" not in form[startrow_at:hint_at], (
        "开始键与提示之间不许夹着闭合标签（它们要在同一行）"
    )

    # 4. 技能全文区：自己滚 + 已登记；两侧面板不动
    skills_rule = _css_rule(".design-canvas .skilllist")
    assert re.search(r"overflow-y:\s*auto", skills_rule), (
        f"技能全文区必须自己滚（表 C：描述再长也不挤下面任何东西）：{skills_rule}"
    )
    assert re.search(r"flex:\s*1 1 auto", skills_rule) and re.search(r"min-height:\s*0", skills_rule), (
        f"技能全文区吃掉右栏剩下的高度并允许收缩：{skills_rule}"
    )
    assert "max-height" not in skills_rule, (
        f"技能全文区的身高由布局给（不是 max-height）——描述翻倍只改滚动内容：{skills_rule}"
    )
    assert ".design-canvas .skilllist" in _SCROLL_CONTAINERS, (
        "技能全文区是新的滚动区，必须在 `_SCROLL_CONTAINERS` 里登记（spec A4）"
    )
    hero_panel = html[html.index('id="lobby-heroskills"'):html.index('id="lobby-hero-seat"')]
    assert 'id="lobby-skill-list"' in hero_panel, "技能全文那块要有自己的列表槽"

    # 5. 工具行 / 表单里没有视口单位或百分比高度（旧的三段流式内容已让位）
    for selector in (".design-canvas .toolrow", ".design-canvas .lobby-body",
                     ".design-canvas .lobby-left", ".design-canvas .lobby-right",
                     ".design-canvas .formgrid", ".design-canvas .startrow"):
        body = _css_rule(selector)
        for declaration in body.split(";"):
            if ":" not in declaration:
                continue
            prop, value = declaration.split(":", 1)
            if prop.strip() not in {"width", "height", "min-width", "min-height",
                                    "max-width", "max-height", "flex", "flex-basis"}:
                continue
            assert not re.search(r"\b(?:vh|vw)\b|%", value), (
                f"{selector} 的 `{prop.strip()}` 不许读视口单位 / 百分比（版式不随内容/视口变）：{value}"
            )
    lobby_view = html[lobby_start:table_start]
    for moved in ('id="script-panel"', 'id="hero-pool-panel"', 'id="run-list"'):
        assert moved not in lobby_view, (
            f"旧位置必须清干净：{moved} 已搬进窗口，不许还留在 `#view-lobby` 正文里"
        )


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


def test_the_lobby_right_column_shows_a_portrait_and_an_author_footer() -> None:
    """hero-portraits 票 02（spec §2 目标 3 / §3 硬约束 1·5·6·8·9 / 裁决 §7①）：

    「首页右侧点将」= 上格 `#lobby-hero` **一个字不动**，下格变成
    「立绘（左）+ 技能全文（右）」。判据分五段：

    1. **上格不动**：`#lobby-hero` 的 markup 与冻结字面量逐字相同（用户明令）；
    2. **下格结构**：`.lobby-row` 在 `#lobby-right` 里、在 `#lobby-hero` 之后，行内顺序是
       `#lobby-portrait` → `#lobby-heroskills`；`#lobby-skill-list` 仍在技能面板里、
       `#lobby-hero-seat` 之前（既有票 03 的判据不挪）；
    3. **盒子只有一条**：`.design-canvas .lobby-row > .portrait-box` 是
       `aspect-ratio: 530 / 750` + `height: 100%`，**不设固定宽**；`[data-empty]` 变体只换
       底纹、**不许改几何**——这是"有图 / 无图两局版式不跳"的声明盒那半边（节点 / class /
       属性那半边由烟测 `HP2-04` / `HP2-05` 钉，垫片量不了矩形，故这里不假装量几何）；
    4. **作者页脚**：`.author-foot` 是小字 `--dim` + 上方一条虚线；`index.html` 里**没有**
       静态占位（空作者时是零节点，不是空 div）；
    5. **JS 行为口**：全仓只有**一处** `createElement("img")`（在立绘渲染口里）、空位分支在
       造 `img` **之前**返回；作者只在非空时建节点、`textContent = author` 逐字；
       `loadPortraitIndex()` 在 `core.js` 里 fail-open、`main.js:wire()` 与
       `loadHeroCatalog()` 一起调；`renderHeroPool()` 没有长立绘。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")
    core_js = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    main_js = (STATIC_DIR / "main.js").read_text(encoding="utf-8")

    # 1. 上格一个字不动（用户明令）：从 `<section id="lobby-hero"` 到它的 `</section>`。
    hero_at = html.index('<section id="lobby-hero"')
    hero_end = html.index("</section>", hero_at) + len("</section>")
    assert html[hero_at:hero_end] == _LOBBY_HERO_HTML, (
        "`#lobby-hero` 是用户明令「一个字不动」的上格，实得：\n"
        f"{html[hero_at:hero_end]}"
    )

    # 2. 下格结构：`.lobby-row` 在 `#lobby-right` 里、`#lobby-hero` 之后；行内先立绘后技能。
    right_at = html.index('id="lobby-right"')
    right_end = html.index("</main>", right_at)
    row_start, row_end = _lobby_row_bounds(html)
    assert right_at < row_start < row_end < right_end, (
        "`.lobby-row` 必须是 `#lobby-right` 里的那一段（右栏的下格）"
    )
    assert hero_end < row_start, "`.lobby-row` 在 `#lobby-hero` 之后（上格不进这一行）"
    portrait_at = html.index('id="lobby-portrait"')
    skills_at = html.index('id="lobby-heroskills"')
    assert row_start < portrait_at < skills_at < row_end, (
        "行内顺序 = 立绘（左）→ 技能全文（右）："
        f"row={row_start} portrait={portrait_at} skills={skills_at} row_end={row_end}"
    )
    in_row = html[row_start:row_end]
    assert in_row.count('id="lobby-portrait"') == 1 and in_row.count('id="lobby-heroskills"') == 1, (
        "下格只有这两件：一个立绘盒子 + 技能面板（不是第二份结构）"
    )
    hero_panel = html[skills_at:html.index('id="lobby-hero-seat"')]
    assert 'id="lobby-skill-list"' in hero_panel, "技能列表槽仍住在技能面板里（`#lobby-hero-seat` 之前）"

    # 3. 盒子：一条规则声明盒子，空位变体只换底纹。
    row_rule = _css_rule(".design-canvas .lobby-row")
    assert re.search(r"display:\s*flex", row_rule), f"下格是横向一行：{row_rule}"
    assert not re.search(r"flex-direction:\s*column", row_rule), f"下格不是上下堆：{row_rule}"
    assert re.search(r"flex:\s*1 1 auto", row_rule) and re.search(r"min-height:\s*0", row_rule), (
        f"下格吃掉右栏剩下的高度并允许收缩：{row_rule}"
    )
    # 技能面板搬进下格之后不再是右栏的直接子节点：`.panel` 的 12px 流式外边距必须归零，
    # 否则它比 `height: 100%` 的立绘矮 24px（"齐平"就没了）。
    assert re.search(r"margin:\s*0", _css_rule(".design-canvas .lobby-row > .panel")), (
        "下格里的技能面板要把 `.panel` 的流式外边距归零（与立绘齐平）"
    )
    box_rule = _css_rule(".design-canvas .lobby-row > .portrait-box")
    assert re.search(r"aspect-ratio:\s*530\s*/\s*750", box_rule), (
        f"立绘盒子的宽由 530:750 原图比例反推（不裁）：{box_rule}"
    )
    assert re.search(r"height:\s*100%", box_rule), (
        f"立绘高度跟技能面板齐平（`height: 100%`）：{box_rule}"
    )
    assert re.search(r"flex:\s*0 0 auto", box_rule), f"立绘列不参与伸缩：{box_rule}"
    assert not re.search(r"(?:^|;)\s*width\s*:", box_rule), (
        f"立绘盒子**不设固定宽**（宽只能由高 × 530/750 得出）：{box_rule}"
    )
    base_rule = _css_rule(".design-canvas .portrait-box")
    assert re.search(r"position:\s*relative", base_rule), f"立绘盒子是图片的定位父级：{base_rule}"
    assert re.search(r"overflow:\s*hidden", base_rule), f"圆角要裁住图片：{base_rule}"
    img_rule = _css_rule(".design-canvas .portrait-box img")
    for declaration in (r"position:\s*absolute", r"inset:\s*0", r"object-fit:\s*cover"):
        assert re.search(declaration, img_rule), (
            f"图片铺满盒子、原图比例不裁：缺 {declaration}：{img_rule}"
        )
    empty_selectors = [
        one.strip()
        for selector, _ in _css_rules()
        for one in selector.split(",")
        if "data-empty" in one
    ]
    assert any(".portrait-box" in one for one in empty_selectors), (
        "空位态要有可核的样式（纸色斜纹），否则它与有图态的差别只剩 JS 属性"
    )
    geometry = {"width", "height", "min-width", "min-height", "max-width", "max-height",
                "flex", "flex-basis", "aspect-ratio", "position", "inset",
                "top", "bottom", "left", "right"}
    for selector, body in _css_rules():
        if "data-empty" not in selector:
            continue
        for declaration in body.split(";"):
            if ":" not in declaration:
                continue
            prop = declaration.split(":", 1)[0].strip()
            assert prop not in geometry, (
                f"`[data-empty]` 变体不许改盒子的几何（改了有图 / 无图就会跳）："
                f"{selector} 的 `{declaration.strip()}`"
            )

    # 4. 作者页脚：小字 --dim + 上方虚线；index.html 里没有静态占位。
    author_rule = _css_rule(".design-canvas .author-foot")
    assert re.search(r"color:\s*var\(--dim\)", author_rule), f"作者是小字 `--dim`：{author_rule}"
    assert re.search(r"border-top:\s*1px dashed var\(--line\)", author_rule), (
        f"作者页脚上方一条虚线：{author_rule}"
    )
    assert re.search(r"font-size:\s*var\(--f11\)", author_rule), f"作者是更小的一档字：{author_rule}"
    assert re.search(r"flex:\s*0 0 auto", author_rule), f"作者页脚不参与伸缩：{author_rule}"
    assert 'id="lobby-author"' not in html, (
        "作者页脚**不许**静态占位：作者为空时它必须一个节点都不存在（不是空 div）"
    )

    # 5. JS 行为口。「有图 / 空位」两态在首页与详情窗**同一份实现**：`core.js:fillPortraitBox`
    #    （hero-portraits 票 03 把两个落点收成一处，故 img 的创建只在它里面；票 08 起牌桌不出立绘）。
    render_portrait = _function_source(lobby_js, "renderLobbyPortrait")
    assert 'fillPortraitBox($("lobby-portrait"), version && version.name, "portrait-box")' in (
        render_portrait
    ), f"首页立绘走共用的盒子渲染口：{render_portrait}"
    fill_box = _function_source(core_js, "fillPortraitBox")
    assert fill_box.count('createElement("img")') == 1, (
        f"有图分支只造一张 `<img>`：{fill_box}"
    )
    assert "/art/" in fill_box and "encodeURI(" in fill_box, (
        f"src = `/art/` + 索引里的相对路径：{fill_box}"
    )
    assert 'setAttribute("data-empty", "1")' in fill_box, (
        f"空位节点带 `data-empty=\"1\"`：{fill_box}"
    )
    assert fill_box.index('setAttribute("data-empty", "1")') < (
        fill_box.index('createElement("img")')
    ), (
        f"空位分支必须在造 img **之前**返回（空位不发图片请求）：{fill_box}"
    )
    entry = _function_source(lobby_js, "lobbyPortraitEntry")
    assert "portraitEntryFor(" in entry and "version.name" in entry, (
        f"版本对象翻成显示名称、查表本体在 core.js（一份索引）：{entry}"
    )
    core_entry = _function_source(core_js, "portraitEntryFor")
    assert "state.portraits" in core_entry and "[String(name)]" in core_entry, (
        f"索引键 = 显示名称（与 `/api/heroes` 的 `version.name` 同源）：{core_entry}"
    )
    render_author = _function_source(lobby_js, "renderLobbyAuthor")
    assert 'foot.id = "lobby-author"' in render_author and "author-foot" in render_author, (
        f"页脚的 id / class 只在 JS 里挂：{render_author}"
    )
    assert "panel.appendChild(foot)" in render_author, (
        f"页脚 append 到 `#lobby-heroskills` 末尾（它就是最后一个子节点）：{render_author}"
    )
    assert "textContent = author" in render_author, (
        f"作者文本逐字进节点（零正则、零拼接）：{render_author}"
    )
    for forbidden in ("replace(", "slice(", "trim("):
        assert forbidden not in render_author, (
            f"作者文本不许裁 / 拼（前端零正则、零截断）：`{forbidden}` 出现在 {render_author}"
        )
    assert "if (!author) return null;" in render_author, (
        f"作者为空 ⇒ 一个节点都不建：{render_author}"
    )
    assert render_author.index("if (!author) return null;") < render_author.index(
        'createElement("div")'
    ), f"空作者的返回要在造节点之前：{render_author}"
    assert "removeChild(previous)" in render_author, (
        f"换人时旧页脚要摘掉（否则空作者仍留着上一位的页脚）：{render_author}"
    )
    hero_panel_fn = _function_source(lobby_js, "renderLobbyHeroPanel")
    assert "renderLobbyPortrait(version)" in hero_panel_fn, "右栏重画口要一起换立绘"
    assert "renderLobbyAuthor(version)" in hero_panel_fn, "右栏重画口要一起换作者页脚"
    pool_fn = _function_source(lobby_js, "renderHeroPool")
    assert "img" not in pool_fn and "portrait" not in pool_fn, (
        f"将池列表**一行都不铺立绘**（一次 119 张 ≈ 28 MB）：{pool_fn}"
    )
    img_creations = sum(
        path.read_text(encoding="utf-8").count('createElement("img")')
        for path in sorted(STATIC_DIR.glob("*.js"))
    )
    # stage-caption 票 05（用户 2026-11-26）：牌面插图是**第二个**造图口
    # （`card-view.js:cardArtNode`，`static/cards/<type>.png`）。立绘仍只有 `core.js` 那一处；
    # 本条继续守"没有第三个口"——尤其是**将池列表**不许逐个造图（上面那条单独的断言）。
    card_view_js = (STATIC_DIR / "card-view.js").read_text(encoding="utf-8")
    assert img_creations == 2, (
        f"全前端只有两个造图口（立绘 1 + 牌面插图 1）：实际 {img_creations} 处"
    )
    assert core_js.count('createElement("img")') == 1, "立绘渲染口必须仍只有一处"
    assert card_view_js.count('createElement("img")') == 1, "牌面插图口必须只有一处"
    load_index = _function_source(core_js, "loadPortraitIndex")
    assert 'api("/api/portraits")' in load_index, f"拉的是立绘索引端点：{load_index}"
    assert "catch (error)" in load_index and "heroes = {}" in load_index, (
        f"拉失败 ⇒ 空表（fail-open，不抛）：{load_index}"
    )
    assert "state.portraits = heroes" in load_index and "renderLobbyHeroPanel()" in load_index, (
        f"缓存到 `state.portraits` 之后重画右栏（谁后到都重画一次）：{load_index}"
    )
    assert "lobby-hint" not in load_index, (
        f"立绘拉取失败**不写提示**（缺图不是错误态）：{load_index}"
    )
    assert re.search(r"portraits:\s*\{\}", core_js), (
        "`state.portraits` 的初值是空表（出厂无立绘 = 全空位，不报错）"
    )
    wire_fn = _function_source(main_js, "wire")
    assert "loadHeroCatalog()" in wire_fn and "loadPortraitIndex()" in wire_fn, (
        f"启动时与 `loadHeroCatalog()` 一起拉立绘索引：{wire_fn}"
    )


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
        "将池摘要面板里要有「打开将池预设」的第二个入口（同一扇窗）"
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

_POOL_KINGDOM_KEYS = ("wei", "shu", "wu", "qun", "shen")
"""势力枚举值的界面顺序（= `KINGDOM_LABELS` 的键序；中文标签全仓只有那一张表）。"""

_POOL_KINGDOM_LABELS = ("魏", "蜀", "吴", "群", "神")
"""那五个汉字：**不许**出现在窗口的静态 markup 里（标签由 `lobby.js` 按表填）。"""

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


def test_the_pool_window_keeps_the_row_shape_and_has_the_filters() -> None:
    """票 04 / spec A6：L 窗里 = 固定筛选区 + **唯一内滚**的列表，行形状仍是 `versions + 1`。

    判据分四段（几何由 bsk 那一遍量，这里钉的是"谁在哪"与"谁重绘谁"）：

    1. **固定筛选区**：搜索框 / 五颗势力复选（顺序 = 枚举顺序、带 `aria-pressed`）/ 一颗
       全开关键（**不**带 `aria-pressed`：它是单一动作键，不参与复选）/ 读数，全在
       `#hero-pool` **之前**；`#hero-pool` 仍是那个列表容器；
    2. **标签只有一份**：那五个汉字不许出现在窗口 markup 里——标签由 `lobby.js` 按
       `KINGDOM_LABELS` 填，抄第二份表就红；
    3. **固定区与滚动区分层**（spec §3.2）：`LOBBY_WINDOWS` 的 pool 条目带
       `layout: "split"`，`.pw-body[data-layout="split"]` 是 flex 竖列 + `overflow: hidden`；
       `.hero-pool` 是**唯一**内滚区（已登记）；固定区不许自己滚；
    4. **行形状**：`renderHeroPool` 只在行上 `appendChild` **名 + 版本格**（两处，不靠包装
       节点凑 `versions + 1`），行里的事件挂**列表容器**（委托），重绘不丢处理器。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    panel = _pool_panel_html(html)
    lobby_js = (STATIC_DIR / "lobby.js").read_text(encoding="utf-8")

    # 1. 固定筛选区：位置 / 顺序 / 复选语义
    for needle in ('id="pool-search"', 'id="btn-pool-all"', 'id="pool-count"',
                   'id="hero-pool"'):
        assert needle in panel, f"将池窗缺固定区节点：{needle}"
    assert panel.index('id="pool-search"') < panel.index('id="hero-pool"'), (
        "搜索框在固定区（列表之前）：输入事件不许重建它"
    )
    assert panel.index('id="btn-pool-all"') < panel.index('id="hero-pool"'), (
        "全开/关键在固定区（列表之前）"
    )
    assert panel.index('id="pool-count"') < panel.index('id="hero-pool"'), "读数在固定区"
    kingdom_positions = []
    for kingdom, label in zip(_POOL_KINGDOM_KEYS, _POOL_KINGDOM_LABELS):
        needle = f'data-kingdom="{kingdom}"'
        assert needle in panel, f"将池窗缺 {label} 势力的复选键（{needle}）"
        kingdom_positions.append(panel.index(needle))
        button = panel[panel.rindex("<button", 0, panel.index(needle)):panel.index(">", panel.index(needle))]
        assert 'aria-pressed="false"' in button, (
            f"{label} 键是**复选**：静态缺省要带 aria-pressed=\"false\"：{button}"
        )
    assert kingdom_positions == sorted(kingdom_positions), (
        f"五颗势力键的顺序必须是 魏 / 蜀 / 吴 / 群 / 神：{kingdom_positions}"
    )
    assert panel.index('id="pool-search"') < kingdom_positions[0], (
        "势力键跟在搜索框后面（原型 `.pool-line` 的行序）"
    )
    all_button = panel[panel.rindex("<button", 0, panel.index('id="btn-pool-all"')):
                       panel.index(">", panel.index('id="btn-pool-all"'))]
    assert "aria-pressed" not in all_button, (
        f"全开/关是**一颗单一动作键**，不参与上面的复选（不许带 aria-pressed）：{all_button}"
    )

    # 2. 五颗势力键的中文标签只有一份（`KINGDOM_LABELS`）：markup 里一个汉字都不许有
    for label in _POOL_KINGDOM_LABELS:
        assert label not in panel, (
            f"窗口 markup 里出现了「{label}」：中文标签表全仓只有 `lobby.js:KINGDOM_LABELS`"
            " 一份（票 03 那张），按表填、别抄第二份"
        )
    tables = {path.name: path.read_text(encoding="utf-8").count("KINGDOM_LABELS = {")
              for path in sorted(STATIC_DIR.glob("*.js"))}
    assert {name: count for name, count in tables.items() if count} == {"lobby.js": 1}, (
        f"势力中文标签表必须只有一份、且在 lobby.js：{tables}"
    )
    wire = _lobby_js_function("wirePoolWindow")
    assert "kingdomLabel(" in wire, (
        "五颗势力键的文字要按 `KINGDOM_LABELS` 填（`kingdomLabel()`），不另写一份标签"
    )

    # 3. 固定区与滚动区分层（spec §3.2 / 原型缺陷 1）
    table = re.search(r"const LOBBY_WINDOWS = \{(?P<body>.*?)\n\};", lobby_js, re.S)
    assert table is not None, "lobby.js 里找不到三扇窗的档位表 `LOBBY_WINDOWS`"
    pool_entry = re.search(r"\bpool:\s*\{(?P<entry>[^}]*)\}", table.group("body"))
    assert pool_entry is not None, f"档位表里缺将池那一扇：{table.group('body')}"
    assert re.search(r'layout:\s*"split"', pool_entry.group("entry")), (
        "将池窗打开时正文槽必须带 data-layout=\"split\""
        f"（否则 `.pool-list` 的 flex 是死的、筛选行被顶走）：{pool_entry.group('entry')}"
    )
    split = _css_rule('.pw-body[data-layout="split"]')
    for declaration in ("display: flex", "flex-direction: column", "overflow: hidden"):
        assert re.search(rf"{declaration}", split), (
            f"`.pw-body[data-layout=\"split\"]` 必须带 `{declaration}`：{split}"
        )
    list_rule = _css_rule(".hero-pool")
    assert re.search(r"overflow-y:\s*auto", list_rule), (
        f"列表区自己滚（唯一内滚区）：{list_rule}"
    )
    assert ".hero-pool" in _SCROLL_CONTAINERS, "`.hero-pool` 是滚动区，必须在登记表里"
    fixed = _css_rule(".pool-panel .pool-fixed")
    assert re.search(r"flex:\s*0 0 auto", fixed), (
        f"固定筛选区不参与伸缩（flex: 0 0 auto）：{fixed}"
    )
    assert "overflow-y" not in fixed, f"固定筛选区不许自己滚：{fixed}"

    # 3b. 固定区**不许顶出窗**（spec §3.2 的另一半，票 10 / review 修复 C）：固定行的每一段
    #     都必须能缩到窗宽以内——否则 `.pw{overflow:hidden}` 会直接裁掉全开关键或读数。
    #     行高不许变（读数不换行）：窗 rect 只由 data-size 与内容行数决定，不随筛出数变。
    assert re.search(r"min-width:\s*0", fixed), (
        f"固定筛选区要能收缩（min-width: 0），否则窄视口整块把行顶出窗：{fixed}"
    )
    line = _css_rule(".pool-panel .pool-line")
    for declaration in (r"min-width:\s*0", r"flex-wrap:\s*nowrap"):
        assert re.search(declaration, line), (
            f"筛选行要能收缩且**不换行**（换行会让行高变、窗 rect 跟着变）：缺 {declaration}：{line}"
        )
    search_rule = _css_rule(".pool-panel .pool-search")
    assert re.search(r"flex:\s*0 1 calc\(300 \* var\(--dsu\)\)", search_rule), (
        "搜索框基准 300dsu 但**可缩**（`flex: 0 1`）：`0 0` 时窄视口它自己就把全开关键顶出窗："
        f"{search_rule}"
    )
    assert re.search(r"min-width:\s*0", search_rule), (
        f"搜索框的最小尺寸要放开（`min-width: 0`）：input 的自动最小宽度会挡住收缩：{search_rule}"
    )
    count_rule = _css_rule(".pool-panel .pool-count")
    for declaration in (r"flex:\s*0 1 auto", r"min-width:\s*0",
                        r"overflow:\s*hidden", r"text-overflow:\s*ellipsis",
                        r"white-space:\s*nowrap"):
        assert re.search(declaration, count_rule), (
            f"读数要允许**省略号**（可缩、单行、不顶出窗）：缺 {declaration}：{count_rule}"
        )

    # 4. 行形状：只在行上 append 名 + 版本格；事件挂列表容器（委托）
    render = _lobby_js_function("renderHeroPool")
    assert render.count("row.appendChild(") == 2, (
        "每行只 append 两个东西：真名 + 版本格循环（行 children = versions + 1，靠的是"
        f"不包包装节点）：{render}"
    )
    assert "label" in render and "cell" in render, f"两处 append 是名与版本格：{render}"
    assert "box.appendChild(row)" in render, "行挂在列表容器 `#hero-pool` 上"
    assert "addEventListener" not in render, (
        "行的事件走**委托**（挂在 `#hero-pool` 上）：渲染口里不许给格子挂处理器，"
        f"否则每次重绘都要重挂（重绘就丢）：{render}"
    )
    assert "pool-search" not in render, (
        f"列表重绘口不许碰搜索框节点（spec §3.1：input 事件只重绘它自己之外的部分）：{render}"
    )
    assert lobby_js.count('addEventListener("contextmenu"') == 1, (
        "右键点将只有一处（委托在列表容器上）"
    )
    wire = _lobby_js_function("wirePoolWindow")
    for event in ("input", "compositionstart", "compositionend"):
        assert re.search(rf'addEventListener\("{event}"', wire), (
            f"搜索框要接 `{event}`（中文合成期不筛）：{wire}"
        )
    assert re.search(r'list\.addEventListener\("click"', wire), (
        f"列表行的左键（禁 / 恢复）走容器上的委托：{wire}"
    )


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


def test_the_broken_save_reason_is_red_text_not_a_dim_note() -> None:
    """票 04 §5 / 票 20：「坏档 ⇒ 一行**红字** `reason`」——红是判据，不是形容词。

    坏档那行必须自己有一条规则、颜色是红系，而不是复用灰色的 `.dim` 或强调色
    `--accent`（强调色是按钮的色，红字是"这一屏出了事"）。
    """
    reason = _css_rule(".script-reason")
    color = re.search(r"color:\s*#([0-9a-fA-F]{6})", reason)
    assert color is not None, f"坏档那行要自己写死颜色（不靠继承）：{reason}"
    red, green, blue = (int(color.group(1)[at : at + 2], 16) for at in (0, 2, 4))
    assert red > 120 and red > green + 40 and red > blue + 40, (
        f"坏档那行必须是红字（实得 #{color.group(1)}）"
    )
    assert re.search(r"font-weight:\s*(?:600|700|bold)", reason), (
        f"红字要够重（坏档不静默）：{reason}"
    )
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<p id="script-broken-reason" class="script-reason">' in html, (
        "坏档那行的节点必须挂 `.script-reason`（红字规则的唯一消费者）"
    )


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
        'id="script-node-card-seats"',
        'id="script-node-card-enemies"',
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


def test_the_board_nodes_are_64px_icons_and_status_colors_belong_to_the_board() -> None:
    """票 05 UI-1：节点**统一 64×64、只放图标**；状态色只属于玩家视角的棋盘。

    - 图标按钮自己的一条 CSS 规则钉死 64×64，标题在它上方、自己一条规则；
      （票面写的"65,536 px²"与 64×64 在算术上不自洽——64×64 = 4,096 px²。硬判据取
      **尺寸**：spec §4 与票 05 UI-1 都写"统一 64×64"，面积按 64×64 算，见票 21 的
      `## Answer` 的明说读法。）
    - Boss 图标是**红色**感叹号（红是判据，不是形容词）；
    - 五个状态各有一条规则（分数色），且这些类名只出现在 `script-board.js`——编辑器语境
      由渲染器按 `mode` 决定不写它们（烟测 `M7-21m` 钉"同一节点在编辑器语境下零 st-* 类"）；
    - 不新增图片资源：图标是内联 SVG，不是 `<img>` / `background-image`。
    """
    button = _css_rule(".script-node-button")
    width = re.search(r"width:\s*(\d+)px", button)
    height = re.search(r"height:\s*(\d+)px", button)
    assert width is not None and height is not None, f"节点按钮要有明确的 64×64：{button}"
    assert int(width.group(1)) == int(height.group(1)) == 64, (
        f"节点统一 64×64（65,536 px²），实得 {width.group(1)}×{height.group(1)}"
    )
    assert int(width.group(1)) ** 2 == 4096, "64×64 = 4,096 px²（票面的 65,536 是算错的面积）"

    title = _css_rule(".script-node-title")
    assert re.search(r"position:\s*absolute", title), f"标题要能定位在节点上方：{title}"

    boss = _css_rule(".script-icon-boss")
    color = re.search(r"color:\s*#([0-9a-fA-F]{6})", boss)
    assert color is not None, f"Boss 图标要自己写死颜色：{boss}"
    red, green, blue = (int(color.group(1)[at : at + 2], 16) for at in (0, 2, 4))
    assert red > 140 and red > green + 60 and red > blue + 60, (
        f"Boss = 红色感叹号（实得 #{color.group(1)}）"
    )

    renderer = _BOARD_JS.read_text(encoding="utf-8")
    for status in ("current", "available", "completed", "closed", "blocked"):
        assert _css_rule(f".script-node-button.st-{status}"), (
            f"状态色缺规则：.script-node-button.st-{status}"
        )
        assert f'key: "{status}"' in renderer, (
            f"状态 {status} 必须由棋盘渲染器的状态派生给出（唯一的类名来源）"
        )
    # 状态类只有一个出口：渲染器里那一处模板串。别的脚本再拼一个 `st-` 就会在这里变红。
    emitters = [
        path.name
        for path in sorted(STATIC_DIR.glob("*.js"))
        if re.search(r"[`\"']st-", path.read_text(encoding="utf-8"))
    ]
    assert emitters == ["script-board.js"], (
        f"状态类只该由棋盘渲染器拼（实得 {emitters}）"
    )
    assert renderer.count("`st-${state.key}`") == 1, (
        "状态类的唯一出口是 `st-${state.key}`（一处）"
    )
    assert 'mode === "editor"' in renderer, (
        "渲染器必须按 mode 决定画不画状态色（编辑器语境不画）"
    )
    assert "<svg" in renderer and "<img" not in renderer, (
        "六种图标用内联 SVG，不新增图片资源（无 <img>）"
    )
    assert "createElementNS" not in renderer, (
        "图标走 innerHTML 的内联 SVG（经典脚本 + 垫片可跑），不手写命名空间"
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


def test_the_board_page_is_a_board_and_a_fixed_hud() -> None:
    """票 05 / spec A7：左棋盘**自伸缩** + 右 HUD **固定 300dsu**（不是弹性宽度、不读视口）。

    四条机械判据：

    1. 两栏是**同一个 flex 行**里的兄弟：`.board-body { display: flex }`（不是 column），
       先 `#script-board-main`（弹性）后 `#script-hud`（定宽）；
    2. HUD 的宽是字面 `flex: 0 0 calc(390 * var(--dsu))`（2026-12-02 剧本棋盘 UI 专项：
       出战 2×2 要放下，300 不够）——判据落在规则体上，不是"某个类存在"；
       且 HUD 的各行 / 各格用固定高度，**没有随背包 / 遗物数量变的百分比高度**；
    3. 棋盘 stage **填满**容器（`height: 100%`）：一屏 8 列、节点不缩放，放不下靠**纸内拖拽**；
    4. 棋盘区**不再滚**：`.design-canvas .board-stage-scroll` 是 `overflow: hidden`，
       且**不**在滚动区表里（滚动退役，表与 CSS 必须一致）；
    5. 渲染器只在棋盘语境走 `compact`（编辑器默认逐字节不变）。
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()

    board_view = _element(builder.root, element_id="view-script-board")
    assert board_view is not None, 'index.html 里找不到 <main id="view-script-board">'
    body = _element(board_view, class_name="board-body")
    assert body is not None, "棋盘页正文必须是 `.board-body` 这一行（左棋盘 + 右 HUD）"
    columns = [
        child["attrs"].get("id") or ""
        for child in body["children"]
        if child["tag"] in {"section", "div", "aside"}
    ]
    assert columns == ["script-board-main", "script-hud"], (
        "正文一行两栏的次序 = 左手卷舞台（弹性）+ 右战备栏（定宽），实得 "
        f"{columns}"
    )
    for needle in _BOARD_HUD_IDS:
        assert f'id="{needle}"' in html, f"棋盘 / HUD 少了挂载点：{needle}"
    assert _element(body, element_id="script-hud-actions") is not None, (
        "HUD 的动作区必须是两栏里的静态挂载点（背包键由它按 `pending` 挂 / 摘）"
    )

    body_rule = _css_rule(".design-canvas .board-body")
    assert re.search(r"display:\s*flex", body_rule), (
        f"两栏必须是同一 flex 行：{body_rule}"
    )
    assert not re.search(r"flex-direction:\s*column", body_rule), (
        f"两栏不是上下堆：内容是行，不是列：{body_rule}"
    )
    main_rule = _css_rule(".design-canvas .board-scene")
    assert re.search(r"flex:\s*1 1 auto", main_rule), (
        f"手卷舞台是弹性栏（战备栏定宽、地图吃剩下的宽）：{main_rule}"
    )
    hud_rule = _css_rule(".design-canvas .board-rail")
    assert re.search(r"flex:\s*0 0 calc\(390 \* var\(--dsu\)\)", hud_rule), (
        f"战备栏的宽必须是字面 390dsu（不是弹性宽度）：{hud_rule}"
    )
    assert not re.search(r"flex:\s*1", hud_rule), f"HUD 不许吃剩余宽度：{hud_rule}"
    assert not _VH_VW_GEOMETRY.search(hud_rule), f"HUD 的几何不许读视口：{hud_rule}"

    # HUD 的每一行 / 每一格都是固定高度：数量只改格里的字，不改版式。
    for selector, rule_body in _css_rules():
        if "hud" not in selector:
            continue
        for declaration in rule_body.split(";"):
            if ":" not in declaration:
                continue
            prop, value = declaration.split(":", 1)
            if "height" not in prop.strip():
                continue
            assert "%" not in value, (
                f"HUD 里不许有随数量变的百分比高度（`{prop.strip()}:{value.strip()}`，"
                f"选择器：{selector}）"
            )
            assert value.strip() != "auto", (
                f"HUD 的行高不许交给内容（`{prop.strip()}:auto`，选择器：{selector}）"
            )
    for selector in (".design-canvas .hud-equip", ".design-canvas .hud-relics"):
        rule_body = _css_rule(selector)
        assert re.search(r"grid-auto-rows:\s*calc\(", rule_body), (
            f"固定格数的网格必须写死行高（`grid-auto-rows`）：{selector} → {rule_body}"
        )

    stage_rule = _css_rule(".design-canvas .board-scene > .script-board-stage")
    assert not _VH_VW_GEOMETRY.search(stage_rule), (
        f"stage 的高度不许读视口单位（不是 16:9 / 视口比例）：{stage_rule}"
    )
    assert re.search(r"position:\s*absolute", stage_rule) and re.search(r"inset:\s*0", stage_rule), (
        "stage 绝对铺满手卷舞台（照原型 `.map-stage { position:absolute; inset:0 }`）："
        f"{stage_rule}"
    )
    board_js = _BOARD_JS.read_text(encoding="utf-8")
    assert "script-board-stage" in board_js, "stage 的落点由棋盘脚本管（没有第二个宿主）"
    assert "SCRIPT_COMPACT_ICON = 36" in board_js and "SCRIPT_COMPACT_COLS = 8" in board_js, (
        "compact 的两个定值（36 图标 / 一屏 8 列）必须是具名常量"
    )
    assert "compact: true" in board_js, "只有棋盘语境给渲染器传 compact（编辑器默认不变）"

    scroll_rule = _css_rule(".script-board-scroll")
    assert re.search(r"width:\s*114%", scroll_rule) and re.search(r"left:\s*-7%", scroll_rule), (
        f"纸比棋盘区宽 14%（照原型 `.map-scroll`）；平移靠纸内拖拽：{scroll_rule}"
    )
    assert ".design-canvas .board-stage-scroll" not in _SCROLL_CONTAINERS, (
        "滚动已退役的棋盘区**不许**留在滚动区表里（表与 CSS 必须一致）"
    )
    assert ".board-stage-scroll" not in html, (
        "滚动区那层壳已经退役（纸本身铺满舞台），DOM 里不许再出现"
    )


def test_the_board_stage_never_takes_an_inline_height() -> None:
    """2026-12-02 实机 bug 的根治：stage 的高度只由 CSS 给（绝对铺满手卷舞台）。

    旧版在空档分支写内联 `height: 0px`、画棋盘时再清掉——那对组合在 flex 链上能把整块
    棋盘压成 0（实机整块棋盘不可见；烟测垫片没有布局引擎，量不出来）。现在改为
    `.board-scene > .script-board-stage { position: absolute; inset: 0 }`，JS **一个**内联
    高度都不写：这条判据钉住"不会再有人把高度写回 JS"。
    """
    board = _BOARD_JS.read_text(encoding="utf-8")
    render = _function_source(board, "scriptBoardRender")
    clear = _function_source(board, "scriptBoardSync")
    assert "stage.style.height" not in render, "画棋盘时不许写内联 stage 高度（高度归 CSS）"
    assert "stage.style.height" not in clear, "收棋盘时也不许写内联 stage 高度"
    assert '0px' not in render.split("scriptBoardRender")[0], (
        "渲染入口里不许再有 `0px` 那条旧的收高写法"
    )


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
        'id="btn-script-loadout-discard"',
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
        "btn-script-loadout-discard",
        "script-face",
    ):
        assert element_id in stash_ids, f"整备 / 节点面的挂载点缺件：{element_id}"
    for needle in ('data-rows="6"', 'data-cols="4"'):
        assert needle in html, f"整备面 4×6 的静态标注缺件：{needle}"
    assert html.index('id="board-window-stash"') > html.rindex("</main>"), (
        "寄存格仍在**所有 <main> 之外**（与窗壳同一个姿势；否则会被 display:none 的祖先藏掉）"
    )

    grid = _css_rule(".script-loadout-grid")
    assert "repeat(4" in grid, f"24 格是 4 列 × 6 行（判据在 CSS 的这一行）：{grid}"

    source = _loadout_source()
    for needle in (
        "const SCRIPT_BACKPACK_SLOTS = 24;",
        "const SCRIPT_LOADOUT_COLS = 4;",
        "const SCRIPT_LOADOUT_ROWS = 6;",
        "const SCRIPT_RELIC_SLOTS = 6;",
        'scriptNode("span", "script-slot-badge", equipped ? "出战" : "")',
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


def test_event_options_mark_costs_and_gains_with_chips() -> None:
    """2026-12-02：事件选项的后果分「代价 / 收益」两色 chip（负数或断路 = 朱，其余 = 绿）。

    判据只落在**显示层**：`scriptFaceEffectIsCost` 读的就是 `option.effects` 的数值符号，
    文案仍由 `scriptFaceEffectText` 产出（一个字不改）；前后端不在这里算账。
    """
    source = _loadout_source()
    face = _function_source(source, "scriptFaceRenderEvent")
    assert "event-chip" in face and "is-cost" in face and "is-gain" in face, (
        "事件选项的后果要包成 `event-chip`（代价 / 收益两色）"
    )
    cost = _function_source(source, "scriptFaceEffectIsCost")
    assert '"close_node"' in cost and "amount < 0" in cost, (
        f"代价判形 = 负数或断路：{cost}"
    )
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".event-chip.is-cost" in style and ".event-chip.is-gain" in style, (
        "两色 chip 要有自己的样式"
    )


def test_shop_settlement_flies_coins_to_the_topbar() -> None:
    """2026-12-02：商店结算后铜钱从结算正文飞向木牍条的「铜钱」牌（只做表现）。

    真扣钱是服务端这笔 settle 的事实；这里只把「货担目录价之和」当动画的读数。
    """
    source = _loadout_source()
    result = _function_source(source, "scriptSettleShowResult")
    assert "cartSpent" in result and "SgsStreak.flyTo" in result, (
        "结算结果里要有铜钱回流光"
    )
    assert 'data-res="coins"' in result, "落点是木牍条的铜钱牌（不是别的计数）"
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
    - 棋盘 `scriptBoardReachFog` 只在 `random_one` 且没有 pending 时铺雾层 + 「雾」印；
    - 进下一个节点清空提示（`scriptBoardEnterNodeNow`），刷新后没有提示就不画。
    """
    loadout = _loadout_source()
    choose = _function_source(loadout, "scriptFaceChooseEvent")
    assert '"open_reach"' in choose and "reachHint" in choose, (
        f"事件选项要把 open_reach 记成提示：{choose}"
    )
    board = _BOARD_JS.read_text(encoding="utf-8")
    fog = _function_source(board, "scriptBoardReachFog")
    assert '"random_one"' in fog and "script-fog-layer" in fog and "script-fog-seal" in fog, (
        f"雾只在 random_one 下铺：{fog}"
    )
    # 2026-12-02：进节点拆成 fetch / apply 两段（黑场之后才 apply）；清提示那一行在 apply 里。
    enter = _function_source(board, "scriptBoardEnterNodeApply")
    assert "state.script.reachHint = null" in enter, "进下一个节点要清掉提示"
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".script-fog-layer" in style and ".script-fog-seal" in style, "雾层与雾印要有样式"


def test_the_shop_window_can_be_collapsed_to_a_float_button() -> None:
    """2026-12-02：商店是**可收放弹窗**——收起时留一枚「行商」木牌，点开再铺开。

    三条机械判据：收起键在商店的 action 区里（`#script-shop-collapse`）；收起 = 关窗 +
    显示木牌；展开 = 收木牌 + 走「当前节点的面」那扇唯一的窗。
    """
    source = _loadout_source()
    shop = _function_source(source, "scriptFaceRenderShop")
    assert "script-shop-collapse" in shop and "scriptShopCollapse()" in shop, (
        "商店 action 区要有「收起 · 看地图」这一键"
    )
    collapse = _function_source(source, "scriptShopCollapse")
    assert "scriptBoardWindowClose()" in collapse and "scriptShopFloatShow()" in collapse, (
        f"收起 = 关窗 + 留木牌：{collapse}"
    )
    expand = _function_source(source, "scriptShopExpand")
    assert "scriptShopFloatHide()" in expand and "scriptBoardFaceWindowOpen()" in expand, (
        f"展开 = 收木牌 + 重开那扇窗：{expand}"
    )
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".script-shop-float" in style, "木牌要有自己的样式（右下角）"
    # 摊位场景（2026-12-02 续）：篷檐 / 招牌 / 货架 / 柜台都在商店面里，货架格仍是
    # `.script-face-row`（判据与烟测不动）。
    assert "script-shop-scene" in shop and "script-shop-shelf" in shop, (
        "商店面要有摊位场景与货架"
    )
    assert "shop-counter" in shop and "货担" in shop, "柜台要读货担件数与合计"


def test_the_bag_button_is_absent_while_a_node_is_in_progress() -> None:
    """spec §8 R6：`pending` 非空（节点进行中）⇒ HUD 动作区里**没有**「背包」这颗键。

    不是 `disabled`、不是 `hidden`——**DOM 里少一个节点**。三条机械判据：

    1. 动作区的判据是服务端棋盘体的 `pending`（`scriptLoadoutPending()`），不是本地旗标；
    2. `pending` 非空那条分支只**摘**键（`removeChild`），没有任何创建 / 插入语句
       （"有创建语句 ⇒ 红"）；
    3. 动作区自己的函数里不许出现 `disabled`（置灰 = 另一回事，票 22 的"入口不存在"同理）。
    """
    source = _loadout_source()
    actions = _function_source(source, "scriptHudActions")
    assert "scriptLoadoutPending()" in actions, (
        f"动作区的判据必须是服务端棋盘体的 `pending`：{actions}"
    )
    assert "disabled" not in actions, (
        "节点进行中不是「置灰」——这颗键根本不该存在（不许写 disabled）"
    )
    assert "createElement" not in actions and "appendChild" not in actions, (
        "动作区自己不创建那颗键（创建只有一处、与 `pending` 无关），否则判据读不出来"
    )
    start = actions.index("if (scriptLoadoutPending()) {")
    end = actions.index("\n  }", start)
    blocked = actions[start:end]
    assert "removeChild" in blocked, (
        f"`pending` 非空时要把那颗键从动作区摘掉：{blocked}"
    )
    for banned in ("createElement", "appendChild", "insertBefore", "disabled", "hidden"):
        assert banned not in blocked, (
            f"`pending` 非空那条分支里不许出现 `{banned}`（不是置灰 / 不是隐藏 / 不是创建）"
        )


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
    render = _function_source(source, "scriptLoadoutRender")
    assert "discard.hidden = !editable" in render, "节点内「丢弃」整键收起（入口不存在）"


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


def test_the_panel_window_sizes_are_literal_design_units() -> None:
    """面板窗三档是**字面常量**：宽高写死、不随内容变（spec A2 / 票 02 §2）。

    验收口径是「同档多扇窗尺寸相同」——所以判据必须落在 CSS 规则体里的两条字面算式上，
    不能靠"某个类存在"或全文搜索。`#script-confirm` 仍是**一份**壳（升级而不是新造）。
    """
    for size, (width, height) in _PANEL_WINDOW_SIZES.items():
        body = _css_rule(f'.pw[data-size="{size}"]')
        assert re.search(rf"width:\s*calc\({width} \* var\(--dsu\)\)", body), (
            f"`.pw[data-size=\"{size}\"]` 的宽必须是字面 {width} dsu，实际：{body}"
        )
        assert re.search(rf"height:\s*calc\({height} \* var\(--dsu\)\)", body), (
            f"`.pw[data-size=\"{size}\"]` 的高必须是字面 {height} dsu，实际：{body}"
        )
        assert "max-width" not in body and "max-height" not in body, (
            f"窗的尺寸不许随内容伸缩（不许 max-*）：{body}"
        )
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert html.count('id="script-confirm"') == 1, (
        "整个面板窗家族只有一份壳（`#script-confirm`）；三档是同一个壳上的 `data-size`"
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


def test_the_hero_detail_window_is_the_only_widened_modal() -> None:
    """hero-portraits 票 05（spec §2 目标 3 / §3 硬约束 9 / 裁决 §7③）：

    「右键详情」= **1100×570 dsu** 的窗，而且**只有这一扇**加宽。判据分四段：

    1. `#t-modal .modal-window` 写死字面 dsu 宽高 + `max-height: none`——570 的窗装不进
       `.modal` 的百分比舞台区（`.modal` 是 `top: 6.2% / bottom: 27.5%`、`padding: 2% 4%`
       ⇒ 内容盒只有 532.7 dsu 高，`max-height: 96%` 再把它夹到 511）；
    2. **这扇窗**的底沿钉在底栏高（265 dsu）上：`27.5%` 是底栏 27.5% 时期的数（= 247.5 dsu），
       照它居中会把 570 高的窗压进底栏。询问弹窗 / 弃牌堆 / 化身窗**不吃**这条覆盖；
    3. `.modal-window` 的基础规则仍是 `min(680px, 66%)` + `max-height: 96%`（其余窗一个数不动）；
    4. `.pw` 三档 = `_PANEL_WINDOW_SIZES` 的三个字面数，一个字不动（本票**不许**动那个常量）。
    """
    window = _css_rule("#t-modal .modal-window")
    assert re.search(r"width:\s*calc\(1100 \* var\(--dsu\)\)", window), (
        f"详情窗宽必须是字面 1100 dsu（裁决 §7③ 的 D3 版式），实际：{window}"
    )
    assert re.search(r"height:\s*calc\(570 \* var\(--dsu\)\)", window), (
        f"详情窗高必须是字面 570 dsu（立绘满高的预算），实际：{window}"
    )
    assert re.search(r"max-height:\s*none", window), (
        f"`max-height: 96%` 会把 570 的窗夹到 511（.modal 的内容盒只有 532.7 dsu）：{window}"
    )

    # 2. 锚定：底沿 = 底栏高，两个数同源（`.table-bottom` 的 flex 基准）。
    modal = _css_rule("#t-modal")
    anchor = re.search(r"bottom:\s*calc\((\d+(?:\.\d+)?) \* var\(--dsu\)\)", modal)
    bar = re.search(r"flex:\s*0 0 calc\((\d+(?:\.\d+)?) \* var\(--dsu\)\)", _css_rule(".table-bottom"))
    assert anchor is not None and bar is not None, (
        f"详情窗的底沿与底栏高都要写成 dsu 算式：modal={modal} bar={bar and bar.group(0)}"
    )
    assert anchor.group(1) == bar.group(1) == "291", (
        f"详情窗的底沿必须正好落在底栏上沿（{bar.group(1)} dsu），实际：{modal}"
    )
    assert "27.5%" not in modal, (
        f"27.5% 是底栏 27.5% 时期的数（= 247.5 dsu，比 265 少 17.5）：这扇窗不许再吃它：{modal}"
    )
    assert re.search(r"padding:\s*0", modal), (
        f"`.modal` 的 `padding: 2% 4%` 是按百分比算的（上下各 32 dsu）——570 的窗要整块可用：{modal}"
    )

    # 3. 其余窗一个数不动（询问弹窗 / 弃牌堆 / 化身窗都吃基础 `.modal-window`）。
    base = _css_rule(".modal-window")
    assert re.search(r"width:\s*min\(680px, 66%\)", base), (
        f"基础窗宽仍是 min(680px, 66%)（只有 #t-modal 加宽）：{base}"
    )
    assert re.search(r"max-height:\s*96%", base), f"基础窗高上限仍是 96%：{base}"
    dialog = _css_rule(".dialog-window")
    # 2026-11-30：卡面 88 → 114 之后，排列 5 张满卡面在 1920 宽要 5×136.8 + 70 = 754px，
    # 旧的 680 装不下 ⇒ 询问弹窗上限 680 → 780、66% → 72%（只有它变，基础窗仍是 680/66%）。
    assert re.search(r"width:\s*min\(780px, 72%\)", dialog), (
        f"询问弹窗宽度必须容得下 5 张 114 满卡面：{dialog}"
    )
    for other in (".discard-backdrop", ".pindian-popup"):
        assert not re.search(r"#t-modal", _css_rule(other)), (
            f"{other} 不许被本票的详情窗几何污染：{_css_rule(other)}"
        )

    # 4. 面板窗 S / M / L 三档一个字不动（P 是 M7 打磨批后续新增的第四档：选择技能的候选窗）。
    assert {size: _PANEL_WINDOW_SIZES[size] for size in ("S", "M", "L")} == {
        "S": (480, 300), "M": (800, 560), "L": (1180, 700),
    }, "`_PANEL_WINDOW_SIZES` 的 S / M / L 是本票的**禁改项**（票面判据）：详情窗不走这三档"
    assert _PANEL_WINDOW_SIZES.get("P") == (480, 380), (
        "P 档仍是 480×380（M7 打磨批的旧档；选卡已改用 R）"
    )
    assert _PANEL_WINDOW_SIZES.get("R") == (640, 392), (
        "R 档 = 选卡窗（2026-12-02：640×392，3 张横排）"
    )
    for size in _PANEL_WINDOW_SIZES:
        body = _css_rule(f'.pw[data-size="{size}"]')
        assert "1100" not in body and "570" not in body, (
            f".pw[data-size=\"{size}\"] 不许跟着详情窗改：{body}"
        )


def test_the_hero_detail_body_is_a_text_column_beside_a_full_height_portrait() -> None:
    """hero-portraits 票 05（裁决 §7③ D3「左文右图」/ spec §3.9）：

    正文两栏，**文字在左、立绘在右**，立绘满高不滚：

    1. `.hero-detail` 是列（两栏在上、作者页脚在下），`.detail-columns` 是行（文左图右）；
    2. `.detail-text` 是**唯一**滚动容器（`overflow-y: auto` + `scrollbar-gutter: stable` +
       `min-width/min-height: 0`），且立绘**不在**它里面——"文字栏自己滚、立绘不动"是结构判据；
    3. `.detail-portrait` `flex: 0 0 auto` + `height: 100%` + `aspect-ratio: 530 / 750`
       （宽由高反推，不写死像素宽）；图 `object-fit: cover` 在 0.707 的框里等于不裁；
    4. 空位只换底纹（`[data-empty="1"]` 禁声明几何属性）——有图 / 无图两局版式不跳；
    5. `#t-modal .modal-body` 不再自己滚（`overflow: hidden` + `padding: 0`），但 `.modal-body`
       的登记项**保留**（弃牌堆正文仍靠它滚），新的滚动区 `.detail-text` 进 `_SCROLL_CONTAINERS`。
    """
    root = _css_rule(".hero-detail")
    assert re.search(r"display:\s*flex", root) and re.search(r"flex-direction:\s*column", root), (
        f"`.hero-detail` 是列：两栏一行在上、作者页脚在下：{root}"
    )
    assert re.search(r"height:\s*100%", root), f"两栏要吃掉正文槽的整个高度：{root}"

    columns = _css_rule(".hero-detail .detail-columns")
    assert re.search(r"display:\s*flex", columns) and re.search(r"flex-direction:\s*row", columns), (
        f"两栏是行：左文右图（DOM 次序 = 视觉次序）：{columns}"
    )
    assert re.search(r"flex:\s*1 1 auto", columns) and re.search(r"min-height:\s*0", columns), (
        f"两栏吃正文槽剩余高度，且能缩到比内容矮（否则文字栏永远不滚）：{columns}"
    )
    assert re.search(r"flex-direction:\s*row(?!-reverse)", columns), (
        f"不许用 `row-reverse` 把视觉次序藏进 CSS：判据要读得到「文左图右」：{columns}"
    )

    text = _css_rule(".hero-detail .detail-text")
    assert re.search(r"overflow-y:\s*auto", text), f"文字栏是滚动容器：{text}"
    assert re.search(r"scrollbar-gutter:\s*stable", text), (
        f"滚动条常驻留位（裁决 §7③：滚动条出现在右栏内缘、立绘不动）：{text}"
    )
    for declaration in (r"flex:\s*1 1 auto", r"min-width:\s*0", r"min-height:\s*0"):
        assert re.search(declaration, text), (
            f"文字栏必须能缩（否则长描述把立绘挤出窗）：缺 {declaration}：{text}"
        )

    portrait = _css_rule(".hero-detail .detail-portrait")
    assert re.search(r"flex:\s*0 0 auto", portrait), (
        f"立绘不参与伸缩（裁决 §7③ / 票面：`flex: 0 0 auto`）：{portrait}"
    )
    assert re.search(r"height:\s*100%", portrait), f"立绘满高（570 的正文槽）：{portrait}"
    assert re.search(r"aspect-ratio:\s*530\s*/\s*750", portrait), (
        f"宽由高 × 530/750 反推（`aspect-ratio`），不写死像素宽：{portrait}"
    )
    assert not re.search(r"(?<![-\w])width:", portrait), (
        f"立绘盒不许写死宽（宽只能由 aspect-ratio 反推）：{portrait}"
    )
    assert not re.search(r"overflow-y", portrait), "立绘不滚（滚的是文字栏）"
    img = _css_rule(".hero-detail .detail-portrait img")
    for declaration in (r"object-fit:\s*cover", r"position:\s*absolute", r"inset:\s*0",
                        r"width:\s*100%", r"height:\s*100%"):
        assert re.search(declaration, img), (
            f"立绘铺满盒子（0.707 的框里 cover 等于不裁）：缺 {declaration}：{img}"
        )
    empty = _css_rule('.hero-detail .detail-portrait[data-empty="1"]')
    for prop in ("width", "height", "aspect-ratio", "flex", "min-width", "min-height"):
        assert not re.search(rf"(?<![-\w]){prop}\s*:", empty), (
            f"空位只换底纹、禁声明几何属性（有图 / 无图两局版式不跳）：{prop} 出现在 {empty}"
        )

    # 4. 正文槽不再自己滚（文字栏才是），但 `.modal-body` 的登记项保留（弃牌堆正文仍靠它）。
    body = _css_rule("#t-modal .modal-body")
    assert re.search(r"overflow:\s*hidden", body), (
        f"详情窗的正文槽不滚（否则两层滚动、立绘那张也跟着动）：{body}"
    )
    assert re.search(r"padding:\s*0", body), f"正文槽的内边距交给两栏自己给：{body}"
    assert ".modal-body" in _SCROLL_CONTAINERS, (
        "`.modal-body` 仍是登记项（弃牌堆正文槽用它滚）——本票只让详情窗覆盖 overflow"
    )
    assert ".hero-detail .detail-text" in _SCROLL_CONTAINERS, (
        "新增滚动区必须登记（spec §3.9：未登记即红）"
    )

    # 5. 作者页脚：`.hero-detail` 的最下方（两栏之后），与首页同一条 `.author-foot`。
    foot = _css_rule(".hero-detail .author-foot")
    assert re.search(r"flex:\s*0 0 auto", foot), f"页脚不参与伸缩：{foot}"
    assert re.search(r"border-top", foot), f"页脚上方一条虚线（与首页同一外观）：{foot}"

    # 6. JS 结构：两栏由 hero-detail.js 造，立绘走**唯一**的立绘渲染口（不另造 img）。
    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    render = _function_source(detail_js, "renderHeroDetailBody")
    assert "detail-columns" in render and "detail-text" in render and "detail-portrait" in render, (
        f"正文两栏由 `renderHeroDetailBody` 一处落：{render}"
    )
    assert 'fillPortraitBox(' in render, (
        "立绘复用 `core.js:fillPortraitBox`（有图 / 空位同一份实现，票 03 立的唯一口）"
    )
    assert 'createElement("img")' not in detail_js, "详情不另造 img（空位就没请求）"
    order = [
        render.index("detail-text"),
        render.index("detail-portrait"),
        render.index("author-foot"),
    ]
    assert order == sorted(order), (
        f"DOM 次序 = 文字栏 → 立绘 → 作者页脚（页脚是 `.hero-detail` 的最后一个节点）：{order}"
    )
    assert 'portraitEntryFor(' in render, (
        "作者页脚按座位的显示名称查 `state.portraits`（不另建索引、不改投影层）"
    )
    # 7. spec §3.8：作者文件缺**或空白** ⇒ 零节点。静态半边由 `if (author)` 这条守卫钉住
    #    （缺条目 / 空串两条运行时判据在烟测 HP5-06 / HP5-06b）；`.author-foot` 只许在守卫里造。
    guard = re.search(r"if \(author\) \{(?P<body>.*?)\n  \}", render, re.S)
    assert guard is not None, (
        f"页脚必须由 `if (author)` 守住（空串 ⇒ 一个节点都不建）：{render[-500:]}"
    )
    assert 'className = "author-foot"' in guard.group("body"), (
        f"`.author-foot` 只能建在 `if (author)` 里面：{guard.group('body')}"
    )
    assert render.count("author-foot") == 1, (
        "`author-foot` 全函数只出现一次（守卫外不许另建页脚）"
    )


def test_the_detail_and_the_lobby_show_the_same_trimmed_skill_description() -> None:
    """hero-portraits 票 05：**消灭**「描述文本两处不同源」（首页裁切 / 详情全文）。

    三段判据，任一段都独立可核：

    1. **服务端只有一个裁切口**：`projection._skill_entry`（详情清单与可操作清单的共同条目）
       的 `description` 就是 `display_skill_description`——不是原文、也不是前端第二次裁；
    2. 取样技能（界关羽【武圣】）的原文带「本仓实现」注记，裁完的文本**不含注记**且是原文前缀；
    3. **前端零正则**：`hero-detail.js` 只用 `skillDescription(skill)` 读载荷，文件里没有
       「本仓」、没有 `slice` / `replace` / 正则——裁切规则不入前端第二份。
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
    assert entry["description"].endswith("你使用方块【杀】无距离限制。"), (
        f"裁到第一个「本仓」注记处、前文逐字保留：{entry['description']!r}"
    )

    detail_js = (STATIC_DIR / "hero-detail.js").read_text(encoding="utf-8")
    assert detail_js.count("skillDescription(skill)") == 1, (
        "两条技能清单（武将 / 装备）共用同一句 `skillDescription(skill)`（一份实现）"
    )
    for banned in ("本仓", ".slice(", ".replace(", ".match("):
        assert banned not in detail_js, (
            f"前端不裁技能描述（裁切口只有 `descriptions.py` 一处）：出现 {banned!r}"
        )
    core_js = (STATIC_DIR / "core.js").read_text(encoding="utf-8")
    assert "function skillDescription(skill)" in core_js, "`skillDescription` 仍是唯一读法"


_SCROLL_CONTAINERS = {
    ".hero-pool": (
        "将池窗的版本格列表：窗高按 `.pw[data-size=\"L\"]` 写死，版本格多时只有列表滚"
        "（票 03 把它从开局页正文搬进 L 窗，46vh 随之删掉）"
    ),
    ".promptbar .prompt-main": (
        "提示条正文槽：提示条自 2026-11-30 起**定高** 90dsu（长技能文案不再把它撑高压住手牌），"
        "超出的正文只在正文槽里滚，右端倒计时 / 动作键不动"
    ),
    ".stage-center .processing": "舞台中央处理区：限两行卡面（2×`--card-h`+14），超出的行自己滚、不折叠",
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
    ".design-canvas .skilllist": "开局页右栏技能全文区：描述原样印、再长也只在这块里滚（表 C 的判据）",
    ".design-canvas .pool-chips": "开局页左栏将池摘要的武将名块：名字多时在这块里滚，不改变两栏版式",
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


def test_the_design_canvas_views_avoid_viewport_heights() -> None:
    """三个 page view 是 16:9 设计画布，画布内的几何只读 dsu / cqw / 壳内百分比（spec A1 / A4）。

    今天的三个 view 是流式文档（`.page-topbar: 6.2vh`、`.page-body` 居中 1180），窗口一换比例
    就重排版。判据分三段：

    1. 壳本身交出 16:9（`aspect-ratio`）、按**壳宽**算的 `--dsu`（`container-type: inline-size`
       + `100cqw`）与 `overflow: hidden`；壳的宽度公式是整个判据里**唯一允许**读视口宽高的地方
       （与 `.table-shell` 同姿态：16:9 壳本质就是视口的一个函数）；
    2. 只有开局 / 棋盘 / 编辑器挂这个类；回放页与牌桌页不挂（回放页整体不动，R8）；
    3. 画布作用域内的几何规则（宽 / 高 / min-max / inset / top-right-bottom-left / flex）
       一律不许出现 `vh` / `vw`，正文区必须是弹性区（`flex:1 1 auto; min-height:0; max-width:none`）。
    """
    shell = _css_rule(".design-canvas")
    assert re.search(r"width:\s*min\(100vw, calc\(100vh \* 16 / 9\)\)", shell), (
        f"设计画布必须是吃满视口的 16:9 壳（与牌桌壳同一条宽度公式）：{shell}"
    )
    for needle in (
        "aspect-ratio: 16 / 9",
        "container-type: inline-size",
        "--dsu: calc(100cqw / 1600)",
        "overflow: hidden",
        "display: flex",
        "flex-direction: column",
    ):
        assert needle in shell, f"设计画布规则体缺件 `{needle}`：{shell}"

    html = INDEX_HTML.read_text(encoding="utf-8")
    for view in _CANVAS_VIEW_IDS:
        tag = re.search(rf'<main[^>]*\bid="{view}"[^>]*>', html)
        assert tag is not None, f"index.html 里找不到 <main id=\"{view}\">"
        assert "design-canvas" in tag.group(0), (
            f"`#{view}` 必须挂设计画布类（opt-in 的类，不能挂在 `.page-view` 上）：{tag.group(0)}"
        )
    for view in ("view-table", "view-replay"):
        tag = re.search(rf'<main[^>]*\bid="{view}"[^>]*>', html)
        assert tag is not None, f"index.html 里找不到 <main id=\"{view}\">"
        assert "design-canvas" not in tag.group(0), (
            f"`#{view}` 不吃设计画布（牌桌页有自己 16:9 的壳、回放页继续吃流式口径，R8）"
        )

    # 顶栏从 6.2vh 改成 dsu；`min-height` 必须一并覆盖，否则 6.2vh 会在高视口下偷偷赢。
    # 乘法顺序是 `var(--dsu) * 56`：`calc(56 * var(--dsu))` 这个字面量归烟测 U1-02c3 的
    # 「0.63 版 56×79 卡面覆盖已删」全文判据所有（同值不同物，别让两条判据互相踩）。
    topbar = _css_rule(".design-canvas .page-topbar")
    assert re.search(r"height:\s*calc\(var\(--dsu\) \* 56\)", topbar), (
        f"画布内顶栏 = 56 dsu（原型 `.topbar`）：{topbar}"
    )
    assert re.search(r"min-height:\s*0(?![.\d])", topbar), (
        f"画布内顶栏的 min-height 必须被 dsu 口径覆盖（原来是 6.2vh）：{topbar}"
    )
    body_rule = _css_rule(".design-canvas .page-body")
    for needle in ("flex: 1 1 auto", "min-height: 0", "max-width: none"):
        assert needle in body_rule, (
            f"`.page-body` 在画布里是弹性正文区（不再居中 1180px）：缺 `{needle}`：{body_rule}"
        )

    scanned = 0
    for selector, body in _css_rules():
        if selector == ".design-canvas":
            continue  # 壳的宽度公式要读视口（见 docstring 第 1 条），只此一处豁免。
        if ".design-canvas" not in selector and not any(
            view in selector for view in _CANVAS_VIEW_IDS
        ):
            continue
        scanned += 1
        for declaration in body.split(";"):
            if ":" not in declaration:
                continue
            prop, value = declaration.split(":", 1)
            if prop.strip() not in {
                "width", "height", "min-width", "min-height", "max-width", "max-height",
                "inset", "top", "bottom", "left", "right", "flex", "flex-basis",
            }:
                continue
            assert not _VH_VW_GEOMETRY.search(value), (
                f"画布内的几何规则不许读视口单位（`{prop.strip()}:{value}`）——"
                f"版式要相对壳宽，选择器：{selector}"
            )
    assert scanned >= 2, (
        "画布作用域里至少要能看到顶栏与正文两条几何规则（否则这条判据形同虚设）"
    )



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
    assert "flow.boss && flow.round === 0" in pick, "Boss 的第一轮弹窗顶格写自动失去那一段"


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
    assert [option.text for option in event.options] == ["收下铜钱", "帮他们修寨", "领一本技能书"]
    assert event.options[1].requires.flags == ("flag.never",), "锁住的选项（服务端判）"
    assert [(effect.kind, effect.skill) for effect in event.options[2].effects] == [
        ("grant_skill", "hero.zhangfei.paoxiao")
    ], "满包时这条会被服务端折成铜钱（烟测读那个数）"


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
    在载荷没有时收起）、**M7-23i**（「回棋盘结算」只在服务端 `finished` 后出现）、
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


def test_the_editor_validation_panel_is_red_and_the_shared_delete_has_a_second_button() -> None:
    """票 25 / D30 的三条硬判据：

    1. 校验面板逐条红字（`.script-editor-error` 自己一条规则、颜色是红系），条目带 `loc`；
    2. 删**共享被引用**实体的确认框有引用点列表 + 那句悬空警告 + 「取消」/「仍然删除」
       ——第二个按钮必须存在（不许只有「知道了」）；
    3. 删**归属**项（大节 / 节点）不出现"还被引用所以不能删"：节点提示连带删几条连线，
       大节直接从剧本的 `layers` 里摘掉。
    """
    error_rule = _css_rule(".script-editor-error")
    color = re.search(r"color:\s*#([0-9a-fA-F]{6})", error_rule)
    assert color is not None, f"校验面板的条目要自己写死颜色（红字不静默）：{error_rule}"
    red, green, blue = (int(color.group(1)[at : at + 2], 16) for at in (0, 2, 4))
    assert red > 120 and red > green + 40 and red > blue + 40, (
        f"校验面板必须是红字（实得 #{color.group(1)}）"
    )
    assert re.search(r"font-weight:\s*(?:600|700|bold)", error_rule), (
        f"红字要够重（坏库不静默）：{error_rule}"
    )

    editor = _EDITOR_JS.read_text(encoding="utf-8")
    for needle, label in (
        ("仍然删除", "共享引用删除的第二个按钮"),
        ("取消", "共享引用删除的取消按钮"),
        ("继续删除会让它们悬空（校验面板标红）", "D30 的悬空警告原话"),
        ("连带删掉", "删节点的连线提示"),
        ("script_library", "校验面板的 LoadError 规则 id 原样显示"),
        ("loc", "校验条目的字段位置（loc）"),
    ):
        assert needle in editor, f"{label}缺字：{needle}"
    for forbidden in ("还被引用所以不能删", "不能删除"):
        assert forbidden not in editor, (
            "归属项删除不许出现「拒绝」（D30 推翻了票 03 §9 的旧口径）"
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


def test_the_skill_tip_is_one_delegated_overlay() -> None:
    """一层全局浮层 + **一组** document 监听（票面「一次委托」）。

    判据分五段，全部是可核的机械事实：

    1. 脚本在清单里、且晚于整备面（它读目录行）/早于 `main.js`；
    2. `index.html` 里浮层层**只有一个**节点（`id="skilltip"`），住在所有 `<main>` 之外、
       `hidden` + `aria-hidden="true"`，里面没有静态子节点（内容全由 JS 按载荷填，避免
       第二份静态文案）；
    3. `skill-tip.js` 里 `addEventListener` **恰好三条**，都是 document 级
       （mouseover / mousemove / mouseout）；没有 `mouseenter` / `mouseleave`（逐节点监听
       那一套），宿主靠 `closest("[data-skill]")` 找；
    4. 宿主侧两文件（整备面 / 棋盘）里没有浮层的 hover 入口——只有收起的 `skillTipHide`；
    5. CSS：`pointer-events: none`（不吃鼠标）、`position: fixed`、`--dsu` 自带、
       宽 340dsu、`z-index` 高于面板窗。
    """
    srcs = _script_srcs()
    assert "skill-tip.js" in srcs, f"skill-tip.js 不在 index.html 的脚本清单里：{srcs}"
    at = srcs.index("skill-tip.js")
    assert srcs.index("script-loadout.js") < at < srcs.index("main.js"), (
        "浮层要读目录行（`script-loadout.js` 之后），仍由 `main.js` 收尾"
    )

    html = INDEX_HTML.read_text(encoding="utf-8")
    assert html.count('id="skilltip"') == 1, "浮层层只有一个节点（一层，不每个宿主一份）"
    tip_at = html.index('id="skilltip"')
    assert tip_at > html.rindex("</main>"), "浮层住在所有 `<main>` 之外（与面板窗同一个姿势）"
    tag_end = html.index(">", tip_at)
    tag = html[tip_at:tag_end]
    assert "hidden" in tag and 'aria-hidden="true"' in tag, f"浮层的静态属性：{tag}"
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    tip_element = _element(builder.root, element_id="skilltip")
    assert tip_element is not None, "index.html 里找不到浮层节点 `#skilltip`"
    assert tip_element["children"] == [], (
        "浮层里不放静态子节点：内容全部按载荷填（不许抄第二份文案）"
    )
    shell = html[tip_at:html.index("<script", tip_at)]
    assert "<svg" not in shell and "<img" not in shell, (
        "浮层不用 svg / img（静态标签白名单：M7-21b / M7-25b 会扫到这一段）"
    )

    source = _skill_tip_source()
    listeners = re.findall(r'addEventListener\("([\w-]+)"', source)
    assert sorted(listeners) == ["mousemove", "mouseout", "mouseover"], (
        "浮层只挂**一组** document 级监听（mouseover / mousemove / mouseout）："
        f"{listeners}"
    )
    assert source.count("addEventListener(") == 3, (
        "多出来的监听就是逐节点那一套的苗头（票面：一次委托）"
    )
    assert source.count("document.addEventListener(") == 3, (
        "三条都挂在 document 上（委托，不挂宿主）"
    )
    for per_host in ("mouseenter", "mouseleave"):
        assert not re.search(rf'addEventListener\("{per_host}"', source), (
            f"不许用 {per_host}（逐节点监听：行数一多就是 O(n) 个监听）"
        )
    assert 'closest("[data-skill]")' in source, "宿主靠 `closest(\"[data-skill]\")` 找"
    assert 'closest(".pw")' in source, "窗内宿主靠 `closest(\".pw\")` 认那扇窗（贴窗边翻）"

    for name in ("script-loadout.js", "script-board.js"):
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        assert "skillTipShow(" not in text and "skillTipMove(" not in text, (
            f"{name} 不许调浮层的 hover 入口（入口只有委托那一组监听）"
        )
        for line in text.splitlines():
            if "addEventListener(\"mouse" in line:
                assert "skillTip" not in line, (
                    f"{name} 里不许给宿主挂逐节点的浮层监听：{line.strip()}"
                )

    tip_rule = _skill_tip_rule()
    assert re.search(r"pointer-events:\s*none", tip_rule), (
        f"浮层不许吃鼠标事件（spec A8 / 票面「不许做」）：{tip_rule}"
    )
    assert re.search(r"position:\s*fixed", tip_rule), "浮层是全局一层（fixed，不随某个滚动区）"
    assert re.search(r"width:\s*calc\(340 \* var\(--dsu\)\)", tip_rule), (
        f"浮层宽 340dsu（原型 `.skilltip` 同值）：{tip_rule}"
    )
    assert re.search(r"(?m)^\s*--dsu:", tip_rule), (
        "浮层住在所有 `<main>` 之外 ⇒ `--dsu` 必须自带（与 `.script-confirm` 同一条公式）"
    )
    tip_z = re.search(r"z-index:\s*(\d+)", tip_rule)
    window_z = re.search(r"z-index:\s*(\d+)", _css_rule(".script-confirm"))
    assert tip_z is not None and window_z is not None and int(tip_z.group(1)) > int(window_z.group(1)), (
        "浮层的 z-index 必须高于面板窗（票面：z-index 高于面板窗）"
    )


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
    for kingdom in ("wei", "shu", "wu", "qun", "shen"):
        assert f'id="script-values-kingdom-{kingdom}"' in html, (
            f"五颗势力复选键缺一颗：{kingdom}"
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
    assert "skillCardPaint(button, row" in loadout, "三选一候选行也要走共用卡面"
    assert "skillCardMountFx(cards" in loadout, (
        "三选一弹窗里的候选行也要装可见性闸门（装在 `.script-pick-row` 上）"
    )


def test_the_skill_card_rarity_fx_is_visibility_gated_and_only_moves_transform() -> None:
    """传说整卡炫彩的三重护栏：可见才动、只动合成属性、该停的四处都停。

    M7 打磨批后续把绘制从 `script-values.js` 抽进 `skill-card.js`（三处宿主共用），
    判据随之钉在那一份上；不变量一条没变。
    """
    source = _SKILL_CARD_JS.read_text(encoding="utf-8")
    assert "IntersectionObserver" in source, "动效要有可见性闸门"
    assert "SKILL_CARD_FX_OBSERVERS" in source
    assert 'classList.add("is-live")' in source, "没有 IO 时要一次性点亮（不丢静态材质）"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    legendary = _css_rule(".skill-card.sv-rarity-legendary")
    assert re.search(r"linear-gradient\(\s*90deg", legendary), "传说卡面要左→右的横向渐变"
    assert "border-left-color: transparent" in legendary, "传说左边框要让位给整卡炫彩"
    assert "90deg" in _css_rule(".skill-card.sv-rarity-rare")
    assert "90deg" in _css_rule(".skill-card.sv-rarity-epic")
    ring = _css_rule(".skill-card .sv-ring")
    assert re.search(r"border:\s*calc\(2 \* var\(--dsu\)\) solid transparent", ring), (
        "传说的 2px 虹膜环"
    )

    for name, prop in (
        ("sv-prism-spin", "transform"),
        ("sv-sheen-pass", "transform"),
        ("sv-halo-breathe", "opacity"),
    ):
        body = _keyframes(name)
        assert prop in body, f"{name} 只该动 {prop}"
        for banned in ("background-position", "filter", "left:", "top:"):
            assert banned not in body, f"{name} 不许碰 {banned}"

    for gate in (
        ".skill-card.is-live .sv-prism-spin",
        ".skill-card.is-live .sv-sheen",
        ".skill-card.is-live.sv-rarity-epic .sv-halo",
    ):
        assert gate in style, f"动效缺可见性闸门：{gate}"
    for stop in (
        ".skill-card.off .sv-prism-spin",
        "#view-script-values[hidden] .sv-prism-spin",
        "#view-script-values.locked .sv-prism-spin",
        "#script-confirm[hidden] .sv-prism-spin",
        "#board-window-stash[hidden] .sv-prism-spin",
        "@media (prefers-reduced-motion: reduce)",
    ):
        assert stop in style, f"停效缺一条：{stop}"


def test_the_pick_dialog_fits_three_cards_and_the_backpack_hides_the_price() -> None:
    """用户 2026-12-01 两轮裁定（M7 打磨后续）：

    ① 背包格 / HUD 出战槽不印「N 铜钱」——背包里的技能不再卖，价只留在价值表与候选行里；
    ② 选择技能的弹窗：**固定 P 档**（480×380；**不按候选张数**调档）+ 候选**上下排**，一个
       技能一行；每张卡的形状 / 大小 = 技能价值表那一格（宽度撑满、高度由两行文字给）；
       3 张正好装下（不用滚轮）、1 选 1 居中、多于 3 张才在候选列表里滚。
    """
    source = (STATIC_DIR / "script-loadout.js").read_text(encoding="utf-8")
    slot = _function_source(source, "scriptLoadoutSlotNode")
    assert "price: false" in slot, "背包格不印价（`skillCardPaint(…, {price: false})`）"
    hud_cell = _function_source(source, "scriptHudEquipCell")
    assert "skillCardPaint(cell, row" in hud_cell and "price: false" in hud_cell, (
        "HUD 出战槽一行一个技能、画成价值表那一格（不印价）"
    )
    assert "hud-etag" not in hud_cell, "「出战 N」小标签撤掉（它不属于价值表的卡面形状）"
    hud_render = _function_source(source, "scriptHudRender")
    assert "skillCardMountFx(equippedBox" in hud_render, "HUD 的 4 行也要装可见性闸门"

    pick = _function_source(source, "scriptSettlePickDialog")
    assert 'size: "R"' in pick, "选择技能的弹窗固定 R 档（640×392，3 张横排）"
    assert pick.count('size: "R"') == 1 and not re.search(r"size:\s*candidates", pick), (
        "档位不随候选张数变（固定一处字面 R）"
    )
    assert 'layout: "pick"' in pick, "候选面要带自己的 `data-layout`（选卡布局的唯一开关）"
    assert 'script-pick-list' in pick and 'data-count' in pick, (
        "候选包一层 `.script-pick-list`，张数只写进 `data-count`"
    )
    assert "skillCardMountFx(cards" in pick, "可见性闸门装在候选列表上（卡片是它的直接子节点）"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    size_r = _css_rule('.pw[data-size="R"]')
    assert re.search(r"width:\s*calc\(640 \* var\(--dsu\)\)", size_r), f"R 档宽 640dsu：{size_r}"
    assert re.search(r"height:\s*calc\(392 \* var\(--dsu\)\)", size_r), f"R 档高 392dsu：{size_r}"
    body = _css_rule('.pw-body[data-layout="pick"]')
    assert "display: flex" in body and re.search(r"flex-direction:\s*row", body)
    assert "justify-content: center" in body, "候选横向居中"
    box = _css_rule(".script-pick-list")
    assert re.search(r"flex-direction:\s*row", box), "多个技能横排（一张一列）"
    assert "max-height" not in box and "overflow-y" not in box, (
        f"横排不滚：1/2/3 张都在 R 窗里放下：{box}"
    )
    card = _css_rule(".script-pick-list > .script-pick")
    assert "width:" not in card, (
        f"卡宽交给价值表那一份卡面（不许在选卡宿主上写死宽度）：{card}"
    )
    assert "flex: 0 0 auto" in card, (
        f"横排三张卡不许被 flex 压扁（实机被挤成细条）：{card}"
    )
    confirm = _css_rule(".script-confirm")
    assert re.search(r"--card-w:\s*calc\(158\.8 \* var\(--dsu\)\)", confirm), (
        f"窗里也要有卡宽 token（与价值表同一档）：{confirm}"
    )
    assert re.search(r"--card-h:\s*calc\(84 \* var\(--dsu\)\)", confirm), (
        f"窗里也要有卡高 token（与价值表同一档）：{confirm}"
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

def test_the_editor_right_column_is_three_tabs() -> None:
    """spec §5 A10 / 票面「目标形状」：两栏定幅 + 右栏三页签（一次只显示一块、各自内滚）。

    结构判据（`index.html`）：

    - `.ed-left` / `.ed-right` 是 `.script-editor-body` 的**直接**子节点（同一个 flex 行），
      左栏在前、右栏在后；
    - 右栏里三个页签键的 `data-tab` 恰好是 detail / layer / valid（文案 详情 / 大节 / 校验），
      三块 `.ed-pane` 的 `data-pane` 与之一一对应、都是页签头的**直接**后继；
    - 初始只有一块 pane 不带 `hidden`（详情）——另外两块静态就是藏着的（互斥不靠脚本首帧）；
    - 三块 pane 各自装着今天的挂载点：详情 = `#script-editor-form` + `#script-editor-tree`；
      大节 = `#script-editor-layer`（网格 / 图 / 边列表都在里面）；校验 = `#script-editor-validation`
      （`#script-editor-errors` 的逐条红字 + `loc`）。**校验确实住在页签里**——这是票面
      「校验从表单下方搬进页签」的静态判据，原红字 / 双按钮 / loc 三条判据一条不动。

    样式判据（`style.css` + 登记表）：

    - `.ed-left` 的宽是字面 `flex: 0 0 calc(260 * var(--dsu))`（不随内容变），右栏 `1 1 auto`
      且两侧 `min-height: 0`（内滚的高度前提）；
    - 页签头固定（`flex: 0 0 calc(40 * var(--dsu))`），三块 pane 是 `flex: 1 1 auto` +
      `min-height: 0` + `overflow-y: auto`；左栏实体列表同样是 `overflow-y: auto`；
    - `.ed-pane` 与 `.script-editor-list` 都在票 02 的登记表里（未登记即红）；
    - 旧的整页流式版式（`grid-template-columns: 260px` / 列表 `max-height: 42vh`）已清掉。
    """
    view = _editor_view()

    # ---- 1. 两栏：同一条 flex 行里的直接兄弟 ----
    body = _element(view, class_name="script-editor-body")
    assert body is not None, "编辑器正文要有 `.script-editor-body` 这个两栏容器"
    body_rule = _css_rule(".script-editor-body")
    assert re.search(r"display:\s*flex", body_rule), (
        f"两栏必须是 flex 行（不再是 grid 260px 的流式两栏）：{body_rule}"
    )
    assert "grid-template-columns" not in body_rule, f"旧的网格列定义要清掉：{body_rule}"
    left = _by_class(view, "ed-left")
    right = _by_class(view, "ed-right")
    assert len(left) == 1 and len(right) == 1, (
        f"左 / 右栏各只有一个：`.ed-left`={len(left)} `.ed-right`={len(right)}"
    )
    assert left[0]["tag"] == "section" and right[0]["tag"] == "section", (
        "两栏沿用 `.panel` 的 section（票 25 的形状）"
    )
    direct = body["children"]
    assert left[0] in direct and right[0] in direct, (
        "`.ed-left` / `.ed-right` 必须是 `.script-editor-body` 的直接子节点（同一行两栏）"
    )
    assert direct.index(left[0]) < direct.index(right[0]), "左栏在前、右栏在后"

    # ---- 2. 右栏三页签：键 /  pane / 初始互斥 ----
    direct = right[0]["children"]
    tabs = _by_class(right[0], "ed-tab")
    assert [tab["attrs"].get("data-tab") for tab in tabs] == list(_EDITOR_TABS), (
        f"三个页签键依次是详情 / 大节 / 校验：{[tab['attrs'] for tab in tabs]}"
    )
    assert all(tab["tag"] == "button" for tab in tabs), "页签键是按钮（键盘也能切）"
    html = INDEX_HTML.read_text(encoding="utf-8")
    tabs_html = html[
        html.index('class="ed-tabs"') : html.index('id="script-editor-pane-detail"')
    ]
    for label in ("详情", "大节", "校验"):
        assert f">{label}</button>" in tabs_html, (
            f"页签键的文案要是「{label}」（票面三页签）：{tabs_html}"
        )
    panes = _by_class(right[0], "ed-pane")
    assert [pane["attrs"].get("data-pane") for pane in panes] == list(_EDITOR_TABS), (
        f"三块 pane 与页签一一对应：{[pane['attrs'] for pane in panes]}"
    )
    assert all(pane in direct for pane in panes), (
        "三块 pane 是右栏的直接子节点：页签头固定、只有 pane 吃剩余高度并内滚"
    )
    assert [direct.index(pane) for pane in panes] == list(
        range(direct.index(panes[0]), direct.index(panes[0]) + 3)
    ), "三块 pane 紧挨着排在页签头之后"
    tabs_at = next(at for at, node in enumerate(direct) if "ed-tabs" in (
        node["attrs"].get("class") or "").split())
    assert tabs_at < direct.index(panes[0]), "页签头在三块 pane 之前（表头固定不滚）"

    hidden = [pane["attrs"].get("data-pane") for pane in panes if "hidden" in pane["attrs"]]
    assert hidden == ["layer", "valid"], (
        f"初始只有「详情」一块可见（另两块静态带 hidden）：实得隐藏 {hidden}"
    )

    pane_ids = {
        pane["attrs"]["data-pane"]: _subtree_ids(pane) for pane in panes
    }
    assert {"script-editor-form", "script-editor-tree"} <= pane_ids["detail"], (
        f"「详情」页签 = 今天的表单 + 剧本组装树：{sorted(pane_ids['detail'])}"
    )
    assert {"script-editor-layer", "script-editor-graph", "script-editor-edges"} <= (
        pane_ids["layer"]
    ), f"「大节」页签 = 今天的网格 / 图 / 边列表：{sorted(pane_ids['layer'])}"
    assert {"script-editor-validation", "script-editor-errors"} <= pane_ids["valid"], (
        "「校验」页签 = 今天的校验面板（红字 + loc 原样住在里面）："
        f"{sorted(pane_ids['valid'])}"
    )
    assert "script-editor-form" not in pane_ids["layer"] | pane_ids["valid"], (
        "表单只在「详情」里（旧位置——右栏把正文竖着排成一列——已清干净）"
    )
    assert "script-editor-errors" not in pane_ids["detail"], "校验面板搬出了表单下方"

    # ---- 3. 样式：定幅 / 固定页签头 / 内滚 ----
    left_rule = _css_rule(".ed-left")
    assert re.search(r"flex:\s*0 0 calc\(260 \* var\(--dsu\)\)", left_rule), (
        f"左栏是字面 260 设计单位（不随内容变）：{left_rule}"
    )
    for needle in ("display: flex", "flex-direction: column", "min-height: 0"):
        assert needle in left_rule, f"左栏是定宽列且列表能内滚：缺 `{needle}`：{left_rule}"
    right_rule = _css_rule(".ed-right")
    for needle in ("flex: 1 1 auto", "min-width: 0", "min-height: 0"):
        assert needle in right_rule, f"右栏弹性且不许撑破画布：缺 `{needle}`：{right_rule}"
    tabs_rule = _css_rule(".ed-tabs")
    assert re.search(r"flex:\s*0 0 calc\(40 \* var\(--dsu\)\)", tabs_rule), (
        f"页签头是固定高度（40 dsu，与原型 `.ed-tabs` 同值）：{tabs_rule}"
    )
    assert not re.search(r"overflow(?:-y)?:\s*auto", tabs_rule), "页签头不滚（滚的是 pane）"
    pane_rule = _css_rule(".ed-pane")
    for needle in ("flex: 1 1 auto", "min-height: 0", "overflow-y: auto"):
        assert needle in pane_rule, f"三块 pane 各自吃剩余高度并内滚：缺 `{needle}`：{pane_rule}"
    list_rule = _css_rule(".script-editor-list")
    assert re.search(r"overflow-y:\s*auto", list_rule), (
        f"左栏实体列表是唯一内滚的列表：{list_rule}"
    )
    assert not re.search(r"(?:max-)?height:\s*[^;]*vh", list_rule), (
        f"列表高度不许读视口（设计画布内只吃 dsu / flex）：{list_rule}"
    )
    assert ".ed-pane" in _SCROLL_CONTAINERS, (
        "三块 pane 是新的滚动区，必须在票 02 的 `_SCROLL_CONTAINERS` 里登记（spec A4）"
    )
    assert ".script-editor-list" in _SCROLL_CONTAINERS, (
        "左栏实体列表是新的滚动区，必须在票 02 的登记表里"
    )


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

    报障的**复发机制**就住在这份清单里：`shapes.md §3.11` 原来只写"闭集加成员 / 声明面 /
    登记构造器 / 前端消费 / 账本 + 本表"，没有"刷新通道"这一格，而同一节又写死
    "生命周期是派生式：没有清除事件、没有新 delta"——清单被逐字执行，装备区废除 / 状态标签 /
    化身这三个显示面就都只能在 `commitView`（= 下一次询问）刷新。

    判据只钉**文档与代码同名**：清单点名 `projection.PAYLOAD_KEYS`（唯一登记处）与
    `display_facts`（通道），`frontend-map.md` 不再提退役的 `snapshotFingerprint`
    （改了实现却不改文档，下一个人就会照着旧名字改错地方）。
    """
    shapes = (REPO_ROOT / "docs" / "agents" / "skill-authoring" / "shapes.md").read_text(
        encoding="utf-8"
    )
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

    每张图是**用户自己合成好的一整张**（卡框 + 插图都在里面，尺寸 = 显示尺寸 × 2 密度：
    用户 2026-11-30 把卡面放大到 114×161，故 228×322）：前端只负责把它贴满牌面，不拆
    "图 + 框"两层、不缩进窗口。生成脚本是 `tools/build-card-art.py`（`DENSITY = 2`）。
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


def test_the_loadout_global_rows_write_a_secondary_description_without_a_skill_tooltip() -> None:
    """整备面「副本全局技能」每行 = 名字 + 说明，且**不挂** `data-skill`。

    全局技能不在技能目录里（`skill-tip.js` 只读目录行的 `desc`）：给它们 `data-skill`
    会让浮层查一个查不到的 id。说明节点 `.script-global-desc` 由真脚本写出，这条静态
    判据读的是 `scriptLoadoutRender` 的源码，不是 CSS 里有没有这个类。
    """
    render = _function_source(_loadout_source(), "scriptLoadoutRender")
    block = render[
        render.index("scriptLoadoutGlobalSkills()"):
        render.index('const relicHint = $("script-loadout-relic-hint");')
    ]
    assert "scriptLoadoutGlobalSkills()" in block, (
        f"整备面的全局技能行必须读新载荷 `run.global_skills`：{block}"
    )
    assert '"script-global-name"' in block and '"script-global-desc"' in block, (
        f"每行要写出名字节点与说明节点（与普通技能的「名字 + 说明」同形）：{block}"
    )
    assert "global_skill_names" not in block, (
        "整备面不再只印名字列——名字列留给棋盘右侧 HUD（spec §10）"
    )
    assert "data-skill" not in block, (
        f"全局技能不在技能目录里，行上不许挂 `data-skill`（浮层查不到 id）：{block}"
    )
    desc_rule = _css_rule(".script-global-desc")
    assert "var(--dim)" in desc_rule, f"说明用次要色：{desc_rule}"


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
  const cell = scriptLoadoutTagCell(tags[0], 0);
  const receipt = scriptLoadoutTagReceipt();
  return JSON.stringify({
    tags,
    hud: { text: String(hud.textContent), className: String(hud.className), attrs: hud.attrs },
    emptyHud: { text: String(emptyHud.textContent), attrs: emptyHud.attrs },
    cell: { text: String(cell.textContent), className: String(cell.className), attrs: cell.attrs },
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
    """2026-12-02（剧本棋盘 UI 专项）：标签从棋盘右栏搬到**木牍资源条**（令牌），两处都留。

    - 棋盘：`#script-board-tags`（`.resbar-tokens`）在资源条里，令牌由脚本现铺；
    - 右栏：只留遗物 / 副本全局技能两栏（`#script-hud-columns`），不再有标签栏；
    - 整备面：`#script-loadout-tags` 仍是静态挂载点（窗里保留，用户口径"两处都留"）。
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
    tags_box = _element(loadout, element_id="script-loadout-tags")
    assert tags_box is not None, "整备面少了标签栏挂载点 `#script-loadout-tags`"
    assert "script-loadout-tags" in (tags_box["attrs"].get("class") or "").split(), tags_box
    assert tags_box["children"] == [], "挂载点是空的（格子由脚本现铺）"

    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    token_rule = _css_rule(".resbar-token")
    assert "vertical-rl" in token_rule, (
        f"标签令牌是竖排（中文令牌的形状）：{token_rule}"
    )
    assert "cursor: help" in _css_rule(".script-tag"), (
        "整备面的标签格要提示可悬停（说明住 title）"
    )


def test_the_tag_cells_print_the_name_and_carry_the_hover_text() -> None:
    """票 35 验收：真的 `script-loadout.js` 写出的标签格带着**作者文案**的悬停属性。

    - 棋盘右侧 HUD：只印名字（与 spec §10 的遗物 / 副本技能两栏同一条口径），不挂说明；
    - 整备面：名字 + `title` / `data-tag-desc`（同一份 `text`）；
    - 空栏都画一格占位（「无」/「这一轮没有标签。」），版式不随数量变。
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

    cell = probe["cell"]
    assert cell["text"] == "宝券", f"整备面印名字：{cell}"
    assert cell["attrs"].get("data-tag-id") == "tag.baoquan", cell
    assert cell["attrs"].get("data-tag-desc") == "进入商店时消耗：随机获得一件商品", (
        f"整备面的悬停说明住 `data-tag-desc`（同一份作者文案）：{cell}"
    )
    assert cell["attrs"].get("title") == "进入商店时消耗：随机获得一件商品", (
        f"悬停用 `title`（不必新造浮层）：{cell}"
    )
    assert "script-tag" in cell["className"].split(), cell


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

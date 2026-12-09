/* SGS 前端 · 剧本棋盘（M7 票 21 / spec §4「棋盘新视图」、票 05 UI-1）。
 *
 * 这一份脚本装两样东西，**它们必须一直是同一个渲染器**（D26）：
 *
 * 1. **节点图渲染器**：`scriptGraphRender(container, spec)` —— 图标 / 上方标题 / SVG 连线 /
 *    边条件标签的唯一画法。棋盘（这里）与编辑器（票 25 的 `script-editor.js`）都调它，
 *    实现期**不许出现第二份节点图画法**（`tests/test_web_static.py` 的两条机械断言：
 *    入口全局只有一处定义、静态目录里只有这一份文件画 `<line>`）。
 *    两种语境由一个 `mode` 区分：`"board"` = 玩家视角（画已走 / 当前 / 可走 / 关闭 /
 *    去不了的状态色），`"editor"` = 作者视角（**一个状态类都不写**）。
 * 2. **棋盘视图**：`scriptBoardShow` / `scriptBoardRender` / `scriptBoardRefresh` /
 *    `scriptBoardEnterNode`。判据全在服务端的棋盘体上（`state.script.board`，票 19 的
 *    `_board`）：节点状态、可到达集（`available`）、当前位置（`current` / `pending`）、
 *    死路原因（`board_error`）都是原样字段，前端**不重算**。
 *
 * 键盘 / 鼠标都只是"悬停出卡"的入口：`mouseenter` / `focus` 开卡，`mouseleave` / `blur` 收卡。
 * 卡就是原型那张纸签（`scriptBoardFillCard`：类型 / 名字 / 一句 flavor / 敌人 / 状态）；
 * **战斗简报**（座位布局 / 档位 / 血量 / 初始与随机技能 / 胜负 / 全局副本技能 / 奖励）不在卡上，
 * 由 `scriptBoardBattleBrief` 出行文案、铺在**战斗面**（`script-loadout.js:scriptFaceRenderBattle`）
 * ——用户 2026-12-03 裁定：原型 `.node-card` 装不下整份简报，简报搬到那一面。
 *
 * 位置纪律：本视图在回放视图**之后**（`index.html`）；注释里也不写那两个 `main` 的 id 字面量。
 */
"use strict";

/* ---------------------------------------------------------------- 常量 */

/** 节点图标统一 64×64（65,536 px²）；票 05 UI-1 的硬尺寸，CSS 同一条（`style.css`）。 */
const SCRIPT_GRAPH_ICON_PX = 64;

/** 标题在节点**上方**：标题行高 + 与图标之间的空隙。 */
const SCRIPT_GRAPH_TITLE_H = 20;
const SCRIPT_GRAPH_TITLE_GAP = 4;

/** 卡格（格子）尺寸：节点定死在格里居中，格与格之间留出连线与标题的空间。 */
const SCRIPT_GRAPH_CELL_W = 176;
const SCRIPT_GRAPH_CELL_H = 132;
const SCRIPT_GRAPH_MIN_CELL_W = 96;
const SCRIPT_GRAPH_PAD = 24;

/** 没有视口读数时（烟测垫片 / 非浏览器）的设计宽；真浏览器按 `window.innerWidth` 折页边。 */
const SCRIPT_GRAPH_DEFAULT_WIDTH = 1280;
const SCRIPT_GRAPH_PAGE_PAD = 32;

/** 棋盘 compact（2026-12-02 剧本棋盘 UI 专项）：36 图标、不画标题、一屏 8 列、节点不缩放。
 *
 * 只有**棋盘语境**传 `compact`（`scriptBoardRender`）；编辑器不传，几何逐字节保持旧行为。
 * 一屏 8 列 ⇒ 格宽 = 棋盘区宽 / 8，列数多于 8 时纸比视口宽、靠纸内拖拽（滚动已退役）。
 */
const SCRIPT_COMPACT_ICON = 36;
/** 命中盒 = 原型 `.node` 的 52dsu 方块（图标 36dsu 居中，悬停放大不撑破格子）。 */
const SCRIPT_COMPACT_HIT = 52;
const SCRIPT_COMPACT_COLS = 8;
const SCRIPT_COMPACT_JITTER_X = 0.15;
const SCRIPT_COMPACT_JITTER_Y = 0.12;

/** 字符串 → uint32 的确定性哈希（FNV-1a，**与原型 `proto.js:hashStr` 逐字节同一个函数**）。
 *
 *  连线弧度（bow）与墨圈种子都读它：同一份棋盘体每次画出来必须一模一样，不许 Math.random。
 */
function scriptGraphHash(text) {
  const source = String(text == null ? "" : text);
  let hash = 2166136261;
  for (let index = 0; index < source.length; index += 1) {
    hash ^= source.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/** 原型 `proto.js:mulberry` 的逐字副本：确定性 PRNG（节点抖动与墨圈种子都走它）。 */
function scriptGraphMulberry(seed) {
  let a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** 原型的**节点中心**（逐字照抄 `proto.js:nodePosition`，第 724–732 行）：
 *
 *      const rand = mulberry(hashStr(node.id + ":jit"));
 *      jx = (rand() - 0.5) * 2 * colW * 0.15 * jitter
 *      jy = (rand() - 0.5) * 2 * rowH * 0.12 * jitter
 *      x  = edge + (col + 0.5) * colW + jx
 *      y  = top  + (row + 0.5) * rowH + jy
 *
 *  抖动**必须是同一个 `mulberry` 连取两次**（x 一次、y 一次）：上一版用两支独立哈希
 *  （`hash%1000/1000`），节点落点与原型逐格不同，连线端点自然也跟着不同。
 */
function scriptGraphNodePosition(node, geom) {
  const rand = scriptGraphMulberry(scriptGraphHash(`${node.id}:jit`));
  const jx = (rand() - 0.5) * 2 * geom.colW * 0.15;
  const jy = (rand() - 0.5) * 2 * geom.rowH * 0.12;
  return {
    x: geom.edge + (node.col + 0.5) * geom.colW + jx,
    y: geom.top + (node.row + 0.5) * geom.rowH + jy,
  };
}

/** 节点 id → 0..1 的确定性抖动（同一节点每次画都在同一个位置：不许 Math.random）。 */
function scriptGraphJitter(text) {
  return (scriptGraphHash(text) % 1000) / 1000;
}

/** 房间类型 → 中文标签（房间里只存枚举值，标签是显示层的事）。 */
const SCRIPT_GRAPH_KIND_LABELS = {
  story: "剧情战斗",
  elite: "精英战",
  battle: "遭遇战",
  event: "事件",
  shop: "商店",
  unknown: "问号房",
};

/** 房间类型 → 图标名。**照原型 `proto.js:KIND` 那一列**：图标名与房间种类同名
 *  （story / elite / event / shop / unknown），Boss 由 `room.is_boss` 单独盖过。
 *  只有本仓多出来的一种房间需要映射：`battle`（意外战斗，只活在问号池里）借精英战的交叉双剑。
 */
const SCRIPT_GRAPH_ICON_NAMES = {
  battle: "elite",
};

/** 本进程内画过几次节点图：**唯一入口**被调用的机械读数（烟测断"棋盘与编辑器都走它"）。 */
let SCRIPT_GRAPH_DRAWS = 0;

/** 图例的显示顺序（M8 票 09 / spec §1）：五类**可挂节点**的房间种类，`elite` 用深红。
 *
 * 中文标签与节点悬停卡共用 `SCRIPT_GRAPH_KIND_LABELS`（标签只有一份）；这里只排顺序、
 * 给每一格挂 `data-room-kind`，颜色由 `style.css` 的 `.script-legend-item[data-room-kind]` 管。
 */
const SCRIPT_GRAPH_LEGEND_KINDS = ["story", "elite", "event", "shop", "unknown"];

/* -------------------------------------------------------------- 图标 */

/** 图标路径表：**逐字照抄**原型 `proto.js:ICON_PATHS`（第 54–65 行，64 viewBox）。
 *
 * 颜色全部走 `currentColor`：状态色只挂在节点上（原型 `.node[data-kind=…] .node-icon`），
 * 于是"红 = Boss"与"颜色 = 状态"是两条互不相干的渠道。图标里**没有文字节点**
 * （`?` / `!` 也画成路径），节点因此真的"只放图标"。
 */
const SCRIPT_GRAPH_ICON_PATHS = {
  story: '<path d="M24 12 L24 52" /><path d="M24 14 L46 21 L24 28 Z" />',
  elite: '<path d="M18 46 L46 18" /><path d="M46 46 L18 18" /><path d="M20 40 L24 44" /><path d="M44 40 L40 44" />',
  event: '<path d="M16 20 Q26 15 32 20 L32 48 Q26 43 16 47 Z" /><path d="M48 20 Q38 15 32 20 L32 48 Q38 43 48 47 Z" />',
  shop: '<path d="M20 30 Q14 42 20 48 Q32 54 44 48 Q50 42 44 30 Z" /><path d="M20 30 L32 22 L44 30" />',
  unknown: '<path d="M24 24 Q24 14 32 14 Q40 14 40 22 Q40 28 32 32 L32 38" /><circle cx="32" cy="47" r="2.5" />',
  boss: '<path d="M32 14 L32 38" /><circle cx="32" cy="47" r="2.5" />',
};

/** 一个节点的图标：`{name, markup}`。`name` 进 `data-icon`，供烟测 / 样式按名读。
 *
 *  六条路径与 `viewBox / stroke-width / linecap / linejoin` 全部照原型 `proto.js:svg`：
 *  64 viewBox、3.2 笔画、圆头圆角——图标看起来比旧版 3 略粗，就是原型的那一档。
 */
function scriptGraphIconMarkup(kind, boss) {
  const wanted = boss ? "boss" : (SCRIPT_GRAPH_ICON_NAMES[kind] || kind);
  const name = SCRIPT_GRAPH_ICON_PATHS[wanted] ? wanted : "unknown";
  const className = name === "boss"
    ? "script-icon script-icon-boss"
    : "script-icon";
  const markup = `<svg class="${className}" viewBox="0 0 64 64" fill="none"`
    + ' stroke="currentColor" stroke-width="3.2" stroke-linecap="round"'
    + ` stroke-linejoin="round" aria-hidden="true">${SCRIPT_GRAPH_ICON_PATHS[name]}</svg>`;
  return { name, markup };
}

/* -------------------------------------------------------------- 布局 */

/** 边条件标签的文案（空条件 = 不画标签；标签只读边自己的 `requires`）。 */
function scriptGraphEdgeLabel(edge) {
  const requires = (edge && edge.requires) || {};
  const flags = Array.isArray(requires.flags) ? requires.flags : [];
  const notFlags = Array.isArray(requires.not_flags) ? requires.not_flags : [];
  const parts = [];
  if (flags.length) parts.push(`需要 ${flags.join("、")}`);
  if (notFlags.length) parts.push(`不要 ${notFlags.join("、")}`);
  return parts.join("；");
}

/** 一条连线往哪边弯、弯多少（原型 `proto.js:renderEdges` 的两行原式）。
 *
 *  弧心落在两点连线的中垂线上：`bow` 的符号按 `hash(from+to)` 的奇偶定，大小
 *  `2.5 + hash(to) % 30 / 10`（dsu 级的小弧，2.5–5.4px）。同一条边每次画都弯同一边、同幅度。
 */
function scriptGraphEdgeBow(from, to) {
  const sign = scriptGraphHash(`${from}${to}`) % 2 === 0 ? 1 : -1;
  return sign * (2.5 + (scriptGraphHash(to) % 30) / 10);
}

/** 节点图几何的**纯函数**：节点格 / 图标 / 标题矩形的唯一来源，DOM 与样式都读它。
 *
 * `width` 由调用方给（棋盘 = 量到的内容宽；烟测显式喂 1280 / 1920 两档）：窄屏时只收
 * **格宽**，图标恒 64×64，标题恒在图标上方——于是"图标 + 标题 + 连线"在任何一档都不重叠。
 */
function scriptGraphLayout(spec) {
  const source = spec || {};
  const nodes = Array.isArray(source.nodes) ? source.nodes : [];
  const edges = Array.isArray(source.edges) ? source.edges : [];
  const layer = source.layer || {};
  const rows = Math.max(1, Number(source.rows) || Number(layer.rows) || 1);
  const cols = Math.max(1, Number(source.cols) || Number(layer.cols) || 1);
  const compact = source.compact === true;
  const requested = Math.max(
    SCRIPT_GRAPH_MIN_CELL_W + 2 * SCRIPT_GRAPH_PAD,
    Math.round(Number(source.width) || SCRIPT_GRAPH_DEFAULT_WIDTH),
  );
  const requestedHeight = Math.max(200, Math.round(Number(source.height) || 600));
  let width = requested;
  let height;
  let cellW;
  let cellH;
  let left;
  let top;
  let hit = 0;
  let icon = 0;
  const dsu = Math.max(0.5, Math.min(3, Number(source.dsu) || 1));

  if (compact) {
    /* 棋盘语境 = 原型 `prototypes/script-mode-ui/proto.js:layoutMap` 的同一条公式：
       纸内边缘 7.2% + 34dsu、上 82dsu、下 92dsu；格宽 = (纸宽 - 2*edge) / 列数、格高 =
       (纸高 - 上 - 下) / 行数。节点 52dsu 命中盒 / 36dsu 图标（dsu = 画布宽 / 1600，与
       CSS 的 `--dsu` 同一个单位——不这么算，窄窗口里图标会比设计稿大一截）。 */
    hit = SCRIPT_COMPACT_HIT * dsu;
    icon = SCRIPT_COMPACT_ICON * dsu;
    const edge = Math.round(requested * 0.072 + 34 * dsu);
    top = Math.round(82 * dsu);
    const bottom = Math.round(92 * dsu);
    left = edge;
    cellW = Math.max(icon + 8, (requested - edge * 2) / cols);
    cellH = Math.max(hit + 8, (requestedHeight - top - bottom) / rows);
    height = requestedHeight;
    width = requested;
  } else {
    const inner = Math.max(SCRIPT_GRAPH_ICON_PX + 16, requested - 2 * SCRIPT_GRAPH_PAD);
    cellW = Math.max(
      SCRIPT_GRAPH_MIN_CELL_W,
      Math.min(SCRIPT_GRAPH_CELL_W, Math.floor(inner / cols)),
    );
    cellH = SCRIPT_GRAPH_CELL_H;
    left = Math.max(SCRIPT_GRAPH_PAD, Math.round((width - cellW * cols) / 2));
    top = SCRIPT_GRAPH_PAD;
    height = top * 2 + rows * cellH;
    icon = SCRIPT_GRAPH_ICON_PX;
    hit = SCRIPT_GRAPH_ICON_PX;
  }

  const boxes = new Map();
  for (const node of nodes) {
    const col = Math.max(0, Math.min(cols - 1, Number(node.col) || 0));
    const row = Math.max(0, Math.min(rows - 1, Number(node.row) || 0));
    const cellX = left + col * cellW;
    const cellY = top + row * cellH;
    const state = scriptGraphNodeState(node, source.mode === "editor" ? "editor" : "board");
    if (compact) {
      /* **中心**坐标（CSS 用 translate(-50%,-50%) 落在纸上）：落在哪由原型的 `nodePosition` 说了算。 */
      const pos = scriptGraphNodePosition(
        { id: node.id, col, row },
        { edge: left, top, colW: cellW, rowH: cellH },
      );
      const cx = pos.x;
      const cy = pos.y;
      boxes.set(node.id, {
        id: node.id,
        row,
        col,
        compact,
        state: state.key,
        cellX: cx,
        cellY: cy,
        cellW: hit,
        cellH: hit,
        titleX: 0,
        titleY: 0,
        titleW: 0,
        titleH: 0,
        iconX: cx - icon / 2,
        iconY: cy - icon / 2,
        iconW: icon,
        iconH: icon,
      });
    } else {
      boxes.set(node.id, {
        id: node.id,
        row,
        col,
        compact,
        state: state.key,
        cellX,
        cellY,
        cellW,
        cellH,
        titleX: cellX,
        titleY: cellY,
        titleW: cellW,
        titleH: SCRIPT_GRAPH_TITLE_H,
        iconX: cellX + Math.round((cellW - icon) / 2),
        iconY: cellY + SCRIPT_GRAPH_TITLE_H + SCRIPT_GRAPH_TITLE_GAP,
        iconW: icon,
        iconH: icon,
      });
    }
  }

  const lines = [];
  for (const edge of edges) {
    const from = boxes.get(edge.from);
    const to = boxes.get(edge.to);
    if (!from || !to) continue; // 端点不在本层：不画（加载器已经拒绝断链，这里只是防御）
    lines.push({
      from: edge.from,
      to: edge.to,
      x1: from.iconX + from.iconW / 2,
      y1: from.iconY + from.iconH / 2,
      x2: to.iconX + to.iconW / 2,
      y2: to.iconY + to.iconH / 2,
      fromState: from.state,
      toState: to.state,
      bow: scriptGraphEdgeBow(edge.from, edge.to),
      label: scriptGraphEdgeLabel(edge),
    });
  }

  /* 地图特效的**一条路只有一条线**（用户 2026-12-03 实机口径）：
   *
   *   - 被这次特效打开的边（`opened`）⇒ **原边整条不画**（`replaced`），由金色覆盖路接替；
   *     走没走过都只画那一条金线：金色 → 走过之后**同一条线加深**（`overrides[].walked`）；
   *   - 被大雾废掉的边（`fog` 且不在 `opened` 里、也还没走过去）⇒ **同一条线**换成浅灰
   *     （`.fogged`，颜色由 CSS 从灰淡到浅灰）。
   *
   *  所以这里不再挂 `.covered`：`opacity .10` 的原边会从金线的虚线缺里透出来，看上去就是
   *  「一条暗金一条灰」——正是用户举的那个例子（0→3 走完不该还剩一条灰线）。 */
  const fx = source.mapFx || null;
  if (fx) {
    const opened = (fx.opened || []).map((id) => String(id));
    for (const line of lines) {
      if (String(line.from) !== String(fx.from)) continue;
      if (opened.includes(String(line.to))) {
        line.replaced = true;
        continue;
      }
      const walked = ["completed", "current"].includes(line.toState);
      if (fx.kind === "fog" && !walked) {
        line.fogged = true;
        /* 雾散之后再画：直接就是浅灰（`.faded` 静态档），不再重放一次「灰 → 浅灰」。 */
        line.faded = Boolean(fx.stripped);
      }
    }
  }

  /* 覆盖路径：照原型 `renderEdges` 856–872 —— 给**每个被打开的节点**画一条金色路
     （逐条生长：`animation-delay` = index × 110ms），它的普通边同时被 `.covered` 盖掉。
     `guide` 与 `fog` 都画：大雾那一格也是「新开辟的路」，用户 2026-12-03 要求它留在图上
     （原型只在 guide 画，是因为原型的大雾那格没有入边；本仓「覆盖取代边」之后同样没有边，
     不画就只剩一个金圈，看不出路是怎么开的）。
     `walked` = 这条金线**已经被走过**：交给 CSS 把金色加深，而不是另画一条黑线；
     `settled` = 这一组里**已经走过任何一条**：整组都不再流动（用户 2026-12-03 第 2 条——
     走了其中一条，另外两条也得停，它们是同一笔「开辟」的既成事实）。
     没有特效时保留本仓 I07a 的孤岛金线（下一列可走却没有入边的那几格）——两段互斥。 */
  const overrides = [];
  if (compact && fx) {
    const from = boxes.get(fx.from);
    if (from) {
      const walkedAny = (fx.opened || []).some((id) => {
        const box = boxes.get(String(id));
        return Boolean(box) && ["completed", "current"].includes(box.state);
      });
      (fx.opened || []).forEach((id, index) => {
        const to = boxes.get(String(id));
        if (!to) return;
        overrides.push({
          from: fx.from,
          to: String(id),
          x1: from.iconX + from.iconW / 2,
          y1: from.iconY + from.iconH / 2,
          x2: to.iconX + to.iconW / 2,
          y2: to.iconY + to.iconH / 2,
          /* 弧度照原型：方向按序号奇偶、幅度 3 + hash%18/6；生长从 index × 110ms 起。 */
          bow: (index % 2 === 0 ? 1 : -1) * (3 + (scriptGraphHash(String(id)) % 18) / 6),
          delay: index * 110,
          walked: ["completed", "current"].includes(to.state),
          settled: walkedAny,
        });
      });
    }
  } else if (compact) {
    const current = nodes.find((node) => node && node.current);
    const from = current ? boxes.get(current.id) : null;
    if (from) {
      const outgoing = new Set(edges.filter((edge) => edge.from === current.id).map((edge) => edge.to));
      for (const node of nodes) {
        if (!node || node.id === current.id || !node.available) continue;
        const to = boxes.get(node.id);
        if (!to || to.col !== from.col + 1 || outgoing.has(node.id)) continue;
        /* 覆盖线的弧度照原型 `renderEdges` 的覆盖那一段：方向按序号奇偶、幅度 3 + hash%18/6。 */
        const sign = overrides.length % 2 === 0 ? 1 : -1;
        overrides.push({
          from: current.id,
          to: node.id,
          x1: from.iconX + from.iconW / 2,
          y1: from.iconY + from.iconH / 2,
          x2: to.iconX + to.iconW / 2,
          y2: to.iconY + to.iconH / 2,
          bow: sign * (3 + (scriptGraphHash(node.id) % 18) / 6),
        });
      }
    }
  }

  return {
    width,
    height,
    rows,
    cols,
    cellW,
    cellH,
    top,
    left,
    compact,
    dsu,
    nodes: Array.from(boxes.values()),
    lines,
    overrides,
  };
}
/** 一条节点图连线（**唯一**一处 `<path>` 字面量）：普通边与覆盖线共用它。
 *
 *  形状照原型 `proto.js:renderEdges`：二次贝塞尔，控制点落在两点连线的中垂线上、
 *  偏移 `line.bow`（见 `scriptGraphEdgeBow`）。`bezier` 是类名后缀（`" visited"` 等），
 *  `extra` 是原样拼在属性区的那一段（覆盖路的 `animation-delay`，见 `renderEdges` 870），
 *  与 `data-edge` 并存——样式认原型那组类名，烟测与诊断仍能按 `data-edge` 读。
 */
function scriptGraphEdgePath(line, edgeState, bezier, extra) {
  const dx = line.x2 - line.x1;
  const dy = line.y2 - line.y1;
  const len = Math.max(1, Math.hypot(dx, dy));
  const bow = Number(line.bow) || 0;
  const mx = (line.x1 + line.x2) / 2 + (-dy / len) * bow;
  const my = (line.y1 + line.y2) / 2 + (dx / len) * bow;
  const classes = `edge script-edge${bezier || ""}`;
  return `<path class="${classes}" data-edge="${edgeState}"${extra || ""}`
    + ` d="M ${line.x1} ${line.y1} Q ${mx} ${my} ${line.x2} ${line.y2}" />`;
}

/** 连线（+ 编辑器语境的边条件标签）的 SVG 字符串（**唯一**一处 `<path>` 出口）。
 *
 * 条件标签只在**编辑器**画：玩家视角照原型不把 `需要 flag.xxx` 这种作者注记写在地图上
 * （点不动的节点由 toast 说到，见 `scriptBoardEnterNode`）。
 */
function scriptGraphEdgeMarkup(layout) {
  const showLabels = !layout.compact;
  /* 被金色覆盖路接替的边**整条不画**（`replaced`）：一条路只许有一条线。 */
  const lines = layout.lines.filter((line) => !line.replaced).map((line) => {
    const label = showLabels && line.label
      ? `<text class="script-edge-label" x="${Math.round((line.x1 + line.x2) / 2)}"`
        + ` y="${Math.round((line.y1 + line.y2) / 2) - 6}" text-anchor="middle">`
        + `${scriptGraphEscape(line.label)}</text>`
      : "";
    const live = line.fromState === "current" && line.toState === "available";
    const visited = ["completed", "current"].includes(line.fromState)
      && ["completed", "current"].includes(line.toState);
    /* 原型的两条状态类名：`visited`（走过的实线）/ `to-available`（当前出发的流动线）；
       地图特效再叠两条：`fogged`（被大雾废掉的路，同一条线淡成浅灰）/ `faded`（雾散之后
       重画的那一次直接落浅灰，不再重放动画）。
       被金色覆盖路接替的边在上面已经整条滤掉了（`replaced`），不会出现第二条线。 */
    const bezier = (visited ? " visited" : (live ? " to-available" : ""))
      + (line.fogged ? " fogged" : "")
      + (line.faded ? " faded" : "");
    return scriptGraphEdgePath(line, live ? "live" : (visited ? "visited" : ""), bezier) + label;
  }).join("");
  /* 覆盖路径逐条生长：`animation-delay` 两值（`overrideIn` + `edgeFlow`），与原型
     `renderEdges` 870 的 `style="animation-delay:${index * 110}ms,${index * 110}ms"` 同一条
     （index 0 也照写 `0ms`）。孤岛金线没有 `delay` 字段 ⇒ 不带这条 style。
     走过的金线加 `walked`：**加深这一条的颜色**，不另画黑线；这一组只要走过一条就整组
     加 `settled`（一起定住，用户 2026-12-03 第 2 条）。 */
  const overrides = (layout.overrides || []).map((line) => {
    const style = line.delay === undefined
      ? ""
      : ` style="animation-delay:${Number(line.delay) || 0}ms,${Number(line.delay) || 0}ms"`;
    const extra = ` override${line.walked ? " walked" : ""}${line.settled ? " settled" : ""}`;
    return scriptGraphEdgePath(line, "override", extra, style);
  }).join("");
  return `<svg class="script-graph-svg edge-layer" width="${layout.width}"`
    + ` height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}"`
    + ` aria-hidden="true">${lines}${overrides}</svg>`;
}

/** 标签是作者写的 flag id：进 SVG 字符串前转义（不是 innerHTML 拼任意 HTML）。 */
function scriptGraphEscape(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---------------------------------------------------------- 节点状态 */

/** 节点的状态（**只读服务端字段**：`status` / `current` / `available`）。
 *
 * 编辑器语境返回空 key：作者视角不画玩家状态色（票 05 §3.6）。这里不重算可到达集——
 * `available` 就是服务端 `available_next` 的原样结果。
 */
function scriptGraphNodeState(node, mode) {
  if (mode === "editor") return { key: "", label: "" };
  if (node && node.current) return { key: "current", label: "当前" };
  if (node && node.available) return { key: "available", label: "可走" };
  if (node && node.status === "completed") return { key: "completed", label: "已走" };
  if (node && node.status === "closed") return { key: "closed", label: "关闭" };
  return { key: "blocked", label: "去不了" };
}

/** 内部状态 → 原型 `.node-state-*` 的后缀（原型只有 done / current / available / closed / locked
 *  五态；"去不了"在原型就是 `locked`，两者是同一件事的两种叫法）。 */
const SCRIPT_GRAPH_NODE_STATE_CLASS = {
  completed: "done",
  current: "current",
  available: "available",
  closed: "closed",
  blocked: "locked",
};

/** 墨圈烘焙结果的缓存（键 = `节点id:朱印:不透明度`；同一个键只烘一次）。 */
const SCRIPT_NODE_RING_URLS = new Map();

/** 已过 / 当前节点的常驻墨圈：烘一张 PNG 当背景（`SgsEnso.bake(84, hash, {label, opacity})`）。
 *
 *  与原型同一档参数：走过的是「过」/0.78，进节点那一笔落的是「入」/0.82
 *  （`proto.js:enterNode` 1016：先 bake 一份「入」的，墨圈画完再挂上去）。同一个
 *  `id:label:opacity` 只烘一次。
 */
function scriptNodeRingUrl(nodeId, label, opacity) {
  const text = label || "过";
  const alpha = opacity === undefined ? 0.78 : Number(opacity);
  const key = `${nodeId}:${text}:${alpha}`;
  if (SCRIPT_NODE_RING_URLS.has(key)) return SCRIPT_NODE_RING_URLS.get(key);
  let url = "";
  try {
    if (typeof SgsEnso !== "undefined" && SgsEnso && typeof SgsEnso.bake === "function") {
      url = SgsEnso.bake(84, scriptGraphHash(String(nodeId)), { label: text, opacity: alpha }) || "";
    }
  } catch (error) {
    url = "";
  }
  SCRIPT_NODE_RING_URLS.set(key, url);
  return url;
}

/** 棋盘语境的一格：**照原型 `proto.js:renderNodes` 那一棵 DOM** ——
 *
 *  ``.node > .node-halo + (.node-hit > .node-icon) + .node-ring + .node-tag + .node-x``
 *
 *  类名与图层序原样搬（`.node-state-*` 由 `SCRIPT_GRAPH_NODE_STATE_CLASS` 映射），只多两个
 *  仓库自己的钩子：格子仍是 `.script-node`（烟测与状态类的锚点）、命中盒是 `<button>` 而不是
 *  空 span（键盘可达；样式上 `.node-hit` 与原型那个占位块等价）。
 */
function scriptGraphCompactCell(node, box, name, kind, boss, state, cols, stateClass) {
  const cell = document.createElement("div");
  const protoState = SCRIPT_GRAPH_NODE_STATE_CLASS[state.key] || "locked";
  cell.className = `script-node node node-state-${protoState}${stateClass ? ` ${stateClass}` : ""}`;
  cell.setAttribute("data-node-id", String(node.id));
  cell.setAttribute("data-kind", kind);
  cell.setAttribute("data-room-kind", kind);
  cell.setAttribute("data-boss", boss ? "1" : "0");
  if (box.col === cols - 1) cell.setAttribute("data-exit", "1");
  cell.style.position = "absolute";
  cell.style.left = `${box.cellX}px`;
  cell.style.top = `${box.cellY}px`;
  cell.style.width = `${box.cellW}px`;
  cell.style.height = `${box.cellH}px`;

  const halo = document.createElement("span");
  halo.className = "node-halo";
  cell.appendChild(halo);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "script-node-button node-hit";
  button.setAttribute("data-node-id", String(node.id));
  button.title = state.label ? `${name} · ${state.label}` : name;
  const icon = document.createElement("span");
  icon.className = "script-node-icon node-icon";
  const glyph = scriptGraphIconMarkup(kind, boss);
  icon.setAttribute("data-icon", glyph.name);
  icon.innerHTML = glyph.markup;
  /* 图标 36dsu（盒子 52dsu 由格子给）：两个尺寸都随 dsu 走，窄窗口里不缩放。 */
  icon.style.width = `${box.iconW}px`;
  icon.style.height = `${box.iconH}px`;
  button.appendChild(icon);
  cell.appendChild(button);

  if (state.key === "completed" || state.key === "current") {
    const ring = document.createElement("span");
    ring.className = "node-ring";
    ring.setAttribute("aria-hidden", "true");
    const url = scriptNodeRingUrl(node.id);
    if (url) ring.style.backgroundImage = `url("${url}")`;
    cell.appendChild(ring);
  }
  if (state.key === "current") {
    const tag = document.createElement("span");
    tag.className = "node-tag";
    tag.textContent = "在此";
    cell.appendChild(tag);
  }
  if (state.key === "closed") {
    const mark = document.createElement("span");
    mark.className = "node-x";
    mark.setAttribute("aria-hidden", "true");
    mark.innerHTML = '<svg viewBox="0 0 46 46" fill="none" stroke="currentColor" stroke-width="4"'
      + ' stroke-linecap="round"><path d="M12 12 L34 34"/><path d="M34 12 L12 34"/></svg>';
    cell.appendChild(mark);
  }
  return cell;
}

/** 一块节点格：棋盘语境 = 原型那棵树（上面那条），编辑器语境 = 标题在上、64×64 图标在下。
 *
 *  悬停 / 聚焦开卡，点击进节点；两个语境共用同一份监听接线。
 *  `layout` 只是**转手**给悬停钩子（原型 `showNodeCard` 读的就是 `layout` 的纸宽 / 纸高 / 边距）。
 */
function scriptGraphNodeCell(node, box, mode, handlers, cols, layout) {
  const room = (node && node.room) || {};
  const kind = String(room.kind || "unknown");
  const boss = Boolean(room.is_boss);
  const name = String(room.name || (node && node.id) || "");
  const state = scriptGraphNodeState(node, mode);
  /* 状态类的**唯一**出口（上面那两个分支都只读它）：`st-*` 是仓库自己的状态类名，
   * 棋盘挂在格子上（原型那棵树里命中盒是 `<button>`，不再叠一层状态底色），
   * 编辑器挂在图标按钮上（票 05 的五态规则认 `.script-node-button.st-*`）。 */
  const stateClass = state.key ? `st-${state.key}` : "";

  let cell;
  let button;
  if (box.compact) {
    cell = scriptGraphCompactCell(node, box, name, kind, boss, state, cols, stateClass);
    button = cell.children[1];
  } else {
    cell = document.createElement("div");
    cell.className = "script-node";
    cell.setAttribute("data-node-id", String(node.id));
    cell.setAttribute("data-room-kind", kind);
    cell.setAttribute("data-boss", boss ? "1" : "0");
    if (box.col === cols - 1) cell.setAttribute("data-exit", "1");
    cell.style.position = "absolute";
    cell.style.left = `${box.cellX}px`;
    cell.style.top = `${box.cellY}px`;
    cell.style.width = `${box.cellW}px`;
    cell.style.height = `${box.cellH}px`;

    const title = document.createElement("span");
    title.className = "script-node-title";
    title.textContent = name;
    title.style.position = "absolute";
    title.style.left = `${box.titleX - box.cellX}px`;
    title.style.top = `${box.titleY - box.cellY}px`;
    title.style.width = `${box.titleW}px`;
    title.style.height = `${box.titleH}px`;

    button = document.createElement("button");
    button.type = "button";
    button.className = "script-node-button";
    if (stateClass) button.classList.add(stateClass);
    button.setAttribute("data-node-id", String(node.id));
    button.title = state.label ? `${name} · ${state.label}` : name;
    button.style.position = "absolute";
    button.style.left = `${box.iconX - box.cellX}px`;
    button.style.top = `${box.iconY - box.cellY}px`;
    button.style.width = `${box.iconW}px`;
    button.style.height = `${box.iconH}px`;

    const icon = document.createElement("span");
    icon.className = "script-node-icon";
    const glyph = scriptGraphIconMarkup(kind, boss);
    icon.setAttribute("data-icon", glyph.name);
    icon.innerHTML = glyph.markup;
    button.appendChild(icon);

    cell.appendChild(title);
    cell.appendChild(button);
  }

  if (handlers) {
    if (typeof handlers.onNodeHover === "function") {
      const open = () => handlers.onNodeHover(node, box, layout);
      cell.addEventListener("mouseenter", open);
      button.addEventListener("focus", open);
    }
    if (typeof handlers.onNodeLeave === "function") {
      const close = () => handlers.onNodeLeave(node);
      cell.addEventListener("mouseleave", close);
      button.addEventListener("blur", close);
    }
    if (typeof handlers.onNodeClick === "function") {
      button.addEventListener("click", () => handlers.onNodeClick(node));
    }
    // M8 票 09：右键节点（编辑器连线的第一击 / 第二击）。挂在**格子**上：右键标题也算点这个
    // 节点（图标按钮在格子里，事件会冒上来）。棋盘语境不传这个钩子 ⇒ 一个监听都不挂。
    if (typeof handlers.onNodeContext === "function") {
      cell.addEventListener("contextmenu", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        handlers.onNodeContext(node);
      });
    }
  }
  return cell;
}

/* ---------------------------------------------------------- 渲染器 */

/** **唯一**的节点图渲染入口：图标 + 上方标题 + SVG 连线 + 边条件标签。
 *
 * `spec` = `{mode, layer:{rows,cols}, nodes, edges, width, onNodeHover, onNodeLeave, onNodeClick}`
 * ——棋盘直接喂服务端的棋盘体（多出来的键不看），编辑器喂它自己的节点 / 连线（票 25）。
 * 返回 `{mode, layout, count}`；调用一次 `scriptGraphDrawCount()` +1。
 */
function scriptGraphRender(container, spec) {
  if (!container) return null;
  const source = spec || {};
  const mode = source.mode === "editor" ? "editor" : "board";
  const nodes = Array.isArray(source.nodes) ? source.nodes : [];
  const edges = Array.isArray(source.edges) ? source.edges : [];
  const layout = scriptGraphLayout(source);
  SCRIPT_GRAPH_DRAWS += 1;

  container.innerHTML = "";
  container.setAttribute("data-graph-mode", mode);
  /* 棋盘语境的定位与高度全在 CSS（`.script-board-graph` 铺满纸）；编辑器才写内联。 */
  container.style.position = layout.compact ? "" : "relative";
  container.style.height = layout.compact ? "" : `${layout.height}px`;
  container.setAttribute("data-graph-compact", layout.compact ? "1" : "0");

  const edgeLayer = document.createElement("div");
  edgeLayer.className = "script-graph-edges";
  edgeLayer.setAttribute("data-graph-layer", "edges");
  edgeLayer.innerHTML = scriptGraphEdgeMarkup(layout);
  container.appendChild(edgeLayer);

  const nodeLayer = document.createElement("div");
  nodeLayer.className = "script-graph-nodes node-layer";
  nodeLayer.setAttribute("data-graph-layer", "nodes");
  for (const node of nodes) {
    const box = layout.nodes.find((entry) => entry.id === node.id);
    if (!box) continue;
    nodeLayer.appendChild(scriptGraphNodeCell(node, box, mode, source, layout.cols, layout));
  }
  container.appendChild(nodeLayer);
  return { mode, layout, count: nodeLayer.children.length };
}

/** 画过几次节点图（烟测断"棋盘与编辑器调的是同一个函数"的读数口）。 */
function scriptGraphDrawCount() {
  return SCRIPT_GRAPH_DRAWS;
}

/* ------------------------------------------------------------ 棋盘视图 */

/** 内容宽：真浏览器量**容器**（页身是 1180 居中栏，不能拿视口宽当内容宽），
 *  垫片没有布局引擎（也没有 `window.innerWidth`）⇒ 设计宽 1280；调用方也可以显式喂 `width`。 */
function scriptGraphWidth(container) {
  if (typeof window !== "undefined") {
    const target = container || $("script-board-graph");
    const measured = target ? Number(target.clientWidth) : 0;
    if (measured > 0) return Math.max(320, Math.floor(measured));
    const paper = $("script-paper");
    const paperW = paper ? Number(paper.clientWidth) : 0;
    if (paperW > 0) return Math.max(320, Math.floor(paperW));
    const viewport = Number(window.innerWidth);
    if (Number.isFinite(viewport) && viewport > 0) {
      return Math.max(320, Math.floor(viewport - SCRIPT_GRAPH_PAGE_PAD * 2));
    }
  }
  return SCRIPT_GRAPH_DEFAULT_WIDTH;
}

/** 棋盘提示行（`#script-board-hint`）：动作回执与"现在该做什么"共用这一格。 */
function scriptBoardHint(text) {
  const node = $("script-board-hint");
  if (node) node.textContent = text || "";
  return text || "";
}

/** 图例（M8 票 09 / spec §1）：五类可挂节点的中文标签 + `elite` 深红。
 *
 * 标签不在这里抄第二份：逐类读 `SCRIPT_GRAPH_KIND_LABELS`（渲染器那份唯一表）。
 * 幂等：每次重画棋盘都重建这五个格子（五格，不贵），标签与颜色不随棋盘体变。
 */
function scriptBoardRenderLegend() {
  const box = $("script-board-legend");
  if (!box) return null;
  box.innerHTML = "";
  for (const kind of SCRIPT_GRAPH_LEGEND_KINDS) {
    const item = document.createElement("span");
    item.className = "script-legend-item";
    item.setAttribute("data-room-kind", kind);
    item.textContent = SCRIPT_GRAPH_KIND_LABELS[kind] || kind;
    box.appendChild(item);
  }
  /* 2026-12-02：状态行（已过 / 在此 / 可走 / 封路）并进纸尾图例。 */
  const states = [
    ["done", "已过"], ["current", "在此"], ["available", "可走"], ["closed", "封路"],
    ["override", "覆盖路"], ["fog", "雾中"],
  ];
  const stateBox = document.createElement("span");
  stateBox.className = "script-legend-states";
  for (const [key, label] of states) {
    const dot = document.createElement("span");
    dot.className = "script-legend-state";
    dot.setAttribute("data-state", key);
    dot.textContent = label;
    stateBox.appendChild(dot);
  }
  box.appendChild(stateBox);
  return box;
}

/* --------------------------------------------- 手卷：纸内拖拽（不缩放） */

/** 纸的**撕边**：照原型 `proto.js:decklePath` —— 上下两条毛边，40 段确定性抖动
 *  （上边 ±2.5px、下边 ±3px），种子是 `hashStr("paper")` 走同一支 `mulberry`。
 *  返回 `polygon(...)`（直接写 `paper.style.clipPath`）。
 *
 *  **唯一的偏离**：原型把 x 写成量到的 px（`w * i / steps`），这里写 `%`、底边写
 *  `calc(100% - 1px + 抖动)`。量到尺寸的那一刻两者逐点相同；但纸一旦比量的时候更高
 *  （字体到位 / 面板换档 / 窗口缩放），px 版会把纸的**下半截连同纸尾图例**一起裁掉
 *  （本轮实机踩到：纸 718 高、裁剪停在 604，纸尾整块消失）。百分比版自己跟着走。
 */
function scriptPaperDeckle() {
  let state = scriptGraphHash("paper") >>> 0;
  const rand = () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const steps = 40;
  const points = [];
  for (let index = 0; index <= steps; index += 1) {
    const wobble = (rand() - 0.5) * 5;
    points.push(`${((100 * index) / steps).toFixed(2)}% ${(1 + wobble).toFixed(1)}px`);
  }
  for (let index = steps; index >= 0; index -= 1) {
    const wobble = (rand() - 0.5) * 6;
    points.push(`${((100 * index) / steps).toFixed(2)}% calc(100% - 1px + ${wobble.toFixed(1)}px)`);
  }
  return `polygon(${points.join(",")})`;
}

let SCRIPT_BOARD_PAN = { x: 0, base: 0, dragging: false, startX: 0, wired: false };

/** 进棋盘的**镜头参数表**（票 03 D，用户 2026-12-09 三次裁定）。
 *
 *  - `fadeInMs` = **首次进入**时的**渐入**：整屏黑场在 `2000`ms 内淡到 0；
 *  - `holdMs` = **首次进入这一轮**时先停多久（`3000`）。渐入与它**同起点** ⇒
 *    「2s 由黑转亮 + 剩 1s 纯静止」正好填满这 3s 空档；
 *    **其余时候归位不停顿、直接移动**（重进棋盘 / 拖过之后归位都是这一档）；
 *  - `glideMs` = 归位时长（`2000`），**匀减速**（`easing`，唯一实现 `scriptBoardCameraEase`）；
 *  - `homeMinPx` = **进棋盘**时「当前位置 ↔ 完美位置」相距超过这个数（CSS px）才归位。
 *
 *  三条纪律：① 全程**不阻操作**（不挂 `pointer-events`、不锁滚动，纸只是被 `transform` 挪）；
 *  ② 用户拖纸即停（`wireScriptBoardPan` 的 pointerdown 走 `scriptBoardCameraCancel`）；
 *  ③ 地图特效（仙人指路 / 大雾）也要挪纸 ⇒ 特效优先，那一拍不归位。
 */
const SCRIPT_BOARD_CAMERA = {
  fadeInMs: 2000,
  holdMs: 3000,
  glideMs: 2000,
  easing: "easeOutCubic",
  homeMinPx: 150,
};

/** 镜头那一拍：rAF 句柄 + 代次（换拍即作废旧回调）+ 停表 + 完美位置 / 已"首次进入"的那一轮。 */
let SCRIPT_BOARD_CAMERA_STATE = {
  frame: 0,
  token: 0,
  cancelled: false,
  perfect: null,
  runId: "",
};

/** 平移范围：纸（`.script-board-scroll`，宽 114%）比棋盘区宽出来的那一截，左右各半。
 *  初始停在正中（0）——与原型 `.map-scroll { left: -7%; width: 114% }` 同一条。 */
function scriptPaperPanBounds() {
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  if (!stage || !scroll) return { min: 0, max: 0 };
  const stageW = Number(stage.clientWidth) || 0;
  const scrollW = Number(scroll.offsetWidth) || Math.round(stageW * 1.14) || 0;
  const half = Math.max(0, scrollW - stageW) / 2;
  return { min: -half, max: half };
}

function scriptPaperApplyPan(x) {
  const scroll = $("script-board-scroll");
  if (!scroll) return null;
  const { min, max } = scriptPaperPanBounds();
  const value = Math.max(min, Math.min(max, Number(x) || 0));
  SCRIPT_BOARD_PAN.x = value;
  scroll.style.transform = `translateX(${Math.round(value)}px)`;
  return value;
}

/** 纸内某个 x（节点中心，纸内坐标）摆到舞台正中的平移值；量不到几何时回 `null`（调用方不挪纸）。
 *
 *  纸在 scroll 里左右各留 20dsu ⇒ `pan = scrollW/2 - pad - cellX`（`pad` = 撕边内缩）。
 *  这条公式只有这一份：地图特效（`scriptBoardPanToFx`）与进棋盘的镜头（`scriptBoardCameraStart`）
 *  都读它，别再各推一次。
 */
function scriptPaperPanToCell(cellX) {
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  const paper = $("script-paper");
  if (!stage || !scroll) return null;
  const stageW = Number(stage.clientWidth) || 0;
  const scrollW = Number(scroll.offsetWidth) || 0;
  const paperW = Number(paper && paper.offsetWidth) || 0;
  if (!stageW || !scrollW) return null;
  const pad = Math.max(0, (scrollW - paperW) / 2);
  return scrollW / 2 - pad - (Number(cellX) || 0);
}

/** 把平移值夹进纸的平移范围（唯一的夹取实现：`scriptPaperApplyPan` 与镜头都读它）。 */
function scriptPaperClampPan(x) {
  const { min, max } = scriptPaperPanBounds();
  return Math.max(min, Math.min(max, Number(x) || 0));
}

function scriptPaperApplyPan(x) {
  const scroll = $("script-board-scroll");
  if (!scroll) return null;
  const value = scriptPaperClampPan(x);
  SCRIPT_BOARD_PAN.x = value;
  scroll.style.transform = `translateX(${Math.round(value)}px)`;
  return value;
}

/** 纸内某个 x（节点中心，纸内坐标）摆到舞台正中的平移值；量不到几何时回 `null`（调用方不挪纸）。
 *
 *  纸在 scroll 里左右各留 20dsu ⇒ `pan = scrollW/2 - pad - cellX`（`pad` = 撕边内缩）。
 *  这条公式只有这一份：地图特效（`scriptBoardPanToFx`）与镜头（`scriptBoardCameraPan`）都读它。
 */
function scriptPaperPanToCell(cellX) {
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  const paper = $("script-paper");
  if (!stage || !scroll) return null;
  const stageW = Number(stage.clientWidth) || 0;
  const scrollW = Number(scroll.offsetWidth) || 0;
  const paperW = Number(paper && paper.offsetWidth) || 0;
  if (!stageW || !scrollW) return null;
  const pad = Math.max(0, (scrollW - paperW) / 2);
  return scrollW / 2 - pad - (Number(cellX) || 0);
}

/** 镜头允许的平移范围：**纸必须盖满舞台**（抵住地图边界就停，不把纸拖出屏幕留半屏空白）。
 *
 *  与手拖的 `scriptPaperPanBounds`（±半截纸宽，纸沿还各留 20dsu 撕边）差一个 `pad`：
 *  镜头是给玩家"看地图"的，最右列的节点**不会**被强行摆到正中——镜头的**中心**按节点算，
 *  实际落点按这条范围夹（用户 2026-12-09：「实际镜头要考虑地图边界」）。
 *
 *  读数与 `scriptGraphLayout` 的纸宽 / `scriptBoardRender` 的 `left/width` 同源：
 *  scroll 左沿在舞台坐标里是 `-(scrollW-stageW)/2`，纸再内缩 `pad`。
 *  纸比舞台还窄（极端窄窗）⇒ 只能停在正中（`{min:0, max:0}`），镜头因此不会动。
 */
function scriptPaperCameraPanBounds() {
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  const paper = $("script-paper");
  if (!stage || !scroll) return null;
  const stageW = Number(stage.clientWidth) || 0;
  const scrollW = Number(scroll.offsetWidth) || 0;
  const paperW = Number(paper && paper.offsetWidth) || 0;
  if (!stageW || !scrollW || !paperW) return null;
  const pad = Math.max(0, (scrollW - paperW) / 2);
  const half = Math.max(0, scrollW - stageW) / 2;
  const max = half - pad;
  const min = stageW - paperW + half - pad;
  if (max < min) return { min: 0, max: 0 };
  return { min, max };
}

/** 把纸内某个 x 换算成**镜头**平移值（先把节点摆正中，再夹进地图边界）；量不到几何回 `null`。 */
function scriptBoardCameraPan(cellX) {
  const raw = scriptPaperPanToCell(cellX);
  const bounds = scriptPaperCameraPanBounds();
  if (raw === null || !bounds) return null;
  return Math.max(bounds.min, Math.min(bounds.max, raw));
}

/** 匀减速（ease-out）：`1 - (1-t)^3`——起手最快、收尾最慢，与 `SCRIPT_BOARD_CAMERA.easing` 同档。 */
function scriptBoardCameraEase(t) {
  const rest = 1 - Math.max(0, Math.min(1, Number(t) || 0));
  return 1 - rest * rest * rest;
}

/** 停下正在跑的归位（拖纸 / 换拍 / 换局都从这里过）。 */
function scriptBoardCameraCancel() {
  SCRIPT_BOARD_CAMERA_STATE.cancelled = true;
  SCRIPT_BOARD_CAMERA_STATE.token += 1;
  const frame = SCRIPT_BOARD_CAMERA_STATE.frame;
  SCRIPT_BOARD_CAMERA_STATE.frame = 0;
  if (frame && typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
    window.cancelAnimationFrame(frame);
  }
  return null;
}

/** 「当前节点」的 id：`pending` → 棋盘体的 `current` → **开始节点**（第 0 列）。
 *
 *  刚开档时服务端说"还没进过本大节"（`current_node` 回 `None`，棋盘体里没有一格带
 *  `current`）——那正是用户口径里的「**开始节点**」：一步都还没走，镜头该归位到入口那一格。
 *  多入口时取棋盘体载荷顺序的第一格（前端不另挑"最像入口"的那一格）。
 *
 *  注意 `pending` 那一格正是棋盘体里 `current: true` 的那一格（服务端 `_board` 同一个判据），
 *  故待结算期间这里点到的就是玩家脚下那一格。
 */
function scriptBoardCameraTargetId(board) {
  const nodes = (board && board.nodes) || [];
  const pending = board && board.pending
    ? String(board.pending.node_id || "").split("/").pop()
    : "";
  if (pending) return pending;
  const current = nodes.find((node) => node && node.current);
  if (current) return String(current.id || "");
  const start = nodes.find((node) => node && Number(node.col) === 0) || null;
  return start ? String(start.id || "") : "";
}

/** 布局里的**最右**一格（首次进棋盘时当前位置落在这里）。 */
function scriptBoardCameraRightest(layout) {
  const boxes = ((layout && layout.nodes) || []).filter((box) => box && Number.isFinite(box.cellX));
  if (!boxes.length) return null;
  return boxes.reduce((best, box) => (box.cellX > best.cellX ? box : best), boxes[0]);
}

/** **镜头完美位置** = 当前节点居中，**夹进地图边界**（抵住边就停在边界上）；量不到几何回 `null`。 */
function scriptBoardCameraPerfect(layout, board) {
  const id = scriptBoardCameraTargetId(board);
  const boxes = ((layout && layout.nodes) || []).filter((box) => box && Number.isFinite(box.cellX));
  const target = boxes.find((box) => String(box.id) === id) || null;
  if (!target) return null;
  return scriptBoardCameraPan(target.cellX);
}

/** **镜头归位**：从 `from` 匀减速 `glideMs` 走到 `to`；`holdMs > 0` 时先原地停那么久。
 *
 *  不阻操作、不锁滚动：整段只改纸的 `transform`。返回读数 `{from, to, holdMs, homing, token}`
 *  （烟测 / 排障读它，不读墙钟）。
 */
function scriptBoardCameraHome(from, to, holdMs) {
  scriptBoardCameraCancel();
  SCRIPT_BOARD_CAMERA_STATE.cancelled = false;
  SCRIPT_BOARD_CAMERA_STATE.token += 1;
  const token = SCRIPT_BOARD_CAMERA_STATE.token;
  const hold = Math.max(0, Number(holdMs) || 0);
  const raf = typeof window !== "undefined" && typeof window.requestAnimationFrame === "function"
    ? window.requestAnimationFrame.bind(window)
    : null;
  if (!raf) {
    // 没有 rAF 的环境（非浏览器 / 垫片缺件）：直接落在完美位置，不假装补间。
    scriptPaperApplyPan(to);
    return { from, to, holdMs: hold, homing: false, token };
  }
  const clock = () => (typeof performance !== "undefined" && typeof performance.now === "function"
    ? performance.now()
    : Date.now());
  const started = clock();
  const frame = () => {
    if (SCRIPT_BOARD_CAMERA_STATE.token !== token || SCRIPT_BOARD_CAMERA_STATE.cancelled) {
      SCRIPT_BOARD_CAMERA_STATE.frame = 0;
      return null;
    }
    const elapsed = Math.max(0, clock() - started);
    if (elapsed >= hold) {
      const t = Math.min(1, (elapsed - hold) / SCRIPT_BOARD_CAMERA.glideMs);
      scriptPaperApplyPan(from + (to - from) * scriptBoardCameraEase(t));
      if (t >= 1) {
        SCRIPT_BOARD_CAMERA_STATE.frame = 0;
        return null;
      }
    }
    SCRIPT_BOARD_CAMERA_STATE.frame = raf(frame);
    return null;
  };
  SCRIPT_BOARD_CAMERA_STATE.frame = raf(frame);
  return { from, to, holdMs: hold, homing: true, token };
}

/** 一拍棋盘之后的镜头裁决（票 03 D 的四条，用户 2026-12-09 重述）。
 *
 *  1. **完美位置** = 当前节点居中；**点击进入节点**（棋盘体带上 `pending`）就跟着重设；
 *  2. **当前位置**：**首次进入这一轮**时定在**最右节点居中**；之后每次进棋盘都保留
 *     （玩家拖到哪儿就在哪儿）。**退出节点**（上一拍在节点里、这一拍回到地图）时
 *     当前位置**重设为当前节点**（= 完美位置）；
 *  3. **归位** = 从当前位置匀减速 `glideMs` 到完美位置；只有**首次进入**时先停 `holdMs`
 *     （3s 看全貌），其余时候直接移动；拖纸即停；
 *  4. 只有**进棋盘**那一拍、且两处相距 **> `homeMinPx`** 才归位（页内重画 / 刷新不归位）。
 */
function scriptBoardCameraSync(layout, board, options) {
  const opts = options || {};
  const perfect = scriptBoardCameraPerfect(layout, board);
  if (perfect === null) return null;
  SCRIPT_BOARD_CAMERA_STATE.perfect = perfect;
  const runId = String((board && board.run_id) || "");
  const first = SCRIPT_BOARD_CAMERA_STATE.runId !== runId;
  SCRIPT_BOARD_CAMERA_STATE.runId = runId;
  /* 退出节点：上一拍在节点里、这一拍回到地图 ⇒ 当前位置 := 当前节点（不是补间，是重设）。 */
  if (opts.hadPending && !board.pending) {
    scriptBoardCameraCancel();
    scriptPaperApplyPan(perfect);
    return { perfect, current: SCRIPT_BOARD_PAN.x, homing: false, first };
  }
  if (!opts.entering) return { perfect, current: SCRIPT_BOARD_PAN.x, homing: false, first };
  // 首次进入这一轮：当前位置 = 最右节点居中（同样是"切"，没有补间；同样受地图边界夹取）。
  if (first) {
    const rightest = scriptBoardCameraRightest(layout);
    const right = rightest ? scriptBoardCameraPan(rightest.cellX) : null;
    if (right !== null) scriptPaperApplyPan(right);
  }
  const current = Number(SCRIPT_BOARD_PAN.x) || 0;
  // 4. 相距不超过 `homeMinPx` 就不归位（玩家拖出来的小偏移要留着）。
  if (Math.abs(current - perfect) <= SCRIPT_BOARD_CAMERA.homeMinPx) {
    return { perfect, current, homing: false, first };
  }
  // 3. 归位：首次进入先停 3s（渐入 2s + 静止 1s，看全貌），其余时候直接走。
  const hold = first ? SCRIPT_BOARD_CAMERA.holdMs : 0;
  if (hold > 0) {
    scriptBoardFadeIn(SCRIPT_BOARD_CAMERA.fadeInMs);
    scriptBoardOpenSfx();
  }
  return scriptBoardCameraHome(current, perfect, hold);
}

/** 开幕声（票 03 D / 用户 2026-12-09）：与渐入**同起点**响一声 `voices/start_bang.mp3`。
 *
 *  模块缺件 / 没有 `Audio` / 自动播放被拒都静默（`sfx-board-open.js` 自己吞掉）——画面照旧。
 *  只有**首次进入这一轮**且真的要归位时才响：页内重画、拖过之后重返、退出节点都不响。
 */
function scriptBoardOpenSfx() {
  if (typeof SgsBoardOpenSfx === "undefined" || !SgsBoardOpenSfx) return null;
  if (typeof SgsBoardOpenSfx.bang !== "function") return null;
  return SgsBoardOpenSfx.bang();
}

/** 画完之后把纸摆好：**换了一轮**才停回正中（`pan = 0`），同一轮重画保留玩家拖到的位置。
 *
 *  原型 `layoutMap` 是 `state.pan = clamp(state.pan, …)`——只夹不重置。我们原来每一拍都
 *  拉回正中：13 列的大节里，玩家刚拖到左边的当前格会在下一拍被甩回屏幕外
 *  （2026-12-03 实机：地图特效因此在屏幕外播完，用户看到的是「没有雾气特效」）。
 */
function scriptPaperCenterPan(runId) {
  const key = String(runId || "");
  if (SCRIPT_BOARD_PAN.runId === key && SCRIPT_BOARD_PAN.runId !== undefined) {
    return scriptPaperApplyPan(SCRIPT_BOARD_PAN.x);
  }
  SCRIPT_BOARD_PAN.runId = key;
  return scriptPaperApplyPan(0);
}

/** 接线：按住**空白**拖动（拖拽层在纸内、节点层之下；节点层只有节点自己吃指针）。 */
function wireScriptBoardPan() {
  const grab = $("script-paper-grab");
  if (!grab || SCRIPT_BOARD_PAN.wired) return null;
  SCRIPT_BOARD_PAN.wired = true;
  const paper = $("script-paper");
  grab.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) return;
    /* 票 03 D4：**拖拽地图即取消**进棋盘的镜头补间（并记住"已取消"——本次进棋盘不再自动补间）。
       放在最前面：用户的手指一旦落下，纸就该听他/她的，不再被 rAF 抢着改 `transform`。 */
    scriptBoardCameraCancel();
    SCRIPT_BOARD_PAN.dragging = true;
    SCRIPT_BOARD_PAN.startX = Number(event.clientX) || 0;
    SCRIPT_BOARD_PAN.base = Number(SCRIPT_BOARD_PAN.x) || 0;
    if (paper) paper.classList.add("is-dragging");
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (event && typeof event.stopPropagation === "function") event.stopPropagation();
  });
  const move = (event) => {
    if (!SCRIPT_BOARD_PAN.dragging) return null;
    const dx = (Number(event.clientX) || 0) - SCRIPT_BOARD_PAN.startX;
    return scriptPaperApplyPan(SCRIPT_BOARD_PAN.base + dx);
  };
  const up = () => {
    SCRIPT_BOARD_PAN.dragging = false;
    if (paper) paper.classList.remove("is-dragging");
    return null;
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
  return null;
}

/* ------------------------------------------------- 提示（toast，照原型） */

/** 纸面 toast 的层（固定贴在画布底部，不随纸平移）。 */
function scriptBoardToastLayer() {
  let layer = document.getElementById("script-board-toasts");
  if (!layer) {
    layer = document.createElement("div");
    layer.id = "script-board-toasts";
    layer.className = "script-board-toasts";
    layer.setAttribute("aria-live", "polite");
    document.body.appendChild(layer);
  }
  return layer;
}

/** 一条纸签提示（原型 `toast(text, {color})`）：2.6s 后自己淡出。
 *
 *  `big` = 原型 `.toast.is-big` 那一档（商店「钱不够 / 买不了」的放大提示）。
 */
function scriptBoardToast(text, color, big) {
  const message = String(text || "");
  if (!message) return null;
  const layer = scriptBoardToastLayer();
  const el = document.createElement("div");
  el.className = big ? "script-board-toast is-big" : "script-board-toast";
  const dot = document.createElement("i");
  dot.className = "dot";
  dot.style.background = color || "#8a8a82";
  el.appendChild(dot);
  const span = document.createElement("span");
  span.textContent = message;
  el.appendChild(span);
  layer.appendChild(el);
  window.setTimeout(() => el.classList.add("is-out"), 2400);
  window.setTimeout(() => {
    if (el.parentNode) el.parentNode.removeChild(el);
  }, 2900);
  return el;
}

/** 图上某一格的元素（按 node id）。**广度优先**找那一格：烟测垫片没有
 *  `querySelectorAll`，只认 children / getAttribute。 */
function scriptBoardNodeCell(nodeId) {
  const graph = $("script-board-graph");
  if (!graph) return null;
  const queue = Array.from(graph.children || []);
  while (queue.length) {
    const el = queue.shift();
    if (el.getAttribute && el.getAttribute("data-node-id") === String(nodeId)) return el;
    if (el.children) queue.push(...Array.from(el.children));
  }
  return null;
}

/** 不可进入的节点被点：**摇晃**（原型 `nodeHint`）——不播墨圈、不渐黑。 */
function scriptBoardNodeShake(node) {
  if (!node) return null;
  const cell = scriptBoardNodeCell(node.id);
  if (!cell) return null;
  /* 类名照原型 `proto.js:nodeHint`：`shake`（`.node.shake` 那一拍 0.34s）。 */
  cell.classList.remove("shake");
  void cell.offsetWidth;
  cell.classList.add("shake");
  window.setTimeout(() => cell.classList.remove("shake"), 380);
  return cell;
}

/* ------------------------------------- 地图特效：仙人指路 / 大雾迷途（原型一整套） */

/** 这一屏地图上的那一份特效（原型 `proto.js:state.mapFx`）：`null` = 没有特效。
 *
 *  形状 `{kind, from, targets, opened, board, played}`：
 *   - `kind`：`"guide"`（仙人指路）/ `"fog"`（大雾迷途）；
 *   - `from`：从哪一格出发（原型 `cur.id`）；
 *   - `opened`：这次打开的是哪几格（金线 / 迸光 / 「只剩一格」都读它）；
 *   - `targets`：下一列除已结算外的**所有**节点（雾团往它们那边铺，原型 `addFogBlobs` 的第二个参数）；
 *   - `board`：它挂在哪一份棋盘体上（换局 / 换大节 ⇒ 旧的那份作废）；
 *   - `played`：迸光 / 说明签 / 雾团只播一次（重画同一份棋盘体不再重播）。
 */
let SCRIPT_BOARD_MAP_FX = null;

/** 节点上炸一团暖光（原型 `proto.js:burstNode` 2597–2604 + `.node-burst` CSS 1658–1668）。 */
function scriptBoardNodeBurst(nodeId) {
  const cell = scriptBoardNodeCell(nodeId);
  if (!cell) return null;
  const burst = document.createElement("span");
  burst.className = "node-burst";
  burst.setAttribute("aria-hidden", "true");
  cell.appendChild(burst);
  window.setTimeout(() => {
    if (burst.parentNode) burst.parentNode.removeChild(burst);
  }, 950);
  return burst;
}

/** 原型 `applyMapFx(kind)`：定下「从哪一格出发、打开了哪几格」，其余交给这一拍的渲染。
 *
 *  **数据接入（唯一的换法）**：原型在这里就地翻 `state.nodes[].state`（`saved` 备份、退出还原）；
 *  本仓的「下一列开哪几格」是**服务端算完才下发的**——事件选项的 `open_reach` 写进
 *  `run.reach`，而 `sgs.script.board.available_next` 的「**覆盖取代边**」（ADR-034）让下一列的
 *  可走集恰好就是这次打开的那几格：`all` = 整列、`random_one` = 结算时抽定的那一格。
 *  所以这里**不翻状态、也不抽签**（前端再抽一次会抽到与存档不同的那一格）：
 *  `opened` = 棋盘体里**下一列可走**的节点，`targets` = 下一列除已结算外的全部节点。
 *  服务端棋盘体一个字节都不改，特效只活在表现层（退出即丢，见 `scriptBoardClearMapFx`）。
 */
function scriptBoardApplyMapFx(kind, board) {
  scriptBoardClearMapFx();
  const nodes = (board && board.nodes) || [];
  const cur = nodes.find((node) => node && node.current) || null;
  if (!cur) return null;
  const column = Number(cur.col) + 1;
  const targets = nodes.filter((node) => node && Number(node.col) === column
    && node.status !== "completed" && node.status !== "closed");
  const opened = targets.filter((node) => node.available);
  SCRIPT_BOARD_MAP_FX = {
    kind: kind === "fog" ? "fog" : "guide",
    from: String(cur.id),
    targets: targets.map((node) => String(node.id)),
    opened: opened.map((node) => String(node.id)),
    board,
    /* 换局 / 换大节就作废的那两个读数（见 `scriptBoardMapFxSync`）。 */
    runId: String((board && board.run_id) || ""),
    layerId: String((board && board.layer && board.layer.id) || ""),
    played: false,
    stripped: false,
  };
  return SCRIPT_BOARD_MAP_FX;
}

/** 收掉「一时一地」的表现层：雾团 / 雾印 / 说明签。
 *
 *  进下一个节点**不收路径**（金色覆盖路与 `.covered` / `.fogged` 两个边类留着），只把雾散掉：
 *  用户 2026-12-03「被关闭的、新开辟的都要保留显示」。
 */
function scriptBoardMapFxStrip() {
  const paper = $("script-paper");
  if (!paper || typeof paper.querySelector !== "function") return null;
  for (const selector of [".fog-layer", ".fog-seal", ".fx-label"]) {
    const el = paper.querySelector(selector);
    if (el && el.parentNode) el.parentNode.removeChild(el);
  }
  return null;
}

/** 原型 `clearMapFx()`：整份特效丢掉（连同纸上的雾层 / 雾印 / 说明签）。
 *
 *  原型还要把 `saved` 里的 `node.state` 还原回去；本仓没有副本可还原（见
 *  `scriptBoardApplyMapFx` 的数据接入），故只收表现层。重画由这一拍的
 *  `scriptBoardRender` 统一做——这里不自己再画一遍。
 */
function scriptBoardClearMapFx() {
  if (!SCRIPT_BOARD_MAP_FX) return null;
  SCRIPT_BOARD_MAP_FX = null;
  scriptBoardMapFxStrip();
  return null;
}

/** 这一拍该挂哪一份特效（**画图之前**调）。生命周期（用户 2026-12-03 的两条口径）：
 *
 *  - 事件选项刚写了 `open_reach` ⇒ 建一份（原型 `applyMapFx`）；
 *  - **进下一个节点之后仍留在图上**：只把雾层 / 说明签收掉（`scriptBoardMapFxStrip`），
 *    路径标记（金色覆盖路、`.covered` / `.fogged`）继续画——「新开辟的、被雾封住的都要留着」；
 *  - **换局 / 换大节**（`run_id` / `layer.id` 变了）或没有棋盘体 ⇒ 整份作废。
 *
 *  特效只在「刚选了那条 open_reach 选项」这一拍出现：`script-loadout.js:scriptFaceChooseEvent`
 *  把 scope 记进 `state.script.reachHint`。棋盘体自己回显了覆盖的结果（`available` 就是
 *  「覆盖取代边」之后的可走集），所以这里只需要知道**哪一种**特效，不需要再算一次可达。
 */
function scriptBoardMapFxSync(board) {
  if (!board) return scriptBoardClearMapFx();
  const runId = String(board.run_id || "");
  const layerId = String((board.layer || {}).id || "");
  let fx = SCRIPT_BOARD_MAP_FX;
  if (fx && (fx.runId !== runId || fx.layerId !== layerId)) {
    scriptBoardClearMapFx();
    fx = null;
  }
  const hint = state.script && state.script.reachHint;
  if (hint && !board.pending && !board.board_error) {
    /* 提示记的是「在哪一格选了那条选项」（`pending.node_id` 的层内尾段）：与这一份棋盘体的
       当前节点对不上 ⇒ 不是这一步的特效（放弃重开 / 换大节之后残留的旧提示），宁可没有。 */
    const from = String(hint.from || "").split("/").pop();
    const cur = ((board.nodes || []).find((node) => node && node.current)) || null;
    const kind = hint.scope === "random_one" ? "fog" : "guide";
    if (!from || (cur && String(cur.id) === from)) {
      /* 同一格同一种 ⇒ 原地保留（重画不重播）；换了格或换了种类 ⇒ 重挂一份。 */
      if (fx && fx.from === from && fx.kind === kind) return fx;
      return scriptBoardApplyMapFx(kind, board);
    }
    return scriptBoardClearMapFx();
  }
  if (fx && !fx.stripped) {
    scriptBoardMapFxStrip();
    fx.stripped = true;
  }
  return fx;
}

/** 特效说明签（原型 `addFxLabel` 2652–2661）：当前节点上方 62dsu 落一枚一句话的纸签。 */
function scriptBoardFxLabel(kind, box, dsu) {
  const paper = $("script-paper");
  if (!paper || !box) return null;
  const el = document.createElement("div");
  el.className = `fx-label ${kind}`;
  el.textContent = kind === "guide" ? "仙人指路 · 下一列全开" : "大雾迷途 · 只剩一格";
  el.style.left = `${Math.round(box.cellX)}px`;
  el.style.top = `${Math.round(box.cellY - 62 * dsu)}px`;
  paper.appendChild(el);
  return el;
}

/** 大雾（原型 `addFogBlobs` 2607–2648）：纸心先铺一大团 `.fog-wash`，再沿每条边两团
 *  `.fog-blob`（`200 + i*140` / `+120`），落点一团更淡的，最后纸角一枚「雾」印。
 *
 *  几何逐字照抄；**唯一的换算是单位**：原型写的是设计 px（1600 宽画布，外层按 `--dsu` 缩放），
 *  本仓的坐标是**真 CSS px**，故每个长度都要 × `dsu`（与 CSS 里 `calc(N * var(--dsu))` 同一口径）。
 */
function scriptBoardFogBlobs(from, targets, opened, geom, dsu) {
  const paper = $("script-paper");
  if (!paper || !from) return null;
  const unit = Number(dsu) > 0 ? Number(dsu) : 1;
  const layer = document.createElement("div");
  layer.className = "fog-layer";
  layer.setAttribute("aria-hidden", "true");
  paper.appendChild(layer);
  /* 中心展开：从纸面正中向外铺一大团，哪怕这一步在最下面也挡得住上方； */
  const wash = document.createElement("div");
  wash.className = "fog-wash";
  layer.appendChild(wash);
  const addBlob = (x, y, size, delay) => {
    const blob = document.createElement("div");
    blob.className = "fog-blob";
    const width = size * unit;
    blob.style.width = `${width}px`;
    blob.style.height = `${Math.round(size * 0.78) * unit}px`;
    blob.style.left = `${x - width / 2}px`;
    blob.style.top = `${y - size * 0.39 * unit}px`;
    blob.style.animationDelay = `${delay}ms, ${delay}ms`;
    layer.appendChild(blob);
    return blob;
  };
  (targets || []).forEach((id, index) => {
    const to = geom.get(String(id));
    if (!to) return;
    const delay = 200 + index * 140;
    addBlob(from.cellX + (to.cellX - from.cellX) * 0.42, from.cellY + (to.cellY - from.cellY) * 0.42, 150, delay);
    addBlob(from.cellX + (to.cellX - from.cellX) * 0.74, from.cellY + (to.cellY - from.cellY) * 0.74, 180, delay + 120);
  });
  const openedPos = (opened || []).length ? geom.get(String(opened[0])) : from;
  if (openedPos) {
    const clear = document.createElement("div");
    clear.className = "fog-blob";
    clear.style.width = `${150 * unit}px`;
    clear.style.height = `${110 * unit}px`;
    clear.style.left = `${openedPos.cellX - 75 * unit}px`;
    clear.style.top = `${openedPos.cellY - 55 * unit}px`;
    clear.style.animationDelay = "700ms, 700ms";
    clear.style.opacity = "0.35";
    layer.appendChild(clear);
  }
  const seal = document.createElement("div");
  seal.className = "fog-seal";
  seal.textContent = "雾";
  paper.appendChild(seal);
  return layer;
}

/** 把纸挪到特效看得见的地方（2026-12-03 实机：13 列的大节里，当前格常被拖出视口，
 *  而 `scriptPaperCenterPan` 每一拍又把纸拉回正中——雾与金线就在屏幕外播完了，
 *  用户看到的是「没有雾气特效」）。
 *
 *  落点 = 当前格与这次打开的那几格的**平均 x**，摆到舞台正中，再交给
 *  `scriptPaperApplyPan`（自己会夹在纸的平移范围内）。
 */
function scriptBoardPanToFx(geom, fx) {
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  const paper = $("script-paper");
  if (!stage || !scroll || !paper || !geom || !fx) return null;
  const xs = [];
  for (const id of fx.opened || []) {
    const box = geom.get(String(id));
    if (box) xs.push(box.cellX);
  }
  const from = geom.get(fx.from);
  if (from) xs.push(from.cellX);
  if (!xs.length) return null;
  const target = xs.reduce((sum, x) => sum + x, 0) / xs.length;
  /* 落点公式只有一份（`scriptPaperPanToCell`）：与进棋盘的镜头同一条；量不到几何就不挪。 */
  const pan = scriptPaperPanToCell(target);
  return pan === null ? null : scriptPaperApplyPan(pan);
}

/** 画完之后播一遍特效（原型 `applyMapFx` 的后半段）：逐格迸光 → 说明签 →（雾）雾团 + 「雾」印。
 *
 *  次序与时长照抄：`opened` 每一格 `380 + i*110` ms 迸光（大雾也迸），说明签当场落，
 *  雾团按 `addFogBlobs` 自己的 delay 漫上来，最后落笔声（原型 `Sfx.brush()`）。
 *  播之前先把纸挪过去（`scriptBoardPanToFx`），否则窄视口里整段动画在屏幕外。
 */
function scriptBoardMapFxPlay(layout) {
  const fx = SCRIPT_BOARD_MAP_FX;
  if (!fx || fx.played) return null;
  fx.played = true;
  const dsu = Math.max(0.5, Number(layout && layout.dsu) || 1);
  const geom = new Map(((layout && layout.nodes) || []).map((box) => [String(box.id), box]));
  scriptBoardPanToFx(geom, fx);
  (fx.opened || []).forEach((id, index) => {
    window.setTimeout(() => scriptBoardNodeBurst(id), 380 + index * 110);
  });
  const cur = geom.get(fx.from);
  if (cur) scriptBoardFxLabel(fx.kind, cur, dsu);
  if (fx.kind === "fog") scriptBoardFogBlobs(cur, fx.targets, fx.opened, geom, dsu);
  if (typeof SgsEnsoSfx !== "undefined" && SgsEnsoSfx && typeof SgsEnsoSfx.brush === "function") {
    SgsEnsoSfx.brush();
  }
  return fx;
}

/** 点不动时的那句话（原型 `nodeHint` 的四个状态四句话）。 */
function scriptBoardNodeHintText(node) {
  const key = scriptGraphNodeState(node, "board").key;
  if (key === "current") return "这里就是当前所在";
  if (key === "completed") return "这个节点已经走过了";
  if (key === "closed") return "此路已封（上一战失利）";
  return "这条路还没连通，先走金圈节点";
}

/** 棋盘错误（死路 / 400 的**服务端原话**）：纸面 toast 说到 + 一行只做无障碍播报。
 *
 * `board_error` 是服务端 `available_next` 抛错时下发的 `{rule_id, loc, reason}`——
 * 前端只显示，不解释、不重算。`null` ⇒ 收起并清空播报行。
 */
function scriptBoardShowError(error) {
  const node = $("script-board-error");
  const reason = error && error.reason
    ? String(error.reason)
    : (error && error.error ? String(error.error) : "");
  if (node) {
    node.hidden = !reason;
    node.textContent = reason;
    if (reason && error && error.rule_id) node.setAttribute("data-rule-id", String(error.rule_id));
    else node.removeAttribute("data-rule-id");
  }
  if (reason) scriptBoardToast(reason, "#a3311f");
  return reason || null;
}

/** 当前棋盘体里的节点（按 id）。 */
function scriptBoardNode(nodeId) {
  const board = state.script.board;
  const nodes = (board && board.nodes) || [];
  return nodes.find((node) => node.id === nodeId) || null;
}

/** 节点的房间名（标题 / 回执用）。 */
function scriptBoardNodeName(node) {
  const room = (node && node.room) || {};
  return String(room.name || (node && node.id) || "");
}

/** 节点的**进度键**：服务端 `sgs.script.progress_key` 的 `"<layer_id>/<node_id>"`。
 *
 *  棋盘体只下发了 `layer.id` 与节点自己的 `id`，拼回来就是 `pending.node_id` 的同一串
 *  （`script_runs.py:_board` 用的也是这个函数）。前端不猜层名，缺 `layer.id` 时退回裸 id。
 */
function scriptBoardNodeKey(node) {
  const layer = (state.script && state.script.board && state.script.board.layer) || {};
  const layerId = String(layer.id || "");
  const nodeId = String((node && node.id) || "");
  if (!nodeId) return "";
  return layerId ? `${layerId}/${nodeId}` : nodeId;
}

/** 这一格是不是**当前待结算的那一格**（票 03 B 的唯一放行判据：进度键相等）。 */
function scriptBoardIsPendingNode(node) {
  const board = state.script && state.script.board;
  const pending = (board && board.pending) || null;
  if (!pending || !node) return false;
  const key = scriptBoardNodeKey(node);
  return Boolean(key) && String(pending.node_id || "") === key;
}

/** 已进入的节点：`pending.node_id` 是 `<layer_id>/<node_id>`，尾段才是层内 id。 */
function scriptBoardPendingSpec(nodeId) {
  const board = state.script.board;
  const pending = (board && board.pending) || null;
  if (!pending) return null;
  const tail = String(pending.node_id || "").split("/").pop();
  return tail === nodeId ? pending.spec || null : null;
}

/** 画一整屏棋盘（头部 / 错误行 / 提示 / 节点图）。
 *
 * 判据全在 `state.script.board`：`script` / `layer` / `nodes` / `edges` / `pending` /
 * `board_error` 都是服务端字段；`state.script.board` 为空时把图收干净（不画上一次的底稿）。
 *
 * **自伸缩**（票 05 / spec A7）：stage 的高度 = 棋盘体自己的行数 × 格高 + 上下内边距——
 * 行数取 `scriptGraphLayout` 已经算出的那个（`drawn.layout.rows`），**不是**视口比例 /
 * 16:9。层数多到装不下时由 `.board-stage-scroll` 自己滚（登记在 tests 的滚动区表里）。
 */
/** 纸首（原型 `.paper-head`）：剧本名 + 大节 / 进度。「已过 N 节点 · 还剩 M」都数棋盘体。
 *
 *  纸尾的第二行也在这里写（原型 `.map-hint` 的「5 行 × 8 列，不用滚动」）：行列数读
 *  服务端的 `layer.rows / layer.cols`，本层几行几列就印几行几列，不写死。
 */
function scriptBoardRenderHead(board) {
  const script = (board && board.script) || {};
  const layer = (board && board.layer) || {};
  const nodes = (board && board.nodes) || [];
  const passed = nodes.filter((node) => node && node.status === "completed").length;
  const scriptBox = $("script-paper-script");
  if (scriptBox) scriptBox.textContent = String(script.name || "");
  const layerBox = $("script-paper-layer");
  if (layerBox) layerBox.textContent = String(layer.name || "");
  const grid = $("script-paper-foot-grid");
  if (grid) {
    grid.textContent = `${Math.max(1, Number(layer.rows) || 1)} 行`
      + ` × ${Math.max(1, Number(layer.cols) || 1)} 列，不用滚动`;
  }
  const progress = $("script-paper-progress");
  if (progress) {
    progress.textContent = `第 ${Number(layer.index || 0) + 1}/${Number(layer.count || 1)} 大节`
      + ` · 已过 ${passed} 节点 · 还剩 ${Math.max(0, nodes.length - passed)}`;
  }
  return progress;
}

/** 画一整屏手卷地图（纸首 / 纸宽 / 纸内几何 / 节点图 / 图例）。
 *
 * 几何单位是 **dsu**（= 画布宽 / 1600，与 CSS 的 `--dsu` 同一个数）：图标 36dsu、
 * 命中盒 52dsu、纸内边缘 7.2% + 34dsu、上 82dsu、下 92dsu——照原型 `layoutMap` 抄，
 * 不在这里发明第二套。行数多到一屏装不下时节点仍落在纸内（格高按纸高 / 行数缩）。
 */
function scriptBoardRender() {
  const board = state.script.board;
  const graph = $("script-board-graph");
  const stage = $("script-board-stage");
  const scroll = $("script-board-scroll");
  const paper = $("script-paper");
  const card = $("script-node-card");
  if (card) card.hidden = true;
  // M8 票 09 / spec §1：图例常驻（没有棋盘体时也画：它是这一页的读法，不是某一份棋盘体的）。
  scriptBoardRenderLegend();
  /* 地图特效（仙人指路 / 大雾迷途）：在**画之前**定下这一拍挂哪一份（没有就摘干净）。 */
  scriptBoardMapFxSync(board);
  if (!board || !graph) {
    if (graph) graph.innerHTML = "";
    scriptBoardShowError(null);
    scriptBoardHint("");
    return null;
  }
  const script = board.script || {};
  const layer = board.layer || {};
  const cols = Math.max(1, Number(layer.cols) || 1);
  const stageW = Number(stage && stage.clientWidth) || 0;
  if (scroll) {
    /* 一屏 8 列（spec I01）；列数多于 8 时按比例加宽纸，仍靠纸内拖拽看后面的列。 */
    const pct = cols > SCRIPT_COMPACT_COLS
      ? Math.round((cols / SCRIPT_COMPACT_COLS) * 114)
      : 114;
    scroll.style.width = `${pct}%`;
    scroll.style.left = `${Math.round((100 - pct) / 2)}%`;
  }
  const paperW = Math.max(
    320,
    Math.round(Number(paper && paper.clientWidth) || stageW || scriptGraphWidth(graph)),
  );
  const paperH = Math.max(
    240,
    Math.round(Number(paper && paper.clientHeight) || Number(stage && stage.clientHeight) || 640),
  );
  const canvas = $("view-script-board");
  const canvasW = Number(canvas && canvas.clientWidth) || Number(window && window.innerWidth) || 1600;
  const dsu = Math.max(0.5, Math.min(3, canvasW / 1600));

  const scriptLine = $("script-board-script");
  if (scriptLine) {
    scriptLine.textContent = script.name
      ? `《${script.name}》${script.version ? ` v${script.version}` : ""}`
      : "";
  }
  scriptBoardRenderHead(board);
  scriptBoardShowError(board.board_error || null);
  const pendingNode = board.pending ? scriptBoardNode(
    String(board.pending.node_id || "").split("/").pop(),
  ) : null;
  if (board.board_error) {
    scriptBoardHint("这条路线走不下去了（服务端给的原因已经提示过）。");
  } else if (pendingNode) {
    scriptBoardHint(`当前节点：${scriptBoardNodeName(pendingNode)}（进入后还没结算）。`);
  } else {
    scriptBoardHint("");
  }
  const drawn = scriptGraphRender(graph, {
    mode: "board",
    compact: true,
    layer,
    dsu,
    height: paperH,
    nodes: board.nodes || [],
    edges: board.edges || [],
    width: paperW,
    /* 地图特效那一份（`null` = 没有）：连线让位（`.covered` / `.fogged`）与金色覆盖路径
       （`.edge.override`）都从它来——原型 `proto.js:renderEdges` 846–872。 */
    mapFx: SCRIPT_BOARD_MAP_FX,
    onNodeHover: scriptBoardHover,
    onNodeLeave: scriptBoardUnhover,
    onNodeClick: scriptBoardEnterNode,
  });
  if (drawn) {
    if (stage) stage.setAttribute("data-graph-compact", "1");
    /* 纸首 / 纸尾的左右内缩与纸的撕边都读布局那一份读数（原型 `layoutMap` 也是这么做的：
       先算 `edge`，再 `paper.style.setProperty("--edge", …)` 与 `clipPath = decklePath(…)`）。 */
    if (paper) {
      if (typeof paper.style.setProperty === "function") {
        paper.style.setProperty("--edge", `${Math.round(drawn.layout.left)}px`);
      }
      const deckle = scriptPaperDeckle();
      if (deckle) paper.style.clipPath = deckle;
    }
    scriptPaperCenterPan(board.run_id);
    wireScriptBoardPan();
    /* 特效的动效（迸光 / 说明签 / 雾团）：只在这一拍第一次挂上时播（原型 `applyMapFx` 的尾段）。 */
    scriptBoardMapFxPlay(drawn.layout);
  }
  return drawn;
}

/** 进棋盘：收下一份棋盘体（建局 / 继续 / 进入节点 / 刷新 / 结算的共同出口）并画出来。
 *
 * 只认带 `nodes` 的棋盘体；`run_id` / `revision` 一并对齐到本地态（`state.script`）。
 */
function scriptBoardShow(body) {
  const previous = state.script.board;
  if (body && Array.isArray(body.nodes)) {
    state.script.board = body;
    if (body.run_id) state.script.runId = body.run_id;
    if (Number.isInteger(body.revision)) state.script.revision = body.revision;
  }
  if (!state.script.board) return null;
  // 票 06：换局 / 换面 ⇒ 技能浮层先收（旧宿主马上要被重铺，别挂着一层过期的浮层）。
  if (typeof skillTipHide === "function") skillTipHide();
  /* 票 03 D：「进棋盘」= 棋盘页由**藏**到显（从开局页 / 牌桌 / 编辑器回来）。页内重画
     （结算回来、刷新、换节点）不算"进棋盘"，镜头归位只在进棋盘那一拍判。 */
  const view = $("view-script-board");
  const entering = Boolean(view && view.hidden);
  /* 「退出节点」= 上一拍还在节点里、这一拍已经回到地图（结算 / 放弃之后）。 */
  const hadPending = Boolean(previous && previous.pending);
  /* 地图特效（仙人指路 / 大雾）自己也要挪纸（`scriptBoardPanToFx`）：两者抢同一个
     `transform`，特效优先——那一拍不归位（用户 2026-12-03 的主诉是"特效在屏幕外播完"）。 */
  const fxPending = Boolean(SCRIPT_BOARD_MAP_FX && SCRIPT_BOARD_MAP_FX.played !== true);
  show("view-script-board");
  const drawn = scriptBoardRender();
  /* 票 03 D：镜头排在画完之后——它要的是 `scriptGraphRender` 量出来的节点纸内中心坐标。
     与墨圈并行、不阻操作：墨圈画布挂在纸面坐标系里，两者都是"纸在动"，不会互相打断。 */
  if (drawn && !fxPending) {
    scriptBoardCameraSync(drawn.layout, state.script.board, { entering, hadPending });
  }
  // 票 22：整备面 / 当前节点的面读同一份棋盘体（`script-loadout.js`；调用时解析）。
  if (typeof scriptLoadoutSync === "function") scriptLoadoutSync();
  // 剧本商店票 02：摊位收起着（刷新 / 续档）时把「行商」木牌摆回来，展开的那一路则收掉它。
  if (typeof scriptShopFloatSync === "function") scriptShopFloatSync();
  return state.script.board;
}

/** 没有棋盘体时把视图收干净（存档被删 / 放弃之后由开局页那边调；有棋盘体时不动）。 */
function scriptBoardSync() {
  if (state.script.board) return null;
  scriptBoardClearMapFx();
  const graph = $("script-board-graph");
  if (graph) graph.innerHTML = "";
  const card = $("script-node-card");
  if (card) card.hidden = true;
  scriptBoardShowError(null);
  scriptBoardHint("");
  if (typeof scriptLoadoutSync === "function") scriptLoadoutSync();
  return null;
}

/* 大雾迷途的表现层提示（`random_one`）与仙人指路（`all`）共用同一套特效：
 * `scriptBoardMapFxSync` / `scriptBoardApplyMapFx` 在 `scriptBoardRender` 里接一次就够了，
 * 旧的自造版本（`scriptBoardReachFog` + `.script-fog-*`）已整段换成原型那套 `.fog-*`。 */

/** 刷新棋盘：重新读一次 `GET /api/script-runs/<run_id>`（只读；结算归票 22 的调用方）。 */
async function scriptBoardRefresh() {
  const board = state.script.board;
  const runId = (board && board.run_id) || state.script.runId;
  if (!runId || state.script.busy) return null;
  state.script.busy = true;
  let body = null;
  let failure = null;
  try {
    body = await api(`/api/script-runs/${encodeURIComponent(runId)}`);
  } catch (error) {
    failure = error.body && error.body.reason ? error.body : { reason: error.message };
  } finally {
    state.script.busy = false;
  }
  if (body) {
    /* 刷新 = 重新问一次服务端：这一屏上的「刚写了 open_reach」不再成立（原型没有刷新键，
       它的 `mapFx` 只活在点特效的那一屏）。棋盘体自己回显覆盖的结果（`available` 就是
       「覆盖取代边」之后的可走集），故特效收掉、可走集照画。 */
    state.script.reachHint = null;
    scriptBoardShow(body);
  } else if (failure) {
    scriptBoardShowError(failure);
  }
  return body;
}

/** 进入节点：`POST /api/script-runs/<run_id>/nodes/<node_id>`（**服务端**判可到达 / 起战斗会话）。
 *
 * 前端不预判可到达（`available` 只用来上色）：点哪个节点就发哪条请求，400 的原话落到
 * 错误行上。战斗房回来的棋盘体带 `session_id`——战场面归票 23，本视图先把棋盘体收下并
 * 说清楚"这一场在牌桌上打"。
 */
let SCRIPT_BOARD_ENTERING = false;

/** 进节点的**表现**包装（2026-12-02 UI 专项）：墨圈 760ms → 渐黑 400 → 等网络 →
 *  黑场保持 140 → 淡回 420。垫片没有布局（rect 全零）⇒ 直接走网络那一步，不等待动画。 */
async function scriptBoardEnterNode(node) {
  if (SCRIPT_BOARD_ENTERING) return null;
  if (!node) return null;
  /* 点不动的节点（已过 / 在此 / 封路 / 未连通）= 摇晃 + 一句话（原型 `nodeHint`）：
     **不**发请求、**不**放墨圈、**不**渐黑（旧版对任何节点都播 760ms 墨圈 + 黑屏）。
     **唯一的放行**（票 03 B）：当前**待结算**的那一格——「重开这一场」要从这里进去，服务端
     本来就不重抽（`script_runs.py` 的 enter 对同一节点复用 `spec`），故判据是
     `pending.node_id === 进度键(node)`，与可到达集无关。 */
  if (!node.available && !scriptBoardIsPendingNode(node)) {
    const text = scriptBoardNodeHintText(node);
    scriptBoardNodeShake(node);
    scriptBoardHint(text);
    scriptBoardToast(text, node.status === "closed" ? "#a3311f" : "#8a6a2f");
    if (typeof SgsEnsoSfx !== "undefined" && SgsEnsoSfx && typeof SgsEnsoSfx.denied === "function") {
      SgsEnsoSfx.denied();
    }
    return null;
  }
  const stage = $("script-board-stage");
  const rect = stage && typeof stage.getBoundingClientRect === "function"
    ? stage.getBoundingClientRect()
    : null;
  if (!rect || !rect.width || typeof SgsEnso === "undefined" || !SgsEnso) {
    return scriptBoardEnterNodeNow(node);
  }
  SCRIPT_BOARD_ENTERING = true;
  try {
    const ensoMs = scriptBoardAnim("script_map_enso_ms", 760);
    const fadeMs = scriptBoardAnim("script_map_fade_ms", 400);
    const holdMs = scriptBoardAnim("script_map_hold_ms", 140);
    if (typeof SgsEnsoSfx !== "undefined" && SgsEnsoSfx) SgsEnsoSfx.brush();
    /* 次序（用户 2026-12-02 裁定）：墨圈画完 → 渐黑 → 换面（战斗 / 节点面）。
       网络那一拍放在黑场里，**不**在墨圈画到一半时切页（旧版就是那样：墨圈未完、战斗已进）。 */
    await scriptBoardPlayEnso(node, ensoMs);
    if (typeof SgsEnsoSfx !== "undefined" && SgsEnsoSfx) SgsEnsoSfx.seal();
    await scriptBoardTransition(1, fadeMs);
    const body = await scriptBoardEnterNodeFetch(node);
    if (!body) {
      await scriptBoardTransition(0, 420);
      return null;
    }
    await scriptBoardEnterNodeApply(node, body);
    await scriptBoardSleep(holdMs);
    await scriptBoardTransition(0, 420);
    return body;
  } finally {
    SCRIPT_BOARD_ENTERING = false;
  }
}

/** 动画时长：`animTiming` 读 `anim.ini`（缺省回退同值——本文件不给兜底，见 `anim.js`）。 */
function scriptBoardAnim(key, fallback) {
  const value = typeof animTiming === "function" ? Number(animTiming(key)) : NaN;
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function scriptBoardSleep(ms) {
  return new Promise((resolve) => { window.setTimeout(resolve, Math.max(0, ms)); });
}

/** 全视口黑场：**fixed**（战斗房会切到牌桌，棋盘内的 veil 会跟着视图一起消失）。 */
function scriptBoardTransitionElement() {
  let el = document.getElementById("script-transition");
  if (!el) {
    el = document.createElement("div");
    el.id = "script-transition";
    el.className = "script-transition";
    el.setAttribute("aria-hidden", "true");
    el.style.opacity = "0";
    el.style.pointerEvents = "none";
    document.body.appendChild(el);
  }
  return el;
}

function scriptBoardTransition(target, ms) {
  const el = scriptBoardTransitionElement();
  el.style.transition = `opacity ${ms}ms linear`;
  el.style.opacity = target ? "1" : "0";
  el.style.pointerEvents = target ? "auto" : "none";
  return scriptBoardSleep(ms + 20);
}

/** 首次进棋盘的**渐入**（票 03 D，用户 2026-12-09）：整屏**由黑转亮**，再接一段纯静止。
 *
 *  用的是**既有**那层全视口黑场 `#script-transition`（进节点的渐黑也用它，见
 *  `scriptBoardTransition`）——不新增第二层遮罩。与镜头的 `holdMs` **同起点**：
 *  `fadeInMs`（2s）渐亮 + 剩下的 1s 静止 = 那 3s 空档（首次进入时镜头原地不动）。
 *
 *  两条硬约束：① 同一任务里先置黑——玩家看到的第一帧就是黑的，不会先闪一下地图；
 *  ② 全程 `pointer-events: none`——渐入只是"看得见的过渡"，不阻任何操作。
 */
function scriptBoardFadeIn(ms) {
  const el = scriptBoardTransitionElement();
  const duration = Math.max(0, Number(ms) || 0);
  el.style.transition = "none";
  el.style.opacity = "1";
  el.style.pointerEvents = "none";
  const brighten = () => {
    el.style.transition = `opacity ${duration}ms linear`;
    el.style.opacity = "0";
    el.style.pointerEvents = "none";
  };
  const raf = typeof window !== "undefined" && typeof window.requestAnimationFrame === "function"
    ? window.requestAnimationFrame.bind(window)
    : null;
  if (!raf) {
    // 没有 rAF 的环境（非浏览器 / 垫片缺件）：直接亮起，不留一层黑。
    brighten();
    return null;
  }
  /* 两帧：先把"黑"那一帧提交出去，再从 1 淡到 0（同一帧里改两次会直接跳到 0，看不到渐亮）。 */
  raf(() => raf(brighten));
  return null;
}

/** 在节点图标外画一圈墨（84dsu）；找不到节点元素就立即返回。
 *
 *  **画布挂在纸面**（票 03 A / 用户 2026-12-09）：坐标是**纸内坐标**，量一次就够——760ms
 *  演出里拖纸 / 居中 / 进棋盘的镜头补间都只是纸的 `transform`，墨圈与节点同一个坐标系，
 *  自然跟手。挂在舞台上（量 `stage.getBoundingClientRect()`）的老写法在演出期间一拖就错位，
 *  而"每次平移通知重算"又会在补间里读到半帧的布局。
 */
function scriptBoardPlayEnso(node, duration) {
  const stage = $("script-board-stage");
  const paper = $("script-paper");
  if (!stage || !paper || !node) return Promise.resolve(null);
  const graph = $("script-board-graph");
  const button = graph && typeof graph.querySelector === "function"
    ? graph.querySelector(`[data-node-id="${String(node.id)}"] .script-node-button`)
    : null;
  if (!button) return Promise.resolve(null);
  const paperRect = paper.getBoundingClientRect();
  const rect = button.getBoundingClientRect();
  if (!rect.width || !paperRect.width) return Promise.resolve(null);
  const x = rect.left - paperRect.left + rect.width / 2;
  const y = rect.top - paperRect.top + rect.height / 2;
  /* 参数照原型 `enterNode`：size 84、label「入」、`seed = hashStr(node.id)`（FNV-1a 的
     uint32 **原值**，不取模——取模会让笔触与原型不同）。另外落一枚「入 + 节点名」的纸签
     （原型 `.map-enter-label`：`<span>入</span><b>名字</b>`，位置由 CSS 给 50% / 45%），
     节点自己播一下 `nodePunch`。 */
  const seed = scriptGraphHash(node.id);
  const cell = graph.querySelector(`.script-node[data-node-id="${String(node.id)}"]`);
  if (cell) cell.classList.add("is-entering");
  const label = document.createElement("div");
  label.className = "map-enter-label";
  const seal = document.createElement("span");
  seal.textContent = "入";
  const name = document.createElement("b");
  name.textContent = scriptBoardNodeName(node);
  label.appendChild(seal);
  label.appendChild(name);
  stage.appendChild(label);
  const done = SgsEnso.play(paper, { x, y, size: 84, label: "入", duration, seed });
  /* 墨圈画完就把**烘好的那一圈烙在节点上**（照原型 `proto.js:enterNode` 1016–1023：先
     `Enso.bake(84, hash, {label:"入", opacity:.82})`，`await Enso.play` 之后把这张图挂成
     `.node-ring`）。不烙的话，画布一撤、渐黑那 400ms 里节点是光的——「墨字落下就不该消失」。 */
  const stamp = () => {
    if (!cell) return null;
    if (typeof cell.querySelector === "function" && cell.querySelector(".node-ring")) return null;
    const ring = document.createElement("span");
    ring.className = "node-ring";
    ring.setAttribute("aria-hidden", "true");
    const url = scriptNodeRingUrl(node.id, "入", 0.82);
    if (url) ring.style.backgroundImage = `url("${url}")`;
    cell.appendChild(ring);
    return ring;
  };
  const cleanup = () => {
    stamp();
    if (label.parentNode) label.parentNode.removeChild(label);
    if (cell) cell.classList.remove("is-entering");
  };
  if (done && typeof done.then === "function") return done.then(() => { cleanup(); return null; });
  cleanup();
  return done;
}

/** 进节点的**网络那一步**（一条 POST）。失败时把服务端原话落到 toast，返回 `null`。 */
async function scriptBoardEnterNodeFetch(node) {
  const board = state.script.board;
  if (!board || !node || !node.id || state.script.busy) return null;
  const runId = board.run_id || state.script.runId;
  if (!runId) return null;
  state.script.busy = true;
  scriptBoardShowError(null);
  scriptBoardHint(`正在进入「${scriptBoardNodeName(node)}」…`);
  let body = null;
  let failure = null;
  try {
    body = await post(
      `/api/script-runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(node.id)}`,
      { expected_revision: board.revision },
    );
  } catch (error) {
    failure = error.body && (error.body.reason || error.body.error)
      ? error.body
      : { reason: error.message };
  } finally {
    state.script.busy = false;
  }
  if (!body) {
    // 服务端原话 → 纸面 toast（原型的报错口径；红字行只留无障碍播报）。
    scriptBoardShowError(failure);
    scriptBoardHint(`没能进入「${scriptBoardNodeName(node)}」：服务端给的原因已经提示过。`);
    return null;
  }
  return body;
}

/** 收下棋盘体并进节点面（黑场之后才走这一步）。 */
async function scriptBoardEnterNodeApply(node, body) {
  if (!body) return null;
  state.script.reachHint = null;
  scriptBoardShow(body);
  scriptBoardHint(body.session_id
    ? `已进入「${scriptBoardNodeName(node)}」：这一场在牌桌上打，打完回棋盘结算。`
    : `已进入「${scriptBoardNodeName(node)}」：结算之后回到棋盘。`);
  // 票 22：进节点后节点内的三个面（事件 / 商店 / 问号揭晓）由整备面那份脚本接手。
  if (typeof scriptLoadoutAfterEnter === "function") scriptLoadoutAfterEnter(body);
  // 票 23：战斗房**直接换到牌桌**——`session_id` 就是既有身份局牌桌的会话（零新增 view）。
  // 放在收尾钩子之后：棋盘体与节点内的显示态先落定，再切页；打不开就留在棋盘上说明原因。
  if (body.session_id && typeof scriptBattleEnter === "function") {
    try {
      await scriptBattleEnter(body);
    } catch (error) {
      const failure = error.body && (error.body.reason || error.body.error)
        ? error.body
        : { reason: error.message };
      scriptBoardShowError(failure);
      scriptBoardHint("牌桌没能打开：原因已经提示过；回棋盘后可「重开这一场」。");
    }
  }
  return body;
}

/** 不带动画的进节点（垫片 / 没有布局时）：fetch + apply 两步合一。 */
async function scriptBoardEnterNodeNow(node) {
  const body = await scriptBoardEnterNodeFetch(node);
  if (!body) return null;
  return scriptBoardEnterNodeApply(node, body);
}

/* ------------------------------------------------------------ 悬浮卡 */

/** 悬停纸签的状态文案：**逐字照原型 `proto.js:showNodeCard` 887–898** 那张表。 */
const SCRIPT_GRAPH_CARD_STATE_TEXT = {
  done: "已走过 · 墨圈留在纸上",
  current: "当前所在",
  available: "可走 · 点击进入",
  closed: "封路 · 上一战失利",
  locked: "未连通",
};

/** 房型键：本仓的 Boss 是「`room.kind` + `is_boss`」，原型里是独立的一档 `boss`
 *  （`.nc-kind[data-kind="boss"]` 那一格配色认它）。认不出的房型退回 `unknown`。 */
function scriptBoardCardKind(room) {
  const kind = String((room && room.kind) || "unknown");
  if (room && room.is_boss) return "boss";
  return Object.prototype.hasOwnProperty.call(SCRIPT_GRAPH_KIND_LABELS, kind) ? kind : "unknown";
}

/** 房型标签：原型 `KIND[kind].label` 那一列（Boss = 「Boss 战」；其余与本仓图例同一张表）。 */
function scriptBoardCardKindLabel(kind) {
  if (kind === "boss") return "Boss 战";
  return SCRIPT_GRAPH_KIND_LABELS[kind] || SCRIPT_GRAPH_KIND_LABELS.unknown;
}

/** 悬停卡上的敌人列表（原型 `<li><span>名字</span><em>体力 N</em></li>` 那一行）：
 *  **已进入**的战斗读 `spec.enemy_templates`（真抽到的那些），没进入读房间候选模板。 */
function scriptBoardCardEnemies(node) {
  const room = (node && node.room) || {};
  if (!room.battle) return [];
  const pool = room.battle.templates || [];
  return scriptBoardEnemyTemplateIds(room.battle, scriptBoardPendingSpec(node.id))
    .map((templateId) => {
      const template = pool.find((item) => item.id === templateId)
        || { id: templateId, name: templateId };
      const hp = Number(template.hp_max);
      return {
        id: String(templateId),
        name: String(template.name || template.id || templateId),
        hp: Number.isFinite(hp) ? hp : "?",
      };
    });
}

/** 一份奖励的显示文案：铜钱 + 逐档 `k 选 1` 的次数（字段名 `pickK` 的 k = 候选张数）。 */
function scriptBoardRewardText(reward) {
  const value = reward || {};
  const bits = [];
  if (Number(value.coins)) bits.push(`铜钱 ${Number(value.coins)}`);
  for (const size of [1, 2, 3]) {
    const count = Number(value[`pick${size}`]) || 0;
    if (count) bits.push(`${size === 1 ? "单选" : `${size} 选 1`}×${count}`);
  }
  return bits.length ? bits.join(" · ") : "无";
}

/** 模板名（`battle.templates` 是按敌人座位收的；友方模板不在里面，故退模板 id）。 */
function scriptBoardTemplateName(battle, templateId) {
  const templates = (battle && battle.templates) || [];
  const found = templates.find((item) => item.id === templateId);
  return found && found.name ? String(found.name) : String(templateId || "（未知模板）");
}

/** 座位布局的一行文案：友 / 敌 + 模板名（友方没有名字可用时就写模板 id）。 */
function scriptBoardSeatText(side, templateId, extra) {
  const marks = [];
  if (extra && extra.protected) marks.push("受保护");
  if (extra && extra.boss) marks.push("Boss");
  return `${side === "ally" ? "友" : "敌"} · ${extra && extra.name
    ? extra.name
    : String(templateId || "（无模板）")}${marks.length ? `（${marks.join("、")}）` : ""}`;
}

/** 敌人信息的一行文案：模板名 / 档位 / 血量 / 初始技能 / 随机技能 / 奖励。
 *
 * "随机抽到的技能"只在**已进入**的战斗里存在（进入节点 = 抽完，票 04 纪律 2）：那一份在
 * `pending.spec.pve.grants` 里按座位给（座位 = 1 + 友方数 + 敌人序）。没进入时如实写
 * "进入时从随机池抽定"——前端不假装知道还没抽的东西。
 */
function scriptBoardEnemyText(template, drawn) {
  const skills = (template.initial_skills || []).join("、") || "无";
  const drawnText = drawn === null
    ? "进入时抽定（固定对手则无）"
    : (drawn.length ? drawn.join("、") : "无（固定对手）");
  return `${template.name || template.id} · 档位 ${template.band}`
    + ` · 血量 ${template.hp}/${template.hp_max}`
    + ` · 初始技能：${skills}`
    + ` · 随机技能：${drawnText}`
    + ` · 奖励：${scriptBoardRewardText(template.reward)}`;
}

/** 战斗房的相对座位（敌人序号 = `1 + 友方数 + i`），用来从 `grants` 找抽到的技能。
 *
 * 一座敌人的技能 = 模板 `initial_skills` **在前** + 随机抽到的**在后**（`_template_skills`
 * 的书写顺序），故"随机抽到的"= 该座 grants 去掉前 `len(initial_skills)` 条——不按 id 差集，
 * 于是池里那份恰好与初始技能同名时仍看得出它真被抽到过。
 */
function scriptBoardDrawnSkills(battle, spec, enemyIndex, template) {
  if (!spec || spec.kind !== "battle") return null;
  const seats = (spec.pve && spec.pve.seats) || [];
  const seat = 1 + ((battle && battle.allies) || []).length + enemyIndex;
  if (!seats[seat]) return null;
  const initial = ((template && template.initial_skills) || []).length;
  const grants = (spec.pve && spec.pve.grants) || [];
  return grants
    .filter((grant) => grant.seat === seat && grant.kind === "skill")
    .map((grant) => grant.id)
    .slice(initial);
}

/** 已进入的战斗里某个座位的合成武将名（`pending.spec.pve.seats[seat].name`）。 */
function scriptBoardSeatName(spec, seatIndex) {
  if (!spec || spec.kind !== "battle") return "";
  const seat = ((spec.pve && spec.pve.seats) || [])[seatIndex];
  return seat && seat.name ? String(seat.name) : "";
}

/** 敌人信息行要铺哪几个模板：**已进入**的战斗用 `enemy_templates`（真抽到的那些），
 *  没进入时用房间里的候选模板（按档抽 = 同档全体，固定 = 该场那几个）。 */
function scriptBoardEnemyTemplateIds(battle, spec) {
  const pool = battle.templates || [];
  if (spec && spec.kind === "battle" && (spec.enemy_templates || []).length) {
    return spec.enemy_templates.slice();
  }
  return pool.map((template) => template.id);
}

/** 战斗简报的**行文案**（一行 = 一条事实）：座位 / 敌人 / 胜负 / 副本全局技能 / 房间奖励。
 *
 *  用户 2026-12-03 裁定：悬停纸签照原型 `showNodeCard` 只留五行，整份简报搬到**战斗面**
 *  （`script-loadout.js:scriptFaceRenderBattle` 把它铺成 `.script-face-row`）。这里只拼文案、
 *  不碰 DOM：面与将来第二个消费者读同一份，别两处各写一遍。
 */
function scriptBoardBattleBrief(room, spec) {
  const battle = (room && room.battle) || null;
  if (!battle) return [];
  const rows = [];
  const seats = [];
  const allies = battle.allies || [];
  allies.forEach((seat, index) => {
    seats.push(scriptBoardSeatText("ally", seat.template, {
      protected: seat.protected,
      name: scriptBoardSeatName(spec, 1 + index)
        || scriptBoardTemplateName(battle, seat.template),
    }));
  });
  const enemySpec = battle.enemies || {};
  if (enemySpec.kind === "draw") {
    const count = enemySpec.count || [1, 1];
    seats.push(`敌 · 按档抽：${enemySpec.band}（${count[0]}~${count[1]} 名）`);
  } else {
    (enemySpec.seats || []).forEach((seat, index) => {
      seats.push(scriptBoardSeatText("enemy", seat.template, {
        boss: seat.boss,
        name: scriptBoardSeatName(spec, 1 + allies.length + index)
          || scriptBoardTemplateName(battle, seat.template),
      }));
    });
  }
  if (seats.length) rows.push(`座位：${seats.join(" / ")}`);
  const pool = battle.templates || [];
  scriptBoardEnemyTemplateIds(battle, spec).forEach((templateId, index) => {
    const template = pool.find((item) => item.id === templateId) || {
      id: templateId,
      name: templateId,
      band: "?",
      hp: "?",
      hp_max: "?",
      initial_skills: [],
      reward: {},
    };
    rows.push(scriptBoardEnemyText(
      template, scriptBoardDrawnSkills(battle, spec, index, template),
    ));
  });
  const condition = battle.victory || {};
  const labels = {
    rout: "全歼敌人",
    survive_rounds: `存活到第 ${condition.rounds} 轮之后`,
    rout_within_rounds: `${condition.rounds} 轮之内全歼`,
    slay_boss: "击败 Boss 座位",
  };
  rows.push(`胜利条件：${labels[condition.kind] || condition.kind || "未知"}`);
  const references = battle.global_skills || [];
  if (references.length) {
    rows.push(references
      .map((reference) => `副本全局技能：${reference.skill}`
        + (reference.scale ? "（本房覆盖了三档区间）" : "（按库内定义）"))
      .join("；"));
  }
  rows.push(`房间额外奖励：${scriptBoardRewardText(battle.extra_reward)}`
    + "（全队敌人模板的奖励另计）");
  return rows;
}

/** 铺一张悬停纸签：**照原型 `proto.js:showNodeCard` 887–920** 那五行。
 *
 *  ``.nc-kind + h3 + .nc-flavor + (.nc-enemies) + .nc-foot``（原型 `nodeCard.innerHTML` 那段）；
 *  敌人的体力 / 名字与「已抽出」的分支照原型走同一份数据。战斗简报不在这张卡上——
 *  原型卡装不下座位布局 / 胜负条件 / 副本全局技能 / 奖励（用户 2026-12-03 裁定：搬到战斗面）。
 */
function scriptBoardFillCard(node) {
  const card = $("script-node-card");
  if (!card || !node) return null;
  const room = (node && node.room) || {};
  card.innerHTML = "";
  const kind = scriptBoardCardKind(room);
  const kindLine = document.createElement("div");
  kindLine.className = "nc-kind";
  kindLine.setAttribute("data-kind", kind);
  kindLine.textContent = scriptBoardCardKindLabel(kind);
  card.appendChild(kindLine);
  const title = document.createElement("h3");
  title.textContent = scriptBoardNodeName(node);
  card.appendChild(title);
  const flavor = document.createElement("p");
  flavor.className = "nc-flavor";
  flavor.textContent = String(room.text || "");
  card.appendChild(flavor);
  const enemies = scriptBoardCardEnemies(node);
  if (enemies.length) {
    const list = document.createElement("ul");
    list.className = "nc-enemies";
    for (const enemy of enemies) {
      const item = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = enemy.name;
      const hp = document.createElement("em");
      hp.textContent = `体力 ${enemy.hp}`;
      item.appendChild(name);
      item.appendChild(hp);
      list.appendChild(item);
    }
    card.appendChild(list);
  }
  const protoState = SCRIPT_GRAPH_NODE_STATE_CLASS[
    scriptGraphNodeState(node, "board").key
  ] || "locked";
  const foot = document.createElement("div");
  foot.className = "nc-foot";
  foot.textContent = SCRIPT_GRAPH_CARD_STATE_TEXT[protoState] || "";
  card.appendChild(foot);
  return card;
}

/** 纸坐标里**看得见**的那一块：舞台裁出来的窗口 ∩ 纸本身；量不到就退回整张纸。
 *
 *  纸比棋盘区宽 14%（`.script-board-scroll { left: -7%; width: 114% }`），而且整块会被
 *  `transform: translateX(pan)` 拖走 ⇒ **「纸边」不等于「看得见的边」**。要在纸坐标里夹出
 *  看得见的那块，只能用两张 `getBoundingClientRect()` 的差：纸被平移多少，舞台左边就落在
 *  纸坐标的 `stageRect.left - paperRect.left` 处（垫片没有布局引擎 ⇒ 走整张纸那一档）。
 */
function scriptBoardCardViewport(layout) {
  const paperW = Number(layout && layout.width) || SCRIPT_GRAPH_DEFAULT_WIDTH;
  const paperH = Number(layout && layout.height) || 600;
  const whole = { left: 0, top: 0, right: paperW, bottom: paperH };
  const stage = $("script-board-stage");
  const paper = $("script-paper");
  if (!stage || !paper) return whole;
  if (!(Number(stage.clientWidth) > 0) || !(Number(paper.clientWidth) > 0)) return whole;
  if (typeof stage.getBoundingClientRect !== "function"
    || typeof paper.getBoundingClientRect !== "function") return whole;
  const stageRect = stage.getBoundingClientRect();
  const paperRect = paper.getBoundingClientRect();
  const left = Number(stageRect && stageRect.left);
  const top = Number(stageRect && stageRect.top);
  const wide = Number(stageRect && stageRect.width);
  const high = Number(stageRect && stageRect.height);
  const originX = Number(paperRect && paperRect.left);
  const originY = Number(paperRect && paperRect.top);
  if (![left, top, wide, high, originX, originY].every((value) => Number.isFinite(value))) {
    return whole;
  }
  if (wide <= 0 || high <= 0) return whole;
  return {
    left: Math.max(whole.left, left - originX),
    top: Math.max(whole.top, top - originY),
    right: Math.min(whole.right, left - originX + wide),
    bottom: Math.min(whole.bottom, top - originY + high),
  };
}

/** 悬停 / 聚焦一个节点：铺卡并把纸签贴到节点边上——**原型 `showNodeCard` 887–920 那一手**。
 *
 *  `left = pos.x + 30dsu`（右边放不下就翻到左边 `pos.x - 30dsu - cardW`）、
 *  `top = pos.y - cardH / 2`，卡宽 258dsu；`pos` = 节点**中心**（`box.iconX + iconW / 2`）。
 *
 *  **比原型多一道收边**（用户 2026-12-03 实机两轮：「没考虑到超出底边的翻转」→「右边下边都会出边」）：
 *  1. **先显形再量高**：原型就是 `hidden = false` 之后才读 `offsetHeight`；藏在 `[hidden]` 里量到的是
 *     0，纵向的翻转与夹紧会整段失效（第一版就栽在这里：底边照样出纸）。
 *  2. 夹的是**看得见的窗口**（`scriptBoardCardViewport`：舞台 ∩ 纸），不是纸边——纸比棋盘区宽 14%。
 *  3. 四条边都夹：先按原型的左右翻转与上下居中摆，**下沿出框就翻到节点上方**（翻上去确实在框内才翻），
 *     再整体夹进框里。框装不下这张卡时（窗口又矮又窄）退回"只夹窗口"那一档：不裁字、不缩字。
 */
function scriptBoardHover(node, box, layout) {
  const card = $("script-node-card");
  if (!card || !node || !box) return null;
  scriptBoardFillCard(node);
  /* 先显形：`[hidden]` 的卡 `offsetHeight` 是 0，量出来的高度就没有意义（见上）。 */
  card.hidden = false;
  const dsu = Math.max(0.5, Math.min(3, Number(layout && layout.dsu) || 1));
  const paperW = Number(layout && layout.width) || scriptGraphWidth($("script-board-graph"));
  const paperH = Number(layout && layout.height) || 600;
  const edge = Number(layout && layout.left) || 0;
  const centerX = (Number(box.iconX) || 0) + (Number(box.iconW) || 0) / 2;
  const centerY = (Number(box.iconY) || 0) + (Number(box.iconH) || 0) / 2;
  const gap = 30 * dsu;
  const cardW = 258 * dsu;
  const cardH = Number(card.offsetHeight) || 0;
  const pad = 6 * dsu;
  const view = scriptBoardCardViewport(layout);
  /* 硬框 = 看得见的窗口（舞台 ∩ 纸）；软框 = 在这之上再让开纸首 / 纸尾 / 纸边（原型那几条内缩）。 */
  const hardLeft = view.left + pad;
  const hardRight = view.right - pad;
  const hardTop = view.top + pad;
  const hardBottom = view.bottom - pad;
  const softLeft = Math.max(hardLeft, edge * 0.5);
  const softRight = Math.min(hardRight, paperW - edge * 0.5);
  const softTop = Math.max(hardTop, 70 * dsu);
  const softBottom = Math.min(hardBottom, paperH - 84 * dsu);
  const roomy = (softRight - softLeft) >= cardW && (softBottom - softTop) >= cardH;
  const frameLeft = roomy ? softLeft : hardLeft;
  const frameRight = roomy ? softRight : hardRight;
  const frameTop = roomy ? softTop : hardTop;
  const frameBottom = roomy ? softBottom : hardBottom;
  /* 夹紧：框比卡还小的时候贴住左上（无解的那一档，至少不会从右下露出去）。 */
  const clampX = (value) => (frameRight - cardW < frameLeft
    ? frameLeft
    : Math.min(frameRight - cardW, Math.max(frameLeft, value)));
  const clampY = (value) => (frameBottom - cardH < frameTop
    ? frameTop
    : Math.min(frameBottom - cardH, Math.max(frameTop, value)));
  /* 横向：先放节点右侧；右侧出框就翻到左侧；再夹进框。 */
  let left = centerX + gap;
  if (left + cardW > frameRight) left = centerX - gap - cardW;
  left = clampX(left);
  /* 纵向：先与节点齐平；**下沿出框就翻到节点上方**（翻上去也在框内才翻）；再夹进框。 */
  let top = centerY - cardH / 2;
  if (top + cardH > frameBottom) {
    const above = centerY - gap - cardH;
    if (above >= frameTop) top = above;
  }
  top = clampY(top);
  card.style.left = `${Math.round(left)}px`;
  card.style.top = `${Math.round(top)}px`;
  return card;
}

/** 收起悬浮卡。 */
function scriptBoardUnhover() {
  const card = $("script-node-card");
  if (card) card.hidden = true;
  return null;
}

/* ------------------------------------------------- 棋盘页的两扇内容窗（票 05） */

/** 两块内容节点的引用（首次按 id 抓一次；之后即使被搬进窗里也还认得）。 */
let SCRIPT_BOARD_WINDOW_NODES = null;

/** 窗没开时这两块住在哪：`#board-window-stash`（仍在所有 `<main>` 之外）。 */
function scriptBoardWindowNodes() {
  if (!SCRIPT_BOARD_WINDOW_NODES) SCRIPT_BOARD_WINDOW_NODES = {};
  const ids = { "script-face": "script-face", loadout: "script-loadout" };
  for (const kind of Object.keys(ids)) {
    if (!SCRIPT_BOARD_WINDOW_NODES[kind]) SCRIPT_BOARD_WINDOW_NODES[kind] = $(ids[kind]);
  }
  return SCRIPT_BOARD_WINDOW_NODES;
}

/** 窗里现在是哪一块（`data-dialog` 是唯一真源；不是棋盘自己的窗 ⇒ `null`）。 */
function scriptBoardWindowKind() {
  const dialog = $("script-confirm");
  if (!dialog) return null;
  const kind = dialog.getAttribute("data-dialog");
  if (kind !== "script-face" && kind !== "loadout") return null;
  return dialog.hidden === false ? kind : null;
}

/** 单槽位的窗是不是被**别的**模态占着（结算 / 三选一 / 退出确认…）。 */
function scriptBoardOtherDialogOpen() {
  const dialog = $("script-confirm");
  if (!dialog) return false;
  const kind = dialog.getAttribute("data-dialog");
  return Boolean(kind) && kind !== "script-face" && kind !== "loadout";
}

/** 把两块送回寄存格（窗里那一块不动：搬走就等于关窗）。
 *
 * 为什么每次重画前都要收：`panelOpen` 会清空正文槽（单槽位：再开一扇 = 覆盖这一扇），
 * 被清掉的那块会变成游离节点——游离节点上的 `document.getElementById` 找不到 id，
 * `scriptFaceRender` / `scriptLoadoutRender` 就会静默失效（与票 03 的寄存格同一个理由）。
 * `force` 只给「马上要开另一扇窗」的调用方用：连窗里那一块也收回。
 *
 * 票 06 追加一行：**收窗 / 换窗就收浮层**。浮层是一层全局 DOM（不在窗里），指望不上
 * `[hidden]` 的祖先把它一起藏掉，故这里显式收（幂等：收着的时候再收什么也不发生）。
 */
function restashBoardWindows(force) {
  if (typeof skillTipHide === "function") skillTipHide();
  const stash = $("board-window-stash");
  const body = $("script-confirm-body");
  if (!stash) return null;
  const open = scriptBoardWindowKind();
  for (const node of Object.values(scriptBoardWindowNodes())) {
    if (!node) continue;
    if (!force && open && body && node.parentNode === body) continue;
    if (node.parentNode !== stash) stash.appendChild(node);
  }
  return null;
}

/** 关掉棋盘自己的那扇窗（别人的确认框不动），顺带把两块送回寄存格。 */
function scriptBoardWindowClose() {
  if (scriptBoardWindowKind()) panelClose();
  return restashBoardWindows(true);
}

/** 打开（或保证开着）棋盘自己的那扇窗：M 档、单槽位、正文就是那块面板本身。 */
function scriptBoardWindowOpen(kind, spec) {
  const node = scriptBoardWindowNodes()[kind];
  if (!node) return null;
  restashBoardWindows(true);
  return panelOpen({
    // 缺省 M（节点面）；整备面要 L（用户 2026-12-01：背包详情页放大，24 格每格更接近价值表格子）。
    size: (spec && spec.size) || "M",
    title: spec.title || "",
    hint: spec.hint || "",
    body: [node],
    dialog: kind,
    // 缺省可关（整备面就是"看完就收"的面）；**节点面在节点进行中不给关**——关掉只清 DOM，
    // 没有任何入口会把它重开（用户 2026-12-03 实机：转化台关掉之后再也打不开）。
    dismissible: (spec && spec.dismissible) !== false,
  });
}

/** 进入节点就开窗（票 05 §3）：当前节点的面住在 M 窗里，**不在** `#view-script-board` 正文里。
 *
 * 三条纪律：
 *  - 棋盘页看不见时不开（从牌桌 / 编辑器回来才会再画一次，别让窗浮在别的页上）；
 *  - 窗被别的模态占着（结算 / 三选一 / 退出确认）时不抢：那些面同样是单槽位的；
 *  - 已经开着同一块就不重开（重开 = 清空正文槽，节点会被摘掉再挂回去，白闪一次）。
 */
function scriptBoardFaceWindowOpen() {
  const face = scriptBoardWindowNodes()["script-face"];
  const view = $("view-script-board");
  if (!face) return null;
  if (view && view.hidden) return null;
  if (scriptBoardOtherDialogOpen()) return null;
  /* 剧本商店票 02：商店是**场景**（`#script-board-shop`），不是窗。别的路径（续档 / 刷新）
     即便摸到这里也不许给它开一扇空窗——真源是 `pending.spec` 的内层房间。 */
  const pendingSpec = state.script.board && state.script.board.pending
    ? state.script.board.pending.spec
    : null;
  const innerSpec = pendingSpec && pendingSpec.kind === "unknown"
    ? (pendingSpec.revealed && pendingSpec.revealed.spec)
    : pendingSpec;
  if (innerSpec && innerSpec.kind === "shop") return null;
  if (scriptBoardWindowKind() === "script-face" && face.parentNode === $("script-confirm-body")) {
    return null;
  }
  const pending = state.script.board && state.script.board.pending;
  const node = pending
    ? scriptBoardNode(String(pending.node_id || "").split("/").pop())
    : null;
  return scriptBoardWindowOpen("script-face", {
    title: "当前节点",
    hint: node ? `${scriptBoardNodeName(node)}（结算之后回到棋盘）` : "结算之后回到棋盘",
    /* 票 03 B3：**能不能进**与**能不能关**解耦——待结算期间也给关闭出口（关窗只回地图、
       不清 `pending`；重开的入口 = 地图上那颗当前节点，`scriptBoardEnterNode` 放行
       待结算节点）。2026-12-03 的实机卡死是「关闭键按 `pending` 判 + 节点面又进不去」，
       两件事一起修才有这条路可走。 */
    dismissible: true,
  });
}

/** HUD 的「背包」键：整备面进同一扇 M 窗（票 05 §4）。 */
function scriptBoardLoadoutWindowOpen() {
  const loadout = scriptBoardWindowNodes().loadout;
  if (!loadout) return null;
  // 开窗前重画一次：它可能刚从寄存格回来（上一次开窗被覆盖时被摘掉过）。
  if (typeof scriptLoadoutRender === "function") scriptLoadoutRender();
  return scriptBoardWindowOpen("loadout", {
    // L 档（1180×700）：24 格（4×6）每格 ~272dsu 宽，接近技能价值表的格子。
    size: "L",
    title: "背包",
    hint: "24 格（4×6）：拖动或点两格 = 交换 / 移动；第一行 4 格就是出战",
  });
}

/* ------------------------------------------------------------ 离开棋局 */

/** 「离开棋局」/ 牌桌「退出战斗」：走票 20 的退出确认框，确认后 suspend 并回开局页（进度已保存）。
 *
 * 两个入口共用这一份收尾：`suspend` 会**作废**那场战斗会话（票 04 §4），故内存里的牌桌
 * 会话也要一起摘掉——否则顶栏「牌桌」仍可点进一个已 404 的会话。
 */
function scriptBoardExit() {
  // 退出确认借的是同一扇窗（单槽位）：先把两块内容送回寄存格，别让它们变成游离节点。
  restashBoardWindows(true);
  return scriptExitConfirm(() => {
    state.sessionId = null;
    state.script.battle = null;
    show("lobby");
    scriptLoadSave();
  });
}

/* -------------------------------------------------------------- 接线 */

/** 接线（`main.js:wire()` 里调一次）：刷新 / 离开棋局 / 三个导航键由 `NAV_BUTTONS` 统一挂。
 *
 * 票 05 多挂三处：导航离开棋盘页（开局 / 回放）与「离开棋局」都要**先收起棋盘自己的窗**，
 * 否则那扇窗住在所有 `<main>` 之外，会跟着浮到别的页面上。
 *
 * 票 06 多挂一处：面板窗的「关闭」键同时收掉技能浮层。浮层是一层全局 DOM（不住在窗里），
 * 光靠 `[hidden]` 的祖先藏不掉它；而「关闭」是 `panel-window.js` 自己的监听（面板窗那扇壳
 * 不归本票改），故这里补一条**只收浮层**的监听——不接管关窗、不抢 ESC。
 */
function wireScriptBoard() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  on("btn-script-board-refresh", () => scriptBoardRefresh());
  on("btn-script-board-exit", () => scriptBoardExit());
  for (const id of ["script-board-nav-lobby", "script-board-nav-replay"]) {
    on(id, () => scriptBoardWindowClose());
  }
  on("script-confirm-close", () => (typeof skillTipHide === "function" ? skillTipHide() : null));
  scriptBoardSync();
  return null;
}

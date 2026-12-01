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
 * 卡是本视图唯一"新造 DOM 形状"的地方：战斗房给座位布局与敌人信息（模板名 / 档位 / 血量 /
 * 初始技能 / 随机抽到的技能 / 胜负 / 全局副本技能 / 奖励），非战斗房给房间类型与已抽出的
 * 结果（商店库存 / 抽中的事件 / 揭晓的内层房间）。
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

/** 悬浮卡的宽度（贴边时翻到节点的另一侧）。 */
const SCRIPT_GRAPH_CARD_W = 360;

/** 棋盘 compact（2026-12-02 剧本棋盘 UI 专项）：36 图标、不画标题、一屏 8 列、节点不缩放。
 *
 * 只有**棋盘语境**传 `compact`（`scriptBoardRender`）；编辑器不传，几何逐字节保持旧行为。
 * 一屏 8 列 ⇒ 格宽 = 棋盘区宽 / 8，列数多于 8 时纸比视口宽、靠纸内拖拽（滚动已退役）。
 */
const SCRIPT_COMPACT_ICON = 36;
const SCRIPT_COMPACT_COLS = 8;
const SCRIPT_COMPACT_JITTER_X = 0.15;
const SCRIPT_COMPACT_JITTER_Y = 0.12;

/** 节点 id → 0..1 的确定性抖动（同一节点每次画都在同一个位置：不许 Math.random）。 */
function scriptGraphJitter(text) {
  let hash = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) % 1000) / 1000;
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

/** 房间类型 → 图标名；Boss 房恒用红色感叹号（图标本身是红色，不是状态色）。 */
const SCRIPT_GRAPH_ICON_NAMES = {
  story: "flag",
  // M8 票 08：精英战（可挂节点）与遭遇战（只活在问号池）同用"交叉双剑"——两者都是战斗房，
  // 差别在失败阶梯（士气 -3 / -2）与能否挂节点。深红图例由 M8 票 09 补：`SCRIPT_GRAPH_LEGEND_KINDS`
  // + `style.css` 的 `.script-legend-item[data-room-kind="elite"]` / 节点图标深红。
  elite: "swords",
  battle: "swords",
  event: "book",
  shop: "purse",
  unknown: "question",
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

/** 六种图标的内联 SVG 路径（不用图片资源、不手写命名空间）。
 *
 * 颜色全部走 `currentColor`：状态色只挂在按钮上、Boss 的红只挂在 `.script-icon-boss` 上，
 * 于是"红 = Boss"与"颜色 = 状态"是两条互不相干的渠道。图标里**没有文字节点**
 * （`?` / `!` 也画成路径），节点因此真的"只放图标"。
 */
const SCRIPT_GRAPH_ICON_PATHS = {
  // 剧情战斗 = 旗帜
  flag: '<path d="M24 12 L24 52" /><path d="M24 14 L46 21 L24 28 Z" />',
  // 遭遇战 = 交叉双剑
  swords: '<path d="M18 46 L46 18" /><path d="M46 46 L18 18" />'
    + '<path d="M20 40 L24 44" /><path d="M44 40 L40 44" />',
  // 事件 = 书
  book: '<path d="M16 20 Q26 15 32 20 L32 48 Q26 43 16 47 Z" />'
    + '<path d="M48 20 Q38 15 32 20 L32 48 Q38 43 48 47 Z" />',
  // 商店 = 钱袋
  purse: '<path d="M20 30 Q14 42 20 48 Q32 54 44 48 Q50 42 44 30 Z" />'
    + '<path d="M20 30 L32 22 L44 30" />',
  // 问号房 = ？
  question: '<path d="M24 24 Q24 14 32 14 Q40 14 40 22 Q40 28 32 32 L32 38" />'
    + '<circle cx="32" cy="47" r="2.5" />',
  // Boss = 红色感叹号（颜色由 CSS 给）
  boss: '<path d="M32 14 L32 38" /><circle cx="32" cy="47" r="2.5" />',
};

/** 一个节点的图标：`{name, markup}`。`name` 进 `data-icon`，供烟测 / 样式按名读。 */
function scriptGraphIconMarkup(kind, boss) {
  const name = boss ? "boss" : SCRIPT_GRAPH_ICON_NAMES[kind] || "question";
  const className = name === "boss"
    ? "script-icon script-icon-boss"
    : "script-icon";
  const markup = `<svg class="${className}" viewBox="0 0 64 64" fill="none"`
    + ' stroke="currentColor" stroke-width="3" stroke-linecap="round"'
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
  const inner = Math.max(SCRIPT_GRAPH_ICON_PX + 16, requested - 2 * SCRIPT_GRAPH_PAD);
  let width = requested;
  let cellW;
  let cellH;
  let left;
  let top;
  if (compact) {
    /* 一屏 8 列：格宽 = 棋盘区宽 / 8；行高 = 棋盘区高 / 行数（节点 36 不缩放）。 */
    const visible = Math.max(1, Math.min(SCRIPT_COMPACT_COLS, cols));
    cellW = Math.max(SCRIPT_COMPACT_ICON + 10, Math.floor((requested - 2 * SCRIPT_GRAPH_PAD) / visible));
    cellH = Math.max(SCRIPT_COMPACT_ICON + 22, Math.floor((requestedHeight - 2 * SCRIPT_GRAPH_PAD) / rows));
    left = SCRIPT_GRAPH_PAD;
    top = SCRIPT_GRAPH_PAD;
    width = SCRIPT_GRAPH_PAD * 2 + cols * cellW;
  } else {
    cellW = Math.max(
      SCRIPT_GRAPH_MIN_CELL_W,
      Math.min(SCRIPT_GRAPH_CELL_W, Math.floor(inner / cols)),
    );
    cellH = SCRIPT_GRAPH_CELL_H;
    left = Math.max(SCRIPT_GRAPH_PAD, Math.round((width - cellW * cols) / 2));
    top = SCRIPT_GRAPH_PAD;
  }

  const boxes = new Map();
  for (const node of nodes) {
    const col = Math.max(0, Math.min(cols - 1, Number(node.col) || 0));
    const row = Math.max(0, Math.min(rows - 1, Number(node.row) || 0));
    const cellX = left + col * cellW;
    const cellY = top + row * cellH;
    const jitterX = (scriptGraphJitter(`${node.id}:jit`) - 0.5) * 2 * SCRIPT_COMPACT_JITTER_X;
    const jitterY = (scriptGraphJitter(`${node.id}:jit:y`) - 0.5) * 2 * SCRIPT_COMPACT_JITTER_Y;
    const iconPx = compact ? SCRIPT_COMPACT_ICON : SCRIPT_GRAPH_ICON_PX;
    boxes.set(node.id, {
      id: node.id,
      row,
      col,
      compact,
      state: scriptGraphNodeState(node, source.mode === "editor" ? "editor" : "board").key,
      cellX,
      cellY,
      cellW,
      cellH,
      titleX: cellX,
      titleY: cellY,
      titleW: compact ? 0 : cellW,
      titleH: compact ? 0 : SCRIPT_GRAPH_TITLE_H,
      iconX: compact
        ? cellX + Math.round((cellW - iconPx) / 2 + jitterX * cellW)
        : cellX + Math.round((cellW - iconPx) / 2),
      iconY: compact
        ? cellY + Math.round((cellH - iconPx) / 2 + jitterY * cellH)
        : cellY + SCRIPT_GRAPH_TITLE_H + SCRIPT_GRAPH_TITLE_GAP,
      iconW: iconPx,
      iconH: iconPx,
    });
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
      label: scriptGraphEdgeLabel(edge),
    });
  }

  /* 覆盖路径（2026-12-02）：可达性覆盖**不往图里加边**，所以当「下一列某一格可走、
     却没有任何从当前节点出发的边」时，画一条金色虚线把它接上（仙人指路 / 大雾迷途
     的孤岛就是这个形状）。只在棋盘 compact 下生成；编辑器不受影响。 */
  const overrides = [];
  if (compact) {
    const current = nodes.find((node) => node && node.current);
    const from = current ? boxes.get(current.id) : null;
    if (from) {
      const outgoing = new Set(edges.filter((edge) => edge.from === current.id).map((edge) => edge.to));
      for (const node of nodes) {
        if (!node || node.id === current.id || !node.available) continue;
        const to = boxes.get(node.id);
        if (!to || to.col !== from.col + 1 || outgoing.has(node.id)) continue;
        overrides.push({
          from: current.id,
          to: node.id,
          x1: from.iconX + from.iconW / 2,
          y1: from.iconY + from.iconH / 2,
          x2: to.iconX + to.iconW / 2,
          y2: to.iconY + to.iconH / 2,
        });
      }
    }
  }

  return {
    width,
    height: top * 2 + rows * cellH,
    rows,
    cols,
    cellW,
    cellH,
    top,
    left,
    compact,
    nodes: Array.from(boxes.values()),
    lines,
    overrides,
  };
}

/** 一条节点图连线（**唯一**一处 `<line>` 字面量）：普通边与覆盖线共用它。 */
function scriptGraphEdgeLine(line, edgeState) {
  return `<line class="script-edge" data-edge="${edgeState}" x1="${line.x1}" y1="${line.y1}"`
    + ` x2="${line.x2}" y2="${line.y2}" />`;
}

/** 连线 + 条件标签的 SVG 字符串（**唯一**一处 `<line>` 出口）。 */
function scriptGraphEdgeMarkup(layout) {
  const lines = layout.lines.map((line) => {
    const label = line.label
      ? `<text class="script-edge-label" x="${Math.round((line.x1 + line.x2) / 2)}"`
        + ` y="${Math.round((line.y1 + line.y2) / 2) - 6}" text-anchor="middle">`
        + `${scriptGraphEscape(line.label)}</text>`
      : "";
    const edgeState = line.fromState === "current" && line.toState === "available"
      ? "live"
      : (["completed", "current"].includes(line.fromState)
        && ["completed", "current"].includes(line.toState)) ? "visited" : "";
    return scriptGraphEdgeLine(line, edgeState) + label;
  }).join("");
  const overrides = (layout.overrides || []).map(
    (line) => scriptGraphEdgeLine(line, "override"),
  ).join("");
  return `<svg class="script-graph-svg" width="${layout.width}" height="${layout.height}"`
    + ` viewBox="0 0 ${layout.width} ${layout.height}" aria-hidden="true">${lines}${overrides}</svg>`;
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

/** 一块节点格：标题在上、64×64 图标按钮在下；悬停 / 聚焦开卡，点击进节点。 */
function scriptGraphNodeCell(node, box, mode, handlers, cols) {
  const room = (node && node.room) || {};
  const kind = String(room.kind || "unknown");
  const boss = Boolean(room.is_boss);
  const name = String(room.name || (node && node.id) || "");

  const cell = document.createElement("div");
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
  if (box.compact) title.hidden = true;
  title.textContent = name;
  title.style.position = "absolute";
  title.style.left = `${box.titleX - box.cellX}px`;
  title.style.top = `${box.titleY - box.cellY}px`;
  title.style.width = `${box.titleW}px`;
  title.style.height = `${box.titleH}px`;

  const state = scriptGraphNodeState(node, mode);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "script-node-button";
  if (state.key) button.classList.add(`st-${state.key}`);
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

  if (box.compact) {
    cell.classList.add("script-node-compact");
    cell.setAttribute("data-node-state", state.key || "blocked");
    const halo = document.createElement("span");
    halo.className = "script-node-halo";
    cell.appendChild(halo);
    cell.appendChild(button);
    if (state.key === "completed" || state.key === "current") {
      const ring = document.createElement("span");
      ring.className = "script-node-ring";
      ring.setAttribute("aria-hidden", "true");
      ring.innerHTML = '<svg viewBox="0 0 84 84" fill="none" stroke="currentColor" stroke-linecap="round">'
        + '<path d="M46 7 A36 36 0 1 1 14 62" stroke-width="5" opacity=".72"/>'
        + '<path d="M14 22 A36 36 0 0 0 9 40" stroke-width="3" stroke-dasharray="3 9" opacity=".45"/>'
        + '<path d="M62 74 l5 1 M70 69 l2 3" stroke-width="2" opacity=".45"/></svg>';
      cell.appendChild(ring);
    }
    if (state.key === "current") {
      const tag = document.createElement("span");
      tag.className = "script-node-here";
      tag.textContent = "在此";
      cell.appendChild(tag);
    }
    if (state.key === "closed") {
      const mark = document.createElement("span");
      mark.className = "script-node-closed";
      mark.setAttribute("aria-hidden", "true");
      mark.innerHTML = '<svg viewBox="0 0 46 46" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round">'
        + '<path d="M12 12 L34 34"/><path d="M34 12 L12 34"/></svg>';
      cell.appendChild(mark);
    }
  } else {
    cell.appendChild(title);
    cell.appendChild(button);
  }

  if (handlers) {
    if (typeof handlers.onNodeHover === "function") {
      const open = () => handlers.onNodeHover(node, box);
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
  container.style.position = "relative";
  container.style.height = layout.compact ? "100%" : `${layout.height}px`;
  container.setAttribute("data-graph-compact", layout.compact ? "1" : "0");

  const edgeLayer = document.createElement("div");
  edgeLayer.className = "script-graph-edges";
  edgeLayer.setAttribute("data-graph-layer", "edges");
  edgeLayer.innerHTML = scriptGraphEdgeMarkup(layout);
  container.appendChild(edgeLayer);

  const nodeLayer = document.createElement("div");
  nodeLayer.className = "script-graph-nodes";
  nodeLayer.setAttribute("data-graph-layer", "nodes");
  for (const node of nodes) {
    const box = layout.nodes.find((entry) => entry.id === node.id);
    if (!box) continue;
    nodeLayer.appendChild(scriptGraphNodeCell(node, box, mode, source, layout.cols));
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
    const viewport = Number(window.innerWidth);
    if (Number.isFinite(viewport) && viewport > 0) {
      const target = container || $("script-board-graph");
      const measured = target ? Number(target.clientWidth) : 0;
      const raw = measured > 0 ? measured : viewport - SCRIPT_GRAPH_PAGE_PAD * 2;
      return Math.max(320, Math.floor(raw));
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

let SCRIPT_BOARD_PAN = { x: null, base: 0, dragging: false, startX: 0, wired: false };

/** 纸比棋盘区宽 14%：平移范围 [-(多出来的宽), 0]；初始停在正中（两侧各露 7%）。 */
function scriptPaperPanBounds() {
  const stage = $("script-board-stage");
  const paper = $("script-paper");
  if (!stage || !paper) return { min: 0, max: 0 };
  const stageW = Number(stage.clientWidth) || 0;
  const paperW = Number(paper.offsetWidth) || Math.round(stageW * 1.14) || 0;
  const extra = Math.max(0, paperW - stageW);
  return { min: -extra, max: 0 };
}

function scriptPaperApplyPan(x) {
  const paper = $("script-paper");
  if (!paper) return null;
  const { min, max } = scriptPaperPanBounds();
  const value = Math.max(min, Math.min(max, Number(x) || 0));
  SCRIPT_BOARD_PAN.x = value;
  paper.style.transform = `translateX(${Math.round(value)}px)`;
  return value;
}

/** 首次画完把手卷停在正中；节点变多 / 窗口变化后也重新夹一次。 */
function scriptPaperCenterPan() {
  const { min } = scriptPaperPanBounds();
  if (!min) return null;
  return scriptPaperApplyPan(min / 2);
}

/** 接线：按住**空白**拖动（拖拽层在纸内、节点层之下，不吃节点点击）。 */
function wireScriptBoardPan() {
  const grab = $("script-paper-grab");
  if (!grab || SCRIPT_BOARD_PAN.wired) return null;
  SCRIPT_BOARD_PAN.wired = true;
  grab.addEventListener("pointerdown", (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    SCRIPT_BOARD_PAN.dragging = true;
    SCRIPT_BOARD_PAN.startX = Number(event.clientX) || 0;
    SCRIPT_BOARD_PAN.base = SCRIPT_BOARD_PAN.x === null ? 0 : SCRIPT_BOARD_PAN.x;
    if (event && typeof event.stopPropagation === "function") event.stopPropagation();
  });
  const move = (event) => {
    if (!SCRIPT_BOARD_PAN.dragging) return null;
    const dx = (Number(event.clientX) || 0) - SCRIPT_BOARD_PAN.startX;
    return scriptPaperApplyPan(SCRIPT_BOARD_PAN.base + dx);
  };
  const up = () => {
    SCRIPT_BOARD_PAN.dragging = false;
    return null;
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
  return null;
}

/** 棋盘错误行（`#script-board-error`）：死路 / 400 的**服务端原话**。
 *
 * `board_error` 是服务端 `available_next` 抛错时下发的 `{rule_id, loc, reason}`（票 19）——
 * 前端只显示，不解释、不重算。`null` ⇒ 收起整行。
 */
function scriptBoardShowError(error) {
  const node = $("script-board-error");
  if (!node) return null;
  const reason = error && error.reason ? String(error.reason) : (error && error.error ? String(error.error) : "");
  node.hidden = !reason;
  node.textContent = reason;
  if (reason && error && error.rule_id) node.setAttribute("data-rule-id", String(error.rule_id));
  else node.removeAttribute("data-rule-id");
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
function scriptBoardRender() {
  const board = state.script.board;
  const graph = $("script-board-graph");
  const stage = $("script-board-stage");
  const card = $("script-node-card");
  if (card) card.hidden = true;
  // M8 票 09 / spec §1：图例常驻（没有棋盘体时也画：它是这一页的读法，不是某一份棋盘体的）。
  scriptBoardRenderLegend();
  if (!board || !graph) {
    if (graph) {
      graph.innerHTML = "";
      graph.style.height = "0px";
    }
    if (stage) stage.style.height = "0px";
    return null;
  }
  const script = board.script || {};
  const layer = board.layer || {};
  const scriptLine = $("script-board-script");
  if (scriptLine) {
    scriptLine.textContent = script.name
      ? `《${script.name}》${script.version ? ` v${script.version}` : ""}`
      : "";
  }
  const layerLine = $("script-board-layer");
  if (layerLine) {
    layerLine.textContent = layer.name
      ? `大节 ${Number(layer.index || 0) + 1}/${Number(layer.count || 1)} · ${layer.name}`
      : "";
  }
  scriptBoardShowError(board.board_error || null);
  const pendingNode = board.pending ? scriptBoardNode(
    String(board.pending.node_id || "").split("/").pop(),
  ) : null;
  if (board.board_error) {
    scriptBoardHint("这条路线走不下去了（上面那行就是服务端给的原因）。");
  } else if (pendingNode) {
    scriptBoardHint(`当前节点：${scriptBoardNodeName(pendingNode)}（进入后还没结算）。`);
  } else {
    scriptBoardHint("点一个可走的节点推进（可到达集来自服务端，前端不重算）。");
  }
  const stageBox = stage ? stage.getBoundingClientRect() : null;
  const drawn = scriptGraphRender(graph, {
    mode: "board",
    compact: true,
    layer,
    height: Math.max(240, Math.round((stageBox && stageBox.height) || 640)),
    nodes: board.nodes || [],
    edges: board.edges || [],
    width: Math.round((stage && Number(stage.clientWidth)) || scriptGraphWidth(graph)),
    onNodeHover: scriptBoardHover,
    onNodeLeave: scriptBoardUnhover,
    onNodeClick: scriptBoardEnterNode,
  });
  if (stage && drawn) {
    /* 2026-12-02：空档分支会写 `stage.style.height = "0px"`；有棋盘时要**清掉**这条
       内联高度（stage 用 flex:1 吃满棋盘区）。不清就是实机整块棋盘不可见。 */
    stage.style.height = "";
    stage.setAttribute("data-graph-compact", "1");
    const paper = $("script-paper");
    const stageW = Number(stage.clientWidth) || drawn.layout.width || 0;
    if (paper && stageW) {
      /* 纸至少比棋盘区宽 14%；列数多于 8 时按「列数 / 8」加宽，8 列仍是一屏。 */
      const pct = Math.max(114, Math.round((drawn.layout.width / stageW) * 100));
      paper.style.width = `${pct}%`;
    }
    scriptPaperCenterPan();
    wireScriptBoardPan();
    scriptBoardReachFog();
  }
  return drawn;
}

/** 进棋盘：收下一份棋盘体（建局 / 继续 / 进入节点 / 刷新 / 结算的共同出口）并画出来。
 *
 * 只认带 `nodes` 的棋盘体；`run_id` / `revision` 一并对齐到本地态（`state.script`）。
 */
function scriptBoardShow(body) {
  if (body && Array.isArray(body.nodes)) {
    state.script.board = body;
    if (body.run_id) state.script.runId = body.run_id;
    if (Number.isInteger(body.revision)) state.script.revision = body.revision;
  }
  if (!state.script.board) return null;
  // 票 06：换局 / 换面 ⇒ 技能浮层先收（旧宿主马上要被重铺，别挂着一层过期的浮层）。
  if (typeof skillTipHide === "function") skillTipHide();
  if (typeof scriptShopFloatHide === "function") scriptShopFloatHide();
  show("view-script-board");
  scriptBoardRender();
  // 票 22：整备面 / 当前节点的面读同一份棋盘体（`script-loadout.js`；调用时解析）。
  if (typeof scriptLoadoutSync === "function") scriptLoadoutSync();
  return state.script.board;
}

/** 没有棋盘体时把视图收干净（存档被删 / 放弃之后由开局页那边调；有棋盘体时不动）。 */
function scriptBoardSync() {
  if (state.script.board) return null;
  const graph = $("script-board-graph");
  if (graph) {
    graph.innerHTML = "";
    graph.style.height = "0px";
  }
  const stage = $("script-board-stage");
  if (stage) stage.style.height = "0px";
  const card = $("script-node-card");
  if (card) card.hidden = true;
  scriptBoardShowError(null);
  scriptBoardHint("");
  if (typeof scriptLoadoutSync === "function") scriptLoadoutSync();
  return null;
}

/** 大雾迷途的表现层提示（2026-12-02）：棋盘体不回显 `run.reach`，只认
 *  「刚在事件里选了 open_reach{scope=random_one}」这一次提示——雾从纸面正中漫上来、
 *  盖住旧边；进下一个节点即清空，刷新后没有提示就不画（宁可没有，也不猜）。 */
function scriptBoardReachFog() {
  const stage = $("script-board-stage");
  if (!stage) return null;
  const old = stage.querySelector(".script-fog-layer");
  if (old) old.remove();
  const oldSeal = stage.querySelector(".script-fog-seal");
  if (oldSeal) oldSeal.remove();
  const hint = state.script && state.script.reachHint;
  const board = state.script && state.script.board;
  if (!hint || hint.scope !== "random_one" || (board && board.pending)) return null;
  const layer = document.createElement("div");
  layer.className = "script-fog-layer";
  layer.setAttribute("aria-hidden", "true");
  for (let index = 0; index < 5; index += 1) {
    const blob = document.createElement("span");
    blob.className = "script-fog-blob";
    blob.style.left = `${8 + index * 19}%`;
    blob.style.top = `${10 + (index % 3) * 26}%`;
    blob.style.animationDelay = `${index * 160}ms, ${index * 160}ms`;
    layer.appendChild(blob);
  }
  stage.appendChild(layer);
  const seal = document.createElement("span");
  seal.className = "script-fog-seal";
  seal.textContent = "雾";
  stage.appendChild(seal);
  return layer;
}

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
    const enso = scriptBoardPlayEnso(node, ensoMs);
    const request = scriptBoardEnterNodeNow(node);
    await enso;
    if (typeof SgsEnsoSfx !== "undefined" && SgsEnsoSfx) SgsEnsoSfx.seal();
    await scriptBoardTransition(1, fadeMs);
    const body = await request;
    if (!body) {
      await scriptBoardTransition(0, 420);
      return null;
    }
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

/** 在节点图标外画一圈墨（84dsu）；找不到节点元素就立即返回。 */
function scriptBoardPlayEnso(node, duration) {
  const stage = $("script-board-stage");
  if (!stage || !node) return Promise.resolve(null);
  const graph = $("script-board-graph");
  const button = graph && typeof graph.querySelector === "function"
    ? graph.querySelector(`[data-node-id="${String(node.id)}"] .script-node-button`)
    : null;
  if (!button) return Promise.resolve(null);
  const stageRect = stage.getBoundingClientRect();
  const rect = button.getBoundingClientRect();
  if (!rect.width || !stageRect.width) return Promise.resolve(null);
  const x = rect.left - stageRect.left + rect.width / 2 + (stage.scrollLeft || 0);
  const y = rect.top - stageRect.top + rect.height / 2 + (stage.scrollTop || 0);
  return SgsEnso.play(stage, {
    x, y, size: 120, duration, seed: String(node.id).length * 17 + 3,
  });
}

async function scriptBoardEnterNodeNow(node) {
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
    scriptBoardShowError(failure);
    scriptBoardHint(`没能进入「${scriptBoardNodeName(node)}」：上面那行是服务端给的原因。`);
    return null;
  }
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
      scriptBoardHint("牌桌没能打开：上面那行是服务端给的原因；回棋盘后可「重开这一场」。");
    }
  }
  return body;
}

/* ------------------------------------------------------------ 悬浮卡 */

/** 卡片的可见区块：每次开卡先把它们全收起，再按房间类型铺（不留上一张卡的残影）。 */
function scriptBoardCardSections() {
  return [
    "script-node-card-seats",
    "script-node-card-enemies",
    "script-node-card-victory",
    "script-node-card-globals",
    "script-node-card-reward",
    "script-node-card-options",
  ];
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

/** 座位布局的一行：友 / 敌 + 模板名（友方没有名字可用时就写模板 id）。 */
function scriptBoardSeatRow(side, templateId, extra) {
  const row = document.createElement("div");
  row.className = "script-card-seat";
  row.setAttribute("data-side", side);
  row.setAttribute("data-template", String(templateId || ""));
  const marks = [];
  if (extra && extra.protected) marks.push("受保护");
  if (extra && extra.boss) marks.push("Boss");
  row.textContent = `${side === "ally" ? "友" : "敌"} · ${extra && extra.name
    ? extra.name
    : String(templateId || "（无模板）")}${marks.length ? `（${marks.join("、")}）` : ""}`;
  return row;
}

/** 敌人信息的一行：模板名 / 档位 / 血量 / 初始技能 / 随机技能 / 奖励。
 *
 * "随机抽到的技能"只在**已进入**的战斗里存在（进入节点 = 抽完，票 04 纪律 2）：那一份在
 * `pending.spec.pve.grants` 里按座位给（座位 = 1 + 友方数 + 敌人序）。没进入时如实写
 * "进入时从随机池抽定"——前端不假装知道还没抽的东西。
 */
function scriptBoardEnemyRow(template, drawn) {
  const row = document.createElement("div");
  row.className = "script-card-enemy";
  row.setAttribute("data-template", String(template.id || ""));
  const skills = (template.initial_skills || []).join("、") || "无";
  const drawnText = drawn === null
    ? "进入时抽定（固定对手则无）"
    : (drawn.length ? drawn.join("、") : "无（固定对手）");
  row.textContent = `${template.name || template.id} · 档位 ${template.band}`
    + ` · 血量 ${template.hp}/${template.hp_max}`
    + ` · 初始技能：${skills}`
    + ` · 随机技能：${drawnText}`
    + ` · 奖励：${scriptBoardRewardText(template.reward)}`;
  return row;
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

/** 战斗房：座位布局 + 敌人信息 + 胜负 + 全局副本技能 + 奖励。 */
function scriptBoardFillBattle(room, spec) {
  const battle = room.battle;
  const seats = $("script-node-card-seats");
  const enemiesBox = $("script-node-card-enemies");
  if (seats) {
    seats.innerHTML = "";
    seats.hidden = false;
    const allies = battle.allies || [];
    allies.forEach((seat, index) => {
      seats.appendChild(scriptBoardSeatRow("ally", seat.template, {
        protected: seat.protected,
        name: scriptBoardSeatName(spec, 1 + index)
          || scriptBoardTemplateName(battle, seat.template),
      }));
    });
    const enemySpec = battle.enemies || {};
    if (enemySpec.kind === "draw") {
      const row = document.createElement("div");
      row.className = "script-card-seat";
      row.setAttribute("data-side", "enemy");
      row.setAttribute("data-band", String(enemySpec.band || ""));
      const count = enemySpec.count || [1, 1];
      row.textContent = `敌 · 按档抽：${enemySpec.band}（${count[0]}~${count[1]} 名）`;
      seats.appendChild(row);
    } else {
      const list = enemySpec.seats || [];
      list.forEach((seat, index) => {
        seats.appendChild(scriptBoardSeatRow("enemy", seat.template, {
          boss: seat.boss,
          name: scriptBoardSeatName(spec, 1 + allies.length + index)
            || scriptBoardTemplateName(battle, seat.template),
        }));
      });
    }
  }
  if (enemiesBox) {
    enemiesBox.innerHTML = "";
    const pool = battle.templates || [];
    const ids = scriptBoardEnemyTemplateIds(battle, spec);
    ids.forEach((templateId, index) => {
      const template = pool.find((item) => item.id === templateId) || {
        id: templateId,
        name: templateId,
        band: "?",
        hp: "?",
        hp_max: "?",
        initial_skills: [],
        reward: {},
      };
      enemiesBox.appendChild(
        scriptBoardEnemyRow(
          template, scriptBoardDrawnSkills(battle, spec, index, template),
        ),
      );
    });
    enemiesBox.hidden = ids.length === 0;
  }
  const victory = $("script-node-card-victory");
  if (victory) {
    const condition = battle.victory || {};
    const labels = {
      rout: "全歼敌人",
      survive_rounds: `存活到第 ${condition.rounds} 轮之后`,
      rout_within_rounds: `${condition.rounds} 轮之内全歼`,
      slay_boss: "击败 Boss 座位",
    };
    victory.hidden = false;
    victory.textContent = `胜利条件：${labels[condition.kind] || condition.kind}`;
  }
  const globals = $("script-node-card-globals");
  if (globals) {
    const references = battle.global_skills || [];
    globals.hidden = references.length === 0;
    globals.textContent = references
      .map((reference) => `副本全局技能：${reference.skill}`
        + (reference.scale ? "（本房覆盖了三档区间）" : "（按库内定义）"))
      .join("；");
  }
  const reward = $("script-node-card-reward");
  if (reward) {
    reward.hidden = false;
    reward.textContent = `房间额外奖励：${scriptBoardRewardText(battle.extra_reward)}`
      + `（全队敌人模板的奖励另计）`;
  }
}

/** 非战斗房：房间类型 + 已抽出的结果（事件 / 商店库存 / 问号揭晓）。 */
function scriptBoardFillPlain(room, spec) {
  const box = $("script-node-card-options");
  if (!box) return;
  box.innerHTML = "";
  const row = (text) => {
    const node = document.createElement("div");
    node.className = "script-card-option";
    node.textContent = text;
    box.appendChild(node);
    return node;
  };
  if (room.kind === "event") {
    const events = room.events || [];
    for (const event of events) {
      row(`${event.name || event.id}：${(event.options || []).map((option) => option.text).join(" / ")}`);
    }
    if (!events.length) row("事件池是空的");
    if (spec && spec.kind === "event") {
      const drawn = events.find((event) => event.id === spec.event_id);
      row(`本节点已抽出：${drawn ? drawn.name || drawn.id : spec.event_id}`);
    }
  } else if (room.kind === "shop") {
    if (spec && spec.kind === "shop" && spec.stock) {
      row(`本节点库存 · 技能：${(spec.stock.skills || []).join("、") || "无"}`);
      row(`本节点库存 · 遗物：${(spec.stock.relics || []).join("、") || "无"}`);
    } else {
      row("库存：进入节点时从价值表抽定（6 技能 + 2 遗物，售完不补货）");
    }
  } else if (room.kind === "unknown") {
    for (const entry of room.pool || []) {
      row(`${entry.name || entry.room}（权重 ${entry.weight}）`);
    }
    if (!(room.pool || []).length) row("问号池是空的");
    if (spec && spec.kind === "unknown" && spec.revealed) {
      row(`已揭晓：${spec.revealed.room}`);
    }
  } else {
    row("这一格没有可抽的结果");
  }
  box.hidden = false;
}

/** 铺开一张卡：标题 / 房间类型 / 说明，再按房间类型铺各区块。 */
function scriptBoardFillCard(node, spec) {
  const room = (node && node.room) || {};
  const title = $("script-node-card-title");
  if (title) title.textContent = scriptBoardNodeName(node);
  const meta = $("script-node-card-meta");
  if (meta) {
    meta.textContent = `房间：${SCRIPT_GRAPH_KIND_LABELS[room.kind] || room.kind || "未知"}`
      + (room.is_boss ? " · Boss" : "");
    // M8 票 09：悬停卡也分化精英战（深红那一行），与图例同一个 `data-room-kind` 判据。
    meta.setAttribute("data-room-kind", String(room.kind || ""));
  }
  const text = $("script-node-card-text");
  if (text) {
    text.hidden = !room.text;
    text.textContent = room.text || "";
  }
  for (const id of scriptBoardCardSections()) {
    const section = $(id);
    if (section) section.hidden = true;
  }
  if (room.battle) scriptBoardFillBattle(room, spec);
  else scriptBoardFillPlain(room, spec);
  return $("script-node-card");
}

/** 悬停 / 聚焦一个节点：铺卡并贴到节点的右侧（右侧放不下就翻到左侧）。 */
function scriptBoardHover(node, box) {
  const card = $("script-node-card");
  if (!card || !node || !box) return null;
  scriptBoardFillCard(node, scriptBoardPendingSpec(node.id));
  const gap = 16;
  const width = scriptGraphWidth($("script-board-graph"));
  let left = box.iconX + box.iconW + gap;
  if (left + SCRIPT_GRAPH_CARD_W > width) left = box.iconX - SCRIPT_GRAPH_CARD_W - gap;
  card.style.left = `${Math.max(0, Math.round(left))}px`;
  card.style.top = `${Math.max(0, Math.round(box.iconY - 8))}px`;
  card.hidden = false;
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
  });
}

/** HUD 的「背包」键：整备面进同一扇 M 窗（票 05 §4）。 */
function scriptBoardLoadoutWindowOpen() {
  const loadout = scriptBoardWindowNodes().loadout;
  if (!loadout) return null;
  // 开窗前重画一次：它可能刚从寄存格回来（上一次开窗被覆盖时被摘掉过）。
  if (typeof scriptLoadoutRender === "function") scriptLoadoutRender();
  return scriptBoardWindowOpen("loadout", {
    // L 档（1180×700）：24 格（3×8）每格 ~136dsu 宽，接近技能价值表的格子（用户 2026-12-01）。
    size: "L",
    title: "背包",
    hint: "24 格（3×8）：拖动或点两格 = 交换 / 移动；丢弃不返还铜钱",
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

/* SGS 前端 · 剧本整备面 + 结算 / 选择弹窗 + 事件 / 商店 / 问号揭晓三面（M7 票 22）。
 *
 * 依据 **spec §4「整备面 + 结算 / 选择弹窗 + 商店 / 事件 / 问号」**、**票 05 UI-3 / UI-4**、
 * **票 02 §1–§6** 的成长层。四个面全住在**棋盘视图**里（`#view-script-board`），因为它们的
 * 判据都是同一份棋盘体（票 19 的 `_board`）：`run{coins, backpack, relics}`、
 * `pending{node_id, spec}`、`catalog`（一件东西的 名字 / 稀有度 / 单价）。
 *
 * 三条纪律（评审会按它们读代码）：
 *
 * 1. **前端不算价、不记账**：铜钱（`run.coins`）、单价（`catalog[id].price`）、折价
 *    （服务端结算事件 `PickOffered.coins`）、商品是否卖得出去（服务端 400/409）全部印服务端
 *    给的值/原话。前端只做两件显示层的事：把 `run.backpack.slots` 画成 24 格、把数字原样写。
 *    唯一一处比较是"铜钱 < 价格 ⇒ 置灰"这类**提示**，真正的判据仍在结算端点（点击照样发请求）。
 * 2. **结算一律弹窗**（三选一 / 遗物 / 结果），走票 20 那**一个**模态壳
 *    （`script-lobby.js:scriptConfirm` + `#script-confirm`），不新造第二套模态。
 *    Boss「失去 4 条出战技能」是**规则效果**：它自动落、**没有确认**——界面上只有一块
 *    只读的 `.script-lose`（`data-auto="1"`、没有按钮），结算请求里也没有任何"确认"字段。
 * 3. **编辑只在节点之间**：`pending` 非空时整备面**不接编辑入口**（不挂 click / dragstart、
 *    「丢弃」整键收起），不是"点了无效"。判据是服务端棋盘体，前端不判断自己在不在节点里。
 *
 * 事件 / 商店 / 问号房是三张**面**（票面写的是"面"，不是弹窗）：文本 + 选项 / 6 技能 + 2 遗物
 * 的货架 / 揭晓了哪个内层房间。三选一与结果才是弹窗。
 *
 * 位置纪律：新节点在回放视图**之后**（`index.html`）；注释里不写那两个 `main` 的 id 字面量。
 */
"use strict";

/* ---------------------------------------------------------------- 常量 */

/** 背包 24 格（服务端 `BACKPACK_SLOTS`）；以下三行是 2026-12-02 起的硬几何判据（4×6）。 */
const SCRIPT_BACKPACK_SLOTS = 24;
const SCRIPT_LOADOUT_COLS = 4;
const SCRIPT_LOADOUT_ROWS = 6;

/** 遗物栏上限（服务端 `MAX_RELICS`）。 */
const SCRIPT_RELIC_SLOTS = 6;

/** 转化台的投入槽数（服务端 `CONVERT_PICK_COUNT`；spec §6：3 条技能换 1 条）。 */
const SCRIPT_CONVERT_PICK_COUNT = 3;

/** 三条投入的彗星：错开 90ms、每束 780ms（`fx-comet.js:DURATION`）+ 60ms 起飞前摇 ⇒
 *  最后一束约 1020ms 落定。回包那边按这个数等它们，再放产物那一束（用户 2026-12-03
 *  验收第二轮：投入 3 条 → 产物槽，再从产物槽 → 背包）。 */
const SCRIPT_CONVERT_FLIGHT_MS = 1100;

/** 产物彗星的兜底寿命：万一 `onDone` 没来（页面被节流 / 画到一半的异常），用它把结果窗铺出来。 */
const SCRIPT_CONVERT_PRODUCT_TIMEOUT_MS = 2400;

/** 稀有度 → 中文（背包详情的 `.bd-rarity` 签用；底色由 CSS 的 `[data-rarity]` 给）。 */
const SCRIPT_RARITY_LABELS = { common: "普通", rare: "稀有", epic: "史诗", legendary: "传说" };

/** 一件东西的类别标签（id → 中文只住显示层；类别本身由服务端 `catalog[id].kind` 给）。
 *  `global` = 剧本级全局技能：不在目录里，浮层从棋盘体 `run.global_skills` 取名字与说明。 */
const SCRIPT_ITEM_KIND_LABELS = { skill: "技能", relic: "遗物", global: "副本全局技能" };

/** 结算结果里铜钱来由的中文（服务端 `CoinReason` 的四个线上取值 + 折价）。 */
const SCRIPT_COIN_REASON_LABELS = {
  rewards: "战斗奖励",
  boss: "Boss 固定奖励",
  extra: "房间追加奖励",
  event: "事件",
  convert: "折价",
};

/** 整轮结束的原因（服务端 `RunEnded.reason`）→ 结果页的标题。
 *
 * M8 失败阶梯（ADR-033）：`story_loss` 仍留在服务端封闭集里给旧文案读，但 M8 不再产生它；
 * 今天的四种终局是 通关 / Boss 战败 / 士气归零 / 前路断绝。
 */
const SCRIPT_RUN_END_LABELS = {
  cleared: "通关",
  story_loss: "剧情战败（整轮结束）",
  boss_loss: "Boss 战败（整轮结束）",
  morale_loss: "士气归零（整轮结束）",
  no_path: "前路断绝（整轮结束）",
};

/* ---------------------------------------------------------------- 状态 */

/** 票 22 的本地态（整备面选中 / 拖拽起点 / 商店购物车 / 打开中的结算流程）。
 *
 * 全部是**显示态**：没有任何一格是规则判据（能不能编辑读棋盘体、能不能买由服务端判）。
 * `flow` = 打开中的结算流程：`{kind, spec, room, boss, rounds, picks, round, stage, option,
 * purchases, catalog}`；`catalog` 是**开流程那一刻**的目录行——结果弹窗要显示没选中的候选
 * 名字（结算后的棋盘体里已经没有它们了）。`carriedEvents` = **同一节点**前面几拍攒下的
 * 结算回执（ADR-044：一个选项可以串多拍，结果窗等最后一拍才铺）。
 */
function scriptLoadoutState() {
  if (!state.script.loadout) {
    state.script.loadout = {
      selected: null,
      drag: null,
      // 剧本商店票 02：本趟买过的东西（显示用）/ 摊位收起着 / 在飞（已点未回包）的铜钱。
      shopBought: [],
      shopCollapsed: false,
      shopPendingCoins: 0,
      shopPendingSkills: 0,
      shopPendingRelics: 0,
      flow: null,
      revealOpen: false,
      // M8 票 09 / 票 37：转化台的本地态。`convertPicks` = 3 个槽里的三条（照原型从背包
      // 前三条自动取；结算时才提交）。票 37 删掉「回事件选项」的回看面之后，
      // `convertBack` / `lastEventId` 两个本地字段一并退役。
      convertPicks: [],
      // ADR-044：同一节点前面几拍的结算回执（结果窗按发生顺序一起印）。
      carriedEvents: [],
    };
  }
  return state.script.loadout;
}

/** 进了一个**新节点**（或换了棋盘）时复位节点内的显示态：揭晓面从"揭晓"这一步重新开始。 */
function scriptLoadoutResetNodeState() {
  const loot = scriptLoadoutState();
  loot.selected = null;
  loot.drag = null;
  loot.shopBought = [];
  loot.shopCollapsed = false;
  loot.shopPendingCoins = 0;
  loot.shopPendingSkills = 0;
  loot.shopPendingRelics = 0;
  loot.flow = null;
  loot.revealOpen = false;
  loot.convertPicks = [];
  return loot;
}

/* ------------------------------------------------------------ 棋盘体读数 */

function scriptLoadoutBoard() {
  return state.script.board || null;
}

function scriptLoadoutRun() {
  const board = scriptLoadoutBoard();
  return (board && board.run) || null;
}

/** 当前节点（服务端棋盘体的 `pending`；`node_id` 是 `<layer_id>/<node_id>`）。 */
function scriptLoadoutPending() {
  const board = scriptLoadoutBoard();
  return (board && board.pending) || null;
}

/** `pending` 对应的那个棋盘节点（画房间名 / 房间类型用）。 */
function scriptLoadoutPendingNode() {
  const board = scriptLoadoutBoard();
  const pending = scriptLoadoutPending();
  if (!board || !pending) return null;
  const tail = String(pending.node_id || "").split("/").pop();
  return (board.nodes || []).find((node) => node.id === tail) || null;
}

function scriptLoadoutSpec() {
  const pending = scriptLoadoutPending();
  return (pending && pending.spec) || null;
}

function scriptLoadoutRoom() {
  const node = scriptLoadoutPendingNode();
  return (node && node.room) || null;
}

/** 揭晓后的内层房间（外层 `room.revealed`；服务端只在待结算的问号节点上下发它）。 */
function scriptLoadoutInnerRoom() {
  const room = scriptLoadoutRoom();
  if (!room) return null;
  return room.revealed || room;
}

/** 编辑窗口 = **节点之间**（`pending` 为空）。这是本文件唯一的可编辑判据。 */
function scriptLoadoutEditable() {
  return Boolean(scriptLoadoutBoard() && scriptLoadoutRun() && !scriptLoadoutPending());
}

/* ------------------------------------------------------------ 目录行 / 槽位 */

/** 棋盘体的目录行（服务端算好的 名字 / 类别 / 稀有度 / 单价）。 */
function scriptLoadoutCatalog() {
  const board = scriptLoadoutBoard();
  return (board && board.catalog) || {};
}

/** 一件东西的显示行；服务端没给（表外 / 老载荷）⇒ 原样印 id、价格留空（**不编价格**）。
 *
 *  `owner` 是技能拥有者（服务端 `catalog[id].owner`；遗物 / 表外 ⇒ 空串）：卡面三行
 *  「名字 / 灰字拥有者 / 售价」与技能价值表同一份（`skill-card.js:skillCardPaint`）。
 */
function scriptItemRow(itemId, catalog) {
  const rows = catalog || scriptLoadoutCatalog();
  const raw = (itemId && rows[itemId]) || null;
  if (!raw) {
    return {
      id: String(itemId || ""),
      name: String(itemId || ""),
      owner: "",
      kind: "skill",
      rarity: null,
      price: null,
    };
  }
  return {
    id: String(itemId),
    name: String(raw.name || itemId),
    owner: String(raw.owner || ""),
    kind: raw.kind === "relic" ? "relic" : "skill",
    rarity: raw.rarity || null,
    price: Number.isInteger(raw.price) ? raw.price : null,
  };
}

/** 24 格内容（长度恒 24：`None` 补位，格数就是位置）。 */
function scriptLoadoutSlots() {
  const run = scriptLoadoutRun();
  const raw = (run && run.backpack && run.backpack.slots) || [];
  const slots = [];
  for (let index = 0; index < SCRIPT_BACKPACK_SLOTS; index += 1) {
    slots.push(raw[index] === undefined ? null : raw[index]);
  }
  return slots;
}

/** 出战槽的格号（缺省前 4 格；服务端说哪 4 格就是哪 4 格）。 */
function scriptLoadoutEquipped() {
  const run = scriptLoadoutRun();
  const raw = (run && run.backpack && run.backpack.equipped_slots) || [0, 1, 2, 3];
  return raw
    .map((value) => Number(value))
    .filter((value) => Number.isInteger(value) && value >= 0 && value < SCRIPT_BACKPACK_SLOTS);
}

/** 兵法槽的格号（ADR-041 / script-batch-2 票 02）：遗物开辟的背包格，兵在开局获得这些格的技能。
 *
 * 服务端从 `run.bagua_slots` 下发；缺省空数组（没有遗物 / 旧载荷）。它只是**格子的标记**——
 * 槽里放什么技能、怎么进兵的 grants 都是服务端的事，这里只负责画出来。
 */
function scriptLoadoutBagua() {
  const run = scriptLoadoutRun();
  const raw = (run && run.bagua_slots) || [];
  return raw
    .map((value) => Number(value))
    .filter((value) => Number.isInteger(value) && value >= 0 && value < SCRIPT_BACKPACK_SLOTS);
}

/** 出战技能（Boss 结算第一段"自动失去"要念出来的那几条）。 */
function scriptLoadoutEquippedSkills() {
  const slots = scriptLoadoutSlots();
  return scriptLoadoutEquipped()
    .map((index) => slots[index])
    .filter((skillId) => Boolean(skillId));
}

function scriptLoadoutRelics() {
  const run = scriptLoadoutRun();
  return ((run && run.relics) || []).slice();
}

/** 遗物**显示名**列表（棋盘体 `run.relic_names`，票 13 下发；顺序与 `run.relics` 同）。
 *
 * 缺列（老载荷 / 单测进料）⇒ 空数组：调用方退回目录行 / 原样 id，不编名字。两栏的
 * 显示名真源是服务端（`sgs_web.display.non_hero_skill_name`），前端不查第二张表。
 */
function scriptLoadoutRelicNames() {
  const run = scriptLoadoutRun();
  const names = (run && run.relic_names) || [];
  return Array.isArray(names) ? names.map((name) => String(name)) : [];
}

/** **剧本级**副本全局技能的名字（棋盘体 `run.global_skill_names`，顺序 = `Script.global_skills`）。
 *
 * spec §10：棋盘右侧只显示名字；名字是作者内容（`GlobalSkill.name`），服务端已经翻好，前端
 * 原样印。今天不显示生效侧 / 三档数值——那是房间级引用与编译期求值的事，不是这一栏的内容。
 */
function scriptLoadoutGlobalSkillNames() {
  const run = scriptLoadoutRun();
  const names = (run && run.global_skill_names) || [];
  return Array.isArray(names) ? names.map((name) => String(name)) : [];
}

/** **整备面**的副本全局技能行（票 28：名字 + 说明，与普通技能同形）。
 *
 * 读棋盘体 `run.global_skills`（`[{id, name, desc}]`，顺序 = `Script.global_skills`）；
 * 说明是服务端按库实体算好的那句，前端不查目录、不写第二份文案——这些技能不在技能目录里，
 * 故行上也不挂 `data-skill`（浮层只认目录行）。
 */
function scriptLoadoutGlobalSkills() {
  const run = scriptLoadoutRun();
  const rows = (run && run.global_skills) || [];
  if (!Array.isArray(rows)) return [];
  return rows
    .map((row) => ({
      id: row && row.id ? String(row.id) : "",
      name: row && row.name ? String(row.name) : "",
      desc: row && row.desc ? String(row.desc) : "",
    }))
    .filter((row) => row.name);
}

/** **标签栏**的行（棋盘体 `run.tags`，票 34 下发）：`[{id, name, text}]`，顺序 = 库里规则顺序。
 *
 * 与 `scriptLoadoutRelicNames` 同姿态：判据全在服务端（只列当前持有、且**有规则**的标签），
 * 前端不查库、不猜哪些 flag 算标签。`text` 是作者写的**悬停说明**（整备面 / 角色详情页用）。
 */
function scriptLoadoutTags() {
  const run = scriptLoadoutRun();
  const rows = (run && run.tags) || [];
  if (!Array.isArray(rows)) return [];
  return rows
    .map((row) => ({
      id: row && row.id ? String(row.id) : "",
      // 显示名是作者内容（`TagRule.name`）；空名退回服务端下发的 id（与遗物栏同一条兜底）。
      name: row && (row.name || row.id) ? String(row.name || row.id) : "",
      text: row && row.text ? String(row.text) : "",
    }))
    .filter((row) => row.name);
}

/** 进节点的**标签回执**那一句（M8 票 35 / ADR-037）：只印服务端给的 `tag_events` 摘要。
 *
 * 一条 = `{tag, name, text, applied[]}`；这里只把 `name` 与 `applied` 的**原话**按「；」连起来，
 * **不认效果种类**、不重算数值（`applied` 就是服务端算好的回执摘要）。空数组 ⇒ `""`。
 */
function scriptLoadoutTagReceipt() {
  const board = scriptLoadoutBoard();
  const events = (board && board.tag_events) || [];
  if (!Array.isArray(events)) return "";
  const rows = events.map((event) => {
    const name = String((event && event.name) || (event && event.tag) || "");
    const applied = Array.isArray(event && event.applied) ? event.applied.map(String) : [];
    const detail = applied.filter(Boolean).join("、");
    return name ? (detail ? `${name}：${detail}` : name) : detail;
  }).filter(Boolean);
  return rows.join("；");
}

/** 把标签回执挂到**棋盘提示行**（`#script-board-hint`）：棋盘先写"现在该做什么"，
 *  这里只**追加**一句「标签：…」。
 *
 *  幂等：同一句已经在行里就不追加（`script-board.js:scriptBoardRender` 每一拍都会先把提示行
 *  重写，故这里不靠游标记账，重复 sync 也不会叠加）。
 */
function scriptLoadoutTagReceiptHint() {
  const receipt = scriptLoadoutTagReceipt();
  const node = $("script-board-hint");
  if (!receipt || !node) return null;
  const suffix = `标签：${receipt}`;
  const current = String(node.textContent || "");
  if (current.includes(suffix)) return suffix;
  node.textContent = current ? `${current} · ${suffix}` : suffix;
  return suffix;
}

/** 兵那一行读数（spec §5 / §7）：`数量`（没有兵 ⇒ 「无」）。
 *
 * 数量 = 还能补几次；属性（体力 / 起手 / 护甲 / 技能）不塞进 HUD 的这一行——HUD 只回答
 * 「现在还有几个兵」，属性由事件与战斗决定。
 */
function scriptTroopText() {
  const run = scriptLoadoutRun();
  const troop = run && run.troop;
  if (!troop) return "无";
  return String(Number(troop.count) || 0);
}

/** 背包满没满（服务端 24 格全非空；"选择将折成铜钱"的显示判据）。 */
function scriptBackpackFull() {
  return scriptLoadoutSlots().every((skillId) => Boolean(skillId));
}

function scriptRelicFull() {
  return scriptLoadoutRelics().length >= SCRIPT_RELIC_SLOTS;
}

function scriptOwnsSkill(skillId) {
  return scriptLoadoutSlots().indexOf(skillId) >= 0;
}

function scriptOwnsRelic(relicId) {
  return scriptLoadoutRelics().indexOf(relicId) >= 0;
}

/** 房间类型的中文（`script-board.js` 的同一张表：房源类型只有一份文案）。 */
function scriptFaceKindLabel(kind) {
  return SCRIPT_GRAPH_KIND_LABELS[kind] || String(kind || "未知");
}

/* ---------------------------------------------------------------- DOM 小工具 */

function scriptNode(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

/** 一行带 `data-*` 的按钮（选项 / 货架 / 候选共用一处 setAttribute 拼装）。 */
function scriptDataButton(className, dataset, text) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  for (const [name, value] of Object.entries(dataset || {})) {
    if (value !== undefined && value !== null && value !== "") button.setAttribute(name, String(value));
  }
  if (text !== undefined && text !== null) button.textContent = String(text);
  return button;
}

/** 一件东西在货架 / 候选里的消费提示（价格只印服务端给的那个数）。 */
function scriptPriceText(row) {
  if (!row || row.price === null) return "";
  return `${row.price} 铜钱`;
}

/* ---------------------------------------------------------------- 整备面 */

function scriptLoadoutHint(text) {
  const node = $("script-loadout-hint");
  if (node) node.textContent = text || "";
  return text || "";
}

/** 一格背包：**照原型 `proto.js:openBag` 1638–1696 那一棵树** ——
 *
 *  ``.bag-slot > .skill-card``（有技能）/ ``.bag-slot > .empty-pocket``（空格），
 *  第一行 4 格另挂 `.equip-badge`「出战」（原型 `index < 4` 那一条）。
 *
 *  `data-slot` / `data-equipped` / `data-empty` 是本仓的读数挂点（烟测与诊断用）。
 *  **可编辑时才接编辑入口**（click / dragstart / dragover / drop）：节点内连监听都不挂——
 *  票 22 要的是"编辑入口不存在"，不是"点了无效"。`data-skill` 是浮层宿主挂点（`skill-tip.js`
 *  在 `document` 上委托，不给这一格挂 mouseenter / mouseleave）。
 */
function scriptLoadoutSlotNode(index, skillId, equipped, editable, selected, bagua) {
  const slot = document.createElement("div");
  slot.className = "bag-slot";
  slot.setAttribute("data-slot", String(index));
  slot.setAttribute("data-equipped", equipped ? "1" : "0");
  if (equipped) slot.classList.add("is-equip-row");
  if (skillId) {
    // 有技能的一格**就是那张卡**（`.bag-slot` + 卡面类；原型是 `.bag-slot > .skill-card`，
    // 本仓合成一层：格 = 卡，读数挂点不用再往下一层找）。背包里的技能不再卖（用户 2026-12-01）：
    // 卡面只印名字 / 拥有者，不印价。
    skillCardPaint(slot, scriptItemRow(skillId), { kind: "skill", price: false });
    slot.setAttribute("data-skill", String(skillId));
    slot.setAttribute("data-skill-id", String(skillId));
    slot.setAttribute("role", "button");
    slot.setAttribute("tabindex", "0");
    if (selected) slot.classList.add("on");
  } else {
    slot.setAttribute("data-empty", "1");
    const empty = scriptNode("div", "empty-pocket");
    empty.appendChild(scriptNode("i", ""));
    empty.appendChild(scriptNode("span", "", "空"));
    // 空格自己不挂 click：点它会冒泡到格子上（格子已有入口；两处都挂 = 一次点击选中又取消）。
    slot.appendChild(empty);
  }
  if (bagua) {
    // 兵法槽（ADR-041）：与出战签同形、换色；空格子里也画（槽位是格子的标记，不是内容）。
    slot.classList.add("is-bagua");
    slot.appendChild(scriptNode("span", "equip-badge bagua-badge", "兵法"));
  }
  if (equipped) slot.appendChild(scriptNode("span", "equip-badge", "出战"));
  if (editable) {
    slot.setAttribute("draggable", skillId ? "true" : "false");
    slot.addEventListener("click", () => scriptLoadoutClickSlot(index));
    slot.addEventListener("dragstart", (event) => scriptLoadoutDragStart(event, index));
    slot.addEventListener("dragover", (event) => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      slot.classList.add("is-drag-over");
    });
    slot.addEventListener("dragleave", () => slot.classList.remove("is-drag-over"));
    slot.addEventListener("drop", (event) => {
      slot.classList.remove("is-drag-over");
      return scriptLoadoutDrop(event, index);
    });
  }
  return slot;
}

/** 右侧技能详情：**照原型 `proto.js:renderBagDetail` 1707–1745 整段**。
 *
 *  `.bd-wash`（稀有度色洗）+ `.bd-rarity`（档位签）+ 名字 / 拥有者 / 全文 / 一行元信息
 *  （商店价 · 第几格 · 出战）+ 「丢弃」+ 底注。空态是 `.bd-empty`（原型那句原文）。
 *  丢弃按钮是**每次重铺现造**的（它只在选中一格时存在），故监听挂在这里，不挂静态 id。
 */
function scriptLoadoutDetailRender(slots, editable) {
  const box = $("script-loadout-detail");
  if (!box) return null;
  const loot = scriptLoadoutState();
  const index = Number.isInteger(loot.selected) ? loot.selected : -1;
  const skillId = index >= 0 && slots[index] ? slots[index] : null;
  box.removeAttribute("data-rarity");
  box.innerHTML = "";
  if (!skillId) {
    const empty = scriptNode("div", "bd-empty");
    empty.appendChild(scriptNode("b", "", "选择一件技能"));
    empty.appendChild(scriptNode(
      "span", "", "点左边的格子，这里显示它的名字、拥有者、原文与价格；第一行 4 格就是出战技能。",
    ));
    box.appendChild(empty);
    return null;
  }
  const catalog = scriptLoadoutCatalog();
  const raw = (catalog && catalog[skillId]) || {};
  const row = scriptItemRow(skillId, catalog);
  const rarity = row.rarity && SCRIPT_RARITY_LABELS[row.rarity] ? row.rarity : "common";
  const equipped = scriptLoadoutEquipped();
  box.setAttribute("data-rarity", row.rarity || "");
  const wash = scriptNode("div", "bd-wash");
  wash.setAttribute("aria-hidden", "true");
  box.appendChild(wash);
  const rarityTag = scriptNode("span", "bd-rarity", SCRIPT_RARITY_LABELS[rarity]);
  rarityTag.setAttribute("data-rarity", rarity);
  box.appendChild(rarityTag);
  box.appendChild(scriptNode("h3", "", row.name));
  box.appendChild(scriptNode("div", "bd-owner", row.owner || "副本 NPC"));
  box.appendChild(scriptNode(
    "p", "bd-desc", String(raw.desc || "（目录里没有这条技能的说明）"),
  ));
  const meta = scriptNode("div", "bd-meta");
  meta.appendChild(scriptNode(
    "span", "", Number.isInteger(row.price) ? `商店价 ${row.price} 铜钱` : "商店价 —",
  ));
  meta.appendChild(scriptNode("span", "", `背包第 ${index + 1} 格`));
  meta.appendChild(scriptNode(
    "span", "", equipped.indexOf(index) >= 0 ? "第一行 · 出战" : "在背包里",
  ));
  box.appendChild(meta);
  const actions = scriptNode("div", "bd-actions");
  const discard = document.createElement("button");
  discard.type = "button";
  discard.id = "btn-script-loadout-discard";
  discard.className = "danger";
  discard.textContent = "丢弃";
  discard.disabled = !editable;
  if (editable) discard.addEventListener("click", () => scriptLoadoutDiscard());
  actions.appendChild(discard);
  box.appendChild(actions);
  box.appendChild(scriptNode(
    "div", "room-foot", "第一行 4 格就是出战技能；拖拽两格换位。丢弃不返还铜钱。",
  ));
  return null;
}

/** 遗物的一格（用户 2026-12-03）：**与背包同一份卡面**（`.skill-card`，无稀有度材质），
 *  悬停出**同一个**技能浮层（`skill-tip.js`）。
 *
 *  `data-skill` 就是浮层的宿主判据；遗物的目录行由服务端按 `run.relics` 下发
 *  （`_catalog` 里 `kind: "relic"`，带裁过的 `desc`）——前端不写第二份文案。
 *  空格是虚线 `.empty-pocket`，版式不随数量变。
 */
function scriptLoadoutRelicCell(index, relicId, name) {
  const cell = scriptNode("div", "script-relic");
  cell.setAttribute("data-relic-slot", String(index));
  if (!relicId) {
    cell.classList.add("empty-pocket");
    cell.setAttribute("data-empty", "1");
    cell.appendChild(scriptNode("i", ""));
    cell.appendChild(scriptNode("span", "", "空"));
    return cell;
  }
  const row = scriptItemRow(relicId);
  cell.setAttribute("data-relic-id", String(relicId));
  cell.setAttribute("data-skill", String(relicId));
  skillCardPaint(cell, {
    id: String(relicId),
    name: String(name || row.name || relicId),
    owner: "",
    rarity: null,
    price: null,
  }, { kind: "relic", price: false });
  return cell;
}

/** 副本全局技能的一格（用户 2026-12-03）：同样是卡面 + 同一个浮层。
 *
 *  全局技能**不在价值表目录里**，说明就住在棋盘体的 `run.global_skills`（`{id, name, desc}`）；
 *  `skill-tip.js:skillTipCatalogRow` 为它们留了回退（`data-skill` 挂的是 `gs.*` 的 id）。
 */
function scriptLoadoutGlobalCell(index, row) {
  const cell = scriptNode("div", "script-global");
  cell.setAttribute("data-global-slot", String(index));
  if (!row) {
    cell.classList.add("empty-pocket");
    cell.setAttribute("data-empty", "1");
    cell.appendChild(scriptNode("i", ""));
    cell.appendChild(scriptNode("span", "", "无"));
    return cell;
  }
  const id = String(row.id || "");
  if (id) {
    cell.setAttribute("data-global-id", id);
    cell.setAttribute("data-skill", id);
  }
  skillCardPaint(cell, {
    id,
    name: String(row.name || id || "全局技能"),
    owner: "",
    rarity: null,
    price: null,
  }, { kind: "global", price: false });
  return cell;
}

/** 画整备面：铜钱 HUD / 背包 24 格（4×6，出战槽标「出战」）/ 遗物栏（≤6）/ 编辑提示。 */
function scriptLoadoutRender() {
  // 票 06：格子要重铺 ⇒ 浮层先收（否则它挂着一个已经不存在的宿主的内容）。
  if (typeof skillTipHide === "function") skillTipHide();
  const run = scriptLoadoutRun();
  const grid = $("script-loadout-grid");
  const relicsBox = $("script-loadout-relics");
  const loot = scriptLoadoutState();
  const editable = scriptLoadoutEditable();
  if (!run) {
    if (grid) {
      skillCardUnmountFx(grid);
      grid.innerHTML = "";
    }
    if (relicsBox) relicsBox.innerHTML = "";
    const globalsBox = $("script-loadout-globals");
    if (globalsBox) globalsBox.innerHTML = "";
    const blank = [
      "script-loadout-coins",
      "script-loadout-morale",
      "script-loadout-troop",
      "script-loadout-backpack",
      "script-loadout-equipped-count",
      "script-loadout-relic-count",
    ];
    for (const id of blank) {
      const node = $(id);
      if (node) node.textContent = "";
    }
    const lock = $("script-loadout-lock");
    if (lock) lock.hidden = true;
    scriptLoadoutHint("");
    scriptLoadoutDetailRender([], editable);
    return null;
  }
  const slots = scriptLoadoutSlots();
  const equipped = scriptLoadoutEquipped();
  const bagua = scriptLoadoutBagua();
  const used = slots.filter((skillId) => Boolean(skillId)).length;
  const relics = scriptLoadoutRelics();
  const coins = Number(run.coins) || 0;

  const coinsNode = $("script-loadout-coins");
  if (coinsNode) coinsNode.textContent = `铜钱 ${coins}`;
  // M8 spec §5：整备面也显示士气（当前-上限）与兵（数量）——与棋盘 HUD 同一份 `run` 投影。
  const moraleNode = $("script-loadout-morale");
  if (moraleNode) {
    moraleNode.textContent = `士气 ${Number(run.morale) || 0}/${Number(run.morale_cap) || 0}`;
  }
  const troopNode = $("script-loadout-troop");
  if (troopNode) troopNode.textContent = `兵 ${scriptTroopText()}`;
  // 原型 `.bag-meta-row`：「已用 N / 24 · 出战 M / 4」——两个数各自一个节点（烟测按 id 读）。
  const countNode = $("script-loadout-backpack");
  if (countNode) countNode.textContent = String(used);
  const equippedCountNode = $("script-loadout-equipped-count");
  if (equippedCountNode) {
    const alive = equipped
      .slice(0, SCRIPT_EQUIPPED_SLOTS)
      .filter((slotIndex) => Number.isInteger(Number(slotIndex)) && slots[Number(slotIndex)])
      .length;
    equippedCountNode.textContent = String(alive);
  }
  const relicCount = $("script-loadout-relic-count");
  if (relicCount) relicCount.textContent = `遗物 ${relics.length}/${SCRIPT_RELIC_SLOTS}`;

  if (grid) {
    // 卡面的可见性闸门：重铺 24 格之后把观察器换一份（旧格子的观察器先收掉）。
    skillCardUnmountFx(grid);
    grid.innerHTML = "";
    for (let index = 0; index < SCRIPT_BACKPACK_SLOTS; index += 1) {
      grid.appendChild(scriptLoadoutSlotNode(
        index,
        slots[index],
        equipped.indexOf(index) >= 0,
        editable,
        loot.selected === index,
        bagua.indexOf(index) >= 0,
      ));
    }
    skillCardMountFx(grid, null);
  }
  if (relicsBox) {
    // 用户 2026-12-03：遗物在背包**下面**（往下滚那一折），卡片与背包同一份卡面，
    // 悬停出同一个浮层（`data-skill` 由 `scriptLoadoutRelicCell` 挂上）。
    relicsBox.innerHTML = "";
    const relicNames = scriptLoadoutRelicNames();
    for (let index = 0; index < SCRIPT_RELIC_SLOTS; index += 1) {
      relicsBox.appendChild(
        scriptLoadoutRelicCell(index, relics[index] || null, relicNames[index] || null),
      );
    }
    skillCardMountFx(relicsBox, null);
  }
  const globalsBox = $("script-loadout-globals");
  if (globalsBox) {
    // 剧本级副本全局技能：同样的卡面 + 同一个浮层（说明来自棋盘体的 `run.global_skills`）。
    globalsBox.innerHTML = "";
    const globals = scriptLoadoutGlobalSkills();
    const rows = globals.length ? globals : [null];
    rows.forEach((row, index) => globalsBox.appendChild(scriptLoadoutGlobalCell(index, row)));
    skillCardMountFx(globalsBox, null);
  }
  const relicHint = $("script-loadout-relic-hint");
  if (relicHint) {
    relicHint.textContent = relics.length ? "每场战斗开局自动生效（独立于背包，不算武将牌上的技能）"
      : "还没有遗物（商店 / 事件 / Boss 给；上限 6）";
  }

  scriptLoadoutDetailRender(slots, editable);
  const lock = $("script-loadout-lock");
  if (lock) {
    const node = scriptLoadoutPendingNode();
    lock.hidden = editable;
    lock.textContent = editable ? ""
      : `节点「${(node && node.room && node.room.name) || ""}」内不可编辑背包：`
        + "结算之后回到棋盘再整理（服务端拒绝节点内编辑）。";
  }
  scriptLoadoutHint(editable
    ? (scriptBackpackFull()
      ? "背包已满：三选一 / 商店的技能会折成铜钱；丢弃不返还铜钱。"
      : "第一行即出战 · 拖拽两格换位；点一格只看详情，丢弃不返还铜钱。")
    : "这个节点结算之后才回到棋盘（背包此刻只读）。");
  return null;
}

/** 背包落盘：`PUT …/<run_id>/backpack`（**立即写**、幂等：内容没变就不发）。
 *
 * `slots` / `equipped_slots` 原样上行，回包是**整份棋盘体**（与结算同一个出口）。
 */
async function scriptLoadoutPut(slots, equippedSlots) {
  const board = scriptLoadoutBoard();
  const run = scriptLoadoutRun();
  if (!board || !run || state.script.busy) return null;
  if (!scriptLoadoutEditable()) return null;
  const runId = board.run_id || state.script.runId;
  const current = (run.backpack && run.backpack.slots) || [];
  const same = slots.every((value, index) => (current[index] || null) === (value || null));
  if (same) {
    scriptLoadoutRender();
    return board;
  }
  state.script.busy = true;
  let body = null;
  let failure = null;
  try {
    body = await api(`/api/script-runs/${encodeURIComponent(runId)}/backpack`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        expected_revision: board.revision,
        slots,
        equipped_slots: equippedSlots,
      }),
    });
  } catch (error) {
    failure = error;
  } finally {
    state.script.busy = false;
  }
  if (!body) {
    scriptLoadoutRender();
    scriptBoardShowError((failure && failure.body) || { reason: failure && failure.message });
    scriptLoadoutHint("背包没写进去：上面那行是服务端给的原因。");
    if (failure && failure.body && typeof failure.body.status === "string") {
      scriptApplySave(failure.body);
    }
    return null;
  }
  scriptBoardShow(body);
  scriptLoadoutHint(`背包已保存（revision ${body.revision}；丢弃不返还铜钱）。`);
  return body;
}

/** 两格交换 / 移动（目标空 = 移动）：写一次 `PUT …/backpack`。 */
function scriptLoadoutSwap(from, to) {
  if (!scriptLoadoutEditable()) return null;
  if (!Number.isInteger(from) || !Number.isInteger(to) || from === to) return null;
  const slots = scriptLoadoutSlots();
  if (from < 0 || from >= slots.length || to < 0 || to >= slots.length) return null;
  const swapped = slots.slice();
  const held = swapped[from];
  swapped[from] = swapped[to];
  swapped[to] = held;
  scriptLoadoutState().selected = null;
  return scriptLoadoutPut(swapped, scriptLoadoutEquipped());
}

function scriptLoadoutDragStart(event, index) {
  if (!scriptLoadoutEditable()) return null;
  const loot = scriptLoadoutState();
  loot.drag = index;
  if (event && event.dataTransfer && typeof event.dataTransfer.setData === "function") {
    event.dataTransfer.setData("text/plain", String(index));
  }
  return index;
}

function scriptLoadoutDrop(event, index) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  if (!scriptLoadoutEditable()) return null;
  const loot = scriptLoadoutState();
  const from = Number.isInteger(loot.drag) ? loot.drag : -1;
  loot.drag = null;
  if (from < 0 || from === index) return null;
  return scriptLoadoutSwap(from, index);
}

/** 点一格：第一次 = 选中，第二次 = 与选中的那格交换 / 移动到空格，再点自己 = 取消。 */
function scriptLoadoutClickSlot(index) {
  if (!scriptLoadoutEditable()) return null;
  const loot = scriptLoadoutState();
  const slots = scriptLoadoutSlots();
  /* 用户 2026-12-03：**点格子只看详情，不换位**（连续点着看技能时不会被当成交换）。
   * 换位只剩拖拽一条路（`dragstart` → `drop` ⇒ `scriptLoadoutSwap`）。 */
  if (!slots[index]) {
    scriptLoadoutHint("空格：拖一个技能过来；点它只看上一位的详情。");
    return null;
  }
  loot.selected = loot.selected === index ? null : index;
  scriptLoadoutRender();
  return null;
}

/** 「丢弃选中」：**永久**丢弃（不返还铜钱——请求里根本没有铜钱字段）。 */
function scriptLoadoutDiscard() {
  if (!scriptLoadoutEditable()) return null;
  const loot = scriptLoadoutState();
  const index = loot.selected;
  if (!Number.isInteger(index)) return null;
  const slots = scriptLoadoutSlots();
  if (!slots[index]) return null;
  const dropped = slots[index];
  slots[index] = null;
  loot.selected = null;
  return scriptLoadoutPut(slots, scriptLoadoutEquipped()).then((body) => {
    if (body) scriptLoadoutHint(`已丢弃 ${scriptItemRow(dropped).name}（不返还铜钱）。`);
    return body;
  });
}

/* ------------------------------------------------------------ 当前节点的面 */

/** 「当前节点的面」的容器：标题 / 元信息 / 文案 / 列表 / 动作。
 *
 * 三面（事件 / 商店 / 问号揭晓）+ 战斗的"该结界"全走它；面的可见性由 `pending` 决定。
 */
function scriptFaceClear() {
  const list = $("script-face-list");
  const actions = $("script-face-actions");
  if (list) list.innerHTML = "";
  if (actions) actions.innerHTML = "";
  const title = $("script-face-title");
  if (title) title.textContent = "";
  const meta = $("script-face-meta");
  if (meta) meta.textContent = "";
  const text = $("script-face-text");
  if (text) {
    text.hidden = true;
    text.textContent = "";
  }
  return { list, actions };
}

/** 揭晓后的内层 spec（问号房在外层 `unknown` 里；其余房间就是它自己）。 */
function scriptFlowSpec(spec) {
  const source = spec || scriptLoadoutSpec();
  if (!source) return null;
  if (source.kind !== "unknown") return source;
  return (source.revealed && source.revealed.spec) || null;
}

/** 结算指令的形状由**内层房间**的类型决定（服务端 `settle_node` 也是这么解包的）。 */
function scriptFlowKind(spec) {
  const inner = scriptFlowSpec(spec);
  return (inner && inner.kind) || null;
}

/** 事件房的**抽中**那条事件（`room.events` 是作者候选，`spec.event_id` 才是抽出来的）。 */
function scriptFaceEvent(spec, room) {
  const events = (room && room.events) || [];
  const wanted = (spec && spec.event_id) || null;
  return events.find((event) => event.id === wanted) || null;
}

/** 一条事件后果的 chip 文案：**服务端渲染的那一句**（`effect.text`），前端不再拼。
 *
 *  ADR-044：名字（技能 / 遗物 / 房间）只有服务端拿得到，句子（「（史诗）技能 3 选一」/
 *  「关闭节点：黄巾前哨」）也归它——与 `disabled_reason` 同一条先例（原因文案只有一份，
 *  前端只印）。这里只留一条兜底：载荷缺 `text`（旧服务端 / 手剥过的载荷）时印
 *  「未知后果（kind）」，**绝不把英文 kind 直接露给玩家**。
 */
function scriptFaceEffectText(effect) {
  const value = effect || {};
  const text = String(value.text || "");
  if (text) return text;
  return `未知后果（${String(value.kind || "未知")}）`;
}

/** 带正负号的数值字段（chip 的「代价 / 收益」只看它们的符号）。 */
const SCRIPT_FACE_COST_KEYS = ["amount", "delta", "d_hp_max", "d_armor", "d_start_hand"];

/** 事件后果的「代价 / 收益」判形：**任一数值为负**或"断路"算代价，其余算收益。
 *
 *  只读 `option.effects` 里的数值符号，**不算账**（铜钱多少是服务端结算的事实）。
 *  ADR-044 起"凡是有正负的数值型，负数 = 朱色"：士气上限 −1 / 升级兵里的负增量也进代价色
 *  （旧版只认 coins / morale / troop_count / close_node，士气上限的负数会被画成绿色收益）。
 */
function scriptFaceEffectIsCost(effect) {
  const value = effect || {};
  if (value.kind === "close_node") return true;
  return SCRIPT_FACE_COST_KEYS.some((key) => Number(value[key]) < 0);
}

/** 事件选项的条件文案（与边条件**同一个**实现：`script-board.js:scriptGraphEdgeLabel`）。 */
function scriptFaceRequirementText(option) {
  return scriptGraphEdgeLabel({ requires: (option && option.requires) || {} });
}

/** 画事件面：事件全文 + 选项（条件与后果逐条写出来）。点选项 = 这一问的答案。
 *
 * `options.readOnly`（M8 票 09）：转化台开台之后「取消」回到这里只是**回看**——选项一律
 * 置灰、不接点击（服务端这一步已经是 ConvertSpec，再选一次选项会 400）。
 *
 * M8 票 14：条件读整份 `RunState` 的判据在服务端（`requirement_unmet_reason`），载荷把
 * 结论下发成每个选项的 `disabled` + `disabled_reason`；这里**只印**——前端不重算四个下限，
 * 原因文案也只有服务端那一份。
 */
function scriptFaceRenderEvent(spec, options) {
  const readOnly = Boolean(options && options.readOnly);
  const room = scriptLoadoutInnerRoom();
  const event = scriptFaceEvent(spec, room);
  const parts = scriptFaceClear();
  const title = $("script-face-title");
  if (title) title.textContent = (event && event.name) || spec.event_id || "事件";
  const meta = $("script-face-meta");
  if (meta) meta.textContent = (options && options.meta) || `事件 · 房间「${(room && room.name) || ""}」`;
  const text = $("script-face-text");
  if (text) {
    text.hidden = false;
    text.textContent = (event && event.text) || "";
  }
  if (!parts.list) return null;
  if (!event) {
    parts.list.appendChild(scriptNode("div", "script-face-row", "房间里没有这次抽出的事件。"));
    return null;
  }
  if (options && options.note) {
    const note = scriptNode("div", "script-face-note", options.note);
    note.setAttribute("data-readonly", "1");
    parts.list.appendChild(note);
  }
  (event.options || []).forEach((option, index) => {
    const row = scriptDataButton("script-face-row", { "data-option": index }, "");
    row.appendChild(scriptNode("span", "script-face-item", option.text || `选项 ${index + 1}`));
    const requires = scriptFaceRequirementText(option);
    // 条件（`flags` / `not_flags`）只**写出来**；四个下限的判定与灰显原因是服务端的值。
    if (requires) row.appendChild(scriptNode("span", "script-face-req", requires));
    // 票 14：`disabled` / `disabled_reason` 与结算校验同一个判据产出——只印，不判。
    const greyed = Boolean(option.disabled);
    const greyReason = String(option.disabled_reason || "");
    if (greyed) {
      row.setAttribute("data-disabled", "1");
      if (greyReason) row.appendChild(scriptNode("span", "script-face-req", greyReason));
    }
    for (const effect of option.effects || []) {
      /* 2026-12-02：后果分「代价 / 收益」两色 chip（负数 = 朱、其余 = 绿），文案不变。
         ADR-044：文案 = 服务端那一句（`effect.text`）；有 `details` 的（升级兵）挂悬浮说明。 */
      const isCost = scriptFaceEffectIsCost(effect);
      const details = Array.isArray(effect.details) ? effect.details : [];
      const note = scriptNode(
        "span",
        `event-chip ${isCost ? "is-cost" : "is-gain"}${details.length ? " has-detail" : ""}`,
        scriptFaceEffectText(effect),
      );
      note.setAttribute("data-effect", String(effect.kind || ""));
      if (details.length) {
        // 悬浮说明走 `skill-tip.js` 那一层的一条委托（宿主只带属性，不逐个挂监听）。
        // 不用原生 `title`：两个提示框会叠在一起，且原生框慢一拍、也不跟纸面主题。
        note.setAttribute("data-effect-detail", details.join("\n"));
      }
      // 票 06：**给技能 / 给遗物**的那条后果是浮层宿主（"事件后果行"这一面）；
      // 别的后果（铜钱 / 标签）没有 id，也就不带 `data-skill`。
      const granted = effect.kind === "grant_skill" ? effect.skill
        : effect.kind === "grant_relic" ? effect.relic : null;
      if (granted) note.setAttribute("data-skill", String(granted));
      row.appendChild(note);
    }
    if (readOnly || greyed) {
      row.disabled = true; // 回看面本来就点不动；条件不满足同样不接点击
      if (readOnly) row.setAttribute("data-readonly", "1");
    } else {
      row.addEventListener("click", () => scriptFaceChooseEvent(index));
    }
    parts.list.appendChild(row);
  });
  return null;
}

/* ------------------------------------------------------ 商店摊位（票 02 · 2026-12-03） */

/** 商店的单件购买队列：**串行**发（每件带回包后的新 revision），但 UI 不 await 它。
 *
 * 用户 2026-12-03：「每次购买之间不互相阻断（不要购买一次后，等待动画播完才能买下一次，
 * 关闭这个界面时，在飞的动效也不要清除，等他们自行播放完毕自己清除）」。故这里只有一条
 * 请求链，没有 `shopBusy` 闸；动效与请求各自独立（FX 层挂在 `document.body` 上）。
 */
let SCRIPT_SHOP_BUY_CHAIN = Promise.resolve();

/** 商店货架卡的可见性观察器宿主（重铺前要摘掉上一批）。 */
let SCRIPT_SHOP_FX_HOSTS = [];

/** 这一趟买过的东西（**显示用**：售罄章 / 货单划线；「收摊」结果窗也读它）。
 *
 * 服务端没有"售罄"字段：买到的技能 / 遗物必然变成「已拥有」，而商店库存本来就筛掉已拥有
 * ⇒ 货架上有"已拥有"的件只可能是这一趟买的（用户 2026-12-03：不提示已拥有，按售罄画）。
 */
function scriptShopBought() {
  const loot = scriptLoadoutState();
  if (!Array.isArray(loot.shopBought)) loot.shopBought = [];
  return loot.shopBought;
}

/** 在飞（已点、还没回包）的铜钱合计：显示判据用"服务端铜钱 − 在飞"。 */
function scriptShopPendingCoins(amount) {
  const loot = scriptLoadoutState();
  if (typeof amount === "number") loot.shopPendingCoins = Math.max(0, amount);
  return Number(loot.shopPendingCoins) || 0;
}

/** 现在"还能花"的铜钱：服务端数 − 在飞（连续点时后面的请求不会越界）。 */
function scriptShopCoinsLeft() {
  const run = scriptLoadoutRun() || {};
  return Math.max(0, (Number(run.coins) || 0) - scriptShopPendingCoins());
}

/** 背包还装得下吗：服务端空格数 − **在飞**的技能件数（连续点时不会把最后几格点爆）。 */
function scriptShopBackpackFull() {
  const loot = scriptLoadoutState();
  const free = scriptLoadoutSlots().filter((slot) => !slot).length;
  return free - (Number(loot.shopPendingSkills) || 0) <= 0;
}

/** 遗物栏还装得下吗（同上：未回包的遗物也算已占）。 */
function scriptShopRelicFull() {
  const loot = scriptLoadoutState();
  const left = SCRIPT_RELIC_SLOTS - scriptLoadoutRelics().length;
  return left - (Number(loot.shopPendingRelics) || 0) <= 0;
}

/** 一件东西是不是已经卖了（服务端已拥有，或本趟刚点过、回包还在路上）。 */
function scriptShopIsSold(itemId, kind) {
  const owned = kind === "relic" ? scriptOwnsRelic(itemId) : scriptOwnsSkill(itemId);
  return owned || scriptShopBought().indexOf(itemId) >= 0;
}

/** 一件东西此刻的显示态：`{row, price, sold, blocked, poor, label}`。
 *
 * 判据只读服务端：已拥有读 `run`，满包 / 满栏读棋盘体，钱够不够 = `run.coins − 在飞`
 * 与目录价比较（不做价格乘法）。
 */
function scriptShopItemState(itemId, kind) {
  const row = scriptItemRow(itemId);
  const sold = scriptShopIsSold(itemId, kind);
  const blocked = !sold && (kind === "skill" ? scriptShopBackpackFull() : scriptShopRelicFull());
  const price = row.price;
  const poor = !sold && !blocked && price !== null && price > scriptShopCoinsLeft();
  const label = sold
    ? "已售"
    : blocked
      ? (kind === "skill" ? "背包已满（买不了）" : "遗物栏已满（买不了）")
      : "购入";
  return { row, price, sold, blocked, poor, label };
}

/** 商店场景的收放：**与地图互斥**（原型 `mapStage.hidden = true`）。 */
function scriptShopSceneShow() {
  const stage = $("script-board-shop");
  const map = $("script-board-stage");
  if (stage) stage.hidden = false;
  if (map) map.hidden = true;
  return stage;
}

/** 收掉摊位、把地图放回来。`render:false` = 调用方紧接着会 `scriptBoardShow`（别画两遍）。 */
function scriptShopSceneHide(options) {
  const stage = $("script-board-shop");
  const map = $("script-board-stage");
  const wasOpen = Boolean(stage && stage.hidden === false);
  if (stage) stage.hidden = true;
  if (typeof scriptShopFloatHide === "function") scriptShopFloatHide();
  if (map && map.hidden) {
    map.hidden = false;
    if (wasOpen && (!options || options.render !== false)
      && typeof scriptBoardRender === "function") {
      // 地图隐藏期间 clientWidth 是 0：必须显形之后重画一次，纸的几何才不是 0。
      scriptBoardRender();
    }
  }
  return wasOpen;
}

/* ---- DOM 小工具（只认 children / classList：烟测垫片没有 querySelectorAll） ---- */

function scriptShopFind(node, predicate) {
  for (const child of Array.from((node && node.children) || [])) {
    if (predicate(child)) return child;
  }
  return null;
}

function scriptShopHasClass(node, name) {
  return Boolean(node && node.classList && node.classList.contains(name));
}

function scriptShopTagOf(goods) {
  return scriptShopFind(goods, (child) => scriptShopHasClass(child, "price-tag"));
}

function scriptShopCardOf(goods) {
  return scriptShopFind(goods, (child) => scriptShopHasClass(child, "skill-card"));
}

function scriptShopBodyOf(goods) {
  return scriptShopFind(goods, (child) => scriptShopHasClass(child, "rg-body"));
}

/** 顶栏铜钱牌（`[data-res="coins"]`）：铜钱飞行的落点（垫片没有属性选择器，按 children 走）。 */
function scriptShopCoinTarget() {
  const resbar = $("script-board-resbar");
  const queue = Array.from((resbar && resbar.children) || []);
  while (queue.length) {
    const el = queue.shift();
    if (el.getAttribute && el.getAttribute("data-res") === "coins") return el;
    if (el.children) queue.push(...Array.from(el.children));
  }
  return $("script-hud-coins");
}

/** 遗物图标（照原型 `proto.js:ICON_PATHS.relic` + `svg()`：64 viewBox / 3.2 笔画 / 圆头圆角）。 */
const SCRIPT_SHOP_RELIC_ICON = '<svg class="icon" viewBox="0 0 64 64" fill="none"'
  + ' stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"'
  + ' aria-hidden="true"><path d="M12 3l4 3h8l4-3v18H12z" /><path d="M12 8h16" />'
  + '<circle cx="20" cy="14" r="2.2" /></svg>';

/** 飘字（原型 `floatNumber`）：容器是棋盘画布，坐标相对画布左上。 */
function scriptShopFloatNumber(rect, text, cls, ttl) {
  const canvas = $("view-script-board");
  if (!canvas || !rect || typeof canvas.getBoundingClientRect !== "function") return null;
  const canvasRect = canvas.getBoundingClientRect();
  const el = document.createElement("div");
  el.className = `floating-num ${cls || ""}`;
  el.textContent = String(text);
  el.style.left = `${rect.left - canvasRect.left + rect.width / 2}px`;
  el.style.top = `${rect.top - canvasRect.top}px`;
  canvas.appendChild(el);
  window.setTimeout(() => {
    if (el.parentNode) el.parentNode.removeChild(el);
  }, ttl || 1300);
  return el;
}

/** 价签抖一下（原型 `.price-tag.shake`）。 */
function scriptShopShake(el) {
  if (!el || !el.classList) return null;
  el.classList.remove("shake");
  void el.offsetWidth;
  el.classList.add("shake");
  window.setTimeout(() => el.classList.remove("shake"), 420);
  return el;
}

/** 「买不了」的大号纸签：缺 X 文 / 满包共用同一张（印章那一格由 `.is-full` 换成「满」）。 */
function scriptShopShortfall(tag, text, isFull) {
  const rect = tag && typeof tag.getBoundingClientRect === "function"
    ? tag.getBoundingClientRect()
    : null;
  return scriptShopFloatNumber(
    rect, text, `is-minus is-short${isFull ? " is-full" : ""}`, 2100,
  );
}

/** 放大档 toast（原型 `.toast.is-big`）。 */
function scriptShopToast(text, color, big) {
  if (typeof scriptBoardToast === "function") return scriptBoardToast(text, color, big);
  return null;
}

/* ---- 货架 / 货单的铺与同步 ---- */

function scriptShopTagNode(itemId, index, kind, state) {
  const tag = scriptDataButton("price-tag", {
    "data-buy": index,
    "data-item-id": itemId,
    "data-kind": kind,
    "data-price": state.price === null ? "" : state.price,
    "data-full": state.blocked ? "1" : "0",
  }, "");
  if (kind === "skill") tag.appendChild(scriptNode("i", "", "铜钱"));
  tag.appendChild(scriptNode("b", "", state.price === null ? "" : String(state.price)));
  tag.appendChild(scriptNode("em", "", state.label));
  if (state.sold) {
    tag.disabled = true;
    tag.classList.add("is-bought");
  }
  if (state.blocked) tag.classList.add("is-full");
  if (state.poor) tag.classList.add("is-poor");
  if (!state.sold) {
    tag.addEventListener("click", () => {
      const goods = tag.parentNode;
      scriptShopBuy(itemId, kind, goods);
    });
  }
  return tag;
}

function scriptShopGoodsNode(itemId, index) {
  const state = scriptShopItemState(itemId, "skill");
  const goods = scriptNode("div", "goods", "");
  goods.setAttribute("data-goods", String(index));
  goods.setAttribute("data-item-id", itemId);
  goods.setAttribute("data-kind", "skill");
  if (state.sold) goods.classList.add("is-sold");
  /* 卡面走唯一那份 `skill-card.js:skillCardPaint`（与价值表 / 三选一 / 背包同一张）。 */
  const card = scriptDataButton("skill-card", {
    "data-skill": itemId,
    "data-item-id": itemId,
    "data-kind": "skill",
    "data-price": state.price === null ? "" : state.price,
  }, "");
  skillCardPaint(card, state.row, { kind: "skill" });
  if (!state.sold) card.addEventListener("click", () => scriptShopBuy(itemId, "skill", goods));
  goods.appendChild(card);
  goods.appendChild(scriptShopTagNode(itemId, index, "skill", state));
  goods.appendChild(scriptNode("div", "sold-stamp", "售罄"));
  return goods;
}

function scriptShopRelicNode(itemId, index) {
  const state = scriptShopItemState(itemId, "relic");
  const goods = scriptNode("div", "relic-good", "");
  goods.setAttribute("data-goods", String(index));
  goods.setAttribute("data-item-id", itemId);
  goods.setAttribute("data-kind", "relic");
  if (state.sold) goods.classList.add("is-sold");
  const icon = scriptNode("span", "rg-ico", "");
  icon.innerHTML = SCRIPT_SHOP_RELIC_ICON;
  goods.appendChild(icon);
  const body = scriptNode("span", "rg-body", "");
  body.appendChild(scriptNode("b", "", state.row.name));
  body.appendChild(scriptNode("span", "", state.sold ? "已售" : "遗物 · 每战开局生效"));
  goods.appendChild(body);
  goods.appendChild(scriptShopTagNode(itemId, index, "relic", state));
  goods.appendChild(scriptNode("div", "sold-stamp", "售罄"));
  return goods;
}

/** 「今日货单」：技能逐行（名字 + 已售 + 价）。脚注两句都去掉（用户 2026-12-03）。 */
function scriptShopRenderReceipt(skills) {
  const list = $("script-shop-receipt-list");
  if (!list) return null;
  list.innerHTML = "";
  for (const itemId of skills || []) {
    const state = scriptShopItemState(itemId, "skill");
    const row = scriptNode("div", "receipt-row", "");
    row.setAttribute("data-item-id", itemId);
    if (state.sold) row.classList.add("is-sold");
    const name = scriptNode("span", "r-name", state.row.name);
    if (state.sold) name.appendChild(scriptNode("span", "r-own", "已售"));
    row.appendChild(name);
    row.appendChild(scriptNode(
      "span", "r-price", state.price === null ? "" : `${state.price} 文`,
    ));
    list.appendChild(row);
  }
  return list;
}

/** 按当前棋盘体重铺状态（**不重建节点**：在飞的铜钱 / 彗星还指着这些元素）。 */
function scriptShopSyncStates() {
  for (const shelf of [$("script-shop-shelf"), $("script-shop-relic-shelf")]) {
    if (!shelf) continue;
    for (const goods of Array.from(shelf.children || [])) {
      const itemId = goods.getAttribute && goods.getAttribute("data-item-id");
      const kind = goods.getAttribute && goods.getAttribute("data-kind");
      if (!itemId || (kind !== "skill" && kind !== "relic")) continue;
      const state = scriptShopItemState(itemId, kind);
      goods.classList.toggle("is-sold", state.sold);
      const tag = scriptShopTagOf(goods);
      if (tag) {
        tag.classList.toggle("is-bought", state.sold);
        tag.classList.toggle("is-full", state.blocked);
        tag.classList.toggle("is-poor", state.poor);
        tag.setAttribute("data-full", state.blocked ? "1" : "0");
        tag.disabled = state.sold;
        const em = scriptShopFind(tag, (child) => String(child.tagName || "").toLowerCase() === "em");
        if (em) em.textContent = state.label;
      }
      if (kind === "relic") {
        const body = scriptShopBodyOf(goods);
        const note = body
          ? scriptShopFind(body, (child) => String(child.tagName || "").toLowerCase() === "span")
          : null;
        if (note) note.textContent = state.sold ? "已售" : "遗物 · 每战开局生效";
      }
    }
  }
  const shelf = $("script-shop-shelf");
  const skills = Array.from((shelf && shelf.children) || [])
    .map((goods) => goods.getAttribute && goods.getAttribute("data-item-id"))
    .filter(Boolean);
  scriptShopRenderReceipt(skills);
  const purse = $("script-shop-purse-val");
  if (purse) purse.textContent = String(scriptShopCoinsLeft());
  const coins = $("script-hud-coins");
  if (coins) coins.textContent = String(scriptShopCoinsLeft());
  return null;
}

/** 铺整座摊位：动态只有货架 / 遗物两排 / 货单 / 钱袋；装饰都在 `index.html` 里。 */
function scriptShopSceneRender(spec) {
  const stage = $("script-board-shop");
  const shelf = $("script-shop-shelf");
  const relicShelf = $("script-shop-relic-shelf");
  if (!stage || !shelf || !relicShelf) return null;
  const loot = scriptLoadoutState();
  const room = scriptLoadoutInnerRoom() || {};
  const stock = (spec && spec.stock) || { skills: [], relics: [] };
  const skills = (stock.skills || []).slice();
  const relics = (stock.relics || []).slice();
  for (const host of SCRIPT_SHOP_FX_HOSTS) skillCardUnmountFx(host);
  SCRIPT_SHOP_FX_HOSTS = [];
  shelf.innerHTML = "";
  relicShelf.innerHTML = "";
  skills.forEach((itemId, index) => {
    const goods = scriptShopGoodsNode(itemId, index);
    shelf.appendChild(goods);
    SCRIPT_SHOP_FX_HOSTS.push(goods);
    skillCardMountFx(goods, null);
  });
  relics.forEach((itemId, index) => {
    relicShelf.appendChild(scriptShopRelicNode(itemId, index));
  });
  const skillCount = $("script-shop-shelf-count");
  if (skillCount) skillCount.textContent = `${skills.length} 件 · 售完不补`;
  const relicCount = $("script-shop-relic-count");
  if (relicCount) relicCount.textContent = `${relics.length} 件 · 每战开局生效`;
  const hint = $("script-shop-hint");
  if (hint) hint.textContent = String(room.text || "");
  // 招牌固定「行商 · 篷车」（用户 2026-12-03 Q2），静态节点已在 index.html 里。
  scriptShopSyncStates();
  if (loot.shopCollapsed) {
    stage.hidden = true;
    const map = $("script-board-stage");
    if (map) map.hidden = false;
    scriptShopFloatShow();
  } else {
    scriptShopSceneShow();
    scriptShopFloatHide();
  }
  return stage;
}

/* ---- 购买（点一下立刻买；请求串行、动效不互阻） ---- */

function scriptShopEnqueue(itemId, kind, price) {
  const board = scriptLoadoutBoard();
  const runId = (board && board.run_id) || state.script.runId;
  if (!runId) return SCRIPT_SHOP_BUY_CHAIN;
  const dropPending = () => {
    const loot = scriptLoadoutState();
    if (kind === "skill") loot.shopPendingSkills = Math.max(0, loot.shopPendingSkills - 1);
    else loot.shopPendingRelics = Math.max(0, loot.shopPendingRelics - 1);
    scriptShopPendingCoins(Math.max(0, scriptShopPendingCoins() - price));
  };
  SCRIPT_SHOP_BUY_CHAIN = SCRIPT_SHOP_BUY_CHAIN
    .catch(() => null)
    .then(() => {
      const current = scriptLoadoutBoard();
      if (!current) return null;
      return post(`/api/script-runs/${encodeURIComponent(runId)}/purchase`, {
        expected_revision: current.revision,
        item: itemId,
      });
    })
    .then((body) => {
      if (body && body.board) {
        state.script.board = body.board;
        if (body.save && typeof scriptApplySave === "function") scriptApplySave(body.save);
        dropPending();
        scriptShopSyncStates();
      }
      return body;
    })
    .catch((error) => {
      const bought = scriptShopBought();
      const at = bought.indexOf(itemId);
      if (at >= 0) bought.splice(at, 1);
      dropPending();
      const payload = (error && error.body) || {};
      const reason = payload.reason || payload.error || (error && error.message)
        || "购买没落地";
      scriptShopToast(`购买没落地：${reason}`, "#a3311f", true);
      scriptShopSyncStates();
      // 409 / 旧棋盘：重取一次（下一件要按新 revision 发）。
      if (typeof scriptBoardRefresh === "function") scriptBoardRefresh();
      return null;
    });
  return SCRIPT_SHOP_BUY_CHAIN;
}

/** 点价签 / 卡片：本地只做显示判据；**动效立刻起、请求排进串行队列**（不等动画、不设闸）。 */
function scriptShopBuy(itemId, kind, goods) {
  const board = scriptLoadoutBoard();
  const loot = scriptLoadoutState();
  if (!board || !board.pending) return null;
  const state = scriptShopItemState(itemId, kind);
  const tag = scriptShopTagOf(goods);
  const row = state.row;
  if (row.price === null || state.sold) return null;
  if (state.blocked) {
    if (window.SgsShopSfx && window.SgsShopSfx.denied) window.SgsShopSfx.denied();
    scriptShopShortfall(tag, kind === "skill" ? "背包已满" : "遗物栏已满", true);
    return null;
  }
  const left = scriptShopCoinsLeft();
  if (state.poor || row.price > left) {
    const gap = Math.max(1, row.price - left);
    scriptShopShake(tag);
    if (window.SgsShopSfx && window.SgsShopSfx.denied) window.SgsShopSfx.denied();
    scriptShopShortfall(tag, `还差 ${gap} 文`, false);
    scriptShopToast(`铜钱不足 · 还差 ${gap} 文`, "#a3311f", true);
    return null;
  }
  // 立刻记成"已售"并起铜钱 / 彗星（原型 `buySkill` 的观感）；回包只负责把账刷成事实。
  scriptShopBought().push(itemId);
  scriptShopPendingCoins(scriptShopPendingCoins() + row.price);
  if (kind === "skill") loot.shopPendingSkills = (Number(loot.shopPendingSkills) || 0) + 1;
  else loot.shopPendingRelics = (Number(loot.shopPendingRelics) || 0) + 1;
  const tagRect = tag && typeof tag.getBoundingClientRect === "function"
    ? tag.getBoundingClientRect()
    : null;
  const target = scriptShopCoinTarget();
  if (window.SgsShopSfx && window.SgsShopSfx.tick) window.SgsShopSfx.tick();
  if (typeof SgsStreak !== "undefined" && SgsStreak && SgsStreak.flyCoins) {
    SgsStreak.flyCoins(tag, row.price, {
      to: target,
      onLand: () => {
        if (target && target.classList) {
          target.classList.add("is-landed");
          window.setTimeout(() => target.classList.remove("is-landed"), 600);
        }
        scriptShopFloatNumber(tagRect, `−${row.price}`, "is-minus", 1200);
      },
    });
  }
  if (window.SgsShopSfx && window.SgsShopSfx.coin) window.SgsShopSfx.coin(3);
  if (typeof SgsComet !== "undefined" && SgsComet) {
    const source = kind === "skill" ? scriptShopCardOf(goods) : tag;
    const to = kind === "skill" ? scriptStreakTarget() : $("script-hud-relic-grid");
    const done = () => {
      if (window.SgsShopSfx && window.SgsShopSfx.bag) window.SgsShopSfx.bag();
      if (window.SgsShopSfx && window.SgsShopSfx.chime) window.SgsShopSfx.chime();
      if (typeof scriptHudRender === "function") scriptHudRender();
      if (kind === "skill") {
        const run = scriptLoadoutRun() || {};
        const slots = (run.backpack && run.backpack.slots) || [];
        const at = slots.indexOf(itemId);
        scriptShopToast(
          `已收入背包 · ${row.name}${at >= 0 ? `（第 ${at + 1} 格）` : ""}`,
          "#c19a52",
        );
      } else {
        scriptShopToast(`遗物入手 · ${row.name}`, "#b8892f");
      }
    };
    if (source) {
      // 遗物**不传 row**：`SgsComet` 的残影卡是技能卡（没有名字的 row 会画一张空卡）；
      // 原型给遗物那一束的就是纯金色流光 `#e0b45a`。
      SgsComet.fly(source, to, {
        row: kind === "skill" ? row : null,
        color: kind === "relic" ? "#e0b45a" : undefined,
        onDone: done,
      });
    }
  }
  scriptShopSyncStates();
  // 兜底：光辉回调没能跑（没有 rAF / 中途换页）时，右栏也要在 1.4s 内刷成服务端的事实。
  window.setTimeout(() => {
    if (typeof scriptHudRender === "function") scriptHudRender();
  }, 1400);
  scriptShopEnqueue(itemId, kind, row.price);
  return null;
}

/* ---- 收起 / 展开 / 收摊 ---- */

/** 收起来时留的那枚「行商」木牌（挂在棋盘右下角，点一下把商店重新铺开）。 */
function scriptShopFloatShow() {
  const view = $("view-script-board");
  if (!view) return null;
  let el = $("script-shop-float");
  // 烟测垫片的 `getElementById` 对**没建过**的 id 会造一个空 div 兜底 ⇒ 这里必须按标签认，
  // 否则木牌永远不建（真浏览器里 `$()` 返回 null，这条判断两种宿主都成立）。
  if (!el || String(el.tagName || "").toUpperCase() !== "BUTTON") {
    el = document.createElement("button");
    el.type = "button";
    el.id = "script-shop-float";
    el.className = "script-shop-float";
    el.textContent = "行商";
    el.title = "展开商店";
    el.addEventListener("click", () => scriptShopExpand());
    view.appendChild(el);
  }
  el.hidden = false;
  return el;
}

function scriptShopFloatHide() {
  const el = $("script-shop-float");
  if (el) el.hidden = true;
  return null;
}

/** 棋盘重画 / 刷新之后：摊位收起着就把木牌摆回来。 */
function scriptShopFloatSync() {
  const stage = $("script-board-shop");
  const spec = scriptFlowSpec();
  const shopOpen = Boolean(spec && spec.kind === "shop" && stage && stage.hidden === false);
  if (shopOpen) return scriptShopFloatHide();
  if (spec && spec.kind === "shop" && stage && stage.hidden) return scriptShopFloatShow();
  return scriptShopFloatHide();
}

/** 收起商店：摊位藏起来（DOM 不销毁、在飞的动效不清）、地图显形、留木牌。 */
function scriptShopCollapse() {
  const loot = scriptLoadoutState();
  loot.shopCollapsed = true;
  if (window.SgsShopSfx && window.SgsShopSfx.paper) window.SgsShopSfx.paper();
  scriptShopSceneHide();
  return scriptShopFloatShow();
}

/** 展开商店：收木牌 → 显形摊位 → 按当前棋盘体重铺（钱袋 / 已售 / 满包都是最新）。 */
function scriptShopExpand() {
  const loot = scriptLoadoutState();
  loot.shopCollapsed = false;
  scriptShopFloatHide();
  const spec = scriptFlowSpec();
  if (!spec || spec.kind !== "shop") return null;
  if (window.SgsShopSfx && window.SgsShopSfx.paper) window.SgsShopSfx.paper();
  return scriptShopSceneRender(spec);
}

/** 收摊离开：**先等购买队列清空**（每件都落了账），再走既有 settle（空 purchases）。
 *
 * 回包到了由 `scriptSettleSubmit` 的 shop 分支直接回地图；整轮真的走完才落回结果窗。
 */
function scriptShopLeave() {
  const loot = scriptLoadoutState();
  SCRIPT_SHOP_BUY_CHAIN = SCRIPT_SHOP_BUY_CHAIN.catch(() => null).then(() => {
    const board = scriptLoadoutBoard();
    if (!board || !board.pending) return null;
    if (window.SgsShopSfx && window.SgsShopSfx.paper) window.SgsShopSfx.paper();
    loot.flow = {
      kind: "shop",
      spec: scriptFlowSpec(),
      // 收摊**不再买**任何东西：purchases 必须是空的（每件都已在点击时落账）。
      purchases: [],
      // 本趟买过的东西只给结果窗的货架划线用（`scriptSettleSoldShelf` 读它）。
      bought: scriptShopBought().slice(),
      catalog: scriptLoadoutCatalog(),
    };
    return scriptSettleSubmit(loot.flow);
  });
  return SCRIPT_SHOP_BUY_CHAIN;
}

/** 问号房：揭晓了哪个内层房间（进入即揭晓、结果已进档 ⇒ 重进/刷新都是同一行）。 */
function scriptFaceRenderReveal(spec) {
  const innerRoom = scriptLoadoutInnerRoom();
  const revealed = (spec && spec.revealed) || {};
  const innerSpec = revealed.spec || null;
  const parts = scriptFaceClear();
  const title = $("script-face-title");
  if (title) title.textContent = "问号房揭晓";
  const meta = $("script-face-meta");
  if (meta) meta.textContent = "进入即揭晓（已进存档，重进不重抽）";
  const text = $("script-face-text");
  if (text) {
    text.hidden = false;
    text.textContent = `揭晓：${scriptFaceKindLabel((innerRoom && innerRoom.kind) || (innerSpec && innerSpec.kind))}`
      + `「${(innerRoom && innerRoom.name) || revealed.room || "未知"}」`;
  }
  if (parts.list) {
    const row = scriptNode("div", "script-face-row", "");
    row.setAttribute("data-reveal", "1");
    row.setAttribute("data-room", String(revealed.room || ""));
    row.appendChild(scriptNode("span", "script-face-item", "按内层房间的流程走"));
    parts.list.appendChild(row);
  }
  if (parts.actions) {
    const go = scriptDataButton("primary", {}, "看看这个房间");
    go.addEventListener("click", () => scriptFaceRevealInner());
    parts.actions.appendChild(go);
  }
  return null;
}

/* ---------------------------------------------------- 转化台（M8 票 06 的 pending） */

/** 转化台的五条判定（spec §6）：**照服务端的顺序写**，界面不另立一套措辞。
 *
 * 结算是唯一判据（`settle._settle_convert` + `rewards.convert_target`）；这里是给玩家读的
 * 同一段规则，所以顺序 / 分支逐条对应，不做简化合并。文案里不用 Markdown（`textContent`
 * 原样印，星号会变成字面量）。
 */
const SCRIPT_CONVERT_RULES = [
  "三条「同势力」⇒ 从该势力已启用技能里抽一条（稀有度 ≥ 投入的最高档）。",
  "三条「同稀有度」⇒ 抽比它高一档的技能（不限势力）。",
  "两条都满足 ⇒ 两个都生效：同势力、且恰好高一档。",
  "都不齐全 / 池子空 ⇒ 折铜钱 floor(Σ 稀有度价 × 0.5) ~ floor(Σ × 1.25)（下限 1）。",
  "没有拥有者势力的技能（NPC / 装备 / 遗物）不可投入；被拿走的三条从背包里消失。",
];

/** 铜钱预览：`[floor(Σ×0.5), floor(Σ×1.25)]`，下限 1。
 *
 * Σ = 投入那三条在目录行里的价格之和（服务端 `_catalog_item`：技能价 = 它的稀有度价，
 * 与结算侧 `rewards._convert_price` 读的是同一张稀有度价表；前端**不查价表、不按稀有度乘价**，
 * 只把服务端下发的 `catalog[id].price` 加起来）。**只有这两步乘除住在前端**，因为三条投入是
 * 玩家在本地点的；常数 0.5 / 1.25 与取整口径逐字取自 spec §6.5（服务端 `convert_coin_range`
 * 同式），不另写一份档位表——真结算仍由服务端抽定因子，预览不会改变它。
 */
function scriptConvertCoinRange(picks) {
  const catalog = scriptLoadoutCatalog();
  const total = (picks || []).reduce((sum, skillId) => {
    const row = scriptItemRow(skillId, catalog);
    return sum + (Number.isInteger(row.price) ? row.price : 0);
  }, 0);
  return {
    total,
    min: Math.max(1, Math.floor(total / 2)),
    max: Math.max(1, Math.floor((total * 5) / 4)),
  };
}

/** 一条技能能不能投（**服务端**的判据，前端只做自动取数时的过滤）。
 *
 *  `_convert_picks` 的 `convert_pick_without_kingdom`：没有拥有者武将 ⇒ 没有势力 ⇒ 不可投入。
 *  目录行里就是 `owner` 为空（NPC / 装备 / 遗物技能）。这里不另立规则，只把这类条目从
 *  「自动取前三条」里跳过——原型演示数据里没有这种条目，本仓有（spec §6.1）。
 */
function scriptConvertEligible(row) {
  return Boolean(row && row.owner);
}

/** 三个槽里的三条（M8 票 37：照原型 `showConvert` 2427–2482 的 `state.bag.slice(0, 3)`）。
 *
 * 原型没有第二套选择器：它把背包前三格直接铺进槽里。本仓的「背包」是服务端下发的 24 格
 * （`run.backpack.slots`，第一行 4 格 = 出战），故同一件事 = **按格序取前三条**；唯一的数据
 * 接入差异是**跳过无势力技能**（原型演示数据里没有这种条目）——它们是服务端会拒的输入，
 * 自动填进去玩家既换不了、也没有选择器可改。取不到三条时槽位留空、转化键置灰。
 *
 * 优先级：本地已定的 `loot.convertPicks`（确认 / 取消窗口回来时不变）> `spec.picks`
 * （服务端暂存，票 06 的"续档不必重选"）> 自动取。
 */
function scriptConvertPicks(spec) {
  const loot = scriptLoadoutState();
  if (loot.convertPicks.length) return loot.convertPicks.slice(0, SCRIPT_CONVERT_PICK_COUNT);
  if (spec && Array.isArray(spec.picks) && spec.picks.length) {
    loot.convertPicks = spec.picks.slice(0, SCRIPT_CONVERT_PICK_COUNT);
    return loot.convertPicks.slice();
  }
  const catalog = scriptLoadoutCatalog();
  const picked = [];
  for (const skillId of scriptLoadoutSlots()) {
    if (picked.length >= SCRIPT_CONVERT_PICK_COUNT) break;
    if (!skillId) continue;
    if (!scriptConvertEligible(scriptItemRow(skillId, catalog))) continue;
    picked.push(skillId);
  }
  loot.convertPicks = picked.slice();
  return picked;
}

/** 一个投入槽：**原型** `makeCard(row, { tag: "div" })` 那一份真技能卡
 *  （`.convert-slot > .skill-card`，三行文字走技能价值表 / 背包同一个 `skillCardPaint`）。
 *
 *  原型槽不可点（它是"拿这三条去换"的展示），本仓同姿态：不接 click、不进出背包；空槽用
 *  原型 `.convert-slot.is-empty > .slot-empty-inner` 那块虚线。
 */
function scriptConvertSlot(index, skillId) {
  const slot = scriptNode("div", "convert-slot", "");
  slot.setAttribute("data-slot", String(index));
  if (!skillId) {
    slot.classList.add("is-empty");
    slot.appendChild(scriptNode("span", "slot-empty-inner", "空"));
    return slot;
  }
  const row = scriptItemRow(skillId);
  const card = scriptNode("div", "", "");
  // 第三行是服务端目录价（原型 `makeCard` 的那一行）；目录行缺价就不画。
  skillCardPaint(card, row, { kind: row.kind });
  // 悬停详情：票 06 的浮层只认宿主上的 `data-skill`（槽本身不是宿主）。
  card.setAttribute("data-skill", String(skillId));
  slot.appendChild(card);
  return slot;
}

/** 转化台那棵树里的节点：垫片没有 `querySelectorAll`，面又是现造的，按 children 走。 */
function scriptConvertFind(root, className) {
  if (!root) return null;
  for (let index = 0; index < root.children.length; index += 1) {
    const child = root.children[index];
    if (!child) continue;
    if (child.classList && child.classList.contains(className)) return child;
    const found = scriptConvertFind(child, className);
    if (found) return found;
  }
  return null;
}

/** 纸面（`#script-face-list` 的唯一子节点）。 */
function scriptConvertPaper() {
  const list = $("script-face-list");
  return (list && list.children[0]) || null;
}

/** 产物槽（`.convert-result`）：三束投入彗星的落点、产物那一束的起点（用户 2026-12-03
 *  验收第二轮）。 */
function scriptConvertResultNode() {
  return scriptConvertFind(scriptConvertPaper(), "convert-result");
}

/** 三张投入卡（`.convert-slot > .skill-card`）：每束彗星的起点。 */
function scriptConvertSlotCards() {
  const slots = scriptConvertFind(scriptConvertPaper(), "convert-slots");
  const cards = [];
  if (!slots) return cards;
  for (let index = 0; index < slots.children.length; index += 1) {
    const slot = slots.children[index];
    if (!slot.classList || !slot.classList.contains("convert-slot")) continue;
    const card = slot.children[0];
    if (card && card.classList && card.classList.contains("skill-card")) cards.push(card);
  }
  return cards;
}

/** 纸面动作区的两颗键（提交期间一起锁住，防重复结算）。 */
function scriptConvertActionButtons() {
  const bar = scriptConvertFind(scriptConvertPaper(), "convert-actions");
  const buttons = [];
  if (!bar) return buttons;
  for (let index = 0; index < bar.children.length; index += 1) buttons.push(bar.children[index]);
  return buttons;
}

/** 产物槽揭晓：把「？」换成**产物技能卡**——与三张投入卡同一个 `skillCardPaint` /
 *  同一份卡面 UI（稀有度材质 / 炫彩 / 名字 / 拥有者 / 服务端价），用户 2026-12-03 验收第三轮。
 *
 *  `is-got` 让产物槽的虚线外框让位给卡自己的稀有度边框；卡片尺寸与投入卡一致
 *  （`--card-w` × `--card-h`），三张投入卡与产物卡在同一条线上。
 */
function scriptConvertRevealProduct(skillId, catalog) {
  const result = scriptConvertResultNode();
  if (!result || !skillId) return null;
  while (result.children.length) result.removeChild(result.children[0]);
  const row = scriptItemRow(skillId, catalog);
  const card = scriptNode("div", "", "");
  skillCardPaint(card, row, { kind: row.kind });
  card.setAttribute("data-skill", String(skillId));
  result.appendChild(card);
  result.classList.add("is-got");
  return card;
}

/** 画转化台：**照原型 `proto.js:showConvert` 2427–2482 的 markup 整段搬**。
 *
 * 一张 `.convert-paper`（含右上 `.room-seal` 的「化」）里依次是：`.convert-kicker` / 标题 /
 * `.convert-slots`（3 张真技能卡 + `.convert-arrow` + `.convert-result` 的「？」）/
 * `.convert-rules`（**本仓那五条**，与引擎 `settle` / ADR-036 同一口径；原型那五条写的是旧
 * 机制，见票 37「追加要问的一条」）/ `.convert-range`（`scriptConvertCoinRange`）/
 * `.convert-actions`（`取消（回地图）` + `投入并转化`）。
 *
 * 外壳没换：它还是节点面那块 `#script-face`（住在唯一那扇面板窗里），CSS 用
 * `:has(#script-face[data-face="convert"])` 让 `.pw` 让位 —— 与背包 / 三选一两条纸窗同一条路，
 * 不新造第二套壳。数据接入只有 `scriptConvertPicks` 那一处（自动取背包前三格）。
 */
function scriptFaceRenderConvert(spec) {
  const parts = scriptFaceClear();
  const picks = scriptConvertPicks(spec);
  if (!parts.list) return null;

  const paper = scriptNode("div", "convert-paper", "");
  paper.appendChild(scriptNode("span", "room-seal", "化"));
  paper.appendChild(scriptNode("div", "convert-kicker", "转化台 · 三换一"));
  paper.appendChild(scriptNode("h2", "", "投三条技能，换一条未知"));

  const slots = scriptNode("div", "convert-slots", "");
  for (let index = 0; index < SCRIPT_CONVERT_PICK_COUNT; index += 1) {
    slots.appendChild(scriptConvertSlot(index, picks[index] || null));
  }
  slots.appendChild(scriptNode("span", "convert-arrow", "→"));
  const result = scriptNode("div", "convert-result", "");
  result.appendChild(scriptNode("span", "q", "？"));
  slots.appendChild(result);
  paper.appendChild(slots);

  const rules = scriptNode("ul", "convert-rules", "");
  for (const rule of SCRIPT_CONVERT_RULES) rules.appendChild(scriptNode("li", "", rule));
  paper.appendChild(rules);

  const preview = scriptConvertCoinRange(picks);
  const range = scriptNode("div", "convert-range", `预计得铜钱 ${preview.min} ~ ${preview.max} 文`);
  range.setAttribute("data-min", String(preview.min));
  range.setAttribute("data-max", String(preview.max));
  range.setAttribute("data-total", String(preview.total));
  paper.appendChild(range);

  const actions = scriptNode("div", "convert-actions", "");
  const cancel = scriptNode("button", "btn-ghost", "取消（回地图）");
  cancel.type = "button";
  cancel.id = "convert-cancel";
  cancel.setAttribute("data-convert-abandon", "1");
  cancel.addEventListener("click", () => scriptConvertAbandon());
  actions.appendChild(cancel);
  const go = scriptNode("button", "btn-primary", "投入并转化");
  go.type = "button";
  go.id = "convert-go";
  go.setAttribute("data-convert-confirm", "1");
  go.disabled = picks.length !== SCRIPT_CONVERT_PICK_COUNT;
  go.addEventListener("click", () => scriptConvertConfirm());
  actions.appendChild(go);
  paper.appendChild(actions);

  parts.list.appendChild(paper);
  // 史诗 / 传说的可见性闸门：卡是槽的子节点（`.convert-slot > .skill-card`），逐槽装。
  if (typeof skillCardMountFx === "function") {
    for (const slot of slots.children) skillCardMountFx(slot, null);
  }
  return null;
}

/** 选中里有出战槽的技能 ⇒ 二次确认（spec §6：数据层不拦，界面必须问一句）。
 *
 * 确认之后这一拍才 `POST …/settle {picks}`；「取消」只关这扇窗、回到转化台（选择保留）。
 */
function scriptConvertConfirm() {
  const loot = scriptLoadoutState();
  const picks = loot.convertPicks.slice(0, SCRIPT_CONVERT_PICK_COUNT);
  if (picks.length !== SCRIPT_CONVERT_PICK_COUNT) return null;
  const equipped = scriptLoadoutEquipped();
  const slots = scriptLoadoutSlots();
  const onBattle = picks.filter((skillId) => slots.some(
    (slotId, slotIndex) => slotId === skillId && equipped.indexOf(slotIndex) >= 0,
  ));
  if (!onBattle.length) return scriptConvertSubmit();
  const body = [];
  for (const skillId of onBattle) {
    const row = scriptItemRow(skillId);
    const item = scriptNode("div", "script-face-row", "");
    item.setAttribute("data-skill", skillId);
    item.setAttribute("data-equipped", "1");
    item.appendChild(scriptNode("span", "script-face-item", row.name));
    item.appendChild(scriptNode("span", "script-face-note", "出战中"));
    body.push(item);
  }
  restashBoardWindows(true);
  return scriptConfirm({
    kind: "convert-confirm",
    dialog: "convert-confirm",
    // 用户 2026-12-03 验收第二轮：这扇确认窗吃**同款纸壳**（与三选一 / 遗物 / 结算结果
    // 一个档；R = 640×392dsu），不另造第二套壳。
    size: "R",
    // 有「取消」语义（回到转化台、选择保留）⇒ 显式可关。
    dismissible: true,
    title: "确认投入出战技能？",
    text: "出战槽里的技能会被拿走（这一场之后不再随你出战）。",
    body,
    actions: [
      {
        label: "确认投入",
        primary: true,
        run: () => {
          scriptCloseConfirm();
          // 确认窗借的是同一扇单槽位窗：关掉之后先把转化台铺回来 —— 三张投入卡要在
          // 画面上，才有"各自卡位 → 产物槽"的彗星起飞点（用户 2026-12-03 验收第二轮）。
          scriptFaceRender();
          return scriptConvertSubmit();
        },
      },
      {
        label: "取消",
        ghost: true,
        run: () => {
          scriptCloseConfirm();
          return scriptFaceRender();
        },
      },
    ],
  });
}

/** 三条投入各自从自己的卡位飞向产物槽（用户 2026-12-03 验收第二轮）。
 *
 * 只做表现：三束彗星错开 90ms，落点是 `.convert-result`；缺 `SgsComet` / 拿不到 rect 时
 * 直接跳过（`fx-comet.js` 自己会回调，不影响结算）。**不等它们**：请求同时发；回包里
 * `scriptConvertFinish` 按固定计时等这三束落定，再放产物那一束。
 */
function scriptConvertInvestFlight(picks) {
  if (typeof SgsComet === "undefined" || !SgsComet) return null;
  const cards = scriptConvertSlotCards();
  const result = scriptConvertResultNode();
  if (!cards.length || !result) return null;
  const catalog = scriptLoadoutCatalog();
  cards.forEach((card, index) => {
    const skillId = (picks || [])[index];
    if (!skillId) return;
    window.setTimeout(() => {
      SgsComet.fly(card, result, { row: scriptItemRow(skillId, catalog) });
    }, index * 90);
  });
  return null;
}

/** 提交转化：`POST …/settle {expected_revision, picks}`（结算端点自己判产物 / 铜钱）。 */
function scriptConvertSubmit() {
  const loot = scriptLoadoutState();
  const picks = loot.convertPicks.slice(0, SCRIPT_CONVERT_PICK_COUNT);
  if (picks.length !== SCRIPT_CONVERT_PICK_COUNT) return null;
  loot.flow = {
    kind: "convert",
    spec: scriptFlowSpec(),
    picks,
    catalog: scriptLoadoutCatalog(),
    // 三束投入彗星的起飞时刻：回包那边据此等它们落定（固定计时，不依赖 rAF）。
    investAt: Date.now(),
  };
  // 动画期间两颗键一起锁住：重复提交会拿着旧 revision 打第二次 settle。
  for (const button of scriptConvertActionButtons()) button.disabled = true;
  scriptConvertInvestFlight(picks);
  return scriptSettleSubmit(loot.flow);
}

/** 「投入并转化」的回包收尾（用户 2026-12-03 验收第二轮）：**产物从产物槽飞进背包**，
 *  落定之后才铺「结算结果」那一扇。
 *
 * 顺序：三条投入的彗星已在 `scriptConvertSubmit` 起飞（各自卡位 → 产物槽）⇒ 回包到了先等
 * 它们落定（固定计时，不依赖 rAF）⇒ 产物是技能就从 `.convert-result` 飞向麻布包 ⇒ 落定
 * 才 `scriptSettleShowResult`。折铜钱（`got` 空 / `amount > 0`）没有产物可飞，等完投入那
 * 三束就直接铺结果窗。回包的棋盘体先存着，产物落定那一帧再刷右栏（与其它入包流光同口径）。
 */
function scriptConvertFinish(response, flow) {
  const events = (response && response.events) || [];
  const converted = events.find((event) => event.kind === "converted") || null;
  const board = (response && response.board) || null;
  // 产物的目录行要读**回包那份**棋盘体：产物刚进背包，旧棋盘体的 catalog 里还没有它
  // （目录只覆盖"这一屏真的会显示的那些 id"）。回包里没有就退回旧表（原样印 id）。
  const catalog = (board && board.catalog) || scriptLoadoutCatalog();
  const product = converted && converted.got && !(Number(converted.amount) || 0)
    ? converted.got
    : null;
  let opened = false;
  const open = () => {
    if (opened) return null;
    opened = true;
    return scriptSettleShowResult(response, flow);
  };
  const wait = Math.max(0, SCRIPT_CONVERT_FLIGHT_MS - (Date.now() - (flow.investAt || 0)));
  window.setTimeout(() => {
    if (!product) {
      open();
      return;
    }
    const result = scriptConvertResultNode();
    if (!result) {
      open();
      return;
    }
    // 产物槽先揭晓成**产物技能卡**（与三张投入卡同一份卡面 UI），再从这张卡起飞。
    scriptConvertRevealProduct(product, catalog);
    if (typeof SgsComet === "undefined" || !SgsComet) {
      open();
      return;
    }
    // 兜底：彗星万一没回调（画到一半的异常 / 页面被节流），也要把结果窗铺出来。
    window.setTimeout(open, SCRIPT_CONVERT_PRODUCT_TIMEOUT_MS);
    SgsComet.fly(result, scriptStreakTarget(), {
      row: scriptItemRow(product, catalog),
      onDone: () => {
        // 产物落定这一刻才刷右栏；过期棋盘体由 `scriptRailBoardApply` 的 run_id / revision 挡住。
        if (board) scriptRailBoardApply(board);
        open();
      },
    });
  }, wait);
  return null;
}

/** 「取消（回地图）」= **放弃**（票 36 的 `SettleOrder.abandon`；用户 2026-12-03 追加裁定 1）。
 *
 * 原型 `#convert-cancel` 直接 `backToMap()`：不弹第二条确认、也不铺「结算结果」面。本仓走
 * 同一条路——一条 `POST …/settle {abandon: true}`，服务端按票 36 的语义把节点走完
 * （`completed` / 房间 `on_clear` / 大节推进；背包一格不动、不发 `SkillsConverted`），
 * 回包里棋盘体到了就 `scriptBoardShow` **回大节网格**。
 *
 * `abandon` 压过 picks（票 36 的引擎口径）：玩家先看到三条自动投入、再改主意不是坏输入。
 */
function scriptConvertAbandon() {
  const loot = scriptLoadoutState();
  loot.flow = {
    kind: "convert",
    spec: scriptFlowSpec(),
    abandon: true,
    catalog: scriptLoadoutCatalog(),
  };
  return scriptSettleSubmit(loot.flow);
}

/** 一场战斗的简报（座位 / 敌人 / 胜负 / 副本全局技能 / 房间奖励）铺成 `.script-face-row`。
 *
 *  用户 2026-12-03 裁定：悬停纸签照原型 `.node-card` 只留五行（类型 / 名字 / flavor / 敌人 /
 *  状态），装不下的整份简报搬到**这一面**。行文案的唯一出处是
 *  `script-board.js:scriptBoardBattleBrief`（这里只负责铺行，别写第二份）。
 */
function scriptFaceBriefBattle(list, room, spec) {
  if (!list) return null;
  for (const text of scriptBoardBattleBrief(room, spec)) {
    list.appendChild(scriptNode("div", "script-face-row", text));
  }
  return null;
}

/** 战斗（含揭晓出来的战斗房）：这一场在牌桌上打，结算 = 三选一的流程。
 *
 * 续档 / 刷新之后棋盘体**没有** `session_id`（会话 id 不进档，票 04 §4）：这时先给一个
 * "重开这一场"的入口——重进同一节点不重抽 `spec`、只换一个新会话（票 19），打完再结算。
 *
 * M8 票 16：**事件内战斗**（中间态的 `spec.node_room` 非空，票 12 的续跑点）没有房间战那套
 * 「结算（三选一）」——整场打完从牌桌直接回事件续跑 / 按战斗房结算。故这里对中间态永远只给
 * 「重开这一场」：会话可能已在内存里（刚开打就换牌桌），也可能已经没了（刷新），重进同一节点
 * 都是"不重抽、换一个新会话"同一条路。
 */
function scriptFaceRenderBattle(spec) {
  const room = scriptLoadoutInnerRoom();
  const board = scriptLoadoutBoard();
  const parts = scriptFaceClear();
  const inner = Boolean(spec && spec.node_room);
  const title = $("script-face-title");
  if (title) title.textContent = (room && room.name) || "战斗";
  const meta = $("script-face-meta");
  if (meta) meta.textContent = `战斗${room && room.is_boss ? " · Boss" : ""} · 在牌桌上打`;
  /* 简报先铺：两个分支（已开好会话 / 还没开）都要能看到自己打的是什么。 */
  scriptFaceBriefBattle(parts.list, room, spec);
  const text = $("script-face-text");
  if (!inner && board && board.session_id) {
    if (text) {
      text.hidden = false;
      text.textContent = "这一场已经在牌桌上开好了；打完回棋盘，这里按服务端判的胜负结算。";
    }
    const go = scriptDataButton("primary", {}, "结算（三选一）");
    go.addEventListener("click", () => scriptSettleOpenBattle());
    parts.actions.appendChild(go);
    return null;
  }
  if (text) {
    text.hidden = false;
    text.textContent = inner
      ? "这一场是事件里的战斗：打完从牌桌回棋盘，事件续跑 / 按战斗房结算，不在这里选奖励。"
      : "这一场还没开到牌桌上（续档 / 刷新后会话就没了）：先重开这一场（不重抽），打完再结算。";
  }
  const reopen = scriptDataButton("primary", {}, "重开这一场");
  reopen.addEventListener("click", () => scriptFaceReopenBattle());
  parts.actions.appendChild(reopen);
  return null;
}

/** 重开待结算的战斗：重进**同一个**节点（服务端不重抽 `spec`、换一个新会话）。
 *
 *  票 03 B2：**先关窗再请求**。旧版把"收窗"押在成功路径上（`scriptBoardEnterNodeApply`
 *  → 面重画 → 开窗 / 换牌桌），失败时窗还开着、`dismissible` 又是关的 ⇒ 卡在弹窗上。
 *  现在窗先关掉：成功就换到牌桌（`scriptBoardEnterNode` 的既有收尾），失败只剩地图 +
 *  一句 toast（纸面提示本身就是可关的），用户还能再点一次当前节点重开。
 */
function scriptFaceReopenBattle() {
  const node = scriptLoadoutPendingNode();
  if (!node) return null;
  if (typeof scriptBoardWindowClose === "function") scriptBoardWindowClose();
  return scriptBoardEnterNode(node);
}

/** 技能 **X 选一**挂起时的面（M8 票 30；票 33 起 X 由 `pick_skill.count` 决定）：
 *  候选已在 `pending.spec` 里，点开就是战斗奖励那张卡。
 *
 * 与战斗奖励卡**同一份入料**（`candidates` + 目录行），故这里不复刻候选 / 卡面，只给入口；
 * 结算回包里若已经带着 `PickSpec`（刚选完事件选项），`scriptSettleSubmit` 会直接弹卡，
 * 不必先回到这块面。续档 / 刷新之后这里就是重新打开那张卡的入口。文案说「N 选一」，
 * N = 服务端抽好的候选张数（1 张 = 同一张卡、只有一个按钮）。
 */
function scriptFaceRenderPick(spec) {
  const room = scriptLoadoutInnerRoom();
  const parts = scriptFaceClear();
  const count = ((spec || {}).candidates || []).length;
  const title = $("script-face-title");
  if (title) title.textContent = `${count} 选一`;
  const meta = $("script-face-meta");
  if (meta) meta.textContent = (room && room.name) || "事件";
  const text = $("script-face-text");
  if (text) {
    text.hidden = false;
    text.textContent = count === 1
      ? "只有这一条候选：点它直接进背包（沿用战斗奖励那张卡）；选完继续这个事件的后果。"
      : `挑一条技能进背包（沿用战斗奖励那张 ${count} 选一卡）；选完继续这个事件的后果。`;
  }
  const go = scriptDataButton("primary", {}, `打开 ${count} 选一`);
  go.addEventListener("click", () => scriptSettleOpenPick(spec));
  parts.actions.appendChild(go);
  return null;
}

/** 画当前节点的面（判据是 `pending.spec`；问号房先揭晓再按内层走）。
 *
 * ui-one-screen 票 05 起它还管**窗的开关**：有 `pending.spec` ⇒ 这块面住在 M 窗里
 * （`script-board.js:scriptBoardFaceWindowOpen`，进入节点就开）；`pending` 落了 ⇒ 收窗、
 * 两块内容回寄存格。这里只是"谁该在窗里"的唯一裁决点——窗壳与单槽位归 `panel-window.js`。
 */
function scriptFaceRender() {
  const face = $("script-face");
  const spec = scriptLoadoutSpec();
  if (!face) return null;
  // 先收回寄存格再画：窗里那块若被别的模态顶掉过，会变成游离节点（id 查不到 ⇒ 渲染静默失效）。
  if (typeof restashBoardWindows === "function") restashBoardWindows();
  // 票 06：面的行重铺之后浮层不能还挂着旧宿主的内容（`restashBoardWindows` 已经收过一次，
  // 这里再收一次是为了"面的行被原地重画"那条路——收是幂等的）。
  if (typeof skillTipHide === "function") skillTipHide();
  if (!spec) {
    scriptShopSceneHide();
    face.hidden = true;
    face.removeAttribute("data-face");
    scriptFaceClear();
    if (typeof scriptBoardWindowKind === "function" && scriptBoardWindowKind() === "script-face") {
      panelClose();
    }
    if (typeof restashBoardWindows === "function") restashBoardWindows();
    return null;
  }
  const loot = scriptLoadoutState();
  const innerKind = scriptFlowKind(spec);
  /* 剧本商店票 02：商店是**场景**，不是窗——左区整屏摊位 + 右栏常驻（右侧战备栏不动）。
     `pending` 是一个揭晓前的问号房时先走揭晓面；揭晓之后按内层走。 */
  const shopScene = innerKind === "shop" && !(spec.kind === "unknown" && !loot.revealOpen);
  if (shopScene) {
    if (typeof scriptBoardWindowClose === "function") scriptBoardWindowClose();
    face.hidden = true;
    face.removeAttribute("data-face");
    scriptFaceClear();
    scriptShopSceneRender(scriptFlowSpec(spec));
    return null;
  }
  scriptShopSceneHide();
  face.hidden = false;
  face.setAttribute("data-face", spec.kind === "unknown" && !loot.revealOpen
    ? "reveal"
    : String(innerKind || spec.kind));
  if (spec.kind === "unknown" && !loot.revealOpen) scriptFaceRenderReveal(spec);
  else if (innerKind === "event") scriptFaceRenderEvent(scriptFlowSpec(spec));
  else if (innerKind === "convert") scriptFaceRenderConvert(scriptFlowSpec(spec));
  else if (innerKind === "battle") scriptFaceRenderBattle(scriptFlowSpec(spec));
  else if (innerKind === "pick") scriptFaceRenderPick(scriptFlowSpec(spec));
  // 内容画好之后再开窗（进节点即开；换成另一块面时窗里的内容已经是最新的）。
  if (typeof scriptBoardFaceWindowOpen === "function") scriptBoardFaceWindowOpen();
  return null;
}

/** 揭晓面 → 内层面（"按内层房间的流程走"）。 */
function scriptFaceRevealInner() {
  scriptLoadoutState().revealOpen = true;
  return scriptFaceRender();
}

/* ------------------------------------------------------------ 事件 / 商店动作 */

/** 选一个事件选项 = 这一问的答案（`POST …/settle {option}`），随后出结果弹窗。
 *
 * M8 票 09 / 票 37：开台前**不再记事件 id**（「取消」回看事件选项那一面随票 37 退役）。
 * 事件效果 `open_convert` 之后服务端的 `pending.spec` 已是 ConvertSpec，转化台的出口是
 * 「取消（回地图）」= 放弃（票 36 的 `abandon`），不在前端回滚任何服务端状态。
 */
function scriptFaceChooseEvent(index) {
  const flow = scriptLoadoutState();
  const eventSpec = scriptFlowSpec();
  /* 2026-12-02：棋盘体不回显 `run.reach`，这里把**刚选的那条选项**里的 open_reach
     scope 记成一次表现层提示（进下一个节点就清掉）。刷新后没有提示 ⇒ 不画雾，不猜。
     **选项的真源是房间里的那条事件**（`room.events[event_id].options`）：载荷的
     `pending.spec` 只有 `{kind, event_id}`，没有 options——事件面自己也是走
     `scriptFaceEvent(spec, room)` 拿的（2026-12-03 实机踩到：读 `eventSpec.options`
     永远读空 ⇒ 提示从没记上 ⇒ 大雾/指路的特效一次都没播过）。 */
  const room = scriptLoadoutInnerRoom();
  const drawn = scriptFaceEvent(eventSpec, room);
  const option = (((drawn && drawn.options) || (eventSpec && eventSpec.options)) || [])[index] || {};
  const reach = (option.effects || []).find((effect) => effect.kind === "open_reach") || null;
  const board = state.script && state.script.board;
  const pending = board && board.pending;
  state.script.reachHint = reach
    ? { scope: String(reach.scope || "all"), from: pending ? String(pending.node_id || "") : "" }
    : null;
  flow.convertPicks = [];
  // 新的一次选项选择 = 新的结算链：上一链攒下的中间回执不再属于它（ADR-044）。
  scriptSettleClearCarry();
  flow.flow = {
    kind: "event",
    spec: eventSpec,
    option: index,
    catalog: scriptLoadoutCatalog(),
  };
  return scriptSettleSubmit(flow.flow);
}

/* ------------------------------------------------------------ 结算流程（弹窗） */

/** 弹窗正文的一个区块（Boss 自动失去那一段；**没有按钮** = 不是选项）。 */
function scriptLoseBlock() {
  const skills = scriptLoadoutEquippedSkills();
  const box = scriptNode("div", "script-lose", "");
  box.setAttribute("data-auto", "1");
  box.appendChild(scriptNode("div", "", "已自动失去本场 4 条出战技能（规则效果，无需确认）"));
  box.appendChild(scriptNode(
    "div", "dim",
    skills.length
      ? `失去：${skills.map((skillId) => scriptItemRow(skillId).name).join("、")}`
      : "（出战槽是空的，没有可失去的技能）",
  ));
  return box;
}

/** 开一次三选一：Boss 房的第一轮弹窗**顶格**写"已自动失去 4 条"（自动、无确认）。 */
function scriptSettleOpenBattle() {
  const spec = scriptFlowSpec();
  if (!spec || spec.kind !== "battle") return null;
  const room = scriptLoadoutInnerRoom();
  const loot = scriptLoadoutState();
  loot.flow = {
    kind: "battle",
    spec,
    room,
    boss: Boolean(room && room.is_boss),
    // Boss 的「失去 4 条」先单独一扇窗（`scriptSettleLoseDialog`）；说完才进选卡。
    loseShown: false,
    rounds: (spec.rewards || []).map((round) => (round || []).slice()),
    picks: [],
    round: 0,
    stage: "pick",
    catalog: scriptLoadoutCatalog(),
  };
  return scriptSettleNextStage();
}

/** 打开一次技能 **X 选一**（M8 票 30；票 33 起 X = `pick_skill.count`）：**沿用战斗奖励那张
 * 卡**——同一份 `rounds` / 候选行 / `scriptSettlePickDialog`，只是这里必须挑一条（没有
 * 「放弃」那颗键）。
 *
 * 候选由服务端在打开 `PickSpec` 那一步从 `script.reward:<节点>` 子流抽定并进档（张数 =
 * 那条效果的 `count`），前端不抽签；选完的 `picks` 走 `POST …/settle`，服务端把技能进包
 * （满包折价）并续跑选项剩余效果。
 */
function scriptSettleOpenPick(spec) {
  const source = spec || scriptFlowSpec();
  if (!source || source.kind !== "pick") return null;
  const loot = scriptLoadoutState();
  loot.flow = {
    kind: "pick",
    spec: source,
    room: scriptLoadoutInnerRoom(),
    rounds: [(source.candidates || []).slice()],
    picks: [],
    round: 0,
    stage: "pick",
    catalog: scriptLoadoutCatalog(),
  };
  return scriptSettleNextStage();
}

/** 窗头标题（**照原型 `proto.js:openReward` 1547**：`windowHead("赏", "战后 · 技能奖励", …)`）。
 *
 * 战斗奖励那张纸照原型写「战后 · 技能奖励」；技能 **X 选一**（M8 票 30 / 33）不是战后发的，
 * 原型没有这一面 ⇒ 标题保留本仓那句「N 选一」（N = 候选行数；N = 1 时明说"直接拿这一条"，
 * 流程不变、仍点一下）。这一类引擎内容见 `parity.md` §7 ①。
 */
function scriptPickDialogTitle(flow, candidates) {
  if (flow.kind !== "pick") return "战后 · 技能奖励";
  const count = (candidates || []).length;
  if (!count) return "0 选一 · 候选池空";
  return count === 1 ? "1 选一 · 直接拿这一条" : `${count} 选一 · 挑一条技能`;
}

/** 窗头副题（原型 1547 = `${rows.length} 张候选 · 悬停看全文`）。
 *
 * 本仓的战斗奖励**可以有多轮**（原型只有一轮）⇒ 轮次追加在同一个副题里，只在多于一轮时出现。
 */
function scriptPickDialogSub(flow, candidates) {
  const parts = [`${(candidates || []).length} 张候选 · 悬停看全文`];
  if ((flow.rounds || []).length > 1) parts.push(`第 ${flow.round + 1}/${flow.rounds.length} 轮`);
  return parts.join(" · ");
}

/** 上一扇三选一窗装过闸门的那几列：重开一轮时先摘掉它们的观察器（卡是现造的，旧容器不会自己回收）。 */
let SCRIPT_PICK_FX_HOSTS = [];

/** 候选行（原型 `openReward` 1542–1551）：一列一个 `.reward-item` =「候选 N」+ 那张卡。 */
function scriptPickRewardRow(candidates, full, catalog) {
  for (const host of SCRIPT_PICK_FX_HOSTS) skillCardUnmountFx(host);
  SCRIPT_PICK_FX_HOSTS = [];
  const list = scriptNode("div", "reward-row script-pick-list", "");
  // 张数只写进 `data-count`：**不**按张数换窗的档位（用户 2026-12-01 第三轮）。
  list.setAttribute("data-count", String(candidates.length));
  candidates.forEach((skillId, index) => {
    const item = scriptNode("div", "reward-item", "");
    item.appendChild(scriptNode("span", "reward-label", `候选 ${index + 1}`));
    const row = scriptItemRow(skillId, catalog);
    const card = scriptDataButton("script-pick", {
      "data-skill-id": skillId,
      // 票 06：三选一的行也是浮层宿主。
      "data-skill": skillId,
      "data-price": row.price === null ? "" : row.price,
    }, "");
    // 候选行按技能价值表的卡面画（稀有度材质 / 特效层 + 名字 / 灰字拥有者 / 售价三行，
    // 与价值表同一份 `skillCardPaint`）。满包时售价那一行让位给下面的折价原话
    // （同一个数只印一次），其余形状不变。
    skillCardPaint(card, row, { kind: row.kind, price: !full });
    if (full) {
      // 满包：这一选会被折成铜钱。数字**只**印服务端给的价——前端不乘稀有度。
      card.appendChild(scriptNode("span", "script-pick-price", row.price === null
        ? "背包已满：选择将转为铜钱（金额由服务端结算时给出）"
        : `背包已满：选它 → 折 ${row.price} 铜钱`));
      card.setAttribute("data-full", "1");
    }
    card.addEventListener("click", () => scriptSettleChoose(skillId, card));
    item.appendChild(card);
    list.appendChild(item);
  });
  // 卡面的可见性闸门：卡住在 `.reward-item` 里面（不是列表的直接子项），逐列装。
  for (const item of list.children) {
    skillCardMountFx(item, null);
    SCRIPT_PICK_FX_HOSTS.push(item);
  }
  return list;
}

/** 稀有度图例（原型 1552–1557）：四只圆点 + 中文档位名，文案逐字（档位名与背包详情同一张表）。 */
function scriptPickRarityRow() {
  const row = scriptNode("div", "reward-rarity-row", "");
  for (const rarity of SKILL_CARD_RARITIES) {
    const item = scriptNode("span", "", "");
    item.appendChild(scriptNode("i", rarity, ""));
    item.appendChild(document.createTextNode(SCRIPT_RARITY_LABELS[rarity] || rarity));
    row.appendChild(item);
  }
  return row;
}

/** 下一段：还有轮次就弹下一轮 k 选 1（**连续弹**），Boss 先有一段「失去 4 条」，
 * 再走选卡，然后遗物那一段，最后落结算。 */
function scriptSettleNextStage() {
  const flow = scriptLoadoutState().flow;
  if (!flow) return null;
  if (flow.stage === "pick") {
    // Boss 的第一段**单独一扇窗**（用户 2026-12-03）：那块失去清单放进选卡纸里会把三张卡
    // 挤到窗脚下面挡着选卡，故先说完这一段再进选卡。
    if (flow.boss && !flow.loseShown) return scriptSettleLoseDialog(flow);
    if (flow.round < flow.rounds.length) return scriptSettlePickDialog(flow);
    // 池空（没有候选的轮次）也占一轮：`null` = 放弃，服务端按规则折价。
    flow.stage = flow.kind === "battle" && flow.boss ? "relic" : "submit";
    return scriptSettleNextStage();
  }
  if (flow.stage === "relic") return scriptSettleRelicDialog(flow);
  return scriptSettleSubmit(flow);
}

/** Boss 结算第一段：**单独一扇窗**只说「已自动失去 N 条出战技能」（用户 2026-12-03）。
 *
 * 这一面原型没有（`openReward` 只有一个窗口），故照同一套纸壳补一扇（`style.css` 里
 * `[data-dialog="lose"]` 那一组与遗物 / 结算同款）：朱印「失」+ 标题 / 副题 + 窗脚一颗键。
 * 正文就是那块只读清单（`scriptLoseBlock`：无按钮、不接点击、`data-auto="1"`）。
 */
function scriptSettleLoseDialog(flow) {
  restashBoardWindows(true);
  return scriptConfirm({
    kind: "lose",
    dialog: "lose",
    title: "Boss 结算 · 失去出战技能",
    text: "第 1 段 · 自动失去",
    body: [scriptLoseBlock()],
    actions: [{
      label: "进入选卡",
      primary: true,
      run: () => {
        scriptCloseConfirm();
        flow.loseShown = true;
        return scriptSettleNextStage();
      },
    }],
  });
}

/** 三选一 / X 选 1 的那扇窗：**照原型 `proto.js:openReward` 1532–1570 + `windowHead` 1521**，
 * CSS 照 `proto.css` 1187 / 1223–1236 整段搬。
 *
 * 原型是一扇 640 × 392dsu 的纸：`.win-head`（朱印「赏」/ 标题 / 副题 / ×）+ `.win-body >
 * .reward-wrap`（提示 / 横排候选 / 稀有度图例）+ `.win-foot`（提示 /「都不选」）。
 * 本仓的窗壳是 `.pw`（R 档现成就是 640 × 392dsu，与原型同一档），这一扇让 `.pw` 自己让位
 * （透明 / 无边框 / 无窗头窗脚）、纸由正文里现造的 `.win-paper` 画 —— 与背包窗同一条路，
 * 不另造第二套壳（`style.css` 的 `.script-confirm[data-dialog="pick"]` 那组）。
 *
 * 数据接入：候选由服务端定（战斗奖励 = `spec.rewards[round]`，技能 X 选一 = `pick.candidates`），
 * 张数 / 稀有度 / 价格都读目录行；前端不抽签、不算价。
 *
 * 三处本仓增量（原型没有的引擎内容，见 `parity.md` §7）：
 *  ① 满包时卡面第三行让位给折价原话（`.script-pick-price`，同一个数只印一次）；
 *  ② 技能 X 选 1 不是战后发的 ⇒ 标题用本仓「N 选一」；
 *  ③ 多轮 pick 的「第 N/M 轮」写进副题（原型只有一轮）。
 * Boss 的「已自动失去 N 条」**不在这扇窗里**（2026-12-03：它先单独一扇窗，否则会把卡挤出去）。
 */
function scriptSettlePickDialog(flow) {
  const candidates = flow.rounds[flow.round] || [];
  const full = scriptBackpackFull();
  const page = scriptNode("div", "win-paper", "");

  // ---- 窗头（原型 `windowHead` 1521）----
  const head = scriptNode("div", "win-head", "");
  head.appendChild(scriptNode("span", "win-seal", "赏"));
  head.appendChild(scriptNode("h2", "", scriptPickDialogTitle(flow, candidates)));
  head.appendChild(scriptNode("span", "win-sub", scriptPickDialogSub(flow, candidates)));
  // 原型那颗 × 走 `requestClose` = 放弃这一次奖励。技能 X 选一必须挑一条（关掉只是清 DOM、
  // `state.script.confirm` 不重开 ⇒ 卡死到刷新），那一面不画 ×，窗脚也不画「都不选」。
  if (flow.kind !== "pick") {
    const close = scriptNode("button", "win-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "关闭");
    close.addEventListener("click", () => scriptSettleChoose(null));
    head.appendChild(close);
  }
  page.appendChild(head);

  // ---- 正文（`openReward` 的 `.win-body > .reward-wrap`）----
  const wrap = scriptNode("div", "reward-wrap", "");
  // Boss 的「已自动失去 N 条」不在这里：2026-12-03 起它有自己那一扇窗（`scriptSettleLoseDialog`），
  // 选卡纸只放提示 / 候选 / 图例，三张卡不会再被挤到窗脚下面。
  wrap.appendChild(scriptNode("div", "reward-hint",
    "选一张带走，其余的焚去。技能会变成一道流光落进背包。"));
  if (candidates.length) {
    wrap.appendChild(scriptPickRewardRow(candidates, full, flow.catalog));
  } else {
    wrap.appendChild(scriptNode("div", "reward-hint",
      "这一轮没有候选（池空：服务端按规则折成铜钱，金额在结算结果里给出）。"));
  }
  wrap.appendChild(scriptPickRarityRow());
  const body = scriptNode("div", "win-body", "");
  body.appendChild(wrap);
  page.appendChild(body);

  // ---- 窗脚（原型 1560–1563：左提示、右那颗 ghost 键）----
  const foot = scriptNode("div", "win-foot", "");
  foot.appendChild(scriptNode("span", "foot-hint",
    "价格与稀有度照抄技能价值表；卡面尺寸与价值表完全一致。"));
  if (flow.kind !== "pick" || !candidates.length) {
    // 池空那一轮没有可点的卡，只剩「按规则折铜钱」这一条出口（服务端按规则折）。
    const ghost = scriptNode("button", "btn-ghost", candidates.length ? "都不选" : "按规则折铜钱");
    ghost.type = "button";
    ghost.addEventListener("click", () => scriptSettleChoose(null));
    foot.appendChild(ghost);
  }
  page.appendChild(foot);

  // 借的是同一扇窗（单槽位）：先把棋盘那两块送回寄存格，别让它们被清槽变成游离节点。
  restashBoardWindows(true);
  const buttons = scriptConfirm({
    kind: "pick",
    dialog: "pick",
    // 固定 R 档（640 × 392dsu）= 原型的 `[data-kind="reward"] .win-paper` 那一档；
    // **不按候选张数**调档（多出来的卡在候选行里横滚）。
    size: "R",
    layout: "pick",
    // 窗头那一行在这一扇里不显示（`.pw-head` 让位），但**同一个标题**仍要交给窗壳：
    // `role="dialog"` 的 `aria-labelledby` 指的是 `#script-confirm-title`，留空就没名字了。
    title: scriptPickDialogTitle(flow, candidates),
    body: [page],
  });
  const dialog = $("script-confirm");
  if (dialog) {
    // 烟测读这两格断"多轮 pick k 连续弹"（第 k 轮 / 共几轮），不靠标题文案。
    dialog.setAttribute("data-round", String(flow.round));
    dialog.setAttribute("data-rounds", String(flow.rounds.length));
  }
  return buttons;
}

/** 入包流光飞向谁（原型 `takeSkillFromRect` 飞 `#bag-btn`，就是右栏底部那只麻布包）。
 *
 * 2026-12-03 之前这里找的是 `[data-res="backpack"]`——画布上根本没有这个元素，于是
 * 那道流光每次都在第一行就返回（玩家从来没见过）；第二版退到了「出战技能」那 4 格，
 * 用户否掉：「不应该是飞到右下角背包吗」。现在麻布包在节点进行中也留着（锁住），故这里就是它；
 * 退到出战栏只是兜底（棋盘没开 / 那一块不在 DOM 里）。
 */
function scriptStreakTarget() {
  return $("script-hud-bag") || $("script-hud-equipped");
}

/** 等落定的棋盘体：入包流光**落地之后**再把右栏的槽位预览刷成它。
 *
 * 用户 2026-12-03 发现的原型 bug：`addSkillToBag` 落地时只 `updateBagCount()`，**没刷**
 * `renderRailEquip()` ⇒ 技能直接进出战槽时，棋盘右侧的槽位预览还是旧的。本仓同理：结算回包
 * 在结果窗开之前就到了，但棋盘要等玩家点「回棋盘」才重画。这里先把它存下，流光落地那一刻
 * （`scriptSettleChoose` / `scriptSettleFlyGains` 的 `onDone`）再刷右栏——顺序是"先看特效、
 * 再看到槽位变了"。
 *
 * 票 06c：这里不再是"一个全局 flag 谁都能消费"——存的是**这一轮 / 这份棋盘体**独占的 token
 * （`{board, timers}`）。定时器与彗星回调只传自己那一枚 token；换棋盘（`scriptLoadoutSync`，
 * `scriptBoardShow` 每次都走）或离开结果窗时 `scriptRailAfterLandDrop()` 当场作废。
 */
let scriptRailAfterLand = null;
let scriptRailAfterLandSeq = 0;

/** 登记一份"等落定再刷右栏"的棋盘体，返回本轮独占的 token（旧的先作废）。
 *
 * 每开一轮 = 一枚新 token：旧定时器 / 旧彗星到点拿的是自己的旧 token，不会消费这一枚。
 */
function scriptRailAfterLandHold(board) {
  if (!board) return null;
  scriptRailAfterLandDrop();
  scriptRailAfterLandSeq += 1;
  const token = { id: scriptRailAfterLandSeq, board, timers: [] };
  scriptRailAfterLand = token;
  return token;
}

/** 给本轮 token 挂一枚定时器（到期只认自己那一枚；作废的 token 到点空转）。 */
function scriptRailAfterLandLater(token, ms) {
  if (!token || token !== scriptRailAfterLand) return null;
  const id = window.setTimeout(() => scriptRailAfterLandApply(token), ms);
  token.timers.push(id);
  return id;
}

/** 作废在途 token 并清掉它还没触发的定时器（换棋盘 / 离开结果窗）。 */
function scriptRailAfterLandDrop() {
  const token = scriptRailAfterLand;
  scriptRailAfterLand = null;
  if (token) {
    for (const id of token.timers) window.clearTimeout(id);
    token.timers.length = 0;
  }
  return null;
}

/** 落地之后刷右栏（幂等；没有待刷的就什么都不做，旧 token 的应用调用落空）。
 *
 *  落定的那一拍可能是**过期的**：1.2s 兜底定时器还挂着的时候，玩家已经回棋盘、进了下一个
 *  节点（`revision` 前进、`pending` 换了一扇），此时再拿旧棋盘体盖回去会把 `pending` 抹掉。
 *  同一轮里 `revision` 只前进不后退 ⇒ 旧棋子不许盖新棋盘（换了一轮 = 换了 `run_id` 同理）。
 *  票 06c：先认 token——旧回调哪怕抢到这一拍，也不能消费新轮次的 token。
 */
function scriptRailAfterLandApply(token) {
  const current = scriptRailAfterLand;
  if (!current || token !== current) return null;
  scriptRailAfterLand = null;
  for (const id of current.timers) window.clearTimeout(id);
  current.timers.length = 0;
  return scriptRailBoardApply(current.board);
}

/** 把一份棋盘体铺到右栏：换了一轮（`run_id` 不同 / `revision` 更靠前）就不盖新棋盘。 */
function scriptRailBoardApply(board) {
  if (!board) return null;
  const current = state.script.board;
  if (current && current !== board) {
    if (current.run_id !== board.run_id) return null;
    if (Number(current.revision) > Number(board.revision)) return null;
  }
  state.script.board = board;
  if (typeof scriptHudRender === "function") scriptHudRender();
  if (typeof scriptLoadoutRender === "function") scriptLoadoutRender();
  return null;
}

/** 中间轮的**乐观预览**（用户 2026-12-03：「两轮选卡时，要两轮动画都结束才更新出战槽，更改为
 * 每次获得技能卡牌后都刷新」）。
 *
 * 多轮奖励的 `picks` 是**一次性**提交的（服务端一次收全部轮次），所以第一轮落定时其实还没有
 * 任何回包。这里按界面已知的落位规则（**空格优先**，第一行 4 格就是出战）先把那一条放进去、
 * 把右栏画出来；最后一轮的结算回包到了就用服务端的棋盘体覆盖（`scriptRailAfterLandApply`）。
 * 满包（会被服务端折成铜钱）不预览——那一条本来就没进包。
 *
 * 票 06c：追加前必须确认当前 `slots` 里还没有这条技能。服务端回包棋盘体已经拥有它（或上一轮
 * 预览 / 迟到的旧彗星已经放过）时，再追加第二份就会在下次拖拽时按 06a 放宽后的端点落盘。
 */
function scriptSettlePreviewPick(skillId) {
  const board = scriptLoadoutBoard();
  const flow = scriptLoadoutState().flow;
  if (!board || !flow || !skillId) return null;
  if (scriptBackpackFull()) return null;
  const backpack = board.run && board.run.backpack;
  const slots = (backpack && backpack.slots) || null;
  if (!slots) return null;
  if (slots.includes(skillId)) return null;
  const at = slots.indexOf(null);
  if (at < 0) return null;
  slots[at] = skillId;
  if (typeof scriptHudRender === "function") scriptHudRender();
  if (typeof scriptLoadoutRender === "function") scriptLoadoutRender();
  return null;
}

/** 一轮的选择落进 `flow.picks`（`null` = 放弃）⇒ 关窗、弹下一轮 / 遗物 / 提交。 */
function scriptSettleChoose(skillId, fromEl) {
  const flow = scriptLoadoutState().flow;
  if (!flow) return null;
  /* 票 06c：这枚 token / 这块棋盘是**起飞那一刻**的——旧彗星迟到只认它们，不认之后换的新旗。 */
  const railToken = scriptRailAfterLand;
  const railBoard = scriptLoadoutBoard();
  /* 2026-12-03：选中的技能走**原型那道彗星**（`fx-comet.js` = `proto.js:flyComet` 整段搬），
     从卡飞向右栏；非阻塞（垫片没有布局 ⇒ 拿不到 rect 时 `fly` 直接 `onDone()`，不抛错）。 */
  if (skillId && typeof SgsComet !== "undefined" && SgsComet) {
    const catalog = flow.catalog || scriptLoadoutCatalog();
    const row = scriptItemRow(skillId, catalog);
    SgsComet.fly(fromEl, scriptStreakTarget(), {
      row,
      onDone: () => {
        if (typeof SgsStreak !== "undefined" && SgsStreak) {
          SgsStreak.toast(`已收入背包 · ${row.name}`);
        }
        // 最后一轮 / 服务端棋盘体已在手 ⇒ 只交给自己那一枚 token（旧 token 落空，不消费新旗）；
        // 中间轮才乐观预览，且只写**起飞时那块**棋盘（换棋盘后旧彗星不叠上一轮的结果）。
        if (railToken) scriptRailAfterLandApply(railToken);
        else if (!scriptRailAfterLand && scriptLoadoutBoard() === railBoard) {
          scriptSettlePreviewPick(skillId);
        }
      },
    });
  }
  flow.picks.push(skillId === undefined ? null : skillId);
  flow.round += 1;
  scriptCloseConfirm();
  return scriptSettleNextStage();
}

/** Boss 的遗物那一段（不是选择：服务端结算时自动发 / 无货折铜钱）。 */
function scriptSettleRelicDialog(flow) {
  const relic = (flow.spec && flow.spec.boss_relic) || null;
  const body = [];
  if (relic) {
    const row = scriptItemRow(relic, flow.catalog);
    const item = scriptNode("div", "script-face-row", "");
    item.setAttribute("data-relic-id", String(relic));
    // 票 06：结算弹窗里出现遗物名的地方也是浮层宿主。
    item.setAttribute("data-skill", String(relic));
    item.appendChild(scriptNode("span", "script-face-item", row.name));
    item.appendChild(scriptNode("span", "script-face-note", "遗物"));
    body.push(item);
  } else {
    body.push(scriptNode("div", "script-face-note",
      "这一场没有遗物可发：服务端按规则折成铜钱（金额在结算结果里给出）。"));
  }
  restashBoardWindows(true);
  return scriptConfirm({
    kind: "relic",
    dialog: "relic",
    title: "Boss 结算 · 遗物",
    text: relic ? "Boss 结算第 3 段：这 1 件遗物自动进遗物栏（≤6）。"
      : "Boss 结算第 3 段：无货，按规则折铜钱。",
    body,
    actions: [{
      label: relic ? "领取这件遗物" : "按规则折铜钱",
      primary: true,
      run: () => {
        scriptCloseConfirm();
        flow.stage = "submit";
        return scriptSettleNextStage();
      },
    }],
  });
}

/** 一行里的并列名字（「甲、乙、丙」）：每个名字一个内联 `span`，各自带 `data-skill`。
 *
 * 票 08：结算清单（`skills` / `relics` / `lose_equipped`）印着技能名，名字自己就该是浮层
 * 宿主；一个 `data-skill` 装不下多个 id，故**每个名字一个宿主**。只加属性与内联 span——
 * 行的标签 / `data-event` / 文案（`textContent`）逐字不变，也不加任何监听（浮层挂在
 * document 上，宿主侧只认属性）。
 */
function scriptFaceNameList(names, catalog) {
  const nodes = [];
  (names || []).forEach((itemId, index) => {
    if (index) nodes.push(scriptNode("span", "", "、"));
    const node = scriptNode("span", "", scriptItemRow(itemId, catalog).name);
    node.setAttribute("data-skill", String(itemId));
    nodes.push(node);
  });
  return nodes;
}

/** 结算结果里一条事件的中文（数字一律是服务端事件里的那个数）。
 *
 * 票 06：**一行只有一个主语**的那几种（pick / relic）带 `data-skill`（浮层宿主）；
 * 票 08：`skills` / `relics` / `lose_equipped` 这三条是"甲、乙、丙"的并列清单，一个属性
 * 装不下多个 id ⇒ 名字拆进各自的内联 span，每个名字一个宿主（`scriptFaceNameList`）。
 * 行结构 / 文案不变，也不加监听。
 */
function scriptSettleEventRow(event, catalog) {
  const kind = event && event.kind;
  const row = scriptNode("div", "script-event-row", "");
  row.setAttribute("data-event", String(kind || ""));
  if (kind === "lose_equipped") {
    const skills = event.skills || [];
    row.appendChild(scriptNode("span", "", "失去出战技能："));
    if (skills.length) {
      for (const node of scriptFaceNameList(skills, catalog)) row.appendChild(node);
    } else {
      row.appendChild(scriptNode("span", "", "（没有可失去的）"));
    }
    row.appendChild(scriptNode("span", "", "（自动，无需确认）"));
    row.setAttribute("data-auto", "1");
    return row;
  }
  if (kind === "pick") {
    const chosen = event.chosen ? scriptItemRow(event.chosen, catalog).name : "放弃";
    const coins = Number(event.coins) || 0;
    row.textContent = `三选一 第 ${Number(event.round) + 1} 轮：${chosen}`
      + (coins ? `（折 ${coins} 铜钱）` : "");
    // 票 06：结算弹窗里出现技能名的地方 —— 这一行的主语就是那一张，故整行是宿主。
    if (event.chosen) row.setAttribute("data-skill", String(event.chosen));
    if (coins) row.setAttribute("data-coins", String(coins));
    return row;
  }
  if (kind === "relic") {
    const coins = Number(event.coins) || 0;
    row.textContent = event.relic
      ? `遗物：${scriptItemRow(event.relic, catalog).name}`
      : `遗物无货${coins ? `（折 ${coins} 铜钱）` : ""}`;
    if (event.relic) row.setAttribute("data-skill", String(event.relic));
    if (coins) row.setAttribute("data-coins", String(coins));
    return row;
  }
  if (kind === "skills") {
    row.appendChild(scriptNode("span", "", "获得技能："));
    for (const node of scriptFaceNameList(event.skills, catalog)) row.appendChild(node);
    return row;
  }
  if (kind === "relics") {
    row.appendChild(scriptNode("span", "", "获得遗物："));
    for (const node of scriptFaceNameList(event.relics, catalog)) row.appendChild(node);
    return row;
  }
  if (kind === "flags") {
    row.textContent = `设置标签：${(event.flags || []).join("、")}`;
    return row;
  }
  if (kind === "coins") {
    row.textContent = `铜钱 +${Number(event.amount) || 0}`
      + `（${SCRIPT_COIN_REASON_LABELS[event.reason] || event.reason}）`;
    row.setAttribute("data-coins", String(Number(event.amount) || 0));
    return row;
  }
  if (kind === "coins_lost") {
    row.textContent = `铜钱 −${Number(event.amount) || 0}`;
    row.setAttribute("data-coins", String(Number(event.amount) || 0));
    return row;
  }
  if (kind === "node_closed") {
    row.textContent = `节点关闭（不可重打）：${event.node_id}`;
    return row;
  }
  if (kind === "morale") {
    const amount = Number(event.amount) || 0;
    const reasons = {
      victory: "战斗胜利",
      defeat: "战败",
      elite_defeat: "精英战败",
      event: "事件",
    };
    row.textContent = `士气 ${amount >= 0 ? "+" : "−"}${Math.abs(amount)}`
      + (reasons[event.reason] ? `（${reasons[event.reason]}）` : "");
    row.setAttribute("data-morale", String(amount));
    return row;
  }
  if (kind === "troop") {
    // M8 票 30：兵数量变化（与士气同一姿态：amount 是**实际**变化量，已由服务端夹过）。
    const amount = Number(event.amount) || 0;
    row.textContent = `兵 ${amount >= 0 ? "+" : "−"}${Math.abs(amount)}`;
    row.setAttribute("data-troop", String(amount));
    return row;
  }
  if (kind === "converted") {
    // M8 票 06 的转化结果（spec §6）：三条投入 → 产物 或 铜钱。
    row.appendChild(scriptNode("span", "", "转化台：投入 "));
    const taken = scriptFaceNameList(event.taken, catalog);
    if (taken.length) {
      for (const node of taken) row.appendChild(node);
    } else {
      row.appendChild(scriptNode("span", "", "（没有记录）"));
    }
    row.appendChild(scriptNode("span", "", " → "));
    if (event.got) {
      const got = scriptNode("span", "", scriptItemRow(event.got, catalog).name);
      got.setAttribute("data-skill", String(event.got));
      row.appendChild(got);
      const folded = Number(event.amount) || 0;
      if (folded) row.appendChild(scriptNode("span", "script-face-note", `（已拥有 / 装不下：折 ${folded} 铜钱）`));
    } else {
      row.appendChild(scriptNode("span", "", `折 ${Number(event.amount) || 0} 铜钱`));
      row.setAttribute("data-coins", String(Number(event.amount) || 0));
    }
    return row;
  }
  if (kind === "battle_started") {
    row.textContent = `转入战斗：${event.battle}（选项 ${Number(event.option) + 1}）`;
    row.setAttribute("data-battle", String(event.battle || ""));
    return row;
  }
  if (kind === "run_ended") {
    row.textContent = `整轮结束：${SCRIPT_RUN_END_LABELS[event.reason] || event.reason}`;
    return row;
  }
  row.textContent = String(kind || "未知事件");
  return row;
}

/** 商店结算后的货架（"售完即空、不补货"的可核读数：买过的那几件标 `data-sold="1"`）。 */
function scriptSettleSoldShelf(flow) {
  const stock = (flow && flow.spec && flow.spec.stock) || null;
  if (!stock) return [];
  const rows = [];
  const bought = ((flow.bought || flow.purchases) || []).slice();
  for (const itemId of [...(stock.skills || []), ...(stock.relics || [])]) {
    const sold = bought.indexOf(itemId) >= 0;
    const row = scriptItemRow(itemId, flow.catalog);
    const node = scriptNode("div", "script-face-row", "");
    node.setAttribute("data-item-id", itemId);
    // 票 06：结果弹窗的货架行一件一行 ⇒ 也是浮层宿主。
    node.setAttribute("data-skill", itemId);
    node.setAttribute("data-kind", row.kind);
    node.setAttribute("data-sold", sold ? "1" : "0");
    node.appendChild(scriptNode("span", "script-face-item", row.name));
    node.appendChild(scriptNode("span", "script-face-note",
      SCRIPT_ITEM_KIND_LABELS[row.kind] || ""));
    if (scriptPriceText(row)) {
      node.appendChild(scriptNode("span", "script-face-price", scriptPriceText(row)));
    }
    if (sold) node.appendChild(scriptNode("span", "script-face-note", "已售出（不补货）"));
    rows.push(node);
  }
  return rows;
}

/** 中间拍的回执（ADR-044）：`pick` / `convert` / 进入战斗这几条**提前 return** 的分支不铺
 *  结果窗，它们的 `response.events` 若就地丢掉，玩家在同一条选项里连选三次就只剩最后一抽。
 *
 *  攒进 `loot.carriedEvents`（只活在这一次结算链上），由结果窗按发生顺序一起印；
 *  "直接回地图"的出口（转化台放弃 / 商店收摊）会先清掉它，免得漏到下一次结算。
 */
function scriptSettleCarry() {
  const loot = scriptLoadoutState();
  if (!Array.isArray(loot.carriedEvents)) loot.carriedEvents = [];
  return loot.carriedEvents;
}

/** 把这一拍的 `events` 追加进回执队列（顺序 = 发生顺序）。 */
function scriptSettleCarryEvents(events) {
  const carry = scriptSettleCarry();
  for (const event of events || []) carry.push(event);
  return carry;
}

/** 清空回执队列（结果窗用过 / 那条链不会再铺结果窗时）。 */
function scriptSettleClearCarry() {
  scriptSettleCarry().length = 0;
  return null;
}

/** 结算响应 → 结果弹窗（**所有数字都来自 `events` / `board.run`**；前端只排版）。 */
function scriptSettleShowResult(body, flow) {
  const board = (body && body.board) || null;
  const catalog = Object.assign({}, (flow && flow.catalog) || {}, (board && board.catalog) || {});
  // ADR-044：同一个节点可以串多拍，每一拍各有一个 settle 回包；结果窗按**发生顺序**把
  // 前面几拍攒下的回执一起印出来（否则 2～3 连选之后只剩最后一抽）。
  const events = scriptSettleCarry().concat((body && body.events) || []);
  scriptSettleClearCarry();
  const bodyNodes = events.map((event) => scriptSettleEventRow(event, catalog));
  if (flow && flow.kind === "shop") {
    bodyNodes.push(scriptNode("div", "dim", "货架（售完即空、不补货）："));
    for (const row of scriptSettleSoldShelf(flow)) bodyNodes.push(row);
  }
  const outcome = (body && body.outcome) || "continue";
  const endReason = events.find((event) => event.kind === "run_ended");
  const title = outcome === "cleared" ? "通关"
    : outcome === "failed"
      ? (SCRIPT_RUN_END_LABELS[(endReason && endReason.reason) || ""] || "整轮失败")
      : "结算";
  const coins = board && board.run ? Number(board.run.coins) || 0 : null;
  const text = coins === null
    ? "这一轮结束了（存档已删除）。"
    : `结算完成：铜钱 ${coins}。`;
  const loot = scriptLoadoutState();
  const resetConvert = () => {
    loot.convertPicks = [];
  };
  const resetShop = () => {
    loot.shopBought = [];
    loot.shopPendingCoins = 0;
    loot.shopPendingSkills = 0;
    loot.shopPendingRelics = 0;
  };
  const actions = [];
  if (board) {
    actions.push({
      label: "回棋盘",
      primary: true,
      run: () => {
        scriptCloseConfirm();
        loot.flow = null;
        resetShop();
        resetConvert();
        // 离开结果窗：这一轮的「等落定」token 与未触发定时器当场作废。
        scriptRailAfterLandDrop();
        if (body.save) scriptApplySave(body.save);
        scriptBoardShow(board);
        return null;
      },
    });
  } else {
    actions.push({
      label: "回开局页",
      primary: true,
      run: () => {
        scriptCloseConfirm();
        loot.flow = null;
        resetShop();
        resetConvert();
        scriptRailAfterLandDrop();
        state.script.board = null;
        if (body.save) scriptApplySave(body.save);
        else scriptLoadSave();
        scriptBoardSync();
        show("lobby");
        return null;
      },
    });
  }
  restashBoardWindows(true);
  const buttons = scriptConfirm({
    kind: "result",
    dialog: "result",
    // 结算清单可以很长（商店一串 / 战斗几轮 / 遗物）⇒ 用三选一那一档 R（640 × 392dsu），
    // 与同族那三扇窗的纸壳同一尺寸口径；清单自己滚。
    size: "R",
    title,
    text,
    body: bodyNodes,
    actions,
  });
  // 落定之后再刷右栏（见 `scriptRailAfterLand`）：先存棋盘体，谁先落地谁刷。
  // 票 06c：结果窗这一轮占一枚 token；定时器 / 彗星落定都只交回这枚 token。
  // 兜底：没有流光可飞（清单里没有获得技能）时 1.2s 后直接刷——不靠特效也能看到槽位变化。
  const railToken = board ? scriptRailAfterLandHold(board) : null;
  if (railToken) scriptRailAfterLandLater(railToken, 1200);
  scriptSettleFlyGains(bodyNodes, catalog, railToken);
  return buttons;
}

/** 结算清单里「获得」的技能：从那一行的名字飞一道彗星到右栏。
 *
 * 用户 2026-12-03：「X选1技能、获得特定技能都要按照原型里的特效那样」。选卡那一刻已经在
 * `scriptSettleChoose` 里飞过了；这里补的是**没有点卡那一步**的获得：`skills` —— 事件 /
 * 选项直接给技能（「获得技能：X」）。
 *
 * `converted`（转化台）**不在这里飞**（用户 2026-12-03 验收第二轮）：那一行同时挂着投入的
 * 三条与产物，四个 `data-skill` 会一起飞进背包（4 束）。产物改由 `scriptConvertFinish`
 * 从**产物槽**飞向背包；投入的三条由 `scriptConvertInvestFlight` 飞向产物槽。
 * `pick` 那行同样不飞（同一件东西不飞两遍）。一行里多个名字依次飞，间隔 160ms。
 */
function scriptSettleFlyGains(rows, catalog, railToken) {
  const gained = [];
  for (const row of rows || []) {
    if (!row || typeof row.getAttribute !== "function") continue;
    const kind = row.getAttribute("data-event");
    if (kind !== "skills") continue;
    for (const name of row.children) {
      if (name && typeof name.getAttribute === "function" && name.getAttribute("data-skill")) {
        gained.push(name);
      }
    }
  }
  if (!gained.length) return null;
  if (typeof SgsComet === "undefined" || !SgsComet) return null;
  gained.forEach((host, index) => {
    window.setTimeout(() => {
      SgsComet.fly(host, scriptStreakTarget(), {
        row: scriptItemRow(host.getAttribute("data-skill"), catalog),
        onDone: () => scriptRailAfterLandApply(railToken),
      });
    }, index * 160);
  });
  return null;
}

/** 落一次结算：`POST …/settle`（body 的形状由**内层房间类型**决定，多传即被服务端拒）。 */
async function scriptSettleSubmit(flow) {
  const target = flow || scriptLoadoutState().flow;
  const board = scriptLoadoutBoard();
  if (!board || !target || state.script.busy) return null;
  const runId = board.run_id || state.script.runId;
  const body = { expected_revision: board.revision };
  if (target.kind === "battle") {
    body.session_id = board.session_id;
    body.picks = (target.picks || []).slice();
  } else if (target.kind === "event") {
    body.option = target.option;
  } else if (target.kind === "shop") {
    body.purchases = (target.purchases || []).slice();
  } else if (target.kind === "convert") {
    // M8 票 09 / 票 37：转化台的三条投入走 `picks`（与战斗的 picks 同名字段，服务端按房间
    // 类型解包）；「取消（回地图）」走票 36 的显式 `abandon` 字段（**不**用空 `picks` 冒充：
    // 空 picks 的语义是"读 pending.spec.picks 暂存的三条"，两者必须分得开）。
    if (target.abandon) body.abandon = true;
    else body.picks = (target.picks || []).slice();
  } else if (target.kind === "pick") {
    // M8 票 30：技能三选一挑的那一条也走 `picks`（服务端 PickSpec 结算恰好收一条）。
    body.picks = (target.picks || []).slice();
  }
  state.script.busy = true;
  let response = null;
  let failure = null;
  try {
    response = await post(`/api/script-runs/${encodeURIComponent(runId)}/settle`, body);
  } catch (error) {
    failure = error;
  } finally {
    state.script.busy = false;
  }
  if (!response) {
    scriptCloseConfirm();
    // 结算没落地：收窗之后那两块要立刻回寄存格（否则它们停在已清空的正文槽里，id 查不到）。
    restashBoardWindows(true);
    scriptLoadoutState().flow = null;
    /* 这一拍一条效果都没进存档（服务端没接）：`scriptFaceChooseEvent` 刚记的
       「地图特效提示」也就没发生过，别让棋盘照它铺出一场假的仙人指路 / 大雾。 */
    state.script.reachHint = null;
    const payload = (failure && failure.body) || { reason: failure && failure.message };
    scriptBoardShowError(payload);
    scriptLoadoutHint("结算没落地：上面那行是服务端给的原因（棋盘没有改动）。");
    if (payload && typeof payload.status === "string") {
      scriptApplySave(payload);
      await scriptBoardRefresh();
    }
    return null;
  }
  if (response.save) scriptApplySave(response.save);
  // M8 票 16：回包里带着 `board.session_id` = 这一拍把节点推进成了一场**事件内战斗**
  // （票 12 的中间态，票 13 当场起会话）。与进战斗节点**同一条路**换到牌桌；不铺
  // 「结算完成」结果弹窗——那是房间战的收尾面，事件里的这场仗还没打。
  if (response.board && response.board.session_id) {
    return scriptSettleEnterBattle(response.board, response.events);
  }
  // M8 票 30：这一拍把节点推进成了**技能三选一**（`pending.spec.kind == "pick"`）⇒
  // 直接弹出战斗奖励那张卡（候选 / 目录行都在回包里），选完再发一次 settle。
  const nextSpec = response.board
    && response.board.pending
    && response.board.pending.spec;
  if (nextSpec && nextSpec.kind === "pick") {
    scriptLoadoutState().flow = null;
    scriptBoardShow(response.board);
    // ADR-044：这一拍的账先攒着（结果窗等最后一拍才铺）；右栏已经吃过服务端的棋盘体，
    // 彗星落定时别再插一份乐观预览（那会在右栏多出一条重复的技能）。
    // 票 06c：把右栏交给回包棋盘体占的那枚 token——先记这一轮，再开选择面。
    scriptSettleCarryEvents(response.events);
    scriptRailAfterLandHold(response.board);
    return scriptSettleOpenPick(nextSpec);
  }
  // M8 票 06 / 用户 2026-12-03：转化台是**同一个节点的第二拍面**（事件选项 `open_convert`
  // 把它换成 `ConvertSpec`）——不铺「结算完成 / 回棋盘」那一扇：那会让玩家先点一次「回棋盘」
  // 才看见转化台。直接落棋盘体重画（`scriptFaceRender` 会把转化台铺进窗里并开窗）。
  if (nextSpec && nextSpec.kind === "convert") {
    scriptLoadoutState().flow = null;
    scriptBoardShow(response.board);
    scriptSettleCarryEvents(response.events);
    return null;
  }
  // 票 37：转化台的「取消（回地图）」= 放弃。回包里棋盘体到了就**直接回大节网格**——照原型
  // `#convert-cancel` 的 `backToMap()`，不弹「结算结果」那一扇（用户 2026-12-03 追加裁定 1）。
  // 棋盘体为空 = 这一放弃把整轮走完了（通关 / 死路终局）：没有地图可回，落回既有结算收尾。
  if (target.kind === "convert" && target.abandon && response.board) {
    const loot = scriptLoadoutState();
    loot.flow = null;
    loot.convertPicks = [];
    // 这条链到此为止、不会再铺结果窗：攒着的回执一起丢掉，免得漏进下一次结算。
    scriptSettleClearCarry();
    scriptBoardShow(response.board);
    return null;
  }
  // 用户 2026-12-03 验收第二轮：转化台的产物从产物槽飞进背包，落定之后才铺结果窗
  // （投入的三条已经在纸面上飞向产物槽）。放弃那一路在上面直接回地图，不经过这里。
  if (target.kind === "convert" && !target.abandon) {
    return scriptConvertFinish(response, target);
  }
  /* 剧本商店票 02：收摊 = 完成节点；回包里棋盘体到了就**直接回地图**（原型 `#shop-leave`
     的 `finishNode → backToMap`），**不**弹「结算结果」窗——买过的铜钱 / 技能在每次点击时
     已经飞过并落账。只有整轮真的走完（`board` 为空，比如最后一座出口店）才落回既有结果窗：
     那时没有地图可回，终结的标题 / 原因要有人交给玩家。 */
  if (target.kind === "shop" && response.board) {
    const loot = scriptLoadoutState();
    loot.flow = null;
    loot.shopBought = [];
    loot.shopPendingCoins = 0;
    loot.shopPendingSkills = 0;
    loot.shopPendingRelics = 0;
    loot.shopCollapsed = false;
    scriptSettleClearCarry();
    // 先收摊位、显形地图，再画棋盘（地图隐藏期间 clientWidth 是 0）。
    scriptShopSceneHide({ render: false });
    scriptBoardShow(response.board);
    return null;
  }
  return scriptSettleShowResult(response, target);
}

/** 结算回包里带了一场新开的会话（事件内战斗）⇒ 收下棋盘体再按票 23 换到牌桌。
 *
 * 与 `scriptBoardEnterNode` 的末段同一姿态：棋盘体先落定（`pending.spec` / `session_id` /
 * `revision` 都是回棋盘时要读的），再切页；打不开就把服务端原话落到棋盘上——事件面 / 当前
 * 节点仍可「重开这一场」（进同一节点不重抽 `spec`），而不是掉进房间战的「结算（三选一）」。
 *
 * ``events``（ADR-044）：开战那一拍自己的回执（选项的铜钱 / 士气等）。它不铺结果窗，但也
 * 不该丢——攒进回执队列，等这一场打完（或战败）铺结果窗时按发生顺序一起印。
 */
async function scriptSettleEnterBattle(board, events) {
  scriptLoadoutState().flow = null;
  scriptSettleCarryEvents(events);
  scriptBoardShow(board);
  try {
    return await scriptBattleEnter(board);
  } catch (error) {
    const failure = error.body && (error.body.reason || error.body.error)
      ? error.body
      : { reason: error.message };
    scriptBoardShowError(failure);
    scriptBoardHint("牌桌没能打开：上面那行是服务端给的原因；回棋盘后可「重开这一场」。");
    return null;
  }
}

/* ---------------------------------------------------------------- HUD（票 05）
 *
 * 右栏 HUD 是**只读展示**（spec A7）：铜钱 / 背包 / 遗物三个数读服务端棋盘体的 `run`，
 * 前端不记账、不重算；四格出战槽与六格遗物格用**固定格数**（空也画一格），于是背包 / 遗物
 * 再多，HUD 的宽与每行高度都不变（判据在 `style.css` 的 `.design-canvas .hud-*` 那几条）。
 * 动作区里「背包」这颗键只在**节点之外**存在：`pending` 非空 ⇒ 这个节点根本不进 DOM
 * （spec R6：不是置灰、不是隐藏）。`data-skill` 是票 06 浮层的宿主挂点，本票只定形状与位置。
 */

/** 出战槽的格数（与缺省 `equipped_slots` 的 4 个格号同一份事实）。 */
const SCRIPT_EQUIPPED_SLOTS = 4;

/** HUD 的「背包」键：整页只创建一次，之后只挂 / 摘（`pending` 的判据在 `scriptHudActions`）。 */
let SCRIPT_HUD_BAG = null;

/** 麻布包裹的 SVG（原型 `bagSvg()` 的同一只袋子：麻布纹 / 绳结 / 缝线 / 挂牌）。 */
const SCRIPT_HUD_BAG_SACK = '<svg class="hud-bag-sack" viewBox="0 0 120 100" aria-hidden="true">'
  + '<defs><pattern id="hudBurlap" width="7" height="7" patternUnits="userSpaceOnUse">'
  + '<rect width="7" height="7" fill="#c9a97a"/>'
  + '<path d="M0 0h7M0 3.5h7" stroke="#b08a56" stroke-width="1.1" opacity=".55"/>'
  + '<path d="M0 0v7M3.5 0v7" stroke="#a87f4b" stroke-width="1.1" opacity=".38"/>'
  + '</pattern></defs>'
  + '<path d="M30 32 C13 50 15 82 38 91 C58 99 83 96 92 78 C101 58 94 38 80 29 Z" fill="url(#hudBurlap)"/>'
  + '<path d="M30 32 Q55 42 80 29" fill="none" stroke="#6f5433" stroke-width="3"/>'
  + '<path d="M31 29 Q55 39 79 27" fill="none" stroke="#553f24" stroke-width="4" stroke-linecap="round"/>'
  + '<path d="M35 48 l6 6 M41 48 l-6 6 M51 58 l6 6 M57 58 l-6 6 M74 49 l5 5 M79 49 l-5 5" '
  + 'stroke="#6b4f2d" stroke-width="1.6" opacity=".8"/>'
  + '<g transform="translate(84 52) rotate(10)"><path d="M0 0 h12 l6 7 -6 7 H0 Z" fill="#f2e7cd" '
  + 'stroke="#9a7f52" stroke-width="1"/><text x="8" y="9.5" font-size="7" fill="#7a5a2a" '
  + 'font-family="KaiTi, STKaiti, serif" text-anchor="middle">包</text></g></svg>';

function scriptHudBagButton() {
  if (SCRIPT_HUD_BAG) return SCRIPT_HUD_BAG;
  const button = document.createElement("button");
  button.type = "button";
  button.id = "script-hud-bag";
  button.className = "hud-bag";
  /* `.bag-glow` 是原型麻布包里的那层品质光（`proto.js` 531 / `proto.css` 680）：
   * 技能入包落定时 `--land-color` = 那一张的稀有度色，`bagGlow` 0.6s 亮一下。 */
  button.innerHTML = '<span class="bag-glow" aria-hidden="true"></span>'
    + SCRIPT_HUD_BAG_SACK
    + '<span class="hud-bag-meta"><b>背包</b><em>'
    + '<span id="script-hud-bag-meta">点击打开 · </span>'
    + '<span id="script-hud-bag-count"></span> 格</em></span>';
  button.title = "背包：悬停放大、点开整备面";
  /* 原型 `.bag.is-pressed` 的那一下：先按扁麻袋，再开窗（不是直接弹窗）。 */
  button.addEventListener("click", () => {
    /* 2026-12-03：节点进行中这颗键**锁住**（只当背包读数与入包流光的落点）。原型的面板
     * 不接受"节点里整理背包"，但用户要的那个落点必须在——所以留元素、去动作。 */
    if (scriptLoadoutPending()) {
      button.classList.remove("shake");
      void button.offsetWidth;
      button.classList.add("shake");
      window.setTimeout(() => button.classList.remove("shake"), 380);
      return null;
    }
    button.classList.add("is-pressed");
    window.setTimeout(() => button.classList.remove("is-pressed"), 260);
    window.setTimeout(() => scriptBoardLoadoutWindowOpen(), 150);
    return null;
  });
  SCRIPT_HUD_BAG = button;
  return button;
}

/** 动作区：节点进行中**也留着麻布包**（用户 2026-12-03：入包流光要落到右下角这个包上），
 * 但它是锁住的——`data-locked="1"`、副题改「节点进行中」、点击不开窗（只给一句提示）。
 *
 * 旧口径（spec R6「节点进行中 DOM 里少一个节点」）的本意是"节点里不能开背包"，这一点没变；
 * 变的是那颗键不再整个消失，因为技能要飞进它、并且它要抖一下 / 按品质发光。
 * 「离开棋局」是静态节点，永远在。
 */
function scriptHudActions() {
  const box = $("script-hud-actions");
  const bag = scriptHudBagButton();
  if (!box) return null;
  const locked = Boolean(scriptLoadoutPending());
  bag.setAttribute("data-locked", locked ? "1" : "0");
  const meta = $("script-hud-bag-meta");
  if (meta) meta.textContent = locked ? "节点进行中 · " : "点击打开 · ";
  if (bag.parentNode !== box) box.insertBefore(bag, box.children.length ? box.children[0] : null);
  return bag;
}

/** HUD 的一格出战槽：`data-slot` = 第几格（0–3），`data-skill` = 票 06 浮层的宿主。
 *
 * M7 打磨批后续（用户 2026-12-01 第三轮）：出战槽**一行一个技能**，每行画成技能价值表那一格
 * （`skillCardPaint` 的同一份形状 / 大小）。原来那行「出战 N」小标签撤掉——它不属于价值表的
 * 卡面形状；槽号仍写进 `data-tag` / `title`（悬停可读，烟测也按 `data-slot` 读）。
 * 背包里的技能不印价（同一条用户口径），故 `price: false`。
 */
function scriptHudEquipCell(index, skillId) {
  const cell = scriptNode("div", "hud-equip-cell", "");
  cell.setAttribute("data-slot", String(index));
  cell.setAttribute("data-tag", `出战 ${index + 1}`);
  if (skillId) {
    const row = scriptItemRow(skillId);
    cell.setAttribute("data-skill", String(skillId));
    cell.setAttribute("data-skill-id", String(skillId));
    cell.setAttribute("title", `出战 ${index + 1}：${row.name}`);
    skillCardPaint(cell, row, { kind: "skill", price: false });
  } else {
    cell.setAttribute("data-empty", "1");
    cell.appendChild(scriptNode("span", "hud-equip-empty", "空"));
  }
  return cell;
}

/** HUD 的一格遗物：`data-relic-slot` = 第几格（0–5），`data-skill` = 票 06 浮层的宿主。
 *
 * M8 spec §10：棋盘右侧**只显示名字**——名字取服务端棋盘体的 `run.relic_names`（显示名真源
 * 是 `sgs_web.display.non_hero_skill_name`，票 07/13 已下发），不再走目录行反查；`id` 仍
 * 原样挂在 `data-relic-id` 上（浮层宿主 / 烟测读）。
 */
function scriptHudRelicCell(index, relicId, name) {
  const cell = scriptNode("div", "hud-relic", relicId ? String(name || relicId) : "空");
  cell.setAttribute("data-relic-slot", String(index));
  if (relicId) {
    cell.setAttribute("data-skill", String(relicId));
    cell.setAttribute("data-relic-id", String(relicId));
  } else {
    cell.setAttribute("data-empty", "1");
  }
  return cell;
}

/** HUD 的一格副本全局技能：**只有名字**（`run.global_skill_names`，按 `Script.global_skills` 序）。
 *
 * 脚本级全局技能今天没有 id 列下发（spec §10 只要求名字），故这里不挂 `data-skill`；
 * 空栏画一格「无」，与遗物格同一个"空也占位"的姿态。
 */
function scriptHudGlobalCell(index, name) {
  const cell = scriptNode("div", "hud-global", name ? String(name) : "无");
  cell.setAttribute("data-global-slot", String(index));
  if (!name) cell.setAttribute("data-empty", "1");
  return cell;
}

/** HUD 的一格标签（M8 票 35）：**只有名字**——棋盘右侧只印名字（与遗物 / 副本全局技能
 *  两栏同一口径）；悬停说明只给整备面 / 角色详情页（那里才有 `title` + `data-tag-desc`）。
 *
 *  `id` 仍原样挂在 `data-tag-id` 上（与遗物格的 `data-relic-id` 同姿态）；空栏画一格「无」。
 */
function scriptHudTagCell(index, row) {
  const cell = scriptNode("div", "hud-tag", row && row.name ? String(row.name) : "无");
  cell.setAttribute("data-tag-slot", String(index));
  if (row && row.id) cell.setAttribute("data-tag-id", String(row.id));
  if (!row || !row.name) cell.setAttribute("data-empty", "1");
  return cell;
}

/** 木牍资源条：铜钱 / 士气 / 兵 + 行囊与遗物计数 + 标签令牌（只读服务端 `run`）。 */
/** 木牍资源条（照原型 `renderTopbar` 的 A 档）：剧本 / 大节 + 三块悬牌 + 标签 + 进度。
 *
 * 读数全部来自服务端棋盘体的 `run`（前端不记账）：兵 = `run.troop.count` / `troop.hp_max`，
 * 士气 = `run.morale` / `run.morale_cap`（上限几格就画几个点），铜钱 = `run.coins`，进度 =
 * 已结算节点的计数（`status === "completed"`）。行囊 / 遗物计数住右栏，不在这条上。
 */
function scriptResbarRender(run) {
  const board = (typeof state !== "undefined" && state.script && state.script.board) || null;
  const script = (board && board.script) || {};
  const layer = (board && board.layer) || {};
  const nameBox = $("script-board-script-name");
  if (nameBox) nameBox.textContent = script.name ? `《${script.name}》` : "";
  const layerBox = $("script-board-layer-name");
  if (layerBox) {
    const parts = [layer.name || ""];
    if (script.version) parts.push(script.version);
    layerBox.textContent = parts.filter(Boolean).join(" · ");
  }
  const coins = $("script-hud-coins");
  const morale = $("script-hud-morale");
  const moraleCap = $("script-hud-morale-cap");
  const moralePips = $("script-hud-morale-pips");
  const troop = $("script-hud-troop");
  const troopHp = $("script-hud-troop-hp");
  const backpack = $("script-hud-bag-count");
  const relicCount = $("script-hud-relic-count");
  const progress = $("script-board-progress");
  const track = $("script-board-track");
  const tokens = $("script-board-tags");
  if (!run) {
    for (const node of [coins, morale, moraleCap, troop, troopHp, backpack, relicCount]) {
      if (node) node.textContent = "";
    }
    if (moralePips) moralePips.innerHTML = "";
    if (progress) progress.textContent = "";
    if (track) track.innerHTML = "";
    if (tokens) tokens.innerHTML = "";
    return null;
  }
  const slots = scriptLoadoutSlots();
  const relics = scriptLoadoutRelics();
  const troopRow = run.troop || {};
  if (coins) coins.textContent = String(Number(run.coins) || 0);
  if (troop) troop.textContent = String(Number(troopRow.count) || 0);
  if (troopHp) troopHp.textContent = `体力 ${Number(troopRow.hp_max) || 0}`;
  if (morale) morale.textContent = String(Number(run.morale) || 0);
  if (moraleCap) moraleCap.textContent = `${Number(run.morale) || 0}/${Number(run.morale_cap) || 0}`;
  if (moralePips) {
    moralePips.innerHTML = "";
    const cap = Math.max(0, Number(moraleRowCap(run)) || 0);
    const value = Number(run.morale) || 0;
    for (let index = 0; index < cap; index += 1) {
      const pip = document.createElement("i");
      if (index < value) pip.className = "on";
      moralePips.appendChild(pip);
    }
  }
  if (backpack) backpack.textContent = `${slots.filter(Boolean).length}/${SCRIPT_BACKPACK_SLOTS}`;
  if (relicCount) relicCount.textContent = `${relics.length}/${SCRIPT_RELIC_SLOTS}`;
  if (progress || track) {
    const nodes = (board && board.nodes) || [];
    const passed = nodes.filter((node) => node && (node.current || node.status === "completed")).length;
    const index = Number(layer.index || 0) + 1;
    const count = Number(layer.count || 1);
    if (progress) {
      progress.innerHTML = `第 <b>${index}</b>/${count} 大节 · 已过 <b>${passed}</b>/${nodes.length}`;
    }
    if (track) {
      track.innerHTML = "";
      const tickCount = 14;
      const filled = nodes.length ? Math.round((passed / nodes.length) * tickCount) : 0;
      for (let i = 0; i < tickCount; i += 1) {
        const tick = document.createElement("i");
        if (i < filled) tick.className = "on";
        else if (i === filled) tick.className = "cur";
        track.appendChild(tick);
      }
    }
  }
  if (tokens) {
    tokens.innerHTML = "";
    const rows = scriptLoadoutTags();
    for (const row of rows) {
      const token = scriptNode("span", "resbar-token" + (row.used ? " is-used" : ""), row.name);
      token.setAttribute("data-tag-id", row.id);
      token.title = row.text || "";
      tokens.appendChild(token);
    }
  }
  return null;
}

/** 士气上限的格数（`run.morale_cap`；缺省 0，不猜）。 */
function moraleRowCap(run) {
  return Number(run && run.morale_cap) || 0;
}

/** 画 HUD：4 出战槽（2×2）+ 两栏（遗物 / 副本全局技能）+ 动作区；读数在木牍资源条。
 *
 * M8 spec §5、§10：跨战斗资源（士气 / 兵）与两栏名字全读棋盘体的 `run`（
 * `_resource_payload` + `relic_names` / `global_skill_names`），前端不记账、不编名字。
 * 没有棋盘体时整块收干净。
 */
function scriptHudRender() {
  // 票 06：出战 / 遗物格要重铺 ⇒ 浮层先收（与整备面同一条纪律）。
  if (typeof skillTipHide === "function") skillTipHide();
  const run = scriptLoadoutRun();
  const equippedBox = $("script-hud-equipped");
  const relicsBox = $("script-hud-relic-grid");
  const globalsBox = $("script-hud-global-grid");
  if (!run) {
    scriptResbarRender(null);
    if (equippedBox) {
      skillCardUnmountFx(equippedBox);
      equippedBox.innerHTML = "";
    }
    if (relicsBox) relicsBox.innerHTML = "";
    if (globalsBox) globalsBox.innerHTML = "";
    scriptHudActions();
    return null;
  }
  const slots = scriptLoadoutSlots();
  const equipped = scriptLoadoutEquipped();
  const relics = scriptLoadoutRelics();
  const relicNames = scriptLoadoutRelicNames();
  const globalNames = scriptLoadoutGlobalSkillNames();
  const tags = scriptLoadoutTags();
  scriptResbarRender(run);
  if (equippedBox) {
    // 卡面的可见性闸门：重铺 4 行之后换一份观察器（史诗 / 传说的光晕与炫彩只给可见行）。
    skillCardUnmountFx(equippedBox);
    equippedBox.innerHTML = "";
    for (let index = 0; index < SCRIPT_EQUIPPED_SLOTS; index += 1) {
      const slotIndex = Number(equipped[index]);
      const skillId = Number.isInteger(slotIndex) ? slots[slotIndex] : null;
      equippedBox.appendChild(scriptHudEquipCell(index, skillId || null));
    }
    skillCardMountFx(equippedBox, null);
  }
  if (relicsBox) {
    relicsBox.innerHTML = "";
    for (let index = 0; index < SCRIPT_RELIC_SLOTS; index += 1) {
      relicsBox.appendChild(
        scriptHudRelicCell(index, relics[index] || null, relicNames[index] || null),
      );
    }
  }
  if (globalsBox) {
    globalsBox.innerHTML = "";
    // 剧本级全局技能今天最多两条（spec §9），仍按"内容为空也占一格"画，版式不随数量变。
    const rows = globalNames.length ? globalNames : [null];
    rows.forEach((name, index) => globalsBox.appendChild(scriptHudGlobalCell(index, name)));
  }
  /* 右栏（战备）的栏头读数与「行囊须知」里的本大节进度：数量只改字，不改版式。 */
  const equipCount = $("script-hud-equip-count");
  if (equipCount) {
    const filled = equipped
      .slice(0, SCRIPT_EQUIPPED_SLOTS)
      .filter((slotIndex) => Number.isInteger(Number(slotIndex)) && slots[Number(slotIndex)])
      .length;
    equipCount.textContent = `${filled}/${SCRIPT_EQUIPPED_SLOTS}`;
  }
  const globalCount = $("script-hud-global-count");
  if (globalCount) globalCount.textContent = `${globalNames.length} 条`;
  const railProgress = $("script-hud-progress");
  if (railProgress) {
    const board = scriptLoadoutBoard();
    const layer = (board && board.layer) || {};
    const nodes = (board && board.nodes) || [];
    const passed = nodes.filter((node) => node && (node.current || node.status === "completed")).length;
    railProgress.textContent = `第 ${Number(layer.index || 0) + 1}/${Number(layer.count || 1)} 大节`
      + ` · 已过 ${passed}/${nodes.length} 节点 · 剩 ${Math.max(0, nodes.length - passed)}`;
  }
  scriptHudActions();
  return null;
}

/* -------------------------------------------------------------- 同步 / 接线 */

/** 棋盘体一变就重画（`script-board.js` 的 show / sync 两处调；没有棋盘体就收干净）。 */
function scriptLoadoutSync() {
  // 票 06c：换棋盘（`scriptBoardShow` / `scriptBoardSync` / 节点切换都从这儿过）⇒ 上一轮
  // 「等落定」的 token 与未触发定时器当场作废：旧彗星不能把上一轮结果刷到新棋盘上。
  scriptRailAfterLandDrop();
  const board = scriptLoadoutBoard();
  if (!board) {
    const loot = scriptLoadoutState();
    loot.selected = null;
    loot.drag = null;
    loot.shopBought = [];
    loot.shopCollapsed = false;
    loot.shopPendingCoins = 0;
    loot.shopPendingSkills = 0;
    loot.shopPendingRelics = 0;
    loot.flow = null;
    loot.revealOpen = false;
    loot.convertPicks = [];
    scriptLoadoutRender();
    scriptFaceRender();
    scriptHudRender();
    // 没有棋盘体了（删档 / 通关 / 放弃）：棋盘那扇窗也一并收起，别留一扇空窗。
    if (typeof scriptBoardWindowClose === "function") scriptBoardWindowClose();
    return null;
  }
  scriptLoadoutRender();
  scriptFaceRender();
  scriptHudRender();
  // M8 票 35：进节点触发过的标签回执追加到棋盘提示行（提示行本身由 `script-board.js` 写）。
  scriptLoadoutTagReceiptHint();
  return null;
}

/** 进入一个节点之后的收尾（`script-board.js:scriptBoardEnterNode` 调）：
 *  节点内的显示态从"刚进来"开始（问号房重新走一遍揭晓那一步，不沿用上一个节点）。
 *  战斗房的跳转归票 23——本文件不切会话、不 show 牌桌。
 */
function scriptLoadoutAfterEnter(board) {
  // `scriptBoardEnterNode` **已经**调过 `scriptBoardShow`（棋盘与提示行都画好了）：这里只复位
  // 节点内的显示态再重画，不再 show 一次（否则会盖掉"已进入「…」"那句提示）。
  if (board) scriptLoadoutResetNodeState();
  scriptLoadoutSync();
  return null;
}

/* ------------------------------------------------------ 棋盘 ↔ 牌桌（票 23） */

/** 进战斗节点之后**换到牌桌**（M7 票 23）：剧本局的战斗就是现有身份局牌桌，零新增 view。
 *
 * 棋盘体上的 `session_id` 就是既有 `/api/sessions/<id>` 的会话（票 19）；这里只做三件事：
 * 记住"这一场是从棋盘进来的"（表盘出口的显隐判据），按开局页建局之后**同一条路**把首屏
 * 视图换进来（`session.js:startSessionView`），再切到牌桌页。不复制 `table.js`、不新造 DOM。
 */
async function scriptBattleEnter(board) {
  const sessionId = board && board.session_id;
  if (!sessionId) return null;
  const runId = board.run_id || state.script.runId;
  const pending = (board && board.pending) || null;
  const view = await api(
    `/api/sessions/${encodeURIComponent(sessionId)}?after=-1&logs=0`,
  );
  state.script.battle = {
    sessionId,
    runId,
    nodeId: (pending && pending.node_id) || null,
  };
  startSessionView(view);
  // 票 05：节点面住在面板窗里（`所有 <main>` 之外），换到牌桌时必须**先收起那扇窗**，
  // 否则它会浮在牌桌上（`show()` 只藏 `main`，藏不到窗壳）。
  if (typeof scriptBoardWindowClose === "function") scriptBoardWindowClose();
  return view;
}

/** 这一场是不是"从棋盘进来的、且服务端说终局了"（出口按钮的唯一判据，只读）。 */
function scriptBattleFinished(view) {
  const battle = state.script.battle;
  return Boolean(
    battle
    && battle.sessionId
    && state.sessionId
    && battle.sessionId === state.sessionId
    && view
    && view.finished === true,
  );
}

/** 牌桌 → 棋盘（M7 票 23）：一场打完就回棋盘，结算仍走票 22 的既有流程（三选一 / 遗物弹窗）。
 *
 * 结算端点的 `session_id` 从**内存里的棋盘体**读（会话 id 不进档，票 04 §4）；先把牌桌会话
 * 摘掉（`state.sessionId` 归空 ⇒ 顶栏「牌桌」随之置灰），再从棋盘开结算——服务端判胜负。
 *
 * M8 票 16：**事件内战斗**（`spec.node_room` 非空）没有房间战的 k 选 1——整场打完直接交一次
 * 结算（picks 空），服务端把"回事件续跑"的结果交回来，前端照既有 `scriptSettleShowResult`
 * 停在事件面 / 棋盘。房间战那条路（三选一 / Boss 遗物）一个字没动。
 */
function scriptBattleReturnToBoard() {
  if (!state.script.battle) return null;
  const board = state.script.board;
  state.sessionId = null;
  state.script.battle = null;
  if (board) scriptBoardShow(board);
  const spec = scriptLoadoutSpec();
  if (spec && spec.kind === "battle" && spec.node_room) {
    return scriptSettleSubmit({
      kind: "battle",
      spec,
      room: scriptLoadoutInnerRoom(),
      boss: false,
      rounds: [],
      picks: [],
      round: 0,
      stage: "submit",
      catalog: scriptLoadoutCatalog(),
    });
  }
  return scriptSettleOpenBattle();
}

/** 自己的 PvE 显示位（`table.js:renderSelfSeat` 末尾调用）：只读遗物栏 + 出口。
 *
 * 判据全是**载荷事实**：`player.side` 有值 = 这是一场剧本战斗（票 01 §3 的友 / 敌）；遗物
 * 列表读快照顶层的只读 `relics`（票 23 的投影增量）；出口另要"这一场是从棋盘进来的"。
 * 身份局的这三个键都不存在 / 为空 ⇒ 节点一律收起，牌桌 DOM 与引入前同形。
 *
 * M8 spec §10（裁定 Q25/31）：**武将块不再显示副本全局技能标签**——标签太长、字太小，两栏
 * 显示（棋盘右侧 / 整备面 / 角色详情）才是它该在的地方。故这里不再往 `#t-self-global` 写字；
 * 节点本身仍留在静态 markup 里（`test_web_static` 的结构判据 + 烟测 M7-23g 读它的 `hidden`），
 * 样式也把 `.pve-global` 整类收成不显示（见 `style.css` 的「PvE 显示位」一节）。
 */
function scriptBattleTableSync(view) {
  const player = view && view.snapshot
    ? (view.snapshot.players || []).find(
      (item) => Number(item.seat) === Number(view.snapshot.seat),
    )
    : null;
  // M8 spec §10：武将块**不再显示**副本全局技能标签。节点仍常驻（M7 的结构判据与烟测读它），
  // 但这里显式收起 + 清字：不靠静态 `hidden` 的初始值（真 DOM 与垫片各有一条读法）。
  const globalBox = $("t-self-global");
  if (globalBox) {
    globalBox.hidden = true;
    globalBox.textContent = "";
  }
  const relicBox = $("t-self-relics");
  if (relicBox) {
    const pve = Boolean(player && player.side);
    relicBox.hidden = !pve;
    if (pve) {
      const relics = (view && view.snapshot && view.snapshot.relics) || [];
      const list = $("t-self-relic-list");
      if (list) {
        list.textContent = relics.length
          ? relics.map((row) => String((row && (row.name || row.id)) || "")).join("、")
          : "无";
      }
    }
  }
  // battle-letter-fx 票 02（用户 2026-12-16）：终局出口改由**面板窗**那两颗键接管（剧本战斗
  // 只有「返回棋盘」），武将块上这颗「回棋盘结算」**恒隐藏**（保留节点——烟测与结构断言读它）。
  // 仍然是"从棋盘进来的那一场"才该有出口：面板那边由 `letter-fx.js:letterFxScriptBattle()` 判。
  const back = $("btn-t-pve-return");
  if (back) back.hidden = true;
  // 战斗中退出（用户故事 17）：只有"从棋盘进来的那一场"且还没终局时出现——终局之后由
  // **终局出口**面板接手（`letter-fx.js`），两个键不同时占版面。
  const exit = $("btn-t-pve-exit");
  if (exit) {
    const inBattle = Boolean(
      state.script.battle
      && state.script.battle.sessionId
      && state.script.battle.sessionId === state.sessionId,
    );
    exit.hidden = !inBattle || scriptBattleFinished(view);
  }
  return null;
}

/** 接线（`main.js:wire()` 里调一次）：背包窗的「×」与「关上包袱」是静态键；
 *  「丢弃」住在详情面里（每次重铺现造），它自己挂监听。 */
function wireScriptLoadout() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  // 背包窗的「×」与「关上包袱」：都走棋盘那扇窗的收口（顺带把两块内容送回寄存格）。
  for (const id of ["btn-script-loadout-close", "btn-script-loadout-close-foot"]) {
    on(id, () => (typeof scriptBoardWindowClose === "function" ? scriptBoardWindowClose() : null));
  }
  // 票 05：窗的关闭键（面板窗自己的收窗口）要把棋盘那两块送回寄存格——否则它们会停在
  // 不可见的正文槽里（下一次重画时再来一次也无害，`restashBoardWindows` 幂等）。
  on("script-confirm-close", () => restashBoardWindows(true));
  // 剧本商店票 02：摊位右列的两颗键（`index.html` 的静态节点，接线只接这一处）。
  on("script-shop-leave", () => scriptShopLeave());
  on("script-shop-collapse", () => scriptShopCollapse());
  // M7 票 23：牌桌上那个"回棋盘结算"的出口（显示态由 `scriptBattleTableSync` 维护）。
  on("btn-t-pve-return", () => scriptBattleReturnToBoard());
  // 「退出战斗」与棋盘的「离开棋局」是**同一条**退出路径（票 20 的确认框 + 一条 suspend）：
  // 入口在牌桌上（战斗中唯一可见的那一个），收尾动作（回开局页 / 摘会话）住在同一个函数里。
  on("btn-t-pve-exit", () => (typeof scriptBoardExit === "function" ? scriptBoardExit() : null));
  scriptLoadoutSync();
  return null;
}

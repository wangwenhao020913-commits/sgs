/* SGS 前端 · 技能价值表编辑面（M7 票 02 / spec §1 D1–D4、§3.2）。
 *
 * 一张表两用（商店价 = 满包折价）的**作者面**：225 条武将技能 + 6 条遗物、5 个本地槽位。
 * 判据全在服务端回包上（`GET /api/script-values` / `POST …/preset`）：
 *
 *  - **价 / 权重只展示**：`prices` / `weights` 原样来自服务端（`src/sgs/data/values.py`
 *    的纪律常数），本文件**不乘价、不抄第二份权重**；行上的 `price` 也是服务端现算好的。
 *  - **筛选态不落盘**：搜索串 / 势力复选住 `state.script.values`（唯一读写方 = 本文件），
 *    切页 / 刷新即丢。
 *  - **切槽不落盘**：点槽位 = 换 `GET ?slot=k`；只有「保存到槽位 k」才写
 *    `runs/skill-value-presets.json`，并同时把该槽置为 active（服务端一条原子写）。
 *  - **存档存在 ⇒ 只读**（`payload.locked`）：横幅 + 「放弃存档并解锁」；
 *    解锁走开局页那一颗同义的确认框，成功后再取一次载荷。
 *  - **浮层的第二目录来源**：进页取到载荷后把 `rows + relics` 按 id 填进
 *    `state.script.catalog`（`desc` 是服务端 `descriptions.py` 裁过的结果，前端零正则）。
 *
 * 布局与将池预设同形：顶部固定区（静态节点，永不重铺）+ 内滚的格子列表。
 * 交互：左键 = 启用 / 禁用；右键 = 稀有度四档循环（`contextmenu` 阻止默认菜单）。
 */
"use strict";

/* ---------------------------------------------------------------- 常量 */

/** 稀有度四档的循环次序（右键那一下的次序，spec §1 D3）。**不是**价格表。 */
const SCRIPT_VALUES_RARITY_ORDER = ["common", "rare", "epic", "legendary"];

/** 锁表横幅那句话（与票面逐字一致；`index.html` 的静态文本只是无脚本兜底）。 */
const SCRIPT_VALUES_LOCKED_TEXT = "存档存在 ⇒ 价值表只读；解锁 = 结束本轮或放弃存档。";

/** 槽位按钮的**静态个数**（`index.html` 按这个上限铺满一排）。
 *
 *  **槽数由服务端 `payload.slot_count` 决定**：渲染时把 `index >= slot_count` 的按钮
 *  隐藏；服务端给的槽数比静态壳少时，`script-values-hint` 里明说"服务端 N 个 / 壳 5 个"。
 *  顶栏是静态节点，只改 `hidden` / 文字，不重铺（票 02 的静态节点纪律）。
 */
const SCRIPT_VALUES_SLOT_BUTTONS = 5;

/** 价值表特效格的可见性观察器（重铺时先 disconnect；没有 IntersectionObserver 时一次性点亮）。 */
let SCRIPT_VALUES_FX_OBSERVER = null;

/* ---------------------------------------------------------------- 状态 */

/** 价值表视图的本地态（`state.script.values` 的唯一初始化点；全是显示态）。 */
function scriptValuesState() {
  if (!state.script.values) {
    state.script.values = {
      payload: null,   // `GET /api/script-values` 的原样回包（rows / relics 也是服务端值）
      slot: 0,         // 正在编辑的槽号（★ = payload.active）
      search: "",      // 检索串（技能名 / 拥有者 / id 子串，大小写不敏感）
      kings: new Set(),// 势力复选（并集；空集 = 全部）
      busy: false,     // 有 GET / POST 在飞（顶部键置灰，挡住重复提交）
      hint: "",
      error: "",
    };
  }
  return state.script.values;
}

/** 一条技能行在本地载荷里的位置（`rows` / `relics` 分住两段，故返回档位）。 */
function scriptValuesRowOf(payload, skillId) {
  const id = String(skillId || "");
  if (!payload || !id) return null;
  const skill = (payload.rows || []).find((row) => row.id === id);
  if (skill) return { row: skill, kind: "skill" };
  const relic = (payload.relics || []).find((row) => row.id === id);
  if (relic) return { row: relic, kind: "relic" };
  return null;
}

/* ---------------------------------------------------------------- 筛选 */

/** 检索串命中：技能名 / 拥有者 / id 子串（遗物只有名字 / id）。
 *
 *  判据住 `core.js:skillRowMatchesQuery`（与编辑器技能选择器**同一份**）；这里只补
 *  价值表的筛选策略——空串 = 全部（遗物只有名字 / id，判据本身不区分段）。
 */
function scriptValuesMatches(row, needle) {
  if (!needle) return true;
  return skillRowMatchesQuery(row, needle);
}

/** 这次筛出来的**技能**行（势力按**拥有者**取并集；一颗不选 = 全部）。 */
function scriptValuesFilteredSkills(sv) {
  const payload = sv.payload || {};
  const needle = String(sv.search || "").trim().toLowerCase();
  const kings = sv.kings || new Set();
  return (payload.rows || []).filter(
    (row) => (kings.size === 0 || kings.has(row.kingdom)) && scriptValuesMatches(row, needle),
  );
}

/** 这次筛出来的**遗物**行：遗物没有势力，故任何势力复选为真时它不出现。 */
function scriptValuesFilteredRelics(sv) {
  const payload = sv.payload || {};
  if ((sv.kings || new Set()).size > 0) return [];
  const needle = String(sv.search || "").trim().toLowerCase();
  return (payload.relics || []).filter((row) => scriptValuesMatches(row, needle));
}

/* ---------------------------------------------------------------- 形状 */

/** 一段文本节点（名字 / 拥有者 / 售价共用；不引组件）。 */
function scriptValuesLine(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = text === undefined || text === null ? "" : String(text);
  return node;
}

/** 稀有度显示名：与浮层 / 整备面同一张类别表（`skill-tip.js`），不另抄一份。 */
function scriptValuesRarityLabel(rarity) {
  return SKILL_TIP_RARITY_LABELS[rarity] || String(rarity || "");
}

/** 一格 = 技能名 + 灰字拥有者 + 售价；`data-skill` 就是浮层宿主。 */
function scriptValuesCell(row, kind) {
  const cell = document.createElement("button");
  cell.type = "button";
  cell.className = kind === "relic" ? "script-values-cell sv-relic" : "script-values-cell";
  if (kind !== "relic") cell.classList.add(`sv-rarity-${row.rarity}`);
  if (!row.enabled) cell.classList.add("off");
  cell.setAttribute("data-skill", row.id);
  cell.setAttribute("data-kind", kind);
  cell.setAttribute("data-enabled", row.enabled ? "true" : "false");
  cell.setAttribute("data-rarity", kind === "relic" ? "" : String(row.rarity || ""));
  // 特效层只挂在史诗 / 传说格；遗物没有稀有度，不挂。
  const legendary = kind !== "relic" && row.rarity === "legendary";
  const epic = kind !== "relic" && row.rarity === "epic";
  if (epic || legendary) {
    cell.classList.add("sv-anim");
    cell.appendChild(scriptValuesFxLayer("sv-halo"));
  }
  if (legendary) {
    cell.appendChild(scriptValuesLegendaryFx());
    cell.appendChild(scriptValuesFxLayer("sv-ring"));
  }
  cell.appendChild(scriptValuesLine("span", "script-values-name", row.name || row.id));
  if (row.owner) {
    cell.appendChild(scriptValuesLine("span", "script-values-owner", row.owner));
  }
  // 价只印服务端给的数（技能的稀有度价与遗物的固定价都由 Python 常数现算）；前端不做乘法。
  if (Number.isInteger(row.price)) {
    cell.appendChild(scriptValuesLine("span", "script-values-price", `${row.price} 铜钱`));
  }
  return cell;
}

/** 纯装饰层（`aria-hidden`）：不承载文本、不接事件。 */
function scriptValuesFxLayer(className) {
  const node = document.createElement("span");
  node.className = className;
  node.setAttribute("aria-hidden", "true");
  return node;
}

/** 传说格的整卡炫彩层：旋转 conic + 纸面 + 常驻左→右扫光（成本最高的一档，取用户裁定）。 */
function scriptValuesLegendaryFx() {
  const prism = scriptValuesFxLayer("sv-prism");
  prism.appendChild(scriptValuesFxLayer("sv-prism-spin"));
  prism.appendChild(scriptValuesFxLayer("sv-prism-veil"));
  prism.appendChild(scriptValuesFxLayer("sv-sheen"));
  return prism;
}

/** 空态 / 无匹配的一句话（不铺空格子）。 */
function scriptValuesMessage(text) {
  return scriptValuesLine("p", "script-values-empty dim", text);
}

/* ---------------------------------------------------------------- 收下载荷 */

/** 把 `GET` / `POST` 的回包收进本地态，并填**浮层的第二目录来源**。
 *
 * 目录行的 `desc` 是服务端裁过的全文（`descriptions.py` 的唯一实现），前端不裁、不拼；
 * 每行同时带上 `name` / `rarity` / `price`，浮层与后续读法都从这一份载荷取。
 */
function scriptValuesAdopt(body) {
  const sv = scriptValuesState();
  sv.payload = body || null;
  const catalog = {};
  for (const row of (sv.payload && sv.payload.rows) || []) {
    catalog[row.id] = {
      id: row.id,
      name: row.name,
      owner: row.owner,
      kingdom: row.kingdom,
      desc: row.desc,
      rarity: row.rarity,
      price: row.price,
      kind: "skill",
    };
  }
  for (const row of (sv.payload && sv.payload.relics) || []) {
    catalog[row.id] = {
      id: row.id,
      name: row.name,
      desc: row.desc,
      rarity: null,
      price: row.price,
      kind: "relic",
    };
  }
  state.script.catalog = catalog;
  return sv.payload;
}

/** 取一次 `GET /api/script-values`（`slot` 给了就带 `?slot=k`；不给 = active）。 */
async function scriptValuesLoad(slot) {
  const sv = scriptValuesState();
  if (sv.busy) return null;
  sv.busy = true;
  sv.error = "";
  scriptValuesRender();
  let body = null;
  try {
    const query = Number.isInteger(slot) ? `?slot=${slot}` : "";
    body = await api(`/api/script-values${query}`);
    scriptValuesAdopt(body);
    sv.slot = Number.isInteger(slot)
      ? slot
      : Number.isInteger(body && body.active)
        ? body.active
        : 0;
    sv.hint = "";
  } catch (error) {
    // fail-soft：提示 + 空网格；不把上一份载荷当成"这次也读到了"。
    sv.payload = null;
    state.script.catalog = null;
    sv.error = `技能价值表读取失败：${error && error.message ? error.message : "未知错误"}`;
  } finally {
    sv.busy = false;
  }
  scriptValuesRender();
  return body;
}

/** 入口：切到价值表页并取一次载荷（重进也重取，不缓存跨页面）。 */
async function scriptValuesShow() {
  show("view-script-values");
  return scriptValuesLoad();
}

/* ---------------------------------------------------------------- 编辑 */

/** 全量生效表（POST 的唯一载荷形状）：skills 逐条 enabled / rarity，relics 逐条 enabled。 */
function scriptValuesFullTable(payload) {
  const skills = {};
  for (const row of (payload && payload.rows) || []) {
    skills[row.id] = { enabled: Boolean(row.enabled), rarity: row.rarity };
  }
  const relics = {};
  for (const row of (payload && payload.relics) || []) {
    relics[row.id] = Boolean(row.enabled);
  }
  return { skills, relics };
}

/** 左键一格 = 切换启用 / 禁用（零请求）。 */
function scriptValuesToggle(skillId) {
  const sv = scriptValuesState();
  if (!sv.payload || sv.payload.locked) return false;
  const found = scriptValuesRowOf(sv.payload, skillId);
  if (!found) return false;
  found.row.enabled = !found.row.enabled;
  scriptValuesRender();
  return true;
}

/** 右键一格 = 稀有度循环 普通→稀有→史诗→传说→普通（遗物没有稀有度；零请求）。 */
function scriptValuesCycle(skillId) {
  const sv = scriptValuesState();
  if (!sv.payload || sv.payload.locked) return false;
  const found = scriptValuesRowOf(sv.payload, skillId);
  if (!found || found.kind === "relic") return false;
  const row = found.row;
  const at = SCRIPT_VALUES_RARITY_ORDER.indexOf(row.rarity);
  row.rarity = SCRIPT_VALUES_RARITY_ORDER[(at + 1) % SCRIPT_VALUES_RARITY_ORDER.length];
  // 售价跟着变：价从服务端的 prices 表里读（不乘、不猜）。
  const prices = (sv.payload && sv.payload.prices) || {};
  if (Number.isInteger(prices[row.rarity])) row.price = prices[row.rarity];
  const catalog = state.script.catalog;
  if (catalog && catalog[row.id]) catalog[row.id].rarity = row.rarity;
  scriptValuesRender();
  return true;
}

/** 势力复选：一颗一颗切换（并集；一颗不选 = 全部）。 */
function scriptValuesToggleKingdom(kingdom) {
  const sv = scriptValuesState();
  if (!KINGDOM_LABELS[kingdom]) return false;
  if (sv.kings.has(kingdom)) sv.kings.delete(kingdom);
  else sv.kings.add(kingdom);
  scriptValuesRender();
  return true;
}

/** 全开 / 全关：只作用于**这次筛出来的技能**（遗物另有自己的段）。 */
function scriptValuesToggleAll() {
  const sv = scriptValuesState();
  if (!sv.payload || sv.payload.locked) return false;
  const rows = scriptValuesFilteredSkills(sv);
  if (!rows.length) return false;
  const allOff = rows.every((row) => !row.enabled);
  for (const row of rows) row.enabled = allOff;
  scriptValuesRender();
  return true;
}

/** 保存到当前槽位：一条 POST（全量生效表），回包后 ★ 移到该槽。 */
async function scriptValuesSave() {
  const sv = scriptValuesState();
  const payload = sv.payload;
  if (!payload || sv.busy || payload.locked) return null;
  sv.busy = true;
  sv.error = "";
  scriptValuesRender();
  let body = null;
  try {
    body = await post("/api/script-values/preset", {
      slot: sv.slot,
      table: scriptValuesFullTable(payload),
    });
    scriptValuesAdopt(body);
    sv.slot = Number.isInteger(body && body.active) ? body.active : sv.slot;
    sv.hint = `已保存到槽位 ${sv.slot + 1}（该槽生效）。`;
  } catch (error) {
    sv.error = `保存失败：${error && error.message ? error.message : "未知错误"}`;
    // 409 = 存档出现了（例如另一个窗口刚开了档）：把整份载荷收下来，切成只读态。
    if (error && error.body && error.body.value_table_locked) {
      scriptValuesAdopt(error.body);
      sv.hint = SCRIPT_VALUES_LOCKED_TEXT;
    }
  } finally {
    sv.busy = false;
  }
  scriptValuesRender();
  return body;
}

/** 解锁：先取一次存档（`ok` 一态的 DELETE 要带 revision），确认后删档并重取载荷。 */
async function scriptValuesUnlock() {
  const sv = scriptValuesState();
  if (!sv.payload || !sv.payload.locked || sv.busy) return null;
  await scriptLoadSave();
  return scriptConfirm({
    kind: "values-unlock",
    dismissible: true,
    title: "放弃存档并解锁价值表",
    text: SCRIPT_VALUES_LOCKED_TEXT,
    actions: [
      {
        label: "确认",
        primary: true,
        run: async () => {
          scriptCloseConfirm();
          await scriptAbandonSave();
          await scriptValuesLoad();
          return null;
        },
      },
      {
        label: "取消",
        ghost: true,
        run: () => {
          scriptCloseConfirm();
          return null;
        },
      },
    ],
  });
}

/* ---------------------------------------------------------------- 渲染 */

/** 服务端声明的槽位个数（`payload.slot_count`）；缺失 / 非整数 ⇒ 按静态壳的上限。
 *
 *  这一个是**唯一的读数口**：顶部槽位键按它隐藏 / 显示，槽数差异提示也按它判，
 *  不把 5 再抄进第二处判据。
 */
function scriptValuesSlotCount(payload) {
  const count = payload ? Number(payload.slot_count) : NaN;
  return Number.isInteger(count) && count >= 0 ? count : SCRIPT_VALUES_SLOT_BUTTONS;
}

/** 顶部固定区（静态节点，永不重铺）：只改文字 / class / aria-pressed。 */
function scriptValuesRenderTop(sv) {
  const payload = sv.payload;
  const locked = Boolean(payload && payload.locked);
  const slotCount = scriptValuesSlotCount(payload);
  const slotsMismatch = Boolean(payload) && slotCount !== SCRIPT_VALUES_SLOT_BUTTONS;
  const view = $("view-script-values");
  if (view) view.classList.toggle("locked", locked);

  const banner = $("script-values-banner");
  if (banner) banner.hidden = !locked;
  const bannerText = $("script-values-banner-text");
  if (bannerText) bannerText.textContent = SCRIPT_VALUES_LOCKED_TEXT;
  const unlock = $("btn-script-values-unlock");
  if (unlock) unlock.disabled = sv.busy;

  // 五颗势力复选键：标签来自 `KINGDOM_LABELS`（全仓唯一一份中文表）。
  for (const kingdom of Object.keys(KINGDOM_LABELS)) {
    const button = $(`script-values-kingdom-${kingdom}`);
    if (!button) continue;
    const on = sv.kings.has(kingdom);
    button.textContent = kingdomLabel(kingdom);
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", on ? "true" : "false");
    button.disabled = sv.busy;
  }

  // 槽位键：静态壳铺 `SCRIPT_VALUES_SLOT_BUTTONS` 颗，**实际槽数只认服务端 `slot_count`**
  // ——多出的按钮隐藏（不删节点、不重铺顶栏）。★ = active（`payload.active`），
  // 高亮 = 正在编辑（`sv.slot`）。
  for (let index = 0; index < SCRIPT_VALUES_SLOT_BUTTONS; index += 1) {
    const button = $(`script-values-slot-${index}`);
    if (!button) continue;
    const shown = index < slotCount;
    button.hidden = !shown;
    const summary = ((payload && payload.slots) || [])
      .find((slot) => slot.index === index) || {};
    const active = summary.active === true;
    button.textContent = active ? `槽位 ${index + 1} ★` : `槽位 ${index + 1}`;
    button.classList.toggle("on", shown && index === sv.slot);
    button.classList.toggle("active-slot", active);
    button.setAttribute("aria-pressed", shown && index === sv.slot ? "true" : "false");
    button.setAttribute("data-differences", String(summary.differences || 0));
    button.disabled = sv.busy;
  }

  const rows = scriptValuesFilteredSkills(sv);
  const off = rows.filter((row) => !row.enabled).length;
  const toggle = $("btn-script-values-toggle");
  if (toggle) {
    const allOff = rows.length > 0 && rows.every((row) => !row.enabled);
    toggle.textContent = allOff
      ? `全开（这次筛出的 ${rows.length} 条）`
      : `全关（这次筛出的 ${rows.length} 条）`;
    toggle.disabled = sv.busy || locked || rows.length === 0;
  }
  const count = $("script-values-count");
  if (count) {
    count.textContent = payload
      ? `显示 ${rows.length} / ${(payload.rows || []).length} · 已禁 ${off}`
      : "未取到价值表";
  }

  const save = $("btn-script-values-save");
  if (save) {
    save.textContent = `保存到槽位 ${sv.slot + 1}`;
    save.disabled = sv.busy || locked || !payload;
  }

  const legend = $("script-values-legend");
  if (legend) {
    const prices = (payload && payload.prices) || {};
    const weights = (payload && payload.weights) || {};
    const priceText = SCRIPT_VALUES_RARITY_ORDER
      .map((rarity) => `${scriptValuesRarityLabel(rarity)} ${prices[rarity] ?? "—"}`)
      .join(" / ");
    const weightText = SCRIPT_VALUES_RARITY_ORDER
      .map((rarity) => `${weights[rarity] ?? "—"}`)
      .join(" / ");
    legend.textContent = payload
      ? `一张表两用：${priceText}；抽取权重 ${weightText}`
      : "";
  }

  const hint = $("script-values-hint");
  if (hint) {
    const notes = [];
    if (sv.hint) notes.push(sv.hint);
    // 槽数对不上时在这里明说（服务端新 / 旧、静态壳固定 5 颗，两边都要说清）。
    if (slotsMismatch) {
      notes.push(`服务端提供 ${slotCount} 个槽位，界面壳固定 ${SCRIPT_VALUES_SLOT_BUTTONS} 个。`);
    }
    hint.textContent = notes.join(" ");
  }
  const error = $("script-values-error");
  if (error) {
    error.hidden = !sv.error;
    error.textContent = sv.error || "";
  }
}

/** 重铺后把可见性闸门装回去：只有进入列表视口的史诗 / 传说格才跑动效。
 *
 *  价值表每次检索 / 切槽都整块重铺，所以这里先 `disconnect()` 旧的，再按新的 `.sv-anim`
 *  重新 observe。没有 `IntersectionObserver` 的浏览器一次性点亮全部，交给
 *  `prefers-reduced-motion` 与 `.off` 兜底（不会因为缺观察器就丢掉静态材质）。
 */
function scriptValuesMountFx() {
  if (SCRIPT_VALUES_FX_OBSERVER) {
    SCRIPT_VALUES_FX_OBSERVER.disconnect();
    SCRIPT_VALUES_FX_OBSERVER = null;
  }
  const grid = $("script-values-grid");
  if (!grid) return null;
  const animated = [];
  for (let index = 0; index < grid.children.length; index += 1) {
    const cell = grid.children[index];
    if (cell && cell.classList && cell.classList.contains("sv-anim")) animated.push(cell);
  }
  if (typeof IntersectionObserver !== "function") {
    for (const cell of animated) cell.classList.add("is-live");
    return null;
  }
  const list = $("script-values-list");
  SCRIPT_VALUES_FX_OBSERVER = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      entry.target.classList.toggle("is-live", entry.isIntersecting);
    }
  }, { root: list || null, rootMargin: "120px 0px", threshold: 0 });
  for (const cell of animated) SCRIPT_VALUES_FX_OBSERVER.observe(cell);
  return null;
}

/** 列表区（内滚）：格子网格 + 遗物段；只重铺这里，顶部固定区不动。 */
function scriptValuesRenderList(sv) {
  const grid = $("script-values-grid");
  const relics = $("script-values-relics");
  if (!grid || !relics) return;
  if (SCRIPT_VALUES_FX_OBSERVER) {
    SCRIPT_VALUES_FX_OBSERVER.disconnect();
    SCRIPT_VALUES_FX_OBSERVER = null;
  }
  grid.innerHTML = "";
  relics.innerHTML = "";
  if (!sv.payload) {
    grid.appendChild(scriptValuesMessage("价值表未加载（见上方提示）。"));
    return;
  }
  const skills = scriptValuesFilteredSkills(sv);
  if (!skills.length) grid.appendChild(scriptValuesMessage("没有匹配的技能。"));
  for (const row of skills) grid.appendChild(scriptValuesCell(row, "skill"));
  const shownRelics = scriptValuesFilteredRelics(sv);
  if (!shownRelics.length) relics.appendChild(scriptValuesMessage("没有匹配的遗物。"));
  for (const row of shownRelics) relics.appendChild(scriptValuesCell(row, "relic"));
  scriptValuesMountFx();
}

function scriptValuesRender() {
  const sv = scriptValuesState();
  scriptValuesRenderTop(sv);
  scriptValuesRenderList(sv);
  return null;
}

/* ---------------------------------------------------------------- 接线 */

/** 事件目标 → 网格里的一格（委托：格子上不逐条挂监听，重铺不丢处理器）。 */
function scriptValuesCellTarget(target, root) {
  const cell = target && typeof target.closest === "function"
    ? target.closest("[data-skill]")
    : null;
  if (!cell) return null;
  for (let node = cell; node; node = node.parentNode) {
    if (node === root) return cell;
  }
  return null;
}

/** 列表容器上的两条委托：左键切换启用、右键循环稀有度（`contextmenu` 挡系统菜单）。 */
function wireScriptValuesCells(root) {
  if (!root) return null;
  root.addEventListener("click", (event) => {
    const cell = scriptValuesCellTarget(event && event.target, root);
    if (!cell) return null;
    scriptValuesToggle(cell.getAttribute("data-skill"));
    return null;
  });
  root.addEventListener("contextmenu", (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const cell = scriptValuesCellTarget(event && event.target, root);
    if (!cell) return null;
    scriptValuesCycle(cell.getAttribute("data-skill"));
    return null;
  });
  return null;
}

/** 接线（`main.js:wire()` 里调一次）：入口键、顶部固定区的静态键、列表委托、导航三键。 */
function wireScriptValues() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  on("btn-script-values", () => scriptValuesShow());
  on("btn-script-values-save", () => scriptValuesSave());
  on("btn-script-values-toggle", () => scriptValuesToggleAll());
  on("btn-script-values-unlock", () => scriptValuesUnlock());
  for (const kingdom of Object.keys(KINGDOM_LABELS)) {
    on(`script-values-kingdom-${kingdom}`, () => scriptValuesToggleKingdom(kingdom));
  }
  for (let index = 0; index < SCRIPT_VALUES_SLOT_BUTTONS; index += 1) {
    on(`script-values-slot-${index}`, () => scriptValuesLoad(index));
  }
  const search = $("script-values-search");
  if (search) {
    search.addEventListener("input", () => {
      const sv = scriptValuesState();
      sv.search = String(search.value || "");
      scriptValuesRender();
    });
  }
  wireScriptValuesCells($("script-values-grid"));
  wireScriptValuesCells($("script-values-relics"));
  on("script-values-nav-lobby", () => { show("lobby"); loadRuns(); });
  on("script-values-nav-table", () => show("table"));
  on("script-values-nav-replay", () => {
    show("replay");
    loadRuns();
    renderReplay();
  });
  scriptValuesRender();
  return null;
}

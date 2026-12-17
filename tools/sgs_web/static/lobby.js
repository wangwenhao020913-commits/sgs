/* SGS 前端 · 开局页：人数 / 点将 / 建局。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------------------------ 开局 */

function seedOptions() {
  const count = Number($("in-players").value);
  const select = $("in-seat");
  const previous = select.value;
  select.innerHTML = "";
  // 身份由 `_deal_identities` 按 seed 洗牌后逐座发放（座位只有下标固定）：座位 0
  // **不是**固定的主公；2 人局则是无身份局。两种情况都不该在座位号后面挂身份标签。
  for (let seat = 0; seat < count; seat += 1) {
    const option = document.createElement("option");
    option.value = String(seat);
    option.textContent = String(seat);
    select.appendChild(option);
  }
  if (previous && Number(previous) < count) select.value = previous;
}

/** 点将列表：把服务端下发的**版本平铺清单**铺成选项（`id` 是值、名称是给人看的字）。
 *
 * 目录是"按真名分组的版本"（票 13）：点将仍按**单版**选，故这里平铺一次；显示名
 * 用数据里的 `name`（标准版「关羽」/ 界版「界关羽」），两版在同一个下拉里分得清。
 */
function fillHeroOptions() {
  const select = $("in-my-hero");
  if (!select) return;
  const previous = select.value;
  select.innerHTML = "";
  const versions = heroVersions();
  for (const hero of versions) {
    const option = document.createElement("option");
    option.value = hero.id;
    option.textContent = hero.name;
    select.appendChild(option);
  }
  const known = versions.some((hero) => hero.id === previous);
  select.value = known ? previous : (versions[0] || {}).id || "";
  // ui-one-screen 票 03：右栏「我的武将 + 技能全文」跟着这个下拉走。换人 / 换座位 / 开关
  // 点将都要重画，而 `main.js:wire()` 只给 `in-my-hero` 挂了 `syncPoolHint`，故这里补挂
  // 一次（幂等；`fillHeroOptions` 是目录到货时的那一次，早于点将开关的第一次重画）。
  wireLobbyHeroPanel();
  renderLobbyHeroPanel();
  syncLobbyToolrow();
}

/** 拉一次点将列表；失败只提示、不挡住开局（列表空 ⇒ 开关自然点不出东西）。 */
async function loadHeroCatalog() {
  try {
    const body = await api("/api/heroes");
    state.heroCatalog = (body && body.heroes) || [];
  } catch (error) {
    state.heroCatalog = [];
    $("lobby-hint").textContent = `点将列表拉取失败：${error.message}`;
  }
  fillHeroOptions();
  syncPointjiang();
  // 目录也可能比存档先到（两个请求并行）：到货后把将池面板补画一次。
  renderHeroPool();
}

/** 开关的**唯一**落点：关了 = 置灰选将列表 + 建局不带 `my_hero`（纯随机）＋ 右栏换成空态。 */
function syncPointjiang() {
  const on = !!($("in-pointjiang") || {}).checked;
  const select = $("in-my-hero");
  if (select) select.disabled = !on;
  syncPoolHint();  // 手选也占一个真名，可用真名数要跟着重算
  // ui-one-screen 票 03：点将关着 ⇒ 右栏是「随机发将」空态（空态不编数据）；
  // 工具行「点将 W」那句也在这里跟着开关 / 人选走。
  renderLobbyHeroPanel();
  syncLobbyToolrow();
  // ui-one-screen 票 04：绿框 = 「我的武将」当前值（spec §8 R5）⇒ 开关一变列表要重画
  // （关了 = 没有当前值 = 绿框消失；开了 = 那一格带绿框）。
  renderHeroPool();
  return on;
}

/** 牌堆档位列表：把服务端下发的档位铺成选项（`id` 是值，标签 / 说明也来自服务端）。 */
function fillDeckOptions() {
  const select = $("in-deck-profile");
  if (!select) return;
  const previous = select.value;
  select.innerHTML = "";
  for (const deck of state.deckCatalog) {
    const option = document.createElement("option");
    option.value = deck.id;
    option.textContent = deck.name;
    if (deck.description) option.title = deck.description;
    select.appendChild(option);
  }
  const known = state.deckCatalog.some((deck) => deck.id === previous);
  const fallback = state.deckCatalog.find((deck) => deck.default) || state.deckCatalog[0];
  select.value = known ? previous : (fallback && fallback.id) || "";
}

/** 拉一次牌堆档位列表；失败只提示、不挡住开局（选项空 ⇒ 建局不带档位 = 默认档）。 */
async function loadDeckCatalog() {
  try {
    const body = await api("/api/decks");
    state.deckCatalog = (body && body.decks) || [];
  } catch (error) {
    state.deckCatalog = [];
    $("lobby-hint").textContent = `牌堆档位拉取失败：${error.message}`;
  }
  fillDeckOptions();
}

/* -------------------------------------------------------- 将池预设（M6 票 13）
 *
 * spec D5 / D6：开局页常驻 **5 个将池预设槽位**；选中某个槽位即**实时编辑**该槽位的
 * 禁将集合（版本粒度：点一格 = 禁掉这一版，禁用即灰），点「保存」**覆盖**该槽位并置为
 * active，下次打开自动加载 active。禁将**只作用于随机配将**，手选无视它。
 *
 * 本地态只住页面：`slots` 是每个槽位的禁将数组，`selected` 是正在编辑的槽位；服务端
 * 存档的 `active` 是**上次保存**的槽位。改槽位 / 划格子只改本地，保存才落盘。
 * 真名池不足（可用真名 < 座位数）时开局页**先拦**：实时提示 + 提交时不发建局请求，
 * 服务端（引擎侧）对同一条件也 fail-closed——两层判据一致。
 */

/** 存档请求失败时的兜底槽位数（服务端才是真源；这里只保证面板不空、开局仍可用）。 */
const HERO_POOL_FALLBACK_SLOTS = 5;

/** 将池面板的本地编辑态（缺省 5 空槽、选中 0）；用户交互前也可能被读，故惰性初始化。 */
function heroPools() {
  if (!state.heroPools) {
    const slots = [];
    for (let at = 0; at < HERO_POOL_FALLBACK_SLOTS; at += 1) slots.push([]);
    state.heroPools = { slots, active: 0, selected: 0 };
  }
  return state.heroPools;
}

/** 目录里的**版本平铺清单**（点将下拉 / 手选真名回查用）：组 → 版本，并带上真名。 */
function heroVersions() {
  const out = [];
  for (const group of state.heroCatalog) {
    for (const version of group.versions) {
      out.push({
        id: version.id,
        name: version.name,
        version: version.version,
        true_name: group.true_name,
      });
    }
  }
  return out;
}

/** 当前选中槽位的禁将集合（**编辑中的实时值**：保存前不代表已落盘的存档）。 */
function currentBans() {
  const pools = heroPools();
  return pools.slots[pools.selected] || [];
}

/** 把服务端存档 / 响应装进本地态：槽位数组复制一份（不共享服务端响应的引用）。 */
function applyHeroPools(presets) {
  const rawSlots = (presets && presets.slots) || [];
  const count = rawSlots.length || HERO_POOL_FALLBACK_SLOTS;
  const slots = [];
  for (let at = 0; at < count; at += 1) {
    const slot = rawSlots[at] || {};
    slots.push((slot.banned_heroes || []).slice());
  }
  let active = Number.isInteger(presets && presets.active) ? presets.active : 0;
  active = Math.min(Math.max(active, 0), slots.length - 1);
  // 启动 / 保存后选中的就是 active（"自动加载上次保存的将池"）。
  state.heroPools = { slots, active, selected: active };
}

/** 5 个槽位按钮：点一下就切到那个槽位编辑（不落盘；active 用 ★ 标出）。 */
function renderPoolSlots() {
  const box = $("pool-slots");
  if (!box) return;
  const pools = heroPools();
  box.innerHTML = "";
  for (let at = 0; at < pools.slots.length; at += 1) {
    const button = document.createElement("button");
    button.type = "button";
    button.classList.add("tab", "pool-slot");
    if (at === pools.selected) button.classList.add("on");
    if (at === pools.active) button.classList.add("active");
    button.textContent = `槽位 ${at + 1}`;
    button.title = at === pools.active
      ? "上次保存的槽位（下次打开自动加载）"
      : `编辑槽位 ${at + 1}（点保存才覆盖它）`;
    button.setAttribute("aria-current", at === pools.selected ? "true" : "false");
    button.addEventListener("click", () => selectPoolSlot(at));
    box.appendChild(button);
  }
  const save = $("btn-pool-save");
  if (save) save.textContent = `保存到槽位 ${pools.selected + 1}`;
}

/** 切槽位：只是换编辑对象，**不保存**（保存是显式动作）。 */
function selectPoolSlot(index) {
  const pools = heroPools();
  if (!Number.isInteger(index) || index < 0 || index >= pools.slots.length) return;
  pools.selected = index;
  renderPoolSlots();
  renderHeroPool();
}

/** 划 / 恢复一个**版本**格：禁将粒度是版本（spec D5），一行真名可以只剩一版可用。 */
function togglePoolBan(heroId) {
  const bans = currentBans();
  const at = bans.indexOf(heroId);
  if (at >= 0) bans.splice(at, 1);
  else bans.push(heroId);
  renderHeroPool();
}

/* ------------------------------------------------------ 将池窗的筛选（票 04 / spec A6）
 *
 * 筛选态只住页面（不落盘）：`search` 是搜索串、`kings` 是勾中的势力集合（空 = 全部）、
 * `composing` 是输入法合成期闸门。判据全部落在 `state.heroCatalog`（`/api/heroes`）的
 * `versions[].name` / `versions[].kingdom` 上——**不查真名、不查 id**（spec §8 R3）。
 */
function poolFilter() {
  if (!state.poolFilter) state.poolFilter = { search: "", kings: new Set(), composing: false };
  return state.poolFilter;
}

/** 当前筛选出来的行：每行 = 真名组 + 命中筛选的版本子集（原型 `visibleRows`）。
 *
 * 两条筛选都只认版本口径：
 *  - 搜索 = **版本显示名**子串、大小写不敏感、输一个字即可（「马」命中「司马懿」，这是要的；
 *    「界」命中界版）——不查真名、不查 id；
 *  - 势力 = 复选取**并集**，一颗都不选 = 不筛。
 * 一行的版本全被筛掉 ⇒ 这一行不出现。
 */
function poolVisibleRows() {
  const filter = poolFilter();
  const query = String(filter.search || "").trim().toLowerCase();
  const rows = [];
  for (const group of state.heroCatalog) {
    let versions = group.versions;
    if (filter.kings.size) {
      versions = versions.filter((version) => filter.kings.has(version.kingdom));
    }
    if (query) {
      versions = versions.filter(
        (version) => String(version.name || "").toLowerCase().includes(query));
    }
    if (versions.length) rows.push({ group, versions });
  }
  return rows;
}

/** 「我的武将」**生效中**的当前值（版本 id）：点将关着 = 没有当前值（随机发将）。
 *
 * 绿框跟它走（spec §8 R5）：所以被禁的版本也可以带绿框，而关掉点将开关时绿框一起消失
 * ——绿框是"当前值"，不是粘在格子上的装饰，也不是"未禁"的对立物。
 */
function poolPickedId() {
  if (!($("in-pointjiang") || {}).checked) return null;
  return ($("in-my-hero") || {}).value || null;
}

/** 读数 + 全开关键面：**只改这两个节点的文字**，不重建固定区（搜索框 / 势力键都不碰）。
 *
 * 全开/关是**一颗单一动作键**（不参与上面的复选）：文案跟着当前动作走——筛出来的版本
 * 全被禁 ⇒ 下一击是「全开」，否则「全关」；作用范围明写进括号（spec §8 R4）。
 */
function syncPoolReadout(rows, banned) {
  const ids = rows.flatMap((entry) => entry.versions.map((version) => version.id));
  const allBanned = ids.length > 0 && ids.every((id) => banned.has(id));
  const all = $("btn-pool-all");
  if (all) {
    all.textContent = `${allBanned ? "全开" : "全关"}（这次筛出的 ${ids.length} 个版本）`;
    all.disabled = ids.length === 0;
  }
  const count = $("pool-count");
  if (count) {
    // 读数只放「这次筛出来多少」+ 禁了多少（槽位号在窗头那句里，别重复挤占固定行）。
    // 「已禁」口径来自 `poolSummaryStats()`（工具行摘要那一份，不另算一份）。
    const stats = poolSummaryStats();
    count.textContent = `显示 ${rows.length} 真名 / ${ids.length} 版本 · 已禁 ${stats.banned}`;
  }
  return null;
}

/** 按真名分组的将池列表 + 读数：**列表 + 读数的唯一重绘口**（原型 `poolListRender`）。
 *
 * 画面分两层（spec §3.1 / A6b 的硬纪律，别改成"整块 innerHTML 重铺"）：
 *  - 固定区（搜索框 / 六颗势力键 / 全开关键 / 读数）是**静态节点**：本函数只改全开关键
 *    与读数的文字，**从不碰搜索框**。输入事件也只调本函数 ⇒ 中文输入法的合成会话不会被打断；
 *  - 列表 `#hero-pool` 整块重铺，行里的事件全挂在这个容器上（委托）⇒ 重绘不丢处理器。
 *
 * 行形状不变（票 20 的烟测 ⓪22 / ⓪23 钉着）：一行 = 真名 + 每个（筛出来的）版本一格，
 * 行 `children.length === versions.length + 1` —— **不靠包装节点凑**。
 * 版本格：左键 = 禁 / 恢复，右键 = 点将（绿框 = 「我的武将」当前值）。
 */
function renderHeroPool() {
  const box = $("hero-pool");
  const rows = poolVisibleRows();
  const banned = new Set(currentBans());
  const picked = poolPickedId();
  if (box) {
    box.innerHTML = "";
    for (const entry of rows) {
      const row = document.createElement("div");
      row.classList.add("pool-row");
      row.setAttribute("data-true-name", entry.group.true_name);
      const label = document.createElement("span");
      label.classList.add("pool-name");
      label.textContent = entry.group.true_name;
      row.appendChild(label);
      let available = 0;
      for (const version of entry.versions) {
        const isBanned = banned.has(version.id);
        if (!isBanned) available += 1;
        const cell = document.createElement("button");
        cell.type = "button";
        cell.classList.add("pool-version");
        if (isBanned) cell.classList.add("banned");
        if (picked && picked === version.id) cell.classList.add("picked");
        cell.textContent = version.name;
        cell.setAttribute("data-hero-id", version.id);
        cell.setAttribute("aria-pressed", isBanned ? "false" : "true");
        cell.title = isBanned
          ? `已禁用：${version.name}（左键恢复、右键点将这一版）`
          : `可被随机抽到：${version.name}（左键禁用、右键点将这一版）`;
        row.appendChild(cell);
      }
      if (available === 0) row.classList.add("all-banned");
      box.appendChild(row);
    }
  }
  syncPoolReadout(rows, banned);
  syncLobbyToolrow();
  syncPoolHint();
  return null;
}

/** 全开 / 全关：**一颗单一动作键**，只作用于**当前筛出来的版本**（spec §8 R4）。
 *
 * 若它们全被禁 ⇒ 全开，否则全禁（原型 `pool-all` 的语义）；别的势力 / 别的真名的禁将
 * 状态一个都不动。落盘仍是唯一一条 `saveHeroPool()`（用户点保存键），这里**不自动保存**。
 */
function poolToggleAll() {
  const ids = poolVisibleRows()
    .flatMap((entry) => entry.versions.map((version) => version.id));
  if (!ids.length) return null;
  const bans = currentBans();
  const banned = new Set(bans);
  const allBanned = ids.every((id) => banned.has(id));
  for (const id of ids) {
    const at = bans.indexOf(id);
    if (allBanned) {
      if (at >= 0) bans.splice(at, 1);
    } else if (at < 0) {
      bans.push(id);
    }
  }
  renderHeroPool();
  return null;
}

/** 右键点将（spec §8 R5）：把该版本写进 `#in-my-hero` 的当前值，右栏跟着换。
 *
 * 三件事按顺序做：① 点将开关先打开（否则下拉是置灰的、看着像没反应——原型 `pickHero` 的
 * 修法）；② 下拉切到这一版（`syncPointjiang` 是开关的唯一落点，它顺带重画右栏与工具行）；
 * ③ 重绘列表，让**绿框**落到这一格。点将**无视禁将**（`heroPick()` 的既有判据不动）：
 * 被禁的版本格照样能点将、照样带绿框。
 */
function poolPickHero(heroId) {
  const version = heroVersionById(heroId);
  if (!version) return null;
  const toggle = $("in-pointjiang");
  if (toggle) toggle.checked = true;
  const select = $("in-my-hero");
  if (select) {
    select.disabled = false;
    select.value = heroId;
  }
  syncPointjiang();   // 开关的唯一落点：右栏 / 工具行 / 提示跟着重画
  renderHeroPool();   // 绿框 = 「我的武将」当前值（重绘时读出来）
  const hint = $("pool-hint");
  if (hint) hint.textContent = `已点将：${version.name}（右键换人；保存键才落盘）`;
  return null;
}

/** 列表行的**委托点**：从事件目标向上找到那一格版本（带 `data-hero-id` 的那个节点）。
 *
 * 真名行（`span.pool-name`）与行本身没有这个属性 ⇒ 左键 / 右键都**不响应**（右键不许
 * "点空"）。不用 `closest`：这条判据真正的语义是"事件从格子冒泡到列表容器"。
 */
function poolCellFrom(target, list) {
  for (let node = target; node && node !== list; node = node.parentNode) {
    if (node.getAttribute && node.getAttribute("data-hero-id")) return node;
  }
  return null;
}

/** 将池窗的一次性接线（搜索框 / 六颗势力键 / 全开关键 / 列表容器）。
 *
 * 为什么在加载期只挂一次：这几颗节点写死在 `index.html` 里、**永不重建**——中文输入
 * （spec §3.1）要的就是这个：`input` 只重绘列表与读数，搜索框还是同一个节点、焦点不丢。
 * 列表行反过来**每次重绘都换新节点**，所以行里的事件只能挂容器（委托）。
 */
let poolWindowWired = false;

function wirePoolWindow() {
  if (poolWindowWired) return null;
  poolWindowWired = true;
  const search = $("pool-search");
  if (search) {
    // 合成期闸门（原型 `poolOpen` 的修法）：拼音还没选字时重排列表会打断候选会话，
    // 故合成中**不筛**，等 `compositionend` 再筛一次。
    search.addEventListener("compositionstart", () => { poolFilter().composing = true; });
    search.addEventListener("compositionend", () => {
      poolFilter().composing = false;
      poolFilter().search = search.value;
      renderHeroPool();
    });
    search.addEventListener("input", () => {
      if (poolFilter().composing) return;
      poolFilter().search = search.value;
      renderHeroPool();
    });
  }
  for (const kingdom of Object.keys(KINGDOM_LABELS)) {
    const button = $(`pool-kingdom-${kingdom}`);
    if (!button) continue;
    // 中文标签只有 `KINGDOM_LABELS` 一份（票 03 那张）：静态 markup 里留空，这里按表填。
    button.textContent = kingdomLabel(kingdom);
    button.addEventListener("click", () => {
      const filter = poolFilter();
      if (filter.kings.has(kingdom)) filter.kings.delete(kingdom);
      else filter.kings.add(kingdom);
      // 复选：只改这一颗自己的 aria-pressed（列表另画），不重铺固定区。
      button.setAttribute("aria-pressed", filter.kings.has(kingdom) ? "true" : "false");
      renderHeroPool();
    });
  }
  const all = $("btn-pool-all");
  if (all) all.addEventListener("click", () => poolToggleAll());
  const list = $("hero-pool");
  if (list) {
    // 左键 = 禁 / 恢复（版本粒度）；右键 = 点将。两条都走**容器上的委托**。
    list.addEventListener("click", (event) => {
      const cell = poolCellFrom(event && event.target, list);
      if (!cell) return null;
      togglePoolBan(cell.getAttribute("data-hero-id"));
      return null;
    });
    list.addEventListener("contextmenu", (event) => {
      const cell = poolCellFrom(event && event.target, list);
      if (!cell) return null;   // 真名行右键不响应（也不拦默认菜单）
      if (event.preventDefault) event.preventDefault();
      poolPickHero(cell.getAttribute("data-hero-id"));
      return null;
    });
  }
  return null;
}

/** 手选的那个版本（开关关着 = null）；容量判据要它的**真名**（手选先占真名）。 */
function heroPick() {
  if (!($("in-pointjiang") || {}).checked) return null;
  const id = ($("in-my-hero") || {}).value;
  return heroVersions().find((version) => version.id === id) || null;
}

/** 开局的**客户端**拦截判据：真名池不够就返回可读原因；够 ⇒ null。
 *
 * 两条规则（都只重算引擎已有的判据，不新增规则）：
 * - **3 人 = 斗地主**（doudizhu 票 09 / spec §1.5 / Q18）：`5+1+1` 门——点将关：真名池 ≥ 7
 *   （5 个候选 + 2 个 AI 将）；点将开：`|真名池 \ {被点真名}| ≥ 6`（被点真名占 1 个名额）。
 *   点将**忽略禁将**（被点版本全禁也照发），故被点真名从池的集合里单独扣掉；不足时给
 *   `数量不足（5+1+1）` 这句固定文案；
 * - **其它人数**（身份局 / 无身份局）：真名池 = 至少一版未被禁的真名；手选先占真名
 *   （即使它两版都被禁，玩家点名要的版本照发，那个真名也算一个座位）⇒ 可用真名 ≥ 座位数。
 *
 * 与引擎的判据同义（3 人 ↔ 候选拍 `doudizhu_draw` 的 `5+1+1` 门；其它人数 ↔
 * `deal_heroes` 的真名池门）。目录没拉到时返回 null——客户端不瞎猜，服务端仍会 fail-closed。
 * 这是前端唯一重复引擎规则的地方，阈值由 `tests/test_lobby_pool_contract.py` 逐边界比对：
 * 改动本函数要让那条契约测试继续红绿一致，别只改这一边。
 */
function poolBlockReason() {
  if (!state.heroCatalog.length) return null;
  const seats = Number(($("in-players") || {}).value) || 0;
  if (!seats) return null;
  const banned = new Set(currentBans());
  // 真名池 = 至少一版未被禁的真名（禁将是版本粒度，两条规则都读这一份集合）。
  const usable = new Set();
  for (const group of state.heroCatalog) {
    if (group.versions.some((version) => !banned.has(version.id))) usable.add(group.true_name);
  }
  const picked = heroPick();
  if (seats === DOUDIZHU_PLAYER_COUNT) {
    // 点将开：被点真名占 7 个名额里的 1 个 ⇒ 扣除它之后要 ≥ 6；点将关：真名池 ≥ 7。
    const others = new Set(usable);
    if (picked) others.delete(picked.true_name);
    const available = picked ? others.size : usable.size;
    const needed = picked ? 6 : 7;
    if (available >= needed) return null;
    return `真名数量不足（5+1+1）：本局需要 5 个候选真名 + 2 个 AI 将`
      + `${picked ? "（被点的真名另占 1 个名额）" : ""}，`
      + `当前将池只有 ${available} 个可用真名`
      + `（把某个真名的全部版本都禁掉会把它移出可用池；点将的真名另算）。`;
  }
  if (picked) usable.add(picked.true_name);
  if (usable.size >= seats) return null;
  return `可用真名不足：当前将池只有 ${usable.size} 个可用真名，本局需要 ${seats} 个座位`
    + `（把某个真名的全部版本都禁掉会把它移出可用池；手选的真名始终算一个）。`;
}

/** 将池面板的提示行：正常时是用法提示，真名池不足时变成可读的拒绝原因。 */
function syncPoolHint() {
  const hint = $("pool-hint");
  if (!hint) return;
  const reason = poolBlockReason();
  hint.textContent = reason
    || "点版本格 = 禁掉该版本（灰）；禁将只影响随机配将，手选不受影响。";
  hint.classList.toggle("warn", Boolean(reason));
}

/** 拉存档（5 槽 + active）；失败也把面板画成 5 个空槽，不挡住开局。 */
async function loadHeroPools() {
  let failure = null;
  try {
    const body = await api("/api/hero-presets");
    applyHeroPools(body && body.presets);
  } catch (error) {
    applyHeroPools(null);
    failure = `将池存档读取失败：${error.message}`;
  }
  renderPoolSlots();
  renderHeroPool();
  if (failure && $("pool-hint")) $("pool-hint").textContent = failure;
}

/** 保存当前槽位（**覆盖**它并置为 active）；服务端回读的该槽集合是唯一真源。
 *
 * 只回填**刚保存的那一槽**：别的槽位可能还有没保存的本地编辑，保存一槽不该把它们
 * 悄悄抹掉（切回那一槽时看到的仍是自己改到一半的样子；刷新才回到存档）。
 */
async function saveHeroPool() {
  const hint = $("pool-hint");
  const pools = heroPools();
  if (hint) hint.textContent = "正在保存将池…";
  try {
    const body = await post("/api/hero-presets", {
      slot: pools.selected,
      banned_heroes: currentBans().slice(),
    });
    const saved = (body && body.presets) || null;
    const slot = saved && saved.slots ? saved.slots[pools.selected] : null;
    if (slot) pools.slots[pools.selected] = (slot.banned_heroes || []).slice();
    if (saved && Number.isInteger(saved.active)) pools.active = saved.active;
    renderPoolSlots();
    renderHeroPool();
    if (hint) hint.textContent = `已保存到槽位 ${pools.selected + 1}（下次打开自动加载）`;
  } catch (error) {
    if (hint) hint.textContent = `将池保存失败：${error.message}`;
  }
}

/** 开局表单 → 建局请求体（`POST /api/sessions`）。两拍共用这一份：3 人斗地主的候选拍
 *  原样送来（`my_hero` / `banned_heroes` / 种子 / 牌堆档位都在里面），提交拍再加
 *  `chosen_hero` 与候选拍返回的 `seed`（候选拍的同一份输入才抽得回同一份签）。
 *
 *  `my_hero`：点将开关关着 ⇒ `null`，服务端走**纯随机**那条老路径（票 19）。
 *  `banned_heroes`：送的是**当前选中槽位正在编辑的集合**（不一定是已保存的 active）；
 *  服务端把它冻结进这一局的会话配置，开局后再改存档不影响本局（M6 票 13）。
 *  `deck_profile`：选项由 `GET /api/decks` 铺出来；没铺到（拉取失败）就不带，服务端按
 *  内容包默认档（doudizhu 票 01 起 = standard_ex_160）建局。 */
function lobbyRequestPayload() {
  const seedRaw = $("in-seed").value.trim();
  const timeout = Number($("in-timeout").value);
  return {
    player_count: Number($("in-players").value),
    ai: $("in-ai").value,
    human_seat: Number($("in-seat").value),
    timeout_seconds: timeout > 0 ? timeout : null,
    seed: seedRaw === "" ? null : Number(seedRaw),
    my_hero: syncPointjiang() ? $("in-my-hero").value || null : null,
    banned_heroes: currentBans().slice(),
    deck_profile: $("in-deck-profile").value || null,
  };
}

/** 建局入口。两个调用点：开局页表单的 submit（带事件）与**终局出口**的「新开一局」
 * （`letter-fx.js:letterFxExitNewGame`，传 `null`——它复用表单当前值，不回到开局页）。
 *
 * 返回**失败原因**（`null` = 已经开起来 / 已进 5 选 1 / 已把提示写到 `#lobby-hint`）：
 * 终局出口据此把原因写进面板脚注（不静默）。表单 submitted 那条路不看返回值，
 * 文案照旧落在 `#lobby-hint`。 */
async function startGame(event) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  // 真名池不足 ⇒ 开局页**先拦**（与引擎侧同一判据）：不发建局请求、不创建会话。
  const blocked = poolBlockReason();
  if (blocked) {
    $("lobby-hint").textContent = blocked;
    return blocked;
  }
  const payload = lobbyRequestPayload();
  // 3 人 = 斗地主模式（doudizhu 票 09 / spec §3.1–3.2）：先走**候选拍**抽 5 个候选，
  // 玩家 5 选 1 之后才建局（`doudizhuChooseHero`），这一支到这里就结束——不直接建局。
  if (payload.player_count === DOUDIZHU_PLAYER_COUNT) {
    const draft = await startDoudizhuDraft(payload);
    return draft ? null : ($("lobby-hint").textContent || "建局失败");
  }
  $("lobby-hint").textContent = "正在建局…";
  try {
    const body = await post("/api/sessions", payload);
    // 换会话 + 回放 + 切页只有一份实现（M7 票 23 起剧本战斗也从这条路口进牌桌）。
    startSessionView(body);
    $("lobby-hint").textContent = "";
    return null;
  } catch (error) {
    $("lobby-hint").textContent = `建局失败：${error.message}`;
    return `建局失败：${error.message}`;
  }
}

/* ------------------------------------------ 斗地主 5 选 1（doudizhu 票 09 / spec §3.2–3.3）
 *
 * 3 人斗地主是**两拍**：候选拍 `POST /api/doudizhu/draft` 抽身份 + 5 个候选 + 2 个 AI 将
 * （**不建局**，回包带种子）；玩家在面板窗里 5 选 1，点中那一个才 `POST /api/sessions`
 * （带 `chosen_hero` + 候选拍的同一粒种子）。候选名单只活在这次开局里：服务端不把它写进
 * header / 记录流，最终 3 将 + 身份才进。取消 / 关窗 = 回开局页，**不建局**。
 */

const DOUDIZHU_PLAYER_COUNT = 3;
/** 5 选 1 的窗名（写进 `#script-confirm` 的 `data-dialog`；与剧本三选一同一个壳）。 */
const DOUDIZHU_PICK_DIALOG = "doudizhu-pick";

/** 等待 5 选 1 的那一份候选拍回包：`{payload, draft}`（`null` = 没在选将）。
 *  `payload` 是候选拍的**同一份**请求体 + 候选拍返回的 `seed`；提交拍只多加 `chosen_hero`。 */
let doudizhuPending = null;

/** 提示同一句写两处：开局页的 `#lobby-hint` + 候选窗里的 `#doudizhu-pick-hint`（窗压在上面）。 */
function doudizhuPickStatus(text) {
  const lobbyHint = $("lobby-hint");
  if (lobbyHint) lobbyHint.textContent = text || "";
  const pickerHint = $("doudizhu-pick-hint");
  if (pickerHint) pickerHint.textContent = text || "";
  return text || "";
}

/** 候选拍（第一拍）：`POST /api/doudizhu/draft`——只抽签，**不建局**。
 *
 * 回包带种子（种子留空时由服务端现生成）/ 地主席位 / 5 个候选 / 2 个 AI 将；存进
 * `doudizhuPending` 并打开 5 选 1 的面板窗。失败 ⇒ 回开局页提示，一个会话都不建。 */
async function startDoudizhuDraft(payload) {
  $("lobby-hint").textContent = "正在抽候选…";
  let draft = null;
  try {
    draft = await post("/api/doudizhu/draft", payload);
  } catch (error) {
    doudizhuPending = null;
    $("lobby-hint").textContent = `建局失败：${error.message}`;
    return null;
  }
  doudizhuPending = { payload: { ...payload, seed: draft.seed }, draft };
  openDoudizhuChooser(draft);
  $("lobby-hint").textContent = "";
  return draft;
}

/** 候选拍回包 → 人类座位**自己的那一边**（`地主` / `农民`）。
 *
 * 身份在斗地主里**全员明置**（spec §1.1 / PvE 现状即如此），故候选窗里给玩家看自己的身份
 * 不是泄露；只报自己这一边，不印座位号、不揭别人是谁。读的是候选拍回包的 `identities`
 * （逐座 `ally` / `enemy`）与 `human_seat`——服务端已经给出的那两格，不另猜模式。 */
function doudizhuMyIdentityLabel(draft) {
  const seat = Number((draft || {}).human_seat) || 0;
  const identities = draft && Array.isArray(draft.identities) ? draft.identities : [];
  const side = identities[seat];
  if (side === "enemy") return "地主";
  if (side === "ally") return "农民";
  return "";
}

/** 5 选 1 的候选卡（一格）：名字 / 势力 / 体力 + 立绘，**不把技能描述铺在卡里**。
 *
 * 卡片本体只留立绘与最小元数据（五张并排，技能全文铺进来会每行只剩几个字）；悬停 / 键盘
 * 聚焦这一格 ⇒ `doudizhuDetailShow(heroId)` 把技能全文填进**窗内共享的宽详情**
 * （`#doudizhu-detail`：住候选网格里、绝对定位 + `pointer-events: none`，不占流、不改窗
 * 大小、不产生滚动条；允许出框）；移开 / 失焦 ⇒ `doudizhuDetailHide()`。数据全来自
 * `/api/heroes` 的展示面（与右栏「我的武将」同一份：`heroVersionById` / `lobbyPortraitBox`）
 * ——前端不查表、不抄名字。一格就是一颗 `button`（`data-hero-id` = 版本 id）：点一下 = 提交
 * （这一票没有第二步确认）。 */
function doudizhuChooserCard(heroId) {
  const version = heroVersionById(heroId);
  const card = document.createElement("button");
  card.type = "button";
  card.className = "doudizhu-choice";
  card.setAttribute("data-hero-id", heroId);
  const name = document.createElement("span");
  name.className = "doudizhu-choice-name";
  name.textContent = version ? version.name : heroId;
  card.appendChild(name);
  if (version) {
    const meta = document.createElement("span");
    meta.className = "dim";
    const kingdom = kingdomLabel(version.kingdom);
    const hp = Number(version.hp) || 0;
    const hpMax = Number(version.hp_max) || 0;
    meta.textContent = `${kingdom ? `${kingdom} · ` : ""}${hp} / ${hpMax} 体力`;
    card.appendChild(meta);
    const portrait = document.createElement("span");
    portrait.className = "portrait-box doudizhu-choice-portrait";
    lobbyPortraitBox(portrait, version, "portrait-box doudizhu-choice-portrait");
    card.appendChild(portrait);
  }
  card.addEventListener("click", () => doudizhuChooseHero(heroId));
  card.addEventListener("mouseenter", () => doudizhuDetailShow(heroId));
  card.addEventListener("mouseleave", () => doudizhuDetailHide());
  card.addEventListener("focus", () => doudizhuDetailShow(heroId));
  card.addEventListener("blur", () => doudizhuDetailHide());
  return card;
}

/** 把一格候选的技能全文填进**窗内共享的宽详情**（全窗只有一个该节点，不每格各造一个）。
 *
 * 内容是 `/api/heroes` 的 `skills[]`：技能名 + 服务端 `description_segments` 全文（与右栏
 * 「我的武将」同一份 `lobbySkillSegments`）；不新开数据通道、前端零正则。 */
function doudizhuDetailRender(version) {
  const detail = $("doudizhu-detail");
  if (!detail) return null;
  detail.innerHTML = "";
  if (!version) return null;
  const title = document.createElement("span");
  title.className = "doudizhu-detail-name";
  title.textContent = version.name || "";
  detail.appendChild(title);
  const skills = Array.isArray(version.skills) ? version.skills : [];
  if (!skills.length) {
    const none = document.createElement("span");
    none.className = "dim";
    none.textContent = "这个武将在数据表里没有技能。";
    detail.appendChild(none);
    return detail;
  }
  for (const skill of skills) {
    const skillName = document.createElement("span");
    skillName.className = "sn";
    skillName.textContent = skill.name || skill.id || "";
    detail.appendChild(skillName);
    const desc = document.createElement("span");
    desc.className = "sd";
    lobbySkillSegments(desc, skill);
    detail.appendChild(desc);
  }
  return detail;
}

/** 悬停 / 聚焦一格 ⇒ 打开共享宽详情（`hidden` 是显隐的唯一读口；节点不在 ⇒ 零动作）。 */
function doudizhuDetailShow(heroId) {
  const detail = $("doudizhu-detail");
  if (!detail) return null;
  const version = heroVersionById(heroId);
  if (!version) {
    detail.hidden = true;
    return null;
  }
  doudizhuDetailRender(version);
  detail.hidden = false;
  return detail;
}

/** 移开 / 失焦 ⇒ 收起共享宽详情（浮层 `pointer-events: none`，不吸指针、不产生滚动）。 */
function doudizhuDetailHide() {
  const detail = $("doudizhu-detail");
  if (detail) detail.hidden = true;
  return null;
}

/** 5 选 1 的面板窗：仿 `script-lobby.js` 的 3 选 1 形状（提示行 + 候选格 + 取消）。
 *
 * 走开局页唯一的 `panelOpen` 调用点（`openLobbyWindow` 的现拼规格），不新造第二套模态；
 * 五格候选 = 候选拍返回的 5 个版本 id（点将开的第 1 位就是被点的版本）。窗里明示**玩家
 * 自己的身份**（地主 / 农民，身份全员明置；`identities` + `human_seat` 来自候选拍回包）：
 * 用户验收 2026-12（票 09 评审修复 3）——候选窗里要看得到自己这一局站哪边。
 *
 * **窗要够大、详情要够宽、全程不许滚动、详情不改窗大小**（用户验收 2 + 追加）：窗用 `L`
 * 档并加 `[data-dialog="doudizhu-pick"]` 的 `1240 × 760 dsu` 覆盖（`style.css`），五张
 * 立绘卡并排；技能全文住网格里的**共享宽详情** `#doudizhu-detail`（`800 dsu`、绝对定位 +
 * `pointer-events: none`，出流 ⇒ 不撑大窗 / 不触发滑块；「允许出框」——它长了就伸到窗外）。 */
function openDoudizhuChooser(draft) {
  const candidates = (draft && draft.candidates) || [];
  const myLabel = doudizhuMyIdentityLabel(draft);
  const hint = document.createElement("p");
  hint.id = "doudizhu-pick-hint";
  hint.className = "dim";
  hint.textContent = "5 选 1：点一名武将上牌桌（候选名单不进记录流；悬停看技能详情；点「取消」回开局页）。";
  const identity = document.createElement("p");
  identity.id = "doudizhu-pick-identity";
  identity.className = "doudizhu-pick-identity";
  identity.textContent = myLabel ? `你的身份：${myLabel}` : "";
  const choices = document.createElement("div");
  choices.className = "doudizhu-choices";
  for (const heroId of candidates) {
    choices.appendChild(doudizhuChooserCard(heroId));
  }
  // 全窗唯一一份宽详情：住在候选网格里（CSS 绝对定位、`pointer-events: none`，出流 ⇒ 不撑大
  // 窗、不出滑块；默认 `hidden`，悬停 / 聚焦一格才填内容）。**不在每张卡里各造一个**。
  const detail = document.createElement("div");
  detail.id = "doudizhu-detail";
  detail.className = "doudizhu-detail";
  detail.hidden = true;
  choices.appendChild(detail);
  const body = document.createElement("div");
  body.className = "doudizhu-picker";
  body.appendChild(identity);
  body.appendChild(hint);
  body.appendChild(choices);
  return openLobbyWindow({
    size: "L",
    title: "斗地主 · 5 选 1",
    dialog: DOUDIZHU_PICK_DIALOG,
    // 窗头报「你的身份 + 候选数」：身份全员明置（spec §1.1），只报自己这一边、不印座位号。
    hint: `${myLabel ? `你的身份：${myLabel} · ` : ""}候选 ${candidates.length} 名`,
    body: [body],
    actions: [{ label: "取消", ghost: true, run: () => doudizhuCancelPick() }],
  });
}

/** 5 选 1 的提交拍：点中哪一个就提交哪一个（`POST /api/sessions` + `chosen_hero` + 同一粒种子）。
 *
 * 唯一建局的一步：候选拍只存 `doudizhuPending`，不建局；这里才换会话 + 切牌桌。 */
async function doudizhuChooseHero(heroId) {
  const pending = doudizhuPending;
  if (!pending || !heroId) return null;
  const payload = { ...pending.payload, chosen_hero: heroId };
  doudizhuPickStatus("正在建局…");
  try {
    const body = await post("/api/sessions", payload);
    doudizhuPending = null;
    if (typeof panelClose === "function") panelClose();
    if (typeof restashLobbyWindows === "function") restashLobbyWindows();
    startSessionView(body);
    doudizhuPickStatus("");
    return body;
  } catch (error) {
    doudizhuPickStatus(`建局失败：${error.message}`);
    return null;
  }
}

/** 取消 5 选 1：回开局页（候选作废、面板收起），**不建局**——一个请求都不发。 */
function doudizhuCancelPick() {
  doudizhuPending = null;
  if (typeof panelClose === "function") panelClose();
  if (typeof restashLobbyWindows === "function") restashLobbyWindows();
  doudizhuPickStatus("已取消：没有建局（候选作废，回开局页重新开始）。");
  return null;
}

/* ------------------------------------- 开局页一屏（ui-one-screen 票 03 / spec A5）
 *
 * 版式：常驻工具行（三颗入口键，位置永不变）→ 左栏「开一局」+「将池」/ 右栏
 * 「我的武将 + 技能全文」。数据全来自票 01 的 `/api/heroes` version 展示面（`kingdom` /
 * `hp` / `hp_max` / `skills[]`）与既有 `state.heroCatalog` / `state.heroPools`——前端不查表、
 * 不派生第二份数据。判据是「内容长短不改按钮位置」（原型 `geometry-tables.md` 表 C）：
 * 名字块与技能全文各有自己的滚动区，两侧面板与左侧表单不动。
 */

/** 势力枚举值 → 中文标签（**全仓唯一一份**：票 04 的将池窗、票 06 的技能浮层复用这张表）。
 *
 * 键顺序 = 界面上的分组顺序（魏 / 蜀 / 吴 / 群 / 神 / 魔）：将池窗的势力筛选键按它铺。
 * 服务端给的是 `kingdom.value`（`wei` / `shu` / `wu` / `qun` / `shen` / `mo`）；未知值不编标签
 * （落到「其他」桶——枚举变了宁可显示得难看，也不猜成某个势力）。
 */
const KINGDOM_LABELS = { wei: "魏", shu: "蜀", wu: "吴", qun: "群", shen: "神", mo: "魔" };

/** 势力枚举值 → 中文标签；未知 / 缺字段 ⇒ 空串（不编名字）。 */
function kingdomLabel(kingdom) {
  return KINGDOM_LABELS[kingdom] || "";
}

/** 版本 id → 目录里那条 version（带票 01 的展示面）；未知 id ⇒ null。 */
function heroVersionById(heroId) {
  if (!heroId) return null;
  for (const group of state.heroCatalog) {
    for (const version of group.versions) {
      if (version.id === heroId) return version;
    }
  }
  return null;
}

/** 右栏要画的那个版本：`#in-my-hero` 的当前值；点将关着 ⇒ null（随机发将，空态）。 */
function lobbyHeroPick() {
  if (!($("in-pointjiang") || {}).checked) return null;
  return heroVersionById(($("in-my-hero") || {}).value);
}

/** 换人 / 换座位 / 换点将开关都要重画右栏。`main.js:wire()` 只给下拉挂了 `syncPoolHint`，
 *  故这条补挂在本文件里（目录到货时挂一次，幂等；下拉节点本身不会被重建）。 */
let lobbyHeroPanelWired = false;

function wireLobbyHeroPanel() {
  if (lobbyHeroPanelWired) return null;
  lobbyHeroPanelWired = true;
  for (const id of ["in-my-hero", "in-seat", "in-players"]) {
    const node = $(id);
    if (node) node.addEventListener("change", () => {
      renderLobbyHeroPanel();
      // 票 04：绿框 = 「我的武将」的当前值，下拉一变列表里那一格就要跟着换。
      if (id === "in-my-hero") renderHeroPool();
    });
  }
  wireLobbyCrop();
  return null;
}

/** 座位下拉的当前值（0 基下标，与表单选项文案同源）；空 ⇒ 「—」。 */
function seatChoice() {
  const select = $("in-seat");
  const value = select ? String(select.value) : "";
  return value === "" ? "—" : value;
}

/** 右栏上半：势力徽记 / 名字 / 体力点（`hp / hp_max`，pips 按上限画、按当前体力点亮）/ 一句说明。 */
function renderLobbyHeroPanel() {
  const version = lobbyHeroPick();
  const kingdom = $("lobby-hero-kingdom");
  const name = $("lobby-hero-name");
  const hpLabel = $("lobby-hero-hp-label");
  const pips = $("lobby-hero-hp");
  const hint = $("lobby-hero-hint");
  const seat = $("lobby-hero-seat");
  const hand = $("lobby-hero-handlimit");
  const hp = version ? Number(version.hp) || 0 : 0;
  const hpMax = version ? Number(version.hp_max) || 0 : 0;
  if (kingdom) {
    // 徽记复用既有 `.kingdom`（势力底色是表里既有那套，不新增颜色变量）；标签只有
    // `KINGDOM_LABELS` 一份。`data-kingdom` 留枚举值原样，便于对着载荷核对。
    kingdom.className = version && kingdomLabel(version.kingdom)
      ? `kingdom ${version.kingdom}` : "kingdom";
    kingdom.textContent = version ? kingdomLabel(version.kingdom) : "";
    if (version && version.kingdom) kingdom.setAttribute("data-kingdom", version.kingdom);
    else kingdom.removeAttribute("data-kingdom");
  }
  if (name) name.textContent = version ? version.name : "随机发将";
  // 体力一律印 `hp / hp_max` 两个数：神甘宁那种 3/6 的初始体力和上限不是一回事。
  if (hpLabel) hpLabel.textContent = version ? `${hp} / ${hpMax} 体力` : "";
  if (pips) {
    pips.innerHTML = "";
    for (let at = 0; at < hpMax; at += 1) {
      const pip = document.createElement("span");
      pip.className = at < hp ? "pip" : "pip off";
      pips.appendChild(pip);
    }
  }
  if (hint) {
    hint.textContent = version
      ? "点将已开：这一栏跟着「我的武将」走，切下拉即可换人。"
      : "点将关着：本局随机发将，技能全文要等点将开了才看得到。";
  }
  if (seat) seat.textContent = `座位 ${seatChoice()}`;
  // 手牌上限 = 当前体力（规则恒定，不是第二份数据）。
  if (hand) hand.textContent = version ? `手牌上限 ${hp}` : "手牌上限 —";
  renderLobbySkills(version);
  // hero-portraits 票 02：立绘与作者页脚跟着同一个 `version` 换（点将关着 ⇒ 都是空位态）。
  renderLobbyPortrait(version);
  renderLobbyAuthor(version);
  // 2026-12-04：牌桌立绘特写的入口 / 预览跟着同一个版本换。
  renderLobbyCrop(version);
  return null;
}

/** 右栏下格左侧：立绘。有图 ⇒ 一张 `<img>`；无图 / 缺索引 ⇒ **同一个盒子**的空位态。
 *
 * 盒子是 `index.html` 里那个静态的 `#lobby-portrait`（`class="portrait-box"`）；
 * 「有图 / 空位」的两种形状由 `core.js:fillPortraitBox` 一手落（与详情窗同源；票 08 起
 * 牌桌不出立绘，不在这条路上）：
 *  - 有图 ⇒ 一张 `<img>`，`src = /art/<索引里的相对路径>`（原样拼，不猜）；
 *  - 无图 ⇒ 清空子节点 + `data-empty="1"`——**没有 img 就没有网络请求**。
 *
 * 两态共用同一套 class / 同一个盒子（盒子只在 `style.css` 的
 * `.design-canvas .lobby-row > .portrait-box` 声明一次），所以有图 / 无图两局版式不跳。
 * 垫片里这是可核的：同一个节点、同一套 class、两次渲染只差 `data-empty` 一个属性。
 */
function renderLobbyPortrait(version) {
  lobbyPortraitBox($("lobby-portrait"), version, "portrait-box");
  return null;
}

/** 首页 / 斗地主 5 选 1 候选卡共用的立绘盒：`fillPortraitBox` 在 lobby.js 只许有**这一个**
 *  调用点（`tests/test_web_static.py` 的「造图两处」清单：首页 + 详情；牌桌走
 *  `applyHeroPortrait`）。`version` 是 `/api/heroes` 的一条展示面（名字是立绘索引的键）。 */
function lobbyPortraitBox(box, version, boxClass) {
  return fillPortraitBox(box, version && version.name, boxClass);
}

/* ------------------------------------------------ 牌桌立绘特写（2026-12-04）

   用户口径：牌桌武将块要**局部放大的立绘**，放大位置在开局界面调、调完保持。

   这一块只负责**调**：一个 69×94 的牌桌比例预览（`.hero-portrait`，与牌桌同一套
   background-size / background-position），拖动 = 平移取景，滚轮 / 滑杆 = 缩放；
   每次变化走 `saveHeroCrop`（`core.js`）：localStorage 立即生效 + **服务端防抖 300 ms**
   整表覆盖（`PUT /api/hero-crops` → `state/hero-crops.json`，用户 2026-12-04 第 3 条：
   换端口 / 重启不许丢）。这里**不碰** `state.view`——是纯显示偏好。

   预览与牌桌的取景公式必须同源：`background-size: zoom×100% auto` +
   `background-position: x% y%`。拖动换算里的溢出量按同一组数反推，故拖多少、画面走多少。
*/

/** 立绘原图比例（`pic/portraits` 都是 530×750；预览纵向溢出按它算）。 */
const LOBBY_CROP_RATIO = 530 / 750;
let lobbyCropWired = false;
let lobbyCropOpen = false;
let lobbyCropDrag = null;

function lobbyCropName(version) {
  return version && version.name ? String(version.name) : "";
}

function lobbyCropAvailable(version) {
  const entry = lobbyPortraitEntry(version);
  return Boolean(entry && entry.portrait);
}

/** 特写入口 / 弹层的显隐与内容。换人、开关点将、打开 / 收起都走这一条。 */
function renderLobbyCrop(version) {
  const button = $("btn-lobby-crop");
  const panel = $("lobby-crop");
  if (!button || !panel) return null;
  const available = lobbyCropAvailable(version);
  button.hidden = !available;
  if (!available) {
    lobbyCropOpen = false;
  }
  if (!available || !lobbyCropOpen) {
    panel.hidden = true;
    button.setAttribute("aria-expanded", "false");
    return null;
  }
  panel.hidden = false;
  button.setAttribute("aria-expanded", "true");
  renderLobbyCropPreview(version);
  return null;
}

/** 预览 = 牌桌取景：同一个 `applyHeroPortrait`、同一份 localStorage 参数。
 *
 * 预览比牌桌那块小，但**有效倍率是同一档**（`core.js:HERO_CROP_REFERENCE_DSUS`），所以这里
 * 看到的就是牌桌上看到的那一截；源图不够大被封顶时，读数把请求值、实际值和源图宽一起写。 */
function renderLobbyCropPreview(version) {
  const name = lobbyCropName(version);
  const view = $("lobby-crop-view");
  if (!view || !name) return null;
  const crop = heroCropFor(name);
  applyHeroPortrait(view, name);
  const range = $("lobby-crop-zoom");
  if (range) range.value = String(crop.zoom);
  renderLobbyCropReadout(crop);
  return crop;
}

/** 读数（请求倍率 · 位置；封顶了就把实际倍率与原因写上）。滑块不动，只重写这一格。 */
function renderLobbyCropReadout(crop) {
  const readout = $("lobby-crop-readout");
  const view = $("lobby-crop-view");
  if (!readout) return null;
  const value = crop || heroCropFor(lobbyCropName(lobbyHeroPick()));
  const zoom = Number(view && view.getAttribute("data-crop-zoom"));
  const natural = Number(view && view.getAttribute("data-crop-natural-width"));
  readout.textContent = heroCropReadoutText(value, zoom, natural);
  return null;
}

/** 保存一份新取景并重画预览（调用方给的是完整 `{zoom,x,y}`；归一 / 钳制在 core）。 */
function setLobbyCrop(next) {
  const name = lobbyCropName(lobbyHeroPick());
  if (!name) return null;
  saveHeroCrop(name, next);
  renderLobbyCropPreview(lobbyHeroPick());
  return null;
}

function lobbyCropSetOpen(open) {
  lobbyCropOpen = Boolean(open);
  renderLobbyCrop(lobbyHeroPick());
  return null;
}

/** 拖动预览：横向 / 纵向各按「放大后溢出的那一截」换算成百分比。
 *
 * 换算用**实际画出来的倍率**（`data-crop-zoom`，封顶后）：源图不够大被封顶时，预览里那截就
 * 是牌桌上那截；再按请求倍率换算，拖动速度会跟画面差一截。缩放回 1 以后没得拖，那一轴不动。 */
function lobbyCropPointerDown(event) {
  if (!event || event.button !== 0) return;
  const view = $("lobby-crop-view");
  const name = lobbyCropName(lobbyHeroPick());
  if (!view || !name) return;
  const crop = heroCropFor(name);
  const effective = Number(view.getAttribute("data-crop-zoom"));
  lobbyCropDrag = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    rect: view.getBoundingClientRect(),
    zoom: effective > 0 ? Math.min(crop.zoom, effective) : crop.zoom,
    crop: { zoom: crop.zoom, x: crop.x, y: crop.y },
  };
  view.classList.add("is-dragging");
  try {
    view.setPointerCapture(event.pointerId);
  } catch (error) {
    /* 垫片 / 老浏览器没有指针捕获：拖动仍按 pointermove 走 */
  }
  if (event.preventDefault) event.preventDefault();
  return null;
}

function lobbyCropPointerMove(event) {
  const drag = lobbyCropDrag;
  if (!drag || !event || event.pointerId !== drag.pointerId) return null;
  const width = Math.max(1, drag.rect.width);
  const height = Math.max(1, drag.rect.height);
  const zoom = drag.zoom > 0 ? drag.zoom : drag.crop.zoom;
  const overflowX = Math.max(0, width * (zoom - 1));
  const overflowY = Math.max(0, (width * zoom) / LOBBY_CROP_RATIO - height);
  const dx = event.clientX - drag.startX;
  const dy = event.clientY - drag.startY;
  const clamp = (value) => Math.min(100, Math.max(0, value));
  // 溢出不足 1px ⇒ 这一轴没有可拖的余量（缩到 1 倍时就是如此），保持原值不跳。
  setLobbyCrop({
    zoom: drag.crop.zoom,
    x: overflowX > 1 ? clamp(drag.crop.x - (dx / overflowX) * 100) : drag.crop.x,
    y: overflowY > 1 ? clamp(drag.crop.y - (dy / overflowY) * 100) : drag.crop.y,
  });
  return null;
}

function lobbyCropPointerEnd(event) {
  const view = $("lobby-crop-view");
  if (view) {
    view.classList.remove("is-dragging");
    if (event && event.pointerId !== undefined) {
      try {
        view.releasePointerCapture(event.pointerId);
      } catch (error) {
        /* 没捕获过就忽略 */
      }
    }
  }
  lobbyCropDrag = null;
  return null;
}

function lobbyCropWheel(event) {
  if (!event) return null;
  const name = lobbyCropName(lobbyHeroPick());
  if (!name) return null;
  const crop = heroCropFor(name);
  const step = event.deltaY < 0 ? 0.08 : -0.08;
  if (event.preventDefault) event.preventDefault();
  setLobbyCrop({ ...crop, zoom: crop.zoom + step });
  return null;
}

function wireLobbyCrop() {
  if (lobbyCropWired) return null;
  lobbyCropWired = true;
  const button = $("btn-lobby-crop");
  const close = $("btn-lobby-crop-close");
  const reset = $("btn-lobby-crop-reset");
  const range = $("lobby-crop-zoom");
  const view = $("lobby-crop-view");
  if (button) {
    button.addEventListener("click", () => {
      lobbyCropSetOpen(!lobbyCropOpen);
    });
  }
  if (close) close.addEventListener("click", () => lobbyCropSetOpen(false));
  if (reset) {
    reset.addEventListener("click", () => {
      setLobbyCrop({ ...HERO_CROP_DEFAULT });
      lobbyCropSetOpen(true);
    });
  }
  if (range) {
    range.addEventListener("input", () => {
      const name = lobbyCropName(lobbyHeroPick());
      if (!name) return;
      const crop = heroCropFor(name);
      setLobbyCrop({ ...crop, zoom: Number(range.value) });
    });
  }
  if (view) {
    view.addEventListener("pointerdown", lobbyCropPointerDown);
    view.addEventListener("pointermove", lobbyCropPointerMove);
    view.addEventListener("pointerup", lobbyCropPointerEnd);
    view.addEventListener("pointercancel", lobbyCropPointerEnd);
    view.addEventListener("wheel", lobbyCropWheel, { passive: false });
  }
  // 源图解码完 / 窗口变了 ⇒ 有效倍率变：预览与读数跟着重贴（滑块与存着的值都不动）。
  if (typeof heroPortraitOnRefresh === "function") {
    heroPortraitOnRefresh(() => renderLobbyCropReadout(null));
  }
  return null;
}

/** 立绘索引里该版本的那一条。键是**显示名称**（与 `/api/heroes` 的 `version.name` 同源）；
 *  没有版本 / 没有索引 / 索引形状不对 ⇒ `null`（调用方一律当"无图、无作者"）。
 *
 *  查表本体在 `core.js:portraitEntryFor`（与详情窗读同一份 `state.portraits`）；
 *  这里只负责把"版本对象"翻成"显示名称"。 */
function lobbyPortraitEntry(version) {
  if (!version || !version.name) return null;
  return portraitEntryFor(version.name);
}

/** 技能面板最下方的作者页脚（spec §3.8 / 裁决 §7①）：`#lobby-author` 是 `#lobby-heroskills`
 *  的**最后一个子节点**。
 *
 *  **作者为空 ⇒ 一个节点都不建**（不是渲染一个空 div）：先把旧页脚摘掉，非空才 append——
 *  于是换人时旧作者的页脚不会留在面板底部（版式回到没有页脚的样子）。
 *  文本只来自索引里的 `author`，逐字写进 `textContent`（**零正则、零拼接、零截断**）。
 */
function renderLobbyAuthor(version) {
  const panel = $("lobby-heroskills");
  if (!panel) return null;
  const previous = Array.from(panel.children).find((child) => child.id === "lobby-author");
  if (previous) panel.removeChild(previous);
  const entry = lobbyPortraitEntry(version);
  const author = entry && typeof entry.author === "string" ? entry.author : "";
  if (!author) return null;
  const foot = document.createElement("div");
  foot.id = "lobby-author";
  foot.className = "author-foot";
  foot.textContent = author;
  panel.appendChild(foot);
  return null;
}

/** 右栏下半：技能全文。描述**原样印服务端给的文本**（spec §8 R7 / §2.4：前端零正则、零截断）。
 *
 * 文本取自 `/api/heroes` 每条技能的 `description_segments`（服务端 `descriptions.py` 按术语
 * 引号切好的段，票 01/02）：「普通段 `textContent`、术语段一个点线下划线的 `span`
 * （浮层宿主）」——前端不认得引号约定、也不做第二次裁切或切段。换行按 `pre-line` 渲染
 * （`style.css` 的 `.sd`）。每条技能的名字行旁挂一个「编辑」键（只在有版本时——点将关着
 * 的空态在上面那一支就 return 了，不挂键）。
 *
 * 换版本 / 关点将时把开着的文案窗（技能编辑器 / 术语小窗）收掉：它属于上一个版本（不串人），
 * 右键菜单也一起收起（术语 span 已经被重铺掉了）。
 */
function renderLobbySkills(version) {
  hideLobbyTermMenu();
  const box = $("lobby-skill-list");
  if (!box) return null;
  box.innerHTML = "";
  if (!version) {
    closeLobbyTextEditor();
    box.appendChild(lobbyNote("点将关着（随机发将）：技能全文要等点将开了才看得到。"));
    return null;
  }
  if (lobbyTextEditor && lobbyTextEditor.versionId !== version.id) closeLobbyTextEditor();
  const skills = Array.isArray(version.skills) ? version.skills : [];
  if (!skills.length) {
    box.appendChild(lobbyNote("这个武将在数据表里没有技能。"));
    return null;
  }
  for (const skill of skills) {
    const block = document.createElement("div");
    block.className = "skillblock";
    const head = document.createElement("div");
    head.className = "skillblock-head";
    const name = document.createElement("p");
    name.className = "sn";
    name.textContent = skill.name || skill.id || "";
    head.appendChild(name);
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "skill-edit";
    edit.textContent = "编辑";
    edit.setAttribute("data-skill-id", skill.id || "");
    edit.setAttribute("aria-label", `编辑「${skill.name || skill.id || ""}」的描述`);
    head.appendChild(edit);
    const desc = document.createElement("p");
    desc.className = "sd";
    lobbySkillSegments(desc, skill);
    block.appendChild(head);
    block.appendChild(desc);
    box.appendChild(block);
  }
  return null;
}

/** 空态 / 说明的一行（同一处造节点，省得各处手搓）。 */
function lobbyNote(text) {
  const note = document.createElement("p");
  note.className = "dim";
  note.textContent = text;
  return note;
}

/* ------------------------------- 开局页技能编辑 / 术语右键（skill-detail-ux 票 05，spec §2.6）
 *
 * ① **文字只照抄服务端分段**：普通段 = 文本节点（`textContent`），术语段 = `span.skill-term`
 *    （点线下划线的主题浮层宿主，解释就是服务端挂在段上的 `description`）。前端零正则、
 *    零裁切、零第二份文案——分段与解释都只来自 `/api/heroes`。
 * ② **落盘只有一个口**（`/api/skill-texts` 整表覆盖）：每次保存都**先 GET 当前整表再合并**，
 *    绝不拿自己缓存的旧表覆盖别人的改动；空文本不写（条目空了就从表里删掉）。保存成功后
 *    重取 `/api/heroes` 并重画技能全文——服务端叠加覆盖层后的下一次回包才是显示的真源。
 * ③ **窗口纪律**：编辑器与术语小窗都走 `panelOpen` 的唯一调用点（`openLobbyWindow`），
 *    不新造壳、不动 `#lobby-skill-list` 的滚动结构；两扇窗都只属于**当前选中的版本**
 *    （`renderLobbySkills` 换版本时收掉，不串人）。
 */

/** 技能编辑器的窗名（写进 `#script-confirm` 的 `data-dialog`；术语小窗另有一档）。 */
const LOBBY_SKILL_EDITOR_DIALOG = "skill-editor";

/** 术语小窗的窗名。 */
const LOBBY_TERM_EDITOR_DIALOG = "term-editor";

/** 当前开着的那扇文案窗（技能编辑器 / 术语小窗）；`null` = 没开。
 *
 *  `{kind: "skill", dialog, versionId, skillId, full, fields, error}` /
 *  `{kind: "term", dialog, versionId, name, input, error}`：`full` / `input` 是那个 textarea，
 *  `fields` 是逐级的 `{level, input}` 列表，`error` 是窗内那行可读提示。 */
let lobbyTextEditor = null;

/** 右键过的那条术语名（`#lobby-term-menu` 开了才有值）；`null` = 没右键过。 */
let lobbyTermMenuTarget = null;

/** 术语名 → 当前解释（来自服务端分段的 `description`，每次重铺技能全文时更新）。
 *
 *  「更改描述」小窗的**当前值**从这一格读（票面：当前解释来自服务端分段里带来的文本）——
 *  不查术语表、也不去读宿主属性（宿主属性名只住 `skill-tip.js`）。 */
const LOBBY_TERM_TEXTS = new Map();

/** 把一条技能的 `description_segments`（服务端切好的段）逐段铺进 `desc`。
 *
 * 普通段 = 纯文本节点；术语段 = `span.skill-term`（`lobbyTermSpan`）。换行（`\n`）原样留在
 * 文本里，由 `.sd` 的 `pre-line` 渲染——前端不切段、不认引号、不裁一个字节。
 *
 * 分段缺失（旧载荷 / 合成夹具）⇒ 原样印整段 `description`（与票 04 的详情行同一条读法：
 * 整段写 `textContent`，仍是服务端文本，不切段、不拼字）。 */
function lobbySkillSegments(desc, skill) {
  const segments = Array.isArray(skill.description_segments) ? skill.description_segments : [];
  if (!segments.length && skill.description) {
    desc.textContent = skill.description;
    return desc;
  }
  for (const segment of segments) {
    if (segment && segment.kind === "term") {
      desc.appendChild(lobbyTermSpan(segment));
    } else {
      desc.appendChild(document.createTextNode(segment && segment.text ? segment.text : ""));
    }
  }
  return desc;
}

/** 一个术语段：点线下划线的 `span.skill-term` + 主题浮层宿主（解释 = 服务端挂在段上的那份）。
 *
 *  `skillTipHost`（`skill-tip.js`）是唯一写宿主属性的地方；这里顺手把「术语名 → 当前解释」
 *  记进 `LOBBY_TERM_TEXTS`（右键「更改描述」小窗的初值）。 */
function lobbyTermSpan(segment) {
  const name = segment.text || "";
  const explanation = segment.description || "";
  const term = document.createElement("span");
  term.className = "skill-term";
  term.textContent = name;
  skillTipHost(term, "term", { name, desc: explanation });
  LOBBY_TERM_TEXTS.set(name, explanation);
  return term;
}

/** 编辑器的一个字段：小标题 + 多行 `textarea`（原样保留 `\n`）。
 *
 *  `field` = 写进 `data-skill-field` 的字段名；`level` 非空 ⇒ 逐级文案那一格（带 `data-level`，
 *  保存时按这个键收回 `levels`）。初值原样赋给 `.value`——空就是空，**不预填**、不 trim。 */
function lobbyEditorField(label, value, field, level) {
  const line = document.createElement("label");
  line.className = "skill-editor-field";
  const title = document.createElement("span");
  title.className = "skill-editor-label";
  title.textContent = label;
  line.appendChild(title);
  const input = document.createElement("textarea");
  input.className = "skill-editor-input";
  input.setAttribute("data-skill-field", field);
  if (level !== null && level !== undefined) {
    input.setAttribute("data-level", String(level));
  }
  input.value = value;
  line.appendChild(input);
  return { line, input };
}

/** 窗内的一行可读提示（保存失败）：只改这一格，不动本地显示、也不收窗。 */
function lobbyTextEditorError(state, message) {
  if (!state || !state.error) return null;
  state.error.textContent = message;
  state.error.hidden = false;
  return null;
}

/** GET 回来的整表 → 可改的副本（只认 `skills` / `terms` 两格，别的键不往服务端带）。
 *
 * **每次保存都现取**（`/api/skill-texts` 是整表覆盖：拿缓存的旧表会把别人的改动抹掉）。 */
function lobbyOverlayTable(current) {
  const source = current && typeof current === "object" ? current : {};
  const skills = source.skills && typeof source.skills === "object" ? { ...source.skills } : {};
  const terms = source.terms && typeof source.terms === "object" ? { ...source.terms } : {};
  return { skills, terms };
}

/** 当前选中版本里的一条技能（编辑器只编辑当前版本列出的技能）；找不到 ⇒ `null`。 */
function lobbySkillById(version, skillId) {
  if (!version || !skillId) return null;
  const skills = Array.isArray(version.skills) ? version.skills : [];
  return skills.find((skill) => skill && skill.id === skillId) || null;
}

/** 关掉票 05 的文案窗（技能编辑器 / 术语小窗）：清本地态；只有当前开着的是这两扇之一才收壳
 *  （别把别人的窗收掉——`#script-confirm` 那扇壳是三扇开局页窗共用的）。 */
function closeLobbyTextEditor() {
  const state = lobbyTextEditor;
  lobbyTextEditor = null;
  const dialog = $("script-confirm");
  if (state && dialog && dialog.hidden === false
      && dialog.getAttribute("data-dialog") === state.dialog) {
    panelClose();
  }
  return null;
}

/** 收起术语右键菜单（换人 / 重铺 / 点别处 / 开窗都走这一条）。 */
function hideLobbyTermMenu() {
  const menu = $("lobby-term-menu");
  if (menu) menu.hidden = true;
  lobbyTermMenuTarget = null;
  return null;
}

/** 右键技能全文里的术语 span：自定义菜单**只出**「更改描述」。
 *
 * `contextmenu` 的 `preventDefault` **只**在命中的 `.skill-term` 上（别处保持浏览器默认菜单）；
 * 没命中就把自定义菜单收起来（上一次开着的那份不再留在屏幕上）。 */
function lobbyTermContextMenu(event) {
  const target = event && event.target;
  const term = target && typeof target.closest === "function" ? target.closest(".skill-term") : null;
  const name = term ? term.textContent || "" : "";
  if (!name) {
    hideLobbyTermMenu();
    return null;
  }
  const menu = $("lobby-term-menu");
  if (!menu) {
    hideLobbyTermMenu();
    return null;
  }
  if (event.preventDefault) event.preventDefault();
  lobbyTermMenuTarget = name;
  menu.hidden = false;
  let x = Math.max(0, Number(event.clientX) || 0);
  let y = Math.max(0, Number(event.clientY) || 0);
  // 贴右边 / 下边右键时把菜单夹回视口里（读不到视口尺寸 / 尺寸时为 0 ⇒ 只按指针落点）。
  const menuWidth = Number(menu.offsetWidth) || 0;
  const menuHeight = Number(menu.offsetHeight) || 0;
  const viewWidth = Number(window.innerWidth) || 0;
  const viewHeight = Number(window.innerHeight) || 0;
  if (viewWidth > 0 && menuWidth > 0) x = Math.min(x, Math.max(0, viewWidth - menuWidth));
  if (viewHeight > 0 && menuHeight > 0) y = Math.min(y, Math.max(0, viewHeight - menuHeight));
  menu.style.left = `${x}px`;
  menu.style.top = `${y}px`;
  return null;
}

/** 菜单里那唯一一项「更改描述」：收起菜单 + 开术语小窗（当前解释 = 服务端分段带来的那份）。 */
function lobbyTermEdit() {
  const name = lobbyTermMenuTarget;
  if (!name) return null;
  hideLobbyTermMenu();
  return openLobbyTermEditor(name, LOBBY_TERM_TEXTS.get(name) || "");
}

/** 术语小窗（`panelOpen` 那一扇窗）：只读术语名 + 当前解释 textarea（可换行）+
 *  恢复默认 / 取消 / 保存。
 *
 *  保存只写覆盖层的 `terms`（术语自己的解释——不动技能 / 牌描述）；「恢复默认」把这条术语从
 *  `terms` 里删掉后整表保存（空文本不写）。 */
function openLobbyTermEditor(name, explanation) {
  if (!name) return null;
  hideLobbyTermMenu();
  const version = lobbyHeroPick();
  const wrap = document.createElement("div");
  wrap.className = "skill-editor term-editor";
  const nameLabel = document.createElement("p");
  nameLabel.className = "skill-editor-label";
  nameLabel.textContent = "术语（只读）";
  wrap.appendChild(nameLabel);
  const termName = document.createElement("p");
  termName.className = "term-editor-name";
  termName.textContent = name;
  wrap.appendChild(termName);
  const field = lobbyEditorField("当前解释", explanation || "", "term", null);
  wrap.appendChild(field.line);
  const error = document.createElement("p");
  error.className = "skill-editor-error dim";
  error.hidden = true;
  wrap.appendChild(error);
  const state = {
    kind: "term",
    dialog: LOBBY_TERM_EDITOR_DIALOG,
    versionId: version ? version.id : null,
    name,
    input: field.input,
    error,
  };
  lobbyTextEditor = state;
  openLobbyWindow({
    size: "M",
    title: `更改描述：${name}`,
    hint: "只改这个术语自己的解释（不动技能 / 牌描述）",
    dialog: LOBBY_TERM_EDITOR_DIALOG,
    body: [wrap],
    actions: [
      { label: "恢复默认", ghost: true, run: () => lobbyTermCommit(state, true) },
      { label: "取消", ghost: true, run: () => closeLobbyTextEditor() },
      { label: "保存", primary: true, run: () => lobbyTermCommit(state, false) },
    ],
  });
  return null;
}

/** 术语小窗的「保存」/「恢复默认」：先 GET 当前整表 → 改 `terms` 的这一条 → 整表 POST。
 *
 * 失败只写窗内可读提示（不改本地显示、不收窗）；成功后收起小窗并重取 `/api/heroes`
 * （技能全文里那条术语的悬停解释跟着换新）。空文本不写：清空 = 把这条从覆盖层里删掉。 */
async function lobbyTermCommit(state, restoreDefault) {
  if (!state) return null;
  if (state.error) state.error.hidden = true;
  const text = state.input.value;
  try {
    const current = await api("/api/skill-texts");
    const table = lobbyOverlayTable(current);
    if (restoreDefault || text === "") delete table.terms[state.name];
    else table.terms[state.name] = text;
    await post("/api/skill-texts", table);
  } catch (error) {
    lobbyTextEditorError(state, `保存失败：${error.message}`);
    return null;
  }
  closeLobbyTextEditor();
  await loadHeroCatalog();
  return null;
}

/** 一条技能的编辑器（`panelOpen` 那一扇窗）：一条技能一个编辑器。
 *
 *  - 「默认完整描述」textarea：初值 = 服务端下发的 `description`（可多行，原样保留 `\n`）；
 *  - 只有 `level_max > 1` 的技能再按 1..`level_max` 各级一个 textarea：初值取覆盖层
 *    `levels`（没填过就是空，**不预填**默认描述；文本自带「N级：」前缀由用户写，前端不加）；
 *  - 「保存」「取消」「恢复默认」（保存 / 恢复默认见 `lobbySkillCommit`）。
 *
 *  只改描述、不改技能名；只编辑当前选中版本列出的技能（换版本时收窗，见 `renderLobbySkills`）。 */
function openLobbySkillEditor(skill, version) {
  if (!skill || !skill.id || !version) return null;
  hideLobbyTermMenu();
  const wrap = document.createElement("div");
  wrap.className = "skill-editor";
  wrap.setAttribute("data-skill-id", String(skill.id));
  const nameLine = document.createElement("p");
  nameLine.className = "skill-editor-name";
  nameLine.textContent = skill.name || skill.id;
  wrap.appendChild(nameLine);
  const full = lobbyEditorField("默认完整描述", skill.description || "", "description", null);
  wrap.appendChild(full.line);
  const levelMax = Number(skill.level_max) || 0;
  const levels = skill.levels || {};
  const fields = [];
  if (levelMax > 1) {
    const hint = document.createElement("p");
    hint.className = "skill-editor-hint dim";
    hint.textContent = "逐级文案自带「N级：」前缀；没填过就是空（不预填）。";
    wrap.appendChild(hint);
    for (let level = 1; level <= levelMax; level += 1) {
      const field = lobbyEditorField(`${level}级`, levels[String(level)] || "", "level", level);
      fields.push({ level: String(level), input: field.input });
      wrap.appendChild(field.line);
    }
  }
  const error = document.createElement("p");
  error.className = "skill-editor-error dim";
  error.hidden = true;
  wrap.appendChild(error);
  const state = {
    kind: "skill",
    dialog: LOBBY_SKILL_EDITOR_DIALOG,
    versionId: version.id,
    skillId: String(skill.id),
    full: full.input,
    fields,
    error,
  };
  lobbyTextEditor = state;
  openLobbyWindow({
    size: "M",
    title: `编辑技能：${skill.name || skill.id}`,
    hint: "只改描述文案，不改技能名",
    dialog: LOBBY_SKILL_EDITOR_DIALOG,
    body: [wrap],
    actions: [
      { label: "恢复默认", ghost: true, run: () => lobbySkillCommit(state, true) },
      { label: "取消", ghost: true, run: () => closeLobbyTextEditor() },
      { label: "保存", primary: true, run: () => lobbySkillCommit(state, false) },
    ],
  });
  return null;
}

/** 技能编辑器的「保存」/「恢复默认」：**先 GET 当前整表再合并** → 整表 POST。
 *
 * 整表覆盖（spec §2.6）：每次保存都现取 `/api/skill-texts` 再改这一条，拿缓存的旧表会把
 * 别人的改动抹掉。保存体只写 `description` / `levels` 两格（**不改技能名**），空文本不写；
 * 「恢复默认」= 把这条从 `skills` 里删掉后整表保存（条目空了同样删掉，不留空壳）。
 * 成功后收起编辑器并重取 `/api/heroes`（`loadHeroCatalog` 会把技能全文按叠加后的回包重画）；
 * 失败只写窗内那行可读提示——不改本地显示、也不收窗。 */
async function lobbySkillCommit(state, restoreDefault) {
  if (!state) return null;
  if (state.error) state.error.hidden = true;
  const entry = {};
  if (!restoreDefault) {
    const description = state.full.value;
    if (description !== "") entry.description = description;
    const levels = {};
    for (const field of state.fields) {
      if (field.input.value !== "") levels[field.level] = field.input.value;
    }
    if (Object.keys(levels).length) entry.levels = levels;
  }
  const keep = !restoreDefault && Object.keys(entry).length > 0;
  try {
    const current = await api("/api/skill-texts");
    const table = lobbyOverlayTable(current);
    if (keep) table.skills[state.skillId] = entry;
    else delete table.skills[state.skillId];
    await post("/api/skill-texts", table);
  } catch (error) {
    lobbyTextEditorError(state, `保存失败：${error.message}`);
    return null;
  }
  closeLobbyTextEditor();
  await loadHeroCatalog();
  return null;
}

/** 技能全文容器的两条委托（只挂一次；列表每次重绘换节点 ⇒ 委托在容器上不丢）：
 *  ① 左键「编辑」键 → 打开那条技能的编辑器；② 右键术语 span → 只出「更改描述」。
 *  菜单自己那颗「更改描述」也是这里接的；点菜单外面任何地方都收起它（document 上一条
 *  点击监听，不改浏览器默认菜单）。 */
let lobbySkillPanelWired = false;

function wireLobbySkillPanel() {
  if (lobbySkillPanelWired) return null;
  lobbySkillPanelWired = true;
  const list = $("lobby-skill-list");
  if (list) {
    list.addEventListener("click", (event) => {
      const target = event && event.target;
      const button = target && typeof target.closest === "function"
        ? target.closest(".skill-edit")
        : null;
      if (!button) return null;
      const version = lobbyHeroPick();
      const skill = lobbySkillById(version, button.getAttribute("data-skill-id"));
      if (!skill) return null;
      openLobbySkillEditor(skill, version);
      return null;
    });
    list.addEventListener("contextmenu", (event) => lobbyTermContextMenu(event));
  }
  const menu = $("lobby-term-menu");
  const item = $("btn-term-edit");
  if (item) item.addEventListener("click", () => lobbyTermEdit());
  if (menu) menu.hidden = true;
  document.addEventListener("click", (event) => {
    const box = $("lobby-term-menu");
    if (!box || box.hidden) return null;
    const target = event && event.target;
    const inside = target && typeof target.closest === "function" && target.closest(".ctxmenu");
    if (!inside) hideLobbyTermMenu();
    return null;
  });
  return null;
}


/* ------------------------------------------------------------- 将池摘要 */

/** 将池摘要的四个数：**唯一**的计算口（工具行那句与将池窗读数同源，不各算一份）。
 *
 * 口径：`names` = 至少一版可用的**真名**数、`versions` = 可被随机抽到的**版本**数、
 * `banned` = 当前槽位禁掉的版本数、`slot` = 正在编辑的槽位（1 基，与按钮文案同源）。
 * 禁将只作用于随机配将，故"可用"就是"没被禁"；手选无视禁将，不在这个口径里。
 */
function poolSummaryStats() {
  const banned = new Set(currentBans());
  let names = 0;
  let versions = 0;
  let bannedCount = 0;
  for (const group of state.heroCatalog) {
    let available = 0;
    for (const version of group.versions) {
      if (banned.has(version.id)) {
        bannedCount += 1;
      } else {
        available += 1;
        versions += 1;
      }
    }
    if (available > 0) names += 1;
  }
  return { slot: heroPools().selected + 1, names, versions, banned: bannedCount };
}

/** 摘要的公共半句（工具行那句从这一处拼，数字口径不会漂）。 */
function poolSummaryCore() {
  const stats = poolSummaryStats();
  return `槽位 ${stats.slot} · ${stats.names} 真名 / ${stats.versions} 版本`
    + ` · 已禁 ${stats.banned} 个版本`;
}

/** 「点将 W」那一格：关着 = 随机发将；开着 = 下拉里的版本显示名。 */
function poolPickLabel() {
  if (!($("in-pointjiang") || {}).checked) return "随机";
  const version = heroVersionById(($("in-my-hero") || {}).value);
  return (version && version.name) || "—";
}

/** 工具行右端那句将池摘要（**只是显示**，不带动作）。槽位 / 禁将 / 点将一变就重算。 */
function syncLobbyToolrow() {
  const node = $("lobby-pool-summary");
  if (node) node.textContent = `将池：${poolSummaryCore()} · 点将 ${poolPickLabel()}`;
  return null;
}

/* ------------------------------------------- 开局页的三扇面板窗（spec A2 / A5）
 *
 * 三块内容（剧本 S / 将池预设 L / 录像 M）窗没开时住在 `#lobby-window-stash` 里；工具行
 * 三键一点就把对应的那一块搬进**同一扇**全局面板窗（`panel-window.js:panelOpen`，单槽位
 * 不叠）。搬的是**节点本身**（id 与内部结构原样）：`script-lobby.js` 照旧往 `#script-panel`
 * 里铺、`replay.js` 照旧往 `#run-list` 里铺——本文件只负责"搬到谁家"。
 *
 * 为什么开窗前先把三块都收回寄存格：`panelOpen` 会清空正文槽（再开一扇 = 覆盖），上一扇
 * 窗的内容会被摘掉。三块由这里统一持有引用，开窗前收回寄存格 ⇒ 任何一块都不会变成游离
 * 节点（游离节点上的 `document.getElementById` 找不到 id，`scriptRender` / `renderHeroPool`
 * 就会静默失效）。关窗键也走这里，收窗后三块回到寄存格。
 */
const LOBBY_WINDOWS = {
  script: {
    size: "S", title: "剧本", dialog: "script", panel: "script-panel",
    render: () => { if (typeof scriptRender === "function") scriptRender(); },
  },
  pool: {
    size: "L", title: "将池预设", dialog: "pool", panel: "hero-pool-panel", layout: "split",
    // 窗头的槽位读数（与 `#btn-pool-save` 的文案同源；槽位按钮仍在开局页左栏，票 03 的裁定）。
    hint: () => `槽位 ${heroPools().selected + 1}`,
    render: () => { renderPoolSlots(); renderHeroPool(); },
  },
  runs: {
    size: "M", title: "已有录像", dialog: "runs", panel: "run-list",
    render: () => { if (typeof loadRuns === "function") loadRuns(); },
  },
  // ai-qeval 票 08：考卷只读观战入口（按 seed / seq / seat + 版本定位一个考试点）。
  watch: {
    size: "M", title: "考卷观战", dialog: "watch", panel: "watch-panel",
    render: () => { if (typeof watchPanelPrefill === "function") watchPanelPrefill(); },
  },
};

/** 三块节点的引用（首次开窗时按 id 抓一次；之后即使被搬进窗里也还认得）。 */
let lobbyWindowNodeCache = null;

function lobbyWindowNodes() {
  if (!lobbyWindowNodeCache) lobbyWindowNodeCache = {};
  for (const kind of Object.keys(LOBBY_WINDOWS)) {
    if (!lobbyWindowNodeCache[kind]) {
      lobbyWindowNodeCache[kind] = $(LOBBY_WINDOWS[kind].panel);
    }
  }
  return lobbyWindowNodeCache;
}

/** 把三块全部收回寄存格（窗没开时它们都该住在这里）。 */
function restashLobbyWindows() {
  const stash = $("lobby-window-stash");
  if (!stash) return null;
  for (const node of Object.values(lobbyWindowNodes())) {
    if (node && node.parentNode !== stash) stash.appendChild(node);
  }
  return null;
}

/** 打开（或覆盖）面板窗：S / L / M 同一个壳，单槽位不叠。
 *
 * `kind` = `LOBBY_WINDOWS` 的键（三扇开局页窗：内容从寄存格搬进来、开窗前先重画那一块），
 * 或者一张**现拼的规格**（skill-detail-ux 票 05 的技能编辑器 / 术语小窗：正文与动作由调用方
 * 造好递进来，不占寄存格）。两路共用 `panelOpen` 那**一个**调用点——票 05 不新造第二套模态。
 * 开窗前先 `restashLobbyWindows()`：`panelOpen` 会清空正文槽，上一扇窗里的节点会被摘成游离
 * 节点（`lobbyWindowNodes` 持有引用，但 `document.getElementById` 找不到它）。
 */
function openLobbyWindow(kind) {
  const named = typeof kind === "string";
  const spec = named ? (LOBBY_WINDOWS[kind] || LOBBY_WINDOWS.script) : (kind || {});
  if (named) {
    // 开的是三扇静态窗里的某一扇 ⇒ 文案窗不再算开着（那扇壳已经换成别的内容了）。
    lobbyTextEditor = null;
    hideLobbyTermMenu();
  }
  restashLobbyWindows();
  if (typeof spec.render === "function") spec.render();
  const node = named ? lobbyWindowNodes()[kind] || null : null;
  return panelOpen({
    size: spec.size,
    title: spec.title,
    // 窗头的读数可以是函数（例：将池窗的「槽位 N」每次开窗按当前选中槽算）。
    hint: typeof spec.hint === "function" ? spec.hint() : spec.hint,
    body: spec.body || (node ? [node] : []),
    actions: spec.actions,
    layout: spec.layout,
    dialog: spec.dialog,
  });
}

(function wireLobbyWindows() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  // 票 04：将池窗的固定筛选区 / 列表容器各挂一次（静态节点，永不重建）。
  wirePoolWindow();
  // 票 05：技能全文的「编辑」/ 右键术语两条委托（同一批静态节点，各挂一次）。
  wireLobbySkillPanel();
  on("btn-lobby-script", () => openLobbyWindow("script"));
  on("btn-lobby-pool", () => openLobbyWindow("pool"));
  on("btn-lobby-runs", () => openLobbyWindow("runs"));
  // 将池面板里的第二个入口（同一扇 L 窗）。
  on("btn-pool-open", () => openLobbyWindow("pool"));
  // 窗的关闭键：面板收起后把三块送回寄存格（否则它们会停在不可见的正文槽里）；
  // 票 05 的文案窗也在这条路上清本地态（`closeLobbyTextEditor` 只清态、不重复收壳）。
  on("script-confirm-close", restashLobbyWindows);
  on("script-confirm-close", closeLobbyTextEditor);
  // 关掉面板窗（X / 取消）都不建局：5 选 1 的待提交候选跟着作废。
  on("script-confirm-close", () => { doudizhuPending = null; });
})();

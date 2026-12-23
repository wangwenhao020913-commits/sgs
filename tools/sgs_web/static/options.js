/* SGS 前端 · 选项面：小选项按钮组、选择面槽位、「提供一张 B」面。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------- 「选一项」的选中态（qunying 票 04） */

/** 选中态的**唯一类名**（qunying 票 04）：五条「选一项」的渲染路径共用**同一个**类，
 *  判据只看**载荷形状**（`SELECT_OPTION` / `option_seats` / `stepDialogKind(...) === choice`），
 *  不认技能 id。样式只住 `style.css`（`.opt.is-selected` / `.seat.is-selected`）。
 *
 *  生命周期：点击时加上（一击即提交的面没有"重绘"可等，必须就地画）→ 提交 / 取消 /
 *  超时 / 服务端拒收后摘掉。摘的入口只有 :func:`clearOptionSelected` 一处。 */
const OPTION_SELECTED_CLASS = "is-selected";

/** 已画成"已选"的节点（只留这一份，供 :func:`clearOptionSelected` 回滚）。
 *  重铺（`innerHTML = ""`）会把这些节点摘下文档，清类对脱离文档的节点同样安全。 */
const optionSelectedNodes = new Set();

/** 画 / 摘一个节点的选中态：**唯一**的类切换口（渲染与点击都走这里）。 */
function paintOptionSelected(node, on) {
  if (!node || !node.classList) return;
  node.classList.toggle(OPTION_SELECTED_CLASS, Boolean(on));
  if (on) optionSelectedNodes.add(node);
  else optionSelectedNodes.delete(node);
}

/** 摘掉**全部**已画上的选中态：换一项 / 提交 / 取消 / 超时 / 服务端拒收后都走这里。
 *
 *  为什么要显式清而不是"等下一次重绘"：一击即提交的面（选择型弹窗 / 激活面 / 武将牌
 *  选项行）在请求失败（400 拒收 / 409 过期）时**没有**新的一面可画，旧节点留在原地；
 *  不清它就会停在一个已经交出去、又没被接受的选择上（票 04 §2 [G3]）。
 */
function clearOptionSelected() {
  for (const node of optionSelectedNodes) {
    if (node && node.classList) node.classList.remove(OPTION_SELECTED_CLASS);
  }
  optionSelectedNodes.clear();
}

/* ------------------------------------------------ 滚动位置保持（2026-12-15 手感批） */

/** 记下 `#t-options` 的**滚动宿主们**当前的滚动位置。
 *
 * 用户 2026-12-15 报障：选项多到要滚的时候，点第二行**它自己跳回顶部**。成因不是"没存
 * scrollTop"这么简单——`renderPending` 每次重绘都先 `#t-options.innerHTML = ""`，
 * 容器瞬间变空 ⇒ 祖先的 `scrollHeight` 缩水 ⇒ 浏览器把 `scrollTop` 夹回 0，再铺回来的内容
 * 已经没有地方"记得"原来的位置。
 *
 * 所以判据覆盖**整条祖先链**（滚动宿主可能是 `#t-options` 自己、提示条、或弹窗正文），
 * 与 `table.js` 存 `#t-hand` 的 `scrollLeft`、`hero-detail.js` 存正文 `scrollTop` 同一姿态，
 * 只是这里的宿主不确定。
 */
function optionsScrollSnapshot() {
  const snaps = [];
  let node = typeof $ === "function" ? $("t-options") : null;
  for (let depth = 0; node && depth < 12; depth += 1) {
    if (node.scrollTop) snaps.push([node, node.scrollTop]);
    if (node.id === "table-shell") break;
    node = node.parentElement;
  }
  return snaps;
}

/** 把 :func:`optionsScrollSnapshot` 记下的位置还回去（超出新内容高度时由浏览器夹住）。 */
function optionsScrollRestore(snaps) {
  for (const entry of snaps || []) {
    const node = entry[0];
    const top = entry[1];
    if (node && node.scrollHeight >= top) node.scrollTop = top;
  }
}

/** `SELECT_OPTION` 的**小选项按钮组 / 选择型弹窗内容**（花色 / 二选一）：一个选项一个按钮。
 *
 * 它是询问控件区左栏的专用面，**不是**旧的候选列表：按钮只写选项本身，不带
 * 「选项：…」的候选标签。选座位形态（``option_seats`` 非空）不走这里——那一形态只点场上武将。
 *
 * **选择型模板（票 08 / D10）**：载荷带 ``option_labels`` 时（花色是第一个复用枚举），
 * 按钮写服务端下发的中文名 + 符号，并按 ``color`` 标红黑；前端不另抄花色表。这类步骤
 * **一击即提交**（spec D3「选完即提交」）：按钮的 click 直接送出一条候选里的
 * ``SelectOption``，不再需要「下一步」。
 *
 * **一次性二选一（M5-bugfix / 雌雄双股剑）**：引擎只发**付得起的**选项（目标无手牌时
 * 没有 ``discard_one``），但这一面仍把已知的另一项画成**禁用**控件（见
 * :func:`optionChoices`）——它是控件区的可及性展示，不是候选：点它不提交任何东西。
 * 禁用与否只看"这条在不在 ``legal_actions`` 里"，前端不重算"为什么不可支付"
 * （那是引擎的规则）。
 */
/** 单选项可选确认（B1）：唯一 `SelectOption` 自动选中，不再画选项按钮。
 *
 *  出口 = 提示条右端「提交」（送唯一选项）与「放弃」（送 `Pass`）。判据住在
 *  `pending.js:isSingleOptionalOption`（只看候选形状），本函数只摆版面 / 设选中态。
 *  取消键（清空选择）在这一形态没有意义，隐藏它，避免与右端「放弃」成为两个同义出口。
 */
function renderOptionConfirm(pending) {
  const actions = pending.legal_actions || [];
  const index = actions.findIndex(
    (action) => action.kind === "SelectOption" && !isRightAction(action),
  );
  if (index >= 0) state.selectedOption = index;
  const requirement = (pending.context && pending.context.requirement) || "";
  const hint = $("t-target-hint");
  if (hint) {
    hint.textContent = `${requirement}${requirement ? "：" : ""}`
      + "点右端「提交」确认，或「放弃」取消。";
  }
  $("btn-cancel").hidden = true;
  $("btn-cancel").disabled = true;
}

/** A1：洛神连续判定的亮牌确认 = 单选项确认 + 亮牌模板。
 *
 *  `renderOptionConfirm` 负责自动选中唯一选项 / 隐藏取消键 / 写"提交 / 放弃"提示；
 *  `renderReveal` 再把 `judgment_reveal.cards`（有序累积）画进同一个 `#t-options`。
 *  卡片是**只读**的：`renderReveal` 按 `pending.slots` 决定可点性；这一问没有槽位，
 *  所以不会把点击判成提交——提交 / 放弃始终只在提示条右端。
 */
function renderJudgmentReveal(pending) {
  renderOptionConfirm(pending);
  renderReveal(pending);
}

/* ------------------------------- 选项 = 牌面（mo-caozhi 票 01）

   【维清】② 的「取哪一条记录」里，选项**就是**一张牌。服务端把
   `pending.option_cards`（选项 id → 牌 id）与 `pending.revealed`（同一批牌面）一起下发 ⇒
   界面把牌画成**可点的卡面**（`cardFaceNode`）：点哪张 = 提交那一项，不画一排文字选项
   （用户 2026-12-13 口径；本轮报障重申：维清弹窗要直接点卡牌，像七星那样）。

   判据只读载荷形状：`option_cards` 是**非空对象**、每个键都在 `options` 里、且每个值都能在
   `revealed` 里找到对应的牌。任一条不成立 ⇒ 退回既有渲染（fail-closed：合成载荷 / 旧载荷
   没有这个键，行为一字不变）。两个消费方：`modal.js:isWatchChoiceStep` 用它把这一档送进
   弹窗（单张记录也进，否则「单选项确认」会把牌吞掉）；`renderOptionButtons` 画卡面。
   （「提示区不铺卡牌选项」那一条只砍 `SELECT_CARDS` 的卡牌 chip 块，不适用于这个弹窗。）
*/
function optionCardChoices(pending) {
  if (!pending || pending.kind !== "SELECT_OPTION") return null;
  const map = pending.option_cards;
  if (!map || typeof map !== "object" || !Object.keys(map).length) return null;
  const options = pending.options || [];
  const revealed = pending.revealed || [];
  const out = [];
  for (const choice of options) {
    if (!Object.prototype.hasOwnProperty.call(map, choice)) return null;
    const card = revealed.find((entry) => String(entry && entry.card_id) === String(map[choice]));
    if (!card) return null;
    out.push({ choice, card });
  }
  return out;
}

/** 把一档"选项 = 牌面"的询问画成**可点的牌**（点一张 = 一次提交）。 */
function renderOptionCards(pending, entries) {
  const box = $("t-options");
  const hint = $("t-target-hint");
  if (hint) {
    // 右端「放弃」的显隐看候选里有没有 `Pass`（`modal.js:dialogDisablesPass`）；
    // 提示必须用同一个载荷判据（`cancelAction` 对弹窗表面恒返回 null，会写成"不能放弃"）。
    hint.textContent = hasPassAction(pending)
      ? "点一张牌即提交；也可以点右端「放弃」。"
      : "点一张牌即提交；这一步不能放弃。";
  }
  const row = document.createElement("div");
  row.className = "cards reveal-cards option-cards";
  row.classList.add("cards", "reveal-cards", "option-cards");
  const actions = pending.legal_actions || [];
  for (const { choice, card } of entries) {
    const index = actions.findIndex(
      (action) => action.kind === "SelectOption"
        && action.choice === choice
        && !isRightAction(action),
    );
    // 提交入口与文字按钮**同一个**（`submitDialogChoice`）：置灰 / 回放 / 忙态三条判据都在它里面。
    const node = cardFaceNode(card, index >= 0
      ? { onClick: () => submitDialogChoice(pending, index, node) }
      : { static: true });
    node.classList.add("option-card");
    if (index < 0) node.classList.add("dis");
    node.setAttribute("data-option", choice);
    if (index < 0) node.setAttribute("aria-disabled", "true");
    row.appendChild(node);
  }
  box.appendChild(row);
}

function renderOptionButtons(pending) {
  const box = $("t-options");
  // 票 01（自制包·韬·刘备【义起】）：这一问带着**观看授予**（`revealed`）——先把牌面画在
  // 按钮上面（只读、仅自己可见），再摆 3 个类型按钮。与洛神"亮牌 + 单选项确认"共用同一个
  // 容器（`#t-options`，随后整体搬进弹窗正文）。
  // 【维清】②：选项**各自绑着一张牌**（`pending.option_cards` = 选项 id → 牌 id）⇒
  // 只画卡面、不画文字按钮：点哪张牌 = 提交那一项（单张记录也走这里，见
  // `pending.js:renderKind` 的 `options` 认领）。
  const cardChoices = optionCardChoices(pending);
  if (cardChoices) {
    renderOptionCards(pending, cardChoices);
  } else if ((pending.revealed || []).length) {
    renderReveal(pending, { interactive: false, promptHint: false });
  }
  if (cardChoices) {
    $("btn-cancel").disabled = !cancelAction(pending);
    return;
  }
  const dialog = stepDialogKind(pending) === DIALOG_KINDS.choice;
  if (dialog) box.classList.add("suit-options");
  if (dialog) {
    const hint = $("t-target-hint");
    // 弹窗文案与**这一步可不可以放弃**一致（bug-batch-2026q5 票 05）：候选里有 `Pass` 时
    // 右端「放弃」是活的（`modal.js:dialogDisablesPass` 与它同源）。不能拿 `cancelAction`
    // 来判右端：它对弹窗表面恒返回 null，会把可放弃的一档也写成"不能放弃"——界【仁德】
    // 的"视为使用哪一张基本牌"就是**可以**放弃的那一档（≥4 项时会翻成这个弹窗）。
    if (hint) {
      hint.textContent = hasPassAction(pending)
        ? "点一个选项即提交；也可以点右端「放弃」。"
        : "点一个选项即提交；这一步不能放弃。";
    }
  }
  const actions = pending.legal_actions || [];
  // 本面是选项按钮的**唯一**生产者：重铺前先把上一面的标记摘掉，登记表只留当前这一面
  // （旧节点此时已脱离文档，`classList.remove` 不抛），避免轮询 / 反复重绘把死节点攒下来。
  clearOptionSelected();
  optionChoices(pending).forEach((choice) => {
    // 候选下标 = 提交时要指过去的那一条；-1 = 引擎没发（画成禁用，点它零提交）。
    const index = actions.findIndex(
      (action) => action.kind === "SelectOption"
        && action.choice === choice
        && !isRightAction(action),
    );
    const button = document.createElement("button");
    button.type = "button";
    button.className = "opt";
    button.disabled = index < 0;
    // 选中态只画**候选里真有**的那一项，且回放里不画（[G2] / [G4]）：置灰项 `index < 0`
    // 永远不等于 `state.selectedOption`，回放期 `state.playback` 恒真。
    paintOptionSelected(
      button, index >= 0 && !state.playback && state.selectedOption === index,
    );
    const label = optionLabel(pending, choice);
    if (label) {
      // 中文名 / 符号 / 红黑全部读服务端 `option_labels`：前端只负责摆版面。
      button.classList.add("suit");
      button.setAttribute("data-color", label.color);
      const symbol = document.createElement("span");
      symbol.className = "suit-symbol";
      symbol.textContent = label.symbol;
      const name = document.createElement("span");
      name.className = "suit-name";
      name.textContent = label.name;
      button.appendChild(symbol);
      button.appendChild(name);
    } else {
      button.textContent = optionText(choice, pending);
    }
    button.addEventListener("click", async () => {
      // 禁用项：不是候选，绝不提交、也绝不出现选中态（[G2]；真 DOM 也不向 disabled 派发
      // click，这一行兜住合成的 / 键盘触发）。
      if (index < 0) return;
      // 回放里没有"人在选"的过程 ⇒ 点了不给选中态、不发请求（[G4]）。
      if (state.playback || state.submitBusy) return;
      if (dialog) {
        await submitDialogChoice(pending, index, button);
        return;
      }
      state.selectedOption = index;
      state.lastRejectReason = "";
      renderPending(state.view);
    });
    box.appendChild(button);
  });
  $("btn-cancel").disabled = state.selectedOption === null && !cancelAction(pending);
}

/** 计数式分配的本地计数（票 05）：同一 `pending.seq` 内跨重绘保留；换问即清零。
 *
 * 计数是**本地态**（服务端看不到玩家点了几次），提交时由 :func:`distributionAction`
 * 拼成候选里那条 `Distribute`；超时同理——前端先把手上的计数交出去，服务端先到点则按
 * 全 0 代答（`legal_actions[0]`）。
 */
function distributionCounts(pending) {
  const seq = pending && pending.seq !== undefined && pending.seq !== null ? pending.seq : null;
  if (!state.distribution || state.distribution.seq !== seq) {
    state.distribution = { seq, counts: {} };
  }
  return state.distribution.counts;
}

/** 当前分配合计（点数总和）。 */
function distributionTotal(counts) {
  return Object.values(counts || {}).reduce(
    (sum, value) => sum + (Number(value) || 0),
    0,
  );
}

/** 计数式分配面（神周瑜移动版【业炎】；huo-shenzhouyu-mobile 票 05）。
 *
 *  逐座位一行：点一行 = 计数 +1（合计到上限 / 单座到上限后该行不可点）；
 *  底下「重置」清零；右端「提交」恒可点（全 0 也是合法分配）。
 *  与 `renderOptionButtons` 同一个容器（`#t-options`，随后整体搬进弹窗正文）。
 */
function renderDistribution(pending) {
  const box = $("t-options");
  if (!box) return;
  const info = pending.distribution || {};
  const seats = Array.isArray(info.seats) ? info.seats : [];
  const maxTotal = Number(info.max_total) || 0;
  const perSeat = Number(info.per_seat_max) || 0;
  const counts = distributionCounts(pending);
  const total = distributionTotal(counts);
  const hint = $("t-target-hint");
  if (hint) {
    hint.textContent = `点一行 = 计数 +1；合计至多 ${maxTotal} 点`
      + `（单座至多 ${perSeat} 点）；可「重置」，随时「提交」。`;
  }
  seats.forEach((entry) => {
    const seat = Number(entry.seat);
    const label = entry.label
      || (entry.name ? `${entry.seat}号位${entry.name}` : `${entry.seat}号位`);
    const count = Number(counts[seat] || 0);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "opt distribution-row";
    button.disabled = total >= maxTotal || count >= perSeat;
    const name = document.createElement("span");
    name.className = "distribution-name";
    name.textContent = label;
    const badge = document.createElement("span");
    badge.className = "distribution-count";
    badge.textContent = String(count);
    button.appendChild(name);
    button.appendChild(badge);
    button.addEventListener("click", () => {
      if (button.disabled) return;
      counts[seat] = count + 1;
      state.lastRejectReason = "";
      renderPending(state.view);
    });
    box.appendChild(button);
  });
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "opt distribution-reset";
  reset.textContent = "重置";
  reset.disabled = total === 0;
  reset.addEventListener("click", () => {
    state.distribution = { seq: pending.seq, counts: {} };
    state.lastRejectReason = "";
    renderPending(state.view);
  });
  box.appendChild(reset);
}

/** 多选选项面的本地勾选态（jie-feng-batch2 票 01a）：同一 `pending.seq` 内跨重绘保留。
 *
 *  勾选是**本地态**（服务端看不到玩家点了几次），提交时由 `multiSelectAction` 拼成
 *  候选里那条 `SelectOptions`；超时同理——服务端先到点则按枚举序第一条（最小集合）代答。
 */
function multiSelection(pending) {
  const seq = pending && pending.seq !== undefined && pending.seq !== null ? pending.seq : null;
  if (!state.multiSelect || state.multiSelect.seq !== seq) {
    state.multiSelect = { seq, checked: {} };
  }
  return state.multiSelect.checked;
}

/** 已勾选的选项，按 `pending.options` 的原序（与引擎枚举候选时的规范序一致）。 */
function multiSelectChoices(pending) {
  const checked = multiSelection(pending);
  const options = Array.isArray(pending.options) ? pending.options : [];
  return options.filter((option) => checked[option]);
}

/** 多选选项面（jie-feng-batch2 票 01a；首个载体 = 界夏侯渊【神速】「至多三项」）。
 *
 *  逐项一行：点一行 = 勾上 / 取消勾；`pending.disabled` 里的项**列出来但不可点**（置灰）。
 *  勾到上限后其余行不再响应（上限来自载荷，不在这里发明规则）；右端「提交」由
 *  `multiSelectAction` 能不能在候选里找到同一条决定。
 */
function renderMultiSelect(pending) {
  const box = $("t-options");
  if (!box) return;
  const options = Array.isArray(pending.options) ? pending.options : [];
  const disabled = new Set(Array.isArray(pending.disabled) ? pending.disabled : []);
  const checked = multiSelection(pending);
  const min = Number(pending.min_selected || 0);
  const maxRaw = pending.max_selected;
  const max = maxRaw === null || maxRaw === undefined ? options.length : Number(maxRaw);
  const picked = multiSelectChoices(pending).length;
  const hint = $("t-target-hint");
  if (hint) {
    hint.textContent = min === max
      ? `请勾选 ${min} 项，然后「提交」。`
      : `可勾选 ${min}~${max} 项（已勾 ${picked} 项），然后「提交」。`;
  }
  options.forEach((option) => {
    const on = Boolean(checked[option]);
    const off = disabled.has(option);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "opt multi-option";
    if (off) button.classList.add("dis");
    if (on) button.classList.add("sel");
    // 置灰项：真 DOM 里也点不动（disabled），引擎侧同样不会收到含它的候选。
    button.disabled = off || (!on && picked >= max);
    button.textContent = `${on ? "☑" : "☐"} ${optionText(option, pending)}`;
    button.addEventListener("click", () => {
      if (off) return;
      if (!checked[option] && picked >= max) return;
      checked[option] = !checked[option];
      state.lastRejectReason = "";
      renderPending(state.view);
    });
    box.appendChild(button);
  });
}

/** 这一面要画哪些选项值（M5-bugfix）：一次性二选一画**完整的一对**，其余只画候选真有的。
 *
 * 配对来自 :data:`OPTION_PAIRS`——只要候选里有同一对的一项，就把整对都画出来；另一项
 * 是否可提交仍只看它在不在 ``legal_actions`` 里（引擎裁决），这里只决定"要不要把另一条
 * 画成禁用"。没有一次性选项的步骤（花色等复用枚举）原样，且不会把别的技能的配对摊进来。
 */
function optionChoices(pending) {
  const legal = ((pending && pending.legal_actions) || [])
    .filter((action) => action.kind === "SelectOption" && !isRightAction(action))
    .map((action) => action.choice);
  const pair = OPTION_PAIRS.find((choices) => choices.some((choice) => legal.includes(choice)));
  if (!pair) return legal;
  return [...new Set([...pair, ...legal])];
}

/** 服务端下发的选项标签（`{值: {name, symbol, color}}`）；没有就是 `null`。 */
function optionLabel(pending, choice) {
  const labels = pending && pending.option_labels;
  return labels && labels[choice] ? labels[choice] : null;
}

/** 选择型弹窗：点一个选项 = **一次提交**（不经过"选中 → 再点提交"）——但点下去要先有
 *  **可见**反馈（qunying 票 04 [G1]）：`node` 就是被点的那一行，加统一的 `.is-selected`。
 *
 *  送出的仍是 `legal_actions` 里那条 `SelectOption`（`buildAction` 原样取），不手拼 Action。
 *  合成载荷 / 尚未建局时只留内部选中态（与右端动作同姿态），不发请求。
 *  请求结束后（成功 / 400 拒收 / 409 过期）**无条件**摘掉选中态：成功时 `applyView` 已经
 *  重铺了新的询问（清的是脱离文档的旧节点），失败时它就是 [G3] 的回滚。
 */
async function submitDialogChoice(pending, index, node = null) {
  if (state.playback || state.submitBusy) return;
  paintOptionSelected(node, true);
  const before = selectionSnapshot();
  state.selectedOption = index;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    renderPending(state.view);
    return;
  }
  await submitAction(before);
  clearOptionSelected();
}

/** 一次性二选一的**中文标签**（U2-04）：雌雄双股剑 / 界许褚【裸衣】。
 *
 * 这些是**一次性**的小选项（spec D3「≤3 且一次性 ⇒ 提示区左侧按钮」），中文名写在
 * 这里；可复用的枚举（花色 / 【杀】的类型 / 锦囊牌名）中文标签属服务端展示契约：
 * 票 08 起花色由载荷的 `option_labels` 下发（见 :func:`optionLabel`），前端不另抄第二份。
 * 查不到标签的值原样显示（fail-visible，不猜中文）。
 *
 * `discard_one` 只在目标**有手牌**时由引擎发出（`skills/catalog.py`）；界面不自己补
 * 这条**合法性**，但会把已知的另一项画成禁用（见 :func:`optionChoices`）。
 *
 * `draw_one` 的"令谁摸"读服务端派生的 `option_source`（M5-bugfix）：
 * `{"seat": N, "name": <武将名或 None>}` = 雌雄双股剑的持有者。没有这份展示事实时
 * 退回旧文案「令其摸一张牌」——前端不按回合 / 使用者自己推来源。
 */
const OPTION_LABELS = Object.freeze({
  // 一将成名-2011·OL：陈宫【明策】（yijiang-2011-chengong-masu 票 01）——接收者的二选一。
  // 文案逐字取牌面（选项 1 的"你选择的角色"由牌桌上已高亮的目标承担，不拼进静态标签）。
  "mingce:slash": "视为对其使用一张普通【杀】",
  "mingce:draw": "摸一张牌",
  // SP武将组1·伏完【谋溃】（sp1-fuwan-dingfeng 票 01）：逐目标二选一，文案逐字取牌面
  // （第 2 项的"其"= 这张【杀】的那名目标，由牌桌上已高亮的目标承担，不拼进静态标签）；
  // 「是否对X发动」那一问是**单选项 + Pass** ⇒ 走"提交 / 放弃"确认，读不到这两个标签（O4）。
  "moukui:draw": "摸一张牌",
  "moukui:discard": "弃置其一张牌",
  // 始计篇-严包·皇甫嵩（huangfusong 票 01 / 03）：讨乱的二选一、整肃三选一、整肃奖励二选一
  // 与「不给别人奖励」的放弃项。
  "taoluan:gain": "获得此牌",
  "taoluan:slash": "视为使用火【杀】",
  "zhengjun:jinjin": "擂进",
  "zhengjun:bianzhen": "变阵",
  "zhengjun:mingzhi": "鸣止",
  "zhengjun:draw_two": "摸两张牌",
  // 一将成名-2012·钟会【自立】（yijiang-2012-zhonghui 票 01）：觉醒的两项，逐字取牌面。
  "zili:recover_one": "回复1点体力",
  "zili:draw_two": "摸两张牌",
  // 神话再临-山包·姜维【志继】（shanbao-jiangwei 票 01）：与【自立】同文的两项，
  // 逐字取姜维盘上那一版（牌面次序也是 1 回复 / 2 摸两张）。
  "zhiji:recover_one": "回复1点体力",
  "zhiji:draw_two": "摸两张牌",
  "zhengjun:recover_one": "回复 1 点体力",
  "zhengjun:give": "令一名其他角色也获得奖励",
  "shiji:ok": "观看完毕",
  // 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01）：目标观看你的手牌时的唯一确认。
  "shangyi:ok": "观看完毕",
  // 始计篇-严包·朱儁（zhujun 票 01）：佯解「可以」那一步的单选项（厚俸的两笔整肃奖励
  // 直接复用上面 `zhengjun:draw_two` / `zhengjun:recover_one` 两个选项 id，不另立文案）。
  "yanjie:slash": "令另一名其他角色视为对与你拼点的角色使用一张火【杀】",
  // 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）：天涛三区选一（三项**恒可选**，
  // 自己的该区空着也照样能选）。文案唯一真源是引擎侧 `TIANTAO_OPTION_TEXTS`，这里必须逐字
  // 同文（`tests/test_web.py` 的 `..._chinese_on_both_sides` 逐条对齐）。
  "tiantao:hand": "手牌区",
  "tiantao:equip": "装备区",
  "tiantao:judge": "判定区",
  // 始计篇-勇包·神马超（shiji-yong-shenmachao 票 01）：霆威的四项。应答者 = 这张【杀】的
  // 目标，面是多选弹窗（勾选 + 提交）；文案唯一真源是引擎侧 `TINGWEI_OPTION_TEXTS`，
  // 这里必须逐字同文（`tests/test_web.py` 的 `..._chinese_on_both_sides` 逐条对齐）。
  "tingwei:1": "你非锁定技失效至下个回合结束",
  "tingwei:2": "交出一张装备牌",
  "tingwei:3": "此杀对你造成伤害+1",
  "tingwei:4": "你随机弃置一张牌",
  // 始计篇-勇包·陈武董袭（背水批·票 01）：毅烈的二选一 + 关键词「背水」。按钮文案逐字取
  // 牌面；「背水」两个字就是全部文案（用户 2026-12-04：「文本都是"背水"2字即可」），
  // 代价与前置由 `requirement` 的牌面全文交代。
  "yilie:1": "本阶段使用【杀】的次数上限+1",
  "yilie:2": "当你本阶段使用【杀】被其他角色的【闪】抵消时，你摸一张牌",
  "yilie:beishui": "背水",
  // 谋攻篇-知包·谋刘备（mou-gong-zhi-mouliubei 票 01）：仁德的两档预发动（用户 2026-12-06
  // 的交互裁定）+ 激将的盟友二选一。文案逐字取牌面。
  "mou_rende:give": "交出牌并获得蓄力点",
  "mou_rende:basic": "视为使用一张基本牌",
  "jijiang_mou:slash": "视为对其使用一张【杀】",
  "jijiang_mou:skip": "跳过下一个出牌阶段",
  // 谋攻篇-知包·谋刘备【章武】（mou-gong-zhi-mouliubei 票 03）：② 的「选择一种颜色」二选一。
  // 文案逐字取牌面；两项**恒可选**、可重复选同一色（用户 Q6 逐字补充）。
  "zhangwu:black": "黑色",
  "zhangwu:red": "红色",
  // 谋攻篇-知包·谋田豫（背水批·票 02）：震袭的二选一 + 「背水」。文案逐字取牌面；
  // 某一项此刻执行不了时它**不出现**（用户 2026-12-04 裁 Q13），故这里只写正面的文案。
  "zhenxi:1": "弃置其至多X张手牌（X为你与其的距离）",
  "zhenxi:2": "移动其场上的一张牌",
  "zhenxi:beishui": "背水",
  // 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）：登锋的二选一 + 「背水」。
  // 按钮文案逐字取牌面；「背水」两个字就是全部文案（口径同【毅烈】/【震袭】）。
  "dengfeng:1": "选择其装备区里至多两张牌，令其获得之",
  "dengfeng:2": "你从牌堆中获得一张【杀】",
  "dengfeng:beishui": "背水",
  // 兵势篇-节包·势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01）：张数（1..5，展示不移动）
  // 与「其中一种颜色」的二选一。文案逐字取牌面。
  // 张数按钮只显示**数字**（用户 2026-12-08 实机报障：之前显示成一长串选项 id）。
  "runwei:1": "1",
  "runwei:2": "2",
  "runwei:3": "3",
  "runwei:4": "4",
  "runwei:5": "5",
  "runwei:red": "红色",
  "runwei:black": "黑色",
  // 【霜怀】的两项（无【桃】时第 2 项置灰）。文案逐字取牌面。
  "shuanghuai:prevent": "防止此伤害",
  "shuanghuai:peach": "令其从弃牌堆中获得一张【桃】",
  // 兵势篇-节包·势鲁肃【缔盟】（bingshi-shi-lusu 票 03）：交换后的二选一。文案与引擎侧
  // `_DIMENG_OPTION_TEXTS` 逐字一致（`tests/test_hero_bingshi_lusu.py` 对同文）。
  "dimeng:draw": "摸 X 张牌（X 为已损失体力值）",
  "dimeng:discard": "弃置 X 张牌（不足则全弃）",
  discard_one: "弃置 1 张手牌",
  draw_one: "令其摸一张牌",
  // 界许褚【裸衣】（用户裁定）：亮出三张后的「获得 / 不获得」。
  luoyi_gain: "获得",
  luoyi_skip: "不获得",
  // SP武将组1·SP孙尚香【良助】（sp1-sunshangxiang-maliang 票 02）：回复体力后的二选一
  // （两项恒可执行 ⇒ 永不置灰；键带技能前缀，避免与上面通用的 `draw_one` 撞名）。
  "liangzhu:draw_one": "摸一张牌",
  "liangzhu:draw_two": "令其摸两张牌",
  // 攻心（票 01；界吕蒙 ☆ / 神吕蒙移动版共用）：展示红桃后的二选一。
  discard: "弃置此牌",
  deck_top: "将此牌置于牌堆顶",
  // 韬·刘备自制版【从讨】：另一张的去处（两项恒可执行、不可放弃）。
  congtao_discard: "置入弃牌堆",
  congtao_deck_top: "放回牌堆顶",
  // 韬·刘备自制版【义起】：类型三选一（恒三项，必须选一项）。
  basic: "基本牌",
  trick: "锦囊牌",
  equipment: "装备牌",
  // 风包·移动版于吉【蛊惑】：其他角色逐个表态（两选项，必答；"相信"就是放弃质疑）。
  guohuo_doubt: "质疑",
  guohuo_trust: "相信",
  // 群英包·「锋势」陆逊【谦逊】（qunying 票 01）：三个代价各每个出牌阶段限一次，
  // 付不起 / 已付过的那一项由引擎从候选里删掉（不是置灰——那几项这一阶段根本不存在）。
  qianxun_cost_discard: "①弃置所有手牌",
  qianxun_cost_damage: "②受到一点无来源的火焰伤害",
  qianxun_cost_equip: "③将一张装备牌当作一张延时类锦囊牌对自己使用",
  // 同一个技能的效果三选一（`ask_option` 的 id 是引擎侧的稳定键，中文在这张表里）。
  qianxun_effect_card: "①视为使用一张基本牌或普通锦囊牌",
  qianxun_effect_move: "②移动场上一张牌",
  qianxun_effect_gain: "③从牌堆或弃牌堆中获得一张你指定类型的牌",
  // mo-caozhi 票 01：魔曹植【黍离】的两项（弃置之后的那一问）与【维清】② 的翻面确认。
  "shuli:two": "①获得两张与弃置牌花色相同的牌",
  "shuli:chouli": "②获得一张与弃置牌花色相同的【愁醴】",
  "weiqing:flip": "翻面（令你本回合使用♣牌无距离和次数限制）",
  "weiqing:skip": "不翻面",
  // 代价③ 的产物三选一（延时锦囊的牌型 id；乐 / 兵粮是既有 kind，闪电是本票新加的一段）。
  indulgence: "乐不思蜀",
  supply_shortage: "兵粮寸断",
  lightning: "闪电",
  // 风包夏侯渊【神速】：一至两项（三档单选项；"两项都选"是【1】+【2】）。
  shensu_skip_judge_draw: "【1】跳过判定阶段和摸牌阶段",
  shensu_skip_play_equip: "【2】跳过出牌阶段并弃置一张装备牌",
  shensu_both: "两项都选",
  // 界限突破-风包·界夏侯渊移动版【神速】（jie-feng-batch2 票 01）：至多三项（多选面）。
  // 第 2 项在"没有可弃的装备牌"时由引擎置灰（`disabled`），文案不变。
  jie_shensu_1: "【1】跳过判定阶段和摸牌阶段",
  jie_shensu_2: "【2】跳过出牌阶段并弃置一张装备牌",
  jie_shensu_3: "【3】跳过弃牌阶段并翻面",
  // 火包移动版典韦【强袭】（huo-dianwei-mobile 票 01）：代价二选一（可以放弃）。
  qiangxi_lose_hp: "失去1点体力",
  qiangxi_discard_weapon: "弃置一张武器牌",
  // 界限突破-风包·移动版界魏延【狂骨】（jie-feng-batch 票 02）：每点二选一（必答）。
  kuanggu_heal: "回复1点体力",
  kuanggu_draw: "摸一张牌",
  // 自制包·锋·于禁【节钺】（feng-yujin 票 01）：两支二选一（正常必答；自身无牌时
  // 只剩兜底的「放弃」）。
  jieyue_mark: "标记并交给该角色",
  jieyue_damage: "弃置并造成伤害",
  // 陆抗移动版【决堰】（lukang-mobile 票 01）：三种装备栏（发动后必答、无「放弃」）。
  duanyan_weapon: "武器栏",
  duanyan_armor: "防具栏",
  duanyan_horses: "两个坐骑栏",
  // 孙坚移动版【英魂】（lin-batch 票 02）：两项恒可执行、发动后必答（Q1 = A：标签逐字写「X」，
  // 不按当时 X 渲染成具体数字；两段效果都由**目标**执行）。
  yinghun_draw_x_discard_one: "令其摸X张牌，然后其弃置一张牌",
  yinghun_draw_one_discard_x: "令其摸一张牌，然后其弃置X张牌",
  // 林包·移动版董卓【崩坏】（lin-batch2 票 02）：锁定技的两个选项**恒可执行、必答**
  // （没有「放弃」；`PickOption(optional=False)`）⇒ 两项都列、都不置灰。
  bengkuai_lose_hp: "失去1点体力",
  bengkuai_reduce_max: "减1点体力上限",
  // 界曹丕移动版【行殇】（jie-lin-batch 票 01）：两项**恒列**（Q2）；没有收益的一项也列
  // 出来（G2 允许浪费），两项都无收益时整条技能不问。
  xingshang_gain_all: "获得其所有牌",
  xingshang_recover_hp: "回复1点体力",
  // 界曹丕移动版【放逐】（jie-lin-batch 票 01）：这一问发给**目标**（Q5）；选项 1 的次序是
  // 先摸 X 张后翻面（Q4）。选项 2 在目标「手牌 + 装备 < X」时**置灰不可选**（Q3 改判）。
  fangzhu_draw_flip: "摸X张牌并翻面",
  fangzhu_discard_hp: "弃置X张牌并失去1点体力",
  // SP武将组5 马云騄【凤魄】（sp5-mayunlu-panjun 票 01）：每阶段每项限一次；标签逐字写
  // 「X」，**不**渲染成具体数字（X 含目标手牌的 ♦ 数，是暗信息）。已用项由
  // `OPTION_PAIRS` 恒画整对 + `renderOptionButtons` 的 `index < 0` 置灰。
  "fengpo:draw": "摸X张牌",
  "fengpo:damage": "令此牌的基础伤害值+X",
  // 界大乔【国色】（sp8-liuyan 票 04）：预发动清单第 1 步的两项（= 牌面两条分支）。
  // 选项值保持稳定短 id，中文只在这里——清单的选项按钮与逐问的选项面读同一份
  // （`preactivation.js:renderPreativation` 与 `options.js:renderOptionButtons` 都走
  // :func:`optionText`），于是"点技能 → 第 1 步问两个选项"看到的是牌面上的两句话。
  guose_use_indulgence: "将一张方块牌当【乐不思蜀】使用",
  guose_discard_indulgence: "弃置一张方块牌并弃置场上的一张【乐不思蜀】",
  // 界一将成名-2014·移动版 界曹真【司敌】②（jie-yijiang-2014-wuyi-caozhen 票 03）：
  // 预测命中后的二选一——两项**恒可执行**、必答（`PickOption(optional=False)` 的口径由
  // `ask_option` 的缺省承担），故永不置灰。
  "sidi:cancel": "取消之（若无濒死，对其造成1点伤害）",
  "sidi:draw_two": "摸两张牌",
  // 自制包·锋·关羽【义云】甲乙丙丁（feng-guanyu 票 01 §2.5；用户 2026-11-20 实机点名
  // 「四个选项都改为中文的」——此前按钮上显示的是选项 id 原文）。四条**必须**与引擎侧
  // `src/sgs/skills/hero_guanyu.py:OPTION_TEXTS` 逐字一致（`test_web.py` 逐条对齐）；
  // 心汉第二段的四选一用的是同一批选项 id，故一改两处一起生效。
  "yiyun:draw_two": "甲：摸两张牌",
  "yiyun:recover_one": "乙：回复1点体力",
  "yiyun:suppress": "丙：本回合非锁定技能失效",
  "yiyun:damage_one": "丁：受到你造成的1点伤害",
  // 界刘备【仁德】"视为使用一张基本牌"（bug-batch-2026q5 票 05）：候选**从牌堆现算**之后，
  // 选项 id = **基本牌的牌名 id**（不再是 `basic_slash` / `basic_peach` / `basic_wine`
  // 手写闭集），于是军争档的火【杀】/ 雷【杀】也有按钮了。文案 = 数据表的牌名，必须与
  // 引擎随询问下发的 `option_texts`（`pure_virtual_card(...).name`）逐字一致
  // （`tests/test_web.py` 逐条对齐）；牌堆里没有的牌名（108 档的【酒】）根本不会出现。
  "slash": "杀",
  "fire_slash": "火杀",
  "thunder_slash": "雷杀",
  "peach": "桃",
  "wine": "酒",
  // SP武将组10·张翼【执义】（sp10-zhangyi 票 01）：结束阶段的二选一 + 牌名闭集。
  // 选项 id 带技能前缀（`zhiyi:*`），与界【仁德】的裸牌名 id **不共用**：那边是"牌堆现算
  // 的牌名"，这边是"本回合用过的那几张"，同一张桌上可能同时出现两条技能。
  // 牌名六条与上面界【仁德】的牌名文案**逐字相同**（杀 / 火杀 / 雷杀 / 桃 / 酒），多一条
  // 「闪」——它恒置灰（结束阶段没有"使用【闪】"这一档），但要把"没用的原因"画出来。
  "zhiyi:use": "视为使用一张基本牌",
  "zhiyi:draw": "摸一张牌",
  "zhiyi:slash": "杀",
  "zhiyi:fire_slash": "火杀",
  "zhiyi:thunder_slash": "雷杀",
  "zhiyi:peach": "桃",
  "zhiyi:wine": "酒",
  "zhiyi:dodge": "闪",
  // 群英包·「锋势」祢衡【狂才】（qunying 票 05；用户 2026-11-22 签 Q9–Q14）：
  // 第 1 步"声明哪一项"的三条（牌堆张数不够的那几项由引擎从候选里删掉，不置灰——
  // 这一阶段它根本不存在）；第 2 步"声明具体值"的类别复用上面 `basic` / `trick` /
  // `equipment` 三条、花色走载荷的 `option_labels`（`SUIT_LABELS` 派生），只有**点数**
  // 13 档要在这里登记（A = 1 … K = 13，与牌面文字一致）。
  "kuangcai:third_type": "第三张牌的类别",
  "kuangcai:fourth_suit": "第四张牌的花色",
  "kuangcai:thirteenth_rank": "第十三张牌的点数",
  kuangcai_rank_1: "A",
  kuangcai_rank_2: "2",
  kuangcai_rank_3: "3",
  kuangcai_rank_4: "4",
  kuangcai_rank_5: "5",
  kuangcai_rank_6: "6",
  kuangcai_rank_7: "7",
  kuangcai_rank_8: "8",
  kuangcai_rank_9: "9",
  kuangcai_rank_10: "10",
  kuangcai_rank_11: "J",
  kuangcai_rank_12: "Q",
  kuangcai_rank_13: "K",
  // 谋攻篇-能包·谋公孙瓒【义从】① / 【趫猛】（mou-gongsunzan 票 01）：两问各一对。
  // 义从两项的文案 = 牌面两条分支（距离段）；「置 X 张【杀】/【闪】」的张数由上一问的 X
  // 决定，故静态标签里写 "X"（与【肆恣】"N 点"同一姿态：静态文案不替引擎算数）。
  // 趫猛两项 = 牌面两条分支逐字。
  "yicong:attack": "直至本轮结束，你计算与其他角色的距离-1，并将牌堆中的X张【杀】置于你的武将牌上",
  "yicong:defense": "直至本轮结束，其他角色计算与你的距离+1，并将牌堆中的X张【闪】置于你的武将牌上",
  "qiaomeng:discard": "弃置其区域里的一张牌并摸一张牌",
  "qiaomeng:charge": "获得3点“蓄力”点",
  // 界限突破-山包·界左慈【化身】②（jie-shan-batch 票 04）：二选一（另有「放弃」）。
  // 文案唯一真源是引擎侧 `zuoci.JIE_HUASHEN_OPTION_TEXTS`，这里必须逐字同文。
  "huashen_again": "重新进行一次“化身”",
  "huashen_swap": "移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌",
  // 自制包·魔·关羽（mo-guanyu 票 01 / 03；用户 2026-12-15 验收窗口 1 报障：毒侵的按钮与
  // 鸷烈境③的多选弹窗此前只显示选项 id / 数字）。中文唯一真源是引擎侧
  // `hero_mo_guanyu.py` 的 `DUQIN_OPTION_TEXTS` / `XIONGBIAN_OPTION_TEMPLATES` /
  // `ZHELIE_OPTION_TEMPLATES`（`{name}` 填公开名称，魔·关羽 = 「关羽」），
  // `tests/test_web.py` 的 `test_the_mo_guanyu_option_labels_are_chinese_on_both_sides`
  // 逐条对齐（改一边漏另一边 ⇒ 红）。
  "duqin:lose_hp": "失去1点体力并获得1枚“凶”",
  "duqin:discard": "弃置1张手牌",
  "xiongbian:lose_hp": "失去1点体力，令关羽获得1枚“凶”",
  "xiongbian:discard": "弃置1张牌并获得1枚“凶”",
  "zhelie:1": "移去你的1枚“凶”，关羽回复1点体力。若你不是关羽，关羽获得1枚“凶”",
  "zhelie:2": "关羽摸1张牌，然后令另一名角色获得1枚“凶”（若没有符合的角色，关羽摸1张牌）",
  "zhelie:3": "关羽升级【武魔】。若已满级或没有【武魔】，你失去1点体力",
  "zhelie:4": "你死亡",
});

/** 一次性二选一的**配对**：只在候选里出现了同一对的一员时，才把整对画出来。
 *
 * 不能把 :data:`OPTION_LABELS` 的所有键一把摊开：两张技能各有各的一对，摊开会让
 * 【雌雄双股剑】的询问多出两个永远禁用的「获得 / 不获得」。配对是**通用**的展示
 * 形状，不按技能 id 分支；合法性仍只看候选里有没有那一条。
 */
const OPTION_PAIRS = Object.freeze([
  Object.freeze(["discard_one", "draw_one"]),
  Object.freeze(["luoyi_gain", "luoyi_skip"]),
  // SP武将组5 马云騄【凤魄】：两项是"每阶段每项限一次"的一对——已用项仍要画出来
  // （灰、点不动），否则只剩一项时玩家看不到"哪一项用过了"。
  Object.freeze(["fengpo:draw", "fengpo:damage"]),
  // 界曹真【司敌】②：两项互斥且都恒可执行——配对只保证"另一项也画出来"（两项本来就都在
  // 候选里，故这一行是显式声明，不改变可见性）。
  Object.freeze(["sidi:cancel", "sidi:draw_two"]),
]);

/** 选项按钮上的文字：已知的一次性选项用中文；其余选项保留**原值**（复用标签待票 08）。 */
function optionText(choice, pending) {
  if (choice === "draw_one" && pending && pending.option_source) {
    const source = pending.option_source;
    return source.name
      ? `令座位号 ${source.seat} ${source.name}摸一张牌`
      : `令座位号 ${source.seat} 摸一张牌`;
  }
  return OPTION_LABELS[choice] || choice;
}

/** 这次选择的**未就绪原因**；``null`` = 可以提交。
 *
 * 判据全部来自 `legal_actions` 里的那一条候选（`spec.total` / `cards` 长度 / `order` 长度），
 * 不自己发明规则。弃牌是例外：线上候选只有一副骨架，张数在 `pending.count` 里；两种模式
 * （弃置 / 保留）同读唯一派生 `discardPlan`（与 `buildAction` / `refreshSubmit` 同源）。
 */
function selectionError(action, pending) {
  if (state.preactivation && action.kind === "ActivateSkill") {
    // 张数 / 目标 / 区域的规则由服务端校验器裁决；本地只拦"清单没填完"。
    // 票 16：这里读的必须是**同一个**判据——`preactivationSubmitAllowed`，与「提交」可点态、
    // 提示行的「清单已填完」同源。另一份"光标越过末尾才算填完"的旧判据在票 08 之后恒假，
    // 于是按钮亮着、按下去只换来这句"还没填完"、一个请求都不发（用户实机报障）。
    return preactivationSubmitAllowed(state.preactivation)
      ? null
      : "预发动清单还没填完。";
  }
  if (action.kind === "SelectCards") {
    const total = (pending.spec && pending.spec.total) || [1, 1];
    const least = total[0];
    const most = total[1];
    if (state.picks.length < least) return `从选择面里选 ${least} 张牌（已选 ${state.picks.length}）。`;
    if (state.picks.length > most) return `最多只能选 ${most} 张（已选 ${state.picks.length}）。`;
    return null;
  }
  if (action.kind === "DiscardCards") {
    // hand-stack 票 03 验收修复：保留模式 `buildAction` 造的是**补集**（弃 8 张），而
    // `state.picks` 是留下的 4 张——不能再拿 `picks.length` 去比 `action.cards.length`
    // （4 !== 8 会把提交拦成「要弃 8 张牌（已选 4）」，点「提交」什么都不发）。
    // 两种模式同读唯一派生 `discardPlan`（与 `buildAction` / `refreshSubmit` 同源）：
    // `pending.pickable` 缺席时它退回弃置模式，`plan.ok` 就是 `picks.length === count`，
    // 与旧行为一致。
    const keep = discardKeepActive(pending);
    const plan = discardPlan(pending, state.picks, keep);
    if (plan.ok) return null;
    return keep
      ? `还要选 ${plan.need} 张手牌保留。`
      : `要弃 ${plan.cap} 张牌（已选 ${state.picks.length}）。`;
  }
  if (action.kind === "ArrangeCards") {
    const need = (action.order || []).length;
    if (!need) return "排列为空，不能提交。";
    return null;
  }
  return null;
}

/** 动作种类 → 中文短语（U4-06 / D13）。
 *
 * 投影只把**人类自己的**应答展开；别人的 action 只剩 `kind` / `answers_seq`。事件流与
 * 中央「当前动作」因此必须能读**裁过的**载荷：这里给每个已知种类一句中性中文，
 * **不**回退到英文构造子名（`UseCard` / `ArrangeCards` / `SelectOption`），也不猜细节。
 */
const ACTION_KIND_LABELS = Object.freeze({
  UseCard: "使用牌",
  PlayCard: "打出牌",
  SubstituteJudgeCard: "改判",
  ActivateSkill: "发动技能",
  SelectCards: "选牌",
  SelectOption: "做出选择",
  ArrangeCards: "排列手牌",
  DiscardCards: "弃牌",
  Reforge: "重铸",
  EndPhase: "结束出牌阶段",
  Pass: "放弃",
});

/** 技能动作的中文名：`action.skill_name`（服务端接入层展示表）优先；旧载荷退回
 *  `view.skills` 的展示名；都查不到才退回 skill_id（fail-visible，前端不新建映射）。 */
function skillActionName(action) {
  if (action && action.skill_name) return action.skill_name;
  const skill = (((state.view && state.view.skills) || []).find(
    (item) => item.skill_id === action.skill_id,
  ));
  if (skill && skill.name) return skill.name;
  return action.skill_id || null;
}

/** 技能候选的动作短语（U2-03 直提态）：技能名读服务端下发的 `view.skills`，
 *  前端不在这里抄中文名；查不到时退回技能 id（fail-visible，不猜名字）。 */
function skillActionLabel(action) {
  const name = skillActionName(action);
  return name ? `发动【${name}】` : "发动技能";
}

function actionLabel(action) {
  if (action.kind === "UseCard" || action.kind === "PlayCard") {
    const targets = action.targets && action.targets.length ? ` → 座位 ${action.targets.join("、")}` : "";
    return `使用【${cardName(action.card)}】${targets}`;
  }
  if (action.kind === "SubstituteJudgeCard") {
    // 改判**不是打出**（feng-zhangjiao 票 02）：事件流写「改判【…】」，不写「打出 / 使用」。
    return action.card ? `改判【${cardName(action.card)}】` : "改判";
  }
  if (action.kind === "Reforge") {
    // 重铸不是使用（M5-08b / D6）：事件流与任何候选文案都写「重铸」，不落英文构造子名。
    // 投影对**别人的**应答会裁掉 card（只留 kind / answers_seq）：没有牌面时只写动作。
    return action.card ? `重铸【${cardName(action.card)}】` : "重铸";
  }
  if (action.kind === "ActivateSkill") {
    const picks = action.picks && action.picks.length ? `（选 ${action.picks.length} 张）` : "";
    return `${skillActionLabel(action)}${picks}`;
  }
  if (action.kind === "SelectCards") return "选牌";
  if (action.kind === "SelectOption") {
    const seat = new RegExp(`^${SEAT_PREFIX}(\\d+)$`).exec(action.choice);
    return seat ? `选择座位 ${seat[1]}` : `选项：${action.choice}`;
  }
  if (action.kind === "ArrangeCards") return `排列（${action.order.length} 张）`;
  if (action.kind === "DiscardCards") return `弃牌（${(action.cards || []).length} 张）`;
  if (action.kind === "EndPhase") return "结束出牌阶段";
  if (action.kind === "Pass") return "放弃";
  return ACTION_KIND_LABELS[action.kind] || "应答";
}

/** 右端动作在候选里的下标；`-1` = 当前询问没有这一条（按钮隐藏）。 */
function rightActionIndex(pending, kind) {
  const actions = (pending && pending.legal_actions) || [];
  return actions.findIndex((action) => action.kind === kind);
}

/** 提示条右端：结束出牌 / 放弃只在**自己的**询问里、且候选真有那一条时出现。
 *
 * 弹窗步骤默认**没有「放弃」**（未知区域 / 排列 / 分配…）；例外是候选里真有 `Pass` 的
 * **选择型**与**亮牌步**（bug-batch-2026q5 票 05 / 风包神吕蒙票 01：技能描述里的「可以」
 * 必含放弃，见 `modal.js:dialogDisablesPass`）。这条只决定**右端按钮**的显隐：左端
 * 「取消 / 清空选择」不跟着变成提交（`pending.js:cancelAction` 对弹窗一律返回 null）。
 * 放弃只留在**候选里真有 Pass** 的那一步（发动询问、可选亮牌 / 选择型、涉猎的提交同义）。
 */
function renderRightActions(pending, view = state.view) {
  const own = isOwnPending(pending, view);
  const dialogKind = pending ? stepDialogKind(pending) : null;
  // 弹窗步骤默认没有「放弃」；例外（候选里真有 Pass 的选择型 / 亮牌步）由同一处判据放行
  // （`modal.js:dialogDisablesPass`，评审 Standards：重复谓词）。该判据**只**管右端。
  const dialogWithoutPass = dialogDisablesPass(dialogKind, pending);
  const endIndex = own ? rightActionIndex(pending, RIGHT_ACTION_KINDS.endPhase) : -1;
  // 票 01：涉猎的「放弃」不是一条 `Pass` 候选，而是"提交当前选择"的第二个出口（与「提交」
  // 同义）。它不走候选下标，单独标记；点击由 `answer.js:submitRightAction` 特判。
  const suitForm = own && !!pending && isSuitPickStep(pending);
  const passIndex = own && !dialogWithoutPass
    ? rightActionIndex(pending, RIGHT_ACTION_KINDS.pass)
    : -1;
  // 被动入口的「取消」本身就是「放弃」（送出那条 Pass）：不再复制一个同义的右端按钮。
  const cancelIsPass = passIndex >= 0 && isPassivePreativation(pending);
  const passVisible = passIndex >= 0 || suitForm;
  const end = $("btn-end-phase");
  const pass = $("btn-pass");
  if (end) {
    end.hidden = endIndex < 0;
    end.disabled = state.playback || endIndex < 0;
  }
  if (pass) {
    pass.hidden = !passVisible || cancelIsPass;
    pass.disabled = state.playback || !passVisible || cancelIsPass;
    pass.textContent = suitForm
      ? "放弃"
      : (passIndex >= 0
        ? alternativeLabel(pending, pending.legal_actions[passIndex])
        : "放弃");
  }
}

/** 无询问 / 其他座位的询问：右端两个动作位收起（不让界面留下上一问的按钮）。 */
function resetRightActions() {
  for (const [id, label] of [["btn-end-phase", "结束出牌"], ["btn-pass", "放弃"]]) {
    const button = $(id);
    if (!button) continue;
    button.hidden = true;
    button.disabled = true;
    button.textContent = label;
  }
}

/** 只从自己手牌 / 装备区选一张的**牌桌步**（火攻 / 铁骑同花色弃牌）：不铺槽位块，直接点牌。
 *
 * 提交键恒灰（点牌就是一次提交）；「放弃」在右端，是候选里真有的那条 `Pass`。
 */
function renderOwnHandPick(pending) {
  const index = (pending.legal_actions || []).findIndex((action) => action.kind === "SelectCards");
  if (index >= 0) state.selectedOption = index;
  const hint = $("t-target-hint");
  if (hint) {
    const requirement = (pending.context && pending.context.requirement) || "选择一张牌";
    const where = ownPickHasEquip(pending) ? "手牌或装备区里的牌" : "手牌";
    hint.textContent = `${requirement}：点一张亮起的${where}即提交；也可以点右端「放弃」。`;
  }
  $("btn-cancel").disabled = true;
}

/** 从自己手牌 / 装备区选**多张**的牌桌步（结姻两张 / 贯石斧两张 / 业炎四色成本等）：
 *  同样不铺槽位块。
 *
 * 点牌 = 收进 / 移出 `state.picks`（面内位置）；「提交」按候选骨架补 `picks` 后送出，
 * 右端「放弃」是候选里真有的那条 `Pass`。
 *
 * **票 15**：这一步一出现就排一次**选牌预览**（`candidates.js:ownPickPreviewSchedule`），
 * 置灰与拒点都读回包的 `disabled`——文案只说"灰是什么意思"与"取不到候选怎么办"，
 * 不抄任何规则（同花色的张数上限由后端算，前端零推导）。
 */
function renderOwnZonePick(pending) {
  const index = (pending.legal_actions || []).findIndex(
    (action) => action.kind === "SelectCards");
  if (index >= 0) state.selectedOption = index;
  ownPickPreviewSchedule(pending);
  const hint = $("t-target-hint");
  if (hint) {
    const requirement = (pending.context && pending.context.requirement) || "选择牌";
    const where = ownPickHasEquip(pending) ? "手牌或装备区里的牌" : "手牌";
    const total = (pending.spec && pending.spec.total) || [1, 1];
    const least = Math.max(1, Number(total[0]) || 1);
    const most = Math.max(least, Number(total[1]) || least);
    const howMany = least === most ? `${least} 张` : `${least}~${most} 张`;
    const issue = ownPickPreviewIssue(pending);
    hint.textContent = issue
      ? `${requirement}：${issue}`
      : `${requirement}：点选${where}中的 ${howMany}，`
        + `${ownPickGreyNote(pending)}再点「提交」；也可以点右端「放弃」。`;
  }
  $("btn-cancel").disabled = state.picks.length === 0 && !cancelAction(pending);
}

/** 只从自己手牌 / 装备区选一张：点一张牌 = **恰一条** `SelectCards`（面内位置）。
 *
 * 送出的仍是 `legal_actions` 里的那条骨架（`buildAction` 补 `picks`），不手拼 Action；
 * 与未知区域 / 亮牌模板的「一击即提交」同一姿态。合成载荷 / 尚未建局时只留内部态。
 */
async function submitOwnHandSinglePick(pending, slotIndex) {
  if (state.playback || state.submitBusy) return;
  if (!isOwnHandSinglePick(pending)) return;
  const actions = pending.legal_actions || [];
  const at = actions.findIndex((action) => action.kind === "SelectCards");
  if (at < 0) return;
  const before = selectionSnapshot();
  state.selectedOption = at;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [slotIndex];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    renderPending(state.view);
    return;
  }
  await submitAction(before);
}

/** 焦点手牌此刻的**重铸**候选；`null` = 这张牌不能重铸 / 不在出牌阶段。
 *
 * 唯一判据是 `legal_actions` 里真的有一条 ``Reforge`` 且牌号相同（M5-08b / D6）：
 * 前端**不**写"这张牌可重铸"的牌名表，也不读阶段名。服务端只在出牌阶段、且手里有
 * 可重铸牌时才发这个构造子（`effects/actions.py`）。
 */
function reforgeAction(pending, cardId) {
  if (!pending || cardId === null || cardId === undefined) return null;
  return (pending.legal_actions || []).find(
    (action) => action.kind === "Reforge"
      && action.card
      && String(action.card.card_id) === String(cardId),
  ) || null;
}

/** 控件区里的**重铸入口**（M5-08b）：与「使用」并列的另一个动作，不是它的一个目标。
 *
 * 只在手选路（出牌阶段）且**已选中一张可重铸的牌**时出现；按钮点一下即提交一条
 * ``Reforge``（见 :func:`submitReforge`）。它不铺目标、不进目标选择，也不开门。
 * 弹窗步骤里 `selectionEnabled()` 为假，入口不出现（只读判据不另写一份）。
 *
 * **牌名级预发动与重铸并存**（票 05 / 缺陷 A 的落法 = 并存）：♣【借刀杀人】这类牌同时有
 * `pending.card_preactivations` 的两步清单与【连环】授予的 ``Reforge``。点牌给焦点后
 * （`card-face.js:activateCard`），这里除了「重铸」再并列一个「使用【X】」——清单仍是
 * **使用**的入口，不进重铸；把重铸塞进清单会与"重铸不是使用"的口径打架。
 */
function renderReforgeEntry(pending) {
  if (!isHandPick(pending) || state.focusCardId === null) return;
  if (!selectionEnabled()) return;
  const action = reforgeAction(pending, state.focusCardId);
  if (!action) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "opt reforge";
  button.setAttribute("data-reforge", "true");
  button.textContent = `重铸【${cardName(action.card)}】`;
  button.title = "重铸：弃置这张牌并摸一张牌（不算使用，不消耗使用次数）。";
  button.addEventListener("click", () => submitReforge(pending, action));
  $("t-options").appendChild(button);
  renderCardPreativationEntry(pending, action.card);
}

/** 焦点手牌若**另有**牌名级预发动（服务端下发的清单），并列一个「使用【X】」入口（票 05）。
 *
 * 点牌已改由重铸入口接管（见 `card-face.js:activateCard`），使用方向不能再没有入口——
 * 裸【借刀杀人】在 `legal_actions` 里**没有** ``UseCard`` 候选（`tests/test_web.py` 钉），
 * 清单就是它唯一的使用路径。判据只读服务端下发的 `pending.card_preactivations[card.type]`，
 * 前端不认牌名。
 */
function renderCardPreativationEntry(pending, card) {
  const manifest = cardPreactivationManifest(pending, card);
  if (!manifest) return;
  // 优先用快照里的**展示副本**（候选里那张牌故意不带 `display_*`，见 `core.js:cardName`）。
  const shown = selfHandCard(card.card_id) || card;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "opt";
  button.setAttribute("data-preactivation-card", String(card.card_id));
  button.textContent = `使用【${cardName(shown)}】`;
  button.title = `按清单逐步选${preactivationPickWording(manifest)}；重铸不走清单。`;
  button.addEventListener("click", () => enterCardPreativation(pending, shown, manifest));
  $("t-options").appendChild(button);
}

/** 点一次「重铸」= **恰一次**真实 `Reforge` 提交（M5-08b / §5.1.3）。
 *
 * 提交的仍是 `legal_actions` 里扫描到的那一条（不手拼 Action）；选中目标一律丢弃
 * ——重铸没有目标。合成载荷 / 尚未建局时只留内部选中态，不发请求。
 */
async function submitReforge(pending, action) {
  if (state.playback || state.submitBusy || !selectionEnabled()) return;
  const at = (pending.legal_actions || []).indexOf(action);
  if (at < 0) return;
  const before = selectionSnapshot();
  state.selectedOption = at;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    renderPending(state.view);
    return;
  }
  await submitAction(before);
}

function renderSlots(pending) {
  // 亮牌模板（票 11 五谷 / 票 12 遗计）：全部亮牌 + 目标条；**不**走下面的位置窗口
  // （公开处理区的牌面是可见的）。
  const dialogKind = stepDialogKind(pending);
  // 票 93：两行观看手牌——上行目标手牌、下行自己的手牌；同花色置灰、四色各一才可提交。
  if (dialogKind === DIALOG_KINDS.watchTwoRows) {
    renderWatchRows(pending, { interactive: true });
    return;
  }
  // 票 01：按花色取牌（涉猎）——一行公开亮牌 + 同花色置灰，单独一个模板。
  if (dialogKind === DIALOG_KINDS.suit) {
    renderSuitPick(pending, { interactive: true });
    return;
  }
  if (dialogKind === DIALOG_KINDS.reveal) {
    renderReveal(pending, { interactive: true });
    return;
  }
  // 未知区域弹窗（票 08 盲挑 → 票 09 推广到反馈 / 拆 / 顺 / 寒冰剑，见 `isUnknownZoneStep`）：
  // 内容画成「?」槽位 + 可见牌面，点一张即提交。**提示区不再铺卡牌选项**：其余不能直选的
  // 选择面由 `modal.js:isSlotPositionPick` 也送进这个**位置窗口**（用户 2026-12-19 口径：
  // 能直接点选就直选、不能直接点选就开位置窗口）。
  if (dialogKind === DIALOG_KINDS.unknown) {
    renderUnknownZone(pending);
    return;
  }
  // 武将牌上的牌（huo-shenzhugeliang 票 02）：与常规卡牌**同一套牌面**（花色 / 点数 / 牌名
  // / 类型行 / 悬停说明），点一张 = 选中它；提交走既有的 `isSingleOptionalOption` / 候选条。
  if (dialogKind === DIALOG_KINDS.heroPick) {
    renderHeroZonePick(pending);
    return;
  }
  // 走到这里说明出现了一个没有模板的新选择面形状 ⇒ fail-closed：**不**在提示区铺
  // 卡牌选项（用户 2026-12-19：「全部取消这种设计」）。新的形状请先进位置窗口。
}

/** 武将牌上的牌点选（huo-shenzhugeliang 票 02）：一行**完整牌面**（`cardFaceNode`），点选即
 *  进 `state.picks`；与其余选择面的按钮语义相同（选中 → 右端「提交」/ 单张即点即提交）。
 *
 *  与位置窗口（`renderUnknownZone`）的差别：那里画的是"?"位置槽 + 可见牌面，这里是
 *  **宿主看得见的**自己武将牌上的牌（「星」），故按常规卡面画花色 / 点数。 */
function renderHeroZonePick(pending) {
  const box = $("t-options");
  const heading = document.createElement("div");
  heading.className = "small";
  const cap = selectionCap(pending);
  const pickText = cap === 1 ? "选择一张" : `选择一至 ${cap} 张`;
  heading.textContent = `武将牌上的牌（只有你可见）：这一步${pickText}，点选后提交。`;
  box.appendChild(heading);
  const row = document.createElement("div");
  row.className = "cards";
  (pending.slots || []).forEach((slot, index) => {
    if (!slot.card) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "card";
      chip.textContent = "？";
      chip.addEventListener("click", () => {
        toggleSlotPick(pending, index);
        renderPending(state.view);
      });
      row.appendChild(chip);
      return;
    }
    row.appendChild(
      cardFaceNode(slot.card, {
        selected: state.picks.includes(index),
        bottomLine: "武将牌上",
        onClick: () => {
          toggleSlotPick(pending, index);
          renderPending(state.view);
        },
      }),
    );
  });
  box.appendChild(row);
}

/** 未知区域弹窗的正文（票 08 / D3；票 09 推广到反馈 / 拆 / 顺 / 寒冰剑；票 06 分两档）：按
 *  **实际提供的区域**分组，手牌画「?」、可见的装备 / 判定牌画牌面。
 *
 * 两档的分界是服务端 ``spec.total`` 的上界（:func:`selectionCap`）——同一份约束，前端不另立
 * 真源：
 *  - ``cap === 1``：**点一张即提交**（:func:`submitUnknownPick`）。反间盲挑 / 反馈 / 拆 / 顺 /
 *    寒冰剑的既有手感一字不改；
 *  - ``cap > 1``：点一张只切换选中态（``.sel``），**「提交」是唯一提交点**（【定乱】展示至多
 *    X 张牌，票 06）。与 :func:`renderOwnZonePick` / 遗计式多选同形；「提交」的可点态在
 *    `pending.js:refreshSubmit`，载荷由 ``buildAction`` 按 ``state.picks`` 补。
 *
 * 分组完全由 `pending.slots` 的 `ref.zone` 推出：这一步没提供的区域**不画**
 * （反间盲挑只提供发动者手牌 ⇒ 没有装备区；反馈 / 拆 / 顺带装备 / 判定槽时才出现）。
 * 槽位顺序 = 载荷顺序，不重排——「位置」本身是公开事实。
 *
 * 步骤提示（`#t-target-hint`，折叠后镜像进标题条）里的**规则话术**读载荷的
 * `context.requirement`（服务端派生：反馈 =「获得伤害来源的一张牌」、拆 / 顺 =
 * 「选择目标区域里的一张牌」），前端只补一句"怎么点"的通用交互说明；没有载荷文案时
 * 才退回纯交互说明——不在这里抄第二份规则文本。
 */
function renderUnknownZone(pending) {
  const box = $("t-options");
  const cap = selectionCap(pending);
  const multi = isUnknownZoneMultipick(pending);
  const hint = $("t-target-hint");
  if (hint) {
    const action = multi ? `点选至多 ${cap} 张牌，再点「提交」。` : "点一张牌即提交。";
    const requirement = pending.context && pending.context.requirement;
    hint.textContent = requirement
      ? `${requirement}：${action}`
      : `${action}看不到牌面，选中后才揭晓。`;
  }
  // 多选档的候选骨架（票 06 §5.1）：把 `state.selectedOption` 指到那条 `SelectCards`，
  // `buildAction` 才有可补 `picks` 的对象（与 `renderOwnZonePick` / 遗计多选同一条路由）。
  if (multi) {
    const at = (pending.legal_actions || []).findIndex((action) => action.kind === "SelectCards");
    if (at >= 0) state.selectedOption = at;
  }
  for (const group of unknownSlotGroups(pending)) {
    const section = document.createElement("section");
    section.className = "unknown-zone";
    section.setAttribute("data-zone", group.zone);
    if (group.seat !== null && group.seat !== undefined) {
      section.setAttribute("data-seat", String(group.seat));
    }
    const head = document.createElement("div");
    head.className = "zone-head";
    head.textContent = group.label;
    section.appendChild(head);
    const row = document.createElement("div");
    row.className = "cards";
    for (const entry of group.slots) {
      const picked = multi && state.picks.includes(entry.index);
      const onClick = () => {
        if (!multi) return submitUnknownPick(pending, entry.index);
        toggleUnknownZonePick(pending, entry.index);
        renderPending(state.view);
        return null;
      };
      const node = entry.slot.card
        ? cardFaceNode(entry.slot.card, { selected: picked, onClick })
        : unknownSlotNode(picked);
      node.setAttribute("data-slot-index", String(entry.index));
      if (!entry.slot.card) {
        // 「?」槽位不是 `cardFaceNode`：点击由这里接，接的是**同一个**读数判据。
        node.addEventListener("click", async () => {
          await onClick();
        });
      }
      row.appendChild(node);
    }
    section.appendChild(row);
    box.appendChild(section);
  }
}

/** 一张「?」槽位：与牌面同尺寸（88×124）。``selected`` = 多选档里已被点中（`.sel`，
 *  与 :func:`cardFaceNode` 的选中态同一个类名）；单选档点它 = 一次提交。 */
function unknownSlotNode(selected = false) {
  const node = document.createElement("button");
  node.type = "button";
  node.className = "card face unknown";
  // 真浏览器的 classList 与 className 同步；烟测的 DOM 垫片是两份存储，故两处都写
  // （既有的 `cardFaceNode` 也是「className 赋值 + classList.add」同一写法）。
  node.classList.add("card", "face", "unknown");
  if (selected) node.classList.add("sel");
  node.textContent = "?";
  return node;
}

/** 未知区域的槽位分组（按载荷顺序；同一 `(座位, 区域)` 一组）。 */
function unknownSlotGroups(pending) {
  const groups = new Map();
  (pending.slots || []).forEach((slot, index) => {
    const ref = (slot && slot.ref) || {};
    const key = `${ref.seat ?? "?"}:${ref.zone ?? "?"}`;
    let group = groups.get(key);
    if (!group) {
      group = { seat: ref.seat, zone: ref.zone || "hand", slots: [] };
      groups.set(key, group);
    }
    group.slots.push({ slot, index });
  });
  return [...groups.values()].map((group) => {
    const hidden = group.slots.filter((entry) => !entry.slot.card).length;
    const base = zoneLabel({ seat: group.seat, zone: group.zone });
    return {
      ...group,
      label: hidden
        ? `${base}（牌面未知，共 ${hidden} 张）`
        : base,
    };
  });
}

/** 未知区域：单选档点一张槽位 = **一次提交**（`picks` 填该槽位在面内的位置）。
 *
 * 送出的仍是 `legal_actions` 里那条 `SelectCards`（骨架 + `picks` 由 `buildAction` 补），
 * 不手拼 Action、不把实体牌 id 回传。引擎给**单选档**的候选是一槽一条（`total=(1,1)` 的
 * 全部组合），故一击即为完整答案；**多选档**（`cap > 1`，票 06）不走这里——点牌只切换
 * 选中态，出口是「提交」。
 */
async function submitUnknownPick(pending, index) {
  if (state.playback || state.submitBusy) return;
  if (stepDialogKind(pending) !== DIALOG_KINDS.unknown) return;
  const actions = pending.legal_actions || [];
  const at = actions.findIndex((action) => action.kind === "SelectCards");
  if (at < 0) return;
  const before = selectionSnapshot();
  state.selectedOption = at;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [index];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    renderPending(state.view);
    return;
  }
  await submitAction(before);
}

/** 未知区域**多选档**：点一张槽位 = 选中 / 取消它（票 06）。
 *
 * 与 :func:`submitUnknownPick` 的分界只有一个：:func:`isUnknownZoneMultipick`（未知区域 ∧
 * `selectionCap(pending) > 1`）。此时点牌**不发任何提交**（用户口径见票面 §6：不保留"点一张
 * 即提交"的快捷），唯一的提交点是「提交」键；载荷由 `buildAction` 按 `state.picks` 补
 * （升序规范化住 `answer.js:buildAction`）。
 *
 * 候选骨架的指向也在这里补一次（`renderUnknownZone` 铺面时已指过）：点击后的重绘若发生在
 * 别的路径上（例如 `renderPending` 被别处替换），仍不会出现"选好了却没有可补的候选"。
 */
function toggleUnknownZonePick(pending, index) {
  if (state.playback || state.submitBusy) return;
  if (!isUnknownZoneMultipick(pending)) return;
  const at = (pending.legal_actions || []).findIndex((action) => action.kind === "SelectCards");
  if (at >= 0) state.selectedOption = at;
  toggleSlotPick(pending, index);
  state.lastRejectReason = "";
}

/** 选择面的张数区间 ``[least, most]``（服务端 ``spec.total`` 的归一化；缺省 ``[1, 1]``）。
 *
 * 张数**只读**服务端规格：标题（`modal.js:unknownZoneTitle`）与可提交文案
 * （`pending.js:refreshSubmit`）都从这里读同一份归一化，不在各自那里再算一遍。
 */
function selectionRange(pending) {
  const total = (pending && pending.spec && pending.spec.total) || [1, 1];
  const least = Math.max(1, Number(total[0]) || 1);
  return [least, Math.max(least, Number(total[1]) || least)];
}

/** 选择面的张数上限（:func:`selectionRange` 的上界；缺省 1）。 */
function selectionCap(pending) {
  return selectionRange(pending)[1];
}

/** 弹窗开着（`selectionEnabled()` 为假）时，**哪几类槽位面**仍要接点选。
 *
 * 判据只有两条，都读载荷形状 / `spec.total`，不认技能 id：
 *  - `heroPick`：武将牌上的牌，正文就在弹窗里（huo-shenzhugeliang 票 02）；
 *  - :func:`isUnknownZoneMultipick`：未知区域的多选档（票 06）——点牌只是收进 `state.picks`，
 *    提交点是弹窗外的「提交」键。
 * 单选档的未知区域（`cap === 1`）不在此列：点一张即提交，入口是 `submitUnknownPick`。
 */
function dialogSlotPickAllowed(pending) {
  if (stepDialogKind(pending) === DIALOG_KINDS.heroPick) return true;
  return isUnknownZoneMultipick(pending);
}

/** 点一个槽位 = 选中 / 取消它；**上限之内**才收下（票 15：【遗计】一次可选两张，多选不得越界）。
 *
 * 上限是服务端 ``spec.total`` 的纯函数（与 :func:`cardFace` 同一条"当前状态的纯函数"纪律），
 * 故这里只做越界拒绝，不做任何跨询问的记账。
 *
 * **票 15**：自己区域的多选面上，"这一槽此刻点不动"由预览回包的 ``disabled`` 回答
 * （`candidates.js:ownPickSlotDisabled`，与 :func:`cardFace` 的置灰**同一条**判据）——
 * 置灰不只在样式上，点击口同样拒收。点/取消之后重排一次预览（服务端现算新的一组）。
 */
function toggleSlotPick(pending, index) {
  // 选择面槽位是牌桌选择入口（D8）：只读态里 no-op，与点牌 / 点座共用一条判据。
  // 例外：正文**就在弹窗里**的两类槽位面——武将牌上的牌（huo-shenzhugeliang 票 02）与
  // 未知区域的**多选档**（票 06）。弹窗开着时 `selectionEnabled()` 为假（牌桌不可选），
  // 但这两面的牌必须点得动；单选档的未知区域不在此列（点一张即提交，走 `submitUnknownPick`）。
  if (!selectionEnabled() && !dialogSlotPickAllowed(state.view ? state.view.pending : null)) {
    return;
  }
  const at = state.picks.indexOf(index);
  if (at >= 0) {
    state.picks.splice(at, 1);
    if (isOwnZonePick(pending)) ownPickPreviewSchedule(pending);
    return;
  }
  if (state.picks.length >= selectionCap(pending)) return;
  if (ownPickSlotDisabled(pending, index)) return;
  state.picks.push(index);
  if (isOwnZonePick(pending)) ownPickPreviewSchedule(pending);
}

/** 「提供一张 B」面（票 14 §C）：渲染实现**不是**选择面块——候选牌已经在 :func:`renderTable`
 * 里按 :func:`cardFace` **就地**亮在本人手牌 / 装备区 / 判定区上，这里只留一句"怎么点"。
 *
 * 与 :func:`renderSlots` 的分岔点只有一处（`renderPending` 的 `slots` 分支）：
 * `provide_type` 非空走这里，其余一字不改（规则 B 窄化到"提供 B"面，`design.md` §11 C）。
 */
function renderProvide(pending) {
  const hint = $("t-target-hint");
  if (!hint) return;
  const total = (pending.spec && pending.spec.total) || [1, 1];
  const named = (pending.slots || []).map((slot) => slot.card).find(Boolean);
  const name = (named && named.name) || pending.provide_type;
  hint.textContent = state.picks.length >= total[0]
    ? `已提供 ${state.picks.length} 张【${name}】，可以提交。`
    : `在当前亮起的牌上直接点选：提供一张【${name}】（已选 ${state.picks.length} 张）。`;
}

/** 「提供一张 B」面：点一张就地高亮的牌 = 选中 / 取消它对应的**面上槽位**（票 14）。
 *
 * 提交的答案是**面内位置**（`picks`），由既有 `SelectCards` 骨架补上（`buildAction`）——
 * 虚拟 B 背后没有实体牌，回传实体 id 会把"转出来的是哪张"丢掉。
 */
function toggleProvidePick(slotIndex) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !isProvide(pending)) return;
  const at = state.picks.indexOf(slotIndex);
  if (at >= 0) {
    state.picks.splice(at, 1);
  } else {
    const total = (pending.spec && pending.spec.total) || [1, 1];
    if (state.picks.length < total[1]) state.picks.push(slotIndex);
  }
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

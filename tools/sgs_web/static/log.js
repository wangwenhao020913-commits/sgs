/* SGS 前端 · 事件流：简易（服务端叙事）/ 完整重点 / 完整全部三档的渲染。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 *
 * **简易档的纪律（U1-05）**：条目由服务端 `narrative.py` 生成并已按查看者过滤；前端
 * 只按 `segments[].cls` 上色，**不读快照 / 记录去补事实、也不判断隐藏信息**。完整两档
 * 仍是既有的记录流渲染（`describeRecord`），行为不变。
 */
"use strict";

/* ------------------------------------------------------------------ 日志 */

/** 事件流的**滚动窗口**（table-ux-overhaul 票 01）：`#t-log` 的 `<li>` 与两份本地序列
 *  （`state.logRecords` / `state.narrative`）共用同一个上限，**与详略档无关**。
 *
 *  为什么：一局 8 人长局实测 6612 条记录（`timing` 3080 / `query` 1052 / `action` 1052 /
 *  `frame` 838 / `delta` 588）。此前每个 `<li>` 都留着，且每一步 `scrollLogToBottom()`
 *  都要 `scrollIntoView` 一次——强制布局的成本随子树线性增长，这是"越打越卡"的前端那一半。
 *  500 条 ≈ 面板一屏的几十倍，滚回去看历史的窗口足够；更早的条目仍可从回放页看。 */
const LOG_ITEM_LIMIT = 500;

/** 事件流的详略；`simple` = 默认的服务端叙事，`focus` = 隐藏对手之间的响应往来。 */
const LOG_MODES = ["simple", "focus", "all"];

/** 移动原因的中文（M5-08b）：完整档也不把 `REFORGE` 英文漏给玩家；其余原因保留报文值
 *  （完整档本来就是记录流原文，不在这里另翻一套规则话术）。 */
const MOVE_REASON_LABELS = Object.freeze({ REFORGE: "重铸" });

function logMode() {
  const node = $("t-log-mode");
  const mode = node && node.value ? node.value : "simple";
  return LOG_MODES.includes(mode) ? mode : "simple";
}

/** 这条记录在**重点**模式下要不要显示。回放页用同一判据（显式传模式与查看者）。
 *
 * `mode` / `humanSeat` 是给回放页的显式参数：回放的查看者来自录像侧车 meta，而不是
 * 当前牌桌的 `state.view`。`simple` 档不消费记录流，故这里直接放行。
 */
function keepRecord(record, querySeat, mode = logMode(), humanSeat = undefined) {
  if (mode !== "focus") return true;
  // `action` 记录不带座位，故用"上一条询问的 actor"当它的座位（记录流里询问与应答严格相邻）。
  const seat = record.kind === "query" ? record.query.actor : querySeat;
  const me = humanSeat === undefined
    ? (state.view ? state.view.human_seat : null)
    : humanSeat;
  if (record.kind === "query" || record.kind === "action") return seat === me;
  if (record.kind === "delta" && record.delta_type === "deck_shuffle") return false;
  return true;
}

/** 本地回放已经走到哪条记录：叙事条目只播到这一刻（切档不会提前泄露下一批）。 */
function playbackSeqLimit() {
  const playback = state.playback;
  if (!playback) return Infinity;
  const index = playback.index - 1;
  if (index < 0) return -1;
  const record = playback.records[index];
  return record && typeof record.seq === "number" ? record.seq : -1;
}

/** `#t-log` 只留最近 `LOG_ITEM_LIMIT` 条（两条追加口共用；滚动条贴底逻辑不变）。
 *
 *  从**头部**摘（最旧的先走），保留最新的那一段：面板平时就贴在底部，用户看到的是最新
 *  的几百条。`children` 是活视图，故每摘一条都重新取下标 0，不先拷贝一份列表。 */
function trimLogItems(log = $("t-log")) {
  if (!log || typeof log.removeChild !== "function") return;
  while (log.children.length > LOG_ITEM_LIMIT && log.children.length) {
    log.removeChild(log.children[0]);
  }
}

/** 两份本地序列也只留最近 `LOG_ITEM_LIMIT` 条（票 01；`state.narrativeShown` 是下标，
 *  摘掉几条就前移几条，否则下一次 `appendNarrativeThrough` 会漏播一段）。
 *
 *  调用点是**推入方**（`session.js`）：收拢在这里是因为上限只该有一份真源。 */
function trimStreamState() {
  const dropRecords = state.logRecords.length - LOG_ITEM_LIMIT;
  if (dropRecords > 0) state.logRecords.splice(0, dropRecords);
  const dropNarrative = state.narrative.length - LOG_ITEM_LIMIT;
  if (dropNarrative > 0) {
    state.narrative.splice(0, dropNarrative);
    state.narrativeShown = Math.max(0, state.narrativeShown - dropNarrative);
  }
}

/** 一条叙事条目 → `<li>`：分隔线只写文本；行动行把服务端的颜色类原样搬到 span 上。 */
function appendNarrativeEntry(entry, log = $("t-log")) {
  if (!log || !entry) return null;
  const item = document.createElement("li");
  if (entry.kind === "divider") {
    item.className = "nar-divider";
    item.textContent = entry.text || "";
  } else {
    item.className = "nar-line";
    for (const segment of entry.segments || []) {
      const span = document.createElement("span");
      span.className = `nar-${segment.cls || "act"}`;
      span.textContent = segment.text || "";
      item.appendChild(span);
    }
  }
  log.appendChild(item);
  trimLogItems(log);
  return item;
}

/** 把已收到的叙事条目追加到当前 `<li>` 流里，直到记录 `seq` 达到 `limit`。 */
function appendNarrativeThrough(limit) {
  if (logMode() !== "simple") return;
  while (state.narrativeShown < state.narrative.length) {
    const entry = state.narrative[state.narrativeShown];
    if (!entry || !(entry.seq <= limit)) break;
    appendNarrativeEntry(entry);
    state.narrativeShown += 1;
  }
}

/** 一条记录 → `<li>`（牌桌与回放共用；`banner` 只用于回放当前位置）。
 *
 * 简易档不消费记录流，故 `appendLog` 只为完整档服务。`log` / `mode` / `humanSeat`
 * 让回放页显式传入自己的容器与查看者，不再复制一套 DOM 拼接。
 *
 * **无懈窗口合并**（table-ux-overhaul 票 05）：同一 `window_frame` 的若干条询问 / 声明
 * 先试 :func:`mergeNullifyWindow`——并得进去就没有新行（DOM 形状仍是一个普通 `<li>`，
 * 只是它被就地更新）。回放的"当前位置"那条（`banner`）不合并：它要单独高亮。
 */
function appendLog(
  record,
  querySeat,
  { log = $("t-log"), mode = logMode(), humanSeat = undefined, banner = false } = {},
) {
  if (!keepRecord(record, querySeat, mode, humanSeat)) return false;
  if (!banner && mergeNullifyWindow(record, log)) return true;
  const item = document.createElement("li");
  if (banner) item.className = "banner";
  item.innerHTML = describeRecord(record);
  log.appendChild(item);
  // 票 01：只留最近 `LOG_ITEM_LIMIT` 条（渲染形状一个字不改）。
  trimLogItems(log);
  return true;
}

/* ------------------------------------------------------------------ 无懈窗口的合并条目 */

/** 同一 `window_frame` 的若干条询问 / 声明只占**一条**「无懈窗口」条目（票 05）。
 *
 *  无懈是**收集式**窗口：引擎按应答者区间逐个座位发一次 `RESPOND`（每个座位一条询问 +
 *  一条应答记录），六人局就是十几条记录。事件流按"一个窗口一件事"读才对得上规则（收齐
 *  声明、首个声明者生效），故这里把同一 `window_frame` 的记录并进一条条目：每问一个座位
 *  就把它添进「询问」列表，每声明一次就补一条「声明」，**不逐座刷行**。玩家**自己的**
 *  那一问仍由 `pending.js` 的 `isOwnPending` 单独呈现——合并只动事件流，不动询问面。
 *
 *  记账按**事件流容器**分开（牌桌 `#t-log` 与回放 `#r-log` 互不串味）：`window_frame`
 *  是引擎帧号、跨局会重复，故清空容器时必须调 :func:`resetWindowLogs`，否则窗口会并进
 *  一个已经不在文档里的旧节点（看起来像记录被吞了）。
 */
const windowLogStates = new WeakMap();

function windowLogState(log) {
  let entry = windowLogStates.get(log);
  if (!entry) {
    entry = { windows: new Map(), queries: new Map() };
    windowLogStates.set(log, entry);
  }
  return entry;
}

/** 丢掉某个事件流容器的合并记账（重画整条流 / 换局时调用）。 */
function resetWindowLogs(log = $("t-log")) {
  if (log) windowLogStates.delete(log);
}

/** 这条询问属于哪一层无懈窗口：`window_frame`（帧号）；不是这扇窗口 ⇒ `null`。 */
function nullifyWindowFrame(query) {
  if (!query || query.kind !== "RESPOND" || query.cause !== "NULLIFY") return null;
  const frame = Number(query.window_frame || 0);
  return frame > 0 ? frame : null;
}

/** 合并条目的文案：「无懈窗口 · 目标 座位 N · 询问 座位 0、1 · 声明 座位 1【无懈可击】」。 */
function nullifyWindowText(entry) {
  const parts = [`<span class="k">#${entry.seq}</span> 无懈窗口`];
  if (entry.target !== null && entry.target !== undefined) {
    parts.push(`目标 座位 ${entry.target}`);
  }
  if (entry.askers.length) {
    parts.push(`询问 座位 ${entry.askers.join("、")}`);
  }
  for (const line of entry.declared) parts.push(line);
  return parts.join(" · ");
}

/** 一条声明的人话：真牌走牌名，`ActivateSkill`（提供者 / 转化）走技能名。
 *
 *  投影会裁掉**别人**应答的牌面 / 技能细节（只留 `kind` + `answers_seq`）：那时只说
 *  「座位 N 声明」——合并条目不许比逐条渲染多泄露一格。
 */
function nullifyDeclaration(seat, action) {
  if (!action) return `座位 ${seat} 声明`;
  if (action.skill_id || action.skill_name) {
    return `座位 ${seat} 声明（${skillActionLabel(action)}）`;
  }
  if (action.card) return `座位 ${seat} 声明【${cardName(action.card)}】`;
  return `座位 ${seat} 声明`;
}

/** 把一条记录并进「无懈窗口」条目；不是这扇窗口 ⇒ `false`（调用方照常逐条渲染）。
 *
 *  询问记录 = 某个座位被问了一次（登记 `seq → 窗口`，应答靠 `answers_seq` 找回来）；
 *  应答记录 = 它声明了（只有**接受且不是 `Pass`** 的才进"声明"列表）。
 */
function mergeNullifyWindow(record, log) {
  if (!log) return false;
  const logState = windowLogState(log);
  if (record.kind === "query") {
    const frame = nullifyWindowFrame(record.query);
    if (frame === null) return false;
    logState.queries.set(record.seq, { frame, seat: record.query.actor });
    let entry = logState.windows.get(frame);
    if (!entry) {
      entry = {
        seq: record.seq,
        target: record.query.target,
        askers: [],
        declared: [],
        item: document.createElement("li"),
      };
      logState.windows.set(frame, entry);
      log.appendChild(entry.item);
    }
    if (!entry.askers.includes(record.query.actor)) {
      entry.askers.push(record.query.actor);
    }
    entry.item.innerHTML = nullifyWindowText(entry);
    trimLogItems(log);
    return true;
  }
  if (record.kind !== "action") return false;
  // 应答靠 `answers_seq` 找回它回答的那一问：线上报文把它放在记录顶层（派生字段），
  // 合成夹具也可能只在行动里带一份——两处都认，别让合并依赖某一种形状。
  const answered = record.answers_seq !== undefined
    ? record.answers_seq
    : (record.action && record.action.answers_seq);
  const asked = logState.queries.get(answered);
  if (!asked) return false;
  const entry = logState.windows.get(asked.frame);
  if (!entry) return false;
  if (record.accepted && record.action && record.action.kind !== "Pass") {
    entry.declared.push(nullifyDeclaration(asked.seat, record.action));
    entry.item.innerHTML = nullifyWindowText(entry);
  }
  return true;
}

/** 滚到底：先写 `scrollTop`（可被烟测直接断言），再让最后一条进入视口。 */
function scrollLogToBottom(log = $("t-log")) {
  if (!log) return;
  log.scrollTop = log.scrollHeight;
  const last = log.lastChild;
  if (last) last.scrollIntoView({ block: "nearest" });
}

/** 重画整条事件流（切换详略时需要把已渲染的清掉重来）。
 *
 * 简易档只画服务端叙事（`state.narrative`）；完整两档沿用记录流渲染。**切回简易档
 * 不会重新请求**：叙事条目随视图增量一起收下，已经够整屏重画。
 */
function renderLog() {
  const log = $("t-log");
  log.innerHTML = "";
  // 票 05：整条流重画 ⇒ 无懈窗口的合并记账跟着清（否则并进已摘掉的旧节点）。
  resetWindowLogs(log);
  state.narrativeShown = 0;
  if (!state.view) return;
  if (logMode() === "simple") {
    appendNarrativeThrough(playbackSeqLimit());
    scrollLogToBottom();
    return;
  }
  let querySeat = null;
  const records = state.logRecords.length ? state.logRecords : (state.view.records || []);
  for (const record of records) {
    if (record.kind === "query") querySeat = record.query.actor;
    appendLog(record, querySeat);
  }
  scrollLogToBottom();
}

function describeRecord(record) {
  if (record.kind === "header") return `<span class="k">开局</span> 种子 ${record.seed} · ${record.rule_config.player_count} 人`;
  if (record.kind === "timing") {
    const who = record.actor !== null && record.actor !== undefined ? ` · 座位 ${record.actor}` : "";
    return `<span class="k">#${record.seq}</span> ${timingLabel(record.timing)}${who}`;
  }
  if (record.kind === "query") return `<span class="k">#${record.seq}</span> 询问 ${record.query.kind} → 座位 ${record.query.actor}`;
  if (record.kind === "action") {
    return `<span class="k">#${record.seq}</span> 应答 ${describeAction(record.action)} ${record.accepted ? "（接受）" : "（被拒）"}`;
  }
  if (record.kind === "frame") return `<span class="k">#${record.seq}</span> 结算帧 ${record.op} ${record.frame_kind}（深度 ${record.depth}）`;
  if (record.kind === "game_end") return `<span class="k">#${record.seq}</span> 终局 ${record.result} · 获胜座位 [${(record.winners || []).join("、")}] · ${record.reason}`;
  if (record.kind === "delta") {
    if (record.delta_type === "card_move") {
      const reason = MOVE_REASON_LABELS[record.reason] || record.reason;
      // M5-09c：隐藏区（牌堆 / 手牌）之间的移动在服务端已脱敏——`cards` 为空、`card_count`
      // 给张数（公开区 / 自己经手的移动仍带牌面）。完整档只按下发值渲染，不做可见性判断。
      // ai-view 票 12：交换的**混合**移动两格同时带（明置的照发、普通的只给张数），
      // 故两段都要拼，不是二选一。【蛊惑】的声明牌面（`cards` 全是 `concealed`）例外：
      // 那些 `cards` 已是全部张数，再拼 `card_count` 会把同一批写两遍。
      const cards = record.cards || [];
      const declared = cards.length > 0
        && cards.every((card) => Boolean(card) && card.concealed === true);
      const moved = `${cards.length ? cardsLabel(cards) : ""}`
        + `${!declared && record.card_count ? ` · ${record.card_count} 张牌` : ""}`;
      // 票 07（spec §2.2）：进处理区且不是使用段 = **亮出**（五谷 / 判定 / 判定区 / 蛊惑）。
      // 使用 / 打出的 hand→processing 仍写「牌移动 …（USE）」，与叙事「使用」一行同口径。
      const to = record.to_zone || {};
      const verb = to.zone === "processing" && record.reason !== "USE" ? "亮出" : "牌移动";
      return `<span class="k">#${record.seq}</span> ${verb} ${zoneLabel(record.from_zone)} → ${zoneLabel(record.to_zone)}（${reason}）${moved}`;
    }
    if (record.delta_type === "hp_change") return `<span class="k">#${record.seq}</span> 体力 座位 ${record.seat} ${record.before} → ${record.after}`;
    if (record.delta_type === "chained_change") {
      // M5-08d：横置 / 重置的状态变化在完整档也写人话（U1-05 的简易档由服务端叙事写）。
      return `<span class="k">#${record.seq}</span> 座位 ${record.seat} ${record.chained ? "横置" : "重置"}`;
    }
    if (record.delta_type === "flipped_change") {
      return `<span class="k">#${record.seq}</span> 座位 ${record.seat} ${record.flipped ? "翻面（背面朝上）" : "翻回正面"}`;
    }
    if (record.delta_type === "wine_change") {
      return `<span class="k">#${record.seq}</span> 座位 ${record.seat} ${record.active ? "进入【酒】状态" : "【酒】加伤消失"}`;
    }
    if (record.delta_type === "show") {
      // 票 07（spec §2.2）：展示统一形状——牌堆档写「展示牌堆顶」，手牌 / 装备 / 处理区
      // 写「展示」。完整档与简易档（服务端叙事）同一个词，不出现「亮出」。
      const deck = (record.from_zone || {}).zone === "deck";
      return `<span class="k">#${record.seq}</span> ${deck ? "展示牌堆顶" : "展示"} 座位 ${record.seat}${record.cards ? cardsLabel(record.cards) : ""}`;
    }
    if (record.delta_type === "card_reveal") {
      return `<span class="k">#${record.seq}</span> 亮牌 座位 ${record.seat}${record.card ? cardsLabel([record.card]) : ""}`;
    }
    if (record.delta_type === "deck_reveal") {
      return `<span class="k">#${record.seq}</span> 展示牌堆顶 座位 ${record.seat}${record.cards ? cardsLabel(record.cards) : ""}`;
    }
    if (record.delta_type === "identity_deal") return `<span class="k">#${record.seq}</span> 身份 座位 ${record.seat}（只有自己 / 主公 / 阵亡者公开）`;
    if (record.delta_type === "identity_reveal") return `<span class="k">#${record.seq}</span> 亮明身份 座位 ${record.seat}`;
    if (record.delta_type === "hand_swap") {
      // bingshi-shi-lusu 票 04：交换 = 一次原子操作 ⇒ 一条摘要、**没有牌面**（记录里本来
      // 就没有牌 id）。简易档由服务端叙事写同一件事（`narrative.py:_hand_swap`）。
      const lost = (seat, count) => `座位 ${seat} 失去 ${Number(count) || 0} 张`;
      const gained = (seat, count) => `座位 ${seat} 获得 ${Number(count) || 0} 张`;
      return `<span class="k">#${record.seq}</span> 交换手牌 座位 ${record.a} ⇄ 座位 ${record.b}`
        + `（${lost(record.a, record.a_lost)}、${gained(record.a, record.a_gained)}；`
        + `${lost(record.b, record.b_lost)}、${gained(record.b, record.b_gained)}）`;
    }
    return `<span class="k">#${record.seq}</span> 洗牌`;
  }
  return `<span class="k">#${record.seq || ""}</span> ${record.kind}`;
}

/** 一条应答的人话。牌桌下发的 `action` 可能只有 `kind`（对手的应答被投影裁掉了细节），
 *  故先判"展开所需字段在不在"：裁过的只说**中性中文**的动作类型（`ACTION_KIND_LABELS`），
 *  不读英文构造子名、也不写「undefined」。
 *
 *  预发动确认在记录流里的形态就是复合 `ActivateSkill`（`picks` / `choices` 都在）；
 *  回放页的事件流把它摊开，用户才看得见"确认发动"选了什么。
 */
function describeAction(action) {
  if (!action) return "？";
  const kind = action.kind;
  const trimmed = ACTION_KIND_LABELS[kind] || "应答";
  if ((kind === "UseCard" || kind === "PlayCard" || kind === "SubstituteJudgeCard") && !action.card) return trimmed;
  if (kind === "ActivateSkill" && !action.skill_id && !action.skill_name) return trimmed;
  if (kind === "ArrangeCards" && !action.order) return trimmed;
  if (kind === "SelectOption" && typeof action.choice !== "string") return trimmed;
  if (kind === "DiscardCards" && !(action.cards || []).length) return trimmed;
  let text = actionLabel(action);
  if (action.kind === "ActivateSkill" && action.choices && action.choices.length) {
    text += ` → ${action.choices.join("、")}`;
  }
  return text;
}

/** 时机枚举名 → 中文。只做**通用裁剪**（前缀 + 阶段专名），不逐条手抄 83 个名字。 */
const TIMING_PREFIXES = [
  ["PHASE_PREPARE", "准备阶段"],
  ["PHASE_JUDGE", "判定阶段"],
  ["PHASE_DRAW", "摸牌阶段"],
  ["PHASE_PLAY", "出牌阶段"],
  ["PHASE_DISCARD", "弃牌阶段"],
  ["PHASE_FINISH", "结束阶段"],
  // 判定帧的三个时点：逐字译出来，"这次判定属于哪个座位"才读得清
  // （事件流的人话里带 `· 座位 N`，而 N 就是被判定者）。
  ["JUDGE_CARD_BEFORE_EFFECT", "判定牌生效前"],
  ["JUDGE_CARD_AFTER_EFFECT", "判定牌生效后"],
  ["JUDGE_ON", "判定开始"],
  ["JUDGE_", "判定"],
  ["TURN_", "回合"],
  ["GAME_", "开局"],
];

function timingLabel(timing) {
  if (!timing) return "时机";
  for (const [prefix, label] of TIMING_PREFIXES) {
    if (timing === prefix || timing.startsWith(prefix)) {
      const rest = timing.slice(prefix.length).replace(/^_/, "");
      const suffix = { "": "", START: "开始", END: "结束", IDLE: "空闲", BEFORE: "前", AFTER: "后" }[rest];
      return suffix === undefined ? `${label} ${rest}` : `${label}${suffix}`;
    }
  }
  return timing;
}

/** 区域引用 → 人话（U4-06 / D13）：有武将名时写**武将名**，否则退回「座位N」。
 *
 *  拆 / 顺的选择面（`options.js:unknownSlotGroups`）与完整档事件流共用这一处。视图读
 *  `tableViewForRender()`：回放期就是逐事件派生的 live view，与表体同一份数据源。
 */
function zoneLabel(ref) {
  if (!ref) return "（初次）";
  const names = { deck: "牌堆", hand: "手牌", discard: "弃牌堆", processing: "处理区", equip: "装备区", judge: "判定区" };
  let where = "";
  if (ref.seat !== null && ref.seat !== undefined) {
    const view = tableViewForRender();
    const player = playerAt(view, ref.seat);
    const hero = player ? String(heroNameOf(player, view) || "").trim() : "";
    // 旧载荷没有 `hero_name` 时 `heroNameOf` 会退回目录 / 引擎 id：那不是「武将名」，
    // 别把 id 写进玩家文案（fail-closed 到座位号）。
    const assigned = view ? heroIdAt(view, ref.seat) : "";
    const named = hero && hero !== "（无武将）" && hero !== assigned ? hero : "";
    where = named ? `${named} ` : `座位${ref.seat} `;
  }
  return `${where}${names[ref.zone] || ref.zone}`;
}

function cardsLabel(cards) {
  if (!cards || !cards.length) return "";
  return ` · ${cards.map((card) => card.name).join("、")}`;
}

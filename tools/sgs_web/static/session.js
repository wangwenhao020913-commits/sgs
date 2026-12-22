/* SGS 前端 · 会话：接收视图、事件回放、处理区派生。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------ 会话视图的接收与应用 */

let playbackTimer = null;

/* ------------------------------------------------ 展示硬停（票 07 / spec D8） */

/** `anim.ini` 的 `hold_rate` → 展示硬停的速率因子（缺省 1，夹 `0.1..5`）。
 *
 * **调用时**才解析（`anim.ini` 是页面启动异步载入的；改文件 + 刷新即生效，不改 JS）。
 * 钳制归读者侧（`anim.js` 只搬数字）：缺键 / 非数字 ⇒ 1；0 或负数 ⇒ 0.1；大于 5 ⇒ 5。
 */
function holdRate() {
  const raw = typeof animTiming === "function" ? Number(animTiming("hold_rate")) : Number.NaN;
  const value = Number.isFinite(raw) ? raw : 1;
  return Math.min(5, Math.max(0.1, value));
}

/** 一条记录要停多久：服务端接入层贴的 `hold_ms`（500×(N+1)）× `holdRate()`；0 = 不停。
 *
 * `hold_ms` 是**播放参数**（不进记录流、不进引擎）；前端只乘速率因子，不自己按牌数算。
 * 回放页（`replay.js:scheduleReplayTick`）也读这一个口——两条路径同一份计算。
 */
function recordHoldMs(record) {
  const raw = record ? Number(record.hold_ms) : Number.NaN;
  if (!Number.isFinite(raw) || raw <= 0) return 0;
  return Math.round(raw * holdRate());
}

/** 展示队列：取到带 `hold_ms` 的记录就**入队一条**，到点前不处理下一条。
 *
 * 连续多条按到达顺序各停各的（后一条的起点 = 前一条的终点，时长相加），**不合并、不丢**。
 * 队列只服务"人眼看"的回放；`stepPlayback(true)`（冲刷 / 烟测快进）不入队。
 */
const playbackHoldQueue = [];

/** 把这条记录排进展示队列；返回"从现在起还要等多久"（队列里排在它前面的都算上）。
 *
 * `dueAt` 用 `Date.now()` 算（烟测可换假时钟），绝不 sleep：等待仍由 `setTimeout` 排。
 */
function queuePlaybackHold(record) {
  const ms = recordHoldMs(record);
  if (!ms) return 0;
  const now = Date.now();
  const last = playbackHoldQueue[playbackHoldQueue.length - 1];
  const start = Math.max(now, last ? last.dueAt : now);
  const dueAt = start + ms;
  playbackHoldQueue.push({ seq: record.seq, ms, dueAt });
  return dueAt - now;
}

/** 到点的队列项出队（已停满的不再拦住下一条）。 */
function prunePlaybackHolds(now = Date.now()) {
  while (playbackHoldQueue.length && playbackHoldQueue[0].dueAt <= now) {
    playbackHoldQueue.shift();
  }
}

/** 展示队列还要等多久（0 = 没有硬停）。 */
function playbackHoldRemaining(now = Date.now()) {
  prunePlaybackHolds(now);
  const last = playbackHoldQueue[playbackHoldQueue.length - 1];
  return last ? Math.max(0, last.dueAt - now) : 0;
}

/** 收掉展示队列（冲刷 / 换批次 / 收尾；输入锁随之由 `state.playback` 解除）。 */
function clearPlaybackHolds() {
  playbackHoldQueue.length = 0;
}

/* ------------------------------------------------ 中央舞台：三组与寿命（U3-01） */

/** 弃牌组的来源原因（D2 / D7）：弃置 / 重铸 / 装备替换 + 拆顺（LOSE）。
 *  使用（USE）与判定（JUDGE）**不算弃牌**：它们只从「处理中」淡出。 */
const DISCARD_REASONS = new Set(["DISCARD", "REFORGE", "LOSE"]);

/** 隐藏区（D2）：牌面不公开的落点。反间的展示是「处理区 → 隐藏区 + 承载帧 SKILL」
 *  那一条（D6）；当前能从处理区走进去的只有手牌（牌堆方向留作同一判据）。 */
const HIDDEN_ZONES = new Set(["hand", "deck"]);

/** 舞台停留（D9 / U4-03）：`0.5 × (N+1)` 秒，N = **产生该舞台项的那条记录**的牌数。
 *
 * N 只由产生它的记录决定（记在 `item.stage.batch`）：换组 / 跨 `commit` 都不重算，
 * 依次发生的两条移动各按 N=1 计（第二次交牌不会并进第一批）。
 * 缺省 / 非法 N 按 1 计（= U3 的单张停留 1s，现行回归不破）。
 * 淡出时长不在这里：它固定 `STAGE_FADE_MS`，`animScale` 只缩淡出、不缩停留。
 */
function stageHoldMs(batch) {
  const count = Number(batch);
  return 500 * ((Number.isFinite(count) && count > 0 ? count : 1) + 1);
}

/** 淡出时长（D5 / D9）：停留结束后整体淡出 1s；任何舞台项兜底 30s（丢 pop 时不留幽灵）。 */
const STAGE_FADE_MS = 1000;
const STAGE_MAX_MS = 30000;

/** 动画倍率（D15）：测试里设 `state.animScale = 0`，淡出立即完成；缺省 1。
 *
 * 它只缩**淡出**时长，不缩停留：停留是"看得见多久"，不是动画。
 */
function animScale() {
  return typeof state.animScale === "number" ? state.animScale : 1;
}

/** 当前时刻的唯一读取口（测试用 `renderProcessing(now)` 直接喂时间，不等真实时钟）。 */
function stageNow() {
  return Date.now();
}

/** 舞台项 = 卡面 + 一条道 + 来源 + 决定它活多久的结算帧 / 批量。
 *
 * 字段住在 `item.stage` 里（不是散在卡面上）：判定是**纯函数**
 * :func:`stageLane`，只读 `enteredAt` / `fadeAt`；`batch` 只参与算停留
 * （:func:`stageHoldMs`），在**创建**时按产生它的那条记录写下、之后不重算。
 * ``fadeAt === null`` = 还在等承载帧的 `pop`；兜底由 `enteredAt + 30s` 接住。
 */
function stageItem(card, options = {}) {
  const now = options.enteredAt === undefined ? stageNow() : options.enteredAt;
  const frameId = Number(options.frameId) || 0;
  const lane = options.lane || "processing";
  // 没有产生记录（快照补项 / 询问自带亮牌）时按 N=1：与 U3 的单张停留一致。
  const batch = options.batch === undefined
    ? 1
    : Math.max(1, Math.floor(Number(options.batch) || 1));
  let fadeAt = options.fadeAt;
  if (fadeAt === undefined) {
    // 处理中：离开处理区 / 承载帧 pop 才起算；展示与弃牌：无帧从入台起停 0.5(N+1)，
    // 有帧等 pop（D9：pop 时刻 + 0.5(N+1)）。
    fadeAt = lane === "processing" || frameId > 0 ? null : now + stageHoldMs(batch);
  }
  return {
    ...card,
    source: options.source !== undefined ? options.source : null,
    targets: options.targets !== undefined ? options.targets : null,
    currentTarget: options.currentTarget !== undefined ? options.currentTarget : null,
    stage: {
      lane,
      frameId,
      batch,
      enteredAt: now,
      fadeAt,
      fromZone: options.fromZone || null,
    },
  };
}

/** 记录里的承载帧号；缺省 / 非正数 = 无帧（frame_id = 0）。
 *
 * 合成载荷 / 旧录像可能没有这个键：按"无帧"处理，落到 1s + 1s 的固定口径。
 */
function stageFrameOf(record) {
  const frameId = Number(record && record.frame_id);
  return Number.isFinite(frameId) && frameId > 0 ? frameId : 0;
}

/** 结算帧的 kind（D6）：`frame_kind` 只随 `FrameRecord(push)` 下发，是服务端已下发的
 *  事实（不是前端写的技能规则）。按 `frame_id` 记住它，供"处理区 → 隐藏区"那次移动
 *  判断承载帧是不是 `SKILL`。
 *
 * 记在**舞台项列表自己身上**（WeakMap 的键 = 列表）：牌桌与回放页各持一份列表、各读
 * 自己那本记录流；回放页拖进度条会重放同一本流，不能用模块级全局表把两本流的同号帧
 * 混成一张（帧号每局都从 1 起）。
 */
const stageFrameKinds = new WeakMap();

/** 取（没有就建）这份舞台项列表的 `frame_id → frame_kind` 表。 */
function stageFrameKindMap(cards) {
  let kinds = stageFrameKinds.get(cards);
  if (!kinds) {
    kinds = new Map();
    stageFrameKinds.set(cards, kinds);
  }
  return kinds;
}

/** 这份舞台项列表见过的 `frame_id` 的 kind；没见过（旧录像 / 合成载荷缺 push）返回空串。 */
function stageFrameKindOf(cards, frameId) {
  return stageFrameKindMap(cards).get(String(frameId)) || "";
}

/** 舞台项的**入台来源**（D2 / D10）：`card_id → from_zone`，同样记在**舞台项列表自己身上**
 *  （WeakMap 的键 = 列表，形状与 :data:`stageFrameKinds` 一致；牌桌与回放页各持一份）。
 *
 *  为什么需要它：:func:`mergeEffectCards` 会把新快照的处理区牌并进舞台，那种"从快照补
 *  出来"的项**没有产生它的那条 `card_move`**，`stage.fromZone` 会丢 ⇒ 底行（`座位·武将·区域`）
 *  空着（真机验收里的【火攻】就是这样）。记录流里见过的来源留在这份列表上，跨 `commit`
 *  带着走；快照项创建时再用它补回来。
 */
const stageFromZones = new WeakMap();

/** 取（没有就建）这份舞台项列表的 `card_id → from_zone` 表。 */
function stageFromZoneMap(cards) {
  let zones = stageFromZones.get(cards);
  if (!zones) {
    zones = new Map();
    stageFromZones.set(cards, zones);
  }
  return zones;
}

/** 记下一次入台的来源（D2 的"首次入台"= 这条项这次亮相的来源；重落位时覆盖旧值）。 */
function stageRememberFromZone(cards, cardId, fromZone) {
  if (!fromZone) return;
  stageFromZoneMap(cards).set(String(cardId), fromZone);
}

/** 这张牌在这份列表里见过的入台来源；没见过（刷新后第一次从快照补出来的牌）返回 `null`。 */
function stageFromZoneOf(cards, cardId) {
  return stageFromZoneMap(cards).get(String(cardId)) || null;
}

/** 舞台项开始淡出的时刻（D5 / D9）：有 `fadeAt` 用它，否则兜底 = 入台 + 30s。
 *
 *  判定（:func:`stageLane`）与计时器（:func:`nextStageDeadline`）共用这一处算式：
 *  两边各写一份，兜底口径一旦漂移，就会出现"判定说还在、计时器说该走了"。
 *  30s 兜底**只接丢 pop**（`fadeAt === null`）：已经算出的停留即使超过 30s（极大的 N）
 *  也照 D9 的 `0.5(N+1)` 走，不被这个兜底截断——它不是停留上限。
 */
function stageFadeAt(stage) {
  const enteredAt = Number(stage.enteredAt) || 0;
  return stage.fadeAt === null || stage.fadeAt === undefined
    ? enteredAt + STAGE_MAX_MS
    : Number(stage.fadeAt);
}

/** 寿命推进（**纯函数**，D5 / D15）：`item + now → visible | fading | gone`。
 *
 * 判定不看计时器，也不改任何状态；`setTimeout` 只在 hold / fade 结束时触发重绘
 * （测试直接喂 `now`，或把 `animScale` 置 0）。
 */
function stageLane(item, now) {
  const stage = item && item.stage;
  if (!stage) return "gone";
  const fadeAt = stageFadeAt(stage);
  const fadeMs = STAGE_FADE_MS * animScale();
  if (now >= fadeAt + fadeMs) return "gone";
  if (now >= fadeAt) return "fading";
  return "visible";
}

/** 这条「进处理区」是不是**装备牌自己的使用段**（shan-shenzhaoyun 票 06 / spec D9）。
 *
 * "同一判据"：直接问飞行层那张裁定表（`anim.js:animRuleForRecord`），不在这里另抄一份
 * 牌面判据——命中 = 规则表第一条 `{ reason: "USE", to: "processing", equipment: true,
 * kind: null }` 的**专用抑制**（载荷牌面是装备：`CardRef.slot` 非空，且不是转化来源组）。
 * 装备牌的使用段因此**不建舞台项**：它不经过处理区的展示（引擎的 `USE → processing`
 * `card_move` 照常存在，物理路线与记录流都不改）。
 *
 * `products` 是这份牌组的产物映射（`applyEffectDelta` 的参数；回放页传 `null`）：
 * 有产物 ⇒ 那是"装备牌当虚拟牌的来源"，不是使用装备牌，舞台项照旧。
 */
function stageSuppressedUse(record, products = state.processingProducts) {
  if (!record || record.kind !== "delta" || record.delta_type !== "card_move") return false;
  if (!record.to_zone || String(record.to_zone.zone) !== "processing") return false;
  if (typeof animRuleForRecord !== "function") return false;
  const rule = animRuleForRecord(record, products);
  return Boolean(rule && rule.kind === null && rule.equipment === true);
}

/** 承载帧 `pop` 到了（D9）：挂在这帧上的舞台项从 pop 起停 `0.5(N+1)` 秒，到点再 1s 淡出
 *  （已排定的保持原锚点）。停留按各舞台项**自己的 batch** 算：同一帧里来自不同记录的项
 *  可以停不一样久；同一条记录的 N 张同刻入台 ⇒ 同刻 pop ⇒ 同刻开始淡出。
 *
 *  两个入口共用（`applyEffectDelta` / `applyRevealDelta` 的 pop 分支）：两处各写一份
 *  停留公式迟早会漂移。
 */
function stageStartFade(items, frameId, now) {
  for (const item of items || []) {
    const stage = item && item.stage;
    if (!stage) continue;
    if (String(stage.frameId) !== String(frameId)) continue;
    if (stage.fadeAt === null || stage.fadeAt === undefined) {
      stage.fadeAt = now + stageHoldMs(stage.batch);
    }
  }
}

/** 把一条舞台项改挂到**弃牌组**（D2 / D5）：换组不重新落位，寿命改挂这次结算帧；
 *  无帧（弃牌阶段的弃置）从**入台时刻**起算 1s 停留。
 *
 *  两个入口共用：处理区 → 弃牌堆的换组，以及同一张牌已在台上又收到弃牌移动。
 *  两处写的是同一份状态，各写一份迟早会漂移（比如一处忘了无帧分支）。
 */
function stageAttachDiscard(item, frameId) {
  item.stage.lane = "discard";
  item.stage.frameId = frameId;
  // D9：batch 在创建时由产生该舞台项的那条记录写下；换组不重算（沿用首次入台的那一批）。
  item.stage.fadeAt = frameId > 0
    ? null
    : item.stage.enteredAt + stageHoldMs(item.stage.batch);
}

/** 舞台项的入台顺序（D3：三组按入台顺序排在**一个**换行流里，不按组分行）。 */
function stageCardItems(effectCards, revealCards, now) {
  const out = [];
  const seen = new Set();
  for (const item of (effectCards || []).concat(revealCards || [])) {
    if (!item || !item.stage) continue;
    const key = String(item.card_id);
    if (seen.has(key)) continue;  // 同一 card_id 同时只出现在一组里（D2）
    if (stageLane(item, now) === "gone") continue;
    seen.add(key);
    out.push(item);
  }
  out.sort((left, right) => Number(left.stage.enteredAt) - Number(right.stage.enteredAt));
  return out;
}

/** 下一次需要重绘的时刻（hold 结束 / 淡出结束 / 兜底 30s）；没有就 `null`。 */
function nextStageDeadline(items, now) {
  let next = null;
  const fadeMs = STAGE_FADE_MS * animScale();
  for (const item of items || []) {
    const stage = item && item.stage;
    if (!stage) continue;
    const fadeAt = stageFadeAt(stage);
    for (const at of [fadeAt, fadeAt + fadeMs]) {
      if (at > now && (next === null || at < next)) next = at;
    }
  }
  return next;
}

/** 舞台三组的说明文本（`#t-context` 与回放页 `#r-effect` 共用，最多 2 行由 CSS 裁）。
 *
 * stage-caption 票 03（用户 2026-11-26 裁定 Q6 B）：**只写张数**——"谁、用什么、对谁、
 * 做了什么"整个让给牌面上的题名。今天这一行还会写牌名与「（2号位 对 3号位 使用）」，
 * 与题名说同一件事却是**另一套人名口径**（座位号 vs 真名），两处迟早对不上。
 */
function describeStageGroups(effectCards, revealCards, now) {
  const items = stageCardItems(effectCards, revealCards, now);
  const processing = items.filter(
    (item) => item.stage.lane === "processing" && stageLane(item, now) === "visible",
  );
  const showcase = items.filter((item) => item.stage.lane === "showcase");
  const discard = items.filter((item) => item.stage.lane === "discard");
  return [
    processing.length ? `处理中 ${processing.length} 张` : "",
    showcase.length ? `展示 ${showcase.length} 张` : "",
    discard.length ? `弃牌 ${discard.length} 张` : "",
  ]
    .filter(Boolean)
    .join(" / ");
}

/** 这份视图是不是**换会话**（开新局 / 从录像回到牌桌 / 首屏）。
 *
 * 询问序号 / 自动提交去重键 / 舞台项都只在**同一会话**里有效；缺 `session_id` 的合成
 * 载荷按同一会话处理（测试夹具 / 旧录像），不在每次刷新都清屏。
 */
function viewStartsNewSession(body) {
  if (!state.view) return true;
  if (!body || !body.session_id || !state.view.session_id) return false;
  return body.session_id !== state.view.session_id;
}

/** 新局开局的**回放底稿**：服务端下发的 `setup`（发牌前那一帧）。
 *
 * 建局响应止于"游戏开始时"（`GAME_START` 派发完、第一回合之前），带一份 `setup` 快照
 * ——座位 / 武将 / 技能 / 满体力 / 护甲 / 标记 / 手牌上限 / 武将块标签，手牌 0、各区空、
 * 无阶段无回合无询问。这份底稿是**服务端**从 `build_initial` 之后的引擎状态导出的
 * （`projection.py:setup_snapshot`），前端**只显示**：不再像旧实现那样从 post-init 快照
 * 倒推（`hp = hp_max ?? hp`、`hp_max` / `armor` / `markers` 原样继承、再扫
 * `hp_max_change.before` 反推开局上限）——那是"界面从记录猜规则"，也正是"init 没走完
 * AI 已经在操作"的观感来源（spec §1 #1）。
 *
 * 之后的一切仍逐条由记录派生（`identity_deal` / `deck_shuffle` / `card_move` /
 * `hp_change` / `hp_max_change` …，见 :func:`applyLiveDelta`），故"有没有上一局"不影响
 * 这一批的底稿与节奏。
 *
 * 没有 `setup` 的载荷（旧录像 / 合成视图 / 老服务端）**不猜**发牌前长什么样：直接以权威
 * 快照起播（少一段开局动画，多一个控制台提示）。
 */
function openingLiveView(body) {
  const setup = body && body.setup;
  if (!setup) {
    const fallback = cloneLiveView(body);
    fallback.pending = null;
    if (typeof console !== "undefined" && console.warn) {
      console.warn("[opening] 载荷没有 setup 底稿：开局批从权威快照起播（不发牌前动画）");
    }
    return fallback;
  }
  // `cloneLiveView` 深拷贝牌桌会改写的容器 ⇒ 回放不碰 `body.setup`（它是权威载荷的一部分）。
  const view = cloneLiveView({ ...body, snapshot: setup });
  view.pending = null;
  return view;
}

/* ------------------------------------------------ 回放期逐事件全表更新（U3-05 / D11） */

/** 技能状态的三条 delta（M6 票 04 的 `skill_gain` / `skill_lose`；ui-live-refresh 票 03
 * 补上 `skill_suppress`）：这三条都只改"技能清单里的某一格"（有没有 / 是否失效），
 * 前端拼不出来，故一律**批首装终态**（`adoptSkillLists`）。
 *
 * `skill_suppress` 是同一类漏登记：它进了 `REBUILD_ONLY_DELTAS`（要整桌重建），却没进
 * 这张表 ⇒ 整批回放期间按钮区不认识"被封锁"，与 [谦逊] 牌区回手那一类报障同形。
 */
const SKILL_DELTA_TYPES = new Set(["skill_gain", "skill_lose", "skill_suppress"]);

/** 这条可见记录是不是**技能增删**（`:func:`adoptSkillLists` 的触发判据）。 */
function isSkillDeltaRecord(record) {
  return Boolean(record) && record.kind === "delta" && SKILL_DELTA_TYPES.has(record.delta_type);
}

/** 起播前把**技能清单**换成这一批的终态（`body` 里的权威清单）。
 *
 * 为什么技能不走逐事件派生：`skill_gain` / `skill_lose` 只带 `skill_id`，而按钮区要
 * 名字 / 类别 / 徽标 / 可用性、详情要三态——全在快照里，客户端拼不出来第二条真源。
 * 于是回放期若继续按 live view 的旧 `skills` 画，整段回放都在显示**上一份**清单：
 * 韬·刘备【义起】实机报障（2026-11-01）"失去【从讨】之后按钮区还写着【从讨】、
 * 也没有【武圣】【咆哮】"就是这个窗口（详情页同样是旧的——两处都读 live view）。
 *
 * 只覆盖两处**纯清单**字段：按钮区顶层 `skills` 与每座位 `players[].skills`（详情用）。
 * 技能是明置的公开事实，且它们本来就不做逐张动画，故提前装终态不会提前泄露任何牌面；
 * 牌面 / 体力 / 区域仍逐事件走 `applyLiveDelta`。
 *
 * **只换结构，不写动态字段**（skill-detail-ux 票 03 / spec §2.5）：`level` / `awakened` /
 * `limited_used` / `state` 这四格由逐步骤显示事实（`skills.dynamics`）在**它自己那条记录**
 * 上写回——这里若把批末终态整份抄进来，动态字段就会**提前**显示（spec §1 #3 的"另一副
 * 面孔"）。铁律 = 这四格一律留 live view 的原值；没有旧条目的新技能就**不带**这几格，
 * 等事实补。
 */
function adoptSkillLists(liveView, body) {
  if (!liveView || !body) return;
  liveView.skills = adoptSkillEntries(liveView.skills, body.skills || []);
  const fresh = (body.snapshot && body.snapshot.players) || [];
  for (const player of (liveView.snapshot && liveView.snapshot.players) || []) {
    const same = fresh.find((item) => Number(item.seat) === Number(player.seat));
    if (same && Array.isArray(same.skills)) {
      player.skills = adoptSkillEntries(player.skills, same.skills);
    }
  }
}

/** 由**显示事实**（`projection._skill_dynamics_fact`，票 03）独占的条目动态字段。
 *
 * 这一张名单只在 `adoptSkillLists`（批首装终态）里用来**兜住**批末值——`applyDisplayFact`
 * 的 `skills` scope 反过来是通用的（`fields` 里有什么同名键就写什么，不认这张表）。名单与
 * 服务端那一格同口径：这几格不许当成清单结构抄进来。 */
const SKILL_DYNAMIC_FIELDS = ["level", "awakened", "limited_used", "state"];

/** 一条技能清单条目的**配对键**：按钮区条目带 `owner`（跨座位授予的同 id 条目同列），
 * 详情那条不带 ⇒ 用 `-` 占位。事实写回与批首装终态都用它配对。 */
function skillEntryKey(entry) {
  if (!entry || !entry.skill_id) return "";
  const owner = entry.owner === undefined || entry.owner === null ? "-" : Number(entry.owner);
  return `${owner}:${String(entry.skill_id)}`;
}

/** 批首装终态的一份技能清单：换**结构**（id / 名称 / 描述 / 类别 / 可用性…），动态字段留
 * live view 里那一份（没有旧条目就删掉批末值，等显示事实在它那条记录上补）。 */
function adoptSkillEntries(current, fresh) {
  const before = new Map();
  for (const entry of current || []) {
    const key = skillEntryKey(entry);
    if (key) before.set(key, entry);
  }
  return (fresh || []).map((entry) => {
    const next = { ...entry };
    const old = before.get(skillEntryKey(entry));
    for (const name of SKILL_DYNAMIC_FIELDS) {
      if (old && old[name] !== undefined) next[name] = old[name];
      else delete next[name];
    }
    return next;
  });
}

/** **当前等级那把查表键**（skill-detail-ux 票 03）：`levels` / `level_segments` 用同一个
 *  字符串键。当前级在 `levels` 里有非空文案 ⇒ 返回那把键，否则 `null` = 回落默认完整描述
 *  （`skillShownText` 就按这个 `null` 分支走；`levels` 里有的空串 / 非字符串也算没有）。
 *
 *  服务端把**每一份**要显示的文本都发下来了（`levels[level]` = 覆盖层里的逐级文案、
 *  `description` = 默认完整描述），前端只按 `level` **查表**：**零解析 / 零裁切 / 零拼接**
 *  （spec §2.4 / §3）。`level` 变（显示事实写回）⇒ :func:`skillShownText` /
 *  :func:`skillShownSegments` 读到的文本与分段自动跟着换。
 */
function skillLevelKey(skill) {
  if (!skill || typeof skill !== "object") return null;
  const levels = skill.levels;
  if (!levels || typeof levels !== "object") return null;
  const level = skill.level === undefined || skill.level === null ? 1 : Number(skill.level);
  const key = String(level);
  if (!Object.prototype.hasOwnProperty.call(levels, key)) return null;
  const text = levels[key];
  return typeof text === "string" && text ? key : null;
}

/** 当前等级要显示的文本（见 :func:`skillLevelKey`）：查不到本级 ⇒ 默认完整描述。 */
function skillShownText(skill) {
  if (!skill || typeof skill !== "object") return "";
  const key = skillLevelKey(skill);
  if (key !== null) return String(skill.levels[key]);
  const description = skill.description;
  return typeof description === "string" ? description : "";
}

/** 当前等级文本的**术语分段**（与 :func:`skillShownText` 同一把 key；服务端切好的段，
 * 前端零解析）。
 *
 * **当前级有文案 ⇒ 分段只认这一级**：`level_segments[key]` 缺 / 不是数组就返回**空表**
 * （调用方按 :func:`skillShownText` 的整段文本原样印）。不许回落 `description_segments`
 * ——那是**默认完整描述**的分段，配到当前级文案上就等于把两段不同文本拼在一起
 * （服务端总成对下发 `levels` / `level_segments`，这一条只兜合成 / 手改载荷）。
 * 没有当前级文案（`skillLevelKey` ⇒ `null`）才读默认描述的分段。 */
function skillShownSegments(skill) {
  if (!skill || typeof skill !== "object") return [];
  const key = skillLevelKey(skill);
  if (key !== null) {
    const byLevel = skill.level_segments;
    const segments = byLevel && typeof byLevel === "object" ? byLevel[key] : null;
    return Array.isArray(segments) ? segments : [];
  }
  const base = skill.description_segments;
  return Array.isArray(base) ? base : [];
}

/** 一份新的 **live view**：从最近一次提交的视图复制出牌桌会用到的可变容器。
 *
 * 它只属于回放期：每条记录把**可见**变化写进它（见 :func:`applyLiveDelta`），`renderTable`
 * 从它重绘；`commitView` 到时用权威快照整份覆盖。深拷贝的是牌桌会改写的容器
 * （`players` 及其装备 / 判定区 / 武将牌上的牌区、`self_hand`、`discard`、`processing`），
 * 故逐事件派生（含标签增删）**绝不改** `state.view` 的权威快照。
 */
function cloneLiveView(body) {
  const view = { ...body };
  // ui-live-refresh 票 02：顶层 `skills` 与快照里的 `relics` 也会被**显示事实**写
  // （技能外观组件整份替换 / 遗物栏），故它们同样要深一层拷贝——否则回放期写的是
  // `state.view`（权威提交视图）里的那一份，回退 / 重播都会看到被改过的"权威"。
  view.skills = Array.isArray(body.skills)
    ? body.skills.map((entry) => ({ ...entry }))
    : body.skills;
  const snapshot = body && body.snapshot;
  if (!snapshot) return view;
  view.snapshot = {
    ...snapshot,
    players: (snapshot.players || []).map((player) => ({
      ...player,
      equip: (player.equip || []).slice(),
      judge: (player.judge || []).slice(),
      // skill-detail-ux 票 03：`players[].skills[]` 的**条目**也会被显示事实写回
      // （`skills.dynamics` 的 `level` / `awakened` / `limited_used` / `state`）⇒ 条目也要
      // 深一层拷贝，否则 live view 会写脏 `state.view`（权威载荷）里的那一份。
      skills: Array.isArray(player.skills)
        ? player.skills.map((entry) => ({ ...entry }))
        : player.skills,
      hero_zones: (player.hero_zones || []).map((zone) => ({
        ...zone,
        cards: (zone.cards || []).slice(),
      })),
    })),
    self_hand: (snapshot.self_hand || []).slice(),
    discard: (snapshot.discard || []).slice(),
    processing: (snapshot.processing || []).slice(),
    relics: Array.isArray(snapshot.relics) ? snapshot.relics.slice() : snapshot.relics,
  };
  return view;
}

/** `PHASE_<名字>_…` 时机 → 投影里的 `Phase` 枚举值。
 *
 * 阶段值由**阶段体**写进引擎（`_phase_prepare` / `_phase_discard_start` 都先写 `state.phase`
 * 再发时机），故时机名里的那段就是新阶段；`_START` / `_END` / `_IDLE` 后缀不改变阶段。
 */
const PHASE_TIMING_VALUES = {
  PREPARE: "prepare",
  JUDGE: "judge",
  DRAW: "draw",
  PLAY: "play",
  DISCARD: "discard",
  FINISH: "finish",
};

/** 一条移动的张数：牌面可见的 + 被裁成张数的（``card_count``）。
 *
 * 两格**相加**：隐藏移动（``cards=[]`` + ``card_count``）与全公开移动（只有 ``cards``）
 * 都退化成同一个和；交换的**混合**移动（一手牌里混着明置与普通手牌）两格同时带——
 * 可见的照发、扣置的只给张数（ai-view 票 12）。
 *
 * **例外 =【蛊惑】的"声明牌名"载荷**（`cards` 全是 ``concealed`` 的声明牌 + 一个旧的
 * `card_count`）：那些 `cards` 就是这条移动的全部张数，加起来会把同一批牌数成两倍。
 * 判据认载荷形状（`concealed` 标记），不认技能 id。
 */
function liveMoveCount(record) {
  const cards = record.cards || [];
  const visible = cards.length;
  const hidden = Number(record.card_count);
  const declared = visible > 0
    && cards.every((card) => Boolean(card) && card.concealed === true);
  if (declared) return visible;
  return visible + (Number.isFinite(hidden) && hidden > 0 ? hidden : 0);
}

/** 按牌 id 从一份公开牌表里撤掉这些牌；`cards` 为空（隐藏区移动）时原样复制。 */
function liveRemoveCards(list, cards) {
  if (!cards || !cards.length) return (list || []).slice();
  const gone = new Set(cards.map((card) => String(card.card_id)));
  return (list || []).filter((item) => !gone.has(String(item.card_id)));
}

/** 一个**武将牌上的牌区**的区键：`owner:skill_id`（票 10）。
 *
 * 记录里的区引用只有合起来的 `zone_ref.skill_instance`；投影下发的行只有 `skill_id` /
 * `owner` 两半（`projection.py:seat_hero_zones`）——两边是**同一个**派生
 * （`sgs.skills.catalog.hero_card_zone_key`），故这里按同一形状拼出来比对。行里将来若
 * 直接带 `skill_instance`，就用它（唯一真源仍是那个键）。
 */
function liveHeroZoneKey(zone) {
  if (!zone) return "";
  if (zone.skill_instance !== undefined && zone.skill_instance !== null) {
    return String(zone.skill_instance);
  }
  if (zone.skill_id === undefined || zone.skill_id === null) return "";
  if (zone.owner === undefined || zone.owner === null) return "";
  return `${Number(zone.owner)}:${String(zone.skill_id)}`;
}

/** `skill_instance`（`owner:skill_id`）拆回两半；不合形返回 `null`（不猜）。 */
function liveHeroZoneParts(skillInstance) {
  const text = String(skillInstance || "");
  const at = text.indexOf(":");
  if (at <= 0 || at === text.length - 1) return null;
  const owner = Number(text.slice(0, at));
  if (!Number.isFinite(owner)) return null;
  return { owner, skill_id: text.slice(at + 1) };
}

/** 武将牌上牌区的**展示名**：同一份快照里座位技能清单的中文名（票 10）。
 *
 * 放置 / 归还的 `card_move` 只带 `skill_instance`，不带中文名；技能清单是同一份快照里的
 * **公开事实**（`projection.py:seat_skill_display`），故按它翻。翻不到退回技能 id——与投影
 * 的 fail-visible 口径一致（`_skill_display_name(...) or zone.skill_id`），不编名字。
 */
function liveHeroZoneName(players, skillId) {
  const wanted = String(skillId || "");
  if (!wanted) return "";
  for (const player of players || []) {
    for (const skill of player.skills || []) {
      if (skill && skill.skill_id === wanted && skill.name) return String(skill.name);
    }
  }
  return wanted;
}

/** 一条 `card_move` 的**一侧**（`from_zone` / `to_zone` = `hero`）落到 live view（票 10）。
 *
 * 区按 `zone_ref.skill_instance` 认，`ref.seat` = 武将牌的主人（区可跨座位）。牌面只有宿主
 * 拿得到（`visibility.py:hero_zone_ref_visible`）：有牌面就按牌面增删，非宿主只有
 * `card_count` ⇒ 只改张数、不碰 `cards`。
 *
 * **区空了整行删掉**（不是留一行 0 张）：投影只画有牌的区（`projection.py:643`），界面留
 * 一行空框就是报障的"牌已回手、行还在"。反方向，空批移动不建区（引擎同样不建）。
 */
function liveHeroZoneMove(players, ref, cards, count, adding) {
  if (!ref) return;
  const holder = (players || []).find(
    (player) => Number(player.seat) === Number(ref.seat));
  if (!holder) return;
  // 区引用不带 `skill_instance` 就不是武将牌上的牌区（列表非空只在 HERO 区有，见
  // `models.py:_zone_ref_wire`）；不合形（没有 `owner:skill_id`）⇒ 不猜、零动作。
  const key = String(ref.skill_instance || "");
  if (key.indexOf(":") < 0) return;
  const zones = (holder.hero_zones || []).slice();
  const at = zones.findIndex((zone) => liveHeroZoneKey(zone) === key);
  const held = at >= 0 ? zones[at] : null;
  const faces = Array.isArray(cards) ? cards : [];
  let heldCards = held ? (held.cards || []).slice() : [];
  let heldCount = held ? Number(held.count) : 0;
  if (!Number.isFinite(heldCount)) heldCount = heldCards.length;
  if (adding) {
    if (faces.length) {
      heldCards = heldCards.concat(faces);
      heldCount = heldCards.length;
    } else {
      heldCount += count;
    }
    if (heldCount <= 0) return;
    const parts = liveHeroZoneParts(key);
    const row = held || {
      skill_id: parts ? parts.skill_id : key,
      skill_name: liveHeroZoneName(players, parts ? parts.skill_id : key),
      owner: parts ? parts.owner : Number(ref.seat),
      cards: [],
      count: 0,
      // 星甘宁票 02：`hand_equivalent` 是**静态声明事实**（区里的牌可以当手牌使用 / 打出），
      // 空区不进快照 ⇒ 首张牌放上来的那一条记录自带这一格（服务端
      // `projection.py:_decorate_hero_zone_refs` 按 `is_public_hero_zone` 盖的章）。
      // 不抄就是回放期这一批里额外手牌区看不见这张牌（要等 commit 的下一份快照）。
      ...(ref.hand_equivalent === true ? { hand_equivalent: true } : {}),
    };
    const next = { ...row, cards: heldCards, count: heldCount };
    if (at >= 0) zones[at] = next;
    else zones.push(next);
  } else {
    if (!held) return;
    if (faces.length) {
      heldCards = liveRemoveCards(heldCards, faces);
      heldCount = heldCards.length;
    } else {
      heldCount = Math.max(0, heldCount - count);
    }
    if (heldCount <= 0) zones.splice(at, 1);
    else zones[at] = { ...held, cards: heldCards, count: heldCount };
  }
  holder.hero_zones = zones;
}

/** 把展示通道的标签 delta 与**可见记录**按 `seq` 合并，交给同一条逐事件回放。
 *
 * `live_deltas` 是服务端从被记录流裁掉（但牌面已公开）的 `tag_add` / `tag_remove`
 * 派生的网页载荷；它没有对应的 `records` 条目，故这里按 `seq` 插进回放序列，并打
 * `live_only`。`stepPlayback` 只对它们更新 live view，不写事件流 / 舞台 / 技能演出。
 */
function mergeLiveDeltas(records, liveDeltas) {
  const events = (liveDeltas || [])
    .filter((event) => event && Number.isFinite(Number(event.seq)))
    .slice()
    .sort((left, right) => Number(left.seq) - Number(right.seq));
  if (!events.length) return records || [];
  const out = [];
  let next = 0;
  for (const record of records || []) {
    const seq = Number(record && record.seq);
    while (next < events.length && Number.isFinite(seq)
      && Number(events[next].seq) <= seq) {
      out.push({ ...events[next], kind: "delta", live_only: true });
      next += 1;
    }
    out.push(record);
  }
  while (next < events.length) {
    out.push({ ...events[next], kind: "delta", live_only: true });
    next += 1;
  }
  return out;
}

/** live view 里所有可能带牌面的列表（手牌 / 弃牌堆 / 处理区 / 装备 / 判定 / 武将牌区）。 */
function liveCardLists(view) {
  const snapshot = view && view.snapshot;
  if (!snapshot) return [];
  const lists = [snapshot.self_hand, snapshot.discard, snapshot.processing];
  for (const player of snapshot.players || []) {
    lists.push(player.equip, player.judge);
    for (const zone of player.hero_zones || []) lists.push(zone.cards);
  }
  return lists.filter((list) => Array.isArray(list));
}

/** 在一张**已经下发牌面**的牌上就地加 / 撤一个标签（live view 用，替换卡片对象）。
 *
 * 标签值由服务端 `live_deltas.tag` 给出（`skill_id` + 派生好的 `label`）；前端不按
 * 技能 id 查中文名。找不到这张牌（隐藏 / 还没进表）= 零动作，不猜它属于谁。
 */
function liveUpdateCardTags(view, cardId, tag, adding) {
  if (!tag || !tag.skill_id) return;
  const wanted = String(cardId);
  const skillId = String(tag.skill_id);
  for (const list of liveCardLists(view)) {
    for (let index = 0; index < list.length; index += 1) {
      const card = list[index];
      if (!card || String(card.card_id) !== wanted) continue;
      let tags = Array.isArray(card.tags) ? card.tags.slice() : [];
      if (adding) {
        const at = tags.findIndex(
          (item) => item && String(item.skill_id) === skillId);
        if (at >= 0) tags[at] = tag;
        else tags.push(tag);
      } else {
        tags = tags.filter(
          (item) => !item || String(item.skill_id) !== skillId);
      }
      const next = { ...card };
      if (tags.length) next.tags = tags;
      else delete next.tags;
      list[index] = next;
    }
  }
}

/* ------------------------------------------------ 显示事实（ui-live-refresh 票 02/修复 2） */

/** 服务端的 `display_facts` → 规范化的事实行（缺 `seq` / 缺 `key` 的丢掉：fail-closed）。
 *
 * **事实不占回放步**（修复 2）：它们**挂到记录上**（`attachDisplayFacts`），在**那条记录之后**
 * 应用、同一次 `renderTable` 里生效。此前每个事实自己是一条 `live_only` 记录 ⇒ 一个事实
 * 白白多花一个回放步长（≈100 ms，一批几十条事实就是几秒的"操作变慢"），并且在同一条记录
 * 前后各重建一次整桌（先刷新标签、再刷同心跳，看起来就是"闪一下"）。
 */
function displayFactRecords(body) {
  const facts = body && Array.isArray(body.display_facts) ? body.display_facts : [];
  const out = [];
  for (const fact of facts) {
    if (!fact || typeof fact.key !== "string" || !fact.key) continue;
    if (!Number.isFinite(Number(fact.seq))) continue;
    out.push({
      seq: Number(fact.seq),
      scope: String(fact.scope || ""),
      seat: fact.seat === undefined || fact.seat === null ? null : Number(fact.seat),
      key: fact.key,
      value: fact.value,
    });
  }
  out.sort((left, right) => left.seq - right.seq);
  return out;
}

/** 把事实**挂到"最后一条 seq ≤ 事实 seq"的记录上**（事实采样于那一步之后，故应用在那条之后）。
 *
 * 服务端在每步结束采样，事实的 `seq` = 那一步记录流的末条；因此"事实属于这条记录之后"。
 * 找不到更早的记录（事实早于这一批）就挂到第一条上——位置只会偏差一条，不会丢。
 * 记录上没有对应事实的批次（绝大多数）一个字节都不变：`displayFacts` 是按需加的。
 */
function attachDisplayFacts(records, facts) {
  if (!Array.isArray(records) || !records.length || !facts.length) return;
  let index = 0;
  for (const fact of facts) {
    while (index + 1 < records.length && Number(records[index + 1].seq) <= fact.seq) {
      index += 1;
    }
    if (!records[index]) continue;
    // 浅拷贝再挂：`incoming` 里的对象就是响应体 `body.records` 的那几个（`mergeLiveDeltas`
    // 原样返回），挂上去等于把展示事实写进 `state.view.records`（权威载荷）。拷贝一份，
    // 让事实只活在回放流里。
    if (!records[index].displayFacts) {
      records[index] = { ...records[index], displayFacts: [] };
    }
    records[index].displayFacts.push(fact);
  }
}

/** 一条显示事实 → 视图里那一格（**通用**写入口：没有任何逐字段分支）。
 *
 * 落点由服务端声明的 `scope` 决定（闭集，与 `projection.PAYLOAD_KEYS` 的 level 同名）：
 *   - `player` → `snapshot.players[seat][key]`；
 *   - `snapshot` → `snapshot[key]`；
 *   - `view` → 视图顶层 `[key]`；
 *   - `skill` → **技能外观组件**：`value` 是 `{skill_id: 外观载荷}`，整份替换——表里没有的
 *     技能把 `appearance` 删掉（技能失去 / 化身库空了都是这个形状）；
 *   - `skills` → **技能条目的动态字段**（skill-detail-ux 票 03）：`value` 是
 *     `[{seat, skill_id, fields: {…}}]`（所有座位）。按 `seat` + `skill_id` 找到两处清单里的
 *     **既有条目**（按钮区 `view.skills[]` 按 `owner` 认座位、每座位详情
 *     `snapshot.players[].skills[]` 按座位选那份），再把 `fields` 里的**每个**同名键写进去
 *     ——`level` / `awakened` / `limited_used` / `state` 一个也不在这里点名，也不推导。
 * 未登记 scope / 找不到座位 = 零动作（fail-closed，不猜落点）。
 */
function applyDisplayFact(fact, view = state.liveView) {
  if (!fact || !view || !view.snapshot) return false;
  const key = typeof fact.key === "string" ? fact.key : "";
  if (!key) return false;
  if (fact.scope === "player") {
    const players = view.snapshot.players || [];
    const player = players.find((item) => Number(item.seat) === Number(fact.seat));
    if (!player) return false;
    if (sameFactValue(player[key], fact.value)) return false;
    player[key] = fact.value;
    return true;
  }
  if (fact.scope === "snapshot") {
    if (sameFactValue(view.snapshot[key], fact.value)) return false;
    view.snapshot[key] = fact.value;
    return true;
  }
  if (fact.scope === "view") {
    if (sameFactValue(view[key], fact.value)) return false;
    view[key] = fact.value;
    return true;
  }
  if (fact.scope === "skill") {
    const wanted = fact.value && typeof fact.value === "object" ? fact.value : {};
    let changed = false;
    for (const entry of view.skills || []) {
      if (!entry || !entry.skill_id) continue;
      if (Object.prototype.hasOwnProperty.call(wanted, entry.skill_id)) {
        if (!sameFactValue(entry.appearance, wanted[entry.skill_id])) {
          entry.appearance = wanted[entry.skill_id];
          changed = true;
        }
      } else if (entry.appearance !== undefined) {
        delete entry.appearance;
        changed = true;
      }
    }
    return changed;
  }
  if (fact.scope === "skills") {
    // 技能条目的动态字段（票 03）：值 = `[{seat, skill_id, fields}]`，写回两处既有条目。
    // **零逐字段分支**：`fields` 里有什么同名键就写什么（新增一格动态字段不必再改这里）；
    // 值没变的那一格不写、不返回 `true`（`sameFactValue` ⇒ 不白重建一次整桌）。
    const rows = Array.isArray(fact.value) ? fact.value : [];
    const players = view.snapshot.players || [];
    let changed = false;
    const write = (entry, fields) => {
      for (const [name, value] of Object.entries(fields)) {
        if (sameFactValue(entry[name], value)) continue;
        entry[name] = value;
        changed = true;
      }
    };
    for (const row of rows) {
      if (!row || !row.skill_id) continue;
      const seat = Number(row.seat);
      const fields = row.fields && typeof row.fields === "object" ? row.fields : {};
      const player = players.find((item) => Number(item.seat) === seat);
      for (const entry of (player && player.skills) || []) {
        if (entry && String(entry.skill_id) === String(row.skill_id)) write(entry, fields);
      }
      for (const entry of view.skills || []) {
        if (!entry || String(entry.skill_id) !== String(row.skill_id)) continue;
        // 按钮区条目带 `owner`（跨座位授予的同 id 条目同列）：按它认座位，别把这一座的
        // 字段写到别人的同 id 条目上。
        if (entry.owner !== undefined && entry.owner !== null && Number(entry.owner) !== seat) {
          continue;
        }
        write(entry, fields);
      }
    }
    return changed;
  }
  return false;
}

/** 显示事实的**同值判据**：值一样就不写、也就不必为它重建一次整桌（返回 `false`）。
 *
 * 走 JSON 文本比较：事实值都是服务端下发的 JSON（无环、无函数），一次 `JSON.stringify`
 * 在几十字节到几 KB 之间，比一次 `renderTable` 便宜两个数量级。
 */
function sameFactValue(current, next) {
  if (current === next) return true;
  try {
    return JSON.stringify(current) === JSON.stringify(next);
  } catch (error) {
    return false;
  }
}

/** 一条记录对 live view 的**可见**贡献（D11）：只写记录里真有的派生事实。
 *
 * 可派生：体力（`hp_change.after`）与体力上限（`hp_max_change.after`；票 10 补，座位卡的
 * 血条分母读它）、护甲（`armor_change.after`，W7 的第二条体力轴）、
 * 手牌数（`card_move` 的牌面 / `card_count`；`hand_swap` 的四个计数——票 04 的原子交换
 * 只给张数、没有牌面）、自己的手牌面、装备与判定区（公开区牌面）、
 * 武将牌上的牌区（`card_move` 的 `hero` 那一侧，按 `skill_instance` 认区、空区删行；票 10）、
 * 牌堆与弃牌数（含 `deck_shuffle` 的重洗）、横置、
 * 酒、亮明身份、阵亡（`DEATH_BEFORE_START` 的 `actor`）、回合 / 阶段（`TURN_*` / `PHASE_*`）。
 *
 * **不可派生的字段一律不猜**：技能可用性、当前询问、武将名与势力留在最近一次提交的视图里，
 * 由下一次 `commitView` 覆盖（D11）。`snapshot.processing` 也不在这里推：
 * 舞台的处理中组由 `applyEffectDelta` 单独派生（转化牌要显示产物，快照里的实体来源牌
 * 不是那个形状），表体渲染不读它。
 *
 * 就地改传入的 view（= `state.liveView`）；回放页与权威快照都不经过这里。
 */
function applyLiveDelta(record, view = state.liveView) {
  if (!record || !view || !view.snapshot) return view;
  const snapshot = view.snapshot;
  const players = snapshot.players || [];
  const playerAt = (seat) => players.find((player) => Number(player.seat) === Number(seat));
  if (record.kind === "delta") {
    if (record.delta_type === "tag_add" || record.delta_type === "tag_remove") {
      const cardId = record.card_id !== undefined && record.card_id !== null
        ? record.card_id
        : (record.card && record.card.card_id);
      const tag = record.tag || (
        record.skill_id
          ? { skill_id: record.skill_id, label: record.label || record.skill_id }
          : null
      );
      if (cardId !== undefined && cardId !== null && tag) {
        liveUpdateCardTags(view, cardId, tag, record.delta_type === "tag_add");
      }
      return view;
    }
    if (record.delta_type === "hp_change") {
      const player = playerAt(record.seat);
      if (player) player.hp = Number(record.after);
      return view;
    }
    if (record.delta_type === "hp_max_change") {
      // 体力上限与当前体力是**两条独立事实**（`state/deltas.py:HpMaxChangeDelta`）：觉醒技
      // 减上限、开局 init 期改上限都落这一条。座位卡的血条分母读它，故必须逐条派生——
      // 不派生时整批回放期间上限停在上一份快照值（spec §1 #1 的"开局就 5/5"是同一条缝；
      // 票 10 只落前端这一半，票 14 的服务端 `setup` 底稿靠它才不必倒推）。
      const player = playerAt(record.seat);
      if (player) player.hp_max = Number(record.after);
      return view;
    }
    if (record.delta_type === "armor_change") {
      // W7 的第二条体力轴：护甲值（绝对值，after 是唯一真源）。座位卡的护甲段读它。
      const player = playerAt(record.seat);
      if (player) player.armor = Number(record.after);
      return view;
    }
    if (record.delta_type === "charge_point") {
      // zhugejin-sp-mou 票 00：蓄力点（绝对值，after 是唯一真源）。座位卡的
      // 「蓄力点：X/Y」读 `player.charge.points`；上限 Y 由 `charge` 显示事实（fact 通道）
      // 另发，这里只改点数，不动上限。
      const player = playerAt(record.seat);
      if (player) {
        const charge = player.charge || {};
        player.charge = { points: Number(record.after) || 0, cap: Number(charge.cap) || 0 };
      }
      return view;
    }
    if (record.delta_type === "chained_change") {
      const player = playerAt(record.seat);
      if (player) player.chained = Boolean(record.chained);
      return view;
    }
    if (record.delta_type === "flipped_change") {
      const player = playerAt(record.seat);
      if (player) player.flipped = Boolean(record.flipped);
      return view;
    }
    if (record.delta_type === "marker_change") {
      // 票 06：标记数量变化（绝对值；0 = 移除）。live view 只改数量 / 增删条目，
      // 来源标签与说明由下一次快照（服务端 seat_display）补齐。
      const player = playerAt(record.seat);
      if (!player) return view;
      const markers = (player.markers || []).slice();
      const at = markers.findIndex(
        (marker) => marker.name === record.name
          && Number(marker.source_seat) === Number(record.source_seat)
          && marker.source_skill_id === record.source_skill_id,
      );
      const count = Number(record.count) || 0;
      if (count <= 0) {
        if (at >= 0) markers.splice(at, 1);
      } else if (at >= 0) {
        markers[at] = { ...markers[at], count };
      } else {
        markers.push({
          name: record.name,
          count,
          source_seat: Number(record.source_seat),
          source_skill_id: record.source_skill_id,
          source_label: `座位 ${Number(record.source_seat) + 1}`,
          description: null,
        });
      }
      player.markers = markers;
      return view;
    }
    if (record.delta_type === "wine_change") {
      const player = playerAt(record.seat);
      if (player) player.wine_active = Boolean(record.active);
      return view;
    }
    if (record.delta_type === "turn_change") {
      // M6 票 11 的回合边界事实（票 19 起界面消费）：额外回合**不推进自然指针**，
      // 故轮次只在这里更新、不按 TURN_START 数（那样同一个座位连开两个回合会误进一轮）。
      // 公开事实（回合座位 + 轮次都在明面上），无需按可见性裁剪。
      snapshot.round = Number(record.round);
      snapshot.turn_extra = Boolean(record.extra);
      return view;
    }
    if (record.delta_type === "hand_swap") {
      // bingshi-shi-lusu 票 04：交换 = **两段各自同时**的一次操作，记录里只有张数与座位
      // （没有牌 id；`swap_out` / `swap_in` 是服务端**只发给参与交换的本人**的展示补充）⇒
      // 手牌数立刻按四个计数改；自己的手牌面先把**换出的那几张**拿走（它们正在飞出去），
      // 换进来的牌由 `revealSwapHand` 在落地那一刻补上（飞行期间是牌背）。
      const a = playerAt(record.a);
      const b = playerAt(record.b);
      const count = (value) => Number(value) || 0;
      if (a) {
        a.hand_count = Math.max(
          0,
          count(a.hand_count) - count(record.a_lost) + count(record.a_gained),
        );
      }
      if (b) {
        b.hand_count = Math.max(
          0,
          count(b.hand_count) - count(record.b_lost) + count(record.b_gained),
        );
      }
      const me = Number(snapshot.seat);
      const mine = me === Number(record.a) || me === Number(record.b);
      const out = record.swap_out;
      if (mine && Array.isArray(out) && Array.isArray(snapshot.self_hand)) {
        const gone = new Set(out.map((card) => Number(card && card.card_id)));
        snapshot.self_hand = snapshot.self_hand
          .filter((card) => !gone.has(Number(card && card.card_id)));
      }
      return view;
    }
    if (record.delta_type === "identity_deal") {
      // 开局发身份（M6 报障 2 的开局回放）：`identity` 为 null = 这名座位对你不可见。
      // 与下面的 `identity_reveal` 同一条写入口（翻译点仍只有 `identityLabel` 一处）。
      const player = playerAt(record.seat);
      if (player) {
        player.identity = record.identity ?? null;
        player.identity_label = identityLabel(record.identity);
      }
      return view;
    }
    if (record.delta_type === "identity_reveal") {
      const player = playerAt(record.seat);
      if (player) {
        player.identity = record.identity;
        // 座位卡优先读服务端 `identity_label`；记录里只有枚举值，故按**同一份**前端映射
        // 补出来（身份徽标的翻译点仍只有 `interaction.js:identityLabel` 一处）。
        player.identity_label = identityLabel(record.identity);
      }
      return view;
    }
    if (record.delta_type === "deck_shuffle") {
      // 重洗 = 弃牌堆并回牌堆。A3 下人类载荷只给数量（`cards` 抹空 + `card_count`），
      // 故张数与 card_move 走**同一个读取口** liveMoveCount，不读牌序。
      const from = record.from_zone || {};
      const to = record.to_zone || {};
      if (from.zone === "discard") {
        snapshot.discard = [];
        if (to.zone === "deck") {
          snapshot.deck_count = Number(snapshot.deck_count) + liveMoveCount(record);
        }
      } else if (!from.zone && to.zone === "deck") {
        // **整副牌堆洗牌**（`from_zone = null`）：开局初次洗牌，或技能发起的系统洗牌
        // （先清空弃牌堆、并入牌堆，再把整副牌堆洗混）。牌堆张数由这一条整副洗后牌序给出；
        // 开局底稿的 `deck_count` 是 0（发牌前），系统洗牌前弃牌堆里的牌也全部并入牌堆。
        snapshot.discard = [];
        snapshot.deck_count = liveMoveCount(record);
      }
      return view;
    }
    if (record.delta_type !== "card_move") return view;
    const cards = record.cards || [];
    const from = record.from_zone || {};
    const to = record.to_zone || {};
    const count = liveMoveCount(record);
    // 牌堆只给数量。
    if (from.zone === "deck") snapshot.deck_count = Number(snapshot.deck_count) - count;
    if (to.zone === "deck") snapshot.deck_count = Number(snapshot.deck_count) + count;
    // 弃牌堆是公开区：按牌面增减。
    if (from.zone === "discard") snapshot.discard = liveRemoveCards(snapshot.discard, cards);
    if (to.zone === "discard") snapshot.discard = (snapshot.discard || []).concat(cards);
    // 手牌数：来源座位先扣、目标座位再加（隐藏区移动只有张数）。
    if (from.zone === "hand") {
      const player = playerAt(from.seat);
      if (player) player.hand_count = Math.max(0, Number(player.hand_count) - count);
    }
    if (to.zone === "hand") {
      const player = playerAt(to.seat);
      if (player) player.hand_count = Number(player.hand_count) + count;
    }
    // 自己的手牌面：服务端按同一可见性口径保证「查看者自己经手的移动牌面可见」。
    if (from.zone === "hand" && Number(from.seat) === Number(snapshot.seat) && cards.length) {
      snapshot.self_hand = liveRemoveCards(snapshot.self_hand, cards);
    }
    if (to.zone === "hand" && Number(to.seat) === Number(snapshot.seat) && cards.length) {
      snapshot.self_hand = (snapshot.self_hand || []).concat(cards);
    }
    // 装备 / 判定区：公开区牌面。装备区按槽位落位，列表序不派生（渲染读 `slot`）；
    // 判定区是 `extend` 置入序，追加即权威顺序。
    if (from.zone === "equip" || from.zone === "judge") {
      const player = playerAt(from.seat);
      if (player) player[from.zone] = liveRemoveCards(player[from.zone], cards);
    }
    if (to.zone === "equip" || to.zone === "judge") {
      const player = playerAt(to.seat);
      if (player) player[to.zone] = (player[to.zone] || []).concat(cards);
    }
    // 武将牌上的牌区（票 10 / spec §1 #11）：区键 = 记录里的 `zone_ref.skill_instance`，
    // 宿主 = `ref.seat`。**空区整行删掉**（投影只画有牌的区，`projection.py:643`）——
    // 这一条就是"【谦逊】的牌回手了、武将牌上的那一行还在"的修法：以前 `card_move` 的
    // 分支只派生 deck / discard / hand / equip / judge，而 `cloneLiveView` 又深拷贝
    // `hero_zones` ⇒ 整批回放期间那个区停在上一份快照值，只能等 `commitView` 整桌重建。
    // 手牌数 / 手牌面的两半由上面的 `to.zone === "hand"` 分支管，这里不重复加。
    if (from.zone === "hero") liveHeroZoneMove(players, from, cards, count, false);
    if (to.zone === "hero") liveHeroZoneMove(players, to, cards, count, true);
    return view;
  }
  if (record.kind !== "timing") return view;
  const timing = String(record.timing || "");
  if (timing === "DEATH_BEFORE_START") {
    const player = playerAt(record.actor);
    if (player) player.alive = false;
    return view;
  }
  if (timing === "TURN_BEFORE_START" || timing === "TURN_START") {
    // 回合轮转本身**没有记录**（`_step_turn` 末尾直接改 `state.turn_seat`）：这两条时机的
    // `actor` 就是权威回合座位（前者紧跟在轮转之后、后者属于当前回合）。
    if (record.actor !== null && record.actor !== undefined) {
      snapshot.turn_seat = Number(record.actor);
    }
    return view;
  }
  if (timing.startsWith("PHASE_")) {
    const phase = PHASE_TIMING_VALUES[timing.split("_")[1]];
    if (phase) snapshot.phase = phase;
  }
  return view;
}

/** 交换手牌落地：把换进来的牌补进自己的手牌面（bingshi-shi-lusu 票 04 的"翻开"）。
 *
 * 只在**同一条 live view** 上生效：飞行期间可能已经提交 / 换了批，那时的权威快照里手牌
 * 已经是对的（这条回调晚到就什么都不做）。补进去的牌用服务端只发给本人的 `swap_in`
 * 牌面——第三人拿不到它，也就不会有这个回调（全程牌背）。
 *
 * **追加**而不是覆盖：飞行这几百毫秒里，同一批的后续记录可能又给本人添了牌（连营摸牌
 * 一类），覆盖会把它们吞掉；重复的 `card_id` 不再加第二遍。
 */
function revealSwapHand(view, cards) {
  if (!view || !view.snapshot || !Array.isArray(cards)) return;
  if (state.liveView !== view) return;
  const hand = Array.isArray(view.snapshot.self_hand) ? view.snapshot.self_hand.slice() : [];
  const known = new Set(hand.map((card) => Number(card && card.card_id)));
  for (const card of cards) {
    if (known.has(Number(card && card.card_id))) continue;
    hand.push(card);
  }
  view.snapshot.self_hand = hand;
  renderTable();
}

/** 换到一份**新会话**的首屏视图：重置本地态 → 回放／提交 → 切到牌桌（M7 票 23）。
 *
 * 两个入口共用这一条路：开局页建局成功（`lobby.js:startGame`）与剧本战斗节点进牌桌
 * （`script-loadout.js:scriptBattleEnter`）。会话 id / 游标 / 日志先换掉，上一局还在播的
 * 事件先收尾——否则旧记录会漏进新一局的轮次计数与事件流。
 */
function startSessionView(body) {
  // 票 05（R14③）：换局先中止在飞的旧请求；旧会话的回包不许落到新牌桌上（守卫在 `poll` 里
  // 再兜一层——abort 是"别让它回来"，守卫是"回来了也不认"）。
  abortInFlightView();
  // 票 05（R14④）：离开牌桌的时长属于**上一局**；新局的询问从它自己的面板起算。
  tableLeftAt = null;
  resumePauseMs = 0;
  state.sessionId = body.session_id;
  state.cursor = -1;
  state.logSeq = 0;
  if (state.playback) flushPlayback();
  state.logRecords = [];
  state.narrative = [];
  state.narrativeShown = 0;
  state.lastQuerySeat = null;
  $("t-log").innerHTML = "";
  applyView(body);
  show("table");
  return body;
}

/** 收到一份新视图：**有事件就先回放**，播完再提交快照与询问（报障 3 的严格顺序）。
 *
 * 回放期间 ``state.view`` 仍是**上一条**视图、提交按钮是灰的——用户看到的是事件一条条
 * 发生，而不是"画面直接跳到结算完"。没有事件（纯刷新）就直接提交。
 */
function applyView(body) {
  if (state.playback) flushPlayback();
  // ai-qeval 票 08：只读观战的视图载荷多一格 `watch`（普通会话没有这一格 ⇒ null）。
  // 回放期间也先记下来：`syncWatchBar` 按它把「继续」收起（那一拍面板上还是上一问）。
  state.watch = body.watch || null;
  // U1-05：叙事条目随视图增量下发（服务端已按查看者过滤）。先收进本地序列，
  // 再按记录回放的进度逐条铺——不在前端补事实 / 判断隐藏信息。
  for (const entry of body.narrative || []) state.narrative.push(entry);
  // 票 01：叙事序列也只留最近 `LOG_ITEM_LIMIT` 条（`narrativeShown` 跟着前移，
  // 与 `#t-log` 的 DOM 窗口是同一个上限）。
  trimStreamState();
  // `live_deltas` = 被人类记录流裁掉、但牌面已公开的标签增删（网页展示通道）。
  // 与可见记录按 seq 合并后走同一条逐事件回放；它们不写事件流 / 舞台。
  const incoming = mergeLiveDeltas(body.records || [], body.live_deltas || []);
  // `display_facts`（ui-live-refresh 票 02 修复 2）= **没有 delta 的派生显示字段**的逐步骤
  // 取值。它们**不占回放步**，而是挂到"它所属的那条记录"上（采样于那一步之后 ⇒ 应用在
  // 那条记录之后），与那条记录共用同一次重绘。
  attachDisplayFacts(incoming, displayFactRecords(body));
  // 显示事实的**投递计数**游标：下一次取增量原样带回，服务端据此只发新事实。
  state.displaySeq = Math.max(0, Number(body.display_seq) || 0);
  const newSession = viewStartsNewSession(body);
  // **开局批** = 换会话 + 带 `header`（无 seq 的那条只在 `after < 0` 的建局响应里下发）。
  // 用它认出"这一批从发牌前开始"，而不是看"这一页之前有没有打过一局"——两条路必须走
  // 同一份初始化、同一个节奏（M6 报障 2）。
  const opening = newSession && incoming.some((record) => record.kind === "header");
  // U3-01 / D5.5：换会话时舞台整块作废——上一局的牌不能在**回放新局记录之前**还留在台上。
  if (newSession) {
    state.effectCards = [];
    state.revealedCards = [];
    // U3-04：上一局还没触发的技能发动事件不属于新局（DOM 侧由 commit 的清屏兜底）。
    state.skillEvents = [];
    // damage-fx 票 05：伤害演出同理——上一局那一剑不能劈在新局的牌桌上（覆盖层与在播演出
    // 由 commitView 换会话时显式调 `clearDamageFx()` 摘掉，票 09 起不再经动效层转手）。
    state.damageEvents = [];
    // chain-death-voices 票 03：上一局还没到点的卡牌事实不属于新局（语音本身由 commitView
    // 换会话时 `SgsCardVoice.stopAll()` 收掉）。
    state.cardEvents = [];
    // skills-voice 票 04：技能语音的**存活台词 / 播放计数 / 局种子**也属于一局。这里比
    // `commitView` 的卡牌语音收声**更早**是有意的：开局批的整段回放发生在 commit 之前
    // （录像一载入就是整批记录），第一条台词要在回放里就按本局种子抽、并且不拖着上一局
    // 的声音。`setSeed` 同时把 `(seat, skill)` 播放计数归零 ⇒ 同一录像重放听感一致。
    if (window.SgsSkillVoice && typeof window.SgsSkillVoice.stopAll === "function") {
      window.SgsSkillVoice.stopAll();
      if (typeof window.SgsSkillVoice.setSeed === "function") {
        window.SgsSkillVoice.setSeed(body.seed);
      }
    }
    // vital-fx 票 01：失去体力事实同理——上一局那条墨不属于新局（消费它的是票 02 的
    // 独立排播层，本票只把事实落进 state）。
    state.lifeLossEvents = [];
    // immune-fx 票 03：免疫事实同理（与 `state.damageEvents` 同块；换会话后旧的一次免疫
    // 不属于新局，`commitView` 另清一次演出层）。
    state.preventedEvents = [];
    // mo-caozhi 票 01 / FW02：私有提示的**去重表**属于一局（新引擎的 `notice_id` 从 1 重新
    // 发号；不重置的话新局最早的几条会被当成"已经放过"静默吞掉），在挂的计时器也一并收掉。
    if (typeof resetNotices === "function") resetNotices();
    // U3-05：live view 是"上一份提交视图的派生副本"，换会话后没有上一份可派生。
    state.liveView = null;
    // 票 05：事件流的「无懈窗口」合并记账按帧号（`window_frame`）索引，帧号跨局会重复
    // ⇒ 换会话时清掉，否则新局第一扇窗口会并进上一局那条已经不该显示的条目里。
    resetWindowLogs($("t-log"));
  }
  // U3-04 / D8.2：技能发动是随视图下发的派生通道；先收进队列，回放走到对应的记录 seq
  // 才演出（飘名 / 白光 / 线），而不是响应一到就全部同时出现。
  for (const event of body.skill_events || []) state.skillEvents.push(event);
  // damage-fx 票 05：伤害事实是**第二条派生通道**（服务端在每次伤害时下发
  // `{seq, source, target, amount, nature}`），与 `skill_events` 同姿态——先收进队列，
  // 回放走到那条记录的 `seq` 才挥剑。默认空表由这里建（`state` 的其余字段在 core.js）。
  if (!Array.isArray(state.damageEvents)) state.damageEvents = [];
  for (const event of body.damage_events || []) state.damageEvents.push(event);
  // chain-death-voices 票 03：卡牌使用 / 打出事实是**第三条派生通道**（服务端在每次使用 /
  // 打出时下发 `{seq, seat, card_type, card_name, gender, virtual}`），与 `damage_events`
  // 同姿态——先收进队列，回放走到那条记录的 `seq` 才出声。
  if (!Array.isArray(state.cardEvents)) state.cardEvents = [];
  for (const event of body.card_events || []) state.cardEvents.push(event);
  // vital-fx 票 01：失去体力事实是**第四条派生通道**（服务端在每次失去体力时下发
  // `{seq, seat, amount}`），与 `damage_events` 同姿态——先收进队列。**本票不排播、不画**：
  // 只把事实落进 `state`，由票 02 的独立排播层按记录 `seq` 消费（伤害演出一个字不动）。
  if (!Array.isArray(state.lifeLossEvents)) state.lifeLossEvents = [];
  for (const event of body.life_loss_events || []) state.lifeLossEvents.push(event);
  // immune-fx 票 03：免疫伤害事实是**第五条派生通道**（服务端在每次伤害被防止 / 被磨到 0 时下发
  // `{seq, source, target}`，票 02 的 `prevented_events`），与 `damage_events` 同姿态——先收进
  // 队列，回放走到那条记录的 `seq` 才演「免疫」。`source` 可为 `null`（判定类无来源），**不猜**。
  // 只喂静态 `.jsonl` 录像的读取方没有这条事实（不重跑引擎）⇒ 空数组、不报错。
  if (!Array.isArray(state.preventedEvents)) state.preventedEvents = [];
  for (const event of body.prevented_events || []) state.preventedEvents.push(event);
  // mo-caozhi 票 01 / FW02：**私有**的「区域中指定牌不足，获取失败」（F1）。它不是记录流的
  // 一部分、不与回放对齐（没有对应的舞台动作），也不排队：服务端已按查看者座位过滤成
  // "只有本人能收到"，这里按 `notice_id` 去重后**立即**显示，2 秒渐淡。不阻塞提交、不进日志。
  if (typeof applyNotices === "function") applyNotices(body.notices || []);
  // U1-07：快照的处理区已经是**产物**（服务端把转化来源组换成了虚拟牌），回放期间也要
  // 按同一份映射把"来源牌进处理区"渲染成产物，否则用户会先看到两张源牌再被快照纠正。
  // bug-batch 票 01 §要做什么 3：映射还要收**同批 action 记录**——转化响应牌的产物在
  // `card_move` 进区时快照里还没有（USE 路径的产物时机在离场之后），只认快照就永远换不过来。
  state.processingProducts = batchProductMap(
    body.snapshot ? body.snapshot.processing : [],
    incoming,
  );
  if (!incoming.length) {
    // 纯刷新没有回放：技能发动的演出按响应立即触发（不等一个不存在的记录步）。
    fireSkillEventsThrough(Infinity);
    fireDamageEventsThrough(Infinity);
    // vital-fx 票 02：失去体力的事实与伤害事件同姿态——纯刷新也要按响应立即消费。
    fireHpLossEventsThrough(Infinity);
    // immune-fx 票 03：免疫事实同理——纯刷新没有回放，按响应立即消费（票 02 的 UI 契约
    // 点名了三个 `Infinity` 冲刷点：这里、`finishPlayback` 的批尾兜底，以及 `stepPlayback`）。
    firePreventedEventsThrough(Infinity);
    commitView(body);
    return;
  }
  const previous = newSession
    ? []
    : (state.view && state.view.snapshot ? state.view.snapshot.processing || [] : []);
  state.effectCards = mergeEffectCards(previous);
  // U3-05（D11）：逐事件派生的 live view 从中途的上一份提交视图起算（深拷贝，绝不改权威
  // 快照）。**开局批**没有"中途底稿"：它的底稿是 :func:`openingLiveView` 倒推出来的发牌前
  // 骨架，故新局的开局批也 `live = true`——表体随记录逐条长出来，而不是等 commit 才出现。
  const live = opening || state.view !== null;
  if (live) state.liveView = opening ? openingLiveView(body) : cloneLiveView(state.view);
  if (live && incoming.some(isSkillDeltaRecord)) adoptSkillLists(state.liveView, body);
  state.playback = {
    body, records: incoming, index: 0, querySeat: state.lastQuerySeat, live, opening,
  };
  // ai-qeval 票 08：只读观战回放这一批时不给点「继续」（回放结束由 `commitView` 重判）。
  if (typeof syncWatchBar === "function") syncWatchBar();
  $("btn-submit").disabled = true;
  $("btn-cancel").disabled = true;
  // 回放期间倒计时与右端动作都收起：`state.view` 还停在上一条询问，继续画会误导。
  resetCountdown();
  resetRightActions();
  // 回放期间**整个询问面让位**（提示文本 / 技能串 / 目标提示 / 选项格 / 询问弹窗）：它们
  // 属于"下方询问界面"的上一问，等这一批播完、新询问提交后再画。只清一两样会让其余几样
  // 挂到下一次 `renderPending` 才消失（M6 实机报障）。描述文本不在这里清——它由
  // `renderProcessing` 按效果区逐事件改写；五谷的持久亮牌也留着，见 `blankAskSurface`。
  blankAskSurface();
  // 开局：先把新局的骨架画上（旧局的武将 / 手牌 / 判定装备一帧都不留在屏上），再按正常
  // 步长逐条演。顶栏的种子 / 座位也属于新局，不等 commit 再换。
  if (opening) {
    $("t-seed").textContent = String(body.seed);
    $("t-seat").textContent = String(body.human_seat);
    renderTable();
    // battle-letter-fx 票 01：「开战」字效钉在**开局批**这一拍（换会话 + 带 header 记录）。
    // 纯演出：**不占记录流**（不登记回放等待）、不吃指针——发牌照常飞在它上面。剧本战斗
    // 从棋盘重进也走这一拍（`scriptBattleEnter` 拉的是 `after=-1` 全量）⇒ 当作重新开场。
    if (typeof letterFxPlay === "function") letterFxPlay("start");
  }
  // 第一条也等满一个基准步长再出现；之后每条记录的间隔由**上一条**的 `delayOf` 算
  // （U4-02 / D7：base + 该条动画时长 × base/100）。
  // 票 07：首步同样过暂停门（与 `stepPlayback` 收尾同一个出口）。用户的口径是"3、4+ 伤害档
  // 动画**演出期间**游戏事件处理暂停"——窗口是整个演出寿命，不是"产生它的那一批记录"：
  // 上一批的演出还挂着近 2s 尾巴时（`finishPlayback` 之后轮询立刻送来新记录）新批照样要等。
  // 2026-12-14 手感批（B）：首步**不再空等一个基准步长**。旧口径是"回包之后再等
  // `eventDelayMs`（缺省 100ms）才出现第一条记录"，这 100ms 里牌子一个都不动、键也不亮，
  // 是"点了半天没反应"的第一段。首步排 0：本帧画完、下一个任务就演第一条。
  // 票 07 的暂停门不变（仍走 `schedulePlaybackStep`，唤醒时照样问"该不该冻住"）。
  schedulePlaybackStep(0);
}

/** U4-02（spec D7 / D8）：一条记录占用的回放步长 = `base + 飞行时长`。
 *
 * **纯函数**：`base` 由调用方给（缺省读当前档位），不读时钟、不改 `state.eventDelayMs`
 * ——原型在播放里改档位是 bug，档位只由按钮 / `anim.ini` 的初始档决定。
 * `dur` 来自 `anim.js:durationOf`（没有动画 / 不飞 / 未登记 = 0），故阶段 / 回合飘字这类
 * 非阻塞记录只吃 `base`（票 02 口径；2026-12-14 手感批起它们只吃 `beat_min_ms`）。
 * `base` 同时是飞行时长的缩放因子（50ms 档 0.5×、300ms 档 3×）。
 * 回放页不接飞行层（D15），仍只用 `state.eventDelayMs`。
 *
 * 2026-12-14 手感批（B+C）改了两处，**结构没变**（仍是一条接一条、顺序不变）：
 * 1. 飞行时长过 `animFlightClampMs` 同一个钳口——与 `animLaunchFlight` 的 WAAPI 时长同源，
 *    否则低档会"动画没播完就轮到下一条"；
 * 2. 没有飞行的记录不再吃满 `base`，只吃 `beat_min_ms`（一帧）。
 */
function delayOf(record, base = state.eventDelayMs) {
  const raw = durationOf(record) * base / 100;
  const flight = typeof animFlightClampMs === "function" ? animFlightClampMs(raw) : raw;
  if (!(flight > 0)) {
    // 2026-12-15 手感批（补）：**会触发整桌重绘**的无飞行记录仍然吃满 `base`。
    // 乱武 / 万箭齐发 这类一批十几条的记录，如果每条只隔 16ms，等于把整桌重建
    // 排成一条没有空隙的流水线：主线程被占满 ⇒ 提交按钮点下去要好几秒才回来，
    // rAF 驱动的演出（幽思境的 canvas）也会被饿死在中途那一帧。
    // 只对**不重绘**的记录（询问 / 应答 / 帧 / 终局）保留那 16ms 的好处。
    const repaints = typeof recordTouchesTableView === "function" && recordTouchesTableView(record);
    return Math.round(repaints ? base : Math.min(base, beatMinMs()));
  }
  return Math.round(base + flight);
}

/** 无飞行记录的垫料上限（`anim.ini` 的 `beat_min_ms`，缺省 16 = 一帧 @60Hz）。
 *
 * 与 `holdRate` 同姿态：**调用时**才解析（`anim.ini` 异步载入），钳在读者侧；
 * 设成很大的值就等于退回旧口径（每条吃满 base）。
 */
function beatMinMs() {
  const raw = typeof animTiming === "function" ? Number(animTiming("beat_min_ms")) : Number.NaN;
  return Number.isFinite(raw) && raw >= 0 ? Math.min(1000, raw) : 16;
}

/* ---------------------------------- 回放暂停（damage-fx-natures 票 07） */

/** 暂停期间的轮询间隔（毫秒）：每唤醒一次重读判据，仍要暂停就再排一次。
 *
 * 与伤害演出的**错开** 120ms 只是同值巧合：一个是"相邻开演隔多久"，一个是"多久回头看
 * 一眼判据"，将来会各自调——别抽成同一个常量。
 */
const PLAYBACK_HOLD_POLL_MS = 120;

/** 正在 `flushPlayback` 里快进（用户 2026-12-04 第四轮："开局发完牌卡住几秒，然后一次性演出很多步"）。
 *
 * **注**：试过在快进时不重绘 / 不飞（`playbackFlushing` 标志）来省掉 N−1 次整桌重建，
 * 但烟测的 7 条**契约**断言（U4-01-n/o/p/q、U-SFX-03a/d、票 07-E1）钉的正是"快进也逐条
 * 走同一个钩子"（飞行器 / 音效 tick / 终局三件套），改动后全红 ⇒ 撤回。
 * 那条"卡住几秒"改从**源头**治：`poll()` 的回包不再在回放期间触发 `applyView`（见那里）。
 */

/** 回放暂停的**登记表**（票 07）：键 = 提供方名，值 = 只读判据 `() => 原因串`。
 *
 * 为什么是登记表、而不是在 `stepPlayback` 里直接问伤害层：3 / 4 档伤害只是**第一个**要冻住
 * 记录流的演出——回复体力 3 档、以后别的重演出同形，各自登记一条即可。`session.js` 因此
 * 不认识任何具体演出：它不认档位号、不认家族、也**不读** `damagePlays`。
 *
 * 判据必须是**只读**的（被唤醒时会被反复调用），且只回答"现在该不该冻住记录流"：
 * 推进、清理、排播那些事归各演出自己。**没有兜底上限**（票 09）：判据一直为真就一直等，
 * 故判据只能看会自然清空的状态。
 */
const playbackHoldProbes = {};

/** 登记一条「现在该暂停回放吗」的只读判据；同名就地替换（先登记者先命中）。 */
function registerPlaybackHold(name, probe) {
  if (!name || typeof probe !== "function") return;
  playbackHoldProbes[name] = probe;
}

/** 现在该不该暂停回放：返回原因串（`"damage:3"` 这种，写进 DOM 读数），没有则 `""`。
 *
 * 每次被问都**重新读**判据——演出可能被版式作废 / 换局提前收掉，也可能又起一条新的。
 * 单条判据抛错按"不暂停"处理：以后新登记一条坏判据时，页面不能跟着永久停下。
 */
function playbackHoldReason() {
  for (const name of Object.keys(playbackHoldProbes)) {
    let reason = "";
    try {
      reason = playbackHoldProbes[name]();
    } catch (error) {
      reason = "";
      if (typeof console !== "undefined" && console.warn) {
        console.warn(`[playback-hold] ${name} 的判据抛错，按不暂停处理：${error}`);
      }
    }
    if (reason) return String(reason);
  }
  return "";
}

/** 把"回放暂停"的读数写进页面根：`data-playback-hold` = 原因串或空（现在为什么冻住）。
 *
 * 与 `?audiotest=1` 的 `<html data-audio>` 同一姿态：实机 / 烟测一眼读，不必开 DevTools
 * 的作用域。**只写读数**，不驱动任何行为（判据才是行为落点）。
 */
function markPlaybackHold(reason) {
  if (typeof document === "undefined" || !document || !document.documentElement) return;
  const root = document.documentElement;
  if (typeof root.setAttribute !== "function") return;
  root.setAttribute("data-playback-hold", reason || "");
}

/** 收掉暂停读数（判据放空 / 冲刷 / 回放收尾）。 */
function resetPlaybackHold() {
  markPlaybackHold("");
}

/** 排下一步回放（票 07）：先等 `base`，**唤醒时**再问一句"该暂停吗"。
 *
 * 为什么问在唤醒而不是排程那一刻：演出随时可能起来（同批错开 120ms 的后续几条）或提前收掉
 * （版式作废 / 换局），排程时算一次就会把一个过期的答案用到几百毫秒之后。
 *
 * `immediate` 路径**不经过这里**（`stepPlayback(true)` 由 `flushPlayback` / 烟测直接连跑）：
 * 暂停只服务"人眼看"的回放，测试与收尾不该被演出拖住。
 */
function schedulePlaybackStep(base) {
  playbackTimer = window.setTimeout(stepPlaybackWhenFree, Math.max(0, Number(base) || 0));
}

/** `schedulePlaybackStep` 的唤醒体：判据为空就继续推进，否则再排一次轮询。
 *
 * **没有上限、也不读墙钟**（用户 2026-11-10 的裁定："把这个上限取消，3 档、4+ 档伤害时动画
 * 暂停，不允许动画期间进行任何事件"）：判据为真就一直每 `PLAYBACK_HOLD_POLL_MS` 重问一次，
 * 直到它自然放空。
 *
 * 安全性靠判据自身：它只读两张**会自然清空**的表——`damagePlays`（到点摘层 / 版式作废 /
 * 换局清场都摘）与 `damageQueue`（入队处有 cap、`clearDamageFx` 清空），没有任何"等够久
 * 就放行"的时钟分支。代价是判据若因 bug 永久为真，事件流会一直停——这是用户明确选的取舍
 * （宁可不放行，也不许动画期间插事件）。
 */
function stepPlaybackWhenFree() {
  playbackTimer = null;
  const reason = playbackHoldReason();
  if (reason) {
    markPlaybackHold(reason);
    schedulePlaybackStep(PLAYBACK_HOLD_POLL_MS);
    return;
  }
  // 演出暂停已放行：先把上一拍的暂停读数收掉，再看展示硬停。
  resetPlaybackHold();
  // 票 07：展示 / 亮出的硬停没到点 ⇒ 既不推进记录、也不解除输入锁（`state.playback` 仍
  // 非空），到点再唤醒。这条分支兜住"演出暂停先放行、硬停还没到"的交错。
  const holdRemaining = playbackHoldRemaining();
  if (holdRemaining > 0) {
    schedulePlaybackStep(holdRemaining);
    return;
  }
  stepPlayback(false);
}

/** 这一条记录会不会改**表体**（座位 / 手牌 / 舞台以外的那一层）——票 01 的快速判据。
 *
 *  背景：回放每步都 `renderTable()` 会把整桌重建一遍（一局 4745 条记录 = 4745 次整桌
 *  重建）。判据只看这条记录**自己**能不能改快照：回放期 `tableViewForRender()` 已经把
 *  `pending` 收成 null，故询问 / 应答 / 结算帧 / 终局 / 大部分时机都改不了表体——它们只
 *  动事件流与舞台（舞台另由 `renderProcessing()` 重画）。
 *
 *  **拿不准的一律 `true`**：宁可多重建一次，也不许少画一帧。判据与 `applyLiveDelta` 的
 *  分支**同源**（那边没有分支的 delta 就改不了快照），新增一条 delta 分支时要同时看这里。
 *  不改 DOM 形状：跳过的只是"重建"，其余入口一个不动。
 */
const NON_TABLE_DELTAS = new Set([
  // 纯展示：亮牌进舞台展示组、拼点进拼点弹窗、牌堆顶展示进同一展示组，都不写快照。
  "card_reveal",
  "deck_reveal",
  "pindian",
  // 票 02 新增的两类：`show`（展示统一形状，进舞台展示组）与 `card_event`（使用 / 打出
  // 的卡牌语音事实，由 `sfx-voices.js` 的派生通道消费）。两者都只做表现，不写快照——
  // 漏登记会被当成"要重建的表体记录"白重建一次（`tests/test_web_static.py` 钉这条划分）。
  "show",
  "card_event",
  // mo-caozhi 票 01：【愁醴】注入的 `cards_created` 只改**牌堆张数**（快照的 `deck_count`
  // 由下一条 `deck_shuffle` / 移动记录重算），牌面与位置都不进 live view ⇒ 不写快照。
  "cards_created",
]);
/** 只在**表体**之外留痕的时机：其余的时机都会改快照（回合 / 阶段 / 阵亡），必须重建。 */
const TABLE_TIMINGS = ["TURN_BEFORE_START", "TURN_START", "DEATH_BEFORE_START"];

function recordTouchesTableView(record) {
  if (!record) return true;
  // 标签增删改的是手牌 / 舞台卡上的标签（`liveUpdateCardTags` 写 live view）⇒ 必须重建。
  if (record.live_only) return true;
  const kind = record.kind;
  // 询问 / 应答 / 结算帧 / 终局都不写快照：它们在回放期只进事件流，舞台走 `applyEffectDelta`。
  if (kind === "query" || kind === "action" || kind === "frame" || kind === "game_end") {
    return false;
  }
  if (kind === "timing") {
    const timing = String(record.timing || "");
    // `PHASE_*` 改顶栏阶段；三条具名时机改回合 / 阵亡（见 `applyLiveDelta`）。
    return timing.startsWith("PHASE_") || TABLE_TIMINGS.includes(timing);
  }
  if (kind === "delta") {
    return !NON_TABLE_DELTAS.has(String(record.delta_type || ""));
  }
  return true; // `header` / 未知 kind：交给整桌重建兜底
}

/**
 * 终局记录到点：**只有本地座位在 `winners` 里**才念「胜利」（spec Q14 / 票 04 §要做什么 6）。
 *
 * - 本地座位 = 牌桌载荷的 `snapshot.seat`（本人）；武将名 = 同一份快照的
 *   `player.hero_name`（与技能语音同一个查表键）。
 * - 读 `tableViewForRender()`：回放期是逐事件派生的 live view；`game_end` 记录本身不改
 *   `hero_name` / 本地座位，所以这一步读到的是本局的终态。
 * - **AI 赢 / 平局都不念**：`winners` 空（平局）或不含本地座位 ⇒ 一声不出。
 * - 缺模块 / 缺武将名 ⇒ 静默（`sfx-skill-voice.js` 自己不抛错）。
 */
function fireVictoryVoice(record) {
  if (!record || record.kind !== "game_end") return null;
  const view = typeof tableViewForRender === "function" ? tableViewForRender() : null;
  const snapshot = (view && view.snapshot) || (state.view && state.view.snapshot) || null;
  if (!snapshot) return null;
  const localSeat = Number(snapshot.seat);
  const winners = Array.isArray(record.winners) ? record.winners.map(Number) : [];
  if (!Number.isFinite(localSeat) || !winners.includes(localSeat)) return null;
  const player = (snapshot.players || []).find(
    (item) => Number(item.seat) === localSeat,
  );
  const hero = player && typeof player.hero_name === "string" ? player.hero_name : "";
  const voice = window.SgsSkillVoice;
  if (!voice || typeof voice.play !== "function" || !hero) return null;
  return voice.play({ seat: localSeat, hero, skill: "胜利" });
}

/** 回放一步：画一条事件（事件流 + 效果区），然后排下一步。
 *
 * ``immediate`` = 测试 / 批量冲刷用：不排计时器，由 :func:`flushPlayback` 直接连跑。
 */
function stepPlayback(immediate) {
  const playback = state.playback;
  if (!playback) return;
  if (playback.index >= playback.records.length) {
    finishPlayback();
    return;
  }
  const record = playback.records[playback.index];
  // 票 07：上一条的展示硬停已到点才轮到这里——到期的队列项先出队（仍没到点的会被下面的
  // `schedulePlaybackStep` 再等一轮，不会提前处理下一条）。
  prunePlaybackHolds();
  const liveOnly = Boolean(record.live_only);
  let flightPlan = null;
  // bug-batch 2026q5 票 09 / R9：纯虚拟牌的一次使用锚在 USE / PLAY 帧 push 记录上，
  // 记录流里没有 `card_move` ⇒ 飞行层按这条**合成记录**起飞（从使用者武将块到处理区，
  // 复用 `anim.js` 的 `USE → processing` 规则与 `flight_use`）。合成记录只喂飞行层：
  // 不写事件流、不写 live view、不进 `logRecords`。
  let virtualUse = null;
  let swapPlan = null;
  if (!liveOnly) {
    if (record.kind === "query") {
      playback.querySeat = record.query.actor;
      state.lastQuerySeat = record.query.actor;
    }
    state.logRecords.push(record);
    // 票 01：本地记录序列只留最近 `LOG_ITEM_LIMIT` 条（与 `#t-log` 同一个上限）。
    trimStreamState();
    // 简易档铺服务端叙事（与记录同 seq 的条目在这一步出现）；完整两档铺记录。
    if (logMode() === "simple") appendNarrativeThrough(record.seq);
    else appendLog(record, playback.querySeat);
    // 同一条记录的两个舞台入口共用**一个** now：`pop` 那一批的 `fadeAt` 是
    // `now + 停留` 算出来的，两个入口各调一次 `Date.now()` 就可能跨毫秒 ⇒ 同一批
    // "同刻淡出"差 1ms（烟测 U3-01t 的 `fadeAt` 相等断言因此偶发红）。
    const stageAt = stageNow();
    state.effectCards = applyEffectDelta(record, state.effectCards, undefined, stageAt);
    state.revealedCards = applyRevealDelta(record, state.revealedCards, stageAt);
    // 拼点弹窗（huo-taishici-xunyu 票 04）：拼点是不使用不打出的对抗事件，结果只有
    // `pindian` delta 承载 ⇒ 弹窗跟这条记录走。只读、全场可见（AI 打 AI 也弹）；停留
    // 3 秒由 `pindian.js` 自己排，不进回放步长。
    applyPindianDelta(record);
    // M6 报障 1：亮牌弹窗跟**源结算帧**走——那个帧 pop 的这条记录一到就收起，不等整批
    // 播完（五谷的取牌步 / 无懈窗口跨多个响应，最后一批能有几十条记录）。
    syncPlaybackDialog(record);
    // U4-01（D1 / D2）飞行层 / U4-04（D10）阶段飘字：两条动效都在**重绘之前**规划。
    // 飞行器起飞前量**源**——这一步还没重绘，舞台卡 / 手牌 / 槽位都还在原处，落点等
    // 重绘之后再量并同步起飞（见本函数末尾）；阶段飘字只放画面：不排计时器、不改步长
    // （`durationOf` 对非牌移动恒为 0，见本函数末尾的 `delayOf`）。
    // D7：把当前档位作为**动画缩放因子**交给飞行层；`delayOf` 的等待在末尾用同一个 base，
    // 两处同源，50ms 档才会"动画与间隔一起缩"。
    virtualUse = pureVirtualUseFlight(record);
    // 交换手牌（bingshi-shi-lusu 票 04）：**一条** `hand_swap` 记录带两条腿（双方同时飞）。
    // 它不是 `card_move`，走自己的计划器；视角规则住在 `animPlanSwap`（旁观全是牌背、
    // 参与方自己那一腿是名牌、换入的牌落地才翻开）。非交换记录在这里返回 `null`。
    swapPlan = animPlanSwap(record, state.eventDelayMs);
    flightPlan = animPlanFlight(virtualUse || record, state.eventDelayMs);
    animPlanPhase(record);
  }
  // U3-05（D11）：每条记录先把**可见**变化写进 live view，再**从它**重绘全表——手牌数 /
  // 自己的手牌面 / 体力 / 装备与判定区 / 牌堆与弃牌数 / 横置 / 酒 / 身份 / 阵亡 /
  // 回合与阶段都随事件走，不再等整批播完提交。标签 delta 只走这一条，不写事件流。
  if (playback.live && state.liveView) {
    applyLiveDelta(record, state.liveView);
    // 显示事实（ui-live-refresh 修复 2）：挂在这条记录上的事实在**同一次重绘**里生效——
    // 不再为每个事实排一个自己的回放步（那会多花一个步长、还多重建一次整桌）。
    // 值没变的事实返回 false（同值判据），不触发重建。
    let factChanged = false;
    for (const fact of record.displayFacts || []) {
      if (applyDisplayFact(fact, state.liveView)) factChanged = true;
    }
    // renderTable 末尾就是舞台重绘（`renderProcessing`），播放期也走同一条口。
    // 票 01：改不了表体的记录（询问 / 应答 / 结算帧 / 大部分时机）只重画舞台，不整桌重建。
    if (factChanged || recordTouchesTableView(record)) renderTable();
    else renderProcessing();
  } else if (!liveOnly) {
    // 开局批次没有上一份提交视图可派生：表体等 commit，舞台照旧逐事件派生。
    renderProcessing();
  }
  // U4-01（D1 / D2）：重绘之后才量**落点**（新槽位 / 新舞台卡这时才在 DOM 里），并同步
  // 起飞——不排计时器、不改 `state.eventDelayMs`；节奏见末尾的 `delayOf(record)`。
  if (flightPlan) animLaunchFlight(flightPlan);
  if (swapPlan) {
    // 落地（飞行到头）之后才把换进来的牌补进手牌区：飞行期间显示牌背，落地翻开。
    // `revealSwapHand` 认的是**同一条 live view**——期间换过批 / 提交过就交给权威快照。
    const revealView = state.liveView;
    swapPlan.onLanded = () => revealSwapHand(revealView, swapPlan.reveal);
    animLaunchSwap(swapPlan);
  }
  if (!liveOnly) {
    // U3-03（D8.1 / D13）：决策点高亮、使用牌目标线、体力闪。回放页不走这条路径（D14）。
    // 放在表体重绘**之后**：描边 / 体力闪要落在新座位节点上（`syncTransientEffects` 兜住
    // 未到寿命的那几个，这里补的是这一条记录新产生的那一个）。
    applyRecordEffects(record, playback.querySeat);
    // vital-fx 票 02：**回复体力**的事实源就是这条记录（`hp_change` 里 `after > before`），
    // 所以在 `applyRecordEffects` 之后（`flashHeroHp` 的 0.4s 闪保留作兜底）紧接着排播：
    // 判据只看记录、不认技能名，与本函数下一段的其它演出钩子同一个姿态。
    fireVitalEventsThrough(record);
    // A1：洛神连续判定——弹窗已开着时，用刚进处理区的判定牌续上同一个窗口。
    // 只读 JUDGE 帧 + `card_move(reason=JUDGE)` 这两条服务端事实，不认技能名；舞台已由
    // `applyEffectDelta` 照常派生（弹窗不往舞台上加卡）。
    const judgedCard = judgmentCardFromRecord(record);
    if (judgedCard) refreshJudgmentReveal(judgedCard);
    // U3-04（D9）：技能发动的演出挂在**产生它的那条记录**的 seq 上。
    fireSkillEventsThrough(record.seq);
    // damage-fx 票 05：伤害演出挂在**同一条 seq 游标**上（这是它唯一的触发点：不在
    // `applyLiveDelta` 里、也不在提交视图时触发）。
    fireDamageEventsThrough(record.seq);
    // vital-fx 票 02：**失去体力**的演出挂在**同一条 seq 游标**上（事件源是票 01 的
    // `state.lifeLossEvents` 缓冲，与 `damage_events` 并列）。**永不冻回放**：这里没有任何
    // 时停登记会因它变真（家族的 `holdsAt` 是 `Infinity`），演出与后续记录并行是口径。
    fireHpLossEventsThrough(record.seq);
    // immune-fx 票 03：免疫演出挂在**同一条 seq 游标**上（事件源是票 02 的
    // `state.preventedEvents`；`source` 可为 `null`，画面不猜来源）。**无时停**：1.12s 的小
    // 演出与后续记录并行；三个 `Infinity` 冲刷点也都要接上（票 02 的 UI 契约第 1 条）。
    firePreventedEventsThrough(record.seq);
    // chain-death-voices 票 03：卡牌语音挂在**同一条 seq 游标**上（到点的事实逐条播，其余
    // 留在 `state.cardEvents` 里等下一批）。**每条自起一路**、可重叠不打断，所以这里既不
    // 排播也不等待——出口只有 `SgsCardVoice.play`。
    fireCardEventsThrough(record.seq);
    // chain-death-voices 票 01：铁索连环的横置 / 重置演出**紧挨着**伤害演出的下一行。
    // 与伤害不同，它读的是**整条记录**（判据 `delta_type === "chained_change"`，座位在
    // `record.seat`）；首批用它自己的 `state.chainSeq` 游标压掉历史，打开一局已横置的对局
    // 不会补播入链。**无时停**：这里没有任何登记，演出与后续记录并行是口径。
    fireChainEventsThrough(record);
    // chain-death-voices 票 02：阵亡演出也挂在**同一条 seq 游标**上（触发判据只看记录：
    // `kind === "timing"` ∧ `timing === "DEATH_BEFORE_START"`，座位 = `record.actor`；
    // **不用** `hp_change` 到 0 去猜——护甲全吸收 / 濒死被救都会猜错）。**无时停**：这里没有
    // 任何登记，2.2s 里记录流照常推进是用户口径（后续事件画在"正在碎的牌"旁边是预期）。
    // 上面的 `renderTable()` 已经把这张牌画成"已阵亡"；演出层自己贴 `data-death-fx`
    // 把灰与「阵亡」标签压到收尾那一刻（三条覆盖规则，见 `style.css`）。
    fireDeathEventsThrough(record.seq);
    // skills-voice 票 04：终局记录到点 ⇒ **本地座位在 winners 里**才念「胜利」（AI 赢 /
    // 平局不念）。与上面几条演出钩子同姿态，只读记录 + 当前视图，不排播、不冻回放。
    fireVictoryVoice(record);
    // battle-letter-fx 票 02：终局记录到点 ⇒ **战斗字效**（大捷 / 惜败）。判据与上一行同一份
    // （本地座位在不在 `winners` 里，含已阵亡者；平局走惜败），同姿态只读记录 + 当前视图，
    // 不排播、不冻回放。淡出结束后它自己开**终局出口**（`letter-fx.js`）。
    if (typeof letterFxGameEnd === "function") letterFxGameEnd(record);
    scrollLogToBottom();
  }
  playback.index += 1;
  // 票 07（spec D8）：展示 / 亮出硬停——这条记录带 `hold_ms` 就入展示队列，下一条（以及
  // 整批收尾）在 `hold_ms × holdRate()` 到点前不处理：期间 `state.playback` 仍非空，
  // 牌桌可看不可点（所有输入口本来就以 `state.playback` 为闸）。连续多条各停各的。
  // `immediate` 侧不入队、也不问判据——flushPlayback 的连跑与烟测的 step() 走那条。
  // 票 09：纯虚拟牌那一趟按**合成记录**的飞行时长等（与 `card_move` 同一条节奏公式）。
  if (!immediate) {
    const holdRemaining = queuePlaybackHold(record);
    schedulePlaybackStep(Math.max(delayOf(virtualUse || record), holdRemaining));
  }
}

/** 把整批回放**立刻**跑完（测试与"收到新视图前先收尾"用）。 */
function flushPlayback() {
  if (playbackTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(playbackTimer);
    playbackTimer = null;
  }
  resetPlaybackHold();
  // 票 07：冲刷 = 不等硬停（测试 / 收尾路径），展示队列一并清掉。
  clearPlaybackHolds();
  let guard = 0;
  while (state.playback && guard < 100000) {
    stepPlayback(true);
    guard += 1;
    if (playbackTimer !== null) {
      if (window.clearTimeout) window.clearTimeout(playbackTimer);
      playbackTimer = null;
    }
  }
}

function finishPlayback() {
  const playback = state.playback;
  if (!playback) return;
  state.playback = null;
  if (playbackTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(playbackTimer);
    playbackTimer = null;
  }
  // 票 07：整批播完就收暂停读数（演出自己的帧与声不受影响，见 `schedulePlaybackStep`）。
  resetPlaybackHold();
  // 票 07：整批收尾 = 最后一条的硬停也已到点，展示队列清空。
  clearPlaybackHolds();
  // 兜底：旧录像 / 合成载荷若没有同 seq 的记录，播完立即触发，不让事件跨到下一批。
  fireSkillEventsThrough(Infinity);
  fireDamageEventsThrough(Infinity);
  fireHpLossEventsThrough(Infinity);
  firePreventedEventsThrough(Infinity);
  commitView(playback.body);
  // 票 14：**开局批播完、还没有挂起询问** ⇒ 立刻再取一次增量，不等 2 s 轮询。
  // 建局响应止于"游戏开始时"（L0 边界），人类第一问 / AI 的第一回合在下一份增量里；
  // 等轮询会让玩家盯着"（没有待应答的询问）"空两秒，白等掉的正是这一票要收的那段观感。
  // 判据只看这份载荷自己：开局批 ∧ 没询问 ∧ 没终局（有询问 = 已经停在暂停点上，无事可拉）。
  if (playback.opening && !playback.body.pending && !playback.body.finished) {
    refresh();
  }
}

/** 逐目标结算的 C 段时机：它们的 ``targets`` 是**当前正在结算的那个目标**。
 *
 * 不含 ``RESOLVE_AFTER_END``：那一条带的还是整张牌的目标列表，且卡牌此时已在离开处理区，
 * 拿它更新"当前目标"会把下一张牌错认成目标。
 */
const RESOLVE_TARGET_TIMINGS = new Set([
  "RESOLVE_START",
  "RESOLVE_BEFORE_EFFECT",
  "RESOLVE_EFFECT",
  "RESOLVE_AFTER_EFFECT",
  "RESOLVE_END",
]);

/** 来源牌组的稳定键：按 id 排序后拼成 `"2,18"`（顺序不是判据，牌组才是）。
 *
 * 服务端 `display.py:_processing_display` 用同一条"整组来源"规则把实体牌换成产物；
 * JS 与 Python 没有共享常量的通道，这里是**唯一**的 JS 副本。改分组规则 = 两头一起改。
 */
function sourceGroupKey(cardIds) {
  return (cardIds || []).map(Number).sort((a, b) => a - b).join(",");
}

/** 处理区里的**产物**映射（U1-07）：`{来源牌组 → 虚拟 / 转化牌}`。
 *
 * 引擎的处理区只装实体牌；服务端展示层把正在结算的转化牌换成产物（带
 * `source_cards` 字段）。回放期间的 `card_move` 仍是来源实体牌，故用这份映射把
 * "进处理区"的那组来源牌画成产物。纯虚拟牌没有来源组，不在这张表里。
 */
function processingProductMap(cards) {
  const map = {};
  for (const card of cards || []) {
    const sources = card && card.virtual_sources;
    if (!sources || !sources.length) continue;
    map[sourceGroupKey(sources)] = card;
  }
  return map;
}

/** 一条记录的 `action.card`（这次**使用 / 打出**的牌）；不是应答 / 没有牌面 ⇒ `null`。
 *
 * 只读服务端已下发的形态：`visible_record` 对**查看者自己的**应答整条展开，故这一格在
 * 回放里读得到（别人的应答被裁成 `{kind, answers_seq}`，这里自然读不到——不猜）。
 */
function actionCardOf(record) {
  if (!record || record.kind !== "action") return null;
  const action = record.action;
  const card = action && action.card;
  return card && typeof card === "object" ? card : null;
}

/** 这张 `action.card` 是不是**纯虚拟牌**（【八卦阵】判红视为使用的那张【闪】）。
 *
 * 判据 = "虚拟牌（`card_id < 0`，`CardRef` 的**唯一**判据）∧ 没有来源实体牌"。
 * 只看 `virtual_sources` 空是不够的：普通实体牌来源也是空；只看负 id 也不够——转化牌
 * （【龙胆】把【杀】当【闪】）同样负 id 但**有**来源，它的舞台项由 `card_move` 那条路
 * 按产物建（见 `processingProductMap` 的 action 补充）。
 */
function isPureVirtualUsedCard(card) {
  if (!card) return false;
  if (Array.isArray(card.virtual_sources) && card.virtual_sources.length) return false;
  if (card.kind === "virtual") return true;
  return Number(card.card_id) < 0;
}

/** 同批 `action` 记录里的**虚拟产物 → 来源组**（bug-batch 票 01 §要做什么 3）。
 *
 * 报障：舞台项在 `card_move` 进处理区时按**来源实体牌**建，而带产物的 `timing` 记录
 * （USE 路径的 `RESOLVE_AFTER_END`）在**离场之后**才到 ⇒ 旧实现（只认 timing 记录的
 * `applyConvertedProduct`）永远换不过来。快照里也还没有这张产物（本批还没提交），
 * 故同批 action 记录是**唯一**在进区那一刻就有的真源。键沿用 `sourceGroupKey`。
 */
function actionProductMap(records) {
  const map = {};
  for (const record of records || []) {
    const card = actionCardOf(record);
    const sources = card && card.virtual_sources;
    if (!sources || !sources.length) continue;
    map[sourceGroupKey(sources)] = card;
  }
  return map;
}

/** 这一批的产物映射 = 同批 `action` 记录（批次内先到）+ 快照（已提交的权威终态）。
 *
 * 快照优先：它带完整卡面契约（`display_name` / `description` / 来源牌面），action 那一格
 * 是裸 `CardRef`——同一来源组两边都有时用快照那一份，不让批次内的粗糙副本盖掉它。
 */
function batchProductMap(snapshotProcessing, records) {
  return {
    ...actionProductMap(records),
    ...processingProductMap(snapshotProcessing),
  };
}

/** 纯虚拟牌的一次使用 / 打出 → 一条处理中舞台项（bug-batch 票 01 §要做什么 2）。
 *
 * 上游没有 `card_move`（纯虚拟牌不落任何区域），故只能从**同批 action 记录**里合成：
 * `lane: "processing"`、`frameId` = 记录帧号（应答记录没有承载帧 ⇒ 0），寿命照既有
 * :func:`stageLane`（处理中项等离区 / 承载帧 pop；没有帧的那条由下一次 `commitView` 的
 * `mergeEffectCards` 判"已离场"起淡出）。
 *
 * **去重与 `card_move` 同一口径**：同一 `card_id` 已在台上 ⇒ 就地落回处理中组、不叠第二条。
 * 牌面只读记录里那格（前端不补牌名 / 花色 / 颜色）。
 */
function applyActionVirtualCard(record, effectCards, now) {
  const card = actionCardOf(record);
  if (!isPureVirtualUsedCard(card)) return;
  const held = effectCards || [];
  const frameId = stageFrameOf(record);
  const existing = held.find((item) => String(item.card_id) === String(card.card_id));
  if (existing && existing.stage) {
    existing.stage.lane = "processing";
    existing.stage.frameId = frameId;
    existing.stage.enteredAt = now;
    existing.stage.fadeAt = null;
    return;
  }
  held.push(stageItem(card, {
    lane: "processing",
    frameId,
    enteredAt: now,
  }));
}

/** 这一批 `card_move` 是否正好是一组转化来源：是则返回它的产物，否则 `null`。 */
function processingProductFor(cards, products = state.processingProducts) {
  if (!products) return null;
  return products[sourceGroupKey((cards || []).map((card) => card.card_id))] || null;
}

/** 一次**纯虚拟使用**的锚点：`card_events` 里与这条记录同 `seq` 的那条事件（票 09 / R9）。
 *
 * 纯虚拟牌在记录流里**没有任何能携带牌面的格子**（`journal.py` 不记帧私有 data、它也没有
 * `card_move`），唯一在正确 `seq` 上知道"这次用了一张虚拟牌"的通道是 `card_events`
 * （引擎在 USE / PLAY 帧 **push 之后**立刻 append，`seq` = 那条帧记录）。服务端从票 09
 * 起在纯虚拟事件上带 `card` 牌面；没有 `card` 的（转化 / 实体牌）一律不认。
 *
 * **去重键 = `seq`**：纯虚拟牌的 `card_id` 由（牌名, 来源集合, 牌堆张数）派生，同名牌的
 * 每一次使用都**重号**（`virtual.py:pure_virtual_card` 的注释），按 id 认会把第二次使用
 * 认成第一次。
 */
function pureVirtualUseEvent(record) {
  if (!record || record.kind !== "frame" || record.op !== "push") return null;
  const seq = Number(record.seq);
  if (!Number.isFinite(seq)) return null;
  for (const event of state.cardEvents || []) {
    if (!event || Number(event.seq) !== seq) continue;
    if (!event.card || typeof event.card !== "object") continue;
    return event;
  }
  return null;
}

/** 纯虚拟使用 → 一条 `card_move(reason=USE, 武将块 → 处理区)` 的**合成记录**（只喂飞行层）。
 *
 * 不写事件流、不写 live view、不进 `state.logRecords`——它只是 `animPlanFlight` 的入参，
 * 复用 `anim.js` 的 `USE → processing` 规则（`flight_use`）与「从武将块起飞」的锚点：
 * 记录面没有 `from_zone`（纯虚拟牌不从任何区域出发），使用者武将块是唯一现成的锚点。
 */
function pureVirtualUseFlight(record) {
  const event = pureVirtualUseEvent(record);
  if (!event) return null;
  const seat = Number(event.seat);
  return {
    kind: "delta",
    delta_type: "card_move",
    seq: Number(record.seq),
    frame_id: stageFrameOf(record),
    reason: "USE",
    owner: Number.isFinite(seat) ? seat : null,
    from_zone: { zone: "hero", seat: Number.isFinite(seat) ? seat : null },
    to_zone: { zone: "processing" },
    cards: [event.card],
  };
}

/** 纯虚拟使用 → 一条 `lane:"processing"` 舞台项（票 09；与 `applyActionVirtualCard` 同落点）。
 *
 * 牌面来自 `card_events` 那条事件的 `card`（服务端 `display.card_payload`，`kind:"virtual"`
 * ⇒ 前端画「虚」角标）。寿命照既有 `stageLane`：挂在 USE / PLAY 帧上，帧 `pop` 起淡出。
 * **去重键 = `seq`**（`stage.virtualSeq`）；同 `card_id` 但**没有** `virtualSeq` 的旧项是
 * 同批 action 记录那条合成路建的（合成载荷 / 旧服务端），认领它、不叠第二条。
 */
function applyPureVirtualUse(record, effectCards, now) {
  const event = pureVirtualUseEvent(record);
  if (!event) return;
  const held = effectCards || [];
  const seq = Number(record.seq);
  const frameId = stageFrameOf(record);
  const existing = held.find(
    (item) => item && item.stage && item.stage.virtualSeq === seq,
  );
  if (existing) {
    existing.stage.lane = "processing";
    existing.stage.frameId = frameId;
    existing.stage.enteredAt = now;
    existing.stage.fadeAt = null;
    return;
  }
  // 同批 action 记录（`action.card`）已经建过一条同 id 的项：认领它 —— 那是**同一次使用**
  // 的第二种记录面（纯虚拟牌没有 action 卡的正常流程里不会出现），不能让同一张牌占两条。
  const unanchored = held.find(
    (item) => item && item.stage
      && item.stage.virtualSeq === undefined
      && item.stage.lane === "processing"
      && String(item.card_id) === String(event.card.card_id),
  );
  if (unanchored) {
    const stage = unanchored.stage;
    Object.assign(unanchored, event.card);
    unanchored.stage = stage;
    stage.lane = "processing";
    stage.frameId = frameId;
    stage.enteredAt = now;
    stage.fadeAt = null;
    stage.virtualSeq = seq;
    return;
  }
  const item = stageItem(event.card, {
    lane: "processing",
    frameId,
    enteredAt: now,
    source: Number.isFinite(Number(event.seat)) ? Number(event.seat) : null,
    fromZone: { zone: "hero", seat: Number.isFinite(Number(event.seat)) ? Number(event.seat) : null },
  });
  item.stage.virtualSeq = seq;
  held.push(item);
}

/** 公开亮牌的逐事件派生（M5-08a / U3-01）：`show`（旧档 `card_reveal` / `deck_reveal`）进**展示组**。
 *
 * 亮牌不移动、也不写任何「已知」状态；它只在**中央舞台 + 事件流**留痕。展示项挂到
 * 承载帧（``frame_id``）：``pop`` 到达后开始 1s 淡出（D5），不再瞬删。来源取
 * ``{seat: 亮出者, zone: "hand"}``——底行因此写得出「1·周瑜·手牌」（D10）。
 * 服务端已按展示契约补好牌面字段（``visible_record``）。
 *
 * 牌组作为参数传入、返回值就是新牌组：牌桌与回放页各持一份。
 *
 * ``now`` 是**测试用的时钟注入**（缺省 ``stageNow()``）：两条列表的 pop / 入台要在同一
 * 个时刻上比较时，测试传同一个 ``now``，不读真实时钟、也不等计时器（D15 / 标准 §4）。
 */
function applyRevealDelta(record, cards = state.revealedCards, now = stageNow()) {
  const fromZones = stageFromZoneMap(cards || []);
  const held = (cards || []).filter((item) => stageLane(item, now) !== "gone");
  // 来源表跟着牌组走（D2 / D10）：展示项也要能在"从快照补项"时找回首次来源。
  stageFromZones.set(held, fromZones);
  if (!record) return held;
  if (record.kind === "frame") {
    if (record.op === "pop") stageStartFade(held, record.frame_id, now);
    return held;
  }
  if (record.kind !== "delta") return held;
  // 公开揭示都进展示组：票 02 起 `show` = 统一形状（手牌 1 张 / 牌堆顶 N 张），旧录像的
  // `card_reveal`（一张手牌）与 `deck_reveal`（牌堆顶的一批）仍照旧读——三条记录面走
  // **同一段派生**。`from_zone.zone === "deck"` 的那一档来源是牌堆（不移动、不动牌序）。
  const isShow = record.delta_type === "show";
  const isDeck = record.delta_type === "deck_reveal"
    || (isShow && (record.from_zone || {}).zone === "deck");
  if (!isShow && !isDeck && record.delta_type !== "card_reveal") return held;
  const shown = (isShow || isDeck)
    ? (Array.isArray(record.cards) ? record.cards : [])
    : (record.card ? [record.card] : []);
  if (!shown.length) return held;
  const frameId = stageFrameOf(record);
  const fromZone = isDeck
    ? { zone: "deck" }
    : (isShow
      ? { seat: record.seat, zone: (record.from_zone || {}).zone || "hand" }
      : { seat: record.seat, zone: "hand" });
  // D9：展示项也记下产生它的这条揭示记录的牌数（`show` 一批 / 旧档 `card_reveal` 一张），
  // 换组 / 跨 commit 不重算。
  const batch = shown.length;
  for (const card of shown) {
    const existing = held.find((item) => String(item.card_id) === String(card.card_id));
    if (existing) {
      if (String(existing.stage && existing.stage.frameId) === String(frameId)) continue;
      // 同一张牌在另一帧再次亮出：撤旧项，新项重新落位（D5.6）。
      held.splice(held.indexOf(existing), 1);
    }
    stageRememberFromZone(held, card.card_id, fromZone);
    held.push({
      ...stageItem(card, {
        lane: "showcase",
        frameId,
        batch,
        enteredAt: now,
        fromZone,
      }),
      revealedBy: record.seat,
    });
  }
  return held;
}

/** 舞台的逐事件派生（U3-01 / D2 / D6）：``card_move`` / ``card_reveal`` / 帧 ``push``、``pop``。
 *
 * - **处理中**：`snapshot.processing` + ``card_move`` 且 `to_zone.zone === "processing"`；
 * - **展示**：``card_reveal`` 进展示组（火攻）；或「处理区 → 隐藏区」且承载帧的
 *   ``frame_kind === "SKILL"``（反间，D6）；
 * - **弃牌**：``card_move`` 且 `to_zone.zone === "discard"` 且原因 = 弃置 / 重铸 / 装备
 *   替换 / 拆顺；使用（USE）与判定（JUDGE）**不进弃牌组**，只从处理中淡出。
 *
 * **寿命**（D5 / D9）：有承载帧的展示 / 弃牌停在帧 ``pop`` 后 0.5(N+1) 秒再 1s 淡出；
 * 处理中的牌离开处理区即 1s 淡出（U3 D5 的离区分支，D9 不改它）；无帧的弃牌入台
 * 0.5(N+1) 秒停留 + 1s 淡出；任何项兜底 30s。N 来自**产生该舞台项的那条记录**，
 * 记在 ``item.stage.batch`` 上，换组 / 跨 commit 都不重算。换组沿用同一条舞台项
 * （不重新落位）；淡出期间同一张牌再入台 = 撤旧项、重新落位（D5.6）。
 *
 * **承载帧的 kind 来自记录流**（D6）：`frame_kind` 只随 ``FrameRecord(push)`` 下发，
 * 这里把它记在**这份牌组自己**的帧表上（见 :func:`stageFrameKindOf`）——前端不写
 * "哪个技能该展示"的规则。
 *
 * **转化来源（U1-07）**：一组来源牌进处理区时画的是产物（`state.processingProducts`），
 * 不是来源牌本身；离场时也按同一组来源把产物移走。事件流仍是引擎原文。
 * 回放页传 `products = null`：录像里没有"当前快照产物"这份展示派生，按原始 `card_move` 画。
 *
 * **牌组作为参数传入、返回值就是新牌组**：牌桌与回放页各持一份，派生函数不读 / 不写
 * ``state.effectCards``。
 *
 * ``now`` 是**测试用的时钟注入**（缺省 ``stageNow()``）：两条列表的 pop / 入台要在同一
 * 个时刻上比较时，测试传同一个 ``now``，不读真实时钟、也不等计时器（D15 / 标准 §4）。
 */
function applyEffectDelta(
  record,
  effectCards = state.effectCards,
  products = state.processingProducts,
  now = stageNow(),
) {
  const previous = effectCards || [];
  const frameKinds = stageFrameKindMap(previous);
  const fromZones = stageFromZoneMap(previous);
  let held = previous.filter((item) => stageLane(item, now) !== "gone");
  stageFrameKinds.set(held, frameKinds);
  // 来源表跟着牌组走（D2 / D10）：入台移动与"从快照补项"可能隔着一次 commit。
  stageFromZones.set(held, fromZones);
  if (!record) return held;
  if (record.kind === "action") {
    // bug-batch 票 01 §要做什么 2：**纯虚拟牌**（【八卦阵】判红视为使用的那张【闪】）没有
    // 来源实体牌 ⇒ 上游一条 `card_move` 都没有 ⇒ 舞台上一个像素都不出现。它唯一的记录面
    // 就是这条应答：`action.card`（负 id + 空 `virtual_sources`）。**只在前端合成**一条
    // 处理中舞台项，与 `card_move` 那条路同一个列表、同一去重；不新增记录、不改记录流。
    applyActionVirtualCard(record, held, now);
    return held;
  }
  if (record.kind === "timing") {
    applyUseTiming(record, held);
    applyConvertedProduct(record, held);
    return held;
  }
  if (record.kind === "frame") {
    // D6：`frame_kind` 只在 push 上；记下来供离区那一步查（跨 commit / 跨批次有效）。
    if (record.op === "push" && record.frame_kind) {
      frameKinds.set(String(record.frame_id), String(record.frame_kind));
    }
    // bug-batch 2026q5 票 09 / R9：**纯虚拟牌**的一次使用锚在这条 push 记录上——
    // 记录流里没有它的牌面（没有 `card_move`），`card_events` 是唯一带牌面的通道。
    // 合成一条处理中项（与 `card_move` 同一条路、同一去重），不新增记录、不改记录流。
    if (record.op === "push") applyPureVirtualUse(record, held, now);
    if (record.op === "pop") {
      // **JUDGE 帧不按 pop 淡出**：判定牌的每一次离区都有自己的 `card_move`（进弃牌堆 /
      // 改判者手牌 / 被【天妒】获得），帧 pop 时**还留在处理区**的那张是技能有意留着的
      // （【慧识】的连续判定：判定牌一直留在效果区到流程终止）。按 pop 淡出会让它们一张张
      // 消失（用户 2026-11-14 报障；【荐言】那种没有逐张帧 pop 的形态才是预期表现）。
      if (frameKinds.get(String(record.frame_id)) !== "JUDGE") {
        stageStartFade(held, record.frame_id, now);
      }
    }
    return held;
  }
  if (record.kind !== "delta" || record.delta_type !== "card_move") return held;
  const cards = record.cards || [];
  const from = record.from_zone || {};
  const to = record.to_zone || {};
  const frameId = stageFrameOf(record);
  // D9：同一条移动的 N 张一起入台 ⇒ 停留 0.5(N+1) 秒。N 与飞行层同一个口径
  // （`liveMoveCount`：可见牌 + 被裁成张数的两格相加，含交换的混合移动，票 12）；
  // 记在创建出的舞台项上，之后不重算。
  const batch = Math.max(1, liveMoveCount(record));
  const carryingFrameKind = stageFrameKindOf(held, frameId);
  const byId = (cardId) => held.find((item) => String(item.card_id) === String(cardId));
  // 转化牌：离场的是它的来源实体牌，台上那一条是**产物**。来源牌不再单独落位。
  const consumed = new Set();

  if (from.zone === "processing") {
    const ids = new Set(cards.map((card) => String(card.card_id)));
    for (const item of held) {
      const sources = item.virtual_sources || [];
      const matches = ids.has(String(item.card_id))
        || (sources.length > 0 && sources.every((source) => ids.has(String(source))));
      if (!matches) continue;
      for (const source of sources) consumed.add(String(source));
      if (to.zone === "discard" && DISCARD_REASONS.has(record.reason)) {
        // 换组沿用同一条舞台项：来源取**首次入台**的 from_zone，寿命改挂这次结算帧。
        stageAttachDiscard(item, frameId);
        continue;
      }
      if (HIDDEN_ZONES.has(to.zone) && carryingFrameKind === "SKILL") {
        // 反间（D6）：处理区 → 隐藏区且承载帧是 SKILL 帧 ⇒ 转进展示组。沿用同一条
        // 舞台项（入台时刻 / 首次来源都不动，不重新落位），活到该 SKILL 帧 pop 后淡出。
        item.stage.lane = "showcase";
        item.stage.frameId = frameId;
        item.stage.fadeAt = null;
        continue;
      }
      // 离场（使用 / 判定 / 交给别人 / 五谷不命中…）→ 1s 淡出，不再瞬删。
      if (item.stage.fadeAt === null || item.stage.fadeAt === undefined) {
        item.stage.fadeAt = now;
      }
    }
  }

  // 装备牌自己的使用段**不进处理中组**（票 06 / spec D9）：判据与飞行层同一条
  // （`stageSuppressedUse` → `anim.js:ANIM_FLIGHT_RULES` 的专用抑制）。其余牌的舞台项照旧。
  if (to.zone === "processing" && !stageSuppressedUse(record, products)) {
    const product = processingProductFor(cards, products);
    const added = product ? [product] : cards;
    for (const card of added) {
      const existing = byId(card.card_id);
      if (existing) {
        // 淡出期间同一张牌再次入台：撤旧项、新项重新落位（D5.6）。
        existing.stage.lane = "processing";
        existing.stage.frameId = frameId;
        existing.stage.batch = batch;
        existing.stage.enteredAt = now;
        existing.stage.fadeAt = null;
        existing.stage.fromZone = from;
        stageRememberFromZone(held, card.card_id, from);
        existing.source = record.reason === "USE" ? record.owner : null;
        existing.targets = null;
        existing.currentTarget = null;
        continue;
      }
      stageRememberFromZone(held, card.card_id, from);
      held.push(stageItem(card, {
        lane: "processing",
        frameId,
        batch,
        enteredAt: now,
        fromZone: from,
        source: record.reason === "USE" ? record.owner : null,
      }));
    }
  }

  if (to.zone === "discard" && DISCARD_REASONS.has(record.reason)) {
    for (const card of cards) {
      if (consumed.has(String(card.card_id))) continue;
      const existing = byId(card.card_id);
      if (existing) {
        // 已从处理中组转来（上面的分支）：这里只补锚点，不重新落位。
        stageAttachDiscard(existing, frameId);
        continue;
      }
      stageRememberFromZone(held, card.card_id, from);
      held.push(stageItem(card, {
        lane: "discard",
        frameId,
        batch,
        enteredAt: now,
        fromZone: from,
        source: record.owner,
      }));
    }
  }
  return held;
}

/** 时机记录里的**转化产物**：这次使用结算时换成了哪张牌（朱雀羽扇 / 转化技）。
 *
 * 服务端在 `USE_ON_USE` 之后把帧里的牌换成产物，其后的每个时机记录都带 `cards = [产物]`
 * （`virtual_sources` 指回来源实体牌）。舞台项是在 `card_move` 时按**来源实体牌**建的，
 * 不换的话台上一直是原牌——用户实机：羽扇把普通【杀】转成火【杀】，舞台仍画普通【杀】。
 *
 * 判据只读记录（不读规则、不查技能表）：产物带 `virtual_sources`、且这些来源正是台上
 * 那张牌 ⇒ 只把**牌面**换成产物。位置 / 使用者 / 目标 / 承载帧仍跟着台上那一条；
 * 之后"离场"的 `card_move` 带的是来源实体牌，靠换过来的 `virtual_sources` 照样命中。
 */
function applyConvertedProduct(record, effectCards = state.effectCards) {
  const now = stageNow();
  const held = (effectCards || []).filter(
    (item) => item.stage && item.stage.lane === "processing" && stageLane(item, now) === "visible",
  );
  for (const product of record.cards || []) {
    if (!product || !Array.isArray(product.virtual_sources) || !product.virtual_sources.length) continue;
    const sources = product.virtual_sources.map(String);
    const item = held.find(
      (entry) => sources.includes(String(entry.card_id))
        || (entry.virtual_sources || []).some((source) => sources.includes(String(source))),
    );
    if (!item) continue;
    const stage = item.stage;
    Object.assign(item, product);
    item.stage = stage;
  }
}

/** 时机记录对描述文本的两个贡献：认领这次使用的目标、更新"当前结算到谁"。
 *
 * 认领只看**还在处理中组里的最后一张牌**（刚进来的那张）且要求使用者与时机 ``actor``
 * 相同、目标还没认领过；认领过一次就不再改，故一次使用的目标只认领自己那一份。
 * 淡出中的牌不属于处理中组（``stageLane`` 已不是 visible），不参与认领。
 */
function applyUseTiming(record, effectCards = state.effectCards) {
  const now = stageNow();
  const held = (effectCards || []).filter(
    (item) => item.stage && item.stage.lane === "processing" && stageLane(item, now) === "visible",
  );
  const card = held[held.length - 1];
  if (!card) return;
  if (record.timing === "USE_DESIGNATE_TARGET") {
    if (card.source === record.actor && (card.targets === null || card.targets === undefined)) {
      card.targets = (record.targets || []).slice();
    }
    return;
  }
  if (RESOLVE_TARGET_TIMINGS.has(record.timing) && (record.targets || []).length) {
    card.currentTarget = record.targets[0];
  }
}

/** 把新快照的处理区并进舞台：同一张牌保留回放期间标注的使用者 / 目标。
 *
 * **只动处理中组**（U3-01 / D5.5）：展示 / 弃牌两组跨 ``commit`` 保留；处理中组里
 * 快照已没有的牌 = 它已经离开处理区——开始 1s 淡出（不再瞬删）；快照里新出现的牌补进来，
 * 其来源从这份列表记着的 `card_id → fromZone` 里补（D2 / D10）——快照本身没有"从哪来"，
 * 不补的话底行会空着（真机验收的【火攻】）。
 * 同一 id 若还挂在展示 / 弃牌组又出现在处理区快照里（洗牌后再次使用），以快照为准落回
 * 处理中组。换会话的清空在 :func:`commitView` 里做，不在这里猜。
 */
function mergeEffectCards(cards) {
  const now = stageNow();
  const frameKinds = stageFrameKindMap(state.effectCards || []);
  const fromZones = stageFromZoneMap(state.effectCards || []);
  const wanted = new Set((cards || []).map((card) => String(card.card_id)));
  const held = new Map();
  for (const item of state.effectCards || []) {
    if (!item || !item.stage) continue;
    if (stageLane(item, now) === "gone") continue;
    held.set(String(item.card_id), item);
  }
  const out = [];
  // 承载帧的 kind / 入台来源跟着牌组走（D2 / D6）：记录与"从快照补项"可能隔着一次 commit。
  stageFrameKinds.set(out, frameKinds);
  stageFromZones.set(out, fromZones);
  for (const item of held.values()) {
    if (item.stage.lane !== "processing") {
      if (!wanted.has(String(item.card_id))) out.push(item);
      continue;
    }
    if (wanted.has(String(item.card_id))) {
      out.push(item);
      continue;
    }
    if (item.stage.fadeAt === null || item.stage.fadeAt === undefined) item.stage.fadeAt = now;
    out.push(item);
  }
  for (const card of cards || []) {
    if (out.some((item) => String(item.card_id) === String(card.card_id))) continue;
    out.push(stageItem(card, {
      lane: "processing",
      // 快照补出来的牌**没有产生它的记录**（D9）⇒ 按 N=1 计；跨 commit 不重算。
      batch: 1,
      enteredAt: now,
      fromZone: stageFromZoneOf(out, card.card_id),
    }));
  }
  return out;
}

/** 提交这份视图：装快照 / 游标，重画牌桌与询问（回放播完后的落点）。 */
function commitView(body) {
  // 换会话（开新局 / 从录像回到牌桌）时倒计时锚点必须作废：不同会话的询问序号会重复，
  // 沿用旧锚点会把上一局已经过去的秒数算到新局的第一个询问上。
  // `state.view === null` 也算换会话（首屏 / 测试重开一局）：自动提交的去重键不能跨局沿用。
  const sessionChanged = viewStartsNewSession(body);
  if (sessionChanged) {
    state.pendingClock.seq = null;
    state.pendingClock.receivedAt = 0;
    // 票 05（R13）：arm 的"同一问只补一次"按询问序号记账，而序号跨局会重复——换会话必须
    // 作废，否则新局的第一个询问可能被当成"已经 arm 过"而永远不重打起点。
    pendingArmedSeq = null;
    pendingArmSeq = null;
    // U2-07：自动提交的去重键是询问序号；换会话后序号会重复，必须作废。
    state.arrangeAutoSeq = null;
    // qunying 票 11：自动展开的去重键同理（同一局的刷新则保留——玩家取消掉的清单不重开）。
    state.preactivationAutoSeq = null;
    // U1-06：换会话时详情窗口的座位号属于上一局，必须作废（同一局的刷新则保留）。
    state.modal.heroSeat = null;
    // U3-01 / D5.5：舞台三组跨 commit 保留，但换会话必须清空（上一局的牌不能留在台上）。
    state.effectCards = [];
    state.revealedCards = [];
    // U3-03 / D8.1：目标线与行动者描边 / 体力闪是**一次演出**，换会话后不属于新局。
    clearTransientEffects();
    // damage-fx 票 09：伤害演出（覆盖层 / 队列 / 在播 / 屏闪窗口 / 音效声道）是**另一层**的
    // 一次演出，同样不属于新局。这两行原来是 `clearTransientEffects` 内部调的反向钩子
    // （动效层 → 伤害层）；排播搬进 `damage-fx.js` 后改由换局的调用方显式说：
    // 上一局那一剑不能劈在新桌上，也不能在新桌上响完。
    clearDamageFx();
    state.damageEvents = [];
    // chain-death-voices 票 01：铁索的入链 / 解锁是**另一层**的一次演出（自己的覆盖层
    // `#t-chain-fx`、自己的队列 / 计时器 / 常态贴图），换局同样连声音一起收掉。`state.chainSeq`
    // 也在这里清回 `null`——新局首批的记录是历史，不该补播入链。
    clearChainFx();
    // chain-death-voices 票 02：阵亡演出同理（自己的覆盖层 `#t-death-fx`、自己的计时器、
    // 座位上的 `data-death-fx`）。**必须清属性**：覆盖规则留着会让上一局的座位在新桌上
    // 永远不灰（或永远不显示）——spec §硬约束。
    clearDeathFx();
    // mo-caozhi 票 02：魔境「幽思境」的两层（`#t-realm-fx` 的入境演出 / `#t-realm-veil` 的常驻
    // 魔气）同样是"一次状态"——上一局那条演出不能演在新桌上，魔气也不能跟着新局挂着。
    // 同时把**标签基线**清回 `null`：新局第一次 `realmFxSync` 只建档、不补演。
    if (typeof clearRealmFx === "function") clearRealmFx();
    // mo-guanyu 票 05：魔境「鸷烈境」与幽思境各自独立——同一处换局清场：画布 / 帧回调 /
    // 回放等待 / 座位记录 / 基线一起清，新局第一次 `zhelieFxSync` 只建档、不补演。
    if (typeof clearZhelieFx === "function") clearZhelieFx();
    // ink-table-skin 票 03：技能墨字（自己的覆盖层 `#t-skill-ink`）同理——上一局那张墨
    // 不能留在新桌上。紧挨上面三个 clear*，同一处换局清场。
    if (typeof skillInkFxClear === "function") skillInkFxClear();
    // battle-letter-fx 票 01 / 02：上一局的开战 / 结局字效与**终局出口**面板都不是这一局的
    // （停 rAF 与计时器、清画布、收声、关面板）。紧挨上面几条 clear*，同一处换局清场。
    if (typeof clearLetterFx === "function") clearLetterFx();
    // chain-death-voices 票 03：上一局的卡牌语音不拖进新局（每条语音自己一路 `Audio`，停掉
    // 全部存活的那几路并清表）；队列同时清空（`applyView` 的换会话分支也清一次）。
    SgsCardVoice.stopAll();
    state.cardEvents = [];
    // vital-fx 票 02：体力演出（自己的覆盖层 `#t-vital-fx`、自己的队列 / 计时器 / 音效声道）
    // 是**另一层**的一次演出，换局同样连声音一起收掉：上一局那条回复不能留在新桌上。
    clearVitalFx();
    // vital-fx 票 01：失去体力事实的队列同样属于上一局（与 `state.damageEvents` 同块清）。
    state.lifeLossEvents = [];
    // immune-fx 票 03：免疫演出（自己的覆盖层 `#t-immune-fx`、队列 / 计时器 / 离屏舞台）
    // 与事实队列同块清——上一局那次免疫不能留到新桌上。
    clearImmuneFx();
    state.preventedEvents = [];
  }
  state.view = body;
  // ai-qeval 票 08：只读观战（普通会话 body.watch 缺省 ⇒ null）。终局 / 暂停 / 继续都读它。
  state.watch = body.watch || null;
  // U3-05（D11）：提交即权威——live view 用这份快照整份覆盖（下一批事件从它起算）。
  // 注意它是**副本**（`cloneLiveView`）：回放期逐事件改写的是副本，`state.view` 不动。
  state.liveView = cloneLiveView(body);
  state.cursor = body.cursor;
  state.logSeq = body.log_seq;
  $("t-seed").textContent = String(body.seed);
  $("t-seat").textContent = String(body.human_seat);
  $("btn-takeover").hidden = body.finished;
  // `state.effectCards` 不在这里重设：`renderTable` 会把快照的处理区并进来
  // （`mergeEffectCards`），从而保留回放期间标注的"谁在用"。
  // 新询问到达 ⇒ 未提交的选择一律作废（spec D14：不弹确认、不尝试提交）。
  resetSelection();
  renderTable();
  // ai-qeval 票 08：题注条跟着这一份视图重画（暂停 = 题注 +「继续」；终局 = 观战结束）。
  if (typeof syncWatchBar === "function") syncWatchBar();
  // 回放收尾 / 纯刷新：把这一批里还没铺的叙事条目补齐（简易档；其它档是空操作）。
  appendNarrativeThrough(Infinity);
  scrollLogToBottom();
  if (body.finished) {
    state.timer = null;
    // 票 07 A（调用点 ③）：这一支在 `renderPending` **之前** return，旧实现在这里只清了
    // `#t-options` / `#t-target-hint` 两格 ⇒ 技能串 / 页脚 / 描述停在上一问上（spec §1 #5
    // 的第三类缺欠）。现在走**同一个** `resetAskSurface`；`#t-prompt` 与页脚随后写的是
    // 终局文案（新事实），不是残留。
    resetAskSurface();
    resetCountdown();
    resetRightActions();
    syncDialog();
    // battle-letter-fx 票 02：**终局出口**的兜底——字效还在播就等它淡出（`letter-fx.js`
    // 的收场会开面板）；没有字效在播（回到已终局的牌桌 / 回包无新记录）就立刻开。
    // 字效本身不按 finished 补播：它只在 `game_end` 记录到点响一次。
    if (typeof letterFxSync === "function") letterFxSync(body);
    $("t-prompt").textContent = "本局已结束。";
    $("btn-submit").disabled = true;
    $("btn-cancel").disabled = true;
    // ai-qeval 票 08：只读观战不写第二份录像（检查点 run 已由导演写好）。
    showPageNotice(body.watch ? "观战结束（检查点 run 已在录像里）" : "已结束（录像已存）");
    loadRuns();
    return;
  }
  renderPending(body);
  // 票 05（R13 / R14）：**面板刚上屏** ⇒ 让服务端把这一问的倒计时起点重打到此刻；
  // 这一批里要是有到点代答过的询问，在提示区把"已代为…"那句话显式告知玩家
  // （`renderPending` 头部会清 `#t-choice`，故必须写在它之后）。
  armPendingClock(body);
  announcePendingTimeouts(body.session_log);
}

/** 选择态快照 / 恢复（U2-03）：右端动作点击前先留一份，提交被拒时还回点击前那一面。
 *
 * 只覆盖**本地选择**——候选 /  legality 始终以服务端最近一次下发为准。
 */
function selectionSnapshot() {
  return {
    focusCardId: state.focusCardId,
    selectedTargets: state.selectedTargets.slice(),
    selectedOption: state.selectedOption,
    picks: state.picks.slice(),
    preactivation: state.preactivation,
    lastRejectReason: state.lastRejectReason,
  };
}

function restoreSelectionState(snapshot) {
  if (!snapshot) return;
  state.focusCardId = snapshot.focusCardId;
  state.selectedTargets = snapshot.selectedTargets.slice();
  state.selectedOption = snapshot.selectedOption;
  state.picks = snapshot.picks.slice();
  state.preactivation = snapshot.preactivation;
  state.lastRejectReason = snapshot.lastRejectReason;
}

/** 清空全部未提交的选择（焦点 / 已选目标 / 旧路径的候选与槽位 / 预发动本地态 / 排列面）。 */
function resetSelection() {
  state.focusCardId = null;
  state.selectedTargets = [];
  state.selectedOption = null;
  state.picks = [];
  // hand-stack 票 03：保留模式与 `picks` 同生共死——换询问 / 提交成功 / 清空选择都回到
  // 弃置模式（`picks` 被清空却留着"点 = 留下"的模式，会让下一次点击的含义反掉）。
  state.keepMode = false;
  state.arrange = null;
  state.preactivation = null;
  state.convertSkill = null;
  state.lastRejectReason = "";
  // U2-06：询问弹窗的生命周期**只**跟"这一步的表面"走——`syncDialog()` 在每次渲染末尾
  // 按新询问开 / 关 / 换正文。这里不直接改窗口与折叠状态：同一问的轮询刷新必须保留折叠。
  // 武将详情（`state.modal.heroSeat`）属于用户，不因新询问被动关闭。
}

async function refresh(force = false) {
  if (!state.sessionId || state.playback) return;
  // 提交在飞时不取增量：轮询重绘会把"点击前那一面"换掉，失败后就没得恢复（U2-03）。
  // 409 的刷新走 `refresh(true)`——那是请求**结束后**才发生的，必须放行。
  if (state.submitBusy && !force) return;
  // 票 14：开局批播完时这里会自动跑一次（不等 2 s 轮询）⇒ "回包比换局慢"真的会撞到：
  // 玩家在这几秒里回到开局页又开一局，旧会话的回包不许覆盖新牌桌。发起时记下会话身份。
  const sessionId = state.sessionId;
  try {
    const body = await fetchView();
    if (sessionId !== state.sessionId) return;
    applyView(body);
  } catch (error) {
    // 票 05（R14③）：换局时被 abort 的旧请求不是失败——不提示。
    if (isAbortError(error)) return;
    showPageNotice(`取增量失败：${error.message}`);
  }
}

/* ------------------------------------ 询问时钟：面板可见 / 离开暂停（票 05） */

/** 在飞的取增量请求的中止器（R14③）：换局时 abort，旧回包不再落地。 */
let viewAbort = null;

/** 取增量共用的 `AbortSignal`（没有就建一个；同一"代"的请求共享同一条信号）。 */
function viewAbortSignal() {
  if (!viewAbort) viewAbort = new AbortController();
  return viewAbort.signal;
}

/** 中止**当前这一代**在飞的取增量，并为新会话换一代控制器（换局时调一次）。 */
function abortInFlightView() {
  if (viewAbort) viewAbort.abort();
  viewAbort = new AbortController();
}

/** 这条错误是不是我们自己 abort 的（不是失败：不提示、不计数）。 */
function isAbortError(error) {
  return !!error && (error.name === "AbortError" || error.code === 20);
}

/** 已经 arm 过的询问序号（同一问只补一次 `arm=`；幂等的另一半在服务端）。 */
let pendingArmedSeq = null;
/** 下一次取增量要带的 `arm=`（面板刚上屏、还没通知服务端的那一问）。 */
let pendingArmSeq = null;

/** 牌桌此刻**看得见**吗（R14①）：当前页是牌桌 + 标签页没被切走。
 *
 *  `#view-table` 不在 DOM 里时按"看得见"处理（探针垫片 / 老页面）——与修前行为一致，
 *  真实页面永远有这一格。
 */
function tableIsVisible() {
  const table = typeof $ === "function" ? $("view-table") : null;
  if (table && table.hidden) return false;
  return !(typeof document !== "undefined" && document && document.hidden);
}

/** 离开牌桌的起始时刻（`null` = 没在"离开"状态）。 */
let tableLeftAt = null;
/** 回来之后**下一次**取增量要上报的离开时长（毫秒）；`fetchView` 发出即清。 */
let resumePauseMs = 0;

/** 把"离开牌桌"的时长结算进本地锚点（R14④ / Q15=A）：离开前剩多少，回来还是多少。
 *
 *  结算一次即清 `tableLeftAt`（幂等）：本地倒计时锚点后推同样多的量，
 *  `resumePauseMs` 攒给下一次取增量（服务端把 `pending_since` 后推同样的量）。
 *  返回这次结算掉的毫秒数（0 = 没在离开状态 / 牌桌仍不可见）。
 */
function settleTablePause() {
  if (tableLeftAt === null || !tableIsVisible()) return 0;
  const pausedMs = Math.max(0, Date.now() - tableLeftAt);
  tableLeftAt = null;
  if (!state.sessionId || pausedMs <= 0) return 0;
  resumePauseMs += pausedMs;
  if (state.pendingClock && state.pendingClock.receivedAt) {
    state.pendingClock.receivedAt += pausedMs;
  }
  return pausedMs;
}

/** 牌桌可见性变了（`core.js:show()` 切页 / `visibilitychange`）：
 *  离开记起点；回来结算冻结，并立刻把倒计时重画成"还剩离开前那几秒"。
 */
function noteTableVisibility() {
  if (!state.sessionId) return;
  if (!tableIsVisible()) {
    if (tableLeftAt === null) tableLeftAt = Date.now();
    return;
  }
  if (settleTablePause() > 0 && !state.playback) renderCountdown(state.view);
  // 离开期间到达的询问没有"上屏"过（arm 被可见性挡住）⇒ 回桌这一刻补一次：
  // 服务端按询问序号幂等，已 arm 过的那一问零动作。
  armPendingClock(state.view);
}

/** 面板刚上屏（`commitView` 末尾）：让服务端把这一问的起点重打到此刻（R13）。
 *
 *  这是"时限 = 玩家看得见的时间"的客户端那一半：本地锚点由 `syncPendingClock` 在上屏
 *  那一刻写，服务端的 `pending_since` 由这一趟 `arm=<pending_seq>` 重打——两边偏差只剩
 *  一次往返（≤ 2s）。同一询问只补一次；回包**不用于渲染**，正常轮询会取到它之后的状态。
 */
function armPendingClock(view) {
  const pending = view && view.pending;
  if (!pending || !state.sessionId) return;
  // 没有时限就没有"倒计时起点"可重打（`timeout_seconds = null` 的局由服务端关掉超时）。
  if (!(Number(view.timeout_seconds) > 0)) return;
  // 面板只有在牌桌**看得见**时才算"上屏"；离开期间到达的询问由回桌那一刻补 arm。
  if (!tableIsVisible()) return;
  if (!view.session_id || String(view.session_id) !== String(state.sessionId)) return;
  if (typeof isOwnPending === "function" && !isOwnPending(pending, view)) return;
  const seq = pending.seq;
  if (seq === null || seq === undefined) return;
  if (pendingArmedSeq === seq) return;
  pendingArmedSeq = seq;
  pendingArmSeq = seq;
  const armedSession = state.sessionId;
  fetchView().catch(() => {
    // 换局了：这一条 arm 属于上一局，不能带回新局的请求里。
    if (state.sessionId !== armedSession) return;
    // 失败静默：把这一问的 arm 放回去（下一拍轮询会带着它再试；服务端按 seq 幂等）。
    pendingArmedSeq = null;
    pendingArmSeq = seq;
  });
}

/** 侧车日志里的**超时代答**条目 → 提示区那句话（R13）。
 *
 *  文案与判定都在服务端（`display.timeout_notice`）；这里只把 `detail.text` 原样写到
 *  `#t-choice`（与"提交被拒 / 已过期"同一个寿命口）。只在 `commitView` 末尾调——
 *  `renderPending` 头部的 `resetAskSurface` 会清掉那一格。
 */
function announcePendingTimeouts(entries) {
  if (!Array.isArray(entries) || !entries.length) return;
  let text = "";
  for (const entry of entries) {
    if (!entry || entry.kind !== "timeout") continue;
    const detail = entry.detail || {};
    text = detail.text || "已代为应答";
  }
  if (!text) return;
  if (typeof setAskChoice === "function") setAskChoice(text, ASK_CHOICE_VERDICT_TTL_MS);
}

/* ------------------------------------------------ 静默轮询（U3-05 / D12） */

/** 轮询节奏与失败提示阈值（D12）：每 2 秒一拍；失败静默，连续 3 次才提示。 */
const POLL_INTERVAL_MS = 2000;
const POLL_NOTICE_AFTER = 3;

/** 连续失败次数：成功一次即归零，到第 3 次才在页面上说一句。 */
let pollFailures = 0;

/** 取一次增量（GET 的 URL / 游标口径只在这里一处；`refresh` 与 `poll` 共用）。
 *
 * 三个游标各管一条通道：`after` = 记录流、`logs` = 侧车日志、`display` = 显示事实的
 * **投递计数**（ui-live-refresh 票 02；见 `state.displaySeq` 的注释）。
 *
 * 票 05 的两个**一次性**参数（发出即清，只上报一次）：
 *  - `paused_ms` = 离开牌桌的时长（R14④，回来后的第一次取增量带；服务端后推起点）；
 *  - `arm` = 面板刚上屏的那一问（R13，客户端把服务端起点重打到此刻；服务端按 seq 幂等）。
 * 请求带 `AbortSignal`（R14③）：换局时 `startSessionView` abort 这一代在飞的请求。
 */
async function fetchView() {
  settleTablePause();
  const display = Number(state.displaySeq) || 0;
  const paused = Math.max(0, Math.round(resumePauseMs));
  resumePauseMs = 0;
  const arm = pendingArmSeq;
  pendingArmSeq = null;
  return api(
    `/api/sessions/${state.sessionId}?after=${state.cursor}&logs=${state.logSeq}`
    + `&display=${display}`
    + (paused > 0 ? `&paused_ms=${paused}` : "")
    + (arm !== null && arm !== undefined ? `&arm=${arm}` : ""),
    { signal: viewAbortSignal() },
  );
}

/** 这份响应有没有**新事实**：游标与当前询问序号都没变 ⇒ 只回倒计时锚点（D12）。
 *
 * 两个判据缺一不可：只看游标会漏掉"同游标但换了询问"；只看询问序号会漏掉新记录
 * （AI 行动推着同一个询问走）。没有当前视图（首屏）时一律按"变了"处理。
 */
function pollIsIdle(body) {
  if (!body || state.view === null) return false;
  if (Number(body.cursor) !== Number(state.cursor)) return false;
  const incoming = body.pending ? body.pending.seq : null;
  const current = state.view.pending ? state.view.pending.seq : null;
  return incoming === current;
}

/** 静默分支：不换视图、不重绘、不清选择——只把服务端时刻与倒计时锚点并进来。
 *
 * `commitView` 无条件 `resetSelection()`，直接调它会每 2 秒清掉选到一半的牌；这里因此
 * **只**同步时间：同一询问序号`syncPendingClock` 不会重置本地锚点（`pending.js` 的唯一职责）。
 */
function applyIdlePoll(body) {
  if (!state.view) return;
  // 显示事实的投递游标照样要推进：空转这一拍的**载荷已经是最新态**（commit 过的视图 +
  // 这一次的快照），事实只用于批内落点，故这里只收下游标、不应用它们。
  if (body && body.display_seq !== undefined) {
    state.displaySeq = Math.max(0, Number(body.display_seq) || 0);
  }
  state.view.pending_since = body.pending_since;
  syncPendingClock(state.view);
}

/** **稳定序列化**：同一份内容恒得同一串（键名排序、递归），与对象键序无关。
 *
 * 只给指纹用：载荷是 JSON（没有环、没有 undefined 之外的怪值），故这里不处理 Date / Map。
 * `undefined` 会变成 `undefined` 这个字面量（不是 `"null"`）——两份载荷同样的"没有这一格"
 * 仍然同串，正是我们要的。
 */
function stableJson(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(",")}}`;
}

/** 视图指纹**跳过**的键：传输字段，或**自带刷新通道**的字段。
 *
 * 跳过的每一格都要有理由（它们的变化由别处负责，不能靠"空转重绘座位块"来兜）：
 *  - `records` / `narrative` / `session_log` / `live_deltas` / `skill_events` /
 *    `damage_events` / `card_events` / `life_loss_events`：增量通道，每次请求都变；
 *  - `cursor` / `log_seq` / `pending_since` / `timeout_seconds` / `finished`：游标与时钟；
 *  - `pending`：`pollIsIdle` 用询问序号单独判（它要的是"同一问"而不是"同一份"）；
 *  - `harvest`：五谷的视图级状态有**自己的**重画口（`applyIdleHarvest`，票 18）——
 *    在这里也认一遍会让空转每拍整桌重建，把亮牌窗的悬停 / 焦点抖掉。
 *  - `display_facts`（ui-live-refresh 票 02）：逐事件事实通道，由回放流消费；
 *  - `setup`：开局批一次性下发的"发牌前底稿"，只在 `after < 0` 那一份里有——它不随局内
 *    状态变化，留在视图里也不会再被改；不跳过的话，开局之后的每一拍都会因为"这一份没有它"
 *    被判成"变了"，变成每 2 秒无脑整桌重建。
 */
const VIEW_FINGERPRINT_SKIP = new Set([
  "records",
  "narrative",
  "session_log",
  "live_deltas",
  "skill_events",
  "damage_events",
  "card_events",
  "life_loss_events",
  "display_facts",
  "cursor",
  "log_seq",
  "pending_since",
  "timeout_seconds",
  "finished",
  "pending",
  "harvest",
  "setup",
]);

/** **视图指纹**（票 07 A 的第三条出口；ui-live-refresh 票 01 改成整份摘要）。
 *
 * 为什么需要它：`pollIsIdle` 只看游标与询问序号，`applyIdlePoll` 只同步时钟 ⇒ 任何
 * **"无新记录的状态变化"永远不会重绘**。
 *
 * 为什么是**整份摘要**而不是字段表：旧的实现手写列举"座位块会读的那些字段"，而载荷里
 * 每一拍都可能长出新的显示字段（`hero_tags` / `hand_limit` / `distance_bonus` / 顶层
 * `skills` 的化身组件 / `relics` / `round` / `turn_extra` 都是这么漏掉的），表里甚至还留着
 * 一个死项（`player.hero`——网页载荷只有 `hero_name`）。手写表的正确性靠"记得登记"，
 * 那正是这类 bug 的来源。摘要遍历**视图里除传输字段外的整份内容**：新增载荷键自动进摘要，
 * 不需要谁再登记一次（票 02 的载荷键门禁盯另一头：新键必须声明刷新通道）。
 *
 * 纯函数、不碰 DOM；同一份内容恒同串（`stableJson` 按键名排序）。
 */
function viewFingerprint(view) {
  if (!view || typeof view !== "object") return "";
  const parts = [];
  for (const key of Object.keys(view).sort()) {
    if (VIEW_FINGERPRINT_SKIP.has(key)) continue;
    parts.push(`${key}=${stableJson(view[key])}`);
  }
  return parts.join("|");
}

/** 空转期快照**变了**吗（票 07）：变了 ⇒ 座位块要重绘，但**不清本地选择**（没有新事实）。
 *
 * 为什么不像"有新记录"那样走 `applyView` → `commitView`：那条路无条件 `resetSelection()`，
 * 会把玩家选到一半的牌清掉。这里只把快照换成服务端那份、重绘表体，询问面仍是当前这一问。
 *
 * 并入的格子与 :func:`viewFingerprint` **同一张名单**（非传输键）：新增载荷键既进摘要，
 * 也自动被这一拍换上——否则摘要说"变了"、视图却没换，下一拍还会再判一次"变了"，
 * 变成每 2 秒无脑整桌重建。
 */
function applyIdleRepaint(body) {
  if (!state.view || !body) return false;
  for (const key of Object.keys(body)) {
    if (VIEW_FINGERPRINT_SKIP.has(key)) continue;
    state.view[key] = body[key];
  }
  state.view.pending_since = body.pending_since;
  if (body.display_seq !== undefined) {
    state.displaySeq = Math.max(0, Number(body.display_seq) || 0);
  }
  syncPendingClock(state.view);
  renderTable();
  return true;
}

/** 空转期的**亮牌重画**（table-ux-overhaul 票 18 / 服务端 D 方案）。
 *
 * 为什么需要它：亮牌面过去只在"下一次带 `harvest` 的询问"到达时重画；五谷的整段结算里
 * **不是每个目标都有一条 pending**（AI 目标的取牌在服务端 `Session.drive()` 内部同步答完），
 * 于是"谁拿走了哪张"永远等不到一次重画。服务端现在把**同一份**派生状态挂在每一次视图
 * 下发上（`view.harvest`），这一拍就把它并进视图，内容变了就重画亮牌节点。
 *
 * 与 `applyIdleRepaint` **同一条纪律**：换内容**不清选择**（`state.picks` / 焦点 / 目标原样），
 * 也没有新事实——不走 `commitView`（那条路无条件 `resetSelection()`）。折叠与只读判据不动。
 * 返回 `true` = 这一拍真的重画了亮牌。
 */
function applyIdleHarvest(body) {
  if (!state.view || !body) return false;
  const incoming = body.harvest && typeof body.harvest === "object" ? body.harvest : null;
  const previous = state.view.harvest && typeof state.view.harvest === "object"
    ? state.view.harvest
    : null;
  state.view.harvest = incoming;
  if (!incoming) return false;
  // 同一份状态不重画（空转每 2 秒一拍，重建节点会丢悬停 / 焦点）。
  if (harvestFingerprint(incoming) === harvestFingerprint(previous)) return false;
  return repaintRevealFromHarvest(incoming);
}

/** 一拍轮询：播放中 / 提交在飞时**暂停**（下一次 tick 自然恢复），弹窗打开时照常进行。
 *
 * - 播放中取增量会把半批事件换成"播放中快照"（提交按钮 / 倒计时都会跳），故让路；
 * - 提交在飞时同 `refresh`：不换掉点击前那一面（U2-03 的失败回滚依赖它）；
 * - 弹窗打开期间**继续**轮询：服务端的超时代答只在取增量时判定（`serve.py` 的
 *   `advance_clock`），停掉它就等于"开着弹窗永远不会超时"。
 *
 * 失败静默（D12）：前两次一个字都不写，连续第 3 次才提示一次；任何一次成功都清零。
 */
async function poll() {
  if (!state.sessionId || state.playback || state.submitBusy) return;
  // 票 05（R14①）：**离开牌桌 = 不推进**。服务端只在请求里推进 / 判定超时，故牌桌页不可见
  // 或标签页被切走时一个请求都不发（回来后的第一次取增量再补 `paused_ms`，冻结倒计时）。
  if (!tableIsVisible()) return;
  try {
    const body = await fetchView();
    // 票 05（R14②）：回包要**属于当前这一局**。换局后旧会话的回包（abort 没赶上 / 浏览器
    // 不支持）会带着上一局的整批记录——就地丢弃，连空转分支（`applyIdle*`）也不许走。
    if (!body || body.session_id !== state.sessionId) return;
    // 取增量**在飞的那段时间**里用户可能已经开了另一批回放（点提交 / 开局批）。这一份就
    // 先丢掉：`state.cursor` 没动，下一轮会原样再要一次。**不能**在这里 applyView——那会
    // `flushPlayback` 把正在播的一批同步快进（用户 2026-12-04 第四轮报的"卡住几秒 +
    // 一次性演很多步"就是这条竞态叠在 `flushPlayback` 的逐条重绘上）。
    if (state.playback) return;
    pollFailures = 0;
    if (pollIsIdle(body)) {
      // 票 18：空转期的**视图级五谷状态**（`view.harvest`）变了 ⇒ 重画亮牌节点（不清选择）。
      // 它与下面两条空转出口互不排斥，故不在这里 return。
      applyIdleHarvest(body);
      // 票 07：空转**不等于**"什么都没变"——视图摘要变了就重绘座位块（不清选择）。
      // 摘要没变才是纯时钟刷新（D12 的静默分支）。
      if (viewFingerprint(body) !== viewFingerprint(state.view)) {
        applyIdleRepaint(body);
        return;
      }
      applyIdlePoll(body);
      return;
    }
    applyView(body);
  } catch (error) {
    // 票 05（R14③）：换局时被 abort 的旧请求不是失败。
    if (isAbortError(error)) return;
    pollFailures += 1;
    if (pollFailures === POLL_NOTICE_AFTER) {
      showPageNotice(`取增量失败：${error.message}`);
    }
  }
}

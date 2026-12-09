/* SGS 前端 · 「免疫伤害」演出的**排播 + 座位几何 + 画布生命周期**（immune-fx 票 03）。
 *
 * 事实来源 = 票 01 的 `Engine.damage_prevented_events` → 票 02 的 `prevented_events`
 * （`{seq, source, target}`，一次免疫恰好一条；`source` 可为 `null`，**不猜来源**）。
 * 画面来源 = `fx-immune.js:SgsImmuneFX`（素材包 `outputs/sgs-immune-fx/` 的定稿参考实现）。
 *
 * 与 `damage-fx.js` / `vital-fx.js` **同姿态的独立一层**：
 *
 *   - 自己的队列 `immuneQueue` + 在播表 `immunePlays` + 闸门 `pumpImmuneQueue`；
 *   - 相邻两条错开 120ms、同时在播上限 `immuneFxCapFor()`（`anim.ini` 的
 *     `immune_fx_concurrency`，1–8、缺省 **2**、钳在读者侧）；
 *   - **没有重演出、没有时停**：免疫是"一眼就懂"的小演出，不登记 `registerPlaybackHold`；
 *   - 画布：可见 canvas 只有一张、住 `#t-fx-stage`（fx-layer-merge 票 01），本层按槽位复用自己的
 *     **离屏舞台**，登记进 `fxStageRegister("immune", …)`；合成次序 = `FX_STAGE_ORDER`。
 *
 * 依赖方向单向：本文件 → `effects.js`（`rectOf` / `heroBlockFor`）+ `session.js`（`stageNow`）
 * + `fx-stage.js`（共享画布）。三处都按 `typeof` 在**调用时**解析（`index.html` 里本文件排在
 * `effects.js` 之后、`fx-stage.js` 之前？不——`fx-stage.js` 在 `session.js` 之前，本文件在
 * `vital-fx.js` 之后，三家都在）。反方向零调用：两个收尾钩子都由调用方显式说
 * （`table.js:renderTable` → `immuneDropStalePlays()`、`session.js:commitView` → `clearImmuneFx()`）。
 *
 * **档位**：载荷没有伤害值（用户裁定 Q6：所有免疫同一个画面），牌桌档固定
 * `IMMUNE_FX_VARIANT = 2`（"交辉"：7 条光带 / 2 道扫光 / 2 圈虹环，1.12s）。
 * 素材页的三档仍在 `fx-immune.js:TIERS` 里，只服务参考实现与探针。
 */
"use strict";

/** 牌桌档唯一的档位（见文件头「档位」）。改这里 = 换一种强度的免疫演出。 */
const IMMUNE_FX_VARIANT = 2;

/** 轻演出之间的错开（spec §演出口径：与伤害 / 体力同一档 120ms）。 */
const IMMUNE_FX_STAGGER_MS = 120;

/** 并发表键（`anim.ini`）与内置缺省 / 钳制范围（1–8，缺省 2）。 */
const IMMUNE_FX_CAP_KEY = "immune_fx_concurrency";
const IMMUNE_FX_CONCURRENCY = 2;
const IMMUNE_FX_CAP_MIN = 1;
const IMMUNE_FX_CAP_MAX = 8;

/** 同一座位 500ms 内又来一条 ⇒ 把旧的一条提前收掉（两条整牌光效叠着会互相盖住）。 */
const IMMUNE_FX_SAME_SEAT_MS = 500;

/** 一次性的异常告警。
 *
 * 免疫是**装饰层**：它出错不许把回放带走（与 `fx-stage.js` 的"一家画崩不带走别家"同一
 * 姿态），但必须在控制台留下证据。2026-12-10 实机报障：触发免疫特效后牌桌僵住——最像的
 * 机制是演出层在 `stepPlayback` 里抛错，把排下一步的收尾整段跳过（`state.playback` 永不
 * 归零 ⇒ 牌桌所有输入被闸住）。这里把三个入口兜住并喊一声；若再见，控制台会有
 * `[immune-fx] …` 与栈，拿它定位真因。 */
let immuneFxWarned = false;
function immuneFxWarn(error) {
  if (immuneFxWarned) return;
  immuneFxWarned = true;
  try {
    global.__immuneFxErrors = global.__immuneFxErrors || [];
    global.__immuneFxErrors.push(String(error && error.message || error));
  } catch (ignore) { /* 读数本身不许再抛 */ }
  if (typeof console !== "undefined" && console.warn) {
    console.warn("[immune-fx] 演出层异常（已忽略，回放继续）：", error);
  }
}

/** 待开演的事件（`{seq, target, source}`）。**不跨批攒**：换局 / 版式变了都清。 */
let immuneQueue = [];

/** 正在播的演出：`[{seq, seat, source, variant, plan, fx, canvas, slot, startedAt, duration, timer}]`。 */
const immunePlays = [];

/** 本层在共享画布上**占着位**吗（fx-layer-merge 票 01 的引用计数）。 */
let immuneStageHeld = false;

/** 离屏舞台池：一张离屏画布对应一个在播槽位；池长随在播数增长（上限 = cap）。 */
const immuneStagePool = [];

let immuneStaggerTimer = null;
let immuneNextStartAt = 0;
/** 闸门重入守卫（同座位折叠会在开演路径里回调 `pumpImmuneQueue`）。 */
let immunePumping = false;
/** 累计开演次数（只增；写在层的 `data-immune-fx-plays` 上）。 */
let immuneStartedCount = 0;

/** 覆盖层节点（`index.html` 的 `#t-immune-fx`）；没有它（回放页 / 首屏）就什么都不做。 */
function immuneFxLayer() {
  const layer = $("t-immune-fx");
  return layer && layer.classList ? layer : null;
}

/** 演出画布的分辨率上限（与伤害 / 体力同一档 1.25；全屏画布按 dpr² 涨像素）。 */
function immuneFxDpr() {
  const ratio = Number(window.devicePixelRatio);
  return Number.isFinite(ratio) && ratio > 0 ? Math.min(1.25, ratio) : 1;
}

/** 覆盖层的目标画布尺寸（CSS px）。 */
function immuneFxView(layerRect) {
  return {
    width: Math.max(1, Math.round(Number(layerRect && layerRect.width) || 0)),
    height: Math.max(1, Math.round(Number(layerRect && layerRect.height) || 0)),
  };
}

/** 一张武将块 → **覆盖层坐标**里的矩形（CSS px；量一次 `getBoundingClientRect()`）。 */
function immuneFxBoxOf(node, layerRect) {
  const rect = rectOf(node);
  const left = Number(rect.left) || 0;
  const top = Number(rect.top) || 0;
  const width = Number(rect.width) || 0;
  const height = Number(rect.height) || 0;
  return {
    cx: left - (Number(layerRect.left) || 0) + width / 2,
    cy: top - (Number(layerRect.top) || 0) + height / 2,
    w: width,
    h: height,
  };
}

/** 座位矩形的可比较读法：版式是否变过（演出还锚得准不准）由它判。 */
function immuneFxBoxKey(box) {
  return [box.cx, box.cy, box.w, box.h]
    .map((value) => Math.round(Number(value) || 0))
    .join(",");
}

/** 同时最多几条（`anim.ini` 的 `immune_fx_concurrency`）——钳制在读者侧，与伤害 / 体力同口径：
 *  缺键 / 非数字 → 2；`<= 0` → 1；`> 8` → 8；小数四舍五入。**调用时**才解析（ini 异步载入）。 */
function immuneFxCapFor() {
  const raw = typeof animTiming === "function" ? Number(animTiming(IMMUNE_FX_CAP_KEY)) : Number.NaN;
  const cap = Number.isFinite(raw) ? Math.round(raw) : IMMUNE_FX_CONCURRENCY;
  return Math.max(IMMUNE_FX_CAP_MIN, Math.min(IMMUNE_FX_CAP_MAX, cap));
}

/** 这一档要读的字段名（真源是画面模块的 `TIMING_FIELDS`；缺模块时用内置三格）。 */
function immuneFxTimingFields() {
  const api = window.SgsImmuneFX;
  return (api && api.TIMING_FIELDS) || ["total", "word", "sweep"];
}

/** 从生效中的 `anim.ini` 取这一档的时长（毫秒），原样交给画面模块的 `create()`。
 *  缺键 ⇒ 不放进返回的表 ⇒ 画面模块退 `DEFAULT_TIMING`（删一行 ini 不该让页面报错）。 */
function immuneFxTiming(variant) {
  const timing = {};
  if (typeof animTiming !== "function") return timing;
  const id = Math.max(1, Math.min(3, Math.round(Number(variant) || IMMUNE_FX_VARIANT)));
  for (const field of immuneFxTimingFields()) {
    const key = `immune_fx_${id}_${field}`;
    const value = animTiming(key);
    if (value !== undefined && value !== null && Number.isFinite(Number(value))) {
      timing[key] = Number(value);
    }
  }
  return timing;
}

/** 一条免疫事实 → 开演要用的几样：目标座位矩形（覆盖层坐标）+ 档位。
 *
 * - **只量目标一块**：免疫不表现"从别处飞来的东西"，`source` 只写进读数；
 * - 目标块量不到（还没渲染 / 已阵亡）⇒ `null`：宁可不演，也不要演在半空；
 * - `source` 原样保留（可能为 `null`），**不猜**（票 02 的 UI 契约）。
 */
function immuneFxPlanFor(event) {
  const layer = immuneFxLayer();
  if (!layer) return null;
  const seat = Number(event && event.target);
  if (!Number.isFinite(seat)) return null;
  const block = heroBlockFor(seat);
  if (!block) return null;
  const layerRect = rectOf(layer);
  const dst = immuneFxBoxOf(block, layerRect);
  if (!(dst.w > 0) || !(dst.h > 0)) return null;
  const source = event && event.source !== null && event.source !== undefined
    ? Number(event.source)
    : null;
  return {
    seat,
    source: Number.isFinite(source) ? source : null,
    variant: IMMUNE_FX_VARIANT,
    dst,
    // 版式作废判据只比目标那一块（`immuneDropStalePlays` 读它）。
    keys: { dst: immuneFxBoxKey(dst) },
  };
}

/** 找一个空闲的离屏槽（最小空闲号）。在播上限由闸门保证，故必有一个空槽。 */
function immuneFxSlot() {
  const used = new Set(immunePlays.map((play) => play.slot));
  let slot = 0;
  while (used.has(slot)) slot += 1;
  return slot;
}

/** 本层报个到：开演时引用计数 +1（幂等；`typeof` 守卫照 `vitalFxHoldStage` 的姿态）。 */
function immuneFxHoldStage() {
  if (immuneStageHeld) return;
  immuneStageHeld = true;
  if (typeof fxStageAcquire === "function") fxStageAcquire();
}

/** 本层销号：引用计数 -1（幂等）。归零时由 `fx-stage.js` 清画布、摘节点、停循环。 */
function immuneFxDropStage() {
  if (!immuneStageHeld) return;
  immuneStageHeld = false;
  if (typeof fxStageRelease === "function") fxStageRelease();
}

/** 层上的可读状态：在播几条 / 累计几次 / 最近一条的 target 与 source（画布像素不可断言，
 *  实机验收与烟测读这几个数）。 */
function immuneFxMark(layer, play = null) {
  if (!layer || !layer.setAttribute) return;
  layer.setAttribute("data-immune-fx-live", String(immunePlays.length));
  layer.setAttribute("data-immune-fx-plays", String(immuneStartedCount));
  if (!play) return;
  layer.setAttribute("data-immune-fx-target", String(play.seat));
  layer.setAttribute("data-immune-fx-source", play.source === null ? "" : String(play.source));
  layer.setAttribute("data-immune-fx-variant", String(play.variant));
}

/** 摘掉一条演出的计时器（寿命只有一只：本层没有整屏闪窗口）。 */
function immuneFxDropPlayTimers(play) {
  if (!play) return;
  if (play.timer !== null && play.timer !== undefined && window.clearTimeout) {
    window.clearTimeout(play.timer);
  }
  play.timer = null;
}

/** 一段演出到点：从在播表里摘掉；本层空了就**销号**（共享画布全空才摘）。 */
function finishImmunePlay(play) {
  const at = immunePlays.indexOf(play);
  if (at >= 0) immunePlays.splice(at, 1);
  if (typeof immuneSfxStop === "function") immuneSfxStop(play);
  immuneFxDropPlayTimers(play);
  if (!immunePlays.length) immuneFxDropStage();
  immuneFxMark(immuneFxLayer());
  // 闸门续泵：上一条结束才轮到队列里的下一条。
  pumpImmuneQueue();
}

/** 同一张牌 500ms 内又来一条 ⇒ 把旧的一条提前收掉再起新的（与 `vitalFxFoldSameSeat` 同口径）。 */
function immuneFxFoldSameSeat(seat) {
  const now = Number(stageNow());
  const stale = immunePlays.filter((play) => Number(play.seat) === Number(seat)
    && now - Number(play.startedAt) < IMMUNE_FX_SAME_SEAT_MS);
  for (const play of stale) finishImmunePlay(play);
}

/** 一条免疫开演：取离屏槽 → 按档位 `create()`（game 档 + 目标矩形 + bare）→ 定时摘层。
 *
 * 摘层时刻用 `create()` 返回的 `duration`（= `anim.ini` 的 `total`）**定时**，不靠 rAF 自然停。
 * 画面模块缺件 ⇒ 不播（返回 null），**事件仍被消费**——与雷 / 火 / 体力同姿态。
 */
function startImmunePlay(event) {
  const layer = immuneFxLayer();
  const plan = event ? immuneFxPlanFor(event) : null;
  if (!layer || !plan) return null;
  const api = window.SgsImmuneFX;
  if (!api || typeof api.create !== "function") return null;
  immuneFxFoldSameSeat(plan.seat);
  const slot = immuneFxSlot();
  while (immuneStagePool.length <= slot) immuneStagePool.push(document.createElement("canvas"));
  const stageCanvas = immuneStagePool[slot];
  if (!stageCanvas || typeof stageCanvas.getContext !== "function") return null;
  // 共享画布报到（fx-layer-merge 票 01）：谁在演谁占位，全空才摘画布。
  immuneFxHoldStage();
  const view = immuneFxView(rectOf(layer));
  const fx = api.create(stageCanvas, {
    variant: plan.variant,
    profile: "game",
    timing: immuneFxTiming(plan.variant),
    stage: plan.dst,
    view,
    dpr: immuneFxDpr(),
    // 牌桌档**只出特效**：宣纸底 + 样例武将牌一概不画（否则覆盖层不透明、牌桌被盖住）。
    bare: true,
  });
  const play = {
    seq: Number(event.seq),
    seat: plan.seat,
    source: plan.source,
    variant: plan.variant,
    plan,
    fx,
    canvas: stageCanvas,
    slot,
    startedAt: stageNow(),
    duration: Math.max(0, Number(fx.duration) || 0) * 1000,
    timer: null,
    // 音效那侧的那一口（`immuneSfxStart` 里填）：这条演出占用的声道。
    sfxLane: null,
  };
  immunePlays.push(play);
  immuneStartedCount += 1;
  // 声道先起（紧接着下面就要画第一帧、并喂同一个 `seconds`）。开关关着 / 没解锁 /
  // 模块缺件时 `immuneSfxStart` 返回 null，画面照旧。
  if (typeof immuneSfxStart === "function") immuneSfxStart(play);
  play.timer = window.setTimeout(() => finishImmunePlay(play), play.duration);
  immuneFxMark(layer, play);
  // 第一帧同步画（与伤害 / 体力同一拍）；循环已由 `immuneFxHoldStage` 起好。
  if (typeof fxStagePaintNow === "function") fxStagePaintNow();
  return play;
}

/** 一帧的**推进**：每条在播的演出画进自己的离屏舞台（演出自己的时钟 = `stageNow()`）。 */
function renderImmuneFrame(now = stageNow()) {
  if (!immunePlays.length) return;
  for (const play of immunePlays) {
    const seconds = Math.min(
      Math.max(0, Number(now) - Number(play.startedAt)) / 1000,
      play.duration / 1000,
    );
    if (play.fx && typeof play.fx.draw === "function") play.fx.draw(seconds);
    // 画面与声音**同吃这一个 `seconds`**（与伤害 / 体力同一口径）。
    if (typeof immuneSfxTick === "function") immuneSfxTick(play, seconds);
  }
}

/** 把每条在播演出的离屏舞台贴到**共享画布**上（1:1：同尺寸、同 dpr）。 */
function immuneFxComposite(ctx, view) {
  for (const play of immunePlays) {
    if (!play.canvas) continue;
    ctx.drawImage(play.canvas, 0, 0, view.width, view.height);
  }
}

/** `fx-stage.js` 登记表里的绘制口：一帧 = 推进 + 合成。 */
function immuneFxPaint(ctx, view) {
  if (!immunePlays.length) return;
  renderImmuneFrame();
  immuneFxComposite(ctx, view);
}

/** 本层**在播 + 排队**几条：cap 是"本层的排队上限"（与伤害 / 体力同口径：入队处判，超出丢弃）。 */
function immuneFxPending() {
  return immunePlays.length + immuneQueue.length;
}

/** 排播闸门：已到 seq 的事件逐条开演；相邻错开 120ms、同时在播上限 cap。
 *
 * 超出上限的那几条在**入队处**就丢掉：伤害早已由服务端结算，免疫已经发生，
 * 攒着只会把旧的一次免疫飘在新画面上。
 */
function pumpImmuneQueue() {
  if (immunePumping) return;
  immunePumping = true;
  try {
    if (immuneStaggerTimer !== null) {
      if (window.clearTimeout) window.clearTimeout(immuneStaggerTimer);
      immuneStaggerTimer = null;
    }
    while (immuneQueue.length) {
      if (immunePlays.length >= immuneFxCapFor()) break;
      const wait = Math.round(immuneNextStartAt - stageNow());
      if (wait > 0) {
        immuneStaggerTimer = window.setTimeout(() => {
          immuneStaggerTimer = null;
          // 到点了：把闸门推到"现在"再重排——不重算等待，否则计时器早到 1~2ms 时会再排一次。
          immuneNextStartAt = stageNow();
          pumpImmuneQueue();
        }, wait);
        break;
      }
      try {
        startImmunePlay(immuneQueue.shift());
      } catch (error) {
        // 演出层抛错只丢这一条：闸门、回放、别的演出都不受牵连。
        immuneFxWarn(error);
      }
      immuneNextStartAt = stageNow() + IMMUNE_FX_STAGGER_MS;
    }
  } finally {
    immunePumping = false;
  }
}

/** 把 `seq` 及之前的**免疫事实**排上（与 `fireDamageEventsThrough` 同一条 seq 游标 /
 *  同一条"纯刷新与批尾兜底传 `Infinity`"的接线）。
 *
 * `state.preventedEvents` 是随视图下发的待触发队列（票 02 落的状态）：回放走到那条记录的
 * `seq` 才演出，于是「免疫」落在"这一下伤害被免疫"的那一步，而不是响应一到就同时出现。
 * 入队处按本层的排队上限（在播 + 排队）丢掉超出的条目。
 */
function firePreventedEventsThrough(seq = Infinity) {
  try {
    firePreventedEventsInner(seq);
  } catch (error) {
    immuneFxWarn(error);
  }
}

/** `firePreventedEventsThrough` 的实体（外层只负责"绝不把异常带给 `stepPlayback`"）。 */
function firePreventedEventsInner(seq) {
  const events = state.preventedEvents || [];
  if (!events.length) return;
  const threshold = seq === null || seq === undefined ? Infinity : Number(seq);
  const due = [];
  const kept = [];
  for (const event of events) {
    const eventSeq = Number(event && event.seq);
    if (!Number.isFinite(eventSeq) || eventSeq <= threshold) due.push(event);
    else kept.push(event);
  }
  if (!due.length) return;
  state.preventedEvents = kept;
  let queued = 0;
  const cap = immuneFxCapFor();
  for (const event of due) {
    if (!event) continue;
    if (immuneFxPending() >= cap) continue;
    const target = Number(event.target);
    if (!Number.isFinite(target)) continue;
    const source = event.source === null || event.source === undefined
      ? null
      : Number(event.source);
    immuneQueue.push({
      seq: event.seq,
      target,
      source: Number.isFinite(source) ? source : null,
    });
    queued += 1;
  }
  if (queued) pumpImmuneQueue();
}

/** 版式变了就丢掉正在播的演出：座位块重建后矩形不同 ⇒ 演出已经没锚在牌上。
 *  与伤害 / 体力同一条判据（按**几何**判，不按"重绘了就丢"——回放每一步都会重绘全表）。
 *  **由 `table.js:renderTable` 在重绘末尾显式调用**。 */
function immuneDropStalePlays() {
  try {
    immuneDropStalePlaysInner();
  } catch (error) {
    immuneFxWarn(error);
  }
}

function immuneDropStalePlaysInner() {
  if (!immunePlays.length) return;
  const layer = immuneFxLayer();
  if (!layer) {
    clearImmuneFx();
    return;
  }
  const layerRect = rectOf(layer);
  const stale = immunePlays.filter((play) => {
    const plan = play.plan;
    if (!plan || !plan.keys) return true;
    const block = heroBlockFor(plan.seat);
    if (!block) return true;
    return immuneFxBoxKey(immuneFxBoxOf(block, layerRect)) !== plan.keys.dst;
  });
  for (const play of stale) finishImmunePlay(play);
}

/** 换局 / 版式作废：清队列 + 摘层（照 `clearVitalFx` 的收尾姿态）。
 *
 * **调用方**：`session.js:commitView` 换会话时调它，并顺手清 `state.preventedEvents`；
 * `immuneDropStalePlays()` 发现覆盖层不在了也走这里（兜底）。
 */
function clearImmuneFx() {
  try {
    clearImmuneFxInner();
  } catch (error) {
    immuneFxWarn(error);
  }
}

function clearImmuneFxInner() {
  // 在播的演出连声音一起收掉——上一局那次免疫不该在新桌上响完。
  if (typeof immuneSfxStopAll === "function") immuneSfxStopAll();
  if (immuneStaggerTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(immuneStaggerTimer);
    immuneStaggerTimer = null;
  }
  immuneQueue = [];
  for (const play of immunePlays.splice(0, immunePlays.length)) immuneFxDropPlayTimers(play);
  // 共享画布销号：本层清空了；别的家族还在演的话画布不会被摘掉。
  immuneFxDropStage();
  immuneNextStartAt = 0;
  immuneFxMark(immuneFxLayer());
}

/* -------------------------------------------------- 共享画布登记（fx-layer-merge 票 01） */

/* 把本层的绘制口登记进 `fx-stage.js`（共享画布 + 唯一一条 rAF）。
 * 次序由 `fx-stage.js:FX_STAGE_ORDER` 决定（伤害 → 体力 → 免疫 → 墨字），不是登记的先后。
 * `typeof` 守卫与伤害 / 体力同口径：只加载本文件的探针里没有共享层，退回"没有可见画布"的降级。 */
if (typeof fxStageRegister === "function") {
  fxStageRegister("immune", {
    paint: immuneFxPaint,
    active: () => immunePlays.length > 0,
  });
}

"use strict";
/* ============================================================================
 * 特效共享画布（fx-layer-merge 票 01 / 用户 2026-12-04 第 5 轮）
 *
 * 伤害（`#t-damage-fx`）/ 体力（`#t-vital-fx`）/ 免疫（`#t-immune-fx`）/ 技能墨字
 * （`#t-skill-ink`）四层原来各挂
 * 一张铺满壳的 canvas、各跑一条 rAF：几层同时演就是几次全屏合成，白白多出来。这里把它们
 * 收成**一张** `#t-fx-stage` 里的 canvas 和**一条**循环：
 *
 * - 每个家族在**加载时** `fxStageRegister(name, {paint, active})` 登记；
 * - 开演 / 收尾各自 `fxStageAcquire()` / `fxStageRelease()`（引用计数：还有一层在演就不摘；
 *   全部空闲才清画布、摘节点、停循环——与合并前"闲置摘画布"同一口径）；
 * - **合成次序固定** = 合并前的 DOM 次序：伤害 → 体力 → 免疫 → 墨字（后画的在上）。次序住
 *   `FX_STAGE_ORDER` 这一张表，**不按注册顺序**：注册顺序是脚本清单顺序，谁以后在
 *   `fx-stage.js` 里多写一行 `register` 都不该改变画面。免疫排在墨字**之前**：技能名那层
 *   墨字压在免疫的整牌光效上仍要可读（immune-fx 票 03 的次序）。
 *
 * 各家族仍各管各的队列 / 计时器 / 离屏舞台 / 读数属性（`data-damage-fx*` 等一个字不动）；
 * 本文件不认识任何一家的内部状态，只认 `active()` 与 `paint(ctx, view, frame)`。
 * 回放页 / 首屏没有 `#t-fx-stage` ⇒ 一声不响（引用计数照记，只是没有画布可挂、也不会画画）。
 *
 * 读数（DevTools / 烟测）：层上 `data-fx-stage-live` = 引用计数（在演的家族数）、
 * `data-fx-stage-paint` = **最近一帧真的画了**的家族次序（逗号分隔；空 = 这一帧没人画）。
 * ========================================================================== */

/** 合成次序：**画在同一张画布上的先后**（后 = 在上）。这张表是唯一真源。 */
const FX_STAGE_ORDER = ["damage", "vital", "immune", "ink"];

/** 登记表：名字 → `{paint(ctx, view, frame), active()}`。取用一律走 `FX_STAGE_ORDER`，
 *  **不迭代**这个 Map（插入顺序 = 脚本顺序，那是别的因素，不该决定画面）。 */
const fxStageRegistry = new Map();

/** 引用计数：正在演的家族数（0..4）。>0 时画布挂着、循环在跑。 */
let fxStageRefs = 0;

/** 共享画布节点：惰性建、跨演出复用（引用归零时从 DOM 摘掉，节点留着下次再用）。 */
let fxStageCanvasNode = null;

/** 排着的那一帧（rAF id）；`null` = 循环没跑。 */
let fxStageFrameId = null;

/** 最近一帧真的画了的家族次序（读数）。 */
let fxStagePainted = [];

/** 层节点；回放页 / 首屏没有它 ⇒ 本文件整体静默。 */
function fxStageLayer() {
  return $("t-fx-stage");
}

/** 共享层在不在（墨字没有寿命计时器，靠 paint 推进 ⇒ 没有画布就不能开演，见 `skillInkFxPlay`）。 */
function fxStageAvailable() {
  return Boolean(fxStageLayer());
}

/** 登记一个家族的绘制口。同一名字重复登记 = 覆盖（脚本里只登记一次）。 */
function fxStageRegister(name, painter) {
  if (!name || !painter || typeof painter.paint !== "function") return;
  fxStageRegistry.set(String(name), painter);
}

/** 合成次序（纯读数）：合成次序的唯一真源是 `FX_STAGE_ORDER`，不是注册顺序。 */
function fxStageOrder() {
  return FX_STAGE_ORDER.slice();
}

/** 画布分辨率上限：与两层演出一致（1.25 倍；`damageFxDpr` / `vitalFxDpr` 的同一档）。
 *  这张是全屏画布，像素数按 dpr² 涨，1.25² ≈ 1.56 倍——柔边特效在这一档看不出区别。 */
function fxStageDpr() {
  const ratio = Number(window.devicePixelRatio);
  return Number.isFinite(ratio) && ratio > 0 ? Math.min(1.25, ratio) : 1;
}

/** 层的 CSS 尺寸（CSS px）；量不到就是 1×1（与各家族 `*FxView` 的兜底同口径）。 */
function fxStageView(layer) {
  const rect = layer && typeof layer.getBoundingClientRect === "function"
    ? layer.getBoundingClientRect()
    : null;
  return {
    width: Math.max(1, Math.round(Number(rect && rect.width) || 0)),
    height: Math.max(1, Math.round(Number(rect && rect.height) || 0)),
  };
}

/** 覆盖层那张**唯一**的 canvas：按层的大小定尺寸，**复用同一个节点**。
 *
 * 改尺寸会清空画布，故只在真的变了的时候写（每帧写一次 = 每帧一次全屏清 + 重排）。 */
function fxStageMountCanvas(layer, view) {
  if (!fxStageCanvasNode) fxStageCanvasNode = document.createElement("canvas");
  const canvas = fxStageCanvasNode;
  if (canvas.className !== "fx-stage-canvas") canvas.className = "fx-stage-canvas";
  const dpr = fxStageDpr();
  const deviceW = Math.round(view.width * dpr);
  const deviceH = Math.round(view.height * dpr);
  if (canvas.width !== deviceW || canvas.height !== deviceH) {
    canvas.width = deviceW;
    canvas.height = deviceH;
  }
  if (canvas.parentNode !== layer) layer.appendChild(canvas);
  return canvas;
}

/** 清可见画布并把它摘下来：共享层因此回到"空"（下一段演出重新挂回去，节点仍复用同一个）。 */
function fxStageClearCanvas() {
  const canvas = fxStageCanvasNode;
  if (!canvas) return;
  if (typeof canvas.getContext === "function") {
    const ctx = canvas.getContext("2d");
    if (ctx && ctx.clearRect) {
      if (ctx.setTransform) ctx.setTransform(1, 0, 0, 1, 0, 0);
      if (ctx.clearRect) ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
  }
  if (canvas.parentNode) canvas.parentNode.removeChild(canvas);
}

/** 层上的两个读数（DevTools / 烟测：画布像素不可断言，家族数与本帧次序可读）。 */
function fxStageMark() {
  const layer = fxStageLayer();
  if (!layer || !layer.setAttribute) return;
  layer.setAttribute("data-fx-stage-live", String(fxStageRefs));
  layer.setAttribute("data-fx-stage-paint", fxStagePainted.join(","));
}

/** **一帧**：清画布，再按 `FX_STAGE_ORDER` 把还在演的家族依次画上去。
 *
 * `frame` = rAF 的时间戳（`performance.now()` 同源；垫片只传时间戳、不跑真实时钟）。
 * 各家族自己的 `paint` 里读各自的钟（伤害 / 体力读 `stageNow()`，墨字读 rAF 时间戳 +
 * 它自己的起点），本文件不替它们算秒数。
 */
function fxStagePaint(frame) {
  const layer = fxStageLayer();
  const canvas = fxStageCanvasNode;
  if (!layer || !canvas || !fxStageRefs) return;
  const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
  if (!ctx) return;
  const view = fxStageView(layer);
  fxStageMountCanvas(layer, view);
  const dpr = fxStageDpr();
  if (ctx.setTransform) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, view.width, view.height);
  const painted = [];
  for (const name of FX_STAGE_ORDER) {
    const painter = fxStageRegistry.get(name);
    if (!painter || typeof painter.paint !== "function") continue;
    // `active` 缺省 = 永远参与（登记一个只画背景的家族时用）。
    if (typeof painter.active === "function" && !painter.active()) continue;
    painted.push(name);
    ctx.globalAlpha = 1;
    try {
      painter.paint(ctx, view, frame);
    } catch (error) {
      /* 一家画崩不带走另外两家，也不打断循环（装饰层不许把牌桌带走）。 */
    }
  }
  ctx.globalAlpha = 1;
  // 家族可能在 paint 里收尾（墨字没有计时器，摘场就发生在这一帧里）：引用归零时
  // `fxStageRelease` 已经把读数清空、画布也摘了，这里**不许**再把这一帧的次序写回去。
  if (fxStageRefs > 0) {
    fxStagePainted = painted;
    fxStageMark();
  }
}

/** 排下一帧（已在排队就什么都不做）。 */
function fxStageRequest() {
  if (fxStageFrameId !== null) return;
  const raf = window.requestAnimationFrame;
  if (typeof raf !== "function") return;
  fxStageFrameId = raf((timestamp) => {
    fxStageFrameId = null;
    fxStagePaint(timestamp);
    if (fxStageRefs > 0) fxStageRequest();
  });
}

/* 注：试过在伤害层加 30fps 门（用户 2026-12-04 第四轮"把帧率降低试试"），**撤回**——
 * 演出的音效是与画面同一个 `t` 逐帧喂的（`U-SFX-03a` / `U-SFX-03d` 两条契约断言：
 * tick 的 t 与 draw 的 t 必须逐个相等）。跳帧会让画与声脱钩，只能整条一起降，
 * 那就不是"降帧率"而是"改演出"了。**纹理那一半已降**（dpr 1.5 → 1.25，`fxStageDpr`）。
 * 合并后这条对共享循环同样成立：一条循环同时喂三家的 `t`，谁都不许按家族跳帧。 */

function fxStageStop() {
  if (fxStageFrameId === null) return;
  if (window.cancelAnimationFrame) window.cancelAnimationFrame(fxStageFrameId);
  fxStageFrameId = null;
}

/** 一层开演：引用计数 +1；0 → 1 时挂画布、起循环、**同步画第一帧**（与合并前
 *  `startXxxPlay` 末尾立刻 `renderXxxFrame(stageNow())` 同一个时刻）。 */
function fxStageAcquire() {
  fxStageRefs += 1;
  if (fxStageRefs === 1) {
    const layer = fxStageLayer();
    if (layer) {
      fxStageMountCanvas(layer, fxStageView(layer));
      fxStageRequest();
      fxStagePaint();
    }
  }
  fxStageMark();
}

/** 一层收尾：引用计数 -1；归零才清画布、摘节点、停循环（别的家族在演就不许摘）。 */
function fxStageRelease() {
  if (fxStageRefs > 0) fxStageRefs -= 1;
  if (fxStageRefs === 0) {
    fxStageStop();
    fxStageClearCanvas();
    fxStagePainted = [];
  }
  fxStageMark();
}

/** 开演之后立刻补一帧（新的一条已进在播表，这一帧才画得出它）。 */
function fxStagePaintNow() {
  if (fxStageRefs > 0) fxStagePaint();
}

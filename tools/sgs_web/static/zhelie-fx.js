/*
 * 魔境「鸷烈境」的**排播 + 画布生命周期**（mo-guanyu 票 05 / 作者交接单 2026-12-15）
 *
 * 画面在 `fx-zhiliejing.js`（`SgsZhiliejingFX`，作者定稿的流墨版 V4，**原样移入**，零依赖）。
 * 本文件只做宿主那一半：V4 的 `create()` 只返回 `{draw, timing}`，画布 / 清屏 / 缩放 / 计时 /
 * 低帧率补帧都由这里管。`timing` 是入境后经过的秒数：
 *   0 → 2.00 吞没 · 2.75 收势 · 3.00 直刀 · 3.075 单次屏闪 · 3.15 冲击波 · 5.15 放记录 ·
 *   7.25 之后整条时间线就是常驻（不再重复开场）。
 *
 *   ① **判据**：谁在鸷烈境里。事实 = 服务端投影的武将块标签 `hero_tags` 里的**魔境统一
 *      标签** `{tag: "realm", realm_id, realm_order}`（`projection._realm_badge`，mo-realm 票 02
 *      起 `in_realm` / `zhelie` 两条旧 tag 并成这一条）——鸷烈境的魔境 id 是
 *      `hero.mo_guanyu.zhelie`（SGS 侧拼 `zhelie`，画面的导出名拼 `SgsZhiliejingFX`，两处拼写
 *      都保留）。旧写法 `{tag: "zhelie"}` / 字符串 `"zhelie"` 也认（交接单 §2 的兼容口径）。
 *      每次 `renderTable` 之后 `zhelieFxSync()` 按**座位集合的前后差**判断：
 *        - 首次同步（打开页面 / 重连 / 读档时已经在境内）：只建基线，直接进
 *          `fx.timing.ambient` 常驻，不补一场爆发；
 *        - 同局某座位从无变有：以那个座位为中心，从 0 秒播一次（失去手牌 / 濒死两条入境路径
 *          都落到这里）；
 *        - 一直在境内：沿用原实例与起点，不重新起刀、不屏闪；
 *        - 退境 / 拥有者阵亡：立刻丢掉那一段（**回放等待随记录一起放掉**），收掉那一段的牌沿；
 *          最后一人退境时画布整个摘掉；再次入境可重新播放；
 *        - 换局 / 离桌 / 重建基线：`clearZhelieFx()` 清画布、帧回调、等待与座位记录。
 *      缺少有效快照（没有 `snapshot`）时保留原基线，什么都不动。
 *
 *   ② **画面宿主**：一张铺满牌桌壳的透明 canvas（`pointer-events: none`）。每次画之前按层的
 *      CSS 尺寸 × 有效 DPR（**上限 1**，同幽思境的 `REALM_PLAY_DPR_CAP`）设像素宽高，自己清屏、
 *      设变换，再 `fx.draw(ctx, {width, height}, {x, y, width, height}, t)`。`block` 是武将块
 *      **相对本层左上角**的 CSS 矩形（`rectOf` 量真实牌桌位置，自己 / 对手 / 缩放重排都跟着走）。
 *      入境时画布住 `#t-zhelie-fx`（`.zhelie-fx-layer`，z 22，与幽思境入境层同档）；它的时间线
 *      走到 `ambient` 后**同一张画布**挪进 `#t-zhelie-veil`（`.zhelie-veil-layer`，z 21，状态层），
 *      时间继续递增——V4 的一条时间线已经包含常驻，不另起循环、不重播开场。
 *      **常驻单槽**（mo-realm spec §2.1 / Q2 / Q18）：全屏常驻画面全局同一时刻只显示一份——
 *      所有存活座位的魔境里 `realm_order` 最大的那一份（与 `realm-fx.js:realmLatestOf` 同一
 *      口径）。最新的是鸷烈境 ⇒ 画 `#t-zhelie-veil`；**更新**的是别的魔境（今天 = 幽思境）⇒
 *      鸷烈境常驻整层不画（画布摘掉、帧循环停，记录与时间线保留）；它再成为最新时按原时间线
 *      继续。入境一次性演出**不受**单槽限制（仍按座位进入事件播完，开场期间即使被反超也播
 *      到 `ambient`）。
 *      **常驻透明度**：时间线进入 `ambient` 后整张画布按 `AMBIENT_OPACITY`（0.5）合成——V4
 *      常驻层的四边墨气 / 牌沿呼吸 / 血雪整体降到一半，避免遮挡牌桌信息；开场保持 1.0。
 *      **多位拥有者**：只有最近入境的那一位画完整画面（全屏墨边 / 血雪只出现一份），其余人
 *      各自裁剪到武将块附近再画同一份（各牌沿单独处理）——不把多张完整画面叠亮。
 *      入境前量不到武将块 ⇒ 跳过这次爆发（按 `ambient` 起，布局恢复后自然显示常驻），绝不
 *      在屏幕中心补一刀。绘制抛错 ⇒ 清掉这一帧并释放那一条的等待。
 *
 *   ③ **节奏**：只留一条 rAF。有记录还在开场时逐帧画；全部进入常驻后约每 48ms 画一次；
 *      页面隐藏时停绘（`visibilitychange` 再起）；没有记录就释放帧回调。低帧率补帧照原型
 *      `frame()` 的三行：跨过吞没（2.00）、出刀（3.00）与短闪（3.075）时各保留一次关键画面
 *      （闪用 `flash + 0.010`）；后台恢复 / 跳播（帧间隔 > 0.25s）直接跳到真实时刻，已过期的
 *      闪光不补。`prefers-reduced-motion: reduce` 时不播开场（直接常驻、只画同步时的一帧），
 *      并给画面库 `flash: 0`——那只关掉库里的屏闪那半。
 *
 *   ④ **时停**：登记 `registerPlaybackHold("zhelie", zhelieFxPlaybackHold)`（**独立名字**，不
 *      覆盖幽思境的 `realm`）。窗口 = 这一段自己的 `timing.edge`（5150ms；回放等待与画面时长
 *      分开管理）；常驻 / 重连 / 跳过 / 中止都不占等待，退境或清场立刻释放。飘雪收尾与后续
 *      记录并行。不改幽思境的 `realm_fx_total` / `realm_fx_hold`，也不调 `realmSfxPlay` /
 *      不额外合成音效（入境墨字与语音仍走 `hero.mo_guanyu.zhelie_enter` 的既有通道）。
 *
 * 依赖方向单向（全部**调用时**解析）：`effects.js` 的 `rectOf` / `heroBlockFor`、
 * `table.js:tableViewForRender`、`session.js` 的 `stageNow` / `registerPlaybackHold`、画面模块
 * `SgsZhiliejingFX`（`fx-zhiliejing.js` 先于本文件加载）。三个反向钩子由调用方显式调：
 *
 *   table.js:renderTable   → zhelieFxSync()    比每个座位的鸷烈境（与 realmFxSync 相邻）
 *   session.js:commitView  → clearZhelieFx()   换局清场（在播 / 画布 / 基线一起清）
 *   core.js:show           → clearZhelieFx()   离桌清场（切走牌桌页）
 *   session.js 的回放闸门 ← zhelieFxPlaybackHold()（登记在 `zhelie` 名下）
 */
"use strict";

(function (global) {
  /** 鸷烈境的魔境 id（SGS 侧 `hero_mo_guanyu.py` / `projection.py` 的 `MO_ZHELIE`）。 */
  var ZHELIE_REALM_ID = "hero.mo_guanyu.zhelie";
  /** 统一魔境标签（mo-realm 票 02 起）。 */
  var REALM_TAG = "realm";
  /** 旧标签拼写（mo-realm 票 02 之前的投影 / 交接单 §2）——只作兼容读法。 */
  var LEGACY_TAG = "zhelie";
  var FX_LAYER_ID = "t-zhelie-fx";
  var VEIL_LAYER_ID = "t-zhelie-veil";

  /** 常驻的重画节拍：约 48–50ms 一次（与原型 `frame()` 的 `now - lastDraw >= 48` 同值）。 */
  var AMBIENT_PAINT_MS = 48;
  /** 常驻整层的合成透明度（用户 2026-12-16 报障：常驻太实，遮挡牌桌信息）。
   *  只作用于 `ambient` 之后的画面（开场保持 1.0）；要再淡一点改这一个数。 */
  var AMBIENT_OPACITY = 0.5;
  /** 单帧最长推进 0.10s（原型 `Math.min(.10, …)`）。 */
  var MAX_FRAME_SEC = 0.10;
  /** 帧间隔超过它 = 后台恢复 / 跳播：直接跳到真实时刻（不补已过期的闪光）。 */
  var SKIP_FRAME_SEC = 0.25;
  /** 演出 DPR 上限 1（同 `realm-fx.js` 的 `REALM_PLAY_DPR_CAP`）。 */
  var DPR_CAP = 1;
  /** 原型的低帧率补帧三行（`frame()` 里逐字同值）：跨过吞没 / 出刀 / 短闪时各留一帧。 */
  var ENGULF_SLIP = 0.033;
  var CUT_SLIP = 0.03;
  var CUT_KEEP = 0.012;
  var FLASH_SLIP = 0.022;
  var FLASH_KEEP = 0.010;

  /** 在播记录：`{seat, fx, timing, startedAt, sec, lastAt, holdMs}`。
   *  `sec` = 这一条自己的时间线秒数；`holdMs` = 这条记录要占住的回放等待（0 = 不占）。 */
  var zhelieRecords = [];
  /** 基线：上一次同步时在鸷烈境的座位（`{}` = 没有；`null` = 还没建档）。 */
  var zhelieSeen = null;
  var zhelieCanvas = null;
  var zhelieFrame = null;
  var zhelieLastPaint = -1e9;
  var zhelieLayerId = null;
  /** 常驻单槽：此刻全屏常驻画面是不是归鸷烈境（最近入境的魔境是不是它）。 */
  var zhelieSlotLatest = false;
  /** 读数（不参与任何判断，只给静态用例 / 排障）。 */
  var zhelieStats = { entered: 0, started: 0, ambient: 0, dropped: 0, failed: 0 };

  function zhelieNow() {
    if (typeof stageNow === "function") return Number(stageNow()) || 0;
    return Date.now();
  }

  function zhelieNode(id) {
    if (typeof $ !== "function") return null;
    var node = $(id);
    return node && node.classList ? node : null;
  }

  function zhelieFxLayer() { return zhelieNode(FX_LAYER_ID); }
  function zhelieVeilLayer() { return zhelieNode(VEIL_LAYER_ID); }

  /** 画面模块（未加载 ⇒ `null`；调用时解析）。 */
  function zhelieVisual() {
    var visual = global.SgsZhiliejingFX;
    return visual && typeof visual.create === "function" ? visual : null;
  }

  /** 设备像素比（上限 1）：与幽思境的 `realmPlayDpr` 同一口径。 */
  function zhelieDpr() {
    var ratio = Number(global.devicePixelRatio);
    if (!(ratio > 0)) ratio = 1;
    return Math.min(DPR_CAP, ratio);
  }

  /** 项目「减弱动效」设置（CSS 的 `prefers-reduced-motion` 同一条判据）。 */
  function zhelieReducedMotion() {
    if (typeof global.matchMedia !== "function") return false;
    try {
      return !!global.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (error) {
      return false;
    }
  }

  /** 牌桌页看不见了（离桌 / 切页）——同 `session.js:tableIsVisible` 的那一半判据。 */
  function zhelieTableHidden() {
    if (typeof $ !== "function") return false;
    var table = $("view-table");
    return !!(table && table.hidden);
  }

  /* ---------------------------------------------------------- 判据 ---- */
  /** 一条标签是不是「鸷烈境」：统一魔境标签按 `realm_id` 认；旧 `zhelie` 标签 / 字符串兼容。 */
  function zhelieTagMatches(tag) {
    if (!tag) return false;
    if (typeof tag === "string") return tag === LEGACY_TAG;
    if (typeof tag !== "object") return false;
    if (tag.tag === LEGACY_TAG) return true;
    if (tag.tag !== REALM_TAG) return false;
    if (tag.realm_id === null || tag.realm_id === undefined) return false;
    return String(tag.realm_id) === ZHELIE_REALM_ID;
  }

  /** 一个座位此刻在不在鸷烈境里（只读 `hero_tags`）。 */
  function seatInZhelie(player) {
    var tags = player && player.hero_tags;
    if (!tags || !tags.length) return false;
    for (var i = 0; i < tags.length; i++) {
      if (zhelieTagMatches(tags[i])) return true;
    }
    return false;
  }

  /** 视图里在鸷烈境的存活座位（升序）。纯函数：不读基线、不写任何东西。 */
  function zhelieSeatsOf(view) {
    var out = [];
    var players = view && view.snapshot ? view.snapshot.players || [] : [];
    for (var i = 0; i < players.length; i++) {
      var player = players[i];
      if (!player) continue;
      if (player.alive === false) continue;
      if (!seatInZhelie(player)) continue;
      var seat = Number(player.seat);
      if (!isFinite(seat)) continue;
      out.push(seat);
    }
    out.sort(function (a, b) { return a - b; });
    return out;
  }

  /**
   * 常驻单槽此刻归不归鸷烈境（mo-realm spec §2.1 / Q2）：所有存活座位的魔境里取
   * `realm_order` 最大的那一份（同序取座位小的，与 `realm-fx.js:realmLatestOf` 同一口径）。
   * 没有统一魔境标签、只有旧 `zhelie` 标签 / 字符串时按旧口径算它在境内。纯函数。 */
  function zhelieLatestIsZhelie(view) {
    var players = view && view.snapshot ? view.snapshot.players || [] : [];
    var best = null;
    var legacy = false;
    for (var i = 0; i < players.length; i++) {
      var player = players[i];
      if (!player) continue;
      if (player.alive === false) continue;
      var tags = player.hero_tags || [];
      var seat = Number(player.seat);
      if (!isFinite(seat)) continue;
      for (var j = 0; j < tags.length; j++) {
        var tag = tags[j];
        if (!tag) continue;
        if (typeof tag === "string") {
          if (tag === LEGACY_TAG) legacy = true;
          continue;
        }
        if (typeof tag !== "object") continue;
        if (tag.tag === LEGACY_TAG) { legacy = true; continue; }
        if (tag.tag !== REALM_TAG) continue;
        if (tag.realm_id === null || tag.realm_id === undefined) continue;
        var id = String(tag.realm_id);
        if (!id) continue;
        var order = Number(tag.realm_order) || 0;
        if (!best || order > best.order || (order === best.order && seat < best.seat)) {
          best = { id: id, order: order, seat: seat };
        }
      }
    }
    if (best) return best.id === ZHELIE_REALM_ID;
    return legacy;
  }

  /* ------------------------------------------------------ 画布与记录 ---- */
  function zhelieRecord(seat) {
    for (var i = 0; i < zhelieRecords.length; i++) {
      if (zhelieRecords[i].seat === seat) return zhelieRecords[i];
    }
    return null;
  }

  function zhelieCanvasContext() {
    if (!zhelieCanvas) return null;
    if (typeof zhelieCanvas.getContext !== "function") return null;
    return zhelieCanvas.getContext("2d") || null;
  }

  /** 武将块在**本层坐标**里的矩形（`{x, y, width, height}`）；量不到 ⇒ `null`。 */
  function zhelieBlockOf(seat, layerRect) {
    if (typeof heroBlockFor !== "function" || typeof rectOf !== "function") return null;
    var node = heroBlockFor(seat);
    if (!node) return null;
    var rect = rectOf(node);
    if (!rect || !(rect.width > 0) || !(rect.height > 0)) return null;
    return {
      x: rect.left - layerRect.left,
      y: rect.top - layerRect.top,
      width: rect.width,
      height: rect.height
    };
  }

  /** 把画布挂进层（已有就是挪过去——`appendChild` 会搬节点，不会多出一张）。 */
  function zhelieEnsureCanvas(layer) {
    if (!layer || typeof document === "undefined" || !document.createElement) return null;
    if (!zhelieCanvas) {
      var canvas = document.createElement("canvas");
      canvas.className = "zhelie-canvas";
      zhelieCanvas = canvas;
    }
    if (zhelieCanvas.parentNode !== layer && typeof layer.appendChild === "function") {
      layer.appendChild(zhelieCanvas);
    }
    zhelieLayerId = layer.id || zhelieLayerId;
    return zhelieCanvas;
  }

  /** 清屏（不摘节点）。 */
  function zhelieClearCanvas() {
    var ctx = zhelieCanvasContext();
    if (!ctx || !zhelieCanvas) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, zhelieCanvas.width, zhelieCanvas.height);
  }

  function zhelieRemoveCanvas() {
    if (zhelieCanvas && zhelieCanvas.parentNode) {
      zhelieCanvas.parentNode.removeChild(zhelieCanvas);
    }
    zhelieCanvas = null;
    zhelieLayerId = null;
  }

  /** 释放画布 + 帧回调（记录已空）。 */
  function zhelieReleaseCanvas() {
    zhelieStopFrame();
    zhelieRemoveCanvas();
    zhelieMarkLayers("", "");
  }

  /* --------------------------------------------------------- 帧循环 ---- */
  function zhelieStartFrame() {
    if (zhelieFrame !== null) return;
    if (typeof global.requestAnimationFrame !== "function") return;
    if (typeof document !== "undefined" && document && document.hidden) return;
    /* 减弱动效：不跑循环（同步那一刻画一帧就够）。 */
    if (zhelieReducedMotion()) return;
    zhelieFrame = global.requestAnimationFrame(zhelieTick);
  }

  function zhelieStopFrame() {
    if (zhelieFrame === null) return;
    if (typeof global.cancelAnimationFrame === "function") global.cancelAnimationFrame(zhelieFrame);
    zhelieFrame = null;
  }

  function zhelieHasOpening() {
    for (var i = 0; i < zhelieRecords.length; i++) {
      if (zhelieRecords[i].sec < Number(zhelieRecords[i].timing.ambient)) return true;
    }
    return false;
  }

  /** 还需要帧循环吗：有开场在播，或者常驻单槽此刻归鸷烈境。 */
  function zhelieNeedsFrame() {
    if (!zhelieRecords.length) return false;
    return zhelieHasOpening() || zhelieSlotLatest;
  }

  function zhelieTick() {
    zhelieFrame = null;
    if (!zhelieRecords.length) return;
    /* 页面隐藏时停绘（`visibilitychange` 回来再起）。 */
    if (typeof document !== "undefined" && document && document.hidden) return;
    /* 离桌（牌桌页被切走）也清场——`core.js:show()` 另有显式调用，这里兜住别处藏页。 */
    if (zhelieTableHidden()) { clearZhelieFx(); return; }
    /* 开场播完、常驻单槽又被更晚的魔境接走 ⇒ 画布摘掉、记录留着等回落。 */
    if (!zhelieNeedsFrame()) { zhelieReleaseCanvas(); return; }
    var now = zhelieNow();
    if (zhelieHasOpening() || now - zhelieLastPaint >= AMBIENT_PAINT_MS) {
      zhelieLastPaint = now;
      zheliePaint(now);
    }
    /* 这一帧画完刚好进入 ambient，而常驻单槽不归鸷烈境 ⇒ 立刻摘画布（记录留着等回落）。 */
    if (zhelieNeedsFrame()) zhelieStartFrame();
    else zhelieReleaseCanvas();
  }

  /** 把一条记录的时间线推进到 `now`：低帧率补帧三行 + 大间隔直接跳。 */
  function zhelieAdvance(record, now) {
    var raw = (now - record.lastAt) / 1000;
    record.lastAt = now;
    if (!(raw > 0)) return;
    var timing = record.timing;
    var t = record.sec, next;
    if (raw > SKIP_FRAME_SEC) {
      /* 后台恢复 / 跳播：直接到真实时刻；已过期的吞没 / 出刀 / 闪光一律不补。 */
      next = t + raw;
    } else {
      next = t + Math.min(MAX_FRAME_SEC, raw);
      /* 原型的低帧率补帧：跨过关键画面时各保留一帧（尤其是 `flash + 0.010`）。 */
      if (t < timing.engulf && next >= timing.engulf + ENGULF_SLIP) next = timing.engulf;
      if (t < timing.cut && next >= timing.cut + CUT_SLIP) next = timing.cut + CUT_KEEP;
      if (t < timing.flash && next > timing.flash + FLASH_SLIP) next = timing.flash + FLASH_KEEP;
    }
    record.sec = next;
  }

  /** 读数（`data-zhelie-fx` / `data-zhelie-veil`）：值变了才写。 */
  function zhelieMarkLayers(fxValue, veilValue) {
    var fxLayer = zhelieFxLayer();
    if (fxLayer && typeof fxLayer.setAttribute === "function") {
      if (typeof fxLayer.getAttribute !== "function" || fxLayer.getAttribute("data-zhelie-fx") !== fxValue) {
        fxLayer.setAttribute("data-zhelie-fx", fxValue);
      }
    }
    var veilLayer = zhelieVeilLayer();
    if (veilLayer && typeof veilLayer.setAttribute === "function") {
      if (typeof veilLayer.getAttribute !== "function"
        || veilLayer.getAttribute("data-zhelie-veil") !== veilValue) {
        veilLayer.setAttribute("data-zhelie-veil", veilValue);
      }
    }
  }

  /** 画一帧：推进每条时间线。常驻单槽归鸷烈境时才画常驻记录；开场记录始终画（不受单槽限制）。
   *  完整画面只画一份（最近入境的），其余裁剪到各自武将块附近。 */
  function zheliePaint(now) {
    if (!zhelieRecords.length) return;
    var opening = zhelieHasOpening();
    var showAmbient = zhelieSlotLatest;
    var drawn = [];
    for (var d = 0; d < zhelieRecords.length; d++) {
      var item = zhelieRecords[d];
      if (item.sec < Number(item.timing.ambient) || showAmbient) drawn.push(item);
    }
    if (!drawn.length) { zhelieReleaseCanvas(); return; }
    var layer = zhelieNode(opening ? FX_LAYER_ID : VEIL_LAYER_ID);
    if (!layer || typeof rectOf !== "function") return;
    var area = rectOf(layer);
    if (!area || !(area.width > 0) || !(area.height > 0)) { zhelieClearCanvas(); return; }
    var canvas = zhelieEnsureCanvas(layer);
    if (!canvas) return;
    var ctx = canvas.getContext ? canvas.getContext("2d") : null;
    if (!ctx) return;
    /* 常驻整层降透明度（开场保持 1.0）——用户 2026-12-16 报障：常驻太实、遮挡牌桌信息。 */
    if (canvas.style) canvas.style.opacity = opening ? "1" : String(AMBIENT_OPACITY);
    var dpr = zhelieDpr();
    var width = Math.max(1, Math.round(area.width * dpr));
    var height = Math.max(1, Math.round(area.height * dpr));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (var i = 0; i < zhelieRecords.length; i++) zhelieAdvance(zhelieRecords[i], now);
    /* 主画面 = 最近入境的那一条（同时刻取座位小的，纯确定性）——只在要画的记录里挑。 */
    var primary = null;
    for (var p = 0; p < drawn.length; p++) {
      var candidate = drawn[p];
      if (!primary || candidate.startedAt > primary.startedAt
        || (candidate.startedAt === primary.startedAt && candidate.seat < primary.seat)) {
        primary = candidate;
      }
    }
    ctx.setTransform(canvas.width / area.width, 0, 0, canvas.height / area.height, 0, 0);
    var view = { width: area.width, height: area.height };
    var failed = null;
    var painted = 0;
    try {
      /* 先画从属（裁剪），再画主画面：全屏墨边 / 血雪只出现一份，后画的暗场盖住前者。 */
      for (var pass = 0; pass < 2 && !failed; pass++) {
        for (var r = 0; r < drawn.length; r++) {
          var record = drawn[r];
          var isPrimary = record === primary;
          if ((pass === 0) === isPrimary) continue;
          var block = zhelieBlockOf(record.seat, area);
          if (!block) continue;
          try {
            if (isPrimary) {
              record.fx.draw(ctx, view, block, record.sec);
            } else {
              /* 只留这张牌自己的牌沿：裁到武将块外扩一圈（V4 的牌沿墨带最大约 1/3 边长）。 */
              var pad = Math.max(block.width, block.height) * 0.5;
              ctx.save();
              try {
                ctx.beginPath();
                ctx.rect(block.x - pad, block.y - pad, block.width + pad * 2, block.height + pad * 2);
                ctx.clip();
                record.fx.draw(ctx, view, block, record.sec);
              } finally {
                ctx.restore();
              }
            }
            painted++;
          } catch (error) {
            failed = record;
            if (typeof console !== "undefined" && console.warn) {
              console.warn("zhelie-fx draw failed", error);
            }
          }
        }
      }
    } catch (error) {
      failed = primary;
      if (typeof console !== "undefined" && console.warn) {
        console.warn("zhelie-fx frame failed", error);
      }
    }
    if (failed) {
      /* 抛错：清掉这一帧的残迹、放掉那条记录的等待；其余记录下一帧照常重画。 */
      zhelieClearCanvas();
      zhelieFailRecord(failed);
      return;
    }
    zhelieMarkLayers(opening ? "play" : "", opening || !painted ? "" : "on");
  }

  /* ------------------------------------------------------ 记录生命周期 ---- */
  /**
   * 开一条记录。`fromAmbient` = 直接从常驻起（首次同步 / 重连 / 量不到牌 / 减弱动效）；
   * 否则从 0 秒起并占住 `timing.edge` 的回放等待。
   */
  function zhelieStart(seat, fromAmbient, now) {
    var existing = zhelieRecord(seat);
    if (existing) return existing;
    var visual = zhelieVisual();
    if (!visual) return null;
    var reduced = zhelieReducedMotion();
    var fx;
    try {
      fx = visual.create({ flash: reduced ? 0 : 1 });
    } catch (error) {
      return null;
    }
    if (!fx || typeof fx.draw !== "function" || !fx.timing) return null;
    var timing = fx.timing;
    var ambient = Number(timing.ambient) || 0;
    var startAmbient = fromAmbient || reduced;
    var record = {
      seat: seat,
      fx: fx,
      timing: timing,
      startedAt: now,
      sec: startAmbient ? ambient : 0,
      lastAt: now,
      holdMs: startAmbient ? 0 : Math.max(0, Number(timing.edge) || 0) * 1000
    };
    zhelieRecords.push(record);
    zhelieStats.entered++;
    if (startAmbient) zhelieStats.ambient++; else zhelieStats.started++;
    return record;
  }

  /** 丢掉一条记录（退境 / 阵亡 / 绘制异常）：等待随之释放；空了就摘画布、停循环。 */
  function zhelieDropSeat(seat) {
    var changed = false;
    for (var i = zhelieRecords.length - 1; i >= 0; i--) {
      if (zhelieRecords[i].seat !== seat) continue;
      zhelieRecords.splice(i, 1);
      zhelieStats.dropped++;
      changed = true;
    }
    if (changed && !zhelieRecords.length) zhelieReleaseCanvas();
    return changed;
  }

  function zhelieFailRecord(record) {
    var seat = record && record.seat;
    var changed = false;
    for (var i = zhelieRecords.length - 1; i >= 0; i--) {
      if (zhelieRecords[i] !== record) continue;
      zhelieRecords.splice(i, 1);
      zhelieStats.failed++;
      changed = true;
    }
    if (changed && !zhelieRecords.length) zhelieReleaseCanvas();
    if (seat !== undefined && typeof console !== "undefined" && console.warn) {
      console.warn("zhelie-fx dropped seat", seat);
    }
  }

  /* ------------------------------------------------------ 对外同步入口 ---- */
  /**
   * 每一次 `renderTable` 之后由 `table.js` 调（与 `realmFxSync` 相邻）：比一次每个座位在不在
   * 鸷烈境。首次同步只建档（已经在境内 ⇒ 直接常驻）；新入境从 0 秒起；退境 / 阵亡立刻收。
   */
  function zhelieFxSync() {
    var view = typeof tableViewForRender === "function" ? tableViewForRender() : null;
    /* 缺少有效快照：保留原基线，什么都不动。 */
    if (!view || !view.snapshot) return;
    var seats = zhelieSeatsOf(view);
    var next = {};
    for (var i = 0; i < seats.length; i++) next[seats[i]] = true;
    var first = zhelieSeen === null;
    var entered = [], left = [];
    if (!first) {
      for (var a = 0; a < seats.length; a++) {
        if (!zhelieSeen[seats[a]]) entered.push(seats[a]);
      }
      for (var key in zhelieSeen) {
        if (Object.prototype.hasOwnProperty.call(zhelieSeen, key) && !next[key]) left.push(Number(key));
      }
    }
    zhelieSeen = next;
    var now = zhelieNow();
    /* 常驻单槽归属（mo-realm Q2）：更晚入境的是别的魔境 ⇒ 鸷烈境常驻整层不画，等回落。 */
    var slotNow = zhelieLatestIsZhelie(view);
    var slotChanged = slotNow !== zhelieSlotLatest;
    zhelieSlotLatest = slotNow;
    var changed = false;
    for (var b = 0; b < left.length; b++) {
      if (zhelieDropSeat(left[b])) changed = true;
    }
    /* 入境前先量一次武将块：量不到就跳过这次爆发（按常驻起，布局恢复后自然显示常驻）。 */
    var host = zhelieNode(FX_LAYER_ID) || zhelieNode(VEIL_LAYER_ID);
    var hostRect = host && typeof rectOf === "function" ? rectOf(host) : null;
    var measurable = !!(hostRect && hostRect.width > 0 && hostRect.height > 0);
    var starts = first ? seats : entered;
    for (var c = 0; c < starts.length; c++) {
      var seat = starts[c];
      if (zhelieRecord(seat)) continue;
      var silent = first;
      if (!silent && (!measurable || !zhelieBlockOf(seat, hostRect))) silent = true;
      if (zhelieStart(seat, silent, now)) changed = true;
    }
    if (!zhelieRecords.length) { zhelieReleaseCanvas(); return; }
    /* 常驻单槽不归鸷烈境、且没有开场在播 ⇒ 整层不画（记录保留，等回落时再画）。 */
    if (!zhelieNeedsFrame()) { zhelieReleaseCanvas(); return; }
    if (!zhelieReducedMotion()) zhelieStartFrame();
    /* 有变化（或单槽归属变了）就立刻画一帧；常驻的节拍随后由 rAF 管。 */
    if (changed || slotChanged) {
      zhelieLastPaint = now;
      zheliePaint(now);
    }
  }

  /** 换局 / 离桌 / 重建基线：画布、帧回调、等待、座位记录与基线一起清。 */
  function clearZhelieFx() {
    zhelieStopFrame();
    zhelieRecords = [];
    zhelieSeen = null;
    zhelieSlotLatest = false;
    zhelieRemoveCanvas();
    zhelieLastPaint = -1e9;
    zhelieStats = { entered: 0, started: 0, ambient: 0, dropped: 0, failed: 0 };
    zhelieMarkLayers("", "");
  }

  /** 回放闸门（只读）：入境开场的等待窗口内返回原因串，其余时候 `""`。
   *  窗口 = 这一段从 0 秒起后 `timing.edge`（5150ms）内；常驻 / 重连 / 跳过不占。 */
  function zhelieFxPlaybackHold() {
    if (!zhelieRecords.length) return "";
    var now = zhelieNow();
    for (var i = 0; i < zhelieRecords.length; i++) {
      var record = zhelieRecords[i];
      if (!(record.holdMs > 0)) continue;
      if (now - record.startedAt < record.holdMs) return "zhelie";
    }
    return "";
  }

  function zhelieFxState() {
    var opening = 0;
    var holding = 0;
    var now = zhelieNow();
    for (var i = 0; i < zhelieRecords.length; i++) {
      var record = zhelieRecords[i];
      if (record.sec < Number(record.timing.ambient)) opening++;
      if (record.holdMs > 0 && now - record.startedAt < record.holdMs) holding++;
    }
    return {
      plays: zhelieRecords.length,
      seats: zhelieRecords.map(function (record) { return record.seat; }),
      opening: opening,
      ambient: zhelieRecords.length - opening,
      holding: holding,
      /* 常驻单槽此刻是不是归鸷烈境（false ⇒ 常驻层被更晚的魔境接走，画布已摘）。 */
      visible: zhelieSlotLatest,
      canvas: Boolean(zhelieCanvas),
      layer: zhelieLayerId,
      entered: zhelieStats.entered,
      started: zhelieStats.started,
      ambientStarts: zhelieStats.ambient,
      dropped: zhelieStats.dropped,
      failed: zhelieStats.failed
    };
  }

  global.zhelieFxSync = zhelieFxSync;
  global.clearZhelieFx = clearZhelieFx;
  global.zhelieFxPlaybackHold = zhelieFxPlaybackHold;
  global.zhelieFxState = zhelieFxState;
  global.seatInZhelie = seatInZhelie;
  global.zhelieSeatsOf = zhelieSeatsOf;

  if (typeof registerPlaybackHold === "function") {
    registerPlaybackHold("zhelie", zhelieFxPlaybackHold);
  }

  /* 页面隐藏时停绘、回来重新起循环（时间线在下一帧按大间隔直接跳到真实时刻）。 */
  if (typeof document !== "undefined" && document && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", function () {
      if (!zhelieRecords.length) return;
      if (document.hidden) { zhelieStopFrame(); return; }
      if (!zhelieNeedsFrame()) return;
      zhelieLastPaint = -1e9;
      zhelieStartFrame();
    });
  }
})(typeof window !== "undefined" ? window : this);

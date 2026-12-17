/*
 * 魔境「幽思境」开启的全屏演出 —— **排播 / 画布生命周期 / 常驻魔气**
 *
 * 画面在 `fx-realm.js`（`SgsRealmFX`：一次性演出 + 常驻魔气两个出口），声音在
 * `sfx-realm.js`（`SgsRealmSfx`）。本文件只做三件事：
 *
 *   ① **判据**：谁在哪个魔境里。事实 = 服务端投影的武将块标签 `hero_tags` 里的**统一魔境
 *      标签** `{tag: "realm", realm_id, realm_order}`（`projection._realm_badge`，mo-realm
 *      票 02 起 `in_realm` / `zhelie` 两条旧 tag 并成这一条），**不是**技能语音事件。
 *      「幽思境」那条 `skill_event` 有两处来源——入境（式微累计满七张♣）与**回合末收益**
 *      （魔境效果的 `TURN_END` 钩子）——两者载荷完全同形（都是 `ink: false`），拿它当判据
 *      会在"回合末捞回牌"时也炸一次全屏。标签才是入境那一刻的**唯一真身**。
 *
 *      **常驻层是全局单槽**（mo-realm 票 05 / spec §2.1 / Q2）：所有仍在生效的魔境（存活
 *      座位上的 `realm` 标签）里取**入境序号 `realm_order` 最大**的那一份——它有画面（本表
 *      只有幽思境）就画它；没有画面（鸷烈境走自己的 `zhelie-fx.js` + 两层，mo-guanyu 票 05；
 *      不进本表）就**不挂 veil**，即使更早入境的座位还挂着幽思境（Q18）。它结束 / 被替换 /
 *      有更晚入境的魔境出现 ⇒ 重新算一份；它退出后若仍有幽思境在生效 ⇒ 把幽思境的 veil
 *      **重新画出来**。**魔境 id → 画面模块**只有一张表 `REALM_VISUALS`（当前只有幽思境）；
 *      不新增素材框架。
 *
 *      **入境一次性特效独立**、不受常驻单槽限制：按座位「进入某魔境」的事件触发（同一座位
 *      从 A 直接换成 B 也算进 B，不是没变化），没有画面的魔境不播。
 *
 *      判据的取法 = **前后两次重绘比一次每个座位的魔境**：`hero_tags` 是玩家级显示事实
 *      （`PAYLOAD_KEYS` 的 `("player", "hero_tags")`，每步采样），回放走到产生它的那条记录
 *      时 live view 里就已经变了 ⇒ 演出与「式微」墨字 / 语音同一拍出现，不用等整批提交。
 *      **首次同步只建档、不补演**：断线重连 / 打开一个已经在境里的对局，不该补一场爆发。
 *
 *   ② **排播**：`#t-realm-fx` 里一条演出一张 canvas，到 `realm_fx_total` 摘；同时上限 1
 *      （入境是"世界级"演出，新的一条顶掉旧的一条，不排队）。
 *
 *   ③ **常驻魔气**：`#t-realm-veil` 一张循环 canvas —— 当前常驻魔境（入境序最大的那份）有
 *      画面就挂着；它被替换 / 结束且没有下一份有画面的魔境就淡出（420ms 的节点透明度过渡）。
 *      它是"魔境开启的常驻状态"那一半，与一次性演出各走各的。
 *
 * 时停：**有**，窗口 = `anim.ini` 的 `realm_fx_hold`（缺省 3200ms，覆盖"生雾 → 吞没 →
 * 停顿 → 爆发"这四拍，然后放手让记录流继续，墨梅在手边飘零）。判据只读、会自然清空。
 * 改 `realm_fx_hold = 0` 就是不冻。
 *
 * 依赖方向单向（与 `fx-death.js` 同姿态）：只借 `effects.js` 的 `rectOf` / `heroBlockFor`、
 * `table.js` 的 `tableViewForRender`、`session.js` 的 `stageNow` / `registerPlaybackHold`、
 * `anim.js` 的 `animTiming`、`sfx-ui.js` 的 `realmSfxPlay` / `realmSfxStop`——全部**调用时**
 * 解析。三个反向钩子由调用方显式调：
 *
 *   table.js:renderTable  → realmFxSync()    比每个座位的魔境（并顺手贴 veil）
 *   session.js:commitView → clearRealmFx()   换局清场（在播 / veil / 基线一起清）
 *   session.js 的回放闸门 ← realmFxPlaybackHold()（登记一条只读判据）
 */
"use strict";

(function (global) {
  /** 统一魔境标签（`projection._realm_badge`：`{tag: "realm", realm_id, realm_order, …}`）。 */
  var REALM_TAG = "realm";
  /** 「幽思境」的魔境 id —— 当前**唯一**有画面素材的魔境，也是验收入口 `realmFxPreview` 演的那一份。 */
  var REALM_YOUSIJING_ID = "hero.mo_caozhi.yousijing";
  /** 魔境 id → **画面模块的全局名**（本文件唯一的映射表）。今天只有幽思境：`fx-realm.js` 的
   *  `SgsRealmFX`（`create` = 入境一次性演出、`createVeil` = 常驻魔气）。鸷烈境**不进这张表**
   *  ——它的画面是 V4 流墨（`fx-zhiliejing.js`），由 `zhelie-fx.js` 用自己那两张层
   *  （`#t-zhelie-fx` / `#t-zhelie-veil`）排播（mo-guanyu 票 05）；本表保持只有幽思境，
   *  「最新入境的是鸷烈境时本层不挂 veil」的契约照旧（spec §2.1 / Q18）。 */
  var REALM_VISUALS = {};
  REALM_VISUALS[REALM_YOUSIJING_ID] = "SgsRealmFX";
  var REALM_LAYER_ID = "t-realm-fx";
  var REALM_VEIL_ID = "t-realm-veil";
  /** 同时在播上限（入境一次只有一家；多了就顶掉旧的）。 */
  var REALM_FX_MAX = 1;
  /** 退境时 veil 的淡出（与 `style.css` 的 `.realm-veil-canvas` 过渡同值）。 */
  var VEIL_FADE_MS = 420;
  /** 演出层的 dpr **封顶 1.0**：这一层全是软墨与雾，没有 1px 的字与线，1.25 倍只是把像素量
   *  乘 1.56（2400×1350 ≈ 320 万像素/帧）。封顶后与素材页同分辨率，观感差不出。 */
  var REALM_PLAY_DPR_CAP = 1;
  /** 常驻魔气的内部降采样：整层都是大片软渐变 + 雾团，按 0.6 倍烘再放大看不出来，
   *  像素量与每帧上传量都直接降到 36%。 */
  var VEIL_DPR_SCALE = 0.6;
  /** veil 的重画节流：常态 30fps（它只是缓慢呼吸）；**演出期间 12fps**——那 6 秒里它被演出
   *  层盖着，降帧完全看不出来，省下的正是"两块大画布同时每帧重传"的那一半带宽。 */
  var VEIL_PAINT_MS = 33;
  var VEIL_PAINT_MS_BUSY = 84;

  /** 在播的一条演出：`{seat, realmId, fx, canvas, startedAt, duration, holdUntilMs, sfxToken}`。 */
  var realmPlays = [];
  /** 基线：上一次同步时"每个座位的魔境"（`seat → {id, order}`）。`null` = 还没建档（首次同步只建档）。 */
  var realmSeen = null;
  /** 常驻魔气：`{canvas, fx, realmId, startedAt, hiding, hideTimer}`（`realmId` = 画的是哪一份魔境）。 */
  var realmVeil = null;
  var realmFrame = null;
  /** 读数（不参与任何判断，只给静态用例 / 排障）。 */
  var realmStats = { entered: 0, started: 0, finished: 0, dropped: 0, veilOn: 0 };
  /** 验收入口 `realmFxPreview` 的 veil 窗口（毫秒时间戳）：过了就按真实标签重新开关。 */
  var realmPreviewVeilUntil = 0;

  function realmNow() {
    if (typeof stageNow === "function") return Number(stageNow()) || 0;
    return Date.now();
  }

  /** 魔境 id ⇒ 它的画面模块（未接素材 / 模块没加载 ⇒ `null`）。调用时解析，与全文件同一姿态。 */
  function realmVisualOf(realmId) {
    var name = REALM_VISUALS[realmId];
    if (!name) return null;
    return global[name] || null;
  }

  function realmNode(id) {
    if (typeof $ !== "function") return null;
    var node = $(id);
    return node && node.classList ? node : null;
  }

  function realmLayer() { return realmNode(REALM_LAYER_ID); }
  function realmVeilLayer() { return realmNode(REALM_VEIL_ID); }

  /** 演出层的 dpr：钳到 **1.0 以下**（见 `REALM_PLAY_DPR_CAP` 的理由）。 */
  function realmPlayDpr() {
    var ratio = realmDpr();
    return Math.min(REALM_PLAY_DPR_CAP, ratio > 0 ? ratio : 1);
  }

  /** 常驻魔气的 dpr：再乘 0.6 的内部降采样（`VEIL_DPR_SCALE`）。 */
  function realmVeilDpr() {
    return Math.max(0.5, realmPlayDpr() * VEIL_DPR_SCALE);
  }

  /** 设备像素比：与伤害层同一个口（`damage-fx.js:damageFxDpr`，钳到 1~2）。 */
  function realmDpr() {
    if (typeof damageFxDpr === "function") {
      var value = Number(damageFxDpr());
      if (value > 0) return value;
    }
    var ratio = Number(global.devicePixelRatio);
    return ratio > 0 ? Math.min(2, ratio) : 1;
  }

  /** `anim.ini` 的 `realm_fx_*`：只搬数字，缺键交给画面模块的内置默认。 */
  function realmTimingRaw(FX) {
    var raw = {};
    if (!FX || !FX.TIMING_KEYS || typeof animTiming !== "function") return raw;
    for (var i = 0; i < FX.TIMING_KEYS.length; i++) {
      var key = FX.TIMING_KEYS[i];
      var value = animTiming(key);
      if (value !== undefined && value !== null && isFinite(Number(value))) raw[key] = Number(value);
    }
    return raw;
  }

  function realmViewOf(rect) {
    return {
      w: Math.max(1, Math.round(rect.width)),
      h: Math.max(1, Math.round(rect.height))
    };
  }

  /** 武将块在**本层坐标**里的矩形（本层 `inset: 0`，与牌桌壳同原点）。 */
  function realmStageOf(seat, layerRect) {
    if (typeof heroBlockFor !== "function" || typeof rectOf !== "function") return null;
    var block = heroBlockFor(seat);
    if (!block) return null;
    var rect = rectOf(block);
    if (!rect || !(rect.width > 0) || !(rect.height > 0)) return null;
    return {
      cx: rect.left - layerRect.left + rect.width / 2,
      cy: rect.top - layerRect.top + rect.height / 2,
      w: rect.width,
      h: rect.height
    };
  }

  /* ---------------------------------------------------------- 帧循环 ---- */
  function realmStartFrame() {
    if (realmFrame !== null) return;
    if (typeof global.requestAnimationFrame !== "function") return;
    realmFrame = global.requestAnimationFrame(realmTick);
  }

  function realmStopFrame() {
    if (realmFrame === null) return;
    if (typeof global.cancelAnimationFrame === "function") global.cancelAnimationFrame(realmFrame);
    realmFrame = null;
  }

  /** 连续画帧出错的上限：超过就收掉所有演出，绝不把整个循环掐死。 */
  var realmTickFails = 0;

  function realmTick() {
    realmFrame = null;
    // 2026-12-15：**一帧抛异常不许掐死整个循环**。旧写法里 `realmPaint` 一抛，后面的
    // `realmStartFrame` 就不执行 ⇒ rAF 链断掉，而画布上那一帧（可能是淡入到一半的魔气）
    // 会永远留在屏幕上，用户看到的就是"幽思境卡在中间帧"。现在：抛了就把在播的清掉
    // （宁可丢一场演出，也不要一屏糊住牌桌），连续失败三次才彻底停循环。
    try {
      realmPaint();
      realmTickFails = 0;
    } catch (error) {
      realmTickFails += 1;
      while (realmPlays.length) finishRealmPlay(realmPlays[0]);
      if (typeof console !== "undefined" && console.warn) console.warn("realm-fx frame failed", error);
      if (realmTickFails >= 3) {
        if (realmVeil && !realmVeil.hiding) realmVeil.hiding = true;
        realmStopFrame();
        return;
      }
    }
    if (realmPlays.length || (realmVeil && !realmVeil.hiding)) realmStartFrame();
  }

  /** 画一帧：一次性演出按自己的秒数推进，veil 按"挂上之后过了多久"推进。 */
  function realmPaint(at) {
    var now = at === undefined ? realmNow() : Number(at);
    for (var i = realmPlays.length - 1; i >= 0; i--) {
      var play = realmPlays[i];
      var elapsed = now - play.startedAt;
      if (elapsed >= play.duration) {
        finishRealmPlay(play);
        continue;
      }
      if (play.fx && typeof play.fx.draw === "function") {
        play.fx.draw(Math.max(0, elapsed) / 1000);
      }
    }
    if (realmVeil && !realmVeil.hiding && realmVeil.fx) {
      /* 节流：常态 30fps，演出期间 12fps（见 `VEIL_PAINT_MS*`）。没到点**一帧都不画** ——
       * 画布不改就不会重传纹理，这比"画了但看不出变化"便宜得多。 */
      var gap = realmPlays.length ? VEIL_PAINT_MS_BUSY : VEIL_PAINT_MS;
      if (now - realmVeil.lastPaint >= gap) {
        realmVeil.lastPaint = now;
        realmVeil.fx.draw((now - realmVeil.startedAt) / 1000);
      }
    }
    realmSyncReadings();
  }

  /** 读数（`data-realm-fx` / `data-realm-veil`）：**值变了才写**——每帧两次 `setAttribute`
   *  是白付的样式重算入口。 */
  var realmReadings = { play: null, veil: null };

  function realmSyncReadings() {
    var play = realmPlays.length ? "play" : "";
    if (play !== realmReadings.play) {
      realmReadings.play = play;
      var layer = realmLayer();
      if (layer) layer.setAttribute("data-realm-fx", play);
    }
    var veil = realmVeil && !realmVeil.hiding ? "on" : "";
    if (veil !== realmReadings.veil) {
      realmReadings.veil = veil;
      var veilLayer = realmVeilLayer();
      if (veilLayer) veilLayer.setAttribute("data-realm-veil", veil);
    }
  }

  /* ------------------------------------------------------ 一次性演出 ---- */
  function startRealmPlay(seat, realmId) {
    var FX = realmVisualOf(realmId);
    var layer = realmLayer();
    if (!FX || !layer || typeof rectOf !== "function") return false;
    var layerRect = rectOf(layer);
    if (!layerRect || !(layerRect.width > 0) || !(layerRect.height > 0)) return false;
    var stage = realmStageOf(seat, layerRect);
    /* 量不到武将块就**不演**（不猜一个位置糊上去）：信号已消费，等下一次入境 */
    if (!stage) return false;
    if (typeof document === "undefined" || !document.createElement) return false;
    while (realmPlays.length >= REALM_FX_MAX) {
      realmStats.dropped++;
      finishRealmPlay(realmPlays[0]);
    }
    var canvas = document.createElement("canvas");
    canvas.className = "realm-fx-canvas";
    canvas.setAttribute("data-realm-seat", String(seat));
    layer.appendChild(canvas);
    var fx;
    try {
      fx = FX.create(canvas, {
        bare: true,
        stage: stage,
        view: realmViewOf(layerRect),
        dpr: realmPlayDpr(),
        timing: realmTimingRaw(FX)
      });
    } catch (error) {
      if (canvas.parentNode) canvas.parentNode.removeChild(canvas);
      return false;
    }
    var play = {
      seat: seat,
      realmId: realmId,
      fx: fx,
      canvas: canvas,
      startedAt: realmNow(),
      duration: fx.timing.total,
      holdUntilMs: fx.timing.hold,
      sfxToken: null
    };
    if (typeof realmSfxPlay === "function") {
      try { play.sfxToken = realmSfxPlay(fx.speed); } catch (error) { play.sfxToken = null; }
    }
    realmPlays.push(play);
    realmStats.started++;
    realmStartFrame();
    if (play.fx && typeof play.fx.draw === "function") play.fx.draw(0);
    realmSyncReadings();
    return true;
  }

  function finishRealmPlay(play) {
    var index = realmPlays.indexOf(play);
    if (index >= 0) realmPlays.splice(index, 1);
    if (play.canvas && play.canvas.parentNode) play.canvas.parentNode.removeChild(play.canvas);
    if (typeof realmSfxStop === "function") {
      try { realmSfxStop(play.sfxToken); } catch (error) { /* 收声失败不挡摘层 */ }
    }
    realmStats.finished++;
    realmSyncReadings();
    if (!realmPlays.length && !(realmVeil && !realmVeil.hiding)) realmStopFrame();
  }

  /* ------------------------------------------------------ 常驻魔气 ---- */
  /** 挂常驻魔气（`realmId` = 画面画的是哪一份魔境）；同一份画面已经在挂就什么都不做。 */
  function startRealmVeil(realmId, now) {
    if (realmVeil && !realmVeil.hiding && realmVeil.realmId === realmId) return;
    var FX = realmVisualOf(realmId);
    var layer = realmVeilLayer();
    if (!FX || !layer || typeof rectOf !== "function") return;
    var layerRect = rectOf(layer);
    if (!layerRect || !(layerRect.width > 0) || !(layerRect.height > 0)) return;
    if (typeof document === "undefined" || !document.createElement) return;
    /* 换画面 / 淡出还没走完：旧节点直接收掉。旧写法只把 `realmVeil` 置空、留着那张
     * `opacity: 0` 的 canvas 在层里 —— 回落时（Q18）重画一次就多挂一张，越叠越多。 */
    if (realmVeil) {
      if (realmVeil.hideTimer !== null) global.clearTimeout(realmVeil.hideTimer);
      if (realmVeil.canvas && realmVeil.canvas.parentNode) {
        realmVeil.canvas.parentNode.removeChild(realmVeil.canvas);
      }
      realmVeil = null;
    }
    var canvas = document.createElement("canvas");
    canvas.className = "realm-veil-canvas";
    canvas.style.opacity = "0";
    layer.appendChild(canvas);
    var fx;
    try {
      fx = FX.createVeil(canvas, { view: realmViewOf(layerRect), dpr: realmVeilDpr() });
    } catch (error) {
      if (canvas.parentNode) canvas.parentNode.removeChild(canvas);
      return;
    }
    realmVeil = {
      canvas: canvas, fx: fx, realmId: realmId,
      startedAt: now, hiding: false, hideTimer: null, lastPaint: -1e9
    };
    realmStats.veilOn++;
    /* 淡入：先以 0 上屏一帧，再摘掉 ⇒ CSS 过渡才有起点 */
    if (typeof global.requestAnimationFrame === "function") {
      global.requestAnimationFrame(function () {
        if (realmVeil && realmVeil.canvas === canvas) canvas.style.opacity = "1";
      });
    } else {
      canvas.style.opacity = "1";
    }
    realmStartFrame();
    realmPaint(now);
  }

  function stopRealmVeil() {
    if (!realmVeil || realmVeil.hiding) return;
    realmVeil.hiding = true;
    if (realmVeil.canvas) realmVeil.canvas.style.opacity = "0";
    realmVeil.hideTimer = global.setTimeout(function () {
      if (!realmVeil) return;
      if (realmVeil.canvas && realmVeil.canvas.parentNode) {
        realmVeil.canvas.parentNode.removeChild(realmVeil.canvas);
      }
      realmVeil = null;
      realmSyncReadings();
      if (!realmPlays.length) realmStopFrame();
    }, VEIL_FADE_MS + 60);
  }

  function syncRealmVeil(realmId, now) {
    if (realmId) startRealmVeil(realmId, now);
    else stopRealmVeil();
  }

  /* ---------------------------------------------------------- 判据 ---- */
  /** 一个座位此刻的魔境（读武将块的统一魔境标签）：`{id, order}`；不在任何魔境里 ⇒ `null`。
   *  `realm_order` 是引擎按局递增的**入境序号**（跨座位可比），常驻层用它挑"最近仍在生效"的一份。 */
  function seatRealm(player) {
    if (!player) return null;
    var tags = player.hero_tags || [];
    for (var i = 0; i < tags.length; i++) {
      var tag = tags[i];
      if (!tag || typeof tag !== "object") continue;
      if (tag.tag !== REALM_TAG) continue;
      var id = tag.realm_id === null || tag.realm_id === undefined ? "" : String(tag.realm_id);
      if (!id) continue;
      return { id: id, order: Number(tag.realm_order) || 0 };
    }
    return null;
  }

  /** 一个座位此刻在不在某个魔境里（`seatRealm` 的布尔读法；任何魔境都算）。 */
  function seatInRealm(player) {
    return seatRealm(player) !== null;
  }

  /** 视图里所有存活座位的魔境：`[{seat, id, order}]`（按 players 次序）。纯函数。 */
  function realmSeatsOf(view) {
    var out = [];
    var players = view && view.snapshot ? view.snapshot.players || [] : [];
    for (var i = 0; i < players.length; i++) {
      var player = players[i];
      if (!player) continue;
      if (player.alive === false) continue;
      var realm = seatRealm(player);
      if (!realm) continue;
      var seat = Number(player.seat);
      if (!isFinite(seat)) continue;
      out.push({ seat: seat, id: realm.id, order: realm.order });
    }
    return out;
  }

  /** 视图里仍在生效的魔境中**入境序号最大**的一份（`{seat, id, order}`）；没有 ⇒ `null`。
   *  同序（正常不会出现：引擎按局递增）取座位小的。纯函数：不读基线、不写任何东西。 */
  function realmLatestOf(view) {
    var realms = realmSeatsOf(view);
    var best = null;
    for (var i = 0; i < realms.length; i++) {
      var realm = realms[i];
      if (!best || realm.order > best.order
        || (realm.order === best.order && realm.seat < best.seat)) {
        best = realm;
      }
    }
    return best;
  }

  /** 视图里在魔境里的座位（升序）。纯函数：不读基线、不写任何东西。 */
  function realmSeatsIn(view) {
    var realms = realmSeatsOf(view);
    var out = [];
    for (var i = 0; i < realms.length; i++) out.push(realms[i].seat);
    out.sort(function (a, b) { return a - b; });
    return out;
  }

  /**
   * 每一次 `renderTable` 之后由 `table.js` 调：比一次每个座位的魔境，入境了就开始演。
   *
   * 回放期渲染的是 live view（`tableViewForRender`），所以标签一变就会走到这里；提交视图
   * 那一次也会走到（同一条判据）。**首次同步只建档**——中途打开页面 / 断线重连时境里已经
   * 有人了，不该补一场爆发（veil 照挂）。
   *
   * 常驻层每次重算「最近仍在生效的一份魔境」（`realm_order` 最大）：它有画面就画它，
   * 没有画面就不挂 veil（Q2 / Q18）。一次性入境演出只看**座位 × 魔境**的进入事件——
   * 同一座位从 A 换成 B 也算进 B（不是没变化），没有画面的魔境不播。
   */
  function realmFxSync() {
    var view = typeof tableViewForRender === "function" ? tableViewForRender() : null;
    if (!view || !view.snapshot) return;
    var realms = realmSeatsOf(view);
    var next = {};
    var entered = [];
    for (var i = 0; i < realms.length; i++) {
      var realm = realms[i];
      next[realm.seat] = { id: realm.id, order: realm.order };
      var prev = realmSeen ? realmSeen[realm.seat] : null;
      if (realmSeen && (!prev || prev.id !== realm.id || prev.order !== realm.order)) {
        entered.push(realm);
      }
    }
    var first = realmSeen === null;
    realmSeen = next;
    var now = realmNow();
    var latest = realmLatestOf(view);
    /* 常驻单槽：最近入境的那一份**有画面**才挂 veil；没有画面（鸷烈境，素材未接）就不挂
     * ——即使更早入境的座位还挂着幽思境。`realmPreviewVeilUntil` 是验收入口，照旧强开。 */
    var veilRealm = latest && realmVisualOf(latest.id) ? latest.id : "";
    if (!veilRealm && now < realmPreviewVeilUntil) veilRealm = REALM_YOUSIJING_ID;
    syncRealmVeil(veilRealm, now);
    if (first) return;
    for (var j = 0; j < entered.length; j++) {
      realmStats.entered++;
      if (!realmVisualOf(entered[j].id)) continue;
      startRealmPlay(entered[j].seat, entered[j].id);
    }
  }

  /** 换局清场：在播演出 / veil 节点 / 基线一起清（由 `session.js:commitView` 调）。 */
  function clearRealmFx() {
    while (realmPlays.length) finishRealmPlay(realmPlays[0]);
    if (realmVeil) {
      if (realmVeil.hideTimer !== null) global.clearTimeout(realmVeil.hideTimer);
      if (realmVeil.canvas && realmVeil.canvas.parentNode) {
        realmVeil.canvas.parentNode.removeChild(realmVeil.canvas);
      }
      realmVeil = null;
    }
    realmSeen = null;
    realmPreviewVeilUntil = 0;
    realmReadings = { play: null, veil: null };
    realmStats = { entered: 0, started: 0, finished: 0, dropped: 0, veilOn: 0 };
    realmSyncReadings();
    realmStopFrame();
  }

  /* ---------------------------------------------------------- 验收入口 ---- */

  /** 验收 / 排障用的"现在演一次"（**不是**产品路径，不参与任何判据）。
   *
   * 为什么要有它：入境要攒满七张♣，验收窗口里未必等得到；而"画面到底接上没有"这件事
   * 必须在**真牌桌**上判（武将块的真实矩形、z 序、遮不遮牌）。控制台里一句：
   *
   *   realmFxPreview()          // 按自己那把座位演一次，常驻魔气同时挂 8 秒
   *   realmFxPreview(2)         // 指定座位
   *   realmFxPreview(0, 0)      // 只演一次、不挂魔气
   *
   * 它**不改**任何状态：不写基线、不动魔境标签 `realm`、不排队列；`veilSeconds` 到点后，
   * 下一次 `realmFxSync` 按真实标签重新开关魔气（当前常驻魔境有画面就继续挂着）。
   * 演的 / 挂的是幽思境那一份画面（今天唯一有素材的魔境）。
   * 返回一份读数，控制台里直接看得到"演没演成、座位几号"。
   */
  function realmFxPreview(seat, veilSeconds) {
    var view = typeof tableViewForRender === "function" ? tableViewForRender() : null;
    var self = view && view.snapshot ? Number(view.snapshot.seat) : NaN;
    var target = seat === undefined || seat === null
      ? (isFinite(self) ? self : 0)
      : Number(seat);
    if (!isFinite(target)) target = 0;
    var seconds = veilSeconds === undefined || veilSeconds === null ? 8 : Number(veilSeconds);
    var now = realmNow();
    if (isFinite(seconds) && seconds > 0) {
      realmPreviewVeilUntil = now + seconds * 1000;
      startRealmVeil(REALM_YOUSIJING_ID, now);
    }
    var played = startRealmPlay(target, REALM_YOUSIJING_ID);
    return {
      played: played,
      seat: target,
      durationMs: played ? realmPlays[realmPlays.length - 1].duration : 0,
      veilOn: Boolean(realmVeil && !realmVeil.hiding),
      hint: played
        ? "已开演：紫雾 → 吞没 → 冲击帧 → 放射冲击 → 墨梅"
        : "没演成：找不到 #t-realm-fx 层或那个座位的武将块（先让牌桌渲染一次）"
    };
  }

  /**
   * 回放闸门（只读）：时停窗口内返回原因串，其余时候返回 `""`。
   *
   * 窗口 = 该条演出的 `realm_fx_hold`（画面模块按 `anim.ini` 解出来的毫秒）。窗口一过，
   * 记录流照常推进——墨梅在后续事件旁边慢慢飘完是预期，不是漏接。
   */
  function realmFxPlaybackHold() {
    if (!realmPlays.length) return "";
    var now = realmNow();
    for (var i = 0; i < realmPlays.length; i++) {
      var play = realmPlays[i];
      if (Number(play.holdUntilMs) > 0 && now - play.startedAt < Number(play.holdUntilMs)) {
        return "realm";
      }
    }
    return "";
  }

  function realmFxState() {
    return {
      plays: realmPlays.length,
      seats: realmPlays.map(function (play) { return play.seat; }),
      veil: Boolean(realmVeil && !realmVeil.hiding),
      /* 常驻 veil 现在画的是哪一份魔境（`null` = 没挂）——排障 / 静态用例读它。 */
      veilRealm: realmVeil && !realmVeil.hiding ? realmVeil.realmId : null,
      entered: realmStats.entered,
      started: realmStats.started,
      finished: realmStats.finished,
      dropped: realmStats.dropped,
      veilOn: realmStats.veilOn
    };
  }

  global.realmFxSync = realmFxSync;
  global.clearRealmFx = clearRealmFx;
  global.realmFxPlaybackHold = realmFxPlaybackHold;
  global.realmFxState = realmFxState;
  global.realmFxPreview = realmFxPreview;
  global.realmSeatsIn = realmSeatsIn;
  global.seatInRealm = seatInRealm;
  global.seatRealm = seatRealm;
  global.realmLatestOf = realmLatestOf;

  if (typeof registerPlaybackHold === "function") {
    registerPlaybackHold("realm", realmFxPlaybackHold);
  }
})(typeof window !== "undefined" ? window : this);

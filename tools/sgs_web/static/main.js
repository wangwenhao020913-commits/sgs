/* SGS 前端 · 装配：回放步长按钮、事件绑定与启动（必须是最后一份脚本）。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------------------------ 装配 */

/** 玩家点过步长按钮之后，`anim.ini` 的 `base_step` 不再覆盖当前档（U4-02 / D8）。
 *
 * 只住内存：刷新页面会重新读 ini 并重建这个 flag（与"不落 localStorage"同一口径）。
 */
let delayPinnedByPlayer = false;

/** 牌桌按钮：在 0.03–0.3 秒之间切一档回放步长（缺省 0.1，不记住）。 */
function cycleDelay() {
  delayPinnedByPlayer = true;
  const at = DELAY_STEPS_MS.indexOf(state.eventDelayMs);
  state.eventDelayMs = DELAY_STEPS_MS[(at + 1) % DELAY_STEPS_MS.length];
  updateDelayButton();
}

/** `anim.ini` 的 `base_step` → **初始**档位（U4-02 / D8）。
 *
 * 只在玩家还没点过按钮时生效；值必须落在 `DELAY_STEPS_MS` 里——缺键 / 手改成别的数字
 * 一律忽略并保留缺省 100（`animConfig` 缺键时回的就是 100）。返回是否真的改了档位。
 * 飞行层只负责"表读完了"（`animOnConfig`），播放节奏仍住这几个文件。
 */
function applyIniBaseStep(config) {
  if (delayPinnedByPlayer) return false;
  const value = Number(config && config.base_step);
  if (!DELAY_STEPS_MS.includes(value)) return false;
  state.eventDelayMs = value;
  updateDelayButton();
  return true;
}

function updateDelayButton() {
  // 0.03 / 0.05 是亚 0.1 秒挡：一位小数会被 toFixed(1) 抹成 "0.1"，与 0.1 挡撞字，故两位。
  const seconds = state.eventDelayMs / 1000;
  const text = `步长 ${seconds < 0.1 ? seconds.toFixed(2) : seconds.toFixed(1)}s`;
  // 牌桌与回放页共用同一份步长状态、同一组五档（W4-6）。
  for (const id of ["btn-delay", "btn-r-delay"]) {
    const button = $(id);
    if (button) button.textContent = text;
  }
}

/** 浮层开关（设置 / 事件流）：按钮 ↔ 面板的 hidden 与 aria-expanded 只在这一处同步。
 *
 * `onOpen` 是"展开之后"的钩子（事件流要用它滚到底），收起时不调用。
 */
function wireOverlayToggle(button, panel, onOpen) {
  if (!button || !panel) return;
  button.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    button.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden && onOpen) onOpen();
  });
}

/** damage-fx 票 06：一次性解锁伤害音效。
 *
 * 浏览器规定：没有**真实用户手势**之前 `AudioContext` 处于 `suspended`——`new AudioContext()`
 * 不报错、但一点声音都没有。所以解锁挂在**一次性 `pointerdown`** 上（用户点哪里都算手势，
 * 比只绑「开始对局」成功率高），并且 `resume()` 必须与手势**同一个 tick**：放进 `fetch`
 * 回调 / 定时器 / rAF 里在 iOS / Safari 上仍然挂起。故这里**同步**交给
 * `sfx-ui.js:damageSfxUnlock()`，中间不经过任何 await / 计时器。
 *
 * 缺省静音：开关关着时连 `AudioContext` 都不建；用户点开顶栏「♪」那一下同样是手势。
 */
function unlockAudio() {
  damageSfxUnlock();
  document.removeEventListener("pointerdown", unlockAudio);
}

function wire() {
  seedOptions();
  $("in-players").addEventListener("change", () => {
    seedOptions();
    syncPoolHint();  // 座位数变了，真名池够不够要重算
  });
  $("in-pointjiang").addEventListener("change", syncPointjiang);
  $("in-my-hero").addEventListener("change", syncPoolHint);
  syncPointjiang();
  loadHeroCatalog();
  // hero-portraits 票 02：立绘索引与将池目录**一起**在启动时拉（两个请求并行，谁后到都
  // 各自重画一次右栏；失败不挡开局——`loadPortraitIndex()` fail-open 到全空位）。
  loadPortraitIndex();
  // 立绘特写调参（用户 2026-12-04 第 3 条）：真源在服务端 `state/hero-crops.json`，
  // 启动时读回来合并进本地表 —— 换端口 / 重启都不再"调好的全没了"。失败 = 纯本地模式。
  loadHeroCrops();
  loadHeroPools();
  loadDeckCatalog();
  // M7 票 20：剧本模式的开局页（三态入口 + 摘要行 + 坏档修复 + 两个确认框）。首屏就取一次
  // `GET /api/script-save`——三态是服务端事实，开局页一进来就要画对（不是点开才查）。
  wireScriptLobby();
  // M7 票 21：棋盘视图（刷新 / 离开棋局两个键；节点图的悬停与点击由渲染器逐节点挂）。
  wireScriptBoard();
  // M7 票 22：整备面 + 结算 / 选择弹窗 + 事件 / 商店 / 问号揭晓（「丢弃」是唯一的静态键；
  // 24 格、货架、候选、结果行都由 `script-loadout.js` 按棋盘体现铺）。
  wireScriptLoadout();
  // M7 票 25：剧本编辑器（实体列表 / 网格拖放 / 画边 / 校验面板）。首屏**不**读库
  // （作者面按「剧本编辑器」入口现读）；这里只挂静态键与三个导航键。
  wireScriptEditor();
  // M7 票 02：技能价值表编辑面。首屏**不**取数（按「技能价值表」入口现取）；
  // 这里挂入口键、顶部固定区（搜索 / 势力复选 / 槽位 / 保存）与列表委托。
  wireScriptValues();
  $("lobby-form").addEventListener("submit", startGame);
  $("btn-pool-save").addEventListener("click", saveHeroPool);
  // U2-01（D7）：三页顶栏共用同一组导航（顺序 / 高亮 / 禁用都归 core.js:show()）；
  // 这里只按 NAV_BUTTONS 逐个挂同一份处理器。回放入口就是导航三键之一，旧图标按钮已删。
  const openReplayPage = () => {
    show("replay");
    loadRuns();
    renderReplay();
  };
  const wireNav = (view, handler) => {
    for (const id of NAV_BUTTONS[view]) {
      const button = $(id);
      if (button) button.addEventListener("click", handler);
    }
  };
  wireNav("lobby", () => { show("lobby"); loadRuns(); });
  wireNav("table", () => show("table"));
  wireNav("replay", openReplayPage);
  const modeSelect = $("t-log-mode");
  if (modeSelect) modeSelect.addEventListener("change", () => {
    renderLog();
  });
  const replayModeSelect = $("r-log-mode");
  if (replayModeSelect) replayModeSelect.addEventListener("change", () => {
    if (state.replay) renderReplayLog(state.replay);
  });
  // U2-03 的回归修复（U2-05 一并收）：`submitAction(restoreSelection = null)` 的形参是
  // **选择快照**，不是事件。直接挂 `submitAction` 会让真实点击把 `MouseEvent` 当快照传进去，
  // 400 回滚时 `restoreSelectionState(event)` 读 `event.selectedTargets` 抛异常、四键停在
  // 冻结态。改成无参箭头：点击不再冒充快照。
  // 票 08：预发动里这个键有两档（中间步确认这一步 / 最后一步确认发动），分派住
  // `pending.js:submitLeftAction`——点击口只挂它，不在两处各判一次。
  $("btn-submit").addEventListener("click", () => submitLeftAction());
  $("btn-cancel").addEventListener("click", cancelOrClear);
  // U1-03：提示条右端的两个"到此为止"动作（结束出牌 / 放弃），词表由服务端候选决定。
  $("btn-end-phase").addEventListener("click", () => submitRightAction(RIGHT_ACTION_KINDS.endPhase));
  $("btn-pass").addEventListener("click", () => submitRightAction(RIGHT_ACTION_KINDS.pass));
  // 用户 2026-11-30：手牌两侧翻页键（浮层，不占位）——溢出手牌时才出现，一次 3 张牌距、
  // 1s 匀减速（`table.js:scrollHand`）。滚动事件只用来重算"到头置灰"。
  $("t-hand-prev").addEventListener("click", () => scrollHand(-1));
  $("t-hand-next").addEventListener("click", () => scrollHand(1));
  $("t-hand").addEventListener("scroll", syncHandNav);
  window.addEventListener("resize", syncHandNav);
  wireModal();
  // U1-06：牌桌右键——外壳屏蔽浏览器菜单，武将块开详情（装备 / 判定 / 手牌只悬停）。
  wireHeroDetail();
  $("btn-refresh").addEventListener("click", refresh);
  $("btn-takeover").addEventListener("click", takeover);
  $("btn-delay").addEventListener("click", cycleDelay);
  // U1-01 壳：设置浮层 / 事件流浮层（顶栏右侧）；回放入口是导航三键之一（见上）。
  wireOverlayToggle($("btn-settings"), $("t-settings"));
  wireOverlayToggle($("t-log-toggle"), $("t-log-panel"), () => {
    scrollLogToBottom();
  });
  // damage-fx 票 06：伤害音效。缺省静音（`localStorage['sgs.sfx']` 缺省 `'off'`），顶栏「♪」是
  // 唯一开关；解锁只认第一次 `pointerdown`（见 unlockAudio），`?audiotest=1` 走离线电平自检。
  damageSfxSync();
  $("btn-sfx").addEventListener("click", damageSfxToggle);
  document.addEventListener("pointerdown", unlockAudio, { once: true });
  if (damageSfxAudiotestRequested()) damageSfxAudiotest();
  $("btn-r-delay").addEventListener("click", cycleDelay);
  updateDelayButton();
  // U4-02（D7 / D8）：`anim.ini` 的 `base_step` 只决定**加载时**的初始档。订阅飞行层的
  // "表读完了"口；玩家点过按钮之后，ini 的覆盖由 `applyIniBaseStep` 里的 flag 挡住。
  if (typeof animOnConfig === "function") animOnConfig(applyIniBaseStep);
  $("btn-r-first").addEventListener("click", () => replaySeek(0));
  $("btn-r-prev").addEventListener("click", () => replayStep(-1));
  $("btn-r-next").addEventListener("click", () => replayStep(1));
  $("btn-r-last").addEventListener("click", () => {
    if (state.replay) replaySeek(state.replay.records.length - 1);
  });
  $("btn-r-play").addEventListener("click", toggleReplayPlay);
  // 首屏「牌桌」禁用态与 state 同步（无会话 = 禁用）；首屏高亮已写在 index.html 里。
  syncNavState();
  loadRuns();
  // ai-qeval 票 08：URL 入口（报告里的观战链接 `?watch=<seed>:<seq>:<seat>&version=<ref>`）——
  // 有参数就把入口表单填好并直接开观战；没有参数时是普通开局页。
  if (typeof watchBootFromQuery === "function") watchBootFromQuery();
  // 倒计时每秒刷新（只在牌桌页可见时）；不改任何服务端状态。
  // 回放期间不刷：那时 `state.view` 还是上一条询问，倒计时会指向已经过去的那个窗口。
  window.setInterval(() => {
    if (!$("view-table").hidden && !state.playback) renderCountdown(state.view);
  }, 1000);
  // U3-05 / D12：静默轮询——每 2 秒取一次增量。播放中 / 提交在飞时 `poll` 自己让路
  // （下一次 tick 自然恢复）；弹窗打开时照常轮询（服务端的超时代答只在这一步判定）。
  window.setInterval(poll, POLL_INTERVAL_MS);
  // bug-batch 票 05（R14）：切走标签页 = 离开牌桌（`poll` 据此不发请求、倒计时冻结），回来
  // 结算离开时长并取一次增量。另一种形态是切页，由 `core.js:show()` 通知同一个口。
  document.addEventListener("visibilitychange", () => {
    if (typeof noteTableVisibility === "function") noteTableVisibility();
  });
  // ink-table-skin 票 01：水墨底在 wire() 末尾起一次帧（此时壳已挂上、尺寸可量）。
  // 首屏是开局页 ⇒ `show("lobby")` 走 `core.js:show()` 会立刻把它 pause 住，进牌桌才动。
  // `mount()` 自己扛住"没有 2D 上下文"的环境（返回 state，不抛错）：背景是装饰，
  // 它坏了不该把牌桌一起带走。
  if (window.SgsInkBg && typeof window.SgsInkBg.mount === "function") {
    window.SgsInkBg.mount($("ink-bg"));
    if ($("view-table").hidden) window.SgsInkBg.pause();
  }
}

wire();

/* ============================================================================
 * 性能探针（2026-12-15，`?perf=1` 才开）——只读，不进任何判据
 *
 * 为什么要有：乱武 / 万箭齐发 这种一批几十条记录的回合，"提交要好几秒"到底是服务端算得久、
 * 还是前端一条记录一次整桌重建堆出来的，光看代码判不出来。这里把三个数直接摊在屏幕上：
 * 整桌重绘次数与耗时、舞台重画耗时、POST 往返。
 * ========================================================================== */
(function perfProbe() {
  const search = (typeof location !== "undefined" && location.search) || "";
  if (!/[?&]perf=1\b/.test(search)) return;
  if (typeof document === "undefined" || !document.body) return;
  const box = document.createElement("div");
  box.setAttribute("id", "perf-probe");
  box.style.cssText = "position:fixed;right:10px;bottom:10px;z-index:99999;"
    + "background:rgba(20,18,14,.82);color:#f2ecde;font:12px/1.6 ui-monospace,monospace;"
    + "padding:8px 10px;border-radius:4px;white-space:pre;pointer-events:none";
  document.body.appendChild(box);
  const stats = {
    tableCount: 0, tableMs: 0, tableMax: 0,
    stageCount: 0, stageMs: 0,
    postCount: 0, postMs: 0, postMax: 0,
  };
  const wrap = (name, onMs) => {
    const fn = window[name];
    if (typeof fn !== "function") return;
    window[name] = function wrappedPerf(...args) {
      const t0 = performance.now();
      try {
        return fn.apply(this, args);
      } finally {
        onMs(performance.now() - t0);
      }
    };
  };
  wrap("renderTable", (ms) => {
    stats.tableCount += 1;
    stats.tableMs += ms;
    stats.tableMax = Math.max(stats.tableMax, ms);
  });
  wrap("renderProcessing", (ms) => {
    stats.stageCount += 1;
    stats.stageMs += ms;
  });
  // `post` 是 core.js 的 `const`（不在 window 上），包不动——改包 `fetch`，顺带把所有请求
  // 都量到（2026-12-15：上一版探针的 POST 一栏恒为 0 就是踩了这个）。
  if (typeof window.fetch === "function") {
    const rawFetch = window.fetch.bind(window);
    window.fetch = function perfFetch(input, init) {
      const started = performance.now();
      const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
      const settle = () => {
        if (method !== "POST") return;
        const ms = performance.now() - started;
        stats.postCount += 1;
        stats.postMs += ms;
        stats.postMax = Math.max(stats.postMax, ms);
      };
      try {
        return rawFetch(input, init).then((out) => { settle(); return out; },
          (error) => { settle(); throw error; });
      } catch (error) {
        settle();
        throw error;
      }
    };
  }
  // 2026-12-15 追加：座位环指纹上线后平均只从 20.8ms 掉到 19.1ms ⇒ 19ms 不在这儿。
  // 把 renderTable 内部的每一段都量一遍，下一轮直接看谁大。
  const sections = {};
  ["renderRingSeats", "renderSelfSeat", "renderProcessing", "renderSkills",
    "applyHandStack", "applyExtraHandStack", "renderDiscardPanel", "renderExtraHand",
    "syncTransientEffects", "chainFxSync", "deathFxSync", "realmFxSync", "zhelieFxSync",
    "skillInkFxSync", "renderPending"].forEach((name) => {
    const fn = window[name];
    if (typeof fn !== "function") return;
    window[name] = function wrappedSection(...args) {
      const t0 = performance.now();
      try {
        return fn.apply(this, args);
      } finally {
        const ms = performance.now() - t0;
        const slot = sections[name] || (sections[name] = { count: 0, ms: 0 });
        slot.count += 1;
        slot.ms += ms;
      }
    };
  });
  const topSections = () => Object.entries(sections)
    .sort((a, b) => b[1].ms - a[1].ms)
    .slice(0, 5)
    .map(([name, slot]) => `${name} ${slot.count}次/${slot.ms.toFixed(0)}ms`)
    .join("　");

  const paint = () => {
    const one = (v) => (v ? v.toFixed(1) : "0");
    box.textContent = [
      `整桌重绘 ${stats.tableCount} 次 / 累计 ${one(stats.tableMs)}ms / 单次最大 ${one(stats.tableMax)}ms`,
      `舞台重画 ${stats.stageCount} 次 / 累计 ${one(stats.stageMs)}ms`,
      `POST ${stats.postCount} 次 / 累计 ${one(stats.postMs)}ms / 单次最大 ${one(stats.postMax)}ms`,
      `当前回放剩余 ${state.playback ? (state.playback.index + "/" + (state.playback.records || []).length) : "—"}`,
      `分段 ${topSections()}`,
    ].join("\n");
  };
  window.setInterval(paint, 400);
  paint();
})();

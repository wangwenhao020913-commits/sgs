"use strict";
/* ============================================================================
   letter-fx.js —— **战斗字效**（开战 / 大捷 / 惜败）的排播 + **终局出口**

   画面本体在 `sgs-letter-fx.js`（原型 `src/sgs-letter-fx.js` 原样，只加了首行 `"use strict";`），
   声音在 `sfx-letter-fx.js`（跟顶栏「♪」同一个开关）。本文件只做三件事：
   **什么时候放**、**画在哪**、**结局之后给哪几颗键**。

   口径（battle-letter-fx spec §一–§四，用户 2026-12-16 逐条签）：

   - **三幕都按素材原样淡出**，不常驻：开战 1.48s / 大捷 1.99s / 惜败 1.92s 清空（秒数读
     `SGSLetterFX.timing`，本文件不另写一份）。
   - **画面淡出 != 收声**：三幕 wav 比画面长（1.60 / 2.56 / 2.32s），画面收场只清画布，
     声音播到自身 `ended`；换幕 / 换局 / 关「♪」才收声。
   - **不阻断操作**：层 `pointer-events: none`，不吃点击、不动记录流、**不登记**回放等待
     （与血量 / 伤害那些"要停住记录流"的演出是两种东西）。
   - **开战**钉在「开局批」（`session.js:applyView` 的 `opening`）；**结局**钉在 `game_end`
     记录到点（`letterFxGameEnd`，与「胜利」语音同一行）。判据只看**本地座位**在不在
     `winners` 里——本人已阵亡但己方获胜仍算大捷；平局暂按惜败。
   - **终局出口**：结局淡出结束后在牌桌中央开一扇**面板窗**（`data-dialog: "battle-end"`，
     无关闭键、不写正文）；没有字效在播（回到已终局的牌桌）就立刻开——不然剧本战斗会停在
     一张没有出口的只读牌桌上。普通对战两颗键「新开一局」/「返回开局」，剧本战斗只有
     「返回棋盘」。剧本武将块上原来那颗「回棋盘结算」由它接管（`script-loadout.js` 恒隐藏）。
   ============================================================================ */

/** 三幕的素材键（与 `SGSLetterFX.timing` 的键同形）。 */
const LETTER_FX_KINDS = ["start", "win", "lose"];

/** `style.css` 里 `.letter-fx-layer canvas { width: 39% }` 的**同一个数**（原型 `#fx` 的
 *  壳宽 39%、水平居中、垂直 44.5%）。本文件只拿它算像素宽高；位置与大小归 CSS。 */
const LETTER_FX_WIDTH_RATIO = 0.39;

/** 素材内部画布的长宽比（`SGSLetterFX` 的 W / H = 820 / 430）：像素高 = 像素宽 ÷ 它。 */
const LETTER_FX_ASPECT = 820 / 430;

/** 终局出口那一面在面板窗里的 `data-dialog` 值（判据只认它，不认标题文案）。 */
const LETTER_FX_EXIT_DIALOG = "battle-end";

/** 层里的那张画布（跨三幕复用、只用一张；第一次播时现建）。 */
let letterFxCanvas = null;

/** `SGSLetterFX.create()` 的返回值（字形烘在它自己那张 atlas 里，本文件只建一次）。 */
let letterFxApi = null;

/** 当前在播的那一幕：`{kind, startedAt, frame, timer}`；`null` = 没在播。 */
let letterFxPlaying = null;

/** 结局演完就要开**终局出口**（这一局确实终局了）。开战 / 换局会把这一位清掉。 */
let letterFxExitArmed = false;

/** 「减弱动效」的判据只读一次（`prefers-reduced-motion: reduce`；没有 `matchMedia` 就当没有）。 */
let letterFxReducedCache = null;

/** 那一层（`#t-letter-fx`，z 23）。 */
function letterFxLayer() {
  return $("t-letter-fx");
}

/** 演出自己的时钟：**必须**与 `requestAnimationFrame` 的时间戳同源（都是 `performance.now()`）。 */
function letterFxClock() {
  if (window.performance && typeof window.performance.now === "function") return window.performance.now();
  if (typeof Date.now === "function") return Date.now();
  return 0;
}

/** 减弱动效（项目只读 `prefers-reduced-motion`；读不到就当没开）。 */
function letterFxReduced() {
  if (letterFxReducedCache !== null) return letterFxReducedCache;
  let reduced = false;
  if (typeof window.matchMedia === "function") {
    try {
      reduced = !!window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (error) {
      reduced = false;
    }
  }
  letterFxReducedCache = reduced;
  return reduced;
}

/** 层的可断言读数：在播哪一幕（`start` / `win` / `lose`）；不在播就没有这个属性。 */
function letterFxMark(kind) {
  const layer = letterFxLayer();
  if (!layer || typeof layer.setAttribute !== "function") return;
  if (kind) layer.setAttribute("data-letter-fx", String(kind));
  else if (typeof layer.removeAttribute === "function") layer.removeAttribute("data-letter-fx");
}

/** 按层的 CSS 矩形给画布写像素宽高（CSS 管位置 / 大小，这里只管后备缓冲）。
 *  层的宽度是 0（牌桌视图还没上屏）⇒ 不写，等下一帧再看。 */
function letterFxSizeCanvas() {
  const canvas = letterFxCanvas;
  const layer = letterFxLayer();
  if (!canvas || !layer) return false;
  const rect = typeof layer.getBoundingClientRect === "function" ? layer.getBoundingClientRect() : null;
  const width = rect ? Number(rect.width) : 0;
  if (!(width > 0)) return false;
  const dpr = Math.min(2, Number(window.devicePixelRatio) || 1);
  const cssWidth = width * LETTER_FX_WIDTH_RATIO;
  const wantW = Math.max(1, Math.round(cssWidth * dpr));
  const wantH = Math.max(1, Math.round(cssWidth / LETTER_FX_ASPECT * dpr));
  if (canvas.width !== wantW || canvas.height !== wantH) {
    canvas.width = wantW;
    canvas.height = wantH;
  }
  return true;
}

/** 惰性建：层里的那张 canvas + `SGSLetterFX.create(…)`（模块缺件 / 建失败 ⇒ `null`）。 */
function letterFxEnsure() {
  const api = window.SGSLetterFX;
  const layer = letterFxLayer();
  if (!api || typeof api.create !== "function" || !layer) return null;
  if (!letterFxCanvas) {
    const node = typeof document.createElement === "function" ? document.createElement("canvas") : null;
    if (!node) return null;
    node.setAttribute("aria-hidden", "true");
    if (typeof layer.appendChild === "function") layer.appendChild(node);
    letterFxCanvas = node;
  }
  if (!letterFxApi) {
    try {
      letterFxApi = api.create(letterFxCanvas, { reduced: letterFxReduced() });
    } catch (error) {
      letterFxApi = null;
    }
  }
  return letterFxApi;
}

/** 停掉在播的**画面**（摘 rAF / 计时器 / 清画布），**不**开终局出口。
 *
 * 画面寿命由 `timing.clear` 决定，音轨寿命由 wav 自身的 `ended` 决定：三幕的 wav 都比
 * 画面长（开战 1.60 > 1.48 / 大捷 2.56 > 1.99 / 惜败 2.32 > 1.92），画面收场不能顺手把
 * 声音停掉，否则每次都会在结尾前被截断。收声只在换局 / 开新一幕 / 关「♪」时发生。 */
function letterFxStop() {
  const playing = letterFxPlaying;
  if (playing) {
    if (playing.frame && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(playing.frame);
    }
    if (playing.timer && typeof window.clearTimeout === "function") {
      window.clearTimeout(playing.timer);
    }
  }
  letterFxPlaying = null;
  letterFxExitArmed = false;
  if (letterFxApi && typeof letterFxApi.stop === "function") {
    try {
      letterFxApi.stop();
    } catch (error) {
      // 清屏失败也不留着这一帧：画面已经不属于这一局了。
    }
  }
  letterFxMark("");
}

/** 收掉战斗字效那一幕的**声音**（换局 / 开新一幕时用；画面自然收场不调它）。 */
function letterFxStopSound() {
  if (typeof letterSfxStop === "function") letterSfxStop();
}

/** 这一局此刻是不是**剧本战斗**（出口只给一颗「返回棋盘」）。
 *  判据是显示态 `state.script.battle`（与 `script-loadout.js:scriptBattleTableSync` 同一条），
 *  不是规则判据——胜负仍然只由服务端从记录流判。 */
function letterFxScriptBattle() {
  const battle = state.script && state.script.battle;
  return Boolean(
    battle && battle.sessionId && state.sessionId && battle.sessionId === state.sessionId,
  );
}

/** 终局出口那一面现在开着吗（`data-dialog` 认，别的面不算）。 */
function letterFxExitPanelOpen() {
  const dialog = $("script-confirm");
  if (!dialog || typeof dialog.getAttribute !== "function") return false;
  return dialog.getAttribute("data-dialog") === LETTER_FX_EXIT_DIALOG;
}

/** 收起终局出口（只在**自己那一面**开着时收——别人的面板窗不碰）。 */
function letterFxCloseExit() {
  if (!letterFxExitPanelOpen()) return false;
  if (typeof panelClose === "function") panelClose();
  return true;
}

/** 开终局出口面板。`note` 非空时写进脚注（建局失败的原因）；否则脚注空着。 */
function letterFxOpenExit(note) {
  if (typeof panelOpen !== "function") return null;
  letterFxExitArmed = false;
  return panelOpen({
    dialog: LETTER_FX_EXIT_DIALOG,
    // 强制选择面：没有关闭出口（关掉只是清 DOM，剧本战斗里就没有第二条出口了）。
    dismissible: false,
    size: "S",
    title: "",
    hint: "",
    body: [],
    footNote: note || "",
    actions: letterFxExitActions(),
  });
}

/** 「返回开局」：回开局页，**不销毁会话**（与顶栏「开局」同一条路——牌桌键还能点回去）。 */
function letterFxExitToLobby() {
  letterFxCloseExit();
  show("lobby");
  return null;
}

/** 「返回棋盘」：走剧本既有的那一条（回收会话 → 回棋盘 → 三选一 / 遗物 / 结算结果）。 */
function letterFxExitToBoard() {
  letterFxCloseExit();
  return typeof scriptBattleReturnToBoard === "function" ? scriptBattleReturnToBoard() : null;
}

/** 「新开一局」：复用开局页表单当前参数直接建局（斗地主照常出 5 选 1 候选窗）。
 *
 * 建局入口是 `lobby.js:startGame`（现在收一个 `null` 事件也能跑，并且**返回**失败原因）。
 * 成功 ⇒ 换会话（`startSessionView` 的开局批会放「开战」，顺手把这一面收掉）；
 * 失败 ⇒ 面板还开着，把原因写在脚注上（不静默）。 */
function letterFxExitNewGame() {
  if (typeof startGame !== "function") {
    letterFxCloseExit();
    return null;
  }
  const pending = startGame(null);
  if (!pending || typeof pending.then !== "function") return null;
  return pending.then((failure) => {
    if (!failure) return null;
    if (letterFxExitPanelOpen()) {
      const note = $("script-confirm-note");
      if (note) note.textContent = String(failure);
    }
    return null;
  });
}

/** 终局出口的按钮表（普通对战两颗、剧本战斗一颗）。 */
function letterFxExitActions() {
  if (letterFxScriptBattle()) {
    return [{ label: "返回棋盘", primary: true, run: letterFxExitToBoard }];
  }
  return [
    { label: "新开一局", primary: true, run: letterFxExitNewGame },
    { label: "返回开局", ghost: true, run: letterFxExitToLobby },
  ];
}

/** 这一幕平静收场：清台 → 该开终局出口就开。
 *
 * `kind` 是**这一声**的键：期间被新的一幕顶掉了就不许再收（收场只认当前在播的那一幕）。 */
function letterFxFinish(kind) {
  if (letterFxPlaying && letterFxPlaying.kind !== kind) return false;
  const armed = letterFxExitArmed;
  letterFxStop();
  if (kind !== "start" && armed) letterFxOpenExit("");
  return true;
}

/** 放一幕字效。`kind` ∈ `start` / `win` / `lose`；返回在播记录（没播成 = `null`）。 */
function letterFxPlay(kind) {
  const api = window.SGSLetterFX;
  if (!api || typeof api.create !== "function" || !api.timing || !api.timing[kind]) return null;
  const timing = api.timing[kind];
  // 减弱动效：**开战不出**（整局开头没有交代，玩家直接看到发牌即可）。
  if (letterFxReduced() && kind === "start") return null;
  letterFxStop();
  // 换幕才收声：画面自然收场（letterFxFinish）只清画面，音轨必须播到 wav 自己的 ended。
  letterFxStopSound();
  letterFxCloseExit();
  const fx = letterFxEnsure();
  if (!fx) return null;
  if (kind !== "start") letterFxExitArmed = true;
  if (typeof letterSfxPlay === "function") letterSfxPlay(kind);
  letterFxSizeCanvas();
  letterFxMark(kind);
  // 垫片（node 烟测）只断 DOM / 生命周期、不断言像素：`skill-ink-fx.js` 同一条开关，跳过烘 + 画。
  const skipPaint = Boolean(window.__sgsNoInkBake);
  if (letterFxReduced()) {
    // 只画落定帧（`timing.fade` = 淡出开始前的那一帧），不演淡出，终局出口立刻给。
    if (!skipPaint) {
      try {
        fx.draw(kind, timing.fade);
      } catch (error) {
        // 画面失败不影响出口。
      }
    }
    if (kind !== "start") {
      letterFxExitArmed = false;
      letterFxOpenExit("");
    }
    return null;
  }
  const startedAt = letterFxClock();
  const playing = { kind: kind, startedAt: startedAt, frame: 0, timer: 0 };
  letterFxPlaying = playing;
  if (!skipPaint) {
    const frame = (now) => {
      if (letterFxPlaying !== playing) return;
      const t = Math.max(0, (Number(now) - startedAt) / 1000);
      letterFxSizeCanvas();
      try {
        fx.draw(kind, t);
      } catch (error) {
        // 一帧画不出来不掐演出：后面的帧照走，寿命由计时器收。
      }
      if (letterFxPlaying === playing) playing.frame = window.requestAnimationFrame(frame);
    };
    playing.frame = window.requestAnimationFrame(frame);
  }
  // 寿命**由计时器决定**（不靠 rAF 自然停）：页面在后台时 rAF 会停，这一拍仍要按时收场。
  playing.timer = window.setTimeout(() => letterFxFinish(kind), Math.max(0, Math.round(timing.clear * 1000)));
  return playing;
}

/** `game_end` 记录到点（`session.js:stepPlayback` 与「胜利」语音同一行）。
 *
 * 判据只看**本地座位**在不在 `winners` 里（获胜方全部座位、**含已阵亡者**）：不看本人是否
 * 存活；平局（`winners` 为空）走惜败。与 `fireVictoryVoice` 是同一份判据。 */
function letterFxGameEnd(record) {
  if (!record || record.kind !== "game_end") return null;
  const view = typeof tableViewForRender === "function" ? tableViewForRender() : state.view;
  const snapshot = (view && view.snapshot) || (state.view && state.view.snapshot) || null;
  const seat = snapshot ? Number(snapshot.seat) : NaN;
  const winners = Array.isArray(record.winners) ? record.winners.map(Number) : [];
  return letterFxPlay(winners.includes(seat) ? "win" : "lose");
}

/** 终局事实的**兜底**（`session.js:commitView` 的 finished 分支）：
 * 字效还在播就等它淡出（`letterFxPlay` 的收场会开面板）；没有字效在播就立刻开——回到
 * 已终局的牌桌（回包无新记录）那条路因此不会停在没出口的只读牌桌上。
 * 字效本身**不**按 `finished` 补播（只在 `game_end` 记录到点响一次）。 */
function letterFxSync(view) {
  if (!view || view.finished !== true) return false;
  if (letterFxPlaying) return false;
  if (letterFxExitPanelOpen()) return false;
  return letterFxOpenExit("") !== null;
}

/** 换局 / 离桌清场：停 rAF 与计时器、清画布、收声、关掉终局出口。 */
function clearLetterFx() {
  letterFxStop();
  letterFxStopSound();
  letterFxCloseExit();
}

/* 首屏空闲时把三套字形预烘一遍（`warmup`），别让开战 / 终局那一拍卡一帧。
 * 垫片（node 烟测）里不烘（`__sgsNoInkBake`，与 `skill-ink-fx.js` 同一条开关）。 */
(function letterFxWarmup() {
  const api = window.SGSLetterFX;
  if (!api || typeof api.warmup !== "function") return;
  const run = () => {
    if (window.__sgsNoInkBake) return;
    for (const kind of LETTER_FX_KINDS) {
      try {
        api.warmup(kind);
      } catch (error) {
        // 烘不出来就第一次播时现算（`draw` 自己会 bake）。
      }
    }
  };
  if (typeof window.requestIdleCallback === "function") {
    window.requestIdleCallback(run);
  } else if (typeof window.setTimeout === "function") {
    window.setTimeout(run, 1200);
  }
})();

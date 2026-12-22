/* SGS 前端 · 考卷只读观战（ai-qeval 票 08 / spec §2.8）：入口 / 题注条 /「继续」/ 只读询问面。
 *
 * 数据面全在服务端：`POST /api/watch`（body = seed / seq / seat / version）由导演（ai_eval.watch）
 * 现导 / 复用一份检查点 run，会话重放到考试 seq 停住；视图载荷多一格 `watch`
 * （`paused` / `caption` / `detail` / `action` / `log_line` / `run` / `version` / `seat`）。
 * 这里只做三件：把入口表单 / URL 入口接上、按 `view.watch` 排版题注条并把「继续」接到普通
 * 的 `/api/sessions/<id>/answer`（动作 = `watch.action` 的引擎 Action JSON）、把只读询问面
 * 的控件收起。**不读记录流补事实、不自己算暂停点、不做上帝视角**。
 *
 * 加载顺序见 index.html（本文件排在 session / pending / table 之后、main.js 之前）。
 */
"use strict";

/* ------------------------------------------------------------ 查询串 */

/** 取 URL query 里的一项（不依赖 URLSearchParams：Node 烟测的 vm 垫片没有它）。 */
function watchQueryParam(search, name) {
  const pattern = new RegExp(`[?&]${name}=([^&#]*)`);
  const match = pattern.exec(String(search || ""));
  if (!match) return null;
  try {
    return decodeURIComponent(match[1].replace(/\+/g, " "));
  } catch (error) {
    return match[1];
  }
}

/* ------------------------------------------------------------ 入口 */

/** 观战入口面板的初值（开局页「观战」窗打开时调；不动用户已经填过的值）。 */
function watchPanelPrefill() {
  const seat = $("watch-seat");
  if (seat && !seat.value) seat.value = "0";
  const version = $("watch-version");
  if (version && !version.value) version.value = "HEAD";
  return null;
}

function watchInputText(id) {
  const node = $(id);
  return node && node.value !== undefined && node.value !== null ? String(node.value).trim() : "";
}

/** 入口的**唯一**请求口：`POST /api/watch` → 首个视图（`startSessionView` 切到牌桌）。
 *
 * 导演按 (seed, seq, seat, version) 现导 / 复用检查点 run，所以这里可能要等 1–3 秒；等待期
 * 把提示写在入口的 `#watch-hint` 与 `showPageNotice` 上，不阻塞别的请求。
 */
async function watchStart(input) {
  const seed = String((input && input.seed) ?? "").trim();
  const seq = String((input && input.seq) ?? "").trim();
  const seat = String((input && input.seat) ?? "0").trim();
  const version = String((input && input.version) || "HEAD").trim() || "HEAD";
  const hint = $("watch-hint");
  const fail = (message) => {
    if (hint) hint.textContent = message;
    showPageNotice(message);
    return null;
  };
  if (!/^\d+$/.test(seed) || !/^\d+$/.test(seq) || !/^\d+$/.test(seat)) {
    return fail("观战失败：种子 / 考试 seq / 作答座位都要是整数");
  }
  if (hint) hint.textContent = "正在导检查点 run（重放到考试 seq）…";
  showPageNotice("正在准备考卷观战…");
  try {
    // **种子必须按字符串走**：这些种子是 19 位整数，超出 JS 的安全整数（2^53-1），
    // `Number(seed)` 会把末几位四舍五入（11180427505710402780 → …04000）⇒ 重放出另一局、
    // 报「没有 seq 的考试点」。入口键就是 `seed:seq:seat` 三个数字串（与报告链接同一形状）。
    const key = `${seed}:${seq}:${seat}`;
    const body = await post("/api/watch", { key, version });
    if (hint) hint.textContent = "";
    // 换会话 + 切牌桌只有一份实现（与开局 / 剧本战斗同一条口）。
    startSessionView(body);
    return body;
  } catch (error) {
    return fail(`观战失败：${error.message}`);
  }
}

function watchStartFromForm() {
  return watchStart({
    seed: watchInputText("watch-seed"),
    seq: watchInputText("watch-seq"),
    seat: watchInputText("watch-seat") || "0",
    version: watchInputText("watch-version") || "HEAD",
  });
}

/** URL 入口（报告里的观战链接）：`?watch=<seed>:<seq>:<seat>&version=<ref>`。
 *
 * 启动时（`main.js:wire()` 末尾）跑一次；把入口表单也填成同一份值，方便看 / 再点一次。
 */
function watchBootFromQuery() {
  const search = (typeof location !== "undefined" && location.search) || "";
  if (!/[?&]watch=/.test(search)) return null;
  const key = String(watchQueryParam(search, "watch") || "");
  const parts = key.split(":");
  if (parts.length !== 3) {
    showPageNotice("观战链接的入口键必须是 seed:seq:seat");
    return null;
  }
  const version = String(watchQueryParam(search, "version") || "HEAD");
  const [seed, seq, seat] = parts;
  const fill = (id, value) => {
    const node = $(id);
    if (node) node.value = value;
  };
  fill("watch-seed", seed);
  fill("watch-seq", seq);
  fill("watch-seat", seat);
  fill("watch-version", version);
  return watchStart({ seed, seq, seat, version });
}

/* ------------------------------------------------------------ 题注条 */

/** 题注条的唯一重绘口（读 `state.view.watch`）：暂停时出题注 +「继续」，终局写「观战结束」。 */
function syncWatchBar() {
  const bar = $("t-watch");
  if (!bar) return null;
  const view = state.view || null;
  const watch = (view && view.watch) || null;
  if (!watch) {
    bar.hidden = true;
    bar.setAttribute("data-paused", "false");
    return null;
  }
  bar.hidden = false;
  const captionNode = $("t-watch-caption");
  const detailNode = $("t-watch-detail");
  const button = $("t-watch-continue");
  // 回放 / 提交在飞时不给点「继续」：那一刻面板上的还是上一问，点了只会 409。
  const paused = Boolean(watch.paused) && !state.playback && !state.submitBusy;
  const finished = Boolean((view && view.finished) || watch.finished);
  bar.setAttribute("data-paused", String(paused));
  if (paused) {
    if (captionNode) captionNode.textContent = watch.caption || "";
    if (detailNode) detailNode.textContent = watch.detail || "";
    if (button) {
      button.hidden = false;
      button.disabled = false;
    }
    return watch;
  }
  if (finished) {
    if (captionNode) captionNode.textContent = `观战结束：${watch.caption || ""}`;
    if (detailNode) detailNode.textContent = watch.detail || "";
  } else {
    if (captionNode) {
      captionNode.textContent =
        `观战：${watch.version || ""} · 座位 ${watch.seat} · 考试 seq ${watch.seq}`;
    }
    if (detailNode) detailNode.textContent = watch.caption || "";
  }
  if (button) {
    button.hidden = true;
    button.disabled = true;
  }
  return watch;
}

/** 只读观战的询问面（到考试 seq 暂停）：**不铺可点控件**，只留这一问的问法。 */
function renderWatchPaused(view) {
  const pending = (view && view.pending) || null;
  const requirement = (pending && pending.context && pending.context.requirement) || null;
  const prompt = pending ? (requirement || pending.prompt || "") : "";
  const promptNode = $("t-prompt");
  if (promptNode) promptNode.textContent = prompt || "（考试点）";
  if (typeof setActionLabels === "function") setActionLabels(false, false);
  if (typeof resetRightActions === "function") resetRightActions();
  if (typeof resetCountdown === "function") resetCountdown();
  if (typeof syncDialog === "function") syncDialog();
  if (typeof enforceActionFreeze === "function") enforceActionFreeze();
  syncWatchBar();
  return view ? view.watch || null : null;
}

/** 「继续」：把侧车里的那条引擎 Action 走**普通** `/answer` 提交（网页 /answer 的 parse_action）。 */
async function watchContinue() {
  const view = state.view;
  const watch = view && view.watch;
  if (!watch || !watch.paused || state.playback || state.submitBusy) return null;
  const button = $("t-watch-continue");
  if (button) button.disabled = true;
  state.submitBusy = true;
  try {
    const body = await post(
      `/api/sessions/${state.sessionId}/answer?after=${state.cursor}&logs=${state.logSeq}&display=${Number(state.displaySeq) || 0}`,
      { action: watch.action },
    );
    state.submitBusy = false;
    applyView(body);
    return body;
  } catch (error) {
    state.submitBusy = false;
    if (button) button.disabled = false;
    syncWatchBar();
    if (typeof setAskChoice === "function") {
      setAskChoice(`观战继续失败：${error.message}`, ASK_CHOICE_VERDICT_TTL_MS);
    }
    return null;
  }
}

/* ------------------------------------------------------------ 装配 */

(function wireWatch() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  on("btn-lobby-watch", () => {
    if (typeof openLobbyWindow === "function") openLobbyWindow("watch");
  });
  on("btn-watch-start", () => watchStartFromForm());
  on("t-watch-continue", () => watchContinue());
})();

/* SGS 前端 · 应答：倒计时、Action 组装、提交 / 托管 / 清空。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/** 倒计时着色分界（剩余 / 总时限）：≤ 20% 红、≤ 50% 黄、其余绿；最后 5 秒必红 + 闪烁。 */
const COUNTDOWN_RED_AT = 0.2;
const COUNTDOWN_YELLOW_AT = 0.5;
const COUNTDOWN_BLINK_SECONDS = 5;

/** 观星排列**提前**多少秒自动提交（票 07 / spec D9.3）。
 *
 * 为什么要提前：客户端的倒计时锚点（`state.pendingClock.receivedAt`）是**第一次渲染**
 * 这一问的本地时刻，比服务端的 `pending_since` 晚（服务端在响应发出前就起表，客户端还要
 * 等事件回放播完才渲染；实测普通响应约 0.2–1.0 秒）；而 `serve.py:advance_clock` 在每次
 * 取增量 GET（每 1.2 秒轮询一次）里判超时，到点后先代答、后到的 POST 会 409。故必须比
 * **本机**剩余时间提前一点发：2 秒 ≥ 1 秒 tick 粒度 + 正常回放 / 网络偏差，触发时服务端
 * 通常还剩约 1–2 秒，抢在 `advance_clock` 之前。取 1.5 秒在 0.5 秒步长 + 多记录回放时
 * 余量太薄；2 秒是既够早又不至于在玩家还在摆牌时误触的值。
 */
const ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS = 2;

/** 剩余秒 → 进度条颜色阶段（纯函数：便于烟测钉住三色与闪烁边界）。 */
function countdownPhase(remain, total) {
  const left = Number(remain);
  const limit = Number(total);
  if (!Number.isFinite(left) || !Number.isFinite(limit) || limit <= 0) return "off";
  if (left <= 0) return "red";
  const ratio = left / limit;
  if (left <= COUNTDOWN_BLINK_SECONDS || ratio <= COUNTDOWN_RED_AT) return "red";
  if (ratio <= COUNTDOWN_YELLOW_AT) return "yellow";
  return "green";
}

function resetCountdown() {
  const box = $("t-countdown");
  if (box) {
    box.hidden = true;
    box.setAttribute("data-phase", "off");
    box.classList.remove("blink");
  }
  const timer = $("t-timer");
  if (timer) timer.textContent = "";
  const fill = $("t-timer-fill");
  if (fill) {
    fill.style.width = "0%";
  }
  const label = $("t-default-label");
  if (label) label.textContent = "";
}

/** 这一问按本机锚点还剩几秒；`null` = 不是本机上有时限的询问。 */
function arrangeAutoSubmitRemain(view) {
  const pending = view && view.pending;
  const timeout = view ? Number(view.timeout_seconds) : NaN;
  if (!pending || !Number.isFinite(timeout) || timeout <= 0) return null;
  const received = state.pendingClock.receivedAt;
  if (!received) return null;
  return timeout - (Date.now() - received) / 1000;
}

/** 观星排列是否**到了该自动提交**的时刻（票 07 / spec D9.3 的唯一例外）。
 *
 * 只对 `pending.kind === "ARRANGE"` 为真；其余询问（含到时限）永远返回 false ⇒ 前端
 * 仍然零请求。另外四条闸门：
 *  - `pending.seq` 已自动提交过（`state.arrangeAutoSeq`）⇒ 不再发第二次；
 *  - 提交在飞（`state.submitBusy`）⇒ 让路，不并发；
 *  - 回放 / 不是自己的询问 / 已结束 / 无时限 ⇒ 不代答；
 *  - 本地排列还没排成完整顺序（`arrangeAction` 为 null，含规格缺失）⇒ 没有可提交的
 *    `ArrangeCards`，交给服务端默认，不发半截请求。
 *
 * 提前量见 :data:`ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS`：本机剩余时间 ≤ 2 秒即触发，
 * 不等 `remain === 0`（那时服务端的轮询 GET 往往已先代答）。
 */
function arrangeAutoSubmitDue(view) {
  const pending = view && view.pending;
  if (!pending || pending.kind !== "ARRANGE") return false;
  // 只回答**界面上当前这一问**：测试 / 旧视图调用 renderCountdown 不会替别的视图提交。
  if (view !== state.view) return false;
  if (state.playback || (view && view.finished)) return false;
  if (!isOwnPending(pending, view)) return false;
  if (state.arrangeAutoSeq === pending.seq) return false;
  if (state.submitBusy || state.preactivation) return false;
  const remain = arrangeAutoSubmitRemain(view);
  if (remain === null || remain > ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS) return false;
  return arrangeAction(pending) !== null;
}

/** 到点就提交**一次**当前排列；返回 `false`（没到点 / 不能提交）或提交的 Promise。
 *
 * 先落 `state.arrangeAutoSeq = pending.seq` **再**发请求：即使请求失败、或同一 tick 里
 * 又被重复调用，也不会重试（服务端的 `advance_clock` 超时代答是安全网）。409 的刷新
 * 由 :func:`submitAction` 的既有分支处理。
 */
function maybeAutoSubmitArrange(view) {
  if (!state.sessionId) return false;   // 合成载荷 / 尚未建局：不朝不存在的会话发请求
  if (!arrangeAutoSubmitDue(view)) return false;
  state.arrangeAutoSeq = view.pending.seq;
  return submitAction();
}

/** 多选选项的最终答案动作（jie-feng-batch2 票 01a）：本地勾选 → 候选里那条 `SelectOptions`。
 *
 *  找不到同样的集合时返回 `null`（界面不发明动作；例如勾选数低于 `min_selected`），
 *  右端「提交」因此保持灰着——与计数式分配同一条"只提交候选里有的那一条"纪律。
 *  **不枚举档**（`pending.structural`，yijiang-2014-round2 票 21）是例外：那一档候选里
 *  只有骨架，集合由本地选择拼出，服务端按形状谓词校验（见 :func:`selectOptionsAction`）。
 */
function multiSelectAction(pending) {
  return selectOptionsAction(pending, multiSelectChoices(pending));
}

/** 本地选中集合 → 要上行的 `SelectOptions`（`multiSelectAction` / `seatMultiAction` 的唯一实现）。
 *
 *  两个多选面只差"集合从哪来"：勾选面读 `state.multiSelect`，座位面读
 *  `state.selectedTargets`（`pending.js:seatMultiChoices`）。"只在候选里查、不自己拼 Action"
 *  这一条对两面同时成立，故拼装只写这一处。
 *
 *  **不枚举档**（`pending.structural`，yijiang-2014-round2 票 21）是这条纪律的**唯一**
 *  让开处（与 `ARRANGE` 的不枚举档同姿态）：那一档服务端只下发一条**骨架候选**（子集数
 *  组合爆炸，8 人局 × 上限 4 是 162 条），答案由界面按本地选择拼出来——形状（池内 /
 *  无重复 / 无置灰 / 长度在 `[min, max]` 内）由服务端 `is_legal_option_set` 裁决，界面
 *  不另写一份规则；`choices` 已按 `pending.options` 原序（常规结算顺序）。
 */
function selectOptionsAction(pending, wanted) {
  const candidates = (pending && pending.legal_actions) || [];
  const found = candidates.find(
    (candidate) => candidate.kind === "SelectOptions"
      && JSON.stringify(candidate.choices || []) === JSON.stringify(wanted),
  );
  if (found) return found;
  if (!pending || pending.structural !== true) return null;
  return { kind: "SelectOptions", choices: wanted.slice(), answers_seq: pending.seq };
}

/** 座位多选面（W1）的最终答案动作：本地选中的座位 → 候选里那条 `SelectOptions`。
 *
 *  与 :func:`multiSelectAction` 同形（同一个查找实现）：数量不在 `[min, max]` 内时
 *  自然查不到 ⇒ 右端「提交」保持灰着。一次提交送**全部**选中座位——不是"选一个提交一次"
 *  的循环面（用户 2026-11-09 对【秉壹】的裁定 Q-W1）。
 */
function seatMultiAction(pending) {
  return selectOptionsAction(pending, seatMultiChoices(pending));
}

/** 票 05：计数式分配的最终答案动作——本地计数 → 候选里那条 `Distribute`。
 *
 *  空计数（一个点都没分）是最小键那条候选，故"随时可提交"天然成立：`buildAction`
 *  永不为空 ⇒ 右端「提交」恒可点。找不到同一条候选时返回 `null`（界面不发明动作）。
 */
function distributionAction(pending) {
  const counts = distributionCounts(pending);
  const pairs = Object.keys(counts || {})
    .map((key) => [Number(key), Number(counts[key]) || 0])
    .filter(([, count]) => count > 0)
    .sort((left, right) => left[0] - right[0]);
  const wanted = JSON.stringify(pairs);
  return ((pending && pending.legal_actions) || []).find(
    (candidate) => candidate.kind === "Distribute"
      && JSON.stringify(
        (candidate.counts || []).map(([seat, count]) => [Number(seat), Number(count)]),
      ) === wanted,
  ) || null;
}

/** 票 05：到了**该自动提交当前计数**的时刻吗（与观星 / 涉猎同一个提前量）。 */
function distributionAutoSubmitDue(view) {
  const pending = view && view.pending;
  if (!pending || pending.kind !== "DISTRIBUTE") return false;
  if (view !== state.view) return false;
  if (state.playback || (view && view.finished)) return false;
  if (!isOwnPending(pending, view)) return false;
  if (state.distributionAutoSeq === pending.seq) return false;
  if (state.submitBusy || state.preactivation) return false;
  const remain = arrangeAutoSubmitRemain(view);
  if (remain === null || remain > ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS) return false;
  return buildAction() !== null;
}

/** 票 05：到点就把**当前计数**提交出去（服务端先到点则按全 0 代答）。 */
function maybeAutoSubmitDistribution(view) {
  if (!state.sessionId) return false;
  if (!distributionAutoSubmitDue(view)) return false;
  state.distributionAutoSeq = view.pending.seq;
  return submitAction();
}

/** 票 01：涉猎的选牌面到了**该自动提交当前选择**的时刻吗（与观星同一个提前量）。
 *
 * 用户裁定"提交、超时或放弃完全相同，会获得当前已经排列好的获得牌"：服务端看不到本地
 * 选择，只能由前端在剩余 ≤2 秒时把**当前**选择发出去；服务端先到点则按空选择（0 张）
 * 代答（`legal_actions[0]` = 空 picks）。四条闸门与 :func:`arrangeAutoSubmitDue` 同形。
 */
function suitAutoSubmitDue(view) {
  const pending = view && view.pending;
  if (!pending || !isSuitPickStep(pending)) return false;
  if (view !== state.view) return false;
  if (state.playback || (view && view.finished)) return false;
  if (!isOwnPending(pending, view)) return false;
  if (state.suitAutoSeq === pending.seq) return false;
  if (state.submitBusy || state.preactivation) return false;
  const remain = arrangeAutoSubmitRemain(view);
  if (remain === null || remain > ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS) return false;
  return buildAction() !== null;
}

/** 到点就提交**一次**当前选择（先落 `suitAutoSeq` 再发请求，失败不重试）。 */
function maybeAutoSubmitSuit(view) {
  if (!state.sessionId) return false;
  if (!suitAutoSubmitDue(view)) return false;
  state.suitAutoSeq = view.pending.seq;
  return submitAction();
}

/** 倒计时（U1-03）：进度条 + 剩余秒 + 默认动作；只显示**自己的**人类询问。
 *
 * 时间锚点住在 `state.pendingClock`（同一 `pending.seq` 轮询刷新不重置）。真正
 * 代答在服务端（`timeout.py`）；本函数对**所有非排列询问**都只读，不提交、不刷新、
 * 不碰 `legal_actions`。**两个例外**：观星排列（`ARRANGE`）与涉猎的按花色取牌
 * （`SELECT_CARDS + max_per_suit`）——到时限前
 * :data:`ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS` 秒，前端自动提交一次当前选择
 * （spec D9.3 / 票 07；票 01 的涉猎同一条"当前选择"语义）。
 */
function renderCountdown(view) {
  const box = $("t-countdown");
  const timer = $("t-timer");
  if (!box || !timer) return;
  const pending = view && view.pending;
  const timeout = view ? view.timeout_seconds : null;
  if (
    !pending
    || !isOwnPending(pending, view)
    || timeout === null || timeout === undefined || Number(timeout) <= 0
    || state.playback
    || (view && view.finished)
  ) {
    resetCountdown();
    return;
  }
  const total = Number(timeout);
  // 服务端用的是单调时钟，与浏览器时钟不可比；这里只用"第一次见到这一问的本地时刻 + 时限"。
  const received = state.pendingClock.receivedAt || Date.now();
  const remain = Math.max(0, total - (Date.now() - received) / 1000);
  const phase = countdownPhase(remain, total);
  box.hidden = false;
  box.setAttribute("data-phase", phase);
  box.classList.toggle("blink", remain > 0 && remain <= COUNTDOWN_BLINK_SECONDS);
  const fill = $("t-timer-fill");
  if (fill) {
    const ratio = Math.max(0, Math.min(1, remain / total));
    fill.style.width = `${(ratio * 100).toFixed(1)}%`;
  }
  timer.textContent = remain > 0
    ? `剩余 ${Math.ceil(remain)} 秒`
    : "已到时限，服务端即将代答";
  const label = $("t-default-label");
  if (label) {
    label.textContent = (pending.prompt_display && pending.prompt_display.default_label) || "";
  }
  // 票 07 / 票 01：两个前端代答例外——排列与涉猎的按花色取牌（其它询问恒 false，零请求）。
  // 返回**提交的 Promise**（不是 true）：调用方 `await renderCountdown(...)` 要等 POST 回来，
  // 否则 409 的刷新还没发生就被断言"没刷新"。
  const arranging = maybeAutoSubmitArrange(view);
  if (arranging) return arranging;
  const suiting = maybeAutoSubmitSuit(view);
  if (suiting) return suiting;
  const distributing = maybeAutoSubmitDistribution(view);
  if (distributing) return distributing;
  return false;
}

/* ------------------------------------------------------------------ 提交 */

/** 提示区右端 / 左端的四个操作键（U2-03 的冻结范围）。 */
const ACTION_BUTTON_IDS = ["btn-submit", "btn-cancel", "btn-end-phase", "btn-pass"];

/** 冻结四键：请求在飞期间**全部** disabled；快照留到请求结束，失败时原样恢复。 */
function freezeActionButtons() {
  if (state.actionFreeze) return;
  state.actionFreeze = ACTION_BUTTON_IDS.map((id) => {
    const button = $(id);
    return {
      id,
      disabled: button.disabled,
      hidden: button.hidden,
      text: button.textContent,
    };
  });
  enforceActionFreeze();
}

/** 在飞期间任何重绘之后再把四键压回 disabled（`renderPending` 末尾调用）。 */
function enforceActionFreeze() {
  if (!state.actionFreeze) return;
  for (const id of ACTION_BUTTON_IDS) {
    const button = $(id);
    if (button) button.disabled = true;
  }
}

/** 解除冻结。``restore`` = 恢复点击前那一面（失败且界面没有换掉时）；
 *  重新渲染过的界面会先丢弃快照，四键状态由那次渲染决定。 */
function releaseActionButtons(restore) {
  const snapshot = state.actionFreeze;
  state.actionFreeze = null;
  if (!restore || !snapshot) return;
  for (const saved of snapshot) {
    const button = $(saved.id);
    if (!button) continue;
    button.disabled = saved.disabled;
    button.hidden = saved.hidden;
    button.textContent = saved.text;
  }
}

/** 这一问此刻**实际**处于保留模式吗（hand-stack 票 03）。
 *
 *  `state.keepMode` 只是"玩家按过那个键"；保留模式还要**入口成立**——`pending.pickable`
 *  在场且 `0 < 留 < 弃`（`card-face.js:discardKeepCap`）。不成立（键缺席 / 合成 / 旧载荷 /
 *  这一问根本不该给这个档）⇒ 一律按弃置模式算，与 `discardPickAllowed` 同一条 fail-closed 口径。
 */
function discardKeepActive(pending) {
  return Boolean(state.keepMode) && discardKeepCap(pending) !== null;
}

/** 弃牌询问的**唯一派生**（hand-stack 票 03 / spec §3.2、§6-3）：两种模式都归到
 *  "最终要弃置的集合"，并给出这一模式的封顶 / 还差几张 / 能不能交。
 *
 *  - **弃置模式**（今天的行为）：`discard = picks ∩ 可弃池`，`cap = pending.count`
 *    （还要弃几张）；
 *  - **保留模式**：`discard = 可弃池 − picks`，`cap = 可弃数 − pending.count`
 *    （= 手牌上限，也就是要留下几张）。
 *
 *  `keep` = 这一模式里"留下"的集合：保留模式 = 点过的那些（∩ 池）；弃置模式 = 池 − 点过
 *  的那些。`ok` = 这一模式凑齐了没有（保留模式还要求补集正好 = count，派生算错时提交键
 *  灰着而不是交错）。`pending.pickable` 缺席 ⇒ 没有保留模式：按弃置模式算、池不设约束
 *  （键的缺席是保证，与票 02 同一口径）。
 *
 *  **三个消费者同读**：`card-face.js:cardFace`（可点 / 已选）、
 *  `interaction.js:toggleDiscardPick`（收放 + 封顶）、本文件 `buildAction`（送哪一条）。
 *  改判据只改这一处（照 `preactivationSubmitAllowed` 的单实现先例）。
 */
function discardPlan(pending, picks, keepMode) {
  const count = Math.max(0, Number((pending && pending.count) || 0));
  const pool = discardPickable(pending);
  const clicked = Array.isArray(picks) ? picks : [];
  const clickedSet = new Set(clicked.map((id) => String(id)));
  const keep = Boolean(keepMode) && pool !== null;
  // 池保持服务端下发的顺序（票 02：升序 card_id）；保留模式的补集只在这里成集，
  // 上行顺序由 `buildAction` 按 `self_hand` 重排（`DiscardCards.cards` 的顺序有义）。
  const poolIds = pool === null
    ? null
    : (Array.isArray(pending.pickable) ? pending.pickable.slice() : Array.from(pool));
  const discard = keep
    ? poolIds.filter((id) => !clickedSet.has(String(id)))
    : clicked.filter((id) => pool === null || pool.has(String(id)));
  const kept = keep
    ? clicked.filter((id) => pool.has(String(id)))
    : (poolIds === null ? [] : poolIds.filter((id) => !clickedSet.has(String(id))));
  const cap = keep ? Math.max(0, poolIds.length - count) : count;
  return {
    discard,
    keep: kept,
    cap,
    need: Math.max(0, cap - clicked.length),
    ok: keep ? clicked.length === cap && discard.length === count : discard.length === count,
  };
}

function buildAction() {
  const pending = state.view.pending;
  if (!pending) return null;
  // 预发动（W4-1）：确认 = **复合动作**，由清单的本地答案拼出（不在 `legal_actions` 里；
  // 服务端校验器按同一份步骤声明验）。取消走 :func:`cancelOrClear` 的本地分支。
  if (state.preactivation) return buildPreativationAction(pending, state.preactivation);
  // 排列（W6-03）：由服务端下发的 `arrange` 规格 + 本地双行布局拼一条 `ArrangeCards`。
  // **键序**必须是 answers_seq 在前（见 :func:`arrangeAction`），否则下面的逐字段自检会拒。
  if (pending.kind === "ARRANGE") return arrangeAction(pending);
  // 计数式分配（票 05）：按本地计数拼出候选里那条 `Distribute`（不手拼服务器没发的东西）。
  if (pending.kind === "DISTRIBUTE") return distributionAction(pending);
  // 多选选项（jie-feng-batch2 票 01a）：按本地勾选拼出候选里那条 `SelectOptions`。
  // 座位多选面（W1）是同一个动作、另一份本地集合（`state.selectedTargets`）；右端「放弃」
  // 送出的仍是候选里那条 `Pass`（「至多」可放弃的步，放弃 ≠ 空集合）。
  if (pending.kind === "SELECT_OPTIONS") {
    if (!isSeatMultiStep(pending)) return multiSelectAction(pending);
    const chosen = state.selectedOption === null
      ? null
      : (pending.legal_actions || [])[state.selectedOption];
    if (chosen && chosen.kind === RIGHT_ACTION_KINDS.pass) return chosen;
    return seatMultiAction(pending);
  }
  const actions = pending.legal_actions;
  // 选择面的候选里**没有**具体 picks（引擎只发一条骨架），要按已点槽位补上。
  //
  // **顺序无关**（2026-11-03 实机报障）：候选由引擎按 `combinations(...)` 枚举 ⇒ 面内位置
  // **升序**；而 `state.picks` 记的是**点击顺序**。多选面（≥2 张：业炎的四色成本 / 界遗计
  // 一次两张 / 涉猎）从右往左点会拼出降序 picks，逐字段自检找不到那条候选 ⇒ 「选择非法」、
  // 提交键永远灰着。选牌语义是**集合**（"这四张"不关心先后），故这里按升序规范化，与弃牌
  // 分支 `state.picks.slice().sort(...)` 的既有口径一致。
  const canonicalPicks = () => state.picks.slice().sort((left, right) => left - right);
  const withPicks = (action) => (action.kind === "SelectCards" ? Object.assign({}, action, { picks: canonicalPicks() }) : action);
  // 弃牌阶段：候选带的是 `cards`（不是单张 `card`），按"已选手牌集合"反查那一条。
  // 这条必须在 `directAction` **之前**：弃牌可能恰好只有一条候选（必须全弃），
  // 但那也不该在玩家点牌之前就显示成"将提交"。
  if (isDiscardPick(pending)) {
    // hand-stack 票 03：两种模式（点要弃的 / 点要留的）都先归到**同一份** `discardPlan`；
    // 没凑齐（含"要弃的那一档没点够 count"）⇒ 不造动作（提交键灰着、交不出去，绝不交错）。
    const plan = discardPlan(pending, state.picks, discardKeepActive(pending));
    if (!plan.ok) return null;
    // hand-stack 票 05：线上候选只有一副**骨架**（`pending.structural`，cards 为空），
    // 集合由界面按 `snapshot.self_hand` 自己拼、服务端在收答案时按**成员判定**裁决。
    // `DiscardCards.cards` 是 tuple，**顺序有义**：`_discard` 按 `player.hand` 顺序枚举
    // `combinations`，而 `self_hand` 是同一份手牌顺序 ⇒ 这里必须**按 self_hand 顺序**过滤
    // （不能按点击顺序 / card_id 排序：那样拼出来的是另一条，不在候选里、提交被拒）。
    // 保留模式送的是 `plan.discard`（池 − 点过的）——同样只在这个顺序下成一条。
    // 每张只带 `core.js:CARD_REF_KEYS` 九个键（`bareCardRef`）：服务端 `CardRef` 是
    // `extra="forbid"`，多一个展示字段就被拒。手牌面先建**一次** Map，不逐张 find。
    if (pending.structural === true) {
      const hand = (state.view && state.view.snapshot && state.view.snapshot.self_hand) || [];
      const byId = new Map(hand.map((card) => [card.card_id, card]));
      const chosen = new Set(plan.discard.map((id) => String(id)));
      const cards = hand
        .filter((card) => chosen.has(String(card.card_id)))
        .map((card) => bareCardRef(byId.get(card.card_id)));
      // 派生里的牌不在手牌里（旧快照 / 时钟错位）⇒ fail-closed，不送半截集合。
      if (cards.length !== plan.discard.length) return null;
      return { kind: "DiscardCards", cards, answers_seq: pending.seq };
    }
    // 合成 / 没有 `structural` 的旧载荷：保持今天的"在候选里按集合反查"，一个字不变。
    const mine = plan.discard.slice().sort((a, b) => a - b).join(",");
    return actions.find(
      (candidate) =>
        candidate.kind === "DiscardCards"
        && (candidate.cards || []).map((card) => card.card_id).sort((a, b) => a - b).join(",") === mine,
    ) || null;
  }
  // 唯一且不需要选目标的候选（放弃 / 结束阶段 / 唯一的无目标响应牌）：直接就是它。
  // 这条必须在手选分支**之前**——`renderKind` 对同一个询问也返回 `direct`，
  // 否则界面显示"将提交：放弃"、而 `buildAction()` 在手选模式下因为没有焦点而返回 null。
  const only = directAction(pending);
  if (only) return withPicks(only);
  // 「是否发动」的**默认候选**（yijiang-2014-round2 票 15）：服务端只对**显式声明**的技能
  // 下发 `pending.default_choice === "activate"`（界【渐营】① 是唯一 opt-in）。玩家没选任何
  // 候选时，「提交」就是同意发动——返回候选里那条 `ActivateSkill`，不手拼 Action。
  // 其余「是否发动」（苦肉 / 洛神 / …）**没有这个键** ⇒ 不命中，行为逐字节不变。
  // 只认**唯一**那条 `ActivateSkill`：多条候选是"选一条发动"的面（`renderActivationFace`），
  // 界面不替玩家挑；那种面本来也不接「提交」。
  if (state.selectedOption === null && pending.default_choice === "activate") {
    const activates = actions.filter((action) => action.kind === "ActivateSkill");
    if (activates.length === 1) return withPicks(activates[0]);
  }
  // **显式选中的候选优先于手选**：技能按钮（`ActivateSkill`）住在出牌阶段的候选里，
  // 点了它就是"我就要发这个技能"——它没有焦点也没有目标，走手选分支会返回 null。
  if (state.selectedOption !== null) {
    const action = actions[state.selectedOption];
    if (!action) return null;
    if (action.kind === "SelectCards") return withPicks(action);
    if (action.kind === "DiscardCards") {
      // 弃牌候选带的是 `cards`（不是单张 `card`），故按"已选牌集合"找那一条。
      const mine = state.picks.slice().sort((a, b) => a - b).join(",");
      return actions.find(
        (candidate) =>
          candidate.kind === "DiscardCards"
          && (candidate.cards || []).map((card) => card.card_id).sort((a, b) => a - b).join(",") === mine,
      ) || null;
    }
    return action;
  }
  if (isHandPick(pending)) {
    // 手选路径：焦点 + 已选目标 → 在候选里**查**那一条（不自己拼 Action）。
    if (state.focusCardId === null) return null;
    if (!isLegalCombo(pending, state.focusCardId, state.selectedTargets)) return null;
    // 焦点是玩家点的**实体牌**；转化技下要提交的是它对应的**虚拟牌**（`entry.card`）。
    const entry = cardEntry(pending, state.focusCardId);
    if (!entry) return null;
    // **点击顺序优先**（M5-bugfix / 铁索连环）：声明了 `preserve_target_order` 的牌把
    // 两种顺序都发成候选，玩家点的那个顺序才是要结算的顺序。普通牌（多目标【杀】）只有
    // 升序候选，第一条查找落空后由下面的排序匹配兜住——不是前端规则，只是"先在候选里
    // 找原样那一条，找不到再按集合找"。
    const clicked = state.selectedTargets.slice();
    const sorted = clicked.slice().sort((a, b) => a - b);
    const isTargetStep = (action) =>
      action.card
      && String(action.card.card_id) === String(entry.card.card_id)
      && (action.kind === "UseCard" || action.kind === "PlayCard" || action.kind === "SubstituteJudgeCard");
    const inClickOrder = (action) => {
      const targets = (action.targets || []);
      return targets.length === clicked.length
        && targets.every((seat, index) => seat === clicked[index]);
    };
    const inAnyOrder = (action) =>
      (action.targets || []).slice().sort((a, b) => a - b).join(",") === sorted.join(",");
    return actions.find((action) => isTargetStep(action) && inClickOrder(action))
      || actions.find((action) => isTargetStep(action) && inAnyOrder(action))
      || null;
  }
  return null;
}

/** 提示条右端的两个动作按钮：选中候选里的那条 `EndPhase` / `Pass` 并提交。
 *
 * 「放弃」严格**一击即弃**（U2-03）：提交前**不重绘**（不重铺候选 / 选项），POST 在飞时
 * 四键冻结；被拒（400 / 409）回到点击前的内部选择与四键状态。合成载荷 / 尚未建局
 * （`state.sessionId` 为空）时只留下内部选中态，不朝不存在的会话发请求。
 * 提交的仍是**原样取自** `legal_actions` 的那一条——前端不自己拼 Action。
 *
 * **排列（票 07）**：`ARRANGE` 的右端「放弃」（若该技能真给了 `Pass`）不是送出 `Pass`，
 * 而是与「确认」等价地提交**当前排列**（`buildAction` 对 `ARRANGE` 优先返回
 * `ArrangeCards`）。引擎当前的观星排列是强制的（无 `Pass`），故这个按钮根本不出现。
 */
async function submitRightAction(kind) {
  if (state.playback || state.submitBusy) return;
  const pending = state.view ? state.view.pending : null;
  // 票 01：涉猎的右端「放弃」**不是一条候选**——它与「提交」同义（提交当前选择），
  // 故不查 `rightActionIndex`，直接走同一条提交路径（`buildAction` 按 `state.picks` 造）。
  if (kind === RIGHT_ACTION_KINDS.pass && pending && isSuitPickStep(pending)) {
    await submitAction();
    return;
  }
  const index = rightActionIndex(pending, kind);
  if (index < 0) return;
  // 票 07：排列没有可用布局（规格缺失 / 顺序不完整）时不要退回成"送 Pass"。
  if (pending && pending.kind === "ARRANGE" && kind === RIGHT_ACTION_KINDS.pass
    && !arrangeAction(pending)) {
    setAskChoice("排列不可用，请刷新", ASK_CHOICE_VERDICT_TTL_MS);
    return;
  }
  // 先留一份**点击前**的选择快照：失败时原样还回去（界面 DOM 本来就没动）。
  const before = selectionSnapshot();
  state.selectedOption = index;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    // 合成载荷 / 尚未建局：只同步内部选中态与按钮状态，不发请求、也不重绘内容区。
    refreshSubmit(pending);
    renderRightActions(pending, state.view);
    return;
  }
  await submitAction(before);
}

/** 提交当前选择。``restoreSelection`` = 点右端动作（或取消）时点击前的选择快照：
 *  非 409 失败时恢复它，界面就仍是点击前那一面（400 只加一行错误文案）。 */
async function submitAction(restoreSelection = null) {
  if (state.playback || state.submitBusy) return;
  const action = buildAction();
  if (!action) {
    setAskChoice("没有可提交的候选：先选一张牌或一个选项。", ASK_CHOICE_VERDICT_TTL_MS);
    return;
  }
  const pending = state.view.pending;
  const blocked = selectionError(action, pending);
  if (blocked) {
    setAskChoice(blocked, ASK_CHOICE_VERDICT_TTL_MS);
    return;
  }
  // 预发动 / 手牌清单入口的确认动作**不在** `legal_actions` 里：
  // - 技能清单 = `ActivateSkill`（复合动作，服务端校验器验）；
  // - 手牌清单（W5-02b 借刀）= 带 `designations` 的 `UseCard`，服务端只认本次
  //   `designation_actions` 池的成员（同一份清单派生），故这里同样让开。
  // 只对这两类让开：其余动作仍走下面的逐字段自检（服务端也会再验一次）。
  const cardEntry = Boolean(state.preactivation && state.preactivation.cardEntry);
  const composite = state.preactivation !== null
    && (action.kind === "ActivateSkill" || (cardEntry && action.kind === "UseCard"));
  // **不枚举档**的三处让开（`ARRANGE` = huo-shenzhugeliang 票 02，`SELECT_OPTIONS` =
  // yijiang-2014-round2 票 21，`DISCARD` = hand-stack 票 05）：候选只有一条兜底
  // （恒等排列 / 最小骨架 / 一副空 cards 的骨架），答案由界面按本地布局 / 本地选择 / 本地
  // 手牌拼出来 —— 服务端在收答案时裁决（排列是排列、切分与声明一致；多选集合池内 / 无重复
  // / 无置灰 / 长度在区间内；弃牌按**成员判定**比对全枚举里那一条）。
  // 弃牌只放 `DiscardCards` 这一种 kind：其余动作仍走下面的逐字段自检。
  const structuralAnswer = !composite && (
    (action.kind === "ArrangeCards"
      && Boolean(pending.arrange && pending.arrange.enumerate === false))
    || (action.kind === "SelectOptions" && pending.structural === true)
    || (action.kind === "DiscardCards" && pending.structural === true)
  );
  if (
    !composite
    && !structuralAnswer
    && !pending.legal_actions.some((candidate) => JSON.stringify(candidate) === JSON.stringify(action))
  ) {
    // 最后一道自检：造出来的必须**逐字段**是候选里的那一条（否则引擎会拒，且错在界面）。
    // 预发动 / 不枚举档是**仅有的**让开处：复合动作由服务端校验器验（W4-1），不枚举档的
    // 答案由服务端的形状谓词验。
    setAskChoice("这个组合不在合法候选里，请换一个选择。", ASK_CHOICE_VERDICT_TTL_MS);
    return;
  }
  // U2-03：POST 在飞 = 提示区四键全部禁用（快照留到结束）；轮询刷新也让路（见 refresh）。
  const viewBefore = state.view;
  // 票 01：涉猎提交后在本机留 2.5 秒结果态——先把"交出去的那五张 + 选了哪几张 + 技能名"
  // 定格下来（`resetSelection()` 会清 `state.picks`，不能等请求回来再读）。
  // 票 00（称象）：2.5 秒结果态只属于**按花色取牌**那一面（涉猎）；点数和面（`max_rank_sum`）
  // 提交后立刻按新视图重画 ⇒ 弹窗随下一问清除，不在这里多留一屏（用户 2026-12-05 报障：
  // 称象窗口一直留到下一次询问）。
  const suitSettle = isSuitPickStep(pending) && (pending.spec || {}).max_per_suit
    ? {
      cards: (pending.slots || []).map((slot) => slot.card),
      picked: state.picks.slice(),
      title: (pending.context && pending.context.name) || "亮牌",
    }
    : null;
  freezeActionButtons();
  state.submitBusy = true;
  try {
    const body = await post(
      `/api/sessions/${state.sessionId}/answer?after=${state.cursor}&logs=${state.logSeq}&display=${Number(state.displaySeq) || 0}`,
      { action },
    );
    state.submitBusy = false;
    releaseActionButtons(false);
    resetSelection();
    // 用户 2026-12-06 报障：回答（提交 / 放弃）之后弹窗一直留到下一次询问。回包里的回放
    // 可能只演动作、没有下一问（判定改判完就继续结算）——这一格在**提交成功**时当场关，
    // 下一问到达时 `syncDialog` 会按新询问重新开；提交被拒（400 / 409）时下面没走到这里，
    // 弹窗与选择原样留着。
    if (typeof closeDialogDom === "function" && state.dialog && state.dialog.open) {
      closeDialogDom();
    }
    if (suitSettle) {
      state.suitResult = { ...suitSettle, until: Date.now() + 2500 };
      if (state.suitResultTimer) {
        window.clearTimeout(state.suitResultTimer);
        state.suitResultTimer = null;
      }
    }
    applyView(body);
  } catch (error) {
    state.submitBusy = false;
    if (error.status === 409) {
      // 409 = 询问过期：允许刷新到**新的**询问；刷新失败才退回点击前那一面。
      setAskChoice("这个询问已过期（可能刚被代答）：已为你刷新。", ASK_CHOICE_VERDICT_TTL_MS);
      await refresh(true);
      if (state.view === viewBefore && !state.playback) {
        if (restoreSelection) restoreSelectionState(restoreSelection);
        releaseActionButtons(true);
      } else {
        // 新视图 / 回放已接管界面：旧快照不能盖上去。
        releaseActionButtons(false);
      }
      return;
    }
    // 400 / 其它拒绝：恢复点击前的选择与四键，DOM 只多一行错误文案。
    if (restoreSelection) restoreSelectionState(restoreSelection);
    releaseActionButtons(true);
    setAskChoice(`提交被拒：${error.message}`, ASK_CHOICE_VERDICT_TTL_MS);
  }
}

async function takeover() {
  /* 托管 = **服务端的超时代答**（纯函数，见 `timeout.py`）：前端不自己造 Action，
   * 也不越过 legal_actions。故这个按钮只做一件事——催服务端判定一次（取增量即判定）。 */
  if (state.playback) return;
  await refresh();
  // 这句写在 `refresh()` **之后**：不给自己寿命就只能等下一次 renderPending 冲掉（票面根因）。
  setAskChoice("已请服务端判定一次（到时限即自动代答）。", ASK_CHOICE_VERDICT_TTL_MS);
}

function clearSelection() {
  if (state.playback) return;
  resetSelection();
  renderTable();
  renderPending(state.view);
}

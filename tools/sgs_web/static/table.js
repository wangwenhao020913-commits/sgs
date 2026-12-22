/* SGS 前端 · 牌桌：座位 / 手牌 / 处理区 / 技能按钮渲染。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------------------------ 牌桌布局 */

/** 环桌几何（hero-portraits 票 04）——**唯一真源**，单位 = 设计画布（1600×900 的 1px）。
 *
 * 环区 1600×579 = 900 − 顶栏 − 底栏 265。顶栏**不是**页面那 56 dsu：牌桌顶栏是
 * `.table-topbar { flex: 0 0 6.2% }`（壳高的 6.2% ⇒ 55.8 dsu），故环区实际 579.2；
 * 取 579 与原型读数（`.scratch/hero-portraits/prototype/app.js` 的 `RING`）同一个数——
 * 原型也按 56 折算，0.2 dsu 看不出来，但读数别再各写一份。整组数字在票 04 的测试里闭合：
 * `579 + 265 + 56 = 900`。
 *
 * 座位外矩形 263×188 = 210×150 的 +25%（裁决 Q16 / spec §2 目标 5）。椭圆在 8 人局只允许
 * 放大 1.00×（当场重叠 4 对）；贴边马蹄给到 1.34×，故 +25% 在 2~8 人局不重叠——**6 人局那条
 * 要靠下面的「拐角净空」兜住**（原型原样照排会叠一对，见 `ringSeatPositions()`）。
 * 内边距 16 = 马蹄到环区沿的留白。
 *
 * **CSS 不再抄一份座位尺寸**：旧版 `.ring .seat { width: 13.125%; aspect-ratio: 210 / 150 }`
 * 与这里的 210 是同一个数的两处重复（210 / 1600）。现在这份常量由 `ringSeatBoxCss()` 换算成
 * 环区百分比、`seat-view.js:seatCardNode()` 写进座位 inline style——与 left / top 同一套机制。
 * 自己的座位不住这里：它是底栏里的静态节点（`.seat.self`，330×238），没有 JS 消费方。
 */
const RING_STAGE = { width: 1600, height: 553 };
const RING_SEAT = { width: 263, height: 188, margin: 16 };
/** 拐角净空之后留的空气（设计单位）：两张纸边不贴边。只在 6 人局真的用到（见下）。 */
const RING_SEAT_AIR = 8;

/** 贴边马蹄（票 04）：沿「右竖边 → 上横边 → 左竖边」的周长**等距**摆座位。
 *
 * **纯函数**：不读 DOM、不读 CSS（`tests/test_web_static.py` 的 node 探针加载本文件直接调它）。
 * 起点在右竖边的下端 ⇒ 座位号 +1 在自己的**右手边**（与原椭圆的 −30° 同一侧），
 * 对手按「自己 + 1、+2 …」逆时针排到左竖边下端；自己占底边，故对手数 = 人数 − 1，
 * 少于 2 人时环是空的。
 *
 * 每个座位给 `{ seatOffset, t, x, y, clamped }`：`t` 是沿周长走过的距离（设计单位，从右竖边
 * 下端算），`x/y` 是**座位中心**的设计坐标。等距 = 相邻两席的 `t` 差恒为 `周长 / 对手数`；
 * 半档距起步保证 2 人局的那一席也能坐在上横边正中，不骑在拐角上。
 *
 * **拐角净空**（原型 `layoutHorseshoe()` 的实测缺口，票 04 补的那一条）：原型 2~7 个对手的
 * 读数全部复现（8 人局最近一对中心距 227、5 人局 414），**只有 6 人局破功**——等距把右竖边
 * 那一席放在 y=266.7，与顶排最近那席（x=1204.6）只差 dx=247.9 / dy=156.7，两块都小于
 * 263×188 ⇒ 那一对叠在一起（原型自己的 `maxScaleFor()` 在 6 人局也只给 1.18×，是原型读数
 * 从来没按人数逐个算过）。几何上没有一支「等距 + 固定竖边长」能同时满足 7 个对手的 263 宽与
 * 8 人局的长度，所以这里只修那一对：**臂上的座位与顶排的水平距离不足一块宽时，必须让开一整块
 * 高**（再留 8 dsu 空气，免得两张纸边贴边）。它改的是 `y`，`t` 仍是等距值。
 */
function ringSeatPositions(playerCount) {
  const count = Number(playerCount) || 0;
  if (count < 2) return [];
  const opponents = count - 1;
  const halfWidth = RING_SEAT.width / 2;
  const halfHeight = RING_SEAT.height / 2;
  const margin = RING_SEAT.margin;
  const left = halfWidth + margin;                       // 左竖边：座位中心线
  const right = RING_STAGE.width - halfWidth - margin;    // 右竖边
  const top = halfHeight + margin;                       // 上横边
  const bottom = RING_STAGE.height - halfHeight - margin; // 两条竖边的下端
  const vertical = Math.max(1, bottom - top);
  const horizontal = Math.max(1, right - left);
  const perimeter = vertical * 2 + horizontal;
  // 拐角净空线：比顶排低一整块高，再留 8 dsu 空气。
  const clearOfTop = top + RING_SEAT.height + RING_SEAT_AIR;
  const out = [];
  for (let index = 0; index < opponents; index += 1) {
    const t = ((index + 0.5) * perimeter) / opponents;
    const seatOffset = index + 1;
    if (t < vertical) {
      // 右竖边：从下端往上走
      out.push({ seatOffset, t, x: right, y: bottom - t, onArm: true });
    } else if (t < vertical + horizontal) {
      // 上横边：从右往左走
      out.push({ seatOffset, t, x: right - (t - vertical), y: top, onArm: false });
    } else {
      // 左竖边：从上端往下走
      out.push({ seatOffset, t, x: left, y: top + (t - vertical - horizontal), onArm: true });
    }
  }
  // 净空：只动**臂上**那一席，且只在它真的会被顶排压住时（水平不足一块宽 + 垂直不足一块高）。
  for (const seat of out) {
    if (!seat.onArm) continue;
    const pressed = out.some((other) => !other.onArm
      && Math.abs(seat.x - other.x) < RING_SEAT.width
      && Math.abs(seat.y - other.y) < RING_SEAT.height);
    if (pressed) seat.y = clearOfTop;
    seat.clamped = pressed;
  }
  return out.map(({ onArm, ...seat }) => seat);
}

/** 座位盒的 **CSS 尺寸**（环区百分比）：`RING_SEAT` 的唯一换算口，别在座位渲染里再算一遍。
 *  宽 = 263/1600、高 = 188/579；两个百分比乘上环区的实际像素就是 263×188（比例 1.3989…），
 *  所以不必再写一条 `aspect-ratio`（它会是同一个数的第三份副本）。 */
function ringSeatBoxCss() {
  return {
    width: `${((RING_SEAT.width / RING_STAGE.width) * 100).toFixed(4)}%`,
    height: `${((RING_SEAT.height / RING_STAGE.height) * 100).toFixed(4)}%`,
  };
}

/** 公开身份配比（4~8 人身份局）。**显示副本**：真源住 `src/sgs/data/identities.py`，
 *  这里只用于顶栏那块公开信息，不参与任何合法性判定。2 人局 = 无身份局，返回 null。
 *  与 `IDENTITY_ROSTERS` 的一致性由 `tests/test_web_static.py` 机械核（漂移即红）。 */
const IDENTITY_RATIOS = {
  4: [1, 1, 1, 1],
  5: [1, 1, 2, 1],
  6: [1, 1, 3, 1],
  7: [1, 2, 3, 1],
  8: [1, 2, 4, 1],
};

function identityRatioText(playerCount) {
  const counts = IDENTITY_RATIOS[playerCount];
  if (!counts) return null;
  const [lord, loyalist, rebel, renegade] = counts;
  return `主公×${lord} 忠臣×${loyalist} 反贼×${rebel} 内奸×${renegade}`;
}

/** 当前是第几轮：**显示用**的计数——同一座位第二次 `TURN_START` 即进入下一轮。
 *
 * M6 票 11 起引擎有真正的轮次（`state.round`，额外回合不推进自然指针），票 19 起由
 * 投影下发 `snapshot.round`；本函数只在**旧录像 / 合成视图**（没有那个键）时兜底：
 * 按「本轮已经行动过的座位」记，座位重复出现 = 转了一圈。两种数法都只是显示，
 * 顶栏不拿它做任何判据。
 */
function roundNumber(records) {
  let round = 1;
  const seen = new Set();
  for (const record of records || []) {
    if (!record || record.kind !== "timing" || record.timing !== "TURN_START") continue;
    const seat = record.actor;
    if (seat === null || seat === undefined) continue;
    if (seen.has(seat)) {
      round += 1;
      seen.clear();
    }
    seen.add(seat);
  }
  return round;
}

/** 顶栏轮次文本：服务端 `snapshot.round`（引擎事实）优先，缺键时退回本地数法。 */
function roundLabelOf(snapshot, records) {
  const server = snapshot ? snapshot.round : null;
  if (server !== null && server !== undefined && Number.isFinite(Number(server))) {
    return String(Number(server));
  }
  return String(roundNumber(records));
}

/** 这一座能不能**新选**进座位多选集（"已选 ⇒ 可取消"另走一支）：池内 ∧ 未置灰 ∧ 未到上限。
 *
 *  唯一实现（`docs/agents/frontend-map.md`：座位交互态归 `table.js`）——点击口
 *  `interaction.js:toggleSeatMultiPick` 与座位卡态 `seatInteraction` 都调它，不各写一份。
 *  `chosen` / `disabled` 由调用方**一次算好**（逐座位现算 `seatMultiChosenSeats` 是 O(n²)）。
 */
function seatMultiPickable(pending, seat, chosen, disabled) {
  const choice = optionSeatChoice(pending, seat);
  return choice !== null
    && !disabled.has(choice)
    && chosen.size < seatMultiCap(pending);
}

/** 座位交互态的类全集 / `applySeatState` 住 `seat-view.js`（U1-02）；环上与底部面板共用一份。 */

/** 座位卡的交互态（可指定 / 已选 / 必选）与点击行为，对手与自己的面板共用一份判据。 */
function seatInteraction(player, ctx) {
  const { seatOf, handPick, selfOnly, optionChoiceAt, preSeats, pendingNow, seatMulti } = ctx;
  // 其他座位的询问只显示文本（U1-03）：座位不给可指定 / 可点语义。
  if (pendingNow && !ctx.ownPending) return { classes: [], handler: null };
  // 只读态（D8）：这一步的表面是弹窗 ⇒ 不给可指定 / 已选高亮，也不接点击 / 键盘。
  if (!selectionEnabled()) return { classes: [], handler: null };
  const classes = [];
  let handler = null;
  const seatState = seatOf(player.seat);
  if (state.preactivation) {
    if (preSeats && preSeats.includes(`${SEAT_PREFIX}${player.seat}`)) {
      const answer = state.preactivation.answers[state.preactivation.cursor];
      const required = preactivationRequiredSeat(
        state.preactivation, pendingNow, state.preactivation.cursor);
      if (required === `${SEAT_PREFIX}${player.seat}`) classes.push("req");
      if (answer && answer.values.includes(player.seat)) classes.push("tsel");
      else classes.push("targetable");
      handler = () => selectPreativationSeat(player.seat);
    }
  } else if (handPick && !selfOnly) {
    if (seatState && seatState.selected) {
      classes.push("tsel");
      handler = () => selectTarget(player.seat);
    } else if (seatState && seatState.isTargetable) {
      classes.push("targetable");
      handler = () => selectTarget(player.seat);
    }
  } else if (seatMulti) {
    // 座位多选面（W1）：点一下选中、再点取消；池 = `option_seats`，`disabled` 与"已到上限
    // 后未选"的座位都点不动（与勾选面的置灰 / 封顶同一口径）。已选的**始终**能取消。
    // 判据 = `seatMultiPickable`（与点击口同一份）；已选 / 置灰集合按 ctx 里**一次算好**的那份。
    if (ctx.chosenSeats.has(Number(player.seat))) {
      classes.push("tsel");
      handler = () => toggleSeatMultiPick(player.seat);
    } else if (seatMultiPickable(
      pendingNow, player.seat, ctx.chosenSeats, ctx.disabledChoices,
    )) {
      classes.push("targetable");
      handler = () => toggleSeatMultiPick(player.seat);
    }
  } else {
    const optionChoice = optionChoiceAt(player.seat);
    if (optionChoice !== null) {
      // 选座位形态（【遗计】"交给谁"）：座位可点，选中的那座画成确定态。
      const optionSelected = state.selectedOption !== null
        && (pendingNow.legal_actions[state.selectedOption] || {}).choice === optionChoice;
      if (optionSelected) {
        // 选中态 = `.tsel`（既有底座）+ 全仓统一的 `.is-selected`（qunying 票 04：五条
        // 「选一项」的渲染路径共用同一个类，座位面就是"高亮环"那一档）。
        classes.push("tsel");
        classes.push("is-selected");
      } else classes.push("targetable");
      handler = () => selectOptionSeat(player.seat);
    }
  }
  return { classes, handler };
}

/** 环上座位：只画**对手**（自己 = 底部独立面板，不占环上座位）。
 *  位置与盒子尺寸都来自 `table.js`（`ringSeatPositions` / `RING_SEAT`），CSS 只管外观。 */
/** 座位环的**内容指纹**：没变就跳过整环重建（2026-12-15 手感批 ②）。
 *
 * 探针读数：一局 919 次 `renderTable` / 累计 19.1 秒 / **平均 20.8ms 一次**（单次最大 153.8ms）
 * —— 超过一帧（16.7ms）就会掉帧。最大的一块是这里：`ring.innerHTML = ""` 之后把 7 个座位
 * （武将块 / 体力条 / 判定槽 / 装备槽 / 标记行 / 手牌数）整个重造一遍，而多数记录只改了其中
 * 一个座位的某个字段。指纹没变时一个字都不用重画。
 *
 * 指纹必须覆盖 `seatCardNode` 与 `seatInteraction` 读到的**全部**输入：整份 `snapshot`、
 * 当前询问、以及本地选择（焦点 / 已选座位 / 已选项 / 多选 / 分配 / 保留模式 / 预发动清单）。
 */
function seatRingKey(snapshot, ctx) {
  const pending = ctx ? ctx.pendingNow : null;
  return [
    JSON.stringify(snapshot),
    pending ? JSON.stringify(pending) : "n",
    JSON.stringify(state.picks || []),
    JSON.stringify(state.selectedTargets || []),
    state.selectedOption === null || state.selectedOption === undefined
      ? "" : String(state.selectedOption),
    state.focusCardId === null || state.focusCardId === undefined ? "" : String(state.focusCardId),
    state.keepMode ? "k" : "",
    state.multiSelect ? JSON.stringify(state.multiSelect) : "",
    state.distribution ? JSON.stringify(state.distribution) : "",
    state.preactivation
      ? `${state.preactivation.cursor}:${JSON.stringify(state.preactivation.answers || {})}`
        // 步骤预览回包也决定座位能不能点（`preactivationOptions` / `preactivationDisabled`）：
        // 不带它的话，回包到货后整环指纹没变 ⇒ 环不重建 ⇒ "同一势力的座位立刻变灰"画不出来
        // （`ui_smoke` 的 U-PV-01 / U-PV-02 一票用例就是这条）。
        // 票 05：**连着预览版本号一起**——回包内容可能一字不差（新回包仍是同一组候选），
        // 但"这份回包是不是过期"变了（`previewToken === previewVersion`），
        // 而牌面 / 座位的可点态正是按 freshness 决定读不读它的；只比 preview 内容会让
        // "从过期退回静态池"与"新鲜回包到货"落在同一个指纹上，环不重建、座位就一直灰着。
        + `:${JSON.stringify(state.preactivation.preview || null)}`
        + `:${state.preactivation.previewToken ?? ""}:${state.preactivation.previewVersion ?? ""}`
        + (state.preactivation.previewError ? ":err" : "")
      : "",
  ].join("|");
}

function renderRingSeats(view, ctx) {
  const snapshot = view.snapshot;
  const ring = $("t-seats");
  // 指纹挂在节点自己身上：换局 / 换壳换来的是新节点，新节点没指纹 ⇒ 必然重建。
  const key = seatRingKey(snapshot, ctx);
  if (ring.getAttribute("data-seat-key") === key) return;
  ring.setAttribute("data-seat-key", key);
  ring.innerHTML = "";
  const layout = ringSeatPositions(snapshot.players.length);
  const bySeat = new Map(snapshot.players.map((player) => [player.seat, player]));
  for (let offset = 1; offset < snapshot.players.length; offset += 1) {
    const player = bySeat.get((snapshot.seat + offset) % snapshot.players.length);
    const position = layout[offset - 1];
    if (!player || !position) continue;
    ring.appendChild(seatCardNode(player, position, view, ctx));
  }
}

function renderSelfSeat(view, ctx) {
  const snapshot = view.snapshot;
  const player = snapshot.players.find((item) => item.seat === snapshot.seat);
  const box = $("t-self-seat");
  if (!player || !box) return;
  const { classes, handler } = seatInteraction(player, ctx);
  box.setAttribute("data-seat", String(snapshot.seat));
  applySeatState(box, ctx.flagsFor(player, classes));
  // 静态节点复用：`onclick` 是覆盖式绑定；环上节点也用同一条路，避免两套接法。
  // 点击 / 键盘（Tab + 回车 / 空格）走同一个 handler（`bindSeatActivation`）。
  bindSeatActivation(box, handler);
  const kingdom = $("t-self-kingdom");
  if (kingdom) {
    kingdom.textContent = player.kingdom_label || "";
    kingdom.className = `kingdom ${player.kingdom || ""}`;
    kingdom.setAttribute("title", player.kingdom_label ? `势力：${player.kingdom_label}` : "");
  }
  // 武将名读服务端展示契约（U1-02），旧载荷退回武将 id。
  const heroName = heroNameOf(player, view);
  $("t-hero").textContent = heroName;
  // 2026-12-04 用户改判：牌桌要立绘（局部放大特写）。取景参数在开局页调、存 localStorage；
  // 这里只按显示名称贴背景（与环上对手座位共用 `core.js:applyHeroPortrait` 一份实现）。
  const portrait = $("t-self-portrait");
  if (portrait) {
    const hasPortrait = applyHeroPortrait(portrait, heroName);
    const selfHero = $("t-self-hero");
    if (selfHero) selfHero.setAttribute("data-portrait", hasPortrait ? "1" : "0");
  }
  const badge = identityBadgeView(player, ctx.identityMode);
  const identity = $("t-self-identity");
  identity.textContent = badge.label;
  identity.className = badge.className;
  identity.setAttribute("title", badge.title);
  const hp = hpBarNode(player);
  const hpBox = $("t-self-hp");
  hpBox.innerHTML = "";
  hpBox.className = hp.className;
  // `hp.children` 是**活集合**：appendChild 会把它搬走，边遍历边搬会漏掉一半节点。
  for (const segment of [...hp.children]) hpBox.appendChild(segment);
  fillSeatTags($("t-self-tags"), ctx.flagsFor(player, classes));
  if ($("t-self-chain")) $("t-self-chain").hidden = !player.chained;
  // lin-batch2 票 04：自己的翻面与环上座位卡同一套表现（同一个 `.flipped-layer` 节点、
  // 同一个 title）。只读投影字段 `player.flipped`，不在前端推状态——与横置 / 阵亡同一姿态。
  if ($("t-self-flipped")) $("t-self-flipped").hidden = !player.flipped;
  if ($("t-self-dead")) $("t-self-dead").hidden = Boolean(player.alive);
  // 票 09：与对手座位卡 / 武将详情同一句话「手牌：张数/上限」（读数由 seat-view.js 派生）。
  $("t-self-hand").textContent = handReading(player);
  $("t-self-seatno").textContent = String(player.seat);
  const zones = $("t-self-zones");
  if (zones) {
    zones.innerHTML = "";
    for (const row of sideBlockRows(player, ctx)) zones.appendChild(row);
  }
  // M6 票 19：武将牌上的牌区画在**武将块**里（与对手块同一个渲染口）。
  // 星甘宁票 02 → 06：**自己座位也画**（用户 2026-12-07 窗口① 裁定，取代 02 票的
  // "自己座位跳过"）——手牌行右侧的额外手牌区与武将块里这一行**两块并存**：
  // 区行是公开的「锦帆 N」读数 + 悬停看牌面（`cards` 已在载荷里，Q5A / Q7=B），
  // 额外手牌区才是"点牌当手牌用"的操作面。其他座位的读法与 02 票完全一致。
  fillHeroZones($("t-self-hero-zones"), player);
  fillHeroTags($("t-self-hero-tags"), player);
  // M7 票 23：剧本战斗（PvE）的显示位（副本全局技能标签 / 只读遗物栏 / 回棋盘结算的出口）。
  // 调用时解析脚本层（与 `skillInkFxClear` 一类钩子同姿态）：整备面那份脚本缺件时不报错。
  if (typeof scriptBattleTableSync === "function") scriptBattleTableSync(view);
}

/** 顶栏那块公开身份配比：2 人局（无身份局）整块隐藏。 */
function renderIdentityPanel(playerCount) {
  const panel = $("t-identity-panel");
  const ratio = $("t-identity-ratio");
  const text = identityRatioText(playerCount);
  if (panel) panel.classList.toggle("hidden", text === null);
  if (ratio) ratio.textContent = text === null ? "" : text;
}

/* ------------------------------------------------------------------ 牌桌 */

/** 牌桌渲染读的视图（U3-05 / D11）：回放期间 = 逐事件派生的 `state.liveView`，其余时候 =
 *  权威提交视图（`commitView` 会把 live view 覆盖成它）。
 *
 *  回放期间 `pending` **收起**：上一问的「正在响应…」、技能可点态、手牌可点态都属于旧询问，
 *  新询问要等这批事件播完提交（spec D11）。技能可用性等不可派生字段仍留在 live view 里，
 *  只是不画 pending 派生的那一层。
 */
function tableViewForRender() {
  if (state.playback && state.liveView) {
    return { ...state.liveView, pending: null };
  }
  return state.view;
}

/** 本局在场武将的**语音预热**（用户 2026-12-04 第 4 条："一句游戏开始时缓存图片语音"）。
 *
 * 牌桌每次重绘都问一遍是**故意的**：索引（`/api/skill_voices`）要到第一次手势解锁后才就绪，
 * 而牌桌可能在解锁之前就开始轮询了。`SgsSkillVoice.prewarm` 自己按武将为键幂等，
 * 所以重复调用只是几次查表；索引没就绪时它直接返回 0（静默）。
 */
function warmSeatVoices(players, localSeat) {
  const api = typeof window !== "undefined" ? window.SgsSkillVoice : null;
  if (!api || typeof api.prewarm !== "function") return;
  const names = [];
  // 用户 2026-12-04 第四轮："发完初始牌卡住几秒"。第一版把 8 名武将的几十条 mp3 全排上，
  // 摊在开局那几秒里 ⇒ 与轮询 / 开场回放抢资源。现在**只预热自己的武将**（真正常用的那一批，
  // 通常 4～6 条）：收益的大头仍在，队列短一个数量级。
  for (const player of players || []) {
    if (!player || !player.hero_name) continue;
    if (localSeat !== undefined && localSeat !== null
        && Number(player.seat) !== Number(localSeat)) continue;
    names.push(String(player.hero_name));
  }
  if (names.length) api.prewarm(names);
}

/** 这一屏手牌的**内容指纹**：指纹没变就跳过整行重建（2026-12-15 手感批 ②）。
 *
 * 用户报障的根：别人每做一个动作，`renderTable` 就把手牌 `innerHTML = ""` 重造一遍，
 * 鼠标底下那张牌的悬停态、`.sel` 的呼吸、行内滚动位置全部跟着重来——而那些记录大多
 * **根本没动过自己的手牌**（对手出牌 / 判定 / 伤害）。
 *
 * 指纹必须覆盖**所有**影响绘制的输入，宁可多算也不许漏：
 * - 每张牌自己的显示字段（整份 `card` 走 JSON；转化产物 `form` 另算一份）；
 * - `cardFace` 的四态与 `note`（置灰 / 选中 / 已选 / 槽位提示都是画在卡面上的）；
 * - 回放标志（它同时决定 `inactive` 与"不画选择态"）；
 * - 两个容器**量出来的宽度**（步长与翻页键由它算：窗口缩放时内容不变、版式得变）。
 *
 * **额外手牌区（铃 / 鹰视顶牌 / 借牌）的内容不在这一份里**（票 04 起）：它有自己的
 * `extraHandRenderKey`，这里只带额外区的**宽度**——浏览器把它占的宽从 `#t-hand` 的可用宽
 * 里扣掉，真手牌步长跟着变。把额外区内容塞回这里会让"额外区一变就重建整行手牌"复现。
 *
 * 指纹存在节点自己的 `dataset` 上，不放 `state`：换局 / 换壳会换掉 `#t-hand` 节点，
 * 新节点没有指纹 ⇒ 必然重建，不需要额外的作废登记。
 */
function handRenderKey(hand, plan) {
  const extra = typeof $ === "function" ? $("t-hand-extra") : null;
  const parts = [
    state.playback ? "P" : "-",
    String(hand && hand.clientWidth ? hand.clientWidth : 0),
    String(extra && extra.clientWidth ? extra.clientWidth : 0),
  ];
  for (const item of plan) {
    const face = item.face || {};
    parts.push([
      JSON.stringify(item.card),
      face.selectable ? 1 : 0,
      face.selected ? 1 : 0,
      face.picked ? 1 : 0,
      face.note || "",
      item.form ? JSON.stringify(item.form) : "",
    ].join("~"));
  }
  return parts.join("|");
}

function renderTable() {
  const view = tableViewForRender();
  if (!view) return;
  const snapshot = view.snapshot;
  warmSeatVoices(snapshot.players, snapshot.seat);
  $("t-phase").textContent = phaseLabel(snapshot.phase);
  const turnSeat = snapshot.turn_seat;
  $("t-turn").textContent = turnSeat === null || turnSeat === undefined
    ? "—"
    : `座位 ${turnSeat}${turnSeat === snapshot.seat ? "（我）" : ""}`;
  // 牌堆 / 弃牌堆**数量**（服务端 `PlayerView` 只给牌堆数量、`discard` 按置入序给牌面，
  // 都是公开事实；这里只画数量，不泄露牌堆顺序）。
  $("t-deck").textContent = String(snapshot.deck_count ?? 0);
  $("t-discard").textContent = String((snapshot.discard || []).length);
  const rounds = $("t-round");
  if (rounds) {
    rounds.textContent = roundLabelOf(
      snapshot,
      state.logRecords.length ? state.logRecords : (view.records || []),
    );
  }
  // M6 票 19：额外回合提示（票 11 的 `turn_extra`）。自然回合不挂这个标记。
  const extraTurn = $("t-extra-turn");
  if (extraTurn) extraTurn.hidden = !snapshot.turn_extra;
  renderIdentityPanel(snapshot.players.length);

  const pendingNow = view.pending || null;
  const ownPending = isOwnPending(pendingNow);
  const handPick = isHandPick(pendingNow);
  const seats = pickerSeats(pendingNow);
  const seatOf = (seat) => seats.find((item) => item.seat === seat) || null;
  const focusEntry = state.focusCardId === null ? null : cardEntry(pendingNow, state.focusCardId);
  // 牌自己的规则把目标钉死为自己（【无中生有】【桃】、装备牌）：不画座位高亮，免得看着像
  // 要打自己。判据是服务端下发的规则事实 `self_only`——**池刚好只剩自己不是自用牌**
  // （【帷幕】削掉别人后池可能就只剩自己，那个座位仍要能点）。
  const selfOnly = targetsSelfOnly(focusEntry);
  // `SELECT_OPTION` 的"选座位"形态（【遗计】的"交给谁"，服务端下发 `option_seats`）：
  // 座位是**可点的**——点它就等于选中那条 `seat:N` 候选。选项串的解析在服务端
  // （映射的唯一实现 = `pending.js:optionSeatChoice`，单选 / 多选两个座位面共用）。
  const optionChoiceAt = (seat) => optionSeatChoice(pendingNow, seat);
  // 座位多选面（W1）：`SELECT_OPTIONS` 的选项全是 `seat:N` ⇒ 座位是**多选**控件
  // （点一下选中、再点取消）；单选座位面（`SELECT_OPTION`）的判据一字不改。
  const seatMulti = isSeatMultiStep(pendingNow);
  // 已选 / 置灰集合**每次渲染只算一份**（逐座位现算是 O(n²)）；判据见 `seatMultiPickable`。
  const chosenSeats = seatMulti ? new Set(seatMultiChosenSeats(pendingNow)) : new Set();
  const disabledChoices = seatMulti ? seatMultiDisabledSet(pendingNow) : new Set();
  // 预发动（W4-1）：当前的选目标步 ⇒ 可点的座位来自**服务端**：优先步骤预览回包（票 11
  // 现算的那份），退回清单里的静态池行。**取不到就是一个都不点**——兜底成"所有存活座位"
  // 是界面在替引擎裁决合法性（spec §6 #5 明禁），而票 11 起那份数据恒由服务端给。
  const preStep = state.preactivation && state.preactivation.cursor < state.preactivation.steps.length
    ? state.preactivation.steps[state.preactivation.cursor]
    : null;
  const preSeats = preStep && preactivationStepKind(preStep) === "seat"
    ? (preactivationOptions(state.preactivation, state.preactivation.cursor) || [])
    : null;
  // U1-02：座位卡的状态类（自己 / 阵亡 / 当前回合 / 横置 / 酒）+ 交互态（可指定 / 已选 /
  // 必选）在一处拼齐，环上与底部面板因此不会各写一套判据。2 人局 = 无身份局 ⇒ 不画「?」。
  const identityMode = snapshot.players.length > 2;
  const turnSeatNow = snapshot.turn_seat;
  // `turn_seat` 可以是 null（回合之外 / 终局）：`Number(null) === 0` 会把 0 号位误标成
  // 「行动中」，故先显式排除空值再比。
  const isTurnSeat = (seat) => turnSeatNow !== null && turnSeatNow !== undefined
    && Number(seat) === Number(turnSeatNow);
  const flagsFor = (player, extra = []) => [
    ...(Number(player.seat) === Number(snapshot.seat) ? ["me"] : ["opponent"]),
    ...(player.alive ? [] : ["dead"]),
    ...(isTurnSeat(player.seat) ? ["turn"] : []),
    ...(player.chained ? ["chained"] : []),
    ...(player.flipped ? ["flipped"] : []),
    ...(player.wine_active ? ["wine"] : []),
    ...extra,
  ];
  const ctx = {
    seatOf, handPick, selfOnly, optionChoiceAt, preSeats, pendingNow, ownPending,
    seatMulti, chosenSeats, disabledChoices, snapshot, identityMode, flagsFor,
  };

  renderRingSeats(view, ctx);
  renderSelfSeat(view, ctx);
  // U3-03：座位节点在这一屏被重建；仍在播的行动者描边 / 体力闪按状态补回类（D13）。
  syncTransientEffects();
  // damage-fx 票 09：座位同时是伤害演出的**锚点**（两张武将块的矩形），所以重绘之后要按
  // 矩形判一次"已经在播的那几条还锚得准吗"——版式变了就摘掉，矩形没变的普通重绘（回放
  // 每步都重绘全表）不打断。这行原来住在 `effects.js:syncTransientEffects` 里（动效层 →
  // 伤害层的反向钩子）；排播搬进 `damage-fx.js` 后由**重绘的调用方**显式说这句话。
  damageDropStalePlays();
  // vital-fx 票 02：体力演出（失去体力 / 回复）的锚点也只有**目标一块**，同一条判据：重绘
  // 之后比一次矩形，变了就摘掉；矩形没变的普通重绘（回放每步都重绘全表）不打断。两层各判
  // 各的（`vitalDropStalePlays` 不认识伤害层的在播表）。
  vitalDropStalePlays();
  // immune-fx 票 03：免疫演出的锚点同样只有**目标一块**，判据与上面两行一致（重绘后比一次
  // 矩形；矩形没变的普通重绘不打断）。排在体力那条之后：`vitalDropStalePlays` 与
  // `damageDropStalePlays` 的相邻关系是既有的机械锚，免疫层不去挤它们之间。
  immuneDropStalePlays();
  // chain-death-voices 票 01：横置的常态铁索贴图与"演完才挂"的抑制态都是**贴上去的**，座位节点
  // 每次重绘都会被重建 ⇒ 回放每走一步都要重贴一次（否则一步 `renderTable` 就把它们打回原点）。
  // 同一个钩子还顺手比一次在播演出的武将块矩形：版式变了就摘掉那几条（口径同伤害层）。
  chainFxSync();
  // chain-death-voices 票 02：阵亡演出的 `data-death-fx`（`hold` / `gone`）同样是**贴上去
  // 的**，座位节点每次重绘都会被重建 ⇒ 这里重贴一遍；同一个钩子顺手比一次在播演出的武将块
  // 矩形，版式变了就整条作废（摘层 + 清属性——属性留着会让那张牌永远不灰）。
  deathFxSync();
  // mo-caozhi 票 02：魔境的入境判据就是**这一次重绘时每个座位的魔境**与上一次的差
  // （`hero_tags` 里的魔境统一标签 `realm` 是玩家级显示事实，回放走到产生它的那条记录时就已经变）。
  // 同一个钩子顺手把常驻魔气挂上 / 摘下：mo-realm 票 05 起按「入境序号最大的那一份有画面
  // 才挂、没有画面就不挂」重算。首次同步只建档、不补演。
  if (typeof realmFxSync === "function") realmFxSync();
  // mo-guanyu 票 05：魔境「鸷烈境」的入境判据同形——`hero_tags` 里魔境统一标签的
  // `realm_id = hero.mo_guanyu.zhelie` 的座位集合前后差异。画面独立（V4 流墨），排播住
  // `zhelie-fx.js`：首次同步只建档（已在境内 ⇒ 直接常驻），新入境从 0 秒起，退境 / 阵亡
  // 立刻收。与幽思境那条相邻、互不替换。
  if (typeof zhelieFxSync === "function") zhelieFxSync();

  // 快照到达时把处理区并进 `state.effectCards`（同一张牌保留回放期间的使用者标注）；
  // 回放期间不并——那份是逐事件派生的，快照要等播完才提交。
  if (!state.playback) state.effectCards = mergeEffectCards(snapshot.processing || []);
  renderProcessing();

  // 手牌区的标题行（旧 `#t-hand-count`）已删（票 23 报障）：它占的那一行高度让提示条
  // 越长越压住牌面顶部的花色 / 点数。手牌张数照旧看自己的武将块（`#t-self-hand`，
  // 由座位渲染写入 `hand_count`），这里不再重复一遍。
  const hand = $("t-hand");
  const extra = $("t-hand-extra");
  // hand-stack 票 01：重建手牌会清空内容 ⇒ 浏览器把 `scrollLeft` 夹回 0；点一张牌
  // （`interaction.js` 的 `toggleFocus` / `toggleDiscardPick` 都重绘整表）就跳回最左端，
  // 9 张以上每选一张都要重新翻页。重建前后存 / 取一次，同一问内的重绘不跳位。
  const handScrollLeft = hand.scrollLeft || 0;
  // 逐张算好这一屏该画什么（**唯一**一处派生：`cardFace` 四态 + 转化产物）。
  const handPlan = snapshot.self_hand.map((card) => ({
    card,
    // 置灰 / 选中**只**由 :func:`cardFace` 从"当前询问 + 这张牌"算出（票 14 §D）：
    // 弃牌、技能手选、提供 B、普通手选四条路都在那一个函数里分流，这里不再各写一份。
    // 回放期间不画上一问的选择态（焦点 / 待弃 / 预发动）——它们属于旧询问（D11）。
    face: state.playback
      ? { selectable: false, selected: false, picked: false, slotIndex: -1 }
      : cardFace(pendingNow, card),
    // 被**强制转化**的手牌（武神）：画产物牌面（「转」+ 属性色），但身份仍是那张源牌
    // ——`card_id` 覆盖回源牌，点选 / 提交 / 置灰都还按源牌走。
    form: state.playback ? null : convertedForm(pendingNow, card.card_id),
  }));
  // bug-batch 票 04：手牌行右侧的**额外手牌区**（铃 / 鹰视顶牌 / 借来的手牌）有自己的
  // 指纹：条目计划（`extraHandPlan`）与指纹同读，只改 `deck_top` / `borrowed_hand` /
  // `hero_zones` 时也只重画这一块，不再借真手牌重建的便车（那会丢手牌的悬停 / 选中态）。
  const extraPlan = extraHandPlan(view, pendingNow);
  const extraKey = extraHandRenderKey(extraPlan, pendingNow);
  const extraChanged = Boolean(extra) && extra.dataset.extraRenderKey !== extraKey;
  if (extraChanged) {
    extra.dataset.extraRenderKey = extraKey;
    renderExtraHand(extraPlan, pendingNow);
    // 量序**单向**：先额外区（它不依赖手牌区），再手牌区（浏览器排版已经扣掉额外区实宽）。
    applyExtraHandStack();
  }
  // 2026-12-15 手感批 ②：**内容没变就不重建手牌**。
  //
  // 用户报障：别人每做一个动作，鼠标底下那张牌就"重置再上浮"一次——`renderTable` 把手牌
  // 整行 `innerHTML = ""`，节点全换，悬停态 / `.sel` 呼吸 / 滚动位置跟着重来。这些记录
  // 大多**根本没动过自己的手牌**（对手出牌、判定、伤害）。
  //
  // 判据放在节点自己身上（`dataset.renderKey`），不放 `state`：换局 / 换壳会换掉 `#t-hand`
  // 节点，新节点没有 key ⇒ 必然重建，不需要额外的作废登记。
  const handKey = handRenderKey(hand, handPlan);
  const handChanged = hand.dataset.renderKey !== handKey;
  if (handChanged) {
    hand.dataset.renderKey = handKey;
    hand.innerHTML = "";
    for (const item of handPlan) {
      const { card, face, form } = item;
      hand.appendChild(
        cardChip(
          form ? { ...form, card_id: card.card_id } : card, face.selected, false, face.selectable,
          () => activateCard(pendingNow, card, face), face.picked, face.note || "",
          // hand-stack 票 01 验收修复（用户 2026-12-07 报障）：回放期的手牌是**暂不可操作**
          // （`inactive`），不是"这张牌不可用"——不画 `.dis`、不挂 `.is-pickable`、不接 click，
          // 悬停的 z / 抬升照旧。上一版传 `usable: false` 会把整行手牌画成永久置灰。
          Boolean(state.playback),
        ),
      );
    }
  }
  if (handChanged || extraChanged) {
    // 手牌一屏放不下时改成"越叠越密的单行"（票 01）：按**这一份**的张数与**量出来的**
    // 可用宽重算步长；量不到就退回 CSS 的缺省步长 120（与旧排版一致，绝不叠成一坨）。
    // 额外区单独变化时也要重算：它的宽度会影响真手牌可用宽（票 04）。
    applyHandStack();
    // 宽度变过之后再放回滚位：旧值超出新上限时由浏览器夹住（同一问内不跳位）。
    if (handScrollLeft) hand.scrollLeft = handScrollLeft;
    // 手牌溢出时两侧的翻页键跟着这一份手牌重算显隐 / 置灰（不占位，见 `.hand-nav`）。
    syncHandNav();
  }
  renderSkills(view);
  // U4-05（D11）：弃牌堆面板开着时，每次提交 / 回放步都从同一份视图重画（关着时 no-op）。
  renderDiscardPanel();
  // 技能外观组件（票 05）：只读检视窗开着时同样按这份视图重画（数据没了就收窗）。
  if (typeof syncAvatarAppearance === "function") syncAvatarAppearance();
  // skill-detail-ux 票 04 / spec §2.5：已开的武将详情窗也按这份视图重画——按数据指纹，
  // 值没变不动 DOM（不丢滚动 / 不闪），关着时 no-op；重画由调用方这里显式说。
  if (typeof syncHeroDetail === "function") syncHeroDetail();
  // ink-table-skin 票 03：座位节点在本次重建里可能被换掉，而墨层的 canvas 不跟着重建。
  // 牌挪了 / 换座 / 阵亡重建 ⇒ 这一场直接作废（不追着牌跑），照 chainFxSync / deathFxSync 的先例。
  if (typeof skillInkFxSync === "function") skillInkFxSync();
  // 2026-12-15 手感批：整桌重建会把手牌 / 舞台的卡面节点全换掉，抬起来的那张也会被换——
  // 重绘后按指针的**旧位置**重新判一次（`interaction.js:cardHoverRefresh`），否则 2 秒一次的
  // 空转重绘会让鼠标底下的牌"闪回原位再抬起"，看起来就是它自己在上下浮动。
  if (typeof cardHoverRefresh === "function") cardHoverRefresh();
}


/* ------------------------------------------- 额外手牌区（星甘宁票 02）
 *
 * 手牌等价区的牌画在手牌行**右侧**，每张牌右上角一枚"来自哪个技能"的标签。三个显示来源
 * 共用这一块：铃（`hero_zones[]` 的 `hand_equivalent` 区）、鹰视顶牌（`deck_top`）、
 * 借来的手牌（`borrowed_hand`）——判据只读载荷，服务端已经按可见性裁好牌面。
 * 牌走**同一套** `cardChip` / `cardFace` / `activateCard` —— 使用 / 打出 / 转化来源步 /
 * 提供一张 B 全部白拿（四条交互路径都按 `card_id` 判，不按区判）。
 *
 * 用户 2026-12-07 窗口① 第 2 条把这一块**定成与武将块里的区行并存**：这里只负责"点牌用牌"
 * 的操作面，座位块里那一行 `heroZoneRows` 是公开读数（见 `renderSelfSeat`）。
 *
 * **刷新**（票 04，用户 2026-12-22 报障"鹰视组件和额外手牌区刷新滞后"）：条目只由
 * `extraHandEntries` 派生、四态由 `extraHandPlan` 现算，`#t-hand-extra` 有自己的
 * `extraRenderKey`（`extraHandRenderKey`）——只改上述三个来源时只重画这一块，不重建真手牌。
 */

/** 额外手牌区的**唯一**条目派生（票 04）：铃（`hero_zones` 的 `hand_equivalent` 区）+
 * 鹰视顶牌（`deck_top.hand_equivalent`）+ 借来的手牌（`borrowed_hand`）。
 *
 * 三个显示来源只在这里各读一次；`extraHandPlan` 把这份列表配上 `cardFace` 四态，
 * 渲染（`renderExtraHand`）与指纹（`extraHandRenderKey`）同读那一份计划。以后新增
 * 来源只要进这个函数，就自动进指纹——不再另立一份"第五条手写刷新清单"。
 */
function extraHandEntries(snapshot) {
  const player = ((snapshot && snapshot.players) || []).find(
    (item) => Number(item.seat) === Number(snapshot && snapshot.seat));
  const entries = [];
  for (const zone of ((player && player.hero_zones) || [])) {
    if (!zone || !zone.hand_equivalent) continue;
    // 文本 = 服务端下发的 `skill_name`；取不到就印 `skill_id`（fail-visible，前端不查目录）。
    const label = zone.skill_name || zone.skill_id || "";
    for (const card of (zone.cards || [])) {
      entries.push({ card, label, skillId: zone.skill_id || "" });
    }
  }
  // feng-simayi 票 02：牌堆顶那几张"如手牌般使用 / 打出"的牌走**同一块**额外手牌区
  // （用户 2026-12-07 原话："以额外手牌区的形式显示到手牌区里"）。判据只读载荷：
  // 服务端在 `deck_top.hand_equivalent` 为真时才给这个形状；牌面只对持有者下发。
  const deckTop = player && player.deck_top;
  if (deckTop && deckTop.hand_equivalent) {
    const label = deckTop.skill_name || deckTop.skill_id || "";
    for (const card of (deckTop.cards || [])) {
      entries.push({ card, label, skillId: deckTop.skill_id || "" });
    }
  }
  // bingshi-shi-lusu 票 02：**借来的手牌**（附随技能的持有者如手牌般使用 / 打出**来源座位**的
  // 手牌）走**同一块**额外手牌区。判据只读载荷：服务端只给持有者下发数组（其余座位 `null`），
  // 每条的 `source` = 来源座位；标签拼成「技能名·来源武将」（来源武将名取该座位自己的
  // `hero_name`，前端不另查武将表）。点选仍走 `activateCard`（按 `card_id` 判，不按区判）。
  const borrowedHands = (player && player.borrowed_hand) || [];
  if (borrowedHands.length) {
    const seatNames = new Map();
    for (const item of ((snapshot && snapshot.players) || [])) {
      seatNames.set(Number(item.seat), item.hero_name || "");
    }
    for (const borrowed of borrowedHands) {
      const skill = borrowed.skill_name || borrowed.skill_id || "";
      const owner = borrowed.source_name
        || seatNames.get(Number(borrowed.source)) || "";
      const label = [skill, owner].filter(Boolean).join("·");
      for (const card of (borrowed.cards || [])) {
        entries.push({ card, label, skillId: borrowed.skill_id || "" });
      }
    }
  }
  return entries;
}

/** 这一屏额外手牌区该画什么：条目 + `cardFace` 四态（渲染与指纹共用这一份计划）。 */
function extraHandPlan(view, pendingNow) {
  const snapshot = (view && view.snapshot) || {};
  return extraHandEntries(snapshot).map((entry) => ({
    ...entry,
    // 回放期与手牌同一档：不画上一问的选择态（那些属于旧询问，D11）。
    face: state.playback
      ? { selectable: false, selected: false, picked: false, slotIndex: -1 }
      : cardFace(pendingNow, entry.card),
  }));
}

/** 额外手牌区的**独立内容指纹**（票 04；票 05 补齐状态维度）：条目计划（来源标签 / 每张
 * 牌内容 / skillId / `cardFace` 四态）+ pending 身份 + `state.preactivation` + 会改写
 * 点击分支 / 四态的本地状态（`state.picks` / `state.focusCardId` / `state.convertSkill`）+
 * 回放标志。
 *
 * 存在 `#t-hand-extra` 自己的 `dataset.extraRenderKey` 上：换局 / 换壳会换掉节点，新节点
 * 没有 key ⇒ 必然重建。真手牌行因此**不用**替额外区重建（悬停 / 选中态不丢）。
 * `JSON.stringify(plan)` 把 `extraHandEntries` 的每个字段都带进指纹——以后往额外区加显示
 * 来源，只要它进 `extraHandEntries`，这里自动跟着变，不用再登记一次。
 *
 * 票 05：`picks` / 焦点 / 转化模式虽然通常已经反映在 `cardFace` 四态里，但它们是点击分支
 * 的输入（`provideSlotIndex` 读 `convertSkill`、`pick` 计数读 `picks`），显式带进指纹等于
 * 再上一道保险：这些状态任一变化都重建额外区节点，不留旧闭包（预发动是纯本地切换，
 * `pending` / `seq` 可以完全不变——见 `enterPreativation`）。
 */
function extraHandRenderKey(plan, pendingNow) {
  return [
    state.playback ? "P" : "-",
    pendingNow
      ? [pendingNow.kind || "", pendingNow.seq ?? "", pendingNow.actor ?? "",
        pendingNow.skill_id || "", pendingNow.cause || ""].join(":")
      : "-",
    JSON.stringify(state.picks || []),
    String(state.focusCardId ?? ""),
    state.convertSkill === null || state.convertSkill === undefined
      ? "" : String(state.convertSkill),
    JSON.stringify(state.preactivation || null),
    JSON.stringify(plan),
  ].join("|");
}

/** 把额外手牌区铺出来（`plan` = `extraHandPlan` 的产物；点击闭包只记牌 id，点击时现读当前态）。 */
function renderExtraHand(plan, pendingNow) {
  const box = $("t-hand-extra");
  if (!box) return;
  const entries = plan || [];
  box.innerHTML = "";
  // 空（0 个区 / 区空）⇒ 整块 `hidden`：零布局成本，手牌区自然拿回整行宽。
  box.hidden = entries.length === 0;
  for (const entry of entries) {
    const card = entry.card;
    // 四态已由 `extraHandPlan` 现算好（唯一派生）；这里只读结果。
    const face = entry.face || {};
    const chip = cardChip(
      card, face.selected, false, face.selectable,
      () => activateExtraHandCard(card.card_id), face.picked,
      // §8（用户 2026-12-07 口径）：铃**不在** `pending.pickable` 里，照直调 `cardFace`
      // 会得到 `DISCARD_AUTO_KEEP_NOTE` ⇒ 牌面底部挂一条只属于**手牌**的「不计入上限」
      // 小字。故这里 `note` **字面传空**（不透传 `face.note`），第 8 个参数照抄手牌那一行
      //（回放期 = `inactive`，不是 `.dis`）。弃牌询问里铃照常画 `.dis`（`.dis` 是对的）。
      "", Boolean(state.playback),
    );
    const slot = document.createElement("div");
    slot.className = "extra-slot";
    slot.setAttribute("data-skill-id", String(entry.skillId));
    slot.appendChild(chip);
    const tag = document.createElement("span");
    // chip 样式与武将块里的 `.hero-zone-tag` **同一份**（不另立第二套）；`.extra-tag`
    // 只补"压牌面**右上角** + pointer-events:none"（不吃点击，点牌仍然触发 `activateCard`；
    // 右上 = 让开左上角的玉牌花色 / 点数，用户 2026-12-07 窗口① 第 1 条）。
    tag.className = "hero-zone-tag extra-tag";
    tag.textContent = entry.label;
    slot.appendChild(tag);
    box.appendChild(slot);
  }
}

/** 点一张额外手牌区的牌（票 05）：按**此刻**的视图取那张牌，再交给
 * `card-face.js:activateCardNow` 现算 `cardFace` / 分支。
 *
 * 旧实现把渲染时的 `pendingNow` 与 `face` 关进点击闭包：`pending` / `seq` 不变而本地态
 * 变化（例如射却进入预发动）时，旧节点可能还在页面上，点击便按上一问分支走（或干脆
 * 点不动）。这里不再信任闭包里任何一份状态：额外区条目从**当前**快照现取（牌已不在
 * 额外区 ⇒ 不动作，不回落到已过期的牌面）；当前询问与四态由 `activateCardNow` 现算。
 */
function activateExtraHandCard(cardId) {
  if (state.playback) return;
  const view = tableViewForRender();
  const snapshot = (view && view.snapshot) || {};
  const entry = extraHandEntries(snapshot).find(
    (item) => String(item.card.card_id) === String(cardId));
  if (!entry) return;
  activateCardNow(entry.card);
}


/* ------------------------------------------- 手牌堆叠（hand-stack 票 01，用户 2026-12-06）
 *
 * 一屏放不下时不再靠"一次 3 张牌距"的横向翻页，改成**越叠越密的单行**：第 9 张起开始
 * 重叠，步长随张数连续压缩到下限 22（正好露出左上玉牌 x4..22）；触底仍溢出才退回翻页，
 * 且**一次翻一页**。用户裁定见 spec §2 Q2 / Q3 / Q11 / Q12 / Q16。
 *
 * 步长律（单位 dsu，**只压缩不展开**）：
 *   step = min(114 + 6, max(22, (可用宽 − 114) / (张数 − 1)))
 * 落法（style.css）：`--hand-step` 写在 `#t-hand` 上，相邻两张 margin-left =
 * (step − 114) × --dsu、`.hand` 的 gap 归零。step = 120 时总宽 = 8 × 114 + 7 × 6，
 * 与旧的 gap: 6 排版**逐像素一致** ⇒ 8 张以内零变化（spec §7 的硬要求）。
 *
 * **可用宽必须是运行时量**：日志键是固定 px、其余是 dsu ⇒ 窄壳（<≈1215px）只放得下 7 张，
 * 写死"8 张"必错。卡宽同样取首张牌面的 rect（取真实布局，不另抄一份卡宽）。
 */

/** 相邻两张牌的最小中心距（dsu）= 左上玉牌宽（`style.css` 的 `--card-*` 参数表）。 */
const MIN_STEP = 22;
/** 牌宽（dsu，= `style.css:--card-w`）：只用来把量到的 px 反解成这一屏的 dsu。 */
const HAND_CARD_W = 114;
/** `.hand` 的列间距（dsu）。落堆叠后 gap 归零，这个数只用来算"不重叠"的天然步长。 */
const HAND_GAP = 6;

/** 手牌张数 → 相邻两张牌的中心距（dsu）。纯函数：调用方给**量出来的**可用宽与卡宽。 */
function handStackStep({ count, available, cardWidth, gap }) {
  const natural = cardWidth + gap;
  // 一张牌没有"相邻"这回事；分母兜住 1，免得除零把 step 算成 Infinity。
  const span = Math.max(1, Number(count) - 1);
  const fit = (available - cardWidth) / span;
  // 量不到可用宽（NaN）时退回天然步长：宁可多占一屏，也不把牌叠成一坨。
  if (!Number.isFinite(fit)) return natural;
  return Math.min(natural, Math.max(MIN_STEP, fit));
}

/** 最近一次量到的步长（dsu）；0 = 还没量到 ⇒ 翻页键 fail-closed 不出现。 */
let handStepNow = 0;

/** 给 `#t-hand` 写一个 CSS 变量：真 DOM 走 `setProperty`；DOM 垫片的 `style` 是普通对象。 */
function handStyleSet(hand, prop, value) {
  const style = hand && hand.style;
  if (!style) return;
  if (typeof style.setProperty === "function") style.setProperty(prop, value);
  else style[prop] = value;
}

/** 撤掉堆叠步长：CSS 的 `--hand-step` 缺省值 120 重新生效（旧排版，不重叠）。 */
function handStyleClear(hand, prop) {
  const style = hand && hand.style;
  if (!style) return;
  if (typeof style.removeProperty === "function") style.removeProperty(prop);
  else delete style[prop];
}

/** 量一次手牌区：卡宽 / 这一屏的 dsu / 可用宽（**运行时量**，不写死张数或壳宽）。
 *
 * 星甘宁票 02：容器可给（缺省 = `#t-hand`）——额外手牌区用**同一份**度量与纯函数算自己的
 * 步长（不另写第二道公式）。两份的 dsu 都从各自首张牌面的 rect 反解，于是两块在不同缩放
 * 档下也不会算歪。 */
function handStackMeasure(container) {
  const hand = container || $("t-hand");
  if (!hand || typeof hand.querySelector !== "function") return null;
  const card = hand.querySelector(".card.face");
  if (!card || typeof card.getBoundingClientRect !== "function") return null;
  const cardW = Number(card.getBoundingClientRect().width);
  if (!(cardW > 0)) return null;
  const dsu = cardW / HAND_CARD_W;
  const style = typeof getComputedStyle === "function" ? getComputedStyle(hand) : null;
  const padL = parseFloat((style && style.paddingLeft) || "0") || 0;
  const padR = parseFloat((style && style.paddingRight) || "0") || 0;
  // `clientWidth` 含 padding（不含边框 / 滚动条）⇒ 内容宽 = clientWidth − 左右内边距。
  let boxW = Number(hand.clientWidth);
  if (!Number.isFinite(boxW) || boxW <= 0) {
    const rect = typeof hand.getBoundingClientRect === "function"
      ? hand.getBoundingClientRect()
      : null;
    boxW = Number(rect && rect.width) || 0;
  }
  if (!(boxW > 0)) return null;
  return { cardW, dsu, avail: boxW - padL - padR };
}

/** 把这一份手牌重新排一次：量宽 → 算步长 → 写 `--hand-step`（读数口 `data-hand-step`）。 */
function applyHandStack() {
  const hand = $("t-hand");
  if (!hand) return;
  // 量不到宽度时也换成"无 gap + 外边距"的落法：`--hand-step` 的 CSS 缺省值 120 正好 =
  // 牌宽 114 + 旧缝 6，排版与旧版一致（不许出现"量不到就变窄"）。
  hand.classList.add("is-overlap");
  const measured = handStackMeasure();
  handStepNow = 0;
  if (!measured) {
    // 量不到（页面隐藏 / 还没布局）时把上一次的步长也撤掉：否则换了一份更少的手牌、
    // 又恰好在隐藏页上重绘时，旧的小步长会把新牌叠成一坨；撤掉即回到 CSS 缺省 120。
    handStyleClear(hand, "--hand-step");
    if (typeof hand.removeAttribute === "function") hand.removeAttribute("data-hand-step");
    return;
  }
  const step = handStackStep({
    count: hand.children.length,
    available: measured.avail / measured.dsu,
    cardWidth: measured.cardW / measured.dsu,
    gap: HAND_GAP,
  });
  handStepNow = step;
  handStyleSet(hand, "--hand-step", step.toFixed(2));
  // 烟测 / 实机共用的读数口：**dsu**、1 位小数（8 张 = 120.0、60 张 = 22.0）。
  hand.setAttribute("data-hand-step", step.toFixed(1));
}

/** 额外手牌区的步长（星甘宁票 02）：**同一道纯函数**、**另一个变量**（`--extra-hand-step`）。
 *
 * 量序**单向**：先跑本函数、再跑 `applyHandStack`。额外区是 `#t-hand` 的兄弟，它的宽度与
 * 手牌区无关（`flex: 0 0 auto` + CSS 的 `max-width: 50%` 封顶），手牌区的可用宽则已经是
 * "行宽 − 额外区实宽 − 缝"（浏览器排版给的 `clientWidth`）——没有循环依赖，也没有第二道
 * 步长公式。空块（`hidden`）不量、不写变量（零布局成本）。
 *
 * 为什么先清掉上一次的步长：额外区的宽是**内容驱动**的（`flex: 0 0 auto`），留着旧步长
 * 再量就会让这一次的结果跟着上一次走（自反馈）。清掉 = 回到 CSS 缺省 120 再量。
 */
function applyExtraHandStack() {
  const extra = $("t-hand-extra");
  if (!extra) return;
  extra.classList.add("is-overlap");
  handStyleClear(extra, "--extra-hand-step");
  if (typeof extra.removeAttribute === "function") extra.removeAttribute("data-extra-hand-step");
  const count = extra.children ? extra.children.length : 0;
  if (extra.hidden || count <= 0) return;
  const measured = handStackMeasure(extra);
  if (!measured) return;
  const cardWidth = measured.cardW / measured.dsu;
  // 一张牌没有"相邻"这回事（`handStackStep` 的分母兜 1 会把它算成下限 22）；天然步长对。
  const step = count < 2
    ? cardWidth + HAND_GAP
    : handStackStep({
      count,
      available: measured.avail / measured.dsu,
      cardWidth,
      gap: HAND_GAP,
    });
  handStyleSet(extra, "--extra-hand-step", step.toFixed(2));
  // 与 `#t-hand[data-hand-step]` 同口径的读数口（烟测 U-HX-01 / 02）：dsu、1 位小数。
  extra.setAttribute("data-extra-hand-step", step.toFixed(1));
}

/** 当前步长的渲染宽（px）：`--hand-step` 是 dsu，乘回这一屏的 dsu 才是滚动距离。 */
function handStackPx() {
  const measured = handStackMeasure();
  if (!measured) return 0;
  return (handStepNow || HAND_CARD_W + HAND_GAP) * measured.dsu;
}

/** 一次翻一"页"：滚过一屏、留一张牌做锚点（`可用宽 − 一张牌宽`）。
 *
 * 叠得密时旧的"3 张牌距"几乎不动（22 × 3 = 66），所以改成按屏翻；`max(3 张牌距, …)`
 * 只是兜住"极窄壳的可用宽还不如 3 张牌"的退化情形，真页面上后一项恒更大。 */
function handPageStep() {
  const measured = handStackMeasure();
  if (!measured) return 0;
  return Math.max(handStackPx() * 3, measured.avail - measured.cardW);
}

function handScrollMax() {
  const hand = $("t-hand");
  if (!hand) return 0;
  return Math.max(0, (hand.scrollWidth || 0) - (hand.clientWidth || 0));
}

/** 两侧键的显隐 / 置灰：**只有步长触底 22 且仍溢出**才出现（8~39 张靠叠堆一屏放下，
 *  不该出现翻页键）；到头置灰；不占手牌区任何布局空间。 */
function syncHandNav() {
  const hand = $("t-hand");
  const prev = $("t-hand-prev");
  const next = $("t-hand-next");
  if (!hand || !prev || !next) return;
  // 上一次渲染若发生在隐藏页上（量不到宽度 ⇒ 步长被撤掉），这里补量一次：resize / scroll
  // 都是"页面已经可见"的时机；量到之后按键态就按新步长算。
  if (handStepNow <= 0) applyHandStack();
  const max = handScrollMax();
  const atFloor = handStepNow > 0 && handStepNow <= MIN_STEP + 0.01;
  const overflow = max > 1 && atFloor;
  const at = hand.scrollLeft || 0;
  prev.hidden = !overflow;
  next.hidden = !overflow;
  prev.disabled = !overflow || at <= 1;
  next.disabled = !overflow || at >= max - 1;
}

/** 点一下：朝 `dir`（-1 左 / +1 右）翻**一页**，走到头就停。 */
function scrollHand(dir) {
  const hand = $("t-hand");
  if (!hand) return;
  const page = handPageStep();
  if (!page) return;
  const from = hand.scrollLeft || 0;
  const to = Math.max(0, Math.min(handScrollMax(), from + dir * page));
  if (Math.abs(to - from) < 1) return;
  if (typeof hand.scrollTo === "function") {
    hand.scrollTo({ left: to, behavior: "smooth" });
    // 原生平滑滚动的收尾不保证有事件（末帧才对齐的浏览器）⇒ 稍后再同步一次按键态。
    window.setTimeout(syncHandNav, 320);
    return;
  }
  hand.scrollLeft = to;
  syncHandNav();
}

// 壳宽变了 ⇒ 可用宽与 dsu 一起变，步长必须重新量（原型同样在 resize 时重排；main.js 的
// 那条 resize 只同步按键态，重排要等下一次 renderTable，窄壳会留下一屏取不到的牌）。
if (typeof window === "object" && window && typeof window.addEventListener === "function") {
  window.addEventListener("resize", () => {
    // 量序与 `renderTable` 同一条（先额外区、后手牌区）。
    applyExtraHandStack();
    applyHandStack();
    syncHandNav();
  });
}

/* --------------------------------------------------- 弃牌堆面板（U4-05 / D11） */

/** 只读面板正文：时间倒序（最新在上），每行一张牌面（花色 + 点数 + 名）。
 *
 * 开合状态住 `modal.js`（`discardPanelIsOpen()`），本函数在关着时 **no-op**，
 * 因而可以直接挂在 `renderTable()` 的末尾做"面板开着时每次提交 / 回放步自动重画"。
 *
 * 数据源与表体同一份视图（`tableViewForRender()`）：回放期间是逐事件派生的 live view，
 * 其余是权威视图；**不**读引擎 / 记录流，也不给来源座位 / 区域。服务端
 * `snapshot.discard` 按**置入序**给牌面，反转即时间倒序。
 */
function renderDiscardPanel() {
  if (!discardPanelIsOpen()) return;
  const view = tableViewForRender();
  const snapshot = view && view.snapshot;
  const discard = (snapshot && snapshot.discard) || [];
  const summary = $("t-discard-summary");
  if (summary) summary.textContent = `共 ${discard.length} 张`;
  const body = $("t-discard-body");
  if (!body) return;
  body.innerHTML = "";
  body.scrollTop = 0;
  if (!discard.length) {
    const empty = document.createElement("p");
    empty.className = "dim discard-empty";
    empty.textContent = "弃牌堆里还没有牌。";
    body.appendChild(empty);
    return;
  }
  // N 多时纯滚动（CSS：正文 `overflow-y: auto`），不做分组、不做分页。
  for (const card of [...discard].reverse()) {
    const face = cardFaceNode(card, { static: true });
    face.classList.add("discard-card");
    body.appendChild(face);
  }
}

/* --------------------------------------------------- 中央舞台（U3-01 / D2–D5） */

/** 牌桌当前的武将名表：底行「座位号·武将名·区域」读 `snapshot.players[].hero_name`
 *  （U1-02 的展示契约，D10）。缺名时底行只写座位号 + 区域，不编一个名字。
 *
 *  读的是**牌桌正在渲染的那份视图**（:func:`tableViewForRender`）：回放期间 = 逐事件派生的
 *  live view，不是上一次提交的 `state.view`——底行与表体因此不会各读一份视图。 */
function stageHeroNameOf(seat) {
  const view = tableViewForRender();
  const snapshot = view && view.snapshot;
  const player = ((snapshot && snapshot.players) || []).find(
    (item) => Number(item.seat) === Number(seat));
  return (player && player.hero_name) || "";
}

/** 舞台重绘的计时器：**只负责到点重绘**，判定在 :func:`stageLane`（D5）。 */
let stageTimer = null;

function scheduleStageRender(now = stageNow()) {
  if (stageTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(stageTimer);
    stageTimer = null;
  }
  const items = (state.effectCards || []).concat(state.revealedCards || []);
  const next = nextStageDeadline(items, now);
  if (next === null) return;
  stageTimer = window.setTimeout(() => {
    stageTimer = null;
    renderProcessing();
  }, Math.max(0, next - now));
}

/** 中央舞台：把三组按入台顺序画进**同一个**换行流，并同步描述文本。
 *
 * `now` 参数是寿命判定的唯一时间输入（测试直接喂 `now`，不等真实时钟；D15）。
 */
function renderProcessing(now = stageNow()) {
  const box = $("t-processing");
  const reveals = stageRevealCards(now);
  const items = stageCardItems(state.effectCards || [], reveals, now);
  renderEffectCards(box, items, now);
  bindStageScroll(box);
  keepStagePinned(box);
  const contextNode = $("t-context");
  if (contextNode) contextNode.textContent = describeStage(now);
  renderStageAction(now);
  scheduleStageRender(now);
}

/** 中央舞台描述文本的**唯一派生点**：处理中 / 展示 / 弃牌三段（`renderPending` 也读它）。 */
function describeStage(now = stageNow()) {
  return describeStageGroups(state.effectCards || [], stageRevealCards(now), now);
}

/** 中央舞台要画的**公开亮牌**（M5-08a / U3-01）：记录流派生的那一份 + 当前询问自带的公开事实。
 *
 * 后者（``pending.reveal``）是服务端为「火攻弃牌步」下发的已亮牌：用户刷新 / 断线重连时
 * 记录可能已不在增量里，但这一步仍要看得见亮出的那一张。两者按牌 id 去重。
 * 它没有承载帧记录，故按**当前询问还挂着**这个事实展示（不入 `state.revealedCards`，
 * 换问即消失）；寿命仍由 `stageLane` 判定，不在渲染里特判。
 */
function stageRevealCards(now = stageNow()) {
  const cards = (state.revealedCards || []).slice();
  // 回放期间不画上一问的 `pending.reveal`：它属于旧询问，舞台此时该显示记录流派生的那几组。
  const pending = state.playback ? null : (state.view && state.view.pending);
  const reveal = pending && pending.reveal;
  const card = reveal && reveal.card;
  if (card && !cards.some((existing) => String(existing.card_id) === String(card.card_id))) {
    cards.push({
      ...stageItem(card, {
        lane: "showcase",
        frameId: 0,
        enteredAt: now,
        fromZone: { seat: reveal.seat, zone: "hand" },
      }),
      revealedBy: reveal.seat,
    });
  }
  return cards;
}

/** 中央舞台上层 = 当前动作（最近一条应答的人话；没有就写"等待行动"）。
 *
 * **结算完淡出**用「处理中组是否还有牌」当判据（无计时器）：牌还在处理区 = 正在结算
 * （不透明），牌全走了 = 这条动作已经落定（`.faded` 半透明 + CSS 过渡）。历史仍进事件流。
 */
function renderStageAction(now = stageNow()) {
  const textNode = $("t-action-text");
  if (!textNode) return;
  const records = state.logRecords || [];
  let lastAction = null;
  for (let index = records.length - 1; index >= 0; index -= 1) {
    if (records[index] && records[index].kind === "action") {
      lastAction = records[index];
      break;
    }
  }
  textNode.textContent = lastAction ? describeAction(lastAction.action) : "等待行动";
  const processing = (state.effectCards || []).filter(
    (item) => item.stage && item.stage.lane === "processing" && stageLane(item, now) === "visible",
  );
  const layer = $("t-action-layer");
  if (layer) layer.classList.toggle("faded", processing.length === 0);
}

/** 舞台行「粘底」（D3）：新牌落位时自动滚到可见；用户手动上滚过之后不再打扰。 */
function bindStageScroll(box) {
  if (!box || box.getAttribute("data-stage-scroll") === "bound") return;
  box.setAttribute("data-stage-scroll", "bound");
  box.addEventListener("scroll", () => {
    const top = Number(box.scrollTop) || 0;
    const height = Number(box.clientHeight) || 0;
    const bottom = Number(box.scrollHeight) || 0;
    box.setAttribute("data-stage-pinned", top + height >= bottom - 4 ? "true" : "false");
  });
}

function keepStagePinned(box) {
  if (!box || box.getAttribute("data-stage-pinned") === "false") return;
  box.scrollTop = Number(box.scrollHeight) || 0;
}

/** 节点是否带某个类（垫片 / 旧代码用 `className`，`classList` 未必同步；真 DOM 两者一致）。 */
function nodeHasClass(node, name) {
  if (!node) return false;
  if (node.classList && node.classList.contains(name)) return true;
  return String(node.className || "").split(/\s+/).includes(name);
}

/** 一张舞台卡面：复用 88×124 卡面（`cardFaceNode`），**题名**写在牌面上，左侧色条由 CSS 给。
 *
 * stage-caption 票 03（用户 2026-11-26 裁定）：底行的来源区（`0·貂蝉·手牌`）**退役**——
 * 牌在台上时要读的是"谁、用什么、对谁、做了什么"，而来源区连牌堆来源都写不出（空串）。
 * 题名是服务端下发的**分段数组**（`item.caption`），前端只排版：分色、换行（不拆词）、
 * 最多两行、绝不省略号。缺席（老录像 / 静态 jsonl）就不画，不编。
 *
 * **牌面标签照画**（bug-batch 票 01 / R11）：旧实现给 `cardFaceNode` 传了 `tags: false`
 * ⇒ 服务端早就下发的 `card.tags`（定乱牌上的「定乱」）在展示组上看不见。标签只来自那个
 * 字段，前端不按技能名 / 牌名做分支；底行仍由下面那格换成空串（舞台牌不写手牌信息）。
 */
function stageCardNode(item, heroNameOf) {
  const node = cardFaceNode(item, {
    static: true,
    // 底行（槽名 / 属性 / 范围）在舞台牌上**不画**：来源区退役后那一格没有内容，
    // 留着会把"武器 · 范围 2"这类手牌信息写到已结算的牌上。
    bottomLine: "",
    caption: item.caption || null,
  });
  node.classList.add("stage-card");
  node.setAttribute("data-stage-key", String(item.card_id));
  return node;
}

/** 题名的稳定指纹（分段文本 + 类名）：与它比"这一拍要不要重画"（D3 的同一口径）。 */
function stageCaptionFingerprint(caption) {
  const segments = Array.isArray(caption) ? caption : [];
  return segments.map((segment) => `${segment.cls}:${segment.text}`).join("|");
}

/** 淡出动画的**续播锚点**：把 CSS `animation` 直接推到 `now − fadeAt` 的位置。
 *
 * `renderEffectCards` 每次重绘都会把节点 `appendChild` 回容器（保持入台顺序）；对已有
 * 子节点而言这是"移出再插入"——浏览器的 CSS animation 会**从头播**，表现为淡出过程中
 * 反复闪回 opacity 1。负 `animation-delay` 让每次插入都从"该在的那一帧"开始：`now`
 * 越大 delay 越负，进度单调前进。淡出中新出生的节点同样适用，不依赖上一帧的计算样式。
 *
 * 时长与 `style.css` 的 1s / `session.js:STAGE_FADE_MS` 同一份；`animScale` 只缩 JS
 * 寿命（`stageLane`），不缩 CSS 动画。
 */
function syncStageCardFade(node, item, now) {
  if (!node || !node.style) return;
  const stage = item && item.stage;
  if (!stage || stageLane(item, now) !== "fading") {
    node.style.animationDelay = "";
    return;
  }
  const at = Number(now);
  const elapsed = Number.isFinite(at)
    ? Math.max(0, Math.min(STAGE_FADE_MS, at - Number(stageFadeAt(stage))))
    : 0;
  node.style.animationDelay = `-${elapsed}ms`;
}

/** 更新一张已经在台上的卡面：道 / 淡出类 / 底行 / 展示者角标（只改变的部分）。 */
function updateStageCardNode(node, item, now, heroNameOf) {
  const stage = item.stage;
  node.setAttribute("data-stage-lane", stage.lane);
  const lane = stageLane(item, now);
  node.classList.toggle("fading", lane === "fading");
  syncStageCardFade(node, item, now);
  node.classList.toggle("revealed-card", stage.lane === "showcase");
  // 题名只改**变了**的那一格（与底行同一条纪律：不整块重建卡面）。
  const caption = item.caption || null;
  const fingerprint = stageCaptionFingerprint(caption);
  const box = Array.from(node.children || []).find(
    (child) => nodeHasClass(child, "stage-caption"),
  );
  if (box ? box.getAttribute("data-caption-key") !== fingerprint : !!fingerprint) {
    if (box) node.removeChild(box);
    const next = caption && caption.length ? stageCaptionNode(caption) : null;
    if (next) {
      next.setAttribute("data-caption-key", fingerprint);
      node.appendChild(next);
    }
  }
  const seat = item.revealedBy !== undefined ? item.revealedBy : item.revealSeat;
  if (stage.lane === "showcase" && seat !== undefined && seat !== null) {
    node.setAttribute("data-reveal-seat", String(seat));
  } else {
    node.removeAttribute("data-reveal-seat");
  }
}

/** A1：一条记录是不是"判定牌进处理区"，是则返回刚入台的判定牌。
 *
 * 只读服务端事实：`card_move(reason=JUDGE, to=processing)` + 承载帧 `frame_kind=JUDGE`
 * （由 `applyEffectDelta` 已记在 `state.effectCards` 的帧表上）。不认技能 id。
 */
function judgmentCardFromRecord(record) {
  if (!record || record.kind !== "delta" || record.delta_type !== "card_move") return null;
  if (String(record.reason) !== "JUDGE") return null;
  const to = record.to_zone || {};
  if (String(to.zone) !== "processing") return null;
  const cards = record.cards || [];
  if (cards.length !== 1) return null;
  const frameId = stageFrameOf(record);
  if (!frameId || stageFrameKindOf(state.effectCards, frameId) !== "JUDGE") return null;
  return (state.effectCards || []).find(
    (item) => String(item.card_id) === String(cards[0].card_id),
  ) || cards[0];
}

/** A1：弹窗已开着时，把新判定牌**追加**到同一个窗口（不关窗、不重开、不覆盖前一张）。
 *
 * 只更新**弹窗正文**（`#t-options` 里的亮牌模板）；选中态 / 提交 / 放弃 / 提示条动作都不动。
 * 追加的是服务端 `card_move(reason=JUDGE)` 这条事实（最后一张红牌没有继续询问，只能走
 * 记录流）；下一份 pending 的 `judgment_reveal.cards` 是服务端聚合的权威顺序，提交时
 * `renderPending` 会用它整份覆盖，故这里只做"已开窗口的即时追加"，不写规则。
 */
function refreshJudgmentReveal(card) {
  if (!card || !state.dialog || !state.dialog.open) return;
  if (state.dialog.kind !== DIALOG_KINDS.reveal) return;
  const pending = state.view ? state.view.pending : null;
  if (!pending || !pending.judgment_reveal || pending.judgment_reveal.final) return;
  const box = $("t-options");
  if (!box) return;
  const cards = Array.isArray(pending.judgment_reveal.cards)
    ? pending.judgment_reveal.cards
    : [];
  const known = cards.some(
    (entry) => String(entry.card_id) === String(card.card_id),
  );
  const nextCards = known ? cards : [...cards, card];
  box.innerHTML = "";
  renderReveal({
    ...pending,
    judgment_reveal: { ...pending.judgment_reveal, cards: nextCards },
  });
  syncDialogHint();
}

/** 把舞台项画进任意容器（牌桌 / 回放页共用这一份渲染）。
 *
 * 按 `data-stage-key`（= card_id）**复用节点**：淡出不重建一屏；但每次为了保持入台顺序
 * 都会 `appendChild`（已有子节点 = 移出再插入），CSS `animation` 会从头播。故淡出进度
 * 由 :func:`syncStageCardFade` 的负 `animation-delay` 续上，重绘只前进、不回 opacity 1。
 * 被淡出结束的项真的从父节点移除。
 * 空舞台仍画「（空）」占位（U1-02 的既有读法）。
 */
const STAGE_SLIDE_SPEED = 1.2;   // px / ms：匀速（用户 2026-12-15 裁定 Q28-A）
const STAGE_SLIDE_MIN_MS = 120;
const STAGE_SLIDE_MAX_MS = 320;

/** 处理区重排后让**在场的卡**滑到新格子（2026-12-15 手感批 Q28）。
 *
 * 用户的口径：「杀还没消失对方出闪，立刻重新规划位置，杀匀速移过去」。这里不"规划"——
 * 位置永远由布局给，我们只把"旧格子 → 新格子"这段路程补成一条动画，于是：
 * - 被挤开的老卡是**滑**过去的，不再瞬移；
 * - 有卡消失时布局自然重排，还在滑的那张跟着新目标走，不存在"落点过期"这件事。
 *
 * 基准用 `offsetLeft/offsetTop`（**布局**位置），不用 `getBoundingClientRect`：
 * 后者读到的是一张还在滑的卡的**视觉**位置，拿它当基准会把上一轮动画的中间态算进下一轮。
 */
/** 一张舞台卡的**布局**位置（`offsetLeft/offsetTop` 不受 transform 影响）。
 *
 * `Number(...) || 0` 是给测试垫片的：垫片节点没有 `offsetLeft`，读成 0 之后所有位移都是
 * 0 ⇒ 下面直接跳过，测试里不会凭空多出一条动画。
 */
function stageLayoutPos(node) {
  return { left: Number(node && node.offsetLeft) || 0, top: Number(node && node.offsetTop) || 0 };
}

function stageReflowFlip(ordered, beforeLayout) {
  for (const node of ordered) {
    if (!node || !node.getAttribute || typeof node.animate !== "function") continue;
    const key = node.getAttribute("data-stage-key");
    const prev = beforeLayout.get(key);
    if (!prev) continue;
    const now = stageLayoutPos(node);
    const dx = prev.left - now.left;
    const dy = prev.top - now.top;
    if (Math.abs(dx) < 1 && Math.abs(dy) < 1) continue;
    const distance = Math.hypot(dx, dy);
    const duration = Math.round(Math.min(
      STAGE_SLIDE_MAX_MS,
      Math.max(STAGE_SLIDE_MIN_MS, distance / STAGE_SLIDE_SPEED),
    ));
    node.animate(
      [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "translate(0, 0)" }],
      { duration, easing: "cubic-bezier(.32,.72,.35,1)" },
    );
  }
}

function renderEffectCards(box, items, now = stageNow(), heroNameOf = stageHeroNameOf) {
  if (!box) return;
  const wanted = items || [];
  if (!wanted.length) {
    const onlyEmpty = box.children.length === 1 && nodeHasClass(box.children[0], "dim")
      && !nodeHasClass(box.children[0], "stage-card");
    if (!onlyEmpty) {
      box.innerHTML = "";
      const empty = document.createElement("span");
      empty.className = "dim";
      empty.textContent = "（空）";
      box.appendChild(empty);
    }
    return;
  }
  // 版式指纹：**键序 + 容器实宽**（卡面实宽由 `--dsu` 与容器宽共同决定，不必单列）。
  // 没变就既不重量步长、也不做 FLIP —— 这两件事都要读布局，30 张牌时每步都读就是一次
  // 明显的强制回流（用户 2026-12-15 报障"提交 / 选牌时会卡顿"）。
  const layoutKey = [
    wanted.map((item) => String(item.card_id)).join(","),
    Number(box.clientWidth) || 0,
  ].join("|");
  const layoutChanged = box.getAttribute("data-stage-layout-key") !== layoutKey;
  // 重排前的**布局**位置（键 = 舞台卡的身份，与下面复用节点用同一个键）。
  const beforeLayout = new Map();
  if (layoutChanged) {
    for (const node of [...(box.children || [])]) {
      const key = node.getAttribute ? node.getAttribute("data-stage-key") : null;
      if (key) beforeLayout.set(key, stageLayoutPos(node));
    }
  }
  const existing = new Map();
  for (const node of [...(box.children || [])]) {
    const key = node.getAttribute ? node.getAttribute("data-stage-key") : null;
    if (key) existing.set(key, node);
    else box.removeChild(node);
  }
  const ordered = [];
  for (const item of wanted) {
    const key = String(item.card_id);
    let node = existing.get(key);
    if (node) existing.delete(key);
    else node = stageCardNode(item, heroNameOf);
    updateStageCardNode(node, item, now, heroNameOf);
    ordered.push(node);
  }
  for (const node of existing.values()) box.removeChild(node);
  for (const node of ordered) box.appendChild(node);
  if (!layoutChanged) return;
  box.setAttribute("data-stage-layout-key", layoutKey);
  // 先排（写步长 / 内联 margin），再量位移——顺序反了会拿旧版式当基准。
  applyStageStack(box, ordered);
  stageReflowFlip(ordered, beforeLayout);
}

/** 处理区**重叠步长**（2026-12-15 手感批）：放不下时按手牌那一套压缩，不滚、不换行。
 *
 * 用户实机口径：舞台本来就在不停变动，"上下滑块"没法用；重叠显示更好读。
 * 判据全部是**运行时量出来的**（容器可用宽 / 卡面实宽），不写死张数断点——
 * 与 `handStackStep`（hand-stack 票 01）同一姿态，只是这里把结果直接写成内联
 * `margin-left`（舞台卡没有 `--hand-step` 那套变量，且数量在 1..N 之间跳）。
 *
 * 步长下限 = 18px：再窄就只剩一条色条。（取 18 而不是手牌那档 22，是因为舞台**没有翻页键**
 * ——溢出就是裁掉，宁可挤一点也不要看不见。按 768px 宽的舞台算，40 张仍能全部落在框内。）
 */
const STAGE_STACK_MIN_STEP = 18;

function applyStageStack(box, ordered) {
  if (!box) return;
  const cards = (ordered || []).filter((node) => nodeHasClass(node, "stage-card"));
  for (const node of cards) {
    if (node.style) node.style.marginLeft = "";
  }
  if (cards.length < 2) return;
  const width = Number(box.clientWidth) || 0;
  const cardWidth = Number(cards[0].offsetWidth) || 0;
  if (!width || !cardWidth) return;
  const step = Math.min(
    cardWidth,
    Math.max(STAGE_STACK_MIN_STEP, (width - cardWidth) / (cards.length - 1)),
  );
  for (let index = 0; index < cards.length; index += 1) {
    if (index > 0 && cards[index].style) {
      cards[index].style.marginLeft = `${(step - cardWidth).toFixed(2)}px`;
    }
  }
  box.setAttribute("data-stage-step", String(Math.round(step)));
}

/** 技能按钮右下角的状态补充（预发动 / 点它转化 / 可发动）；详情模态不读它。
 *
 * 徽标只描述**这一问给的入口**：有清单 ⇒ 预发动；已翻预发动、这一问给的却是一条普通
 * 候选（【蛊惑】的提供者入口）⇒ 仍是"可发动"，不冒充清单入口。 */
function skillBadgeText(skill, manifest, convertCards) {
  if (!skill) return "";
  if (manifest) return " · 预发动";
  if (convertCards.length) return " · 点它转化";
  return skill.available ? " · 可发动" : "";
}

/** 技能按钮的主题浮层宿主（skill-detail-ux 票 04 / spec §2.4）：头部 = 技能名 + 类别
 *  （**不带 N级**——正文自带「N级：」前缀），正文 = 与详情行**逐字相同**的当前级文本
 *  （`skillShownText`，服务端读口，前端不拼不裁）。原生 `title` 退休；`aria-label` 仍由
 *  调用方写（读屏文案不变）。渲染与三态写入共用这一处，别各写一套宿主。 */
function skillButtonTip(button, skill) {
  return skillTipHost(button, "button", {
    name: skill && (skill.name || skill.skill_id),
    kind: skillKindLabel(skill),
    desc: skillShownText(skill),
  });
}

/** 给技能按钮补上服务端三态（`active` / `suppressed` / `lost`）。
 *
 * 只有 `suppressed` 需要额外画禁止图标：它是"有但被挡住"（实例还在武将牌上，只是被
 * 【铁骑】等效果挡在解析之外），与"此刻不给入口"（`available=false`）和"失去"都不同。
 * 图标是内联 SVG（不引外部图片），颜色取现有强调红 `var(--accent)`；`aria-hidden`
 * 避免读屏重复，按钮的 `aria-label` 负责念出「名称（失效）」；悬停走主题浮层
 * （`skillButtonTip`，票 04 起不写原生 `title`）。
 */
function applySkillState(button, skill) {
  const skillState = (skill && skill.state) || "active";
  button.setAttribute("data-state", skillState);
  if (skillState !== "suppressed") return;
  button.classList.add("suppressed");
  button.setAttribute("aria-label", `${skill.name}（${skillStateLabel(skill)}）`);
  skillButtonTip(button, skill);
  const mark = document.createElement("span");
  mark.className = "skill-ban";
  // 垫片的 className / classList 不联动；两处都写，真 DOM 与烟测同一条判据。
  mark.classList.add("skill-ban");
  mark.setAttribute("aria-hidden", "true");
  mark.innerHTML = '<svg viewBox="0 0 16 16" focusable="false">'
    + '<circle cx="8" cy="8" r="6.4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
    + '<line x1="3.6" y1="12.4" x2="12.4" y2="3.6" stroke="currentColor"'
    + ' stroke-width="1.6" stroke-linecap="round"/></svg>';
  button.appendChild(mark);
}

/** 一条技能**在这份询问里**的可点性与点击动作；底部技能区与提示区技能组共用这一处。
 *
 * U1-06 的三态判据只在这里实现一次（各写一遍就会一个绿一个灰）：
 *
 * - `usable`：这条询问真的给了入口——已翻预发动 = 预发动清单在；其余 = 骨架
 *   `ActivateSkill` 候选 / 转化来源 / 转化清单任一在（与 `view.skills.available` 同源）。
 *   清单有两类消费者（W4-2 / W4-3）：已翻到预发动的技能（`preactivated`）= **复合动作**
 *   清单；转化技 = **本地入口**清单——两者都由 `pending.preactivations[skill_id]` 下发。
 * - `suppressed`：服务端标明技能失效——即使询问里碰巧还有同名入口也不许点；
 * - `inert`：失效 / 被动技（`ui.passive`）/ 锁定技——按钮只说明（悬停出描述），不接 click；
 * - `clickable` = `usable && !inert`。回放期间 `handler` 为 `null`（外观不变）。
 *
 * 点击动作与旧入口完全一致：清单 → 进入预发动；转化来源 → 切来源模式；
 * 骨架候选 → 直提态（选中那条候选）。`handler === null` = 此刻不给 click。
 */
function skillOffer(pending, skill) {
  const ui = skill.ui || {};
  const convertCards = ui.convert_sources || [];
  const preactivated = Boolean(skill.preactivated);
  const suppressed = skill.state === "suppressed";
  // 失效优先于一切入口：即使这份询问里还留着同名清单，也不显示"预发动"。
  const manifest = suppressed ? null : preactivationManifest(pending, skill.skill_id);
  // **已翻预发动 ≠ "只能走清单"**：同一条技能可以有第二个入口——【蛊惑】的"需要牌时"
  // 就是**提供者**：它在【闪】/【无懈可击】/濒死这些窗口里是一条普通的 `ActivateSkill`
  // 候选（`_guohuo_provider_offers`），与出牌阶段那份清单是两条路。判据只看**这一问给了
  // 哪种入口**：有清单 ⇒ 复合动作入口；没有清单但服务端说可用（`skill.available` = 这一问
  // 里有它的骨架候选）⇒ 直提态。故不能按 `preactivated` 一刀切成"只认清单"——那会让
  // 提供者入口在响应窗口里整片变灰（用户实机报障 2026-11-02）。
  const usable = !suppressed && isOwnPending(pending) && (
    Boolean(manifest) || Boolean(skill.available) || convertCards.length > 0
  );
  const passive = Boolean(ui.passive);
  // 锁定技也可以是**转化入口**（神关羽【武神】既是锁定技、又是‘只能’型转化）。这类
  // "锁定"没有"是否发动"要问，但玩家仍要挑来源牌与目标 ⇒ 按钮必须点得动。判据只读
  // "这一问有没有下发清单"，纯锁定技 / 被动技（无清单、无转化来源）照旧只做说明。
  // 注意：这里读的是 `locked`（规则类型，管失效与三态），**不是** `forced`（‘只能 / 可以’）。
  //
  // **裸骨架候选也算入口**（用户实机报障 2026-11-06：卧龙诸葛【八阵】在【闪】窗口里
  // 提示条写着效果、按钮却整片锁死 = 死路）。锁定技没有流水线 ⇒ 没有清单，但服务端
  // 确实在这一问里给了它的 `ActivateSkill`（`skill.available`）⇒ 点一下 = 选中那条候选
  // （与真【八卦阵】的装备按钮同一条直提态）。纯锁定 / 被动技两者皆无 ⇒ 仍只做说明。
  const lockedEntry = Boolean(skill.locked) && !passive
    && Boolean(manifest || skill.available);
  const inert = suppressed || (Boolean(skill.locked) && !lockedEntry) || passive;
  const clickable = usable && !inert;
  let handler = null;
  if (clickable && pending && !state.playback) {
    if (manifest) {
      handler = () => enterPreativation(skill, manifest);
    } else if (convertCards.length) {
      handler = () => toggleConvertSkill(skill);
    } else if (skill.available) {
      const index = (pending.legal_actions || []).findIndex(
        (action) => action.kind === "ActivateSkill" && action.skill_id === skill.skill_id,
      );
      if (index >= 0) handler = () => selectSkillCandidate(index);
    }
  }
  return {
    convertCards, preactivated, manifest, suppressed, usable, passive, inert, clickable, handler,
  };
}

/** 选中一条 `ActivateSkill` 候选 = 技能直提态（「将提交：发动【X】」）。
 *  底部技能按钮与提示区技能组共用这一处状态写入（`buildAction` 原样返回那条候选）。 */
function selectSkillCandidate(index) {
  state.selectedOption = index;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

/** 技能按钮：三态由**数据**决定（`locked` 表类型、`available` 表此刻能不能发动）。
 *
 * 纪律：
 * - **被动 / 锁定技**（`ui.passive` / `locked`）按钮只做说明：左键 / 右键都不动作，
 *   悬停出描述（U1-06）。被动预发动的入口在提示条的浮动选项行，不靠点按钮；
 * - **失效**（`state = suppressed`）：按钮保留并画禁止图标（见 :func:`applySkillState`），
 *   不可点；它不是"此刻不可用"（深灰）——失效是"有但被挡住"；
 * - 可发动的主动技 / 装备技：绿（`.ready`）且可点；此刻不可用：深灰（`.unavailable`）；
 * - 清单顺序由服务端给（武将在前、装备在后），这里**只渲染**，不自己重排。
 *
 * **预发动（W4-1 / W4-2）**：`skill.preactivated` 的技能走**清单入口**——点它进入
 * 清单驱动的本地态（确认 = 复合动作、取消零提交），不再去 `legal_actions` 里找
 * 骨架候选（已翻的技能连骨架都没有）。未翻的技能照旧：转化技点它进入来源模式，其余
 * 点一下 = 选中那条 `ActivateSkill` 候选。判据与点击动作都住在 :func:`skillOffer`。
 *
 * **格子（报障 2026-11-01）**：底部技能区是**固定 3 列 × 6 行**的等大网格（CSS 里
 * `#t-skills`），故按钮上只放名字的前 4 个字（:func:`shortSkillName`）；类别 / 徽标
 * 副行（`.kind`）由 CSS 隐藏但仍在节点里，完整名字 + 类别 + 徽标写进 `aria-label`，
 * 悬停走主题浮层 `#skilltip`（`skillButtonTip`，票 04 起不写原生 `title`）。多于 18 条
 * （现役武将到不了）按同一份等分继续往下排，仍等大、一个都不裁——面板的格高来自 CSS，
 * JS 只负责顺序与标签。
 */
function renderSkills(view) {
  const box = $("t-skills");
  if (!box) return;
  box.innerHTML = "";
  const skills = view.skills || [];
  if (!skills.length) {
    box.innerHTML = '<span class="dim">（无武将，或本局未发放武将）</span>';
    return;
  }
  const pending = view.pending;
  // bug-batch 票 01 / R12：清单在服务端已按 `(owner, skill_id)` 去重（两张【八卦阵】分属
  // 两人时只留**我**那条），这里再兜一层**同 id 只画一次**——同一 `skill_id` 出现两个按钮
  // 在界面上是两个一模一样、点谁都不知道是谁的（用户实机报障）。跨座位的同 id 实例由服务端
  // 收口；这一层是"服务端漏了也不出双按钮"的最后一道。
  const rendered = new Set();
  for (const skill of skills) {
    if (!skill || !skill.skill_id) continue;
    if (rendered.has(skill.skill_id)) continue;
    rendered.add(skill.skill_id);
    const offer = skillOffer(pending, skill);
    const { convertCards, preactivated, manifest, usable, passive, clickable } = offer;
    const category = skillCategory(skill);
    const limitedUsed = Boolean(skill.limited_used);
    const awakened = Boolean(skill.awakened);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `skill cat-${category.key}`;
    if (skill.locked) button.classList.add("locked");
    if (passive && !skill.locked) button.classList.add("passive");
    if (clickable) button.classList.add("ready");
    else if (!offer.inert) button.classList.add("unavailable");
    // **带外观组件的技能按钮不置 disabled**（票 05）：禁用的 `<button>` 在真浏览器里**收不到
    // 任何鼠标事件**（含中键 `auxclick`），而用户的设计正是"鼠标中键点技能按钮时显示一个
    // 弹窗"。这类按钮的左键仍然没有处理器（它不可发动），中键 / 「只查看」开只读窗。
    const hasAppearance = Boolean(skill.appearance);
    button.disabled = !clickable && !hasAppearance;
    button.setAttribute("data-skill-id", skill.skill_id);
    button.setAttribute("data-available", String(skill.available));
    // 觉醒后出现的技能（服务端 `star`）：**只留读数**。2026-12-04 用户口径"只显示技能名称"
    // 之后按钮上不再画 ☆ 小字，但这个整局事实仍是可读的（DevTools / 烟测读这一个属性）。
    if (skill.star === true) button.setAttribute("data-star", "true");
    button.setAttribute("data-usable", String(usable));
    button.setAttribute("data-locked", String(skill.locked));
    // 2026-12-04 技能分类 / 整局状态：class 与 data-* 是样式的唯一判据（不按技能名分支）。
    // 限定 / 觉醒的 `limited_used` / `awakened` 来自服务端投影（引擎只读口），缺字段按 false。
    button.setAttribute("data-skill-type", String(skill.skill_type || "NORMAL"));
    if (category.key === "limited") {
      button.setAttribute("data-limited-used", String(limitedUsed));
    }
    if (category.key === "awakening") {
      button.setAttribute("data-awakened", String(awakened));
    }
    // 悬停主题浮层（skill-detail-ux 票 04 / spec §2.4）：头部 = 技能名 + 类别（**不带 N级**），
    // 正文 = 与详情行逐字相同的当前级文本（`skillShownText`，服务端读口：当前级文案 or 默认
    // 完整描述）。原生 `title` 退休，`aria-label` 仍写在下面。
    skillButtonTip(button, skill);
    if (!offer.suppressed) {
      if (preactivated) button.setAttribute("data-preactivated", "true");
      if (convertCards.length) button.setAttribute("data-convert", String(convertCards.length));
      if (manifest) button.setAttribute("data-preactivation", String(manifest.length));
    }
    const kind = skillKindLabel(skill);
    const badge = offer.suppressed
      ? ""
      : skillBadgeText(skill, manifest, convertCards);
    // 报障 2026-11-01 / 2026-12-04：格子是固定 3 列 × 6 行的等大网格 ⇒ 名字只放前
    // `SKILL_NAME_MAX_CHARS`（4）个字；类别 / 状态 / ☆ 都**不再画小字**（用户验收口径：
    // "只显示技能名称"），分类改为材质 / 颜色，状态改为可发动绿高亮、限定金/已用灰、
    // 觉醒灰/金渐变。完整名字 + 类别 + 状态仍进 `aria-label`；悬停走主题浮层（`skillButtonTip`）。
    const shownName = shortSkillName(skill.name);
    // 第二层信息 = **整局状态 + 此刻能不能发动**（2026-12-04）：
    // 限定技回答「用过没有」，觉醒技回答「觉醒没有」，其余回答「现在可不可发动」。
    // 可发动与否仍只读 `skill.available`（C 族不在这里另判一次）。
    let stateText = "";
    if (offer.suppressed) stateText = "失效";
    else if (category.key === "limited") {
      stateText = limitedUsed ? "已用" : (skill.available ? "未用·可" : "未用");
    } else if (category.key === "awakening") {
      stateText = awakened ? "已觉醒" : (skill.available ? "可觉醒" : "未觉醒");
    } else if (category.key === "locked") {
      stateText = "常驻";
    } else if (skill.available) {
      stateText = "可发动";
    } else {
      // 主动 / 被动 / 主公：这一问没给入口。写「待机」而不是留空——用户要能一眼回答
      // "现在能不能发动"；留空只剩一个灰块，答不出来（2026-12-04）。
      stateText = "待机";
    }
    const nameNode = document.createElement("span");
    nameNode.className = "sk-name";
    nameNode.textContent = shownName;
    const kindNode = document.createElement("span");
    kindNode.className = "kind";
    kindNode.textContent = `${kind}${badge}`;
    button.appendChild(nameNode);
    button.appendChild(kindNode);
    const stateSuffix = stateText ? ` · ${stateText}` : "";
    button.setAttribute("aria-label", `${skill.name}（${kind}${badge}${stateSuffix}）`);
    applySkillState(button, skill);
    if (offer.handler) button.addEventListener("click", offer.handler);
    // 技能外观组件（票 05）：带外观组件的技能多一个只读入口。
    //  - **中键**点技能按钮（`auxclick` 的 `button === 1`）开只读弹窗；
    //  - 按钮区另多一格「只查看」（左键 / 中键都开）——化身是触发技、按钮本身是灰的
    //    （禁用的 `<button>` 收不到鼠标事件），故 Q1 的签字是"按钮区多一个按钮"。
    if (hasAppearance) {
      button.setAttribute("data-appearance", String(skill.appearance.kind || ""));
      button.addEventListener("auxclick", (event) => {
        if (!event || event.button !== 1) return;
        if (event.preventDefault) event.preventDefault();
        openAvatarAppearance(skill.skill_id);
      });
      box.appendChild(button);
      box.appendChild(skillAppearanceButton(skill));
      continue;
    }
    box.appendChild(button);
  }
}

/** 「只查看」按钮（票 05 / Q1）：带外观组件的技能在按钮区多出来的那一格。
 *
 *  左键 / 中键都只开**只读**弹窗——不发动任何东西、不改选择态、不发请求。文案是界面
 *  自己的（不是技能名），技能名仍在悬停里说明"看的是谁的化身牌"。
 */
function skillAppearanceButton(skill) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "skill skill-look";
  button.setAttribute("data-appearance-for", skill.skill_id);
  button.textContent = AVATAR_LOOK_LABEL;
  button.setAttribute("title", `查看【${skill.name}】的化身牌与技能（只读）`);
  const open = (event) => {
    if (event && event.preventDefault) event.preventDefault();
    openAvatarAppearance(skill.skill_id);
  };
  button.addEventListener("click", open);
  button.addEventListener("auxclick", (event) => {
    if (!event || event.button !== 1) return;
    open(event);
  });
  return button;
}

/** 改判窗口的**只说明**入口文案：两版【鬼才】与张角【鬼道】的选择都是「选一张牌 → 提交」，
 * 没有第二套选择方式。标准版候选只给手牌、界版还含装备区（M6 票 14）、【鬼道】只收黑色牌
 * （feng-zhangjiao 票 02），故这里说「一张牌」而不是「一张手牌」——文案对三版都成立。 */

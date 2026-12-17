/* SGS 前端 · 询问渲染：按询问种类分派到各自的专用面。
 *
 * 没有「合法行动逐条铺按钮」的候选列表逃生梯（U2-03）：能答的九类询问各有专用面，
 * 其余一律 fail-closed（「这一步没有可用的界面」）。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------------------ 询问归属 */

/** 这一问是不是**自己**的（U1-03）：只有询问者 = 查看者座位时才铺可点控件。
 *
 * 查看者真源与服务端同一条：会话载荷的 `human_seat`（缺省退回投影快照的 `seat`）。
 * 其他座位的询问只在那个座位块下方显示一行文本（spec §3.3）。查看者缺失 / 未声明时
 * **不认作自己的**（fail-closed，与服务端 `viewer is None ⇒ foreign` 同姿态）；旧载荷
 * 没有 `actor` 时才按"自己的"处理（回放 / 合成载荷的兜底）。
 */
function isOwnPending(pending, view = state.view) {
  if (!pending) return false;
  if (pending.actor === null || pending.actor === undefined) return true;
  const viewer = view ? (view.human_seat ?? (view.snapshot && view.snapshot.seat)) : null;
  if (viewer === null || viewer === undefined) return false;
  return Number(pending.actor) === Number(viewer);
}

/** 倒计时锚点：同一询问序号在轮询刷新时**不**重置（只有新询问才重新起表）。 */
function syncPendingClock(view) {
  const seq = view && view.pending ? view.pending.seq : null;
  const clock = state.pendingClock;
  if (seq === null || seq === undefined) {
    clock.seq = null;
    clock.receivedAt = 0;
    return;
  }
  if (seq !== clock.seq) {
    clock.seq = seq;
    clock.receivedAt = Date.now();
  }
}

/** 右端动作（结束出牌 / 放弃）的稳定报文值：**唯一**一份前端常量。
 *
 * 这两个动作不占"简单询问的浮动选项行"，统一由提示条右端画（`renderRightActions`）；
 * 主按钮绑定与候选查找都读这里，别在别处再写字符串字面量。
 */
const RIGHT_ACTION_KINDS = Object.freeze({ endPhase: "EndPhase", pass: "Pass" });

function isRightAction(action) {
  return !!action
    && (action.kind === RIGHT_ACTION_KINDS.endPhase || action.kind === RIGHT_ACTION_KINDS.pass);
}

/* ------------------------------------------------------------ 询问面的生命周期 */

/** 页脚 `#t-choice` 的**显式寿命**（票 07）：每次写入带一个序号，下一次 reset / 下一条
 *  写入 / 超时都能只清"自己那一代"——不再靠"下一次 `renderPending` 恰好被调到"兜底。
 *
 *  票面根因（spec §1 #5 第一类）：`answer.js` 七处只写不清（含 `takeover()` 那句写在
 *  `refresh()` **之后**的"已请服务端判定一次…"），于是页脚会停在上一问的判定文案上。
 *  现在**唯一**写入口是 :func:`setAskChoice`，**唯一**清除点是 :func:`resetAskChoice`。
 */
const askChoiceLifetime = { seq: 0, timer: null };

/** `#t-choice` 的兜底寿命（毫秒）：只给**判定类**文案（提交被拒 / 已请判定 / 已过期）。
 *
 *  状态类文案（"将提交：…" / "还要选 2 名角色"）**不超时**——它们由渲染重算，超时清掉
 *  会让页脚在玩家没动的时候自己变空。故 `ttlMs` 缺省 0 = 不排计时器，只受 reset 管。
 */
const ASK_CHOICE_VERDICT_TTL_MS = 8000;

/** 写页脚 `#t-choice`（**唯一**写入口）；`ttlMs > 0` 时到期自动清掉这一代。 */
function setAskChoice(text, ttlMs = 0) {
  const node = $("t-choice");
  askChoiceLifetime.seq += 1;
  const token = askChoiceLifetime.seq;
  if (askChoiceLifetime.timer !== null) {
    window.clearTimeout(askChoiceLifetime.timer);
    askChoiceLifetime.timer = null;
  }
  if (node) node.textContent = text === undefined || text === null ? "" : String(text);
  if (ttlMs > 0) {
    askChoiceLifetime.timer = window.setTimeout(() => {
      askChoiceLifetime.timer = null;
      // 已经被下一条写入 / 一次 reset 取代 ⇒ 这一代不许再动 DOM。
      if (askChoiceLifetime.seq !== token) return;
      const target = $("t-choice");
      if (target) target.textContent = "";
    }, ttlMs);
  }
}

/** 清页脚并**作废在飞的超时**（只由 :func:`resetAskSurface` 调）。 */
function resetAskChoice() {
  askChoiceLifetime.seq += 1;
  if (askChoiceLifetime.timer !== null) {
    window.clearTimeout(askChoiceLifetime.timer);
    askChoiceLifetime.timer = null;
  }
  const node = $("t-choice");
  if (node) node.textContent = "";
}

/** **清空询问面**（票 07 A：**唯一**实现）：提示文本 / 询问文本 / 技能串 / 目标提示 /
 *  选项格 / 技能按钮组 / 页脚 / 弹窗标题条镜像，并复位 `#t-context` 的归属说明。
 *
 *  三个调用点（别处一个字都不写）：
 *  ① :func:`blankAskSurface` —— 一批记录起播；
 *  ② :func:`renderPending` **头部** —— 每次重绘都从清空的面开始；
 *  ③ `session.js:commitView` 的**终局分支** —— 它在 `renderPending` 之前 `return`。
 *
 *  `keepOptions`：亮牌窗的**累积正文**挂在 `#t-options` 上（洛神连续判定 / 五谷持久展示），
 *  起播时它属于"这一问还在继续"，故由 `blankAskSurface` 显式保留；其余调用一律清。
 */
function resetAskSurface({ keepOptions = false } = {}) {
  const prompt = $("t-prompt");
  if (prompt) prompt.textContent = "";
  const hints = $("t-skill-hints");
  if (hints) hints.textContent = "";
  const targetHint = $("t-target-hint");
  if (targetHint) targetHint.textContent = "";
  const promptSkills = $("t-prompt-skills");
  if (promptSkills) promptSkills.innerHTML = "";
  if (!keepOptions) {
    const options = $("t-options");
    if (options) {
      options.innerHTML = "";
      // 上一问的"提交中…"不跨问（qunying 票 04 [G1] 的那一行反馈只属于在飞的那一次）。
      options.classList.remove("is-submitting");
    }
  }
  // 弹窗标题条的**镜像**（`modal.js:syncDialogHint` 把 `#t-target-hint` 抄过去）：窗口不关时
  // 没人重算它 ⇒ 上一问的步骤提示会留在标题条上（`keepDialog` 分支的残留）。
  resetDialogHint();
  // `#t-context` 全项目原本**没有清除点**：终局 / 起播后它停在上一批的"处理中：【X】"上。
  const contextNode = $("t-context");
  if (contextNode) contextNode.textContent = "";
  resetAskChoice();
  // 文案编辑器的显隐读的是同一份"当前这一步"：顺手同步，免得按钮停在上一问的状态。
  if (typeof promptSyncEditor === "function") promptSyncEditor();
}

/** **清空询问面（起播）**：回放期演的是"上一问**已经答完**"之后发生的事。
 *
 *  `session.js:applyView` 在一批记录起播时调用。旧询问的七件套都不再属于当前这一步；
 *  此前只有 `#t-prompt` / `#t-choice` 被清，其余几样一直挂到**下一次** `renderPending`
 *  才被冲掉——那一问可能隔着几十条记录（M6 实机报障的三条同源症状）。
 *
 *  **亮牌窗例外**：`state.dialog.kind` 是 `reveal` 时窗口与它的正文都留着——亮牌是公开 /
 *  授予的牌面展示，记录流还会往里追加（洛神的连续判定靠 `refreshJudgmentReveal` 把 JUDGE
 *  记录接在已开的窗口上；五谷的持久亮牌跨整个结算）。它自己的出口有两条：源结算帧出栈
 *  （`modal.js:syncPlaybackDialog`）或下一问提交（`syncDialog`）。持久亮牌模式下正文画在
 *  `#t-dialog-reveal`、`#t-options` 留在提示区 ⇒ 那份仍属于上一问，照样清。
 */
function blankAskSurface() {
  const options = $("t-options");
  const body = $("t-dialog-body");
  // 正文这时**挂在弹窗正文槽里**吗（`renderPending` 的分派器把它写进 `#t-options`，
  // `modal.js:applyDialogContentMode` 再把它搬进正文槽）——亮牌窗的累积正文就在那儿。
  const bodyOwnsOptions = !!options && !!body && options.parentNode === body;
  // 票 01：涉猎的 2.5 秒结果态也跨"提交后的这一批回放"保留（与亮牌窗同一条理由：
  // 起播即让位会把刚刷新的结果当场收掉，玩家看不到"拿走了哪几张"）。
  const keepDialog = state.dialog.open
    && (state.dialog.kind === DIALOG_KINDS.reveal
      || (state.dialog.kind === DIALOG_KINDS.suit && suitResultActive()));
  if (!keepDialog) {
    // 弹窗收起时 `closeDialogDom()` 会把 `#t-options` 搬回提示区，故 reset 放在它**之后**：
    // 上一问的排列面 / 选项 / 槽位不跟着回到提示条上。
    closeDialogDom();
  }
  resetAskSurface({ keepOptions: keepDialog && bodyOwnsOptions });
}

/* ------------------------------------------------------------ 询问渲染 */

/** 手选路径：点牌设焦点、点座位选目标、选出一组**候选里真有**的组合才可提交。 */
function renderPending(view) {
  const pending = view && view.pending;
  // 票 07 A（调用点 ②）：**每一次** renderPending 都从清空的询问面开始——旧的页脚寿命、
  // 目标提示、技能串、选项格不会再跨问残留（此前只清其中两样，其余等下一次渲染兜）。
  resetAskSurface();
  // ai-qeval 票 08：只读观战到考试 seq 暂停 —— **不铺可点控件**（题注 +「继续」住 watch.js）。
  // 判据只读服务端下发的 `view.watch`；普通会话没有这一格，下面逐条不变。
  if (view && view.watch) {
    if (typeof renderWatchPaused === "function") {
      renderWatchPaused(view);
      return;
    }
  }
  // 用户 2026-11-30：提示区**不再铺**技能按钮组（右侧技能区的高亮已够用，玩家几乎不用
  // 这里的按钮）。`#t-prompt-skills` 节点仍在（resetAskSurface 清它），但恒为空。
  // 票 01：涉猎提交后的 2.5 秒结果态（仅发动者本地）。它**压过**下一问的表面直到计时
  // 结束：牌桌已按新视图重画，询问面留在这里展示"拿走了哪几张"；计时结束再画真正的下一步。
  if (!state.playback && suitResultActive()) {
    renderSuitResult();
    setActionLabels(false, false);
    resetRightActions();
    resetCountdown();
    syncDialog();
    enforceActionFreeze();
    if (!state.suitResultTimer) {
      state.suitResultTimer = window.setTimeout(() => {
        state.suitResultTimer = null;
        state.suitResult = null;
        renderPending(state.view);
      }, Math.max(0, state.suitResult.until - Date.now()));
    }
    return;
  }
  syncPendingClock(view);
  // 重新渲染的界面是四键状态的**新真源**：丢弃上一次提交留下的冻结快照（请求还在飞时
  // `submitBusy` 为真，快照留着由 `enforceActionFreeze()` 继续压住四键）。
  if (!state.submitBusy) releaseActionButtons(false);
  // 2026-12-15 手感批：清空前记下**滚动宿主的滚动位置**，铺完在下一帧还回去。
  // 用户报障："选项多的时候点第二行，它自己跳回顶部"——`innerHTML = ""` 让容器瞬间变空，
  // 祖先的 scrollHeight 缩水、浏览器把 scrollTop 夹回 0，再铺回来时已经没得可还。
  // 放到 rAF 里还：这一问的渲染可能走任一分支（含提前 return），只有那个时机能保证铺完了。
  const optionsScrollSnap = typeof optionsScrollSnapshot === "function" ? optionsScrollSnapshot() : null;
  $("t-options").innerHTML = "";
  if (optionsScrollSnap && optionsScrollSnap.length) {
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => optionsScrollRestore(optionsScrollSnap));
    } else {
      optionsScrollRestore(optionsScrollSnap);
    }
  }
  // 弹窗模板可能给选项组换版式（选择型的 2×2 网格）；每个询问重新渲染时先复位，
  // 避免上一问的模板类名留在下一问。
  $("t-options").classList.remove("suit-options");
  // 询问文本：**需要做什么**（服务端 `context.requirement`）优先；没有就退回引擎的通用 prompt。
  // 亮牌（票 11）另有一条派生文案 `harvest.hint`：409 裸 Query 没有 `context` 时也用它，
  // 不会掉回引擎那句通用的「请从选择面里选择一张牌」（公开处理区的文案 bug）。
  // 票 19：**没有询问**、但五谷结算帧还活着（逐目标暂停的中间视图）时同样读 `harvest.hint`
  // ——亮牌窗正开着等下一名目标拿牌，提示行不该说「（没有待应答的询问）」。
  const pendingless = pending ? null : harvestStateWithoutPending();
  const requirement = (pending && pending.context && pending.context.requirement)
    || (pending && pending.harvest && pending.harvest.hint)
    || (pendingless ? pendingless.hint : null)
    || null;
  $("t-prompt").textContent = requirement
    || (pending ? pending.prompt : "（没有待应答的询问）");
  // 用户 2026-11-30：主提示行也归「改这段文案」管 —— 键 = 这一问归属技能的
  // `<skill_id>.ask`（覆盖层；没有就照旧用服务端那句 requirement / prompt）。
  if (typeof promptAskForPending === "function") {
    const override = promptAskForPending(pending);
    if (override) $("t-prompt").textContent = override;
  }
  // 「改这段文案」的显隐读的是"当前这一问可改的那一格"，每次渲染后同步（含非预发动的主提示行）。
  if (typeof promptSyncEditor === "function") promptSyncEditor();
  // 转化技正在等玩家点牌时，说清"现在要做什么"：这是**界面自己**开的模式，服务端的
  // 通用 prompt 读不出它。**预发动不再改这里**（票 08 第 7 条）：它把"现在第几步、要做什么"
  // 交给提示行 / 页脚的文案模板（`preactivationStepHint` → `promptQuestionForStep`），
  // `#t-prompt` 保持服务端那句，免得两条泛化文案各说一套。
  if (state.convertSkill !== null) {
    const skill = (view.skills || []).find((item) => item.skill_id === state.convertSkill);
    const text = skill && skill.ui && skill.ui.requirement;
    if (text) $("t-prompt").textContent = text;
  }
  // 描述文本 = 效果区（处理区）当前内容的说明，**不**再写服务端的"本窗口：谁对谁使用…"。
  // 那条只在询问到达时更新，回放期间会残留；效果区那行才与牌桌同步（用户裁定）。
  const contextNode = $("t-context");
  if (contextNode) contextNode.textContent = describeStage();
  // 用户 2026-11-30：**不再显示技能介绍**（`context.skill_hints` 那一行）。`#t-skill-hints`
  // 节点仍在（resetAskSurface 清它、烟测按存在性断言），但恒为空、CSS 里也不占位。
  $("btn-submit").disabled = true;
  $("btn-cancel").disabled = true;
  // 排列是**强制、无取消**（spec §4.3 / Q9(d)）：进入排列面时把取消按钮整个藏起来；
  // 其余询问路径照旧显示（本行是唯一的复位点，分支只负责按需隐藏）。
  $("btn-cancel").hidden = false;
  const targetHint = $("t-target-hint");
  if (targetHint) targetHint.textContent = "";
  if (!pending) {
    setActionLabels(false, false);
    resetRightActions();
    resetCountdown();
    syncDialog();
    return;
  }
  // 其他座位的询问（U1-03）：提示条只写"等待"，可点控件一律不铺；该座位的武将块下方
  // 由 `renderRingSeats` 显示“正在响应…”。倒计时也不显示（AI 即时回答 / 他人窗口）。
  if (!isOwnPending(pending)) {
    $("t-prompt").textContent = "等待其他座位响应…";
    if (targetHint) targetHint.textContent = "";
    // 五谷（票 11 / D4）：AI 目标拿牌时亮牌弹窗仍留在人类屏幕上（只读、不可点）。
    // 正文照画、目标条按新状态更新；`interactive:false` 保证一张牌都不接 click。
    if (stepDialogKind(pending) === DIALOG_KINDS.reveal) {
      renderReveal(pending, { interactive: false });
    }
    // 票 01：涉猎的亮牌在公开处理区——其他人也看得到这条弹窗（只读；五张牌面公开）。
    if (stepDialogKind(pending) === DIALOG_KINDS.suit) {
      renderSuitPick(pending, { interactive: false });
    }
    // 票 93：两行观看面的位置是公开形状——非应答者也画两行、牌面为「?」、不给 click。
    if (stepDialogKind(pending) === DIALOG_KINDS.watchTwoRows) {
      renderWatchRows(pending, { interactive: false });
    }
    $("btn-submit").disabled = true;
    $("btn-cancel").disabled = true;
    resetRightActions();
    resetCountdown();
    syncDialog();
    return;
  }
  // 自动展开（qunying 票 11）：引擎点名的清单（`pending.auto_start`，只有"前一个事件结算完、
  // 下一个事件待选"时才出现）在**这一问刚渲染**时直接摊开，玩家不必再点一次技能按钮。
  // 进入清单会自己把这一问重绘一遍，故这里直接返回、不重复渲染。
  if (autoStartPreativation(pending)) return;
  const actions = pending.legal_actions || [];
  const kind = renderKind(pending, actions);

  if (kind === "picker") renderPicker(pending);
  else if (kind === "discard") renderDiscard(pending);
  else if (kind === "preactivation") renderPreativation(pending);
  // 同一时机的激活面（票 02）：N ≥ 2 条技能候选 ⇒ 一张面选一条发动（末条「都不发动」）。
  else if (kind === "activation-face") renderActivationFace(pending, actions);
  else if (kind === "preactivation-entry") renderPreativationEntry(pending);
  else if (kind === "seat") renderSeatPick(pending);
  else if (kind === "seat-multi") renderSeatMultiPick(pending);
  else if (kind === "own-hand-pick") renderOwnHandPick(pending);
  else if (kind === "own-zone-pick") renderOwnZonePick(pending);
  // 跨座位公开区直选（qunying 票 03a）：面里的牌在任何座位的装备 / 判定区，点一张即提交。
  else if (kind === "public-zone-pick") renderPublicZonePick(pending);
  else if (kind === "slots") {
    // 选择面也要**指到那条候选**：引擎只发一条 `SelectCards` 骨架，具体 `picks` 由
    // `buildAction()` 补上；不指过去它就没有可补的对象 ⇒ `buildAction()` 返回 null ⇒
    // 点完槽位提交按钮仍然是灰的（本轮实测：点第 1 个槽位后 picks=[0] 而按钮不可点）。
    const index = actions.findIndex((action) => action.kind === "SelectCards");
    if (index >= 0) state.selectedOption = index;
    // 「提供一张 B」（票 14）：**就地**渲染（不铺选择面块），候选牌在牌桌上直接亮起。
    if (isProvide(pending)) renderProvide(pending);
    else renderSlots(pending);
    // 选择面这一步可不可以取消（票 01 的技能流水线给出一条 `Pass`）。
    $("btn-cancel").disabled = state.picks.length === 0 && !cancelAction(pending);
  }
  else if (kind === "direct") renderDirect(actions[0], pending);
  // 技能候选的直提态：无清单 = 「将提交：发动【技能名】」；有清单 = 既有预发动入口。
  else if (kind === "skill") renderDirectSkill(pending, actions);
  // `SELECT_OPTION` 的非座位形态：一选项一个按钮的专用小选项组（不是候选列表）。
  else if (kind === "options") renderOptionButtons(pending);
  // 单选项可选确认（B1）：唯一选项自动选中，不画选项按钮；出口 = 提交 / 右端放弃。
  else if (kind === "option-confirm") renderOptionConfirm(pending);
  // 洛神连续判定的亮牌确认（A1）：同一弹窗换牌 + 单选项确认。
  else if (kind === "judge-reveal") renderJudgmentReveal(pending);
  else if (kind === "distribution") {
    // 计数式分配（票 05）：强制、无取消——唯一出口是右端「提交」（随时可点）。
    $("btn-cancel").hidden = true;
    $("btn-cancel").disabled = true;
    renderDistribution(pending);
  }
  else if (kind === "multi") {
    // 多选选项（jie-feng-batch2 票 01a）：勾选面；强制、无取消——唯一出口是右端「提交」。
    $("btn-cancel").hidden = true;
    $("btn-cancel").disabled = true;
    renderMultiSelect(pending);
  }
  else if (kind === "arrange") {
    // 排列（W6-03）：双行拖拽面；强制、无取消——唯一出口是「确认」。
    $("btn-cancel").hidden = true;
    $("btn-cancel").disabled = true;
    renderArrange(pending);
  }
  else {
    // fail-closed：没有专用面的询问不铺任何按钮，也不给右端动作（不发明合法性）。
    renderUnsupported(pending);
    setActionLabels(false, false);
    $("btn-submit").disabled = true;
    $("btn-cancel").disabled = true;
    resetRightActions();
    resetCountdown();
    syncDialog();
    enforceActionFreeze();
    return;
  }

  // 提交 / 取消两个按钮的**文案**跟着模式走（预发动 = 确认发动 / 取消预发动；被动入口 = 放弃；
  // 排列 = 确认）。
  setActionLabels(state.preactivation !== null, isPassivePreativation(pending), kind === "arrange");
  // 提交按钮的启用与否**只算一次**（每个分支只管"铺界面"）：分散在各分支里写过一次
  // 就会漏掉一条路径（`SELECT_CARDS` 的选择面就因此永远灰着）。
  refreshSubmit(pending);
  renderRightActions(pending, view);
  renderCountdown(view);
  // 票 07：窗口式询问的模板层（`prompts.json` 的 `window:<cause>`）**只填空**——渲染器
  // 已经写了步骤提示就以渲染器为准；缺键时零动作（回退到服务端 prompt / 规则话术）。
  if (typeof promptApplyWindowAsk === "function") promptApplyWindowAsk(pending);
  // U2-06：询问弹窗的生命周期在**每次渲染末尾**按当前步骤的表面同步一次（开 / 关 /
  // 同一问只换正文）。它必须是最后一步：上面的渲染器刚把内容写进 `#t-options`。
  syncDialog();
  // 请求在飞期间四键保持禁用（这一条盖住任何在飞期间发生的重绘）。
  enforceActionFreeze();
}

/** 底部两个按钮的文案：预发动 = 「确认发动 / 取消预发动」；手牌入口 = 「确认使用 / 取消选择」；
 *  被动入口 = 「放弃」；排列 = 「确认」（取消按钮在排列面里整个隐藏）。
 *
 * 票 08：预发动里「提交」有**两档含义**（spec §2 Q5）——中间步（`min != max`，等玩家说
 * "就选这些"）= 「提交」；最后一步 = 「确认发动 / 确认使用」。判据与可点态同源
 * （`preactivationConfirmable`）。 */
function setActionLabels(inPreativation, passiveEntry, arrange = false) {
  const submit = $("btn-submit");
  const cancel = $("btn-cancel");
  const cardEntry = Boolean(inPreativation && state.preactivation && state.preactivation.cardEntry);
  const stepConfirm = Boolean(inPreativation) && preactivationConfirmable();
  if (submit) {
    submit.textContent = arrange
      ? "确认"
      : (stepConfirm
        ? "提交"
        : (inPreativation ? (cardEntry ? "确认使用" : "确认发动") : "提交"));
  }
  if (cancel) {
    cancel.textContent = cardEntry
      ? "取消选择"
      : (inPreativation
        ? (passiveEntry ? "放弃" : "取消预发动")
        : (passiveEntry ? "放弃" : "清空选择"));
  }
}

/** 单选项可选确认（B1）：`SELECT_OPTION` 的候选里**恰有一个** `SelectOption`，且还有
 *  一条 `Pass`。这是"做 / 不做"的确认形状（洛神的「是否继续」、涯角的「是否弃牌」、
 *  界限的「是否弃置」），界面不再画那一个选项按钮：唯一选项自动选中，「提交」送它、
 *  「放弃」送 `Pass`。
 *
 *  判据只读 `legal_actions` 的形状：不认技能 id、不认选项值；有两个以上选项的询问仍走
 *  小选项按钮组，选择型（`option_labels` / ≥4）仍走自己的弹窗。选座位形态另走 `seat`。
 */
function isSingleOptionalOption(pending) {
  if (!pending || pending.kind !== "SELECT_OPTION") return false;
  if (pending.option_seats && Object.keys(pending.option_seats).length) return false;
  const actions = pending.legal_actions || [];
  const options = actions.filter(
    (action) => action.kind === "SelectOption" && !isRightAction(action),
  );
  return options.length === 1
    && actions.some((action) => action.kind === "Pass");
}

/** A1：洛神连续判定的**亮牌确认**（服务端派生 `judgment_reveal.cards`）。
 *
 *  `judgment_reveal.final !== true` ⇒ 这一问仍是循环里的"看本次已翻出的判定牌，提交继续 /
 *  放弃停止"；`cards` 是**有序累积**（第一张到当前这张），前一张不消失。
 *  `final === true` ⇒ 循环已结束、只用于关窗（不画弹窗）。判据只看服务端字段，不认技能名。
 */
function isJudgmentRevealOption(pending) {
  const cards = pending && pending.judgment_reveal
    ? pending.judgment_reveal.cards
    : null;
  return !!pending
    && pending.kind === "SELECT_OPTION"
    && !!pending.judgment_reveal
    && pending.judgment_reveal.final !== true
    && Array.isArray(cards) && cards.length > 0;
}

/** 这次询问该走哪条渲染路径。
 *
 * - `picker`：出牌阶段 / 响应窗口 —— 点牌 + 点目标；
 * - `discard`：弃牌阶段 —— 点手牌收进待弃置集合；
 * - `slots`：`SELECT_CARDS` 的选择面（点槽位）；
 * - `public-zone-pick`：跨座位公开区（装备 / 判定，任何座位）的牌桌直选（qunying 票 03a；
 *   点一张即提交，不铺槽位块）；
 * - `arrange`：`ARRANGE` 的双行拖拽面（W6-03；规格由投影下发）；
 * - `preactivation` / `preactivation-entry`：清单驱动的本地态 / 被动入口；
 * - `seat` / `options`：`SELECT_OPTION` 的选座位形态 / 小选项按钮组；
 * - `seat-multi`：`SELECT_OPTIONS` ∧ `option_seats` 非空的**座位多选面**（W1：牌桌上点多个
 *   座位、一次提交；本地集合住 `state.selectedTargets`，与手选多目标同一份本地态）；
 * - `option-confirm`：单选项可选确认（B1；只画「提交 / 放弃」）；
 * - `judge-reveal`：洛神连续判定的亮牌确认（A1；弹窗 + 单选项确认）；
 * - `skill`：技能候选的直提态（无清单，如 B 形"是否发动"）；
 * - `direct`：唯一且无需选目标的候选 —— 不铺按钮，只说"将提交：…"；
 * - `unsupported`：没有专用面 —— fail-closed（不退回候选列表，不发明合法性）。
 *
 * **`list` 逃生梯已删除**（U2-03 / spec D5）：界面不再把 `legal_actions` 逐条铺成按钮。
 */
function renderKind(pending, actions) {
  // 选择面**永远**要渲染：它的交互在 `slots` 上（点槽位），不在候选条数上。
  // 引擎为 `SELECT_CARDS` 只生成**一条**候选（`SelectCards` + 全部 picks 的组合是前端拼的），
  // 所以"只有一条候选"绝不能理解成"没什么可选的、直接提交"。
  if (isOwnHandSinglePick(pending)) return "own-hand-pick";
  if (isOwnZonePick(pending)) return "own-zone-pick";
  // 跨座位公开区直选（qunying 票 03a）：与 own-zone-pick 并联，排在 `SELECT_CARDS → slots`
  // 之前——命中时牌桌的槽位就是选择面，不铺左下角的槽位块。
  if (isPublicZonePick(pending)) return "public-zone-pick";
  // 空选择面 = 引擎仍要发的那条"只能放弃"询问（如【铁骑】没有同花色牌）：不铺空面板，
  // 只走唯一候选（Pass）的直提态；没有可选动作则 fail-closed。
  // 票 01：【攻心】的"观看"在没有红桃时也是空选择面——表面仍是亮牌弹窗，要画整副手牌
  // （正文在 `renderSlots` → `renderReveal`），不能退化成"将提交：放弃"的空弹窗。
  if (pending.kind === "SELECT_CARDS" && !(pending.slots || []).length) {
    if (stepDialogKind(pending) === DIALOG_KINDS.reveal) return "slots";
    // 票 93：凑不出四色的**空选择面**仍要画上行的整副手牌（牌面在 `revealed` 里），
    // 出口只有「放弃」——不能退化成"将提交：放弃"的空弹窗。
    if (stepDialogKind(pending) === DIALOG_KINDS.watchTwoRows) return "slots";
    return directAction(pending) ? "direct" : "unsupported";
  }
  if (pending.kind === "SELECT_CARDS") return "slots";
  // 弃牌阶段：不铺候选按钮，点手牌收进待弃置集合（`buildAction` 按 picks 找候选）。
  if (pending.kind === "DISCARD") return "discard";
  // 排列（W6-03）：**唯一**的渲染路径 —— 双行拖拽面；不在候选上铺 720 个按钮。
  // 规格缺失（409 裸 Query / 无技能定义）时也只走这条路径，由 `renderArrange` 画
  // "排列不可用"（fail-closed），**不**退回候选列表猜一个顺序。
  if (pending.kind === "ARRANGE") return "arrange";
  // 票 05：计数式分配（【业炎】）——窗内逐座位计数，不铺候选、不点牌桌。
  if (pending.kind === "DISTRIBUTE") return "distribution";
  // 座位多选面（W1）：`SELECT_OPTIONS` ∧ `option_seats` 非空 ⇒ 牌桌上点座位多选、一次提交。
  // **必须排在下面的 `multi` 之前**：这一面绝不能落到弹窗勾选面（fail-closed 优先级，
  // 判据与 `modal.js:stepDialogKind` 共用 `isSeatMultiStep`）。
  if (isSeatMultiStep(pending)) return "seat-multi";
  // 多选选项（jie-feng-batch2 票 01a）：专用勾选面（弹窗），不走候选列表。
  if (pending.kind === "SELECT_OPTIONS") return "multi";
  // 预发动（W4-1）：清单驱动，不铺候选列表、不走手选。
  if (state.preactivation) return "preactivation";
  // 同一时机的激活面（票 02）：本轮 N ≥ 2 条技能候选 ⇒ 一张面选一条发动（末条
  // 「都不发动」）。判据只看候选条数（`isActivationFace`），**排在被动入口之前**——
  // 代表候选（`pending.skill_id`）可能正好是已翻预发动的那条，但这一问的答案不是它。
  // 单候选面（N = 1）掉到下面既有的两条支路（直提态 / 预发动入口），一字不变。
  if (isActivationFace(pending)) return "activation-face";
  // 被动入口（W4-2）：已翻预发动的技能在时机上只发一次询问并随询问下发清单。界面给它
  // 一个**入口**（技能按钮）与一条"放弃"（= `Pass`），不把骨架候选画成"发动技能 XXX"。
  if (isPassivePreativation(pending)) return "preactivation-entry";
  // `SELECT_OPTION` 的"选座位"形态（【遗计】"交给谁"）：**取消选项按钮**，只点场上武将。
  if (pending.kind === "SELECT_OPTION" && seatChoices(pending).length > 0) return "seat";
  // 洛神连续判定的亮牌确认（A1）：弹窗显示本张判定牌，同时仍是单选项确认。
  if (isJudgmentRevealOption(pending)) return "judge-reveal";
  // **选项各自绑着一张牌**（`pending.option_cards`，【维清】② 的「取哪一条记录」）
  // ⇒ 即使只有一条记录也走 `options`（`renderOptionButtons` 画可点卡面：点哪张 = 提交
  // 那一项）。必须排在「单选项确认」**之前**：那一档只设选中态、不画牌，弹窗正文会是
  // 空的（用户报障：维清只有 1 张牌时弹窗内没有牌显示）。判据只读载荷形状；`options.js`
  // 排在后面加载，合成探针可能只载本文件 ⇒ 缺函数时不认这一档（fail-closed）。
  if (typeof optionCardChoices === "function" && optionCardChoices(pending)) return "options";
  // 单选项可选确认（B1）：唯一 `SelectOption` + 一条 `Pass` = 「提交 / 放弃」两出口，
  // 不再画那一个选项按钮。判据只看候选形状（选项条数 + Pass），不认技能 id；
  // 涯角 / 界限等既有单选项可选技能自动套同一形态。选择型（`option_labels` / ≥4）
  // 仍走自己的弹窗，不抢。
  if (isSingleOptionalOption(pending) && !isChoiceStep(pending)) return "option-confirm";
  // 其余 `SELECT_OPTION`（花色 / 二选一）：专用的小选项按钮组。
  if (pending.kind === "SELECT_OPTION" && actions.some((action) => action.kind === "SelectOption")) {
    return "options";
  }
  // 技能候选（点了底部技能按钮 / B 形"是否发动"）：无清单 = 直提态；有清单 = 既有入口。
  // 判据只看候选自己的 `skill_id` 与清单，不读技能名、不做第二条合法性。
  const skillAction = selectedSkillAction(pending, actions);
  if (skillAction) {
    return preactivationManifest(pending, skillAction.skill_id)
      ? "preactivation-entry"
      : "skill";
  }
  // 唯一且不需要选目标（放弃 / 结束阶段 / 唯一的无目标响应牌）：直接说"将提交：…"。
  // 判据用 `needsPicker`，**不能**只看"只有一条候选"——一条 `UseCard{杀, targets=(4,)}`
  // 也是唯一候选，但它必须让玩家先看见"打的是谁"。
  if (directAction(pending)) return "direct";
  // 手选询问（出牌阶段 / 响应窗口）**一律**走 picker：点牌 + 点目标。
  if (isHandPick(pending)) return "picker";
  return "unsupported";
}

/** 这一次询问里"要直提的那条技能候选"：显式选中优先；B 形"是否发动"询问里那条裸
 *  `ActivateSkill` 本身就是这一步的答案（技能按钮只说明、不接 click，见 U1-06）。
 *  `null` = 这一问没有技能直提态。 */
function selectedSkillAction(pending, actions) {
  const selected = state.selectedOption === null ? null : actions[state.selectedOption];
  if (selected && selected.kind === "ActivateSkill") return selected;
  if (pending && pending.kind === "SKILL_ACTIVATION") {
    const skills = actions.filter((action) => action.kind === "ActivateSkill");
    if (skills.length === 1) return skills[0];
  }
  return null;
}

/** 技能直提态（无预发动清单）：不铺任何按钮，只把"这一步将提交什么"写清楚。
 *
 * 内部仍把 `state.selectedOption` 指到那条 `ActivateSkill`（底部技能按钮设的是同一个
 * 值）：提交按钮据此启用，`buildAction()` 原样返回候选里的那一条（不拼 Action）。
 */
function renderDirectSkill(pending, actions) {
  const action = selectedSkillAction(pending, actions);
  if (!action) {
    renderUnsupported(pending);
    return;
  }
  const index = actions.indexOf(action);
  if (index >= 0 && state.selectedOption === null) state.selectedOption = index;
  setAskChoice(`将提交：${skillActionLabel(action)}`);
}

/** 没有专用面的询问：fail-closed。一句明话，不铺任何可点控件（含右端动作）。 */
function renderUnsupported() {
  setAskChoice("这一步没有可用的界面");
}

/** ``SELECT_OPTION`` 里形如 ``seat:N`` 的选项（服务端已解析成 ``option_seats``）。 */
function seatChoices(pending) {
  return Object.keys((pending && pending.option_seats) || {});
}

/** 座位 → 本次询问里那条 ``seat:N`` 选项串；不在池里 = ``null``。
 *
 *  池 = 服务端派生的 ``option_seats``；两类座位面（单选 ``SELECT_OPTION`` 与多选
 *  ``SELECT_OPTIONS``，W1）共用这一处映射——界面不自己解析选项串（解析在服务端）。
 */
function optionSeatChoice(pending, seat) {
  const seats = (pending && pending.option_seats) || {};
  return Object.keys(seats).find((choice) => Number(seats[choice]) === Number(seat)) || null;
}

/** 这一步能不能**取消**（票 01 的技能流水线）：候选里真有一条 `Pass` 吗。
 *
 * 与「清空选择」的区别：清空只动界面本地状态；取消要**送出一条合法候选**，服务端据此
 * 中止这一步（选中的牌不会被搬走、技能使用次数不消耗）。故只有候选里真有 `Pass` 时，
 * 取消按钮才接到提交上——其余情形仍是原来的"清空选择"，既有询问一字不改。
 *
 * **弹窗表面一律走"清空"（返回 null），即便候选里有 `Pass`**：右端「放弃」才是那条 Pass
 * 的出口（U2-03：放弃只在 Pass 合法时出现、一击即提交）。bug-batch-2026q5 票 05
 * （`966b6a5`）把"选择型弹窗的候选里真有 Pass ⇒ 右端放弃可见"这条接进了
 * `modal.js:dialogDisablesPass`，判据是**给右端用的**；左端「清空选择」仍是本文件的本地
 * 清空语义（spec D3 / 票 08 / 09 / 11 / 93），不能因为同一份候选里多了一条 Pass 就变成
 * 第二个提交点——那会让"取消了这一步"变成"偷偷替玩家把 Pass 交出去"。
 */
function cancelAction(pending) {
  if (!pending) return null;
  if (pending.kind !== "SELECT_CARDS" && pending.kind !== "SELECT_OPTION") return null;
  // 弹窗表面（选择型 / 未知区域 / 亮牌 / 排列 / 分配 / 武将牌上选牌 / 两行观看…）：取消键
  // = 清空本地选择，**不**替玩家送 Pass。`stepDialogKind` 是"这一步的表面是不是弹窗"的
  // 唯一判据源（含票 93 的两行观看面），故这里只问它一次，不再按种类逐个列。
  const kind = stepDialogKind(pending);
  if (kind !== null) return null;
  return (pending.legal_actions || []).find((action) => action.kind === "Pass") || null;
}

/** 取消：候选里真有 `Pass` 就送出去（服务端据此中止这一步），否则只清本地选择。 */
async function cancelOrClear() {
  if (state.playback || state.submitBusy) return;
  const pending = state.view ? state.view.pending : null;
  // 预发动（W4-1 / W4-2 / 票 08）：**「取消」= 回第一步**（spec §2 Q5）——已经动过的清单
  // 先整体复位（清答案 / 光标 / 转化模式 / 焦点 / 已选牌与选项 / 预览态）并重铺提示区，
  // 仍在预发动里。**已在第一步**的取消才是退出：主动入口退出本地态（**一个 action 都
  // 不提交**，回到同一个出牌阶段询问）、被动入口是「放弃」——**送出那条 `Pass`**，时机
  // 随之消费、不重问（`GLOSSARY.md`「放弃」）；没进入本地态时同样可以直接放弃。
  if (state.preactivation || isPassivePreativation(pending)) {
    const passive = isPassivePreativation(pending);
    if (state.preactivation && !preactivationAtFirstStep(state.preactivation)) {
      resetPreativationProgress(state.preactivation);
      return;
    }
    if (passive) {
      const pass = (pending.legal_actions || []).find((action) => action.kind === "Pass");
      if (pass) {
        // 「放弃」一击即弃：不重绘；失败时把点击前的选择快照还回去（U2-03）。
        const before = selectionSnapshot();
        state.selectedOption = (pending.legal_actions || []).indexOf(pass);
        state.preactivation = null;
        state.focusCardId = null;
        state.selectedTargets = [];
        state.picks = [];
        state.lastRejectReason = "";
        await submitAction(before);
        clearOptionSelected();
        return;
      }
    }
    state.preactivation = null;
    state.lastRejectReason = "";
    renderTable();
    renderPending(state.view);
    return;
  }
  const pass = cancelAction(pending);
  if (!pass) {
    clearSelection();
    return;
  }
  const before = selectionSnapshot();
  state.selectedOption = (pending.legal_actions || []).indexOf(pass);
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [];
  state.preactivation = null;
  state.lastRejectReason = "";
  await submitAction(before);
  // 取消 / 放弃送出的那条 Pass 结束后，本地的选中态一律摘掉（qunying 票 04 [G3]）。
  clearOptionSelected();
}

/** **「进行中」反馈**（qunying 票 04 [G1]）：直提态（只有一条合法候选 / 单选项确认 /
 *  唯一候选）点「提交」= 当场发请求，中间没有"选中"这一步可看。判据不是"点了按钮"，而是
 *  **请求真的在飞**（`state.submitBusy`）：`submitAction` 在第一个 `await` 之前就把它置真并
 *  冻结四键，故调用方拿到控制权之后的同步一刻读它即可。
 *
 *  反馈落在询问容器 `#t-options` 的 `is-submitting` 上（`style.css` 给一行「提交中…」），
 *  与选项选中态同一个容器、同一种姿态；重绘（`resetAskSurface`）与请求结束都会摘掉。 */
function markSubmitInFlight() {
  const box = $("t-options");
  if (box) box.classList.add("is-submitting");
}

function clearSubmitInFlight() {
  const box = $("t-options");
  if (box) box.classList.remove("is-submitting");
}

/** 底部「提交」键：预发动里它有两档（票 08 / spec §2 Q5）——**中间步**确认这一步
 *  （`min != max` 的步不自动走），**最后一步**才是确认发动 / 确认使用（`submitAction`）。
 *  与 `cancelOrClear` 同姿态：两档都由 `preactivationConfirmable` 一处判。
 *
 *  qunying 票 04：请求真的发出去时给 [G1] 的"进行中"反馈；请求结束后摘掉旧的选中态
 *  （[G3] 的回滚——成功时界面已按新视图重铺，失败时这一行才是唯一清点）。
 */
async function submitLeftAction() {
  if (state.playback || state.submitBusy) return;
  if (preactivationConfirmable()) {
    advancePreativation();
    return;
  }
  const request = submitAction();
  if (state.submitBusy) markSubmitInFlight();
  await request;
  clearSubmitInFlight();
  clearOptionSelected();
}

/** 这条询问是不是"唯一一条候选、且不需要选目标"——是则返回那条候选，否则 `null`。
 *
 * 界面（:func:`renderKind` / :func:`refreshSubmit`）与提交（:func:`buildAction`）**必须**用
 * 同一个判据：各写一遍时，改一处漏一处就会出现"界面显示将提交：…、而 buildAction 返回 null"
 * 这种失配（本刀在 `SELECT_CARDS` 与技能按钮上各踩过一次）。
 */
function directAction(pending) {
  const actions = (pending && pending.legal_actions) || [];
  if (actions.length !== 1) return null;
  return needsPicker(pending) ? null : actions[0];
}

/** 这条询问是否必须让玩家手选（点牌 / 点目标）。 */
function needsPicker(pending) {
  if (!isHandPick(pending)) return false;
  const lone = (pending.legal_actions || [])[0];
  if (lone && lone.card) {
    const entry = cardEntry(pending, lone.card.card_id);
    if (entry && entry.max_targets > 0) return true;   // 有目标要选 ⇒ 必须手选
  }
  return false;
}

/** 手选路径：点牌设焦点、点座位选目标（提交按钮由 :func:`refreshSubmit` 统一算）。
 *
 * 另外把**不是"用某张牌"的候选**（`Pass` / `EndPhase`）也渲染成按钮：响应窗口里
 * "放弃"是一个**真候选**，只把它藏在提交按钮后面，玩家会以为"必须出牌"——
 * 报障原文：「响应南蛮入侵时强制出杀，没有放弃选项」。引擎侧 `_respond` 恒追加 `Pass`
 * （`effects/actions.py`），所以这不是缺候选，是缺入口。
 */
function renderPicker(pending) {
  const hint = $("t-target-hint");
  if (hint) hint.textContent = pickerTargetHint(pending);
  $("btn-cancel").disabled = state.focusCardId === null;
  renderPickerAlternatives(pending);
  // 焦点牌若有独立的重铸候选，控件区并列给一个「重铸」入口（M5-08b / D6）。
  renderReforgeEntry(pending);
}

/** 弃牌询问里"不计入上限、自动留下"的那几张牌的名字（spec §5-5 的提示行点名；最多列 3 个）。
 *
 * 池 = `pending.pickable`（票 02；键缺席 ⇒ 没有这份保证 ⇒ 不点名）；名单取自己手牌里
 * **不在池里**的那些——服务端只转发候选生成期那份池，界面不重算 `counts_toward_hand`。
 */
function discardAutoKeptNames(pending) {
  const pool = discardPickable(pending);
  if (pool === null) return [];
  const hand = (state.view && state.view.snapshot && state.view.snapshot.self_hand) || [];
  return hand
    .filter((card) => !pool.has(String(card.card_id)))
    .map((card) => cardName(card));
}

/** 提示行里点名自动留下的那几张：`另有 2 张不计入上限、自动留下（无中生有、无懈可击）。`
 *  （最多列 3 个名字，多出来的收成「……」；与原型同一句）。 */
function discardAutoKeptNote(pending) {
  const names = discardAutoKeptNames(pending);
  if (!names.length) return "";
  const more = names.length > 3 ? "……" : "";
  return `另有 ${names.length} 张不计入上限、自动留下（${names.slice(0, 3).join("、")}${more}）。`;
}

/** 弃牌阶段：不铺候选按钮（引擎按 C(n,k) 枚举组合，会铺出几十个「弃牌（N张）」），
 * 只提示"还要弃几张"，实际交互是 `renderTable` 里手牌的点选（`toggleDiscardPick`）。
 * 提交态由 :func:`refreshSubmit` 统一算——`buildAction` 读唯一派生 `discardPlan`。
 *
 * hand-stack 票 03：提示区左侧的选项位 `#t-options` 加一个保留模式开关（不是右端按钮堆，
 * spec §2 Q9-3）。出现条件 = `pending.pickable` 在场且 `0 < 留 < 弃`（Q9-1）；文案自带
 * 张数、**按钮永不灰**（Q8：反选按钮的补集必须选满才亮，那是可发现性问题）。进入后整键
 * 反白（`.is-on`，样式在 `style.css`）；两种模式共用同一套"已选 = 绿框 + √"（Q9-2）。
 */
function renderDiscard(pending) {
  const hint = $("t-target-hint");
  const keepers = discardKeepCap(pending);
  const keep = discardKeepActive(pending);
  const count = Math.max(0, Number(pending.count || 0));
  // 池外那几张在两种模式下都自动留下：提示行点名（spec §5-5；最多 3 个名字）。
  const autoNote = discardAutoKeptNote(pending);
  if (hint) {
    hint.textContent = keep
      ? `点手牌选要保留的牌：共 ${keepers} 张（已选 ${state.picks.length} 张），其余 ${count} 张提交时弃置。${autoNote}`
      : `点手牌选要弃置的牌：共 ${count} 张（已选 ${state.picks.length} 张）。${autoNote}`;
  }
  const box = $("t-options");
  if (box && keepers !== null) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `opt proto-keep${keep ? " is-on" : ""}`;
    button.textContent = keep
      ? `改为选要弃置的牌（${count} 张）`
      : `改为选要保留的牌（${keepers} 张）`;
    button.title = keep
      ? "回到默认：点手牌 = 选要弃置的牌"
      : `改为点手牌 = 选要保留的牌；其余 ${count} 张提交时弃置`;
    button.addEventListener("click", () => {
      // 只读态（D8：回放 / 当前步骤的表面是弹窗）里不切模式——与点牌 / 点座共用
      // `selectionEnabled` 这一条判据，不在这里另写一份。
      if (!selectionEnabled()) return;
      state.keepMode = !state.keepMode;
      // 切换模式即清空：4 张"留下"不能原地变成 4 张"弃置"（spec §3.2）。
      state.picks = [];
      state.lastRejectReason = "";
      renderTable();
      renderPending(state.view);
    });
    box.appendChild(button);
  }
  $("btn-cancel").disabled = state.picks.length === 0;
}

/** 被动入口（W4-2）：时机询问已带清单，界面只给**进入预发动**的入口与「放弃」。

 * 入口 = 提示条浮动选项行的「进入预发动」（主动技按钮也仍可点；被动 / 锁定技按钮
 * 按 U1-06 只做说明、不接 click）；这里**不**把骨架候选画成"发动技能 XXX"选项
 * （验收：界面上不再出现这种选项），只留一条真候选 `Pass`。
 */
function renderPreativationEntry(pending) {
  const skill = preactivatedSkill(pending);
  const manifest = skill ? preactivationManifest(pending, skill.skill_id) : null;
  // 2026-12-04 用户验收：这一段原来是**操作说明**（点哪里 / 悬停 / 放弃），
  // 用户裁定"如果是操作说明就直接去除"——入口按钮、右端「放弃」本身就是出口，
  // 不再用一行小字复述。`#t-target-hint` 留空（其它询问面仍各自写自己的提示）。
  // 「是否发动」的浮动选项行：进入清单是唯一选项；`Pass` 是右端动作（U1-03），
  // `取消` 的文案在这里就是「放弃」（`setActionLabels` 的被动入口分支）。
  if (skill && manifest) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "opt";
    button.textContent = `进入预发动【${skill.name}】`;
    button.addEventListener("click", () => enterPreativation(skill, manifest));
    $("t-options").appendChild(button);
  }
  $("btn-cancel").disabled = false;
  $("btn-submit").disabled = true;
}

/** 同一时机的**激活面**（票 02）：一张面选一条发动。
 *
 * 每一行 = 一条 `ActivateSkill` 候选（**不是**右端动作），文案 = 技能名 + 描述
 * （`view.skills[*]` 的展示事实；前端不抄中文名、不编描述）。末条「都不发动」只在
 * `legal_actions` 里**真有 `Pass`** 时铺——判据是候选，**不认技能 id**。
 *
 * 选中一条之后按**这条候选自己的**清单分流（`preactivationManifest` 读
 * `activation_preactivations`）：有清单 ⇒ 进入它的预发动（清单 = 这次发动的成本 / 目标，
 * 在牌桌表面逐步选）；无清单 ⇒ 这条裸 `ActivateSkill` 本身就是答案，**一击即提交**
 * （与选择型弹窗的"点一个选项即提交"同一交互；服务端随后按技能自己的流程继续问）。
 *
 * 两个出口都在面内（行点击 / 末条「都不发动」），故右端的「提交 / 放弃」在这张面上
 * 不承担出口（`refreshSubmit` 把提交键留灰；这张面走 `choice` 外壳，右端放弃按既有
 * `dialogDisablesPass` 的口径不铺——「都不发动」不是右端那个通用「放弃」）。
 */
function renderActivationFace(pending, actions) {
  const skills = (state.view && state.view.skills) || [];
  const hint = $("t-target-hint");
  // 同上（2026-12-04）：行本身与末条「都不发动」已经是完整出口，不再加操作说明。
  actions
    .filter((action) => action.kind === "ActivateSkill")
    .forEach((action) => {
      const skill = skills.find((item) => item && item.skill_id === action.skill_id) || null;
      // zhujun 票 05：候选的技能 id 不一定是**武将面上的技能**——标记自身效果（`*_mark`）
      // 与合成段（破军归还的 `*_return`）不在 `view.skills` 里（那边刻意不列标记载体），
      // 故服务端在同一份载荷里另发 `activation_names`（与详情页 / 舞台题名同一份展示名）。
      const named = (pending.activation_names || {})[action.skill_id] || null;
      const name = (named && named.name) || (skill && skill.name)
        || skillActionName(action) || action.skill_id;
      const manifest = preactivationManifest(pending, action.skill_id);
      const row = document.createElement("button");
      row.type = "button";
      row.className = "hero-card-row";
      row.setAttribute("data-skill-id", String(action.skill_id));
      const label = document.createElement("span");
      label.className = "hero-card-row-name";
      label.textContent = name;
      row.appendChild(label);
      // 描述由服务端下发，且**已裁掉**「本仓实现 / 本仓裁定…」注记（与详情页同一口径）——
      // 界面不裁剪（`skill_catalog.py`：前端零正则）；缺省时只画技能名。
      const description = (named && named.description) || (skill && skill.description);
      if (description) {
        const body = document.createElement("div");
        body.className = "hero-card-desc";
        body.textContent = description;
        row.appendChild(body);
      }
      row.addEventListener("click", async () => {
        if (state.playback || state.submitBusy) return;
        if (manifest) {
          enterPreativation(
            skill || { skill_id: action.skill_id, name, preactivated: false },
            manifest,
          );
          return;
        }
        await submitDialogChoice(pending, actions.indexOf(action), row);
      });
      $("t-options").appendChild(row);
    });
  // 末条「都不发动」：候选里真有 `Pass` 才铺（「可以都不发动」由引擎的 `optional` 聚合
  // 决定，界面只读候选集合）。它与其它「放弃」是同一个动作：送出那条 `Pass`。
  if (actions.some((action) => action.kind === RIGHT_ACTION_KINDS.pass)) {
    const giveUp = document.createElement("button");
    giveUp.type = "button";
    giveUp.className = "opt";
    giveUp.textContent = "都不发动";
    giveUp.addEventListener("click", async () => {
      if (state.playback || state.submitBusy) return;
      await submitRightAction(RIGHT_ACTION_KINDS.pass);
    });
    $("t-options").appendChild(giveUp);
  }
  // 面里的行就是出口：底部两键不承担这一步（提交键由 `refreshSubmit` 统一留灰）。
  $("btn-cancel").disabled = true;
}

/** `SELECT_OPTION` 的"选座位"形态（【遗计】"交给谁" / 【离间】选使用者与目标）：只点场上武将。 */
function renderSeatPick(pending) {
  const hint = $("t-target-hint");
  if (hint) {
    hint.textContent = cancelAction(pending)
      ? "点场上武将选择；可点「取消」放弃这一步。"
      : "点场上武将，选择把这张牌交给谁。";
  }
  $("btn-cancel").disabled = state.selectedOption === null && !cancelAction(pending);
}

/* --------------------------------------------------- 座位多选面（W1） */

/** 本步**置灰**的座位选项集合（服务端 `disabled`，与 `multiSelect` 勾选面同一语义：列出来但点不动）。 */
function seatMultiDisabledSet(pending) {
  return new Set(Array.isArray(pending && pending.disabled) ? pending.disabled : []);
}

/** 这一面的可选**下限**（读载荷；缺省 0 = 允许一个都不选，超时兜底 = 空集）。 */
function seatMultiFloor(pending) {
  const raw = pending ? Number(pending.min_selected || 0) : 0;
  return Number.isFinite(raw) ? Math.max(0, raw) : 0;
}

/** 这一面的可选**上限**（读载荷；`max_selected` 空 = 只受选项数约束）。 */
function seatMultiCap(pending) {
  const options = pending && Array.isArray(pending.options) ? pending.options : [];
  const raw = pending ? pending.max_selected : null;
  if (raw === null || raw === undefined) return options.length;
  const cap = Number(raw);
  return Number.isFinite(cap) ? Math.max(0, Math.min(cap, options.length)) : options.length;
}

/** 已选的座位（升序无关；住 `state.selectedTargets`，与手选多目标同一份本地态）。
 *
 * 为什么要借这份本地态：`state.selectedTargets` 不参与任何"重绘 / 轮询"的复位
 * （`applyIdlePoll` 只同步时钟，`commitView` 换询问时才 `resetSelection`）⇒ 选到一半
 * 的座位跨 2 秒轮询不丢。池外的残留（上一面留下的座位号）在这里滤掉，不进提交。
 */
function seatMultiChosenSeats(pending) {
  const seats = (pending && pending.option_seats) || {};
  const pool = new Set(Object.values(seats).map((seat) => Number(seat)));
  return state.selectedTargets.filter((seat) => pool.has(Number(seat)));
}

/** 本地选中集合 → 要上行的选项串，按 `pending.options` **原序**（与引擎枚举候选同序）。
 *
 * 点击顺序**不**上行：`SelectOptions` 的答案是一个集合。**枚举档**下引擎按 `options` 序的
 * 位掩码枚举候选（`effects/actions.py:_select_options`），原样发点击序会拼出降序、逐字段
 * 自检落空（与两行观看面的 `picks` 升序同一条纪律，`answer.js:buildAction`）。**不枚举档**
 * （`pending.structural`，yijiang-2014-round2 票 21）下候选里只有一条骨架、集合由界面拼出，
 * 这里仍是**唯一**的定序处——用户 2026-11-09 的裁定：默认按常规结算顺序，不保留点击序。
 *
 * **例外 = `pending.ordered`**（bug-batch 票 13，推翻上面那条 11-09 旧裁定的那一档）：
 * 服务端说"答案的次序即语义"（【天涛】/【除疠】按点击序弃牌 / 失体力）⇒ 按
 * `state.selectedTargets` 的**点击序**输出。只在服务端下发 `ordered: true` 时走这一支，
 * 其余面（含全部枚举档）逐字不变。
 */
function seatMultiChoices(pending) {
  const chosen = seatMultiChosenSeats(pending);
  const options = pending && Array.isArray(pending.options) ? pending.options : [];
  if (pending && pending.ordered === true) {
    // 点击序 → 选项串；池外残留已由 `seatMultiChosenSeats` 滤掉。
    const optionOfSeat = new Map();
    for (const option of options) {
      const seat = Number((pending.option_seats || {})[option]);
      if (Number.isFinite(seat)) optionOfSeat.set(seat, option);
    }
    return chosen
      .map((seat) => optionOfSeat.get(Number(seat)))
      .filter((option) => option !== undefined);
  }
  return options.filter((option) => {
    const seat = Number((pending.option_seats || {})[option]);
    return Number.isFinite(seat) && chosen.includes(seat);
  });
}

/** 座位多选面的提示（区间 + 已选计数；文案不认技能名）。 */
function seatMultiHint(pending) {
  const least = seatMultiFloor(pending);
  const most = seatMultiCap(pending);
  const picked = seatMultiChosenSeats(pending).length;
  const howMany = least === most ? `${least} 名` : `${least}~${most} 名`;
  return `点场上武将可多选（再点一次取消）：请选 ${howMany}角色（已选 ${picked} 名），`
    + "选好后点右端「提交」。";
}

/** 座位多选面（W1）：牌桌上点多个场上武将、一次提交（不是"选一个 → 提交 → 再问一次"）。
 *
 * 没有面内按钮：座位就是控件（高亮 / 点击在 `table.js:seatInteraction` + 本文件的
 * `seatMultiChosenSeats`）。左端「清空选择」只清本地面（`cancelOrClear` 的既有语义）；
 * 「至多」这类可放弃的步，放弃是**右端**那条候选里的 `Pass`（`renderRightActions` 既有口径）。
 */
function renderSeatMultiPick(pending) {
  const hint = $("t-target-hint");
  if (hint) hint.textContent = seatMultiHint(pending);
  $("btn-cancel").disabled = seatMultiChosenSeats(pending).length === 0;
}

/** **跨座位公开区**的牌桌直选（qunying 票 03a）：点场上任意一张亮起的装备 / 判定牌即提交。
 *
 * 与 own-zone 的两档一样，不铺左下角槽位块；牌面由 `seat-view.js` 在**各自座位**的槽位上
 * 就地渲染（`miniSlotNode` 的 `interactive` 读同一个判据）。这里只负责"这一步怎么点"的
 * 文案与按钮态：单张面（`total=(1,1)`）一击即提交，故提交键恒灰；候选里的 `Pass`（若有）
 * 留在右端。
 */
function renderPublicZonePick(pending) {
  const index = (pending.legal_actions || []).findIndex(
    (action) => action.kind === "SelectCards");
  if (index >= 0) state.selectedOption = index;
  const requirement = (pending.context && pending.context.requirement) || "选择一张牌";
  const hint = $("t-target-hint");
  const cap = selectionCap(pending);
  if (hint) {
    hint.textContent = cap <= 1
      ? `${requirement}：点一张场上亮起的装备 / 判定牌即提交。`
      : `${requirement}：点场上亮起的装备 / 判定牌（已选 ${state.picks.length} 张，`
        + `至多 ${cap} 张），选好后点右下角「提交」。`;
  }
  $("btn-submit").disabled = true;
  $("btn-cancel").disabled = !cancelAction(pending);
}

/** 公开区直选面上点一张牌 = **恰一条** `SelectCards`（面内位置）。
 *
 * 送出的仍是 `legal_actions` 里的那条骨架（`buildAction` 补 `picks`），不手拼 Action；
 * 与 own-hand-pick 的"一击即提交"同一姿态。合法槽位 / 上限由引擎的候选裁决（界面只把
 * 点中的槽位序号填进去）；点空了（`slotIndex < 0`）不发请求。
 */
async function submitPublicZonePick(pending, slotIndex) {
  if (state.playback || state.submitBusy) return;
  if (!selectionEnabled() || !isPublicZonePick(pending)) return;
  if (!Number.isInteger(slotIndex) || slotIndex < 0) return;
  const actions = pending.legal_actions || [];
  const at = actions.findIndex((action) => action.kind === "SelectCards");
  if (at < 0) return;
  // **多选档**（`spec.total` 上限 > 1，谋张辽【登锋】的"至多两张"是首个载体）：
  // 点牌只切换选中态，「提交」是唯一出口——与"自己的区域多选"（`toggleSlotPick`）同一姿态。
  // 单选档（既有全部载体，如【谦逊】/【麒麟弓】）保持"点一张即提交"逐字节不变。
  if (selectionCap(pending) > 1) {
    toggleSlotPick(pending, slotIndex);
    renderTable();
    renderPending(state.view);
    return;
  }
  const before = selectionSnapshot();
  state.selectedOption = at;
  state.focusCardId = null;
  state.selectedTargets = [];
  state.picks = [slotIndex];
  state.preactivation = null;
  state.lastRejectReason = "";
  if (!state.sessionId) {
    renderPending(state.view);
    return;
  }
  await submitAction(before);
}

/** 响应窗口里"非使用牌"候选的按钮文案（W5-02b）：借刀的 `Pass` = b（**交出武器**）。
 *
 * 只看窗口成因这一条公开事实，不改 `actionLabel` 的通用语义（同一个 `Pass` 在别的窗口
 * 仍是"放弃"）。`LUANWU`（lin-batch2 票 03，贾诩移动版【乱武】）的 `Pass` = 选项 2
 * ——牌面「1.对距离最近的另一名角色使用一张【杀】；2.失去1点体力」⇒ 按钮写「失去1点体力」。
 * `TAOXIN`（sp1-xiahouba 票 01，夏侯霸 ☆【挑衅】）的 `Pass` = 选项 2——牌面「1.对你使用
 * 一张【杀】；2.令你弃置其一张牌」⇒ 从**被挑衅者**的视角写「令其弃置你的一张牌」。
 */
function alternativeLabel(pending, action) {
  // 技能外观组件（票 05 / Q2）：化身② 的「放弃」= "不重新进行"，文案由组件自己给。
  if (action.kind === "Pass" && pending) {
    const label = typeof appearancePassLabel === "function"
      ? appearancePassLabel(pending)
      : null;
    if (label) return label;
  }
  if (action.kind === "Pass" && pending && pending.cause === "BORROWED_SWORD") {
    return "交出武器";
  }
  if (action.kind === "Pass" && pending && pending.cause === "LUANWU") {
    return "失去1点体力";
  }
  if (action.kind === "Pass" && pending && pending.cause === "TAOXIN") {
    return "令其弃置你的一张牌";
  }
  // MOU_TAOXIN（mou-jiangwei 票 01，谋姜维【挑衅】①）：牌面「1.对你使用一张无距离限制的
  // 【杀】；2.交给你一张牌」⇒ 从被挑衅者的视角写「交给其一张牌」。
  if (action.kind === "Pass" && pending && pending.cause === "MOU_TAOXIN") {
    return "交给其一张牌";
  }
  return actionLabel(action);
}

function renderPickerAlternatives(pending) {
  const box = $("t-options");
  (pending.legal_actions || []).forEach((action, index) => {
    if (action.card || action.kind === "ActivateSkill" || action.kind === "SelectCards") return;
    // `Pass` / `EndPhase` 是右端动作（提交 / 取消 / 结束出牌 / 放弃），不再占浮动选项行。
    if (isRightAction(action)) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "opt";
    if (state.selectedOption === index) button.classList.add("sel");
    button.textContent = alternativeLabel(pending, action);
    button.addEventListener("click", () => {
      state.selectedOption = index;
      state.focusCardId = null;
      state.selectedTargets = [];
      state.lastRejectReason = "";
      renderTable();
      renderPending(state.view);
    });
    box.appendChild(button);
  });
}

/** 唯一且不需要选目标的候选：不铺按钮，直接说"将提交：…"（spec D9）。
 *  技能候选写中文技能名（`view.skills`），不再拼「发动技能 hero.xxx」的报文 id。 */
function renderDirect(only, pending) {
  const label = only && only.kind === "ActivateSkill"
    ? skillActionLabel(only)
    : (only ? alternativeLabel(pending, only) : "");
  setAskChoice(only ? `将提交：${label}` : "");
}

/** 「显式选中的候选」是否已可提交：`blocked` / `ready` 的唯一算法。
 *
 * 两档提交面（亮牌的可选步与未知区域的多选档）原来是逐行同形的三行：取
 * `state.selectedOption` 指向的候选 → `selectionError` 给阻塞原因 → `blocked === null` 且
 * `buildAction()` 造得出那条 Action 才算可提交。抽在这里，两支共用；文案各自保留。
 */
function selectionReady(pending) {
  const selected = state.selectedOption === null
    ? null
    : (pending.legal_actions || [])[state.selectedOption];
  const blocked = selected === null ? null : selectionError(selected, pending);
  return { blocked, ready: blocked === null && buildAction() !== null };
}

/** 提交按钮的唯一判据：**能造出一个候选里真有的 Action** 时才可点。
 *
 * 空选提交会被引擎拒（400），所以界面必须自己拦住——但**不能替引擎裁决**（`04` §4.1）：
 * `buildAction()` 只做"查找"，最后一道逐字段核对在 :func:`submitAction` 里。
 */
function refreshSubmit(pending) {
  if (state.playback) {
    // 严格顺序：这批事件播完之前不接任何提交。
    $("btn-submit").disabled = true;
    $("btn-cancel").disabled = true;
    setAskChoice("正在播放事件…");
    if (state.lastRejectReason) setAskChoice(state.lastRejectReason);
    return;
  }
  // 弹窗模板（票 08）：内容按钮**一击即提交**，右端没有"下一步"要按；这里只把
  // 这一步的读法说清楚。提交按钮保持灰（选择由点击内容完成，防两个提交点各算一次）。
  // 放在 `blocked` 判定**之前**：未知区域会把第一条 `SelectCards` 预选进
  // `state.selectedOption`，否则这里会显示旧的"还要选 1 张牌"而不是弹窗读法。
  //
  // **遗计式多选亮牌是例外**（U2-12）：牌面只切换选中态，右端「提交」是**唯一**提交点，
  // 故这一支按既有 `selectionError` / `buildAction` 算可点态（判据仍是"能造出候选里真有
  // 的那条 Action"），不把提交键恒置灰。
  const dialogKind = stepDialogKind(pending);
  // 同一时机的激活面（票 02）：出口在**面内**（每条技能行一击即提交 / 末条「都不发动」），
  // 底部「提交」不承担这一步（两个提交点会让"选一条"变成"选一条再按一次"）。
  // 判据与 `stepDialogKind` 共用 `activationFaceSurface`：点开某条候选的清单之后这一步的
  // 表面是**牌桌**，提交键要按清单的 `ready` 算（复核修复 F2：只判 N ≥ 2 会让清单永远
  // 提不出去——提交键恒灰、提示条被改写成面内那句）。
  if (activationFaceSurface(pending)) {
    $("btn-submit").disabled = true;
    setAskChoice(state.lastRejectReason
      || "点一条技能发动；不发动就点「都不发动」。");
    return;
  }
  // 票 01：按花色取牌（涉猎）——「提交」恒可点（0 张也合法）；「放弃」在右端，与提交同义，
  // 由 `answer.js:submitRightAction` 特判成"提交当前选择"。
  if (dialogKind === DIALOG_KINDS.suit) {
    const ready = buildAction() !== null;
    $("btn-submit").disabled = !ready;
    setAskChoice(state.lastRejectReason
      || `点选每种花色至多一张（已选 ${state.picks.length} 张）；`
      + "点「提交」或右端「放弃」都按当前选择结算。");
    return;
  }
  // 座位多选面（W1）：牌桌上点多个座位，「提交」是**唯一**提交点。可点态 = 本地选中集合
  // 在 `[min, max]` 内 **且** 能拼出候选里真有的那条 `SelectOptions`（`buildAction` 的
  // 既有"只提交候选里有的那一条"纪律；超上限的那一下在点击口就被拦掉，这里只兜底）。
  // 排在 `dialogDisablesPass` 之前：这一面是**牌桌表面**（`stepDialogKind` 返回 null），
  // 「至多」这类可放弃的步走右端那条 `Pass`，与这里无关。
  if (isSeatMultiStep(pending)) {
    const least = seatMultiFloor(pending);
    const most = seatMultiCap(pending);
    const picked = seatMultiChosenSeats(pending).length;
    const ready = picked >= least && picked <= most && buildAction() !== null;
    $("btn-submit").disabled = !ready;
    if (state.lastRejectReason) setAskChoice(state.lastRejectReason);
    else if (ready) setAskChoice("可以提交。");
    else if (picked < least) setAskChoice(`还要选 ${least - picked} 名角色（已选 ${picked} 名）。`);
    else setAskChoice(`最多选 ${most} 名角色（已选 ${picked} 名）：再点一下已选的武将可取消。`);
    return;
  }
  // 票 93：两行观看手牌——「提交」只在**四色各一**（picks 凑满 `spec.total` 下限）时可点；
  // 同花色在界面上已被置灰消掉，故不需要"选了 4 张但花色重复 ⇒ 拒收"这一档（票面 §2.2）。
  // 空选择面（凑不出四色）只有右端「放弃」一个出口，明话说清（否则玩家会一直点牌）。
  if (dialogKind === DIALOG_KINDS.watchTwoRows) {
    const required = watchRequiredCount(pending);
    const duplicate = watchDuplicateCardId(pending);
    const empty = !((pending.slots || []).length);
    const ready = !duplicate && !empty && state.picks.length >= required
      && buildAction() !== null;
    $("btn-submit").disabled = !ready;
    if (state.lastRejectReason) {
      setAskChoice(state.lastRejectReason);
    } else if (duplicate) {
      setAskChoice(WATCH_DUPLICATE_MESSAGE);
    } else if (empty) {
      setAskChoice(WATCH_EMPTY_MESSAGE);
    } else {
      setAskChoice(ready
        ? "可以提交。"
        : `必须四种花色各一张才能提交（已选 ${state.picks.length}/${required} 张）。`);
    }
    return;
  }
  // A1：洛神亮牌确认——弹窗里没有可选卡，出口是「提交 / 放弃」；按唯一选项的正常提交态算。
  if (isJudgmentRevealOption(pending)) {
    const selected = state.selectedOption === null
      ? null
      : (pending.legal_actions || [])[state.selectedOption];
    const blocked = selected === null ? null : selectionError(selected, pending);
    const ready = blocked === null && buildAction() !== null;
    $("btn-submit").disabled = !ready;
    setAskChoice(state.lastRejectReason
      || (ready ? "可以提交。" : "点右端「提交」继续，或「放弃」停止。"));
    return;
  }
  if (dialogKind === DIALOG_KINDS.reveal && isPickRevealStep(pending)) {
    const { blocked, ready } = selectionReady(pending);
    $("btn-submit").disabled = !ready;
    if (state.lastRejectReason) {
      setAskChoice(state.lastRejectReason);
    } else if (blocked) {
      const [least, most] = selectionRange(pending);
      const howMany = least === most ? `${least} 张` : `${least}~${most} 张`;
      setAskChoice(`选 ${howMany}后点右端「提交」（已选 ${state.picks.length} 张）。`);
    } else {
      setAskChoice("可以提交。");
    }
    return;
  }
  // 票 01：可选亮牌（攻心）——点一张即提交（`submitRevealPick`），「提交」键不是出口；
  // 没有可点的红桃时唯一出口是右端「放弃」。
  if (dialogKind === DIALOG_KINDS.reveal && hasPassAction(pending)) {
    $("btn-submit").disabled = true;
    setAskChoice(state.lastRejectReason
      || ((pending.slots || []).length
        ? "点一张红桃牌即展示；也可以点右端「放弃」。"
        : "没有可展示的红桃牌，点右端「放弃」结束。"));
    return;
  }
  // 只从自己手牌 / 装备区选一张（火攻 / 铁骑等）：点牌即提交；出口是内容点击或右端「放弃」。
  if (isOwnHandSinglePick(pending)) {
    $("btn-submit").disabled = true;
    const where = ownPickHasEquip(pending) ? "手牌或装备区里的牌" : "手牌";
    setAskChoice(state.lastRejectReason
      || `点一张亮起的${where}即提交；也可以点右端「放弃」。`);
    return;
  }
  // 未知区域弹窗的**多选档**（票 06，【定乱】展示至多 X 张牌）：点牌只切换选中态，
  // 右端「提交」是**唯一**提交点 ⇒ 这一支排在 `dialogDisablesPass`（弹窗内容一击即提交、
  // 提交键恒灰）**之前**，按既有的 `selectionError` / `buildAction` 算可点态。判据仍是
  // "能造出候选里真有的那条 Action"，`cap === 1` 的旧档原样走下面那条分支。
  if (isUnknownZoneMultipick(pending)) {
    const { ready } = selectionReady(pending);
    const [least, most] = selectionRange(pending);
    const howMany = least === most ? `${least} 张` : `${least}~${most} 张`;
    $("btn-submit").disabled = !ready;
    setAskChoice(state.lastRejectReason
      || (ready ? "可以提交。" : `点选 ${howMany}牌（已选 ${state.picks.length} 张），再点「提交」。`));
    return;
  }
  if (dialogDisablesPass(dialogKind, pending)) {
    $("btn-submit").disabled = true;
    setAskChoice(state.lastRejectReason
      || (dialogKind === DIALOG_KINDS.choice
        ? "点一个选项即提交（这一步不能放弃）。"
        : (dialogKind === DIALOG_KINDS.unknown
          ? "点一张牌即提交（这一步不能放弃）。"
          : "点一张亮牌即提交（这一步不能放弃）。")));
    return;
  }
  const selected = state.selectedOption === null ? null : (pending.legal_actions || [])[state.selectedOption];
  const blocked = selected === null ? null : selectionError(selected, pending);
  // 票 15：多张的自己区域面（业炎四色成本…）**另读**选牌预览的回包——服务端说这一组
  // picks 还不是合法答案时就不给提交（`can_submit`；回包未到 / 过期时这条放行，退回下面
  // 的候选成员判定，两者同源：同一个枚举器算出来的那一条）。
  const ready = blocked === null && buildAction() !== null && ownPickSubmitAllowed(pending);
  $("btn-submit").disabled = !ready;
  if (isOwnZonePick(pending)) {
    const where = ownPickHasEquip(pending) ? "手牌或装备区里的牌" : "手牌";
    setAskChoice(state.lastRejectReason
      || ownPickPreviewIssue(pending)
      || blocked
      || (ready ? "可以提交。" : `点选${where}（已选 ${state.picks.length} 张）。`));
    return;
  }
  // 跨座位公开区直选（qunying 票 03a）：**单张面**点一张即提交、提交键恒灰；
  // **多选面**（`spec.total` 上限 > 1）点牌只切换选中态，「提交」是唯一出口
  // （判据与"自己的区域多选"同一份 `selectionReady` / `buildAction`）。
  if (isPublicZonePick(pending)) {
    const cap = selectionCap(pending);
    if (cap <= 1) {
      $("btn-submit").disabled = true;
      setAskChoice(state.lastRejectReason
        || "点一张场上亮起的装备 / 判定牌即提交。");
      return;
    }
    const { blocked, ready } = selectionReady(pending);
    const [least, most] = selectionRange(pending);
    const howMany = least === most ? `${least} 张` : `${least}~${most} 张`;
    $("btn-submit").disabled = !ready;
    setAskChoice(state.lastRejectReason
      || blocked
      || (ready
        ? "可以提交。"
        : `点选场上亮起的装备 / 判定牌（已选 ${state.picks.length} 张，${howMany}），`
          + "再点「提交」。"));
    return;
  }
  if (state.lastRejectReason) { setAskChoice(state.lastRejectReason); return; }
  if (blocked) { setAskChoice(blocked); return; }
  if (state.preactivation) {
    const pa = state.preactivation;
    // 复合动作：填完就交（服务端校验器裁决）；转化技的本地入口：填完还得**查得到候选**
    // （查不到 = 这组来源 / 目标此刻不合法，按钮不给点）。
    //
    // 票 10：**来源是不是合法组合**另判（`Step.groups`）——清单填完不等于这组来源能一起
    // 转化。缺省 `groups` 的步恒真；有 `groups` 时，陈旧 / 合成载荷也过不了这道闸，
    // 「提交」不会亮、更不会发出一条注定 400 的 `ActivateSkill`。
    const legal = preactivationSourcesLegal(pa);
    // 可提交与否由**服务端**给（预览回包的 `can_submit`；票 11）：多选步停在最后一步上时
    // 光标还没走到末尾，但清单已经填满了——一份"光标越过末尾才算填完"的旧判据会把提交键
    // 一直按灰（票 16 已删掉那份，可点态 / 页脚 / 实际提交三处现在同读
    // `preactivationSubmitAllowed`）。预览失败 / 没有预览通道时退回清单的本地形状判据
    // （fail-closed 那条也在同一处实现里，取不到候选恒假）。
    //
    // 票 08：**中间步**的「提交」是"确认这一步"（`min != max` 的步不自动走）——可点态读
    // `preactivationAdvanceAllowed`（服务端回包的 `can_advance`），且不要求 `buildAction`
    // 拼得出复合动作（那一步还不该提交整条清单）。
    const stepConfirm = preactivationConfirmable(pa);
    const ready = stepConfirm || preactivationSubmitAllowed(pa);
    $("btn-submit").disabled = !legal || !ready
      || (!stepConfirm && buildAction() === null);
    if (!legal) {
      // 通用文案（不认牌名 / 花色）：说清这一组不能一起转化，出口 = 取消再重选。
      setAskChoice(PREACTIVATION_GROUP_HINT);
    } else if (stepConfirm) {
      setAskChoice(`点「提交」确认这一步，进入第 ${pa.cursor + 2}/${pa.steps.length} 步。`);
    } else if (!ready) {
      // 未填完 = 说**同一句**步骤提示（标题 `#t-target-hint` 读的也是它）：光标到末尾但
      // 还有空步时它会指回第一个空步，不再出现标题说「清单已填完」、页脚说「还有步骤
      // 没填完」的矛盾（票 08）。
      setAskChoice(preactivationStepHint(pa, pending));
    } else {
      setAskChoice(pa.cardEntry
        ? "可以确认使用（提交一次带附带指定 [持刀者, Bn] 的使用）。"
        : (pa.composite
          ? "可以确认发动（提交一个复合动作）。"
          : "可以确认发动（服务端会把它解析成这次的使用 / 响应）。"));
    }
    return;
  }
  if (isPassivePreativation(pending) && state.preactivation === null) {
    // 默认答案 = 发动（yijiang-2014-round2 票 15）：服务端只对**显式声明**的技能下发
    // `default_choice`（界【渐营】① 是唯一 opt-in）。这一问的「提交」= 同意发动（送出
    // 候选里那条 `ActivateSkill`），右端「放弃」仍是候选里的那条 `Pass`；页脚与技能直提态
    // 同源（中文技能名来自服务端），不再写"可以提交：放弃"——那会在默认动作是**发动**时
    // 说反话。没有这个键的被动入口（苦肉 / 洛神 / …）末尾两句一字不变。
    if (pending.default_choice === "activate") {
      const activate = selectedSkillAction(pending, pending.legal_actions || []);
      setAskChoice(ready && activate
        ? `将提交：${skillActionLabel(activate)}`
        : "");
      return;
    }
    setAskChoice(ready ? "可以提交：放弃。" : "");
    return;
  }
  if (pending.kind === "ARRANGE") {
    // 规格缺失 = 409 裸 Query / 无技能定义（投影 fail-closed）：不猜顺序，只说刷新。
    // 票 07：出口按**实际候选**说话（文案唯一一份住 `arrange.js:arrangeExitHint`）。
    const exit = arrangeExitHint(pending);
    setAskChoice(!arrangeSpec(pending)
      ? "排列不可用，请刷新"
      : (ready
        ? `可以确认：提交你摆放的顺序（上行左→右，再接下行左→右）。${exit}`
        : `先把全部卡牌排成一个完整顺序。${exit}`));
    return;
  }
  // 弹窗模板（票 08）的分支在函数开头（`blocked` 之前）已经返回：这里不会再走到
  // choice / unknown。
  if (pending.kind === "SELECT_OPTION" && seatChoices(pending).length > 0) {
    setAskChoice(ready ? "可以提交。" : "点场上武将选择交给谁。");
    return;
  }
  // 技能直提态：把下一条要提交的技能候选写成中文技能名（不重铺候选行）。
  const skillAction = selectedSkillAction(pending, pending.legal_actions || []);
  if (skillAction) {
    const built = ready ? buildAction() : null;
    setAskChoice(built && built.kind === "ActivateSkill"
      ? `将提交：${skillActionLabel(skillAction)}`
      : "");
    return;
  }
  // `SELECT_OPTION` 的非座位形态：小选项按钮组。
  if (pending.kind === "SELECT_OPTION") {
    setAskChoice(ready ? "可以提交。" : "点一个选项。");
    return;
  }
  if (isDiscardPick(pending)) {
    // hand-stack 票 03：两种模式的"还差几张 / 能不能交"都读唯一派生 `discardPlan`——
    // 保留模式的页脚说"还要选 N 张手牌保留 / 可以提交（弃置其余 count 张）"。
    const keep = discardKeepActive(pending);
    const plan = discardPlan(pending, state.picks, keep);
    const count = Math.max(0, Number(pending.count || 0));
    if (keep) {
      setAskChoice(ready
        ? `可以提交（弃置其余 ${count} 张）。`
        : `还要选 ${plan.need} 张手牌保留。`);
    } else {
      setAskChoice(ready ? "可以提交。" : `还要选 ${plan.need} 张手牌弃置。`);
    }
    return;
  }
  if (state.focusCardId !== null && isHandPick(pending)) {
    setAskChoice(ready ? "可以提交。" : pickerTargetHint(pending));
    return;
  }
  if (directAction(pending)) {
    renderDirect((pending.legal_actions || [])[0], pending);
    return;
  }
  setAskChoice(ready ? "" : "先选一项，或点一张可用的手牌再提交。");
}

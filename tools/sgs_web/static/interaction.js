/* SGS 前端 · 点选：卡面芯片与点牌 / 点座位 / 点选项的本地选择。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/** 身份 → 中文（回放页用；牌桌的身份标签走服务端下发的 `identity_label`）。
 *
 * 键必须与 `sgs.data.Identities` 的**英文值**逐字一致：内奸是 `renegade`——早先这里写的是
 * `traitor`，那一格从来没被发到过，于是回放页把内奸印成 `renegade`（`endgame-identities`
 * 票 01 做终局亮身份时才发现）。查不到就原样印，不猜。 */
function identityLabel(identity) {
  return { lord: "主公", loyalist: "忠臣", rebel: "反贼", renegade: "内奸" }[identity] || identity;
}

/** 一张卡片的节点：U1-02 起是**完整卡面**（88×124，`card-view.js` 的 `cardFaceNode`）。
 *
 * 手牌 / 处理区 / 中央舞台 / 回放页共用这一份；`static` 牌不可点（公开信息），但仍带
 * 悬停全文。置灰 / 选中 / 已选只由调用方给（手牌走 `cardFace` 的纯函数结果）；`usable`
 * （= `face.selectable`）还决定**可点高亮** `.is-pickable`（qunying 票 08，与牌桌槽位
 * 同一个类，样式只住 `style.css`）。
 *
 * `inactive`（hand-stack 票 01 验收修复）：**回放期间的暂不可操作**，不是"这张牌不可用"。
 * 由 `cardFaceNode` 画成 `.inactive`（不挂 `.dis` / `.static`、不接 click），悬停的
 * z / 抬升照旧。调用方同时把 `usable` 传 `false` ⇒ 与 `.dis` 一样不挂 `.is-pickable`，
 * 但 `.dis` 那一条挂载点的源码事实（qunying 票 08）仍只有这一处。
 */
function cardChip(
  card, selected, isStatic, usable = true, onClick = null, picked = false, note = "",
  inactive = false,
) {
  const node = cardFaceNode(card, {
    selected,
    picked,
    static: isStatic,
    usable,
    note,
    inactive,
    onClick: onClick || (() => toggleFocus(card.card_id)),
  });
  // qunying 票 08：自己的手牌面上**此刻能用的那张**要高亮（用户 2026-11-22 第三轮：能选择的
  // 卡牌也要画高亮，尤其场上的）。类名与牌桌槽位的 `.is-pickable` 同一个；`usable` 就是
  // `cardFace().selectable`，与 `.dis` 的置灰是同一判据的两个结论。置灰项 / 静态牌不加。
  if (!isStatic && usable !== false) node.classList.add("is-pickable");
  // hand-stack 票 03（spec §2 Q15 / §3.2）：保留模式下"不计入上限、自动留下"的牌，牌面
  // 底部挂一行 9 号小字。判据只认 `card-face.js` 那**唯一**一条理由串（不认牌名、不按
  // 模式猜）；文案与位置都住 `style.css`，这里只加一个节点。
  if (note === DISCARD_AUTO_KEEP_NOTE) {
    const mark = document.createElement("span");
    mark.className = "discard-auto-mark";
    mark.textContent = DISCARD_AUTO_KEEP_MARK;
    node.appendChild(mark);
  }
  return node;
}

/** 弃牌阶段：点手牌 = 收进 / 移出待弃置集合；收够这一模式的封顶后不再多收。
 *
 * 选择入口：只读态（D8，当前步骤的表面是弹窗）里 no-op——判据与点牌 / 点座共用
 * :func:`selectionEnabled`，不在这里另写一份。
 *
 * hand-stack 票 03：`state.picks` 只表示"我点过的牌"；`cap` 随模式走——弃置模式 = 还要
 * 弃几张（`pending.count`），保留模式 = 还要留几张（`discardPlan(...).cap`，= 可弃数 −
 * count）。封顶只由那份唯一派生回答，这里不再写第二个算式。
 */
function toggleDiscardPick(cardId) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !isDiscardPick(pending)) return;
  // hand-stack 票 02：收牌前再判一次**可弃池**（`pending.pickable`，与服务端候选同一份；
  // 置灰是同一判据的另一半，见 `card-face.js:cardFace`）。`.dis` 只改外观，真 DOM 里灰着的
  // 牌照样派发 click，键盘 / 烟测也会直接调进来 ⇒ 这道闸不能省。`pending.pickable` 缺席
  // （合成 / 旧载荷）⇒ 一律照收：退回今天的行为，不新增约束。
  if (!discardPickAllowed(pending, cardId)) return;
  const plan = discardPlan(pending, state.picks, discardKeepActive(pending));
  const at = state.picks.indexOf(cardId);
  if (at >= 0) state.picks.splice(at, 1);
  else if (state.picks.length < plan.cap) state.picks.push(cardId);
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

/** 点座位 = 选 / 取消目标。**自动选中**的目标是确定态，点单个座位不取消它（spec D6）。
 *  选择入口：只读态（D8）里 no-op（`selectionEnabled()`）。 */
function selectTarget(seat) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !isHandPick(pending) || state.focusCardId === null) return;
  const here = pickerSeats(pending).find((item) => item.seat === seat);
  // 只有"池里的座位"能点：池外的点了没反应（置灰）；已选的座位**始终**能再点一次取消。
  if (!here || (!here.selected && !here.isTargetable)) return;
  if (here.selected && autoCombo(pending, state.focusCardId)) return;
  const at = state.selectedTargets.indexOf(seat);
  if (at >= 0) state.selectedTargets.splice(at, 1);
  else state.selectedTargets.push(seat);
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

/** 点座位 = 选中那条 `seat:N` 的 `SELECT_OPTION` 候选（【遗计】的"交给谁"）。
 *
 * 服务端把 `seat:N` 解析成 `pending.option_seats`（{选项串: 座位}），界面只读这份数据，
 * 不自己在客户端解析选项串。
 */
function selectOptionSeat(seat) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !pending || pending.kind !== "SELECT_OPTION") return;
  const index = (pending.legal_actions || []).findIndex(
    (action) => action.kind === "SelectOption" && action.choice === `${SEAT_PREFIX}${seat}`,
  );
  if (index < 0) return;
  state.selectedOption = index;
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

/** 点座位 = **多选**切换（座位多选面，W1）：点一下选中、再点取消，攒好后一次提交。
 *
 * 这是用户 2026-11-09 对【秉壹】的裁定（Q-W1：「一次点选多个座位（类似【铁索连环】），
 * 不要选好一个提交再继续选」）所要求的交互：**不是** `selectOptionSeat` 那种"点一个
 * 座位 = 选中那一条候选、一次一条"的循环面（它只服务 `SELECT_OPTION`，判据不改）。
 *
 * 池 = 服务端派生的 `pending.option_seats`；`pending.disabled` 里的座位、以及已到上限后
 * 未选的座位都**点不动**（与 `options.js:renderMultiSelect` 的置灰 / 封顶同一口径，判据
 * 的唯一实现 = `table.js:seatMultiPickable`）。已选的座位**始终**能再点一次取消（与手选
 * 目标同一条）。选中集合住 `state.selectedTargets`（`pending.js:seatMultiChosenSeats`）：
 * 重绘 / 2 秒静默轮询都不丢，换询问时由 `session.js:resetSelection` 清空。
 */
function toggleSeatMultiPick(seat) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !isSeatMultiStep(pending)) return;
  if (optionSeatChoice(pending, seat) === null) return;  // 池外座位：连"取消"都不接
  const at = state.selectedTargets.indexOf(Number(seat));
  if (at >= 0) {
    state.selectedTargets.splice(at, 1);
  } else if (!seatMultiPickable(
    pending, seat, new Set(seatMultiChosenSeats(pending)), seatMultiDisabledSet(pending),
  )) {
    return;
  } else {
    state.selectedTargets.push(Number(seat));
  }
  state.lastRejectReason = "";
  renderTable();
  renderPending(state.view);
}

/** 点手牌 = 设**焦点**；再点一次取消焦点并清空已选目标。
 *
 * 非手选询问（弃牌 / 排列 / 选择面 / 单选）里的手牌点击**不是手选**——那些路径由
 * `legal_actions` 的候选列表驱动，点牌不设焦点。本刀之前 `toggleCard` 承担这个入口，
 * 但它与 `toggleFocus` 互相委托会让非手选询问一点牌面就**无限递归**
 * （`toggleFocus` → `toggleCard` → `toggleFocus` → …），故收成一个函数、不再互调。
 *
 * 只读态（D8）里 no-op：判据是 `selectionEnabled()`，键盘回车 / 空格触发的 click 走的
 * 也是这里（卡面是 `<button>`，原生激活 = click）。
 */
function toggleFocus(cardId) {
  const pending = state.view ? state.view.pending : null;
  if (!selectionEnabled() || !isHandPick(pending)) return;
  if (state.focusCardId === cardId) {
    state.focusCardId = null;
    state.selectedTargets = [];
    state.lastRejectReason = "";
  } else if (!cardSelectable(pending, cardId)) {
    // 用不出的牌不给焦点，并说清为什么（原来这里会静默选中、按钮永久灰掉）。
    state.focusCardId = null;
    state.selectedTargets = [];
    const card = (state.view.snapshot.self_hand || []).find((c) => c.card_id === cardId);
    state.lastRejectReason = `【${card ? cardName(card) : cardId}】不能用于当前询问（${pending.prompt}）`;
  } else {
    state.focusCardId = cardId;
    state.selectedTargets = [];
    // 点牌 = 改用这张牌：先前选中的技能 / 小选项必须让位（U2-03 删掉候选行后，
    // 再没有"另点一条候选"来改选中项；`buildAction()` 里 `selectedOption` 优先于手选）。
    state.selectedOption = null;
    const auto = autoCombo(pending, cardId);
    if (auto) state.selectedTargets = auto.slice();
    state.lastRejectReason = "";
  }
  renderTable();
  renderPending(state.view);
}

/** 本次询问里"用这张牌"的候选（非手选面里卡片置灰判据用；候选按钮行已删除）。 */
function cardCandidates(pending, cardId) {
  if (!pending) return [];
  return (pending.legal_actions || []).filter(
    (action) => action.card && action.card.card_id === cardId
      && (action.kind === "UseCard" || action.kind === "PlayCard" || action.kind === "SubstituteJudgeCard"),
  );
}

/** 这张牌**能不能点**（旧路径的判据；手选路径用 :func:`cardSelectable`）。 */
function cardUsable(pending, cardId) {
  return cardCandidates(pending, cardId).length > 0;
}

/* ------------------------------------------------ 悬停抬升（2026-12-15 手感批） */

/** 抬升的像素与"贴边容忍"——必须与 CSS 的 `translateY(-5px)` 同值。
 *
 * 用户 2026-12-15 的口径：「保留悬停上浮的效果，虽然不能用，但是看起来很舒服」。
 * 所以**不是**去掉抬升，而是把"什么时候抬"从 `:hover` 手里交给这里：
 * `:hover` 的命中判定跟着 transform 走——牌抬起来 5px 就把指针甩在下面，悬停立刻断、
 * 牌落回、指针又被盖住，贴着手牌下沿时能自己抖成一片。这里的判据是指针有没有出**静态矩形**
 * （外扩 `CARD_HOVER_PAD`），于是抬起来也不掉；重绘换掉节点之后再判一次，2 秒轮询也不会
 * 把抬起的牌"闪"回原位。
 */
const CARD_LIFT_PX = 5;
const CARD_HOVER_PAD = 6;

let cardHoverNode = null;
let cardHoverX = -1;
let cardHoverY = -1;
let cardHoverPending = false;

/** 这张牌能不能抬：置灰 / 只读 / 已选（`.sel` 自己就抬着）都不归这里管。 */
function cardHoverLiftable(node) {
  return Boolean(node)
    && !node.classList.contains("dis")
    && !node.classList.contains("static")
    && !node.classList.contains("sel");
}

/** 指针还在不在**静态**矩形里（已抬起的牌要先把这 5px 还回去再比）。 */
function cardHoverInside(node, x, y) {
  const rect = node.getBoundingClientRect();
  const lift = node.classList.contains("hover-lift") ? CARD_LIFT_PX : 0;
  return x >= rect.left - CARD_HOVER_PAD
    && x <= rect.right + CARD_HOVER_PAD
    && y >= rect.top + lift - CARD_HOVER_PAD
    && y <= rect.bottom + lift + CARD_HOVER_PAD;
}

/** 摘掉抬升（幂等）。 */
function cardHoverClear() {
  if (cardHoverNode) cardHoverNode.classList.remove("hover-lift");
  cardHoverNode = null;
}

/** 挂上抬升。`instant` = 这一次**不要过渡**（重绘后补类的那一次）。
 *
 * 为什么要关过渡：`renderTable` 造完新节点之后会先量一次尺寸（`applyHandStack` 的
 * `getBoundingClientRect` 强制样式刷新），此时新节点还没有 `.hover-lift`；等我们再补上类，
 * 浏览器看到的是"transform 从 0 变成 -5px"⇒ 那 160ms 的上浮动画照播一遍。用户看到的就是
 * 「别人每做一个动作，鼠标底下那张牌就重置再上浮一次」（2026-12-15 实机报障）。
 * 关一帧过渡即可：类已经在首次绘制前生效，画面上它**本来就是抬着的**。
 */
function cardHoverLift(node, instant) {
  if (!instant) {
    node.classList.add("hover-lift");
    return;
  }
  node.style.transition = "none";
  node.classList.add("hover-lift");
  const restore = () => { node.style.transition = ""; };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(restore);
  else restore();
}

/** 同步一次：先看手里那张作不作数，不行再按指针位置重新找一张。
 *
 * `instant` 只由 `cardHoverRefresh`（重绘之后）传入：补类不播过渡。
 */
function cardHoverSync(instant = false) {
  cardHoverPending = false;
  const current = cardHoverNode;
  if (current && current.isConnected && cardHoverLiftable(current)
    && cardHoverInside(current, cardHoverX, cardHoverY)) {
    return;
  }
  cardHoverClear();
  if (cardHoverX < 0 || typeof document.elementFromPoint !== "function") return;
  const hit = document.elementFromPoint(cardHoverX, cardHoverY);
  const card = hit && typeof hit.closest === "function" ? hit.closest(".card.face") : null;
  if (!cardHoverLiftable(card)) return;
  cardHoverNode = card;
  cardHoverLift(card, instant);
}

/** 节流到一帧一次（mousemove 密度远高于绘制）。 */
function cardHoverSchedule() {
  if (cardHoverPending) return;
  cardHoverPending = true;
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(() => cardHoverSync(false));
  else cardHoverSync(false);
}

/** 指针移动：记位置 + 排一次同步（`passive`，不挡滚动与点击）。 */
function cardHoverTrack(event) {
  cardHoverX = Number(event.clientX);
  cardHoverY = Number(event.clientY);
  cardHoverSchedule();
}

/** 重绘之后调用（`table.js:renderTable` 末尾）：节点换掉了，按旧位置**当场**判一次。
 *
 * 必须同步（不用 rAF）：让 `.hover-lift` 在本次绘制之前就落上去，玩家看不到"掉下来再抬起"。
 */
function cardHoverRefresh() {
  if (cardHoverNode && !cardHoverNode.isConnected) cardHoverNode = null;
  if (cardHoverX < 0) return;
  cardHoverSync(true);
}

if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
  document.addEventListener("pointermove", cardHoverTrack, { passive: true });
  document.addEventListener("pointerleave", () => {
    cardHoverX = -1;
    cardHoverY = -1;
    cardHoverClear();
  });
}

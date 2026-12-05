/* SGS 前端 · 牌桌动效层（U3-03 / spec D8.1 / D13）：使用牌目标线、行动者高亮、体力闪，
 * 以及技能名飘字 / 白光（U3-04 / D9）。**只此一职**——伤害演出与音效都已搬走。
 *
 * 纪律：
 * - **只用已下发的事实**：目标线来自 `USE_DESIGNATE_TARGET` 的 `actor` / 整份 `targets`
 *   （steps.py 的记录形状）；高亮只在**决策点**（`action` 记录 / `USE_DESIGNATE_TARGET`），
 *   结算类时机（`RESOLVE_*` / `USE_BECOME_TARGET` 等）不高亮——结算期 `actor` 常是目标。
 * - **寿命判定是纯函数** :func:`targetLineLane`（`line + now → playing | fading | gone`）：
 *   `setTimeout` 只负责到点重绘；测试直接喂 `now`，不读真实时钟（D15）。
 * - **端点只算一次**：画线时读一次 `getBoundingClientRect()` 并写进 SVG 属性；之后窗口
 *   尺寸变化不会重算已经在播的线（没有 resize 监听，也没有每帧重排）。
 * - 回放页不接线（D14）：它走 `replay.js` 的 `replayStep`，不经过牌桌的 `stepPlayback`。
 * - **音效开关不在这份文件里**（damage-fx 票 08）：顶栏「♪」的状态机 / `localStorage` 记忆 /
 *   `?audiotest=1` 住在 `sfx-ui.js`。
 * - **伤害演出也不在这份文件里**（damage-fx 票 09）：排播 / 座位几何 / 画布生命周期住在
 *   `damage-fx.js`。反过来是 `damage-fx.js` 往本文件**借三个**读布局的小工具（`rectOf` /
 *   `heroBlockFor` / `descendantWithClass` 由本文件定义，`stageNow` 由 `session.js` 提供），
 *   即依赖方向只有「伤害 → 动效」。动效层对伤害层**零调用**：座位重建后的版式重检由
 *   `table.js:renderTable` 在重绘末尾显式调 `damageDropStalePlays()`，换局清场由
 *   `session.js:commitView` 显式调 `clearDamageFx()`（这两处原来是本文件里的反向钩子）。
 * - 页面顺序：本文件 → `damage-fx.js` → … → `fx-core.js` → `sfx.js` → `sfx-ui.js` →
 *   `main.js`。
 */
"use strict";

/* ------------------------------------------------------------------ 目标线 */

/** 线龄（D8.1）：2s = 保持 1.2s + 淡出 0.8s。淡出时长乘 `animScale`（测试里为 0）。 */
const TARGET_LINE_HOLD_MS = 1200;
const TARGET_LINE_FADE_MS = 800;

/** 箭头尺寸（设计单位）：10 长、半宽 5。乘以 1 设计单位（壳宽 / 1600）得 CSS 像素。 */
const TARGET_ARROW_SIZE = 10;
const TARGET_ARROW_HALF_WIDTH = 5;

/** 行动者描边 / 体力闪的时长（与 CSS 的 .5s / .4s 是同一份裁定，D13）。 */
const ACTING_HIGHLIGHT_MS = 500;
const HP_FLASH_MS = 400;

/** 白光扫过牌面的时长（U3-04 / D9；CSS 里是同一份裁定）。
 *  ink-table-skin 票 03：同一处的**金色技能名飘字**已退役（换成武将牌水墨艺术字，
 *  见 `skill-ink-fx.js`），故 `SKILL_FLOAT_*` 三个常量随之一并删除。 */
const SKILL_SWEEP_MS = 600;
const SKILL_SWEEP_STAGGER_MS = 120;

const SVG_NS = "http://www.w3.org/2000/svg";

/** `setTimeout` 归零也不影响测试：到点重绘的计时器只触发 :func:`renderTargetLines`。 */
let targetLineTimer = null;

/** 行动者高亮：`{seat, until}`。座位在 commit 时会重建，故重绘后按它补类。 */
let actingState = null;
let actingTimer = null;

/** 正在闪的武将块：`seat → {direction, timer}`（同一座位连续掉血 / 回复不叠计时器）。 */
const hpFlashes = new Map();

/** 白光（D9）：`seat → {until, timer}`；武将块在 commit 时会被重建，重绘后按它补类。 */
const skillSweeps = new Map();

/** 技能公告的**同窗合并**窗（bug-batch-2026q4 票 06 / R5-⑤）。
 *
 * 同 `(skill_id, seat)` 的事件在这么长的窗口内只演第一条（去重，**不是**节流：窗口外
 * 照常一条一条演，也不改变"该不该公告"的语义——那是服务端 / 引擎的判据）。用户
 * 2026-11-29 裁定 Q10 = 一次可见效果飘一次、前端只做同动画窗口的重复合并。 */
const SKILL_EVENT_MERGE_MS = 120;

/** `(skill_id, seat) → 上一次演出的墙钟`（见 :data:`SKILL_EVENT_MERGE_MS`）。 */
const skillEventPlayedAt = new Map();

/** 造一个 SVG 节点；烟测垫片没有 `createElementNS`，退回普通 `createElement`（断言只看属性）。 */
function svgNode(tag) {
  return document.createElementNS
    ? document.createElementNS(SVG_NS, tag)
    : document.createElement(tag);
}

/** 带 class 的 SVG 节点：真 DOM 的 SVG `className` 是只读的 `SVGAnimatedString`，
 *  故 class 走 `setAttribute`；垫片断言读 `classList`，两边都写一份。 */
function svgNodeWithClass(tag, name) {
  const node = svgNode(tag);
  node.setAttribute("class", name);
  node.classList.add(name);
  return node;
}

/** 节点的布局矩形；垫片没有布局，退回 0 矩形（测试不读像素，D15）。 */
function rectOf(node) {
  if (node && typeof node.getBoundingClientRect === "function") {
    return node.getBoundingClientRect();
  }
  return { left: 0, top: 0, width: 0, height: 0 };
}

/** 一个元素中心相对牌桌壳左上角的 CSS 像素坐标。 */
function centerInShell(node, shellRect) {
  const rect = rectOf(node);
  return {
    x: rect.left - shellRect.left + (Number(rect.width) || 0) / 2,
    y: rect.top - shellRect.top + (Number(rect.height) || 0) / 2,
  };
}

/** 1 设计单位 = 壳宽 / 1600 CSS 像素（`--dsu` 的来源；见 style.css 的 `.table-shell`）。 */
function designUnitOf(shell) {
  const width = Number(shell && shell.clientWidth);
  if (Number.isFinite(width) && width > 0) return width / 1600;
  return 1;
}

/** 当前牌桌上的座位节点（环上对手 + 自己的底部面板）。 */
function seatNodes() {
  const ring = $("t-seats");
  const self = $("t-self-seat");
  return [...(ring ? ring.children : []), self].filter(Boolean);
}

function seatNodeFor(seat) {
  const wanted = String(seat);
  return seatNodes().find(
    (node) => node.getAttribute && node.getAttribute("data-seat") === wanted,
  ) || null;
}

/** 座位节点里第一个带某个类的后代（垫片没有 `querySelector`，故自己走一遍）。 */
function descendantWithClass(root, name) {
  for (const child of (root && root.children) || []) {
    if (nodeHasClass(child, name)) return child;
    const found = descendantWithClass(child, name);
    if (found) return found;
  }
  return null;
}

function heroBlockFor(seat) {
  // 自己的武将块有稳定 id（U1-02 的常驻节点）；对手座位才走后代查找。真页面里
  // `#t-self-hero` 也住在 `#t-self-seat` 里，两条路指向同一个节点。
  const view = state.view;
  const selfSeat = view && view.snapshot ? view.snapshot.seat : null;
  if (selfSeat !== null && selfSeat !== undefined && Number(seat) === Number(selfSeat)) {
    const selfBlock = $("t-self-hero");
    if (selfBlock) return selfBlock;
  }
  const seatNode = seatNodeFor(seat);
  return seatNode ? descendantWithClass(seatNode, "hero-block") : null;
}

/** 目标还活着吗？读的是**牌桌正在渲染的那份视图**（`tableViewForRender()`，D11）。
 *
 * 回放期间那是逐事件派生的 `state.liveView`，不是上一次提交的 `state.view`：同一批里
 * 刚阵亡的座位只在 live view 里 `alive === false`，读旧快照会把线画到已死的座位上。
 * 存活是服务端已下发的公开事实，前端不自己推死亡。
 */
function seatAlive(seat) {
  const view = tableViewForRender();
  const players = (view && view.snapshot && view.snapshot.players) || [];
  const player = players.find((item) => Number(item.seat) === Number(seat));
  return !player || player.alive !== false;
}

/** 线的一条 SVG 组：`<g class="target-line" data-line-to=…>` + 直线 + 箭头。
 *
 * 端点已经换成壳内 CSS 像素；箭头长 / 半宽按设计单位换算。`data-line-to` 同时落在
 * 组与直线上，读“每条线指向谁”时不必关心实现分层。`data-line-kind` 区分两种线：
 * `target` = 这张牌指定了谁（实线），`designation` = 借刀的附带指定 A→B（虚线，票 12）；
 * 两条各自是一个 `<g>`，**不去重**（同一对座位可以既有牌目标线又有附带指定线）。
 */
function targetLineNode(from, to, target, actor, designUnit, kind = "target") {
  const group = svgNodeWithClass("g", "target-line");
  group.setAttribute("data-line-to", String(target));
  group.setAttribute("data-line-from", String(actor));
  group.setAttribute("data-line-kind", String(kind));

  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy) || 1;
  const ux = dx / length;
  const uy = dy / length;
  const arrow = TARGET_ARROW_SIZE * designUnit;
  const half = TARGET_ARROW_HALF_WIDTH * designUnit;
  const fixed = (value) => Number(value).toFixed(2);

  const shaft = svgNodeWithClass("line", "target-shaft");
  shaft.setAttribute("data-line-to", String(target));
  shaft.setAttribute("data-line-from", String(actor));
  shaft.setAttribute("data-line-kind", String(kind));
  shaft.setAttribute("x1", fixed(from.x));
  shaft.setAttribute("y1", fixed(from.y));
  // 直线停在箭头底边：箭头自己画到目标块中心，不出现“线头穿出三角形”。
  shaft.setAttribute("x2", fixed(to.x - ux * arrow));
  shaft.setAttribute("y2", fixed(to.y - uy * arrow));
  group.appendChild(shaft);

  const baseX = to.x - ux * arrow;
  const baseY = to.y - uy * arrow;
  const arrowNode = svgNodeWithClass("polygon", "target-arrow");
  arrowNode.setAttribute("points", [
    `${fixed(to.x)},${fixed(to.y)}`,
    `${fixed(baseX - uy * half)},${fixed(baseY + ux * half)}`,
    `${fixed(baseX + uy * half)},${fixed(baseY - ux * half)}`,
  ].join(" "));
  group.appendChild(arrowNode);
  return group;
}

/** 寿命（**纯函数**，D15）：`line + now → playing | fading | gone`。
 *
 * 保持 1.2s 不缩；淡出 0.8s 乘 `animScale`，故测试里 `animScale = 0` 时保持结束即移除。
 */
function targetLineLane(line, now) {
  const enteredAt = Number(line && line.enteredAt);
  if (!Number.isFinite(enteredAt)) return "gone";
  const fadeMs = TARGET_LINE_FADE_MS * animScale();
  if (now >= enteredAt + TARGET_LINE_HOLD_MS + fadeMs) return "gone";
  if (now >= enteredAt + TARGET_LINE_HOLD_MS) return "fading";
  return "playing";
}

function removeTargetLine(line) {
  const node = line && line.node;
  if (node && node.parentNode) node.parentNode.removeChild(node);
}

/** 到点重绘：把该淡出的加 `.fading`、该移除的从 SVG 里摘掉（判定只走 :func:`targetLineLane`）。 */
function renderTargetLines(now = stageNow()) {
  const kept = [];
  for (const line of state.targetLines || []) {
    if (!line || !line.node) continue;
    const lane = targetLineLane(line, now);
    if (lane === "gone") {
      removeTargetLine(line);
      continue;
    }
    line.node.classList.toggle("fading", lane === "fading");
    kept.push(line);
  }
  state.targetLines = kept;
  scheduleTargetLines(now);
}

function scheduleTargetLines(now = stageNow()) {
  if (targetLineTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(targetLineTimer);
    targetLineTimer = null;
  }
  let next = null;
  const fadeMs = TARGET_LINE_FADE_MS * animScale();
  for (const line of state.targetLines || []) {
    const enteredAt = Number(line && line.enteredAt);
    if (!Number.isFinite(enteredAt)) continue;
    for (const at of [enteredAt + TARGET_LINE_HOLD_MS, enteredAt + TARGET_LINE_HOLD_MS + fadeMs]) {
      if (at > now && (next === null || at < next)) next = at;
    }
  }
  if (next === null) return;
  targetLineTimer = window.setTimeout(() => {
    targetLineTimer = null;
    renderTargetLines(stageNow());
  }, Math.max(0, next - now));
}

/** 清空全部目标线（换会话 / 测试收尾）：节点与计时器一起撤掉，不留幽灵。 */
function clearTargetLines() {
  if (targetLineTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(targetLineTimer);
    targetLineTimer = null;
  }
  for (const line of state.targetLines || []) removeTargetLine(line);
  state.targetLines = [];
}

/** 使用牌指定目标：从发动者武将块向每个目标画一条线（D8.1）。
 *
 * 跳过发动者自己与已阵亡座位；`targets` 为空（桃 / 无中生有 / 装备牌）时一条都不画。
 * 端点只在这里读一次布局（`getBoundingClientRect`），之后都读 SVG 属性。
 *
 * `opts.kind`（票 12）= `target`（这张牌的目标，实线）/ `designation`（借刀的附带指定
 * A→B，虚线）。两种线各调一次这个函数、各是自己的 `<g>`，不合并、不去重。
 */
function drawTargetLines(actor, targets, opts = {}) {
  const kind = opts && typeof opts.kind === "string" && opts.kind ? opts.kind : "target";
  const now = opts && Number.isFinite(Number(opts.now)) ? Number(opts.now) : stageNow();
  const shell = $("table-shell");
  const layer = $("t-target-lines");
  if (!shell || !layer || actor === null || actor === undefined) return [];
  const fromNode = heroBlockFor(actor);
  if (!fromNode) return [];
  const shellRect = rectOf(shell);
  const designUnit = designUnitOf(shell);
  const from = centerInShell(fromNode, shellRect);
  const drawn = [];
  for (const target of targets || []) {
    if (target === null || target === undefined) continue;
    if (Number(target) === Number(actor)) continue;
    if (!seatAlive(target)) continue;
    const toNode = heroBlockFor(target);
    if (!toNode) continue;
    const to = centerInShell(toNode, shellRect);
    const node = targetLineNode(from, to, target, actor, designUnit, kind);
    layer.appendChild(node);
    const line = {
      from: Number(actor),
      to: Number(target),
      kind,
      node,
      enteredAt: Number(now) || 0,
    };
    state.targetLines.push(line);
    drawn.push(line);
  }
  scheduleTargetLines(now);
  return drawn;
}

/* ------------------------------------------------------------------ 行动者高亮 / 体力闪 */

/** 决策点的行动者：座位描边 0.5s（类住 DOM，时长住 CSS；到点摘类）。 */
function markActing(seat) {
  if (seat === null || seat === undefined) return;
  const node = seatNodeFor(seat);
  if (!node) return;
  actingState = { seat: Number(seat), until: stageNow() + ACTING_HIGHLIGHT_MS * animScale() };
  // 连续两个决策点：先摘类、读一次布局强制重算，再挂回去——CSS 动画才会重新起跑。
  // 读 `offsetWidth` 在烟测垫片里是 `undefined`（没有布局），不会抛错。
  node.classList.remove("acting");
  if (typeof node.offsetWidth === "number") void node.offsetWidth;
  node.classList.add("acting");
  if (actingTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(actingTimer);
    actingTimer = null;
  }
  actingTimer = window.setTimeout(() => {
    actingTimer = null;
    const current = actingState ? seatNodeFor(actingState.seat) : null;
    if (current) current.classList.remove("acting");
    actingState = null;
  }, Math.max(0, ACTING_HIGHLIGHT_MS * animScale()));
}

function clearHpFlashClasses(block) {
  block.classList.remove("hp-flash", "hp-flash-down", "hp-flash-up");
}

/** 体力变化：武将块闪 0.4s，掉血红 / 回复绿（`after` 与 `before` 都来自记录）。 */
function flashHeroHp(seat, before, after) {
  const from = Number(before);
  const to = Number(after);
  if (!Number.isFinite(from) || !Number.isFinite(to) || from === to) return;
  const direction = to < from ? "down" : "up";
  const block = heroBlockFor(seat);
  if (!block) return;
  const key = String(seat);
  const previous = hpFlashes.get(key);
  if (previous && previous.timer !== null) {
    if (window.clearTimeout) window.clearTimeout(previous.timer);
  }
  clearHpFlashClasses(block);
  block.classList.add("hp-flash", direction === "down" ? "hp-flash-down" : "hp-flash-up");
  const timer = window.setTimeout(() => {
    hpFlashes.delete(key);
    const current = heroBlockFor(seat);
    if (current) clearHpFlashClasses(current);
  }, Math.max(0, HP_FLASH_MS * animScale()));
  hpFlashes.set(key, { direction, timer });
}

/* ------------------------------------------------------------ 白光（U3-04 / D9） */

/** 白光：武将块扫过一道白光 0.6s；粗 8 / 细 3，细带晚 0.12s（CSS 的伪元素）。
 *
 * 这里只负责挂 / 摘 `.skill-sweep` 类（可断言的读法）；几何与时长住在 CSS。同一武将块
 * 连续发动时先摘类、强制一次重排，再挂回去——CSS 动画才会重新起跑。
 */
function flashSkillSweep(seat, now = stageNow()) {
  const block = heroBlockFor(seat);
  if (!block) return;
  const key = String(seat);
  const previous = skillSweeps.get(key);
  if (previous && previous.timer !== null && window.clearTimeout) {
    window.clearTimeout(previous.timer);
  }
  block.classList.remove("skill-sweep");
  if (typeof block.offsetWidth === "number") void block.offsetWidth;
  block.classList.add("skill-sweep");
  // 细带晚 0.12s 起跑，故类的寿命要把这段错开算进去（否则会在细带播完前摘掉）。
  const duration = (SKILL_SWEEP_MS + SKILL_SWEEP_STAGGER_MS) * animScale();
  const timer = window.setTimeout(() => {
    skillSweeps.delete(key);
    const current = heroBlockFor(seat);
    if (current) current.classList.remove("skill-sweep");
  }, Math.max(0, duration));
  skillSweeps.set(key, { until: now + duration, timer });
}

/** 一个座位的**武将显示名**（技能语音的查表键）：`snapshot.players[].hero_name`。
 *
 * 与 `table.js:stageHeroNameOf` 是同一个读取口（读 `tableViewForRender()`——回放期是逐事件
 * 派生的 live view），但这里不依赖 table.js：缺件（只加载了 effects.js 的探针）时返回空串、
 * 静默不播（`typeof` 守卫与 `damageFx*` 同一口径）。
 */
function heroNameForSeat(seat) {
  const view = typeof tableViewForRender === "function" ? tableViewForRender() : null;
  const snapshot = view && view.snapshot;
  const player = ((snapshot && snapshot.players) || []).find(
    (item) => Number(item.seat) === Number(seat),
  );
  return (player && typeof player.hero_name === "string") ? player.hero_name : "";
}

/** 技能语音：一条事件一句台词（`sfx-skill-voice.js`，票 04）。**不是**墨字的一部分——
 *  `ink: false` 只关亮字 / 白光 / 目标线，语音照播（spec §4 的 `ink` 轴）。
 *
 * 查表键 = 武将显示名 + **事件里的技能中文名**（索引按显示名建，不是引擎 skill_id）。
 * 缺模块 / 缺武将名 / 缺技能名 ⇒ 静默（模块自己也不抛错）。 */
function playSkillVoice(event, seat, name) {
  const voice = window.SgsSkillVoice;
  if (!voice || typeof voice.play !== "function" || !name) return null;
  /* 借来的技能按**原主**查表：左慈【化身】借关羽【武圣】，素材在 `关羽/…/voice/武圣/`，
   * 而座位上站的是左慈——用座位武将去查必然查不到（用户 2026-12-04 报障）。
   * `event.hero` 是服务端从 `skill_id` 的命名空间解析出来的原主；装备 / 遗物 / 合成键没有
   * 原主，这时才回退到"座位上的武将"。 */
  const owner =
    typeof event.hero === "string" && event.hero ? event.hero : heroNameForSeat(seat);
  if (!owner) return null;
  return voice.play({ seat, hero: owner, skill: name, variant: event.variant });
}

/** 一条 `skill_events` 的演出：飘技能名 + 白光；只有 `targets` 非空才画线（D9 / D8.2）。
 *
 * 制衡 / 贯石斧 / 青龙偃月刀 / 寒冰剑这类没有指定目标的发动只飘名 + 白光；使用牌不产
 * `skill_events`（转化技最终走 UseCard，记录流里没有"技能发动"这条事实）。
 *
 * `event.ink === false`（票 04 / spec §4）：**不亮字、不白光、不画目标线**，语音照播。
 * 今天引擎恒为亮（`ink` 缺省），这一位留给以后策展——所以判据是 `!== false`，不是真值。
 */
function playSkillEvent(event, now = stageNow()) {
  if (!event) return;
  if (event.seat === null || event.seat === undefined) return;
  const seat = Number(event.seat);
  if (!Number.isFinite(seat)) return;
  const name = String(event.name || "").trim();
  const ink = event.ink !== false;
  /* 技能名不住飘字了：墨字由 `skill-ink-fx.js` 自己排播（`typeof` 守卫是为了
   * "只加载了 effects.js 的探针"不炸——与 `damageFx*` 同一口径）。 */
  if (ink && typeof skillInkFxPlay === "function") skillInkFxPlay(event);
  if (ink) flashSkillSweep(seat, now);
  const targets = ink && Array.isArray(event.targets) ? event.targets : [];
  if (targets.length) drawTargetLines(seat, targets, { now });
  playSkillVoice(event, seat, name);
}

/** 把 `seq` 及之前的技能发动事件放出来（按记录流顺序）。
 *
 * `state.skillEvents` 是随视图下发的**待触发**队列：回放走到某条记录的 `seq` 才演出，
 * 于是技能名 / 白光 / 线在发动那一步出现，而不是响应一到就全部同时出现（D15）。
 * `seq = Infinity` = 没有回放（纯刷新）或回放收尾：立即触发。
 *
 * **同窗合并**（票 06 / R5-⑤）：同一 `(skill_id, seat)` 在 :data:`SKILL_EVENT_MERGE_MS`
 * 内只演第一条。它是**去重**，不是节流——窗口外照常演，也不改变"该不该公告"的语义。
 * `now` 可注入（烟测用 `㉿FX-01` 把墙钟停在窗口内外两侧）。
 *
 * **合并只丢画面、不丢声音**（bug-batch 2026q5 票 10 / R11 / 用户 Q8）：同窗内的第二条
 * 跳过墨字 / 白光 / 线，**语音照播**（"墨字保持 120ms 同窗合并、语音逐张"）。此前整条
 * `continue` 把语音一起丢了，智迟"每次取消都有字"就变成"每次取消都有字，但只有第一张有
 * 声"——实测口径的偏差，按用户原文改。
 */
function fireSkillEventsThrough(seq = Infinity, now = stageNow()) {
  const events = state.skillEvents || [];
  if (!events.length) return;
  const threshold = seq === null || seq === undefined ? Infinity : Number(seq);
  const due = [];
  const kept = [];
  for (const event of events) {
    const eventSeq = Number(event && event.seq);
    if (!Number.isFinite(eventSeq) || eventSeq <= threshold) due.push(event);
    else kept.push(event);
  }
  if (!due.length) return;
  state.skillEvents = kept;
  const at = Number(now) || 0;
  for (const event of due) {
    const key = skillEventMergeKey(event);
    if (key !== null) {
      const previous = skillEventPlayedAt.get(key);
      if (previous !== undefined && at - previous < SKILL_EVENT_MERGE_MS) {
        // 同窗：画面丢、语音留。`event.ink === false` 是既有的"只关亮字 / 白光 / 线、
        // 语音照播"轴（票 04 / spec §4）——同窗那一档借它，不新造第二个开关。
        playSkillEvent({ ...event, ink: false }, at);
        continue;
      }
      skillEventPlayedAt.set(key, at);
    }
    playSkillEvent(event, at);
  }
}

/** 同窗合并的键：`skill_id` + 座位（缺 `skill_id` 时退回中文名，两者都没有就键为 `null`）。 */
function skillEventMergeKey(event) {
  if (!event) return null;
  const seat = Number(event.seat);
  if (!Number.isFinite(seat)) return null;
  const skill = String(event.skill_id || event.name || "").trim();
  if (!skill) return null;
  return `${skill}\u0000${seat}`;
}

/** 座位 / 武将块在 commit 时会被重建：按仍在播的状态补类（0.5s / 0.4s 不被一次重绘截断）。
 *
 * 目标线不重建，但换会话 / 重绘时也顺手收一次寿命（判定仍只走 :func:`targetLineLane`）：
 * 这样断线重连后画半截的线不会跨过整批 commit 留在桌上。
 */
function syncTransientEffects() {
  renderTargetLines(stageNow());
  if (actingState && stageNow() < actingState.until) {
    const node = seatNodeFor(actingState.seat);
    if (node) node.classList.add("acting");
  }
  for (const [seat, entry] of hpFlashes) {
    const block = heroBlockFor(seat);
    if (!block) continue;
    block.classList.add("hp-flash", entry.direction === "down" ? "hp-flash-down" : "hp-flash-up");
  }
  for (const [seat, entry] of skillSweeps) {
    if (stageNow() >= entry.until) continue;
    const block = heroBlockFor(seat);
    if (block && !block.classList.contains("skill-sweep")) block.classList.add("skill-sweep");
  }
  // damage-fx 票 09：这里**不再**顺手调伤害层的 `damageDropStalePlays()`（那是「动效 → 伤害」
  // 的反向钩子，会把两份文件重新绑在一起）。同一句话现在由重绘的调用方说：
  // `table.js:renderTable` 在本函数之后显式调它。
}

/** 换会话 / 测试收尾：撤掉目标线、行动者描边、体力闪、技能名与白光，不给下一局留残影。 */
function clearTransientEffects() {
  clearTargetLines();
  if (actingTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(actingTimer);
    actingTimer = null;
  }
  actingState = null;
  for (const [seat, entry] of hpFlashes) {
    if (entry.timer !== null && window.clearTimeout) window.clearTimeout(entry.timer);
    const block = heroBlockFor(seat);
    if (block) clearHpFlashClasses(block);
  }
  hpFlashes.clear();
  for (const [seat, entry] of skillSweeps) {
    if (entry.timer !== null && window.clearTimeout) window.clearTimeout(entry.timer);
    const block = heroBlockFor(seat);
    if (block) block.classList.remove("skill-sweep");
  }
  skillSweeps.clear();
  // 换会话后上一批的待触发事件不属于新局（换会话的清空同时写在 applyView 里，这里兜底）。
  state.skillEvents = [];
  // 同窗合并的记账也属于上一局：不清会让新局第一秒内的同键公告被误吞掉。
  skillEventPlayedAt.clear();
  // damage-fx 票 09：伤害队列与覆盖层不在这里收——`session.js:commitView` 在本函数之后显式
  // 调 `damage-fx.js` 的 `clearDamageFx()` 并清 `state.damageEvents`（本文件不再认识那一层）。
  for (const seatNode of seatNodes()) {
    seatNode.classList.remove("acting");
    const block = descendantWithClass(seatNode, "hero-block");
    if (block) {
      clearHpFlashClasses(block);
      block.classList.remove("skill-sweep");
    }
  }
  // 自己的武将块走稳定 id（烟测垫片不建静态 HTML 的父子树；真页面里两条路同一节点）。
  const selfBlock = $("t-self-hero");
  if (selfBlock) {
    clearHpFlashClasses(selfBlock);
    selfBlock.classList.remove("skill-sweep");
  }
}

/** 事件回放的一步对「演出」的贡献（牌桌专属；回放页不走这里，D14）。
 *
 * - `action` 记录 = 决策点：高亮应答者（应答者来自它前面的 query 记录）；
 * - `USE_DESIGNATE_TARGET` = 决策点 + 画出整份目标表；`designations` 非空（借刀，票 12）
 *   再从**持刀者**画一条虚线到使用者一并指定的 Bn——两条线各自一个 `<g>`，不合并；
 * - `hp_change` = 武将块闪红 / 绿；
 * - 其余（含全部结算类时机）**什么也不做**：结算期的 `actor` 常是目标，高亮会误导（D13）。
 */
function applyRecordEffects(record, querySeat) {
  if (!record) return;
  if (record.kind === "action") {
    markActing(querySeat);
    return;
  }
  if (record.kind === "delta" && record.delta_type === "hp_change") {
    flashHeroHp(record.seat, record.before, record.after);
    return;
  }
  if (record.kind !== "timing" || record.timing !== "USE_DESIGNATE_TARGET") return;
  markActing(record.actor);
  drawTargetLines(record.actor, record.targets || []);
  const designations = record.designations || [];
  const holder = (record.targets || [])[0];
  if (designations.length && holder !== undefined && holder !== null) {
    drawTargetLines(holder, designations, { kind: "designation" });
  }
}

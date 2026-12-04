/* SGS 前端 · 伤害演出的**排播 + 座位几何 + 画布生命周期**（damage-fx 票 05 / 06，
 * 票 09 从 `effects.js` 抽出；damage-fx-natures 票 01 接进**属性家族**）：队列 → 排播闸门
 * → 开演 → 每帧合成 → 到点摘层。
 *
 * 为什么单独一份（票 09 的切口）：这一段原本是 `effects.js` 的尾巴（~590 行），与动效层
 * **双向耦合**，所以票 08 先搬走音效、这一票再搬排播——拆完 `effects.js` 只剩动效层。
 *
 * **依赖方向单向：本文件 → `effects.js`**。只借四个"读真实布局"的小工具，且都在**调用时**
 * 解析（`index.html` 里本文件排在 `effects.js` 之后）：
 *
 *   rectOf / heroBlockFor / descendantWithClass   → effects.js（渲染层的小工具，非纯函数）
 *   stageNow                                      → session.js（唯一的时钟读口）
 *
 * 票 07 又往 `session.js` 登记了一条只读判据（文件末尾的 `registerPlaybackHold("damage", …)`）：
 * 3 / 4 档在播时排播侧据此冻住记录流。那是**同一个方向**（本文件调排播侧的口），排播侧仍然
 * 不认识本文件的任何内部结构（不读 `damagePlays`、不认档位号）。
 *
 * **反方向零调用**——两个钩子都挪到了调用方（票 09 的解耦，不是本文件自己收的）：
 *
 *   table.js:renderTable  → damageDropStalePlays()   重绘后按矩形判"版式变没变"
 *   session.js:commitView → clearDamageFx()          换局清场（另清 state.damageEvents）
 *
 * 音效那侧同样单向：本文件在四个点调 `sfx-ui.js`（开演 / 收尾 / 每帧 / 清场），它只接
 * `play` 对象，不读这里的在播表。
 *
 * **属性家族**（damage-fx-natures 票 01 雷电、票 03 火焰）：`event.nature` 穿透到 `plan` /
 * `play`，是下游**唯一**判据——`damageFxRendererFor(nature)` 选画面模块，
 * `damageFxTiming(nature, variant)` 选 `anim.ini` 的字段表，`sfx-ui.js` 按 `play.nature`
 * 选音效模块。查表只此一处。
 *
 * 硬口径（spec §演出口径）：**轻演出**（1 / 2 档）相邻开演错开 120ms、同时在播上限 =
 * **该属性自己的 cap**（`damageFxCapFor(nature)` 是唯一的 cap 口）；**重演出**（>= 3 档，
 * 也就是会暂停回放的那些）**串行且独占牌桌**（票 08：一条播满自己的 `total` 才接下一条，
 * 用户口径"我的演出彻底结束后才继续下一个事件"）；cap 因此是"该家族的**排队**上限"
 * （在播 + 排队，超出丢掉，票 08）；`null` / `undefined` ≡ 无属性；
 * 摘层用 `anim.ini` 的 `total` 定时；无属性 3 / 4 点档的黑白屏闪窗口 = 该档 `strobe`，
 * 属性伤害（火 / 雷）改挂着色子层 `.fx-flash`（**不是** `filter`，见 `damageFxFlashSpec`）。
 */
"use strict";

/* -------------------------------------------------- 伤害演出（damage-fx 票 04；票 01 起按属性分家族） */

/* -------------------------------------------------- 属性 → 伤害演出家族（票 01） */

/** 无属性的规范名（服务端显式声明时用；`null` / 缺字段同样是它）。 */
const DAMAGE_FX_NATURE = "NORMAL";

/** 属性家族 → **唯一**的一张表：画面模块（+ 缺模块时的回落）、整屏效果（灰阶 / 着色闪档）、
 *  能不能播、并发表键名。`renderer` / `fallback` 存的是**全局名**，调用时才解析——`index.html`
 *  里三个画面模块都排在本文件之后，顶层此时还没有 `window.SgsDamageFX` / `SgsThunderFX` /
 *  `SgsFireFX`。
 *  `cap` 是 `anim.ini` 的键名（票 02）：cap 键只在这张表里写一次，读的一侧是
 *  `damageFxCapFor`——一个家族一条并发表，调雷不该顺手改了剑光的行为。 */
const DAMAGE_FX_FAMILIES = {
  [DAMAGE_FX_NATURE]: {
    renderer: "SgsDamageFX", fallback: "SgsDamageFX",
    grayscale: true, flash: null, playable: true,
    cap: "damage_fx_concurrency",
    // 整屏效果窗口的起点取时间轴上的哪个键（缺省 `IMPACT` = 命中）。
    screenAt: "IMPACT",
  },
  THUNDER: {
    // 雷电是**已接**的家族：模块没加载就是部署缺件，**不**回落剑光（spec §2 的 fail-open
    // 只给"其它未知"）；`startDamagePlay` 拿不到模块就不播，事件仍被消费。
    renderer: "SgsThunderFX", fallback: null,
    grayscale: false, flash: "fx-flash-thunder", playable: true,
    cap: "damage_fx_thunder_concurrency",
    // 雷的整屏闪就是**劈下来的那一下**（`IMPACT` = 雷光命中）。
    screenAt: "IMPACT",
  },
  FIRE: {
    // 火焰与雷电同姿态：`SgsFireFX` 是它唯一的画面模块，缺件就不播（回落剑光会把一次
    // 火杀演成无属性剑光，比不演更误导）。整屏闪同理走暖白着色子层。
    renderer: "SgsFireFX", fallback: null,
    grayscale: false, flash: "fx-flash-fire", playable: true,
    cap: "damage_fx_fire_concurrency",
    // 火的暖白闪对准**爆炸**：3 档 `BLAST` = 爆燃、4 档 = 天陨命中（`BLAST` 在火的时间轴
    // 上是"最后一支箭钉住 → 爆炸"那一段的起点）。第一支箭命中就闪会让人以为伤害结算完了
    // ——用户 2026-11-11 实机反馈，3 / 4 档同一条。
    screenAt: "BLAST",
  },
};

/** 属性归一成**演出家族**：`NORMAL` / `THUNDER` / `FIRE`。
 *
 * `null` / `undefined`（牌面没声明）与显式 `"NORMAL"` 都是无属性；未登记的属性按
 * spec §2 **fail-open** 回落无属性（宁可演成剑光，也不要让一次伤害在牌桌上凭空消失）。
 * 这一个函数是"哪个家族"的唯一判据——画面分派、字段表、着色闪、音效都从它派生。
 */
function damageFxNatureKind(nature) {
  if (nature === "THUNDER") return "THUNDER";
  if (nature === "FIRE") return "FIRE";
  return DAMAGE_FX_NATURE;
}

/** 属性 → 本家族的那一行（未登记属性 fail-open 回落无属性）。 */
function damageFxFamilyFor(nature) {
  return DAMAGE_FX_FAMILIES[damageFxNatureKind(nature)] || DAMAGE_FX_FAMILIES[DAMAGE_FX_NATURE];
}

/** 属性 → 画面模块（**分派查表只许写在这一处**，票面 §2）。
 *
 * - `THUNDER` → `SgsThunderFX`（票 01 落地）；
 * - `FIRE` → `SgsFireFX`（票 03 落地）；
 * - `NORMAL` / 未登记 → `SgsDamageFX`。
 *
 * 缺模块时：未登记属性回落剑光（fail-open）；**已接的雷 / 火缺件就不播**
 * （`fallback: null`，见家族表）——spec §2 的 fail-open 只给"其它未知"。
 */
function damageFxRendererFor(nature) {
  const family = damageFxFamilyFor(nature);
  return window[family.renderer] || (family.fallback ? window[family.fallback] : null) || null;
}

/** 一档演出要读的字段名；键名 = `<模块的 TIMING_PREFIX><档>_<字段>`（见 `anim.ini`）。
 *
 * **字段名名单不在这份文件里维护**：真源是各画面模块的 `DEFAULT_TIMING`，它导出
 * `TIMING_FIELDS`（由那张表的键生成）。剑光是 `total / flight / impact / fade / strobe /
 * split`，雷电与火焰都是 `total / flight / impact / fade / strobe / flash`——由模块自己说。
 *
 * **调用时取**：`index.html` 里三个画面模块都排在 `damage-fx.js` **之后**，文件顶层此时
 * 还没有 `SgsDamageFX` / `SgsThunderFX` / `SgsFireFX`；本函数是播放器运行时调的，那时都在。
 */
function damageFxTimingFields(nature) {
  const api = damageFxRendererFor(nature);
  return (api && api.TIMING_FIELDS) || [];
}

/** 从生效中的 `anim.ini` 表取**某一档**的时长（毫秒），原样交给画面模块的 `create()`。
 *
 * **这里不给兜底值、也不钳制**：内置默认（各模块的 `DEFAULT_TIMING`）与钳制都在画面模块
 * 内部——它是时间轴语义的唯一拥有者，前端这一侧只负责"把用户改的数字搬过去"。
 * 缺键 ⇒ 不放进返回的表 ⇒ 画面模块退默认（`anim.ini` 删一行不该让页面报错）。
 */
function damageFxTiming(nature, variant) {
  const timing = {};
  if (typeof animTiming !== "function") return timing;
  const api = damageFxRendererFor(nature);
  const prefix = (api && api.TIMING_PREFIX) || "damage_fx_";
  const id = Math.max(1, Math.min(4, Math.round(Number(variant) || 1)));
  for (const field of damageFxTimingFields(nature)) {
    const key = `${prefix}${id}_${field}`;
    const value = animTiming(key);
    if (value !== undefined && value !== null && Number.isFinite(Number(value))) {
      timing[key] = Number(value);
    }
  }
  return timing;
}

/* ------------------------------------ 伤害演出（damage-fx 票 05）：排播 + 座位映射 */

/** **轻演出**（1 / 2 档）之间相邻开演的错开（spec §演出口径）。
 *
 * 票 08 起它只服务轻演出：3 / 4 档是**串行**的（一条彻底播完才接下一条，不再错开——错开
 * 会让八道雷叠在一起，而串行的窗口本来就要整段冻住回放）。 */
const DAMAGE_FX_STAGGER_MS = 120;
/** 并发上限的**缺省**值（票 02：生效值按属性读 `anim.ini` 的并发表；缺键 / 非数字时回退到它）。 */
const DAMAGE_FX_CONCURRENCY = 3;
/** 并发表的钳制范围（spec §多目标：1–8）：`0` / 负数 → 1，`> 8` → 8。 */
const DAMAGE_FX_CAP_MIN = 1;
const DAMAGE_FX_CAP_MAX = 8;

/** 这一条伤害该不该演：家族表里 `playable` 为 false 的才挡（票 03 起三个家族全开）。
 *
 * `null` / `undefined` / `"NORMAL"` / 未登记属性一律视同无属性。
 *
 * **`null` / 缺字段 = 无属性**，三层文档同一句话：
 * - `game.py:note_damage`：「`None` = 牌面没声明，**等同无属性**」；
 * - `projection.py:damage_events_after`：「缺声明（拼点类帧）保持 `None`，与"无属性"同义」；
 * - `active.py:_quhu_burn`：「造成 1 点伤害（无渠道牌、无属性）」并显式写 `"nature": None`。
 */
function damageFxNaturePlayable(nature) {
  return damageFxFamilyFor(nature).playable !== false;
}

/** 某属性自己的同时在播上限（spec §多目标：1–8，缺省 3）。
 *
 * 票 02：读 `anim.ini` 的并发表——无属性 `damage_fx_concurrency`、雷 / 火各自那条（键名只在
 * `DAMAGE_FX_FAMILIES` 里写一次）。**这是唯一的 cap 口**：排播闸门、槽位与 `sfx-ui.js` 的
 * 声道池长度都读它。
 *
 * 钳制在**读者侧**（照 `fx-core.js:gameTiming` 的姿态：`animTiming` 只搬数字，不给兜底也不
 * 钳）：缺键 / 非数字 → 缺省 3；`0` 或负数 → 1；`> 8` → 8；小数取整（cap 是**条数**，1~8
 * 是整数档；`2.6` ⇒ 3）。**调用时才解析**——`anim.ini` 的加载是异步的，顶层读只会读到空表。
 */
function damageFxCapFor(nature) {
  const key = damageFxFamilyFor(nature).cap;
  const raw = typeof animTiming === "function" && key ? Number(animTiming(key)) : Number.NaN;
  const cap = Number.isFinite(raw) ? Math.round(raw) : DAMAGE_FX_CONCURRENCY;
  return Math.max(DAMAGE_FX_CAP_MIN, Math.min(DAMAGE_FX_CAP_MAX, cap));
}

/** 档位封顶：`amount ≥ 5` 按 4 档演——档位只决定强度，数字照旧是服务端给的真实值。 */
const DAMAGE_FX_MAX_VARIANT = 4;

/** `amount` → **档位**（1..4，取整、非法按 1、封顶 4）。**唯一的换算处**：开演（`damageFxPlanFor`）、
 *  排播闸门（判"重演出"）、暂停判据（判要不要冻回放）都读它——三处各写一遍就会漂。 */
function damageFxVariantOf(amount) {
  const rounded = Math.round(Number(amount));
  const damage = Number.isFinite(rounded) && rounded > 0 ? rounded : 1;
  return Math.max(1, Math.min(DAMAGE_FX_MAX_VARIANT, damage));
}

/** 会**暂停回放**的最低档（damage-fx-natures 票 07）：3 / 4 档 1.85 / 2.1s 的窗口里，回放
 *  继续逐条重绘全表会和演出抢主线程；1 / 2 档窗口只有 1.5 / 1.65s，普通伤害（摸牌挨一刀）
 *  被冻住观感更差，用户也只要"3、4+"。
 *
 *  这是**伤害家族**的口径。以后要冻住记录流的别的演出（回复体力 3 档等）**不是**改这个数，
 *  而是在它自己的脚本里 `registerPlaybackHold(...)` 另登记一条判据——排播侧只认"有没有人
 *  要求暂停"，不认来源。 */
const DAMAGE_FX_HOLD_MIN_VARIANT = 3;

/** 没有来源（`source == null`，判定类伤害）时剑光从画面左侧外这么远处飞进来（CSS px）。 */
const DAMAGE_FX_OFFSTAGE_UNITS = 200;

/** 3 / 4 点档的黑白屏闪（票 05 R2）：canvas 的 `saturation` 合成管不到下层 DOM，正解是
 *  给**表壳**挂 CSS 滤镜（派发者指定做法）。窗口 = 该档 `strobe` 的时长。 */
const DAMAGE_FX_GRAYSCALE = "grayscale(1) contrast(1.08)";

/** 待开演的事件（已到 seq、还没轮到）。**不跨批攒**：换局 / 换批 / 版式变了都清。 */
let damageQueue = [];

/** 正在播的演出：`[{seq, variant, amount, fx, canvas, slot, plan, startedAt, duration, timer}]`。 */
const damagePlays = [];

/** 层里那**一张**可见 canvas（跨演出复用；闲置时摘掉，于是层是空的）。 */
let damageCanvas = null;

/** 舞台离屏画布池：一张离屏舞台对应一个在播槽位（槽号取最小空闲槽），池长随在播数
 *  **自然增长**——票 02 起不再假定"最多 3 张"（三族 cap 之和才是上限，1~8 × 3）。
 *  按需建一次、跨演出复用；**不是**每来一次伤害就新建一张（票 05 §2：一个层里复用 canvas）。 */
const damageStagePool = [];

/** 正在黑白屏闪窗口里的演出（可能多条重叠）；非空 ⇒ 表壳挂 `filter`。**只挂无属性**：
 *  火 / 雷的整屏闪走 `damageFlashPlays` 的着色子层，两者互斥（spec §整屏效果）。 */
const damageGrayPlays = new Set();
let damageGrayOn = false;

/** 正在**着色闪**窗口里的属性伤害（雷 = 冷白、火 = 暖白）；非空 ⇒ 表壳里挂一个 `.fx-flash`
 *  绝对定位子层。**不是** `filter`：`filter` 会在表壳上建 containing block，把两个
 *  `position: fixed` 的子孙重新锚定（见 `damageGrayscaleSync` 的注记）。 */
const damageFlashPlays = new Set();
/** 那个子层（惰性建、窗口空时摘掉；跨窗口复用不划算——摘掉更符合"窗口结束被移除"）。 */
let damageFlashNode = null;

let damageStaggerTimer = null;
let damageFrame = null;
let damageNextStartAt = 0;
/** 累计开演次数（只增；写在层的 `data-damage-fx-plays` 上，实机 / 烟测都读得懂）。 */
let damageStartedCount = 0;

/** 覆盖层节点（`index.html` 的 `#t-damage-fx`）；没有它（回放页 / 首屏）就什么都不做。 */
function damageFxLayer() {
  const layer = $("t-damage-fx");
  return layer && layer.classList ? layer : null;
}

/** 演出画布的分辨率上限：牌桌是 1920 设计单位撑满屏。
 *
 * 用户 2026-12-04 第四轮（"演出动效就卡，把帧率和纹理降低试试"）：**1.5 → 1.25**。
 * 这一层是**全屏**画布，像素数按 dpr² 涨（1.5² = 2.25 倍，1.25² ≈ 1.56 倍）——降一档
 * 就省掉约 30% 的每帧填充，而刀光是柔边，1.25 倍下看不出区别。 */
function damageFxDpr() {
  const ratio = Number(window.devicePixelRatio);
  return Number.isFinite(ratio) && ratio > 0 ? Math.min(1.25, ratio) : 1;
}

/** 覆盖层的目标画布尺寸（CSS px）。牌桌档按它建画布、内部 1:1 合成——**不再**
 *  "1920 舞台画完再整块缩小"（票 05 R2：那次 ~3 倍降采样会把 2px 的刀痕抹成灰铅笔线）。 */
function damageFxView(layerRect) {
  return {
    width: Math.max(1, Math.round(Number(layerRect && layerRect.width) || 0)),
    height: Math.max(1, Math.round(Number(layerRect && layerRect.height) || 0)),
  };
}

/** 一张武将块 → **覆盖层坐标**里的矩形（CSS px；量一次 `getBoundingClientRect()`，
 *  不拿 `--dsu` 手算）。牌桌档的坐标系就是覆盖层的 CSS 像素，故这里不做任何比例换算。 */
function damageFxBoxOf(node, layerRect) {
  const rect = rectOf(node);
  const left = Number(rect.left) || 0;
  const top = Number(rect.top) || 0;
  const width = Number(rect.width) || 0;
  const height = Number(rect.height) || 0;
  return {
    cx: left - (Number(layerRect.left) || 0) + width / 2,
    cy: top - (Number(layerRect.top) || 0) + height / 2,
    w: width,
    h: height,
  };
}

/** 中剑方武将块里的**体力条节点**：自己的座位取 `index.html` 的常驻节点 `#t-self-hp`
 *  （烟测垫片不建静态父子树，只能按 id 取），对手的由 `seat-view.js:hpBarNode` 建
 *  `.hp-bar`；都量不到 ⇒ `null`。回退次序只在这里写一次——两个 keep-out 判据共用它。 */
function damageFxHpBar(block, seat) {
  if (!block) return null;
  const selfSeat = state.view && state.view.snapshot ? state.view.snapshot.seat : null;
  let bar = null;
  if (selfSeat !== null && selfSeat !== undefined && Number(seat) === Number(selfSeat)) {
    bar = $("t-self-hp");
  }
  if (!bar) bar = descendantWithClass(block, "hp-bar");
  return bar || null;
}

/** 中剑方武将块里**体力条**的下沿（相对武将块左上角的 CSS px）：飘字不许压到它。
 *
 * 票 05 R4：判据不走"牌高百分之几"——真机上武将块的头部带（势力印 + 将名 + 内奸徽）本身
 * 就占 25%，体力条在**它下面**（实测下沿 34.7%~42.3% 牌高），百分比判据会落在头部带中间。
 * 体力条节点取 :func:`damageFxHpBar`；量不到（没有体力条 / 垫片没有布局）⇒ 返回 `null`，
 * 交给 fx-core 的兜底比例。
 */
function damageFxNumberKeepOut(block, seat) {
  const bar = damageFxHpBar(block, seat);
  if (!bar) return null;
  const barRect = rectOf(bar);
  const blockRect = rectOf(block);
  const blockHeight = Number(blockRect.height) || 0;
  const barHeight = Number(barRect.height) || 0;
  if (!(blockHeight > 0) || !(barHeight > 0)) return null;
  const bottom = (Number(barRect.bottom) || 0) - (Number(blockRect.top) || 0);
  return Number.isFinite(bottom) ? bottom : null;
}

/** 中剑方武将块里**体力条所在的不透明带**的上沿（相对块左上角，CSS px）；体力条不在带里
 *  ⇒ `null`（旧版式 / 量不到）。
 *
 *  hero-portraits 票 03 把体力条搬进**下边框带**（`.hb-bottom`，不透明纸色 + 一像素描线）。
 *  带子不透明，而演出层画在牌桌**之上**——压进带里的飘字不是被盖住，而是**盖住体力读数**；
 *  硬线再往下的那点余量（条下沿 → 块底）也放不下一个包围盒。所以「飘字放在体力区下方」
 *  这条旧口径在带里不再成立：画面模块改用**带的上沿**当"上方放置"的边界
 *  （`numberKeepOutTop`），起飘那一刻的包围盒也不许压进带里。
 *
 *  判据与 :func:`damageFxNumberKeepOut` 同源（同一个体力条节点，取法在
 *  :func:`damageFxHpBar`），只是多走一步 `parentNode` 找带；体力条直接挂在块里
 *  （票 03 之前的版式）⇒ `null`，fx-core 保持原口径（逐字节不变）。
 */
function damageFxNumberKeepOutTop(block, seat) {
  const bar = damageFxHpBar(block, seat);
  if (!bar) return null;
  let band = bar.parentNode;
  while (band && band !== block && !nodeHasClass(band, "hb-bottom")) band = band.parentNode;
  if (!band || band === block) return null;
  const bandRect = rectOf(band);
  const blockRect = rectOf(block);
  const blockHeight = Number(blockRect.height) || 0;
  const bandHeight = Number(bandRect.height) || 0;
  if (!(blockHeight > 0) || !(bandHeight > 0)) return null;
  const top = (Number(bandRect.top) || 0) - (Number(blockRect.top) || 0);
  if (!(top > 0) || top >= blockHeight) return null;
  return Number.isFinite(top) ? top : null;
}

/** 座位矩形的可比较读法：版式是否变过（演出还锚得准不准）由它判。 */
function damageFxBoxKey(box) {
  return [box.cx, box.cy, box.w, box.h]
    .map((value) => Math.round(Number(value) || 0))
    .join(",");
}

/** 一条伤害事件 → 开演要用的三样：两块座位矩形（舞台坐标）、档位、真实伤害值。
 *
 * - 中剑方量不到（还没渲染 / 已阵亡）⇒ 返回 `null`：宁可不演，也不要演在半空；
 * - `source == null` ⇒ **不猜来源**：剑光从画面左侧外飞进来（票 05 §4）；
 * - `amount ≥ 5` ⇒ 按 4 档演，飘字仍是真实值（档位只管强度）。
 */
function damageFxPlanFor(event) {
  const layer = damageFxLayer();
  if (!layer) return null;
  const target = event && event.target;
  if (target === null || target === undefined) return null;
  const dstBlock = heroBlockFor(target);
  if (!dstBlock) return null;
  const layerRect = rectOf(layer);
  const dst = damageFxBoxOf(dstBlock, layerRect);
  if (!(dst.w > 0) || !(dst.h > 0)) return null;
  const source = event.source === null || event.source === undefined ? null : Number(event.source);
  let src = null;
  let srcSeat = null;   // **量到了**来源武将块的座位号；null = 无来源 / 量不到（画面外进场）
  if (source !== null && Number.isFinite(source)) {
    const srcBlock = heroBlockFor(source);
    if (srcBlock) {
      const box = damageFxBoxOf(srcBlock, layerRect);
      if (box.w > 0 && box.h > 0) {
        src = box;
        srcSeat = source;
      }
    }
  }
  if (!src) {
    // 画面外进场：整块挪到左边外，牌心与中剑方同高——剑光仍然"从外面飞进来"。
    src = {
      cx: -dst.w / 2 - DAMAGE_FX_OFFSTAGE_UNITS,
      cy: dst.cy,
      w: dst.w,
      h: dst.h,
    };
  }
  const amount = Math.round(Number(event.amount));
  const damage = Number.isFinite(amount) && amount > 0 ? amount : 1;
  // `source != null` 与"量到了来源牌"是两件事：前者决定雷走不走天降，后者决定剑光的源锚点。
  const hasSource = source !== null;
  const variant = damageFxVariantOf(damage);
  return {
    src, dst, variant, amount: damage,
    // 票 01：属性穿透的第一站（event → plan）。下游只读 `plan.nature`，不再回头读 `event`。
    nature: event.nature,
    // 版式作废判据要重量的**两张牌**（`damageDropStalePlays` 读它）：`src` 为 null =
    // 无来源 / 画面外进场——那块坐标是按中剑方矩组合成的，与版式无关，故只比中剑方。
    keys: { dst: damageFxBoxKey(dst), src: srcSeat !== null ? damageFxBoxKey(src) : null },
    sourceSeat: srcSeat,
    hasSource,
    // 飘字的硬线：中剑方体力条的下沿（相对武将块左上角；量不到是 null）。
    keepOut: damageFxNumberKeepOut(dstBlock, target),
    // 硬线上方那一条**不透明带**的上沿（票 03：体力条在下边框带里时，起飘盒子也在带上方）。
    keepOutTop: damageFxNumberKeepOutTop(dstBlock, target),
    targetSeat: target,
  };
}

/** 一条伤害交给画面模块的座位舞台（票 01 §3「无来源天降」）。
 *
 * 雷电**没有来源**时传 `src: null`：雷从天而降，而不是沿用剑光"来源整块挪到画面外
 * 200 单位"的合成矩形（那条合成只对"从左侧飞入的剑光"有意义）。其余家族原样交两块
 * 矩形——剑光那条链一个数都不动。
 */
function damageFxStageFor(nature, plan) {
  // 判据是"这次伤害**有没有来源**"（`source === null`），不是"来源牌量没量到"：后者只是
  // 量不到布局，不能把一次有来源的雷改画成天降（spec §无来源伤害）。
  if (damageFxNatureKind(nature) === "THUNDER" && plan.hasSource === false) {
    return { src: null, dst: plan.dst };
  }
  return { src: plan.src, dst: plan.dst };
}

/** 找一个空闲的离屏槽（最小空闲号）。在播上限由排播闸门**按属性**保证，故必有一个空槽；
 *  从 0 往上找，槽位数只由在播条数决定（票 02 起不再假定"最多 3 个"）。
 *
 *  槽号是**跨家族**的唯一号（同屏不能两条演出共用一个离屏舞台），所以一族的演出可能拿到
 *  比**本族** cap 更大的槽号（另一族正占着低位槽）——`sfx-ui.js` 的声道池因此要能按需增长
 *  （`damageSfxStart` 会就地补建，见那份脚本）。 */
function damageFxSlot() {
  const used = new Set(damagePlays.map((play) => play.slot));
  let slot = 0;
  while (used.has(slot)) slot += 1;
  return slot;
}

/** 覆盖层那张唯一的 canvas：按层的大小定尺寸，**复用同一个节点**（票 05 §2）。 */
function damageFxMountCanvas(layer) {
  if (!damageCanvas) damageCanvas = document.createElement("canvas");
  if (damageCanvas.className !== "damage-fx-canvas") damageCanvas.className = "damage-fx-canvas";
  const rect = rectOf(layer);
  const width = Math.max(1, Math.round(Number(rect.width) || 0));
  const height = Math.max(1, Math.round(Number(rect.height) || 0));
  const dpr = damageFxDpr();
  const deviceW = Math.round(width * dpr);
  const deviceH = Math.round(height * dpr);
  // 改尺寸会清空画布，故只在真的变了的时候写（每帧写一次 = 每帧一次全屏清 + 重排）。
  if (damageCanvas.width !== deviceW || damageCanvas.height !== deviceH) {
    damageCanvas.width = deviceW;
    damageCanvas.height = deviceH;
  }
  if (damageCanvas.parentNode !== layer) layer.appendChild(damageCanvas);
  return damageCanvas;
}

/** 层上的可读状态：`data-damage-fx-live` = 正在播几条、`data-damage-fx-plays` = 累计几次、
 *  `data-damage-fx-hold` = 这条演出正要求"暂停回放"吗（`"1"` / 空串，票 07）。
 *
 * 画布像素不可断言（也不该断言），故把"演了几条 / 在播几条"写在节点上——烟测与实机
 * 验收都读它，与技能墨字层 `#t-skill-ink` 的 `data-skill-ink` 同一姿态。
 */
function damageFxMark(layer, play = null) {
  if (!layer || !layer.setAttribute) return;
  layer.setAttribute("data-damage-fx-live", String(damagePlays.length));
  layer.setAttribute("data-damage-fx-plays", String(damageStartedCount));
  // 票 07：这条演出现在要不要冻住记录流（判据与 `session.js` 读的是同一个函数；这里只做
  // 读数，故实机 / 烟测读层上这一个属性就等于读了排播侧的判据）。
  layer.setAttribute("data-damage-fx-hold", damageFxPlaybackHold() ? "1" : "");
  // 最近一条的飘字读数（全部相对中剑方武将块左上角、CSS px）：实机验收在 DevTools 里
  // 直接读这三个数就能判"有没有压到体力条"，不必自己按百分比换算。
  const metrics = play && play.fx ? play.fx.metrics : null;
  if (!metrics) return;
  layer.setAttribute("data-damage-fx-number", metrics.number.toFixed(1));
  layer.setAttribute("data-damage-fx-number-top", metrics.numberBox.top.toFixed(1));
  layer.setAttribute(
    "data-damage-fx-keep-out",
    metrics.keepOut === null || metrics.keepOut === undefined ? "" : metrics.keepOut.toFixed(1),
  );
  // 剑光航线的**起点 x**（相对覆盖层左沿、CSS px）：`source == null` 时整块在画面外，
  // 故 x < 0 —— "从画面外飞入"因此有了几何读法，不再只有代码路径。
  const stage = play && play.fx ? play.fx.stage : null;
  if (!stage) return;
  // 票 01：家族 / 天降分支 / 起笔点（雷的起笔在画面上方，与剑光的"左侧画面外"是两回事）。
  // 这几个读数是**最近一条演出**的：收尾后不擦（`damageFxMark(layer)` 不带 play 就只刷
  // live / plays），实机验收在演出期间读它们。
  layer.setAttribute("data-damage-fx-nature", damageFxNatureKind(play.nature));
  layer.setAttribute("data-damage-fx-sky", stage.sky ? "1" : "");
  if (stage.a) {
    layer.setAttribute("data-damage-fx-bolt-x", Number(stage.a.x).toFixed(1));
    layer.setAttribute("data-damage-fx-bolt-y", Number(stage.a.y).toFixed(1));
    // `sword-x` 是剑光那条链的既有读数：只有"从画面左侧外飞入"的剑光才写（天降不写，
    // 否则验收会把它误读成"剑光又从左边进来了"）。
    layer.setAttribute(
      "data-damage-fx-sword-x",
      stage.sky ? "" : Number(stage.a.x).toFixed(1),
    );
  }
}

/** 属性 → 着色闪的**颜色档**（spec §整屏效果：雷 = 冷白、火 = 暖白）。无属性返回 `null`。
 *
 * 颜色本身住在 `style.css`（`.fx-flash-thunder` / `.fx-flash-fire`）——这份 JS 只选档、
 * 不写色值：一个色值一处真源，烟测读 class、静态测试读 CSS。
 */
function damageFxFlashSpec(nature) {
  const className = damageFxFamilyFor(nature).flash;
  return className ? { className } : null;
}

/** 着色闪子层的同步：有在闪的属性伤害 ⇒ 在表壳里建 / 更新 `.fx-flash`；空了 ⇒ 摘掉。
 *
 * 强度取在闪几条里最大的 `flash`（0..1，缺省 0.6），颜色按先到的那一族定（雷 / 火窗口
 * 重叠的概率极低：两条不同属性的伤害落在同一个 0.16~0.26s 窗口里才会撞上）。
 * 子层的 `z-index`（20）与 `mix-blend-mode: screen` 住在 `style.css`：高于覆盖画布（19）、
 * 低于 `.card-preview`（55），且**不是** `filter`——表壳的 containing block 不能被建出来。
 */
function damageFlashSync() {
  if (!damageFlashPlays.size) {
    if (damageFlashNode && damageFlashNode.parentNode) {
      damageFlashNode.parentNode.removeChild(damageFlashNode);
    }
    damageFlashNode = null;
    return;
  }
  const shell = $("table-shell");
  if (!shell || typeof shell.appendChild !== "function") return;
  let strength = 0;
  let className = "";
  for (const play of damageFlashPlays) {
    const spec = damageFxFlashSpec(play.nature);
    if (!spec) continue;
    if (!className) className = `fx-flash ${spec.className}`;
    const flash = Number(play.flash);
    if (Number.isFinite(flash)) strength = Math.max(strength, Math.max(0, Math.min(1, flash)));
  }
  if (!className) return;
  if (!damageFlashNode) {
    damageFlashNode = document.createElement("div");
    damageFlashNode.setAttribute("aria-hidden", "true");
    shell.appendChild(damageFlashNode);
  }
  damageFlashNode.className = className;
  if (damageFlashNode.style) damageFlashNode.style.opacity = String(strength);
}

function damageFlashPush(play) {
  if (!play || !(play.strobeMs > 0)) return;
  damageFlashPlays.add(play);
  damageFlashSync();
}

function damageFlashPop(play) {
  if (!damageFlashPlays.delete(play)) return;
  damageFlashSync();
}

/** 表壳的灰阶滤镜：非空集合 ⇒ 挂上（3 / 4 点档的"整屏转黑白"，票 05 R2）。
 *
 * 为什么不在画布上做：canvas 的 `saturation` 合成模式只能改**自己那层**的像素，管不到
 * 下面的牌桌 DOM（在透明层上还会得到一张不透明的灰）。正解是给表壳挂 CSS `filter`——
 * 牌桌与演出一起转黑白（票 05 R2 派发者指定做法）。
 *
 * 已知副作用（可接受，窗口只有 0.16 / 0.44 秒）：`filter` 会建 containing block，
 * 表壳里两个 `position: fixed` 的子节点在窗口内改按表壳定位——`#t-anim-note`（平时
 * `hidden`，本来就在左下角）与 `#t-card-preview`（悬停才出现）。两者的位置差都在几 px
 * 量级，且窗口极短；要彻底避免得给它们搬出表壳，不属本票。
 */
function damageGrayscaleSync() {
  const want = damageGrayPlays.size > 0;
  if (want === damageGrayOn) return;
  const shell = $("table-shell");
  if (shell && shell.style) shell.style.filter = want ? DAMAGE_FX_GRAYSCALE : "";
  damageGrayOn = want;
}

function damageGrayscalePush(play) {
  if (!play || !(play.strobeMs > 0)) return;
  damageGrayPlays.add(play);
  damageGrayscaleSync();
}

function damageGrayscalePop(play) {
  if (!damageGrayPlays.delete(play)) return;
  damageGrayscaleSync();
}

/** 一条伤害开演：取离屏槽 → 按属性选画面模块 → `create()`（game 档 + 座位矩形 + 真实值
 *  + bare）→ 定时摘层。
 *
 * 摘层时刻用 `create()` 返回的 `duration`（= `anim.ini` 的 `total`）**定时**，不靠 rAF
 * 自然停、也不用 `draw(t × k)` 压时间：音效是另一条时钟（票 06），两边必须读同一份 timeline。
 *
 * 票 01：`nature` 在 `plan` 里；这里把它写进 `play.nature`——下游（音效 / 着色闪 / 读数）
 * **只读 `play.nature`**，不回头读 `event`。画面模块与字段表都由 `damageFxRendererFor` 派生。
 */
function startDamagePlay(event) {
  const layer = damageFxLayer();
  const plan = damageFxPlanFor(event);
  if (!layer || !plan) return null;
  const nature = plan.nature;
  const family = damageFxFamilyFor(nature);
  const api = damageFxRendererFor(nature);
  if (!api || typeof api.create !== "function") return null;
  const slot = damageFxSlot();
  while (damageStagePool.length <= slot) damageStagePool.push(document.createElement("canvas"));
  const stageCanvas = damageStagePool[slot];
  if (!stageCanvas || typeof stageCanvas.getContext !== "function") return null;
  damageFxMountCanvas(layer);
  const view = damageFxView(rectOf(layer));
  const fx = api.create(stageCanvas, {
    variant: plan.variant,
    profile: "game",
    // 字段表按属性取（剑光 19 键 / 雷电 20 键 / 火焰 20 键），读的是同一份 anim.ini。
    timing: damageFxTiming(nature, plan.variant),
    amount: plan.amount,
    // 雷电无来源时传 `src: null`（天降）；其余家族原样交两块矩形（见 `damageFxStageFor`）。
    stage: damageFxStageFor(nature, plan),
    // 飘字不许压到中剑方的体力条：硬线 = `.hp-bar` 的下沿（票 05 R4，DOM 真值）。
    numberKeepOut: plan.keepOut,
    // 票 03 复核：体力条在下边框带里时（`keepOutTop` 非空），起飘盒子改放到**带的上方**。
    numberKeepOutTop: plan.keepOutTop,
    // 画布按覆盖层的实际尺寸建、内部 1:1 合成（票 05 R2：不再整块缩小）。
    view,
    dpr: damageFxDpr(),
    // 牌桌档**只出特效**：宣纸底 + 样例武将牌一概不画（否则覆盖层不透明、牌桌被盖住，
    // 而且会在真实武将块上叠出参考实现的关羽 / 吕布）。素材库那条链（缺省）不受影响。
    bare: true,
  });
  const timeline = fx.timeline || {};
  const timing = fx.timing || {};
  const impactMs = Math.max(0, Number(timeline.IMPACT) || 0) * 1000;
  /* 整屏效果（灰阶 / 着色闪）的窗口起点：家族表说对准时间轴上的哪个键（缺省 `IMPACT`）。
   * 火是 `BLAST`——3 档的爆燃 / 4 档的天陨命中，**不是**第一支箭命中；读不到这个键
   * （缺件 / 老模块）就退回命中，宁早不丢。 */
  const screenKey = family.screenAt || "IMPACT";
  const screenRaw = Number(timeline[screenKey]);
  const screenMs = Number.isFinite(screenRaw) && screenRaw > 0 ? screenRaw * 1000 : impactMs;
  const strobeMs = Math.max(0, Number(timing.strobe) || 0);
  // 整屏闪的强度（0..1）：属性家族读 `flash`（缺省 **只在缺键时** 才是 0.6——0 是合法的
  // "不闪"），无属性走灰阶、用不到它。
  const flashValue = Number(timing.flash);
  const flash = Number.isFinite(flashValue)
    ? Math.max(0, Math.min(1, flashValue))
    : 0.6;
  const play = {
    seq: Number(event.seq),
    variant: plan.variant,
    amount: plan.amount,
    // 票 01：属性穿透的第二站（plan → play）。下游的**唯一**判据。
    nature,
    plan,
    fx,
    canvas: stageCanvas,
    slot,
    startedAt: stageNow(),
    duration: Math.max(0, Number(fx.duration) || 0) * 1000,
    strobeMs,
    flash,
    timer: null,
    // 整屏闪窗口的两个计时器（灰阶 / 着色共用；家族表决定推哪一只）。
    windowOnTimer: null,
    windowOffTimer: null,
    // 票 06：这条演出占用的音效声道与它那一段的档位参数（`damageSfxStart` 里填）。
    sfxLane: null,
    sfxVoice: null,
  };
  damagePlays.push(play);
  damageStartedCount += 1;
  // 票 06：这一档的声道先起（紧接着下面就要画第一帧、并喂同一个 `seconds`）。开关是关的 /
  // 没解锁 / 没有 `AudioContext` 时 `damageSfxStart` 返回 null，画面照旧。
  damageSfxStart(play);
  play.timer = window.setTimeout(() => finishDamagePlay(play), play.duration);
  damageFxMark(layer, play);
  if (strobeMs > 0) {
    // 屏闪窗口：`screenMs` 起、`strobe` 后收。用定时器而不是逐帧判：垫片 / 掉帧下也准。
    // 家族表决定两件事：窗口**从哪一刻**开始（`screenAt`：剑 / 雷 = 命中，火 = 爆炸），
    // 以及是表壳灰阶（无属性）还是着色子层（火 / 雷）——两者互斥（spec §整屏效果）。
    const pushWindow = family.grayscale ? damageGrayscalePush : damageFlashPush;
    const popWindow = family.grayscale ? damageGrayscalePop : damageFlashPop;
    play.windowOnTimer = window.setTimeout(() => {
      play.windowOnTimer = null;
      pushWindow(play);
    }, screenMs);
    play.windowOffTimer = window.setTimeout(() => {
      play.windowOffTimer = null;
      popWindow(play);
    }, screenMs + strobeMs);
  }
  damageFxMark(layer);
  renderDamageFrame(stageNow());
  damageRequestFrame();
  return play;
}

/** 摘掉一条演出的三个计时器：寿命（到点摘层）+ 屏闪窗口的开 / 关。
 *
 * 两处调用：自然到点（`finishDamagePlay`）与**清场**（`clearDamageFx`：换局 / 覆盖层不在了）。
 * 清场那一侧原只清寿命计时器，残留的窗口计时器之后照样触发 `damageGrayscalePush` /
 * `damageFlashPush`——那时这条演出早已不在在播表里，没有人再来 pop，牌桌就**永久**留在
 * 黑白 / 冷白里（票 07 验收"换局后不留计时器"时挖出来的）。
 */
function damageDropPlayTimers(play) {
  if (!play) return;
  for (const key of ["timer", "windowOnTimer", "windowOffTimer"]) {
    if (play[key] !== null && play[key] !== undefined && window.clearTimeout) {
      window.clearTimeout(play[key]);
    }
    play[key] = null;
  }
}

/** 一段演出到点：从在播表里摘掉，最后一帧合成完之后清画布、摘 canvas（不留残影）。 */
function finishDamagePlay(play) {
  const at = damagePlays.indexOf(play);
  if (at >= 0) damagePlays.splice(at, 1);
  // 票 06：先收声（这一段的声道静音并清 cue 游标），再撤画面。
  damageSfxStop(play);
  // 收尾必须把三个计时器一起撤掉：否则中途作废的演出会把整块牌桌留在黑白 / 冷白里。
  damageDropPlayTimers(play);
  damageGrayscalePop(play);
  damageFlashPop(play);
  if (!damagePlays.length) {
    damageStopFrame();
    damageClearCanvas();
  }
  damageFxMark(damageFxLayer());
  // 票 08：重演出串行的**交接点**——上一条彻底结束（摘层）后紧接着开队列里的下一条。
  pumpDamageQueue();
}

/** 清可见画布并把它摘下来：层因此回到"空"（下一段演出重新挂回去，节点仍复用同一个）。 */
function damageClearCanvas() {
  const canvas = damageCanvas;
  if (canvas && typeof canvas.getContext === "function") {
    const ctx = canvas.getContext("2d");
    if (ctx && ctx.clearRect) {
      if (ctx.setTransform) ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
  }
  if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
}

/** 一帧：每条在播的演出画进自己的离屏舞台，再合成到层里**唯一**那张 canvas 上。
 *
 * 合成而不是共用一张可见画布，是因为 `fx.draw(t)` 每帧整屏清一次——多条同时在播时
 * 只能各画各的，最后一起贴上来（票 05 §4 的"同时在播上限"，票 02 起按属性读）。
 */
function renderDamageFrame(now = stageNow()) {
  if (!damagePlays.length) return;
  const layer = damageFxLayer();
  const canvas = damageCanvas;
  if (!layer || !canvas) return;
  for (const play of damagePlays) {
    // 演出自己的时钟（票 06）：画面与声音**同吃这一个 `seconds`**——不另起墙钟，
    // 于是快进 / 掉帧 / 暂停时两边一起走，不会漂。
    const seconds = Math.min(
      Math.max(0, Number(now) - Number(play.startedAt)) / 1000,
      play.duration / 1000,
    );
    if (play.fx && typeof play.fx.draw === "function") play.fx.draw(seconds);
    damageSfxTick(play, seconds);
  }
  const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
  if (!ctx) return;
  const view = damageFxView(rectOf(layer));
  const dpr = damageFxDpr();
  if (ctx.setTransform) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, view.width, view.height);
  for (const play of damagePlays) {
    if (!play.canvas) continue;
    // 1:1（离屏舞台与可见画布同尺寸、同 dpr）：不再有整块降采样。
    ctx.drawImage(play.canvas, 0, 0, view.width, view.height);
  }
}

function damageRequestFrame() {
  if (damageFrame !== null) return;
  const raf = window.requestAnimationFrame;
  if (typeof raf !== "function") return;
  damageFrame = raf(() => {
    damageFrame = null;
    renderDamageFrame();
    if (damagePlays.length) damageRequestFrame();
  });
}

/* 注：试过在这里加 30fps 门（用户 2026-12-04 第四轮"把帧率降低试试"），**撤回**——
 * 演出的音效是与画面同一个 `t` 逐帧喂的（`U-SFX-03a` / `U-SFX-03d` 两条契约断言：
 * tick 的 t 与 draw 的 t 必须逐个相等）。跳帧会让画与声脱钩，只能整条一起降，
 * 那就不是"降帧率"而是"改演出"了。**纹理那一半已降**（dpr 1.5 → 1.25，见上）。 */

function damageStopFrame() {
  if (damageFrame === null) return;
  if (window.cancelAnimationFrame) window.cancelAnimationFrame(damageFrame);
  damageFrame = null;
}

/** 该属性**正在播**几条（票 02 §3 的计数口径）。
 *
 * 按**家族**归一：`null` / `"NORMAL"` / 未登记属性同族（`damageFxNatureKind` 是唯一判据），
 * 于是"一条牌面没声明属性的伤害"也占着无属性那一份 cap。排播闸门只认这一个计数。
 */
function damageFxLiveOf(nature) {
  const kind = damageFxNatureKind(nature);
  let live = 0;
  for (const play of damagePlays) {
    if (damageFxNatureKind(play && play.nature) === kind) live += 1;
  }
  return live;
}

/** 「3 / 4 档演出在播 ⇒ 请前端暂停记录回放」（damage-fx-natures 票 07）。**只读**判据。
 *
 * 由 `session.js` 的排程侧按登记表调用（登记见本文件末尾的 `registerPlaybackHold`）：
 * 本函数不推进排播、不改在播表、也不知道回放的存在——它只回答"现在该不该冻住"。
 *
 * - 只看 `damagePlays`（在播表），**不看队列**：`fireDamageEventsThrough` 已经把队列头那条
 *   `startDamagePlay` 掉了，"演出正在播"与"队列里还有"是两回事；剩下的排队条目由错开计时器
 *   自己开演，不依赖回放推进。
 * - 家族无关：剑光 / 雷 / 火都按 `play.variant` 判（同一份档位口径，见 `damageFxPlanFor`）。
 * - 返回**原因串**（`"damage:4"` = 最高在播档）：排播侧的判据只认"非空 = 该暂停"，不解读它；
 *   空串 = 不要求暂停。
 */
function damageFxPlaybackHold() {
  let highest = 0;
  // 在播的 + **排队的**重演出都算：票 08 起重演出串行，队列里还有一条就说明这个窗口没结束
  // （交接是同一 tick，但"上一条摘层、下一条还没起"的缝隙也不许漏推记录）。
  for (const play of damagePlays) {
    const variant = damageFxVariantOf(play && play.variant);
    if (variant >= DAMAGE_FX_HOLD_MIN_VARIANT && variant > highest) highest = variant;
  }
  for (const event of damageQueue) {
    const variant = damageFxVariantOf(event && event.amount);
    if (variant >= DAMAGE_FX_HOLD_MIN_VARIANT && variant > highest) highest = variant;
  }
  return highest ? `damage:${highest}` : "";
}

/** 该属性**在播 + 排队**几条（票 08：重演出串行后"同时在播"恒为 1，cap 改判**该家族的排队
 *  上限**，否则队列会无界增长——一条 12 段连环就是 24 秒的窗口）。 */
function damageFxPendingOf(nature) {
  const kind = damageFxNatureKind(nature);
  let pending = damageFxLiveOf(nature);
  for (const event of damageQueue) {
    if (damageFxNatureKind(event && event.nature) === kind) pending += 1;
  }
  return pending;
}

/** 现在有没有**重演出**在播（>= 3 档）。重演出串行、独占牌桌，这是"下一条能不能上"的总闸。 */
function damageFxHeavyLive() {
  for (const play of damagePlays) {
    if (damageFxVariantOf(play && play.variant) >= DAMAGE_FX_HOLD_MIN_VARIANT) return true;
  }
  return false;
}

/** 排播闸门：已到 seq 的事件逐条开演，相邻错开 120ms，同时在播不超过**该属性自己的** cap。
 *
 * 超出上限的那几条**丢掉**（spec §演出口径）：伤害本身早已由服务端结算（体力条 / 事件流
 * 都到位了），攒着等下一批只会把旧伤害飘在新画面上。
 *
 * 票 02：判满改成**按属性计数**（`damageFxLiveOf(nature) >= damageFxCapFor(nature)`），
 * 丢的也只是该家族超出上限的那几条——**不整队清空**：上限是"该属性自己的"，一条家族满了
 * 不该把排在它后面、另一个家族的事件一起吃掉（同批混家族是本 effort 的主场景）。
 * "丢队列尾"因此按家族生效：同一家族里先到的先演、后来的（队尾那几条）丢；跨家族不互相
 * 影响——队头那条满了就跳过它，让后面还能演的家族先上。
 */
function pumpDamageQueue() {
  if (damageStaggerTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(damageStaggerTimer);
    damageStaggerTimer = null;
  }
  while (damageQueue.length) {
    const event = damageQueue[0];
    // 重演出（3 / 4 档）**串行且独占牌桌**（票 08）：有一条在播就一个都不开（轻演出也不许在
    // 这个窗口里抢跑），等它摘层——`finishDamagePlay` 末尾续泵，紧接着开下一条。
    if (damageFxHeavyLive()) break;
    const heavy = damageFxVariantOf(event && event.amount) >= DAMAGE_FX_HOLD_MIN_VARIANT;
    if (heavy && damagePlays.length) break;
    // 轻演出：按**该家族自己的**并发表并发（cap 现在也含排队，见 `damageFxPendingOf`）。
    if (!heavy && damageFxLiveOf(event && event.nature) >= damageFxCapFor(event && event.nature)) break;
    const wait = Math.round(damageNextStartAt - stageNow());
    if (wait > 0) {
      damageStaggerTimer = window.setTimeout(() => {
        damageStaggerTimer = null;
        // 到点了：把闸门推到"现在"再重排——不重算等待，否则计时器早到 1~2ms 时会再排
        // 一次 120ms（同一条事件永远开不了演）。
        damageNextStartAt = stageNow();
        pumpDamageQueue();
      }, wait);
      break;
    }
    startDamagePlay(damageQueue.shift());
    // 轻演出之间错开 120ms；重演出串行，下一条要等它摘层（那时早过点了），不必再错开。
    damageNextStartAt = stageNow() + (heavy ? 0 : DAMAGE_FX_STAGGER_MS);
  }
}

/** 把 `seq` 及之前的伤害事件排上（与 :func:`fireSkillEventsThrough` 同构）。
 *
 * `state.damageEvents` 是随视图下发的**待触发**队列：回放走到某条记录的 `seq` 才演出，
 * 于是剑光在"这一下伤害"发生的那一步出现，而不是响应一到就全部同时出现。
 * **触发点只有 `seq` 游标**（`stepPlayback` 里与技能事件相邻的那一行）——不在 `applyLiveDelta`
 * 里、也不在提交视图时触发。
 */
function fireDamageEventsThrough(seq = Infinity) {
  const events = state.damageEvents || [];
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
  state.damageEvents = kept;
  let queued = 0;
  for (const event of due) {
    // `null` / 缺字段 / `NORMAL` / `THUNDER` / `FIRE` / 未登记属性都演（票 03 起三族全开）。
    if (!event || !damageFxNaturePlayable(event.nature)) continue;
    // 票 08：cap 是**该家族的排队上限**（在播 + 排队）——重演出串行后"同时在播"恒为 1，
    // 若还按在播判，队列会无界增长。超出的丢掉（伤害本身已结算，攒着只会把旧伤害飘在新画面上）。
    if (damageFxPendingOf(event.nature) >= damageFxCapFor(event.nature)) continue;
    damageQueue.push(event);
    queued += 1;
  }
  if (queued) pumpDamageQueue();
}

/** 版式变了就丢掉正在播的演出：座位块重建后矩形不同 ⇒ 剑光的两个端点已经不对了。
 *
 * 票 05 §5 的原话是"renderTable 重建即摘层"，但回放**每一步**都会重绘全表
 * （`stepPlayback` → `renderTable`），一刀切会让 1.5~2.1s 的演出活不过 100ms。
 * 这里按**几何**判据：中剑方武将块的矩形（四舍五入到 CSS 像素）没变就继续演。
 *
 * **由 `table.js:renderTable` 在重绘末尾显式调用**（票 09）：原来住在
 * `effects.js:syncTransientEffects` 里，那是"动效层 → 伤害层"的反向钩子。
 */
function damageDropStalePlays() {
  if (!damagePlays.length) return;
  const layer = damageFxLayer();
  if (!layer) {
    clearDamageFx();
    return;
  }
  const layerRect = rectOf(layer);
  const stale = damagePlays.filter((play) => {
    const plan = play.plan;
    if (!plan || !plan.keys) return true;
    const dstBlock = heroBlockFor(plan.targetSeat);
    if (!dstBlock) return true;
    if (damageFxBoxKey(damageFxBoxOf(dstBlock, layerRect)) !== plan.keys.dst) return true;
    // 评审修复：**来源**座位挪了同样是版式作废——剑光是从出剑方那张牌起飞的，
    // 只比中剑方会让它从旧坐标出发。无来源（画面外进场）没有源矩形，只比中剑方。
    if (plan.keys.src === null) return false;
    const srcBlock = heroBlockFor(plan.sourceSeat);
    if (!srcBlock) return true;
    return damageFxBoxKey(damageFxBoxOf(srcBlock, layerRect)) !== plan.keys.src;
  });
  for (const play of stale) finishDamagePlay(play);
}

/** 换局 / 回放重置 / 版式作废：清队列 + 摘层（照 `effects.js:clearTransientEffects` 的收尾姿态）。
 *
 * **调用方**（票 09 起）：`session.js:commitView` 在换会话时紧挨着
 * `clearTransientEffects()` 调它，并顺手清 `state.damageEvents`；`damageDropStalePlays()`
 * 发现覆盖层不在了也走这里（兜底）。动效层不再认识本函数。
 */
function clearDamageFx() {
  if (damageStaggerTimer !== null) {
    if (window.clearTimeout) window.clearTimeout(damageStaggerTimer);
    damageStaggerTimer = null;
  }
  // 票 06：在播的演出连声音一起收掉——上一局那一剑不该在新桌上响完。
  damageSfxStopAll();
  damageQueue = [];
  for (const play of damagePlays.splice(0, damagePlays.length)) {
    // 票 07：三个计时器一起清（见 `damageDropPlayTimers`）——只清寿命那一个会把屏闪窗口的
    // 计时器留在队列里，之后没人 pop。
    damageDropPlayTimers(play);
  }
  damageStopFrame();
  damageClearCanvas();
  damageNextStartAt = 0;
  // 换局 / 版式作废：屏闪窗口一并撤掉（牌桌不能留在黑白 / 冷白里）。
  damageGrayPlays.clear();
  damageGrayscaleSync();
  damageFlashPlays.clear();
  damageFlashSync();
  damageFxMark(damageFxLayer());
}

/* -------------------------------------------------- 票 07：登记"演出期间暂停回放" */

/* 把伤害家族的判据登记进 `session.js` 的暂停表（`registerPlaybackHold` 住 session.js）。
 *
 * 登记是**加载时**的一次动作（判据本身读的是调用时的 `damagePlays`，故什么时候登记不影响
 * 它读到什么）：`index.html` 里 `session.js` 排在本文件之前，`test_web_static.py` 钉住了这条
 * 次序。`typeof` 守卫与 `animTiming` / `stageNow` 同一口径——只加载本文件的探针
 * （`test_web_static.py` 的三份 sandbox）里没有排播侧，本文件仍是一份独立的排播模块；
 * 真的缺了排播侧就**喊一声**，别让"切了脚本次序 ⇒ 暂停悄悄失效"这种事没人看见。
 *
 * 以后要冻住记录流的别的演出（回复体力 3 档等）在自己的脚本里各登记一条，**不要**改这里
 * ——排播侧不认来源，只认"有没有人要求暂停"。 */
if (typeof registerPlaybackHold === "function") {
  registerPlaybackHold("damage", damageFxPlaybackHold);
} else if (typeof console !== "undefined" && console.warn) {
  console.warn("[playback-hold] 没有排播侧的 registerPlaybackHold：3 / 4 档演出不会暂停回放");
}

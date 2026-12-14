"use strict";

/* ============================================================================
 * 飞行层（U4-01 / spec D1 / D2 / D3 / D5 / D6）
 *
 * 一个与舞台区**互不依赖**的覆盖层：每张移动的牌起一个牌面副本，从**起飞那一刻真实所在
 * 的位置**出发，落到这次移动 `to_zone` 的锚点。起点在 `applyEffectDelta` 之后、重绘之前
 * 量（源节点还在原处）；落点在重绘之后量并**同步**起飞——唯一入口是
 * `session.js:stepPlayback`，本文件不再 monkey-patch 任何全局函数。
 *
 * 分类表 :data:`ANIM_FLIGHT_RULES` 按 `(reason, to_zone, from_zone)` 首条命中给裁定：
 * ``kind: null`` = 不飞（D3 的 ``processing -> discard`` 与票 06 的装备使用段）。表由
 * ``tests/test_anim_registry.py`` 对着 ``MoveReason`` / ``Zone`` / 47 条标准录像核——
 * 引擎多出一个 reason / 去向区而没登记，测试就红；运行期遇到未登记的组合，层上留
 * ``data-anim-unregistered``。起 / 落点任一缺失：静默跳过 + ``data-anim-missing``。
 *
 * 票 06（spec D9）在这张表上多了一条判据轴 ``equipment``：它只回答"这条移动的载荷牌面
 * 是不是装备牌自己的使用"（``CardRef.slot`` 非空、且不是转化来源组），**不是牌名名单**。
 * 装备牌的使用段因此不飞、也不建舞台项（`session.js:stageSuppressedUse` 读同一条裁定）；
 * 那一刻把该牌的手牌锚点记进短命表 :data:`ANIM_HAND_ANCHORS`，置入装备区与取消
 * （处理区 → 弃牌堆）那一条从它起跑，落位那一条再响一声 ``voices/equip.mp3``。
 *
 * 时长表在同目录 ``anim.ini``：缺键 / 非法值退回内置默认，并在 ``#t-anim-note`` 留
 * **一行**提示。``state.eventDelayMs``（D7 的节奏公式）不是本文件的职责（票 02）。
 * ========================================================================== */

/* ------------------------------------------------------------ 时长表 + ini 载入 */

/** D8 的键与缺省值（``anim.ini`` 是同一份的磁盘副本；缺键时退回这里）。 */
const animDefaults = {
  base_step: 100,
  // shan-shenzhaoyun 票 07（spec D8）：展示 / 亮出硬停的速率因子。缺省 1；钳制
  // `0.1..5` 在读者侧（`session.js:holdRate`），本文件只搬数字。
  hold_rate: 1,
  flight_use: 180,
  flight_judge_reveal: 180,
  flight_draw: 220,
  flight_gain: 300,
  flight_discard: 300,
  flight_place_equip: 320,
  flight_place_judge: 320,
  flight_replace_out: 280,
  flight_stage_out: 0,
  // 2026-12-14 手感批（B+C）：缩放**之后**的飞行时长上下限。「时长 = 表值 × 步长/100」这条
  // 缩放律会把低档压到看不清（0.03 档 use 96ms）、把高档拉成卡住（0.3 档 draw 1440ms），
  // 两端各钳一次即可，中间那段（0.5~1.0 档）原样不动。
  flight_min_ms: 150,
  flight_max_ms: 900,
  // 没有飞行的记录（纯 delta / 阶段飘字 / 技能钩子）每条的垫料上限：原先吃满 base。
  beat_min_ms: 16,
  fan_ms: 120,
  fan_px: 30,
  phase_float_ms: 1200,
  script_map_fade_ms: 400,
  script_map_enso_ms: 760,
  script_map_hold_ms: 140,
};

/** 生效中的时长表（``anim.ini`` 覆盖内置默认；票 02 / 04 读同一份）。 */
const animConfig = Object.assign({}, animDefaults);

/** 一次加载的所有问题（拼成**一行**提示；成功后清空）。 */
const animNotes = [];

/** ``anim.ini`` 生效后的订阅口：**只通知"表读完了"**，不碰播放节奏。
 *
 * 票 02 由 ``main.js`` 订阅它把 ``base_step`` 落成**初始**档位（玩家点过按钮之后由
 * ``main.js`` 自己挡住）；票 04 的飘字时长直接读 ``animConfig``，不需要订阅。
 * 订阅者的异常只影响它自己：既不阻塞 ini 载入，也不抹掉已经生效的表。
 */
const animConfigHandlers = [];

function animOnConfig(handler) {
  if (typeof handler === "function") animConfigHandlers.push(handler);
}

function animNotifyConfig() {
  for (const handler of animConfigHandlers) {
    try {
      handler(animConfig);
    } catch (error) {
      /* 订阅者出错不阻塞其余订阅者，也不影响 ini 已经生效的事实。 */
    }
  }
}

function animPushNote(text) {
  const line = String(text || "").trim();
  if (line && !animNotes.includes(line)) animNotes.push(line);
}

/** 页面提示只有一行：所有问题用「；」拼起来，换行一律压平。 */
function animShowNote(text) {
  const node = $("t-anim-note");
  if (!node) return;
  const line = String(text || "").replace(/\s*\n+\s*/g, "；").trim();
  node.textContent = line;
  node.hidden = line === "";
}

/** 静态服务可能把**缺失**的路径回落到 `index.html`（200 + HTML；`serve.py` 的单页应用兜底）。
 *
 * 这时 `fetch` 是成功的、正文却是整页 HTML：若照常逐行解析，一行提示会被几十条
 * "无法解析「…」" 撑成一堵墙。整份当"取不到"，回内置默认、只留一行。
 */
function animLooksLikeHtml(text) {
  return /^\s*(?:<!doctype\s+html\b|<html\b)/i.test(String(text || ""));
}

/** ``key = value`` 的极简解析（``#`` / ``;`` 注释；非法值记一条问题、该键退回默认）。 */
function animParseIni(text) {
  const out = {};
  for (const rawLine of String(text || "").split(/\r?\n/)) {
    const line = rawLine.replace(/\s*[#;].*$/, "").trim();
    if (!line) continue;
    const at = line.indexOf("=");
    if (at < 0) {
      animPushNote(`无法解析「${line}」`);
      continue;
    }
    const key = line.slice(0, at).trim();
    const rawValue = line.slice(at + 1).trim();
    // 空值 = 没写：`Number("") === 0` 会把"缺项"悄悄变成"不飞"，故显式判非法。
    const value = rawValue === "" ? Number.NaN : Number(rawValue);
    if (!Number.isFinite(value)) {
      animPushNote(`${key} 不是数字，已忽略`);
      continue;
    }
    out[key] = value;
  }
  return out;
}

/** ``anim.ini`` 里**不属于本文件默认表**、但同一份 ini 也在用的键前缀。
 *
 * damage-fx 票 04：19 个 ``damage_fx_*`` 键住同一份 ``anim.ini``（用户改一份文件就能调
 * 两套时长），它们的**内置默认在 `fx-core.js`**（`SgsDamageFX.DEFAULT_TIMING`，那是时间轴
 * 语义的拥有者）。本文件只负责"读进来、别当未知键删掉"——不抄第二份默认值，也不替它钳制。
 *
 * chain-death-voices 票 01：铁索连环的两个 ``chain_fx_*`` 键同姿态，内置默认在
 * `fx-chain.js`（`SgsChainFX.DEFAULT_TIMING`，钳制 800–2400ms 也在那里）。
 *
 * chain-death-voices 票 02：阵亡的那个 ``death_fx_total`` 同理，内置默认在 `fx-death.js`
 * （`SgsDeathFX.DEFAULT_TIMING`，钳制 1200–3200ms 也在那里）。
 *
 * vital-fx 票 02：体力演出的两条并发表 ``hp_loss_fx_concurrency`` / ``heal_fx_concurrency``
 * 同姿态（缺省 2、1–8，钳制在 `vital-fx.js:vitalFxCapFor` 的读者侧）；票 03 / 04 的时长键
 * 也会落在这两个前缀下面，故**本票就把前缀登记好**——它们只加不删，不会把用户的改动当未知键。
 *
 * mo-caozhi 票 02：魔境「幽思境」开启演出的 ``realm_fx_total`` / ``realm_fx_hold`` 同姿态，
 * 内置默认与钳制都在 `fx-realm.js`（`SgsRealmFX.gameTiming`：total 3500–12000ms、hold 0..total）。
 */
const ANIM_FOREIGN_KEY_PREFIXES = ["damage_fx_", "chain_fx_", "death_fx_", "hp_loss_fx_", "heal_fx_", "immune_fx_", "realm_fx_"];

/** 这个键是不是别的模块的（前缀登记过 ⇒ 原样留在 `animConfig` 里）。 */
function animIsForeignKey(key) {
  return ANIM_FOREIGN_KEY_PREFIXES.some((prefix) => key.startsWith(prefix));
}

/** 读**生效中**的时长表里某个键；缺键返回 `undefined`。
 *
 * 这是给 `damage_fx_*` 这类「表住在这里、默认住在别处」的键用的**只读搬运口**：
 * 本文件不给兜底值（兜底在 `fx-core.js`），不钳制，也不替调用方判它该不该有。
 */
function animTiming(key) {
  return animConfig[key];
}

/** 读 ``anim.ini`` 覆盖内置默认；缺键 / 非法值 / 取不到都退回默认，只留一行提示。 */
function animLoadConfig() {
  const apply = (text, failed) => {
    animNotes.length = 0;
    // 缺失的 anim.ini 可能被静态服务回落到 index.html（200 + HTML）：整份按取不到处理。
    const unavailable = failed || animLooksLikeHtml(text);
    const parsed = unavailable ? {} : animParseIni(text);
    for (const key of Object.keys(parsed)) {
      if (key in animDefaults || animIsForeignKey(key)) continue;
      delete parsed[key];
      animPushNote(`未知键 ${key}`);
    }
    Object.assign(animConfig, animDefaults, parsed);
    const missing = Object.keys(animDefaults).filter((key) => !(key in parsed));
    if (missing.length) animPushNote(`缺 ${missing.length} 项，用内置默认`);
    if (unavailable) animPushNote("anim.ini 取不到，用内置默认");
    animShowNote(animNotes.join("；"));
    animNotifyConfig();
    return animConfig;
  };
  if (typeof fetch !== "function") return Promise.resolve(apply("", true));
  let requested;
  try {
    requested = fetch("anim.ini", { cache: "no-store" });
  } catch (error) {
    return Promise.resolve(apply("", true));
  }
  return Promise.resolve(requested)
    .then((response) => {
      if (!response || !response.ok) return { text: "", failed: true };
      return Promise.resolve(response.text()).then((text) => ({ text, failed: false }));
    })
    .then((result) => apply(result.text, result.failed))
    .catch(() => apply("", true));
}

/* ------------------------------------------------------------ 分类表（spec D3） */

/** ``(reason, to_zone, from_zone)`` → 飞行 kind 的**有序**裁定表（首条命中）。
 *
 * 读法（票 01 的 Answer 有完整记账）：
 * - ``from`` 缺省 = 任意来源区；``reason: "*"`` = 任意原因（只用于
 *   ``processing -> discard`` 这一条"不飞"）。
 * - D3 有两行 ``LOSE -> discard``（拆 / 顶替旧装备）重叠：引擎只有
 *   ``(LOSE, equip -> discard)`` 这一根信号，分不出"拆装备"与"顶替"。这里按
 *   ``from_zone`` 细化：``equip`` 出发的旧装备用 ``replace_out``（多等半拍），其余
 *   来源（手牌 / 判定区 / 武将牌上）用 ``discard``；不为"拆装备"另造引擎信号。
 * - 引擎真记录里还有 D3 表没逐行列出的去向：置入手牌（交给他人 / 从牌堆 / 武将牌上）、
 *   置入武将牌上的放置区、放回牌堆顶（观星）、判定区 → 处理区（准备判定）。这里给它们
 *   显式裁定，不新增时长键（沿用最接近的一条 D8 时长）。
 */
const ANIM_FLIGHT_RULES = [
  /* 装备牌的两段（shan-shenzhaoyun 票 06 / spec D9）——判据是**载荷的牌面**
   * （`CardRef.slot` 非空 = 装备，见 :func:`animEquipmentUse`），**不按牌名名单**：
   *
   * ① 使用段（手牌 → 处理区）**不飞**：装备牌进入装备区之前不经过舞台，这一段没有
   *    可见飞行。这一刻把该牌的**手牌锚点**记进短命表（:data:`ANIM_HAND_ANCHORS`），
   *    供下面那两段当起点。
   * ② 取消 / 无效的收尾（处理区 → 弃牌堆，引擎原因仍是 `USE`）**飞**：装备牌没有处理区
   *    舞台项可淡出，"从手牌飞弃牌堆"才看得见离场。它必须排在
   *    `* → discard from processing` 那条"不飞"通配**之前**。
   */
  { reason: "USE", to: "processing", equipment: true, kind: null },
  { reason: "USE", to: "discard", from: "processing", equipment: true, kind: "discard" },
  /* 处理区 → 弃牌堆：使用 / 判定收尾**不飞**（D3 最后一行；舞台淡出已表达离场）。 */
  { reason: "*", to: "discard", from: "processing", kind: null },
  /* 顶替出去的旧装备：装备槽 → 弃牌堆另飞一只，起跑比落位晚半拍（见 replaceDelay）。 */
  { reason: "LOSE", to: "discard", from: "equip", kind: "replace_out" },
  /* 拆 / 顺 / 置入弃牌堆：判定区 / 手牌 / 装备槽（非 LOSE 的装备来源）→ 弃牌计数。 */
  { reason: "LOSE", to: "discard", kind: "discard" },
  { reason: "DISCARD", to: "discard", kind: "discard" },
  { reason: "REFORGE", to: "discard", kind: "discard" },
  { reason: "PUT", to: "discard", kind: "discard" },
  /* 摸牌：牌堆 → 手牌（对手摸牌走隐藏侧：牌背 + card_count）。 */
  { reason: "DRAW", to: "hand", kind: "draw" },
  /* 拼点扣置（huo-taishici-xunyu 票 03）：拼点牌手牌 → 处理区，按"使用"同一飞行；
     置入弃牌堆沿用上面那条 processing → discard 的通配（不飞）。 */
  { reason: "PINDIAN", to: "processing", kind: "use" },
  { reason: "PINDIAN", to: "discard", kind: "discard" },
  /* 使用 / 判定亮牌：手牌 / 牌堆 / 判定区 → 处理区。 */
  { reason: "USE", to: "processing", kind: "use" },
  { reason: "PUT", to: "processing", kind: "use" },
  { reason: "JUDGE", to: "processing", kind: "judge_reveal" },
  { reason: "LOSE", to: "processing", kind: "judge_reveal" },
  /* 上装备 / 置入判定区（含闪电换人：判定区 A → 判定区 B）/ 武将牌上的放置区。 */
  { reason: "PUT", to: "equip", kind: "place_equip" },
  { reason: "PUT", to: "judge", kind: "place_judge" },
  { reason: "PUT", to: "hero", kind: "place_equip" },
  /* 放回牌堆顶（观星）：沿用摸牌的时长，D8 不新增键。 */
  { reason: "PUT", to: "deck", kind: "draw" },
  /* 顺 / 借刀 / 获得 / 置入手牌：区 → 手牌。 */
  { reason: "LOSE", to: "hand", kind: "gain" },
  { reason: "PUT", to: "hand", kind: "gain" },
];

/** 顶替旧装备的起跑延迟 = 半条自身飞行时长（"错开半拍"；见 D3 与票 01 的 Answer）。 */
const ANIM_REPLACE_OUT_DELAY = 0.5;

/** 首条命中的裁定；没有登记返回 ``null``（运行期据此标"未登记"，不飞）。
 *
 * ``equipment`` = 这条移动的载荷牌面是不是装备（:func:`animEquipmentUse` 的布尔轴）：
 * 带 ``equipment: true`` 的规则只在这一轴为真时命中（票 06）；其余规则不看它。
 */
function animRuleFor(reason, toZone, fromZone, equipment = false) {
  const wantedReason = String(reason || "");
  const wantedTo = String(toZone || "");
  const wantedFrom = String(fromZone || "");
  for (const rule of ANIM_FLIGHT_RULES) {
    if (rule.reason !== "*" && rule.reason !== wantedReason) continue;
    if (rule.to !== wantedTo) continue;
    if (rule.from && rule.from !== wantedFrom) continue;
    if (rule.equipment === true && !equipment) continue;
    return rule;
  }
  return null;
}

/** 这条移动的牌面是不是**一张装备牌自己的使用**（票 06 的唯一判据）。
 *
 * 两个事实都来自载荷，**没有牌名名单**：
 *
 * 1. **牌面**：`CardRef.slot` 非空 ⇒ 装备（引擎在实例化时按 `CardType.subcategory` 一次
 *    派生，非装备恒为 `null`）；
 * 2. **不是转化来源组**：同一组来源牌在 `state.processingProducts` 里有产物（丈八蛇矛 /
 *    龙魂 这类"装备牌当【杀】/【桃】的来源"）⇒ 那是在用虚拟牌，不是"使用装备牌"，
 *    飞行 / 舞台都照旧，不被这条抑制吞掉。调用方可以显式给一份产物映射（回放页传
 *    `null`），缺省读 `state.processingProducts`；没有产物派生时这一条退化成"按牌面判"。
 */
function animEquipmentUse(record, products) {
  const cards = (record && record.cards) || [];
  if (!cards.some((card) => card && card.slot !== null && card.slot !== undefined)) {
    return false;
  }
  if (typeof processingProductFor === "function") {
    const known = products === undefined
      ? (typeof state !== "undefined" && state ? state.processingProducts : null)
      : products;
    if (processingProductFor(cards, known)) return false;
  }
  return true;
}

/** 一条牌移动的裁定（按记录取 reason / 去向 / 来源 + 载荷的装备轴）。 */
function animRuleForRecord(record, products) {
  return animRuleFor(
    record && record.reason,
    record && record.to_zone && record.to_zone.zone,
    record && record.from_zone && record.from_zone.zone,
    animEquipmentUse(record, products),
  );
}

function animRawDuration(kind) {
  if (!kind) return 0;
  const value = Number(animConfig[`flight_${kind}`]);
  return Number.isFinite(value) ? value : 0;
}

/** 一趟飞行**真正**占多久（毫秒）：把缩放后的表值钳进 `flight_min_ms..flight_max_ms`。
 *
 * 2026-12-14 手感批（B+C）。`durationOf(record)` 给的是**表值**，真实时长由
 * `plan.duration × scale` 决定；两条路径（`session.js:delayOf` 的等待与 `animLaunchFlight`
 * 的 WAAPI `duration`）必须用**同一个**钳制后的数，否则低档会"动画没播完就轮到下一条"。
 *
 * 两端的理由不一样：
 * - 下限治"看不清"：0.03 档把 320 压成 96ms，只在 6 帧里穿过整张桌子；
 * - 上限治"卡住"：0.3 档把 480 拉到 1440ms，一条记录就占掉一秒半。
 *
 * **0 进来 0 出去**：不飞的记录不许被下限造出一个假时长（调用方据此判"这一步没有飞行"）。
 */
function animFlightClampMs(ms) {
  const value = Math.max(0, Number(ms) || 0);
  if (!value) return 0;
  const min = Number(animConfig.flight_min_ms);
  const max = Number(animConfig.flight_max_ms);
  let out = value;
  if (Number.isFinite(min) && min > 0) out = Math.max(out, min);
  if (Number.isFinite(max) && max > 0) out = Math.min(out, max);
  return Math.round(out);
}

/** N = 同一条 ``card_move`` 的牌数；隐藏移动（``cards`` 抹空）读 ``card_count``。
 *
 *  口径只有一份：`session.js:liveMoveCount`（可见牌 = `cards.length`，
 *  扣置 / 隐藏 = `card_count`，混合交换两格相加，ai-view 票 12）。
 *  这里不另抄一份可见性规则，避免飞行与舞台 / live view 的张数漂移。
 */
function animCountOf(record) {
  if (typeof liveMoveCount === "function") {
    const count = Number(liveMoveCount(record));
    return Number.isFinite(count) && count > 0 ? count : 0;
  }
  const cards = (record && record.cards) || [];
  if (cards.length) return cards.length;
  const hidden = Number(record && record.card_count);
  return Number.isFinite(hidden) && hidden > 0 ? hidden : 0;
}

/** 一条记录在飞行层上占用的**动画总时长**（票 02 的 ``delay = base + dur × base/100`` 用）。
 *
 * = 飞行时长 + N 张的错峰尾巴（``fan_ms``）+ 顶替旧装备的半拍。没登记 / 不飞 / 时长为 0
 * 返回 0（"没有动画的记录只吃 base"）。本文件只提供这个只读口，播放步长仍住
 * ``session.js:delayOf`` / ``main.js``。
 */
function durationOf(record) {
  // 交换手牌（bingshi-shi-lusu 票 04）：两段派发的**一条**摘要记录，飞行按「获得」档
  // （D8 不新增键）；张数取两侧的较大者（两条腿同时飞，慢的那条决定步长）。
  if (record && record.kind === "delta" && record.delta_type === "hand_swap") {
    const base = animRawDuration("gain");
    if (!(base > 0)) return 0;
    const count = Math.max(Number(record.a_lost) || 0, Number(record.b_lost) || 0);
    const fan = count > 1 ? Math.max(0, Number(animConfig.fan_ms) || 0) : 0;
    return Math.round(base + fan);
  }
  if (!record || record.kind !== "delta" || record.delta_type !== "card_move") return 0;
  const rule = animRuleForRecord(record);
  if (!rule || rule.kind === null) return 0;
  const base = animRawDuration(rule.kind);
  if (base <= 0) return 0;
  const count = animCountOf(record);
  const fan = count > 1 ? Math.max(0, Number(animConfig.fan_ms) || 0) : 0;
  const replace = rule.kind === "replace_out" ? base * ANIM_REPLACE_OUT_DELAY : 0;
  return Math.round(base + fan + replace);
}

/* ------------------------------------------------------------ 小工具 / 锚点 */

function animRect(node) {
  if (!node || typeof node.getBoundingClientRect !== "function") return null;
  const rect = node.getBoundingClientRect();
  if (!rect) return null;
  const width = Number(rect.width) || 0;
  const height = Number(rect.height) || 0;
  if (!width && !height) return null;
  return {
    left: Number(rect.left) || 0,
    top: Number(rect.top) || 0,
    width,
    height,
  };
}

function animAttr(node, name) {
  return node && typeof node.getAttribute === "function" ? node.getAttribute(name) : null;
}

/** 深度优先找第一个命中的后代（含根）。真 DOM 的 ``children`` 是 HTMLCollection，先展开。 */
function animFind(root, predicate) {
  if (!root) return null;
  if (predicate(root)) return root;
  for (const child of Array.from(root.children || [])) {
    const hit = animFind(child, predicate);
    if (hit) return hit;
  }
  return null;
}

function animMySeat() {
  const view = state.liveView || state.view;
  const seat = view && view.snapshot ? view.snapshot.seat : null;
  return seat === null || seat === undefined ? 0 : Number(seat);
}

/** 落地淡出的固定时长（用户 2026-12-04 第六轮：步长短时"看不出来"，故**不乘** `plan.scale`）。
 *
 * 与舞台项那条 1s 淡出同刻度（`session.js:STAGE_FADE_MS`），但它是飞行层自己的收尾，
 * 不接舞台寿命、也不进 `anim.ini`：D8 那张表是**飞行**时长，本票不动它的算式，只让
 * 落地后的这一段脱离节奏缩放。
 */
const ANIM_LINGER_FADE_MS = 1000;

/** 落点是不是**别人**的手牌区？（用户 2026-12-04 第四 / 第六轮；票 `card-flight-linger` 01）
 *
 * "卡牌移动到其他座位手牌区域后，不要立刻消失，改为 1s 淡出（主座位不用），可见性沿用
 * 飞行时的可见性。" 判据只读记录的 `to_zone`（座位号与 ``animMySeat()`` 比一次）：
 *
 * - `zone === "hand"` 且 `seat` 是**别的**座位 ⇒ 落地后原样淡出；
 * - 飞进**自己**的手牌区 ⇒ 照旧当场收掉（手牌行同一刻就长出这一张，留着是重影）；
 * - `seat` 缺失（隐藏移动 / 老录像）⇒ 不淡出（宁可早收，不留无主的牌）。
 *
 * "可见性沿用飞行"由**复用同一个节点**保证：``animFlightNode`` 已经按 `plan.hidden || !card`
 * 画了牌背还是牌面，落地后不换面、不重绘，只是原样淡出。
 */
function animShouldLinger(record) {
  const to = record && record.to_zone ? record.to_zone : null;
  if (!to || to.zone !== "hand") return false;
  const seat = to.seat;
  if (seat === null || seat === undefined) return false;
  return Number(seat) !== Number(animMySeat());
}

function animSeatNode(seat) {
  const number = Number(seat);
  if (number === animMySeat()) return $("t-self-seat");
  const ring = $("t-seats");
  if (!ring) return null;
  return Array.from(ring.children || []).find(
    (node) => animAttr(node, "data-seat") === String(number),
  ) || null;
}

/** 一个座位的装备 / 判定 / 武将牌上的牌区行（``data-zone`` 落在行上）。
 *
 * `skillId`（可选）只给武将牌上的牌区用：一个座位可以有多行，区引用里的
 * ``skill_instance`` = ``owner:skill_id`` 已经指明了是哪一行（`hero_zone_skill_id`）。
 */
function animZoneRow(seat, zone, skillId = "") {
  const number = Number(seat);
  let root;
  if (number === animMySeat()) {
    // 垫片里静态节点没有父子关系：自己的装备 / 判定行住 `#t-self-zones`，武将牌上的
    // 牌区住 `#t-self-seat` 的武将块里——两边分别找。
    root = zone === "hero" ? $("t-self-seat") : $("t-self-zones");
  } else {
    root = animSeatNode(number);
  }
  return animFind(
    root,
    (node) => animAttr(node, "data-zone") === zone
      && animAttr(node, "data-seat") === String(number)
      && (!skillId || animAttr(node, "data-skill-id") === skillId),
  );
}

/** 武将牌上牌区的区引用 → ``skill_id``（``owner:skill_id`` 的第二段；不合形 = 空串）。 */
function animHeroZoneSkillId(ref) {
  const text = String((ref && ref.skill_instance) || "");
  const at = text.indexOf(":");
  return at >= 0 ? text.slice(at + 1) : "";
}

/** 手牌区的锚点：自己 = 手牌行；他人 = 武将块底部的「手牌 N」计数。 */
function animHandAnchor(seat) {
  const number = seat === null || seat === undefined ? animMySeat() : Number(seat);
  if (number === animMySeat()) return $("t-hand");
  const seatNode = animSeatNode(number);
  if (!seatNode) return null;
  const foot = animFind(seatNode, (node) => nodeHasClass(node, "seat-foot"));
  const count = foot ? Array.from(foot.children || [])[0] : null;
  return count || seatNode;
}

/* ---- 手牌锚点的短命记忆（票 06 §3） -------------------------------------- */

/** 被抑制的「使用装备牌」那一段记下的**手牌锚点**：`card_id → {seat, rect, sessionId, seq}`。
 *
 * 为什么要记：装备牌的使用段不飞、也不建舞台项 ⇒ 置入装备区（`PUT processing → equip`）
 * 与取消 / 无效的收尾（`USE processing → discard`）这两条记录里的来源区是 `processing`，
 * 而那一刻手牌卡已经不在 DOM 里、处理区又没有这张牌的舞台卡。记忆提供"从手牌起跑"的起点。
 *
 * 寿命（票 06 的交付口径）：**落位 / 弃置后清**——:func:`animTakeHandAnchor` 取一次就删；
 * 另有三条兜底：换会话（`sessionId` 不同）作废、序号窗口（:data:`ANIM_HAND_ANCHOR_SEQ_WINDOW`
 * 条记录）之外作废、表长封顶 :data:`ANIM_HAND_ANCHOR_MAX` 条（丢最旧的）。全部只读记录里的
 * `seq`，**不读墙钟**（与舞台寿命同一姿态：测试喂确定的 `seq`，不等真实时间）。
 */
const ANIM_HAND_ANCHORS = new Map();
const ANIM_HAND_ANCHOR_SEQ_WINDOW = 400;
const ANIM_HAND_ANCHOR_MAX = 16;

/** 记忆所属的会话（与 `state.sessionId` 同一份；缺省 `null` = 合成载荷 / 首屏）。 */
function animAnchorSessionId() {
  return typeof state !== "undefined" && state && state.sessionId !== undefined
    ? state.sessionId
    : null;
}

/** 记录的序号（引擎给的 `seq`）；没有 / 非法返回 `null`（只按会话判新鲜度）。 */
function animRecordSeq(record) {
  const seq = Number(record && record.seq);
  return Number.isFinite(seq) ? seq : null;
}

/** 记住一条被抑制的使用段的那几张牌（手牌锚点 + 座位）。量不到锚点就什么都不记。 */
function animRememberHandAnchor(record) {
  const from = (record && record.from_zone) || {};
  const rawSeat = from.seat === null || from.seat === undefined
    ? (record && record.owner)
    : from.seat;
  const seat = rawSeat === null || rawSeat === undefined ? animMySeat() : Number(rawSeat);
  const rect = animRect(animHandAnchor(seat));
  if (!rect) return 0;
  const sessionId = animAnchorSessionId();
  const seq = animRecordSeq(record);
  let remembered = 0;
  for (const card of (record && record.cards) || []) {
    if (!card || card.card_id === undefined || card.card_id === null) continue;
    const key = String(card.card_id);
    // 同一张牌再记一次 = 刷新（删了重插，保持"最旧在前"的淘汰顺序）。
    ANIM_HAND_ANCHORS.delete(key);
    ANIM_HAND_ANCHORS.set(key, { seat, rect, sessionId, seq });
    remembered += 1;
  }
  while (ANIM_HAND_ANCHORS.size > ANIM_HAND_ANCHOR_MAX) {
    const oldest = ANIM_HAND_ANCHORS.keys().next().value;
    if (oldest === undefined) break;
    ANIM_HAND_ANCHORS.delete(oldest);
  }
  return remembered;
}

/** 记忆还能不能用：换会话 / 序号倒退（新局）/ 超出窗口 ⇒ 作废。 */
function animHandAnchorFresh(entry, sessionId, seq) {
  if (!entry) return false;
  if (String(entry.sessionId) !== String(sessionId)) return false;
  if (entry.seq === null || seq === null) return true;
  return seq >= entry.seq && seq - entry.seq <= ANIM_HAND_ANCHOR_SEQ_WINDOW;
}

/** 这一条记录从**记忆里的手牌锚点**起跑吗？取到就消费（落位 / 弃置后再也不复用）。 */
function animTakeHandAnchor(record) {
  const sessionId = animAnchorSessionId();
  const seq = animRecordSeq(record);
  for (const card of (record && record.cards) || []) {
    if (!card || card.card_id === undefined || card.card_id === null) continue;
    const key = String(card.card_id);
    const entry = ANIM_HAND_ANCHORS.get(key);
    if (!entry) continue;
    if (!animHandAnchorFresh(entry, sessionId, seq)) {
      ANIM_HAND_ANCHORS.delete(key);
      continue;
    }
    ANIM_HAND_ANCHORS.delete(key);
    return entry;
  }
  return null;
}

/** 处理区里这张牌的舞台卡（转化牌是产物、card_id 不同：调用方退回处理区容器）。 */
function animStageCard(cardId) {
  if (cardId === undefined || cardId === null) return null;
  const box = $("t-processing");
  return animFind(box, (node) => animAttr(node, "data-stage-key") === String(cardId));
}

/** 区域坐标 → 锚点节点（``card`` 只用来定位**具体槽位**，不是必须的）。 */
function animAnchorFor(ref, card) {
  if (!ref) return null;
  const zone = String(ref.zone || "");
  const seat = ref.seat === null || ref.seat === undefined ? null : Number(ref.seat);
  if (zone === "deck") return $("t-deck");
  if (zone === "discard") return $("t-discard");
  if (zone === "processing") {
    const exact = card ? animStageCard(card.card_id) : null;
    return exact || $("t-processing");
  }
  if (zone === "hand") return animHandAnchor(seat);
  if (zone === "equip") {
    const row = animZoneRow(seat, "equip");
    if (!row) return null;
    if (card && card.card_id !== undefined) {
      const exact = animFind(
        row, (node) => animAttr(node, "data-card-id") === String(card.card_id));
      if (exact) return exact;
    }
    if (card && card.slot) {
      const bySlot = animFind(
        row, (node) => animAttr(node, "data-slot") === String(card.slot));
      if (bySlot) return bySlot;
    }
    return row;
  }
  if (zone === "judge") {
    const row = animZoneRow(seat, "judge");
    if (!row) return null;
    if (card && card.card_id !== undefined) {
      const exact = animFind(
        row, (node) => animAttr(node, "data-card-id") === String(card.card_id));
      if (exact) return exact;
    }
    const empty = animFind(
      row,
      (node) => animAttr(node, "data-slot") === "judge" && nodeHasClass(node, "empty"),
    );
    return empty || row;
  }
  if (zone === "hero") {
    // 星甘宁票 02 / 06：「铃」（手牌等价区）在**两处**并存——手牌行右侧的额外手牌区，与自己
    // 座位武将块里的「锦帆 N」区行（用户 2026-12-07 窗口② 裁定：两块都画）。故自己的先按
    // `data-card-id` 在 `#t-hand-extra` 里找那张牌、找不到退回容器；其他座位按区键找那一行，
    // 落点取 `.hero-zone-tag` 标签节点（牌面只在悬停预览里画）。
    const own = seat === null || seat === animMySeat();
    const extra = own ? $("t-hand-extra") : null;
    if (extra && card && card.card_id !== undefined && card.card_id !== null) {
      const exact = animFind(
        extra, (node) => animAttr(node, "data-card-id") === String(card.card_id));
      if (exact) return exact;
    }
    const row = animZoneRow(seat, "hero", animHeroZoneSkillId(ref));
    if (row) return animFind(row, (node) => nodeHasClass(node, "hero-zone-tag")) || row;
    // 自己座位：找不到那张也退回额外区容器（牌可能是刚被移走的，容器仍在）。
    return extra || animSeatNode(seat);
  }
  return null;
}

/** 起点 = **起飞时真实所在的位置**（D2）：在舞台上就从舞台卡出发，否则从来源区锚点。 */
function animSourceNode(record) {
  const cards = (record && record.cards) || [];
  const from = (record && record.from_zone) || {};
  for (const card of cards) {
    const staged = card && card.card_id !== undefined ? animStageCard(card.card_id) : null;
    if (staged) return staged;
  }
  const anchor = animAnchorFor(from, cards[0] || null);
  if (anchor) return anchor;
  if (String(from.zone) === "processing") return $("t-processing");
  return null;
}

/* ------------------------------------------------------------ 层上的读法 */

function animLayer() {
  return $("t-anim-flights");
}

function animMarkMissing(which) {
  const layer = animLayer();
  if (layer) layer.setAttribute("data-anim-missing", String(which));
}

function animMarkUnregistered(record) {
  const layer = animLayer();
  if (!layer) return;
  const to = record && record.to_zone ? record.to_zone.zone : "?";
  layer.setAttribute("data-anim-unregistered", `${(record && record.reason) || "?"}->${to}`);
}

function animResetReadings() {
  const layer = animLayer();
  if (!layer) return;
  layer.removeAttribute("data-anim-missing");
  layer.removeAttribute("data-anim-unregistered");
}

/* ------------------------------------------------------------ 飞行器 */

/** 牌面副本：有牌面就画真卡面（隐藏侧画牌背「?」）。 */
function animFlightNode(card, hidden) {
  let node;
  if (!hidden && card && card.card_id !== undefined && typeof cardFaceNode === "function") {
    node = cardFaceNode(card, { static: true });
  } else {
    node = document.createElement("div");
    node.className = "card face unknown";
    node.textContent = "?";
    node.setAttribute("data-anim-hidden", "true");
  }
  node.classList.add("anim-flight");
  // 位置写死：起飞时量一次，之后不跟随任何重绘（D1）。
  node.style.position = "absolute";
  node.style.left = "0";
  node.style.top = "0";
  node.style.margin = "0";
  node.style.transformOrigin = "50% 50%";
  node.style.pointerEvents = "none";
  node.tabIndex = -1;
  return node;
}

/** 一只飞行器：起飞时量一次起 / 落点矩形，位置写死成 left/top + translate 动画。 */
function animSpawn(layer, layerRect, plan, card, index, toRect) {
  const node = animFlightNode(card, plan.hidden || !card);
  layer.appendChild(node);
  const own = animRect(node) || { width: 88, height: 124 };
  const width = own.width || 88;
  const height = own.height || 124;
  const fromRect = plan.sourceRect;
  // 小锚点（牌堆 / 弃牌计数）出来的牌略缩一点，免得盖满整行顶栏。
  const fromScale = fromRect.width < width * 0.6 ? 0.72 : 1;
  const startX = fromRect.left - layerRect.left + fromRect.width / 2 - width / 2;
  const startY = fromRect.top - layerRect.top + fromRect.height / 2 - height / 2;
  const endX = toRect.left - layerRect.left + toRect.width / 2 - width / 2;
  const endY = toRect.top - layerRect.top + toRect.height / 2 - height / 2;

  // D5：N 张同时起飞时沿**路径法向**散开，免得 N 张精确叠成一张。
  const count = Math.max(1, Number(plan.count) || 1);
  const fanPx = Math.max(0, Number(animConfig.fan_px) || 0);
  const offset = count > 1 ? (index - (count - 1) / 2) * fanPx : 0;
  const dx = endX - startX;
  const dy = endY - startY;
  const length = Math.max(1, Math.hypot(dx, dy));
  const normalX = (-dy / length) * offset;
  const normalY = (dx / length) * offset;
  node.style.left = `${startX + normalX}px`;
  node.style.top = `${startY + normalY}px`;

  // D7：base 同时是动画缩放因子（50ms 档 = 0.5×、300ms 档 = 3×）。`plan.scale` 由
  // `session.js` 的当前档位传入；`delayOf` 的等待与这里的 WAAPI 时长用同一个 scale，
  // 否则 50ms 档会"动画没播完就轮到下一条"、300ms 档会"牌已落位还在空等"。
  const scale = Number(plan.scale) > 0 ? Number(plan.scale) : 1;
  // 2026-12-14 手感批（B+C）：缩放后过同一个钳口（与 `session.js:delayOf` 的等待同源）。
  const total = animFlightClampMs(Math.max(0, Number(plan.duration) || 0) * scale);
  const fanMs = Math.max(0, Number(animConfig.fan_ms) || 0) * scale;
  const fanDelay = count > 1 ? Math.round((fanMs * index) / (count - 1)) : 0;
  const delay = Math.round((Number(plan.replaceDelay) || 0) * scale) + fanDelay;
  node.setAttribute("data-anim-kind", plan.kind);
  node.setAttribute("data-anim-index", String(index));
  // 落点是别人的手牌区 ⇒ 飞行过程**不要淡到看不见**、末帧也别缩小：停在落点原尺寸上，
  // 落地后再用固定 1s 淡出收尾（票 `card-flight-linger` 01 的 §3）。
  const linger = animShouldLinger(plan.record);
  if (linger) node.setAttribute("data-anim-linger", "hand");
  const remove = () => {
    if (node.parentNode) node.parentNode.removeChild(node);
  };
  if (typeof node.animate !== "function") {
    remove();
    return null;
  }
  const animation = node.animate(
    [
      { transform: `translate(0px, 0px) scale(${fromScale})`, opacity: 1, offset: 0 },
      {
        transform: `translate(${dx * 0.55 + normalX * 0.2}px, ${dy * 0.55 + normalY * 0.2}px)`
          + ` scale(${(1 + fromScale) / 2})`,
        opacity: 1,
        offset: 0.55,
      },
      {
        // 淡出那一档不缩小（末帧 = 落点原尺寸），否则"停在对手手牌上"看起来还是缩小。
        transform: linger
          ? `translate(${dx}px, ${dy}px) scale(1)`
          : `translate(${dx}px, ${dy}px) scale(.55)`,
        opacity: linger ? 1 : 0.05,
        offset: 1,
      },
    ],
    {
      duration: total,
      delay,
      easing: "cubic-bezier(.32,.72,.35,1)",
      fill: "forwards",
    },
  );
  // 落地淡出：第二段**只动 opacity**。WAAPI 对不同属性分别合成，飞行段 `fill: "forwards"`
  // 定格的 transform 不会被它改掉（不缩、不回跳）；时长固定 1s、不乘 `plan.scale`。
  const fadeOut = () => {
    const fade = node.animate(
      [{ opacity: 1 }, { opacity: 0 }],
      { duration: ANIM_LINGER_FADE_MS, easing: "linear", fill: "forwards" },
    );
    if (!fade) {
      remove();
      return;
    }
    fade.onfinish = remove;
    fade.oncancel = remove;
  };
  if (animation) {
    // 两个动画都挂在同一个节点上；`oncancel` 只在节点仍挂载时摘（``remove`` 自己判）。
    const finish = linger ? fadeOut : remove;
    // `onFinish`（票 04 的交换）接在既有的收尾之后：交换的「落地翻开」要等飞行真的到头，
    // 而收尾（淡出 / 摘节点）不能被跳过。
    animation.oncancel = remove;
    animation.onfinish = typeof plan.onFinish === "function"
      ? (event) => {
        finish(event);
        plan.onFinish();
      }
      : finish;
  }
  return node;
}

/* ------------------------------------------------------------ 交换手牌（票 04） */

/** 交换手牌的飞行计划：**两条腿**（a → b、b → a）同时起飞，每张牌的可见性只看查看者。
 *
 * 记录是**一条** `hand_swap`（只有座位与张数、没有牌 id）：
 *
 * - **旁观者**（查看者不是 a / b）⇒ 两条腿全是牌背（"双方未知手牌同时移动到另一方"）；
 * - **参与交换的本人** ⇒ 自己那一腿是自己的**名牌**（服务端按查看者补的 `swap_out`；
 *   缺它时退回 live view 里自己的手牌），对方那一腿仍是牌背；落地那一刻由
 *   `plan.onLanded` 把 `swap_in` 的牌面补进手牌区（"然后显示是什么牌"）。
 *
 * 严格按可见性：牌面只可能出现在"查看者本来就看得见"的一侧——自己的牌（换出）与
 * 服务端只发给本人的 `swap_in`（换入）。第三人拿不到任何 id，连一张正面都画不出来。
 *
 * 起跑点 = 各自的手牌锚点（自己的 `#t-hand` / 别人的「手牌 N」）；落点等重绘之后由
 * :func:`animLaunchSwap` 再量（与 `animLaunchFlight` 同一姿态）。
 */
function animPlanSwap(record, base = 100) {
  try {
    if (!record || record.kind !== "delta" || record.delta_type !== "hand_swap") return null;
    // 与牌移动同一姿态：一条交换是"牌移动类"记录，重置上一条留下的读法标记。
    animResetReadings();
    const a = Number(record.a);
    const b = Number(record.b);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return null;
    const duration = animRawDuration("gain");
    if (!(duration > 0)) return null;
    const numericBase = Number(base);
    const scale = Number.isFinite(numericBase) && numericBase > 0 ? numericBase / 100 : 1;
    const my = animMySeat();
    const mine = my === a || my === b;
    const view = state.liveView || state.view;
    const before = (view && view.snapshot && view.snapshot.self_hand) || [];
    const outCards = mine
      ? (Array.isArray(record.swap_out) ? record.swap_out : before)
      : [];
    const reveal = mine && Array.isArray(record.swap_in) ? record.swap_in : null;
    const legs = [];
    const addLeg = (fromSeat, toSeat, count) => {
      const number = Math.max(0, Number(count) || 0);
      if (!number) return;
      const sourceRect = animRect(animHandAnchor(fromSeat));
      if (!sourceRect) {
        animMarkMissing("source");
        return;
      }
      legs.push({
        fromSeat,
        toSeat,
        count: number,
        sourceRect,
        // 只有**自己的牌**有牌面；对面那几张对查看者是不认识的（牌背）。
        cards: fromSeat === my ? outCards : [],
        hidden: fromSeat !== my,
        // 落进**自己的**手牌区那一腿，落地后要翻开（`swap_in` 只有本人拿得到）。
        reveals: toSeat === my && Boolean(reveal),
        // 合成一条只有落点的记录：`animSpawn` 的「落在别人手牌区就多停 1s 淡出」
        // 读的就是这一格。
        record: { ...record, to_zone: { zone: "hand", seat: toSeat } },
      });
    };
    addLeg(a, b, record.a_lost);
    addLeg(b, a, record.b_lost);
    if (!legs.length) return null;
    return { kind: "swap", record, legs, duration, scale, reveal };
  } catch (error) {
    return null;
  }
}

/** 重绘之后调用：量落点、两条腿**同时**起飞；落地时把 `swap_in` 的牌面交回去。
 *
 * 返回实际出生的飞行器数量。`plan.onLanded` 由调用方（`session.js`）挂上——飞行层不碰
 * live view / 不重绘，只回答"到点了"。
 */
function animLaunchSwap(plan) {
  if (!plan) return 0;
  const layer = animLayer();
  if (!layer) return 0;
  try {
    const layerRect = animRect(layer) || { left: 0, top: 0, width: 0, height: 0 };
    let spawned = 0;
    let waiting = 0;
    let landed = false;
    const land = () => {
      if (landed) return;
      landed = true;
      if (typeof plan.onLanded === "function") plan.onLanded();
    };
    for (const leg of plan.legs) {
      const toRect = animRect(animAnchorFor({ zone: "hand", seat: leg.toSeat }, null));
      if (!toRect) {
        animMarkMissing("destination");
        continue;
      }
      let remaining = 0;
      const legPlan = {
        kind: "swap",
        record: leg.record,
        cards: leg.cards,
        hidden: leg.hidden,
        count: leg.count,
        duration: plan.duration,
        scale: plan.scale,
        sourceRect: leg.sourceRect,
        replaceDelay: 0,
        onFinish: leg.reveals
          ? () => {
            if (remaining > 0) remaining -= 1;
            if (remaining === 0) land();
          }
          : null,
      };
      for (let index = 0; index < legPlan.count; index += 1) {
        const card = legPlan.cards[index] || null;
        const node = animSpawn(layer, layerRect, legPlan, card, index, toRect);
        if (!node) continue;
        spawned += 1;
        if (leg.reveals) {
          remaining += 1;
          waiting += 1;
        }
      }
    }
    // 没有可等的落点（没有飞行器 / 没有换入的那一腿）⇒ 立即交回，别让手牌空等。
    if (!waiting) land();
    return spawned;
  } catch (error) {
    return 0;
  }
}

/* ------------------------------------------------------------ 阶段 / 回合飘字（票 04 / D10） */

/** 六个阶段的中文名：`<名字>开始`（D10 的六种）。
 *
 * 表驱动，两个入口都归这一张表：
 *
 * - `PHASE_<名字>_START`：摸牌 / 出牌 / 弃牌三个阶段发这个边界；
 * - `PHASE_<名字>`（**阶段体**，见 :data:`PHASE_FLOAT_BODY_STARTS`）：准备 / 判定 / 结束三个
 *   阶段的 `_START` 在 `sgs/timing/enum.py` 的 `EMPTY_LOG` 里（枚举位保留、不 dispatch、
 *   不进记录流），引擎只在阶段起点发阶段体。故这三个阶段读阶段体，六个阶段才都画得出
 *   「XX阶段开始」（M6 报障 3；不重开"阶段边界要不要 dispatch"的既有裁定）。
 */
const PHASE_FLOAT_LABELS = {
  PREPARE: "准备阶段",
  JUDGE: "判定阶段",
  DRAW: "摸牌阶段",
  PLAY: "出牌阶段",
  DISCARD: "弃牌阶段",
  FINISH: "结束阶段",
};

/** 阶段体时机 → 同一张阶段表的键：只有 `_START` 在 `EMPTY_LOG` 的三个阶段。
 *
 * **不要**把 `PHASE_DRAW` / `PHASE_PLAY_IDLE` / `PHASE_DISCARD` 也映射进来——那三个阶段
 * 本来就有 `_START`，映射阶段体会让一个阶段出两次飘字。
 */
const PHASE_FLOAT_BODY_STARTS = {
  PHASE_PREPARE: "PREPARE",
  PHASE_JUDGE: "JUDGE",
  PHASE_FINISH: "FINISH",
};

const PHASE_FLOAT_START_RE = /^PHASE_([A-Z]+)_START$/;

/** 定位的设计单位：判定 / 装备区上方的空隙、夹进壳内的边距、淡出时上浮的距离。 */
const PHASE_FLOAT_GAP_UNITS = 6;
const PHASE_FLOAT_MARGIN_UNITS = 6;
const PHASE_FLOAT_RISE_UNITS = 20;

/** 阶段飘字层：与飞行层同形的覆盖层，**第一次飘字时**由本文件建出来（不改 index.html）。
 *
 * 层随 `#table-shell` 走，层级 17（高于技能名飘字 16、低于飞行器 18 与弹窗 60）。
 * 壳 / 座位在每次重绘都会被重建，但层不在它们里面，故不会被一次 commit 抹掉。
 */
function animPhaseLayer() {
  const shell = $("table-shell");
  const existing = $("t-anim-phase");
  if (existing && existing.parentNode === shell) return existing;
  if (!shell) return null;
  const layer = existing || document.createElement("div");
  layer.id = "t-anim-phase";
  layer.className = "anim-phase-layer";
  layer.setAttribute("aria-hidden", "true");
  shell.appendChild(layer);
  return layer;
}

/** 该座位**判定 / 装备区上方**的锚点（D10）：对手 = 右侧判定行（没有就装备格），
 *  自己 = `#t-self-zones`（判定 + 装备整块，住在底部自己面板的最右）。
 *
 *  刻意**不**用武将块：武将块正上方是技能名飘字（U3-04 / D9），两层各走各的锚，
 *  于是同座位"发动技能 + 阶段切换"同时发生时也不会叠在一起。
 */
function animPhaseAnchor(seat) {
  const number = Number(seat);
  if (number === animMySeat()) {
    const zones = $("t-self-zones");
    return zones ? { node: zones, source: "self-zones" } : null;
  }
  const judge = animZoneRow(number, "judge");
  if (judge) return { node: judge, source: "judge-row" };
  const equip = animZoneRow(number, "equip");
  if (equip) return { node: equip, source: "equip-rows" };
  return null;
}

/** 一条 `timing` 记录的座位：`record.actor`；为 null（帧外时机的兜底）时退回当前座位。 */
function animPhaseSeat(record) {
  const actor = record ? record.actor : null;
  if (actor === null || actor === undefined) return animMySeat();
  const number = Number(actor);
  return Number.isFinite(number) ? number : animMySeat();
}

/** 一条 `timing` 记录的飘字文本；不归本层负责的时机返回 `null`（零动作）。
 *
 * `TURN_START` 的武将名走接入层**已有**的展示名（`heroNameOf`），前端不新建映射；
 * 拿不到名字（`（无武将）` / 空串）时退回座位号（票面验收）。
 */
function animPhaseText(timing, seat) {
  const match = PHASE_FLOAT_START_RE.exec(timing);
  if (match) {
    const label = PHASE_FLOAT_LABELS[match[1]];
    return label ? `${label}开始` : null;
  }
  // 准备 / 判定 / 结束：`_START` 在 EMPTY_LOG 不 dispatch，读阶段体（同一张表、同一句文案）。
  const body = PHASE_FLOAT_BODY_STARTS[timing];
  if (body) {
    const label = PHASE_FLOAT_LABELS[body];
    return label ? `${label}开始` : null;
  }
  if (timing === "TURN_START") {
    const view = tableViewForRender();
    const player = playerAt(view, seat);
    const name = player ? String(heroNameOf(player, view) || "").trim() : "";
    // 与 `log.js:zoneLabel` 同一条 fail-closed：`heroNameOf` 在目录查不到时会退回
    // **引擎 id**，那不是武将名——别把 `jie_liubei` 这种串写进玩家文案，退回座位号。
    const assigned = view ? String(heroIdAt(view, seat) || "").trim() : "";
    const named = name && name !== "（无武将）" && name !== assigned ? name : "";
    return `轮到 ${named || `座位 ${seat}`}`;
  }
  return null;
}

/** 放一枚阶段飘字：位置 / 寿命 / 动画都在这里定，**不排计时器、不碰播放时钟**。
 *
 * 锚点中心 = `left`（CSS 的 `translate(-50%, -100%)` 把它读成水平中心），锚点上沿留
 * 一个空隙后 = `top`（= 飘字的**底边**）。贴边的座位夹进壳内：自己的判定 / 装备区在最右，
 * 不夹会顶出 `#table-shell`；夹到了就在节点上留 `data-anim-phase-clamped=left|right`。
 */
function animShowPhaseFloat(seat, text, timing) {
  const layer = animPhaseLayer();
  const shell = $("table-shell");
  const anchor = animPhaseAnchor(seat);
  if (!layer || !shell || !anchor) return null;
  const shellRect = animRect(shell);
  const layerRect = animRect(layer) || shellRect;
  const anchorRect = animRect(anchor.node);
  const lifetime = Number(animConfig.phase_float_ms);
  if (!shellRect || !layerRect || !anchorRect || !(lifetime > 0)) return null;

  const dsu = designUnitOf(shell);
  const margin = PHASE_FLOAT_MARGIN_UNITS * dsu;
  const node = document.createElement("div");
  node.className = "anim-phase-float";
  node.textContent = text;
  node.setAttribute("data-anim-phase-seat", String(seat));
  node.setAttribute("data-anim-phase-timing", String(timing));
  node.setAttribute("data-anim-phase-anchor", anchor.source);
  layer.appendChild(node);

  // 先量自己的宽度再夹：宽度由文本决定（CSS 的 padding / 字号都是设计单位）。
  const half = ((animRect(node) || {}).width || 0) / 2;
  const minLeft = margin + half;
  const maxLeft = (Number(shellRect.width) || 0) - margin - half;
  let left = anchorRect.left - layerRect.left + (Number(anchorRect.width) || 0) / 2;
  let clamped = "";
  if (maxLeft >= minLeft) {
    if (left > maxLeft) {
      left = maxLeft;
      clamped = "right";
    } else if (left < minLeft) {
      left = minLeft;
      clamped = "left";
    }
  }
  node.style.left = `${Math.round(left)}px`;
  node.style.top = `${Math.round(anchorRect.top - layerRect.top - PHASE_FLOAT_GAP_UNITS * dsu)}px`;
  if (clamped) node.setAttribute("data-anim-phase-clamped", clamped);

  const remove = () => {
    if (node.parentNode) node.parentNode.removeChild(node);
  };
  if (typeof node.animate !== "function") {
    // 没有 Web Animations 就不留一枚永久节点（纯视觉层，退化成"不显示"）。
    remove();
    return null;
  }
  const fadeIn = Math.round(4 * dsu);
  const rise = Math.round(PHASE_FLOAT_RISE_UNITS * dsu);
  const animation = node.animate(
    [
      { opacity: 0, transform: `translate(-50%, -100%) translateY(${fadeIn}px)` },
      { opacity: 1, transform: "translate(-50%, -100%)", offset: 0.18 },
      { opacity: 1, transform: "translate(-50%, -100%)", offset: 0.7 },
      { opacity: 0, transform: `translate(-50%, -100%) translateY(-${rise}px)` },
    ],
    { duration: lifetime, easing: "ease-out", fill: "forwards" },
  );
  if (animation) {
    animation.onfinish = remove;
    animation.oncancel = remove;
  }
  return node;
}

/* ------------------------------------------------------------ 钩子（session.js 调用） */

/** 起飞前调用：登记 / 不飞判定 + **量一次源矩形**。任何异常都吞掉（不阻塞播放时钟）。
 *
 * ``base`` = 牌桌当前步长档（`session.js` 传 `state.eventDelayMs`；缺省 100）。D7 规定
 * base 同时是**动画缩放因子**：50ms 档 = 0.5×、300ms 档 = 3×。这里把 scale 记进 plan，
 * `animSpawn` 用它缩 WAAPI 的 `duration` / `delay`——否则只是缩间隔，动画本身不变长。
 */
function animPlanFlight(record, base = 100) {
  try {
    if (!record || record.kind !== "delta" || record.delta_type !== "card_move") return null;
    // 读法只对**牌移动**重置：一条缺失 / 未登记的读法留给下一次牌移动（与烟测），
    // 不被夹在中间的时机 / 帧记录顺手抹掉。
    animResetReadings();
    const rule = animRuleForRecord(record);
    if (!rule) {
      animMarkUnregistered(record);
      return null;
    }
    if (rule.kind === null) {
      // 装备牌的使用段（票 06）：这一刻还没重绘，牌还在手牌里 ⇒ 记下手牌锚点；
      // 置入装备区 / 取消收尾那一条从它起跑（见 animTakeHandAnchor）。
      if (rule.equipment === true) animRememberHandAnchor(record);
      return null;
    }
    const count = animCountOf(record);
    const duration = animRawDuration(rule.kind);
    if (duration <= 0 || count <= 0) return null;
    // 起点（票 06 §3）：接在被抑制的装备使用段之后的那条移动，从**记忆里的手牌锚点**
    // 起跑（落位 / 弃置即消费）；否则照旧取"起飞那一刻真实所在的位置"（D2）。
    const remembered = animTakeHandAnchor(record);
    const sourceRect = remembered ? remembered.rect : animRect(animSourceNode(record));
    if (!sourceRect) {
      animMarkMissing("source");
      return null;
    }
    const cards = (record.cards || []).slice();
    const numericBase = Number(base);
    const scale = Number.isFinite(numericBase) && numericBase > 0 ? numericBase / 100 : 1;
    return {
      kind: rule.kind,
      record,
      cards,
      // 整条都没有牌面（纯隐藏移动）⇒ 全部画牌背；混合交换由 `cards[index]` 缺项
      // 逐只决定（见 `animLaunchFlight`）。
      hidden: cards.length === 0,
      count,
      duration,
      scale,
      sourceRect,
      replaceDelay: rule.kind === "replace_out"
        ? Math.round(duration * ANIM_REPLACE_OUT_DELAY)
        : 0,
    };
  } catch (error) {
    return null;
  }
}

/** 落位飞行发起处的那一声「装备置入音效」（票 06 / spec D9）。
 *
 * 调用点**只有这一处**（`tests/test_web_static.py` 钉）：置入**装备区**的那条飞行真的起飞了
 * （`spawned > 0`）才响，一次落位 = 一声（同一条记录 N 张也只响一次；顶替时旧装备那条
 * `replace_out` 不响）。播不播由 `SgsCardVoice` 自己按「♪」开关判——开关状态由
 * `sfx-ui.js` 单向灌进语音模块，本文件不读它（单向缝）。
 */
function animPlayPlaceEquip(plan) {
  const to = plan && plan.record && plan.record.to_zone ? plan.record.to_zone.zone : "";
  if (plan.kind !== "place_equip" || to !== "equip") return;
  if (typeof SgsCardVoice === "undefined" || !SgsCardVoice) return;
  if (typeof SgsCardVoice.playPlaceEquip !== "function") return;
  SgsCardVoice.playPlaceEquip();
}

/** 重绘之后调用：量落点并**同步**起飞。返回实际出生的飞行器数量。 */
function animLaunchFlight(plan) {
  if (!plan) return 0;
  const layer = animLayer();
  if (!layer) return 0;
  try {
    const layerRect = animRect(layer) || { left: 0, top: 0, width: 0, height: 0 };
    let spawned = 0;
    for (let index = 0; index < plan.count; index += 1) {
      // 第 index 张牌：只有 `cards` 里真给出来的才有牌面；``cards`` 之后的那些是
      // **被裁成张数的**（隐藏移动整条为空 / 混合交换只发公开的那几张，票 12）⇒
      // 不拿最后一张有牌面的牌去顶替，交给 `animFlightNode` 画牌背「?」。
      const card = plan.cards[index] || null;
      const toRect = animRect(animAnchorFor(plan.record.to_zone, card));
      if (!toRect) {
        animMarkMissing("destination");
        continue;
      }
      try {
        if (animSpawn(layer, layerRect, plan, card, index, toRect)) spawned += 1;
      } catch (error) {
        /* 单只失败不影响其余牌，也不影响播放时钟。 */
      }
    }
    // 落位那一条：飞行真的起飞了才响「装备置入音效」（票 06 的唯一调用点）。
    if (spawned > 0) animPlayPlaceEquip(plan);
    return spawned;
  } catch (error) {
    return 0;
  }
}

/* 阶段 / 回合飘字（D10）：只放画面——`durationOf` 对非牌移动恒为 0，步长照旧只吃 base。
 * 任何异常都吞掉（缺失锚点 / 座位 / 层时静默跳过），绝不阻塞播放时钟。 */
function animPlanPhase(record) {
  try {
    if (!record || record.kind !== "timing") return null;
    const timing = String(record.timing || "");
    const seat = animPhaseSeat(record);
    const text = animPhaseText(timing, seat);
    if (text === null) return null;
    return animShowPhaseFloat(seat, text, timing);
  } catch (error) {
    return null;
  }
}

/* 页面启动即读时间表；失败 / 缺键的提示由 animLoadConfig 写一行。
 * `animReady` 是"时间表已生效"的公开口（票 02 的初始档位经 `animOnConfig` 订阅，
 * 需要等待启动的调用方 / 测试用它）。 */
const animReady = animLoadConfig();

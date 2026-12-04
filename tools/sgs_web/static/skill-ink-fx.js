"use strict";
/* ============================================================================
   skill-ink-fx.js —— 技能发动的水墨艺术字：排播 / 合成 / 清理

   演出本体在 `fx-skill-ink.js`（素材包原件，只加了一行 `"use strict";`），音效在
   `sfx-skill-ink.js`。本文件只做三件事：**什么时候放**、**画在哪**、**什么时候摘**。

   fx-layer-merge 票 01 起**没有自己的可见画布**：每场演出画在一张按武将块大小的**离屏
   舞台**上，由 `fx-stage.js` 按 `FX_STAGE_ORDER`（墨字排最后 = 仍压在最上面）合成进共享
   画布 `#t-fx-stage`。墨字只登记 paint / acquire / release，不再自己起 rAF、不再往 DOM
   里挂 canvas；不透明度改成合成时的 `globalAlpha`（层上 `data-skill-ink-alpha` 读数与
   旧的 `canvas.style.opacity` 是同一条曲线）。

   口径（ink-table-skin 票 03，用户 2026-11-13 裁定）：
     - 整段 **1.8s**。素材内部时间表是 2.05s，按契约由本文件把秒数乘 `2050/1800`
       再交给 `draw()`——**不改模块内部常数**。
     - 不透明度从真实 **0.53s**（= 朱印落完）起线性 1 → 0.55，止于 **1.28s**
       （= 素材内部 `fadeAt 1.46` 的同比位置），其后由模块自己的化墨收尾。
     - **位置一动不动**：离屏舞台的框只量一次武将块矩形，合成时按那次量到的绝对矩形换算，
       之后不动位移也不动缩放——不继承金色飘字那套"2s 上浮 20 设计单位"。
     - 四类载体（`HERO` / `EQUIPMENT` / `MARKER` / `CARD_TAG`）一律用墨，不做区分。
     - **不登记 `registerPlaybackHold`**：技能是高频事件，冻住记录流会让牌桌干等 1.8s。
   ============================================================================ */

/** 整段时长 / 喂给素材的秒数缩放（素材 2.05s → 现网 1.8s，同比压缩四拍）。 */
const SKILL_INK_TOTAL_MS = 1800;
const SKILL_INK_TIME_SCALE = 2050 / 1800;

/** 外部不透明度：`at` 起线性降到 `end`，`to` 之后保持（剩下的交给模块的化墨）。 */
const SKILL_INK_FADE_AT = 0.53;
const SKILL_INK_FADE_TO = 1.28;
const SKILL_INK_FADE_END = 0.55;

/** 在播的场：`{seat, name, canvas(离屏舞台), fx, startedAt, box(绝对矩形), alpha(最近一帧)}`。 */
let skillInkPlays = [];

/** 墨字在共享画布上**占着位**吗（fx-layer-merge 票 01）。墨字没有寿命计时器（摘层靠 paint
 *  推进），所以它比别的两层多一条：没有共享画布就不能开演（否则永远没人推进它）。 */
let skillInkStageHeld = false;

/** 技能墨字层：与其它演出层同档（z19），DOM 排在 `#t-death-fx` 之后 ⇒ 画在最上面。
 *  合并后它不再挂 canvas，只剩读数（`data-skill-ink*`）与"位置 / 寿命归墨字排播层"这一半。 */
function skillInkLayer() {
  return $("t-skill-ink");
}

/** 墨字**报个到**（幂等；`typeof` 守卫与 `fxStage` 其它调用点同口径）。 */
function skillInkHoldStage() {
  if (skillInkStageHeld) return;
  skillInkStageHeld = true;
  if (typeof fxStageAcquire === "function") fxStageAcquire();
}

/** 墨字**销号**（幂等）：最后一场摘掉时引用计数 -1，共享画布全空才由 `fx-stage.js` 摘掉。 */
function skillInkDropStage() {
  if (!skillInkStageHeld) return;
  skillInkStageHeld = false;
  if (typeof fxStageRelease === "function") fxStageRelease();
}

/** 演出自己的时钟：**必须**与 `requestAnimationFrame` 回调的时间戳同源（都是
 * `performance.now()` 的相对毫秒）——绝不能混 `stageNow()`（那是 `Date.now()` 的纪元毫秒，
 * 两者相减是巨大的负数，画面会永远画在"第负几十万秒"上，而且永远到不了摘层点）。
 * 没有 `performance` 的老环境退回 `Date.now()`，并把 rAF 的时间戳一起当成同一把尺子用。 */
function skillInkClock() {
  if (window.performance && typeof window.performance.now === "function") return window.performance.now();
  return Date.now();
}

/** 某一刻该给这一场的合成不透明度（秒；真实秒，不是素材秒）。 */
function skillInkOpacityAt(seconds) {
  if (seconds <= SKILL_INK_FADE_AT) return 1;
  if (seconds >= SKILL_INK_FADE_TO) return SKILL_INK_FADE_END;
  const k = (seconds - SKILL_INK_FADE_AT) / (SKILL_INK_FADE_TO - SKILL_INK_FADE_AT);
  return 1 + (SKILL_INK_FADE_END - 1) * k;
}

/** 层的可断言读数（画布像素不可断言，名字 / 座位 / 不透明度只能挂在这里）。
 *
 * 合并前这三样挂在**每场的 canvas** 上（`data-skill-ink-name` / `-seat` / `style.opacity`）；
 * 现在一场一张 DOM 画布都没有了，读法改成**层上按在播序**的列表：
 * `data-skill-ink` = 场数、`data-skill-ink-seat` = 第一场的座位（旧口径保留）、
 * `data-skill-ink-names` / `-seats` = 逗号分隔、`data-skill-ink-alpha` = 第一场当前不透明度。
 */
function skillInkMark() {
  const layer = skillInkLayer();
  if (!layer || !layer.setAttribute) return;
  layer.setAttribute("data-skill-ink", String(skillInkPlays.length));
  if (!skillInkPlays.length) {
    layer.removeAttribute("data-skill-ink-seat");
    layer.removeAttribute("data-skill-ink-names");
    layer.removeAttribute("data-skill-ink-seats");
    layer.removeAttribute("data-skill-ink-alpha");
    return;
  }
  layer.setAttribute("data-skill-ink-seat", String(skillInkPlays[0].seat));
  layer.setAttribute("data-skill-ink-names", skillInkPlays.map((play) => play.name).join(","));
  layer.setAttribute("data-skill-ink-seats", skillInkPlays.map((play) => String(play.seat)).join(","));
  layer.setAttribute("data-skill-ink-alpha", Number(skillInkPlays[0].alpha ?? 1).toFixed(3));
}

/** 每帧只刷不透明度那一枚读数（变了才写；一场 1.8s 里最多几十次）。 */
function skillInkMarkAlpha() {
  const layer = skillInkLayer();
  const first = skillInkPlays[0];
  if (!layer || !first || !layer.setAttribute) return;
  const text = Number(first.alpha).toFixed(3);
  if (layer.getAttribute("data-skill-ink-alpha") !== text) {
    layer.setAttribute("data-skill-ink-alpha", text);
  }
}

/** 摘掉一场：从在播表里除名、刷读数；本层空了就销号（共享画布全空才摘）。 */
function skillInkDrop(play) {
  if (!play) return;
  skillInkPlays = skillInkPlays.filter((item) => item !== play);
  if (!skillInkPlays.length) skillInkDropStage();
  skillInkMark();
}

/** `fx-stage.js` 登记表里的绘制口（fx-layer-merge 票 01）：推进每一场、摘到点的、把还在
 *  播的按 `globalAlpha` 合成到共享画布上。
 *
 * 时间戳缺省回落到 `skillInkClock()`（烟测垫片的 rAF 只登记、调用时不带时间戳）；早于起点
 * 的负数夹到 0（别让一根坏时间戳把画面顶掉）。`box` 是开演时量一次的**绝对**矩形，这里
 * 按共享层当时的位置换算成画布坐标——两条都 `inset:0` 于同一只壳，量一次就够。
 */
function skillInkPaint(ctx, view, frame) {
  if (!skillInkPlays.length) return;
  const stage = typeof fxStageLayer === "function" ? fxStageLayer() : null;
  const stageRect = rectOf(stage || skillInkLayer());
  if (!stageRect) return;
  const now = Number.isFinite(Number(frame)) ? Number(frame) : skillInkClock();
  for (const play of skillInkPlays.slice()) {
    const seconds = Math.max(0, now - play.startedAt) / 1000;
    if (seconds >= SKILL_INK_TOTAL_MS / 1000) {
      skillInkDrop(play);
      continue;
    }
    const alpha = skillInkOpacityAt(seconds);
    play.alpha = alpha;
    if (!play.fx) continue;   /* 测试缝（没有烘焙）：照样走时钟与摘层，只是不画 */
    try {
      play.fx.draw(seconds * SKILL_INK_TIME_SCALE);
    } catch (error) {
      /* 装饰层不许把牌桌带走：画崩了就当场摘掉，下一次发动照常。 */
      skillInkDrop(play);
      continue;
    }
    ctx.globalAlpha = alpha;
    ctx.drawImage(
      play.canvas,
      play.box.left - stageRect.left,
      play.box.top - stageRect.top,
      play.box.width,
      play.box.height,
    );
  }
  ctx.globalAlpha = 1;
  skillInkMarkAlpha();
}

/**
 * 一条 `skill_event` 的墨字演出（`effects.js:playSkillEvent` 末尾调）。
 *
 * 只认 `seat` / `name` 两件事：载荷里没有载体字段，而裁定是**四类载体一律用墨**，
 * 所以这里不判载体、不查表。`typeof` 守卫是为了"只加载了 effects.js 的探针"不炸。
 */
const skillInkDiag = {
  calls: 0, noModule: 0, badSeat: 0, badName: 0, noLayer: 0, noBlock: 0, noRect: 0,
  // fx-layer-merge 票 01：没有共享画布（回放页 / 首屏，或只加载了本文件的探针）⇒ 不开演。
  noStage: 0,
  created: 0,
};
/* 排播自检读数（烟测 / 实机诊断；不参与演出）。挂在 window 上，而非常量位置——
 * 顶层 `window.x = const` 会踩 TDZ。 */
window.skillInkDiag = skillInkDiag;

function skillInkFxPlay(event) {
  skillInkDiag.calls += 1;
  /* 测试缝：烟测垫片跑的是**没有像素**的假 2D 上下文，而这版烘焙在 Node 的 vm 里比
   * Chromium 慢约 35 倍（实测 135ms → 4.5s；套件一次要烘一百多次，会把 70 秒的烟测拖成
   * 12 分钟）。垫片只断言 DOM / 生命周期、不断言像素，故用 `window.__sgsNoInkBake`
   * 跳过"烘 + 画"，但**照建 canvas、照记属性、照走摘层**——被断言的那部分一个字不差。 */
  const skipPaint = Boolean(window.__sgsNoInkBake);
  if (!event) return;
  /* 素材的 IIFE 是 `(function (global) {...})(window)`，所以它挂在 **`window`** 上，
   * 不是裸全局——烟测垫片里 `window` 是个独立对象，裸名字取不到。 */
  const fxApi = window.SgsSkillInkFX;
  if (!fxApi || typeof fxApi.create !== "function") { skillInkDiag.noModule += 1; return; }
  const rawSeat = event.seat;
  if (rawSeat === null || rawSeat === undefined) { skillInkDiag.badSeat += 1; return; }
  const seat = Number(rawSeat);
  if (!Number.isFinite(seat)) return;
  const name = String(event.name || "").trim();
  if (!name) { skillInkDiag.badName += 1; return; }
  const layer = skillInkLayer();
  const block = heroBlockFor(seat);
  if (!layer) { skillInkDiag.noLayer += 1; return; }
  if (!block) { skillInkDiag.noBlock += 1; return; }
  /* 合并后墨字的寿命靠共享画布的帧推进（本层没有计时器）⇒ 没有共享层就不能开演，
   * 否则这一场永远摘不掉（回放页 / 首屏就是这条）。 */
  if (typeof fxStageAvailable !== "function" || !fxStageAvailable()) {
    skillInkDiag.noStage += 1;
    return;
  }

  /* 同一武将块的新发动：先摘旧的（不叠两张墨）。**没有同屏上限**（skills-voice 票 04 /
   * spec Q16：定乱 4 张牌连续触发时四条都在）；同座顶替与 `effects.js` 的 120ms 同窗合并
   * 仍然保留——那两条是"不要糊成一团 / 不要一秒内重复"，不是并发上限。 */
  for (const old of skillInkPlays.slice()) {
    if (old.seat === seat) skillInkDrop(old);
  }

  const layerRect = rectOf(layer);
  const box = rectOf(block);
  if (!box || !layerRect || !box.width || !box.height) { skillInkDiag.noRect += 1; return; }
  skillInkDiag.created += 1;

  /* 离屏舞台（**不进 DOM**）：合成进共享画布时按 `box` 贴回去（fx-layer-merge 票 01）。 */
  const canvas = document.createElement("canvas");
  let fx = null;
  try {
    fx = skipPaint ? null : fxApi.create(canvas, {
      name,
      w: box.width,
      h: box.height,
      // 用户 2026-12-04 第四轮（"有墨字就卡"）：后备缓冲像素比 2 → **1.25**。
      // 墨字是柔边，1.25 倍肉眼看不出，但像素数降到 ~39%（1.25² ÷ 2²）。
      dpr: Math.min(1.25, window.devicePixelRatio || 1),
      seal: "技",
    });
  } catch (error) {
    /* 装饰层不许把牌桌带走，但也**不许悄悄失败**：把原因挂到层上，烟测 / 实机一眼能看见。 */
    layer.setAttribute("data-skill-ink-error", String((error && error.message) || error));
    return;
  }

  const play = { seat, name, canvas, fx, startedAt: skillInkClock(), box, alpha: 1 };
  skillInkPlays.push(play);
  skillInkMark();

  if (typeof skillInkSfxPlay === "function") skillInkSfxPlay(name);

  // 共享画布报到 + 立刻画第一帧（合并前这里是`fx.draw(0)` + 排一帧 rAF）。
  skillInkHoldStage();
  if (typeof fxStagePaintNow === "function") fxStagePaintNow();
}

/**
 * 每次 `renderTable` 之后：版式变了就作废（照 `chainFxSync()` / `deathFxSync()` 的先例）。
 *
 * `renderTable` 会重建座位节点，而离屏舞台不跟着重建；牌挪了 / 换座 / 阵亡重建
 * ⇒ 这一场直接摘掉，**不追着牌跑**（墨写的是"那一瞬间在那张牌上"）。
 */
function skillInkFxSync() {
  if (!skillInkPlays.length) return;
  for (const play of skillInkPlays.slice()) {
    const block = heroBlockFor(play.seat);
    if (!block) {
      skillInkDrop(play);
      continue;
    }
    const now = rectOf(block);
    const old = play.box;
    if (
      !now
      || Math.abs(now.left - old.left) > 0.5
      || Math.abs(now.top - old.top) > 0.5
      || Math.abs(now.width - old.width) > 0.5
      || Math.abs(now.height - old.height) > 0.5
    ) {
      skillInkDrop(play);
    }
  }
}

/** 换局收场（`session.js:commitView` 紧挨 `clearDamageFx()` 调）：在播表清空、读数全撤。 */
function skillInkFxClear() {
  for (const play of skillInkPlays.slice()) skillInkDrop(play);
  skillInkPlays = [];
  const layer = skillInkLayer();
  if (!layer) return;
  layer.removeAttribute("data-skill-ink");
  layer.removeAttribute("data-skill-ink-seat");
  layer.removeAttribute("data-skill-ink-names");
  layer.removeAttribute("data-skill-ink-seats");
  layer.removeAttribute("data-skill-ink-alpha");
}

/* -------------------------------------------------- 共享画布登记（fx-layer-merge 票 01） */

/* 把本层的绘制口登记进 `fx-stage.js`（共享画布 + 唯一一条 rAF）。
 *
 * 登记是**加载时**的一次动作；次序由 `fx-stage.js:FX_STAGE_ORDER` 决定（伤害 → 体力 →
 * 墨字，墨字最后 = 压在最上面），不是这里登记的先后。`typeof` 守卫与 `damage-fx.js` 末尾
 * 同口径：只加载本文件的探针里没有共享层，这时不开演（见 `skillInkFxPlay` 的 `noStage`）。 */
if (typeof fxStageRegister === "function") {
  fxStageRegister("ink", {
    paint: skillInkPaint,
    active: () => skillInkPlays.length > 0,
  });
}

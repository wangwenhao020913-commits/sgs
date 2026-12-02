/* SGS 前端 · 技能卡（M7 打磨批后续：价值表 / 三选一 / 背包共用**一份**绘制）。
 *
 * 用户口径：「三选一 / 二选一 / 一选一的技能奖励与背包里的技能，按技能价值表的 UI 画」。
 * 于是稀有度材质、特效层、名字 / 灰字拥有者 / 售价这三行只剩这一处实现：
 *
 *  - `script-values.js:scriptValuesCell`（价值表 225 格 + 6 遗物格）——最全的一档；
 *  - `script-loadout.js` 的三选一候选行与 24 格背包——同一份卡面，售价照印（满包折价读它）；
 *  - 遗物没有稀有度（`kind === "relic"` / `rarity` 为空）⇒ 一个特效层都不挂。
 *
 * 纪律（与 `script-values.js` 立下的三条一致，别在调用方另开一条）：
 *  1. **判据只读目录行**：稀有度 / 名字 / 拥有者 / 售价都是服务端下发的值，前端不做乘法、
 *     不抄第二份价表；`Number.isInteger(price)` 为假就不画那一行（不编价格）。
 *  2. **可见才动**：`skillCardMountFx(container, scroller)` 用 `IntersectionObserver` 只给
 *     进入滚动区的史诗 / 传说格加 `.is-live`；没有 IO 的浏览器一次性点亮（静态材质不丢）。
 *  3. **停效四处**：`.off` / 页面隐藏 / 锁定 / `prefers-reduced-motion` 都在 `style.css` 里停。
 */
"use strict";

/** 稀有度四档（与 `script-values.js` 右键循环的那一份**同值**；不是价格表）。 */
const SKILL_CARD_RARITIES = ["common", "rare", "epic", "legendary"];

/** 卡面特效的可见性观察器：容器 → `IntersectionObserver`（重铺前先 disconnect 同一份）。 */
const SKILL_CARD_FX_OBSERVERS = new Map();

/** 稀有度归一：认识的档位原样回，空 / 不认识的档位 ⇒ `null`（一个材质都不挂）。 */
function skillCardRarity(rarity) {
  const key = String(rarity === undefined || rarity === null ? "" : rarity);
  return SKILL_CARD_RARITIES.indexOf(key) >= 0 ? key : null;
}

/** 纯装饰层（`aria-hidden`）：不承载文本、不接事件、不吃指针。 */
function skillCardFxLayer(className) {
  const node = document.createElement("span");
  node.className = className;
  node.setAttribute("aria-hidden", "true");
  return node;
}

/** 传说格的整卡炫彩层：旋转 conic + 纸面 + 常驻左→右扫光（成本最高的一档，取用户裁定 C）。 */
function skillCardPrism() {
  const prism = skillCardFxLayer("sv-prism");
  prism.appendChild(skillCardFxLayer("sv-prism-spin"));
  prism.appendChild(skillCardFxLayer("sv-prism-veil"));
  prism.appendChild(skillCardFxLayer("sv-sheen"));
  return prism;
}

/** 卡面的一行文字（名字 / 拥有者 / 售价共用；不引组件）。 */
function skillCardLine(className, text) {
  const node = document.createElement("span");
  node.className = className;
  node.textContent = text === undefined || text === null ? "" : String(text);
  return node;
}

/**
 * 把一格画成技能卡：**唯一**的绘制作业（稀有度材质 + 特效层 + 三行文字）。
 *
 * `cell` 是调用方造好的宿主（`<button>` / `<div>`；价值表、三选一、背包各自管自己的
 * `data-*`、点击与几何），这里只负责"长什么样"：
 *
 *  - `options.kind === "relic"` ⇒ 加 `.sv-relic`、不挂稀有度材质 / 特效（遗物没有稀有度）；
 *    `options.kind === "global"` ⇒ 加 `.sv-global`，同样没有稀有度（副本全局技能不在价值表里，
 *    但用户 2026-12-03 要求它和技能卡同一个形状）；
 *  - 稀有度认识的档位 ⇒ `.sv-rarity-<档>`；史诗 / 传说挂 `.sv-anim` + `sv-halo` 光晕，
 *    传说再加整卡炫彩（`sv-prism*`）与 2px 虹膜环（`sv-ring`）——层序与价值表逐字同一份；
 *  - `row.enabled === false` ⇒ `.off`（价值表的"禁用"；其他宿主的目录行没有这个字段）；
 *  - 文字三行：名字总是画；`owner` 非空才画；`options.price !== false` 且 `row.price`
 *    是整数才画售价（"服务端没给价 ⇒ 不编价格"）。
 */
function skillCardPaint(cell, row, options) {
  const opts = options || {};
  const source = row || {};
  const relic = opts.kind === "relic";
  const global = opts.kind === "global";
  const rarity = relic || global ? null : skillCardRarity(source.rarity);
  const nameClass = opts.nameClass || "skill-card-name";
  const ownerClass = opts.ownerClass || "skill-card-owner";
  const priceClass = opts.priceClass || "skill-card-price";

  cell.classList.add("skill-card");
  if (relic) cell.classList.add("sv-relic");
  else if (global) cell.classList.add("sv-global");
  if (rarity) {
    cell.classList.add(`sv-rarity-${rarity}`);
    if (rarity === "epic" || rarity === "legendary") {
      cell.classList.add("sv-anim");
      cell.appendChild(skillCardFxLayer("sv-halo"));
    }
    if (rarity === "legendary") {
      cell.appendChild(skillCardPrism());
      cell.appendChild(skillCardFxLayer("sv-ring"));
    }
  }
  if (source.enabled === false) cell.classList.add("off");

  cell.appendChild(skillCardLine(nameClass, source.name || source.id || ""));
  if (source.owner) cell.appendChild(skillCardLine(ownerClass, source.owner));
  if (opts.price !== false && Number.isInteger(source.price)) {
    cell.appendChild(skillCardLine(priceClass, `${source.price} 铜钱`));
  }
  return cell;
}

/**
 * 重铺之后把可见性闸门装回去：只有进入滚动区的史诗 / 传说格才跑动效。
 *
 * 同一容器重复调用会先 `disconnect()` 上一份观察器（价值表每次检索 / 切槽都整块重铺，
 * 三选一每轮弹窗都是新的一批行，背包每次编辑都重铺 24 格）。没有 `IntersectionObserver`
 * 的浏览器一次性点亮全部——静态材质照画，动效交给 `prefers-reduced-motion` 与 `.off` 兜底。
 *
 * `scroller` 是滚动根（价值表 = `#script-values-list`；弹窗 / 背包用窗口自己的滚动区 →
 * 传 `null` = 视口），与观察器的 `root` 同一个语义。
 */
function skillCardMountFx(container, scroller) {
  if (!container) return null;
  const previous = SKILL_CARD_FX_OBSERVERS.get(container);
  if (previous) {
    previous.disconnect();
    SKILL_CARD_FX_OBSERVERS.delete(container);
  }
  const animated = [];
  for (let index = 0; index < container.children.length; index += 1) {
    const cell = container.children[index];
    if (cell && cell.classList && cell.classList.contains("sv-anim")) animated.push(cell);
  }
  if (!animated.length) return null;
  if (typeof IntersectionObserver !== "function") {
    for (const cell of animated) cell.classList.add("is-live");
    return null;
  }
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      entry.target.classList.toggle("is-live", entry.isIntersecting);
    }
  }, { root: scroller || null, rootMargin: "120px 0px", threshold: 0 });
  for (const cell of animated) observer.observe(cell);
  SKILL_CARD_FX_OBSERVERS.set(container, observer);
  return null;
}

/** 收掉一个容器的观察器（弹窗关闭 / 视图切走时用；重铺前的 `skillCardMountFx` 自带这一手）。 */
function skillCardUnmountFx(container) {
  if (!container) return null;
  const observer = SKILL_CARD_FX_OBSERVERS.get(container);
  if (observer) {
    observer.disconnect();
    SKILL_CARD_FX_OBSERVERS.delete(container);
  }
  return null;
}

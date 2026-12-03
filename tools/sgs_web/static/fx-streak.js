"use strict";

/** SGS 前端 · 剧本棋盘的**铜钱飞行 + 纸色 toast**（商店票 02 / 2026-12-03）。
 *
 *  `flyCoins` = **照原型 `proto.js:startCoinFlight` 1932 整段搬**：2–5 枚 `.fx-coin` 从价签沿
 *  三次贝塞尔飞向顶栏铜钱牌，逐枚错开 46ms / 540+40ms、`scaleY` 翻面，全部落定才 `onLand`。
 *  层（`.script-streak-layer`）挂在 `document.body` 上（fixed / z 90）——**收起商店或回地图都
 *  不清在飞的铜钱**，各自播完自清（用户 2026-12-03 原话）。
 *
 *  `toast` = 一条纸色小提示（三选一「已收入背包」那条仍用它）。
 *
 *  它只做表现：扣钱 / 入包都是服务端的账，前端不在这里记账。拿不到 rect（垫片没有布局）⇒
 *  直接 `onLand()` / 跳过，不抛错。
 *
 *  旧的 2.4px 拖尾曲线（`flyTo` / `colorFor` / `.script-streak-run|svg|path|dot`）随「购物车
 *  结算」一起退役：商店改成点一下立刻买之后，铜钱反馈只走这一份 `flyCoins`。
 */
window.SgsStreak = (function () {
  const LAYER_ID = "script-streak-layer";

  function layer() {
    let el = document.getElementById(LAYER_ID);
    if (!el) {
      el = document.createElement("div");
      el.id = LAYER_ID;
      el.className = "script-streak-layer";
      el.setAttribute("aria-hidden", "true");
      document.body.appendChild(el);
    }
    return el;
  }

  function rectOf(target) {
    if (!target || typeof target.getBoundingClientRect !== "function") return null;
    const rect = target.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) return null;
    return rect;
  }

  /** 铜钱从价签飞向顶栏铜钱牌（原型 `startCoinFlight` 的同一条公式）。 */
  function flyCoins(fromEl, cost, options) {
    const opts = options || {};
    const onLand = typeof opts.onLand === "function" ? opts.onLand : null;
    const fromRect = rectOf(fromEl);
    const toRect = rectOf(opts.to);
    if (!fromRect || !toRect) {
      if (onLand) onLand();
      return null;
    }
    const from = {
      x: fromRect.left + fromRect.width / 2,
      y: fromRect.top + fromRect.height / 2,
    };
    const to = {
      x: toRect.left + toRect.width / 2,
      y: toRect.top + toRect.height / 2,
    };
    const amount = Math.max(1, Number(cost) || 1);
    const count = Math.min(5, Math.max(2, Math.round(amount / 2) + 1));
    const now = typeof performance !== "undefined" ? performance.now() : Date.now();
    const host = layer();
    const coins = [];
    for (let index = 0; index < count; index += 1) {
      const el = document.createElement("span");
      el.className = "fx-coin";
      host.appendChild(el);
      coins.push({
        el,
        p0: {
          x: from.x + (Math.random() - 0.5) * 18,
          y: from.y + (Math.random() - 0.5) * 14,
        },
        p1: {
          x: (from.x + to.x) / 2 + (Math.random() - 0.5) * 120,
          y: Math.min(from.y, to.y) - 40 - index * 12,
        },
        p2: {
          x: to.x + (Math.random() - 0.5) * 12,
          y: to.y + (Math.random() - 0.5) * 8,
        },
        start: now + index * 46,
        dur: 540 + index * 40,
        done: false,
      });
    }
    let landed = 0;
    const drop = () => {
      for (const coin of coins) {
        if (coin.el.parentNode) coin.el.parentNode.removeChild(coin.el);
      }
    };
    const step = (time) => {
      let active = 0;
      for (const coin of coins) {
        const k = Math.min(1, Math.max(0, (time - coin.start) / coin.dur));
        const u = 1 - k;
        const x = u * u * coin.p0.x + 2 * u * k * coin.p1.x + k * k * coin.p2.x;
        const y = u * u * coin.p0.y + 2 * u * k * coin.p1.y + k * k * coin.p2.y;
        coin.el.style.left = `${x - 7}px`;
        coin.el.style.top = `${y - 7}px`;
        coin.el.style.transform =
          `scaleY(${(0.55 + 0.45 * Math.abs(Math.cos(k * 10))).toFixed(2)})`;
        coin.el.style.opacity = k >= 1 ? "0" : "1";
        if (k >= 1 && !coin.done) {
          coin.done = true;
          landed += 1;
          if (landed === coins.length && onLand) onLand();
        }
        if (!coin.done) active += 1;
      }
      if (active > 0) {
        window.requestAnimationFrame(step);
      } else {
        window.setTimeout(drop, 200);
      }
    };
    window.requestAnimationFrame(step);
    return coins;
  }

  /** 一条纸色小提示（入包 / 折价；3.2s 自己消失）。 */
  function toast(text) {
    if (!text) return null;
    const host = layer();
    const el = document.createElement("div");
    el.className = "script-streak-toast";
    el.textContent = String(text);
    host.appendChild(el);
    window.setTimeout(() => el.classList.add("is-out"), 2600);
    window.setTimeout(() => {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 3100);
    return el;
  }

  return { flyCoins, toast };
})();

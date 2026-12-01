"use strict";

/** 技能入包的**流光**（2026-12-02 剧本棋盘 UI 专项 / 原型 `flyComet` 的移植）。
 *
 *  为什么不用整屏 canvas：原型踩过——整屏 canvas 在某些无头 / 软件合成路径里不刷新位图，
 *  截图里完全不显示。这里用 **SVG `<path>` + 一个 DOM 光点**，任何合成路径都看得见。
 *
 *  它只做表现：入包 / 折价 / 到账都是服务端结算的事实，前端不在这里记账。
 *  几何读 `getBoundingClientRect`（垫片没有布局 ⇒ 全零时**直接跳过动画**，不抛错）。
 */
window.SgsStreak = (function () {
  const LAYER_ID = "script-streak-layer";
  const COLORS = {
    common: "#cfc3ab",
    rare: "#6aa6e0",
    epic: "#a97be0",
    legendary: "#e0b45a",
  };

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

  function colorFor(rarity) {
    return COLORS[String(rarity || "common")] || COLORS.common;
  }

  /** 一道流光从 `from` 元素飞向 `to` 元素；垫片下自动跳过（仍调 `onDone`）。 */
  function flyTo(options) {
    const opts = options || {};
    const onDone = typeof opts.onDone === "function" ? opts.onDone : null;
    const from = rectOf(opts.from);
    const to = rectOf(opts.to);
    if (!from || !to) {
      if (onDone) onDone();
      return null;
    }
    const host = layer();
    const box = document.createElement("div");
    box.className = "script-streak-run";
    host.appendChild(box);

    const x1 = from.left + from.width / 2;
    const y1 = from.top + from.height / 2;
    const x2 = to.left + to.width / 2;
    const y2 = to.top + to.height / 2;
    const lift = Math.max(60, Math.min(180, Math.abs(y2 - y1) * 0.55));
    const cx = (x1 + x2) / 2;
    const cy = Math.min(y1, y2) - lift;
    const color = opts.color || COLORS.common;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "script-streak-svg");
    svg.setAttribute("viewBox", `0 0 ${Math.max(window.innerWidth || 0, 1200)} ${Math.max(window.innerHeight || 0, 800)}`);
    svg.setAttribute("preserveAspectRatio", "none");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", `M ${x1} ${y1} Q ${cx} ${cy} ${x2} ${y2}`);
    path.setAttribute("class", "script-streak-path");
    path.setAttribute("stroke", color);
    path.style.strokeDasharray = "1";
    path.style.strokeDashoffset = "1";
    svg.appendChild(path);
    box.appendChild(svg);

    const dot = document.createElement("span");
    dot.className = "script-streak-dot";
    dot.style.background = color;
    dot.style.boxShadow = `0 0 12px ${color}`;
    box.appendChild(dot);

    const duration = Math.max(240, Number(opts.duration) || 760);
    const start = typeof performance !== "undefined" ? performance.now() : Date.now();
    const step = (now) => {
      const k = Math.min(1, (now - start) / duration);
      const e = 1 - Math.pow(1 - k, 2.2);
      const ix = (1 - e) * (1 - e) * x1 + 2 * (1 - e) * e * cx + e * e * x2;
      const iy = (1 - e) * (1 - e) * y1 + 2 * (1 - e) * e * cy + e * e * y2;
      dot.style.transform = `translate(${ix}px, ${iy}px)`;
      path.style.strokeDashoffset = String(1 - e);
      if (k < 1) {
        window.requestAnimationFrame(step);
      } else {
        window.setTimeout(() => box.remove(), 260);
        if (onDone) onDone();
      }
    };
    window.requestAnimationFrame(step);
    return box;
  }

  /** 一条纸色小提示（入包 / 折价的唯一"说到"出口；3.2s 自己消失）。 */
  function toast(text) {
    if (!text) return null;
    const host = layer();
    const el = document.createElement("div");
    el.className = "script-streak-toast";
    el.textContent = String(text);
    host.appendChild(el);
    window.setTimeout(() => el.classList.add("is-out"), 2600);
    window.setTimeout(() => el.remove(), 3100);
    return el;
  }

  return { flyTo, toast, colorFor };
})();

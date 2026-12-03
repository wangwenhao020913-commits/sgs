/* SGS 前端 · 技能入包流光（**照原型整段搬**：`proto.js:flyComet` 1841–1930 + `tailD` 1823 /
 * `bezier` 1786 / `ghostCard` 1983 / `burst` 2014；CSS 见 `style.css` 的 `.fx-*` / `.streak-card`）。
 *
 * 用户 2026-12-03：「技能流光不行，重做；X选1技能、获得特定技能都要按照原型里的特效那样
 * （照搬原型里的光效）」——旧实现（`fx-streak.js`）是一条 2.4px 的 SVG 曲线加一个光点，
 * 与原型那套「彗星」根本不是一个东西，故整份换掉，**不再复用旧的拖尾曲线**。
 *
 * 原型那套的六层（自下而上）：
 *   ① 光晕 path（stroke 30 / opacity .14 / 高斯模糊）
 *   ② 辉光 path（stroke 14 / .32 / 模糊）
 *   ③ 拖尾 path（stroke 4.6 / .95，每帧只画贝塞尔最后 26%）
 *   ④ 头部光球（circle r 34 / .22 / 模糊，半径按 sin 呼吸）
 *   ⑤ 头部渐变球（白色径向渐变，边飞边长到 r ≈ 24）
 *   ⑥ 白色芯点（r 3.6）+ 7 颗绕头旋转的火花
 * 落点：22 颗爆散火花（`.fx-spark` / `sparkFly`）+ 落点 `.is-landed`；传说卡整条轨迹按
 * `hsl()` 循环换色（`rainbow`），并先甩出一张**残影卡**（`ghostCard`：被模糊 / 提亮 / 淡出）。
 *
 * 坐标系：原型那层在画布里（absolute），本仓的窗是**全视口 fixed 覆盖层**，故这里直接用
 * `getBoundingClientRect()` 的视口坐标，层也 fixed——两者等价，且不用去减画布偏移。
 *
 * 只做表现：入包 / 折价是服务端结算的事实，这里不记账。垫片没有布局 ⇒ 拿不到 rect 时
 * 直接 `onDone()`（不抛错、不留残影）。
 */
"use strict";

window.SgsComet = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const LAYER_ID = "script-comet-layer";
  /** 拖尾 / 落点的基色：与价值表那四档同一套（原型 `RARITY[*].color`）。 */
  const COLORS = {
    common: "#cfc3ab",
    rare: "#6aa6e0",
    epic: "#a97be0",
    legendary: "#e0b45a",
  };
  /** 一次飞行的总时长（原型 `dur = 780`）与起飞前的 60ms（原型 `start = now + 60`）。 */
  const DURATION = 780;
  const LEAD_IN = 60;

  function clamp(value, lo, hi) {
    return Math.min(hi, Math.max(lo, value));
  }

  function layer() {
    let host = document.getElementById(LAYER_ID);
    if (!host) {
      host = document.createElement("div");
      host.id = LAYER_ID;
      host.className = "fx-layer";
      host.setAttribute("aria-hidden", "true");
      document.body.appendChild(host);
    }
    return host;
  }

  function rectOf(target) {
    if (!target || typeof target.getBoundingClientRect !== "function") return null;
    const rect = target.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) return null;
    return rect;
  }

  /** 元素中心（视口坐标）；原型 `canvasPoint` 是同一件事（那边多减一次画布偏移）。 */
  function pointOf(target) {
    const rect = rectOf(target);
    return rect ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 } : null;
  }

  function colorFor(rarity) {
    return COLORS[String(rarity || "common")] || COLORS.common;
  }

  function svgEl(name, attrs) {
    const node = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    return node;
  }

  /** 把若干个节点挂到宿主上（一次一个 `appendChild`：垫片只有这一口，真 DOM 等价）。 */
  function attach(host, nodes) {
    for (const node of nodes) host.appendChild(node);
    return host;
  }

  /** 撤掉一个节点（真 DOM 的 `remove()` 垫片没有；`removeChild` 两边都有）。 */
  function drop(node) {
    if (!node) return null;
    if (typeof node.remove === "function") node.remove();
    else if (node.parentNode && typeof node.parentNode.removeChild === "function") {
      node.parentNode.removeChild(node);
    }
    return null;
  }

  function bezier(p0, p1, p2, t) {
    const u = 1 - t;
    return {
      x: u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
      y: u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y,
    };
  }

  /** 贝塞尔上最近 `span` 的那一段（原型 `tailD`：14 段折线，每帧重算）。 */
  function tailD(from, control, to, t, span) {
    const steps = 14;
    const parts = [];
    for (let index = 0; index <= steps; index += 1) {
      const k = t - span * (1 - index / steps);
      const p = bezier(from, control, to, Math.max(0, k));
      parts.push(`${index === 0 ? "M" : "L"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`);
    }
    return parts.join(" ");
  }

  /** 落点爆散（原型 `burst`）：22 颗 `.fx-spark`，方向 / 距离 / 大小随机，950ms 后自清。 */
  function burst(x, y, color, rainbow) {
    const host = layer();
    for (let index = 0; index < 22; index += 1) {
      const spark = document.createElement("span");
      spark.className = "fx-spark";
      const angle = Math.random() * Math.PI * 2;
      const dist = 30 + Math.random() * 130;
      const size = 2 + Math.random() * 4;
      spark.style.left = `${x}px`;
      spark.style.top = `${y}px`;
      spark.style.width = `${size}px`;
      spark.style.height = `${size}px`;
      spark.style.background = rainbow ? `hsl(${Math.random() * 360} 84% 64%)` : color;
      spark.style.setProperty("--dx", `${(Math.cos(angle) * dist).toFixed(0)}px`);
      spark.style.setProperty("--dy", `${(Math.sin(angle) * dist - 40).toFixed(0)}px`);
      host.appendChild(spark);
      window.setTimeout(() => drop(spark), 950);
    }
  }

  /** 起飞时甩出一张残影卡（原型 `ghostCard`）：沿贝塞尔往控制点方向飞 22%，320ms 里
   * 模糊 + 提亮 + 淡出。`row` 是目录行（名字 / 拥有者 / 稀有度），卡面走同一份 `skillCardPaint`。 */
  function ghostCard(fromRect, row, color, from, control) {
    if (!row || typeof skillCardPaint !== "function") return null;
    const ghost = document.createElement("div");
    ghost.className = "streak-card";
    ghost.style.left = `${fromRect.left}px`;
    ghost.style.top = `${fromRect.top}px`;
    ghost.style.width = `${fromRect.width}px`;
    ghost.style.height = `${fromRect.height}px`;
    ghost.style.setProperty("--streak-color", color);
    const card = document.createElement("div");
    card.style.width = "100%";
    card.style.height = "100%";
    card.style.margin = "0";
    skillCardPaint(card, row, { kind: row.kind, price: false });
    ghost.appendChild(card);
    document.body.appendChild(ghost);
    const started = window.performance ? performance.now() : Date.now();
    const dur = 320;
    const toward = {
      x: from.x + (control.x - from.x) * 0.22,
      y: from.y + (control.y - from.y) * 0.22,
    };
    const step = (now) => {
      const t = clamp((now - started) / dur, 0, 1);
      const ease = t * t;
      const p = bezier(from, { x: (from.x + toward.x) / 2, y: (from.y + toward.y) / 2 }, toward, ease);
      ghost.style.transform = `translate(${p.x - from.x}px, ${p.y - from.y}px)`
        + ` scale(${1 + ease * 0.08}) rotate(${ease * 4}deg)`;
      ghost.style.filter = `blur(${ease * 3.5}px) brightness(${1 + ease * 1.25})`
        + ` drop-shadow(0 0 ${8 + ease * 16}px ${color})`;
      ghost.style.opacity = String(1 - Math.pow(t, 1.8));
      if (t < 1) window.requestAnimationFrame(step);
      else drop(ghost);
    };
    window.requestAnimationFrame(step);
    return ghost;
  }

  /** 落点的「收到」回执（原型 `addSkillToBag` 那三行）：`--land-color` + `.is-landed`。 */
  function land(target, color) {
    if (!target || !target.classList) return null;
    target.style.setProperty("--land-color", color);
    target.classList.remove("is-landed");
    void target.offsetWidth;
    target.classList.add("is-landed");
    window.setTimeout(() => target.classList.remove("is-landed"), 720);
    return null;
  }

  /**
   * 一次入包流光：`fromEl`（卡片 / 结算行）→ `toEl`（背包 / 出战栏）。
   *
   * `options.row` 是目录行：给了就甩残影卡、并按 `row.rarity` 取色（传说整条彩虹）；
   * 不给就只飞彗星（结算清单里的名字行没有卡面）。`options.onDone` 在 t = 1 那帧调用。
   * 拿不到两端的 rect（垫片 / 元素不在文档里）⇒ 立刻 `onDone()`，不留残影。
   */
  function fly(fromEl, toEl, options) {
    const opts = options || {};
    const onDone = typeof opts.onDone === "function" ? opts.onDone : null;
    const fromRect = rectOf(fromEl);
    const from = pointOf(fromEl);
    const to = pointOf(toEl);
    if (!fromRect || !from || !to) {
      if (onDone) onDone();
      return null;
    }
    const row = opts.row || null;
    const rainbow = Boolean(row && row.rarity === "legendary");
    /* 商店票 02：遗物那一束是原型的金色（`#e0b45a`），其余仍按稀有度取色。 */
    const color = opts.color || colorFor(row && row.rarity);
    const control = { x: (from.x + to.x) / 2 - 40, y: Math.min(from.y, to.y) - 150 };

    /* **不写 viewBox**（用户 2026-12-03：「流光停在半空、离包还有一段距离」）：
     * 带 viewBox + `xMinYMin meet` 时整张图会按 `min(元素宽/viewBox宽, 元素高/viewBox高)`
     * 缩放并对齐左上——只要 `innerWidth / innerHeight` 与这一层（fixed、扣掉滚动条）有一丁点
     * 差，越靠近右下角的点偏得越多，落点就"停在半空"。不写 viewBox ⇒ 用户单位 = CSS px，
     * 坐标怎么算就怎么画。 */
    const svg = svgEl("svg", { class: "fx-svg" });
    layer().appendChild(svg);
    const defs = svgEl("defs");
    const gid = `fxglow${Math.random().toString(36).slice(2)}`;
    const grad = svgEl("radialGradient", { id: gid });
    attach(grad, [
      svgEl("stop", { offset: "0", "stop-color": "#ffffff", "stop-opacity": "1" }),
      svgEl("stop", { offset: "0.4", "stop-color": "#ffffff", "stop-opacity": "0.55" }),
      svgEl("stop", { offset: "1", "stop-color": color, "stop-opacity": "0" }),
    ]);
    defs.appendChild(grad);
    const blur = svgEl("filter", { id: `${gid}b`, x: "-50%", y: "-50%", width: "200%", height: "200%" });
    blur.appendChild(svgEl("feGaussianBlur", { stdDeviation: "7" }));
    defs.appendChild(blur);
    svg.appendChild(defs);
    const halo = svgEl("path", {
      fill: "none", stroke: color, "stroke-width": 30, "stroke-linecap": "round",
      opacity: "0.14", filter: `url(#${gid}b)`,
    });
    const glow = svgEl("path", {
      fill: "none", stroke: color, "stroke-width": 14, "stroke-linecap": "round",
      opacity: "0.32", filter: `url(#${gid}b)`,
    });
    const tail = svgEl("path", {
      fill: "none", stroke: color, "stroke-width": 4.6, "stroke-linecap": "round", opacity: "0.95",
    });
    const headHalo = svgEl("circle", { r: 34, fill: color, opacity: "0.22", filter: `url(#${gid}b)` });
    const head = svgEl("circle", { r: 2, fill: `url(#${gid})` });
    const core = svgEl("circle", { r: 3.6, fill: "#fffdf4" });
    attach(svg, [halo, glow, tail, headHalo, head, core]);
    const sparks = [];
    for (let index = 0; index < 7; index += 1) {
      const spark = svgEl("circle", { r: 1.5, fill: color, opacity: "0" });
      sparks.push(spark);
      svg.appendChild(spark);
    }

    const started = (window.performance ? performance.now() : Date.now()) + LEAD_IN;
    let finished = false;
    let goal = to;
    const step = (now) => {
      const t = clamp((now - started) / DURATION, 0, 1);
      const tint = rainbow ? `hsl(${Math.round((t * 320 + 15) % 360)} 84% 64%)` : color;
      // 落点逐帧重算：这一段的几百毫秒里右栏可能重画过（结算回包 / 槽位变化），
      // 目标挪了就跟过去——否则光停在旧位置，看着像"没落到包上"。
      const fresh = pointOf(toEl);
      if (fresh) goal = fresh;
      const point = t >= 1 ? goal : bezier(from, control, goal, t);
      const d = tailD(from, control, goal, t, 0.26);
      tail.setAttribute("d", d);
      glow.setAttribute("d", d);
      halo.setAttribute("d", d);
      tail.setAttribute("stroke", tint);
      glow.setAttribute("stroke", tint);
      halo.setAttribute("stroke", tint);
      head.setAttribute("cx", point.x.toFixed(1));
      head.setAttribute("cy", point.y.toFixed(1));
      head.setAttribute("r", (24 + Math.sin(now / 90) * 2).toFixed(1));
      headHalo.setAttribute("cx", point.x.toFixed(1));
      headHalo.setAttribute("cy", point.y.toFixed(1));
      headHalo.setAttribute("r", (32 + Math.sin(now / 80) * 3).toFixed(1));
      headHalo.setAttribute("fill", tint);
      core.setAttribute("cx", point.x.toFixed(1));
      core.setAttribute("cy", point.y.toFixed(1));
      sparks.forEach((spark, index) => {
        const angle = now / 240 + index * 1.25;
        const dist = 5 + index * 2.4;
        spark.setAttribute("cx", (point.x + Math.cos(angle) * dist).toFixed(1));
        spark.setAttribute("cy", (point.y + Math.sin(angle) * dist).toFixed(1));
        spark.setAttribute("fill", tint);
        spark.setAttribute("opacity", (0.55 * (1 - t) + 0.12).toFixed(2));
      });
      if (t >= 1) {
        if (!finished) {
          finished = true;
          burst(goal.x, goal.y, color, rainbow);
          land(toEl, color);
          if (onDone) onDone();
          window.setTimeout(() => drop(svg), 260);
        }
        return;
      }
      window.requestAnimationFrame(guarded);
    };
    const guarded = (now) => {
      try {
        step(now);
      } catch (error) {
        // 画到一半出岔子（宿主被摘 / 浏览器怪毛病）：就地收尾，别让光僵在半空。
        if (finished) return;
        finished = true;
        try {
          burst(goal.x, goal.y, color, rainbow);
          land(toEl, color);
        } catch (ignored) { /* 收尾本身失败就不再抛：表现层不许把流程带崩 */ }
        window.setTimeout(() => drop(svg), 260);
      }
    };
    window.requestAnimationFrame(guarded);
    ghostCard(fromRect, row, color, from, control);
    return svg;
  }

  return { fly, colorFor };
})();

"use strict";

/** 毛笔墨圈（圆相）：进入节点时在图标外画一圈墨，收笔落一枚朱印「入」。
 *
 *  移植自原型 `enso.js`（同一套湿墨 / 飞白 / 外溅墨点 / 朱印收口的笔触参数），
 *  但只保留**播放**：棋盘上「已走过」的常驻墨圈是节点层里的内联 SVG（不烘 PNG，
 *  也就没有 `toDataURL` 在无头环境里的坑）。
 *
 *  垫片里没有 2D 上下文 ⇒ 直接返回已 resolve 的 promise，不抛错。
 */
window.SgsEnso = (function () {
  const TAU = Math.PI * 2;

  function rng(seed) {
    let a = (seed >>> 0) || 1;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function ringPoints(seed, size) {
    const cx = size / 2;
    const cy = size / 2;
    const rad = size * 0.358;
    const rand = rng(seed);
    const phase1 = rand() * TAU;
    const phase2 = rand() * TAU;
    const start = -2.32 + (rand() - 0.5) * 0.3;
    const sweep = TAU * (1.045 + rand() * 0.035);
    const wobble = 0.011 + rand() * 0.006;
    const squash = 0.965 + rand() * 0.03;
    const tilt = (rand() - 0.5) * 0.09;
    const steps = 200;
    const points = [];
    for (let i = 0; i <= steps; i += 1) {
      const u = i / steps;
      const a = start + sweep * u;
      const r = rad * (1 + wobble * Math.sin(a * 3 + phase1) + wobble * 0.55 * Math.sin(a * 7 + phase2));
      const x = cx + Math.cos(a) * r * Math.cos(tilt) - Math.sin(a) * r * squash * Math.sin(tilt);
      const y = cy + Math.cos(a) * r * Math.sin(tilt) + Math.sin(a) * r * squash * Math.cos(tilt);
      const belly = 0.58 + 0.62 * Math.pow(Math.sin(Math.PI * Math.min(1, u * 1.02)), 0.7);
      const dry = u > 0.8 && u < 0.94 ? 0.42 + 0.35 * Math.abs(Math.sin(u * 40)) : 1;
      const alpha = (0.9 - 0.25 * u) * (u > 0.8 && u < 0.94 ? 0.55 : 1);
      points.push({ x, y, w: rad * 0.098 * belly * dry, alpha });
    }
    const drops = [];
    const count = 10 + Math.floor(rand() * 6);
    for (let i = 0; i < count; i += 1) {
      const a = rand() * TAU;
      const out = rand() < 0.68;
      const dist = rad * (out ? 1.06 + rand() * 0.34 : 0.55 + rand() * 0.3);
      drops.push({
        x: cx + Math.cos(a) * dist,
        y: cy + Math.sin(a) * dist * squash,
        r: rad * (0.016 + rand() * 0.045),
        alpha: 0.35 + rand() * 0.4,
      });
    }
    return { cx, cy, rad, points, drops, sealSize: rad * 0.56, sealX: cx + rad * 0.78, sealY: cy + rad * 0.8 };
  }

  function draw(ctx, size, ring, progress) {
    ctx.clearRect(0, 0, size, size);
    const upto = Math.max(2, Math.floor(ring.points.length * Math.min(1, progress)));
    ctx.lineCap = "round";
    for (let i = 1; i < upto; i += 1) {
      const a = ring.points[i - 1];
      const b = ring.points[i];
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.strokeStyle = `rgba(34,28,20,${String(Math.min(0.92, a.alpha))})`;
      ctx.lineWidth = Math.max(0.6, a.w);
      ctx.stroke();
    }
    if (progress > 0.82) {
      const k = Math.min(1, (progress - 0.82) / 0.18);
      for (const drop of ring.drops) {
        ctx.beginPath();
        ctx.arc(drop.x, drop.y, Math.max(0.4, drop.r * k), 0, TAU);
        ctx.fillStyle = `rgba(34,28,20,${String(drop.alpha * k)})`;
        ctx.fill();
      }
    }
    if (progress > 0.94) {
      const k = Math.min(1, (progress - 0.94) / 0.06);
      const s = ring.sealSize * (0.8 + 0.2 * k);
      ctx.save();
      ctx.translate(ring.sealX, ring.sealY);
      ctx.rotate(-0.06);
      ctx.globalAlpha = 0.85 * k;
      ctx.strokeStyle = "#a3311f";
      ctx.lineWidth = Math.max(1, s * 0.09);
      ctx.strokeRect(-s / 2, -s / 2, s, s);
      ctx.fillStyle = "#a3311f";
      ctx.font = `${String(Math.round(s * 0.62))}px KaiTi, STKaiti, serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("入", 0, s * 0.04);
      ctx.restore();
    }
  }

  /** 在 `container` 的 `(x, y)`（容器坐标）画一圈墨，`duration` 毫秒画完。 */
  function play(container, options) {
    const opts = options || {};
    const size = Math.max(48, Math.round(Number(opts.size) || 96));
    const duration = Math.max(200, Math.round(Number(opts.duration) || 760));
    const seed = Number(opts.seed) || 7;
    if (!container || typeof document === "undefined") return Promise.resolve(null);
    const canvas = document.createElement("canvas");
    canvas.className = "script-enso-canvas";
    const dpr = Math.min(2, (typeof window !== "undefined" && window.devicePixelRatio) || 1);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    canvas.style.left = `${Math.round((Number(opts.x) || 0) - size / 2)}px`;
    canvas.style.top = `${Math.round((Number(opts.y) || 0) - size / 2)}px`;
    container.appendChild(canvas);
    const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    if (!ctx) {
      canvas.remove();
      return Promise.resolve(null);
    }
    const ring = ringPoints(seed, size * dpr);
    const start = typeof performance !== "undefined" ? performance.now() : Date.now();
    return new Promise((resolve) => {
      const step = (now) => {
        const k = Math.min(1, (now - start) / duration);
        draw(ctx, size * dpr, ring, k);
        if (k < 1) {
          window.requestAnimationFrame(step);
        } else {
          window.setTimeout(() => canvas.remove(), 220);
          resolve(canvas);
        }
      };
      window.requestAnimationFrame(step);
    });
  }

  return { play };
})();

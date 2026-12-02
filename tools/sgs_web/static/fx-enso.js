/* ============================================================================
 * fx-enso.js —— 毛笔圈（圆相）动效 + 静态烘焙
 *
 * **原样复制** `prototypes/script-mode-ui/enso.js`（用户 2026-12-02：「按 index 来，
 * 不要擅作主张」）。整份文件逐字搬，只留两处**非视觉**适配：
 *   1. 全局名 `Enso` → `SgsEnso`（本仓既有调用点与脚本清单用这个名字）；
 *   2. 没有 2D 上下文的环境（烟测垫片 / 无画布）直接返回，不抛错——
 *      真浏览器里走的是原型那条一模一样的代码。
 *
 * 原型里只做一件事：点节点时在图标外画一圈墨，收笔落一枚小朱印；
 * 走完把同一圈烘成 dataURL，留给"已走过"的节点常驻（毛笔墨圈）。
 *
 * 视觉语言沿用 outputs/sgs-skill-fx 的技能墨字动效：湿墨叠干笔、飞白断笔、
 * 墨点外溅、朱印收口。没有直接复用那份 IIFE 是因为它按"武将块 + 名字字形"
 * 烘焙排版，节点只有 36px、只需要一圈；这里的笔触参数是为了 64px 画布重调的。
 * ========================================================================== */
"use strict";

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

  function easeOut(t) { return 1 - Math.pow(1 - t, 3); }

  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  /** 一圈笔触的几何：点列 + 每点的宽度 / 透明度 / 飞白标记。 */
  function buildRing(seed, size, opts) {
    const o = opts || {};
    const cx = size / 2;
    const cy = size / 2;
    const rad = size * (o.radius || 0.358);
    const rand = rng(seed);
    const phase1 = rand() * TAU;
    const phase2 = rand() * TAU;
    const start = -2.32 + (rand() - 0.5) * 0.3;
    const sweep = TAU * (1.045 + rand() * 0.035);
    const steps = 260;
    const wobble = 0.011 + rand() * 0.006;
    const squash = 0.965 + rand() * 0.03;
    const tilt = (rand() - 0.5) * 0.09;
    const points = [];
    for (let i = 0; i <= steps; i += 1) {
      const u = i / steps;
      const a = start + sweep * u;
      const r = rad * (1 + wobble * Math.sin(a * 3 + phase1) + wobble * 0.55 * Math.sin(a * 7 + phase2));
      const x = cx + Math.cos(a) * r * Math.cos(tilt) - Math.sin(a) * r * squash * Math.sin(tilt);
      const y = cy + Math.cos(a) * r * Math.sin(tilt) + Math.sin(a) * r * squash * Math.cos(tilt);
      /* 宽度：起笔细、中段厚、收笔渐细 + 一处干笔。 */
      const belly = 0.58 + 0.62 * Math.pow(Math.sin(Math.PI * Math.min(1, u * 1.02)), 0.7);
      const dry = u > 0.8 && u < 0.94 ? 0.42 + 0.35 * Math.abs(Math.sin(u * 40)) : 1;
      const alpha = (0.9 - 0.25 * u) * (u > 0.8 && u < 0.94 ? 0.55 : 1);
      points.push({ x, y, a, u, w: rad * 0.098 * belly * dry, alpha });
    }
    /* 墨点：一部分在圈外，一部分在圈内。 */
    const drops = [];
    const dropCount = 11 + Math.floor(rand() * 6);
    for (let i = 0; i < dropCount; i += 1) {
      const a = rand() * TAU;
      const out = rand() < 0.68;
      const dist = rad * (out ? 1.06 + rand() * 0.34 : 0.55 + rand() * 0.3);
      drops.push({
        a,
        x: cx + Math.cos(a) * dist,
        y: cy + Math.sin(a) * dist * squash,
        r: rad * (0.016 + rand() * 0.045),
        alpha: 0.35 + rand() * 0.4,
      });
    }
    return {
      cx, cy, rad, start, sweep, points, drops,
      seal: {
        x: cx + rad * 0.78,
        y: cy + rad * 0.8,
        size: rad * 0.56,
        rot: 0.06 + rand() * 0.05,
      },
    };
  }

  /** 画已走进度里的那一段（progress 0..1；1 = 整圈）。 */
  function paintRing(ctx, ring, progress, opts) {
    const o = opts || {};
    const ink = o.ink || "34, 26, 17";
    const pts = ring.points;
    const upto = Math.max(1, Math.round((pts.length - 1) * clamp(progress, 0, 1)));
    if (o.bleed !== false) {
      /* 湿墨洇开：同一段路径、更宽、更淡。 */
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = "rgba(" + ink + ",.055)";
      for (let i = 0; i < upto; i += 1) {
        const p = pts[i];
        const q = pts[i + 1] || p;
        ctx.beginPath();
        ctx.lineWidth = p.w * 2.5;
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(q.x, q.y);
        ctx.stroke();
      }
      ctx.restore();
    }
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (let i = 0; i < upto; i += 1) {
      const p = pts[i];
      const q = pts[i + 1] || p;
      ctx.strokeStyle = "rgba(" + ink + "," + p.alpha.toFixed(3) + ")";
      ctx.lineWidth = Math.max(0.5, p.w);
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(q.x, q.y);
      ctx.stroke();
    }
    /* 干笔擦痕：只在圈的上半段随机几笔，压在主线上面。 */
    ctx.globalCompositeOperation = "destination-out";
    for (let i = 0; i < upto; i += 1) {
      const p = pts[i];
      if (p.w < 1.1) continue;
      const g = Math.sin(i * 12.9898) * 43758.5453;
      const f = g - Math.floor(g);
      if (f > 0.09) continue;
      ctx.strokeStyle = "rgba(0,0,0,.22)";
      ctx.lineWidth = p.w * 0.9;
      ctx.beginPath();
      ctx.moveTo(p.x - p.w * 0.2, p.y - p.w * 0.2);
      ctx.lineTo(p.x + p.w * 0.2, p.y + p.w * 0.2);
      ctx.stroke();
    }
    ctx.restore();
    /* 飞溅的墨点：按角度揭开——笔尖扫到哪儿，墨点出现在哪儿。 */
    for (const drop of ring.drops) {
      const u = ((drop.a - ring.start) % TAU + TAU) % TAU / ring.sweep;
      if (u > progress + 0.015) continue;
      const fade = clamp((progress - u) * 5, 0, 1);
      ctx.save();
      ctx.fillStyle = "rgba(" + ink + "," + (drop.alpha * fade).toFixed(3) + ")";
      ctx.beginPath();
      ctx.ellipse(drop.x, drop.y, drop.r, drop.r * 1.25, drop.a, 0, TAU);
      ctx.fill();
      ctx.restore();
    }
    /* 笔尖上的湿墨珠（progress < 1）。 */
    if (progress < 0.995) {
      const p = pts[Math.min(pts.length - 1, upto)];
      ctx.save();
      ctx.fillStyle = "rgba(" + ink + ",.92)";
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(1, p.w * 0.62), 0, TAU);
      ctx.fill();
      ctx.globalAlpha = 0.18;
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(2, p.w * 1.9), 0, TAU);
      ctx.fill();
      ctx.restore();
    }
  }

  /** 小朱印（「过」/「入」）：红底 + 阳文。 */
  function paintSeal(ctx, ring, label, alpha) {
    if (alpha <= 0) return;
    const s = ring.seal;
    ctx.save();
    ctx.translate(s.x, s.y);
    ctx.rotate(s.rot);
    ctx.globalAlpha = alpha;
    const half = s.size / 2;
    ctx.fillStyle = "rgba(163, 49, 31, .9)";
    ctx.fillRect(-half, -half, s.size, s.size);
    ctx.strokeStyle = "rgba(245, 230, 207, .85)";
    ctx.lineWidth = Math.max(0.7, s.size * 0.055);
    ctx.strokeRect(-half + s.size * 0.11, -half + s.size * 0.11, s.size * 0.78, s.size * 0.78);
    ctx.fillStyle = "rgba(250, 239, 219, .95)";
    ctx.font = `${Math.max(6, Math.round(s.size * 0.6))}px "KaiTi", "STKaiti", serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label || "过", 0, s.size * 0.03);
    ctx.restore();
  }

  const tick = (fn) => setTimeout(() => fn(performance.now()), 16);

  function setupCanvas(canvas, size, dpr) {
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    if (!ctx) return null;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  /** 烘一张静态图（已走过的节点常驻）。返回 dataURL。 */
  function bake(size, seed, opts) {
    const o = opts || {};
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const canvas = document.createElement("canvas");
    const ctx = setupCanvas(canvas, size, dpr);
    if (!ctx) return "";
    const ring = buildRing(seed, size, o);
    ctx.globalAlpha = o.opacity === undefined ? 0.8 : o.opacity;
    paintRing(ctx, { ...ring, drops: o.drops === false ? [] : ring.drops }, 1, o);
    paintSeal(ctx, ring, o.seal === false ? "" : (o.label || "过"), o.seal === false ? 0 : 0.72);
    return canvas.toDataURL("image/png");
  }

  /** 在 host（position:relative 的舞台）上播一圈；返回 Promise。 */
  function play(host, opts) {
    const o = opts || {};
    const size = o.size || 76;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const canvas = document.createElement("canvas");
    canvas.className = "enso-fx";
    canvas.style.cssText = "position:absolute;pointer-events:none;z-index:45;"
      + `left:${(o.x || 0) - size / 2}px;top:${(o.y || 0) - size / 2}px;`
      + `width:${size}px;height:${size}px;`;
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    host.appendChild(canvas);
    const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    if (!ctx) {
      if (canvas.parentNode) canvas.parentNode.removeChild(canvas);
      return Promise.resolve(null);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const ring = buildRing(o.seed || 1, size, o);
    const total = o.duration || 620;
    const sweepMs = total * 0.72;
    const sealAt = total * 0.7;
    const started = performance.now();
    let raf = 0;
    return new Promise((resolve) => {
      function frame(now) {
        const t = now - started;
        const progress = easeOut(clamp(t / sweepMs, 0, 1));
        ctx.clearRect(0, 0, size, size);
        paintRing(ctx, ring, progress, o);
        const sealT = clamp((t - sealAt) / (total * 0.22), 0, 1);
        if (sealT > 0) {
          const s = ring.seal;
          const scale = 1.35 - 0.35 * sealT;
          ctx.save();
          ctx.translate(s.x, s.y);
          ctx.scale(scale, scale);
          ctx.translate(-s.x, -s.y);
          paintSeal(ctx, ring, o.label || "过", sealT * 0.92);
          ctx.restore();
        }
        if (t < total) {
          raf = tick(frame);
        } else {
          if (canvas.parentNode) canvas.parentNode.removeChild(canvas);
          resolve({ seed: o.seed || 1, ring });
        }
      }
      raf = tick(frame);
    });
  }

  return { play, bake, buildRing, paintRing };
})();

/* SGS 前端 · 商店音效（剧本商店票 02；用户 2026-12-03「音效这轮一起」）。
 *
 * **照原型 `prototypes/script-mode-ui/sfx.js` 整段搬**（Web Audio 现场合成、无音频文件；
 * 噪声 + 带通扫频 + 短正弦的同一套颗粒）。只搬商店实际用到的六段——
 *
 *   tick()      点价签：短方波
 *   coin(3)     铜钱飞行：2–5 声金属三连（`startCoinFlight` 落定前）
 *   bag()       技能落进麻布包：布褶擦响 + 木扣
 *   chime()     入包落定：风铃三连
 *   paper()     收摊 / 收起：纸声
 *   denied()    钱不够 / 满包：两声向下短方波
 *
 * 与 `sfx-enso.js` 同姿态：**没有 AudioContext 就静默降级**（不抛错）；不做全局静音开关
 * （棋盘音效的既有口径）。合成参数逐条照原型，不另调音色。
 */
"use strict";

window.SgsShopSfx = (function () {
  let ctx = null;
  let master = null;
  let noise = null;

  function ensure() {
    if (ctx) return ctx;
    const Ctor = typeof window !== "undefined"
      && (window.AudioContext || window.webkitAudioContext);
    if (!Ctor) return null;
    try {
      ctx = new Ctor();
    } catch (error) {
      ctx = null;
      return null;
    }
    master = ctx.createGain();
    master.gain.value = 0.6;
    master.connect(ctx.destination);
    return ctx;
  }

  /** 手势里第一次出声前把挂起的 AudioContext 唤醒（浏览器自动播放策略）。 */
  function wake(ac) {
    if (ac && ac.state === "suspended" && typeof ac.resume === "function") {
      try {
        ac.resume();
      } catch (error) {
        /* 唤醒失败照常静默：表现层不许把流程带崩 */
      }
    }
    return ac;
  }

  function noiseBuffer(ac) {
    if (noise && noise.sampleRate === ac.sampleRate) return noise;
    const seconds = 1.2;
    const buf = ac.createBuffer(1, Math.floor(ac.sampleRate * seconds), ac.sampleRate);
    const data = buf.getChannelData(0);
    let seed = 0x2f6e2b1;
    for (let i = 0; i < data.length; i += 1) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      data[i] = (seed / 0x3fffffff) - 1;
    }
    noise = buf;
    return noise;
  }

  function tone(opts) {
    const ac = wake(ensure());
    if (!ac) return null;
    const o = opts || {};
    const t0 = (o.at === undefined ? ac.currentTime : ac.currentTime + o.at);
    const osc = ac.createOscillator();
    const gain = ac.createGain();
    osc.type = o.type || "sine";
    osc.frequency.setValueAtTime(o.from || 440, t0);
    if (o.to && o.to !== o.from) {
      osc.frequency.exponentialRampToValueAtTime(
        Math.max(20, o.to), t0 + (o.dur || 0.12),
      );
    }
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(
      Math.max(0.0002, o.gain || 0.05), t0 + (o.attack || 0.006),
    );
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + (o.dur || 0.12));
    osc.connect(gain).connect(master);
    osc.start(t0);
    osc.stop(t0 + (o.dur || 0.12) + 0.02);
    return osc;
  }

  function noiseHit(opts) {
    const ac = wake(ensure());
    if (!ac) return null;
    const o = opts || {};
    const dur = o.dur || 0.2;
    const t0 = ac.currentTime + (o.at || 0);
    const src = ac.createBufferSource();
    src.buffer = noiseBuffer(ac);
    src.loop = true;
    const filter = ac.createBiquadFilter();
    filter.type = o.type || "bandpass";
    filter.Q.value = o.q === undefined ? 0.9 : o.q;
    filter.frequency.setValueAtTime(o.from || 1200, t0);
    if (o.to) {
      filter.frequency.exponentialRampToValueAtTime(
        Math.max(60, o.to), t0 + dur,
      );
    }
    const gain = ac.createGain();
    const peak = o.gain === undefined ? 0.1 : o.gain;
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(peak, t0 + (o.attack || 0.02));
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    src.connect(filter).connect(gain).connect(master);
    src.start(t0);
    src.stop(t0 + dur + 0.05);
    return src;
  }

  function tick() {
    tone({ from: 2100, to: 1500, type: "square", dur: 0.03, gain: 0.02 });
  }

  function paper() {
    noiseHit({ from: 2600, to: 1400, q: 0.7, dur: 0.13, gain: 0.05 });
  }

  function coin(count) {
    const n = Math.max(1, count || 3);
    for (let i = 0; i < n; i += 1) {
      const f = 1680 + Math.random() * 900;
      tone({ from: f, to: f * 0.94, type: "triangle", dur: 0.11, gain: 0.038, at: i * 0.055 });
      tone({ from: f * 1.48, type: "sine", dur: 0.07, gain: 0.014, at: i * 0.055 + 0.01 });
    }
    noiseHit({ from: 3800, to: 2400, q: 1.2, dur: 0.09, gain: 0.03 });
  }

  function bag() {
    noiseHit({ from: 760, to: 420, q: 0.7, dur: 0.24, gain: 0.08, attack: 0.03 });
    noiseHit({ from: 520, to: 900, q: 0.9, dur: 0.18, gain: 0.05, attack: 0.02, at: 0.08 });
    tone({ from: 210, to: 120, type: "triangle", dur: 0.13, gain: 0.07, attack: 0.004 });
  }

  function chime() {
    tone({ from: 784, type: "sine", dur: 0.85, gain: 0.045, attack: 0.01 });
    tone({ from: 1176, type: "sine", dur: 0.7, gain: 0.028, attack: 0.012, at: 0.03 });
    tone({ from: 1568, type: "sine", dur: 0.55, gain: 0.014, attack: 0.014, at: 0.06 });
  }

  function denied() {
    tone({ from: 190, to: 150, type: "square", dur: 0.07, gain: 0.04 });
    tone({ from: 160, to: 120, type: "square", dur: 0.09, gain: 0.04, at: 0.09 });
  }

  return { tick, coin, bag, chime, paper, denied };
})();

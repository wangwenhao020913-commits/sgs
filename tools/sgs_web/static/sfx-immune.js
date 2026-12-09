"use strict";

/* SGS 前端 · **免疫伤害**演出的音效（immune-fx 票 03）：`SgsImmuneSfx`。
 *
 * 移植自素材包 `outputs/sgs-immune-fx/sfx-immune.js`。这套声音的基调是「琉璃、落印、虹铃」——
 *   琉璃气声  锁光起：带通噪声 900→5200Hz + 七枚五声音阶泛音（错开 45ms）
 *   落印      字落地：150→52Hz 的闷响 + 96→48Hz 的三角垫 + 2600→900Hz 的纸响 + 1180Hz 的一下"钉"
 *   虹铃      字落地：C6 起的五声音阶小铃，越往后越轻
 *   扫光      sweep 起 → 止：带通噪声 700→4200Hz
 *   收束      fade → 结束：带通噪声 1600→380Hz + 196→146Hz 的余韵
 * 全部 Web Audio 现场合成，没有音频文件、没有外部资源。
 *
 * **接口与 `SgsHealSfx` / `SgsHpLossSfx` 同形**，`sfx-ui.js` 的声道池直接驱动（它不认第二种
 * 形状）：
 *
 *   var lane = SgsImmuneSfx.create(timeline);   // timeline 是**可变**的引用
 *   lane.start();                               // 手势里 resume（没有 AudioContext ⇒ false）
 *   lane.tick(seconds);                         // 每帧喂演出自己的秒数
 *   lane.stop();  lane.mute(on);
 *   SgsImmuneSfx.renderOffline(timeline, seconds)   // ?audiotest=1 / 导出
 *
 * 三条硬口径（与 `sfx.js` / `sfx-heal.js` 一致）：
 * 1. **cue 与画面同一条时钟**：`tick(t)` 的 `t` 就是喂 `fx.draw(t)` 的那个秒数；cue 时刻读
 *    声道里那份可变时间轴（`sfx-ui.js` 开演前把画面模块的 `timeline` 整份写进来），不另读
 *    墙钟。素材包是单场播放器（`unlock / play / stop`）；这里改成**车道适配器**，与雷 / 火 /
 *    回复同一个改法，`RIME / WORD / SWEEP_AT / SWEEP / FADE / DURATION` 全部来自时间轴——
 *    牌桌档压到 1.12s 之后五拍还是同一套比例，本文件不写死任何秒数。
 * 2. **多声道并发**：几条声道共用一个模块级 `AudioContext` + 压缩器；每条声道一个 session
 *    gain（素材页同时两条只响最后一条——这里是按声道隔离的）。
 * 3. **没有 `AudioContext` 就静默降级**：`start()` 返回 false，画面照旧。
 */
(function (global) {
  var SR = 44100;

  /** 共享图：`{ ctx, comp, noise }`。第一次 `start()` 时建；建不出来就一直是 null。 */
  var GRAPH = null;

  /* 三档（载荷没有伤害值，牌桌只有 2 档；素材页 / 将来分档用得上）的响度。 */
  var LEVEL = [0, 0.94, 1.0, 1.06];

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }

  /* ------------------------------------------------------------ 噪声源 ---- */
  function makeNoise(ctx, seconds, seed) {
    var len = Math.max(1, Math.floor(ctx.sampleRate * seconds));
    var buf = ctx.createBuffer(1, len, ctx.sampleRate);
    var data = buf.getChannelData(0);
    var a = seed >>> 0;
    for (var i = 0; i < len; i++) {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      data[i] = (((t ^ (t >>> 14)) >>> 0) / 4294967296) * 2 - 1;
    }
    return buf;
  }

  function compressor(ctx) {
    var comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -18;
    comp.knee.value = 22;
    comp.ratio.value = 3.2;
    comp.attack.value = 0.004;
    comp.release.value = 0.22;
    comp.connect(ctx.destination);
    return comp;
  }

  /* 模块级共享图：几条声道共用，避免每条声道各建一个 AudioContext。 */
  function graph() {
    if (GRAPH) return GRAPH;
    var AC = global.AudioContext || global.webkitAudioContext;
    if (!AC) return null;
    try {
      var ctx = new AC();
      GRAPH = { ctx: ctx, comp: compressor(ctx), noise: makeNoise(ctx, 2.2, 0x51f13) };
    } catch (error) {
      GRAPH = null;
    }
    return GRAPH;
  }

  /* ------------------------------------------------------------ 音色 ---- */

  /* 一个简单的包络：0 → peak（attack）→ 指数落回 0（decay）。 */
  function bump(gainNode, when, attack, decay, peak) {
    var g = gainNode.gain;
    g.setValueAtTime(0.0001, when);
    g.linearRampToValueAtTime(Math.max(0.0002, peak), when + Math.max(0.003, attack));
    g.exponentialRampToValueAtTime(0.0001, when + Math.max(0.01, attack + decay));
  }

  /* 带通噪声：`from` → `to` 扫频，一条气声。 */
  function airy(ctx, out, B, when, dur, from, to, peak, q) {
    if (!(dur > 0.01)) return;
    var src = ctx.createBufferSource();
    src.buffer = B.noise;
    src.loop = true;
    var bp = ctx.createBiquadFilter();
    bp.type = "bandpass";
    bp.Q.value = q || 1.1;
    bp.frequency.setValueAtTime(from, when);
    bp.frequency.exponentialRampToValueAtTime(Math.max(60, to), when + dur);
    var g = ctx.createGain();
    bump(g, when, Math.min(0.18, dur * 0.18), dur * 0.82, peak);
    src.connect(bp);
    bp.connect(g);
    g.connect(out);
    src.start(when);
    src.stop(when + dur + 0.05);
  }

  /* 正弦 / 三角音：一声短音，指数衰减。 */
  function tone(ctx, out, when, freq, dur, peak, type, sweepTo) {
    var osc = ctx.createOscillator();
    osc.type = type || "sine";
    osc.frequency.setValueAtTime(freq, when);
    if (sweepTo) osc.frequency.exponentialRampToValueAtTime(Math.max(30, sweepTo), when + dur);
    var g = ctx.createGain();
    bump(g, when, Math.min(0.012, dur * 0.12), dur * 0.88, peak);
    osc.connect(g);
    g.connect(out);
    osc.start(when);
    osc.stop(when + dur + 0.05);
  }

  /* 锁光：一层很薄的高频气声 + 七个错开的泛音（五声音阶），像琉璃被点亮。 */
  function shimmer(ctx, out, B, when, dur, level) {
    airy(ctx, out, B, when, dur, 900, 5200, 0.085 * level, 1.4);
    var base = 523.25;                                  // C5
    var steps = [0, 2, 4, 7, 9, 12, 16];                // 五声音阶（C D E G A C E）
    for (var i = 0; i < steps.length; i++) {
      var f = base * Math.pow(2, steps[i] / 12);
      tone(ctx, out, when + i * 0.045, f, Math.max(0.18, dur - i * 0.03), 0.018 * level, "sine", f * 1.004);
    }
  }

  /* 落印：低频闷响 + 一点纸的干响 + 金属"钉"住的一下。 */
  function seal(ctx, out, B, when, tier, level) {
    var weight = (1 + (tier - 1) * 0.18) * level;
    tone(ctx, out, when, 150, 0.28, 0.27 * weight, "sine", 52);
    tone(ctx, out, when, 96, 0.16, 0.14 * weight, "triangle", 48);
    airy(ctx, out, B, when, 0.075, 2600, 900, 0.14 * level, 0.8);
    tone(ctx, out, when + 0.004, 1180, 0.10, 0.038 * level, "sine", 980);
  }

  /* 虹铃：落印同时散开的一串小铃（越往后越轻）。 */
  function chime(ctx, out, when, tier, level) {
    var base = 1046.5;                                  // C6
    var steps = tier >= 3 ? [0, 4, 7, 11, 14, 19]
      : (tier >= 2 ? [0, 4, 7, 11, 14] : [0, 4, 7, 11]);
    for (var i = 0; i < steps.length; i++) {
      var f = base * Math.pow(2, steps[i] / 12);
      tone(ctx, out, when + 0.015 + i * 0.055, f, 0.62 - i * 0.03,
        0.030 * (1 - i * 0.10) * level, "sine", f * 0.998);
    }
  }

  /* 扫光：一道过去的空气声。 */
  function sweep(ctx, out, B, from, dur, level) {
    if (!(dur > 0.02)) return;
    airy(ctx, out, B, from, dur, 700, 4200, 0.050 * level, 2.2);
  }

  /* 收束：很轻的下行气声 + 一声闷的余韵。 */
  function tail(ctx, out, B, when, dur, level) {
    if (!(dur > 0.05)) return;
    airy(ctx, out, B, when, dur, 1600, 380, 0.040 * level, 1.6);
    tone(ctx, out, when, 196, dur * 0.8, 0.026 * level, "sine", 146);
  }

  /* ------------------------------------------------------------ 排程 ---- */

  /** 一档演出的全部事件（cue 只从时间轴读）。
   *
   * `exact` 两种模式与 `sfx-heal.js` 同口径：
   * - `false`（车道 tick）：只排 `(fromT, toT]` 里的事件，落在 `when0`（≈ 现在）；
   * - `true`（离线渲染）：排全部，落在 `when0 + time - fromT`。
   */
  function fireEvents(ctx, out, B, T, fromT, toT, when0, exact) {
    var tier = Math.round(Number(T.TIER));
    if (!isFinite(tier) || tier < 1) tier = 2;
    tier = Math.min(3, tier);
    var level = LEVEL[tier] || 1;
    function seconds(value) {
      var n = Number(value);
      return isFinite(n) && n > 0 ? n : 0;
    }
    var rime = seconds(T.RIME);
    var word = seconds(T.WORD);
    var sweepAt = seconds(T.SWEEP_AT);
    var sweepEnd = seconds(T.SWEEP);
    var fade = seconds(T.FADE);
    var duration = seconds(T.DURATION);
    var events = [];
    function at(time, fire) {
      if (time > 0) events.push({ at: time, fire: fire });
    }
    function whenOf(time) {
      return when0 + (exact ? Math.max(0, time - fromT) : 0);
    }

    /* 锁光：一段很薄的琉璃气声，一直铺到落印 */
    at(rime, function (when) {
      shimmer(ctx, out, B, when, Math.max(0.18, word - rime), level);
    });
    /* 落印：闷响 + 虹铃 */
    at(word, function (when) {
      seal(ctx, out, B, when, tier, level);
      chime(ctx, out, when, tier, level);
    });
    /* 扫光：sweep 起 → 止 */
    at(sweepAt, function (when) {
      sweep(ctx, out, B, when, Math.max(0, sweepEnd - sweepAt), level);
    });
    /* 收束：fade → 摘层 */
    at(fade, function (when) {
      tail(ctx, out, B, when, Math.max(0, duration - fade), level);
    });

    for (var e = 0; e < events.length; e++) {
      var event = events[e];
      if (!(event.at > fromT && event.at <= toT)) continue;
      event.fire(whenOf(event.at));
    }
  }

  /* ------------------------------------------------------------ 声道 ---- */
  function create(timeline) {
    var T = timeline || {};
    var session = null;
    var on = false;
    var lastT = -1;
    var muted = false;

    return {
      start: function () {
        var g = graph();
        if (!g) return false;
        if (g.ctx.state === "suspended" && typeof g.ctx.resume === "function") {
          g.ctx.resume();
        }
        if (session) {
          try { session.disconnect(); } catch (error) { /* ignore */ }
        }
        session = g.ctx.createGain();
        session.gain.value = muted ? 0 : 1;
        session.connect(g.comp);
        on = true;
        lastT = -1;
        return true;
      },
      stop: function () {
        on = false;
        var g = graph();
        if (!session || !g) return;
        var old = session;
        session = null;
        try { old.gain.setTargetAtTime(0.0001, g.ctx.currentTime, 0.015); } catch (error) { /* ignore */ }
        setTimeout(function () {
          try { old.disconnect(); } catch (error) { /* ignore */ }
        }, 110);
      },
      mute: function (mutedFlag) {
        muted = Boolean(mutedFlag);
        if (session) session.gain.value = muted ? 0 : 1;
      },
      /* 每帧喂演出自己的秒数（与 `fx.draw(t)` 同一个数）。第一帧只记游标。 */
      tick: function (t, voice) {
        if (!on) { lastT = t; return; }
        var g = graph();
        if (!g || !session) { lastT = t; return; }
        if (lastT < 0) { lastT = t; return; }
        if (t > lastT) {
          fireEvents(g.ctx, session, g, T, lastT, t, g.ctx.currentTime, false);
        }
        lastT = t;
      }
    };
  }

  /* ------------------------------------------------------------ 离线 ---- */
  function stats(buffer) {
    var peak = 0, sum = 0, count = 0;
    for (var ch = 0; ch < buffer.numberOfChannels; ch++) {
      var d = buffer.getChannelData(ch);
      for (var i = 0; i < d.length; i++) {
        var v = d[i];
        if (!isFinite(v)) continue;
        var av = Math.abs(v);
        if (av > peak) peak = av;
        sum += v * v;
        count++;
      }
    }
    return { peak: +peak.toFixed(4), rms: +Math.sqrt(sum / Math.max(1, count)).toFixed(4) };
  }

  /** `?audiotest=1` / 导出：按给定时间轴离线渲染一遍，回总电平 + 五个窗口。 */
  function renderOffline(timeline, seconds) {
    var OAC = global.OfflineAudioContext || global.webkitOfflineAudioContext;
    if (!OAC) return Promise.resolve(null);
    var T = timeline || {};
    var dur = Number(seconds) > 0 ? Number(seconds) : (Number(T.DURATION) || 1.1);
    var ctx = new OAC(2, Math.ceil(SR * (dur + 0.2)), SR);
    var comp = compressor(ctx);
    var noise = makeNoise(ctx, 2.2, 0x51f13);
    var master = ctx.createGain();
    master.gain.value = 1;
    master.connect(comp);
    fireEvents(ctx, master, { noise: noise }, T, 0, Infinity, 0, true);
    return ctx.startRendering().then(function (buffer) {
      function win(a, b) {
        var i0 = Math.max(0, Math.floor(a * SR));
        var i1 = Math.min(buffer.length, Math.floor(b * SR));
        var s = 0, peak = 0;
        for (var i = i0; i < i1; i++) {
          var x = buffer.getChannelData(0)[i];
          s += x * x;
          if (Math.abs(x) > peak) peak = Math.abs(x);
        }
        var n = Math.max(1, i1 - i0);
        return { rms: +Math.sqrt(s / n).toFixed(4), peak: +peak.toFixed(4) };
      }
      return {
        total: stats(buffer),
        rime: win(Number(T.RIME) || 0, (Number(T.RIME) || 0) + 0.10),
        word: win(Number(T.WORD) || 0, (Number(T.WORD) || 0) + 0.16),
        sweep: win(Number(T.SWEEP_AT) || 0, (Number(T.SWEEP_AT) || 0) + 0.18),
        fade: win(Number(T.FADE) || 0, (Number(T.FADE) || 0) + 0.12),
        duration: +dur.toFixed(2)
      };
    });
  }

  global.SgsImmuneSfx = {
    create: create,
    renderOffline: renderOffline,
    /* 五个音色单独导出：调音时不必碰排程。 */
    shimmer: shimmer, seal: seal, chime: chime, sweep: sweep, tail: tail
  };
})(window);

/* SGS 前端 · 魔境「幽思境」开启的**音效**：边雾的呼吸 → 吞没的低鸣 → 停顿里的一记心跳 →
 * 风压爆开（次低频 + 裂空 + 金属泛音 + 呼啸）→ 2 秒风尾 → 墨梅飘零的细碎清音。
 *
 * 姿态照 `sfx-death.js` / `sfx-chain.js`：Web Audio **现场合成**（仓库里没有音频文件）、
 * `create()` 返回一个播放器、模块本身**不持有时钟**（cue 时刻从 `SgsRealmFX.PARAMS` 读，
 * 画面与声音同一张表，不另抄一份）、`renderOffline` 只给离线电平读数用。它是**一次性排程器**
 * （`play(fromT, speed)` 一次性排完整段、`stop()` 收掉），不进 `sfx-ui.js` 的伤害声道池。
 *
 * 牌桌档时长是 `anim.ini` 的 `realm_fx_total`（缺省 6000ms），所以排播层调 `play(0, speed)`
 * ——`speed = 6.00 / 牌桌秒`，与画面 `draw(t)` 用的是同一个倍率。
 *
 * 已知边界（与 `sfx-death.js` 同形）：模块里只有**一个 bus**，两条同时开演时后开的 `play`
 * 会顶掉前一条。入境一次只有一条，没做多声道。
 *
 * 常音量的唯一调音处是下面那张 `VOICE` 表。
 */
"use strict";

(function (global) {
  var NOISE = 1.6;

  /* 调音台：只在这里改音量（冲击那几路加起来会被压缩器压一下，别逐路往大调） */
  var VOICE = {
    mist: 0.075,     /* 边雾：滤过的气声 */
    drone: 0.085,    /* 雾里那条低频 */
    shimmer: 0.020,  /* 吞没前的细高音 */
    hush: 0.030,     /* 停顿：气声收掉、只留一点底噪 */
    heart: 0.20,     /* 停顿里那一下心跳 */
    boom: 0.52,      /* 冲击：次低频 */
    crack: 0.26,     /* 冲击：裂空 */
    ring: 0.075,     /* 冲击：金属泛音 */
    whoosh: 0.22,    /* 冲击：呼啸 */
    wind: 0.14,      /* 风尾（2s 内衰到 0） */
    gust: 0.09,      /* 风尾里的两阵风 */
    bell: 0.055,     /* 冲击结束的一声清磬 */
    petal: 0.016     /* 墨梅的细碎清音 */
  };

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }

  /* ------------------------------------------------------------ 时间表 ---- */
  function cues() {
    var FX = global.SgsRealmFX;
    var T = FX && FX.PARAMS ? FX.PARAMS : null;
    if (!T) {
      T = {
        mistAt: 0, swallowAt: 2.0, burstAt: 2.34, shockEndAt: 4.34,
        petalFadeAt: 4.34, duration: 6.0
      };
    }
    return {
      mist: T.mistAt,
      edge: T.mistAt + 0.35,
      swallow: T.swallowAt,
      burst: T.burstAt,
      shockEnd: T.shockEndAt,
      settle: T.petalFadeAt,
      end: T.duration
    };
  }

  /* ------------------------------------------------------------ 噪声源 ---- */
  function noiseBuffer(ac) {
    if (ac.__realmNoise) return ac.__realmNoise;
    var len = Math.floor(ac.sampleRate * NOISE);
    var buf = ac.createBuffer(1, len, ac.sampleRate);
    var d = buf.getChannelData(0);
    var seed = 20261213;                    /* 固定种子：离线渲染两次电平一样 */
    for (var i = 0; i < len; i++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      d[i] = (seed / 0x7fffffff) * 2 - 1;
    }
    ac.__realmNoise = buf;
    return buf;
  }

  function noise(ac, t, dur) {
    var src = ac.createBufferSource();
    src.buffer = noiseBuffer(ac);
    src.loop = true;
    src.start(t);
    src.stop(t + dur);
    return src;
  }

  function gain(ac, out) {
    var g = ac.createGain();
    g.connect(out);
    return g;
  }

  function filter(ac, type, freq, q) {
    var f = ac.createBiquadFilter();
    f.type = type;
    f.frequency.value = freq;
    f.Q.value = q == null ? 0.9 : q;
    return f;
  }

  /** 立体声摆位（没有 StereoPanner 的浏览器直接挂在 bus 上，不报错）。 */
  function panned(ac, out, pan) {
    if (typeof ac.createStereoPanner === "function") {
      var p = ac.createStereoPanner();
      p.pan.value = clamp(pan, -1, 1);
      p.connect(out);
      return p;
    }
    return out;
  }

  /* ------------------------------------------------------------ 声音 ---- */

  /** 边雾：一声滤过的气声从 0 涨到吞没前，再加一条很低的长鸣。 */
  function mist(ac, out, list, t0, t1) {
    var dur = Math.max(0.3, t1 - t0);
    var src = noise(ac, t0, dur);
    var bp = filter(ac, "bandpass", 720, 0.7);
    bp.frequency.setValueAtTime(420, t0);
    bp.frequency.linearRampToValueAtTime(1350, t0 + dur);
    var g = gain(ac, out);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(VOICE.mist, t0 + dur * 0.75);
    src.connect(bp);
    bp.connect(g);
    list.push(src);

    var o = ac.createOscillator();
    o.type = "sine";
    o.frequency.setValueAtTime(46, t0);
    o.frequency.linearRampToValueAtTime(62, t0 + dur);
    var og = gain(ac, out);
    og.gain.setValueAtTime(0.0001, t0);
    og.gain.exponentialRampToValueAtTime(VOICE.drone, t0 + dur * 0.60);
    o.connect(og);
    o.start(t0);
    o.stop(t0 + dur);
    list.push(o);
  }

  /** 吞没前那一下"收紧"：两条差半度的细高音往上滑（停顿时会被掐断，不要紧）。 */
  function shimmer(ac, out, list, t0, t1) {
    var dur = Math.max(0.2, t1 - t0);
    var freqs = [320, 481];
    for (var i = 0; i < freqs.length; i++) {
      var o = ac.createOscillator();
      o.type = "sine";
      o.frequency.setValueAtTime(freqs[i], t0);
      o.frequency.linearRampToValueAtTime(freqs[i] * 1.5, t0 + dur);
      var g = gain(ac, out);
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(VOICE.shimmer, t0 + dur * 0.85);
      o.connect(g);
      o.start(t0);
      o.stop(t0 + dur);
      list.push(o);
    }
  }

  /** 停顿：气声收成一条极细的底噪 + 一记很低的心跳。 */
  function hush(ac, out, list, t0, t1) {
    var dur = Math.max(0.12, t1 - t0);
    var src = noise(ac, t0, dur);
    var lp = filter(ac, "lowpass", 240, 0.6);
    var g = gain(ac, out);
    g.gain.setValueAtTime(VOICE.hush, t0);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    src.connect(lp);
    lp.connect(g);
    list.push(src);

    var o = ac.createOscillator();
    o.type = "sine";
    o.frequency.setValueAtTime(88, t0);
    o.frequency.exponentialRampToValueAtTime(42, t0 + 0.22);
    var og = gain(ac, out);
    og.gain.setValueAtTime(0.0001, t0);
    og.gain.exponentialRampToValueAtTime(VOICE.heart, t0 + 0.02);
    og.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.30);
    o.connect(og);
    o.start(t0);
    o.stop(t0 + 0.32);
    list.push(o);
  }

  /** 冲击：次低频 + 裂空 + 金属泛音 + 呼啸，四路叠在同一个时刻。 */
  function impact(ac, out, list, t) {
    /* ① 次低频：90 → 34Hz，0.9s 衰完 */
    var o = ac.createOscillator();
    o.type = "sine";
    o.frequency.setValueAtTime(92, t);
    o.frequency.exponentialRampToValueAtTime(34, t + 0.75);
    var og = gain(ac, out);
    og.gain.setValueAtTime(0.0001, t);
    og.gain.exponentialRampToValueAtTime(VOICE.boom, t + 0.012);
    og.gain.exponentialRampToValueAtTime(0.0001, t + 0.95);
    o.connect(og);
    o.start(t);
    o.stop(t + 1.0);
    list.push(o);

    /* ② 裂空：整段噪声，低通 9k → 500，30ms 起、0.4s 收 */
    var src = noise(ac, t, 0.55);
    var lp = filter(ac, "lowpass", 9000, 0.8);
    lp.frequency.setValueAtTime(9000, t);
    lp.frequency.exponentialRampToValueAtTime(520, t + 0.40);
    var g = gain(ac, out);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(VOICE.crack, t + 0.008);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.48);
    src.connect(lp);
    lp.connect(g);
    list.push(src);

    /* ③ 金属泛音：三个非整数倍的正弦，短促（"巨物"才有的那种响） */
    var partials = [523, 737, 1108];
    for (var i = 0; i < partials.length; i++) {
      var po = ac.createOscillator();
      po.type = "triangle";
      po.frequency.setValueAtTime(partials[i] * (1 + 0.004 * i), t);
      var pg = gain(ac, panned(ac, out, i === 0 ? 0 : (i === 1 ? -0.35 : 0.35)));
      pg.gain.setValueAtTime(0.0001, t);
      pg.gain.exponentialRampToValueAtTime(VOICE.ring / (1 + i * 0.5), t + 0.006);
      pg.gain.exponentialRampToValueAtTime(0.0001, t + 0.55 + i * 0.10);
      po.connect(pg);
      po.start(t);
      po.stop(t + 0.9);
      list.push(po);
    }

    /* ④ 呼啸：带通从 260 扫到 2600 再落到 420（风压从身上掠过去） */
    var ws = noise(ac, t, 0.95);
    var bp = filter(ac, "bandpass", 260, 1.6);
    bp.frequency.setValueAtTime(260, t);
    bp.frequency.exponentialRampToValueAtTime(2600, t + 0.16);
    bp.frequency.exponentialRampToValueAtTime(420, t + 0.90);
    var wg = gain(ac, out);
    wg.gain.setValueAtTime(0.0001, t);
    wg.gain.exponentialRampToValueAtTime(VOICE.whoosh, t + 0.05);
    wg.gain.exponentialRampToValueAtTime(0.0001, t + 0.92);
    ws.connect(bp);
    bp.connect(wg);
    list.push(ws);
  }

  /** 风尾：一段一直响到冲击结束的气声（过 lowpass），中途再鼓两阵风。 */
  function wind(ac, out, list, t0, t1) {
    var dur = Math.max(0.3, t1 - t0);
    var src = noise(ac, t0, dur);
    var bp = filter(ac, "bandpass", 620, 0.55);
    var g = gain(ac, out);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(VOICE.wind, t0 + 0.18);
    g.gain.exponentialRampToValueAtTime(0.0001, t1);
    src.connect(bp);
    bp.connect(g);
    list.push(src);

    var gusts = [0.35, 0.72];
    for (var i = 0; i < gusts.length; i++) {
      var gt = t0 + dur * gusts[i];
      var gs = noise(ac, gt, 0.7);
      var gb = filter(ac, "bandpass", 900, 1.1);
      gb.frequency.setValueAtTime(700, gt);
      gb.frequency.linearRampToValueAtTime(1700, gt + 0.6);
      var gg = gain(ac, panned(ac, out, i === 0 ? 0.4 : -0.4));
      gg.gain.setValueAtTime(0.0001, gt);
      gg.gain.exponentialRampToValueAtTime(VOICE.gust, gt + 0.10);
      gg.gain.exponentialRampToValueAtTime(0.0001, gt + 0.66);
      gs.connect(gb);
      gb.connect(gg);
      list.push(gs);
    }
  }

  /** 冲击结束：一声清磬（两支正弦 + 一条慢慢落下去的尾巴）。 */
  function bell(ac, out, list, t, level) {
    var freqs = [784, 1176];
    for (var i = 0; i < freqs.length; i++) {
      var o = ac.createOscillator();
      o.type = "sine";
      o.frequency.setValueAtTime(freqs[i], t);
      var g = gain(ac, out);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(level / (1 + i * 0.8), t + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 1.6);
      o.connect(g);
      o.start(t);
      o.stop(t + 1.7);
      list.push(o);
    }
  }

  /** 墨梅：一声很短的小清音（三角波，两个八度错开），带一点摆位。 */
  function petal(ac, out, list, t, pan, pitch) {
    var o = ac.createOscillator();
    o.type = "triangle";
    o.frequency.setValueAtTime(pitch, t);
    o.frequency.exponentialRampToValueAtTime(pitch * 0.72, t + 0.14);
    var g = gain(ac, panned(ac, out, pan));
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(VOICE.petal, t + 0.006);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.22);
    o.connect(g);
    o.start(t);
    o.stop(t + 0.26);
    list.push(o);
  }

  function schedule(ac, out, fromT, speed) {
    var list = [];
    var c = cues();
    var sp = speed > 0 ? speed : 1;
    function at(t) { return ac.currentTime + Math.max(0, (t - fromT) / sp); }
    function live(t) { return (t - fromT) / sp >= -0.02; }

    if (live(c.mist)) mist(ac, out, list, at(c.mist), at(c.swallow));
    if (live(c.edge)) shimmer(ac, out, list, at(c.edge), at(c.swallow - 0.06));
    if (live(c.swallow)) hush(ac, out, list, at(c.swallow), at(c.burst - 0.01));
    if (live(c.burst)) {
      impact(ac, out, list, at(c.burst));
      wind(ac, out, list, at(c.burst), at(c.shockEnd));
    }
    if (live(c.settle)) bell(ac, out, list, at(c.settle), VOICE.bell);

    /* 墨梅：6 声清音从冲击开始散到收尾（固定种子的时刻/音高/摆位，离线渲染可复现） */
    var seed = 20261213;
    for (var i = 0; i < 6; i++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      var u = seed / 0x7fffffff;
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      var v = seed / 0x7fffffff;
      var pt = c.burst + 0.20 + u * (c.end - c.burst - 0.55);
      if (!live(pt)) continue;
      petal(ac, out, list, at(pt), v * 1.4 - 0.7, 1180 + v * 900);
    }
    return list;
  }

  /* ------------------------------------------------------------ 在线 ---- */
  function create() {
    var ac = null, master = null, bus = null, sources = [], muted = false;

    function stopAll() {
      for (var i = 0; i < sources.length; i++) {
        try { sources[i].stop(); } catch (e) { /* 已经停过 */ }
      }
      sources = [];
      if (bus) {
        try { bus.disconnect(); } catch (e) { /* 忽略 */ }
        bus = null;
      }
    }

    return {
      unlock: function () {
        if (!ac) {
          var Ctor = global.AudioContext || global.webkitAudioContext;
          if (!Ctor) return Promise.resolve(false);
          try { ac = new Ctor(); } catch (e) { return Promise.resolve(false); }
          master = ac.createGain();
          master.gain.value = muted ? 0 : 0.9;
          var comp = ac.createDynamicsCompressor();
          comp.threshold.value = -14;
          comp.knee.value = 12;
          comp.ratio.value = 5;
          comp.attack.value = 0.004;
          comp.release.value = 0.22;
          master.connect(comp);
          comp.connect(ac.destination);
        }
        if (ac.state === "suspended" && typeof ac.resume === "function") ac.resume();
        return Promise.resolve(true);
      },
      play: function (fromT, speed) {
        var ready = this.unlock();
        var self = this;
        return ready.then(function (ok) {
          if (!ok || muted) return false;
          stopAll();
          bus = ac.createGain();
          bus.connect(master);
          try {
            sources = schedule(ac, bus, Math.max(0, Number(fromT) || 0), Number(speed) || 1);
          } catch (e) {
            sources = [];
            return false;
          }
          self.__sources = sources.slice();
          return true;
        });
      },
      stop: function () { stopAll(); },
      mute: function (on) {
        muted = Boolean(on);
        if (master) master.gain.value = muted ? 0 : 0.9;
        if (muted) stopAll();
      }
    };
  }

  function renderOffline(seconds) {
    var Offline = global.OfflineAudioContext || global.webkitOfflineAudioContext;
    if (!Offline) return Promise.resolve({ available: false });
    var dur = Math.max(0.2, Number(seconds) || 6);
    var ac = new Offline(2, Math.ceil(44100 * dur), 44100);
    var out = ac.createGain();
    out.gain.value = 0.9;
    var comp = ac.createDynamicsCompressor();
    comp.threshold.value = -14;
    comp.knee.value = 12;
    comp.ratio.value = 5;
    comp.attack.value = 0.004;
    comp.release.value = 0.22;
    out.connect(comp);
    comp.connect(ac.destination);
    schedule(ac, out, 0, 1);
    return ac.startRendering().then(function (buf) {
      var ch = buf.getChannelData(0);
      var ch2 = buf.numberOfChannels > 1 ? buf.getChannelData(1) : ch;
      var peak = 0, sum = 0;
      for (var i = 0; i < ch.length; i++) {
        var v = Math.abs(ch[i]);
        if (v > peak) peak = v;
        sum += ch[i] * ch[i];
      }
      var windows = [];
      var win = Math.floor(44100 * 0.25);
      for (var w = 0; w * win < ch.length; w++) {
        var s = 0, n = 0;
        for (var j = w * win; j < Math.min(ch.length, (w + 1) * win); j++) { s += ch[j] * ch[j]; n++; }
        windows.push(+(Math.sqrt(s / Math.max(1, n))).toFixed(4));
      }
      var peak2 = 0;
      for (var k = 0; k < ch2.length; k += 7) peak2 = Math.max(peak2, Math.abs(ch2[k]));
      return {
        available: true,
        peak: +peak.toFixed(3),
        peakR: +peak2.toFixed(3),
        rms: +Math.sqrt(sum / ch.length).toFixed(4),
        windows: windows,
        duration: +dur.toFixed(2)
      };
    });
  }

  global.SgsRealmSfx = {
    create: create,
    renderOffline: renderOffline,
    cues: cues,
    VOICE: VOICE
  };
})(window);

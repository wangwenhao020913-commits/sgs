"use strict";
/* SGS 前端 · **战斗字效**的声音（battle-letter-fx 票 01）：开战 / 大捷 / 惜败三幕各一条 WAV
 * （`static/media/kaizhan.wav` / `dajie.wav` / `xibai.wav`，用户素材，原型 `media/` 原样搬进来）。
 *
 * 与别的音效家族同一姿态（照 `sfx-voices.js` 的 `Audio` 路径，不是声道池、不是现场合成）：
 *
 * 1. **三幕互斥**：一次只响一声（开战与结局不会同拍；新的一声先停旧的）。第 `n` 幕播完
 *    自己从存活表里摘掉（`ended` / `error` 兜底）。
 * 2. **同一个开关、缺省静音**：开关状态由 `sfx-ui.js` 单向灌进来（`mute(on)`），本模块**不读**
 *    `sfx-ui.js` 的任何内部状态；关着时**连 `Audio` 都不建**（零请求）。
 * 3. **没有 `Audio`（node 垫片 / 关掉媒体能力的浏览器）⇒ 静默降级**：返回 `null`，不抛错。
 *
 * 接口与一次性排程器（`sfx-realm.js` / `sfx-death.js`）同形：
 * `create() → { unlock(), play(kind), stop(), mute(on) }`；只被 `sfx-ui.js` 的
 * `letterSfxEnsure / letterSfxPlay / letterSfxStop / letterSfxMute` 四个调用点驱动。
 *
 * 读数（**不写 DOM**）：`SgsLetterSfx.last()` = 最近一声真的出了声的事实
 * `{kind, src, at}`、`SgsLetterSfx.count()` = 累计出声的条数。
 */
(function (global) {
  /* 三幕 → 音轨文件名（相对 index.html 的同一个目录；key 与 `SGSLetterFX` 的 kind 同形）。 */
  var TRACKS = {
    start: "media/kaizhan.wav",
    win: "media/dajie.wav",
    lose: "media/xibai.wav"
  };

  /** 唯一一个音量数（与卡牌语音同一个响度口径；素材只有一条，不做逐幕归一）。 */
  var VOLUME = 0.75;

  /** 最近一声真的出了声的事实（`last()` 的读数）。 */
  var lastEvent = null;

  /** 累计真的出了声的条数（`count()` 的读数）。 */
  var triggered = 0;

  /** 构造器：浏览器的 `Audio`；没有就返回 `null`（静默降级）。 */
  function audioCtor() {
    return typeof global.Audio === "function" ? global.Audio : null;
  }

  /** 停掉一路：`pause` + 清 `src`（清 `src` 才会真的取消还在下载的那次请求）。 */
  function stopAudio(audio) {
    if (!audio) return;
    try {
      audio.pause();
    } catch (error) {
      // 没 `pause` 的垫片 / 已被回收的元素：静默降级。
    }
    try {
      audio.src = "";
    } catch (error) {
      // `src` 只读的垫片：静默降级。
    }
  }

  /** 建一个播放器（`sfx-ui.js:letterSfxEnsure` 只建一次）。 */
  function create() {
    /** 存活的那几路（正常只有一路；新的一声先停旧的）。 */
    var live = [];

    /** 开关（「♪」）：缺省**静音**，由 `sfx-ui.js:damageSfxMute` 单向灌进来。 */
    var muted = true;

    /** 手势已发生（`unlock()` 只记这一件事：`Audio.play()` 的自动播放策略只认手势）。 */
    var gestureSeen = false;

    function drop(audio) {
      var index = live.indexOf(audio);
      if (index >= 0) live.splice(index, 1);
    }

    function stopAll() {
      for (var i = 0; i < live.length; i += 1) stopAudio(live[i]);
      live = [];
    }

    return {
      /** 手势灌进来（`sfx-ui.js` 的 `damageSfxUnlock` 同一次手势里调）。 */
      unlock: function () {
        gestureSeen = true;
        return true;
      },
      /** 一幕开声；`kind` ∈ `start` / `win` / `lose`。返回那一路 `Audio`（没出声 = `null`）。 */
      play: function (kind) {
        if (muted) return null;
        var src = TRACKS[kind];
        if (!src) return null;
        var Ctor = audioCtor();
        if (!Ctor) return null;
        // 三幕同一时刻只响一声：新的一声先把旧的收掉（开战与结局不会同拍）。
        stopAll();
        var audio = null;
        try {
          audio = new Ctor(src);
        } catch (error) {
          return null;
        }
        audio.volume = VOLUME;
        var onEnd = function () { drop(audio); };
        if (typeof audio.addEventListener === "function") {
          audio.addEventListener("ended", onEnd);
          audio.addEventListener("error", onEnd);
        } else {
          audio.onended = onEnd;
          audio.onerror = onEnd;
        }
        live.push(audio);
        try {
          audio.currentTime = 0;
        } catch (error) {
          // `currentTime` 只读的垫片：静默降级。
        }
        try {
          var started = audio.play();
          // 自动播放被挡（没有手势）⇒ 这一声当作没发生，指针事件不影响画面。
          if (started && typeof started.catch === "function") started.catch(function () { drop(audio); });
        } catch (error) {
          drop(audio);
          return null;
        }
        lastEvent = { kind: kind, src: src, at: Date.now() };
        triggered += 1;
        return audio;
      },
      /** 这一声收尾（画面摘层 / 换局 / 关「♪」）。 */
      stop: stopAll,
      /** 开关灌进来：关就停掉全部存活的那几声（`on` = 静音）。 */
      mute: function (on) {
        muted = Boolean(on);
        if (muted) stopAll();
      },
      /** 只读读数（烟测用）。 */
      state: function () {
        return { muted: muted, gestureSeen: gestureSeen, live: live.length };
      }
    };
  }

  global.SgsLetterSfx = Object.freeze({
    create: create,
    tracks: TRACKS,
    last: function () { return lastEvent; },
    count: function () { return triggered; }
  });
})(window);

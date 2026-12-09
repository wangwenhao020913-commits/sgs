/* SGS 前端 · 剧本棋盘的**开幕声**（票 03 D 的渐入表演；用户 2026-12-09 提供素材）。
 *
 * 素材 = `static/voices/start_bang.mp3`（用户原文件 `D:\SGS_HEROS\start_bang.mp3`，逐字节搬进来）。
 * 只有一段：`bang()` 在**首次进棋盘**的渐入那一刻响（`script-board.js:scriptBoardCameraSync`
 * 的"首次进入"分支，与黑场渐亮 / 3s 停顿**同起点**）——那 3s 空档的画面配这一声。
 *
 * 与 `sfx-enso.js`（墨圈落笔 / 落印）和 `sfx-shop.js`（商店六段）**同姿态**——棋盘音效的
 * 既有口径：
 *  - **不做全局静音开关**：顶栏「♪」只管伤害 / 卡牌语音 / 技能语音那几族（`sfx-ui.js` 单向
 *    灌进 `SgsCardVoice` 等），棋盘这一族一直是不经开关的现场演出；
 *  - 没有 `Audio`（node 垫片 / 关掉媒体能力的浏览器）⇒ **静默降级**（返回 `null`，不抛错）；
 *  - 自动播放策略拒绝 `play()` ⇒ 吞掉被拒的 Promise，画面照旧；
 *  - 自起一路、不打断任何一路（与卡牌语音同一条"可以重复、不会被打断"）。
 *
 * 寿命：约 6 秒的**一次性**表演，比"3s 停顿 + 2s 归位"还长——换局 / 关「♪」都**不**收它
 * （收掉就成了半声；用户要的就是这一段）。要停的先例是 `SgsCardVoice.stopAll()`，本模块不接。
 *
 * `SRC` / `VOLUME` / `last()` 是读数（排障与静态用例读它，不写 DOM）。
 */
"use strict";

window.SgsBoardOpenSfx = (function (global) {
  /** 素材路径：相对 `index.html`（`static/` 下的一层子目录，与卡牌语音同一个家）。 */
  const SRC = "voices/start_bang.mp3";

  /** 开幕声只有一个数（与卡牌语音的 0.75 分开：这一声是"开幕"，略响一档）。 */
  const VOLUME = 0.85;

  /** 最近一次真的建出 `Audio` 的事实（`last()` 的读数）。 */
  let lastPlay = null;

  /** 构造器：浏览器的 `Audio`；没有就返回 `null`（静默降级）。 */
  function audioCtor() {
    if (typeof global.Audio !== "function") return null;
    return global.Audio;
  }

  /** 响一声开幕；没 `Audio` / 被拒 / 抛错都返回 `null`（不抛错、不影响画面）。 */
  function bang() {
    const Ctor = audioCtor();
    if (!Ctor) return null;
    let audio = null;
    try {
      audio = new Ctor(SRC);
    } catch (error) {
      return null;
    }
    try {
      audio.volume = VOLUME;
    } catch (error) {
      // 只读 `volume` 的垫片：静默降级。
    }
    try {
      const pending = audio.play();
      // 自动播放策略 / 用户没交互：被拒的 Promise 吞掉（画面照旧）。
      if (pending && typeof pending.catch === "function") pending.catch(function () {});
    } catch (error) {
      return null;
    }
    lastPlay = {
      src: SRC,
      volume: VOLUME,
      at: typeof Date !== "undefined" && Date.now ? Date.now() : 0,
    };
    return audio;
  }

  /** 读数：最近一次真的出了声的事实（没有则 `null`）。 */
  function last() {
    return lastPlay ? { src: lastPlay.src, volume: lastPlay.volume, at: lastPlay.at } : null;
  }

  return { SRC, VOLUME, bang, last };
})(window);

/* 桥接：`script-board.js` 按**裸全局名**调本模块（与 `SgsEnsoSfx` 同一姿态）——垫片里
 * `window` 是另一个对象，只有顶层 `var` 落在脚本自己的全局作用域里。 */
var SgsBoardOpenSfx = window.SgsBoardOpenSfx;

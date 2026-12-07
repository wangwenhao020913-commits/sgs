/* SGS 前端 · **技能语音**（skills-voice 票 04）：一次技能事件 / 一次阵亡 / 一次胜利念一句
 * 用户提供的 SGS 原声（`pic/portraits/<真名>/<显示名>/voice/…mp3`，`/art/` 已在发）。
 *
 * 与卡牌语音（`sfx-voices.js`）**同姿态、不同键**：那边按"产物牌型 + 性别"查一张静态表；
 * 这边按"**武将显示名 + 技能名 + 变体**"查服务端现扫的索引 `GET /api/skill_voices`（票 03）。
 * 索引的键 = 牌桌载荷里的 `player.hero_name`（`table.js:stageHeroNameOf` 读的同一个字段），
 * 值 = 相对立绘根的 posix 路径；拼 `/art/` 时逐段 `encodeURIComponent`。
 *
 * 四条口径（spec §1 / §6，票 04 §要做什么）：
 *
 * 1. **一条事件一句台词**（= 一次墨字一句）：不做任何按发动去重（2026-12-04 终裁：勤政一次
 *    发动亮三次字 ⇒ 念三句）。**并发无上限**：几条事件就几句，不排队、不丢弃。
 * 2. **可重叠、不打断**：每条新语音**自起一路** `new Audio(...)`，后一条**从不**停前一条；
 *    存活的那几路记在 `live` 里，`ended` / `error` 时摘掉。换局 / 关「♪」才 `stopAll`。
 * 3. **查不到 = 没声音**：索引里没有该武将 / 技能 / 变体 ⇒ 一声不出；给了变体而那一层
 *    没有 ⇒ 回退 `""` 那一层（【整军】的 `成功` / `失败`、阵亡的 `觉醒前` / `觉醒后`）；
 *    **不探测 404、不猜文件名**。
 * 4. **种子随机**：同一录像重放听感一致。种子 = 局种子（`session.js` 换局时 `setSeed` 灌入；
 *    没有就是固定常数 :data:`DEFAULT_SEED`）+ `(seat, skill)` 的播放计数，经确定性哈希
 *    （FNV-1a）选一条。**不用 `Math.random()`**。
 *
 * **觉醒变体**（homebrew-voice-awakened 票 04）：调用方可以不带 `variant`、改带座位级布尔
 * `awakened`——本模块把它翻成 `觉醒后` / `觉醒前` 再查表（缺失即回退 `""`）。今天只有阵亡传
 * 这个键（锋·关羽【心汉】觉醒后换一种死法），技能台词不传。
 *
 * 索引**惰性拉取一次**：首次手势 `unlock()`（`sfx-ui.js` 在同一 tick 里调）或首次 `play()`
 * 触发；没有 `fetch` / 请求失败 / 响应不是 `{heroes: {...}}` ⇒ 静默降级（记 `failed`，
 * 不重试、不抛错）。没有 `Audio`（node 垫片 / 关掉媒体能力）同样静默降级。
 *
 * 读数（实机 / 烟测用，**不写 DOM**）：`last()` = 最近一条真的出了声的事实
 * `{seat, hero, skill, variant, src, at}`、`count()` = 累计条数。`diag()` 另给"为什么没声"
 * （没触发 / 静音 / 坏载荷 / 没索引 / 没素材 / 没 Audio），让"漏播"与"没素材"分得开
 * （票面 §风险）。开关状态由 `sfx-ui.js` **单向**灌进来（`mute(on)`），本模块不读它的
 * 任何内部状态；关着时**连 `Audio` 都不建**（零请求）。
 */
"use strict";

(function (global) {
  /** 素材根：`/art/` 发立绘根（`pic/portraits/`）下的整棵树，mp3 与立绘同一条路由。 */
  var ART_BASE = "/art/";

  /** 索引接口（票 03：现扫、不缓存；前端只在第一次需要时取一次）。 */
  var INDEX_PATH = "/api/skill_voices";

  /** 唯一一个音量数（响度归一不在本票：素材都在用户手上，只能靠耳朵调）。 */
  var VOLUME = 0.9;

  /** 没有局种子时（老载荷 / 合成视图）的固定常数：至少让同一份录像重放一致。 */
  var DEFAULT_SEED = 0;

  /** 手势已发生（`unlock()` 只记这一件事，并顺手起索引；不据此拦播放）。 */
  var gestureSeen = false;

  /** 开关（「♪」）：缺省**静音**，由 `sfx-ui.js` 单向灌进来。 */
  var muted = true;

  /** 局种子：`session.js` 换局时 `setSeed()` 灌一次；换局同时把播放计数归零。 */
  var gameSeed = DEFAULT_SEED;

  /** 索引：`{武将显示名: {skills: {技能: {变体: [路径]}}, 阵亡: {变体: [路径]}, 胜利: {变体: [路径]}}}`；
   *  `null` = 还没拿到。阵亡 / 胜利与技能**同形**（homebrew-voice-awakened 票 02）。 */
  var index = null;

  /** 索引状态：`idle` / `loading` / `ready` / `failed`（只取一次，失败即静默）。 */
  var indexState = "idle";

  /** 已经预热过的武将（`prewarm` 的幂等键：同一局每次 `renderTable` 都会问一遍）。 */
  var warmed = {};

  /** 存活的那几路（每条语音自己一个 `Audio`；`ended` / `error` 时摘掉）。 */
  var live = [];

  /** `(seat, skill) → 播放计数`：种子随机的一半（另一半是局种子）。 */
  var playCounts = new Map();

  /** 最近一条真的出了声的事实（`last()` 的读数）。 */
  var lastEvent = null;

  /** 累计真的出了声的条数（`count()` 的读数）。 */
  var triggered = 0;

  /** 诊断计数（`diag()` 的读数）：区分"没触发"与"没素材"。 */
  var diagCounts = {
    calls: 0,
    played: 0,
    muted: 0,
    badEvent: 0,
    noIndex: 0,
    noFiles: 0,
    noAudio: 0,
  };

  /** 构造器：浏览器的 `Audio`；没有就返回 `null`（静默降级）。 */
  function audioCtor() {
    return typeof global.Audio === "function" ? global.Audio : null;
  }

  /** 从存活表里摘掉一条（重复摘是零动作：`stopAll` 之后 `ended` 还会回来一次）。 */
  function drop(audio) {
    var at = live.indexOf(audio);
    if (at >= 0) live.splice(at, 1);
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

  /** 停掉全部存活语音，**不动**播放计数（关「♪」走这一条：再开时接着抽）。 */
  function stopLive() {
    var audios = live.slice();
    live = [];
    for (var i = 0; i < audios.length; i += 1) stopAudio(audios[i]);
    return audios.length;
  }

  /**
   * 索引惰性拉一次（**成功或失败都不再重试**）。
   *
   * 取法：`window.fetch("/api/skill_voices")` → `response.json()` → `{heroes: {...}}`。
   * 用 `window.fetch` 而不是裸名：与 `global.Audio` 同一姿态（垫片里 `window` 是另一个
   * 对象，测试给它一份假 `fetch` 就能喂任意索引）。任何一步失败都只记 `failed`，不抛错。
   */
  function ensureIndex() {
    if (indexState !== "idle") return index;
    var fetcher = typeof global.fetch === "function" ? global.fetch : null;
    if (!fetcher) {
      indexState = "failed";
      return null;
    }
    indexState = "loading";
    try {
      var request = fetcher(INDEX_PATH);
      if (!request || typeof request.then !== "function") {
        indexState = "failed";
        return null;
      }
      request.then(function (response) {
        if (!response || response.ok === false) {
          indexState = "failed";
          return null;
        }
        var payload = typeof response.json === "function" ? response.json() : null;
        if (!payload || typeof payload.then !== "function") {
          indexState = "failed";
          return null;
        }
        return payload
          .then(function (body) {
            var heroes = body && body.heroes;
            if (!heroes || typeof heroes !== "object") {
              indexState = "failed";
              return;
            }
            index = heroes;
            indexState = "ready";
          })
          .catch(function () {
            indexState = "failed";
          });
      }).catch(function () {
        indexState = "failed";
      });
    } catch (error) {
      indexState = "failed";
    }
    return index;
  }

  /** 一份路径 → `/art/` + 逐段 `encodeURIComponent`（目录名与文件名都可能是中文）。 */
  function artSrc(relative) {
    var parts = String(relative || "").split("/");
    var out = [];
    for (var i = 0; i < parts.length; i += 1) {
      if (!parts[i]) continue;
      out.push(
        typeof encodeURIComponent === "function" ? encodeURIComponent(parts[i]) : parts[i]
      );
    }
    return ART_BASE + out.join("/");
  }

  /**
   * 查一条可用文件列表；查不到返回 `null`（不猜、不回退别的技能）。
   *
   * - 技能：`entry.skills[技能名]` 是 `{变体名: [路径]}`；给了变体而那一层没有 ⇒ 回退
   *   `""` 那一层（【整军】的 `成功` / `失败`、阵亡的 `觉醒前` / `觉醒后` 都走这条）。
   * - 阵亡 / 胜利：服务端把这两栏放在技能表**之外**（`voice/阵亡/` 是类别目录，不是技能），
   *   但**形状与技能同形**（homebrew-voice-awakened 票 02 起）：`{变体名: [路径]}` ⇒ 同一个
   *   查表 / 同一条回退，不认"是数组还是对象"。
   */
  function filesFor(hero, skill, variant) {
    if (!index || !hero || !skill) return null;
    var entry = index[hero];
    if (!entry || typeof entry !== "object") return null;
    var groups = entry.skills && typeof entry.skills === "object" ? entry.skills[skill] : null;
    if (!groups || typeof groups !== "object") groups = entry[skill];
    if (!groups || typeof groups !== "object") return null;
    var wanted = variant ? String(variant) : "";
    var files = groups[wanted];
    if ((!Array.isArray(files) || !files.length) && wanted) files = groups[""];
    return Array.isArray(files) && files.length ? files : null;
  }

  /**
   * **预热**本局在场武将的语音文件（用户 2026-12-04 第 4 条："一句游戏开始时缓存图片语音"）。
   *
   * 只走 `fetch`：不建 `Audio`、不改开关、不计数、不动在播表——目的只是让 HTTP 缓存里
   * 先有这几条 mp3，真到结算那一刻不必再等下载。索引还没就绪 / 没有 `fetch` ⇒ 直接返回 0
   * （静默降级，与别的缺口同一条口径）。**幂等**：同一武将只取一次（`renderTable` 每次
   * 都会问一遍，重复调用是 O(#武将) 的查表，不是重下）。
   *
   * **第四轮改成"等开场过去再错峰"**（用户："④更卡了"）：一次牌桌上 8 名武将可能有几十条
   * mp3，第一版在同一 tick 里全部 `fetch` 出去，瞬间打满浏览器的并发连接、跟 2 s 一次的
   * `GET /api/sessions/...` 抢队（开局 / 首个回合因此发涩）。现在**开局 3 s 后**才开始、
   * 每条错开 **150 ms**（`scheduleWarm`）：整批摊到 ~10 s 上，落在开场记录播完之后，
   * 任何一刻只有一条在路上，轮询与动效不再被挤。
   *
   * 返回值 = 这一次**新**排上的请求条数（读数用；异步发出，函数本身立即返回）。
   */
  var WARM_START_DELAY = 3000;
  var WARM_STEP = 150;

  function scheduleWarm(url, order) {
    try {
      setTimeout(function () {
        try {
          var request = fetch(url, { cache: "force-cache" });
          if (request && typeof request.catch === "function") request.catch(function () {});
        } catch (error) {
          /* 没有 fetch / 被策略拦下：静默降级 */
        }
      }, WARM_START_DELAY + order * WARM_STEP);
    } catch (error) {
      /* 没有 setTimeout：不预热（不影响任何别的行为） */
    }
  }

  function prewarm(heroes) {
    if (!index || typeof fetch !== "function" || !Array.isArray(heroes)) return 0;
    if (muted) return 0;   // 静音：一个字节都不取（与"关着时连 Audio 都不建"同一条口径）
    var scheduled = 0;
    for (var i = 0; i < heroes.length; i += 1) {
      var hero = heroes[i];
      if (!hero || warmed[hero]) continue;
      var entry = index[hero];
      if (!entry || typeof entry !== "object") continue;
      warmed[hero] = true;
      var urls = [];
      var collect = function (value) {
        if (Array.isArray(value)) urls.push.apply(urls, value);
      };
      for (var key in entry) {
        if (!Object.prototype.hasOwnProperty.call(entry, key)) continue;
        var value = entry[key];
        if (Array.isArray(value)) collect(value);
        else if (value && typeof value === "object") {
          for (var variant in value) {
            if (Object.prototype.hasOwnProperty.call(value, variant)) collect(value[variant]);
          }
        }
      }
      for (var j = 0; j < urls.length; j += 1) {
        if (!urls[j]) continue;
        scheduleWarm(artSrc(urls[j]), scheduled);
        scheduled += 1;
      }
    }
    return scheduled;
  }

  /**
   * 确定性选条：FNV-1a(`局种子 \0 seat \0 skill \0 count`) `% 列表长度`。
   *
   * 不用 `Math.random()`：录像重放 / 刷新后同一位置的 `(seed, seat, skill, count)` 恒定，
   * 于是"第几次念、念的是哪一条"都复现。`count` 从 1 起（每次真的选条前 +1）。
   */
  function pickIndex(seat, skill, count, length) {
    var text = [
      String(gameSeed),
      String(seat),
      String(skill),
      String(count),
    ].join("\u0000");
    var hash = 2166136261 >>> 0;
    for (var i = 0; i < text.length; i += 1) {
      hash ^= text.charCodeAt(i);
      hash = Math.imul(hash, 16777619) >>> 0;
    }
    return hash % length;
  }

  /** 一条事实到点：查索引 → 种子选条 → **自起一路** → 播。静音 / 没素材 / 没 Audio 都无声。 */
  function play(event) {
    diagCounts.calls += 1;
    if (muted) {
      diagCounts.muted += 1;
      return null;
    }
    var seat = Number(event && event.seat);
    var hero =
      event && event.hero !== undefined && event.hero !== null ? String(event.hero) : "";
    var skill =
      event && event.skill !== undefined && event.skill !== null
        ? String(event.skill).trim()
        : "";
    if (!Number.isFinite(seat) || !hero || !skill) {
      diagCounts.badEvent += 1;
      return null;
    }
    var Ctor = audioCtor();
    if (!Ctor) {
      diagCounts.noAudio += 1;
      return null;
    }
    ensureIndex();
    if (!index) {
      diagCounts.noIndex += 1;
      return null;
    }
    var variant =
      event && event.variant !== undefined && event.variant !== null
        ? String(event.variant)
        : "";
    /* 觉醒变体（homebrew-voice-awakened 票 04）：没给显式变体时，按座位的 `awakened` 取
     * `觉醒后` / `觉醒前`；那一层没有文件 ⇒ `filesFor` 回退 `""`（今天只有阵亡分了两版，
     * 其它台词一律走平铺那一层，故这条分支对它们是零变化）。调用方只在自己的武将牌上
     * 传这个布尔（借来的技能不按座位觉醒翻）。 */
    if (!variant && event && typeof event.awakened === "boolean") {
      variant = event.awakened ? "觉醒后" : "觉醒前";
    }
    var files = filesFor(hero, skill, variant);
    if (!files) {
      diagCounts.noFiles += 1;
      return null;
    }
    var key = String(seat) + "\u0000" + skill;
    var count = (playCounts.get(key) || 0) + 1;
    playCounts.set(key, count);
    var src = artSrc(files[pickIndex(seat, skill, count, files.length)]);
    var audio = new Ctor(src);
    try {
      audio.volume = VOLUME;
    } catch (error) {
      // 只读 `volume` 的垫片：静默降级。
    }
    live.push(audio);
    var release = function () {
      drop(audio);
    };
    if (typeof audio.addEventListener === "function") {
      audio.addEventListener("ended", release);
      audio.addEventListener("error", release);
    } else {
      audio.onended = release;
      audio.onerror = release;
    }
    try {
      var pending = audio.play();
      // 自动播放策略 / 用户没交互：`play()` 返回被拒的 Promise，静默吞掉（画面照旧）。
      if (pending && typeof pending.catch === "function") pending.catch(function () {});
    } catch (error) {
      drop(audio);
      return null;
    }
    triggered += 1;
    diagCounts.played += 1;
    lastEvent = {
      seat: seat,
      hero: hero,
      skill: skill,
      variant: variant || null,
      src: src,
      at: typeof Date !== "undefined" && Date.now ? Date.now() : 0,
    };
    return audio;
  }

  /** 换局：停掉**全部**存活语音（上一局的台词不拖进新局）。播放计数由 `setSeed` 归零。 */
  function stopAll() {
    return stopLive();
  }

  /** 单向开关（`sfx-ui.js` → 本模块）：关 = 停掉全部存活语音；开 = 下一次事实才建 `Audio`。 */
  function mute(on) {
    muted = Boolean(on);
    if (muted) stopLive();
    return muted;
  }

  /** 手势已发生（`damageSfxUnlock()` 在真实 `pointerdown` 的同一个 tick 里调它）。
   *  首次调用顺手起索引：对局开始前就取好，第一次发动不至于因为等索引而漏念。 */
  function unlock() {
    gestureSeen = true;
    ensureIndex();
    return gestureSeen;
  }

  /**
   * 换局灌种子（`session.js` 在换会话时调）：**同时把播放计数归零**——新局的第几次发动
   * 从 1 重新数，同一录像重放的选条因此完全一致。不是数字（老载荷）⇒ 固定常数。
   */
  function setSeed(seed) {
    var value = Number(seed);
    gameSeed = Number.isFinite(value) ? value : DEFAULT_SEED;
    playCounts = new Map();
    return gameSeed;
  }

  /** 构造器（票面 §要做什么 1）：初始化开关，返回**同一个**声道对象（单例，无 Audio 也不报错）。
   *  `sfx-ui.js` 惰性建它（只有加载了本模块、且用户开过「♪」时才走到），其余调用方直接
   *  按全局名用同一个单例。 */
  function create(options) {
    if (options && Object.prototype.hasOwnProperty.call(options, "muted")) {
      muted = Boolean(options.muted);
      if (muted) stopLive();
    }
    return API;
  }

  /** 读数：最近一条真的出了声的事实（没有则 `null`）。 */
  function last() {
    if (!lastEvent) return null;
    return {
      seat: lastEvent.seat,
      hero: lastEvent.hero,
      skill: lastEvent.skill,
      variant: lastEvent.variant,
      src: lastEvent.src,
      at: lastEvent.at,
    };
  }

  /** 读数：累计真的出了声的条数（静音 / 没素材 / 没 Audio 都不计数）。 */
  function count() {
    return triggered;
  }

  /** 读数：诊断计数 + 索引状态（"漏播"与"没素材"分得开）。 */
  function diag() {
    return {
      calls: diagCounts.calls,
      played: diagCounts.played,
      muted: diagCounts.muted,
      badEvent: diagCounts.badEvent,
      noIndex: diagCounts.noIndex,
      noFiles: diagCounts.noFiles,
      noAudio: diagCounts.noAudio,
      index: indexState,
      live: live.length,
      count: triggered,
    };
  }

  var API = {
    create: create,
    play: play,
    prewarm: prewarm,
    stopAll: stopAll,
    mute: mute,
    unlock: unlock,
    setSeed: setSeed,
    last: last,
    count: count,
    diag: diag,
    VOLUME: VOLUME,
  };

  global.SgsSkillVoice = API;
})(window);

/* 桥接：`session.js` / `effects.js` 按**裸全局名**调本模块（与 `sfx-voices.js` 同一姿态）——
 * 垫片里 `window` 是另一个对象，只有顶层 `var` 落在脚本自己的全局作用域里；
 * `sfx-ui.js` 那侧仍写 `window.SgsSkillVoice`（与它调 `window.SgsCardVoice` 一致）。 */
var SgsSkillVoice = window.SgsSkillVoice;

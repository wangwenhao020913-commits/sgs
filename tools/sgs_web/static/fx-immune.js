"use strict";

/* ============================================================================
 * SGS · 武将牌「免疫伤害」演出的**画面**（immune-fx 票 03）：SgsImmuneFX
 * ----------------------------------------------------------------------------
 * 场景：一次伤害被**免疫**（引擎侧 `Tag.PREVENTED` 或定稿后 `amount <= 0`，整段伤害不发生；
 * 事实通道 = `Engine.damage_prevented_events`，经票 02 的 `prevented_events` 下发）。
 * 被免疫的那张武将牌上：
 *
 *   锁光   一条虹线从左上角起绕牌一圈，牌沿亮起来；
 *   流光   七色光从左上往右下斜着漫过**整张牌**，一直流；
 *   落印   「免疫」二字砸在牌心，一圈**牌形**虹环从字框推到牌沿、光屑斜着飞出；
 *   收束   亮度退下去、字淡出，牌恢复原样。
 *
 * 素材包（可播放的定稿参考实现）：`outputs/sgs-immune-fx/`（`fx-immune.js` + 页面 + 音效）。
 * 搬进牌桌时只改三件事，画法逐段保留（与 `fx-heal.js` / `fx-hp-loss.js` 同一套姿态）：
 *
 * 1. **双时间轴**：`profile: "export"` 是素材页的 1.06 / 1.18 / 1.34 秒链；`profile: "game"`
 *    读 `anim.ini` 的 `immune_fx_<档>_<字段>`（缺键退 `DEFAULT_TIMING`，钳制在 `gameTiming`）。
 *    `TIMING_FIELDS` / `TIMING_KEYS` 由 `DEFAULT_TIMING` 的键**生成**——字段名只有一处。
 * 2. **牌桌档是「按锚点重排」**：素材页的 `wordAt` / `sweep 结束` / `duration` 按锚点对到
 *    `anim.ini` 的 `word` / `sweep` / `total` 上（`gameTiming` 返回 `warp`），`draw(t)` 先把
 *    牌桌秒数映射回素材页秒数再画——段内线性，档级比例由 ini 的三个键定。
 * 3. **座位舞台**：`stage: {cx, cy, w, h}`（**只有目标**；免疫没有"从别处飞来的东西"，
 *    `source` 只做读数、不参与构图——票 02 的 UI 契约："`source` 可为 null，不要猜"）。
 *    所有几何都按 `w/h` 换算，所以 165×226 的牌桌尺度和 480×656 的素材页是同一套画法。
 *
 * **档位判据不在这里**：载荷没有伤害值（用户裁定 Q6：所有免疫同一个画面），牌桌档固定
 * `variant: 2`（`immune-fx.js:IMMUNE_FX_VARIANT`）；`variantOf()` 只服务素材页 / 探针。
 * **不冻回放**（免疫是"一眼就懂"的小演出）：本文件不登记 `registerPlaybackHold`。
 *
 * 纯 Canvas 2D，零依赖、零外部图片 / 字体 / 音频文件，不碰 DOM（只 `document.createElement`
 * 建离屏贴图）。`"use strict";` 是文件第一条语句；全局名 `window.SgsImmuneFX`，不改成 ESM。
 *
 * 探针可读 `global.__IMMUNE_SKIP__`（逗号分隔的层名）：逐层关掉只用于排障 / 性能定位，
 * 产品路径永远不写它。
 * ========================================================================== */
(function (global) {

  var TAU = Math.PI * 2;

  /* ---------------------------------------------------------------- 配色 ----
   * 七色 = **矿物颜料的七彩**，不是屏幕霓虹：朱砂 / 赭橙 / 藤黄 / 石绿 / 石青 /
   * 琉璃蓝 / 青莲。比纯光谱压暗一档，压在宣纸牌面上才像"光透过彩色琉璃"，
   * 而不是"贴了一张彩虹贴纸"。 */
  var C = {
    paper:  "#f1e9d9",
    card:   "#fffdf8",
    cardLo: "#f4ead8",
    line:   "#ddd8d0",
    ink:    "#221a13",
    dim:    "#6f6a62",
    accent: "#9c2b1b",
    gold:   "#d9b45a",
    white:  "#fffdf6"
  };

  var SERIF = '"Songti SC","STSong","SimSun","Noto Serif CJK SC","Noto Serif SC",serif';
  var SANS  = '"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
  var BRUSH = '"STXingkai","FZSTK","华文行楷","STKaiti","KaiTi","Kaiti SC","Noto Serif SC","Songti SC",serif';

  /* 七色的 RGB（0-255）。顺序就是光流方向的相位顺序。 */
  var SPECTRUM = [
    [224, 74, 47],    // 朱砂
    [240, 138, 30],   // 赭橙
    [242, 197, 61],   // 藤黄
    [63, 174, 106],   // 石绿
    [47, 147, 207],   // 石青
    [90, 98, 216],    // 琉璃蓝
    [162, 79, 208]    // 青莲
  ];

  var WHITE_RGB = [255, 253, 246];

  /* -------------------------------------------------------------- 数学 ---- */
  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function lerp(a, b, k) { return a + (b - a) * k; }
  /* 平滑阶跃（0..1 之间缓入缓出，外面钳平）。 */
  function ss(a, b, x) {
    if (b === a) return x < a ? 0 : 1;
    var k = clamp((x - a) / (b - a), 0, 1);
    return k * k * (3 - 2 * k);
  }
  function eOut(x) { x = clamp(x, 0, 1); return 1 - (1 - x) * (1 - x) * (1 - x); }
  function eIn(x) { x = clamp(x, 0, 1); return x * x * x; }
  function eInOut(x) { x = clamp(x, 0, 1); return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }

  /* 固定种子随机（mulberry32）：同一档同一颗种子 ⇒ 每一帧的光屑位置都一样。 */
  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function wrap(x, lo, hi) {
    var span = hi - lo;
    if (!(span > 0)) return lo;
    var k = (x - lo) % span;
    if (k < 0) k += span;
    return lo + k;
  }

  /* ------------------------------------------------------------ 七色查表 ---- */
  /* k ∈ [0,1) 的循环谱：七段线性插值。返回 [r,g,b]（0-255 取整）。 */
  function colorAt(k) {
    k = k - Math.floor(k);
    var n = SPECTRUM.length;
    var f = k * n;
    var i0 = Math.floor(f) % n;
    var i1 = (i0 + 1) % n;
    var t = f - Math.floor(f);
    var a = SPECTRUM[i0], b = SPECTRUM[i1];
    return [
      Math.round(lerp(a[0], b[0], t)),
      Math.round(lerp(a[1], b[1], t)),
      Math.round(lerp(a[2], b[2], t))
    ];
  }

  function rgba(col, a) {
    return "rgba(" + col[0] + "," + col[1] + "," + col[2] + "," + a + ")";
  }
  function rgbaOf(rgb, a) { return rgba(rgb, a); }

  /* 字身用色：把矿物色往白里提一点——浅色纸面上，压暗的矿物色当字会显脏，
   * 提亮之后才是"琉璃字"，墨边负责把笔画钉住。 */
  function liftColor(k, lift) {
    var col = colorAt(k);
    var t = clamp(lift === undefined ? 0.10 : lift, 0, 1);
    return [
      Math.round(lerp(col[0], 255, t)),
      Math.round(lerp(col[1], 255, t)),
      Math.round(lerp(col[2], 255, t))
    ];
  }

  function roundRect(c, x, y, w, h, r) {
    r = Math.max(0, Math.min(r, Math.min(w, h) / 2));
    c.beginPath();
    c.moveTo(x + r, y);
    c.lineTo(x + w - r, y);
    c.arcTo(x + w, y, x + w, y + r, r);
    c.lineTo(x + w, y + h - r);
    c.arcTo(x + w, y + h, x + w - r, y + h, r);
    c.lineTo(x + r, y + h);
    c.arcTo(x, y + h, x, y + h - r, r);
    c.lineTo(x, y + r);
    c.arcTo(x, y, x + r, y, r);
    c.closePath();
  }

  /* ------------------------------------------------------------ 参考舞台 ---- */
  var REF_W = 1920, REF_H = 1080;
  var CARD_REF = { w: 480, h: 656 };

  /* 光流的斜向：左上 → 右下，约 32°。整支片子只有这一个角度。 */
  var ANG = 0.56;

  /* ---------------------------------------------------------------- 档位 ----
   * 三档只改"密度 / 强度"，不改演法：免疫 1 点也看得见七色流光与「免疫」二字。
   * 时刻全部是**素材页秒数**（绝对秒）；牌桌档由 `gameTiming` 按锚点压。
   */
  var TIERS = {
    1: {
      id: 1, name: "一线", tag: "一道虹光 · 一圈虹环",
      duration: 1.06, rime: 0.16, wordAt: 0.170, wordIn: 0.100,
      sweepAt: 0.220, sweepDur: 0.500, fadeAt: 0.880,
      bands: 5, bandAlpha: 0.460, bandSpeed: 0.15,
      filaments: 5, glints: 9, rays: 9, rings: 1,
      wash: 0.270, wordScale: 1.00, sweepAlpha: 0.30, sweeps: 1
    },
    2: {
      id: 2, name: "交辉", tag: "两道流光交错 · 双环",
      duration: 1.18, rime: 0.17, wordAt: 0.180, wordIn: 0.100,
      sweepAt: 0.200, sweepDur: 0.540, fadeAt: 0.990,
      bands: 7, bandAlpha: 0.480, bandSpeed: 0.16,
      filaments: 7, glints: 14, rays: 13, rings: 2,
      wash: 0.285, wordScale: 1.04, sweepAlpha: 0.34, sweeps: 2
    },
    3: {
      id: 3, name: "虹彩", tag: "满牌虹彩 · 三环光屑",
      duration: 1.34, rime: 0.18, wordAt: 0.190, wordIn: 0.100,
      sweepAt: 0.180, sweepDur: 0.580, fadeAt: 1.120,
      bands: 9, bandAlpha: 0.500, bandSpeed: 0.17,
      filaments: 9, glints: 22, rays: 18, rings: 3,
      wash: 0.300, wordScale: 1.08, sweepAlpha: 0.38, sweeps: 3
    }
  };

  /* ---------------------------------------------------------------- 判据 ----
   * `amount` → 档位：1 → 1、2 → 2、3 及以上 → 3（0 / 空值按 1）。**只有这一处**。 */
  function variantOf(amount) {
    var n = Math.round(Number(amount));
    if (!isFinite(n) || n < 1) n = 1;
    return n >= 3 ? 3 : n;
  }

  /* ------------------------------------------------------------ 时间轴 ----
   * `anim.ini` 的键块：`immune_fx_<档>_<字段>`。字段名名单由下面这张表反推
   * （与雷 / 火 / 回复 / 失去体力同款：字段名只有一处真源）。
   *
   * `total` = 整段窗口（到点摘层）；`word` = **「免疫」落印**的时刻；`sweep` = 斜向扫光
   * **结束**的时刻。免疫是"一眼就懂"的小演出，1 / 2 / 3 档都**不冻回放**。 */
  var TIMING_PREFIX = "immune_fx_";
  var DEFAULT_TIMING = {
    immune_fx_1_total: 1000, immune_fx_1_word: 160, immune_fx_1_sweep: 700,
    immune_fx_2_total: 1120, immune_fx_2_word: 165, immune_fx_2_sweep: 760,
    immune_fx_3_total: 1260, immune_fx_3_word: 170, immune_fx_3_sweep: 820
  };
  var MAX_TOTAL_MS = 2200;

  function timingFieldOf(key) {
    var rest = key.slice(TIMING_PREFIX.length);
    return rest.slice(rest.indexOf("_") + 1);
  }

  var TIMING_FIELDS = (function () {
    var fields = [];
    for (var key in DEFAULT_TIMING) {
      if (!Object.prototype.hasOwnProperty.call(DEFAULT_TIMING, key)) continue;
      var field = timingFieldOf(key);
      if (fields.indexOf(field) < 0) fields.push(field);
    }
    return Object.freeze(fields);
  })();
  var TIMING_KEYS = Object.freeze(Object.keys(DEFAULT_TIMING));

  function millis(raw, key, fallback) {
    if (raw && Object.prototype.hasOwnProperty.call(raw, key)) {
      var value = Number(raw[key]);
      if (isFinite(value) && value >= 0) return value;
    }
    return fallback;
  }

  /* 素材页秒 ↔ 牌桌秒：段内线性，段外按最后一段斜率延拓（与 `fx-heal.js` 同实现）。 */
  function warpAt(pairs, t) {
    if (!pairs || pairs.length < 2) return t;
    if (t <= pairs[0].g) return pairs[0].e + (t - pairs[0].g);
    for (var i = 1; i < pairs.length; i++) {
      var p0 = pairs[i - 1], p1 = pairs[i];
      if (t <= p1.g) {
        var k = (t - p0.g) / Math.max(1e-9, p1.g - p0.g);
        return p0.e + (p1.e - p0.e) * clamp(k, 0, 1);
      }
    }
    var last = pairs[pairs.length - 1], prev = pairs[pairs.length - 2];
    var rate = (last.e - prev.e) / Math.max(1e-9, last.g - prev.g);
    return last.e + (t - last.g) * rate;
  }

  function warpGameOf(pairs, e) {
    if (!pairs || pairs.length < 2) return e;
    if (e <= pairs[0].e) return pairs[0].g + (e - pairs[0].e);
    for (var i = 1; i < pairs.length; i++) {
      var p0 = pairs[i - 1], p1 = pairs[i];
      if (e <= p1.e) {
        var k = (e - p0.e) / Math.max(1e-9, p1.e - p0.e);
        return p0.g + (p1.g - p0.g) * clamp(k, 0, 1);
      }
    }
    var last = pairs[pairs.length - 1], prev = pairs[pairs.length - 2];
    var rate = (last.g - prev.g) / Math.max(1e-9, last.e - prev.e);
    return last.g + (e - last.e) * rate;
  }

  function warpPairs(raw) {
    var out = [{ e: 0, g: 0 }];
    for (var i = 1; i < raw.length; i++) {
      var p = raw[i], prev = out[out.length - 1];
      if (!(p.e > prev.e)) continue;
      out.push({ e: p.e, g: Math.max(p.g, prev.g + 1e-4) });
    }
    return out;
  }

  /* 画面 / 音效共读的一份 cue 表（只放数字；`sfx-ui.js` 的声道只收数字）。 */
  function timelineFor(warp, base) {
    function game(exportSeconds) {
      return warp ? warpGameOf(warp, exportSeconds) : exportSeconds;
    }
    var sweepEnd = base.sweepAt + base.sweepDur;
    return {
      DURATION: game(base.duration),
      RIME: game(base.rime),
      WORD: game(base.wordAt),
      SWEEP_AT: game(base.sweepAt),
      SWEEP: game(sweepEnd),
      FADE: game(base.fadeAt),
      TIER: base.id
    };
  }

  function zeroTimeline(base) {
    return { DURATION: 0, RIME: 0, WORD: 0, SWEEP_AT: 0, SWEEP: 0, FADE: 0, TIER: base.id };
  }

  /* 牌桌档：`total` / `word` / `sweep` 三个锚点把素材页的节拍压进 anim.ini 的窗口。
   * 钳制：`total ≤ MAX_TOTAL_MS`；`word ≤ sweep ≤ total`（用户把 sweep 调到 word 之前时
   * 抬到 word，意图是"落印就扫完"，不是"回到出厂值"）。 */
  function gameTiming(variantId, raw) {
    var id = clamp(Math.round(variantId || 1), 1, 3);
    var base = TIERS[id];
    function key(field) { return TIMING_PREFIX + id + "_" + field; }
    var total = Math.min(millis(raw, key("total"), DEFAULT_TIMING[key("total")]), MAX_TOTAL_MS);
    var word = clamp(millis(raw, key("word"), DEFAULT_TIMING[key("word")]), 0, total);
    var sweep = clamp(millis(raw, key("sweep"), DEFAULT_TIMING[key("sweep")]), word, total);
    var ms = { total: total, word: word, sweep: sweep };
    if (total <= 0) {
      return {
        id: id, profile: "game", timeline: zeroTimeline(base), warp: null, ms: ms,
        variant: base, totalSeconds: 0
      };
    }
    var pairs = warpPairs([
      { e: 0, g: 0 },
      { e: base.wordAt, g: word / 1000 },
      { e: base.sweepAt + base.sweepDur, g: sweep / 1000 },
      { e: base.duration, g: total / 1000 }
    ]);
    return {
      id: id,
      profile: "game",
      timeline: timelineFor(pairs, base),
      warp: pairs,
      ms: ms,
      variant: base,
      totalSeconds: total / 1000
    };
  }

  function exportClock(variantId) {
    var id = clamp(Math.round(variantId || 1), 1, 3);
    var base = TIERS[id];
    return {
      id: id,
      profile: "export",
      timeline: timelineFor(null, base),
      warp: null,
      ms: null,
      variant: base,
      totalSeconds: base.duration
    };
  }

  function clockFor(opts) {
    var id = clamp(Math.round(opts.variant || variantOf(opts.amount)), 1, 3);
    if (opts.profile === "game") return gameTiming(id, opts.timing);
    return exportClock(id);
  }

  /* -------------------------------------------------------------- 贴图 ---- */
  /* 跨实例复用的只读贴图（每次免疫都重画一张 1920×1080 的纸底是主线卡顿）。 */
  var TEXTURE = {};
  var TEXTURE_ORDER = [];

  function offscreen(w, h) {
    var cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(w));
    cv.height = Math.max(1, Math.round(h));
    return cv;
  }

  function texture(key, paint) {
    if (Object.prototype.hasOwnProperty.call(TEXTURE, key)) return TEXTURE[key];
    var img = paint();
    TEXTURE[key] = img;
    TEXTURE_ORDER.push(key);
    /* 只留最近 4 张：素材页会按 dpr 切换，别把大图攒在内存里。 */
    while (TEXTURE_ORDER.length > 4) {
      var old = TEXTURE_ORDER.shift();
      if (old !== key) delete TEXTURE[old];
    }
    return img;
  }

  /* 舞台纸：生宣 + 纸纤维 + 两团淡墨晕 + 四角压暗。整幅 1920×1080 只烘一次。 */
  function paintPaper(w, h, dpr) {
    var cv = offscreen(w * dpr, h * dpr);
    var c = cv.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    var r = rng(9137);

    var base = c.createLinearGradient(0, 0, w * 0.35, h);
    base.addColorStop(0, "#f4eddf");
    base.addColorStop(0.5, C.paper);
    base.addColorStop(1, "#ece2cf");
    c.fillStyle = base;
    c.fillRect(0, 0, w, h);

    /* 纸纤维：长短不一的浅褐细线。 */
    for (var i = 0; i < 1600; i++) {
      var x = r() * w, y = r() * h;
      var len = 3 + r() * 16;
      var a = (r() - 0.5) * 0.5;
      c.strokeStyle = r() < 0.5
        ? "rgba(120,101,74," + (0.020 + r() * 0.035) + ")"
        : "rgba(255,255,255," + (0.05 + r() * 0.06) + ")";
      c.lineWidth = 0.7;
      c.beginPath();
      c.moveTo(x, y);
      c.lineTo(x + Math.cos(a) * len, y + Math.sin(a) * len);
      c.stroke();
    }

    /* 两团淡墨晕（左上 / 右下），把卡面衬出来。 */
    var washes = [
      { x: w * 0.20, y: h * 0.24, rad: w * 0.30, a: 0.055, col: [58, 50, 40] },
      { x: w * 0.84, y: h * 0.82, rad: w * 0.34, a: 0.045, col: [86, 62, 44] }
    ];
    for (var k = 0; k < washes.length; k++) {
      var g = c.createRadialGradient(washes[k].x, washes[k].y, 0, washes[k].x, washes[k].y, washes[k].rad);
      g.addColorStop(0, rgba(washes[k].col, washes[k].a));
      g.addColorStop(0.65, rgba(washes[k].col, washes[k].a * 0.35));
      g.addColorStop(1, rgba(washes[k].col, 0));
      c.fillStyle = g;
      c.fillRect(0, 0, w, h);
    }

    /* 四角压暗：更像一张摊开的纸，而不是一块屏幕。 */
    var vg = c.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.35, w / 2, h / 2, Math.max(w, h) * 0.72);
    vg.addColorStop(0, "rgba(60,48,34,0)");
    vg.addColorStop(1, "rgba(60,48,34,0.16)");
    c.fillStyle = vg;
    c.fillRect(0, 0, w, h);

    return cv;
  }

  /* 样例武将牌（只给素材页 / 截图用）：照 SGS 牌桌的武将块画 —— 上下两条不透明边框带、
   * 势力印 + 将名 + 身份徽、淡墨竖排将名、手牌 / 标记药丸、体力段。 */
  var SAMPLE_HERO = {
    name: "关羽", kingdom: "蜀", kingdomColor: "#9c2b1b",
    identity: "忠", identityColor: "#2f5d8a", hp: 4, hpMax: 4
  };

  function paintHeroCard(hero, dpr) {
    var w = CARD_REF.w, h = CARD_REF.h, pad = 28;
    var cv = offscreen((w + pad * 2) * dpr, (h + pad * 2) * dpr);
    var c = cv.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.translate(pad, pad);
    var r = rng(3301);

    /* 投影烘进图里：牌桌覆盖层不搬牌，阴影只属于素材页。 */
    c.save();
    c.shadowColor = "rgba(43,36,28,0.24)";
    c.shadowBlur = 30;
    c.shadowOffsetY = 14;
    roundRect(c, 0, 0, w, h, 14);
    c.fillStyle = C.card;
    c.fill();
    c.restore();

    var g = c.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, C.card);
    g.addColorStop(1, C.cardLo);
    roundRect(c, 0.5, 0.5, w - 1, h - 1, 14);
    c.fillStyle = g;
    c.fill();

    /* 纸纹。 */
    c.save();
    roundRect(c, 0.5, 0.5, w - 1, h - 1, 14);
    c.clip();
    for (var i = 0; i < 900; i++) {
      c.fillStyle = r() < 0.5 ? "rgba(28,26,23,0.012)" : "rgba(255,255,255,0.05)";
      c.fillRect(r() * w, r() * h, 1.4, 1.4);
    }
    /* 立绘位：一团极淡的墨，示意"牌面的画"。 */
    var art = c.createRadialGradient(w * 0.5, h * 0.42, 10, w * 0.5, h * 0.42, w * 0.52);
    art.addColorStop(0, "rgba(70,58,44,0.055)");
    art.addColorStop(0.62, "rgba(70,58,44,0.022)");
    art.addColorStop(1, "rgba(70,58,44,0)");
    c.fillStyle = art;
    c.fillRect(0, 0, w, h);
    c.restore();

    /* 外框 + 内框。 */
    roundRect(c, 0.5, 0.5, w - 1, h - 1, 14);
    c.strokeStyle = C.line;
    c.lineWidth = 1;
    c.stroke();
    roundRect(c, 10.5, 10.5, w - 21, h - 21, 9);
    c.strokeStyle = "rgba(201,180,148,0.75)";
    c.stroke();

    /* 上边框带（22 dsu 高、不透明纸色 + 一像素描线）。 */
    var topH = Math.round(h * 0.115);
    var top = c.createLinearGradient(0, 0, 0, topH);
    top.addColorStop(0, "#fffdf7");
    top.addColorStop(1, "#f6eddc");
    c.fillStyle = top;
    c.fillRect(1, 1, w - 2, topH);
    c.strokeStyle = "#cbb99a";
    c.lineWidth = 1;
    c.beginPath();
    c.moveTo(1, topH + 0.5);
    c.lineTo(w - 1, topH + 0.5);
    c.stroke();

    /* 势力印。 */
    var kd = Math.round(topH * 0.82);
    var kx = 14, ky = Math.round((topH - kd) / 2);
    roundRect(c, kx, ky, kd, kd, 5);
    c.fillStyle = hero.kingdomColor;
    c.fill();
    c.fillStyle = "#fdf8ef";
    c.font = "700 " + Math.round(kd * 0.62) + "px " + SERIF;
    c.textAlign = "center";
    c.textBaseline = "middle";
    c.fillText(hero.kingdom, kx + kd / 2, ky + kd / 2 + 1);

    /* 将名。 */
    c.textAlign = "left";
    c.fillStyle = C.ink;
    c.font = "700 " + Math.round(topH * 0.55) + "px " + SERIF;
    c.fillText(hero.name, kx + kd + 10, topH / 2 + 1);

    /* 身份徽。 */
    var idW = Math.round(topH * 0.9);
    var idX = w - 14 - idW;
    roundRect(c, idX, ky + 1, idW, kd, 5);
    c.fillStyle = hero.identityColor;
    c.fill();
    c.fillStyle = "#fff";
    c.font = "700 " + Math.round(kd * 0.5) + "px " + SERIF;
    c.textAlign = "center";
    c.fillText(hero.identity, idX + idW / 2, ky + kd / 2 + 2);

    /* 淡墨竖排将名（无立绘时的牌面字）。 */
    c.save();
    c.globalAlpha = 0.06;
    c.fillStyle = C.ink;
    c.textAlign = "center";
    c.textBaseline = "middle";
    c.font = "700 " + Math.round(w * 0.30) + "px " + SERIF;
    var chars = hero.name.split("");
    for (var ch = 0; ch < chars.length; ch++) {
      c.fillText(chars[ch], w * 0.5, h * 0.40 + (ch - (chars.length - 1) / 2) * w * 0.32);
    }
    c.restore();

    /* 下半部的药丸：手牌 / 标记（照 `.hb-chips` 的浅色药丸列）。 */
    var pillH = Math.round(h * 0.042);
    var pillY = h - Math.round(h * 0.115) - 2 * pillH - 26;
    var pills = ["手牌 3", "标记 2"];
    var px = 18;
    for (var p = 0; p < pills.length; p++) {
      var text = pills[p];
      c.font = "500 " + Math.round(pillH * 0.62) + "px " + SANS;
      var tw = c.measureText(text).width;
      var pw = tw + pillH * 0.7;
      roundRect(c, px, pillY + p * (pillH + 6), pw, pillH, pillH / 2);
      c.fillStyle = "rgba(255,253,248,0.88)";
      c.fill();
      c.strokeStyle = "rgba(203,185,154,0.95)";
      c.lineWidth = 1;
      c.stroke();
      c.fillStyle = "#4a4136";
      c.textAlign = "left";
      c.textBaseline = "middle";
      c.fillText(text, px + pillH * 0.35, pillY + p * (pillH + 6) + pillH / 2 + 0.5);
    }

    /* 下边框带 + 体力段。 */
    var botH = Math.round(h * 0.115);
    var botY = h - botH;
    var bot = c.createLinearGradient(0, botY, 0, h);
    bot.addColorStop(0, "#fffdf7");
    bot.addColorStop(1, "#f6eddc");
    c.fillStyle = bot;
    c.fillRect(1, botY + 0.5, w - 2, botH - 1);
    c.strokeStyle = "#cbb99a";
    c.beginPath();
    c.moveTo(1, botY + 0.5);
    c.lineTo(w - 1, botY + 0.5);
    c.stroke();

    var segW = Math.round(w * 0.045);
    var segH = Math.round(h * 0.020);
    var segGap = Math.round(segW * 0.22);
    var sx = 18;
    var sy = Math.round(botY + (botH - segH) / 2);
    for (var s = 0; s < hero.hpMax; s++) {
      roundRect(c, sx + s * (segW + segGap), sy, segW, segH, 2);
      c.fillStyle = s < hero.hp ? "#1d6b3a" : "#e3d9c8";
      c.fill();
    }
    c.fillStyle = C.dim;
    c.font = "500 " + Math.round(botH * 0.36) + "px " + SANS;
    c.textAlign = "left";
    c.textBaseline = "middle";
    c.fillText(hero.hp + " / " + hero.hpMax, sx + hero.hpMax * (segW + segGap) + 10, sy + segH / 2);

    c.textAlign = "right";
    c.font = "400 " + Math.round(botH * 0.30) + "px " + SANS;
    c.fillStyle = "rgba(111,106,98,0.55)";
    c.fillText("SGS · 武将牌", w - 18, sy + segH / 2);

    return cv;
  }

  /* 光带贴图：512×96，纵向羽化 + 两端收尖。
   *
   * **颜色烘进贴图**（6 份色相旋转 + 1 份纯白），每帧只 `drawImage`——不要每帧
   * `source-in` 染色：那是 canvas 的读回 / 合成，在软件光栅下一条带要 2ms 量级，
   * 九条带就把一帧吃完了（`tools/perf.html` 实测）。色相在贴图上按长度铺两轮，
   * 光带本身斜着滑过牌面，所以"七彩在流"这件事不靠逐帧换色。 */
  var BAND_W = 512, BAND_H = 96;

  function bakeBandArt(phase, white) {
    var cv = offscreen(BAND_W, BAND_H);
    var c = cv.getContext("2d");
    var img = c.createImageData(BAND_W, BAND_H);
    var data = img.data;
    for (var y = 0; y < BAND_H; y++) {
      var fy = Math.sin((y + 0.5) / BAND_H * Math.PI);
      var ay = Math.pow(fy, 1.35);
      for (var x = 0; x < BAND_W; x++) {
        var fx = 1;
        var fx0 = (x + 0.5) / BAND_W;
        if (fx0 < 0.14) fx = Math.pow(fx0 / 0.14, 0.8);
        else if (fx0 > 0.86) fx = Math.pow((1 - fx0) / 0.14, 0.8);
        var a = Math.round(255 * ay * fx);
        var i = (y * BAND_W + x) * 4;
        data[i] = 255;
        data[i + 1] = 253;
        data[i + 2] = 246;
        data[i + 3] = a;
      }
    }
    c.putImageData(img, 0, 0);
    if (!white) {
      c.globalCompositeOperation = "source-in";
      var gr = c.createLinearGradient(0, 0, BAND_W, 0);
      for (var k = 0; k <= 24; k++) {
        gr.addColorStop(k / 24, rgba(colorAt(k / 24 * 1.6 + phase), 1));
      }
      c.fillStyle = gr;
      c.fillRect(0, 0, BAND_W, BAND_H);
      c.globalCompositeOperation = "source-over";
    }
    return cv;
  }

  function bakeBandSet() {
    var set = { white: bakeBandArt(0, true), colored: [] };
    for (var i = 0; i < 6; i++) set.colored.push(bakeBandArt(i / 6, false));
    return set;
  }

  /* 光屑贴图：一颗四芒星 + 柔光晕。 */
  function bakeStar() {
    var S = 96;
    var cv = offscreen(S, S);
    var c = cv.getContext("2d");
    var cx = S / 2, cy = S / 2;
    var halo = c.createRadialGradient(cx, cy, 0, cx, cy, S * 0.48);
    halo.addColorStop(0, "rgba(255,255,255,0.95)");
    halo.addColorStop(0.22, "rgba(255,253,246,0.42)");
    halo.addColorStop(1, "rgba(255,253,246,0)");
    c.fillStyle = halo;
    c.beginPath();
    c.arc(cx, cy, S * 0.48, 0, TAU);
    c.fill();
    c.save();
    c.translate(cx, cy);
    c.globalCompositeOperation = "lighter";
    for (var k = 0; k < 2; k++) {
      var len = k === 0 ? S * 0.47 : S * 0.30;
      var wd = k === 0 ? S * 0.035 : S * 0.022;
      c.save();
      c.rotate(k === 0 ? 0 : Math.PI / 2);
      var g = c.createLinearGradient(-len, 0, len, 0);
      g.addColorStop(0, "rgba(255,255,255,0)");
      g.addColorStop(0.5, "rgba(255,255,255,0.95)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      c.fillStyle = g;
      c.beginPath();
      c.moveTo(-len, 0);
      c.lineTo(0, -wd);
      c.lineTo(len, 0);
      c.lineTo(0, wd);
      c.closePath();
      c.fill();
      c.restore();
    }
    c.restore();
    return cv;
  }

  /* ---------------------------------------------------------- 座位几何 ---- */
  function viewSize(view) {
    var w = Number(view && view.width);
    var h = Number(view && view.height);
    return {
      w: isFinite(w) && w > 0 ? w : REF_W,
      h: isFinite(h) && h > 0 ? h : REF_H
    };
  }

  /* 一张武将牌在画布上的矩形。`stage` = {cx, cy, w, h}（刀光 / 体力两套层同一个口径）；
   * 量不到（素材页 / 探针）⇒ 参考舞台正中一张 480×656 的样例牌。 */
  function stageFor(stage, instW, instH) {
    var w = Number(stage && stage.w);
    var h = Number(stage && stage.h);
    var cx = Number(stage && stage.cx);
    var cy = Number(stage && stage.cy);
    var ok = isFinite(w) && w > 1 && isFinite(h) && h > 1;
    if (!ok) { w = CARD_REF.w; h = CARD_REF.h; }
    if (!isFinite(cx)) cx = instW / 2;
    if (!isFinite(cy)) cy = instH / 2;
    var x = cx - w / 2, y = cy - h / 2;
    var u = Math.min(w, h);
    var cos = Math.abs(Math.cos(ANG)), sin = Math.abs(Math.sin(ANG));
    return {
      cx: cx, cy: cy, w: w, h: h, x: x, y: y,
      r: Math.max(2, u * 0.075),
      u: u,
      /* 旋转到光流方向之后，牌在 x' / y' 两个方向上的半长（光带 / 扫光按它铺）。 */
      hx: (cos * w + sin * h) / 2,
      hy: (sin * w + cos * h) / 2,
      diag: Math.hypot(w, h)
    };
  }

  /* ================================================================
   * 每个实例一份：几何 + 档位 + 贴图 + 画法
   * ============================================================== */
  function create(canvas, opts) {
    opts = opts || {};
    var clock = clockFor(opts);
    var id = clock.id;
    var base = TIERS[id];
    var bare = opts.bare === true;
    var size = viewSize(opts.view);
    var instW = (bare || opts.view) ? size.w : REF_W;
    var instH = (bare || opts.view) ? size.h : REF_H;
    var dpr = Number(opts.dpr) > 0 ? Number(opts.dpr) : 1;
    var totalSeconds = clock.totalSeconds;

    var g = stageFor(opts.stage, instW, instH);
    var cr = g;

    /* 字：两字横排；牌越小字越小，但下限 11px（再小就只是色块）。 */
    var fs = Math.min(cr.w * 0.370, cr.h * 0.300) * base.wordScale;
    fs = Math.max(11, fs);
    var wordX = cr.cx;
    var wordY = cr.y + cr.h * 0.445;
    var track = fs * 1.055;
    var wordW = track + fs * 1.04;
    var wordH = fs * 1.22;

    /* 光带：条数 / 宽度 / 起始偏移全部按档位与牌子大小定；位置只由种子决定。 */
    var r = rng(6100 + id * 787);
    var bands = [];
    var period = (cr.hy * 2) / base.bands;
    for (var bi = 0; bi < base.bands; bi++) {
      bands.push({
        off: -cr.hy + (bi + 0.5) * period + (r() - 0.5) * period * 0.25,
        speed: base.bandSpeed * (0.72 + r() * 0.56) * (r() < 0.5 ? -1 : 1),
        width: period * (0.62 + r() * 0.42),
        phase: r(),
        alpha: base.bandAlpha * (0.72 + r() * 0.56),
        hue: r(),
        art: bi % 6
      });
    }

    var filaments = [];
    for (var fi = 0; fi < base.filaments; fi++) {
      filaments.push({
        y: -cr.hy + r() * cr.hy * 2,
        len: cr.diag * (0.30 + r() * 0.35),
        spd: 0.20 + r() * 0.16,
        dir: r() < 0.35 ? -1 : 1,
        w: Math.max(1.0, cr.u * (0.0045 + r() * 0.005)),
        hue: r(),
        alpha: 0.45 + r() * 0.35,
        x0: -cr.hx + r() * cr.hx * 2
      });
    }

    var glints = [];
    for (var gi = 0; gi < base.glints; gi++) {
      glints.push({
        u: 0.06 + r() * 0.88,
        v: 0.08 + r() * 0.84,
        size: cr.u * (0.035 + r() * 0.045),
        spd: 0.25 + r() * 0.55,
        freq: 7 + r() * 9,
        ph: r() * TAU,
        alpha: 0.35 + r() * 0.45
      });
    }

    var rays = [];
    for (var ri = 0; ri < base.rays; ri++) {
      rays.push({
        a: ANG + (ri / base.rays) * TAU + (r() - 0.5) * 0.22,
        len: cr.u * (0.16 + r() * 0.30),
        w: Math.max(0.9, cr.u * (0.004 + r() * 0.006)),
        hue: r(),
        delay: r() * 0.03
      });
    }

    /* 贴图：纸底 / 样例牌只在导出档；光带 / 星屑永远要。 */
    var paper = bare ? null : texture("paper:" + instW + "x" + instH + "@" + dpr, function () {
      return paintPaper(instW, instH, dpr);
    });
    var heroImg = bare ? null : texture("hero@" + dpr, function () {
      return paintHeroCard(SAMPLE_HERO, dpr);
    });

    var bandArt = texture("bandSet", bakeBandSet);
    var starArt = texture("star", bakeStar);

    canvas.width = Math.round(instW * dpr);
    canvas.height = Math.round(instH * dpr);
    var c = canvas.getContext("2d");

    /* ---------------------------------------------------------- 画法 ---- */

    /* 一条光带：旋转到光流方向之后，横向铺满整牌、纵向按 `y` 放。
     * `sprite` 是烘好的贴图（colored[0..5] / white），这里只做一次 drawImage。 */
    function blitBand(sprite, y, width, alpha, comp) {
      if (!(alpha > 0.002)) return;
      c.globalAlpha = clamp(alpha, 0, 1);
      c.globalCompositeOperation = comp || "source-over";
      c.drawImage(
        sprite,
        -cr.hx * 1.70, y - width / 2,
        cr.hx * 3.40, width
      );
      c.globalAlpha = 1;
      c.globalCompositeOperation = "source-over";
    }

    /* 牌外的光晕（画在牌之前，压不到牌面上的字）。 */
    function drawAura(te, env) {
      var phase = te * 0.30;
      var R = cr.u * 0.98;
      var pulse = 1;
      var age = te - base.wordAt;
      if (age >= 0 && age < 0.34) pulse += 0.55 * (1 - age / 0.34);
      var gr = c.createRadialGradient(cr.cx, cr.cy, cr.u * 0.12, cr.cx, cr.cy, R * pulse);
      gr.addColorStop(0, rgba(colorAt(phase), 0.13 * env));
      gr.addColorStop(0.42, rgba(colorAt(phase + 0.33), 0.09 * env));
      gr.addColorStop(0.74, rgba(colorAt(phase + 0.66), 0.05 * env));
      gr.addColorStop(1, rgba(WHITE_RGB, 0));
      c.save();
      c.globalCompositeOperation = "lighter";
      c.fillStyle = gr;
      c.beginPath();
      c.arc(cr.cx, cr.cy, R * pulse, 0, TAU);
      c.fill();
      c.restore();
    }

    /* 牌沿：锁光（绕圈的那一截）+ 满框的虹线 + 两圈柔光。 */
    function drawRim(te, env) {
      var inset = Math.max(0.7, cr.u * 0.006);
      var x = cr.x + inset, y = cr.y + inset;
      var w = cr.w - inset * 2, h = cr.h - inset * 2;
      var rad = Math.max(2, cr.r - inset);
      var trace = ss(0, base.rime, te);
      var land = ss(base.rime * 0.35, base.rime, te);
      var phase = te * 0.35;
      var lineW = Math.max(1.2, cr.u * 0.009);

      c.save();
      roundRect(c, x, y, w, h, rad);
      var gr = c.createLinearGradient(x, y, x + w, y + h);
      for (var i = 0; i <= 14; i++) {
        var k = i / 14;
        gr.addColorStop(k, rgba(colorAt(k * 1.25 + phase), 1));
      }
      c.lineJoin = "round";
      c.strokeStyle = gr;
      c.lineCap = "round";

      /* 柔光：宽一笔、低透明度；只在锁光走完之后整圈亮。 */
      if (land > 0.001) {
        c.save();
        c.globalAlpha = 0.30 * land * env;
        c.globalCompositeOperation = "lighter";
        c.lineWidth = lineW * 5.5;
        c.stroke();
        c.restore();
        c.save();
        c.globalAlpha = 0.85 * land * env;
        c.lineWidth = lineW;
        c.stroke();
        c.restore();
        c.save();
        c.globalAlpha = 0.65 * land * env;
        c.globalCompositeOperation = "lighter";
        c.lineWidth = Math.max(0.7, lineW * 0.38);
        c.strokeStyle = "rgba(255,253,246,0.95)";
        c.stroke();
        c.restore();
      }

      /* 锁光：一段 34% 边长的虹光沿牌沿跑一圈（跑完之前不画整圈）。
       * 用点采样画，不用 setLineDash：dash 的起点随路径起点漂，光头对不准。 */
      if (trace < 0.999) {
        c.save();
        c.globalCompositeOperation = "lighter";
        c.lineCap = "round";
        var head = trace;
        var tail = Math.max(0, trace - 0.34);
        var seg = 30;
        for (var q = 0; q < seg; q++) {
          var s0 = lerp(tail, head, q / seg);
          var s1 = lerp(tail, head, (q + 1) / seg);
          var w0 = (q + 1) / seg;
          var pa = pointOnRounded(x, y, w, h, rad, s0);
          var pb = pointOnRounded(x, y, w, h, rad, s1);
          c.globalAlpha = Math.pow(w0, 0.95) * env;
          c.strokeStyle = rgba(colorAt(0.06 + s0 * 1.4 + phase), 0.95);
          c.lineWidth = lineW * (0.8 + 2.0 * w0);
          c.beginPath();
          c.moveTo(pa.x, pa.y);
          c.lineTo(pb.x, pb.y);
          c.stroke();
        }
        var pt = pointOnRounded(x, y, w, h, rad, head);
        var hg = c.createRadialGradient(pt.x, pt.y, 0, pt.x, pt.y, lineW * 7);
        hg.addColorStop(0, "rgba(255,255,255,0.85)");
        hg.addColorStop(0.35, rgba(colorAt(phase + 0.2), 0.6 * env));
        hg.addColorStop(1, "rgba(255,255,255,0)");
        c.globalAlpha = 1;
        c.fillStyle = hg;
        c.beginPath();
        c.arc(pt.x, pt.y, lineW * 7, 0, TAU);
        c.fill();
        c.restore();
      }
      c.restore();
    }

    /* 圆角矩形周长上的一点（s ∈ [0,1)）：锁光的光头用它定位。 */
    function pointOnRounded(x, y, w, h, rad, s) {
      s = wrap(s, 0, 1);
      var straightX = Math.max(0, w - 2 * rad);
      var straightY = Math.max(0, h - 2 * rad);
      var arc = Math.PI * rad / 2;
      var perim = 2 * straightX + 2 * straightY + 4 * arc;
      var d = s * perim;
      if (d < straightX) return { x: x + rad + d, y: y };
      d -= straightX;
      if (d < arc) {
        var a = -Math.PI / 2 + (d / arc) * (Math.PI / 2);
        return { x: x + w - rad + Math.cos(a) * rad, y: y + rad + Math.sin(a) * rad };
      }
      d -= arc;
      if (d < straightY) return { x: x + w, y: y + rad + d };
      d -= straightY;
      if (d < arc) {
        var b = (d / arc) * (Math.PI / 2);
        return { x: x + w - rad + Math.cos(b) * rad, y: y + h - rad + Math.sin(b) * rad };
      }
      d -= arc;
      if (d < straightX) return { x: x + w - rad - d, y: y + h };
      d -= straightX;
      if (d < arc) {
        var e = Math.PI / 2 + (d / arc) * (Math.PI / 2);
        return { x: x + rad + Math.cos(e) * rad, y: y + h - rad + Math.sin(e) * rad };
      }
      d -= arc;
      if (d < straightY) return { x: x, y: y + h - rad - d };
      d -= straightY;
      var f = Math.PI + (d / arc) * (Math.PI / 2);
      return { x: x + rad + Math.cos(f) * rad, y: y + rad + Math.sin(f) * rad };
    }

    /* 覆盖整张牌的底光：一层斜向的七色渐变，亮度与色相都随时间走。 */
    function drawWash(te, env) {
      c.save();
      c.translate(cr.cx, cr.cy);
      c.rotate(ANG);
      var phase = te * 0.34;
      var gr = c.createLinearGradient(-cr.hx, 0, cr.hx, 0);
      var stops = 22;
      for (var i = 0; i <= stops; i++) {
        var k = i / stops;
        var col = colorAt(k * 1.9 + phase);
        var a = base.wash * (0.74 + 0.26 * Math.sin((k * 2.4 + phase * 0.9) * TAU));
        gr.addColorStop(k, rgba(col, clamp(a, 0.05, 0.46) * env));
      }
      c.fillStyle = gr;
      c.fillRect(-cr.hx, -cr.hy, cr.hx * 2, cr.hy * 2);
      c.restore();
    }

    /* 斜向流动的光带：几条宽窄不一、速度方向不一的软光带铺满牌面。 */
    function drawBands(te, env) {
      c.save();
      c.translate(cr.cx, cr.cy);
      c.rotate(ANG);
      /* 第一遍：彩色"膜"（source-over）。宣纸牌面是浅色，additive 打不上去——
       * 七色要像"琉璃压在纸上"那样**染**上去，而不是发白光。 */
      for (var i = 0; i < bands.length; i++) {
        var b = bands[i];
        var y = wrap(b.off + b.speed * te * cr.u, -cr.hy - b.width, cr.hy + b.width);
        blitBand(bandArt.colored[b.art], y, b.width, b.alpha * env, "source-over");
      }
      /* 第二遍：同一条光带的白芯（很窄）。白光只在彩色膜上读得出来，正好是"透光"。 */
      for (var j = 0; j < bands.length; j++) {
        var b2 = bands[j];
        var y2 = wrap(b2.off + b2.speed * te * cr.u, -cr.hy - b2.width, cr.hy + b2.width);
        blitBand(bandArt.white, y2, b2.width * 0.22, b2.alpha * 0.16 * env, "lighter");
      }
      c.restore();
    }

    /* 细光丝：短、亮、跑得快，是"流动"的读数。 */
    function drawFilaments(te, env) {
      c.save();
      c.translate(cr.cx, cr.cy);
      c.rotate(ANG);
      c.lineCap = "round";
      for (var i = 0; i < filaments.length; i++) {
        var f = filaments[i];
        var y = wrap(f.y, -cr.hy, cr.hy);
        var head = wrap(f.x0 + f.dir * te * f.spd * cr.u * 2, -cr.hx - f.len * 0.2, cr.hx + f.len * 0.2);
        var x0 = head - f.len;
        var x1 = head;
        /* 彩色晕：宽、淡、往白里提过——深色细线在浅牌上会像划痕。 */
        var gr = c.createLinearGradient(x0, y, x1, y);
        gr.addColorStop(0, "rgba(255,253,246,0)");
        gr.addColorStop(0.50, rgba(liftColor(f.hue + te * 0.16, 0.22), f.alpha * 0.22 * env));
        gr.addColorStop(1, rgba(liftColor(f.hue + 0.16 + te * 0.16, 0.12), f.alpha * 0.50 * env));
        c.globalCompositeOperation = "source-over";
        c.strokeStyle = gr;
        c.lineWidth = f.w * 4.6;
        c.beginPath();
        c.moveTo(x0, y);
        c.lineTo(x1, y);
        c.stroke();
        /* 白芯：浅色底上"光"的唯一可靠写法——用白把彩色洗掉，而不是往上加光。 */
        var gw = c.createLinearGradient(x0, y, x1, y);
        gw.addColorStop(0, "rgba(255,253,246,0)");
        gw.addColorStop(0.58, "rgba(255,253,246,0)");
        gw.addColorStop(1, "rgba(255,253,246," + (0.88 * env) + ")");
        c.strokeStyle = gw;
        c.lineWidth = Math.max(1.0, f.w * 1.15);
        c.beginPath();
        c.moveTo(x0, y);
        c.lineTo(x1, y);
        c.stroke();
      }
      c.restore();
    }

    /* 光屑：固定种子撒在牌里，沿斜向慢慢漂、各自呼吸。 */
    function drawGlints(te, env) {
      c.save();
      var dx = Math.cos(ANG) * te * cr.u * 0.10;
      var dy = Math.sin(ANG) * te * cr.u * 0.10;
      for (var i = 0; i < glints.length; i++) {
        var s = glints[i];
        var tw = 0.5 + 0.5 * Math.sin(te * s.freq + s.ph);
        var a = s.alpha * tw * tw * env;
        if (a < 0.01) continue;
        var size = s.size * (0.65 + 0.55 * tw);
        var x = cr.x + s.u * cr.w + dx * s.spd;
        var y = cr.y + s.v * cr.h + dy * s.spd;
        /* 先压一小圈彩晕（浅色纸上白光看不见，彩晕是"这颗光屑存在"的证据）。 */
        c.globalCompositeOperation = "source-over";
        c.globalAlpha = clamp(a * 0.42, 0, 1);
        c.fillStyle = rgba(colorAt(s.ph / TAU + te * 0.1), 1);
        c.beginPath();
        c.arc(x, y, size * 0.30, 0, TAU);
        c.fill();
        /* 再贴白星 */
        c.globalCompositeOperation = "lighter";
        c.globalAlpha = clamp(a, 0, 1);
        c.drawImage(starArt, x - size / 2, y - size / 2, size, size);
      }
      c.restore();
    }

    /* 扫光：一道白里透金的宽光带斜着掠过整张牌（1 / 2 / 3 道）。 */
    function drawSweep(te, env) {
      c.save();
      c.translate(cr.cx, cr.cy);
      c.rotate(ANG);
      for (var s = 0; s < base.sweeps; s++) {
        var at = base.sweepAt + s * 0.105;
        var p = (te - at) / base.sweepDur;
        if (p < 0 || p > 1) continue;
        var y = lerp(-cr.hy - 40, cr.hy + 40, eInOut(p));
        var a = Math.sin(Math.PI * p) * base.sweepAlpha * (s === 0 ? 1 : 0.55) * env;
        var width = cr.u * (s === 0 ? 0.34 : 0.20);
        /* 彩色边：宣纸牌面上白光是看不见的，先用一层彩色"玻璃"划过； */
        blitBand(bandArt.colored[(s + 2) % bandArt.colored.length], y, width, a * 1.8, "source-over");
        /* 白芯把它洗亮——"扫光"因此有方向、有锋。 */
        blitBand(bandArt.white, y, width * 0.30, Math.min(0.52, a * 1.35), "source-over");
      }
      c.restore();
    }

    /* 落印那一瞬：字心爆一圈白光 + 一圈虹环 + 斜着飞出去的光屑。 */
    function drawImpact(te, env) {
      var age = te - base.wordAt;
      if (age < 0 || age > 0.34) return;
      var k = 1 - age / 0.34;
      var R = cr.u * (0.30 + 0.30 * eOut(age / 0.16));

      c.save();
      c.globalCompositeOperation = "lighter";
      var flash = c.createRadialGradient(wordX, wordY, 0, wordX, wordY, R);
      flash.addColorStop(0, "rgba(255,253,246," + (0.55 * k) + ")");
      flash.addColorStop(0.42, rgba(colorAt(0.12 + te * 0.2), 0.20 * k));
      flash.addColorStop(1, "rgba(255,253,246,0)");
      c.fillStyle = flash;
      c.beginPath();
      c.arc(wordX, wordY, R, 0, TAU);
      c.fill();

      /* 光线：沿光流方向偏一点散开。 */
      c.lineCap = "round";
      for (var i = 0; i < rays.length; i++) {
        var ray = rays[i];
        var rp = clamp((age - ray.delay) / 0.22, 0, 1);
        if (rp <= 0) continue;
        var len = ray.len * (0.35 + 0.85 * eOut(rp));
        var a = (1 - rp) * (1 - rp) * 0.55 * env;
        var x1 = wordX + Math.cos(ray.a) * len;
        var y1 = wordY + Math.sin(ray.a) * len;
        var gr = c.createLinearGradient(wordX, wordY, x1, y1);
        gr.addColorStop(0, "rgba(255,253,246," + a + ")");
        gr.addColorStop(0.55, rgba(colorAt(ray.hue + te * 0.3), a * 0.8));
        gr.addColorStop(1, "rgba(255,253,246,0)");
        c.strokeStyle = gr;
        c.lineWidth = ray.w * (0.6 + 0.8 * (1 - rp));
        c.beginPath();
        c.moveTo(wordX, wordY);
        c.lineTo(x1, y1);
        c.stroke();
      }
      c.restore();

      /* 虹环：从字框推出去，一路推到牌沿——它读作"护住这张牌的罩子"，
       * 不用椭圆（椭圆像随手画的一圈线，和牌的形状没有关系）。 */
      for (var ring = 0; ring < base.rings; ring++) {
        var ra = age - ring * 0.075;
        if (ra < 0) continue;
        var p = clamp(ra / 0.42, 0, 1);
        if (p >= 1) continue;
        var kk = eOut(p);
        var rx0 = wordX - wordW * 0.5, ry0 = wordY - wordH * 0.5;
        var rw = wordW, rh = wordH;
        var x0 = lerp(rx0, cr.x - 5, kk);
        var y0 = lerp(ry0, cr.y - 5, kk);
        var x1 = lerp(rx0 + rw, cr.x + cr.w + 5, kk);
        var y1 = lerp(ry0 + rh, cr.y + cr.h + 5, kk);
        var rr = lerp(wordH * 0.28, cr.r + 5, kk);
        var alpha = (1 - p) * (1 - p) * 0.60 * env;
        c.save();
        c.lineJoin = "round";
        /* 彩环：source-over 才在浅色牌上留下颜色；additive 在这里只会洗白。 */
        c.lineWidth = Math.max(1.5, cr.u * (0.013 - 0.006 * p));
        var rg = c.createLinearGradient(x0, y0, x1, y1);
        for (var st = 0; st <= 12; st++) {
          rg.addColorStop(st / 12, rgba(colorAt(st / 12 + te * 0.3 + ring * 0.2), alpha));
        }
        c.strokeStyle = rg;
        roundRect(c, x0, y0, x1 - x0, y1 - y0, rr);
        c.stroke();
        /* 白芯：把环"点亮"成一道光，而不是一圈颜料。 */
        c.lineWidth = Math.max(0.8, cr.u * 0.0035);
        c.strokeStyle = "rgba(255,253,246," + (alpha * 0.9) + ")";
        c.stroke();
        c.restore();
      }
    }

    /* 「免疫」：七色字 + 墨边，砸进牌心；字面另有一道白光扫过。
     *
     * 顺序是"墨边在字身**下面**"：先把描边画出来（线宽的两倍），再把七色字身压上去
     * ——外半边成为轮廓、内半边被字身盖住。反过来（字身 → 描边）在 151px 的字上会
     * 把笔画整个描黑：楷体的横竖只有十几像素宽，7px 的居中描边刚好吃掉整笔。 */
    function drawWord(te, env) {
      var appear = base.wordAt - base.wordIn;
      if (te < appear) return;
      var k = clamp((te - appear) / base.wordIn, 0, 1);
      var landed = te - base.wordAt;
      var settle = landed >= 0 && landed < 0.16
        ? 1 - 0.030 * Math.sin((landed / 0.16) * Math.PI)
        : 1;
      var s = (1 + 0.44 * (1 - eOut(k))) * settle;
      var rot = -0.055 * (1 - eOut(k));
      var alpha = eOut(clamp((te - appear) / 0.080, 0, 1)) * env;
      if (alpha <= 0.002) return;

      /* 字的外接渐变：沿光流方向铺七色，色相随时间流。 */
      var L = fs * 2.15;
      var gx0 = -Math.cos(ANG) * L / 2, gy0 = -Math.sin(ANG) * L / 2;
      var gx1 = -gx0, gy1 = -gy0;
      var fill = c.createLinearGradient(gx0, gy0, gx1, gy1);
      for (var i = 0; i <= 18; i++) {
        var kk = i / 18;
        fill.addColorStop(kk, rgba(liftColor(kk * 2.0 + te * 0.5, 0.02), 1));
      }

      /* 字面上的扫光：一条白光沿同一个方向穿过笔画。 */
      var shimmer = (te - base.wordAt) / 0.34;
      var sp = -0.30 + shimmer * 1.60;
      var shine = null;
      if (sp > -0.2 && sp < 1.2) {
        shine = c.createLinearGradient(gx0, gy0, gx1, gy1);
        var p0 = clamp(sp - 0.12, 0, 1);
        var p1 = clamp(sp, 0, 1);
        var p2 = clamp(sp + 0.12, 0, 1);
        shine.addColorStop(0, "rgba(255,253,246,0)");
        if (p0 > 0.001) shine.addColorStop(p0, "rgba(255,253,246,0)");
        if (p1 > p0 + 0.001) shine.addColorStop(p1, "rgba(255,253,246,0.62)");
        if (p2 > p1 + 0.001) shine.addColorStop(p2, "rgba(255,253,246,0)");
        if (p2 < 0.999) shine.addColorStop(1, "rgba(255,253,246,0)");
        else shine = null;
      }

      var chars = ["免", "疫"];
      var inkW = Math.max(1.2, fs * 0.040);
      c.save();
      c.translate(wordX, wordY);
      c.rotate(rot);
      c.scale(s, s);
      c.globalAlpha = alpha;
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.lineJoin = "round";
      c.miterLimit = 2;
      c.font = "700 " + fs.toFixed(1) + "px " + BRUSH;

      for (var ci = 0; ci < chars.length; ci++) {
        var cx = (ci - 0.5) * track;
        var cy = ci === 0 ? -fs * 0.012 : fs * 0.016;
        c.save();
        c.translate(cx, cy);
        c.rotate(ci === 0 ? -0.030 : 0.020);

        /* ① 墨边（先画）：线宽 2×，外半边就是轮廓。偏半透明，让底色透一点。 */
        c.strokeStyle = "rgba(30,20,12,0.86)";
        c.lineWidth = inkW * 2;
        c.strokeText(chars[ci], 0, 0);

        /* ② 七色字身：盖住墨边的内半边。 */
        c.fillStyle = fill;
        c.fillText(chars[ci], 0, 0);

        /* ③ 字面白光扫过（source-over 白才会把字"洗亮"，additive 在浅牌上看不见）。 */
        if (shine) {
          c.fillStyle = shine;
          c.fillText(chars[ci], 0, 0);
        }

        c.restore();
      }
      c.restore();
    }

    /* 牌内的暗角：让"光"有厚度，不至于像贴纸。 */
    function drawVeil(te, env) {
      var vg = c.createRadialGradient(
        cr.cx, cr.cy, cr.u * 0.18,
        cr.cx, cr.cy, cr.diag * 0.62
      );
      vg.addColorStop(0, "rgba(28,20,12,0)");
      vg.addColorStop(0.72, "rgba(28,20,12," + (0.050 * env) + ")");
      vg.addColorStop(1, "rgba(28,20,12," + (0.120 * env) + ")");
      c.fillStyle = vg;
      c.fillRect(cr.x, cr.y, cr.w, cr.h);
    }

    /* ------------------------------------------------------------ 一帧 ---- */
    function draw(t) {
      t = clamp(Number(t) || 0, 0, totalSeconds);
      /* 牌桌档：先把牌桌秒数映射回素材页秒数（整条链按锚点压，画法一行不改）。 */
      var te = clock.warp ? warpAt(clock.warp, t) : t;
      var env = ss(0.015, 0.105, te) * (1 - ss(base.fadeAt, base.duration, te));
      env = clamp(env, 0, 1);

      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (bare) {
        /* 牌桌档只清"这张牌 + 它周围的那点光"：整屏清一遍是全屏画布上最贵的一笔，
         * 而本层在牌以外只画到 `u × 1.6` 的柔光。素材页档（有纸底）仍整屏清。 */
        var m = cr.u * 1.6;
        c.clearRect(cr.x - m, cr.y - m, cr.w + m * 2, cr.h + m * 2);
      } else {
        c.clearRect(0, 0, instW, instH);
      }

      if (!bare) {
        if (paper) c.drawImage(paper, 0, 0, instW, instH);
        if (heroImg) {
          var pad = 28 * (cr.w / CARD_REF.w);
          c.drawImage(heroImg, cr.x - pad, cr.y - pad, cr.w + pad * 2, cr.h + pad * 2);
        }
      }

      if (env <= 0.002 && te < base.wordAt) return;

      drawAura(te, env);

      /* 牌面内的东西一律裁在圆角牌里。 */
      c.save();
      roundRect(c, cr.x, cr.y, cr.w, cr.h, cr.r);
      c.clip();
      var skip = String(global.__IMMUNE_SKIP__ || "");
      function on(name) { return skip.indexOf(name) < 0; }
      if (on("veil")) drawVeil(te, env);
      if (on("wash")) drawWash(te, env);
      if (on("bands")) drawBands(te, env);
      if (on("filaments")) drawFilaments(te, env);
      if (on("glints")) drawGlints(te, env);
      if (on("sweep")) drawSweep(te, env);
      if (on("word")) drawWord(te, env);
      c.restore();

      if (on("impact")) drawImpact(te, env);
      if (on("rim")) drawRim(te, env);
    }

    return {
      draw: draw,
      duration: totalSeconds,
      variant: id,
      amount: Math.round(Number(opts.amount)) || id,
      width: instW,
      height: instH,
      profile: clock.profile,
      timeline: clock.timeline,
      timing: clock.ms,
      stage: cr,
      bare: bare,
      metrics: {
        card: { w: cr.w, h: cr.h },
        word: {
          text: "免疫",
          size: fs,
          box: {
            left: cr.w / 2 - wordW / 2,
            top: cr.h / 2 - wordH / 2,
            right: cr.w / 2 + wordW / 2,
            bottom: cr.h / 2 + wordH / 2,
            width: wordW,
            height: wordH
          }
        },
        bands: bands.length,
        glints: glints.length,
        tier: id
      }
    };
  }

  /* -------------------------------------------------------------- 出口 ---- */
  global.SgsImmuneFX = {
    create: create,
    TIERS: TIERS,
    COLORS: C,
    SPECTRUM: SPECTRUM,
    ANG: ANG,
    variantOf: variantOf,
    DEFAULT_TIMING: DEFAULT_TIMING,
    MAX_TOTAL_MS: MAX_TOTAL_MS,
    TIMING_PREFIX: TIMING_PREFIX,
    TIMING_FIELDS: TIMING_FIELDS,
    TIMING_KEYS: TIMING_KEYS,
    gameTiming: gameTiming,
    CARD_REF: CARD_REF
  };
})(window);

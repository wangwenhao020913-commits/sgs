/*
 * 三国杀 · 魔境「幽思境」开启演出（紫雾 · 吞没 · 冲击 · 墨梅）
 *
 * 一次入境分五拍（素材页基准 6.00s）：
 *
 *   0.00        武将块四边开始渗出紫雾（块边先泛一层紫）
 *   0.00–2.00   迷雾翻腾、向内延展，从四边啃到块心（四道潮，一潮比一潮厚）
 *   2.00        彻底吞没：块的位置被雾盖满，只剩一点透光的块边
 *   2.00–2.34   短暂停顿：雾几乎不动（速度压到 12%），只留一次呼吸
 *   2.34        瞬间爆发：**冲击帧**三格硬切（白 / 紫 / 线）＋ 巨大风压
 *   2.34–4.34   放射形紫色冲击覆盖全屏，持续 2s：三重冲击环、风痕、墨屑、边缘压暗
 *   2.34–6.00   大量墨梅随爆发甩出 → 冲击一结束就**减速飘零**（重力接管、阻力加倍）→ 淡出
 *   6.00        收尾：整层交还给「常驻魔气」veil
 *
 * 画风：**C1 水墨晕开**（墨在宣纸上晕开，A–G 代码样片）＋ **Z1 水墨**（水墨晕染、留白，
 * Z 中国风）＋ 兽爪式魔气（自建）。墨是**湿**的：每个雾团边缘都有一道更深的"水线"，
 * 墨梅也用同一套湿墨（花瓣内侧深、尖端淡）。
 *
 * 纯 Canvas 2D，零依赖、零请求、零外部图片 / 字体 / 音频文件。画面**只由秒数 `t` 决定**
 * （随机数固定种子），同一个 `t` 永远画出同一帧——导出 / 截图 / 冻结验收都靠这条。
 *
 * 两份出口：
 *   SgsRealmFX.create(canvas, opts)      一次性演出（入境那一场）
 *   SgsRealmFX.createVeil(canvas, opts)  「幽思境」常驻的屏幕边缘魔气（无限循环）
 *
 * 牌桌档与素材页的差别只有两条：`bare: true` 不画宣纸底与样例武将块（牌桌的牌是 DOM，
 * 住在这一层**下面**）；`stage` 给出武将块在本层里的矩形（雾从这块牌的四边长出来）。
 */
"use strict";

(function (global) {
  var TAU = Math.PI * 2;

  /* ---------------------------------------------------------------- 配色 ----
   * 纸 / 墨取自 SGS 前端 style.css 的 :root（`--paper` / `--ink`）；紫是这一族新开的"魔气"，
   * 从深到浅五档：qiLo（雾心，几乎黑紫）→ qi（主体）→ haze（雾边）→ glow（透光的高光）
   * → hot（冲击帧用到的白热）。墨梅的花蕊给一点淡金（纸上的金粉），不许比紫更亮。 */
  var C = {
    paper: "#f1ebdf",
    card: "#fffdf7",
    cardLo: "#f6efdf",
    line: "#ddd8d0",
    ink: "#1c1a17",
    dim: "#6f6a62",
    red: "#9c2b1b",
    qiLo: "44,26,62",
    qi: "82,54,116",
    haze: "150,120,190",
    glow: "186,146,250",
    hot: "234,220,255",
    gold: "#c8b184"
  };

  var SERIF = '"Noto Serif SC","Songti SC","STSong","SimSun",serif';

  var W = 1920, H = 1080;

  /* 样例武将块（只有素材页画它；牌桌档 `bare: true` 一概不画）——照着牌桌上武将块的
   * 形状做：一块竖版纸牌，名字在上、技能在下。雾要"长"在这块牌的四边上。 */
  var HERO = {
    name: "魔·曹植",
    faction: "魔",
    factionColor: C.qi,
    hp: 3,
    skills: [
      ["式微", "锁定技，你累积获得七张♣后入境，直至你翻面。"],
      ["黍离", "出牌阶段限一次，弃一张牌换两张同花色。"]
    ]
  };
  var CARD = { w: 470, h: 658 };

  /* ================================================================
   * 时间表（音效读同一份，不另抄一份）
   *
   *   mistAt      雾从块边起来
   *   surge       四道潮的起点（每道潮内部再错开）
   *   swallowAt   彻底吞没（也 = 停顿的起点）
   *   suspendAt   停顿的起点（= swallowAt，单列只是为了读起来清楚）
   *   burstAt     冲击帧第一格（那一刻画面硬切）
   *   shockEndAt  冲击结束（= 减速飘零的起点）
   *   petalFadeAt 墨梅开始整体变淡（与 shockEndAt 同点，末段 1.7s 内淡干净）
   *   duration    整段寿命
   * ============================================================== */
  var PARAMS = {
    name: "幽思境",
    tag: "魔境开启 · 四边生雾、吞没武将块、风压爆开、墨梅满屏",
    duration: 6.0,
    mistAt: 0.00,
    surge: [0.00, 0.42, 0.86, 1.30],
    swallowAt: 2.00,
    suspendAt: 2.00,
    burstAt: 2.34,
    shockEndAt: 4.34,
    petalFadeAt: 4.34,
    /* 冲击帧：三格硬切，每格 55ms（合计 165ms）。再长就不是"帧"而是闪了。 */
    impactFrame: 0.055, impactFrames: 3,
    /* 雾团：每条边 26 个 + 块心 16 个（吞没之后雾从中心也长一点，免得像个空壳）。 */
    puffsPerSide: 30, puffsCore: 18,
    /* 墨梅：花瓣 232 + 整朵 62（"大量"）；分两波出生，第二波在冲击中段补一次。 */
    petals: 196, blossoms: 44,
    /* 风痕 / 墨屑 / 冲击环 */
    streaks: 112, debris: 104, rings: 5,
    /* 震屏（只有画布内容动，不动牌桌） */
    shake: 16.0
  };

  /* ================================================================
   * 牌桌档时间表
   *
   * `DEFAULT_TIMING` 是字段名与内置默认的**唯一真源**；`TIMING_FIELDS` / `TIMING_KEYS`
   * 都由它生成。`total` = 整段寿命（毫秒），`hold` = 时停窗口（毫秒，0 = 不冻记录流）。
   * 两个键都住在 `anim.ini` 的 `realm_fx_` 前缀下；缺键 / 非法值退回这里。
   *
   * 缺省 total = 6000 = 素材页基准 ⇒ `speed = 1`（牌桌与素材页**逐帧同形**）。改这一个数
   * 就是整条演出等比压 / 拉开，末帧仍精确落回素材页的末帧。
   * ============================================================== */
  var TIMING_PREFIX = "realm_fx_";
  var DEFAULT_TIMING = { total: 6000, hold: 3200 };
  /* 比 3.5s 短就看不清"生雾 → 吞没 → 停顿 → 爆"这四拍；比 12s 长会挡在牌桌上。 */
  var MIN_TOTAL_MS = 3500;
  var MAX_TOTAL_MS = 12000;

  function timingKeyOf(field) { return TIMING_PREFIX + field; }

  var TIMING_FIELDS = Object.freeze((function () {
    var fields = [];
    for (var field in DEFAULT_TIMING) {
      if (Object.prototype.hasOwnProperty.call(DEFAULT_TIMING, field)) fields.push(field);
    }
    return fields;
  })());

  var TIMING_KEYS = Object.freeze((function () {
    var keys = [];
    for (var i = 0; i < TIMING_FIELDS.length; i++) keys.push(timingKeyOf(TIMING_FIELDS[i]));
    return keys;
  })());

  /* ------------------------------------------------------------ 小工具 ---- */
  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function ss(a, b, x) { var t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }
  function easeOut(x) { var t = clamp(x, 0, 1); return 1 - (1 - t) * (1 - t); }
  function easeIn(x) { var t = clamp(x, 0, 1); return t * t; }

  /** mulberry32：固定种子 ⇒ 同一个 t 永远画出同一帧（导出与冻结验收的前提）。 */
  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function millisOf(raw, key, fallback) {
    if (raw && Object.prototype.hasOwnProperty.call(raw, key)) {
      var value = Number(raw[key]);
      if (isFinite(value) && value >= 0) return value;
    }
    return fallback;
  }

  /** `anim.ini` 的 `realm_fx_*` → 牌桌秒 + 映射倍率 + 时停窗口。钳制只在这里做一次。 */
  function gameTiming(raw) {
    var total = clamp(
      millisOf(raw, timingKeyOf("total"), DEFAULT_TIMING.total), MIN_TOTAL_MS, MAX_TOTAL_MS
    );
    var hold = clamp(millisOf(raw, timingKeyOf("hold"), DEFAULT_TIMING.hold), 0, total);
    var seconds = total / 1000;
    var basis = PARAMS.duration;
    var timing = {};
    timing[timingKeyOf("total")] = total;
    timing[timingKeyOf("hold")] = hold;
    return {
      total: total,
      hold: hold,
      seconds: seconds,
      basis: basis,
      speed: basis / seconds,
      timing: timing
    };
  }

  /** 本层的 CSS 尺寸：牌桌档由排播层量好传进来，素材页缺省 1920×1080。 */
  function viewSize(view) {
    var w = view && Number(view.w) > 0 ? Number(view.w) : 0;
    var h = view && Number(view.h) > 0 ? Number(view.h) : 0;
    if (!w || !h) { w = W; h = H; }
    return { w: w, h: h };
  }

  /** 武将块矩形（本层 CSS 坐标）：缺省摆在画面正中、按 1920×1080 的比例取一块。 */
  function stageOf(stage, vw, vh, k) {
    var w = stage && Number(stage.w) > 0 ? Number(stage.w) : CARD.w * k;
    var h = stage && Number(stage.h) > 0 ? Number(stage.h) : CARD.h * k;
    var cx = stage && Number(stage.cx) > 0 ? Number(stage.cx) : vw / 2;
    var cy = stage && Number(stage.cy) > 0 ? Number(stage.cy) : vh / 2;
    return {
      cx: cx, cy: cy, w: w, h: h,
      x: cx - w / 2, y: cy - h / 2,
      /* 半对角：冲击环 / 墨梅都从块心起算，最远要盖到屏幕四角。 */
      reach: Math.sqrt(vw * vw + vh * vh) * 0.62
    };
  }

  /* ================================================================
   * 贴图烘焙（一次性）
   *
   * 雾团 / 墨梅都先烘成小位图，之后每帧只 `drawImage`（缩放 + 旋转 + globalAlpha）。
   * 逐帧 `createRadialGradient` 在 1920×1080 上要几百次分配，会直接掉帧。
   * ============================================================== */

  /** 一团雾：**各向异性**的 48 个小椭圆咬合而成（不是一圈圆斑叠圆斑）。
   *
   *  ① 主体：位置偏向图心（`pow(r,0.60)`），长短轴比 0.42–0.97、各自随机转角，
   *     半径大得能互相咬住 ⇒ 轮廓不规则、没有"串珠"感；
   *  ② 湿边（`wet > 0`）：几根从雾心往外收的**细丝**（干笔，先粗后细），墨的"水线"
   *     靠它们从雾团上拖出去，而不是靠一圈半径相同的圆环（那会看出环）；
   *  ③ 整张图烘完再模糊一次（`ctx.filter`；浏览器不支持 filter 时就是硬一点，不报错）。
   */
  function bakePuff(rgb, seed, size, dpr, wet) {
    var cv = document.createElement("canvas");
    var px = Math.max(8, Math.round(size * dpr));
    cv.width = px; cv.height = px;
    var g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    var r = rng(seed);
    var R = size / 2;
    var blobs = 48;
    g.filter = "blur(" + (size * 0.026).toFixed(2) + "px)";
    for (var i = 0; i < blobs; i++) {
      var a = r() * TAU;
      var d = Math.pow(r(), 0.60) * R * 0.44;
      var bx = R + Math.cos(a) * d;
      var by = R + Math.sin(a) * d;
      var rx = R * (0.22 + 0.26 * r());
      var ry = rx * (0.42 + 0.55 * r());
      var rot = r() * TAU;
      g.save();
      g.translate(bx, by);
      g.rotate(rot);
      g.scale(1, ry / rx);
      var gr = g.createRadialGradient(0, 0, 0, 0, 0, rx);
      gr.addColorStop(0, "rgba(" + rgb + ",0.105)");
      gr.addColorStop(0.55, "rgba(" + rgb + ",0.055)");
      gr.addColorStop(1, "rgba(" + rgb + ",0)");
      g.fillStyle = gr;
      g.beginPath();
      g.arc(0, 0, rx, 0, TAU);
      g.fill();
      g.restore();
    }
    if (wet > 0) {
      /* 细丝：从 0.15R 出发、走到 0.80–0.98R，越往外越细（tapered：两段线宽叠出来） */
      var filaments = 9;
      for (var f = 0; f < filaments; f++) {
        var fa = r() * TAU;
        var bend = (r() - 0.5) * 0.9;
        var r0 = R * 0.14;
        var r1 = R * (0.78 + 0.20 * r());
        var x0 = R + Math.cos(fa) * r0, y0 = R + Math.sin(fa) * r0;
        var x1 = R + Math.cos(fa) * r1, y1 = R + Math.sin(fa) * r1;
        var mx = R + Math.cos(fa + bend) * (r0 + r1) * 0.55;
        var my = R + Math.sin(fa + bend) * (r0 + r1) * 0.55;
        g.globalAlpha = (0.05 + 0.06 * wet) * (0.5 + r());
        g.strokeStyle = "rgba(" + rgb + ",0.9)";
        g.lineCap = "round";
        g.lineWidth = 5.0 + r() * 7.0;
        g.beginPath();
        g.moveTo(x0, y0);
        g.quadraticCurveTo(mx, my, x1, y1);
        g.stroke();
        g.lineWidth = 1.6 + r() * 2.4;
        g.beginPath();
        g.moveTo((x0 + x1) / 2, (y0 + y1) / 2);
        g.quadraticCurveTo(mx, my, x1, y1);
        g.stroke();
      }
      g.globalAlpha = 1;
    }
    g.filter = "none";
    return cv;
  }

  /** 一片墨梅花瓣（朝上）：写意墨梅——瓣根浓、瓣尖淡，边缘**湿**（先烘再模糊一次）。
   *
   * 形状 = 一团扇：从瓣根两道贝塞尔鼓出去、在瓣尖收圆（不是尖叶）。墨梅不看瓣脉，
   * 所以只留一条极淡的中脉，免得小尺寸时变成噪声。
   */
  function bakePetal(rgb, seed, size, dpr) {
    var cv = document.createElement("canvas");
    var px = Math.max(8, Math.round(size * dpr));
    cv.width = px; cv.height = px;
    var g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    var r = rng(seed);
    var S = size;
    var w = S * (0.50 + 0.08 * r());       /* 半宽 */
    var h = S * (0.80 + 0.10 * r());       /* 瓣长 */
    var cx = S / 2;
    var base = S * 0.95;
    var tip = base - h;
    var lean = (r() - 0.5) * S * 0.14;
    function path() {
      g.beginPath();
      g.moveTo(cx, base);
      g.bezierCurveTo(cx - w * 1.06, base - h * 0.34, cx - w * 0.92 + lean, tip + h * 0.10, cx + lean, tip);
      g.bezierCurveTo(cx + w * 0.92 + lean, tip + h * 0.10, cx + w * 1.06, base - h * 0.34, cx, base);
      g.closePath();
    }
    var grad = g.createLinearGradient(cx, base, cx + lean, tip);
    grad.addColorStop(0, "rgba(" + rgb + ",0.96)");
    grad.addColorStop(0.42, "rgba(" + rgb + ",0.74)");
    grad.addColorStop(1, "rgba(" + rgb + ",0.18)");
    /* 湿边：整片先模糊地铺一遍（墨洇开），再把轮廓描一道半透明的软线 */
    g.filter = "blur(" + (S * 0.020).toFixed(2) + "px)";
    path();
    g.fillStyle = grad;
    g.fill();
    g.filter = "blur(" + (S * 0.012).toFixed(2) + "px)";
    path();
    g.strokeStyle = "rgba(" + rgb + ",0.55)";
    g.lineWidth = S * 0.030;
    g.stroke();
    g.filter = "none";
    /* 中脉：只画一条，极淡 */
    g.strokeStyle = "rgba(" + rgb + ",0.22)";
    g.lineWidth = Math.max(0.6, S * 0.010);
    g.beginPath();
    g.moveTo(cx, base - h * 0.05);
    g.quadraticCurveTo(cx + lean * 0.4, base - h * 0.52, cx + lean, tip + h * 0.14);
    g.stroke();
    return cv;
  }

  /** 一朵墨梅（五瓣 + 一点淡金蕊）：`petal` 是烘好的单片贴图。 */
  function bakeBlossom(petal, size, seed, dpr) {
    var cv = document.createElement("canvas");
    var px = Math.max(8, Math.round(size * dpr));
    cv.width = px; cv.height = px;
    var g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    var r = rng(seed);
    var S = size;
    var cx = S / 2, cy = S / 2;
    var pr = S * 0.44;
    for (var i = 0; i < 5; i++) {
      var a = (i / 5) * TAU + r() * 0.24;
      g.save();
      g.translate(cx + Math.cos(a) * pr * 0.34, cy + Math.sin(a) * pr * 0.34);
      g.rotate(a + Math.PI / 2);
      var sc = 0.74 + 0.24 * r();
      g.globalAlpha = 0.86 + 0.12 * r();
      g.drawImage(petal, -pr * 0.52 * sc, -pr * 0.92 * sc, pr * 1.04 * sc, pr * 1.04 * sc);
      g.restore();
    }
    /* 花心：一点淡金 + 几根花蕊（干笔短线，越细越好） */
    g.globalAlpha = 1;
    g.fillStyle = "rgba(206,184,140,0.5)";
    g.beginPath();
    g.arc(cx, cy, S * 0.032, 0, TAU);
    g.fill();
    g.strokeStyle = "rgba(198,176,134,0.42)";
    g.lineWidth = Math.max(0.5, S * 0.007);
    for (var k = 0; k < 6; k++) {
      var ka = (k / 6) * TAU + r() * 0.6;
      var kr = S * (0.035 + 0.035 * r());
      g.beginPath();
      g.moveTo(cx, cy);
      g.lineTo(cx + Math.cos(ka) * kr * 2.0, cy + Math.sin(ka) * kr * 2.0);
      g.stroke();
    }
    return cv;
  }

  /* ---------------------------------------------------------- 宣纸底 ---- */
  function paintPaper(dpr, view) {
    var cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(view.w * dpr));
    cv.height = Math.max(1, Math.round(view.h * dpr));
    var g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    var w = view.w, h = view.h;
    var r = rng(4242);
    var base = g.createLinearGradient(0, 0, w, h);
    base.addColorStop(0, "#f4eee2");
    base.addColorStop(0.55, C.paper);
    base.addColorStop(1, "#e9e2d2");
    g.fillStyle = base;
    g.fillRect(0, 0, w, h);
    /* 纤维：240 根极淡的短笔触，方向偏横（和纸纹同向） */
    for (var i = 0; i < 240; i++) {
      var x = r() * w, y = r() * h;
      var len = 20 + r() * 190;
      g.strokeStyle = "rgba(120,108,88," + (0.010 + 0.028 * r()).toFixed(3) + ")";
      g.lineWidth = 0.6 + r() * 1.4;
      g.beginPath();
      g.moveTo(x, y);
      g.lineTo(x + len, y + (r() - 0.5) * 8);
      g.stroke();
    }
    /* 四角压一点暗，画面才不"飘"在纸外 */
    var vg = g.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.30, w / 2, h / 2, Math.hypot(w, h) * 0.62);
    vg.addColorStop(0, "rgba(90,74,54,0)");
    vg.addColorStop(1, "rgba(90,74,54,0.14)");
    g.fillStyle = vg;
    g.fillRect(0, 0, w, h);
    return cv;
  }

  /** 把样例武将块烘成一张贴图（素材页专用）：阴影 + 三层远山 + 全部文字只画一次。 */
  function bakeSampleCard(box, k, dpr) {
    var pad = 26 * k;
    var cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round((box.w + pad * 2) * dpr));
    cv.height = Math.max(1, Math.round((box.h + pad * 2) * dpr));
    var g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawSampleCard(g, { x: pad, y: pad, w: box.w, h: box.h }, k);
    /* 记住它在舞台坐标里的左上角（含留白），draw 时直接 drawImage */
    cv.__x = box.x - pad;
    cv.__y = box.y - pad;
    cv.__w = box.w + pad * 2;
    cv.__h = box.h + pad * 2;
    return cv;
  }

  /** 样例武将块（素材页专用）：一块竖牌，名字 / 势力 / 体力 / 技能全文。 */
  function drawSampleCard(g, box, k) {
    var x = box.x, y = box.y, w = box.w, h = box.h;
    var radius = 12 * k;
    g.save();
    g.shadowColor = "rgba(70,52,30,0.22)";
    g.shadowBlur = 26 * k;
    g.shadowOffsetY = 10 * k;
    g.fillStyle = C.card;
    roundRect(g, x, y, w, h, radius);
    g.fill();
    g.restore();
    var bg = g.createLinearGradient(x, y, x + w, y + h);
    bg.addColorStop(0, C.card);
    bg.addColorStop(1, C.cardLo);
    g.fillStyle = bg;
    roundRect(g, x, y, w, h, radius);
    g.fill();
    g.strokeStyle = C.line;
    g.lineWidth = 1.6 * k;
    roundRect(g, x, y, w, h, radius);
    g.stroke();
    /* 画窗：淡墨一抹远山，只作背景 */
    var winX = x + w * 0.10, winY = y + h * 0.30, winW = w * 0.80, winH = h * 0.30;
    g.fillStyle = "rgba(240,234,221,0.9)";
    roundRect(g, winX, winY, winW, winH, 6 * k);
    g.fill();
    g.strokeStyle = "rgba(120,110,96,0.35)";
    g.lineWidth = 1 * k;
    roundRect(g, winX, winY, winW, winH, 6 * k);
    g.stroke();
    /* 画窗里三层远山：越远越淡（留白在上），近的一层压得最低 */
    var ranges = [
      { y: 0.52, h: 0.34, a: 0.09, peaks: [[0.02, 0.30], [0.30, 0.52], [0.62, 0.24], [0.98, 0.46]] },
      { y: 0.66, h: 0.30, a: 0.13, peaks: [[0.00, 0.44], [0.34, 0.18], [0.66, 0.44], [1.00, 0.26]] },
      { y: 0.82, h: 0.22, a: 0.20, peaks: [[0.00, 0.26], [0.26, 0.42], [0.52, 0.16], [0.80, 0.36], [1.00, 0.22]] }
    ];
    for (var ri = 0; ri < ranges.length; ri++) {
      var rg = ranges[ri];
      g.fillStyle = "rgba(28,26,23," + rg.a + ")";
      g.beginPath();
      g.moveTo(winX, winY + winH * (rg.y + rg.h));
      for (var pi = 0; pi < rg.peaks.length; pi++) {
        var pk = rg.peaks[pi];
        g.lineTo(winX + winW * pk[0], winY + winH * (rg.y + rg.h * (1 - pk[1])));
      }
      g.lineTo(winX + winW, winY + winH * (rg.y + rg.h));
      g.closePath();
      g.fill();
    }
    /* 名字 */
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.fillStyle = C.ink;
    g.font = "700 " + (34 * k).toFixed(1) + "px " + SERIF;
    g.fillText(HERO.name, x + w / 2, y + h * 0.135);
    /* 势力 + 体力 */
    g.font = (17 * k).toFixed(1) + "px " + SERIF;
    g.fillStyle = C.dim;
    g.fillText(HERO.faction + "　体力 " + HERO.hp, x + w / 2, y + h * 0.225);
    /* 技能 */
    g.textAlign = "left";
    var sy = y + h * 0.68;
    for (var i = 0; i < HERO.skills.length; i++) {
      g.fillStyle = C.ink;
      g.font = "700 " + (19 * k).toFixed(1) + "px " + SERIF;
      g.fillText("【" + HERO.skills[i][0] + "】", x + w * 0.10, sy + i * h * 0.13);
      g.fillStyle = C.dim;
      g.font = (14 * k).toFixed(1) + "px " + SERIF;
      wrapText(g, HERO.skills[i][1], x + w * 0.10, sy + i * h * 0.13 + 22 * k, w * 0.80, 19 * k);
    }
  }

  function wrapText(g, text, x, y, maxW, lineH) {
    var line = "";
    var lines = [];
    for (var i = 0; i < text.length; i++) {
      var next = line + text.charAt(i);
      if (g.measureText(next).width > maxW && line) { lines.push(line); line = text.charAt(i); }
      else line = next;
    }
    if (line) lines.push(line);
    for (var j = 0; j < lines.length && j < 3; j++) g.fillText(lines[j], x, y + j * lineH);
  }

  function roundRect(g, x, y, w, h, r) {
    var rr = Math.min(r, w / 2, h / 2);
    g.beginPath();
    g.moveTo(x + rr, y);
    g.lineTo(x + w - rr, y);
    g.quadraticCurveTo(x + w, y, x + w, y + rr);
    g.lineTo(x + w, y + h - rr);
    g.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    g.lineTo(x + rr, y + h);
    g.quadraticCurveTo(x, y + h, x, y + h - rr);
    g.lineTo(x, y + rr);
    g.quadraticCurveTo(x, y, x + rr, y);
    g.closePath();
  }

  /** 把一圈径向渐变烘成一张贴图：`stops` = `[[位置, rgb, alpha], …]`，尺寸 = 渐变外半径的方框。
   *
   * 返回的位图在舞台坐标里的左上角记在 `__x` / `__y`（`draw` 直接按舞台坐标贴）。
   * 分辨率砍到 0.5×（这种渐变色块放大一倍看不出来），贴图体积与每帧采样都省一半。 */
  function bakeGlowSprite(cx, cy, r0, rOut, stops) {
    var scale = 0.5;
    var side = Math.max(8, Math.round(rOut * 2));
    var cv = document.createElement("canvas");
    cv.width = Math.max(2, Math.round(side * scale));
    cv.height = Math.max(2, Math.round(side * scale));
    var g = cv.getContext("2d");
    g.setTransform(scale, 0, 0, scale, 0, 0);
    var gr = g.createRadialGradient(side / 2, side / 2, r0, side / 2, side / 2, rOut);
    for (var i = 0; i < stops.length; i++) {
      gr.addColorStop(stops[i][0], "rgba(" + stops[i][1] + "," + stops[i][2] + ")");
    }
    g.fillStyle = gr;
    g.fillRect(0, 0, side, side);
    cv.__x = cx - side / 2;
    cv.__y = cy - side / 2;
    cv.__w = side;
    cv.__h = side;
    return cv;
  }

  /** 按**整屏**烘一张径向渐变（0.35×），返回的贴图由 `draw` 按 `0,0,vw,vh` 铺满。
   * 与 `bakeGlowSprite` 的差别：它保证**不做上采样**（源比目标小 3 倍以内的降采样是便宜的）。 */
  function bakeScreenGlow(vw, vh, cx, cy, r0, rOut, stops) {
    var scale = 0.35;
    var cv = document.createElement("canvas");
    cv.width = Math.max(2, Math.round(vw * scale));
    cv.height = Math.max(2, Math.round(vh * scale));
    var g = cv.getContext("2d");
    g.setTransform(scale, 0, 0, scale, 0, 0);
    var gr = g.createRadialGradient(cx, cy, r0, cx, cy, rOut);
    for (var i = 0; i < stops.length; i++) {
      gr.addColorStop(stops[i][0], "rgba(" + stops[i][1] + "," + stops[i][2] + ")");
    }
    g.fillStyle = gr;
    g.fillRect(0, 0, vw, vh);
    return cv;
  }

  /** 吞没那一潭的底色贴图（线性渐变 + 中心压暗），按块尺寸烘一次。 */
  function bakeVoidSprite(box, k, dpr) {
    var pad = 8 * k;
    var w = box.w + pad * 2;
    var h = box.h + pad * 2;
    var scale = 0.5;
    var cv = document.createElement("canvas");
    cv.width = Math.max(2, Math.round(w * scale));
    cv.height = Math.max(2, Math.round(h * scale));
    var g = cv.getContext("2d");
    g.setTransform(scale, 0, 0, scale, 0, 0);
    var lg = g.createLinearGradient(0, 0, w, h);
    lg.addColorStop(0, "rgba(38,22,54,0.96)");
    lg.addColorStop(0.55, "rgba(58,34,84,0.94)");
    lg.addColorStop(1, "rgba(34,20,50,0.97)");
    g.fillStyle = lg;
    g.fillRect(0, 0, w, h);
    var core = g.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, Math.max(w, h) * 0.62);
    core.addColorStop(0, "rgba(24,12,36,1)");
    core.addColorStop(0.62, "rgba(28,14,40,0.40)");
    core.addColorStop(1, "rgba(28,14,40,0)");
    g.fillStyle = core;
    g.fillRect(0, 0, w, h);
    cv.__x = box.x - pad;
    cv.__y = box.y - pad;
    cv.__w = w;
    cv.__h = h;
    return cv;
  }

  /** 矩形四边上按参数 `u`（0..1 绕一圈）取一个点。 */
  function edgePoint(box, u) {
    var per = 2 * (box.w + box.h);
    var d = ((u % 1) + 1) % 1 * per;
    if (d < box.w) return { x: box.x + d, y: box.y, nx: 0, ny: -1 };
    d -= box.w;
    if (d < box.h) return { x: box.x + box.w, y: box.y + d, nx: 1, ny: 0 };
    d -= box.h;
    if (d < box.w) return { x: box.x + box.w - d, y: box.y + box.h, nx: 0, ny: 1 };
    d -= box.w;
    return { x: box.x, y: box.y + box.h - d, nx: -1, ny: 0 };
  }

  /* ================================================================
   * 一次性演出
   * ============================================================== */
  function create(canvas, opts) {
    opts = opts || {};
    var bare = !!opts.bare;
    var view = viewSize(opts.view);
    var vw = view.w, vh = view.h;
    var dpr = Number(opts.dpr) > 0 ? Number(opts.dpr) : 1;
    var clock = gameTiming(opts.timing);
    /* 面积比：武将块与 1920×1080 的样例块差多少，线宽 / 雾团半径就跟着差多少。 */
    var k = Math.min(vw / W, vh / H);
    var box = stageOf(opts.stage, vw, vh, k);
    var card = { x: box.cx - CARD.w * k / 2, y: box.cy - CARD.h * k / 2, w: CARD.w * k, h: CARD.h * k };

    canvas.width = Math.max(1, Math.round(vw * dpr));
    canvas.height = Math.max(1, Math.round(vh * dpr));
    var c = canvas.getContext("2d");

    /* ------------------------------------------------------ 贴图 ---- */
    var paper = bare ? null : paintPaper(dpr, view);
    /* 样例牌是**静态的**：烘成一张贴图，否则每帧要重画阴影 / 渐变 / 三层远山 / 逐字量宽换行
     * （素材页看着卡的主因之一）。牌桌档 `bare: true` 根本不画它。 */
    var cardSprite = bare ? null : bakeSampleCard(card, k, dpr);
    var puffDeep = [bakePuff(C.qiLo, 1201, 300, dpr, 0.9), bakePuff(C.qiLo, 1202, 300, dpr, 0.0)];
    var puffQi = [bakePuff(C.qi, 1301, 300, dpr, 0.8), bakePuff(C.qi, 1302, 300, dpr, 0.0)];
    var puffHaze = [bakePuff(C.haze, 1401, 300, dpr, 0.5), bakePuff(C.haze, 1402, 300, dpr, 0.0)];
    var puffGlow = [bakePuff(C.glow, 1501, 300, dpr, 0.0)];
    var petalInk = [bakePetal("28,26,23", 2101, 128, dpr), bakePetal("28,26,23", 2102, 128, dpr),
                    bakePetal("28,26,23", 2103, 128, dpr)];
    var petalQi = [bakePetal(C.qi, 2201, 128, dpr), bakePetal(C.qiLo, 2202, 128, dpr)];
    var blossomInk = [bakeBlossom(petalInk[0], 300, 3101, dpr), bakeBlossom(petalInk[1], 300, 3102, dpr)];
    var blossomQi = [bakeBlossom(petalQi[0], 300, 3201, dpr)];

    /* 三块**静态渐变**烘成贴图（原来每帧各 createRadialGradient + 铺满一大块，是掉帧主因）：
     *   rimSprite      块边起雾那圈紫（0–2.05s）
     *   glowSprite     吞没时块外的洇光（2.0–2.64s）
     *   pressureSprite 全屏压力洗（2.34–4.94s，一块盖住屏幕的径向渐变）
     * 每帧只剩一次 `drawImage` + `globalAlpha`，渐变对象一次都不再新造。 */
    var rimSprite = bakeGlowSprite(
      box.cx, box.cy, Math.min(box.w, box.h) * 0.52, Math.max(box.w, box.h) * 0.80,
      [[0, C.haze, 0], [0.20, C.qi, 0.30], [0.85, C.haze, 0], [1, C.haze, 0]]
    );
    var glowSprite = bakeGlowSprite(
      box.cx, box.cy, Math.min(box.w, box.h) * 0.55, Math.max(box.w, box.h) * 0.95,
      [[0, C.haze, 0], [0.26, C.glow, 0.30], [0.68, C.qi, 0.12], [1, C.haze, 0]]
    );
    /* 全屏压力：按**屏幕尺寸**烘一张小图（0.35×），贴的时候正好铺满 `vw × vh`——
     * 既不做上采样（`drawImage` 把一张 1600² 的图放大到 3300² 会慢两个数量级，实测过），
     * 也不用每帧造一个整屏径向渐变。 */
    var pressureSprite = bakeScreenGlow(vw, vh, box.cx, box.cy, box.w * 0.30,
      Math.hypot(vw, vh) * 0.75,
      [[0, C.haze, 0], [0.45, C.qi, 0.55], [1, C.qiLo, 1]]);
    /* 吞没那一潭的底色（线性渐变 + 中心压暗）：烘一张**按块尺寸**的小贴图，每帧只贴两次。 */
    var voidSprite = bakeVoidSprite(box, k, dpr);

    /* -------------------------------------------------- 雾团布点 ----
     * 每条边 `puffsPerSide` 个：出生点 = 块边（略往外 6px），目标 = 块心附近的一个偏心点。
     * `layers` 决定它画在哪一档（深 → 浅），`wet` 决定用不用带水线的那张。
     */
    var puffs = [];
    var r0 = rng(7717);
    (function () {
      var sides = 4;
      var per = PARAMS.puffsPerSide;
      for (var s = 0; s < sides; s++) {
        for (var i = 0; i < per; i++) {
          var u = (s + (i + 0.5) / per) / sides;
          var p = edgePoint(box, u);
          var surge = PARAMS.surge[Math.min(PARAMS.surge.length - 1, Math.floor(r0() * PARAMS.surge.length))];
          /* 出生顺着这条边摊开：一潮从一边爬过去，不是整圈同时亮 */
          var wave = (i / per) * 0.55;
          var inward = 0.30 + 0.62 * Math.pow(r0(), 0.7);
          puffs.push({
            bx: p.x + p.nx * 8 * k,
            by: p.y + p.ny * 8 * k,
            tx: box.cx + (p.x - box.cx) * (1 - inward) + (r0() - 0.5) * box.w * 0.30,
            ty: box.cy + (p.y - box.cy) * (1 - inward) + (r0() - 0.5) * box.h * 0.30,
            edgeX: p.nx, edgeY: p.ny,
            born: PARAMS.mistAt + surge + wave * 0.30 + r0() * 0.20,
            life: 1.5 + r0() * 0.8,
            size: (150 + r0() * 250) * k,
            rot: r0() * TAU,
            spin: (r0() - 0.5) * 0.9,
            phase: r0() * TAU,
            lobe: 0.55 + r0() * 1.5,
            swell: 0.55 + r0() * 0.5,
            layer: r0(),
            wet: r0() < 0.55,
            climb: 0.7 + r0() * 0.8
          });
        }
      }
      /* 块心的一撮：吞没那一刻从中心补一层，免得中间透光 */
      for (var j = 0; j < PARAMS.puffsCore; j++) {
        puffs.push({
          bx: box.cx + (r0() - 0.5) * box.w * 0.7,
          by: box.cy + (r0() - 0.5) * box.h * 0.7,
          tx: box.cx + (r0() - 0.5) * box.w * 1.1,
          ty: box.cy + (r0() - 0.5) * box.h * 1.1,
          edgeX: 0, edgeY: 0,
          born: 0.55 + r0() * 1.15,
          life: 1.2 + r0() * 0.7,
          size: (180 + r0() * 240) * k,
          rot: r0() * TAU,
          spin: (r0() - 0.5) * 1.1,
          phase: r0() * TAU,
          lobe: 0.6 + r0() * 1.4,
          swell: 0.6 + r0() * 0.4,
          layer: r0() * 0.5,
          wet: r0() < 0.4,
          climb: 1
        });
      }
    })();

    /* -------------------------------------------------- 风痕 / 墨屑 ---- */
    var streaks = [];
    var debris = [];
    var rings = [];
    var r1 = rng(8801);
    (function () {
      var i;
      for (i = 0; i < PARAMS.streaks; i++) {
        streaks.push({
          a: r1() * TAU,
          born: PARAMS.burstAt + r1() * 1.90,
          life: 0.46 + r1() * 0.44,
          r0: (96 + r1() * 150) * k,
          len: (150 + r1() * 360) * k,
          bend: (r1() - 0.5) * 1.35,
          width: (1.3 + r1() * 2.8) * k,
          alpha: 0.14 + r1() * 0.26,
          qi: r1() < 0.45
        });
      }
      for (i = 0; i < PARAMS.debris; i++) {
        var ang = r1() * TAU;
        var sp = (420 + r1() * 1180) * k;
        debris.push({
          a: ang,
          v0: sp,
          born: PARAMS.burstAt + r1() * 0.20,
          size: (2.0 + r1() * 6.5) * k,
          spin: (r1() - 0.5) * 7,
          drag: 2.0 + r1() * 2.2,
          alpha: 0.30 + r1() * 0.50,
          qi: r1() < 0.35
        });
      }
      /* 五波环摊满这 2s：出生错开、每波自己走 1.0–1.3s ⇒ 冲击不会在 0.8s 就"没了"。
       * 越晚的一波越淡越宽（像风压一圈一圈追出去）。 */
      var ringDelay = [0.00, 0.24, 0.56, 0.94, 1.38];
      for (i = 0; i < PARAMS.rings; i++) {
        rings.push({
          born: PARAMS.burstAt + ringDelay[i],
          delay: ringDelay[i],
          width: (66 - i * 9.0) * k,
          maxR: box.reach * (1.02 + i * 0.10),
          span: 0.95 + i * 0.09,
          alpha: 0.82 - i * 0.11,
          gaps: 4 + i * 2
        });
      }
    })();

    /* ---------------------------------------------------- 墨梅布点 ----
     * 两波：第一波随爆发甩出（0–0.55s），第二波在冲击中段补（0.9–1.8s，从边缘往内飘）。
     * `near` 越大 = 越大、越快、越亮，画得越晚（压在最上面）。
     */
    var petals = [];
    var r2 = rng(5501);
    (function () {
      var total = PARAMS.petals + PARAMS.blossoms;
      for (var i = 0; i < total; i++) {
        var half = i < PARAMS.petals;
        var second = i % 5 === 0;
        var near = Math.pow(r2(), 1.55);
        var ang = r2() * TAU;
        var petalKind = r2() < 0.34 ? 1 : 0;
        petals.push({
          sprite: half
            ? (petalKind ? petalQi[i % petalQi.length] : petalInk[i % petalInk.length])
            : (petalKind ? blossomQi[0] : blossomInk[i % blossomInk.length]),
          near: near,
          a: ang,
          born: PARAMS.burstAt + (second ? 0.85 + r2() * 1.0 : r2() * 0.55),
          v0: ((second ? 150 : 480) + r2() * (second ? 420 : 1250)) * k * (0.6 + near * 0.8),
          size: (half ? 22 + r2() * 26 : 44 + r2() * 52) * k * (0.70 + near * 0.75),
          rot0: r2() * TAU,
          spin: (r2() - 0.5) * (half ? 3.6 : 1.9),
          drag: 1.15 + r2() * 1.05,
          sway: (6 + r2() * 22) * k,
          swayW: 0.9 + r2() * 1.7,
          swayP: r2() * TAU,
          curl: (r2() - 0.5) * 0.9,
          fadeAt: r2() * 0.85,
          alpha: 0.26 + r2() * 0.36
        });
      }
      /* 画序固定：远（小 / 慢）在前，近（大 / 快）在后 —— 每帧不排序。 */
      petals.sort(function (p, q) { return p.near - q.near; });
    })();

    /* ------------------------------------------------------ 主循环 ---- */
    var SPEED = clock.speed;
    var DUR = clock.seconds;

    function draw(seconds) {
      var raw = clamp(Number(seconds) || 0, 0, DUR);
      var t = raw * SPEED;                 /* 素材秒：所有节拍都写在这一轴上 */
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      c.clearRect(0, 0, vw, vh);
      c.globalCompositeOperation = "source-over";
      c.globalAlpha = 1;

      if (paper) c.drawImage(paper, 0, 0, vw, vh);
      if (cardSprite) c.drawImage(cardSprite, cardSprite.__x, cardSprite.__y, cardSprite.__w, cardSprite.__h);

      /* 震屏：只有爆发之后 0.42s，而且只动这一层的内容（牌桌本身不动）。 */
      var shakeX = 0, shakeY = 0;
      if (t >= PARAMS.burstAt) {
        var age = t - PARAMS.burstAt;
        var amp = PARAMS.shake * k * Math.exp(-age * 7.5);
        if (amp > 0.2) {
          shakeX = Math.sin(age * 61.0) * amp;
          shakeY = Math.cos(age * 47.0) * amp * 0.72;
        }
      }
      c.save();
      c.translate(shakeX, shakeY);

      drawEdgeRim(t);
      drawMist(t);
      drawSwallowFill(t);
      if (t >= PARAMS.suspendAt) drawSwallowGlow(t);
      if (t >= PARAMS.burstAt) {
        drawShock(t);
        drawImpactFrames(t);
        drawWindStreaks(t);
        drawDebris(t);
        drawPetals(t);
        drawPressure(t);
      }
      c.restore();

      /* 收尾：最后 0.35s 整体压一次淡，避免"啪"一下消失 */
      var tail = ss(DUR - 0.35, DUR, raw);
      if (tail > 0.001) {
        /* 收尾用 `destination-out` 整体擦掉（颜色不参与运算，`fillStyle` 只是占位）。 */
        c.globalAlpha = tail;
        c.fillStyle = "#000";
        c.globalCompositeOperation = "destination-out";
        c.fillRect(0, 0, vw, vh);
        c.globalCompositeOperation = "source-over";
        c.globalAlpha = 1;
      }
    }

    /* ---------------------------------------------------------- 雾 ---- */
    function drawMist(t) {
      /* 停顿：吞没之后雾的动作压到 12%，`burstAt` 一到又放开（冲击把它们吹开） */
      var beat = t;
      if (t > PARAMS.suspendAt) {
        beat = PARAMS.suspendAt + (Math.min(t, PARAMS.burstAt) - PARAMS.suspendAt) * 0.12;
        if (t > PARAMS.burstAt) beat = PARAMS.suspendAt + (t - PARAMS.burstAt) * 1.25;
      }
      /* 吞没程度的整体读数：0 → 1（2.0s 到顶），停顿里恒为 1 */
      var filled = ss(PARAMS.mistAt + 0.15, PARAMS.swallowAt, beat);
      /* 爆发之后：雾被风压往外推、迅速变淡（0.75s 干净） */
      var blow = t > PARAMS.burstAt ? ss(PARAMS.burstAt, PARAMS.burstAt + 0.75, t) : 0;
      var breath = 1 + 0.03 * Math.sin(beat * 2.4);
      for (var i = 0; i < puffs.length; i++) {
        var p = puffs[i];
        var age = beat - p.born;
        if (age <= 0) continue;
        var u = clamp(age / p.life, 0, 1);
        /* 从块边爬向块心：前段慢、后段快（墨先"咬"住再铺开） */
        var climb = easeIn(clamp(age / (p.life * 0.92), 0, 1)) * p.climb;
        var outX = p.bx + (p.tx - p.bx) * climb;
        var outY = p.by + (p.ty - p.by) * climb;
        /* 翻腾：沿块边法向的呼吸 + 切向的游走，两个不同频率的 sin 叠 */
        var wob = Math.sin(age * 1.7 + p.phase) * p.lobe * 16 * k;
        var wob2 = Math.cos(age * 1.13 + p.phase * 1.7) * p.lobe * 12 * k;
        /* 沿边法向呼吸（`wob`）、沿边切向游走（另一个频率的 `wob2`）：竖边的牌两边都按法向
         * 呼吸、上下游走；横边反过来；块心的那几团两轴各走各的。 */
        var px = outX + (p.edgeX !== 0 ? p.edgeX * wob : wob);
        var py = outY + (p.edgeY !== 0 ? p.edgeY * wob : wob2);
        /* 被冲击吹开：沿"块心 → 自己"的方向往外推 */
        if (blow > 0) {
          var dx = px - box.cx, dy = py - box.cy;
          var dist = Math.sqrt(dx * dx + dy * dy) || 1;
          var push = blow * blow * (320 + 260 * p.layer) * k;
          px += dx / dist * push;
          py += dy / dist * push;
        }
        var size = p.size * p.swell * (0.42 + 0.58 * easeOut(clamp(age / p.life, 0, 1))) * breath;
        /* 画布外的不画（`drawImage` 被裁掉的那部分照样要采样/合成）：雾团半径按最大层算 */
        if (px + size * 1.5 < 0 || px - size * 1.5 > vw || py + size * 1.5 < 0 || py - size * 1.5 > vh) continue;
        /* 透明度：出生 0.22s 渐入；`filled` 低的时候整圈都薄，越高越实 */
        var a = ss(0, 0.24, age) * (0.09 + 0.52 * filled) * (1 - ss(0.72, 1, u) * 0.45);
        a *= 1 - blow * 0.95;
        if (a <= 0.004) continue;
        drawPuffLayer(p, px, py, size, a, age);
      }
    }

    function drawPuffLayer(p, px, py, size, alpha, age) {
      c.save();
      c.translate(px, py);
      c.rotate(p.rot + p.spin * age);
      /* 出生那 0.9s：雾**贴着边**摊成一条（沿边那一轴拉长、法向压扁），然后才团起来。
       * 少了这一步，早期的雾是"凭空出现的一团"，看不出它是从块边长出来的。 */
      var ea = easeOut(clamp(age / 0.9, 0, 1));
      var sx = 1, sy = 1;
      if (p.edgeX !== 0) { sx = 0.70 + 0.30 * ea; sy = 1.45 - 0.45 * ea; }
      else if (p.edgeY !== 0) { sx = 1.45 - 0.45 * ea; sy = 0.70 + 0.30 * ea; }
      c.scale(sx, sy);
      c.globalAlpha = alpha;
      /* 三层：深（湿墨的水线）→ 主体（紫）→ 浅（透光）。同一位置叠出来才像墨。 */
      if (p.layer < 0.45) c.drawImage(p.wet ? puffDeep[0] : puffDeep[1], -size / 2, -size / 2, size, size);
      else c.drawImage(p.wet ? puffQi[0] : puffQi[1], -size / 2, -size / 2, size, size);
      if (p.layer > 0.66) {
        var rim = size * 0.72;
        c.globalAlpha = alpha * 0.45;
        c.drawImage(puffHaze[0], -rim / 2, -rim / 2, rim, rim);
      }
      c.restore();
    }

    /** 起雾的前奏：块边先亮起一圈紫（0 → 0.45s 起，吞没之后交给 `drawSwallowGlow`）。
     *
     * 用户口径「首先从武将块的边缘产生紫色迷雾」——雾是从**边**上长出来的，所以边必须先
     * 有反应；只在块外画一层洇开的紫，不描死边（描死边会像 UI 选中框）。
     */
    function drawEdgeRim(t) {
      var a = ss(0.00, 0.45, t);
      if (t > 1.30) a *= 1 - ss(1.30, 2.05, t);
      if (a <= 0.004) return;
      c.save();
      c.globalAlpha = a * 0.55;
      c.drawImage(rimSprite, rimSprite.__x, rimSprite.__y, rimSprite.__w, rimSprite.__h);
      c.restore();
    }

    /** 吞没：块的位置被雾**填满**——矩形内是一潭翻腾的紫雾，牌面彻底读不到。
     *
     * 这是「彻底吞没」那一拍的实体：外圈的雾团再怎么厚，纸牌的字缝里也会透光；只有
     * 把矩形本身糊住，停顿那 0.34s 才真的"静得下来"。矩形裁切（`clip`）让雾**停**在
     * 牌边上——雾是包住这块牌的，不是铺满整桌的。爆发一到它被风压撕开（0.45s 淡干净）。
     */
    function drawSwallowFill(t) {
      var a = ss(1.46, PARAMS.swallowAt, t);
      if (t > PARAMS.burstAt) a *= 1 - ss(PARAMS.burstAt, PARAMS.burstAt + 0.45, t);
      if (a <= 0.004) return;
      /* 停顿里雾几乎不动（与 `drawMist` 同一条 `beat` 口径） */
      var beat = t;
      if (t > PARAMS.suspendAt) {
        beat = PARAMS.suspendAt + (Math.min(t, PARAMS.burstAt) - PARAMS.suspendAt) * 0.12;
        if (t > PARAMS.burstAt) beat = PARAMS.suspendAt + (t - PARAMS.burstAt) * 1.25;
      }
      var pad = 8 * k;
      var rx = box.x - pad, ry = box.y - pad, rw = box.w + pad * 2, rh = box.h + pad * 2;
      c.save();
      roundRect(c, rx, ry, rw, rh, 15 * k);
      c.clip();
      /* 底：紫黑一潭（`a` 到顶时牌面几乎全黑，只剩一点点紫在动）。贴图**画两遍**：
       * 一遍 0.92 只压到"看得见一点字"，两遍叠起来才真的吞干净（单遍再怎么调都漏）。 */
      for (var pass = 0; pass < 2; pass++) {
        c.globalAlpha = a * 0.92;
        c.drawImage(voidSprite, voidSprite.__x, voidSprite.__y, voidSprite.__w, voidSprite.__h);
      }
      /* 雾心：7 团大雾在矩形里慢慢打转（翻腾感的来源） */
      for (var i = 0; i < 7; i++) {
        var t2 = beat * 0.30 + i * 1.31;
        var px = rx + rw * (0.5 + 0.34 * Math.cos(t2));
        var py = ry + rh * (0.5 + 0.32 * Math.sin(t2 * 0.83 + i));
        var size = rh * (0.72 + 0.20 * Math.sin(t2 * 1.7 + i));
        c.globalAlpha = a * (0.46 + 0.18 * Math.sin(t2 * 1.3));
        c.drawImage(i % 2 ? puffQi[0] : puffDeep[0], px - size / 2, py - size / 2, size, size);
      }
      c.restore();
    }

    /** 吞没那一刻：块边一圈"透光的紫边"（**软**的——向外洇开的雾光，不是描边）。 */
    function drawSwallowGlow(t) {
      var a = ss(PARAMS.swallowAt - 0.30, PARAMS.swallowAt + 0.10, t);
      if (t > PARAMS.burstAt) a *= 1 - ss(PARAMS.burstAt, PARAMS.burstAt + 0.30, t);
      if (a <= 0.004) return;
      c.save();
      c.globalAlpha = a * 0.75;
      c.drawImage(glowSprite, glowSprite.__x, glowSprite.__y, glowSprite.__w, glowSprite.__h);
      /* 一条极淡的亮边：只在块边正上方，宽度 1.2px */
      c.globalAlpha = a * 0.35;
      c.strokeStyle = "rgba(" + C.glow + ",0.95)";
      c.lineWidth = 1.2 * k;
      roundRect(c, box.x, box.y, box.w, box.h, 12 * k);
      c.stroke();
      c.restore();
    }

    /* -------------------------------------------------- 冲击帧 ---- */
    function drawImpactFrames(t) {
      var age = t - PARAMS.burstAt;
      var frameLen = PARAMS.impactFrame;
      if (age < 0 || age >= frameLen * PARAMS.impactFrames) return;
      var idx = Math.floor(age / frameLen);
      var local = (age - idx * frameLen) / frameLen;   /* 0..1，同一格内的微推进 */
      var cx = box.cx, cy = box.cy;
      if (idx === 0) {
        /* 第一格：白热 + 墨色放射尖刺（"风压把人拍懵"的那一下） */
        c.save();
        c.globalAlpha = 0.92 - local * 0.16;
        c.fillStyle = C.hot;
        c.fillRect(0, 0, vw, vh);
        c.globalAlpha = 0.85;
        for (var i = 0; i < 26; i++) {
          var a = (i / 26) * TAU + 0.13;
          var w = (i % 2 ? 0.052 : 0.022);
          c.beginPath();
          c.moveTo(cx, cy);
          c.lineTo(cx + Math.cos(a - w) * box.reach * 1.5, cy + Math.sin(a - w) * box.reach * 1.5);
          c.lineTo(cx + Math.cos(a + w) * box.reach * 1.5, cy + Math.sin(a + w) * box.reach * 1.5);
          c.closePath();
          c.fillStyle = "rgba(" + C.qiLo + ",0.80)";
          c.fill();
        }
        c.restore();
      } else if (idx === 1) {
        /* 第二格：反相——紫黑底 + 白线（冲击帧的经典反相格） */
        c.save();
        c.globalAlpha = 0.80;
        c.fillStyle = "rgba(" + C.qiLo + ",0.92)";
        c.fillRect(0, 0, vw, vh);
        c.globalAlpha = 0.95;
        c.strokeStyle = C.hot;
        c.lineWidth = 3.2 * k;
        for (var j = 0; j < 54; j++) {
          var ja = (j / 54) * TAU + local * 0.06;
          var r0 = box.reach * (0.10 + 0.05 * (j % 3));
          var r1 = box.reach * (0.55 + 0.55 * ((j * 37) % 11) / 11);
          c.beginPath();
          c.moveTo(cx + Math.cos(ja) * r0, cy + Math.sin(ja) * r0);
          c.lineTo(cx + Math.cos(ja) * r1, cy + Math.sin(ja) * r1);
          c.stroke();
        }
        c.globalAlpha = 0.75;
        c.lineWidth = 10 * k;
        c.beginPath();
        c.arc(cx, cy, box.reach * (0.30 + local * 0.16), 0, TAU);
        c.stroke();
        c.restore();
      } else {
        /* 第三格：白线留残影 + 紫压回纸色，收进常规冲击 */
        c.save();
        c.globalAlpha = (1 - local) * 0.45;
        c.fillStyle = "rgba(" + C.haze + ",0.85)";
        c.fillRect(0, 0, vw, vh);
        c.globalAlpha = (1 - local) * 0.85;
        c.strokeStyle = C.hot;
        c.lineWidth = 2.0 * k;
        for (var m = 0; m < 34; m++) {
          var ma = (m / 34) * TAU + 0.2;
          c.beginPath();
          c.moveTo(cx + Math.cos(ma) * box.reach * 0.34, cy + Math.sin(ma) * box.reach * 0.34);
          c.lineTo(cx + Math.cos(ma) * box.reach * 1.15, cy + Math.sin(ma) * box.reach * 1.15);
          c.stroke();
        }
        c.restore();
      }
    }

    /* ------------------------------------------------ 冲击环 / 压力 ---- */
    function drawShock(t) {
      var age = t - PARAMS.burstAt;
      if (age < 0) return;
      var over = clamp((t - PARAMS.shockEndAt) / 0.55, 0, 1);  /* 收尾 0.55s 内淡干净 */
      var cx = box.cx, cy = box.cy;
      c.save();
      for (var i = 0; i < rings.length; i++) {
        var ring = rings[i];
        var ra = age - ring.delay;
        if (ra < 0) continue;
        var u = clamp(ra / ring.span, 0, 1);
        var radius = easeOut(u) * ring.maxR;
        if (radius < 2) continue;
        var alpha = ring.alpha * (1 - ss(0.55, 1, u)) * (1 - over);
        if (alpha <= 0.004) continue;
        var lw = ring.width * (1 - 0.78 * u);
        /* 一圈分成 15 段**笔触**：每段宽度沿弧自身再起伏一次（起笔粗、收笔细），圆头相接
         * ⇒ 像一笔扫出来的环，而不是等宽的虚线（等宽虚线读起来像"加载转圈"）。 */
        var segs = 19;
        var step = TAU / segs;
        for (var sgs = 0; sgs < segs; sgs++) {
          var seed = Math.sin((sgs * 12.9898 + i * 78.233) * 1.7) * 43758.5453;
          var frag = seed - Math.floor(seed);
          var a0 = sgs * step + u * 0.12 + frag * 0.05;
          var a1 = a0 + step * (0.82 + 0.30 * frag);         /* 相邻段略有重叠 */
          var mid = (a0 + a1) / 2;
          /* 笔压：段首粗、段尾细（画一条两段圆弧拼出来的"锥形笔触"） */
          c.lineCap = "round";
          /* 先一支**宽而淡**的晕（风压把空气挤出褶皱的那层），再压一支窄的芯 */
          c.globalAlpha = alpha * (0.10 + 0.16 * frag);
          c.strokeStyle = "rgba(" + C.haze + ",0.95)";
          c.lineWidth = lw * (1.5 + 1.4 * frag);
          c.beginPath();
          c.arc(cx, cy, radius, a0, a1);
          c.stroke();
          c.globalAlpha = alpha * (0.32 + 0.55 * frag);
          c.strokeStyle = "rgba(" + (i === 0 ? C.glow : C.haze) + ",0.95)";
          c.lineWidth = lw * (0.45 + 0.85 * frag);
          c.beginPath();
          c.arc(cx, cy, radius + lw * 0.10 * (frag - 0.5), a0, mid);
          c.stroke();
          c.lineWidth = lw * (0.30 + 0.55 * frag);
          c.beginPath();
          c.arc(cx, cy, radius + lw * 0.28 * (frag - 0.5), mid, a1);
          c.stroke();
        }
        /* 环的"墨芯"：一条更细更深的线压在中间，冲击才不飘；只在前 60% 出现 */
        c.globalAlpha = alpha * 0.26 * (1 - ss(0.5, 1, u));
        c.strokeStyle = "rgba(" + C.qi + ",0.95)";
        c.lineWidth = Math.max(1, lw * 0.20);
        c.beginPath();
        c.arc(cx, cy, radius, 0, TAU);
        c.stroke();
      }
      c.restore();
    }

    /** 全屏压力：以块心为心的紫色径向洗 + 四边压暗，冲击期间鼓三次。 */
    function drawPressure(t) {
      var age = t - PARAMS.burstAt;
      if (age < 0 || t > PARAMS.shockEndAt + 0.6) return;
      var over = clamp((t - PARAMS.shockEndAt) / 0.6, 0, 1);
      var pulse = 0.5 + 0.5 * Math.sin(age * 5.2);
      var a = (0.16 + 0.10 * pulse) * (1 - over);
      if (a <= 0.004) return;
      c.save();
      c.globalAlpha = a;
      c.drawImage(pressureSprite, 0, 0, vw, vh);
      c.restore();
    }

    /* ---------------------------------------------------- 风痕 ---- */
    function drawWindStreaks(t) {
      var cx = box.cx, cy = box.cy;
      c.save();
      c.lineCap = "round";
      for (var i = 0; i < streaks.length; i++) {
        var s = streaks[i];
        var age = t - s.born;
        if (age < 0 || age > s.life) continue;
        var u = age / s.life;
        var alpha = s.alpha * (1 - u) * (1 - u);
        if (alpha <= 0.004) continue;
        var r0 = s.r0 + easeOut(u) * 260 * k;
        var r1 = r0 + s.len * (0.55 + 0.55 * easeOut(u));
        var a0 = s.a + s.bend * 0.10;
        var a1 = s.a + s.bend * 0.10 - s.bend * 0.32 * easeOut(u);
        var midA = (a0 + a1) / 2 + s.bend * 0.30;
        var x0 = cx + Math.cos(a0) * r0, y0 = cy + Math.sin(a0) * r0;
        var mx = cx + Math.cos(midA) * (r0 + r1) / 2, my = cy + Math.sin(midA) * (r0 + r1) / 2;
        var x1 = cx + Math.cos(a1) * r1, y1 = cy + Math.sin(a1) * r1;
        /* 锥形：用一条**收窄的四边形**画（两端各取弧的法向），比等粗的线更像"风"。
         * 三遍由宽到窄叠出来 = 糊边 + 芯，省掉 shadowBlur。 */
        var nx = -Math.sin(a0), ny = Math.cos(a0);
        var taper = s.width * (1 - u * 0.55);
        c.fillStyle = s.qi ? "rgba(" + C.qi + ",0.95)" : "rgba(28,26,23,0.85)";
        for (var pass = 0; pass < 2; pass++) {
          var wmul = pass === 0 ? 2.4 : 1.0;
          var amul = pass === 0 ? 0.30 : 1.0;
          c.globalAlpha = alpha * amul;
          c.beginPath();
          c.moveTo(x0 + nx * taper * wmul, y0 + ny * taper * wmul);
          c.quadraticCurveTo(mx + nx * taper * wmul * 0.6, my + ny * taper * wmul * 0.6,
            x1, y1);
          c.quadraticCurveTo(mx - nx * taper * wmul * 0.6, my - ny * taper * wmul * 0.6,
            x0 - nx * taper * wmul, y0 - ny * taper * wmul);
          c.closePath();
          c.fill();
        }
      }
      c.restore();
    }

    /* ---------------------------------------------------- 墨屑 ---- */
    function drawDebris(t) {
      var cx = box.cx, cy = box.cy;
      c.save();
      for (var i = 0; i < debris.length; i++) {
        var d = debris[i];
        var age = t - d.born;
        if (age < 0) continue;
        var r = (d.v0 / d.drag) * (1 - Math.exp(-d.drag * age));
        if (r > box.reach * 1.4) continue;
        if (Math.abs(Math.cos(d.a)) * r > vw * 0.75 || Math.abs(Math.sin(d.a)) * r > vh * 0.75) continue;
        var fade = 1 - ss(0.55, 1.35, age);
        if (fade <= 0.004) continue;
        var x = cx + Math.cos(d.a) * r;
        var y = cy + Math.sin(d.a) * r + 18 * k * age * age;
        c.globalAlpha = d.alpha * fade;
        c.fillStyle = d.qi ? "rgba(" + C.qi + ",0.9)" : "rgba(28,26,23,0.85)";
        c.save();
        c.translate(x, y);
        c.rotate(d.a + d.spin * age);
        c.beginPath();
        c.ellipse(0, 0, d.size * 1.7, d.size * 0.72, 0, 0, TAU);
        c.fill();
        c.restore();
      }
      c.restore();
    }

    /* ---------------------------------------------------- 墨梅 ---- */
    function drawPetals(t) {
      var cx = box.cx, cy = box.cy;
      /* 减速点：冲击结束（shockEndAt）之后阻力加倍、开始飘零 */
      var settle = PARAMS.shockEndAt;
      c.save();
      for (var i = 0; i < petals.length; i++) {
        var p = petals[i];
        var age = t - p.born;
        if (age < 0) continue;
        var life = PARAMS.duration - p.born;
        var u = age / life;
        /* 径向位移的闭式解：指数阻力下 r(τ) = (v0/drag)(1 - e^{-drag τ})；
         * 过了减速点再按第二段阻力接上去（两段都写成闭式，`draw(t)` 才是纯函数）。 */
        var r;
        var settleAge = settle - p.born;
        if (age <= settleAge) {
          r = (p.v0 / p.drag) * (1 - Math.exp(-p.drag * age));
        } else {
          var rEnd = (p.v0 / p.drag) * (1 - Math.exp(-p.drag * settleAge));
          var vEnd = p.v0 * Math.exp(-p.drag * settleAge);
          var drag2 = p.drag * 2.6;
          r = rEnd + (vEnd / drag2) * (1 - Math.exp(-drag2 * (age - settleAge)));
        }
        var ang = p.a + p.curl * (1 - Math.exp(-age * 0.55));
        var x = cx + Math.cos(ang) * r;
        var y = cy + Math.sin(ang) * r;
        /* 飘：切向摆动 + 减速点之后的落（重力） */
        x += Math.cos(p.swayP + age * p.swayW) * p.sway;
        y += Math.sin(p.swayP + age * p.swayW * 0.8) * p.sway * 0.8;
        if (age > settleAge) {
          var fall = age - settleAge;
          y += 68 * k * fall * fall * 0.5;
        }
        /* 淡出：整体淡 + 每片自己错开一点点（不然是"整屏一起关灯"） */
        var out = ss(PARAMS.petalFadeAt + p.fadeAt * 0.35, PARAMS.duration - 0.05, t);
        var alpha = p.alpha * ss(0, 0.09, age) * (1 - out);
        if (alpha <= 0.005) continue;
        var rot = p.rot0 + p.spin * age * (age > settleAge ? 0.45 : 1);
        var size = p.size * (0.82 + 0.18 * Math.min(1, age / 0.35));
        var half = size * 0.75;
        if (x + half < 0 || x - half > vw || y + half < 0 || y - half > vh) continue;
        c.globalAlpha = alpha;
        c.save();
        c.translate(x, y);
        c.rotate(rot);
        /* 侧面翻转：用横轴缩放模拟花瓣在风里翻面（cos 过 0 时薄成一条线） */
        var flip = Math.cos(rot * 1.7 + p.swayP);
        c.scale(1, clamp(Math.abs(flip) * 0.9 + 0.14, 0.14, 1));
        c.drawImage(p.sprite, -size / 2, -size / 2, size, size);
        c.restore();
      }
      c.restore();
    }

    return {
      draw: draw,
      duration: DUR,
      speed: SPEED,
      timing: clock,
      size: { w: vw, h: vh },
      stage: box
    };
  }

  /* ================================================================
   * 常驻魔气（幽思境开启之后挂到退境为止）
   *
   * 不是一次性演出：**无限循环**，`draw(seconds)` 的 `seconds` 是"挂上之后的秒数"，
   * 内部取模。它只画屏幕四边 —— 中间必须留空，牌桌上的牌与按钮要照常读得清。
   *
   * 组成：四条边的紫雾带（外浓内淡）→ 从边缘往里爬的魔气须（8–16 条）→ 四角加浓 →
   * 全局呼吸（8s 一个周期）。
   * ============================================================== */
  function createVeil(canvas, opts) {
    opts = opts || {};
    var view = viewSize(opts.view);
    var vw = view.w, vh = view.h;
    var dpr = Number(opts.dpr) > 0 ? Number(opts.dpr) : 1;
    var k = Math.min(vw / W, vh / H);
    var period = 12.0;

    canvas.width = Math.max(1, Math.round(vw * dpr));
    canvas.height = Math.max(1, Math.round(vh * dpr));
    var c = canvas.getContext("2d");

    var puffQi = [bakePuff(C.qi, 6101, 300, dpr, 0.7), bakePuff(C.qiLo, 6102, 300, dpr, 0.5)];
    var puffHaze = bakePuff(C.haze, 6202, 300, dpr, 0.0);

    /* 边雾：每条边一排雾团，位置在屏幕外一点，只露内侧的一半。 */
    var band = [];
    var r = rng(9301);
    (function () {
      var edges = [
        { x: 0, y: 0, dx: 1, dy: 0, len: vw },
        { x: 0, y: vh, dx: 1, dy: 0, len: vw },
        { x: 0, y: 0, dx: 0, dy: 1, len: vh },
        { x: vw, y: 0, dx: 0, dy: 1, len: vh }
      ];
      for (var e = 0; e < edges.length; e++) {
        var ed = edges[e];
        var n = Math.round(ed.len / (120 * k)) + 4;
        for (var i = 0; i < n; i++) {
          band.push({
            ex: ed.x, ey: ed.y, dx: ed.dx, dy: ed.dy,
            u: (i + 0.35 * r()) / n,
            off: (10 + r() * 92) * k,
            size: (210 + r() * 250) * k,
            phase: r() * TAU,
            speed: 0.10 + r() * 0.26,
            alpha: 0.16 + r() * 0.20,
            vertical: ed.dx === 0
          });
        }
      }
    })();

    /* 魔气须：从四边往里爬的细长曲线（干笔 + 一点紫），每隔一段换一批。 */
    var wisps = [];
    var rw = rng(9601);
    (function () {
      var edges = 4;
      for (var i = 0; i < 22; i++) {
        var side = Math.floor(rw() * edges);
        var t0 = rw();
        var base;
        if (side === 0) base = { x: t0 * vw, y: 0, nx: 0, ny: 1 };
        else if (side === 1) base = { x: t0 * vw, y: vh, nx: 0, ny: -1 };
        else if (side === 2) base = { x: 0, y: t0 * vh, nx: 1, ny: 0 };
        else base = { x: vw, y: t0 * vh, nx: -1, ny: 0 };
        wisps.push({
          x: base.x, y: base.y, nx: base.nx, ny: base.ny,
          len: (46 + rw() * 150) * k,
          reach: (70 + rw() * 190) * k,
          phase: rw() * TAU,
          speed: 0.22 + rw() * 0.4,
          sway: (8 + rw() * 26) * k,
          alpha: 0.20 + rw() * 0.30,
          width: (1.6 + rw() * 3.6) * k
        });
      }
    })();

    function draw(seconds) {
      var t = ((Number(seconds) || 0) % period + period) % period;
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      c.clearRect(0, 0, vw, vh);
      c.globalCompositeOperation = "source-over";
      var breath = 0.72 + 0.28 * (0.5 + 0.5 * Math.sin((t / period) * TAU - Math.PI / 2));

      /* 四条边的底色带：外浓内淡，保证"屏幕边缘"这一圈一直有色 */
      c.save();
      var depth = 118 * k;
      var sides = [
        { gx0: 0, gy0: 0, gx1: 0, gy1: depth },
        { gx0: 0, gy0: vh, gx1: 0, gy1: vh - depth },
        { gx0: 0, gy0: 0, gx1: depth, gy1: 0 },
        { gx0: vw, gy0: 0, gx1: vw - depth, gy1: 0 }
      ];
      for (var s = 0; s < sides.length; s++) {
        var sg = sides[s];
        var g = c.createLinearGradient(sg.gx0, sg.gy0, sg.gx1, sg.gy1);
        g.addColorStop(0, "rgba(" + C.qiLo + "," + (0.30 * breath).toFixed(3) + ")");
        g.addColorStop(0.45, "rgba(" + C.qi + "," + (0.13 * breath).toFixed(3) + ")");
        g.addColorStop(1, "rgba(" + C.haze + ",0)");
        c.fillStyle = g;
        c.fillRect(0, 0, vw, vh);
      }
      c.restore();

      /* 边雾团：沿边缓慢漂移 */
      c.save();
      for (var i = 0; i < band.length; i++) {
        var b = band[i];
        var drift = Math.sin(t * b.speed * TAU / period * 3 + b.phase) * 46 * k;
        var x, y;
        if (b.vertical) {
          /* 左右两条边：贴边那一条由 `off` 决定往里探多深，沿边方向按 `u` 摊开 + 缓慢漂移 */
          x = b.ex + (b.ex === 0 ? 1 : -1) * b.off * 0.20;
          y = b.u * vh + drift * (b.ey === 0 ? 1 : -1) * 0.6;
        } else {
          x = b.u * vw + drift;
          y = b.ey + (b.ey === 0 ? 1 : -1) * b.off * 0.20;
        }
        var size = b.size * (0.9 + 0.14 * Math.sin(t * 0.7 + b.phase));
        c.globalAlpha = b.alpha * breath;
        c.drawImage(puffQi[0], x - size / 2, y - size / 2, size, size);
        c.globalAlpha = b.alpha * breath * 0.5;
        c.drawImage(puffHaze, x - size * 0.34, y - size * 0.34, size * 0.68, size * 0.68);
      }
      c.restore();

      /* 魔气须：从边缘往里爬，长度与透明度随呼吸起伏 */
      c.save();
      c.lineCap = "round";
      for (var j = 0; j < wisps.length; j++) {
        var w = wisps[j];
        var grow = 0.55 + 0.45 * Math.sin(t * w.speed * 1.4 + w.phase);
        var len = w.len * (0.5 + 0.7 * grow);
        var reach = w.reach * (0.6 + 0.5 * grow);
        var sway = Math.sin(t * w.speed * 1.1 + w.phase * 1.7) * w.sway;
        var x0 = w.x + w.nx * 6 * k;
        var y0 = w.y + w.ny * 6 * k;
        var x1 = x0 + w.nx * len + (w.nx !== 0 ? 0 : sway);
        var y1 = y0 + w.ny * len + (w.ny !== 0 ? 0 : sway);
        var cx1 = x0 + w.nx * len * 0.55 + (w.nx === 0 ? sway * 1.5 : 0);
        var cy1 = y0 + w.ny * len * 0.55 + (w.ny === 0 ? sway * 1.5 : 0);
        /* 魔气须画两遍：先一支**宽而淡**的雾笔（化开的墨），再一支窄而深的芯。
         * 单画一根线就是"头发丝"，不叫魔气。 */
        c.globalAlpha = w.alpha * breath * 0.55;
        c.strokeStyle = "rgba(" + C.haze + ",0.95)";
        c.lineWidth = w.width * 4.2;
        c.beginPath();
        c.moveTo(x0, y0);
        c.quadraticCurveTo(cx1, cy1, x1, y1);
        c.stroke();
        c.globalAlpha = w.alpha * breath * 0.95;
        c.strokeStyle = "rgba(" + C.qi + ",0.95)";
        c.lineWidth = w.width;
        c.beginPath();
        c.moveTo(x0, y0);
        c.quadraticCurveTo(cx1, cy1, x1, y1);
        c.stroke();
        /* 须尖：一小团雾，让它"化开"而不是像一根线 */
        c.globalAlpha = w.alpha * breath * 0.70;
        var tipSize = reach * 0.62;
        c.drawImage(puffQi[1], x1 - tipSize / 2, y1 - tipSize / 2, tipSize, tipSize);
        c.globalAlpha = w.alpha * breath * 0.45;
        var tip2 = reach * 0.36;
        c.drawImage(puffHaze, x1 - tip2 / 2, y1 - tip2 / 2, tip2, tip2);
      }
      c.restore();

      /* 四角加浓：四角各压一团，屏幕边缘的"常驻"因此有轻重 */
      c.save();
      var cornerR = Math.max(vw, vh) * 0.30;
      var corners = [[0, 0], [vw, 0], [0, vh], [vw, vh]];
      for (var q = 0; q < corners.length; q++) {
        var gg = c.createRadialGradient(corners[q][0], corners[q][1], 0, corners[q][0], corners[q][1], cornerR);
        gg.addColorStop(0, "rgba(" + C.qiLo + "," + (0.22 * breath).toFixed(3) + ")");
        gg.addColorStop(0.55, "rgba(" + C.qi + "," + (0.09 * breath).toFixed(3) + ")");
        gg.addColorStop(1, "rgba(" + C.haze + ",0)");
        c.fillStyle = gg;
        c.fillRect(0, 0, vw, vh);
      }
      c.restore();
    }

    return { draw: draw, period: period, size: { w: vw, h: vh } };
  }

  global.SgsRealmFX = {
    create: create,
    createVeil: createVeil,
    PARAMS: PARAMS,
    DEFAULT_TIMING: DEFAULT_TIMING,
    TIMING_FIELDS: TIMING_FIELDS,
    TIMING_KEYS: TIMING_KEYS,
    gameTiming: gameTiming,
    colors: C
  };
})(typeof window !== "undefined" ? window : this);

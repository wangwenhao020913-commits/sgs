/* SGS 前端 · 伤害演出的**音效 UI**（票 06 落成、damage-fx 票 08 从 `effects.js` 抽出；
 * damage-fx-natures 票 01 改成**按属性模块**分声道池）：
 * 顶栏「♪」开关、一次性手势解锁、`localStorage` 记忆、模块化声道池、`?audiotest=1` 自检。
 *
 * 为什么单独一份：它不属于"动效层"，而且是**用户以后要自己调音色**的那一块——改音效时
 * 面对的是一个独立文件，不是 1400 行的 `effects.js`（音色表在 `sfx.js` / `sfx-thunder.js`
 * 顶部，仍是各自的唯一调音处）。
 *
 * 缝是**单向**的，只有四个调用点，全在 `damage-fx.js` 的伤害排播里（票 09 从 `effects.js`
 * 搬过去）：
 *
 *   startDamagePlay   → damageSfxStart(play)
 *   finishDamagePlay  → damageSfxStop(play)
 *   renderDamageFrame → damageSfxTick(play, seconds)
 *   clearDamageFx     → damageSfxStopAll()
 *
 * 本文件只接 `play` 对象（读 `play.nature` / `play.variant` / `play.fx.timing` /
 * `play.fx.timeline` / `play.slot` / `play.flash`），并且只收自己绑过的声道，**不读**伤害
 * 排播层的运行状态。反方向只读三个**纯读**口：`DAMAGE_FX_MAX_VARIANT`（档位号钳到 1..4）、
 * `damageFxCapFor(nature)`（声道池的**起始**长度 = 该属性在播上限，票 02 起按属性读
 * `anim.ini` 的并发表）与 `damageFxNatureKind(nature)`（属性归类）——三者都住在 `damage-fx.js`，
 * 都只读、都不反向驱动排播，且都在**调用时**才解析。
 *
 * 三条硬口径（票 06，逐字未改）：**缺省静音** / **对齐演出时钟** / **没有 `AudioContext`
 * 就静默降级**。下面这一段是它们各自的理由。
 */
"use strict";

/* ---------------------------------------------- 伤害音效（damage-fx 票 06） */

/* 浏览器规定：没有**真实用户手势**之前 `AudioContext` 处于 `suspended`——`new AudioContext()`
 * 不报错、但一点声音都没有。解锁因此必须发生在手势的**同一个 tick** 里（见 main.js:unlockAudio）。
 *
 * 三条硬口径：
 * 1. **缺省静音**：`localStorage['sgs.sfx']` 缺省 `'off'`，首次进来不主动出声；开关关着时
 *    连 `AudioContext` 都不建（零代价静音），用户点开顶栏「♪」那一下本身就是手势。
 * 2. **对齐时间轴**：`tick(t, v)` 的 `t` 是**演出自己的秒数**（与 `fx.draw(t)` 同一个数），
 *    三个 cue 时刻取该档的 `fx.timeline`（`anim.ini` 解算出来的那一份），不另起墙钟。
 * 3. **没有 `AudioContext` 就静默降级**：播放器的 `start()` 返回 false，画面照旧。
 *
 * **按模块分池**（票 01 起）：每条声道**绑死**一个音效模块（剑 = `SgsSfx`、雷 =
 * `SgsThunderSfx`、火 = `SgsFireSfx`），池子按模块分组——一条声道同时喂两个时钟会互相吞
 * cue，所以三族各有各的声道。池的**起始**长度 = 该属性的 cap（`damageFxCapFor`，票 02 起按
 * 属性读 `anim.ini`，1~8、缺省 3），开演时用 `play.slot` 取声道；槽号是跨家族的，超出池长时
 * **就地补建**（`damageSfxStart`）——旧口径在这里 `return null`，声音会静默丢掉。
 * 池**惰性建**：只有页面上加载了该模块、且用户点开「♪」时才建（不一次把三套都建出来）；
 * 三份脚本都在清单里之后，一次手势就是三族各 cap 条。
 */

/** 开关的持久化键与两个取值（票面 §做法 2：缺省 `'off'`）。 */
const DAMAGE_SFX_KEY = "sgs.sfx";
const DAMAGE_SFX_ON = "on";
const DAMAGE_SFX_OFF = "off";

/** 当前开关（启动时从 `localStorage` 读，缺省关）。 */
let damageSfxOn = false;

/** 一次性手势解锁是否已经发生过（`main.js` 的 `pointerdown` 只算一次）。 */
let damageSfxUnlocked = false;

/** 声道池：**按音效模块分组** `{SgsSfx: [{player, timeline, live}], SgsThunderSfx: [...]}`。
 *
 * `live` = 这个播放器真的建出了 `AudioContext`（`start()` 返回 true）；false 的声道此后
 * 不再喂 `tick`——没有 `AudioContext` 的浏览器上整套音效就是**不存在**，不报错。
 * 池子惰性建（`damageSfxEnsureModules`）：只有加载了该模块、且用户点开「♪」时才建。
 */
const damageSfxLanes = {};

/** 已经绑上声道的演出（`damageSfxStart` 记下、`damageSfxStop` 摘除）。
 *
 * 换局清场时 `damageSfxStopAll()` 收的是**这张表**，不去读伤害排播层的在播表
 * （`damagePlays` 是 `damage-fx.js` 的私有状态）——这条缝是单向的：伤害 → 音效。
 */
const damageSfxBound = new Set();

/** `localStorage` 在隐私模式 / 禁用 Cookie 的浏览器里**读一下就抛**；取不到就当没有记忆。 */
function damageSfxStore() {
  try {
    return window.localStorage || null;
  } catch (error) {
    return null;
  }
}

/** 记忆里的开关：**只有** `'on'` 算开；缺键 / 空串 / 别的值（含 `'off'`）一律静音。 */
function damageSfxRemembered() {
  const store = damageSfxStore();
  if (!store || typeof store.getItem !== "function") return false;
  try {
    return store.getItem(DAMAGE_SFX_KEY) === DAMAGE_SFX_ON;
  } catch (error) {
    return false;
  }
}

/** 写记忆（失败不抛：记不住不该让页面挂掉）。 */
function damageSfxRemember(on) {
  const store = damageSfxStore();
  if (!store || typeof store.setItem !== "function") return false;
  try {
    store.setItem(DAMAGE_SFX_KEY, on ? DAMAGE_SFX_ON : DAMAGE_SFX_OFF);
    return true;
  } catch (error) {
    return false;
  }
}

/** 顶栏「♪」的文案（票面 §做法 2 的措辞）：`♪ 音效 开` / `♪ 音效 关`。 */
function damageSfxButtonText(on) {
  return on ? "♪ 音效 开" : "♪ 音效 关";
}

/** 把开关状态刷到顶栏按钮上（文案 / `aria-pressed` / `.on` 三处一起变）。 */
function damageSfxSyncButton() {
  const button = $("btn-sfx");
  if (!button) return;
  button.textContent = damageSfxButtonText(damageSfxOn);
  button.setAttribute("aria-pressed", damageSfxOn ? "true" : "false");
  if (!button.classList) return;
  if (damageSfxOn) button.classList.add("on");
  else button.classList.remove("on");
}

/** 属性 → **音效引擎 + 它的画面模块**（声道池按模块分组；时间轴从画面模块的
 *  `gameTiming` 取）。这是音效这一侧唯一的查表处。
 *
 * 为什么不复用 `damageFxRendererFor`：画面模块名（`SgsThunderFX`）与音效模块名
 * （`SgsThunderSfx`）是两套全局名，映射只能在音效层说。属性归类仍走 `damageFxNatureKind`
 * （`damage-fx.js` 的单一判据，调用时解析）。
 */
const DAMAGE_SFX_ENGINES = {
  NORMAL: { key: "SgsSfx", fx: "SgsDamageFX" },
  THUNDER: { key: "SgsThunderSfx", fx: "SgsThunderFX" },
  FIRE: { key: "SgsFireSfx", fx: "SgsFireFX" },
};

function damageSfxEngineFor(nature) {
  const kind = typeof damageFxNatureKind === "function" ? damageFxNatureKind(nature) : "NORMAL";
  const spec = DAMAGE_SFX_ENGINES[kind] || DAMAGE_SFX_ENGINES.NORMAL;
  return {
    key: spec.key,
    nature: kind,
    sfx: window[spec.key] || null,
    fx: window[spec.fx] || null,
  };
}

/** 声道建出来时的占位时间轴：用**该画面的 1 点档**（每次开演都会按该档重写这些数）。
 *
 * 画面模块缺了（只加载了音效）⇒ 空表；`voice` 仍在每帧给档位，声音不会因此消失。
 */
function damageSfxBaseTimeline(fxApi) {
  const api = fxApi || null;
  if (api && typeof api.gameTiming === "function") return api.gameTiming(1).timeline;
  return (api && api.TIMELINE) || {};
}

/** 一条声道取一份**可变**的时间轴副本：`create()` 捕获的是对象引用，开演时原地改写。
 *
 * 逐键复制**画面时间轴上的全部数字**（不是一份手写名单）：三族的键本来就不同——剑读
 * `CHARGE / LAUNCH / IMPACT`，雷多 `SKY_AT / EXPLODE`（还有 `PRE_STRIKES` 那种数组），
 * 火还要 `COUNT` / `GAP` / `FLIGHT` / `LAST_IMPACT` / `BLAST` / `NUM_AT`（逐箭发声靠它们
 * 摊开）。手写名单每加一族就得改这里，而"哪个键有用"是各音效模块自己的事；**只收数字**，
 * 数组 / 字符串一律跳过（不靠 `Number()` 把 `[]` 变成 0）。
 */
function damageSfxTimeline(source) {
  const timeline = source || {};
  const out = {};
  for (const key of Object.keys(timeline)) {
    const value = timeline[key];
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    out[key] = value;
  }
  return out;
}

/** 给**一个**已加载的音效模块建声道池（惰性：没有该模块就一条都不建）。
 *
 * 起始池长 = 该属性的 cap（`damageFxCapFor`，票 02 起按属性读 `anim.ini` 的并发表，1~8）；
 * `need` 是调用点**至少要几条**——开演时槽号可能被别的家族顶高（槽是跨家族的唯一号，
 * 见 `damageFxSlot`），那时就按 `need` 补建（票 02 §4：不许再"槽位超出池长 ⇒ 静默无声"）。
 *
 * 每条声道持有一份**可变**的时间轴（`create()` 按引用读它），开演时把该档的 cue 时刻
 * 写进去——于是声道跨演出复用，也不需要在开演时新建 `AudioContext`。
 *
 * ⚠️ **初建**只能发生在**真实用户手势的同一个 tick** 里：iOS / Safari 在 `fetch` 回调、定时器、
 * `requestAnimationFrame` 里 resume 一律不生效（票面 §别踩的坑），声音会一直挂着不出。
 * 票 02 的**补建**（`damageSfxStart` 里槽位超出池长时）没有这个待遇——它是开演时调的。
 * 代价写在明处：新声道的 `AudioContext` 在 Safari 上可能要到**下一次手势**才真的出声
 * （`sfx.js` 是每声道一个 context；`sfx-thunder.js` 已是模块级共享）。这比"静默丢掉一声"
 * 好，而且补建只在**跨家族同场**（本族槽号被别的家族顶高）时才发生。
 * 没有 `AudioContext`（老浏览器 / 被策略禁用）时 `start()` 返回 false ⇒ 静默降级。
 */
function damageSfxEnsureLanes(engine, need) {
  if (!engine || !engine.sfx || typeof engine.sfx.create !== "function") return [];
  const key = engine.key;
  if (!damageSfxLanes[key]) damageSfxLanes[key] = [];
  const lanes = damageSfxLanes[key];
  // 池长只有 `damageFxCapFor` 一处真源（票 02：按属性读 anim.ini）。本文件排在
  // damage-fx.js 之后，加载次序由清单保证，不再在这里留第二个 3 做兜底。
  const cap = damageFxCapFor(engine.nature);
  const want = Math.max(cap, Math.round(Number(need) || 0));
  const base = damageSfxBaseTimeline(engine.fx);
  while (lanes.length < want) {
    const timeline = damageSfxTimeline(base);
    const player = engine.sfx.create(timeline);
    if (!player || typeof player.tick !== "function") break;
    const started = typeof player.start === "function" ? player.start() : false;
    lanes.push({ player, timeline, live: started === true });
  }
  damageSfxMute(!damageSfxOn);
  return lanes;
}

/** 给**页面上已经加载**的音效模块各建一套声道（剑 / 雷 / 火）。
 *
 * 为什么要全部建：`AudioContext` 必须在手势的同一个 tick 里 resume。若等到第一次伤害才建，
 * 那时距用户点开「♪」已经隔了很久（Safari 会再次挂起），雷电 / 火焰就永远不出声。这里只
 * 给 **存在的**模块建池——"三套"里缺谁就跳过谁，不会凭空建出 `SgsFireSfx`。
 * 返回真正出得了声的声道数。
 */
function damageSfxEnsureModules() {
  let live = 0;
  for (const kind of Object.keys(DAMAGE_SFX_ENGINES)) {
    const engine = damageSfxEngineFor(kind);
    if (!engine.sfx) continue;
    for (const lane of damageSfxEnsureLanes(engine)) {
      if (lane.live) live += 1;
    }
  }
  // chain-death-voices 票 01：铁索的**一路**排程器也在这一个手势 / 开关里建（同一个 tick）。
  chainSfxEnsure();
  // chain-death-voices 票 02：阵亡那一路同样在这一个手势里建（池长 1，惰性）。
  deathSfxEnsure();
  // mo-caozhi 票 02：魔境「幽思境」那一路（SgsRealmSfx）也在**同一个手势**里建（池长 1，
  // 惰性；模块缺件 / 没有 AudioContext ⇒ `null`，整套音效不存在的静默降级）。
  realmSfxEnsure();
  // ink-table-skin 票 03：技能墨字那一路也在**同一个手势**里建（Safari 只认真实手势）。
  skillInkSfxEnsure();
  // battle-letter-fx 票 01：战斗字效（开战 / 大捷 / 惜败）那一路也在**同一个手势**里建
  // （池长 1；模块缺件 / 没有 Audio ⇒ `null`，静默降级）。
  letterSfxEnsure();
  // vital-fx 票 02：体力演出两个模块（票 03 / 04）也在**同一个手势**里建；缺件就跳过，
  // 于是"模块还不存在"与"没有 AudioContext"走同一条静默降级路径。
  live += vitalSfxEnsureModules();
  // immune-fx 票 03：免疫那一路也是**同一个手势**里建（池长 = immuneFxCapFor）；
  // 模块缺件 ⇒ 0，不报错。
  live += immuneSfxEnsureModule();
  // chain-death-voices 票 03：卡牌语音也要在同一次手势里解锁（`Audio.play()` 的自动播放
  // 策略只认手势；语音模块自己没有开关，`unlock()` 只记"手势已发生"）。
  cardVoiceUnlock();
  // skills-voice 票 04：技能语音同样在这一次手势里解锁；`unlock()` 顺手把 `/api/skill_voices`
  // 索引取一次（对局开始前就绪，第一次发动不至于等索引）。
  skillVoiceEnsure();
  return live;
}

/* ---------------------------------------------- 卡牌语音（chain-death-voices 票 03） */

/** 卡牌语音模块（`sfx-voices.js` 的 `SgsCardVoice`）：**不是**声道池，也不是一次性排程器
 *  ——它每条语音自起一路 `Audio`、可重叠不打断。这里只做一件事：把手势 / 开关**单向**灌进去
 *  （`unlock` / `mute`）；本文件**不读**语音模块的任何状态（在播表 / 计数器都不碰）。
 *
 * 没有 `SgsCardVoice`（缺件）⇒ 整套卡牌语音就是**不存在**，不报错（与其它音效同一条降级口径）。 */
function cardVoiceModule() {
  return window.SgsCardVoice && typeof window.SgsCardVoice === "object"
    ? window.SgsCardVoice
    : null;
}

/** 手势灌进去（`damageSfxEnsureModules` 在同一个 tick 里顺手调）。 */
function cardVoiceUnlock() {
  const api = cardVoiceModule();
  if (!api || typeof api.unlock !== "function") return false;
  return api.unlock() !== false;
}

/** 开关灌进去（`damageSfxMute` 顺手调它：同一个开关管所有声音）。
 *
 * 关 = 停掉全部存活语音并清表（`SgsCardVoice.mute(true)` 自己 `stopAll`）；开 = 下一次事实
 * 才建 `Audio`。**单向**：语音模块不读 `damageSfxOn`，只认这一次灌入。 */
function cardVoiceMute(muted) {
  const api = cardVoiceModule();
  if (!api || typeof api.mute !== "function") return;
  api.mute(Boolean(muted));
}

/* ---------------------------------------------- 技能语音（skills-voice 票 04） */

/** 技能语音模块（`sfx-skill-voice.js` 的 `SgsSkillVoice`）：与卡牌语音同姿态——**不是**
 *  声道池，也不是一次性排程器，每条语音自起一路 `Audio`、可重叠不打断。这里只做两件事：
 *  惰性 `create({muted})` + 把手势 / 开关**单向**灌进去（`unlock` / `mute`）；本文件**不读**
 *  语音模块的任何状态（在播表 / 计数器 / 索引都不碰）。
 *
 *  没有 `SgsSkillVoice`（缺件）⇒ 整套技能语音就是**不存在**，不报错（与其它音效同一条降级
 *  口径）。`unlock()` 同时是索引的唯一预取点（`/api/skill_voices`），所以即使「♪」关着，
 *  `damageSfxUnlock()` 也会把它建出来——用户点开「♪」时索引已经就绪。 */
let skillVoiceLane = null;

function skillVoiceModule() {
  return window.SgsSkillVoice && typeof window.SgsSkillVoice === "object"
    ? window.SgsSkillVoice
    : null;
}

/** 惰性建那一路并解锁（`unlock()` 必须在真实手势的同一个 tick 里调）。 */
function skillVoiceEnsure() {
  if (!skillVoiceLane) {
    const api = skillVoiceModule();
    if (!api || typeof api.create !== "function") return null;
    const player = api.create({ muted: !damageSfxOn });
    if (!player || typeof player.play !== "function") return null;
    skillVoiceLane = { player };
  }
  if (typeof skillVoiceLane.player.unlock === "function") {
    try {
      skillVoiceLane.player.unlock();
    } catch (error) {
      // 索引取不到 / 没有 Audio：静默降级，画面照旧。
    }
  }
  skillVoiceMute(!damageSfxOn);
  return skillVoiceLane;
}

/** 开关灌到技能语音那一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function skillVoiceMute(muted) {
  if (!skillVoiceLane) return;
  if (typeof skillVoiceLane.player.mute === "function") {
    skillVoiceLane.player.mute(Boolean(muted));
  }
}

/* ---------------------------------------------- 铁索连环的音效（chain-death-voices 票 01） */

/** 铁索那一路（`SgsChainSfx` 是**一次性排程器**：`play(mode)` 排完整段、`stop()` 收掉，
 *  没有逐帧 `tick`，所以不进上面按模块分组的伤害声道池）。池长 **1**——横置不是高频事件
 *  （spec §演出口径）。惰性建：只有页面上加载了该模块、且用户开过「♪」时才建
 *  （`damageSfxEnsureModules` 在同一个手势 / 开关里顺手建它）。 */
let chainSfxLane = null;

/** 这句话现在属于谁（评审修复：收尾停声要认主人）。
 *
 * 一个 bus + 模块的 `play()` 先 `stopAll()` ⇒ 后开的一声会顶掉前一条；同批两条链差 120ms
 * 时，先收尾的那条若照旧无条件 `stop()`，就会把**后一条还在演的那声**掐断。故
 * `chainSfxPlay` 每次开声发一个递增 token，`chainSfxStop(owner)` 只在 owner 是当前主人时停；
 * 不带参 = 换局 / 关「♪」那类**强制**收声（`clearChainFx` 仍走那一档）。 */
let chainSfxOwner = 0;
let chainSfxOwnerToken = null;

/** 惰性建那一路并解锁（`unlock()` 必须在真实手势的同一个 tick 里调）。
 *
 * 没有 `SgsChainSfx`（缺件）/ 没有 `AudioContext` 时返回 `null`：整套铁索音效就是
 * **不存在**，不报错（与伤害声道同一条降级口径）。
 */
function chainSfxEnsure() {
  if (!chainSfxLane) {
    const api = window.SgsChainSfx;
    if (!api || typeof api.create !== "function") return null;
    const player = api.create();
    if (!player || typeof player.play !== "function") return null;
    chainSfxLane = { player };
  }
  if (typeof chainSfxLane.player.unlock === "function") {
    try {
      chainSfxLane.player.unlock();
    } catch (error) {
      // 没有 AudioContext / 被策略禁用：静默降级，画面照旧。
    }
  }
  chainSfxMute(!damageSfxOn);
  return chainSfxLane;
}

/** 铁索一次演出开声（`fx-chain.js` 的 `startChainPlay` 调；**单向缝**：它只认这两个口）。
 *
 * 「♪」关着时 `return null`——一声都不出，而且**连 `AudioContext` 都不建**（缺省静音是
 * 零代价的，三条既有口径之一）。
 *
 * 返回值 = 这一声的 **owner token**（没出声就是 `null`）：`fx-chain.js` 把它记在 play 上，
 * 收尾时原样交回 `chainSfxStop`，只有当前声音的主人能停。
 */
function chainSfxPlay(mode) {
  if (!damageSfxOn) return null;
  const lane = chainSfxEnsure();
  if (!lane) return null;
  if (typeof lane.player.play === "function") {
    lane.player.play(mode === "break" ? "break" : "link", 0, 1.0);
  }
  chainSfxOwnerToken = chainSfxOwner + 1;
  chainSfxOwner = chainSfxOwnerToken;
  return chainSfxOwnerToken;
}

/** 一次演出收尾：**只有当前声音的主人**能停（画面摘层时由 `fx-chain.js:finishChainPlay` 调）。
 *
 * 不带 `owner` = 强制收声（换局 / 关「♪」的路径仍然这么调）；带了 owner 但不是当前主人
 * ⇒ 零动作：后开的那一声还在演，先收尾的那条不许掐断它。
 */
function chainSfxStop(owner) {
  if (!chainSfxLane) return false;
  if (owner !== undefined) {
    /* `null` 不是主人（这一场没出声）——只有开声时发出去的 token 才许停。 */
    if (owner === null || owner !== chainSfxOwnerToken) return false;
  }
  if (typeof chainSfxLane.player.stop === "function") chainSfxLane.player.stop();
  chainSfxOwnerToken = null;
  return true;
}

/** 开关灌到铁索这一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function chainSfxMute(on) {
  if (!chainSfxLane) return;
  if (typeof chainSfxLane.player.mute === "function") chainSfxLane.player.mute(Boolean(on));
}

/* ------------------------------------------ 技能墨字的音效（ink-table-skin 票 03） */

/** 技能墨字那一路（`SgsSkillInkSfx` 与 `SgsChainSfx` / `SgsDeathSfx` 同姿态：**一次性排程器**
 *  `play(fromT, speed, 字数)` 把落墨 / 扫笔 / 落印 / 化墨四拍排完，没有逐帧 `tick`，
 *  不进伤害声道池）。模块内部最多 4 路并发，后开的不掐前一条。
 *  惰性建：只有页面上加载了该模块、且用户开过「♪」时才建；缺件就静默跳过（不建
 *  `AudioContext`，也不报错）。 */
let skillInkSfxLane = null;

function skillInkSfxEnsure() {
  if (!skillInkSfxLane) {
    const api = window.SgsSkillInkSfx;
    if (!api || typeof api.create !== "function") return null;
    const player = api.create({ muted: !damageSfxOn });
    if (!player || typeof player.play !== "function") return null;
    skillInkSfxLane = { player };
  }
  if (typeof skillInkSfxLane.player.unlock === "function") {
    try {
      skillInkSfxLane.player.unlock();
    } catch (error) {
      // 没有 AudioContext / 被策略禁用：静默降级，画面照旧。
    }
  }
  skillInkSfxMute(!damageSfxOn);
  return skillInkSfxLane;
}

/** 一次技能发动开声（`skill-ink-fx.js` 的 `skillInkFxPlay` 调；**单向缝**）。
 *  「♪」关着时一声都不出，而且连 `AudioContext` 都不建。 */
function skillInkSfxPlay(name) {
  if (!damageSfxOn) return;
  const lane = skillInkSfxEnsure();
  if (!lane) return;
  const chars = Array.from(String(name || "")).length || 1;
  try {
    lane.player.play(0, 1, chars);
  } catch (error) {
    // 排程失败不影响画面：这一声就算了。
  }
}

/** 开关灌到技能墨字这一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function skillInkSfxMute(on) {
  if (!skillInkSfxLane) return;
  if (typeof skillInkSfxLane.player.mute === "function") skillInkSfxLane.player.mute(Boolean(on));
}

/* ---------------------------------------------- 阵亡的音效（chain-death-voices 票 02） */

/** 阵亡那一路（`SgsDeathSfx` 与 `SgsChainSfx` 同姿态：**一次性排程器**
 *  `play(fromT, speed)` 排完整段、`stop()` 收掉，没有逐帧 `tick`，不进伤害声道池）。
 *  池长 **1**——模块里只有一个 bus（素材包 §7 的已知边界），并发上限 2 时后一条顶掉前一条。
 *  惰性建：只有页面上加载了该模块、且用户开过「♪」时才建（`damageSfxEnsureModules` 在
 *  同一个手势 / 开关里顺手建它）。 */
let deathSfxLane = null;

/** 惰性建那一路并解锁（`unlock()` 必须在真实手势的同一个 tick 里调）。
 *
 * 没有 `SgsDeathSfx`（缺件）/ 没有 `AudioContext` 时返回 `null`：整套阵亡音效就是
 * **不存在**，不报错（与伤害 / 铁索声道同一条降级口径）。 */
function deathSfxEnsure() {
  if (!deathSfxLane) {
    const api = window.SgsDeathSfx;
    if (!api || typeof api.create !== "function") return null;
    const player = api.create();
    if (!player || typeof player.play !== "function") return null;
    deathSfxLane = { player };
  }
  if (typeof deathSfxLane.player.unlock === "function") {
    try {
      deathSfxLane.player.unlock();
    } catch (error) {
      // 没有 AudioContext / 被策略禁用：静默降级，画面照旧。
    }
  }
  deathSfxMute(!damageSfxOn);
  return deathSfxLane;
}

/** 一次阵亡开声（`fx-death.js` 的 `startDeathPlay` 调；**单向缝**：它只认这三个口）。
 *
 * 「♪」关着时 `return null`——一声都不出，而且**连 `AudioContext` 都不建**（缺省静音是
 * 零代价的，三条既有口径之一）。
 *
 * `speed` = `3.05 / 牌桌秒`（画面 `draw(t)` 用的是同一个倍率）：音效模块只认 `fromT` /
 * `speed`，报点从 `SgsDeathFX.PARAMS` 读，两边同一张表。
 */
function deathSfxPlay(fromT, speed) {
  if (!damageSfxOn) return null;
  const lane = deathSfxEnsure();
  if (!lane) return null;
  if (typeof lane.player.play === "function") {
    const at = Number(fromT);
    const rate = Number(speed);
    lane.player.play(Number.isFinite(at) && at > 0 ? at : 0, Number.isFinite(rate) && rate > 0 ? rate : 1);
  }
  return lane;
}

/** 一次演出收尾：这一声停掉（画面摘层时由 `fx-death.js:finishDeathPlay` 调）。 */
function deathSfxStop() {
  if (!deathSfxLane) return;
  if (typeof deathSfxLane.player.stop === "function") deathSfxLane.player.stop();
}

/** 开关灌到阵亡这一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function deathSfxMute(on) {
  if (!deathSfxLane) return;
  if (typeof deathSfxLane.player.mute === "function") deathSfxLane.player.mute(Boolean(on));
}

/* ---------- 魔境「幽思境」开启（mo-caozhi 票 02）---------- */

/** 那一路：`SgsRealmSfx` 的**一次性排程器**（`create() → unlock() / play(fromT, speed) /
 *  stop() / mute(on)`；Web Audio 现场合成，仓库里没有音频文件）。
 *  池长 **1**——模块里只有一个 bus（与阵亡同形），并发上限 1 时后一条顶掉前一条。
 *  惰性建：只有页面上加载了该模块、且用户开过「♪」时才建（`damageSfxEnsureModules` 在
 *  同一个手势 / 开关里顺手建它）。 */
let realmSfxLane = null;

/** 惰性建那一路并解锁（`unlock()` 必须在真实手势的同一个 tick 里调）。 */
function realmSfxEnsure() {
  if (!realmSfxLane) {
    const api = window.SgsRealmSfx;
    if (!api || typeof api.create !== "function") return null;
    const player = api.create();
    if (!player || typeof player.play !== "function") return null;
    realmSfxLane = { player };
  }
  if (typeof realmSfxLane.player.unlock === "function") {
    try {
      realmSfxLane.player.unlock();
    } catch (error) {
      // 没有 AudioContext / 被策略禁用：静默降级，画面照旧。
    }
  }
  realmSfxMute(!damageSfxOn);
  return realmSfxLane;
}

/** 一次入境开声（`realm-fx.js:startRealmPlay` 调；**单向缝**：它只认这三个口）。
 *
 * 「♪」关着时 `return null`——一声都不出，而且**连 `AudioContext` 都不建**。
 * `speed` = `6.00 / 牌桌秒`（画面 `draw(t)` 用的是同一个倍率）：音效模块只认 `fromT` /
 * `speed`，报点从 `SgsRealmFX.PARAMS` 读，两边同一张表。
 *
 * 返回值是这一声的 **owner token**（照 `chainSfxPlay` 的写法）：收尾时原样交回
 * `realmSfxStop`，只有当前声音的主人能停（池长 1、并发上限 1，这一层保险是给"新的一条顶掉
 * 旧的一条"那个交接瞬间留的）。 */
function realmSfxPlay(speed) {
  if (!damageSfxOn) return null;
  const lane = realmSfxEnsure();
  if (!lane) return null;
  if (typeof lane.player.play === "function") {
    const rate = Number(speed);
    lane.player.play(0, Number.isFinite(rate) && rate > 0 ? rate : 1);
  }
  lane.ownerToken = (lane.ownerToken || 0) + 1;
  return lane.ownerToken;
}

/** 一次演出收尾：这一声停掉（画面摘层时由 `realm-fx.js:finishRealmPlay` 调）。
 *
 * `owner` 是 `realmSfxPlay` 发的 token；不是当前主人的那条不收（同批两条在交接时，先收尾的
 * 那一条不能掐断后一条）。换局的强制收声走 `realmSfxStop()`（不带 owner）。 */
function realmSfxStop(owner) {
  if (!realmSfxLane) return false;
  if (owner !== undefined && owner !== null) {
    if (owner !== realmSfxLane.ownerToken) return false;
  }
  if (typeof realmSfxLane.player.stop === "function") realmSfxLane.player.stop();
  realmSfxLane.ownerToken = null;
  return true;
}

/** 开关灌到幽思境这一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function realmSfxMute(on) {
  if (!realmSfxLane) return;
  if (typeof realmSfxLane.player.mute === "function") realmSfxLane.player.mute(Boolean(on));
}

/* ---------- 战斗字效（开战 / 大捷 / 惜败，battle-letter-fx 票 01）---------- */

/** 那一路：`SgsLetterSfx` 的**一次性排程器**（`create() → unlock() / play(kind) / stop() /
 *  mute(on)`；三幕各一条 WAV，`static/media/*.wav` 用户素材，不是现场合成）。
 *  池长 **1**——三幕互斥（开战与结局不会同拍），新的一声先停旧的。
 *  惰性建：只有页面上加载了该模块、且用户开过「♪」时才建（`damageSfxEnsureModules` 在
 *  同一个手势 / 开关里顺手建它）；模块缺件 / 没有 `Audio` ⇒ `null`，静默降级。 */
let letterSfxLane = null;

/** 惰性建那一路并解锁（`unlock()` 必须在真实手势的同一个 tick 里调）。 */
function letterSfxEnsure() {
  if (!letterSfxLane) {
    const api = window.SgsLetterSfx;
    if (!api || typeof api.create !== "function") return null;
    const player = api.create();
    if (!player || typeof player.play !== "function") return null;
    letterSfxLane = { player };
  }
  if (typeof letterSfxLane.player.unlock === "function") {
    try {
      letterSfxLane.player.unlock();
    } catch (error) {
      // 没有 AudioContext / 被策略禁用：静默降级，画面照旧。
    }
  }
  letterSfxMute(!damageSfxOn);
  return letterSfxLane;
}

/** 一幕开声（`letter-fx.js:letterFxPlay` 调；**单向缝**：它只认这四个口）。
 *
 * 「♪」关着时 `return null`——一声都不出，而且**连 `Audio` 都不建**（缺省静音是零代价的）。 */
function letterSfxPlay(kind) {
  if (!damageSfxOn) return null;
  const lane = letterSfxEnsure();
  if (!lane) return null;
  if (typeof lane.player.play === "function") {
    try {
      lane.player.play(kind);
    } catch (error) {
      // 排程失败不影响画面：这一声就算了。
    }
  }
  return lane;
}

/** 一幕收声（换幕 / 换局时由 `letter-fx.js` 调；画面自然淡出**不**停声）。 */
function letterSfxStop() {
  if (!letterSfxLane) return;
  if (typeof letterSfxLane.player.stop === "function") letterSfxLane.player.stop();
}

/** 开关灌到战斗字效这一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function letterSfxMute(on) {
  if (!letterSfxLane) return;
  if (typeof letterSfxLane.player.mute === "function") letterSfxLane.player.mute(Boolean(on));
}

/* ---------------------------------------------- 体力演出的音效（vital-fx 票 02） */

/** 体力家族 → **音效引擎 + 它的画面模块**（声道池按模块分组；时间轴从画面模块的
 *  `gameTiming` 取）。这是音效这一侧唯一的查表处（与 `DAMAGE_SFX_ENGINES` 同姿态）。
 *
 * 两个音效模块是票 03 / 04 的文件（`sfx-hp-loss.js` / `sfx-heal.js`）：**本票交付时一个都
 * 不存在**，于是 `vitalSfxEnsureModules` 逐行走 `if (!engine.sfx) continue;`——不抛错、不建
 * `AudioContext`、也不在 `damageSfxLanes` 里留空桶（"整套音效不存在"那条降级路径）。
 *
 * 为什么不复用 `DAMAGE_SFX_ENGINES`：那张表按**伤害属性**分派（`damageFxNatureKind`），而
 * spec §硬约束明说两条体力家族不许进伤害的属性家族——映射只能在体力这一侧说。
 */
const VITAL_SFX_ENGINES = {
  HP_LOSS: { key: "SgsHpLossSfx", fx: "SgsHpLossFX" },
  HEAL: { key: "SgsHealSfx", fx: "SgsHealFX" },
};

/** 家族 → 三个**调用时**才解析的全局名（音效模块 / 它的画面模块）；未登记家族全 null。 */
function vitalSfxEngineFor(family) {
  const name = String(family || "").toUpperCase();
  const spec = VITAL_SFX_ENGINES[name] || null;
  return {
    key: spec ? spec.key : "",
    family: name,
    sfx: spec ? window[spec.key] || null : null,
    fx: spec ? window[spec.fx] || null : null,
  };
}

/** 给**一个**已加载的体力音效模块建声道池（惰性：没有该模块就一条都不建）。
 *
 * 与伤害声道池**同一张表**（`damageSfxLanes` 按 key 分桶）、同一个机制：起始池长 = 该家族的
 * cap（`vital-fx.js:vitalFxCapFor`，1–8、缺省 2），槽号被别家顶高时按 `need` 补建；
 * 每条声道持有一份**可变**时间轴，开演时把该档的 cue 时刻写进去（跨演出复用）。
 */
function vitalSfxEnsureLanes(engine, need) {
  if (!engine || !engine.sfx || typeof engine.sfx.create !== "function") return [];
  const key = engine.key;
  if (!damageSfxLanes[key]) damageSfxLanes[key] = [];
  const lanes = damageSfxLanes[key];
  const cap = vitalFxCapFor(engine.family);
  const want = Math.max(cap, Math.round(Number(need) || 0));
  const base = damageSfxBaseTimeline(engine.fx);
  while (lanes.length < want) {
    const timeline = damageSfxTimeline(base);
    const player = engine.sfx.create(timeline);
    if (!player || typeof player.tick !== "function") break;
    const started = typeof player.start === "function" ? player.start() : false;
    lanes.push({ player, timeline, live: started === true });
  }
  damageSfxMute(!damageSfxOn);
  return lanes;
}

/** 给**页面上已经加载**的体力音效模块各建一套声道（票 03 / 04 的模块缺件就跳过谁）。
 *
 * 由 `damageSfxEnsureModules` 在**同一个手势 / 开关**里顺手调（与剑 / 雷 / 火同一姿态）：
 * `AudioContext` 必须在手势的同一个 tick 里 resume，所以不能等第一次演出。返回出得了声的
 * 声道数——两个模块都不存在时就是 **0**（不抛错）。
 */
function vitalSfxEnsureModules() {
  let live = 0;
  for (const family of Object.keys(VITAL_SFX_ENGINES)) {
    const engine = vitalSfxEngineFor(family);
    if (!engine.sfx) continue;
    for (const lane of vitalSfxEnsureLanes(engine)) {
      if (lane.live) live += 1;
    }
  }
  return live;
}

/** 一条体力演出开演：按 `play.family` 取该模块的声道池，把**这一档**的 cue 时刻写进去、
 *  `start()` 重置游标。与 `damageSfxStart` 同一口径：开关关着时只复用已有声道、不补建新的；
 *  槽号超出池长时（跨家族）**就地补建**；模块缺件 ⇒ 返回 null（画面照旧）。
 */
function vitalSfxStart(play) {
  if (!play) return null;
  const engine = vitalSfxEngineFor(play.family);
  if (!engine.sfx) return null;
  const slot = Math.max(0, Math.round(Number(play.slot) || 0));
  let lanes = damageSfxLanes[engine.key];
  if (lanes && lanes.length <= slot && damageSfxOn) {
    lanes = vitalSfxEnsureLanes(engine, slot + 1);
  }
  if (!lanes || !lanes.length) return null;
  const lane = lanes[slot];
  if (!lane || !lane.live) return null;
  Object.assign(lane.timeline, damageSfxTimeline(play.fx && play.fx.timeline));
  if (typeof lane.player.start === "function") lane.player.start();
  if (typeof lane.player.mute === "function") lane.player.mute(!damageSfxOn);
  play.sfxLane = lane;
  damageSfxBound.add(play);
  return lane;
}

/** 每帧：喂**演出自己的** `seconds`（与 `fx.draw(t)` 同一个数），不另起墙钟。
 *
 *  两个新音效模块的 cue 只从时间轴读、`tick(t, voice)` 的 `voice` 不用，所以这里只喂时钟。 */
function vitalSfxTick(play, seconds) {
  const lane = play && play.sfxLane;
  if (!lane || !lane.live || typeof lane.player.tick !== "function") return;
  lane.player.tick(seconds);
}

/** 一段演出收尾：这条声道静音并停 cue（下次开演重新 `start()`）。 */
function vitalSfxStop(play) {
  if (!play) return;
  damageSfxBound.delete(play);
  const lane = play.sfxLane;
  if (!lane) return;
  play.sfxLane = null;
  if (lane.player && typeof lane.player.stop === "function") lane.player.stop();
}

/** 换局 / 版式作废：在播的体力演出全部收声（本文件自己记的那几条）。 */
function vitalSfxStopAll() {
  for (const play of damageSfxBound) {
    if (play && VITAL_SFX_ENGINES[String(play.family || "").toUpperCase()]) vitalSfxStop(play);
  }
}

/** 开关灌到体力那两路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function vitalSfxMute(muted) {
  for (const family of Object.keys(VITAL_SFX_ENGINES)) {
    const key = VITAL_SFX_ENGINES[family].key;
    for (const lane of damageSfxLanes[key] || []) {
      if (!lane || !lane.player || typeof lane.player.mute !== "function") continue;
      lane.player.mute(Boolean(muted));
    }
  }
}

/* ---------------------------------------------- 免疫演出（immune-fx 票 03） */

/** 免疫只有**一个**音效引擎（`SgsImmuneSfx`），它的画面模块是 `SgsImmuneFX`——时间轴从画面
 *  `create()` 返回的 `timeline` 取，开演时整份写进声道。与伤害 / 体力同一张 `damageSfxLanes`
 * 分桶表、同一套手势 / 开关，只是不按属性分家族（免疫没有属性 / 伤害值）。 */
const IMMUNE_SFX_ENGINE = { key: "SgsImmuneSfx", fx: "SgsImmuneFX" };

/** 本层的在播演出（与伤害 / 体力分开记：`damageSfxStopAll` 不许顺带掐免疫的声道）。 */
const immuneSfxBound = new Set();

/** 三个**调用时**才解析的全局名（音效 / 画面）；缺件全 null。 */
function immuneSfxEngineFor() {
  return {
    key: IMMUNE_SFX_ENGINE.key,
    sfx: window[IMMUNE_SFX_ENGINE.key] || null,
    fx: window[IMMUNE_SFX_ENGINE.fx] || null,
  };
}

/** 给免疫音效建声道池（惰性：没有该模块就一条都不建）。
 *
 * 池长 = 免疫排播层的 cap（`immuneFxCapFor`，读 `anim.ini` 的 `immune_fx_concurrency`）——
 * 与伤害 / 体力同一条"cap 只有一处真源"的口径。每条声道持有一份**可变**时间轴，开演时把
 * 这一条演出的 cue 整份写进去。 */
function immuneSfxEnsureLanes(need) {
  const engine = immuneSfxEngineFor();
  if (!engine.sfx || typeof engine.sfx.create !== "function") return [];
  const key = engine.key;
  if (!damageSfxLanes[key]) damageSfxLanes[key] = [];
  const lanes = damageSfxLanes[key];
  const cap = immuneFxCapFor();
  const want = Math.max(cap, Math.round(Number(need) || 0));
  const base = damageSfxBaseTimeline(engine.fx);
  while (lanes.length < want) {
    const timeline = damageSfxTimeline(base);
    const player = engine.sfx.create(timeline);
    if (!player || typeof player.tick !== "function") break;
    const started = typeof player.start === "function" ? player.start() : false;
    lanes.push({ player, timeline, live: started === true });
  }
  damageSfxMute(!damageSfxOn);
  return lanes;
}

/** 给页面上已经加载的免疫音效模块建一套声道（缺件 ⇒ 0；手势 / 开关由调用方保证）。 */
function immuneSfxEnsureModule() {
  const engine = immuneSfxEngineFor();
  if (!engine.sfx) return 0;
  let live = 0;
  for (const lane of immuneSfxEnsureLanes()) {
    if (lane.live) live += 1;
  }
  return live;
}

/** 一条免疫开演：取声道槽、把这一条演出的整份时间轴写进声道、`start()` 重置 cue 游标。 */
function immuneSfxStart(play) {
  if (!play) return null;
  const engine = immuneSfxEngineFor();
  if (!engine.sfx) return null;
  const slot = Math.max(0, Math.round(Number(play.slot) || 0));
  let lanes = damageSfxLanes[engine.key];
  if (lanes && lanes.length <= slot && damageSfxOn) {
    lanes = immuneSfxEnsureLanes(slot + 1);
  }
  if (!lanes || !lanes.length) return null;
  const lane = lanes[slot];
  if (!lane || !lane.live) return null;
  Object.assign(lane.timeline, damageSfxTimeline(play.fx && play.fx.timeline));
  if (typeof lane.player.start === "function") lane.player.start();
  if (typeof lane.player.mute === "function") lane.player.mute(!damageSfxOn);
  play.sfxLane = lane;
  immuneSfxBound.add(play);
  return lane;
}

/** 每帧：喂**演出自己的** `seconds`（与 `fx.draw(t)` 同一个数），不另起墙钟。 */
function immuneSfxTick(play, seconds) {
  const lane = play && play.sfxLane;
  if (!lane || !lane.live || typeof lane.player.tick !== "function") return;
  lane.player.tick(seconds);
}

/** 一段演出收尾：这条声道静音并停 cue（下次开演重新 `start()`）。 */
function immuneSfxStop(play) {
  if (!play) return;
  immuneSfxBound.delete(play);
  const lane = play.sfxLane;
  if (!lane) return;
  play.sfxLane = null;
  if (lane.player && typeof lane.player.stop === "function") lane.player.stop();
}

/** 换局 / 版式作废：在播的免疫演出全部收声（本层自己记的那几条）。 */
function immuneSfxStopAll() {
  for (const play of immuneSfxBound) immuneSfxStop(play);
}

/** 开关灌到免疫那一路（`damageSfxMute` 顺手调它：同一个开关管所有声音）。 */
function immuneSfxMute(muted) {
  const key = IMMUNE_SFX_ENGINE.key;
  for (const lane of damageSfxLanes[key] || []) {
    if (!lane || !lane.player || typeof lane.player.mute !== "function") continue;
    lane.player.mute(Boolean(muted));
  }
}

/** 把开关灌到所有声道上（没有声道时只是空转：状态仍由 `damageSfxOn` 记着）。 */
function damageSfxMute(muted) {
  for (const key of Object.keys(damageSfxLanes)) {
    for (const lane of damageSfxLanes[key]) {
      if (!lane || !lane.player || typeof lane.player.mute !== "function") continue;
      lane.player.mute(Boolean(muted));
    }
  }
  // 铁索那一路同一个开关（chain-death-voices 票 01）。
  chainSfxMute(Boolean(muted));
  // 阵亡那一路同一个开关（chain-death-voices 票 02）。
  deathSfxMute(Boolean(muted));
  // 魔境「幽思境」那一路同一个开关（mo-caozhi 票 02）。
  realmSfxMute(Boolean(muted));
  // 技能墨字那一路同一个开关（ink-table-skin 票 03）。
  skillInkSfxMute(Boolean(muted));
  // 战斗字效那一路同一个开关（battle-letter-fx 票 01）：关的时候连那一声都收掉。
  letterSfxMute(Boolean(muted));
  // 卡牌语音同一个开关（chain-death-voices 票 03）：关的时候停掉全部存活语音。
  cardVoiceMute(Boolean(muted));
  // 技能语音同一个开关（skills-voice 票 04）：关的时候停掉全部存活台词。
  skillVoiceMute(Boolean(muted));
  // 体力那两路同一个开关（vital-fx 票 02；模块缺件时是空转）。
  vitalSfxMute(Boolean(muted));
  // 免疫那一路同一个开关（immune-fx 票 03；模块缺件时是空转）。
  immuneSfxMute(Boolean(muted));
}

/** 启动时读一次记忆并刷按钮（`main.js:wire()` 里调一次）。 */
function damageSfxSync() {
  damageSfxOn = damageSfxRemembered();
  damageSfxMute(!damageSfxOn);
  damageSfxSyncButton();
  return damageSfxOn;
}

/** 一次性手势解锁（`main.js` 的 `pointerdown` 处理器**同步**调它）。
 *
 * 开关关着时**不建 `AudioContext`**：缺省静音因此是零代价的；用户点开「♪」那一下同样是
 * 手势，声道在 `damageSfxSetEnabled` 里建。开着（上次留下的记忆）才在这次手势里建好并 resume。
 */
function damageSfxUnlock() {
  if (damageSfxUnlocked) return false;
  damageSfxUnlocked = true;
  // chain-death-voices 票 03：卡牌语音记下"手势已发生"（与开关无关：缺省静音时用户先点
  // 「开始对局」、之后才开「♪」也是常见路径，那次点击同样是手势）。
  cardVoiceUnlock();
  // skills-voice 票 04：技能语音同一处置（`unlock()` 顺手预取索引，关着「♪」也取）。
  skillVoiceEnsure();
  if (!damageSfxOn) return false;
  return damageSfxEnsureModules() > 0;
}

/** 开 / 关 + 记忆 + 刷按钮；开的时候顺手建声道（这次点击本身就是手势）。 */
function damageSfxSetEnabled(on) {
  damageSfxOn = Boolean(on);
  if (damageSfxOn) damageSfxEnsureModules();
  damageSfxMute(!damageSfxOn);
  damageSfxRemember(damageSfxOn);
  damageSfxSyncButton();
  return damageSfxOn;
}

/** 顶栏「♪」的点击处理器（`main.js` 接线）。 */
function damageSfxToggle() {
  return damageSfxSetEnabled(!damageSfxOn);
}

/** 音效模块的 `tick(t, v)` 要的档位参数（剑的 `SgsSfx` 要 `dmg / flight / strobe /
 *  split`，雷 / 火的 tick 只用 `dmg` 选响度档，`flash` 留给将来的逐帧音量）。
 *
 * 注意 `fx.variant` 只是**档位号**（1..4），真正的时长在 `fx.timing` —— 那是 `anim.ini`
 * 解算出来的毫秒表。`whoosh` 的飞行时长、`strobe` / `split` 的窗口都读它，不在这里另写
 * 一份数字（否则调 ini 之后声音与画面就分家了）。逐箭的节奏（`COUNT` / `GAP`）不在这里：
 * 它住在那份整份写进声道的时间轴里（`damageSfxTimeline`）。
 */
function damageSfxVoice(play) {
  const timing = (play.fx && play.fx.timing) || {};
  return {
    dmg: Math.max(1, Math.min(DAMAGE_FX_MAX_VARIANT, Number(play.variant) || 1)),
    flight: Math.max(0, Number(timing.flight) || 0) / 1000,
    strobe: Math.max(0, Number(timing.strobe) || 0) / 1000,
    split: Math.max(0, Number(timing.split) || 0),
    // 0 是合法的"不闪"；只有缺键 / 非法值才退 0.6。
    flash: Number.isFinite(Number(timing.flash))
      ? Math.max(0, Math.min(1, Number(timing.flash)))
      : 0.6,
  };
}

/** 一条演出开演：按 `play.nature` 取该模块的声道池，把**这一档**的 cue 时刻写进去，
 *  并 `start()` 重置 cue 游标。
 *
 * `play.slot` 是离屏舞台槽（在播期间唯一），正好一条声道一个槽——并发各有各的时钟，
 * 互不吞 cue。槽号是**跨家族**的，可能大于本族池长（另一族占着低位槽）：那时**就地补建**
 * 到 `slot + 1` 条（票 02 §4），不许像旧代码那样 `return null` 静默无声。
 * **池仍然只在手势里初建**：没建过池（用户没开「♪」/ 没解锁）时一条都不建，返回 null。
 * 返回占用的声道（没声道 / 已关时 null）。
 */
function damageSfxStart(play) {
  if (!play) return null;
  const engine = damageSfxEngineFor(play.nature);
  const slot = Math.max(0, Math.round(Number(play.slot) || 0));
  let lanes = damageSfxLanes[engine.key];
  // 开关关着时只复用已有声道，不补建新的——"缺省静音是零代价的"那条口径不变。
  if (lanes && lanes.length <= slot && damageSfxOn) {
    lanes = damageSfxEnsureLanes(engine, slot + 1);
  }
  if (!lanes || !lanes.length) return null;
  const lane = lanes[slot];
  if (!lane || !lane.live) return null;
  // 把这一档的整份时间轴写进声道的**可变**引用（音效模块的 cue 表自己决定读哪几个键）。
  Object.assign(lane.timeline, damageSfxTimeline(play.fx && play.fx.timeline));
  play.sfxVoice = damageSfxVoice(play);
  // `start()` 里会重置 `lastT`：本段从 0 重新判 cue（声道是跨演出复用的）。
  if (typeof lane.player.start === "function") lane.player.start();
  if (typeof lane.player.mute === "function") lane.player.mute(!damageSfxOn);
  play.sfxLane = lane;
  damageSfxBound.add(play);
  return lane;
}

/** 每帧：喂**演出自己的** `seconds`（与 `fx.draw(t)` 同一个数）和这一档的档位参数。
 *
 * 这里**不读** `Date.now()` / `stageNow()`：声音的尺子就是画面的尺子，快进 / 暂停 / 掉帧
 * 都不会漂（票面 §做法 3）。
 */
function damageSfxTick(play, seconds) {
  const lane = play && play.sfxLane;
  if (!lane || !lane.live || typeof lane.player.tick !== "function") return;
  const voice = play.sfxVoice || null;
  if (!voice) return;
  lane.player.tick(seconds, voice);
}

/** 一段演出收尾：这条声道静音并停 cue（下次开演重新 `start()`）。 */
function damageSfxStop(play) {
  if (!play) return;
  damageSfxBound.delete(play);
  const lane = play.sfxLane;
  if (!lane) return;
  play.sfxLane = null;
  if (lane.player && typeof lane.player.stop === "function") lane.player.stop();
}

/** 换局 / 版式作废：在播的演出全部收声（尾巴也不留）。
 *
 * 「在播的」= 本文件**自己记的**那几条（`damageSfxBound`）：收声是音效层的事，
 * 清场由调用方（`damage-fx.js:clearDamageFx`）决定，音效层不需要知道伤害排播的内部结构。
 *
 * vital-fx 票 02 起这张绑表里也会出现体力演出的声道（两族共用同一个池表），但**各收各的**：
 * 伤害层的清场不掐体力那一层（体力那条由 `vitalSfxStopAll` 收，调用方是 `clearVitalFx`）。
 */
function damageSfxStopAll() {
  for (const play of damageSfxBound) {
    if (play && VITAL_SFX_ENGINES[String(play.family || "").toUpperCase()]) continue;
    damageSfxStop(play);
  }
}

/** URL 里有没有 `?audiotest=1`（`damage-fx 票 06` 的离线自检口）。 */
function damageSfxAudiotestRequested() {
  const search = String((window.location && window.location.search) || "");
  return /(?:^[?&])audiotest=1(?:&|$)/.test(search);
}

/** `?audiotest=1`：离线渲染四档，把四个窗口的电平写进 `<html data-audio>`。
 *
 * 这条链**不碰现场播放器**：`SgsSfx.renderOffline` 走 `OfflineAudioContext`（纯函数式，
 * 与 `render_video.py` 将来接 FFmpeg 用的是同一条），所以 headless 里也能给出"真的出声了"
 * 的数值证据——声音本身（听感）仍然只能在真实浏览器里听。窗口口径与参考实现 `shell.js`
 * 一致：charge（蓄势）/ launch（出鞘）/ flight（飞行）/ hit（命中），外加整段峰值。
 *
 * 没有 `OfflineAudioContext` 时写 `data-audio="unavailable"`（不抛错）。
 */
function damageSfxAudiotest() {
  const root = document.documentElement;
  if (!root || typeof root.setAttribute !== "function") return null;
  const api = window.SgsSfx;
  const fxApi = window.SgsDamageFX;
  const usable = api && typeof api.renderOffline === "function"
    && fxApi && typeof fxApi.gameTiming === "function";
  if (!usable) {
    root.setAttribute("data-audio", "unavailable");
    return null;
  }
  const round = (value) => Math.round(Number(value) * 10000) / 10000;
  const variants = {};
  const jobs = [1, 2, 3, 4].map((id) => {
    const clock = fxApi.gameTiming(id);
    // 2.6s 盖住全档（最长 2.1s）与命中之后那几段尾巴（`impact` 0.42s / `split` 0.9s）。
    return Promise.resolve(api.renderOffline(clock.variant, clock.timeline, 2.6))
      .then((levels) => {
        if (!levels) return false;
        variants[id] = {
          charge: round(levels.charge.rms),
          launch: round(levels.launch.rms),
          flight: round(levels.flight.rms),
          hit: round(levels.hit.rms),
          peak: round(levels.total.peak),
        };
        return true;
      });
  });
  return Promise.all(jobs).then((done) => {
    if (!done.some(Boolean)) {
      root.setAttribute("data-audio", "unavailable");
      return null;
    }
    const payload = { profile: "game", variants };
    root.setAttribute("data-audio", JSON.stringify(payload));
    return payload;
  });
}

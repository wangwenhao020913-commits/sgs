/* SGS M4 极简界面：只做两件事——渲染事件流、收集并提交应答。
 *
 * 纪律（`04` §4.1 与地图 D8；本轮裁定见 `.scratch/m4-manual-select/spec.md`）：
 *  - 前端**不做规则判定**：合法性只问"这个组合在不在候选索引里"，不读距离 / 花色 / 体力 / 存活；
 *  - **手选卡牌 + 手选目标**：点牌设**焦点**，点座位选目标，再点一次取消；
 *  - **自动选中**只在"合法组合恰好一组、且那组就是池的全部"时触发（省掉一次没有信息量的点击）；
 *  - 提交的 Action **原样取自** legal_actions（不自己拼 Action）；
 *  - 隐藏信息在传输层已被过滤；界面**不自己代答超时**，只显示倒计时（代答在服务端）。
 *    **唯一例外**：观星排列（`ARRANGE`）到时限时前端主动提交一次**当前排列**——服务端
 *    看不到客户端摆放的顺序（spec D9.3 / 票 07）；其余询问到时限仍是零请求。
 *
 * **跨线契约**：`pending.candidate_index` 是 `{card_id: entry}`，界面读的字段**只有这几个**——
 *
 *     entry.card          这张牌的牌面（`CardRef`）
 *     entry.pool          合法目标座位
 *     entry.min_targets   这次使用最少要选几个目标
 *     entry.max_targets   这次使用最多能选几个目标
 *     entry.combos        合法目标组合（元组的数组）
 *     entry.self_only     这张牌的目标由**牌自己的规则**钉死为使用者本人（不画座位高亮）
 *
 * 真源在 `tools/sgs_web/projection.py:candidate_index`；键名两边必须**逐字**一致。
 * 只断言服务端"发了这个键"是不够的——服务端断言与界面读法之间曾经失配过
 * （界面读 `entry.max` 而服务端发 `max_targets`），后果是 `needsPicker()` 恒假、
 * 唯一一条带目标的候选在未交互时就能提交。故 `ui_smoke.mjs` 的 ㉿K1–K4 两侧都钉。
 *
 * **拆分（U1-00）**：本文件是 `static/` 下按顺序加载的一组普通脚本的第一份。
 * `index.html` 的 `<script src>` 顺序 = 浏览器运行顺序 = `tests/support/ui_smoke.mjs`
 * 拼接加载的顺序；脚本之间不导出模块，`function` 与顶层 `const` / `let` 靠同一份全局
 * 词法作用域互相可见。每一份都带 `"use strict";`（拆分前整文件是严格模式）。
 * 跨文件调用只发生在 `main.js` 末尾的 `wire()` 之后——此前各脚本只声明，不执行。
 */
"use strict";

const $ = (id) => document.getElementById(id);

/** 卡名：服务端展示契约优先（火杀 / 雷杀 → 「杀」）。**不自己映射牌名**。
 *
 * 展示字段挂在**只读载体**上（`candidate_index` / 快照 / 选择面 / 授予的牌面）；
 * `legal_actions` 里的牌故意不带 `display_*`——界面会把选中的候选原样回传，
 * 而 Action 模型 `extra="forbid"`，多一个键就让提交 400。故候选的卡名按 `card_id`
 * 回查 `candidate_index`（那里是展示副本）；旧录像 / 合成载荷退回卡面自带的 `name`。
 */
function cardName(card) {
  if (!card) return "？";
  if (card.display_name) return card.display_name;
  const pending = state.view && state.view.pending;
  const index = (pending && pending.candidate_index) || {};
  const entry = index[String(card.card_id)];
  // 只认同 id 且**同名**的索引项：回放页消费的是录像里的牌，别拿当前对局的同号牌
  // （换内容包时 id 可能撞）去改它的牌名。
  const display = entry && entry.card;
  if (display && display.display_name && display.name === card.name) return display.display_name;
  return card.name || "？";
}

/** 小芯片（牌面右下角的标记）上的名字**只印前两个字**——芯片只有一行、按字宽排，
 * 全名留在 `title` 里（与 `shortSkillName` 同一条纪律）。按**字**切（`Array.from`），
 * 不切代理对。
 *
 * **牌名本身自 2026-12-04 第二轮起不再截断**（用户："回21号，取消截断（字体随字数增加而
 * 减小）"）：卡面与座位槽位印全名，靠 :func:`cardNameFontSize` 收字号；截前两个字改到
 * **舞台题名**里（`card-view.js:stageCaptionTokens`）。本函数只剩标记芯片一个调用点。
 */
const CARD_NAME_MAX_CHARS = 2;

function shortCardName(name) {
  const chars = Array.from(String(name === null || name === undefined ? "" : name));
  if (chars.length <= CARD_NAME_MAX_CHARS) return chars.join("");
  return chars.slice(0, CARD_NAME_MAX_CHARS).join("");
}

/** 牌名字号随字数递减（用户 2026-12-04 第二 / 三 / 四轮）：基准 23 号，**让开左上玉牌**后排。
 *
 * 用户口径（第三轮）：「三字、四字、五字牌名现在压住花色点数了（牌名依旧绝对居中即可，
 * 但是要给点数花色留空）」；第四轮又追了一句「牌名可以稍微放大一点，文字向右移动一点」。
 *
 * 左上的 `.cmark`（花色 + 点数）占 x = 4…22 设计单位 ⇒ 牌名**左边**让 26、**右边**只让 8，
 * 盒子从 x26 铺到 x106（中心 66 ≈ 卡面中心 57 右移 9），可读内宽
 * `CARD_NAME_BASE_WIDTH` = 114 − 26 − 8 = **80**。
 *
 * 字号 = `min(23, 80 ÷ 字数)`：1～2 字 23、3 字 23（80÷3=26.7 被基准压住）、
 * 4 字 20、5 字 16 —— 既比上一版（21 / 20.7 / 15.5 / 12.4）大一圈，又不会压到玉牌。
 * 返回值是**设计单位**，调用方自己乘 ``var(--dsu)``；等于基准时**不写**字号（让
 * `style.css:--card-name-fs` 继续当唯一参数表，这里只在这一张牌真的放不下时才接管）。
 *
 * `CARD_NAME_BASE_WIDTH` 与 `style.css:--card-name-inset-left/right` 是一对常量（CSS 没有
 * 可读的数值出口），改一个必须改另一个。
 */
const CARD_NAME_BASE_FS = 23;
const CARD_NAME_BASE_WIDTH = 80;
const CARD_NAME_MIN_FS = 12;

function cardNameFontSize(name) {
  const chars = Array.from(String(name === null || name === undefined ? "" : name));
  if (!chars.length) return CARD_NAME_BASE_FS;
  // 一位小数够用：80 ÷ 4 = 20、÷ 5 = 16、÷ 6 = 13.3。
  const fitted = Math.round((CARD_NAME_BASE_WIDTH / chars.length) * 10) / 10;
  return Math.max(CARD_NAME_MIN_FS, Math.min(CARD_NAME_BASE_FS, fitted));
}

/** 描述全文（U1-04b）：服务端把 `descriptions.json` 的条目并入每张牌 / 每条技能。
 *
 * 文案是**内容**，只住 `tools/sgs_web/descriptions.json`；前端**不抄文案**。
 * 缺条目时显式显示「暂无描述」——不返回空串，免得界面静默留白。
 */
const DESCRIPTION_FALLBACK = "暂无描述";

/** `CardRef` 的字段闭集（M5-bugfix）：与服务端 ``sgs.state.CardRef`` 逐字一致。
 *
 * 跨语言没有共享常量的通道，故这是**唯一**的 JS 副本；改服务端模型 = 两头一起改。
 * 提交 ``UseCard.card`` / ``PlayCard.card`` / ``SubstituteJudgeCard.card`` 时只能带这九个键
 * ——服务端模型是
 * ``extra="forbid"``，多一个 ``display_name`` / ``attribute`` / ``description`` 就是
 * ``UseCard.card.attribute Extra inputs are not permitted``（借刀预发动的报障原样）。
 */
const CARD_REF_KEYS = Object.freeze([
  "card_id",
  "type",
  "name",
  "suit",
  "rank",
  "slot",
  "attack_range",
  "color",
  "virtual_sources",
]);

/** 展示卡 → **纯 CardRef**：只保留 :data:`CARD_REF_KEYS` 里、且原对象**真有**的键。
 *
 * 展示字段（``display_name`` / ``attribute`` / ``description`` / ``kind`` /
 * ``source_cards`` …）只挂在只读载体上，**绝不随提交上行**。缺省字段不补——服务端的
 * ``CardRef`` 自己带缺省值，界面不发明第二份牌面。
 */
function bareCardRef(card) {
  if (!card) return card;
  const out = {};
  for (const key of CARD_REF_KEYS) {
    if (Object.prototype.hasOwnProperty.call(card, key) && card[key] !== undefined) {
      out[key] = card[key];
    }
  }
  return out;
}

function cardDescription(card) {
  if (!card) return DESCRIPTION_FALLBACK;
  return card.description || DESCRIPTION_FALLBACK;
}

function skillDescription(skill) {
  if (!skill) return DESCRIPTION_FALLBACK;
  return skill.description || DESCRIPTION_FALLBACK;
}

/** 技能类别徽标（W4-fix-3 / U1-06）：**触发技**由服务端投影判（`ui.passive` = 有 hooks /
 * 接缝且没有主动入口），界面不按 `skill_type` 猜——`NORMAL` 里既有主动技也有被动技。
 * 技能按钮区与武将详情共用这一份文案，两处不会各自漂。 */
function skillKindLabel(skill) {
  const ui = (skill && skill.ui) || {};
  const passive = Boolean(ui.passive);
  if (skill && skill.carrier === "EQUIPMENT") {
    return skill.locked ? "装备技 / 锁定" : "装备技";
  }
  // 限定 / 觉醒是**整局身份**（与锁定 / 被动正交）：详情窗与技能格的读屏文案先说清
  // "这是限定技 / 觉醒技"，再说锁定与否；牌桌按钮的分类另有 :func:`skillCategory`。
  if (skill && skill.skill_type === "AWAKENING") {
    return skill.locked ? "觉醒技 / 锁定" : "觉醒技";
  }
  if (skill && skill.skill_type === "LIMITED") {
    return skill.locked ? "限定技 / 锁定" : "限定技";
  }
  if (skill && skill.locked) return "锁定技 / 被动";
  if (skill && skill.skill_type === "LORD") return "主公技";
  return passive ? "被动技" : "主动技";
}

/** 技能**分类**（2026-12-04 牌桌 UI 套件）：底部技能区与武将详情共用的第一层信息。
 *
 *  返回值 `{ key, label }`：`key` 进 class / `data-*`（样式只认它），`label` 是按钮左上角
 *  那一枚单字（主动「动」/ 被动「被」/ 锁定「锁」/ 限定「限」/ 觉醒「觉」/ 主公「主」）。
 *
 *  **判据顺序是有意的**：限定 / 觉醒优先于锁定 / 被动——同一张牌可以既是限定技又是
 *  非锁定触发技，但它最要紧的身份是「只能发动一次」/「要等觉醒」，不能只画成被动。
 *  类型只读服务端 `skill_type`（NORMAL / LORD / LIMITED / AWAKENING），被动只读
 *  `ui.passive`；**不按技能名猜**。
 */
function skillCategory(skill) {
  const type = (skill && skill.skill_type) || "NORMAL";
  if (type === "AWAKENING") return { key: "awakening", label: "觉" };
  if (type === "LIMITED") return { key: "limited", label: "限" };
  if (type === "LORD") return { key: "lord", label: "主" };
  if (skill && skill.locked) return { key: "locked", label: "锁" };
  if (skill && skill.ui && skill.ui.passive) return { key: "passive", label: "被" };
  return { key: "active", label: "动" };
}

/** 技能按钮上的**名字**（报障 2026-11-01）：底部技能区是固定 **3 列 × 6 行**的等大网格，
 *  格子宽度不再由名字长度决定，故按钮只见名字的前 :data:`SKILL_NAME_MAX_CHARS` 个字，
 *  超出截断加省略号；完整名字 / 类别 / 状态仍由 `renderSkills` 写进 `title` 与 `aria-label`，
 *  截断不丢信息（悬停 / 读屏照样读得到）。
 *
 *  按**字**切（`Array.from`）而不是按 UTF-16 码元：代理对不会被切一半。
 *  名字缺失时返回空串（fail-visible：按钮上就是空的，不编名字）。 */
const SKILL_NAME_MAX_CHARS = 4;

function shortSkillName(name) {
  const chars = Array.from(String(name === undefined || name === null ? "" : name));
  if (chars.length <= SKILL_NAME_MAX_CHARS) return chars.join("");
  return `${chars.slice(0, SKILL_NAME_MAX_CHARS).join("")}…`;
}

/** 技能**三态**的徽标文案（M6 票 19；`player.skills[].state` 是稳定报文值）。
 *
 * - `suppressed` = **失效**：有但被挡住（实例还在，作用域到期恢复）；
 * - `lost` = **失去**：没了（实例不再存在且不可恢复）；
 * - `active`（或缺字段）= 不出徽标，不制造噪声；未登记的值同样不出字（fail-closed）。
 *
 * 文案只住这一处：武将详情与技能按钮区读同一份，两处不会各写一套。
 */
const SKILL_STATE_LABELS = { suppressed: "失效", lost: "失去" };

function skillStateLabel(skill) {
  return SKILL_STATE_LABELS[(skill && skill.state) || ""] || "";
}

/** ☆ 技能标记（M6 票 19）：觉醒后由某条觉醒技**获得**的技能（服务端 `star`）。
 *  未觉醒时它根本不在清单里（载体解析的事实），故这里只负责"出现之后怎么标"。 */
function skillStarLabel(skill) {
  return skill && skill.star ? "☆" : "";
}

/** 技能目录行的检索判据（M7 票 01 / 02 **共用这一份**）：技能名 / 拥有者 / id 子串，
 *  大小写不敏感（中文名与 id 用同一条规则，不另写第二份）。
 *
 *  `needle` 原样收（内部 `trim` + `toLowerCase`），**空串 = 不命中**——「空串 = 全部」是
 *  价值表的筛选策略、「空串不列」是技能选择器结果列表的策略，两条策略各自住在调用方；
 *  这里只回答"这一行命不命中这次检索"。
 */
function skillRowMatchesQuery(row, needle) {
  const text = String(needle === undefined || needle === null ? "" : needle).trim().toLowerCase();
  if (!text) return false;
  return [row.name, row.owner, row.id]
    .map((value) => String(value === undefined || value === null ? "" : value).toLowerCase())
    .some((value) => value.includes(text));
}

/** 武将目录行的检索判据（M7 打磨批后续）：**中文名 / 真名 / id** 子串，大小写不敏感。
 *
 *  与 :func:`skillRowMatchesQuery` 同姿态：`needle` 原样收（`trim` + `toLowerCase`）、
 *  **空串 = 不命中**（"空串不列"是编辑器结果列表的策略，住在调用方）。真名进检索是为了
 *  同一个中文名的标准 / 界两版能一起筛出来（「关羽」同时命中「关羽」与「界关羽」）。
 *
 *  **开局页将池的筛选不走这一份**：那是 `lobby.js:poolVisibleRows`，口径是"只查版本显示名、
 *  不查真名、不查 id"（ui-one-screen 票 04 / spec §8 R3）；两者不是同一件事，别合并。
 */
function heroRowMatchesQuery(row, needle) {
  const text = String(needle === undefined || needle === null ? "" : needle).trim().toLowerCase();
  if (!text) return false;
  return [row.name, row.true_name, row.id]
    .map((value) => String(value === undefined || value === null ? "" : value).toLowerCase())
    .some((value) => value.includes(text));
}

/** 武将 id → 中文名：目录（`GET /api/heroes`，标准 + 界版的启用并集）是服务端唯一的
 *  名单来源（M6 票 19）。服务端已把 `hero_name` 翻好；这里只服务**旧载荷 / 合成视图**
 *  （没有 `hero_name`）与回放页的座位名——缺目录 / 未知 id 时退回 id，**不编名字**。 */
function heroDisplayName(heroId) {
  if (!heroId) return "";
  for (const group of state.heroCatalog || []) {
    for (const version of group.versions || []) {
      if (version.id === heroId) return version.name;
    }
  }
  return String(heroId);
}

/** `Phase` 枚举的字面值 → 中文阶段名。
 *
 * 枚举值（`prepare` / `judge` / `draw` / `play` / `discard` / `finish`）是**稳定报文值**，
 * 改它就是改契约（还会波及记录流与基准），所以映射只住表现层这一处。
 * `null` 段也覆盖到：`phase` 可能为 `null`（回合之外）。
 */
const PHASE_LABELS = {
  prepare: "准备阶段",
  judge: "判定阶段",
  draw: "摸牌阶段",
  play: "出牌阶段",
  discard: "弃牌阶段",
  finish: "结束阶段",
};

function phaseLabel(phase) {
  if (!phase) return "—";
  return PHASE_LABELS[phase] || phase;
}

/** 走手选的询问类（出牌阶段 / 响应窗口 / 【闪】窗口 / 求桃窗口）。
 *
 * 弃牌阶段的交互是**另一条**手选路（点手牌收进待弃置集合，没有目标要选），
 * 由 :func:`isDiscardPick` 单独认出来——它不进这里，免得 `pickerSeats` 去读候选索引。
 * 其余询问各走自己的专用面（选择面 / 排列 / 技能直提 / 小选项组），**没有**候选列表逃生梯。
 *
 * 求桃（W4-fix-3）：`legal_actions` 里是**真【桃】**的使用（急救转化桃已收回到技能入口，
 * `spec.md` §1 裁定 A），故"点手牌【桃】= 选中对应候选"；目标恒为濒死者，由候选的
 * `combos` 自动选中。**只加可点，不改候选面**。
 */
const HAND_PICK_KINDS = ["PLAY_PHASE", "RESPOND", "DODGE", "PEACH"];

/** `seat:` 前缀 = **跨语言副本**（W6-07 / 评审 J4）。
 *
 * 规范声明住 `sgs.skills.flow.SEAT_PREFIX`（经公开入口 `sgs.skills` 给接入层用）；JS 与
 * Python 之间没有共享常量的通道，故这里是**唯一**的 JS 副本，全文件只此一处字面量。
 * 改前缀 = 两头一起改。
 */
const SEAT_PREFIX = "seat:";

/** `"free"` = 自由切分的**线上取值**（`DeckTopArrange.split` 的 `FREE_SPLIT`，W6-07 / J5）。
 *
 * 与 Python 的 `sgs.skills.FREE_SPLIT` 同一个值、同一处语义（投影原样转发）；同
 * `SEAT_PREFIX`，跨语言只能各留一份常量，别在别处再写字符串字面量。
 */
const FREE_SPLIT = "free";

/** 事件回放的步长档位（毫秒）：每一条事件在事件流 / 效果区停留的**基准**。
 *
 * 报障 3：AI 一回合的结算在一次响应里全部返回，界面**一次性**画完，于是【杀】【闪】
 * 【桃】在效果区一闪而过。改成逐条回放后，牌会在效果区停满一个步长。
 * **严格顺序**（用户裁定）：这一批播完才提交新的快照与询问，故播放期间禁掉提交。
 *
 * U4-02（spec D7 / D8）：整条记录的间隔不再等于固定步长，而是
 * `base + dur(记录) × (base / 100)`（`session.js:delayOf`）——`base` 既是**下限**，
 * 也是该条动画的**缩放因子**（50ms 档 = 0.5×，300ms 档 = 3×）；没有动画的记录只吃 `base`。
 *
 * 步长改成牌桌上的按钮（0.03–0.3 秒五档，点一下换一档）；缺省 **0.1 秒**，
 * **不记住**——刷新/换局回默认（`anim.ini` 的 `base_step` 只决定加载时的初始档），
 * 故它只住内存（`state.eventDelayMs`），不落 localStorage。
 */
const DELAY_STEPS_MS = [30, 50, 100, 200, 300];

const state = {
  sessionId: null,
  cursor: -1,
  logSeq: 0,
  // ui-live-refresh 票 02：**显示事实**的投递游标（= 服务端 `display_facts` 的**条数**，
  // 不是记录序号）。取增量时原样带回 `&display=`，服务端据此只发还没投递过的那几条。
  // 为什么不用记录游标：一条显示事实可以**不伴随任何新记录**（例如回合末恢复区域），
  // 用 `seq > after` 判会既重发又漏发。
  displaySeq: 0,
  view: null,          // 服务端最近一次下发的会话视图（**权威**提交视图）
  liveView: null,      // U3-05：回放期间逐事件派生的视图副本（D11；提交时被权威快照覆盖）
  // ai-qeval 票 08：只读观战（会话载荷的 `watch` 块；普通会话 = null）。非空 ⇒ 牌桌只读
  // （`selectionEnabled` 关掉全部选择入口）、题注条出题注 /「继续」、询问面不铺可点控件。
  watch: null,
  focusCardId: null,   // **焦点**：正在挑目标的那张候选牌（再点一次取消）
  selectedTargets: [], // 已选目标座位
  selectedOption: null,// 内部选中态：选中的 legal_action 下标（技能 / 小选项 / 右端动作）
  picks: [],           // 手选槽位下标 / 弃牌 card_id / 提供面的面内位置
  // hand-stack 票 03（spec §3.2）：弃牌阶段的**保留模式**。false = 点手牌 = 选要弃置的牌
  // （今天的行为）；true = 点手牌 = 我要留下这张，提交时送补集。只在 `pending.pickable`
  // 在场且 `0 < 留 < 弃` 时出现入口；`picks` 永远只表示"我点过的牌"，**切换模式即清空**。
  // 与 `picks` 同生共死：`session.js:resetSelection` 一处清掉。
  keepMode: false,
  // 排列（W6-03 / 票 01）：{key,cards,count,free,fixed,top,bottom,selected,dragging,
  // dragNode,nodes,preview,geometry}；后四个是拖拽期的纯 DOM 引用 / 折叠几何，不进载荷。
  arrange: null,
  preactivation: null, // 预发动（W4-1）：{skillId,name,steps,answers,cursor}；本地态，取消零提交
  // qunying 票 11：已经**自动展开**过的那一问（`pending.seq`）。引擎点名（`pending.auto_start`）
  // 的清单只在第一次渲染时摊开；玩家取消之后同一份询问的轮询重绘不再顶开。换会话作废
  // （询问序号跨局会重复），见 `session.js:commitView`。
  preactivationAutoSeq: null,
  convertSkill: null,  // 转化技"挑来源牌"模式（【龙胆】）：正在等玩家点一张可转化的手牌
  playback: null,      // 事件回放：{body, records, index, querySeat, live}
  eventDelayMs: 100,   // 回放步长（牌桌按钮切档）；缺省 0.1s **不随档位表首位走**
  effectCards: [],     // 效果区里当前可见的牌；回放期间由 card_move delta 逐事件派生
  revealedCards: [],   // M5-08a：公开亮牌（card_reveal delta / pending.reveal）；按帧在舞台显示
  targetLines: [],     // U3-03：正在播的目标线（{node, from, to, enteredAt}）；由 effects.js 维护
  skillEvents: [],     // U3-04：随视图下发、尚未到 seq 的技能发动（{seq, seat, skill_id, name, targets}）
  // chain-death-voices 票 03：随视图下发、尚未到 seq 的卡牌使用 / 打出事实
  // （{seq, seat, card_type, card_name, gender, virtual}）——回放到那条记录的 seq 才出声。
  cardEvents: [],
  processingProducts: {}, // U1-07：来源实体牌组 → 正在结算的虚拟 / 转化产物（快照派生）
  timer: null,
  // U1-03：倒计时的本地锚点。服务端的 `pending_since` 是单调时钟，浏览器不能直接比；
  // 这里只记**第一次见到这个询问序号**的本地时刻，轮询刷新同一询问时不重置。
  pendingClock: { seq: null, receivedAt: 0 },
  // U2-07（spec D9.3）：观星排列到时限**由前端代答一次当前排列**——本仓「前端不代答」
  // 纪律的唯一例外。这里只记"已经自动提交过哪一问"（`pending.seq`）：重复的倒计时
  // tick / 重复渲染不会发第二次；网络失败也不重试（服务端超时兜底）。
  arrangeAutoSeq: null,
  // 票 01：涉猎的"提交 / 放弃 / 超时"同义——到时限前由前端提交**当前选择**（与观星同一
  // 个提前量）。`suitAutoSeq` 记"已经自动提交过哪一问"；`suitResult` 是提交成功后本地的
  // 2.5 秒结果态（`{cards, picked, until, title}`，仅发动者的屏幕）。
  suitAutoSeq: null,
  // 票 05：计数式分配（`DISTRIBUTE`）的本地计数 `{seq, counts: {seat: n}}`；
  // 超时由前端把**当前计数**提交出去（与服务端全 0 兜底同一条语义）。
  distribution: null,
  distributionAutoSeq: null,
  suitResult: null,
  suitResultTimer: null,
  // U2-06：询问弹窗（`#t-dialog`）的本地态。`kind` = `stepDialogKind()` 的种类或
  // `"preactivation"`（预发动清单借同一个容器，但仍是牌桌表面）；`key` = 当前窗口实例
  // （同一问的重复渲染保留折叠，换问关旧开新）；`collapsed` 只改遮挡、不参与只读判据。
  // `persistent` = 五谷整段结算的**持久展示**（review-fix / D4）：这一步的表面是牌桌
  // （无懈 / 反无懈的 RESPOND）但结算帧还活着，窗口只展示亮牌 + 目标条；它不进只读判据。
  // `hintOverride` = 持久展示时标题条要镜像的步骤提示（普通模式为 null，读 `#t-target-hint`）。
  dialog: {
    open: false,
    collapsed: false,
    kind: null,
    key: null,
    persistent: false,
    hintOverride: null,
  },
  // U1-06：武将详情是**唯一**可叠加的检视窗（独立的 `#t-modal`），`heroSeat` 记座位：
  // 它独立于询问，右键任何武将块都能开；开合不改变只读态。
  modal: { heroSeat: null },
  runs: [],
  replay: null,
  heroCatalog: [],     // 将池目录：按真名分组的启用版本（`GET /api/heroes`；票 13 起分组）
  // hero-portraits 票 02：立绘索引 = **显示名称** → `{portrait: <相对路径>|null, author: <str>}`。
  // 唯一真源是 `GET /api/portraits`（票 01 的服务端口，每次调用现扫盘）；前端只缓存这一份，
  // 不派生第二份（`author` 逐字、`portrait` 原样拼 `/art/`）。缺表 / 拉失败 = 空表（全空位）。
  portraits: {},
  heroPools: null,     // 将池预设的本地编辑态 `{slots, active, selected}`（票 13；服务端存档在 runs/）
  deckCatalog: [],     // 牌堆档位列表（`GET /api/decks`）；标签 / 说明也由服务端下发
  // M7 票 20：剧本模式开局页的本地态（`script-lobby.js` 是唯一读写方；票 21 / 22 接着读
  // `board` / `runId`）。`save` = `GET /api/script-save` 的原样回包（三态 + 摘要 + revision），
  // 前端不派生第二份状态；`scripts` = `POST /api/script-roster` 的剧本清单（每项自带
  // 3 名初始角色候选）。`overwrite` 只记住"这次「新剧本」是在覆盖旧档"（票 03 C 起覆盖 =
  // 先删档再建档，这个标记只为流程记账，不再进建档载荷）。
  script: {
    save: null,
    scripts: [],
    scriptId: null,
    roster: [],
    hero: null,
    board: null,
    runId: null,
    revision: null,
    overwrite: false,
    pickerOpen: false,
    busy: false,
    confirm: null,     // 打开中的确认框种类：null / "overwrite" / "exit" / "pick" / "relic" / "result"
    // M7 票 01：`GET /api/skill-catalog` 的 `{id → 目录行}`（编辑器 / 价值表进页各填一次；浮层的
    // **第二目录来源**，棋盘 / 牌桌仍以棋盘体目录为准）。null = 还没取到 / 取失败（选择器禁用）。
    catalog: null,
    // M7 票 22（`script-loadout.js` 是唯一读写方）：整备面的选中格 / 拖拽起点 / 商店购物车
    // 与打开中的结算流程（都是**显示态**，没有一格是规则判据）。
    loadout: null,
    // M7 票 23：从棋盘进来的那场战斗（`{sessionId, runId, nodeId}`；null = 不在剧本战斗里）。
    // 牌桌上"回棋盘结算"的出口只读它，**不是**规则判据——胜负由服务端从记录流判。
    battle: null,
    // M7 票 25（`script-editor.js` 是唯一读写方）：编辑器本地态——整库（服务端落盘后的
    // dump）/ revision / 校验面板的 `errors` / 当前表与选中项 / 表单草稿 / 拖拽起点。
    // 全部是**显示态**，没有一格是规则判据；`library` 只来自服务端回包，前端不镜像第二份。
    editor: null,
    // M7 票 02（`script-values.js` 是唯一读写方）：技能价值表视图的本地态——
    // `{payload, slot, search, kings, busy, hint, error}`。`payload` 是服务端载荷原样，
    // 筛选 / 正在编辑的槽都是显示态，**不落盘**（写盘只有「保存到槽位」那一条 POST）。
    values: null,
  },
  logRecords: [],
  lastQuerySeat: null, // 事件流里"上一条询问的 actor"（action 记录靠它归属）
  narrative: [],       // U1-05：服务端下发的叙事条目（简易事件流；按 seq 升序）
  narrativeShown: 0,   // 已经铺进 DOM 的叙事条目数（增量 / 切换详略时接着铺）
  lastRejectReason: "",   // 已收到的全部下发记录（切换详略时重画用）
  // U2-03：提交在飞时冻结提示区四键。`actionFreeze` = 点击前四键的 disabled / hidden /
  // 文案快照（失败时原样恢复）；`submitBusy` = 有 POST 在飞（挡住重复提交与轮询重绘）。
  submitBusy: false,
  actionFreeze: null,
  // table-ux-overhaul 票 15：自家手牌选牌面的**合法性预览**本地态（`candidates.js` 的
  // `ownPickPreview*` 是唯一读写方）。`seq` = 这份态属于哪一问；`asked` = 回包是按哪一组
  // picks 问的（升序逗号分隔，`null` = 还没有回包）；`disabled` = 服务端回的 `slot:N`
  // 禁用集；`key` / `version` / `timer` 是"同一状态只问一次 + 丢弃过期回包"的那套账；
  // `error` / `retryAt` 是 fail-closed 态与重问间隔。**不进任何载荷**。
  ownPickPreview: {
    seq: null, asked: null, key: null, disabled: null,
    canSubmit: false, canAdvance: false, error: false,
    version: 0, timer: null, retryAt: 0,
  },
};

/* ------------------------------------------------------------------ 网络 */

async function api(path, options) {
  const response = await fetch(path, options);
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch (e) { body = { error: text }; }
  if (!response.ok) {
    const error = new Error((body && body.error) || `HTTP ${response.status}`);
    error.status = response.status;
    error.body = body;
    throw error;
  }
  return body;
}

const post = (path, payload) => api(path, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(payload || {}),
});

/** 立绘索引（hero-portraits 票 02）：拉**一次** `GET /api/portraits`，缓存进 `state.portraits`。
 *
 * 键 = **显示名称**（与 `/api/heroes` 的 `version.name` 同源），值 = 票 01 那条记录
 * `{portrait: <相对 portraits 根的路径>|null, author: <str>}`。前端零正则、零拼接：路径原样
 * 拼 `/art/`、作者原样进节点（票 01 的 `## Answer` 已定"作者非空时逐字节原样返回"）。
 *
 * **fail-open 是判据**（spec §3.8 / 票 02）：拉失败 / 回包形状不对 / 出厂就没有 `pic/` 目录
 * ⇒ 空表，**每一块武将都退回等大空位**；不抛、不写提示。立绘是锦上添花，"没有图"与"没有
 * 这张表"必须长得一模一样。到货后重画右栏：本请求与 `/api/heroes` 并行，谁后到都要重画
 * 一次（`main.js:wire()` 在启动时与 `loadHeroCatalog()` 一起调）。
 */
async function loadPortraitIndex() {
  let heroes = {};
  try {
    const body = await api("/api/portraits");
    const table = body && body.heroes;
    if (table && typeof table === "object" && !Array.isArray(table)) heroes = table;
  } catch (error) {
    heroes = {};   // fail-open：立绘缺一张不该让开局页任何一块报错
  }
  state.portraits = heroes;
  renderLobbyHeroPanel();
  return heroes;
}

/** 立绘索引里某条记录：键 = **显示名称**（首页 `/api/heroes` 的 `version.name`、座位载荷的
 *  `player.hero_name` 同源）。缺表 / 名字为空 / 形状不对 ⇒ `null`（调用方一律当"无图"）。
 *
 * 首页、详情窗与**牌桌武将块**共用这一份查表（hero-portraits 票 02 立的 `.portraits`
 * 是唯一索引；票 03 只加这一口按名字的读法，不建第二份表）。2026-12-04 用户改判：
 * 牌桌要立绘，且是局部放大的特写——取景参数见下面 `HERO_CROP_*`。
 */
function portraitEntryFor(name) {
  if (!name) return null;
  const table = state.portraits;
  if (!table || typeof table !== "object") return null;
  const entry = table[String(name)];
  return entry && typeof entry === "object" ? entry : null;
}

/** 立绘盒子：有图 ⇒ 一张 `<img>`；无图 ⇒ **同一个盒子的空位态**。
 *
 * 两态共用同一个盒子与同一套 class，只差 `data-empty` 一个属性 ⇒ 有图 / 无图两局版式不跳。
 * **空位分支在造 `img` 之前返回**：没有 `<img>` 就没有图片请求（行为判据，不是观感）。
 * 全前端只有这一处给首页 / 详情造 `<img>`（票 02 / 票 05 两个落点）；牌桌不调它——
 * 牌桌的立绘层走 `applyHeroPortrait`（CSS background，重绘不重新解码，见下）。
 * `boxClass` **由调用方显式给**：两个落点各写自己的 class。
 */
function fillPortraitBox(box, name, boxClass) {
  if (!box) return null;
  box.innerHTML = "";
  box.className = boxClass;
  const entry = portraitEntryFor(name);
  const path = entry && entry.portrait;
  if (!path) {
    box.setAttribute("data-empty", "1");
    return null;
  }
  box.removeAttribute("data-empty");
  const img = document.createElement("img");
  img.src = `/art/${encodeURI(String(path))}`;
  img.alt = name ? `${name} 立绘` : "立绘";
  img.loading = "eager";
  img.decoding = "async";
  box.appendChild(img);
  return img;
}

/* ------------------------------------------------------- 牌桌立绘特写（2026-12-04）

   用户口径（2026-12-04 验收前）：牌桌武将块**要**放立绘，但不是整张立绘缩小铺满——
   要「局部放大」的特写；放大位置（以及缩放）在**开局页**调，调完**保持**。

   数据面只有一条：站位的**显示名称**（`player.hero_name` / `version.name`，与
   `/api/portraits` 的键同源），值是 `{zoom, x, y}`。

   **真源是服务端**（用户 2026-12-04 第 3 条）：`GET/PUT /api/hero-crops`，落在
   `state/hero-crops.json`（gitignored、与 `runs/` 分家）。起因是 localStorage 按
   `scheme://host:port` 分区，而验收窗口每次都换端口 ⇒ 调好的取景"换个窗口就没了"。
   `localStorage['sgs.heroCrops.v1']` 降级为**离线兜底**：服务端读不动时仍按本地画；
   服务端是空表而本地有数据时**自动上推一次**（把此前调好的那批带回来）；此后写路径
   两边都写（本地立即生效、服务端防抖 300 ms 整表覆盖）。

   渲染只用 **CSS background**：`background-size: zoom×100% auto` + `background-position:
   x% y%`。不用 `<img>` 的理由有两条——
   ① 牌桌每次 `renderTable` 都会重建座位节点，`<img>` 会重新走一遍解码 / 布局，实机上
      看得到一帧发糊；背景图走浏览器缓存，重贴不闪。
   ② 特写是「按比例放大 + 取景」，background 的 size/position 正好是这两个数，不需要
      transform（transform 缩放还会让栅格重采样，糊得更明显）。

   **源图不够大时封顶**（2026-12-05 用户选 A）：`zoom` 是**请求倍率**，照存、照回填滑块，
   不动用户调好的数；真正画的时候再按「源图像素够不够」压一档——铺满 `zoom × 框宽` 个
   CSS px、按 DPR 栅格化 ⇒ 要 `zoom × 框宽 × DPR` 个源图像素才 1:1，源图更小就只能放大
   （发糊）。有效倍率见 `heroCropEffectiveZoom`（纯函数），读数写在特写层的 `data-crop-*`
   上，开局页面板用 `heroCropReadoutText` 把「请求 → 实际」和源图宽一起写出来。参考框宽取
   三种特写面里最宽的**自己那块**（`HERO_CROP_REFERENCE_DSUS`）。

   缺图（索引里没有 / 没有索引）⇒ `data-empty="1"`，块面回纸色 + 姓氏单字水印；不发请求。
*/

const HERO_CROP_DEFAULT = Object.freeze({ zoom: 1.6, x: 50, y: 8 });
const HERO_CROP_KEY = "sgs.heroCrops.v1";
const HERO_CROP_ENDPOINT = "/api/hero-crops";
const HERO_CROP_PUSH_DELAY = 300;
const HERO_CROP_ZOOM_MIN = 1;
const HERO_CROP_ZOOM_MAX = 2.2;
let heroCropCache = null;
let heroCropPushTimer = null;
let heroCropServerReady = false;
let heroCropDirty = false;

function heroCropNumber(value, low, high, fallback) {
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  return Math.min(high, Math.max(low, number));
}

/** 一条特写参数的**形状归一**（读数只认 `{zoom, x, y}` 三个数）。缺项 / 越界一律回默认。 */
function normalizeHeroCrop(raw) {
  const source = raw && typeof raw === "object" ? raw : {};
  return {
    zoom: heroCropNumber(source.zoom, HERO_CROP_ZOOM_MIN, HERO_CROP_ZOOM_MAX, HERO_CROP_DEFAULT.zoom),
    x: heroCropNumber(source.x, 0, 100, HERO_CROP_DEFAULT.x),
    y: heroCropNumber(source.y, 0, 100, HERO_CROP_DEFAULT.y),
  };
}

/** 全部特写的本地表（按显示名称）。解析失败 = 空表（fail-open：缺一条只影响那一张特写）。 */
function heroCropTable() {
  if (heroCropCache) return heroCropCache;
  let parsed = {};
  try {
    parsed = JSON.parse(localStorage.getItem(HERO_CROP_KEY) || "{}") || {};
  } catch (error) {
    parsed = {};
  }
  heroCropCache = parsed && typeof parsed === "object" ? parsed : {};
  return heroCropCache;
}

/** 把内存里的表写回 localStorage（**离线兜底**那一份）。存不下（隐私模式）不抛。 */
function heroCropStoreLocal() {
  try {
    localStorage.setItem(HERO_CROP_KEY, JSON.stringify(heroCropTable()));
  } catch (error) {
    /* fail-open：存不下也要让本局看到调整后的效果 */
  }
}

/** 整表 → 服务端载荷（形状只取 `{zoom, x, y}` 三个数，归一走 `normalizeHeroCrop`）。 */
function heroCropPayload() {
  const table = heroCropTable();
  const payload = {};
  for (const name of Object.keys(table)) payload[name] = normalizeHeroCrop(table[name]);
  return payload;
}

/** 立即把整表推给服务端（**防抖的收尾**由 :func:`scheduleHeroCropPush` 负责）。
 *
 * fail-open：推失败不提示、也不回滚本地——离线时照旧只住 localStorage，下次启动
 * :func:`loadHeroCrops` 发现服务端是空表还会再补一次。
 */
function pushHeroCrops() {
  const payload = heroCropPayload();
  const request = api(HERO_CROP_ENDPOINT, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (request && typeof request.catch === "function") request.catch(() => {});
  return request;
}

/** 调参时就地安排一次**防抖**上推（300 ms：拖动 / 滚轮的连续变化合成一次写盘）。
 *
 * 服务端那张表还没读回来时**先不推**：``PUT`` 是整表覆盖，拿一份只有本地的表推上去
 * 会抹掉服务端上别的武将（:func:`loadHeroCrops` 收尾时会按 :data:`heroCropDirty` 补推）。
 */
function scheduleHeroCropPush() {
  if (!heroCropServerReady) return;
  if (heroCropPushTimer) clearTimeout(heroCropPushTimer);
  heroCropPushTimer = setTimeout(() => {
    heroCropPushTimer = null;
    heroCropDirty = false;
    pushHeroCrops();
  }, HERO_CROP_PUSH_DELAY);
}

/** 开局页启动时拉一次 `GET /api/hero-crops`，把服务端那张表合并进本地表。
 *
 * 合并口径：**服务端赢**（它才是跨端口 / 跨重启活下来的那份）。
 * 迁移口径（用户 2026-12-04）：服务端**空表**而本地有数据 ⇒ 自动 `PUT` 上推一次，
 * 把用户此前调好的那批带回来（旧端口那台 origin 的 localStorage 里还留着）。
 *
 * 失败（服务未起 / 断网）⇒ 什么都不改，纯本地模式（与加这条之前一模一样）。
 */
async function loadHeroCrops() {
  let server = null;
  try {
    server = await api(HERO_CROP_ENDPOINT);
  } catch (error) {
    return null;
  }
  if (!server || typeof server !== "object" || Array.isArray(server)) return null;
  const table = heroCropTable();
  const names = Object.keys(server);
  heroCropServerReady = true;
  if (!names.length) {
    // 服务端还是空的：把本地这份（如果有）推上去，否则下次换端口还是会"丢"。
    if (Object.keys(table).length || heroCropDirty) scheduleHeroCropPush();
    return table;
  }
  for (const name of names) table[name] = normalizeHeroCrop(server[name]);
  heroCropStoreLocal();
  // 读回之前已经调过的（:data:`heroCropDirty`）：合并完再补推一次，不丢。
  if (heroCropDirty) scheduleHeroCropPush();
  return table;
}

/** 某位武将的特写参数；没有存过 ⇒ 默认（脸胸在框内、头不被上边框带吃掉）。 */
function heroCropFor(name) {
  if (!name) return { ...HERO_CROP_DEFAULT };
  return normalizeHeroCrop(heroCropTable()[String(name)]);
}

/** 保存一位武将的特写参数（返回归一后的值）。存不下（隐私模式）只留内存，不抛。
 *
 * 两处都写：localStorage **立即**（本局 / 离线也生效）+ 服务端**防抖 300 ms**
 * （跨端口 / 重启活下来的那一份，见 :func:`scheduleHeroCropPush`）。
 */
function saveHeroCrop(name, crop) {
  if (!name) return null;
  const value = normalizeHeroCrop(crop);
  const table = heroCropTable();
  table[String(name)] = value;
  heroCropDirty = true;
  heroCropStoreLocal();
  scheduleHeroCropPush();
  return value;
}

/* ---- 封顶：源图像素不够时不放大（请求倍率照存，只压**画**的那一档） ----
 *
 * 三种特写面（牌桌自己 183.08 dsu / 环上对手 ≈ 137.8 dsu / 开局页预览 69 dsu）共用同一个
 * 有效倍率，故参考宽只看**最宽的那一档**：自己那块够 1:1，小面自然也不会糊，且同一张源图
 * 在牌桌与开局页预览上的取景一模一样（预览 = 牌桌上看到的样子）。
 */

/** 参考框宽（设计单位）：自己的武将块 = 330 dsu × (1 − 44.52%) = 183.08 dsu。
 *
 * 330 住 `style.css` 的 `.seat.self`，44.52% 住 `.self .side-block`；`tests/test_web_static.py`
 * 按这两条 CSS 把这个数算一遍，两边对不上会红。
 */
const HERO_CROP_REFERENCE_DSUS = 183.08;
/** 设计画布宽（`--dsu = 100cqw / 1600`，见 `style.css` 的 `.design-canvas`）。 */
const HERO_CROP_DESIGN_WIDTH = 1600;
/** 窗口变了以后重贴特写的防抖（拖动窗口时别每帧重写 CSS 变量）。 */
const HERO_PORTRAIT_RESIZE_DELAY = 150;
/** 登记表上限：牌桌 8 席 + 开局页预览 + 一点余量，够重贴全部在屏的特写层。 */
const HERO_PORTRAIT_TRACK_LIMIT = 48;
let heroPortraitRefWidth = 0;            // 壳宽（CSS px）；0 = 还没量到
let heroPortraitNaturalWidths = null;    // Map: 立绘路径 → 源图宽（0 = 解码失败 / 未知）
let heroPortraitNaturalPending = null;   // Set: 正在解码的路径
let heroPortraitBoxes = null;            // 列表: {box, name}（源图到货 / 窗口变了要重贴）
let heroPortraitRefreshListeners = [];   // 重贴之后的回调（开局页面板的读数跟着变）
let heroPortraitResizeTimer = null;
let heroPortraitResizeWired = false;

function heroPortraitDpr() {
  const dpr = Number(window.devicePixelRatio);
  return dpr > 0 ? dpr : 1;
}

/** 壳宽（CSS px）：牌桌壳与开局页画布是同一条 16:9 公式，量看得见的那个。
 *  两个都量不到（都隐藏）⇒ 沿用上一次的读数；一次都没量到 ⇒ 0（不封顶，与加封顶前一样）。 */
function heroPortraitShellWidth() {
  for (const id of ["table-shell", "view-lobby"]) {
    const shell = $(id);
    const width = Number(shell && shell.clientWidth) || 0;
    if (width > 0) return width;
  }
  return 0;
}

function heroPortraitReferenceWidth() {
  const shell = heroPortraitShellWidth();
  if (shell > 0) {
    heroPortraitRefWidth = shell;
    return shell;
  }
  // 三个页面都不在屏上（回放页 / 剧本页）时壳宽量不到：按 `style.css` 的同一条 16:9 公式算。
  // 这条与 `--dsu` 一样只在"壳"这一层读视口；画布内的几何仍走 dsu / 百分比。
  const viewport = Math.min(
    Number(window.innerWidth) || 0,
    (Number(window.innerHeight) || 0) * (16 / 9),
  );
  return viewport > 0 ? viewport : heroPortraitRefWidth;
}

/** 参考框宽（CSS px）= 壳宽 × 183.08 / 1600；壳宽与视口宽都量不到 ⇒ 0（不封顶）。 */
function heroPortraitReferenceBoxWidth() {
  const shell = heroPortraitReferenceWidth();
  if (!(shell > 0)) return 0;
  return (shell / HERO_CROP_DESIGN_WIDTH) * HERO_CROP_REFERENCE_DSUS;
}

/** 有效倍率（纯函数）：请求倍率按源图像素封顶。
 *
 * 铺满 `zoom × 框宽` 个 CSS px、浏览器按 DPR 栅格化 ⇒ 要 `zoom × 框宽 × DPR` 个源图像素才
 * 1:1；源图更小就只能被放大（发糊）。下限仍是 1（`normalizeHeroCrop` 的口径）——连 1:1 都
 * 不够时再缩就连框都铺不满，宁可糊一点也不能露底。
 * 框宽 / DPR / 源图宽任一是 0（还没布局 / 还没解码）⇒ 不封顶，按请求画。
 */
function heroCropEffectiveZoom(requested, elementWidth, dpr, naturalWidth) {
  const want = heroCropNumber(
    requested, HERO_CROP_ZOOM_MIN, HERO_CROP_ZOOM_MAX, HERO_CROP_DEFAULT.zoom,
  );
  const width = Number(elementWidth);
  const ratio = Number(dpr);
  const natural = Number(naturalWidth);
  if (!(width > 0) || !(ratio > 0) || !(natural > 0)) return want;
  const cap = natural / (width * ratio);
  return Math.max(HERO_CROP_ZOOM_MIN, Math.min(want, cap));
}

/** 面板读数（纯函数）：没封顶 = `2.20× · 50 / 8`；封顶了把两档与源图宽一起写出来。 */
function heroCropReadoutText(crop, effective, naturalWidth) {
  const view = normalizeHeroCrop(crop);
  const zoom = Number(effective);
  const natural = Number(naturalWidth);
  if (!(zoom > 0) || zoom >= view.zoom - 0.005) {
    return `${view.zoom.toFixed(2)}× · ${Math.round(view.x)} / ${Math.round(view.y)}`;
  }
  const source = natural > 0 ? ` · 源图 ${Math.round(natural)}px 不够` : "";
  return `${view.zoom.toFixed(2)}× → ${zoom.toFixed(2)}×${source}`;
}

/** 源图宽（px）。第一次问就发一次解码（同一个 `/art/` URL ⇒ 命中浏览器缓存），解完把已登记
 *  的特写层全部重贴一次。未知 / 解码失败 ⇒ 0（不封顶）；烟测垫片没有 `Image` ⇒ 也是 0。 */
function heroPortraitNaturalWidth(path) {
  const key = String(path || "");
  if (!key) return 0;
  if (!heroPortraitNaturalWidths) heroPortraitNaturalWidths = new Map();
  if (heroPortraitNaturalWidths.has(key)) return heroPortraitNaturalWidths.get(key);
  if (typeof Image !== "function") return 0;
  if (!heroPortraitNaturalPending) heroPortraitNaturalPending = new Set();
  if (!heroPortraitNaturalPending.has(key)) {
    heroPortraitNaturalPending.add(key);
    const image = new Image();
    image.onload = () => {
      heroPortraitNaturalPending.delete(key);
      heroPortraitNaturalWidths.set(key, Number(image.naturalWidth) || 0);
      refreshHeroPortraits();
    };
    image.onerror = () => {
      heroPortraitNaturalPending.delete(key);
      heroPortraitNaturalWidths.set(key, 0);
    };
    image.src = `/art/${encodeURI(key)}`;
  }
  return 0;
}

/** 登记一个特写层（源图解码完 / 窗口尺寸变了要按新读数重贴）。
 *
 * 座位节点每轮 `renderTable` 都重建：同一个 box 只留一条（重登记挪到队尾，最近画的最先保住），
 * 超过上限先剪断连的（真实 DOM 的 `isConnected`），垫片没有这个读数就丢最旧的那几条。 */
function heroPortraitTrack(box, name) {
  if (!heroPortraitBoxes) heroPortraitBoxes = [];
  const at = heroPortraitBoxes.findIndex((record) => record.box === box);
  if (at >= 0) heroPortraitBoxes.splice(at, 1);
  heroPortraitBoxes.push({ box, name: String(name || "") });
  while (heroPortraitBoxes.length > HERO_PORTRAIT_TRACK_LIMIT) {
    const stale = heroPortraitBoxes.findIndex((record) => record.box.isConnected === false);
    if (stale < 0) break;
    heroPortraitBoxes.splice(stale, 1);
  }
  if (heroPortraitBoxes.length > HERO_PORTRAIT_TRACK_LIMIT) heroPortraitBoxes.shift();
  return null;
}

/** 重贴全部已登记的特写层（重贴本身会重新登记同一个 box，不会越积越多）。 */
function refreshHeroPortraits() {
  if (heroPortraitBoxes && heroPortraitBoxes.length) {
    for (const record of [...heroPortraitBoxes]) {
      if (record.box && record.box.isConnected === false) continue;
      applyHeroPortrait(record.box, record.name);
    }
  }
  for (const listener of heroPortraitRefreshListeners) {
    if (typeof listener === "function") listener();
  }
  return null;
}

/** 注册一个「重贴之后」的回调（开局页面板的读数要跟着源图 / 窗口变）。 */
function heroPortraitOnRefresh(listener) {
  if (typeof listener === "function") heroPortraitRefreshListeners.push(listener);
  return null;
}

/** 窗口尺寸变了 ⇒ 壳宽变了 ⇒ 参考框宽变了：防抖重贴一次。 */
function heroPortraitWireResize() {
  if (heroPortraitResizeWired) return null;
  if (typeof window !== "object" || !window || typeof window.addEventListener !== "function") {
    return null;
  }
  heroPortraitResizeWired = true;
  window.addEventListener("resize", () => {
    // 壳宽变了 ⇒ 有效倍率要重算：重贴时现量（量不到的页面按 16:9 公式；都没有就沿用旧读数，
    // 宁可保守一点也不把封顶放开）。
    if (heroPortraitResizeTimer) clearTimeout(heroPortraitResizeTimer);
    heroPortraitResizeTimer = setTimeout(() => {
      heroPortraitResizeTimer = null;
      refreshHeroPortraits();
    }, HERO_PORTRAIT_RESIZE_DELAY);
  });
  return null;
}

/** 给特写层写一个内联样式：真实 DOM 走 `setProperty`（CSS 变量），DOM 垫片的 `style`
 *  只是普通对象（没有 setProperty）——垫片里赋值即可，既不让烟测抛错，也不假装有布局。 */
function heroPortraitStyleSet(box, prop, value) {
  const style = box && box.style;
  if (!style) return;
  if (typeof style.setProperty === "function") style.setProperty(prop, value);
  else style[prop] = value;
}

function heroPortraitStyleClear(box, prop) {
  const style = box && box.style;
  if (!style) return;
  if (typeof style.removeProperty === "function") style.removeProperty(prop);
  else delete style[prop];
}

/** 读数（诊断 / 烟测口径）：没有值就删掉那个属性，不假装知道。 */
function heroPortraitReadingSet(box, attr, value) {
  if (!box || typeof box.setAttribute !== "function") return;
  const number = Number(value);
  if (value === null || value === undefined || value === "" || !(number > 0)) {
    if (box.removeAttribute) box.removeAttribute(attr);
    return;
  }
  box.setAttribute(attr, String(value));
}

/** 特写层：有图 ⇒ 背景图 + 三个 CSS 变量（`--crop-zoom` 是**封顶后**的有效倍率）；无图 ⇒
 *  `data-empty="1"` + 姓氏单字。读数：`data-crop-zoom`（实际）/ `-requested`（请求）/
 *  `-capped="1"`（被封顶）/ `-natural-width`（源图宽）/ `-box-width`（参考框宽）/
 *  `-needed`（按请求倍率需要多宽的源图）。
 */
function applyHeroPortrait(box, name) {
  if (!box) return false;
  const text = String(name || "");
  box.setAttribute("data-initial", Array.from(text)[0] || "·");
  const entry = portraitEntryFor(name);
  const path = entry && entry.portrait;
  if (!path) {
    box.setAttribute("data-empty", "1");
    heroPortraitStyleClear(box, "background-image");
    heroPortraitStyleClear(box, "--crop-zoom");
    heroPortraitStyleClear(box, "--crop-x");
    heroPortraitStyleClear(box, "--crop-y");
    for (const attr of [
      "data-crop-zoom", "data-crop-zoom-requested", "data-crop-zoom-capped",
      "data-crop-natural-width", "data-crop-box-width", "data-crop-needed",
    ]) {
      if (box.removeAttribute) box.removeAttribute(attr);
    }
    return false;
  }
  const crop = heroCropFor(name);
  const natural = heroPortraitNaturalWidth(path);
  const boxWidth = heroPortraitReferenceBoxWidth();
  const dpr = heroPortraitDpr();
  const effective = heroCropEffectiveZoom(crop.zoom, boxWidth, dpr, natural);
  if (box.removeAttribute) box.removeAttribute("data-empty");
  heroPortraitWireResize();
  heroPortraitTrack(box, name);
  heroPortraitStyleSet(box, "background-image", `url("/art/${encodeURI(String(path))}")`);
  heroPortraitStyleSet(box, "--crop-zoom", String(effective));
  heroPortraitStyleSet(box, "--crop-x", `${crop.x}%`);
  heroPortraitStyleSet(box, "--crop-y", `${crop.y}%`);
  heroPortraitReadingSet(box, "data-crop-zoom", Number(effective.toFixed(3)));
  heroPortraitReadingSet(box, "data-crop-zoom-requested", crop.zoom);
  if (effective < crop.zoom - 0.005) box.setAttribute("data-crop-zoom-capped", "1");
  else if (box.removeAttribute) box.removeAttribute("data-crop-zoom-capped");
  heroPortraitReadingSet(box, "data-crop-natural-width", natural);
  heroPortraitReadingSet(box, "data-crop-box-width", Math.round(boxWidth));
  heroPortraitReadingSet(box, "data-crop-needed", Math.ceil(boxWidth * dpr * crop.zoom));
  return true;
}

/* ------------------------------------------------------------------ 视图 */

/** 页面各有一条顶栏、同一组导航三键（U2-01 / spec D7）。
 *
 * 同一页面里的 DOM id 必须唯一，故各页顶栏各用自己的前缀；**数组顺序就是顶栏里的
 * 显示顺序**（开局 / 牌桌 / 回放），所有页必须共用这一张表，改导航只改这里。
 * 牌桌沿用原有的 `nav-*`（旧全局 header 的 id），开局 / 回放 / 剧本棋盘页用
 * `<page>-nav-*`。M7 票 21 的棋盘是**第四个页面**（`view-script-board`，排在回放页之后）。
 */
const NAV_BUTTONS = {
  lobby: ["nav-lobby", "lobby-nav-lobby", "replay-nav-lobby", "script-board-nav-lobby",
    "script-editor-nav-lobby", "script-values-nav-lobby"],
  table: ["nav-table", "lobby-nav-table", "replay-nav-table", "script-board-nav-table",
    "script-editor-nav-table", "script-values-nav-table"],
  replay: ["nav-replay", "lobby-nav-replay", "replay-nav-replay", "script-board-nav-replay",
    "script-editor-nav-replay", "script-values-nav-replay"],
  "script-board": [
    "script-board-nav-lobby",
    "script-board-nav-table",
    "script-board-nav-replay",
  ],
  // M7 票 25：编辑器页的顶栏三键（作者面也是同一页壳，只是不挂玩家状态）。
  "script-editor": [
    "script-editor-nav-lobby",
    "script-editor-nav-table",
    "script-editor-nav-replay",
  ],
  // M7 票 02：技能价值表页的顶栏三键（与编辑器页同形）。
  "script-values": [
    "script-values-nav-lobby",
    "script-values-nav-table",
    "script-values-nav-replay",
  ],
};

/** 全部页面名（`show()` 的遍历次序 = 视图在 `index.html` 里的次序）。 */
const VIEW_NAMES = [
  "lobby", "table", "replay", "script-board", "script-editor", "script-values",
];

/** 「牌桌」能否点：只认有没有会话（建局成功后 `state.sessionId` 非空；刷新即丢，不落盘）。
 *
 * 各处顶栏的禁用态因此只有一个来源；`show()` 与建局成功都经这条函数同步。
 */
function syncNavState() {
  const enabled = state.sessionId !== null && state.sessionId !== undefined;
  for (const id of NAV_BUTTONS.table) {
    const button = $(id);
    if (button) button.disabled = !enabled;
  }
}

/** 页面级提示：全局 header 的 `#status` 随 U2-01 删除，提示就近写到**当前页面**已有的
 * 文本位（开局页 = 建局提示，牌桌 = 提示条右下的选择说明，回放页 = 空壳引导，
 * 剧本棋盘 = 棋盘提示行）。
 *
 * 只用于跨页可见的错误 / 终局提示；各页面自己的局部提示仍走各自的节点。
 */
function showPageNotice(text) {
  const target = $("view-replay").hidden === false ? $("r-empty-guide")
    : $("view-table").hidden === false ? $("t-choice")
      : $("view-script-board").hidden === false ? $("script-board-hint")
        : $("lobby-hint");
  if (!target) return;
  // 票 07：牌桌那一格是**有寿命**的页脚（唯一写入口在 `pending.js:setAskChoice`），
  // 逾期自己消失——否则一次跨页错误会一直挂在询问条右端，直到下一次重绘。
  if (target === $("t-choice")) {
    setAskChoice(text, ASK_CHOICE_VERDICT_TTL_MS);
    return;
  }
  target.textContent = text;
}

/** 切页：`show("lobby")` 与 `show("view-script-board")` 两种写法都认（`view-` 前缀可带可不带）。
 *
 * 页面名 → `view-<name>` 的 DOM、导航高亮、禁用态、墨底起停都只在这一处同步。
 */
function show(view) {
  const name = String(view || "").replace(/^view-/, "");
  for (const page of VIEW_NAMES) {
    const target = $(`view-${page}`);
    if (target) target.hidden = page !== name;
    // 当前页的导航键在每处顶栏里同步高亮；其它页的同一位置保持普通态。
    for (const id of NAV_BUTTONS[page] || []) {
      const button = $(id);
      if (!button) continue;
      const current = page === name;
      button.classList.toggle("on", current);
      if (current) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
  }
  syncNavState();
  // 离开回放页就停掉播放：定时器不该在看不见的页面上继续跑。
  if (name !== "replay") stopReplayPlay();
  // ink-table-skin 票 01：水墨底的帧循环跟着牌桌页走。看不见的页面上壳是 `[hidden]`
  // （`display: none`），画布尺寸归零——接着画只是白烧合成器，故切走即 pause。
  // 读 `window.SgsInkBg` 而不是裸名字：烟测垫片里 `window` 是个独立对象，模块挂在它上面。
  if (window.SgsInkBg) {
    if (name === "table") window.SgsInkBg.resume();
    else window.SgsInkBg.pause();
  }
  // U1-03 / U2-06：牌桌的三段布局不在屏幕上时，询问弹窗与武将详情都收起（不在别的页面上
  // 留一层遮罩）；回到牌桌时按当前询问重新挂上（预发动 / 排列的本地态不因切页丢失）。
  if (name === "table") {
    if (state.view) {
      syncDialog();
      syncHeroModal();
    }
  } else {
    closeModalForView();
  }
  // bug-batch 票 05（R14）：牌桌可见性变了——离开 = 暂停（轮询闸 + 倒计时冻结），回来 =
  // 结算离开时长并把剩余秒数还原。判据与实现住在 `session.js:noteTableVisibility`
  // （本文件先于它加载，故按名字取、只在切页这一刻调）。
  if (typeof noteTableVisibility === "function") noteTableVisibility();
  // mo-guanyu 票 05：魔境「鸷烈境」的排播拿真实牌桌位置画（量武将块）——切走牌桌页就清场
  // （画布 / 帧回调 / 回放等待 / 座位记录）；回桌后的下一次重绘只建常驻基线，不补爆发。
  if (name !== "table" && typeof clearZhelieFx === "function") clearZhelieFx();
  // battle-letter-fx 票 01 / 02：战斗字效（开战 / 大捷 / 惜败）与**终局出口**面板同属牌桌——切走
  // 牌桌页就停 rAF / 计时器、清画布、收声、关面板（`show("lobby")` 那一刀就是「返回开局」）。
  if (name !== "table" && typeof clearLetterFx === "function") clearLetterFx();
}

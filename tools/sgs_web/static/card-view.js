/* SGS 前端 · 卡面绘制（U1-02）：花色 / 点数 / 牌名 / 类型行。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 *
 * 纪律：
 *  - 牌名只走 :func:`cardName`（服务端展示契约优先），本文件**不映射**牌名；
 *  - 属性 / 种类 / 攻击范围 / 装备槽都是**服务端已下发的事实**，这里只翻成人话；
 *  - 描述全文只走 :func:`cardDescription`（U1-04b 内容文件），本文件不抄文案。
 */

"use strict";

/** 花色枚举值 → 符号（引擎值是 spade / heart / club / diamond）。 */
const SUIT_SYMBOLS = { spade: "♠", heart: "♥", club: "♣", diamond: "♦" };

/** 点数 1 / 11 / 12 / 13 → A / J / Q / K；其余原样。 */
const RANK_LABELS = { 1: "A", 11: "J", 12: "Q", 13: "K" };

/** 装备槽枚举值 → 中文槽名（顺序 = 装备区四槽）。 */
const EQUIP_SLOTS = ["weapon", "armor", "horse_offense", "horse_defense"];
const EQUIP_SLOT_LABELS = {
  weapon: "武器",
  armor: "防具",
  horse_offense: "攻马",
  horse_defense: "防马",
};

/** 展示种类（服务端 `kind` 的稳定报文值）→ 右上角标（U1-07；U3-01 起**不再有底行文字**）。
 *
 * 普通牌没有角标；虚拟 / 转化牌的角标只在中央舞台 / 处理区出现。手牌拿到的是源实体牌，
 * **例外**是‘只能’型转化的源牌（`transform_products[*].forced`，如武神）：手牌画产物、
 * 身份仍是源牌 id（见 `table.js:renderTable`）。
 * 底行只写**有用的事实**（槽名 / 属性 / 范围；舞台牌另写来源），「普通 / 虚拟 / 转化」
 * 已由右上角标表达，不再重复（U3-01 / D10）。
 */
const CARD_KIND_PRESENTATION = {
  normal: { corner: "" },
  virtual: { corner: "虚" },
  transformed: { corner: "转" },
};

/** 一张牌的展示种类：读服务端 `kind`；旧载荷 / 合成载荷退回 `virtual_sources`
 *  （`04` §5 的读取方纪律：实体牌恒空、转化牌恒非空），再缺就是普通牌。不读规则，
 *  也不拿负 id 当第三份判据。
 *
 *  例外是**判定区的转化牌**（qunying 票 02）：那张牌**是实体牌**（`kind` 仍是 normal、
 *  `card_id` 是实体牌 id），只是此刻**按产物显示**——服务端给 `converted` + 产物牌面 +
 *  `source`（源牌面）。展示种类因此先读 `converted`（「转」角标），`kind` 不参与这一次判定。 */
function cardKind(card) {
  if (!card) return "normal";
  if (card.converted) return "transformed";
  if (card.kind) return card.kind;
  if (card.virtual_sources && card.virtual_sources.length) return "transformed";
  return "normal";
}

function suitSymbol(suit) {
  return SUIT_SYMBOLS[suit] || "";
}

function rankLabel(rank) {
  if (rank === null || rank === undefined) return "";
  return RANK_LABELS[rank] || String(rank);
}

/** 花色颜色类：只读引擎派生的 `card.color`（`CardRef` 的 docstring：颜色由花色派生一次，
 *  这里**不抄**花色 → 颜色的映射）；缺失时无色。
 */
function suitColorClass(card) {
  return card && (card.color === "red" || card.color === "black") ? card.color : "";
}

/** 转化牌左上角的颜色标记：红 / 黑 / 无（U1-07）。颜色只读 `card.color`。 */
function colorMarkClass(card) {
  const color = suitColorClass(card);
  return color ? `color-mark ${color}` : "color-mark none";
}

/** 来源牌的一句话：`♥10【杀】`；没有花色 / 点数（多源转化）时只写牌名。 */
function sourceCardLabel(card) {
  if (!card) return "";
  const suit = card.suit ? suitSymbol(card.suit) : "";
  const rank = card.rank === null || card.rank === undefined ? "" : rankLabel(card.rank);
  return `${suit}${rank}【${cardName(card)}】`;
}

/** 卡面悬停全文（U1-07）：转化牌列出**全部来源牌**，纯虚拟牌标明「虚拟牌」。
 *
 * 普通牌保持 U1-04 的读法（只显示服务端 description）；描述本身仍只来自服务端，
 * 这里只拼"这张牌是什么 / 由哪些牌变来"的事实。
 */
function cardHoverText(card) {
  if (!card) return DESCRIPTION_FALLBACK;
  const description = cardDescription(card);
  const kind = cardKind(card);
  if (kind === "virtual") return `虚拟牌\n${description}`;
  if (kind === "transformed") {
    const sources = (card.source_cards || []).map(sourceCardLabel).filter(Boolean);
    const sourceLine = sources.length ? `源牌：${sources.join("、")}` : "来源牌：未知";
    return `转化牌：${sourceCardLabel(card)}\n${sourceLine}\n${description}`;
  }
  return description;
}

/** 卡面底部那行：装备槽 / 属性 / 攻击范围（只拼服务端已给的事实）。
 *
 * 类型（普通 / 虚拟 / 转化）**不再写**：右上角「虚 / 转」已经表达（U3-01 / D10）。
 * 于是普通牌底行为空行；装备牌写槽名；属性只在**不是普通**时出现（火杀 / 雷杀才标红蓝）；
 * 攻击范围只属武器。舞台牌由调用方传 `opts.bottomLine` 换成「座位·武将·区域」。
 */
function cardTypeLine(card) {
  if (!card) return "";
  const parts = [];
  if (card.slot && EQUIP_SLOT_LABELS[card.slot]) {
    parts.push(EQUIP_SLOT_LABELS[card.slot]);
  }
  if (card.attribute && card.attribute !== "普通") parts.push(card.attribute);
  if (card.attack_range !== null && card.attack_range !== undefined) {
    parts.push(`范围 ${card.attack_range}`);
  }
  return parts.join(" · ");
}

/** 卡面中心最多画几个标签（2 列 × 2 行）；更多时末位收成 ``+N``。 */
const CARD_TAG_LIMIT = 4;

/** 卡面中心的**来源技能标签**（服务端 ``card.tags``：``{skill_id, label}``）。
 *
 * 标签只由服务端下发；这里不按技能名 / 牌名做任何分支。2 列网格由 CSS 负责，
 * 超出两行收成末位 ``+N``，悬停仍给出完整标签名。
 */
function cardTagsNode(card) {
  const tags = Array.isArray(card && card.tags) ? card.tags : [];
  if (!tags.length) return null;
  const box = document.createElement("div");
  box.className = "card-tags";
  box.setAttribute("data-tag-count", String(tags.length));
  const shown = tags.length > CARD_TAG_LIMIT ? tags.slice(0, CARD_TAG_LIMIT - 1) : tags;
  for (const tag of shown) {
    const chip = document.createElement("span");
    chip.className = "card-tag";
    const fullLabel = tag.label || tag.skill_id || "";
    chip.textContent = shortCardName(fullLabel);
    chip.setAttribute("data-skill-id", tag.skill_id || "");
    chip.setAttribute("title", fullLabel);
    box.appendChild(chip);
  }
  const hidden = tags.length - shown.length;
  if (hidden > 0) {
    const more = document.createElement("span");
    more.className = "card-tag card-tag-more";
    more.textContent = `+${hidden}`;
    more.setAttribute("title", tags.slice(shown.length).map((tag) => tag.label || tag.skill_id).join("、"));
    box.appendChild(more);
  }
  return box;
}

/** 舞台题名的**换行单元**：一个 token 是不可拆的（真名 / 牌名 / 技能名 / 动作名）。
 *
 * 服务端把题名切成 `{text, cls}` 分段，**分词规则住前端**：连词「对」与它后面的目标
 * 粘成一个 token（用户 2026-11-26："颜良文丑 / 对曹操"两行），其余一段一个 token。
 */
const STAGE_CAPTION_JOINERS = new Set(["对"]);

/** 题名里要**截前两个字**的分段类（用户 2026-12-04 第二轮）。
 *
 * 用户原话：「要截断2字的是题名中的卡牌名、卡牌技能名」——卡面已印全名（悬停也读得到），
 * 题名是压在插图上的两行短句，牌名 / 技能名收成两个字才排得进「一行 4 个字」。
 * 真名（``hero``）与动词（``act``）不动：它们是句式骨架。
 */
const STAGE_CAPTION_SHORT_CLASSES = new Set(["card", "card-fire", "card-thunder", "skill"]);

/** 每行放得下几个汉字（舞台卡面 114 单位、题名 **20** 设计单位 ⇒ 4）。
 *
 * 用户 2026-12-04 第二轮第四次调大：16 → **20**（"一行放 4 个字"）。容量跟着字号走，
 * 不然"放大"只是把同一行挤爆。注释里旧的"88 单位"是卡面 v2 之前的尺寸（现为 114）。
 *
 * 只是**换行启发**：Latin / 数字按半个汉字计；拆不到两行也不裁（用户裁定：绝不省略号，
 * 放不下的那一截溢出去）。
 */
const STAGE_CAPTION_LINE_UNITS = 4;

/** 分段 → token 数组：**一个 token = 一段或几段不可拆的文本**（`[[{text, cls}, …], …]`）。
 *
 * 连词「对」与它后面的目标合成一个 token（用户 2026-11-26："颜良文丑 / 对曹操"），但两段
 * **各留自己的类名**——「对」是动作（加粗墨色）、目标真名是金色（用户裁定「真名都用金色」）。
 * 把两段并成一段会连带把目标的颜色也改成动作色（上一版就是这个 bug）。
 *
 * 牌名 / 技能名在这里先截前两个字（:data:`STAGE_CAPTION_SHORT_CLASSES`），**换行宽度**因此
 * 按截断后的字算；全名在卡面与 `title` 上不丢。
 */
function stageCaptionTokens(segments) {
  const tokens = [];
  let joinNext = false;
  for (const segment of segments || []) {
    if (!segment || !segment.text) continue;
    const piece = { text: String(segment.text), cls: segment.cls || "act" };
    if (STAGE_CAPTION_SHORT_CLASSES.has(piece.cls)) piece.text = shortCardName(piece.text);
    if (joinNext && tokens.length) {
      tokens[tokens.length - 1].push(piece);
    } else {
      tokens.push([piece]);
    }
    joinNext = STAGE_CAPTION_JOINERS.has(piece.text) && piece.cls === "act";
  }
  return tokens;
}

/** token 的纯文本。 */
function stageCaptionTokenText(token) {
  return (token || []).map((piece) => piece.text).join("");
}

/** token 的**视觉宽度**（汉字 1、半角 0.5）——只用于挑换行位置，不参与任何规则判断。 */
function stageCaptionWidth(text) {
  let width = 0;
  for (const char of String(text)) {
    width += /[\u0000-\u00ff]/.test(char) ? 0.5 : 1;
  }
  return width;
}

/** 题名 → 最多 **2 行**的 token 数组（`[[token, …], …]`）。
 *
 * 一行装得下就一行；否则在**最接近对半**的 token 边界断开（不拆 token）。两行仍装不下
 * 也不裁：那一行会溢出卡面（用户 2026-11-26 裁定，`decisions.md` R2-Q3）。
 */
function stageCaptionLines(segments) {
  const tokens = stageCaptionTokens(segments);
  if (!tokens.length) return [];
  const total = tokens.reduce((sum, token) => sum + stageCaptionWidth(stageCaptionTokenText(token)), 0);
  if (total <= STAGE_CAPTION_LINE_UNITS) return [tokens];
  let best = 1;
  let bestGap = Infinity;
  let head = stageCaptionWidth(stageCaptionTokenText(tokens[0]));
  for (let index = 1; index < tokens.length; index += 1) {
    const gap = Math.abs(head - total / 2);
    // 平手时取**更靠后**的断点：「曹操五谷丰登 / 亮出」比「曹操 / 五谷丰登亮出」好读。
    if (gap <= bestGap) {
      bestGap = gap;
      best = index;
    }
    head += stageCaptionWidth(stageCaptionTokenText(tokens[index]));
  }
  return [tokens.slice(0, best), tokens.slice(best)];
}

/** 题名的 DOM：`div.stage-caption` → 每行一个 `div.cap-line` → 每 token 一个 `span`。 */
function stageCaptionNode(segments) {
  const lines = stageCaptionLines(segments);
  if (!lines.length) return null;
  const box = document.createElement("div");
  box.className = "stage-caption";
  for (const line of lines) {
    const row = document.createElement("div");
    row.className = "cap-line";
    for (const token of line) {
      // 一个 token 一个不可拆的横向单元；里面的每一段各带自己的类名（分色不串）。
      const wrap = document.createElement("span");
      wrap.className = "cap-token";
      for (const piece of token) {
        const span = document.createElement("span");
        span.className = `cap cap-${piece.cls}`;
        span.textContent = piece.text;
        wrap.appendChild(span);
      }
      row.appendChild(wrap);
    }
    box.appendChild(row);
  }
  box.setAttribute(
    "data-caption",
    lines.map((line) => line.map(stageCaptionTokenText).join("")).join("/"),
  );
  return box;
}

/** 有**插图**的牌型（`static/cards/<type>.png`，用户素材：基本牌 + 锦囊牌 + 装备牌 41 种）。
 *
 * 服务端只下发 `card.type`（稳定 id），插图的文件名就是它 —— 前端不建"中文牌名 → 文件"
 * 的第二份映射。清单与磁盘逐条对齐由 `tests/test_web_static.py` 机械核（漏一个文件 = 红）。
 * 虚拟 / 转化牌沿用产物的 `type`（同一张牌名图）。**没进清单的牌型不画、也不发请求**
 * （fail-closed，不靠 404 兜）——目前只有【白银狮子】【古锭刀】还没有素材。
 */
const CARD_ART_TYPES = new Set([
  "slash", "fire_slash", "thunder_slash", "dodge", "peach", "wine",
  // 【愁醴】（mo-caozhi 票 01）：素材由用户 2026-12-13 提供（`static/cards/chouli.png`）。
  "chouli",
  "duel", "barbarian_invasion", "arrow_barrage", "ex_nihilo", "peach_garden",
  "harvest", "dismantlement", "snatch", "indulgence", "supply_shortage",
  "lightning", "iron_chain", "fire_attack", "nullify", "borrowed_sword",
  "crossbow", "qinggang_sword", "double_sword", "green_dragon_blade",
  "serpent_spear", "axe", "halberd", "qilin_bow", "ice_sword",
  "eight_diagrams", "renwang_shield", "jueying", "dilu", "zhuahuang_feidian",
  "chitu", "dawan", "zixing", "vine_armor", "vermilion_feather_fan", "hualiu",
  "ancient_scimitar", "silver_lion",
]);

/** 牌面插图：80×100 设计单位，压在牌名**下方**（用户 2026-11-26）。
 *
 * 加载失败（素材缺失 / 断网）时把节点摘掉——牌面回到原来的纯文字形态，不留破图。
 */
function cardArtNode(card) {
  const type = card && card.type;
  if (!type || !CARD_ART_TYPES.has(String(type))) return null;
  const art = document.createElement("img");
  art.className = "card-art";
  art.src = `cards/${type}.png`;
  art.alt = "";
  art.setAttribute("draggable", "false");
  art.addEventListener("error", () => {
    if (art.parentNode) art.parentNode.removeChild(art);
  });
  return art;
}

/* ---------------------------------------------------- 卡牌分类（2026-12-04 卡面）

   卡面要「一眼看出这张牌是什么」：基本 / 锦囊 / 延时锦囊 / 装备各一支顶边色、右上角一枚
   朱印单字（基 / 锦 / 延 / 装），底行在旧口径之外补上类别名。分类**只用于显示**：
   - 装备优先读 `card.slot`（服务端装备区事实，不必猜牌名）；
   - 基本 / 延时锦囊的牌名 id 是封闭集（与 `CARD_ART_TYPES` 同一层「展示清单」）；
   - 其余有 type 的牌一律锦囊（虚拟 / 转化牌也走这一层，产物是什么就显示什么）。
   规则结算仍只认 `card.type` / 候选，不读这里的 `category`。
*/

const CARD_BASIC_TYPES = new Set([
  "slash", "fire_slash", "thunder_slash", "dodge", "peach", "wine",
  // 【愁醴】（mo-caozhi 票 01）：**基本牌**（`standard.json` 的 category = basic），
  // 必须进这张展示清单——漏了就会掉进下面"其余一律锦囊"的兜底，牌面画成「锦囊牌」。
  "chouli",
]);
const CARD_DELAYED_TYPES = new Set(["indulgence", "lightning", "supply_shortage"]);

function cardCategory(card) {
  if (!card) return { key: "none", label: "", title: "" };
  if (card.slot) return { key: "equip", label: "装", title: "装备牌" };
  const type = String(card.type || "");
  if (CARD_BASIC_TYPES.has(type)) return { key: "basic", label: "基", title: "基本牌" };
  if (CARD_DELAYED_TYPES.has(type)) return { key: "delayed", label: "延", title: "延时锦囊" };
  if (type) return { key: "trick", label: "锦", title: "锦囊牌" };
  return { key: "none", label: "", title: "" };
}

/** 一张**完整卡面**（114×161）的节点；手牌 / 处理区 / 中央舞台共用。
 *
 * ``opts.selected`` 选中态（`.sel`，焦点牌）、``opts.picked`` 已选态（`.picked`，弃牌 /
 * 提供 B / 预发动选中的牌）、``opts.usable === false`` 置灰（`.dis`）、``opts.static``
 * 不可点（公开信息）。点击回调由调用方给；静态牌也有悬停全文。
 * ``opts.bottomLine`` 换掉卡面底行（舞台牌写来源）、``opts.zoneLabel`` 同时给底行挂
 * `data-zone-label`（U3-01 / D10；手牌 / 候选 / 弹窗不传，仍是槽名 / 属性 / 范围）。
 *
 * **虚拟 / 转化牌（U1-07）**：只在中央舞台 / 处理区出现，左下角标「虚 / 转」；
 * 转化牌左上另有颜色标记（红 / 黑 / 无），单源同时继承花色 / 点数（引擎给的
 * `suit` / `rank`），多源没有这两项。手牌区画的是源实体牌（普通牌），唯一例外是
 * ‘只能’型转化的源牌（`forced`）：调用方把产物牌面传进来、`card_id` 覆盖回源牌。
 *
 * **卡面 v2（2026-12-04）**：牌面背景（纸框 / 画窗 / 金色角线）由 `cards/<type>.png`
 * 烘好；HTML 只叠五个文字层——左上角「花色点数」玉牌、顶部中间书法牌名、底行类型、
 * 中间技能标签。牌名印**全名**，长牌名按字数收字号（`core.js:cardNameFontSize`，
 * 基准 21 号 = `style.css:--card-name-fs`）；**截前两个字的是舞台题名**，不是卡面
 * （用户 2026-12-04 第二轮）。
 */
function cardFaceNode(card, opts = {}) {
  const kind = cardKind(card);
  const category = cardCategory(card);
  const node = document.createElement("button");
  node.type = "button";
  node.className = `card face kind-${kind}`;
  if (category.key !== "none") node.classList.add(`cat-${category.key}`);
  if (opts.selected) node.classList.add("sel");
  if (opts.picked) node.classList.add("picked");
  if (opts.static) node.classList.add("static");
  // hand-stack 票 01 验收修复（用户 2026-12-07 报障）：**回放期间的暂不可操作**是独立一态，
  // 不是"这张牌不可用"。`.dis` 表示牌本身用不出 / 弃不掉（永久置灰）；回放只是这一帧还在播
  // 事件，牌面上不该看起来像废牌，更不该每帧闪一次灰。`inactive` 也不挂 `.static`（那会把
  // 悬停抬升一起压掉）：它只让点击不接、指针改默认，滚动 / 悬停照旧。
  if (opts.inactive) node.classList.add("inactive");
  // 已选态**不置灰**（zhugejin-sp-mou 票 05：【缓释】第 ③ 问把"被判定者挑中的那张手牌"
  // 画成只读的 `.picked`——它不可点，但正是这一刻要看的那张；`.dis` 的 0.42 透明会把绿框
  // 和 ✓ 一起压暗）。其余 `picked && !usable` 的组合在既有形态里不存在（弃牌 / 提供 B /
  // 预发动选中的牌本来就可点）。`inactive`（回放）另有自己的态，不混进 `.dis`。
  if (!opts.static && !opts.inactive && opts.usable === false && !opts.picked) {
    node.classList.add("dis");
  }
  if (card.attribute === "火焰") node.classList.add("attr-fire");
  if (card.attribute === "雷电") node.classList.add("attr-thunder");
  node.setAttribute("data-card-id", String(card.card_id));
  node.setAttribute("data-kind", kind);
  node.setAttribute("data-category", category.key);

  const art = cardArtNode(card);
  if (art) {
    node.classList.add("has-art");
    node.appendChild(art);
  }
  const presentation = CARD_KIND_PRESENTATION[kind];
  const corner = presentation ? presentation.corner : "";
  if (corner) {
    // 「虚 / 转」角标在画窗左下角、底行上方：字号 = **单字牌名档**（bug-batch 票 16，
    // `style.css:--card-corner-fs` 直接引用 `--card-name-fs`）。右上角不再有类别朱印
    // （2026-12-04 已按用户口径删掉），但角标位置不变。
    const badge = document.createElement("span");
    badge.className = "corner";
    badge.textContent = corner;
    badge.setAttribute("title", kind === "virtual" ? "虚拟牌" : "转化牌");
    node.appendChild(badge);
  }
  // 转化牌的红 / 黑 / 无**颜色点**（U1-07）：只在**没有花色**时画——有花色时左右两个
  // 颜色标记说的是同一件事，多一个点纯属噪声（用户 2026-11-26 裁定：有花色就不画点）。
  if (kind === "transformed" && !card.suit) {
    node.classList.add("has-mark");
    const mark = document.createElement("span");
    mark.className = colorMarkClass(card);
    node.appendChild(mark);
  }
  // 单源转化继承花色 / 点数；多源两者皆空，故这里天然不画。虚拟牌也两者皆空。
  // 花色 + 点数合成**左上一枚玉牌**（`.cmark`）：两行竖排、统一边框与底色，不再各飘各的。
  if (card.suit || card.rank !== null && card.rank !== undefined) {
    const cmark = document.createElement("span");
    cmark.className = `cmark ${suitColorClass(card)}`.trim();
    if (card.suit) {
      const suit = document.createElement("span");
      suit.className = `suit ${suitColorClass(card)}`;
      suit.textContent = suitSymbol(card.suit);
      cmark.appendChild(suit);
    }
    if (card.rank !== null && card.rank !== undefined) {
      const rank = document.createElement("span");
      rank.className = "rank";
      rank.textContent = rankLabel(card.rank);
      cmark.appendChild(rank);
    }
    node.appendChild(cmark);
  }
  const name = document.createElement("span");
  name.className = "cname";
  // 用户 2026-12-04 第二轮：牌面印**全名**、字号随字数递减（`core.js:cardNameFontSize`；
  // 基准 21 号仍住 `style.css:--card-name-fs`）——不超过基准就不写字号，让 CSS 当唯一
  // 参数表。截前两个字自本轮起**只**用于舞台题名（`stageCaptionTokens`）。
  const fullName = cardName(card);
  name.textContent = fullName;
  name.setAttribute("title", fullName);
  const nameFontSize = cardNameFontSize(fullName);
  if (nameFontSize !== CARD_NAME_BASE_FS) {
    name.style.fontSize = `calc(${nameFontSize} * var(--dsu))`;
  }
  // 底行：默认 = 槽名 / 属性 / 范围；舞台牌由调用方换成「座位·武将·区域」并带上
  // `data-zone-label`（U3-01 / D10 的读取口）。旧口径下基本 / 锦囊的槽名行为空，
  // 卡面 v2 起补上类别名（基本 / 锦囊 / 延时锦囊），底行不再留白。
  const type = document.createElement("span");
  type.className = "ctype";
  type.textContent = opts.bottomLine !== undefined
    ? opts.bottomLine
    : (cardTypeLine(card) || category.title);
  if (opts.zoneLabel) type.setAttribute("data-zone-label", opts.zoneLabel);
  // 右上角类别朱印已在 2026-12-04 验收中按用户口径删掉（"右上角类别可以删掉"）：
  // 卡面只留左上花色点数 + 顶部牌名 + 底行类别名，不再多一枚「基 / 锦 / 延 / 装」。
  node.appendChild(name);
  // `opts.tags === false`：调用方可以显式关掉牌面标签。**今天没有调用点**——舞台卡自
  // bug-batch 票 01 起也画 `card.tags`（定乱牌在展示组上要看见「定乱」），底行仍由
  // `opts.bottomLine` 让空；标签只读服务端字段，这里不按技能名 / 牌名做分支。
  const tags = opts.tags === false ? null : cardTagsNode(card);
  if (tags) node.appendChild(tags);
  node.appendChild(type);
  // 舞台题名（stage-caption 票 03）：分段数组由服务端给，前端只排版（换行 / 分色）。
  const caption = opts.caption && opts.caption.length ? stageCaptionNode(opts.caption) : null;
  if (caption) node.appendChild(caption);
  // 悬停全文（U1-04b / U1-07）：只读服务端下发的 description 与来源牌；前端不存文案。
  // ``opts.note``（票 12）：一行**这一步为什么点不动**的说明（源牌级置灰），与牌面全文
  // 分开拼、不覆盖它——两条信息都要在悬停里（用户要"灰得看得见理由"）。
  node.setAttribute(
    "title", [cardHoverText(card), opts.note].filter(Boolean).join("\n"),
  );
  // 回放期（`inactive`）连监听都不接：点了没有提交路径，也不该冒出一颗 pointer 指针。
  if (!opts.static && !opts.inactive) {
    node.addEventListener("click", (event) => {
      if (event && event.stopPropagation) event.stopPropagation();
      if (opts.onClick) opts.onClick();
    });
  }
  return node;
}

/* ------------------------------------------------ 跟随鼠标的卡牌预览（用户 2026-11-07） */

/** 预览层相对指针的偏移（px）：右下各 16，不让小弹窗压住指针本身。 */
const CARD_PREVIEW_OFFSET = 16;

/** 一次预览最多画几张（武将牌上的牌区可能很多；超出的收成一行说明，不铺满整屏）。 */
const CARD_PREVIEW_LIMIT = 10;

/** 画一张牌的**常规卡面**（`cardFaceNode`，标签 / 转化 / 虚拟都照常）或者一行说明。
 *
 * 层是 `#t-card-preview`（index.html 里的覆盖层，`pointer-events: none`）：本模块只管
 * 内容与可见性，**跟随鼠标**由 :func:`moveCardPreview` 在 `mousemove` 上更新 `left/top`。
 * 调用方（`seat-view.js` 的装备 / 判定槽与武将牌上的牌区）只传牌面 + 指针事件。
 */
function showCardPreview(cards, event) {
  const box = $("t-card-preview");
  if (!box) return;
  const list = (Array.isArray(cards) ? cards : []).filter(Boolean);
  box.innerHTML = "";
  for (const card of list.slice(0, CARD_PREVIEW_LIMIT)) {
    box.appendChild(cardFaceNode(card, { static: true }));
  }
  const hidden = list.length - CARD_PREVIEW_LIMIT;
  if (hidden > 0) {
    const more = document.createElement("div");
    more.className = "card-preview-note";
    more.textContent = `还有 ${hidden} 张`;
    box.appendChild(more);
  }
  box.hidden = list.length === 0;
  moveCardPreview(event);
}

/** 只有一行说明的预览（非宿主看不到牌面时用它，保持"按可见性绘制"）。 */
function showCardPreviewNote(text, event) {
  const box = $("t-card-preview");
  if (!box) return;
  box.innerHTML = "";
  const note = document.createElement("div");
  note.className = "card-preview-note";
  note.textContent = text;
  box.appendChild(note);
  box.hidden = false;
  moveCardPreview(event);
}

/** 让预览跟着指针走（右下偏移 16px）。缺指针坐标（键盘 / 合成事件）时保持原位。
 *
 * 贴边翻转：右下放不下时改到指针左上（`offsetWidth/Height` 与 `innerWidth/Height` 在
 * 测试垫片里是 0 ⇒ 不翻转，断言仍读固定偏移）。 */
function moveCardPreview(event) {
  const box = $("t-card-preview");
  if (!box || box.hidden) return;
  const x = Number(event && event.clientX);
  const y = Number(event && event.clientY);
  if (!Number.isFinite(x) || !Number.isFinite(y)) return;
  const width = Number(box.offsetWidth) || 0;
  const height = Number(box.offsetHeight) || 0;
  const viewW = Number(window.innerWidth) || 0;
  const viewH = Number(window.innerHeight) || 0;
  let left = x + CARD_PREVIEW_OFFSET;
  let top = y + CARD_PREVIEW_OFFSET;
  if (width && viewW && left + width > viewW) {
    left = Math.max(0, x - width - CARD_PREVIEW_OFFSET);
  }
  if (height && viewH && top + height > viewH) {
    top = Math.max(0, y - height - CARD_PREVIEW_OFFSET);
  }
  box.style.left = `${left}px`;
  box.style.top = `${top}px`;
}

function hideCardPreview() {
  const box = $("t-card-preview");
  if (box) box.hidden = true;
}

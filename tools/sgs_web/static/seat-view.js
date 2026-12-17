/* SGS 前端 · 座位卡（U1-02）：左武将块 + 右判定 / 装备区。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 *
 * 形状（spec §2.2；hero-portraits 票 04 起放大 +25%）：对手 **263×188**、自己 **330×238**；
 * 左武将块与右判定 / 装备区仍是同一套比例（对手 137.76 / 125.24 = 52.38% / 47.62%，
 * 自己 183.1 / 146.9 = 55.48% / 44.52%）——盒子长大，分隔比例没动。
 * 尺寸真源是 `table.js:RING_SEAT`（对手）/ `style.css` 的 `.seat.self`（自己）：本文件只把
 * 常量换算成百分比写进 inline style，不再在 CSS 里抄第二份（旧 `.ring .seat { width: 13.125% }`
 * 与 JS 的 210 曾是同一个数的两处重复）。
 *   |势力-名称-身份| |判定槽 ×3|
 *   |----体力条----| |-武器-| |-防具-|
 *   |手牌：N/上限--座位号| |-攻马-| |-防马-|
 * 两个坐骑槽（票 26）：有牌时只画花色点数 + **该槽的距离读数**（`attack` → 攻马槽 /
 * `defense` → 防马槽；两侧不互相抵消），不画牌名；没有坐骑牌也照样把读数画在对应槽里。
 * 该槽为 0 时数字不存在。
 * 尺寸 / 配色在 style.css；本文件只造节点的**语义形状**（槽位、状态类、悬停全文）。
 *
 * 纪律：
 *  - 身份可见性 / 横置 / 酒 / 武将名 / 势力全部读服务端字段，前端不自己判可见性；
 *  - 可点的只有"可指定 / 已选 / 提供一张 B / 预发动"这几种**数据给了的**状态；
 *  - 场上牌（装备 / 判定 / 处理区 / 中央舞台）都带悬停全文，牌面文本不常显描述。
 */

"use strict";

/** 座位交互态的类全集：环上与底部面板共用一份（新增状态只改这里）。 */
const SEAT_STATE_CLASSES = [
  "opponent",
  "me",
  "dead",
  "turn",
  "targetable",
  "tsel",
  // qunying 票 04：五条「选一项」的渲染路径**共用**的选中类（座位面就是它）。
  "is-selected",
  "req",
  "chained",
  "wine",
  "flipped",
];

function applySeatState(box, flags) {
  for (const name of SEAT_STATE_CLASSES) box.classList.toggle(name, flags.includes(name));
}

/** 座位卡的可点绑定：点击与键盘（回车 / 空格）走**同一个** handler。
 *
 * 座位是 `<div>`（不是 `<button>`），故可点时补 `tabindex` + `role` + keydown，不可点时
 * 一起摘掉。这里**不**判断"现在能不能选"——能不能选由 handler 自己问
 * `selectionEnabled()`（D8：选择入口共用一条判据），键盘激活因此天然被同一判据拦下。
 */
function bindSeatActivation(box, handler) {
  if (!box) return;
  box.onclick = handler || null;
  box.onkeydown = handler
    ? (event) => {
      if (!event || (event.key !== "Enter" && event.key !== " " && event.key !== "Spacebar")) return;
      if (event.preventDefault) event.preventDefault();
      handler();
    }
    : null;
  if (handler) {
    box.setAttribute("tabindex", "0");
    box.setAttribute("role", "button");
  } else {
    box.removeAttribute("tabindex");
    box.removeAttribute("role");
  }
}

/** 环上 / 底部共用的武将 id：`view.heroes` 在服务端是 list，合成视图可能是对象。 */
function heroIdAt(view, seat) {
  const heroes = (view && view.heroes) || [];
  return heroes[seat] || "";
}

/** 武将块的名称：优先服务端 `hero_name`（U1-02）。
 *
 * **剧本战斗的合成武将**（M7 票 23）没有武将牌（`hero_name` 为空），名字读服务端下发的
 * 模板名 `player.template_name`（= `PveSeat.name`，如「黄巾力士」）。它**不是**武将名，
 * 所以没写进 `hero_name`；这里只是座位卡 / 事件流 / 详情标题的兜底读法（数据没有就不猜）。
 *
 * 旧载荷 / 合成视图没有 `hero_name`（M6 票 19 前只对标准版武将翻得出名字）⇒ 按
 * **目录**把 id 翻成中文名（`core.js:heroDisplayName`）。混合池下"刘备 / 界刘备"
 * 因此在环上与自己的面板上都分得清，不会退回 `jie_liubei` 这种引擎 id。
 */
function heroNameOf(player, view) {
  if (player && player.hero_name) return player.hero_name;
  if (player && player.template_name) return String(player.template_name);
  const assigned = heroIdAt(view, player ? player.seat : null);
  return assigned ? heroDisplayName(assigned) : "（无武将）";
}

/** 剧本战斗的**副本全局技能标签**文案（M7 票 23）：来源 + 生效侧 + 三档数值。
 *
 * 三档全是服务端从 header 物化好的座位常驻加成（`hp_max` / `draw` / `slash`），前端
 * **不换算、不乘价、不推断**；没有标签（没有加成 / 不是 PvE 座位）⇒ 空串，调用方不画节点。
 */
function pveGlobalText(player) {
  const tag = player && player.global_skill;
  if (!tag) return "";
  const scale = tag.scale || {};
  const plus = (value) => {
    const number = Number(value) || 0;
    return `${number >= 0 ? "+" : ""}${number}`;
  };
  return `${tag.source_label || "副本全局技能"}（${tag.side_label || "全体"}）`
    + `：体力上限 ${plus(scale.hp_max)} · 摸牌 ${plus(scale.draw)} · 杀伤 ${plus(scale.slash)}`;
}

/** 座位卡的副本全局技能标签节点（没有标签 ⇒ `null`，调用方不 append）。
 *
 * `data-side` 是 `ally` / `enemy`：样式与烟测都读它，不按文案找节点。
 */
function pveGlobalNode(player) {
  const text = pveGlobalText(player);
  if (!text) return null;
  const tag = player.global_skill || {};
  const node = document.createElement("div");
  node.className = "pve-global";
  node.setAttribute("data-side", String(tag.side || ""));
  node.setAttribute("title", "副本全局技能：开局对指定侧各座位物化的三档常驻加成");
  node.textContent = text;
  return node;
}

/** 视角快照里的座位（详情标题 / 详情头 / 右键入口共用这一处查找）。 */
function playerAt(view, seat) {
  if (!view || !view.snapshot || seat === null) return null;
  return (view.snapshot.players || []).find(
    (item) => Number(item.seat) === Number(seat),
  ) || null;
}

/** 身份徽标：明置给**全称**（`GLOSSARY「身份」`的四值），暗置给 `?`；
 *  2 人无身份局整块不显示（票面「无身份局」）。 */
function identityBadgeView(player, identityMode) {
  if (player && player.identity) {
    const label = player.identity_label || identityLabel(player.identity);
    return {
      label,
      className: `identity-badge ${player.identity}`,
      title: `身份：${label}`,
    };
  }
  if (!identityMode) return { label: "", className: "identity-badge none", title: "" };
  return { label: "?", className: "identity-badge hidden", title: "身份：暗置" };
}

/** 体力条：分段方块 + `current/max`；上限 ≥6 只画 `x/x` 文本（避免超出卡面）。
 *
 * **护甲段**（W7 的第二条体力轴）：`player.armor > 0` 时在血条右侧接一组独立的小方块
 * （`.armor-segs` 里 `armor` 个 `.armor-seg`，悬停写「护甲 N」）。数值原样读服务端字段
 * `player.armor`（`PlayerPublic` → `seat_display`），前端**不**自己夹上限、也不从体力推。
 * `armor` 缺省 / 0（旧载荷、合成视图、没有护甲的武将）⇒ **一个节点都不加**：DOM 与
 * 引入护甲之前逐字节同形（`.hp-seg` 的条数断言因此不受影响）。
 */
function hpBarNode(player) {
  const hp = Math.max(0, Number(player && player.hp) || 0);
  const hpMax = Math.max(hp, Number(player && player.hp_max) || 0);
  const bar = document.createElement("div");
  bar.className = "hp-bar";
  if (hpMax >= 6) {
    bar.classList.add("hp-text");
    bar.setAttribute("title", "体力上限 ≥6：只显示 x/x，不画方块");
  } else {
    for (let index = 0; index < hpMax; index += 1) {
      const segment = document.createElement("span");
      segment.className = "hp-seg";
      if (index >= hp) segment.classList.add("empty");
      else if (hp <= 1) segment.classList.add("low");
      bar.appendChild(segment);
    }
  }
  const number = document.createElement("span");
  number.className = "hp-num";
  number.textContent = `${hp}/${hpMax}`;
  bar.appendChild(number);
  const armor = Math.max(0, Number(player && player.armor) || 0);
  if (armor > 0) bar.appendChild(armorSegsNode(armor));
  return bar;
}

/** 护甲段：`count` 个方块装在一个 `.armor-segs` 里（0 时调用方不接这个节点）。 */
function armorSegsNode(count) {
  const sleeve = document.createElement("span");
  sleeve.className = "armor-segs";
  sleeve.setAttribute("title", `护甲 ${count}（受到伤害时先扣护甲，扣完不濒死）`);
  for (let index = 0; index < count; index += 1) {
    const segment = document.createElement("span");
    segment.className = "armor-seg";
    sleeve.appendChild(segment);
  }
  return sleeve;
}

/** 距离读数（票 26）：**本侧**合计的 `−2` / `+1`（正负号恒写；0 时调用方不接节点）。
 *
 * 数值**原样读服务端** `player.distance_bonus.{attack,defense}`（投影用
 * `effects.distance_bonus` 现算：主体侧 / 客体侧分别结算，两侧不互相抵消）。前端不自己数
 * 坐骑、不读技能，也不夹 0 / 下限——那会是第二份真源。`title` 只给一句人话，不列来源清单
 * （用户口径：只显示总数）。 */
function distanceBonusNode(value) {
  const node = document.createElement("span");
  node.className = "distance-bonus";
  node.textContent = `${value > 0 ? "+" : "−"}${Math.abs(value)}`;
  node.setAttribute("title", "本回合距离修正");
  return node;
}

/** 手牌读数（票 09）：`张数/上限`——武将块左下的「手牌：」、武将详情与顶栏共用一句。
 *
 * 上限是**服务端下发的派生量**（`player.hand_limit` = `effects.hand_limit`：体力值 →
 * 替换链 → 一次性加式），前端不自己拿体力算：那会是第二份真源（【英姿】的替换值 /
 * 【清俭】的加式立刻对不上）。旧载荷 / 合成视图没有这个键时 fail-closed 退回张数——
 * 界面上绝不出现 `undefined`（票 §3：`hand_limit` 理论上恒有值，显示层不赌）。
 */
function handReading(player) {
  const count = Math.max(0, Number(player && player.hand_count) || 0);
  const raw = Number(player && player.hand_limit);
  const hasLimit = Boolean(player)
    && player.hand_limit !== null && player.hand_limit !== undefined
    && Number.isFinite(raw) && raw >= 0;
  return `${count}/${hasLimit ? raw : count}`;
}

/** 高亮语义文字：当前回合「行动中」、合法目标「可指定」、已选「✓ 已选」。
 *
 * 当前回合 + 合法目标**两者都写**（不是二选一）；已选是确定态，不再重复「可指定」。
 */
function seatTagItems(flags) {
  const items = [];
  if (flags.includes("turn")) items.push({ text: "行动中", className: "seat-flag flag-turn" });
  if (flags.includes("tsel")) items.push({ text: "✓ 已选", className: "seat-flag flag-selected" });
  else if (flags.includes("targetable")) items.push({ text: "可指定", className: "seat-flag flag-legal" });
  if (flags.includes("req")) items.push({ text: "必选", className: "seat-flag flag-req" });
  return items;
}

function fillSeatTags(node, flags) {
  node.innerHTML = "";
  for (const item of seatTagItems(flags)) {
    const span = document.createElement("span");
    span.className = item.className;
    span.textContent = item.text;
    node.appendChild(span);
  }
}

/** 判定区固定 3 槽（乐不思蜀 / 闪电 / 兵粮寸断；同名不能重复）；多余的不画。
 *
 * ``sealKey`` 是**封印判据**用的槽 id（`judge_1..3`，与状态闭集同名）：lukang-mobile 票 03
 * 起"废除"的状态粒度 = 槽，界面**逐槽**叠禁用角标。``slot`` 仍是渲染键 `"judge"`——
 * `anim.js` 拿 `data-slot="judge"` 当节点锚点（空判定槽的落位动画），不能改。
 */
function judgeSlotLayout(cards) {
  const list = cards || [];
  return [0, 1, 2].map((index) => ({
    zone: "judge",
    slot: "judge",
    sealKey: `judge_${index + 1}`,
    card: list[index] || null,
  }));
}

/** 装备区固定四槽：武器 / 防具 / 攻马 / 防马。
 *
 * 实体牌的 `slot` 是引擎派生的事实，按它落槽；合成局面没有 `slot` 的牌按顺序补空槽
 * （不让一张没带槽位的牌从场上消失）。
 */
function equipSlotLayout(cards) {
  const slots = EQUIP_SLOTS.map((slot) => ({ zone: "equip", slot, card: null }));
  const loose = [];
  for (const card of cards || []) {
    const at = slots.findIndex((item) => item.slot === card.slot && !item.card);
    if (at >= 0) slots[at].card = card;
    else loose.push(card);
  }
  for (const card of loose) {
    const at = slots.findIndex((item) => !item.card);
    if (at < 0) break;
    slots[at].card = card;
  }
  return slots;
}

/** 跨座位公开区面（qunying 票 03a）上这张槽位牌的派生：`{selectable, selected, picked, slotIndex}`。
 *
 * 判据只看载荷形状（`candidates.js:isPublicZonePick` 已经判过这一步是公开区面），
 * 槽位序号 = 这张实体牌在 `pending.slots` 里的位置；点它 = 提交那一条 `SelectCards`。
 * 不在这里裁决合法性（候选仍由 `legal_actions` 给）。
 */
function publicZonePickFace(pending, card) {
  const slots = (pending && pending.slots) || [];
  const slotIndex = slots.findIndex(
    (slot) => slot.card && String(slot.card.card_id) === String(card.card_id),
  );
  return {
    selectable: slotIndex >= 0,
    selected: false,
    picked: slotIndex >= 0 && state.picks.includes(slotIndex),
    slotIndex,
  };
}

/** 判定 / 装备槽的悬停内容：常规牌画自己；**判定区的转化牌**（qunying 票 02）画**源牌**。
 *
 * 服务端把判定区条目按产物下发（`name` / 花色点数 = 产物），另一格 `source` 才是源实体牌的
 * 完整牌面（没有源牌 ⇒ `null`）——缩略图读产物、悬停读源牌。纯虚拟产物没有源牌，写「无」；
 * 不去猜一张牌出来。`showCardPreviewNote` 与卡面预览共用同一层（`#t-card-preview`）。
 */
function showSlotCardPreview(card, event) {
  if (card && card.converted) {
    if (card.source) showCardPreview([card.source], event);
    else showCardPreviewNote("源牌：无", event);
    return;
  }
  showCardPreview([card], event);
}

/** 一个判定 / 装备槽：空槽画暗色占位；有牌画**简略牌面**（牌名 + 花色点数）+
 *  跟随鼠标的常规卡面预览（用户 2026-11-07）。
 *
 *  - 槽名**只画在空槽**：判定槽写「判定」（窄槽读不出"这是判定区"）、装备槽写
 *    武器 / 防具 / 攻马 / 防马。有牌时都让位给牌面——判定槽自 qunying 票 08 起也
 *    不再写「判定」：用户 2026-11-22 第三轮实机口径「已有判定牌的判定槽，不显示
 *    "判定"二字，现在"转"太挤了看不清」；
 *  - 有牌：牌名（窄槽折行，见 `style.css`）+ 花色点数（单源 / 实体牌才有）；
 *    **两个坐骑槽例外**（票 26，用户 2026-11-17 实机口径）：不画牌名，只画花色点数，
 *    并画出**本侧**的距离读数（攻马槽 = 负向合计 / 防马槽 = 正向合计；两侧不抵消，0 不画）；
 *    转化牌右上角标「转」，常规卡面上的标签 / 虚拟标记仍由预览负责；
 *  - 悬停：`#t-card-preview` 里画 `cardFaceNode` 的**常规卡面**并跟随鼠标；原生的
 *    `title` 去掉（同一条信息只留一个读法）。
 *
 *  ``interactive`` 在三种面里为真：**本人**的"提供一张 B / 预发动"（票 14 / W4-1）、
 *  以及**跨座位公开区直选**（qunying 票 03a——任何座位的装备 / 判定槽都可点，点它 =
 *  点那张牌）。判据全部读载荷形状 / 清单声明，其余窗口保持静态。
 *
 *  可点的槽（``face.selectable``）加 ``is-pickable`` 高亮、点不动的照旧 ``dis`` 置灰
 *  （qunying 票 08，用户 2026-11-22 第三轮：场上能点的牌不做高亮很容易漏看）。两个类
 *  互斥，判据仍是那份 ``cardFace`` / ``publicZonePickFace`` 的派生——不认技能 id。
 */
function miniSlotNode(options) {
  const { zone, slot, sealKey, card, interactive, ctx, distanceBonus = 0 } = options;
  const judge = zone === "judge";
  // 票 26：坐骑槽不画牌名，只画花色点数 + 归到这一侧的本侧读数。
  const mount = slot === "horse_offense" || slot === "horse_defense";
  const node = document.createElement(interactive && card ? "button" : "div");
  if (node.tagName === "BUTTON") node.type = "button";
  node.className = `mini-slot ${judge ? "judge-slot" : "equip-slot"} ${card ? "filled" : "empty"}`;
  node.setAttribute("data-zone", zone);
  node.setAttribute("data-slot", slot);
  if (sealKey) node.setAttribute("data-slot-key", sealKey);
  const label = document.createElement("span");
  label.className = "slot-k";
  label.textContent = judge ? "判定" : EQUIP_SLOT_LABELS[slot] || "空";
  // 槽名只画在**空槽**（装备槽历来如此；判定槽自 qunying 票 08 起也如此——有牌时不写
  // 「判定」，给产物牌名 + 花色点数 + 「转」让出那一格）。
  if (!card) node.appendChild(label);
  if (!card) {
    // 空坐骑槽也要显示"全局数"：飞影 +1 落防马区、马术 −1 落攻马区（无花色点数）。
    if (mount && distanceBonus) node.appendChild(distanceBonusNode(distanceBonus));
    return node;
  }
  node.setAttribute("data-card-id", String(card.card_id));
  // 简略表现：花色 + 点数（实体牌 / 单源转化有这两项；多源转化与虚拟牌没有）。
  const suitRank = card.suit
    ? `${suitSymbol(card.suit)}${rankLabel(card.rank)}`
    : "";
  if (suitRank) {
    const suit = document.createElement("span");
    // 花色分红黑：与手牌大卡面 / 花色按钮同一份 `card.color`（`card-view.js:suitColorClass`，
    // 本文件不抄第二份花色 → 颜色表；槽里的牌载荷里已带 `color`）。
    suit.className = ["slot-suit", suitColorClass(card)].filter(Boolean).join(" ");
    suit.textContent = suitRank;
    node.appendChild(suit);
  }
  if (cardKind(card) === "transformed") {
    const corner = document.createElement("span");
    corner.className = "slot-trans";
    corner.textContent = "转";
    corner.setAttribute("title", "转化牌");
    node.appendChild(corner);
  }
  if (!mount) {
    const value = document.createElement("span");
    value.className = "slot-v";
    // 用户 2026-12-04 第二轮：槽位上的牌名也印**全名**（`.slot-v` 本来就允许折行、
    // 四字 / 五字放得下；上一版的"只印前两个字"已撤）。悬停仍是完整卡面预览。
    const fullValue = cardName(card);
    value.textContent = fullValue;
    value.setAttribute("title", fullValue);
    node.appendChild(value);
  } else if (distanceBonus) {
    node.appendChild(distanceBonusNode(distanceBonus));
  }
  // 悬停 = 常规卡面预览（标签 / 转化 / 虚拟都在 `cardFaceNode` 里画），跟随鼠标。
  node.addEventListener("mouseenter", (event) => showSlotCardPreview(card, event));
  node.addEventListener("mousemove", (event) => moveCardPreview(event));
  node.addEventListener("mouseleave", () => hideCardPreview());
  if (interactive) {
    // 跨座位公开区的面不走 `cardFace`：那张分派表服务的是"自己区域 / 预发动 / 手选"，
    // 公开区的槽位由面自己的 `slots`（面内位置）回答"点的是哪一张"。
    const publicPick = isPublicZonePick(ctx.pendingNow);
    const face = publicPick
      ? publicZonePickFace(ctx.pendingNow, card)
      : cardFace(ctx.pendingNow, card);
    if (face.selected) node.classList.add("sel");
    if (face.picked) node.classList.add("picked");
    // 「此刻点不点得动」只有这份派生（`cardFace` / `publicZonePickFace`）：可点 ⇒
    // `.is-pickable`（手牌的面走同一个类，样式只住 `style.css`），点不动 ⇒ `.dis`。
    // 两个类互斥——置灰项绝不高亮（qunying 票 08 [G2]）。
    if (face.selectable) node.classList.add("is-pickable");
    else node.classList.add("dis");
    // 票 12：源牌级置灰要说清"为什么点不动"（槽位的常规悬停是卡面预览，不会读 title，
    // 故只在有说明时补这一格——正常槽位仍不挂原生 title）。
    if (face.note) node.setAttribute("title", face.note);
    node.onclick = (event) => {
      if (event && event.stopPropagation) event.stopPropagation();
      if (publicPick) {
        submitPublicZonePick(ctx.pendingNow, face.slotIndex);
        return;
      }
      activateCard(ctx.pendingNow, card, face);
    };
  }
  return node;
}

/** **武将牌上的牌区**（M6 票 10 / 票 19；用户 2026-11-07 改悬停预览）：一个区一个**标签**。
 *
 * 服务端已裁好牌面可见性（`hero_zones[].cards` 非空 = 宿主可见；空数组 = 非宿主）：
 * - 标签（`skill_name`，未登记区退回 skill_id）**全体可见**；
 * - 宿主：**悬停**标签 ⇒ 跟随鼠标的常规卡面预览（区里的每张牌一张；`cardFaceNode`：
 *   标签 / 转化 / 虚拟都照常画），不悬停就不显示——**没有点击展开**（点击不再"依次
 *   展示牌名"，那是 2026-10 的旧口径，用户 2026-11-07 取消）；
 * - 非宿主：只有标签；悬停得到一行说明（`牌面仅宿主可见`）——前端不拿 CSS 藏牌；
 * - 可跨座位 / 可多人并存：每个区一行，落在**宿主座位**的武将块里；
 * - 这些牌不在手牌区，故 `hand_count` 不含它们——界面不另算。
 *
 * DOM 形状：`.hero-zone-row[data-zone=hero][data-seat][data-skill-id][data-cards-visible]`
 * + `.hero-zone-tag`（宿主 / 非宿主同为 `<span>`；牌面只在预览层里画，行内不再挂牌节点）。
 * 空区不下发（服务端只给有牌的区），故这里不需要空占位。
 *
 * **每一个座位都画**（含自己）：用户 2026-12-07 窗口① 裁定 —— 手牌行右侧的额外手牌区与
 * 座位块里这一行**两块并存**（位块那行是公开的「锦帆 N」读数 + 悬停看牌面）。02 票原来的
 * "自己座位跳过手牌等价区"（`skipHandEquivalent`）因此整个撤掉，不是回归。
 */
function heroZoneRows(player) {
  const rows = [];
  // feng-simayi 票 02：牌堆顶的**自见**组件与区条目同构（`skill_id` / `skill_name` / `count` /
  // `cards`），只是服务端**只给持有者**下发牌面（其余座位 `deck_top` 为 `null`）。它与
  // 「舌剑」的公开标签不是一回事：那个全世界都能看，这个只有他。
  const entries = [];
  for (const zone of (player && player.hero_zones) || []) {
    entries.push({ zone, kind: "hero" });
  }
  const deckTop = player && player.deck_top;
  if (deckTop) {
    entries.push({ zone: deckTop, kind: "deck" });
  }
  for (const { zone, kind } of entries) {
    const cards = zone.cards || [];
    const hostVisible = cards.length > 0;
    const zoneCount = Number(zone.count ?? cards.length) || 0;
    const row = document.createElement("div");
    row.className = "hero-zone-row";
    row.setAttribute("data-zone", kind);
    row.setAttribute("data-seat", String(player.seat));
    row.setAttribute("data-skill-id", zone.skill_id || "");
    row.setAttribute("data-cards-visible", hostVisible ? "true" : "false");
    row.setAttribute("data-count", String(zoneCount));
    const labelText = zone.skill_name || zone.skill_id || "武将牌上";
    let tag;
    if (hostVisible) {
      tag = document.createElement("span");
      tag.className = "hero-zone-tag";
      tag.addEventListener("mouseenter", (event) => showCardPreview(cards, event));
      tag.addEventListener("mousemove", (event) => moveCardPreview(event));
      tag.addEventListener("mouseleave", () => hideCardPreview());
    } else {
      tag = document.createElement("span");
      tag.className = "hero-zone-tag static";
      tag.addEventListener("mouseenter", (event) => showCardPreviewNote(
        `牌面仅宿主可见（${zoneCount} 张）`, event));
      tag.addEventListener("mousemove", (event) => moveCardPreview(event));
      tag.addEventListener("mouseleave", () => hideCardPreview());
    }
    tag.setAttribute("data-tag", labelText);
    tag.textContent = `${labelText} ${zoneCount}`;
    row.appendChild(tag);
    rows.push(row);
  }
  return rows;
}

/** **标记**（票 06；用户 Q6）：与武将牌上的牌区同骨架、异色；文本 = 名称×数量。
 *
 * 服务端已按 `(名称, 来源)` 合并 / 分列；前端只读 `markers`（`name` / `count` /
 * `source_label` / `description`）与数量，不自己算合并。悬停 = 来源（+ 效果说明）；
 * 标记没有牌容器（它不是牌）。
 */
function markerRows(player) {
  const rows = [];
  for (const marker of (player && player.markers) || []) {
    const row = document.createElement("div");
    row.className = "marker-row";
    row.setAttribute("data-zone", "marker");
    row.setAttribute("data-seat", String(player.seat));
    row.setAttribute("data-marker", marker.name || "");
    row.setAttribute("data-source-seat", String(marker.source_seat));
    row.setAttribute("data-source-skill-id", marker.source_skill_id || "");
    const tag = document.createElement("span");
    tag.className = "marker-tag";
    const name = marker.name || "";
    const count = Number(marker.count) || 0;
    tag.setAttribute("data-tag", name);
    tag.textContent = `${name}×${count}`;
    const source = marker.source_label || `座位 ${Number(marker.source_seat) + 1}`;
    tag.setAttribute(
      "title",
      marker.description ? `${source}\n${marker.description}` : source,
    );
    row.appendChild(tag);
    rows.push(row);
  }
  return rows;
}

/** **蓄力点**（zhugejin-sp-mou 票 00）：座位卡上一格「蓄力点：X/Y」。
 *
 * 数值原样读服务端下发的 `player.charge`（点数 + **派生的上限** =
 * `sgs.skills.charge_capability` 现算的 Σy）；没有蓄力技时服务端给 `null` ⇒ **一个节点都不加**
 * （用户定义 2：「若没有则不显示」）。前端不自己数技能、也不夹上限。
 */
function chargeRow(player) {
  const charge = player && player.charge;
  if (!charge) return null;
  const cap = Number(charge.cap) || 0;
  if (cap <= 0) return null;
  const points = Math.max(0, Math.min(Number(charge.points) || 0, cap));
  const row = document.createElement("div");
  row.className = "marker-row charge-row";
  row.setAttribute("data-zone", "charge");
  row.setAttribute("data-seat", String(player.seat));
  const tag = document.createElement("span");
  tag.className = "marker-tag charge-tag";
  tag.setAttribute("data-tag", "蓄力点");
  tag.textContent = `蓄力点：${points}/${cap}`;
  tag.setAttribute(
    "title",
    "蓄力点：发动蓄力技消耗；上限 = 你全部蓄力技的 y 之和（X/Y 里的 Y）",
  );
  row.appendChild(tag);
  return row;
}

/** 把武将牌上的牌区、蓄力点与标记铺进一个容器；都空就整块隐藏（不占布局）。
 *
 * **自己座位与对手座位同一条路**（用户 2026-12-07 窗口①：额外手牌区在右侧、区行照画，
 * 两块并存）。02 票的 `skipHandEquivalent` 已整个撤掉——没有调用方再需要那一档。
 */
function fillHeroZones(box, player) {
  if (!box) return;
  box.innerHTML = "";
  const charge = chargeRow(player);
  const rows = [
    ...(charge ? [charge] : []),
    ...heroZoneRows(player),
    ...markerRows(player),
  ];
  box.hidden = rows.length === 0;
  for (const row of rows) box.appendChild(row);
}

/** B：武将块上的**状态标签**（服务端 `hero_tags`：[{tag,label,parts?,card?}]）。没有标签整块隐藏。
 *
 * 只渲染服务端下发的 `label` / `tag` / `parts`，前端不按技能 / 牌面计算"该显示什么"。
 * `parts` 是该标签**需要逐段上色**时的分段文本（skill-display 票 02；spec §4）：
 * 出现时只画 parts（`label` 是同一句话的纯文本，再画一遍就重复了），每段一个
 * `span.hero-tag-part`，`tone` 只可能是 `red` / `black`（服务端 `display.py:SUIT_LABELS`）；
 * 没有 `parts` 时照旧一个 `textContent` 文本节点（既有标签一字不变）。
 *
 * `card`（qunying 票 05 / 用户 2026-11-22 Q4）：标签**附带一张牌面**时（首个载体 =
 * 【舌剑】的「牌堆顶的牌」），悬停 = 跟随鼠标的常规卡面预览——与武将牌上的牌区
 * （`heroZoneRows`）**同一个** `showCardPreview`，不另起一套悬停面。没有 `card` 的标签
 * 不挂任何监听（既有标签零变化）。
 */
function fillHeroTags(box, player) {
  if (!box) return;
  box.innerHTML = "";
  const tags = (player && player.hero_tags) || [];
  box.hidden = tags.length === 0;
  for (const tag of tags) {
    const chip = document.createElement("span");
    chip.className = "hero-tag";
    chip.setAttribute("data-tag", tag.tag || "");
    const parts = tag.parts || [];
    if (parts.length) {
      for (const part of parts) {
        const span = document.createElement("span");
        // 没有 tone 的段（技能名 / 点数）是普通文本，继承 chip 的默认色。
        span.className = ["hero-tag-part", part.tone].filter(Boolean).join(" ");
        span.textContent = part.text || "";
        chip.appendChild(span);
      }
    } else {
      chip.textContent = tag.label || tag.tag || "";
    }
    // huangfusong 票 03：纯文本悬浮说明（「整肃-擂进」一类任务标签）。
    // skill-detail-ux 票 04：说明文本改走**主题浮层**（`#skilltip`，`skillTipHost` 写死属性名），
    // 不再用原生 `title`；没有 `description` 的标签维持现状（不制造死交互）。
    if (tag.description) skillTipHost(chip, "note", { desc: tag.description });
    // 悬浮卡面预览（Q4）：`tag.card` 是旧的**单牌**字段（T23 兼容），`tag.cards` 是多牌
    // 那一档（魔曹植【维清】：一张 chip 挂 N 条记录的原牌）。两者并存的载荷以 `cards`
    // 为准；`showCardPreview` 本来就吃数组（`card-view.js`，超出上限自己画「还有 N 张」）。
    const previewCards = Array.isArray(tag.cards) && tag.cards.length
      ? tag.cards
      : (tag.card ? [tag.card] : []);
    if (previewCards.length) {
      chip.setAttribute("data-has-card", "true");
      chip.addEventListener("mouseenter", (event) => showCardPreview(previewCards, event));
      chip.addEventListener("mousemove", (event) => moveCardPreview(event));
      chip.addEventListener("mouseleave", () => hideCardPreview());
    }
    box.appendChild(chip);
  }
}

/** 一个区域被废除（封印）时的**红色禁止角标**（lei 票 05）。
 *
 * 视觉语言与「技能失效」同一套（`table.js: applySkillState` 的 `.skill-ban` svg、
 * `style.css` 的 `.skill.suppressed`）：**不新增区块形状**——判定行 / 装备格 / 单槽仍是原来
 * 的节点，只叠一个右上角标（`.zone-sealed` + `.zone-ban`）。判据只读服务端下发的
 * `players[].sealed_zones`（lukang-mobile 票 03 起是**槽 id**）：判定 `judge_1..3` +
 * 装备四槽，**每个被废除的槽各画一个**（不再有"整区一个"的形态）；前端不另建区域名单。
 */
function zoneSealMark() {
  const mark = document.createElement("span");
  mark.className = "zone-ban";
  // 垫片的 className / classList 不联动；两处都写（同 `applySkillState`）。
  mark.classList.add("zone-ban");
  mark.setAttribute("aria-hidden", "true");
  mark.innerHTML = '<svg viewBox="0 0 16 16" focusable="false">'
    + '<circle cx="8" cy="8" r="6.4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
    + '<line x1="3.6" y1="12.4" x2="12.4" y2="3.6" stroke="currentColor"'
    + ' stroke-width="1.6" stroke-linecap="round"/></svg>';
  return mark;
}

/** 给一个槽节点叠禁止角标；``label`` 是中文槽名（写进悬停全文，不写新文案层）。 */
function markSealedZone(node, label) {
  node.classList.add("zone-sealed");
  node.setAttribute("data-sealed", "true");
  node.setAttribute("title", `${label}已废除（封印）`);
  node.appendChild(zoneSealMark());
  return node;
}

/** 右侧判定 / 装备区（两个容器，`data-zone` 落在行上——与旧读取口一致）。
 *  **武将牌上的牌区**不在这里：它画在**武将块**里（见 :func:`heroZoneRows`），
 *  因为座位卡的右侧块装不下【谦逊】整手牌那样的行。 */
function sideBlockRows(player, ctx) {
  const seat = ctx.snapshot.seat;
  const ownSeat = Number(player.seat) === Number(seat);
  const baseInteractive = ownSeat
    && Boolean(isProvide(ctx.pendingNow) || state.preactivation);
  // 「自己区域内选牌」也把装备区接成可点（铁骑 / 结姻 / 贯石斧等）：手牌本来就是
  // 牌桌表面，装备槽此前只在"提供一张 B / 预发动"时才接点击。判据仍是载荷形状。
  // qunying 票 03a：跨座位公开区面与 own-zone 面并列——那个面里**任何座位**的装备 / 判定
  // 槽都要能点（见下面的 `publicPick`），这里的 ownSeat 闸只服务自己的区域。
  const publicPick = isPublicZonePick(ctx.pendingNow);
  const equipPick = ownSeat
    && (isOwnZonePick(ctx.pendingNow) || publicPick)
    && ownPickHasEquip(ctx.pendingNow);
  // **改判窗口也接装备区**（2026-11-08 实机报障：鬼道 / 鬼才点不了装备区的牌）：
  // 改判窗口是 `RESPOND` 的**手选面**（`isHandPick`），候选区 = 手牌 ∪ 装备区
  // （`SkillDef.rejudge_zones`），可装备槽此前只在自己的选牌面（`isOwnZonePick`）里接
  // 点击 ⇒ 装备区那张黑牌画得出来、却点不动。判据与手牌区**同一条**：手选面 ∧
  // 候选索引里有它（`cardSelectable`）；不认技能名、不认窗口成因。
  const equipCardPick = (card) => ownSeat
    && Boolean(card)
    && isHandPick(ctx.pendingNow)
    && cardSelectable(ctx.pendingNow, card.card_id);
  // 预发动选牌步**不限于自己的区域**：【麒麟弓】的第一步只铺目标装备区的坐骑槽，清单的
  // `zones` / pool 都在 `preactivationCardPickable` 里读；目标座位的槽因此也要接点击。
  const preactivationPick = (zone, card) =>
    preactivationCardPickable(ctx.pendingNow, card, zone);
  // 封印闭集只读服务端下发的 `players[].sealed_zones`（lukang-mobile 票 03 起是**槽 id**：
  // 判定 `judge_1..3` + 装备 `weapon` / `armor` / `horse_offense` / `horse_defense`）。
  const sealedZones = new Set((player && player.sealed_zones) || []);
  // 票 03 / bug-batch 票 01：判定 3 格 = 第一行；装备 4 格 = 第二、三行各 2 格。
  // **行序与 `EQUIP_SLOTS` 一致**：第二行 = 武器 / 防具，第三行 = **攻马（−1）在左、防马（+1）在右**。
  // 行高由 flex 均分（`.slot-row { flex: 1 1 0 }`，装备区容器再吃两行），块放大后不许
  // 退回旧的定宽定高。
  const judge = document.createElement("div");
  judge.className = "slot-row judge-row";
  judge.setAttribute("data-zone", "judge");
  judge.setAttribute("data-seat", String(player.seat));
  for (const layout of judgeSlotLayout(player.judge)) {
    const slotNode = miniSlotNode({
      ...layout,
      card: layout.card,
      interactive: baseInteractive
        || preactivationPick("judge", layout.card)
        || publicPick,
      ctx,
    });
    // 逐槽一个角标（三个判定槽各画一个；判定行本身不再画）。
    if (sealedZones.has(layout.sealKey)) {
      markSealedZone(slotNode, "判定槽");
    }
    judge.appendChild(slotNode);
  }
  // 装备区仍是**一个** `data-zone="equip"` 容器（`anim.js` 按它在里面逐槽找具体槽位），
  // 里面两行 `.slot-row` 各 `flex: 1`。容器自己吃两行的高度（`flex: 2 1 0`）。
  const equip = document.createElement("div");
  equip.className = "equip-rows";
  equip.setAttribute("data-zone", "equip");
  equip.setAttribute("data-seat", String(player.seat));
  // 票 26（用户 2026-11-17 实机口径）：距离读数**复用坐骑槽**——`attack` 归攻马槽、
  // `defense` 归防马槽（没有坐骑牌也照样画在对应槽里）；两侧**不互相抵消**，各自为 0 时不画。
  const bonus = (player && player.distance_bonus) || {};
  const attackBonus = Math.min(0, Math.trunc(Number(bonus.attack) || 0));
  const defenseBonus = Math.max(0, Math.trunc(Number(bonus.defense) || 0));
  const equipSlotNode = (layout) => {
    const distanceBonus = layout.slot === "horse_offense"
      ? attackBonus
      : (layout.slot === "horse_defense" ? defenseBonus : 0);
    const slotNode = miniSlotNode({
      ...layout,
      card: layout.card,
      interactive: baseInteractive || equipPick
        || equipCardPick(layout.card)
        || preactivationPick("equip", layout.card)
        || publicPick,
      distanceBonus,
      ctx,
    });
    // 装备槽同样**逐槽**一个角标（装备格本身不画）。
    if (sealedZones.has(layout.slot)) {
      markSealedZone(slotNode, `${EQUIP_SLOT_LABELS[layout.slot] || "装备"}槽`);
    }
    return slotNode;
  };
  const layouts = equipSlotLayout(player.equip);
  for (const pair of [layouts.slice(0, 2), layouts.slice(2)]) {
    const row = document.createElement("div");
    row.className = "slot-row";
    for (const layout of pair) row.appendChild(equipSlotNode(layout));
    equip.appendChild(row);
  }
  return [judge, equip];
}

function sideBlockNode(player, ctx) {
  const block = document.createElement("div");
  block.className = "side-block";
  for (const row of sideBlockRows(player, ctx)) block.appendChild(row);
  return block;
}

/** 左武将块：**局部放大的立绘 + 上下两条深色边框带 + 压在块面上的读数药丸**。
 *
 * 块内次序 = 立绘层（铺满、在底）→ 上边框带（势力 / 名称 / 身份）→ 下边框带（体力条）
 * → `.hb-chips`（手牌 / 座位读数、高亮文字、武将牌上的牌区与标记、状态标签）→ 横置 /
 * 翻面 / 阵亡叠加。
 *
 * **立绘层**（2026-12-04 用户改判：牌桌要立绘，且要「局部放大」的特写）：`applyHeroPortrait`
 * 按显示名称查 `/api/portraits`，把 `{zoom, x, y}`（开局页调、localStorage 保存）写成
 * `background-size / background-position`。缺图 ⇒ `data-empty="1"`，块面回纸色 + 姓氏单字。
 * 用背景图而不是 `<img>`：座位节点每次 `renderTable` 都会重建，`<img>` 会重新解码 / 布局，
 * 实机看得到一帧发糊；背景图走缓存，重贴不闪。
 *
 * ``flags`` 是**这一轮**的完整状态类（含 seatInteraction 给的 targetable / tsel）；
 * 高亮文字必须与座位节点的类同源，不能各自再算一遍。
 */
function heroBlockNode(player, view, ctx, flags) {
  const block = document.createElement("div");
  block.className = "hero-block";
  // 立绘层：铺满整块（上 / 下边框带压在它上面）；有图 / 无图只差 data-portrait 一个属性。
  const portrait = document.createElement("div");
  portrait.className = "hero-portrait";
  portrait.setAttribute("aria-hidden", "true");
  const hasPortrait = typeof applyHeroPortrait === "function"
    ? applyHeroPortrait(portrait, heroNameOf(player, view))
    : false;
  block.setAttribute("data-portrait", hasPortrait ? "1" : "0");
  block.appendChild(portrait);
  // 上边框带：势力印 + 显示名 + 身份徽标（画在带上，不压在画上）。
  const top = document.createElement("div");
  top.className = "hb-frame hb-top";
  if (player.kingdom_label) {
    const kingdom = document.createElement("span");
    kingdom.className = `kingdom ${player.kingdom || ""}`;
    kingdom.textContent = player.kingdom_label;
    kingdom.setAttribute("title", `势力：${player.kingdom_label}`);
    top.appendChild(kingdom);
  }
  const name = document.createElement("span");
  name.className = "hero-name";
  name.textContent = heroNameOf(player, view);
  top.appendChild(name);
  const badge = identityBadgeView(player, ctx.identityMode);
  if (badge.label) {
    const identity = document.createElement("span");
    identity.className = badge.className;
    identity.textContent = badge.label;
    identity.setAttribute("title", badge.title);
    top.appendChild(identity);
  }
  block.appendChild(top);
  // 下边框带：体力条（`damage-fx` / `vital-fx` 的飘字硬线仍按 `.hp-bar` 的下沿量，
  // 父节点换了、测量口不变）。
  const bottom = document.createElement("div");
  bottom.className = "hb-frame hb-bottom";
  bottom.appendChild(hpBarNode(player));
  block.appendChild(bottom);
  // 压块面的药丸（浅色底，保可读）：裁决明确"手牌 N / 标记 N 这些没关系"。
  const chips = document.createElement("div");
  chips.className = "hb-chips";
  const tags = document.createElement("div");
  tags.className = "seat-tags";
  fillSeatTags(tags, flags);
  chips.appendChild(tags);
  // M6 票 19：武将牌上的牌区（一个放置区一行；没有区时整块隐藏）。
  const zones = document.createElement("div");
  zones.className = "hero-zones";
  fillHeroZones(zones, player);
  chips.appendChild(zones);
  // B：手牌上限 / 裸衣等状态标签（服务端 hero_tags）。
  const heroTags = document.createElement("div");
  heroTags.className = "hero-tags";
  fillHeroTags(heroTags, player);
  chips.appendChild(heroTags);
  // M7 票 23 的第三处显示：副本全局技能标签（挂到**受影响的座位**上；没有就不画节点）。
  const pve = pveGlobalNode(player);
  if (pve) chips.appendChild(pve);
  const foot = document.createElement("div");
  foot.className = "seat-foot";
  const hand = document.createElement("span");
  hand.innerHTML = `手牌：<b>${handReading(player)}</b>`;
  const seat = document.createElement("span");
  seat.innerHTML = `座位 <b>${player.seat}</b>`;
  foot.appendChild(hand);
  foot.appendChild(seat);
  chips.appendChild(foot);
  block.appendChild(chips);
  // 横置 = 武将块上的一条铁索贴图（`fx-chain.js` 画的常态）；酒 = 席位泛红（只上类，无「酒」字
  // 徽章）；阵亡 = 蒙灰 + 大号「阵亡」覆盖中心。三个状态可以同时存在、互不遮挡（CSS 分层）。
  // 贴图本身不在这里画：`table.js:renderTable` 末尾的 `chainFxSync()` 按当前矩形重贴（座位节点
  // 每次重绘都会重建），这里只负责"横置时有一块画布"。
  if (player.chained) block.appendChild(chainMarkNode());
  // 翻面 = 与阵亡同一套"蒙灰"覆盖层，但**不**配文字（用户裁定：文字会遮挡标记）。
  // 三态（横置 / 翻面 / 阵亡）可以同时存在，CSS 分层互不遮挡。
  if (player.flipped) block.appendChild(flippedLayerNode());
  if (!player.alive) block.appendChild(deadTagNode());
  // U1-06：右键**武将块** = 武将详情；装备 / 判定 / 手牌不响应右键（它们只悬停出描述）。
  // 接线与自己的静态块共用 `bindHeroDetailContext`（止冒泡：外壳只负责屏蔽浏览器菜单）。
  bindHeroDetailContext(block, player.seat);
  return block;
}

/** 横置（连环状态）的常态铁索：一块**画布**，不是虚线（chain-death-voices 票 01）。
 *
 * 为什么是 canvas 而不是 CSS 背景图：贴图由 `SgsChainFX.bakeStatic()` 运行时按武将块尺寸
 * 烘焙（烟测垫片没有 `toDataURL`，改不了 data URL；顺带不新增二进制、随 dpr 现烘）。
 * 本函数只建节点；画面与"演完才挂"的抑制态都归 `fx-chain.js:chainFxSync()`。
 * 自己的座位有一份常驻节点（`index.html` 的 `#t-self-chain`），两条路是同一个 class。
 */
function chainMarkNode() {
  const mark = document.createElement("canvas");
  mark.className = "chain-mark";
  mark.setAttribute("title", "横置（连环状态）");
  return mark;
}

function flippedLayerNode() {
  const layer = document.createElement("div");
  layer.className = "flipped-layer";
  layer.setAttribute("title", "翻面（背面朝上：跳过你的下个回合）");
  return layer;
}

function deadTagNode() {
  const tag = document.createElement("div");
  tag.className = "dead-tag";
  const text = document.createElement("span");
  text.className = "dead-text";
  text.textContent = "阵亡";
  tag.appendChild(text);
  return tag;
}

/** 一个对手座位卡：环桌几何（`table.js:RING_STAGE` / `RING_SEAT`）落在节点的 `data-ring-*`
 *  与 inline style 上。**没有角度了**（椭圆已换成贴边马蹄）：`data-ring-t` 是沿周长走过的
 *  距离（设计单位），沿周长等距在这条读数上就是相邻差恒等（烟测 U1-01c 按它断）。 */
function seatCardNode(player, position, view, ctx) {
  const box = document.createElement("div");
  box.className = "seat opponent";
  const { classes, handler } = seatInteraction(player, ctx);
  const flags = ctx.flagsFor(player, classes);
  applySeatState(box, flags);
  box.setAttribute("data-seat", String(player.seat));
  box.setAttribute("data-ring-t", position.t.toFixed(2));
  box.setAttribute("data-ring-x", position.x.toFixed(2));
  box.setAttribute("data-ring-y", position.y.toFixed(2));
  box.style.left = `${(position.x / RING_STAGE.width) * 100}%`;
  box.style.top = `${(position.y / RING_STAGE.height) * 100}%`;
  // 外矩形也按环区百分比写：尺寸的真源只有 `table.js:RING_SEAT`（CSS 里一个数都不留）。
  const cardSize = ringSeatBoxCss();
  box.style.width = cardSize.width;
  box.style.height = cardSize.height;
  box.appendChild(heroBlockNode(player, view, ctx, flags));
  box.appendChild(sideBlockNode(player, ctx));
  // 其他座位的询问（U1-03）：紧贴武将信息下方显示文本，不给按钮 / 倒计时。
  if (ctx.pendingNow && !ctx.ownPending && Number(ctx.pendingNow.actor) === Number(player.seat)) {
    const line = document.createElement("div");
    line.className = "seat-prompt";
    line.setAttribute("data-seat", String(player.seat));
    line.textContent = "正在响应…";
    box.appendChild(line);
  }
  // 点击 / 键盘（Tab + 回车 / 空格）走同一个 handler（`bindSeatActivation`）。
  bindSeatActivation(box, handler);
  return box;
}

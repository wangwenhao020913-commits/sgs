/* SGS 前端 · 卡面：选中 / 置灰 / 槽位派生与点牌分派。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 */
"use strict";

/* ------------------------------------------------- 提供一张 B（票 14） */

/** 这一步是不是**"提供一张 B"**（票 14）：``provide_type`` 非空 = B 的牌名 id。
 *
 * 服务端只在**成本 / 续用 / 被问使用或打出**这类"提供一张 B"的询问上下发它
 * （`flow.PickProvide`）。这种面**就地**渲染：候选牌在本人手牌 / 装备区 / 判定区
 * 直接亮起，不新开选择区（用户裁定 7）。
 */
function isProvide(pending) {
  return Boolean(pending) && pending.kind === "SELECT_CARDS" && Boolean(pending.provide_type);
}

/** "提供一张 B"面上这张牌对应的**槽位序号**（票 14）；``-1`` = 这张牌不在候选面里。
 *
 * 面上位置（不是牌 id）才是提交要的答案：虚拟 B 背后没有实体牌，服务端的 ``picks``
 * 是面内下标。两类命中：
 *
 * 1. **实体 B**：槽上的牌面就是这张牌（手牌 / 装备 / 判定区里的【杀】）；
 * 2. **转化来源**：服务端 ``virtual_index`` 按来源实体牌给出面内那张虚拟 B 的 id
 *    （【龙胆】的【闪】/【武圣】的红牌）。预发动（点了技能按钮）后只认那条技能的方向。
 */
function provideSlotIndex(pending, cardId) {
  if (!isProvide(pending)) return -1;
  const slots = pending.slots || [];
  for (let index = 0; index < slots.length; index += 1) {
    const face = slots[index].card;
    if (face && String(face.card_id) === String(cardId)) return index;
  }
  let aliases = cardAliases(pending, cardId);
  if (state.convertSkill !== null) {
    aliases = aliases.filter((alias) => (alias.skill_ids || []).includes(state.convertSkill));
  }
  for (const alias of aliases) {
    const index = slots.findIndex(
      (slot) => slot.card && String(slot.card.card_id) === String(alias.card_id),
    );
    if (index >= 0) return index;
  }
  return -1;
}

/** 服务端在这一问里**授予观看 / 点名**、且就是自家手牌的那张牌（zhugejin-sp-mou 票 05）。
 *
 * 判据只读载荷形状：`SELECT_OPTION` ∧ `revealed` 里含这张牌。当前唯一生产者 = 改判窗口
 * SUBJECT 档的第 ③ 问（引擎 `_rejudge_subject_offer` 把被判定者挑中的那张随 `revealed`
 * 下发）：投影按查看者收口（`_mask_watched_faces` 对非应答者把 `revealed` 抹空）⇒ 只有
 * 被问的那个人看得到这一格。别的 `revealed`（【遗计】的牌堆顶、【义起】的弃牌堆顶、
 * 【尸计】看别人的手牌）都不是**自家手牌**里的牌，命中不了这张。
 */
function watchedOwnHandCard(pending, cardId) {
  if (!pending || pending.kind !== "SELECT_OPTION") return false;
  const cards = pending.revealed || [];
  return cards.some((card) => card && String(card.card_id) === String(cardId));
}

/** 弃牌询问的**可弃池**（hand-stack 票 02）：服务端下发的 ``pending.pickable``；
 *  ``null`` = 这一问没有这份保证。
 *
 * 投影只对 ``DISCARD``、且只在查看者就是应答者时下发（`projection.py:pending_payload`）。
 * **键的缺席是保证**：合成载荷 / 旧载荷 / 别人的面都读不到它 ⇒ 两个读取方（本文件的
 * `cardFace` 与 `interaction.js:toggleDiscardPick`）都退回今天的行为（不灰、点了就收）。
 */
function discardPickable(pending) {
  const ids = pending && pending.pickable;
  return Array.isArray(ids) ? new Set(ids.map(String)) : null;
}

/** 这张手牌在这一问里**可不可以被弃**——唯一判据，置灰 / 已选 / 收牌三处同读。
 *
 * ``pending.pickable`` 缺席（合成 / 旧载荷）⇒ 一律可以：不新增任何约束。
 */
function discardPickAllowed(pending, cardId) {
  const pool = discardPickable(pending);
  return pool === null || pool.has(String(cardId));
}

/** 保留模式下"不计入上限、自动留下"的牌为什么点不动（spec §2 Q15 / §3.2）。
 *
 * 这一串是**唯一判据**：`cardFace` 把它当 `note` 返回 ⇒ `cardFaceNode` 拼进悬停 `title`；
 * `interaction.js:cardChip` 按同一串挂牌面底部的「不计入上限」小字。两处都只读这一份文案。
 * 只在保留模式给：弃置模式下这几张只是常规 `.dis`（今天的行为），不多一行字。
 */
const DISCARD_AUTO_KEEP_NOTE = "不计入手牌上限：弃牌阶段不能弃置这张，自动留下";

/** 牌面底部小字的文案（9 号字，`style.css` 的 `.card.face .discard-auto-mark`）。 */
const DISCARD_AUTO_KEEP_MARK = "不计入上限";

/** 这一问能不能进保留模式（spec §2 Q9-1：`0 < 留 < 弃`）。返回**要留下几张**；不能进 ⇒
 *  `null`（没有入口，`state.keepMode` 也进不去）。
 *
 *  `留 = 可弃数 − count` 是 `discardPlan` 保留档的 cap（同一份派生，不另算
 *  `pending.pickable.length - count`）；`pending.pickable` 缺席 ⇒ 一律 `null`——**键的
 *  缺席是保证**（合成 / 旧载荷 / 别人的面都读不到这份池，fail-closed 退回今天的行为）。
 */
function discardKeepCap(pending) {
  if (!pending || discardPickable(pending) === null) return null;
  const cap = discardPlan(pending, [], true).cap;
  const count = Math.max(0, Number(pending.count || 0));
  return cap > 0 && cap < count ? cap : null;
}

/** 这张牌此刻的 ``{selectable, selected, picked, slotIndex}``——**唯一**的置灰 / 选中派生
 *  （票 14 §D）。``selected`` = 焦点牌；``picked`` = 已收进待弃置 / 面内已选 / 预发动已选。
 *
 * 输入只有"当前询问 + 这张牌"：没有一处缓存上一问的置灰，:func:`renderTable` 每次
 * 整体重算，`state.picks` 又在新询问到达时由 :func:`resetSelection` 清空 ⇒
 * **进询问 / 换询问 / 退出询问**三个时点各自只看当前状态，不叠加、不粘滞（用户逐字要求）。
 * 无询问（退出询问）按"候选索引里有没有它"退回可不用/打出，而不是保留上一问的亮面。
 */
function cardFace(pending, card) {
  const slotIndex = provideSlotIndex(pending, card.card_id);
  if (slotIndex >= 0) {
    const total = (pending.spec && pending.spec.total) || [1, 1];
    const picked = state.picks.includes(slotIndex);
    return {
      selectable: picked || state.picks.length < total[1],
      selected: false, picked, slotIndex,
    };
  }
  if (isOwnHandSinglePick(pending)) {
    // 单张自己区域面（火攻 / 铁骑等同花色弃牌）：只有面里那几张可点；点一张即提交。
    const slots = pending.slots || [];
    const slotIndex = slots.findIndex(
      (slot) => slot.card && String(slot.card.card_id) === String(card.card_id),
    );
    return { selectable: slotIndex >= 0, selected: false, picked: false, slotIndex };
  }
  if (isOwnZonePick(pending)) {
    // 多张自己区域面（结姻两张 / 贯石斧两张 / 业炎四色成本等）：点牌收进 `picks`，
    // 点「提交」送出。**票 15**：哪几张此刻点得动由预览回包的 `disabled` 回答（服务端
    // 用候选生成期那个枚举器现算），前端不数花色、不推导任何规则。
    const slots = pending.slots || [];
    const slotIndex = slots.findIndex(
      (slot) => slot.card && String(slot.card.card_id) === String(card.card_id),
    );
    const picked = slotIndex >= 0 && state.picks.includes(slotIndex);
    const total = (pending.spec && pending.spec.total) || [1, 1];
    const full = state.picks.length >= Math.max(1, total[1]);
    const taken = slotIndex >= 0 && ownPickSlotDisabled(pending, slotIndex);
    return {
      selectable: slotIndex >= 0 && (picked || (!taken && !full)),
      selected: false,
      picked,
      slotIndex,
    };
  }
  if (isDiscardPick(pending)) {
    // hand-stack 票 02：`selectable` 再与**可弃池**（`pending.pickable`）取交——池外的牌
    // 不可点、**即使载荷里已经在 `picks` 里也不画 `.picked`**（它本来就选不进去）。
    // 键缺席 ⇒ 池 = null ⇒ 与今天逐字节一致（合成 / 旧载荷不受影响）。置灰沿用 `.dis`，
    // 不新增半透明 / 去色类（spec §2 Q15）。
    // hand-stack 票 03：可点 / 已选 / 封顶全部改读**唯一派生** `discardPlan`——保留模式下
    // `picks` 记的是"我要留下"的牌（`plan.keep`），弃置模式下记的是"我要弃"的牌
    // （`plan.discard`）；`plan.cap` 是这一模式的封顶（留 4 / 弃 8）。池外的牌在保留模式
    // 是"自动留下"：仍画**常规** `.dis`，只在悬停 / 底部小字里说明（Q15，不搬变体 A）。
    const keep = discardKeepActive(pending);
    const plan = discardPlan(pending, state.picks, keep);
    const allowed = discardPickAllowed(pending, card.card_id);
    const chosen = keep ? plan.keep : plan.discard;
    const picked = allowed
      && chosen.some((id) => String(id) === String(card.card_id));
    const autoKept = keep && !allowed;
    return {
      selectable: allowed && (picked || state.picks.length < plan.cap),
      selected: false,
      picked,
      slotIndex: -1,
      note: autoKept ? DISCARD_AUTO_KEEP_NOTE : "",
    };
  }
  if (watchedOwnHandCard(pending, card.card_id)) {
    // 服务端在**选项确认步**里点名的那张**自家手牌**（zhugejin-sp-mou 票 05：【缓释】第 ③
    // 问把被判定者挑中的那张随 `revealed` 下发）——只读高亮，画成「已选」的绿框 + ✓：
    // 这一步问的是"用不用这张牌"，持有者必须一眼看出是哪一张。它**不是候选**（点它无效：
    // `toggleFocus` 只在手选面里生效）。
    return { selectable: false, selected: false, picked: true, slotIndex: -1 };
  }
  if (state.preactivation) {
    const pa = state.preactivation;
    const options = preactivationCardOptions(pending);
    const answer = pa.answers[pa.cursor];
    const picked = Boolean(answer && answer.values.includes(card.card_id));
    // 票 12：``options`` 从"能点的来源"升级成"这一步列出的来源"——置灰的源牌也在里面
    // （删掉会让玩家以为清单漏牌），可点集合 = ``options − disabled``。
    const offered = options !== undefined
      && (options === null || options.includes(String(card.card_id)));
    const blocked = preactivationItemDisabled(pa, pa.cursor, card.card_id);
    // 票 10（多来源步的 `groups`）：已选的牌恒可点（再点 = 取消）；其余牌还要能**落进**
    // 某一组合法来源才可点 ⇒ 点过 ♦9杀 之后 ♠ / ♣ 直接置灰，凑不出不同花色的一对
    // （§4 的死路从源头消失）。`groups` 缺省 ⇒ 与改前逐张一致。
    const selectable = !blocked && offered && (picked
      || preactivationGroupAccepts(pa, pa.cursor, answer ? answer.values : [], card.card_id));
    return {
      selectable,
      selected: false,
      picked,
      slotIndex: -1,
      note: blocked ? PREACTIVATION_SOURCE_NO_PRODUCT : "",
    };
  }
  // 手牌入口的预发动（W5-02b 借刀）：点它进入两步清单。同一张牌**还**有技能授予的重铸时
  // 点牌先给焦点（见 :func:`activateCard`，票 05）——故有无重铸都要画选中态：焦点落在这张
  // 牌上却没有视觉反馈会让玩家以为没点中。
  if (cardPreactivationManifest(pending, card)) {
    return {
      selectable: true,
      selected: state.focusCardId === card.card_id,
      picked: false,
      slotIndex: -1,
    };
  }
  // **强制转化**的手牌（‘只能’型，神关羽【武神】）：手牌区画的是产物（「转」+ 属性色），
  // 点它 = 进入该技能的转化清单（来源步预选这张牌），再点座位提交。没有直接候选也点得动。
  if (pending && convertedForm(pending, card.card_id)) {
    return { selectable: true, selected: false, picked: false, slotIndex: -1 };
  }
  const selectable = pending
    ? (isHandPick(pending) ? cardSelectable(pending, card.card_id) : cardUsable(pending, card.card_id))
    : false;
  return {
    selectable, selected: state.focusCardId === card.card_id, picked: false, slotIndex: -1,
  };
}

/** 点一张牌：按 :func:`cardFace` 给出的**当前模式**分派（提供 B / 弃牌 / 预发动 / 设焦点）。
 *
 * 牌桌选择入口的**总闸**：只读态（D8，当前步骤的表面是弹窗）里一次都不分派；被分派到的
 * 四个函数也各自再问一次 `selectionEnabled()`（它们还有别的调用方，例如键盘 / 烟测）。
 *
 * **牌名级预发动与重铸并存**（票 05 / 缺陷 A）：`cardPreactivationManifest` 原先排在这里、
 * 无条件抢在 `toggleFocus` 之前，于是一张♣【借刀杀人】永远只进清单、设不上 `focusCardId`，
 * 而重铸入口只认焦点 ⇒ 「重铸」永远不出现。现在只有**没有**重铸候选的牌才由点牌进清单；
 * 两者都有的牌点牌 = 设焦点，清单入口由 `options.js:renderReforgeEntry` 并列渲染。
 */
function activateCard(pending, card, face) {
  if (!selectionEnabled()) return;
  if (isProvide(pending)) {
    if (face.slotIndex >= 0) toggleProvidePick(face.slotIndex);
    return;
  }
  if (isOwnHandSinglePick(pending)) {
    if (face.slotIndex >= 0) submitOwnHandSinglePick(pending, face.slotIndex);
    return;
  }
  if (isOwnZonePick(pending)) {
    if (face.slotIndex >= 0) {
      toggleSlotPick(pending, face.slotIndex);
      renderTable();
      renderPending(state.view);
    }
    return;
  }
  if (isDiscardPick(pending)) { toggleDiscardPick(card.card_id); return; }
  if (state.preactivation) { togglePreativationCard(card.card_id); return; }
  const manifest = cardPreactivationManifest(pending, card);
  if (manifest) {
    // 票 05 / 缺陷 A：一张♣【借刀杀人】同时有**牌名级预发动**（两步清单）与技能授予的
    // **重铸**（【连环】）时，清单先手会把重铸入口挡死——重铸入口只认 `focusCardId`
    // （`options.js:renderReforgeEntry`），而进清单永远设不上焦点。有重铸候选就给焦点，
    // 清单改由控件区并列的「使用【X】」入口进入（`renderReforgeEntry`，落法 = 并存）；
    // 没有重铸候选的牌维持"点牌 = 进清单"（借刀的本行不变）。
    if (reforgeAction(pending, card.card_id) === null) {
      enterCardPreativation(pending, card, manifest);
      return;
    }
  }
  // 强制转化（‘只能’型）：有产物、且这张牌此刻没有直接候选 ⇒ 点它 = 走转化清单。
  if (convertedForm(pending, card.card_id) && !cardSelectable(pending, card.card_id)) {
    enterConvertedForm(pending, card);
    return;
  }
  toggleFocus(card.card_id);
}

/** 点一张牌：按**此刻**的视图重算询问与四态，再走 :func:`activateCard` 的同一套分派。
 *
 * 渲染时捕获的 `pending` / `face` 可能已经过期：预发动是**纯本地态**切换（`pending` 与
 * `seq` 都不变），`state.view.pending` 也可能在旧 DOM 还没重建时换成了下一问。调用方
 * （额外手牌区的点击）因此一律现读 `state.view.pending` 并重算 :func:`cardFace`——
 * 不再信任上一问的闭包；判定"能不能点 / 点进哪条分支"仍只住 :func:`cardFace` 与
 * :func:`activateCard` 两处，这里不另写一份。
 */
function activateCardNow(card) {
  const pending = state.view ? state.view.pending : null;
  const face = state.playback
    ? { selectable: false, selected: false, picked: false, slotIndex: -1 }
    : cardFace(pending, card);
  activateCard(pending, card, face);
}

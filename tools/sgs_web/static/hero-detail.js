/* SGS 前端 · 武将详情模态（U1-06）。
 *
 * 加载顺序见 index.html（U1-00 拆分）；本文件不需要构建步骤。
 *
 * 票面（spec §3.1–3.2 / hero-portraits 票 05）：
 *  - 右键**武将块** = 详情；右键装备 / 判定 / 手牌不动作，牌桌整体屏蔽浏览器右键菜单；
 *  - 详情是**左文右图**（裁决 §7③ D3）：左栏武将技能在上、分割线、装备技能在下，
 *    技能多 / 描述长时**只有左栏**滚（立绘满高不动）；右栏一张立绘（无图 = 等大空位）；
 *  - 关闭按钮 / ESC 只关它自己（U2-06 起它是**唯一**可叠加的检视窗：盖在询问弹窗上，
 *    关掉后底下的询问弹窗原样恢复）；倒计时不暂停、窗口内不显示；
 *  - **任何时候**都能开：询问态、牌桌事件回放（`state.playback`）、无 pending 的快照态；
 *    回放**页**没有牌桌武将块、也不绑定这个入口；
 *  - 阵亡武将也能点开。
 *
 * 纪律：
 *  - 技能清单读服务端为**每个座位**下发的 `player.skills`（`projection.seat_skill_display`）；
 *    它是只读展示清单（武将牌 + 装备区 + 虚拟装备），不带可用性 / 当前询问 / 本人手牌；
 *  - 详情**不裁决规则**：只画名字、类别、服务端下发的描述（**裁切版**，与首页右栏同一份）；
 *  - 打开详情不改任何询问 / 选择态，关闭也不提交 action——它是纯本地一层窗口。
 */
"use strict";

/** 一个座位的详情技能清单。
 *
 * 新载荷每个座位都带 `player.skills`（含对手与阵亡者）；旧载荷 / 合成视图没有这个键时
 * **只对自己的座位**退回顶层 `view.skills`（旧形状里它只含自己的技能），其余返回空——
 * 前端不自己从武将 id 猜别人的技能（那是第二条真源）。
 */
function detailSkillsFor(player, view) {
  if (player && Array.isArray(player.skills)) return player.skills;
  const ownSeat = view && view.snapshot ? view.snapshot.seat : null;
  if (player && ownSeat !== null && Number(player.seat) === Number(ownSeat)) {
    return view.skills || [];
  }
  return [];
}

/** 右键接线：**武将块**才开详情；其余节点由牌桌外壳统一屏蔽浏览器菜单。
 *
 * `seatOf` 可以是座位号，也可以是一个取座位号的函数（自己的静态块用后者）。
 */
function bindHeroDetailContext(node, seatOf) {
  if (!node) return;
  const resolve = typeof seatOf === "function" ? seatOf : () => seatOf;
  node.addEventListener("contextmenu", (event) => {
    if (event && event.preventDefault) event.preventDefault();
    if (event && event.stopPropagation) event.stopPropagation();
    openHeroDetail(resolve());
  });
}

/** 徽标 / 标签的**主题浮层宿主**（skill-detail-ux 票 04）：原生 `title` → `#skilltip`。
 *
 *  `aria-label` 保留读屏说明（原来那句原生 `title` 就是这枚徽标的可读解释）；宿主属性
 *  统一走 `skill-tip.js:skillTipHost`，这里不写第二套属性名、也不挂逐节点监听。
 */
function detailBadgeTip(node, explanation) {
  const desc = String(explanation || "");
  node.setAttribute("aria-label", desc);
  skillTipHost(node, "note", { desc });
  return node;
}

/** 一条技能行：名称 / ☆ / 类别 / **三态徽标** / 描述全文。
 *
 * M6 票 19（spec「UI：☆ 技能标识、失效 / 失去标识」）：
 * - ☆ = 觉醒后**获得**的技能（服务端 `star`）；
 * - `state = suppressed` ⇒ 徽标「失效」+ `.state-suppressed`："有但被挡住"；
 * - `state = lost` ⇒ 徽标「失去」+ `.state-lost`（CSS 划掉名字）："没了"；
 * - `active` ⇒ 不挂徽标（不制造噪声）。
 *
 * skill-detail-ux 票 04 / spec §2.4 起：
 * - **行内正文 = 当前等级文案**（`skillShownText` / `skillShownSegments` 两个服务端读口）；
 *   普通段 `textContent`、术语段一个 `span.skill-term`（点线下划线 + 主题浮层宿主）。
 *   前端**不**裁 / 不拼 / 不写正则（票 01 的引号约定只在服务端切段）；分段缺失（旧载荷 /
 *   合成夹具）时退回当前显示文本的整段——仍是服务端下发的文本原样印；
 * - **技能名**：仅当行内文本 ≠ 服务端下发的默认完整描述（`description`）时才挂悬停宿主
 *   （实线下划线，悬停出默认完整描述）；相同则不挂（不制造死交互）；
 * - **徽标**（☆ / 已用 / 已觉醒 / N级 / 失效 / 失去）的 `title` → 主题浮层宿主，`aria-label`
 *   保留（`detailBadgeTip`）。
 *
 * 判据全读服务端字段，本函数不裁决技能是否生效。
 */
function detailSkillRow(skill) {
  const row = document.createElement("div");
  const state = (skill && skill.state) || "active";
  const stateLabel = skillStateLabel(skill);
  const shownText = skillShownText(skill);
  row.className = `detail-skill state-${state}`;
  row.setAttribute("data-skill-id", skill.skill_id);
  row.setAttribute("data-state", state);
  row.setAttribute("data-skill-type", String((skill && skill.skill_type) || "NORMAL"));
  const head = document.createElement("div");
  head.className = "skill-head";
  const name = document.createElement("span");
  name.className = "skill-name";
  const nameText = String(skill.name || skill.skill_id);
  name.textContent = nameText;
  const fullDescription = String(skill.description || "");
  if (shownText !== fullDescription) {
    name.classList.add("has-tip");
    skillTipHost(name, "skill", { name: nameText, desc: fullDescription });
  }
  head.appendChild(name);
  const star = skillStarLabel(skill);
  if (star) {
    const mark = document.createElement("span");
    mark.className = "skill-star";
    mark.textContent = star;
    detailBadgeTip(mark, "☆ 技能：觉醒后获得");
    head.appendChild(mark);
  }
  const type = document.createElement("span");
  type.className = "skill-type";
  type.textContent = skillKindLabel(skill);
  head.appendChild(type);
  // 限定 / 觉醒的**整局状态**（2026-12-04 UI 套件）：详情与牌桌技能格回答同一件事
  // （有没有用过 / 有没有觉醒）。字段由 `seat_skill_display` / `build_skills` 从引擎
  // 只读口下发；缺字段按 false（旧载荷）——不在这里猜。
  const life = detailSkillLifecycle(skill);
  if (life) {
    const badge = document.createElement("span");
    badge.className = `skill-life ${life.key}`;
    badge.textContent = life.text;
    detailBadgeTip(badge, life.hint);
    head.appendChild(badge);
  }
  if (stateLabel) {
    const badge = document.createElement("span");
    badge.className = `skill-state ${state}`;
    badge.textContent = stateLabel;
    detailBadgeTip(
      badge,
      state === "lost" ? "失去：技能已不在，且不可恢复" : "失效：技能还在，作用域到期即恢复",
    );
    head.appendChild(badge);
  }
  const text = document.createElement("p");
  const segments = skillShownSegments(skill);
  if (!segments.length) {
    text.textContent = shownText;
  } else {
    for (const segment of segments) {
      const value = segment || {};
      const chunk = String(value.text === undefined || value.text === null ? "" : value.text);
      if (value.kind === "term") {
        const term = document.createElement("span");
        term.className = "skill-term";
        term.textContent = chunk;
        skillTipHost(term, "term", { name: chunk, desc: value.description });
        text.appendChild(term);
      } else {
        text.appendChild(document.createTextNode(chunk));
      }
    }
  }
  row.appendChild(head);
  row.appendChild(text);
  return row;
}

/** 限定 / 觉醒 / 可升级 的**整局状态**徽标；其余技能（含普通主动 / 被动）返回 `null`（不出字）。
 *
 * 可升级技能（bingshi-shi-zhonghui 票 05；用户 2026-12-06 Q15 = B）：与「已用 / 未用」
 * 「已觉醒 / 未觉醒」同处一行、同一个 `.skill-life` 徽标位，只是文字换成「N级」——用户原话
 * 「像觉醒技显示是否觉醒那样」。判据只读服务端下发的 `level_max` / `level`（缺 `level`
 * 按 1 级，旧载荷不带这两个键）；前端**不猜**"这条技能能不能升级"。
 */
function detailSkillLifecycle(skill) {
  if (!skill || skill.state === "lost") return null;
  if (skill.skill_type === "LIMITED") {
    const used = Boolean(skill.limited_used);
    return {
      key: used ? "limited-used" : "limited-unused",
      text: used ? "已用" : "未用",
      hint: used ? "限定技：本局已经发动过" : "限定技：本局尚未发动",
    };
  }
  if (skill.skill_type === "AWAKENING") {
    const awakened = Boolean(skill.awakened);
    return {
      key: awakened ? "awakened" : "dormant",
      text: awakened ? "已觉醒" : "未觉醒",
      hint: awakened ? "觉醒技：本局已经觉醒" : "觉醒技：本局尚未觉醒",
    };
  }
  if (Number(skill.level_max) > 1) {
    const lv = Number(skill.level) || 1;
    return {
      key: "level",
      text: `${lv}级`,
      hint: `可升级技能：当前 ${lv} 级（最高 ${Number(skill.level_max)} 级）`,
    };
  }
  return null;
}

function detailSection(className, title, skills, emptyText) {
  const section = document.createElement("section");
  section.className = `detail-section ${className}`;
  const heading = document.createElement("h3");
  heading.textContent = title;
  section.appendChild(heading);
  if (!skills.length) {
    const empty = document.createElement("div");
    empty.className = "detail-empty";
    empty.textContent = emptyText;
    section.appendChild(empty);
    return section;
  }
  for (const skill of skills) section.appendChild(detailSkillRow(skill));
  return section;
}

/** 剧本一轮的**两栏**（M8 spec §10 / 裁定 Q25/31）：遗物与副本全局技能各占一栏，角色详情页
 * 也是它们的落点之一（另两处 = 棋盘右侧 HUD / 整备面）。
 *
 * 遗物那一栏读 `run.relics` / `run.relic_names`；副本全局技能那一栏读 `run.global_skills`
 * （票 28 的 `[{id, name, desc}]`，服务端 `display.global_skill_desc` 算出的说明）：名字与
 * 说明都原样印，前端不查目录、不写第二份文案、不带效果推测。遗物行仍挂 `data-skill`
 * （票 06 的技能浮层宿主）；全局技能不在技能目录里，故只挂 `data-global-slot`。
 *
 * **M8 票 35 加第三栏「标签」**（ADR-037）：读棋盘体 `run.tags`（`[{id, name, text}]`，
 * 服务端只列当前持有、且有规则的标签）。每行 = 名字 + **悬停说明**：`title` 与
 * `data-tag-desc` 挂同一份作者文案 `text`（不铺第二行文字，版式不随说明长短变）。
 *
 * 只在「自己的座位 + **这一场确实是从棋盘进来的剧本战斗**」时出现：身份局、对手的详情、
 * 或者离开棋局之后残留的旧棋盘体（`state.script.board` 还在但牌桌不是那一场）⇒ 一个节点都不建。
 */
function detailRunColumnsSection(player, view) {
  const board = state.script && state.script.board;
  const run = board && board.run;
  const battle = state.script && state.script.battle;
  const ownSeat = view && view.snapshot ? view.snapshot.seat : null;
  if (!run || ownSeat === null || ownSeat === undefined) return null;
  // 与 `scriptBattleFinished` 同一个判据：内存里的那场剧本战斗 = 当前牌桌会话。
  if (!battle || !battle.sessionId || battle.sessionId !== state.sessionId) return null;
  if (!player || Number(player.seat) !== Number(ownSeat)) return null;
  const relics = Array.isArray(run.relics) ? run.relics : [];
  const relicNames = Array.isArray(run.relic_names) ? run.relic_names : [];
  const globalSkills = Array.isArray(run.global_skills) ? run.global_skills : [];
  const globalNames = Array.isArray(run.global_skill_names) ? run.global_skill_names : [];
  const globalRows = globalSkills.length
    ? globalSkills
    : globalNames.map((name) => ({ name, desc: "" }));
  const tagRows = Array.isArray(run.tags) ? run.tags.map((row) => ({
    id: row && row.id ? String(row.id) : "",
    // 显示名空 ⇒ 退回服务端下发的 id（与遗物栏的兜底同一条）。
    name: row && (row.name || row.id) ? String(row.name || row.id) : "",
    text: row && row.text ? String(row.text) : "",
  })).filter((row) => row.name) : [];
  if (!relics.length && !relicNames.length && !globalRows.length && !tagRows.length) return null;

  const section = document.createElement("section");
  section.className = "detail-section run-resources";
  const heading = document.createElement("h3");
  heading.textContent = "本轮资源";
  section.appendChild(heading);
  const columns = document.createElement("div");
  columns.className = "run-resource-columns";
  const column = (title, className, rows, emptyText) => {
    const box = document.createElement("div");
    box.className = `run-resource-column ${className}`;
    const head = document.createElement("div");
    head.className = "run-resource-head";
    head.textContent = title;
    box.appendChild(head);
    if (!rows.length) {
      const empty = document.createElement("div");
      empty.className = "detail-empty";
      empty.textContent = emptyText;
      box.appendChild(empty);
      return box;
    }
    rows.forEach((entry, index) => {
      const row = document.createElement("div");
      row.className = "run-resource-row";
      const value = entry && typeof entry === "object"
        ? entry
        : { name: String(entry || "") };
      const name = document.createElement("div");
      name.className = "run-resource-name";
      name.textContent = String(value.name || "");
      row.appendChild(name);
      if (className === "run-globals") {
        const desc = document.createElement("div");
        desc.className = "run-resource-desc";
        desc.textContent = String(value.desc || "");
        row.appendChild(desc);
        row.setAttribute("data-global-slot", String(index));
      } else if (className === "run-tags") {
        // 标签：名字在正文，**悬停说明**住 `title` 与 `data-tag-desc`（同一份作者文案）；
        // 不铺第二行文字 ⇒ 说明长短不改版式。
        row.setAttribute("data-tag-id", String(value.id || ""));
        row.setAttribute("data-tag-desc", String(value.text || ""));
        row.setAttribute("title", String(value.text || ""));
      } else if (relics[index]) {
        row.setAttribute("data-relic-id", String(relics[index]));
        row.setAttribute("data-skill", String(relics[index]));
      }
      box.appendChild(row);
    });
    return box;
  };
  columns.appendChild(column("遗物", "run-relics", relicNames.length ? relicNames : relics,
    "还没有遗物。"));
  columns.appendChild(column("副本全局技能", "run-globals", globalRows,
    "这一轮没有副本全局技能。"));
  columns.appendChild(column("标签", "run-tags", tagRows, "这一轮没有标签。"));
  section.appendChild(columns);
  return section;
}

/** 详情正文里那一栏文字（`.detail-text`）：**滚动位置的家**。
 *
 * 票 05 起正文是两栏（左文右图），滚动容器从 `.modal-body` 换成了文字栏——立绘不在里面，
 * 所以文字滚到哪儿立绘都不动（裁决 §7③）。旧的 `#t-modal-body.scrollTop` 不再是读者。
 */
function detailTextColumnOf(root) {
  if (!root || !root.children) return null;
  for (const column of Array.from(root.children)) {
    if (!column.classList || !column.classList.contains("detail-columns")) continue;
    for (const child of Array.from(column.children || [])) {
      if (child.classList && child.classList.contains("detail-text")) return child;
    }
  }
  return null;
}

/** 详情窗的**数据指纹**（skill-detail-ux 票 04 / spec §2.5）：`renderTable` 末尾据此决定
 *  要不要重画已开的详情窗。
 *
 *  内容 = 座位 + 玩家名 / 存活 / 体力 / 手牌（+ 详情头那两枚徽标的文案）+ 每技能的动态字段
 *  （`level` / `awakened` / `limited_used` / `state`）/ 描述 / 等级（含服务端分段——术语解释
 *  换了也要重画）+ **本轮资源**（遗物 / 副本全局技能 / 标签）。只读 payload 字段，不解析文本、
 *  不重算规则；`renderHeroDetailBody` 落完 DOM 就记下同一份值。
 */
let HERO_DETAIL_FINGERPRINT = null;

function heroDetailFingerprint(view, seat) {
  const player = playerAt(view, seat);
  if (!player) return "";
  const identity = identityBadgeView(player, (view.snapshot.players || []).length > 2);
  const parts = [
    String(player.seat),
    String(heroNameOf(player, view) || ""),
    String(player.kingdom_label || ""),
    String(identity.label || ""),
    player.alive ? "1" : "0",
    String(Math.max(0, Number(player.hp) || 0)),
    String(Math.max(0, Number(player.hp_max) || 0)),
    String(handReading(player) || ""),
  ];
  for (const skill of detailSkillsFor(player, view) || []) {
    parts.push([
      String((skill && skill.skill_id) || ""),
      String((skill && skill.name) || ""),
      String((skill && skill.skill_type) || ""),
      String((skill && skill.carrier) || ""),
      String((skill && skill.state) || ""),
      String(skill && skill.level !== undefined && skill.level !== null ? skill.level : ""),
      String(
        skill && skill.level_max !== undefined && skill.level_max !== null ? skill.level_max : "",
      ),
      skill && skill.awakened ? "1" : "0",
      skill && skill.limited_used ? "1" : "0",
      skill && skill.star ? "1" : "0",
      String((skill && skill.description) || ""),
      JSON.stringify((skill && skill.levels) || {}),
      JSON.stringify((skill && skill.description_segments) || []),
      JSON.stringify((skill && skill.level_segments) || {}),
    ].join("\u0001"));
  }
  const board = state.script && state.script.board;
  const run = board && board.run;
  if (run) {
    for (const key of ["relics", "relic_names", "global_skills", "global_skill_names", "tags"]) {
      parts.push(`${key}=${JSON.stringify(run[key] === undefined ? null : run[key])}`);
    }
  }
  return parts.join("\u0002");
}

/** `renderTable` 末尾的详情窗刷新（票 04 / spec §2.5）：**关着时 no-op**；指纹没变不碰 DOM
 *  （不重建、不丢滚动、不闪）；变了才走 `syncHeroModal()`（同一座位仍保留 `.detail-text` 的
 *  滚动位置，见 `renderHeroDetailBody`）。
 *
 *  读 `tableViewForRender()`——牌桌事件回放期间是 live view（与 `renderTable` 同一份视图）。
 *  **重画由调用方显式说**：浮层 / 图层不反向调这一口。
 */
function syncHeroDetail() {
  if (state.modal.heroSeat === null || state.modal.heroSeat === undefined) return null;
  const modal = $("t-modal");
  if (!modal || modal.hidden) return null;
  const view = tableViewForRender();
  if (!view || !view.snapshot) return null;
  const next = heroDetailFingerprint(view, state.modal.heroSeat);
  if (next === HERO_DETAIL_FINGERPRINT) return null;
  syncHeroModal();
  return next;
}

/** 详情正文（hero-portraits 票 05 / 裁决 §7③ D3）：**左文右图** + 作者页脚。
 *
 * 结构 = `.hero-detail`（列）→ `.detail-columns`（行：文字栏 / 立绘）+ `.author-foot`（最下方）。
 *
 * - 立绘走 `core.js:fillPortraitBox`（票 03 立的**唯一**实现）：有图 ⇒ 一张 `<img src="/art/…">`；
 *   无图 ⇒ 同一个盒子的空位态（`data-empty="1"`，**在造 img 之前返回** ⇒ 空位不发请求）。
 *   宽由 CSS 的 `aspect-ratio: 530 / 750` 从高度反推，这里一个像素都不算；
 * - 作者页脚按座位的**显示名称**（`player.hero_name`，`display.py:394` 下发的展示名）查
 *   `state.portraits`（票 02 的缓存，与 `/api/portraits` 同源）：`author` 空 ⇒ **一个节点都不建**，
 *   非空 ⇒ 逐字进 `textContent`（零正则、零拼接）；
 * - 技能行读服务端那两把读口（票 03 / 04）：`skillShownText` = 当前级文本（回落默认
 *   完整描述）、`skillShownSegments` = 同一份文本的术语分段——前端不认得那条实现注记
 *   的标记、不做第二次裁切、也不写正则。
 */
function renderHeroDetailBody() {
  const body = $("t-modal-body");
  if (!body) return;
  // U2-06 起详情窗口不再承载询问内容（`#t-options` 留在 `#t-dialog` 里），正文清空不会
  // 摘掉共享节点。滚动位置只在**同一座位**的重新渲染时保留；换座位从顶部开始。
  const first = body.children[0];
  const previousSeat = first && first.getAttribute ? first.getAttribute("data-seat") : null;
  const sameSeat = previousSeat !== null
    && String(state.modal.heroSeat) === previousSeat;
  const previousText = sameSeat ? detailTextColumnOf(first) : null;
  const scrollTop = previousText ? (Number(previousText.scrollTop) || 0) : 0;
  body.innerHTML = "";
  // 与 renderTable 同一份视图：牌桌事件回放期间读 live view（pending 收起、快照已派生），
  // 不读旧的 state.view，否则详情会停在上一问的画面。
  const view = tableViewForRender();
  const seat = state.modal.heroSeat;
  if (!view || !view.snapshot || seat === null) {
    HERO_DETAIL_FINGERPRINT = null;
    return;
  }
  const player = playerAt(view, seat);
  if (!player) {
    HERO_DETAIL_FINGERPRINT = "";
    return;
  }

  const root = document.createElement("div");
  root.className = "hero-detail";
  root.setAttribute("data-seat", String(player.seat));
  const columns = document.createElement("div");
  columns.className = "detail-columns";
  const text = document.createElement("div");
  text.className = "detail-text";
  const head = document.createElement("div");
  head.className = "detail-head";
  if (player.kingdom_label) {
    const kingdom = document.createElement("span");
    kingdom.className = `kingdom ${player.kingdom || ""}`;
    kingdom.textContent = player.kingdom_label;
    kingdom.setAttribute("title", `势力：${player.kingdom_label}`);
    head.appendChild(kingdom);
  }
  const name = document.createElement("span");
  name.className = "hero-name";
  name.textContent = heroNameOf(player, view);
  head.appendChild(name);
  const badge = identityBadgeView(player, (view.snapshot.players || []).length > 2);
  if (badge.label) {
    const identity = document.createElement("span");
    identity.className = badge.className;
    identity.textContent = badge.label;
    identity.setAttribute("title", badge.title);
    head.appendChild(identity);
  }
  const meta = document.createElement("span");
  meta.className = "detail-meta";
  meta.textContent = `座位 ${player.seat} · ${player.alive ? "存活" : "阵亡"}`
    + ` · 手牌：${handReading(player)}`
    + ` · 体力 ${Math.max(0, Number(player.hp) || 0)}/${Math.max(0, Number(player.hp_max) || 0)}`;
  head.appendChild(meta);
  text.appendChild(head);

  const skills = detailSkillsFor(player, view);
  const heroSkills = skills.filter((skill) => skill.carrier !== "EQUIPMENT");
  const equipSkills = skills.filter((skill) => skill.carrier === "EQUIPMENT");
  text.appendChild(detailSection("hero-skills", "武将技能", heroSkills, "（无武将技能）"));
  const divider = document.createElement("div");
  divider.className = "detail-divider";
  divider.setAttribute("role", "separator");
  text.appendChild(divider);
  text.appendChild(detailSection("equip-skills", "装备技能", equipSkills, "当前没有装备技能。"));
  // M8 spec §10 / 票 28：自己的详情页多一块「本轮资源」（遗物 / 副本全局技能两栏）；
  // 与装备技能同一档分割线分开，副本全局技能那一栏每行 = 名字 + 说明。
  const runResources = detailRunColumnsSection(player, view);
  if (runResources) {
    const runDivider = document.createElement("div");
    runDivider.className = "detail-divider";
    runDivider.setAttribute("role", "separator");
    text.appendChild(runDivider);
    text.appendChild(runResources);
  }
  columns.appendChild(text);

  // 右栏：立绘（满高、不滚）。有图 / 空位两态由 `fillPortraitBox` 一手落。
  const portrait = document.createElement("div");
  fillPortraitBox(portrait, heroNameOf(player, view), "detail-portrait");
  columns.appendChild(portrait);
  root.appendChild(columns);

  // 作者页脚：`.hero-detail` 的**最后一个**节点；作者为空 ⇒ 一个节点都不建（版式回到
  // 没有页脚的样子，不是渲染一个空 div）。文本只来自索引，逐字写进 textContent。
  const entry = portraitEntryFor(heroNameOf(player, view));
  const author = entry && typeof entry.author === "string" ? entry.author : "";
  if (author) {
    const foot = document.createElement("div");
    foot.className = "author-foot";
    foot.textContent = author;
    root.appendChild(foot);
  }

  body.appendChild(root);
  // 同一座位保留滚动位置；换座位显式回顶部（清空正文在真 DOM 里会归零，垫片不会）。
  text.scrollTop = scrollTop;
  // 记下这一份显示的指纹：`renderTable` 末尾的 `syncHeroDetail` 据此判「要不要重画」。
  HERO_DETAIL_FINGERPRINT = heroDetailFingerprint(view, seat);
}

/** 打开一个座位的详情：只记本地座位号并交给 `syncHeroModal` 开窗。
 *
 * 牌桌事件回放期间也开：读 `tableViewForRender()`（live view），不是拒绝 `state.playback`。
 * **不动**询问弹窗（`#t-dialog`）的任何状态：详情是叠加的检视窗，关掉它时底下原样恢复。
 */
function openHeroDetail(seat) {
  // 牌桌事件回放期间 `tableViewForRender` 把 pending 收起，但武将块仍是当前可见的
  // 座位；详情应跟这张表走（`state.liveView`），不能因为 playback 就拒绝。
  const view = tableViewForRender();
  if (!view || !view.snapshot) return;
  if (seat === null || seat === undefined) return;
  if (!playerAt(view, seat)) return;
  state.modal.heroSeat = Number(seat);
  syncHeroModal();
}

/** 关闭详情：清掉本地座位号、收起 `#t-modal`。
 *
 * 不提交任何 action、不动 `state.preactivation` / `state.arrange` / 询问弹窗的折叠状态
 * ——排列的「收起」因此保留：关闭详情后仍只给「查看排列」入口。
 */
function closeHeroDetail() {
  state.modal.heroSeat = null;
  syncHeroModal();
}

/** 牌桌的右键接线：外壳屏蔽浏览器菜单；武将块（自己的静态块 + 环上每个对手块）开详情。
 *  两类块共用 :func:`bindHeroDetailContext`，对手块在 `seat-view.js:heroBlockNode` 里接。
 */
function wireHeroDetail() {
  const shell = $("table-shell");
  if (shell) {
    shell.addEventListener("contextmenu", (event) => {
      if (event && event.preventDefault) event.preventDefault();
    });
  }
  const ownSeat = () => (state.view && state.view.snapshot ? state.view.snapshot.seat : null);
  bindHeroDetailContext($("t-self-hero"), ownSeat);
}

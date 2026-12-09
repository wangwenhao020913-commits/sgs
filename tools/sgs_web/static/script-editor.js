/* SGS 前端 · 剧本编辑器（M7 票 25 / spec §4「编辑器新视图」、票 05 UI-5、票 03 §9）。
 *
 * 这一份是**作者面**：实体列表 + 新建 / 编辑 / 另存为副本 / 重命名 / 删除 + 引用选择器；
 * 大节页 = 网格（长宽可设）+ 拖放节点 + 画边 + 解除连线 + 设边条件 + 边列表；问号池加权
 * 编辑；校验面板。**判据不在前端**：整库 / `revision` / 校验 `errors` / 引用点 / 连带删除
 * 的后果全部来自票 24 的 `/api/script-library…` 回包，前端只把它们画出来（D30 的删除执行在
 * 服务端；这里只负责在删之前问一句、在删之后把面板标红）。
 *
 * 三条硬约束：
 * 1. **节点图不在这里画**：`scriptGraphRender(container, {mode: "editor", layer, nodes, edges,
 *    width, onNodeClick})` 是票 21 的唯一一份画法（D26）；本文件只把库里的大节节点**映射**
 *    成棋盘体形状（节点 → 房间对象）再喂进去，作者视角因此自动没有玩家状态色。
 * 2. **确认框不在这里发明**：删除走 `script-lobby.js:scriptConfirm` 的同一个模态壳
 *    （`data-dialog="editor-delete"`），共享引用的按钮是「取消」/「仍然删除」——第二个按钮
 *    必须存在（D30 用户 2026-11-09 裁定）。
 * 3. **删除分两类**（D30）：归属（剧本 → 大节、大节 → 节点 / 边）删除**级联、永不拒绝**；
 *    共享引用（房间 / 模板 / 技能池 / 事件 / 事件池 / 全局技能）删除**照做**，被引用点
 *    列出来但只警告——删完校验面板立刻红（红字带 `loc`）。
 *
 * 位置纪律：编辑器的视图与脚本都排在新视图 / 新脚本的最后（回放视图之后）；注释里不写
 * 那两个 `main` 的 id 字面量（烟测拿它们作字符串切片的锚点）。
 */
"use strict";

/* ---------------------------------------------------------------- 常量 */

/** 左栏的九类实体（`spec §4` 的落点表 + 票 05 UI-5；边不是左栏实体，它住大节页）。 */
const SCRIPT_EDITOR_KINDS = [
  { key: "scripts", label: "剧本" },
  { key: "layers", label: "大节" },
  { key: "nodes", label: "节点" },
  { key: "rooms", label: "房间" },
  { key: "templates", label: "敌人模板" },
  { key: "skill_pools", label: "技能池" },
  { key: "events", label: "事件" },
  { key: "event_pools", label: "事件池" },
  { key: "global_skills", label: "全局技能" },
];

/** **库级扩展表**（M8）：问号池（大节默认池，票 17）与标签规则（`tag_rules`，票 35）。
 *
 * 它们与 `global_skills` 平级（同一套列表 / 新建 / 编辑 / 副本 / 重命名 / 删除 / 校验跳转），
 * 但画在左栏**第二块**挂载点 `#script-editor-pool-kinds` 里（沿用票 17 的挂载点 id）：
 * `ui_smoke.mjs` 的 M7-25c 按类名钉死 v1 的九类实体，票 17 / 35 不动烟测，故新增的表不挤进
 * 那一条判据的入料。两块容器共用 `.script-editor-kinds` 样式，按钮仍是 `.script-editor-kind`。
 */
const SCRIPT_EDITOR_EXTRA_KINDS = [
  { key: "question_pools", label: "问号池" },
  { key: "tag_rules", label: "标签规则" },
];

/** 问号池条目的**源**三选一（spec §2 的 `QuestionEntry.source`；条目形状 `{source, weight}`）。 */
const SCRIPT_EDITOR_QUESTION_SOURCES = [
  { value: "event_pool", label: "事件池" },
  { value: "battle_pool", label: "战斗房" },
  { value: "room", label: "房间" },
];

const SCRIPT_EDITOR_KIND_LABELS = {
  scripts: "剧本",
  layers: "大节",
  nodes: "节点",
  rooms: "房间",
  templates: "敌人模板",
  skill_pools: "技能池",
  events: "事件",
  event_pools: "事件池",
  question_pools: "问号池",
  global_skills: "全局技能",
  tag_rules: "标签规则",
};

/** D30 那句原话（共享引用删除确认框里必须出现；烟测逐字断）。 */
const SCRIPT_EDITOR_DELETE_WARNING = "继续删除会让它们悬空（校验面板标红）";

/** 新建时自动 id 的**前缀**（M8 票 21；用户 2026-12-01："房间、节点、剧本啥的自动设置 id
 *  吧，反正人也记不住"）。每张表一条，风格跟该表既有 id 一致（`room.event` / `ev.village` /
 *  `ep.road` / `qp.yingchuan` / `gs.morale_high` / `tpl.grunt` / `pool.grunts` 都是点号式）；
 *  `scripts` / `layers` / `nodes` 的既有 id 是主题名（`huangjin` / `l1` / `entry`），生成式按
 *  表名走 `script` / `layer` / `node`。序号从 1 起，取**最小的空号**。
 */
const SCRIPT_EDITOR_ID_PREFIXES = {
  scripts: "script",
  layers: "layer",
  nodes: "node",
  rooms: "room",
  templates: "tpl",
  skill_pools: "pool",
  events: "ev",
  event_pools: "ep",
  question_pools: "qp",
  global_skills: "gs",
  tag_rules: "tag",
};

/** 右栏三页签（ui-one-screen 票 07 / spec A10）：`ed.tab` 只许取这三个值之一。 */
const SCRIPT_EDITOR_TABS = ["detail", "layer", "valid"];

/** 字段挂载根 → 页签（ui-one-screen 票 09 / review 修复 B）：`loc` 指向的字段 / 控件挂在
 * 哪个根下，它就住哪块 pane —— 跳转的页签按这个切，**不按 `loc` 字符串前缀猜**。
 *
 * 与 `index.html` 三块 `.ed-pane[data-pane]` 的归属同一条口径（`test_web_static` 逐条核）：
 * 节点的 row/col/room 等输入框住 `#script-editor-form` ⇒「详情」；网格 / 边列表住「大节」；
 * 校验条目住「校验」。图上的节点没有字段，但它在 `#script-editor-graph` 里 ⇒「大节」。
 */
const SCRIPT_EDITOR_PANE_ROOTS = [
  ["script-editor-form", "detail"],
  ["script-editor-graph", "layer"],
  ["script-editor-edges", "layer"],
  ["script-editor-errors", "valid"],
];

/** 归属表（删除级联、永不拒绝）：剧本归库、大节 / 节点归剧本。 */
const SCRIPT_EDITOR_OWNED_KINDS = ["scripts", "layers", "nodes"];

/** 五个房间类型（与 `script-board.js` 的中文标签同词；这里只用于下拉框）。
 *
 * M8 spec §1 / 裁定 Q2：**可挂节点的种类** = 剧情战 / 精英战 / 事件 / 商店 / 问号房；
 * `battle`（意外战斗）**不是**节点可挂种类——它只活在问号池条目里（挂在节点上由加载器
 * 拒绝，`script_library.battle_room_not_a_node`），故下拉框里没有它。`elite` 是 M8 新种类：
 * 战斗编排与剧情战同形，差别只在失败阶梯（士气 −3）与深红图例。
 */
const SCRIPT_EDITOR_ROOM_KINDS = [
  { value: "story", label: "剧情战斗" },
  { value: "elite", label: "精英战" },
  { value: "event", label: "事件" },
  { value: "shop", label: "商店" },
  { value: "unknown", label: "问号房" },
];

/** 标签触发器的房间种类（`TagTrigger.on`）：节点可挂的五种 + `battle`。
 *
 * `battle`（意外战斗）没有节点会以它被进入（它只活在问号池 / 事件内战斗里），写进触发器
 * **不会触发**；列出来只为两件事：磁盘上已经写了的 `on: "battle"` 不被标成「（无效：…）」，
 * 以及作者能一眼看到这个值不生效（标签就写在括号里）。
 */
const SCRIPT_EDITOR_TAG_ROOM_KINDS = [
  ...SCRIPT_EDITOR_ROOM_KINDS,
  { value: "battle", label: "意外战斗（不会触发：没有节点以它进入）" },
];

/** 四种胜负条件（`PveVictory` 的闭集）。 */
const SCRIPT_EDITOR_VICTORIES = [
  { value: "rout", label: "全歼敌人" },
  { value: "survive_rounds", label: "存活到第 N 轮之后" },
  { value: "rout_within_rounds", label: "N 轮之内全歼" },
  { value: "slay_boss", label: "击败 Boss 座位" },
];

/** 副本全局技能的三档属性区间（`Scale` 的字段表）。 */
const SCRIPT_EDITOR_SCALE_FIELDS = ["hp", "draw", "slash"];

/** 副本全局技能的两形态（M8 票 15 / ADR-035）：`scale` 或 `grant`，**恰好一个**。 */
const SCRIPT_EDITOR_GLOBAL_FORMS = [
  { value: "scale", label: "属性区间（scale）" },
  { value: "grant", label: "授予技能（grant）" },
];

/** 授予遗物的两形态（M8 票 33）：指定一件 / 从未拥有的里随机抽。
 *
 *  形态**不是**字段：判别只看草稿的 `relic` 有没有值（`null` = 随机），与
 *  `SCRIPT_EDITOR_GLOBAL_FORMS` 的两形态同一写法——切换时把另一份清掉。
 */
const SCRIPT_EDITOR_RELIC_FORMS = [
  { value: "specific", label: "指定一件" },
  { value: "random", label: "随机（从未拥有的里抽）" },
];

/** 事件房的两种载荷（M8 票 19）：`event`（单个事件）或 `event_pool`（事件池），**恰好一个**。 */
const SCRIPT_EDITOR_EVENT_PAYLOADS = [
  { value: "event", label: "单个事件（event）" },
  { value: "event_pool", label: "事件池（event_pool）" },
];

/** 奖惩（`EventEffect`）的**全部种类**：下拉选项、逐效果字段、切换种类的缺省草稿都只从
 *  这一张表派生——**不许**在别处再抄一份种类清单 / 中文名。
 *
 *  M8 票 34 起是 14 种，script-batch-2 票 02 起 **15 种**（第 14 种 `random_tag` 由票 35
 *  补进编辑面；第 15 种 `set_bagua_slot` 由票 02 补进编辑面）；顺序 = `EventEffect` 联合的顺序。
 *
 *  每条：`value` = `EventEffect` 联合里的判别键；`label` = 下拉里印的中文名；`default` =
 *  切到这个种类那一刻写进草稿的形状（旧种类的字段一概不带，模型 `extra="forbid"`）；
 *  `fields` = 该种类自己的字段（键名与模型逐字段同名），`type` 决定控件：
 *  `number` / `flags`（逗号分隔多值）/ `skills`（技能检索**多选**列表）/ `skill`（技能检索
 *  单选）/ `relic` / `choice` / `node` / `battle`。
 *  `fixed` 是表单不编辑、按模型缺省写死的键（`open_reach.column` 只有 `"next"`）；`hint` 是
 *  无参效果那一行说明。
 */
const SCRIPT_EDITOR_EFFECT_KINDS = [
  {
    value: "coins",
    label: "铜钱",
    default: { kind: "coins", amount: 0 },
    fields: [{ key: "amount", label: "金额（可负）", type: "number" }],
  },
  {
    value: "set_flags",
    label: "设置标签",
    default: { kind: "set_flags", flags: [] },
    fields: [{ key: "flags", label: "标签（逗号分隔，可写新 id）", type: "flags" }],
  },
  {
    value: "grant_skill",
    label: "授予技能",
    default: { kind: "grant_skill", skill: "" },
    fields: [{ key: "skill", label: "技能（按中文名 / 拥有者检索）", type: "skill" }],
  },
  {
    value: "grant_relic",
    label: "授予遗物",
    default: { kind: "grant_relic", relic: "" },
    // `relic` 空串 = 指定但还没挑；`null` = 随机（「指定 / 随机」切换在控件里，见
    // `scriptEditorEffectRelicControl`）。
    fields: [{ key: "relic", label: "遗物（指定一件 / 随机）", type: "relic" }],
  },
  {
    value: "morale",
    label: "士气",
    default: { kind: "morale", delta: 0 },
    fields: [{ key: "delta", label: "增减（可负）", type: "number" }],
  },
  {
    value: "morale_max",
    label: "士气上限",
    default: { kind: "morale_max", delta: 0 },
    fields: [{ key: "delta", label: "增减（可负）", type: "number" }],
  },
  {
    value: "upgrade_troop",
    label: "升级兵",
    default: { kind: "upgrade_troop" },
    fields: [
      {
        // 兵没有独立的当前体力（每场满血 = 上限）：上限的增量同时就是初始体力的增量。
        key: "d_hp_max",
        label: "体力上限增量（初始体力同步 +Δ；空 = 不改）",
        type: "number",
        optional: true,
      },
      { key: "d_armor", label: "护甲增量（空 = 不改）", type: "number", optional: true },
      { key: "d_start_hand", label: "起手牌增量（空 = 不改）", type: "number", optional: true },
      {
        key: "skills",
        label: "追加技能（中文名检索；空 = 不改）",
        type: "skills",
        optional: true,
      },
    ],
  },
  {
    value: "open_reach",
    label: "开放可达",
    default: { kind: "open_reach", scope: "all", column: "next" },
    fields: [{
      key: "scope",
      label: "范围",
      type: "choice",
      choices: [
        { value: "all", label: "下一列全部" },
        { value: "random_one", label: "下一列随机一个" },
      ],
    }],
    fixed: { column: "next" },
  },
  {
    value: "close_node",
    label: "关闭节点",
    default: { kind: "close_node", node: "" },
    fields: [{ key: "node", label: "关闭哪个节点（本大节、列号更大）", type: "node" }],
  },
  {
    value: "open_convert",
    label: "打开转化台",
    default: { kind: "open_convert" },
    fields: [],
    hint: "无参数：打开转化台（结算时三技能槽 → 问号结果）。",
  },
  {
    value: "start_battle",
    label: "进入战斗（选战斗房）",
    default: { kind: "start_battle", battle: "" },
    fields: [{ key: "battle", label: "战斗房（只列 kind == battle）", type: "battle" }],
    hint: "进入战斗并选战斗房：下拉**只列** kind == battle 的房间"
      + "（意外战斗房只活在问号池 / 战斗池里，不挂节点）。",
  },
  {
    value: "troop_count",
    label: "兵数量",
    default: { kind: "troop_count", delta: 1 },
    fields: [{ key: "delta", label: "增减（非零，−3 ~ 3）", type: "number" }],
  },
  {
    value: "pick_skill",
    label: "技能选择（X 选一）",
    default: { kind: "pick_skill", count: 3 },
    fields: [
      {
        key: "count",
        label: "X（候选张数，1 ~ 10；1 = 直接给这一条）",
        type: "number",
      },
      {
        // script-batch-2 票 02：候选来源可以是库里的**具名技能池**（池内重复 = 权重）；
        // 空 = 旧票的学习池（价值表里启用的武将技 − 已拥有）。
        key: "pool",
        label: "候选来源（具名技能池；空 = 学习池）",
        type: "pool",
        optional: true,
      },
      {
        // 稀有度只做 exact；空 = 不限（四个档位的名字与价值表同一份枚举）。
        key: "rarity",
        label: "稀有度（exact；空 = 不限）",
        type: "choice",
        optional: true,
        choices: [
          { value: "", label: "不限" },
          { value: "common", label: "普通" },
          { value: "rare", label: "稀有" },
          { value: "epic", label: "史诗" },
          { value: "legendary", label: "传说" },
        ],
      },
    ],
    hint: "候选在结算时从奖励子流抽定；池子不足 X 就有几张给几张，空池折铜钱。",
  },
  {
    // M8 票 34 的**第 14 种**效果（ADR-037 的用户追加："随机授予 / 失去 X 个标签"）。
    // 票 35 把它补进编辑面：标签规则与事件选项都能写。
    value: "random_tag",
    label: "随机标签（授予 / 失去 X 个）",
    default: { kind: "random_tag", mode: "grant", count: 1 },
    fields: [
      {
        key: "mode",
        label: "方向",
        type: "choice",
        choices: [
          { value: "grant", label: "随机授予（从库里没持有的标签里抽）" },
          { value: "remove", label: "随机失去（从持有且有规则的标签里抽）" },
        ],
      },
      { key: "count", label: "X（1 ~ 10；不够就全给 / 全去）", type: "number" },
    ],
    hint: "抽签走 script.tag:<节点> 子流（同种子同结果）。",
  },
  {
    // script-batch-2 票 02 的**第 15 种**效果（ADR-041）：遗物 / 事件开辟兵法槽。
    value: "set_bagua_slot",
    label: "开辟兵法槽",
    default: { kind: "set_bagua_slot", count: 1 },
    fields: [{
      key: "count",
      label: "槽数（1 ~ 20；从背包右下角往左上占）",
      type: "number",
    }],
    hint: "槽位自动占（出战槽不参与）；兵在游戏开局获得兵法槽里的技能——这是规则，不是遗物效果。",
  },
];

/** `Requirement` 的四个下限（边 / 事件选项 / 事件前置条件 / 副本全局技能 `when` 共用）。 */
const SCRIPT_EDITOR_REQUIREMENT_FIELDS = ["morale_min", "coins_min", "skills_min", "troop_min"];

const SCRIPT_EDITOR_REQUIREMENT_LABELS = {
  morale_min: "士气下限",
  coins_min: "铜钱下限",
  skills_min: "背包技能数下限",
  troop_min: "兵的数量下限",
};

/** 生效侧的中文标签（`GlobalSkillSide`）；勾选列表与侧别下拉共用同一份词。 */
const SCRIPT_EDITOR_SIDE_LABELS = { ally: "友方", enemy: "敌方", all: "双方" };

/** 敌人模板 `initial_skills` 的客户端上限（0~4；库校验的红字由票 03 出，这里只挡"加不进去"）。 */
const SCRIPT_EDITOR_INITIAL_SKILL_LIMIT = 4;

/** 技能选择器一次最多列出多少条结果（再多就提示"再输几个字"，不一次刷 229 条）。 */
const SCRIPT_EDITOR_SKILL_RESULT_LIMIT = 30;

/** 剧本「初始角色」的槽数（库校验：`roster` 恰好 3 名、不重复——开局 3 选 1）。 */
const SCRIPT_EDITOR_ROSTER_SLOTS = 3;

/** 武将选择器一次最多列出多少条结果（与技能选择器同一个上限口径）。 */
const SCRIPT_EDITOR_HERO_RESULT_LIMIT = 30;

/* ---------------------------------------------------------------- 状态 */

/** 编辑器本地态（`state.script.editor` 的唯一初始化点；全是显示态，没有规则判据）。 */
function scriptEditorState() {
  if (!state.script.editor) {
    state.script.editor = {
      loaded: false,
      source: null,
      revision: null,
      library: null,
      errors: [],
      warnings: [],
      // M8 票 15：**警告级**提醒（出边目标唯一；票 25 删掉了"第一列问号房非事件源"那条）。
      // 与 `errors` 分开、不判红、不挡保存；来源 = 服务端回包的 `advisories` 栏
      // （前端不算第二份判据）。
      advisories: [],
      kind: "scripts",
      scriptId: null,
      layerId: null,
      selected: null,
      mode: null,      // null | "edit" | "new" | "rename"
      draft: null,     // 正在编辑 / 新建的那一条（整条实体的深拷贝）
      drag: null,      // 拖拽中的节点 id
      // M8 票 09：右键连线的**第一击**（起点节点 id；`null` = 没有半条边挂着）。
      // 第二击按 col 小的在前成边；再右键已连的一对 = 取消连接（spec §1 / 裁定 Q1）。
      edgePick: null,
      focusLoc: "",    // 点校验条目之后定位到的字段位置
      // M8 票 21：新建时同一张表里已有同名实体 ⇒ 站内确认条（`{count, name}`）。
      // 不是错误态：同名本来就允许（靠 id 区分），这里只多问一句「是否确认继续创建」。
      duplicate: null,
      // M8 票 22：网格**空格子**点一下 ⇒ 待建节点的位置（`{row, col}`，0 基，与 `Node.row/col`
      // 同口径）。非空 = 这次「新建房间」是从网格发起的：保存时房间 POST 成功后同一个动作里
      // 再落一个指向它的节点。离开这次新建（取消 / 换表 / 换实体）就清掉。
      pendingNode: null,
      // ui-one-screen 票 07：右栏页签（详情 / 大节 / 校验）——一次只显示一块 pane。
      tab: "detail",
      hint: "",
      error: "",
      // M8 票 09：旧用户库（schema 1）的**报错不静默**（spec §11）——`recover` 非空时画
      // 红字 + 「从内置剧本克隆一份重来」那颗键（端点 = `POST /api/script-library/import-builtin`）。
      recover: "",
      busy: false,
      // M7 票 01：两处技能选择器各一份检索态（键 = `<kind>:<target>`：模板 initial_skills /
      // 技能池 skills）。`rows` 是服务端目录行的原样引用，前端不另算名字 / 描述。
      skillSearch: {},
      catalogError: "",  // 技能目录读取失败时的提示（fail-soft：选择器禁用，不退回裸 id 输入）
      // M8 票 31：遗物目录（`GET /api/script-values` 的 `relics` 段：6 条遗物的 id + 显示名）
      // 给事件效果的 `grant_relic` 选择器用。失败同样是 fail-soft（选择器禁用 + 一句原因）。
      relics: null,
      relicError: "",
      // M7 打磨批后续：武将目录（`GET /api/hero-catalog`，跨全部武将表、**不看** enabled）与
      // 「初始角色」选择器的一份检索态。同样是 fail-soft：目录取不到 ⇒ 选择器禁用，不退回
      // 手打武将 id（不造第二条写入路径）。
      heroes: null,
      heroSearch: { query: "", rows: [] },
      heroCatalogError: "",
    };
  }
  return state.script.editor;
}

/** 库里的七张共享表 + 剧本表；大节 / 节点 / 边是剧本归属，另走 `scriptEditorTable`。 */
function scriptEditorLibrary() {
  const ed = scriptEditorState();
  return ed.library || null;
}

/** 当前剧本（`state.script.editor.scriptId` 的那一条）。 */
function scriptEditorScript() {
  const library = scriptEditorLibrary();
  if (!library) return null;
  const ed = scriptEditorState();
  return (library.scripts || []).find((script) => script.id === ed.scriptId) || null;
}

/** 当前大节（当前剧本 `layers` 里那一条）。 */
function scriptEditorLayer() {
  const script = scriptEditorScript();
  if (!script) return null;
  const ed = scriptEditorState();
  return (script.layers || []).find((layer) => layer.id === ed.layerId) || null;
}

/** 当前 kind 的列表进料：归属项从剧本 / 大节里取，其余从库表里取。 */
function scriptEditorTable(kind) {
  const library = scriptEditorLibrary();
  if (!library) return [];
  if (kind === "layers") return (scriptEditorScript() || {}).layers || [];
  if (kind === "nodes") return (scriptEditorLayer() || {}).nodes || [];
  if (kind === "edges") return (scriptEditorLayer() || {}).edges || [];
  return library[kind] || [];
}

/** 按 id 找当前 kind 的一条（边没有 id，故不支持）。 */
function scriptEditorEntity(kind, id) {
  if (!id) return null;
  return scriptEditorTable(kind).find((item) => item.id === id) || null;
}

function scriptEditorSelectedEntity() {
  const ed = scriptEditorState();
  return scriptEditorEntity(ed.kind, ed.selected);
}

/** 新建时的自动 id：`<前缀>.<最小的空号>`（M8 票 21）。
 *
 * 「未被占用」只按**同一张表**算：库的身份是「表 + id」（`nodes` 的 id 允许在两个大节里
 * 重名，`l1` / `l2` 都有 `entry`——那是既有写法，本票不动）。空号从 1 起、占掉的号跳过去：
 * 删掉 `room.1` 之后再新建会重新拿到 `room.1`，作者看到的仍是「第一个空位」。
 */
function scriptEditorNextId(kind) {
  const prefix = SCRIPT_EDITOR_ID_PREFIXES[kind];
  if (!prefix) return "";
  const used = new Set(scriptEditorTable(kind).map((item) => String(item.id || "")));
  for (let n = 1; n <= 9999; n += 1) {
    const candidate = `${prefix}.${n}`;
    if (!used.has(candidate)) return candidate;
  }
  return `${prefix}.${used.size + 1}`;
}

/** 同一张表里 `name` 相等的实体数（新建时的同名提醒，票 21）。
 *
 * 节点没有名字（列表行是 `id · 房间名`）⇒ 空名恒 0；同名**不判红**：数据层面本来就允许
 * 同名（`room.event` / `room.event.village` 都叫「村庄…」），身份仍是 id。
 */
function scriptEditorSameNameCount(kind, name) {
  const wanted = String(name || "").trim();
  if (!wanted) return 0;
  return scriptEditorTable(kind).filter(
    (item) => String(item.name || "").trim() === wanted).length;
}

/** 一个节点引用的房间 → 渲染器认得的房间对象（缺引用时退 id，不崩）。 */
function scriptEditorRoomInfo(roomId) {
  const library = scriptEditorLibrary();
  const room = ((library && library.rooms) || []).find((item) => item.id === roomId);
  if (!room) return { id: roomId, name: roomId, kind: "unknown", is_boss: false };
  return { id: room.id, name: room.name, kind: room.kind, is_boss: Boolean(room.is_boss) };
}

/** 一条实体在**库 JSON 指针**里的位置（校验面板的 `loc` 与表单字段对得上）。 */
function scriptEditorIndex(kind, id) {
  const table = scriptEditorTable(kind);
  return table.findIndex((item) => item.id === id);
}

/** 字段在库指针里的绝对路径：房间 / 模板等是 `/<表>/<下标>/<字段>`，节点另带大节前缀。 */
function scriptEditorFieldPath(kind, id, suffix) {
  const ed = scriptEditorState();
  const tail = suffix || "";
  const withTail = (base) => (tail ? `${base}/${tail}` : base);
  if (kind === "scripts") {
    return withTail(`/scripts/${scriptEditorIndex("scripts", id)}`);
  }
  if (kind === "layers") {
    const scriptIndex = (scriptEditorLibrary().scripts || [])
      .findIndex((script) => script.id === ed.scriptId);
    return withTail(`/scripts/${scriptIndex}/layers/${scriptEditorIndex("layers", id)}`);
  }
  if (kind === "nodes") {
    const library = scriptEditorLibrary();
    const scriptIndex = (library.scripts || [])
      .findIndex((script) => script.id === ed.scriptId);
    const layerIndex = ((scriptEditorScript() || {}).layers || [])
      .findIndex((layer) => layer.id === ed.layerId);
    return withTail(`/scripts/${scriptIndex}/layers/${layerIndex}/nodes/${scriptEditorIndex("nodes", id)}`);
  }
  const index = scriptEditorIndex(kind, id);
  return withTail(`/${kind}/${index}`);
}

/* ------------------------------------------------------------ 读 / 收下 */

/** 把 `/api/script-library…` 的一个回包收进本地态（读、写、删共用同一个出口）。
 *
 * 回包形状（票 24）：`{revision, source, library, errors, warnings, entity?}`；409 的
 * 冲突体是同一份库 + `error`。**只用回包里的 `library` / `errors`**——前端不镜像第二份。
 */
function scriptEditorAdopt(body) {
  const ed = scriptEditorState();
  if (body && body.library) ed.library = body.library;
  if (body && typeof body.revision === "string") ed.revision = body.revision;
  if (body && typeof body.source === "string") ed.source = body.source;
  if (body && Array.isArray(body.errors)) ed.errors = body.errors;
  ed.warnings = body && Array.isArray(body.warnings) ? body.warnings : [];
  // M8 票 15：警告级提醒与错误各一栏（服务端一次算好；读库 / 写入 / 校验三条回包都带）。
  ed.advisories = body && Array.isArray(body.advisories) ? body.advisories : [];
  // 换库：半条边（右键第一击）属于上一份库，收下新库时忘掉它。
  ed.edgePick = null;
  if (body && body.entity && body.entity.id) {
    // 写端点的返回体带落盘后的那一条（剧本 version 已 +1）：把它给调用方的"落定"用。
    ed.saved = body.entity;
  }
  scriptEditorClamp();
  return ed;
}

/** 收下新库之后把选择钳回合法范围（换库 / 删掉选中项都不许留下悬空的 UI 指针）。 */
function scriptEditorClamp() {
  const ed = scriptEditorState();
  const library = scriptEditorLibrary();
  if (!library) return;
  const scripts = library.scripts || [];
  let script = scripts.find((item) => item.id === ed.scriptId) || null;
  if (!script) {
    script = scripts[0] || null;
    ed.scriptId = script ? script.id : null;
    ed.layerId = script && (script.layers || [])[0] ? script.layers[0].id : null;
  } else if (!ed.layerId) {
    // 换库 / 删掉当前大节之后：大节页要有个默认落点（否则「大节 / 节点」左栏会是空的）。
    ed.layerId = (script.layers || [])[0] ? script.layers[0].id : null;
  } else if (!(script.layers || []).some((layer) => layer.id === ed.layerId)) {
    ed.layerId = (script.layers || [])[0] ? script.layers[0].id : null;
  }
  const kind = ed.kind;
  let table = scriptEditorTable(kind);
  if (kind === "edges") table = [];
  if (ed.selected && !table.some((item) => item.id === ed.selected)) {
    ed.selected = null;
    if (ed.mode !== "new") {
      ed.mode = null;
      ed.draft = null;
    }
  }
  if (!sListHasKind(kind)) ed.kind = "scripts";
  return ed;
}

function sListHasKind(kind) {
  // v1 的九类 + M8 的库级扩展表（问号池 / 标签规则）：列表 / 新建 / 编辑 / 副本 / 重命名 /
  // 删除 / 跳转走的是**同一套**实现，故判据也合成一处（别在别处再列一份 kind 白名单）。
  return [...SCRIPT_EDITOR_KINDS, ...SCRIPT_EDITOR_EXTRA_KINDS]
    .some((entry) => entry.key === kind);
}

/** 读一次整库（`GET /api/script-library`）：编辑器一次拿全，写完之后不必再 GET。
 *
 * M8 票 09（spec §11「旧用户库报错不静默」）：读库失败时红字 = 服务端那行原话（带 `loc` 与
 * 稳定 `rule_id`，例如 `/script_schema_version … version.unknown`），并由
 * `scriptEditorImportBuiltin` 给一条「从内置剧本克隆一份重来」的出口。
 */
async function scriptEditorLoad() {
  const ed = scriptEditorState();
  // M7 票 01：技能目录与整库**并列**取（目录失败 fail-soft，不挡编辑器打开）。
  // M7 打磨批后续：武将目录（初始角色选择器）与技能目录同一姿态，也并列取。
  // M8 票 31：遗物目录（`grant_relic` 选择器）同样并列、同样 fail-soft。
  const catalogPending = scriptEditorSkillCatalogLoad();
  const heroPending = scriptEditorHeroCatalogLoad();
  const relicPending = scriptEditorRelicCatalogLoad();
  let body = null;
  try {
    body = await api("/api/script-library");
  } catch (error) {
    await catalogPending;
    await heroPending;
    await relicPending;
    ed.error = `读库失败：${error.message}`;
    ed.recover = scriptEditorRecoverReason(error);
    scriptEditorRender();
    return null;
  }
  await catalogPending;
  await heroPending;
  await relicPending;
  ed.error = "";
  ed.recover = "";
  ed.hint = "";
  scriptEditorAdopt(body);
  ed.loaded = true;
  if (!ed.selected && ed.kind === "scripts") ed.selected = ed.scriptId;
  scriptEditorRender();
  return body;
}

/** 读库失败能不能「从内置剧本克隆一份重来」：服务端已经能从读不动的库恢复（票 08 / 13），
 *  前端只负责把出口画出来。返回一句提示（`""` = 不画那颗键）。
 *
 * 旧 schema 的库 / 坏字节都是 `DataLoadError`（400，带 `loc` + `rule_id`）：这两种都值得给
 * 出口；其它失败（权限 / 网络）也一并给——`import-builtin` 只做并集，不删用户已有的实体。
 */
function scriptEditorRecoverReason(error) {
  const body = error && error.body;
  const message = String((body && body.error) || (error && error.message) || "");
  if (!message) return "";
  if (message.includes("version.unknown") || message.includes("/script_schema_version")) {
    return "用户库是旧版（schema 版本认不出）：不会静默迁移——从内置剧本克隆一份重来，"
      + "或先备份 runs/script-library.json。";
  }
  return "用户库读不动（结构 / 字节坏了）：可以从内置剧本克隆一份重来。";
}

/** 「从内置剧本克隆一份重来」（`POST /api/script-library/import-builtin`，票 08 / 13）。
 *
 * 这条出口**不带 `expected_revision`**：旧库连模型都建不出来、没有可对齐的 revision
 * （服务端 `recover_from_unreadable` 就是为它开的）。共享表按 id 并集，用户已有的实体不丢。
 */
async function scriptEditorImportBuiltin() {
  const ed = scriptEditorState();
  if (ed.busy) return null;
  ed.busy = true;
  let body = null;
  let failure = null;
  try {
    body = await api("/api/script-library/import-builtin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  } catch (error) {
    failure = error;
  } finally {
    ed.busy = false;
  }
  if (!body) {
    ed.error = `克隆内置库失败：${(failure && failure.message) || "未知原因"}`;
    ed.recover = scriptEditorRecoverReason(failure);
    scriptEditorRender();
    return null;
  }
  ed.error = "";
  ed.recover = "";
  ed.hint = "已从内置剧本克隆一份：整库按新 schema 落成用户库（共享表按 id 并集，原有实体不丢）。";
  ed.loaded = true;
  scriptEditorAdopt(body);
  scriptEditorRender();
  return body;
}

/** 重新读库（顶栏「重读库」）：坏库照开（D30 的编辑器宽松档）。 */
async function scriptEditorReload() {
  return scriptEditorLoad();
}

/* ------------------------------------------------------ 技能目录 / 选择器 */

/** 取一次 `GET /api/skill-catalog`，铺成 `{id → 目录行}` 填进 `state.script.catalog`。
 *
 * fail-soft：失败时 `state.script.catalog = null` + 一句提示，选择器禁用（**不退回裸 id
 * 输入**——不造第二条写入路径）。不缓存跨会话：编辑器每次打开 / 重读库都重取一次。
 */
async function scriptEditorSkillCatalogLoad() {
  const ed = scriptEditorState();
  try {
    const body = await api("/api/skill-catalog");
    if (!body || !Array.isArray(body.skills)) throw new Error("技能目录回包缺 skills");
    const catalog = {};
    for (const row of body.skills) {
      if (row && row.id) catalog[row.id] = row;
    }
    state.script.catalog = catalog;
    ed.catalogError = "";
    return catalog;
  } catch (error) {
    state.script.catalog = null;
    ed.catalogError = `技能目录读取失败：${error && error.message ? error.message : "未知错误"}`;
    return null;
  }
}

/** 目录读口：`state.script.catalog`（`{id → 目录行}`）或 `null`（未取到 / 取失败）。 */
function scriptEditorSkillCatalog() {
  return state.script.catalog || null;
}

/** 取一次 `GET /api/script-values` 的 `relics` 段（6 条遗物的 id + 显示名）。
 *
 * 遗物**不进** `/api/skill-catalog` 的 229 行（载体不是 HERO / NPC），故 `grant_relic`
 * 的按显示名选择器从价值表载荷取：名字是 `script_runs._skill_label` 的同一份显示名，
 * 前端不另造短名。fail-soft：失败时 `ed.relics = null` + 一句提示，选择器禁用。
 */
async function scriptEditorRelicCatalogLoad() {
  const ed = scriptEditorState();
  try {
    const body = await api("/api/script-values");
    if (!body || !Array.isArray(body.relics)) throw new Error("价值表回包缺 relics");
    ed.relics = body.relics
      .filter((row) => row && row.id)
      .map((row) => ({ id: String(row.id), name: String(row.name || row.id) }));
    ed.relicError = "";
    return ed.relics;
  } catch (error) {
    ed.relics = null;
    ed.relicError = `遗物目录读取失败：${error && error.message ? error.message : "未知错误"}`;
    return null;
  }
}

/** 遗物目录读口：`[{id, name}]` 或 `null`（未取到 / 取失败）。 */
function scriptEditorRelicCatalog() {
  return scriptEditorState().relics || null;
}

/** 一个遗物 id 的显示名（目录里没有 ⇒ 原样印 id，不编名字）。 */
function scriptEditorRelicLabel(relicId) {
  const catalog = scriptEditorRelicCatalog();
  const row = (catalog || []).find((item) => item.id === String(relicId));
  return row ? row.name : String(relicId);
}

/** 取一次 `GET /api/hero-catalog`（武将目录：**跨全部武将表、不看 enabled**）。
 *
 * 与技能目录并列、同样 fail-soft：失败时 `ed.heroes = null` + 一句提示，初始角色选择器
 * 禁用（**不退回手打武将 id**——剧本 `roster` 的写入路径只有选择器这一条）。不缓存跨会话：
 * 编辑器每次打开 / 重读库都重取一次。
 */
async function scriptEditorHeroCatalogLoad() {
  const ed = scriptEditorState();
  try {
    const body = await api("/api/hero-catalog");
    if (!body || !Array.isArray(body.heroes)) throw new Error("武将目录回包缺 heroes");
    const catalog = {};
    for (const row of body.heroes) {
      if (row && row.id) catalog[row.id] = row;
    }
    ed.heroes = catalog;
    ed.heroCatalogError = "";
    return catalog;
  } catch (error) {
    ed.heroes = null;
    ed.heroCatalogError = `武将目录读取失败：${error && error.message ? error.message : "未知错误"}`;
    return null;
  }
}

/** 目录读口：`ed.heroes`（`{id → 目录行}`）或 `null`（未取到 / 取失败）。 */
function scriptEditorHeroCatalog() {
  return scriptEditorState().heroes || null;
}

/** 一名武将在目录里的行（没有 ⇒ `null`：旧库 / 目录失败时退回 id，不编名字）。 */
function scriptEditorHeroRow(heroId) {
  const catalog = scriptEditorHeroCatalog();
  return (catalog && catalog[heroId]) || null;
}

/** 已加一行的显示文案：`关羽 · 蜀`；界版补一句「真名 关羽」，未启用补一句「未启用」。
 *
 *  名字 / 真名 / 势力 / 启用都是服务端目录行的原样值；目录里没有这条 ⇒ 原样印 id
 *  （旧库仍能打开，校验面板会红「武将表里不存在」）。
 */
function scriptEditorHeroLabel(heroId) {
  const row = scriptEditorHeroRow(heroId);
  if (!row) return String(heroId);
  const bits = [String(row.name || heroId)];
  if (row.kingdom && KINGDOM_LABELS[row.kingdom]) bits.push(kingdomLabel(row.kingdom));
  if (row.true_name && row.true_name !== row.name) bits.push(`真名 ${row.true_name}`);
  if (row.enabled === false) bits.push("未启用");
  return bits.join(" · ");
}

/** 一条技能在目录里的行（没有 ⇒ `null`，调用方退回 id / 不弹浮层）。 */
function scriptEditorSkillRow(skillId) {
  const catalog = scriptEditorSkillCatalog();
  return (catalog && catalog[skillId]) || null;
}

/** 已加行的显示文案：「中文名 · 拥有者」；目录里没有这条（旧库 / 目录失败）⇒ 原样印 id。 */
function scriptEditorSkillLabel(skillId) {
  const row = scriptEditorSkillRow(skillId);
  return row ? `${row.name} · ${row.owner}` : String(skillId);
}

/** 技能目录（`GET /api/skill-catalog`）→ 下拉框选项：`grant` 形态的「授予技能」用。
 *
 * 文案只读目录行（名字 / 拥有者原样来自服务端，前端不另造短名）；目录没取到（fail-soft）
 * 时至少把**当前值**留成一项——保存不许因为"目录没加载"把已选的技能清掉。
 */
function scriptEditorSkillOptions(value) {
  const catalog = scriptEditorSkillCatalog();
  const options = (catalog ? Object.values(catalog) : [])
    .filter((row) => row && row.id && row.kind !== "relic")
    .map((row) => ({
      value: String(row.id),
      label: `${row.name || row.id} · ${row.owner || "?"}（${row.id}）`,
    }))
    .sort((left, right) => left.label.localeCompare(right.label, "zh"));
  const current = String(value || "");
  if (current && !options.some((option) => option.value === current)) {
    options.unshift({ value: current, label: current });
  }
  return options;
}

/** 两处选择器各一份检索态：键 = `<kind>:<target>`（模板 initial_skills / 技能池 skills）。 */
function scriptEditorSkillSearch(target) {
  const ed = scriptEditorState();
  if (!ed.skillSearch) ed.skillSearch = {};
  if (!ed.skillSearch[target]) ed.skillSearch[target] = { query: "", rows: [] };
  return ed.skillSearch[target];
}

/** 检索匹配：中文名子串 / 拥有者子串 / id 子串，大小写不敏感（空串 = 不列）。
 *
 *  判据本身住 `core.js:skillRowMatchesQuery`（与价值表的筛选**同一份**）；这里只补选择器
 *  的两条策略：空串 / 目录未取到 ⇒ 零结果；目录里 `kind:"relic"` 的行**跳过**（价值表进页
 *  会把 6 条遗物按同一形状填进 `state.script.catalog`，选择器只列技能）。
 */
function scriptEditorSkillMatches(query) {
  const needle = String(query || "").trim().toLowerCase();
  const catalog = scriptEditorSkillCatalog();
  if (!needle || !catalog) return [];
  const rows = [];
  for (const row of Object.values(catalog)) {
    if (row.kind === "relic") continue;
    if (skillRowMatchesQuery(row, needle)) rows.push(row);
  }
  return rows;
}

/** 把草稿里的技能数组**就地**规范成字符串并返回（模板 = initial_skills；池 = skills，允许重复）。 */
function scriptEditorDraftSkillIds(kind, draft) {
  const holder = draft || {};
  const key = kind === "templates" ? "initial_skills" : "skills";
  holder[key] = (holder[key] || []).map(String);
  return holder[key];
}

/** 左键一条结果 = 加入：模板 0~4 / 去重；池允许重复（同一 id 每条各占一行）。 */
function scriptEditorSkillAdd(kind, target, skillId) {
  const id = String(skillId || "");
  const ed = scriptEditorState();
  if (!ed.draft || !id) return false;
  ed.draft = scriptEditorCollect(kind, ed.draft);
  const skills = scriptEditorDraftSkillIds(kind, ed.draft);
  if (kind === "templates") {
    if (skills.length >= SCRIPT_EDITOR_INITIAL_SKILL_LIMIT) return false;
    if (skills.includes(id)) return false;
  }
  skills.push(id);
  scriptEditorSkillListRender(kind, target);
  scriptEditorSkillResultsRender(kind, target);
  // 加完一条：检索串原样留着、焦点回检索框（只重铺列表与结果，不重铺整页 ⇒ 不打断输入法）。
  const input = $("script-editor-skill-search");
  if (input) input.focus();
  return true;
}

/** 删一条 = 只删这一条（池里同 id 的重复条目也只少一个）；列表 / 结果就地重铺。 */
function scriptEditorSkillRemove(kind, target, index) {
  const ed = scriptEditorState();
  if (!ed.draft) return false;
  ed.draft = scriptEditorCollect(kind, ed.draft);
  const skills = scriptEditorDraftSkillIds(kind, ed.draft);
  if (!Number.isInteger(index) || index < 0 || index >= skills.length) return false;
  skills.splice(index, 1);
  scriptEditorSkillListRender(kind, target);
  scriptEditorSkillResultsRender(kind, target);
  return true;
}

/** 已加技能列表：模板行 = 「中文名 · 拥有者」；池行额外在行尾写 `×N`（N = 同一 id 的条目数）。
 *
 *  每一行带 `data-field-path`（`scriptEditorFieldPath(kind, draft.id, "<key>/<index>")`）：
 *  校验面板的 `/templates/N/initial_skills/i`（条数 / 重复 / 未知 id）与
 *  `/skill_pools/N/skills/i` 落到**这一行**，而不是整块表单。
 */
function scriptEditorSkillListRender(kind, target, container) {
  const box = container || $("script-editor-skill-list");
  if (!box) return null;
  const ed = scriptEditorState();
  const draft = ed.draft || {};
  const key = kind === "templates" ? "initial_skills" : "skills";
  const skills = (draft[key] || []).map(String);
  const counts = {};
  for (const skillId of skills) counts[skillId] = (counts[skillId] || 0) + 1;
  box.innerHTML = "";
  for (const [index, skillId] of skills.entries()) {
    const row = scriptEditorEl("div", "script-editor-skill-row");
    row.setAttribute("data-skill", skillId);
    row.setAttribute("data-field-path", scriptEditorFieldPath(kind, draft.id, `${key}/${index}`));
    row.appendChild(scriptEditorEl("span", "script-editor-skill-label",
      scriptEditorSkillLabel(skillId)));
    if (kind === "skill_pools" && counts[skillId] > 1) {
      row.appendChild(scriptEditorEl("span", "script-editor-skill-count", `×${counts[skillId]}`));
    }
    const remove = scriptEditorButton("", "删", "ghost");
    remove.className = "ghost script-editor-skill-remove";
    remove.addEventListener("click", () => scriptEditorSkillRemove(kind, target, index));
    row.appendChild(remove);
    box.appendChild(row);
  }
  return null;
}

/** 检索结果列表：空串不列；最多 `SCRIPT_EDITOR_SKILL_RESULT_LIMIT` 条 +「还有 N 条」。 */
function scriptEditorSkillResultsRender(kind, target, container) {
  const box = container || $("script-editor-skill-results");
  if (!box) return null;
  const ed = scriptEditorState();
  const search = scriptEditorSkillSearch(target);
  const catalog = scriptEditorSkillCatalog();
  box.innerHTML = "";
  if (!catalog) {
    box.appendChild(scriptEditorEl("p",
      "script-editor-skill-hint script-editor-skill-unavailable",
      `${ed.catalogError || "技能目录未加载"}（选择器已禁用，刷新后重试）。`));
    return null;
  }
  const query = String(search.query || "").trim();
  if (!query) {
    box.appendChild(scriptEditorEl("p", "script-editor-skill-hint",
      "输入技能名 / 拥有者 / id 检索（空串不列）。"));
    return null;
  }
  if (!search.rows.length) search.rows = scriptEditorSkillMatches(query);
  if (!search.rows.length) {
    box.appendChild(scriptEditorEl("p", "script-editor-skill-hint",
      `没有匹配「${query}」的技能。`));
    return null;
  }
  const draft = ed.draft || {};
  const key = kind === "templates" ? "initial_skills" : "skills";
  const added = (draft[key] || []).map(String);
  const full = kind === "templates" && added.length >= SCRIPT_EDITOR_INITIAL_SKILL_LIMIT;
  if (full) {
    box.appendChild(scriptEditorEl("p",
      "script-editor-skill-hint script-editor-skill-full",
      `initial_skills 最多 ${SCRIPT_EDITOR_INITIAL_SKILL_LIMIT} 条（已满：删一条再加）。`));
  }
  const shown = search.rows.slice(0, SCRIPT_EDITOR_SKILL_RESULT_LIMIT);
  for (const row of shown) {
    const button = scriptEditorEl("button", "script-editor-skill-result");
    button.type = "button";
    button.setAttribute("data-skill", String(row.id));
    // 同名 55 个中文名：结果行必须带拥有者（灰字 id 只用于进一步区分，不能只显示名字）。
    button.appendChild(scriptEditorEl("span", "script-editor-skill-name",
      String(row.name || row.id)));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-owner",
      ` · ${row.owner || ""}`));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-id", ` ${row.id}`));
    if (full || (kind === "templates" && added.includes(String(row.id)))) {
      button.disabled = true;
      button.classList.add("dis");
    }
    button.addEventListener("click", () => scriptEditorSkillAdd(kind, target, String(row.id)));
    box.appendChild(button);
  }
  if (search.rows.length > shown.length) {
    box.appendChild(scriptEditorEl("p", "script-editor-skill-hint",
      `还有 ${search.rows.length - shown.length} 条，再输几个字。`));
  }
  return null;
}

/** 两处共用的检索框 + 结果列表（`data-skill-target` 标明是哪一处表单的选择器）。 */
function scriptEditorSkillPicker(kind, target, label) {
  const wrap = scriptEditorEl("div", "script-editor-field script-editor-skill-picker");
  wrap.setAttribute("data-skill-target", target);
  wrap.appendChild(scriptEditorEl("span", "dim", label));
  const body = scriptEditorEl("div", "script-editor-skill-picker-body");
  const search = scriptEditorSkillSearch(target);
  const input = scriptEditorInput("script-editor-skill-search", search.query || "", {});
  input.type = "search";
  input.className = "script-editor-skill-search";
  input.setAttribute("data-skill-target", target);
  input.setAttribute("placeholder", "技能名 / 拥有者 / id（至少一个字）");
  input.disabled = !scriptEditorSkillCatalog();
  input.addEventListener("input", () => {
    const live = scriptEditorSkillSearch(target);
    live.query = String(input.value || "");
    live.rows = scriptEditorSkillMatches(live.query);
    scriptEditorSkillResultsRender(kind, target);
  });
  body.appendChild(input);
  const results = scriptEditorEl("div", "script-editor-skill-results");
  results.id = "script-editor-skill-results";
  results.setAttribute("data-skill-target", target);
  body.appendChild(results);
  wrap.appendChild(body);
  scriptEditorSkillResultsRender(kind, target, results);
  return wrap;
}

/** 已加技能列表的容器（id / `data-skill-target` 让回调能就地重铺，不借用整页重绘）。 */
function scriptEditorSkillList(kind, target) {
  const box = scriptEditorEl("div", "script-editor-skills");
  box.id = "script-editor-skill-list";
  box.setAttribute("data-skill-target", target);
  scriptEditorSkillListRender(kind, target, box);
  return box;
}

/* --------------------------------------------- 初始角色选择器（武将目录） */

/** 草稿里的 `roster` **就地**规范成字符串数组并返回（空串丢掉；顺序 = 选择顺序）。 */
function scriptEditorRosterIds(draft) {
  const holder = draft || {};
  holder.roster = (holder.roster || []).map(String).filter(Boolean);
  return holder.roster;
}

/** 检索匹配：中文名 / 真名 / id 子串，大小写不敏感（空串 / 目录未取到 ⇒ 零结果）。
 *
 *  判据住 `core.js:heroRowMatchesQuery`（唯一一份）；这里只补选择器策略：空串不列。
 */
function scriptEditorHeroMatches(query) {
  const needle = String(query || "").trim().toLowerCase();
  const catalog = scriptEditorHeroCatalog();
  if (!needle || !catalog) return [];
  const rows = [];
  for (const row of Object.values(catalog)) {
    if (heroRowMatchesQuery(row, needle)) rows.push(row);
  }
  return rows;
}

/** 左键一条结果 = 加入**第一个空槽**（恰好 3 名、不重复；满了 / 已在 roster 里 ⇒ 不加）。 */
function scriptEditorRosterAdd(heroId) {
  const id = String(heroId || "");
  const ed = scriptEditorState();
  if (!ed.draft || !id) return false;
  ed.draft = scriptEditorCollect("scripts", ed.draft);
  const roster = scriptEditorRosterIds(ed.draft);
  if (roster.length >= SCRIPT_EDITOR_ROSTER_SLOTS || roster.includes(id)) return false;
  roster.push(id);
  scriptEditorRosterListRender();
  scriptEditorHeroResultsRender();
  // 加完一名：检索串原样留着、焦点回检索框（只重铺槽位与结果，不重铺整页 ⇒ 不打断输入法）。
  const input = $("script-editor-hero-search");
  if (input) input.focus();
  return true;
}

/** 删一名 = 只删这一位（后面的槽位顺次前移；列表 / 结果就地重铺）。 */
function scriptEditorRosterRemove(index) {
  const ed = scriptEditorState();
  if (!ed.draft) return false;
  ed.draft = scriptEditorCollect("scripts", ed.draft);
  const roster = scriptEditorRosterIds(ed.draft);
  if (!Number.isInteger(index) || index < 0 || index >= roster.length) return false;
  roster.splice(index, 1);
  scriptEditorRosterListRender();
  scriptEditorHeroResultsRender();
  return true;
}

/** 已选槽位列表：每一行带 `data-hero-id` 与 `data-field-path`（`…/roster/<下标>`）。
 *
 *  校验面板的 `/scripts/N/roster/<i>`（条数 / 重复 / 未知 id）落到**这一行**，而不是整块表单
 *  ——与 `initial_skills` 的行锚点同姿态。空槽提示说的是"还差几名"，不是校验红字（红字归
 *  服务端 `errors`）。
 */
function scriptEditorRosterListRender(container) {
  const box = container || $("script-editor-roster-list");
  if (!box) return null;
  const ed = scriptEditorState();
  const draft = ed.draft || {};
  const roster = (draft.roster || []).map(String);
  box.innerHTML = "";
  for (const [index, heroId] of roster.entries()) {
    const row = scriptEditorEl("div", "script-editor-hero-row");
    row.setAttribute("data-hero-id", String(heroId));
    row.setAttribute("data-field-path",
      scriptEditorFieldPath("scripts", draft.id, `roster/${index}`));
    row.appendChild(scriptEditorEl("span", "script-editor-hero-name",
      scriptEditorHeroLabel(heroId)));
    row.appendChild(scriptEditorEl("span", "script-editor-hero-id", ` ${heroId}`));
    const remove = scriptEditorButton("", "删", "ghost");
    remove.className = "ghost script-editor-hero-remove";
    remove.addEventListener("click", () => scriptEditorRosterRemove(index));
    row.appendChild(remove);
    box.appendChild(row);
  }
  const missing = SCRIPT_EDITOR_ROSTER_SLOTS - roster.length;
  if (missing > 0) {
    box.appendChild(scriptEditorEl("p", "script-editor-hero-hint",
      `还差 ${missing} 名：开局 3 选 1，必须恰好 ${SCRIPT_EDITOR_ROSTER_SLOTS} 名、不重复。`));
  }
  return null;
}

/** 检索结果列表：空串不列；最多 `SCRIPT_EDITOR_HERO_RESULT_LIMIT` 条 +「还有 N 条」。 */
function scriptEditorHeroResultsRender(container) {
  const box = container || $("script-editor-hero-results");
  if (!box) return null;
  const ed = scriptEditorState();
  const search = ed.heroSearch || { query: "", rows: [] };
  const catalog = scriptEditorHeroCatalog();
  box.innerHTML = "";
  if (!catalog) {
    box.appendChild(scriptEditorEl("p",
      "script-editor-hero-hint script-editor-hero-unavailable",
      `${ed.heroCatalogError || "武将目录未加载"}（选择器已禁用，刷新后重试）。`));
    return null;
  }
  const query = String(search.query || "").trim();
  if (!query) {
    box.appendChild(scriptEditorEl("p", "script-editor-hero-hint",
      "输入武将名 / 真名 / id 检索（空串不列）。"));
    return null;
  }
  if (!search.rows.length) search.rows = scriptEditorHeroMatches(query);
  if (!search.rows.length) {
    box.appendChild(scriptEditorEl("p", "script-editor-hero-hint",
      `没有匹配「${query}」的武将。`));
    return null;
  }
  const roster = ((ed.draft || {}).roster || []).map(String);
  const full = roster.length >= SCRIPT_EDITOR_ROSTER_SLOTS;
  if (full) {
    box.appendChild(scriptEditorEl("p", "script-editor-hero-hint script-editor-hero-full",
      `初始角色已满 ${SCRIPT_EDITOR_ROSTER_SLOTS} 名（删一名再加）。`));
  }
  const shown = search.rows.slice(0, SCRIPT_EDITOR_HERO_RESULT_LIMIT);
  for (const row of shown) {
    const button = scriptEditorEl("button", "script-editor-hero-result");
    button.type = "button";
    button.setAttribute("data-hero-id", String(row.id));
    // 同名（标准 / 界两版同中文名）靠真名 + id 区分，不能只显示名字。
    button.appendChild(scriptEditorEl("span", "script-editor-hero-name",
      String(row.name || row.id)));
    const bits = [];
    if (row.kingdom && KINGDOM_LABELS[row.kingdom]) bits.push(kingdomLabel(row.kingdom));
    if (row.true_name && row.true_name !== row.name) bits.push(`真名 ${row.true_name}`);
    if (row.enabled === false) bits.push("未启用");
    button.appendChild(scriptEditorEl("span", "script-editor-hero-owner", ` · ${bits.join(" · ")}`));
    button.appendChild(scriptEditorEl("span", "script-editor-hero-id", ` ${row.id}`));
    if (full || roster.includes(String(row.id))) {
      button.disabled = true;
      button.classList.add("dis");
    }
    button.addEventListener("click", () => scriptEditorRosterAdd(String(row.id)));
    box.appendChild(button);
  }
  if (search.rows.length > shown.length) {
    box.appendChild(scriptEditorEl("p", "script-editor-hero-hint",
      `还有 ${search.rows.length - shown.length} 条，再输几个字。`));
  }
  return null;
}

/** 检索框 + 结果列表（与技能选择器同一个形状：左键一条直接加入）。 */
function scriptEditorHeroPicker() {
  const wrap = scriptEditorEl("div", "script-editor-field script-editor-hero-picker");
  wrap.appendChild(scriptEditorEl("span", "dim", "加一名初始角色（检索中文名 / 真名 / id）"));
  const body = scriptEditorEl("div", "script-editor-hero-picker-body");
  const search = scriptEditorState().heroSearch || { query: "", rows: [] };
  const input = scriptEditorInput("script-editor-hero-search", search.query || "", {});
  input.type = "search";
  input.className = "script-editor-hero-search";
  input.setAttribute("placeholder", "武将名 / 真名 / id（至少一个字）");
  input.disabled = !scriptEditorHeroCatalog();
  input.addEventListener("input", () => {
    const ed = scriptEditorState();
    ed.heroSearch = ed.heroSearch || { query: "", rows: [] };
    ed.heroSearch.query = String(input.value || "");
    ed.heroSearch.rows = scriptEditorHeroMatches(ed.heroSearch.query);
    scriptEditorHeroResultsRender();
  });
  body.appendChild(input);
  const results = scriptEditorEl("div", "script-editor-hero-results");
  results.id = "script-editor-hero-results";
  body.appendChild(results);
  wrap.appendChild(body);
  scriptEditorHeroResultsRender(results);
  return wrap;
}

/** 剧本表单的「初始角色」一节：3 个已选槽位 + 检索选择器（跨全部武将表、不看 enabled）。 */
function scriptEditorRosterSection() {
  const box = scriptEditorEl("div", "script-editor-field script-editor-roster");
  box.appendChild(scriptEditorEl("span", "dim",
    `初始角色（恰好 ${SCRIPT_EDITOR_ROSTER_SLOTS} 名、不重复；跨全部武将表，未启用的武将也能点名）`));
  const list = scriptEditorEl("div", "script-editor-hero-list");
  list.id = "script-editor-roster-list";
  box.appendChild(list);
  scriptEditorRosterListRender(list);
  box.appendChild(scriptEditorHeroPicker());
  return box;
}

/* -- 剧本级副本全局技能：勾选（M8 spec §9；来源 = 剧本库的 global_skills 表） --------- */

/** 一条全局技能在勾选面上的文案（名字 / id 来自库实体本身，前端不编）。 */
function scriptEditorGlobalSkillLabel(entity) {
  const side = SCRIPT_EDITOR_SIDE_LABELS[entity.side] || String(entity.side || "");
  const form = entity.grant ? "grant" : entity.scale ? "scale" : "未定形态";
  return `${entity.name || entity.id}（${entity.id}）· ${side} · ${form}`;
}

/** `Script.global_skills` 的勾选面：**库表里每一行一个复选框**（空表 = 一句指路，不画假行）。 */
function scriptEditorGlobalSkillsSection() {
  const ed = scriptEditorState();
  const draft = ed.draft || {};
  const box = scriptEditorEl("div", "script-editor-field script-editor-global-picks");
  box.appendChild(scriptEditorEl("span", "dim",
    "剧本级全局技能（叠加生效；从剧本库的 global_skills 表里勾选）"));
  const selected = new Set((draft.global_skills || []).map((reference) => String(reference.skill)));
  const table = scriptEditorTable("global_skills");
  if (!table.length) {
    box.appendChild(scriptEditorEl("p", "dim",
      "剧本库的 global_skills 表是空的：先到左栏「全局技能」新建一条，再回来勾。"));
    return box;
  }
  const list = scriptEditorEl("div", "script-editor-global-pick-list");
  for (const entity of table) {
    const row = scriptEditorEl("div", "script-editor-global-pick");
    const input = scriptEditorInput(`script-editor-global-check-${entity.id}`, "", {});
    input.type = "checkbox";
    input.checked = selected.has(String(entity.id));
    input.className = "script-editor-global-check";
    // 勾选面的值就是库里的 id（稳定身份；改名不动它）；`data-field-path` 让校验面板
    // 的 `/scripts/N/global_skills/…` 落到这一节而不是整块表单。
    input.setAttribute("data-ref", String(entity.id));
    input.setAttribute("data-field-path",
      scriptEditorFieldPath("scripts", draft.id, "global_skills"));
    row.appendChild(input);
    row.appendChild(scriptEditorEl("span", "dim", scriptEditorGlobalSkillLabel(entity)));
    list.appendChild(row);
  }
  box.appendChild(list);
  return box;
}

/** 勾选面 → `Script.global_skills`：勾上的按**表序**回去；已存在的引用保留它自己的
 *  `scale` 覆盖；已不在表里的（悬空引用）原样留着——悄悄丢掉只会把校验面板的红藏起来。
 */
function scriptEditorScriptGlobalRefs(draft) {
  const existing = (draft.global_skills || []).map((reference) => ({ ...reference }));
  const bySkill = new Map(existing.map((reference) => [String(reference.skill), reference]));
  const boxes = scriptEditorByClass($("script-editor-form"), "script-editor-global-check");
  const shown = new Set(boxes.map((box) => String(box.getAttribute("data-ref") || "")));
  const kept = existing.filter((reference) => !shown.has(String(reference.skill)));
  const checked = boxes
    .filter((box) => box.checked)
    .map((box) => String(box.getAttribute("data-ref") || ""))
    .filter(Boolean)
    .map((skill) => bySkill.get(skill) || { skill, scale: null });
  return [...kept, ...checked];
}

/* -------------------------------------------------------------- 渲染 */

/** 产品侧的小工具（不借测试垫片的任何东西）。 */
function scriptEditorEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function scriptEditorWalk(node, out) {
  const found = out || [];
  for (const child of (node && node.children) || []) {
    found.push(child);
    scriptEditorWalk(child, found);
  }
  return found;
}

function scriptEditorByClass(root, name) {
  return scriptEditorWalk(root, []).filter((node) => node.classList.contains(name));
}

/** 把一棵子树里的控件整段置灰（**置灰不是隐藏**：值照样读得回来，收集口不收掉作者的字）。

 * 用在"这一格现在没有意义、但删了会丢数据"的地方（票 01 §C：非战斗房的失败时奖惩）。
 */
function scriptEditorDisableTree(root) {
  if (!root) return root;
  root.classList.add("is-disabled");
  for (const node of scriptEditorWalk(root, [])) {
    if (["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(node.tagName)) node.disabled = true;
  }
  return root;
}

function scriptEditorRow(...children) {
  const row = scriptEditorEl("div", "row");
  for (const child of children) if (child) row.appendChild(child);
  return row;
}

function scriptEditorField(label, control) {
  const wrap = scriptEditorEl("div", "script-editor-field");
  wrap.appendChild(scriptEditorEl("span", "dim", label));
  wrap.appendChild(control);
  return wrap;
}

function scriptEditorValue(id) {
  const node = $(id);
  return node ? String(node.value === undefined || node.value === null ? "" : node.value) : "";
}

function scriptEditorNumber(id, fallback) {
  const raw = scriptEditorValue(id).trim();
  const value = Number(raw);
  return raw !== "" && Number.isFinite(value) ? value : fallback;
}

function scriptEditorChecked(id) {
  const node = $(id);
  return Boolean(node && node.checked);
}

function scriptEditorList(text) {
  return String(text || "")
    .split(/[,，、\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function scriptEditorCopy(value) {
  return value === undefined || value === null ? value : JSON.parse(JSON.stringify(value));
}

function scriptEditorInput(id, value, options) {
  const spec = options || {};
  const input = document.createElement("input");
  input.type = spec.number ? "number" : "text";
  input.id = id;
  input.value = value === undefined || value === null ? "" : String(value);
  if (spec.number) {
    input.min = String(spec.min === undefined ? 0 : spec.min);
    if (spec.max !== undefined) input.max = String(spec.max);
  }
  if (spec.path) input.setAttribute("data-field-path", spec.path);
  if (spec.disabled) input.disabled = true;
  return input;
}

function scriptEditorCheckbox(id, checked, path) {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.id = id;
  input.checked = Boolean(checked);
  if (path) input.setAttribute("data-field-path", path);
  return input;
}

/** 把一个 `<select>` 铺成给定选项并选中 `value`；`select` 可以是新建的、也可以是静态壳里的。
 *
 * 票 17「不静默改写引用」（用户实机 bug 的一半）：当前值**不在选项里**时，不许回落成第一个
 * 选项——那会把 `ep.village` 这种错域 id 静默改成「村庄」，作者以为改好了、保存时才发现。
 * 这里补一条 `（无效：<id>）` 选项并**保持选中**，让作者看得见、改得掉；判红仍归加载器。
 */
function scriptEditorSelectOptions(select, options, value) {
  select.innerHTML = "";
  const values = [];
  for (const option of options || []) {
    const node = document.createElement("option");
    node.value = String(option.value);
    node.textContent = String(option.label === undefined ? option.value : option.label);
    select.appendChild(node);
    values.push(String(option.value));
  }
  const wanted = value === undefined || value === null ? "" : String(value);
  if (wanted && !values.includes(wanted)) {
    const invalid = document.createElement("option");
    invalid.value = wanted;
    invalid.textContent = `（无效：${wanted}）`;
    select.appendChild(invalid);
    select.value = wanted;
    return select;
  }
  select.value = values.includes(wanted) ? wanted : (values[0] || "");
  return select;
}

function scriptEditorSelect(id, options, value, path) {
  const select = document.createElement("select");
  select.id = id;
  scriptEditorSelectOptions(select, options, value);
  if (path) select.setAttribute("data-field-path", path);
  return select;
}

function scriptEditorButton(id, label, className) {
  const button = scriptEditorEl("button", className || "", label);
  button.type = "button";
  if (id) button.id = id;
  return button;
}

/** 房间种类的中文标签（M8 票 23）：从 `SCRIPT_EDITOR_ROOM_KINDS` 这份**同一份**表取，不另抄。
 *
 * 下拉里只印「中文名（id）」时二十来条房间是盲找（用户 2026-12-01 第三轮验收）。
 */
function scriptEditorRoomKindLabel(kind) {
  const row = SCRIPT_EDITOR_ROOM_KINDS.find((item) => item.value === kind);
  return row ? row.label : String(kind || "");
}

/** 房间选项的文案（M8 票 23）：「种类 · 中文名（id）」，例如
 *  「问号房 · 颍川道上的问号（room.unknown.yingchuan）」。
 *
 * 种类是整个房间模板的事实（不是节点的事实），故放在最前面：作者按种类扫一遍就能找到要的模板。
 */
function scriptEditorRoomOptionLabel(room) {
  const row = room || {};
  const kind = scriptEditorRoomKindLabel(row.kind);
  const name = row.name || row.id;
  return kind ? `${kind} · ${name}（${row.id}）` : `${name}（${row.id}）`;
}

/** 一张表的引用选项：`{value: id, label: 文案}`。
 *
 * `skip` 过滤行（如节点房间不列 `battle`）；`label` 换掉默认文案（「中文名（id）」）——
 * M8 票 23 起节点房间下拉传 `scriptEditorRoomOptionLabel`（带种类前缀）。
 */
function scriptEditorOptions(kind, options) {
  const spec = options || {};
  const table = scriptEditorTable(kind);
  const label = typeof spec.label === "function"
    ? spec.label
    : (item) => `${item.name || item.id}（${item.id}）`;
  return table
    .filter((item) => !spec.skip || !spec.skip(item))
    .map((item) => ({
      value: item.id,
      label: label(item),
    }));
}

/* -- 问号池的条目编辑器（三源；房间级覆盖池与 `question_pools` 表共用这一套） -------- */

/** 一个源可选的取值（`source` ⇒ 它引用的那张表）：事件池 / 战斗房 / 房间。
 *
 * 房间源列**全部非问号房**：加载器只禁 unknown（`unknown_room_recursive`），v1 的
 * `{room, weight}` 也走这一档；商店房是出厂写法，不是唯一合法写法。
 */
function scriptEditorQuestionTargets(source) {
  if (source === "event_pool") return scriptEditorOptions("event_pools");
  if (source === "battle_pool") {
    return scriptEditorOptions("rooms", { skip: (room) => room.kind !== "battle" });
  }
  return scriptEditorOptions("rooms", { skip: (room) => room.kind === "unknown" });
}

/** 条目的源：v1 的 `{room, weight}` 没有 `source` ⇒ 视为 `room`（票 17 的兼容读法）。 */
function scriptEditorQuestionSource(entry) {
  const source = String((entry || {}).source || "room");
  return SCRIPT_EDITOR_QUESTION_SOURCES.some((item) => item.value === source)
    ? source : "room";
}

/** 条目在某个源下的取值（**只读该源自己的键**；v1 的房间条目读 `room`）。 */
function scriptEditorQuestionTarget(entry, source) {
  if (source === "event_pool") return (entry || {}).event_pool || "";
  if (source === "battle_pool") return ((entry || {}).battle_rooms || [])[0] || "";
  return (entry || {}).room || "";
}

/** `{source, 目标, weight}` → 磁盘形状的条目：只写该源自己的键（模型 `extra="forbid"`）。 */
function scriptEditorQuestionEntry(spec) {
  const source = scriptEditorQuestionSource(spec);
  const target = spec && spec.value ? String(spec.value) : "";
  const weight = Math.max(1, Math.round(Number((spec || {}).weight) || 1));
  if (source === "event_pool") return { source, weight, event_pool: target || null };
  if (source === "battle_pool") return { source, weight, battle_rooms: target ? [target] : [] };
  return { source, weight, room: target || null };
}

/** 一条缺省条目（新建问号池 / 「加一项」）：事件源优先，其次战斗房，最后房间。 */
function scriptEditorDefaultQuestionEntry() {
  for (const source of ["event_pool", "battle_pool", "room"]) {
    const targets = scriptEditorQuestionTargets(source);
    if (!targets.length) continue;
    return scriptEditorQuestionEntry({ source, value: targets[0].value, weight: 1 });
  }
  return { source: "event_pool", event_pool: null, weight: 1 };
}

/** 「加一项」（房间级覆盖池）的缺省条目：池里已有条目 ⇒ 沿用 v1 的房间源（与旧行为连续，
 * 烟测 M7-25m 也是这个形状）；空池的第一条 ⇒ 事件源优先（spec §2 的出厂权重档是事件 70）。 */
function scriptEditorDefaultRoomPoolEntry(existing) {
  if ((existing || []).length) {
    const rooms = scriptEditorQuestionTargets("room");
    if (rooms.length) {
      return scriptEditorQuestionEntry({ source: "room", value: rooms[0].value, weight: 1 });
    }
  }
  return scriptEditorDefaultQuestionEntry();
}

/** 一组条目行（`field` = 条目在实体里的字段名：房间 `pool` / 问号池表 `entries`）。
 *
 * 每行 = 源选择器 + 该源的取值选择器 + 权重；换源先收下当前输入再重绘（取值选择器换成
 * 新源的引用表，旧源的键不再写出）。`data-field-path` 逐行指向库 JSON 指针，校验面板的
 * `/…/<field>/<i>/…` 条目跳得回这一行。
 */
function scriptEditorQuestionEntries(container, kind, draft, field) {
  const rows = (draft && draft[field]) || [];
  for (const [index, entry] of rows.entries()) {
    const source = scriptEditorQuestionSource(entry);
    const row = scriptEditorEl("div", "script-editor-pool-row");
    row.setAttribute("data-source", source);
    const sourceSelect = scriptEditorSelect(
      `script-editor-pool-source-${index}`,
      SCRIPT_EDITOR_QUESTION_SOURCES, source,
      scriptEditorFieldPath(kind, draft.id, `${field}/${index}/source`));
    sourceSelect.className = "script-editor-pool-source";
    sourceSelect.addEventListener("change", () => {
      const current = scriptEditorState();
      current.draft = scriptEditorCollect(kind, current.draft);
      const previous = (current.draft[field] || [])[index] || {};
      const nextSource = scriptEditorQuestionSource({ source: sourceSelect.value });
      const targets = scriptEditorQuestionTargets(nextSource);
      current.draft[field][index] = scriptEditorQuestionEntry({
        source: nextSource,
        value: (targets[0] || {}).value || "",
        weight: previous.weight || 1,
      });
      scriptEditorRender();
    });
    row.appendChild(sourceSelect);
    const targetKey = source === "battle_pool" ? "battle_rooms/0" : source;
    const valueSelect = scriptEditorSelect(
      `script-editor-pool-value-${index}`,
      scriptEditorQuestionTargets(source),
      scriptEditorQuestionTarget(entry, source),
      scriptEditorFieldPath(kind, draft.id, `${field}/${index}/${targetKey}`));
    // 旧类名 `.script-editor-pool-room` 留给"取值就是房间"的那一档（v1 池的既有判据仍读它）。
    valueSelect.className = `script-editor-pool-value${source === "room"
      ? " script-editor-pool-room" : ""}`;
    row.appendChild(valueSelect);
    row.appendChild(scriptEditorEl("span", "dim", "权重"));
    const weightInput = scriptEditorInput(`script-editor-pool-weight-${index}`, entry.weight, {
      number: true, min: 1,
      path: scriptEditorFieldPath(kind, draft.id, `${field}/${index}/weight`),
    });
    weightInput.className = "script-editor-pool-weight";
    row.appendChild(weightInput);
    const remove = scriptEditorButton("", "删", "ghost");
    remove.addEventListener("click", () => {
      const current = scriptEditorState();
      current.draft = scriptEditorCollect(kind, current.draft);
      (current.draft[field] || []).splice(index, 1);
      scriptEditorRender();
    });
    row.appendChild(remove);
    container.appendChild(row);
  }
}

/** 条目行的收集：读源 / 取值 / 权重，**只写该源自己的键**；空取值的行不落盘。 */
function scriptEditorCollectQuestionEntries(root) {
  return scriptEditorByClass(root, "script-editor-pool-row")
    .map((row) => {
      const sourceNode = scriptEditorByClass(row, "script-editor-pool-source")[0];
      const valueNode = scriptEditorByClass(row, "script-editor-pool-value")[0];
      const weightNode = scriptEditorByClass(row, "script-editor-pool-weight")[0];
      const source = scriptEditorQuestionSource({ source: sourceNode ? sourceNode.value : "" });
      return scriptEditorQuestionEntry({
        source,
        value: valueNode ? String(valueNode.value) : "",
        weight: weightNode ? Number(weightNode.value) || 1 : 1,
      });
    })
    .filter((entry) => entry.event_pool || entry.room || entry.battle_rooms.length);
}

/** 画整屏：左栏（类 / 列表）+ 右栏（表单 / 剧本结构 / 大节页 / 校验面板）。 */
function scriptEditorRender() {
  const ed = scriptEditorState();
  if (ed.library) scriptEditorClamp();
  const library = scriptEditorLibrary();
  const script = scriptEditorScript();
  const layer = scriptEditorLayer();

  const crumb = $("script-editor-crumb");
  if (crumb) {
    crumb.textContent = library
      ? `${script ? `《${script.name}》` : "剧本库"}${layer ? ` · ${layer.name}` : ""}`
      : "剧本库";
  }
  const source = $("script-editor-source");
  if (source) {
    source.textContent = ed.source === "builtin" ? "当前读的是内置库（只读进料；一次写入会落成用户库）"
      : ed.source === "user" ? "当前读的是用户库（runs/script-library.json）"
        : "";
  }
  scriptEditorRenderKinds();
  scriptEditorRenderList();
  scriptEditorRenderToolbar();
  scriptEditorRenderMessages();
  scriptEditorRenderForm();
  scriptEditorRenderTree();
  scriptEditorRenderLayerPage();
  scriptEditorRenderValidation();
  scriptEditorSyncTabs();
  return null;
}

/** 页签落到 DOM 的唯一落点：`ed.tab` → 三个键的 `.on` / `aria-selected` + 三块 pane 的
 * `hidden`（一次只显示一块）。
 *
 * 整屏重绘每帧都调它，故"页签状态"没有第二份：首帧、点页签键、校验跳转都走这一条。
 */
function scriptEditorSyncTabs() {
  const ed = scriptEditorState();
  const tab = SCRIPT_EDITOR_TABS.includes(ed.tab) ? ed.tab : "detail";
  ed.tab = tab;
  for (const key of SCRIPT_EDITOR_TABS) {
    const button = $(`script-editor-tab-${key}`);
    if (button) {
      const on = key === tab;
      button.classList.toggle("on", on);
      button.setAttribute("aria-selected", on ? "true" : "false");
    }
    const pane = $(`script-editor-pane-${key}`);
    if (pane) pane.hidden = key !== tab;
  }
  return tab;
}

/** 点页签键：**先把当前 pane 的输入收进草稿**（不落盘），再落 `ed.tab` 重绘（票 09）。
 *
 * 重绘用 `ed.draft` 铺表单，而文本框的值只在保存时才经 `scriptEditorCollect` 回写；
 * 不收就切页签 = 「详情里改了字再点大节」静默丢掉改动。
 */
function scriptEditorShowTab(key) {
  const ed = scriptEditorState();
  scriptEditorStashDraft();
  ed.tab = SCRIPT_EDITOR_TABS.includes(key) ? key : "detail";
  scriptEditorRender();
  return ed.tab;
}

/** 把当前 pane 的输入收进草稿，**不落盘**（保存仍是 `scriptEditorSave` 的事）。
 *
 * 只在真有草稿（编辑 / 新建）时收：别的态表单里没有可读的输入，读出来是空值，
 * 会把选中实体冲成一条空实体。
 */
function scriptEditorStashDraft() {
  const ed = scriptEditorState();
  if (!ed.draft || (ed.mode !== "edit" && ed.mode !== "new")) return ed.draft;
  ed.draft = scriptEditorCollect(ed.kind, ed.draft);
  // 票 22：待建节点的行列也住表单（不是实体字段）⇒ 同一处收，别让切页签把改过的值丢掉。
  if (ed.pendingNode) scriptEditorCollectPendingNode();
  return ed.draft;
}

function scriptEditorRenderKinds() {
  const ed = scriptEditorState();
  // v1 九类住 `#script-editor-kinds`，M8 的库级扩展表（问号池 / 标签规则）住第二块挂载点。
  const boxes = [
    { box: $("script-editor-kinds"), kinds: SCRIPT_EDITOR_KINDS },
    { box: $("script-editor-pool-kinds"), kinds: SCRIPT_EDITOR_EXTRA_KINDS },
  ];
  for (const section of boxes) {
    if (!section.box) continue;
    section.box.innerHTML = "";
    for (const entry of section.kinds) {
      const button = scriptEditorEl("button", "script-editor-kind", entry.label);
      button.type = "button";
      button.setAttribute("data-kind", entry.key);
      if (ed.kind === entry.key) button.classList.add("on");
      button.addEventListener("click", () => scriptEditorOpenKind(entry.key));
      section.box.appendChild(button);
    }
  }
  return null;
}

function scriptEditorRenderList() {
  const box = $("script-editor-list");
  if (!box) return null;
  const ed = scriptEditorState();
  const items = scriptEditorTable(ed.kind);
  box.innerHTML = "";
  for (const item of items) {
    const label = scriptEditorRowLabel(ed.kind, item);
    const row = scriptEditorEl("button", "script-editor-row", label);
    row.type = "button";
    row.setAttribute("data-kind", ed.kind);
    row.setAttribute("data-id", String(item.id));
    if (ed.selected === item.id) row.classList.add("on");
    row.addEventListener("click", () => scriptEditorChoose(ed.kind, item.id));
    box.appendChild(row);
  }
  if (!items.length) {
    box.appendChild(scriptEditorEl("p", "dim", ed.kind === "layers"
      ? "这个剧本还没有大节：点「新建」。"
      : ed.kind === "nodes" ? "这个大节还没有节点：点「新建」或在大节页拖放。"
        : "这张表是空的：点「新建」。"));
  }
  const scope = $("script-editor-scope");
  if (scope) {
    const script = scriptEditorScript();
    const layer = scriptEditorLayer();
    const bits = [`${SCRIPT_EDITOR_KIND_LABELS[ed.kind] || ed.kind} ${items.length} 条`];
    if (script && (ed.kind === "layers" || ed.kind === "nodes")) bits.push(`剧本：${script.name}`);
    if (layer && ed.kind === "nodes") bits.push(`大节：${layer.name}`);
    scope.textContent = bits.join(" · ");
  }
  return null;
}

/** 列表行的文案：名字 + id（名字可能重复，id 才是稳定身份）。 */
function scriptEditorRowLabel(kind, item) {
  if (kind === "layers") {
    const grid = item.grid || {};
    return `大节 ${item.name} · ${grid.rows || "?"}×${grid.cols || "?"}（${item.id}）`;
  }
  if (kind === "nodes") {
    return `${item.id} · ${scriptEditorRoomInfo(item.room).name}（${item.room}）`;
  }
  if (kind === "edges") {
    return `${item.from} → ${item.to}`;
  }
  if (kind === "rooms") return `${item.name}（${item.id}）· ${item.kind}`;
  return `${item.name || item.id}（${item.id}）`;
}

function scriptEditorRenderToolbar() {
  const ed = scriptEditorState();
  const set = (id, disabled) => {
    const node = $(id);
    if (node) node.disabled = Boolean(disabled);
  };
  const hasSelected = Boolean(scriptEditorSelectedEntity());
  set("btn-script-editor-new", !ed.library);
  set("btn-script-editor-edit", !hasSelected);
  set("btn-script-editor-clone", !hasSelected);
  set("btn-script-editor-rename", !hasSelected);
  set("btn-script-editor-delete", !hasSelected);
  return null;
}

function scriptEditorRenderMessages() {
  const ed = scriptEditorState();
  const hint = $("script-editor-hint");
  if (hint) {
    const advisories = ed.advisories || [];
    hint.textContent = ed.hint
      || (ed.errors.length
        ? `${ed.errors.length} 条校验错误（点条目跳到对应字段）。`
        : advisories.length
          ? `${advisories.length} 条提醒（不挡保存；点条目跳到对应字段）。`
          : "库是干净的（校验面板与加载器同一份校验函数）。");
  }
  const error = $("script-editor-error");
  if (error) {
    error.hidden = !ed.error;
    error.textContent = ed.error || "";
  }
  // M8 票 09 / spec §11：旧用户库的修复出口（红字上面那行原话 + 这一颗键）。
  const recover = $("script-editor-recover");
  if (recover) {
    recover.hidden = !ed.recover;
    const note = $("script-editor-recover-text");
    if (note) note.textContent = ed.recover || "";
    const button = $("btn-script-editor-recover");
    if (button) button.disabled = Boolean(ed.busy);
  }
  const focus = $("script-editor-focus");
  if (focus) {
    focus.hidden = !ed.focusLoc;
    focus.textContent = ed.focusLoc ? `已定位：${ed.focusLoc}` : "";
  }
  return null;
}

function scriptEditorRenderValidation() {
  const ed = scriptEditorState();
  const errors = ed.errors || [];
  // M8 票 15：**警告级**提醒画在错误下面的第二块（不判红、不挡保存；每条同样带 `loc` +
  // 一句原因）。两块的逐条形状完全同形，故用同一段渲染，只是容器 / 类名 / 条目来源不同。
  const sections = [
    { box: $("script-editor-errors"), items: errors, className: "script-editor-error" },
    { box: $("script-editor-warnings"), items: ed.advisories || [],
      className: "script-editor-warning" },
  ];
  for (const section of sections) {
    if (!section.box) continue;
    section.box.innerHTML = "";
    for (const error of section.items) {
      const row = scriptEditorEl("button", section.className);
      row.type = "button";
      row.setAttribute("data-loc", String(error.loc || ""));
      row.setAttribute("data-rule-id", String(error.rule_id || ""));
      // 规则 id 原样显示（`script_library.*` / `script_board.*` 都是服务端判据），前端不翻译。
      row.textContent = `${error.loc || "（没有 loc）"} · ${error.rule_id || ""}`
        + `：期望 ${error.expected || "?"}，实得 ${error.got || "?"}`;
      row.addEventListener("click", () => scriptEditorJump(error.loc));
      section.box.appendChild(row);
    }
  }
  const clean = $("script-editor-clean");
  if (clean) clean.hidden = errors.length > 0;
  const title = $("script-editor-warnings-title");
  if (title) title.hidden = !(ed.advisories || []).length;
  const count = $("script-editor-validation-count");
  if (count) {
    const bits = [];
    if (errors.length) bits.push(`错误 ${errors.length} 条`);
    if ((ed.advisories || []).length) bits.push(`提醒 ${ed.advisories.length} 条（不挡保存）`);
    count.textContent = bits.join(" · ");
  }
  return null;
}

/* -------------------------------------------------------------- 表单 */

/** 「新建节点」的房间下拉选项（M8 票 23）：**全部可挂节点**的房间，`battle` 排除
 * （spec §1：意外战斗只能进问号池，加载器也会拒）。文案带种类标签。
 *
 * 节点表单与「新建节点」的缺省房间共用这一条判据（不另抄一份 skip / label）。
 */
function scriptEditorNodeRoomOptions() {
  return scriptEditorOptions("rooms", {
    skip: (room) => room.kind === "battle",
    label: scriptEditorRoomOptionLabel,
  });
}

/** 一条实体的"新建"缺省值（模型字段齐全，免得新建时被 400 挡住）。 */
function scriptEditorDefaultDraft(kind) {
  const ed = scriptEditorState();
  const library = scriptEditorLibrary() || {};
  // M8 票 23：节点的缺省房间取**第一条可挂节点的**房间（跳过 `battle`——它不在下拉里，
  // 拿 `rooms[0]` 当缺省会得到一条「（无效：…）」选项）。
  const firstRoom = (scriptEditorNodeRoomOptions()[0] || {}).value || "";
  const firstPool = ((library.skill_pools || [])[0] || {}).id || "";
  // 票 17：新建事件池的第一条 `events` 取第一个**事件** id。旧版错用事件池表的首条，
  // 于是新池一建出来就带 `ep.village` 这种**错域** id，引用选择器静默回落成第一个事件，
  // 保存后加载器报 `unknown_event`（用户实机撞到的那条）。
  const firstEvent = ((library.events || [])[0] || {}).id || "";
  switch (kind) {
    case "scripts":
      return {
        id: "", name: "新剧本", version: 1, roster: [], comment: "",
        global_skills: [], layers: [],
      };
    case "layers":
      return {
        id: "", name: "新大节", grid: { rows: 3, cols: 4 },
        nodes: [], edges: [], default_scaling: [], question_pool: null,
      };
    case "nodes":
      return { id: "", row: 0, col: 0, room: firstRoom };
    case "rooms":
      return { id: "", name: "新房间", kind: "shop", text: "" };
    case "templates":
      return {
        id: "", name: "新模板", band: "early", hp: 3, hp_max: 3,
        initial_skills: [], random: { pool: firstPool, count: [0, 0] },
        reward: { coins: 0, pick1: 0, pick2: 0, pick3: 0 },
      };
    case "skill_pools":
      return { id: "", name: "新技能池", skills: [] };
    case "events":
      return {
        id: "", name: "新事件", text: "", columns: null, requires: null, options: [],
      };
    case "event_pools":
      return { id: "", name: "新事件池", events: firstEvent ? [firstEvent] : [] };
    case "question_pools":
      // 大节默认池（票 17）：第一条就是出厂写法的权重档（事件源优先），作者改源 / 权重即可。
      return { id: "", name: "新问号池", entries: [scriptEditorDefaultQuestionEntry()] };
    case "global_skills":
      return {
        id: "", name: "新全局技能", side: "enemy",
        scale: { hp: [1, 1], draw: [1, 1], slash: [1, 1] },
        grant: null, when: null,
      };
    case "tag_rules":
      // M8 票 35：标签规则**至少一条触发器**（加载器 `tag_triggers_empty`），故缺省就带一条。
      return {
        id: "", tag: "", name: "新标签规则", text: "",
        triggers: [scriptEditorTriggerDefault()],
      };
    default:
      return { id: "" };
  }
}

/** 把自动 id 字段放到**名称字段之后**（M8 票 21：先写中文名，id 已自动填好）。
 *
 * 每个 kind 的表单第一个字段都是「名称」，唯一例外是节点（它没有名字，第一个字段是「行」）
 * ——那就把 id 留在最前面：节点在左栏列表 / 图上的身份就是 id。
 */
function scriptEditorInsertIdField(body, field) {
  const children = Array.from(body.children || []);
  const first = children[0] || null;
  const control = first && first.children ? first.children[1] : null;
  const afterName = Boolean(control) && control.id === "script-editor-field-name";
  body.insertBefore(field, afterName ? children[1] || null : first);
  return field;
}

/** 同名提醒条（M8 票 21）：编辑器自己的**站内**确认（不用 `window.confirm`，也不借删除那个
 *  模态壳——删除是破坏性确认，这里只是"再问一句"）。文案照用户原话，两个键 = 继续 / 取消。
 */
function scriptEditorDuplicateBar(duplicate) {
  const ed = scriptEditorState();
  const label = SCRIPT_EDITOR_KIND_LABELS[ed.kind] || ed.kind;
  const bar = scriptEditorEl("div", "banner script-editor-confirm");
  bar.id = "script-editor-confirm";
  bar.setAttribute("role", "alertdialog");
  bar.appendChild(scriptEditorEl("p", "",
    `已存在 ${duplicate.count} 个同名${label}，是否确认继续创建？`));
  const confirm = scriptEditorButton(
    "btn-script-editor-duplicate-confirm", "继续创建", "primary");
  confirm.addEventListener("click", () => scriptEditorConfirmDuplicate());
  const cancel = scriptEditorButton(
    "btn-script-editor-duplicate-cancel", "取消", "ghost");
  cancel.addEventListener("click", () => scriptEditorCancelDuplicate());
  bar.appendChild(scriptEditorRow(confirm, cancel));
  return bar;
}

function scriptEditorRenderForm() {
  const box = $("script-editor-form");
  if (!box) return null;
  const ed = scriptEditorState();
  box.innerHTML = "";
  box.removeAttribute("data-focus-loc");
  // 同名确认条只属于「新建」这一份草稿：换实体 / 换表 / 退出新建都在这里清掉（唯一复位点）。
  if (ed.mode !== "new") ed.duplicate = null;
  // 票 22 的待建节点位置同理：只有「网格空格子点出来的新建房间」该带着它。离开这条路的
  // 出口（换表 / 换实体 / 取消 / 建完 / 跳到校验条目）自己也会清；这一行是**兜底**——
  // 任何一处忘清，重绘都不会把「将放在 第 X 行」带到别的实体表单上。
  if (ed.mode !== "new" || ed.kind !== "rooms") ed.pendingNode = null;
  if (ed.mode === "rename") {
    box.appendChild(scriptEditorRenameForm());
    return null;
  }
  if (ed.mode === "new" || ed.mode === "edit") {
    if (ed.mode === "new" && !ed.draft) {
      ed.draft = scriptEditorDefaultDraft(ed.kind);
      // 兜底：草稿缺失时表单现造一条 —— id 也要自动生成（票 21）。
      if (ed.draft && !String(ed.draft.id || "").trim()) {
        ed.draft.id = scriptEditorNextId(ed.kind);
      }
    }
    if (!ed.draft) return null;
    const body = scriptEditorEl("div", "script-editor-form-body");
    body.setAttribute("data-kind", ed.kind);
    body.setAttribute("data-mode", ed.mode);
    scriptEditorFillForm(body, ed.kind, ed.draft);
    // 票 21：id 自动生成（"人记不住"）⇒ 中文名排在它前面，作者先写名字、id 一般不用改。
    if (ed.mode === "new") {
      scriptEditorInsertIdField(body, scriptEditorField(
        "id（自动生成，一般不用改）",
        scriptEditorInput("script-editor-field-id", ed.draft.id, {
          path: scriptEditorFieldPath(ed.kind, ed.draft.id, "id"),
        }),
      ));
    }
    if (ed.duplicate) body.appendChild(scriptEditorDuplicateBar(ed.duplicate));
    const save = scriptEditorButton("btn-script-editor-save", "保存", "primary");
    save.addEventListener("click", () => scriptEditorSave());
    const cancel = scriptEditorButton("btn-script-editor-cancel", "取消", "ghost");
    cancel.addEventListener("click", () => scriptEditorCancel());
    body.appendChild(scriptEditorRow(save, cancel));
    box.appendChild(body);
    return null;
  }
  // 没有在编辑：给一条只读摘要（点「编辑」才进表单）。
  const entity = scriptEditorSelectedEntity();
  if (!entity) {
    box.appendChild(scriptEditorEl("p", "dim",
      ed.kind === "edges"
        ? "边住在大节页（下方）：画边 / 改条件 / 解除都在那里。"
        : "选左栏的一条，或点「新建」。"));
    return null;
  }
  const summary = scriptEditorEl("div", "script-editor-summary");
  summary.appendChild(scriptEditorEl("h3", "", `${SCRIPT_EDITOR_KIND_LABELS[ed.kind]} · ${entity.id}`));
  summary.appendChild(scriptEditorEl("p", "dim",
    scriptEditorRowLabel(ed.kind, entity)));
  summary.appendChild(scriptEditorEl("p", "dim", "点「编辑」改它（副本 / 重命名 / 删除也在上面）。"));
  box.appendChild(summary);
  return null;
}

/** 按 kind 铺字段（共用：所有输入都带 `data-field-path`，校验面板据此跳字段）。 */
function scriptEditorFillForm(body, kind, draft) {
  const ed = scriptEditorState();
  const path = (suffix) => scriptEditorFieldPath(kind, draft.id, suffix);
  if (kind === "scripts") {
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    // M7 打磨批后续：初始角色从"手打武将 id"改成与敌人模板 initial_skills 同一套检索选择器
    // （中文名 / 真名 / id，左键加入、行尾删）。三个固定槽位的 `data-field-path` 仍住
    // `scriptEditorRosterListRender` 的行上，校验面板 `/roster/<i>` 照旧落到那一位。
    body.appendChild(scriptEditorRosterSection());
    // M8 spec §9：剧本级副本全局技能 = **勾选**（来源 = 剧本库的 `global_skills` 表）。
    body.appendChild(scriptEditorGlobalSkillsSection());
    body.appendChild(scriptEditorField("备注", scriptEditorInput(
      "script-editor-field-comment", draft.comment, { path: path("comment") })));
    return;
  }
  if (kind === "layers") {
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    body.appendChild(scriptEditorEl("p", "dim",
      "网格长宽在大节页改（它会重画节点图）；节点 / 边不在这里填。"));
    return;
  }
  if (kind === "nodes") {
    body.appendChild(scriptEditorField("行", scriptEditorInput(
      "script-editor-field-row", draft.row, { number: true, min: 0, path: path("row") })));
    body.appendChild(scriptEditorField("列", scriptEditorInput(
      "script-editor-field-col", draft.col, { number: true, min: 0, path: path("col") })));
    // M8 spec §1：`battle`（意外战斗）不是节点可挂种类 ⇒ 这个选择器里**不列它**
    // （加载器会拒；列出来只会让作者选完才在保存时挨一句红字）。
    // M8 票 23：选项文案带种类标签（「问号房 · …（room.unknown）」），作者按种类找模板。
    body.appendChild(scriptEditorField("房间（引用选择器；意外战斗只能进问号池）", scriptEditorSelect(
      "script-editor-field-room",
      scriptEditorNodeRoomOptions(),
      draft.room, path("room"))));
    // 票 23 的说明行：为什么一个房间能放到任何一格（位置只由节点决定）。
    body.appendChild(scriptEditorEl("p", "dim",
      "房间模板没有行列；放到哪一格由这一格的节点决定。"));
    // 票 23：**新建节点**时这一格还没有房间 ⇒ 切到票 22 的「新建房间」（房间 + 节点一起建）。
    // 编辑既有节点不铺这颗键：那一格的节点已经在了，再走一次会建出第二个节点。
    if (ed.mode === "new") {
      const newRoom = scriptEditorButton(
        "btn-script-editor-new-room", "这一格还没有房间？新建一个房间", "ghost");
      newRoom.addEventListener("click", () => scriptEditorSwitchToNewRoom());
      body.appendChild(newRoom);
    }
    return;
  }
  if (kind === "rooms") {
    scriptEditorFillRoomForm(body, draft);
    return;
  }
  if (kind === "templates") {
    scriptEditorFillTemplateForm(body, draft);
    return;
  }
  if (kind === "skill_pools") {
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    // M7 票 01：技能池与模板共用同一套「中文名检索 + 左键加入」；这里允许重复
    // （同一 id 每条各占一行、行尾 ×N），删一条只删一条。
    body.appendChild(scriptEditorField(
      "skills（可重复；同一 id 每条各占一行，行尾 ×N）",
      scriptEditorSkillList("skill_pools", "skill_pools:skills")));
    body.appendChild(scriptEditorSkillPicker(
      "skill_pools", "skill_pools:skills", "加一条技能（检索中文名 / 拥有者 / id）"));
    return;
  }
  if (kind === "events") {
    scriptEditorFillEventForm(body, draft);
    return;
  }
  if (kind === "tag_rules") {
    scriptEditorFillTagRuleForm(body, draft);
    return;
  }
  if (kind === "event_pools") {
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    const box = scriptEditorEl("div", "script-editor-refs");
    for (const [index, eventId] of (draft.events || []).entries()) {
      const row = scriptEditorEl("div", "script-editor-ref-row");
      row.setAttribute("data-ref", String(eventId));
      row.appendChild(scriptEditorSelect(
        `script-editor-event-pool-event-${index}`,
        scriptEditorOptions("events"), eventId, path(`events/${index}`)));
      const remove = scriptEditorButton("", "删", "ghost");
      remove.addEventListener("click", () => {
        ed.draft = scriptEditorCollect(kind, ed.draft);
        (ed.draft.events || []).splice(index, 1);
        scriptEditorRender();
      });
      row.appendChild(remove);
      box.appendChild(row);
    }
    body.appendChild(box);
    const add = scriptEditorButton("btn-script-editor-event-add", "添加事件", "ghost");
    add.addEventListener("click", () => {
      ed.draft = scriptEditorCollect(kind, ed.draft);
      const options = scriptEditorOptions("events");
      if (options.length) (ed.draft.events || []).push(options[0].value);
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(add));
    return;
  }
  if (kind === "question_pools") {
    // M8 票 17（spec §2）：大节级默认问号池 = 库级实体 `{id, name, entries[]}`；条目与房间级
    // 覆盖池**同一套**三源编辑器（`entries` 是它的字段名）。
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    body.appendChild(scriptEditorEl("h3", "",
      "条目（三源加权：事件池 / 战斗房 / 房间；`Layer.question_pool` 按 id 引用这张表）"));
    if (!Array.isArray(draft.entries)) draft.entries = [];
    const box = scriptEditorEl("div", "script-editor-pools");
    scriptEditorQuestionEntries(box, kind, draft, "entries");
    body.appendChild(box);
    const add = scriptEditorButton("btn-script-editor-question-pool-add", "加一项", "ghost");
    add.addEventListener("click", () => {
      ed.draft = scriptEditorCollect(kind, ed.draft);
      if (!Array.isArray(ed.draft.entries)) ed.draft.entries = [];
      ed.draft.entries.push(scriptEditorDefaultQuestionEntry());
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(add));
    return;
  }
  if (kind === "global_skills") {
    body.appendChild(scriptEditorField("名称", scriptEditorInput(
      "script-editor-field-name", draft.name, { path: path("name") })));
    body.appendChild(scriptEditorField("生效侧", scriptEditorSelect(
      "script-editor-field-side",
      [
        { value: "ally", label: SCRIPT_EDITOR_SIDE_LABELS.ally },
        { value: "enemy", label: SCRIPT_EDITOR_SIDE_LABELS.enemy },
        { value: "all", label: SCRIPT_EDITOR_SIDE_LABELS.all },
      ],
      draft.side, path("side"))));
    // M8 票 15 / ADR-035：两形态**恰好一个**。切形态 = 收下当前输入再重绘（另一形态的
    // 载荷随之落成 `null`——保存时不许两形态并存，撞 `global_skill_form`）。
    const form = draft.grant ? "grant" : "scale";
    const formSelect = scriptEditorSelect("script-editor-field-global-form",
      SCRIPT_EDITOR_GLOBAL_FORMS, form, path("grant"));
    formSelect.addEventListener("change", () => {
      const current = scriptEditorState();
      current.draft = scriptEditorCollect("global_skills", current.draft);
      scriptEditorRender();
    });
    body.appendChild(scriptEditorField("形态（scale 与 grant 恰好一个）", formSelect));
    if (form === "grant") {
      body.appendChild(scriptEditorField("授予技能（grant.skill；CATALOG 里的技能）",
        scriptEditorSelect("script-editor-field-global-grant",
          scriptEditorSkillOptions((draft.grant || {}).skill), (draft.grant || {}).skill,
          path("grant/skill"))));
    } else {
      const scale = draft.scale || {};
      for (const field of SCRIPT_EDITOR_SCALE_FIELDS) {
        const span = scale[field] || [1, 1];
        body.appendChild(scriptEditorField(`${field} 区间（min / max）`, scriptEditorRow(
          scriptEditorInput(`script-editor-field-scale-${field}-min`, span[0],
            { number: true, min: 0, path: path(`scale/${field}/0`) }),
          scriptEditorInput(`script-editor-field-scale-${field}-max`, span[1],
            { number: true, min: 0, path: path(`scale/${field}/1`) }),
        )));
      }
    }
    // `when` 的四个下限（与边 / 事件选项共用 `Requirement`）：空 = 不设这条条件。
    const when = draft.when || {};
    body.appendChild(scriptEditorEl("h3", "", "生效条件 when（空 = 无条件；四个都是下限）"));
    for (const field of SCRIPT_EDITOR_REQUIREMENT_FIELDS) {
      const value = when[field] === undefined || when[field] === null ? "" : when[field];
      body.appendChild(scriptEditorField(`${SCRIPT_EDITOR_REQUIREMENT_LABELS[field]}（空 = 不设）`,
        scriptEditorInput(`script-editor-field-when-${field}`, value,
          { number: true, min: 0, path: path(`when/${field}`) })));
    }
    return;
  }
}

/* -- 房间表单：房间级字段 + 事件池 / 问号池 / 战斗编排（引用选择器） -------- */

/** 待建节点那一行文案（M8 票 22）：界面按 1 基说「第 X 行 / 第 Y 列」，模型仍是 0 基。 */
function scriptEditorPendingNodeLabel(row, col) {
  const cell = (value) => Math.max(0, Math.round(Number(value) || 0)) + 1;
  return `将放在 第 ${cell(row)} 行 / 第 ${cell(col)} 列（空格子点出来的；可改）`;
}

/** 待建位置那一段：一行「将放在 …」+ 行 / 列两个数字输入（0 基，与节点表单同口径）。
 *
 * 值住在 `ed.pendingNode`（本地态）——表单重铺（同名确认条 / 切页签）时从这里复原；
 * 输入一下就把上面那行文案改成新值，作者看到的坐标与保存用的坐标不会各说各话。
 */
function scriptEditorPendingNodeSection() {
  const ed = scriptEditorState();
  const position = ed.pendingNode || { row: 0, col: 0 };
  const box = scriptEditorEl("div", "script-editor-pending-node");
  box.setAttribute("data-pending-node", "1");
  const title = scriptEditorEl("h3", "", scriptEditorPendingNodeLabel(position.row, position.col));
  title.id = "script-editor-pending-node-title";
  const rowInput = scriptEditorInput(
    "script-editor-field-node-row", position.row, { number: true, min: 0 });
  const colInput = scriptEditorInput(
    "script-editor-field-node-col", position.col, { number: true, min: 0 });
  const refresh = () => {
    // 一行文案与本地态同源：作者改完输入，`ed.pendingNode` 与上面那行立刻一致（保存用的就是它）。
    const current = scriptEditorCollectPendingNode() || { row: 0, col: 0 };
    title.textContent = scriptEditorPendingNodeLabel(current.row, current.col);
  };
  rowInput.addEventListener("input", refresh);
  colInput.addEventListener("input", refresh);
  box.appendChild(title);
  box.appendChild(scriptEditorRow(
    scriptEditorField("行（0 基，与节点表单同口径）", rowInput),
    scriptEditorField("列（0 基，与节点表单同口径）", colInput),
  ));
  return box;
}

/** 把表单里的待建位置收进 `ed.pendingNode`（没有这一段 ⇒ 原样 `null`）。
 *
 * 待建位置不是房间实体的字段，故不进 `scriptEditorCollect`；但保存 / 切页签前也要收，
 * 否则作者改过的行列会在重绘里被渲染期的旧值盖回去。
 */
function scriptEditorCollectPendingNode() {
  const ed = scriptEditorState();
  if (!ed.pendingNode) return null;
  const clamp = (value) => Math.max(0, Math.round(Number(value) || 0));
  const row = scriptEditorNumber("script-editor-field-node-row", ed.pendingNode.row);
  const col = scriptEditorNumber("script-editor-field-node-col", ed.pendingNode.col);
  ed.pendingNode = { row: clamp(row), col: clamp(col) };
  return ed.pendingNode;
}

function scriptEditorFillRoomForm(body, draft) {
  const ed = scriptEditorState();
  const path = (suffix) => scriptEditorFieldPath("rooms", draft.id, suffix);
  // 从网格空格子点出来的新建房间：第一块就是「将放在 第 X 行 / 第 Y 列」（票 22）。
  if (ed.pendingNode) body.appendChild(scriptEditorPendingNodeSection());
  body.appendChild(scriptEditorField("名称", scriptEditorInput(
    "script-editor-field-name", draft.name, { path: path("name") })));
  const kindSelect = scriptEditorSelect("script-editor-field-kind",
    SCRIPT_EDITOR_ROOM_KINDS, draft.kind, path("kind"));
  kindSelect.addEventListener("change", () => {
    scriptEditorChangeRoomKind(kindSelect.value);
  });
  body.appendChild(scriptEditorField("类型", kindSelect));
  body.appendChild(scriptEditorField("说明", scriptEditorInput(
    "script-editor-field-text", draft.text, { path: path("text") })));
  body.appendChild(scriptEditorField("Boss 房", scriptEditorCheckbox(
    "script-editor-field-boss", draft.is_boss, path("is_boss"))));
  // 完成时 / 失败时两份奖惩（ADR-042）：所有房间种类都铺，失败时在非战斗房上置灰。
  scriptEditorFillRoomEffects(body, draft, path);

  if (draft.kind === "event") {
    // M8 票 19：单条剧情事件与事件池**恰好一个**。与副本全局技能的两形态同一写法——切形态
    // = 收下当前输入再重绘，另一份载荷随之落成 `null`（保存时不许两形态并存）。
    const payload = draft.event ? "event" : "event_pool";
    const payloadSelect = scriptEditorSelect("script-editor-field-event-payload",
      SCRIPT_EDITOR_EVENT_PAYLOADS, payload, path("event"));
    payloadSelect.addEventListener("change", () => {
      const current = scriptEditorState();
      current.draft = scriptEditorCollect("rooms", current.draft);
      scriptEditorRender();
    });
    body.appendChild(scriptEditorField("载荷（单个事件 / 事件池，恰好一个）", payloadSelect));
    if (payload === "event") {
      body.appendChild(scriptEditorField("事件（引用选择器：中文名 + id）", scriptEditorSelect(
        "script-editor-field-event",
        scriptEditorOptions("events"), draft.event, path("event"))));
    } else {
      body.appendChild(scriptEditorField("事件池（引用选择器）", scriptEditorSelect(
        "script-editor-field-event-pool",
        scriptEditorOptions("event_pools"), draft.event_pool, path("event_pool"))));
    }
  }
  if (draft.kind === "unknown") {
    // M8 票 17（spec §2）：问号房的池是**三源**条目，作者可以把事件池 / 战斗房 / 房间各写
    // 一条——事件源（仙人指路 / 大雾迷途这类）只能从这里进问号房。票 25（用户 2026-12-01
    // 裁定）起第一列的非事件项由引擎在抽源前过滤，作者不必把池写成纯事件。
    body.appendChild(scriptEditorEl("h3", "",
      "问号池（三源加权：事件池 / 战斗房 / 房间；源决定用哪个引用表。"
      + "第一列（col 0）的问号房由引擎只抽事件源，非事件项自动过滤）"));
    if (!Array.isArray(draft.pool)) draft.pool = [];
    const pool = scriptEditorEl("div", "script-editor-pools");
    scriptEditorQuestionEntries(pool, "rooms", draft, "pool");
    body.appendChild(pool);
    const add = scriptEditorButton("btn-script-editor-pool-add", "加一项", "ghost");
    add.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      if (!Array.isArray(ed.draft.pool)) ed.draft.pool = [];
      ed.draft.pool.push(scriptEditorDefaultRoomPoolEntry(ed.draft.pool));
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(add));
  }
  if (draft.kind === "story" || draft.kind === "elite") {
    scriptEditorFillBattleForm(body, draft);
  }
}

function scriptEditorChangeRoomKind(value) {
  const ed = scriptEditorState();
  const draft = scriptEditorCollect("rooms", ed.draft);
  draft.kind = value;
  // M8 spec §1：战斗编排挂在**剧情战 / 精英战**两种房间上（Boss 也只能挂这两种）。
  if (value === "story" || value === "elite") {
    draft.event = null;
    draft.event_pool = null;
    draft.pool = null;
    if (!draft.battle) draft.battle = scriptEditorDefaultBattle();
  } else if (value === "event") {
    draft.battle = null;
    draft.pool = null;
    // 新建 / 改种类的事件房默认仍是池（既有房子不改内容）；作者要单个事件就切载荷。
    draft.event = null;
    if (!draft.event_pool) draft.event_pool = (scriptEditorOptions("event_pools")[0] || {}).value || null;
  } else if (value === "unknown") {
    draft.battle = null;
    draft.event = null;
    draft.event_pool = null;
    if (!Array.isArray(draft.pool)) draft.pool = [];
  } else {
    draft.battle = null;
    draft.event = null;
    draft.event_pool = null;
    draft.pool = null;
  }
  ed.draft = draft;
  scriptEditorRender();
}

function scriptEditorDefaultBattle() {
  return {
    allies: [],
    enemies: { draw: { band: "early", count: [1, 1] } },
    victory: { kind: "rout" },
    global_skills: [],
    extra_reward: { coins: 0, pick1: 0, pick2: 0, pick3: 0 },
  };
}

function scriptEditorFillBattleForm(body, draft) {
  const ed = scriptEditorState();
  const path = (suffix) => scriptEditorFieldPath("rooms", draft.id, suffix);
  if (!draft.battle) {
    const add = scriptEditorButton("btn-script-editor-battle-add", "添加战斗编排", "ghost");
    add.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      ed.draft.battle = scriptEditorDefaultBattle();
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(add));
    return;
  }
  const battle = draft.battle;
  body.appendChild(scriptEditorEl("h3", "", "战斗编排（引用选择器：模板 / 技能池 / 全局技能）"));
  const victory = battle.victory || { kind: "rout" };
  const victorySelect = scriptEditorSelect("script-editor-field-victory",
    SCRIPT_EDITOR_VICTORIES, victory.kind, path("battle/victory/kind"));
  victorySelect.addEventListener("change", () => scriptEditorRender());
  body.appendChild(scriptEditorField("胜利条件", victorySelect));
  if (victory.kind === "survive_rounds" || victory.kind === "rout_within_rounds") {
    body.appendChild(scriptEditorField("轮数", scriptEditorInput(
      "script-editor-field-victory-rounds", victory.rounds || 3,
      { number: true, min: 1, path: path("battle/victory/rounds") })));
  }

  // 友方座位
  body.appendChild(scriptEditorEl("h3", "", "友方座位"));
  const allies = scriptEditorEl("div", "script-editor-seats");
  (battle.allies || []).forEach((seat, index) => {
    const row = scriptEditorEl("div", "script-editor-ally-row");
    const allySelect = scriptEditorSelect(
      `script-editor-battle-ally-template-${index}`,
      scriptEditorOptions("templates"), seat.template,
      path(`battle/allies/${index}/template`));
    allySelect.className = "script-editor-ally-template";
    row.appendChild(allySelect);
    const allyProtected = scriptEditorCheckbox(
      `script-editor-battle-ally-protected-${index}`, seat.protected,
      path(`battle/allies/${index}/protected`));
    allyProtected.className = "script-editor-ally-protected";
    row.appendChild(allyProtected);
    row.appendChild(scriptEditorEl("span", "dim", "受保护"));
    const remove = scriptEditorButton("", "删", "ghost");
    remove.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      (ed.draft.battle.allies || []).splice(index, 1);
      scriptEditorRender();
    });
    row.appendChild(remove);
    allies.appendChild(row);
  });
  body.appendChild(allies);
  const addAlly = scriptEditorButton("btn-script-editor-ally-add", "加友方", "ghost");
  addAlly.addEventListener("click", () => {
    ed.draft = scriptEditorCollect("rooms", ed.draft);
    const template = (scriptEditorOptions("templates")[0] || {}).value || null;
    ed.draft.battle.allies = [...(ed.draft.battle.allies || []),
      { role: "ally", template, protected: false, boss: false }];
    scriptEditorRender();
  });
  body.appendChild(scriptEditorRow(addAlly));

  // 敌方：固定座位数组，或按档抽（`draw`）。
  body.appendChild(scriptEditorEl("h3", "", "敌方座位"));
  if (Array.isArray(battle.enemies)) {
    const rows = scriptEditorEl("div", "script-editor-seats");
    battle.enemies.forEach((seat, index) => {
      const row = scriptEditorEl("div", "script-editor-enemy-row");
      const enemySelect = scriptEditorSelect(
        `script-editor-battle-enemy-template-${index}`,
        scriptEditorOptions("templates"), seat.template,
        path(`battle/enemies/${index}/template`));
      enemySelect.className = "script-editor-enemy-template";
      row.appendChild(enemySelect);
      const enemyBoss = scriptEditorCheckbox(
        `script-editor-battle-enemy-boss-${index}`, seat.boss,
        path(`battle/enemies/${index}/boss`));
      enemyBoss.className = "script-editor-enemy-boss";
      row.appendChild(enemyBoss);
      row.appendChild(scriptEditorEl("span", "dim", "Boss"));
      const remove = scriptEditorButton("", "删", "ghost");
      remove.addEventListener("click", () => {
        ed.draft = scriptEditorCollect("rooms", ed.draft);
        (ed.draft.battle.enemies || []).splice(index, 1);
        scriptEditorRender();
      });
      row.appendChild(remove);
      rows.appendChild(row);
    });
    body.appendChild(rows);
    const addEnemy = scriptEditorButton("btn-script-editor-enemy-add", "加敌人", "ghost");
    addEnemy.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      const template = (scriptEditorOptions("templates")[0] || {}).value || null;
      ed.draft.battle.enemies = [...(ed.draft.battle.enemies || []),
        { role: "enemy", template, protected: false, boss: false }];
      scriptEditorRender();
    });
    const toDraw = scriptEditorButton("btn-script-editor-enemies-draw", "改成按档抽", "ghost");
    toDraw.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      ed.draft.battle.enemies = { draw: { band: "early", count: [1, 1] } };
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(addEnemy, toDraw));
  } else {
    const draw = battle.enemies && battle.enemies.draw ? battle.enemies.draw : { band: "early", count: [1, 1] };
    body.appendChild(scriptEditorField("档位", scriptEditorInput(
      "script-editor-battle-band", draw.band, { path: path("battle/enemies/draw/band") })));
    body.appendChild(scriptEditorField("数量区间（min / max）", scriptEditorRow(
      scriptEditorInput("script-editor-battle-count-min", (draw.count || [1, 1])[0],
        { number: true, min: 0, path: path("battle/enemies/draw/count/0") }),
      scriptEditorInput("script-editor-battle-count-max", (draw.count || [1, 1])[1],
        { number: true, min: 0, path: path("battle/enemies/draw/count/1") }),
    )));
    const toFixed = scriptEditorButton("btn-script-editor-enemies-fixed", "改成固定座位", "ghost");
    toFixed.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      ed.draft.battle.enemies = [];
      scriptEditorRender();
    });
    body.appendChild(scriptEditorRow(toFixed));
  }

  // 全局技能（房间级引用）
  body.appendChild(scriptEditorEl("h3", "", "副本全局技能 · 房间级引用"));
  const globals = scriptEditorEl("div", "script-editor-globals");
  (battle.global_skills || []).forEach((reference, index) => {
    const row = scriptEditorEl("div", "script-editor-global-row");
    const globalSelect = scriptEditorSelect(
      `script-editor-battle-global-${index}`,
      scriptEditorOptions("global_skills"), reference.skill,
      path(`battle/global_skills/${index}/skill`));
    globalSelect.className = "script-editor-global-select";
    row.appendChild(globalSelect);
    const remove = scriptEditorButton("", "删", "ghost");
    remove.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("rooms", ed.draft);
      (ed.draft.battle.global_skills || []).splice(index, 1);
      scriptEditorRender();
    });
    row.appendChild(remove);
    globals.appendChild(row);
  });
  body.appendChild(globals);
  const addGlobal = scriptEditorButton("btn-script-editor-global-add", "加全局技能", "ghost");
  addGlobal.addEventListener("click", () => {
    ed.draft = scriptEditorCollect("rooms", ed.draft);
    const skill = (scriptEditorOptions("global_skills")[0] || {}).value;
    if (skill) {
      ed.draft.battle.global_skills = [...(ed.draft.battle.global_skills || []),
        { skill, scale: null }];
    }
    scriptEditorRender();
  });
  body.appendChild(scriptEditorRow(addGlobal));
}

/* -- 敌人模板表单：initial_skills（0~4）与 random{pool,count} 并列 ------------- */

function scriptEditorFillTemplateForm(body, draft) {
  const path = (suffix) => scriptEditorFieldPath("templates", draft.id, suffix);
  body.appendChild(scriptEditorField("名称", scriptEditorInput(
    "script-editor-field-name", draft.name, { path: path("name") })));
  body.appendChild(scriptEditorField("档位", scriptEditorInput(
    "script-editor-field-band", draft.band, { path: path("band") })));
  /* script-batch-2 票 01 §B：敌人模板的势力 / 性别 / 初始护甲。
   * 三个都**可选**：空档 = 模型里的 None / 0（与"没写"同义），内置剧本因此一个字节都不动。
   * 势力中文表复用 `lobby.js:KINGDOM_LABELS`（全仓唯一一份）；性别只有男女两档，
   * "未知"落 `null` 而不是第三个枚举值。 */
  body.appendChild(scriptEditorField("势力（雌雄双股剑 / 离间 / 结姻 / 肉林 / 同势力技能读它）",
    scriptEditorSelect(
      "script-editor-field-kingdom",
      [{ value: "", label: "（未知）" }, ...Object.keys(KINGDOM_LABELS)
        .map((key) => ({ value: key, label: KINGDOM_LABELS[key] }))],
      draft.kingdom || "", path("kingdom"))));
  body.appendChild(scriptEditorField("性别", scriptEditorSelect(
    "script-editor-field-gender",
    [
      { value: "", label: "（未知）" },
      { value: "male", label: "男" },
      { value: "female", label: "女" },
    ],
    draft.gender || "", path("gender"))));
  body.appendChild(scriptEditorField("初始护甲（0 ~ 5）", scriptEditorInput(
    "script-editor-field-armor", draft.armor || 0,
    { number: true, min: 0, max: 5, path: path("armor") })));
  body.appendChild(scriptEditorField("体力", scriptEditorInput(
    "script-editor-field-hp", draft.hp, { number: true, min: 1, path: path("hp") })));
  body.appendChild(scriptEditorField("体力上限", scriptEditorInput(
    "script-editor-field-hp_max", draft.hp_max, { number: true, min: 1, path: path("hp_max") })));

  // M7 票 01：初始技能 = 0~4 条、去重；已加的行走「中文名 · 拥有者」，`data-skill` 留给浮层。
  body.appendChild(scriptEditorField(
    "initial_skills（0~4 条；固定技能，不进随机抽取）",
    scriptEditorSkillList("templates", "templates:initial_skills")));
  body.appendChild(scriptEditorSkillPicker(
    "templates", "templates:initial_skills", "加一条初始技能（检索中文名 / 拥有者 / id）"));

  // random{pool, count} 与 initial_skills 并列展示（票 05 UI-5）。
  const random = draft.random || { pool: "", count: [0, 0] };
  const count = random.count || [0, 0];
  body.appendChild(scriptEditorField("random.pool（引用选择器）", scriptEditorSelect(
    "script-editor-field-random-pool", scriptEditorOptions("skill_pools"),
    random.pool, path("random/pool"))));
  body.appendChild(scriptEditorField("random.count（min / max；[0, 0] = 固定对手）", scriptEditorRow(
    scriptEditorInput("script-editor-field-random-min", count[0],
      { number: true, min: 0, path: path("random/count/0") }),
    scriptEditorInput("script-editor-field-random-max", count[1],
      { number: true, min: 0, path: path("random/count/1") }),
  )));
  const hint = scriptEditorEl("p", "script-editor-random-hint dim");
  hint.id = "script-editor-random-hint";
  hint.textContent = Number(count[0]) === 0 && Number(count[1]) === 0
    ? "固定对手：count = [0, 0]（随机池为空的模板 = 固定对手，不抽随机技能）。"
    : `随机：从随机池按 count 抽 ${count[0]}–${count[1]} 条（无放回）。`;
  body.appendChild(hint);

  const reward = draft.reward || {};
  for (const field of ["coins", "pick1", "pick2", "pick3"]) {
    body.appendChild(scriptEditorField(`奖励 ${field}`, scriptEditorInput(
      `script-editor-field-reward-${field}`, reward[field] || 0,
      { number: true, min: 0, path: path(`reward/${field}`) })));
  }
}

/* -- `Requirement` 的唯一编辑器（边条件 / 事件选项 / 事件级前置条件共用） ------------ */

/** 一个 `Requirement` 的六个控件：`flags` / `not_flags`（逗号分隔）+ 四个下限（空 = 不设）。
 *
 * **只有这一份**：边列表的「设条件」、事件选项行、事件表单的「前置条件」都铺它，收集也走
 * 同一个 `scriptEditorCollectRequirement`。`id` = 控件 id 前缀，`path` = 实体字段路径
 * （校验面板按它定位）；边行仍带 `script-editor-edge-flags` / `-not-flags` 类名（烟测按
 * 类名读这两个控件）。
 *
 * `minFields: false` = 只铺标签条件（边的那一支：``available_next`` 只读 ``flags`` /
 * ``not_flags``，铺四个下限等于给作者一个不生效的开关）。
 */
function scriptEditorRequirementEditor(base, options) {
  const requires = base || {};
  const spec = options || {};
  const id = spec.id || "script-editor-requires";
  const pathOf = (field) => (spec.path ? `${spec.path}/${field}` : "");
  const box = scriptEditorEl("div", "script-editor-requirement");
  const flags = scriptEditorInput(
    `${id}-flags`, (requires.flags || []).join(","), { path: pathOf("flags") });
  if (spec.flagsClass) flags.className = spec.flagsClass;
  const notFlags = scriptEditorInput(
    `${id}-not_flags`, (requires.not_flags || []).join(","), { path: pathOf("not_flags") });
  if (spec.notFlagsClass) notFlags.className = spec.notFlagsClass;
  box.appendChild(scriptEditorRow(
    scriptEditorEl("span", "dim", "需要"), flags,
    scriptEditorEl("span", "dim", "不要"), notFlags));
  if (spec.minFields === false) return box;
  for (const field of SCRIPT_EDITOR_REQUIREMENT_FIELDS) {
    const value = requires[field] === undefined || requires[field] === null
      ? "" : requires[field];
    box.appendChild(scriptEditorField(
      `${SCRIPT_EDITOR_REQUIREMENT_LABELS[field]}（空 = 不设）`,
      scriptEditorInput(`${id}-${field}`, value, {
        number: true, min: 0, path: pathOf(field),
      })));
  }
  return box;
}

/** 按控件 id 前缀收集一个 `Requirement`（与 `scriptEditorRequirementEditor` 一一对应）。
 *
 * 四个下限留空 ⇒ **不写这个键**（`Requirement` 的序列化也只写设了的阈值）；`flags` /
 * `not_flags` 恒是数组（边 / 选项的既有落盘形状）。整条空不在这里判——事件级
 * `requires` 是 `Requirement | None`，由调用方把"六空"落成 `null`。
 *
 * 表单没铺某一档（边的 `minFields: false`）时，草稿里已有的该档**原样保留**：保存边不会
 * 把作者手写的阈值悄悄删掉。
 */
function scriptEditorCollectRequirement(id, base) {
  const existing = base && typeof base === "object" ? base : {};
  const requires = {
    flags: scriptEditorList(scriptEditorValue(`${id}-flags`)),
    not_flags: scriptEditorList(scriptEditorValue(`${id}-not_flags`)),
  };
  for (const field of SCRIPT_EDITOR_REQUIREMENT_FIELDS) {
    const control = $(`${id}-${field}`);
    if (!control) {
      if (existing[field] !== undefined && existing[field] !== null) {
        requires[field] = existing[field];
      }
      continue;
    }
    const raw = String(control.value === undefined ? "" : control.value).trim();
    const amount = Number(raw);
    if (raw === "" || !Number.isFinite(amount)) continue;
    requires[field] = Math.max(0, Math.round(amount));
  }
  return requires;
}

/** 六个字段都空 ⇒ 无条件（事件级 `requires` 落 `null`，与 `when` 的"空 = 无条件"同一口径）。 */
function scriptEditorRequirementIsEmpty(requires) {
  if (!requires) return true;
  if ((requires.flags || []).length || (requires.not_flags || []).length) return false;
  return SCRIPT_EDITOR_REQUIREMENT_FIELDS.every(
    (field) => requires[field] === undefined || requires[field] === null);
}

/** 事件列范围提示（M8 票 29）：`columns.max` + 当前大节列数 ⇒ 「后面还剩 N 列」。
 *
 * 只显示、**不改数据**（`columns` 仍原样进收集结果）；没有列范围 / 没有可参照的大节时
 * 给更弱的一句。`remaining = cols - 1 - max`：max = cols − 3 正是"后面还剩 2 列"。
 */
function scriptEditorEventColumnHint(columns) {
  const hint = scriptEditorEl("p", "dim");
  hint.id = "script-editor-event-columns-hint";
  if (!columns) {
    hint.textContent = "列范围：不限列（事件池按当前列直接过滤）。";
    return hint;
  }
  const layer = scriptEditorLayer();
  const script = scriptEditorScript();
  const fallback = script && (script.layers || [])[0];
  const cols = Number((layer && layer.grid && layer.grid.cols)
    || (fallback && fallback.grid && fallback.grid.cols) || 0);
  if (!cols) {
    hint.textContent = `列范围 [${columns.min}, ${columns.max}]`
      + "（选一个大节后显示后面还剩几列）。";
    return hint;
  }
  const remaining = Math.max(0, cols - 1 - Number(columns.max));
  hint.textContent = `列范围 [${columns.min}, ${columns.max}]：后面还剩 ${remaining} 列`
    + `（本大节共 ${cols} 列，含当前列）。`;
  return hint;
}

/* -- 奖惩列表（M8 票 31；事件选项与票 35 的标签触发器**共用这一份**） ----------------
 *
 * 一组奖惩的**宿主坐标**收成一个对象（`scriptEditorEffectHost`）：容器 / 控件的 id 槽位、
 * 实体表名（重铺 / 收集走同一个 `scriptEditorCollect`）、效果数组在实体里的字段路径前缀、
 * 行内红字的主语、close_node 的参照（事件对象；标签规则没有 ⇒ `null`）。
 * 票 35 的标签触发器因此**复用**这一套渲染 / 收集 / 增删移，不另写第二套。
 */

/** 一条奖惩在 `SCRIPT_EDITOR_EFFECT_KINDS` 里的那一行（未知种类 ⇒ `null`）。 */
function scriptEditorEffectKindRow(kind) {
  return SCRIPT_EDITOR_EFFECT_KINDS.find((row) => row.value === kind) || null;
}

/** 切到某个种类的缺省草稿：只带这个种类的字段（旧种类字段一概不带）。 */
function scriptEditorEffectDefault(kind) {
  const row = scriptEditorEffectKindRow(kind);
  return row ? scriptEditorCopy(row.default) : { kind: String(kind || "") };
}

/** 一组奖惩列表的宿主坐标（唯一构造点；事件选项 / 标签触发器各传自己的那几样）。 */
function scriptEditorEffectHost(spec) {
  const host = spec || {};
  return {
    kind: String(host.kind || "events"),
    slot: String(host.slot === undefined || host.slot === null ? "" : host.slot),
    prefix: String(host.prefix || ""),
    owner: String(host.owner || "这一条"),
    fieldPath: typeof host.fieldPath === "function" ? host.fieldPath : () => "",
    effectsOf: typeof host.effectsOf === "function" ? host.effectsOf : () => [],
    detail: host.detail === undefined ? null : host.detail,
  };
}

/** 宿主里某条效果的某格字段路径（`data-field-path`；校验面板按它定位）。 */
function scriptEditorEffectFieldPath(host, effectIndex, key) {
  const tail = `${host.prefix}/${effectIndex}${key ? `/${key}` : ""}`;
  return host.fieldPath(tail);
}

/** 一个控件的 id（同一表单里多组 / 多条效果不撞：槽位 + 效果下标 + 键名）。 */
function scriptEditorEffectControlId(host, effectIndex, key) {
  return `script-editor-effect-field-${host.slot}-${effectIndex}-${key}`;
}

/** `close_node` 的参照列：事件是库级实体、没有锚点节点，故取它可能触发的**最右列**
 *  （`columns.max`）；目标必须严格大于它，这样无论事件在哪一列触发都满足结算侧的
 *  「同大节、列号更大」。没有 `columns` ⇒ 参照 0（从入口列往后挑）。
 */
function scriptEditorCloseNodeReference(event) {
  const columns = (event || {}).columns;
  const max = Number(columns && columns.max);
  return Number.isFinite(max) ? Math.max(0, Math.round(max)) : 0;
}

/** `close_node` 的候选：**当前大节**里列号 > 参照列的节点。 */
function scriptEditorCloseNodeCandidates(event) {
  const layer = scriptEditorLayer();
  const reference = scriptEditorCloseNodeReference(event);
  return ((layer && layer.nodes) || []).filter((node) => Number(node.col) > reference);
}

/** 没有合法目标时的那句原因（空选择器旁边必须写出来）。
 *
 * `owner` 是这一组奖惩的主语（事件 / 标签规则）：两者都是**库级实体**、没有锚点节点，
 * 故参照列都取"它可能触发的最右列"——事件读 `columns.max`，标签规则没有 `columns` ⇒ 0。
 */
function scriptEditorCloseNodeHint(detail, owner) {
  const layer = scriptEditorLayer();
  if (!layer) {
    return "还没有选中的大节：先选一个大节，才有「本大节、列号更大」的节点可选。";
  }
  const reference = scriptEditorCloseNodeReference(detail);
  return `本大节没有列号更大的节点（${owner || "事件"}的列参照 = ${reference}）：`
    + "close_node 只许同一大节、列号更大，保存会被判红。";
}

/** 无参效果 / 没有合法目标时的提示行（与行内红字分开：提示不是错误）。 */
function scriptEditorEffectHint(text, extraClass) {
  const hint = scriptEditorEl(
    "p", `script-editor-effect-hint dim${extraClass ? ` ${extraClass}` : ""}`, text);
  return hint;
}

/** 技能单选选择器（`grant_skill`）：与既有技能选择器同一套检索（中文名 / 拥有者 / id），
 *  但这里只留**一条**——点结果就换当前值，不再往列表里加。
 *
 *  当前值住包装节点的 `data-effect-skill-id`（收集口读它）；点结果只改这一处 DOM 与文案，
 *  不重铺表单 ⇒ 作者已经打的别的字段不会被重绘吞掉。
 */
function scriptEditorEffectSkillPicker(effect, host, effectIndex, fieldPath, label) {
  const wrap = scriptEditorEl("div", "script-editor-effect-field script-editor-effect-skill");
  const skill = String((effect || {}).skill || "");
  wrap.setAttribute("data-effect-skill-id", skill);
  if (label) wrap.appendChild(scriptEditorEl("span", "dim", label));
  const current = scriptEditorEl("div", "script-editor-effect-skill-current",
    skill ? `当前：${scriptEditorSkillLabel(skill)}` : "当前：（未选）");
  if (fieldPath) current.setAttribute("data-field-path", fieldPath);
  wrap.appendChild(current);
  const catalog = scriptEditorSkillCatalog();
  if (!catalog) {
    wrap.appendChild(scriptEditorEffectHint(
      `${scriptEditorState().catalogError || "技能目录未加载"}（选择器已禁用，刷新后重试）。`,
      "script-editor-effect-unavailable"));
    return wrap;
  }
  const input = scriptEditorInput(
    scriptEditorEffectControlId(host, effectIndex, "skill-search"), "", {});
  input.type = "search";
  input.className = "script-editor-effect-skill-search";
  input.setAttribute("placeholder", "技能名 / 拥有者 / id（至少一个字）");
  input.addEventListener("input", () => {
    scriptEditorEffectSkillResultsRender(wrap, input.value);
  });
  wrap.appendChild(input);
  const results = scriptEditorEl("div", "script-editor-effect-skill-results");
  wrap.appendChild(results);
  scriptEditorEffectSkillResultsRender(wrap, "");
  return wrap;
}

/** 技能单选结果列表：空串不列；最多 `SCRIPT_EDITOR_SKILL_RESULT_LIMIT` 条。 */
function scriptEditorEffectSkillResultsRender(wrap, query) {
  const results = scriptEditorByClass(wrap, "script-editor-effect-skill-results")[0];
  if (!results) return null;
  const current = scriptEditorByClass(wrap, "script-editor-effect-skill-current")[0];
  results.innerHTML = "";
  const text = String(query || "").trim();
  if (!text) {
    results.appendChild(scriptEditorEffectHint("输入技能名 / 拥有者 / id 检索（空串不列）。"));
    return null;
  }
  const rows = scriptEditorSkillMatches(text);
  if (!rows.length) {
    results.appendChild(scriptEditorEffectHint(`没有匹配「${text}」的技能。`));
    return null;
  }
  const shown = rows.slice(0, SCRIPT_EDITOR_SKILL_RESULT_LIMIT);
  for (const row of shown) {
    const button = scriptEditorEl("button", "script-editor-effect-skill-result");
    button.type = "button";
    button.setAttribute("data-skill", String(row.id));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-name",
      String(row.name || row.id)));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-owner",
      ` · ${row.owner || ""}`));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-id", ` ${row.id}`));
    button.addEventListener("click", () => {
      wrap.setAttribute("data-effect-skill-id", String(row.id));
      if (current) current.textContent = `当前：${scriptEditorSkillLabel(row.id)}`;
      results.innerHTML = "";
    });
    results.appendChild(button);
  }
  if (rows.length > shown.length) {
    results.appendChild(scriptEditorEffectHint(
      `还有 ${rows.length - shown.length} 条，再输几个字。`));
  }
  return null;
}

/** 多选技能列表的已加条目：按**行序**读回 id（同一 id 的重复条目各占一行，不去重）。
 *
 *  DOM 是这一格草稿值的唯一落点（与单选选择器 `data-effect-skill-id` 同姿态）：行上带
 *  `data-skill`，添加 / 删除只重铺列表，不重铺整张表单 ⇒ 作者已经打的别的字段不会被吞掉。
 */
function scriptEditorEffectSkillIds(wrap) {
  const box = scriptEditorByClass(wrap, "script-editor-effect-skill-rows")[0];
  if (!box) return [];
  return scriptEditorByClass(box, "script-editor-effect-skill-row")
    .map((row) => String(row.getAttribute("data-skill") || ""))
    .filter(Boolean);
}

/** 多选技能列表重铺：每行「中文名 · 拥有者」+ 重复时行尾 `×N` + 行尾「删」。
 *
 *  `×N` 与技能池（`scriptEditorSkillListRender`）同一套写法：重复 id **按条数各占一行**，
 *  不静默去重。空列表写一句「空 = 不追加技能。」，不画假行。
 */
function scriptEditorEffectSkillRowsRender(wrap, ids) {
  const box = scriptEditorByClass(wrap, "script-editor-effect-skill-rows")[0];
  if (!box) return;
  const skills = (ids || scriptEditorEffectSkillIds(wrap)).map(String);
  const counts = {};
  for (const skillId of skills) counts[skillId] = (counts[skillId] || 0) + 1;
  box.innerHTML = "";
  if (!skills.length) {
    box.appendChild(scriptEditorEl(
      "p", "script-editor-skill-hint", "空 = 不追加技能。"));
    return;
  }
  for (const [index, skillId] of skills.entries()) {
    const row = scriptEditorEl(
      "div", "script-editor-skill-row script-editor-effect-skill-row");
    row.setAttribute("data-skill", skillId);
    row.appendChild(scriptEditorEl("span", "script-editor-skill-label",
      scriptEditorSkillLabel(skillId)));
    if (counts[skillId] > 1) {
      row.appendChild(scriptEditorEl("span", "script-editor-skill-count", `×${counts[skillId]}`));
    }
    const remove = scriptEditorButton("", "删", "ghost");
    remove.className = "ghost script-editor-effect-skill-remove";
    remove.addEventListener("click", () => scriptEditorEffectSkillRemove(wrap, index));
    row.appendChild(remove);
    box.appendChild(row);
  }
}

/** 左键一条结果 = **追加**一条（允许重复：同一 id 每条各占一行，与技能池同一套）。 */
function scriptEditorEffectSkillAdd(wrap, skillId) {
  const id = String(skillId || "");
  if (!id) return false;
  const skills = scriptEditorEffectSkillIds(wrap);
  skills.push(id);
  scriptEditorEffectSkillRowsRender(wrap, skills);
  return true;
}

/** 删一条 = 只删这一条（同一 id 的重复条目也只少一个；列表就地重铺）。 */
function scriptEditorEffectSkillRemove(wrap, index) {
  const skills = scriptEditorEffectSkillIds(wrap);
  if (!Number.isInteger(index) || index < 0 || index >= skills.length) return false;
  skills.splice(index, 1);
  scriptEditorEffectSkillRowsRender(wrap, skills);
  return true;
}

/** 多选技能的结果列表：空串不列；最多 `SCRIPT_EDITOR_SKILL_RESULT_LIMIT` 条 +「还有 N 条」。
 *
 *  点一条就追加进列表（检索串原样留着、焦点回检索框 ⇒ 可以连着点同一个结果两次）。
 */
function scriptEditorEffectSkillListResultsRender(wrap, query) {
  const results = scriptEditorByClass(wrap, "script-editor-effect-skills-results")[0];
  if (!results) return null;
  results.innerHTML = "";
  const text = String(query || "").trim();
  if (!text) {
    results.appendChild(scriptEditorEffectHint("输入技能名 / 拥有者 / id 检索（空串不列）。"));
    return null;
  }
  const rows = scriptEditorSkillMatches(text);
  if (!rows.length) {
    results.appendChild(scriptEditorEffectHint(`没有匹配「${text}」的技能。`));
    return null;
  }
  const shown = rows.slice(0, SCRIPT_EDITOR_SKILL_RESULT_LIMIT);
  for (const row of shown) {
    const button = scriptEditorEl(
      "button", "script-editor-skill-result script-editor-effect-skill-result");
    button.type = "button";
    button.setAttribute("data-skill", String(row.id));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-name",
      String(row.name || row.id)));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-owner",
      ` · ${row.owner || ""}`));
    button.appendChild(scriptEditorEl("span", "script-editor-skill-id", ` ${row.id}`));
    button.addEventListener("click", () => {
      scriptEditorEffectSkillAdd(wrap, String(row.id));
      const search = scriptEditorByClass(wrap, "script-editor-effect-skills-search")[0];
      scriptEditorEffectSkillListResultsRender(wrap, search ? search.value : "");
      if (search) search.focus();
    });
    results.appendChild(button);
  }
  if (rows.length > shown.length) {
    results.appendChild(scriptEditorEffectHint(
      `还有 ${rows.length - shown.length} 条，再输几个字。`));
  }
  return null;
}

/** 多选技能选择器（`upgrade_troop.skills`）：与技能池 / `grant_skill` **同一套检索**
 *  （中文名 / 拥有者 / id），但这里是一个**可空的追加列表**——左键加入、行尾删、允许重复。
 *
 *  已加列表与检索框都住这个包装节点：收集口按行读 `data-skill`（顺序 = 数组序），
 *  作者看到的每一项都按中文名显示（目录缺失时退回 id，不编名字）。
 */
function scriptEditorEffectSkillList(effect, host, effectIndex, field, fieldPath) {
  const wrap = scriptEditorEl("div", "script-editor-effect-field script-editor-effect-skills");
  wrap.classList.add("script-editor-effect-control");
  wrap.setAttribute("data-effect-field", field.key);
  wrap.setAttribute("data-field-path", fieldPath);
  wrap.appendChild(scriptEditorEl("span", "dim", field.label));
  wrap.appendChild(scriptEditorEl(
    "div", "script-editor-skills script-editor-effect-skill-rows"));
  scriptEditorEffectSkillRowsRender(wrap, ((effect || {})[field.key] || []).map(String));
  const catalog = scriptEditorSkillCatalog();
  if (!catalog) {
    wrap.appendChild(scriptEditorEffectHint(
      `${scriptEditorState().catalogError || "技能目录未加载"}（选择器已禁用，刷新后重试）。`,
      "script-editor-effect-unavailable"));
    return wrap;
  }
  const input = scriptEditorInput(
    scriptEditorEffectControlId(host, effectIndex, field.key), "", {});
  input.type = "search";
  input.className = "script-editor-skill-search script-editor-effect-skills-search";
  input.setAttribute("placeholder", "技能名 / 拥有者 / id（至少一个字）");
  input.addEventListener("input", () => {
    scriptEditorEffectSkillListResultsRender(wrap, input.value);
  });
  wrap.appendChild(input);
  wrap.appendChild(scriptEditorEl(
    "div", "script-editor-skill-results script-editor-effect-skills-results"));
  scriptEditorEffectSkillListResultsRender(wrap, "");
  wrap.appendChild(scriptEditorEffectHint(
    "点一条结果加入；行尾「删」只删那一条（同一 id 可重复加入，按条数各占一行）。"));
  return wrap;
}

/** 数字字段的客户端值域（与服务端数据门是**同一个数**）：越界在收集时判红，不静默截断。
 *
 *  兵数量 `delta`：−3 ~ 3（且非零）；「X 选一」的 `count`：1 ~ 10
 *  （服务端 `PICK_SKILL_COUNT_MAX`）。其余数字字段没有上下限——负数是合法的（铜钱 / 士气）。
 */
function scriptEditorEffectNumberBounds(kind, key) {
  if (kind === "troop_count" && key === "delta") return { min: -3, max: 3 };
  if ((kind === "pick_skill" || kind === "random_tag") && key === "count") {
    return { min: 1, max: 10 };
  }
  if (kind === "set_bagua_slot" && key === "count") return { min: 1, max: 20 };
  return { min: -9999, max: null };
}

/** `grant_relic` 的控件（M8 票 33）：先选**形态**（指定 / 随机），再按形态铺字段。
 *
 *  - 指定：价值表里 6 条遗物的下拉（印显示名，与新建 `grant_relic` 的缺省一致）；
 *  - 随机：一句说明（服务端从未拥有的里抽；全已拥有 ⇒ 按既有折价折成铜钱），**不铺**下拉。
 *
 *  形态不是草稿字段：它住 DOM 的 `data-effect-field="form"`，判别只看 `relic` 有没有值
 *  （`null` = 随机）。切形态 = 收下当前输入再重铺表单——另一形态那份随之清掉（与
 *  `global_skills` 的 scale / grant 切换同一条写法）。
 */
function scriptEditorEffectRelicControl(field, effect, host, effectIndex, fieldPath) {
  const wrap = scriptEditorEl("div", "script-editor-effect-field");
  wrap.appendChild(scriptEditorEl("span", "dim", field.label));
  const random = (effect || {}).relic === null;
  const form = scriptEditorSelect(
    scriptEditorEffectControlId(host, effectIndex, "form"),
    SCRIPT_EDITOR_RELIC_FORMS,
    random ? "random" : "specific",
  );
  form.classList.add("script-editor-effect-control");
  form.setAttribute("data-effect-field", "form");
  form.addEventListener("change", () => {
    const ed = scriptEditorState();
    if (ed.draft) ed.draft = scriptEditorCollect(host.kind, ed.draft);
    scriptEditorRender();
  });
  wrap.appendChild(form);
  if (random) {
    wrap.appendChild(scriptEditorEffectHint(
      "随机：从未拥有的遗物里抽一件（全部已拥有 ⇒ 按既有折价折成铜钱）。"));
    return wrap;
  }
  const relics = scriptEditorRelicCatalog();
  const options = (relics || []).map((row) => ({ value: row.id, label: row.name }));
  const control = scriptEditorSelect(
    scriptEditorEffectControlId(host, effectIndex, "relic"),
    options,
    (effect || {}).relic,
    fieldPath,
  );
  control.classList.add("script-editor-effect-control");
  control.setAttribute("data-effect-field", "relic");
  control.disabled = !relics;
  wrap.appendChild(control);
  if (!relics) {
    wrap.appendChild(scriptEditorEffectHint(
      `${scriptEditorState().relicError || "遗物目录未加载"}（选择器已禁用，刷新后重试）。`,
      "script-editor-effect-unavailable"));
  }
  return wrap;
}

/** 一条奖惩的一个字段控件：`type` 决定控件与收集读法（表里只写键名与文案）。 */
function scriptEditorEffectFieldControl(field, effect, host, effectIndex) {
  const id = scriptEditorEffectControlId(host, effectIndex, field.key);
  const fieldPath = scriptEditorEffectFieldPath(host, effectIndex, field.key);
  const wrap = scriptEditorEl("div", "script-editor-effect-field");
  const tagControl = (node) => {
    node.classList.add("script-editor-effect-control");
    node.setAttribute("data-effect-field", field.key);
    return node;
  };
  if (field.type === "skill") {
    return scriptEditorEffectSkillPicker(effect, host, effectIndex, fieldPath, field.label);
  }
  if (field.type === "skills") {
    return scriptEditorEffectSkillList(effect, host, effectIndex, field, fieldPath);
  }
  if (field.type === "relic") {
    return scriptEditorEffectRelicControl(field, effect, host, effectIndex, fieldPath);
  }
  wrap.appendChild(scriptEditorEl("span", "dim", field.label));
  let control = null;
  if (field.type === "number") {
    const value = (effect || {})[field.key];
    const bounds = scriptEditorEffectNumberBounds(effect.kind, field.key);
    control = scriptEditorInput(id, value === undefined || value === null ? "" : value, {
      number: true, min: bounds.min, path: fieldPath,
    });
    if (bounds.max !== null) control.max = String(bounds.max);
  } else if (field.type === "flags") {
    const value = ((effect || {})[field.key] || []).join(",");
    control = scriptEditorInput(id, value, { path: fieldPath });
  } else if (field.type === "choice") {
    control = scriptEditorSelect(id, field.choices || [], (effect || {})[field.key], fieldPath);
  } else if (field.type === "node") {
    const options = scriptEditorCloseNodeCandidates(host.detail).map((node) => ({
      value: node.id,
      label: `${node.id}（列 ${node.col} · ${scriptEditorRoomInfo(node.room).name}）`,
    }));
    control = scriptEditorSelect(id, options, (effect || {})[field.key], fieldPath);
  } else if (field.type === "battle") {
    const options = scriptEditorOptions("rooms", {
      skip: (room) => room.kind !== "battle",
      label: scriptEditorRoomOptionLabel,
    });
    control = scriptEditorSelect(id, options, (effect || {})[field.key], fieldPath);
  } else if (field.type === "pool") {
    // script-batch-2 票 02：具名技能池（库里的 `skill_pools` 表）；空选项 = 学习池。
    const options = [{ value: "", label: "（学习池：价值表启用的武将技 − 已拥有）" }].concat(
      scriptEditorOptions("skill_pools"),
    );
    control = scriptEditorSelect(id, options, (effect || {})[field.key], fieldPath);
  } else {
    control = scriptEditorInput(id, "", { path: fieldPath });
  }
  wrap.appendChild(tagControl(control));
  return wrap;
}

/** 一条奖惩的一行：种类下拉 + 该种类的字段 + 行内红字 + 上移 / 下移 / 删。 */
function scriptEditorEffectRow(host, effectIndex, effect) {
  const row = scriptEditorEl("div", "script-editor-effect");
  row.setAttribute("data-effect-index", String(effectIndex));
  const kindSelect = document.createElement("select");
  kindSelect.id = `script-editor-effect-kind-${host.slot}-${effectIndex}`;
  kindSelect.className = "script-editor-effect-kind";
  kindSelect.setAttribute(
    "data-field-path", scriptEditorEffectFieldPath(host, effectIndex, "kind"));
  scriptEditorSelectOptions(
    kindSelect,
    SCRIPT_EDITOR_EFFECT_KINDS.map((entry) => ({ value: entry.value, label: entry.label })),
    (effect || {}).kind,
  );
  kindSelect.addEventListener("change", () => {
    scriptEditorEffectChangeKind(host, effectIndex, kindSelect.value);
  });
  row.appendChild(kindSelect);

  const spec = scriptEditorEffectKindRow((effect || {}).kind);
  if (!spec) {
    row.classList.add("script-editor-effect-unknown");
    row.appendChild(scriptEditorEffectHint(
      `未知种类「${String((effect || {}).kind || "")}」：不是 ${SCRIPT_EDITOR_EFFECT_KINDS.length}`
        + " 种效果之一，保存会被判红（这一条原样保留）。",
      "script-editor-effect-error"));
  } else {
    for (const field of spec.fields) {
      row.appendChild(scriptEditorEffectFieldControl(field, effect, host, effectIndex));
    }
    if (spec.hint) row.appendChild(scriptEditorEffectHint(spec.hint));
    if (spec.fields.some((field) => field.type === "node")) {
      const options = scriptEditorCloseNodeCandidates(host.detail);
      if (!options.length) {
        row.appendChild(scriptEditorEffectHint(
          scriptEditorCloseNodeHint(host.detail, host.owner)));
      }
    }
    if (spec.value === "upgrade_troop") {
      row.appendChild(scriptEditorEffectHint(
        "四个增量至少填一个（全空 = 数据错误，加载器会判 upgrade_troop_empty）。"));
    }
  }
  const error = scriptEditorEl("p", "script-editor-effect-error");
  row.appendChild(error);

  const up = scriptEditorButton(
    `script-editor-effect-up-${host.slot}-${effectIndex}`, "↑", "ghost");
  up.title = "上移（顺序 = 执行顺序）";
  up.addEventListener("click", () => scriptEditorEffectMove(host, effectIndex, -1));
  const down = scriptEditorButton(
    `script-editor-effect-down-${host.slot}-${effectIndex}`, "↓", "ghost");
  down.title = "下移（顺序 = 执行顺序）";
  down.addEventListener("click", () => scriptEditorEffectMove(host, effectIndex, 1));
  const remove = scriptEditorButton(
    `script-editor-effect-remove-${host.slot}-${effectIndex}`, "删", "ghost");
  remove.addEventListener("click", () => scriptEditorEffectRemove(host, effectIndex));
  row.appendChild(scriptEditorRow(up, down, remove));
  return row;
}

/** 一组奖惩列表：按草稿顺序铺出来（顺序 = 执行顺序），末尾一颗「加一条奖惩」。 */
function scriptEditorEffectList(host, effects) {
  const box = scriptEditorEl("div", "script-editor-effects");
  box.id = `script-editor-effects-${host.slot}`;
  box.setAttribute("data-option-index", host.slot);
  box.appendChild(scriptEditorEl("span", "dim", "奖惩（按顺序执行）"));
  const list = effects || [];
  for (const [effectIndex, effect] of list.entries()) {
    box.appendChild(scriptEditorEffectRow(host, effectIndex, effect));
  }
  if (!list.length) {
    box.appendChild(scriptEditorEffectHint("还没有奖惩：点下面那颗「加一条奖惩」。"));
  }
  const add = scriptEditorButton(
    `script-editor-effect-add-${host.slot}`, "加一条奖惩", "ghost");
  add.addEventListener("click", () => scriptEditorEffectAdd(host));
  box.appendChild(scriptEditorRow(add));
  return box;
}

/** 从草稿里取这一组奖惩数组（宿主坐标的唯一读法；缺容器 / 缺条目 ⇒ `[]`）。 */
function scriptEditorEffectDraftList(host, draft) {
  const list = host.effectsOf(draft || {});
  return Array.isArray(list) ? list : [];
}

/** 加一条：缺省种类 = 表里第一条（铜钱），随后由种类下拉换。 */
function scriptEditorEffectAdd(host) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect(host.kind, ed.draft);
  const effects = host.effectsOf(ed.draft);
  if (!Array.isArray(effects)) return null;
  effects.push(scriptEditorEffectDefault(SCRIPT_EDITOR_EFFECT_KINDS[0].value));
  scriptEditorRender();
  return ed.draft;
}

/** 换种类：旧种类的字段一概不带（模型 `extra="forbid"`）。 */
function scriptEditorEffectChangeKind(host, effectIndex, kind) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect(host.kind, ed.draft);
  const effects = scriptEditorEffectDraftList(host, ed.draft);
  if (effectIndex < 0 || effectIndex >= effects.length) return null;
  effects[effectIndex] = scriptEditorEffectDefault(kind);
  scriptEditorRender();
  return ed.draft;
}

/** 删一条。 */
function scriptEditorEffectRemove(host, effectIndex) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect(host.kind, ed.draft);
  const effects = scriptEditorEffectDraftList(host, ed.draft);
  if (effectIndex < 0 || effectIndex >= effects.length) return null;
  effects.splice(effectIndex, 1);
  scriptEditorRender();
  return ed.draft;
}

/** 上移（delta = −1）/ 下移（delta = +1）；到头不动。 */
function scriptEditorEffectMove(host, effectIndex, delta) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect(host.kind, ed.draft);
  const effects = scriptEditorEffectDraftList(host, ed.draft);
  const target = effectIndex + delta;
  if (target < 0 || target >= effects.length) return null;
  [effects[effectIndex], effects[target]] = [effects[target], effects[effectIndex]];
  scriptEditorRender();
  return ed.draft;
}

/** 行内红字：收集时把这一条的问题写到行尾（未知种类的那句已在铺表单时写上）。 */
function scriptEditorEffectSetError(row, message) {
  if (!row) return;
  const node = scriptEditorByClass(row, "script-editor-effect-error")[0];
  if (node) node.textContent = message || "";
  row.classList.toggle("is-invalid", Boolean(message));
}

/** 一行表单 → 一条 `EventEffect`（键名与模型逐字段同名；未知种类原样保留 + 判红）。 */
function scriptEditorEffectFromRow(row, base, host, effectIndex) {
  const ed = scriptEditorState();
  const kindSelect = scriptEditorByClass(row, "script-editor-effect-kind")[0];
  const kind = kindSelect ? String(kindSelect.value) : String((base || {}).kind || "");
  const spec = scriptEditorEffectKindRow(kind);
  if (!spec) {
    const message = `${host.owner} 的第 ${effectIndex + 1} 条奖惩：`
      + `未知种类「${kind}」（不在 ${SCRIPT_EDITOR_EFFECT_KINDS.length} 种效果里；保存会被判红）`;
    ed.effectErrors.push(message);
    scriptEditorEffectSetError(
      row,
      `未知种类「${kind}」：不是 ${SCRIPT_EDITOR_EFFECT_KINDS.length} 种之一，保存会被判红。`);
    return scriptEditorCopy(base || { kind });
  }
  const controlOf = (key) => scriptEditorWalk(row, [])
    .find((node) => node.getAttribute("data-effect-field") === key) || null;
  const effect = { kind, ...scriptEditorCopy(spec.fixed || {}) };
  let problems = [];
  for (const field of spec.fields) {
    if (field.type === "skill") {
      const holder = scriptEditorByClass(row, "script-editor-effect-skill")[0];
      effect.skill = holder ? String(holder.getAttribute("data-effect-skill-id") || "") : "";
      continue;
    }
    if (field.type === "skills") {
      // 多选技能列表：行序 = 数组序；重复 id 原样保留（判红归加载器，编辑口不去重）。
      const holder = scriptEditorByClass(row, "script-editor-effect-skills")[0];
      effect[field.key] = holder
        ? scriptEditorEffectSkillIds(holder)
        : scriptEditorCopy(((base || {})[field.key] || []).map(String));
      continue;
    }
    if (field.type === "relic") {
      // 票 33：形态住 `data-effect-field="form"`；随机 ⇒ `relic` 写成 null（另一份清掉），
      // 指定 ⇒ 走下面的下拉读数。
      const formControl = controlOf("form");
      const form = formControl ? String(formControl.value) : "specific";
      if (form === "random") {
        effect.relic = null;
        continue;
      }
    }
    const control = controlOf(field.key);
    const raw = control ? String(control.value === undefined ? "" : control.value).trim() : "";
    if (field.type === "number") {
      const amount = raw === "" ? null : Number(raw);
      const value = amount === null || !Number.isFinite(amount) ? null : Math.round(amount);
      if (field.key === "delta" && kind === "troop_count") {
        if (value === null || value === 0 || Math.abs(value) > 3) {
          problems.push(
            `兵数量增减必须是 −3 ~ 3 之间的非零整数（实得 ${raw === "" ? "空" : raw}）`);
          effect.delta = value === null ? 0 : value;
        } else {
          effect.delta = value;
        }
      } else if (field.key === "count" && kind === "set_bagua_slot") {
        // 票 02：槽数 1 ~ 20（与服务端 `BAGUA_SLOT_COUNT_MAX` 同一个数）。
        if (value === null || value < 1 || value > 20) {
          problems.push(`兵法槽槽数必须是 1 ~ 20 的整数（实得 ${raw === "" ? "空" : raw}）`);
          effect.count = value === null ? 0 : value;
        } else {
          effect.count = value;
        }
      } else if (field.key === "count" && (kind === "pick_skill" || kind === "random_tag")) {
        // 票 33 / 票 35：「X 选一」与「随机标签」的 X 都是 1 ~ 10 的整数（与服务端数据门
        // 同一个值域）。坏值原样留在草稿里（空 / 非数字记 0）⇒ 保存那一下还会再判红一次，
        // 不会被"修好"。
        if (value === null || value < 1 || value > 10) {
          const which = kind === "pick_skill" ? "「X 选一」的 X" : "「随机标签」的 X";
          problems.push(`${which} 必须是 1 ~ 10 的整数（实得 ${raw === "" ? "空" : raw}）`);
          effect.count = value === null ? 0 : value;
        } else {
          effect.count = value;
        }
      } else if (field.optional) {
        if (value !== null) effect[field.key] = value;
      } else {
        effect[field.key] = value === null ? 0 : value;
      }
    } else if (field.type === "flags") {
      effect[field.key] = scriptEditorList(raw);
    } else {
      effect[field.key] = control ? String(control.value === undefined ? "" : control.value) : "";
    }
  }
  if (kind === "pick_skill") {
    // 两个新字段都可选：空串 = 没设（模型 `extra="forbid"` 只认字段名，空串不是合法值）。
    if (!effect.pool) delete effect.pool;
    if (!effect.rarity) delete effect.rarity;
  }
  if (kind === "upgrade_troop") {
    const hasNumber = ["d_hp_max", "d_armor", "d_start_hand"]
      .some((key) => Object.prototype.hasOwnProperty.call(effect, key));
    if (!hasNumber && !(effect.skills || []).length) {
      problems.push("升级兵至少要填一个增量（体力上限 / 护甲 / 起手 / 技能），全空是数据错误");
    }
  }
  if (problems.length) {
    const message = `${host.owner} 的第 ${effectIndex + 1} 条奖惩：` + problems.join("；");
    ed.effectErrors.push(message);
    scriptEditorEffectSetError(row, problems.join("；"));
  } else {
    scriptEditorEffectSetError(row, "");
  }
  return effect;
}

/** 一组奖惩 → `EventEffect[]`：**行序即结果顺序**（顺序 = 执行顺序）。
 *
 * 表单没铺这一组（理论上只在尚未渲染时）⇒ 原样退回草稿里的列表，不像素地清空。
 */
function scriptEditorCollectEffects(host, base) {
  const box = $(`script-editor-effects-${host.slot}`);
  if (!box) return scriptEditorCopy(base || []);
  const rows = scriptEditorByClass(box, "script-editor-effect");
  return rows.map((row, effectIndex) =>
    scriptEditorEffectFromRow(row, (base || [])[effectIndex], host, effectIndex));
}

/** 事件表单里某个选项的奖惩「宿主」（票 31 的原始调用点；与标签触发器同一个构造函数）。 */
function scriptEditorEventOptionHost(optionIndex, event, path) {
  return scriptEditorEffectHost({
    kind: "events",
    slot: String(optionIndex),
    prefix: `options/${optionIndex}/effects`,
    owner: `选项 ${optionIndex + 1}`,
    fieldPath: path,
    detail: event,
    effectsOf: (draft) => (((draft || {}).options || [])[optionIndex] || {}).effects,
  });
}

/** 事件表单的「奖惩」一节挂到某个选项行上（表单收集时按 `#script-editor-effects-<i>` 读回）。 */
function scriptEditorFillEventOptionEffects(optionIndex, option, event, path) {
  return scriptEditorEffectList(
    scriptEditorEventOptionHost(optionIndex, event, path), (option || {}).effects);
}

/* -- 房间的两份奖惩（script-batch-2 票 01 §C / ADR-042） -------------------------------
 *
 * 房间（**所有**房间种类，不只战斗房）可以挂两份**无条件纯效果列表**：``on_clear`` =
 * 完成时（战斗房 = 胜利后），``on_fail`` = 战斗房战败时。控件**不另写一套**——与事件选项 /
 * 标签触发器同一个 `scriptEditorEffectHost` + `scriptEditorEffectList`，所以"加一条 / 删这条 /
 * 换种类 / 上下移"的行为与那两处逐字节一致。
 *
 * `slot` 带 `room-` 前缀：同屏两组（完成时 / 失败时）各有一组控件 id，不撞。
 */

/** 房间某一组奖惩的宿主：`slot = "on_clear" | "on_fail"`。 */
function scriptEditorRoomEffectsHost(slot, path) {
  return scriptEditorEffectHost({
    kind: "rooms",
    slot: `room-${slot}`,
    prefix: slot,
    owner: slot === "on_clear" ? "完成时奖惩" : "失败时奖惩",
    fieldPath: path,
    // 房间是**库级实体**、没有锚点节点：close_node 的参照列按 0 算（与标签规则同一条口径）。
    detail: null,
    effectsOf: (draft) => (draft || {})[slot],
  });
}

/** 一个房间的两组奖惩（表单铺在"Boss 房"之后、种类载荷之前：所有房间种类都看得到）。 */
function scriptEditorFillRoomEffects(body, draft, path) {
  const battleRoom = draft.kind === "story" || draft.kind === "elite";
  body.appendChild(scriptEditorEl("h3", "",
    "完成时奖惩（on_clear：房间完成时按顺序执行；战斗房 = 胜利后）"));
  body.appendChild(scriptEditorEffectList(
    scriptEditorRoomEffectsHost("on_clear", path("on_clear")), draft.on_clear || []));
  body.appendChild(scriptEditorEl("h3", "",
    battleRoom
      ? "失败时奖惩（on_fail：战斗战败时按顺序执行；战败也关节点）"
      : "失败时奖惩（on_fail：只有剧情战 / 精英战会战败——这个房间写了只算提醒）"));
  const fail = scriptEditorEffectList(
    scriptEditorRoomEffectsHost("on_fail", path("on_fail")), draft.on_fail || []);
  // 非战斗房**置灰**（票面口径）：值照样读得回来，收集口不清空作者已经写的字。
  if (!battleRoom) scriptEditorDisableTree(fail);
  body.appendChild(fail);
}

/* -- 标签规则表单（M8 票 35 / ADR-037）：tag / name / text + 触发列表 -----------------
 *
 * 一条触发器 = 房间种类 `on` + 条件 `requires`（**同一套** `Requirement` 编辑器）+
 * 效果列表（**票 31 的奖惩编辑器**，同一个 `scriptEditorEffectHost`）+ `consume` 勾选。
 * 触发列表可增删、可上下移：**顺序 = 数组顺序 = 进节点时的判定顺序**（ADR-037），
 * 不是另存一份 order 字段。
 */

/** 一条新建触发器的缺省值（房间种类取最常写的商店；空条件；一条效果都没有）。 */
function scriptEditorTriggerDefault() {
  return { on: "shop", requires: null, effects: [], consume: false };
}

/** 一个触发器的奖惩「宿主」：与事件选项**同一个**构造函数 / 同一套 DOM 类名。 */
function scriptEditorTagTriggerHost(triggerIndex, path) {
  return scriptEditorEffectHost({
    kind: "tag_rules",
    slot: `trigger-${triggerIndex}`,
    prefix: `triggers/${triggerIndex}/effects`,
    owner: `触发器 ${triggerIndex + 1}`,
    fieldPath: path,
    // 标签规则是库级实体、没有锚点节点：close_node 的参照列按 0 算（与事件没有 `columns`
    // 时同一条口径），空选择器旁边由 `scriptEditorCloseNodeHint` 印出理由。
    detail: null,
    effectsOf: (holder) => (((holder || {}).triggers || [])[triggerIndex] || {}).effects,
  });
}

/** 一条触发器的一行：房间种类 / 条件 / 效果列表 / 消耗勾选 + 上移 / 下移 / 删。 */
function scriptEditorTriggerRow(trigger, index, path) {
  const row = scriptEditorEl("div", "script-editor-trigger");
  row.setAttribute("data-trigger-index", String(index));
  row.appendChild(scriptEditorField(
    "房间种类 on（进入这种房间时判；按顺序逐条判）",
    scriptEditorSelect(
      `script-editor-trigger-${index}-on`,
      SCRIPT_EDITOR_TAG_ROOM_KINDS,
      trigger.on,
      path(`triggers/${index}/on`),
    )));
  row.appendChild(scriptEditorEl("h4", "", "条件 requires（空 = 无条件；与边 / 事件同一份）"));
  row.appendChild(scriptEditorRequirementEditor(trigger.requires, {
    id: `script-editor-trigger-${index}-requires`,
    path: path(`triggers/${index}/requires`),
  }));
  // 效果列表：票 31 的那一套（同一组 DOM 类名 / 同一个收集口），不另写第二套。
  row.appendChild(scriptEditorEffectList(
    scriptEditorTagTriggerHost(index, path), trigger.effects || []));
  row.appendChild(scriptEditorField(
    "触发后消耗这个标签（consume：兑现后把它从已获得标签里移除）",
    scriptEditorCheckbox(
      `script-editor-trigger-${index}-consume`,
      trigger.consume,
      path(`triggers/${index}/consume`),
    )));
  const up = scriptEditorButton(`script-editor-trigger-up-${index}`, "↑", "ghost");
  up.title = "上移（顺序 = 触发顺序）";
  up.addEventListener("click", () => scriptEditorTriggerMove(index, -1));
  const down = scriptEditorButton(`script-editor-trigger-down-${index}`, "↓", "ghost");
  down.title = "下移（顺序 = 触发顺序）";
  down.addEventListener("click", () => scriptEditorTriggerMove(index, 1));
  const remove = scriptEditorButton(`script-editor-trigger-remove-${index}`, "删", "ghost");
  remove.addEventListener("click", () => scriptEditorTriggerRemove(index));
  row.appendChild(scriptEditorRow(up, down, remove));
  return row;
}

/** 标签规则表单：tag / name / text + 触发列表（末尾一颗「加一条触发器」）。 */
function scriptEditorFillTagRuleForm(body, draft) {
  const path = (suffix) => scriptEditorFieldPath("tag_rules", draft.id, suffix);
  body.appendChild(scriptEditorField("名称", scriptEditorInput(
    "script-editor-field-name", draft.name, { path: path("name") })));
  body.appendChild(scriptEditorField(
    "tag（它监视的 run.flags 标签 id；Requirement.flags 引用同一个字符串）",
    scriptEditorInput("script-editor-field-tag", draft.tag, { path: path("tag") })));
  body.appendChild(scriptEditorField(
    "悬停说明 text（整备面 / 角色详情页悬停时显示）",
    scriptEditorInput("script-editor-field-text", draft.text, { path: path("text") })));
  body.appendChild(scriptEditorEl("h3", "",
    "触发器（进入节点时按顺序逐条判：on 命中 + requires 成立才兑现）"));
  if (!Array.isArray(draft.triggers)) draft.triggers = [];
  const box = scriptEditorEl("div", "script-editor-triggers");
  box.id = "script-editor-triggers";
  for (const [index, trigger] of draft.triggers.entries()) {
    box.appendChild(scriptEditorTriggerRow(trigger || {}, index, path));
  }
  if (!draft.triggers.length) {
    box.appendChild(scriptEditorEl("p", "dim",
      "还没有触发器（加载器要求至少一条：空表 = 一条永不触发的规则）。"));
  }
  body.appendChild(box);
  const add = scriptEditorButton("btn-script-editor-trigger-add", "加一条触发器", "ghost");
  add.addEventListener("click", () => scriptEditorTriggerAdd());
  body.appendChild(scriptEditorRow(add));
  body.appendChild(scriptEditorEl("p", "dim",
    "顺序 = 触发顺序（数组顺序）：前面的先兑现。consume = 兑现后移除这个标签"
      + "（「债券-未使用 → 已使用」那两跳靠它）。"));
}

/** 加一条触发器（先把表单收进草稿，再加、再重铺）。 */
function scriptEditorTriggerAdd() {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect("tag_rules", ed.draft);
  if (!Array.isArray(ed.draft.triggers)) ed.draft.triggers = [];
  ed.draft.triggers.push(scriptEditorTriggerDefault());
  scriptEditorRender();
  return ed.draft;
}

/** 删一条触发器。 */
function scriptEditorTriggerRemove(index) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect("tag_rules", ed.draft);
  if (index < 0 || index >= (ed.draft.triggers || []).length) return null;
  ed.draft.triggers.splice(index, 1);
  scriptEditorRender();
  return ed.draft;
}

/** 触发器上移（delta = −1）/ 下移（delta = +1）；到头不动。 */
function scriptEditorTriggerMove(index, delta) {
  const ed = scriptEditorState();
  if (!ed.draft) return null;
  ed.draft = scriptEditorCollect("tag_rules", ed.draft);
  const triggers = ed.draft.triggers || [];
  const target = index + delta;
  if (target < 0 || target >= triggers.length) return null;
  [triggers[index], triggers[target]] = [triggers[target], triggers[index]];
  scriptEditorRender();
  return ed.draft;
}

/* -- 事件表单：文本 + 选项（条件 + 每题一组奖惩） ------------------------------ */

function scriptEditorFillEventForm(body, draft) {
  const ed = scriptEditorState();
  const path = (suffix) => scriptEditorFieldPath("events", draft.id, suffix);
  body.appendChild(scriptEditorField("名称", scriptEditorInput(
    "script-editor-field-name", draft.name, { path: path("name") })));
  body.appendChild(scriptEditorField("正文", scriptEditorInput(
    "script-editor-field-text", draft.text, { path: path("text") })));
  // 事件级前置条件（M8 票 29）：不满足时**事件池抽不到它**（`columns` 只能限列）。
  body.appendChild(scriptEditorEl("h3", "",
    "前置条件 requires（不满足时事件池抽不到它；空 = 无条件）"));
  body.appendChild(scriptEditorRequirementEditor(draft.requires, {
    id: "script-editor-field-requires",
    path: path("requires"),
  }));
  body.appendChild(scriptEditorEventColumnHint(draft.columns));
  const box = scriptEditorEl("div", "script-editor-options");
  (draft.options || []).forEach((option, index) => {
    const row = scriptEditorEl("div", "script-editor-option-row");
    row.appendChild(scriptEditorInput(`script-editor-option-text-${index}`, option.text, {
      path: path(`options/${index}/text`),
    }));
    // 选项条件与边条件 / 事件前置条件**同一套**编辑器（六个字段全显示）。
    row.appendChild(scriptEditorRequirementEditor(option.requires, {
      id: `script-editor-option-${index}`,
      path: path(`options/${index}/requires`),
    }));
    const remove = scriptEditorButton("", "删", "ghost");
    remove.addEventListener("click", () => {
      ed.draft = scriptEditorCollect("events", ed.draft);
      (ed.draft.options || []).splice(index, 1);
      scriptEditorRender();
    });
    row.appendChild(remove);
    // 每个选项一组奖惩（M8 票 31）：顺序 = 执行顺序；空列表也铺一颗「加一条奖惩」。
    row.appendChild(scriptEditorFillEventOptionEffects(index, option, draft, path));
    box.appendChild(row);
  });
  body.appendChild(box);
  const add = scriptEditorButton("btn-script-editor-option-add", "加一个选项", "ghost");
  add.addEventListener("click", () => {
    ed.draft = scriptEditorCollect("events", ed.draft);
    (ed.draft.options || []).push({ text: "", requires: { flags: [], not_flags: [] }, effects: [] });
    scriptEditorRender();
  });
  body.appendChild(scriptEditorRow(add));
}

/* -- 重命名表单（改 id 会一起改写引用点；名字可以单独改） --------------------- */

function scriptEditorRenameForm() {
  const ed = scriptEditorState();
  const entity = scriptEditorSelectedEntity();
  const box = scriptEditorEl("div", "script-editor-form-body");
  box.setAttribute("data-kind", ed.kind);
  box.setAttribute("data-mode", "rename");
  if (!entity) return box;
  box.appendChild(scriptEditorField("新 id（稳定引用名；引用点一起改写）", scriptEditorInput(
    "script-editor-rename-id", entity.id, {})));
  if (ed.kind !== "nodes") {
    box.appendChild(scriptEditorField("显示名", scriptEditorInput(
      "script-editor-rename-name", entity.name || "", {})));
  }
  const confirm = scriptEditorButton("btn-script-editor-rename-confirm", "确认重命名", "primary");
  confirm.addEventListener("click", () => scriptEditorRenameConfirm());
  const cancel = scriptEditorButton("btn-script-editor-rename-cancel", "取消", "ghost");
  cancel.addEventListener("click", () => scriptEditorCancel());
  box.appendChild(scriptEditorRow(confirm, cancel));
  box.appendChild(scriptEditorEl("p", "dim",
    "改 id = 改稳定身份：服务端会把全部引用点（节点 → 房间、座位 → 模板、事件池 → 事件…）"
      + "一起改写，断链数为 0。只改显示名就留 id 不变。"));
  return box;
}

/* ------------------------------------------------------------ 动作 */

/** 收下 `GET /api/script-library` 之后，按 kind 选择一行（链上 / 大节页共用）。 */
function scriptEditorOpenKind(kind) {
  const ed = scriptEditorState();
  ed.kind = sListHasKind(kind) ? kind : "scripts";
  ed.mode = null;
  ed.draft = null;
  // 换表 = 离开「网格空格子点出来的新建房间」这条路（待建节点位置随之作废）。
  ed.pendingNode = null;
  ed.selected = ed.kind === "scripts" ? ed.scriptId : null;
  ed.hint = "";
  scriptEditorRender();
  return ed.kind;
}

function scriptEditorChoose(kind, id) {
  const ed = scriptEditorState();
  ed.kind = sListHasKind(kind) ? kind : ed.kind;
  ed.selected = id || null;
  ed.mode = null;
  ed.draft = null;
  ed.pendingNode = null;
  if (kind === "layers") ed.layerId = id;
  if (kind === "scripts") {
    const script = scriptEditorEntity("scripts", id);
    ed.scriptId = id;
    ed.layerId = script && (script.layers || [])[0] ? script.layers[0].id : null;
  }
  ed.hint = "";
  scriptEditorRender();
  return ed.selected;
}

function scriptEditorEdit() {
  const ed = scriptEditorState();
  const entity = scriptEditorSelectedEntity();
  if (!entity) return null;
  ed.draft = scriptEditorCopy(entity);
  ed.mode = "edit";
  ed.pendingNode = null;
  // 表单住「详情」页签（票 07）：点「编辑」就把人带过去，页签不许把表单挡在看不见的地方。
  ed.tab = "detail";
  ed.hint = "";
  scriptEditorRender();
  return ed.draft;
}

function scriptEditorNew() {
  const ed = scriptEditorState();
  if (!ed.library) return null;
  if (ed.kind === "nodes" && !scriptEditorLayer()) {
    ed.error = "新建节点前先选一个剧本大节。";
    scriptEditorRender();
    return null;
  }
  ed.mode = "new";
  ed.selected = null;
  ed.pendingNode = null;
  ed.draft = scriptEditorDefaultDraft(ed.kind);
  // 票 21：id 自动生成（`<前缀>.<最小空号>`），作者不用记；表单里仍可改。
  ed.duplicate = null;
  if (ed.draft && !String(ed.draft.id || "").trim()) {
    ed.draft.id = scriptEditorNextId(ed.kind);
  }
  // 新建表单也住「详情」页签（票 07）：从「大节」/「校验」点新建也看得见输入框。
  ed.tab = "detail";
  ed.hint = "";
  scriptEditorRender();
  return ed.draft;
}

/** 网格**空格子**点一下（M8 票 23；用户 2026-12-01 第三轮验收）：「房间模板本身没有行/列，
 * 可以被放到任何一个节点中。编辑节点房间时，需要能够选择已有房间模板」。
 *
 * 所以空格的默认入口是**建节点**（不是直接造房间）：`row` / `col` 预填那一格、id 自动、
 * 房间下拉列全部可挂节点的已有模板（默认第一条）。保存只落节点——房间模板本来就在库里。
 * 「这一格还没有房间？新建一个房间」那颗键才切到票 22 的两步路径
 * （`scriptEditorSwitchToNewRoom` → `scriptEditorNewRoomAt`）。
 */
function scriptEditorNewNodeAt(row, col) {
  const ed = scriptEditorState();
  if (!ed.library) return null;
  if (!scriptEditorLayer()) {
    ed.error = "新建节点前先选一个剧本大节。";
    scriptEditorRender();
    return null;
  }
  const clamp = (value) => Math.max(0, Math.round(Number(value) || 0));
  const position = { row: clamp(row), col: clamp(col) };
  ed.kind = "nodes";
  ed.mode = "new";
  ed.selected = null;
  ed.duplicate = null;
  // 待建位置**不**住 `ed.pendingNode`：节点的行列就是它自己的字段（`row` / `col`）。
  // 只有切到房间表单时才把这一格搬进 `ed.pendingNode`（票 22 的两次 POST 需要它）。
  ed.pendingNode = null;
  ed.draft = scriptEditorDefaultDraft("nodes");
  ed.draft.row = position.row;
  ed.draft.col = position.col;
  if (!String(ed.draft.id || "").trim()) ed.draft.id = scriptEditorNextId("nodes");
  // 表单住「详情」页签（与 `scriptEditorNew` 同一条纪律）：点网格要能立刻看到输入框。
  ed.tab = "detail";
  ed.error = "";
  ed.hint = `第 ${position.row + 1} 行第 ${position.col + 1} 列还是空的：`
    + "选一条已有房间放上去（只建节点），或点下面那颗键新建一个房间。";
  scriptEditorRender();
  return ed.draft;
}

/** 节点表单里的出口（M8 票 23）：这一格还没有房间 ⇒ 切到「新建房间」表单、位置沿用这一格。
 *
 * 先把节点表单里**改过的行列**收进草稿（作者可能在节点表单里挪过），再把那一格交给票 22 的
 * `scriptEditorNewRoomAt`：它记进 `ed.pendingNode`，保存时先落房间、再落指向它的节点。
 */
function scriptEditorSwitchToNewRoom() {
  const ed = scriptEditorState();
  if (!ed.draft || ed.kind !== "nodes") return null;
  const node = scriptEditorCollect("nodes", ed.draft);
  return scriptEditorNewRoomAt(node.row, node.col);
}

/** 网格空格的「新建房间」入口（M8 票 22；现在是节点表单里的那颗键走到这里）。
 *
 * 位置记在**本地态** `ed.pendingNode`（不是点击时反查 DOM 猜）：表单里铺成一行
 * 「将放在 第 X 行 / 第 Y 列」+ 两个可改的数字输入；保存时先落房间（`scriptEditorSave` 那条
 * POST），成功后再落一个指向它的节点（`scriptEditorCreatePendingNode`）。
 */
function scriptEditorNewRoomAt(row, col) {
  const ed = scriptEditorState();
  if (!ed.library) return null;
  const clamp = (value) => Math.max(0, Math.round(Number(value) || 0));
  const position = { row: clamp(row), col: clamp(col) };
  ed.pendingNode = position;
  ed.kind = "rooms";
  ed.mode = "new";
  ed.selected = null;
  ed.duplicate = null;
  ed.draft = scriptEditorDefaultDraft("rooms");
  if (ed.draft && !String(ed.draft.id || "").trim()) {
    ed.draft.id = scriptEditorNextId("rooms");
  }
  // 表单住「详情」页签（与 `scriptEditorNew` 同一条纪律）：点网格要能立刻看到输入框。
  ed.tab = "detail";
  ed.error = "";
  ed.hint = `第 ${position.row + 1} 行第 ${position.col + 1} 列还是空的：填个房间名保存，`
    + "房间和节点一起建。";
  scriptEditorRender();
  return ed.draft;
}

function scriptEditorCancel() {
  const ed = scriptEditorState();
  ed.mode = null;
  ed.draft = null;
  ed.pendingNode = null;
  ed.hint = "";
  scriptEditorRender();
  return null;
}

/** 新建 / 编辑的保存：一条 POST / PUT，回包即落盘后的整库（写完之后不必再 GET）。
 *
 * 票 21：**新建**时同一张表里已有同名实体 ⇒ 先弹站内确认条（`ed.duplicate`），这一下**不发
 * 请求**；`confirmed` 为真 = 作者点了「继续创建」，照发（确认与保存走同一条 POST 口，不另写
 * 一份请求路径）。同名不判红：确认之后照常保存。改 / 删既有实体不问。
 *
 * 票 22：从**网格空格子**点出来的「新建房间」还带一个待建节点位置。先把它收进本地态（同名
 * 确认条会重铺表单，不收这一下作者改过的行列就回退成渲染期的旧值），房间 POST 成功之后由
 * `scriptEditorCreatePendingNode` 在**同一次操作**里再落节点。
 */
async function scriptEditorSave(confirmed) {
  const ed = scriptEditorState();
  const kind = ed.kind;
  if (!sListHasKind(kind)) return null;
  const draft = ed.draft;
  if (!draft) return null;
  const entity = scriptEditorCollect(kind, draft);
  // M8 票 31：表单级判红（未知种类 / 兵数量越界）**先于**任何请求——把作者刚填的那份留在
  // 表单上（`ed.draft = entity`），红字点名是哪一条，不发 POST / PUT。
  if ((ed.effectErrors || []).length) {
    ed.draft = entity;
    ed.duplicate = null;
    ed.error = ed.effectErrors.join("；");
    scriptEditorRender();
    return null;
  }
  const creating = ed.mode === "new";
  const pending = creating && kind === "rooms" ? scriptEditorCollectPendingNode() : null;
  if (creating && !String(entity.id || "").trim()) {
    ed.error = "新建必须填 id（自动生成的那个可以改，但不能留空）。";
    scriptEditorRender();
    return null;
  }
  if (creating && !confirmed) {
    const count = scriptEditorSameNameCount(kind, entity.name);
    if (count > 0) {
      // 确认条要盖在**刚打的那份输入**上（重铺表单用 `ed.draft`）：不收就重绘会把作者刚
      // 打的字换成缺省值——「点取消回表单，输入不丢」正是靠这一行。
      ed.draft = entity;
      ed.duplicate = { count, name: String(entity.name || "").trim() };
      ed.error = "";
      ed.hint = "";
      scriptEditorRender();
      return null;
    }
  }
  ed.duplicate = null;
  if (!creating) entity.id = draft.id;
  const path = scriptEditorPath(kind, creating ? "" : entity.id);
  const body = await scriptEditorSend(
    creating ? "POST" : "PUT",
    path,
    { expected_revision: ed.revision, entity },
  );
  if (!body) {
    scriptEditorRender();
    return null;
  }
  const saved = body.entity || entity;
  // 票 22：房间已落盘 ⇒ 同一个动作里接着落节点（节点要引用这个新房间 id）。
  if (pending) return scriptEditorCreatePendingNode(saved, pending);
  ed.selected = saved.id;
  if (kind === "scripts") ed.scriptId = saved.id;
  if (kind === "layers") ed.layerId = saved.id;
  ed.mode = "edit";
  ed.draft = scriptEditorCopy(saved);
  ed.hint = `已保存${SCRIPT_EDITOR_KIND_LABELS[kind]}「${saved.name || saved.id}」。`
    + scriptEditorWarningNote();
  scriptEditorRender();
  return body;
}

/** 房间已落盘 ⇒ **同一次操作**里再落一个节点（M8 票 22；`{id: 自动, row, col, room: 新房间}`）。
 *
 * 两条 POST 的先后是判据：节点引用刚建的房间 id，故房间那条先发，这里用它回包里那个
 * `revision`。节点失败时房间**保留**（不回滚一条已经落盘的房间），红字照票面写
 * 「房间已建（<id>），节点没建上：<原因>」，并把作者带回那条房间（选中 + 编辑态）——
 * 原因来自服务端回包（`scriptEditorSend` 已经把它放进 `ed.error`），不静默吞掉。
 */
async function scriptEditorCreatePendingNode(room, position) {
  const ed = scriptEditorState();
  const node = {
    id: scriptEditorNextId("nodes"),
    row: Math.max(0, Math.round(Number(position.row) || 0)),
    col: Math.max(0, Math.round(Number(position.col) || 0)),
    room: String((room && room.id) || ""),
  };
  ed.pendingNode = null;
  const body = await scriptEditorSend("POST", scriptEditorPath("nodes"), {
    expected_revision: ed.revision,
    entity: node,
  });
  if (!body) {
    const reason = ed.error || "服务端没有给出原因";
    ed.kind = "rooms";
    ed.selected = room.id;
    ed.mode = "edit";
    ed.draft = scriptEditorCopy(room);
    ed.error = `房间已建（${room.id}），节点没建上：${reason}`;
    ed.hint = `房间「${room.name || room.id}」已经建好了；节点没建上，`
      + "可以到「节点」页签手动补一个。";
    scriptEditorRender();
    return null;
  }
  const saved = body.entity || node;
  ed.kind = "nodes";
  ed.selected = saved.id;
  ed.mode = null;
  ed.draft = null;
  ed.hint = `房间「${room.name || room.id}」与节点「${saved.id}」一起建好了：`
    + `第 ${Number(saved.row) + 1} 行第 ${Number(saved.col) + 1} 列。`;
  scriptEditorRender();
  return body;
}

/* -- 同名确认条的两个出口（票 21）：继续 = 带确认再走一遍保存；取消 = 回表单，输入不丢 --- */

/** 点「继续创建」：把这次确认带进**同一条**保存口（不另写一份 POST）。 */
async function scriptEditorConfirmDuplicate() {
  const ed = scriptEditorState();
  if (!ed.duplicate) return null;
  return scriptEditorSave(true);
}

/** 点「取消」：先把手上的输入收进草稿再重铺表单——作者刚打的字一个都不丢。 */
function scriptEditorCancelDuplicate() {
  const ed = scriptEditorState();
  if (!ed.duplicate) return ed.draft;
  ed.draft = scriptEditorCollect(ed.kind, ed.draft);
  ed.duplicate = null;
  scriptEditorRender();
  return ed.draft;
}

function scriptEditorWarningNote() {
  const ed = scriptEditorState();
  return ed.warnings && ed.warnings.length
    ? `引用点悬空 ${ed.warnings.length} 处（校验面板已标红，运行期会拒绝启动该剧本）。`
    : "";
}

/** 另存为副本：服务端重写 id / 名称（副本与原件互不影响）。 */
async function scriptEditorClone() {
  const ed = scriptEditorState();
  const entity = scriptEditorSelectedEntity();
  if (!entity) return null;
  const body = await scriptEditorSend(
    "POST", `${scriptEditorPath(ed.kind, entity.id)}/clone`,
    { expected_revision: ed.revision },
  );
  if (!body || !body.entity) {
    scriptEditorRender();
    return null;
  }
  const copy = body.entity;
  ed.selected = copy.id;
  if (ed.kind === "layers") ed.layerId = copy.id;
  if (ed.kind === "scripts") {
    ed.scriptId = copy.id;
    ed.layerId = (copy.layers || [])[0] ? copy.layers[0].id : null;
  }
  ed.mode = "edit";
  ed.draft = scriptEditorCopy(copy);
  ed.hint = `已另存为副本「${copy.name || copy.id}」（id = ${copy.id}）。`;
  scriptEditorRender();
  return body;
}

function scriptEditorRename() {
  const ed = scriptEditorState();
  if (!scriptEditorSelectedEntity()) return null;
  ed.mode = "rename";
  ed.hint = "";
  scriptEditorRender();
  return ed.mode;
}

async function scriptEditorRenameConfirm() {
  const ed = scriptEditorState();
  const entity = scriptEditorSelectedEntity();
  if (!entity) return null;
  const newId = scriptEditorValue("script-editor-rename-id").trim();
  if (!newId) {
    ed.error = "重命名必须填新 id。";
    scriptEditorRender();
    return null;
  }
  const payload = { expected_revision: ed.revision, new_id: newId };
  const nameInput = $("script-editor-rename-name");
  if (nameInput) payload.name = String(nameInput.value);
  const body = await scriptEditorSend(
    "POST", `${scriptEditorPath(ed.kind, entity.id)}/rename`, payload);
  if (!body) {
    scriptEditorRender();
    return null;
  }
  const saved = body.entity || { ...entity, id: newId };
  ed.selected = saved.id;
  if (ed.kind === "layers") ed.layerId = saved.id;
  if (ed.kind === "scripts") {
    ed.scriptId = saved.id;
    ed.layerId = (saved.layers || [])[0] ? saved.layers[0].id : null;
  }
  ed.mode = "edit";
  ed.draft = scriptEditorCopy(saved);
  ed.hint = `已重命名「${saved.name || saved.id}」（引用点一起改写）。`;
  scriptEditorRender();
  return body;
}

/** 删除：D30 的两类。共享引用**先查引用点**再问；归属项直接问（连带后果写在正文里）。 */
async function scriptEditorDelete() {
  const ed = scriptEditorState();
  const entity = scriptEditorSelectedEntity();
  if (!entity) return null;
  const owned = SCRIPT_EDITOR_OWNED_KINDS.includes(ed.kind);
  let references = [];
  if (!owned) {
    let body = null;
    try {
      body = await api(`${scriptEditorPath(ed.kind, entity.id)}/references`);
    } catch (error) {
      ed.error = `查引用点失败：${error.message}`;
      scriptEditorRender();
      return null;
    }
    references = (body && body.references) || [];
  }
  scriptEditorConfirmDelete(entity, references, owned);
  return references;
}

function scriptEditorConfirmDelete(entity, references, owned) {
  const ed = scriptEditorState();
  const label = SCRIPT_EDITOR_KIND_LABELS[ed.kind] || ed.kind;
  const name = entity.name || entity.id;
  let text = "";
  if (owned) {
    if (ed.kind === "nodes") {
      const layer = scriptEditorLayer() || { edges: [] };
      const count = (layer.edges || []).filter(
        (edge) => edge.from === entity.id || edge.to === entity.id).length;
      text = `删掉节点「${entity.id}」会连带删掉 ${count} 条连线（入边 / 出边一起，服务端级联删除）。`;
    } else if (ed.kind === "layers") {
      const script = scriptEditorScript() || { name: "", layers: [] };
      text = `删掉大节「${name}」会从《${script.name || script.id}》的 layers 里摘掉它`
        + "（归属级联：节点 / 边随大节一起走，不是先删整个剧本）。";
    } else {
      const script = entity;
      text = `删掉剧本「${name}」会连带删掉它的 ${(script.layers || []).length} 个大节`
        + "（归属级联；不需要先逐个删大节）。";
    }
  } else if (references.length) {
    text = `${label}「${name}」还被这些引用点引用；${SCRIPT_EDITOR_DELETE_WARNING}。`;
  } else {
    text = `${label}「${name}」没有被引用；删除之后不会影响别的实体。`;
  }
  const body = references.map((reference) => {
    const row = scriptEditorEl("div", "script-editor-reference");
    row.setAttribute("data-loc", String(reference.loc || ""));
    row.setAttribute("data-rule-id", String(reference.rule_id || ""));
    row.textContent = `${reference.loc || "（没有 loc）"} · ${reference.rule_id || ""}`
      + `：期望 ${reference.expected || "?"}，实得 ${reference.got || "?"}`;
    return row;
  });
  const destructive = owned ? "删除" : "仍然删除";
  return scriptConfirm({
    kind: "editor-delete",
    dialog: "editor-delete",
    // 删除确认本来就有「取消」（= 什么都不删）：和撞旧档 / 退出确认同一条规则——保留关窗键
    // （票 10 / review 修复 C。只有三选一 / 遗物 / 结算结果这类强制选择面才不画）。
    dismissible: true,
    title: `删除${label}？`,
    text,
    body,
    actions: [
      {
        label: "取消",
        ghost: true,
        run: () => { scriptCloseConfirm(); return null; },
      },
      {
        label: destructive,
        primary: true,
        run: () => scriptEditorDeleteConfirmed(entity),
      },
    ],
  });
}

async function scriptEditorDeleteConfirmed(entity) {
  const ed = scriptEditorState();
  const path = `${scriptEditorPath(ed.kind, entity.id)}`
    + `?expected_revision=${encodeURIComponent(String(ed.revision || ""))}`;
  scriptCloseConfirm();
  const body = await scriptEditorSend("DELETE", path, null);
  if (!body) {
    scriptEditorRender();
    return null;
  }
  const warnings = ed.warnings || [];
  const label = SCRIPT_EDITOR_KIND_LABELS[ed.kind] || ed.kind;
  ed.selected = null;
  ed.mode = null;
  ed.draft = null;
  if (ed.kind === "layers" && ed.layerId === entity.id) {
    const script = scriptEditorScript();
    ed.layerId = script && (script.layers || [])[0] ? script.layers[0].id : null;
  }
  if (ed.kind === "scripts" && ed.scriptId === entity.id) {
    ed.scriptId = (scriptEditorLibrary().scripts || [])[0]
      ? scriptEditorLibrary().scripts[0].id : null;
    ed.layerId = null;
  }
  ed.hint = `已删除${label}「${entity.name || entity.id}」。`
    + (warnings.length
      ? `引用点悬空 ${warnings.length} 处（校验面板已标红，运行期会拒绝启动该剧本）。`
      : "");
  scriptEditorRender();
  return body;
}

/* ------------------------------------------------------ 大节页 / 边 / 网格 */

function scriptEditorRenderTree() {
  const box = $("script-editor-tree");
  if (!box) return null;
  const ed = scriptEditorState();
  const script = ed.kind === "scripts" ? scriptEditorScript() : null;
  box.hidden = !script;
  box.innerHTML = "";
  if (!script) return null;
  for (const [index, layer] of (script.layers || []).entries()) {
    const row = scriptEditorEl("button", "script-editor-tree-layer",
      `大节 ${index + 1}/${(script.layers || []).length} · ${layer.name}（${layer.id}）`);
    row.type = "button";
    row.setAttribute("data-layer-id", layer.id);
    row.addEventListener("click", () => {
      ed.scriptId = script.id;
      ed.layerId = layer.id;
      ed.kind = "layers";
      ed.selected = layer.id;
      ed.mode = null;
      ed.draft = null;
      scriptEditorRender();
    });
    box.appendChild(row);
    for (const node of layer.nodes || []) {
      const room = scriptEditorRoomInfo(node.room);
      const line = scriptEditorEl("div", "script-editor-tree-node",
        `${node.id} · 行 ${node.row} 列 ${node.col} → ${room.name}`);
      line.setAttribute("data-node-id", node.id);
      line.setAttribute("data-room", node.room);
      box.appendChild(line);
    }
  }
  return null;
}

function scriptEditorRenderLayerPage() {
  const panel = $("script-editor-layer");
  if (!panel) return null;
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  // 「大节」页签拥有网格 / 节点 / 连线：页签开着就画（不受左栏选中哪类实体影响）。
  const visible = Boolean(layer)
    && (ed.tab === "layer" || ed.kind === "layers" || ed.kind === "nodes");
  panel.hidden = !visible;
  if (!visible) {
    const graph = $("script-editor-graph");
    if (graph) {
      graph.innerHTML = "";
      graph.style.height = "0px";
    }
    // 两圈轨道跟着网格一起收走（票 01 §A）：否则上一节的按钮还挂在空页上。
    for (const id of ["script-editor-col-track", "script-editor-row-track"]) {
      const track = $(id);
      if (track) track.innerHTML = "";
    }
    return null;
  }
  const script = scriptEditorScript() || {};
  const index = (script.layers || []).findIndex((item) => item.id === layer.id);
  const title = $("script-editor-layer-title");
  if (title) title.textContent = `大节 ${index + 1}/${(script.layers || []).length} · ${layer.name}`;
  const hint = $("script-editor-layer-hint");
  if (hint) {
    hint.textContent = `网格 ${layer.grid.rows}×${layer.grid.cols} · 节点 ${(layer.nodes || []).length}`
      + ` · 连线 ${(layer.edges || []).length}`
      + "（拖节点改坐标；改网格 / 默认问号池 / 画边 / 解除都在这一页）";
  }
  const rowsInput = $("script-editor-grid-rows");
  if (rowsInput) rowsInput.value = String(layer.grid.rows);
  const colsInput = $("script-editor-grid-cols");
  if (colsInput) colsInput.value = String(layer.grid.cols);
  // M8 票 17 / spec §2：大节级**默认**问号池（`Layer.question_pool`）。来源 = 库里的
  // `question_pools` 表；空档 = 不设默认池（这时每个问号房必须自带 `pool` 覆盖，否则加载器
  // 报 `question_pool_missing`）。房间级 `Room.pool` 仍是覆盖，两个下拉互不影响。
  const poolSelect = $("script-editor-layer-question-pool");
  if (poolSelect) {
    scriptEditorSelectOptions(
      poolSelect,
      [{ value: "", label: "（不设默认池）" }, ...scriptEditorOptions("question_pools")],
      layer.question_pool || "",
    );
  }

  const graph = $("script-editor-graph");
  if (!graph) return null;
  const nodes = (layer.nodes || []).map((node) => ({
    id: node.id,
    row: node.row,
    col: node.col,
    room: scriptEditorRoomInfo(node.room),
  }));
  const result = scriptGraphRender(graph, {
    mode: "editor",
    layer: { rows: layer.grid.rows, cols: layer.grid.cols },
    nodes,
    edges: layer.edges || [],
    width: scriptGraphWidth(graph),
    onNodeClick: (node) => scriptEditorChoose("nodes", node.id),
    // M8 票 09：右键两击成边 / 取消连接（spec §1 / 裁定 Q1）。
    onNodeContext: (node) => scriptEditorRightClickNode(node),
  });
  scriptEditorWireGraph(layer, result ? result.layout : null);
  // 两圈轨道的几何读的就是上面这同一个 `layout`（票 01 §A）。
  scriptEditorRenderGridTracks(layer, result ? result.layout : null);
  scriptEditorRenderEdgeControls(layer);
  return result;
}

/** 网格命中格 + 节点拖拽（坐标 → `(row, col)` 的换算在前端；落库由服务端校验）。
 *
 * M8 票 09 追加两件：① 半条边（`ed.edgePick`）的起点节点加 `.edge-pick` 高亮；
 * ② **点空白**取消第一击（容器上的一个监听：命中点不在 `.script-node` 子树里才算空白）。
 */
function scriptEditorWireGraph(layer, layout) {
  const graph = $("script-editor-graph");
  if (!graph || !layout) return null;
  const ed = scriptEditorState();
  const cells = scriptEditorEl("div", "script-editor-cells");
  // 票 22：空格子由**渲染期**标出来（`data-empty-cell="1"`）——点击时不反查 DOM 猜「这格有没有
  // 节点」（节点画在另一层，DOM 顺序不该成为判据）。
  const occupied = new Set(
    (layer.nodes || []).map((node) => `${Number(node.row)},${Number(node.col)}`));
  for (let row = 0; row < layout.rows; row += 1) {
    for (let col = 0; col < layout.cols; col += 1) {
      const cell = scriptEditorEl("div", "script-editor-cell");
      cell.setAttribute("data-row", String(row));
      cell.setAttribute("data-col", String(col));
      if (!occupied.has(`${row},${col}`)) cell.setAttribute("data-empty-cell", "1");
      cell.style.position = "absolute";
      cell.style.left = `${layout.left + col * layout.cellW}px`;
      cell.style.top = `${layout.top + row * layout.cellH}px`;
      cell.style.width = `${layout.cellW}px`;
      cell.style.height = `${layout.cellH}px`;
      cell.addEventListener("dragover", (event) => {
        if (event && event.preventDefault) event.preventDefault();
      });
      cell.addEventListener("drop", async (event) => {
        if (event && event.preventDefault) event.preventDefault();
        await scriptEditorDropNode(row, col);
      });
      cells.appendChild(cell);
    }
  }
  graph.appendChild(cells);
  // 空白 / 空格子的点击（容器上一个监听，事件冒泡上来）：
  // ① 点节点子树 ⇒ 不归这里（节点自己的 click 处理器选中节点）；
  // ② 半条边（`ed.edgePick`）进行中 ⇒ 仍是**取消连线**，不建任何东西（票 09 的边界）；
  // ③ 否则命中 `data-empty-cell` ⇒ 进「新建节点」，行列预填那一格（票 23；票 22 的
  //    「新建房间」退成那张表单里的一个按钮）。
  // 容器节点跨重绘复用 ⇒ 只挂**一次**（用属性当哨兵；每次重绘都挂会攒监听）。
  if (graph.getAttribute("data-edge-blank-wired") !== "1") {
    graph.setAttribute("data-edge-blank-wired", "1");
    graph.addEventListener("click", (event) => {
      const target = event && event.target;
      if (!target || typeof target.closest !== "function") return;
      if (target.closest(".script-node")) return;
      if (ed.edgePick) return scriptEditorCancelEdgePick();
      const cell = target.closest("[data-empty-cell]");
      if (!cell) return null;
      return scriptEditorNewNodeAt(
        Number(cell.getAttribute("data-row")),
        Number(cell.getAttribute("data-col")),
      );
    });
  }
  // 节点本身是拖拽起点；落到别的节点格上也接受（落点由格子的坐标决定）。
  for (const node of (layer.nodes || [])) {
    const cell = scriptEditorByClass(graph, "script-node").find(
      (item) => item.getAttribute("data-node-id") === node.id);
    if (!cell) continue;
    // 第一击的起点：高亮这一格（一根半条边挂着的可视回执）。
    if (ed.edgePick === node.id) {
      cell.classList.add("edge-pick");
      cell.setAttribute("data-edge-pick", "1");
    }
    const button = scriptEditorByClass(cell, "script-node-button")[0];
    if (button) {
      button.setAttribute("draggable", "true");
      button.addEventListener("dragstart", (event) => {
        ed.drag = node.id;
        if (event && event.dataTransfer && event.dataTransfer.setData) {
          event.dataTransfer.setData("text/plain", node.id);
        }
      });
    }
    cell.addEventListener("dragover", (event) => {
      if (event && event.preventDefault) event.preventDefault();
    });
    cell.addEventListener("drop", async (event) => {
      if (event && event.preventDefault) event.preventDefault();
      await scriptEditorDropNode(node.row, node.col);
    });
  }
  return cells;
}

/** 把拖拽中的节点落到 `(row, col)`：一条 PUT 改坐标（节点别的字段原样带回去）。 */
async function scriptEditorDropNode(row, col) {
  const ed = scriptEditorState();
  const nodeId = ed.drag;
  if (!nodeId) return null;
  const layer = scriptEditorLayer();
  if (!layer) return null;
  const node = (layer.nodes || []).find((item) => item.id === nodeId);
  if (!node) return null;
  ed.drag = null;
  if (Number(node.row) === Number(row) && Number(node.col) === Number(col)) return null;
  const entity = { ...scriptEditorCopy(node), row: Number(row), col: Number(col) };
  const body = await scriptEditorSend("PUT", scriptEditorPath("nodes", node.id), {
    expected_revision: ed.revision,
    entity,
  });
  if (body) {
    ed.hint = `节点「${node.id}」挪到第 ${Number(row) + 1} 行第 ${Number(col) + 1} 列。`;
    scriptEditorRender();
  }
  return body;
}

/* -- 行列插删（script-batch-2 票 01 §A / Q4 / Q15 / Q21） -------------------------------
 *
 * 插入 / 删除是**前端整份变换**：一条既有的 `PUT …/layers/<lid>` 把 `grid` 与节点坐标一起
 * 搬走，不新增服务端端点。三条硬口径：
 *
 *   - 边**不动**：`Edge.from/to` 引用节点 id，节点移位后自动跟随；
 *   - 删除**非空**行 / 列一律拒绝（不级联删节点），拒绝文案点名"还有 N 个节点"；
 *   - 列的三处列语义同步：`grid.cols`、节点 `col`、同层 `default_scaling[].from_col`
 *     （入口 `col == 0` / 出口 `col == cols-1` 由 grid 与坐标自己长出来，不另存一份）。
 *
 * `Event.columns` 是库级、跨节共用的列范围，**本轮不动**（Q18）：插删列之后只给一句
 * advisory，让作者去事件页自己核对。
 */

/** 轨道按钮的边长（px）：与 `style.css` 的 `.script-editor-track-button` 同档。 */
const SCRIPT_EDITOR_TRACK_SIZE = 20;

/** 一行 / 一列上各挂了几个节点（删除键的置灰依据与拒绝文案都读它）。 */
function scriptEditorGridOccupancy(layer) {
  const rows = new Map();
  const cols = new Map();
  for (const node of (layer && layer.nodes) || []) {
    const row = Math.max(0, Number(node.row) || 0);
    const col = Math.max(0, Number(node.col) || 0);
    rows.set(row, (rows.get(row) || 0) + 1);
    cols.set(col, (cols.get(col) || 0) + 1);
  }
  return { rows, cols };
}

/** 库里有几条事件写了 `columns`（列号一挪就可能失效的那一批）。 */
function scriptEditorEventColumnsCount() {
  const library = scriptEditorLibrary() || {};
  return (library.events || []).filter((event) => Boolean((event || {}).columns)).length;
}

/** 本节的行 / 列插入或删除（**纯函数**：只读 `layer`，返回新 entity 或拒绝原因）。
 *
 * `spec = {axis: "row" | "col", mode: "insert" | "delete", index}`：
 * 插入时 `index` 是**边界**（`0 ≤ k ≤ 总数`，"插在第 k 条之前"），删除时是要删的那一条
 * （`0 ≤ k < 总数`）。行号 / 列号都自 0 起，与 `Node.row/col` 同一个口径。
 */
function scriptEditorGridShift(layer, spec) {
  const axis = spec && spec.axis === "row" ? "row" : "col";
  const mode = spec && spec.mode === "delete" ? "delete" : "insert";
  const grid = (layer && layer.grid) || {};
  const rows = Math.max(1, Math.round(Number(grid.rows) || 1));
  const cols = Math.max(1, Math.round(Number(grid.cols) || 1));
  const total = axis === "row" ? rows : cols;
  const label = axis === "row" ? "行" : "列";
  const index = Math.round(Number(spec && spec.index));
  const limit = mode === "insert" ? total : total - 1;
  if (!Number.isFinite(index) || index < 0 || index > limit) {
    return {
      ok: false,
      reason: `第 ${index} ${label}不在网格里（这个方向共 ${total} ${label}）`,
    };
  }
  if (mode === "delete") {
    if (total <= 1) {
      return { ok: false, reason: `只剩最后一${label}，删不了（网格至少要留 1 ${label}）` };
    }
    const occupied = ((layer && layer.nodes) || [])
      .filter((node) => (Number(node[axis]) || 0) === index);
    if (occupied.length) {
      return {
        ok: false,
        count: occupied.length,
        reason: `第 ${index + 1} ${label}还有 ${occupied.length} 个节点，请先挪走或删掉`,
      };
    }
  }
  const entity = scriptEditorCopy(layer);
  const nodes = entity.nodes || [];
  let moved = 0;
  for (const node of nodes) {
    const at = Number(node[axis]) || 0;
    if (mode === "insert" ? at >= index : at > index) {
      node[axis] = at + (mode === "insert" ? 1 : -1);
      moved += 1;
    }
  }
  if (axis === "col") {
    for (const scale of entity.default_scaling || []) {
      const from = Number(scale.from_col) || 0;
      if (mode === "insert" ? from >= index : from > index) {
        scale.from_col = from + (mode === "insert" ? 1 : -1);
      }
    }
  }
  entity.grid = {
    rows: axis === "row" ? rows + (mode === "insert" ? 1 : -1) : rows,
    cols: axis === "col" ? cols + (mode === "insert" ? 1 : -1) : cols,
  };
  const hint = mode === "insert"
    ? `在第 ${index + 1} ${label}之前插入一${label}（${moved} 个节点跟着移位）。`
    : `删掉第 ${index + 1} ${label}（${moved} 个节点跟着回移）。`;
  const events = scriptEditorEventColumnsCount();
  const advisory = axis === "col" && events
    ? `有 ${events} 条事件的列范围可能失效，请到事件页核对。`
    : "";
  return { ok: true, entity, hint, advisory };
}

/** 一条 PUT 落一次插删：拒绝只写提示（不发请求、库文件不动）。 */
async function scriptEditorShiftGrid(axis, mode, index) {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer) return null;
  const plan = scriptEditorGridShift(layer, { axis, mode, index });
  if (!plan.ok) {
    ed.hint = plan.reason;
    scriptEditorRender();
    return null;
  }
  const body = await scriptEditorSend("PUT", scriptEditorPath("layers", layer.id), {
    expected_revision: ed.revision,
    entity: plan.entity,
  });
  if (body) {
    ed.hint = plan.advisory ? `${plan.hint} ${plan.advisory}` : plan.hint;
    scriptEditorRender();
  }
  return body;
}

/** 两圈轨道的**唯一**渲染口（Q21）：列插入 / 删除在网格顶部同一水平线，行插入 / 删除在
 *  左侧同一垂直线。
 *
 *  几何只读 `scriptGraphLayout` 的 `left / top / cellW / cellH`（与节点同一坐标系），所以
 *  这里不另立第二套换算，`scriptGraphRender` 与 `scriptEditorWireGraph` 一行都不用改。
 */
function scriptEditorRenderGridTracks(layer, layout) {
  const colTrack = $("script-editor-col-track");
  const rowTrack = $("script-editor-row-track");
  if (!colTrack || !rowTrack) return null;
  colTrack.innerHTML = "";
  rowTrack.innerHTML = "";
  const grid = (layer && layer.grid) || {};
  const rows = Math.max(1, Math.round(Number(grid.rows) || 1));
  const cols = Math.max(1, Math.round(Number(grid.cols) || 1));
  const left = Number((layout || {}).left) || 0;
  const top = Number((layout || {}).top) || 0;
  const cellW = Number((layout || {}).cellW) || 0;
  const cellH = Number((layout || {}).cellH) || 0;
  const counts = scriptEditorGridOccupancy(layer);
  const size = SCRIPT_EDITOR_TRACK_SIZE;
  if (layout) {
    colTrack.style.height = `${size * 2}px`;
    rowTrack.style.height = `${Number(layout.height) || 0}px`;
  }
  const line = (track, kind) => {
    const box = scriptEditorEl(
      "div", `script-editor-track-line script-editor-track-line-${kind}`);
    track.appendChild(box);
    return box;
  };
  const button = (id, label, title, disabled, onPick, position) => {
    const node = scriptEditorButton(id, label, "ghost script-editor-track-button");
    node.title = title;
    node.setAttribute("aria-label", title);
    node.disabled = Boolean(disabled);
    if (position.left !== undefined) node.style.left = `${position.left}px`;
    if (position.top !== undefined) node.style.top = `${position.top}px`;
    if (!disabled) node.addEventListener("click", onPick);
    return node;
  };
  // 列：插入一共 cols+1 个边界（首列左侧 / 末列右侧都合法），删除一共 cols 个。
  const colInserts = line(colTrack, "inserts");
  const colDeletes = line(colTrack, "deletes");
  for (let k = 0; k <= cols; k += 1) {
    const title = k < cols
      ? `在第 ${k + 1} 列之前插入一列`
      : `在最后一列之后插入一列`;
    colInserts.appendChild(button(
      `script-editor-col-insert-${k}`, "＋", title, false,
      () => scriptEditorShiftGrid("col", "insert", k),
      { left: left + k * cellW - size / 2 }));
  }
  for (let k = 0; k < cols; k += 1) {
    const count = counts.cols.get(k) || 0;
    const title = count
      ? `第 ${k + 1} 列还有 ${count} 个节点，请先挪走或删掉`
      : cols <= 1
        ? "只剩最后一列，删不了（网格至少要留 1 列）"
        : `删除第 ${k + 1} 列（这一列是空的）`;
    colDeletes.appendChild(button(
      `script-editor-col-delete-${k}`, "－", title, count > 0 || cols <= 1,
      () => scriptEditorShiftGrid("col", "delete", k),
      { left: left + (k + 0.5) * cellW - size / 2 }));
  }
  // 行：插入 rows+1 个边界、删除 rows 个；两组各占左侧的一条竖线。
  const rowInserts = line(rowTrack, "inserts");
  const rowDeletes = line(rowTrack, "deletes");
  for (let k = 0; k <= rows; k += 1) {
    const title = k < rows
      ? `在第 ${k + 1} 行之前插入一行`
      : `在最后一行之后插入一行`;
    rowInserts.appendChild(button(
      `script-editor-row-insert-${k}`, "＋", title, false,
      () => scriptEditorShiftGrid("row", "insert", k),
      { left: 0, top: top + k * cellH - size / 2 }));
  }
  for (let k = 0; k < rows; k += 1) {
    const count = counts.rows.get(k) || 0;
    const title = count
      ? `第 ${k + 1} 行还有 ${count} 个节点，请先挪走或删掉`
      : rows <= 1
        ? "只剩最后一行，删不了（网格至少要留 1 行）"
        : `删除第 ${k + 1} 行（这一行是空的）`;
    rowDeletes.appendChild(button(
      `script-editor-row-delete-${k}`, "－", title, count > 0 || rows <= 1,
      () => scriptEditorShiftGrid("row", "delete", k),
      { left: 0, top: top + (k + 0.5) * cellH - size / 2 }));
  }
  return { cols, rows };
}

/** 网格长宽：一条 PUT 整份大节（节点 / 边原样带回去，不许被默认值冲掉）。
 *
 * script-batch-2 票 01 起它**只能变大**：调小等于绕过"删除非空行/列被拒"（会把越界节点
 * 留在网格外），收窄一律交给两圈轨道——那里有"还有 N 个节点"的判据与拒绝文案。
 */
async function scriptEditorSaveGrid() {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer) return null;
  const typedRows = Math.max(1, Math.round(scriptEditorNumber("script-editor-grid-rows", layer.grid.rows)));
  const typedCols = Math.max(1, Math.round(scriptEditorNumber("script-editor-grid-cols", layer.grid.cols)));
  const rows = Math.max(typedRows, Number(layer.grid.rows) || 1);
  const cols = Math.max(typedCols, Number(layer.grid.cols) || 1);
  if (rows !== typedRows || cols !== typedCols) {
    ed.hint = "改网格只能变大：删空行 / 空列请用网格顶部 / 左侧的轨道（非空的行列会被拒绝）。";
    scriptEditorRender();
    return null;
  }
  const entity = scriptEditorCopy(layer);
  entity.grid = { rows, cols };
  const body = await scriptEditorSend("PUT", scriptEditorPath("layers", layer.id), {
    expected_revision: ed.revision,
    entity,
  });
  if (body) {
    ed.hint = `网格改成 ${rows}×${cols}。`;
    scriptEditorRender();
  }
  return body;
}

/** 大节页下拉里选中的默认问号池（`""` = 没选 ⇒ `null`，模型里就是"不设默认池"）。 */
function scriptEditorLayerPoolValue() {
  const select = $("script-editor-layer-question-pool");
  return select && select.value ? String(select.value) : null;
}

/** 默认问号池：一条 PUT 整份大节（网格 / 节点 / 边原样带回去，同「改网格」的姿态）。 */
async function scriptEditorSaveLayerPool() {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer) return null;
  const picked = scriptEditorLayerPoolValue();
  const entity = scriptEditorCopy(layer);
  entity.question_pool = picked;
  const body = await scriptEditorSend("PUT", scriptEditorPath("layers", layer.id), {
    expected_revision: ed.revision,
    entity,
  });
  if (body) {
    ed.hint = picked
      ? `大节默认问号池设为「${picked}」。`
      : "大节不设默认问号池（问号房必须自带 pool 覆盖，否则加载器判红）。";
    scriptEditorRender();
  }
  return body;
}

/** 边列表：`from → to` + 条件 + 「设条件」/「解除」（与画边对称）。 */
function scriptEditorRenderEdgeControls(layer) {
  const ed = scriptEditorState();
  const from = $("script-editor-edge-from");
  const to = $("script-editor-edge-to");
  const nodes = (layer.nodes || []).map((node) => ({ value: node.id, label: node.id }));
  if (from) {
    const current = from.value;
    from.innerHTML = "";
    for (const option of nodes) {
      const node = document.createElement("option");
      node.value = option.value;
      node.textContent = option.label;
      from.appendChild(node);
    }
    from.value = nodes.some((option) => option.value === current) ? current
      : (nodes[0] || {}).value || "";
  }
  if (to) {
    const current = to.value;
    to.innerHTML = "";
    for (const option of nodes) {
      const node = document.createElement("option");
      node.value = option.value;
      node.textContent = option.label;
      to.appendChild(node);
    }
    to.value = nodes.some((option) => option.value === current) ? current
      : (nodes[1] || nodes[0] || {}).value || "";
  }
  const box = $("script-editor-edges");
  if (!box) return null;
  box.innerHTML = "";
  for (const [edgeIndex, edge] of (layer.edges || []).entries()) {
    const requires = edge.requires || {};
    const row = scriptEditorEl("div", "script-editor-edge");
    row.setAttribute("data-from", edge.from);
    row.setAttribute("data-to", edge.to);
    // 边行的 `loc` 锚点（票 09）：`/scripts/<i>/layers/<j>/edges/<k>/…` 的校验条目跳到这一行，
    // 它住「大节」页签 ⇒ 页签按所在 pane 切（不按 loc 前缀猜）。
    const rowPath = scriptEditorFieldPath("layers", layer.id, `edges/${edgeIndex}`);
    row.setAttribute("data-field-path", rowPath);
    const label = scriptEditorEl("span", "script-editor-edge-label", `${edge.from} → ${edge.to}`);
    row.appendChild(label);
    const condition = scriptEditorEl("span", "script-editor-edge-cond",
      scriptGraphEdgeLabel(edge) || "无标签条件");
    row.appendChild(condition);
    // 条件与事件选项 / 事件前置条件**同一套**编辑器；类名留给烟测按类名读那两个控件。
    row.appendChild(scriptEditorRequirementEditor(requires, {
      id: `script-editor-edge-${edge.from}-${edge.to}`,
      path: `${rowPath}/requires`,
      flagsClass: "script-editor-edge-flags",
      notFlagsClass: "script-editor-edge-not-flags",
      minFields: false,
    }));
    const apply = scriptEditorEl("button", "ghost script-editor-edge-apply", "设条件");
    apply.type = "button";
    apply.addEventListener("click", () => scriptEditorSetEdgeRequires(
      edge.from, edge.to,
      scriptEditorCollectRequirement(
        `script-editor-edge-${edge.from}-${edge.to}`, requires)));
    row.appendChild(apply);
    const unlink = scriptEditorEl("button", "ghost script-editor-edge-unlink", "解除");
    unlink.type = "button";
    unlink.addEventListener("click", () => scriptEditorUnlinkEdge(edge.from, edge.to));
    row.appendChild(unlink);
    box.appendChild(row);
  }
  return null;
}

async function scriptEditorDrawEdge() {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer) return null;
  const from = scriptEditorValue("script-editor-edge-from");
  const to = scriptEditorValue("script-editor-edge-to");
  if (!from || !to) return null;
  return scriptEditorDrawEdgePair(from, to);
}

/** 画一条边（两个入口共用：边列表的「画边」键 / 图上右键两击）。
 *
 * 条件仍在边列表里改（票面「不做批量连线加速项」）；这里只落 `(from, to)` 与空条件。
 */
async function scriptEditorDrawEdgePair(from, to) {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer || !from || !to) return null;
  const body = await scriptEditorSend(
    "POST", `${scriptEditorPath("edges")}`,
    { expected_revision: ed.revision, entity: { from, to, requires: { flags: [], not_flags: [] } } },
  );
  if (body) {
    ed.hint = `画了一条边：${from} → ${to}。`;
    scriptEditorRender();
  }
  return body;
}

/** 图上右键一个节点（M8 票 09 / spec §1、裁定 Q1）：两击成边，再点已连的一对 = 取消连接。
 *
 * 判据与边列表**同一套**服务端端点（`POST /edges` 与 `DELETE /edges/<from>/<to>`）：第一击
 * 只记本地起点（`ed.edgePick`），第二击按 `col` 小的在前自动定方向（spec：「自动按 col 小的
 * 在前」），已连接（任一侧存在同一对）⇒ 改成取消连接。**跨列不警告**：两击之间不弹任何确认，
 * 同一列 / 反向由加载器的语义校验在面板里标红（那是服务端的判据）。
 *
 * 第一击的取消有三个口：再右键同一个节点、点空白（`scriptEditorWireGraph` 的容器监听）、
 * Esc（`wireScriptEditor` 的 document 监听）——三个都走 `scriptEditorCancelEdgePick`。
 */
function scriptEditorRightClickNode(node) {
  const ed = scriptEditorState();
  const layer = scriptEditorLayer();
  if (!layer || !node || !node.id) return null;
  // 右键会触发整屏重绘（图要高亮 / 边列表要刷新）：先把当前表单的输入收进草稿，别把
  // 作者正在改的字丢掉（与切页签同一条纪律）。
  scriptEditorStashDraft();
  if (!ed.edgePick) {
    ed.edgePick = node.id;
    ed.hint = `已选起点「${node.id}」：右键另一个节点连 A→B（再右键同一个 / 点空白 / Esc 取消）。`;
    scriptEditorRender();
    return null;
  }
  const firstId = ed.edgePick;
  if (firstId === node.id) return scriptEditorCancelEdgePick();
  const first = (layer.nodes || []).find((item) => item.id === firstId);
  ed.edgePick = null;
  if (!first) {
    scriptEditorRender();
    return null;
  }
  // 方向：`col` 小的在前（同列按第一击的顺序：加载器会把"同列互连"标红，前端不另判）。
  const forward = Number(first.col) <= Number(node.col);
  const from = forward ? first.id : node.id;
  const to = forward ? node.id : first.id;
  const existing = (layer.edges || []).find(
    (edge) => (edge.from === from && edge.to === to) || (edge.from === to && edge.to === from),
  );
  if (existing) {
    return scriptEditorUnlinkEdge(existing.from, existing.to);
  }
  return scriptEditorDrawEdgePair(from, to);
}

/** 取消第一击（右键同一节点 / 点空白 / Esc）：忘掉起点、重画图上的高亮。 */
function scriptEditorCancelEdgePick() {
  const ed = scriptEditorState();
  if (!ed.edgePick) return null;
  ed.edgePick = null;
  ed.hint = "已取消连线起点。";
  scriptEditorRender();
  return null;
}

/** 边的条件（与事件选项 / 事件前置条件**同一套** `Requirement`）：PUT 一条边，只带 `requires`。
 *
 * `requires` 由行里的共用编辑器收集（四个下限留空 ⇒ 不写，边行的既有落盘形状不变）。
 */
async function scriptEditorSetEdgeRequires(from, to, requires) {
  const ed = scriptEditorState();
  const entity = { from, to, requires };
  const body = await scriptEditorSend(
    "PUT", `${scriptEditorPath("edges")}/${encodeURIComponent(from)}/${encodeURIComponent(to)}`,
    { expected_revision: ed.revision, entity },
  );
  if (body) {
    ed.hint = `已设 ${from} → ${to} 的边条件。`;
    scriptEditorRender();
  }
  return body;
}

async function scriptEditorUnlinkEdge(from, to) {
  const ed = scriptEditorState();
  const path = `${scriptEditorPath("edges")}/${encodeURIComponent(from)}/${encodeURIComponent(to)}`
    + `?expected_revision=${encodeURIComponent(String(ed.revision || ""))}`;
  const body = await scriptEditorSend("DELETE", path, null);
  if (body) {
    ed.hint = `已解除连线：${from} → ${to}（别的边一条不动）。`;
    scriptEditorRender();
  }
  return body;
}

/* ------------------------------------------------------------ 收集 / 写 */

/** 表单 + 草稿 → 一条完整实体（列表结构住草稿，标量字段读 DOM）。 */
function scriptEditorCollect(kind, base) {
  const ed = scriptEditorState();
  // 表单级判红（M8 票 31）：每次收集都从空清单开始——未知种类 / 兵数量越界由
  // `scriptEditorEffectFromRow` 现算，保存前读这份清单（不静默丢掉坏数据）。
  ed.effectErrors = [];
  const draft = scriptEditorCopy(base || {});
  const value = (id) => scriptEditorValue(id);
  const number = (id, fallback) => scriptEditorNumber(id, fallback);
  if (kind === "scripts") {
    draft.name = value("script-editor-field-name");
    draft.comment = value("script-editor-field-comment");
    // 初始角色由选择器直接改草稿（`scriptEditorRosterAdd` / `Remove`），DOM 里没有可读的
    // id 输入框——这里只做形状规范（字符串、去空）。**不要**改成读 DOM，否则保存会把
    // roster 清空。
    draft.roster = scriptEditorRosterIds(draft);
    // M8 spec §9：剧本级副本全局技能 = 勾选面的勾（同样由选择器改草稿）。
    draft.global_skills = scriptEditorScriptGlobalRefs(draft);
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "layers") {
    draft.name = value("script-editor-field-name");
    if (!$("script-editor-layer").hidden) {
      draft.grid = {
        rows: Math.max(1, Math.round(number("script-editor-grid-rows", draft.grid.rows))),
        cols: Math.max(1, Math.round(number("script-editor-grid-cols", draft.grid.cols))),
      };
    }
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "nodes") {
    draft.row = Math.max(0, Math.round(number("script-editor-field-row", draft.row)));
    draft.col = Math.max(0, Math.round(number("script-editor-field-col", draft.col)));
    draft.room = value("script-editor-field-room") || draft.room;
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "rooms") {
    draft.name = value("script-editor-field-name");
    draft.kind = value("script-editor-field-kind") || draft.kind;
    draft.text = value("script-editor-field-text");
    draft.is_boss = scriptEditorChecked("script-editor-field-boss");
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    // 两组奖惩（票 01 §C）：与事件选项**同一个**收集口；表单没铺时原样退回草稿。
    const roomPath = (suffix) => scriptEditorFieldPath("rooms", draft.id, suffix);
    draft.on_clear = scriptEditorCollectEffects(
      scriptEditorRoomEffectsHost("on_clear", roomPath("on_clear")), draft.on_clear);
    draft.on_fail = scriptEditorCollectEffects(
      scriptEditorRoomEffectsHost("on_fail", roomPath("on_fail")), draft.on_fail);
    if (draft.kind === "event") {
      // M8 票 19：两形态恰好一个。切形态那一刻，另一形态的选择器**还不在 DOM 里**（表单按
      // 草稿的形态重铺），故缺值退到草稿、再缺取该表首行——否则收集会把刚选的形态又判回
      // 另一形态，重绘后表单跳回去（与「新建事件房默认第一个事件池」同一口径）。
      const payload = value("script-editor-field-event-payload")
        || (draft.event ? "event" : "event_pool");
      if (payload === "event") {
        draft.event = value("script-editor-field-event")
          || draft.event
          || (scriptEditorOptions("events")[0] || {}).value || null;
        draft.event_pool = null;
      } else {
        draft.event_pool = value("script-editor-field-event-pool")
          || draft.event_pool
          || (scriptEditorOptions("event_pools")[0] || {}).value || null;
        draft.event = null;
      }
      draft.battle = null;
      draft.pool = null;
    } else if (draft.kind === "unknown") {
      draft.battle = null;
      draft.event = null;
      draft.event_pool = null;
      // 票 17：三源条目（源 + 该源的引用 + 权重）；v1 的 `{room, weight}` 读进来是 room 源，
      // 收集时补上 `source: "room"`——引用与权重一个不丢，磁盘上是 v2 形状。
      draft.pool = scriptEditorCollectQuestionEntries($("script-editor-form"));
    } else if (draft.kind === "story" || draft.kind === "elite") {
      // M8 票 15：载荷集合与表单**同一份**（`story || elite`）。原来的 `story || battle`
      // 会把每个精英战房间的战斗编排清空（数据丢失，加载器随后报 room_payload_missing）。
      draft.event = null;
      draft.event_pool = null;
      draft.pool = null;
      draft.battle = scriptEditorCollectBattle(draft.battle);
    } else {
      draft.battle = null;
      draft.event = null;
      draft.event_pool = null;
      draft.pool = null;
    }
    return draft;
  }
  if (kind === "templates") {
    draft.name = value("script-editor-field-name");
    draft.band = value("script-editor-field-band");
    // 空档 = `null`（票 01 §B：缺省 None/None/0，不写进库就是"没有这一属性"）。
    draft.kingdom = value("script-editor-field-kingdom") || null;
    draft.gender = value("script-editor-field-gender") || null;
    draft.armor = Math.max(0, Math.round(number("script-editor-field-armor", draft.armor || 0)));
    draft.hp = Math.max(1, Math.round(number("script-editor-field-hp", draft.hp)));
    draft.hp_max = Math.max(1, Math.round(number("script-editor-field-hp_max", draft.hp_max)));
    draft.random = {
      pool: value("script-editor-field-random-pool") || (draft.random || {}).pool,
      count: [
        Math.max(0, Math.round(number("script-editor-field-random-min",
          ((draft.random || {}).count || [0, 0])[0]))),
        Math.max(0, Math.round(number("script-editor-field-random-max",
          ((draft.random || {}).count || [0, 0])[1]))),
      ],
    };
    draft.initial_skills = (draft.initial_skills || []).map(String);
    const reward = draft.reward || {};
    draft.reward = {
      coins: Math.max(0, Math.round(number("script-editor-field-reward-coins", reward.coins || 0))),
      pick1: Math.max(0, Math.round(number("script-editor-field-reward-pick1", reward.pick1 || 0))),
      pick2: Math.max(0, Math.round(number("script-editor-field-reward-pick2", reward.pick2 || 0))),
      pick3: Math.max(0, Math.round(number("script-editor-field-reward-pick3", reward.pick3 || 0))),
    };
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "skill_pools") {
    draft.name = value("script-editor-field-name");
    draft.skills = (draft.skills || []).map(String);
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "events") {
    draft.name = value("script-editor-field-name");
    draft.text = value("script-editor-field-text");
    // 事件级前置条件（M8 票 29）：六个字段都空 ⇒ `null`（无条件），否则按 `Requirement` 落盘。
    const requires = scriptEditorCollectRequirement(
      "script-editor-field-requires", draft.requires);
    draft.requires = scriptEditorRequirementIsEmpty(requires) ? null : requires;
    const path = (suffix) => scriptEditorFieldPath("events", draft.id, suffix);
    draft.options = (draft.options || []).map((option, index) => ({
      text: value(`script-editor-option-text-${index}`),
      requires: scriptEditorCollectRequirement(
        `script-editor-option-${index}`, option.requires),
      // 奖惩列表（M8 票 31）：行序 = JSON 数组序（顺序 = 执行顺序）；未知种类原样保留。
      effects: scriptEditorCollectEffects(
        scriptEditorEventOptionHost(index, draft, path), option.effects),
    }));
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "tag_rules") {
    // M8 票 35：同一条通用实体接口（POST / PUT /api/script-library/tag_rules）。
    // 触发列表的**行序 = 数组序 = 触发顺序**；`requires` 六格全空 ⇒ `null`（无条件）。
    draft.name = value("script-editor-field-name");
    draft.tag = value("script-editor-field-tag");
    draft.text = value("script-editor-field-text");
    const path = (suffix) => scriptEditorFieldPath("tag_rules", draft.id, suffix);
    draft.triggers = (draft.triggers || []).map((trigger, index) => {
      const requires = scriptEditorCollectRequirement(
        `script-editor-trigger-${index}-requires`, trigger.requires);
      return {
        on: value(`script-editor-trigger-${index}-on`) || trigger.on,
        requires: scriptEditorRequirementIsEmpty(requires) ? null : requires,
        effects: scriptEditorCollectEffects(
          scriptEditorTagTriggerHost(index, path), trigger.effects),
        consume: scriptEditorChecked(`script-editor-trigger-${index}-consume`),
      };
    });
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "event_pools") {
    draft.name = value("script-editor-field-name");
    // 票 17：引用行以**界面上的选择器**为准。旧版只回读草稿 ⇒ 作者在那一行选了另一个事件、
    // 保存却落回旧 id（坏引用实际上"改不掉"）；选择器会给不在表里的值补「（无效：…）」并
    // 保持选中，故这里读到的就是作者看到的那个 id。
    draft.events = (draft.events || []).map(
      (eventId, index) => value(`script-editor-event-pool-event-${index}`) || String(eventId));
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "question_pools") {
    // 票 17：大节级默认池的条目与房间级覆盖池同一套行（`entries` 是它的字段名）。
    draft.name = value("script-editor-field-name");
    draft.entries = scriptEditorCollectQuestionEntries($("script-editor-form"));
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  if (kind === "global_skills") {
    draft.name = value("script-editor-field-name");
    draft.side = value("script-editor-field-side") || draft.side;
    // M8 票 15 / ADR-035：只收**当前形态**（scale 与 grant 恰好一个）。另一形态落成
    // `null`——保存 grant 时不许再塞回缺省 scale（那会同时命中两形态，撞语义门）。
    const form = value("script-editor-field-global-form") || (draft.grant ? "grant" : "scale");
    if (form === "grant") {
      draft.grant = {
        skill: value("script-editor-field-global-grant")
          || ((draft.grant || {}).skill || ""),
      };
      draft.scale = null;
    } else {
      const scale = {};
      for (const field of SCRIPT_EDITOR_SCALE_FIELDS) {
        const span = ((draft.scale || {})[field]) || [1, 1];
        scale[field] = [
          Math.max(0, Math.round(number(`script-editor-field-scale-${field}-min`, span[0]))),
          Math.max(0, Math.round(number(`script-editor-field-scale-${field}-max`, span[1]))),
        ];
      }
      draft.scale = scale;
      draft.grant = null;
    }
    draft.when = scriptEditorCollectWhen(draft.when);
    if (ed.mode === "new") draft.id = value("script-editor-field-id").trim();
    return draft;
  }
  return draft;
}

/** 战斗编排的收集：引用选择器的值原样回去（座位 role 由列表决定）。 */
function scriptEditorCollectBattle(base) {
  const draft = scriptEditorCopy(base || scriptEditorDefaultBattle());
  const victory = scriptEditorValue("script-editor-field-victory") || "rout";
  const rounds = Math.max(1, Math.round(scriptEditorNumber(
    "script-editor-field-victory-rounds", (draft.victory || {}).rounds || 3)));
  draft.victory = victory === "survive_rounds" || victory === "rout_within_rounds"
    ? { kind: victory, rounds }
    : { kind: victory };
  const form = $("script-editor-form");
  const allyRows = scriptEditorByClass(form, "script-editor-ally-row");
  draft.allies = allyRows.map((row) => {
    const select = scriptEditorByClass(row, "script-editor-ally-template")[0];
    const protectedBox = scriptEditorByClass(row, "script-editor-ally-protected")[0];
    return {
      role: "ally",
      template: select ? String(select.value) : null,
      protected: Boolean(protectedBox && protectedBox.checked),
      boss: false,
    };
  });
  const drawBand = $("script-editor-battle-band");
  if (drawBand) {
    const min = Math.max(0, Math.round(scriptEditorNumber("script-editor-battle-count-min", 1)));
    const max = Math.max(0, Math.round(scriptEditorNumber("script-editor-battle-count-max", 1)));
    draft.enemies = { draw: { band: scriptEditorValue("script-editor-battle-band"), count: [min, max] } };
  } else {
    const enemyRows = scriptEditorByClass(form, "script-editor-enemy-row");
    draft.enemies = enemyRows.map((row) => {
      const select = scriptEditorByClass(row, "script-editor-enemy-template")[0];
      const bossBox = scriptEditorByClass(row, "script-editor-enemy-boss")[0];
      return {
        role: "enemy",
        template: select ? String(select.value) : null,
        protected: false,
        boss: Boolean(bossBox && bossBox.checked),
      };
    });
  }
  const globalRows = scriptEditorByClass(form, "script-editor-global-row");
  draft.global_skills = globalRows.map((row) => {
    const select = scriptEditorByClass(row, "script-editor-global-select")[0];
    return { skill: select ? String(select.value) : "", scale: null };
  });
  return draft;
}

/** `when` 的收集（M8 票 15）：四个下限里**留空的就不设**（不写 `null`，与 `Requirement`
 *  的"没设的阈值不进 JSON"同一条口径）；`flags` / `not_flags` 不在本表单编辑，原样保留。
 *  四个都空 ⇒ 整条 `when` 落成 `null`（空条件 = 无条件）。
 */
function scriptEditorCollectWhen(base) {
  const existing = base && typeof base === "object" ? base : {};
  const when = {
    flags: Array.isArray(existing.flags) ? existing.flags.map(String) : [],
    not_flags: Array.isArray(existing.not_flags) ? existing.not_flags.map(String) : [],
  };
  for (const field of SCRIPT_EDITOR_REQUIREMENT_FIELDS) {
    const raw = scriptEditorValue(`script-editor-field-when-${field}`).trim();
    const amount = Number(raw);
    if (raw === "" || !Number.isFinite(amount)) continue;
    when[field] = Math.max(0, Math.round(amount));
  }
  const set = SCRIPT_EDITOR_REQUIREMENT_FIELDS.some((field) => when[field] !== undefined);
  if (!set && !when.flags.length && !when.not_flags.length) return null;
  return when;
}

/** 一条写请求：成功 / 失败都落进统一的面（`error` 红字 + `errors` 面板）。 */
async function scriptEditorSend(method, path, payload) {
  const ed = scriptEditorState();
  ed.error = "";
  ed.warnings = [];
  const options = { method };
  if (payload !== null && payload !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(payload);
  }
  let body = null;
  try {
    body = await api(path, options);
  } catch (error) {
    ed.error = String(error && error.message ? error.message : "请求失败");
    if (error && error.body && error.body.library) scriptEditorAdopt(error.body);
    return null;
  }
  scriptEditorAdopt(body);
  return body;
}

/** kind → 端点路径（票 24 的清单；DELETE 的 revision 走查询串，由调用方拼）。 */
function scriptEditorPath(kind, id) {
  const ed = scriptEditorState();
  const encoded = (value) => encodeURIComponent(String(value));
  if (kind === "layers") {
    return `/api/script-library/scripts/${encoded(ed.scriptId)}/layers`
      + (id ? `/${encoded(id)}` : "");
  }
  if (kind === "nodes") {
    return `/api/script-library/scripts/${encoded(ed.scriptId)}/layers/${encoded(ed.layerId)}/nodes`
      + (id ? `/${encoded(id)}` : "");
  }
  if (kind === "edges") {
    return `/api/script-library/scripts/${encoded(ed.scriptId)}/layers/${encoded(ed.layerId)}/edges`;
  }
  return `/api/script-library/${kind}` + (id ? `/${encoded(id)}` : "");
}

/* ------------------------------------------------------------ 校验跳字段 */

/** 点校验条目：按 `loc` 选中引用方实体、**切到拥有该字段的页签**、打开它的编辑态，
 * 再把字段 / 节点标出来并滚到可见处。
 *
 * `loc` 是加载器的 JSON 指针（票 14 / 票 24 原样下发）；前端**不猜**它在服务端模型里的
 * 语义，只做"指针前缀 → 当前表 / 实体 / 控件"的机械映射。页签切换与定位在**同一个函数体**
 * 里，且落点必须过 pane 判据（票 09）：只有当前页签那一块里的字段 / 节点才标 `.on`、才滚 ——
 * "标记落在看不见的 pane 里、提示却说已定位"这个状态不在这个形状里。
 */
function scriptEditorJump(loc) {
  const ed = scriptEditorState();
  const pointer = String(loc || "");
  ed.focusLoc = pointer;
  // 跳走 = 离开「网格空格子点出来的新建房间」这条路（票 22 的待建位置随之作废）。
  ed.pendingNode = null;
  const target = scriptEditorLocTarget(pointer);
  if (target) {
    ed.kind = target.kind;
    if (target.scriptId) ed.scriptId = target.scriptId;
    if (target.layerId) ed.layerId = target.layerId;
    ed.selected = target.id;
    const entity = scriptEditorSelectedEntity();
    if (entity) {
      ed.mode = "edit";
      ed.draft = scriptEditorCopy(entity);
    } else {
      ed.mode = null;
      ed.draft = null;
    }
  }
  ed.hint = `已定位到字段 ${pointer}。`;
  // ① 先把目标实体的字段 / 节点铺进各自的 pane：页签要问"这个字段住哪一块"，字段得先在 DOM 里。
  scriptEditorRender();
  // ② 字段 / 节点住哪块 pane，页签就落哪块（票 09：不按 loc 前缀猜）。
  ed.tab = scriptEditorTabForLoc(pointer);
  // ③ 页签落到 DOM（`scriptEditorSyncTabs` 是唯一落点），那一块才真的可见。
  scriptEditorSyncTabs();
  // ④ 只标 / 只滚**当前那一块**里的落点：字段与节点常常不在同一块 pane 里。
  for (const landing of [scriptEditorFindField(pointer), scriptEditorFindNode(pointer)]) {
    if (!landing || scriptEditorPaneOf(landing) !== ed.tab) continue;
    landing.classList.add("on");
    landing.scrollIntoView({ block: "center" });
  }
  return pointer;
}

/** 一个控件住在哪块 pane：它在哪个**字段挂载根**（`SCRIPT_EDITOR_PANE_ROOTS`）的子树里。
 * 找不到 ⇒ `null`（不在编辑器右栏里）。 */
function scriptEditorPaneOf(node) {
  if (!node) return null;
  for (const [rootId, pane] of SCRIPT_EDITOR_PANE_ROOTS) {
    const root = $(rootId);
    if (root && (root === node || scriptEditorWalk(root, []).includes(node))) return pane;
  }
  return null;
}

/** 在右栏的字段挂载根里找 `loc` 指的那个字段 / 控件：先精确 `data-field-path`，再退最长前缀。
 * 返回 `{field, pane}`；`null` = 这个 `loc` 在前端没有可编辑的控件（例如整条大节的 loc）。
 */
function scriptEditorFindLocAnchor(loc) {
  const pointer = String(loc || "");
  const pathOf = (node) => node.getAttribute("data-field-path");
  for (const [rootId, pane] of SCRIPT_EDITOR_PANE_ROOTS) {
    const root = $(rootId);
    if (!root) continue;
    const fields = scriptEditorWalk(root, []).filter(
      (node) => node.getAttribute && node.getAttribute("data-field-path"));
    const exact = fields.find((node) => pathOf(node) === pointer);
    if (exact) return { field: exact, pane };
    const prefix = fields
      .filter((node) => pointer.startsWith(`${pathOf(node)}/`))
      .sort((left, right) => pathOf(right).length - pathOf(left).length)[0];
    if (prefix) return { field: prefix, pane };
  }
  return null;
}

/** JSON 指针 → 右栏页签：**问字段自己的家**（`scriptEditorFindLocAnchor` 的 pane），不猜前缀。
 *
 * 节点的 row/col/room 住详情表单 ⇒「详情」；边的 `from` / 条件住大节页签的边列表 ⇒「大节」；
 * 没有可编辑字段但有图上的节点（整条节点的 loc）⇒ 节点在「大节」。
 */
function scriptEditorTabForLoc(loc) {
  const anchor = scriptEditorFindLocAnchor(loc);
  if (anchor) return anchor.pane;
  if (scriptEditorFindNode(loc)) return "layer";
  return "detail";
}

/** JSON 指针 → `{kind, id, scriptId?, layerId?}`（只认票 14 那几种前缀）。 */
function scriptEditorLocTarget(loc) {
  const segments = String(loc || "").split("/").filter(Boolean);
  if (!segments.length) return null;
  const library = scriptEditorLibrary() || {};
  const indexOf = (list, position) => {
    const number = Number(position);
    return Number.isInteger(number) ? (list || [])[number] || null : null;
  };
  if (segments[0] === "scripts") {
    const script = indexOf(library.scripts, segments[1]);
    if (!script) return null;
    if (segments[2] === "layers") {
      const layer = indexOf(script.layers, segments[3]);
      if (!layer) return null;
      if (segments[4] === "nodes") {
        const node = indexOf(layer.nodes, segments[5]);
        return node ? { kind: "nodes", id: node.id, scriptId: script.id, layerId: layer.id } : null;
      }
      return { kind: "layers", id: layer.id, scriptId: script.id, layerId: layer.id };
    }
    return { kind: "scripts", id: script.id, scriptId: script.id, layerId: null };
  }
  const kind = segments[0];
  // 问号池表也是可跳的一类（校验面板的 `/question_pools/<i>/entries/<j>/…` 落到它的行上）。
  if (!sListHasKind(kind) || kind === "layers" || kind === "nodes") return null;
  const entity = indexOf(library[kind], segments[1]);
  return entity ? { kind, id: entity.id } : null;
}

/** 跳转要标 / 滚的那一个元素：`loc` 有可锚的字段 / 控件就用它，没有就退表单本身
 * （整块表单留在「详情」里，提示说的是"字段"而高亮的是它所在的块）。 */
function scriptEditorFindField(loc) {
  const anchor = scriptEditorFindLocAnchor(loc);
  return anchor ? anchor.field : ($("script-editor-form") || null);
}

/** 在「大节」页签的节点图里找 `loc` 指的那个节点（`data-node-id` 由共用渲染器挂上）。
 * 节点 / 连线的字段住 `layers` 下，但它们在**图**上；跳转后高亮那个节点才是"定位到它"。 */
function scriptEditorFindNode(loc) {
  const graph = $("script-editor-graph");
  if (!graph) return null;
  const target = scriptEditorLocTarget(loc);
  if (!target || target.kind !== "nodes") return null;
  return scriptEditorWalk(graph, []).find(
    (node) => node.classList && node.classList.contains("script-node-button")
      && node.getAttribute("data-node-id") === target.id,
  ) || null;
}

/* -------------------------------------------------------------- 接线 */

/** 编辑器入口（开局页剧本面板）→ 读库 / 切页；重进也重取一次技能 / 武将目录（不缓存跨会话）。 */
async function scriptEditorShow() {
  show("view-script-editor");
  const ed = scriptEditorState();
  if (!ed.library) return scriptEditorLoad();
  // 已有整库（例如从别的页切回来）：整库不重取，两份目录仍按票面「重进再取」重新取一次。
  await Promise.all([scriptEditorSkillCatalogLoad(), scriptEditorHeroCatalogLoad()]);
  scriptEditorRender();
  return ed.library;
}

/** 接线（`main.js:wire()` 里调一次）：静态键 + 三个导航键。 */
function wireScriptEditor() {
  const on = (id, handler) => {
    const node = $(id);
    if (node) node.addEventListener("click", handler);
  };
  on("btn-script-editor", () => scriptEditorShow());
  on("btn-script-editor-reload", () => scriptEditorReload());
  on("btn-script-editor-recover", () => scriptEditorImportBuiltin());
  // M8 票 09：Esc 取消右键连线的第一击（图上 / 边列表 / 页面任何地方都算）。
  document.addEventListener("keydown", (event) => {
    if (!event || event.key !== "Escape") return;
    return scriptEditorCancelEdgePick();
  });
  on("btn-script-editor-new", () => scriptEditorNew());
  on("btn-script-editor-edit", () => scriptEditorEdit());
  on("btn-script-editor-clone", () => scriptEditorClone());
  on("btn-script-editor-rename", () => scriptEditorRename());
  on("btn-script-editor-delete", () => scriptEditorDelete());
  on("btn-script-editor-grid-save", () => scriptEditorSaveGrid());
  // M8 票 17：大节页的默认问号池（`Layer.question_pool`）。
  on("btn-script-editor-layer-pool-save", () => scriptEditorSaveLayerPool());
  on("btn-script-editor-edge-draw", () => scriptEditorDrawEdge());
  for (const tab of SCRIPT_EDITOR_TABS) {
    on(`script-editor-tab-${tab}`, () => scriptEditorShowTab(tab));
  }
  on("script-editor-nav-lobby", () => { show("lobby"); loadRuns(); });
  on("script-editor-nav-table", () => show("table"));
  on("script-editor-nav-replay", () => {
    show("replay");
    loadRuns();
    renderReplay();
  });
  return null;
}

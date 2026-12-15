# 前端地图（Frontend Map）

`tools/sgs_web/static/` 的导航图：**只回答"改哪份文件"**，不复述产品行为。行为真源是
`开发文档/04-AI与交互设计.md`、各 effort 的 spec 与 `tests/`；脚本清单的**唯一真源**是
`index.html` 的 `<script src>` 顺序（页面与烟测共用）。下表按同一顺序解释职责，顺序判据
仍只在 `index.html` 与 `tests/test_web_static.py`。

## 脚本职责（按 `index.html` 顺序）

| 文件 | 职责 |
|---|---|
| `core.js` | 全局 `state`、`$`、`post` / `api`、`show` 导航、`bareCardRef`、牌名 / 描述 / 阶段 / 技能标签等共享纯函数。不含渲染与请求流程。 |
| `panel-window.js` | **全局唯一的面板窗**（ui-one-screen 票 02）：`panelOpen({size,title,hint,body,footNote,actions,layout,dialog})` → 返回动作按钮数组 / `panelClose()` / `panelIsOpen()`。一套壳（`#script-confirm` 定位器 + `.pw` 窗）、三档**字面**尺寸 S 480×300 / M 800×560 / L 1180×700 dsu、单槽位不叠（再开一扇 = 覆盖）；`.pw-body[data-layout="split"]` = 固定筛选区 + 只有列表滚。窗住在所有 `<main>` 之外，`--dsu` 自给（与画布同值，不退回 `:root` 的视口口径）。`scriptConfirm` 是它的薄封装。 |
| `prompts.js` | 提示区**文案模板**（table-ux-overhaul 票 07 / spec §2 Q11 · Q18 · Q23）：`prompts.json` 与 `anim.ini` 同姿态（页面启动即异步载入，缺键逐级回退），键族 = `<skill_id>`（`steps.<步骤名>.{ask,done}`）与 `window:<cause>`；**三层回退的唯一实现** `promptQuestionForStep`（模板层 → 服务端 `Step.wording` → 前端通用文案 `选择{n}张牌` / `选择{n}名角色`），`promptComposedText` = `Σ done[i] (i < 光标) + ask[光标]`（用「，」连接）。占位符白名单只有 `{card}{seat}{name}{n}{suit}{rank}{hero}`，写错 / 值取不到 ⇒ 整条回退（不把槽原样印出来）。消费点：`preactivation.js:preactivationStepHint`（步骤提示 + 页脚同源）与 `pending.js` 末尾的 `promptApplyWindowAsk`（窗口问法**只填空**）。游戏内编辑只有一个最小面：`#btn-prompt-edit` / `#btn-prompt-export` 两个 ghost 按钮（挂进提示条动作行），只改**当前步骤的 ask**；`#btn-prompt-edit` 写 `localStorage['sgs.prompts']`（键级叠加、保持稀疏 = **本地临时覆盖**），`#btn-prompt-export`（按钮文案「保存文案」）一键 `POST /api/prompts` 落服务端 `state/prompts-overlay.json`（bug-batch 票 14 / 用户 R15：换端口 / 重启不丢；整表替换，报文 = 服务端层 ⊕ 本地层的合并结果）。生效顺序 = `prompts.json` ⊕ 服务端覆盖层 ⊕ 本地覆盖层（`promptTemplateFor` 唯一读口）。**硬约束**：只做显示覆盖，绝不写进 `Query.prompt`（记录流），`bash tools/check_goldens.sh` 47 条逐字节不变。 |
| `skill-card.js` | **技能卡面**（M7 打磨批后续；用户口径「按技能价值表的 UI 画」）：`skillCardPaint(cell, row, {kind, price})` 是**唯一**一份绘制作业——稀有度四档材质（`.sv-rarity-*`）、史诗光晕（`sv-halo`）、传说整卡炫彩 + 2px 虹膜环（`sv-prism*` / `sv-ring`）、三行文字（名字 / 灰字拥有者 / 服务端售价）；`skillCardMountFx(container, scroller)` 用 `IntersectionObserver` 只给可见格加 `.is-live`（没有 IO 一次性点亮），`skillCardUnmountFx` 收观察器。三处宿主共用：价值表 225 格（`script-values.js`）、三选一 / 二选一 / 一选一候选行与背包 24 格（`script-loadout.js`）。**判据只读目录行**：稀有度 / 拥有者 / 售价都是服务端下发的值，前端不乘价、不编价；遗物（`kind:"relic"`）一个特效层都不挂。 |
| `lobby.js` | 开局页表单（人数 / 点将 / 牌堆档位）、`POST /api/sessions`、`loadHeroCatalog` / `loadDeckCatalog`。ui-one-screen 票 03/04：一屏版式（工具行三键 + 左表单/将池 + 右武将技能全文）；`KINGDOM_LABELS` + `kingdomLabel()` 是势力中文标签的**唯一**表；`poolSummaryStats()` 是摘要四数的唯一算法；`renderHeroPool()` 是将池列表的唯一重绘口（筛选 / 委托 / 右键点将 / `.pool-version.picked` 绿框）。**skill-detail-ux 票 05/06**：右栏技能全文按服务端分段铺（`renderLobbySkills` / `lobbySkillSegments` / `lobbyTermSpan`，术语段 = `span.skill-term` + `skillTipHost(..., "term")`），每条技能一个「编辑」键（→ `openLobbySkillEditor`），右键术语出 `#lobby-term-menu`（`lobbyTermContextMenu` → `lobbyTermEdit` → `openLobbyTermEditor`，**只出**「更改描述」）；两扇文案窗都走 `openLobbyWindow`（`panelOpen` 的唯一调用点）。落盘只有 `/api/skill-texts`：`lobbySkillCommit` / `lobbyTermCommit` 每次**先 GET 当前整表再合并**、整表 POST，成功后 `loadHeroCatalog()`；接线 = `wireLobbySkillPanel` 在 `#lobby-skill-list` 上的两条委托（只挂一次）。票 06：左栏 480 dsu 住 `style.css`；`#pool-summary` 只剩标题 + `#btn-pool-open` + `#pool-slots`（`renderPoolSummary` 已删）；`poolSummaryStats` / `poolSummaryCore` 改只喂工具行 `#lobby-pool-summary`（`syncLobbyToolrow`）与将池窗读数（`syncPoolReadout`）。 |
| `script-lobby.js` | 剧本模式的**开局页增量**（M7 票 20）：三个入口「新剧本 / 继续剧本 / 放弃剧本」+ 摘要行 + 坏档红字与两个修复按钮，以及全前端共用的确认框 `scriptConfirm`（票 25 的删除也用它）。**判据全在服务端**：`GET /api/script-save` 的三态（`missing` / `ok` / `broken`）、摘要的五个数、`bak_available`、`revision`、`value_table_locked` 全部原样印；坏档 ≠ 空档（置灰「继续」+ 红字 + 修复出口）。既有表单 / 将池预设 / 录像列表一个都不删。 |
| `script-board.js` | **节点图渲染器 + 剧本棋盘**（M7 票 21）：`scriptGraphRender(container, {mode, …})` 是**唯一一份**节点图画法——`mode: "board"` 画玩家视角的状态色、`"editor"` 一个状态类都不写，`script-editor.js` 只调它（`tests/test_web_static.py` 钉"静态目录里只有这一份文件画 `<line>`"）；棋盘视图 = `scriptBoardShow` / `scriptBoardRender` / `scriptBoardRefresh` / `scriptBoardEnterNode`（**手卷地图**：纸比棋盘区宽 14%、一屏 8 列、节点 36dsu 图标 / 52dsu 命中盒、纸首剧本进度、纸尾图例，几何照 `prototypes/script-mode-ui` 的 `layoutMap`；空白处按住拖动纸；悬浮关卡卡、状态色只属于玩家视角）。判据全在服务端的棋盘体（`state.script.board`）上，前端不重算可达集。ui-one-screen 票 05：两栏（左手卷舞台自伸缩 + 右**固定 390dsu** 战备栏：出战 2×2 / 遗物 6 / 副本全局技能 / 行囊须知+进度 / 麻布包 / 离开棋局）；节点面与整备面搬进面板窗（`#board-window-stash` + `scriptBoardWindowOpen/Close`）；HUD 的「背包」键在 `pending` 非空时**不存在**（不是置灰）。2026-12-02 实机口径：**点不可进入的节点 = 摇晃 + 纸面 toast，不播墨圈、不黑屏**（`scriptBoardNodeShake` / `scriptBoardToast`，与原型 `nodeHint` 同一条）；服务端原话（死路 / 4xx）也只走 toast，红字行只留 `.sr-only` 播报；边条件标签（`需要 flag.xxx`）只在编辑器语境画。M7 打磨批后续：`scriptBoardWindowOpen` 的档位可由调用方给（缺省 M）——**背包详情页开 L 档**（1180×700，24 格每格 ~136×84dsu，与价值表格子同一档大小）。**M8 起**它还画**精英战图例**：`elite` 与 `story` / `battle` 不合并（专属颜色 / 图标 / 悬停卡，spec Q26；`battle` 房只在问号池 / 事件内战斗里出现，不上节点）。 |
| `script-loadout.js` | **整备面 + 结算 / 选择弹窗 + 事件 / 商店 / 问号揭晓**（M7 票 22）：24 格背包（前 4 格标「出战」）+ 遗物栏 + 铜钱 HUD；三选一 / 二选一 / 一选一 / 遗物 / 结果一律弹窗（走票 20 那**一个**模态壳；Boss 的"先失去 4 条出战技能"自动触发、不确认）；事件 / 商店 / 问号揭晓三面都住 `#view-script-board`（判据是同一份棋盘体）。**前端不算价、不记账**：铜钱 / 单价 / 折价 / 卖不卖得出去全是服务端的值与原话。M7 打磨批后续：**背包 24 格与三选一候选行画成技能卡**（`skill-card.js:skillCardPaint`，与技能价值表同一份），目录行多一个服务端下发的 `owner`（技能拥有者；遗物空串）；满包时候选行的售价那一行让位给折价原话（同一个数只印一次）。后两轮用户裁定：背包格 / HUD 出战槽**不印铜钱数**（`price: false`）；选择技能的弹窗**固定 P 档**（480×380）+ `data-layout="pick"`，候选**上下排**（`.script-pick-list`，一个技能一行、每张卡 = 价值表那一格；3 张正好不滚、1 选 1 居中、多于 3 张才在候选列表里滚），档位不随候选张数变；HUD 出战槽改**一行一个技能**（`scriptHudEquipCell` 走同一份卡面，原来那行「出战 N」小标签撤掉，槽号留在 `data-tag` / `title` 上）。**M8 起**它还拥有：**转化台面**（3 技能槽 → 问号结果槽，五条判定规则逐条照 `settle` 写；铜钱预览 `scriptConvertCoinRange` 只把服务端下发的 `catalog[id].price` 加起来算区间）；**士气 / 兵 HUD**（棋盘 HUD `#script-hud-morale` / `#script-hud-troop` 与整备面 `#script-loadout-morale` / `-troop` 同读一份 `run`）；**遗物与副本全局技能两栏**（棋盘 HUD 与整备面各一处，名字只读服务端 `run.relic_names` / `run.global_skill_names`，前端不查目录）。**2026-12-03 起它还拥有商店场景**：`#script-board-shop`（原型 `#shop-stage` 整棵树：篷布 / 招牌 / 灯笼 / 3×2 货架 / 遗物 / 货箱 / 柜台 + 「今日货单」/ 钱袋 / 收摊 / 收起）**替换地图**住在棋盘左区，右栏常驻；点价签 = 一条 `POST …/purchase`（单件、串行队列 `SCRIPT_SHOP_BUY_CHAIN`、无 busy 闸），铜钱飞行 / 技能彗星挂在 body 级 FX 层，收起 / 回地图都不清；满包 / 钱不够走同一张「缺 / 满」大纸签。六段音效住 `sfx-shop.js`（`SgsShopSfx`：tick / coin / bag / chime / paper / denied）。 |
| `script-editor.js` | **剧本编辑器**（M7 票 25）：实体列表 + 新建 / 编辑 / 另存为副本 / 重命名 / 删除 + 引用选择器；大节页 = 网格拖放 + 画边 + 解除连线 + 设边条件 + 边列表；问号池加权编辑；校验面板。**节点图不在这里画**（把库里的大节映射成棋盘体形状后调 `script-board.js:scriptGraphRender` 的 `mode: "editor"`）。ui-one-screen 票 07：两栏定幅（左 260dsu）+ 右栏三页签（详情 / 大节 / 校验，各自内滚），校验条目跳转的唯一口 `scriptEditorJump(loc)` **同时切页签与定位**（页签由字段所在 pane 决定，不按 loc 前缀猜）；**判据不在前端**：整库 / `revision` / 校验 `errors` / 引用点 / 连带删除的后果全部来自票 24 的 `/api/script-library…` 回包（D30 的删除执行在服务端）。**技能选择器**（`m7-script-polish` 票 01）：敌人模板 `initial_skills`（0~4、已加置灰）与技能池（可重复、`×N`）共用一套内联选择器，数据来自 `GET /api/skill-catalog`（229 条 = 225 条武将技能 + 4 条副本 NPC 技能，只读），按中文名 / 拥有者 / id 检索、**左键加入**；目录取不到 ⇒ 禁用 + 提示（不退回裸 id 输入）。**初始角色选择器**（M7 打磨批后续）：剧本 `roster`（恰好 3 名、不重复）与敌人模板技能选择器同形——`GET /api/hero-catalog`（122 名，**跨全部武将表、不看 `enabled`**；内置剧本 roster 里就有未启用的 `nengren`），按中文名 / 真名 / id 检索、左键加入第一个空槽、行尾删；保存时 `roster` 从**草稿**读（DOM 里没有手打 id 的输入框），每行带 `data-field-path` 供校验面板定位。**M8 起**大节页加**右键连线**：右键两个节点成边、再点一次取消（跨列不警告，spec Q1），房间表单把 `story || elite` 与 `scriptEditorCollect` 的载荷集合对齐（精英战的战斗编排不再被保存清空）。 |
| `script-values.js` | **技能价值表编辑面**（`m7-script-polish` 票 02）：`#view-script-values` 在 `#view-script-editor` **之后**，入口 = 开局页「剧本」面板的「技能价值表」键；`scriptValuesShow()` 进页取一次 `GET /api/script-values`（切槽 = 一条 `GET ?slot=k`，保存 = 一条 `POST /api/script-values/preset`，只读态 = 横幅 + 「放弃存档并解锁」）。225 格技能 + 6 条遗物：左键切换启用 / 禁用、右键循环四档稀有度，检索 / 六颗势力复选 / 全开全关 / 读数，5 个槽位键（★ = active）+「保存到槽位 k」。判据全在服务端回包（价 / 权重只展示、不可编辑；前端不另存常数）。进页把 `rows + relics` 按 id 填进 `state.script.catalog`（`desc` 原样来自服务端）——这是 `skill-tip.js` 的**第二目录来源**。**稀有度特效**（用户 2026-11-30 裁定 C 档）：`scriptValuesCell` 只给史诗 / 传说格挂 `sv-*` 装饰层（传说 = 整卡旋转 conic + 70% 纸面 + 常驻左→右扫光 + 2px 虹膜环；史诗 = 光晕）；`scriptValuesMountFx` 用 `IntersectionObserver` 只给列表视口内的格子加 `.is-live`，重铺时先 disconnect；`.off` / 页面隐藏 / 锁定 / `prefers-reduced-motion` 全部停，动画只碰 `transform` / `opacity`（静态成本口径见 `test_the_values_rarity_fx_is_visibility_gated_and_only_moves_transform`）。烟测前缀 `VT-`（`VT-01`…`VT-07e`）。**卡面已抽到 `skill-card.js`**（M7 打磨批后续）：这里只留宿主形状（`data-skill` / `data-kind` / `data-enabled` / `data-rarity`）与「右键循环稀有度」的编辑判据，稀有度材质 / 特效层 / 三行文字的绘制与可见性闸门都在卡面那一份。 |
| `skill-tip.js` | **技能详情浮层**（ui-one-screen 票 06）：一层全局 DOM（`#skilltip`，所有 `<main>` 之外）+ `document` 上的一组三条委托监听读 `[data-skill]`（宿主只加属性、不逐个挂监听）；跟随鼠标、贴壳边与**面板窗边**翻转（纯函数 `skillTipPlace(cursorX, cursorY, tipW, tipH, bounds)` 全 dsu、不读 DOM）。正文只来自目录行的 `desc`（服务端裁切结果），前端零正则、零第二份文案。目录行有两个来源：棋盘体 `state.script.board.catalog` **优先**，其次 `state.script.catalog`（编辑器 / 价值表进页填；棋盘 / 牌桌仍以棋盘体目录为准）。**skill-detail-ux 票 04/05**：除 `data-skill` / `data-effect-detail` 之外再认**主题宿主** `data-skilltip`（种类 `term` 术语 / `skill` 技能名 / `button` 技能按钮 / `note` 徽标 · 标签——名字 / 类别 / 正文都由宿主属性自带、不查目录），属性名只写一处 `skillTipHost(node, kind, {name, kind, desc})`（`data-skilltip` / `-name` / `-kind` / `-desc`，别的文件一律调它）；渲染走 `skillTipShowTheme`；`document` 上仍是那**一组三条**监听（宿主只加属性、不逐个挂监听），匹配次序 = `data-skill` → `data-effect-detail` → `data-skilltip`。 |
| `fx-stage.js` | **特效共享画布**（fx-layer-merge 票 01）：伤害 / 体力 / 技能墨字三张全屏层共用的**一张** canvas（`#t-fx-stage`）与**一条** rAF。三层在加载时各自 `fxStageRegister(name, {paint, active})` 登记绘制口，开演 / 收尾走引用计数式 `fxStageAcquire()` / `fxStageRelease()`（还有一层在演就不摘；全空才清画布、摘节点、停循环）。**合成次序固定** = 合并前的 DOM 次序（伤害 → 体力 → 墨字，后画的在上），住在 `FX_STAGE_ORDER` 一张表里、**不按注册顺序**；层上读数 `data-fx-stage-live`（在演的家族数）/ `data-fx-stage-paint`（最近一帧的绘制次序）。三家的队列 / 计时器 / 离屏舞台 / `data-*` 读数仍归各自文件，本文件只认 `paint` / `active`。排在 `session.js` 与三个特效模块之前加载（只依赖 `core.js` 的 `$`）。 |
| `session.js` | 会话生命周期与派生：`applyView` / `commitView`、事件回放 `stepPlayback`、舞台三组、live view、轮询（见下节）。**来源底行已退役**（stage-caption 票 03，用户 2026-11-26 裁定 Q3A）：`stageZoneLabel` 与 `STAGE_ZONE_LABELS` 都已删除，"谁对谁"搬到牌面题名；`describeStageGroups` 只剩**张数**（`处理中 N 张 / 展示 N 张 / 弃牌 N 张`，裁定 Q6 B）——两套人名口径（座位号 vs 真名）不许并存。**回放暂停**（damage-fx-natures 票 07）：`playbackHoldProbes` 登记表 + `registerPlaybackHold(name, probe)` / `playbackHoldReason()`，排下一步只走 `schedulePlaybackStep(base)`（`stepPlayback` 的收尾与 `applyView` 的新批首步都归这个口）——演出在播时按 `PLAYBACK_HOLD_POLL_MS`（120ms）轮询判据、冻结记录推进。**没有兜底上限、暂停路径不读墙钟**（票 09 / 用户 2026-11-10："把这个上限取消，3 档、4+ 档伤害时动画暂停，不允许动画期间进行任何事件"）——判据为真就一直等，故判据只许读**会自然清空**的状态。读数 `<html data-playback-hold>` = 原因串。**排播侧不认识任何具体演出**（不读 `damagePlays`、不认档位）：以后 回复体力 3 档 之类的重演出各自登记一条即可。**体力演出的两条钩子也挂在这里**（vital-fx 票 02 / 04）：`fireVitalEventsThrough(record)` 在 `applyRecordEffects` 之后（**回复读记录本身**：`hp_change` 的 `after > before`），`fireHpLossEventsThrough(record.seq)` 紧挨 `fireDamageEventsThrough(record.seq)` 的下一行（**失去体力读缓冲** `state.lifeLossEvents`、与伤害事件共用同一条 seq 游标）；两条盲刷路径（纯刷新 / 批尾兜底）都传 `Infinity`，真实次序由 `tests/test_web_static.py::test_the_playback_hooks_fire_in_damage_card_chain_death_order` 钉住（回复 → 技能 → 伤害 → 失去体力 → 卡牌语音 → 铁索 → 阵亡）。**skill-detail-ux 票 03**：技能条目的 `level` / `awakened` / `limited_used` / `state` 走显示事实的 `skills` scope（`[{seat, skill_id, fields}]`，`applyDisplayFact` 按 (seat, skill_id) 写回 `view.skills[]` / `players[].skills[]` 的既有条目）；`adoptSkillLists`（`adoptSkillEntries` + `SKILL_DYNAMIC_FIELDS`）批首只换清单结构、不抄这四格；`skillShownText` / `skillShownSegments` / `skillLevelKey` 是「当前级文案 or 默认完整描述」的唯一读口（服务端给 `levels` / `level_segments`，前端只查表、零解析）；`cloneLiveView` 连 `players[].skills` 条目一起深拷（事实写回不脏 `state.view`）。 |
| `candidates.js` | 候选索引的**只读**查询：`cardEntry` / `cardSelectable` / `isLegalCombo` / `autoCombo`；不重建索引。**自己区域的直选判据** `isOwnZonePick`（选自己的手牌/装备 ⇒ 牌面直选、不铺左下角面板；票 14）也在这里：形状只实现一份 `ownZoneSlotsVisible`（不读 `stepDialogKind`——亮牌判据会反过来调它）；**自家手牌面的合法性预览** `ownPickSlotDisabled` 读 `POST …/preview` 回包的 `disabled`（票 15：服务端用候选生成期那个枚举器现算"哪些槽位还在某个合法补全里"，前端**零花色推导**——票 09 的止损 `ownZoneSuitTaken` 已退役；消费点 = `card-face.js:cardFace` 置灰 / `options.js:toggleSlotPick` 拒点；去抖 90 ms + 版本号，失败 fail-closed 全灰），通道开关是载荷的 `pick_preview`；**亮牌否决的事实依据** `ownHandSlotsKnown`（面里的牌已在本人手牌快照里 ⇒ 不是观看授予；遗计 / 从讨的观看面不在手里，照旧开窗）；**跨座位公开区直选判据** `isPublicZonePick`（qunying 票 03a：`SELECT_CARDS` ∧ `spec.seats` 非空 ∧ 每槽 `ref.zone ∈ {equip, judge}` ∧ 牌面非空；先否决 `ownZoneSlotsVisible` ⇒ 与 `isOwnZonePick` **结构互斥**，同姿态只决定渲染路径、不裁决合法性；`spec.seats` 的语义前端**不解释**，只用"有没有"区分公开区面与老口径；形状只实现一份 `publicZoneSlotsVisible`（不读 `stepDialogKind`），`modal.js:isSlotPositionPick` 的兜底判据与它**读同一份**）。 |
| `card-view.js` | 卡面绘制（花色 / 点数 / 牌名 / 类型行 / 悬停全文），纯展示；**跟随鼠标的卡牌预览**（`showCardPreview` / `moveCardPreview` / `hideCardPreview`，层 `#t-card-preview`；用户 2026-11-07：装备 / 判定槽与武将牌上的牌区共用这一口，贴边翻转）。展示种类 `cardKind` 读服务端 `kind`，**判定区的转化牌**（qunying 票 02）先读 `converted` ⇒ 那张**实体牌**（`kind` 仍是 normal）此刻按产物显示、画「转」角标。`cardFaceNode` 自己不判可点（可点高亮 `.is-pickable` 的挂载点是 `interaction.js:cardChip` 与 `seat-view.js:miniSlotNode`，qunying 票 08）。**牌面卡底**（stage-caption 票 05 / 2026-12-04 卡面 v2）：`opts` 之外还有一条隐式契约——
`card.type` 命中 `CARD_ART_TYPES` 时挂一张 `<img class="card-art">`（`static/cards/<type>.png`，
**228×322 整张** = 卡面 114×161 的 2× 密度；生成脚本 `tools/build-card-art.py` 从无框原型图烘出
「宣纸框 + 画窗 + 装裱角」），贴满牌面且绘制在最底层；缺失时摘节点、不留破框。**卡面分类**
（`cardCategory`：基本 / 锦囊 / 延时 / 装备）只用于显示：`cat-*` / `data-category` 给样式的顶边色，
`suit+rank` 合成一枚 `cmark` 玉牌，`core.js:cardNameFontSize` 是「字越少字越大」的唯一判据
（牌名印全名、基准 23 号），底行在旧口径之外补类别名；右上角的类别朱印已于 2026-12-04
按用户口径删掉。清单与磁盘的漂移由
`tests/test_web_static.py::test_the_card_art_manifest_matches_the_files_on_disk` 核。**舞台题名**（stage-caption 票 03）：`opts.caption` 是服务端下发的分段数组（`{text, cls}`），这里只排版——`stageCaptionLines` 在**词边界**（token = 真名 / 牌名 / 技能名 / 动作名，连词「对」与目标粘成一个 token）上挑一次断点、最多两行、**绝不省略号**；`opts.tags === false` 是调用方可选的**关闭**开关（今天没有调用点——舞台卡自 bug-batch 票 01 起也画 `card.tags`，「定乱」才看得见）。 |
| `card-face.js` | 卡面状态的纯函数：选中 / 置灰 / 槽位、`isProvide` / `provideSlotIndex`。多张的自己区域面（业炎四色成本等）的置灰读 `candidates.js:ownPickSlotDisabled`（= 预览回包的 `disabled`，票 15）。**弃牌保留模式**（hand-stack 票 03）：可点 / 绿框 / 封顶读 `answer.js:discardPlan` 这**唯一派生**（单实现，`cardFace` / `toggleDiscardPick` / `buildAction` 三处同读）；`state.keepMode` 只是"按过键"，入口由 `discardKeepCap` 判（`0 < 留 < 弃`，`pending.pickable` 缺席即无入口），换询问时 `session.js:resetSelection` 与 `picks` 一同清空；不可弃置的牌在保留模式仍是常规 `.dis`（不叠半透明 / 去色）。 |
| `seat-view.js` | 座位卡的节点形状：武将块、判定 / 装备槽、状态类与悬停全文；**判定 / 装备槽的简略牌面**（`miniSlotNode`：牌名 + 花色点数；两个坐骑槽例外——票 26 起只画花色点数 + 本侧读数，不画牌名；转化牌右上角「转」；槽是否接点击由 `sideBlockRows` 的判据决定——自己的「提供一张 B」/「选牌面」/ 预发动 / **手选面里候选索引有的牌**（`equipCardPick`，改判窗口的装备区牌因此可点）/ **跨座位公开区直选**（qunying 票 03a：`isPublicZonePick` 为真时**任何座位**的装备 / 判定槽都可点，`miniSlotNode` 的点击走 `publicZonePickFace` + `pending.js:submitPublicZonePick`，点一张即提交面内位置）；装备槽**有牌时不写**武器 / 防具 / 攻马 / 防马，判定槽**同样只在空槽写**「判定」（qunying 票 08，2026-11-22 第三轮：有判定牌时不写「判定」，把那一格让给产物牌名 / 花色点数 / 右上角「转」）；槽里那份 `face.selectable` 还给可点的槽挂 `.is-pickable`（与手牌面同一个类）；悬停走 `#t-card-preview` 的常规卡面，**判定区的转化牌**（qunying 票 02）例外：牌面读投影补下的**产物**（牌名 / 花色点数 / `color`），右上角「转」，悬停走 `showSlotCardPreview` 画 `card.source`（源实体牌的完整牌面），`source: null`（纯虚拟产物）写「源牌：无」——缩略图读产物、悬停读源牌，身份键 `card_id` 仍是那张实体牌），横置的常态是武将块里的一块铁索画布 `chainMarkNode()`（`.chain-mark`，chain-death-voices 票 01 取代了旧的 `.chain-line` 虚线；画面由 `fx-chain.js:chainFxSync()` 在重绘后画进去），**武将牌上的牌区**（`heroZoneRows`，标签带张数与**悬停预览**——2026-11-07 起点击不再展开；非宿主悬停只给「牌面仅宿主可见」）与**标记行**（`markerRows`，与牌区同骨架异色、文本 = 名称×数量、悬停 = 来源 +（效果说明））都在 `fillHeroZones` 里铺。**护甲段**（W7 的第二条体力轴）：`hpBarNode` 读 `players[].armor`（`PlayerPublic` → `seat_display` 补下），`> 0` 时在血条右侧接 `.armor-segs` / `.armor-seg`；`0` 时**一个节点都不加**（DOM 与引入护甲之前逐字节同形，自己座位经 `table.js` 搬 `hp.children` 自动带上）。**双向距离读数**（yijiang-2014-round2 票 26）：`sideBlockRows` 读 `players[].distance_bonus.{attack,defense}`（投影 `effects.distance_bonus` 现算、`seat_display` 补下：主体侧 / 客体侧分别结算，**两侧不互相抵消**），**复用坐骑槽**——`attack` 归攻马槽、`defense` 归防马槽（没有坐骑牌也照样画在对应槽里；该侧 0 不画），并给该槽接 `.distance-bonus`（正负号恒写、`title` = 本回合距离修正）；两个坐骑槽不画牌名，**只画花色点数 + 本侧读数**（用户 2026-11-17 实机口径），布局 / 槽尺寸不变。**被废除（封印）的槽**由 `sideBlockRows` 读投影字段 `players[].sealed_zones`（`PlayerPublic` 下发；**票 03 起是槽 id**：判定 `judge_1..3`（`judgeSlotLayout` 的 `sealKey`，写成 `data-slot-key`；`data-slot="judge"` 仍是 `anim.js` 的落位锚点）+ 装备四槽）**逐槽**叠红色禁止角标（`markSealedZone` → `.zone-sealed` + `.zone-ban`，视觉照 `.skill.suppressed` 的 `.skill-ban`；**每个被废除的槽各画一个**，判定行 / 装备格本身不再画，**区域形状不变**；lukang-mobile 票 03 取代 lei 票 05 的"整区一个"）。**skill-detail-ux 票 04**：`fillHeroTags` 里带 `description` 的标签改走主题浮层 `skillTipHost(chip, "note")`（不再写原生 `title`；没有 `description` 的标签维持现状）；`markerRows` 未动。 |
| `table.js` | 环桌布局与表体渲染：`tableViewForRender`、`renderTable`、`renderProcessing`、`renderSkills`；座位交互态 `seatInteraction`（可指定 / 已选 / 必选，环上与底部面板共用）：手选目标、预发动座位步、**单选座位面**（`SELECT_OPTION` + `option_seats`），以及 **W1 的座位多选面**（`SELECT_OPTIONS` + `option_seats` 非空 ⇒ 池里的座位画可点、已选画 `tsel`；"能不能新选"的唯一判据 = `seatMultiPickable`，点击口也调它；已选 / 置灰集合每次渲染只算一份）。**手牌堆叠**（hand-stack 票 01）：**步长律** `handStackStep({count, available, cardWidth, gap})`（可用宽与卡宽**运行时量**、下限 `MIN_STEP` = **22**、只压缩不展开；`#t-hand` 挂 `--hand-step`，读数 `data-hand-step`）、**层级阶梯**（未选 1 / 已选 2 / 悬停 3 / 翻页键 6）、**滚位保留**（重建手牌前后存 / 取 `scrollLeft`）、翻页**一次翻一页**（`handPageStep` = `max(3 张牌距, 可用宽 − 一张牌宽)`；只有步长触底 22 且仍溢出才出现 `.hand-nav`）。**skill-detail-ux 票 04**：技能按钮的悬停宿主是 `skillButtonTip`（`skillTipHost(..., "button")`：头部 = 技能名 + 类别、正文 = `skillShownText`，与详情行同一份文本），**不再写原生 `title`**（`aria-label` 保留）；`renderTable` 末尾多调 `syncHeroDetail()`（已开的详情窗按指纹重画，见 `hero-detail.js`）。 |
| `effects.js` | 动效层：目标线、行动者高亮（`.acting`）、体力闪、技能名飘字 / 白光；寿命判定是纯函数。**伤害演出与音效都不在这份文件里**（票 08 / 09 已抽走）：它只提供三个「读真实布局」的小工具给 `damage-fx.js` 借（`rectOf` / `heroBlockFor` / `descendantWithClass`，`stageNow` 来自 `session.js`），反向**零调用**——版式重检由 `table.js:renderTable` 显式调 `damageDropStalePlays()`、换局清场由 `session.js:commitView` 显式调 `clearDamageFx()`（票 09 把这两个反向钩子挪到了调用方）。**`hp_change` 仍由本文件的 `applyRecordEffects` 处理**（`flashHeroHp` 的 0.4s 兜底闪一个字没动）；体力演出只是在那次调用**之后**由 `session.js:stepPlayback` 紧接着排一条（`fireVitalEventsThrough(record)`，判据 `after > before`）——本文件不认识 `vital-fx.js`，反向仍是零调用（vital-fx 票 02 / 04）。 |
| `damage-fx.js` | 伤害演出的**排播 + 座位几何 + 画布生命周期**（damage-fx 票 09 从 `effects.js` 抽出）：`state.damageEvents` 队列 + `fireDamageEventsThrough(seq)`（与技能事件同一条 seq 游标；`null` / `NORMAL` / `THUNDER` / `FIRE` / 未登记属性都播）；**`nature` 一路带走**——`event.nature` → `damageFxPlanFor` 的 `plan.nature` → `startDamagePlay` 的 `play.nature`（下游只读 `play.nature`，不再回头读 `event`）→ 排播闸门 `pumpDamageQueue`：**重演出（3 / 4 档，也就是会暂停回放的那些）串行且独占牌桌**——一条播满自己的 `total` 才接下一条，摘层时由 `finishDamagePlay` 续泵（票 08，用户口径"我的演出彻底结束后才继续下一个事件"）；**轻演出（1 / 2 档）**仍相邻错开 120ms、并按**该属性自己的 cap**（`damageFxCapFor(nature)`：票 02 起按属性读 `anim.ini` 的并发表 `damage_fx_concurrency` / `..._thunder_concurrency` / `..._fire_concurrency`，1~8、缺省 3，钳在读者侧，**调用时**才解析 `animTiming`——`anim.ini` 是页面启动时异步载入的）并发；cap 是**该家族的排队上限**（在播 + 排队，票 08 起判在入队处 `fireDamageEventsThrough` → `damageFxPendingOf`，超出丢掉——串行后"同时在播"恒为 1，按在播判 cap 等于失效）→ `startDamagePlay` 用 `heroBlockFor` 量两张武将块的矩形（`source == null` 时剑光把来源挪到画面外；雷电则交 `src: null` 走天降）、取 `.hp-bar`（自己的座位 `#t-self-hp`）的下沿当飘字硬线，按 `damageFxRendererFor(nature)`（**唯一**的分派查表）选画面模块（剑 / 雷 / 火）交给它的 `create(…, {profile: "game", bare: true, amount, stage, view, numberKeepOut})`；`play.nature` 是下游唯一判据，在播上限走唯一的 cap 口 `damageFxCapFor(nature)`；**画布生命周期**也在这一层（`#t-damage-fx` 里只有一张可见 canvas、离屏舞台按槽复用且**数量随在播数增长**（票 02 起不再假定 3 张）、到 `duration` 摘层、版式变了（两张牌任一矩形变）作废、换局清队列）；无属性 3 / 4 点档给 `#table-shell` 挂灰阶滤镜窗口，火 / 雷改挂 `.fx-flash` 着色子层（`damageFxFlashSpec`，**不是** `filter`）；窗口**从哪一刻开始**也由家族表说（`screenAt`：剑 / 雷对准命中 `IMPACT`，火对准爆炸 `BLAST`——3 档爆燃 / 4 档天陨，箭串中途不闪）。**依赖方向单向**：借 `effects.js` 的 `rectOf` / `heroBlockFor` / `descendantWithClass` 与 `session.js` 的 `stageNow`（调用时解析）⇒ 清单里排在 `effects.js` **之后**、`sfx-ui.js` **之前**（音效读它的纯读口）。**回放暂停**（damage-fx-natures 票 07）：3 / 4 档在播时文件末尾向 `session.js` 的登记表放一条只读判据 `damageFxPlaybackHold()`（`variant >= DAMAGE_FX_HOLD_MIN_VARIANT`，家族无关；返回原因串 `damage:<最高在播档>`），于是演出窗口里记录流冻住——**只借同一个方向的口**（本文件 → session.js 的 `registerPlaybackHold`），排播侧仍不读 `damagePlays`、不认档位。层上读数 `#t-damage-fx[data-damage-fx-hold]`（`"1"` / 空）。 |
| `vital-fx.js` | 体力演出（**失去体力 / 回复体力**）的**排播 + 座位几何 + 画布生命周期**（vital-fx 票 02）。与 `damage-fx.js` **同姿态但独立一层**（spec §硬约束）：自己的家族表 `VITAL_FX_FAMILIES`（`renderer` / `fallback` / `holdsAt` / `cap` / `stagger`）、自己的 cap 口 `vitalFxCapFor(family)`（`anim.ini` 的 `hp_loss_fx_concurrency` / `heal_fx_concurrency`，1~8、缺省 **2**、钳在读者侧、调用时才解析）、自己的队列与闸门，**不许**调 `damageFxNatureKind` / `damageFxRendererFor` / `damageFxCapFor`。**两条事件源**：失去体力走票 01 的缓冲 `state.lifeLossEvents`（`fireHpLossEventsThrough(seq)`，与伤害事件**同一条 seq 游标**、紧挨它的下一行）；回复走**记录本身**（`fireVitalEventsThrough(record)`：`hp_change` 里 `after > before`，在 `applyRecordEffects` 之后调）。闸门 `pumpVitalQueue`：轻演出（失去体力全档、回复 1 / 2 档）相邻错开 120ms、按**该家族自己的** cap 并发；重演出（**回复 3+ 档**）**串行且独占牌桌**（一条播满 `total` 才接下一条，`finishVitalPlay` 续泵）；cap 是**该家族的排队上限**（在播 + 排队，入队处丢队尾）。**时停按家族**（本 effort 唯一真源在家族表的 `holdsAt`）：失去体力 `Infinity` = **永不冻**、回复 `3` = 3+ 档冻；`vitalFxPlaybackHold()` 返回原因串 `"heal:3"`，登记进 `session.js:registerPlaybackHold("vital", …)`，**在播表 + 队列都算**（串行交接的缝隙不许漏冻）。**画布**：`#t-vital-fx` 里只有**一张**可见 canvas（跨演出复用、闲置摘掉），离屏舞台按槽复用、数量随在播数增长；摘层用 `create()` 的 `duration`；回复同座位 500ms 内新的提前收掉旧的。**收尾钩子**：`table.js:renderTable` 末尾 `vitalDropStalePlays()`（紧挨伤害那条，按目标块矩形判版式）、`session.js:commitView` 换会话 `clearVitalFx()`，`state.lifeLossEvents` 仍由 `commitView` 清。**没有整屏闪**：不挂 `filter`、不碰 `.fx-flash`（素材页也没有）。单向借 `effects.js` 的 `rectOf` / `heroBlockFor` / `descendantWithClass` 与 `session.js` 的 `stageNow`；音效四个调用点 `vitalSfxStart/Stop/Tick/StopAll` 在 `sfx-ui.js`。**失去体力**（票 03，`fx-hp-loss.js` / `sfx-hp-loss.js`）与**回复**（票 04，`fx-heal.js` / `sfx-heal.js`）四个模块都已就位；任何一个缺件 ⇒ **不播、事件仍被消费**（与雷 / 火同姿态，`flashHeroHp` 的 0.4s 闪照旧兜底）。 |
| `preactivation.js` | 预发动清单、转化技来源模式、清单到 Action 的组装；**步类型**只读服务端下发的 `Step.kind`（`preactivationStepKind`：选牌 / 座位 / 选项是规则级事实，不按 `pool[0].options[0]` 猜——目标由牌名决定的空行排最前时会猜错；yijiang-2014-round2 评审 Fix 2）；选项步的**置灰不可选**（`preactivationDisabled` 读 `StepPool.disabled`，画 `.dis` + 不接 click；票 04 §3）；多来源步的**合法来源组合**（`preactivationGroups` 读 `Step.groups`：卡面 / 「提交」两处同一判据，凑不成一组的来源既选不出也交不出；huo-mobile-batch 票 10）。**交互面按步骤形状分派**（table-ux-overhaul 票 08 / spec §2 Q12）：座位步 / 选牌步是**牌桌表面**（控件区**不铺任何按钮**：票 08 起不铺座位按钮、票 16 起连步骤 chip 行也删了——座位与牌都在牌桌上点，当前是哪一步只由提示行那句问法表达，回到第一步走「取消」）；选项步 ≤2 项住控件区按钮、≥3 项或复选才开窗（`preactivationDialogKind`，`modal.js:dialogWantedKind` 的唯一预发动分支）。**自动推进**：`preactivationShouldAutoAdvance`（有预览通道：回包的 `can_advance` / `cursor` / `next`）、`preactivationAdvanceNow`（没有预览通道：清单形状）、`preactivationAdvanceAllowed`（这一步能不能走 / 「提交」在中间步的可点态）、`preactivationSubmitAllowed`（整条清单能不能交；最后一步填完只亮「提交」；**「能不能交」的唯一判据**——提交键可点态 / 页脚未就绪原因 / `buildPreativationAction` 同读，票 16 收单源）；取不到候选一律不推进（fail-closed）。**取消 = 回第一步**：`resetPreativationProgress` 是唯一复位点（答案 / 光标 / 预览态 / 转化模式 / 焦点 / 已选牌与选项 / 折叠态），`preactivationAtFirstStep` 决定「已是第一步 ⇒ 退出 / 放弃」。 |
| `interaction.js` | 点选：卡面芯片、点牌设焦点、点座位选目标、弃牌点选；**卡面芯片的「此刻能点」高亮**（qunying 票 08：`cardChip` 按 `usable`（手牌 = `cardFace().selectable`）给 `.is-pickable`，与牌桌槽位同一个类、样式只住 `style.css`）；**座位多选面的点选**（W1：`toggleSeatMultiPick` —— 点一下选中、再点取消，已选集合住 `state.selectedTargets`，因此重绘 / 轮询不丢；置灰与封顶判据走 `table.js:seatMultiPickable`，不在这里另抄一份）。 |
| `pending.js` | **询问面的生命周期**（table-ux-overhaul 票 07；票 08 起还管「提交」键的两档语义 `submitLeftAction`：预发动中间步 = 确认这一步、最后一步 = 确认发动，以及 `cancelOrClear` 的「取消 = 回第一步 ⇒ 再取消才退出 / 送 Pass」级联）：`resetAskSurface`（**唯一**清询问面的实现：`#t-prompt` / `#t-target-hint` / `#t-dialog-hint` 镜像 / `#t-skill-hints` / `#t-choice` / `#t-options` / `#t-prompt-skills` + 复位 `#t-context` 的归属说明）只有三个调用点——`blankAskSurface`（起播）、`renderPending` **头部**、`session.js:commitView` 的终局分支；`#t-choice` 的唯一写入口是 `setAskChoice`（带序号 + 判定类文案 8s 兜底寿命），清除走 `resetAskChoice`。询问面**渲染**：按种类分派到专用面、提示条右端动作、取消 / 不支持面 fail-closed；提示条右端动作、取消 / 不支持面 fail-closed；涉猎的结果态门闸（`state.suitResult`）；**同一时机的激活面**（`renderActivationFace`：一条 `SKILL_ACTIVATION` 有 ≥2 条 `ActivateSkill` 候选时铺"选一条发动"的逐技能行 + 末条「都不发动」，退出判据是候选里的 `Pass`；选中哪条就按 `activation_preactivations[skill_id]` 进它自己的清单，没有清单则一击即提交；`skill-face` 只在这个形状出现，单候选面仍走直提态）；**行名的三级回落**（zhujun 票 05）：候选 id 不一定是武将面上的技能——标记自身效果（`*_mark`）与破军归还（`*_return`）不在 `view.skills` 里（`build_skills` 刻意不列标记载体）⇒ 服务端在同一份载荷里发 `activation_names`（`{skill_id: {name, description}}`，名字走 `_skill_display_name`、描述取 `descriptions.json` 原文），前端按 `activation_names` → `view.skills` → `skillActionName` → skill id 回落；**两行观看手牌的出口**（票 93：非应答者也画两行位置、空选择面的"只能放弃"明话；「提交」只在 `picks` 凑满 `spec.total` 下限时可点，左端取消只清本地选择、右端「放弃」送候选里的 `Pass`）；**未知区域弹窗的两档**（`cap===1` 一击即提交 / `cap>1` 点选 +「提交」，判据 `isUnknownZoneMultipick`；票 06）；**跨座位公开区直选**（qunying 票 03a：`renderKind` 的 `public-zone-pick` 档——与 `own-zone-pick` 并联、排在 `SELECT_CARDS → slots` 之前；不铺槽位块，牌桌上的槽位就是选择面，点一张即提交，`renderPublicZonePick` 只给文案 / 按钮态）；**座位多选面**（W1：`renderKind` 的 `seat-multi` 档 —— `SELECT_OPTIONS` ∧ `option_seats` 非空 ⇒ 牌桌上点多个座位、一次提交，本地集合 / 区间 / 置灰 / 提交可点态分别住 `seatMultiChosenSeats` / `seatMultiFloor` / `seatMultiCap` / `seatMultiHint`（置灰集合 = `seatMultiDisabledSet`）；排在同类的 `multi` 档**之前**，绝不能落到 `multiChoice` 弹窗）。**2026-11-30 起提示区只留正文**：`#t-prompt-skills`（可发动技能按钮组）与 `#t-skill-hints`（`【技能名】牌面逐字`）都不再铺（右侧技能区的按钮 + 高亮已够用）；`#t-prompt` 那一行可以被`prompts.js:promptAskForPending` 按 `<skill_id>.ask` 覆盖（主提示行的「改这段文案」）。**弃牌保留模式的入口**（hand-stack 票 03）：`renderDiscard` 在提示区**左侧的选项位** `#t-options`（不是右端按钮堆）append `.opt.proto-keep` 按钮，文案自带张数（`改为选要保留的牌（4 张）` / 反白 `.is-on` 后 `改为选要弃置的牌（8 张）`），出现条件 = `pending.pickable` 在场且 `0 < 留 < 弃`；点击切 `state.keepMode` 并清空 `picks`，提示行 / 页脚跟着改口径。 |
| `options.js` | 选项按钮组、选择面槽位、「提供一张 B」、Action 文案与右端动作下标；**多选勾选面**（`renderMultiSelect`：逐项勾选、置灰项 `.dis` 且点不动，本地勾选住 `state.multiSelect`，提交由 `answer.js:multiSelectAction` 拼出候选里那条 `SelectOptions`；jie-feng-batch2 票 01a；**座位**选项不走这一面，见 W1 的 `seat-multi`）；**计数式分配面**（`renderDistribution`：逐座位计数 + 「重置」，本地计数住 `state.distribution`；huo-shenzhouyu-mobile 票 05）；**未知区域弹窗的两档**（`cap===1` 一击即提交 / `cap>1` 点选 +「提交」，判据 `isUnknownZoneMultipick`；票 06）。**提示区不再铺卡牌选项**（用户 2026-12-19）：`renderSlots` 的卡牌 chip 块已删，唯一写入口只剩 `renderUnknownZone` / `renderReveal` / `renderSuitPick` / `renderWatchRows` / `renderHeroZonePick` 这些窗口模板；`option_cards`（【维清】②，`SELECT_OPTION` 不是 `SELECT_CARDS`）仍走 `renderOptionCards`：弹窗正文里把 `revealed` 画成**可点卡面**（`cardFaceNode`，`option-card` 类），点一张 = 提交该项——单张记录也走（`pending.js:renderKind` 在「单选项确认」之前认领成 `options`）。 |
| `reveal.js` | 亮牌模板（五谷 / 遗计复用）与目标条；**按花色取牌**（涉猎：一行式、同花色置灰、2.5 秒结果态 `renderSuitResult`）；**两行观看手牌**（票 93：`renderWatchRows` = 上行目标手牌 / 下行自己手牌，`cardFaceNode`（连 `card.tags`）画、同花色置灰（两行一起算、复用 `suitSlotState` 的 `spec.max_per_suit`）、点牌切换 `picks`（升序）；空选择面画 `revealed` 的整副手牌、只留「放弃」）；**带观看授予的选项步**（韬·刘备【义起】：`SELECT_OPTION` + `revealed` ⇒ 选择型弹窗里牌面只读、3 个类型按钮同窗，`options.js:renderOptionButtons` 画牌）；判据仍住 `modal.js`。**视图级五谷状态**（table-ux-overhaul 票 18 / 服务端 D 方案）：`revealData` 的数据源优先读 `viewHarvestState(pending)`（= 服务端每一次视图都下发的 `view.harvest`，与 `pending.harvest` 同一份派生，**链键不一致不认**），询问载荷兜底；`harvestFingerprint(harvest)` 是「这一拍要不要重画」的唯一指纹（键 + current + 每张牌的获得者 + 目标条四态，同一份状态不重画）。**逐目标暂停的空窗**（table-ux-overhaul 票 19）：`harvestStateWithoutPending()` 回答「**没有询问**时亮牌窗还该不该显示」——读 `view.harvest`（有亮牌且 `active !== false`），**刻意不要求 `current`**（最后一名目标取走后没有当前目标，那正是「全部拿完」那一帧；询问面的 `isHarvestActive` 仍是旧口径，两者不是一回事）。名字说的是「没有询问」，**不是** `poll()` 的空转分支（那是「没有新记录」）——两者容易混，`pending.js` 的提示行也读它。 |
| `pindian.js` | 拼点弹窗（huo-taishici-xunyu 票 04）：`pindian` delta → **全场可见的只读结果面**（左 1 个固定槽 = 发起者的拼点牌，右 1..N 行 = 各被拼点者的牌 + 赢 / 没赢 / 都没赢）。判据只看 `delta_type`（不认技能 id / 座位）；`applyPindianDelta(record)` 由 `session.js:stepPlayback` 每条记录调一次，`PINDIAN_HOLD_MS = 3000` 排一次计时器；不进 `stepDialogKind`、不挡牌桌、没有提交按钮。**生效点数**（tao-caocao 票 03）：delta 带 `ranks` 时每个玩家块多画一行 `.pindian-point`（「点数 N」）——牌面点数被技能调过之后两者不同，前端**不比较、不自己加**，数字原样来自服务端；旧记录没有 `ranks` ⇒ 一行都不画。 |
| `modal.js` | 询问弹窗框架与武将详情壳：`selectionEnabled`、`stepDialogKind`、`DIALOG_KINDS`（含涉猎的 `suit`、计数式分配的 `distribution`、多选的 `multiChoice`（jie-feng-batch2 票 01a：判据只看 `pending.kind === "SELECT_OPTIONS"`，但**排除座位多选面** —— `isSeatMultiStep` 为真时返回 `null`（牌桌表面），见 W1）、两行观看手牌的 `watchTwoRows`）、`dialogDisablesPass`（亮牌步带 `Pass` 时可放弃）；**两行观看手牌的判据**（票 93：`isWatchTwoRowsStep` 读载荷形状——`SELECT_CARDS` ∧ `spec.max_per_suit` ∧ 槽位恰好跨两个座位且含询问者；空选择面只认服务端 `dialog` 标记，`syncDialog` 对非应答者也开窗）；**展示武将牌的选项步**（票 08：`.hero-card` 正文段 = 副标题「第 k/m 张」+ 武将块 + 带描述的选项行，复用 `choice` 外壳，不新增第七种 kind；判据 `isShowHeroCardStep` 只看载荷 `hero_card`）；**带解释的选项步**（zhujun 票 03：判据 `isDescribedChoiceStep` = `SELECT_OPTION` ∧ 无 `option_seats` ∧ 无 `hero_card` ∧ `option_details` 至少一行有非空 `description`；正文 `renderDescribedChoiceBody` 复用同一套 `.hero-card` + `heroCardRowNode`（**没有**副标题 / 武将块），行文本 `row.text || optionText(...)` 让服务端把声明行的 `text` 留空、中文名仍只住 `options.js:OPTION_LABELS`；标题读 `pending.context.requirement`；首个载体 = 整肃三选一）；**同一时机的激活面**（`isActivationFace`：候选里 ≥2 条 `ActivateSkill` ⇒ 复用 `choice` 外壳、标题「选一条发动」；进入某条技能的清单后按本地态让位给牌桌表面）；**未知区域弹窗的两档**（`cap===1` 一击即提交 / `cap>1` 点选 +「提交」，判据 `isUnknownZoneMultipick`；票 06）；**位置窗口兜底**（用户 2026-12-19：`isSlotPositionPick` 排在全部专用模板之后——不能直选的 `SELECT_CARDS`（排除 `ownZoneSlotsVisible` / `publicZoneSlotsVisible` 两档牌桌直选、`provide_type`、`arrange`）一律落 `DIALOG_KINDS.unknown` 的位置窗口，提示区不再铺卡牌选项）；**亮牌窗的对称否决**（票 09：`isRevealStep` 先问 `ownHandSlotsKnown`——牌面已在本人手里 ⇒ 牌桌直选；服务端那侧的真源是 `projection.py:_own_hand_face`）。**视图级五谷状态的重画口**（table-ux overhaul 票 18）：`repaintRevealFromHarvest(harvest)` —— 亮牌窗开着且链键 == `reveal:<view.harvest.key>` 时，用**同一个** `renderReveal` 按 `view.harvest` 重画（持久展示写 `#t-dialog-reveal`、正常取牌写 `#t-options`）；**不清本地选择**（不调 `resetSelection`）、不动折叠与只读判据。**逐目标暂停的窗寿命**（table-ux overhaul 票 19）：`dialogRevealSource()` 是亮牌窗的数据源——有询问用询问（交互面），**没有询问**但 `view.harvest` 还活着时用那份视图级状态（`reveal.js:harvestStateWithoutPending`）；`syncDialog` 的空闲分支（`pending === null` 且五谷帧还活着）据此把窗口**保持打开**（键仍 `reveal:<harvest.key>`、`persistent = true` ⇒ 不暗化、正文在 `#t-dialog-reveal`），下一次提交（`renderPending` → `syncDialog` → `updateDialogDom` → `applyDialogContentMode`）就按新 `view.harvest` 重画；`view.harvest` 变 `null` 的那一拍照旧收窗。标题走 `dialogTitleSource(kind)`（只有亮牌模板读那份「只有 harvest」的最小载荷，其余模板仍读 `pending`）。 |
| `avatar-appearance.js` | **技能外观组件**（shan-baozuoci 票 05）：带 `appearance` 声明的技能（本轮只有**化身**）的数据面渲染器与只读检视窗。`renderAvatarAppearance(appearance, {container, interactive, pending})` 是**唯一**渲染器，两行面：第一行 = 手里每一张化身牌（`#t-avatar` 外层的 `.avatar-cards`，横向滑块、选中牌只切换第二行）、第二行 = 该牌的技能 + `descriptions.json` 全文（`.avatar-skills`，纵向滑块；高度全由 CSS 钉死在 `.avatar-view` 上，切换不变形）。**只读面**（`openAvatarAppearance(skillId)`，入口 = 技能按钮的中键 `auxclick` 与按钮区的「只查看」）画进 `#t-avatar-modal`（自己的遮罩 + 关闭 + ESC，与弃牌堆面板同姿态）：技能行是 `div`、**连监听都不接**（"点技能无任何效果"是结构事实）；**发动面**（`modal.js:applyDialogContentMode` 的 `avatar` 分支）画进 `#t-options` 再搬进询问弹窗正文：可点的行是 `button`、点了 `submitAvatarSkill` → `submitDialogChoice`（点技能 = 直接提交，Q2），`eligible === false` 或不在 `selectable` 里的行画 `.dis` + 「不可选」（Q4）。判据全是**载荷**（`appearance.kind` / `eligible` / `selectable` / `current`），前端零规则推导；数据源 = `tableViewForRender()` 的 `view.skills`（`build_skills` 的产物），`syncAvatarAppearance()` 挂在 `table.js:renderTable` 末尾（关着时 no-op，数据没了就收窗；走的是 `stepPlayback` 每一步都调的那条真实重绘路径）。**带外观组件的技能按钮不置 `disabled`**（`table.js:renderSkills`）：禁用的 `<button>` 在真浏览器里收不到任何鼠标事件，中键就没法开它——左键仍没有处理器（这类技能不可发动），中键 / 「只查看」才是入口。 |
| `hero-detail.js` | 武将详情正文（技能清单）与开合绑定；**M8 起**正文还画**本轮资源两栏**（`detailRunColumnsSection`：遗物 / 副本全局技能，只在"自己的座位 + 这一场确实是从棋盘进来的剧本战斗"时出现），名字只读棋盘体 `run.relic_names` / `run.global_skill_names`（服务端显示名真源，票 13），前端不查目录、不带效果推测。**技能行徽标** = `detailSkillLifecycle`：限定技「已用 / 未用」、觉醒技「已觉醒 / 未觉醒」、可升级技能「N级」（bingshi-shi-zhonghui 票 05；只读服务端下发的 `level` / `level_max`，缺 `level` 按 1 级；没有 `level_max` 的旧载荷 / 普通技能不出字）三档共用同一个 `.skill-life` 徽标位，不新增 DOM 形状。首个可升级载体 = 势钟会【克昌】（票 11）：2 级**没有**座位标签（`SkillDef.badge` 为空、不进 `BADGE_PROVIDERS`），等级只在这条详情徽标上显示。**skill-detail-ux 票 04**：行内正文读 `skillShownText` / `skillShownSegments`（术语段 `span.skill-term` + `skillTipHost(..., "term")`，普通段 `textContent`）；技能名只在「行内文本 ≠ 默认完整描述」时挂 `.has-tip`（实线下划线，悬停出 `description`）；徽标（☆ / 已用 / 已觉醒 / N级 / 失效 / 失去）的 `title` 退休 → `detailBadgeTip`（`skillTipHost(..., "note")`，`aria-label` 保留）；`syncHeroDetail()` 按 `heroDetailFingerprint` 判要不要重画（没变不碰 DOM、保留 `.detail-text` 滚动）；`N级` 徽标字号 / 行高（12 / 22 dsu）住 `battle-ui.css` 的 `.skill-life.level`。 |
| `arrange.js` | 排列面双行布局（观星自由切分 / 恂恂固定切分）：移动判据（插入 / 固定切分跨行互换）、拖拽落点（指针过牌面中点即"之后"）与落点预览（占位格让道 / 交换高亮）、提交载荷。 |
| `answer.js` | 倒计时三色、`buildAction`、`submitAction`（`POST …/answer`）、`clearSelection`；多选面共用的查找实现 `selectOptionsAction`（勾选 `multiSelectAction` / 座位 `seatMultiAction`，右端「放弃」仍是候选里那条 `Pass`）；三个前端代答例外（观星 `ARRANGE` / 涉猎 `suit` / 计数式分配 `DISTRIBUTE` 到点提交当前选择）；涉猎提交后的 2.5 秒结果态。 |
| `log.js` | 事件流三档（简易 = 服务端叙事 / 完整重点 / 完整全部）。**滚动窗口**（table-ux-overhaul 票 01）：`LOG_ITEM_LIMIT = 500`——两条追加口（`appendNarrativeEntry` / `appendLog`）共用 `trimLogItems()` 从头部摘，`trimStreamState()` 用**同一个上限**裁 `state.logRecords` / `state.narrative`（`narrativeShown` 是下标、跟着前移）。滚动条贴底逻辑与 `appendLog` 的渲染形状都不变。 |
| `replay.js` | 回放页：录像列表、按记录重建座位全区（含 `armor_change` 的护甲值——从 0 起逐条 `after` 重建，`> 0` 才在座位行里写「护甲 N」）、询问面板与播放控制。 |
| `anim.js` | 飞行层（U4-01）：`(reason, to_zone, from_zone)` 分类表、起 / 落点锚点、`anim.ini` 时长表载入、飞行器生成；阶段 / 回合飘字（U4-04）的 `#t-anim-phase` 层与 `animPlanPhase` 也在这里；`durationOf(record)` 是节奏公式（票 02）的只读时长口。**装备牌（shan-shenzhaoyun 票 06 / spec D9）**：分类表多一条判据轴 `equipment`（`{reason:"USE", to:"processing", equipment:true, kind:null}` = 使用段不飞；`{reason:"USE", to:"discard", from:"processing", equipment:true, kind:"discard"}` = 取消 / 无效收尾飞弃牌堆），判据 `animEquipmentUse` 只读载荷（`CardRef.slot` 非空 = 装备，且不是转化来源组——`processingProductFor` 有产物就不是"使用装备牌"），**不按牌名名单**；被抑制那一段把该牌的**手牌锚点 + 座位**记进短命表 `ANIM_HAND_ANCHORS`（寿命按会话 / `seq` 窗口判、不读墙钟；落位 / 弃置即消费），置入装备区与取消收尾那一条从它起跑；落位飞行发起处响一声 `voices/equip.mp3`（唯一调用点）。 |
| `fx-core.js` | 无属性伤害演出的**画面**：`SgsDamageFX`（纯 Canvas 2D，零依赖、零请求、不接管 DOM）。四档 `VARIANTS`（伤害值 / 剑光粗细配色 / 刀痕 / 屏闪 / 劈屏）；两档时间轴——`export`（素材库 12s，`?still` / `?export` / `renderAt(t)` 走这条）与 `game`（牌桌：19 个 `damage_fx_*` 键来自 `anim.ini`，缺键回退 `DEFAULT_TIMING`，四条钳制含 `total ≤ MAX_TOTAL_MS = 2200`；另导出由那张表的键生成的 `TIMING_FIELDS` / `TIMING_KEYS`——六个时长字段名的**唯一真源**，`damage-fx.js` 的读取面与 `test_web_static` 都从它派生，票 10）。入口 `create(canvas, {variant, profile: "game", timing, amount, stage, view, bare, numberKeepOut})` 与 `gameTiming(variant, raw)`；牌桌档 `bare: true` 只出剑光 / 刀痕 / 墨点 / 飘字（宣纸底与样例武将牌不画）；命中白闪的档位闸门是 `!bare || variant.dmg > 1`——牌桌 1 点档**没有**整屏白闪（票 06），导出档照旧，且它与 3 / 4 点档的**灰阶窗口**是两套效果。 |
| `fx-thunder.js` | **雷电**伤害演出的**画面**：`SgsThunderFX`（纯 Canvas 2D，零依赖、零请求、不接管 DOM）。与 `fx-core.js` 同形：`create(canvas, {variant, profile, timing, amount, stage, view, bare, numberKeepOut})` / `gameTiming(variant, raw)` / `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS`。`profile: "export"` 照素材页 5~6 秒链（node 探针逐帧导静帧），`"game"` 读 `anim.ini` 的 `damage_fx_thunder_<档>_<字段>`（**21 键**；`flash` 取代剑光的 `split`，**五条钳制**含 `total ≤ 4500`——4 档是 **4.5 s 两段**时停演出，命中之后的雷云 / 天雷 / 爆炸由独立的 `boom` 键给（与火同形），1–3 档没有 `boom`、仍按 `total - impact` 摊且磁盘值仍是 1400 / 1500 / 2000；屏闪仍对准命中 `IMPACT`）。`stage.src === null` ⇒ **无来源天降**（雷从画面上方进入、不画来源雷印）；`bare: true` 只出特效、不画宣纸底与样例牌，整屏白闪**不在画布内**画（由排播层挂 `.fx-flash` 着色子层）。**零依赖**，清单里紧跟 `fx-core.js`、排在 `sfx.js` 之前。 |
| `fx-fire.js` | **火焰**伤害演出的**画面**：`SgsFireFX`（纯 Canvas 2D，零依赖、零请求、不接管 DOM）。与 `fx-thunder.js` 逐字同形：`create(canvas, {variant, profile, timing, amount, stage, view, bare, numberKeepOut})` / `gameTiming(variant, raw)` / `DEFAULT_TIMING` / `TIMING_FIELDS` / `TIMING_KEYS`。`profile: "export"` 照素材页 4.9~6.2 秒链（火印 → 火羽连珠 → 火星 / 焦痕 → 3 档爆燃 / 4 档天陨；node 探针逐帧导静帧），`"game"` 读 `anim.ini` 的 `damage_fx_fire_<档>_<字段>`（20 键；`flash` 取代剑光的 `split`）。**两套字段**：1 / 2 档是 `total / flight / impact / fade`（轻演出，游戏照常走），3 / 4 档是 `total / flight / impact / **boom** / strobe / flash`——`boom` 是**爆炸 / 陨星那一段**的时长（从最后一支箭钉住算），这两档是**时停演出**（回放在整段里冻住，与雷的 3 / 4 档同一个口径），`total` 因此可以到 4.5s（`MAX_TOTAL_MS = 4500`，比雷宽）。牌桌档不是另画一套：`gameTiming` 把素材页的整条链按锚点压到 ini 的秒数上并返回 `warp`，`draw(t)` 先把演出自己的秒数映射回素材页秒数再画（spec「等比压下来」的机械化版本）；1 / 2 档的锚点是命中 / 焦痕淡出 / 收尾，3 / 4 档是命中 / 最后一击 / 爆炸（4 档还会先给流星约 0.6s 的下落）——**尾段整段等比压进 `boom`**，不再被箭串挤。`src === null` ⇒ 沿用**剑光**先例（来源整块在画面外 200 单位），不做雷的「天降」——库里三个火焰生产者都带来源；`bare: true` 只出特效，整屏暖白闪**不在画布内**画（由排播层挂 `.fx-flash-fire` 着色子层，窗口对着**爆炸**那一刻开，不是第一支箭命中）。**零依赖**，清单里紧跟 `fx-thunder.js`、排在音效组之前。 |
| `fx-hp-loss.js` | **失去体力**演出的**画面**（vital-fx 票 03；素材包 `outputs/sgs-hp-loss-fx/fx-hp-loss.js` 的移植）：`SgsHpLossFX`。与 `fx-fire.js` 逐字同形：`create(canvas, {variant, profile, timing, amount, stage, view, bare, numberKeepOut})` / `gameTiming(variant, raw)` / `DEFAULT_TIMING` / `TIMING_PREFIX` / `TIMING_FIELDS` / `TIMING_KEYS` / `MAX_TOTAL_MS`。画法：牌脚湿墨 → 挂珠 / 拉丝 → 断开 → 坠到纸上洇成墨池 → `-N` 浮起；3 档三颗齐坠 + 整张牌往下湿。`profile: "export"` 照素材页 2.65 / 2.90 / 3.35 秒链（node 探针逐帧导静帧），`"game"` 读 `anim.ini` 的 `hp_loss_fx_<档>_<字段>`（`total / spot / break / num`，**都是绝对毫秒**；`spot ≤ break ≤ num ≤ total ≤ 2200` 钳在模块内部，缺键 / 非法值退 `DEFAULT_TIMING`）。牌桌档不是另画一套：`gameTiming` 把素材页的 `spotAt` / 第一次 `detachAt` / `numAt` / `duration` 按**锚点**压到 ini 的 `spot` / `break` / `num` / `total` 上并返回 `warp`（段内线性 ⇒ 墨珠「湿 → 挂 → 断 → 坠 → 洇 → 数」的比例不变，只有节拍可调），`draw(t)` 先把演出自己的秒数映射回素材页秒数再画。**只有目标一块**（`stage: {dst}`，没有来源、没有属性、没有屏闪、没有 CSS filter）；落点是素材页的"牌脚下方 `card.h × 0.14`"；`bare: true` 不画宣纸底与样例牌，飘字按 `fx-core.js` 的包围盒判据避让体力条，**飘字写服务端真实点数**（`-4` 仍播 3 档）。**档位判据不在这里**：`variant` 由排播层按 `vitalFxVariantOf(amount)` 给（素材包的 `tierFor()` 不保留，避免第二份判据）。牌桌档的墨色起点是**唯一常量** `BARE_INK_ALPHA`（透明覆盖层上的 `multiply` 会变成实色墨；**最终值以实机为准**，票面不预设数字）。**永不冻回放**（不登记 `registerPlaybackHold`）。清单里紧跟 `fx-fire.js`、排在音效组之前。 |
| `fx-heal.js` | **回复体力**演出的**画面**（vital-fx 票 04；素材包 `outputs/sgs-heal-fx/fx-heal.js` 的移植）：`SgsHealFX`。与 `fx-hp-loss.js` 逐字同形：`create(canvas, {variant, profile, timing, amount, stage, view, bare, numberKeepOut})` / `gameTiming(variant, raw)` / `DEFAULT_TIMING` / `TIMING_PREFIX` / `TIMING_FIELDS` / `TIMING_KEYS` / `MAX_TOTAL_MS`。画法：牌沿石绿光 → 小十字上浮（1 / 2 档）→ **聚气**（绿色粒子从四面八方汇入牌心、牌面越来越白）→ **白住**（半透明白叠在覆盖层上把真实牌面盖住；**不隐藏 DOM 牌**，否则牌会先消失再出现）→ **迸发**（环形绿光 + 地面冲击环 + 波前十字）→ `+N` 浮起。`profile: "export"` 照素材页 3.20 / 3.55 / 4.45 秒链（node 探针逐帧导静帧），`"game"` 读 `anim.ini` 的 `heal_fx_<档>_<字段>`：**`total` / `num` 全档**，**`gather`（聚气**结束**时刻） / `hold`（白住**时长**） / `burst`（迸发时刻）只有 3+ 档**（与 `fx-thunder.js` 的 `strobe` / `flash` 同姿态：1 / 2 档不硬造这三个键，`TIMING_FIELDS` 由 `DEFAULT_TIMING` 的键生成）。钳制在模块内部：`gather + hold ≤ burst ≤ num ≤ total ≤ 4500`（`total` 就是 3+ 档的时停窗口 = 4.5s；用户 2026-11-11 实机改判，原 2.2s 是"看得到聚气 → 白住 → 迸发"的下限；失去体力与伤害仍守 2200）。牌桌档不是另画一套：`gameTiming` 把素材页的 `gather.at` / 聚气结束 / `burst.at` / `numAt` / `duration` 按**锚点**压到 ini 的五个键上并返回 `warp`（段内线性；3+ 档缺省是**用户 2026-11-11 实机手调**的节拍（票 07）：聚气 2000 / 白住 500 / 迸发 2500 / 飘字 2500 ⇒「聚气 ≈ 44% / 白住 ≈ 11% / 余韵 ≈ 44%」，`SGS-INTEGRATION` §6.2 的示例表仍是不动比例的参考；聚气起点按素材页比例压到 `gather × 0.22 / 1.24`），`draw(t)` 先把演出自己的秒数映射回素材页秒数再画；画的时候按 `s = 块宽 / 515` 把参考牌面**变换一次**（SGS-INTEGRATION §3 B2），于是素材页每一笔都不用改单位。**只有目标一块**（`stage: {dst}`，没有来源）；`bare: true` 不画宣纸底与样例牌，白化的峰值是**两个具名常量**（`BARE_WHITE_PEAK` 牌桌档 / `EXPORT_WHITE_PEAK` 导出档，同素材包原值 0.985；照样例牌调的，**真实牌面按实机再调一档**）；飘字按 `fx-core.js` 的包围盒判据避让体力条，**写服务端真实回复量**（`+4` 仍播 3 档）。3 档的"短白闪"在牌桌档收成**牌周围一圈径向光**（不整屏铺白）、不碰 `.fx-flash`、不挂 CSS `filter`。**档位判据不在这里**：`variant` 由排播层按 `vitalFxVariantOf(amount)` 给（素材包的 `tierFor()` 不保留，避免第二份判据）。**时停也不在这份文件里**：真源是 `vital-fx.js` 家族表的 `holdsAt: 3`。清单里紧跟 `fx-hp-loss.js`。 |
| `fx-chain.js` | **铁索连环**的**画面 + 排播**（chain-death-voices 票 01；素材包 `outputs/sgs-chain-fx/fx-chain.js` 的移植）：`SgsChainFX` 的 `create(canvas, {mode, dpr, bare, view, stage, timing})` （`draw(t)` 吃**演出自己的秒数**，内部按 `total / 素材页基准` 映射回素材秒——末帧精确落在那一帧上）、`bakeStatic({w, h, dpr})`（常态铁索贴图，透明底、宽 = 牌宽 × 1.197）、`MODES`（`link` 1.36s / `break` 1.24s / `hold` 常态）/ `STATIC` / `GEOM` / `cues`，以及**双时间轴** `gameTiming(mode, raw)` + `DEFAULT_TIMING` + `TIMING_FIELDS` / `TIMING_KEYS`（`anim.ini` 的 `chain_fx_<mode>_total`，缺键退默认，钳制 800–2400ms）。排播住同一文件（与 `damage-fx.js` 同姿态）：`fireChainEventsThrough(record)` 只看 `delta_type === "chained_change"`、`state.chainSeq` 游标防重播（首批只切常态、不演）、相邻错开 120ms、同座位 200ms 内的新一条先收旧的、在播上限 8、**无时停**（不登记 `registerPlaybackHold`）；`chainFxSync()` 在每次 `renderTable` 之后重贴常态贴图 / `data-chain-fx` 抑制态并按武将块矩形作废版式变了的演出；`clearChainFx()` 换局清场。入链**演完才挂常态**、解锁**立刻摘常态再演**（用户口径，与素材包建议相反）。单向借 `effects.js` 的 `rectOf` / `heroBlockFor` / `descendantWithClass` / `seatNodeFor`、`table.js` 的 `tableViewForRender`、`session.js` 的 `stageNow` / `state`、`sfx-ui.js` 的 `chainSfxPlay` / `chainSfxStop`（全部**调用时**解析）⇒ 清单里排在 `fx-fire.js` 之后、`sfx-ui.js` 之前。 |
| `fx-death.js` | **阵亡**的**画面 + 排播**（chain-death-voices 票 02；素材包 `outputs/sgs-death-fx/fx-death.js` 的移植）：`SgsDeathFX` 的 `create(canvas, {bare, radius, label, dpr, timing, view, stage})`（`draw(t)` 吃**演出自己的秒数**，内部按 `speed = 3050 / total` 映射回素材秒——泛白 / 裂 / 停一下 / 碎 / 落印逐拍等比缩放）、`PARAMS`（素材页基准 3.05s 与 `waves` / `holdAt` / `burstAt` / `labelAt` 的**唯一**真源）、`gameTiming(raw)` + `DEFAULT_TIMING` + `TIMING_FIELDS` / `TIMING_KEYS`（`anim.ini` 的 `death_fx_total`，缺键退默认 **2200ms**，钳制 **1200–3200**）。牌桌档 `bare: true` / `radius: 0` / **`label: ""`**（不落印——游戏自己已经有「阵亡」标签）。排播住同一文件（与 `damage-fx.js` 同姿态）：`fireDeathEventsThrough(seq)` 只看**记录**（`kind === "timing"` ∧ `timing === "DEATH_BEFORE_START"`，座位 = `record.actor`；**不用** `hp_change` 到 0 去猜）、在播上限 **2**、第 3 条丢队尾（不排队等）、每条开演前重测 stage（量不到就丢）、到 `duration` 摘层并续泵，**无时停**（不登记 `registerPlaybackHold`——用户口径，素材包 §3 的 hold 建议**不采纳**）。开演贴 `data-death-fx="hold"`（牌看着还活着）、到 `burstAt` 换 `"gone"`（牌本身藏掉）、到 `duration` 摘属性（灰 + 标签回来）——两拍都挂**演出自己的计时器**。`deathFxSync()` 在每次 `renderTable` 之后重贴属性并按武将块矩形作废版式变了的演出；`clearDeathFx()` 换局清场（游标 / 画布 / 计时器 / **所有座位的属性** / 声音）。**阵亡台词**（skills-voice 票 04 / homebrew-voice-awakened 票 04）：`deathVoicePlay(seat)` 在视觉丢队尾之前念该座位——键 = `snapshot.players[].hero_name`，变体 = `deathSeatAwakened(seat)` 读的 `players[].awakened`（服务端显示事实 `player.awakened`，每步采样；缺键按未觉醒），觉醒前后因此各念一句。单向借 `effects.js` 的 `rectOf` / `heroBlockFor` / `seatNodes`、`damage-fx.js` 的 `damageFxBoxOf` / `damageFxDpr`、`session.js` 的 `stageNow` / `state`、`table.js` 的 `tableViewForRender`、`sfx-ui.js` 的 `deathSfxPlay` / `deathSfxStop`（全部**调用时**解析）⇒ 清单里紧跟 `fx-chain.js`、排在 `sfx.js` 之前。 |
| `fx-realm.js` | **魔境「幽思境」**的**画面**（mo-caozhi 票 02；素材页 `outputs/sgs-realm-fx/fx-realm.js` 的移植）：两个出口——`SgsRealmFX.create(canvas, {bare, stage, view, dpr, timing})` 是**入境那一场**（`draw(t)` 吃演出自己的秒数，内部按 `speed = 6000 / total` 映射回素材秒；`PARAMS` 是素材页基准 6.00s 与 `swallowAt` / `burstAt` / `shockEndAt` 的**唯一**真源），`SgsRealmFX.createVeil(canvas, {view, dpr})` 是**常驻魔气**（无限循环 12s，只在屏幕四边画紫雾带 + 魔气须）。牌桌档 `bare: true`（不画宣纸底与样例牌——牌桌的牌是 DOM，住这一层下面）、`stage` = 武将块在本层坐标里的矩形（雾从这块牌的四边长出来）。`gameTiming(raw)` + `DEFAULT_TIMING` + `TIMING_FIELDS` / `TIMING_KEYS`（`anim.ini` 的 `realm_fx_total` / `realm_fx_hold`，缺键退默认 **6000 / 3200ms**，total 钳 **3500–12000**、hold 钳 0..total）。雾团 / 墨梅都是**烘一次贴图、逐帧 drawImage**（逐帧 `createRadialGradient` 会掉帧）；画风 C1 水墨晕开 + Z1 水墨。 |
| `realm-fx.js` | **魔境**的**排播 + 生命周期**（mo-caozhi 票 02；mo-realm 票 05 常驻单槽）：判据**不是**技能语音事件（`hero.mo_caozhi.yousijing` 在"入境"和"回合末收益"两处都会发、载荷同形），而是**武将块标签 `hero_tags` 里的魔境统一标签 `realm`（mo-realm 票 02 起带 `realm_id` / `realm_order`）里每个座位魔境的前后差异**——`realmFxSync()` 每次 `renderTable` 之后比一次（回放走到产生那条记录的步就变），**首次同步只建档、不补演**（中途开页面 / 断线重连不补爆发）。魔境 id → 画面模块只有一张表 `REALM_VISUALS`（今天只接幽思境 `SgsRealmFX`；鸷烈境素材另票）。入境一次性演出按座位进境事件触发（换境算退 A + 进 B；没有画面的魔境不播）⇒ `#t-realm-fx` 里开一条演出（上限 **1**，新的顶掉旧的）。**常驻层是全局单槽**（mo-realm 票 05 / spec §2.1 / Q2 / Q18）：所有存活座位的魔境里取 `realm_order` 最大的一份，它有画面就挂 `#t-realm-veil` 循环画布；没有画面就不挂 veil（即使更早入境的幽思境还在）；它结束 / 被替换 ⇒ 回落仍在生效、序号次大的一份并重画，没有就淡出后摘点。`realmFxPreview` 的 `realmPreviewVeilUntil` 窗口照旧可用（验收入口演幽思境那一份）。**有时停**：登记 `registerPlaybackHold("realm", realmFxPlaybackHold)`，窗口 = `realm_fx_hold`（窗口一过自动放开，墨梅在后续事件旁边飘完是预期）。`clearRealmFx()` 换局清（在播 / veil / 基线一起清）。单向借 `effects.js` 的 `rectOf` / `heroBlockFor`、`table.js:tableViewForRender`、`session.js` 的 `stageNow` / `registerPlaybackHold`、`anim.js:animTiming`、`sfx-ui.js` 的 `realmSfxPlay` / `realmSfxStop`（全部**调用时**解析）⇒ 紧随 `fx-death.js`、排在 `sfx-ui.js` 之前。 |
| `sfx.js` | 无属性伤害演出的**音效**：`SgsSfx`（Web Audio 现场合成，仓库里没有音频文件）。文件顶部的 `VOICE` 调音台是**唯一**调音处，六个声音 `riser` / `shing` / `whoosh` / `impact` / `strobe` / `split` 各一个独立函数；`create(timeline)` 返回的播放器由 `sfx-ui.js` 按演出驱动（`start` / `tick(t, v)` / `stop` / `mute`），`renderOffline` 只给 `?audiotest=1` 出电平。 |
| `sfx-thunder.js` | **雷电**伤害演出的**音效**：`SgsThunderSfx`（Web Audio 现场合成，仓库里没有音频文件）。接口与 `SgsSfx` 同形——`create(timeline)` 返回 `{start, stop, mute, tick(t, voice)}`，`tick` 吃演出自己的秒数、cue 时刻读声道里那份**可变**时间轴（CHARGE / LAUNCH / IMPACT / SKY_AT / EXPLODE）；几条声道共用一个模块级 `AudioContext` + 压缩器（素材页是单场播放器，同时三条雷电只响最后一条）。`renderOffline` 给 `?audiotest=1` / 导出。清单里紧挨 `sfx.js` 之后、`sfx-ui.js` 之前；只被 `sfx-ui.js` 驱动。 |
| `sfx-fire.js` | **火焰**伤害演出的**音效**：`SgsFireSfx`（Web Audio 现场合成，仓库里没有音频文件）。接口与 `SgsThunderSfx` 同形——`create(timeline)` 返回 `{start, stop, mute, tick(t, voice)}`，`tick` 吃演出自己的秒数、cue 时刻读声道里那份**可变**时间轴。火的 cue 是**逐箭**摊开的：箭数 / 间距 / 飞行时长读时间轴的 `COUNT` / `GAP` / `FLIGHT`（画面模块的 `gameTiming` 算好的那一份），3 档加爆燃、4 档加火云低频 / 云内预闪 / 流星呼啸 / 大爆炸 + 冲击波；几条声道共用一个模块级 `AudioContext` + 压缩器。`renderOffline` 给 `?audiotest=1` / 导出。清单里紧挨 `sfx-thunder.js` 之后、`sfx-ui.js` 之前；只被 `sfx-ui.js` 驱动。 |
| `sfx-hp-loss.js` | **失去体力**演出的**音效**（vital-fx 票 03；素材包 `outputs/sgs-hp-loss-fx/sfx-hp-loss.js` 的移植）：`SgsHpLossSfx`。素材包是"单场播放器"（`unlock/play/stop` 自己按 `TIERS` 排程）——这里改成与 `SgsFireSfx` 同形的**车道适配器**：`create(timeline)` 返回 `{start, stop, mute, tick(t, voice)}`，`renderOffline` 给 `?audiotest=1` / 导出；几条声道共用一个模块级 `AudioContext` + 压缩器。六个音色（纸吸水 / 断开 / 坠落 / 落地 / 飘字 / 三点档墨气）全部 Web Audio 现场合成，**cue 时刻全部读时间轴**（`SPOT` / `BREAK` / `GAP` / `IMPACT` / `IMPACT_GAP` / `NUM` / `COUNT`，由 `SgsHpLossFX.create()` 按 `anim.ini` 的四个键与真实座位矩形算出来写进声道），本文件不写死任何一档的秒数。`renderOffline(variant, timeline, seconds)` 同接口。清单里紧跟 `sfx-fire.js`、排在 `sfx-ui.js` 之前；只被 `sfx-ui.js` 的 `vitalSfx*` 四个调用点驱动（声道池长 = `vitalFxCapFor("HP_LOSS")`）。 |
| `sfx-heal.js` | **回复体力**演出的**音效**（vital-fx 票 04；素材包 `outputs/sgs-heal-fx/sfx-heal.js` 的移植）：`SgsHealSfx`。素材包是"单场播放器"（`unlock/play/stop` 自己按 `TIERS` 排程）——这里改成与 `SgsHpLossSfx` 同形的**车道适配器**：`create(timeline)` 返回 `{start, stop, mute, tick(t, voice)}`，`renderOffline(variant, timeline, seconds)` 给 `?audiotest=1` / 导出；几条声道共用一个模块级 `AudioContext` + 压缩器 + 一条反馈延迟。六个音色（清磬 / 上行泛音 / 吸气 / 低频暖 / 落点 / 高处碎光）全部 Web Audio 现场合成，**cue 时刻全部读时间轴**（`GLOW` / `GATHER_START` / `GATHER` / `HOLD` / `BURST` / `NUM` / `DURATION` / `TIER`，由 `SgsHealFX.create()` 按五个 ini 键与真实座位矩形算出来写进声道）——素材页那条「吸气（1.02s）→ 留白（~0.3s）→ 落点 → 长余韵」因此跟着牌桌压缩表（3+ 档 4.5s）一起缩，本文件不写死任何一档的秒数（`TIER` 只决定音色，不决定时刻）。清单里紧跟 `sfx-hp-loss.js`、排在 `sfx-ui.js` 之前；只被 `sfx-ui.js` 的 `vitalSfx*` 四个调用点驱动（声道池长 = `vitalFxCapFor("HEAL")`）。 |
| `sfx-chain.js` | **铁索连环**的音效（chain-death-voices 票 01；素材包 `sfx-chain.js` 的移植）：`SgsChainSfx` 是**一次性排程器**（`create() → unlock() / play(mode, fromT, speed) / stop() / mute(on)`），Web Audio 现场合成、仓库里没有音频文件；cue 时刻从 `SgsChainFX.MODES` 读（画面与声音同一张表），**不进** `sfx-ui.js` 的伤害声道池、没有逐帧 `tick`；`renderOffline` 只给离线电平。只被 `sfx-ui.js` 的`chainSfxEnsure` 惰性建 **1 路**。模块里只有一个 bus / 一条声道：并发两场铁索时后开的 `play` 顶掉前一条（与 `sfx-death.js` 同形）；收尾的停声自评审修复起走 **owner 守卫**——`chainSfxPlay` 返回这一声的 token，`chainSfxStop(owner)` 只有在 owner 是当前声音主人时才停（同批两条差 120ms，先收尾的那条不掐断后一条），换局的 `chainSfxStop()` 仍强制收声。清单里紧跟 `sfx-fire.js`、排在 `sfx-ui.js` 之前。 |
| `sfx-death.js` | **阵亡**的音效（chain-death-voices 票 02；素材包 `sfx-death.js` 的移植）：`SgsDeathSfx` 是**一次性排程器**（`create() → unlock() / play(fromT, speed) / stop() / mute(on)`），Web Audio 现场合成、仓库里没有音频文件；cue 时刻从 `SgsDeathFX.PARAMS` 读（画面与声音同一张表），`play` 的 `speed` 就是画面 `draw(t)` 用的那个倍率；**不进** `sfx-ui.js` 的伤害声道池、没有逐帧 `tick`；`renderOffline` 只给离线电平。只被 `sfx-ui.js` 的 `deathSfxEnsure` 惰性建 **1 路**（模块里只有一个 bus：并发两条阵亡时后开的 `play` 顶掉前一条——素材包 §7 的已知边界）。清单里紧跟 `sfx-chain.js`、排在 `sfx-ui.js` 之前。 |
| `sfx-realm.js` | **魔境「幽思境」开启**的音效（mo-caozhi 票 02；素材包 `outputs/sgs-realm-fx/sfx-realm.js` 的移植）：`SgsRealmSfx` 是**一次性排程器**（`create() → unlock() / play(fromT, speed) / stop() / mute(on)`），Web Audio 现场合成、仓库里没有音频文件；cue 时刻从 `SgsRealmFX.PARAMS` 读（画面与声音同一张表），`play` 的 `speed` 就是画面 `draw(t)` 用的那个倍率；**不进** `sfx-ui.js` 的伤害声道池、没有逐帧 `tick`；`renderOffline` 只给离线电平。六拍：雾的呼吸 → 吞没的低鸣 → 停顿里的一记心跳（**停顿是安静的**）→ 风压爆开（次低频 + 裂空 + 金属泛音 + 呼啸）→ 2s 风尾 → 墨梅的六声清音。只被 `sfx-ui.js` 的 `realmSfxEnsure` 惰性建 **1 路**（模块里只有一个 bus，后开的顶掉前一条）。清单里紧跟 `sfx-death.js`、排在 `sfx-ui.js` 之前。 |
| `sfx-voices.js` | **卡牌语音**（chain-death-voices 票 03）：`SgsCardVoice` 按"使用 / 打出"那一刻的**产物牌型** + 使用者**武将性别**播一条 SGS OL 原声（`static/voices/<type>_<gender>.mp3`，用户素材——仓里**唯一**的音频文件类，白名单见下一段）。文件顶部的 `CARD_VOICES` 是**唯一真源**：160 档全部 43 类，没有素材的显式 `null`（22 种装备是**预期终态**、只有【桃】待补）；`voices/README.md` 是同一张表（静态用例逐行比对）。`play(event)` 查表 → **每条自起一路** `new Audio(...)`（后一条从不打断前一条；`ended` / `error` 时摘掉），未知类型 / `null` / 没有 `Audio` 一律静默返回 `null`；`stopAll()` 只由换局与关「♪」调；`mute(on)` / `unlock()` 由 `sfx-ui.js` **单向**灌入（本模块不读开关的内部状态）；读数 `last()` / `count()`（不写 DOM；`last()` 的形状 = `{source, type, gender, name, virtual, src, at}`——`name` / `virtual` 是产物牌名与转化 / 虚拟事实，触发仍只按 `type` / `gender` 查表）。**装备置入音效**（shan-shenzhaoyun 票 06）：`playPlaceEquip()` 读 `voices/equip.mp3`（**不是卡牌语音**、不进 `CARD_VOICES` 的 43 类表），与卡牌语音同一套开关 / 手势 / 音量纪律，读数多一格来源（`last().source` 是 `"card"` / `"equip"`、`count("card")` / `count("equip")`）；调用点**只有一处** = `anim.js:animLaunchFlight` 的落位飞行发起处（置入装备区那一条，一次落位 = 一声；取消收尾不播）。排播住同一文件（与 `damage-fx.js` 同姿态）：`fireCardEventsThrough(seq)` 把 `state.cardEvents` 里到点的条目直接播、其余留队——**不排播队列、不登记 `registerPlaybackHold`**（语音不打断、不冻记录流）。静态半边：首条语句 `"use strict"`、无 ESM、不发请求、不接管 DOM。清单里紧跟 `sfx-death.js`、排在 `sfx-ui.js` 之前。 |
| `sfx-skill-voice.js` | **技能语音**（skills-voice 票 04）：`SgsSkillVoice` 一条 `skill_event` 一句台词（**不去重、并发无上限**——用户 2026-12-04"墨字几次台词就几次"）。键 = **事件里的 `hero`（技能原主）+ 技能中文名**——`hero` 由服务端从 `skill_id` 解析（左慈【化身】借来的技能仍在原主目录下），缺这个键时才回退"座位上的武将"：索引来自 `GET /api/skill_voices`（现扫、不缓存；`{"heroes": {显示名: {"skills": {技能: {变体: [相对立绘根的 posix 路径]}}, "阵亡": {变体: [...]}, "胜利": {变体: [...]}}}}`——**类别目录与技能同形**，homebrew-voice-awakened 票 02 起），路径逐段 `encodeURIComponent` 拼 `/art/`。变体缺失回退 `""` 那一层；查不到 ⇒ 静默（不探测 404）。**觉醒变体**（homebrew-voice-awakened 票 04）：调用方可以不带 `variant`、改带座位级布尔 `awakened`，本模块翻成 `觉醒后` / `觉醒前` 再查表（今天只有阵亡传，`fx-death.js:deathSeatAwakened` 读显示事实 `players[].awakened`；技能台词不传，借来的技能因此不会按座位觉醒翻）。选条用 **FNV-1a(局种子, seat, skill, 第几次)**，**不用 `Math.random()`**（录像重放听感一致）；`setSeed()` 由 `session.js` 在换会话时灌入并清零计数。`unlock()` / `mute(on)` 由 `sfx-ui.js` **单向**灌入（同一个「♪」）；索引在首次手势**预取一次**（即使开关关着——一次小 JSON，换第一句不等索引）。阵亡由 `fx-death.js` 的触发点按座位播（在 `DEATH_FX_MAX` 视觉丢队尾**之前**：语音无上限，"谁死念谁"不该被动画上限静音）；胜利由 `session.js` 消费 `game_end`、**只认本地座位在 `winners` 里**（AI 赢 / 平局不播）。清单里紧跟 `sfx-voices.js`、排在 `sfx-ui.js` 之前。 |
| `sfx-ui.js` | 伤害演出的**音效 UI**（chain-death-voices 票 01 起**同一次手势 / 开关**里还惰性建铁索那一路：`chainSfxEnsure` / `chainSfxPlay(mode)` / `chainSfxStop` / `chainSfxMute`，池长 1，「♪」关着时连 `AudioContext` 都不建——`fx-chain.js` 只认这三个口；票 02 把阵亡那一路也接在**同样的两个点**上：`deathSfxEnsure` / `deathSfxPlay(fromT, speed)` / `deathSfxStop` / `deathSfxMute`，池长 1，`fx-death.js` 只认这三个口；票 03 再把**卡牌语音**接在同样两处：`damageSfxEnsureModules` → `cardVoiceUnlock()`、`damageSfxMute` → `cardVoiceMute(on)`（关 = `SgsCardVoice.mute(true)` 停掉全部存活语音），`damageSfxUnlock` 也在同一次 `pointerdown` 里调 `cardVoiceUnlock()`——单向缝：语音模块不读这里的任何状态）（damage-fx 票 08 从 `effects.js` 抽出；票 01 改成按属性分池、票 02 起池会随 cap 增长）：顶栏「♪ 音效 开 / 关」的状态机（**缺省静音** `localStorage['sgs.sfx']` 只认 `'on'`、关着时连 `AudioContext` 都不建；**一次性手势解锁**：**初建**的声道（`damageSfxEnsureLanes`）只发生在真实 `pointerdown` 的同一个 tick，**已加载的**音效模块各建一套；票 02 的**补建**是开演时按 `need` 增长，不走手势——Safari 上新声道可能要到下一次手势才出声，代价写在 `damageSfxEnsureLanes` 的注记里）；声道池**按音效模块分组**（`{SgsSfx: [...], SgsThunderSfx: [...]}`，起始池长 = 该属性的 `damageFxCapFor`，惰性建——没有 `SgsFireSfx` 就跳过（票 03 起三份都在，一次手势就是三族各 cap 条）；槽号是跨家族的，超出池长时 `damageSfxStart` **就地补建**而不是静默无声）；每帧 `damageSfxTick(play, seconds)` 把**演出自己的** `seconds`（就是喂 `fx.draw` 的那个数）与该档整份时间轴（含火的 `COUNT` / `GAP` 逐箭节奏）交给该模块的 `tick(t, v)`；`?audiotest=1` 的离线四档电平（写 `<html data-audio>`，没有 `OfflineAudioContext` 时 `unavailable`）。**单向缝**：只接 `play` 对象（`nature` / `variant` / `fx.timing` / `fx.timeline` / `slot` / `flash`）、只收自己绑过的声道（`damageSfxBound`），**不读**伤害排播层的在播表；反方向只读三个**纯读**口：`DAMAGE_FX_MAX_VARIANT`（档位号钳到 1..4）、`damageFxCapFor(nature)`（声道池长 = 该属性的在播上限）与 `damageFxNatureKind`（属性分类器）——都不读运行状态、也不反向驱动排播，全部在 `damage-fx.js` 里、调用时解析 ⇒ 页面清单里排在 `damage-fx.js` 之后、`main.js` 之前。**vital-fx 票 02** 在同一张表旁边加了 `VITAL_SFX_ENGINES`（`HP_LOSS` → `SgsHpLossSfx` / `HEAL` → `SgsHealSfx`）与四个 `vitalSfx*` 调用点：`damageSfxEnsureModules` 在**同一个手势**里顺手建它们、`damageSfxMute` 把同一个开关灌进去；两个模块缺件时逐行跳过（不抛错、不建 `AudioContext`）。 |
| `main.js` | `wire()` 事件绑定、回放步长按钮、启动；必须是最后一份脚本。 |

`index.html` 是 DOM 骨架 + 覆盖层（`#ink-bg` / `#t-target-lines` / `#t-skill-ink` / `#t-anim-flights` /
`#t-damage-fx` / `#t-vital-fx` / `#t-chain-fx` / `#t-death-fx` / `#t-card-preview`）+ 脚本顺序；
弃牌堆面板的模态挂载点 `#t-discard-modal`（含自己的 `#t-discard-backdrop`，正文由 `table.js:renderDiscardPanel` 画）
也在这里；开局页术语右键菜单 `#lobby-term-menu`（skill-detail-ux 票 05，定位在 `lobby.js:lobbyTermContextMenu`）也住这一区（所有 `<main>` 之外，`.ctxmenu` 自带 `--dsu`）；`style.css` 是基础样式与设计单位，`battle-ui.css`（2026-12-04）是对战模式的**整套
UI 套件**（纸 / 墨 / 朱 / 金；只作用于 `#table-shell` 与开局页特写面板，叠在 `style.css` 之后），
动效时长 / 尺寸的机械断言在 `tests/test_web_static.py`。

**给 `tests/test_web_static.py`（≈1.6 万行）加用例先认三种既定形状**，别从头翻：

1. **页面脚本清单 / 顺序** → `_script_srcs()`（读 `index.html` 的 `<script src>`，与
   `ui_smoke.mjs` 共用同一份清单）；
2. **纯文本断言**（JS 里有没有这段、表里有没有这个键）→ `_strip_js_comments()` 之后
   `re.search`；样板 = `test_the_card_category_sets_match_the_content_pack`；
3. **真脚本行为**（跑 `core.js` / `table.js` 那几份真文件）→ `subprocess` + `tempfile` 的
   node vm 探针，只读 JSON 读数、不截图；样板 = `_stage_card_probe` / `_notices_probe`。

**四张演出覆盖层各归各的家族**（chain-death-voices 票 01 / 02 新增两张；vital-fx 票 02 再加一张；ADR-024；mo-caozhi 票 02 再加**两张**——魔境是"状态 + 一次性演出"两层）：

| 层 | 家族 / 模块 | z-index | 生命周期 | 为什么不吃指针 |
|---|---|---|---|---|
| `#t-damage-fx` | 伤害（`damage-fx.js` 排播 + `fx-core` / `fx-thunder` / `fx-fire` 画面） | 19（`.damage-fx-layer`）；整屏着色闪 `.fx-flash` 在 20 | 常驻**空** div；`startDamagePlay` 挂**唯一**一张 canvas（离屏舞台按槽复用），到 `duration` 摘 | `pointer-events: none`——牌桌的点击判据只在座位 / 牌 / 面板上，演出层纯视觉 |
| `#t-chain-fx` | 铁索（`fx-chain.js`） | 19（`.chain-fx-layer`，与伤害层同档） | 常驻空 div；入链 / 解锁**一条演出一张** canvas（两条同批各在各的牌上），到该条的 `total` 摘；`chainFxSync()` 每次重绘后重贴、`clearChainFx()` 换局清 | 同上；层 `inset: 0` + `overflow: hidden` 把画布裁在壳内 |
| `#t-death-fx` | 阵亡（`fx-death.js`） | 19（`.death-fx-layer`） | 常驻空 div；**每场阵亡一张**铺满壳的 canvas（`data-death-seat` 记是哪块牌），到 `duration` 摘；`deathFxSync()` 重贴 `data-death-fx`、`clearDeathFx()` 换局清 | 同上 |
| `#t-vital-fx` | 体力（`vital-fx.js` 排播 + 票 03 的 `fx-hp-loss` / 票 04 的 `fx-heal` 画面） | 19（`.vital-fx-layer`，与伤害层同档；DOM 在后 ⇒ 画在伤害层之上） | 常驻**空** div；`startVitalPlay` 挂**唯一**一张 canvas（离屏舞台按槽复用、闲置摘掉），到 `duration` 摘；`vitalDropStalePlays()` 每次重绘后按目标块矩形作废、`clearVitalFx()` 换局清。**没有整屏闪**：不挂 `filter`、不碰 `.fx-flash` | 同上；层 `inset: 0` + `overflow: hidden` 把画布裁在壳内 |
| `#t-realm-veil` | 魔境**常驻**魔气（`fx-realm.js:SgsRealmFX.createVeil` + `realm-fx.js`） | **21**（`.realm-veil-layer`，比四张演出层高一档） | 常驻单槽（mo-realm 票 05）：所有存活座位的魔境里 `realm_order` 最大的那一份有画面就挂**一张循环** canvas（只在屏幕四边画紫雾 + 魔气须，中间留空）；它没有画面（鸷烈境素材未接）就不挂 veil，即使更早入境的幽思境还在；它结束 / 被替换 ⇒ 回落仍在生效、序号次大的一份并重画，没有就淡出（节点 `opacity` 420ms 过渡后摘点）；`realmFxSync()` 每次重绘后重算、`clearRealmFx()` 换局清 | 同上；层 `inset: 0` + `overflow: hidden`。**为什么是状态层**：它不该被一段伤害演出盖住 |
| `#t-realm-fx` | 魔境**入境演出**（`fx-realm.js` 画面 + `realm-fx.js` 排播） | **22**（`.realm-fx-layer`，演出里的最上一层） | 常驻空 div；**一条演出一张**铺满壳的 canvas（紫雾生 → 吞没 → 停顿 → 冲击帧 + 2s 放射冲击 → 墨梅飘零），到 `realm_fx_total` 摘；同时上限 1（新的顶掉旧的）；按座位进境事件开演（换境算进新境；没有画面的魔境不播，mo-realm 票 05）、`clearRealmFx()` 换局清。**有时停**：窗口 = `realm_fx_hold` | 同上；仍让位给卡牌预览（55）与弹窗（60） |

四张层都**不**塞进彼此（`#t-damage-fx` 始终是空 div，`U-DMG-01c` 正向断言"层里只有一张 canvas"）；
询问弹窗（`.modal`）排在四张层之上，演出永远让位给询问面。铁索的**常态贴图**不走层：它是座位块里的
`.chain-mark` 画布（`z-index: 4`，与 `.dead-tag` 同层、DOM 次序让「阵亡」压在上面）。

**体力演出是「加」的一层，伤害演出一个字没动**（vital-fx spec §硬约束）：`damage-fx.js` 的家族表 /
每属性 cap / 120ms 错开 / 重演出串行 / 着色子层 / `damageFxPlaybackHold`、`fx-core.js` /
`fx-thunder.js` / `fx-fire.js` 与三套 `damage_fx_*` 键块（19 + 20 + 20）、`U-DMG-*` 断言全部照旧；
体力层只**单向**借 `effects.js` 的三个布局小工具与 `session.js:stageNow`，方向与伤害层相同。
`.hp-flash` 的口径（`.4s` / `#b3261e` / `#2e7d32` / `HP_FLASH_MS = 400`）也一个字没动——画面模块
缺件时它是唯一反馈（烟测 `U-VITAL-21` 把 `SgsHealFX` 置空后仍能看到那 0.4s 绿闪）。

**音频素材**只有一处：`static/voices/`（chain-death-voices 票 03，卡牌语音的用户素材，**40 条 mp3**
合计 **653,098 B**（约 638 KiB；spec 正文的"约 256KB"是估错的数）+ 同表 `README.md`；shan-shenzhaoyun
票 06 再加 1 条**非卡牌语音**的 `equip.mp3`（31,764 B，装备置入音效，不进 `CARD_VOICES`））。映射表的
唯一真源是 `sfx-voices.js` 顶部的 `CARD_VOICES`（160 档 **43** 类，缺素材显式 `null`：22 种装备是
预期终态、只有【桃】待补），`README.md` 是同一张表（静态用例逐行比对）。其余音效全部 Web Audio
现场合成——白名单目录之外出现音频文件，
`tests/test_web_static.py:test_the_sfx_mixer_table_is_on_top_with_six_separate_voices_and_no_audio_files` 判红。

## 牌桌壳的尺寸口径（2026-11-30 用户裁定，一次改齐）

- **卡面 114×161**（原 88×124，+30%）：尺寸与字号住在 `:root` 的 `--card-w` / `--card-h` /
  `--card-suit-fs`(14) / `--card-rank-fs`(14，**加粗** + `#4a3f34`) / `--card-name-fs`(23) /
  `--card-ctype-fs`(12) / `--card-tag-*` / **`--card-corner-fs`（= `--card-name-fs`，虚 / 转角标
  的字号）/ `--card-corner`(30，角标盒子边长)** / `--card-mark*`，改一处就整体放大；
  手牌 / 舞台 / 弃牌面板 / 悬停预览 / 观星排列 / 飞牌都吃这一套（`.cards.mini` 的 44×62
  缩略图除外：角标按 44 / 114 的比例缩成盒 12 / 字 9）。
  牌名**基准 23 号、全名不截断**，更长的由 `core.js:cardNameFontSize` 在节点上就地收字号
  （`min(23, 80 ÷ 字数)`；1 字恒 = 23）——没有 `data-name-len` 字数档，也没有 `.cname-long`。
  「虚 / 转」角标（2026-12-05 用户：「放大到单字牌名的大小」）住在画窗左下角、底行上方，
  字号读 `--card-corner-fs`，于是它与单字牌名是同一个数。
- **卡底 228×322**（= 114×161 × 2）：`tools/build-card-art.py` 从 `D:/素材/<牌名>.png|.jpg`
  **无框原型图**烘出「宣纸框 + 画窗 + 装裱角 + 顶边分类色条」，`--check` 核「清单 ↔ 磁盘 ↔
  `--card-w`×2」；牌名 / 花色点数 / 类别朱印 / 底行由 DOM 叠上去（`battle-ui.css` 卡面段），
  所以文字永远是矢量字。高亮环画在盒子**外侧**（`inset` 环会被卡底整圈盖住，旧票的坑）。
- **牌桌立绘（2026-12-04 用户改判）**：武将块要立绘、且是**局部放大的特写**——`core.js`
  的 `applyHeroPortrait` 按显示名称查 `/api/portraits`，把 `{zoom,x,y}`（开局页「特写」面板
  拖动 / 滚轮调、按名字存 `localStorage['sgs.heroCrops.v1']`）写成
  `background-size / background-position`；不用 `<img>` / transform（座位每次重绘都会重建，
  `<img>` 会重新解码发糊）。缺图 ⇒ `data-empty="1"` + 姓氏单字纸色回退。环上、自己两块共用
  同一个口；`fillPortraitBox` 仍只服务首页 / 详情两个落点。
  **源图不够大时封顶**（2026-12-05 用户选 A）：`{zoom}` 是请求倍率，照存照回填滑块；画的时候
  按 `源图宽 / (框宽 × DPR)` 封顶（`heroCropEffectiveZoom`，纯函数），`--crop-zoom` 写的是有效
  倍率；参考框宽取三种特写面里最宽的**牌桌自己那块**（`HERO_CROP_REFERENCE_DSUS` = 183.08 dsu），
  于是三处同一倍率。开局页「特写」读数由 `heroCropReadoutText` 写成
  `2.20× → 1.61× · 源图 530px 不够`（没封顶仍是 `2.20× · 50 / 8`）。
- **舞台只留牌面**：`.stage-center` 去底色 / 边框 / 投影、宽 40% → 48%（一行 6 张）、
  两行封顶 = `2 × --card-h + 14`；`#t-action-layer`（「当前动作」）、`.stage-title`（「舞台」）、
  `.stage-divider`、`#t-context`（「处理中 N 张」）整块 `display: none`（节点仍在：reset 与
  回放页共用读数口）。
- **底栏 265 → 291dsu**（`table.js:RING_STAGE.height` 579 → **553**；详情窗底沿同为 291）：
  卡面放大后「手牌 159 + 定高提示条 90 + 缝 3」装不进 265 的内容高。环区缩短后 7 人局也进
  拐角净空（`RING_SEAT_AIR`，与 6 人局同一份判据）。
- **提示条定高 90dsu**（原 auto / max 48%）：正文槽 `.prompt-main` 内部滚动，长技能文案不再把
  条撑高压住手牌。
- **手牌两侧翻页**：隐藏原生横向滚动条（`scrollbar-width: none` + `::-webkit-scrollbar`），
  `#t-hand-prev` / `#t-hand-next` 是 `.hand-area` 里的**绝对定位浮层**（出现 / 消失不改手牌区的
  宽高）；**一次翻一页**（`可用宽 − 一张牌宽`，留一张牌做锚点；不足 3 张牌距时按 3 张牌距
  兜底），**原生平滑滚动**，连点从当前位置接着走；溢出才出现、到头置灰
  （`table.js:syncHandNav` / `scrollHand`）。
- **提示区不再铺技能按钮 / 技能文案**（用户口径：右侧技能区的高亮已够用）：
  `renderPromptSkills` 与 `context.skill_hints` 的渲染都撤了；`#t-prompt-skills` 与
  `#t-skill-hints` 节点仍在（reset 契约），但恒空。

## 舞台 / live view / 轮询 / 动效入口

| 入口 | 文件 | 用途 |
|---|---|---|
| `applyEffectDelta(record, …)` | `session.js` | 一条记录 → 舞台项：处理中 / 展示 / 弃牌的落位、换组与淡出锚点。**纯虚拟牌**（bug-batch 2026q5 票 09）在 `frame / push` 分支由 `applyPureVirtualUse` 合成一条处理中项——牌面来自 `card_events` 同 `seq` 事件的 `card`（记录流里没有它的格子），**去重键 = `seq`**（纯虚拟 `card_id` 会重号）；同一条合成记录在 `stepPlayback` 交给 `animPlanFlight`（从使用者武将块起飞，规则复用 `USE → processing`）。 |
| `applyRevealDelta(record, …)` | `session.js` | `card_reveal` / `pending.reveal` → 亮牌展示项。 |
| `stage_caption(record, cause, …)` | `projection.py` | **舞台题名的唯一生成器**（stage-caption 票 02）：封闭集判据表（13 行）→ 分段数组 `[{text, cls}]`，`cls ∈ STAGE_CAPTION_CLASSES`（`hero` / `skill` / `card` / `card-fire` / `card-thunder` / `act`）。真名取 `Hero.true_name`（Q2 B），技能名走 `_skill_display_name`，起因**技能优先于牌**（Q7①）。 |
| `decorate_records_captions(records, causes, …)` | `projection.py` | 与 `decorate_records_card_tags` 同姿态：把题名贴到**网页 `records` 的牌面对象**上（只改载荷，不改记录流）。键 = 记录自己的 `seq`。 |
| `decorate_records_card_tags(records, state, viewer)` | `projection.py` | **记录级显示装饰的唯一入口**（ADR-032 / bug-batch 票 01）：给 `card_move` / `card_reveal` 的牌补 `tags` **和**判定区产物面（`converted` / 产物牌名 / `source`，与快照的 `_decorate_judge_products` 同一份构造）。**显示事实必须随记录下发**：回放期前端读的是记录流派生的 live view，任何"牌面 / 座位上的显示"都要在**产生该记录的那一刻**可判定并随记录（或按 `seq` 的侧车通道）下发，**禁止**用批末快照回填回放。 |
| `snapshot_processing_captions(cards, causes_of, …)` | `projection.py` | **快照路径**：刷新 / 断线重连后由 `snapshot.processing` 补出来的牌没有产生它的那条记录，按牌号回问 `Engine.stage_cause_of`，再把起因戳合成一条最小记录喂给 `stage_caption`（不出第二份动词表）。`pending.reveal.card` 走同一个口。 |
| `mergeEffectCards(cards)` | `session.js` | 把 `snapshot.processing` 合并回舞台，保留承载帧 kind 与来源区。 |
| `stageLane(item, now)` | `session.js` | **纯函数**寿命判定：`visible` / `fading` / `gone`；测试直接喂 `now`。 |
| `stageSuppressedUse(record)` | `session.js` | **装备牌的使用段不建舞台项**（shan-shenzhaoyun 票 06 / spec D9）：判据不是另抄一份，而是问飞行层那条裁定（`anim.js:animRuleForRecord`）——命中 `kind:null + equipment:true` 的那条抑制就不建「处理中」项，其余牌的舞台项照旧；`applyEffectDelta` 的「进处理区」建项闸门读它。 |
| `tableViewForRender()` | `table.js` | 回放期读逐事件派生的 `state.liveView`（`pending` 收起），其余读权威视图。 |
| `stepPlayback(immediate)` | `session.js` | 回放一条记录：日志 → 效果 / 亮牌 → `applyLiveDelta` → 重绘 → 动效 → 技能事件；**重绘分两档**（table-ux-overhaul 票 01）：`recordTouchesTableView(record)` 为真才整桌 `renderTable()`，否则只 `renderProcessing()`（询问 / 应答 / 结算帧 / 终局 / 改不了快照的时机——判据与 `applyLiveDelta` 的分支同源，拿不准的一律重建；DOM 形状不变）；收尾的下一步只经 `schedulePlaybackStep(delayOf(record))`（`immediate` 侧不过暂停门）。**暂停只停记录推进，不停演出自身的帧与声**。 |
| `schedulePlaybackStep(base)` | `session.js` | 排下一步回放（票 07）：先等 `base`，**唤醒时**才问 `playbackHoldReason()`；判据非空 ⇒ 不推进记录，改排 `PLAYBACK_HOLD_POLL_MS` 轮询，直到放空。**没有上限**（票 09）：判据一直为真就一直等（不许"等够久就放行"），故暂停路径里没有墙钟。`immediate` 侧不经过它。 |
| `registerPlaybackHold(name, probe)` | `session.js` | **回放暂停的通用口**（票 07）：登记一条只读判据 `() => 原因串`（空串 = 不暂停），同名就地替换。伤害家族在 `damage-fx.js` 文件末尾登记一条（3 / 4 档在播）；**回复体力 3+ 档**（`vital-fx.js`）就是第二个登记者（`registerPlaybackHold("vital", vitalFxPlaybackHold)`，原因串 `"heal:3"`）——排播侧不认来源。 |
| `applyLiveDelta(record, view)` | `session.js` | 把**可派生**的可见变化写进 live view（体力 / 体力上限 `hp_max_change` / 护甲 `armor_change` / 手牌数 / **武将牌上的牌区**（`card_move` 的 `hero` 那一侧：区键 = `zone_ref.skill_instance`，空区**整行删掉**；票 10）/ 装备 / 阶段 / 标记数量 `marker_change` …）。 |
| `openingLiveView(body)` | `session.js` | **开局批的回放底稿**（table-ux-overhaul 票 14）：直接读服务端随 `after < 0` 下发的那份 `setup` 快照（发牌前：座位 / 武将 / 技能 / 满体力 / 护甲 / 标记 / 手牌上限 / 武将块标签，手牌 0、各区空、无阶段无回合），**不再从 post-init 快照倒推**。`applyView` 认"开局批"的判据仍是"换会话 + 批里带 `header`"。同一条票：建局响应止于 `GAME_START`（L0 边界）⇒ 开局批播完、`commitView` 之后若**还没有挂起询问**就立刻 `refresh()` 一次（不等 2 s 轮询），`refresh` 因此按发起时的 `state.sessionId` 丢弃"回包前又换了局"的旧响应。 |
| `poll()` | `session.js` | 2s 静默轮询；idle 分三条：**视图级五谷状态变了**（`view.harvest`，票 18）⇒ `applyIdleHarvest` 用 `repaintRevealFromHarvest` 重画亮牌节点但**不清选择**（五谷整段结算里 AI 目标的取牌不产生 pending，只有这条通道能当场刷新）；**视图摘要变了**（`viewFingerprint`，**整份视图的稳定序列化**——ui-live-refresh 票 01 起不再手写字段表：旧表漏了 `hero_tags` / `hand_limit` / `distance_bonus` / 顶层 `skills` / `relics` / `round` / `turn_extra`，还留着一个死项 `player.hero`）⇒ `applyIdleRepaint` 把非传输键并进视图并重绘座位块，但**不清选择**（票 07 的第三条出口），摘要没变才只更新时钟；失败静默。`state.playback` 非空时**本来就不发**——回放暂停期间服务端超时代答不会插进窗口（票 07 的已知取舍）。 |
| `drawTargetLines(actor, targets, now)` | `effects.js` | 每个目标一条金色 SVG 线（跳过自己 / 阵亡）；端点只读一次布局。 |
| `playSkillEvent(event, now)` | `effects.js` | 技能名飘字 + 白光；`targets` 非空才画线。**不判断"哪些技能该有特效"**：`event` 由服务端下发（见下一条），前端只画。 |
| `fireSkillEventsThrough(seq)` | `effects.js` | 回放到某条记录时释放 `state.skillEvents` 队列。**同窗合并只丢画面**（bug-batch 2026q5 票 10 / R11 / 用户 Q8）：同一 `(skill_id, seat)` 在 120ms 内的重复事件跳过墨字 / 白光 / 线，**语音照播**（智迟"每次取消都有字"的语音逐张靠这一条；此前整条丢弃会把语音一起吞掉）。 |
| `fireDamageEventsThrough(seq)` | `damage-fx.js` | 伤害演出与 `fireSkillEventsThrough` **同一条 seq 游标**（`stepPlayback` 里紧挨它的下一行）：把 `state.damageEvents` 里到点的事件交给排播闸门 `pumpDamageQueue`（重演出 3 / 4 档串行、独占牌桌；轻演出 1 / 2 档相邻错开 120ms、按家族 cap 并发）。**入队处**按"该家族的排队上限"（`damageFxPendingOf` = 在播 + 排队）丢掉超出的条目（票 08）。属性口径走 `damageFxNaturePlayable`：**`null` / 缺字段 = 无属性（播）**；票 01 起 `THUNDER`（交 `SgsThunderFX`）、票 03 起 `FIRE`（交 `SgsFireFX`）也播，三个家族全开——三层文档都写 `None` ≡ 无属性（`game.py:note_damage` / `projection.py:damage_events_after` / `active.py:_quhu_burn`）。 |
| `startDamagePlay(event)` | `damage-fx.js` | 一条伤害开演：量出两张武将块的矩形（剑光在 `source == null` 时把来源挪到画面外 200 单位，不猜来源；雷电则交 `src: null` 走天降）→ 档位走唯一的换算口 `damageFxVariantOf(amount)`（1~4；开演 / 排播闸门 / 暂停判据三处同一个）→ 按 `damageFxRendererFor(nature)` 选模块，`create(…, {profile: "game", bare: true, amount, numberKeepOut})` 挂进 `#t-damage-fx` 里**唯一**那张 canvas → 按 `duration`（= `anim.ini` 的 `total`）定时摘层；无属性 3 / 4 点档给 `#table-shell` 挂灰阶滤镜窗口，火 / 雷挂着色子层 `.fx-flash`。 |
| `damageSfxTick(play, seconds)` | `sfx-ui.js` | 每帧把**演出自己的** `seconds`（就是喂 `fx.draw` 的那个数）交给该演出的音效声道——`sfx.js` 的 `tick(t, v)` 据此判 cue；档位参数（`flight` / `strobe` / `split`）取 `fx.timing`，不另写数字。 |
| `Engine.stage_causes` / `stage_cause_of(card_id)` | `src/sgs/engine/game.py` | **牌移动起因**的只增缓冲（stage-caption 票 01，与 `card_events` / `life_loss_events` 同姿态：不进记录流、不耗随机数 ⇒ 47 条金录像逐字节不变）。每条 `card_move` / `card_reveal` 一条戳：`{seq, skill_id, card, targets, reason, from_zone, from_seat, to_zone, owner, frame_kind}`——技能实例、判定起因牌（`stage_cause_card`，判定阶段的 RESOLVE 帧自己声明）、使用 / 打出的承载帧 kind 这三样记录流里都没有。`stage_cause_of` 是快照路径的按牌号读口。 |
| `skill_events_after(records, after, state, activations)` | `projection.py` | **技能特效的唯一判据**（U3-04 / D8.2 + lei 票 06）：`{seq, seat, skill_id, name, targets}` 由两条公共事实合成——① 未裁剪记录里**已接受且点名了技能**的动作（`ActivateSkill` / `SubstituteJudgeCard`）；② 引擎的发动缓冲 `Engine.skill_activations`（**记录面没有技能归属**的锁定技与转化技）。跑 `bash tests/smoke-web.sh`，用例在 `tests/support/ui_smoke.mjs` 的 U3-04*（U3-04k 锁定技 / U3-04l 转化技）。 |
| `damage_events_after(records, after, state, events)` | `projection.py` | **伤害演出的唯一判据**（damage-fx）：与 `skill_events_after` 同姿态——共用 `after` 游标、`seq > after` 才下发，形状 `{seq, source, target, amount, nature}`；事实来源是 `Engine.damage_events`，`records` 只定本批上界，座位越界 fail-closed，不按视角过滤（伤害是公开事实）。会话载荷的 `damage_events` 键由它填，前端由 `fireDamageEventsThrough` 消费。 |
| `life_loss_events_after(records, after, state, events)` | `projection.py` | **失去体力演出的唯一判据**（vital-fx 票 01）：与 `damage_events_after` 逐字同姿态——共用 `after` 游标、`seq > after` 才下发，形状 `{seq, seat, amount}`（**没有** `source` / `nature`：失去体力没有来源、没有属性）；事实来源是 `Engine.life_loss_events`（唯一 append 点在 `engine/steps.py:life_decrease_on`，带 `LIFE_DECREASE_DAMAGE_KEY` 的帧是伤害、不进这条），**只 append、不进记录流**（47 条标准金录像逐字节不变）；`records` 只定本批上界，座位越界 fail-closed，不按视角过滤。会话载荷的 `life_loss_events` 键由它填：服务端（`serve.py`）→ `applyView` 收进 `state.lifeLossEvents` → `vital-fx.js:fireHpLossEventsThrough` 消费。只喂静态 jsonl 录像（不重跑引擎）的读取方少这一路（没墨，`.hp-flash` 仍在）。 |
| `session_harvest_state(session)` | `projection.py` | **五谷结算的视图级派生状态**（table-ux overhaul 票 18 / 服务端 D 方案）：与 `pending_payload` 的 `harvest` **同一份**派生（`harvest_state`，同一份 `Session.harvest_cache`），只是不再挂在某一次询问上 —— `serve.py:view` 的 `harvest` 键**每一次视图下发都带**（结算结束 ⇒ `None`，键恒在），客户端因此不必等「下一条恰好带 harvest 的询问」。`revealed[*].taken_by` / `targets[*].status` / `current` / `key` / `title` / `hint` 都是服务端算好的公开事实（不进记录流 / 金录像）；扫描缓存键 =（记录条数, 五谷帧 id），空转轮询命中缓存（本机 354 条记录实测 +13 µs / 拍，冷算 +748 µs）。 |
| `applyIdleHarvest(body)` | `session.js` | 空转轮询把 `view.harvest` 并进 `state.view`，指纹变了就调 `modal.js:repaintRevealFromHarvest` 重画亮牌节点（票 18）。与 `applyIdleRepaint` 同一条纪律：**换内容不清选择**（不走 `commitView`，不 `resetSelection`）。烟测 `U-HV-01/01b/01c`（合成载荷）、`U-HV-04`（真会话 `view.harvest`）。 |
| `syncTransientEffects()` | `effects.js` | 座位重建后补回仍在播的高亮 / 体力闪 / 白光；顺手收掉过期目标线。**不**再调伤害层（票 09 把版式重检挪到 `table.js:renderTable`）。 |
| `damageFxRendererFor(nature)` | `damage-fx.js` | 属性 → 画面模块的**唯一**分派表：`NORMAL`（含 `null` / 未登记属性）→ `SgsDamageFX`、`THUNDER` → `SgsThunderFX`、`FIRE` → `SgsFireFX`（票 03 起它就是唯一的火画面模块）。未登记属性 fail-open 回落剑光；已接的雷 / 火缺件就**不播**（不把火杀演成无属性剑光）。字段表 `damageFxTiming(nature, variant)` 也从它派生（前缀 + `TIMING_FIELDS`）。 |
| `damageFlashSync()` | `damage-fx.js` | 属性伤害的整屏着色闪：在 `#table-shell` 里挂 / 摘 `.fx-flash`（`z-index: 20`、`mix-blend-mode: screen`、`pointer-events: none`），窗口 = 该档 `strobe`、强度 = `flash`（缺省 0.6）；雷 = 冷白、火 = 暖白（颜色住在 `style.css` 的两个 class 里）。**不是** `filter`——那会在表壳上建 containing block、把两个 `position: fixed` 的子孙重新锚定；无属性仍走灰阶窗口，两者互斥。 |
| `fireChainEventsThrough(record)` | `fx-chain.js` | 铁索演出是 `stepPlayback` 里的**第三个**演出钩子，真实相邻次序 = 伤害 → 卡牌语音 → **铁索** → 阵亡（`tests/test_web_static.py::test_the_playback_hooks_fire_in_damage_card_chain_death_order` 钉住四条钩子的次序与相邻性）：判据只看 `record.delta_type === "chained_change"`，座位 = `record.seat`；`state.chainSeq` 游标压掉首批历史（打开一局已横置的对局不补播），之后相邻错开 120ms、同座位 200ms 内先收旧的、在播上限 8，**无时停**。 |
| `chainFxSync()` | `fx-chain.js` | **重绘之后**（`table.js:renderTable` 末尾，紧挨 `damageDropStalePlays()`）：① 给每个横置座位按当前矩形把 `bakeStatic` 的贴图画进 `.chain-mark`（尺寸变了才重烘，入链演出期间不画）；② 重贴 `data-chain-fx`（座位节点被重建）；③ 比一次在播演出的武将块矩形，变了就摘（常态贴图按新尺寸重烘，不摘）。 |
| `clearChainFx()` | `fx-chain.js` | **换局清场**（`session.js:commitView` 换会话时紧跟 `clearDamageFx()`）：队列清空、画布摘净、`data-chain-fx` 与 `.chain-mark` 清掉、停声、`state.chainSeq` 清回 `null`。 |
| `chainSfxPlay(mode)` / `chainSfxStop(owner)` | `sfx-ui.js` | 铁索那一路的**单向缝**：只有 `fx-chain.js:startChainPlay` / `finishChainPlay` 调它（`typeof` 守卫）；「♪」关着时 `chainSfxPlay` 直接返回 `null`（连 `AudioContext` 都不建）。开声时返回这一声的 **owner token**，`finishChainPlay` 收尾原样交回；`chainSfxStop` 带了 owner 但不是当前声音的主人 ⇒ 零动作（同批两条差 120ms 不互相掐断），**不带参** = `clearChainFx` 的强制收声。 |
| `damageDropStalePlays()` | `damage-fx.js` | **版式重检**（票 09 起由 `table.js:renderTable` 在座位重建之后显式调）：中剑方与来源两张武将块的矩形（四舍五入到 CSS 像素）有一张变了就摘掉在播的演出；矩形没变的普通重绘（回放每步都重绘全表）不打断。 |
| `clearDamageFx()` | `damage-fx.js` | **换局清场**（票 09 起由 `session.js:commitView` 换会话时显式调）：队列清空、在播演出摘层并收声、屏闪窗口撤掉；覆盖层不在了时由 `damageDropStalePlays()` 兜底。 |
| `fireHpLossEventsThrough(seq)` | `vital-fx.js` | **失去体力**的排播钩子（`stepPlayback` 里紧挨 `fireDamageEventsThrough(record.seq)` 的下一行，与伤害事件共用同一条 seq 游标）：把 `state.lifeLossEvents` 里到点的事实交给闸门 `pumpVitalQueue`，入队处按**该家族的排队上限**（在播 + 排队）丢掉超出的条目。**永不冻回放**（家族的 `holdsAt` 是 `Infinity`）。 |
| `fireVitalEventsThrough(record)` | `vital-fx.js` | **回复**的排播钩子（`stepPlayback` 里 `applyRecordEffects` 之后）：判据是**记录本身**——`kind === "delta"` ∧ `delta_type === "hp_change"` ∧ `after > before`，`amount = after - before`、座位 = `record.seat`；回复 3+ 档是重演出（串行 + 独占 + 冻回放）。 |
| `vitalFxCapFor(family)` | `vital-fx.js` | 体力两族各自的并发表读口（`hp_loss_fx_concurrency` / `heal_fx_concurrency`，1–8、缺省 **2**、钳在读者侧）；闸门的并发与 `sfx-ui.js` 的声道池长都读它。**不是** `damageFxCapFor`。 |
| `vitalDropStalePlays()` | `vital-fx.js` | **版式重检**（`table.js:renderTable` 末尾，紧挨 `damageDropStalePlays()`）：目标武将块的矩形变了就摘掉在播的体力演出；矩形没变的普通重绘不打断。 |
| `clearVitalFx()` | `vital-fx.js` | **换局清场**（`session.js:commitView` 换会话时调）：队列 / 画布 / 计时器 / 音效声道一起收掉；`state.lifeLossEvents` 仍由 `commitView` 清。 |
| `vitalSfxStart/Tick/Stop/StopAll(play)` | `sfx-ui.js` | 体力音效的**单向缝**：只有 `vital-fx.js` 的四个调用点调它；声道池与伤害共用 `damageSfxLanes`（按模块分桶、池长 = `vitalFxCapFor`、槽位超出补建）；两个音效模块缺件时（票 03 / 04 起两份都在）`vitalSfxEnsureModules` 逐行跳过，不抛错、不建 `AudioContext`。 |
| `fireDeathEventsThrough(seq)` | `fx-death.js` | 阵亡演出与伤害演出**相邻**的第三个排播钩子（`stepPlayback` 里 `fireDamageEventsThrough(record.seq)` 之后、`fireChainEventsThrough(record)` 的下一行）：入参是**这一条记录自己的 seq**，按它从正在回放的那一批里取回记录再判（`kind === "timing"` ∧ `timing === "DEATH_BEFORE_START"`，座位 = `record.actor`；两种死法同形）；`deathCursor` 保证同一条只演一次；在播上限 2、第 3 条丢队尾，**无时停**。 |
| `fireCardEventsThrough(seq)` | `sfx-voices.js` | 卡牌语音的排播钩子（`stepPlayback` 里 `fireDamageEventsThrough(record.seq)` 的下一行）：`state.cardEvents` 里 `seq <= 游标` 的条目**逐条直接播**、其余留到下一批；**不排播、不打断**（每条语音自起一路 `Audio`，后一条从不 `pause` 前一条），也**不**登记回放暂停。会话载荷的 `card_events` 键由 `card_events_after` 填。 |
| `cardVoiceMute(muted)` / `cardVoiceUnlock()` | `sfx-ui.js` | 卡牌语音的**单向缝**：开关与一次性手势从这里灌进 `SgsCardVoice`（`mute` / `unlock`），缺件时零动作、不报错；「♪」关着时一条 `Audio` 都不建。 |
| `card_events_after(records, after, state, events)` | `projection.py` | **卡牌语音的唯一判据**（chain-death-voices 票 03）：与 `damage_events_after` 同姿态——共用 `after` 游标、`seq > after` 才下发，形状 `{seq, seat, card_type, card_name, gender, virtual}`（**纯虚拟牌**多一个 `card`：完整卡面 `kind:"virtual"`，bug-batch 2026q5 票 09；实体 / 转化牌没有这个键）；事实来源是 `Engine.card_events`（在 `start_use` / `play_card` 的帧压栈之后各 append 一条，两入口互斥），`card_type` / `card_name` 是**产物**、`gender` 是使用者武将性别（`null` = 无武将模式，前端回落 `male`）；`records` 只定本批上界，座位越界 fail-closed，不按视角过滤（使用 / 打出是公开事实）。 |
| `deathFxSync()` | `fx-death.js` | **重绘之后**（`table.js:renderTable` 末尾，紧挨 `chainFxSync()`）：① 重贴 `data-death-fx`（`hold` / `gone`——座位节点被重建）；② 比一次在播演出的武将块矩形，变了就整条作废（摘层 + 清属性：属性留着会让那张牌永远不灰）。 |
| `clearDeathFx()` | `fx-death.js` | **换局清场**（`session.js:commitView` 换会话时紧跟 `clearChainFx()`）：游标复位、画布摘净、两拍计时器摘掉、**所有座位的 `data-death-fx` 清空**、停声。 |
| `deathSfxPlay(fromT, speed)` / `deathSfxStop()` | `sfx-ui.js` | 阵亡那一路的**单向缝**：只有 `fx-death.js:startDeathPlay` / `finishDeathPlay` 调它（`typeof` 守卫）；「♪」关着时 `deathSfxPlay` 直接返回 `null`（连 `AudioContext` 都不建）。 |
| `animPlanFlight(record)` | `anim.js` | 飞行层**起飞前**：查分类表、不飞 / 未登记判定、量一次源矩形（`stepPlayback` 在 `applyEffectDelta` 之后、重绘之前调）。 |
| `animLaunchFlight(plan)` | `anim.js` | 飞行层**重绘之后**：量落点并同步起飞；起 / 落点缺失静默跳过（层上留 `data-anim-missing`）。 |
| `animPlanPhase(record)` | `anim.js` | 阶段 / 回合飘字（U4-04）：`timing` 记录 → 判定 / 装备区上方的「XX阶段开始 / 轮到 X」；`durationOf` 对非牌移动恒 0，不占步长。 |
| `renderDiscardPanel()` | `table.js` | 弃牌堆面板（U4-05）正文：从 `tableViewForRender()` 的同一份视图按时间倒序画牌面，`renderTable` 末尾顺带刷新。 |
| `applyPindianDelta(record)` | `pindian.js` | 拼点弹窗（票 04）：一条 `pindian` delta → 弹窗开 3 秒；只读、全场可见（AI 打 AI 也弹），不读 `state.dialog`。 |
| `openDiscardPanel()` | `modal.js` | 顶栏「弃牌 N」的点击入口：开 `#t-discard-modal`（复用模态壳，点背景 / Esc 关）。 |
| `displayFactRecords(body)` / `attachDisplayFacts(records, facts)` | `session.js` | 服务端**显示事实**通道（`display_facts`）→ **挂到记录上**（"最后一条 `seq ≤ 事实 seq` 的记录"），在那条记录之后与它共用**同一次**重绘。**事实不占回放步**（早期实现给每个事实发一条 `live_only` 记录：一个事实多花一个步长 ≈100 ms、还多重建一次整桌，一批几十条就是几秒的"操作变慢 + 闪一下"）。缺 `seq` / 缺 `key` 的条目丢掉（fail-closed）。 |
| `applyDisplayFact(fact, view)` | `session.js` | 显示事实的**通用**写入口（ui-live-refresh 票 02/03）：按服务端声明的 `scope` 落到 `snapshot.players[seat][key]` / `snapshot[key]` / 顶层 `[key]` / 技能条的 `appearance`（整份替换）、`skills`（技能条目的动态字段，skill-detail-ux 票 03：`[{seat, skill_id, fields}]` 按 (seat, skill_id) 写回 `view.skills[]` / `players[].skills[]` 的既有条目，`fields` 里有什么同名键就写什么）。**没有任何逐字段分支**——新增显示字段零前端代码。 |
| `viewFingerprint(view)` | `session.js` | 空转轮询"变了没"的判据（票 01 起是整份摘要）：遍历视图里**除传输键外**的每一格做稳定序列化（`VIEW_FINGERPRINT_SKIP` 里逐条写了为什么跳过：增量通道 / 游标 / 自带通道的 `pending`·`harvest` / 一次性 `setup`）。新增载荷键自动进摘要。 |
| `PAYLOAD_KEYS` | `projection.py` | 网页载荷**每一条键**的刷新通道登记表（ui-live-refresh 票 02）：`delta`（记录流逐事件派生）/ `fact`（显示事实）/ `static`（局内不变）/ `own`（自带通道）/ `commit-only`（今天为空，必须写理由）。`tests/test_web.py::test_every_web_payload_key_declares_its_refresh_channel` 拿**真会话的真载荷**逐键核，漏登记 ⇒ 红。 |
| `display_fact_values(session, cadence=…)` / `Session.sample_display(cadence=…)` | `projection.py` / `session.py` | 显示事实的采样：`Engine.run` 的 `stop_when`（每 `_step` 一次，票 19 的既有钩子）里采**便宜那一档**（`cadence="step"`），每次响应再采全部（`cadence="view"`，含整桌现算的 `distance_bonus`）。变了才追加 `{seq, scope, seat, key, value}`（`seq` = 那一刻记录流末条）。投递游标是**事实计数**（`display_seq`）。**成本纪律**：这一档是**乘批长度**的——`build_skills`（≈3.3 ms/次）与整桌距离表（≈0.3 ms/次）留在每步一档时，一次操作从 15 ms 变成 1.7 s（实测），故外观组件走定向构造器、`distance_bonus` 声明 `cadence="view"`。只对网页会话采样（`track_display=True`）。**skill-detail-ux 票 03**：技能条目的动态字段也走 step 档——`PAYLOAD_KEYS[("skills", "dynamics")]` → `projection.py:_skill_dynamics_fact`（名单 `SKILL_DYNAMIC_FIELDS`，与前端 `session.js` 那份同名常量由 `tests/test_web_static.py::test_the_skill_dynamic_field_list_agrees_with_the_client` 逐字核），只读缓存位段（`resolve_instances` 两次作差得 `state` + `skill_level` / `awakening_skill_awakened` / `limited_skill_used`），**不**每步重建 `build_skills`。 |
| `openAvatarAppearance(skillId)` / `closeAvatarAppearance()` | `avatar-appearance.js` | **技能外观组件**的只读入口（票 05）：技能按钮的中键（`auxclick` 的 `button === 1`）与按钮区「只查看」（左键 / 中键）都调它——开 `#t-avatar-modal`（自己的遮罩 + 关闭按钮 + ESC 三个出口），**不发动任何东西**、不改选择态、不发请求、不进 `selectionEnabled()`。 |

## 「选一项」的选中态（qunying 票 04）

用户 2026-11-21 实机验收「选择选项后没有高亮」的落点。**一个统一类 `.is-selected`**（定义只在
`options.js:OPTION_SELECTED_CLASS`，样式只在 `static/style.css`），判据是**形状驱动**的
（`SELECT_OPTION` / `option_seats` / `stepDialogKind === choice`），不认技能 id：

| 面 | 渲染 / 点击落点 | 选中态怎么来的 |
|---|---|---|
| 牌桌小选项按钮组（`renderKind` 的 `options`） | `options.js:renderOptionButtons` | 点击 ⇒ `state.selectedOption` + 重铺；重铺时 `paintOptionSelected` 按状态画 |
| 选择型弹窗（花色 / 牌名 / 类型，`choice`） | 同上（`dialog` 档）/ `modal.js:renderHeroCardBody` / `pending.js:renderActivationFace` | 一击即提交 ⇒ 点击当场 `paintOptionSelected(node, true)`，请求结束 `clearOptionSelected()` |
| 选座位（`renderKind` 的 `seat`） | `table.js:seatInteraction` + `interaction.js:selectOptionSeat` | 座位态里同时带 `tsel`（既有底座）与 `is-selected`（高亮环），类全集在 `seat-view.js:SEAT_STATE_CLASSES` |
| 单选项确认（`option-confirm`） | `options.js:renderOptionConfirm` | **不画选中态**（直提态）；[G1] 的"进行中"反馈 = `#t-options.is-submitting` 的一行「提交中…」 |
| 多选勾选面（`multi`） | `options.js:renderMultiSelect` | 参考面，**没动**（仍是 `.sel` + ☑） |

**生命周期**：点下来加上 → 提交 / 取消 / 超时 / 服务端拒收后摘掉。摘的入口只有
`options.js:clearOptionSelected` 一处；由 `pending.js:submitLeftAction`（请求结束后）、
`cancelOrClear`（送 Pass 之后）与 `options.js:submitDialogChoice`（一击即提交结束后）调。
边界：置灰项 `index < 0` 既不画也不接点击（[G2]）；回放期 `state.playback` 不画、点了也不发
请求（[G4]）；超时 / 代答走"新一视野 ⇒ `commitView` 的 `resetSelection()` + 重铺"，旧的选中
不跟过来（[G3]）。直提态的"进行中"判据是 `state.submitBusy`（请求真的在飞），不是"点了按钮"。
行为断言：`tests/support/ui_smoke.mjs` 的 `Q04-*`；接线断言：`tests/test_web_static.py` 的
`test_every_pick_one_face_paints_the_same_selected_class` /
`test_the_selected_state_is_cleared_on_submit_reject_and_never_on_disabled_or_replay`。

## 「目的地是牌桌点将」（qunying 票 09）

用户 2026-11-22 第三轮：「选择场上卡牌移动时，我选好了要移动的牌，然后应该直接点选场上角色
（而不是给出选项），如果角色该槽位已有牌无法移动，则不显示高亮框」。落点是【谦逊】效果② 的
**第二步**，它取代了 01 票"把非法目的地列出来画灰"的旧口径：

| 层 | 落点 | 形状 |
|---|---|---|
| 声明 | `active.py:QIANXUN_EFFECT_FLOW` 的 `to` 子步 | `PickSeats(pool=_qianxun_move_destination_pool, lo=hi=1, key="to")` ⇒ 清单下发 `Step.kind == "seat"`；池 = 唯一一份 `_qianxun_move_destinations`（源座位 / 槽位已有牌 / 区域被废除都不进池） |
| 牌桌 | `table.js:seatInteraction` 的预发动分支 | 座位是不是候选只读 `preactivationOptions`（服务端池 / 预览回包）⇒ 池内 = 既有 `.targetable` 高亮环 + click；池外 = **没有任何状态类、没有 click**（不新造类；`.tsel` / `.is-selected` 仍是选中态） |
| 点击 | `preactivation.js:selectPreativationSeat` | 点了再复核一次池（`options.includes("seat:N")`），池外用合成事件也写不进答案 |
| 选项列表 | `preactivation.js:renderPreativation` 的座位步分派 | 座位步 `#t-options` **一个按钮都不铺**：目的地不再出现"选项列表" |

服务端候选 = 校验面 = 执行面（同一个池回调：清单 / `preview_step` / `_assign_activation` /
`run_flow` 四处读 `frame.data["preactivation_answers"]`）。行为断言：
`tests/support/ui_smoke.mjs` 的 `U-BRANCH-06` / `U-BRANCH-06b` / `U-BRANCH-07`；
`tests/test_hero_qunying.py::test_qianxun_move_destination_lists_illegal_seats_greyed`
（座位步 + 池 + 校验器拒收池外座位）/
`test_qianxun_effect_manifest_lists_each_effects_own_steps`；真会话载荷
`tests/test_web.py::test_the_qianxun_payload_switches_to_the_effect_event_after_the_cost`。

## 「能点的牌」的高亮（qunying 票 08）

用户 2026-11-22 第三轮：「不可选择的卡牌都置灰了，同时也让能选择的卡牌绘制高亮（尤其是场上的
可选择的卡牌，不做个高亮很容易忽视）」。**一个统一类 `.is-pickable`**（样式只在
`static/style.css`：`.mini-slot.is-pickable` / `.card.face.is-pickable`，与 `.dis` 的置灰互补，
**不**取"隐藏"），判据全部形状驱动，与置灰是同一份派生的两个结论：

| 面 | 渲染 / 判据落点 | 高亮怎么来的 |
|---|---|---|
| 牌桌槽位（任何座位的装备 / 判定：自己的「提供一张 B」/ 选牌面 / 预发动，跨座位公开区直选） | `seat-view.js:miniSlotNode` | 进交互分支后 `face.selectable`（`cardFace` / `publicZonePickFace`）⇒ `is-pickable`，否则 `dis` |
| 自己的手牌面 | `interaction.js:cardChip`（`usable` = `cardFace().selectable`，来自 `table.js:renderTable`） | `!static && usable !== false` ⇒ `is-pickable`；`usable === false` ⇒ `dis` |

边界：置灰项保持 `.dis`、**不加**这个类（[G2]）；无询问 / 回放没有可点态 ⇒ 一个都不高亮
（[G3]）；静态牌（预览 / 弃牌堆 / 舞台）两边都不算。样式次序：`.is-pickable` 排在 `.sel` /
`.picked` **之前**——选中 / 已选的高亮压过"可点"的常亮描边。同一票的第二条口径（2026-11-22
第三轮）＝ 判定槽**有牌时不画**「判定」：`miniSlotNode` 的槽名只在空槽挂，空判定槽照旧写。
行为断言：`tests/support/ui_smoke.mjs` 的 `Q08-01`…`Q08-05`（外加 U1-02h2 / U4-06e 已改写成
新口径）；接线断言：`tests/test_web_static.py` 的
`test_mini_slot_labels_are_drawn_only_on_empty_slots` /
`test_selectable_cards_share_one_pickable_class_on_the_table_and_in_hand`。

**派生显示字段 = 前端的第四条刷新通道**（ui-live-refresh；根因与取舍见 `.scratch/ui-live-refresh/spec.md`）：

网页载荷里有一批字段是**服务端每帧现算的显示字段**（`sealed_zones` / `hero_tags` / `hand_limit` /
`distance_bonus` / 顶层 `skills[].appearance` / `relics`），它们**不进记录流、没有 delta**
（`abolish_slots` / `gain_avatar_cards` 都明确"不发 delta"）。于是它们只能靠三件事刷新：

1. **显示事实**（`display_facts`）：回放期在**那一步**就生效——这是本票新增的通道；
2. **视图摘要**（`viewFingerprint`）：没有新记录时的空转兜底；
3. **`commitView`**：换局 / 批尾的权威覆盖（一直都在）。

新增显示组件的落点因此只有两处：`projection.PAYLOAD_KEYS` 加一行（+ `build`）、前端画节点。
**别再加第五条手写清单**——旧实现有四处（`applyLiveDelta` 的分支 / 指纹字段表 /
`adoptSkillLists` / `renderTable` 尾巴的 surface 钩子），漏一处就是"要等到下一次询问才更新"。

`hero_tags` 的条目除了 `{tag, label, parts?}` 还可以带 **`card`**（qunying 票 05；首个载体 =
祢衡【舌剑】的「牌堆顶的牌」）：`seat-view.js:fillHeroTags` 见到它就挂
`mouseenter/mousemove/mouseleave` → `showCardPreview`（与武将牌上的牌区**同一个**预览函数，
不另起一套悬停面）。没有 `card` 的标签不挂任何监听，既有标签零变化。

标签还可以带 **`description`**（纯文本解释）：`seat-view.js:fillHeroTags` 把它交给
`skillTipHost(chip, "note")`（主题浮层 —— skill-detail-ux 票 04 起不再写原生 `title`）。前两个消费者 =
huangfusong 票 03 的「整肃-擂进」一类任务标签（服务端自带 `description`）与 skill-detail-ux 票 04 的
术语标签「幽思境」/「鸷烈境」（服务端 `projection.py:_MO_REALM_DESCRIPTION` / `_ZHELIE_DESCRIPTION`，取自
`descriptions.json` 的 `terms` 段；**刻意**不叠加 `session.skill_text_overlay`）。`markerRows`（凶×N）不进这条通道。

**「肆恣 X」= 纯文本 + 动态数字 + 可选后缀，前端零改动**（bingshi-shi-zhonghui 票 09）：
势钟会【肆恣】的座位标签走**同一条** `hero_tags` 通道（服务端 `projection._sizi_badge` 读技能侧的
`sizi_window`，未激活不画；额外分支加「（额外）」），前端仍只是 `fillHeroTags` 画一个
`.hero-tag` chip——没有新字段、没有新 DOM、没有新监听。它同时是"**选项 id 就是中文**"这一招的
首个 A 族载体：`ask_option` 的 `option_texts` 只进弹窗的 `option_details` 行，选择型按钮读的是
`options.js:optionText` 的 `OPTION_LABELS[option] || option`，故「N 点」直接当选项 id 下发，
按钮上就显示中文（【奇谋】的「失去N点体力」同形）。

**「挟志：出杀次数 +N」= 同一条纯文本 chip，前端零改动**（bingshi-shi-zhonghui 票 10）：
势钟会【挟志】的座位标签由服务端 `projection._xiezhi_badge` 读技能侧公开读口
`xiezhi_slash_bonus`（座位字段 `Player.xiezhi_slash_bonus`），N = 0 不画；它同样只经
`hero_tags` → `seat-view.js:fillHeroTags` 画 `.hero-tag` chip，不新增字段 / DOM / 监听。
手牌上限那半**不**另画一条：既有的通用派生量「手牌上限永久+N」已经覆盖（绑定
`permanent_hand_limit_bonus`，与技能登记表无关），重复画会让同一事实出现两次。

**标记 chip 与标签的**去重规则（zhujun 票 02）：服务端 `display.seat_display` 在拼
`players[].markers`（`seat-view.js:markerRows` 画的「名称×数量」行）时，会把**效果定义自己
声明了座位标签**（`CATALOG[marker.effect].badge`）的标记**跳过**——那些任务由 `hero_tags`
的 chip 显示，不再各画一遍。判据读**声明**、不认技能名，故营 / 创 / 梦魇一类（效果定义没有
`badge`）逐字节不变；首个载体 = 整肃（「整肃-擂进」等，画在**标记持有者**的座位上，一枚任务
一条 chip）。**这一条是服务端过滤，前端零改动。**


## 技能文案读口与覆盖层（skill-detail-ux 票 01 / 02 / 03）

| 文件 / 入口 | 管什么 |
|---|---|
| `descriptions.py` | 描述**唯一读口**（前端零正则、零第二份文案）：`terms` 段（`TERM_DESCRIPTIONS`，19 条）与 `skills` / `cards` 同姿态（内容文件 v2）。**引号约定**住在 `TERM_QUOTE_RE` / `term_segments`——只有 `「…」` 是术语容器、整段精确命中术语表才切段（术语段另带叠加后的 `description`），`“…”` 牌名与 `【】` 技能名不参与切分，命不中的 `「」` 连引号算普通文本。读口都收可选 `overlay`（`display_skill_description` / `display_skill_levels` / `display_term_description` / `term_segments`，缺省 `None` = 纯基础文案）；裁「本仓」注记**只**作用于基础文案。 |
| `skill_text.py` | 文案覆盖层 `state/skill-text-overlay.json`（`{"skills": {id: {description?, levels?}}, "terms": {术语名: 解释}}`）的加载 / 保存：`load_skill_text_overlay`（fail-open，坏一条只丢那一条）/ `save_skill_text_overlay`（fail-closed，坏报文抛 `ValueError`、`.tmp` + `os.replace` 整表替换）；文件名 `SKILL_TEXT_OVERLAY_FILENAME`，落点跟着注册表的 `state_dir`。 |
| `serve.py` 的 `/api/skill-texts` | GET = 裸覆盖层、POST = 整表覆盖保存（坏报文 400 且一字节不写）：`GameRegistry.skill_text_overlay()` / `save_skill_text_overlay()`，与 `/api/prompts` 同姿态。`view` **每次请求**把覆盖层挂到 `session.skill_text_overlay`（保存后下一次请求生效）；`/api/heroes` 的技能条目出 `description` / `description_segments` / `level_max` / `levels`（`_hero_skill_payload`），对战载荷的同一份分段由 `projection.py:_skill_entry` 出（`seat_skill_display` / `build_skills` 各传 `overlay`）。 |

## 表现层自由区（用户可调，门禁只验形状）

用户 2026-11-12 裁定 A：下面三份是**表现层资产**，数值 / 文案可以随便改，门禁不比对具体值
（只验键集、可解析 / 非空、以及注册表里的结构不变式）。改完刷新页面即生效（静态文件每次
请求都从磁盘读），不必重启服务。

| 文件 | 管什么 | 门禁保留的判据 |
|---|---|---|
| `static/anim.ini` | 飞行 / 错峰 / 阶段飘字 / 各演出家族（剑光 / 雷电 / 火焰 / 铁索 / 阵亡 / 失血 / 回血）的毫秒数 | 键集与各模块的 `TIMING_KEYS` 一致、数值可解析、`0 < flight < impact ≤ total ≤ 上限`、`impact + fade ≤ total`、缺键退回内置默认 |
| `static/prompts.json` | 询问文案模板（键 = 技能 id + 步骤名） | 键是真技能 id、步骤名在 `step_requirements` / `SkillFlow` 里、非空 |
| `descriptions.json` | 技能 / 牌名描述全文 + 术语表 `terms`（19 条，skill-detail-ux 票 01 起 `SCHEMA_VERSION = 2`） | 键集 == `CATALOG`（覆盖）、全文非空 |

**为什么曾经会红**：`anim.ini` 的家族键块要求「磁盘值 == 前端 `DEFAULT_TIMING`」（删一行
ini 不静默改时长）；`descriptions.json` 有 6 处「以牌面逐字开头」的断言。裁定 A 把这两类
等值 / 逐字断言降为上面表里的形状判据——**只改 ini / 文案不再红**；代价是删一行 ini 不再有
测试提醒（行为由"缺键退回默认"兜住）。

## 页面层

- **开局页** `#page-lobby`：`lobby.js` + `core.js` 的目录请求；建局成功后 `applyView`。
- **牌桌** `#page-table`：`session.js` 驱动数据，`table.js` / `seat-view.js` / `card-view.js`
  画表体，`pending.js` / `options.js` / `modal.js` / `reveal.js` 画询问面。
- **回放页** `#page-replay`：`replay.js` 单独重建座位全区；**不经过** `stepPlayback`，也不播
  目标线 / 技能名 / 白光 / 高亮 / 体力闪。
- **剧本作者面**：`#view-script-editor` → `#view-script-values`（**位置纪律**：价值表排在编辑器
  **之后**，且绝不插在 `view-table` 与 `view-replay` 之间；判据 =
  `tests/test_web_static.py::test_the_script_values_view_sits_after_the_script_editor_view`）。

## 测试 / 烟测入口

- `tests/support/ui_smoke.mjs`：`node:vm` + 最小 DOM 垫片，按 `index.html` 顺序跑**真脚本**，
  喂真服务端响应与合成载荷（展示武将牌的 `heroCardPending` 与票 07 的投影载荷同形）。
  垫片的 `El.children` 是 **HTMLCollection 形状的活视图**
  （`length` / 下标 / `item` / 迭代，无数组方法）——测试遍历一律 `Array.from(...)` 或展开；
  集合断言用 `setEquals`，纯函数断言经 `ui.stageLane` 喂 `now`。U4-01 起垫片另有
  **确定性 `getBoundingClientRect`** 与登记式 `animate`（飞行层只读"矩形存在 / 动画参数"，
  不读真实布局与时钟）；damage-fx 再补 `<canvas>` + 记录型 2D 上下文（剑 / 雷的圆弧与火焰的贝塞尔火舌都在，票 03 起 `draw(t)` 走的是同一份真代码）、`Path2D`、
  **只排队不自动跑**的 `setTimeout` / `requestAnimationFrame`（演出寿命 / 错开按毫秒读，
  `U-DMG-*` / `U-CHAIN-*` / `U-DEATH-*` / `U-VITAL-*` 用 `runEarliest` 显式推进），以及 `localStorage` 与一次性的
  `removeEventListener`（`U-SFX-*` 的解锁与开关记忆）。阵亡的 `#t-death-fx` 与另两张演出层一样
  在 `RECT_TABLE` 里有整壳矩形（`damageFxBoxOf` 的换算依赖它）。卡牌语音再补一个**假 `Audio`**
  （记录每个实例的 `src` / `pause`；`U-VOICE-*` 只读这份日志，页面上没有 `AudioContext`，
  语音模块也不建它）。铁索常态贴图的 `bakeStatic()` 结果**按尺寸缓存**（同一尺寸只烘一次），
  烟测 `M5-08d-b1` 读的是"贴图真的画进去了"（`#t-self-chain` 的 `width/height > 0`）。
- **剧本作者面的两条烟测前缀**：`SPC-*`（编辑器技能选择器，`m7-script-polish` 票 01）与
  `VT-*`（技能价值表视图，票 02），用例都在 `tests/support/ui_smoke.mjs` 里；
  `SPC-01…07` 覆盖目录请求 / 检索 / 左键加入 / 0~4 置灰 / 池 `×N` / 浮层正文 / 目录失败禁用，
  `VT-01…VT-07e` 覆盖格子数 / 左键 / 右键四档 / 筛选 / 切槽 / 保存 / 锁表。
- `tests/test_web_static.py` 里两个新家族的**模块形状**由 node 探针驱动真函数（不是读源码正则）：
  `SgsChainFX` 的 `create` / `bakeStatic` / `gameTiming` / `MODES` / `STATIC` 与 `SgsDeathFX` 的
  `create` / `PARAMS` / `gameTiming` 各跑一次，`anim.ini` 与 `DEFAULT_TIMING` 逐键对表。
   **体力层**（vital-fx 票 02）同理：`vital_fx_probe` 驱动 `vital-fx.js` 的家族表 / `vitalFxRendererFor` /
   `vitalFxCapFor`（1–8、缺省 2、钳在读者侧）/ `vitalFxHoldFor` 与 `vitalFxPlaybackHold`（在播 + 排队）；
   票 03 / 04 的四个模块全局名登记在 `_VITAL_FX_GLOBALS`（票 03 已补失去体力那两行）。
   失去体力的**画面**（票 03）由 `hp_loss_fx_probe` 驱动真 `SgsHpLossFX`：字段表由
   `DEFAULT_TIMING` 生成、`warp` 锚点、`spot ≤ break ≤ num ≤ total ≤ 2200` 四条钳制、导出链的
   2.65 / 2.90 / 3.35s、飘字真实点数（`-4`）；**音效**由假 Web Audio + 假 `OfflineAudioContext`
   跑 `SgsHpLossSfx` 的三档排程，cue 时刻与时间轴的 `SPOT` / `IMPACT` / `NUM` 对表。
- `tests/support/ui_bridge.js`：把前端入口按名字挂到 `globalThis.__bridge`（烟测里叫 `ui`），
  缺项容错；`applyView` / `submitAction` 默认先把回放跑完，要看中间态用
  `applyViewRaw` / `submitActionRaw` 配 `stepPlayback`。
- **`settleOpening` 的 60 s 停滞已收口（settle-opening-race 票 01，2026-11-23）**：根因不在
  前端——`GET /api/sessions/<id>` 会推进引擎，而 `finishPlayback` 的立即 `refresh()` 不 await，
  `settleOpening` 又补一条取增量；两条请求并发 `engine.run`（接入层是 `ThreadingHTTPServer`，
  注册表原先不加锁）会把会话打坏，之后每条请求都错，烟测就在那 60 s 空转（报错串形如
  `开局批播完之后没有拿到下一份视图……4xxx 轮 / 6000x ms`）。现在
  `serve.py:GameRegistry.request_scope()` 把「读会话 → 推进 → 落盘 → 出视图」串行化（取增量 /
  应答 / 预览 / 建局同一把锁），烟测这条重复取增量**保留**——它就是这条保证的压力样本。
  若再见同一条报错串：按回归处理，先看
  `tests/test_web.py::test_two_concurrent_increments_on_one_session_are_serialized`。
- `tests/smoke-web.sh`：临时服务 + `ui_smoke.mjs` + 收尾（实测 60–70 s）。**给人用的快回路**，
  不在 `tests/run_all.sh` 里。
- `tests/test_web_static.py`：静态清单（脚本顺序 / strict）、身份配比副本、CSS 设计单位，
  以及 `children` 数组方法禁令。
- `tests/test_web.py`：接入层纯函数与真会话 / HTTP 用例（不 `serve_forever`）。
- `tests/test_web.sh`：端到端门禁——真服务、完整 8 人局、超时代答、静态资源 `node --check`，
  并跑一遍 `ui_smoke.mjs`。

## 实机验收

改动 DOM API 的 UI 票在 `resolved` 前走一遍真实浏览器（`bsk`）：配方见
`docs/agents/acceptance-web.md`；评审的判断题口径见 `CODING_STANDARDS.md` §4 / §6。

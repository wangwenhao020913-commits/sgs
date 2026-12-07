/* 把前端脚本的入口挂到 globalThis.__bridge，**对缺失项容错**。
 *
 * 为什么要容错：`/tdd` 的红必须落在**断言**上。若桥硬引用一个尚未实现的函数，红会变成
 * 加载期的 ReferenceError，测试就分不清"功能没写"与"桥写错了"。
 *
 * 做法：用 `eval` 按**名字**去作用域链上取——`const` / `function` 的绑定在 vm 的词法作用域里，
 * 未必是 vm 全局对象的属性（用 `name in globalThis` 会漏），而 `eval` 看得见它们；
 * 取不到就是 undefined，不抛错。
 *
 * **回放（报障 3）**：前端的 `applyView` / `submitAction` 现在会先播事件再提交视图。
 * 烟测不跑真实计时器（`window.setTimeout` 是空实现），故这里把这两个入口包一层：
 * 默认**立刻把回放跑完**（等价于"等动画播完再断言"），需要观察中间态的用例改用
 * `applyViewRaw` / `submitActionRaw` 配合 `stepPlayback`。
 */
{
  const names = [
    "state", "applyView", "renderPending", "skillInkOpacityAt", "skillInkFxClear", "buildAction", "submitAction",
    "loadRuns", "openReplay", "renderReplay", "renderLog", "phaseLabel",
    "cardUsable", "cardCandidates", "clearSelection", "renderTable", "actionLabel", "renderSkills",
    "ACTION_KIND_LABELS", "PHASE_LABELS", "keepRecord", "timingLabel",
    // 手选（票 01）：候选索引 + 焦点/目标 + 自动选中 + 渲染路径分派
    "cardIndex", "cardEntry", "cardSelectable", "isLegalCombo", "autoCombo",
    "pickerSeats", "pickerTargetHint", "toggleFocus", "selectTarget",
    "renderKind", "resetSelection", "isHandPick", "sameCombo", "HAND_PICK_KINDS", "needsPicker",
    // 本轮报障：公开处理区（五谷亮牌）+ 询问上下文 + 遗计"交给谁"的座位点选
    "selectOptionSeat",
    // W1：座位多选面——判据（`SELECT_OPTIONS` ∧ `option_seats` 非空）+ 点座位切换选中。
    // 探针用它点两个场上武将、断"一次提交送全部选中座位"；烟测用它断置灰 / 上限 / 重绘不丢。
    "isSeatMultiStep", "toggleSeatMultiPick",
    // 报障 2 / 4：转化技来源索引（【龙胆】）与转化模式切换（W4-2 的宽松保留）
    "cardAliases", "toggleConvertSkill", "providePickStays", "prunePreativationAnswers",
    "seatChoices",
    // 票 01：技能流水线的「取消」（候选里有 Pass 就送出去，否则只清本地选择）
    "cancelAction", "cancelOrClear",
    // W4-1 / W4-2：预发动清单（本地态、复合动作、取消零提交、被动入口）
    "preactivationManifest", "enterPreativation", "togglePreativationCard",
    "advancePreativation", "selectPreativationSeat", "selectPreativationOption",
    "buildPreativationAction",
    // 票 08：清单"填完没有"的唯一判据（步骤提示 / 提交 / 页脚同读）
    "firstUnfilledPreativationStep",
    // 票 08（table-ux-overhaul）：去弹窗 / 自动推进 / 取消回第一步——判据与复位口
    "preactivationStepSingleValue", "preactivationNeedsExplicitStep",
    "preactivationShouldAutoAdvance", "preactivationAdvanceAllowed",
    // 票 16：「能不能交」只有这一个判据（页脚 / 提交键 / buildAction 同读）
    "preactivationSubmitAllowed", "preactivationPreviewFresh",
    "preactivationAdvanceNow", "preactivationConfirmable",
    "preactivationAtFirstStep", "resetPreativationProgress",
    "preactivationDialogKind", "preactivationStepHint", "submitLeftAction",
    "preactivationStepKind", "preactivationOptions", "preactivationCardOptions",
    "preactivatedSkill", "isPassivePreativation", "renderPreativationEntry", "setActionLabels",
    // W7-01b：清单座位步多选（max > min）+ 借刀窗口首项（Bn）预选 / 必选
    "preactivationSeatMulti", "preactivationRequiredSeat", "applyPreativationDefaults",
    // W7-03（D4）：逐来源上限——命中池行的 `max` 收住座位步的可选数
    "preactivationPoolRow", "preactivationStepCap", "preactivationSeatCap",
    // W5-02b：手牌入口的预发动（借刀）——点手牌 ⇒ 两步清单 ⇒ 带 designations 的 UseCard
    "cardPreactivationManifest", "enterCardPreativation", "alternativeLabel",
    // 报障 3：事件回放（步长按钮 0.1–0.5s，默认 0.1）+ 效果区逐事件派生 + 描述文本
    "flushPlayback", "stepPlayback", "renderProcessing", "applyEffectDelta", "DELAY_STEPS_MS", "describeEffect",
    // 票 14：开局批之后的"立即 refresh"——烟测没有计时器垫片自己跑轮询，暂停在中间态时
    // （五谷逐目标 / 还没轮到人类）由它显式再取一次增量，与真客户端的 2 s 轮询同一条路。
    "refresh",
    // damage-fx-natures 票 07 / 09：回放暂停——登记口（通用：以后 回复体力 3 档 / 其它演出同形）
    // + 只读读数（原因串）与轮询间隔。烟测据此断"不是只有伤害能冻住回放"与"没有上限"。
    "registerPlaybackHold", "playbackHoldReason", "PLAYBACK_HOLD_POLL_MS",
    // vital-fx 票 02：体力演出的排播层——家族表 / 唯一的 cap 口 / 时停判据 / 两条事件源与
    // 三处收尾钩子（`vital-fx.js`）。烟测只读这几口，不碰它的内部状态。
    "VITAL_FX_FAMILIES", "VITAL_FX_STAGGER_MS", "VITAL_FX_CONCURRENCY",
    "vitalFxFamilyFor", "vitalFxRendererFor", "vitalFxCapFor", "vitalFxTiming",
    "vitalFxVariantOf", "vitalFxHoldFor", "vitalFxPlaybackHold",
    "fireHpLossEventsThrough", "fireVitalEventsThrough",
    "vitalDropStalePlays", "clearVitalFx",
    // U3-01 / D5：舞台项寿命的纯函数——烟测直接喂 `now` 断 visible / fading / gone（D15）
    "stageLane",
    // U4-03 / D9：批量停留的纯函数（0.5×(N+1) 秒）——烟测直接喂 N（缺省按 1）。
    "stageHoldMs",
    // W4-6：回放页（全区域增量重建 / 询问面板 / play-pause / 步长 / 空壳引导）
    "renderEffectCards", "replayStep", "replaySeek", "toggleReplayPlay", "stopReplayPlay",
    "renderRunList", "runRow",
    // 票 14：「提供一张 B」的就地渲染 + 置灰纯函数（cardFace）
    "isProvide", "provideSlotIndex", "cardFace", "cardFaceNode", "activateCard", "renderProvide", "toggleProvidePick",
    // 用户 2026-12-04 第二轮：牌名印全名、按字数收字号（纯函数，烟测直接喂字数断返回值）
    "cardNameFontSize",
    // 票 15：选择面的张数上限（读服务端 spec.total）+ 槽位点选（【遗计】一次两张 / 取消）
    "selectionCap", "toggleSlotPick",
    // 弃牌阶段的点手牌收进待弃置集合（U2-05 只读态要逐入口钉 no-op）
    "toggleDiscardPick",
    // W6-03：观星双行排列（规格 / 布局 / 点选移动 / 提交载荷）
    // W6-07：牌面只读 `pending.revealed`（`arrangeCards` 是唯一读取口）
    "renderArrange", "arrangeCards", "arrangeSpec", "arrangeAction", "arrangeKey", "initialArrange",
    "arrangeRowOf", "arrangeMoveTo", "arrangePick", "arrangeDrop",
    // 票 19：开局点将——列表拉取 + 开关（关了 = 置灰 + 建局不带 my_hero）
    "loadHeroCatalog", "fillHeroOptions", "syncPointjiang",
    // 用户 2026-11-07：装备 / 判定槽的简略牌面（花色点数 / 转）与跟随鼠标的卡牌预览
    "miniSlotNode", "showCardPreview", "moveCardPreview", "hideCardPreview",
    // 票 13：将池预设——5 槽切换 / 编辑 / 保存，真名分组渲染，真名池不足的拒绝判据
    "heroVersions", "heroPools", "loadHeroPools", "saveHeroPool", "currentBans",
    "renderPoolSlots", "renderHeroPool", "selectPoolSlot", "togglePoolBan",
    "poolBlockReason", "syncPoolHint",
    // M5-01b：开局页牌堆档位——列表拉取（选项/文案全来自服务端 GET /api/decks）
    "loadDeckCatalog", "fillDeckOptions",
    // M7 票 20：剧本模式的开局页——三态回包 / 摘要行文案 / 三态纯派生 + 五个动作与两个确认框。
    // 烟测走真 DOM 点击与真端点（建 / 续 / 删 / 恢复档都打到服务端）；只从桥上调**没有可见
    // 按钮**的那几个口：退出确认框（入口归票 21 的牌桌）与纯函数（摘要 / 三态派生）。
    "scriptLoadSave", "scriptApplySave", "scriptSummaryText", "scriptLobbyView",
    "scriptNewScript", "scriptOpenPicker", "scriptChooseScript", "scriptChooseHero",
    "scriptCreateRun", "scriptContinueRun", "scriptAbandonSave", "scriptRestoreBackup",
    "scriptExitConfirm", "scriptSuspend", "scriptClosePicker", "scriptCloseConfirm",
    "wireScriptLobby",
    // M7 票 21：棋盘 + **共用**节点图渲染器（棋盘与编辑器同一个入口，D26）。
    // 烟测要断"两处调的是同一个函数"（`scriptGraphDrawCount()` 的读数）、两档宽度下的几何
    // 不重叠（`scriptGraphLayout` 的纯函数面）、以及点节点 / 刷新 / 死路错误行的真路径。
    "scriptGraphRender", "scriptGraphLayout", "scriptGraphDrawCount", "SCRIPT_GRAPH_ICON_PX",
    "SCRIPT_COMPACT_ICON", "SCRIPT_COMPACT_COLS",
    "SCRIPT_GRAPH_CELL_W", "SCRIPT_GRAPH_CELL_H", "SCRIPT_GRAPH_TITLE_H",
    "scriptGraphNodeState", "scriptGraphIconMarkup", "scriptGraphEdgeLabel",
    "scriptBoardShow", "scriptBoardRender", "scriptBoardRefresh", "scriptBoardEnterNode",
    "scriptBoardSync", "wireScriptBoard",
    // 2026-12-03（用户裁定）：悬停纸签照原型只留五行，整份战斗简报搬到战斗面 ——
    // 简报的**行文案**是 `scriptBoardBattleBrief`（纯函数，不碰 DOM），铺行在
    // `scriptFaceRenderBattle`；烟测两口都调（前者断内容、后者断真渲染）。
    "scriptBoardBattleBrief", "scriptFaceRenderBattle",
    // M7 票 22：整备面 / 结算与选择弹窗 / 事件 · 商店 · 问号揭晓三面。烟测读的只有形状常量
    // （24 格 = 8 列 × 3 行 / 遗物 ≤6）与"进节点后不可编辑"的判据；DOM 走真点击。
    "SCRIPT_BACKPACK_SLOTS", "SCRIPT_LOADOUT_COLS", "SCRIPT_LOADOUT_ROWS",
    "SCRIPT_RELIC_SLOTS", "SCRIPT_ITEM_KIND_LABELS",
    "scriptLoadoutState", "scriptLoadoutEditable", "scriptLoadoutSync", "scriptLoadoutRender",
    "scriptBackpackFull", "scriptRelicFull", "scriptItemRow",
    "scriptLoadoutSwap", "scriptLoadoutDiscard", "scriptLoadoutPut",
    "scriptFaceRender", "scriptFaceRevealInner", "scriptSettleOpenBattle", "scriptSettleSubmit",
    "scriptLoadoutAfterEnter", "wireScriptLoadout",
    // M7 票 23：棋盘 ↔ 牌桌的换场（战斗就是现有牌桌）+ 牌桌侧的三处显示 / 只读遗物栏。
    // 烟测走真端点：`scriptBoardEnterNode` 之后自动进牌桌，打完点「回棋盘结算」走既有结算流程。
    "startSessionView", "scriptBattleEnter", "scriptBattleReturnToBoard",
    "scriptBattleTableSync", "scriptBattleFinished",
    "pveGlobalText", "pveGlobalNode", "heroNameOf",
    // M7 票 25：编辑器（实体列表 / 网格拖放 / 画边 / 校验面板）。烟测走真 DOM 点击与真端点；
    // 桥只额外挂**没有可见按钮**的纯入口（选择 / 编辑 / 拖放 / 画边 / 解除 / 跳字段 / 重读）。
    "scriptEditorShow", "scriptEditorLoad", "scriptEditorRender", "scriptEditorReload",
    "scriptEditorChoose", "scriptEditorEdit", "scriptEditorNew", "scriptEditorSave",
    "scriptEditorCancel", "scriptEditorClone", "scriptEditorRename", "scriptEditorDelete",
    "scriptEditorSaveGrid", "scriptEditorDrawEdge", "scriptEditorUnlinkEdge",
    "scriptEditorSetEdgeRequires", "scriptEditorJump", "wireScriptEditor",
    "SCRIPT_EDITOR_KINDS",
    // U1-03：提示条右端动作的候选下标 + 倒计时的三色纯函数 / 渲染（烟测只读这三口）
    "rightActionIndex", "countdownPhase", "renderCountdown",
    // U2-07（票 07）：排列超时自动提交（唯一例外）+ 提交 / 放弃按当前排列执行。
    "arrangeHasPass", "ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS", "arrangeAutoSubmitDue",
    "arrangeAutoSubmitRemain", "maybeAutoSubmitArrange", "submitRightAction",
    // U2-01（D7）：三页共用一条顶栏的导航态（show 是高亮 / 禁用 / 切页的唯一落点）
    "show", "syncNavState", "NAV_BUTTONS",
    // U2-05（D8）：只读态的唯一判据（selectionEnabled）与"这一步的表面"（stepDialogKind）。
    // U2-06：询问弹窗的四种模板种类名（票 07–12 只往 stepDialogKind 里加分支）。
    // U2-08：未知区域模板的渲染口（装备分组只由载荷决定，模板级用例直接喂载荷）。
    "selectionEnabled", "stepDialogKind", "DIALOG_KINDS", "renderUnknownZone",
    // 票 06：未知区域弹窗的**多选档**——点一张 = 切换选中（`toggleUnknownZonePick`），
    // 一击即提交的旧档仍是 `submitUnknownPick`（`cap === 1` 不回归，探针两侧都跑）。
    "toggleUnknownZonePick", "submitUnknownPick",
    // U2-11（D4 / D10）：亮牌模板（五谷 + 票 12 遗计复用）——判据 / 数据 / 渲染 / 一击提交。
    // `isRevealStep` 住在 modal.js（只读判据源），渲染口在 reveal.js；烟测直接喂合成载荷。
    "isRevealStep", "revealData", "revealHintText", "renderReveal", "submitRevealPick",
    // 票 93：两行观看手牌——判据 / 行拆分 / 置灰 / 点选 / 渲染 / 提交下限（读 spec）。
    "isWatchTwoRowsStep", "watchRows", "watchRowLabel", "watchRequiredCount",
    "watchDuplicateCardId", "toggleWatchPick", "watchRowsHint", "renderWatchRows",
    "WATCH_EMPTY_MESSAGE", "WATCH_DUPLICATE_MESSAGE",
    // M5-08a：火攻 —— 亮牌步（亮牌模板 / 一击提交）+ 同花色弃牌（点自己的手牌）+ 舞台亮牌
    "isPickRevealStep", "isOwnHandSinglePick", "renderOwnHandPick", "submitOwnHandSinglePick",
    // table-ux-overhaul 票 09：自己区域的直选判据（火攻亮牌步 / 雌雄弃牌步）与花色上限置灰
    // 票 15 起置灰改读**选牌预览**回包的 `disabled`（票 09 的 `ownZoneSuitTaken` 已退役）。
    "isOwnZonePick", "ownZoneSlotsVisible", "ownHandSlotsKnown",
    "ownPickPreviewSupported", "ownPickPreviewEnabled", "ownPickSlotDisabled",
    "ownPickSubmitAllowed", "ownPickPreviewIssue", "ownPickGreyNote",
    "applyRevealDelta", "stageRevealCards", "renderRevealedCards", "describeReveals",
    // M5-08b：铁索 1–2 目标（沿用点座位多选）+ 重铸入口（独立 Reforge，一击即提交）
    "reforgeAction", "renderReforgeEntry", "submitReforge", "describeRecord",
    // M5-bugfix（借刀预发动）：展示卡 → 纯 CardRef 的唯一投影口
    "bareCardRef",
    // M6 票 19：混合池武将名（目录兜底）/ 技能三态徽标 / 逐事件派生的轮次与额外回合
    "heroDisplayName", "skillStateLabel", "applyLiveDelta",
    // U4-01（D1/D2/D3/D5/D6）：飞行层——分类表时长 / ini 载入 / 起飞前量源 / 重绘后起飞。
    "animDefaults", "animConfig", "animParseIni", "animLoadConfig",
    "animReady", "animOnConfig", "animPlanFlight", "animLaunchFlight", "durationOf",
    // 星甘宁票 02 / spec §4.6：HERO 区引用的落点（`hero` 分支的两条座位读法）。烟测直接调它
    // 断"自己座位 = 额外区那张牌 / 其他座位 = 那一行的标签节点"，不经过飞行层。
    "animAnchorFor",
    // fx-layer-merge 票 01：三张特效层合并后的**合成次序**读数（`["damage", "vital", "ink"]`，
    // = 合并前的 DOM 次序；烟测据此钉"不按注册顺序"）。
    "fxStageOrder",
    // U4-02（D7/D8）：节奏 = base + 该条动画 × base/100（纯函数，烟测直接喂 {base, record}）。
    "delayOf",
    // huo-taishici-xunyu 票 04：拼点弹窗——载荷派生 / 回放入口 / 停留常量（只读展示面）。
    "pindianPlan", "applyPindianDelta", "showPindian", "hidePindian",
    "PINDIAN_HOLD_MS", "PINDIAN_VERDICTS",
    // table-ux-overhaul 票 01：事件流滚动窗口（DOM 上限 / 两份本地序列的裁剪）与
    // "这一条记录会不会改表体"的快速判据（回放步不再每条都整桌重建）。
    "LOG_ITEM_LIMIT", "appendNarrativeEntry", "appendLog", "trimLogItems", "trimStreamState",
    "recordTouchesTableView", "NON_TABLE_DELTAS",
    // 环桌几何的两份真源（`RING_STAGE` 跟着底栏 291 一起变）：烟测按真常量现算，不抄 579 / 263。
    "RING_STAGE", "RING_SEAT",
    // table-ux-overhaul 票 07：提示区单一 reset（`#t-choice` 的寿命口）+ 文案模板
    // （逐级累加 / 三层回退 / 白名单 / 覆盖层）+ 空转期的快照指纹（与票 10 共用）。
    "resetAskSurface", "setAskChoice", "resetAskChoice", "ASK_CHOICE_VERDICT_TTL_MS",
    "promptReady", "promptLoadTemplates", "promptTemplateFor", "promptComposedText",
    "promptQuestionForStep", "promptGenericStepText", "promptStepSlots", "promptRenderTemplate",
    "promptWindowAsk", "promptApplyWindowAsk", "promptEditTarget", "promptEditCurrent",
    "promptSaveOverride", "promptClearOverlay", "promptExportOverlay", "promptExportCurrent",
    "promptProblems", "promptFileTemplates", "PROMPT_SLOT_WHITELIST",
    "viewFingerprint", "applyIdleRepaint",
    // 票 18（服务端 D 方案）：**视图级**五谷状态（`view.harvest`）——空转期重画亮牌节点、
    // 内容指纹（同状态不重画）、以及"用视图级状态重画"这一个口。烟测喂合成 `view.harvest`。
    // 票 19：`harvestStateWithoutPending` = **没有询问**的空窗里还该不该显示亮牌窗（逐目标暂停）。
    "applyIdleHarvest", "harvestFingerprint", "viewHarvestState", "repaintRevealFromHarvest",
    "harvestStateWithoutPending",
    // shan-baozuoci 票 05：技能外观组件（化身）——判据 / 两行渲染 / 只读检视窗 / 取消文案。
    // 烟测喂**合成载荷**（服务端那一侧由 `tests/test_web.py` 钉），这里只读这些口。
    "APPEARANCE_KINDS", "AVATAR_LOOK_LABEL", "AVATAR_CANCEL_LABEL",
    "appearanceKindOf", "isAvatarAppearanceStep", "appearanceTitleFor", "appearancePassLabel",
    "avatarRowSelectable", "avatarFocusCard", "toggleAvatarCard", "avatarSkillRowNode",
    "avatarRenderTarget", "dialogChoiceIndex",
    // 只读检视窗的层级次序（票 05 的 ESC 判据）：烟测要同时开两窗才断得出"先关最上面那层"。
    "syncHeroModal",
    "submitAvatarSkill", "renderAvatarAppearance",
    "avatarModalIsOpen", "avatarAppearanceOfSkill", "openAvatarAppearance",
    "closeAvatarAppearance", "syncAvatarAppearance", "syncAvatarModalChrome",
    "skillAppearanceButton", "skillOffer",
    // 2026-12-06 手牌堆叠（hand-stack 票 01）：步长纯函数（dsu 口径）+ 下限 + 一页的宽度。
    // 烟测直接喂运行时量（可用宽 / 卡宽）断"8 张不重叠 / 20 张压缩 / 60 张触底 / 一页一屏"；
    // 显隐同步与滚动入口仍是同两个口（`HAND_SCROLL_MS` 那套 1s / 3 张牌距已随旧翻页撤掉）。
    "handStackStep", "MIN_STEP", "handPageStep", "syncHandNav", "scrollHand",
    // 2026-12-07 弃牌保留模式（hand-stack 票 03）：`discardPlan` 是两种模式的**唯一派生**
    // （`{discard, keep, cap, need, ok}`）；烟测直接喂合成载荷断两种模式的集合与封顶。
    // 验收修复：`selectionError` 是 `submitAction` 的无条件前置闸——保留模式送补集时它若
    // 还在拿 `picks.length` 比 `action.cards.length`，点「提交」会在发请求前被拦下。
    "discardPlan", "selectionError",
    // 2026-12-05：牌桌特写的源图封顶——有效倍率与面板读数都是纯函数，烟测直接喂数。
    "heroCropEffectiveZoom", "heroCropReadoutText",
  ];
  const out = {};
  for (const name of names) {
    const value = globalThis.eval(`typeof ${name} === "undefined" ? undefined : ${name}`);
    if (typeof value !== "undefined") out[name] = value;
  }
  // 原始入口（不自动冲刷回放）：观察中间态的用例用它。
  out.applyViewRaw = out.applyView;
  const rawSubmit = out.submitAction;
  // 文件头注释早就写了 `applyViewRaw` / `submitActionRaw` 这一对；后者此前没挂上，
  // 于是"提交之后、整批回放还没播完"的中间态在烟测里观察不到（M6 报障的红命令要用）。
  out.submitActionRaw = rawSubmit;
  out.applyView = (body) => {
    out.applyViewRaw(body);
    if (out.flushPlayback) out.flushPlayback();
  };
  out.submitAction = async (...args) => {
    const result = rawSubmit ? await rawSubmit(...args) : undefined;
    if (out.flushPlayback) out.flushPlayback();
    return result;
  };
  globalThis.__bridge = out;
}

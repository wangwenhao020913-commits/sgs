# 极端情况清单（Edge Cases）

每条技能做第 6 问时过一遍这张清单：**命中哪条，就在票面写一句"本技能怎么办"，并给一个测试名**。
清单按"形状"分组——你选了哪种形状，就重点过那几组。

总纪律四条（适用于全部形状）：

1. **不发没有候选的询问**。没有可选项时，要么整条技能取消（零副作用），要么在**候选阶段**就
   不提供入口——绝不发一条玩家无法合法应答的询问。
2. **"可以不选"与"必须选但没得选"是两件事**。前者给 `Pass`；后者整条取消。
3. **每个效果都要问一句"这里会不会挂起"**。效果里只要搬牌，就可能内联触发别人的钩子；会挂起
   就要有帧内游标（重入既不重做也不漏做）。
4. **操作者 / 目标阵亡不是"整个效果取消"。** 逐段判可实现性：前置未生效则后续不派生，并列段
   各自判；不询问死者、不向死者授予；死亡时技能窗口例外（ADR-031 / G11）。

## 1. 通用组（所有形状都过）

| # | 问题 | 本仓的默认处理 | 去哪看 |
|---|---|---|---|
| G1 | 付不起（没牌 / 没装备 / 没手牌） | 候选阶段就不产出；已发动则在成本步取消（零副作用） | `_zhiheng_offers` 一类 |
| G2 | 付得起但**没收益**（满血给桃、牌堆空、限定技浪费） | 一般仍允许（玩家可以浪费）；但**无效果的候选**要问一句"该不该出现" | 【替身】满体力可发动 |
| G3 | 数量语义：任意 / 至多 / 恰好 / 至少 | 任意 ⇒ `lo=1, hi=None`（不含 0）；至多 ⇒ 上限 + `Pass`；恰好 ⇒ `lo=hi` | `readings.md` |
| G4 | 触发粒度：限定词 | 一张 / 1 点 ⇒ 逐张逐点；无限定词 ⇒ 逐事件 | `readings.md` |
| G5 | 多目标：逐目标还是整次 | 牌面写「一名角色…后」⇒ 逐目标（游标推进）；写「使用…后」⇒ 整次 | 【铁骑】逐目标判定 |
| G6 | 转化牌 / 虚拟牌 | 产物牌型 vs 来源牌区；「使用/打出」不看区 | 账本「能直接选牌…」与虚拟牌研究 |
| G7 | 挂起续跑 | 每个"已付 / 已摸 / 已展示"都要帧内游标 | `_jie_jianxiong` 范式 |
| G8 | 同帧第二次触发 | "是否发动"的答案会被第一次复用（已裁定，不改）。**同一个流程里问多遍"交给谁 / 选哪个"**要自己给每一问不同身份（`skill_id` 带序号，例：`f"{WEILIN}:assign:{n}"`）：引擎的答案缓存 / 应答积压按 `(kind, actor, 发问帧)` 认，两问共用一个身份 ⇒ 第 2 问直接读回第 1 问的答案，**还绕过本问的候选校验**（用户 2026-12-07 报障：【威临】"一人一张"变成同一角色拿多张）。引擎现已兜底报错（`Engine._require_legal_option*`） | `06`（§5「程序化约定与偏离一手」）F8 行；`tests/test_skill_flow.py::test_a_cached_option_answer_must_still_pass_the_current_face` |
| G9 | 状态在途中翻转（目标死亡、体力变化让判据翻假） | 在飞帧要继续（把判据定格在帧私有） | 界【谦逊】/【救援】的在飞放行 |
| G10 | 收尾：死亡 / 平局 / 断牌堆 | 摸牌短摸即平局；死亡走终局清栈 | `tests/test_death.py` |
| G12 | 一批牌**跨来源区**（手牌 + 装备区、手牌 + 牌堆顶 / 手牌等价区） | 直接把整批交给 `Engine.move_in_frame`：它按**当前所在区**分组、逐组搬，每组一条 `card_move`（`move_card` 只认同一个来源区域；自己拼批量 = `一次 move_card 只能有一个来源区域`）。**跨区分组仍是同一条操作、一次 `MOVE_AFTER`**；要拼多次搬牌成一条操作就用 `Engine.begin_operation` / `end_operation`（各次 `move_in_frame` 登记成操作里的步骤），别逐区各开一条操作。跨区 + `to_top` 会抛（分组后置顶次序表达不了），那种调用方自己分组 | 2026-12-08 retro 票 03；`tests/test_equipment_loss.py::test_a_batch_spanning_two_source_zones_moves_as_two_card_moves`；bug-batch-2026q6 票 09 / 10 |
| G11 | 操作者 / 目标在结算中阵亡 | 能实现则实现：逐段判；不询问死者、不向死者授予；前置未生效则后续不派生；并列段各自判；死亡时技能窗口例外（武魂） | `06`（§4 ADR-031）/ `GLOSSARY.md`「前置效果」/ 票 92 |
| G13 | 「失去牌」用哪一种读法 | `失去牌` 读 `loses_card`（牌真正离开自己的手牌 / 装备区；上装备、使用装备牌不算）；「失去最后一张手牌 / 失去手牌」读 `hand_loss`（牌离开过手牌区，去向不限，使用装备牌算）。两读法不同，按牌面选 | `06` §5.53 / §5.86；`GLOSSARY.md`「失去手牌」；`tests/test_move_semantics.py::test_hand_loss_is_a_card_leaving_the_hand_zone_even_when_it_lands_in_my_equipment` |

## 2. 按形状组

### 2.1 选牌类（`PickCards` / 手写 `ask_selection`）

| # | 问题 |
|---|---|
| C1 | 下限 0 允许吗？（本仓一律从 1 起；"0 张"不是合法动作） |
| C2 | 牌面写「手牌」还是「一张牌」？前者只手牌，后者手牌 + 装备 |
| C3 | 选自己的牌 ⇒ 牌面直选（`isOwnZonePick`），**不要**另铺面板 |
| C4 | 选项会影响候选面时（例：弃手牌 / 置装备），用 `exclude_cards` 可调用档收窄——**唯一判据** |
| C5 | 目标区域已有同位牌（同槽 / 同花色）时，是"可选但无事发生"还是"非法候选"？ |

### 2.2 选人类（`PickSeats`）

| # | 问题 |
|---|---|
| S1 | 含不含自己？（「一名角色」含、「其他角色」不含、「另一名其他角色」排除两个） |
| S2 | 可否选 0 名？（默认至少 1 名；"任意名"仍要 ≥1） |
| S3 | 目标池要不要按前序答案收窄？（`pool` 可调用档） |
| S4 | 池为空时整条取消，而不是发空询问 |

### 2.3 选项类（`PickOption`）

| # | 问题 |
|---|---|
| O1 | 某个选项此刻**不可能执行**（没手牌 / 目标没有空槽 / 出牌阶段没有目标）⇒ 两种处置都由 `PickOption.disabled` 表达：**删掉**（该名字在这个技能里根本不存在 ⇒ 用 `options` 可调用档收窄）或**列出来但置灰**（用户要看得出「这个名字此刻用不了」，票 04 §3 的蛊惑牌名弹窗）——置灰项由 `StepPool.disabled` 下发、`_assign_activation` **拒收**，界面画 `.dis` 且不接 click |
| O2 | 选项闭集要不要 `Pass`？（"可以不选"才给） |
| O3 | 两个选项的**先后顺序**是否影响结算（"选择结束后摸一张"= 所选那项**结算完**才摸） |
| O4 | 选项的中文标签：单选项 + `Pass` 走"提交/放弃"，**读不到** `OPTION_LABELS` |

### 2.4 钩子类（`Hook`）

| # | 问题 |
|---|---|
| H1 | `per_point` 还是整次？（看牌面有没有「1 点」） |
| H2 | 条件要不要自校"持有者是我"？（不自校 = 任何人挨打都触发；`tests/test_hero_catalog.py` 有机械检查） |
| H3 | 触发时要不要问"是否发动"？（牌面有「可以」才问；锁定技不问） |
| H4 | 回调里能不能提问？（能，但要 `return "stay"` 并有续跑游标） |
| H5 | 同一时机上有别的技能时，顺序有没有依赖？ |

### 2.5 修饰器类（`Modifier`）

| # | 问题 |
|---|---|
| M1 | 改的是**主体侧**还是**客体侧**？（马术 vs 卧龙马） |
| M2 | 连续型（查询期算，失去即消失）还是一次性（落座位状态）？ |
| M3 | `None` 表示"无限制"的挂点（`COUNT_LIMIT` / `DISTANCE_LIMIT`），别把它当 0 |
| M4 | 与既有 +N 的叠加次序（本仓：数值只有加减、加在最终值上） |

### 2.6 放置 / 状态位类

| # | 问题 |
|---|---|
| P1 | 归还时机（回合末 / 永久 / 被使用后） |
| P2 | 可见性（公开 / 只自己 / 随牌面）——要在数据里显式声明三项 |
| P3 | 这些牌算不算手牌 / 手牌上限 / 场上的牌（本仓：都不算） |

### 2.7 濒死类（`NEAR_DEATH_*` 时机）

四时机由官方定死；本仓今天只有两个时机有载体。这一组回答"轮到谁问、问几次、记几条"。

| # | 问题 | 本仓的默认处理 | 去哪看 |
|---|---|---|---|
| D1 | 四个濒死时机分别指什么？ | 「进入濒死时」= 求桃窗口**之前**、一次濒死只一次（`NEAR_DEATH_ENTER`）；「处于濒死状态时」= 窗口**内**、轮到某个角色响应时（`NEAR_DEATH_AT`）；「进入濒死后」与「结束后」今天零载体 ⇒ 按 ADR-010 **不立**枚举位 | `shapes.md` 的 `NEAR_DEATH_ENTER` / `NEAR_DEATH_AT` 行；`06` §5「程序化约定与偏离一手」的「濒死时机」行 |
| D2 | 「处于濒死状态时」在窗口的哪一刻问？ | 求桃窗口内、**轮到濒死者本人响应时、先于该轮【桃】/【酒】**；非转化技能提前，转化类（【急救】一类）仍走求桃窗口的提供者、**不提前** | `src/sgs/engine/steps.py:near_death_ask`；`tests/test_near_death.py::test_the_dying_hero_is_asked_before_peach_only_on_its_first_turn`、`::test_a_dying_skill_does_not_fire_before_other_seats_peach` |
| D3 | 整个濒死流程里能问几次？ | **一次**：帧私有"已派发"位跨"新濒死回退"开出的新窗保留 ⇒ 回退窗里同一应答者不再重问 | `tests/test_near_death_rollback.py::test_a_dying_skill_is_asked_once_across_rollback_windows` |
| D4 | 逐应答者派发会不会多落时机记录（E1）？ | 不会：派发走 `emit_record=False`，沿用开窗那**一条** `NEAR_DEATH_AT` 记录 ⇒ 记录条数 = 窗口数，47 条金录像零变更 | `src/sgs/engine/steps.py:near_death_at`；`tests/test_near_death.py::test_the_per_responder_dispatch_adds_no_timing_record` |
| D5 | 别人的濒死、或「进入濒死后」呢？ | 零载体：不新造枚举位、不猜顺序；首个载体出现时**另立票**（登记为"待首个载体"） | `shapes.md` 的 `NEAR_DEATH_AT` 行；`06` §5「程序化约定与偏离一手」的「濒死时机」行 |
| D6 | 限定技的"整局已用"位会不会在挂起续跑里漏落？ | 不会：已用位在**派发点**落（效果之前），效果里再挂起（摸牌短摸 / 回复子帧）续跑既不重问也不漏落 | `src/sgs/skills/catalog.py:_mark_used_once`；`tests/test_hero_huo.py::test_niepan_is_a_limited_skill_that_is_never_offered_twice` |
| D7 | 应答者没有【桃】/ 答了非法动作？ | 候选 = 【桃】/【酒】+ `Pass`：没有救命牌照样发问、只剩 `Pass`；非法应答拒收且**不动状态** | `tests/test_near_death.py::test_a_responder_without_peach_is_still_asked_and_may_only_pass`、`::test_an_illegal_peach_answer_is_rejected_without_touching_the_state` |

### 2.8 牌堆不足类（`peek_deck` / `draw_open` / `TwoRowArrange`）

「需要操作牌堆 X 张」与「摸牌」是两个问题：前者先补足，后者不够即平局。这一组回答"不够时
补什么、记几条、什么算例外"。

| # | 问题 | 本仓的默认处理 | 去哪看 |
|---|---|---|---|
| Z1 | 需要"操作牌堆 X 张"而牌堆不够？ | 弃牌堆非空 ⇒ 洗混后**置于牌堆底**补足，只落**一条**既有 `deck_shuffle` delta；不另造"补牌"原语 | `GLOSSARY.md`「牌堆不足」；`tests/test_hero_lei.py::test_zuilun_peeks_three_by_reshuffling_the_discard_pile` |
| Z2 | 牌堆 + 弃牌堆合计仍不足？ | **平局**：观看族走 `Engine.need_deck_cards`、亮出族走 `Engine.need_open_cards`（内部同一出口 `check_game_end(both_decks_empty)` + `finish`）；一张也不摆、不发询问。**五谷 / 荐言也不例外**（用户 2026-11-29 收口修订「所有情况下的短牌必须判平局」；旧读法「执行动作未完整执行、不判平局」已 superseded） | `src/sgs/engine/game.py:need_deck_cards` / `:need_open_cards`；`tests/test_hero_lei.py::test_zuilun_ends_in_a_draw_when_both_decks_are_short`、`::test_every_deck_short_site_ends_in_a_draw`；`tests/test_normal_tricks.py::test_wugu_ends_in_a_draw_when_both_decks_are_short` |
| Z3 | 它和"短摸"是一回事吗？ | 不是同一类**起因**：短摸 = 两堆都空了还要**摸**；牌堆不足 = "操作 N 张"不够（先补足）。两条判据别互相套用；但**结果同是 `both_decks_empty` 平局**（用户 2026-11-29：「所有情况下的短牌必须判平局」） | `GLOSSARY.md`「牌堆不足」；`tests/test_deck_shuffle.py::test_a_short_draw_means_both_zones_are_empty_and_ends_in_a_draw` |
| Z4 | 有例外吗？ | 有且只有【狂才】：要的是「牌堆顶第 N 张」的**真实深度**，张数不够的选项不进闭集，不补、也不判平局，注释指回 R3 | `src/sgs/skills/hero_qunying.py:_kuangcai_declarations`；`tests/test_hero_qunying.py::test_kuangcai_offers_only_the_declarations_the_deck_can_answer` |
| Z5 | 新站点怎么防漏？ | 站点表驱动：每个「观看 / 亮出牌堆顶」站点都必须走 `need_deck_cards` / `need_open_cards`（狂才登记为例外），技能层不许裸切 `state.deck[:N]`、也不许自己写 `check_game_end(both_decks_empty)`（【涉猎】的既有落点除外） | `tests/test_hero_lei.py::test_every_watch_the_top_site_refills_or_declares_a_draw`、`::test_every_deck_short_site_ends_in_a_draw` |
| Z6 | 看了几张、摆到一半挂起怎么办？ | 首跑定格进帧私有（与 `ARRANGE_CARDS_KEY` / `TWO_ROW_TOP_KEY` 同纪律）⇒ 重入读缓存、**不再 peek**（不重洗、不多落 `deck_shuffle`） | `src/sgs/skills/flow.py:TwoRowArrange`；`tests/test_hero_arrange.py::test_the_peek_deck_happens_once_across_the_arrange_suspension` |

### 2.9 分配类（预发动清单 + 复合 `ActivateSkill`）

"若干张牌各给若干角色"是**分配**，不是计数式分配。这一组回答"牌和座位怎么配、预发动期能不能
落副作用、跳过与越界怎么判"。

| # | 问题 | 本仓的默认处理 | 去哪看 |
|---|---|---|---|
| F1 | 牌和座位怎么对应？ | **按轮配对**：那一轮选中的每张牌都去那一轮选的人（一轮选 2 张 ⇒ 两张同去；分两轮各 1 张 ⇒ 第 i 张对座位后缀第 i 个）。同一人两张 = 两个相同 `seat`，或一轮 2 张给一人 | `src/sgs/skills/flow.py:_assign_activation`；`tests/test_action_contract.py::test_a_four_step_jie_yiji_distribution_manifest_round_trips` |
| F2 | "一次给一人"与"分两轮给一人"有区别吗？ | 结果等价（同一人拿到两张），但**报文可区分**：一次提交 = 一次选 2 张；两轮 = 两轮各选 1 张、`choices` 里两个 `seat:0`，界面真的走了第二轮 | `tests/test_hero_damage_after.py::test_jie_yiji_gives_two_cards_to_one_seat_in_one_submit`、`::test_jie_yiji_can_give_two_cards_to_the_same_seat_in_two_rounds` |
| F3 | 发动时 / 预发动期能落副作用吗？ | 分两档（bug-batch 票 10 / 票 12）：**摸牌**这类"清单牌池依赖它"的副作用走 `SkillFlow.prelude`，在**接受发动之后**、带清单的那一问**之前**发生（票 12 的两段式：第一问只问是否发动 ⇒ **拒绝 = 零摸牌**；接受之后才摸两张，第二问的清单才铺得出它们），接受之后取消 / 选「留给自己」只保证**零 PUT**、不回退它（摸到的牌留着）；**搬牌**仍全在 `effect`，选牌 / 选人只是清单答案。没有 `prelude` 的流程仍是"取消 = 零副作用" | `src/sgs/skills/damage_after.py:_jie_yiji_prelude` / `_jie_yiji_effect`；`src/sgs/skills/catalog.py:_run_preludes` / `_candidate_has_prelude`；`tests/test_hero_damage_after.py::test_jie_yiji_declining_the_activation_draws_nothing`、`::test_jie_yiji_draws_only_after_the_activation_is_accepted`、`::test_jie_yiji_cancelling_after_the_draw_keeps_the_drawn_cards`、`::test_jie_yiji_keeps_the_two_drawn_cards_when_the_owner_picks_self` |
| F4 | 效果里搬牌挂起，续跑会重搬吗？ | 不会：帧内游标**先落进度、再搬牌**（与标准【遗计】同一条重入纪律）⇒ 重入从下一张继续，已搬过的不重搬 | `src/sgs/skills/damage_after.py:_jie_yiji_effect`；`tests/test_hero_damage_after.py::test_yiji_does_not_move_the_same_cards_again_when_the_receiver_relocates_one` |
| F5 | `when` 跳过的步骤会出现在哪？ | 三处同源（清单候选 / 校验器 / 预览都只读 `flow_steps`）：跳过的步骤**不出现**——不是画成空步，也不是提升为取消；剩下的步骤照常走 | `src/sgs/skills/flow.py:flow_steps`；`tests/test_web.py::test_the_jie_yiji_manifest_hides_the_second_round_after_two_cards` |
| F6 | 载荷能多带牌 / 夹带展示字段吗？ | 不能：`parse_action` 只判形状（`extra="forbid"`），引擎 `validate_activation` 判规则（越界张数 / 未参加步骤的载荷一律拒收） | `tests/test_action_contract.py::test_an_out_of_bounds_jie_yiji_picks_payload_is_rejected` |

## 3. 写进票面的形式

每条命中的边界写成一行：

```
- [G1] 手里没有装备牌 ⇒ 「置入装备」这一项不出现（`_jie_jieyin_options`）→ test_...occuped_slot
```

没命中的组写一句「第 2.3 组不适用（本技能没有选项步）」，**不许整组留空**——留空与"忘了想"
在评审时看不出来。

### 3.1 兜底行（**每个询问步骤**都要有一行）

「没有合法应答时怎么办」不许留空，也不许写"应该不会发生"。选一条默认，写清动作与断言：

| 情形 | 兜底动作 | 判据在哪 |
|---|---|---|
| 候选为空（付不起 / 池空 / 选项不可执行） | 候选阶段就不产出入口；已动工的在成本步取消（**零副作用**）；选项步只剩置灰项时同样按「没有候选」取消（`_flow_step_option` 先减 `disabled` 再判空） | G1 / S4 / O1 |
| 玩家可以不选 | 给 `Pass`（"任意"不含 0 张；选牌一律从 1 起） | 总纪律 2 |
| 必答但只剩一条合法路 | **直提态**：单候选直接提交，不铺面 | `pending.js:directAction` |
| 隐藏面渲不出清单（读别人手牌） | **不翻** `preactivated`，走直提态 + 逐步问 | `shapes.md` §4 的预发动准入表 |
| 面不支持 / 规格缺失 | **fail-closed**：一句明话、不铺控件、不猜顺序 | `pending.js:renderUnsupported` |
| 效果里搬牌会触发别人的钩子 | 帧内游标：重入既不重做也不漏做 | G7 |

**死路不算兜底**：文案指向的控件必须真的可点。反面样板是票 23 报障——提示条写着「点技能
【…】进入预发动」，按钮却是灰的（两个写方各说一半）。所以兜底的判据不是"我写了兜底"，而是
**这一问在任何状态下都有下一步**：要么有可点控件，要么整条不出现。

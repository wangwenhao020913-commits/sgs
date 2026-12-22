# 封闭集登记表（Shapes Registry）

`shapes.md` 的 **§3 原样搬到这里**：代码构造的**封闭集**——时机 / 接缝 / 修饰点 / 询问 /
区域 / 帧型 / 步骤 / 要牌窗口 / 激活 / 显示组件 / 可见性 / 等级 / 牌堆顶。**编号不变**
（§3.1 … §3.15），所以仓内旧引用（`shapes.md` §3.11 一类）按编号一跳就能落到这里。

**什么时候读它**：

- **加新时机 / 接缝 / 修饰点 / 询问种类 / 步骤类型 / 帧型 / 区域 / 显示组件种类**（`shapes.md`
  §5 判"已解封"之后，落地那张**框架票**）——要在这里加一行归属，`tests/test_skill_authoring_docs.py`
  的反向覆盖会核；
- 查"这条原语今天有没有、谁在用"（例：`TARGET_RANGE_EXEMPT` 的消费者名单）；
- 需要"要牌窗口 / 登记表"的六格裁定（§3.8）。

**普通武将技能票不用读它**：形状选择看 `shapes.md` §2（形状表 + 样板），UI 触点看 §4。
这里的表是**框架的账本**，不是每条技能的检查表——加技能时真正要改的封闭集只有一个：
`SkillDef` 上声明的钩子 / 修饰器 / 步骤（它们的归属表在下面各节，按需查）。

---

新增成员时**必须**在这里加一行归属；漏登记 = `tests/test_skill_authoring_docs.py` 红。

**per-instance 位段（`skill_state`）不在这几张表里**——它是"同一个 `int` 的位分配"，不是时机 / 接缝 /

步骤类型。两张口径互补：

- **人读的总表** = `src/sgs/skills/hero_bingshi_shi.py` 的模块 docstring（位段归属 + 教训）；
- **机械真源** = `tests/test_hero_skill_state_bits.py` 的 `_BITS`（AST 扫源码 ↔ 登记表双向核对 +
  两两不重叠 + 只许阶段掩码自己的分量落进 `_PHASE_STATE_MASK`）。**新增一条"要记住一件事"的
  技能位就必须登记一行**，否则审计红；下一段的起点以那张表的 `_BITS` 尾注为准（不在这里抄数字）。

为什么这条要单列：位段挑错不会报错，只会让"该记住的事"在某个时刻被静默抹掉（用户 2026-12-07
实机报障：锋藏占 bit 0 ⇒ 任意一名角色进出牌阶段就清空，"① 翻面后永不降级、② 误判没用手牌"，
而 2 人局单测全绿）。该审计上线当天还抓到两处**存量**撞号（【回天】bit 24 vs【定乱】座位段、
【驭雳】② bit 56 vs【奋音】花色段），两处都已改位。

### 3.1 钩子时机（只列被武将技能用到的；完整枚举跑 `dump_catalog.py --timings`）

| 时机 | 常见用途 |
|---|---|
| `GAME_START` | **游戏开始时**（L0.3：起始手牌发完后、第一回合前，规则 §3.9 L229–L233）：帧外派发点 = `_dispatch_phase_body` 的又一个调用者（`_start`；无钩子时只落原有那一条记录，记录流逐字节不变）。L0 帧 `source=None` / 记录 `actor=None`——不把"游戏开始时"伪装成第一个座位的回合事件，钩子的"关于我"自校读 `MATCH_OWNER_KEY`（`hook_owner`）。`_start` 可停可续：钩子提问挂起时 `_started` 留假，复入原地续跑（票 03）。**首个载体 = 【天成】**（`hero.wuming.tiancheng`，wuming 票 01）：它还会在派发里**压子帧**（`MAXLIFE` / `RECOVER`），故 `_step` 让**结算栈先出空、再重入 `_start`**——`return "stay"` 的语义因此与回合环步骤一致（帧跑完才续跑） |
| `TURN_START` | **回合开始时**（夏侯渊【神速】；势钟会【肆恣】的「每回合清用杀集 + 你的回合开始先到者结束」= 簿记段）：与 `PHASE_PREPARE` **不是一个时点**（它在准备阶段之前）。帧外派发点 = `_dispatch_phase_body` 的第五个消费者（`_turn_start`），每回合清理带一次性闸（钩子挂起重入不重复清理） |
| `PHASE_PREPARE` | 准备阶段（洛神、勤学、替身、观星） |
| `PHASE_JUDGE` | **判定阶段开始时**（doudizhu 票 07：斗地主地主【飞扬】`mode.doudizhu.feiyang` = 首个载体）：`src/sgs/engine/game.py:_phase_judge` 的入口改走 `_dispatch_phase_body(Timing.PHASE_JUDGE, "phase_judge")`（惰性：没有注册在该时机上的实例时只落原来那一条时机记录，**记录流逐字节不变**；有钩子时在**任何判定结算之前**给它一次机会）。帧 `source` = 当前回合角色（`actor=_TURN_SEAT`），`judge_entered` 在派发完成之后才置真 ⇒ 钩子可提问、可 `"stay"` 原地续跑；判定阶段自循环的重入（判完一张回来收尾）不重发本时机。被【神速】跳过的判定阶段**整段不存在**（连时机记录都不发、判定区的牌保留）⇒ 挂在这里的钩子不触发 |
| `PHASE_DRAW` | 摸牌阶段（英姿、突袭、裸衣、恂恂） |
| `PHASE_DISCARD_START` | 弃牌阶段开始（克己） |
| `PHASE_DISCARD_END` | **弃牌阶段结束时**（神周瑜移动版【琴音】= 首个载体，huo-shenzhouyu-mobile 票 03）：与 `PHASE_FINISH` 同一条惰性派发（`_dispatch_phase_body`）；帧私有 `discard_phase_hand_discards` = 本阶段弃牌步实际弃置的手牌数，钩子条件读它。**本时机派发前先关「本阶段」弃置计数窗口**（整肃鸣止先例）：奖励摸牌触发的额外弃置仍是 `MoveReason.DISCARD`，但不算弃牌阶段内（bug-batch-2026q6 票 08） |
| `PHASE_DRAW_END` | **摸牌阶段结束时**（神诸葛亮【七星】② = 首个载体，huo-shenzhugeliang 票 03）：`_phase_draw_end` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，记录流不变）。被【兵粮寸断】跳过的摸牌阶段**不经过本步** ⇒ 这个时点整段不存在、挂在上面的技能不触发 |
| `PHASE_FINISH` | 结束阶段（闭月、观星二段、诛害、勤学二段） |
| `PHASE_FINISH_END` | **结束阶段结束时**（马良【自书】① = 首个载体，bug-batch-2026q6 票 02）：派发点 = `Engine._phase_finish_end`，排在 `PHASE_FINISH` 之后、`TURN_END` 之前；**惰性**（没有注册在该时机上的实例时连时机记录都不落，47 条标准金录像逐字节不变）。牌面「其他角色的结束阶段结束时」与「回合结束时」是两个时点。**写入窗口**（「回合外获得牌」在这个时点之前才打标）读 `src/sgs/state/models.py:finish_phase_end_window_open`；`TURN_END` 的归还（典型 =【破军】）在窗口之后、阵亡 / 翻面跳过结束阶段时窗口永不到来（`_turn_after_end` 先置真） |
| `PHASE_PLAY_START` | **出牌阶段开始时**（yijiang-2014-round2 票 20：【激将】的机械锁 = 首个载体）：`_phase_play_start` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，**记录流逐字节不变**——它此前只记时机、从不派发）。帧 `source` = 当前回合角色（`actor=_TURN_SEAT`），故"这是**我的**出牌阶段"读 `source == MATCH_OWNER_KEY`。**复位段（阶段位 / `slash_in_play_phase` / 上一张牌 / 诈降 / 天义）每次进本步都无条件跑**，本步**没有**"只跑一次"的闸（与 `TURN_START` 的 `turn_start_reset` 不同）⇒ 挂在这里的钩子不许依赖「本阶段」事实：会提问（挂起）的钩子一挂起，续跑就是**重入本步**、复位段再跑一遍，把这次钩子刚落下的这些事实抹掉。要让本时机能安全承载提问型钩子，先给复位段加一把「复位只跑一次」的闸（那是引擎语义改动，另开票，别在技能票里顺手加）。被【乐不思蜀】跳过时**本步照进**（复位照样跑），只是不派发 ⇒ 这个时点整段不存在、挂在上面的技能不触发 |
| `PHASE_PLAY_END` | **出牌阶段结束时**（韬·曹操【倡义】= 首个载体，tao-caocao 票 02）：`_phase_play_end` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，记录流不变）。**"本阶段"作用域的清理排在本步之后**；被【乐不思蜀】跳过的出牌阶段**不经过本步** ⇒ 这个时点整段不存在、挂在上面的技能不触发（与【兵粮寸断】跳摸牌阶段的 `PHASE_DRAW_END` 同一口径） |
| `TURN_END` | 回合结束（博图；势钟会【肆恣】= 每个座位的回合末都结算的**强制**段——先摸后失、按座位环失体力，帧私有游标保证重入不重复） |
| `TURN_AFTER_END` | **回合结束后**（马良【自书】的标记清扫 = 首个钩子载体，bug-batch-2026q6 票 13）：`src/sgs/engine/game.py:_turn_after_end` 走 `_dispatch_phase_body`，帧外、可提问、可 `"stay"`；有载体才建帧，无载体只落原记录（惰性）。**被翻面跳过的回合不发时机记录（`emit_record=False`），但仍派发钩子**——挂在它上面的簿记段不因跳过丢失（自书标记在当前回合末清扫）。与 `TURN_END` 分工：`TURN_END` 在回合末清理之前，本时机在清【酒】/【裸衣】/失效与归还放置区等收尾之后 |
| `DAMAGE_TAKE` | 受到伤害时（**风包【狂骨】的距离定格**：造伤后的效果要按「扣减体力前」的场况判，而濒死 / 死亡结算夹在两者之间——死者的装备技 / 义从类距离修饰器已不再解析，现算会低估 1。它是扣减体力前**最后一个派发点**） |
| `DAMAGE_BEFORE_START` / `DAMAGE_START` | **伤害结算开始前 / 开始时**（L7 的 0) / 1) 两步；yijiang-2011-xusheng-chunhua 票 90 解封，首个载体 = 张春华【绝情】。派发点 = `src/sgs/engine/steps.py:damage_before_start` / `damage_start`（`DAMAGE_STEPS` 的前两步），**惰性**：没有注册实例时连一条记录都不落。**这是唯一能"整段改写伤害事件"的挂点**——钩子写 `damage_rewritten` + `damage_replacement_amount`（两个帧私有槽，见 `src/sgs/state/models.py:DAMAGE_REWRITTEN_KEY`），引擎会跳过本帧其余步骤、另压一条 `LIFE_DECREASE` 帧（无来源、不碰护甲、不 `note_damage_*`、不传导）。它**不是** `Tag.PREVENTED`：防止是"数值减为 0、事件仍在"（规则 §4.14 L396–L401）。金额取 `src/sgs/effects/modifiers.py:damage_base_amount`（`伤害值基数`，不含"造成伤害时 / 受到伤害时 +N"） |
| `DAMAGE_DEAL` | **造成伤害时**（L7.3 = 规则 §4.14 的时机 2)）：派发点 `src/sgs/engine/steps.py:damage_deal`（`actor` = 伤害来源；本帧逐点的四个帧私有键在这里重置）。官方规则集第四章把「造成伤害时❶/❷」定为**每次伤害事件能发动一次**。首个**武将**载体 = 马谡【制蛮】（yijiang-2011-chengong-masu 票 02：防止此伤害 + 获得其场上的一张牌）；装备侧既有【寒冰剑】/【麒麟弓】 |
| `DAMAGE_AFTER_TAKE` | 受到伤害后（奸雄、反馈、遗计、刚烈、忘隙、耀武）——**注意 `per_point`**。**纯表现段的首个加伤载体 = 势钟会【肆恣】**（bingshi-shi-zhonghui 票 09 窗口 1）：`forced=True` + `announce_only=True`，条件 = 窗口生效 ∧ 这次伤害的渠道牌是【杀】族（与 `DAMAGE_BASE_AMOUNT` 修饰器同一条判据），handler 只调 `host.announce_skill` ⇒ 公告的是「+1 已经烘进这次伤害的数值」，不改任何结算、不多落时机记录。**被防止的伤害不派发本时机**（`src/sgs/engine/steps.py:damage_is_prevented`；bug-batch-2026q6 票 14） |
| `DAMAGE_AFTER_DEAL` | 造成伤害后（忘隙、潜心、狂骨）——**注意 `per_point`**。**被防止的伤害同样不派发**（同上） |
| `LIFE_DECREASE_AFTER` | 失去体力后（诈降；势钟会【挟志】读帧私有 `LIFE_DECREASE_HP_LOSS_KEY`，护甲全吸收 = 0 不触发、`per_point=False` 逐事件一次，票 10） |
| `MOVE_AFTER` | 失去牌后（连营、枭姬、清俭）。**两种「失去」读法**：`失去牌` = `src/sgs/skills/move_after.py:loses_card`（牌真正离开自己的手牌 / 装备区；上装备、使用装备牌不算），`失去手牌` = `src/sgs/skills/move_after.py:hand_loss`（牌离开过手牌区，去向不限，使用装备牌算）——两格不许互相顶替，定义见 `GLOSSARY.md`「失去手牌」。要判「这张牌为什么进弃牌堆」读 `GameState.last_discard_cause(card_id)`（`move_card` 记的 `EffectContext.discard_cause`；直接调用缺省 `other`），别拿 `MoveReason` 当答案（bug-batch-2026q6 票 11 / 01）。多角色 / 按角色 id 的事实读 `src/sgs/skills/move_after.py:character_deltas`（`judged_lost` 与 `loses_card` 同源，`used_card_id` 负责「使用装备牌不算失去」） |
| `USE_CHOOSE_TARGET` | **使用牌时选择目标**（L4.1；规则 §17.4 的目标选择步）：这一问在`start_use` 之前、牌**仍在手里**，故它是"这一次使用 / 打出的是不是**手牌**"最可靠的读点。首个**武将簿记**载体 = 自制包·锋·司马懿【锋藏】②（`forced=True` + `bookkeeping=True`：只记"本轮用过手牌"，静默、不进玩家可见面；与 `PLAY_ON_PLAY` 同一份记账，两处都判**来源实体牌当时是否真在手里**，故转化牌按来源牌算、牌堆顶那几张不算） |
| `USE_ON_USE` | 使用牌时（集智） |
| `USE_DESIGNATE_TARGET` | **指定目标时**（规则 §17.4 的 ①，在「成为目标时」之前）。该时机**一次使用只派发一次**（`targets` 是整表，不像「成为目标时」那样逐目标循环）⇒ 需要逐目标效果的技能在 handler 里按目标数 / 游标自己推进。首个载体 = 谋攻篇-同包·谋刘赪【掠影】② / 【莺舞】②（`mou-gong-tong` 票 01） |
| `USE_AFTER_DESIGNATE_TARGET` | 使用并指定目标后（铁骑、奋威、无双类）：**一次使用只派发一次**（`steps.use_after_designate_target` 不循环目标、`actor` = 使用者）——对照下面的 `USE_AFTER_BECOME_TARGET`（逐目标）。判据 = 牌面有没有「一名角色」：有 ⇒ 逐目标（富完【谋溃】），没有 ⇒ 整次一次（**范例 = 孙策【激昂】**，shanbao-sunce 票 01 / 账本 §5 同名行） |
| `USE_BECOME_TARGET` | 成为目标时（流离） |
| `USE_AFTER_BECOME_TARGET` | **成为目标后**（B6；目标已定、不会再被转移）：诸葛瞻【父荫】是首个载体（「此牌对你无效」= 目标级无效，逐目标派发、`MATCH_ACTOR_KEY` = 这一次的目标） |
| `ROUND_START` | **每轮开始时**（自制包·锋·于禁【定乱】= 首个载体，feng-yujin 票 02）：轮边界（本轮第一个自然回合的「回合开始前」之前），帧外派发点 `Engine._dispatch_round_start`，座位环从**本轮起始座位**起；**惰性**——没有载体时一条记录都不落（标准 47 条金录像逐字节不变）。额外回合不推进轮次 ⇒ 不触发。 |
| `ROUND_END` | **每轮结束时**（feng-simayi 票 03 新增的 L2.26；首个载体 = 自制包·锋·司马懿【锋藏】②）：紧随 `TURN_AFTER_END`（本轮最后一个自然回合的回合结束后）、**轮次 +1 之前**；额外回合仍属本轮，故它们全部走完才轮到本节点。帧外派发点 = `_dispatch_phase_body` 的又一个调用者（`_dispatch_round_end`），**惰性**——没有载体时一条记录都不落（标准 47 条金录像逐字节不变）。它不是 `TURN_END`：`TURN_END` 每个回合一次、本时机**每轮一次**（引擎用"这一圈是不是真的走完"（`_round_would_advance`）判，否则 8 人局一轮会问 8 次） |
| `PLAY_ON_PLAY` | 打出牌时（界护驾/界激将 ②） |
| `RESOLVE_EFFECT` | 生效时（界谦逊） |
| `RESOLVE_START` | **使用结算开始时**（RESOLVE 帧的第一孔；陈宫【智迟】的"取消这张牌"是首个**纯表现**载体，bug-batch-2026q5 票 10）：`emit` 在真检查 `target_is_effective` **之前**，故挂在上面的钩子与那次判定是**同一谓词的两次求值**（`forced=True` 的纯表现段：`handler` 空、`announce_only` 出墨字 + 语音；条件里复用同一谓词，不另起一份判据）。**它不取代** `RESOLVE_EFFECT`（生效时）与逐目标的 `RESOLVE_END`：前者是"生效"的时机、本行是"结算开始"的时机。装备牌没有 RESOLVE 帧（`final_zone = EQUIP`），故挂在它上面的效果对装备牌天然不派发 |
| `RESOLVE_AFTER_END` | **使用结算结束后**（界黄忠移动版【烈弓】② 的「本次使用 + 该目标 +1」记账清扫 = 首个载体，jie-feng-batch 票 01）：USE 帧的**最后一步** `use_after_end` 派发一次（多目标也只有一个 USE 帧，故它是"本次使用结束"的准确落点）；与逐目标的 `RESOLVE_END` / `RESOLVE_AFTER_END`（RESOLVE 帧里逐目标）不是同一个时点 |
| `JUDGE_CARD_EFFECT` | **判定牌生效时**（皇甫嵩【讨乱】= 首个载体，huangfusong 票 02）：夹在改判窗口（`JUDGE_CARD_BEFORE_EFFECT`）与「生效后」之间，是「终止此次判定」的唯一落点（钩子调 `Engine.terminate_judgment`：跳过生效后与后果 op、判定结果不生效、延时锦囊回判定区）。**惰性**派发——没有载体时连记录都不落（47 条金录像逐字节不变） |
| `JUDGE_CARD_AFTER_EFFECT` | 判定牌生效后（天妒） |
| `RANK_COMPARE_ON` | **进行拼点时**（huo-taishici-xunyu 票 03 解封）：`RANK_COMPARE` 帧的第一步派发；拼点先由技能发起（`Engine.rank_compare`），故「谁会拼点」不落枚举表 |
| `RANK_COMPARE_PLACED` | **拼点牌扣置入处理区后、亮出前**（韬·曹操【倡义】的「点数 +X」= 首个载体，tao-caocao 票 03；规则 12.3 L1337–L1340 的"拼点期间可以发动技能"窗口）：`RANK_COMPARE` 帧在 `place` 与 `reveal` 之间派发。此时机上的技能可经 `Engine.boost_pindian` 加**生效点数**（`rank_compare_reveal` 按牌面 + 增量算、再按规则 12.2 钳到 1..13），`pindian` delta 的 `ranks` 是该事实的公开面 |
| `RANK_COMPARE_RESULT_AFTER` | **拼点结果后**（赢 / 没赢；票 03）：结果写回发起帧之后、拼点牌置入弃牌堆之前派发；平点 = 双方都没赢（**平点事实经 `pindian_tied` 回写发起帧**，tao-caocao 票 03——`pindian_won` 只有两态） |
| `RECOVER_VALUE` | 回复数值确定时（界救援） |
| `RECOVER_AFTER` | **回复体力后**（SP孙尚香【良助】= 首个载体，sp1-sunshangxiang-maliang 票 02）：`RECOVER` 帧的**第二步**派发（`src/sgs/engine/steps.py:recover_after`，`actor` = **回复者**）；**不逐点**（一次回复事件只派发一次，单体回复 2 点也只是一次）；「这次真的回复了多少点」读帧私有 `RECOVERED_AMOUNT_KEY`（被体力上限夹过；满体力时是 0）。帧外事件：任何人的出牌阶段都可能触发，条件自己判归属；势钟会【挟志】同样读 `RECOVERED_AMOUNT_KEY`（票 10） |
| `DEATH_ON` | **死亡时**技能（神关羽移动版【武魂】②：死者本人的判定 / 直接致死）——`10` 起死者在这个窗口内仍可解析，`pass_away` 收口后静默 |
| `DEATH_BEFORE_START` | **死亡结算开始前**（DEATH 帧里 `death_before_start` 的第一步、先于 `DEATH_ON` 与亮身份）：`src/sgs/engine/steps.py:death_before_start` 先 `_emit_death(frame, DEATH_BEFORE_START)`，之后才定格 `killer` / 判是否结束回合 / 主公死亡分支（`frame.data` 帧私有、不进记录流）。帧外事件（任何人的回合都可能发生），条件自己判归属。**今天没有钩子载体**（mo-realm 票 02 起，魔·关羽【鸷烈境】的「任一角色确认死亡 ⇒ 退境 + 清别人身上的同源“凶”」由**引擎魔境生命周期**接管：`Engine.exit_realms_on_death` 在 `_emit_death(frame, DEATH_BEFORE_START)` 的同一时点直接调，**不是**同时机候选——用户 2026-12-15 裁定 Q16），故本时机此刻是惰性的 |
| `DEATH_AFTER` | **死亡后 / 死亡结算收尾**（谋刘备【章武】= 首个载体，mou-gong-zhi-mouliubei 票 03）：`DEATH` 帧的**最后一步**（`src/sgs/engine/steps.py:death_after`），在系统处理牌 / 死亡奖惩之后、**关死者技能窗口之前**；帧外事件（任何人的回合都可能发生），条件自己判归属。帧私有 `killer`（`frame.data["killer"]`）在这个时机仍有效——**全模式**记录（票 03 的 F2，`death_before_start` 在 `Mode` 分支之前定格；失去体力 / 技能直接致死 / 自杀 / 无来源伤害**没有** killer）。没有钩子时**照落一条时机记录**（不是惰性派发，47 条金录像本来就有这一条） |
| `NEAR_DEATH_ENTER` | **进入濒死时**（官方四时机的第一档）：NEAR_DEATH 帧的**第一步**，在求桃窗口（`NEAR_DEATH_AT`）**之前**派发；帧外事件（任何人的回合都可能发生）。首个载体 = 神姜维【神霈】（shiji-yan-shenjiangwei 票 01：**簿记段**记"进入濒死次数" + 可放弃段，"我进入濒死"读帧的 `target`）；**首个觉醒载体 = 势钟会【迂难】**（bingshi-shi-zhonghui 票 11）。**时机读法**：NEAR_DEATH 帧没有 `source` 键，只有 `damage_source`（这次伤害的来源座位）——觉醒技一律走标准两段判定 `awakening_skill_verdict`，它在 `source` 缺省时回退读 `damage_source`（票 07）；条件函数**不要**再自己读一遍 `damage_source`（那会把时机判据抄成第二份、绕过"时机先于辉逝旁路"的纪律）。失去体力 / 上限减少的濒死 `damage_source` 为 `None` ⇒ 时机判假（Q12B 的「只认伤害」由此自然成立）。官方四时机里的「进入濒死**后**」同样零载体，按 ADR-010 **不立枚举位**——首个载体出现时另立票 |
| `NEAR_DEATH_AT` | **处于濒死状态时**（庞统移动版【涅槃】= 首个载体，bug-batch-2026q4 票 04）：**求桃窗口内、轮到濒死者本人响应时、先于【桃】/【酒】**（官方 `第四章-游戏流程.md:765/767` 的涅槃算例：先问技能、后问桃/酒）；整个濒死流程**只有第一次轮到其响应时**才能发动——帧私有"已派发"位跨"新濒死回退"开出的新窗保留。派发点是 `src/sgs/engine/steps.py:near_death_ask` 在每个应答者的 `PEACH` 询问之前、只对 `asker == 濒死者` 的那一轮以 `emit_record=False` 派发；开窗步骤 `src/sgs/engine/steps.py:near_death_at` 只落**一条** `NEAR_DEATH_AT` 记录（`dispatch=False`）⇒ 记录条数 = 窗口数（E1：47 条金录像零变更）。**其他角色**的"处于濒死状态时"（【仁心】一类）与"进入濒死后"同样待首个载体 |
| `NEAR_DEATH_AFTER` | **濒死结算结束后**（官方四时机的第四档；zhujun 票 04 起有首个载体 = 朱儁【拒降】）。派发点 = `src/sgs/engine/steps.py:near_death_after`（NEAR_DEATH 帧的**最后一步**）：先置帧私有 `settled`（这一幕已经收口，之后同一座位再受伤**可以**开新的濒死，见下条），再派发本时机；按 `hp` 判死亡**之前**先过「目标仍活着」的闸（同一死者只进一次 `DEATH` 帧）。牌面的「当其他角色**脱离**濒死状态时」= **本时机 + 该角色 `hp > 0`**（官方 2018 的濒死事件**没有**「脱离时」这个时机，用户 2026-12-02 选读法 A、**不新增枚举位**；只看 `alive` 是错的——没救回的角色在这一步仍是存活）。**护栏（用户签，明确偏离官方移动版）**：`Engine.near_death_active_for(seat)` 让"进行中、还没收口"的那一幕不再被新伤害重开（官方会重复派发「进入濒死状态」的一系列时点）；故本时机是**同座位嵌套的唯一分界** |
| `MAXLIFE_INCREASE_BEFORE` / `MAXLIFE_INCREASE_AFTER` | **加体力上限**的前 / 后（L11；规则 §4.15 L429–L439：加 / 减是两个**独立流程**，各只有「前 / 后」，没有「增减体力上限时」）。今天是**框架解封**（wuming 票 04）：唯一写入口 `Engine.raise_hp_max(seat, amount=1)` 推 `FrameKind.MAXLIFE` 帧，**首个载体 = 票 01 的【天成】**（`src/sgs/skills/start.py`）。加上限**不同步体力**——"增加上限并回复一点"的回复是技能的第二段，走 `RECOVER` 帧 |
| `MAXLIFE_DECREASE_BEFORE` / `MAXLIFE_DECREASE_AFTER` | **减体力上限**的前 / 后（L11；规则 §4.15 L429–L439：加 / 减是两个**独立流程**，各只有「前 / 后」）。bingshi-shi-zhonghui 票 06 解封：唯一入口 `Engine.reduce_hp_max(frame, seat, amount)` 推 `FrameKind.MAXLIFE` 帧（`direction = MAXLIFE_DECREASE`）并返回 `Control`（`"stay"`），**不再**同步返回 delta；`maxlife_apply` 的减侧走内部实现 `_apply_hp_max_decrease`（写上限 + 夹体力；0 档体力置 0 + 直接死亡、不进濒死）。「后」**在 DEATH 帧之前**派发（死亡结束对局时 `finish()` 会清栈）；实际掉了几点读帧私有 `MAXLIFE_HP_LOSS_KEY`（0 档不写 ⇒ 读不到即不触发）。**E1**：既有减上限技能的 `hp_max_change.frame_id` 改为 `MAXLIFE` 帧、记录流多两条时机 ⇒ 47 条金录像按预期变红，重录待用户签。首个「后」载体 = 势钟会【挟志】（票 10，已落；读 `MAXLIFE_HP_LOSS_KEY`，0 / 缺键不触发）。**调用点纪律**：`reduce_hp_max` 之后必须读返回值、`"stay"` 就 `return "stay"`，并用帧私有游标保证续跑不重复减上限（9 个既有调用点都已改） |
| `STATE_FLIPPED` / `STATE_CHAINED` | **翻面后 / 横置后**（chenqun-guyong 票 03 / W2 解封；首个载体 = 陈群【法恩】，承接票 08）。派发点是两个状态位**写入口**（`Engine.set_flipped` / `Engine.set_chained`），**惰性且延后**：写入口只把事件排进 `Engine._state_pending`，由**下一条** `_step` 的开头用一条**不压栈**的临时帧派发（与帧外阶段体同形）⇒ 9 个既有调用点一字不改、钩子照样能提问 / 续跑。口径（用户 2026-11-09 签 Q-W2 = **读法一**）：**值真的变了**才是一次事件——幂等写（同值、不落 delta）不算；「回合开始前翻回正面」的规则固定流程**算**；一趟【铁索连环】横置 2 名角色 = **2 个事件**（一个座位一次）。载荷 = 写入口那条 `flipped_change` / `chained_change` delta（`seat` + **新值**），钩子读 `sgs.skills.state_change(frame)` 而不是现算当前状态。没有注册实例时**一条记录都不落**（标准 47 条金录像逐字节不变） |

**与上表两条「使用 / 打出」时机同姿态的入口（不是时机，框架票 03）**：`USE_ON_USE`（`:127`）与
`PLAY_ON_PLAY`（`:132`）是**钩子面**——只在自己的牌上派发、还要过条件；而「**本局游戏**使用或
打出了几张牌」（骆统【勤政】的 X）是**座位级整局事实** `Player.used_or_played_ever`，写点在
**全牌入口** `Engine.start_use`（使用：真牌 / 转化产物 / 纯虚拟产物）与 `Engine.play_card`
（打出）各 `+1`（两入口互斥 ⇒ 一次动作恰好 1 张、多源转化仍算 1）。它**不发 delta、不进
`PlayerView` / `PlayerPublic`**（与 `damage_taken_ever` 同姿态，47 条金录像逐字节不变），
故技能层**读它**、别另起一个"每次都必被通知"的钩子诉求。这两处写点落在**共享入口**上
（所有牌、所有技能都走），正是本票按 E2 独立成票的理由。

**同姿态的第二条座位级整局事实（caochun-jie-wolong 票 00）**：「**本局游戏**你**装备区里
失去过的牌数**」（曹纯【缮甲】的 X）= `Player.lost_equipment_ever`，写点 = **唯一搬牌原语**
`sgs.effects.primitives.move_card`（`from_zone.zone is Zone.EQUIP` ⇒ `+= len(cards)`，去向 /
原因都不看）。它同样**不发 delta、不进 `PlayerView` / `PlayerPublic` / 记录流**。三条纪律：
① 写点在**原语**而不是 `move_in_frame`——阵亡清区 / 行殇两条直调 `move_card` 的路径也计入
（那两条的**技能派发**缺口是票 33 / 行殇 Q2 的既有裁定，计数事实不复制它）；② **改动装备区
一律走 `move_card`**——自己改区域列表 / 自造 swap 会同时绕过 `MOVE_AFTER`（【枭姬】一类）与
这个计数器；③ 它不是"失去牌后"钩子的替代品：需要**当次移动的细节**（去向 / 操使者 /
「关于我」）仍读 `MOVE_AFTER` 的 `MoveEvent`，这个字段只回答"本局累计几张"。
同节还登记了"按牌名从牌堆取一张"的引擎入口 `Engine.take_named_card_from_deck`（见 §5 的
已解封行）。**它的落点兄弟** = `Engine.place_named_card_from_deck(frame, *, names, suits=(),
owner, skill_id)`（mou-gongsunzan 票 01 的框架票 F1；首个载体 = 谋公孙瓒【义从】①）：
候选 / 牌堆序 / `deck_search` 子流 / 无候选不耗随机位**四条与它同源**（连子流都是同一条），
差别只有一个——落点是 `place_on_hero_card`（武将牌上）而不是手牌。技能层**不许**为了换落点
自己写检索循环；要新落点就在这个入口上加（E2 的框架票）。

### 3.2 接缝 `SeamKind`

| 接缝 | 归属 |
|---|---|
| `SLASH_CANCELED` | 【青龙偃月刀】续杀、【贯石斧】弃两张保伤害 |
| `DAMAGE_PREVENTED` | 「免疫伤害时」（immune-fx 票 01）：伤害**数值定稿之后、扣减体力之前**开一次，判据 = 帧标签 `PREVENTED` **或**定稿后 `amount <= 0`（被 -1 磨到 0 也算）。**今天无载体**——观测这一下的是 `Engine.damage_prevented_events` 那条并列缓冲，接缝本身不发记录 |
| `EQUIPMENT_DISCARD` | 界【奇才】② 取消其他角色弃置自己防具/宝物（事件帧无效） |
| `CHARGE_SPENT` | **消耗蓄力点**（bingshi-qi-dengai 票 02；首个载体 = 势邓艾【凿险】）：`Engine.spend_charge` 扣点后压一个 `FrameKind.CHARGE_SPENT` 子帧派发；载荷 = 帧私有 `ChargeSpent`（seat / amount / before / after）；`Seam.condition` 过滤「消耗者 = 持有者」；无监听者不压帧 |

### 3.3 修饰点 `ModifierPoint`

| 修饰点 | 归属 |
|---|---|
| `CANDIDATES` | 补候选（转化技 / 护驾 / 激将 / 蛊惑）。语境由 `CandidateScope` 区分：`PLAY`（出牌阶段）、`DODGE`（【闪】）、`RESPOND`（打出 / 使用的响应窗口）、`PEACH`（濒死求【桃】）、`NULLIFY`（无懈的收集式窗口）、`CARD`（逐张牌的常规候选）。"这扇窗口要一张什么牌"随 `ModifierContext.respond_required` 下传（六扇窗口都填；`DODGE` 恒为 `dodge`）。**窗口本身的登记**（scope / cause / mode / 要的牌 / 需要还是可以 / 谁可以参与 + 源码站点）住 §3.8 的 `CARD_REQUEST_WINDOWS`；共享判据 = `src/sgs/skills/catalog.py:required_card`（技能不再各写一份"哪些 scope 算要牌"） |
| `TARGET_RANGE_EXEMPT` | **本次使用可以无视距离 / 攻击范围的座位集**（票 03 的加法；table-ux-overhaul spec §1 #2 / §2 Q2）。`current` 从**空元组**起，回调**追加**被豁免的座位（集合语义），**只许加**。求值点在 `src/sgs/effects/actions.py:check_targets` 的 ②「距离与攻击范围」，**在 ③④⑤ 之前**：被豁免的座位只是**跳过**距离两条判据（攻击范围 + `TargetRule.max_distance`），随后照常走延时 / 封印、附加谓词 `TARGET_FILTERS` 与 `TARGET_POOL` 链 ⇒ **不可能**让被 ③④⑤ 判非法的座位复活，也**不能**产出池成员。消费面：天义 / 雄乱 / 决堰 / 诈降 / 烈弓 / 界武圣② / 武神②；【神速】那类"技能侧自算池"的载体走 `check_targets(..., distance_exempt=True)`——那个布尔**不是第二套豁免路径**：它只把"全体座位"喂进 ② 的**同一个**豁免集（同一个求值点、同一条 `player.seat not in exempt` 判据，票 13 评审 P3），故两条路给出的合法座位集逐值相同。新增"无距离限制"效果**一律**挂这里，不要写 `TARGET_POOL` 并集 |
| `TARGET_POOL` | 目标池的**合法性增删**（空城 / 谦逊 / 帷幕的"不能成为目标"剔除；方天画戟的"额外目标合法性同标准"空操作）。**回调不许新增池成员**，除非能证明该成员已通过 ③④（④ 的附加谓词 + ③ 的延时封印）——票 03 的缺陷类就是"在 ⑤ 里并集放宽距离"，它把 ④/⑤ 判非法的座位加了回来（复用旧口径的反例：雄乱把无武器角色变成【借刀杀人】的目标、把无牌角色变成【拆/顺】的目标、复活【空城】删掉的座位）。"放宽距离"与"补目标"是两件事：前者挂 `TARGET_RANGE_EXEMPT`（②），后者今天**没有**合法消费者（"可以对别人使用【无中生有】/【桃】"类需求要先证明 ③④ 仍成立，或另立挂点在 ④ 之后重跑 ③④）。全部消费者由 `tests/test_hero_catalog.py::test_the_target_pool_point_only_carries_legality_add_and_remove` 钉成名单 |
| `TARGET_SET_FILTER` | **组合级**目标资格（yijiang-2014-wuyi-caozhen 票 05）：一次使用的**整组目标**在枚举期逐组过链，`current` 从 `True` 起、回调**只许收窄**；`ctx.use_targets` = 这一组。求值点 = `sgs.effects.filter_target_sets`（`target_combos` 之后、`CANDIDATES` 之前，四个候选站点共用）。**今天没有启用技能的消费者**（首个消费者 = 界吴懿移动版【奔袭】②，随 `01-wuyi.md` 落地）；不注册 ⇒ 不派发 ⇒ 既有四个多目标载体逐字节不变。它表达的是"同一个组合里基础目标与额外目标资格不同"，另外三个碰目标的挂点都表达不了 |
| `TARGET_COUNT` | 额定目标数（方天画戟类） |
| `DISTANCE` | 座位距离（马术、义从、坐骑） |
| `DISTANCE_OVERRIDE` | **覆盖距离的最终值**（sp1-fuwan-dingfeng 票 04；首个载体 = 丁奉【奋迅】「计算与其距离**视为1**」）。`current` 从 `None` 起、回调不认领返回 `None`；`sgs.effects.distance` 在加式链之后读它，非 `None` 即取代（随后仍夹到下限 1、自身恒 0）。**空链恒 `None` ⇒ 既有局面逐字节不变**。不要往 `DISTANCE` 里塞「视为」：那条链按载体档折叠，武将档排在坐骑之前，值会被坐骑再改 |
| `DISTANCE_LIMIT` | 额定距离上限（奇才） |
| `COUNT_LIMIT` | 使用次数上限（咆哮、诈降、酒；势钟会【挟志】读座位字段 `Player.xiezhi_slash_bonus`，票 10） |
| `COUNT_EXEMPT` | **按目标集合**豁免次数上限（雄乱「你对其使用牌无次数限制」）：`current` 从 `False` 起，回调把"这一次使用不受上限约束"写成 `True`；**只在 `check_count(..., targets=...)` 时派发**（`ModifierContext.use_targets` = 这一次使用已定下的目标集合），候选生成器的第一次询问（"整张牌还准不准用"）不派发它——超额时由 `_play_phase` 把目标池收窄到被豁免的角色 |
| `HAND_LIMIT_REPLACE` | 手牌上限的**查询期修正链**：替换式（界英姿②「手牌上限 = 体力上限」）+ **持续加式**（袁绍移动版【血裔】「上限 + 2×其他存活群势力角色数」，huo-mobile-batch 票 03 / 08 读法 A）——加式在 `current` 上加；**一次性**加式（`Player.hand_limit_bonus`）不走本挂点 |
| `EFFECTIVENESS` | 效果生效性（仁王盾 / 青釭剑一类） |
| `RESPONSE_COUNT` | 本次响应的张数（无双） |
| `RECOVER_AMOUNT` | 回复量加式（标准救援） |
| `DRAW_COUNT` | **摸牌阶段的额定张数**（M7 票 10 的加法）：`current` 从额定 `DRAW_COUNT`（或阶段体改写后的基础值）起，回调返回新张数。**座位常驻项**（`PveConfig.seats[seat].draw_bonus`，由 `src/sgs/skills/catalog.py:_seat_draw_count_bonus` 声明）是链尾的一项，与遗物实例的修饰器同一次 `apply_modifiers` 派发；遗物的「每回合摸牌 +1」（票 26）声明同一个挂点。唯一读点 = `Engine._phase_draw`（消费那一刻），故没有消费者的局面逐字节不变 |
| `DAMAGE_BASE_AMOUNT` | **伤害值基数**（yijiang-2011-xusheng-chunhua 票 90 的加法）：`current` 从"牌面基数 + 【酒】的 `deal_bonus`"起，回调返回新基数 ⇒ 「**基础伤害值** +N」这一档的落点（【凤魄】② / 界【烈弓】② / 界【裸衣】/ 界【义绝】/ 界【咆哮】②；用户的 2026-11-20 口径把【裸衣】/【烈弓】这类"直接增加卡牌数值"的算进基数）。独立读者只有 `src/sgs/effects/modifiers.py:damage_base_amount`（【绝情】改写伤害事件时取它）；它与 `DAMAGE_DEAL_AMOUNT` **同属来源侧**、同一条 `chain=False` 门槛、加数可交换 ⇒ 只读最终值的既有技能逐字节不变 |
| `DAMAGE_DEAL_AMOUNT` | **造成伤害时 +N**（来源侧；【古锭刀】、界徐盛【破军】②、座位常驻的"造成伤害 +N"与遗物 `relic.damage_dealt`）。它**排在** `DAMAGE_BASE_AMOUNT` 之后：`伤害值基数` 不含这一档 |
| `DAMAGE_TAKE_AMOUNT` | 受到伤害量（藤甲） |
| `DAMAGE_CAP` | 伤害上限（白银狮子一类） |
| `FORBIDDEN` | 这张牌不能按**原用途**使用 / 打出（神关羽移动版【武神】①的红桃手牌；`05`，`check_forbidden` 走链） |
| `CHAIN_PREVENT` | **横置写入前否决**（bug-batch-2026q5 票 00；首个载体 = 陆抗移动版【谦节】「当你横置时，防止之」）：`current` 从 `False` 起，回调返回 `True` ⇒ 状态不写、`chained_change` delta 不落、`STATE_CHAINED` 事件不发；回调把技能 id 写进 `ctx.flags["chain_prevent"]`，由 `Engine.set_chained` 转成那一次公告（墨字 + 语音）。**必须做在写前**：`set_chained` 是先写状态、先落 delta、再排队派发，事后写回 `False` 会多一条 `chained_change` 且铁索演出会闪一次。空链恒 `False` ⇒ 既有局面逐字节不变 |
| `PINDIAN_TARGET` | **拼点的逐座位资格**（bug-batch-2026q5 票 00；首个载体 = 陆抗移动版【谦节】「你不能成为其他角色拼点的目标」）：`current` 从 `True` 起，回调返回假 ⇒ 该座位不是这次拼点的合法目标；`ctx.subject` = 发起者、`ctx.target` = 该座位。派发点 = `Engine.rank_compare`（拼点入口唯一），在压 `RANK_COMPARE` 帧**之前**逐座位问，故四个调用点自动覆盖，不需要各写一份过滤。空链恒 `True` ⇒ 既有拼点技能与录像逐字节不变 |

**不走挂点的座位级加式**：手牌上限 / 攻击范围的**加式**落座位字段，不进上表——
`HAND_LIMIT_REPLACE` 只管**查询期修正链**（替换式与持续加式），一次性 / 永久加式不挂修饰点。

| 字段 | 唯一写入口 | 读点 | 作用域 / 座位组件 |
|---|---|---|---|
| `Player.hand_limit_bonus` | `src/sgs/engine/game.py:add_hand_limit_bonus` | `src/sgs/effects/actions.py:hand_limit` | 回合末清；「手牌上限+N」（通用派生量） |
| `Player.permanent_hand_limit_bonus` | `src/sgs/engine/game.py:add_permanent_hand_limit_bonus` | 同上（两格相加） | **不清**；「手牌上限永久+N」 |
| `Player.attack_range_bonus` | `src/sgs/engine/game.py:add_attack_range_bonus` | `src/sgs/effects/actions.py:attack_range` | **不清**；「攻击距离永久+N」 |
| `Player.charge_cap_halvings` | `src/sgs/engine/game.py:reduce_charge_cap` | `src/sgs/skills/catalog.py:charge_cap`（⇒ `charge_capability` 的 `cap`） | **不清**（本局累计）；不是"加式"而是**派生上限的修正**：`cap = ceil(Σy / 2**k) + bonus`（`bonus` 见下一行）；座位组件仍是既有的「蓄力点：X/Y」（上限 0 不画），**不**声明 `SkillDef.badge`（谋刘备【章武】② 是首个写入者，mou-gong-zhi-mouliubei 票 03） |
| `Player.charge_cap_bonus` | `src/sgs/engine/game.py:increase_charge_cap` | 同上 | **不清**（本局累计）；**加在最终值上、不参与减半**：`cap = ceil(Σy / 2**k) + bonus`；负增量只管 bonus（压到 0 并夹点数），不改 `Σy` / `k`；不新增 delta / 公开字段（bingshi-qi-dengai 票 03，用户 2026-12-23 签 Q2 / Q5） |

这三格技能级加式 + 蓄力上限两个修正都**不发 delta / 不进 `PlayerView` / 记录流**（回放按同一条
技能动作重建）。座位组件由 `tools/sgs_web/projection.py:seat_hero_tags` 的通用派生量段现算
（次序：临时 → 永久手牌 → 永久攻击 → 登记表产物），**不**声明 `SkillDef.badge`——它不是
某一条技能私有的事实。

新增「手牌上限 +N」/「攻击范围 +N」的效果**一律**写那三格、走那两个读点，不要在技能层另算
一份：攻击范围是目标合法性的共享入口（`check_targets` 与 13 处 `targets_within_attack_range`
调用点都只读它），抄第二份就会漏站点。新增「蓄力点上限被修正」的效果**一律**按方向写两个入口：减半 =
`charge_cap_halvings` + `reduce_charge_cap`；加式 = `charge_cap_bonus` + `increase_charge_cap`。
上限的唯一读点是 `charge_cap`，别在技能层自己乘除 / 相加（`gain_charge` / `spend_charge` /
`_trim_charge_pool` 都读同一个 `cap`）。

### 3.4 询问种类 `QueryKind`

| 询问 | 谁发起 | 备注 |
|---|---|---|
| `PLAY_PHASE` | 出牌阶段 | 唯一带预发动清单的询问 |
| `DODGE` | 【杀】的【闪】窗口 | 提供者（八卦阵/护驾）在这里 |
| `PEACH` | 濒死求桃 | 提供者（蛊惑）也在这里：产物由窗口压 `recover_from_peach`（回复结算插在濒死之下） |
| `DISCARD` | 弃牌阶段 | 逐张点选 |
| `RESPOND` | 通用响应窗口（打出/使用一张牌） | 决斗的【杀】、万箭的【闪】、借刀的"使用【杀】"、无懈的收集式窗口；提供者在这些窗口里以 `CANDIDATES` 追加（`respond_declared` 为真时闭嘴：赢家已定） |
| `SELECT_CARDS` | 流水线选牌步 | 自己区域的直选在 `candidates.js` 判；`spec.max_per_suit` 存在时按花色收窄（涉猎，0 下限由牌面决定） |
| `SKILL_ACTIVATION` | 钩子的"是否发动" | 键含时机；同帧第二次触发会复用答案（已裁定） |
| `SELECT_OPTION` | 选项步 / 手写二选一 | 单个选项 + `Pass` 走"提交/放弃"确认形态；**置灰**的选项（`PickOption.disabled` → `StepPool.disabled`）在预发动清单里**照样列出来但不可选**（蛊惑的牌名弹窗：列全牌堆名，此刻用不了的画灰），引擎的逐步校验同样拒收它。**逐步询问**这一面自票 07 起同样有置灰口：`Engine.ask_option(..., disabled=..., hero_card=..., option_texts=...)` 把置灰项留在询问的 `options` 里、只从 `legal_actions` 剔除（提交被拒），投影派生 `option_details`（技能名 / `descriptions.json` 原文 / 置灰标记）给界面画灰——目前唯一载体是"展示武将牌"那一类（票 02 §4.2 B 段），首个真实调用者 = 【天成】（`hero.wuming.tiancheng`；选项 id 带展示序号 `tiancheng:reveal:<k>`，效果行文本给具体 X） |
| `SELECT_OPTIONS` | **多选选项**（界夏侯渊【神速】的「至多三项」= 首个载体，jie-feng-batch2 票 01a）：一张弹窗里逐项勾选 | 答案 = `Action.SelectOptions(choices)`（集合，**不是**单个 `choice`）；候选 = `[min_selected, max_selected]` 内、不含 `disabled` 的**每个子集**的全量枚举（空集排第一 ⇒ 超时兜底 = 一项都不做）；**不枚举档**（`Engine.ask_options(enumerate_candidates=False)`，yijiang-2014-round2 票 21；先例 = `ARRANGE` 的两行交换）则只给一条**骨架**兜底（`options` 序的前 `min_selected` 个可选项），答案由界面 / AI 自己组装、引擎按 `is_legal_option_set` 校验形状（池内 / 无重复 / 无置灰 / 长度在区间内）——座位多选的子集数随人数组合爆炸（8 人局、上限 4 = 162 条），故【秉壹】走这一档；`disabled` 与单选面同语义（留在 `options` 里画灰、不进候选）；引擎入口 `Engine.ask_options`（手写询问，**不进** `steps` 闭集、不进预发动清单）。**座位多选**（table-ux-overhaul 票 13）不再由技能各写一遍：`Engine.ask_seats(frame, actor, timing, *, skill_id, pool, lo, hi, optional)` 是"一次选多名角色"的**唯一**入口（内部固定 `options = seat:N` / `min_selected=lo` / `max_selected=hi` / `enumerate_candidates=False`，返回座位元组），步骤语言里 `PickSeats(hi > 1 ∧ not ordered)` 也走它；首个载体是界顾雍【秉壹】 |
| `ARRANGE` | 观星式排列 | 不能下发预发动清单 |
| `DISTRIBUTE` | **计数式分配**（神周瑜移动版【业炎】= 首个载体，huo-shenzhouyu-mobile 票 05）：一张弹窗里给若干座位各配一个计数（`seats` / `max_total` / `per_seat_max`） | 候选 = 「每座 0..单座上限、合计 ≤ 上限」的全量枚举；答案 = `Action.Distribute(counts)`（座位升序、省略 0）；`counts=()` 键最小 ⇒ 超时兜底 = 不分配 |

### 3.5 区域 `Zone`

| 区域 | 读法要点 |
|---|---|
| `DECK` | 牌堆（顶 / 底） |
| `HAND` | 手牌（对别人不可见） |
| `EQUIP` | 装备区（公开） |
| `JUDGE` | 判定区（公开，但"牌不为主人拥有"） |
| `DISCARD` | 弃牌堆 |
| `PROCESSING` | 处理区（使用中的牌在这里） |
| `HERO` | 武将牌上（本仓按真区域建模，见账本）。**坐标必须带 `skill_instance`**（区键 = `owner:skill_id`，「星」与【谦逊】是两个互不相干的区）；`Engine.selection_face` 与 `PickCards.hero_zone` 可把它当**可选面**铺开（huo-shenzhugeliang 票 02） |

### 3.6 帧型 `FrameKind`

| 帧 | 用途 |
|---|---|
| `SKILL` | 技能发动主体 |
| `USE` | 一次使用（六要素） |
| `RESOLVE` | 一次结算（逐目标） |
| `DAMAGE` | 伤害链（逐点派发） |
| `LIFE_DECREASE` | 失去体力（无来源） |
| `RECOVER` | 回复 |
| `JUDGE` | 判定 |
| `MOVE` | 搬牌流程（五阶段） |
| `PLAY` | 打出帧（手牌 → 处理区 → 弃牌堆） |
| `NEAR_DEATH` | 濒死 |
| `DEATH` | 死亡结算 |
| `LIFE_LOSE` | 失去体力上限 |
| `MAXLIFE` | **体力上限变化事件帧**（wuming 票 04 解封「加」侧；bingshi-shi-zhonghui 票 06 解封「减」侧）：三步 = ① 派发「前」→ ② 落上限 + `emit_delta(HpMaxChangeDelta(amount=+N))`（减侧再夹体力 / 0 档直接死亡）→ ③ 派发「后」。帧私有带 `direction` + `amount`（`HpMaxChangeDelta.amount` 恒为幅度，方向由 `before` / `after` 读出）；加侧唯一入口 `Engine.raise_hp_max`（首个调用者 = 票 01 的【天成】，`src/sgs/skills/start.py`），减侧唯一入口 `Engine.reduce_hp_max`（**压帧 + 返回 `Control`**，9 个既有调用点；见 §3.5 的两条 MAXLIFE 时机行）。**不同步体力**（只有减侧在体力高于新上限时夹到新上限）。**减侧 0 档**：体力值置 0 + 直接死亡（不进濒死、无来源）——与规则 §四 4.15 L431–433 一致，且"减少体力上限的效果一律不兜底"（用户 2026-11-07）；0 档的 `alive = False` 在「后」派发前落、`DEATH` 帧在「后」之后压（死亡结束对局时 `finish()` 会清栈）。实际 HP 损失 = 帧私有 `MAXLIFE_HP_LOSS_KEY`（0 档不写） |
| `RANK_COMPARE` | **拼点事件帧**（huo-taishici-xunyu 票 03 解封）：派发 `RANK_COMPARE_ON` → 逐参与者选一张手牌（不可放弃）→ 扣置处理区（`MoveReason.PINDIAN`，内联派发「失去牌后」）→ 亮出比点 + `pindian` delta + 结果回写发起帧（`pindian_result` / `pindian_won`）→ 派发 `RANK_COMPARE_RESULT_AFTER` → 两张牌置入弃牌堆（同一 `PINDIAN` 原因）。平点 = 双方都没赢；参与者缺手牌 ⇒ 整条中止（零副作用） |
| `REJUDGE` | **改判事件帧**（feng-zhangjiao 票 02）：一次"用一张牌代替 / 替换判定牌"。帧内两段移动（新牌 → 处理区；原牌 → 弃牌堆（**代替**）/ 改判者手牌（**替换**）），不派发任何"打出时 / 使用后"钩子。判据：动作是 `SubstituteJudgeCard`（不是 `PlayCard`），去向由 `SkillDef.rejudge_original_to` 回答 |
| `CHARGE_SPENT` | **消耗蓄力点事件帧**（bingshi-qi-dengai 票 02；首个载体 = 势邓艾【凿险】）：单步 = 派发 `SeamKind.CHARGE_SPENT` 接缝；帧私有载荷 = `ChargeSpent`（seat / amount / before / after）。由 `Engine.spend_charge` 扣点后压入、调用方返回 `"stay"`（用 `_PAID` 游标防止重付）；让「获得牌」及其「获得牌后」插入结算可以挂起。无监听者不压帧 |

### 3.7 步骤类型

| 步骤 | 短名 | 用途 |
|---|---|---|
| `PickCards` | `cards` | 选牌（`lo`/`hi`/`zones`/`face`/`card_types`/`slot_kinds`/`suits`/`exclude_cards`；`suits` = **花色白名单**，sp8-liuyan 票 04 加：刘焉【立牧】/ 界【国色】的「一张方块牌」靠它把源牌步收窄，清单 / 校验器 / 执行器读同一份过滤） |
| `PickSeats` | `seats` | 选角色（`pool` 可依赖前序答案）。**`lo` / `hi` 可以是 `SeatBound`**：int，或 `(state, frame, owner, 前序答案) -> int`；执行器 / 校验器 / 预览清单三处只读 `src/sgs/skills/flow.py:_seat_bounds` 这一份解析。`hi < lo` 响亮失败（不静默夹取）；牌名算出 0 个目标时该步不出现 / 清单 `StepPool.max = 0` 自动跳过（yijiang-2014-round2 票 18） |
| `PickOption` | `option` | 闭集选项（`options` 可以是**可调用档**，按前序答案现算；`disabled` = **显示但不可选**的那几项（同形态的可调用档）⇒ 清单的 `StepPool.disabled` 让界面置灰、校验器拒收；`revealed` = 观看授予 ⇒ 选择型弹窗里牌面 + 选项同窗：韬·刘备【义起】的「看弃牌堆顶 x 张再选一种类型」是**一问**） |
| `PickProvide` | `provide` | 选一张用于"提供"的牌（转化 / 提供者） |
| `Arrange` | `arrange` | 排列（观星）；含它的流水线不下发预发动清单。规格可以是 `DeckTopArrange`（牌堆顶 / 底）或 `TwoRowArrange`（**两行交换**：具名行 + 定切分 + 不枚举候选 + 行内不调序；首个载体 = 神诸葛亮【七星】），后者见 §4.1 |
| `FlowBranch` | `branch` | **按前序选项分叉的子步骤**（qunying 票 03b）：`key` = 前序 `PickOption` 的步骤键，`branches` = `选项文本 → 子步骤元组`（空元组 / 没列出的选项 = 这项后面没有步骤，**不是取消**）。它是**步骤的组合子**，不是第六种原语：子步仍是 `cards` / `option` 两种（闭集，`tests` 与构造期都核），各处的面 / 池 / 文案 / 置灰规则一条不改。**必须是流水线的最后一步**（子步占据有效序列的尾部，询问位置 `(name, index)` 因此唯一）。子步的 `key` 与顶层步**共用** `answers`，故整条流水线唯一。四个读取方读同一份展开（`src/sgs/skills/flow.py:_branch_steps`）：执行器（就地展开）、校验器（只摊回选中分支的答案、未选中分支的答案判"多余"）、清单（`StepPool.when` 给行，分支行**不许**收成空 `when`）、预览（按已选答案跳过不存在的子步）。首个载体 =【谦逊】（票 03b 的效果② 两步；票 10 起代价 / 效果两个事件各自的子步） |

### 3.8 要牌窗口登记表 `CARD_REQUEST_WINDOWS`（票 16 / E2）

用户 2026-11-09 的裁定（逐字）：「任何"需要"、"可以"使用或打出的场合，例如贾诩乱武也算
（把这个"需要"、"可以"使用或打出给规范下来，转化计才能真正排除bug，不然每新加一个技能
都可能产生bug）」。落点 = `src/sgs/skills/catalog.py:CARD_REQUEST_WINDOWS`：**每一扇"要
一张牌"的窗口一行**，代码侧唯一真源。这不是第六种原语——零件（`CandidateScope` /
`WindowCause` / `RespondMode` / `respond_required`）全都在，本表只把它们登记成闭集。

一行的列（`src/sgs/skills/catalog.py:CardRequestWindow`）：

| 列 | 回答什么 |
|---|---|
| `scope` | 候选派发落在哪个 `CandidateScope`（`None` = 这扇窗口不走 `CANDIDATES`，例如改判） |
| `causes` | 覆盖的 `WindowCause`（空 = 不是"效果内窗口"的成因：【闪】步 / 求桃是独立询问种类） |
| `modes` | 这一次响应算**使用**还是**打出**（`RespondMode`；空 = 不是使用 / 打出）。技能声明那一侧 = `LordSkill.respond_modes`（见本节末「使用 / 打出两档」） |
| `required` | 要哪张牌（带上代码侧真源的名字，如 `DODGE_RESPONSE_CARD` / `ctx.required`） |
| `axis` | **需要**（`RequestAxis.REQUIRED`：不响应就按规则结算）还是**可以**（`OPTIONAL`：放弃不是"没响应"）。改判没有这一轴 |
| `providers` | **谁可以参与**：提供者（产物由技能自己付清）。`False` 的行必须写清理由。转化技**没有单独一列**（2026-11 的 Standards 轴评审删掉了旧的 `conversion`）：转化参与由窗口自己的候选派生决定（`transform_preactivations` / `conversion_offers` 读技能声明），那一列没有生产读取方 |
| `sites` | 这扇窗口在源码里的落点（`CardRequestSite`：标记类别 + 文件 + 所属 + 关键字实参指纹 + 次数） |
| `reason` | 一行理由（`False` 的那几格这一句是必须的裁定，不是装饰） |

当前 12 扇窗口 + 4 个非窗口站点：`dodge` / `arrow_barrage`（万箭的候选派发**落在**
`DODGE` 语境——`actions._respond_scope` 按请求牌名分派，票面 §1 表记成 `RESPOND` 是笔误，
按代码事实改记） / `peach` / `barbarian_invasion` / `duel` / `borrowed_sword` / `luanwu` /
`nullify` / `lord_request.dodge` / `lord_request.slash` / `taoxin`（夏侯霸 ☆【挑衅】） / `rejudge`（**登记但排除**）+
`face.respond` / `pass_through.respond_required` / `pass_through.required` /
`engine.provider_entry`（`REQUEST_PLUMBING`：面构造 / 窗口事实透传 / 引擎转发，不是窗口）。

**改判为什么登记为"不参与"**：它是"用一张牌**代替**判定牌"，既不是使用也不是打出，判据是
颜色 / 牌名而不是"某种基本牌"⇒ 提供者与转化都不参与。登记（而不是删掉这一行）是为了让
"新加一个改判类窗口"仍然走过登记表：`WindowCause` 的闭集断言会逼它在这里加一行、当场裁定
参与面（票 17 的 §2 表已按这一行排除【渐营】②）。

**"这一次使用只许某些花色的牌响应"不是新窗口**（feng-guanyu 票 04；首个载体 = 锋·关羽【单骑】）：
它在 USE 帧上写 `src/sgs/state/models.py:RESPONSE_SUITS_KEY`（缺键 = 不限 ⇒ 既有帧载荷逐键不变），
随 `use_push_resolve` 继承进 RESOLVE 帧，由三扇窗口（【闪】/ 打出·使用响应 / 无懈）读同一个键。
三条路（真牌 / 转化候选 / 提供者）都过**供需闸门**：需求由 `demand_for` 从同一份键造出，
判据只有 `src/sgs/effects/supply.py:supply_is_legal` 一份，过滤点在 `legal_actions_for`
那一层（`src/sgs/effects/actions.py:_supply_gate`），候选生成口不再各自过滤——否则同一份
需求会在几条路径上各判一遍。供给**已知且满足** ⇒ 进面（【护驾】/【激将】的 relay 与【蛊惑】的
预转化都已可判，need-card-supply 票 03 / 04）；转化候选按**产物花色**判，多源 / 纯虚拟牌
花色为 `None` ⇒ 确定地不满足花色需求（spec §3-3）；提供者**没声明**供给（如【武翊】）⇒ 需求
带收窄维度时失败关闭（`supply_is_legal(demand, None)`，need-card-supply 票 07）。

**势力求助（护驾 / 激将）为什么 `providers` 是 `False`**：`_run_lord_request` 的子窗口只收
`PlayCard`，没有 `UseCard` / `ActivateSkill` 分支 ⇒ 转化与提供者的候选即便由底层
`DODGE` / `RESPOND` 派发顺带产生，也没有人消费。要把它们接进来，先给求助窗口补受理面
（另开票）。

**求助型技能自己可以当提供者**（票 22）：`LordSkill` 不是只能"被求助"——它同样登记在
`PROVIDERS` 里，可以在**别人**的「使用【杀】」窗口里被选中。今天的载体是两扇
`providers=True` 的 `USE` 窗口：`borrowed_sword`（【借刀杀人】）与 `luanwu`（【乱武】）。
它们本来就会 `start_use` 提供者产物，故选中【激将】时**置 `LORD_REQUEST_DELIVER_KEY`**：
求助子窗口把盟友选出的那张【杀】`provider_deliver` 交回来，由窗口自己按窗外定死的目标
开使用链（"视为持刀者使用"）——**不**在求助里 `play_card`（那条"代打是真打出"只服务
打出窗口）。**不查锁、不置锁、不设门槛**：票 20 的机械锁只挡"出牌阶段主动发动"，
被迫使用窗口的目标由窗外定死、不占（出牌阶段那一次）使用次数。

**「使用 / 打出」两档怎么声明**（票 22）：`LordSkill.respond_modes`（一档集合）——
牌面写「使用或打出」的技能声明 `USE_OR_PLAY_MODES`（两条【激将】/ 两条【护驾】）。
`RESPOND` 语境按 `actions._respond` 下传的 mode 筛（南蛮 / 决斗 / 万箭 = `PLAY`，
借刀 / 乱武 = `USE`）；`DODGE` 语境的候选派发**不带 mode 事实**（`actions._dodge` 只给
`respond_required`）⇒【护驾】那两档是**声明性**的（登记表上把「使用【闪】」= 【杀】的
【闪】步、与「打出【闪】」= 万箭两半都认领了，行为与票 09 逐字相同）。

**提供者怎么接入（票 17 起）**：只声明窗口 + 付得起谓词，候选追加走共用实现：

```python
MY_PROVIDER_WINDOWS = ProviderWindows(
    keys=("peach", "barbarian_invasion", "duel", "borrowed_sword", "luanwu"),
    can_pay=_my_can_pay,  # (state, ctx, required) -> bool
)
# 声明面（ActiveSkill.extra_modifiers）：
extra_modifiers=(Modifier(ModifierPoint.CANDIDATES, MY_PROVIDER_WINDOWS.offers),)
```

`src/sgs/skills/catalog.py:ProviderWindows` 做提供者共有的四件事（只在本人的实例上追加、
收集式窗口赢家已定就闭嘴、每提供者只问一次、按声明收窄语境），并把共享判据
`src/sgs/skills/catalog.py:required_card` 的答案交给 `can_pay`。受理 / 产物交接的公共件在
`src/sgs/skills/lord_request.py:provider_deliver` / `provider_give_up`（`satisfied` +
`PROVIDER_CARD_KEY`），技能不再手抄结果键。

**新加一扇窗口 / 新加一个要牌站点时怎么登记**（`tests/test_card_request_windows.py` 机械核，
漏登记 = 红）：

1. **先裁六格**：`scope`（落在哪个候选语境）/ 典型 `causes` / 这份响应算使用还是打出 /
   要哪张牌 / `axis`（需要还是可以）/ 谁参与（`providers`，`False` 写理由；转化技由窗口候选派生）；
2. 在 `CARD_REQUEST_WINDOWS` 里加一行；它必须认领至少一个 `CardRequestSite`；
3. 跑 `.venv/bin/pytest -q tests/test_card_request_windows.py`：红行会打印"未登记的站点"
   （`kind :: path :: 所属 :: 指纹`）——把那一行**逐字**抄进 `sites`（`fingerprint` 由扫描器
   从语法树现算，不要手写近似值）；
4. 若新窗口带来新的 `WindowCause` 成员：它必须被某一行认领（闭集断言），且
   `tests/test_ai_adaptation.py` 的成因冻结断言会同时变红——那是一次**有意的裁定**
   （AI 打分口径 + 金录像），不是顺手加成员；
5. 提供者要参与 ⇒ 在它自己的 `ProviderWindows(keys=(...))` 里加 key（未登记 / 登记为
   "不参与"的 key 在构造期就 `ValueError`）。

### 3.9 发动回调登记表 `ACTIVATIONS`（yijiang-2014-round2 票 20）

出牌阶段那个 `ActivateSkill` 帧由 `src/sgs/skills/active.py:activate_skill` 按 `skill_id`
**通用派发**，故"谁有发动回调"是一张登记表，不是一张白名单：

| 列 | 回答什么 |
|---|---|
| `skill_id` | 全限定 id（与 `CATALOG` 同键） |
| 回调 | `(host, frame) -> Control`；走流水线的技能在回调里调 `run_flow`。**`ask_*` 在窗口外已阵亡的应答者身上返回 `Cancelled`**（`host.cancelled(value)`；dead-actor-in-flight 票 01）：读到它有三种合规响应——① **停本段**（返回 `None` / 让出）；② **收集式响应窗口跳过这个应答者**（`src/sgs/engine/steps.py:_collected_response_window` 的 `response_next = index + 1; continue`：不记声明、不耗牌，窗口照旧问下一个）；③ 效果层**不派生后续段**。不得当 `Pass` / 空选 / `SUSPEND` 读。死亡时技能窗口只放开**死者本人的死亡时技能派发**（`src/sgs/engine/game.py:_refuse_ask` 的三条：承载帧 = 该死者的 `DEATH` 帧 / 时机在窗口内 / 帧上 `running_skill` 与 `skill_owner` 同指死者），其余一律 `Cancelled` |
| 装载点 | A 族 = `src/sgs/skills/active.py:ACTIVE_SKILLS`（`_ACTIVATIONS` 的初值由它派生）；**非 A 族** = 声明级 `SkillDef.flow` + 在 `catalog.py` 末尾调 `src/sgs/skills/active.py:register_activation` |
| 只读视图 | `src/sgs/skills/active.py:ACTIVATIONS`（`MappingProxyType`）——引擎只读它 |
| 纪律 | **只在加载期登记一次**（`catalog.py` 末尾，相关模块都已 import 完）；重复登记是编程错误（同一 id 没有"后者胜"）；**运行期登记禁止**（"能派发谁"不许取决于时序）。与 `register_provider` 同一条纪律 |

今天的唯一非 A 族载体 = 【激将】的「出牌阶段主动使用【杀】」侧（票 20）：
`SkillDef.flow = JIJIANG_USE_FLOW` + `register_activation(JIJIANG.skill_id, jijiang_use_activate)`。
A 族的 `flow` 住在 `ActiveSkill` 声明上，钩子 / 接缝的 `flow` 住在 `Hook` / `Seam` 上——
**三条登记互不覆盖**（同一 id 的两条 `SkillDef` 会被 `CATALOG` 的字典推导静默覆盖，故
"一条技能两半"必须挂在**同一条**声明上）。

### 3.10 可用性判据与转化清单逐张置灰

| 能力 | 落点 | 判据 |
|---|---|---|
| 「这张牌此刻能不能用」`check_usable` | `src/sgs/effects/actions.py:check_usable`（`require_targets=` 两档） | **唯一判据**：`require_targets=True` = 时机 / 禁用 / 次数 / 目标池整条；`False` = 前三条（源牌级置灰用）。同一问句只许调它，不许在技能里另写一条使用校验链（table-ux-overhaul 票 12 签认） |
| 转化技能清单**逐张置灰** | `src/sgs/skills/heroes.py:unusable_transform_sources`、`src/sgs/skills/heroes.py:conversion_product_types`、`src/sgs/skills/heroes.py:conversion_sources_by_product`；读取方 = `src/sgs/skills/flow.py:manifest` + 校验器 + 前端清单 | **源牌级** = 该源牌声明的**全部产物**都过不了 `check_usable(require_targets=False)` 才置灰；灰的**仍进 `options`**（同时进 `StepPool.disabled`）、**不删行**。**产物级** = 逐产物按 `check_usable` 整条判（空城 ⇒【杀】灰、满血 ⇒【桃】灰）；没合法目标就灰、源牌可保持亮。**目标级**由座位池 / 预览回答。只覆盖声明表单源（可变张数 / 多源组由 `groups` / 候选回答） |

### 3.11 显示组件登记表

**要不要显示组件由用户点名，本表只登记**——"什么技能需要组件"没有硬标准（Q4 宽版：技能记了
什么就显示什么，票面第 5 问写一句"有 / 没有"）。本表回答的是：已经有组件时它属于哪一类、走哪条
通道、**加一档**要落齐哪几处。

| 类别 | 落点 | 通道 | 可见性 | 今天谁在用 | 加一档要落齐哪几处 |
|---|---|---|---|---|---|
| **小窗口类** | 武将块上的常驻状态标签（`seat-view.js:fillHeroTags` → `.hero-tag` chip；没有标签整块隐藏） | `players[].hero_tags`，每项 `{tag, label[, parts][, card]}`：`label` 恒为纯文本，`parts` 只在需要**逐段上色**时出现（每段 `{text, tone?}`，`tone` ∈ `red` / `black`，取 `tools/sgs_web/display.py:SUIT_LABELS` 这唯一一份花色→颜色表），`parts` 的文本拼起来恒等于 `label`；`card` 只在**标签要附一张牌面**时出现（`display.card_payload` 的形状，悬停 = 与武将牌上的牌区**同一个** `showCardPreview`）；**不进** `PlayerView` / `PlayerPublic` / 记录流 | 公开 | 手牌上限+N（通用派生量，不属于任何一条技能）、**手牌上限永久+N / 攻击距离永久+N（票 03 的另两条通用派生量，与手牌上限+N 同一个投影函数、同一条刷新通道）**、裸衣两版、勤政、渐营两版、博图、父荫、雄乱、义绝、铁骑、武翊、**激将（mou-gong-zhi 票 01：欠着的「跳过出牌阶段」画在**被令的座位**上，`BadgeScope.TABLE` —— 整桌一次读位段，不是每座位问一遍）**、**义云（一条技能两条 spec：自己座位画记录的花色 / 目标座位画失效标记；`BADGE_PROVIDERS` 的值是一**组** spec）**、**连营（qunying 票 01：两条"下一张牌"待生效位合成一条标签「连营下一张牌：无限制 / 横置目标 / 无」，恒显）**、**舌剑（qunying 票 05：牌堆顶的牌对所有人可见 ⇒「舌剑：<点数><花色符号><牌名>」常驻，带 `card` 供悬浮卡面预览）**、**整肃（huangfusong 票 03 / zhujun 票 02：「整肃-擂进 / 变阵 / 鸣止」，挂在**标记持有者**的座位上——一枚任务一条 chip，授予者身上没有；zhujun 起声明在**标记自身效果**的定义上，不是授予技能的声明上）**、**智迟（yijiang-2011-chengong-masu 票 01：读 `Player.zhichi_active`，未生效不画、失去技能由 `SELF` 实例闸自动消失）**、**肆恣（bingshi-shi-zhonghui 票 09：「肆恣 X」= 剩余回合数，额外分支加「（额外）」；读技能侧的 `sgs.skills.active:sizi_window`，未激活不画）**、**挟志（bingshi-shi-zhonghui 票 10：「挟志：出杀次数 +N」= 永久加成的累计值，N=0 不画；读座位字段 `Player.xiezhi_slash_bonus` 的公开读口 `src/sgs/skills/hero_bingshi_shi.py:xiezhi_slash_bonus`；手牌上限那半由通用派生量「手牌上限永久+N」画一次，**不重复登记**）** | ① `BadgeKind` 加成员（闭集，`tests/test_web.py` 的审计用例写死成员集合，加成员必须同票改它）；② 声明面：A 族写 `ActiveSkill.badge`、L 族写 `PhaseBodySkill.badge`，其余声明直接写 `SkillDef.badge`；③ `sgs_web.projection.BADGE_PROVIDERS` 按 **skill id** 登记构造器（键集与"声明了 `badge` 的 skill id 集"**强制相等**——漏登 = 标签永远不出现，幽灵登记 = 画一条没人声明的东西）；**键可以是标记自身效果的定义 id**（zhujun 票 02：`hero.huangfusong.zhengjun_mark` / `hero.zhujun.houfeng_mark`）——那种标签画在**标记持有者**的座位上、由"这枚标记在不在"决定，且 `display.seat_display` 会按**同一条声明**把这类标记从 `players[].markers`（标记 chip）里过滤掉，故同一个任务不会在座位上出现两次（判据读 `CATALOG[marker.effect].badge`，不认技能名）；④ 需要上色时前端消费 `parts`；⑤ 票面 + `06`（§5「程序化约定与偏离一手」）登记 + 本表；⑥ **刷新通道**：`projection.PAYLOAD_KEYS` 的 `("player", "hero_tags")` 是 `fact`（`display_fact_values` 逐步骤采样、随 `display_facts` 下发）——**漏了它，标签只能在 `commitView`（= 下一次询问）才刷新**（ui-live-refresh 票 02 的报障就是它） |
| **座位计点组件（蓄力点）** | 武将块上的常驻一格「蓄力点：X/Y」（`seat-view.js:chargeRow` → `.charge-row` / `.charge-tag`；上限为 0 时一个节点都不加） | `players[].charge` = `{points, cap} | null`，由 `projection.PAYLOAD_KEYS` 的 `("player", "charge")` 以 `fact` 通道逐步骤采样（`cadence="step"`）：`points` = `Player.charge_points`，`cap` = `sgs.skills.charge_capability` 现算的 `ceil(Σy / 2**k) + charge_cap_bonus`；**不进** `PlayerView` / 记录流（`PlayerPublic.charge_points` 是 `exclude`），变化另发 `charge_point` delta | 公开（座位卡上人人可见） | 谋诸葛瑾【弘援】（`ChargeDecl(1, 3, 1)`，zhugejin-sp-mou 票 00 / 02；`hero.mou_zhugejin.hongyuan`） | ① 数据侧 `HeroSkill.charge` + 代码侧 `SkillDef.charge`（加载期逐值对账，两半都必写）；② `Player.charge_points` + `charge_point` delta（公开面 ⇒ `_DELTA_PAYLOAD_RULES` 记 `PUBLIC`、`_DELTA_SUBJECT_FIELD` / `ENGINE_LEVEL_FACT_CLASSES` / `tests/test_m5_no_leak.py` 各登记一行）；③ 唯一两个写入口 `Engine.gain_charge` / `spend_charge`（同一道 `min(points, cap)` 夹取）+ 开局播种 `_seed_charge_pools`（无 delta）+ `grant_skill` / `_skill_gone` 的运行期调整；④ 目录查询 `sgs.skills.charge_capability`（明哲 ① 与"付不起"共用）；⑤ 本表的载荷键 + `PAYLOAD_KEYS` 刷新通道 + 前端一格；⑥ 票面 + 账本登记 + 本表。 |
| **弹窗类** | 技能按钮 / 询问面打开的弹窗 | `SkillDef.appearance: AppearanceKind \| None` + `sgs_web.projection.APPEARANCE_BUILDERS`（按 **kind** 索引）：数据由技能自己写、组件只负责显示，接入层按它在"只读面 / 发动面"两条面上派生同一份**自见载荷** | 自见 | 化身（`AVATAR`，今天唯一成员；载荷里含别人的化身牌，故只发给持有者） | ① `AppearanceKind` 加成员（闭集审计按"一个成员恰一条构造器"核）；② 登记一条构造器 + 新增前端组件与对应弹窗模板（`modal.js:DIALOG_KINDS`）/ 技能按钮入口；③ 自见载荷是**新信息通道** ⇒ 过 `ai-adaptation.md` 的 checklist 与不泄露分类（非持有者的载荷要抹）；④ 票面 + 账本登记 + 本表；⑤ **刷新通道**：`projection.PAYLOAD_KEYS` 的 `("skill", "appearance")` 是 `fact`（整份替换语义）——组件数据由技能自己写、**不进记录流**，不登记这一行就是"化身界面要等到下一次询问才更新"（ui-live-refresh 票 02 的报障） |

**第三类声明（不是新组件、不是新弹窗）**：`SkillDef.option_descriptions`（zhujun 票 03）——
**选项步每一行的规则解释**，键 = 这一问的选项 id。它是本仓第二条"服务端派生选项行"的入口
（第一条 = 展示武将牌的技能行）：投影在 `SELECT_OPTION` 时按 `query.skill_id` 取这张表，
**当且仅当**本次 `query.options` 里至少一项在表里才加发 `option_details`（每行的
`description` = 这里那一条、`text` **留空**由前端回落到 `options.js:OPTION_LABELS`），
前端判据只读载荷形状（`isDescribedChoiceStep`：无 `option_seats` ∧ 无 `hero_card` ∧
至少一行有非空 `description`）⇒ 落到**既有** `choice` 弹窗外壳、正文复用「展示武将牌」的
`.hero-card-row` 行，**不新增 DOM 形状**。它只影响显示载荷：不进记录流、不参与合法性。

两类**互不替代**：小窗口类只画"一句话 / 一个小值"，无交互、公开，还可以画在**别人的座位**上
（雄乱 / 义绝 / 铁骑画在目标身上）；弹窗类要富数据与交互，且可以是自见信息。

**两类共享同一条纪律：显示组件的数据一律"派生式"（每帧现算、没有清除事件、没有新 delta），
所以它怎么刷新到界面必须在 `projection.PAYLOAD_KEYS` 里登记一格。** 这一格不是可选项：
`tests/test_web.py::test_every_web_payload_key_declares_its_refresh_channel` 拿真会话的
**真载荷**逐键核，新加一个载荷键而没登记刷新通道 ⇒ 红；登记成 `fact` 的键由
`display_fact_values` 逐步骤采样、随 `display_facts` 通道下发，前端按 `scope` / `key`
**通用**写入（零逐字段代码）。

### 3.12 同一时机的激活档 `SkillDef.activation_tier` / `dispatch_tier`（票 91；mo-realm 票 01 合档）

同一时机的"选先后"面按**档**分组（`_dispatch` 的 `tier = min(candidate.tier …)`）。档有**两张
映射**，别混：`:attr:SkillDef.priority_class`（修饰器链序 / 解析序，按载体：武将 0 / 装备 1 /
标记 3 / 牌标签 4 / 遗物 5）与**激活档** `SkillDef.activation_tier`。

**激活档**（mo-realm 票 01，用户 2026-12-15 裁定）= `dispatch_tier` 覆盖，否则
`sgs.effects.activation_tier_of(载体)`：**武将 = 标记 = 牌标签 = 遗物 = 引擎（REALM）> 装备 >
使用牌**——标记 / 牌标签 / 遗物 / 引擎效果与武将技能**同档**，落同一张面、同档内次序归玩家
（§4.16）。合档前标记自成一张面（档 3）的口径作废。

**`dispatch_tier` 今天零声明者**：它只留给"这条定义的载体与它该排的档不是一回事"的场合。票 91
起曾用它把**标记自身效果**（界徐盛 / 徐盛【破军】的归还段、整肃的整军 / 厚俸、鸷烈境）抬进武将档；
合档后那 5 处显式声明空转，2026-12-15 一并清掉（`.scratch/mo-realm` 票 06）。

**标记载体带一次性强制段的两个先例**（合档后它们靠载体默认同档，不再靠覆盖）：
- 破军归还段「当前回合结束时，其获得武将牌上的牌」：牌面写在这个座位自己的回合末 ⇒ 与该座位
  的武将技能段并列；
- 整肃的两条奖励段（zhujun 票 02，`hero.huangfusong.zhengjun_mark` /
  `hero.zhujun.houfeng_mark`）：两枚整肃标记可以同时挂在**同一个人**身上 ⇒ 那个座位在
  `PHASE_DISCARD_END` 上有两条**同座位、同时机、同档、都不可放弃**的强制段 ⇒ 派发环
  （`open_mandatory >= 2`）出那张"选一条发动"的面（**没有 Pass**）；选完一条后重新收集，
  剩下那条是唯一强制段 ⇒ 不问、直接跑（"然后立刻自动发动"）。

判据走真实行为：`tests/test_timing.py` 的
`test_marker_card_tag_and_relic_effects_share_the_hero_tier`（四载体同面 + `priority_class` 未变 +
`dispatch_tier` 覆盖仍优先）。

生命周期是**派生式**的：每帧投影现算，没有"清除事件"、没有新 delta——记录一清，下一次投影里
那个标签就没了。小窗口类的三条"何时不画"闸门：`SELF` 档要求实例真在 `resolve_instances` 里
（失去 / 失效 ⇒ 不画）；`ANY_SEAT` 档由构造器自己从引擎读口判"生效中"（投影侧不做座位判断，也不按"有没有持有者"整档跳过——【断肠】的标签落在击杀者身上、持有者此时已阵亡）；`TABLE` 档拿到的是派发层已解析好的**存活实例**，构造器返回整桌 `{座位: 标签}`，空表 = 一条不画（【激将】）。

### 3.13 步骤可见性 `StepVisibility` / `SkillDef.step_visibility`（ai-view 票 05）

每一步**答案**在公开面上的处置 = 闭集三值：`PUBLIC`（答案公开）/ `HIDDEN`（不公开：排列、
扣置、手牌交到别人手里）/ `CLAIM`（只装**声称值**，真值永不进视图——【蛊惑】的声明牌名）。

- **字段**：`SkillDef.step_visibility`（键 = `FlowStep.key`，即步骤名；**不是步序**）。
  **唯一真源**是 `src/sgs/skills/visibility.py:STEP_VISIBILITY`（技能侧）与
  `:CARD_RESOLUTION_VISIBILITY`（卡牌侧：拆 / 顺的 `pick`、多目标牌的 `target` 模式）；
  唯一的合并点是 `catalog.CATALOG` 字典推导里的 `_with_step_visibility`，族构造器不写它。
- **两道断言**（`tests/test_visibility_table.py`，engine 票档）：`FLOWS` 的每个叶子步骤都必须
  登记；登记的每个键都必须在该技能的某条流水线里存在。派生 / 核对 / 默认值由
  `tools/dump_public_surface.py` 给出（`--missing` / `--check` / `--players N`），**不参与
  运行期**：新增步骤漏登记即红，不静默落默认。
- **键不是文案键**：投影的逐步文案（§4「逐步文案」行）对 `SELECT_CARDS` 恒读 `card`，
  会合并 / 补手写键；可见性表按 `FlowStep.key` **逐步唯一**（例：锋·于禁【节钺】可见性
  `seat` / `give`，文案表 `card` / `choice`）。**不要按文案键反查可见性**。
- **只收 `SkillFlow` 叶子步骤**：手写段机的答案（【蛊惑】的 `target` / `designation` 一类）
  不是 `FlowStep`，不在这张表；票 06 的投影不能把本表当"全部答案的边界"。
- **K1 裁定**（spec §7）：按步骤名登记、不按步序；**不**写进 `SkillFlow`（执行结构与事实面
  结构随不同原因变化，绑死会让每次改动互相牵扯）。

### 3.14 技能等级 `SkillDef.level_min` / `level_max`（bingshi-shi-zhonghui 票 05）

可升级技能的**状态属性**（用户 2026-12-06 裁 Q15 = B）：「可升级技能有个通用属性“等级”，
不同等级效果不同，具体没有通用模板，还是根据每个技能而定」。等级**不是**技能类型、**不是**
失效、**不是**获得；框架只给**声明 / 状态 / 读写口 / 详情显示**四件事，加一条可升级技能要落齐：

| 面 | 落点 | 说明 |
|---|---|---|
| 代码声明 | `src/sgs/skills/catalog.py:SkillDef` | `level_min` / `level_max` 缺省 1/1；`level_max > level_min` 才可升降；`0 <= level_min <= level_max` 是构造期结构判据。缺省 1/1 ⇒ 既有技能零变化 |
| 数据声明 | `src/sgs/data/models.py:HeroSkill` | 同两个字段（缺省 1/1）；加载期与定义**逐值对账**（只对**启用的**武将强制，disabled 不静默错：区间结构对全体都查） |
| 状态 | `src/sgs/state/models.py:Player` | `skill_levels`：全限定技能 id → 当前等级，**缺键 = 1**；每座位一份；武将牌实例 / 获得实例**共用同一个键** |
| 写口 / 读口 | `src/sgs/engine/game.py:upgrade_skill`、`src/sgs/skills/catalog.py:skill_level` | 写口 = `upgrade_skill` / `downgrade_skill`（共用同一道 clamp；边界零变化返回 `False`），成功发公开的 `SkillLevelChangeDelta`；技能回调只认 `host.skill_level` / `host.upgrade_skill` / `host.downgrade_skill`，不直接改 `Player.skill_levels`；**失去技能时等级随实例一起清掉**（失效不清） |
| 变化事实 | `src/sgs/state/deltas.py:SkillLevelChangeDelta` | **公开**事实（同 `skill_gain` / `skill_lose`）；登记 `_DELTA_PAYLOAD_RULES` / `_DELTA_SUBJECT_FIELD` / `ENGINE_LEVEL_FACT_CLASSES` / `tests/test_m5_no_leak.py` |
| 显示 | `tools/sgs_web/projection.py:_skill_entry` + `tools/sgs_web/static/hero-detail.js:detailSkillLifecycle` | 两处清单（详情 / 牌桌技能格）**同源**：只有 `level_max > 1` 才带 `level` / `level_max`；前端把「N级」画在既有 `.skill-life` 徽标位（与「已用 / 未用」「已觉醒 / 未觉醒」同一行），不新增 DOM |

**首个载体 = 势钟会【克昌】**（1/2 级；数据半在票 08、`SkillDef` 半在票 11）。不同等级的
**效果**不进通用模板：克昌自己读 `skill_level(...) >= 2` 分叉（1 级 = 无距离限制，
2 级 = 另加不可响应）。断言 = `tests/test_skill_level.py` 的 12 条。

### 3.15 牌堆顶 / 借来的手牌：**可见**（自见）与**可当手牌使用 / 打出**

用户 2026-12-07 裁 Q1 = A / Q2 = A / Q3 = A：牌堆顶的牌可以**常驻对持有者可见**、并"如手牌般
使用 / 打出"。它是**声明级**能力（不是新原语），判据只有一处：`SkillDef.deck_top`
（`src/sgs/skills/catalog.py`）—— 一个纯函数 `(state, seat) -> (可见张数, 可用张数)`，技能按
**自己的等级**现算，框架取存活实例的最大值并把"可用"夹到"可见"以内。

| 面 | 落点 | 口径 |
|---|---|---|
| 读口 | `src/sgs/effects/actions.py:deck_top_cards` / `:deck_top_playable_cards`；`borrowed_hand_groups` / `:borrowed_hand_cards`（bingshi-shi-lusu 票 02） | **存活实例**判据（失效 / 失去 ⇒ 不可见也不用）；纯读 |
| 消费点 | `_usable_hand`（出牌阶段 / 借刀 / 求桃）与 `_hand_like_sources`（【闪】/ 无懈 / 南蛮 / 万箭 / 决斗 / 借刀的响应窗口）共用的**同一份来源池** | 顺序 = 手牌 → 手牌等价区 → **借来的手牌** → 牌堆顶（由顶到下）；**四条**来源过同一条过滤链 |
| 用掉的搬牌 | `Engine.move_used_card_to_processing`（既有唯一路径） | 牌堆顶：`DECK → PROCESSING`；借来的手牌：`HAND(来源) → PROCESSING`（`owner` = 来源座位、`actor` = 持有者）。两者都**不入手牌**、不改手牌数 / 上限 / 拆顺 / `from_hand` 帧戳，也**不算**"使用 / 打出手牌" |
| 自见视图 | `PlayerView.deck_top` / `PlayerView.borrowed_hand`（`exclude=True`，AI 读点登记为**读**）+ 网页 `players[].deck_top` / `players[].borrowed_hand`（**只给持有者**下发牌面，其余 `null`） | 与「观看牌堆顶」不是一回事：那个是逐次授予、询问结束即失效（`GLOSSARY.md`）；借来的手牌逐来源一条、带 `source` |
| 前端 | `seat-view.js:heroZoneRows`（武将块一行 + 悬停卡面）+ `table.js:renderExtraHand`（**额外手牌区**，与星甘宁【锦帆】的「铃」同一块） | 判据只读载荷：`hand_equivalent` 为真才进额外手牌区 |

**缺省 `None` / `False` ⇒ 读口恒空**，候选 / 视图 / 载荷逐字节不变（47 条金录像不受影响）。
首个载体 = 自制包·锋·司马懿【鹰视】（1/2/3 级：可见 1 / 1 / 2，可用 0 / 1 / 2）。

**借来的手牌**（bingshi-shi-lusu 票 02；用户 2026-12-11 签）是同一族的**第四档**，判据 =
`SkillDef.borrowed_hand`（挂在**附随技能**上；来源座位取 01 的 `SkillInstance.source.source_owner`）：
持有者如手牌般使用 / 打出**来源座位的手牌**，用掉时从来源手牌离场。它**不是手牌**——手牌数 /
上限 / 弃牌阶段 / 拆顺 / `from_hand` 全不变；也用**同一个**额外手牌区（`renderExtraHand`），
只是标签拼成「技能名·来源武将」、点选走同一个 `activateCard`。有效性只随**源头**：源头失效 /
失去 / 到期 / 来源阵亡 ⇒ 池空；持有者自己的座位级「非锁定技失效」不命中附随技能（用户
2026-12-19 裁定，`06` §5.70）。生产 `CATALOG` 在本票里零载体，
首个载体 = 03 的势鲁肃【好施】附随技。

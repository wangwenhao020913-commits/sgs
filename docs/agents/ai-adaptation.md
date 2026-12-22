# AI 适配契约（AI adaptation）

**何时读**：这一票**新增**了询问类型 / 技能形状 / 动作面 / 信息通道，或者要上**新模式**的时候。
本文件是单一真源：两套 checklist 的正文、三张登记表的读法（外加特征 / 权重键空间，§3.4）
都只在这里；`AGENTS.md` 与 `docs/agents/skill-authoring/batch-ticket.md` 各留一行指针，
正文不抄第二份。

判据的来源是 `.scratch/ai-light/spec.md` 的 §4（一次性产物，落地后没人读）；代码侧的机械
断言住 `tests/test_ai_adaptation.py`。本文件是**长期**的那一份。

## 0 · 机械面与非机械面

| 面 | 谁承载 | 判据 |
|---|---|---|
| 能机械判的（键集 / 覆盖 / 引用可解析） | `tests/test_ai_adaptation.py`（§3.1–3.3）；`tests/test_ai_features.py`（§3.4 的键空间 / 锚 / 分块 / 尾部追加） | 漏登、幽灵登记、坏引用都必红 |
| 判不了的（语义是否反转、信息通道变没变） | **票面勾选** + 评审 | 人读，票面写"已做 / 不适用 + 一句理由" |

契约只约束**新进门**，不重评既有 `CATALOG`（§5 的边界）。能进仓门禁的只有代码侧断言：
"记牌守恒量变没变"这类声明写不进断言，就老老实实放票面。

## 1 · 新机制票 checklist

逐条在票面写"已做 / 不适用 + 一句理由"。六条对应六种"AI 被悄悄打废"的方式。

1. **询问面**：新增 `QueryKind` 成员？
   - 有 ⇒ **同一票**交：`_SCORERS` 一个分支 + ≥1 条确定性用例。scorer 可以先保守（常量也行），
     **但不许没有**——今天缺分支的症状是运行期 `KeyError`，不是一条红测试。
   - 复用既有询问 ⇒ 写"复用 X"，并确认**打分语义不反转**。例：拼点若复用 `SELECT_CARDS`，
     "牌面越大越好"与"想输就出小牌"正好相反 ⇒ 必须自带分支，或在票面写明豁免与理由。
   - 机械面：`set(_SCORERS) == set(QueryKind)`。
2. **动作面**：AI 要**自己构造**的候选变了吗？
   - 复合候选（预发动清单 / 转化清单 / 借刀两步 / 指定池 / 座位池）不在 `legal_actions` 里，
     AI 用 `getattr` 自建。query 上再长一个这类字段 ⇒ **登记 AI 读点表**，否则 AI 会静默忽略
     它（没有报错、只是永远走不到新分支）。
   - 纯 `legal_actions` ⇒ 不适用。
   - 已知坑一：`SelectOptionQuery.options` 不被读——非座位选项按 `action.choice` 查
     `_OPTION_VALUES`。新选项文本不登记就落 0 分、与"放弃"打平。
   - 已知坑二：座位步（`seat:` 选项）的敌我估值读的是 **`skill_id`**——`_score_seat_option`
     拿它去查 `_HOSTILE_SEAT_STEPS` / `_STOLEN_CARD_SEAT_STEPS` 两张前缀表。新的座位步技能
     不在那两张表里，就会静默落进"帮盟友"的缺省分支。
3. **语义条目**：`SKILL_VALUES`（`tests/test_heuristic_ai.py` 的三向同步会自动逼）。强制 / 锁定技
   写 `0.0` + 说明；条目说明写清"有无代价 / 读哪些字段"。
4. **覆盖场景**：AI 能合法发动一次（`_COVERAGE_CASES`，由数据派生）。不出询问的锁定 / 强制技
   用构造测试（直接造 query 与候选）。
5. **信息通道**：新增或遮挡了可见区？记牌守恒量（53 / 108 / 160）还成不成立？未知池变大要登记。
   ⚠️ 字段可以 `exclude=True`——`PlayerView` / `PlayerPublic` 上的先例是 `chained` / `hero` /
   `kingdom`，票 27 的 `hero_zone_cards` / `hero_zone_count` 也走这条（张数 / 本人牌面进
   `view`，**不进记录流**）；询问上的先例是 `skill_id` / `preactivation`。它们**不进记录流**，
   所以改动**不一定**触发金录像字节告警。票面因此必须写明"记牌 / 身份推断的输入变没变"，
   别指望金录像替你报警。
   **ai-view 票 12 的 `PlayerView.processing_concealed`** 也走这条：交换 / 扣置进处理区的
   牌 id，`exclude=True`（不进记录流、不进网页载荷），读点表登记为**不读**——处理区仍是
   全量（`view.processing`），本票只让展示层不画扣置牌的面；把扣置牌从定价 / 记牌里摘出去
   是另票的读法变更（那一票要让 `_conserved_card_count` / `_visible_card_faces` 一起动，
   并把 diff 逐条归因）。
   **ai-view 票 06 的 `PlayerView.public_counts` / `public_history`** 是"历史通道"本身：
   聚合计数（发起座位 × 涉及座位 × 机械事实类）+ 最近 K 条公开事件（起因 / 效果编号 /
   **公开载荷**），两者 `exclude=True`（不进记录流、47 条金录像与 60 条基线零字节变化）。
   **票 07 起两格都登记为"读"**：`public_history` 由
   `sgs.agents.identity.behavior_observations` 摊成"行为类 × 先手方"，`public_counts`
   由 `identity.pressure_observations` 读"拿牌 / 弃牌压力"（`move:LOSE` / `move:DISCARD`，
   全局长、补窗口只有 32 条事实时的空白）；两者喂精确联合身份后验
   （`_identity_relation` 的未知座位分支）。聚合里的伤害 / 回复仍**不进**表——`hp_change`
   没有符号，敌意 / 有利分不开；`public_counts` 的其余事实类留给票 08 的 A 族特征。
   **票 08a 落地的口径**：A / C 族只读 `public_history`（逐事件带**起因** ⇒ 能归到效果编号；
   带 `targets` / `actor` ⇒ 能按关系类归口）。`public_counts` 的聚合**没有起因**（归不到
   效果编号）、单位也与逐事件不同（全局长计数 vs 最近 32 条），故它**不进** A / C 两族——
   与票 07 的两张似然表不混表是同一条理由。要进得先把它换算到同一单位，那是 08b 的选择。
   **历史不是全量事件表**：`recent` 恒 ≤ 32 条、计数键空间 = 座位对 × 事实类
   （都与局长无关），投影每询问现算也不会随局变长。**载荷在投影期裁剪**（票 04 的缓冲仍是
   原始事实面）：隐藏牌面 / 牌堆顺序 / 未亮明身份 / 隐藏步骤的答案值 / 扣置牌真值都不进
   视图；其中"隐藏步骤"由**写点**按票 05 的可见性表解析成 `PublicFact.answer_hidden`
   （`sgs.state` 不许深层 import `sgs.skills`，读表住引擎），变化事实的载荷处置则是
   `sgs.state.projection` 里的**闭集登记**（`_DELTA_PAYLOAD_RULES`，未登记即 `KeyError`）。
   记牌守恒量**不受影响**（新字段不喂 `_conserved_card_count` / `_visible_card_faces`）。
   **bingshi-shi-lusu 票 02 的 `PlayerView.borrowed_hand`**（附随技能的持有者能如手牌般使用 /
   打出的**别的座位的手牌**）是这条纪律下的一档**新自见通道**：`exclude=True`、只发给持有者
   （网页 `players[].borrowed_hand` 逐来源一条，其余座位 `null`），读点表登记为**读**。
   与 `deck_top` 的差别只有"未知池"那一半：那几张**不是**来源不知道的牌——持有者看得见它们，
   故它们进 `_visible_card_faces`（未知池变小）；但它们**仍按来源座位的 `hand_count`** 计入
   守恒量（不进 `_conserved_card_count` 的求和口径，否则重复计）。评审这一格问的是
   "未知池的输入变没变"：**变的就是 `_visible_card_faces` 这一处**；没有载体的对局恒空
   （生产 `CATALOG` 零载体，金录像 / 决策 diff 都应为空）。
   **ai-v18 票 01 的 `PlayerView.variant`**（建局变体 = `rule_config.pve.variant` 的投影）是这条
   纪律下的又一处新读点：`exclude=True`（不进记录流，47 条冻结 + 60 条基线逐字节不变）、不进网页
   载荷（没有展示读取方）、登记为**读**——它是**斗地主修正表**唯一的开闸读点（只有 `"doudizhu"`
   才算『共用修正 + 身份修正』）。**记牌 / 身份推断的输入没变**：变体不进 `_visible_card_faces`、
   不进守恒量、也不参与 `_identity_relation`（身份仍读 `PlayerPublic.identity`，**不按人数推断**）。
   同一票把 `PlayerView.turn_seat` 那一行从"不读"翻成"读"：斗地主修正特征读它算行动顺序
   （`features._correction_ring`）；零修正时 v16 一个数都不动。
6. **回归**：≥1 条"不犯已知的蠢"用例进 `tests/test_ai_cases.py`；本票进决策 diff 批，diff 非空
   逐条解释（"为什么改对了"比"改了"重要）。

**bingshi-shi-lusu 票 03 的落点**（势鲁肃·两条新技能）：信息通道 = **借来的手牌**
（§1.5 上一段已登记的 `PlayerView.borrowed_hand`；本票是首个真实载体，`_visible_card_faces`
与守恒量口径照 02）。两条技能的 AI 落点：①【好施】登记常量 `SKILL_VALUES`（正分）；它的
座位步**不进** `_HOSTILE_SEAT_STEPS`（牌面是给盟友借牌的通行证，默认身份关系选盟友；
`tests/test_ai_cases.py` 有一条"不送给已明敌人"的回归）；附随技能**不**进两张价值表
（价值归主技能）。②【缔盟】同样登记常量档；两个选项 id `dimeng:draw = 1.2` /
`dimeng:discard = -0.5` 进 `_OPTION_VALUES`（选项 1 是主要收益，选项 2 只在选项 1 置灰时
被迫选）；`_COVERAGE_CASES` 有"两次座位清单填得完并过校验器"的确定性场景。

## 2 · 新模式票 checklist

比"换一副牌"更深的规则变化（队伍 / 胜负条件 / 回合结构变了）走这一套：**第 0 问** + 五条。

**第 0 问 · `Mode` 显式化**：新值加在 `src/sgs/data/identities.py` 的 `Mode` 上；要不要加
`RuleConfig` 字段？加了就是 header 三键变更 + 60 条金录像 / 47 条冻结录像全红——**这笔账在
模式票里先裁**，不留给实现者临场。值域靠座位数切分干净才不加字段（现有的两个模式都是）。

1. **关系**：AI 从哪个字段认敌友？队伍公开 ⇒ 退化成 0/1，隐藏 ⇒ 走身份概率档；投影里怎么可见。
   登记 `MODE_SITES[mode]["relation"]`。
2. **胜负**：`Victory.side` 现在的值域要扩成什么、终局条件是什么、AI 要不要读"我方已败"。
   登记 `MODE_SITES[mode]["victory"]`——尽量落成 `sgs/engine/victory.py` 里的**纯函数**
   （可单测、可审计）。
3. **信息通道**：新增 / 遮挡哪些可见区；记牌守恒量还成不成立；身份 / 队伍可见性怎么裁。
   身份在投影期就该抹掉（见 `_visible_identity`）：让"不泄露"是结构事实，不是约定。
4. **读点够不够**：`PlayerView` 缺什么 ⇒ **先改协议（另票）**，不许在 AI 里按 `getattr` 猜。
5. **步骤表 / 回合结构**：`build_steps(mode)` 该分叉哪些帧、先手怎么定、有没有共享池。
   登记 `MODE_SITES[mode]["steps"]`。
6. **回归**：≥32 局专属种子批，四判据与 `test_all_ai_games` 相同（跑完 / 终局与身份胜负一致 /
   零非法应答 / 可回放）+ ≥1 条关系用例。

机械面：`set(MODE_SITES) == set(Mode)`，四格齐全，实现站点能 `importlib` 解析到可调用者。

## 3 · 登记表与键空间（三张登记表 + 特征 / 权重）

### 3.1 选路表 `_SCORERS`（`src/sgs/agents/heuristic.py`）

键 = `QueryKind` 成员，值 = `scorer(query, action) -> float`。断言：键集**恰等于** `QueryKind`；
合成反例：删一条分支 / 注入一个不存在的 kind 都必须变红。新增询问类型 ⇒ 同一票加分支。

### 3.2 AI 读点表 `_AI_READ_POINTS`（同文件）

按类分桶：`PlayerView` / `PlayerPublic` / `Query`（九类询问的**公共面**：`_QueryBase` 的字段与
各自声明的 `kind`）/ 各询问子类（**只**收自有字段）。值是 `(读?, 一句理由)`。

- 枚举的是 **`model_fields`**：漏登一个字段必红；登记协议里没有的字段（幽灵）必红；同一字段
  两处重复登记必红；理由留空必红。
- `exclude=True` 的派生面同样要登记——它们不进记录流、但**进询问**，AI 读不读是必须做的一次裁定。
  测试另有一条覆盖元断言专门盯这一点。
- 「读 / 不读」是**人工评审面**：机械断言只保证"漏登即红"，挡不住刻意写假的条目。理由里写
  **读它的那一处行为**（函数 / 表 / 分支，行号会漂移不必写），评审才复核得动。
- 最容易写错的方向是"其实读了、登记成不读"：鸭子读法 `getattr(query, "xxx")` 在字段名上不留
  痕，源码扫描也扫不全（同名字段跨类复用还会假红），所以机械面到"漏登即红"为止。写"不读"前
  先打开读取方（`CODING_STANDARDS.md` 第 1 条）——本表就漏过一次
  `SelectOptionQuery.skill_id`（座位步的敌我估值靠它查前缀表）。
- 新字段进来时：在**它所属的桶**里加一行。跨九类同义的字段（如 `kind`）放共用桶，别抄九遍。
- **技能语义表的条目说明**（`SKILL_VALUES` 的第二列）：**新增 / 改动**条目时必须写清两件事
  （票 22，spec §6.5）——这条技能的发动**有没有代价**（翻面 / 弃牌 / 扣光手牌 / 限定次数…），
  以及打分器**读了哪些字段**（`view` 的哪一项、`action.picks` 之类）。**常量条目也要写
  "免费 / 无条件"**：保持常量是**裁定过的结果**，不是没看。存量 71 条 `_constant` 的逐行
  盘点（值 / 触发点 / 代价 / 条件 / 频率 / 判定）在 spec 附录 A，属**实现期一次性产物**
  （工单目录不入库、也不进 `tests/run_all.sh`）——机械面仍只有三向同步与"新增技能必须入表"
  的正向检查；本条是**评审面**，看的是新条目的那一句话，不重评既有 71 条。

现状里几处"不读"值得知道（这几处是有意为之，不是漏登记）：`RespondQuery` 的 `required` /
`window_frame`（候选里只有合法牌；嵌套靠处理区顶牌是无懈来判，不读层号）、
`SkillActivationQuery` 的三个冻结报文（生产者恒给 `0 / 0 / ()`）；ai-neural-pilot 01a 的
`PlayerPublic.gender` 与 `PlayerView.self_card_use_counts` 是研究试点字段，也登记为**不读**
——现有 v16 启发式不读（视角性别 / 当前行动座位的原始 per-key 计数），研究侧另行读取，
不进记牌 / 身份推断的输入。
反方向的先例是 `RespondQuery` 的 `cause` / `target`：D1 无懈目标化（票 18）起它们进打分，
写成"不读"就把那条规则藏起来了——评审时对照读取方。另一条同类先例是 `deck_count` /
`discard`：C1 记牌 P(闪)（票 20）起两者进 `_score_attack` 的守恒量 / 未知池计算，登记已从
"不读"翻成"读"，理由点名读它的那几个辅助（`_conserved_card_count` / `_visible_card_faces` /
`_verified_deck_profile` / `_dodge_probability`），不是只说"记牌读了"。**票 23（C2）把同一条
登记再往前推一格**：读点一个没加，但**读法**变了——未知牌不再一律按 1.0，改为未知池里一张牌
的期望牌价（`_unknown_card_expectation`）；P(【桃】)、P(【无懈可击】) 两条新概率与 P(【闪】)
共用 `_has_card_probability`（C1 的三段乘除收成一处）。评审这一档时对着
`docs/agents/ai-versions.md` 的 `ai-v7` 口径说明读那几条**收窄**（只数目标本人 / 逐座位独立
超几何 / 多目标与延时锦囊不打折），别只看"它还读 `deck_count`"。票 27 补的两个读取面是
同一类的**后续**：`PlayerPublic.hero_zone_count` 进 `_conserved_card_count`（守恒量完整）、
`PlayerView.hero_zone_cards` 进 `_visible_card_faces`（已出现的牌）；两条登记同为"读"。
**星甘宁票 01 起后一条的输入变了**（Q5A / Q7=B，用户 2026-12-07 裁）：声明了
`SkillDef.hand_equivalent_zone` 的区（今天的唯一实例 = 星甘宁【锦帆】的「铃」）牌面对**所有人**
公开 ⇒ 这些牌进 `_visible_card_faces` 的"已出现"一档、**离开未知池**（未知池因此变小）；**其余**
武将牌区仍只给宿主，`PlacementDecl.visibility` 仍不读（界陆逊【谦逊】的区在数据里写着 `public`
也不开口）。评审这一格问的是"未知池的输入变没变"：**变的就是 `_visible_card_faces` 这一处**，
守恒量的求和口径（`hero_zone_count`）没变。评审仍应问"守恒量 / 未知池的输入变没变"，不能只看
金录像（字段 `exclude=True`，不触发字节告警）。**W7 的护甲**是同一条纪律下的第三处：`PlayerPublic.armor`
（`exclude=True`，画在座位卡的血条上）进 `_lethal_to` 的斩杀判据（`hp + armor` 才是一条命
的全部厚度），登记为"读"；但 `_wounded` 仍只看 `hp < hp_max`——**两条判据刻意分开**，
评审时别把"读护甲"误读成"护甲影响是否已受伤"（那会污染【定品】类目标池）。

**第三类先例：读法变了、读写档没变**——`PlayerPublic.identity`。I1 身份保守档（票 21）把
"已明敌人 ⇒ 1、其余 ⇒ 0"换成配比字面表的均匀后验 `(P(敌), P(友))`（`_identity_relation`），
登记仍是"读"。评审时不能只核"它还在读"，要对着**读法**复核：这个字段现在经
`_identity_relation` 影响伤害目标 / 座位步 / 连环 / 火攻 / 无懈 / 濒死救援，理由里写的
"算不出就退回 (0, 0)"必须真的能在读取方找到（`_unknown_identity_remainder` 的 fail-closed）。
同类改法（把 0/1 换成权重）评审口径相同：**先问"这一档的幅度从哪来"**，再问读没读。

另一处同类**翻档**是 `PlayerPublic.flipped`（票 22）：原先登记"不读"（翻面只决定跳过回合），
S1 起【据守】要判"这一次翻面是翻回正面（不跳回合、三张纯赚）还是跳过下个回合（1 体力时
贵过收益）"，登记翻成"读"，理由点名 `_score_jushou`。评审问的是"翻面的两个方向是不是都被
分值区分开了"，而不是只看字段名还在不在表里。**这一格今天只能靠构造询问核**：引擎里唯一的
翻面来源就是据守自己，而背面朝上的角色在回合开始前必被翻回正面并跳过整个回合（`Player.flipped`
的读点两处即回合环与这个打分器）——"已翻面"分支是留给第二个翻面来源的**防御性分支**，
不宣称真实对局会走到。

**第四类先例：档不变、取值从常量变成局面函数**——`_HOSTILITY` 的**内奸行**（票 32）。
表里其余五行（30 格）都是静态关系常量（友 / 中立 / 敌取三值），内奸这一行改成**按局面
现算的标量** `H`：存活力量均衡 `(E[主公侧] − E[反贼侧]) / D` 加一条护主护栏
（`E[反贼侧] > 0` 时 `H(→主公) = min(H, 0)`），再由 `(max(H, 0), max(−H, 0))` 适配回
`(P敌, P友)`——**返回值契约、读点、14 个调用点一字未改**，变的是"这一格的幅度从哪来"。
读它的那一处单独记住：
`_identity_relation` 的 `mine == _RENEGADE` 分支**不查表**，走 `_renegade_hostility`
（亮明档）与 `_renegade_unknown_relation`（未知座位 = 该行对剩余多重集的期望）；其余五个
观察者仍查 `_HOSTILITY`。评审这一档时**不能只核"表里那格还是中立 / 敌"**——表里的内奸行
现在只剩"这五格曾经是什么"的历史与 `_enemy_identities` / `_ally_identities` 的派生视图，
真正的取值要看公式与票面那张 4 / 5 / 6 / 7 / 8 人数值表；另外三件必须一起核：**D 的分母
是"存活座位数 − 1"**、`E[侧]` 的两半（已亮明存活人数 + 剩余多重集份数）都在、以及
"只剩主公 ⇒ +1" 是 **D = 1、E[反贼] = 0 算出来的**、不是特例分支。同类改法的评审口径：
**先问"这一格还是常量吗、不是的话它的输入是哪几个公开量"**，再问读没读。

### 3.3 `Mode` 表 `MODE_SITES`（`src/sgs/data/identities.py`）

键 = `Mode`，值 = 固定四格 `relation` / `victory` / `steps` / `projection`（顺序见
`MODE_SITE_SLOTS`），每格是 `ModeSite(refs, reason)`。四格各回答一件事，新增模式的票在**写票
时**就要裁（不要留给实现者临场）：

| 格子 | 回答什么 |
|---|---|
| `relation` | AI 从哪个字段认敌友：队伍公开 ⇒ 退化成 0/1，隐藏 ⇒ 走身份概率档 |
| `victory` | 终局怎么判、`Victory.side` 的值域要扩成什么 |
| `steps` | `FrameKind` 帧的步骤序列怎么装配（`build_steps(mode)` 分叉哪几帧） |
| `projection` | 身份 / 队伍在参与者视角里怎么可见（该抹掉的在投影期就抹掉） |

- **引用是字符串**（`"模块路径:属性路径"`，如 `"sgs.engine.steps:build_steps"`）：`data` 不
  反向依赖 `engine` / `agents`，直接 import 会造出模块级环。解析留给审计。
- 断言：每个模式都在表里、四格齐全、每个 `ref` 都能 `importlib` 解析到**可调用者**、
  每一格都有理由。
- **解析只证明"指得到"，不证明"引擎真的走它"**——那一条是评审面（`CODING_STANDARDS.md`
  第 1 条：落点要连读取方一起看）。现有的几处都由产品调用点驱动：`Engine.__init__` 调
  `build_steps`、`project` 调 `_visible_identity`、`Engine._solve_identity` 调
  `solve_identity_outcome`、`Engine.check_game_end` 自己就是无身份局的终局分支。新加一格
  时同样把调用方核一遍，别只核"能解析"。
- 「不适用」= `refs=()` + 一句理由。例：无身份局没有身份 ⇒ 关系与投影两格不适用；但**胜负与
  步骤表照样要指到实现**（总得有人判终局、装配步骤表）。
- 已知形状不齐：无身份局的胜负规则内联在 `Engine.check_game_end` 的 else 分支，没有独立纯
  求解器。新模式别再照抄这个形状——落成 `victory.py` 的纯函数，`tests/test_ai_adaptation.py`
  的解析断言就核得住。

**现状三行**（每格一句理由；`refs` 的字符串真源在 `src/sgs/data/identities.py`）：

| 模式 | `relation` | `victory` | `steps` | `projection` |
|---|---|---|---|---|
| `NO_IDENTITY` | 不适用：不发放身份 ⇒ 没有队伍可认 | `Engine.check_game_end` 的 else 支（存活数 ≤ 1，没有独立求解器） | `DEATH_STEPS`（不亮身份、不求身份胜负） | 不适用：没有身份，投影无需派生 |
| `IDENTITY` | `_identity_relation`：已明身份从配比表减掉，存活未知座位按人头均分得 `(P敌, P友)`（I1 保守档，只作权重） | `solve_identity_outcome`（纯函数） | `IDENTITY_DEATH_STEPS`（亮身份 → 记死亡事实 → 检测终局） | `_visible_identity`：投影期抹成 `None` |
| `PVE` | `_identity_relation`：**PvE 开局全部身份公开** ⇒ 读到的是**确定**的友 / 敌（`ALLY → (0, 1)` / `ENEMY → (1, 0)`），**不走概率档**；读点仍是同一个字段，不新增读点；含 `doudizhu` 变体：农民 = 友（`ALLY`）、地主 = 敌（`ENEMY`），读到的是同一对确定的友 / 敌 | `solve_pve_outcome`：四类逐场条件（全歼 / 存活 N 轮 / N 轮内全歼 / 击败 Boss）× 胜 / 败，两侧只判 `ally` / `enemy`；含 `doudizhu` 变体：`variant == "doudizhu"` 时转调 `solve_doudizhu_outcome`（地主全灭 ⇒ 农民胜、同批地主先死优先；两农民全灭 ⇒ 地主胜；`principal` 阵亡判负不适用） | `DEATH_STEPS`：与无身份局同表（PvE 不亮身份、不奖惩、没有主公死亡锚点）；含 `doudizhu` 变体仍走同一张表（步骤表不因变体多一档） | 不适用新实现：开局全部 `identity_visible`，现有投影已认这个字段 ⇒ 投影层零改动；含 `doudizhu` 变体仍只发 `ally` / `enemy` 两个身份值（民 / 主是显示层映射，不是投影派生） |

- **PvE 那两格的「不适用」是裁过的**：`relation` 不是"没有关系"，而是**关系已公开**——读的
  仍是身份局那条 `_identity_relation`，只是永远命中"已亮明 ⇒ 0 / 1"那一档，概率档在 PvE
  结构上不可达；`projection` 不是"不用投影"，而是**不需要新的抹除规则**（全公开 ⇒
  `_visible_identity` 原样放行）。
- **模式账见 `06` §M7**（`Mode.PVE` 成为第三种模式 / `mode` 显式化 / header v3 / 人数不是模式
  判据四条裁定的里程碑记录）；四格的实现站点与理由和 `tests/test_ai_adaptation.py` 同源。

### 3.4 特征表与权重表（`sgs.agents.features` / `sgs.agents.weights`，`ai-view` 票 08a）

线性模型的**特征键空间**与**先验中心**（spec §2.7）。`ai-view` 08a 落地时它还不是读点：
B 族的接线与数值是 08b；`ai-train` 票 08a 起 `respond` 另读 `features.bucket` 的询问级桶
token（**只**这一项，不做 A / C 提取），桶化发生在权重键上（`b|<项名>@<token>`），特征帧
本身一个字节不变。

| 族 | 键 | 值 |
|---|---|---|
| **B**（局面轴） | `b|<项名>`（项名 = `Score.add` 的项名，一字不改） | 既有打分器在 `Score.tracing()` 下交出的**那一项分数** |
| **C**（交互） | `c|<事实类>|<关系类>` | 公开事实 × 关系类的**计数**（机械展开） |
| **A**（事件轴） | `a|<技能>|<触发点>|<序>|<事实类>|<关系类>` | 效果编号 × 载荷类别 × 关系类的**计数** |

- **关系类恒 5 值**（`weights.RELATION_CLASSES`）：自己 / 已明盟友 / 未知 / 已明敌人 / 主公。
  判据走 `_identity_relation`（**打分用的同一个函数**），故"关系类"与"敌我权重"不会说两套话；
  已亮明但敌对值为中立（内奸行的连续 H）归 `unknown`——**不加第六档**。
- **B 族不许另算**：值只从既有打分器的 trace 来（`features.b_family`），距离 / 斩杀 / 记牌
  一项都不重写。机械面 = `tests/test_source_discipline.py` 第十节（函数闭集 + 局面量黑名单）。
- **分块**（Q10）：`SHARED_B`（B 族，跨模式共享）+ 每个 `Mode` 一块 A / C
  （`NO_IDENTITY_AC` / `IDENTITY_AC` / `PVE_AC`）。`set(MODE_BLOCKS) == set(Mode)` 由
  `tests/test_ai_features.py` 钉住——**新模式票必须同票给出自己的 A / C 块**。
- **锚 = 手写值**（先验中心，不是"下限 + 叠加"）：B = 1.0（既有系数已烘进项值）、C = 既有
  关系系数、A = `SKILL_VALUES` 里那条技能的手写值（**常量档才有**；形状档 / 未登记的技能
  ⇒ `weights.unregistered_anchor()` = 常量档的**众数**，今天 2.0）。**0 样本的键读 `anchor`，
  不是 0**——新武将上线时 AI 对最新那条技能仍有意见（读到 0 = "恰好对最新那条技能没有任何
  意见"，正是 08b 票面点名的症状）。08b 的拟合只写"拟合值"那一层：`WeightTable.fit`
  **只许尾部追加**。
- **A / C 是局面项**：只读 `query.view`，同一询问的全部候选上逐键相同 ⇒ 加进总分不改变
  argmax。**现场打分**（08b 起接线、`ai-train` 08a 起带桶）=
  `src/sgs/agents/heuristic.py:_weighted_candidate_score` 的 `Σ 项值 × b_weight_cached(b|项名[@桶])`；
  `features.candidate_score` 是同一算式的模块侧写法（权重全在锚上时逐 float 等于原 `Score`——
  parity 尺子仍是它，别把它当成"现场就是这份分"）。
- **项名是地址，只许尾部追加**：A 族锚从 `SKILL_VALUES` 派生（形状档 / 未登记落
  `src/sgs/agents/weights.py:unregistered_anchor`），B 族的行住
  `src/sgs/agents/weights_data.py:SHARED_B_ROWS`，**按名字寻址**。新增项名自动扩键（下一条），
  但**改名 / 删除既有项名 = 静默丢拟合**——旧行读不到就回落 `B_ANCHOR`，没有报错、没有红灯，
  只有决策 diff 看得见。`weights_data.py` 是 `tools/sgs_train/fit.py` 生成的文件，**不许手改**：
  重拟合 = 新 `ai-vN` tag + `ai-versions.md` §6 台账行 + 人签。
- **新增内容的自动面**：新 `Score.add` 项名 ⇒ 自动多一个 B 键（锚 1.0）；新 delta / 动作类
  必须先登记 `sgs.state.ENGINE_LEVEL_FACT_CLASSES`（现有纪律）⇒ 自动进 C 的键空间；新技能的
  效果编号由 `Cause` 声明派生 ⇒ A 键自动成立。**都不需要回来补表**，这也是锚"从键派生"的
  理由。
- **改 hook 时机 = 该技能的 A 行地址失效**：A 族键 `a|<技能>|<触发点>|<序>|<事实类>|<关系类>`
  含触发点。改了既有技能的 hook 时机，旧行就读不到（死键），**没有报错、parity 也不报警**
  （`SKILL_VALUES` / B 行照旧）⇒ 拟合静默丢失。改时机前先查该技能在
  `src/sgs/agents/weights_data.py` 的 A 行：重寻址到新触发点（例：`bd87fcb6` 把 7 条
  `a|hero.maliang.zishu|…` 从 `TURN_END` / `TURN_START` 移到 `PHASE_FINISH_END` /
  `TURN_AFTER_END`），或重拟合开新 `ai-vN`；两者都要在 `docs/agents/ai-versions.md` 记账。
  当前主树在 `ai-v16` 之后就有这样一笔未命名重寻址，**不是新拟合**。

**第四张表：斗地主修正表**（`ai-v18` 票 01 / ADR-047）：另一张表、另一套键，**只在
`variant == "doudizhu"` 且表非零时**才进候选分。

| 项 | 值 |
|---|---|
| 键 | `ddz|<块>|<特征名>`；块 ∈ `shared` / `lord` / `farmer`（`weights.CORRECTION_BLOCKS`） |
| 表 | `weights.DOUDIZHU_CORRECTION`，行住 `weights_data.py:DOUDIZHU_ROWS`；**锚 = 0、初始全零** |
| 盒子 | `weights.CORRECTION_BOX`（±8 分）：**单块**与**同一特征的合成权重**（`shared` + 身份块）都要守；由 `CorrectionTable` 构造期校验 ⇒ **拟合写回与版本加载都挡** |
| 读口 | `weights.correction_weight_cached(特征, 身份块)` = `共用块 + 身份块`；`has_correction()` 判"有没有非零行" |
| 特征 | `features.doudizhu_features(query, action)` 六组（`g1` 地主 / `g2` 农民 / `g3` 模式选择 / `g4` 出牌动作语义 / `g5` 无懈最后一张 / `g6` 出闪成本；后三组 = `ai-v18-pilot2` 票 01，键表与 0/1 单位冻结在 spec §3.1）；`features.doudizhu_correction(…, weight_policy=…)` 加权求和 |
| 合并 | 候选分 = **v16 原分 + 共用修正 + 身份修正**（`heuristic._doudizhu_corrections`；零修正返回 `None`，一次加法都不做） |
| 范围 | 只对 `view.variant == "doudizhu"` 生效；身份块按 `PlayerPublic.identity` 取（地主 `ENEMY` / 农民 `ALLY`） |
| 冻结 | `versions.load_version` 把同一份 `weights_data.py` 的 `DOUDIZHU_ROWS` 一起冻（`local_policy(correction_rows=…)`）；**旧版本没有它 ⇒ 显式空表**（零修正，不读主树）。**权重读口必须传版本局部代理**（`doudizhu_correction(..., weight_policy=weight_policy)`）——传缺省就是读主树那张表 |
| 开关 | `weights.CORRECTION_GROUP_SWITCHES`（六组各一个，默认全开）；关掉 = 该组特征**一条都不产出** |

- 它**不是** B / C / A 三族的第四族：`weights.family("ddz|…")` 照旧 fail-closed，`weight()`
  也读不到它——两张表的键空间不混。
- **可见信息纪律**：新特征只读 `query.view`（含 `variant`）与询问自带的面（候选的 `card` /
  `targets` / `picks`、`query.slots` 的**可见**牌面）；他人的手牌牌面、牌堆顺序、**暗牌槽位
  编号**都不读——暗牌槽位按**张数**合并，同一数量的组合拿到**同一份**特征。`g4` 读**动作的
  原始 `targets`**（含自己，判【铁索连环】的横置 / 重置）；`g5` 沿用 `_nullify_declares`
  （`cause` / `target` / `processing` 与公开关系）；`g6` 读自己的手牌 / 可见来源与装备提供者
  的**封闭集**（【八卦阵】/【八阵】）——没有新读点，全部住已登记的「读」字格里。
- **斩杀只认伤害牌**：`_correction_kills` 先过 `heuristic._damage_card`（杀族 / 决斗 / 南蛮 /
  万箭），非伤害牌（拆 / 顺 / 铁索 / 乐）一律不算——`_lethal_to` 的伤害模型对它们也会回 1 点，
  漏一道闸就是大面积误判（2026-12-19 验收：5,722 个斩杀标记里 3,568 个错）。
- **行动顺序从地主起算**：先行动农民 = 地主之后圈里的第一个农民。拿 `turn_seat` 当锚是错的
  （出牌阶段它恒是自己 ⇒ 那条特征恒为 1）。
- **应答候选集只有一个入口**：`heuristic._candidates(query)`（`legal_actions` + 预发动 / 转化 /
  不枚举档的复合候选）。工具与验收脚本读同一份——只数 `legal_actions` 会漏掉飞扬那类复合
  发动动作（2026-12-19 验收点名）。
- **不许借它改身份局 / 普通 PvE**：变体不是斗地主 ⇒ 一条特征都不产出；零修正 / 组全关 / 表
  全零 ⇒ `respond` 的分数与抽签流**逐 float** 等于 v16（`tests/test_doudizhu.py` 第 10 节的
  保护用例）。

## 4 · 维护责任表

| 变化 | 谁改 | 怎么逼出来 |
|---|---|---|
| 新增 `QueryKind` 成员 | 规则工程票的作者（**同票**） | `set(_SCORERS) == set(QueryKind)` 红 |
| 新增 / 改动 `PlayerView` / `PlayerPublic` / 询问字段 | 改协议的票加字段；AI 票写"读不读" | 读点表漏登即红 |
| 新增 `Mode` 成员 | 新模式票的作者（写票时先裁） | 两张表一起红：`set(MODE_SITES) == set(Mode)`，以及 `set(weights.MODE_BLOCKS) == set(Mode)`——新模式必须**同票**给出自己的 A / C 权重块（§3.4），不许静默借用身份局那一块 |
| 实现站点改名 / 搬家 | 动站点的那张票 | `importlib` 解析失败 = 红 |
| 新技能 / 新装备 | 一将一票的作者 | `tests/test_heuristic_ai.py` 的三向同步 |
| 新选项文本 / 新的靶向座位步 | 技能票的作者 | **无**机械面（`_OPTION_VALUES` / `_HOSTILE_SEAT_STEPS` 一类分组表），靠 §1 第 2–3 条与评审 |
| 新 `Score.add` 项名 / 新 delta 或动作类 / 新技能效果编号 | 加它的那张票（**通常不用改**） | 键空间自动扩（§3.4）：B 键随项名、C 键随 `ENGINE_LEVEL_FACT_CLASSES`、A 键随 `Cause` 的声明派生；锚从键派生，不必回来补表。**人工挑选的交互项**永远不加（C 族是机械展开） |
| **改 / 删既有 `Score.add` 项名**（含重排：项名 = 冻结权重的地址） | 动那条打分器的票 | **无**机械面：`weights_data.py` 的旧行读不到就静默回落 `B_ANCHOR`（§3.4），只有决策 diff 与评审看得见 |
| **池按已选收缩**的座位步（`pool(chosen)` 会变窄，如【除疠】的势力互异） | 技能票的作者 | 登记进 `src/sgs/agents/heuristic.py:_DYNAMIC_POOL_SEAT_STEPS`（键 = 步骤键）；`tests/test_ai_adaptation.py::test_every_dynamic_pool_seat_step_is_a_real_contracting_step` 逐键核"是真步骤 + 池真的随已选收窄"。**不登记**的症状不是红，而是"技能发动了、什么都没发生"（AI 交一条服务端铺不出来的集合，引擎按前缀池复核后整步取消） |

## 5 · 边界（不做什么）

- **不重评既有 `CATALOG`**：契约只管新进门；123 条既有技能的语义不因为这张表而"重新登记一遍"。
- **`Victory.side` 三值不补课**：值域怎么扩由新模式票裁，不在这里先钉。
- **武将牌上的牌已补进 `view`（票 27）**：张数公开（`PlayerPublic.hero_zone_count`）、牌面给
  **宿主 ∨ 声明了 `hand_equivalent_zone` 的公开区**（`PlayerView.hero_zone_cards`；星甘宁票 01 的
  Q5A / Q7=B 把「铃」开口，其余区仍只给宿主、`PlacementDecl.visibility` 仍不读），两者
  `exclude=True`、不进记录流；记牌读它们。这条不再是"已知近似"——真再加一个移出可数区域的区时，
  守恒量 / 未知池要同票回答，别留静默缺口。
- **不塞进 `docs/agents/skill-authoring.md`**：那份被"六问 + 硬停判据表 + 一将一票"绑着，且只覆盖
  武将技能，新模式无处安放。两边的交叉点只有指针（`batch-ticket.md` 的「AI 打分登记」+ 本节）。
- **不加"`SKILL_VALUES` 条目必须非零"**：不可机械判，还会误杀 0.0 的觉醒技先例。
- **技能外观组件不进读点表（shan-baozuoci 票 05）**：`SkillDef.appearance`（闭集 `AppearanceKind`，
  本轮只有 `AVATAR`）是**技能级声明**，接入层按它派生的两份载荷都是**纯显示**——
  技能按钮上的 `appearance`（只读面）与化身询问带的 `appearance`（发动面）。
  询问侧**一个协议字段都没加**：化身①/② 仍是 `SELECT_OPTION`，候选仍是 `legal_actions`，
  AI 照旧只看候选；`SkillDef` 不进记录流、网页载荷不进协议模型 ⇒ `_AI_READ_POINTS` 与
  `_SCORERS` 都不需要新行（漏登即红的那两条机械面都没被触发）。
  **记牌 / 身份推断的输入没变**：载荷里没有牌面，只有"哪几张武将牌在谁的化身库里"——
  那是本人已知的事实。**非持有者拿不到它**：`projection._mask_private_ask` 把这条询问的
  **内容整份**抹掉（`appearance` / `option_details` / `option_texts` / `options` /
  `legal_actions` / `candidate_index` / `virtual_index` / `prompt_display`——选项 id 本身
  就点名了化身牌），只留"谁在被问、什么时机"的框；断言在
  `tests/test_m5_no_leak.py::test_the_avatar_appearance_payload_has_a_no_leak_case`。
  以后给第二档（博图 / 渐营的"花色小窗"）**再加**读点前先问一遍：那份数据是不是牌面。

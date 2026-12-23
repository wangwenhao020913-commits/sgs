# 代码构造：这条技能落成哪种形状（Shapes）

先跑 `.venv/bin/python tools/dump_catalog.py` 看库里已有的形状指纹，再用
`tools/similar_skills.py` 找最像的现成技能。**选形状 = 选样板**，不是选风格。

## 1. 五种原语（不许自创第六种）

| 原语 | 定义在哪 | 干什么 | 什么时候选它 |
|---|---|---|---|
| **钩子** | `src/sgs/skills/catalog.py:Hook` | 在某个**时机**被叫醒（可问"是否发动"） | 牌面写「当…时 / 当…后」 |
| **接缝** | `src/sgs/skills/catalog.py:SeamKind` | 时机枚举里**没有**的节点（杀被抵消、装备被弃） | 牌面写「…被【闪】抵消时」「当…被弃置时」 |
| **修饰器** | `src/sgs/effects/modifiers.py:Modifier` | 改**一个值**（距离 / 次数 / 张数 / 上限 / 目标池） | 牌面写「+1 / 无限制 / 不能成为目标 / 手牌上限等于…」 |
| **流水线步骤** | `src/sgs/skills/flow.py:SkillFlow` | 一次发动里的**多步交互** | 牌面写「你可以…，然后…」且要玩家选牌/选人/选一项 |
| **提供者** | `src/sgs/skills/lord_request.py:PROVIDERS` | "我需要一张 B"时让别人（或自己）先付一张再决定算不算数 | 牌面写「令其他…角色打出一张…」，或「需要牌时你可以扣置一张手牌当它」 |

提供者的**接线面**是一组固定的"需要牌"窗口（引擎里各有一条 `ActivateSkill` 分支，六扇：
【闪】、南蛮 / 万箭 / 决斗（打出）、借刀（使用）、濒死求【桃】、无懈的收集式窗口）。
`start_provider(..., required=…)` 由**窗口**声明"这扇窗口要一张什么牌"，提供者据此收窄
声明范围（**不**从外层帧的牌反推：濒死帧没有牌、无懈帧上是那张锦囊、借刀帧上是借刀本身）。
产物**交给窗口**由它消费（使用 / 打出 / `recover_from_peach` / 对 Bn 使用 / 先声明赢家才
使用）。只有"别人已经付过一张"的主公技式提供者不交产物：`satisfied` 为真而没有产物时，
【闪】/ 南蛮 / 万箭 / 决斗记一次成功即可，而求桃 / 借刀 / 无懈的"需要"**就是窗口要交付的
那张牌**，没有产物按"这次响应没发生"处理（求桃记放弃、借刀落回真牌窗口、无懈不记声明）。

四种"进入游戏"的方式（与上表正交，别混）：

| 方式 | 判据（看牌面怎么写） | 样板（`tools/similar_skills.py` 可反查） |
|---|---|---|
| **自动预发动** | 「当…时/后，你可以…」——**触发时自动问**一次 | 【贯石斧】`equip.axe`、【八卦阵】`equip.eight_diagrams`、界【铁骑】`hero.jie_machao.tieqi` |
| **点击即发动** | 「出牌阶段（限一次），你可以…」——**玩家点技能按钮** | 【制衡】`hero.sunquan.zhiheng`、界【结姻】`hero.jie_sunshangxiang.jieyin` |
| **转化声明** | 「你可以将一张 X 当 Y 使用或打出」 | 【武圣】`hero.guanyu.wusheng`、界【国色】`hero.jie_daqiao.guose` |
| **纯声明 / 状态位** | 只有被动约束或状态（空城、马术、谦逊放置） | 【空城】`hero.zhugeliang.kongcheng`、【谦逊】`hero.jie_luxun.qianxun` |

> **声明级流水线 `SkillDef.flow`**（yijiang-2014-round2 票 20 的加法）：不是第六种原语、也不是
> 第五种"进入"方式，而是把**已有的流水线原语**挂到一条**不属于 A 族**的技能声明上。判据：
> 这条技能不是「点击即发动」的 A 族（`src/sgs/skills/active.py:ACTIVE_SKILLS`），却要在出牌阶段
> 作为一条**主动入口**（首个 / 今天唯一的载体 = 【激将】的「出牌阶段主动使用【杀】」侧，声明由
> `src/sgs/skills/lord_request.py:_lord_request_definition` 造）。三件事一起落：声明上给
> `flow=`（清单 / 校验读同一条流水线）、给 `preactivated=True`、并在 `catalog.py` 末尾用
> `src/sgs/skills/active.py:register_activation` 把**执行回调**（`run_flow`）登记进
> `src/sgs/skills/active.py:ACTIVATIONS`。`ACTIVATIONS` 的**对外视图只读**，可变层 `_ACTIVATIONS`
> 是加载期一次性写入的——**运行期登记禁止**（与 `register_provider` 同一条纪律）。A 族仍走
> `ACTIVE_SKILLS`，钩子侧的流水线仍走 `Hook.flow` / 接缝走 `Seam.flow`，三条登记互不覆盖。

> **按状态现算的流水线（`ActiveSkill.flow_resolver`，qunying 票 10 的加法）**：不是第六种原语，
> 而是"**这一次发动跑哪一份** `SkillFlow`"的派生。判据：**一个预发动只含一个事件**（用户
> 2026-11-22 裁定）——多步只表示这个事件要多次选择；同一条技能在同一时刻要给出**两套**发动面
> （先代价、结算完再效果）时，静态 `flow` 表达不了。声明上给
> `flow_resolver=(state, owner) -> SkillFlow | None`，`src/sgs/skills/preactivation.py:flow_for` /
> `preactivation_for` / `validate_activation` / `preview_activation` 与主动技的启动回调读**同一份**
> 解析（清单 / 校验 / 预览 / 执行不可能各说一套；解析器返回 `None` = 此刻没有可发动的流水线，
> 不回退静态表）。两份流水线都**登记**在声明上（`flow` = 静态回退那一份 + `event_flows` =
> 其余几份，`_build_flows` 全写进 `FLOWS`），"定义即死代码"的机械审计因此照旧成立。
> `FlowBranch` 回答"这个事件要几次选择"，`flow_resolver` 回答"此刻是哪个事件"。
> 取消**只作废当前事件**、不回退已付代价时，在那一份 `SkillFlow` 上声明
> `src/sgs/skills/flow.py:FlowCancel`：只许写簿记位（关闭窗口 / 记消耗），**不**搬牌、**不**发
> 询问、**不**记效果位。

> **「只能」型转化另立一档**：牌面写「**只能**将一张 X 当 Y 使用或打出」（神关羽【武神】、
> 谋刘备【章武】②）时，H 族在 `ConversionSkill` 上声明 `forced=True`；**产物按局面现算、
> 塞不进静态 `target_type_id` 的散装转化**（走 `CANDIDATES` 回调、动作由 bespoke 代码造）
> 则在 `SkillDef` 上声明 **`forced_conversion=True`**（首个载体 = 谋刘备【章武】：
> 黑手牌 → 雷【杀】、红手牌 → 火【杀】）。两条读口同一个：
> `heroes.is_forced_conversion` 取并集交给 `transform_products[*].forced`。
> 它与 `locked` **正交**：锁定技是另一条规则类型（失效 / 形态表），`forced` 只回答"源牌还能不能
> 按原用途用"——`forced=True` 的源牌由界面默认画成产物；「可以」型（武圣 / 龙胆 / 国色 / 急救 /
> 丈八）保留原牌，转化只经预发动。别用 `locked` 推 `forced`。

## 2. 形状表（选中**一行**，命不中 ⇒ 停 C1）

| 形状 | 典型牌面 | 样板技能（必须存在于 `CATALOG`） |
|---|---|---|
| 零步流水线（只问"是否发动"） | 「当…后，你可以摸 N 张」 | `hero.sunshangxiang.xiaoji` |
| 单步选牌 → 效果 | 「弃置任意张牌，然后摸等量的牌」 | `hero.sunquan.zhiheng` |
| 多步：座位 → 选牌 | 「交给一名其他角色任意张手牌」 | `hero.liubei.rende` |
| 多步：选牌 → 座位 | 「弃置一张牌，令一名…角色回复」 | `hero.huatuo.qingnang` |
| 多步：选牌 → 选牌 → 座位（**集级成本约束**：前一步的答案决定后一步的候选面） | 「弃置两张颜色相同的手牌，令一名其他角色摸两张牌，然后你摸三张牌」 | `hero.chenzhen.shameng`（shiji-zhi-luotong-chenzhen 票 02；两步选牌 = 候选面收窄，`edge-cases.md` §2.1 C4 的唯一判据；同一步骤类型在一条流水线里出现两次的先例 = 界关羽【义绝】`hero.jie_guanyu.yijue`） |
| 多步：座位 → 选项 → 选牌 | 「选择一名男性角色，然后弃置一张手牌或将一张装备牌置入其装备区」 | `hero.jie_sunshangxiang.jieyin` |
| 选项步（闭集，可动态） | 「选择一项：1… 2…」 | `hero.jie_xushu.jianyan` |
| 选项步 + **置灰**（`disabled`：列出来但此刻不可选） | 「将此牌当任意一张基本牌或普通锦囊牌」——牌名**列全**，"此刻没有合法目标"的置灰 | `hero.yuji_mobile.guohuo`（移动版于吉【蛊惑】；`disabled` 见 `src/sgs/skills/flow.py:PickOption`） |
| **选项 → 依赖该选项的后续步骤**（`FlowBranch`：选了这一项之后才有的几步） | 「选择一项：1… 2…；若选 2，则再在场上点一张牌、然后**在牌桌上点**一名角色」 | `hero.qunying_luxun.qianxun`（qunying 票 03b/09/10：代价事件里 **代价③ → 选装备牌 → 选延时锦囊**，效果事件里 **效果② → 场上一张牌 → 目的地座位步（`PickSeats`；非法目的地不进池 ⇒ 不高亮、点不动）** / **效果③ → 选类型**；`src/sgs/skills/flow.py:FlowBranch`。它是**步骤的组合子**，不是第六种原语） |
| **两段发动面（一个预发动只含一个事件）** | 「出牌阶段各限一次，你可【付代价】，并执行本回合未选过的一项」——**代价结算完技能再次可发动**；效果凑不出候选只作废这个事件、不回退代价 | `hero.qunying_luxun.qianxun`（qunying 票 10：代价事件先结算；效果事件随后由声明上的 `flow_resolver` 现算，`src/sgs/skills/preactivation.py:FLOW_RESOLVERS` 派生、`src/sgs/skills/active.py:_qianxun_flow` 是首个消费者；效果事件空池时 `FlowCancel` 关闭窗口、代价位不回退） |
| 手写询问（循环/逐点/逐目标） | 「逐点触发、每个伤害点各问一次」「逐个目标」 | `hero.guojia.yiji`、`hero.jie_machao.tieqi` |
| 手写**主体**（`SkillFlow` 只装前几步，段机住在 `effect` 里） | 「扣置一张手牌…然后其他角色**依次**质疑」——一次发动里有**变长循环**（逐座位问）；或「失去 1 点体力**或**弃一张武器牌，然后…」——两条代价分支的**后续步骤不同**（一条要选牌、一条不要） | `hero.yuji_mobile.guohuo`（前两步是流水线，质疑循环住在提交点；判据见 `src/sgs/skills/flow.py:SkillFlow` 的"本语言没有循环 / 每轮提交步骤"）；**条件步**同形：`hero.dianwei_mobile.qiangxi`（选项步留在流水线，选牌 / 选目标 / 付费住在 `effect`——`steps` 是定长元组，任一步"没有候选"= 取消整条，没有"跳过这一步"）；**交换后才有选项**：`hero.shi_lusu.dimeng`（两次 `PickSeats` 留在 `steps`，交换 / 选项 / 弃置住在 `effect`——牌面「交换手牌，**然后**你选择一项」要求选项在交换**结算完之后**才问，`steps` 排不出这个次序） |
| 钩子 + 修饰器（触发后改值） | 「当你失去 1 点体力后…本阶段…」 | `hero.jie_huanggai.zhaxiang` |
| **A 族一条声明装齐：流水线 + 帧外钩子 + 卡牌级加伤 + 座位标签**（蓄力技的「可变消耗」只有最小消耗） | 「出牌阶段限一次，你可消耗任意点蓄力点，然后执行以下效果直至X个回合结束后或者你的回合开始时…」 | `hero.shi_zhonghui.sizi`（bingshi-shi-zhonghui 票 09）：`ActiveSkill(charge=ChargeDecl(4,4,1), flow=<零步 + 手写 ask_option 问 X>, hooks=(`USE_ON_USE` 簿记 / `TURN_END` 强制结算 / `TURN_START` 簿记复位 / `DAMAGE_AFTER_TAKE` 纯表现段 = 效果 1 的加伤演出), extra_modifiers=(`DAMAGE_BASE_AMOUNT`,), badge=BadgeKind.WINDOW)`——**必须一条声明**（同 id 的两条 `SkillDef` 会被 `CATALOG` 的字典推导静默覆盖，§3.9）。持续回合 / 额外分支 / 本回合用杀集住 per-instance 位段（不进 `_PHASE_STATE_MASK` / `_TURN_USED`）；「可变消耗」不由 `ChargeDecl` 表达（`cost` 只作最小消耗），X 由发动后的手写询问选 |
| 纯修饰器（无询问） | 「锁定技，你与其他角色的距离 -1」 | `hero.machao.mashu` |
| 目标池修饰器（剔除自己） | 「若你没有手牌，你不能成为【杀】或【决斗】的目标」 | `hero.zhugeliang.kongcheng` |
| 转化声明（单源 / **多源** / **可变张数**） | 「你可以将一张 X 当 Y 使用或打出」/「将**两张**花色相同的手牌当【万箭齐发】使用」/「将至多两张…」 | `hero.pangtong_mobile.lianhuan`（单源 + `CANDIDATES` 追加 `Reforge` 的重铸分支）、`hero.yuanshao_mobile.luanji`（多源：两张同花色 → 虚拟【万箭齐发】；`virtual_source_counts=(2,)`）、**可变张数** = `virtual_source_counts=(1, 2)`（shan-shenzhaoyun 票 05 / 票 08【龙魂】；清单来源步 `min..max` + 按张数分组的 `Step.groups`） |
| 接缝（时机枚举里没有） | 「当你的【杀】被【闪】抵消后」 | `equip.axe` |
| 提供者（势力求助） | 「令其他蜀势力角色打出一张【杀】」 | `hero.liubei.jijiang`；**提供者不只服务主公技**：移动版于吉【蛊惑】用它实现"需要牌时先质疑再决定这张牌算不算数" |
| 判定 / 改判 | 「判定牌生效前，你可以**用**一张牌代替 / 替换之」（**不是打出**，走 `REJUDGE` 事件帧） | `hero.simayi.guicai`；张角【鬼道】= 同形 + `rejudge_card_color=BLACK` + `rejudge_original_to=HAND`（**替换**：原判定牌由改判者获得）。**选牌者 / 候选源两维**（zhugejin-sp-mou 票 03；缺省 = 能力持有者自己挑、只从 `rejudge_zones` 取）：`rejudge_chooser=SUBJECT` ⇒ 三步流（问持有者是否发动 → **被判定者**在持有者的区里挑一张 → 再问持有者是否改判；SP 诸葛瑾【缓释】的落点）；`rejudge_sources=(DECK_TOP,)` ⇒ 候选面 = 声明里的区 + 先观看的牌堆顶一张（谋诸葛瑾【缓释】的落点）。两维都由 `_rejudge_window` 同一条队列消费，**不挂钩子**（否则会抢到窗口前面，违反 §11.3 L1264 的座位序） |
| 主公技·**跨座位注入**（别座位的出牌阶段里出现的主动技） | 「主公技，其他 X 势力角色的出牌阶段限一次，该角色可以交给你一张…」 | `hero.zhangjiao_mobile.huangtian`（张角移动版【黄天】）：`CANDIDATES` 注入 + A 族主动技 + 按**发动者**记的阶段位段（`catalog._HUANGTIAN_MASK`）；投影 `build_skills` 只把"这一问是问我的"那些列进我的技能区 |
| 放置区（牌扣在武将牌上） | 「将手牌置于你的武将牌上」 | `hero.jie_luxun.qianxun` |
| **放置区 + 如手牌般使用 / 打出** | 「将任意张手牌置于你的武将牌上，称为“X”……你可以将“X”当做你的手牌使用或打出」 | `hero.xing_ganning.jinfan`（xing-ganning 票 03）：放置 / 归还仍是上一行那一格（`places_on_hero_card` + `Engine.place_on_hero_card`），"如手牌般使用 / 打出"**只加一个声明** `hand_equivalent_zone=True`（框架 = 星甘宁票 01）——牌的**身份仍是武将牌上的牌**，手牌数 / 手牌上限 / 弃牌阶段 / 拆顺 / `from_hand` 全不变（Q1A）；五个消费点（出牌阶段 / 四扇需要牌窗口 / 「提供一张 B」/ 丈八蛇矛源池 / 转化清单区序）全部由 `hand_like_cards` **追加**，技能代码里不写第三份候选构造器。可见性由同一个声明开口（Q5A / Q7=B：`is_public_hero_zone`），**不读** `PlacementDecl.visibility` |
| 觉醒 / 限定（一次性转变） | 「觉醒技 / 限定技，…」 | `hero.jie_xushu.qianxue`、`hero.jie_zhangfei.tishen`；**A 族（主动技）的限定技** = `ActiveSkill(skill_type=LIMITED)`，样板 `hero.tao_liubei.yiqi`；**昂扬（可刷新的限定技）**= 同一个 `LIMITED` + 技能侧记"何时刷新" + `refresh_limited_skill`，样板 `hero.shen_machao.jimie` |
| 阶段体（阶段里改摸牌/弃牌） | 「摸牌阶段，你可以多摸一张牌」 | `hero.zhouyu.yingzi` |
| 阶段体 + 亮出牌堆顶、按花色取 0~k（一行式） | 「摸牌阶段，你可以改为亮出牌堆顶的五张牌，然后获得其中每种花色的牌各一张」 | `hero.shen_lvmeng_mobile.shelie` |
| **牌堆顶排列**（单步 `Arrange` → 按答案放回顶 / 底） | 「准备阶段，你可以观看牌堆顶的X张牌（X为存活角色数且至多为5），然后将这些牌以任意顺序置于牌堆顶或牌堆底」 | `hero.zhugeliang.guanxing`（W6-02 / W6-04：`DeckTopArrange(count=…, FREE_SPLIT)` + `Arrange` 步 + `SkillDef.deck_arrange` 引用**同一个**规格对象；含 `Arrange` 的流水线**不下发预发动清单**）。**同对象复用**的先例 = 姜维 ☆【观星】`hero.jiangwei.guanxing`（shanbao-jiangwei 票 01：牌面同结算 ⇒ 三个对象全复用，只多一条声明与 `granted_by`） |
| **帧外时机**钩子 + 单步选项（回合开始时 / 回合结束时） | 「回合开始时，你可以选择一至两项…」「回合结束时…执行一个额外的回合」 | `hero.xiahouyuan.shensu`（`TURN_START`）、`hero.jie_lvmeng.botu`（`TURN_END`） |
| **计数式分配**（新询问形态） | 「对这些角色造成共计至多3点伤害」——一张弹窗里逐座位点计数 | `hero.shen_zhouyu_mobile.yeyan`（huo-shenzhouyu-mobile 票 05；`QueryKind.DISTRIBUTE` + `Action.Distribute`） |
| 帧外时机 + 单步选项（**弃牌阶段结束时**） | 「弃牌阶段结束时，若你于此阶段内弃置过…你可以选择一项」 | `hero.shen_zhouyu_mobile.qinyin`（huo-shenzhouyu-mobile 票 01/03） |
| **L0（游戏开始时）锁定技 + 手写展示循环**：帧外钩子（不问发动）+ 变长循环逐张弹选择型弹窗，每次的正文段是**武将牌**（武将块 / 技能行带描述 / 置灰 / 具体 X） | 「游戏开始时，依次展示3张真名不在场上的随机武将牌，且每次展示你须选择：1.获得该武将牌上的1个技能；2.增加一点体力上限，回复一点体力，摸X张牌」 | `hero.wuming.tiancheng`（wuming 票 01；`GAME_START` + `Engine.draw_hero_cards` + `ask_option(disabled=/option_texts=/hero_card=)`；循环游标住**帧私有**，加 / 减上限走 `MAXLIFE` 帧） |
| **全集转化**（全部同色手牌 / 所有手牌 → 一张牌） | 「你可以将所有**黑/红**色手牌当作一张【决斗】/火【杀】对其使用」 | `hero.feng_guanyu.danqi`（feng-guanyu 票 01/03）：来源 = "满足条件的**全部**手牌"（张数不定、**无上界**）⇒ 候选恒 **1** 组、**零组合枚举**，走 `src/sgs/skills/virtual.py:collective_transformed_card` + `allocate_virtual_id`（按局 id）；**不**声明 `ConversionSkill`（那是"先枚举再提交"的候选面，与全集互斥） |
| 状态位 + 触发器 | 「横置 / 翻面 / 标记」 | 横置 = `Player.chained` + `Engine.set_chained`；翻面 = `Player.flipped` + `Engine.set_flipped`（首个载体：移动版界曹仁【据守】）。**监听**「翻面 / 横置**后**」用 `STATE_FLIPPED` / `STATE_CHAINED` 上的钩子（chenqun-guyong 票 03 解封；见 §3.1 那一行的惰性派发口径），效果本身通常是第 1 行「零步流水线」 |
| **视为拥有技能**（派生技能来源） | 「若你的体力值…你**视为拥有**技能 B」 | `hero.xiahouba.baobian`（sp1-xiahouba 票 01/02）：`SkillDef.derived_skills` + `SkillSourceKind.DERIVED`——解析期按纯谓词现算，B 是普通实例（可单独失效 / `lose_skill` / 复制）；A 被**失效** ⇒ B **同步无效**（实例仍在、`include_suppressed=True` 可枚举、状态保留，`SkillSource.source_suppressed` 承载），A **失去** ⇒ B 失去（不产出，`prune_skill_state` 清状态），A 恢复 ⇒ B 自动回来。**不写** hook、**不调** `grant_skill`；派生只支持一层 |
| **附随技能**（主技能把效果延伸到**其他角色**） | 「令一名其他角色视为拥有技能『好施』…直到你的下个回合开始」 | bingshi-shi-lusu 票 01 的框架：`DerivedSkill(..., targets=…)` + `Engine.attach_skill` / `detach_skill` + `GameState.attached_skills`（记录带来源 / 到期 / `payload`）。`targets` 缺省 `None` = 同座位（上一行，夏侯霸）；非空 = 按局面现算目标座位（静态目标直接算；运行期目标用 `sgs.skills.attached_holders` 读记录）。到期 = 目标座位的 `TURN_START`（`turn_seq` 判据，钩子派发**之前**；自然 / 额外回合都算），**不靠主技能钩子**；效果里的「你」= 来源持有者（回调读 `frame.data["skill_source_owner"]`）。**持有者自己的座位级「非锁定技失效」不命中附随技能**——它只随源头存亡（用户 2026-12-19 裁定，`06` §5.70）。首个下游载体 = 势鲁肃【好施】（另票） |
| **阶段体 + 附随技能 + 强制钩子**（一个主技能的三半） | 「结束阶段，你可以选择一名其他角色：直至你的下个回合开始前，其可以如手牌般使用或者打出你的手牌。当你前两次因此失去最后的手牌时，你将手牌数摸至三张。」 | `hero.shi_lusu.haoshi`（bingshi-shi-lusu 票 03）：主技能 = `PHASE_FINISH` **零步阶段体**（「选择一名其他角色」的手写座位问住 `effect`——`PickSeats` 放不进零步阶段体）+ `derived_skills=(DerivedSkill(附随, targets=attached_holders),)`；附随技能 = 独立 `SkillDef`（`borrowed_hand=True` + 一条**强制** `MOVE_AFTER` 钩子，零步流水线）——「因此」的因果读 `operation_steps` / `hand_count_after`，次数住 grant 的 `payload` |

> **第 1 行的锁定技变体**：牌面写「锁定技」时形状不变、但那一问**不发**（`locked=True`，派发环的
> forced 分支直接跑回调），故效果与"零步"同形、不必造 `SkillFlow`（机械形态落「锁定技」格）。
>
> **逐条钩子的「不问」**（huo-shenzhugeliang 票 04）：一条非锁定技里可以既有可选段（「你可以…」）
> 又有强制段（「当…时，此伤害 +1」/「防止之」/ 标记的到期清扫）。后者在 `Hook` 上声明
> `forced=True`：派发环**不问**"是否发动"、直接跑，但它**不**改 `locked`（因此仍随实例失效而
> 停摆——这正是神诸葛亮【狂风】【大雾】要的语义："失效了就不增伤 / 不防止"）。
> 样板 = 界华雄【耀武】`hero.jie_huaxiong.yaowu`（造伤后自动效果）；风包魏延【狂骨】
> `hero.weiyan.kuanggu` 是它的"两条钩子"版：一条在 `DAMAGE_TAKE` 定格距离、一条在
> `DAMAGE_AFTER_DEAL` 逐点回复。
>
> **簿记段**（table-ux-overhaul 票 17）：强制段里只做**记账**的那一类（标记到期清扫）再加
> `bookkeeping=True`——它连"同座位同档多段强制效果由玩家选先后"的面也**不进**，只按链序
> 静默跑。判据不能只看形状：`forced` 的**真效果**（【劫营】③ +【镇骨】在 `TURN_END` 上的
> 结算）同样是"纯 handler"，而那张"两条都得跑、先跑哪个由你定"的面必须照旧出现，故
> "是不是簿记"只能是声明。样板 = `hero.shen_zhugeliang.kuangfeng` / `hero.shen_zhugeliang.dawu`
> 的 `TURN_START` 到期清扫（玩家此前会在准备阶段被问"是否发动"）。
>
> **簿记段不算一次发动**（feng-guanyu 票 08）：`限定技` / `觉醒技` 上也可以挂簿记段（例 =
> 锋·关羽【心汉】的两条纯计数钩子：造成伤害点数 / 实际回复量），但簿记段跑完**不落**
> 「整局已用」/「已觉醒」位 —— 落位只属于"那条技能的效果本身跑过一次"。写反了就是
> "计数钩子一跑，同一条技能的其余钩子与觉醒流程全被挡掉"（实机表现 = 觉醒技永不发动）。

> 表里没有的形状，就是 C1：**停手开架构缺口票**，不许在技能代码里绕。

> **转化：产物步决定目标步的形状**（sp12 复盘项 3；用户 2026-12-12 口径）：同一条转化有
> 多张产物（【翊赞】的六种基本牌名）时，**目标步按「来源 + 产物」分行**——`_manifest_steps`
> 里每张产物各自一行 `when = 来源 + 产物`，候选只列**此刻合法**的产物（Q3）。**自指产物**
> （【桃】/【酒】这类只能对自己用的牌）那一行 `options=()` / `max=0`：界面**不点目标**、
> 提交即自指（窗口 1 报障 = 让玩家先点自己）；来源点选序有两种（先 A 后 B / 先 B 后 A）时
> `_source_text_orders` 两种都列。垫片 =
> `tests/test_hero_transform.py::test_a_conversion_with_a_product_step_keys_the_target_step_by_product`
> 与 `tests/test_hero_sp12.py::test_yizan_self_only_products_do_not_ask_for_a_target`。

> **产物牌名闭集 = 数据表里该大类的全部牌名，与牌堆档位无关**（sp12 复盘项 2；用户裁定）：
> 虚拟产物名从 `card_types` 取（`sgs.data.card_type_name` / `basic_card_type_names`），
> **不**按本档牌堆有没有实体牌裁掉——标准 108 档也有【酒】的名字，翊赞照样产出。
> `heroes._product_in_pack` 是个别技能既有的口径（界【龙胆】的酒↔桃、庞统【连环】R5，
> 见账本）；**不推广**成默认，新技能别照它裁产物。账本行 = `开发文档/06-里程碑与风险.md` §5.63。

## 3. 封闭集登记表（审计测试核这张表）

**完整表住 `docs/agents/skill-authoring/shapes-registry.md`**（编号沿用 §3.1 … §3.15）。
本文件只留索引：**加新时机 / 接缝 / 修饰点 / 询问 / 步骤 / 帧型 / 区域 / 显示组件种类**的框架票
去那边加一行——`tests/test_skill_authoring_docs.py` 的反向覆盖会核"代码里每个枚举成员都有归属"。
普通技能票**不必读**它（形状看 §2，UI 看 §4）。

| 小节 | 回答什么 |
|---|---|
| §3.1 钩子时机 | `Timing` 里谁被武将技能用到、踩过什么坑（`per_point` / 帧外派发 / 续跑） |
| §3.2 接缝 / §3.3 修饰点 | `SeamKind` / `ModifierPoint` 各成员归谁、消费者名单 |
| §3.4 询问种类 / §3.5 区域 / §3.6 帧型 / §3.7 步骤 | `QueryKind` / `Zone` / `FrameKind` / 五种步骤类型 |
| §3.8 要牌窗口登记表 | `CARD_REQUEST_WINDOWS` 的六格裁定（新窗口怎么登记） |
| §3.9 发动回调登记表 | `ACTIVATIONS`（非 A 族技能的主动入口） |
| §3.10 可用性判据与转化清单置灰 | `check_usable` 两档 + 转化清单源牌级 / 产物级置灰 |
| §3.11 显示组件登记表 | 小窗口类（座位标签）与弹窗类的分类、加一档要落哪几处 |
| §3.12 激活档 / §3.13 步骤可见性 / §3.14 技能等级 | `dispatch_tier` / `StepVisibility` / `level_min-max` |
| §3.15 牌堆顶 / 借来的手牌 | 自见通道与"可当手牌用"的声明级能力 |

## 4. UI 触点（每项必须落到一个已存在的测试垫片）

| 触点 | 位置 | 判据 |
|---|---|---|
| 自己的牌直选（不铺左下角面板） | `candidates.js:isOwnZonePick` | 只看载荷形状，不认技能名 |
| 选项按钮 / 单选项确认（提交 / 放弃） | `options.js` + `pending.js:isSingleOptionalOption` | 候选里恰一个 `SelectOption` + `Pass` |
| 选项中文标签 | `options.js:OPTION_LABELS` | 只在**多选项**形态读得到；单选项确认读不到。**手写 `ask_option` 的技能可以直接把中文当选项 id**（首个载体 = 势钟会【肆恣】的「1 点」..「4 点」）——选择型按钮读的是 `OPTION_LABELS[option] \|\| option`，引擎随询问下发的 `option_texts` 只进弹窗的 `option_details` 行 |
| 逐步文案 | `SkillDef.step_requirements` | SELECT_OPTION 读 `skill_id` 冒号后那段；SELECT_CARDS 恒读 `card` |
| 一句话文案 | `SkillDef.requirement` | 提示条与预发动清单 |
| 预发动清单 | `preactivation.js` | 由流水线步骤渲染；`Arrange` 不下发；**触发技要翻 `preactivated`**（见下） |
| 选项**置灰不可选** | `preactivation.js:preactivationDisabled` | `StepPool.disabled`（`PickOption.disabled`）；画成 `.dis` + `disabled` **且不接 click**，键盘 / 合成事件那一层由 `selectPreativationOption` 再挡一次；垫片 = `tests/support/ui_smoke.mjs` 的合成载荷 |
| **分支步骤**的候选（前序选项决定后面有哪些步） | `preactivation.js:preactivationPoolRow`（`StepPool.when` 的精确匹配） | 分支子步的行**逐条**带完整前序前缀（`FlowBranch` 的行不许收成 `when=()`，否则未选中的分支会命中"与前序无关"的兜底行）；未选中分支 ⇒ 匹配不到 = 这一步**不存在**，服务端预览按同一份解析跳过它；垫片 = `tests/support/ui_smoke.mjs` 的分支清单 |
| **产物步决定的目标步**（同一转化、多张产物） | `preactivation.js:preactivationPoolRow`（`StepPool.when` = 来源 + 产物） | 每张产物各自一行，候选只列**此刻合法**的产物；**自指产物**（【桃】/【酒】）那一行 `options=()` / `max=0` ⇒ 不点目标、提交即自指；来源点选序两种都列（`_source_text_orders`）。判据与垫片见上文「产物步决定目标步的形状」 |
| 舞台 / 动效 | `session.js` / `effects.js` | 见 `docs/agents/frontend-map.md` |
| 牌面标签 | `card-view.js:cardTagsNode` | 标签类型必须在 `CARD_TAG_TYPES` 登记 |
| 武将详情 / 被封锁技能图标 | `hero-detail.js` / `table.js` | |
| 可升级技能的「N级」徽标（详情技能行） | `hero-detail.js:detailSkillLifecycle` | `level_max > 1` ⇒ 复用既有 `.skill-life` 徽标位出「N级」；载荷只读服务端 `level` / `level_max`（缺 `level` 按 1 级）；垫片 = `tests/test_skill_level.py` 的 `seat_skill_display` 载荷 + `hero-detail.js` 源码判据（§3.14） |
| 座位常驻状态标签 | `players[].hero_tags`（服务端 `seat_hero_tags`，前端 `seat-view.js:fillHeroTags`） | 判据 = `SkillDef.badge` 已声明**且** `BADGE_PROVIDERS` 有该 skill id（两条都齐才画；分类见 §3.11） |
| **带解释的选项步**（弹窗） | `modal.js`：`isDescribedChoiceStep` → `stepDialogKind` 的 `choice` 外壳 → `renderDescribedChoiceBody`（复用 `.hero-card` + `heroCardRowNode`） | 判据只读载荷：`SELECT_OPTION` ∧ 无 `option_seats` ∧ 无 `hero_card` ∧ `option_details` 至少一行有非空 `description`（服务端按 `SkillDef.option_descriptions` 下发）；行文本回落 `options.js:optionText`；标题读 `pending.context.requirement`；垫片 = `tests/test_web_static.py` 的源码判据 + `tests/support/ui_smoke.mjs` 的合成载荷（U1-08k / U1-08l）；首个载体 = 整肃三选一（皇甫嵩【整军】/ 朱儁【厚俸】） |

新增 UI 形态（垫片里没有的）= **C3**：停手，另开 UI 票并走真实浏览器验收。

**触发技翻 `preactivated` 的准入条件（票 23 报障）**：触发技（被动入口）的技能按钮按
U1-06 **不接 click**，这一问的唯一入口是清单画出的浮动按钮「进入预发动」——它要求
`pending.preactivation` 有步骤**且**技能条目带 `preactivated`（读取方
`preactivation.js:preactivatedSkill`）。两个写方各说一半，缺一半的结果不是"退化成逐步
问"，而是**死路**：提示条写着"点技能【…】进入预发动"，按钮却是灰的。

故两条规矩一起守：

1. **没翻就别下发清单**：`ask_skill_activation` 只给已翻的技能带 `preactivation`
   （`SkillActivationQuery.preactivation` 的"未迁移 ⇒ 空元组"，票 23 补上）。没翻的
   触发技因此走「将提交：发动【X】」的直提态，座位 / 暗手牌照旧逐步问——不会死路。
2. **翻之前先探一次清单**：条件成立时清单渲得出来吗（首步候选是否恒非空；`manifest`
   对"读别人手牌"这类隐藏面返回空元组）。拿不准就在真局面上跑一遍 `preactivation_for`：

| 首步形状 | 清单 | 怎么做 | 例 |
|---|---|---|---|
| 选自己的手牌 / 装备区 | 渲得出 | 翻 `preactivated=True`，并补 AI 覆盖场景（`tests/test_heuristic_ai.py` 的 `_COVERAGE_CASES` 会机械要） | 【流离】【清俭】 |
| 选**别人**的公开区域（装备 / 判定），且 `available` 保证非空 | 渲得出 | 同上 | 【麒麟弓】 |
| 座位步，池由 `available` 门保证非空 | 渲得出 | 同上；也可以按"直提态 + 逐步问"不翻（【突袭】当前就是这一档） | 【突袭】 |
| 选项步（闭集恒非空） | 渲得出 | 可翻可不翻；【神速】取**不翻**（激活问走直提态，选项 / 目标 / 弃牌逐步问） | 【神速】 |
| 读别人的**手牌**（隐藏面：`reveal_hand=False` / `_hidden_face`） | 渲不出 | **别翻** | 【反馈】【利驭】 |

### 4.1 实现方式（闭集，一问一行）

ADR-014 只给了这几张表面：**牌桌（直选 / 清单 / 提示条）+ 四类询问弹窗 + fail-closed**。
票面「询问剧本」的"实现方式"一格从这里选一行；选不出 = **C3 停**（新面要走 UI 票 + 真实浏览器
验收，不在技能代码里凑）。

| 实现方式 | 答案是哪个表面 | 判据 / 入口 | 样板（可套用的模板） |
|---|---|---|---|
| 牌面直选 | 牌桌：自己的手牌 / 装备，不铺面板 | `candidates.js:isOwnZonePick` | `hero.sunquan.zhiheng` |
| 场上**公开区**选牌（别人的装备 / 判定） | 牌桌：任何座位的装备 / 判定槽都可点，点一张即提交 | `candidates.js:isPublicZonePick` | `hero.jie_luxun.qianxun` / `equip.qilin_bow` / `hero.masu.zhiman` |
| 预发动清单 + 浮动按钮「进入预发动」 | 牌桌：清单展开，牌桌照常接选择 | `preactivation.js:preactivatedSkill` | `hero.daqiao.liuli` |
| 选择型弹窗 | 弹窗：闭集选项 / 枚举（花色、牌名） | `modal.js:stepDialogKind`（`choice`） | `hero.jie_xushu.jianyan` |
| 未知区域弹窗 | 弹窗：他人手牌 / 装备 / 判定里盲挑一张 | `modal.js:stepDialogKind`（`unknown`） | `hero.jie_simayi.fankui` |
| 排列弹窗 | 弹窗：牌堆顶排列（前端唯一可代答的面） | `modal.js:stepDialogKind`（`arrange`） | `hero.zhugeliang.guanxing` |
| 亮牌弹窗 | 弹窗：亮出后逐张确认 | `modal.js:stepDialogKind`（`reveal`） | `hero.guojia.yiji` |
| 小选项按钮组 | 牌桌：`SELECT_OPTION` 的按钮组（≤3 项、且没有 `option_labels`） | `pending.js:renderKind`（`options` 档） | 雌雄双股剑 / 界孙尚香【结姻】 |
| 选座位（点场上武将） | 牌桌：`SELECT_OPTION` + `option_seats`，点武将 = 选中那条 `seat:N` | `pending.js:renderKind`（`seat` 档）/ `interaction.js` | `hero.zhangliao.tuxi` |
| 单选项确认（提交 / 放弃） | 牌桌：标题取 `requirement`，**读不到**选项标签 | `pending.js:isSingleOptionalOption` | `hero.sunshangxiang.xiaoji` |
| 直提态 | 牌桌：唯一候选直接提交，不铺面（提示条只做说明） | `pending.js:directAction` | `hero.jie_zhangliao.tuxi` |
| 分配弹窗（计数式） | 弹窗：逐座位一行计数（点一次 +1）、「重置」、右端「提交」恒可点 | `modal.js:stepDialogKind`（`distribution`） | `hero.shen_zhouyu_mobile.yeyan`（huo-shenzhouyu-mobile 票 05） |
| 两行交换（排列面·**不枚举**） | 弹窗：上排「星」/ 下排「手牌」，只上下交换、行内不调序；答案由界面构造、服务端只校验形状 | `modal.js:stepDialogKind`（`arrange`）+ `projection._arrange_spec` 下发 `rows` / `enumerate: false` / `reorder: false` | `hero.shen_zhugeliang.qixing`（huo-shenzhugeliang 票 02；外壳同 `hero.jie_lidian.xunxun`） |
| 武将牌上的牌点选（弹窗） | 弹窗：一行牌（**牌面对宿主可见**），点选后提交 | `modal.js:stepDialogKind`（`heroPick`，判据 = 槽的 `ref.zone === "hero"`） | `hero.shen_zhugeliang.kuangfeng` / `.dawu`（huo-shenzhugeliang 票 02） |
| 两行观看选择面（弹窗） | 弹窗：上行被观看角色的手牌 / 下行自己的手牌；同花色置灰（两行一起算）、四色各一才可提交；右端「放弃」= 候选里的 `Pass`（超时同义），凑不出四色时只剩「放弃」 | `modal.js:stepDialogKind`（`watchTwoRows`；判据 = `SELECT_CARDS` + `spec.max_per_suit` + 槽位恰好跨两个座位且含询问者；空选择面认服务端 `dialog` 标记）；渲染 = `reveal.js:renderWatchRows`，置灰复用 `reveal.js:suitSlotState` | 框架票 93（lei-shenganning）；首个技能载体 = 神甘宁【魄袭】（`hero.shen_ganning.poxi`，票 01） |
| 多选弹窗（勾选 + 提交） | 弹窗：逐项一行勾选框（置灰项列出来但点不动）、右端「提交」；勾选是本地态，提交时拼出候选里那条 `SelectOptions` | `modal.js:stepDialogKind`（`multiChoice`）+ `options.js:renderMultiSelect` + `answer.js:multiSelectAction` | `hero.jie_xiahouyuan_mobile.shensu`（界夏侯渊移动版【神速】「至多三项」，jie-feng-batch2 票 01a / 01） |
| **分支子步**（前序选项决定后面还有哪些步骤） | 牌桌 / 弹窗：**每个子步自己的面**（组合子，不新开面；选牌步 = 牌桌直选，目的地步 = 座位 / 选项面） | `src/sgs/skills/flow.py:FlowBranch` + `flow.manifest` 的 `StepPool.when`（行按前序答案给） | `hero.qunying_luxun.qianxun`（qunying 票 03b） |
| fail-closed | 牌桌：一句明话，不铺任何控件（不发明合法性） | `pending.js:renderUnsupported` | —（并写一句为什么没有面） |

**套不套用要写出来**：第 3 步反查出的相似技能就是模板源。套用 ⇒ 票面写它的 id 与抄哪一行；
不套用 ⇒ 写一句为什么（形状不同 / 读法不同 / 它的模板有一半本技能用不上）。**不写 = 没选**。

## 5. 新机制怎么进框架（三档判定）

先查它现在到哪一档，**别假设**：

| 档 | 现象 | 例子 |
|---|---|---|
| 无 | 全树没有对应字段 / 帧 / 时机 | （当前为空；曾登记过的"标记"已解封，见下行。**护甲值**（yijiang-2014-round2 票 07 / W7）也已解封：它是 `Player.armor` + `Engine.apply_armor_change` / `apply_armor` + `armor_change` delta 的**第二条体力轴**（伤害在 `life_decrease_on` 先扣护甲再扣体力），**不是** `Timing`——没有"护甲时机"可挂，故不进 §3.1 的时机表、也不进 `IMPLEMENTED` / `ENUM_ONLY` 四轴计数）。**虚拟牌牌面的效果侧指定**（yijiang-2014-round2 票 06 / W6）也已解封：它是 `src/sgs/skills/virtual.py:transformed_card` 的两个可选参数 `suit` / `color`（缺省 `None` = §16.3 的派生、逐字节不变；给了 `suit` 就由 `color_of_suit` 派生颜色、**点数仍继承来源牌**，牌面覆盖**不进 id**）——**不是第六种原语**（五种原语都不产生"牌面"这个量，故只是一条构造器参数），首个消费者 = 界沮授【渐营】②「此牌花色视为与上一张牌花色相同」。同票的 `src/sgs/skills/active.py:ActiveSkill` 还加了 `hooks`（缺省空）：一条 `SkillDef` 可以同时带钩子与 A 族流水线（界【渐营】①+②），因为同 id 的两条声明会被 `CATALOG` 的字典推导**静默覆盖** |
| 只有枚举位 | `Timing` 里有名字，但没人派发、没有流程 | **废除 / 恢复槽位的时机**（「废除前 / 废除后」在补充一手里有名，`Timing` 里没有——`Engine.abolish_slots` 只做事件本身，不派发时机）；其余见 `sgs.timing.ENUM_ONLY`（8 个；**减体力上限**的 `MAXLIFE_DECREASE_*` 已于 bingshi-shi-zhonghui 票 06 解封，见 §3.5） |
| 已解封 | 有帧 / 钩子 / 步骤 / 状态位，能被技能用 | **标记**（`Player.markers` + `Engine.add_marker` / `remove_marker` + `marker_change` delta，账本 L800；首批载体 = 神诸葛亮【狂风】【大雾】/ 神关羽【武魂】，雷包【镇骨】用同一机制做"欠账到点结算"；**标记自身效果**自 lei-shenganning 票 94 起接线、zhujun 票 02 起带**进度位段** `Marker.payload`（`int`，缺省 0；`Engine.add_marker(..., payload=…)` 写初值，同键合并**不动**它；**不发 delta、不进展示载荷、不进解析缓存键**——整肃的"用了哪几张牌"就住这里）：`Marker.effect` 指向一个效果定义（`carrier = CarrierKind.MARKER`，在 `CATALOG` 里登记但**不是任何角色拥有的技能** ⇒ 武将面 / 技能按钮区都不列它）⇒ `resolve_instances` 以 `SkillSourceKind.MARKER` 产出实例，**不受技能失效影响**，寿命 = 2018 口径的通则（来源阵亡 / 来源失去产生它的技能 / 目标阵亡都清，**无逐技能开关**；shan-baozuoci 票 01）；首个载体 = 神甘宁【劫营】的「营」（`hero.shen_ganning.jieying_mark`，票 01））；**横置**（`Player.chained`）；**翻面**（`Player.flipped` + 「回合开始前」跳过整回合，移动版界曹仁【据守】是首个载体）；**状态位写入口的事件派发**（chenqun-guyong 票 03 / W2：`Engine.set_flipped` / `Engine.set_chained` 惰性派发 `STATE_FLIPPED` / `STATE_CHAINED`——事件排进 `Engine._state_pending`、下一条 `_step` 开头用不压栈的临时帧派发；值变了才算事件、幂等写不算、「回合开始前翻回正面」算；无注册实例时零记录）；**废除 / 恢复槽位**（lei-batch 票 02 立、lukang-mobile 票 03 改成**逐槽**：`Player.sealed_zones` 只存 7 个槽 id（判定 `judge_1..3` + 装备四槽），`Engine.abolish_slots` / `restore_slots`（**一次调用 = 一个废除事件**，槽里牌按来源区分组先强制弃置、再落封印；`judge` / `equip` 两词只是读取面的整区兼容名 = 该区槽全封）；读点 = `check_targets` 的装备牌与延时锦囊两条系统规则、`put_equipment_card`、闪电转移；首个载体 = 雷包·张绣【雄乱】（一次废 7 槽））；**`TURN_START` 的帧外派发**（夏侯渊【神速】：`_turn_start` 改走 `_dispatch_phase_body` + 一次性清理闸）；**`GAME_START` 的帧外派发**（票 03：`_start` 改走 `_dispatch_phase_body` + `_started` 派发完才置真 ⇒ 钩子可停可续；L0 帧 `source=None` / 记录 `actor=None`，无钩子时记录逐字节不变）；**`MAXLIFE` 的加 / 减两侧事件帧**（wuming 票 04 加侧：`Engine.raise_hp_max` 推帧 + `MAXLIFE_INCREASE_BEFORE/AFTER` 解封；bingshi-shi-zhonghui 票 06 减侧：`Engine.reduce_hp_max` 也压同一张帧 + `MAXLIFE_DECREASE_BEFORE/AFTER` 解封，E1 见 §3.5）；**拼点**（huo-taishici-xunyu 票 03：`RANK_COMPARE` 帧 + `RANK_COMPARE_ON` / `RANK_COMPARE_RESULT_AFTER` 解封 + 新 `MoveReason.PINDIAN` + `pindian` delta；首个载体 = 火包·OL 太史慈【天义】、荀彧【驱虎】）；**声明级流水线的主动入口**（yijiang-2014-round2 票 20：`SkillDef.flow` + 加载期 `register_activation` ⇒ 非 A 族的技能也能在出牌阶段作为主动入口，清单 / 校验 / 执行三处读同一条流水线；首个载体 = 【激将】的「出牌阶段主动使用【杀】」侧。登记面见 §3.9，**不是**第六种原语）；**觉醒条件的「视为满足」位**（shiji-zhi 票 01：用户 2026-11-14 裁定"觉醒技分成觉醒条件与判断是否觉醒的时机两半"——`Engine.satisfy_awakening_condition(seat, skill_id)` 只在 per-instance 的 `skill_state` 上置 `_CONDITION_SATISFIED`（位 23），**不结算、不压帧**；读点在**条件侧**（`awakening._awakening_verdict`）：四条觉醒技的条件函数先由它**恒判「时机」**（帧事件的来源座位 == 持有者本人：阶段体帧的 `source` 是回合角色、伤害帧的 `source` 是伤害来源），符合后才看这个位——位只让**觉醒条件**那一半成立（不在 `_matching_hooks` 里整条旁路：那样会连时机一起跳过，2026-11-14 用户报障）；`_mark_awakened` 在真正觉醒时清位。首个载体 = 神郭嘉【辉逝】。它不是第六种原语：只是"条件谓词的旁路位"，不新增时机 / 步骤 / 帧）；**蓄力点池（蓄力技 X/Y）**（zhugejin-sp-mou 票 00）：`Player.charge_points`（座位级计点池，**不分技能 / 来源**）+ `Engine.gain_charge` / `spend_charge`（唯一两个写入口，同一道 `min(points, cap)` 夹取：到上限零变化、付不起拒绝）+ `charge_point` delta（公开面）+ 声明面 `ChargeDecl(x, y, cost)`（数据侧 `HeroSkill.charge` 与代码侧 `SkillDef.charge` 逐值对账）+ 目录查询 `sgs.skills.charge_capability`（上限 = `ceil(Σy / 2**k) + charge_cap_bonus`，**现算不存**；两个修正写入口 `reduce_charge_cap` / `increase_charge_cap`；没有蓄力技 ⇒ `None`）。开局按 Σx 播种（`Engine._start`，不压帧、不发 delta）；获得 / 失去蓄力技由 `grant_skill` / `_skill_gone` 调（失去时点数**夹到新上限**、失去全部归 0）；失效**不减**上限（`include_suppressed=True`，与标记的"失效 ≠ 失去"同口径）。**不是第六种原语**：状态位 + 派生读口（与 `Player.armor` 同姿态），也没有新 `Timing`。首个载体 = 谋诸葛瑾【弘援】（`ChargeDecl(1, 3, 1)`；票 02）。****座位级「整局使用 / 打出牌张数」事实**（框架票 03：`Player.used_or_played_ever`，写点 = **全牌入口** `Engine.start_use` / `Engine.play_card` 各 +1，两入口互斥 ⇒ 一次动作恰好 1 张、多源转化仍算 1；**不发 delta、不进 `PlayerView` / `PlayerPublic`**，与 `damage_taken_ever` 同姿态 ⇒ 47 条金录像逐字节不变。**它不是时机**：`USE_ON_USE` / `PLAY_ON_PLAY` 只在自己的牌上派发、还要过条件，而 X 是"整局累计、与技能实例在不在无关"——要"每次使用 / 打出都必被通知"就**读这个座位事实**，别指望钩子面。首个消费者 = 骆统【勤政】）；**「按牌名从牌堆取一张」**（框架票 03：`Engine.take_named_card_from_deck(frame, *, names, to_seat)` —— 候选 = 牌堆里**牌面名**落在 `names` 的牌（按牌堆顺序排定），抽哪张由专用子流 `deck_search`（`src/sgs/engine/rng.py:DECK_SEARCH_SUBSTREAM` + `deck_search_stream`，**懒取**）定，随后经 `move_in_frame`（`reason = PUT` = 本仓「获得」口径）进手牌；**无候选 ⇒ `None` + 不落记录 + 不消耗随机位**。技能层**拿不到 rng**（`tests/test_source_discipline.py` §1），故这类"随机取牌"一律走引擎入口；用户 2026-11-14 签 Q4 = 均匀随机）；**「随机挑一张座位上的牌」**（shiji-yong-shenmachao 票 04：`Engine.random_card_of(seat, *, zones=(HAND, EQUIP))` —— **只选不搬**：候选按 zone 声明序 + 区内牌序排定、由专用子流 `random_discard`（`src/sgs/engine/rng.py:RANDOM_DISCARD_SUBSTREAM` + `random_discard_stream`，**懒取**）抽签，返回牌 id 或 `None`（池空 ⇒ 不派生、不消耗随机位）；搬牌由技能侧经 `move_in_frame` 做，故"抽到哪张"必须**先存帧私有再搬**。首个载体 = 神马超【霆威】【4】"随机弃置一张牌"）|

| 已解封（**失效的到期条件**） | 失效记录的作用域从"只有回合末"扩到"本回合内**直到某事件**"：`SkillSuppressionScope.UNTIL_BLACK_DISCARD` + `src/sgs/engine/game.py:clear_suppression`（解除写入口，落 `suppressed=False` 并带作用域）+ 到期监听 = 搬牌原语置 `GameState.black_card_discarded`、`src/sgs/engine/game.py:_flush_expired_suppressions` 在下一条 `_step` 开头收口 | 首个载体 = 锋·关羽【义云】丙（feng-guanyu 票 05）。既有 `TURN` 载体（【义绝】/【铁骑】）行为不变；回合末仍兜底清（"本回合"是上限） |
| 已解封（**失效的跨回合作用域**） | 第二档到期条件：`SkillSuppressionScope.UNTIL_OWN_TURN_END` = 撑到**被失效者本人的下个回合末**。两处落点：`suppress_skills(..., scope=..., sticky=...)` 的 `sticky`（施加时它正是当前回合角色 ⇒ **本次**回合末先跳过一次，记录上的簿记位）与 `src/sgs/engine/game.py:_clear_turn_effects`（回合末只对**正在结束回合的那个座位**清这一档、别的座位原样留着；`sticky` 翻回 `False` 时记录留着） | 首个载体 = 始计篇-勇包·神马超【霆威】的【1】（shiji-yong-shenmachao 票 01 / 02）。既有 `TURN` / `UNTIL_BLACK_DISCARD` 两条载体行为逐字节不变；「下个回合」= 用户 2026-12-03 裁的读法 2（该角色**下一个回合的回合结束时**） |
| 已解封（**昂扬：可刷新的限定技**） | 限定技的"整局已用"位首次有了**清位**入口：`src/sgs/skills/catalog.py:refresh_limited_skill(state, seat, skill_id)`（与 `mark_limited_skill_used` 完全对称：只清 `_LIMITED_USED`、按存活实例解析、不是限定技 / 本来就未用 ⇒ `False`、不发 delta 不进记录流）。"什么时候刷新"由技能侧自己记（激昂位住 `skill_state` 的 per-instance 位段，样板 = 【义云】的花色位段） | 首个载体 = 神马超【寂灭】（shiji-yong-shenmachao 票 01 / 03）：驭雳 ①② 两项都执行过 ⇒ 立刻刷新；寂灭结算完把两位归零 ⇒ 下一轮从零记。既有七条限定技零影响 |
| 已解封（**无上界的全集转化**） | 「把所有同色手牌 / 所有手牌当一张牌」这类转化的来源张数**没有上界**，塞不进 7 张的派生编码（派生 id 是 53 位整数里的位置编码）⇒ 改由 `src/sgs/skills/virtual.py:allocate_virtual_id` **按局分配** id（保留带 `UNBOUNDED_ID_BAND`；护栏 = `derived_id_ceiling` 必须小于带下界，越界即抛），构造走 `src/sgs/skills/virtual.py:collective_transformed_card` + `collective_sources` | **与"先枚举候选、再提交来源集合"的转化互斥**：全集转化只有一组来源，故**不产生组合枚举**（候选恒 1 条）；首个载体 = 自制包·锋·关羽【单骑】（feng-guanyu 票 03）。既有派生路径一字不改 ⇒ 47 条金录像逐字节不变；形状表那一行随首个载体落地补 |
| 已解封（**「视为拥有技能」= 派生技能来源**） | `SkillDef.derived_skills` + `SkillSourceKind.DERIVED`：解析层在基础实例之上按 `(state, seat)` 纯谓词产出 B 的实例，派生层不进缓存；A 被**失效** ⇒ B **同步无效**（实例仍在、状态保留；`SkillSource.source_suppressed`），A **失去** ⇒ B 失去（`prune_skill_state` 清状态）；**同座位派生**的 B 照常可被单独失效 / `lose_skill` / 复制。**附随形态**（bingshi-shi-lusu 票 01）= `DerivedSkill(..., targets=…)`：B 产在其他角色身上，来源侧带 `source_owner` / `source_skill_id`；到期由 `GameState.attached_skills` 记录 + 目标座位 `TURN_START` 的 sweep 兑现。**附随技能不受持有者座位级失效影响**（只随源头存亡，用户 2026-12-19 裁定，`06` §5.70） | 首个载体 = 夏侯霸【豹变】（sp1-xiahouba 票 01/02）；附随形态的框架 = bingshi-shi-lusu 票 01（首个下游载体 = 势鲁肃【好施】，另一票）；47 条金录像逐字节不变 |
| 已解封（**事件来历链：`Frame.origin`**） | 每个结算帧记「压出它的那一帧」（帧私有、不进记录流；`repr=False, compare=False` ⇒ `Frame` 的 `==` / `repr` / `FrameRecord` 逐字节不变），两个读口：`src/sgs/engine/game.py:proximate_cause(frame, kind)` = **最近的同类祖先事件**、`:caused_by(frame, event)` = **在不在那次事件的子树里**。「因此 X」类效果按牌面语义二选一：直接致因（「若其因此进入濒死状态」）读前者、子树（「因此失去牌 / 摸牌」）读后者 | 首个载体 = SP武将组2·移动版诸葛恪【黩武】（sp2-zhugeke 票 01 / 框架票 02）；口径与零影响见 `06` §5.67、`GLOSSARY.md`「事件来历」「近来历」；47 条金录像逐字节不变 |
| 已解封（**转化声明带触发段**） | `ConversionSkill.hooks`：一条转化技能可以在**同一条声明**上挂触发钩子——`conversion_skill_definitions()` 把它们并进同一个 `SkillDef.hooks`（缺省空 ⇒ 既有转化声明逐键不变）。为什么必须是加法：同 id 的两条 `SkillDef` 会被 `CATALOG` 的字典推导静默覆盖，而"转化入口 + 濒死自救（`CandidateScope.PEACH`）"只有 `CONVERSION_SKILLS` 那一趟给得了（`near_death_conversion_offers` 只遍历它），散装 `SkillDef` + `CANDIDATES` 修饰器的形状会丢掉 PEACH 档 | 首个载体 = 界董卓【酒池】②（`src/sgs/skills/heroes.py:CONVERSION_SKILLS` 里那条 `jie_dongzhuo_mobile` 声明 + 同文件的 `_jie_jiuchi_dampen`）；断言 `tests/test_hero_transform.py::test_a_conversion_declaration_can_carry_a_forced_hook`、`tests/test_hero_lin.py::test_jie_jiuchi_is_the_same_conversion_plus_a_forced_hook` |
判定完：

- 已解封 ⇒ 按第 2 节选形状，正常做；
- 只有枚举位 / 无 ⇒ **C1 停**，产出架构缺口票（缺哪个原语、为什么现有五种组不出来、还要动哪些共享文件）。

## 6. 更新触发（谁改这张表）

新时机 / 新接缝 / 新修饰点 / 新询问 / 新帧型 / 新区域 / 新步骤类型 / 新显示组件种类 /
**新的步骤可见性步骤 / 新卡牌解析步骤**，或某个机制从"枚举位"被
解封——**落地那张票**顺手改对应小节；`tests/test_skill_authoring_docs.py` 会反向核（漏登记即红）。
新增可见性步骤时还要跑 `tools/dump_public_surface.py --check` 并登记那一行（§3.13）。

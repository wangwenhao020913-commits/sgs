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
| **附随技能**（主技能把效果延伸到**其他角色**） | 「令一名其他角色视为拥有技能『好施』…直到你的下个回合开始」 | bingshi-shi-lusu 票 01 的框架：`DerivedSkill(..., targets=…)` + `Engine.attach_skill` / `detach_skill` + `GameState.attached_skills`（记录带来源 / 到期 / `payload`）。`targets` 缺省 `None` = 同座位（上一行，夏侯霸）；非空 = 按局面现算目标座位（静态目标直接算；运行期目标用 `sgs.skills.attached_holders` 读记录）。到期 = 目标座位的 `TURN_START`（`turn_seq` 判据，钩子派发**之前**；自然 / 额外回合都算），**不靠主技能钩子**；效果里的「你」= 来源持有者（回调读 `frame.data["skill_source_owner"]`）。首个下游载体 = 势鲁肃【好施】（另票） |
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

## 3. 封闭集登记表（审计测试核这张表）

新增成员时**必须**在这里加一行归属；漏登记 = `tests/test_skill_authoring_docs.py` 红。

**per-instance 位段（`skill_state`）不在这几张表里**——它是"同一个 `int` 的位分配"，不是时机 / 接缝 /

步骤类型。两张口径互补：

- **人读的总表** = `src/sgs/skills/hero_bingshi_shi.py` 的模块 docstring（位段归属 + 教训）；
- **机械真源** = `tests/test_hero_skill_state_bits.py` 的 `_BITS`（AST 扫源码 ↔ 登记表双向核对 +
  两两不重叠 + 只许阶段掩码自己的分量落进 `_PHASE_STATE_MASK`）。**新增一条"要记住一件事"的
  技能位就必须登记一行**，否则审计红；下一段的起点写在那张表尾注里（今天 **129**）。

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
| `PHASE_DRAW` | 摸牌阶段（英姿、突袭、裸衣、恂恂） |
| `PHASE_DISCARD_START` | 弃牌阶段开始（克己） |
| `PHASE_DISCARD_END` | **弃牌阶段结束时**（神周瑜移动版【琴音】= 首个载体，huo-shenzhouyu-mobile 票 03）：与 `PHASE_FINISH` 同一条惰性派发（`_dispatch_phase_body`）；帧私有 `discard_phase_hand_discards` = 本阶段弃牌步实际弃置的手牌数，钩子条件读它 |
| `PHASE_DRAW_END` | **摸牌阶段结束时**（神诸葛亮【七星】② = 首个载体，huo-shenzhugeliang 票 03）：`_phase_draw_end` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，记录流不变）。被【兵粮寸断】跳过的摸牌阶段**不经过本步** ⇒ 这个时点整段不存在、挂在上面的技能不触发 |
| `PHASE_FINISH` | 结束阶段（闭月、观星二段、诛害、勤学二段） |
| `PHASE_PLAY_START` | **出牌阶段开始时**（yijiang-2014-round2 票 20：【激将】的机械锁 = 首个载体）：`_phase_play_start` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，**记录流逐字节不变**——它此前只记时机、从不派发）。帧 `source` = 当前回合角色（`actor=_TURN_SEAT`），故"这是**我的**出牌阶段"读 `source == MATCH_OWNER_KEY`。**复位段（阶段位 / `slash_in_play_phase` / 上一张牌 / 诈降 / 天义）每次进本步都无条件跑**，本步**没有**"只跑一次"的闸（与 `TURN_START` 的 `turn_start_reset` 不同）⇒ 挂在这里的钩子不许依赖「本阶段」事实：会提问（挂起）的钩子一挂起，续跑就是**重入本步**、复位段再跑一遍，把这次钩子刚落下的这些事实抹掉。要让本时机能安全承载提问型钩子，先给复位段加一把「复位只跑一次」的闸（那是引擎语义改动，另开票，别在技能票里顺手加）。被【乐不思蜀】跳过时**本步照进**（复位照样跑），只是不派发 ⇒ 这个时点整段不存在、挂在上面的技能不触发 |
| `PHASE_PLAY_END` | **出牌阶段结束时**（韬·曹操【倡义】= 首个载体，tao-caocao 票 02）：`_phase_play_end` 改走 `_dispatch_phase_body`（惰性：没有注册实例时只落一条时机记录，记录流不变）。**"本阶段"作用域的清理排在本步之后**；被【乐不思蜀】跳过的出牌阶段**不经过本步** ⇒ 这个时点整段不存在、挂在上面的技能不触发（与【兵粮寸断】跳摸牌阶段的 `PHASE_DRAW_END` 同一口径） |
| `TURN_END` | 回合结束（博图；势钟会【肆恣】= 每个座位的回合末都结算的**强制**段——先摸后失、按座位环失体力，帧私有游标保证重入不重复） |
| `DAMAGE_TAKE` | 受到伤害时（**风包【狂骨】的距离定格**：造伤后的效果要按「扣减体力前」的场况判，而濒死 / 死亡结算夹在两者之间——死者的装备技 / 义从类距离修饰器已不再解析，现算会低估 1。它是扣减体力前**最后一个派发点**） |
| `DAMAGE_BEFORE_START` / `DAMAGE_START` | **伤害结算开始前 / 开始时**（L7 的 0) / 1) 两步；yijiang-2011-xusheng-chunhua 票 90 解封，首个载体 = 张春华【绝情】。派发点 = `src/sgs/engine/steps.py:damage_before_start` / `damage_start`（`DAMAGE_STEPS` 的前两步），**惰性**：没有注册实例时连一条记录都不落。**这是唯一能"整段改写伤害事件"的挂点**——钩子写 `damage_rewritten` + `damage_replacement_amount`（两个帧私有槽，见 `src/sgs/state/models.py:DAMAGE_REWRITTEN_KEY`），引擎会跳过本帧其余步骤、另压一条 `LIFE_DECREASE` 帧（无来源、不碰护甲、不 `note_damage_*`、不传导）。它**不是** `Tag.PREVENTED`：防止是"数值减为 0、事件仍在"（规则 §4.14 L396–L401）。金额取 `src/sgs/effects/modifiers.py:damage_base_amount`（`伤害值基数`，不含"造成伤害时 / 受到伤害时 +N"） |
| `DAMAGE_DEAL` | **造成伤害时**（L7.3 = 规则 §4.14 的时机 2)）：派发点 `src/sgs/engine/steps.py:damage_deal`（`actor` = 伤害来源；本帧逐点的四个帧私有键在这里重置）。官方规则集第四章把「造成伤害时❶/❷」定为**每次伤害事件能发动一次**。首个**武将**载体 = 马谡【制蛮】（yijiang-2011-chengong-masu 票 02：防止此伤害 + 获得其场上的一张牌）；装备侧既有【寒冰剑】/【麒麟弓】 |
| `DAMAGE_AFTER_TAKE` | 受到伤害后（奸雄、反馈、遗计、刚烈、忘隙、耀武）——**注意 `per_point`**。**纯表现段的首个加伤载体 = 势钟会【肆恣】**（bingshi-shi-zhonghui 票 09 窗口 1）：`forced=True` + `announce_only=True`，条件 = 窗口生效 ∧ 这次伤害的渠道牌是【杀】族（与 `DAMAGE_BASE_AMOUNT` 修饰器同一条判据），handler 只调 `host.announce_skill` ⇒ 公告的是「+1 已经烘进这次伤害的数值」，不改任何结算、不多落时机记录 |
| `DAMAGE_AFTER_DEAL` | 造成伤害后（忘隙、潜心、狂骨）——**注意 `per_point`** |
| `LIFE_DECREASE_AFTER` | 失去体力后（诈降；势钟会【挟志】读帧私有 `LIFE_DECREASE_HP_LOSS_KEY`，护甲全吸收 = 0 不触发、`per_point=False` 逐事件一次，票 10） |
| `MOVE_AFTER` | 失去牌后（连营、枭姬、清俭） |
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
| `Player.charge_cap_halvings` | `src/sgs/engine/game.py:reduce_charge_cap` | `src/sgs/skills/catalog.py:charge_cap`（⇒ `charge_capability` 的 `cap`） | **不清**（本局累计）；不是"加式"而是**派生上限的修正**：`cap = ceil(Σy / 2**k)`；座位组件仍是既有的「蓄力点：X/Y」（上限 0 不画），**不**声明 `SkillDef.badge`（谋刘备【章武】② 是首个写入者，mou-gong-zhi-mouliubei 票 03） |

这三格技能级加式 + 蓄力上限修正都**不发 delta / 不进 `PlayerView` / 记录流**（回放按同一条
技能动作重建）。座位组件由 `tools/sgs_web/projection.py:seat_hero_tags` 的通用派生量段现算
（次序：临时 → 永久手牌 → 永久攻击 → 登记表产物），**不**声明 `SkillDef.badge`——它不是
某一条技能私有的事实。

新增「手牌上限 +N」/「攻击范围 +N」的效果**一律**写那三格、走那两个读点，不要在技能层另算
一份：攻击范围是目标合法性的共享入口（`check_targets` 与 13 处 `targets_within_attack_range`
调用点都只读它），抄第二份就会漏站点。新增「蓄力点上限被修正」的效果**一律**写
`charge_cap_halvings` + `reduce_charge_cap`：上限的唯一读点是 `charge_cap`，别在技能层自己
乘除（`gain_charge` / `spend_charge` / `_trim_charge_pool` 都读同一个 `cap`）。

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

### 3.7 步骤类型

| 步骤 | 短名 | 用途 |
|---|---|---|
| `PickCards` | `cards` | 选牌（`lo`/`hi`/`zones`/`face`/`card_types`/`slot_kinds`/`suits`/`exclude_cards`；`suits` = **花色白名单**，sp8-liuyan 票 04 加：刘焉【立牧】/ 界【国色】的「一张方块牌」靠它把源牌步收窄，清单 / 校验器 / 执行器读同一份过滤） |
| `PickSeats` | `seats` | 选角色（`pool` 可依赖前序答案） |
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

### 3.10 未落文档的框架能力（缺口登记）

这三条**已经在代码里活着**，但 `开发文档/` 与 `docs/` 都没有对应记载——它们是"框架有心跳、
文档没跟上"的登记，不是示范。写到它们时：(a) 读下面点名的符号；(b) 不许另写一份；(c) 语义
有歧义就按 §4 的 **D1 停**、开裁定票。补齐后把该行挪进对应的 §3.x 表、本节删掉。

| 能力 | 落点 | 状态 | 缺口 |
|---|---|---|---|
| 转化清单**逐张置灰**（源牌级 / 产物级） | `src/sgs/skills/heroes.py:unusable_transform_sources`、`src/sgs/skills/heroes.py:conversion_product_types`、`src/sgs/skills/heroes.py:conversion_sources_by_product`；判据共用 `src/sgs/effects/actions.py:check_usable` | 已实现（table-ux-overhaul 票 12） | 源牌级 = 这张源牌的**所有产物都不可用**才置灰，**灰的仍进 `options`**（同时进 `StepPool.disabled`）、不删行；产物级 = 牌名步按 `check_usable` 整条判（空城 ⇒【杀】灰、满血 ⇒【桃】灰） |
| 座位步的**动态上下界** `SeatBound` | `src/sgs/skills/flow.py:SeatBound`、`src/sgs/skills/flow.py:_seat_bounds` | 已实现（yijiang-2014-round2 票 18 / P9） | `04` / `06` / 本文件都没有这一节；执行器 / 校验器 / 预览清单三处共读它，别各写一份。目标由牌名决定时 `lo=0` ⇒ 清单不下发该步、或标 `StepPool.max = 0` 自动跳过 |
| 「这张牌此刻能不能用」`check_usable` | `src/sgs/effects/actions.py:check_usable`（`require_targets=` 两档） | 已实现（票 12 扩） | 新写同类判据**应当读它**，不许各自重写一份；语义口径未落文档 |

### 3.11 显示组件登记表

**要不要显示组件由用户点名，本表只登记**——"什么技能需要组件"没有硬标准（Q4 宽版：技能记了
什么就显示什么，票面第 5 问写一句"有 / 没有"）。本表回答的是：已经有组件时它属于哪一类、走哪条
通道、**加一档**要落齐哪几处。

| 类别 | 落点 | 通道 | 可见性 | 今天谁在用 | 加一档要落齐哪几处 |
|---|---|---|---|---|---|
| **小窗口类** | 武将块上的常驻状态标签（`seat-view.js:fillHeroTags` → `.hero-tag` chip；没有标签整块隐藏） | `players[].hero_tags`，每项 `{tag, label[, parts][, card]}`：`label` 恒为纯文本，`parts` 只在需要**逐段上色**时出现（每段 `{text, tone?}`，`tone` ∈ `red` / `black`，取 `tools/sgs_web/display.py:SUIT_LABELS` 这唯一一份花色→颜色表），`parts` 的文本拼起来恒等于 `label`；`card` 只在**标签要附一张牌面**时出现（`display.card_payload` 的形状，悬停 = 与武将牌上的牌区**同一个** `showCardPreview`）；**不进** `PlayerView` / `PlayerPublic` / 记录流 | 公开 | 手牌上限+N（通用派生量，不属于任何一条技能）、**手牌上限永久+N / 攻击距离永久+N（票 03 的另两条通用派生量，与手牌上限+N 同一个投影函数、同一条刷新通道）**、裸衣两版、勤政、渐营两版、博图、父荫、雄乱、义绝、铁骑、武翊、**义云（一条技能两条 spec：自己座位画记录的花色 / 目标座位画失效标记；`BADGE_PROVIDERS` 的值是一**组** spec）**、**连营（qunying 票 01：两条"下一张牌"待生效位合成一条标签「连营下一张牌：无限制 / 横置目标 / 无」，恒显）**、**舌剑（qunying 票 05：牌堆顶的牌对所有人可见 ⇒「舌剑：<点数><花色符号><牌名>」常驻，带 `card` 供悬浮卡面预览）**、**整肃（huangfusong 票 03 / zhujun 票 02：「整肃-擂进 / 变阵 / 鸣止」，挂在**标记持有者**的座位上——一枚任务一条 chip，授予者身上没有；zhujun 起声明在**标记自身效果**的定义上，不是授予技能的声明上）**、**智迟（yijiang-2011-chengong-masu 票 01：读 `Player.zhichi_active`，未生效不画、失去技能由 `SELF` 实例闸自动消失）**、**肆恣（bingshi-shi-zhonghui 票 09：「肆恣 X」= 剩余回合数，额外分支加「（额外）」；读技能侧的 `sgs.skills.active:sizi_window`，未激活不画）**、**挟志（bingshi-shi-zhonghui 票 10：「挟志：出杀次数 +N」= 永久加成的累计值，N=0 不画；读座位字段 `Player.xiezhi_slash_bonus` 的公开读口 `src/sgs/skills/hero_bingshi_shi.py:xiezhi_slash_bonus`；手牌上限那半由通用派生量「手牌上限永久+N」画一次，**不重复登记**）** | ① `BadgeKind` 加成员（闭集，`tests/test_web.py` 的审计用例写死成员集合，加成员必须同票改它）；② 声明面：A 族写 `ActiveSkill.badge`、L 族写 `PhaseBodySkill.badge`，其余声明直接写 `SkillDef.badge`；③ `sgs_web.projection.BADGE_PROVIDERS` 按 **skill id** 登记构造器（键集与"声明了 `badge` 的 skill id 集"**强制相等**——漏登 = 标签永远不出现，幽灵登记 = 画一条没人声明的东西）；**键可以是标记自身效果的定义 id**（zhujun 票 02：`hero.huangfusong.zhengjun_mark` / `hero.zhujun.houfeng_mark`）——那种标签画在**标记持有者**的座位上、由"这枚标记在不在"决定，且 `display.seat_display` 会按**同一条声明**把这类标记从 `players[].markers`（标记 chip）里过滤掉，故同一个任务不会在座位上出现两次（判据读 `CATALOG[marker.effect].badge`，不认技能名）；④ 需要上色时前端消费 `parts`；⑤ 票面 + `06`（§5「程序化约定与偏离一手」）登记 + 本表；⑥ **刷新通道**：`projection.PAYLOAD_KEYS` 的 `("player", "hero_tags")` 是 `fact`（`display_fact_values` 逐步骤采样、随 `display_facts` 下发）——**漏了它，标签只能在 `commitView`（= 下一次询问）才刷新**（ui-live-refresh 票 02 的报障就是它） |
| **座位计点组件（蓄力点）** | 武将块上的常驻一格「蓄力点：X/Y」（`seat-view.js:chargeRow` → `.charge-row` / `.charge-tag`；上限为 0 时一个节点都不加） | `players[].charge` = `{points, cap} | null`，由 `projection.PAYLOAD_KEYS` 的 `("player", "charge")` 以 `fact` 通道逐步骤采样（`cadence="step"`）：`points` = `Player.charge_points`，`cap` = `sgs.skills.charge_capability` 现算的 Σy；**不进** `PlayerView` / 记录流（`PlayerPublic.charge_points` 是 `exclude`），变化另发 `charge_point` delta | 公开（座位卡上人人可见） | 谋诸葛瑾【弘援】（`ChargeDecl(1, 3, 1)`，zhugejin-sp-mou 票 00 / 02；`hero.mou_zhugejin.hongyuan`） | ① 数据侧 `HeroSkill.charge` + 代码侧 `SkillDef.charge`（加载期逐值对账，两半都必写）；② `Player.charge_points` + `charge_point` delta（公开面 ⇒ `_DELTA_PAYLOAD_RULES` 记 `PUBLIC`、`_DELTA_SUBJECT_FIELD` / `ENGINE_LEVEL_FACT_CLASSES` / `tests/test_m5_no_leak.py` 各登记一行）；③ 唯一两个写入口 `Engine.gain_charge` / `spend_charge`（同一道 `min(points, cap)` 夹取）+ 开局播种 `_seed_charge_pools`（无 delta）+ `grant_skill` / `_skill_gone` 的运行期调整；④ 目录查询 `sgs.skills.charge_capability`（明哲 ① 与"付不起"共用）；⑤ 本表的载荷键 + `PAYLOAD_KEYS` 刷新通道 + 前端一格；⑥ 票面 + 账本登记 + 本表。 |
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

### 3.12 同一时机的激活档 `SkillDef.dispatch_tier`（票 91）

同一时机的"选先后"面按**档**分组（`_dispatch` 的 `tier = min(candidate.tier …)`），而档由
**载体**派生（武将 0 / 装备 1 / 使用牌 2 / 标记 3 / 牌标签 4 / 遗物 5）。`:attr:SkillDef.priority_class`
是修饰器链序，**激活结算**读的是 `SkillDef.activation_tier`——它等于载体档，除非声明了
`dispatch_tier`。

什么时候写它：**载体与"这些段该排哪一档"不是一回事**——今天唯一的形态是标记自身效果。
整条标记效果按载体排在最后一档（连续型加成本来最后叠加），但标记也可能携带**一次性强制段**
（首个载体 = 界徐盛 / 徐盛【破军】的「当前回合结束时，其获得武将牌上的牌」）。那段牌面写在这个
座位自己的回合末 ⇒ 与它**自己的武将技能段并列**、由玩家选先后，故声明 `dispatch_tier=HERO`。

不写它 = 既有行为逐字节不变（`tests/test_timing.py` 的
`test_a_marker_effect_can_declare_the_hero_tier_for_the_order_face` 两个分支就钉这个差）。

**第二个载体族 = 整肃的两条奖励段**（zhujun 票 02）：`hero.huangfusong.zhengjun_mark` 与
`hero.zhujun.houfeng_mark` 都声明 `dispatch_tier=HERO`。两枚整肃标记可以同时挂在**同一个人**
身上（一个来自皇甫嵩的【整军】、一个来自朱儁的【厚俸】），于是那个座位在
`PHASE_DISCARD_END` 上有两条**同座位、同时机、同档、都不可放弃**的强制段 ⇒ 派发环
（`open_mandatory >= 2`）出那张"选一条发动"的面（**没有 Pass**）；选完一条后重新收集，
剩下那条是唯一强制段 ⇒ 不问、直接跑（"然后立刻自动发动"）。

生命周期是**派生式**的：每帧投影现算，没有"清除事件"、没有新 delta——记录一清，下一次投影里
那个标签就没了。小窗口类的两条"何时不画"闸门：`SELF` 档要求实例真在 `resolve_instances` 里
（失去 / 失效 ⇒ 不画），`ANY_SEAT` 档由构造器自己从引擎读口判"生效中"（投影侧不做座位判断）。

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
只是标签拼成「技能名·来源武将」、点选走同一个 `activateCard`。生产 `CATALOG` 在本票里零载体，
首个载体 = 03 的势鲁肃【好施】附随技。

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
| 已解封 | 有帧 / 钩子 / 步骤 / 状态位，能被技能用 | **标记**（`Player.markers` + `Engine.add_marker` / `remove_marker` + `marker_change` delta，账本 L800；首批载体 = 神诸葛亮【狂风】【大雾】/ 神关羽【武魂】，雷包【镇骨】用同一机制做"欠账到点结算"；**标记自身效果**自 lei-shenganning 票 94 起接线、zhujun 票 02 起带**进度位段** `Marker.payload`（`int`，缺省 0；`Engine.add_marker(..., payload=…)` 写初值，同键合并**不动**它；**不发 delta、不进展示载荷、不进解析缓存键**——整肃的"用了哪几张牌"就住这里）：`Marker.effect` 指向一个效果定义（`carrier = CarrierKind.MARKER`，在 `CATALOG` 里登记但**不是任何角色拥有的技能** ⇒ 武将面 / 技能按钮区都不列它）⇒ `resolve_instances` 以 `SkillSourceKind.MARKER` 产出实例，**不受技能失效影响**，寿命 = 2018 口径的通则（来源阵亡 / 来源失去产生它的技能 / 目标阵亡都清，**无逐技能开关**；shan-baozuoci 票 01）；首个载体 = 神甘宁【劫营】的「营」（`hero.shen_ganning.jieying_mark`，票 01））；**横置**（`Player.chained`）；**翻面**（`Player.flipped` + 「回合开始前」跳过整回合，移动版界曹仁【据守】是首个载体）；**状态位写入口的事件派发**（chenqun-guyong 票 03 / W2：`Engine.set_flipped` / `Engine.set_chained` 惰性派发 `STATE_FLIPPED` / `STATE_CHAINED`——事件排进 `Engine._state_pending`、下一条 `_step` 开头用不压栈的临时帧派发；值变了才算事件、幂等写不算、「回合开始前翻回正面」算；无注册实例时零记录）；**废除 / 恢复槽位**（lei-batch 票 02 立、lukang-mobile 票 03 改成**逐槽**：`Player.sealed_zones` 只存 7 个槽 id（判定 `judge_1..3` + 装备四槽），`Engine.abolish_slots` / `restore_slots`（**一次调用 = 一个废除事件**，槽里牌按来源区分组先强制弃置、再落封印；`judge` / `equip` 两词只是读取面的整区兼容名 = 该区槽全封）；读点 = `check_targets` 的装备牌与延时锦囊两条系统规则、`put_equipment_card`、闪电转移；首个载体 = 雷包·张绣【雄乱】（一次废 7 槽））；**`TURN_START` 的帧外派发**（夏侯渊【神速】：`_turn_start` 改走 `_dispatch_phase_body` + 一次性清理闸）；**`GAME_START` 的帧外派发**（票 03：`_start` 改走 `_dispatch_phase_body` + `_started` 派发完才置真 ⇒ 钩子可停可续；L0 帧 `source=None` / 记录 `actor=None`，无钩子时记录逐字节不变）；**`MAXLIFE` 的加 / 减两侧事件帧**（wuming 票 04 加侧：`Engine.raise_hp_max` 推帧 + `MAXLIFE_INCREASE_BEFORE/AFTER` 解封；bingshi-shi-zhonghui 票 06 减侧：`Engine.reduce_hp_max` 也压同一张帧 + `MAXLIFE_DECREASE_BEFORE/AFTER` 解封，E1 见 §3.5）；**拼点**（huo-taishici-xunyu 票 03：`RANK_COMPARE` 帧 + `RANK_COMPARE_ON` / `RANK_COMPARE_RESULT_AFTER` 解封 + 新 `MoveReason.PINDIAN` + `pindian` delta；首个载体 = 火包·OL 太史慈【天义】、荀彧【驱虎】）；**声明级流水线的主动入口**（yijiang-2014-round2 票 20：`SkillDef.flow` + 加载期 `register_activation` ⇒ 非 A 族的技能也能在出牌阶段作为主动入口，清单 / 校验 / 执行三处读同一条流水线；首个载体 = 【激将】的「出牌阶段主动使用【杀】」侧。登记面见 §3.9，**不是**第六种原语）；**觉醒条件的「视为满足」位**（shiji-zhi 票 01：用户 2026-11-14 裁定"觉醒技分成觉醒条件与判断是否觉醒的时机两半"——`Engine.satisfy_awakening_condition(seat, skill_id)` 只在 per-instance 的 `skill_state` 上置 `_CONDITION_SATISFIED`（位 23），**不结算、不压帧**；读点在**条件侧**（`awakening._awakening_verdict`）：四条觉醒技的条件函数先由它**恒判「时机」**（帧事件的来源座位 == 持有者本人：阶段体帧的 `source` 是回合角色、伤害帧的 `source` 是伤害来源），符合后才看这个位——位只让**觉醒条件**那一半成立（不在 `_matching_hooks` 里整条旁路：那样会连时机一起跳过，2026-11-14 用户报障）；`_mark_awakened` 在真正觉醒时清位。首个载体 = 神郭嘉【辉逝】。它不是第六种原语：只是"条件谓词的旁路位"，不新增时机 / 步骤 / 帧）；**蓄力点池（蓄力技 X/Y）**（zhugejin-sp-mou 票 00）：`Player.charge_points`（座位级计点池，**不分技能 / 来源**）+ `Engine.gain_charge` / `spend_charge`（唯一两个写入口，同一道 `min(points, cap)` 夹取：到上限零变化、付不起拒绝）+ `charge_point` delta（公开面）+ 声明面 `ChargeDecl(x, y, cost)`（数据侧 `HeroSkill.charge` 与代码侧 `SkillDef.charge` 逐值对账）+ 目录查询 `sgs.skills.charge_capability`（上限 = 该座位存活蓄力技的 Σy，**现算不存**；没有蓄力技 ⇒ `None`）。开局按 Σx 播种（`Engine._start`，不压帧、不发 delta）；获得 / 失去蓄力技由 `grant_skill` / `_skill_gone` 调（失去时点数**夹到新上限**、失去全部归 0）；失效**不减**上限（`include_suppressed=True`，与标记的"失效 ≠ 失去"同口径）。**不是第六种原语**：状态位 + 派生读口（与 `Player.armor` 同姿态），也没有新 `Timing`。首个载体 = 谋诸葛瑾【弘援】（`ChargeDecl(1, 3, 1)`；票 02）。****座位级「整局使用 / 打出牌张数」事实**（框架票 03：`Player.used_or_played_ever`，写点 = **全牌入口** `Engine.start_use` / `Engine.play_card` 各 +1，两入口互斥 ⇒ 一次动作恰好 1 张、多源转化仍算 1；**不发 delta、不进 `PlayerView` / `PlayerPublic`**，与 `damage_taken_ever` 同姿态 ⇒ 47 条金录像逐字节不变。**它不是时机**：`USE_ON_USE` / `PLAY_ON_PLAY` 只在自己的牌上派发、还要过条件，而 X 是"整局累计、与技能实例在不在无关"——要"每次使用 / 打出都必被通知"就**读这个座位事实**，别指望钩子面。首个消费者 = 骆统【勤政】）；**「按牌名从牌堆取一张」**（框架票 03：`Engine.take_named_card_from_deck(frame, *, names, to_seat)` —— 候选 = 牌堆里**牌面名**落在 `names` 的牌（按牌堆顺序排定），抽哪张由专用子流 `deck_search`（`src/sgs/engine/rng.py:DECK_SEARCH_SUBSTREAM` + `deck_search_stream`，**懒取**）定，随后经 `move_in_frame`（`reason = PUT` = 本仓「获得」口径）进手牌；**无候选 ⇒ `None` + 不落记录 + 不消耗随机位**。技能层**拿不到 rng**（`tests/test_source_discipline.py` §1），故这类"随机取牌"一律走引擎入口；用户 2026-11-14 签 Q4 = 均匀随机）；**「随机挑一张座位上的牌」**（shiji-yong-shenmachao 票 04：`Engine.random_card_of(seat, *, zones=(HAND, EQUIP))` —— **只选不搬**：候选按 zone 声明序 + 区内牌序排定、由专用子流 `random_discard`（`src/sgs/engine/rng.py:RANDOM_DISCARD_SUBSTREAM` + `random_discard_stream`，**懒取**）抽签，返回牌 id 或 `None`（池空 ⇒ 不派生、不消耗随机位）；搬牌由技能侧经 `move_in_frame` 做，故"抽到哪张"必须**先存帧私有再搬**。首个载体 = 神马超【霆威】【4】"随机弃置一张牌"）|

| 已解封（**失效的到期条件**） | 失效记录的作用域从"只有回合末"扩到"本回合内**直到某事件**"：`SkillSuppressionScope.UNTIL_BLACK_DISCARD` + `src/sgs/engine/game.py:clear_suppression`（解除写入口，落 `suppressed=False` 并带作用域）+ 到期监听 = 搬牌原语置 `GameState.black_card_discarded`、`src/sgs/engine/game.py:_flush_expired_suppressions` 在下一条 `_step` 开头收口 | 首个载体 = 锋·关羽【义云】丙（feng-guanyu 票 05）。既有 `TURN` 载体（【义绝】/【铁骑】）行为不变；回合末仍兜底清（"本回合"是上限） |
| 已解封（**失效的跨回合作用域**） | 第二档到期条件：`SkillSuppressionScope.UNTIL_OWN_TURN_END` = 撑到**被失效者本人的下个回合末**。两处落点：`suppress_skills(..., scope=..., sticky=...)` 的 `sticky`（施加时它正是当前回合角色 ⇒ **本次**回合末先跳过一次，记录上的簿记位）与 `src/sgs/engine/game.py:_clear_turn_effects`（回合末只对**正在结束回合的那个座位**清这一档、别的座位原样留着；`sticky` 翻回 `False` 时记录留着） | 首个载体 = 始计篇-勇包·神马超【霆威】的【1】（shiji-yong-shenmachao 票 01 / 02）。既有 `TURN` / `UNTIL_BLACK_DISCARD` 两条载体行为逐字节不变；「下个回合」= 用户 2026-12-03 裁的读法 2（该角色**下一个回合的回合结束时**） |
| 已解封（**昂扬：可刷新的限定技**） | 限定技的"整局已用"位首次有了**清位**入口：`src/sgs/skills/catalog.py:refresh_limited_skill(state, seat, skill_id)`（与 `mark_limited_skill_used` 完全对称：只清 `_LIMITED_USED`、按存活实例解析、不是限定技 / 本来就未用 ⇒ `False`、不发 delta 不进记录流）。"什么时候刷新"由技能侧自己记（激昂位住 `skill_state` 的 per-instance 位段，样板 = 【义云】的花色位段） | 首个载体 = 神马超【寂灭】（shiji-yong-shenmachao 票 01 / 03）：驭雳 ①② 两项都执行过 ⇒ 立刻刷新；寂灭结算完把两位归零 ⇒ 下一轮从零记。既有七条限定技零影响 |
| 已解封（**无上界的全集转化**） | 「把所有同色手牌 / 所有手牌当一张牌」这类转化的来源张数**没有上界**，塞不进 7 张的派生编码（派生 id 是 53 位整数里的位置编码）⇒ 改由 `src/sgs/skills/virtual.py:allocate_virtual_id` **按局分配** id（保留带 `UNBOUNDED_ID_BAND`；护栏 = `derived_id_ceiling` 必须小于带下界，越界即抛），构造走 `src/sgs/skills/virtual.py:collective_transformed_card` + `collective_sources` | **与"先枚举候选、再提交来源集合"的转化互斥**：全集转化只有一组来源，故**不产生组合枚举**（候选恒 1 条）；首个载体 = 自制包·锋·关羽【单骑】（feng-guanyu 票 03）。既有派生路径一字不改 ⇒ 47 条金录像逐字节不变；形状表那一行随首个载体落地补 |
| 已解封（**「视为拥有技能」= 派生技能来源**） | `SkillDef.derived_skills` + `SkillSourceKind.DERIVED`：解析层在基础实例之上按 `(state, seat)` 纯谓词产出 B 的实例，派生层不进缓存；A 被**失效** ⇒ B **同步无效**（实例仍在、状态保留；`SkillSource.source_suppressed`），A **失去** ⇒ B 失去（`prune_skill_state` 清状态）；B 照常可被单独失效 / `lose_skill` / 复制。**附随形态**（bingshi-shi-lusu 票 01）= `DerivedSkill(..., targets=…)`：B 产在其他角色身上，来源侧带 `source_owner` / `source_skill_id`；到期由 `GameState.attached_skills` 记录 + 目标座位 `TURN_START` 的 sweep 兑现 | 首个载体 = 夏侯霸【豹变】（sp1-xiahouba 票 01/02）；附随形态的框架 = bingshi-shi-lusu 票 01（首个下游载体 = 势鲁肃【好施】，另一票）；47 条金录像逐字节不变 |

判定完：

- 已解封 ⇒ 按第 2 节选形状，正常做；
- 只有枚举位 / 无 ⇒ **C1 停**，产出架构缺口票（缺哪个原语、为什么现有五种组不出来、还要动哪些共享文件）。

## 6. 更新触发（谁改这张表）

新时机 / 新接缝 / 新修饰点 / 新询问 / 新帧型 / 新区域 / 新步骤类型 / 新显示组件种类 /
**新的步骤可见性步骤 / 新卡牌解析步骤**，或某个机制从"枚举位"被
解封——**落地那张票**顺手改对应小节；`tests/test_skill_authoring_docs.py` 会反向核（漏登记即红）。
新增可见性步骤时还要跑 `tools/dump_public_surface.py --check` 并登记那一行（§3.13）。

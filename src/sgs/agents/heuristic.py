"""规则启发式参与者（M3 票 13；`04` 的规则启发式小节 / ADR-011）。

本模块只交出 `04` 的第二层（**规则启发式**），与既有的
:class:`~sgs.agents.participants.RandomPlayer` 并存、由命令行显式选择。
它只满足 :class:`~sgs.agents.participants.Participant` 的
``respond(query) -> Action``，**不引入第二套接口**。

结构 = **选路器**（按 :class:`~sgs.state.QueryKind` 分派）→ 每类一个
``scorer(query, action) -> float`` → 取最高分；**平分由 ``"ai"`` 子流打破**
（同种子逐字节可复现，不另造随机源）。

**硬约束**（票 13 §硬约束 4 / `04` 的 AI 工程约束）：只读**询问自带的面**
（:attr:`Query.view`、:attr:`Query.legal_actions` 与询问自己的派生态：
``skill_id`` / ``spec`` / ``slots`` / ``preactivations`` / ``preactivation``）。本模块
**不直接** import ``sgs.engine`` / ``sgs.skills`` / ``sgs.data`` / ``sgs.resolution`` /
``sgs.timing``，也不读 ``GameState``——"信息隐藏不是约定"这条因此是可断言事实
（静态扫描住 ``tests/test_source_discipline.py``）。`ai-view` 票 07 起本模块经
``from . import identity`` 读身份信念；``identity`` 自己只 import ``sgs.data`` 的
配比表与 ``sgs.state`` 的视图类型（同一可见面的子集），它的 import 白名单在同一份
扫描里（``IDENTITY_IMPORT_ALLOWLIST``），不靠"相对导入天然安全"放行。
**行为推断（`ai-view` 票 07 起）与决策时限**：ADR-011 原文的"不做行为 / 历史推断"已被
推翻——历史经 ``PlayerView.public_history`` / ``public_counts`` 进视图，读点表由"不读"改
"读"；"不建决策时限 / 不读全知状态 / 同步纯函数"三条不变。

**身份信念（`ai-view` 票 07；spec §2.6）**：未知座位的 ``(P(敌), P(友))`` 从"配比均匀
后验"换成 :mod:`sgs.agents.identity` 的**精确联合后验**边缘——不矛盾的联合身份分配
（本人已知 / 主公已明 / 阵亡者已亮明）乘各公开行为事件的似然因子、归一。证据只有
``PlayerView.public_history`` 的**公开事实**（敌意 / 有利 / 濒死未救，按"行为类 × 身份 ×
先手方"的似然表）与 ``public_counts`` 的长期压力，加上两道反自我实现的护栏（干预折扣 +
先手方条件化）。改动**只发生在 :func:`_identity_relation` 的未知分支**：返回值契约、读点、
14 个调用点一字不改，``P(敌)`` 仍只作连续权重、不升格成硬判；判定层另导出
``(标签, 置信度)``（:func:`~sgs.agents.identity.identity_judgment`），解释面
（`ai_eval replay --explain`）读它。
无公开行为证据 / 配比算不出 ⇒ 逐值退回 I1 的均匀后验与中性 ``(0, 0)``。

**身份保守档（I1，票 21）**：敌友不再只有"主公 ↔ 反贼"这一对 0/1——已亮明的身份
（本人 / 主公 / 已阵亡 / ``identity_visible``）从 :data:`_IDENTITY_ROSTER` 里减掉，存活
未知座位按人头均分得到 ``(P(敌), P(友))``（:func:`_identity_relation`），替换约 8 个用点
的 0/1（伤害目标、座位步、连环、火攻、无懈、濒死救援）。``P(敌)`` **只作权重**、不升格成
"必须打谁"的硬判；内奸不把主公当优先敌人（主公留到最后）。算不出（人数不在 4~8 /
配比对不上）⇒ 退回中性的 0/0，与 I1 之前的行为一致。

**内奸行的局面函数（票 32）**：:data:`_HOSTILITY` 的其余五行仍是静态常量，内奸那一行改成
按**存活力量均衡**现算的标量 ``H``（:func:`_renegade_hostility`）：``(E[主公侧] − E[反贼侧]) / D``
再给主公加一道护主护栏（反贼侧还有人活着就不许把主公当敌人）。返回值仍是
``(max(H, 0), max(−H, 0))`` ⇒ 14 个调用点一行不改；未知座位取该行对剩余多重集的期望
（:func:`_renegade_unknown_relation`）。"只剩主公 ⇒ +1" 是 ``D = 1、E[反贼] = 0`` 算出来的，
**没有**特例分支。

**无懈目标化（D1，票 18）**：``RESPOND`` 不再"手里有牌就宣"——``cause = NULLIFY`` 时按
:func:`_nullify_declares` 读处理区顶牌与 ``query.target``，只在"敌人拿到利 / 自己或已明
盟友挨害"时宣；嵌套无懈与未登记的牌名一律 ``Pass``（不做链求解，spec §6.1 D1）。

**斩杀优先（D2，票 19）**：``_score_attack`` 多一条斩杀项——目标**这一下就死**时加
:data:`_LETHAL_STRIKE_VALUE`，残局不再把能一刀斩的目标放跑。判据收成
:func:`_lethal_to`（``_damage_to >= 目标体力``）**一处**：伤害牌打分问"现在就够不够"，
:func:`_wine_enables_kill` 问"加【酒】才够"，两者读同一份实际伤害（藤甲 / 白银狮子 /
【酒】/ 古锭刀），不会各说各话。D2 本身不读目标手牌。

**记牌 P(闪)（C1，票 20）**：【杀】族 / 【万箭齐发】这类**靠【闪】抵消**的伤害牌，其
"每张手牌 0.25 防御贴现"换成由**目标手里有【闪】的概率**导出的期望伤害
（:func:`_dodge_probability` / :func:`_expected_attack_score`）。输入只有 ``view`` 的
公开面（弃牌堆 / 处理区 / 装备 / 判定 / 自己手牌 / 他家的手牌**数** / 牌堆**数** /
武将牌上的**张数**与**本人**区的牌面）＋ :data:`_DECK_TABLE` 的静态档位表；档位靠守恒量
反推，**对不上就关闭记牌**、回落到常量贴现（不猜）。票 27 起
"武将牌上的牌"按张数补进守恒量、本人区里的牌面进可见面，故放置期间记牌**继续可用**
（他人的区只给张数、牌面留在未知池）。

**记牌批 2（C2，票 23）**：同一台记牌机器铺到另外两件"能把打出去的牌作废"的牌上——
【桃】（濒死 / 救援，:func:`_rescue_probability` × 斩杀分）与【无懈可击】（锦囊目标，
:func:`_nullification_probability` × 锦囊分，**两个都按"目标那一侧 × 关系权重"算**）；同时把
"未知牌一律按值 1.0"换成未知池里一张牌的**期望牌价**（:func:`_unknown_card_value`，装备按
槽位价）。未知池为空 ⇒ 期望 ``0.0``（不是 1.0 的魔数）；记牌关闭 ⇒ 三条判据一律 ``None`` ⇒
逐值回到 C2 之前的行为。收窄口径（无懈只数目标本人 / 逐座位独立超几何 / 多目标与延时锦囊
不打折 / 零收益锦囊不打折）登记在票 23 的 Answer 与台账。

**装备先手（D4，票 25）**：装备分不再恒为 :data:`_EQUIP_PLAY_VALUE`——先问
:func:`_equip_setup_score`"装上之后**候选面里**那张【杀】是不是**才**打得死"，是则把这一手抬到
那条【杀】**之前**（古锭刀对 0 手目标、青釭剑越过藤甲 / 白银狮子）。判据只看**真实候选**
与**真实伤害模型**（"假如装上"的局面副本走同一份 :func:`_damage_to`，同槽位替换也在里面），
且**够得着才算**（射程变短的替换一律不追加分，见 :func:`_keeps_reach`）；装上不改斩杀 /
射程可能变短 / 非武器 / 已经装着同一件 ⇒ 逐值不变。不做装备的一般优先级，也不做多步规划。

**拆 / 顺按目标装备的效果定价（`ai-view` 票 14）**：拆 / 顺不再只按"锦囊底价 + 敌我关系"
挑目标，也不再只按 `_SLOT_VALUES` 的残值挑牌——两条路径各补 :data:`_DENIAL_VALUES` 的
**效果价**（+1 马挡所有人的距离最高、防具每回合吃一张【杀】次之、武器 / -1 马更低，但四档
都高于一张手牌的期望价）。选位层读 ``PlayerPublic.equip``（读点表 ``"players"`` 里已有的
字段，不新增读点）并按目标的 ``P(敌)`` 加权（确认盟友拿不到这份补贴，票 01 的"盟友负分"
不被翻回来）；选牌层读 ``slot.ref.zone``，只在处理区里躺着拆 / 顺时（:func:`_is_denial_pick`）
对**别人装备区 / 判定区**的槽换价，别人的手牌仍是未知池期望、别的选牌步与预发动填表仍走
旧口径。全局牌价表 :data:`_CARD_VALUES` / :data:`_SLOT_VALUES` 一个数不动（它们还被弃牌 /
制衡 / 火攻弃牌读）。

**盟友负分与主公 veto（`ai-view` 票 01）**：I1 那句"打盟友没有额外惩罚"被推翻——伤害牌
（:func:`_score_attack`，含 AoE 的逐目标）与单体有害锦囊（:func:`_harmful_trick_relation`）
都过同一个 :func:`_relation_term`（``_RELATION_FOCUS × (P敌 − P友)``），幅度使**确认
盟友**的总分低于过牌。主忠方在**出牌阶段挑目标**时主公不可作为目标
（:func:`_lord_veto_applies` 的规则级 veto）：单靠负分压不住斩杀项（``4.0 + 6.5 − 5.0``），
故它是"候选不可选"而不是又一项价格。边界：**不碰响应窗口**（借刀逼你砍主公是规则）、
**全体存活的 AoE 不 veto**（目标挑不了，只按逐目标期望差分）。实机依据 = seed 7032 里
忠臣三次回头打主公（当时主公是唯一合法【杀】目标）＋同一局拆主公的【过河拆桥】。

**内奸护主硬 veto（`ai-view` 票 11）**：挂在**同一格**、共用同一个
:data:`_LORD_VETO_PENALTY`——内奸在**还有别人活着**（存活人数 > 2）时也不能把主公当目标：
主公一死，只要内奸之外还有别人活着（反贼 / 忠臣都算），立刻由反贼获胜
（``victory.py`` 的主公死亡分支）。只有 1v1（只剩主公与内奸）放开，那是内奸"杀主公即胜"
的唯一赢法。原因同票 01：关系项压不住斩杀项（实机 seed 1066672543218525911：
``3 + 1 + 6.5 − 1.6667 = +8.83``）。同样不碰响应窗口、不 veto 全体强制目标
（:func:`_renegade_lord_veto_applies` 本体）。

**M5-07 的属性 / 连环 / 酒**：军争的取舍只接进**既有打分器**，不另造策略框架。用到的
公开事实 = 目标的装备区（藤甲 / 白银狮子 / 古锭刀）、自己的装备（青釭剑 / 朱雀羽扇）、
横置与 ``wine_active``、手牌**张数**、体力与已明身份；【杀】族判据走行为表
（:func:`_is_slash_card`），火【杀】/ 雷【杀】与转化、虚拟产物因此自动同权。四条取舍：
`_damage_to`（藤甲 / 酒 / 古锭刀 / 白银狮子的实际伤害）、`_score_wine`（只为一击必杀
才喝）、`_score_iron_chain` / `_score_reforge`（有收益才用、没收益重铸）、
`_score_fire_attack` 与 `_score_select_cards` 的火攻分支（无同花色来源就不开、
同花色弃牌换 1 点伤害，贵的牌宁可放弃）。

**预发动填表**（W4-4）：预发动后复合动作**不在** ``legal_actions`` 里，AI 读询问随附的
清单（主动 ``preactivations`` / 被动 ``preactivation``），按**现有打分器**填一个
``ActivateSkill(picks, choices)``：代价取 :func:`_card_value` 最低、目标取
:func:`_score_seat_option` 最高、转化源取旧 :func:`_score_select_cards` 会挑的那张；
提交后由引擎的**同一个校验器**（``sgs.skills.validate_activation``）放行。
**转化技也走同一条路**（W4-fix-2）：候选已从 ``legal_actions`` 收回，AI 读
``transform_preactivations`` 填 ``ActivateSkill(来源, 目标)``——目标只填 ``choices``，且
**只在清单带目标步时**填；没有目标步（目标由牌本身决定，huo-mobile-batch 票 07）时只
交来源，目标集由引擎取自**候选池**，再由同一份内部候选池解析成普通使用 / 打出
（`sgs.skills.resolve_conversion_confirmation`）。

**技能语义表** :data:`SKILL_VALUES`：键 = 技能 id（含 ``hero.`` / ``equip.`` 前缀），值 =
``(打分函数, 默认策略说明)``；打分函数签名统一 ``(query, action, view) -> float``
（`map.md` R4-Q6）。表里没有的技能**缺省 Pass**（"拿不准就不发动"）。三向同步纪律
（`03` 的「技能分类与过滤」：加武将 / 装备忘了教 AI 必须立刻红）住
``tests/test_heuristic_ai.py``：① 启用的每名武将的每个**非锁定**技能都有条目；
② 会问"是否发动"的每条非锁定装备技都有条目；③ 表里每个 id 都在数据文件里存在。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from types import MappingProxyType

from sgs.effects import (
    Randomness,
    TargetCount,
    behavior_for,
    cap_of,
    is_slash,
    target_sets_match,
    usable_options,
)
from sgs.state import (
    Action,
    ActivateSkill,
    ArrangeCards,
    ArrangeQuery,
    Distribute,
    DistributeQuery,
    CardRef,
    DiscardCards,
    DiscardQuery,
    DodgeQuery,
    EndPhase,
    Pass,
    PeachQuery,
    PlayCard,
    SubstituteJudgeCard,
    PlayPhaseQuery,
    PlayerPublic,
    PlayerView,
    Query,
    QueryKind,
    Reforge,
    RespondQuery,
    SelectCards,
    SelectCardsQuery,
    SelectOption,
    SelectOptionQuery,
    SelectOptions,
    SelectOptionsQuery,
    SkillActivationQuery,
    SlotKind,
    UseCard,
    WindowCause,
    Zone,
    step_option_key,
)

from . import features
from . import identity as identity_model
from . import weights as weight_policy

__all__ = ["SKILL_VALUES", "HeuristicPlayer", "Score"]

# ---------------------------------------------------------------------------
# 打分要素：只取可从 ``query.view`` 与 action **局部算出**的量（票 13 §打分要素）
# ---------------------------------------------------------------------------

_DAMAGE_CARD_TYPES = frozenset({"duel", "barbarian_invasion", "arrow_barrage"})
"""**非【杀】族**的伤害牌名：出牌阶段优先于装备与过牌。

【杀】族（普通 / 火 / 雷与转化、虚拟产物）**不在**这张表里：它的判据是行为表的共享
计数键（:func:`~sgs.effects.is_slash`），见 :func:`_is_slash_card`。只往集合里补
``fire_slash`` / ``thunder_slash`` 两个牌名会绕过家族判据（M5-04 / M5-05b），
日后第五条【杀】又得再补一次。

.. note:: ``frozenset`` 只作**成员判定**（``card.type in ...``），从不迭代——
   源码纪律禁止的是集合**迭代**（逐进程序变化），不是集合本身。
"""

_VINE_ARMOR = "vine_armor"
_SILVER_LION = "silver_lion"
_ANCIENT_SCIMITAR = "ancient_scimitar"
_QINGGANG_SWORD = "qinggang_sword"
_VERMILION_FAN = "vermilion_feather_fan"
"""军争装备 / 既有武器的牌名**字面量**（判据只读公开装备区的牌面）。

同 :data:`_PLAY_PHASE_IDLE` 的理由：牌名是数据层的值，``sgs.data`` 不在本模块的可见面
白名单里；这里只拿它们做**相等比较**，不复制任何规则。
"""

_ELEMENTAL_SLASH_TYPES = frozenset({"fire_slash", "thunder_slash"})
"""**属性**伤害的【杀】（火焰 / 雷电）：连环传导只认属性伤害，普通【杀】不传导。

``frozenset`` 只作成员判定、不迭代；【朱雀羽扇】把普通【杀】转成火【杀】的能力由
:func:`_elemental_ready` 单独读（装备是公开信息）。
"""

_RESCUE_CARD_TYPES = frozenset({"peach", "wine"})
"""求桃窗口里能**回复 1 点**的牌：真【桃】与【酒】的濒死自救（M5-04）。

两者规则上同价，故共用 :func:`_peach_save_value`；``frozenset`` 只作成员判定、不迭代。
"""

_SLOT_VALUES: Mapping[str, float] = MappingProxyType(
    {
        "armor": 2.2,
        "weapon": 2.0,
        "horse_defense": 1.2,
        "horse_offense": 1.0,
        "treasure": 1.0,
    }
)
"""装备按**槽位**的价值序（票 13 §DISCARD「装备按槽位价值排序」）。"""

_DENIAL_VALUES: Mapping[str, float] = MappingProxyType(
    {
        "horse_defense": 4.6,
        "armor": 4.1,
        "weapon": 3.7,
        "horse_offense": 3.4,
    }
)
"""**拆掉 / 顺走**对手一件装备的收益，按槽位定价（`ai-view` 票 14）。

它**不是** :data:`_SLOT_VALUES` 的另一套折扣：那张表回答"我弃哪张牌最不心疼"（牌本身的
残值），这张表回答"对手少掉它之后，我少挨多少 / 多打得到谁"——两个问题两种价，故刻意
不并进 `_SLOT_VALUES`（并进去会连带改掉弃牌 / 制衡 / 火攻弃牌一堆无关行为）。

为什么四档都**高于一张手牌的期望价**（标准 108 档开局约 3.08，见
``_unknown_card_expectation``）：

- **+1 马（``horse_defense``，最高）**：它挡住的是**所有人**的 1 点距离，而且不是"抽到一次
  就兑现"——装上去就一直是距离墙。距离多 1 往往直接让整条【杀】候选池作废，这是拆名单里
  最该先拆的一件；
- **防具（``armor``，次之）**：每回合都可能替主人吃掉一张【杀】（八卦阵判红、仁王盾吃黑
  【杀】、藤甲吃普通【杀】），是**按回合**付防御的装备，一局下来换算的【杀】不止一张；
- **武器（``weapon``）**：射程 + 加伤 / 转化（连弩、青龙刀、麒麟弓……），对手的进攻面
  直接挂在它身上；
- **-1 马（``horse_offense``，最低但仍高于手牌）**：只在"差 1 点够不着"时兑现，比 +1 马窄；
  它解锁的是对手的**输出**，不是纯防御，故排最后。

拆主公那一档仍由 :func:`_lord_veto_applies` 的规则级 veto 先摘掉，**优先级不动**（票 01 /
票 11）：本表只在"这条候选已经过 veto"之后参与挑目标 / 挑牌。
"""

_DENIAL_ZONES: frozenset[Zone] = frozenset({Zone.EQUIP, Zone.JUDGE})
"""``SELECT_CARDS`` 的**公开区**：拆 / 顺从这些区拿牌时按"效果价"估，而不是按牌价。

手牌不在其中——别人的手牌是隐藏槽（``card = None``），它的价仍是未知池期望；判定区的
牌本身是那张延时锦囊（没有槽位），:func:`_denial_value` 找不到槽时回落到牌价，行为逐值
不变。
"""

_DENIAL_TRICKS: frozenset[str] = frozenset({"dismantlement", "snatch"})
"""能把目标**装备区**一张牌拿走的锦囊：【过河拆桥】与【顺手牵羊】（`ai-view` 票 14）。

枚举方式与 :data:`_NULLIFY_HARMFUL_TRICKS` 同一姿态（``frozenset`` 只作成员判定、不迭代）。
"""

_TRICK_VALUES: Mapping[str, float] = MappingProxyType(
    {
        "ex_nihilo": 3.5,
        "snatch": 3.2,
        "indulgence": 3.2,
        "dismantlement": 3.0,
        "peach_garden": 2.5,
        "harvest": 2.0,
        "lightning": 1.5,
        "nullify": 0.0,
        "dodge": 0.0,
        "peach": 0.0,
    }
)
"""锦囊（含延时锦囊）的使用价值；【无懈可击】/【闪】不能在出牌阶段主动使用 ⇒ 0。"""

_UNREGISTERED_TRICK_VALUE = 1.0
"""表里没有牌名的锦囊：按"一张普通牌的保守价"估（票 13 §DISCARD 的兜底口径）。

**不是**未知牌的价（那是 :func:`_unknown_card_value`）：这里牌面是**知道的**，只是还没教
AI 它值多少，故保持常量、不随牌局漂 —— 拿不着模型的牌不该因为牌堆变薄而涨价。
"""

_CARD_VALUES: Mapping[str, float] = MappingProxyType(
    {
        "peach": 6.0,
        "dodge": 4.0,
        "nullify": 3.5,
        "ex_nihilo": 3.5,
        "snatch": 3.2,
        "indulgence": 3.2,
        "dismantlement": 3.0,
        "slash": 3.0,
        "duel": 2.5,
        "barbarian_invasion": 2.5,
        "arrow_barrage": 2.5,
        "wine": 2.4,
        "fire_attack": 2.4,
        "supply_shortage": 2.6,
        "harvest": 2.2,
        "peach_garden": 2.0,
        "borrowed_sword": 2.0,
        "iron_chain": 1.6,
        "lightning": 1.0,
    }
)
"""牌名价值表：**弃牌**与**排列**共用的"这张牌多有用"（票 13 §DISCARD / §ARRANGE）。

火【杀】/ 雷【杀】与转化、虚拟【杀】**不逐名入表**：:func:`_card_value` 按家族判据
回落到普通【杀】的同价（见 :func:`_is_slash_card`）。
"""

_EQUIP_VALUE = 1.5
"""没有登记槽位价值的装备：按"一件普通装备"计（:func:`_card_value` 的兜底）。"""

_HIDDEN_CARD_VALUE = 1.0
"""牌面不可见时的**兜底**牌价：隐藏槽（只有位置、没有牌面）按"一张普通的牌"计。

票 23（C2）起它只作**记牌关闭**时的兜底——记牌可用时，一张看不见牌面的牌按未知池里
一张牌的期望价算（:func:`_unknown_card_value`），不再一律回这个魔数。
"""

_DAMAGE_BASE = 3.0
_TARGET_BONUS = 1.0
_HAND_DEFENSE_WEIGHT = 0.25
_HAND_DEFENSE_CAP = 4
_SAVE_VALUE = 6.0
_CONSERVE_VALUE = 0.5
_HEAL_VALUE = 3.5
_EQUIP_PLAY_VALUE = 2.5
_EQUIP_SETUP_MARGIN = 0.1
"""「先装后杀」要抢在那条【杀】前面所需的**一格**分（D4，票 25）。

**不是**"装备比【杀】值钱"的估价：装上之后这一刀的伤害会变，那份收益在**下一步**的
斩打分里才出现（:func:`_score_attack` 的斩杀项读真实伤害）。这里只补"同一次询问里两个
候选的先后"所必需的那点差，故取一个只为"严格大于"的常数，不参与任何比例。"""
_DODGE_VALUE = 5.0
_DODGE_SKILL_VALUE = 4.5
_RESPOND_VALUE = 5.0
"""响应窗口的分值（真牌略高于提供者）。

**同一张面 = 同一档**（table-ux-overhaul 票 04 / Q13 / Q17）：引擎把"需要（使用 / 打出）牌"
的窗口按档拆成多张面（武将档 → 装备档 → 牌档），一次询问里**只有一档**的候选。这几个常量的
相对高低因此只在**同档内**比较（真正会撞上的只有牌档那一张面：真牌 vs 转化类提供者，
例如【蛊惑】）；跨档的"真牌比【八卦阵】高 0.5"不构成决策——档序由引擎给，拒绝低档才会被
问到下一档，而每一档的 ``Pass`` 都在面上。打分器因此不需要按档重标定：它只在"这一档里选
最好的 / 都不发动"之间比较，也不会因为分面漏填（每一档都有一张完整的合法面）。
"""

_ILLEGAL_PENALTY = -100.0
_UNKNOWN_SKILL_VALUE = -1.0
"""表里没有的技能：**低于 Pass**（0.0）⇒ 缺省保守，拿不准就不发动。"""
_ABORT_SKILL_PENALTY = -100.0
"""撤销一次**已经发动**的技能（发动后流水线里的「取消」）：比任何成本都差。

与 :data:`_ILLEGAL_PENALTY` 同值但**语义不同**（那条是"这条应答本身不合法"），
故各留一个常量，免得日后调一处误伤另一处。理由见 :func:`_is_committed_skill_step`。
"""
_CYCLE_VALUE = 1.5
"""「弃一张换一张」的每张期望增益（【制衡】的骨架候选与它的选牌步共用同一估值）。

牌面价值低于它的牌才值得换掉；两处共用一个常量，保证"发不发动"与"弃哪几张"的
模型一致（否则发动决策与随后的选牌步会各说各话）。
"""
_RENDE_RECOVER_VALUE = 4.0
"""【仁德】本阶段首次给到 ≥2 张时那 1 点体力对 AI 的价值。

发动决策（:func:`_score_rende`）与选牌步（:func:`_score_select_cards` 的给牌分支）共用，
保证"给 2 张还是 1 张"两处算的是同一笔账。
"""
_PLAY_PHASE_IDLE = "PHASE_PLAY_IDLE"
"""时机标识的**字面量**（:class:`~sgs.timing.Timing` 是 ``str`` 枚举，故可直接比）。

为什么抄一个字面量而不是 import：本模块**不许碰全知面**，而
``tests/test_source_discipline.py`` 的可见面白名单把 ``sgs.timing`` 判红
（`HEURISTIC_ALLOWED_SGS_MODULES` 只有 ``sgs.effects`` 与 ``sgs.state``）。
"""

_SEAT_PREFIX = "seat:"
"""座位选项的规范文本前缀；**规范声明** = `sgs.skills.flow.SEAT_PREFIX`（本处是被边界允许的副本）。

为什么抄一个**字面量**而不 import：``sgs.skills`` 不在
``tests/test_source_discipline.py`` 的可见面白名单里（`HEURISTIC_ALLOWED_SGS_MODULES`
只有 ``sgs.effects`` / ``sgs.state``），本模块连公开入口都不许碰。改前缀时必须同步
`flow.SEAT_PREFIX`、本副本与 ``tools/sgs_web/static/app.js`` 的跨语言副本（W6-06b）；
边界不是"全场单一真源"，而是"接入层导规范值 + 两个被边界允许的带注释副本"。
"""

_LORD = "lord"
_LOYALIST = "loyalist"
_REBEL = "rebel"
_RENEGADE = "renegade"
_ALLY = "ally"
_ENEMY = "enemy"
"""身份的**字面量**（:class:`~sgs.data.Identity` 是 ``str`` 枚举，故可直接比）。

同 :data:`_PLAY_PHASE_IDLE` 的理由：``Identity`` 住在 ``sgs.data``，不在本模块的可见面
白名单里。派生出来的 ``frozenset``（:func:`_enemy_identities` / :func:`_ally_identities`）
只作成员判定、从不迭代（源码纪律禁止的是迭代）。

``_ALLY`` / ``_ENEMY``（M7 票 08）是 PvE 的两个阵营值：它们**同时**是"某人是我的友 / 敌"
这条关系的值（见 :data:`_HOSTILITY`）——同一组字面量在两侧出现是刻意的（阵营名 = 关系名）。
"""

_NEUTRAL = "neutral"
"""敌对值表的第三值「中立」。**它不是身份**，只在这张表的值域里出现。"""

_HOSTILITY: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        # 我 ↓ ／ 对方 → 关系
        # 主公侧两行**逐格相同**（忠臣与主公同阵营）——分别写出来是为了将来能各自改，
        # 不是漏抄了公共行。
        _LORD: MappingProxyType(
            {
                _LORD: _ALLY,
                _LOYALIST: _ALLY,
                _REBEL: _ENEMY,
                _RENEGADE: _ENEMY,
                _ALLY: _NEUTRAL,
                _ENEMY: _NEUTRAL,
            }
        ),
        _LOYALIST: MappingProxyType(
            {
                _LORD: _ALLY,
                _LOYALIST: _ALLY,
                _REBEL: _ENEMY,
                _RENEGADE: _ENEMY,
                _ALLY: _NEUTRAL,
                _ENEMY: _NEUTRAL,
            }
        ),
        _REBEL: MappingProxyType(
            {
                _LORD: _ENEMY,
                _LOYALIST: _ENEMY,
                _REBEL: _ALLY,
                _RENEGADE: _NEUTRAL,
                _ALLY: _NEUTRAL,
                _ENEMY: _NEUTRAL,
            }
        ),
        _RENEGADE: MappingProxyType(
            {
                # 内奸**不把主公当敌人**：内奸要最后一个人活着，主公早死反贼就赢。
                # 票 32 起 :func:`_identity_relation` 在 ``mine == _RENEGADE`` 时**不查这一行**
                # （走局面函数 :func:`_renegade_hostility`，按存活力量均衡 + 护主护栏）；
                # 这一行留着是给 :func:`_enemy_identities` / :func:`_ally_identities` 的派生
                # 视图（第二读取方：``_score_baonue`` 的 ``"lord" in _ally_identities``）。
                _LORD: _NEUTRAL,
                _LOYALIST: _ENEMY,
                _REBEL: _ENEMY,
                _RENEGADE: _NEUTRAL,
                _ALLY: _NEUTRAL,
                _ENEMY: _NEUTRAL,
            }
        ),
        _ALLY: MappingProxyType(
            {
                _LORD: _NEUTRAL,
                _LOYALIST: _NEUTRAL,
                _REBEL: _NEUTRAL,
                _RENEGADE: _NEUTRAL,
                _ALLY: _ALLY,
                _ENEMY: _ENEMY,
            }
        ),
        _ENEMY: MappingProxyType(
            {
                _LORD: _NEUTRAL,
                _LOYALIST: _NEUTRAL,
                _REBEL: _NEUTRAL,
                _RENEGADE: _NEUTRAL,
                _ALLY: _ENEMY,
                _ENEMY: _ALLY,
            }
        ),
    }
)
"""**敌对值表**：``{我: {对方: 友 / 中立 / 敌}}``——"谁恨谁"这一层的唯一真源（票 08）。

值域是**三值**（友 / 中立 / 敌），不是数值：这一层只回答关系，幅度留在
:func:`_identity_relation` 的 ``(P(敌), P(友))`` 上（权重不进这张表、也不和数据混层）。
:func:`_enemy_identities` / :func:`_ally_identities` 是它的两个派生视图，
:func:`_identity_relation` 的"已亮明"分支直接查它（不再是 if-chain）。

身份局四行逐格等于票 21 的 if-chain（票 08 是**等价重构**，16 个身份对的输出逐对相同）：
主公侧认忠臣为友、反贼 / 内奸为敌；反贼认主公侧为敌、反贼为友、内奸中立；内奸认忠臣 /
反贼为敌、主公中立（**不把主公当优先敌人**）、且没有盟友。

**内奸那一行是历史值，不是今天的取值**（票 32）：:func:`_identity_relation` 在
``mine == _RENEGADE`` 时走 :func:`_renegade_hostility`（按存活力量均衡 + 护主护栏），
本表这一行只服务 :func:`_enemy_identities` / :func:`_ally_identities` 的派生视图。

PvE 两行（盟 → 盟 = 友、敌 → 敌 = 友、盟 → 敌 = 敌、敌 → 盟 = 敌）只是把
``PveConfig`` 的阵营名读成关系名：PvE 开局全部 ``identity_visible``（票 01 §3）⇒ 读到的是
**确定的**友 / 敌，不走概率档。**横跨两个模式的格子恒「中立」**（主公 × 友这类永不共局）：
填中立是"永不读到"的结构事实，不是语义选择。

为什么是字面表：本模块的可见面白名单不许 import ``sgs.data``（同 :data:`_IDENTITY_ROSTER`），
而关系是静态内容表。真源仍是数据层——``tests/test_heuristic_ai.py`` 双向核：表的行 / 列
逐项等于 ``sgs.data.identities.Identity`` 的六个值，值域恰是这三值，且 16 个身份对的输出
与 if-chain 版逐对相同。
"""


def _hostility(mine: str, theirs: str) -> str:
    """``mine`` 眼里的 ``theirs``：友 / 中立 / 敌（查 :data:`_HOSTILITY`）。

    行或列不在表里（人为局面写了个不存在的身份）⇒ 中立，**不猜**——与
    :func:`_identity_relation`"算不出就退回 (0, 0)"同一条 fail-closed 口径。
    """
    row = _HOSTILITY.get(mine)
    return _NEUTRAL if row is None else row.get(theirs, _NEUTRAL)


_IDENTITY_ROSTER: Mapping[int, tuple[str, ...]] = MappingProxyType(
    {
        4: (_LORD, _LOYALIST, _REBEL, _RENEGADE),
        5: (_LORD, _LOYALIST, _REBEL, _REBEL, _RENEGADE),
        6: (_LORD, _LOYALIST, _REBEL, _REBEL, _REBEL, _RENEGADE),
        7: (_LORD, _LOYALIST, _LOYALIST, _REBEL, _REBEL, _REBEL, _RENEGADE),
        8: (
            _LORD,
            _LOYALIST,
            _LOYALIST,
            _REBEL,
            _REBEL,
            _REBEL,
            _REBEL,
            _RENEGADE,
        ),
    }
)
"""4~8 人的身份配比**字面表**（I1 身份保守档，spec §6.4；票 21）。

**为什么是字面表**：同 :data:`_DECK_TABLE`——本模块的可见面白名单不许 import ``sgs.data``，
而配比是静态内容表、不是询问面。**真源仍是数据层**：
``tests/test_heuristic_ai.py::test_the_identity_roster_table_matches_the_content_pack``
把这张表与 ``sgs.data.identities.IDENTITY_ROSTERS`` 逐人数反查（多重集相等），内容包 /
配比漂移而表没跟上即红。

键 = 座位数（= ``len(view.players)``）；值 = 该人数的身份多重集。**2 人无身份局不在表里**：
查不到就退回"关系未知"的 ``(0, 0)``（= 票 21 之前的行为），不猜。
"""

_SEAT_TARGET_VALUE = 2.0
"""座位步里敌 / 友的分值幅度：按 ``P(敌)`` / ``P(友)`` 加权（I1），中性是 ``(0, 0)``。"""

_HERO_CARD_SKILL_VALUE = 2.0
"""展示武将牌时"获得该武将牌上的一个技能"一行的通用估值（票 07；票 02 §4.2 B5）。

一次性获得一条**持久**能力：不比单张牌便宜（一张牌约 1.0~1.5），又低于"回血救人"
（4.0~6.0）。具体武将若在 :data:`_OPTION_VALUES` 里登记了自己的选项 id，那条优先；
这里是**没有登记时**的缺省，只保证"不与放弃打平、不被效果行淹没"。
"""

_HERO_CARD_EFFECT_VALUE = 2.5
"""展示武将牌时**技能自己的效果行**（选项 2）的通用估值（票 07）。

这一行的语义由技能自己定（【天成】= +1 上限 / 回复 1 / 摸 X 张），引擎给的文本就是它。
按"一次性但立即兑现"估：略高于"拿一个技能"，因为 X 随次数增长、且含回血。
一将一票可以改自己的选项 id 的登记值来覆盖这条缺省。
"""

_RELATION_FOCUS = _RESPOND_VALUE
""""这个目标值不值得打"的关系项幅度：``_RELATION_FOCUS × (P(敌) − P(友))``（`ai-view` 票 01）。

**为什么是这一个式子**：票面要求把 `_score_attack` / `_score_card_use` 从"只按 `P(敌)`
加权、打盟友不加不减"改成**对称**的关系项（Q4："主公对主忠方硬 veto；其余已明盟友定价
负分"）。票面点的四处先例里，**逐值同形**的是两处：:func:`_luanwu_respond_value` 的
``_RESPOND_VALUE × (enemy − ally)`` 与 :func:`_score_distribute` 的
``_SEAT_TARGET_VALUE × (enemy − ally)``；另两处是同**族**而不是同式——
:func:`_peach_save_value` 是 ``_SAVE_VALUE × (1 − 2·P敌)``（把"两边都不是"也记成盟友），
:func:`_score_iron_chain` 的每一项按**分支**各自取常量（横置 / 重置 × 敌 / 友）。
故本票的口径是"把 ``k × (敌 − 友)`` 这一个**同形**式子推广到两条主路径"，
系数直接取 :data:`_RESPOND_VALUE`（见下），敌 / 友用**同一个**系数才叫"对称"。

**为什么是 5.0**：票面的判决信号是"确认盟友的总分低于过牌"，而伤害牌有
:data:`_DAMAGE_BASE` + :data:`_TARGET_BONUS` 的底价 4.0（单体锦囊最高 3.5）⇒ 系数必须
**盖过底价**：``4.0 − 5.0 = −1.0 < 0``。5.0 就是 :data:`_RESPOND_VALUE`——与
:func:`_luanwu_respond_value` 的"友 = −5 / 敌 = +5"同价，不另造一个魔数。

取代的是 I1 的 ``_ENEMY_FOCUS``（2.0）：那一档只给敌人加分、盟友一分不扣，正是实机
seed 7032 里忠臣回头打主公（主公是当时唯一合法【杀】目标）的根因。**敌人一侧因此从 +2
涨到 +5**：关系项对 P(敌) = 1 的已明敌人更"值得打"，对未知座位按 ``P(敌) − P(友)`` 的
**正负**取舍（先验偏敌 ⇒ 仍是正项，不会把 AI 变成不出牌的绵羊）。

**它压不住斩杀项**（``4.0 + 6.5 − 5.0 = +5.5``）：主公那一格由
:func:`_lord_veto_applies` 的**规则级** veto 兜住，其余已明盟友没有这条兜底——两笔账
分开记，别把 veto 写成"再大一点的负分"。

**已知边界（不是"逐值不变"）**：系数只盖过**底价** 4.0，没盖过伤害加成
（:data:`_DAMAGE_POINT_VALUE` × 多点伤害）——确认盟友身上一张**两点以上**的伤害牌
（藤甲火【杀】/ 【酒】/ 古锭刀）仍可能算到 0 以上（``4.0 + 1.4 − 5.0 = +0.4``）。
身份局里"已明的非主公盟友"只有阵亡者与 `identity_visible` 的 PvE 队友 ⇒ 实机只落在 PvE；
票面的判决信号（确认盟友的**普通**【杀】/ 单体锦囊低于过牌）与主公那一格（veto）都成立。
要连多点伤害一起压住得让惩罚随伤害放大，那是"按效果计价"的活，归 `SKILL_VALUES` / 后续票。
"""

_LORD_VETO_PENALTY = -50.0
"""把**主公**当目标时的硬 veto 分（Q4）：**不是价格**，是"这个候选不可选"。

主忠方恒生效；内奸在**还有别人活着**时共用同一个常量（`ai-view` 票 11）——两者都是
"这条候选不可选"，语义相同，故不另立一个数（若日后要区分，先拆成两个字面量并同步两处
docstring）。

只需严格低于任何可选的合法候选（``EndPhase`` = 0、最贵的一张牌的负分也只有 −6 上下），
不必与 :data:`_ILLEGAL_PENALTY` 同值——那条是"这条应答本身不合法"，语义不同，各有各的
常量（同 :data:`_ABORT_SKILL_PENALTY` 与 :data:`_ILLEGAL_PENALTY` 分列的理由）。
"""

_DAMAGE_POINT_VALUE = 1.4
"""每**多一点**实际伤害的加权（藤甲的火焰 +1、【酒】的 +1、古锭刀的 +1）。

只作同一张牌内部的比较：它让"火【杀】打藤甲"严格高于"普通【杀】打藤甲"，
而不把伤害牌的整体序（伤害 ＞ 装备 ＞ 过牌）翻过来。
"""

_WASTED_ATTACK_PENALTY = 5.0
"""目标**实际不会受伤**时扣的分（普通【杀】/【南蛮】/【万箭】打藤甲）。

扣到伤害牌低于「结束阶段」（0）⇒ AI 宁可不出这一张，也不把【杀】浪费在无效目标上；
另一个合法目标仍按正分参评，故"另有目标时避开藤甲"不是靠拒绝出牌做到的。
"""

_WINE_LETHAL_VALUE = 6.5
"""【酒】+【杀】正好斩杀时，那口【酒】的价值（高于任何单张伤害牌的裸分）。

故意高：这一手是**击杀**，比"再打一刀不死的【杀】"值钱；且必须高过同一询问里
那张【杀】自己的分数（否则贪心会先出【杀】、把【酒】留成废牌）。
"""

_LETHAL_STRIKE_VALUE = _WINE_LETHAL_VALUE
"""这一下**当场打死**（``_damage_to >= 目标体力``）时给伤害牌加的斩杀分（D2，票 19）。

**直接引用** :data:`_WINE_LETHAL_VALUE`：两者是同一笔"击杀"的价，只是加在不同东西上
（一口【酒】/ 一张伤害牌）；各写一个 6.5 会在改价时漂开。真要分头调，先拆成两个字面量
并同步两处 docstring。

击杀是残局里最值钱的一步，不该被手牌贴现或已明敌人加权翻过去；判据与【酒】那条共用
:func:`_lethal_to`（"现在就够" vs "加【酒】才够"）。**藤甲**把普通【杀】挡成 0 时一分
不加（【酒】/ 古锭刀的加伤照常算进来；白银狮子只是把伤害封在 1，够不够仍看目标体力；
非【杀】家族的伤害牌按 1 点算，与 :func:`_damage_to` 同口径）。**不看目标手牌数**：
spec §6.1 D2 的"改什么"只要求 ``_damage_to >= 体力``，用户故事里的"0 手牌"是**残局
场景**而不是判据——概率版 P(闪) 归 C1（记牌那票）。

取值只需盖过"两个**非斩杀**目标之间"的常见分差——已明敌人（:data:`_RELATION_FOCUS`
5.0）与手牌贴现（:data:`_HAND_DEFENSE_WEIGHT` × :data:`_HAND_DEFENSE_CAP` = 1.0）之和 6.0——
就能让"一刀能斩的残局目标"稳过"更健康的敌人"，同时不动伤害牌的整体序（伤害 ＞ 装备 ＞
过牌）。它不建模"这一刀可能被【闪】抵消"：那是概率贴现，归 C1，本票只做公开可算版。
"""

_WINE_WASTE_PENALTY = -1.0
"""杀不掉 / 手里没有【杀】时喝【酒】：低于「结束阶段」（0）⇒ 一口都不浪费。"""

_REFORGE_VALUE = 0.6
"""【铁索连环】重铸的固定收益：**换一张牌**（弃置 + 摸一张）而不是使用。

高于「结束阶段」（0）⇒ 没有收益时 AI 会把铁索换掉、不空放；低于任何有产出的使用
（伤害 / 装备 / 过牌）⇒ 有收益时永远先选"用"。重铸是独立行动，不算使用、不触发
使用锦囊类技能（M5-03），故它不会被当成"用了一张锦囊"来估值。
"""

_IRON_CHAIN_RESET_FRIENDLY_VALUE = 2.0
"""铁索对**已在连环上的自己 / 已明盟友**的收益：重置 = 脱离连环，躲开下一次火伤传导。"""

_IRON_CHAIN_RESET_ENEMY_PENALTY = 1.5
"""把**已在连环上的敌人**重置掉是亏的：等于替他拆掉传导的引线（扣分的大小）。"""

_IRON_CHAIN_EXPOSE_FRIENDLY_PENALTY = 2.0
"""把**未横置的自己 / 盟友**横置是纯亏：替对手把传导接上（扣分的大小）。"""

_IRON_CHAIN_CHAIN_ENEMY_VALUE = 2.0
"""横置敌人：只有在**手里有属性伤害**（火 / 雷【杀】或朱雀羽扇）时才值得——先串起来，
下一刀火【杀】就能顺着连环烧过去。"""

_FIRE_ATTACK_BASE = 1.0
_FIRE_ATTACK_SPARE_WEIGHT = 0.4
_FIRE_ATTACK_SPARE_CAP = 2
"""【火攻】的基线价值与"手上还有几张别的牌"的加权（每张 +0.4，最多算 2 张）。

同花色弃牌是**可选**的：手里一张别的牌都没有时，连"可能同花色"都没有 ⇒ 火攻不产生
伤害（见 :data:`_FIRE_ATTACK_NO_SPARE_PENALTY`）。加权封顶是为了让火攻始终低于
"出一张【杀】"（伤害牌优先），不把出牌序翻过来。
"""

_FIRE_ATTACK_NO_SPARE_PENALTY = -1.0
"""手里只剩这张【火攻】（没有同花色牌可弃）/ 只指向自己 ⇒ 低于「结束阶段」，不出。"""

_FIRE_ATTACK_VINE_BONUS = 1.0
"""火攻是**火焰**伤害：目标穿藤甲时 +1（公开装备）。"""

_FIRE_ATTACK_DISCARD_VALUE = 3.0
"""火攻同花色弃牌换来的 1 点火焰伤害值多少：只弃**不高于它**的牌，贵的牌宁可放弃。

"1 点伤害 ≈ 3.0 牌价"与 :data:`_CARD_VALUES` 的【杀】（3.0）同量级：比它贵的
（【桃】6 / 【闪】4 / 【无懈】3.5）留着更值；比它便宜的（【杀】、装备、普通锦囊）弃掉。
"""

_DECK_TABLE: Mapping[str, tuple[int, Mapping[str, int]]] = MappingProxyType(
    {
        "basic_53": (
            53,
            MappingProxyType(
                {
                    "dodge": 15,
                    "peach": 8,
                    "slash": 30,
                }
            ),
        ),
        "standard_108": (
            108,
            MappingProxyType(
                {
                    "dodge": 15,
                    "peach": 8,
                    "slash": 30,
                    "dismantlement": 6,
                    "snatch": 5,
                    "ex_nihilo": 4,
                    "nullify": 4,
                    "duel": 3,
                    "barbarian_invasion": 3,
                    "arrow_barrage": 1,
                    "peach_garden": 1,
                    "borrowed_sword": 2,
                    "harvest": 2,
                    "indulgence": 3,
                    "lightning": 2,
                    "crossbow": 2,
                    "qinggang_sword": 1,
                    "double_sword": 1,
                    "green_dragon_blade": 1,
                    "serpent_spear": 1,
                    "axe": 1,
                    "halberd": 1,
                    "qilin_bow": 1,
                    "ice_sword": 1,
                    "eight_diagrams": 2,
                    "renwang_shield": 1,
                    "jueying": 1,
                    "dilu": 1,
                    "zhuahuang_feidian": 1,
                    "chitu": 1,
                    "dawan": 1,
                    "zixing": 1,
                }
            ),
        ),
        "standard_ex_160": (
            160,
            MappingProxyType(
                {
                    "dodge": 24,
                    "peach": 12,
                    "slash": 30,
                    "fire_slash": 5,
                    "thunder_slash": 9,
                    "wine": 5,
                    "dismantlement": 6,
                    "snatch": 5,
                    "ex_nihilo": 4,
                    "nullify": 7,
                    "duel": 3,
                    "barbarian_invasion": 3,
                    "arrow_barrage": 1,
                    "peach_garden": 1,
                    "borrowed_sword": 2,
                    "harvest": 2,
                    "supply_shortage": 2,
                    "fire_attack": 3,
                    "iron_chain": 6,
                    "indulgence": 3,
                    "lightning": 2,
                    "crossbow": 2,
                    "qinggang_sword": 1,
                    "double_sword": 1,
                    "green_dragon_blade": 1,
                    "serpent_spear": 1,
                    "axe": 1,
                    "halberd": 1,
                    "qilin_bow": 1,
                    "ice_sword": 1,
                    "eight_diagrams": 2,
                    "renwang_shield": 1,
                    "silver_lion": 1,
                    "vine_armor": 2,
                    "ancient_scimitar": 1,
                    "vermilion_feather_fan": 1,
                    "jueying": 1,
                    "dilu": 1,
                    "zhuahuang_feidian": 1,
                    "chitu": 1,
                    "dawan": 1,
                    "zixing": 1,
                    "hualiu": 1,
                }
            ),
        ),
    }
)
"""记牌的牌堆档位**字面表**（票 05 §2 / spec §6.3；C1，票 20）。

**为什么是字面表**：本模块的可见面白名单不许 import ``sgs.data``
（``tests/test_source_discipline.py`` 的 ``HEURISTIC_ALLOWED_SGS_MODULES``），而牌堆分布是
静态内容表、不是询问面。**真源仍是内容包**：``tests/test_heuristic_ai.py`` 把这张表与
``load_content_pack(...).decks[*].expect.by_type`` 逐项反查，内容包漂移而表没跟上即红。

键 = 牌堆档位；值 = ``(总张数, {牌名: 张数})``。总张数**独立成项**而不是现算 ``sum``：
字面表被改坏（改了逐项没改总数）时，:func:`_deck_profile` 的运行期 self-check 能看见并
关闭记牌。三档总张数互不相同（53 / 108 / 160）⇒ 守恒量能唯一定档。
"""

_DODGE_DEFENDED_TYPES = frozenset({"arrow_barrage"})
"""**用【闪】抵消**的伤害牌里不在【杀】族的那几张（【万箭齐发】）。

【杀】族走 :func:`_is_slash_card`（行为表的族键）；【决斗】/【南蛮入侵】要的是【杀】，
不吃 P(闪)，仍走常量手牌贴现。
"""

_DODGE_CONSUMED_VALUE = 1.0
"""躲掉也消耗对方一张【闪】的收益，用**分数**计（≈ 一张普通牌的价值）。

与 :data:`_DAMAGE_POINT_VALUE` 是两把尺：伤害按"每点 1.4 分"计价，而"对方少一张【闪】"
按一张普通牌 ≈ 1.0 分计价。**不能把收益写成 1.0 个伤害点**：那样 1 点伤害的期望
``1×(1−p) + 1×p`` 恒等于 1，P(闪) 就完全不进普通【杀】的分数——那不是"期望伤害"，而是
把常量贴现删掉了。收益项只把"这一刀被躲掉"的损失**部分**抵回来（否则会系统性低估进攻，
spec §6.3），所以 P(闪) 始终影响分数：1 点伤害的期望增量从 ``0``（p=0）降到 ``−0.4``
（p=1，= 白扔一张牌换对方一张【闪】）。

数值上它恰好等于旧贴现的封顶 ``_HAND_DEFENSE_WEIGHT × _HAND_DEFENSE_CAP``（0.25 × 4），
但**故意各留一个字面量**：那条是"旧模型最多打这么多折"，这条是"一张牌值多少分"；把一条
绑到另一条上，调旧贴现的封顶就会偷偷改掉"消耗一张牌"的价。改一处时先想清楚是不是也要改
另一处（与 :data:`_ILLEGAL_PENALTY` / :data:`_ABORT_SKILL_PENALTY` 同一条处置：同值不同义）。
"""


def _is_slash_card(card: CardRef | None) -> bool:
    """这张牌的**产物牌型**是不是【杀】族（普通 / 火 / 雷与转化、虚拟产物）。

    判据 = 行为表的共享计数键（:func:`~sgs.effects.is_slash`，M5-02 / M5-05b）：火【杀】/
    雷【杀】不是"往牌名集合里补的两个名字"，而是家族的一员；转化 / 虚拟【杀】按**产物
    牌型**查行为表，故同一个判据也覆盖它们。表外牌名（不该出现）fail-open 成"不是【杀】"。
    """
    if card is None:
        return False
    try:
        return is_slash(behavior_for(card))
    except KeyError:  # pragma: no cover - 数据表外的牌名（不该出现）
        return False


def _damage_card(card: CardRef) -> bool:
    """这张牌能不能造成伤害：:func:`_is_slash_card` 或 :data:`_DAMAGE_CARD_TYPES`。"""
    return _is_slash_card(card) or card.type in _DAMAGE_CARD_TYPES


def _card_value(card: CardRef | None, *, view: PlayerView | None = None) -> float:
    """一张牌的局部估值：牌名表 → 装备槽位 → 未知兜底（不读任何隐藏信息）。

    ``card is None``（只有位置、没有牌面：**别人的手牌**）时，C2（票 23）起按
    **未知池的期望牌价**算（:func:`_unknown_card_value`）——票 23 之前恒为 1.0。
    ``view`` 不给（没有视角可读）或记牌关闭 ⇒ :data:`_HIDDEN_CARD_VALUE`。
    """
    if card is None:
        return _HIDDEN_CARD_VALUE if view is None else _unknown_card_value(view)
    known = _CARD_VALUES.get(card.type)
    if known is not None:
        return known
    if _is_slash_card(card):
        # 火【杀】/ 雷【杀】/ 转化与虚拟【杀】与普通【杀】同价：家族判据，不逐名抄表。
        return _CARD_VALUES["slash"]
    if card.slot is not None:
        return _SLOT_VALUES.get(card.slot.value, _EQUIP_VALUE)
    return _UNREGISTERED_TRICK_VALUE


def _denial_value(card: CardRef | None, *, view: PlayerView) -> float:
    """拆 / 顺拿走 ``card`` 的**效果价**：装备按槽位查 :data:`_DENIAL_VALUES`，其余按牌价。

    只服务"从对手公开区拿走一张"这两条路径（`ai-view` 票 14）。装备的价是"对手少掉它之后
    的效果"（距离墙 / 每回合吃【杀】/ 输出），不是这件装备当牌值的残值；判定区的牌没有槽位
    （延时锦囊就是那张牌本身）、未知手牌没有牌面，两者都回落到 :func:`_card_value`——前者的
    行为因此逐值不变，后者仍是未知池期望（C2，票 23），没有把"看不见的牌"按装备价抬高。
    """
    if card is not None and card.slot is not None:
        return _DENIAL_VALUES.get(card.slot.value, _card_value(card, view=view))
    return _card_value(card, view=view)


def _me(view: PlayerView) -> PlayerPublic:
    return view.players[view.seat]


def _wears(player: PlayerPublic, type_id: str) -> bool:
    """``player`` 的装备区里有没有这张装备（公开信息；只比牌名）。"""
    return any(card.type == type_id for card in player.equip)


def _ignores_armour(me: PlayerPublic) -> bool:
    """我装备区的武器是否**无视防具**（【青釭剑】）：藤甲对它不设防（M5-05a）。"""
    return _wears(me, _QINGGANG_SWORD)


def _damage_to(
    card: CardRef | None, view: PlayerView, seat: int, *, wine: bool | None = None
) -> int:
    """这张伤害牌落到 ``seat`` 身上大约造成几点伤害（只读公开的装备与状态）。

    只建模**公开可读**的修正，不做概率：

    - **藤甲**：普通【杀】无效（0）；火【杀】+1（火伤 +1）；雷【杀】照常。我装备
      【青釭剑】时整条让开（"无视防具"）；
    - **【酒】**：``me.wine_active`` 的下一张【杀】+1（公开状态）；``wine=True`` 表示
      "假设这一口已经喝下"（``_wine_enables_kill`` 推演斩杀线时用），缺省读当前状态；
    - **古锭刀**：目标**没有手牌**时 +1（手牌张数是公开信息）；
    - **白银狮子**：每次伤害至多 1 点（封顶在最后一步），**青釭剑**越过它——与
      ``catalog._silver_lion_damage_cap`` 同一条口径；【酒】的 +1 也吃这道封顶。

    非【杀】的伤害牌（【决斗】/【南蛮】/【万箭】）不参与装备交互，按 1 点计。
    """
    if card is None:
        return 1
    target = view.players[seat]
    me = _me(view)
    if getattr(target, "zhichi_active", False) and (
        _is_slash_card(card) or card.type in _DAMAGE_CARD_TYPES
    ):
        # 陈宫【智迟】：生效中的【杀】与普通锦囊对它**整张无效**（不是减伤），故伤害按 0 计。
        # 目标级无效与【青釭剑】无关（那是"无视防具"，不越过武将技能）。
        return 0
    damage = 1
    if _is_slash_card(card):
        vine = _wears(target, _VINE_ARMOR) and not _ignores_armour(me)
        if vine:
            if card.type == "slash":
                return 0
            if card.type == "fire_slash":
                damage += 1
        add_wine = me.wine_active if wine is None else wine
        if add_wine:
            damage += 1
        if _wears(me, _ANCIENT_SCIMITAR) and target.hand_count == 0:
            damage += 1
    if _wears(target, _SILVER_LION) and not _ignores_armour(me):
        damage = min(damage, 1)
    return damage


def _wounded(view: PlayerView) -> bool:
    me = _me(view)
    return me.hp < me.hp_max


def _lethal_to(
    card: CardRef | None, view: PlayerView, seat: int, *, wine: bool | None = None
) -> bool:
    """这一下落到 ``seat`` 身上是不是**当场打死**（``_damage_to >= hp + armor``）。

    这是**唯一的斩杀判据**（D2，票 19）：:func:`_score_attack` 的斩杀项问"现在就够不够"，
    :func:`_wine_enables_kill` 问"加【酒】才够、现在不够"——两条都读这里，不各写一份
    ``_damage_to`` 比较（改伤害模型时只有一处会漂）。``wine`` 语义同 :func:`_damage_to`：
    ``None`` 读当前状态，``True`` 推演"这一口已经喝下"。

    只读公开面：目标体力 / **护甲**（两条都在投影里）与 :func:`_damage_to`（藤甲 / 白银狮子 /
    【酒】/ 古锭刀都在它里面）。**不**读目标手牌牌面：这一刀会不会被【闪】抵消是概率问题，
    归 C1（记牌那票），本票的"斩杀"只回答"实际伤害够不够"。
    """
    target = view.players[seat]
    # 护甲是**第二条体力轴**（yijiang-2014-round2 票 07 / W7）：这一刀要先把护甲打光才轮到
    # 体力，"还能扛几下"因此是 ``hp + armor``。**只**进这条斩杀判据——「已受伤」
    # （:func:`_wounded`）仍只看 ``hp < hp_max``（护甲不让任何人看起来受伤）。
    return _damage_to(card, view, seat, wine=wine) >= target.hp + target.armor


# ---------------------------------------------------------------------------
# 记牌 P(闪)（C1，票 20）：只读 view 的公开面 + 静态档位表
# ---------------------------------------------------------------------------


def _conserved_card_count(view: PlayerView) -> int:
    """整局实体牌的**守恒量**：牌堆 + 全部手牌数 + 弃牌堆 + 处理区 + 全部装备 / 判定区 +
    **全部武将牌上的牌**。

    每一项都在 :class:`~sgs.state.PlayerView` 的公开面里（牌堆与他家手牌只有张数，自己的
    手牌是牌面；武将牌上的牌按座位给公开张数 ``hero_zone_count``——票 27）。跨座位的区算
    宿主那一行，与投影口径一致。
    """
    total = view.deck_count + len(view.discard) + len(view.processing)
    for player in view.players:
        total += (
            player.hand_count
            + player.hero_zone_count
            + len(player.equip)
            + len(player.judge)
        )
    return total


def _visible_card_faces(view: PlayerView) -> list[CardRef]:
    """本视角里**看得到牌面**的牌：自己手牌 + **牌面可见的武将牌上的牌** + **借来的手牌** +
    弃牌堆 + 处理区 + 全部装备 / 判定区。

    与 :func:`_visible_cards` 的区别：那张表是选牌步的"可指认集合"（不含两个共享区），
    这张表是记牌的"已出现的牌"（共享区恰恰是最主要的来源）。"牌面可见的武将牌上的牌"
    = 本人当宿主的区 ∨ 他人声明了 ``hand_equivalent_zone`` 的公开区（Q5A / Q7=B；星甘宁
    票 01）；**其余**他人武将牌上的牌**不在**这里：投影只给张数（票 27 的宿主口径不变）。
    **借来的手牌**（bingshi-shi-lusu 票 02）在这里：附随技能的持有者看得见来源座位的那几张
    ⇒ 它们从未知池里扣掉；它们**仍按来源座位的 ``hand_count``** 计入守恒量（
    :func:`_conserved_card_count`），不重复计。
    """
    cards = [
        *view.self_hand,
        *view.hero_zone_cards,
        *view.borrowed_hand,
        *view.discard,
        *view.processing,
    ]
    for player in view.players:
        cards.extend(player.equip)
        cards.extend(player.judge)
    return cards


def _deck_table_is_consistent() -> bool:
    """字面表自身是否自洽：每一档 ``sum(by_type) == total``。

    这是**运行期的 fail-closed 自检**（票 20 D2 的"档位表被改动 ⇒ 记牌关闭"）：改了逐项没
    改总数时，不必等测试就关闭记牌。**一致性漂移**（total 与逐项一起改）运行期看不出来——
    那条由 ``tests/test_heuristic_ai.py`` 的反向对齐测试兜（对准内容包的 `by_type`，漂移即红）。
    三档共 ≤ 90 个整数相加，放在每次询问的评估路径上也不值得缓存。
    """
    return all(
        sum(by_type.values()) == declared_total
        for declared_total, by_type in _DECK_TABLE.values()
    )


def _verified_deck_profile(view: PlayerView) -> tuple[int, Mapping[str, int]] | None:
    """按守恒量反推牌堆档位，返回 ``(总张数, 逐项张数)``；**验不过就答 None**（关闭记牌，不猜）。

    档位**名字**故意不返回：没有读取方（记牌要的是总张数与**整张逐牌名表**——C1 只用
    【闪】那一项，C2 起未知牌期望 / P(【无懈】) / P(【桃】) 都读同一份剩余张数），
    少一个字段就少一处漂移。

    三条判据（spec §6.3 的"不猜"）：

    - 字面表自身自洽（:func:`_deck_table_is_consistent`）；
    - 守恒量必须**恰好等于**某一档的总张数（三档互不相同）——人为少一张（例如构造局面
      少放一张实体牌）也对不上 ⇒ 关闭；票 27 起武将牌上的牌按张数补回守恒量，**不再**因为
      【谦逊】放置而误关；
    - 可见牌面的**同类张数不得超过**该档声明（构造局面 / 串档的机械保护）。
    """
    if not _deck_table_is_consistent():
        return None
    count = _conserved_card_count(view)
    for declared_total, by_type in _DECK_TABLE.values():
        if declared_total != count:
            continue
        seen: dict[str, int] = {}
        for card in _visible_card_faces(view):
            seen[card.type] = seen.get(card.type, 0) + 1
            if seen[card.type] > by_type.get(card.type, 0):
                return None
        return declared_total, by_type
    return None


def _unknown_pool(view: PlayerView) -> tuple[int, Mapping[str, int]] | None:
    """未知池的 ``(张数, 逐牌名剩余张数)``：档位总牌面 − 可见牌面；记牌关闭时答 ``None``。

    未知池 = 牌堆 + 他家手牌 + **他人武将牌上不可见的牌**（它们移出了可数区域、但张数在
    守恒量里；本人武将牌上的牌面已经算进可见面，不会被重复计入）。记牌关闭时（档位 /
    守恒对不上）返回 ``None``，调用方回落到常量贴现。

    C1（票 20）只取【闪】一项；C2（票 23）按**整张逐牌名表**读它：未知牌的期望牌价、
    【无懈可击】与【桃】的概率都从这份剩余张数里算（不再各自从档位表重扣一遍）。
    """
    profile = _verified_deck_profile(view)
    if profile is None:
        return None
    total, by_type = profile
    visible = _visible_card_faces(view)
    remaining = dict(by_type)
    for card in visible:
        left = remaining.get(card.type, 0) - 1
        if left < 0:
            return None
        remaining[card.type] = left
    unknown = total - len(visible)
    if unknown < 0:
        return None
    return unknown, remaining


def _has_card_probability_in_pool(
    pool: tuple[int, Mapping[str, int]], hand: int, types: tuple[str, ...]
) -> float | None:
    """在一份**已知的未知池**里，``hand`` 张手牌至少有一张 ``types`` 里某牌的概率。

    未知池按**无放回**算超几何 ``1 − C(未知 − 该类, h) / C(未知, h)``（spec §6.3 的
    "4 张手牌约 47%"就是 4 张手牌在 standard_108 开局时抽到【闪】的量级）；``None`` =
    这份池子算不出（未知池比手牌还少）。

    **为什么单独一层**：C2 起"目标那一侧"要对**多个座位**各算一次（:func:`_side_holds_probability`），
    未知池只该算一次（``_unknown_pool`` 会走守恒量 + 可见面），故乘除这部分抽出来。
    """
    unknown, remaining = pool
    if hand <= 0:
        return 0.0
    if unknown < hand:
        return None
    matches = sum(remaining.get(type_id, 0) for type_id in types)
    if matches <= 0:
        return 0.0
    if matches >= unknown:
        return 1.0
    # C(未知 − 该类, h) / C(未知, h) = ∏ (未知 − 该类 − i) / (未知 − i)：整数分子分母各乘一次，
    # 最后一次除法——比逐项浮点乘更稳，也不引 math（可见面白名单里没有它）。
    safe = 1
    total = 1
    for index in range(hand):
        safe *= unknown - matches - index
        total *= unknown - index
    return 1.0 - safe / total


def _has_card_probability(
    view: PlayerView, seat: int, types: tuple[str, ...]
) -> float | None:
    """目标 ``seat`` **手里至少有一张** ``types`` 里某牌的概率；记牌关闭时答 ``None``。

    C1 的 P(闪)、C2 的 P(【桃】)、P(【无懈可击】) 共用这一台机器（乘除在
    :func:`_has_card_probability_in_pool`）。

    ``types`` 用**元组**而不是集合：这里要逐项求和，而集合的迭代序逐进程变化
    （``tests/test_source_discipline.py`` ③）；调用方按固定字面量给。

    **武将牌上的牌（票 27；星甘宁票 01 扩可见面）**：牌面可见的区（本人当宿主的 ∨ 他人
    声明了 ``hand_equivalent_zone`` 的公开区，Q5A / Q7=B）都在 ``view.hero_zone_cards``
    里（已出现），每个座位的张数在 ``hero_zone_count`` 里（守恒量）；**其余**他人武将牌上的
    牌只给张数、牌面留在未知池里——与投影的可见口径一致，不是全知读取。
    """
    if not 0 <= seat < len(view.players):
        return None
    # 先判"记牌能不能用"，再看张数：0 手目标的答案恒为 0，但"记牌关闭"必须仍然可见
    # （``None`` = 不知道 / 不可用），否则调用方分不清"没有这张牌"和"没在记牌"。
    pool = _unknown_pool(view)
    if pool is None:
        return None
    return _has_card_probability_in_pool(pool, view.players[seat].hand_count, types)


def _dodge_probability(view: PlayerView, seat: int) -> float | None:
    """目标 ``seat`` **手里至少有一张【闪】**的概率；记牌关闭时答 ``None``。

    机器在 :func:`_has_card_probability`（C2 起三条概率共用一份乘除）；本函数只是把
    "哪一类牌"钉成【闪】——C1 的伤害贴现读它。
    """
    return _has_card_probability(view, seat, _DODGE_TYPES)


def _defended_by_dodge(card: CardRef | None) -> bool:
    """这一张伤害牌是不是靠目标打出【闪】来抵消（【杀】族与【万箭齐发】）。"""
    if card is None:
        return False
    return card.type in _DODGE_DEFENDED_TYPES or _is_slash_card(card)


def _expected_attack_score(damage: int, dodge_probability: float) -> float:
    """这张伤害牌的**期望增量分**（不含 :data:`_DAMAGE_BASE` / 目标数 / 关系项）。

    ``_DAMAGE_POINT_VALUE × (damage × (1 − p) − 1) + _DODGE_CONSUMED_VALUE × p``

    - 第一项 = 期望伤害相对"1 点保底"的增量：p=0 时就是 ``_DAMAGE_POINT_VALUE × (damage − 1)``，
      与旧公式逐字节一致；p=1 时是 ``−_DAMAGE_POINT_VALUE × damage``（这一刀白打）。
    - 第二项 = "躲掉也消耗一张【闪】"的收益（分数单位，见 :data:`_DODGE_CONSUMED_VALUE`）。
      它让普通【杀】在 p 升高时只是**小幅**变差（1 点伤害：0 → −0.4），而不是被全价打折。
    """
    return (
        _DAMAGE_POINT_VALUE * (damage * (1.0 - dodge_probability) - 1.0)
        + _DODGE_CONSUMED_VALUE * dodge_probability
    )


# ---------------------------------------------------------------------------
# 记牌批 2（C2，票 23）：未知牌期望 + 桃 / 无懈的期望
#
# C1 只把【闪】的占比接进了伤害打分（"这一刀会不会被躲掉"）。C2 把同一台记牌机器铺到
# 另外两件**能把已经打出去的牌作废**的牌上——【桃】（濒死 / 救援）与【无懈可击】（锦囊
# 目标）——并把"未知牌一律按 1.0"的魔数换成未知池里一张牌的**期望牌价**。
#
# 四条判据同源：都只读 `_unknown_pool` 的剩余张数 + `_DECK_TABLE`（与 C1 一份档位表），
# 记牌关闭时一律 `None` ⇒ 回落到票 23 之前的行为（"关掉记牌 = 今天"这条仍然成立）。
# ---------------------------------------------------------------------------

_DODGE_TYPES = ("dodge",)
"""P(有【闪】) 的牌名（C1）。元组而不是集合：概率函数要逐项求和，集合迭代序逐进程变化。"""

_NULLIFY_TYPES = ("nullify",)
"""P(有【无懈可击】) 的牌名（C2：锦囊目标能不能整张取消）。"""

_RESCUE_OWN_TYPES = tuple(sorted(_RESCUE_CARD_TYPES))
"""濒死**自救**的牌名（【桃】/【酒】；C2）：元组而不是集合，内容仍只声明一份。"""

_RESCUE_OTHER_TYPES = ("peach",)
"""**别人**救你的牌名：只有【桃】（【酒】只能自救，规则上不能替人回复）。"""

_POOL_SLASH_TYPES = frozenset({"slash", "fire_slash", "thunder_slash"})
"""档位表里按【杀】族计价的牌名（:func:`_pool_card_value`；只作成员判定、不迭代）。

"火【杀】/ 雷【杀】与转化、虚拟【杀】同价"这条在**牌面**那一侧走 :func:`_is_slash_card`；
档位表的键是**牌名字符串**、没有 ``CardRef``，故这里按牌名登记一张小表。

**漂移由测试兜**：``tests/test_heuristic_ai.py::test_the_card_counting_tier_table_matches_the_content_pack``
要求 ``_DECK_TABLE`` 的**每一个**牌名都落在三张字面表之一（本表 / :data:`_CARD_VALUES` /
:data:`_POOL_EQUIPMENT_SLOTS`）——新加第五条【杀】而没登记，它会红（不是运行期静默按兜底价）。
"""

_POOL_EQUIPMENT_SLOTS: Mapping[str, str] = MappingProxyType(
    {
        "ancient_scimitar": "weapon",
        "axe": "weapon",
        "crossbow": "weapon",
        "double_sword": "weapon",
        "green_dragon_blade": "weapon",
        "halberd": "weapon",
        "ice_sword": "weapon",
        "qilin_bow": "weapon",
        "qinggang_sword": "weapon",
        "serpent_spear": "weapon",
        "vermilion_feather_fan": "weapon",
        "eight_diagrams": "armor",
        "renwang_shield": "armor",
        "silver_lion": "armor",
        "vine_armor": "armor",
        "dilu": "horse_defense",
        "hualiu": "horse_defense",
        "jueying": "horse_defense",
        "zhuahuang_feidian": "horse_defense",
        "chitu": "horse_offense",
        "dawan": "horse_offense",
        "zixing": "horse_offense",
    }
)
"""档位表里**装备牌名 → 槽位**的字面表（C2 的未知牌期望按槽位价计，不是一律一件价）。

档位表逐**牌名**记数、装备没有 ``equip`` 这一类（``crossbow`` / ``eight_diagrams`` /
``jueying`` …），故要按 :data:`_SLOT_VALUES` 计价就得知道每个牌名是哪个槽——AI 模块不能
import ``sgs.data``，这张表只能手抄。**漂移由测试兜**：反向对齐测试逐条核「内容包里这个牌名
的 ``subcategory`` 就是这里写的槽位」，改内容包 / 漏登记即红。
"""


def _pool_card_value(type_id: str) -> float:
    """档位表的一个**牌名**值多少分：牌名表 → 【杀】族 → 装备槽位 → 未登记的锦囊兜底。

    与 :func:`_card_value` 同一套价（装备按槽位、未登记的锦囊按一张普通牌），只是入口是
    **牌名字符串**（档位表的键）而不是 ``CardRef``——两处读到同一个概念时价必须一致，
    否则"弃牌时值多少"与"期望里值多少"会各说各话。
    """
    known = _CARD_VALUES.get(type_id)
    if known is not None:
        return known
    if type_id in _POOL_SLASH_TYPES:
        return _CARD_VALUES["slash"]
    slot = _POOL_EQUIPMENT_SLOTS.get(type_id)
    if slot is not None:
        return _SLOT_VALUES.get(slot, _EQUIP_VALUE)
    return _UNREGISTERED_TRICK_VALUE


def _unknown_card_expectation(view: PlayerView) -> float | None:
    """未知池里**一张牌的期望牌价**：``Σ 剩余张数 × 牌价 ÷ 剩余总张数``；记牌关闭 ⇒ ``None``。

    期望牌价随牌局变化：牌堆里【桃】/【杀】被看见得越多、剩下的多为装备时，一张未知牌就
    不值钱（票面"把未知牌一律 1.0 换成未知池期望"）。

    **退化必须干净**（票面验收）：未知池**为空**（全部牌面都看得见）⇒ ``0.0``——没有牌可抽，
    期望就是 0，**不是** :data:`_HIDDEN_CARD_VALUE` 那个 1.0 的魔数。记牌关闭（档位 / 守恒
    对不上）⇒ ``None``，调用方走兜底（票 23 之前的行为）。
    """
    pool = _unknown_pool(view)
    if pool is None:
        return None
    unknown, remaining = pool
    if unknown <= 0:
        return 0.0
    total = sum(
        count * _pool_card_value(type_id) for type_id, count in remaining.items()
    )
    return total / unknown


def _unknown_card_value(view: PlayerView) -> float:
    """一张**看不见牌面的牌**值多少分：记牌可用 ⇒ 未知池期望；关闭 ⇒ :data:`_HIDDEN_CARD_VALUE`。

    票 23 之前这里恒是 1.0。现在只有"记牌关闭"才走那个兜底——与 C1 的"对不上就关闭记牌、
    回到今天的行为"同一条口径（``None`` = 不猜，不是 0）。
    """
    expectation = _unknown_card_expectation(view)
    return _HIDDEN_CARD_VALUE if expectation is None else expectation


_NULLIFY_CONSUMED_VALUE = 1.0
"""锦囊被【无懈可击】取消时对方的代价，用**分数**计（≈ 一张普通牌的价值）。

与 :data:`_DODGE_CONSUMED_VALUE` 同一姿态、**故意各留一个字面量**：那条是"这一刀被躲掉也
消耗一张【闪】"，这条是"这张锦囊被取消也消耗一张【无懈】"；把一条绑到另一条上，调其中
一条的价就会偷偷改掉另一条（与 :data:`_ILLEGAL_PENALTY` / :data:`_ABORT_SKILL_PENALTY`
同一条处置：同值不同义）。
"""


def _expected_with_consumed(value: float, probability: float, consumed: float) -> float:
    """``value × (1 − p) + consumed × p``：一次"可能被作废"的落点的期望分（C2 的共用算式）。

    :func:`_expected_trick_score`（锦囊被无懈取消）与 :func:`_expected_lethal_score`（斩杀被
    桃救回）共用这一行；:func:`_expected_attack_score` **不**共用——那条按"伤害点"计价、
    正负项的形状不同，硬套会把两把尺子混成一把。
    """
    return value * (1.0 - probability) + consumed * probability


def _expected_trick_score(
    value: float, nullify_probability: float | None
) -> float:
    """锦囊的**期望分**：``value × (1 − p) + 一张牌的价 × p``（C2）。

    - ``p`` 为 ``None``（记牌关闭）⇒ 逐值返回 ``value``（票 23 之前的行为）；
    - ``p = 0`` ⇒ 也逐值返回（未知池里没有【无懈】可宣）；
    - ``p = 1`` ⇒ 只剩"对方消耗一张【无懈】"的价——与 :func:`_expected_attack_score` 的
      收益项同一思路；否则"必然被取消"的锦囊与"白扔"同价，AI 分不出好坏。

    **``value <= 0`` 一律不打折**（评审自纠）：补偿项说的是"这张打出去的牌**即使被取消**
    也让对方付出了一张牌"，前提是这一手本来**值得打**。给零收益的【铁索连环】加上一个正的
    补偿价，等于教 AI 为了钓一张【无懈】白打一张牌（还会压过 0.6 的重铸）；负收益的更不该
    被抬高。
    """
    if nullify_probability is None or value <= 0.0:
        return value
    return _expected_with_consumed(value, nullify_probability, _NULLIFY_CONSUMED_VALUE)


_NULLIFIABLE_TRICKS = (
    "dismantlement",
    "snatch",
    "duel",
    "borrowed_sword",
    "fire_attack",
    "iron_chain",
)
"""**单目标、当回合结算**的锦囊：目标手里的【无懈可击】能把整张取消（C2 的登记表）。

两条"不打折"的边界（登记在票 23 的 Answer）：

- **多目标锦囊**（【南蛮入侵】/【万箭齐发】/【五谷丰登】/【桃园结义】）：取消只覆盖**一个**
  目标，整张按一个目标的概率打折会系统性低估；
- **延时锦囊**（【乐不思蜀】/【兵粮寸断】/【闪电】）：它**之后**才结算，取消概率不再由
  "目标此刻的手牌"决定（是整桌的未知池）。

宁可少算（少一次打折）也不算错——这两类保持票 23 之前的常量分。
"""


def _trick_expectation(query: Query, action: Action, total: Score) -> float:
    """把"目标可能用【无懈可击】取消"折进这张锦囊的分（C2 的**唯一**落点）。

    只在 :func:`_score_card_use` 调用：``_score_attack`` 也被本模块别处直接调（测试 / 将来
    的单卡估值），锦囊的取消期望属于"出牌阶段用这张牌"这一步，不掺进纯伤害模型。
    """
    if not isinstance(action, UseCard) or action.card.type not in _NULLIFIABLE_TRICKS:
        return total.finish()
    view = query.view
    others = [
        seat
        for seat in action.targets
        if seat != view.seat and 0 <= seat < len(view.players)
    ]
    if len(others) != 1:
        return total.finish()
    probability = _nullification_probability(view, others[0])
    if probability is not None:
        # ``_expected_trick_score`` 自己含两条"逐值不变"边界（``p`` 缺失 / 总分 ≤ 0）；
        # 不改分时 ``transform`` 不记 0 增量项（见 :meth:`Score.transform`）。
        total.transform(
            "无懈可击的期望",
            lambda value: _expected_trick_score(value, probability),
        )
    return total.finish()


_RESCUE_CONSUMED_VALUE = 1.0
"""斩杀被【桃】救回来时对方的代价，用**分数**计（≈ 一张普通牌的价值）。

与 :data:`_DODGE_CONSUMED_VALUE` / :data:`_NULLIFY_CONSUMED_VALUE` 同一条思路、各留一个字面量：
"这一下没打死"也不是白打——对方的【桃】被消耗掉了；但只抵掉一部分，不把斩杀价抹平。
"""


def _side_willingness(view: PlayerView, target: int) -> tuple[float, ...]:
    """逐座位"**替 ``target`` 出头**"的权重（0..1）：``target`` 自己恒 1，其余按是否与它同阵营。

    第三方之间的阵营不是公开事实，只能用我对这两席的关系权重推：``target`` 是**我的敌人** ⇒
    只有"我的敌人"才是它的盟友（``P(敌)``）；反之用 ``P(友)``（I1 的关系权重，票 21）。
    两边都不是（含配比算不出的中性 ``(0, 0)``）⇒ 0——中立不替任何人出头。

    落点是**桃**那一侧（谁愿意救这个濒死者）；**无懈**那一侧按目标本人收窄，不走这里
    （宽口径没过不劣化闸，见 :func:`_nullification_probability`）。
    """
    enemy_of_target, ally_of_target = _identity_relation(view, target)
    enemy_side = enemy_of_target > ally_of_target
    weights: list[float] = []
    for seat, player in enumerate(view.players):
        if seat == target:
            weights.append(1.0)
        elif seat == view.seat or not player.alive:
            # **我自己不算**：决策是我在做——我不会宣无懈取消自己打出的锦囊，
            # 也还没轮到（或已经错过）用我的【桃】去救那个濒死者。
            weights.append(0.0)
        else:
            enemy, ally = _identity_relation(view, seat)
            weights.append(enemy if enemy_side else ally)
    return tuple(weights)


def _side_holds_probability(
    view: PlayerView,
    target: int,
    own_types: tuple[str, ...],
    other_types: tuple[str, ...],
) -> float | None:
    """``target`` 那一侧**至少有一张**该牌的概率；记牌关闭 / 非法座位 ⇒ ``None``。

    :func:`_side_willingness` 逐座位加权后按 ``1 − Π (1 − p_s × w_s)`` 合并：
    ``target`` 自己用 ``own_types``（自救 / 无懈），别人用 ``other_types``（替它出手的牌）。
    未知池只算一次（:func:`_has_card_probability_in_pool`），不逐座位重跑去守恒量。

    **近似（登记在票 23 的 Answer）**：逐座位独立按超几何估，而同一张牌不可能落在两处——
    严格口径要多元超几何。独立相乘会**略微高估**"多处出手"，对出手的一方保守。
    """
    if not 0 <= target < len(view.players) or not view.players[target].alive:
        return None
    pool = _unknown_pool(view)
    if pool is None:
        return None
    missed = 1.0
    for seat, weight in enumerate(_side_willingness(view, target)):
        if weight <= 0.0:
            continue
        types = own_types if seat == target else other_types
        probability = _has_card_probability_in_pool(
            pool, view.players[seat].hand_count, types
        )
        if probability is None:
            return None
        missed *= 1.0 - probability * weight
    return 1.0 - missed


def _rescue_probability(view: PlayerView, seat: int) -> float | None:
    """``seat`` 被打进濒死后**被救回来**的概率（C2 的"桃期望"）；记牌关闭 / 非法座位 ⇒ ``None``。

    两个来源（都只读公开面 + :data:`_DECK_TABLE`）：

    1. **他自己手里的【桃】/【酒】**（濒死自救：酒只对自己生效）；
    2. **他那一侧的其他人手里的【桃】× 救援意愿**（意愿见 :func:`_side_willingness`）。

    **一局只算一次**：不建模"救回来又被打死"的连锁（登记在票 23 的 Answer）。
    """
    return _side_holds_probability(view, seat, _RESCUE_OWN_TYPES, _RESCUE_OTHER_TYPES)


def _nullification_probability(view: PlayerView, seat: int) -> float | None:
    """这张锦囊在 ``seat`` 身上**被宣【无懈可击】取消**的概率；记牌关闭 ⇒ ``None``。

    **收窄到目标本人（有实测依据，不是漏做）**：只数 ``seat`` **自己**手里的【无懈】，不数
    它那一侧的盟友。宽口径（盟友 × 关系权重，与 :func:`_rescue_probability` 同一台机器）在
    本票的第二轮曾整版落地，``promote`` 768 副**没过不劣化闸**（对父版本 ``-0.0143``、
    CI ``[-0.0456, 0.0143]``、CI 下界低于 δ=0.0319）⇒ 按 spec §6.7 的停手线回退到收窄档。
    语义上的收窄也站得住：无懈是**留住的一张牌**，盟友替一个单目标锦囊宣它的意愿本来就低，
    "手里有无懈 ⇒ 一定宣"只在**目标自己**身上近似成立。逐条读数见台账 `ai-v7` 口径说明。
    """
    return _has_card_probability(view, seat, _NULLIFY_TYPES)


def _expected_lethal_score(view: PlayerView, seat: int) -> float:
    """斩杀分的**期望**：``_LETHAL_STRIKE_VALUE × (1 − p) + 一张牌的价 × p``（C2）。

    ``p`` = :func:`_rescue_probability`；记牌关闭（``p = None``）⇒ 逐值返回
    :data:`_LETHAL_STRIKE_VALUE`（票 23 之前的行为）。
    """
    probability = _rescue_probability(view, seat)
    if probability is None:
        return _LETHAL_STRIKE_VALUE
    return _expected_with_consumed(
        _LETHAL_STRIKE_VALUE, probability, _RESCUE_CONSUMED_VALUE
    )


# ---------------------------------------------------------------------------
# 分项打分（`ai-view` 票 02）：``Score`` 累加器
#
# 改写前每个 ``_score_*`` 把各项内联成 ``score += …``，总分是一个 float——"这一步加到了
# 什么"只能回去读代码。``Score`` 把"算分"与"记分"收进同一份代码：**默认只累加**
# （与内联加法逐浮点相同），**开 trace 才记明细**（``((项名, 值), …)``），供回放台
# （票 03）直接展示。工具侧不复算分项——复算就是第二份真源，必然漂。
# ---------------------------------------------------------------------------


class Scored(float):
    """一次打分的**结果**：float 值 + trace 打开时记下的分项（`ai-view` 票 02）。

    ``float`` 子类 ⇒ 既有的比较 / 四则 / ``pytest.approx`` 全部照旧，``_score_*`` 的
    "返回 float"契约不动。:meth:`Score.add` 认出它时**接住分项**（而不是再记一行聚合项），
    于是嵌套打分器的明细在外层保留下来——``_score_play_phase → _score_card_use →
    _score_attack`` 这条主路径上，玩家看到的仍是"伤害牌底价 / 目标数 / 期望伤害 / 敌我
    关系"，不是一行"伤害牌 3.75"。
    """

    items: tuple[tuple[str, float], ...]

    def __new__(
        cls, value: float, items: tuple[tuple[str, float], ...]
    ) -> "Scored":
        result = super().__new__(cls, value)
        result.items = items
        return result


class Score:
    """候选分数的累加器：分项与总分由**同一份代码**产出（`ai-view` 票 02 / spec §2.1）。

    **默认只累加**：:meth:`add` 就是一次 float 加法，与改写前内联的 ``score += …`` 逐
    浮点相同，且不分配明细。**开启 trace**（:meth:`tracing`）后 :meth:`finish` 返回
    :class:`Scored`（仍是 float），它的 ``items`` 就是这一层的分项。票 03 的用法：

    ``with Score.tracing(): value = scorer(query, action); value.items``

    分项是**扁平**的：被调用的打分器返回 :class:`Scored` 时，它的分项被接进外层，故
    "分项之和 == 返回值"在每一层都成立（``transform`` 的增量项允许 1 ulp 误差）。不把
    树形结构塞进 Score：票 03 要的是"这一步为什么这么打"的加法明细，不是另一套嵌套模型。

    项名是**人话短语**（"伤害牌底价" / "斩杀"），不是变量名；一个打分器的项名集合是它的
    解释契约——**改名 = 历史解释不可比**，只在改解释口径的票里动。

    单线程：AI 决策是纯函数、引擎不并发，故 trace 用一个类级开关而不是 contextvar / 锁。
    """

    _tracing: bool = False

    def __init__(self) -> None:
        self._total = 0.0
        self._items: list[tuple[str, float]] | None = (
            [] if Score._tracing else None
        )

    def add(self, name: str, value: float) -> None:
        """累加一项：``total += value``；trace 打开时记 ``(项名, 值)``。

        ``value`` 若是另一个打分器刚返回的 :class:`Scored`，**接住它的分项**而不是再记一
        行聚合项——这一项就是它那些分项的和，分项之和与总分因此不会差两份。
        """
        self._total += value
        if self._items is None:
            return
        if isinstance(value, Scored):
            self._items.extend(value.items)
        else:
            self._items.append((name, value))

    def transform(self, name: str, change: Callable[[float], float]) -> None:
        """对**已累加的总分**做一次变换（"被取消 / 被救回的期望"），记成一项**增量**分。

        增量而不是"改写后每项"：分项之和仍等于总分（浮点允许 1 ulp 误差），且变换只写在
        这一处（:func:`_trick_expectation` 是唯一使用者），不必把同一个算式抄进每一项。
        **没改分**（``_expected_trick_score`` 的逐值不变边界）就不记 0 增量项——但分支
        本身该有的 0 分项仍由 ``add`` 记，两者不是一回事。
        """
        before = self._total
        after = change(before)
        self._total = after
        if self._items is not None and after != before:
            self._items.append((name, after - before))

    def finish(self) -> float:
        """结束一层打分：trace 打开时返回带分项的 :class:`Scored`，否则就是 float。"""
        if self._items is None:
            return self._total
        return Scored(self._total, tuple(self._items))

    @classmethod
    @contextmanager
    def tracing(cls) -> Iterator[None]:
        """打开 trace：``with Score.tracing(): value = scorer(query, action)``。"""
        previous = cls._tracing
        cls._tracing = True
        try:
            yield
        finally:
            cls._tracing = previous




def _weighted_candidate_score(
    scorer: Callable[[Query, Action], float],
    query: Query,
    action: Action,
    token: str | None = None,
) -> float:
    """带权候选分：``Σ 项值 × weight(b|项名[ @token])``（`ai-view` 票 08b / `ai-train` 08a）。

    只在 :func:`sgs.agents.weights.has_fitted_b` 为真时走这条路（有拟合值的版本）；空表时
    ``respond`` 直接用打分器的 float，**逐 float 等于 08a 的落地态**、也不多分配一次 trace。

    ``token`` 是询问级的局面桶（``features.bucket``；无桶表 / 旧版本 ⇒ ``None``）。桶化在
    **权重读口**完成（``b_weight_cached`` 的回落链 桶键 → 基键 → 锚），这里不另算桶，也
    不改任何项值——故"权重全 1 时逐 float 等于原 ``Score`` 总分"仍是同一个算式。

    trace 必须打开：B 族的值**只**来自既有的 ``Score.add`` 分项（票 02），这里不另算任何
    几何 / 概率 / 记牌量（spec §2.7 的"B 族不许另算"）。项名即键名，查表走缓存读口。
    """
    with Score.tracing():
        value = scorer(query, action)
    items = getattr(value, "items", None)
    if items is None:
        raise ValueError(f"{query.kind} 的打分器没有交出分项：带权打分只能从 Score trace 派生")
    total = 0.0
    for name, item in items:
        total += item * weight_policy.b_weight_cached(name, token)
    return total

def _item_score(name: str, value: float) -> float:
    """**单分项**分数的快捷写法（常量分支 / 委托分支用）。

    与多分项打分器同一条 trace 契约：分支里也得有一个项名，否则票 03 只能对一条分支显示
    空白解释。
    """
    total = Score()
    total.add(name, value)
    return total.finish()


def _net_score(gain_name: str, gain: float, cost: float) -> float:
    """**一收一付**两项的分数：``gain − cost``（"收益 − 牌价"的共用写法）。

    技能打分器里重复出现的形状（回复 − 牌价 / 换牌收益 − 牌价 / 反间收益 − 牌价…）。项名
    统一：收益用本技能的短语，代价一律叫 :data:`_PRICE_ITEM`（"牌价"是同一个概念：一张牌
    离开我的手）。
    """
    total = Score()
    total.add(gain_name, gain)
    total.add(_PRICE_ITEM, -cost)
    return total.finish()


_PRICE_ITEM = "牌价"
"""牌类代价的**唯一**项名（弃 / 给 / 付 出去的都是同一个概念：一张牌的价）。"""


# ---------------------------------------------------------------------------
# 每类询问一个 scorer：``(query, action) -> float``
# ---------------------------------------------------------------------------


def _score_attack(action: Action, view: PlayerView) -> float:
    """伤害期望：目标非己方**基本为正**（确认盟友会被关系项压到过牌之下）；每一点
    **预期**伤害与"躲掉也消耗一张牌"各自计价。

    多目标（【万箭】/【南蛮】/方天三杀）逐目标累加，关系项也逐目标累加 ⇒ "敌方收益 −
    盟友损失"的期望差分天然成立，不需要第二套 AoE 判据（`ai-view` 票 01）。

    ``targets`` 只出现在 :class:`~sgs.state.UseCard` 上；``PlayCard``（打出）无目标，
    故按"无目标"读——打出伤害牌在出牌阶段本就不产生伤害。

    目标穿戴（公开信息）会修正实际伤害（:func:`_damage_to`）：普通【杀】打藤甲 = 0 ⇒
    扣 :data:`_WASTED_ATTACK_PENALTY`；火【杀】打藤甲 = 2 ⇒ 每多一点加
    :data:`_DAMAGE_POINT_VALUE`。于是"火杀 vs 藤甲选火杀"与"普通杀避开藤甲"都不需要
    专门的牌名分支，只读同一张公开装备表。

    **斩杀项（D2，票 19）**：目标**这一下就死**（判据见 :func:`_lethal_to`）时再加
    :data:`_LETHAL_STRIKE_VALUE`——残局里"一刀能斩的 1 体力目标"因此压过"更健康的已明
    敌人"，而伤害不够时一分不加（藤甲把这一刀挡成 0 ⇒ 照样是浪费）。

    **记牌 P(闪)（C1，票 20）**：**靠【闪】抵消**的伤害牌（【杀】族 / 【万箭齐发】）且
    记牌可用时，把"每张手牌 0.25 的常量贴现"换成
    :func:`_expected_attack_score`——未知池里【闪】的占比导出目标有闪的概率，期望伤害
    （负项）与"躲掉也消耗一张牌"（正项）一起算。记牌关闭（档位 / 守恒对不上）或不靠
    【闪】抵消的伤害牌（【决斗】/【南蛮】要求【杀】）**仍走常量贴现**，与票 20 之前一致。
    伤害为 0 的无效目标不进概率模型：那本来就不该出。

    **记牌桃期望（C2，票 23）**：目标**这一下就死**时，斩杀项不再是满价——按
    :func:`_expected_lethal_score` 折成期望（濒死者自己 / 同阵营座位的【桃】可能把他救回来；
    救回来也消耗对方一张【桃】）。记牌关闭 ⇒ 逐值回到 :data:`_LETHAL_STRIKE_VALUE`。
    """
    targets = tuple(action.targets) if isinstance(action, UseCard) else ()
    total = Score()
    if not targets:
        total.add("无目标", _DAMAGE_BASE)
        return total.finish()
    me = view.seat
    others = [
        seat
        for seat in targets
        if seat != me and 0 <= seat < len(view.players) and view.players[seat].alive
    ]
    if not others:
        total.add("只指向自己", -_SAVE_VALUE)
        return total.finish()
    card = getattr(action, "card", None)
    total.add("伤害牌底价", _DAMAGE_BASE)
    total.add("目标数", _TARGET_BONUS * len(others))
    for seat in others:
        hand_defense = _HAND_DEFENSE_WEIGHT * min(
            view.players[seat].hand_count, _HAND_DEFENSE_CAP
        )
        damage = _damage_to(card, view, seat)
        if damage <= 0:
            total.add("打不动（被防具挡下）", -_WASTED_ATTACK_PENALTY)
            total.add("目标手牌防御", -hand_defense)
        else:
            dodge_probability = (
                _dodge_probability(view, seat) if _defended_by_dodge(card) else None
            )
            if dodge_probability is None:
                total.add("伤害点数", _DAMAGE_POINT_VALUE * (damage - 1))
                total.add("目标手牌防御", -hand_defense)
            else:
                total.add(
                    "期望伤害",
                    _expected_attack_score(damage, dodge_probability),
                )
        # 关系项（`ai-view` 票 01）：``_RELATION_FOCUS × (P敌 − P友)``。票 21 的"打盟友
        # 没有额外惩罚"正是实机 seed 7032 里忠臣回头打主公的根因：主公是唯一合法目标
        # 时这张【杀】拿满底价 4.0，打得到就打。"主公"那一格另有规则级 veto
        # （:func:`_lord_veto_applies`），因为负分压不住斩杀项。
        total.add("敌我关系", _relation_term(view, seat))
        if _lethal_to(card, view, seat):
            total.add("斩杀", _expected_lethal_score(view, seat))
    return total.finish()


def _slash_target_pairs(query: Query) -> list[tuple[UseCard, int]]:
    """候选面里 **【杀】族 × 合法目标** 的成对清单（自己 / 越界 / 已阵亡都跳过）。

    【酒】的"加这一口正好斩杀"（:func:`_wine_enables_kill`）与 D4 的"先装这一手才斩得掉"
    （:func:`_equip_setup_score`）问的是**同一批**候选与目标，故扫描只留这一份：两边各抄
    一遍的话，一边补了"存活 / 不可达"之类的过滤，另一边会悄悄漂开（评审 Standards 轴
    2026-10-31 指出的 Duplicated Code）。**只产出真实候选**，不替引擎补候选面；候选面本来
    就只是几张牌，收成 list 比再引一个迭代器类型便宜。
    """
    view = query.view
    pairs: list[tuple[UseCard, int]] = []
    for action in query.legal_actions:
        if not isinstance(action, UseCard) or not _is_slash_card(action.card):
            continue
        for seat in action.targets:
            if seat == view.seat or not 0 <= seat < len(view.players):
                continue
            if not view.players[seat].alive:
                continue
            pairs.append((action, seat))
    return pairs


def _wine_enables_kill(query: Query) -> bool:
    """【酒】用下去**真的能造成击杀**吗：某个合法【杀】目标正好差这 1 点。

    只读公开面：目标体力、目标装备（藤甲 / 白银狮子 / 古锭刀）、自己的 ``wine_active``
    与**手里的【杀】候选**（候选由引擎从真局面生成）。判据是"这一刀现在打不死、加【酒】
    正好打死"——两条都走 :func:`_lethal_to` 同一份斩杀判据（D2 的斩杀项也读它，故"酒是
    斩杀"与"这一刀是斩杀"不会各说各话）：目标现在不是斩杀、且 ``wine=True`` 的推演是斩杀。

    白银狮子的封顶把【酒】的 +1 也封在 1 点里（除非我装备青釭剑越过防具），故那种局面下
    ``_lethal_to(wine=True)`` 与现在同值 ⇒ 不是斩杀。已经能一刀打死时【酒】是多余的——
    那条不算"能击杀"，故 AI 不会为补刀白白扔掉【酒】。
    """
    view = query.view
    for action, seat in _slash_target_pairs(query):
        if _lord_is_vetoed_target(view, seat):
            # 主公 veto 是**规则**：这一刀到时候会被摘掉 ⇒ 为它喝酒是白扔（`ai-view` 票 01）。
            continue
        # ``_lethal_to`` 已经吸收了两条旧边界：伤害 0（普通【杀】打藤甲）时加酒也无效、
        # 白银狮子把 +1 封掉时"加酒正好打死"不成立——两者都落在"现在与酒后同为不斩杀"。
        if not _lethal_to(action.card, view, seat) and _lethal_to(
            action.card, view, seat, wine=True
        ):
            return True
    return False


def _score_wine(query: Query, view: PlayerView) -> float:
    """【酒】的出牌阶段用法：只在"下一张【杀】+1 正好斩杀"时值得，否则白扔。

    两种用法共用一个每回合一次的计数键，故出牌阶段把【酒】喝掉就再也救不了自己；
    "杀不掉也先来一口"在 AI 的估值里是**负分**（低于结束阶段），一条也不浪费。
    """
    del view
    if _wine_enables_kill(query):
        return _item_score("补刀酒", _WINE_LETHAL_VALUE)
    return _item_score("白喝（这一口救不了自己）", _WINE_WASTE_PENALTY)


def _elemental_ready(view: PlayerView) -> bool:
    """我手里 / 装备上有没有**属性伤害**的引线（横置敌人才有传导的下一棒）。

    只读公开面：自己的手牌牌面（对自己是已知的）与装备区的【朱雀羽扇】（把普通【杀】
    变火【杀】）。【火攻】不算：它的伤害要再来一张同花色手牌才成立，链式"先串再烧"的
    估值不把两步赌在一张牌上。
    """
    me = _me(view)
    if _wears(me, _VERMILION_FAN):
        return True
    return any(card.type in _ELEMENTAL_SLASH_TYPES for card in view.self_hand)


def _score_iron_chain(action: Action, view: PlayerView) -> float:
    """【铁索连环】：每个目标**独立 toggle**，收益 = 各目标横置 / 重置的收益之和。

    每条分支按 :func:`_identity_relation` 的 ``P(敌)`` / ``P(友)`` **加权**（I1，票 21）：

    - 已在连环上的**自己 / 盟友** ⇒ 重置是好的（脱离传导名单）；
    - 已在连环上的**敌人** ⇒ 重置是亏的（替他拆引线）；
    - 未横置的**自己 / 盟友** ⇒ 纯亏（替对手接上引线）；
    - 未横置的**敌人** ⇒ 只有手里有属性引线时才值得（先串起来，下一刀火【杀】烧过去）。

    中性的座位（``(0, 0)``，如无身份局、配比算不出）一分不加——与 I1 之前一致。别退回
    ``if/elif`` 的两档写法：0/1 时结果虽然相同，但未知座位会被当成"无收益的中性"，那正是
    概率档要修的那一格（7 人局起，主公眼里的未知座位 P(敌) 已经明显大于 P(友)）。

    没有收益时分数为 0：低于「重铸」（:data:`_REFORGE_VALUE`）⇒ 走重铸而不是空放。
    """
    targets = tuple(action.targets) if isinstance(action, UseCard) else ()
    if not targets:
        return _item_score("无目标", 0.0)
    elemental = _elemental_ready(view)
    total = Score()
    for seat in targets:
        if not 0 <= seat < len(view.players):
            continue
        enemy, ally = _identity_relation(view, seat)
        if view.players[seat].chained:
            total.add("重置盟友（脱离传导）", _IRON_CHAIN_RESET_FRIENDLY_VALUE * ally)
            # 常量名是 ``..._PENALTY``（M6 P0 之前这一行写成了不存在的 ``..._VALUE``：该分支
            # 在启用池 16 名时没被随机对局走到，扩到 19 名后第一次命中就 NameError；回归
            # 测试见 `tests/test_m5_ai_military.py`）。
            total.add(
                "重置敌人（替他拆引线）", -_IRON_CHAIN_RESET_ENEMY_PENALTY * enemy
            )
        else:
            total.add(
                "串上盟友（替对手接引线）",
                -_IRON_CHAIN_EXPOSE_FRIENDLY_PENALTY * ally,
            )
            if elemental:
                total.add(
                    "串上敌人（下一棒烧过去）",
                    _IRON_CHAIN_CHAIN_ENEMY_VALUE * enemy,
                )
    return total.finish()


def _score_fire_attack(action: Action, view: PlayerView) -> float:
    """【火攻】：目标有手牌 + 自己**还有别的牌**可弃才可能造成伤害，否则不出。

    同花色弃牌是可选步（目标先亮一张，AI 再决定弃不弃），故"值不值"在弃牌那一步
    （:data:`_FIRE_ATTACK_DISCARD_VALUE`）再算一次；这里只回答"这一步值不值得开"：
    手里只剩这张火攻（没有同花色牌可弃）或只点自己 ⇒ 负分，宁可结束阶段。
    """
    targets = tuple(action.targets) if isinstance(action, UseCard) else ()
    me = view.seat
    others = [
        seat
        for seat in targets
        if seat != me and 0 <= seat < len(view.players) and view.players[seat].alive
    ]
    spare = len(view.self_hand) - 1
    if not others or spare <= 0:
        return _item_score("没有同花色牌可弃", _FIRE_ATTACK_NO_SPARE_PENALTY)
    total = Score()
    total.add("火攻底价", _FIRE_ATTACK_BASE)
    total.add(
        "多余的手牌",
        _FIRE_ATTACK_SPARE_WEIGHT * min(spare, _FIRE_ATTACK_SPARE_CAP),
    )
    for seat in others:
        if _wears(view.players[seat], _VINE_ARMOR):
            total.add("藤甲（2 点伤害）", _FIRE_ATTACK_VINE_BONUS)
        total.add("敌我关系", _relation_term(view, seat))
    return total.finish()


def _score_reforge(action: Action, view: PlayerView) -> float:
    """重铸：换一张牌（不是使用、不占次数、不触发使用锦囊类技能）——代价是**这张牌本身**。

    基线取【铁索连环】的牌价（:data:`_CARD_VALUES` 的 ``iron_chain``）：重铸这张牌换一张
    摸牌，净收益 = :data:`_REFORGE_VALUE` 减去"这张牌比【铁索连环】贵多少"。于是

    - 【铁索连环】自己恒得 :data:`_REFORGE_VALUE`（既有口径：没收益时重铸它，见
      :func:`_score_iron_chain` 的"没有收益时分数为 0"）；
    - 更贵的牌（【桃】/【闪】/【杀】/【无懈可击】）得**负分** ⇒ 不会为了重铸白扔好牌；
    - 更便宜的牌（【闪电】一类）仍按重铸的收益拿正分。

    huo-mobile-batch 票 02 之前恒 0.6——那时只有【铁索连环】自己可重铸（它本来就是
    "不想要才重铸"的牌），庞统【连环】把重铸能力扩到**任意♣手牌**之后，恒 0.6 会让 AI
    为 0.6 分扔掉梅花【桃】/【无懈可击】/【杀】。代价不夹下限：负分才能输给「什么都不做」。
    """
    assert isinstance(action, Reforge)
    baseline = _CARD_VALUES["iron_chain"]
    total = Score()
    total.add("重铸收益", _REFORGE_VALUE)
    total.add("这张牌的代价", baseline - _card_value(action.card, view=view))
    return total.finish()


# ---------------------------------------------------------------------------
# 装备先手（D4，票 25）：装上之后这一刀才"打得死" ⇒ 先装，再杀
# ---------------------------------------------------------------------------


def _equipment_after(me: PlayerPublic, card: CardRef) -> tuple[CardRef, ...]:
    """把我装上 ``card`` 之后的**装备区**写出来：同槽位替换，其余槽位原样。

    "换刀之后旧刀的效果不再生效"是规则事实，故这里不能把新旧两把武器叠加——古锭刀替下
    青釭剑之后，普通【杀】打【藤甲】重新变成 0 点（:func:`_damage_to` 只读装备区的牌面）。
    """
    return (*(equipped for equipped in me.equip if equipped.slot != card.slot), card)


def _view_wearing(view: PlayerView, card: CardRef) -> PlayerView:
    """"假如我把这张装备装上"的视角副本：只改自己的装备区，其余逐字段原样。

    这个副本的唯一用途是把"装上之后伤害是多少"交回 :func:`_damage_to`——**同一份**伤害
    模型（藤甲 / 白银狮子的封顶、青釭剑的无视防具、古锭刀的手牌数判据都在里面）。另抄
    一份"假如"算式就是第二处会漂的伤害模型，故这里只造局面、不算规则。
    """
    me = view.players[view.seat]
    players = list(view.players)
    players[view.seat] = me.model_copy(update={"equip": _equipment_after(me, card)})
    return view.model_copy(update={"players": tuple(players)})


def _keeps_reach(me: PlayerPublic, card: CardRef) -> bool:
    """换上 ``card`` 之后，**现在合法的【杀】目标会不会因为射程变短掉出候选面**。

    装上装备是**同槽位替换**：把【麒麟弓】(射程 5) 换成【古锭刀】(射程 2) 之后，距离 3 的
    目标不再是【杀】的合法目标——"先装后杀"在这一格根本不成立（装完反而够不着，白装一手）。
    只比两件装备的**牌面事实** ``attack_range``：新射程 ≥ 现射程 ⇒ 现在够得着的都还够得着；
    该槽位本来没装武器 ⇒ 只会变长或不变；这件装备本来就不带射程（防具 / 坐骑 / 宝物）
    ⇒ 不影响【杀】的合法性。

    这里**不预测**"具体掉哪些目标"：``PlayerView`` 里没有距离，自己算一遍就是把距离规则
    抄第二份。宁可少赚一手（射程可能变短时一律不追加分），不可白装一手。
    """
    if card.attack_range is None:
        return True
    worn = next((equipped for equipped in me.equip if equipped.slot == card.slot), None)
    if worn is None or worn.attack_range is None:
        return True
    return card.attack_range >= worn.attack_range


def _equip_setup_score(query: Query, card: CardRef) -> float:
    """装这件装备这一步的分（D4，票 25）：**只在"先装后杀能把打不死变成打死"时**抬高。

    窄面判据（票面原文）：装上 ``card`` 之后，**真实候选面**里某张【杀】对某个目标的实际
    伤害从"打不死"（:func:`_lethal_to` 假）变成"打得死"（真）⇒ 这一手必须排在**那条
    【杀】之前**。否则 AI 会先把那 1 点伤害打出去、把残局放跑——古锭刀（目标 0 手时 +1）
    与青釭剑（越过藤甲 / 白银狮子的封顶）就是这一格。

    **够得着才算**（评审 B2）：伤害够但**射程变短**时，那个目标装完就不再是合法目标，
    "先装后杀"整条链不成立 ⇒ 走 :func:`_keeps_reach` 一律不追加分。

    其余一切情形（含"装上也不改斩杀"、非武器 / 已经装着同一件 / 射程可能变短）
    **逐值不变**，仍是 :data:`_EQUIP_PLAY_VALUE`：本票不给装备的通用优先级加权重，
    也不做多步规划。

    比较用**那条【杀】现在的分**（同一询问、同一视角），故抬高的幅度只买"先后"这一格；
    装完之后那条【杀】的伤害变了，斩打分（:func:`_score_attack` 的斩杀项）下一步自然跟着变。
    """
    view = query.view
    if not _keeps_reach(view.players[view.seat], card):
        return _EQUIP_PLAY_VALUE
    after = _view_wearing(view, card)
    unlocked: float | None = None
    for action, seat in _slash_target_pairs(query):
        if _lord_is_vetoed_target(view, seat):
            continue  # 主公 veto（票 01）：这一刀到时候会被摘掉 ⇒ 不为它先装
        if _lethal_to(action.card, view, seat):
            continue
        if not _lethal_to(action.card, after, seat):
            continue
        score = _score_attack(action, view)
        if unlocked is None or score > unlocked:
            unlocked = score
    if unlocked is None:
        return _EQUIP_PLAY_VALUE
    return max(_EQUIP_PLAY_VALUE, unlocked + _EQUIP_SETUP_MARGIN)


def _equipment_denial(action: Action, view: PlayerView) -> float:
    """拆 / 顺这一手能从目标装备区拿走什么：目标装备里按 :data:`_DENIAL_VALUES` 最贵的那件。

    `ai-view` 票 14 的选位层：拆有 +1 马的敌人与拆空手敌人原来同分（都只有"锦囊底价 +
    敌我关系"），于是 AI 永远先拆手牌多的那个。这一项把"目标身上挂着的效果"补进来，
    目标是**挑一个**座位（单体锦囊），故只取被挑中座位里的最大值，不做求和。

    其余牌名 / 非拆顺动作恒 ``0.0``（逐值不变）；目标是自己时也 ``0.0``。关系项照旧由
    :func:`_harmful_trick_relation` 单独记；这一项再乘目标的 ``P(敌)``（:func:`_identity_relation`
    的敌人那一侧）——与 :func:`_relation_term` 同一个权重口径：

    - 已明确认的盟友 ⇒ ``P(敌) = 0`` ⇒ 这一项**不补贴**"拆盟友"，票 01 的"确认盟友总分低于
      过牌"因此不被这 4.6 分翻回来（不乘的话 ``3.0 + 4.6 − 5.0 > 0``）；
    - 已明确认的敌人 / PvE 敌人 ⇒ 满额，目标之间就按"拆掉之后我少挨多少"排序；
    - 未知座位 ⇒ 按后验的 ``P(敌)`` 打折（拿不准就别为那件装备把候选抬过过牌）。
    """
    card = getattr(action, "card", None)
    if card is None or card.type not in _DENIAL_TRICKS:
        return 0.0
    best = 0.0
    for seat in _chosen_seats(action):
        if seat == view.seat or not 0 <= seat < len(view.players):
            continue
        enemy, _ally = _identity_relation(view, seat)
        if enemy <= 0.0:
            continue
        for equip in view.players[seat].equip:
            best = max(best, enemy * _denial_value(equip, view=view))
    return best


_DECK_TOP_USE_VALUE = 0.4
"""用**牌堆顶那张**的加价（feng-simayi 票 02；用户 2026-12-07 裁 Q3 = A）。

用掉的牌堆顶牌**不消耗手牌**（它从牌堆顶离场，不入手牌）——同样的牌面，从牌堆顶用比从手牌
用便宜。只在 ``view.deck_top`` 里有这张牌时加，故没有【鹰视】载体的对局逐值不变。
"""


def _score_card_use(query: Query, action: Action) -> float:
    """出牌阶段使用一张牌的局部收益（伤害 ＞ 装备 ＞ 过牌；【桃】只在受伤时用）。

    **记牌无懈期望（C2，票 23）**：单目标、当回合结算的锦囊（:data:`_NULLIFIABLE_TRICKS`）
    再乘一道"目标手里有【无懈可击】吗"的期望（:func:`_trick_expectation`）——被取消也不是
    白打，对方的【无懈】被消耗掉。记牌关闭 / 多目标 / 延时锦囊 ⇒ 逐值不变。

    **装备先手（D4，票 25）**：装备分不再恒为 :data:`_EQUIP_PLAY_VALUE`，先问
    :func:`_equip_setup_score`"装上之后**候选面里**那张【杀】是不是才打得死"；
    不是 ⇒ 逐值不变。**只看 ``legal_actions``**：转化技的【杀】产物住在
    ``transform_preactivations``（W4-fix-2 从候选面收回），本判据看不到它们。

    **单体有害锦囊按目标过关系项（`ai-view` 票 01）**：非伤害分支不再一律走
    :data:`_TRICK_VALUES` 的常量分——拆 / 顺 / 乐 / 兵粮 / 借刀这类牌多一个
    :func:`_harmful_trick_relation`（逐 ``targets + designations``）。伤害牌与【火攻】
    各自在 :func:`_score_attack` / :func:`_score_fire_attack` 里已经算过，不在这里重算。

    **拆 / 顺按目标装备的效果定价（`ai-view` 票 14）**：这两张牌再多读一格
    ``PlayerPublic.equip``（读点表 ``"players"`` 里已有的公开字段，**不新增读点**），按
    目标装备里最贵的那件补 :func:`_equipment_denial`；其余牌逐值不变。
    """
    assert isinstance(action, (UseCard, PlayCard))
    view = query.view
    card = action.card
    total = Score()
    # 牌堆顶那张用掉**不花手牌**（feng-simayi 票 02；Q3 = A）：同一张牌面从牌堆顶用更便宜。
    if any(item.card_id == card.card_id for item in view.deck_top):
        total.add("牌堆顶可用", _DECK_TOP_USE_VALUE)
    if _damage_card(card):
        total.add("伤害牌", _score_attack(action, view))
    elif card.type == "wine":
        total.add("酒", _score_wine(query, view))
    elif card.type == "peach":
        total.add("回复", _HEAL_VALUE if _wounded(view) else 0.0)
    elif card.type == "iron_chain":
        total.add("铁索连环", _score_iron_chain(action, view))
    elif card.type == "fire_attack":
        total.add("火攻", _score_fire_attack(action, view))
    elif card.slot is not None:
        total.add("装备先手", _equip_setup_score(query, card))
    else:
        total.add("锦囊底价", _TRICK_VALUES.get(card.type, _UNREGISTERED_TRICK_VALUE))
        # 单体有害锦囊按**目标**过关系项（`ai-view` 票 01）：票面那条实机同样的缺口——
        # 忠臣手里有【过河拆桥】就拆主公。有益 / 自己 / 全体锦囊逐值不变。
        total.add("敌我关系", _harmful_trick_relation(action, view))
        # 拆 / 顺再补一项"目标身上挂着什么"（`ai-view` 票 14）：+1 马 / 防具的效果价
        # 远高于一张牌，目标之间因此按"拆掉之后我少挨多少"排序，而不是只看手牌数。
        # **只给拆 / 顺记这一项**：其余锦囊的项集与解释面逐值不变（记一个恒 0 的项会把
        # 它们的 B 族键空间也撑宽一格，虽然不改分）。
        if card.type in _DENIAL_TRICKS:
            total.add("目标装备价值", _equipment_denial(action, view))
    return _trick_expectation(query, action, total)


def _score_play_phase(query: Query, action: Action) -> float:
    """``PLAY_PHASE``：能造成伤害且关系项为正 ＞ 装备 ＞ 过牌；技能查语义表。

    后半句的"关系项为正"是 `ai-view` 票 01 之后的口径：确认盟友的目标会被
    :func:`_relation_term` 压到过牌（0.0）之下，不再是"目标非己方恒正"。

    次序不是死的：装备在"先装后杀才斩得掉"时会被抬到那条【杀】之前（D4，票 25），
    见 :func:`_equip_setup_score`。

    **主公 veto（`ai-view` 票 01 / Q4 / 票 11）**作用在**挑目标**这一层、而不是某项价格里：
    主忠方、以及**还有别人活着时的内奸**（票 11），把主公当目标的有害候选直接拿
    :data:`_LORD_VETO_PENALTY`（见 :func:`_lord_veto_applies`）。写成"再大一点的负分"在
    斩杀那一格会被 :data:`_LETHAL_STRIKE_VALUE` 翻回去——忠臣照样一刀砍死 1 体力的主公，
    内奸同样（票 11 的实机：``4.0 + 6.5 − 1.6667 = +8.83``）。
    """
    view = query.view
    if isinstance(action, EndPhase):
        return _item_score("结束阶段", 0.0)
    if _lord_veto_applies(view, action):
        return _item_score("主公 veto（规则级不可选）", _LORD_VETO_PENALTY)
    if isinstance(action, ActivateSkill):
        return _skill_value(query, action)
    if isinstance(action, Reforge):
        return _score_reforge(action, view)
    if isinstance(action, (UseCard, PlayCard)):
        return _score_card_use(query, action)
    return _item_score("未知动作", 0.0)


def _score_dodge(query: Query, action: Action) -> float:
    """``DODGE``：能抵消就抵消（响应牌不占使用次数）。"""
    if isinstance(action, Pass):
        return _item_score("放弃", 0.0)
    if isinstance(action, ActivateSkill):
        return _item_score("技能抵消", _DODGE_SKILL_VALUE)
    if isinstance(action, (UseCard, PlayCard)) and action.card.type == "dodge":
        return _item_score("抵消", _DODGE_VALUE)
    return _item_score("不抵消", 0.0)


_NULLIFY = "nullify"
"""无懈窗口的响应牌名；也是**嵌套无懈**的判据（处理区顶牌是它 ⇒ 这层在"无懈无懈"）。"""

_NULLIFY_HELPFUL_TRICKS = frozenset({"ex_nihilo", "harvest", "peach_garden"})
"""被无懈取消时对**目标**是净收益的锦囊：过牌 / 拿牌 / 回复。

取消它们 = 从目标手里拿走一份收益，故只有目标是**已明敌人**时才值得宣。
"""

_NULLIFY_HARMFUL_TRICKS = frozenset(
    {
        "arrow_barrage",
        "barbarian_invasion",
        "borrowed_sword",
        "dismantlement",
        "duel",
        "fire_attack",
        "indulgence",
        "lightning",
        "snatch",
        "supply_shortage",
    }
)
"""被无懈取消时对**目标**是净损失的锦囊：伤害 / 拆顺 / 跳过阶段 / 判定区。

取消它们 = 替目标挡下损失，故只有目标是自己 / **已明盟友**时才值得宣；打敌人的那些
（例：乐不思蜀贴在主公头上）反而**不能**宣（"无懈的无效化目标是敌人 ⇒ 不宣"）。
【闪电】按"炸到判定者"的有害面归类：自己 / 盟友头上要拆，敌人头上让他自己扛。
"""

_NULLIFY_ABSTAIN_VALUE = -_RESPOND_VALUE
"""无懈窗口里**不该宣**时给无懈候选的分值：**严格低于** ``Pass``（0）。

不能给 0：那样"宣"与"不宣"平分，由 ``ai:<seat>`` 子流抽签决定（【遗计】收牌人的老问题），
"不该宣"的 D 用例只会在部分种子上红。严格为负 ⇒ 判据是确定性的，不靠运气。
"""


def _nullified_target_is_harmed(
    card: CardRef, view: PlayerView, target: int
) -> bool | None:
    """这张锦囊对 ``target`` 是**害**（``True``）/ **利**（``False``）/ **拿不准**（``None``）。

    - 未登记的牌名（新增锦囊 / 未知虚拟产物）⇒ ``None``：拿不准就不宣，别用"猜"代替规则；
    - 【铁索连环】的利 / 害按目标**当前是否横置**读：已横置 ⇒ 这一步是重置（解除传导，
      是利），未横置 ⇒ 串上引线（是害）。横置是公开信息，不是猜测。
    """
    if card.type in _NULLIFY_HARMFUL_TRICKS:
        return True
    if card.type in _NULLIFY_HELPFUL_TRICKS:
        return False
    if card.type == "iron_chain" and 0 <= target < len(view.players):
        return not view.players[target].chained
    return None


def _nullify_declares(query: Query) -> bool | None:
    """无懈窗口里**该不该宣**【无懈可击】；不是无懈窗口 ⇒ ``None``。

    判据（spec §6.1 D1）= **被取消的那张牌对目标有利 / 有害 × 目标与我的关系**：
    ``view.processing`` 顶牌是本次结算的牌（置入序，先入在前），``query.target`` 是这次
    结算针对的座位。

    | 牌对目标 | 宣的条件 | 为什么 |
    |---|---|---|
    | 利 | ``P(敌) > P(友)`` | 少给敌人一份；拆盟友的收益是亏 |
    | 害 | ``P(友) > P(敌)`` | 替朋友挡下；替敌人挡刀是亏 |

    - **嵌套无懈**（处理区顶牌是无懈）：不做链求解 ⇒ 不宣（D1 的范围，spec §6.1）；
    - 处理区为空 / ``target`` 缺失（协议上无懈窗口恒有目标，这里只作防御）：不宣；
    - 关系按 :func:`_identity_relation` 的 ``(P(敌), P(友))`` 加权（I1，票 21）：这是
      "利 / 害"两笔对称价下的期望值判据——宣与不宣的收益是一对相反数，故**比较两个概率**
      就够了；**平**（含算不出的 ``(0, 0)``）⇒ 不宣，与票 18 的中性口径一致。
    """
    if getattr(query, "cause", None) is not WindowCause.NULLIFY:
        return None
    view = query.view
    target = getattr(query, "target", None)
    if target is None or not view.processing:
        return False
    if view.processing[-1].type == _NULLIFY:
        return False
    harmed = _nullified_target_is_harmed(view.processing[-1], view, target)
    if harmed is None:
        return False
    enemy, ally = _identity_relation(view, target)
    if harmed:
        return ally > enemy
    return enemy > ally


def _luanwu_respond_value(query: Query, action: Action) -> float | None:
    """贾诩移动版【乱武】窗口的"用【杀】还是失体力"（lin-batch2 票 03，Q9 = B）。

    这扇窗口的两条出口**不对称**：选项 1 = 对距离最近的另一名角色使用一张【杀】（代价
    一张牌、收益看打的是谁），选项 2 = ``Pass`` = 失去 1 点体力（代价固定 1 点）。既有
    的"能抵消就抵消"常量分（:data:`_RESPOND_VALUE`）在这里会让 AI **稳定打最近的队友**
    （4 人环里最近的两人常有盟友）——用户 2026-11-08 签 Q9 = B：按**目标敌我**给分。

    判据只用两条既有事实，**不新增通道**：``action.targets``（真牌 / 转化牌直接带；提供者
    产物不带目标时回落到窗口里任一候选的目标——乱武的窗口只有**一个**固定目标）与
    :func:`_identity_relation` 的 ``(P(敌), P(友))``。敌 ⇒ ``+_RESPOND_VALUE``、友 ⇒
    ``-_RESPOND_VALUE``（**低于** ``Pass`` 的 0）、算不出 ⇒ 0（与 ``Pass`` 打平，由候选
    次序决定，不硬判）。

    **夏侯霸 ☆【挑衅】**（sp1-xiahouba 票 01）复用同一条判断：它的两条出口也是"对夏侯霸
    使用一张【杀】/ ``Pass`` = 让其弃置你一张牌"。`Pass` 同样记 0（弃一张牌的损失相对
    ``_RESPOND_VALUE`` 更小），"打敌人 / 打盟友"由 ``action.targets`` 的敌我关系决定。

    **谋姜维【挑衅】①**（mou-jiangwei 票 01）同形复用：出口 = "对姜维使用一张无距离限制的
    【杀】/ ``Pass`` = **交给姜维一张牌**"⇒ 对**敌人**优先出【杀】（+5）、对**盟友**优先交牌
    （0 > −5），正是用户 2026-12-08 的口径（"敌对值高的优先选出杀，友方优先交出牌"）。

    不是这两扇窗口 ⇒ ``None``（调用方走既有分支）。
    """
    if getattr(query, "cause", None) not in (
        WindowCause.LUANWU,
        WindowCause.TAOXIN,
        WindowCause.MOU_TAOXIN,
    ):
        return None
    if isinstance(action, Pass):
        return 0.0
    if not isinstance(action, (ActivateSkill, UseCard, PlayCard)):
        return 0.0
    targets = tuple(getattr(action, "targets", None) or ())
    if not targets:
        # 提供者（【蛊惑】）的产物没有目标步：目标由窗口固定，读候选里的那一个。
        targets = tuple(
            int(target)
            for candidate in query.legal_actions
            for target in (getattr(candidate, "targets", None) or ())
        )
    if not targets:
        return _RESPOND_VALUE
    enemy, ally = _identity_relation(query.view, int(targets[0]))
    return _RESPOND_VALUE * (enemy - ally)


def _score_respond(query: Query, action: Action) -> float:
    """``RESPOND``：能抵消就抵消；技能类提供者（【护驾】/【激将】/【蛊惑】）同价。

    **无懈窗口是唯一的例外**（票 18 / spec §6.1 D1）：先按 :func:`_nullify_declares`
    判"该不该宣"；不该宣时给无懈候选 :data:`_NULLIFY_ABSTAIN_VALUE`（**严格低于**
    ``Pass``），由最大值直接选出 ``Pass``。其余窗口（【南蛮】/【万箭】/【决斗】/借刀 /
    势力求助 / 改判）仍是"有牌就抵消"的常量分——它们没有"取消对谁有利"的二义性。

    **乱武窗口是第二条例外**（lin-batch2 票 03，Q9 = B）：它的两条出口不是"抵消 / 不抵消"，
    而是"打最近的人 / 失去 1 点体力"⇒ 按目标敌我给分，见 :func:`_luanwu_respond_value`。

    **提供者也是响应牌**（票 03）：``ActivateSkill`` 在无懈窗口里同样过 :func:`_nullify_declares`
    ——【蛊惑】的产物是一张【无懈可击】，它的"该不该宣"与真牌是同一件事。不这么写的话，
    提供者恒拿 :data:`_DODGE_SKILL_VALUE`（正分）⇒ AI 会用它去宣一张**不该宣**的无懈，
    而换成真牌那条路它是会 ``Pass`` 的。
    """
    luanwu = _luanwu_respond_value(query, action)
    if luanwu is not None:
        return _item_score("乱武：按目标敌我给分", luanwu)
    if isinstance(action, Pass):
        return _item_score("放弃响应", 0.0)
    if isinstance(action, (ActivateSkill, UseCard, PlayCard, SubstituteJudgeCard)):
        if _nullify_declares(query) is False:
            return _item_score("无懈：这一宣对己方不利", _NULLIFY_ABSTAIN_VALUE)
        if isinstance(action, ActivateSkill):
            return _item_score("技能抵消", _DODGE_SKILL_VALUE)
        return _item_score("响应", _RESPOND_VALUE)
    return _item_score("无响应", 0.0)


def _peach_save_value(query: PeachQuery) -> float:
    """在求桃窗口里救 ``query.dying`` 的价值（真【桃】与急救的转化【桃】共用）。

    关系按 ``P(敌)`` **加权**（I1，票 21）：原来"已明敌人 ⇒ −6、其余 ⇒ +6"换成
    ``_SAVE_VALUE × (1 − 2·P(敌))``——三个质量各自计价（救盟友 +6、救敌人 −6、两边都不是
    +6）化简后就是这个式子，故 P(敌)=0 / 1 时与票 21 之前**同值**。5 人局主公眼里的未知
    座位 P(敌)=3/4 ⇒ −3：**大概率是敌人就不救**（仍不是硬判，见 spec §6.4）。
    """
    if query.dying == query.view.seat:
        return _SAVE_VALUE
    me = _me(query.view)
    if me.hp <= 1 and me.hand_count <= 1:
        return _CONSERVE_VALUE
    enemy, _ = _identity_relation(query.view, query.dying)
    return _SAVE_VALUE * (1.0 - 2.0 * enemy)


def _score_peach(query: Query, action: Action) -> float:
    """``PEACH``：救（桃用于救命几乎恒正收益），除非自己是濒死链的下一个。

    W4-fix-2：急救的转化【桃】不再是候选，AI 从清单填出的 ``ActivateSkill`` 与真【桃】
    按同一个救命价值打分——否则它会是 0 分、与「放弃」打平。

    M5-04：【酒】的濒死自救与【桃】同价（规则上都是"回复 1 点"）——它只在本座位濒死时
    出现在候选里，且**不产生**加伤，故与真【桃】共用 :func:`_peach_save_value`，
    不能因为牌名不是 ``peach`` 就 0 分、与「放弃」打平。
    """
    assert isinstance(query, PeachQuery)
    if isinstance(action, Pass):
        return _item_score("放弃救援", 0.0)
    if isinstance(action, ActivateSkill):
        return _item_score("救人", _peach_save_value(query))
    if not isinstance(action, (UseCard, PlayCard)) or action.card.type not in _RESCUE_CARD_TYPES:
        return _item_score("不是救援牌", 0.0)
    return _item_score("救人", _peach_save_value(query))


def _score_discard(query: Query, action: Action) -> float:
    """``DISCARD``：弃价值最低（【桃】/【闪】最后弃，装备按槽位价值排序）。"""
    del query
    if not isinstance(action, DiscardCards):
        return _item_score("非法弃牌", 0.0)
    total = Score()
    # 保留内置 ``sum``：CPython 3.12 起它对 float 走**补偿求和**，逐张 ``+=`` 会在
    # 末位差 1 ulp（票 02 的 parity 就是这样抓到的）——分项是一笔"弃牌成本之和"，
    # 不是一个假的逐张明细。
    total.add(_PRICE_ITEM, -sum(_card_value(card) for card in action.cards))
    return total.finish()


def _skill_value(query: Query, action: ActivateSkill) -> float:
    """技能收益查 :data:`SKILL_VALUES`；表里没有 ⇒ 保守（低于 Pass）。"""
    entry = SKILL_VALUES.get(action.skill_id)
    if entry is None:
        return _item_score("未登记技能（保守）", _UNKNOWN_SKILL_VALUE)
    scorer, _note = entry
    return scorer(query, action, query.view)


def _score_skill_activation(query: Query, action: Action) -> float:
    """``SKILL_ACTIVATION``：查技能语义表，缺省 ``Pass``（拿不准就不发动）。"""
    if isinstance(action, Pass) or not isinstance(action, ActivateSkill):
        return _item_score("放弃或不发动", 0.0)
    return _skill_value(query, action)


def _is_committed_skill_step(query: Query) -> bool:
    """这一步的「放弃」等于**撤销一次已经发动的技能**（而不是放弃一桩好事）。

    判据 = 出牌阶段空闲时机（``PHASE_PLAY_IDLE``）**且这一步可取消**。这个组合只由主动技
    发动后的步骤流水线产出（【离间】票 01）：玩家点了技能按钮就是"要发动"，中途放弃 =
    撤销；而引擎的"取消不消耗使用次数"意味着**技能会立刻重新可发动**。

    AI 若在这里挑「放弃」，就会"发动 → 放弃 → 又发动"地空转、永远走不完出牌阶段
    （32 种子基准组的 seed=107 就是这么自旋的）。故 AI 的纪律是：
    **既然选了发动，就得把成本付完**；要放弃就该在上一层（不点那个技能）放弃。
    """
    if getattr(query, "timing", None) != _PLAY_PHASE_IDLE:
        return False
    spec = getattr(query, "spec", None)
    if spec is not None:
        return bool(getattr(spec, "optional", False))
    # ``SELECT_OPTION`` 没有 ``spec``：此刻**候选里有 Pass** 本身就说明这一步可取消，
    # 而可取消的选项询问只有发动后流水线会发（取消 = 撤销一次已发动的技能）。
    return any(getattr(action, "kind", None) == "Pass" for action in query.legal_actions)


_GIVE_STEPS = frozenset({"rende"})
"""把**自己的牌交出去**的技能短 id（选牌步的成本语义与"弃一张换一张"完全不同）。

【仁德】给牌是纯成本（没有回抽），但给到 ≥2 张且自己受伤时换回 1 点体力
（:data:`_RENDE_RECOVER_VALUE`）。判据读询问自带的 ``skill_id``（票 05 加的本地通道，
不进记录流）——**不能只看 ``total`` 的 ``lo != hi``**：【制衡】与【仁德】都是
``(1, n)``，只看形状会把给牌误当成换牌（票 04 的 Answer 点名过这个坑）。
"""

_CYCLE_STEPS = frozenset({"zhiheng"})
"""每弃一张就回抽一张的技能短 id（【制衡】）：按 :data:`_CYCLE_VALUE` 逐张估值。"""


def _step_skill_short(query: Query) -> str:
    """这一步属于哪条技能（询问自带 ``skill_id`` 的短 id）；不是技能步 ⇒ 空串。"""
    raw = getattr(query, "skill_id", None)
    return str(raw).rsplit(".", 1)[-1] if raw else ""


def _step_card_score(
    card: CardRef | None,
    owner: int,
    me: int,
    short: str,
    *,
    view: PlayerView,
    zone: Zone | None = None,
) -> float:
    """一步选牌的**单张**分值（``_score_select_cards`` 与预发动填表共用的唯一口径）。

    - **别人的牌**（【麒麟弓】弃目标坐骑 / 【反间】挑发动者的牌）：取高价值 ⇒ ``+牌价``；
    - **自己的牌（成本）**：按技能语义取负——【制衡】每弃一张回抽一张，记
      ``_CYCLE_VALUE - 牌价``；其余（含【仁德】的给牌）记 ``-牌价``；
    - **亮出要交出去的牌**（【遗计】的亮牌；【从讨】递给使用者的那张）：槽位挂在**本人区**
      只是**位置**——授予通道给的是还在牌堆顶的一张牌，牌本身不真的在我手里；收牌人对选牌
      步不可用（【遗计】下一步才选、询问面上没有；【从讨】的收牌人是引擎里的 ``user``，同样
      不进询问面），故按**最差情形**记 ``-牌价``：交出去的牌越多越亏。``total=(1, 2)`` 的
      【遗计】面因此一轮只交 1 张。这条口径自票 13 / W4 的成本模型起就成立（票 20 复核时在
      票 15 的落地提交 `a92b2eb` 上实测过：它从来没选过"两张一起"）；``tests/test_heuristic_ai.py``
      有两条"同一种牌、两个方向"的用例把方向钉住。

    ``view`` 只服务**没有牌面**的槽（别人的手牌）：C2（票 23）起它按未知池的期望牌价算；
    有牌面的槽逐值不受影响。

    ``zone``（`ai-view` 票 14）只在**拆 / 顺从别人公开区拿牌**时由 :func:`_score_select_cards`
    给出（判据 :func:`_is_denial_pick`：处理区里躺着那张拆 / 顺）：装备区 / 判定区的槽走
    :func:`_denial_value` 的**效果价**（+1 马挡住所有人的距离、防具每回合吃一张【杀】），而不是
    `_SLOT_VALUES` 的残值。缺省 ``None`` ⇒ 旧口径逐值不变——预发动填表
    （:func:`_model_card_picks`）与别的选牌步（【反馈】/【寒冰剑】/【麒麟弓】）都不受本票影响。

    两处读它（选牌步的打分、预发动填表的"选哪几张"），故两份模型不会漂移。
    """
    if owner != me and zone in _DENIAL_ZONES:
        return _denial_value(card, view=view)
    value = _card_value(card, view=view)
    if owner != me:
        return value
    if short in _CYCLE_STEPS:
        return _CYCLE_VALUE - value
    return -value


def _is_fire_attack_discard(query: SelectCardsQuery) -> bool:
    """这一步是不是【火攻】的**同花色弃牌**（可选弃一张，换 1 点火焰伤害）。

    判据只读公开面：询问可选（目标亮牌那一步**必选**一张）且处理区里躺着那张【火攻】
    （处理区是公开信息，火攻此刻正在结算）。不猜目标是谁——那 1 点伤害值多少按
    :data:`_FIRE_ATTACK_DISCARD_VALUE` 一刀切。
    """
    return query.spec.optional and any(
        card.type == "fire_attack" for card in query.view.processing
    )


def _is_denial_pick(query: SelectCardsQuery) -> bool:
    """这一步是不是**拆 / 顺**那张锦囊在目标区挑牌（`ai-view` 票 14）。

    判据与 :func:`_is_fire_attack_discard` 同一条读法：处理区里躺着那张【过河拆桥】/
    【顺手牵羊】（处理区是公开信息、此刻正在结算）⇒ 这一步的公开区槽按"拿走之后对手少掉
    什么"定价。处理区里没有它们（【反馈】/【寒冰剑】/【麒麟弓】/【反间】……）⇒ 逐值回到票 14
    之前的牌价口径——票面的范围是**只改拆 / 顺这两条路径**，不打宽到别的选牌步。
    """
    return any(card.type in _DENIAL_TRICKS for card in query.view.processing)


_PINDIAN_SKILLS: frozenset[str] = frozenset(
    {"hero.taishici.tianyi", "hero.xunyu.quhu"}
)
"""拼点选牌的技能 id（huo-taishici-xunyu 票 01 / 02）：两张手牌比点数。

与普通选牌的**打分方向相反**：普通选自己的牌 = 付成本（越便宜越好），拼点要**赢**
（点数越大越好，平点 = 没赢）。`docs/agents/ai-adaptation.md` §1 把拼点列为"复用
SELECT_CARDS 会语义反转"的反例，这一条就是它要求的独立分支。
"""

_PINDIAN_LOSE_SKILLS: frozenset[str] = frozenset({"hero.zhujun.yanjie"})
"""**想输**的拼点（zhujun 票 01 §1.8）：赢的那一半没有效果，只有「没赢」才进下一段。

与 :data:`_PINDIAN_SKILLS` 是同一个语义反转的另一头：选牌时按**最小点数 / 最低牌价**估
（点数越小越容易输，同点数时挑便宜的牌——牌面值一样，代价小的是更优解）。
"""


_ZHIBA_PINDIAN_SKILLS: frozenset[str] = frozenset(
    {"hero.sunce.zhiba", "hero.jie_sunce.zhiba"}
)
"""孙策【制霸】的拼点（shanbao-sunce 票 01）：方向**按敌对值现算**，不是固定一头。

发起者是**别的座位**（那名吴势力角色），被拼点的是孙策：孙策是盟友时**想输**
（出小牌，让他赢走拼点的那两张）；已明敌人 / 读不到关系时**想赢**（出大牌阻断）。
用户 2026-12-10 签：「能让 ai 根据敌对值决定制霸自己出的拼点牌的大小吗」= 能。
"""


def _pindian_direction(query: Query) -> str | None:
    """这一步的拼点方向：``"win"``（想赢）/ ``"lose"``（想输）/ ``None``（不是拼点）。"""
    if not isinstance(query, SelectCardsQuery):
        return None
    skill_id = query.skill_id or ""
    if skill_id in _PINDIAN_LOSE_SKILLS:
        return "lose"
    if skill_id in _ZHIBA_PINDIAN_SKILLS:
        lord = _huangtian_lord_seat(query.view)
        if lord is None:
            return "win"
        enemy, ally = _identity_relation(query.view, lord)
        return "lose" if ally > enemy else "win"
    if skill_id in _PINDIAN_SKILLS:
        return "win"
    return None


_HUANSHI_PICK_SKILLS: frozenset[str] = frozenset({"hero.zhugejin.huanshi"})
"""在**改判窗口里替持有者挑新判定牌**的技能 id（zhugejin-sp-mou 票 05 = SP【缓释】）。

这一步挑的牌会**成为新的判定牌**，所以"哪张牌好"由**被判定者自己的判定是什么**决定，
不是牌价。键用**全限定 id**（照 :data:`_PINDIAN_SKILLS` 的先例）：谋诸葛瑾的【缓释】短 id
相同，但选牌者是持有者本人、语义相反（那一版由 `02-mou-zhugejin.md` 负责）。
"""

_HUANSHI_SELF_PICK_SKILLS: frozenset[str] = frozenset(
    {"hero.mou_zhugejin.huanshi"}
)
"""谋诸葛瑾【缓释】（zhugejin-sp-mou 票 02）：**持有者自己**在改判窗口里挑新判定牌。

与 SP 版的 :data:`_HUANSHI_PICK_SKILLS` 是同一类语义（挑的牌成为新判定牌），但三处不同：

- 候选面 = **自己的手牌 + 观看的牌堆顶一张**（牌堆顶槽的 ``ref.seat`` 是 ``None``——
  不能进 :func:`_judge_pick_price`，那会对 ``int(None)`` 抛错）；
- 询问可放弃（``optional=True``）："换了确实更好"才换，否则放弃；
- 原判定牌去向**按来源分档**（用户 2026-12-06 裁定）：用手牌替换 ⇒ 原判定牌进自己手牌
  （换牌账 = 原牌价 − 手牌牌价）；用观看的牌堆顶替换 ⇒ 原判定牌进弃牌堆（换牌账 = 0）。
"""

_DELAYED_TRICKS: frozenset[str] = frozenset(
    {"indulgence", "supply_shortage", "lightning"}
)
"""会被**判定**结算的延时锦囊牌名 id（判定阶段里 `processing` 的那张是本次判定的起因牌）。"""

_JUDGE_FAVOR_INDULGENCE = 3.0
"""【乐不思蜀】判红桃就免跳过出牌阶段（规则 §11.4 L1268）——一张红桃的取向价。"""

_JUDGE_FAVOR_SUPPLY_SHORTAGE = 2.0
"""【兵粮寸断】判梅花就免跳过摸牌阶段（L1269）——比出牌阶段略低（少摸两张 ≈ 2 点）。"""

_JUDGE_FAVOR_LIGHTNING = 4.0
"""【闪电】判黑桃 2~9 吃 3 点雷电伤害（L1270）——**负项**，幅度要压过任何牌价差。"""

_JUDGE_FAVOR_EIGHT_DIAGRAMS = 1.5
"""【八卦阵】判红视为【闪】——一条闪的价（只在**非判定阶段**用，见 :func:`_judge_favor`）。"""

_EIGHT_DIAGRAMS = "eight_diagrams"


def _delayed_trick_in_processing(view: PlayerView) -> str | None:
    """判定阶段里**本次判定的起因牌**（延时锦囊的牌名 id）；其余情形 ⇒ ``None``。

    ``_phase_judge`` 先把起因牌从判定区搬进处理区、再压 RESOLVE 帧，判定牌随后才搬进来
    （规则 §11.5 L1275–1277：判定区后进先出）⇒ ``processing`` 里**最早的**那张延时锦囊
    就是起因牌（刚翻出的判定牌排在它后面）。处理区是公开面，不越过本模块的可见性硬约束。

    ``Phase`` 不在本模块的可见面 import 白名单里（``tests/test_source_discipline.py``）⇒
    按 str 枚举的**字符串值**比对，不新增 import。
    """
    if view.phase != "judge":
        return None
    for card in view.processing:
        if card.type in _DELAYED_TRICKS:
            return card.type
    return None


def _judge_favor(query: SelectCardsQuery, card: CardRef) -> float:
    """这张牌当**新判定牌**时对被判定者（= 本 AI）的取向分（zhugejin-sp-mou 票 05 §7.1）。

    只读被判定者自己的公开面：

    - **判定阶段** ⇒ `processing` 里那张起因延时锦囊（精确：它就是这次在判的牌）；
    - **其余时机** ⇒ 判定区里的延时锦囊取**并集** + 装备区的【八卦阵】（推断不出哪张在判，
      多张来源求和）。**已知限制**：非判定阶段的技能判定（【铁骑】/【烈弓】一类）推断不出来源，
      佩戴【八卦阵】时会按"判红有利"估——要精确得让引擎把判定来源下发给询问（另开框架票）；
    - 读不到来源 ⇒ 0 = "没有对自己有利的牌"（与 Q5 的「随便选 1 张」同价）。

    花色 / 点数直接读 :class:`~sgs.state.CardRef` 的牌面事实（与 ``_card_value`` 同源）。
    """
    view = query.view
    me = view.seat
    sources: list[str] = []
    trick = _delayed_trick_in_processing(view)
    if trick is not None:
        sources.append(trick)
    else:
        sources.extend(card.type for card in view.players[me].judge)
        if any(equip.type == _EIGHT_DIAGRAMS for equip in view.players[me].equip):
            sources.append(_EIGHT_DIAGRAMS)
    # 花色 / 颜色按 str 枚举的**字符串值**比对（``Suit`` / ``Color`` 不在本模块的可见面
    # import 白名单里，见 ``tests/test_source_discipline.py``）：与牌名 id 的字面量同一姿态。
    total = 0.0
    for source in sources:
        if source == "indulgence" and card.suit == "heart":
            total += _JUDGE_FAVOR_INDULGENCE
        elif source == "supply_shortage" and card.suit == "club":
            total += _JUDGE_FAVOR_SUPPLY_SHORTAGE
        elif source == "lightning" and card.suit == "spade":
            if card.rank is not None and 2 <= card.rank <= 9:
                total -= _JUDGE_FAVOR_LIGHTNING
        elif source == _EIGHT_DIAGRAMS and card.color == "red":
            total += _JUDGE_FAVOR_EIGHT_DIAGRAMS
    return total


def _current_judge_card(query: SelectCardsQuery) -> CardRef | None:
    """这次在判的**当前判定牌**（改判窗口的候选面里推断）。

    判定牌是**最后进入处理区**的那一张（``judge_on`` 先取牌、入处理区、再派发窗口；延时锦囊
    与「使用牌时」的判定都把起因牌排在它前面）⇒ 取 ``processing`` 末张。取不到（不在判定
    窗口 / 处理区为空）⇒ ``None``，调用方按"无从比较"处理。
    """
    processing = query.view.processing
    return processing[-1] if processing else None


def _judge_pick_price(
    query: SelectCardsQuery, seat: int, card: CardRef | None
) -> float:
    """拿**谁**的牌：敌人手里挑贵的（拿走一张、判完进弃牌堆），盟友 / 自己挑便宜的。

    ``(P敌 − P友) × 牌价``——关系权重与 :func:`_step_card_score` 的旧口径不同：那里的
    "别人的牌"一律按 +牌价砍，对**盟友**的手牌就是反的。算不出敌我（两个概率都是 0）
    ⇒ 0（与 Q5 的「随便选 1 张」同价，由候选序决定）。
    """
    enemy, ally = _identity_relation(query.view, int(seat))
    return (enemy - ally) * _card_value(card, view=query.view)


def _score_select_cards(query: Query, action: Action) -> float:
    """``SELECT_CARDS``：选**别人的**牌取高价值、选**自己的**牌（成本）取低价值。

    两种"任意张自己的牌"各有各的成本语义（按询问自带的技能 id 分派，不看 ``total`` 形状）：

    - 【制衡】:data:`_CYCLE_STEPS`：每弃一张回抽一张 ⇒ 逐张按 ``_CYCLE_VALUE - 牌价`` 估值；
    - 【仁德】:data:`_GIVE_STEPS`：给出去没有回抽，但给到 ≥2 张且自己受伤换回 1 点体力 ⇒
      按 ``-牌价`` 估值并给"≥2 张"补上 :data:`_RENDE_RECOVER_VALUE`。

    单张口径的唯一实现是 :func:`_step_card_score`——W4 评审处置 D.7 起，预发动填表的
    "选哪几张"也读它（不再另写一套）。

    **拆 / 顺的公开区（`ai-view` 票 14）**：处理区里躺着那张拆 / 顺时（:func:`_is_denial_pick`），
    别人**装备区 / 判定区**的槽交给 :func:`_step_card_score` 的 ``zone`` 参数走
    :func:`_denial_value` 的**效果价**（+1 马 / 防具远高于一张手牌），别人的手牌槽仍是未知池
    期望、判定区回落到牌价 ⇒ 同一次询问里"敌人手牌 + 敌人 +1 马"会先拿马。其余选牌步
    （【反馈】/【寒冰剑】/【麒麟弓】/预发动填表）不传 ``zone``，旧口径逐值不变。

    M5-06 的例外是【火攻】的**可选同花色弃牌**（:func:`_is_fire_attack_discard`）：
    "弃一张换 1 点伤害"是一笔正收益，故按 :data:`_FIRE_ATTACK_DISCARD_VALUE - 牌价`
    估值——便宜的同花色牌该弃、贵的（【桃】/【闪】/【无懈】）宁可放弃（``Pass`` = 0）。
    目标**亮哪一张**仍是普通的"选自己的牌取低价值"（同一段代码的缺省分支）。

    票 20 的另一档是**把亮出的牌交出去**（【遗计】的 ``total=(1, 2)`` 面）：收牌人在**下一步**
    （``SELECT_OPTION`` 的 ``seat:N``）才选，选牌步没有收牌人可读 ⇒ 按**最差情形**（视为交给
    敌人）估，于是"交得越少越好"：一轮只交 1 张，两张分两轮、每轮可换人。**不做**"选牌 +
    选座"的联合估——本轮只交 1 张之后，联合估改不了"交几张"（一轮一张恒可行），只会给
    "两张一起"补正分，而那一刻的收牌人还不存在；要改的是"交几张"这一维，而它已经由
    最差情形定了（决策沿革与读数见 `docs/agents/ai-versions.md` 的 `ai-v8` 行）。
    与【反馈】"拿起源一张牌"（``slot.ref.seat != 我`` ⇒ ``+牌价``，真的进自己手牌）方向相反：
    两条靠**牌在谁的区**分开，``tests/test_heuristic_ai.py`` 的两条用例钉住这个分岔。

    **缓释的挑牌步**（zhugejin-sp-mou 票 05，:data:`_HUANSHI_PICK_SKILLS`）是第三类语义：
    这一步挑的牌**成为新判定牌**，所以按 :func:`_judge_favor` 的**判定收益**给分（乐不思蜀要
    红桃 / 兵粮要梅花 / 闪电要躲黑桃 2~9 / 八卦阵要红），"拿谁的牌"另按持有者的敌我关系乘
    牌价（:func:`_judge_pick_price`）。这条**不**读 `short`（它只在出牌阶段的技能步里算）。
    """
    assert isinstance(query, SelectCardsQuery)
    if not isinstance(action, SelectCards):
        penalty = _ABORT_SKILL_PENALTY if _is_committed_skill_step(query) else 0.0
        return _item_score("不选（可能是撤销已发动的技能）", penalty)
    committed = _is_committed_skill_step(query)
    short = _step_skill_short(query) if committed else ""
    pindian = _pindian_direction(query)
    fire_attack_discard = not committed and _is_fire_attack_discard(query)
    denial_pick = not committed and _is_denial_pick(query)
    judge_pick = not committed and query.skill_id in _HUANSHI_PICK_SKILLS
    judge_pick_self = not committed and query.skill_id in _HUANSHI_SELF_PICK_SKILLS
    total = Score()
    if not action.picks:
        total.add("什么都不选", 0.0)
    for index in action.picks:
        if not 0 <= index < len(query.slots):
            return _item_score("非法选牌", _ILLEGAL_PENALTY)
        slot = query.slots[index]
        if judge_pick_self:
            # 谋【缓释】（zhugejin-sp-mou 票 02 §1.7）：净判定收益 + 换牌账。
            # 牌堆顶槽没有座位 ⇒ 不读"拿谁的牌"；手牌槽的牌价是成本。
            current = _current_judge_card(query)
            if slot.card is not None:
                favor = _judge_favor(query, slot.card)
                if current is not None:
                    favor -= _judge_favor(query, current)
                total.add("判定收益", favor)
                if slot.ref.seat is not None:
                    # 用**手牌**替换：原判定牌进自己手牌（+原牌价）、那张手牌离手（−牌价）；
                    # 用观看的牌堆顶替换：原判定牌进弃牌堆、也不花手牌 ⇒ 没有牌价项。
                    total.add(
                        _PRICE_ITEM,
                        (
                            _card_value(current)
                            if current is not None
                            else 0.0
                        )
                        - _card_value(slot.card),
                    )
            continue
        if judge_pick:
            # 缓释的挑牌步（zhugejin-sp-mou 票 05 §7.1）：新判定牌的**判定收益** + 拿谁的牌。
            if slot.card is not None:
                total.add("判定收益", _judge_favor(query, slot.card))
            total.add(
                _PRICE_ITEM,
                _judge_pick_price(query, slot.ref.seat, slot.card),
            )
            continue
        if pindian == "win":
            # 拼点：按**点数**给分（A=1 … K=13），赢的那一侧收益远大于省一张贵牌。
            total.add("拼点点数", float(slot.card.rank or 0))
            continue
        if pindian == "lose":
            # 想输的拼点（【佯解】）：点数越**小**越容易输；同点数时挑便宜的牌（代价小）。
            total.add("拼点求输·点数", 14.0 - float(slot.card.rank or 14))
            total.add("拼点求输·牌价", -_card_value(slot.card))
            continue
        if fire_attack_discard:
            total.add(
                "火攻弃牌换 1 点伤害",
                _FIRE_ATTACK_DISCARD_VALUE - _card_value(slot.card),
            )
            continue
        total.add(
            "选牌",
            _step_card_score(
                slot.card,
                slot.ref.seat,
                query.view.seat,
                short,
                view=query.view,
                zone=slot.ref.zone if denial_pick else None,
            ),
        )
    if short in _GIVE_STEPS and len(action.picks) >= 2 and _wounded(query.view):
        total.add("仁德回复", _RENDE_RECOVER_VALUE)
    return total.finish()


_OPTION_VALUES: Mapping[str, float] = MappingProxyType(
    {
        # SP武将组1·SP孙尚香【良助】（sp1-sunshangxiang-maliang 票 02）：回复体力后的二选一。
        # 「令其摸两张牌」给的是回复者（常常是队友）两张、还会推进【返乡】的觉醒条件，
        # 比「摸一张牌」明显更值；两项都无代价，故都为正分。
        "liangzhu:draw_one": 1.0,
        # SP武将组1·伏完【谋溃】（sp1-fuwan-dingfeng 票 01）：逐目标的三问。
        # ① 「是否对X发动」的单选项：必须为正，否则 AI 读到 0 = 与"放弃"打平、永远不发；
        # ② 二选一：「弃置其一张牌」通常强于「摸一张牌」（拆对方一张 + 自己不掉牌），
        #    两项都为正 ⇒ 即使只剩摸牌也会发动。
        "moukui:yes": 1.0,
        "moukui:draw": 1.0,
        "moukui:discard": 1.4,
        # 界限突破-火包·界庞德移动版【鞬出】（jie-huo-pangde 票 01）：逐目标的「是否发动」。
        # 必须为正，否则 AI 读到 0 = 与"放弃"打平、永远不发（与 `moukui:yes` 同一条理由）。
        "jianding:yes": 1.0,
        # 自制包·锋·司马懿（feng-simayi 票 01 / 2026-12-08 retro 票 07）：这两条技能的选项 id 是
        # **中文正文本体**（引擎里 ``options`` 直接当 id 用），不在任何 ``<skill>:<step>`` 命名空间
        # 里——按 id 精确登记是唯一办法。
        # 【威临】收到牌后的二选一：①交出同色牌（损失几张手牌）/ ②翻面并失去 1 体力。
        # "交牌"通常比丢一整个回合 + 1 点体力便宜，故取正。
        "翻面": 0.0,
        # 2026-12-08 retro 票 07 的审计顺手抓到三条**存量**未登记（AI 一律 0 分）：
        # 汉末风云·严包【史计】的"观看窗"只有**一个**选项（纯确认）⇒ 分值不参与决策，
        # 登记 0 是为了让"声明的 id 必须有分"这条审计成立。
        "shiji:ok": 0.0,
        # 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01）：目标观看窗的唯一确认（纯确认、
        # 无 Pass）；与 `shiji:ok` 同姿态，登记 0 是为了让「声明的 id 必须有分」审计成立。
        "shangyi:ok": 0.0,
        # 一将成名-2012·刘封【自立】觉醒后的二选一：两项都是纯收益，回复 1 点体力比摸两张
        # 更稀缺（体力是复活 / 存活的硬通货），故回血略高。
        "zili:recover_one": 1.5,
        "交牌": 1.0,
        "zili:draw_two": 1.0,
        # 神话再临-山包·姜维【志继】（shanbao-jiangwei 票 01）：与【自立】同文的两项 ⇒
        # 同一个通用价（回复 1 点比摸两张稀缺）。
        "zhiji:recover_one": 1.5,
        "zhiji:draw_two": 1.0,
        # 【锋藏】② 每轮结束的两问（先问回血、再问上限 + 随机降级）：
        # 回血是纯收益；"上限 +1 并降级一个随机技能"是权衡（上限值钱、降级可能拆掉核心技能），
        # 保守给正但低于回血。两个"不做"档恒 0。
        "恢复体力": 1.5,
        "不恢复": 0.0,
        "增加体力上限并降级": 1.0,
        "跳过": 0.0,
        # 谋刘备【仁德】的两档（都是净收益，但"视为使用基本牌"要花 2 点蓄力）/
        # 【激将】的盟友二选一（选项 1 = 打人、选项 2 = 弃对手一次出牌阶段）。
        "mou_rende:give": 1.0,
        "mou_rende:basic": 2.0,
        "jijiang_mou:slash": 2.0,
        "jijiang_mou:skip": 2.0,
        # 谋刘备【章武】② 的「选择一种颜色」（mou-gong-zhi-mouliubei 票 03 / 用户 Q8）：
        # 两色的**代价对称**（都只把该色手牌锁成【杀】），静态估值读不到"哪色手牌更值钱"⇒
        # 同值 0.0，AI 按闭集序取第一个（`zhangwu:black`）。动态估值要动 AI 适配面，另开票。
        "zhangwu:black": 0.0,
        "zhangwu:red": 0.0,
        # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】② 的二选一（两项都是净收益）。
        # 「取消之 + 对其 1 点伤害」= 一张对手的牌 + 1 点伤害（≈ 伤害牌本身的价值），
        # 「摸两张牌」= 两张牌 ≈ 2.0 ⇒ 伤害那一档略高（还能顺带废掉对手那一次使用）。
        "sidi:cancel": 2.2,
        "sidi:draw_two": 1.9,
        "liangzhu:draw_two": 1.8,
        # SP武将组5 马云騄【凤魄】（票 01）：X 未知时按"伤害一点 ≈ 2.8"估——对单目标【杀】，
        # +X 伤害通常比摸 X 张更值（摸牌还要再转化），但 X 小时两者接近。
        "fengpo:draw": 1.0,
        "fengpo:damage": 1.6,
        # 始计篇-严包·皇甫嵩【讨乱】（huangfusong 票 01）：两项都无代价。"获得此牌" = 一张
        # 明牌（≈ 1.6）；"视为使用火【杀】"= 白嫖一次攻击（≈ 2.2，无距离与次数限制更高一点）。
        "taoluan:gain": 1.6,
        "taoluan:slash": 2.2,
        # 魔·魔曹植【维清】②（mo-caozhi 票 01）：取到记录牌之后问"是否翻面换本回合♣豁免"。
        # 翻面的代价是**下一个回合**（背朝上 = 跳过），收益是本回合♣牌无距离 / 无次数——
        # 只有手牌里真有♣时才值；静态估值读不到"手里有几张♣"，故给保守的小正值
        # （高于"不翻"、远低于一次攻击），且两项都登记（不登记 = 0 分 = 与放弃打平）。
        "weiqing:flip": 0.6,
        "weiqing:skip": 0.0,
        # 皇甫嵩【整军】（huangfusong 票 03）：三项整肃「难度 / 收益」相当，给同一档分值；
        # 两项奖励都是两牌 ≈ 两点体力的对价 → 摸两张略高（手牌即资源）。
        "zhengjun:jinjin": 1.0,
        "zhengjun:bianzhen": 1.0,
        "zhengjun:mingzhi": 1.0,
        "zhengjun:draw_two": 1.8,
        "zhengjun:recover_one": 1.6,
        "zhengjun:give": 1.4,
        # zhujun 票 01：朱儁【佯解】"可以令另一名其他角色视为使用火【杀】"那一步（单选项 +
        # Pass）。做比不做值：白嫖一次攻击（≈ 2.2 的一半，因为要先在拼点上**输**）。
        "yanjie:slash": 1.2,
        # 始计篇-严包·神姜维【天涛】（shiji-yan-shenjiangwei 票 01）：三区选一的应答者是**技能
        # 持有者自己**（弃的是自己的牌），故这里的方向是"选哪一区损失最小"——分值越大越优先：
        # 判定区常常挂着自己的【乐不思蜀】/【兵粮寸断】（弃掉几乎无损，甚至赚），
        # 装备区次之（丢一件装备），手牌区最贵（一次弃光全部手牌）。
        # 账本 L2 的"弃 0 张不失"由引擎判，这里只回答"先挑哪一区"。
        "tiantao:judge": 1.6,
        "tiantao:equip": 0.8,
        "tiantao:hand": 0.2,
        # feng-guanyu 票 01：锋·关羽【单骑】的颜色二选一（两项都是"把整手同色牌压成一张牌"）。
        # 火【杀】带属性、还可能逼掉【闪】；【决斗】逼的是【杀】且双方轮流出——都略低于
        # 一张真牌（1.5）的"立刻兑现"档，按 1.8 / 2.0 估。
        "danqi:black": 1.8,
        "danqi:red": 2.0,
        # feng-guanyu 票 01：锋·关羽【义云】/【心汉】的甲乙丙丁（两条技能共用同一组 id）。
        # 甲摸两张 ≈ 两张牌（1.6）；乙回复 1 点（≈2.0）；丙压低对手（失效到黑牌入弃牌堆）
        # 价值最高（2.4）；丁 1 点伤害（2.2）。
        "yiyun:draw_two": 1.6,
        "yiyun:recover_one": 2.0,
        "yiyun:suppress": 2.4,
        "yiyun:damage_one": 2.2,
        # 【雌雄双股剑】目标侧的两种损失：弃一张手牌 vs 令使用者摸一张。
        "discard_one": -1.0,
        "draw_one": -1.5,
        # 【刚烈】（M6 票 01）伤害来源的二选一：弃两张手牌 vs 受 1 点伤害。
        # 两点伤害按"1 点 ≈ 3.5、两张最便宜的牌 ≈ 2"估计 ⇒ 能弃牌就弃牌。
        "discard_two": -2.0,
        "take_damage": -3.5,
        # 【洛神】（M6 票 02 / B1）每个黑色判定结果后的「是否继续」：唯一选项「继续」=
        # 再来一轮=白拿一张黑牌；「放弃」= `Pass`，走通用 0 分。判据是"红色才停"，
        # 故每轮继续恒为正（不做概率模型）。
        "repeat": 2.0,
        # 自制包·锋·于禁【节钺】（feng-yujin 票 01）的两支：弃至多两张换 1 点伤害（≈1.4）
        # 对己方更直接；「标记并交给该角色」是送牌 + 封住对方那些牌当【杀】（对方弃置时
        # 还能摸一张），换来的压制弱一些 ⇒ 略低于伤害的分。
        "jieyue_damage": 1.4,
        "jieyue_mark": 0.8,
        # 陆抗移动版【决堰】（lukang-mobile 票 01）：三栏都是"永久废槽换一条本阶段 / 本回合
        # 收益"，故按即时变现强弱给分——摸三张 + 手牌上限最直接（2.5）；+3 次【杀】要求手里
        # 真有【杀】（2.0）；"无距离限制"要看场上距离，最容易白拿（1.5）。
        "duanyan_armor": 2.5,
        "duanyan_weapon": 2.0,
        "duanyan_horses": 1.5,
        # 界刘备【仁德】（M6 票 16）：本阶段第二张换来的"视为使用一张基本牌"。
        # 【桃】最稳（回血），【杀】次之（要目标），【酒】只有在能补刀时才值（保守给低）。
        # bug-batch-2026q5 票 05 起选项 id = **牌名 id**（候选从牌堆现算，火 / 雷杀并列为
        # 杀族一档）：三项杀族同分，值只按"用出去之后的收益"分档。
        "slash": 2.0,
        "fire_slash": 2.0,
        "thunder_slash": 2.0,
        "peach": 3.5,
        "wine": 1.0,
        # 界赵云【涯角】（M6 票 16）：类别相同 → 把亮出的牌交给一名角色（白赚一张）；
        # 类别不同 → 弃对手一张（拆牌的收益）或放弃弃牌。
        "yajiao_give": 1.5,
        "yajiao_top": 0.0,
        "yajiao_discard": 1.5,
        # 界孙尚香【结姻】（M6 票 17）的二选一：两种成本都要付一张牌；置装备还让目标
        # 多一件装备，故略优于纯弃置（下一步的选牌步仍按"自己的牌 = 成本"挑最便宜的）。
        "jieyin_discard_hand": 0.5,
        "jieyin_place_equipment": 1.0,
        # 兵势篇-节包·势鲁肃【缔盟】（bingshi-shi-lusu 票 03）：选项 1 = 给手牌少的一方补 X
        # （纯收益，恒正）；选项 2 = 净弃 X 张自己的牌（负值，只在选项 1 置灰时被迫选）。
        "dimeng:draw": 1.2,
        "dimeng:discard": -0.5,
        # 界大乔【国色】（M6 票 17）的二选一：把方块牌当【乐不思蜀】是限制对手（正收益）；
        # 弃场上的【乐不思蜀】是解队友的控制（收益略低但同样为正）。
        "guose_use_indulgence": 2.0,
        "guose_discard_indulgence": 1.5,
        # 界许褚【裸衣】（用户裁定）：亮三张后的「获得 / 不获得」。获得 = 拿合格牌（最多
        # 三张）+ 放弃摸牌 + 跨回合【杀】/【决斗】基础伤害 +1；不获得 = 三张置入弃牌堆 +
        # 正常摸两张。获得在牌数与伤害两端都占优（最差也是用两张摸牌换一张合格牌 + 1 点
        # 伤害），故给正分；不获得只作为"没有合格牌"的退化档，不由 AI 主动选择。
        "luoyi_gain": 2.5,
        "luoyi_skip": 0.0,
        # 风包夏侯渊【神速】（票 01）的选项步：三档单选项。"【1】"只有代价（跳判定 / 摸牌）
        # 换来一张无距离【杀】，是该技能值得发动的那一档；"【2】"要多付一张装备牌 + 跳出牌
        # 阶段，贪心不选；"两项都选"= 两档之和、略低于【1】（多付一张装备）。
        "shensu_skip_judge_draw": 2.0,
        "shensu_skip_play_equip": -1.0,
        "shensu_both": 1.0,
        # 界夏侯渊【神速】（jie-feng-batch2 票 01）的多选面：三项各自估值、AI 取和最大
        # 的那一组。【1】与标版同档；【2】多付一张装备 + 让出整个出牌阶段（比标版更亏，
        # 因为牌面不再允许"两项都选"这种打包优惠）；【3】翻面 = 白丢一个回合。
        "jie_shensu_1": 2.0,
        "jie_shensu_2": -1.0,
        "jie_shensu_3": -3.0,
        # 典韦移动版【强袭】（huo-dianwei-mobile 票 01）的代价二选一：两档都是成本，
        # 由"哪一档更便宜"决定——1 点体力 ≈ 3.5、一张武器牌 ≈ 2.0 ⇒ 有牌就弃牌
        # （已发动的技能不能再放弃：`_is_committed_skill_step` 给 Pass 惩罚）。
        "qiangxi_lose_hp": -3.5,
        "qiangxi_discard_weapon": -2.0,
        # 神周瑜移动版【琴音】（huo-shenzhouyu-mobile 票 01）：发动之后**必选一项**。
        # 「各失去 1 点体力」是全场伤害（残局更主动）、「各回复 1 点体力」是全场治疗；
        # 两项各有得失，差值只体现既有姿态"更愿意进攻"。
        "qinyin_lose": 1.6,
        "qinyin_recover": 1.2,
        # 自制包·韬·曹操【倡义】（tao-caocao 票 01）。
        # - 段 2「点数 +X」：没有代价、直接把这一次拼点的点数抬高 ⇒ 恒选（高于放弃）。
        "changyi:boost": 3.0,
        # - 段 3「令其获得【倡义】」：复制一份给对方、自己保留。它是一条"输了要付代价"
        #   的技能，给出没有成本 ⇒ 保守给小的正值（不抵消拼点本身的收益）。
        "changyi:grant": 0.5,
        # - 段 4（须二选一，两格都是成本）：「摸 X 张并失去此技能」= 手牌 +X（约 0.8/张 × 2~3）
        #   减掉失去技能；「弃至少 X 张 + 1 点伤害」= 弃牌（约 1/张 × 2~3）换 1 点伤害
        #   （约 1.4）。两者接近，摸牌那格分略高：X 越大手牌收益越大，而弃牌那格的分随 X 走低。
        "changyi:draw": 1.2,
        "changyi:punish": 0.8,
        # shiji-zhi 票 01：神郭嘉【慧识】的两处单选项——「是否继续判定」= 白拿一张判定牌
        # （**加 1 上限已在问之前结算**，见用户 2026-11-14 订正），恒为正；「是否把判定牌交给
        # 一名角色」= 送牌收益，保守给正。
        "huishi_continue": 2.0,
        "huishi_give": 1.5,
        # 界魏延移动版【狂骨】（jie-feng-batch 票 02）：每点二选一，必答。
        # 「摸一张牌」永不空转（满体力时回复是零收益），故略高于回复。
        "kuanggu_heal": 1.5,
        "kuanggu_draw": 2.0,
        # 孙坚移动版【英魂】（lin-batch 票 02，Q6 = A）：座位步已登记为**敌对**（见
        # ``_HOSTILE_SEAT_STEPS``），故这里按"控场"给分——选项 2「摸一张牌，然后其弃置 X 张」
        # 是净拆牌（X ≥ 1，越到残局越强）；选项 1「摸 X 张，然后其弃置一张牌」是净送牌
        # （X ≥ 2 时等于给对手补牌），故只给一点"至少让它丢一张"的残值。
        "yinghun_draw_one_discard_x": 1.5,
        "yinghun_draw_x_discard_one": 0.2,
        # 孙策【制霸】（shanbao-sunce 票 01）的两问（单选项 + Pass）：拒拼 = 把盟友递过来的
        # 两张牌推回去（负分，默认不拒绝）；获牌 = 白拿两张（正分，默认要）。
        "zhiba:refuse": -1.0,
        "zhiba:gain": 2.0,
        # 界魏延移动版【奇谋】（jie-feng-batch 票 02）：动态 X 的中文选项值。
        # X 越大自伤越重（体力 ≤ 1 时技能本身就不发动）；登记 1..4 四档，X=1 最高 ⇒
        # AI 取最小自伤；> 4 的档位今天不可达（体力上限 4），未登记也仍是 0 < 1.0。
        "失去1点体力": 1.0,
        "失去2点体力": -0.6,
        "失去3点体力": -1.2,
        "失去4点体力": -1.8,
        # 林包·移动版董卓【崩坏】（lin-batch2 票 02，Q7 = A）：锁定技的**必答二选一**，两项
        # 都是成本。失 1 点体力可回复、减 1 点上限是永久（还会让后续每个结束阶段更难）⇒
        # 失体力那格略高。已知限制：1 体力时「失体力」= 进濒死，静态常量读不出这个
        # （要按"当前体力"细算得另开 AI 票），故这里把现状钉住、不假装它是对的。
        "bengkuai_lose_hp": -1.2,
        "bengkuai_reduce_max": -1.6,
        # 谋攻篇-同包·谋刘赪（mou-gong-tong 票 01）：「然后可以视为使用一张牌」的放弃出口。
        # 两个产物都不耗手牌、没有代价（【过河拆桥】拆对手一张 / 无次数限制的【杀】打一刀）
        # ⇒ 正分、高于"放弃"（0）；座位步另由 `_HOSTILE_SEAT_STEPS` 登记。
        "lveying:use": 1.2,
        "yingwu:use": 1.4,
        # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】的选项步两项都无代价、都为正分。
        # 「弃置一张牌」可以接链（黑色 ⇒ 立刻执行选项 2）⇒ 略高于稳定的 1 点伤害；两项都远高于
        # 0（放弃 = 白挨一下）。选项 id 就是中文（前端 `optionText` 原样显示）。
        "弃置一张牌": 1.5,
        "对伤害来源造成1点伤害": 1.2,
        # 谋夏侯惇【清俭】的发动确认是**手写**的单选项 + Pass（不走 `SKILL_ACTIVATION`，
        # 见 `hero_mou_gong._mou_qingjian`）：不登记 ⇒ 0 分与放弃打平、AI 随机发动。
        "qingjian:yes": 1.0,
        # 始计篇-勇包·神马超【霆威】（shiji-yong-shenmachao 票 01）：**应答者是挨打的一方**
        # （目标自己勾"执行哪几项"），四项都是损失 ⇒ 除【4】外一律负分。多选面的估值是
        # **逐项相加**，故只给最便宜的那一项一个小的正分：「随机弃置一张牌」是"花一张牌换掉
        # 被横置"⇒ 比空集（= 什么都不做、随后横置）略好；再加任何一项都会把总分拉回负值，
        # 于是 AI 在【4】可选时恰好只勾它一项。**已知局限**：【4】置灰时（目标没牌）四项
        # 全负 ⇒ AI 宁可空集被横置——它读不出"被横置值多少"（那要按场上属性伤害的来源另算）。
        "tingwei:4": 0.2,
        "tingwei:2": -0.6,
        "tingwei:1": -0.9,
        "tingwei:3": -1.2,
        # 始计篇-勇包·陈武董袭【毅烈】（背水批·票 01）：三项都是"本阶段"的温和加成，
        # 唯一的真成本是背水那 1 点体力。①② 无代价 ⇒ 正分且接近；「背水」= 两项之和再减
        # 1 点体力（≈ 3.5 按体力值单位，但本阶段内的两项都只是铺垫）⇒ 净收益仍为正、
        # 略高于单项（多一项换 1 点体力），残局体力 ≤ 1 时由实测接管（静态常量读不出）。
        "yilie:1": 1.4,
        "yilie:2": 1.2,
        "yilie:beishui": 1.8,
        # 谋攻篇-知包·谋田豫【震袭】（背水批·票 02）：两项都无代价。「弃其至多 X 张手牌」
        # 是净拆牌（X ≥ 1，残局更强）；「移动其场上的一张牌」价值看去处（保守给低一档）；
        # 「背水」= 两项之和、同样无代价 ⇒ 高于任一单项。
        "zhenxi:1": 1.2,
        "zhenxi:2": 1.0,
        "zhenxi:beishui": 2.2,
        # 谋攻篇-能包·谋张辽【登锋】（mou-gong-neng-zhangliao-guanyu 票 01）：两项都无代价。
        # ①「选择其装备区里至多两张牌，令其获得之」= 卸装（拆掉其防具 / 坐骑 / 武器，牌进
        # 其手牌）——控场、价值中等；②「你从牌堆中获得一张【杀】」= 净赚一张牌；「背水」=
        # 两项之和再失去 1 点体力 ⇒ 高于任一单项、低于两项之和（体力有价）。
        "dengfeng:1": 1.3,
        "dengfeng:2": 1.1,
        "dengfeng:beishui": 1.7,
        # 群英包·「锋势」陆逊【谦逊】（qunying 票 01）：三个代价与三个效果各自的估值。
        # 代价：② 掉 1 点无来源火焰伤害最便宜、③ 把一张装备牌当【闪电】放自己判定区是负收益、
        # ① 弃光手牌最贵。效果：① 免费使用一张牌最强、③ 按类型检索稳、② 换位置次之。
        "qianxun_cost_damage": 0.6,
        "qianxun_cost_equip": -0.4,
        "qianxun_cost_discard": -1.0,
        "qianxun_effect_card": 1.2,
        "qianxun_effect_gain": 0.9,
        "qianxun_effect_move": 0.7,
        # 群英包·「锋势」祢衡【狂才】（qunying 票 05）：三个**声明项**的估值 = 命中概率 ×
        # 命中时的收益（类别 1/3×3 张、花色 1/4×4 张、点数 1/13×13 张，期望都约 1 张）——
        # 三档同分，差异只是方差；登记成同一档是**刻意的**（盲猜，AI 看不见牌堆，所有
        # 具体值等概率，`_OPTION_VALUES` 里不给具体值分档）。
        "kuangcai:third_type": 1.0,
        "kuangcai:fourth_suit": 1.0,
        "kuangcai:thirteenth_rank": 1.0,
        # 界郭嘉【遗计】的第一步（bug-batch 2026q4 票 09；R7 的四步分配）：留给自己 /
        # 交给别人。依据 = 界遗计的**发动本身就是先摸两张再分配**——把 1–2 张交给队友
        # 不花额外资源（自己这两张是刚摸来的），队友多两张可用的牌通常净赚；「留给自己」
        # 只是"不分配"、收益为 0。故 ``other`` 正分、``self`` 0 分。给出去那两张的成本
        # 已由选牌步的 ``-牌价`` 承担（:func:`_step_card_score`），这里只表达"发动分配
        # 比不发动好"；票 03 的行为回归（选项步平手 ⇒ 恒取首项 ``self``）由此修好。
        # **票 10**：摸两张在清单之前（`SkillFlow.prelude`），故选项步读到的
        # ``hand_count`` 已经是摸牌后的张数（发动后恒 ≥2）。**票 12**：摸两张挪到
        # **接受之后**（两段式询问的第一问答"发动"、第二问才带清单），结论不变。
        "self": 0.0,
        "other": 1.2,
        # 一将成名-2011·OL：陈宫【明策】（yijiang-2011-chengong-masu 票 01）——**应答者是接收者**。
        # 选项 1 = 白嫖一次【杀】（无代价、还省一张牌）⇒ 高于选项 2 的一张牌；两项都无代价 ⇒
        # 都为正分（否则 AI 会把它读成"放弃"）。第二目标另由 ``_HOSTILE_SEAT_STEPS`` 登记。
        "mingce:slash": 1.6,
        "mingce:draw": 1.0,
        # 一将成名-2013·满宠（yijiang-2013-manchong-caochong 票 01）：**两条技能的选择者都是别人**。
        # 【峻刑】的应答者是目标：弃 1 张（−1 张牌）比翻面（跳过其整个下个回合、只换 X 张牌）
        # 轻；X ≥ 3 时翻面可能更好，但静态常量读不到 X（要按 X 细算得另开 AI 票），故把现状钉住。
        # 【御策】的应答者是伤害来源：弃 1 张比让敌方回复 1 点轻（与【刚烈】"能弃牌就弃牌"同向）。
        "junxing:discard": -1.0,
        "junxing:flip": -2.0,
        "yuce:discard": -1.0,
        "yuce:recover": -2.0,
        # zhugejin-sp-mou 票 05：改判窗口 SUBJECT 档（SP【缓释】）的三步流第 ① / ③ 问。
        # 两个 id 是引擎常量（`steps.REJUDGE_ACTIVATE_OPTION` / `REJUDGE_CONFIRM_OPTION`），
        # 询问形态 = 单选项 + `Pass`。**必须登记**：同分候选由 `HeuristicPlayer` 随机取一
        # （`winners[rng]`），不登记 ⇒ 0 分与放弃打平 ⇒ AI 随机发动 / 随机放弃。值只要求
        # 压过 0（"参与即正"，与【鬼才】的 `_RESPOND_VALUE` 同方向），不是"改判收益"的估值——
        # 收益在选牌步（`_HUANSHI_PICK_SKILLS` 分支）。
        "activate": 0.5,
        "confirm": 0.5,
        # 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：X 的四个档位（选项 id =
        # 显示文本「N 点」，前端零改动读到中文）。分值随 X 递增、**峰值在 3 点**：额外分支
        # 要求 X > 体力（体力上限 4 ⇒ 满血时 4 点买不到它），而第 4 点会把池子清空
        # （蓄力点的机会价见 `_SIZI_AI_POINT_COST`）⇒ 「4 点」低于「3 点」，AI 不会在满血时
        # 把点数全花光。没登记 ⇒ 四档同 0 分、与「放弃」打平（ai-adaptation §1.2 已知坑一）。
        "1 点": 1.0,
        "2 点": 2.0,
        "3 点": 3.0,
        "4 点": 2.4,
        # bingshi-qi-dengai 票 01：势邓艾【屯田】② 的 X 可能超过 4（蓄力点上限会涨）。
        # 屯田在 `_score_select_option` 有专属分支现算；这里补共享表只为让 >4 的档位有
        # 登记（【肆恣】/【义从】的上限 4，不读这几档）。
        "5 点": 4.0,
        "6 点": 4.2,
        "7 点": 4.4,
        "8 点": 4.6,
        # mou-gongsunzan 票 01：谋公孙瓒【义从】① 的两项 / 【趫猛】的两项。
        #
        # 【义从】两项**都是净收益**（距离那半 + X 张可当手牌用的「扈」），差别只在防守 / 进攻
        # 的取向：静态常量读不到"现在是该压还是该守"（要按局面细算得另开 AI 票）⇒ 同值 1.0，
        # AI 按闭集序取 `yicong:attack`（主动减距离更容易变成"够得着敌人"）。
        # 「N 点」档位沿用上面【肆恣】那一组（`1 点`…`4 点`）——义从多花一点就多一张「扈」，
        # 但共享表按【肆恣】的"点数机会价"定分（4 点 = 2.4 低于 3 点 = 3.0）：这条**已知
        # 偏差**写进票面「AI 打分登记」，要按 X 细算得动既有键值（会改【肆恣】），另开票。
        "yicong:attack": 1.0,
        "yicong:defense": 1.0,
        # 【趫猛】两项都无代价：弃其一张 + 摸一张 ≈ 拆一张牌 + 补一张；3 点蓄力 ≈ 半次【义从】
        # （一点换一张「扈」+ 距离）⇒ 弃牌档略高（它同时拆掉对手的防具 / 坐骑）。
        "qiaomeng:discard": 1.2,
        "qiaomeng:charge": 1.0,
        # bingshi-jie-lu-yusheng 票 01：势陆郁生【润微】的张数 / 颜色，【霜怀】的两项。
        # 张数：多展示 = 多候选（"展示不移动"，未拿走的还在牌堆顶）⇒ 递增、但幅度小
        # （多展示并不强制多给）。颜色：静态常量读不到亮出来的牌 ⇒ 红黑同 0，AI 按闭集序取。
        "runwei:1": 0.2,
        "runwei:2": 0.4,
        "runwei:3": 0.6,
        "runwei:4": 0.8,
        "runwei:5": 1.0,
        "runwei:red": 0.0,
        "runwei:black": 0.0,
        # 【霜怀】：防 1 点伤害 ≈ 救人（1.5）；让受伤者获得一张【桃】（0.8，含花色）。
        "shuanghuai:prevent": 1.5,
        "shuanghuai:peach": 0.8,
        # SP武将组12·王元姬【谦冲】②（sp12-wangyuanji 票 01）：本阶段用来"无距离 / 无次数"
        # 的**牌的大类**三选一。基本牌最强（【杀】既解距离又解次数，【酒】也解次数 ⇒ Q4）；
        # 锦囊牌只解距离（顺手 / 借刀一类，收益看场上）；装备牌**本来就**没有距离与次数限制
        # ⇒ 选它等于白选（移动版官方攻略逐字：「一般来讲不会选择装备牌，毕竟装备牌本来就
        # 没有距离和次数限制」）⇒ 接近 0。三条都是**无代价**的声明，故全为非负。
        "基本牌": 1.5,
        "锦囊牌": 1.2,
        "装备牌": 0.2,
        # SP武将组10·张翼【执义】（sp10-zhangyi 票 01）：结束阶段的二选一 + 牌名闭集。
        # 选项 1 = 白嫖一张本回合用过的基本牌（常见是【杀】，等于本回合多打一刀）⇒ 高于
        # 选项 2 的一张牌；两项都无代价 ⇒ 都为正分（否则 AI 会把它读成"放弃"）。
        # 牌名闭集按 id 精确登记（都是 `<技能>:<牌名>` 命名空间里的键，不污染界【仁德】的
        # 裸牌名 id）：杀族同价（都会开【闪】窗口）、【桃】是纯回复、【酒】只加伤 ⇒ 最低。
        # 目标步另由 ``_HOSTILE_SEAT_STEPS`` 的 ``hero.zhangyi.zhiyi:`` 选敌人。
        "zhiyi:use": 1.8,
        "zhiyi:draw": 1.0,
        "zhiyi:slash": 1.5,
        "zhiyi:fire_slash": 1.5,
        "zhiyi:thunder_slash": 1.5,
        "zhiyi:peach": 0.9,
        "zhiyi:wine": 0.5,
        # 【闪】永远置灰（结束阶段没有"使用【闪】"这一档）——登记 0 是为了让"声明的选项
        # id 都有分值"这条审计成立，它不会出现在 `legal_actions` 里。
        "zhiyi:dodge": 0.0,
        # 界曹丕移动版【行殇】（jie-lin-batch 票 01）：两项都无代价，拿牌通常比回 1 点体力值钱
        # （牌是资源、满体力时回血为 0）；但**低体力**时回血更救命——静态表读不到体力，取
        # 「拿牌略高」的保守档（与【自立】/【志继】"回血稀缺"的既有口径相反，因为这里的
        # 回血只有 1 点、而拿牌可能是 2~4 张）。
        "xingshang_gain_all": 1.2,
        "xingshang_recover_hp": 1.0,
        # 界曹丕移动版【放逐】（jie-lin-batch 票 01）：这一问的**应答者是目标**（挨了曹丕那一手
        # 的角色），两项都带负收益：「摸 X 张并翻面」= 拿 X 张牌但跳过下个回合（净小幅正）；
        # 「弃 X 张并失 1 点体力」= 牌与体力双失 ⇒ 更差。故目标侧优先选 1（能选 2 时说明它
        # 牌够多，但掉血仍更痛）。
        "fangzhu_draw_flip": 0.2,
        "fangzhu_discard_hp": -0.8,
        # 界左慈【化身】② 的两项（jie-shan-batch 票 04）：都不读任何字段、都无代价 ——
        # 「重新进行一次化身」≈ 重挑一条技能（略高）；「移去至多两张换等量新牌」≈ 换手牌
        # 质量的赌注（略低）。不登记会回落到"未登记选项（保守 0 分）"，两项之间就随机。
        "huashen_again": 0.6,
        "huashen_swap": 0.5,
        # mo-guanyu 票 01 / 03：魔·关羽的选项 id（全部带 `duqin:` / `xiongbian:` / `zhelie:` /
        # `wumo:` 前缀，避开若干技能共用的裸 `1/2`）。毒侵的两项是**支付**：低血时弃牌
        # 优先活命（本模块另有 HP 动态分支），这里给静态锚；凶变二选一里 ② 弃一张通常
        # 轻于 ① 失体并资敌（给 G 加凶）；鸷烈境清算的 1/2/3 都比 4（自己死亡）高，
        # 4 为负分 ⇒ X < 4 时 AI 不主动选死亡，X = 4 时唯一合法组合照收；武魔的两问都是
        # 可选增益（确认追杀 / 加伤），给正分；"无牌不付"由引擎的候选闸门挡住。
        "duqin:lose_hp": 0.4,
        "duqin:discard": 1.0,
        "xiongbian:lose_hp": -0.8,
        "xiongbian:discard": 0.2,
        "zhelie:1": 1.0,
        "zhelie:2": 0.6,
        "zhelie:3": 0.4,
        "zhelie:4": -5.0,
        "wumo:chase": 1.5,
        "wumo:damage": 1.5,
        # yijiang-2015-caorui 票 01：一将成名-2015·曹叡【兴衰】的逐座「是否令你回复 1 点体力」
        # （单选项 + Pass：走「提交 / 放弃」面）。答「是」= 让曹叡回 1 点体力（保命），代价是
        # 自己在此次濒死结算结束后受 1 点**无来源**伤害 ⇒ 一般情况值正、但*比零高一档*就够
        # （AI 只在这一问里答是 / 否；**不**按身份关系分流，身份关系读不到这里）。
        "xingshuai:yes": 1.0,
        # doudizhu 票 05（spec §1.4 / §2.4 / Q8）：斗地主变体的**农民阵亡奖励**（引擎派发的
        # 模式规则，不是技能）。存活的农民收到一次可放弃二选一：「摸 2 张牌」vs「回复 1 点
        # 体力」（满体力时引擎不提供后者 ⇒ 那一项只会在受伤时出现）。两项都无代价的净收益
        # ⇒ 都为正分（不登记 / 0 分 = 与「放弃」打平、AI 随机跳过奖励；ai-adaptation §1.2
        # 已知坑一）。口径沿同文的【自立】/【志继】：体力是残局硬通货 ⇒ 回复 1 点（1.5）
        # 比摸 2 张牌（1.0）稀缺。读点：只读选项 id（`_score_select_option` 既有的
        # `_OPTION_VALUES` 路），不新增 AI 读点。
        "doudizhu:draw": 1.0,
        "doudizhu:recover": 1.5,
    }
)


_HAND_REQUIRED_OPTIONS: frozenset[str] = frozenset(
    {
        # 界【遗计】的「交给别人」（``damage_after.JIE_YIJI_OTHER`` = ``"other"``）要有
        # **手牌**才填得出后续（s2 的选牌步 ``lo = 1``、只铺自己的手牌）。
        # **票 10**：摸两张在清单之前（`SkillFlow.prelude`），所以这里读到的 ``hand_count``
        # 是**摸牌之后**的（发动后恒 ≥2）——判据从"发动前有没有牌"改成"摸牌后有没有牌"。
        # **票 12**：摸牌改在**接受之后**（两段式询问），此处判据仍是第二问（带清单）的
        # ``hand_count`` ⇒ 一字不变。
        # 保留这条兜底：牌堆不足等极端局面下清单可能真的空，负分仍让它回落到 ``self``
        # （不抛错、也不产出会被校验器拒收的载荷）。
        "other",
    }
)
"""没有手牌就不该选的**非座位**选项 id（票 09）：空 ``hand_count`` 时按
:data:`_NO_HAND_OPTION_PENALTY` 计分。"""

_NO_HAND_OPTION_PENALTY = -1.0
"""「必须先有手牌」的选项在 0 手牌时的分值（票 09）。

**负分而不是 0**：0 分会与「留给自己」的 0 分平手，平手由 ``"ai"`` 子流随机破 ⇒
AI 有一半机会选到一条填不出后续的选项（界【遗计】那条会因此整条取消：摸到的两张虽然已在
手里，但一次分配也发不出去）。票 10 起摸牌在清单之前，选项步看到的手牌恒 ≥2，这条兜底
只在极端局面（清单渲不出来）生效。
"""


def _enemy_identities(mine: str) -> frozenset[str]:
    """``mine`` 这个身份眼里的**敌人身份集合**（:data:`_HOSTILITY` 里标「敌」的那几列）。

    逐项等于票 21 之前的 :func:`_is_revealed_enemy`：主公侧 = 反贼 / 内奸、反贼 = 主公侧、
    内奸 = 忠臣 / 反贼（**不含主公**）；PvE 侧 = 另一个阵营（票 08 起）。
    """
    row = _HOSTILITY.get(mine)
    if row is None:
        return frozenset()
    return frozenset(theirs for theirs, relation in row.items() if relation == _ENEMY)


def _ally_identities(mine: str) -> frozenset[str]:
    """``mine`` 这个身份眼里的**盟友身份集合**（:data:`_HOSTILITY` 里标「友」的那几列）。

    按**阵营**算、不是按人（内奸没有盟友）。比票 21 之前的 :func:`_is_revealed_ally`
    **宽一档**：旧函数只认"主公与我同在主公阵营"，这里认整个同阵营（主公侧的忠臣 /
    反贼一方的反贼）。今天只有主公与 ``identity_visible`` 会亮明身份，故扩宽是**潜伏**的；
    一旦 M5 的亮明效果让忠臣 / 反贼露牌，按阵营记盟友才是对的——那条语义由
    :func:`_identity_relation` 的"已亮明 ⇒ 精确 0/1"分支承载。

    **第二个读取方**：:func:`_score_baonue`（``"lord" in _ally_identities(mine)``；票 08 的
    票面按旧名 ``_score_huangtian`` 写，那个位置现在是【暴虐】的打分器）。两个视图都从同一张
    表派生，故改写这张表时它自动跟上——别只改 :func:`_identity_relation` 的函数体（那会让
    那一处继续吃空集）。
    """
    row = _HOSTILITY.get(mine)
    if row is None:
        return frozenset()
    return frozenset(theirs for theirs, relation in row.items() if relation == _ALLY)


def _unknown_identity_remainder(
    view: PlayerView,
) -> tuple[tuple[str, ...], int] | None:
    """配比减掉**已亮明身份**后的剩余多重集 + 存活未知座位数（I1 身份保守档）。

    已亮明 = ``PlayerPublic.identity`` 非空（本人 / 主公 / 已阵亡 / ``identity_visible``）。
    三条"算不出"一律 ``None``（**不猜**，调用方退回 ``(0, 0)``＝票 21 之前的行为）：

    - 人数不在 :data:`_IDENTITY_ROSTER` 里（2 人无身份局、3 人以下的构造局面）；
    - 亮明身份不在配比里（人为局面写错了阵营，如两个主公）；
    - 阵亡却身份不可见（投影上不该发生），或剩余人数与存活未知座位数对不上。
    """
    roster = _IDENTITY_ROSTER.get(len(view.players))
    if roster is None:
        return None
    remaining = list(roster)
    unknown = 0
    for player in view.players:
        if player.identity is not None:
            try:
                remaining.remove(player.identity)
            except ValueError:
                return None
        elif player.alive:
            unknown += 1
        else:
            return None
    if unknown != len(remaining):
        return None
    return tuple(remaining), unknown


_LORD_SIDE = frozenset({_LORD, _LOYALIST})
"""内奸眼里的**主公侧**（票 32）：均衡式子里的 ``E[主公侧]`` 数这一侧。"""

_REBEL_SIDE = frozenset({_REBEL})
"""内奸眼里的**反贼侧**：``E[反贼侧]`` 只数反贼（内奸自己两边都不算）。"""

_LORD_ONLY = frozenset({_LORD})
"""``_LORD_SIDE`` 里只数主公的那一格：护主护栏的判据（``theirs in _LORD_ONLY``）。

与 :data:`_REBEL_SIDE` 同一种写法（单元素 frozenset + 成员判定）：内奸行里"是不是主公 /
反贼"的两种问法只有一张表，不混用 ``==`` 与 ``in``——两处都读集合，改配比时一起看。
"""


def _alive_count(view: PlayerView) -> int:
    """存活座位数（公开面 ``PlayerPublic.alive``）。

    两个读方共用：内奸行的分母 ``D = 存活人数 − 1``（:func:`_renegade_balance`）与
    "还有别人活着吗"的硬 veto 阈值（:func:`_renegade_lord_off_limits`，`ai-view` 票 11）。
    """
    return sum(1 for player in view.players if player.alive)


def _renegade_balance(view: PlayerView) -> tuple[int, int, int] | None:
    """内奸行的局面读数 ``(D, E[主公侧], E[反贼侧])``；算不出 ⇒ ``None``（票 32）。

    - ``D = 存活座位数 − 1``：分母是**别的**存活座位数（内奸自己占一席、又不属于任何一侧）；
    - ``E[侧] = 已亮明且存活的该侧人数 + :func:`_unknown_identity_remainder` 剩余多重集里
      该侧的份数``。**两半都不能省**：主公是亮明的、他已被从剩余多重集里减掉，只数后半
      （``count(lord in 剩余)``）会得 0 并把整条式子算歪。两半相加 = 该侧存活人数的**期望**
      （配比固定 ⇒ 这条其实是确定值，逐座位的不确定性只影响"谁是哪一侧"）。

    读的全是**公开面**：``view.players`` 的 ``identity`` / ``alive`` 与配比字面表。算不出
    （人数不在配比表 / 亮明身份不在配比里 / 阵亡却不可见）⇒ ``None``，调用方按"中性"处理
    ——与 :func:`_unknown_identity_remainder` 同一条 fail-closed 纪律，**不猜**。

    这笔读数**与"对谁"无关**：一次询问里对多个身份求 ``H`` 时只该算一次
    （:func:`_renegade_unknown_relation` 已把它提到循环外，票 35）。
    """
    remainder = _unknown_identity_remainder(view)
    if remainder is None:
        return None
    remaining, _unknown = remainder
    lord_side = sum(
        1
        for player in view.players
        if player.alive and player.identity in _LORD_SIDE
    )
    rebel_side = sum(
        1
        for player in view.players
        if player.alive and player.identity in _REBEL_SIDE
    )
    lord_side += sum(1 for identity in remaining if identity in _LORD_SIDE)
    rebel_side += sum(1 for identity in remaining if identity in _REBEL_SIDE)
    return _alive_count(view) - 1, lord_side, rebel_side


def _renegade_hostility_from_balance(
    theirs: str, balance: tuple[int, int, int]
) -> float:
    """在**已算好**的 :func:`_renegade_balance` 上取 ``H(内奸 → theirs)``（票 35 的纯函数半边）。

    ``_renegade_unknown_relation`` 要对剩余多重集里的每个身份各求一次 ``H``，而局面读数与
    "对谁"无关 ⇒ 提出来只算一次，座位数不再平方级（原实现每个身份都重算一次 balance，
    而 balance 自己又要遍历全座位并 ``list.remove``）。逐值等于逐身份调
    :func:`_renegade_hostility`。
    """
    if theirs not in _LORD_SIDE and theirs not in _REBEL_SIDE:
        return 0.0
    divisor, lord_side, rebel_side = balance
    if divisor <= 0:
        return 0.0
    spread = (lord_side - rebel_side) / divisor
    if theirs in _REBEL_SIDE:
        return -spread
    if theirs in _LORD_ONLY and rebel_side > 0:
        return min(spread, 0.0)
    return spread


def _renegade_hostility(view: PlayerView, theirs: str) -> float:
    """``H(内奸 → theirs)``：按**存活力量均衡**现算的局面函数（M7 票 32）。

    票 08 把敌对值表整张表化成常量；这是**唯一**一行不是常量的：内奸希望两阵营势均力敌，
    于是以"主公侧 − 反贼侧"为轴——

    - ``H(→主公) = min(spread, 0)`` **只要反贼侧还有人活着**（护主护栏：主公早死反贼就赢，
      这一刀不能打）；反贼侧清空时才放开（只剩主公 ⇒ ``+1``，:func:`_identity_relation`
      按 ``(max(H,0), max(−H,0))`` 给到 ``(1, 0)``）。**护栏只压权重、压不住斩杀项**
      （``4.0 + 6.5 − 5.0``）：真正的"不许打"是 :func:`_renegade_lord_veto_applies` 的
      规则级 veto（`ai-view` 票 11），别以为把 H 调到 0 就够了；
    - ``H(→忠臣) = spread``：主公侧领先就压忠臣（4 人局 ``+1/3`` 是**正确行为**：反贼一死
      内奸就要 1v2），落后就帮忠臣；
    - ``H(→反贼) = −spread``（与忠臣互为反号）。``H(→内奸) = 0``；跨模式的友 / 敌两格
      恒 0（表里也是中立——那两个身份永不与身份局共局）。

    ``spread = (E[主公侧] − E[反贼侧]) / D``（见 :func:`_renegade_balance`），落在 ``[-1, 1]``。
    **「只剩主公 ⇒ +1」不写特例**：那时 ``D = 1、E[反贼侧] = 0``，公式自己给出 ``+1``——
    写特例就是给同一语义留两个真源。算不出（配比 / 亮明面对不上）⇒ ``0.0``（中性，不猜）。
    """
    if theirs not in _LORD_SIDE and theirs not in _REBEL_SIDE:
        return 0.0
    balance = _renegade_balance(view)
    if balance is None:
        return 0.0
    return _renegade_hostility_from_balance(theirs, balance)


def _renegade_unknown_relation(
    view: PlayerView, remaining: tuple[str, ...]
) -> tuple[float, float]:
    """内奸面对**未知座位**的关系权重：``(P敌, P友)`` 对该行在剩余多重集上求期望（票 32）。

    逐身份取 ``(max(H(c), 0), max(−H(c), 0))`` 再按份数平均——``H(座位) = P敌 − P友`` 因此
    逐值等于 ``Σ H(c) / |剩余|``（票面那条式子），两侧各自保留"这份可能是敌人 / 是盟友"的
    信息。与同一函数对另外五行未知座位的"敌人 / 盟友份数 ÷ 未知座位数"是同一条口径：
    0/1 行在这个式子上恰好退化成"份数 ÷ 人数"。

    ``|剩余| = 0`` ⇒ ``(0, 0)``：与 :func:`_identity_relation` 的"算不出就中性"同一条纪律，
    也与 ``unknown <= 0`` 的防御分支一致。

    **局面读数只算一次**（票 35）：:func:`_renegade_balance` 与"对谁"无关，而它自己又要
    遍历全座位并 ``list.remove``——逐身份调 :func:`_renegade_hostility` 会让一次询问变成
    座位数个平方级重算。这里算一次 ``balance`` 再逐身份走
    :func:`_renegade_hostility_from_balance`（纯等价：逐值等于原写法）。
    """
    if not remaining:
        return 0.0, 0.0
    balance = _renegade_balance(view)
    if balance is None:
        return 0.0, 0.0
    enemy = 0.0
    ally = 0.0
    for identity in remaining:
        hostility = _renegade_hostility_from_balance(identity, balance)
        enemy += max(hostility, 0.0)
        ally += max(-hostility, 0.0)
    return enemy / len(remaining), ally / len(remaining)


def _identity_relation(view: PlayerView, seat: int) -> tuple[float, float]:
    """``seat`` 与我的关系权重 ``(P(敌), P(友))``——只读公开面（I1 身份保守档，票 21）。

    三档，替换的是原来"已明敌人 ⇒ 1、其余 ⇒ 0"的 0/1：

    - **已亮明**（``identity`` 非空）⇒ 精确的 0/1（配比表不参与这一步：亮明的身份是**确定**
      信息，不因表对不对而变）。敌人一侧逐项等于票 21 之前；**盟友一侧按阵营算**、比旧的
      "只认主公"宽一档（见 :func:`_ally_identities`，今天只在 ``identity_visible`` 露牌时
      才可能走到）；
    - **未知** ⇒ :func:`_unknown_identity_remainder` 的**均匀后验**：剩余多重集按人头均分，
      ``P = 该集合里"敌人 / 盟友身份"的份数 ÷ 存活未知座位数``；
    - **算不出**（见上）⇒ ``(0.0, 0.0)``，即今天的中性（不猜）。

    **`ai-view` 票 07 换掉了"未知"那一档的来源**：先问
    :func:`~sgs.agents.identity.joint_posterior`——有公开行为证据时按**精确联合后验**的
    边缘取 ``P(敌) / P(友)``（内奸行仍按局面函数 ``H`` 加权）；没有证据 / 算不出 ⇒
    逐值落回上面的均匀后验。调用面（本函数签名 / 返回值 / 14 个调用点）一字未改，
    ``P(敌)`` 仍只作连续权重。

    自己恒 ``(0.0, 1.0)``；``P(敌) + P(友) ≤ 1``，剩下的质量是"两边都不是"（反贼眼里的
    内奸、内奸眼里的主公）。**``P(敌)`` 只作权重**：调用方乘在原 0/1 的幅度上，不把它
    升格成"必须打谁"的硬判（spec §6.4）。

    **PvE（M7 票 08）**：友 / 敌两个身份走**已经亮明**那一档、**不走概率档**——PvE 开局全部
    ``identity_visible``（票 01 §3），且 ``PveConfig`` 的阵营就是关系本身（:data:`_HOSTILITY`
    的 ALLY / ENEMY 两行）：``ALLY → (0, 1)``、``ENEMY → (1, 0)``，两侧都读到硬 ``±1``。
    读点仍是同一个函数、同一个 ``PlayerPublic.identity`` 字段（不新增读点）。

    **内奸行（M7 票 32）**：``mine == _RENEGADE`` 时**不查表**，走局面函数
    :func:`_renegade_hostility`（按存活力量均衡 + 护主护栏）——敌对值表里唯一一行不是常量
    的。返回值契约一字不变（``(max(H,0), max(−H,0))``、非负、和 ≤ 1），故 14 个调用点
    一行不改；未知座位走 :func:`_renegade_unknown_relation`（该行对剩余多重集求期望）。
    """
    if seat == view.seat:
        return 0.0, 1.0
    if not 0 <= seat < len(view.players):
        return 0.0, 0.0
    mine = view.players[view.seat].identity
    if mine is None:
        return 0.0, 0.0
    theirs = view.players[seat].identity
    if theirs is not None:
        if mine == _RENEGADE:
            # 内奸行（票 32）：局面函数，不查表。跨模式格子（友 / 敌）由它返回 0（中立）。
            hostility = _renegade_hostility(view, theirs)
            return max(hostility, 0.0), max(-hostility, 0.0)
        # 已亮明 ⇒ **查敌对值表**（表是"谁恨谁"的唯一真源，见 :data:`_HOSTILITY`）。
        relation = _hostility(mine, theirs)
        return (
            1.0 if relation == _ENEMY else 0.0,
            1.0 if relation == _ALLY else 0.0,
        )
    remainder = _unknown_identity_remainder(view)
    if remainder is None:
        return 0.0, 0.0
    remaining, unknown = remainder
    posterior = identity_model.joint_posterior(view)
    if posterior is not None:
        row = posterior.marginal(seat)
        order = identity_model.IDENTITY_ORDER
        if mine == _RENEGADE:
            # 内奸行仍是**局面函数**：边缘后验只换掉"剩余多重集均分"这一层权重，
            # ``H(→c)`` 的式子与护主护栏一字不动（逐值等于 ``_renegade_unknown_relation``
            # 在均匀权重下的读数）。
            balance = _renegade_balance(view)
            if balance is not None:
                enemy = 0.0
                ally = 0.0
                for index, candidate in enumerate(order):
                    hostility = _renegade_hostility_from_balance(
                        candidate.value, balance
                    )
                    enemy += row[index] * max(hostility, 0.0)
                    ally += row[index] * max(-hostility, 0.0)
                return enemy, ally
        else:
            enemies = _enemy_identities(mine)
            allies = _ally_identities(mine)
            # 迭代身份序（tuple）而不是 frozenset：源码纪律禁无序容器迭代。
            return (
                sum(
                    row[index]
                    for index, candidate in enumerate(order)
                    if candidate.value in enemies
                ),
                sum(
                    row[index]
                    for index, candidate in enumerate(order)
                    if candidate.value in allies
                ),
            )
    if mine == _RENEGADE:
        # 内奸行：该行对剩余多重集求期望（`|剩余| = 0` ⇒ (0, 0)，见函数本体）。
        return _renegade_unknown_relation(view, remaining)
    if unknown <= 0:  # pragma: no cover - 未知座位自己就是其中一个，防御分支
        return 0.0, 0.0
    enemies = _enemy_identities(mine)
    allies = _ally_identities(mine)
    return (
        sum(1 for identity in remaining if identity in enemies) / unknown,
        sum(1 for identity in remaining if identity in allies) / unknown,
    )


def _chosen_seats(action: Action) -> tuple[int, ...]:
    """这一次使用**被挑出来**的座位：``targets`` + 附带指定（借刀的 Bn）。

    借刀的"害"落在 Bn 上（逼谁去打谁），只读 ``targets``（持刀者 A）会把"逼敌人去打主公"
    评成正收益；关系项与主公 veto 因此都按这一份座位看。
    """
    return (
        *getattr(action, "targets", ()),
        *getattr(action, "designations", ()),
    )


def _hostile_card(card: CardRef) -> bool:
    """这张牌对目标是不是**有害**：伤害牌（:func:`_damage_card`）或有害锦囊。

    有害锦囊的牌名真源是 :data:`_NULLIFY_HARMFUL_TRICKS`（无懈那一族）：关系项与主公
    veto 都只按它分"有害 / 有益"，不另立第二张牌名表。
    """
    return _damage_card(card) or card.type in _NULLIFY_HARMFUL_TRICKS


def _is_lord_seat(view: PlayerView, seat: int) -> bool:
    """``seat`` 是不是**本人以外**的已亮明主公（座位层的事实，不含"谁不能打"）。

    读 ``PlayerPublic.identity``（投影已按"本人 / 主公 / 亮明 / 阵亡"裁过）。``==`` 不是
    ``is``：``PlayerPublic.identity`` 是 ``Identity`` 枚举成员（str 子类），而 :data:`_LORD`
    是同一个字面量的 ``str``；``is`` 在两者之间恒 False。
    """
    return (
        seat != view.seat
        and 0 <= seat < len(view.players)
        and view.players[seat].identity == _LORD
    )


def _renegade_lord_off_limits(view: PlayerView) -> bool:
    """内奸视角里"主公暂时不能打"的身份前提（`ai-view` 票 11）。

    本人坐内奸位**且存活人数 > 2**（主公与内奸之外还有别人）⇒ 主公一死立刻由反贼获胜：
    ``sgs.engine.victory`` 的主公死亡分支只在"存活集合恰为 ``{唯一内奸}``"时判内奸胜
    （同批内奸也死 / 无人存活这两格判主忠方）；**只要内奸之外还有别人活着就一律反贼胜**
    ——忠臣还活着也一样，反贼全灭也一样。故这一刀对内奸是自杀。

    存活人数 = 2（只剩主公与内奸）⇒ **不拦**：主公一死内奸独活即胜
    （``lord_dead_sole_renegade_survives``）——内奸必须留着这唯一一条赢法。

    牌层（:func:`_renegade_lord_veto_applies`）与座位层（:func:`_lord_is_vetoed_target`）
    共读这一处，别在两边各写一个 ``> 2``。
    """
    return (
        view.players[view.seat].identity == _RENEGADE
        and _alive_count(view) > 2
    )


def _lord_is_vetoed_target(view: PlayerView, seat: int) -> bool:
    """这次询问里，主公 ``seat`` 能不能被我当作目标（座位层，Q4 + 票 11）。

    - **主忠方**恒不能（Q4 的硬 veto）；
    - **内奸**只在还有别人活着时不能（:func:`_renegade_lord_off_limits`）；1v1 放开；
    - 反贼 / PvE（没有 ``lord`` 身份）不受约束。

    座位层的这一份给"计划"用：:func:`_wine_enables_kill` / :func:`_equip_setup_score`
    是在为**以后那一刀**做铺垫，若那一刀的目标会被 veto 摘掉，这口【酒】/ 这件装备就白出。
    牌层的那两份（:func:`_lord_veto_applies` / :func:`_renegade_lord_veto_applies`）还要看
    牌名与目标数档位，见它们本体。
    """
    if not _is_lord_seat(view, seat):
        return False
    return (
        view.players[view.seat].identity in _LORD_SIDE
        or _renegade_lord_off_limits(view)
    )


def _relation_term(view: PlayerView, seat: int) -> float:
    """``seat`` 当**我打出去的那张牌的目标**值多少：``_RELATION_FOCUS × (P敌 − P友)``。

    伤害牌（:func:`_score_attack`）与单体有害锦囊（:func:`_score_card_use`）**共用这一个
    函数**——同一个"打谁"的语义只留一处实现，别在两处各写一遍（票面的调用面收敛）。式子
    与 :func:`_luanwu_respond_value` / :func:`_score_distribute` 同形（``k × (敌 − 友)``），
    系数见 :data:`_RELATION_FOCUS`。

    自己 / 越界座位恒 ``0.0``：牌打在自己身上（【桃】/ 装备 / 判定区 / 闪电这类只对自己的
    牌）没有"对谁"这一说，别把自伤当成"打盟友"。

    **已明身份与未知座位走同一式子**：``(P(敌), P(友))`` 由 :func:`_identity_relation` 给，
    算不出时它返回 ``(0, 0)`` ⇒ 本函数也退回 0（与 I1 之前的行为一致）。未知座位的正负号
    由先验决定（P敌 > P友 ⇒ 正）——扣分不会把"不确定的席位"一起压死。
    """
    if seat == view.seat or not 0 <= seat < len(view.players):
        return 0.0
    enemy, ally = _identity_relation(view, seat)
    return _RELATION_FOCUS * (enemy - ally)


def _harmful_trick_relation(action: Action, view: PlayerView) -> float:
    """单体**有害**锦囊的关系项之和；其余锦囊（有益 / 自己 / 全体）恒 ``0.0``。

    修复的那一格：``_score_card_use`` 的非伤害分支原来一律走 :data:`_TRICK_VALUES` 的
    **常量分、完全不读身份** ⇒ 忠臣手里有【过河拆桥】就拆主公（实机 seed 7032）。

    牌名分类**复用无懈那一族**（:data:`_NULLIFY_HARMFUL_TRICKS`：拆 / 顺 / 乐 / 兵粮 /
    借刀 …）——"这张牌对目标是不是害"已经有唯一真源，此处不另立一张表。

    已经算过关系项的牌不在这里重算：伤害牌（含【决斗】/【南蛮】/【万箭】）由
    :func:`_score_attack` 逐目标接走，【火攻】有自己的 :func:`_score_fire_attack`；否则
    同一笔关系会被记两次。**附带指定**（借刀杀人的 Bn）也算被指定的座位：借刀"害"的是
    Bn，只读 ``targets``（持刀者 A）会把"逼敌人去打主公"评成正收益。
    """
    if not isinstance(action, UseCard):
        return 0.0
    card = action.card
    if card.type not in _NULLIFY_HARMFUL_TRICKS:
        return 0.0
    if _damage_card(card) or card.type == "fire_attack":
        return 0.0
    return sum(_relation_term(view, seat) for seat in _chosen_seats(action))


def _hostile_card_vetoes_the_lord(
    view: PlayerView, card: CardRef, targets: Sequence[int]
) -> bool:
    """有害牌 × **挑出来的**目标 × 目标含主公：两条主公 veto 共用的牌层判据（票 01 / 票 11）。

    - **有害牌**：:func:`_hostile_card`（伤害牌或有害锦囊）；
    - **挑目标**：目标集合由牌面**强制**的全体牌（万箭 / 南蛮 / 桃园 / 五谷，``ALL_ALIVE*``
      档）不算——使用者挑不了目标，取舍交给 :func:`_relation_term` 的逐目标期望差分；
    - **目标含主公**：``targets`` 是 ``_chosen_seats`` 的结果（含借刀的 Bn），逐座位问
      :func:`_is_lord_seat`——本函数只回答"打到的是不是主公"，**谁不能打**由两个调用方
      各自的身份前提给出（主忠方恒是 / 内奸还有他人存活时，见 :func:`_lord_veto_applies`）。
    """
    if not _hostile_card(card):
        return False
    if behavior_for(card).target_rule.count in (
        TargetCount.ALL_ALIVE,
        TargetCount.ALL_ALIVE_WITH_SELF,
    ):
        return False
    return any(_is_lord_seat(view, seat) for seat in targets)


def _renegade_lord_veto_applies(
    view: PlayerView, card: CardRef, targets: Sequence[int]
) -> bool:
    """内奸版主公 veto（`ai-view` 票 11）：还有他人存活时，敌意牌不许落在主公身上。

    实机（seed 1066672543218525911）：内奸在有反贼存活时对主公出【杀】，把主公打到 0 体力
    ⇒ 主公一死反贼立刻获胜，内奸自己什么都没赢到。根因是关系项压不住斩杀项：
    ``伤害底价 3 + 目标数 1 + 斩杀 6.5 − 关系 1.6667 = +8.83`` ⇒ 打得到就打。故与票 01 的
    主公 veto 同一形状：在**规则层**把这条候选摘到 :data:`_LORD_VETO_PENALTY`，不是再加权重。

    只多一条身份前提（本人是内奸、且还有别人活着，:func:`_renegade_lord_off_limits`）；
    牌名 / 目标档位 / 主公座位三份判据与主忠方共用 :func:`_hostile_card_vetoes_the_lord`。
    **不碰响应窗口**（借刀 / 决斗里被逼出牌是规则），也**不 veto 全体强制目标**（票 01 同一条）。
    """
    if not _renegade_lord_off_limits(view):
        return False
    return _hostile_card_vetoes_the_lord(view, card, targets)


def _lord_veto_applies(view: PlayerView, action: Action) -> bool:
    """主忠方 / 内奸在**出牌阶段挑目标**时，主公不可作为目标（Q4 / `ai-view` 票 11 的硬 veto）。

    四条边界（票面原文逐条落地）：

    - **主忠方**：本人是主公或忠臣（:data:`_LORD_SIDE`）⇒ 主公恒不可选。PvE 没有 ``lord``
      这个身份 ⇒ 恒不生效。
    - **内奸**：本人是内奸时挂在**同一格**，但只在还有别人活着时生效
      （:func:`_renegade_lord_veto_applies`）——1v1 要留给内奸"杀主公即胜"的唯一赢法。
      反贼不受此约束（杀掉主公正合其胜法）。
    - **有害牌**：伤害牌（:func:`_damage_card`）与有害锦囊（:data:`_NULLIFY_HARMFUL_TRICKS`）。
      给主公递牌 / 回血的**有益**牌不在此列（无中 / 桃 / 桃园 / 五谷 …），它们本来就该打在
      主公身上。**已知代价**：牌名层的"有害"分不出**效果**层的善意——【过河拆桥】拆掉主公
      判定区的【乐不思蜀】是保护，但它与拆主公手牌的**牌名、目标完全相同**，故一并被 veto
      与关系项压掉（票面第二条 D 判据要的正是"主公是唯一合法目标时不出【过河拆桥】"）。
      这一格的口径冲突登记在票 01 的 `## Answer`（台账 `ai-versions.md` 的 7004 那条把
      "忠臣拆主公的【乐】"记成可观察的好行为）；按效果拆细是 spec §2.3 给票 04/05 的事。
    - **挑目标**：目标集合由牌面**强制**的全体牌（万箭 / 南蛮 / 桃园 / 五谷，``ALL_ALIVE*``
      档）不在 veto 范围内——它们的目标使用者挑不了，取舍由 :func:`_relation_term` 的逐
      目标期望差分给出（票面："AoE 不需要新机制"）。单体 / 区间 / 附带指定的牌才是"挑"。

    只在 ``PLAY_PHASE`` 的打分器里调用（:func:`_score_play_phase`）：**不碰响应窗口**——
    【借刀杀人】逼你砍主公是规则，禁不掉（``_score_respond`` 一行不改）。
    """
    card = getattr(action, "card", None)
    if card is None:
        return False
    targets = _chosen_seats(action)
    if view.players[view.seat].identity in _LORD_SIDE:
        return _hostile_card_vetoes_the_lord(view, card, targets)
    return _renegade_lord_veto_applies(view, card, targets)


_HOSTILE_SEAT_STEPS = (
    "lijian:",
    "fanjian:",
    "liuli:",
    # yijiang-2011-chengong-masu 票 01：陈宫【明策】的第二目标——接收者要**对它使用一张【杀】**，
    # 故选敌人。接收者那一步（``mingce:receiver``）**不登记**：缺省的"帮盟友"恰好合理。
    "mingce:target",
    # yijiang-2011-chengong-masu 票 02：马谡【散谣】的目标步——对它造成 1 点伤害，故选敌人
    # （缺省会落进"帮盟友"）。
    "sanyao:",
    # xiuli-qiankun-1 票 02：孙茹【影箭】的目标步——这张虚拟【杀】打谁，故选敌人
    # （缺省会把"准备阶段白嫖的一张【杀】"砍向队友）。
    "yingjian:",
    # caochun-jie-wolong 票 01：曹纯【缮甲】的虚拟【杀】目标步（手写询问用**全限定** skill_id
    # ``hero.caochun.shanjia:seat``，与界大乔【国色】同一写法）——这张白嫖的【杀】打谁，故选敌人。
    "hero.caochun.shanjia:",
    # mo-guanyu 票 01 / 03：魔·关羽的座位步都指向**别人**——陷围火伤目标、鸷烈境
    # 强制出杀的目标 / 扩散给定的对象（让另一名角色拿凶）。不登记会落进"帮盟友"。
    "hero.mo_guanyu.",
    # M6 票 18：界华佗【除疠】（弃敌方的牌）与界华雄【势斩】（让敌方来决斗）的座位步；
    # 界吕布【利驭】的"受伤者指定决斗目标"也用全限定前缀（决定者是受伤者，他自己选）。
    "chuli:",
    "shizhan:",
    # bingshi-qi-dengai 票 01：势邓艾【急袭】的目标步（本回合成为过你牌目标、且是顺手牵羊
    # 合法目标的角色）⇒ 选敌人；不登记会落进「帮盟友」。
    "hero.shi_dengai.jixi:",
    "hero.jie_lvbu.liyu:",
    # sp1-fuwan-dingfeng 票 02：丁奉【短兵】的座位步选的是**额外挨一刀的人** ⇒ 选敌人；
    # 【奋迅】的目标步同理（把距离压到 1 是为了够着他）。
    "duanbing:",
    "fenxun:",
    # 界大乔【国色】（M6 票 17）的【乐不思蜀】目标：手写询问用**全限定** skill_id
    # （``hero.jie_daqiao.guose:seat``），故这里登记整段前缀，不另造第二套短 id 约定。
    "hero.jie_daqiao.guose:",
    # 神话再临-山包·邓艾 ☆【急袭】（shan-dengai 票 01）：座位步选的是"顺走谁的牌" ⇒ 敌人
    # （缺省会落进"帮盟友"的缺省分支）。
    "jixi:seat",
    # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】① 第 1 步"预测谁"——选一个**敌人**
    # 更可能出手；第 2 步（预测目标）不登记：缺省的"盟友 − 敌人"恰好合理。
    "jie_caozhen_sidi_predict:seat:0",
    # 攻心（票 01；界吕蒙 ☆ / 神吕蒙移动版共用）：看谁的牌 + 可能弃 / 置顶他的牌 ⇒ 对手。
    # 不登记会落进"帮盟友"的缺省分支（`docs/agents/ai-adaptation.md` §1 第 2 条点名的坑）。
    "gongxin:",
    # 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01）：看谁的牌 + 拿他一张 ⇒ 对手
    # （与【攻心】同一档；不登记会落进“帮盟友”）。
    "shangyi:",
    # 神甘宁【魄袭】（lei-shenganning 票 01）：看谁的牌 + 可能弃他四色各一 ⇒ 对手
    # （与【攻心】同一档；缺这条 AI 会挑盟友的牌来弃）。
    "poxi:",
    # 神甘宁【劫营】②（同票）：座位是**接下"营"的人**——他的回合末我要拿走其整副手牌，
    # 故这是"被指向的对手"那一档；落进帮助类会让 AI 把营送给盟友、回合末去抢盟友。
    "jieying:",
    # 谋攻篇-同包·谋刘赪（mou-gong-tong 票 01）：① 的两问都指向**对手**——虚拟【过河拆桥】
    # 拆敌方一张牌、虚拟【杀】砍敌方一刀；手写询问用全限定 skill_id
    # （``hero.mou_liucheng.lveying:target`` / ``...yingwu:target``），不登记会落进"帮盟友"。
    "hero.mou_liucheng.lveying:",
    "hero.mou_liucheng.yingwu:",
    # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】选项 1 的"选谁"——弃置**这个座位**的
    # 一张牌（你或伤害来源），故选敌人；不登记会落进"帮盟友"的缺省分支（弃自己的牌）。
    # 询问 id 带链轮号（``ganglie:whose:<k>``），前缀取短 id。
    "ganglie:",
    # 群英包·「锋势」陆逊【谦逊】（qunying 票 01）：座位步都指向**别人**——
    # 「②移动场上一张牌」的**目的地**放到另一名角色那里；「①视为使用」的目标同样是敌人。
    # 不登记会落进"帮盟友"的缺省分支。
    # 票 03b 起效果② 的"目的地"是流水线的 ``to`` 步（询问名 ``qianxun:to``，短 id 前缀），
    # 手写的 ``:target`` / ``:targets`` 仍是全限定 id ⇒ **两条前缀都登记**（只留全限定会
    # 让流水线那一步落回"帮盟友"）。
    "qianxun:",
    "hero.qunying_luxun.qianxun:",
    # 群英包·「锋势」祢衡【舌剑】（qunying 票 05）：手写询问的**目标步**（虚拟雷【杀】打谁）——
    # 全限定 id ``hero.qunying_niheng.shejian:target``，不登记会落进"帮盟友"的缺省分支。
    "hero.qunying_niheng.shejian:",
    # 风包夏侯渊【神速】（票 01）：每张虚拟【杀】的**目标**——手写询问用全限定 skill_id
    # （``hero.xiahouyuan.shensu:target:0/1``），不登记 AI 会拿【杀】打队友。
    # 界沮授移动版【渐营】②（yijiang-2014-round2 票 01 / W3；票 18 迁进流水线）：产物是
    # 【杀】家族时，第 3 步选的是**这张【杀】打谁** ⇒ 敌人。不登记会落进"帮盟友"的缺省
    # 分支（AI 拿【杀】打队友）。**登记短 id 前缀**：票 18 起这一问是流水线第 3 步，AI 按
    # ``<短技能 id>:<步骤键>``（:func:`_fill_activation` 的拼法）估值，引擎发的询问名也是
    # 同一口径（``flow._flow_option_id`` 从全限定 id 派生短 id）。此前那条全限定
    # ``hero.jie_jushou_mobile.jianying.target`` 是"提交点后手写一问"的 id，已随票 18 删除。
    "jianying:",
    "hero.xiahouyuan.shensu:",
    # 界夏侯渊【神速】（jie-feng-batch2 票 01）：同一手写询问、同一前缀陷阱
    # （``hero.jie_xiahouyuan_mobile.shensu:target:<项号>``）。
    "hero.jie_xiahouyuan_mobile.shensu:",
    # 夏侯霸 ☆【神速】（sp1-xiahouba 票 01）：与夏侯渊同一份手写选目标询问，全限定 id
    # 换成 ``hero.xiahouba.shensu:target:0/1``。
    "hero.xiahouba.shensu:",
    # 夏侯霸 ☆【挑衅】（sp1-xiahouba 票 01）：流水线座位步选的是「被挑衅的人」（他要么
    # 挨一张【杀】、要么丢一张牌），询问名 = 短 id 前缀（``taoxin:seat``）。不登记会落进
    # "帮盟友"的缺省分支。
    # shanbao-jiangwei 票 01（父代理复核）：sp1-xiahouba 批**只写了上面这条注释、漏了这一行**
    # ⇒ 夏侯霸的 AI 一直挑盟友当挑衅目标；姜维【挑衅】短 id 相同，这一行同时覆盖两者。
    "taoxin:",
    # 张角移动版【雷击】（feng-zhangjiao 票 01）：座位步选的是**被判定者**（也就是挨 2 点
    # 雷电伤害的人）——不登记会落进"帮盟友"的缺省分支，AI 会给队友判一次、白打队友。
    "hero.zhangjiao_mobile.leiji:",
    # 界张角移动版【雷击】（jie-feng-batch2 票 02）：同一手写座位步，同一档。
    "hero.jie_zhangjiao_mobile.leiji:",
    # 典韦移动版【强袭】（huo-dianwei-mobile 票 01）：选的是**挨 1 点伤害的人**——不登记
    # AI 会把【强袭】的伤害砸在队友身上。
    "hero.dianwei_mobile.qiangxi:",
    # 界典韦移动版【强袭】（jie-huo-dianwei 票 02）：同一手写座位步、同一档（可反复发动 ⇒
    # 第二个目标仍然挑敌人；不登记会把后几发砸到队友身上）。
    "hero.jie_dianwei_mobile.qiangxi:",
    # 背水批·票 01 陈武董袭【奋命】：座位步选的是「横置**谁** / 拿谁的牌」——未横置时
    # 横置敌人（给属性伤害铺路）、已横置时拿敌人一张牌。不登记会落进"帮盟友"的缺省分支
    # （去横置队友 / 偷队友的牌）。流水线座位步的询问名 = 短 id 前缀（``fenming:seat``）。
    "fenming:",
    # 谋攻篇-能包·谋关羽【武圣】②（mou-gong-neng-zhangliao-guanyu 票 04）：选的是"我要
    # 连续打的人"（对其出杀无距离无次数）⇒ 挑敌人。询问名 = 短 id 前缀（``wusheng:seat``）；
    # 标 / 界【武圣】没有座位步，同一前缀对它们无影响。
    "wusheng:",
    # 谋攻篇-能包·谋张辽【登锋】（mou-gong-neng-zhangliao-guanyu 票 01）：座位步选的是
    # **被卸装的那个人**（选项 1 / 背水会把其装备收回其手牌，选项 2 与它无关）⇒ 挑敌人。
    # 不登记会落进"帮盟友"的缺省分支（把队友的装备还给他）。
    "dengfeng:",
    # 谋攻篇-知包·谋田豫【震袭】（背水批·票 02）：两问都指向**对手**——"其"是这张【杀】的
    # 目标（敌人），"目的地"那一步把对手的场上牌挪走 / 挪给自己。不登记会落进"帮盟友"分支。
    "hero.mou_tianyu.zhenxi:",
    # 始计篇-勇包·神马超（shiji-yong-shenmachao 票 01）：【霆威】"选择一名目标角色"（要挨
    # 四项里挑出来的损失）与【寂灭】的座位步（挨体力上限值的伤害）都指向**对手**——
    # 手写询问用全限定 id（``hero.shen_machao.tingwei:target``），流水线座位步用短 id
    # （``jimie:seat``）⇒ 两条前缀都登记。不登记会落进"帮盟友"分支（拿寂灭砸队友）。
    "hero.shen_machao.tingwei:",
    "jimie:",
    # 荀彧【驱虎】（huo-taishici-xunyu 票 02）：赢段的座位步选的是**挨 A 的 1 点伤害的人**
    # （全限定 skill_id `hero.xunyu.quhu:receiver`）——不登记会落进"帮盟友"的缺省分支。
    "hero.xunyu.quhu:",
    # 朱儁【佯解】（zhujun 票 01 §1.8）：第 1 步选的是**拼点对象**（敌人），第 3 步选的是
    # "令谁视为对 A 使用火【杀】"（A 挨打 ⇒ 也是对手方向）。两步都落在同一个全限定前缀下
    # （``hero.zhujun.yanjie:seat`` / ``...:user``）；不登记会落进"帮盟友"分支，AI 会挑
    # 队友去砍另一个队友。
    "hero.zhujun.yanjie:",
    # 鲁肃【缔盟】（jushou-lusu 票 02，Q6 = A）：两步座位步选的是**被交换手牌的两名角色**
    # ——收益方向是"把敌人的手牌换给队友"，落进帮助类会让 AI 帮敌人换出一手好牌。
    "hero.lu_su_mobile.dimeng:",
    # 兵势篇-节包·势赵云【武翊】①（bingshi-jie 票 01）：清单唯一一步选的是**这张虚拟【杀】
    # 打谁** ⇒ 对手。不登记会落进"帮盟友"的缺省分支（AI 拿【杀】打队友）。
    "wuyi:",
    # 自制包·韬·曹操【倡义】（tao-caocao 票 01）：段 4-2 选的是**挨 1 点伤害的人**
    # （全限定 skill_id `hero.tao_caocao.changyi:target`）——不登记 AI 会把伤害砸在队友身上。
    "hero.tao_caocao.changyi:",
    # 自制包·锋·于禁（feng-yujin 票 01）：【节钺】的座位步 = "让谁交牌给你"（对手）；
    # 【定乱】的座位步 = "展示谁的牌"（标记让那些牌不能当【杀】⇒ 对手）。
    "jieyue:seat",
    "dingluan:seat:",
    # 孙坚移动版【英魂】（lin-batch 票 02，Q6 = A）：座位步选中的是"被令摸牌再弃牌"的人
    # ——摸 X 弃 1 是**送牌**，故这条技能只能固定一个方向：不登记就落进"帮盟友"分支，
    # 1V1 里会把牌塞给敌人（资敌）。登记为对手 + 选项 2 正分 = 至少永不资敌。
    "yinghun:",
    # 曹丕移动版【放逐】（lin-batch2 票 01，Q7 = A，`docs/agents/ai-adaptation.md` §1 已知坑二）：
    # 座位步选中的是"被翻面再摸 X 张"的人 —— 翻面 = **跳过其整个下个回合**（控场收益），
    # X 张是给它的补偿。不登记就落进"帮盟友"分支：AI 会把队友翻面、白送它一个回合的牌，
    # 纯自伤。1V1 下唯一其他座位就是敌人，登记为对手即正确方向。
    "fangzhu:",
    # 【激将】的「出牌阶段主动使用【杀】」侧（yijiang-2014-round2 票 20）：清单唯一一步
    # 选的是**这张【杀】的目标** ⇒ 对手。不登记就落进"帮盟友"分支：AI 会拿盟友代打的
    # 【杀】去打另一个盟友。前缀 = 短技能 id（票 18 起的拼法 ``<短 id>:<步骤键>``）。
    "jijiang:",
    # 贾诩移动版【乱武】（lin-batch2 票 03，Q9 = B）：并列最近时**先选**的座位就是那张
    # 【杀】的额定目标（挨打的人）。不登记就落进"帮盟友"分支：AI 会先把队友选成目标，
    # 再在下一问按敌我给分放弃 ⇒ 白失 1 点体力（比"能打敌人却失血"更差）。
    # 全限定前缀，与手写的 ``hero.jiaxu_mobile.luanwu:target`` 同源。
    "hero.jiaxu_mobile.luanwu:",
    # 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）：三条技能的手写座位步都指向**对手**——
    # 星魂的展示者（随后挨其中的【杀】）、天涛的"被逐座弃牌者"（弃他的牌、还可能让他失去体力）、
    # 神霈的雷电伤害目标。不登记就落进"帮盟友"分支：AI 会把【杀】打向队友、弃队友的牌、
    # 电自己的队友。
    "hero.shen_jiangwei.xinghun:",
    "hero.shen_jiangwei.tiantao:",
    "hero.shen_jiangwei.shenpei:",
    # 一将成名-2013·满宠【峻刑】（yijiang-2013-manchong-caochong 票 01）：座位步选的是**被令二选一
    # 的人**（弃 1 张或翻面），属被指向的对手；不登记会落进"帮盟友"分支（逼队友弃牌 / 翻面）。
    "junxing:",
    # SP武将组10·张翼【执义】（sp10-zhangyi 票 01）：那张虚拟【杀】打谁 ⇒ 选敌人。
    # 全限定前缀（手写 `ask_option` 的 id 是 `hero.zhangyi.zhiyi:seat`），与界【仁德】的
    # `hero.jie_liubei.rende:target` 同一写法；不登记会落进"帮盟友"分支（把这张白嫖的
    # 【杀】砍向队友）。
    "hero.zhangyi.zhiyi:",
    # SP武将组3·SP蔡文姬【默识】（sp3-caiwenji 票 01）：产物（复制的那张基本牌 / 普通锦囊）
    # 打谁 ⇒ 敌人。前缀盖 `...:target:1` / `...:target:2` 与借刀的 `...:designation:1/2`；
    # 不登记会落进"帮盟友"分支（把复制出来的【杀】/【决斗】指向队友）。
    "hero.caiwenji_sp.moshi:target",
    "hero.caiwenji_sp.moshi:designation",
    # SP武将组2·移动版·诸葛恪移动版【黩武】（sp2-zhugeke 票 01）：座位步选的是**挨 1 点
    # 伤害的人** ⇒ 对手。前缀 = 流水线名（``duwu:seat``）。不登记会落进"帮盟友"分支：
    # AI 会把【黩武】的伤害砸在队友身上、还白弃 X 张牌。
    "duwu:",
    # 一将成名-2012·荀攸【奇策】（2026-12-23）：牌名选出来的普通锦囊打谁 / 借刀的 Bn 选谁 ⇒
    # 被指向的对手（与 SP蔡文姬【默识】的 `:target` / `:designation` 同一写法）。
    "hero.xunyou.qice:target",
    "hero.xunyou.qice:designation",
    # 兵势篇-节包·势桓阶（2026-12-23）：【共谋】的座位是换手牌 / 授予的对象（选敌人更常见）；
    # ☆【奇策】与荀攸共用牌名 / 目标机制，目标与借刀指定同样是"被指向的对手"。
    "hero.shi_huanjie.gongmou:seat",
    "hero.shi_huanjie.qice:target",
    "hero.shi_huanjie.qice:designation",
)
"""座位步的**语义分组**：这些步骤里的座位是"被指向的对手"，其余（治疗 / 给牌）是"被帮助的人"。

键 = 执行器发的 ``skill_id`` 前缀（``lijian:victim`` / ``fanjian:seat`` / ``liuli:seat`` …）。
【流离】（票 08 起走 ``PickSeats``）的座位是"把【杀】转嫁给谁"，属被指向的对手——**必须**
登记在这里：不登记就落进"帮助类"，AI 会系统性地把【杀】转给盟友（迁移前是均匀分值的
隐藏槽，至少是随机挑），比随机还差。

**转化技的目标步不在这里手抄**（W4-fix-6，D.1）：它们由**清单来源**派生——询问把
``transform_preactivations`` 的键交给 :func:`_fill_activation`（``conversion=True``），
而清单本身由技能声明渲染。于是第五条转化技自动落进"被指向的对手"分支，不会静默变成
"帮盟友"（旧实现用四条字面 id：``wusheng`` / ``longdan`` / ``guose`` / ``serpent_spear``）。
"""

_STOLEN_CARD_SEAT_STEPS = ("tuxi:", "mou_tuxi:")
"""座位步的第三类：**从对方手里拿走一张牌**（M6 票 01 的【突袭】）。

与"被指向的对手"不同：拿走一张牌对**任何人**都是可得收益（敌人的代价更高、盟友只是
队内转移），故每个非自己座位都给正分、敌人更高。不把 ``Pass`` 当更优——发动了却一张
不拿是纯亏（还放弃了摸牌），所以 ``"tuxi:"`` 不能落进"帮助类"的默认 0 分里。
"""

_STOLEN_CARD_SEAT_VALUE = 1.0
"""【突袭】座位步：非敌人也值一张牌（估算，不做收益模型调参）。"""

_YIJI_GIVE_STEP = "yiji:give:"
"""【遗计】"把这些牌交给谁"的座位步（票 24 / D3）。

与上面两类都不同：**给自己 = no-op**——这批牌是从牌堆顶亮出来、直接交出去的，交给自己
等于没有交出（``_yiji`` 的移动只是把亮牌移进自己的手牌），故记 :data:`_YIJI_SELF_GIVE_VALUE`
而不是帮助类的 ``+2``。其余座位仍按帮助类 ``2·(P(友) − P(敌))``：盟友正、敌人负。
前缀与 `damage_after._yiji` 的询问名 ``yiji:give:<点号>:<轮号>`` 同源（票 24 不另造短 id）。
"""

_YIJI_SELF_GIVE_VALUE = 0.0
"""【遗计】交给自己的估值：0（no-op）；低于任何正分的盟友、高于任何负分的敌人。"""


def _score_seat_option(
    query: Query,
    choice: str,
    *,
    skill_id: str | None = None,
    conversion: bool = False,
) -> float:
    """座位选项的敌我估值：帮助类避开敌人、决斗类瞄准敌人，``self`` 恒是好的帮助对象。

    票 03 起【结姻】/【青囊】/【离间】的座位改由步骤询问；若一律 0 分，AI 会在友敌之间
    掷硬币（候选次序修复后胜率掉到 50% 的正是这个短板）。

    ``skill_id``（W4-4）：预发动填表时答案不在 ``SELECT_OPTION`` 询问上（复合动作一次
    提交），故由调用方把"这一步属于哪条技能"（``<短 id>:<步骤键>``）显式传进来；逐步
    应答仍缺省读询问自带的 ``skill_id``。

    ``conversion``（W4-fix-6，D.1）：这一步来自**转化技清单**（``transform_preactivations``）
    ⇒ 座位是转化牌的目标（【杀】/【乐不思蜀】都指向对手）。判据由**清单来源**派生，
    不手抄技能 id，第五条转化技因此不会再静默落进"帮盟友"分支。

    **敌友按 ``(P(敌), P(友))`` 加权**（I1，票 21）——三类座位步各自是一条线性插值，故已明
    身份的 0/1 与票 21 之前逐字节一致，未知身份才从"中性 0"变成配比后验：
    指向对手 ``2·P(敌)``；偷牌 ``1 + 1·P(敌)``（对任何人都有收益，敌人更高）；帮助类
    ``2·(P(友) − P(敌))``（自己恒 +2，已明敌人 −2）。**不硬判**：P 只做幅度。

    【遗计】的"交给谁"（票 24，D3）是帮助类的一个**例外**：交给自己 = no-op（0 分），
    其余仍按帮助类——见 :data:`_YIJI_GIVE_STEP`。
    """
    view = query.view
    try:
        seat = int(choice.removeprefix(_SEAT_PREFIX))
    except ValueError:  # pragma: no cover - 座位步的选项恒是 seat:N
        return _item_score("不是座位选项", 0.0)
    if not 0 <= seat < len(view.players):
        return _item_score("座位越界", 0.0)
    enemy, ally = _identity_relation(view, seat)
    skill = (
        str(skill_id)
        if skill_id is not None
        else str(getattr(query, "skill_id", "") or "")
    )
    if conversion or skill.startswith(_HOSTILE_SEAT_STEPS):
        return _item_score("敌对座位", _SEAT_TARGET_VALUE * enemy)
    if skill.startswith(_STOLEN_CARD_SEAT_STEPS):
        return _item_score(
            "偷牌座位",
            _STOLEN_CARD_SEAT_VALUE
            + (_SEAT_TARGET_VALUE - _STOLEN_CARD_SEAT_VALUE) * enemy,
        )
    if skill.startswith(_YIJI_GIVE_STEP) and seat == view.seat:
        return _item_score("遗计交给自己", _YIJI_SELF_GIVE_VALUE)
    return _item_score("帮助座位", _SEAT_TARGET_VALUE * (ally - enemy))


def _score_hero_card_option(query: SelectOptionQuery, choice: str) -> float:
    """展示**武将牌**的一次选项询问里，一行选项的分值（票 07；票 02 §4.2 B5）。

    判据只读询问自带面，**不碰数据表 / 技能表**（本模块的可见性硬约束）：

    - ``choice`` 在 :attr:`SelectOptionQuery.disabled` 里 ⇒ :data:`_ILLEGAL_PENALTY`。
      候选里本来就没有置灰项（引擎已剔除），这条是**防御性分支**：真被硬塞进来也绝不选。
    - 在 :attr:`SelectOptionQuery.option_texts` 里有文本 ⇒ **技能自己的效果行**（选项 2
      那种"摸 X 张"的动态文案由引擎算）⇒ :data:`_HERO_CARD_EFFECT_VALUE`。
    - 没有文本 ⇒ **武将牌上的一条技能**（名字 / 描述由投影从数据表派生）⇒
      :data:`_HERO_CARD_SKILL_VALUE`。

    具体技能的选项 id 若在 :data:`_OPTION_VALUES` 里登记过，那条**先**命中（调用方按
    先查表、再回落到本函数），故一将一票可以改自己那几个 id 的相对次序。
    """
    if choice in query.disabled:
        return _item_score("置灰（非法）选项", _ILLEGAL_PENALTY)
    if choice in query.option_texts:
        return _item_score("技能效果行", _HERO_CARD_EFFECT_VALUE)
    return _item_score("武将牌上的一条技能", _HERO_CARD_SKILL_VALUE)


_YINGHUN_OPTION_SKILLS: frozenset[str] = frozenset(
    {"hero.sunjian_mobile.yinghun", "hero.sunce.yinghun", "hero.jie_sunce.yinghun"}
)
"""【英魂】的选项步（「令其摸X弃一 / 令其摸一弃X」）：估值取决于**上一步选中的目标**。

三个载体（孙坚移动版 / 孙策 ☆ / 界孙策 ☆）共用同一条段机与同一对选项 id，故按**技能 id**
登记（先例 = :data:`_PINDIAN_SKILLS`）。座位步已登记为敌对（`_HOSTILE_SEAT_STEPS` 的
``"yinghun:"``），故没有 ``prior`` 时仍按旧常量（选项 2 略高）；有 ``prior`` 时按"目标是谁"
两向给分（用户 2026-12-10：X ≥ 2 时对友「摸 X 弃一」、对敌「摸一弃 X」）。
"""

_YINGHUN_DRAW_X = "yinghun_draw_x_discard_one"
_YINGHUN_DRAW_ONE = "yinghun_draw_one_discard_x"


def _yinghun_option_value(query: SelectOptionQuery, choice: str) -> float | None:
    """按 X 与目标关系给【英魂】的选项打分；``None`` = 这一问读不到前提、交回旧常量表。

    前提三条：``query.prior`` 里有座位步的答案（``"seat"``）、X = 已损失体力值 ≥ 2、
    这种关系不是"读不到"（敌我都没有明确值 ⇒ 交回旧表 = 保守的控场方向）。
    X = 1 时两项同后果 ⇒ 也交回旧表（不假装能分辨）。
    """
    prior = getattr(query, "prior", None) or {}
    seated = tuple(prior.get("seat") or ())
    if not seated:
        return None
    me = _me(query.view)
    x = me.hp_max - me.hp
    if x < 2:
        return None
    enemy, ally = _identity_relation(query.view, int(seated[0]))
    if ally > enemy:
        return float(x - 1) if choice == _YINGHUN_DRAW_X else -float(x - 1)
    if enemy > ally:
        return float(x - 1) if choice == _YINGHUN_DRAW_ONE else -float(x - 1)
    return None


def _mo_guanyu_marker_count(view: PlayerView, seat: int, name: str) -> int:
    """``seat`` 身上名为 ``name`` 的公开标记总数（魔·关羽的“凶”/“鸷烈境”读口）。"""
    if not 0 <= int(seat) < len(view.players):
        return 0
    return sum(
        int(getattr(marker, "count", 0))
        for marker in getattr(view.players[int(seat)], "markers", ())
        if getattr(marker, "name", "") == name
    )


def _mo_guanyu_duqin_option_value(
    query: SelectOptionQuery, choice: str
) -> tuple[str, float]:
    """毒侵的两项支付：返回 ``(分项名, 分值)``；低血优先弃牌保命，高位时失 1 体换“凶”
    的代价由 HP + 已有凶估。分项由调用方 :func:`_item_score` 记进 trace（与【英魂】
    同姿态：委托函数只给数值，累加器仍留在 ``_score_*`` 体内）。"""
    me = _me(query.view)
    if choice == "duqin:discard":
        return ("毒侵：弃一张手牌", 1.0)
    own_xiong = _mo_guanyu_marker_count(query.view, query.view.seat, "凶")
    if me.hp <= 2:
        value = -3.0
    else:
        value = 0.6 - 0.2 * min(own_xiong, 3)
    return ("毒侵：失 1 体得 1 凶", value)


def _shi_dengai_tuntian_point_value(query: Query, choice: str) -> float:
    """【屯田】② 的 X 档估值（bingshi-qi-dengai 票 01）：每点换一张红桃，3/5/7 过【凿险】门槛。"""
    try:
        amount = int(str(choice).removesuffix(" 点"))
    except ValueError:
        return 0.0
    if amount <= 0:
        return 0.0
    total = Score()
    total.add("红桃牌", float(amount))
    total.add("蓄力点代价", -_SIZI_AI_POINT_COST * float(amount))
    discard = {card.name for card in query.view.discard}
    if amount >= 3 and "无中生有" in discard:
        total.add("凿险奖励", 2.2)
    if amount >= 5 and "无懈可击" in discard:
        total.add("凿险奖励", 1.6)
    if amount >= 7 and "五谷丰登" in discard:
        total.add("凿险奖励", 1.8)
    return total.finish()


def _score_select_option(query: Query, action: Action) -> float:
    """``SELECT_OPTION``：座位步按敌我估值、其余按特征表贪心；未知选项一律 0。

    「取消一次已发动的技能」（发动后流水线里的 ``Pass``）是例外：给它一个惩罚，
    否则 AI 会在座位步挑「取消」，再回头重新发动同一条技能 —— 空转（见
    :func:`_is_committed_skill_step`）。

    **展示武将牌**的询问（票 07：``hero_card`` 非 None）多一档：两行都是正收益、
    但"获得一个技能"与"技能自己的效果"各有估值（:func:`_score_hero_card_option`）。
    与既有口径同一个优先序：``_OPTION_VALUES`` 的显式登记**先**命中，没登记才回落到
    武将牌的通用估值——一将一票因此不需要改共享打分器。
    """
    assert isinstance(query, SelectOptionQuery)
    if not isinstance(action, SelectOption):
        penalty = _ABORT_SKILL_PENALTY if _is_committed_skill_step(query) else 0.0
        return _item_score("不选（可能是撤销已发动的技能）", penalty)
    if action.choice.startswith(_SEAT_PREFIX):
        return _score_seat_option(query, action.choice)
    if query.skill_id in _YINGHUN_OPTION_SKILLS:
        yinghun = _yinghun_option_value(query, action.choice)
        if yinghun is not None:
            return _item_score("英魂：按已损失体力与目标关系", yinghun)
    if str(getattr(query, "skill_id", "") or "").startswith(
        "hero.mo_guanyu.duqin:"
    ):
        item_name, item_value = _mo_guanyu_duqin_option_value(query, action.choice)
        return _item_score(item_name, item_value)
    if str(getattr(query, "skill_id", "") or "").startswith(
        "hero.shi_dengai.tuntian:amount"
    ):
        return _item_score(
            "屯田：X 点", _shi_dengai_tuntian_point_value(query, action.choice)
        )
    registered = _OPTION_VALUES.get(action.choice)
    if registered is not None:
        return _item_score("登记过的选项", _option_value(query, action.choice))
    if query.hero_card is not None:
        return _score_hero_card_option(query, action.choice)
    return _item_score("未登记选项（保守 0 分）", 0.0)


def _option_value(query: Query, choice: str) -> float:
    """一个**非座位**选项 id 的分值（:data:`_OPTION_VALUES` + 手牌前提；票 09）。

    唯一口径的第二个维度：登记值之外还要看**这一刻填不填得出后续**。今天只有一条
    （:data:`_HAND_REQUIRED_OPTIONS` 的界【遗计】「交给别人」）：0 手牌时它没有合法
    后续（见该表的说明），按 :data:`_NO_HAND_OPTION_PENALTY` 记负分 ⇒ 回落到
    「留给自己」。手牌张数是**公开信息**（``view.players[].hand_count``），不读牌面，
    故这条判据不越过本模块的可见性硬约束。
    """
    value = _OPTION_VALUES.get(choice, 0.0)
    if choice in _HAND_REQUIRED_OPTIONS and _me(query.view).hand_count <= 0:
        return _NO_HAND_OPTION_PENALTY
    return value


def _option_choice_value(query: Query, choice: str) -> float:
    """多选面里**单个选项**的分值（``_score_select_options`` 与自建集合共用的唯一口径）。

    座位选项（``seat:N``）走 :func:`_score_seat_option` 的敌我估值——【秉壹】这类"令若干
    角色各摸一张"的座位多选面因此知道该帮谁；其余选项走 :func:`_option_value`
    （登记表 + 手牌前提；没登记 = 0 分，保守方向）。
    """
    if choice.startswith(_SEAT_PREFIX):
        return _score_seat_option(query, choice)
    return _option_value(query, choice)


def _score_select_options(query: Query, action: Action) -> float:
    """``SELECT_OPTIONS``（多选选项；jie-feng-batch2 票 01a）：按**勾中的项逐个**求和。

    与 :func:`_score_select_option` 同一条口径（单选项的估值只有 :func:`_option_choice_value`
    一处），``Pass`` 按"取消已发动的技能"罚分。空集是一条合法候选（= 什么都不做），它的
    分数恒为 0 ⇒ 与"放弃"同价时按候选序取前面的那条，也就是空集——这是**保守**方向
    （不做额外的事），符合多选面的超时兜底。
    """
    assert isinstance(query, SelectOptionsQuery)
    if not isinstance(action, SelectOptions):
        penalty = _ABORT_SKILL_PENALTY if _is_committed_skill_step(query) else 0.0
        return _item_score("不选（可能是撤销已发动的技能）", penalty)
    total = Score()
    # 见 `_score_discard`：``sum`` 的补偿求和与逐项累加在末位会差 1 ulp，parity 要求保留。
    if action.choices:
        total.add(
            "选项",
            sum(_option_choice_value(query, choice) for choice in action.choices),
        )
    else:
        total.add("空集（什么都不做）", 0.0)
    return total.finish()


_DYNAMIC_POOL_SEAT_STEPS: frozenset[str] = frozenset(
    {
        # 【除疠】"势力各不相同的其他角色"：池按**已选**收缩（`skills.active._chuli_targets`）。
        "chuli:seat",
    }
)
"""池**按已选收缩**（除"排除已选"之外还有别的约束）的座位步（键 = ``<短 id>:<步骤键>``，
由 :func:`~sgs.state.step_option_key` 现拼，与 ``SELECT_OPTION`` 的 ``skill_id`` 同形）。

清单 / 不枚举面给的是**首问快照**：引擎的 ``pool(chosen)`` 在选人过程中会变窄（除疠的
势力互异），而 AI 手里只有"第一问能选谁"。故这些步骤 AI 必须自己按**公开事实**再收窄
（势力是公开信息，见 :func:`_distinct_kingdom_options`），否则它会把一条服务端不会铺出来的
集合交上去——引擎按前缀池复核后整步取消（零副作用），人类看起来就是"发了技能什么都没发生"。

**登记表**（`docs/agents/ai-adaptation.md` §4「维护责任表」的那一行）：列在这里的键必须是
**真实存在、且池真的随已选收窄**的座位步——由
``tests/test_ai_adaptation.py::test_every_dynamic_pool_seat_step_is_a_real_contracting_step``
机械核（新技能出现这种池而不登记 ⇒ 上面那句"发了技能什么都没发生"会静默回来）。

与 :data:`_HAND_REQUIRED_SEAT_STEPS` 同一姿态：判据只读公开的 ``PlayerView``，不读暗牌、
不查状态。
"""


def _distinct_kingdom_options(
    view: PlayerView, options: tuple[str, ...]
) -> tuple[str, ...]:
    """**每个势力只留第一个**座位（按选项原序）：动态池座位步的公开事实收窄。

    名单按座位序保留 ⇒ 这份名单的**任意子集**都还能按原序从真池里一步步拼出来（与引擎
    执行器的前缀复核同一条判据）；势力未知（``None``）的座位自成一组，不猜。
    """
    seen: set[object] = set()
    kept: list[str] = []
    for option in options:
        seat = int(str(option).removeprefix(_SEAT_PREFIX))
        kingdom = view.players[seat].kingdom if 0 <= seat < len(view.players) else None
        if kingdom in seen:
            continue
        seen.add(kingdom)
        kept.append(option)
    return tuple(kept)


def _assembled_option_set(query: SelectOptionsQuery) -> SelectOptions:
    """**不枚举档**多选面：AI 自己拼一个合法集合（yijiang-2014-round2 票 21）。

    这一档的 ``legal_actions`` 只有一条**骨架**（``options`` 序的前 ``min_selected`` 个），
    候选里**没有**真正的答案集合 ⇒ AI 不能"挑候选"，得按同一个谓词自己构造：

    - **池** = ``options`` 去掉 ``disabled``（引擎只把可选项当合法成员）；
    - **估值** = 逐项 :func:`_option_choice_value`（座位走敌我 / 帮盟友那一套），降序取
      **正分**项、至多 ``max_selected`` 个——【秉壹】"令至多 N 名角色各摸一张"因此给自己与
      盟友、不资敌；
    - **下限**：不足 ``min_selected`` 时按同一排名补（副作用最小的）项，绝不交一条越界集合；
    - **次序** = 询问 ``options`` 的**原序**（常规结算顺序；用户 2026-11-09 的裁定：默认按
      常规结算顺序，"依次"要有技能明说才另开一档）——打分排名只决定**选谁**，不决定次序。
    - **池按已选收缩的步骤**（票 13 的【除疠】）先按 :func:`_distinct_kingdom_options` 收窄：
      询问只带**首问**那一份池，真正的约束（势力互异）不在 ``options`` 里。

    池与上限读引擎的**同一份派生**（``sgs.effects.usable_options`` / ``cap_of``，谓词的另一
    半）：构造器的 ``cap`` / ``floor`` 因此天然落在 ``is_legal_option_set`` 的区间内——构造器
    不该产出非法集合，越界即打分 / 构造的编程错误（这里**不**再拿 assert 兜一遍：``-O`` 下
    断言会被剥掉，兜不住任何东西）。上限的第二次夹取**只**发生在收窄过的那一档（见下）。
    """
    options = usable_options(query)
    cap = cap_of(query)
    if str(query.skill_id) in _DYNAMIC_POOL_SEAT_STEPS:
        options = _distinct_kingdom_options(query.view, options)
        # 上限跟着**收窄后**的池：``cap_of`` 已按"可选项数"封顶，但那一份是收窄**前**的
        # 池 ⇒ 这里再按实际构造的池夹一次（只有这一档会真的变窄；别的询问上它是恒等，
        # 故不把全局口径改掉——票 13 的裁定只覆盖"池按已选收缩"的步骤）。
        cap = min(cap, len(options))
    ranked = sorted(
        (-_option_choice_value(query, option), index, option)
        for index, option in enumerate(options)
    )
    picked = [option for negated, _index, option in ranked if negated < 0][:cap]
    floor = min(int(query.min_selected), cap)
    if len(picked) < floor:
        chosen = set(picked)
        for _negated, _index, option in ranked:
            if len(picked) >= floor:
                break
            if option not in chosen:
                picked.append(option)
                chosen.add(option)
    chosen = set(picked)
    choices = tuple(option for option in options if option in chosen)
    return SelectOptions(choices=choices, answers_seq=query.seq)


# ---------------------------------------------------------------------------
# 预发动填表（W4-4）：读清单、复用现有打分器填一个复合动作
# ---------------------------------------------------------------------------


def _visible_cards(view: PlayerView) -> dict[int, tuple[CardRef, int]]:
    """本视角里**看得到牌面**的实体牌 → ``(牌面, 归属座位)``。

    自己的手牌 ＋ 全部座位的装备 / 判定区（后两者是公开信息，票 08 §6）。清单下发的
    选牌候选只可能落在这些牌上——他人手牌那一步在清单里**退化**（不下发候选），故这里
    也不会读到隐藏牌面。
    """
    out: dict[int, tuple[CardRef, int]] = {
        card.card_id: (card, view.seat) for card in view.self_hand
    }
    for player in view.players:
        for card in (*player.equip, *player.judge):
            out.setdefault(card.card_id, (card, player.seat))
    return out


def _pool_row_for(step, prior: tuple[str, ...]):
    """找出与前序答案文本匹配的那一行子池；``when=()`` 行 = 池与前序无关。

    ``step`` 是 ``sgs.state.Step``（清单的一步）。本模块的可见面白名单**不许 import**
    它的类型（``Step`` / ``StepPool`` 不在 ``HEURISTIC_IMPORT_ALLOWLIST`` 里），故这里
    按询问自带的形状鸭子类型读——数据本身由询问下发，不是全知面。
    """
    rows = step.pool
    if not rows:
        return None
    for row in rows:
        if tuple(row.when) == prior:
            return row
    for row in rows:
        if not row.when:
            return row
    return None


def _model_card_picks(
    entries: list[tuple[int, float]],
    step,
    short: str,
    view: PlayerView,
    *,
    fill_to_max: bool = False,
) -> tuple[int, ...] | None:
    """按 :func:`_step_card_score` 的口径选出本步的实体 id（**同一个**打分模型）。

    打分器对一组 picks 的分数 = 各张单张分值之和（【仁德】另给 ≥2 张的回复奖励），
    故"最优子集"= 按单张分值降序取前 ``count`` 张，再在 ``min..max`` 内取总和最高的
    ``count``；同分取更小的 ``count``（多加一张零分牌不改变模型的选择）。

    ``fill_to_max``（票 09）：跳过"取总和最高的 ``count``"这一档，按 ``upper`` 填满。
    只给声明过的分配步用（:data:`_FILL_TO_MAX_CARD_STEPS`）——那里的张数不是"顺手多给
    一点"的可选代价，而是玩家已经声明过的分配。票 05 起**可变张数的转化来源步**也走它
    （``min != max``：产物由整组来源决定，见 :func:`_fill_activation`）；``min == max`` 时
    ``upper == lower``，两种填法逐字节同解。
    """
    lower = max(0, step.min)
    upper = len(entries) if step.max is None else min(step.max, len(entries))
    if len(entries) < lower or upper < lower:
        return None
    ordered = sorted(entries, key=lambda item: (-item[1], item[0]))
    if fill_to_max:
        return tuple(card_id for card_id, _value in ordered[:upper])
    give = short in _GIVE_STEPS
    best_score = 0.0
    best_count = lower
    for count in range(lower, upper + 1):
        score = sum(value for _card_id, value in ordered[:count])
        if give and count >= 2 and _wounded(view):
            score += _RENDE_RECOVER_VALUE
        if count == lower or score > best_score:
            best_score = score
            best_count = count
    return tuple(card_id for card_id, _value in ordered[:best_count])


def _pick_card_ids(
    step,
    options: tuple[str, ...],
    cards: Mapping[int, tuple[CardRef, int]],
    view: PlayerView,
    short: str,
    *,
    fill_to_max: bool = False,
) -> tuple[int, ...] | None:
    """把**模型选出的实体 id** 映回清单的选项文本（``None`` = 填不出来）。

    "选哪几张"不再是这里另写的一套：单张口径读 :func:`_step_card_score`，
    子集选择读 :func:`_model_card_picks`——与 ``_score_select_cards`` 逐字同一模型
    （W4 评审处置 D.7；原先按技能分支手写的三档已删除）。
    """
    entries: list[tuple[int, float]] = []
    for text in options:
        try:
            card_id = int(text)
        except (TypeError, ValueError):
            return None
        card, owner = cards.get(card_id, (None, view.seat))
        entries.append(
            (card_id, _step_card_score(card, owner, view.seat, short, view=view))
        )
    if not entries:
        return None
    return _model_card_picks(entries, step, short, view, fill_to_max=fill_to_max)


def _pick_options(
    step,
    options: tuple[str, ...],
    query: Query,
    short: str,
    *,
    conversion: bool = False,
) -> tuple[str, ...] | None:
    """座位 / 选项步：取 :func:`_score_seat_option` 最高（座位）或特征表最高（选项）。

    **多选座位步**（W7-01b：`step.max` 是整数且 `> step.min`，如转化【杀】的 `1..max`
    目标步）按 ``min(step.max, len(options))`` 填满；**首项必取**——多目标清单的首项是
    候选排序的自然结果（借刀窗口就是 Bn），不选它拼出的组合必然被引擎拒绝；其余按
    :func:`_score_seat_option` 降序补（同分保持清单顺序，与既有单选的 tie-break 一致）。
    ``max is None``、``min == max`` 的既有步与**非座位步**（选项步）一律走旧填法，
    故既有 47 份金录像的动作序列不变。
    """
    seat_options = bool(options) and all(
        text.startswith(_SEAT_PREFIX) for text in options
    )
    if (
        seat_options
        and isinstance(step.max, int)
        and step.max > step.min
    ):
        wanted = min(step.max, len(options))
        if wanted < step.min:
            return None
        first = options[0]
        rest = sorted(
            options[1:],
            key=lambda text: -_score_seat_option(
                query,
                text,
                skill_id=f"{short}:{step.name}",
                conversion=conversion,
            ),
        )
        return (first, *rest[: max(0, wanted - 1)])
    remaining = list(options)
    wanted = max(step.min, 1) if step.min else 1
    if step.max is not None:
        wanted = min(wanted, step.max)
    wanted = min(wanted, len(remaining))
    if wanted < step.min:
        return None
    chosen: list[str] = []
    for _ in range(wanted):
        best: str | None = None
        best_score = 0.0
        for text in remaining:
            score = (
                _score_seat_option(
                    query,
                    text,
                    skill_id=f"{short}:{step.name}",
                    conversion=conversion,
                )
                if text.startswith(_SEAT_PREFIX)
                else _option_value(query, text)
            )
            if best is None or score > best_score:
                best, best_score = text, score
        assert best is not None
        remaining.remove(best)
        chosen.append(best)
    return tuple(chosen)


def _conversion_choices_within_pool(
    query: Query,
    picks: Sequence[int],
    choices: Sequence[str],
    *,
    step: object,
    options: Sequence[str],
    product: str | None = None,
) -> tuple[str, ...] | None:
    """把转化清单填出的目标集收进**内部候选池**（W7-02 发现 / 01b 修复）。

    一个转化技的**来源组可以有不同目标数上限**：方天画戟只对"最后一张手牌"的转化源 +2，
    装备区来源（武圣把已装备的红牌当【杀】）不追加——而清单目标步的 ``max`` 是**全局**
    最大值。按全局 ``max`` 填满、却用了上限更低的来源，拼出的组合就不在候选池里：引擎的
    确认会拒绝它，而 AI 没有重试的机会（那会是一条非法应答）。故提交前做一次**只读的池
    成员校验**：

    1. 命中内部池（``query.transform_actions``，与清单同源的候选）⇒ 原样返回；
    2. 否则把目标集缩到该来源在池里**真实存在的最多张**（保留清单首项 / 借刀的 Bn，且不
       少于 ``step.min``）；
    3. 池里没有可用组合 ⇒ ``None``（不交半成品，回退到候选 / 骨架路径）。

    它只比"在不在池里"，**不重算任何规则**；上限的真源只能是候选池本身（清单的逐来源
    ``pool`` 行只表达"该来源能选哪些目标"，协议里没有"每个来源最多几张"这一格）。判定
    与 :func:`sgs.agents.participants.is_transform_use` 同姿态：成员校验读的是询问自带的
    公开候选面，引擎的确认仍是最终裁判。

    **清单没有目标步时**（huo-mobile-batch 票 07：目标由牌本身决定，如【乱击】的
    【万箭齐发】）没有目标文本要收，本函数不参与——那一形状的池成员校验是"来源组在不在
    池里"，由 :func:`_conversion_sources_within_pool` 回答。

    ``product``（sp12-zhaotong-zhaoguang 票 01）：清单里有**产物步**时，同一条来源组会同时
    有"要选目标"与"目标由牌本身决定"的产物（【翊赞】的两张 → 【杀】要点人、→【桃】点自己）。
    目标步的行把几种产物的目标并在一起 ⇒ 只按来源组找池会把"选了【桃】却点了敌人"这种
    组合拼出来（引擎按产物校验目标，会拒成非法应答）。故候选池按**选中的产物**收窄之后再比。
    """
    pool = tuple(getattr(query, "transform_actions", ()) or ())
    if not pool:
        return tuple(choices)
    seat_choices = tuple(str(text) for text in choices if str(text).startswith(_SEAT_PREFIX))
    if not seat_choices:
        return tuple(choices)
    wanted_sources = tuple(sorted(int(card_id) for card_id in picks))
    prefix = tuple(choices[: len(choices) - len(seat_choices)])

    def targets_of(action: object) -> tuple[int, ...]:
        return tuple(int(target) for target in (getattr(action, "targets", None) or ()))

    def sources_of(action: object) -> tuple[int, ...]:
        card = getattr(action, "card", None)
        return tuple(
            sorted(int(source) for source in (getattr(card, "virtual_sources", None) or ()))
        )

    def matches(chosen: Sequence[str], targets: Sequence[int]) -> bool:
        # 与确认解析器**同一个**比较（D5）：重复选择被拒、与点击顺序无关。
        return target_sets_match(
            (int(text.removeprefix(_SEAT_PREFIX)) for text in chosen), targets
        )

    available = [
        targets_of(action)
        for action in pool
        if sources_of(action) == wanted_sources
        and (
            product is None
            or str(getattr(getattr(action, "card", None), "type", "")) == product
        )
    ]
    if not available:
        return None
    if any(matches(seat_choices, targets) for targets in available):
        return tuple(choices)

    order = {str(text): index for index, text in enumerate(options)}
    shrinkable = [
        targets
        for targets in available
        if step.min <= len(targets) <= len(seat_choices)
        and all(f"{_SEAT_PREFIX}{target}" in order for target in targets)
    ]
    shrinkable.sort(
        key=lambda targets: (
            -len(targets),
            min(order[f"{_SEAT_PREFIX}{target}"] for target in targets),
        )
    )
    for targets in shrinkable:
        shrunk = tuple(
            text
            for text in options
            if int(str(text).removeprefix(_SEAT_PREFIX)) in set(targets)
        )
        if matches(shrunk, targets):
            return (*prefix, *shrunk)
    return None


def _conversion_sources_within_pool(
    query: Query,
    picks: Sequence[int],
    choices: Sequence[str],
    *,
    step: object,
    options: Sequence[str],
    cards: Mapping[int, tuple[CardRef, int]],
    short: str,
    view: PlayerView,
) -> tuple[int, ...] | None:
    """把转化清单填出的**多源来源组**收进内部候选池（huo-mobile-batch 票 03 / 票 07）。

    【乱击】的"两张花色相同"是**配对谓词**：清单来源步只列"至少有同花色搭档"的牌，但任意
    两张开得出来的牌都点得动——按牌值挑出的两张可能不同花色，拼出的组合就不在候选池里
    （引擎的确认会拒绝，AI 没有重试机会 = 一条非法应答）。故与
    :func:`_conversion_choices_within_pool` 同姿态做一次**只读的池成员校验**：

    1. 当前（来源组, 目标集）在池里 ⇒ 原样返回；
    2. 否则在**同一条来源步的选项**里，按同一打分模型（:func:`_step_card_score`）挑一个
       "池里存在、且目标集也对得上"的来源组；
    3. 一个都凑不出 ⇒ ``None``（不交半成品）。

    **清单没有目标步时**（huo-mobile-batch 票 07：目标由牌本身决定，确认只提交来源——
    如【乱击】的【万箭齐发】）没有目标集可比：池里的来源组**就是**判据，同一组来源的
    目标集由池唯一给出。判据因此退化成"来源组在不在池里"——两张不同花色的牌照样被换掉。

    判据仍是询问自带的公开候选面（``transform_actions``），引擎的确认仍是最终裁判。

    **可变张数**（shan-shenzhaoyun 票 05：来源步 ``min != max``）：池里的来源组不必与 AI
    首选的张数相同——按 ``min..max`` 收进池里真实存在的那一组（优先保持 AI 选的张数，
    再按同一打分模型挑）。判据仍只读池成员：一个张数都不在池里 ⇒ ``None``（不交半成品）。
    """
    pool = tuple(getattr(query, "transform_actions", ()) or ())
    if not pool:
        return tuple(picks)
    wanted = tuple(sorted(int(card_id) for card_id in picks))
    targets = tuple(
        int(str(text).removeprefix(_SEAT_PREFIX))
        for text in choices
        if str(text).startswith(_SEAT_PREFIX)
    )
    lower = max(0, int(step.min))
    upper = len(wanted) if step.max is None else int(step.max)
    if upper < lower:
        upper = lower
    sizes = range(lower, upper + 1)

    def sources_of(action: object) -> tuple[int, ...]:
        card = getattr(action, "card", None)
        return tuple(
            sorted(int(source) for source in (getattr(card, "virtual_sources", None) or ()))
        )

    def targets_of(action: object) -> tuple[int, ...]:
        return tuple(int(target) for target in (getattr(action, "targets", None) or ()))

    groups = {
        sources_of(action)
        for action in pool
        if sources_of(action)
        and len(sources_of(action)) in sizes
        # 无目标步（``targets`` 为空）⇒ 不比目标：池里的来源组自己就是判据。
        and (not targets or target_sets_match(targets, targets_of(action)))
    }
    if not groups:
        return tuple(picks)
    if wanted in groups:
        return tuple(picks)
    option_ids = set()
    for text in options:
        try:
            option_ids.add(int(text))
        except (TypeError, ValueError):
            return None
    allowed = sorted(group for group in groups if set(group) <= option_ids)
    if not allowed:
        return None
    scored: dict[int, float] = {}
    for card_id in option_ids:
        card, owner = cards.get(card_id, (None, view.seat))
        scored[card_id] = _step_card_score(card, owner, view.seat, short, view=view)
    best = max(
        allowed,
        key=lambda group: (
            len(group) == len(wanted),
            sum(scored[cid] for cid in group),
            tuple(-cid for cid in group),
        ),
    )
    return best


def _fill_activation(
    query: Query,
    skill_id: str,
    steps: tuple[object, ...],
    cards: Mapping[int, tuple[CardRef, int]],
    *,
    conversion: bool = False,
) -> ActivateSkill | None:
    """按清单填一个复合动作；任何一步填不出来 ⇒ ``None``（不提交半成品）。

    ``conversion``（W4-fix-6，D.1）：这份清单来自 ``transform_preactivations`` ⇒ 座位步的
    目标是转化牌指向的对手，由 :func:`_score_seat_option` 的对敌分支估值。

    **多选目标步 + 逐来源上限**（W7-02）：``conversion`` 清单里出现 ``max > min`` 的座位步
    时，填出的目标集还要过 :func:`_conversion_choices_within_pool`——来源组上限不同（方天
    只放宽"最后一张手牌"的来源）时，按全局 ``max`` 填满可能越界；越界即缩到池里真实的
    最多张，仍填不出 ⇒ ``None``。

    **置灰项不填**（票 04 §3）：``StepPool.disabled`` 里的选项在闭集里但**此刻不可选**，
    服务端会拒收（`flow._assign_activation`），故这里先按它收窄候选；全部被置灰 ⇒ ``None``
    （这一步填不出来，不交半成品）。

    **没有目标步的转化清单**（huo-mobile-batch 票 07）：目标由牌本身决定（【乱击】的
    【万箭齐发】= 全体其他存活），清单只有来源步，``choices`` 因此为空；多源转化填出的
    来源组仍要过 :func:`_conversion_sources_within_pool` 的池成员校验（那一形状下判据退化成
    "来源组在不在池里"）。

    **可变张数的来源步**（shan-shenzhaoyun 票 05：``min != max``）：按清单的 ``max`` 填满
    （产物由整组来源共同决定，打分器看不到这一层），并在**这一步**就把来源组收进池
    （:func:`_conversion_sources_within_pool`；目标尚未选 ⇒ 只判"这组来源存不存在"）——
    后面的目标 / 产物行按来源组（``when``）分列，池外组合会让整条清单落空。``min == max``
    的既有转化因此逐字节不变（它们仍只在张数固定的多源路径上、带目标集做末尾复核）。
    """
    picks: list[int] = []
    choices: list[str] = []
    prior: list[str] = []
    short = str(skill_id).rsplit(".", 1)[-1]
    multi_target: tuple[object, tuple[str, ...]] | None = None
    chosen_product: str | None = None
    source_step: object | None = None
    source_options: tuple[str, ...] = ()
    for step in sorted(steps, key=lambda item: item.order):
        row = _pool_row_for(step, tuple(prior))
        if row is None:
            # 服务器把这一步整格退化了（没有候选索引），或这个前缀下它根本不存在且连
            # 空行都没下发。**可选步**（``min == 0``）可以跳过；必选步填不出来 ⇒ 不交
            # 半成品（既有口径）。
            if step.min == 0:
                break
            return None
        if getattr(row, "max", None) == 0:
            # 这一行 = 这一步在这个前缀下**不需要答案**：``when`` 条件步的空行
            # （bug-batch 2026q4 票 03；例：界【遗计】选了"留给自己"，后面四步都是空行），
            # 或服务端已说"这一行最多选 0 个"（目标由牌名决定）。两种情况都不填。
            continue
        options = tuple(row.options)
        # 置灰项（票 04 §3）**不是候选**：它们在闭集里只为"列出来给玩家看"，服务端照样
        # 拒收。AI 填表必须按同一份口径收窄——否则它会把一个"此刻用不了"的名字写进复合
        # 动作，被引擎拒成非法应答（`test_all_ai_games.py` 的"零非法应答"当场红）。
        blocked = frozenset(row.disabled)
        if blocked:
            options = tuple(text for text in options if text not in blocked)
            if not options:
                if step.min == 0:
                    break
                return None
        if not options:
            # 没有候选（既不是条件步的空行、也不是 max=0 的一行）⇒ 这一步填不出来。
            if step.min == 0:
                break
            return None
        if all(text.startswith(_SEAT_PREFIX) for text in options):
            if (str(skill_id), str(step.name)) in _HAND_REQUIRED_SEAT_STEPS:
                # 只用**公开**的手牌数筛：空手目标会在展示 / 选牌步整步取消，AI 反复选它
                # 就是空操作死循环（见 :data:`_HAND_REQUIRED_SEAT_STEPS`）。
                options = tuple(
                    text
                    for text in options
                    if query.view.players[int(text.removeprefix(_SEAT_PREFIX))].hand_count > 0
                )
                if not options:
                    return None
            if step_option_key(skill_id, step.name) in _DYNAMIC_POOL_SEAT_STEPS:
                # 清单只下发**首问**快照（除疠的势力互异在 `pool(chosen)` 里）⇒ 按公开的
                # 势力收窄，否则复合动作会被引擎的前缀复核拒成非法应答。
                options = _distinct_kingdom_options(query.view, options)
                if not options:
                    return None
            chosen = _pick_options(
                step, options, query, short, conversion=conversion
            )
            if chosen is None:
                return None
            if isinstance(step.max, int) and (
                step.max > step.min
                # 产物步在场时，目标步必须再过一次池成员校验（sp12-zhaotong-zhaoguang
                # 票 01）：同一条来源组可能同时有"目标由牌本身决定"的产物（【翊赞】→【桃】）
                # 与"要选目标"的产物（→【杀】），合并行的目标对**某个产物**合法、对选中的
                # 那个不合法。单目标步（``min == max``）也要查。
                or (conversion and chosen_product is not None)
            ):
                multi_target = (step, options)
            choices.extend(chosen)
            prior.extend(chosen)
        elif all(text.isdigit() for text in options):
            # 可变张数的转化来源步（票 05 的 `min=1 / max=2`）：**按上限填**。清单给的
            # 张数区间就是规则允许的支付范围，"多带一张"在转化里从来不是可省的代价——
            # 产物由这一组来源共同决定（【龙魂】的 2 张红 / 黑才带附加段），而打分器看不到
            # 产物；故与 `_FILL_TO_MAX_CARD_STEPS` 同一条填法。`min == max` 的既有转化
            # （单源 / 丈八 / 乱击）不受影响：那时 `upper == lower`，填法逐字节不变。
            fill_to_max = (str(skill_id), str(step.name)) in _FILL_TO_MAX_CARD_STEPS or (
                conversion and step.min != step.max
            )
            picked = _pick_card_ids(
                step,
                options,
                cards,
                query.view,
                short,
                fill_to_max=fill_to_max,
            )
            if picked is None:
                return None
            if conversion and step.min != step.max:
                # **就地**把来源组收进池（目标还没选 ⇒ ``choices=()``，只判"这组来源
                # 存不存在"）：本步是多选，AI 按分值填出的那组可能不在池里（【龙魂】的
                # 同花色约束），而后续的目标 / 产物行按来源组（``when``）分列——留着池外
                # 组合会让 `_pool_row_for` 整步落空、AI 干脆交不出这次转化。
                # 池里换一组后，后面每一步的 `when` 都对得上；目标集仍由末尾的
                # `_conversion_sources_within_pool`（带真实 choices）复核。
                fixed = _conversion_sources_within_pool(
                    query,
                    picked,
                    (),
                    step=step,
                    options=options,
                    cards=cards,
                    short=short,
                    view=query.view,
                )
                if fixed is None:
                    return None
                picked = fixed
            elif conversion and len(picked) > 1:
                # 张数固定的多源转化（丈八 / 乱击）：池成员校验在末尾带目标集一起做。
                source_step, source_options = step, options
            picks.extend(picked)
            prior.extend(str(card_id) for card_id in picked)
        else:
            chosen = _pick_options(
                step, options, query, short, conversion=conversion
            )
            if chosen is None:
                return None
            if str(step.name) == "product" and chosen:
                # 产物步：记住选中的产物，末尾的池成员校验要按它收窄目标（见
                # `_conversion_choices_within_pool` 的 `product` 参数）。
                chosen_product = str(chosen[0])
            choices.extend(chosen)
            prior.extend(chosen)
    if conversion and multi_target is not None:
        step, options = multi_target
        shrunk = _conversion_choices_within_pool(
            query,
            picks,
            choices,
            step=step,
            options=options,
            product=chosen_product,
        )
        if shrunk is None:
            return None
        choices = list(shrunk)
    if conversion and source_step is not None:
        fixed = _conversion_sources_within_pool(
            query,
            picks,
            choices,
            step=source_step,
            options=source_options,
            cards=cards,
            short=short,
            view=query.view,
        )
        if fixed is None:
            return None
        picks = list(fixed)
    return ActivateSkill(
        skill_id=skill_id,
        picks=tuple(picks),
        choices=tuple(choices),
        answers_seq=query.seq,
    )


def _preactivation_candidates(query: Query) -> tuple[ActivateSkill, ...]:
    """本次询问可填的全部复合动作（主动读 ``preactivations``、被动读 ``preactivation``）。

    W4-fix-2：**转化技也在这里**——它们的候选已从 ``legal_actions`` 收回（用户裁定 A），
    清单住 ``transform_preactivations``，确认同样是 ``ActivateSkill(来源, 目标)``，由引擎
    按同一份内部候选池解析成普通使用 / 打出。四类语境（出牌 / 【闪】/ 响应 / 求桃）都读它。

    W4-fix-6（D.1）：转化清单的**来源**也是"这些座位步指向对手"的声明——填表时把它传给
    :func:`_fill_activation`（``conversion=True``），不再从技能 id 字面表判断。
    """
    kind = QueryKind(query.kind)
    transforms: dict[str, object] = {}
    if kind is QueryKind.PLAY_PHASE:
        manifests = dict(getattr(query, "preactivations", None) or {})
        transforms = dict(getattr(query, "transform_preactivations", None) or {})
        manifests.update(transforms)
    elif kind is QueryKind.SKILL_ACTIVATION:
        skill_id = getattr(query, "skill_id", None)
        steps = tuple(getattr(query, "preactivation", None) or ())
        # 票 01：一条面可以有多条候选，逐候选的清单住 ``activation_preactivations``；
        # 单候选的旧面两个字段同源（``preactivation`` 兜底），故填表结果逐字不变。
        manifests = dict(getattr(query, "activation_preactivations", None) or {})
        if skill_id and steps:
            manifests.setdefault(str(skill_id), steps)
    elif kind in (QueryKind.DODGE, QueryKind.RESPOND, QueryKind.PEACH):
        transforms = dict(getattr(query, "transform_preactivations", None) or {})
        manifests = transforms
    else:
        return ()
    if not manifests:
        return ()
    cards = _visible_cards(query.view)
    conversion_skills = frozenset(transforms)
    return tuple(
        action
        for skill_id in sorted(manifests)
        if (
            action := _fill_activation(
                query,
                skill_id,
                manifests[skill_id],
                cards,
                conversion=skill_id in conversion_skills,
            )
        )
        is not None
    )


def _pick_designate(query: Query, options: tuple[str, ...]) -> str | None:
    """借刀的 Bn：**已明敌人优先，其次体力最低**；同分取座位号小的（确定性）。

    只读 ``query.view`` 的公开面（体力 / 已明身份），不猜隐藏身份。排序键的前半段复用
    :func:`_score_seat_option` 的``conversion``口径（敌我估值），避免第二份"谁是敌人"的
    判据；后半段再按体力 / 座位号决胜。
    """
    view = query.view

    def rank(text: str) -> tuple[float, int, int]:
        seat = int(str(text).removeprefix(_SEAT_PREFIX))
        player = view.players[seat]
        target_value = _score_seat_option(
            query, text, skill_id="borrowed_sword:designate", conversion=True
        )
        return (target_value, -player.hp, -seat)

    usable = [text for text in options if str(text).startswith(_SEAT_PREFIX)]
    if not usable:
        return None
    return max(usable, key=rank)


def _fill_card_manifest(query: Query, steps) -> tuple[int, int] | None:
    """按**牌名清单**填外层两步：持刀者 A（``_score_seat_option``）→ Bn（敌人 / 低体力）。

    清单形状由服务端下发（``card_preactivations[card.type]``，两步 ``seat``）；这一步
    **不重算**合法性——A / Bn 都是服务端给出的候选，AI 只从中挑。任何一步填不出来 ⇒
    ``None``（不交半成品）。
    """
    ordered = sorted(steps, key=lambda item: item.order)
    if len(ordered) != 2:
        return None
    holder_row = _pool_row_for(ordered[0], ())
    if holder_row is None or not holder_row.options:
        return None
    holder = _pick_options(
        ordered[0], tuple(holder_row.options), query, "borrowed_sword", conversion=True
    )
    if not holder:
        return None
    designate_row = _pool_row_for(ordered[1], tuple(holder))
    if designate_row is None or not designate_row.options:
        return None
    designate = _pick_designate(query, tuple(str(text) for text in designate_row.options))
    if designate is None:
        return None
    return (
        int(str(holder[0]).removeprefix(_SEAT_PREFIX)),
        int(designate.removeprefix(_SEAT_PREFIX)),
    )


def _card_preactivation_candidates(query: Query) -> tuple[UseCard, ...]:
    """本次出牌阶段可填的**附带指定**使用（W5-02b 借刀）。

    键 = ``card.type``：手牌里每张同型牌 × 按清单填出的 ``(A, Bn)`` 各造一条
    ``UseCard(card, targets=(A,), designations=(Bn,))``。提交后由引擎的第四条路按
    **同一份附带指定池**校验（AI 不另写合法性）；持刀者窗口的 a / b 由它自己那一步
    应答，不在这里。
    """
    if QueryKind(query.kind) is not QueryKind.PLAY_PHASE:
        return ()
    manifests = dict(getattr(query, "card_preactivations", None) or {})
    if not manifests:
        return ()
    by_type: dict[str, list[CardRef]] = {}
    for card in query.view.self_hand:
        by_type.setdefault(card.type, []).append(card)
    out: list[UseCard] = []
    for card_type in sorted(manifests):
        filled = _fill_card_manifest(query, manifests[card_type])
        if filled is None:
            continue
        holder, designate = filled
        for card in by_type.get(card_type, ()):
            out.append(
                UseCard(
                    card=card,
                    targets=(holder,),
                    designations=(designate,),
                    answers_seq=query.seq,
                )
            )
    return tuple(out)


def _score_arrange(query: Query, action: Action) -> float:
    """``ARRANGE``：最有用的牌留顶（按牌名价值表；越靠顶权重越高）。"""
    assert isinstance(query, ArrangeQuery)
    if not isinstance(action, ArrangeCards):
        return _item_score("不是排版动作", 0.0)
    order = tuple(action.order)
    if sorted(order) != list(range(len(query.revealed))):
        return _item_score("非法排版顺序", _ILLEGAL_PENALTY)
    if not 0 <= action.split <= len(order):
        return _item_score("非法分界", _ILLEGAL_PENALTY)
    size = len(order)
    total = Score()
    # 同上：保留 ``sum``（补偿求和）才能逐 float 不变。
    total.add(
        "置顶牌的用处",
        sum(
            _card_value(query.revealed[order[index]]) * (size - index)
            for index in range(action.split)
        ),
    )
    return total.finish()


def _score_distribute(query: Query, action: Action) -> float:
    """``DISTRIBUTE``：计数式分配——点数给敌人值钱、给自己 / 盟友是负收益。

    与座位步同一套 ``(P(敌), P(友))`` 加权（I1）：每点按 :data:`_SEAT_TARGET_VALUE` 折算，
    指向敌人的点为正、指向自己或盟友的点为负。全 0 的 ``counts=()`` 因此恰好 0 分——
    "不分配"是一个中性落点，不是被惩罚的非法动作（它在候选里、也是超时兜底）。
    """
    assert isinstance(query, DistributeQuery)
    if not isinstance(action, Distribute):
        return _item_score("不是分配动作", _ILLEGAL_PENALTY)
    view = query.view
    total = Score()
    if not action.counts:
        total.add("不分配（中性落点）", 0.0)
    for seat, count in action.counts:
        if not 0 <= seat < len(view.players) or count <= 0:
            return _item_score("非法座位或张数", _ILLEGAL_PENALTY)
        if count > query.per_seat_max:
            return _item_score("超过每座上限", _ILLEGAL_PENALTY)
        enemy, ally = _identity_relation(view, seat)
        total.add("分配点数", count * _SEAT_TARGET_VALUE * (enemy - ally))
    if sum(count for _, count in action.counts) > query.max_total:
        return _item_score("超过总上限", _ILLEGAL_PENALTY)
    return total.finish()


_SCORERS: Mapping[QueryKind, Callable[[Query, Action], float]] = MappingProxyType(
    {
        QueryKind.PLAY_PHASE: _score_play_phase,
        QueryKind.DODGE: _score_dodge,
        QueryKind.RESPOND: _score_respond,
        QueryKind.PEACH: _score_peach,
        QueryKind.DISCARD: _score_discard,
        QueryKind.SKILL_ACTIVATION: _score_skill_activation,
        QueryKind.SELECT_CARDS: _score_select_cards,
        QueryKind.SELECT_OPTION: _score_select_option,
        QueryKind.SELECT_OPTIONS: _score_select_options,
        QueryKind.ARRANGE: _score_arrange,
        QueryKind.DISTRIBUTE: _score_distribute,
    }
)
"""选路表：**十类询问各一个 scorer**（键集恰等于 ``QueryKind``，由测试钉住）。"""


# ---------------------------------------------------------------------------
# AI 适配契约（票 17 / spec §4.5）：读点表
# ---------------------------------------------------------------------------

_AI_READ_POINTS: Mapping[str, Mapping[str, tuple[bool, str]]] = MappingProxyType(
    {
        "PlayerView": MappingProxyType(
            {
                "seat": (True, "自己的座位：判'是否自己'与座位距离"),
                "players": (True, "逐座位的公开面（体力 / 手牌数 / 装备 / 判定 / 横置 / 酒 / 已明身份）"),
                "self_hand": (
                    True,
                    "自己的手牌牌面：成本、响应与转化源都从这里挑；记牌也数它——"
                    "_visible_card_faces 把它算进'已出现的牌'；【贯石斧】的成本牌价与"
                    "【谦逊】的续命牌判据（1 体力时手里有没有【闪】/【桃】/【酒】）也读它"
                    "（票 22）",
                ),
                "hero_zone_cards": (
                    True,
                    "牌面可见的武将牌上的牌（票 27；星甘宁票 01 起 = 本人当宿主的区 ∨ 他人"
                    "声明 hand_equivalent_zone 的公开区，Q5A / Q7=B）：_visible_card_faces 把"
                    "它算进'已出现的牌'，守恒量因此完整、记牌在【谦逊】放置期间仍可用；"
                    "**其余**他人区不在本字段里（张数走 PlayerPublic.hero_zone_count）",
                ),
                "deck_top": (
                    True,
                    "对我可见的牌堆顶（feng-simayi 票 02；用户 2026-12-07 裁 Q3 = A）："
                    "_score_card_use 按它给'用牌堆顶那张'加价（用掉不消耗手牌）；"
                    "**不进** _visible_card_faces / 守恒量——那几张还在牌堆里、deck_count 已含"
                    "它们，算进来会重复计。别的座位拿到空元组",
                ),
                "borrowed_hand": (
                    True,
                    "我能如手牌般使用 / 打出的**别的座位的手牌**（bingshi-shi-lusu 票 02）："
                    "候选池由 _usable_hand / _hand_like_sources 直接铺进 legal_actions，"
                    "_score_card_use 按牌面照常给它打分（用掉不花自己的手牌，故不另加项）；"
                    "牌面进 _visible_card_faces（持有者看得见 ⇒ 从未知池扣掉），守恒量仍按"
                    "来源座位的 hand_count 计、不重复。没有载体的对局恒空",
                ),
                "deck_count": (
                    True,
                    "记牌守恒量的一项（C1）：_conserved_card_count 与四区 / 手牌数相加后由"
                    "_verified_deck_profile 反推牌堆档位；C2（票 23）起未知池的**逐牌名剩余"
                    "张数**同时喂四条判据——P(【闪】) / P(【无懈可击】) / P(【桃】) 与"
                    "未知牌期望（_has_card_probability / _unknown_card_expectation）。"
                    "只有张数、没有顺序",
                ),
                "discard": (
                    True,
                    "记牌的**可见牌面**（C1）：_visible_card_faces 把弃牌堆的牌算进'已出现'，"
                    "_unknown_pool 从档位总牌面里扣（C2 起扣出来的是**逐牌名**剩余张数，"
                    "三条概率与未知牌期望共用）；顺序对现有打分无影响",
                ),
                "processing": (
                    True,
                    "处理区顶牌 = 本次结算的牌：【无懈可击】按它对目标的利 / 害决定宣不宣"
                    "（D1），顶牌是无懈即嵌套层；【火攻】也靠它给'弃一张换 1 点伤害'的价；"
                    "【缓释】的挑牌步按**判定阶段处理区里那张延时锦囊**认出这次在判什么"
                    "（`_delayed_trick_in_processing`）；记牌也数它（_visible_card_faces 的"
                    "可见牌面，C1）",
                ),
                "processing_concealed": (
                    False,
                    "ai-view 票 12 的处理区扣置牌（交换 / 蛊惑）——本票**不改打分**："
                    "`processing` 仍是全量（区域事实 / 守恒量 / 顶牌判据一字未动），这一格"
                    "只给网页展示画牌背。要把扣置牌从定价 / 记牌里摘出去（它算不算'已出现'）"
                    "是另票的定价问题；在那之前读它就是悄悄的读法变更",
                ),
                "public_counts": (
                    True,
                    "ai-view 票 07 的**长期证据**读它（identity.pressure_observations）："
                    "聚合里的 move:LOSE / move:DISCARD 是**全局长**的拿牌 / 弃牌压力"
                    "（拆 / 顺一类，对目标有害的方向），补上窗口只有 32 条事实时"
                    "早年 / 平静期读不到的样本；伤害 / 回复仍因无符号不进这张表",
                ),
                "public_history": (
                    True,
                    "ai-view 票 07 的**行为推断**读它（唯一读方）：identity.behavior_observations "
                    "把公开事实摊成行为类 × 先手方，喂精确联合后验；只读 actor / targets / "
                    "fact_class / window / 公开载荷，不读隐藏手牌或未亮明身份",
                ),
                "turn_seat": (
                    True,
                    "回合归属对 v16 打分不参与（没有'我的回合'加权）；`ai-v18` 票 01 起"
                    "**斗地主修正特征**读它算行动顺序（『我之后最先行动的农民是谁』/ "
                    "『我是否先于地主行动』，features._correction_ring），零修正时一个数都不改",
                ),
                "phase": (False, "阶段不参与打分：是不是出牌阶段由询问类型本身表达"),
                "variant": (
                    True,
                    "建局变体（`ai-v18` 票 01 / spec §2.2）：**斗地主修正表**唯一的开闸读点——"
                    "只有 ``'doudizhu'`` 才算『共用修正 + 身份修正』；变体由建局配置投影"
                    "（不按人数推断），非斗地主局这一格恒 ``None`` ⇒ 零修正 = v16 原路径。"
                    "身份不读这里，读 ``PlayerPublic.identity``",
                ),
                "self_card_use_counts": (
                    False,
                    "ai-neural-pilot 01a 的研究试点字段：当前行动座位的原始 per-key 计数"
                    "（slash 按出牌阶段、wine 等按各自复位点）；**现有 v16 不读**。当前合法性"
                    "以候选掩码为准，研究侧不据此手算身份/装备上限余量",
                ),
            }
        ),
        "PlayerPublic": MappingProxyType(
            {
                "seat": (True, "座位号：目标 / 敌友判定与座位步排序"),
                "hp": (
                    True,
                    "濒死与斩杀线：伤害够不够、要不要救、内奸估分；【据守】的 1 体力风险"
                    "（正面发动要跳过下个回合）与【谦逊】的续命判据也读它（票 22）",
                ),
                "hp_max": (True, "``hp < hp_max`` 判'已受伤'（【仁德】回体力的额外价值）"),
                "charge_points": (
                    False,
                    "蓄力点（zhugejin-sp-mou 票 00）：本批的 AI **不读**它——"
                    "「付不起」由技能计划的 ``available``（引擎侧候选过滤）挡住，不是 AI 的判据；"
                    "而「某座位有没有蓄力技」（明哲 ① 的谓词）是 ``charge_capability`` 的目录"
                    "查询，点数 0 与没有蓄力技不可区分 ⇒ 不拿点数当谓词",
                ),
                "armor": (
                    True,
                    "护甲是第二条体力轴（W7）：``_lethal_to`` 的'这一下打不打得死'读 "
                    "``hp + armor``（有护甲的人得多挨几下）；``_wounded`` 仍只看 "
                    "``hp < hp_max``——护甲不让任何人看起来受伤，所以【仁德】类判据不读它",
                ),
                "hand_count": (
                    True,
                    "公开手牌数：【古锭刀】加伤、防守成本、够不够弃；记牌里它是"
                    "_has_card_probability 的抽样张数（P(【闪】) / P(【无懈】) / P(【桃】)，"
                    "票 20 / 23）——只给张数、不给牌面",
                ),
                "hero_zone_count": (
                    True,
                    "武将牌上的公开张数（票 27）：_conserved_card_count 按座位求和，是记牌"
                    "守恒量的一项；牌面可见的区另由 view.hero_zone_cards 进可见面"
                    "（本人区 ∨ 他座公开的 hand_equivalent_zone 区，Q5A / Q7=B）",
                ),
                "alive": (
                    True,
                    "只对存活座位出手（不把伤害算给已阵亡者）；也是身份后验的**分母**——"
                    "_unknown_identity_remainder 只把存活座位算进未知席位，阵亡却身份不可见时"
                    "直接 fail-closed（票 21）；全局存活人数另有两个读方（_alive_count）："
                    "内奸局面读数的分母 D = 存活人数 − 1（票 32）与内奸护主硬 veto 的阈值"
                    "『还有别人活着』（存活人数 > 2，`ai-view` 票 11）",
                ),
                "equip": (
                    True,
                    "装备区牌面：防具 / 武器 / 白银狮子的实际伤害；也进 ``_visible_cards``；"
                    "【缓释】的挑牌步还按它认【八卦阵】（非判定阶段的判定只能这样推断）",
                ),
                "judge": (
                    True,
                    "判定区是公开信息，进 ``_visible_cards``（选牌步的可见面）；【缓释】的"
                    "挑牌步在非判定阶段按它推断这次在判哪张延时锦囊",
                ),
                "sealed_zones": (
                    False,
                    "lei 票 05：被废除的槽不参与 v1 打分——目标合法性 / 装备可用已由引擎"
                    "（``check_targets`` / ``put_equipment_card``）裁掉，AI 拿到的候选里没有"
                    "无效动作；lukang-mobile 票 03 起值域是 7 个槽 id（不是 judge / equip 整区名）；"
                    "将来要给'废掉对方装备区'估值时再翻转这一行",
                ),
                "chained": (True, "【铁索连环】打分读横置状态（``exclude=True``，但询问自带）"),
                "flipped": (
                    True,
                    "【据守】读它判'这一次翻面是翻回正面还是跳过下个回合'（票 22）：已翻面 ⇒"
                    " 三张牌纯赚、恒发动；正面才要付'跳过下个回合'（1 体力时贵过收益）。"
                    "其余打分分支仍不读它",
                ),
                "wine_active": (True, "【酒】：下一张【杀】+1 的实际伤害"),
                "zhichi_active": (
                    True,
                    "陈宫【智迟】（yijiang-2011-chengong-masu 票 01 Q10，用户签「给 AI 看」）："
                    "生效中 ⇒ _damage_to 对【杀】/普通锦囊伤害牌返回 0，AI 不拿牌白打"
                    "（否则合法但蠢）；不参与记牌守恒量",
                ),
                "markers": (
                    True,
                    "mo-guanyu 票 01 / 03：标记从票 06 的『不参与』改为**读**——魔·关羽的"
                    "「凶」与「鸷烈境」是公开座位事实，毒侵的失体得凶、鸷烈境清算的移凶 / 扩散"
                    "都要按『谁身上有凶、来源是谁』估值；仍不进记牌守恒量（标记不是牌）。"
                    "旧标记类型的打分口径不变（不按名字特判）",
                ),
                "identity": (
                    True,
                    "敌友的唯一信号（I1，票 21）：本人 / 主公 / 已阵亡可见，_identity_relation "
                    "把已亮明的身份从配比字面表里减掉，存活未知座位按人头均分得 "
                    "(P(敌), P(友))——伤害目标 / 座位步 / 连环 / 火攻 / 无懈 / 濒死救援都读它；"
                    "`ai-view` 票 01 起多一个**对称**读法：`_relation_term` 把它折成 "
                    "`_RELATION_FOCUS × (P敌 − P友)`，当'打这个目标值多少'；主公那一格再由 "
                    "_lord_veto_applies 在出牌阶段摘掉；"
                    "（救援一侧：C2 起 _rescue_probability 用它算「谁愿意救濒死者」）；"
                    "算不出就退回中性的 (0, 0)，不做行为 / 历史推断。**PvE 口径（M7 票 08）**："
                    "PvE 开局全部 identity_visible ⇒ 这个字段对全桌公开（友 / 敌），"
                    "_identity_relation 走已亮明的 0/1 档直接读出，配比后验不参与；"
                    "读点与字段都没变，只有读法多认两个值",
                ),
                "hero": (False, "武将 id 不参与打分：技能语义走 ``SKILL_VALUES``，不按武将近路"),
                "kingdom": (False, "势力不参与打分：敌友只按 identity，不看势力同异"),
                "gender": (
                    False,
                    "ai-neural-pilot 01a 的研究试点字段：白板 hero=None 时保留性别；**现有"
                    " v16 不读**（雌雄剑等规则由引擎结算，不由启发式读性别）",
                ),
            }
        ),
        # 每个询问子类都有的公共面（``_QueryBase`` 的字段 + 各自声明的 ``kind``）：
        # 同一份语义只登记一次，否则九类各抄一遍必然漂移。
        "Query": MappingProxyType(
            {
                "ask_skill": (
                    False,
                    "票 05 的归属定格（**全限定**技能 id，``exclude=True``）：服务接入层的"
                    "文案 / 派生面用它；AI 的分步策略仍按 ``skill_id`` 的短 id 前缀查表"
                    "（登记表逐条写的是短 id），故本字段不参与打分",
                ),
                "seq": (True, "填 ``answers_seq``：应答与询问的配对凭据（陈旧应答由引擎判）"),
                "actor": (False, "应答者恒是 ``view.seat``（AI 只替自己答）；再读一份会多出第二个'我是谁'真源"),
                "timing": (True, "判'出牌阶段空闲时机'：可取消的步骤 = 撤销一次已经发动的技能"),
                "prompt": (False, "人话文案，只给界面 / 人读"),
                "legal_actions": (True, "候选枚举的唯一来源（骨架候选，转化 / 预发动另有清单）"),
                "view": (True, "全部读点的入口：本座位视角"),
                "revealed": (
                    True,
                    "``ARRANGE`` 按授予的牌面把最有用的那张排在顶。``SELECT_CARDS`` 的授予面"
                    "（【遗计】的亮牌 / 【从讨】递出去的那张）**不走这条**：两步的 "
                    "``skill_id`` 都是 ``None``、打分按槽位的归属定语义（票 20 的两条用例），"
                    "不读 ``revealed``——真要让选牌步读它，先改这里的读点表",
                ),
                "transform_preactivations": (
                    True,
                    "转化技清单（候选已收回）：填 ``ActivateSkill(来源, 目标)``——目标只在清单"
                    "带目标步时填 ``choices``；没有目标步（目标由牌本身决定，huo-mobile-batch"
                    " 票 07）就只交来源，目标集由引擎取自候选池",
                ),
                "transform_actions": (True, "被收回的转化候选：确认路径的成员判定（清单从它派生）"),
                "kind": (True, "选路键：``_SCORERS[QueryKind(query.kind)]`` 与候选生成的派发"),
            }
        ),
        "ArrangeQuery": MappingProxyType(
            {
                "structural": (
                    False,
                    "不枚举档 / 结构校验档的标志（huo-shenzhugeliang 票 02）：候选只有恒等兜底，"
                    "AI 因此只会'不换'。不读它的理由 = 这是**界面**的提交形态，不是打分输入；"
                    "真要按两行内容挑牌，得另有一条从 slots 派生的策略（本批不做）",
                ),
            }
        ),
        "DistributeQuery": MappingProxyType(
            {
                "skill_id": (True, "这一步属于哪条技能（文案归属；打分本身不按技能名分支）"),
                "seats": (
                    True,
                    "可分配的座位（座位升序）：逐个查 `_identity_relation` 决定这点数给谁",
                ),
                "max_total": (True, "合计上限：超过即非法（与候选同一份声明）"),
                "per_seat_max": (True, "单座上限：超过即非法（与候选同一份声明）"),
            }
        ),
        "PlayPhaseQuery": MappingProxyType(
            {
                "preactivations": (True, "主动技预发动清单：复合候选不在 ``legal_actions`` 里，靠它填表"),
                "designation_actions": (
                    False,
                    "借刀附带指定的**原始**候选池；AI 读派生的 ``card_preactivations``（已按牌名分组）",
                ),
                "card_preactivations": (
                    True,
                    "牌名 → 清单：填 ``UseCard(card, targets=(A,), designations=(Bn,))``",
                ),
                "auto_start": (
                    False,
                    "界面自动展开标记（qunying 票 11）：AI 不用它——复合候选仍从同一份"
                    "``preactivations`` 填表，自动展开只改界面的进入方式",
                ),
            }
        ),
        "PeachQuery": MappingProxyType(
            {
                "dying": (True, "救谁：濒死者是不是自己 / 是不是敌人，决定救命价值"),
            }
        ),
        "DiscardQuery": MappingProxyType(
            {
                "count": (False, "弃牌张数由候选自带（``action.cards``），按牌价取负即可"),
            }
        ),
        "RespondQuery": MappingProxyType(
            {
                "cause": (
                    True,
                    "无懈窗口（``NULLIFY``）按'被取消的牌对目标利 / 害 × 关系'判宣不宣"
                    "（D1，``_nullify_declares``）；乱武窗口（``LUANWU``）按'这张【杀】打向"
                    "谁'给分（`_luanwu_respond_value`，Q9 = B）；其余窗口仍是常量'能抵消就抵消'",
                ),
                "required": (False, "必需牌名不读：候选里只有合法的"),
                "target": (
                    True,
                    "无懈窗口里 = 本次结算针对的座位：它与我敌 / 友 / 未知决定宣不宣（D1）",
                ),
                "window_frame": (
                    False,
                    "嵌套层号只用于记录流区分：嵌套靠处理区顶牌是无懈判，不读层号",
                ),
            }
        ),
        "SelectCardsQuery": MappingProxyType(
            {
                "spec": (True, "``spec.optional`` 判'可取消步骤'（火攻的可选弃牌那一步）"),
                "slots": (True, "每个槽的牌面与归属：自己的牌按成本、别人的牌按收益"),
                "skill_id": (True, "步骤的成本语义（【制衡】逐张回抽 / 【仁德】给出）"),
                "provide_type": (False, "'提供一张 B'的牌名不读：合法性由引擎的校验器判"),
            }
        ),
        "SkillActivationQuery": MappingProxyType(
            {
                "skill_id": (True, "查 ``SKILL_VALUES``；也是被动清单的键"),
                "optional": (False, "不读：候选里有 ``Pass`` 本身就够判'这一步可取消'"),
                "min_picks": (False, "冻结报文：生产者恒给 0（A-4 待清理），读了也是常量"),
                "max_picks": (False, "同上：恒 0 的冻结报文"),
                "slots": (False, "冻结报文：生产者恒给 ``()``；真要选的牌在随后的 ``SELECT_CARDS`` 里"),
                "preactivation": (True, "被动入口的预发动清单（单条，不按技能分组）"),
                "skill_ids": (
                    False,
                    "本轮候选 id 清单不读：候选由 ``legal_actions`` 承载，打分仍按 "
                    "``action.skill_id`` 查 ``SKILL_VALUES``（票 01 的 N 候选面同一口径）",
                ),
                "activation_preactivations": (
                    True,
                    "逐候选的预发动清单：N 候选面靠它给**每一条**候选填复合动作"
                    "（``_preactivation_candidates``）；单候选面与 ``preactivation`` 同源",
                ),
            }
        ),
        "SelectOptionQuery": MappingProxyType(
            {
                "skill_id": (
                    True,
                    "座位步（``seat:`` 选项）的敌我估值按它查 ``_HOSTILE_SEAT_STEPS`` / "
                    "``_STOLEN_CARD_SEAT_STEPS`` 两张前缀表（``_score_seat_option`` 缺省读"
                    "询问自带的 id）",
                ),
                "options": (
                    False,
                    "选项面不枚举：非座位选项按 ``action.choice`` 查 ``_OPTION_VALUES``——"
                    "未登记的新选项落 0 分（新增选项必须同票登记条目）",
                ),
                "disabled": (
                    True,
                    "置灰项绝不选：``_score_hero_card_option`` 把它们压到 "
                    "``_ILLEGAL_PENALTY``（防御性分支——候选里引擎已把它们剔除）",
                ),
                "option_texts": (
                    True,
                    "有引擎给文本的行 = 技能自己的效果行（按一次性收益估）；没有文本的行 = "
                    "『获得该武将牌上的一个技能』——``_score_hero_card_option`` 的判据",
                ),
                "hero_card": (
                    True,
                    "非 None = 这一问是『展示武将牌』：``_score_select_option`` 据此进入 "
                    "``_score_hero_card_option``（技能行 / 效果行两档估值）",
                ),
                "prior": (
                    True,
                    "**本流程里已答过的步骤**（shanbao-sunce 票 01 的加法）：【英魂】的选项估值"
                    "读 ``prior[\"seat\"]``（上一步选中的目标），再按 X 与目标关系两向给分——"
                    "``_yinghun_option_value``；读不到前提 ⇒ 交回旧常量表。其它技能不读它",
                ),
                "option_cards": (
                    False,
                    "选项 ↔ 牌面的对应（mo-caozhi 票 01 /【维清】②：界面据此把牌画成按钮）："
                    "纯展示事实，AI 的选项估值仍按 ``action.choice`` 查 ``_OPTION_VALUES``",
                ),
            }
        ),
        "SelectOptionsQuery": MappingProxyType(
            {
                "skill_id": (
                    True,
                    "多选面的技能归属：与 ``SelectOptionQuery`` 同一条（开关 = 界神速的三项、"
                    "座位 = 【秉壹】等座位步）——座位选项的敌我估值按它查那两张前缀表",
                ),
                "options": (
                    True,
                    "选项池（含置灰）：``_score_select_options`` 逐项查 ``_option_choice_value``"
                    "（未登记落 0 分）；**不枚举档**（``structural``）下它同时是 AI 自建集合的"
                    "可选池，且集合按它的**原序**上行（常规结算顺序）",
                ),
                "disabled": (
                    True,
                    "置灰项不进任何候选 / 自建集合（不枚举档由 AI 自己在池里滤掉）——"
                    "『这一项此刻不可选』，不据此改分数",
                ),
                "min_selected": (
                    True,
                    "下限：不枚举档下是**自建集合的地板**（不足则按排名补），枚举档下由候选承担",
                ),
                "max_selected": (
                    True,
                    "上限：不枚举档下是**自建集合的天花板**（只取正分项、至多这么多），"
                    "枚举档下由候选承担",
                ),
                "option_texts": (
                    False,
                    "显示文本只给界面看；AI 的估值读选项 id（``_OPTION_VALUES`` / 座位前缀）",
                ),
                "structural": (
                    True,
                    "**不枚举档**（yijiang-2014-round2 票 21）：``True`` ⇒ 候选里只有骨架，"
                    "AI 必须自己按 ``_option_choice_value`` 拼一个合法集合（谓词 = 引擎收答案的"
                    "``is_legal_option_set``）；读它是『该自己拼』的唯一判据",
                ),
                "ordered": (
                    False,
                    "答案的**次序即语义**（bug-batch 票 13：【天涛】/【除疠】按点击序弃牌 / "
                    "失体力）：AI 自建集合的估值是**集合**的，不需要这个位；它按自己的正分序"
                    "上行即可（服务端照样收、按上行序结算）",
                ),
            }
        ),
    }
)
"""**AI 读点表**：``PlayerView`` / ``PlayerPublic`` / 每类询问的每个字段 → 读不读 + 一句理由。

桶 = 字段**所属的那一类**；询问的**公共面**（``_QueryBase`` 的字段与各类声明的 ``kind``）
登记在 ``"Query"`` 桶。格式、四条机械判据、``exclude=True`` 面为什么也要登记、以及"把读过
的字段写成不读"这个高频错误，都在 ``docs/agents/ai-adaptation.md`` §3.2（正文只此一份）；
断言住 ``tests/test_ai_adaptation.py``。
"""


# ---------------------------------------------------------------------------
# 技能语义表：键 = 技能 id，值 = (打分函数, 默认策略说明)
# ---------------------------------------------------------------------------


def _constant(value: float) -> Callable[[Query, Action, PlayerView], float]:
    """常量收益的语义条目（大多数"发动即净赚"的技能用它）。

    打分器上还挂一个 ``anchor`` 属性（`ai-view` 票 08a）：A 族权重的**先验中心**从
    ``SKILL_VALUES`` 派生时只认常量档（形状档的值依赖局面，**不是一个数**），故这里是
    手写值的唯一读出口（``sgs.agents.weights`` 的延迟 import 读它）。它**不参与打分**：
    返回的 float 逐位不变，读点表也不因此新增一行。
    """

    def scorer(query: Query, action: Action, view: PlayerView) -> float:
        del query, action, view
        return _item_score("常量收益", value)

    scorer.anchor = value
    return scorer


def _picked_value(view: PlayerView, action: ActivateSkill) -> float:
    """``ActivateSkill.picks``（出牌阶段主动技的**实体牌 id**）的牌面价值之和。

    主动技的载荷在候选构造期就烘进 ``picks``（票 04）：制衡 / 贯石斧一类可跨**手牌与
    装备区**，故照 ``view.self_hand`` ∪ 自己装备区查牌面；查不到（不该发生）按未知牌
    估值，不读任何隐藏信息。
    """
    mine = view.players[view.seat]
    by_id = {card.card_id: card for card in (*view.self_hand, *mine.equip)}
    return sum(_card_value(by_id.get(card_id), view=view) for card_id in action.picks)


def _skeleton_cost(view: PlayerView, count: int) -> float:
    """**骨架候选**的成本预估：发动后那一步会让 AI 挑最便宜的成本张。

    主动技迁到步骤流水线后（票 02 起），候选不再烘 ``picks``（付不付得起改判在步骤里），
    于是 ``_picked_value`` 恒 0、技能看起来免费。``_score_select_cards`` 之后会挑自己
    价值最低的牌当成本，故这里按"手里最便宜的 ``count`` 张"预估，让发动决策重新看得见成本。
    """
    values = sorted(_card_value(card) for card in view.self_hand)
    return sum(values[:count])


def _skill_cost(view: PlayerView, action: ActivateSkill, skeleton: int) -> float:
    """技能成本：候选带 ``picks`` ⇒ 实际牌价；骨架候选 ⇒ 按 ``skeleton`` 张预估。"""
    if action.picks:
        return _picked_value(view, action)
    return _skeleton_cost(view, skeleton)


def _score_rende(query: Query, action: Action, view: PlayerView) -> float:
    """【仁德】：给牌是成本；本阶段首次给到 ≥2 张回复 1 点（只在受伤时值得）。

    票 05 起候选是**骨架**（``picks`` 为空，给哪几张改由发动后的 ``SELECT_CARDS`` 问）；
    旧式 ``len(action.picks) >= 2`` 对骨架恒假、AI 会干脆不用【仁德】。这里按下游那一步
    的实际选择预估（与 :func:`_score_select_cards` 的给牌分支同一模型）：受伤且手牌 ≥2 张
    时给最便宜的两张换 1 点体力，否则给最便宜的一张（净亏，通常不会发动）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    if action.picks:
        bonus = _RENDE_RECOVER_VALUE if len(action.picks) >= 2 and _wounded(view) else 0.0
        return _net_score("回复", bonus, _picked_value(view, action))
    if not view.self_hand:
        return _item_score("空手", 0.0)
    if _wounded(view) and len(view.self_hand) >= 2:
        return _net_score("回复", _RENDE_RECOVER_VALUE, _skeleton_cost(view, 2))
    return _item_score(_PRICE_ITEM, -_skeleton_cost(view, 1))


_JIE_RENDE_BASIC_VALUE = 6.0
"""界【仁德】"视为使用一张基本牌"对 AI 的估值。

一张免费的基本牌 ≈ 一次额外的进攻 / 回复（【桃】/【杀】都在 3.5–6 的价值区间），且它不占
手牌、不另付代价；取略高于"一张普通牌"的值，好让"给两张换一次使用"在 AI 的同一问里
排到"先出一张同价牌"之前——否则界【仁德】这个**双收益**机会会被逐张出牌挤掉。
"""


def _score_jie_rende(query: Query, action: Action, view: PlayerView) -> float:
    """界【仁德】：给牌是成本；本阶段第二张换一次"视为使用一张基本牌"。

    与标准【仁德】的差别是**收益不同**（不回复、改为额外使用一张基本牌）；AI 也无法从
    公开面读到"本阶段已经给过几张"，故按下游选牌步的同一模型估：给 ≥2 张就按换到一张
    基本牌计。给 1 张只在"下一张就凑满 2"时才有收益，AI 不建模这一层（保守）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    if action.picks:
        bonus = _JIE_RENDE_BASIC_VALUE if len(action.picks) >= 2 else 0.0
        return _net_score("视为使用一张基本牌", bonus, _picked_value(view, action))
    if not view.self_hand:
        return _item_score("空手", 0.0)
    if len(view.self_hand) >= 2:
        return _net_score(
            "视为使用一张基本牌", _JIE_RENDE_BASIC_VALUE, _skeleton_cost(view, 2)
        )
    return _item_score(_PRICE_ITEM, -_skeleton_cost(view, 1))


def _score_zhiheng(query: Query, action: Action, view: PlayerView) -> float:
    """【制衡】：弃任意张摸等量——净牌数不变、换质量；弃【桃】/【闪】按价值扣分。

    票 04 起候选是**骨架**（``picks`` 为空，弃几张改由发动后的 ``SELECT_CARDS`` 问）。
    按下游那一步的实际选择预估：:func:`_score_select_cards` 对"任意张自己的牌"逐张按
    :data:`_CYCLE_VALUE - 牌价` 估值 ⇒ 它会弃掉所有**低于换牌期望**的牌（手牌 ∪ 装备区），
    这里就用同一组牌算同一笔账。旧公式 ``1.5 * len(picks) - picked_value`` 对骨架恒 0，
    会让 AI 干脆不用【制衡】（与【结姻】票 03 同一类退化）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    if action.picks:
        return _net_score(
            "换牌收益", _CYCLE_VALUE * len(action.picks), _picked_value(view, action)
        )
    mine = view.players[view.seat]
    values = sorted(_card_value(card) for card in (*view.self_hand, *mine.equip))
    count = sum(1 for value in values if value < _CYCLE_VALUE)
    if count == 0:
        # 没有值得换的牌，但 ``lo=1`` 仍逼着弃一张 ⇒ 发动只会白丢最便宜的那张。
        # 给**负分**（而不是 0.0）：否则与"结束阶段"打平，AI 会随机把限一次的机会浪费掉。
        if not values:
            return _item_score("空手", 0.0)
        return _net_score("换牌收益", _CYCLE_VALUE, values[0])
    return _net_score("换牌收益", _CYCLE_VALUE * count, sum(values[:count]))


def _score_keji(query: Query, action: Action, view: PlayerView) -> float:
    """【克己】（M6 票 03）：跳过弃牌阶段 ⇒ 保住"超出体力值"的那几张手牌。

    收益按保住的张数估（每张约一张未知牌的价值）：手牌数 − 当前体力值。
    不超出上限时不发动（0 分 ⇒ 与 Pass 打平，由下一层的"放弃"胜出）。
    """
    del query, action
    me = view.players[view.seat]
    return _item_score(
        "保住的超上限手牌",
        float(max(0, me.hand_count - me.hp)) * _unknown_card_value(view),
    )


def _score_kurou(query: Query, action: Action, view: PlayerView) -> float:
    """【苦肉】（M6 票 03）：失去 1 点体力换两张牌；**1 点体力时不换**（再失去即濒死）。

    标准版没有"每阶段一次"⇒ 这个打分会被反复问：体力 > 1 时每次都是正分，
    掉到 1 点后转为负分，AI 因此不会把自己苦肉死。
    """
    del query, action
    if view.players[view.seat].hp <= 1:
        return _item_score("1 体力再掉即濒死", -_unknown_card_value(view))
    return _item_score("两张牌", 2.0 * _unknown_card_value(view))


def _score_qingnang(query: Query, action: Action, view: PlayerView) -> float:
    """【青囊】：弃一张手牌令**已受伤**角色回复 1 点（= 3 点收益 − 牌价）。"""
    assert isinstance(action, ActivateSkill)
    del query
    return _net_score("回复", 3.0, _picked_value(view, action))


def _score_fanjian(query: Query, action: Action, view: PlayerView) -> float:
    """【反间】：交付一张牌，目标猜错花色则受伤（期望为正）。"""
    assert isinstance(action, ActivateSkill)
    del query
    return _net_score("反间收益", 2.5, _picked_value(view, action))


def _score_lijian(query: Query, action: Action, view: PlayerView) -> float:
    """【离间】：弃一张牌令两名男性角色决斗（把伤害转给别人）。"""
    assert isinstance(action, ActivateSkill)
    del query
    return _net_score("让两人决斗", 3.0, _picked_value(view, action))


def _score_jieyin(query: Query, action: Action, view: PlayerView) -> float:
    """【结姻】：弃两张手牌，双方各回复 1 点（自己回血是主要收益）。

    票 03 起候选是**骨架**（``picks`` 为空，成本改由发动后的 ``SELECT_CARDS`` 挑）⇒
    按"手里最便宜的两张"预估成本，否则裸候选看起来免费、AI 无脑发动（胜率回归）。
    自己没受伤时收益只剩"替目标回血"（目标还可能是敌人），故大幅降值。
    """
    assert isinstance(action, ActivateSkill)
    del query
    bonus = 4.0 if _wounded(view) else 1.0
    return _net_score("回复", bonus, _skill_cost(view, action, 2))


def _score_liuli(query: Query, action: Action, view: PlayerView) -> float:
    """【流离】：弃一张牌把【杀】转移给合法新目标（候选存在即意味着有目标）。"""
    assert isinstance(action, ActivateSkill)
    del query
    return _net_score(
        "转移【杀】", 3.0, 0.5 * _picked_value(view, action)
    )


def _score_jie_kurou(query: Query, action: Action, view: PlayerView) -> float:
    """界【苦肉】（M6 票 17）：弃一张牌 + 失去 1 点体力，换来【诈降】**摸三张**。

    净牌数 = +2（摸三张、弃一张），另有"本阶段红【杀】无距离 / 不可闪 / 次数 +1"；
    1 点体力时不换（再失去即濒死）。成本按骨架候选预估一张最便宜的牌。
    """
    assert isinstance(action, ActivateSkill)
    del query
    if view.players[view.seat].hp <= 1:
        return _item_score("1 体力再掉即濒死", -_unknown_card_value(view))
    return _net_score(
        "两张牌 + 诈降",
        3.0 * _unknown_card_value(view),
        _skill_cost(view, action, 1),
    )


def _score_jie_guose(query: Query, action: Action, view: PlayerView) -> float:
    """界【国色】（M6 票 17）：二选一 + 稳定摸一张。

    选项 1 是把方块牌变成【乐不思蜀】（控制），选项 2 是弃两张牌解掉场上的控制；
    两者之外**恒摸一张**，故即使方块牌本身是成本，净收益仍为正。
    """
    assert isinstance(action, ActivateSkill)
    del query, view
    return _item_score("二选一 + 摸一张", 2.0)


def _score_jie_jieyin(query: Query, action: Action, view: PlayerView) -> float:
    """界【结姻】（M6 票 17）：成本 1 张牌，较高的摸一张、较低的回复 1 点。

    自己受伤时回复归自己（主收益）；都不受伤且体力相同 ⇒ 两种效果都不执行，纯亏成本，
    故降值。成本按骨架候选预估一张最便宜的牌。
    """
    assert isinstance(action, ActivateSkill)
    del query
    bonus = 4.0 if _wounded(view) else 1.0
    return _net_score("回复", bonus, _skill_cost(view, action, 1))


def _score_jie_jiuyuan(query: Query, action: Action, view: PlayerView) -> float:
    """界【救援】（M6 票 17）：决定者是**正在回复体力的那个吴势力角色**。

    收益 = 自己**确定摸一张**，外加把这次回复转给主公（对主公阵营是好事；不做敌我模型，
    按 D16"平衡读数只记录、不设阈值"给一个常量为正）。不发动则 0 分。
    """
    assert isinstance(action, ActivateSkill)
    del query, view
    return _item_score("摸一张 + 回复转给主公", 2.0)


def _score_chuli(query: Query, action: Action, view: PlayerView) -> float:
    """界华佗【除疠】（M6 票 18）：自己弃一张、每名目标各弃一张；黑桃还有摸牌。

    净收益 = 拆掉对手若干张 − 自己的成本一张；黑桃摸牌不打折（不明牌面，按保守常数）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    return _net_score("拆掉对手若干张", 2.0, 0.5 * _skeleton_cost(view, 1))


def _score_shizhan(query: Query, action: Action, view: PlayerView) -> float:
    """界华雄【势斩】（M6 票 18）：令其他角色视为对我使用【决斗】。

    手里有【杀】才有得打：一张也能赢"对方打不出【杀】"的局面，两张以上才扛得住一次
    来回。1 点体力时不做这笔冒险（决斗输掉即濒死）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = view.players[view.seat]
    if me.hp <= 1:
        return _item_score("1 体力不赌决斗", -_unknown_card_value(view))
    slashes = sum(
        1
        for card in view.self_hand
        if _is_slash_card(card)
    )
    if slashes:
        return _item_score("手里有【杀】", 1.0)
    return _item_score("手里没【杀】", -_unknown_card_value(view))


def _score_shensu(query: Query, action: Action, view: PlayerView) -> float:
    """风包夏侯渊【神速】（票 01）：跳判定 + 摸牌换一张无距离【杀】。

    常态不划算——跳过摸牌阶段少摸两张，只换一张【杀】；**能补刀**时才值得：敌方有人
    ``hp <= 1``（一张【杀】就能打死，且这个技能无距离限制、够得着任何位置）。读的都是
    公开面（体力 + 身份关系），不碰隐藏信息。
    """
    assert isinstance(action, ActivateSkill)
    del query
    for player in view.players:
        if player.seat == view.seat or not player.alive:
            continue
        enemy, _ally = _identity_relation(view, player.seat)
        if player.hp <= 1 and enemy >= 0.5:
            return _item_score("能补刀", 3.0)
    return _item_score("常态不划算", -1.0)


def _score_qimou(query: Query, action: Action, view: PlayerView) -> float:
    """界魏延移动版【奇谋】（jie-feng-batch 票 02）：限定技，按"值不值得用"判。

    - **体力 ≤ 1** ⇒ 失去任意点体力都会进濒死 ⇒ −1.0（低于 Pass = 0.0）；
    - 否则正分（限定技值得用；具体 X 由 `_OPTION_VALUES` 挑最小的那一档）。

    读的都是公开面（自己的体力）；不碰隐藏信息。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    if me.hp <= 1:
        return _item_score("1 体力再用即濒死", -1.0)
    return _item_score("限定技值得用", 1.0)


def _score_qiangxi(query: Query, action: Action, view: PlayerView) -> float:
    """移动版典韦【强袭】（huo-dianwei-mobile 票 01）：1 点伤害，代价在下一步里挑。

    代价二选一 ⇒ 这里只回答"值不值得发动"，挑哪一档交给 ``_OPTION_VALUES``
    （武器牌 −2.0 比失去 1 点体力 −3.5 便宜，有牌就弃牌）。读的都是公开面（体力）
    与自己可见的牌（手牌 / 装备区的槽位种类），不碰隐藏信息。

    - **有武器牌可弃** ⇒ 3.5 − 2.0 ≈ +1.5：恒值得；
    - **只能失去体力** ⇒ **能补刀**（任一存活敌方 ``hp <= 1``）时 +2.0，否则保守给 +0.5；
    - **自己只剩 1 体力** ⇒ 自伤会直接进濒死 ⇒ −1.0（低于 Pass = 0.0）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    if me.hp <= 1:
        return _item_score("1 体力自伤即濒死", -1.0)
    weapons = [card for card in view.self_hand if card.slot is SlotKind.WEAPON]
    weapons.extend(card for card in me.equip if card.slot is SlotKind.WEAPON)
    if weapons:
        return _item_score("有武器牌可弃", 1.5)
    for player in view.players:
        if player.seat == view.seat or not player.alive:
            continue
        enemy, _ally = _identity_relation(view, player.seat)
        if player.hp <= 1 and enemy >= 0.5:
            return _item_score("能补刀", 2.0)
    return _item_score("只能失去体力（保守）", 0.5)


def _score_duwu(query: Query, action: Action, view: PlayerView) -> float:
    """诸葛恪移动版【黩武】（sp2-zhugeke 票 01）：1 点伤害换 X 张牌（X = 目标体力值）。

    读的都是公开面（自己的手牌 / 装备区张数、存活角色的体力与身份关系），不碰隐藏信息。
    座位步在下一步问（登记在 ``_HOSTILE_SEAT_STEPS``），故这里只回答"值不值得开一次"：
    取**最便宜的那个敌方目标**（体力值最小、且 ≤ 我的牌数）来估价。

    - 目标 1 体力（X = 1）：1 张牌换 1 点伤害并多半补刀 —— 但它**必然**进入濒死，故我失去
      1 点体力：我体力 ≥ 2 时正分（1 张牌 + 1 点体力换一条命），只有 1 点体力时自伤即濒死
      ⇒ 负分（与【强袭】的"1 体力自伤"同一条口径）；
    - 目标 ≥ 2 体力（X ≥ 2）：拿两/三张牌买 1 点伤害，牌价高于伤害 ⇒ 保守不动（不给正分）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    cards = len(view.self_hand) + len(me.equip)
    best: int | None = None
    for player in view.players:
        if player.seat == view.seat or not player.alive:
            continue
        enemy, _ally = _identity_relation(view, player.seat)
        if enemy < 0.5:
            continue
        hp = int(player.hp)
        if hp <= 0 or hp > cards:
            # 付不起（X = 目标体力值 > 我的牌数）⇒ 这个目标根本不在池里。
            continue
        if best is None or hp < best:
            best = hp
    if best is None:
        return _item_score("没有付得起的目标", -1.0)
    if best == 1:
        if me.hp <= 1:
            return _item_score("1 体力再用即濒死", -1.0)
        return _item_score("补刀：1 张牌 + 1 点体力换一条命", 2.0)
    return _item_score("X ≥ 2 张牌换 1 点伤害（牌价高于伤害）", -0.5)


# ---------------------------------------------------------------------------
# S1 技能表 top3（票 22）：据守 / 贯石斧 / 谦逊
#
# 这三条在盘点（spec 附录 A）里是「有条目但太粗」：正分常量 ⇒ 无条件发动，而牌面各有
# **代价**（翻面 / 弃两张 / 扣光手牌）。三个打分器只读询问自带的 ``view``：体力、公开的
# 翻面状态、自己的手牌牌面（成本与续命牌）——不读任何隐藏信息，也不改技能 / 规则语义。
# ---------------------------------------------------------------------------

_JUSHSOU_FACE_UP_VALUE = 2.0
"""【据守】正面发动：三张牌 vs 跳过下个回合——票 22 之前的中等常数（口径不变）。"""

_JUSHSOU_FLIPPED_VALUE = 3.0
"""【据守】已翻面时发动：翻面是 **toggle**，这一次是翻回正面（下个回合不再被跳过）⇒
三张牌纯赚，故高于正面档，且永远压过 Pass（0.0）。"""

_JUSHSOU_LAST_STAND_VALUE = -1.0
"""【据守】正面且只剩 1 体力（低于 Pass = 0.0）：跳过下个回合等于把命交给对手，
三张牌换不起。

量级只要求"低于 Pass"——它和 :data:`_UNKNOWN_SKILL_VALUE` 同值不同义（那条是"没教过
这条技能"），故各留一个常量。
"""

_AXE_SALVAGE_VALUE = 3.0
"""【贯石斧】把被抵消的【杀】捞回来的那 1 点**非致命**伤害的价 = 一张伤害牌的基础分
（:data:`_DAMAGE_BASE`）。

两张牌的常见牌价（【闪】4.0 / 【杀】3.0 / 【桃】6.0）都高于它 ⇒「两张高价值牌换 1 点
非致命伤害」的净收益为负；只有两张废牌（【闪电】1.0 + 一匹 1.0 的坐骑）才付得起。
"""

_AXE_KILL_VALUE = _LETHAL_STRIKE_VALUE
"""【贯石斧】这一下直接**打死**目标时的价：与 D2 斩杀项同一笔"击杀"的价，直接引用
:data:`_LETHAL_STRIKE_VALUE`，不另写一个数（改价时两处不会漂开）。

击杀**不扣牌价**：票面验收写的是「目标 1 体力 ⇒ 发动」，没有给斩杀加成本条件。
**非致命**那 1 点伤害才走"收益 − 成本"。

**票 23（C2）的边界**：``_score_attack`` 的斩杀项现在按 :func:`_expected_lethal_score`
折【桃】的期望，**斧子不折**——ai-v6 已裁定"击杀恒发动、不扣牌价"，本票"一次只改一个量"，
不把那条裁定的行为面一起动（登记在票 23 的 Answer 与台账 `ai-v7` 口径 3①）。"""

_QIANXUN_VALUE = 2.0
"""【谦逊】照常发动：躲开拆 / 顺、回合末拿回手牌，等于净赚（票 22 之前的常量）。"""

_QIANXUN_LAST_STAND_VALUE = -1.0
"""【谦逊】1 体力且手里有续命牌时的价（低于 Pass = 0.0）：把保命牌扣在武将牌上，
这一回合就用不出来了，等于等死。"""

_SELF_PRESERVATION_CARD_TYPES = frozenset({"dodge", "peach", "wine"})
"""1 体力时要留在手里**续命**的牌：能抵消伤害（【闪】）或把自己从濒死拉回来（【桃】/【酒】）。

``frozenset`` 只作成员判定、不迭代（源码纪律禁止的是集合**迭代**）。票面只点名【闪】，
另外两张是同一条语义的闭集成员（1 体力时扣上武将牌同样用不出来），故一并算进来；
杀 / 无懈一类"响应窗口用"的牌不算——它们救不了 1 体力时的命。
"""


def _score_jushou(query: Query, action: Action, view: PlayerView) -> float:
    """【据守】（移动版界曹仁）：结束阶段摸三张，然后把自己的武将牌**翻面**。

    翻面是 toggle（规则集 13.1）：已翻面时这一次翻面是**翻回正面**，下个回合不再被跳过
    ⇒ 三张牌纯赚；正面发动要付"跳过下个回合"，而 1 体力时那笔代价最贵（对手有整整一个
    回合动手），故低于 Pass。2 体力以上仍按既有的中等常数。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = view.players[view.seat]
    if me.flipped:
        return _item_score("翻回正面 + 三张牌", _JUSHSOU_FLIPPED_VALUE)
    if me.hp <= 1:
        return _item_score("1 体力跳回合等死", _JUSHSOU_LAST_STAND_VALUE)
    return _item_score("三张牌 vs 跳过下回合", _JUSHSOU_FACE_UP_VALUE)


def _salvage_targets(view: PlayerView) -> tuple[int, ...]:
    """【贯石斧】的发动询问**不带目标**（``SkillActivationQuery`` 只有 ``skill_id``）。

    这次【杀】是我自己打出去、刚被【闪】抵消的那一张，故目标只会是"我会打的人"，按这条
    取集合：存活的非自己座位里**不是已亮明盟友**的那些（``P(友) < 1``）。判据只排除"确定是
    盟友"的座位——未知座位（``P(友)`` 是配比里的比例）、中立座位（``(0, 0)``：2 人无身份局、
    内奸眼中的主公、反贼眼中的内奸）都算**可能的目标**。与身份后验的 fail-closed 同一条口径：
    算不出就不猜，但也不要因此把斧子判成永远不发动；反过来，已亮明盟友（``P(友) = 1``）连
    "可能被打"都不该算，否则斧子会为"打死盟友"计价。

    读法上的已知误差：真实目标不可见，故任一"可能的目标"是 1 体力就按斩杀计价。这比"永不
    发动"接近牌面（这一刀已经打出去了），比"任意局面都发动"保守；不要在打分器里补历史。
    """
    return tuple(
        player.seat
        for player in view.players
        if player.alive
        and player.seat != view.seat
        and _identity_relation(view, player.seat)[1] < 1.0
    )


def _score_axe(query: Query, action: Action, view: PlayerView) -> float:
    """【贯石斧】：弃两张牌，让**被【闪】抵消的**自己的【杀】依然造成伤害。

    两条分支（票面验收的两句话）：

    - **可能的斩杀**（目标集合里有人 1 体力，见 :func:`_salvage_targets`）：按
      :data:`_AXE_KILL_VALUE` 计分、**不扣牌价**——"能打死就不为两张牌放弃"，与
      ``_score_attack`` 的斩杀项同口径；
    - **1 点非致命伤害**：按 :data:`_AXE_SALVAGE_VALUE` − 成本；成本 = 这一问要付的两张牌
      （复合候选已在 ``picks`` 里填好 ⇒ 实际牌价；裸候选按"手里最便宜的两张"预估——与成本步
      ``_score_select_cards`` 挑牌共用 :func:`_skill_cost`，发不发动与挑哪几张算同一笔账）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    if any(view.players[seat].hp <= 1 for seat in _salvage_targets(view)):
        return _item_score("可能的斩杀（不扣牌价）", _AXE_KILL_VALUE)
    return _net_score(
        "捞回 1 点非致命伤害", _AXE_SALVAGE_VALUE, _skill_cost(view, action, 2)
    )


def _score_qianxun(query: Query, action: Action, view: PlayerView) -> float:
    """【谦逊】（界陆逊）：别的角色对自己生效的锦囊把**全部手牌**扣上武将牌，回合末才拿回。

    代价是"这一回合手牌都用不出来"。1 体力时那笔代价最贵——手里的【闪】/【桃】/【酒】
    正是保命的牌，扣上去就等于等死，故 Pass；其余情况照常发动（躲开拆 / 顺是净赚）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = view.players[view.seat]
    if me.hp <= 1 and any(
        card.type in _SELF_PRESERVATION_CARD_TYPES for card in view.self_hand
    ):
        return _item_score("1 体力扣住保命牌", _QIANXUN_LAST_STAND_VALUE)
    return _item_score("躲开拆 / 顺", _QIANXUN_VALUE)


_HAND_REQUIRED_SEAT_STEPS: frozenset[tuple[str, str]] = frozenset(
    {
        # 【义绝】的目标必须"有手牌"（规则 §十九 L2122：选择一名有手牌的其他角色）。
        ("hero.jie_guanyu.yijue", "seat"),
    }
)
"""座位步要求"目标有手牌"的技能（**公开的** ``hand_count`` 可判，不读暗牌）。

引擎的候选池**故意不按手牌收缩**（【义绝】的池只按"存活 / 不是自己"定：展示步为空时
整步取消、提交点之前就停，重入不会因目标已被拿走手牌而误取消）。代价是 AI 可能选中
一个空手目标：展示步空面 ⇒ 取消 ⇒ 不落「阶段已用」位 ⇒ 同一个出牌阶段里反复发动同一
个空操作（32 种子混合池扫里真出现过）。故 AI 用**公开**的手牌数避开空手目标。
"""


_FILL_TO_MAX_CARD_STEPS: frozenset[tuple[str, str]] = frozenset(
    {
        # 界郭嘉【遗计】（bug-batch 2026q4 票 09）：选项步选了「交给别人」之后，这一轮的
        # 意图就是**把牌交出去**。而这两步的 ``lo < hi``（1–2 张 / 0–1 张）配上逐张成本
        # 模型（:func:`_step_card_score` 给自己的手牌记 ``-牌价``）时，AI 会取最小张数
        # ⇒ 只交一张，"两张给一人"这条 R8 编码永远走不到。把它们按上限填：这里的张数
        # **不是**"顺手多给一点"的可选代价，而是玩家已经声明过的分配。
        # 票 10 起清单在**摸牌之后**下发，池里因此也含刚摸到的两张（填表不看摸牌时机）。
        ("hero.jie_guojia.yiji", "give1"),
        ("hero.jie_guojia.yiji", "give2"),
    }
)
"""``(技能 id, 步骤键)`` → 清单填表时**按上限填满**的选牌步（只影响预发动填表，不改
``_score_select_cards`` 的选牌口径）。"""


def _huangtian_lord_seat(view: PlayerView) -> int | None:
    """公开面上**主公的座位**（``identity`` 非空且是 ``lord``）——主公技的接收方。

    主公的身份是公开信息（`06`（§5「程序化约定与偏离一手」）U1-04 行 / 投影的
    ``_visible_identity``），故 AI 只读公开面就能找到他，不碰全知状态。
    """
    for player in view.players:
        if player.identity == "lord":
            return player.seat
    return None


def _score_huangtian(query: Query, action: Action, view: PlayerView) -> float:
    """主公技【黄天】：把一张【闪】/【闪电】交给张角（收益归他、成本归我）。

    候选侧的四个门之一就是"同势力"（群），故把主公按**未明敌人**处理：只有他**已亮明
    是敌人**时才不给（−1），明盟友 / 未知给正分（一张牌换主公的防御资源）。不按势力
    直接判"友"——身份局的群势力里既有忠臣也有反贼。
    """
    del query, action
    lord = _huangtian_lord_seat(view)
    if lord is None:
        return _item_score("没有主公", 0.0)
    enemy, _ally = _identity_relation(view, lord)
    if enemy >= 1.0:
        return _item_score("主公是已明敌人", -1.0)
    return _item_score("把牌交给主公", 2.0 * (1.0 - enemy))


def _score_zhiba(query: Query, action: Action, view: PlayerView) -> float:
    """主公技【制霸】（shanbao-sunce 票 01）：与主公拼点，**没赢**时他可以拿走那两张牌。

    与【黄天】同一条关系口径（`_score_huangtian`）：发动者是**别的座位**，收益归主公、
    成本（一张手牌）归自己 ⇒ 主公按**未明敌人**处理——只有他**已亮明是敌人**时才不做
    （−1，白送一张）；明盟友 / 未知给正分（一张手牌换主公两张，牌差 +1）。
    "出哪张牌"另由 :func:`_pindian_direction` 按这条关系定方向（盟友 ⇒ 出小牌让他赢）。
    """
    del query, action
    lord = _huangtian_lord_seat(view)
    if lord is None:
        return _item_score("没有主公", 0.0)
    enemy, _ally = _identity_relation(view, lord)
    if enemy >= 1.0:
        return _item_score("主公是已明敌人", -1.0)
    return _item_score("与主公拼点让他拿走两张", 2.0 * (1.0 - enemy))


def _score_jiuchi(query: Query, action: Action, view: PlayerView) -> float:
    """林包·移动版董卓【酒池】（lin-batch2 票 02，Q7 = A）：黑桃手牌当【酒】。

    **与真【酒】同一条估值**（三参包装 :func:`_score_wine`）：这一口酒只在"下一张【杀】
    正好凑成斩杀"时给正分，否则 :data:`_WINE_WASTE_PENALTY`（【酒】每回合限一次，白喝
    就再也救不了自己）。真正的候选打分仍走 ``_score_card_use`` 的 ``wine`` 分支（与真
    【酒】同一个函数），本条只满足语义表的双向同步纪律与"清单 / 被动入口"的登记口径；
    濒死那一侧由 :func:`_score_peach` 按"回复 1 点"计价（``_RESCUE_CARD_TYPES`` 含 wine）。
    """
    del action
    total = Score()
    total.add("酒（与真【酒】同一条估值）", _score_wine(query, view))
    return total.finish()


def _score_baonue(query: Query, action: Action, view: PlayerView) -> float:
    """林包·移动版董卓【暴虐】（lin-batch2 票 02，Q7 = A）：**关系感知**的主公技。

    这一问的应答者是**造成伤害的那个群势力角色**（决定者 ≠ 受益者），收益归主公：
    主公回复 1 点体力。``SkillActivationQuery`` 没有"受益者是谁"的字段，故这里按
    **主公身份公开**这一条事实自己找（:func:`_huangtian_lord_seat`，与【黄天】同一姿态）：
    主公在**我的盟友集**里（:func:`_ally_identities`，按身份阵营算）⇒ ``+1.5``
    （1 点回复 ≈ 半个 :data:`_HEAL_VALUE`，而且是一次"白拿"的机会）；否则 ``-1.0``
    （帮敌人回血是负收益）。主公 / 自己的身份读不到（无身份局）⇒ ``0.0``（不表态）。
    """
    del query, action
    lord = _huangtian_lord_seat(view)
    if lord is None:
        return _item_score("没有主公", 0.0)
    mine = _me(view).identity
    if mine is None:
        return _item_score("读不到自己的身份", 0.0)
    if "lord" in _ally_identities(mine):
        return _item_score("帮主公回血", 1.5)
    return _item_score("帮敌人回血", -1.0)


def _score_guixin(query: Query, action: Action, view: PlayerView) -> float:
    """神曹操移动版【归心】（lin-batch 票 01）：逐座位各拿一张 + **翻面**。

    **有代价**：翻面是 toggle（L783）——正面朝上时这一手会把自己翻过去，下个回合开始前
    翻回正面并**跳过整个回合**（规则 13.2）；已经背面朝上时，这一手反而是**翻回正面**的
    收益。故 ``SKILL_VALUES`` 只回答"值不值得发动"：取几张读**公开面**
    （``view.players[*]`` 的 ``alive`` / ``hand_count`` / ``equip`` / ``judge`` 判"这一座
    有没有牌可拿"），翻过去还是翻回来读 ``view.players[self].flipped``；**挑哪一张**由
    通用的 ``SELECT_CARDS`` 打分器按牌面处理（``action.picks`` 不进这一问）。

    数值：``gains`` = 有牌的其他存活角色数。背面朝上 ⇒ ``gains + 1.0``；正面朝上 ⇒
    ``gains − 1.5``（跳过自己下个回合的代价）；全场无牌（Q1 = B 的"只为翻面"）⇒
    背面 +1.0 / 正面 −1.0。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    gains = sum(
        1
        for player in view.players
        if player.seat != view.seat
        and player.alive
        and (player.hand_count or player.equip or player.judge)
    )
    if me.flipped:
        total = Score()
        total.add("各拿一张", float(gains))
        total.add("翻回正面", 1.0)
        return total.finish()
    if not gains:
        return _item_score("翻面没有收益", -1.0)
    total = Score()
    total.add("各拿一张", float(gains))
    total.add("翻面（跳过下个回合）", -1.5)
    return total.finish()


_SIZI_AI_MAX_POINTS = 3
"""【肆恣】AI 默认最多花几点（与 `_OPTION_VALUES` 的峰值档同一格）。

第 4 点只买到一个额外回合的持续时间：额外分支要求 ``X > 体力``，而 4 点只在体力上限 4 的
满池出现（``4 > 4`` 不成立）；同时它会**清空**池子——那几点的机会价见
:data:`_SIZI_AI_POINT_COST`。
"""

_SIZI_AI_TURN_VALUE = 1.2
"""一个回合末的持续期收益：摸两张 + 全场用杀者各失 1 点（含自己的回合末）。"""

_SIZI_AI_EXTRA_VALUE = 1.0
"""额外分支（``points > 体力`` 时才可能选到）的加价：无人用杀的回合末逼当前回合角色失 1 点。"""

_SIZI_AI_POINT_COST = 0.6
"""每点蓄力点的机会价（【挟志】把"获得蓄力点"的溢出变成永久加成 ⇒ 点数稀缺）。"""


def _score_sizi(query: Query, action: Action, view: PlayerView) -> float:
    """势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：**形状档**——按局面读四项公开面。

    ``SkillActivationQuery`` 只回答"值不值得发动"；挑哪个 X 由 ``_OPTION_VALUES`` 的
    「N 点」几档决定（``sizi:*`` 那一组），故这里先按 AI 会挑的档位估持续期：

    - ``charge_points`` = 现在还有几点（能撑到哪一档；0 点根本不会有候选，这里兜底保守）；
    - ``hp`` / ``hp_max`` = 额外分支的门槛（``points > hp`` 才可能定格出效果 3）；
    - ``turn_seat`` = A 族只在自己的出牌阶段出现（防"读错面"，读不到就中性）。

    数值口径 = **持续期收益 − 蓄力点的机会价**：``X`` 个回合末各摸两张、全场用杀者各失
    1 点；额外分支再加一档。读的全是公开面（体力 / 蓄力点是座位卡上的公开数），不碰
    隐藏信息。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    points = int(me.charge_points)
    if points <= 0:
        return _item_score("没有蓄力点（付不起）", _UNKNOWN_SKILL_VALUE)
    if view.turn_seat is not None and int(view.turn_seat) != int(view.seat):
        return _item_score("不是自己的出牌阶段", _UNKNOWN_SKILL_VALUE)
    duration = min(points, _SIZI_AI_MAX_POINTS)
    total = Score()
    total.add("每回合末摸两张", _SIZI_AI_TURN_VALUE * float(duration))
    if points > int(me.hp):
        total.add("额外失体力", _SIZI_AI_EXTRA_VALUE)
    total.add("蓄力点代价", -_SIZI_AI_POINT_COST * float(duration))
    return total.finish()


def _score_shi_dengai_tuntian(query: Query, action: Action, view: PlayerView) -> float:
    """势邓艾【屯田】（bingshi-qi-dengai 票 01）：**形状档**——只回答"点不点技能按钮"。

    A 族主动（零步流水线）的骨架候选按本值入选；真正的 X 由
    ``_shi_dengai_tuntian_point_value``（``_score_select_option`` 的专属分支）按
    ``charge_points`` / 弃牌堆里的三张关键牌现算。这里只要求 `points > 0` 时为正：
    至少 1 点换 1 张红桃牌（自用 / 给盟友），且 3/5/7 门槛可能触发【凿险】。
    """
    assert isinstance(action, ActivateSkill)
    del query
    me = next((player for player in view.players if player.seat == view.seat), None)
    if me is None or not me.alive:
        return _item_score("读不到自己（保守）", _UNKNOWN_SKILL_VALUE)
    if int(me.charge_points) <= 0:
        return _item_score("没有蓄力点（付不起）", _UNKNOWN_SKILL_VALUE)
    if view.turn_seat is not None and int(view.turn_seat) != int(view.seat):
        return _item_score("不是自己的出牌阶段", _UNKNOWN_SKILL_VALUE)
    total = Score()
    total.add("红桃牌", 1.0)
    total.add("蓄力点代价", -_SIZI_AI_POINT_COST)
    return total.finish()


def _score_shi_dengai_jixi(query: Query, action: Action, view: PlayerView) -> float:
    """势邓艾【急袭】（bingshi-qi-dengai 票 01）：**形状档**——按当前回合角色的敌我关系。

    ``TURN_END`` 的非锁定触发只问"是否发动"；目标选择（座位多选）由
    ``_HOSTILE_SEAT_STEPS`` 的 ``hero.shi_dengai.jixi:`` 前缀按敌人估值。这里估的是
    "弃当前回合角色一张牌"的代价 / 收益：敌人回合 = 拆敌人一张（正），盟友回合 = 拆盟友
    一张（负）。不读隐藏手牌（只有张数 / 公开装备）。
    """
    assert isinstance(action, ActivateSkill)
    del query
    turn = view.turn_seat
    if turn is None:
        return _item_score("读不到当前回合（保守）", _UNKNOWN_SKILL_VALUE)
    turn_seat = int(turn)
    if not 0 <= turn_seat < len(view.players) or not view.players[turn_seat].alive:
        return _item_score("当前回合角色不在场（保守）", _UNKNOWN_SKILL_VALUE)
    enemy, ally = _identity_relation(view, turn_seat)
    total = Score()
    total.add("顺手牵羊收益", 2.0)
    total.add("弃牌代价", -1.0 * (ally - enemy))
    return total.finish()


SKILL_VALUES: dict[str, tuple[Callable[[Query, Action, PlayerView], float], str]] = {
    # SP武将组5（sp5-mayunlu-panjun 票 01 / 02）：马术 / 公清是锁定技（没有「是否发动」，
    # 按纪律写 0.0 + 说明）；凤魄 / 观微按收益给正分。
    "hero.mayunlu.mashu": (
        _constant(0.0),
        "锁定技：距离 -1，恒生效、没有询问（不入表就是漏登记）",
    ),
    "hero.panjun.gongqing": (
        _constant(0.0),
        "锁定技：按伤害来源的攻击范围封顶 / 加一，恒生效、没有询问",
    ),
    "hero.mayunlu.fengpo": (
        _constant(2.4),
        "单目标【杀】/【决斗】后二选一：摸 X 张或 +X 伤害，X = 双方手牌 + 装备区的 ♦ 数；"
        "通常净赚 1~2 张 / 1~2 点伤害，恒高于放弃（两个选项的分差由 _OPTION_VALUES 定）",
    ),
    "hero.panjun.guanwei": (
        _constant(2.0),
        "弃一张换其摸两张 + 一个额外出牌阶段：多一段用牌窗口，通常净正（代价是自己的一张牌）",
    ),
    # sp5-pangtong-liuqi：SP庞统 / 刘琦（用户 2026-11-12 一次签）。
    "hero.pangtong_sp.guolun": (
        _constant(2.2),
        "展示对方一张手牌 → 可换一张 → 点数小的一方摸一张：换牌本身是等价交换、"
        "额外的收益是自己的牌点数更小（摸一张）或破坏对方手牌结构；通常净正",
    ),
    "hero.pangtong_sp.songsang": (
        _constant(2.6),
        "限定技：别的角色死亡时回 1 点体力或 +1 体力上限，并获得 ☆【展骥】"
        "（之后出牌阶段每次摸牌都多摸一张）——整局一次的永久收益，恒发动",
    ),
    "hero.liuqi.wenji": (
        _constant(2.0),
        "出牌阶段开始时收一张 + 本回合同名牌不能被响应：净赚一张牌，且给自己一张"
        "『穿透』的牌（对方只能挨打），通常净正",
    ),
    "hero.liuqi.tunjiang": (
        _constant(2.0),
        "结束阶段摸 X 张（X = 存活角色的势力种数）：无代价的纯收益，条件成立就发动",
    ),
    # 魏
    "hero.caocao.jianxiong": (_constant(4.0), "受伤后获得造成伤害的牌：净赚一张，恒发动"),
    # 神周瑜移动版（huo-shenzhouyu-mobile 票 01）：【琴音】是"全体 1 点"的收益（净收益按
    # 场上多寡变号，但恒有权衡⇒保守给正）；【业炎】是限定技 + 最多 3 点火焰伤害（分多少、
    # 给谁由分配弹窗的打分逐点决定）。
    "hero.shen_zhouyu_mobile.qinyin": (
        _constant(2.0),
        "弃牌阶段结束时无条件问一次：全体回复 / 全体失去 1 点，收益恒非负（选哪项由 "
        "_OPTION_VALUES 定），故给正分",
    ),
    # 神诸葛亮（huo-shenzhugeliang 票 01）：三条都是"星是稀缺资源"的正分项。
    # 七星的两行交换面候选只有恒等兜底（不枚举档）⇒ AI 实际只选"不换"，给 0 分是
    # 诚实的（不做没被要求的挑牌策略）；狂风 / 大雾 各按收益给正分。
    "hero.shen_zhugeliang.qixing": (
        _constant(0.0),
        "两行交换：候选只有恒等兜底（界面才构造答案）⇒ AI 只'不换'，中性分",
    ),
    "hero.shen_zhugeliang.kuangfeng": (
        _constant(1.2),
        "结束阶段花一张星：己方受到火焰伤害时 +1（通常是配合火杀 / 火攻），略高于放弃",
    ),
    "hero.shen_zhugeliang.dawu": (
        _constant(2.0),
        "结束阶段花星护核：非雷电伤害全免一轮，防御收益通常高于狂风",
    ),
    "hero.shen_zhouyu_mobile.yeyan": (
        _constant(4.5),
        "限定技：最多 3 点火焰伤害（整局一次）——伤害是货真价实的收益，按限定技给高分；"
        "代价（四色弃牌 + 失 3 体力）由分配弹窗的单座上限与逐点打分间接约束",
    ),
    "hero.caocao.hujia": (
        _constant(_DODGE_SKILL_VALUE),
        "主公技：视为打出一张【闪】，响应窗口里能抵消就抵消",
    ),
    "hero.simayi.fankui": (_constant(3.5), "受伤后获得来源一张牌：净赚一张，恒发动"),
    "hero.simayi.guicai": (_constant(1.0), "改判窗口：有改判能力即参与（保守给正但不高）"),
    # M6 票 01：
    "hero.xiahoudun.ganglie": (
        _constant(4.0),
        "受伤后判定：非红桃则伤害来源弃两张手牌或掉 1 点，收益恒为正",
    ),
    "hero.zhangliao.tuxi": (
        _constant(3.5),
        "放弃摸牌改为至多拿两张：净赚（拿到 ≤2 张、代价是少摸 2 张）",
    ),
    # feng-zhangjiao 票 01：张角移动版三条
    "hero.zhangjiao_mobile.leiji": (
        _constant(2.0),
        "使用 / 打出【闪】后免费判定（♠ 1/4 概率造成 2 点雷电）：无成本，恒发动",
    ),
    # jie-feng-batch2 票 02：界张角移动版三条。
    "hero.jie_zhangjiao_mobile.leiji": (
        _constant(2.5),
        "使用 / 打出【闪】后免费判定：♠ 造 2 点、♣ 回复 1 点 + 造 1 点（两个分支都对自己有利），"
        "无成本 ⇒ 恒发动",
    ),
    "hero.jie_zhangjiao_mobile.guidao": (
        _constant(1.0),
        "改判窗口：与两版【鬼才】同口径（有改判能力即参与，保守给正但不高）",
    ),
    "hero.jie_zhangjiao_mobile.huangtian": (
        _score_huangtian,
        "主公技：发动者是**别的座位**——交出一张【闪】/【闪电】的收益归张角、成本归自己；"
        "按主公的身份关系打分（明敌人不给、其余给正分）",
    ),
    "hero.zhangjiao_mobile.guidao": (
        _constant(1.0),
        "改判窗口：与两版【鬼才】同口径（有改判能力即参与，保守给正但不高）",
    ),
    "hero.zhangjiao_mobile.huangtian": (
        _score_huangtian,
        "主公技：发动者是**别的座位**——交出一张【闪】/【闪电】的收益归张角、成本归自己；"
        "按主公的身份关系打分（明敌人不给、其余给正分）",
    ),
    # huo-taishici-xunyu 票 02：火包移动版荀彧的两条
    "hero.xunyu.quhu": (
        _constant(1.5),
        "拼点：赢则让 A 打 B 1 点（B 的座位由 _HOSTILE_SEAT_STEPS 挑敌人），"
        "没赢自己挨 1 点——按期望给略正",
    ),
    "hero.xunyu.jieming": (
        _constant(2.5),
        "受伤后免费给一名角色把手牌补到 min(体力上限, 5)：净赚若干张，恒发动",
    ),
    # huo-taishici-xunyu 票 01：火包移动版太史慈【天义】——拼点赢则本阶段三条加成
    # （次数上限 +1 / 无距离 / 目标数 +1），没赢只是不能使用【杀】；净收益为正。
    "hero.taishici.tianyi": (
        _constant(2.0),
        "拼点：赢则本阶段三条【杀】加成（高收益），没赢只禁使用【杀】⇒ 恒该发动；"
        "选哪张牌由 _score_select_cards 的拼点分支按点数打分",
    ),
    # huo-dianwei-mobile 票 01：火包移动版典韦【强袭】
    "hero.dianwei_mobile.qiangxi": (
        _score_qiangxi,
        "1 点伤害换一张武器牌（净赚）或 1 点体力：有牌就弃牌；只能失血时只在能补刀 / "
        "体力充裕时发动，1 体力时自伤进濒死 ⇒ 不发动",
    ),
    # jie-huo-dianwei 票 02：界火包移动版界典韦【强袭】（组合复用 = 标版的段机 + 逐目标记账）
    "hero.jie_dianwei_mobile.qiangxi": (
        _score_qiangxi,
        "与标版同一条段机、同一代价与同 1 点伤害：可反复发动只影响**能发几次**，"
        "不改变**单次**取舍 ⇒ 沿用同一打分（有牌就弃牌 / 只能失血时看补刀与体力）",
    ),
    # huo-mobile-batch 票 01：火包移动版庞德【猛进】
    "hero.pangde_mobile.mengjin": (
        _constant(2.0),
        "自己的【杀】被【闪】抵消后弃对方一张牌：代价 = 零（弃的是对方的牌），"
        "发动前提由 ACTIVATION_PLANS 保证（本方【杀】被抵消 ∧ 对方有牌）",
    ),
    # huo-mobile-batch 票 03：火包移动版袁绍【乱击】（血裔是锁定技，按纪律**不入表**）
    "hero.yuanshao_mobile.luanji": (
        _constant(2.0),
        "两张同花色手牌当【万箭齐发】：一次群体伤害，代价是两张手牌（价值表拉平后仍为正）",
    ),
    # huo-mobile-batch 票 02：火包移动版庞统【连环】/【涅槃】
    "hero.pangtong_mobile.lianhuan": (
        _constant(1.0),
        "一张♣手牌当【铁索连环】使用或重铸：多一条使用路径 + 一条重铸出口，保守为正；"
        "重铸分支的打分由 _score_reforge 按牌值扣项",
    ),
    # huo-wolong-yanliang 票 01：火包·OL 卧龙诸葛【火计】【看破】。
    "hero.wolong_zhugeliang.huoji": (
        _constant(2.0),
        "一张红色手牌当【火攻】：多一条**伤害**路径（1 点火焰），按牌价保守为正；"
        "代价是那张红手牌本身（转化来源进弃牌堆）",
    ),
    "hero.wolong_zhugeliang.kanpo": (
        _constant(2.0),
        "一张黑色手牌当【无懈可击】：只在无懈的收集式窗口出现（问到的都是锦囊要被抵消"
        "的时点），代价是那张黑手牌，恒为正",
    ),
    # caochun-jie-wolong 票 02：界限突破-火包·界卧龙诸葛移动版的【火计】【看破】。
    # 与标准版**同值**：源区放宽到手牌 + 装备区只改「可得性」，不改单次收益（产物 / 代价 /
    # 目标面都同一条链）。【八阵】是锁定技（没有「是否发动」询问）⇒ 按纪律**不入表**。
    "hero.jie_wolong_zhugeliang_mobile.huoji": (
        _constant(2.0),
        "一张红色牌当【火攻】（来源含装备区）：多一条**伤害**路径，按牌价保守为正；"
        "代价是那张源牌本身（装备区的那张用掉后离开装备区）",
    ),
    "hero.jie_wolong_zhugeliang_mobile.kanpo": (
        _constant(2.0),
        "一张黑色牌当【无懈可击】（来源含装备区）：只在无懈的收集式窗口出现，恒为正；"
        "这条值是同步纪律 / A 族锚，运行期决策走 _score_respond 的 4.5",
    ),
    "hero.yanliang_wenchou.shuangxiong": (
        _constant(2.0),
        "摸牌阶段把 2 张额定摸牌换成 1 次判定 + 判定牌 + 本回合的颜色转化：代价是少摸"
        "一张，收益是**确定**拿到 1 张牌加一条【决斗】路径（判色事前未知 ⇒ 不按颜色"
        "条件化），保守为正",
    ),
    # jie-huo-yanliang 票 01：界限突破-火包·界颜良文丑移动版【双雄】。
    # 与标版同值：代价与收益同形（少摸一张换 1 张牌 + 一条【决斗】路径），界版多出的
    # "两张里挑一张"与"受伤后回收对方的【杀】"都只是**更好**，不改变量级。
    "hero.jie_yanliang_wenchou_mobile.shuangxiong": (
        _constant(2.0),
        "摸牌阶段展示牌堆顶两张、挑一张 + 本回合的颜色转化：代价是少摸一张，收益是确定"
        "拿到 1 张（还能挑）+ 一条【决斗】路径 + 输了决斗可回收对方的【杀】；不读任何"
        "字段（颜色 / 手牌都事前未知 ⇒ 不条件化），保守为正",
    ),
    "hero.pangtong_mobile.niepan": (
        _constant(9.0),
        "限定技：濒死时弃区域所有牌、复原、摸三张、回复至 3 点——一局一条命，问到就发动",
    ),
    "hero.yuji_mobile.guohuo": (
        _constant(1.5),
        "扣置一张手牌当任意基本牌 / 普通锦囊：多一条使用路径，但要赌其他角色的质疑（"
        "假牌会被作废，保守为正）",
    ),
    "hero.xiahouyuan.shensu": (
        _score_shensu,
        "跳判定 + 摸牌换一张无距离【杀】：常态少摸两张不划算，只在敌方 1 血能补刀时发动",
    ),
    # jie-feng-batch2 票 01：界夏侯渊【神速】（同一条判据 + 多选面）。
    "hero.jie_xiahouyuan_mobile.shensu": (
        _score_shensu,
        "同标版：敌方 1 血能补刀才发动；发动后在多选面里只勾【1】（【2】多付装备+让出"
        "出牌阶段、【3】翻面白丢一个回合，都是负分）",
    ),
    # sp1-xiahouba 票 01：夏侯霸 ☆【神速】（与标版逐字相同、同一份实现；只由【豹变】在
    # 体力 =1 时派生，免费）。
    "hero.xiahouba.shensu": (
        _score_shensu,
        "同标版：敌方 1 血能补刀才发动；派生自【豹变】（体力 =1）⇒ 没有额外代价；"
        "读 `view` 的目标体力 / 距离（`_score_shensu`）",
    ),
    # sp1-xiahouba 票 01：夏侯霸 ☆【挑衅】（派生自【豹变】，体力 ≤3）。
    "hero.xiahouba.taoxin": (
        _constant(2.0),
        "出牌阶段限一次：令一名攻击范围内含你的其他角色二选一（对你使用一张【杀】/ 让你"
        "弃置其一张牌）；不花自己的牌，免费、有合法目标就发动。目标窗口的敌我估值另住 "
        "`_luanwu_respond_value` 的 TAOXIN 分支",
    ),
    # shanbao-jiangwei 票 01：神话再临-山包·姜维的三条。
    # 【挑衅】与夏侯霸 ☆【挑衅】逐字同文、同一份段机 ⇒ 同值同说明（不读任何字段）。
    "hero.jiangwei.taoxin": (
        _constant(2.0),
        "出牌阶段限一次：令一名攻击范围内含你的其他角色二选一（对你使用一张【杀】/ 让你"
        "弃置其一张牌）；不花自己的牌，免费、有合法目标就发动。目标窗口的敌我估值另住 "
        "`_luanwu_respond_value` 的 TAOXIN 分支（与夏侯霸同一条）",
    ),
    # 【志继】是**觉醒技**：强制发动、不出"是否发动"询问 ⇒ 条目只服务"这条技能值多少"的
    # 语义表（与【自立】同姿态）；选项步由 `_OPTION_VALUES` 的 `zhiji:*` 两个通用价挑。
    "hero.jiangwei.zhiji": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问；选项之前自动演出墨字 + 语音）："
        "回复 1 点 / 摸两张，随后减 1 点上限并获得 ☆【观星】",
    ),
    # mou-jiangwei 票 01：谋攻篇-能包·谋姜维两条。
    # 【挑衅】蓄力技：**有代价**（每选一名扣 1 点蓄力），收益方向随目标有没有【杀】翻转；
    # 保守给与夏侯霸【挑衅】同档的正分（"有合法目标就发动"），说明写清有代价。
    "hero.mou_jiangwei.taoxin": (
        _constant(2.0),
        "出牌阶段限一次：选任意名其他角色（每名扣 1 点蓄力点），令其对你出一张无距离限制的"
        "【杀】或交给你一张牌；有代价（蓄力点），但换到的牌 / 逼出的【杀】都值 ⇒ 有目标就发动",
    ),
    # 【志继】觉醒技：强制发动、不出「是否发动」询问 ⇒ 语义表条目（与【自立】同姿态）。
    "hero.mou_jiangwei.zhiji": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：减 1 点体力上限，令任意名角色"
        "获得「北伐」（持标者只能对施加者或自己使用牌，直到施加者的下个回合开始）",
    ),
    # ☆【观星】（觉醒后才有实例）：与诸葛亮【观星】同值（同一份实现）。
    "hero.jiangwei.guanxing": (
        _constant(3.0),
        "准备阶段观看牌堆顶 min(存活数,5) 张并按任意顺序放回：改善摸牌 + 控判定",
    ),
    # jie-shan-batch 票 03（用户 2026-12-15 签「同意」）：界姜维三条。
    # 【挑衅】目标池 = 任意其他角色（更容易找到目标）、选项 1 有显式攻击范围门 ⇒ 仍免费、
    # 有合法目标就发动；常量与标版同值，不读任何字段。
    "hero.jie_jiangwei.taoxin": (
        _constant(2.0),
        "出牌阶段限一次：令一名其他角色二选一（若你在其攻击范围内，对你使用一张【杀】/ 让你"
        "弃置其一张牌）；不花自己的牌，免费、有合法目标就发动。目标窗口的敌我估值另住 "
        "`_luanwu_respond_value` 的 TAOXIN 分支",
    ),
    "hero.jie_jiangwei.zhiji": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：回复 1 点 / 摸两张，随后减 1 点"
        "上限并获得**界版** ☆【观星】",
    ),
    "hero.jie_jiangwei.guanxing": (
        _constant(3.0),
        "准备阶段观看牌堆顶 3 / 5 张（按存活数）并按任意顺序放回；全部置底可于结束阶段再次观星"
        "（与界诸葛亮【观星】同一份实现）；`_constant` **不读任何字段**",
    ),
    # sp1-xiahouba 票 01：夏侯霸 ☆【神速】（与标版同一份判据 + 同一份实现）。
    "hero.xuchu.luoyi": (
        _constant(2.0),
        "少摸一张换本回合【杀】/【决斗】+1：进攻回合值得",
    ),
    "hero.zhenji.luoshen": (
        _constant(3.0),
        "准备阶段判定：黑色则白拿一张并可继续，红色才停——恒为正",
    ),
    "hero.zhenji.qingguo": (_constant(2.0), "黑色手牌当【闪】：多一条防御路径"),
    "hero.guojia.tiandu": (_constant(2.0), "获得此判定牌：额外一张手牌"),
    "hero.guojia.yiji": (_constant(4.5), "受伤后摸两张并可分配：净赚两张"),
    # 蜀
    "hero.liubei.rende": (_score_rende, "给牌是成本；首次给到两张以上回复 1 点 ⇒ 受伤时值得"),
    "hero.liubei.jijiang": (
        _constant(_RESPOND_VALUE),
        "主公技：①求助窗口视为打出【杀】（南蛮 / 决斗，免费）；②出牌阶段主动**使用**【杀】"
        "（票 20：目标由自己选、盟友代付那张牌，占自己的使用次数）——**免费**、只读"
        "`view` 的敌我估值（目标步登记为对手）；唯一的频率闸门是机械锁（同一出牌阶段里"
        "发动后直到出过【杀】或新阶段开始前不再出现），故常量=始终愿意",
    ),
    "hero.guanyu.wusheng": (_constant(2.0), "红色牌当【杀】：多一条进攻路径，按牌价保守为正"),
    "hero.zhaoyun.longdan": (_constant(2.0), "【杀】⇄【闪】互转：攻防两便"),
    "hero.machao.tieqi": (_constant(2.5), "使用【杀】后判定，通过则目标不可响应：助此【杀】命中"),
    "hero.zhugeliang.guanxing": (_constant(3.0), "准备阶段观看牌堆顶并按任意顺序放回：改善摸牌"),
    "hero.huangyueying.jizhi": (_constant(3.0), "使用非延时锦囊时摸一张：净赚"),
    # yijiang-2014-round3 票 03：曹真移动版【司敌】——两个自动预发动入口（①②各一问）。
    # jie-yijiang-2014-wuyi-caozhen 票 01：界吴懿移动版【奔袭】（用户 2026-11-18 签）。
    # 代价 = 弃置任意张（≥1），收益 = 本阶段距离 −X + 下一张牌多指定 + 一次摸五张的机会；
    # 收益通常远大于一张最便宜的牌 ⇒ 净正。
    "hero.jie_wuyi_mobile.benxi": (
        _constant(2.2),
        "出牌阶段开始时弃任意张（≥1）：本阶段距离 −X、下一张基本牌/普通锦囊可额外指定至多 X 名"
        "距离 1 的角色、那张牌造成过伤害再摸五张——有代价（弃置）但通常净赚",
    ),
    # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】（预测型；用户 2026-11-18 签）。
    # 无代价、② 是**强制兑现**（中了一律有收益：摸一张 / 二选一），故给正分；"预测得准不准"
    # 打分器读不到（预测目标不在任何载荷里），只按"这条技能还能不能发动"定价。
    "hero.jie_caozhen_mobile.sidi": (
        _constant(1.8),
        "① 使用非延时锦囊后免费指定一名敌人 + 预测其下一张牌的唯一目标（无代价、可反复攒）；"
        "② 命中即强制兑现：目标是自己 ⇒ 摸一张；否则「取消 + 对其 1 点伤害」或「摸两张」"
        "——两项都是净收益，故发动分永远为正（预测准确性不在打分器可见范围内）",
    ),
    "hero.caozhen_mobile.sidi": (
        _constant(2.0),
        "① 使用【闪】后把牌堆顶一张扣上武将牌（免费攒牌，通常净正）；② 别人的出牌阶段开始时"
        "移去一张令其本阶段【杀】上限 −1（控制对手输出，一张牌换一次限制）",
    ),
    # yijiang-2014-round3 票 01：一将成名-2014 吴懿【奔袭】——锁定技、零询问 ⇒ 这一条只服务
    # "这条技能值多少"的语义表（锁定技不入 `_COVERAGE_CASES`：没有可发动的一问）。
    "hero.wuyi.benxi": (
        _constant(0.0),
        "锁定技：本回合每用一张牌距离 −1；与所有其他角色距离均为 1 时无视防具、"
        "【杀】目标数 +1——恒生效、没有询问、没有代价（价值已在候选面里体现，不额外加分）",
    ),
    # 吴
    "hero.sunquan.zhiheng": (_score_zhiheng, "弃任意张摸等量：换牌质量（弃【桃】/【闪】扣分）"),
    "hero.ganning.qixi": (_constant(2.0), "黑色牌当【过河拆桥】：多一条拆牌路径"),
    "hero.lvmeng.keji": (_score_keji, "未出过【杀】就跳过弃牌阶段：保住超出上限的手牌"),
    "hero.huanggai.kurou": (_score_kurou, "失去 1 点体力换两张牌；1 点体力时不换（会濒死）"),
    "hero.zhouyu.yingzi": (_constant(2.5), "摸牌阶段多摸一张：净赚一张"),
    # 神话再临-山包·孙策（shanbao-sunce 票 01）——五条技能的语义表。
    "hero.sunce.jiang": (
        _constant(2.5),
        "钩子：使用【决斗】/红【杀】指定目标后、或成为其目标后摸一张——**无代价**、"
        "每次事件白拿一张；触发频率高（决斗 / 红杀是常见牌），与【英姿】(2.5) 同档。"
        "不读任何字段",
    ),
    "hero.sunce.hunzi": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』）：减 1 点上限、获得 ☆【英姿】/☆【英魂】。"
        "不读任何字段",
    ),
    "hero.sunce.zhiba": (
        _score_zhiba,
        "主公技：与主公拼点——他**没赢**时拿走那两张（我成本一张手牌、他净赚两张）。"
        "按主公的身份关系打分（明敌人不做、其余为正）；出哪张牌由 `_pindian_direction` "
        "按同一条关系定方向（盟友 ⇒ 出小牌让他赢）",
    ),
    "hero.sunce.yingzi": (
        _constant(2.5),
        "摸牌阶段多摸一张：净赚一张（与 hero.zhouyu.yingzi 同文同值；觉醒后才有实例）。"
        "不读任何字段",
    ),
    # 界孙策（shanbao-sunce 票 02）：四条非锁定技能各一条；☆【英姿】是**锁定技** ⇒ 不入表
    # （`_missing_entries` 跳过 `locked=True`，与界周瑜【英姿】同姿态）。
    "hero.jie_sunce.jiang": (
        _constant(2.5),
        "与标孙策【激昂】同文同值：无代价、每次事件白拿一张。不读任何字段",
    ),
    "hero.jie_sunce.hunzi": (
        _constant(0.0),
        "觉醒技**强制发动**：`hp < 3` 即觉醒，减 1 点上限、获得界☆【英姿】/☆【英魂】。不读任何字段",
    ),
    "hero.jie_sunce.zhiba": (
        _score_zhiba,
        "与标孙策【制霸】同一份段机与关系口径（主公是已明敌人 ⇒ 不做；否则正分）",
    ),
    "hero.jie_sunce.yinghun": (
        _constant(2.5),
        "与标孙策 / 孙坚移动版【英魂】同文同值（选项按 X + 敌我另由 `_score_yinghun_option` 定）。"
        "不读任何字段",
    ),
    "hero.sunce.yinghun": (
        _constant(2.5),
        "准备阶段且已受伤：①令其摸X张再弃1 ②令其摸1再弃X（X = 已损失体力值，牌数不足弃光）。"
        "**没有代价**，候选只在「已受伤 + 有其他存活角色」时出现（与孙坚移动版同文同值）。"
        "不读任何字段",
    ),
    "hero.zhouyu.fanjian": (_score_fanjian, "交付一张牌令目标猜花色：猜错即受伤"),
    "hero.daqiao.guose": (_constant(2.0), "方块牌当【乐不思蜀】：多一条控制路径"),
    "hero.daqiao.liuli": (_score_liuli, "弃一张牌转移【杀】的目标：避免自己受击"),
    "hero.luxun.lianying": (_constant(3.0), "失去最后一张手牌后摸一张：补牌"),
    "hero.sunshangxiang.jieyin": (_score_jieyin, "弃两张手牌令双方各回复 1 点：自己回血"),
    "hero.sunshangxiang.xiaoji": (_constant(3.0), "失去装备后摸两张：净赚两张"),
    # 群
    "hero.huatuo.jijiu": (_constant(2.0), "红色牌当【桃】（限回合外）：多一条救命路径"),
    "hero.huatuo.qingnang": (_score_qingnang, "弃一张手牌令已受伤角色回复 1 点"),
    "hero.diaochan.lijian": (_score_lijian, "弃一张牌令两名男性决斗：伤害转嫁"),
    "hero.diaochan.biyue": (_constant(2.5), "结束阶段摸一张：净赚一张"),
    # M6 票 07：界甘宁 / 界貂蝉（否定分类四层的第一批真实载体）
    "hero.jie_ganning.qixi": (_constant(2.0), "黑色牌当【过河拆桥】：与标准【奇袭】同一条转化"),
    "hero.jie_ganning.fenwei": (
        _constant(2.5),
        "限定技：让多目标锦囊对若干目标无效——保护己方 / 削弱敌方的群体锦囊",
    ),
    "hero.jie_diaochan.lijian": (
        _score_lijian,
        "与标准【离间】同一条三步清单；虚拟【决斗】不可响应，收益更高",
    ),
    "hero.jie_diaochan.biyue": (_constant(2.5), "结束阶段摸一 / 两张：净赚"),
    # M6 票 08：手牌上限双轴 + 界周瑜 / 界夏侯惇 / 界黄月英
    "hero.jie_zhouyu.fanjian": (
        _constant(2.5),
        "交出一张手牌换取目标二选一：弃同花色牌或失去 1 点体力——多数时候是净赚",
    ),
    "hero.jie_xiahoudun.ganglie": (
        _constant(3.5),
        "受伤后判定：红打来源 1 点 / 黑拆来源一张——两条分支都为正",
    ),
    "hero.jie_xiahoudun.qingjian": (
        _constant(2.0),
        "别人回合获得牌后给牌换当前回合角色 +X 手牌上限：给低价值牌即可",
    ),
    "hero.jie_huangyueying.jizhi": (
        _constant(3.0),
        "使用非转化锦囊摸一张（延时类也触发）；摸到基本牌还能弃它换本回合 +1 手牌上限",
    ),
    # M6 票 09：牌标签的首个载体——界甄姬【洛神】（与标准版同一条循环 + 标签）
    "hero.jie_zhenji.luoshen": (
        _constant(3.0),
        "准备阶段判定：黑色则白拿一张并可继续，且获得的牌本回合不占手牌数",
    ),
    "hero.jie_zhenji.qingguo": (_constant(2.0), "黑色手牌当【闪】：与标准【倾国】同一条转化"),
    # M6 票 10：武将牌上的牌区的首个载体——界陆逊【谦逊】/【连营】
    "hero.jie_luxun.qianxun": (
        _score_qianxun,
        "别的角色的普通锦囊 / 延时锦囊对自己生效时把全部手牌扣上武将牌：躲开拆顺，回合末拿回。"
        "代价 = 这一回合手牌用不出来，1 体力且手里有续命牌（【闪】/【桃】/【酒】）时不发动"
        "（票 22；读 view.players[self].hp 与 view.self_hand）",
    ),
    "hero.jie_luxun.lianying": (
        _constant(2.5),
        "失去最后的手牌后令至多 X 名角色各摸一张：【谦逊】扣光手牌时白赚 X 张",
    ),
    # M6 票 11：额外回合 / 轮次的首个载体——界吕蒙【博图】
    "hero.jie_lvmeng.botu": (
        _constant(5.0),
        "执行一个额外的回合（完整六阶段）：一次免费的整回合，收益远高于一次用牌；"
        "「每轮限 X 次」由技能前提自己收住",
    ),
    # M6 票 20：票 04–11 的界将补齐语义条目（此前只有表 05–18 的批次，正向检查只看标准表
    # 时看不出来）。觉醒技（潜心 / 勤学）**强制发动**、引擎从不出示"是否发动"询问，条目取
    # 0.0 并在说明里点名；它们由构造测试与 M6 金录像覆盖，不是"AI 主动发动"。
    "hero.jie_guanyu.wusheng": (
        _constant(2.0),
        "红色牌当【杀】：与标准【武圣】同一条转化，多一条进攻路径",
    ),
    "hero.jie_guanyu.yijue": (
        _constant(2.5),
        "弃一张牌令目标展示一张手牌：红则拿走并可回复、黑则封住其技能与手牌——两条都为正",
    ),
    "hero.jie_machao.tieqi": (
        _constant(2.5),
        "使用【杀】后判定，通过则目标不可响应：与标准【铁骑】同一条助命中",
    ),
    "hero.jie_zhangfei.tishen": (
        _constant(3.5),
        "限定技：准备阶段回复至体力上限并摸『实际回复值』张——一次大回复 + 补牌",
    ),
    "hero.jie_xushu.zhuhai": (
        _constant(2.0),
        "其他角色的结束阶段对其使用一张【杀】：回合外的一刀，条件由距离 / 次数收住",
    ),
    "hero.jie_xushu.qianxue": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：条目只为满足正向检查，"
        "由构造测试与 M6 金录像覆盖",
    ),
    "hero.jie_xushu.jianyan": (
        _constant(2.5),
        "☆ 出牌阶段：看牌堆顶一张按类别 / 颜色亮出并令一名男性角色获得——净赚一张",
    ),
    "hero.jie_lvmeng.keji": (
        _score_keji,
        "未出过【杀】就跳过弃牌阶段：与标准【克己】同口径，保住超出上限的手牌",
    ),
    "hero.jie_lvmeng.qinxue": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：减上限后由选项步问摸两张 / 回复",
    ),
    "hero.jie_lvmeng.gongxin": (
        _constant(2.5),
        "☆ 出牌阶段：观看一名其他角色的手牌并处理其中一张红桃牌——信息 + 一张牌",
    ),
    # 票 01：神吕蒙移动版（与界吕蒙 ☆攻心共用同一条流水线；涉猎是阶段体 + 手写选牌）
    "hero.shen_lvmeng_mobile.gongxin": (
        _constant(2.5),
        "出牌阶段限一次：观看一名其他角色的手牌并处理其中一张红桃牌——信息 + 一张牌"
        "（与界吕蒙 ☆攻心同一条流水线、同一语义；座位步的敌我估值走 'gongxin:' 前缀）",
    ),
    "hero.shen_lvmeng_mobile.shelie": (
        _constant(2.0),
        "摸牌阶段放弃摸牌、改为亮五张并按每种花色至多取一张（0~4 张）：换掉固定的两张摸牌，"
        "取到 2 张以上就是净赚；亮牌公开、不额外读隐藏信息",
    ),
    # 本票：移动版界曹仁【据守】——结束阶段摸三张，然后翻面
    "hero.jie_caoren_mobile.jushou": (
        _score_jushou,
        "结束阶段摸三张、然后把武将牌翻面：三张牌是净赚，代价是下个回合被跳过。"
        "已翻面时这一次是翻回正面（不跳回合）⇒ 恒发动；正面且 1 体力 ⇒ Pass（票 22；"
        "读 view.players[self].flipped 与 hp）",
    ),
    # M6 票 14：界·魏 A（曹操 / 司马懿 / 张辽 / 许褚）
    "hero.jie_caocao.jianxiong": (
        _constant(4.0),
        "受伤后获得造成伤害的牌**并摸一张牌**：净赚两张，恒发动",
    ),
    "hero.jie_caocao.hujia": (
        _constant(_DODGE_SKILL_VALUE),
        "主公技：①求助窗口视为打出【闪】；②决定者（盟友）让主公白摸一张——两条都为正",
    ),
    "hero.jie_simayi.fankui": (
        _constant(3.5),
        "受到 1 点伤害后获得伤害来源的一张牌：逐点触发 ⇒ 每次伤害赚得更多",
    ),
    "hero.jie_simayi.guicai": (
        _constant(1.0),
        "改判窗口：与标准【鬼才】同口径（有改判能力即参与，保守给正但不高）",
    ),
    "hero.jie_zhangliao.tuxi": (
        _constant(3.5),
        "少摸任意张换等量张他人手牌：至多 2 张，牌数不变但换牌质量更高",
    ),
    "hero.jie_xuchu.luoyi": (
        _constant(2.5),
        "亮三张拿基本牌 / 武器牌 /【决斗】并放弃摸牌，换**跨回合**的【杀】/【决斗】+1",
    ),
    # M6 票 15：界·魏 B（郭嘉 / 李典）
    "hero.jie_guojia.tiandu": (_constant(2.0), "获得此判定牌：与标准【天妒】同一条收益"),
    "hero.jie_guojia.yiji": (
        _constant(4.5),
        "受伤后先摸两张、再按清单分配（票 10：摸牌在清单之前；票 12：摸牌只在"
        "**接受发动之后** ⇒ 第一问只问「是否发动」、第二问才填清单；分配走 other 的正分）",
    ),
    "hero.jie_lidian.xunxun": (
        _constant(2.5),
        "摸牌阶段看四张并把有用的两张置顶：改善自己接下来摸到的两张",
    ),
    "hero.jie_lidian.wangxi": (
        _constant(2.5),
        "造成 / 受到 1 点伤害后摸两张、交出其中一张：净赚一张且能补队友",
    ),
    # M6 票 16：界·蜀（刘备 / 赵云 / 诸葛亮）
    "hero.jie_liubei.rende": (
        _score_jie_rende,
        "给牌是成本；本阶段第二张换一次「视为使用一张基本牌」（AI 按给两张估）",
    ),
    "hero.jie_liubei.jijiang": (
        _constant(_RESPOND_VALUE),
        "主公技：①求助窗口视为使用 / 打出【杀】；②盟友回合外打出【杀】时令主公摸一张；"
        "③与标准版同一条出牌阶段主动**使用**【杀】的入口（票 20：免费，只读 `view` 的"
        "敌我估值，频率由机械锁兜住）",
    ),
    # 谋攻篇-知包·谋刘备（mou-gong-zhi-mouliubei 票 01）。
    "hero.mou_liubei.rende": (
        _constant(2.5),
        "蓄力技（0/8）：给牌换等量蓄力点、每回合限一次可花 2 点视为使用一张基本牌；"
        "骨架候选本身只值「愿意点」（给几张 / 用哪一档由后续步骤定），故取略高于一张牌的常量。"
        "没有代价也能空发（满蓄力点时白送牌），AI 靠后续步骤的估值收手",
    ),
    "hero.mou_liubei.jijiang": (
        _constant(_RESPOND_VALUE),
        "主公技：出牌阶段结束时令一名蜀势力盟友二选一（视为对其使用【杀】 / 跳过其下个"
        "出牌阶段）——免费，价值取决于是不是敌人，按固定值「愿意发动」（目标是先选定的）。",
    ),
    "hero.mou_liubei.zhangwu": (
        _constant(0.0),
        "锁定技：①② 都只在死亡时强制跑、没有『是否发动』；颜色句是连续型禁令 + 转化白名单，"
        "不产生可打分动作（照【马术】/【公清】的锁定技口径。唯一要答的一问是『选择一种颜色』，"
        "分值见 _OPTION_VALUES 的 zhangwu:*）",
    ),
    "hero.jie_zhaoyun.longdan": (
        _constant(2.0),
        "【杀】⇄【闪】与 酒⇄桃 四向互转：攻防与自救都多一条路径",
    ),
    "hero.jie_zhaoyun.yajiao": (
        _constant(2.5),
        "回合外使用 / 打出手牌时亮一张：类别相同则白拿一张，否则可拆对手一张",
    ),
    "hero.jie_zhugeliang.guanxing": (
        _constant(3.0),
        "准备阶段看牌堆顶五张（存活 < 4 时三张）；全置底还能在结束阶段再看一次",
    ),
    # M6 票 17：界·吴（孙权 / 黄盖 / 大乔 / 孙尚香）。【诈降】是锁定技（没有「是否发动」
    # 询问），由构造测试与"苦肉真的触发它"的 AI 场景覆盖，不在此表。
    "hero.jie_sunquan.zhiheng": (
        _score_zhiheng,
        "与标准【制衡】同一条单步清单；弃光所有手牌多摸一张",
    ),
    "hero.jie_sunquan.jiuyuan": (
        _score_jie_jiuyuan,
        "决定者 = 正在回复体力的吴势力角色：自己摸一张，把这次回复转给主公",
    ),
    "hero.jie_huanggai.kurou": (
        _score_jie_kurou,
        "弃一张牌 + 失去 1 点体力换【诈降】摸三张；1 点体力时不换",
    ),
    "hero.jie_daqiao.guose": (
        _score_jie_guose,
        "二选一（方块牌当【乐不思蜀】/ 弃方块并解掉场上一张），选择结束后摸一张",
    ),
    "hero.jie_daqiao.liuli": (
        _score_liuli,
        "与标准【流离】同一条两步清单：弃一张牌把【杀】转移给合法新目标",
    ),
    "hero.jie_sunshangxiang.jieyin": (
        _score_jie_jieyin,
        "成本 1 张牌：较高的摸一张、较低的回复 1 点；体力相同则两种效果都不执行",
    ),
    "hero.jie_sunshangxiang.xiaoji": (
        _constant(3.0),
        "与标准【枭姬】同一条零步钩子：失去装备区里的一张牌后摸两张",
    ),
    # 装备技（W4-4）：会问"是否发动"的 5 条非锁定装备都要有正分条目——缺省
    # ``_UNKNOWN_SKILL_VALUE = -1.0 < Pass(0)`` ⇒ 不入表就永不发动（雌雄无法复现的根因）。
    # 票 22 之前一律是常量正分（"正分 ⇒ 永远发动"，成本 / 收益不建模，见票面"不做收益模型
    # 调参"）；票 22 起【贯石斧】换成 `_score_axe`（成本 = 两张牌，净收益低于 Pass 不发动），
    # 其余四条仍是常量。
    "equip.double_sword": (_constant(2.0), "雌雄双股剑：令异性目标弃一张或你摸一张"),
    "equip.green_dragon_blade": (_constant(2.0), "青龙偃月刀：被抵消后再补一张【杀】"),
    "equip.axe": (
        _score_axe,
        "贯石斧：弃两张令被抵消的【杀】依然造成伤害。可能的斩杀 ⇒ 恒发动（击杀不扣牌价）；"
        "否则 1 点非致命伤害 − 这一问要付的两张牌价，净收益低于 Pass 就不发动（票 22；读"
        "action.picks / view.self_hand 的牌价与 PlayerPublic.hp 与 identity）。裸候选没有"
        "picks 时成本按'手里最便宜的两张'预估（装备区的牌不进预估），AI 自己填表时 picks 在",
    ),
    # 票 09：朱雀羽扇从「转化候选」（AI 在普通【杀】/ 火【杀】之间挑）改成**询问式**
    # （"当你使用普通【杀】时，可以将其转化为火【杀】"）⇒ 它变成会问"是否发动"的非锁定
    # 装备技，必须有自己的正分条目，否则 `_UNKNOWN_SKILL_VALUE` 让 AI 永不转化。
    # 恒发动：换的是**同一张牌**（不额外付成本），而火伤在【藤甲】/【铁索连环】上只增不减。
    "equip.vermilion_feather_fan": (
        _constant(2.0),
        "朱雀羽扇：把手里的普通【杀】转成火【杀】。不付额外成本，火伤只增不减 ⇒ 恒发动",
    ),
    "equip.qilin_bow": (_constant(2.0), "麒麟弓：造成伤害时弃目标的一匹坐骑"),
    "equip.ice_sword": (_constant(2.0), "寒冰剑：防止伤害并依次弃目标两张牌"),
    # W4-fix-2：丈八蛇矛的转化【杀】候选已收回，AI 改从清单填 —— 没有条目就落在
    # `_UNKNOWN_SKILL_VALUE = -1.0` 上、永不发动（五条转化技的覆盖判据会红）。
    "equip.serpent_spear": (_constant(2.0), "丈八蛇矛：两张手牌当【杀】使用或打出"),
    # M6 票 18：界·群（华佗 / 吕布 / 华雄 / 公孙瓒）。【无双】【耀武】【义从】是锁定技，
    # 没有「是否发动」询问，故不进本表；【急救】与标准版共用同一条转化声明，但仍需要
    # 自己的语义条目（三向同步检查按技能 id 逐条核）。
    "hero.jie_huatuo.jijiu": (_constant(2.0), "红色牌当【桃】（限回合外）：与标准【急救】同一条转化"),
    "hero.jie_huatuo.chuli": (
        _score_chuli,
        "弃自己与若干名势力互异角色各一张牌；黑桃牌的角色各摸一张（拆牌为主）",
    ),
    "hero.jie_lvbu.liyu": (
        _constant(3.0),
        "使用【杀】造成伤害后获得其区域内一张牌：非装备则其摸一张，装备则开一次决斗",
    ),
    "hero.jie_huaxiong.shizhan": (
        _score_shizhan,
        "令一名其他角色视为对我使用【决斗】：手里有【杀】才赌，1 点体力不赌",
    ),
    "hero.jie_gongsunzan.qiaomeng": (
        _constant(3.0),
        "使用【杀】造成伤害后选其区域里一张牌：坐骑获得、其余弃置（净赚）",
    ),
    # 票 03：风包黄忠【烈弓】——自己的出牌阶段里，条件成立的目标不能闪
    "hero.huangzhong.liegong": (
        _constant(3.0),
        "使用【杀】指定目标后封【闪】：条件多由当前体力 / 攻击范围自动满足，助这一刀命中",
    ),
    # 界限突破-风包·移动版（jie-feng-batch 票 01）
    "hero.jie_huangzhong_mobile.liegong": (
        _constant(3.0),
        "使用【杀】指定目标后：满足条件 1 封【闪】、满足条件 2 该目标受 +1 伤害；"
        "**没有成本**（两个判据都由引擎现算，AI 只答是否发动）⇒ 恒发动",
    ),
    # 界限突破-风包·移动版·界魏延（jie-feng-batch 票 02）
    "hero.jie_weiyan_mobile.kuanggu": (
        _constant(2.0),
        "造成 1 点伤害后（距离 ≤ 1）**每点各问一次**：发动后二选一（选项分值见 "
        "`_OPTION_VALUES`）；没有成本 ⇒ 恒发动",
    ),
    "hero.jie_weiyan_mobile.qimou": (
        _score_qimou,
        "限定技：体力 ≤ 1 时不发动（自伤会进濒死），否则正分；X 取最小（选项分值见 "
        "`_OPTION_VALUES`），距离 -X / 【杀】上限 +X 本回合有效",
    ),
    # 自制包·韬·刘备自制版（2026-10-31 票 01）
    "hero.tao_liubei.congtao": (
        _constant(4.0),
        "他人（或自己）的【杀】落到攻击范围内的其他角色时：观看牌堆顶两张、一张交给"
        "【杀】的使用者、另一张置入弃牌堆或放回牌堆顶——**没有成本**，最差也是把一张牌"
        "送给自己人，故恒发动",
    ),
    "hero.tao_liubei.yiqi": (
        _constant(5.0),
        "限定技：看弃牌堆顶 x 张、拿走其中一种类型的全部，并把武将牌换成【武圣】+【咆哮】"
        "——一次性转变，x ≥ 1 时发动到底（候选只在 x ≥ 1 时出现）",
    ),
    # lei-batch 票 01：郝昭【镇骨】——结束阶段选一名其他角色，两次结算都把手牌调成与
    # 我相同（我更多 ⇒ 他摸、我少 ⇒ 他弃）。代价为零、收益随局面走，读不出隐藏信息，
    # 故保守给正：结算方向按"我的手牌数 − 他的"能不能朝他有利可图来判（这里只做
    # "发起不亏"这一层，具体调多少由引擎在回合末现算）。
    "hero.haozhao.zhengku": (
        _constant(2.0),
        "结束阶段选一名其他角色，你的回合末与他的下个回合末各把手牌调成与你相同"
        "（摸牌终值至多 5）：没有代价、只调整对手手牌数，恒发动为正",
    ),
    # lei-batch 票 02：张绣【雄乱】/【从谏】。
    "hero.zhangxiu.xiongluan": (
        _constant(6.0),
        "限定技 + 代价 = 废除自己的判定区与装备区（永久，一次性）：换来本回合对其无距离"
        "与次数限制 + 其不能使用或打出手牌；限定技整局一次、且废除后发不动 ⇒ 恒发动到底"
        "（读 view 只判「还有区域可废」，候选不出现时根本不到这里）",
    ),
    # lei-shenganning 票 01：神甘宁【魄袭】/【劫营】。
    # 【魄袭】的收益全在"四色选牌"那一问（档位 0/1/3/4 都可能），而 `SKILL_VALUES` 只管
    # "要不要发动"——付不起也照发（弃置是**效果**、不是代价），四色凑不齐时出口是放弃，
    # 故这里恒给正值：不发动就一张都看不到。
    "hero.shen_ganning.poxi": (
        _constant(2.5),
        "出牌阶段限一次：看一名其他角色的手牌、再（可选）弃四色各一换 0/1/3/4 档效果。"
        "**没有代价**——弃置是效果不是成本，凑不出四色时出口是「放弃」 ⇒ 恒发动为正；"
        "读 `view.players`（座位步的敌我估值走 'poxi:' 前缀）与 `view.self_hand`"
        "（`legal_actions` 里的 ActivateSkill 骨架），四色选牌那一问由通用 SELECT_CARDS"
        "打分器按牌面处理",
    ),
    # 【劫营】只在**结束阶段**问（交出营），而营留在自己身上同样享受三条加成
    # （摸牌 +1 / 【杀】次数 +1 / 手牌上限 +1）：交给别人只是"到点拿走他的手牌"，
    # 收益取决于场面，故给一个保守的正值（交给别人后 ③ 至少能拿他一张手牌）。
    "hero.shen_ganning.jieying": (
        _constant(1.5),
        "结束阶段可以把营交给一名其他角色；他回合结束时我拿走其所有手牌"
        "（营的三条加成在我身上也照享）。**没有代价**（①③ 是强制段、不问）⇒ 保守给正；"
        "读 `view.players`（座位步走 'jieying:' 前缀：接下营的人是我要抢的对象）",
    ),
    # lei-batch 票 03：诸葛瞻【罪论】（非锁定；【父荫】是锁定技，不需要条目）。
    "hero.zhugezhan.zuilun": (
        _constant(3.0),
        "结束阶段看牌堆顶三张、按满足的选项数拿走 0~3 张（其余按序放回牌堆顶）："
        "拿到的张数只增不减，X=0 时还要与一名其他角色各失 1 点体力 ⇒ 恒发动为正",
    ),
    "hero.zhangxiu.congjian": (
        _constant(2.5),
        "成为多目标普通锦囊的目标时，交出一张牌换摸 1 张（装备牌换 2 张）：净赚 0 / 1 张、"
        "且给的对象是这张牌的其他目标（常为盟友），保守给正",
    ),
    # 自制包·韬·曹操（tao-caocao 票 01）：【鸿志】是锁定技（不问发动 ⇒ 不入表），
    # 【倡义】是"别人出牌阶段结束时主动问"的非锁定技。
    # 自制包·锋·于禁（feng-yujin 票 01 / 07 / 08）：两条都是"没有代价"的技能 ⇒ 恒发动为正；
    # 【定乱】的限次在目标侧（每名角色整局至多被定乱 1 次），于禁可以反复发动。
    "hero.feng_yujin.dingluan": (
        _constant(1.5),
        "每轮开始时（非共享：只问于禁）：展示一名角色的至多 X 张牌并标记"
        "【定乱】——不搬牌、不弃牌，没有代价；标记让那些牌不能当【杀】、进弃牌堆时其拥有者"
        "摸一张。候选出现即说明 X>0 且还有没被定乱过的角色 ⇒ 恒发动为正",
    ),
    # feng-guanyu 票 01：锋·关羽【单骑】——别人的准备阶段把**整手同色牌**压成一张【决斗】/ 火【杀】
    # 打向当前回合角色。牌越打越多，但每张都是"本来未必用得上"的牌；估值按"一张可用牌 + 一次
    # 消耗对手响应"给 1.5（颜色二选一的分值见 `_OPTION_VALUES` 的 `danqi:*`）。
    "hero.feng_guanyu.danqi": (
        _constant(1.5),
        "别人的准备阶段：把该色全部手牌当一张【决斗】/ 无距离限制的火【杀】对其使用；"
        "转化来源是整手同色牌，等于一次性兑现 ⇒ 恒为正（1.5）；颜色二选一的分值见"
        "`_OPTION_VALUES` 的 `danqi:black` / `danqi:red`",
    ),
    # feng-guanyu 票 01：锋·关羽【心汉】——觉醒技（**强制发动，不问**），这一条只是机械登记；
    # 第二段的甲乙丙丁 / 选座步各由 `_OPTION_VALUES` 与 `_SEAT_TARGET_VALUE` 打分。
    "hero.feng_guanyu.xinhan": (
        _constant(3.0),
        "觉醒技：累计造伤 + 回复 ≥ 6 时强制发动，改势力为蜀并可依次对不同角色执行四项"
        "（每项一次）。『是否发动』永远不问（`SkillType.AWAKENING`）⇒ 本条目只做机械登记；"
        "四项的分值见 `_OPTION_VALUES` 的 `yiyun:*`",
    ),
    "hero.feng_yujin.jieyue": (
        _constant(2.0),
        "出牌阶段限一次：令攻击范围内一名有牌的其他角色交给你一张牌（净赚一张），然后二选一"
        "（弃牌打 1 点伤害 / 标记并送还封杀）。发动本身无代价 ⇒ 恒为正；两条出口的分值见"
        "`_OPTION_VALUES` 的 `jieyue_damage` / `jieyue_mark`",
    ),
    # feng-simayi 票 01：锋·司马懿四条（全部是**常量档**：不读任何字段）。
    # 【鹰视】常驻收益（牌堆顶可见 + 2 级起能当手牌用）⇒ 保守给正；升级要失去 1 点上限。
    "hero.feng_simayi.yingshi": (
        _constant(2.5),
        "被动：牌堆顶 1 / 1 / 2 张对我可见（2 级起可当手牌使用 / 打出，用掉不消耗手牌）。"
        "不读任何字段；升级的代价（失去 1 点体力上限）由发动询问自己体现",
    ),
    # 【锋藏】翻面是真实代价（整回合跳过），换「升级鹰视 + 每轮回血 / 上限」⇒ 保守给正。
    "hero.feng_simayi.fengzang": (
        _constant(1.5),
        "每轮开始翻面并升级鹰视（下次翻面降级）；每轮结束若本轮没用过手牌则回血 / 上上限。"
        "不读任何字段；翻面的负收益（跳过回合）与回血的收益相抵后保守取正",
    ),
    # 【覆朝】觉醒技（强制发动、没有候选可挑）⇒ 只做机械登记。
    "hero.feng_simayi.fuchao": (
        _constant(3.0),
        "觉醒技：四条件满足即强制发动（失去锋藏、上限 +1、回血、获得威临）。不读任何字段；"
        "「是否发动」永远不问（`SkillType.AWAKENING`）⇒ 本条目只做机械登记",
    ),
    # ☆【威临】限定技：一次分配多张并逼每名收牌者二选一 ⇒ 一次性的高收益，给正。
    "hero.feng_simayi.weilin": (
        _constant(3.0),
        "限定技：选至多 3 名其他角色，把牌堆顶等量张牌逐张分给他们，每人收牌时二选一"
        "（同色牌交给你 / 翻面并失去 1 体力）。不读任何字段；牌本身的白拿收益已足够为正",
    ),
    # 陆抗移动版（lukang-mobile 票 01）：【决堰】用**永久**废一个装备槽换一条本阶段 / 本回合
    # 收益（恒有权衡 ⇒ 保守给正）；【破势】是觉醒技（强制发动、没有候选可挑）；☆【怀柔】是
    # 1 换 1 的牌质过滤（弃一张装备牌摸一张），略高于放弃。
    "hero.lukang_mobile.duanyan": (
        _constant(1.8),
        "永久废一个装备槽换本阶段 / 本回合一条收益：代价与收益都在明面上，保守给正；"
        "三栏的相对分见 `_OPTION_VALUES` 的 `duanyan_*`",
    ),
    "hero.lukang_mobile.poshi": (
        _constant(0.0),
        "觉醒技：条件满足即强制发动，没有候选可挑（0 分只表示'不参与选择'）",
    ),
    "hero.lukang_mobile.huairou": (
        _constant(0.6),
        "弃一张装备牌摸一张（牌质过滤，1 换 1）：略高于放弃，但不如直接出牌",
    ),
    # 山包·左慈（shan-baozuoci 票 04）：【化身】没有 SKILL_ACTIVATION 询问（① 是强制段、
    # ② 是强制钩子 + 选项流水线），条目只为三向同步纪律而存在；【新生】是"受伤后免费多一张
    # 化身牌"，候选出现即无代价 ⇒ 恒为正。
    "hero.zuoci.huashen": (
        _constant(0.0),
        "换化身没有直接牌收益（只改‘视为拥有’的技能与性别 / 势力）；① 强制、② 的候选由"
        "玩家在弹窗里挑，AI 这里只表示'不参与选择'（没有 是否发动 询问）",
    ),
    "hero.zuoci.xinsheng": (
        _constant(2.0),
        "受伤后随机获得一张新的化身牌（② 的候选池变大）：没有代价 ⇒ 恒发动为正",
    ),
    # jie-shan-batch 票 04：界限突破-山包·界左慈（化身 B 档 / 新生 C 档）。
    # 化身同样没有 SKILL_ACTIVATION 询问（① 强制段、② 强制钩子 + 手写选项）；两条常量与
    # 标版同源，另有两项「选择一项」的选项分登记在 `_OPTION_VALUES`（huashen_again /
    # huashen_swap），不读任何字段。
    "hero.jie_zuoci.huashen": (
        _constant(0.0),
        "换化身 / 移去化身牌都没有直接牌收益（只改‘视为拥有’的技能、性别 / 势力或化身库）；"
        "① 强制、② 的候选由玩家在弹窗里挑，AI 这里只表示'不参与选择'（没有 是否发动 询问）",
    ),
    "hero.jie_zuoci.xinsheng": (
        _constant(2.0),
        "受伤后随机获得一张新的化身牌（② 的候选池变大）：没有代价 ⇒ 恒发动为正",
    ),
    # shiji-zhi 票 01：始计篇-智包·神郭嘉（四条；A 族主动技不产生"是否发动"询问，
    # 这里表示"值得点"的常量分，并写清代价 / 读哪些字段）。
    "hero.shen_guojia.huishi": (
        _constant(3.0),
        "出牌阶段限一次：判定 + 每张花色不重复的判定都直接 +1 体力上限（含第一张，"
        "与是否继续无关），最后把全部判定牌交人；"
        "只有'收牌人手牌全场最多'才反扣 1 上限。代价是白送判定牌——AI 这一档不细算"
        "收牌人，按'多摸 1~4 张且涨上限'记正分（读 view 只用公开面：上限 < 10 才出现）",
    ),
    "hero.shen_guojia.hui_shi": (
        _constant(2.4),
        "限定技：把有未触发觉醒技的角色那条觉醒条件**标成满足**（它自己的时机到了才觉醒），"
        "否则其摸四张；两支都自减 2 上限。整局一次、收益 = 一次觉醒或 4 张牌 ⇒ 恒发动为正"
        "（读 view 只用公开面）",
    ),
    "hero.shen_guojia.tianyi": (
        _constant(0.0),
        "觉醒技：条件满足时强制发动（不问），效果纯收益（+2 上限 / 回复 1 / 授予 ☆佐幸）",
    ),
    "hero.shen_guojia.zuoxing": (
        _constant(2.8),
        "出牌阶段限一次：花神郭嘉 1 点体力上限换一张普通锦囊的'视为使用'——"
        "白得的锦囊（神郭嘉上限 > 1 才出现）⇒ 恒发动为正（读 view 只用公开面）",
    ),
    # shiji-zhi-luotong-chenzhen 票 02：始计篇-智包·陈震【歃盟】。
    "hero.chenzhen.shameng": (
        _constant(2.6),
        "出牌阶段限一次：弃两张同色手牌 ⇒ 目标摸 2、自己摸 3（净 +1 手牌、盟友 +2）⇒ "
        "没有代价、恒发动为正（读 view 只用公开面：候选出现即说明手里有两张同色、"
        "场上有别的存活角色）",
    ),
    "hero.tao_caocao.changyi": (
        _constant(2.0),
        "别人的出牌阶段结束时与其拼点：赢或平点没有代价（还能把【倡义】复制一份给对方），"
        "输了必须二选一——弃至少 X 张换 1 点伤害、或摸 X 张并失去此技能。两条出口都不致命，"
        "且每轮只有一次、拼点点数还能 +X（段 2 恒选）⇒ 恒发动为正（读 view 只用公开面："
        "候选出现即说明双方都有手牌、本轮还没用过）",
    ),
    # 林包·移动版·神曹操（lin-batch 票 01）：【归心】有一次发动 = 逐座位各拿一张 + 翻面
    # （toggle），故按"能拿几张 vs 跳过下个回合"权衡；【飞影】是锁定技 ⇒ 不要求条目
    # （`_missing_entries` 跳过 `definition.locked`，与马术 / 义从同一姿态）。
    # 林包·移动版·孙坚（lin-batch 票 02）：【英魂】没有代价（不弃牌 / 不失体力 / 无次数
    # 成本），候选只在"已受伤 + 有其他存活角色"时出现 ⇒ 常量即可；两段效果都由目标执行，
    # 收益的符号由座位步的敌对口径与 `_OPTION_VALUES` 承担（`_constant` 不读任何字段）。
    "hero.sunjian_mobile.yinghun": (
        _constant(2.5),
        "准备阶段且已受伤时选一名其他角色、选一项：①令其摸X张再弃1 ②令其摸1再弃X"
        "（X = 已损失体力值，牌数不足则弃光）。**没有代价**（不弃牌 / 不失体力 / 无次数"
        "成本），候选只在「已受伤 + 有其他存活角色」时出现 ⇒ 常量即正",
    ),
    # 一将成名-2014·沮授（jushou-lusu 票 01）：【渐营】是"使用牌与上一张同点数/同花色 ⇒
    # 摸一张"，**没有代价**（不弃牌 / 不失体力 / 不占次数），条件成立时净赚一张 ⇒ 常量即正。
    # 【矢北】是锁定技（照常"发动"、不问），按 `_missing_entries` 的既有口径**不必**登记。
    "hero.jushou.jianying": (
        _constant(2.5),
        "出牌阶段使用与上一张点数或花色相同的牌时摸一张：**没有代价**（不弃牌 / 不失体力 /"
        "无次数成本），候选只在条件成立时出现 ⇒ 常量即正",
    ),
    # 界一将成名-2014·移动版·界沮授（yijiang-2014-round2 票 01 / W3）：同一个技能 id 的两半
    # 共用这一条估值——① 与 OL 版逐字同句（摸一张、无代价 ⇒ 常量即正，抄上面那条）；
    # ② 是"消耗一张牌换一张基本牌的使用权 + ① 的一次摸牌"，`_constant` 读不到那张牌的牌价
    # （已知限制，与上面那条同档），故沿用同一个正值。锁定的【矢北】按 `_missing_entries`
    # 的既有口径**不必**登记。
    "hero.jie_jushou_mobile.jianying": (
        _constant(2.5),
        "① 使用与上一张点数或花色相同的牌时摸一张（无代价）；② 出一张牌当任意基本牌使用、"
        "产物被使用时 ① 必然再摸一张 ⇒ 两半都是正收益，常量即正",
    ),
    # 林包·移动版·鲁肃（jushou-lusu 票 02）：【好施】多摸两张、再按牌面把一半手牌交给
    # 「其他角色里手牌数最少」的那一名——交给谁由座位步（或并列时的手写座位问）决定，
    # 收益方向交给牌面的"最少"判据 ⇒ 本身没有代价，常量即正。
    # 【缔盟】是 A 族主动技：弃 X 张（X = 两人手牌数之差）换双方手牌互换——收益全看谁换给谁，
    # 由两步座位问的敌对口径承担（`_HOSTILE_SEAT_STEPS` 已登记该技能）。R1（用户 2026-11-29
    # 裁定）把弃置从**效果**改成**代价**：候选池（`_dimeng_offers` / 第一名池 / 第二名池）
    # 已经按可付性过滤掉 |手牌差| > 鲁肃牌数的对，故这条估值只会被拿来给**付得起**的候选打分
    # —— 不存在"弃光"那种"成本可以是全部手牌"的读法，成本恒 = X ≤ 现有牌数。
    "hero.lu_su_mobile.haoshi": (
        _constant(2.5),
        "摸牌阶段多摸两张、再把一半手牌交给其他角色里手牌最少的那一名：**没有代价**"
        "（不弃牌 / 不失体力 / 无次数成本），交出后手牌仍 ≥ 3 ⇒ 常量即正",
    ),
    "hero.lu_su_mobile.dimeng": (
        _constant(1.5),
        "出牌阶段限一次：选两名其他角色、弃 X 张（X = 两人手牌数之差，可为 0）令他们交换"
        "手牌。**付不起不可发动**——候选池已按可付性过滤（R1），故打分器面对的候选成本恒"
        " = X ≤ 鲁肃的牌数；收益 = 把敌人的手牌换给队友（座位步按敌对口径估）⇒ 略高于"
        "「不动」的正值",
    ),
    # 兵势篇-节包·势鲁肃（bingshi-shi-lusu 票 03）。
    # 【好施】结束阶段给一名其他角色「我的全部手牌可用」通行证（附随技能 + 借来的手牌），
    # 前两次因此把势鲁肃手牌打到空各补到 3；没有代价、座位步的收益方向交给默认身份打分
    # （**不**登记进 `_HOSTILE_SEAT_STEPS`：牌面是给盟友用的，选谁都说得通；实测偏差另开票）。
    "hero.shi_lusu.haoshi": (
        _constant(2.0),
        "结束阶段给一名其他角色「如手牌般使用 / 打出你的手牌」的通行证，前两次因此失去"
        "最后的手牌时各摸到 3；不读任何字段",
    ),
    # 【缔盟】换手牌本身中性，价值在选项 1：给手牌少的一方补 X（X = 已损失体力）。
    # 两名角色都可以是盟友，静态常量读不出「让较少的一方是盟友」，先按默认身份打分；
    # 选项 2 是净弃牌，`_OPTION_VALUES` 给负值（只在选项 1 置灰时被迫选）。
    "hero.shi_lusu.dimeng": (
        _constant(1.2),
        "出牌阶段限一次：两名手牌差 ≤ 3 的角色交换手牌（可含自己），然后手牌少的一方"
        "摸 X 张（X = 已损失体力）或弃 X 张；换手牌本身中性，选项 1 是主要收益",
    ),
    # 林包·移动版·徐晃（lin-batch 票 03）：【断粮】是**转化声明**（没有"是否发动"询问），
    # 这里登记的是它在出牌阶段清单里的"填表值"：源牌就是这次使用的牌，结算后进目标判定区，
    # 没有额外代价（不弃牌 / 不失体力 / 不占次数）⇒ 常量即正；目标由清单的座位步给
    # （`conversion=True` ⇒ 按敌我估值指向对手），故打分器不读任何字段。`standard_108` 档
    # 产物牌名不在牌堆 ⇒ 该档恒 0 条候选（本条目在那档根本不会被问到）。
    "hero.xuhuang_mobile.duanliang": (
        _constant(2.0),
        "出牌阶段把一张**黑色非锦囊牌**（手牌 / 装备区）当【兵粮寸断】使用，指定距离 ≤ 2 的"
        "一名其他角色。**没有代价**（源牌就是这次使用的牌，不额外弃牌 / 不失去体力 / 不占"
        "次数）⇒ 常量即正；可转的源牌由清单的来源步铺出（不读 `view.self_hand`），目标由"
        "座位步的敌我估值（`conversion` 标志）挑",
    ),
    "hero.shen_caocao_mobile.guixin": (
        _score_guixin,
        "受到 1 点伤害后**每点各问一次**：发动后按座位序从每名有牌的其他角色区域里各拿"
        "一张，然后**翻面**（toggle）。有代价：正面朝上时下个回合开始前翻回并**跳过整个"
        "回合**，背面朝上时反而是翻回正面的收益。读 `view.players` 的存活 / `hand_count` /"
        "`equip` / `judge` 判每座有没有牌可拿（`gains`），读 `view.players[self].flipped`"
        "判翻过去还是翻回来；挑哪张由 SELECT_CARDS 打分器按牌面处理（`action.picks` 不进"
        "这一问）。gains = 0 且正面朝上 ⇒ 不发（跳过回合不划算）",
    ),
    # 林包·移动版·曹丕（lin-batch2 票 01）：三条各自的口径见票面 `## AI 适配` 第 3 格。
    "hero.caopi_mobile.xingshang": (
        _constant(3.0),
        "当**其他角色**死亡时获得死者的手牌 + 装备区**全部**牌：**没有代价**（不弃牌 / 不失"
        "体力 / 无次数成本），候选只在「死者两区有牌 ∧ 终局未判定 ∧ 死者不是自己」时出现"
        "（条件挡掉空 / 已判胜）⇒ 常量即正。不读任何字段（拿几张由死者的牌数定，不在候选面上）",
    ),
    "hero.caopi_mobile.fangzhu": (
        _constant(2.5),
        "受到伤害后选一名其他角色：**先**翻面（toggle）**再**令其摸 X 张（X = 已损失体力值）。"
        "**没有代价**（不弃牌 / 不失体力 / 无次数成本），但收益**随座位是敌是友翻转** ——"
        "翻面 = 跳过其整个下个回合（控场收益），X 张是给它的补偿。故这里只给常量正分，"
        "**方向交给座位步**：`_HOSTILE_SEAT_STEPS` 已登记 `fangzhu:` ⇒ 指向敌方",
    ),
    "hero.caopi_mobile.songwei": (
        _constant(2.0),
        "主公技：其他魏势力角色的**黑色**判定牌生效后，判定者可以令**主公**摸一张。决定者"
        "零代价、受益者是主公本人（与界【护驾】② 同口径：它是 `_constant`，不读任何字段）。"
        "三个条件（判定者不是主公 / 同魏 / 黑色）全在 `_songwei_plan.available` 里，候选出现"
        "即已成立 ⇒ 常量即正",
    ),
    # 林包·界曹丕移动版（jie-lin-batch 票 01）：三条都是"问持有者 / 判定者要不要"，与移动版
    # 同一条判据；界版新增的"二选一 / 目标选"都发生在**发动之后**，不改变这一问的取值。
    "hero.jie_caopi_mobile.xingshang": (
        _constant(3.0),
        "当**其他角色**死亡时二选一（获得其所有牌 / 回复1点体力）：**没有代价**，候选只在"
        "「死者不是自己 ∧ 终局未判定 ∧ 至少一项有收益」时出现（条件已挡掉纯空询问）⇒ 常量即正。"
        "不读任何字段：选哪一项由选项步的 `_OPTION_VALUES` 决定",
    ),
    "hero.jie_caopi_mobile.fangzhu": (
        _constant(2.5),
        "受到伤害后选一名其他角色，由**目标**二选一（摸 X 并翻面 / 弃 X 并失 1 点）：曹丕本人"
        "零代价，收益随目标敌我翻转 ⇒ 常量正分、方向交给座位步（`fangzhu:` 前缀已覆盖本 id）",
    ),
    "hero.jie_caopi_mobile.songwei": (
        _constant(2.0),
        "主公技：其他魏势力角色的黑色判定牌生效后，判定者可以令**主公**摸一张（与移动版同一条"
        "钩子 / plan / 效果）。决定者零代价、受益者是主公本人 ⇒ 常量即正",
    ),
    # 林包·移动版·董卓（lin-batch2 票 02）：只装两条**非锁定**技（肉林 / 崩坏是锁定技 ⇒
    # 没有「是否发动」询问，按纪律不入表）。口径见票面 `## AI 适配` 第 3 格 / Q7。
    "hero.dongzhuo_mobile.jiuchi": (
        _score_jiuchi,
        "出牌阶段把一张**黑桃手牌**当【酒】使用（濒死时同一条转化还能自救）。与真【酒】"
        "同一笔账（`_score_wine`）：只在『这一口酒正好凑成斩杀』时正分，否则负分（【酒】"
        "每回合限一次）；真正的候选打分走 `_score_card_use` 的 `wine` 分支，本条按语义表"
        "登记。默认 `standard_108` 档没有【酒】实体牌 ⇒ 该档恒 0 条候选",
    ),
    "hero.dongzhuo_mobile.baonue": (
        _score_baonue,
        "主公技：其他群势力角色造成伤害后**由它**决定是否判定（决定者 ≠ 受益者），黑桃 ⇒ "
        "主公回复 1 点。**关系感知**：读公开的主公身份（`_huangtian_lord_seat`）与自己的"
        "身份（`_me(view).identity`），主公在我的盟友集（`_ally_identities`）⇒ +1.5，"
        "否则 -1.0；主公 / 自己的身份读不到 ⇒ 0.0。不读任何隐藏信息",
    ),
    # 林包·界董卓移动版（jie-lin-batch 票 02）：只装两条有「是否发动」的问（肉林 / 崩坏是锁定技），
    # 口径与移动版相同；界版多出来的 ②（酒杀后崩坏失效）随伤害事件自动结算、不在候选面上，
    # 故不改变这两问的取值。
    "hero.jie_dongzhuo_mobile.jiuchi": (
        _score_jiuchi,
        "出牌阶段把一张**黑桃手牌**当【酒】使用（与董卓移动版同一条转化 / 同一笔账）；"
        "②「酒杀后本回合崩坏失效」是随伤害事件自动结算的强制段，不在这一问的候选面上",
    ),
    "hero.jie_dongzhuo_mobile.baonue": (
        _score_baonue,
        "主公技：与董卓移动版【暴虐】同一个条件 / plan / 流水线（决定者 = 伤害来源，黑桃 ⇒ 主公回 1 点）",
    ),
    # 林包·移动版·贾诩（lin-batch2 票 03）：只装**限定主动技**【乱武】（完杀 / 帷幕是
    # 锁定技、没有「是否发动」询问，按纪律不入表）。口径见票面 `## AI 适配` 第 3 格 / Q9。
    "hero.jiaxu_mobile.luanwu": (
        _constant(2.5),
        "限定技，出牌阶段无代价发动：所有其他角色各一次「对最近者使用【杀】/ 失去 1 点"
        "体力」——全场互砍 / 掉血，净收益恒为正（整局一次 ⇒ 给得比普通主动技高）。"
        "那一问里'用【杀】还是失体力'按目标敌我另算（`_luanwu_respond_value`，Q9 = B）",
    ),
    # 界一将成名-2014·移动版·界陈群（jie-yijiang-2014-mobile 票 01）：【定品】弃一张牌
    # （大类没用过）→ 一名角色判定：黑 ⇒ 其摸 min(体力值,3) 张，♥ ⇒ 退还成本，♦ ⇒ 自己
    # 翻面。**有代价**：弃一张 + 四分之一的翻面风险；收益是四分之一的退款与二分之一的大摸。
    # 座位步选的是**受益者**（任意存活角色、含自己）⇒ 走 `_score_seat_option` 的"帮盟友"
    # 缺省分支，不登记 `_HOSTILE_SEAT_STEPS`。保守给略高于放弃的正分。
    "hero.jie_chenqun_mobile.dingpin": (
        _constant(1.2),
        "弃一张牌换一次判定：黑（1/2）让目标摸 min(体力值,3) 张、♥（1/4）退还成本、"
        "♦（1/4）自己翻面。代价与风险都在明面上，且座位步会挑盟友 ⇒ 保守给正；"
        "`_constant` 不读任何字段（牌面收益随判定走，AI 侧无法预判）",
    ),
    # 一将成名-2014·陈群（yijiang-2014 票 02）：【定品】弃一张**手牌**（大类没用过）→
    # 一名**已受伤**角色判定：黑（1/2）⇒ 其摸 **已损失体力值** 张（本版无"至多 3"的钳制、
    # 也不退成本），红（1/2）⇒ 自己翻面。与界版同形、收益措辞不同（X 更大、没有 ♥ 退款）。
    # 座位步选的仍是**受益者**（已受伤角色、含自己）⇒ 走 `_score_seat_option` 的"帮盟友"
    # 缺省分支，**不登记** `_HOSTILE_SEAT_STEPS`（登记成 "dingpin:" 前缀还会连带改掉界版，
    # 因为两版的 SELECT_OPTION 短 id 都是 `dingpin:seat`）。保守给略高于放弃的正分。
    "hero.chenqun.dingpin": (
        _constant(1.2),
        "弃一张手牌换一次判定：黑（1/2）让目标摸「已损失体力值」张（可 >3）、"
        "红（1/2）自己翻面（本版不退成本）。代价与风险都在明面上，且座位步会挑盟友 ⇒ "
        "保守给正；`_constant` 不读任何字段（牌面收益随判定走，AI 侧无法预判）",
    ),
    # 一将成名-2014·陈群（yijiang-2014 票 08 / W4b）：【法恩】**没有代价**（不弃牌 / 不失
    # 体力 / 不占次数）——有人在翻面 / 横置后摸一张，受益者是"刚变状态的那个人"（本技能
    # **不选座位**：目标由事件决定）⇒ 走缺省常量即可，**不登记** `_HOSTILE_SEAT_STEPS`
    # （那条表只收"被指向的对手"，本技能没有座位步可登记）。给得比自摸类低：受益者可能
    # 是敌方，而 AI 无从选择。
    "hero.chenqun.faen": (
        _constant(1.0),
        "一名角色翻面 / 横置后（无代价）令**其**摸一张：受益者由事件决定、AI 不选座位 ⇒ "
        "常量正分；`_constant` 不读任何字段",
    ),
    # 界一将成名-2014·移动版·界陈群（yijiang-2014-round2 票 11 / P2）：界版【法恩】——
    # 牌面与 OL 陈群【法恩】**逐字相同**、复用同一组回调 ⇒ 打分口径也逐字沿用上面那条：
    # **没有代价**、目标由事件决定、**不选座位** ⇒ **不登记** `_HOSTILE_SEAT_STEPS`
    # （那条表只收"被指向的对手"，本技能没有座位步可登记）。
    "hero.jie_chenqun_mobile.faen": (
        _constant(1.0),
        "一名角色翻面 / 横置后（无代价）令**其**摸一张：受益者由事件决定、AI 不选座位 ⇒ "
        "常量正分（与 OL 陈群【法恩】逐字同口径）；`_constant` 不读任何字段",
    ),
    # 界一将成名-2014·移动版·界顾雍（jie-yijiang-2014-mobile 票 02）：【慎行】弃两张换
    # 摸 1（同色）/ 摸 2（异色）——**牌质过滤**，净手牌 −1 或 0。弃哪两张由 `action.picks`
    # 的打分挑（AI 会丢低价值牌），故发动本身略高于放弃即可。
    "hero.jie_guyong_mobile.shenxing": (
        _constant(0.6),
        "弃两张摸一或两张（牌质过滤，净 −1 / 0）：弃哪两张由 picks 的打分挑低价值牌，"
        "故恒可发动但不宜给高；`_constant` 不读任何字段",
    ),
    # 界一将成名-2014·移动版·界顾雍（yijiang-2014-round2 票 13）：【秉壹】结束阶段展示全部
    # 手牌，颜色**或类别**全同则令至多 N（= 手牌数）名角色**各摸一张**——**没有代价**
    # （不弃牌 / 不失体力 / 不占次数），候选只在"手上有牌"时出现 ⇒ 常量即正（与 OL 顾雍
    # 【秉壹】同一口径：同一张座位面、同一份主体，界版只多"或类别"那一支）。座位步走缺省的
    # 「帮盟友」口径（选中的是被送牌的人）⇒ **不登记** `_HOSTILE_SEAT_STEPS`。
    "hero.jie_guyong_mobile.bingyi": (
        _constant(1.5),
        "结束阶段展示所有手牌：颜色或类别全同则令至多 N 名角色（N = 展示时的手牌数、含自己）"
        "各摸一张。**没有代价**，座位步走缺省的「帮盟友」口径 ⇒ 常量即正；"
        "`_constant` 不读任何字段",
    ),
    # 一将成名-2014·顾雍（yijiang-2014 票 03）：【慎行】弃两张**恒**摸一张——同样是
    # **牌质过滤**，但净手牌恒 −1（与界版的"同色摸 1 / 异色摸 2"不同，**没有**颜色分支），
    # 且**没有次数上限**（Q-G1 = A）。弃哪两张仍由 `action.picks` 的打分挑低价值牌。
    "hero.guyong.shenxing": (
        _constant(0.5),
        "弃两张恒摸一张（牌质过滤，净 −1；无颜色分支、无次数上限）：弃哪两张由 picks 的"
        "打分挑低价值牌，故恒可发动但不宜给高（净亏一张）；`_constant` 不读任何字段",
    ),
    # 一将成名-2014·顾雍（yijiang-2014 票 09 / W5b）：【秉壹】结束阶段展示全部手牌，颜色
    # 全同则令至多 N（= 手牌数）名角色**各摸一张**——**没有代价**（不弃牌 / 不失体力 /
    # 不占次数），且座位池**含自己**（Q-G2 = A），候选只在"手上有牌"时出现 ⇒ 常量即正。
    # 座位步**走缺省的「帮盟友」口径**（本技能对己方有益）：**不登记**
    # `_HOSTILE_SEAT_STEPS`——那条表收的是"被指向的对手"（伤害 / 拆牌 / 翻面类），
    # 这里选中的是被送一张牌的人。送的张数（≤ 手牌数）由座位多选面的勾选决定，
    # 打分器不读任何字段（`_constant`）。
    "hero.guyong.bingyi": (
        _constant(1.5),
        "结束阶段展示所有手牌：颜色全同则令至多 N 名角色（N = 展示时的手牌数、含自己）"
        "各摸一张。**没有代价**（不弃牌 / 不失体力 / 无次数成本），座位步走缺省的"
        "「帮盟友」口径（选中的是被送牌的人，不是对手）⇒ 常量即正；`_constant` 不读任何字段",
    ),
    # SP武将组8·刘焉（sp8-liuyan 票 01）：【图射】= 使用非装备牌指定目标后摸 X 张
    # （X = 本次使用的座位目标数，含自己）——**没有代价**、条件由引擎在候选阶段判过，
    # 故常量即正；【立牧】= 一张方片牌当【乐不思蜀】落自己判定区 + 回复 1 点，换来本回合
    # 无距离 / 无次数限制——回复与爆发窗口是即期收益、判定区那张是延时代价（判定不为红桃
    # 就跳过下一个出牌阶段），通常净正。
    # yijiang-2011-xusheng-chunhua 票 01：徐盛移动版【破军】（非锁定；归还段是标记载体的
    # 效果定义，不在武将技能清单里 ⇒ 不需要条目）。扣目标的牌到其武将牌上、回合末连本带利
    # 还回去——净收益 = "暂时少几张牌可用"（打空他的防御资源），没有自己的代价 ⇒ 常量即正。
    "hero.xusheng_mobile.pojun": (
        _constant(2.0),
        "使用【杀】指定目标后，可把该目标至多 X 张牌扣到它自己的武将牌上（X = 它的体力值），"
        "当前回合结束时再还给它：**没有代价**，条件已由引擎在候选阶段判过 ⇒ 常量即正；"
        "`_constant` 不读任何字段",
    ),
    # yijiang-2011-xusheng-chunhua 票 03：界徐盛移动版【破军】（① 扣牌 + ② 造成伤害 +1）：
    # 没有自己的代价，① 的条件由引擎在候选阶段判过、② 是自动的数值加成 ⇒ 常量即正，
    # 比徐盛版略高（多一段无条件的 +1）。
    # 一将成名-2011·移动版·曹植 / 界曹植（yijiang-2011-caozhi 票 01 / 02；用户 2026-12-16 G12）：
    # 【落英】= 别人的♣牌被判定 / 弃置入弃牌堆即可拿**任意张**：纯正面、无代价、无次数限制
    # ⇒ 4.5（与【谦逊】3 一类的"每次事件白拿一张"同档、更高一档：一次可能拿多张）；
    # 【酒诗】= ① 翻面换一张【酒】/ 濒死自救、② 翻回正面避免跳过整个回合；**翻面代价重**
    # （跳过下个回合），故标版 1.5、界版（多一张锦囊）2.5；【成章】是觉醒技、强制出手，
    # 条目只为过三向同步（`_constant` 不读任何字段）。
    "hero.caozhi_mobile.luoying": (
        _constant(4.5),
        "别人的♣牌被判定 / 弃置入弃牌堆即可拿任意张：无代价、无次数限制的白拿；"
        "`_constant` 不读任何字段",
    ),
    "hero.jie_caozhi_mobile.luoying": (
        _constant(4.5),
        "同曹植【落英】（逐字同文、同文对）：无代价白拿；`_constant` 不读任何字段",
    ),
    "hero.caozhi_mobile.jiushi": (
        _constant(1.5),
        "① 翻面换一张【酒】（出牌阶段 / 濒死自救）、② 翻回正面避免跳过下个回合："
        "翻面代价重 ⇒ 低正分；`_constant` 不读任何字段",
    ),
    "hero.jie_caozhi_mobile.jiushi": (
        _constant(2.5),
        "同曹植【酒诗】的三半，另加每次翻面白拿一张锦囊（1 级在受伤触发里、2 级常驻）"
        " ⇒ 比标版高；`_constant` 不读任何字段",
    ),
    # mo-caozhi 票 01：魔曹植的两条**非锁定**技能（【式微】是锁定技、引擎不问，
    # 故不入表——三向同步只要求"非锁定"那一档）。
    "hero.mo_caozhi.weiqing": (
        _constant(2.2),
        "①翻面 / 首张普通锦囊各摸一张（强制、无代价）；②每阶段一次：取一条记录 + 可翻面换"
        "本回合♣牌免距免次——翻面代价重，故略高于白摸；`_constant` 不读任何字段",
    ),
    "hero.mo_caozhi.shuli": (
        _constant(1.8),
        "弃一张换两张同花色（牌堆优先、缺额弃牌堆补）或一张同花色【愁醴】：净赚但丢一张，"
        "且两项都可能不全；`_constant` 不读任何字段",
    ),
    # mo-guanyu 票 01 / 03：魔·关羽四条（毒侵 / 陷围 / 凶变是锁定技的强制段，条目不读
    # 字段、只作语义锚；武魔是非锁定的转化入口，与谋武圣同档常量）。
    "hero.mo_guanyu.duqin": (
        _constant(0.0),
        "锁定技的强制支付段（每张使用 / 打出的牌二选一：失 1 体得凶 / 弃 1 手牌）；"
        "两张分支另由 `_OPTION_VALUES` 的 `duqin:*` 与动态估值决定；`_constant` 不读任何字段",
    ),
    "hero.mo_guanyu.xianwei": (
        _constant(0.0),
        "锁定技的回合末强制段（移 1 凶出杀，结算后仍有凶才减上限 + 1 点火焰伤害）；"
        "强制段没有『是否发动』可分；火伤目标由 `_HOSTILE_SEAT_STEPS` 的 `hero.mo_guanyu.` 挑敌人；"
        "`_constant` 不读任何字段",
    ),
    "hero.mo_guanyu.wumo": (
        _constant(2.0),
        "将一张牌（手牌 / 装备）当任意一种【杀】使用或打出（三选一）；等级 2 起无距离 / 第二次"
        "摸牌、等级 3 追杀、等级 4 加伤——与谋武圣同档的转化入口；`_constant` 不读任何字段",
    ),
    "hero.mo_guanyu.xiongbian": (
        _constant(0.0),
        "锁定技的强制段（出牌阶段末让范围内的人二选一、每轮一次的失手牌 / 濒死入境）；"
        "选项分支另由 `_OPTION_VALUES` 的 `xiongbian:*` 决定，强制发动本身不问是否；"
        "`_constant` 不读任何字段",
    ),
    "hero.jie_caozhi_mobile.chengzhang": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』）：回复 1 / 摸 1 / 升级【酒诗】，"
        "不减上限；条目只为满足三向同步，`_constant` 不读任何字段",
    ),
    "hero.jie_xusheng_mobile.pojun": (
        _constant(2.4),
        "使用【杀】指定目标后可扣其至多 X 张牌（X = 其体力值）到它自己武将牌上、当前回合末"
        "再还；② 对张数均不大于我的目标造成伤害 +1：**没有代价** ⇒ 常量即正",
    ),
    # yijiang-2011-xusheng-chunhua 票 02：张春华移动版【伤逝】（手牌数小于已损失体力值时
    # 补牌）。**没有代价**、条件由引擎在候选阶段判过（`_shangshi_needs_cards`），收益随
    # "缺口"变化但恒为正 ⇒ 常量即正。同批的【绝情】是锁定技（不问"是否发动"、没有候选），
    # 故不在本表（本表只收**非锁定**技能）。
    "hero.zhangchunhua_mobile.shangshi": (
        _constant(2.2),
        "手牌数小于已损失体力值时摸至该值：**没有代价**，条件已由引擎在候选阶段判过 ⇒ "
        "常量即正；`_constant` 不读任何字段",
    ),
    "hero.liuyan.tushe": (
        _constant(2.4),
        "使用非装备牌指定目标后摸 X 张（X = 本次使用的座位目标数，含自己）：**没有代价**，"
        "条件（非装备牌 ∧ 手牌无基本牌 ∧ 目标数 ≥ 1）已由引擎在候选阶段判过 ⇒ 常量即正；"
        "`_constant` 不读任何字段",
    ),
    "hero.liuyan.limu": (
        _constant(2.0),
        "把一张方片牌当【乐不思蜀】放到自己判定区、回复 1 点体力，换来本回合无距离 / 无次数"
        "限制（攻击范围内的其他角色）。代价 = 那张方片牌与下个判定阶段的延时风险，收益 = "
        "回血 + 不限次数的【杀】；通常净正，故给正分（`_constant` 不读任何字段）",
    ),
    # sp8-luzhi 票 01：鲁芝【清忠】/【卫境】。两条都**没有代价**（清忠的摸两张是收益、
    # 交换是双向的，可能换到更少的牌也可能把牌倒给最少者；卫境不耗任何牌）,故按常量档
    # 给温和正分 —— 与【武翊】那条「白嫖一次攻击或一次保命，恒为正」同一姿态。
    "hero.lu_zhi.qingzhong": (
        _constant(2.0),
        "出牌阶段开始时摸两张、阶段末与手牌最少的其他角色交换整个手牌：**没有代价**"
        "（摸两张恒为收益，交换是双向的），条件（自己的出牌阶段 ∧ 本阶段未发动）已由引擎"
        "在候选阶段判过 ⇒ 常量即正；`_constant` 不读任何字段",
    ),
    "hero.lu_zhi.weijing": (
        _constant(1.8),
        "不耗手牌的虚拟普通【杀】/【闪】（每轮限一次）：白嫖一次攻击或一次保命，恒为正；"
        "两个入口（出牌阶段主动 / 被要求时响应）共用同一份额度，而候选阶段已把额度、目标池"
        "与【杀】的次数判过 ⇒ 常量即正；`_constant` 不读任何字段",
    ),
    # SP武将组1·SP孙尚香（sp1-sunshangxiang-maliang 票 02）：【良助】= 回复体力后二选一，
    # **没有代价**（不弃牌 / 不失体力 / 无次数成本），选项侧按上面两条 `_OPTION_VALUES` 定；
    # 【返乡】是觉醒技（强制发动、没有候选可挑）；☆【枭姬】与标准 / 界同一条零步流水线。
    "hero.sunshangxiang_sp.liangzhu": (
        _constant(1.5),
        "一名角色于其出牌阶段内回复体力后二选一（我摸一 / 令其摸两张）：**没有代价**，"
        "选项的相对价值由 `_OPTION_VALUES` 的 `liangzhu:*` 定 ⇒ 常量即正；"
        "`_constant` 不读任何字段",
    ),
    "hero.sunshangxiang_sp.fanxiang": (
        _constant(0.0),
        "觉醒技：条件满足即强制发动，没有候选可挑（加 1 上限 + 回复 1 点 + 失去【良助】+ "
        "获得 ☆【枭姬】）；`_constant` 不读任何字段",
    ),
    "hero.sunshangxiang_sp.xiaoji": (
        _constant(3.0),
        "失去装备区里的一张牌后摸两张（逐张触发）：**没有代价**，与标准 / 界【枭姬】"
        "同一份牌面与同一个回调 ⇒ 同一估值；`_constant` 不读任何字段",
    ),
    # SP武将组1·马良（sp1-sunshangxiang-maliang 票 01）：【自书】是锁定技（照常"发动"、
    # 不问），按 `_missing_entries` 的既有口径**不必**登记；这里登记是为了把两段语义写在
    # 一处（census 只强制非锁定条目）。【应援】= 把刚用过的那张牌交给一名其他角色
    # （每种牌名每回合一次）——**没有代价**（那张牌本来就要进弃牌堆），座位步走缺省的
    # 「帮盟友」口径（选中的是收牌的人）⇒ 常量即正。
    "hero.maliang.zishu": (
        _constant(0.0),
        "锁定技：没有「是否发动」询问，AI 无从选择。两段都是规则强制的：回合外获得的牌"
        "打标记、回合结束时弃置；自己的回合内获得牌就摸一张（一次获得多张只多摸一张）。"
        "`_constant` 不读任何字段",
    ),
    # SP武将组1·伏完【谋溃】（sp1-fuwan-dingfeng 票 01）：本技能**没有派发环的「是否发动」**
    # （`forced=True`：逐目标那一问住 handler 里）⇒ 这个常量只服务三向同步与 A 族语义锚，
    # 实际行为分在 `_OPTION_VALUES` 的 `moukui:yes` / `moukui:draw` / `moukui:discard`。
    # 估值口径：无代价（"可以"只是放弃出口），摸一张 / 拆对方一张都是净赚，回打的代价只在
    # 目标真出【闪】时兑现——`_constant` 不读任何字段。
    # SP武将组1·丁奉【短兵】（sp1-fuwan-dingfeng 票 02）：无代价，多打一个目标 = 多一次
    # 【闪】/ 伤害机会。座位步走 `_HOSTILE_SEAT_STEPS`（选的是**挨打的人**）。
    # 【奋迅】（票 02 / 04）：出牌阶段限一次、代价一张牌；把一名角色的距离压到 1 ⇒ 够得着 /
    # 能对其出【杀】。座位步同样登记为"选敌人"。
    "hero.dingfeng.duanbing": (
        _constant(1.8),
        "指定目标时多指定一名距离 1 的角色：**没有代价**，多一个目标是净赚（多一次【闪】/"
        "伤害机会）；`_constant` 不读任何字段",
    ),
    "hero.dingfeng.fenxun": (
        _constant(1.2),
        "弃一张牌把一名角色的距离压到 1（本回合）：有代价但通常换来一次够得着的【杀】/锦囊；"
        "`_constant` 不读任何字段",
    ),
    "hero.fuwan.moukui": (
        _constant(1.6),
        "指定目标后二选一：摸一张牌 / 弃置该角色的一张牌——**没有代价**（放弃出口不算成本），"
        "两项都是净赚；回打只在目标出【闪】时兑现，不折进常量。`_constant` 不读任何字段",
    ),
    # jie-huo-pangde 票 01：界火包·界庞德移动版【鞬出】（逐目标的手写钩子）。
    "hero.jie_pangde_mobile.jianding": (
        _constant(1.6),
        "使用【杀】指定目标后弃其一张牌：**没有代价**（放弃出口不算成本），拆对方一张恒为正；"
        "弃到非装备牌会把这张【杀】交给对方（小的负项，且发动那一刻还看不到牌面）⇒ 不给满，"
        "与【谋溃】同档；`_constant` 不读任何字段",
    ),
    "hero.maliang.yingyuan": (
        _constant(1.5),
        "把刚使用并已进弃牌堆的那张牌交给一名其他角色（每种牌名每回合一次）：**没有代价**"
        "（那张牌本来就要弃），座位步走缺省的「帮盟友」口径（选中的是收牌的人，不是对手）"
        "⇒ 常量即正；`_constant` 不读任何字段",
    ),
    # sp1 诸葛瑾（zhugejin-sp-mou 票 01 / 票 05）。
    # 【缓释】= 改判窗口的 SUBJECT 档（zhugejin-sp-mou 票 05）：**无代价**（自己一张手牌离手，
    # 换来"判定结果由被判定者挑"）、**改判窗口不产 `SKILL_ACTIVATION`** ⇒ 这个常量是 A 族的
    # 语义锚 + 三向同步；实际行为分在两处：`_OPTION_VALUES` 的 `activate` / `confirm`
    # （第 ① / ③ 问，不与 `Pass` 打平）与 `_score_select_cards` 的 `_HUANSHI_PICK_SKILLS`
    # 分支（第 ② 问按判定收益挑牌）。与三版【鬼才】/ 两版【鬼道】同值 1.0「有改判能力即参与」。
    "hero.zhugejin.huanshi": (
        _constant(1.0),
        "判定牌生效前令被判定者从你的手牌里挑一张代替它：**无代价**（一张手牌离手，换一次"
        "改判）；改判窗口不产「是否发动」的 `SKILL_ACTIVATION` ⇒ 本条只作语义锚，行为分在 "
        "`_OPTION_VALUES` 与 `_score_select_cards` 的缓释分支；`_constant` 不读任何字段",
    ),
    # 【弘援】读 `SelectOptionsQuery.option_seats` 选 1–2 名**其他**角色：自己少摸 1、
    # 两名队友各摸 1 ⇒ 团队净 +1；座位步不在 `_HOSTILE_SEAT_STEPS` 里，落缺省的"帮盟友"
    # 口径（对本技能恰好正确）。常量档 2.2：与【观微】同档（有代价、还要挑对人）。
    "hero.zhugejin.hongyuan": (
        _constant(2.2),
        "摸牌阶段少摸一张、令至多两名其他角色各摸一张：团队净 +1（自己 −1、队友各 +1），"
        "有代价且要挑对队友 ⇒ 正而不高；`_constant` 不读任何字段",
    ),
    # 【明哲】无代价摸一张（回合外失去红牌即触发），与【天妒】同价。
    "hero.zhugejin.mingzhe": (
        _constant(2.0),
        "回合外因使用 / 打出 / 弃置失去一张红色牌就摸一张：无代价、条件常满足 ⇒ 与【天妒】同价；"
        "`_constant` 不读任何字段",
    ),
    # 谋攻篇-能包·谋诸葛瑾（zhugejin-sp-mou 票 02）。
    # 【缓释】= 改判窗口的 SELF + DECK_TOP 档：**无代价**（用牌堆顶那张不花手牌；用手牌则
    # 一张离手、原判定牌进手 ⇒ 换牌账 ≈ 0），改判窗口不产 `SKILL_ACTIVATION` ⇒ 本条只作
    # A 族语义锚（与三版【鬼才】/ 两版【鬼道】同值「有改判能力即参与」），行为分在
    # `_score_select_cards` 的 `_HUANSHI_SELF_PICK_SKILLS` 分支。
    "hero.mou_zhugejin.huanshi": (
        _constant(1.0),
        "判定牌生效前观看牌堆顶一张，然后可以用它 / 一张手牌**替换**判定牌（原判定牌进"
        "自己手牌）：无代价（牌堆顶那张不花手牌）；改判窗口不产「是否发动」⇒ 本条只作语义锚；"
        "`_constant` 不读任何字段",
    ),
    # 【弘援】= 蓄力技（1/3）：1 点蓄力换两张牌（① 可拆给两名角色、② 固定给失去牌的人），
    # 无其他代价 ⇒ 比 SP 版的"少摸一张"更划算（团队净 +2，SP 版净 +1）。确认步走
    # `_OPTION_VALUES["activate"]`（0.5，不与放弃打平）。
    "hero.mou_zhugejin.hongyuan": (
        _constant(2.4),
        "蓄力技：①一次性获得至少两张牌 / ②一名其他角色一次性失去至少两张牌时，消耗 1 点"
        "蓄力令至多两名角色各摸一张 / 令其摸两张：1 点换两张、无其他代价（团队净 +2）⇒ "
        "高于 SP 版的少摸一张；`_constant` 不读任何字段",
    ),
    # 【明哲】= 锁定技，每轮限两次：回合外失去牌 ⇒ 选一名角色，① 授 1 点蓄力 / ② 非基本牌
    # 摸一张。锁定技没有"是否发动"可放弃，本条是 A 族语义锚 + 三向同步。
    "hero.mou_zhugejin.mingzhe": (
        _constant(2.0),
        "锁定技（每轮限两次）：回合外失去牌时选一名角色，其有蓄力技则 +1 点蓄力点、失去的"
        "牌里有非基本牌则其摸一张：无代价、两条可同时生效；锁定技没有「是否发动」可放弃 ⇒ "
        "本条只作语义锚；`_constant` 不读任何字段",
    ),
    # 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）。
    # 【突袭】= 触发技（`MOVE_AFTER`，每回合两次）：自己的回合内获得牌后，把本次获得的牌
    # 弃掉任意张、换等量名其他角色各一张**暗手牌**（净 +1 张、而且是从别人手里拿）。
    # 座位步登记在 `_STOLEN_CARD_SEAT_STEPS`（`mou_tuxi:`）——不登记会落进"帮盟友"。
    "hero.mou_zhangliao.tuxi": (
        _constant(2.2),
        "触发技（每回合两次）：自己回合内获得牌后，弃本次获得的任意张、换等量名其他角色"
        "各一张暗手牌（净 +1 张、从别人手里拿）；`_constant` 不读任何字段",
    ),
    # 【登锋】= 触发技（准备阶段问一次）：两项都无代价；「背水」= 失去 1 点体力换两项。
    # 选项面另由 `_OPTION_VALUES` 的 `dengfeng:1/2/beishui` 估值；座位步挑敌人
    # （`_HOSTILE_SEAT_STEPS` 的 `dengfeng:`）。
    "hero.mou_zhangliao.dengfeng": (
        _constant(1.0),
        "准备阶段触发（无代价）：卸目标至多两张装备（牌进其手牌）或从牌堆拿一张【杀】，"
        "背水再失去 1 点体力换两项 ⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 谋攻篇-能包·谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）。
    # 【武圣】① 任意手牌当任意一种【杀】（三种产物，等于白嫖一刀 / 一挡）；② 出牌阶段开始
    # 选一名主公以外的角色：对其出杀无距离无次数、指定其为目标后摸两张、三张后不能再被指定
    # ⇒ 明显正分。座位步挑敌人（`_HOSTILE_SEAT_STEPS` 的 `wusheng:`）。
    "hero.mou_guanyu.wusheng": (
        _constant(2.2),
        "①任意手牌当任意一种【杀】使用或打出（普通 / 火 / 雷三选一）；②出牌阶段开始时选一名"
        "主公以外的角色：对其出杀无距离无次数、指定其为目标后摸两张、三张之后它不能再被指定"
        "⇒ 明显正分；`_constant` 不读任何字段",
    ),
    # 【义绝】= 锁定技：防止会把目标打进濒死的伤害（每名角色整局一次），代价是本回合不能再
    # 以牌指定其为目标。恒生效、没有"是否发动"可放弃 ⇒ 只作语义锚。
    "hero.mou_guanyu.yijue": (
        _constant(0.0),
        "锁定技：防止会令目标进入濒死的伤害（每名角色整局一次），本回合不能再以牌指定其"
        "为目标——恒生效、没有询问 ⇒ 语义锚 0.0；`_constant` 不读任何字段",
    ),
    # 兵势篇-节包·势赵云（bingshi-jie 票 01）。
    # 【武翊】的「是否发动」有两处：出牌阶段那一问（A 族候选 / 清单）与【闪】窗口那一问
    # （提供者）。两处都是**不耗手牌**的虚拟牌 ⇒ 恒为正；座位步登记在
    # `_HOSTILE_SEAT_STEPS`（"wuyi:"），故 AI 拿这张虚拟【杀】打敌人、不落"帮盟友"缺省。
    "hero.shi_zhaoyun.wuyi": (
        _constant(1.8),
        "不耗手牌的虚拟【杀】/【闪】（每轮限一次）：白嫖一次攻击或一次保命，恒为正；"
        "`_constant` 不读任何字段",
    ),
    # 【摧锋】的目标由"当前回合角色"定死、AI 没有选择面；决斗有反伤风险（自己没【杀】时
    # 输掉就挨 1+X 点），故给一个**温和**的正分：宁可偶尔白发一次，也好过永远不发动。
    # 已知局限（与【崩坏】静态常量同一条纪律）：静态常量读不出"当前回合角色是队友"⇒
    # 1v1 下唯一其他座位就是敌人，多人局里可能在队友的回合末误发；要按敌我细算得另开 AI 票。
    "hero.shi_zhaoyun.cuifeng": (
        _constant(1.0),
        "每回合末无代价的虚拟【决斗】（伤害 1+X）：X 高时是收割手段，X 低时略亏（反伤）"
        "⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 兵势篇-节包·势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01）：无体力 / 牌成本，白嫖
    # "展示牌堆顶 → 一种颜色整批给一名角色"；AI 读不到牌堆顶，取常量正分。再次发动要多付
    # "失去 X 张牌"，但那是玩家自己的节奏，不额外加价（与【摧锋】的静态常量同一条纪律）。
    "hero.shi_lu_yusheng.runwei": (
        _constant(2.5),
        "无成本的展示 + 给牌（每阶段 1 次、可再发动 1 次）：过牌 / 喂队友，恒为正；"
        "`_constant` 不读任何字段",
    ),
    # 【霜怀】每回合一次、无成本：防止 1 点伤害或给一张【桃】（恒为正）；「不同 ⇒ 你失 1 点
    # 体力」把常量压到低于纯过牌。AI 读不到"受伤者是不是盟友 / 是不是上一次那个"。
    "hero.shi_lu_yusheng.shuanghuai": (
        _constant(2.0),
        "每回合一次、无成本：防止 1 点伤害 / 让受伤者从弃牌堆获得一张【桃】；"
        "「不同 ⇒ 你失 1 点体力」压低分；`_constant` 不读任何字段",
    ),
    # 始计篇-严包·皇甫嵩（huangfusong 票 01）。
    # 【讨乱】的"是否发动"只在 ♠ 判定生效时出现（plan 的 available 已挡花色与每回合一次）；
    # 收益恒为正：终止判定 + 拿一张判定牌 / 白嫖一张火【杀】。两个选项的分值在
    # `_OPTION_VALUES`（`taoluan:gain` / `taoluan:slash`）。
    "hero.huangfusong.taoluan": (
        _constant(2.0),
        "♠ 判定生效时终止此次判定并二选一（获得判定牌 / 对其视为使用火【杀】）：无代价、"
        "每回合一次，终止本身还能废掉对手的一张延时锦囊；`_constant` 不读任何字段",
    ),
    # 【势击】"观看其手牌并弃置其中红色牌，然后摸等量"：无代价、净换牌；代价侧是给对手
    # 减牌（红牌通常还是【杀】/【桃】一类的实用牌）。目标手牌数读的是公开面 ⇒ 常量即可。
    "hero.huangfusong.zhengjun": (
        _constant(1.2),
        "出牌阶段开始时选一项整肃，本回合弃牌阶段结束若未失败则摸两张 / 回复 1 点：无代价、"
        "成败取决于自己这一回合的出牌，温和为正；三项任务的分值在 `_OPTION_VALUES`"
        "（`zhengjun:jinjin` / `zhengjun:bianzhen` / `zhengjun:mingzhi`），`_constant` 不读任何字段",
    ),
    "hero.huangfusong.shiji": (
        _constant(1.6),
        "造成属性伤害后观看目标手牌、弃其全部红牌并摸等量：无代价，通常净赚一张以上；"
        "`_constant` 不读任何字段",
    ),
    # 始计篇-严包·朱儁（zhujun 票 01）。【佯解】的"是否发动"没有代价，收益 = 想输的拼点
    # （拼点选牌的方向反转见 `_PINDIAN_LOSE_SKILLS`）+ 没赢之后白嫖的一张火【杀】，
    # 期望略正 ⇒ 常量档；`_OPTION_VALUES["yanjie:slash"]` 是「可以」那一步的分差。
    "hero.zhujun.yanjie": (
        _constant(1.2),
        "出牌阶段限一次：与一名有手牌的其他角色拼点，**没赢**才可以令另一名其他角色视为"
        "对其使用一张火【杀】：无代价、拼点求输；`_constant` 不读任何字段",
    ),
    "hero.zhujun.houfeng": (
        _constant(1.4),
        "每轮限一次：给攻击范围内的一名角色挂一项整肃（由自己挑），本回合弃牌阶段结束若"
        "未失败则双方各领一次奖励：无代价、两份奖励，温和偏正；`_constant` 不读任何字段",
    ),
    # 始计篇-严包·蒋钦（shiji-yan-jiangqin 票 01）：尚义 = 有代价（弃 1 张）换 1 张 +
    # 看两边手牌；俭衣 = 锁定技（无发动问）⇒ 0.0。
    "hero.jiangqin.shangyi": (
        _constant(2.0),
        "出牌阶段限一次：弃 1 张牌 → 看目标整副手牌 → 必答拿 1 张。有代价（弃 1 张），"
        "净牌数不变 + 信息 + 用差牌换好牌；代价侧是把自己的手牌告诉目标；"
        "`_constant` 不读任何字段",
    ),
    "hero.jiangqin.jianyi": (
        _constant(0.0),
        "锁定技、无发动询问（条件成立直接结算）；选哪张走通用 SELECT_CARDS；"
        "`_constant` 不读任何字段",
    ),
    # 【拒降】（zhujun 票 01 §2.7）：限定技、无代价，补刀 1 点。票面写的"形状档（读目标与
    # 我的敌我关系）"**今天读不到**：``SKILL_ACTIVATION`` 的载荷里没有"谁刚脱离濒死"这个
    # 字段（``MATCH_OWNER_KEY`` 只说明持有者，`PeachQuery.dying` 那个通道只服务求桃），
    # 按敌我给分需要给询问加一个新的本地面（框架改动）⇒ 这里落**常量档**：限定技整局
    # 只能用一次、而"有人刚被救回"本身就是要补的靶子，给一个温和正分让它会发动。
    # 读法升级（加 `pending.target` 一类的只读通道）另立框架票。
    "hero.zhujun.jujiang": (
        _constant(1.0),
        "限定技：其他角色脱离濒死状态时对其造成 1 点伤害：无代价、整局一次 ⇒ 温和正分；"
        "`_constant` 不读任何字段（询问里没有「刚脱离濒死的是谁」这个读点，见上）",
    ),
    # 始计篇-勇包·神马超（shiji-yong-shenmachao 票 01）。
    # 【霆威】是**强制触发**（牌面无「可以」⇒ `Hook.forced`，从不进 `SKILL_ACTIVATION` 的面）
    # ⇒ 本条只是同步纪律要求的登记。AI 真正要答的是 ① 神马超自己那步"选择一名目标角色"
    # （`_HOSTILE_SEAT_STEPS` 的全限定前缀 ⇒ 挑敌人）与 ② **目标**那个多选面
    # （四项的分值在 `_OPTION_VALUES`：应答者是挨打的一方，见那里的口径）。
    "hero.shen_machao.tingwei": (
        _constant(1.0),
        "强制触发（不问「是否发动」）：使用【杀】指定目标后 +4 个「霆」，目标任选若干项 ⇒ "
        "温和正分；`_constant` 不读任何字段",
    ),
    # 【寂灭】= 限定技（昂扬可刷新）：8 个「霆」（自己攒的资源）换"等同于目标体力上限值"的
    # 伤害，整局能反复刷新 ⇒ 明显正分。目标由座位步挑（`_HOSTILE_SEAT_STEPS` 的 `jimie:`）。
    "hero.shen_machao.jimie": (
        _constant(1.6),
        "限定技：失去 8 个「霆」，对一名角色造成等同其体力上限值的伤害（昂扬可刷新）："
        "资源是技能自产的、伤害按上限值算 ⇒ 明显正分；`_constant` 不读任何字段",
    ),
    # 始计篇-勇包·陈武董袭（背水批·票 01）。
    # 【毅烈】是**触发技**（出牌阶段开始时问一次「是否发动」）：发动本身零代价，收益温和
    # （一项本阶段加成，或两项 + 失去 1 点体力）。真正的权衡在选项面（`_OPTION_VALUES` 的
    # `yilie:1` / `yilie:2` / `yilie:beishui`）。
    "hero.chenwu_dongxi.yilie": (
        _constant(0.9),
        "触发问（无代价、收益温和）：本阶段【杀】上限+1 或「被【闪】抵消时摸一张」，"
        "背水版再多失去 1 点体力换两项 ⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 【奋命】= A 族主动技（出牌阶段限一次）：横置一名体力值不大于你的角色，已横置则摸他
    # 一张牌。座位步的目标方向由 `_HOSTILE_SEAT_STEPS` 的 `fenming:` 前缀决定（挑敌人）。
    "hero.chenwu_dongxi.fenming": (
        _constant(1.3),
        "主动技（出牌阶段限一次、无代价）：未横置 ⇒ 令其横置（给属性伤害铺路），已横置 ⇒ "
        "获得其一张牌（净赚一张）⇒ 明显正分；`_constant` 不读任何字段",
    ),
    # 谋攻篇-知包·谋田豫（背水批·票 02）【震袭】：非锁定触发技（"是否发动"会问）+ 段机。
    # 发动本身无代价：弃其手牌或移动其场上的一张牌，背水 = 两项都做（也无代价）⇒ 正分。
    "hero.mou_tianyu.zhenxi": (
        _constant(1.1),
        "每回合限一次的触发技（无代价）：弃其至多 X 张手牌（X = 距离）或移动其场上的一张牌，"
        "背水 = 两项都做 ⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）。四条都住**常量档**：
    # 【星魂】无代价、出牌阶段限一次——换牌 + 白嫖「其中的【杀】」（按 id、不判距离、不计
    # 次数），收益恒正；真正的取舍（怎么排两行 / 目标挑哪五张）不在"是否发动"这一问上。
    "hero.shen_jiangwei.xinghun": (
        _constant(2.0),
        "出牌阶段限一次、无代价：观看牌堆顶 5 张 + 手牌等量交换（净换牌），之后白嫖目标"
        "五张里的所有【杀】（不判距离、不计次数）⇒ 明显正分；`_constant` 不读任何字段",
    ),
    # 【天涛】是**锁定技**（不问「是否发动」；条目只为三向同步纪律存在，说明写清"不问、
    # 不读字段"）。AI 真正要答的是三区选一（`_OPTION_VALUES` 的 `tiantao:*`）与逐座选人
    # （`_HOSTILE_SEAT_STEPS` 的 `hero.shen_jiangwei.tiantao:`）。
    "hero.shen_jiangwei.tiantao": (
        _constant(0.0),
        "锁定技：结束阶段不问「是否发动」（派发环强制段直接跑），AI 没有可选的这一问；"
        "三区选一的分值在 `_OPTION_VALUES`，逐座选人在 `_HOSTILE_SEAT_STEPS`",
    ),
    # 【神霈】限定技：自救（回复 X ≥ 1 点，正把自己拉出濒死）**并且**反打 X 点雷电、还
    # 白拿 ☆ 回天 —— 完全没有理由不发动。是否可发动由限定位与"正进入濒死"挡在候选外。
    "hero.shen_jiangwei.shenpei": (
        _constant(3.0),
        "限定技：进入濒死时回复 X 点（X ≥ 1，把自己拉出濒死）+ 对一名其它角色造成 X 点"
        "雷电伤害 + 获得 ☆ 回天 ⇒ 救命的净收益，明显正分；`_constant` 不读任何字段",
    ),
    # 【回天】的跨轮代价（下个轮开始死亡）住**发动那一步之后**：AI 的常量档读不到
    # 「我这个回合结束就死」，按"免费额外回合"给**中等正分**（票面 §4.8 的裁定）；
    # ①② 的触发条件（别人的回合结束 ∧ 其体力大于你）由引擎在询问前判，AI 只管答这一问。
    "hero.shen_jiangwei.huitian": (
        _constant(1.5),
        "免费的一个额外回合（摸 1 + 额外回合）；代价「下个轮开始时死亡」跨轮、常量档读不到 ⇒ "
        "中等正分；`_constant` 不读任何字段",
    ),
    # 谋攻篇-同包·谋刘赪（mou-gong-tong 票 01）。两条技能的**触发段都是强制段**
    # （牌面无「可以」⇒ `Hook.forced`，从不进 `SKILL_ACTIVATION` 的面）⇒ 本表这两条只是
    # 同步纪律要求的登记，打分器不会被问到。AI 真正要答的是 ① 末尾那两问：
    # 「是否视为使用」的选项值登记在 `_OPTION_VALUES`（`lveying:use` / `yingwu:use`），
    # 座位步登记在 `_HOSTILE_SEAT_STEPS`（全限定前缀）。
    "hero.mou_liucheng.lveying": (
        _constant(1.0),
        "强制触发（不问「是否发动」）：攒「椎」换成摸一张 + 虚拟【过河拆桥】，没有代价 ⇒ "
        "温和正分；`_constant` 不读任何字段",
    ),
    "hero.mou_liucheng.yingwu": (
        _constant(1.0),
        "强制触发（不问「是否发动」）：攒「椎」换成摸一张 + 无次数限制的虚拟【杀】，没有代价 "
        "⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】受伤后二选一（弃一张牌 / 打来源 1 点），
    # 两条分支都为自己创造价值、没有代价；接链还会继续 ⇒ 与标准【刚烈】同档。
    "hero.mou_xiahoudun.ganglie": (
        _constant(4.0),
        "受伤后二选一：拆来源一张牌（黑色还能接选项 2）或直接打来源 1 点，两条都为正、无代价；"
        "`_constant` 不读任何字段",
    ),
    # 【清俭】：把刚到弃牌堆的那一张还给原主、自己摸一张（净 +1），每轮每名角色各一次。
    "hero.mou_xiahoudun.qingjian": (
        _constant(2.5),
        "别人的牌恰好一张被弃置后令其获得之、然后自己摸一张（净 +1 张），无代价、有每轮额度；"
        "`_constant` 不读任何字段",
    ),
    # 群英包·「锋势」陆逊（qunying 票 01）【谦逊】：A 族主动技（一步选代价 + 手写段机）。
    # 代价轻重由 `_OPTION_VALUES` 分档（弃光手牌最贵、掉 1 点血最便宜）；这里只回答
    # "要不要点这个技能"——有代价但换一张免费的牌 / 一次检索，温和正分。
    "hero.qunying_luxun.qianxun": (
        _constant(1.0),
        "代价换一次免费效果（视为使用一张非装备牌 / 移动场上一张牌 / 检索一张牌）；"
        "代价的贵贱在 `_OPTION_VALUES` 里分档 ⇒ 温和正分",
    ),
    # 群英包·「锋势」祢衡（qunying 票 05）【舌剑】：**有代价**——要付一张"点数大于牌堆顶"的
    # 手牌（置于牌堆顶，之后还能被摸到）；换一张不计次数、无视防具的雷【杀】。
    # 已知局限（AI 适配契约 §1 第 5 条）：每帧现算的**牌堆顶**不在 `PlayerView` 里（它只
    # 有 `deck_count` / `discard`），故 AI 看不见"该挑哪一张"，只能按 `_score_select_cards`
    # 的牌价挑一张合格牌；合格性由引擎的**过滤后选择面**保证（不合格的牌不进面）⇒ 合法性
    # 不受影响。`_constant` 不读任何字段。
    "hero.qunying_niheng.shejian": (
        _constant(1.3),
        "代价 = 一张点数大于牌堆顶的手牌（置顶后仍会被摸到）⇒ 付一张牌换一张无次数限制、"
        "无视防具的雷【杀】，温和正分；牌堆顶点数不在 `PlayerView` 里 ⇒ 挑哪张牌交给"
        "`_score_select_cards`（合格性由过滤后的选择面保证）；`_constant` 不读任何字段",
    ),
    # 【狂才】= 结束阶段的**盲猜**（类别 1/3、花色 1/4、点数 1/13 命中，命中则获得 3/4/13 张）：
    # 没有代价、期望收益约等于一张牌 ⇒ 温和正分；声明项的分档在 `_OPTION_VALUES` 里。
    "hero.qunying_niheng.kuangcai": (
        _constant(1.0),
        "没有代价的盲猜（类别 1/3、花色 1/4、点数 1/13），命中即获得 3/4/13 张牌 ⇒ "
        "期望约一张牌、温和正分；声明项分档在 `_OPTION_VALUES`；`_constant` 不读任何字段",
    ),
    # 一将成名-2011·OL：陈宫【明策】（yijiang-2011-chengong-masu 票 01）。
    # **有代价**（交出一张装备牌 / 【杀】），收益一半归接收者（它可以选摸一张，或视为使用
    # 一张【杀】）⇒ 不是纯赚；常量档读不到"第二目标池空不空"与接收者的敌我关系，故给温和
    # 正分。接收者的二选一分档在 `_OPTION_VALUES`（`mingce:slash` / `mingce:draw`）。
    "hero.chengong.mingce": (
        _constant(1.4),
        "出牌阶段限一次：交出一张装备牌 / 【杀】（有代价），令接收者二选一——视为使用一张"
        "【杀】（使用者是接收者、目标已由你选定）或摸一张；收益一半归接收者、且没有第二目标"
        "时只剩摸一张 ⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 一将成名-2011·OL：马谡【散谣】——**有代价**（弃一张牌）换 1 点伤害（目标限体力值最大的
    # 那几名，可能是自己也可能是敌人）；比【青囊】的"回复"略低一点（伤害不可控目标）⇒ 温和正分。
    "hero.masu.sanyao": (
        _constant(1.6),
        "出牌阶段限一次：弃一张牌（手牌 / 装备区）对全场体力值最大的一名角色造成 1 点伤害"
        "（含自己；并列者全在候选里）⇒ 有代价、目标受限，温和正分；`_constant` 不读任何字段",
    ),
    # 一将成名-2011·OL：马谡【制蛮】——防止这次伤害，然后获得目标场上的一张牌；目标两区都空
    # 时只有"防止"的收益（救队友 / 挡斩杀）⇒ 仍为正分。
    "hero.masu.zhiman": (
        _constant(1.2),
        "当你对其他角色造成伤害时：防止此伤害（可救队友 / 挡斩杀）+ 获得其场上的一张牌"
        "（目标两区都空时只有防止收益）⇒ 温和正分；`_constant` 不读任何字段",
    ),
    # 袖里乾坤-武将组1：凌操【独进】（xiuli-qiankun-1 票 01）。
    # **没有代价**（不弃牌 / 不失体力 / 无次数成本），唯一决策是发动 / 放弃；X 的大小只改
    # 收益、不改方向 ⇒ 常量即正；与【英姿】(+1 = 2.5) / 【好施】(+2 = 2.5) 同档。
    "hero.lingcao.dujin": (
        _constant(2.5),
        "摸牌阶段多摸 X+1 张（X = 装备区实体牌数 ÷ 2 向下取整，0 装备也净赚一张）⇒ 没有"
        "代价、不占次数，恒为正；`_constant` 不读任何字段",
    ),
    # 袖里乾坤-武将组1：孙茹【影箭】（xiuli-qiankun-1 票 02）。
    # **没有代价**：准备阶段白嫖一张无距离限制的普通【杀】，还不占出牌阶段的使用次数；
    # 唯一决策是发动 / 放弃（目标步由 `_HOSTILE_SEAT_STEPS` 的 `yingjian:` 选敌人）。
    # 2.0 对齐【神速】"一张无距离【杀】"那一档的估价，不为它新造更高的手写值。
    "hero.sunru.yingjian": (
        _constant(2.0),
        "准备阶段视为使用一张无距离限制的普通【杀】（不占出牌阶段次数）⇒ 没有代价、"
        "不读任何字段；`_constant` 不读任何字段",
    ),
    # 袖里乾坤-武将组1：留赞【奋音】（xiuli-qiankun-1 票 03）。
    # **没有代价**（不弃牌 / 不失体力 / 无次数成本），条件（本回合上一张颜色不同）成立时
    # 净赚一张、候选只在成立时出现 ⇒ 常量即正；与【渐营】/【集智】同档，不为它新造手写值。
    "hero.liuzan.fenyin": (
        _constant(2.5),
        "回合内使用与上一张颜色不同的牌时摸一张（无色与红黑互不相同）⇒ 没有代价、"
        "候选只在条件成立时出现；`_constant` 不读任何字段",
    ),
    # 袖里乾坤-武将组2：曹纯【缮甲】（caochun-jie-wolong 票 01）。
    # **没有净牌数代价**：摸 3 弃 X（X = max(0, 3 − 本局装备区失去牌数) ≤ 3 ⇒ 手牌数永不为
    # 负；X=3 时是纯牌质过滤），再加 rider① 免费【杀】（≈【影箭】/【神速】2.0 档）与
    # rider② 本阶段无距离（≈【决堰】一档）。X 的唯一读口 `lost_equipment_ever` **不进视图**
    # （整局计数也不可从见过的记录重建）⇒ 只能常量档，值 = 裁定过的结果。
    # 已知局限：弃哪几张由 `_score_select_cards` 按牌价挑，不保证两个 rider 的类型。
    "hero.caochun.shanjia": (
        _constant(2.4),
        "摸三张并弃 X 张（X ≤ 3 ⇒ 牌数不为负），另有免费虚拟【杀】与本阶段无距离；"
        "X 读不到（不进视图）⇒ `_constant` 不读任何字段",
    ),
    # 一将成名-2013·满宠【峻刑】（yijiang-2013-manchong-caochong 票 01）。
    # 代价 = 自弃 ≥1 张手牌（AI 的选牌步按成本挑最便宜的一张 ⇒ 实际恒 1 张）；收益 = 目标弃 1 张
    # **或**翻面 + 摸 X。目标通常选弃 1 张 ⇒ 1 换 1 的牌质过滤 + 翻面威胁，故低于【奔袭】2.2、
    # 高于纯白拿的一档。读不到目标手里的类别构成（Q1 的判据在服务端），`_constant` 不读任何字段。
    "hero.manchong.junxing": (
        _constant(1.2),
        "出牌阶段限一次：自弃 ≥1 张手牌，令一名其他角色弃 1 张（类别与那批牌均不同）或翻面 + 摸 X；"
        "1 换 1 的牌质过滤 + 翻面威胁 ⇒ 常量；读不到目标手牌类别",
    ),
    # 一将成名-2013·满宠【御策】（同票）。
    # 无代价（展示不失去牌）⇒ 来源弃 1 张或自己回复 1 点，恒定正收益；读不到来源手牌类别
    # （决定它能不能选弃牌那一项），满体力时只剩弃牌一项。
    "hero.manchong.yuce": (
        _constant(2.5),
        "受伤后展示一张手牌（不失去），令来源弃 1 张类别不同的手牌或自己回复 1 点 ⇒ "
        "无代价、恒为正；读不到来源手牌类别",
    ),
    # 一将成名-2013·曹冲【称象】（yijiang-2013-manchong-caochong 票 02）。
    # 无代价：受伤后亮出牌堆顶四张、挑点数和 ≤ 13 的任意张（0 张也合法）。读不到牌堆顶，
    # 选牌打分走 `_score_select_cards`（处理区槽位按"获得"取正价），候选已被
    # `max_rank_sum` 收窄 ⇒ 常量即正。
    "hero.caochong.chengxiang": (
        _constant(2.5),
        "受伤后亮四张、白拿点数和 ≤ 13 的任意张（0 张也合法）⇒ 无代价、恒为正；读不到牌堆顶",
    ),
    # 一将成名-2013·曹冲【仁心】（同票 02）。
    # 代价 = 翻面（跳过下个回合）+ 一张装备牌；收益 = 保住一名 1 体力角色（整次伤害）。
    # **已知局限**：`SkillActivationQuery` 不带"谁在挨打"（协议无该字段）⇒ AI 分不出敌友、
    # 恒发动（保护敌人也照发）；要修得先给询问面补触发上下文（E2 另票）。
    "hero.caochong.renxin": (
        _constant(1.5),
        "其他角色体力为 1 时挨打：弃一张装备牌 + 翻面，防止整次伤害 ⇒ 保核；"
        "读不到挨打的是谁（询问面无触发上下文）⇒ 恒发动",
    ),
    # 一将成名-2012·钟会【权计】/【自立】/☆【排异】（yijiang-2012-zhonghui 票 01）。
    # 【权计】**无代价**：摸 1 再放 1 张手牌到武将牌上（净手牌 0，但攒 1 张"权" + 手牌上限 +1，
    # 且是【自立】的门槛）⇒ 常量为正；残血时"权"更快到 3，这条不读体力也能发动（恒为正）。
    "hero.zhong_hui.quanji": (
        _constant(2.0),
        "受伤 1 点后摸一张、再放一张手牌到武将牌上（称“权”）⇒ 无代价攒牌 + 手牌上限 +1，"
        "并为【自立】攒门槛",
    ),
    # 【自立】是**觉醒技**：强制发动、不出"是否发动"询问 ⇒ 这条只服务"这条技能值多少"的
    # 语义表（与【勤学】同姿态）；选项步由 `_score_select_option` 按两项的通用价挑。
    "hero.zhong_hui.zili": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：选项 = 回复 1 点 / 摸两张，"
        "随后减 1 点上限并获得 ☆【排异】",
    ),
    # ☆【排异】（觉醒后才有实例）：一张"死牌"（权）换**目标**摸 2 + 可能的 1 点伤害。
    # 目标选谁由策略决定：本方 ⇒ 纯过牌；敌方 ⇒ 常在摸牌后触发伤害。读 `view.players` 太贵，
    # 常量即可（与【攻心】同为"觉醒后的强力主动技"档）。
    "hero.zhong_hui.paiyi": (
        _constant(3.0),
        "出牌阶段限一次：移去一张“权”令一名角色摸两张，若其手牌数大于你再对其造成 1 点伤害 ⇒ "
        "把死牌换成过牌（或一次伤害）",
    ),
    # 界一将成名-2012·界钟会（yijiang-2012-zhonghui 票 02）：三条与标版同一份实现 / 同一条
    # 语义，差别只有【权计】**多一个免费触发面**（出牌阶段结束时）⇒ 值略高。
    "hero.jie_zhong_hui.quanji": (
        _constant(2.5),
        "受伤 1 点后**或**自己的出牌阶段结束时（手牌多于体力）摸一张、放一张到武将牌上 ⇒ "
        "一回合最多两次攒「权」+ 手牌上限 +1",
    ),
    "hero.jie_zhong_hui.zili": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问；选项之前自动演出墨字 + 语音）："
        "回复 1 点 / 摸两张，然后减 1 点上限并获得 ☆【排异】",
    ),
    "hero.jie_zhong_hui.paiyi": (
        _constant(3.0),
        "同钟会【排异】：移去一张“权”令一名角色摸两张，若其手牌数大于你再造成 1 点伤害",
    ),
    # 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：**形状档**（Q19 A）。
    # 读蓄力点 / 体力 / 体力上限 / 当前回合座位；持续期收益 − 蓄力点机会价，
    # X 的档位由 —— `_OPTION_VALUES` 的「1 点」「2 点」「3 点」「4 点」决定（峰值在 3 点：
    # 满血时第 4 点买不到额外分支、还会把池子清空）。
    "hero.shi_zhonghui.sizi": (
        _score_sizi,
        "出牌阶段限一次，消耗任意点蓄力点（X ∈ [1, 当前点数]）：X 个回合内全场【杀】伤害+1、"
        "每个回合末摸两张且本回合用杀者各失 1 点；X 大于体力时再逼无人用杀的一方失 1 点。"
        "读 `charge_points` / `hp` / `hp_max` / `turn_seat`（形状档，不是常量档 ⇒ 键表里读到 "
        "`unregistered_anchor()`）",
    ),
    # bingshi-qi-dengai 票 01：势邓艾【屯田】/【凿险】/【急袭】。
    "hero.shi_dengai.tuntian": (
        _score_shi_dengai_tuntian,
        "蓄力技（0/0）：①失去非伤害类牌 +1 点；②出牌阶段消耗任意点，令至多等量名角色各得"
        "一张红桃；③满则摸 1 且上限 +1。形状档：只读 `charge_points` / `turn_seat`；X 由 "
        "`_score_select_option` 的屯田专属分支按弃牌堆里的三张关键牌估（形状档 ⇒ "
        "`unregistered_anchor()`）",
    ),
    "hero.shi_dengai.zaoxian": (
        _constant(0.0),
        "锁定技：消耗蓄力点时自动触发（无「是否发动」询问）；获得牌的价值烘进屯田的"
        "「凿险奖励」项（`_score_select_option` 的屯田分支）",
    ),
    "hero.shi_dengai.jixi": (
        _score_shi_dengai_jixi,
        "TURN_END 触发：弃当前回合角色一张牌 + 选本回合你牌目标中的合法角色，视为使用一张"
        "多目标无距离【顺手牵羊】。形状档：读 `turn_seat` 与当前回合角色的敌我关系；"
        "目标步由 `_HOSTILE_SEAT_STEPS` 的 `hero.shi_dengai.jixi:` 估值",
    ),
    # 兵势篇-势包·势钟会【迂难】（bingshi-shi-zhonghui 票 11）：**觉醒技强制发动**、
    # 不出"是否发动"询问 ⇒ 与【自立】/【天翊】同姿态的常量档；条目只满足三向同步
    # （克昌是锁定技，按纪律**不登记**）。
    "hero.shi_zhonghui.yunan": (
        _constant(2.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：势力变更为群 + 获得 / 升级"
        "【克昌】——没有可选形态、也没有可读的收益差，条目只满足三向同步，打分不被读取",
    ),
    # 将星独具武将组2·星甘宁（xing-ganning 票 03）：两条都是**常量档**（票面「AI 打分登记」）。
    # 【锦帆】① **有代价**（放上去的牌不能用于交出手牌 / 弃置成本），收益 = 每张离开武将牌时
    # 检索一张同花色 + 这些牌不被弃牌阶段弃置。打分器是 `_constant` ⇒ **不读任何字段**；
    # "放几张"由 SELECT_CARDS 的通用打分器按牌面处理（放最便宜的牌），故常量正分足够让
    # AI 每次发动。
    "hero.xing_ganning.jinfan": (
        _constant(5.0),
        "弃牌阶段开始时把任意张手牌置于武将牌上称为“铃”：有代价（铃不能用于交出手牌 / "
        "弃置成本），收益 = 每张离开时检索一张同花色 + 不被弃牌阶段弃置；"
        "`_constant` **不读任何字段**（放几张由 SELECT_CARDS 的通用打分器按牌面处理）",
    ),
    # 【射却】= "别人的准备阶段、其装备区有牌 ⇒ 对其使用一张【杀】（无视防具）"，与
    # 【诛害】同档的"回合外一刀"；代价 = 手里 / 铃里的一张【杀】。常量 2.0 与【诛害】同价
    # （两条都是"回合外的一刀"，射却多一个无视防具、少一个造成过伤害的前置）。
    "hero.xing_ganning.sheque": (
        _constant(2.0),
        "其他角色的准备阶段（其装备区有牌）对其使用一张【杀】，此【杀】无视防具：与"
        "【诛害】同档的回合外一刀（代价 = 一张【杀】）；`_constant` 不读任何字段",
    ),
    # 谋攻篇-能包·谋公孙瓒（mou-gongsunzan 票 01）：两条都是**常量档**。
    # 【义从】**有代价**（X 点蓄力点，池子 2/4），收益 = 本轮距离 ∓1 + X 张"当手牌用"的牌
    # （「扈」不占手牌、不被弃牌阶段弃掉）。介乎星甘宁【锦帆】5.0（纯正收益）与谋【弘援】
    # 2.4（1 点换两张）之间。`_constant` ⇒ **不读任何字段**；X 与两项的档位分别由
    # `_OPTION_VALUES` 的「N 点」一组与 `yicong:attack` / `yicong:defense` 决定。
    "hero.mou_gongsunzan.yicong": (
        _constant(3.6),
        "蓄力技（2/4）①每轮开始时可消耗任意点蓄力点并选择一项：本轮你算别人距离 -1 / "
        "别人算你距离 +1，然后置 X 张【杀】/【闪】为“扈”（可当手牌使用 / 打出、至多四张）："
        "**有代价**（点数），收益 = 本轮距离 + X 张不占手牌的牌；`_constant` **不读任何字段**"
        "（X 与两项由 `_OPTION_VALUES` 决定）",
    ),
    # 【趫猛】**无代价**，两档都是净收益（弃其一张 + 摸一张 / 获得 3 点蓄力）。2.6 与
    # 界【趫猛】的"白拿一张坐骑牌"同一档的偏保守正分：宁可偶尔白发，也不要静默跳过。
    "hero.mou_gongsunzan.qiaomeng": (
        _constant(2.6),
        "当你使用【杀】对一名角色造成伤害后（若你拥有技能“义从”）选择一项："
        "1.弃置其区域里的一张牌并摸一张牌；2.获得3点“蓄力”点——**无代价**、两档都净收益；"
        "`_constant` 不读任何字段",
    ),
    # 神话再临-山包·神赵云（shan-shenzhaoyun 票 08）：【绝境】锁定、【龙魂】非锁定。
    # 【绝境】是纯修饰器（手牌上限 +2）+ 帧外濒死钩子（进入 / 脱离各摸一张）：恒生效、
    # **没有「是否发动」询问**，按锁定技纪律写 0.0 + 说明；`_constant` ⇒ 不读任何字段。
    "hero.shen_zhaoyun.juejing": (
        _constant(0.0),
        "锁定技：手牌上限 +2，进入 / 脱离濒死时各摸一张——恒生效、**没有询问**、没有代价，"
        "价值已在手牌上限与濒死结算里体现，不额外加分；`_constant` **不读任何字段**"
        "（不是漏看：这一条从不出现在询问面里，0.0 是锁定技的裁定档）",
    ),
    # 【龙魂】**无代价**：来源牌本来就是这一手要用出去 / 打出的牌，1 张与 2 张的产物同价，
    # 2 张红 / 黑还白拿附加段（回复 / 伤害 +1、弃当前回合角色一张）。发动 = 一条
    # `ActivateSkill(来源, 目标)`，`_constant` ⇒ **不读 `view` 的任何字段**；"1 张还是 2 张"
    # 不归这条打分：`_fill_activation` 对清单的可变张数来源步按 `max` 填满（票 05 的已签口径）。
    "hero.shen_zhaoyun.longhun": (
        _constant(2.0),
        "至多两张同花色牌按花色转化（♥桃 / ♦火杀 / ♣闪 / ♠无懈），2 张红 +1 回复或伤害、"
        "2 张黑弃当前回合角色一张：**没有额外代价**（来源就是这一手要打出的牌，附加段白拿）"
        "⇒ 保守给正；`_constant` **不读 `view` 的任何字段**（源组与目标由清单填表决定，"
        "产物映射住在引擎的候选回调里）",
    ),
    # SP武将组12·王元姬（sp12-wangyuanji 票 01 / 用户 2026-12-16 签 Q1–Q5）。
    # 【谦冲】锁定技：① 的派生（帷幕 / 明哲）恒生效、② 的选项步是**必答**（没有"是否发动"
    # 可打分，AI 只填选项，见 `_OPTION_VALUES` 的三条"基本牌 / 锦囊牌 / 装备牌"）⇒ 本条只作
    # A 族锚；`_constant` ⇒ **不读任何字段**。
    "hero.wangyuanji.qianchong": (
        _constant(2.4),
        "锁定技：装备区全黑 / 全红时视为拥有【帷幕】/【明哲】；否则出牌阶段开始时选一种牌的"
        "类型，本阶段使用该类型的牌无距离与次数限制——**无代价**、对进攻显著增益；"
        "`_constant` **不读任何字段**（② 的那一问没有放弃出口，打分面在 `_OPTION_VALUES`）",
    ),
    # 【尚俭】锁定技 + **强制摸牌**（Q3：不问、不花牌）：每个回合的结束阶段，本回合失去的牌
    # 不多于体力值就摸等量的牌 ⇒ 无代价的净赚，按"白拿两张"一档偏保守给正；
    # `_constant` ⇒ **不读任何字段**。
    "hero.wangyuanji.shangjian": (
        _constant(2.6),
        "锁定技：任一角色的结束阶段，若你于此回合失去的牌不大于你的体力值，摸等同于失去数量的"
        "牌——**无代价**（不计费、不弃牌）、强制摸牌 ⇒ 无代价的净赚；"
        "`_constant` **不读任何字段**",
    ),
    # ☆【明哲】**非锁定技**（必登）：与 SP诸葛瑾【明哲】逐字同文 ⇒ 抄同一档分值。
    "hero.wangyuanji.mingzhe": (
        _constant(2.0),
        "回合外因使用 / 打出 / 弃置失去一张红色牌就摸一张：无代价、条件常满足 ⇒ 与 SP诸葛瑾"
        "【明哲】同价（本仓取 **C 档同文对**，见 `src/sgs/skills/reuse.py`）；"
        "`_constant` 不读任何字段",
    ),
    # SP武将组12·赵统赵广（sp12-zhaotong-zhaoguang 票 01 / 用户 2026-12-12 签 Q1–Q4）。
    # 【翊赞】**非锁定技**（必登）：转化声明（`CANDIDATES`，不走 SKILL_ACTIVATION 询问），
    # 条目是 A 族锚 + AI 从转化清单填表时的语义价。**一级有代价**（2 张换 1 张基本牌）、
    # **二级免费**（1 张换 1 张）——等级不在 `PlayerView` / `PlayerPublic` 里，一个常量只能
    # 取中间值（已知限制，与界【渐营】② 同档）；`_constant` **不读任何字段**。
    "hero.zhaotong_zhaoguang.yizan": (
        _constant(1.2),
        "一级把两张牌（≥1 张基本牌）当任意基本牌、二级把一张基本牌当任意基本牌使用 / 打出："
        "一级是 2 换 1、二级是 1 换 1，产物牌名由清单的产物步选（杀 / 桃 / 闪 / 酒…）⇒ "
        "一级有代价、二级免费，常量取中间值；`_constant` **不读任何字段**（等级不在视图里）",
    ),
    # 【龙渊】**觉醒技**（强制发动、不出示『是否发动』询问）：条目只为满足正向检查，
    # 由构造测试与金录像覆盖（抄【潜心】/【勤学】两条）。
    "hero.zhaotong_zhaoguang.longyuan": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』询问）：准备阶段若本局发动过 3 次【翊赞】，"
        "把【翊赞】升到 2 级——条件满足即跑，没有可放弃的决策面 ⇒ 语义锚 0.0；"
        "`_constant` **不读任何字段**",
    ),
    # SP武将组10·张翼【执义】（sp10-zhangyi 票 01）。**锁定技**（不是必登，但登记是为了
    # 文档化 AI 的立场；真正的打分面在选项步的 `_OPTION_VALUES`）：
    # 任一角色的结束阶段，若本回合使用 / 打出过基本牌 ⇒ 二选一（白嫖一张基本牌 / 摸一张）。
    # **无代价**（不弃牌、不失体力、不占次数）、条件常满足 ⇒ 与【尚俭】(2.6) 同档的净赚。
    "hero.zhangyi.zhiyi": (
        _constant(2.4),
        "锁定技：任一角色的结束阶段，若你本回合使用 / 打出过基本牌，二选一——视为使用其中"
        "一张（常见是【杀】）或摸一张牌——**无代价**、不占次数 ⇒ 无代价的净赚；"
        "`_constant` **不读任何字段**（二选一的取向由 `_OPTION_VALUES` 的 `zhiyi:*` 定）",
    ),
    # SP武将组3·SP蔡文姬（sp3-caiwenji 票 01）。
    # 【陈情】每轮一次：濒死时令另一名其他角色摸四弃四，四色则视为【桃】救人。
    # **无代价**（不弃自己的牌、不占次数），条件已排除"没有合法座位"的情形 ⇒ 净赚；
    # `_constant` **不读任何字段**（选谁由座位步的缺省"帮盟友"取向决定、弃哪四张由
    # 被令角色的通用牌值决定；两者的细粒度取向留待后续 AI 票）。
    "hero.caiwenji_sp.chenqing": (
        _constant(1.4),
        "每轮限一次：一名角色进入濒死时，令另一名其他角色摸四张并弃置四张；四张花色各"
        "不同 ⇒ 其视为对濒死者使用【桃】。**无代价**、发动条件已排除没有合法座位的情形"
        " ⇒ 净赚；`_constant` **不读任何字段**",
    ),
    # 【默识】结束阶段把一张手牌当本回合出牌阶段用过的第一 / 第二张基本牌或普通锦囊使用
    # （两段都可放弃）——**无代价**、不占【杀】次数 ⇒ 净赚；目标步已登记为敌人。
    "hero.caiwenji_sp.moshi": (
        _constant(2.0),
        "结束阶段：将一张手牌当本回合出牌阶段用过的第一张基本牌或普通锦囊使用，然后可再"
        "将一张手牌当第二张使用——**无代价**、不占出牌阶段【杀】次数 ⇒ 净赚；"
        "`_constant` **不读任何字段**（目标取向由 `_HOSTILE_SEAT_STEPS` 的 "
        "`hero.caiwenji_sp.moshi:` 定）",
    ),
    # SP武将组2·移动版·诸葛恪移动版（sp2-zhugeke 票 01）。
    # 【傲才】**用了不亏**（用户 2026-12-17 注 3）：发动 = 免费观看牌堆顶两张，没有合用的
    # 基本牌就放弃、回落真牌 / 转化档，**零副作用** ⇒ 恒该发动；`_constant` **不读任何字段**
    # （牌堆顶对 AI 不可见：本技能不声明 `SkillDef.deck_top`）。
    "hero.zhugeke_mobile.aocai": (
        _constant(3.0),
        "提供者：需要基本牌时免费观看牌堆顶两张，可用就打、没用就放弃（回落真牌档，"
        "零副作用）⇒ 用了不亏、恒该发动；`_constant` **不读任何字段**",
    ),
    # 【黩武】1 点伤害换 X 张牌（X = 目标体力值），只有"1 体力目标的补刀"划算
    # （1 张牌 + 1 点体力换一条命）；X ≥ 2 时是拿两/三张牌买 1 点伤害，保守不给正分。
    "hero.zhugeke_mobile.duwu": (
        _score_duwu,
        "1 点伤害的代价 = 目标体力值张牌：只有对 1 体力目标（X=1，且我体力 ≥ 2 时）"
        "才正分——1 张牌 + 1 点体力换一条命；X ≥ 2 时牌价高于 1 点伤害 ⇒ 保守不动",
    ),
    # 神话再临-山包·蔡文姬【悲歌】（shan-caiwenji 票 03；用户 2026-12-19 签）。
    # **有代价**（弃一张手牌 / 装备区的牌），但四种花色结局对持有者都不亏——♥ 挨打者回血 /
    # ♦ 摸两张 / ♣ 拆来源两张 / ♠ 翻来源面；花色事前未知，一个常量只能取"期望为正"的中间值。
    # `_constant` ⇒ **不读任何字段**：代价与收益都由步骤和判定决定，不在候选面上（判定结果、
    # 谁挨打都不进 `SKILL_ACTIVATION` 的询问面）。【断肠】（同将）是锁定技 ⇒ 不入表。
    "hero.caiwenji.bange": (
        _constant(2.5),
        "任何人挨【杀】族伤害后：弃一张自己的牌（手牌 + 装备区）换一次判定，♥ 其回复 1 点 / "
        "♦ 其摸两张 / ♣ 来源弃两张 / ♠ 来源翻面——四种结局都不亏，代价只是一张牌 ⇒ 常量给正；"
        "`_constant` **不读任何字段**（花色与挨打者都不在询问面上）",
    ),
    # 界限突破-山包·界蔡文姬【悲歌】（jie-shan-batch 票 01；用户 2026-12-15 签「同意」）：
    # 与标版同代价、同四种结局，只有 ♥ 的回复量升为 X（≥1）与 ♦ 摸 2 → 3 ⇒ **严格不劣**，
    # 阈值只回答「有牌就发动 vs 放弃」，判定不变 ⇒ 沿标版 _constant(2.5)，不读任何字段。
    # 【断肠】（同将）是锁定技 ⇒ 不入表。
    "hero.jie_caiwenji.bange": (
        _constant(2.5),
        "任何人挨【杀】族伤害后：弃一张自己的牌（手牌 + 装备区）换一次判定，♥ 其回复 X 点"
        "（X = 此次伤害的最终伤害值）/ ♦ 其摸三张 / ♣ 来源弃两张 / ♠ 来源翻面——比标版严格更赚，"
        "同样不亏 ⇒ 常量给正；`_constant` **不读任何字段**（花色与挨打者都不在询问面上）",
    ),
    # 神话再临-山包·邓艾（shan-dengai 票 01）。
    # 【屯田】**无代价**（判定不花牌）：非♥ 得一张「田」（攒距离、将来还能当【顺手牵羊】），
    # ♥ 只是白判一次 ⇒ 略高于【连营】(2.0)。`_constant` ⇒ **不读任何字段**（花色事前未知，
    # 也不在询问面上）。
    "hero.dengai.tuntian": (
        _constant(2.2),
        "回合外失去牌：免费判定一次，非♥ 得一张「田」（减距离、可作【顺手牵羊】）、♥ 零收益"
        "——无代价 ⇒ 常量给正；`_constant` **不读任何字段**",
    ),
    # 【凿险】觉醒技**强制发动**、不出「是否发动」询问 ⇒ 条目只服务语义表（与【魂姿】同姿态）。
    "hero.dengai.zaoxian": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』）：田 ≥ 3 时减 1 点上限、获得 ☆【急袭】",
    ),
    # ☆【急袭】= 一张「田」当【顺手牵羊】：多一条拆牌路径（与【奇袭】(2.0) 同档），代价是
    # 一张田（田还会回弹距离）⇒ 常量 2.0。
    "hero.dengai.jixi": (
        _constant(2.0),
        "把一张「田」当【顺手牵羊】：多一条拆牌路径，代价是一张田（田少一张 ⇒ 距离减免回落）；"
        "`_constant` **不读任何字段**",
    ),
    # 界限突破-山包·界邓艾（jie-shan-batch 票 02；用户 2026-12-15 签「同意」）：
    # 三条与标版同代价 / 同形状，只有【屯田】的 ♥ 支从零收益变成「获得判定牌」（严格更优）
    # 与【凿险】授予表换界急袭 ⇒ 常量值不改、说明各补一句差异。`_constant` **不读任何字段**。
    "hero.jie_dengai.tuntian": (
        _constant(2.2),
        "回合外失去牌：免费判定一次，♥ 获得判定牌 / 非♥ 得一张「田」（减距离、可作【顺手牵羊】）"
        "——无代价 ⇒ 常量给正；`_constant` **不读任何字段**",
    ),
    "hero.jie_dengai.zaoxian": (
        _constant(0.0),
        "觉醒技**强制发动**（引擎不出示『是否发动』）：田 ≥ 3 时减 1 点上限、获得界版 ☆【急袭】",
    ),
    "hero.jie_dengai.jixi": (
        _constant(2.0),
        "把一张「田」当【顺手牵羊】：多一条拆牌路径，代价是一张田（田少一张 ⇒ 距离减免回落）；"
        "`_constant` **不读任何字段**（与标版同一份段机、读界版自己的田区）",
    ),
    # yijiang-2015-caorui 票 01：一将成名-2015·曹叡三条。
    # 【恢拓】**无代价**（判定不花牌）：红 ⇒ 其回复 1 点 / 黑 ⇒ 其摸 X 张（X = 此次伤害值）
    # ⇒ 两种结局都不亏，比带成本的【悲歌】(2.5) 同档给正。`_constant` ⇒ **不读任何字段**。
    "hero.caorui.huituo": (
        _constant(2.5),
        "受伤后令一名角色判定：红 ⇒ 其回复 1 点 / 黑 ⇒ 其摸 X 张（X = 此次伤害的最终伤害值）"
        "——无代价、两种结局都不亏 ⇒ 常量给正；`_constant` **不读任何字段**",
    ),
    # 【明鉴】**有代价**（交光自己的手牌）换队友的下个回合手牌上限 +1 / 出杀次数 +1；
    # 座位步选的自家人（该步**不登记** `_HOSTILE_SEAT_STEPS`：牌面是给盟友用的，落「帮盟友」
    # 的缺省分支）。`_constant` ⇒ **不读任何字段**（手牌质量与队友身份不在这一问的面上）。
    "hero.caorui.mingjian": (
        _constant(1.5),
        "出牌阶段限一次：把全部手牌交给一名其他角色（代价 = 交光手牌），换其下个回合手牌上限"
        "+1、出杀次数上限 +1——收益归队友 ⇒ 常量给正；座位步走「帮盟友」缺省分支；"
        "`_constant` **不读任何字段**",
    ),
    # 【兴衰】主公技 + 限定技：进入濒死时令其他魏势力角色依次选是否令自己回复 1 点体力
    # （答是者在此次濒死结算结束后各受 1 点无来源伤害）——**无代价**、整局一次、保命价值高
    # ⇒ 常量给正。那个「是否」是**对别人**的询问（`xingshuai:yes` 的分值见 `_OPTION_VALUES`）。
    "hero.caorui.xingshuai": (
        _constant(2.0),
        "主公技 + 限定技：进入濒死时令其他魏势力角色依次选择是否令你回复 1 点体力"
        "（答是者在此次濒死结算结束后各受到 1 点无来源伤害）——无代价、整局一次、保命 "
        "⇒ 常量给正；`_constant` **不读任何字段**",
    ),
    # doudizhu 票 07：地主专属的两条模式规则技能（`carrier = MODE`、GLOBAL 授予）。
    # 【飞扬】**有代价**：弃 2 张手牌（`cost` 步）换弃掉自己判定区的 1 张延时锦囊
    # （`judge` 步，由发动者选）——延时锦囊通常每回合都在伤自己，2 张手牌换掉它一般
    # 净正 ⇒ 常量给正；条件（判定区有牌 ∧ 手牌 ≥ 2 ∧ 本回合未用）由引擎在发问前自校，
    # `_constant` **不读任何字段**（选哪张牌由 `_score_select_cards` 按面内牌面定）。
    "mode.doudizhu.feiyang": (
        _constant(1.6),
        "判定阶段开始时（每回合 1 次，非锁定、可放弃）：**代价** = 弃 2 张手牌（`cost` 步，"
        "进弃牌堆、照常触发弃置类效果）；**效果** = 弃自己判定区 1 张（`judge` 步，"
        "发动者从判定区的延时锦囊里选一张）——2 张手牌换掉一张每回合生效的延时锦囊通常"
        "净正 ⇒ 常量给正；`_constant` **不读任何字段**",
    ),
    # 【跋扈】是**锁定技**（没有「是否发动」询问）：①**你的**准备阶段开始时立即摸 1 张
    # （正常摸牌，可被「获得牌后」类相关技能响应）；②出牌阶段【杀】的额定次数上限 +1
    # （静态 `COUNT_LIMIT`，加式、`None` 无限保留）。按纪律写 0.0 + 说明。
    "mode.doudizhu.bahu": (
        _constant(0.0),
        "锁定技：①你的准备阶段开始时立即摸 1 张（正常摸牌）；②出牌阶段【杀】的额定次数上限 +1"
        "（静态 `COUNT_LIMIT`，叠加、`None` 无限保留）——恒生效、无「是否发动」询问",
    ),
    # 一将成名-2012·荀攸（2026-12-23；用户签）：两条技能的 A 族语义锚。
    # 【奇策】**有代价**（全部手牌换一张普通锦囊）；牌名 / 目标的选择在后续询问里，
    # 这里只回答"这条技能值不值得发动" ⇒ 常量略高于放弃、不读任何字段。
    "hero.xunyou.qice": (
        _constant(1.2),
        "出牌阶段限一次：把**全部手牌**当一张普通锦囊使用（代价 = 全部手牌；"
        "牌名与目标由后续询问选择）——有真实代价，保守给略高于放弃；"
        "`_constant` 不读任何字段（牌名 / 目标分数在步骤面另算）",
    ),
    # 【智愚】**没有直接牌 / 体力代价**：受伤后摸一张并展示全部手牌；同色时伤害来源
    # 再弃一张。摸牌是确定收益；展示会暴露手牌信息，故不按"无代价摸一"的 2.5 给满。
    "hero.xunyou.zhiyu": (
        _constant(2.0),
        "当你受到伤害后：摸一张并展示所有手牌；颜色均相同时伤害来源弃置一张手牌。"
        "无直接牌 / 体力代价；摸一确定获益，展示手牌是轻微信息成本，"
        "`_constant` 不读任何字段（手牌颜色在询问面之外）",
    ),
    # 兵势篇-节包·势桓阶（2026-12-23；用户签）：三条技能的 A 族语义锚。
    # 【共谋】没有直接牌 / 体力代价，交换手牌后可获得本回合的☆奇策（目标获得看破）；换牌
    # 质量取决于局面，常量给"略高于放弃"。目标座位的语义（`_HOSTILE_SEAT_STEPS`）另算。
    "hero.shi_huanjie.gongmou": (
        _constant(1.8),
        "准备阶段：与一名其他角色交换全部手牌，然后自己获得 ☆【奇策】、其获得【看破】"
        "直至本回合结束——没有直接牌 / 体力代价，奇策通常换到一张额外普通锦囊；"
        "换手牌本身可能赚也可能亏，保守给正；`_constant` 不读任何字段",
    ),
    # 【正朔】是限定技：全员弃光手牌 → 系统洗牌 → 各摸四张。它既清空对手的手牌，也重置自己，
    # 收益随局面变号；整局限一次的技能按下手胜率通常值得，常量给正。
    "hero.shi_huanjie.zhengshuo": (
        _constant(2.0),
        "限定技、出牌阶段：所有角色弃置所有手牌 → 系统洗牌 → 各摸四张。"
        "全桌手牌重置、弃牌堆并回牌堆后重发；收益随当前手牌质量变号，"
        "但限定技仅有局内一次，`_constant` 给正、不读任何字段",
    ),
    # ☆【奇策】与荀攸共用整段实现（单独 id）；发动价值完全相同。
    "hero.shi_huanjie.qice": (
        _constant(1.2),
        "出牌阶段限一次（本回合经由【共谋】获得）：把全部手牌当一张普通锦囊使用。"
        "与 `hero.xunyou.qice` 同一份实现与同一种代价，故取同一常量；"
        "`_constant` 不读任何字段（牌名 / 目标分数在步骤面另算）",
    ),
}
"""技能 id → ``(打分函数, 默认策略说明)``（`map.md` R4-Q6 的统一签名）。

**英雄侧只装非锁定武将技能**：锁定技没有 ``SKILL_ACTIVATION`` 询问（派发器直接跑），
故不要求条目。**装备侧**装那 5 条会问"是否发动"的非锁定装备技（雌雄 / 青龙 / 贯石 /
麒麟 / 寒冰）；【八卦阵】/【丈八蛇矛】/【方天画戟】没有"是否发动"询问（候选注入 /
修饰器），故仍走缺省保守 ``Pass``。三向同步断言住 ``tests/test_heuristic_ai.py``：
① 启用的非锁定武将技都在；② 那 5 条会问"是否发动"的非锁定装备技都在；③ 表里每个 id
都在数据文件里（武将技 ∪ 装备技）。加武将 / 装备忘了教 AI 会立刻判红。

**说明（第二列）必须写清两件事**（票 22，spec §6.5）：这条技能的发动**有没有代价**
（翻面 / 弃牌 / 扣光手牌 / 限定次数…）与打分器**读了哪些字段**（``view`` 的哪一项、
``action.picks`` 之类）。71 条常量条目的逐行盘点在 spec 附录 A——保持常量也是**裁定过的**
结果（"免费 / 无条件"），不是没看。
"""


# ---------------------------------------------------------------------------
# 参与者
# ---------------------------------------------------------------------------


def _doudizhu_corrections(
    query: Query, actions: Sequence[Action]
) -> list[float] | None:
    """**斗地主修正表**给出的候选修正分（`ai-v18` 票 01 / spec §2.2 / ADR-047）；``None`` = 零修正。

    三条闸门按代价从低到高，任意一条挡住就``None``：

    1. 不是斗地主变体（``query.view.variant``）⇒ 不产出（身份局 / 普通 PvE 一个字节不动）；
    2. 修正表**空 / 全零**（``weight_policy.has_correction()``）⇒ 不算特征（v16 原路径）；
    3. 三组开关全关 / 身份看不见 / 全部候选都算不出非零修正 ⇒ 仍按零修正走。

    候选分 = **v16 原分 + 共用修正 + 身份修正**（:func:`features.doudizhu_correction`）。
    权重一律经**本模块的 ``weight_policy``**（版本局部代理）读，并把它**显式传给**
    ``features.doudizhu_correction`` —— 不传就读主树那张表（2026-12-19 验收：冻结版本拿不到
    自己的 ``DOUDIZHU_ROWS``，P0）。旧版本的 ``weights_data.py`` 没有这张表 ⇒
    ``has_correction() -> False`` ⇒ 老版本逐字节不变。
    """
    if query.view.variant != features.DOUDIZHU_VARIANT:
        return None
    if not weight_policy.has_correction():
        return None
    corrections = [
        features.doudizhu_correction(query, action, weight_policy=weight_policy)
        for action in actions
    ]
    if not any(corrections):
        return None
    return corrections


def _candidates(query: Query) -> list[Action]:
    """这一问的**应答候选集**：``legal_actions`` + AI 自拼的那些复合候选。

    三处增量（与 ``respond`` 历史写法逐字一致，不改任何候选）：

    - **预发动 / 转化清单**（W4-4 / W4-fix-2）：复合动作不在 ``legal_actions`` 里，AI 按清单
      自己填；同一个技能若也给了骨架候选（未删的被动入口），用填好的那份**替换**它；
    - **借刀两层清单**（W5-02b）：AI 读 ``card_preactivations`` 自己填 A / Bn；
    - **不枚举档多选**（yijiang-2014-round2 票 21）：候选只有一条骨架 ⇒ 用
      ``_assembled_option_set`` 拼出来的那一条**取代**它（「至多」的 ``Pass`` 照旧参评）。

    抽出来是为了让**验收脚本读同一份候选集**（零 rollout 门）：只数 ``legal_actions`` 会漏掉
    飞扬这类**复合发动动作**（2026-12-19 验收点名）。
    """
    actions: list[Action] = list(query.legal_actions)
    composites = _preactivation_candidates(query)
    if composites:
        filled = {action.skill_id for action in composites}
        actions = [
            action
            for action in actions
            if not (isinstance(action, ActivateSkill) and action.skill_id in filled)
        ]
        actions.extend(composites)
    actions.extend(_card_preactivation_candidates(query))
    if getattr(query, "structural", False) and isinstance(query, SelectOptionsQuery):
        assembled = _assembled_option_set(query)
        actions = [
            action for action in actions if not isinstance(action, SelectOptions)
        ]
        actions.append(assembled)
    return actions


class HeuristicPlayer:
    """规则启发式参与者：打分取最高，平分由 ``"ai"`` 子流打破（票 13 §结构）。

    随机面只走调用方交进来的 :class:`~sgs.effects.Randomness`（唯一随机源的 ``ai``
    子流），故同种子逐字节可复现、跨 ``PYTHONHASHSEED`` 稳定，且**不另造随机源**。
    """

    def __init__(self, rng: Randomness) -> None:
        self._rng = rng

    def respond(self, query: Query) -> Action:
        actions = _candidates(query)
        if not actions:
            raise ValueError(f"{query.kind} 询问没有候选行动，参与者无法应答")
        scorer = _SCORERS[QueryKind(query.kind)]
        if weight_policy.has_fitted_b():
            # 桶化（`ai-train` 票 08a）：每个询问算**一次** token（桶是询问级属性），桶表才
            # 算——空表 / ai-v14 及更早的冻结表不调 bucket、不多分配，读法与旧版逐字节相同。
            token = features.bucket(query) if weight_policy.has_bucketed_b() else None
            scores = [
                _weighted_candidate_score(scorer, query, action, token)
                for action in actions
            ]
        else:
            scores = [scorer(query, action) for action in actions]
        corrections = _doudizhu_corrections(query, actions)
        if corrections is not None:
            # 修正分**只加在**已有分数上（候选分 = v16 原分 + 共用修正 + 身份修正）；
            # 零修正那条路整段跳过 ⇒ 分数与抽签流逐 float 等于 v16（spec §2.2）。
            scores = [
                score + correction
                for score, correction in zip(scores, corrections, strict=True)
            ]
        best = max(scores)
        winners = [action for score, action in zip(scores, actions) if score == best]
        return winners[self._rng.randbelow(len(winners))]

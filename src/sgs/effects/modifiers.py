"""修饰器管道的**词汇与派发**（票 07 §1–§3；施工票 29 落其静态面）。

本模块住 ``effects`` 层（`开发文档/01` §5「模块划分」：``effects`` 只依赖 ``state``），因为六个挂点
都由 :mod:`sgs.effects.actions` 的规则函数直接读（次数 / 目标池 / 目标数 / 距离 / 有效性 / 候选）。
技能**定义**（``SkillDef`` / ``Hook`` / ``CATALOG``）仍住 ``skills/``——``skills`` 依赖
``effects``，方向因此保持"上层依赖下层、反向不依赖"。

**链式管道**（票 07 §3）：``current`` 从默认值起，按调用方按
``(priority_class, skill_id, owner)`` 排好的顺序逐条交给命中的回调。选链式而非覆盖函数，
是因为 M2 真有两处多来源合成——**距离**（目标 +1 坐骑、自身 −1 坐骑，属不同角色）与
**青釭剑 × 仁王盾**（顺序与可抑制，票 30）。

"谁持有哪一份"由 :func:`sgs.skills.resolve_instances` 解析（M2 = 装备区 ∪ 虚拟授予，
M3 起再加**武将牌**）；本模块只在
**函数体内**延迟导入它——与 ``data/loader.py`` 调 ``effects`` / ``skills`` 同姿态：
模块级不建立反向依赖，运行期调用发生在两个模块都已加载之后。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum
from typing import Any, TypeAlias

from sgs.state import CardRef, GameState, RespondMode

from .behaviors import DamageNature

__all__ = [
    "CandidateScope",
    "CarrierKind",
    "Modifier",
    "ModifierContext",
    "ModifierPoint",
    "ModifierRole",
    "PriorityClass",
    "WINE_DAMAGE_BONUS",
    "activation_tier_of",
    "apply_modifiers",
    "damage_amount",
    "damage_base_amount",
    "priority_class_of",
    "recover_amount",
    "response_count",
]


class CandidateScope(str, Enum):
    """一次 ``CANDIDATES`` 派发发生在哪种"需要牌"语境（票 30）。

    ``CARD`` = 逐张牌的常规候选（M1 姿态、``ctx.card`` 非空）；``PLAY`` / ``DODGE`` /
    ``RESPOND`` / ``PEACH`` / ``NULLIFY`` = 整段候选期的**通用追加**（虚拟牌不绑实体手牌）。
    用枚举而不是裸字符串：写入端（``effects/actions.py``）与读取端（``skills/catalog.py``）
    共享同一个闭集，新增语境只改这一处。

    四类"需要牌"语境的差别只在**窗口要什么**：``PLAY`` 是出牌阶段（任意牌）、``DODGE`` 是
    【杀】的【闪】窗口、``RESPOND`` 是打出 / 使用的响应窗口（``respond_required`` 说牌名）、
    ``PEACH`` 是濒死求【桃】、``NULLIFY`` 是无懈的收集式窗口。**提供者**（【蛊惑】）按它
    收窄声明范围；``PEACH`` / ``NULLIFY`` 是票 03 的加法（那两扇窗口此前根本没有
    ``CANDIDATES`` 派发）。
    """

    CARD = "CARD"
    PLAY = "PLAY"
    DODGE = "DODGE"
    RESPOND = "RESPOND"
    PEACH = "PEACH"
    NULLIFY = "NULLIFY"


class CarrierKind(str, Enum):
    """技能实例的**载体**（票 07 §1 的"派发时先解析谁持有哪一份"）。

    M2 只有装备区；M3 加 **``HERO``**（武将牌，票 01）。``IDENTITY`` 按 `03` §4「技能描述模型」的冻结面
    是"只许增"的下一个加法，M3 **不落载体**——主公技的载体是**武将牌**、不是身份牌。

    ``MARKER``（lei-shenganning 票 94 的接线 + 01 票的首个载体）= **标记自身的效果定义**：
    它不是任何角色"拥有"的技能，而是 ``Marker.effect`` 指向的那条效果声明；实例由
    :func:`~sgs.skills.resolve_instances` 按 ``Player.markers`` 产出（``SkillSourceKind.MARKER``），
    ``owner`` = 标记**持有者**。故它既不在武将面上、也不在装备区里，``carrier`` 单列一档
    （否则"武将技能 = 数据表技能清单"这条不变量会被一条不是技能的条目撑破）。

    ``CARD_TAG``（feng-yujin 票 03）= **牌标签自身效果**（``CardTagSpec.effect`` 指向的那条
    效果声明）：同样不是任何角色"拥有"的技能，实例由 ``resolve_instances`` 按
    ``GameState.card_tags`` 产出（``SkillSourceKind.CARD_TAG``）。与 ``MARKER`` 同一姿态单列
    一档——它的"宿主"是**牌**，可能在任何区（含共享区），故连座位都不固定。

    ``RELIC``（M7 票 26）= **遗物**：实例由 ``resolve_instances`` 读 ``Player.relics`` 产出
    （``SkillSourceKind.RELIC``）。遗物住独立遗物栏、**不算武将牌上的技能**，故与
    ``MARKER`` / ``CARD_TAG`` 同一姿态单列一档——它既不在武将面上、也不在装备区里；
    它真正被"谁拥有"是座位级事实（``Player.relics``），不是武将牌上的技能清单。
    这一档同时是价值表语义门的判据名（``sgs.data.values._RELIC_CARRIER`` 按名字比）。

    ``REALM``（mo-realm 票 02）= **魔境效果**：``Player.realm_id`` 指向的那条效果声明（魔境
    状态与生命周期归引擎，见 :meth:`~sgs.engine.Engine.enter_realm` /
    :meth:`~sgs.engine.Engine.leave_realm`）。实例由 :func:`~sgs.skills.resolve_instances`
    读**引擎魔境状态**产出（``SkillSourceKind.REALM``），``owner`` = 该魔境的**拥有者**。
    它与 ``MARKER`` / ``CARD_TAG`` / ``RELIC`` 同一姿态单列一档——魔境效果不是任何武将牌上
    的技能（今天两条：``hero.mo_guanyu.zhelie`` 鸷烈境 / ``hero.mo_caozhi.yousijing``
    幽思境），故不进武将面、也不进装备区。

    ``NPC``（M7 票 27）= **只授敌方座位的技能**：四条 ``npc.*`` 是敌人模板的"武将牌技能"
    （模板 ``initial_skills`` / ``random{pool,count}`` 经 ``PveConfig.grants`` 写进 enemy 座位
    的 ``Player.granted_skills``，``SkillSourceKind.GRANTED``）。它**不属于任何武将牌、也不
    属于玩家成长面**，故与 ``MARKER`` / ``CARD_TAG`` / ``RELIC`` 同一姿态单列一档。这一档是
    两处机械判据的锚，两处都经同一个派生函数 :func:`~sgs.skills.catalog.npc_skill_ids` 读它：
    学习池的**入口排除**（``sgs.data.values.learning_pool``）与 ``PveConfig.grants`` 的
    **座位角色门**（``sgs.data.rule_config``）。

    ``MODE``（doudizhu 票 06 / spec §2.5，Q19）= **模式规则技能，不在任何武将牌上**：
    某条模式的专属规则技能（今天两条：斗地主地主的 ``mode.doudizhu.feiyang`` /
    ``mode.doudizhu.bahu``，票 07）。它**不属于任何武将牌、也不属于玩家成长面**——住
    ``Player.global_skills``（``SkillSourceKind.GLOBAL``，由 ``PveConfig.grants`` 的
    ``kind="global"`` 在开局写进座位），故与 ``MARKER`` / ``CARD_TAG`` / ``RELIC`` /
    ``REALM`` 同一姿态单列一档：不进武将技能面、也不进装备区。
    两张档位表都**归武将档**（见 :data:`_CARRIER_PRIORITY` / :data:`_CARRIER_ACTIVATION_TIER`
    里 MODE 那一行）：模式规则技能与同座位的武将技能落同一张面、顺序归玩家。
    """

    EQUIPMENT = "EQUIPMENT"
    HERO = "HERO"
    MARKER = "MARKER"
    CARD_TAG = "CARD_TAG"
    RELIC = "RELIC"
    NPC = "NPC"
    REALM = "REALM"
    MODE = "MODE"


class PriorityClass(IntEnum):
    """修饰器链的**优先级档**：武将 > 装备 > 使用牌（`02` §3.5(3) / 票 07 §6）。

    值序即**修饰器管道序**（越小越先；这条管道走 ``resolve_instances`` 的解析序，与票 05 的
    派发链序是两条链），故"武将档先于装备档"由排序直接表达，不靠特判。M2 的载体
    只有装备档，另两档是优先级档定义的一部分（票 29 的清单明列三档）。

    **本枚举给的是"修饰器链 / 解析序"那一档**（载体派生，见 :func:`priority_class_of`）。
    同一时机**激活结算**读的是另一张表（:func:`activation_tier_of`，mo-realm 票 01 的
    用户 2026-12-15 裁定 Q6 / Q7）：**标记 / 牌标签 / 遗物 / 引擎（REALM）与武将技能持平**，
    故 ``MARKER`` / ``CARD_TAG`` / ``RELIC`` 这三值**只**在修饰器链上有意义（"最后叠加"，
    见下面各值的说明），不再决定同时机排队的那一档。
    """

    HERO = 0
    EQUIPMENT = 1
    CARD_USE = 2
    MARKER = 3
    CARD_TAG = 4
    """**标记自身效果**（`CarrierKind.MARKER`，lei-shenganning 票 01）。排在"使用牌"之后：
    标记的加成本来就最后叠加。``MARKER`` 这一值因此是**修饰器链 / 解析序**上的一档。

    **同时机激活结算不读它**（mo-realm 票 01，用户 2026-12-15 裁定 Q6 / Q7）：标记与武将
    技能持平，落同一张面、顺序归玩家，见 :func:`activation_tier_of`。原先"标记自成一张面、
    要与武将技同面得显式 `dispatch_tier=HERO` 覆盖"的口径随之作废，那几处显式声明的
    `dispatch_tier` 也已清掉（`.scratch/mo-realm` 票 06，同日清理裁定）。

    **不为它复用 `CARD_USE`**：那一档的语义是"真牌 / 转化牌候选"（`effects/actions.py` 的
    `need_card_tier`），标记效果不是任何牌候选——借来用会让两处读者各自猜它的意思。

    ``CARD_TAG``（``CarrierKind.CARD_TAG``，feng-yujin 票 03）排在最后：与 ``MARKER`` 同一
    理由（不是牌候选），只是宿主从"座位"换成"牌"。激活档同样与武将持平（Q6 追加）。
    """

    RELIC = 5
    """**遗物**（``CarrierKind.RELIC``，M7 票 26）：排在 ``CARD_TAG`` 之后，是**最后**一档。

    理由与 ``MARKER`` / ``CARD_TAG`` 同一族：遗物住独立遗物栏、**不算武将牌上的技能**，
    加成本来就最后叠加；而六条遗物只有加法（摸牌 / 手牌上限 / 加伤 / 回复）与减法
    （距离），与别的档交换次序不改变结果。唯一需要次序的地方是 ``HAND_LIMIT_REPLACE``：
    遗物排在武将档之后 ⇒ 与界【英姿】②「手牌上限 = 体力上限」同时在场时，遗物的 +2
    加在**替换之后**（不会被替换式吃掉）。激活档与武将持平（Q6 追加；`relic.extra_start_hand`
    因此在 `GAME_START` 与武将技能同面，用户接受）。
    """


WINE_DAMAGE_BONUS = 1
"""【酒】的加伤值（spec §5.1 酒）：出牌阶段使用后，本回合**下一张【杀】**的来源侧 +1。"""


_CARRIER_PRIORITY: dict[CarrierKind, PriorityClass] = {
    CarrierKind.EQUIPMENT: PriorityClass.EQUIPMENT,
    CarrierKind.HERO: PriorityClass.HERO,
    CarrierKind.MARKER: PriorityClass.MARKER,
    CarrierKind.CARD_TAG: PriorityClass.CARD_TAG,
    CarrierKind.RELIC: PriorityClass.RELIC,
    # M7 票 27：NPC 技能**复用武将档**——它们是敌人的"自己那套技能"（模板技能与武将牌技能
    # 在敌方座位上是同一件事），行为上不该与武将技分先后。载体只标记"不属于玩家成长面"，
    # 不是一条新的排序档；单开一档会让"敌人的两条锁定段"莫名分进两个子队列。
    CarrierKind.NPC: PriorityClass.HERO,
    # mo-realm 票 02：魔境效果**复用武将档**——它是挂在拥有者座位上的引擎效果（魔境状态住在
    # `Player.realm_id`），不是一条新的排序档；修饰器链 / 解析序与武将技能同面。
    CarrierKind.REALM: PriorityClass.HERO,
    # doudizhu 票 06：模式规则技能（`MODE`）**复用武将档**——它是挂在座位上的模式规则效果
    # （实例住 `Player.global_skills`），与 NPC / REALM 同一姿态：载体只标记"不在武将牌上"，
    # 不是一条新的排序档；修饰器链 / 解析序与武将技能同面。
    CarrierKind.MODE: PriorityClass.HERO,
}


def priority_class_of(carrier: CarrierKind) -> PriorityClass:
    """载体 → 优先级档（由 :data:`_CARRIER_PRIORITY` 派生，不另存冗余字段）。"""
    return _CARRIER_PRIORITY[carrier]


_CARRIER_ACTIVATION_TIER: dict[CarrierKind, PriorityClass] = {
    CarrierKind.EQUIPMENT: PriorityClass.EQUIPMENT,
    CarrierKind.HERO: PriorityClass.HERO,
    # mo-realm 票 01（用户 2026-12-15 裁定 Q6）：**标记 / 牌标签 / 遗物与武将技能持平**——
    # 它们在同一时机与武将技落同一张面、顺序归玩家（§4.16 的"同一角色内部按
    # 武将技能 > 装备技能 > 使用牌"这条两级顺序里，它们与武将技能同档）。
    # 这一档**只**作用于同一时机的激活结算（`SkillDef.activation_tier`）；
    # `priority_class`（修饰器管道序 / 解析序）仍按 :data:`_CARRIER_PRIORITY` 派生。
    CarrierKind.MARKER: PriorityClass.HERO,
    CarrierKind.CARD_TAG: PriorityClass.HERO,
    CarrierKind.RELIC: PriorityClass.HERO,
    # NPC 与优先级档同一姿态：敌人的"自己那套技能"就是武将档。
    CarrierKind.NPC: PriorityClass.HERO,
    # mo-realm 票 02：**魔境效果（REALM）落武将档**（Q3 / Q4；01 已把映射结构留好）——
    # 魔境的回合末收益与鸷烈境②③因此与同座位的武将技能落同一张面、顺序归玩家。
    CarrierKind.REALM: PriorityClass.HERO,
    # doudizhu 票 06：**模式规则技能（MODE）落武将档**（Q19）——飞扬 / 跋扈与同座位的武将
    # 技能落同一张面、顺序归玩家；"不在任何武将牌上"由载体单列一档表达，不另开排序档。
    CarrierKind.MODE: PriorityClass.HERO,
}


def activation_tier_of(carrier: CarrierKind) -> PriorityClass:
    """载体 → **同一时机激活结算**的档（由 :data:`_CARRIER_ACTIVATION_TIER` 派生）。

    与 :func:`priority_class_of` **不是同一条**：那条给修饰器链 / 解析序的档（载体派生、
    加成本来"最后叠加"），这条给同时机排队的那一档（mo-realm 票 01 裁定 Q7 / Q19：
    只有激活档合并，修饰器链序与需要牌档位一字不动）。

    今天的读法 = **武将 = 标记 = 牌标签 = 遗物（含将来的引擎载体 `REALM`）> 装备 > 使用牌**
    ——"使用牌"档没有载体（真牌 / 转化牌候选走 :func:`~sgs.effects.need_card_tier`，那条是
    需要牌窗口的档、不是这条）。缺键是编程错误（新载体要么在这里登记、要么走显式
    `dispatch_tier`），**不 fail-open**。

    新载体的登记点就在这张表（mo-realm 票 02 的 `CarrierKind.REALM` 落同一档）：加成员时
    三处一起加——本表、`_CARRIER_PRIORITY`、`resolve_instances`。**唯一已知的例外**是
    doudizhu 票 06 的 `CarrierKind.MODE`：第三处不需要新分支——它的实例由已有的
    ``Player.global_skills`` 那一路产出（`SkillSourceKind.GLOBAL`），故只在两张表各加一行
    （`resolve_instances` 的载体并集早已读那一格）。
    """
    return _CARRIER_ACTIVATION_TIER[carrier]


class ModifierPoint(str, Enum):
    """修饰器的**挂点**（票 07 §3）；M3 只许增。

    - ``COUNT_LIMIT``：本回合使用次数上限（诸葛连弩 / 【咆哮】）；
    - ``COUNT_EXEMPT``：**这一次使用**按**目标集合**豁免次数上限（lei-batch 票 04：雄乱
      「你对其使用牌无次数限制」）。``current`` 从 ``False`` 起，回调把"这一次使用不受
      上限约束"写成 ``True``；只在调用方给出目标维度（``check_count(..., targets=...)``）
      时派发，空链恒 ``False``。它与 ``COUNT_LIMIT`` 分开而不是挤进同一条链：次数上限是
      **这张牌**的属性（"本回合还能用几次"），而按目标豁免是**这一次使用对谁**的属性——
      两者在候选生成期的先后也不一样（``_play_phase`` 先用 ``COUNT_LIMIT`` 判超额，再用
      本挂点把目标池收窄）；
    - ``DISTANCE_LIMIT``：本牌**额定距离上限**（M6 票 02 的加法；【奇才】把锦囊的
      ``TargetRule.max_distance`` 豁免成"无上限"）。``current`` 从 ``max_distance`` 起，
      返回 ``None`` ⇒ 这次使用的距离条件整体豁免。只在 ``max_distance is not None`` 的牌上
      派发——【杀】的"距离 ≤ 攻击范围"是另一条判据（``needs_distance``），不在本挂点，
      故【奇才】不会顺带放宽【杀】；
    - ``HAND_LIMIT_REPLACE``：**手牌上限的替换式**（M6 票 08 的加法，spec D11 的
      "上限修正链"第二段）。``current`` 从**当前体力值**（下限 0）起，回调返回替换后的
      上限——界周瑜【英姿】② 的「手牌上限 = 体力上限」与袁绍移动版【血裔】的「查询期
      持续加 2×其他存活群势力角色数」是仅有的两个消费者（huo-mobile-batch 票 03 / 08
      读法 A：**持续加式可以挂在替换链上**，回调在 ``current`` 上加）。**一次性**加式
      **不**走本挂点：它是 D9 的一次性效果，住 ``Player.hand_limit_bonus``、查询期由
      :func:`~sgs.effects.hand_limit` 在替换链之后再加，故「来源技能失去 / 失效后
      替换式立刻消失、已落的一次性增量不撤回」是结构事实，不靠回调自己判；
    - ``TARGET_RANGE_EXEMPT``：本次使用**可以无视距离 / 攻击范围**的座位集（票 03 的加法；
      【雄乱】【天义】【决堰】【诈降】【烈弓】、界【武圣】②、【武神】②）。``current`` 从
      **空元组**起，回调**追加**被豁免的座位（语义 = 集合，重复无意义），**只许加**。
      求值点在 :func:`~sgs.effects.check_targets` 的 ②「距离与攻击范围」，**在 ③④⑤ 之前**：
      被豁免的座位只是**跳过距离那两条判据**，随后照常走延时 / 封印规则、附加谓词
      ``TARGET_FILTERS`` 与 ``TARGET_POOL`` 链 ⇒ 它**不可能**让任何被 ③④⑤ 判非法的座位
      复活，也**不能**产出池成员（池成员仍由 ② 的座位环产出）。与 ``DISTANCE_LIMIT`` 的
      分工：那一条改**这张牌的额定距离上限**（对本牌所有目标同一个值），本挂点改**这一次
      使用对谁**不查距离（逐座位、且**同时**覆盖攻击范围与额定距离两条轴——【决堰】的
      「使用牌无距离限制」因此只需一条回调）；
    - ``TARGET_POOL``：目标池的**合法性增删**（方天画戟的"额外目标合法性同标准"空操作；
      空城 / 谦逊 / 帷幕的剔除）。票 03 起它**不再是**"放宽距离"的落点——那是
      ``TARGET_RANGE_EXEMPT``；回调**不许**新增池成员，除非能证明该成员已通过 ③④
      （今天没有这种消费者，将来"可以对别人使用自用牌"一类需求要先按本句证明，或另立挂点
      在 ④ 之后重跑 ③④）；
    - ``TARGET_COUNT``：本牌**最大目标数**（方天画戟 +2；只对 ``TargetCount.RATED``
      的牌查链，见下）；
    - ``DISTANCE``：座位距离（六坐骑：客体 +1 / 主体 −1）；
    - ``DISTANCE_OVERRIDE``：**覆盖距离的最终值**（sp1-fuwan-dingfeng 票 04 的加法；首个载体 =
      丁奉【奋迅】「令你本回合计算与一名其他角色的距离**视为1**」）。与 ``DISTANCE`` 的加式
      折叠**分两条链**：``current`` 从 ``None`` 起，回调不认领就原样返回 ``None``、认领就返回
      该值；:func:`~sgs.effects.distance` 在加式链**之后**读它——非 ``None`` 就**取代**加式链
      的结果（随后仍统一下限夹到 1，自身恒 0）。空链恒 ``None`` ⇒ 既有局面逐字节不变。
      为什么不能挤进 ``DISTANCE``：那条链按解析序 `(priority_class, skill_id, owner)` 折叠，
      武将档（0）排在**坐骑档（装备 1）之前**——武将回调把值改成 1 之后，坐骑还会在 1 上加 +1，
      "视为"就失效了；
    - ``EFFECTIVENESS``：第 2 层"无效"（仁王盾）；
    - ``FORBIDDEN``：L3.1"这张牌不能按原用途使用 / 打出"（票 05；神关羽【武神】①）。
      ``current`` 从 ``False`` 起，回调把"这一张此刻必须被禁"写成 ``True``；空链恒
      ``False``，故既有技能零变化。它只覆盖"使用 / 打出"——弃置、重铸、技能成本、
      他人把牌置入装备区都不经过这个挂点；
    - ``CANDIDATES``：候选行动的追加（丈八蛇矛 / 八卦阵的候选注入）；
    - ``RESPONSE_COUNT``：本次响应窗口**需要几张**（缺省 1；票 08 的 M3 加法）；
    - ``RECOVER_AMOUNT``：本次回复**回复几点**（缺省 1；票 09 的 M3 加法，【救援】）；
    - ``DRAW_COUNT``：**摸牌阶段的额定张数**（M7 票 10 的加法）。``current`` 从
      :data:`sgs.engine.DRAW_COUNT`（或阶段体改写后的值）起，回调返回新的张数。它是
      **座位常驻项**的落点：「每回合摸牌 +1」这类遗物与 ``PveSeat.draw_bonus`` 走同一条链
      （见 ``skills/catalog.py`` 的 ``_SEAT_PERSISTENT_MODIFIERS``）；唯一读点是
      ``Engine._phase_draw``，故没有消费者的局（本期除座位表外没有）加入前的记录流逐字节不变；
    - ``DAMAGE_BASE_AMOUNT``：本次伤害的**伤害值基数**（来源侧；yijiang-2011-xusheng-chunhua
      票 90 的加法）。``current`` 从**牌面基数 + 使用级加伤**（【酒】的 ``deal_bonus``）起，
      回调返回新的基数。它是"基础伤害值 +N"那一档的落点——【凤魄】② 的「此牌的**基础伤害
      值** +X」、界【烈弓】②、界【裸衣】、界【义绝】、界【咆哮】②（用户的 2026-11-20 口径
      把【裸衣】/【烈弓】这一类"直接增加卡牌数值"的算进基数，见 :func:`damage_base_amount`）；
    - ``DAMAGE_DEAL_AMOUNT`` / ``DAMAGE_TAKE_AMOUNT``：本次伤害的**来源侧 / 目标侧**数值
      （M5-03 的加法；【古锭刀】与【藤甲】/【白银狮子】的落点）。来源侧这一档收的是
      「**造成伤害时**，此伤害 +N」——它排在 ``DAMAGE_BASE_AMOUNT`` 之后（票 90 把两个语义
      拆开的原因：`伤害值基数` 只到基数那一档为止，见下）；
    - ``DAMAGE_CAP``：本次伤害的**目标侧上限**（M5-05a 的加法；【白银狮子】"最多 1 点"）。
      它**排在** ``DAMAGE_TAKE_AMOUNT`` 之后（见 :func:`damage_amount`）：先让所有加法落地，
      再封顶——把 cap 写进来源侧链会让"加一点"永远先于"最多一点"，次序就反了。

    ``TARGET_COUNT`` 的语义（W7-01）：查询期修正"本牌**最大**目标数"，``current`` 从
    **额定目标数**起（``TargetRule.rated_targets``；【借刀杀人】的被迫使用窗口 base = 1，
    不是池大小），回调返回新的最大值（方天 = ``current + 2``，未来天义 = ``current + 1``
    ——可叠加）；**修饰器管道序**仍是 ``(priority_class, skill_id, owner)``。**只对
    ``TargetCount.RATED`` 的牌生效**：``ALL_ALIVE`` / ``ALL_ALIVE_WITH_SELF``（南蛮 /
    万箭 / 桃园 / 五谷）的目标数由候选池决定，查链会造出**非法子集**，故读者
    （``_play_phase`` / ``_respond`` 的 USE 趟 / ``virtual_card_use``）只在 RATED 档派发。

    ``TARGET_SET_FILTER``（yijiang-2014-wuyi-caozhen 票 05）：**组合级**目标资格——一次使用的
    **整组目标**在枚举期逐组过一遍链，``current`` 从 ``True`` 起、回调**只许收窄**（返回假 =
    这一组不合法）；``ctx.use_targets`` = 这一组本身（有序元组）。它服务的是"同一个组合里
    **基础目标**与**额外目标**的资格不同"这一类需求（首个消费者 = 界吴懿移动版【奔袭】②
    「额外指定至多 X 名**你计算与其距离为 1** 的角色」）。与另外三个碰目标的挂点分工：
    ``TARGET_COUNT`` 改**数目**、``TARGET_POOL`` 改**池成员**、``TARGET_RANGE_EXEMPT`` 放宽
    **距离**，只有本挂点能表达"整组合法吗"。求值点 = :func:`sgs.effects.filter_target_sets`
    （``target_combos`` 之后、``CANDIDATES`` 之前的那一处）；**没有注册本挂点的修饰器时
    入参原样返回**，故既有四个多目标载体（方天 / 天义 / 雄乱 / 决堰）的候选逐字节不变。

    **伤害数值为什么分成两个挂点**（M5-03）：连环传导的合同要求"来源侧加伤只算一次、
    传导目标只再吃自己的受到伤害修正"（spec §5.1.1 第 6 条）。两个挂点把这条读法变成
    **结构事实**：:func:`damage_amount` 只在 ``chain=False`` 的源头伤害帧上派发
    ``DAMAGE_DEAL_AMOUNT``，而 ``DAMAGE_TAKE_AMOUNT`` 每一帧都派发——传导帧因此不可能
    重算来源侧加成，不需要任何回调自己判"这次是不是传导"。

    **来源侧为什么又拆成两档**（yijiang-2011-xusheng-chunhua 票 90）：规则 §4.14 的
    时机 0) 说的是"本该受到伤害的角色改为失去**等同于伤害值基数**的体力"（【绝情】），
    而来源侧的加伤在牌面上分两种写法：
    "**基础伤害值** +N"（【凤魄】②/界【烈弓】②/界【裸衣】）算进基数，
    "**造成伤害时**，此伤害 +N"（【古锭刀】/界徐盛【破军】②）不算。两档都在
    ``chain=False`` 的源头帧上派发，故传导侧的合同一字不变；**两档的加数可交换**，
    既有技能（只读最终值）的总和因此逐字节不变——这一拆只为让
    :func:`damage_base_amount` 能单独取"基数"。

    **两个"写前否决"挂点**（bug-batch-2026q5 票 00；首个载体 = 陆抗【谦节】）：

    - ``CHAIN_PREVENT``：**横置写入前**问一次"这一次该不该被防止"。``current`` 从
      ``False`` 起，回调返回 ``True`` ⇒ 状态**不写**、``chained_change`` delta **不落**、
      ``STATE_CHAINED`` 事件**不发**。之所以必须做在写前：
      :meth:`sgs.engine.game.Engine.set_chained` 是先写状态、先落 delta、再排队派发，
      事后钩子再写回 ``False`` 会多出一条 ``chained_change``，判定区 / 铁索演出也会闪一次。
      回调把技能 id 写进 ``ctx.flags["chain_prevent"]``，由写入口负责那一次公告
      （墨字 + 语音）。
    - ``PINDIAN_TARGET``：**拼点**的逐座位资格。``current`` 从 ``True`` 起，回调返回假 ⇒
      该座位不是这次拼点的合法目标。派发点在
      :meth:`sgs.engine.game.Engine.rank_compare`（拼点入口唯一），按目标逐个问，故
      "你不能成为其他角色拼点的目标"不需要改四个调用点。空链恒 ``True``，既有拼点技能的
      候选与录像逐字节不变。
    """

    COUNT_LIMIT = "COUNT_LIMIT"
    COUNT_EXEMPT = "COUNT_EXEMPT"
    DISTANCE_LIMIT = "DISTANCE_LIMIT"
    HAND_LIMIT_REPLACE = "HAND_LIMIT_REPLACE"
    TARGET_RANGE_EXEMPT = "TARGET_RANGE_EXEMPT"
    TARGET_POOL = "TARGET_POOL"
    TARGET_COUNT = "TARGET_COUNT"
    TARGET_SET_FILTER = "TARGET_SET_FILTER"
    DISTANCE = "DISTANCE"
    DISTANCE_OVERRIDE = "DISTANCE_OVERRIDE"
    EFFECTIVENESS = "EFFECTIVENESS"
    FORBIDDEN = "FORBIDDEN"
    CANDIDATES = "CANDIDATES"
    RESPONSE_COUNT = "RESPONSE_COUNT"
    RECOVER_AMOUNT = "RECOVER_AMOUNT"
    DRAW_COUNT = "DRAW_COUNT"
    DAMAGE_BASE_AMOUNT = "DAMAGE_BASE_AMOUNT"
    DAMAGE_DEAL_AMOUNT = "DAMAGE_DEAL_AMOUNT"
    DAMAGE_TAKE_AMOUNT = "DAMAGE_TAKE_AMOUNT"
    DAMAGE_CAP = "DAMAGE_CAP"
    CHAIN_PREVENT = "CHAIN_PREVENT"
    PINDIAN_TARGET = "PINDIAN_TARGET"


class ModifierRole(str, Enum):
    """本次查询里**主体 / 客体**的角色标注（票 07 §3 的 ``ctx`` 内容之一）。

    ``ctx`` 必须带得出"主体 / 客体 / 本次扮演的角色"，否则【马术】（主体向）与
    +1 坐骑（客体向）无法在同一 ``DISTANCE`` 挂点上共存。M2 的距离挂点靠
    ``owner == subject / target`` 判定，``role`` 供 M3 的更多挂点使用。
    """

    SUBJECT = "SUBJECT"
    TARGET = "TARGET"


ModifierHandler: TypeAlias = Callable[[GameState, "ModifierContext", Any], Any]
"""修饰器回调：``(state, ctx, current) -> new_value``（普通 Python 回调，条件内联其中）。"""


@dataclass(frozen=True, slots=True)
class ModifierContext:
    """修饰器回调的上下文：**主体 / 客体 / 角色 / 牌**，外加派发期的载荷。

    ``owner`` 由 :func:`apply_modifiers` 在派发时填写——它就是"当前这条修饰器属于谁"，
    回调据此判定本实例是否作用于本次查询（如 +1 坐骑要求 ``owner == target``）。

    ``CANDIDATES`` / ``TARGET_COUNT`` 回调**不读**候选池或额定目标数：候选由调用方按
    已过 ``TARGET_POOL`` 的池生成，``TARGET_COUNT`` 的 ``current`` 已经是额定目标数
    （W7-01 曾把 ``pool`` / ``rated_targets`` 写进本上下文，但没有任何回调读它们；
    W7-03 按"零读者即死字段"删掉，额定数 / 池仍由调用方自己算）。

    票 30 追加四样**派发期载荷**（都由 :func:`apply_modifiers` 或调用点填写）：

    - ``skill_id``：当前这条修饰器属于哪个技能实例——【八卦阵】把候选的"提供者 id"
      写进 ``ActivateSkill``，回调自己得知道它；
    - ``answers_seq``：候选生成时的询问序号，回调造行动要用它（候选构造子必带）；
    - ``providers_used``：本次"需要牌"流程里**已经问过**的提供者 id——"每提供者只问
      一次"据此实现；
    - ``flags``：链**内部**的旁路标志（【青釭剑】置 ``ignore_armor``、【仁王盾】读它）。
      它是同一次查询里的临时便签，不是状态；用可变 ``dict`` 让链上先跑的回调能影响
      后跑的回调（**修饰器管道序** = ``(priority_class, skill_id)``，青釭剑在仁王盾之前）。
    """

    subject: int
    target: int | None = None
    role: ModifierRole = ModifierRole.SUBJECT
    card: CardRef | None = None
    use_targets: tuple[int, ...] | None = None
    """这次**使用**已定下的目标集合：``None`` = **没有目标维度**，``()`` = **有目标维度
    但集合为空**（两者不可折叠）。

    唯一的读者是 :data:`ModifierPoint.COUNT_EXEMPT` 的回调（lei-batch 票 04）：次数上限
    是"这张牌还能用几次"，而「你对其使用牌无次数限制」是按**这一次使用对谁**豁免，
    故目标维度只能由调用方（``check_count(..., targets=...)``）在问"这一次行不行"时给。
    ``check_count`` **不给**目标时它是 ``None``，且该挂点**不派发**——**别**把"未给"读成
    "目标集合为空 ⇒ 豁免"；反过来，拿到 ``()`` 时它是调用方**显式给出**的空集合，回调
    不能把这次派发当成"未给"（要不要因此豁免，是回调自己的牌面口径）。
    """
    owner: int = -1
    skill_id: str = ""
    answers_seq: int = 0
    providers_used: tuple[str, ...] = ()
    scope: CandidateScope = CandidateScope.CARD
    """候选生成发生在哪种"需要牌"语境（见 :class:`CandidateScope`）。

    ``CANDIDATES`` 回调据此分流（【丈八蛇矛】只在出牌 / 需要【杀】的响应里追加，
    【八卦阵】只在需要【闪】的窗口里追加）；``CANDIDATE`` = 逐张牌的常规候选。
    """
    respond_required: str | None = None
    respond_mode: RespondMode | None = None
    respond_targets: tuple[int, ...] = ()
    respond_distance_exempt: bool = False
    """这一次被迫使用**无视距离**（mou-jiangwei 票 02 / F1）：与
    :attr:`~sgs.state.RespondContext.distance_exempt` 同一个事实，转发给转化候选的
    `check_targets` / `forced_use_targets`。缺省 ``False`` ⇒ 既有转化候选逐字节不变。
    """
    respond_count_exempt: bool = False
    """这一次被迫使用**不计入次数上限**（mo-guanyu 票 01 追补「武魔三级追杀」）：与
    :attr:`~sgs.state.RespondContext.count_exempt` 同一个事实，转发给转化候选的
    ``check_count`` 门槛。缺省 ``False`` ⇒ 既有转化候选逐字节不变。
    """
    respond_mandatory: bool = False
    """这一问**必须走成**（mo-guanyu 票 03）：与 :attr:`~sgs.state.RespondContext.mandatory`
    同一个事实，转发给转化候选：自由目标时**不造无目标候选**，按行为表的目标规则摊开真实
    组合。缺省 ``False`` ⇒ 既有转化候选逐字节不变。
    """
    respond_declared: bool = False
    """这扇**收集式**窗口已经收到过一条声明（票 03）：赢家已定，提供者的产物不会进结算。

    读者只有提供者的 ``CANDIDATES`` 回调（【蛊惑】）：它必须在这之后闭嘴——产物是**扣置一张
    手牌**换来的，赢家已定时再发候选就是白扣一张牌。真牌候选不受影响（真牌声明不耗牌）。
    """
    flags: dict[str, Any] = field(default_factory=dict)
    response_suits: tuple[str, ...] | None = None
    """**这一次使用**只许哪些花色的牌响应（feng-guanyu 票 04；缺省 ``None`` = 不限）。

    与 :attr:`~sgs.state.RespondContext.response_suits` 同一个事实：带上它的
    ``CANDIDATES`` 回调（今天的唯一读者 = ``skills.virtual.virtual_candidates``）据此剔除
    产物花色不在白名单里的候选（多源转化 / 纯虚拟牌花色为 ``None`` ⇒ 永远匹配不上）。

    need-card-supply 票 02 起**两个需要牌窗口不再填这个字段**（``effects.actions._dodge`` /
    ``_respond``）：那两条路径要的是**未过滤的供给池**（被拒的转化也要留下画灰行），合法性
    由 ``effects.actions._supply_gate`` 用匹配器统一算。字段因此只剩"直接调用
    ``virtual_candidates`` 的读取方"这一档消费者（其契约由 ``tests/test_response_suits.py``
    钉住）；窗口层的判据不在本字段上。
    """
    nature: DamageNature | None = None
    """本次伤害的**属性**（M5-05a 的加法；``DAMAGE_TAKE_AMOUNT`` / ``DAMAGE_CAP`` 用）。

    【藤甲】的"火焰伤害 +1"按它判火 / 雷 / 普通；属性的真源仍是 DAMAGE 帧的
    ``frame.data["nature"]``（由行为表的 ``PushFrame`` 声明，D2），
    :func:`damage_amount` 只负责把它透传进本次链，**不给 ``CardRef`` 加属性字段**。
    """


@dataclass(frozen=True, slots=True)
class Modifier:
    """一条修饰器：挂点 + 回调（**无 ``conditions`` 字段**，条件内联在回调里）。"""

    point: ModifierPoint
    handler: ModifierHandler


def apply_modifiers(
    point: ModifierPoint, state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """在 ``point`` 挂点上跑**链式管道**：``current`` 逐条交给命中的回调，返回终值。

    **修饰器管道序** = ``resolve_instances`` 的**解析序** ``(priority_class, skill_id,
    owner)``（那条链与"派发链序"是两回事：后者按 §4.16「先逐角色、角色内部再按优先级」
    由 `sgs.skills.catalog._chain_order` 排，只管钩子 / 接缝的询问次序）。``ctx.owner``
    在派发时按当前实例填写，回调据此判定"本实例是否作用于本次查询"。没有命中任何修饰器时
    **原样返回**（故 `basic_53` 的 M1 行为逐字节不变）。
    """
    from sgs.skills import resolve_instances, seat_persistent_modifiers

    value = current
    for instance in resolve_instances(state):
        for modifier in instance.definition.modifiers:
            if modifier.point is point:
                value = modifier.handler(
                    state,
                    replace(ctx, owner=instance.owner, skill_id=instance.skill_id),
                    value,
                )
    # **座位常驻项**（M7 票 10）：与上面那圈技能 / 遗物实例**同一条链**的最后一项。
    # 座位的三档加成是 header 数据（`PveConfig.seats`），没有实例可解析，故它不是一个
    # `resolve_instances` 载体——但派发点、`current` 的传递与回调签名都和实例修饰器一字
    # 不差，故"遗物 +1 与座位 +1"落在同一次链式计算里，不会出现两套加成读取。
    for modifier in seat_persistent_modifiers(point):
        value = modifier.handler(state, ctx, value)
    return value


def response_count(
    state: GameState,
    *,
    source: int,
    card: CardRef | None,
    target: int | None = None,
    role: ModifierRole = ModifierRole.SUBJECT,
) -> int:
    """本次响应窗口**需要几张**（缺省 1，票 08 §要做什么 1–2）。

    "抵消【杀】"与"响应【决斗】"两处数数只读这一处真源（``_dodge_window`` 与
    ``resolve_duel``），故"需连续两张【闪】/【杀】"由一个修饰值表达，引擎里不出现技能名。
    ``ctx.subject`` = **本次使用的来源**（谁用的牌），修饰器回调据此比对自己是不是
    那张牌的使用者；``ctx.card`` = 本次使用的牌（牌名读它）。

    ``target`` 在 `RESPONSE_COUNT` 语境里是**这张牌指定的目标**（整场不变）；``role``
    （票 23 的加法，缺省 ``SUBJECT``）说明**这一问的响应者扮演谁**：``TARGET`` = 响应者就是
    那个指定的目标，``SUBJECT`` = 响应者是牌的使用者。两个事实合起来才能问出"这一问的响应者
    是不是对手"。目前唯一的读者是【无双】②（【决斗】）：牌面把"两张【杀】"加在**吕布的对手**
    身上，而对手可能是使用者、也可能是目标（"成为其他角色【决斗】的目标后"），只比
    ``owner == subject`` 会漏掉反向那一半。
    """
    ctx = ModifierContext(subject=source, target=target, card=card, role=role)
    return apply_modifiers(ModifierPoint.RESPONSE_COUNT, state, ctx, 1)


def responder_role(target: int | None, designated: int | None) -> ModifierRole:
    """本次响应窗口里**响应者扮演谁**：就是这张牌指定的目标 ⇒ ``TARGET``，否则 ``SUBJECT``。

    :func:`response_count` 的 ``role`` 实参由它派生，引擎侧（【决斗】结算按"当前该谁响应"
    与"被决斗者"）与网页侧（询问的 ``target`` 与载荷的 ``targets[0]``）**读同一句判据**——
    两处各写一次"相等比较"，就是同一条规则的第二份实现。
    """
    if target is None or designated is None:
        return ModifierRole.SUBJECT
    return ModifierRole.TARGET if target == designated else ModifierRole.SUBJECT


def recover_amount(
    state: GameState,
    *,
    source: int,
    card: CardRef | None,
    target: int,
    base: int = 1,
) -> int:
    """本次回复**回复几点**（缺省 ``base`` = 1，票 09 §要做什么 3；【救援】）。

    `三国杀详细规则.txt:425`："确定回复数值：先结算修正本次回复数值的效果（如【救援】），
    然后角色按此数值回复体力。" 故唯一读点是 ``RECOVER`` 帧的"确定回复数值"步骤
    （``steps.recover_value``）；回调自己按 ``ctx`` 判势力 / 牌名 / 目标，引擎里不出现技能名。

    ``ctx.subject`` = **回复的来源**（谁用的【桃】）、``ctx.target`` = 被回复者、
    ``ctx.card`` = 造成这次回复的牌（读牌名）。
    """
    ctx = ModifierContext(subject=source, target=target, card=card)
    return apply_modifiers(ModifierPoint.RECOVER_AMOUNT, state, ctx, base)


def damage_base_amount(
    state: GameState,
    *,
    source: int | None,
    target: int,
    card: CardRef | None,
    base: int,
    chain: bool,
    deal_bonus: int = 0,
) -> int:
    """本次伤害的**伤害值基数**（yijiang-2011-xusheng-chunhua 票 90）——只走基数那一档。

    规则 `三国杀详细规则.txt:381`（§4.14 时机 0) 伤害结算开始前）写的是"本该受到伤害的
    角色改为失去等同于**伤害值基数**的体力"（【绝情】），而 :func:`damage_amount` 的尾链
    里混着"**造成伤害时** +N"（【古锭刀】/界徐盛【破军】②）与"受到伤害时 +N"（【藤甲】）
    ——它们按用户的 2026-11-20 口径（读法 A）**不算进基数**。故基数单独有一个读者：

    1. ``base + deal_bonus``：牌面基数 + **使用级**的来源侧加伤（【酒】的"伤害基数 +1"）；
    2. ``DAMAGE_BASE_AMOUNT`` 链（**来源侧**）："**基础伤害值** +N"那一档
       （【凤魄】② / 界【烈弓】② / 界【裸衣】/ 界【义绝】/ 界【咆哮】②）。

    ``chain=True`` 时来源侧两段都不派发（与 :func:`damage_amount` 同一条合同：传导帧的
    基数是初始目标实际受到的伤害值，来源侧加成已经烘进那个数里）；今天这个组合不可达
    （伤害被【绝情】改写 ⇒ 事件整段不发生 ⇒ 不会触发连环传导），保留门槛只为与主链同形。

    唯一调用点 = 【绝情】的改写回调（``src/sgs/skills/hero_yijiang_2011.py``）：它把这个数
    写进 `DAMAGE` 帧的帧私有槽，由 ``steps.damage_before_start`` 压成一条
    ``LIFE_DECREASE`` 帧。**没有第三段 / 封顶**——那是伤害事件自己的修正，事件不存在时
    它们也不存在。
    """
    ctx = ModifierContext(
        subject=source if source is not None else -1,
        target=target,
        role=ModifierRole.SUBJECT,
        card=card,
    )
    value = base + deal_bonus
    if chain:
        return value
    return apply_modifiers(ModifierPoint.DAMAGE_BASE_AMOUNT, state, ctx, value)


def damage_amount(
    state: GameState,
    *,
    source: int | None,
    target: int,
    card: CardRef | None,
    base: int,
    chain: bool,
    deal_bonus: int = 0,
    nature: DamageNature | None = None,
) -> int:
    """本次伤害的**最终数值**（M5-03；M5-05a 补封顶段与属性透传）。

    四段链、一个读者，`DAMAGE` 帧的"受到伤害时"之后（``steps.damage_finalize_amount``）
    是唯一调用点：

    1. ``DAMAGE_BASE_AMOUNT``（**来源侧**："基础伤害值 +N"那一档，票 90）——只有
       ``chain=False`` 的源头伤害才派发，``current`` 从 ``base + deal_bonus`` 起
       （【酒】的"伤害基数 +1"就在这里烘进去）。这一档的**唯一独立读者**是
       :func:`damage_base_amount`（【绝情】）；本函数里它与第 2 段同属"来源侧"，两者
       **加数可交换**，故既有技能读到的总和与拆档前逐字相同。
    2. ``DAMAGE_DEAL_AMOUNT``（**来源侧**："造成伤害时 +N"那一档：古锭刀 / 界徐盛【破军】②）
       ——同样只有 ``chain=False`` 的源头伤害才派发。传导帧的基数是初始目标**实际受到**的
       伤害值，来源侧加成已经烘进那个数里，重算就会翻倍（spec §5.1.1 第 6 条）。
       两段派发时 ``ctx.role = SUBJECT``（主体 = 来源）。
    3. ``DAMAGE_TAKE_AMOUNT``（**目标侧**：藤甲 / 白银）——**每一帧**都派发，包括传导帧；
       回调按 ``ctx.target == ctx.owner`` 认自己。``ctx.role = TARGET``。
    4. ``DAMAGE_CAP``（**目标侧上限**：白银狮子"最多 1 点"）——在**所有加法之后**、对
       **每一帧**派发（M5-05a）。放这里而不是来源侧链，是"先加后封"的顺序事实：
       ``DAMAGE_TAKE_AMOUNT`` 的 +1 与封顶同属目标侧，封顶读到的必须是加完的数。

    ``deal_bonus``（M5-04）是**使用级**的来源侧加伤（【酒】兑现给本回合下一张【杀】的 +1，
    由 ``Engine.start_use`` 消费 ``wine_active`` 时写进使用帧、随帧传到伤害帧）。它烘进
    ``base`` 之后**先进基数那一档**（票 90：酒的原文就是"伤害基数 +1"）；``chain=True``
    的门槛把它与两段来源侧链一起挡在外面（传导不重算来源侧）。

    ``nature``（M5-05a）是 DAMAGE 帧的属性（由 ``steps.damage_finalize_amount`` 原样传入），
    只进 ``ctx.nature`` 供目标侧回调读（藤甲火焰 +1）；属性本身不落到牌上。

    **修饰器管道序**仍是 ``(priority_class, skill_id, owner)``；没有命中任何修饰器时返回 ``base``
    （标准 108 无任何伤害数值修饰器 ⇒ 逐字节不变）。
    """
    ctx = ModifierContext(
        subject=source if source is not None else -1,
        target=target,
        role=ModifierRole.TARGET,
        card=card,
        nature=nature,
    )
    value = damage_base_amount(
        state,
        source=source,
        target=target,
        card=card,
        base=base,
        chain=chain,
        deal_bonus=deal_bonus,
    )
    if not chain:
        value = apply_modifiers(
            ModifierPoint.DAMAGE_DEAL_AMOUNT,
            state,
            replace(ctx, role=ModifierRole.SUBJECT),
            value,
        )
    value = apply_modifiers(ModifierPoint.DAMAGE_TAKE_AMOUNT, state, ctx, value)
    return apply_modifiers(ModifierPoint.DAMAGE_CAP, state, ctx, value)

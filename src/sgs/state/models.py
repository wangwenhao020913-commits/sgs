"""对局状态：玩家、牌实例、区域与结算栈的帧类型。

状态只用**有序容器**（``list`` / ``tuple`` / ``dict``，``dict`` 按插入序）：
``set`` / ``frozenset`` 不得作为字段出现——它们的迭代序逐进程变化，会破坏
"同种子逐字节复现"（票 08 §7）。牌实例的 ``card_id`` 就是 ``cards`` 里的下标，
一旦开局分配就不再变化；洗牌只置换区域列表。

本模块只装**状态**：行为字段（使用时机 / 目标规则 / 次数限制 / 效果列表）归 ``effects``，
记录流 schema 归 ``engine``。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from sgs.data import CardTagType, Color, Gender, Identity, Kingdom, RuleConfig

__all__ = [
    "ARMOR_CAP",
    "AttachedGrant",
    "CardRef",
    "Cause",
    "DAMAGE_REPLACEMENT_AMOUNT_KEY",
    "DAMAGE_REWRITTEN_KEY",
    "ENGINE_LEVEL_FACT_CLASSES",
    "CardTag",
    "FIRST_TRICK_RECORD_KEY",
    "FactKind",
    "FrameKind",
    "GameState",
    "HeroCardZone",
    "LIFE_DECREASE_DAMAGE_KEY",
    "LIFE_DECREASE_HP_LOSS_KEY",
    "MAXLIFE_HP_LOSS_KEY",
    "PINDIAN_CARDS_KEY",
    "PINDIAN_RESULTS_KEY",
    "Marker",
    "MoveReason",
    "NamedCardRequest",
    "PUBLIC_SURFACE_RECENT_LIMIT",
    "Phase",
    "Player",
    "PublicCount",
    "PublicFact",
    "PublicSurface",
    "RESPONSE_SUITS_KEY",
    "SEALED_ZONE_EQUIP",
    "SEALED_ZONE_IDS",
    "SEALED_ZONE_JUDGE",
    "SkillSuppression",
    "SkillSuppressionPredicate",
    "SkillSuppressionScope",
    "SlotKind",
    "Zone",
    "ZoneRef",
    "ZoneRefField",
    "delta_subject_seats",
    "fact_class",
    "zone_sealed",
]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SkillSuppressionScope(str, Enum):
    """技能失效记录的**作用域**（M6 票 04；`GLOSSARY.md`「技能失效」）。

    M6 只有一档：``TURN`` = 本回合（回合末由 ``Engine._clear_turn_effects`` 清掉）。
    记录带作用域而不是裸布尔，是因为"失效可恢复"的那一半取决于**何时**恢复——条件撤销
    可能是回合末、也可能是某张牌离场；把作用域放进记录，清理点就不必逐技能特判。

    feng-guanyu 票 05 补上那个"某张牌离场"的档：``UNTIL_BLACK_DISCARD`` = 本回合内，
    **直到有黑色牌进入弃牌堆**（先到者）。到期监听走搬牌原语的标记
    （``GameState.note_discard_suits``）+ 引擎在 :meth:`~sgs.engine.Engine._step` 开头的
    惰性收口（:meth:`~sgs.engine.Engine._flush_expired_suppressions`）；回合末兜底清理由
    ``_clear_turn_effects`` 一并覆盖。

    shiji-yong-shenmachao 票 02 补上**跨回合**那一档：``UNTIL_OWN_TURN_END`` = 撑到
    **被失效者本人的下个回合末**（神马超【霆威】的【1】「非锁定技失效至其下个回合结束」）。
    它与 ``TURN`` 的差别只有一处：**当前回合末不清**——回合末的清理点按**当前回合座位**
    过滤（``Engine._clear_turn_effects``），别的座位的这一档记录原样留着。
    「下个回合」取用户 2026-12-03 的裁定（读法 2 = 该角色**下一个回合的回合结束时**）：
    施加时若正处在**它自己的**回合里，则"下个回合"是其后的那一个 ⇒ 本次回合末必须先
    跳过（记录上的 :attr:`SkillSuppression.sticky` 就是这一格的簿记位）。

    mo-guanyu 票 03 补上**直到一名其他角色实际死亡**那一档：
    ``UNTIL_OTHER_DEATH`` = 鸷烈境期间"魔境拥有者的所有锁定技失效"（玩家 2026-12-15 签
    A）。它**不**在回合末清（``_clear_turn_effects`` 跳过这一档），到期点 = 任意一名角色
    确认死亡（含拥有者本人死亡时的通用清理）：引擎在死亡清区时清掉全部这一档的记录
    （``Engine._expire_other_death_suppressions``）。濒死后获救不算死亡。
    """

    TURN = "turn"
    UNTIL_BLACK_DISCARD = "until_black_discard"
    UNTIL_OWN_TURN_END = "until_own_turn_end"
    UNTIL_OTHER_DEATH = "until_other_death"


class SkillSuppressionPredicate(str, Enum):
    """技能失效记录的**谓词**：它挡住该座位的哪些技能实例（M6 票 04 + sp2-zhugeke 票 03）。

    ``ALL_NON_LOCKED`` = "其所有非锁定技失效"（【义绝】/【铁骑】的牌面用语）。
    谓词是**座位级**的：一条记录覆盖该座位名下此刻与**此后获得**的全部非锁定技
    （票面 D10 的"失效率不逐技能展开"）；锁定技不受它影响。用户裁定（票 09）：
    这里的"技能"只指**武将技能**，装备牌 / 虚拟装备带来的技能不在其列。

    ``SELF``（sp2-zhugeke 票 03；用户 2026-12-17 裁定）= 牌面「**此技能**失效 / 你本回合
    不能再发动**此技能**」：只挡 ``skill_id`` 那**一条**实例，不按锁定与否过滤。此时记录的
    ``skill_id`` 既是**施加者**也是**被失效者**（技能让自己失效），故记录形状不增字段。
    它与"本回合已用位"不是一回事：已用位是**发动过一次**的簿记（任何读者都可以忘读），
    失效是**这条技能此刻不成立**（解析层结构事实）。

    ``ALL_LOCKED``（mo-guanyu 票 03；用户 2026-12-15 签 A）= "魔境拥有者的**所有锁定技**
    失效"（鸷烈境①）——与 ``ALL_NON_LOCKED`` 方向相反：只挡**锁定**的武将技能（含境内
    后获的），非锁定的武魔、装备技能、标记自身效果都不受影响。它复用同一套来源过滤
    （``catalog._skill_is_suppressed``），故"只封武将技能"那一半不另写一份。
    """

    ALL_NON_LOCKED = "all_non_locked"
    SELF = "self"
    ALL_LOCKED = "all_locked"


class SkillSuppression(_FrozenModel):
    """一个座位的**失效记录**（M6 票 04）：``GLOSSARY.md``「技能失效」的实例形状。

    ``skill_id`` = **施加失效的那条技能**的实例 id（【义绝】/【铁骑】/【霆威】）——不是被挡住的
    技能；一条记录覆盖整个座位，故这里不会逐技能展开。"谁让它失效的"由这条技能实例的
    持有者推出，不另存一个座位号。

    ``sticky``（shiji-yong-shenmachao 票 02）只对 ``UNTIL_OWN_TURN_END`` 有意义：``True``
    = **本次**回合末先不要到期（施加时被失效者正是当前回合角色 ⇒ "其下个回合"还在后面）。
    回合末的清理把 ``sticky`` 翻回 ``False`` 并**留着**记录；下一轮到它自己的回合末才清。
    其余两条作用域不读这一位（缺省 ``False`` ⇒ 既有记录的**形状与 delta 逐字节不变**）。
    """

    skill_id: str
    scope: SkillSuppressionScope = SkillSuppressionScope.TURN
    predicate: SkillSuppressionPredicate = SkillSuppressionPredicate.ALL_NON_LOCKED
    sticky: bool = False


class SlotKind(str, Enum):
    """装备区里的五个槽位（票 08 §2）；取值与数据层的 ``subcategory`` 同形。

    宝物槽位属界限突破，**预留不启用**（ADR-006）；M2 只可能见到前四个。
    """

    WEAPON = "weapon"
    ARMOR = "armor"
    HORSE_DEFENSE = "horse_defense"
    HORSE_OFFENSE = "horse_offense"
    TREASURE = "treasure"


JUDGE_SLOTS: tuple[str, ...] = ("judge_1", "judge_2", "judge_3")
"""**判定区的三个槽位**（lukang-mobile 票 03；用户 2026-11-07 裁定的逐槽口径）。

判定区在规则里是一个区域，界面与"同一判定区不能有两张同名延时锦囊"（账本 L626）把它
固定成三格：今天的三种延时锦囊（乐不思蜀 / 兵粮寸断 / 闪电）恰好各占一格。**位置**本身
没有规则含义（读取面只回答"这个位置能不能放牌"），槽数因此与界面布局同源——将来某个包
加出第四种延时锦囊时，这里与 `tools/sgs_web/static/seat-view.js:judgeSlotLayout` 一起加。
"""

EQUIP_SLOTS: tuple[str, ...] = (
    SlotKind.WEAPON.value,
    SlotKind.ARMOR.value,
    SlotKind.HORSE_OFFENSE.value,
    SlotKind.HORSE_DEFENSE.value,
)
"""**装备区的四个槽位**（顺序 = 界面从左到右：武器 / 防具 / 攻马 / 防马）。

宝物槽位当前不启用（ADR-006），故不在这张表里；将来启用时加进来，读取面与
`abolish_slots` 的闭集一起看到。
"""

SEALED_SLOT_IDS: tuple[str, ...] = (*JUDGE_SLOTS, *EQUIP_SLOTS)
"""``Player.sealed_zones`` 的**槽位闭集**（7 个；顺序 = 判定 3 + 装备 4）。

lukang-mobile 票 03 起，「废除」的**状态粒度 = 槽**（用户 2026-11-07）：雄乱的一次发动 =
一个事件废除这 7 个槽；决堰的一次发动 = 一个事件废除 1 或 2 个装备槽。**不再有** `judge` /
`equip` 两个"整区"取值——"某区被废除"改由 :func:`judge_zone_sealed` /
:func:`equip_zone_sealed` **派生**（该区的槽全被封印）。
"""

SEALED_ZONE_IDS: frozenset[str] = frozenset(SEALED_SLOT_IDS)
"""槽位闭集的 set 形态（`Engine.abolish_slots` / `restore_slots` 的校验用；同一份真源）。"""

SEALED_ZONE_JUDGE = "judge"
"""**整区**名：不是状态值，只作读取面的兼容入口（:func:`zone_sealed` 把它读成
"3 个判定槽全封"）。``Player.sealed_zones`` 里**永远不出现**它（票 03 起状态粒度 = 槽）。"""

SEALED_ZONE_EQUIP = "equip"
"""**整区**名：同 :data:`SEALED_ZONE_JUDGE`，读取面兼容入口（4 个装备槽全封）。"""


def judge_zone_sealed(player: "Player") -> bool:
    """判定区是否处于**封印状态** = 三个判定槽**全部**被封印。

    读取面用它与旧的"整区 `judge`"对齐：延时锦囊的目标规则、闪电的转移都问这一句；
    只封 1～2 个判定槽（今天的载体不会产生）**不**等于判定区被废除。
    """
    return all(slot in player.sealed_zones for slot in JUDGE_SLOTS)


def equip_zone_sealed(player: "Player") -> bool:
    """装备区是否处于**封印状态** = 四个装备槽**全部**被封印。"""
    return all(slot in player.sealed_zones for slot in EQUIP_SLOTS)


def zone_sealed(player: "Player", zone_id: str) -> bool:
    """该座位这个**区 / 槽**是否被废除（读取面的唯一判据）。

    - 槽位 id（`weapon` / `armor` / `horse_offense` / `horse_defense` / `judge_1..3`）：
      只看**自己**那一位——封印武器槽不等于废除装备区，防具槽照常可用；
    - 整区名（`judge` / `equip`）：**兼容入口**，读成"该区的槽全封"（派生，不存状态）；
    - 其它值一律 ``False``（fail-closed）。

    **宝物槽位（``treasure``）的口径**：ADR-006 下宝物槽位不启用、不在
    :data:`SEALED_SLOT_IDS`，故它既不能被废除、也不会被读成已封印。
    """
    if zone_id in SEALED_ZONE_IDS:
        return zone_id in player.sealed_zones
    if zone_id == SEALED_ZONE_JUDGE:
        return judge_zone_sealed(player)
    if zone_id == SEALED_ZONE_EQUIP:
        return equip_zone_sealed(player)
    return False



class CardRef(_FrozenModel):
    """内联的牌面事实（票 06 §3）。

    ``card_id`` 是机器键；牌面（牌名 / 花色 / 点数）是渲染所需的事实，不是表现文本。
    ``slot`` 是装备槽位这一**牌面事实**（票 08 §2）：由 ``CardType.subcategory`` 在实例化时
    一次派生，使移动原语不必拿到 ``ContentPack``。非装备牌恒为 ``None``。
    ``attack_range`` 同为**牌面事实**（票 09 §6 / 票 12 §1）：由 ``CardType.attack_range``
    在实例化时一次派生，使 ``attack_range()`` 真读武器牌而不必回头拿内容包；非武器恒为
    ``None``。两者都是"渲染 / 校验要读的事实"，不是行为字段。

    票 30 的虚拟牌 / 转化牌：``card_id < 0`` 是虚拟牌的**唯一判据**（票 12 §Q21）。
    虚拟牌不参与牌守恒与区域互斥（它从不进任何区域），故 ``suit`` / ``rank``
    **可空**、``color`` 由花色派生或显式给出（纯虚拟牌三者皆无）。实体牌仍由
    :func:`sgs.data.color_of_suit` 在实例化时一次派生颜色，不另抄映射。
    """

    card_id: int
    type: str
    name: str
    suit: str | None = None
    rank: int | None = None
    slot: SlotKind | None = None
    attack_range: int | None = None
    color: Color | None = None
    virtual_sources: tuple[int, ...] = ()
    """转化牌的**来源实体牌 id**（票 12 §Q21 的"一条 delta 带两张"）。

    纯虚拟牌为空元组（无实体来源，如【八卦阵】视为使用/打出的【闪】）；
    转化牌（【丈八蛇矛】两张手牌当【杀】）装上被转化的实体牌 id，使用结界里据此把
    来源牌按正常使用路径移动（手牌 → 处理区 → 弃牌堆），而虚拟牌本身不落任何区域。
    """

    @property
    def is_virtual(self) -> bool:
        """虚拟牌 / 转化牌：``card_id < 0``（票 12 §Q21 的判据）。"""
        return self.card_id < 0


class Zone(str, Enum):
    """实体牌所在的区域种类（票 08 §1；M6 票 10 增 ``HERO``）。

    ``HAND`` / ``EQUIP`` / ``JUDGE`` 是**逐座位**的区，座位在 :class:`ZoneRef` 坐标里；
    ``DECK`` / ``DISCARD`` / ``PROCESSING`` 是共享区。``HERO``（武将牌上的牌）是**按
    （座位, 技能实例）再分片**的逐座位区：座位答"扣在谁的武将牌上"，技能实例答"哪个技能
    放的"（spec D14；同一座位可同时存在多个相互独立的放置区）。
    """

    DECK = "deck"
    HAND = "hand"
    DISCARD = "discard"
    PROCESSING = "processing"
    EQUIP = "equip"
    JUDGE = "judge"
    HERO = "hero"


class HeroCardZone(BaseModel):
    """**武将牌上的一个放置区**（M6 票 10；`GLOSSARY.md`「武将牌上的牌」）。

    区键 = （座位, 技能实例）：座位是 :class:`Player.hero_cards` 的宿主（扣在谁的武将牌
    上，可跨座位），技能实例由字典的键回答（``owner:skill_id``，见
    ``skills.hero_card_zone_key``）。**不同技能实例的区彼此独立**：牌的归还 / 可见性 /
    附加效果都由各自的声明决定，不会串到别的区。

    规则性质（`三国杀详细规则.txt` §十五）：这些牌是"移出游戏的牌"，不为任何角色所拥有、
    不在手牌 / 装备 / 判定 / 牌堆 / 弃牌堆 / 处理区，故**不算手牌**、不计入手牌上限，
    也不能被拆 / 顺指定。**失去技能时按"上 / 旁"分两档**（shan-baozuoci 票 01；官方规则集
    2018.3-16 用语"武将牌上 / 武将牌旁"）：因该技能置于**自己**武将牌上的牌置入弃牌堆，
    置于**武将牌旁**的牌（别人放的）不动——本类的 ``owner``（放置者）与宿主座位正好把两档
    分开。区键因此是技能的**身份**（持有者 + 技能 id），不引用运行期 ``SkillInstance``
    （那个会随失去消失；清空的区键保留，见 :attr:`Player.hero_cards`）。
    """

    model_config = ConfigDict(extra="forbid")

    skill_id: str
    """放置它的技能 id（全限定）——归还时机 / 附加效果按它查数据声明。"""

    owner: int
    """放置它的技能实例的**持有者**座位（归还的收件人；与宿主座位可不同）。"""

    cards: list[int] = Field(default_factory=list)
    """区里的实体牌 id（按置入序；与其它区域一样，列表就是区域的真源）。"""


class CardTag(_FrozenModel):
    """挂在一张牌上的**持久事实**（M6 票 09；spec D12 / §标签）。

    形状 = **（标签类型、来源实例）**：标签类型是 ``sgs.data`` 的登记闭集
    （:class:`~sgs.data.CardTagType`，四项声明住 :data:`~sgs.data.CARD_TAG_TYPES`）；
    来源实例用 ``(owner, skill_id)`` 标识——载体解析（``resolve_instances``）按同一对字段
    去重，故它是"哪一个技能实例"的规范身份，不随来源种类（武将牌 / 装备 / 获得）漂移。

    **与所在区域无关**：标签存在 :attr:`GameState.card_tags` 里，不随牌移动被搬走或清掉；
    牌在牌堆顶 / 手牌 / 弃牌堆都照样带着它。清除只由**登记表声明的触发**（:class:`CardTagClear`）
    或"来源实例消失"（``disappears_with_source``）决定。

    只挂在**实体牌**上（``card_id >= 0``）：虚拟牌从不进任何区域、也不持久存在。
    """

    tag_type: CardTagType
    owner: int
    """来源实例的持有者座位。"""

    skill_id: str
    """来源实例的技能 id（全限定，如 ``hero.jie_zhenji.luoshen``）。"""



@dataclass(frozen=True, slots=True)
class ZoneRef:
    """**区域坐标**（票 08 §1；M6 票 10 增第三个维度 ``skill_instance``）。

    ``seat`` 只对 ``HAND`` / ``EQUIP`` / ``JUDGE`` / ``HERO`` 有意义，共享区为 ``None``。
    ``skill_instance`` 只对 ``HERO`` 有意义（放置技能的实例键；其余区为 ``None``）。
    坐标说的是"**区域**在谁那里"，不是"牌归谁"——判定区的牌坐标带座位，但牌本身
    仍"不为任何角色所拥有"（规则 11.6）；"归谁"由 :class:`CardMoveDelta.owner` 回答。

    冻结值类型（用 ``dataclass`` 而非 pydantic）：pydantic 把 stdlib dataclass 字段
    序列化成 ``{"zone": ..., "seat": ...}``（``seat`` 显式写出，含 ``null``），
    与 ``CardRef`` 的平铺形状一致，且允许位置构造 ``ZoneRef(Zone.HAND, 0)``。
    第三个字段**只在武将牌上的牌区出现**：:data:`ZoneRefField` 的写出去掉 ``None`` 的
    那一档，故非 ``HERO`` 区的记录字节与 M2 逐字相同。
    """

    zone: Zone
    seat: int | None = None
    skill_instance: str | None = None


def _zone_ref_wire(value: ZoneRef) -> dict[str, Any]:
    """``ZoneRef`` 的记录形态：``zone`` / ``seat`` 恒写，``skill_instance`` 仅在 HERO 区写。

    ``seat`` 显式写出（含 ``null``）是 M2 冻结口径（票 08 §7）；新增的第三维**不能**
    让 47 条标准金录像多出一个 ``"skill_instance": null``——那会改既有记录字节，故这一档
    只透出非 ``None`` 的实例键。
    """
    data: dict[str, Any] = {"zone": value.zone.value, "seat": value.seat}
    if value.skill_instance is not None:
        data["skill_instance"] = value.skill_instance
    return data


ZoneRefField = Annotated[ZoneRef, PlainSerializer(_zone_ref_wire, return_type=dict)]
"""在**记录模型**（delta / 选择面槽位）里引用 :class:`ZoneRef` 的字段类型。

序列化器只在这里挂（而不是把 ``ZoneRef`` 换成 pydantic 模型）：``ZoneRef`` 保持
dataclass 的位置构造与冻结语义，字段形状仍在 ``models`` 一处声明。
"""


@dataclass(frozen=True, slots=True)
class NamedCardRequest:
    """一次「从共享区里按牌名（可再按花色）取 ``count`` 张」的**请求**（mo-caozhi 票 01 / FW02）。

    技能层对"指定牌"的唯一声明面：``Engine.request_named_cards`` 按 ``zones`` 的次序逐张
    检索，返回**实际成功**的那几张；实得不足时由引擎发一条**私有**反馈（F1
    「区域中指定牌不足，获取失败」，只给 ``to_seat`` 看）。七个既有调用点（骆统【勤政】/
    谋田豫【扬师】/ 谋邓艾选项 2 / 鲍信【双怀】/ 蒋琬【锦帆】③ / 【谦冲】/ 【酒诗】两级）
    与【黍离】/ 幽思境奖励都从这里走，于是"不足"只有一个判据处、一条反馈。

    - ``names`` = **牌面名**集合（``CardRef.name``，不是牌型 id：传 ``"slash"`` 一张都
      匹配不上，实机报障过）；空集合 = 没有候选。
    - ``suits`` = 花色白名单（:class:`~sgs.data.Suit` 的值）；空 = 不收窄。两个区域**同一条**
      闸门——弃牌堆侧的检索原语本身没有花色形参（历史形状），请求对象把这条判据补在统一
      入口里。
    - ``zones`` = 检索**次序**：``(DECK, DISCARD)`` = "牌堆优先、缺额弃牌堆补"；只给
      ``(DECK,)`` 的技能**不会**因此多出弃牌堆兜底（用户裁定 FW02「不许」）。
    - ``count`` = 这次想要几张；``<= 0`` 或空 ``names`` ⇒ 空请求（不检索、不发反馈）。
    - ``to_seat`` = 接收者（也是那条私有反馈的唯一观察者）。

    冻结值类型（与 :class:`ZoneRef` 同一姿态）：它不是记录模型、不进记录流，故不挂
    pydantic；``zones`` 用元组（确定性要求，禁 ``set`` 迭代序）。
    """

    names: Collection[str]
    to_seat: int
    suits: Collection[str] = ()
    zones: tuple[Zone, ...] = (Zone.DECK, Zone.DISCARD)
    count: int = 1


class MoveReason(str, Enum):
    """**来源**：牌实例移动到当前区域的操作原因（票 08 §4）。

    官方清单只界定**角色**失去牌的原因；牌堆方向的移动（摸牌）须另列。
    洗牌走 ``delta_type = deck_shuffle``，**不**占这里的取值。
    """

    DRAW = "DRAW"
    USE = "USE"
    DISCARD = "DISCARD"
    PUT = "PUT"
    """置入：手牌 / 牌堆 → 判定区或装备区（`17.10` B1"置入相应区域"）。"""
    JUDGE = "JUDGE"
    """判定：牌堆 → 处理区 → 弃牌堆（亮判定牌与判定牌生效后入弃牌堆，`11.6`）。"""
    LOSE = "LOSE"
    """失去：判定区 / 装备区 → 弃牌堆或他处（替换失去旧装备、拆 / 顺，`4.10` / `11.5`）。"""
    REFORGE = "REFORGE"
    """重铸（M5-03）：手牌 → 弃牌堆，**不算弃置、算失去**（§5.1.3）。

    "失去"一侧的判据与 :class:`MoveReason` 无关（``move_after`` 只看区域与移动后的持有），
    故 REFORGE 照常触发【连营】/【枭姬】；"弃置"类触发若出现，必须显式比较原因、把
    REFORGE 排除在外。事件流据此写「重铸」，不写「弃置」。
    """

    PINDIAN = "PINDIAN"
    """拼点扣置（huo-taishici-xunyu 票 03）：手牌 → 处理区（扣置）→ 弃牌堆。

    规则第十二章 12.2 L1323 / 12.7 L1372–L1374：拼点 = **因拼点失去一张牌**，
    但拼点牌进入弃牌堆**不算「弃置」**。故它与 ``DISCARD``、``LOSE`` 都不同：

    - 「失去牌后」类钩子（【连营】）按**区域**判、**不看** :class:`MoveReason`
      （``skills/move_after.py`` 的中心纪律）⇒ 用最后一张手牌拼点照常触发【连营】；
    - 「弃置」类触发必须显式把 ``PINDIAN`` 排除在外（比较 reason 的站点要逐条核）。
    """


class Phase(str, Enum):
    """回合的六个阶段（票 01 L2）。"""

    PREPARE = "prepare"
    JUDGE = "judge"
    DRAW = "draw"
    PLAY = "play"
    DISCARD = "discard"
    FINISH = "finish"


class FrameKind(str, Enum):
    """结算事件的帧类型（票 04 §6）。

    前八个是 M2 真的会走到 `push` 的结算单元（``JUDGE`` 自票 26 从占位转真帧）；
    ``MOVE`` 自 M5-03 起承载**重铸**的"弃置 + 摸一张"；其余是留位（触发它们的机制在
    本里程碑被排除），只作 ``frame`` 记录 ``frame_kind`` 的合法取值。
    """

    # M2 会走到
    USE = "USE"
    RESOLVE = "RESOLVE"
    DAMAGE = "DAMAGE"
    LIFE_DECREASE = "LIFE_DECREASE"
    NEAR_DEATH = "NEAR_DEATH"
    DEATH = "DEATH"
    RECOVER = "RECOVER"
    JUDGE = "JUDGE"
    MOVE = "MOVE"
    # 留枚举位
    PLAY = "PLAY"
    LIFE_LOSE = "LIFE_LOSE"
    MAXLIFE = "MAXLIFE"
    RANK_COMPARE = "RANK_COMPARE"
    SKILL = "SKILL"
    REJUDGE = "REJUDGE"
    """**改判事件帧**（feng-zhangjiao 票 02）：一次"用一张牌代替 / 替换判定牌"。

    用户 2026-11-02 裁定：改判**不是打出**（打出只发生在"手牌 → 处理区"的牌响应里，
    界【鬼才】/【鬼道】允许拿**装备区**的牌，而装备区的牌根本不能打出）。故它有自己的
    事件帧：帧内两段移动（新牌 → 处理区成为判定牌；原牌 → 弃牌堆（**代替**）/
    改判者手牌（**替换**）），不派发任何"打出时 / 使用后"钩子。帧私有载荷：
    ``subject`` / ``seat`` / ``skill_id`` / ``old`` / ``new`` / ``original_to``。
    """

    CHARGE_SPENT = "CHARGE_SPENT"
    """**消耗蓄力点事件帧**（bingshi-qi-dengai 票 02；首个载体 = 势邓艾【凿险】）。

    由 :meth:`~sgs.engine.game.Engine.spend_charge` 在扣点后压入；单步步骤表派发
    ``SeamKind.CHARGE_SPENT`` 接缝，帧私有载荷是 :class:`~sgs.skills.ChargeSpent`。子帧让
    凿险的「获得牌」及其「获得牌后」插入结算可以挂起，跑完再回到消耗它的技能（调用方
    返回 ``"stay"``、用 ``_PAID`` 游标防止重付）。无监听者时不压帧。
    """


LIFE_DECREASE_DAMAGE_KEY = "life_decrease_from_damage"
"""``FrameKind.LIFE_DECREASE`` 帧的**来源判据**（实机报障 2026-10-31）：``True`` = 这次体力
扣减是**伤害**带来的，**不是**「失去体力」。

官方把「受到伤害」与「失去体力」当两件事：伤害链里确实压一次 ``LIFE_DECREASE`` 子帧（L8 的
三个时机照常派发），但那是"扣减体力"，不是「失去体力」。挂在 ``LIFE_DECREASE_AFTER`` 的技能
（界黄盖【诈降】）必须读这个键把两者分开——只按时机挂会让"被打 1 点"触发"失去 1 点体力后"
（用户实机复现的原样）。

缺省（没有这个键）= 真正意义上的「失去体力」：【苦肉】/【反间】这类技能自己压的帧。
帧私有载荷不进记录流，故这条判据不改变任何金录像的字节。
"""

FIRST_TRICK_RECORD_KEY = "first_trick_record"
"""``USE`` 帧私有槽名：**这一次使用刚登记了一条【维清】首张记录**（mo-caozhi 票 01）。

值 = ``(uid, card_id)``。写入点 = :meth:`~sgs.engine.Engine.note_use_completed`（由
``steps.use_after_end`` 在派发 ``RESOLVE_AFTER_END`` **之前**调用），读取点 = 【维清】①
的 ``RESOLVE_AFTER_END`` 钩子——多个拥有者读的是**同一条**事件事实，不让第一个钩子独占。

它**不是**记录流的一部分（帧私有载荷不进记录流）：回放按同一串动作重跑引擎即可重建，
既有金录像逐字节不变。
"""

DAMAGE_REWRITTEN_KEY = "damage_rewritten"
"""帧私有槽名：这一帧的伤害事件已被**整段改写**成"失去体力"（yijiang-2011-xusheng-chunhua
票 90 解封的原语；首个 / 今天唯一的载体 = 张一将成名-2011·移动版 张春华【绝情】）。

写在 ``DAMAGE`` 帧上，由**伤害结算开始前**的钩子置真，`steps.damage_before_start` 读它。
它**不是** :class:`~sgs.resolution.Tag` 的 ``PREVENTED``（票 90 §8 的判据）：防止是"把伤害值
减为 0、事件仍在"（规则 `三国杀详细规则.txt:396–401`），后来的"造成 / 受到伤害"类时机照旧
派发；改写是"事件不在"——本帧其余步骤两步全跳过、也不参与连环传导，只在原地压一条
``LIFE_DECREASE`` 帧。帧私有数据不进记录流。
"""

DAMAGE_REPLACEMENT_AMOUNT_KEY = "damage_replacement_amount"
"""帧私有槽名：改写后要失去的**体力点数**（= `sgs.effects.damage_base_amount` 的答案）。

由置真 :data:`DAMAGE_REWRITTEN_KEY` 的那条钩子一并写入（【绝情】写"伤害值基数"）；
`steps.damage_before_start` 读它压 ``LIFE_DECREASE`` 帧。缺省 / ≤ 0 ⇒ 连那条帧都不压
（"失去 0 点体力"不是一个事件）。
"""

RESPONSE_SUITS_KEY = "response_suits"
"""帧私有槽名：**这一次使用**的响应牌面收窄（feng-guanyu 票 04；首个载体 = 锋·关羽【单骑】）。

写在 **USE** 帧上（``Engine.start_use(..., response_suits=…)``），随
``steps.use_push_resolve`` 的 ``dict(frame.data)`` 继承进 RESOLVE 帧 ⇒ 响应窗口只需读
**承载帧**上的同一个键，不必沿栈找 USE 帧。三种取值：

- 缺键 / ``None`` = 不限（所有既有使用都是这一档，帧载荷逐键不变）；
- ``()`` = **空集**：没有任何牌合法（义云记录为空时的"无法响应"）；
- 非空元组 = 白名单：响应牌的花色必须落在这里（``card.suit is None`` 的牌——多源转化 /
  纯虚拟牌——永远匹配不上）。

读者 = 三扇响应窗口的候选生成（``RespondContext`` / ``DodgeContext`` →
``effects.actions._dodge`` / ``_respond``，以及转化候选的唯一构造子
:func:`sgs.skills.virtual.virtual_candidates`）。帧私有载荷不进记录流。
"""

LIFE_DECREASE_HP_LOSS_KEY = "life_decrease_hp_loss"
"""``FrameKind.LIFE_DECREASE`` 帧的**体力真的降了几点**（yijiang-2011-xusheng-chunhua 票 02）。

由 :func:`~sgs.engine.steps.life_decrease_on` 在扣减那一刻写进帧私有
（``hp_loss = amount − absorbed``，与"要不要发 ``hp_change``"读的是同一个数）：

- 失去体力帧 / 没有护甲的伤害帧：``hp_loss == amount``；
- **护甲全吸收**的伤害帧：``hp_loss == 0`` —— 这一帧的 L8 三个时机照常派发（钩子要能读到
  "时机在、delta 可能没有"），但**体力一点没降**。用户 2026-11-20 对【伤逝】的口径
  「受到伤害导致体力降低（**仅失去护甲时无影响**）」就落在这一个键上；
- 帧私有载荷不进记录流，故既有的读者与 47 条金录像都不受影响。

读它的是张春华移动版【伤逝】（``src/sgs/skills/hero_yijiang_2011.py``）：它按"体力真的降了"
决定要不要问"是否发动"。
"""

MAXLIFE_HP_LOSS_KEY = "maxlife_hp_loss"
"""``FrameKind.MAXLIFE`` 帧（**减侧**）的**体力真的降了几点**（bingshi-shi-zhonghui 票 06）。

由 :func:`~sgs.engine.steps._apply_hp_max_decrease` 在"上限已落、体力已夹"之后写进帧私有
（``hp_loss = before_hp − after_hp``，读的是**两次实际体力**，不是上限幅度）：

- 减上限但体力在新上限之内 ⇒ ``hp_loss == 0``（键**存在**、值为 0：时机在、delta 可以没有）；
- 满体力 / 体力高于新上限 ⇒ ``hp_loss == before_hp − after_max``（夹掉的点数）；
- **上限减为 0（0 档直接死亡）⇒ 不写这个键**——那一档不经过濒死、角色的体力是"置 0"而不是
  "被夹掉几点"；`MAXLIFE_DECREASE_AFTER` 的读者按"读不到 ⇒ 这次不触发"处理。

帧私有载荷不进记录流，故记录流与 47 条金录像不受它影响。读它的是势钟会【挟志】
（``src/sgs/skills/hero_bingshi_shi.py``，bingshi-shi-zhonghui 票 10）的
``MAXLIFE_DECREASE_AFTER`` 钩子；`MAXLIFE_DECREASE_AFTER` 在 DEATH 帧之前派发，
钩子读它判"实际掉了几点"，0 / 缺键都不触发。
"""

PINDIAN_CARDS_KEY = "rank_compare_picked"
"""``RANK_COMPARE`` 帧的**拼点牌**：``{座位: card_id}``（huo-taishici-xunyu 票 03 起就在
引擎里，shanbao-sunce 票 01 把这**一个常量**搬进 ``sgs.state``）。

搬家的理由：它是**帧事实键**（与 :data:`MAXLIFE_HP_LOSS_KEY` 同姿态），而技能侧要读它——
孙策【制霸】的「若其没赢，你可以获得拼点的两张牌」在 ``RANK_COMPARE_RESULT_AFTER``
（**弃牌之前**）hook 上把这两张从处理区直接搬进手牌；弃牌步逐张判"还在不在处理区"、
被搬走的自动跳过（规则 12.2 L1328「技能另有约定的除外」）。技能模块不能 ``from
sgs.engine.steps import …``（``steps.py`` 反向 import ``sgs.skills`` ⇒ 模块级成环），
故键的真源住本模块、引擎与技能都从 ``sgs.state`` 读同一份。

插入序 = 发起者、再按 ``targets`` 序（拼点的"参与序"，与 ``PindianDelta.cards`` 同一序）。
帧私有载荷不进记录流，故记录流与 47 条金录像不受它影响。
"""

PINDIAN_RESULTS_KEY = "rank_compare_results"
"""``RANK_COMPARE`` 帧的**拼点结果**：``((target_seat, won), ...)``（与 ``targets`` 对齐）。

``won`` 的语义是"**发起者**赢了第 i 个目标"（不是目标赢了）——制霸的「若其没赢」读它。
与 :data:`PINDIAN_CARDS_KEY` 同一次搬家、同一个理由（技能侧要读、模块级不能反向 import）。
"""

ARMOR_CAP = 5
"""**护甲值**的硬上限（yijiang-2014-round2 票 07 / W7；用户 2026-11-09 签 Q-A2）。

护甲是**第二条体力轴**（与 ``hp`` / ``hp_max`` 并列，见 :class:`Player.armor`）：可叠加、
超过上限**夹到 5**。它是**规则常数**而不是 per-player 字段（"封顶"不随武将数据变化），
故住模块级常量：``Player`` 只存当前值，任何"获得护甲"的效果都把结果夹进 ``[0, ARMOR_CAP]``
再交给 :func:`~sgs.effects.primitives.apply_armor`（原语对越界抛错，与 ``apply_hp`` 同姿态）。

**不是** ``Timing``、也不是一条帧：护甲在**别人打你时**生效（``life_decrease_on`` 的扣减
次序），没有"护甲时机"可挂。故它不进 ``IMPLEMENTED`` / ``ENUM_ONLY`` 四轴计数，
``shapes.md`` §5 的「零载体」一档由此解封（见 ``docs/agents/skill-authoring/shapes.md``）。
"""


class Marker(_FrozenModel):
    """一个座位身上的**标记实例**（票 06；用户 Q6 裁定）。

    字段 = 名称 / 来源（座位 + 全限定技能 id）/ 数量 / 上限 / 效果 / 效果说明 + 寿命策略。
    名字用中文（「梦魇」这类），**没有 id**；同一目标上 `(name, source_seat,
    source_skill_id)` 相同的标记合并成一条，来源不同则分列。标记不是牌：不进任何区域、
    不计手牌数 / 上限，不能被拆 / 顺 / 无懈；**被无效（suppressed）不动标记**（规则 §14.3）。

    ``effect`` / ``description`` 是**标记自身效果**的声明面（lei-shenganning 票 94 起接线）：
    ``effect`` 存一个 ``CATALOG`` 里的**效果定义 id**（与技能 id 同形），该定义由
    :func:`sgs.skills.resolve_instances` 以 ``MARKER`` 载体产出实例——**不受技能失效影响**
    （用户 2026-11-07 裁定："这个标记本身具有效果，所以就算劫营这个技能失效了，依然享受
    以上所说的3种加成"），标记不在 ⇒ 实例不在。

    **寿命 = 一行通则、没有开关**（shan-baozuoci 票 01；用户 2026-11-13 签"乙"）：
    来源**失去**产生它的那条技能 ⇒ 清（：meth:`Engine._drop_markers_of_lost_skill`）；
    来源阵亡 / 目标阵亡 ⇒ 清（：meth:`Engine._clear_dead_markers`）；**被无效（suppressed）
    不动标记**（"被无效不影响，营标记还在"——用户 2026-11-07）。依据 =《三國殺官方規則集
    2018.3-16》专题二"棄所有因其發動技能 a 產生的標記"与死亡流程 Ⅰ.c。旧版的逐技能
    ``clear_on_source_death`` / ``clear_on_source_skill_lost`` 两个开关已按该口径删除。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    source_seat: int
    source_skill_id: str
    count: int = Field(ge=1)
    max_count: int | None = None
    effect: str | None = None
    description: str | None = None
    payload: int = 0
    """**标记自己的增量进度位段**（zhujun 票 02；缺省 ``0`` = 没有进度）。

    整肃是第一位消费者：擂进的点数序列 / 变阵与鸣止的花色掩码都住这里（位段布局仍**只**
    写在 :mod:`sgs.skills.zhengsu` 的模块 docstring 里，别处不解释位含义）。它与 ``count``
    的分工 = "这一枚标记有几枚"与"这一枚标记进行到哪一步"，故**不参与合并**（同键授予只加
    ``count``），也**不发 delta**、不进 ``display._marker_payload``、不进记录流：进度是回放
    按同一串动作重建的派生量，公开面只到"这枚标记在不在"。

    既有标记全部取默认 ``0``（``Marker`` 是 frozen 模型，加字段只影响新建的那一枚），故
    「营 / 创 / 梦魇」一类标记的载荷与记录流逐字节不变。
    """


class AttachedGrant(BaseModel):
    """一条**附随技能**记录（bingshi-shi-lusu 票 01；`GLOSSARY.md`「附随技能」）。

    牌面形态 =「一名角色的技能把**自身的某条效果**延伸到**其他角色**身上」——
    好施 / 诫节那一档。它与 :attr:`SkillDef.derived_skills` 的同座位派生（夏侯霸
    ☆技能）共用**同一套解析机制**，差别只在声明上的 ``DerivedSkill.targets``：
    ``None`` = 产在来源持有者自己身上（旧档）；非 ``None`` = 由声明方按局面现算目标座位
    （附随）。记录只服务后者——运行期目标（好施「目标角色可以…」）与到期（「直到势鲁肃的
    下个回合开始」）都住这里。

    **与 :class:`Marker` 的分工**：标记是看得见的实体（公开、画在座位上、可被拆顺规则
    讨论），本记录是引擎侧的**技能来源**，不画标记、不进记录流、不占任何区域。

    字段：

    - ``holder``：附随技能 B 的持有者座位；
    - ``skill_id``：B 的全限定 id（Q4 = **独立 id**，与来源技能 A 不同；显示名取 A 的）；
    - ``source_owner`` / ``source_skill_id``：来源技能 A 的持有者与 id——解析层从 A 的
      存活实例出发，按声明里的 ``targets`` 读回本记录；
    - ``expires_on_turn_start_of``：**到期座位**；``None`` = 不按回合到期（只随 A 失去）。
      到期点 = 该座位的 ``TURN_START``（含额外回合），且 ``turn_seq > granted_turn_seq``；
    - ``granted_turn_seq``：挂上 / 刷新那一刻的 :attr:`GameState.turn_seq`（到期判据的
      另一半，"直到你的**下个**回合开始"因此不会在本回合内提前到期）；
    - ``payload``：**技能私有进度**（好施的「两次摸至三张」计数住这里）。与
      :attr:`Marker.payload` 同姿态：**不发 delta、不进视图、不进解析缓存键**，由技能自己
      读写；重新挂上（:meth:`~sgs.engine.game.Engine.attach_skill`）时归零。

    **生命周期**（用户 2026-12-11 口径，票面 §1）：

    - A 失去 / 来源座位阵亡 / 来源不再是 A 的持有者 ⇒ B **失去**（记录变哑，惰性清理，
      per-instance 状态随 ``prune_skill_state`` 清掉）；
    - A 被**无效** ⇒ B 同步**无效**（实例仍在、状态保留；A 恢复 ⇒ B 恢复）；
    - B 仍可被座位级失效**单独**挡住、可被 ``lose_skill`` **单独**删除；
    - 带期限的记录由引擎在到期点清除（**不靠主技能钩子**：主技能失效时钩子不跑，期限
      仍应到）。
    """

    model_config = ConfigDict(extra="forbid")

    holder: int
    skill_id: str
    source_owner: int
    source_skill_id: str
    expires_on_turn_start_of: int | None = None
    granted_turn_seq: int = 0
    payload: int = 0


class Player(BaseModel):
    """一个座位。``seat`` 就是它在 :attr:`GameState.players` 里的下标。"""

    model_config = ConfigDict(extra="forbid")

    seat: int
    uid: int = -1
    """**角色 ID**（bingshi-shi-lusu 票 06；用户 2026-12-13 第 1 条）：本局稳定、与座位解耦。

    ``seat`` 是"**位置**"（回合环、距离、界面座位号都按它），``uid`` 是"**人**"：发牌时
    ``uid`` = 初始座位号，**改变座位的效果不改它**（座位交换 / 重排之后仍认得出是谁）。
    缺省 ``-1`` ⇒ 构造期归一为 ``seat``（既有构造点一行不用改）。

    读口 = :meth:`GameState.uid_of` / :meth:`GameState.seat_of` /
    :meth:`GameState.player_by_uid`。**不进记录流、不进投影**：它是引擎侧的稳定身份，
    公开事实仍是座位号。
    """
    hp: int
    hp_max: int
    armor: int = 0
    """**护甲值**：与体力并列的第二条体力轴（yijiang-2014-round2 票 07 / W7）。

    用户 2026-11-09 签 Q-A1 = 一（独立第二血条）：受到伤害时**先扣护甲、不足再扣体力**
    （次序落在唯一写点 :func:`sgs.engine.steps.life_decrease_on`，且**只对伤害帧**——
    「失去体力」帧不吸收）；回复体力 / 任何「失去体力」/ 体力上限变化**都不碰护甲**；
    护甲扣光**不濒死**（濒死只看 ``hp``）。可叠加，封顶 :data:`ARMOR_CAP`。

    写入口唯一 = :meth:`Engine.apply_armor_change` → :func:`~sgs.effects.apply_armor`
    （照 ``apply_hp`` 的姿态：调用帧先把值夹进 ``[0, ARMOR_CAP]``，原语对越界抛错）。
    变化落一条 ``armor_change`` delta（与 ``hp_change`` 同帧、**排在它前面**）；它是公开
    事实，但不进记录流里的询问视图（``PlayerPublic.armor`` 是 ``exclude``，与
    ``chained`` / ``wine_active`` 同一条纪律 ⇒ 47 条金录像逐字节不变），网页载荷由
    ``sgs_web.display.seat_display`` 补下。
    """
    charge_points: int = 0
    """**蓄力点**：座位级的计点池（zhugejin-sp-mou 票 00；用户 2026-12-05 的三条定义）。

    一个座位**一个池**——所有蓄力技的来源共用同一份点数，**不分技能、不分消耗**；
    上限（Y）是**派生量**（该座位存活实例里所有 ``SkillDef.charge`` 的 ``y`` 之和），
    故这里只存点数、不存上限。初值（X）同样派生：``_start`` 按 ``sum(x)`` 播种，运行期
    获得 / 失去蓄力技由 :meth:`~sgs.engine.game.Engine.grant_skill` / ``_skill_gone`` 调整。

    写入口唯一 = :meth:`~sgs.engine.game.Engine.gain_charge` / ``spend_charge``（同一条
    "不超过上限"的夹取判据）；变化落一条 ``charge_point`` delta（公开事实，投影
    ``PlayerPublic.charge_points`` 是 ``exclude``），座位卡显示「蓄力点：X/Y」，上限为 0
    （没有蓄力技）时组件不显示。**不进记录流的询问视图** ⇒ 47 条金录像逐字节不变。
    """

    charge_cap_halvings: int = 0
    """**蓄力点上限的减半次数**（mou-gong-zhi-mouliubei 票 03；用户 2026-12-06 裁 Q1）。

    上限仍是**派生量**（``Σy``），但可被效果修正：``cap = ceil(Σy / 2 ** k)``，``k`` = 本字段。
    牌面只出现「减半」（谋刘备【章武】②），故只存次数、不存通用比例；**实时重算**（02 票 Q1）：
    之后新获得蓄力技按新的 ``Σy`` 与同一个 ``k`` 再算，不需要重放减半动作。

    唯一写入口 = :meth:`~sgs.engine.game.Engine.reduce_charge_cap`（写后立刻把点数夹到新上限）。
    **不发 delta、不进 ``PlayerView`` / ``PlayerPublic`` / 记录流**（用户 02 票 Q2：不公开；
    上限本身已经显示在「蓄力点：X/Y」里），与 ``attack_range_bonus`` 同一条纪律。
    """

    charge_cap_bonus: int = 0
    """**蓄力点上限的加式修正**（bingshi-qi-dengai 票 03；势邓艾【屯田】③ 的首个载体，用户 2026-12-23 签）。

    上限仍是**派生量**，现在带两段修正：``cap = ceil(Σy / 2 ** k) + bonus``（``k`` = 上一个
    字段、``bonus`` = 本字段）。与 ``k`` 同姿态：座位级、**整局保留**、失去 / 失效蓄力技
    不回退；当前无蓄力技时 ``charge_capability`` 仍返回 ``None``（``None`` 的语义只是
    "没有蓄力技"，不因 bonus 而有池）；之后重新获得蓄力技时按那时的 ``Σy`` + 同一个 bonus
    再算。叠加次序：bonus **加在最终值上**（不参与减半；用户 2026-12-23 签 Q2/Q5）。

    唯一写入口 = :meth:`~sgs.engine.game.Engine.increase_charge_cap`（增量为正时只加上限；
    为负时同一道 ``min(points, cap)`` 把点数夹到新上限）。
    **不发 delta、不进 ``PlayerView`` / ``PlayerPublic`` / 记录流**（与 ``charge_cap_halvings``
    同一条纪律；上限本身由座位卡的「蓄力点：X/Y」显示）。
    """

    alive: bool = True
    death_time_skills_active: bool = False
    """死亡时技能窗口（票 10）：死者本人的技能在阵亡结算里**暂时**可解析。

    ``alive=False`` 仍在死亡入口立即落（胜负 / 距离 / 人数必须看见死者）；本字段只把
    "技能可解析"从"活着"里拆出来：死亡段在「阵亡时」空节点把它置真、在「失去技能」收尾
    置假（`DEATH_ON` / `DEATH_AFTER` 与官方弃牌 / 奖惩在窗口内）。窗口只对**当前死亡者**
    打开；先前死亡者在各自收尾已关窗，仍静默。

    读点只有 :func:`sgs.skills.resolve_instances` 的实例过滤（以及它的缓存键）；不发
    delta、不进投影 / 记录流——它不是可见状态，只是解析期的一次窗口。
    """
    markers: tuple[Marker, ...] = ()
    """座位身上的**标记实例**（票 06；用户 Q6 裁定）。

    按插入序（同种子逐字节复现）；同一 `(name, source_seat, source_skill_id)` 合并成一条。
    公开信息（显示在目标武将牌上），但**不进记录流**（投影 `exclude`），变化经
    ``marker_change`` delta 下发；阵亡清点在 :meth:`Engine.discard_dead_cards`（死亡弃牌
    同一钩子）。标记不是牌，故不在任何 ``Zone`` 里。
    """
    hand: list[int] = Field(default_factory=list)
    equip: list[int] = Field(default_factory=list)
    """装备区（一个整体区）；列表序 = 槽位枚举序（票 12 §Q2），每槽至多一张。"""
    judge: list[int] = Field(default_factory=list)
    """判定区（**先入在前**）；"最后置入"的读取端用 ``reversed()`` 表达（票 08 §8）。"""
    hero_cards: dict[str, HeroCardZone] = Field(default_factory=dict)
    """**武将牌上的牌**的全部放置区（M6 票 10；spec D14）：区键 → 区。

    区键 = 放置技能的**实例键** ``owner:skill_id``（``skills.hero_card_zone_key`` 是唯一
    派生处）：座位 = 这张武将牌的主人（扣牌的目标，可跨座位），键里的 ``owner`` = 放置技能
    的持有者。字典按插入序（同种子逐字节复现），空区**保留**（区键是技能的身份；牌被技能
    消费 / 被系统清掉之后区本身不删，再次放置进同一个键）。

    这些牌**不在手牌区**，故手牌数 / 手牌上限 / 拆顺的候选都自动不含它们（票面验收）。
    写入唯一入口 :meth:`Engine.place_on_hero_card`；回合末归还由
    :meth:`Engine.return_hero_card_zones` 按数据声明做；**失去技能**清"上"不清"旁"走
    :meth:`Engine._drop_hero_zones_of_lost_skill`（shan-baozuoci 票 01）；阵亡清区在
    :meth:`Engine.discard_dead_cards`。
    """
    @model_validator(mode="after")
    def _default_uid(self) -> "Player":
        """``uid`` 缺省 = 座位号（发牌时的初始身份；构造点不必逐处填）。"""
        if self.uid < 0:
            object.__setattr__(self, "uid", self.seat)
        return self

    chained: bool = False
    """是否横置（铁索连环）。

    U1-04 先落座位字段；**M5-03 接线**：写入唯一入口是 ``Engine.set_chained``（铁索连环的
    toggle 与属性伤害的"结算后立即重置"），每次变化发一条 ``chained_change`` delta。
    """
    flipped: bool = False
    """武将牌是否**背面朝上**（翻面；票 1 的翻面机制）。

    与 :attr:`chained` 是**两个独立状态**（规则集 13.1 / 13.3：横置管属性伤害连环、翻面管
    跳过回合，可以同时存在）。写入唯一入口 ``Engine.set_flipped``，每次变化发一条
    ``flipped_change`` delta。读点两处：回合环的"回合开始前"——背面朝上的角色在那里
    翻回正面，然后**整个回合被跳过**（规则集 13.2）；以及 AI 的【据守】打分器（票 22：
    已翻面 ⇒ 这次翻面是翻回正面、不跳回合 ⇒ 恒发动；正面 1 体力 ⇒ Pass）。
    """
    wine_active: bool = False
    """【酒】的"下一张【杀】+1"是否生效（M5-04 接线：出牌阶段的【酒】写入，回合末清空；
    每次变化发一条 ``wine_change`` delta）。"""
    wine_stacks: int = 0
    """本回合已经喝下、尚未兑现的【酒】**口数**（jie-lin-batch 票 02 的加法）。

    叠加口径（用户 2026-12-13 裁定）：**喝几口就加几点**——这一位是 **+N 的 N**，
    :attr:`wine_active` 只是它的布尔投影（``stacks > 0``）。写入口 = ``Engine.add_wine_stack``
    （每用一张【酒】+1）/ ``Engine.set_wine_active(False)``（兑现或回合末清零），两处都经
    ``Engine.set_wine_stacks`` 落一条 ``wine_change``（**口数不进记录流**：喝一口一条记录，
    回放按同一条动作流重算这一位 ⇒ 既有金录像逐字节不变）。
    **只影响下一张【杀】**：那张【杀】被使用时整笔兑现并清零（无论中不中），不留给再下一张。
    缺省 ``0`` ⇒ 旧录像 / 旧构造的 ``wine_active=True`` 仍按"一口"读（见 ``start_use`` 的
    兼容分支）。"""
    chouli_locks: tuple[int, ...] = ()
    """**【愁醴】禁用名单**：这个座位不能**主动使用**的实体牌 id（mo-caozhi 票 01 / FW03）。

    牌面（用户裁定 D5 / 「禁用的寿命」）：从手牌使用【愁醴】结算后回手并**加锁**；直到该
    使用者**实际使用一张与之花色相同的锦囊牌**才解除，或这张牌**进入手牌区和处理区之外
    的任一区域**时立即清除（对所有座位）。锁是「实体牌 ID × 使用者」的二维事实，故记在
    座位身上、读点按座位过滤——挂在牌上的标签（:class:`CardTagType`）是"这张牌如何"，
    表达不了"对谁禁用"。

    写入口三个，都在引擎侧（不进技能）：``Engine.lock_chouli``（回手时加）、
    ``Engine.unlock_chouli_suit``（同花色锦囊使用时按人解）、``Engine._clear_chouli_locks_of``
    （牌离开手牌 / 处理区时对全部座位清）。读点 = :func:`sgs.effects.check_forbidden`
    （原用途候选闸门；转化为素材**不**经过它 ⇒ D3）。**不发 delta**：与 ``wine_active``
    同姿态，回放按同一串动作重跑即可重建。
    """
    realm_id: str | None = None
    """**当前魔境**的效果定义 id（mo-realm 票 02；``None`` = 不在任何魔境里）。

    魔境是**引擎级状态**（用户 2026-12-15 裁定 Q3）：一个座位同时只能拥有**一种**魔境，
    后进入的**替换**先进入的（Q1 A / Q17：旧境按正常退境流程结束）；场上每名角色可以
    各持一种。进 / 退境与替换**只有一个写入口**：:meth:`~sgs.engine.Engine.enter_realm` /
    :meth:`~sgs.engine.Engine.leave_realm`，副作用由那条效果定义的
    :attr:`~sgs.skills.catalog.SkillDef.realm` 声明。它**取代**旧的 `in_realm` 布尔与
    「鸷烈境」标记（只留引擎一套事实，不再双份同步）。

    魔境的**效果**由 :func:`~sgs.skills.resolve_instances` 读本字段产出（
    ``SkillSourceKind.REALM``）：幽思境的回合末收益、鸷烈境②③因此走现有同时机队列。
    它**不随技能失去 / 失效消失**（用户裁定 B5：魔境是角色独立状态）。
    **不发 delta**：回放按同一串动作重跑即可重建；状态条 / 常驻层由
    ``sgs_web.projection`` 现算（见 :attr:`realm_order`）。
    """
    realm_order: int = 0
    """**入境序号**（mo-realm 票 02；``0`` = 不在魔境里）。

    取自 :attr:`~sgs.state.GameState.realm_seq` 的**全局递增**计数：同一时刻不同座位的
    魔境因此可比先后。用途 = 常驻特效的全局单槽（用户 2026-12-15 裁定 Q2 A）：只显示所有
    仍在生效的魔境里**入境序号最大**的那一份，它结束时回落到仍在生效、次大的那一份。
    本票只提供**投影数据**（魔境 id + 入境序号 + 名字），切换逻辑在前端票 05。
    退回 ``None`` 时归 0（不复用旧号：下一次入境取新号）。
    """
    club_use_exempt: bool = False
    """**本回合**使用♣牌无距离与次数限制（mo-caozhi 票 01；【维清】②的修饰段）。

    用户裁定 A5：翻面后获得**本回合独立持续标签**——随后失去技能 / 技能失效**不撤销**，
    实际回合结束清理。故它和 ``zhaxiang_active`` 一样记在**座位**上而不挂在技能实例的
    修饰器链上（挂在实例上的修饰器会随技能失去一起消失）。

    读点两处，都在 :mod:`sgs.effects.actions`：``check_count``（次数上限豁免）与
    ``check_targets``（距离 / 攻击范围豁免），判据 = 本字段 ∧ ``card.suit == "club"``。
    **不含禁用**：被锁的【愁醴】仍不能主动使用（用户裁定 A5「禁用照查」）。
    清理点 = :meth:`Engine._clear_turn_effects`（作用域 ``TURN``，对所有座位逐个清）。
    **不发 delta、不进投影**：回放按同一串动作重跑即可重建。
    """
    sealed_zones: tuple[str, ...] = ()
    """被**废除（封印）**的**槽位**（lei-batch 票 02 立、lukang-mobile 票 03 改成逐槽）。

    取值是 :data:`SEALED_SLOT_IDS` 的闭集（7 个）：判定区 ``judge_1`` / ``judge_2`` /
    ``judge_3`` + 装备区 ``weapon`` / ``armor`` / ``horse_offense`` / ``horse_defense``。
    **没有** ``judge`` / ``equip`` 两个"整区"取值——它们只是读取面的兼容名
    （:func:`judge_zone_sealed` / :func:`equip_zone_sealed`，= 该区的槽全被封）。

    写入**唯一入口**是 ``Engine.abolish_slots`` / ``Engine.restore_slots``：**一次调用 =
    一个废除事件**（雄乱 = 7 槽、决堰 = 1～2 槽）；废除 = 先把这些槽里的牌强制弃置
    （进弃牌堆、``MoveReason.DISCARD``，按来源区分组搬牌），再落这些位；恢复 = 去掉这些位。

    读点（三条系统规则，`Engine` 与 :func:`~sgs.effects.check_targets` 各一半）：
    装备区 / 对应槽位封印 ⇒ 该角色不能**使用**装备牌、也不能把牌**置入**它；
    判定区封印 ⇒ 它不是延时锦囊的合法目标（【闪电】转移时越过它）。

    **网页看得见**（lei 票 05）：投影面 ``PlayerPublic.sealed_zones`` 照搬这一位，座位卡的
    判定 / 装备区据此叠红色禁止角标（``tools/sgs_web/static/seat-view.js``）。**仍不发
    delta**（lei 票 05 复核后的二选一）：投影每次从状态重算，记录流不含投影；"废除"那一串
    弃牌移动照常进记录流，回放按动作重跑即可重建——按"网页要画封印图标就补 delta"的旧
    承诺因此不再成立，no-leak 八类也不用为此多登记一行。
    """
    luoyi_active: bool = False
    """【裸衣】的"本回合【杀】/【决斗】伤害 +1"是否生效（M6 票 01）。

    写入唯一入口 ``Engine.set_luoyi_active``（许褚的摸牌阶段写入、回合末清空）；读点是
    :func:`sgs.skills.phase_body._luoyi_damage_bonus` 的 ``DAMAGE_BASE_AMOUNT`` 回调。
    **不发 delta**：与 ``wine_active`` 不同，目前没有任何 JSON 读者（网页座位卡不读它、
    记录流不写它），回放按同一条 ``SKILL_ACTIVATION`` 动作重跑即可重建；等出现 UI 读取方
    时再补 ``luoyi_change`` delta（同时要登记 no-leak 判据）。
    """
    luoyi_until_next_turn: bool = False
    """界【裸衣】的"直到你的下个回合开始【杀】/【决斗】基础伤害 +1"是否生效（M6 票 14）。

    与标准版【裸衣】（``luoyi_active``）**分字段**：两者作用域不同——标准版到**本回合结束**，
    界版到**你的下个回合开始**（§十九 L2051–L2055），故不能共用"回合末清空"的清理点。
    写入唯一入口 ``Engine.set_luoyi_until_next_turn``（界许褚的摸牌阶段写入）；清理点 =
    该座位自己的 ``TURN_START``（:meth:`Engine._turn_start`）——那正是"你的下个回合开始"。
    读点是 :func:`sgs.skills.phase_body._jie_luoyi_damage_bonus` 的 ``DAMAGE_BASE_AMOUNT``
    回调。**不发 delta**：与 ``luoyi_active`` 同姿态（没有 JSON 读者，回放按同一条
    ``SKILL_ACTIVATION`` 动作重跑即可重建）。
    """
    zhichi_active: bool = False
    """陈宫【智迟】的"本回合【杀】/普通锦囊对陈宫无效"是否生效（yijiang-2011-chengong-masu 票 01）。

    写入唯一入口 ``Engine.set_zhichi_active``（【智迟】的 ``DAMAGE_AFTER_TAKE`` 强制钩子写）；
    清理点 = :meth:`Engine._clear_turn_effects`（作用域 ``TURN``——伤害发生所在的**那个回合**
    结束时清，**对所有座位**逐个清，不是只清回合角色：智迟只能在别人的回合里挂上）。
    读点两处：``ModifierPoint.EFFECTIVENESS`` 的修饰器回调（目标级无效）与网页座位标签
    ``sgs_web.projection._zhichi_badge``（「智迟」chip）；``PlayerPublic.zhichi_active``
    另外把它给 AI 的 ``_damage_to`` 读（票 01 Q10）。**不发 delta**：与 ``luoyi_active``
    同姿态（回放按同一条 ``SKILL_ACTIVATION`` 动作重跑即可重建；网页标签是派生式投影）。
    """
    shuangxiong_judge_color: Color | None = None
    """【双雄】本回合"判定结果的颜色"（huo-wolong-yanliang 票 02 的唯一写入口面）。

    ``None`` = 本回合没有【双雄】的延时类效果；红 / 黑 = 已发动且判定结果的颜色。牌面：
    「摸牌阶段，你可以改为进行一次判定，然后你获得此判定牌。若如此做，**本回合**你可以将
    任意一张与判定结果**颜色不同**的手牌当【决斗】使用」。

    写入唯一入口 :meth:`Engine.set_shuangxiong_judge_color`（双雄自己的判定帧出栈后写）；
    清理点 = :meth:`Engine._clear_turn_effects`（作用域 ``TURN``）。读点是
    :func:`sgs.skills.phase_body._shuangxiong_candidate` 的 ``CANDIDATES`` 回调。
    **不发 delta**：与 ``luoyi_active`` 同姿态——判定牌本身已经进记录流（技能自己的
    判定），颜色由它派生，回放按同一条 ``SKILL_ACTIVATION`` 动作重跑即可重建。

    **已知偏离**（账本 06 §5.1 有行，用户 2026-11-06 裁）：这一位与**座位**绑定、不随技能
    实例消失，但**候选入口**仍由双雄实例的 ``CANDIDATES`` 修饰器提供 ⇒ 失去技能后入口随之
    消失。《三国杀规则集》第二章 L195 的例（「失去其所有武将技能，但是〖双雄〗的延时类效果
    依然能执行」）要求的是"入口也不消失"，本仓没有那种原语（架构缺口见
    `.scratch/huo-wolong-yanliang/issues/06-skill-instance-decoupled-candidate-source.md`）。
    """
    card_use_counts: dict[str, int] = Field(default_factory=dict)
    """本回合各**计数键**的已用次数；该座位自己的 ``TURN_START`` 重置（票 07 §6）。

    只存总已用次数：额定 / 额外两个上限记在行为表里，M1 的判定只用总数（票 07 §6）。
    键通常是牌型 id，也可以是行为表声明的**共用键**（M5-02：普通【杀】/ 火【杀】/
    雷【杀】共用 ``"slash"``）；读写的唯一真源是 ``CardBehavior.count_key``。
    """
    slash_in_play_phase: bool = False
    """本回合**出牌阶段内**是否使用或打出过【杀】（M6 票 03 的【克己】）。

    写在**当前回合角色自己的出牌阶段**里（``Engine.start_use`` 的"使用"与
    ``Engine.play_card`` 的"打出"两个入口）：判据是牌面事实（``is_slash``，火 / 雷 /
    转化 / 虚拟【杀】同族）∧ ``state.phase is Phase.PLAY`` ∧ ``source == state.turn_seat``。
    复位点是 :meth:`Engine._phase_play_start`（每个出牌阶段开始时清掉，被【乐不思蜀】
    跳过时也清），故"本阶段"的作用域不跨回合。

    **不发 delta**：与 ``luoyi_active`` 同姿态——没有 JSON 读者，记录流里的使用 / 打出
    动作已足以在回放时重建它。
    """
    zhaxiang_active: bool = False
    """界黄盖【诈降】的"本阶段"效果是否生效（M6 票 17；§十九 L2164–L2167）。

    牌面："然后若此时是你的出牌阶段，你本阶段：使用红色【杀】无距离限制且不能被【闪】
    响应、使用【杀】的次数上限 +1。"写入唯一入口 ``Engine.set_zhaxiang_active``（诈降的
    ``LIFE_DECREASE_AFTER`` 钩子在"此刻是我的出牌阶段"时置位）；**清理点 = 出牌阶段结束**
    （:meth:`Engine._phase_play_end`，``_phase_play_start`` 再兜一次）——与
    ``slash_in_play_phase`` 的"阶段起点复位"不同："本阶段"的效果必须在阶段**结束**就消失，
    否则别人的回合里被"借刀杀人"被迫使用的【杀】会错误地吃到这三条加成。

    读点是 :mod:`sgs.skills.life_after` 的三条回调（``TARGET_RANGE_EXEMPT`` / ``COUNT_LIMIT`` /
    ``USE_AFTER_DESIGNATE_TARGET`` 的帧标签）。**不发 delta**：与 ``luoyi_active`` 同姿态。
    """
    shanjia_no_distance: bool = False
    """曹纯【缮甲】的"本阶段使用牌无距离限制"是否生效（caochun-jie-wolong 票 01）。

    牌面（用户素材，逐字）："…若你未以此法失去过锦囊牌，你此阶段使用牌无距离限制。"
    写入唯一入口 :meth:`Engine.set_shanjia_no_distance`（缮甲的 effect 在条件成立时置位）；
    **清理点 = 出牌阶段结束**（:meth:`Engine._phase_play_end`，``_phase_play_start`` 再兜一次）
    ——与 :attr:`zhaxiang_active` **同一作用域、同一套清理点**（"本阶段"必须在阶段结束就消失，
    否则别人的回合里被【借刀杀人】逼出的【杀】会错误地吃到无距离）。

    读点 = 同一条 ``SkillDef`` 上的 ``Modifier(TARGET_RANGE_EXEMPT)`` 回调（``ctx.owner ==
    ctx.subject`` 且本字段为真 ⇒ 追加全体存活座位）。**不发 delta**：与 ``zhaxiang_active``
    同姿态（没有 JSON 读者，回放按同一次发动重建）。
    """
    yilie_count_bonus: int = 0
    yilie_cancel_draw: bool = False
    """陈武董袭【毅烈】的两个"本阶段"事实（背水批·票 01；用户录入的 OL 文本）。

    牌面（逐字）："出牌阶段开始时，你可以选择一项：1.本阶段使用【杀】的次数上限+1；
    2.当你本阶段使用【杀】被其他角色的【闪】抵消时，你摸一张牌；背水：你失去1点体力。"
    ⇒ ``yilie_count_bonus`` = ①（读点 = 同一条 ``SkillDef`` 上的 ``Modifier(COUNT_LIMIT)``）、
    ``yilie_cancel_draw`` = ②（读点 = 接缝 ``SLASH_CANCELED``）。背水 ⇒ 两位都置。
    写入唯一入口 :meth:`Engine.add_yilie_count_bonus` / :meth:`Engine.set_yilie_cancel_draw`。

    **为什么是座位字段而不是 ``skill_state`` 的阶段位段**：这两个事实由
    ``PHASE_PLAY_START`` 上的钩子写入，而该钩子一提问就挂起、续跑会**重入**
    ``_phase_play_start``——那一步的复位段（``reset_phase_skill_state`` 按
    ``_PHASE_STATE_MASK`` 清）会把阶段位段**每次重入都抹掉**。故清理点只设在
    :meth:`Engine._phase_play_end`（"本阶段"的右界）＋ ``_clear_turn_effects`` 兜底，
    ``_phase_play_start`` 一个字都不动（与【奇谋】/【决堰】同姿态）。

    背水的代价段（失去体力）可能把操作者打进濒死甚至阵亡；这两个位必须先于代价帧的结算
    落下（``sgs.skills.beishui.run_beishui`` 的"同一 pass"）。**不发 delta**：与
    ``zhaxiang_active`` 同姿态。
    """
    mou_wusheng_target: int | None = None
    """谋关羽【武圣】②的**本阶段**选定角色（mou-gong-neng-zhangliao-guanyu 票 04）。

    牌面「出牌阶段开始时…你获得以下效果直至此阶段结束」——三项效果都按这个座位收窄
    （对其出【杀】无距离 / 无次数、指定其为目标后摸两张、三张之后把它移出目标池）。
    写入唯一入口 = :meth:`Engine.set_mou_wusheng_target`；清理点 = 该座位的
    ``_phase_play_end``（"本阶段"的右界）与 ``_clear_turn_effects`` 兜底。
    **不发 delta**（与 ``yilie_*`` / ``xiongluan_target`` 同姿态：没有 JSON 读者，
    回放按同一次发动重建）。
    """
    mou_wusheng_slash_count: int = 0
    """本阶段**已经对其使用过几张【杀】**（"三张之后不再成为目标"的计数器）。

    写入唯一入口 = :meth:`Engine.note_mou_wusheng_slash`（``USE_ON_USE`` 的钩子调；
    用户 2026-12-09 把它从 B5 挪到 B2「使用时」——【义绝】取消不掉"已经用出去"）；
    与 :attr:`mou_wusheng_target` 同一条清理点。**不发 delta**。
    """
    wumo_use_turn: int = 0
    """魔·关羽【武魔】②的**本回合使用序号**所属的 :attr:`GameState.turn_seq`（mo-guanyu 票 01）。

    与 :attr:`wumo_use_count` 成对：序号按**每个角色回合**重计，懒复位（回合序号变了就归零）。
    写入点 = :func:`sgs.skills.hero_mo_guanyu._wumo_note_use`（``USE_ON_USE`` 的簿记段）；
    **不发 delta**（与 ``mou_wusheng_*`` 同姿态：回放按同一串动作重建）。
    """
    wumo_use_count: int = 0
    """本回合**已经以此法使用过几张【杀】**（【武魔】②的序号；每个角色回合从 0 重新数）。

    **一级起记**：即使等级 1 也累计；只有"使用时已达二级"的第 2 张才在整次结算结束后摸 1
    （用户 2026-12-15 签 Q4=A）。打出不计（本字段只由 ``USE_ON_USE`` 写）。
    """
    shejian_slash_card: int | None = None
    shejian_slash_targets: tuple[int, ...] = ()
    """群英包·「锋势」祢衡【舌剑】的「正在结算的舌剑之【杀】」标记（qunying 票 05）。

    ``shejian_slash_card`` = 那一张**纯虚拟雷【杀】**的 ``card_id``（``None`` = 没有在结算的）。
    ``shejian_slash_targets`` = 它在「成为目标后」定下的目标集合（含被【流离】转来的新目标）。

    两个字段只服务两件事：① 给这张【杀】的每个目标打「无视防具」的逐目标帧标签
    （``Tag.ARMOR_IGNORED``，技能自己的 ``USE_AFTER_BECOME_TARGET`` 钩子写）；② 在**真正
    询问【闪】的那个窗口**里，只对"这张【杀】的目标"追加舌剑的 supply 候选
    （``CANDIDATES`` 回调读它）。

    **不能用 ``-1`` 当哨兵**：纯虚拟牌的 ``card_id`` 是**负数**（`CardRef.is_virtual` 的判据），
    用负哨兵会把"正在结算的那一张"读成"没有"。

    生命周期是**派生式**的：建卡时写（主动入口在段机里、提供者入口在交付前），
    ``RESOLVE_AFTER_END`` 的强制钩子清回 ``-1`` / ``()``。**不发 delta、不进投影 / 记录流**
    （与 ``lianying_*`` 同姿态；回放按同一次使用重建）。纯虚拟牌的 id 由
    :func:`~sgs.skills.virtual.pure_virtual_card` 按牌堆张数派生，两次使用在牌堆张数相同
    时会得到同一个 id —— 故标记必须**用完即清**，不能靠"id 唯一"来区分两次使用。
    """
    lianying_unlimited_after: int = -1
    lianying_chain_after: int = -1
    """群英包·「锋势」陆逊【连营】的两条「本回合使用的下一张牌」待生效位（qunying 票 01）。

    取值 = **触发那一刻**的 :attr:`used_or_played_ever`；``-1`` = 没有待生效的位。
    牌面：「你的手牌数变化后若与你体力值相同，你本回合使用的**下一张牌**无距离与次数限制 /
    装备区的牌数量相同：你本回合使用的下一张牌**指定目标时**，令所有目标进入连环状态」。

    **为什么存序号而不是布尔**：① 的触发常常发生在**某张牌自己的使用结算途中**（手牌 →
    处理区 也是"手牌数变化"，那个移动就在 ``USE_CHOOSE_TARGET`` 步里）。若只存布尔，同一
    张牌的「指定目标时」（``USE_DESIGNATE_TARGET`` 在 L4.3，晚于那次移动）会把它当场兑现
    ——既把它的目标连环了，又让这次待生效位凭空消失。判据 = "这一次使用的序号**大于**置位
    时记下的序号"，故触发它的那张牌自己不算"下一张"，且新增一次使用（``start_use`` 先把
    :attr:`used_or_played_ever` +1）即可兑现。**打出不算使用**（``play_card`` 也 +1 序号，
    但它没有 USE 帧、不会兑现，故"下一张**使用**的牌"这条读法与 Q6 一致）。

    写入方 = 【连营】的两条 ``MOVE_AFTER`` 强制钩子；兑现 / 清理 = 它的
    ``USE_DESIGNATE_TARGET`` 强制钩子（只清"序号已过"的那一条）；回合末由
    :meth:`Engine._clear_turn_effects` 把两条都兜底复位。**不发 delta、不进投影**：
    与 ``luoyi_active`` 同姿态（没有 JSON 读者，回放按同一次移动重建）；座位卡上的
    「连营下一张牌：…」标签由 ``sgs_web.projection`` 读这两个字段现算。
    """
    tianyi_won: bool = False
    tianyi_lost: bool = False
    """太史慈【天义】的"本阶段"拼点结果（huo-taishici-xunyu 票 01；两条互斥的座位布尔）。

    ``tianyi_won`` = 拼点**赢**（三条加成生效：次数上限 +1 / 无距离限制 / 目标数上限 +1）；
    ``tianyi_lost`` = **没赢**（平点也算没赢）⇒ 本阶段不能**使用**【杀】（仍可**打出**）。
    两个都为假 = 本阶段尚未发动。

    写入唯一入口 ``Engine.set_tianyi_state(seat, won)``；**清理点 = 出牌阶段结束**
    （:meth:`Engine._phase_play_end`，``_phase_play_start`` 再兜一次）——与
    ``zhaxiang_active`` 同一作用域（牌面写"然后你本阶段根据拼点结果获得对应效果"）。
    读点是 :mod:`sgs.skills.active` 的三条修饰器回调。**不发 delta**：与
    ``zhaxiang_active`` 同姿态（没有 JSON 读者，回放按同一次拼点重建）。
    """
    damage_dealt_this_turn: bool = False
    """本回合是否**造成过伤害**（M6 票 06 的【诛害】判据：§十九 L2127–L2129）。

    写入唯一入口 :meth:`Engine.note_damage_dealt`（伤害数值定稿且 > 0、未被防止、
    有来源时由伤害帧调一次）；作用域 = **本回合**，回合末由
    :meth:`Engine._clear_turn_effects` 把所有座位的这一位清掉。判据是"本回合**造成过**
    伤害"而不是"最近一次伤害的来源"，故一次成立即保持到回合末。

    **不发 delta**：与 ``luoyi_active`` 同姿态——没有 JSON 读者，回放按同一条伤害结算
    重建（本字段不进记录流）。
    """
    damage_taken_this_turn: int = 0
    """本回合**受到过几次伤害**（jushou-lusu 票 01 的【矢北】判据；用户 2026-11-08 签 Q2）。

    ``damage_dealt_this_turn`` 的**镜像**（M6 票 06 的【诛害】）——同一文件、同一复位点，
    只换了三件事：记的是**挨打**那一侧、用**计数**而不是布尔（【矢北】要分"第 1 次 / 第
    ≥2 次"两档），并**去掉「有来源」**这一条（【闪电】一类无来源伤害照样是"受到伤害"）。

    写入唯一入口 :meth:`Engine.note_damage_taken`（伤害数值定稿且 > 0、未被防止时由
    :func:`~sgs.engine.steps.damage_finalize_amount` 调一次，**每个伤害事件 +1**，不是逐点）；
    作用域 = **本回合**（谁的回合都算）：回合末由 :meth:`Engine._clear_turn_effects` 把所有
    座位的这一位清零。**不发 delta**：没有 JSON 读者，回放按同一条伤害结算重建。
    """
    damage_taken_ever: bool = False
    """**本局游戏中**是否受到过伤害（shiji-zhi 票 03；神郭嘉【天翊】的觉醒条件）。

    与 :attr:`damage_taken_this_turn` **同一条写点、同一条判据**（:meth:`Engine.note_damage_taken`
    在数值定稿且 > 0、未被防止时写），唯一差别是**永不复位**：不进
    :meth:`Engine._clear_turn_effects` 的清理清单，整局只为真。护甲吸收也算（写点在护甲扣减
    之前）；无来源伤害（【闪电】一类）照样算；一次 2 点伤害只记"受过"，不计数。

    **不发 delta、不进投影**：没有 JSON 读者（伤害事件本身是公开记录、可重建），故
    47 条金录像逐字节不变；它也不进 ``PlayerView`` / ``PlayerPublic``（信息通道不变）。
    """

    xinhan_damage_points: int = 0
    """锋·关羽【心汉】的**本局累计造成伤害点数**（feng-guanyu 票 06；用户 2026-11-20 裁"技能侧"）。

    写点是心汉**自己的**强制簿记钩子（``DAMAGE_AFTER_DEAL``，``bookkeeping=True``）：
    条件 = 帧的**来源**是持有者 ∧ ``amount > 0`` ∧ 未 ``PREVENTED``，效果 = ``+= amount``
    ——**不**新增引擎侧整局计数（用户裁定省掉那张框架票）。口径：数**点数**、只看
    **你造成**的（无来源伤害不算）、护甲吸收算全额（``amount`` 是全额）、被防止不算。

    **已记录的偏离**（`06` 账本行提案）：心汉被「非锁定技失效」期间它的钩子不派发 ⇒ 该期间
    的伤害 / 回复不计入；失去心汉期间同理。整局保留、失去 / 重新获得不清零。
    **不发 delta、不进投影**。
    """

    xinhan_recover_points: int = 0
    """锋·关羽【心汉】的**本局累计回复体力点数**（feng-guanyu 票 06；与上一条同姿态）。

    写点 = 心汉的 ``RECOVER_AFTER`` 簿记钩子：条件 = 回复的是持有者 ∧ 实际回复量 > 0，
    效果 = ``+=`` 帧私有 ``RECOVERED_AMOUNT_KEY``（**实际**回复量，被体力上限夹过的那一份）。
    **不发 delta、不进投影**；整局保留。
    """

    caozhi_damage_points: int = 0
    """界曹植【成章】的**本局累计伤害点数**（造成 + 受到；yijiang-2011-caozhi 票 02）。

    写点是【成章】自己的两条**簿记钩子**（``DAMAGE_AFTER_DEAL`` 的来源是我 /
    ``DAMAGE_AFTER_TAKE`` 的目标是我，均 ``forced=True, bookkeeping=True``）：条件 =
    ``amount > 0`` ∧ 未被防止，效果 = ``+= amount``——与【心汉】同一条"技能侧计数、
    不开引擎侧整局计数"的裁定（`06` R5）。口径：数**点数**（一次 2 点伤害记 2）、
    护甲吸收算全额、被防止不算；整局保留、失去 / 重新获得成章不清零。

    读者只有【成章】的觉醒条件与座位标签「成章：N」（``tools/sgs_web/projection.py``）。
    **不发 delta、不进投影**（与 ``xinhan_damage_points`` / ``damage_taken_ever`` 同一姿态：
    记录流可由伤害事件重建），故加这一格不改任何既有基准。
    """

    used_or_played_ever: int = 0
    """**本局游戏中**使用或打出牌的**张数**（框架票 03；骆统【勤政】的 X）。
    与 :attr:`damage_taken_ever` 同一姿态的**整局**座位事实（两者都是"本局累计、永不复位、
    不发 delta"），差别只在记的是**计数**：谁多用一张就 +1，没有上限、没有复位点。

    写点是**全牌入口** ``Engine.start_use``（使用：真牌 / 转化产物 / 纯虚拟产物）与
    ``Engine.play_card``（打出）——两入口互斥 ⇒ 一次动作恰好 +1（用户 2026-11-14 签
    Q5 = 「只数真实动作、多源转化算 1」：一次多源转化仍是一个 ``start_use``，故记 1 张）。
    **不数**弃置 / 摸牌 / 判定 / 重铸 / 装备置入：它们走别的入口（``move_in_frame`` /
    ``start_reforge``），一条都不经过上面两处。

    **不发 delta、不进投影**：与 :attr:`damage_taken_ever` 同一条既有惯例——没有 JSON 读者
    （使用 / 打出事件本身是公开记录），回放按同一批动作重新跑引擎即可重建；故 47 条金录像
    逐字节不变，``PlayerView`` / ``PlayerPublic`` 的信息通道也不变。
    """
    taoxin_selected_ever: int = 0
    """**本局游戏中**被【挑衅】选择过的角色**人次**（mou-jiangwei 票 01；谋姜维【志继】的条件）。

    与 :attr:`used_or_played_ever` 同一姿态的**整局**座位事实（本局累计、永不复位、
    不发 delta、不进投影 / 记录流）。

    写点 = 谋姜维【挑衅】① 的提交点：一次发动选了 N 名角色 ⇒ ``+= N``（**人次**：同一角色
    被选两次算两次 —— 用户 2026-12-08 签 D1-1）；条件只判 ``>= 4``，故值不需要精确到很大。
    读点 = 【志继】的觉醒条件（"若你发动'挑衅'选择过至少四名角色"）。

    **不发 delta、不进投影**：与上面几条同一惯例——"选了哪几名角色"本身是公开的询问答案，
    回放按同一批动作重跑即可重建。
    """

    lost_equipment_ever: int = 0
    """**本局游戏中**从装备区失去过的**牌数**（caochun-jie-wolong 票 00；曹纯【缮甲】的 X）。

    与 :attr:`used_or_played_ever` 同一姿态的**整局**座位事实（本局累计、永不复位、不发
    delta、不进投影 / 记录流）。

    写点 = **唯一搬牌原语** :func:`sgs.effects.primitives.move_card`：``from_zone.zone is
    Zone.EQUIP`` ⇒ ``+= len(cards)``（判据只看来源区，**去向 / 原因 / 操使者都不看**）。
    弃置 / 顶替 / 被获得 / 交给 / 被使用或打出 / 被置于武将牌上 / 被废除槽位 / 置于牌堆顶 /
    跨座位置入另一个装备区全算；**进入**装备区不算。阵亡清区与行殇（死者侧的直调
    ``move_card``）同样计入——那两条的**技能派发**缺口是既有裁定（票 33 / 行殇 Q2），
    计数事实不复制那个缺口（票 00 §0 F2）。

    **不发 delta、不进投影**：与 :attr:`used_or_played_ever` 同一条既有惯例——装备区的变动
    本身是公开记录，回放按同一批动作重跑引擎即可重建；网页画的是技能标签（「缮甲：X」，
    由 ``sgs_web.projection`` 现算），不是这个计数器。
    """
    near_death_entries: int = 0
    """神姜维【神霈】的 X：**本局进入濒死状态的次数**（shiji-yan-shenjiangwei 票 01；用户
    2026-12-04 签 Q11 = "技能侧计数"）。

    与 :attr:`xinhan_damage_points` 同姿态的**整局**座位事实（本局累计、永不复位、不发
    delta、不进投影 / 记录流）：写点是神霈**自己的**簿记钩子
    （``Hook(NEAR_DEATH_ENTER, …, forced=True, bookkeeping=True)``，条件 = 濒死的是持有者，
    效果 = ``+= 1``），**不**新增引擎侧整局计数。

    口径（Q11 + 用户三条注意）：濒死帧第一步派发本时机、簿记段先跑 ⇒ 可放弃段读到的 X
    **已含这一次**；神霈失效 / 失去期间它的钩子不派发 ⇒ 该期间的濒死不计数；整局保留，
    失去 / 重新获得不清零。**已记录的偏离**见 ``06``（§5「程序化约定与偏离一手」）L7。
    """

    wuyi_names: tuple[str, ...] = ()
    """【武翊】的 X：**从手牌**使用 / 打出的基本牌**牌名**（去重、整局累计；bingshi-jie 票 01）。

    取值 = 牌名 id，只可能是四个：``"slash"``（**族**：普通 / 火 / 雷 / 转化 / 纯虚拟产物
    一律并入，用户 2026-11-18 签 Q1 = A）、``"dodge"`` / ``"peach"`` / ``"wine"``
    （其余基本牌按 ``CardRef.type``）。插入序 = 首次出现的次序（同种子逐字节复现）。

    写入唯一入口 = :mod:`sgs.skills.active` 的武翊计数钩子（``USE_ON_USE`` / ``PLAY_ON_PLAY``，
    条件 = 持有者本人 ∧ 帧上的 ``from_hand`` ∧ 牌面大类是基本牌）：**不**在
    ``Engine.start_use`` / ``play_card`` 里写（那是一对共享入口，框架票 03 的口径），
    故「从手牌」``from_hand`` 这一条判据由技能侧读，引擎不新增写点。转化牌按
    ``from_hand`` 的既有判据（来源牌里有一张在手牌即算）、纯虚拟牌恒不算。

    **失去 / 重新获得技能不清零**（用户 2026-11-18 签 Q9 = 不清零）：与
    :attr:`used_or_played_ever` 同姿态的**座位**事实，不随实例存亡。**不发 delta、
    不进投影**：X 由公开的使用 / 打出事件可推，网页读它只为画座位标签
    （``sgs_web.projection`` 的 ``BADGE_PROVIDERS``）。
    """
    cui_feng_plays: int = 0
    """【摧锋】的 X：**本回合所有角色打出【杀】的次数**（bingshi-jie 票 01）。

    写入唯一入口 = :mod:`sgs.skills.hero_bingshi` 的 ``PLAY_ON_PLAY`` 簿记钩子（条件 =
    牌面是【杀】**族**，**不**自校持有者——派发环逐座位各问一次，故这一条看得见全场每一张
    打出的【杀】）；复位 = 同一条声明的 ``TURN_START`` 簿记钩子清 0（作用域 = 一个回合，
    额外回合各有一份）。**不**在 ``Engine.play_card`` 里写：那是全牌共享入口（E2 口径），
    技能自己的计数不走它。

    **动态**（用户 2026-11-18 确认 Q7）：每次伤害现读，故决斗拼杀过程中打出的【杀】也算。
    **不发 delta**：没有 JSON 读者，回放按记录流里同一批打出事件重建。
    """
    cui_feng_duel: int | None = None
    """【摧锋】**本次使用**的渠道牌 id：那张"伤害值 +X"的纯虚拟【决斗】（bingshi-jie 票 01）。

    写入 = 摧锋的提交点（``start_use`` 之前落位）；读取方 = 同一条声明的
    ``DAMAGE_BASE_AMOUNT`` 修饰器——**卡牌级**：只认 ``ctx.card.card_id`` 与记录一致，
    **不**要求 ``ctx.owner == ctx.subject``（用户注意 2：决斗双方都吃 +X，赵云输掉时对方
    造成的那点同样加；样板 = 马云騄【凤魄】② 的 ``fengpo_bonus``）。
    清理 = ``RESOLVE_AFTER_END`` 清扫钩子（被【无懈可击】抵消 / 伤害被防止也要清）。
    **不发 delta**：与 :attr:`fengpo_bonus` 同姿态。
    """
    jijiang_locked: bool = False
    """【激将】的**机械锁**：本座位主动发动过、且此后还没**使用或打出**【杀】（票 20）。

    牌面（官网逐字）：「你可以令其他蜀势力角色选择是否打出一张【杀】（视为由你使用或
    打出）」——不限次数。用户 2026-11-09 的防卡死裁定（逐字：「每次发动时立刻禁止再次
    发动，直到你使用或打出一张杀为止」）把它收成一位按座位的布尔。

    作用域**只**是「出牌阶段主动发动」这条新路（:data:`sgs.skills.lord_request.
    JIJIANG_USE_FLOW`）：被动窗口（南蛮 / 决斗等需要**打出**【杀】的地方）既不查也不置
    （用户逐字：「这个锁只防止出牌阶段内主动发动激将，如果是被动响应使用/打出杀则不影响」）；
    【护驾】没有这一位（不能主动使用 / 打出【闪】⇒ 无卡死风险）。

    写入/清除的唯一入口 = :mod:`sgs.skills.lord_request` 的两处：置点 = PLAY 发动**开始
    问第一个盟友之前**；清点是三条 ``Hook``（``USE_ON_USE`` / ``PLAY_ON_PLAY``，条件 =
    牌名是【杀】族 ∧ 来源是持有者；``PHASE_PLAY_START``，条件 = 持有者自己的新出牌阶段
    开始）——条件门因此能被 ``tests/test_hero_catalog.py::_owner_probes`` 看见，而不是在
    效果体里手清。

    **不发 delta**：与 :attr:`damage_taken_this_turn` 同一条既有惯例——它是"这条技能还能
    不能再点"的座位事实，没有 JSON 读者；回放按同一条 ``SKILL_ACTIVATION`` 动作 + 记录流里
    的使用 / 打出事件重建，故 47 条金录像逐字节不变。
    """
    play_phase_last_card: CardRef | None = None
    """**本出牌阶段**自己**使用**的最后一张牌（jushou-lusu 票 01 的【渐营】判据；Q1 签）。

    写入唯一入口 :meth:`Engine._note_play_phase_card`（``start_use`` 入口；**打出不算**，
    故 ``play_card`` 不写）。判据与 ``slash_in_play_phase`` 同一组：``is_own_play_phase``
    成立才写（回合外的响应、别人的回合都不算）。复位点 = :meth:`Engine._phase_play_start`
    （被【乐不思蜀】跳过时也复位），故"本阶段"的作用域不跨回合。

    与:attr:`play_phase_previous_card` 是**一对**：``start_use`` 里先 ``previous ← last``、
    再 ``last ← 本张``（**旋转**），【渐营】的钩子在 ``USE_ON_USE`` 派发时读 ``previous``。
    分两格而不是一格，是因为写入点在**压 USE 帧之前**（``game.py`` 的 ``start_use``）：
    只留一格时钩子会读到"自己"，比较恒成立。**不发 delta**：与 ``slash_in_play_phase``
    同姿态（记录流里的使用动作已足以重放重建）。
    """
    play_phase_previous_card: CardRef | None = None
    """**本出牌阶段**自己使用过的**上一张**牌（【渐营】比较的左侧；见上一条字段）。

    生命周期与:attr:`play_phase_last_card` 逐字相同（同一次旋转、同一个复位点）。
    """
    identity: Identity | None = None
    """座位级身份（票 13 §3）：无身份局恒 ``None``，身份局由 ``build_initial`` 一次发放。

    判定一律比枚举成员；主公在开局即亮明（投影侧负责可见性，票 13 §6）。
    """
    identity_visible: bool = False
    """是否已对**所有人**亮明身份（U1-04）。

    引擎状态而不是投影派生：主公在 ``_initial_player`` 置 ``True``；阵亡亮明仍由投影按
    ``alive`` 派生（既有口径），未来 M5 的"亮明"效果写这个字段即可，不必改投影。
    **不发 delta**（M5 不新增亮明效果前它只在开局写一次），故标准 47 条金录像逐字节不变。
    """
    gender: Gender | None = None
    """座位级性别（票 30 / 票 05 §7.1 的【雌雄双股剑】判据）。

    性别是**武将牌**的事实；无武将模式 ⇒ 恒 ``None``（"未知"），"异性"判据因此不成立。
    **接口位**：由武将数据填值的落点属票 02 的发放段（本票尚未落地），装备效果的形状不变。
    """
    hero: str | None = None
    """座位级**武将 id**（票 01 §载体接入 / 票 02 的发放段）。

    ``None`` 专指**未发放武将**（无武将模式与人为局面的默认），与"暗置武将"（国战）
    不是一回事。载体解析**已读它**：``resolve_instances`` 据此取该武将的技能清单
    （``sgs.data.hero_skill_ids``），武将技能因此与装备技能同构地进链；把它填上的
    发放段属票 02（本票尚未落地）。
    """
    kingdom: Kingdom | None = None
    """座位级**势力**（`GLOSSARY.md`「势力」；票 01 / 票 02）。

    与 ``hero`` 同源的**事实**字段（同样由票 02 的发放段填值，本票尚未落地）。
    势力的**行为**（"其他同势力角色"）落点是技能回调自己比座位，属票 09；本票不建
    任何作用域字段，也不在这里做判定。
    """
    virtual_equipment: tuple[str, ...] = ()
    """**虚拟装备**（"视为装备"）的持久授予态：授予它的技能 id 元组（票 07 §6 / 票 30）。

    虚拟装备**不是牌**，绝不进装备区、不占牌守恒（票 07 §6 的"绝不为它造 CardRef"）；
    `装备区` 只放实体牌，`已装备` = 实体装备 ∪ 虚拟授予（由 ``skills.is_equipped`` 求并集）。
    M2 没有生产者（【八阵】类技能属 M3），字段是接口位。
    """
    granted_skills: list[str] = Field(default_factory=list)
    """**获得**的技能 id（第四种技能来源，M6 票 04；`GLOSSARY.md`「技能来源」）。

    与装备区 / 虚拟授予 / 武将牌三种载体并列，由 :meth:`Engine.grant_skill` 写入；
    载体解析读它产出 ``SkillSourceKind.GRANTED`` 实例。

    **获得不是"记一笔"而是"这一个技能实例"**：只失去"以此法获得的那一份"走
    :meth:`Engine.revoke_skill`（左慈【化身】换技能）——从本表移除、**不写** ``lost_skills``，
    故同一个技能以后当然还能再"获得"一次（2018 官方左慈条：进行化身 = 失去上一次获得的
    技能 + 获得此次选择的技能）。与 :attr:`lost_skills` 的不变量：两表**不交集**。
    """
    turn_granted_skills: list[str] = Field(default_factory=list)
    """**本回合结束时收回**的「获得」技能 id（势桓阶【共谋】的框架前置）。

    与 :attr:`granted_skills` 配对：这里只记 **由** :meth:`Engine.grant_skill` 以
    ``until_turn_end=True`` **新加进** ``granted_skills`` 的那些 id。已永久拥有同一技能时
    不记（临时授予不把一个永久技能降级）；同一 id 的一次临时授予再加一次永久授予时，
    由永久授予擦掉这里的到期记录；同一 id 重复临时授予只保留一条。写入 / 清理的唯一入口
    是 :meth:`Engine.grant_skill` / :meth:`Engine._expire_turn_skill_grants`，回合收尾由
    后者逐条调用 :meth:`Engine.revoke_skill`（只收回"以此法获得的那一份"，武将牌等其它
    载体提供的同名技能照旧存在）。

    **不进记录流、不进投影**：它不是规则事实，只是引擎自己的到期记账（与 ``turn_seq``
    同姿态）。回放按同一条技能动作重跑即可重建；``skill_gain`` / ``skill_lose`` 两条
    delta 仍分别记录获得与到期收回的事实。
    """
    lost_skills: list[str] = Field(default_factory=list)
    """**已失去**的技能 id 记号（M6 票 04；`GLOSSARY.md`「技能失去」）。

    **不是封禁名单**（用户 2026-12-19 裁定：失去技能 ≠ 永久封禁技能名）：一枚记号只表示
    "武将牌 / 派生这类**改不掉的载体**当前不成立"。载体解析在去重之后减去这一份，故武将牌
    上的技能清单一字未动、实例照样不产出，连续型效果（距离 / 目标池）随之消失；
    而 :meth:`Engine.grant_skill` **获得时把这枚记号擦掉** ⇒ 失去之后可以再次获得。

    写入唯一入口 :meth:`Engine.lose_skill`（断肠 / 义起 / 倡义一类；它同时清掉
    ``granted_skills`` 里那一份 + 必要时写本表）；只失去"以此法获得的那一份"走
    :meth:`Engine.revoke_skill`，它**不碰**本表。不变量：``granted_skills ∩ lost_skills == ∅``。
    """
    skill_levels: dict[str, int] = Field(default_factory=dict)
    """**技能等级**：全限定技能 id → 该座位这条技能的当前等级（bingshi-shi-zhonghui 票 05）。

    技能等级是**技能的状态**（用户 2026-12-06 Q15 = B）：不是技能类型、不是失效、不是获得。
    ``SkillDef.level_min`` / ``level_max`` 声明这条技能有几档（缺省 1/1 = 不可升级）；
    **缺键 = 1**——开局不预写，只有真的升级 / 降级过才落键，故非可升级技能与既有对局
    一个字节都不多。每座位一份：同一个技能 id 在两名角色身上是两份互不影响的等级。

    键用**全限定技能 id**（不是 ``instance_key``）：同一座位上的武将牌实例与获得
    （GRANTED）实例共用同一个键——问的都是"这条技能几级"。

    写入口唯一 = :meth:`Engine.upgrade_skill` / :meth:`Engine.downgrade_skill`（同一道
    clamp，成功才发公开的 ``skill_level_change`` delta）；读口唯一 =
    :func:`sgs.skills.skill_level`。失去技能时 :meth:`Engine._skill_gone` 把键弹掉
    （失效**不**弹：失效 ≠ 失去）。**不进** ``PlayerView`` / ``PlayerPublic`` 与记录流——
    它是技能条目上的只读字段，按座位由投影现算下发。
    """
    relics: list[str] = Field(default_factory=list)
    """**遗物栏**里的遗物 id（M7 票 09；`GLOSSARY.md`「遗物」）。

    遗物**就是技能**，但住**独立遗物栏**——不进背包 / 出战槽、**不算武将牌上的技能**。
    载体解析读它产出 ``SkillSourceKind.RELIC`` 实例（带 ``skill_id``、**不造**
    ``card_id``：遗物不是牌）；`_skill_is_suppressed` 把它登记为**永不受技能失效影响**
    的来源（用户裁定口径，与 ``MARKER`` / ``CARD_TAG`` 同一档）。

    **写入时机 = 开局**：run 内的遗物实例由 ``PveConfig.grants`` 的 ``kind="relic"`` 那
    一路在 ``build_initial`` **直接写状态、不落 delta**（同初始体力 / 武将发放；``seq=1``
    仍是 ``deck_shuffle``），每场战斗开局自动生效。**战斗内不再变**——遗物的得 / 失是
    run 级事件（票 02 §6 / 票 04），不进战斗记录流，故本表没有引擎写入口。
    """
    global_skills: list[str] = Field(default_factory=list)
    """**副本全局技能**的 id（M7 票 09；第 8 种技能来源 ``GLOBAL``）。

    对剧本里 ``side`` 指定的座位生效，载体解析读它产出 ``SkillSourceKind.GLOBAL`` 实例；
    与 ``relics`` 一样登记为**永不受技能失效影响**的来源。**接口位**：v1 只做属性缩放，
    缩放数值由剧本层物化进 ``PveConfig.seats``（票 10 / 票 17），故本表目前没有生产者
    ——显示（标签）归票 23。不发 delta、不进记录流（同 ``virtual_equipment`` 的接口位姿态）。
    """
    avatar_cards: list[str] = Field(default_factory=list)
    """**化身牌**：座位持有的**武将牌** id（shan-baozuoci 票 02；左慈【化身】/【新生】）。

    是**武将牌**，不是游戏牌：不进任何 ``Zone``、不占牌守恒、没有 ``CardRef``。
    由 :meth:`Engine.draw_hero_cards` 抽出（抽到的真名当场进
    :attr:`GameState.drawn_true_names`，本局不再可抽），经
    :meth:`Engine.gain_avatar_cards` 放进本表；**移去其中指定的几张**走
    :meth:`Engine.remove_avatar_cards`（界左慈【化身】② 选项 2，jie-shan-batch 票 04）；
    失去【化身】时由 :meth:`Engine.clear_avatar_cards` 整批清空并 ``release_drawn_true_name``
    解除禁用（左慈 tips 3 的"清空化身库 + 所有化身牌解除禁用"）。

    **不发 delta、不进记录流**：与 ``drawn_true_names`` 同姿态（武将牌不是牌，没有
    JSON 读者；回放按同一条技能动作重跑即可重建）。**不是** ``resolve_instances`` 的
    读点——技能的来源在 ``granted_skills``，本表只回答"手里有哪几张化身牌"。
    """
    suppressed_skills: list[SkillSuppression] = Field(default_factory=list)
    """**失效**记录（M6 票 04；`GLOSSARY.md`「技能失效」）：座位级的条件记录。

    载体解析的最后一道：实例仍在，但被谓词挡在解析之外（不产出候选、不进修饰器链、
    不触发钩子）；作用域到期后恢复。失效率是**座位级**的，一条记录覆盖该座位此后获得的
    非锁定**武将**技能（装备牌 / 虚拟装备 / 遗物 / 副本全局技能带来的技能不失效，用户裁定
    票 09；逐条登记见 ``catalog._NEVER_SUPPRESSED_SOURCES``）；锁定技不受
    ``ALL_NON_LOCKED`` 影响。写入唯一入口 :meth:`Engine.suppress_skills`，回合末由
    ``Engine._clear_turn_effects`` 清掉。
    """
    hand_card_prohibition_sources: tuple[str, ...] = ()
    """本回合**不能使用或打出手牌**的座位级禁令，元素 = 施加禁令的**技能 id**（M6 票 04
    的【义绝】黑色分支；来源由 skill-display 票 00 补）。

    **单一存储**：``hand_card_prohibited`` 是它派生的只读属性（``bool(来源元组)``），
    故不存在"两个字段漂移"的可能。**有序去重（首次出现序）**：两条技能可以同时命中同一
    座位（义绝 + 雄乱），表现层据此说出"是谁给的"，逐来源清除也不会误删另一条。
    座位级、回合末清理；候选生成在 :func:`sgs.effects.legal_actions_for` 的**唯一**闸门里
    读派生属性（使用 / 打出的候选按来源区过滤，弃置 / 重铸等不是"使用或打出"的动作照常）。
    写入唯一入口 :meth:`Engine.add_hand_card_prohibition` /
    :meth:`Engine.clear_hand_card_prohibitions`。**不发 delta**：与 ``luoyi_active``
    同姿态——回放按同一条技能动作重跑即可重建。
    """

    @property
    def hand_card_prohibited(self) -> bool:
        """``hand_card_prohibition_sources`` 的派生只读视图："本回合不能使用或打出手牌"。

        判据（"这个动作算不算使用 / 打出手牌"）仍只有一处：``effects/actions.py`` 的
        ``_uses_hand_card``；布尔语义与票 04 的单字段时代逐字等价。
        """
        return bool(self.hand_card_prohibition_sources)
    xiongluan_target: int | None = None
    """本回合**我对这名角色使用牌无距离与次数限制**（张绣【雄乱】的效果①）。

    写入方 = 【雄乱】的提交点（一次发动只写一个座位）；回合末由
    ``Engine._clear_turn_effects`` 清掉。读取方是同一条技能定义上的两个修饰器：
    ``TARGET_RANGE_EXEMPT``（把他加进 ② 的豁免座位集 ⇒ 只跳过距离 / 攻击范围，票 03）
    与 ``COUNT_EXEMPT``（``ModifierContext.use_targets`` ⊆ {他} ⇒ 这一次使用不受次数上限；
    候选生成期由 ``check_count`` 的目标维度收窄，不是把整张牌放行）。**不发 delta**：与
    ``hand_card_prohibited`` 同姿态（回放按同一条技能动作重跑即可重建）。
    """
    heart_slash_bonus_against: list[int] = Field(default_factory=list)
    """本回合"**你使用红桃【杀】对其造成的伤害 +1**"的目标座位（【义绝】黑色分支）。

    由 :meth:`Engine.add_heart_slash_bonus` 追加、回合末清空；读取方是【义绝】技能定义上的
    ``DAMAGE_BASE_AMOUNT`` 修饰器（查询期从活着的实例算，失去 / 失效即消失）。**不发
    delta**：与 ``hand_card_prohibited`` 同一条理由。
    """
    liegong_bonus: tuple[int, tuple[int, ...]] | None = None
    """**本次使用**的「界烈弓② 对该目标 +1 伤害」记账：``(渠道牌 id, 目标座位元组)``。

    写入唯一入口 :meth:`Engine.add_liegong_bonus`（界黄忠移动版【烈弓】② 的
    ``USE_AFTER_DESIGNATE_TARGET`` 钩子，只记满足「你的体力值不大于其体力值」的目标）；
    读取方是同一条技能定义上的 ``DAMAGE_BASE_AMOUNT`` 修饰器（按 ``(牌 id, 目标)`` 精确
    命中，**不**串到本回合后续的【杀】）。清理 = 本次使用结束时（``RESOLVE_AFTER_END``
    清扫钩子）与回合末（:meth:`Engine._clear_turn_effects` 兜底）。

    与 :attr:`heart_slash_bonus_against`（【义绝】，**本回合**）**分字段**：作用域不同，
    与 :attr:`luoyi_until_next_turn` 的分字段同一条理由。**不发 delta**：没有 JSON 读者，
    回放按同一条技能动作重跑即可重建。
    """
    tingwei_bonus: tuple[int, tuple[int, ...]] | None = None
    """**本次使用**的「霆威【3】对其 +1 伤害」记账：``(渠道牌 id, 目标座位元组)``。

    写入唯一入口 :meth:`Engine.add_tingwei_bonus`（始计篇·神马超【霆威】的
    ``USE_AFTER_DESIGNATE_TARGET`` 钩子，玩家在【3】里选中的那一名目标）；读取方是同一条
    技能定义上的 ``DAMAGE_BASE_AMOUNT`` 修饰器（按 ``(牌 id, 目标)`` 精确命中，**不**串到
    本回合后续的【杀】）。清理 = 回合末（:meth:`Engine._clear_turn_effects`）。

    与 :attr:`liegong_bonus` **分字段**（虽然形状相同）：两条技能各写各的，混用一个字段会
    让"这条 +1 是谁记的"只在 skill_id 里看得出来（与 :attr:`fengpo_bonus` 的分字段同一条
    理由）。**不发 delta**：没有 JSON 读者，回放按同一条技能动作重跑即可重建。
    """
    fengpo_bonus: tuple[int, int] | None = None
    """**本次使用**的「马云騄【凤魄】② 此牌的基础伤害值 +X」记账：``(渠道牌 id, X)``。

    写入唯一入口 :meth:`Engine.set_fengpo_bonus`（【凤魄】的
    ``USE_AFTER_DESIGNATE_TARGET`` 钩子选到选项 2 时）；读取方是同一条技能定义上的
    ``DAMAGE_BASE_AMOUNT`` 修饰器——**卡牌级**：只认 ``ctx.card.card_id`` 与记录一致，
    **不**要求 ``ctx.owner == ctx.subject``（用户 2026-11 签：牌面写的是「此牌」，没有
    「你为伤害来源」；马云騄输掉自己使用的【决斗】时，对方造成的伤害同样 +X）。
    清理 = 本次使用结束时（``RESOLVE_AFTER_END`` 清扫钩子）与回合末
    （:meth:`Engine._clear_turn_effects` 兜底）。**不发 delta**：与 ``liegong_bonus``
    同姿态（没有 JSON 读者，回放按同一条技能动作重建）。
    """
    fengpo_used: tuple[int, int] | None = None
    """【凤魄】两项**本阶段**各是否已用：``(阶段序号, 位掩码)``（位 0 = 摸 X，位 1 = +X）。

    作用域 = **一个阶段**，而且是**每一个角色的每一个阶段**（用户 2026-11 裁定：不只出牌
    阶段、不只自己的阶段；其他角色的技能可能在非出牌阶段令马云騄使用【杀】/【决斗】）。
    故这里存的是**全局阶段序号**（:attr:`GameState.phase_seq`）：序号与当下不同 ⇒ 两项
    都视作未用（**惰性复位**，不需要在每个阶段起点逐个清字段）。写入 / 读取都在
    :mod:`sgs.skills.hero_sp5` 的凤魄小节。**不发 delta**：与 ``fengpo_bonus`` 同姿态。
    """
    qimou_distance_x: int = 0
    """本回合「你计算与其他角色的距离 -X」的 X（界魏延移动版【奇谋】）。

    写入唯一入口 :meth:`Engine.set_qimou`（发动结算完落位）；读取方是同一条技能定义上的
    ``DISTANCE`` 修饰器（主体侧）。清理点 = 回合末（:meth:`Engine._clear_turn_effects`）。
    **不发 delta**：与 ``liegong_bonus`` 同姿态。
    """
    jie_benxi_x: int = 0
    """界吴懿移动版【奔袭】本阶段「计算与其他角色的距离 −X」的 X（jie-yijiang-2014-wuyi-caozhen 票 01）。

    写入唯一入口 = :meth:`Engine.arm_jie_benxi`（出牌阶段开始时的弃牌步提交后落位）；
    **有效判据 = :attr:`jie_benxi_seq` 与 :attr:`GameState.phase_seq` 相等**（惰性复位：
    下一个出牌阶段序号一变即失效，不需要在阶段起点逐个清字段——先例 = ``fengpo_used``）。
    读取方 = 同一条技能定义上的 ``DISTANCE`` 修饰器（主体侧）。**不发 delta**：与
    ``fengpo_bonus`` / ``sidi_slash_penalty`` 同姿态。
    """
    jie_benxi_seq: int = -1
    """【奔袭】落位时的 :attr:`GameState.phase_seq`（同上；两个字段同生同灭）。"""
    jie_benxi_armed: bool = False
    """【奔袭】的「下一张基本牌 / 普通锦囊牌可以额外指定至多 X 名…」**还没被消费**。

    ``USE_ON_USE`` 的强制钩子把它置假并记下那张牌的 id（:attr:`jie_benxi_card`）；
    仍为真时 ``TARGET_COUNT`` / ``TARGET_SET_FILTER`` 两条修饰器才生效。
    """
    jie_benxi_card: int = 0
    """消费掉上面这次加成的**那张牌**的 ``card_id``（0 = 本阶段还没用过这类牌）。

    读点 = ``DAMAGE_AFTER_DEAL``（记 :attr:`jie_benxi_dealt`）与 ``RESOLVE_AFTER_END``
    （"此牌造成过伤害 ⇒ 摸五张"）。阶段末由 :meth:`Engine.clear_jie_benxi` 清掉
    （牌 id 会被复用，留着会让下一阶段误判）。
    """
    jie_benxi_dealt: bool = False
    """那张牌**造成过伤害**（本次使用的一次事实：任一伤害事件、不逐点）。"""
    sidi_marks: dict[int, int] = Field(default_factory=dict)
    """**界曹真【司敌】的预测表**（jie-yijiang-2014-wuyi-caozhen 票 03；用户 2026-11-18 签）。

    键 = **被预测的角色**座位，值 = 曹真预测"他下一张使用的牌会指定的唯一目标"的座位。
    字段住在**曹真自己**身上（与 ``hero.caozhen_mobile.sidi`` 的 :attr:`sidi_slash_penalty`
    不同：那条是"谁被限"住在**被限者**身上），因为它是同一名角色的私有记账。

    写入唯一入口 = :meth:`Engine.set_sidi_mark`（① 的两步座位流水线提交点）；清除唯一入口 =
    :meth:`Engine.clear_sidi_mark`（② 判定那一刻**无论中没中**都清 + 阵亡 / 失去技能清）。
    公开面只有"谁被司敌了"（``sgs_web.projection`` 的座位标签），**预测目标不进任何载荷**——
    这是用户 2026-11-18 的 Q6 口径（「全场能看到谁被司敌了，但是不知道的是司敌预测目标为谁」）。

    **不发 delta**：与 :attr:`sidi_slash_penalty` / ``liegong_bonus`` 同姿态（没有 JSON 读者；
    回放按同一条技能动作重建）；不进 ``PlayerView`` / ``PlayerPublic``。
    """
    sidi_slash_penalty: int = 0
    """本阶段该座位「使用【杀】的次数上限 −X」的 X（一将成名-2014·移动版 曹真【司敌】②）。

    写入唯一入口 = :func:`sgs.skills.hero_zone._sidi_limit`（曹真在**别人**的出牌阶段开始时
    移去一张「司敌」牌 ⇒ 那个座位 +1）。**跨座位**：字段在**被限者**身上、修饰器挂在**曹真**
    的技能实例上（`ModifierPoint.COUNT_LIMIT` 的 `ctx.subject` = 被限者）。

    作用域 = **那个人的这个出牌阶段**：正常收尾在 ``Engine._phase_play_end`` 的派发**之后**
    （与 `qimou_count_x` / `duanyan_slash_bonus` 同一收尾点），回合末
    :meth:`Engine._clear_turn_effects` 兜底。**不进复位段**——`_phase_play_start` 的复位段
    只清它自己那几项，本字段因此能在"② 的询问挂起 ⇒ 重入本步"之后活下来（同形先例 = 刘琦
    【问计】在同一个时机提问并落地，见 `src/sgs/skills/hero_sp5.py` 的模块头）。
    **不发 delta**：与 `qimou_count_x` 同姿态（没有 JSON 读者，回放按同一条技能动作重建）。
    """
    qimou_count_x: int = 0
    """本阶段「使用【杀】的次数上限 +X」的 X（界魏延移动版【奇谋】）。

    与 :attr:`qimou_distance_x` **分字段**：作用域不同（本阶段 vs 本回合）——次数字段在
    出牌阶段结束时由 :meth:`Engine._phase_play_end` 清掉，距离字段活到回合末。读取方是
    ``COUNT_LIMIT`` 修饰器（只对【杀】族；无次数限制者保持 ``None``）。**不发 delta**。
    """
    duanyan_slash_bonus: int = 0
    """本阶段「使用【杀】的次数上限 +N」的 N（陆抗移动版【决堰】·武器栏；lukang-mobile 票 01）。

    写入唯一入口 :meth:`Engine.set_duanyan_slash_bonus`（【决堰】提交点）；**清理点 = 出牌
    阶段结束**（:meth:`Engine._phase_play_end`，与【奇谋】的 ``qimou_count_x`` 同一个收尾点），
    回合末再兜一次。读取方是同一条技能定义上的 ``COUNT_LIMIT`` 修饰器（只对【杀】族；
    无次数限制者保持 ``None``）。**不发 delta**：与 ``qimou_count_x`` 同姿态。
    """
    duanyan_no_distance: bool = False
    """本回合「使用牌无距离限制」是否生效（【决堰】·两个坐骑栏；lukang-mobile 票 01）。

    写入唯一入口 :meth:`Engine.set_duanyan_no_distance`；**清理点 = 回合末**
    （:meth:`Engine._clear_turn_effects`——牌面写「本回合」）。读取方是同一条技能定义上的
    一条修饰器：``TARGET_RANGE_EXEMPT``（逐座位跳过 ② 的两条距离判据 = 同时覆盖【杀】的
    攻击范围与【顺手牵羊】一类牌的额定距离，票 03）。**不发 delta**。
    """
    paoxiao_bonus: bool = False
    """本回合"下一次【杀】造成伤害 +1"的待消费标记（界张飞【咆哮】②，M6 票 05）。

    写入唯一入口 :meth:`Engine.set_paoxiao_bonus`：自己使用的【杀】被【闪】抵消时置真、
    那次伤害结算完（``DAMAGE_AFTER_TAKE``，伤害 > 0）置假；回合末与下一回合起点各清一次
    （与【酒】/【裸衣】同一收尾点）。这是 D9 的**一次性效果**：作用座位 = 自己、增量固定、
    过期 = 回合末，**不随技能实例存亡撤回**（故住座位而不是 ``skill_state``）。
    **不发 delta**：与 ``luoyi_active`` 同姿态——回放按同一条【闪】的应答重建。
    """
    discarded_this_turn: bool = False
    """本回合**弃置过牌**（lei-batch 票 03 的框架面；诸葛瞻【罪论】选项 2 的内置检测器）。

    用户 2026-11-05 裁定：「未弃置过牌」= 技能拥有者于**自身回合内**弃置牌时置 ``False``
    的检测器、**自身回合结束后**复位。落点 = :meth:`Engine.move_in_frame` 的
    ``reason is DISCARD`` 分支（``actor`` 是弃置者：自己被拆牌 / 被别人弃置不算"你弃置"，
    与【过河拆桥】一类"别人动手"的口径一致）。复位点与 ``damage_dealt_this_turn`` 同一处
    （``Engine._clear_turn_effects``）——那正是"回合结束后"，不需要新时机。
    **不发 delta**：与 ``hand_card_prohibited`` 同姿态。
    """
    turn_card_entries: list[tuple[int, str]] = Field(default_factory=list)
    """本回合该座位**使用或弃置过的牌**：``(card_id, 大类)`` 按首次出现序去重（【定品】判据）。

    写入唯一入口 = 引擎侧两处：① **使用** = :meth:`Engine._note_turn_card`（``start_use``
    入口，与 ``play_phase_last_card`` 同一个调用点；**打出不算**）；② **弃置** =
    :meth:`Engine.move_in_frame` 的 ``reason is DISCARD`` 分支（与 ``discarded_this_turn``
    同一行；``actor`` 是弃置者）。作用域 = **本回合**：回合末由
    :meth:`Engine._clear_turn_effects` 清空，故"本回合"的口径不跨回合。

    **为什么带 ``card_id`` 而不是只存去重后的大类**：界陈群【定品】的 ♥ 分支要把**本次**
    以此法弃置的那一张从记录里撤回（:meth:`Engine.exempt_turn_card`）——只存大类时，
    "本回合先前已弃过一张基本牌、这次以基本牌发动并判 ♥"会把先前那条一起撤掉 ⇒
    **过度放行**。读取面在技能里做投影（``{大类 for _, 大类 in entries}``），本字段是唯一真源。

    纯虚拟牌 / 查不到牌名大类的牌**不记录**（``card_category`` fail-closed 返回 ``None``）；
    对应的成本面同样把它们排除在外（"证不出它不属于用过的类型" ⇒ 不能当代价）。
    **不发 delta**：与 ``discarded_this_turn`` 同姿态——回放按同一批使用 / 弃置动作重建。
    """
    turn_card_suits: list[str | None] = Field(default_factory=list)
    """本回合该座位**使用过**的牌的花色（按使用顺序、逐次追加；``None`` = 无花色）。

    写入唯一入口 = :meth:`Engine._note_turn_card_suit`（``start_use`` 入口，与
    ``turn_card_entries`` 同一个调用点；**打出不算**）。与 ``turn_card_entries`` 的区别：
    后者按 ``card_id`` 去重、只记查得到大类的牌、且**含弃置**（【定品】判据）；本字段
    **逐次记**每一次使用、含纯虚拟牌的无花色档（``None``），服务的是【观微】的
    「本回合使用过的牌花色均相同」。作用域 = **本回合**：回合末由
    :meth:`Engine._clear_turn_effects` 清空。**不发 delta**：与 ``turn_card_entries`` 同姿态。
    """
    play_phase_skipped_this_turn: bool = False
    """本回合该座位的**出牌阶段被整体跳过**（sp5-pangtong-liuqi 票 05；刘琦【屯江】判据）。

    为什么需要这个字段：跳过事实原本只住 ``Engine._turn_data["skip_play"]``（引擎私有），
    且在 ``_phase_play_start`` 里被 ``pop`` 消费 —— 消费之后**连引擎自己也不再保留**，
    技能读不到（票 05 §3.1 的 grep 证据）。用户 2026-11-12 签 Q6 = **引擎侧记录**。

    写入唯一入口 = :meth:`Engine.skip_play_phase`（两个既有调用者：【乐不思蜀】的判定
    后果与【神速】②；都只对**当前回合角色**生效）。作用域 = **本回合**：回合末由
    :meth:`Engine._clear_turn_effects` 复位。**不发 delta**：与 ``discarded_this_turn``
    同姿态（回放按同一批"跳过阶段"动作重建）。
    """
    designated_other_this_turn: bool = False
    """本回合该座位**在自己的出牌阶段内用牌指定过其他角色为目标**（同上票 05）。

    写入唯一入口 = :meth:`Engine.start_use`（与 ``_note_turn_card`` 同一个调用点，只认
    "使用"、不认"打出"）：使用者是当前回合角色 ∧ 阶段是出牌阶段 ∧ 这次使用的目标里有
    任何**别的**座位 ⇒ 置真。作用域 = **本回合**（回合末 ``_clear_turn_effects`` 复位）。
    **不发 delta**：回放按同一批使用动作重建。

    为什么不是"每次使用都记一堆目标"：判据只需要一个布尔（票 05 §4.1 #2），记目标集合会
    把一局的使用目标全留在状态里，而没有任何读取方要它。
    """
    wenji_names: tuple[str, ...] = ()
    """本回合**问计收到的那些牌的牌名**（sp5-pangtong-liuqi 票 02；刘琦【问计】）。

    写入唯一入口 = :func:`sgs.skills.hero_sp5._wenji_effect`（把交来的那张牌的**共享牌名
    计数键** :func:`sgs.effects.behaviors.behavior_for` ``(card).count_key`` 追加进来——
    普通 / 火 / 雷 / 转化产物【杀】同为 ``"slash"``，合计只占一格，bug-batch-2026q6 票 03）；
    读取方 = 同一条技能的第二个钩子（``USE_AFTER_DESIGNATE_TARGET`` 上判
    "这一次使用的牌名计数键在不在集合里"，命中就挂 ``Tag.UNRESPONSIVE`` 全场档，读写同键）。
    作用域 = **本回合**（回合末 ``Engine._clear_turn_effects`` 复位）。用元组而不是集合：源码纪律
    禁"for 迭代无序容器"，且这里真的只有一两条。**不发 delta**：与 ``discarded_this_turn``
    同姿态（回放按同一次发动重建）。
    """
    yingyuan_names: tuple[str, ...] = ()
    """本回合**已经发动过【应援】的那些牌名**（sp1-sunshangxiang-maliang 票 01；马良【应援】）。

    写入唯一入口 = :func:`sgs.skills.hero_sp1._yingyuan_effect`（**提交点第一行**：把这次
    使用的那张牌的**共享牌名计数键** :func:`sgs.effects.behaviors.behavior_for` ``(card).count_key``
    追加进来——【杀】族同键（普通 / 火 / 雷 / 转化产物【杀】合计只占一次），bug-batch-2026q6
    票 03 ⇒「发动即占位、放弃不占位」，用户 2026-11-18 签 Q7）；读取方 = 同一条技能的触发条件
    （``"每种牌名每回合限一次"``，读写同键）。作用域 = **本回合**
    （回合末 ``Engine._clear_turn_effects`` 复位）。用元组而不是集合：源码纪律禁
    "for 迭代无序容器"，且一回合最多几条。**不发 delta**：与 ``wenji_names`` 同姿态
    （回放按同一次发动重建）。
    """
    jianyi_armor_entries: tuple[tuple[int, bool, int], ...] = ()
    """本回合每张**防具牌最后一次进入弃牌堆**的 ``(card_id, 是否因弃置, turn_seq)``
    （始计篇-严包·蒋钦【俭衣】，shiji-yan-jiangqin 票 01 / 02 / J3 = A）。

    写入唯一入口 = :func:`sgs.skills.hero_yan._jianyi_record`（`MOVE_AFTER` 的强制 /
    簿记钩子，记本回合任意座位把防具牌送进弃牌堆的**最后一次**原因；是否弃置按
    :func:`sgs.skills.move_after.discard_loss` 同一两档，按 step 判）；读取方 =
    同一条技能的 `TURN_END` 强制钩子（只取 `turn_seq == state.turn_seq` 且仍留在
    弃牌堆里的、最后原因为「弃置」的防具牌）。**作用域 = 一个回合**：按 `turn_seq`
    过滤，不靠 `_clear_turn_effects`；**不发 delta、不进投影**：回放按同一串搬牌重建。
    **记录方案 = A（技能自记）**：用户 2026-12-23 签；失效 / 失去技能期间不补记
    （与 `wenji_names` / `yingyuan_names` 的簿记惯例同姿态）。用元组而不是 list / set：
    源码纪律禁“for 迭代无序容器”，且一回合的防具牌很少。
    """
    dingpin_barred_targets: list[int] = Field(default_factory=list)
    """本回合**不能再对其发动【定品】**的目标座位（去重、座位升序）。

    写入唯一入口 :meth:`Engine.bar_dingpin_target`（界陈群【定品】黑色判定分支的
    「然后你本回合不能再对其发动此技能」）；读取方 = 同一条技能声明的候选闸与座位池。
    作用域 = **本回合**（``Engine._clear_turn_effects`` 清空）。**不发 delta**：与
    ``heart_slash_bonus_against`` 同姿态（回放按那次发动的判定结果重建）。
    """
    hand_limit_bonus: int = 0
    """本回合**手牌上限的加式增量**（M6 票 08；spec D11 / D9 的第二轴）。
    写入唯一入口 :meth:`Engine.add_hand_limit_bonus`（【清俭】作用于**当前回合角色**，
    【集智】作用于自己）；读取方是 :func:`sgs.effects.hand_limit` 的加式段。形状 =
    D9 的**一次性效果**（作用座位、增量、过期 = 回合末）：增量住**座位**、不随来源技能
    的失去 / 失效撤回，回合末由 :meth:`Engine._clear_turn_effects` 清空。

    作用座位就是**落增量时**的 ``state.turn_seat``（【清俭】）/ 技能持有者本人（【集智】），
    此后**不再重定向**：当前回合角色中途阵亡时，增量仍记在那个座位名下（死者不再弃牌，
    读不到它），回合末与其它 ``TURN`` 作用域的状态一起清掉。**不发 delta**：与
    ``paoxiao_bonus`` 同姿态——没有 JSON 读者，回放按同一条技能动作重建。
    """
    permanent_hand_limit_bonus: int = 0
    """**永久的**手牌上限加式增量（票 03「永久手牌上限」词条；与 :attr:`hand_limit_bonus` 并存相加）。

    写入唯一入口 :meth:`Engine.add_permanent_hand_limit_bonus`（累加，多笔来源可叠加）。
    与 ``hand_limit_bonus`` 只差一条：**回合末不清**（:meth:`Engine._clear_turn_effects`
    只抹临时那一格）。读取方是 :func:`sgs.effects.hand_limit` 的加式段（两格相加后再夹
    下限 0）⇒ 「临时 + 永久」在同一个查询里合成一个值，弃牌阶段与网页的「手牌：张数 / 上限」
    都自动吃它。**不发 delta / 不进视图**：与 ``hand_limit_bonus`` 同姿态（回放按同一条
    技能动作重建）。首个载体 = 势钟会【挟志】（bingshi-shi-zhonghui 票 10）。
    """
    xiezhi_slash_bonus: int = 0
    """**永久的**「使用【杀】的次数 +N」（势钟会【挟志】；bingshi-shi-zhonghui 票 10 / Q10A）。

    写入点 = 挟志的三条体力变化钩子：每次**总量溢出**（``当前蓄力点 + X > 上限``）各 +1。
    **永久**：不进 :meth:`Engine._clear_turn_effects`，``Engine.lose_skill`` / ``revoke_skill``
    也**不**清它（与 :attr:`permanent_hand_limit_bonus` 同姿态——牌面写"永久"）。

    **效果随技能**：读取方是挟志自己的 ``ModifierPoint.COUNT_LIMIT`` 修饰器
    （:func:`sgs.skills.hero_bingshi_shi._xiezhi_count_limit`）⇒ 失去 / 失效挟志时字段还在、
    加成不再生效。**不发 delta / 不进 ``PlayerView`` / ``PlayerPublic``**：与
    ``permanent_hand_limit_bonus`` 同姿态（回放按同一条技能动作重建）；缺省 0 ⇒ 既有对局与
    47 条金录像逐字节不变。
    """
    attack_range_bonus: int = 0
    """**永久的**攻击范围加式增量（票 03；【扬师】「你的攻击范围+1」是首个载体）。

    写入唯一入口 :meth:`Engine.add_attack_range_bonus`（累加、**不随回合末清**）。读取方是
    :func:`sgs.effects.attack_range` 的加式段：加在武器范围（无武器 = 1）**之后**，与规则
    §17.3 L1696–L1699「增加攻击范围是在『最大攻击范围』上增加」同一条口径；``excluding=``
    只排除武器牌、加成仍加。**不发 delta / 不进视图**：与 ``hand_limit_bonus`` 同姿态；
    缺省 0 ⇒ 既有对局与 47 条金录像逐字节不变。
    """


# ---------------------------------------------------------------------------
# 公开面缓冲（ai-view 票 04）：有界的事实流水 + 每座位聚合计数
# ---------------------------------------------------------------------------

PUBLIC_SURFACE_RECENT_LIMIT = 32
"""公开面缓冲保留的**最近事实**条数上限（ai-view 票 04；``K ≤ 32``）。

「有界」是硬约束，不是优化：``project()`` 是纯函数、每次询问现算、一局约 340 次
（``ai-tier2/spec.md:81-83``），历史若是全量事件表就会随局变长。故缓冲只有两份有界数据：
**最近 K 条**（本常量）与**按（发起座位, 承受座位, 事实类）的聚合计数**（见
:meth:`PublicSurface.record`）。旧的条目在越过 K 之后被丢弃，计数替它保留长期信号。
"""

class FactKind(str, Enum):
    """公开面事实的**两个写入点**（ai-view 票 04 / spec §2.3）。"""

    DELTA = "delta"
    """变化事实：``Engine.emit_delta`` 落一条 delta 记录的同时盖一条。"""

    ANSWER = "answer"
    """步骤答案：``Engine.submit`` 接受一条真实动作时盖一条（不是按 ``legal_actions`` 统计）。"""


class Cause(_FrozenModel):
    """一条公开事实的**起因**（ai-view 票 04；``GLOSSARY.md``「起因」）。

    = **发出时的所有者** + 技能实例 + 效果编号。三段缺一不可：

    - ``owner`` 是压**作用域那一刻**的所有者，不是事后折叠时再查的座位："发出时"堵住
      "技能改座位"——效果中途换了座位，已经发出去的事实仍归**原来那个人**；
    - ``skill_id`` / ``source`` 一起构成**技能实例**（与 ``skills.instance_key`` 同一口径：
      ``技能实例 id`` + 实例来源）。来源不能省：两张同名装备挂在同一座位上是两个实例；
    - ``trigger`` / ``order`` 是**效果编号** ``(技能, 触发点, 序)`` 的后两段（触发点的
      两档口径见 :data:`sgs.skills.ACTIVATE_TRIGGER`）。

    它**不写语义**：不记"这意味着什么"，也不带任何提示文本——语义归 AI 学（spec §2.3）。
    """

    owner: int
    """发出时的所有者（座位号）。"""

    skill_id: str
    """技能实例 id（全限定 ``skill_id``，如 ``hero.maliang.zishu``）。"""

    source: str
    """实例来源的规范文本：``<来源种类>:<牌 id / 技能 id>``（与 ``skills.instance_key``
    的第三四段同源，由 :func:`sgs.skills.source_key` 从 ``SkillSource`` 派生）。"""

    trigger: str
    """触发点：主动技 = 流水线名（无流水线 = ``sgs.skills.ACTIVATE_TRIGGER``）；被动技 =
    时机名（``Timing.value``）；帧内接缝 = ``seam:<kind>``。"""

    order: int
    """该触发点内的第几条（同一时机的第 N 条钩子 / 同一种接缝的第 N 条；主动技恒 0）。"""

    @property
    def instance_key(self) -> str:
        """技能实例的规范键（与 ``skills.instance_key`` 逐字同形；测试逐条核这条等式）。"""
        return f"{self.owner}:{self.skill_id}:{self.source}"


class PublicFact(_FrozenModel):
    """公开面上的一条**事实**（ai-view 票 04 / spec §2.3）。

    两个来源，同一个形状：

    - :attr:`FactKind.DELTA`：``payload`` = 刚落账的 delta 记录（``seq`` / ``frame_id`` /
      ``depth`` 与牌 / 区域 / 变化量一并保留）——"谁在什么时机做了什么"的**变化**那一半。
      搬牌的 ``from_zone`` / ``to_zone`` 原样带着，故"拆掉判定区的【乐】"与"拆掉手牌"
      是本条载荷里两个不同的区（票 04 追加要求 1）；
    - :attr:`FactKind.ANSWER`：``payload`` = **真实动作**（``UseCard`` / ``Pass`` /
      ``ActivateSkill`` …），不是 ``legal_actions`` 里的候选——转化 / 预发动 / 借刀附带指定
      这些复合动作由参与者自建，按候选统计会整类漏掉。多目标牌的 ``targets`` 一并带着，
      于是"这一发打到了谁"是事实（票 04 追加要求 2；各点伤害另有逐目标的 ``hp_change``
      事实）。

    它不是一个新记录类型：只住 ``GameState.public_surface``（同 ``Engine.card_events`` /
    ``life_loss_events`` 的姿态——只 append、不进记录流），故 47 条冻结金录像逐字节不变。
    **不写语义**：没有 ``meaning`` / ``hint`` / 提示文本类字段。
    """

    seq: int
    """锚点 = 这条事实对应的**记录流序号**（delta / action 记录），与记录流同源坐标。"""

    kind: FactKind
    """这条事实来自哪个写入点。"""

    actor: int | None
    """这条事实的**发起座位**：有起因 = 起因的发出时所有者；步骤答案 = 应答者；其余取
    所在帧的 ``source``（帧上没有座位来源 ⇒ ``None``，例如终局收尾 / 无帧的引擎事件）。"""

    targets: tuple[int, ...]
    """这条事实**涉及**的座位（载荷里本来就有的座位字段；没有单一落点 = 空元组）。

    变化事实取载荷里的座位字段（搬牌取区坐标的座位、体力变化取 ``seat``…）；
    步骤答案取**动作自己**的 ``targets`` / ``designations``（不掺窗口主体——那是
    ``window`` 回答的"在什么窗口"）。同一个座位只出现一次。
    """

    window: str | None = None
    """步骤答案所属的询问种类（``QueryKind.value``）；变化事实恒 ``None``。

    公开事实不只是一条动作，还包含"这一问是在哪个窗口里问的"——濒死求桃 / 无懈窗口的
    **未应答**因此也读得出是哪个窗口（``GLOSSARY.md``「公开面」的"在什么时机"）。
    """

    payload: Any
    """载荷：delta 记录（变化事实）或动作（步骤答案），原样保存、**不做第二份裁剪**。

    缓冲是**引擎侧事实面**：可见性裁剪的唯一真源是票 05 的可见性表 + 既有的区域可见性
    规则，票 06 投影视图时才读那一份。本字段在进视图之前不出引擎，故不构成泄露面；
    在这里先裁一遍只会让"哪份规则算数"变成两处。
    """

    cause: Cause | None = None
    """起因；``None`` = **引擎级事件**（摸牌 / 回合切换 / 开局一类，见
    :data:`ENGINE_LEVEL_FACT_CLASSES`）。技能结算内的事实**不许**缺起因（引擎直接 raise）。"""

    step: str | None = None
    """这条步骤答案问的是**哪一个步骤**（ai-view 票 06）：``<技能 id>:<步骤键>[:序号]``。

    取值 = 询问自己的 ``skill_id``（``step_option_key`` 的形状；手写段机给全限定 id、
    流水线步骤给短 id）。它**只服务边界裁剪的审计与追溯**：变化事实 / 不带步骤的询问恒
    ``None``。**不写语义**：步骤键是声明里的名字，不是"这一步值多少分"。
    """

    answer_hidden: bool = False
    """这条步骤答案的边界值登记为 **HIDDEN** 吗（ai-view 票 06；票 05 的可见性表）。

    在**写点**（``Engine._note_public_answer``）解析、以布尔落盘：``sgs.state`` 是
    ``sgs.skills`` 的下层（子包边界纪律禁止深层跨子包 import），故"读表"这一步住引擎，
    事实只带**结果**——投影据此决定载荷进不进视图（``PlayerView.public_history``）。
    表里没有这一行（手写段机的答案）⇒ ``False``：它们的答案值不是流水线步骤的秘密
    （选牌是面内位置、座位 / 选项是公开选择，见票 05 的边界）。
    """


class PublicCount(_FrozenModel):
    """公开面的**聚合计数**一格：``(发起座位, 涉及座位, 事实类) -> 次数``（ai-view 票 04）。"""

    owner: int | None
    """发起座位（口径同 :attr:`PublicFact.actor`）；``None`` = 无单一发起者。"""

    seat: int | None
    """这条事实**涉及**的那一个座位（发起方 / 接收方 / 被作用方都算，按区坐标或载荷里的
    座位字段机械取值）；``None`` = 没有单一座位（洗牌、无落点的动作）。"""

    kind: str
    """事实类（机械派生，见 :func:`fact_class`）——不是语义分类。"""

    count: int
    """出现次数。"""


class _DeltaSubject(str, Enum):
    """``_DELTA_SUBJECT_FIELD`` 里**不是字段名**的三档（闭集）。"""

    NONE = "none"
    """这条 delta 没有单一**涉及**座位（洗牌）。"""

    ZONE_COORDS = "zone_coords"
    """座位**分住两个区坐标**（``card_move`` 的 ``from_zone`` / ``to_zone``）。"""

    TWO_SEATS = "two_seats"
    """两名座位**平列**在 ``a`` / ``b`` 两格（``hand_swap``：交换的两侧同样涉及）。"""


_DELTA_SUBJECT_FIELD: dict[str, str | _DeltaSubject] = {
    "card_move": _DeltaSubject.ZONE_COORDS,
    "card_event": "seat",
    "hand_swap": _DeltaSubject.TWO_SEATS,
    "hp_change": "seat",
    "armor_change": "seat",
    "charge_point": "seat",
    "hp_max_change": "seat",
    "chained_change": "seat",
    "flipped_change": "seat",
    "marker_change": "seat",
    "wine_change": "seat",
    "card_reveal": "seat",
    "deck_reveal": "seat",
    "show": "seat",
    "pindian": "targets",
    "deck_shuffle": _DeltaSubject.NONE,
    # 创建实体牌（mo-caozhi 票 01 的【愁醴】注入）：无归属主体，落点区是公共牌堆。
    "cards_created": _DeltaSubject.NONE,
    "identity_deal": "seat",
    "identity_reveal": "seat",
    "skill_gain": "seat",
    "skill_lose": "seat",
    "skill_level_change": "seat",
    "skill_suppress": "seat",
    "tag_add": "owner",
    "tag_remove": "owner",
    "turn_change": "seat",
}
"""``delta_type -> 载荷里那个**座位**字段``（ai-view 票 04 的聚合计数用）。

这是**结构**登记（哪个字段是座位），不是语义登记（这个字段意味着敌意 / 有利）。新增
delta 类型必须在这里登记（``tests/test_public_surface.py`` 与 ``deltas`` 的模型集**双向**
核对）。取值：字段名 / :attr:`_DeltaSubject.NONE`（没有落点）/
:attr:`_DeltaSubject.ZONE_COORDS`（两个区坐标各带一个座位）/
:attr:`_DeltaSubject.TWO_SEATS`（``a`` / ``b`` 两名平列座位）——后三档见
:func:`delta_subject_seats`。
"""


def delta_subject_seats(delta: Any) -> tuple[int, ...]:
    """一条变化事实**涉及**的座位（机械派生，只读 :data:`_DELTA_SUBJECT_FIELD`）。

    ``card_move`` 特殊一档：它有两个区，"谁的区域被动了"由**区坐标自己的座位**回答
    （取牌的一方 / 接牌的一方，按来源区在前、目标区在后去重）；两个区都没有座位
    （牌堆 → 处理区一类的公共区）才退回 ``owner``（这条移动的归属角色：判定牌 = 被判定者）。
    ``hand_swap`` 是另一档平列两名座位（``a`` / ``b``，交换的双方同样涉及）。
    其余类型只读载荷里那一个座位字段。未登记的类型 ``KeyError``（fail-closed：新 delta
    必须先登记，不许静默没有落点）。
    """
    delta_type = str(getattr(delta, "delta_type"))
    field = _DELTA_SUBJECT_FIELD[delta_type]
    if field is _DeltaSubject.ZONE_COORDS:
        seats: list[int] = []
        for zone in (delta.from_zone, delta.to_zone):
            seat = zone.seat
            if seat is not None and int(seat) not in seats:
                seats.append(int(seat))
        if seats:
            return tuple(seats)
        owner = delta.owner
        return () if owner is None else (int(owner),)
    if field is _DeltaSubject.TWO_SEATS:
        # 交换的两侧都"涉及"，顺序 = 载荷的字段序（a 在前）。
        seats: list[int] = []
        for name in ("a", "b"):
            seat = int(getattr(delta, name))
            if seat not in seats:
                seats.append(seat)
        return tuple(seats)
    if field is _DeltaSubject.NONE:
        return ()
    value = getattr(delta, field)
    if isinstance(value, tuple):
        return tuple(int(seat) for seat in value)
    return () if value is None else (int(value),)


def fact_class(fact: PublicFact) -> str:
    """一条公开事实的**机械类别**（聚合计数的第三维）。

    - 变化事实：``move:<原因>``（搬牌）/ ``delta:<类型>``（其余）；
    - 步骤答案：``answer:<行动构造子>``。

    它只回答"这是哪一种事实"，**不**回答"这是敌意还是有利"——后者由读方自己定
    （spec §2.3 的"不写语义"；身份推断是票 07 的事）。
    """
    if fact.kind is FactKind.ANSWER:
        return f"answer:{getattr(fact.payload, 'kind', '?')}"
    if str(getattr(fact.payload, "delta_type", "")) == "card_move":
        return f"move:{fact.payload.reason.value}"
    return f"delta:{getattr(fact.payload, 'delta_type', '?')}"


ENGINE_LEVEL_FACT_CLASSES: frozenset[str] = frozenset(
    {
        "delta:armor_change",
        "delta:card_event",
        # mo-caozhi 票 01：开局**凭空创建**的实体牌（【愁醴】注入）——引擎级事实（无角色主体、
        # 无起因），与 `deck_shuffle` / `identity_deal` 同一条口径。
        "delta:cards_created",
        "delta:charge_point",
        "delta:card_reveal",
        "delta:chained_change",
        "delta:deck_reveal",
        "delta:deck_shuffle",
        "delta:flipped_change",
        "delta:hand_swap",
        "delta:hp_change",
        "delta:hp_max_change",
        "delta:identity_deal",
        "delta:identity_reveal",
        "delta:marker_change",
        "delta:pindian",
        "delta:skill_gain",
        "delta:skill_lose",
        "delta:skill_level_change",
        "delta:skill_suppress",
        "delta:show",
        "delta:tag_add",
        "delta:tag_remove",
        "delta:turn_change",
        "delta:wine_change",
        "move:DISCARD",
        "move:DRAW",
        "move:JUDGE",
        "move:LOSE",
        "move:PINDIAN",
        "move:PUT",
        "move:REFORGE",
        "move:USE",
        "answer:ActivateSkill",
        "answer:ArrangeCards",
        "answer:Distribute",
        "answer:DiscardCards",
        "answer:EndPhase",
        "answer:Pass",
        "answer:PlayCard",
        "answer:Reforge",
        "answer:SelectCards",
        "answer:SelectOption",
        "answer:SelectOptions",
        "answer:SubstituteJudgeCard",
        "answer:UseCard",
    }
)
"""**引擎级事实**的封闭清单（ai-view 票 04 的验收「未登记即红」）。

``cause is None`` 只允许出现在这些**事实类**上：摸牌 / 阶段与回合切换 / 开局发牌 /
玩家自己发起的使用与应答一类核心规则事实。清单的粒度取"事实类"（:func:`fact_class`）
而不是源码行：事实自己携带的只有这一层身份，行号会漂。新增一种无起因的事实类 ⇒
``tests/test_public_surface.py`` 判红；技能结算内的事实本来就不许无起因，那一半由引擎在
写入点直接 raise（:meth:`~sgs.engine.Engine.emit_delta` 的 fail-closed）。
"""


class PublicSurface(BaseModel):
    """**有界**公开面缓冲（ai-view 票 04）：聚合计数 + 最近 K 条事实。

    它住在 :class:`GameState` 上、**不进记录流**（同 ``Engine.card_events`` /
    ``life_loss_events`` 的姿态：只 append、不消耗随机数），故 47 条冻结金录像逐字节不变。
    票 04 只做缓冲；把它有界地交给 ``PlayerView`` 是票 06。

    有界性由构造保证，不是靠"局短"：

    - :attr:`recent` 恒 ≤ :data:`PUBLIC_SURFACE_RECENT_LIMIT` 条（超出的丢最旧的）；
    - :attr:`counts` 的键空间 = 座位对 × 事实类（``(n + 1)^2 × 类数``，与局长无关）。
    """

    model_config = ConfigDict(extra="forbid")

    total: int = 0
    """盖过戳的事实总数（含已被 :attr:`recent` 淘汰的那些）。"""

    counts: list[PublicCount] = Field(default_factory=list)
    """聚合计数，按**首次出现序**（确定性；本项目禁无序容器参与顺序）。"""

    recent: list[PublicFact] = Field(default_factory=list)
    """最近 :data:`PUBLIC_SURFACE_RECENT_LIMIT` 条事实（按发生序）。"""

    def record(self, fact: PublicFact) -> None:
        """记一条事实：推进总数、更新聚合计数、推进最近窗口（唯一写入口）。"""
        owner = fact.cause.owner if fact.cause is not None else fact.actor
        kind = fact_class(fact)
        seats = fact.targets if fact.targets else (None,)
        for seat in seats:
            updated = False
            for index, entry in enumerate(self.counts):
                if (entry.owner, entry.seat, entry.kind) == (owner, seat, kind):
                    self.counts[index] = entry.model_copy(
                        update={"count": entry.count + 1}
                    )
                    updated = True
                    break
            if not updated:
                self.counts.append(
                    PublicCount(owner=owner, seat=seat, kind=kind, count=1)
                )
        self.total += 1
        self.recent.append(fact)
        overflow = len(self.recent) - PUBLIC_SURFACE_RECENT_LIMIT
        if overflow > 0:
            del self.recent[:overflow]


class GameState(BaseModel):
    """一局的全部棋盘状态。

    ``cards`` 里第 ``i`` 个牌实例的 ``card_id`` 恒为 ``i``；区域字段装的是
    ``card_id``（有序：``deck`` 顶端在前、``discard`` 先入在前、``hand`` 按持有顺序）。
    """

    model_config = ConfigDict(extra="forbid")

    rule_config: RuleConfig
    pack_id: str
    deck_profile: str
    cards: tuple[CardRef, ...] = ()
    players: tuple[Player, ...] = ()
    deck: list[int] = Field(default_factory=list)
    discard: list[int] = Field(default_factory=list)
    processing: list[int] = Field(default_factory=list)
    virtual_judge: dict[int, CardRef] = Field(default_factory=dict)
    """判定区里的**虚拟延时锦囊**：实体来源牌 id → 它代表的那张虚拟牌。

    判定区只装**实体牌** id（虚拟牌不进任何区域，见 :attr:`CardRef.is_virtual`）。故
    【国色】这类"一张方块牌当【乐不思蜀】"的转化延时锦囊把**来源牌**置入判定区，并在这里
    记下"它其实是哪张虚拟牌"，供判定阶段按虚拟牌结算、以及"判定区同名"检查读。
    字典**不进记录流**（回放重跑引擎时按同样的决策重建）；来源牌离开判定区即清掉。
    """
    turn_seat: int | None = None
    phase: Phase | None = None
    phase_seq: int = 0
    """**全局阶段序号**：任一角色的任一阶段真正开始一次就 +1（用户 2026-11 裁定）。

    写入唯一入口 = :meth:`Engine._step_turn`（回合环的**新步进入**判定：步骤游标变了且
    这一步是六个阶段起点之一 ⇒ +1；同一步因挂起续跑 / 判定阶段自循环而重入时**不** +1）。
    读取方 = 【凤魄】的「每阶段每项限一次」（:attr:`Player.fengpo_used` 的惰性复位）。
    额外回合 / 额外的出牌阶段同样经过阶段起点 ⇒ 一并生效（用户裁定：每一个角色的每一个
    阶段都重置）。**不发 delta**：没有 JSON 读者；回放按同一串动作重建（阶段顺序确定）。
    """
    turn_seq: int = 0
    """**全局回合序号**：任一角色的回合真正开始一次就 +1（bingshi-shi-lusu 票 01）。

    写入唯一入口 = :meth:`Engine._turn_start`（与每回合清理同一个闸）：**额外回合也算**，
    翻面跳过 / 被跳过的回合不算（它没有 ``TURN_START``）。与 :attr:`phase_seq` 同姿态：
    **不发 delta、不进记录流**，回放按同一串动作重建。

    读取方 = 附随技能的到期判据（:attr:`AttachedGrant.expires_on_turn_start_of` +
    ``granted_turn_seq``）："直到**你的下个**回合开始"挂在 ``turn_seq`` 上，故同一回合内
    刚挂上的记录不会在当回合提前到期。
    """
    round: int = 1
    """当前**轮次**（M6 票 11；spec D13 / §回合与轮次）：自然回合转完一圈 +1，从 1 起。

    "轮"是 M6 新立的概念：`三国杀详细规则.txt` §三 3.8 把它定成"从当前回合角色开始，
    经过其余角色各一个回合、再次回到当前回合角色之前"。自然指针
    （:attr:`next_seat`）只在**非额外回合**结束时前进，回到本轮起始座位
    （:attr:`round_start_seat`）时轮次 +1——额外回合因此不会刷新「每轮限 X 次」。

    只有「每轮限 X 次」的技能读它（M6 = 界吕蒙【博图】），但**记录流只在有读者时**才落
    ``turn_change``（见该 delta 的注释）：没有读者时轮次不改变任何规则结果，
    标准 47 条金录像因此逐字节不变。
    """

    round_start_seat: int | None = None
    """本轮**起始座位**（轮次判据的锚点；``None`` = 还没定，人为局面从当前回合起算）。

    判据不是"回到它"而是"自然指针在座位环上**转过**它"：本轮起点座位可能在本轮中途
    阵亡，那时"回到它"永远不会发生、轮次会卡死；越过它同样意味着这一圈走完了
    （:meth:`Engine._advance_turn`）。
    """

    next_seat: int | None = None
    """**自然指针**：下一个**自然**回合的座位（M6 票 11 / spec D13）。

    只在**非额外回合**结束时前进（:meth:`Engine._advance_turn`）：额外回合出栈接管时它
    一动不动，故"额外回合插在自然下家之前"而不是把它挤掉。``None`` = 第一个回合还没结束。
    """

    turn_extra: bool = False
    """当前回合是不是**额外回合**（M6 票 11）。

    回合结束时据此决定自然指针要不要前进：额外回合结束**不**推进它，否则额外回合会被
    当成"又走了一圈"，把「每轮限 X 次」无限刷新。
    """

    extra_turns: list[int] = Field(default_factory=list)
    """**额外回合待执行栈**（M6 票 11 / spec D13）：回合结束时压入，下个回合开始时弹出。

    显式栈而不是"插队改 turn_seat"：压栈点与接管点因此各只有一处，且额外回合可以连续
    叠加（X > 1 时同一轮里能连拿几个）。弹出顺序 = **LIFO**（最后压入的那个紧接当前
    回合，官方"插在当前回合之后"的直读）；轮到已阵亡的座位时直接丢弃（没有它的回合）。
    """

    turn_finish_phase_end_passed: bool = False
    """**本回合**的「结束阶段结束时」时点是否已经到达（bug-batch-2026q6 票 12）。

    作用域 = **一个回合**。写入口两处：:meth:`Engine._phase_finish_end`（到达即置真，
    先于派发——窗口内的获得属于"窗口已到"）与 :meth:`Engine._turn_after_end`
    （阵亡 / 翻面跳过结束阶段时本回合不会再有这个时点，兜底置真）。唯一复位点 =
    :meth:`Engine._turn_start`（新回合 / 额外回合各一份）。

    读取方 = :meth:`finish_phase_end_window_open`（马良【自书】①的**写入窗口**：
    结束阶段结束时的弃置窗口仍在前面时才给回合外获得的牌打标记；``TURN_END`` 归还
    〈典型 = 破军〉发生在窗口之后，不再打上"永远等不到弃置"的标记）。

    **不发 delta、不进投影**：回放按同一串动作重建（写入点全部是确定性的回合步骤）；
    新局从缺省 ``False`` 起、进入下一回合即复位，不沿用旧局 / 旧档残留。
    """

    def finish_phase_end_window_open(self) -> bool:
        """当前回合的「结束阶段结束时」弃置窗口**仍在前方**吗（只读回合事实）。

        判据 = 当前回合存在 ∧ 回合角色存活（阵亡会跳过整个结束阶段 ⇒ 窗口不会来）
        ∧ 本回合的时点还没到达。自书①的写入窗口读这一格；票 13 的回合末清扫也可以把它
        当作"这个回合的自书弃置窗口是否已经过去"的既有事实，不另立一份。
        """
        seat = self.turn_seat
        if seat is None:
            return False
        return bool(self.player(int(seat)).alive) and not self.turn_finish_phase_end_passed

    round_use_counts: dict[str, int] = Field(default_factory=dict)
    """**本轮**的「每轮限 X 次」已用次数（M6 票 11）：实例键 → 次数。

    与 :attr:`skill_state` 的位图分列而不是再挤一位：位图存"有没有用过"，而每轮限次是
    **计数**（X 可以大于 1，【博图】的 X = 存活角色数且至多 3），一位表达不了。键 = 实例键
    （``skills.instance_key``，与 ``skill_state`` 同一套身份）；写入口
    ``skills.mark_round_skill_used``，读入口 ``skills.round_skill_uses``，
    **唯一复位点** = 轮次 +1（``skills.reset_round_skill_state``）——额外回合不经过它，
    故额外回合不会刷新每轮次数（票面核心反例）。**不发 delta**：每轮次数可由记录流里的
    ``turn_change``（轮次）+ 发动动作重放重建，且它没有任何 JSON 读者。
    """

    discard_suits_this_turn: list[str] = Field(default_factory=list)
    """**本回合**置入弃牌堆的牌出现过的花色（M6 票 11 的【博图】判据；按首次出现序、去重）。

    判据的读取方只有一处：界吕蒙【博图】"若本回合置入弃牌堆的牌中包含四种花色"。裁定
    （`06`（§5「程序化约定与偏离一手」））是**计入本回合所有来源置入的牌**——阵亡者清区、
    主公杀忠臣的弃置、【铁索】重铸、判定牌入弃牌堆……都算，故写入点在**搬牌原语**
    （:func:`sgs.effects.move_card`）里，而不是各调用点自己记：少了那一道，任何一条没接上
    的来源都会让技能静默不发动。复位点 = 下一个回合的 ``TURN_START``（额外回合也各有一份：
    作用域 = **一个回合**，不是一轮）。
    """

    def note_discard_suits(self, cards: Iterable[CardRef]) -> None:
        """记下这一批**进入弃牌堆**的牌的花色（M6 票 11 的唯一写入口）。

        按首次出现序去重（本项目禁无序容器参与顺序，源码纪律 §3）；花色为空（纯虚拟牌）
        的牌不占位——它们从不进弃牌堆。

        同一写点顺手置 :attr:`black_card_discarded`（feng-guanyu 票 05 的到期监听）：
        "有黑色牌进入弃牌堆"与【博图】的花色记账读**同一批牌**、同一个搬牌原语，故它
        覆盖弃置 / 使用后 / 判定 / 阵亡清区等一切来源（`05` R3 的裁定）。
        """
        for card in cards:
            suit = card.suit
            if suit is not None and suit not in self.discard_suits_this_turn:
                self.discard_suits_this_turn.append(suit)
            if card.color is Color.BLACK:
                self.black_card_discarded = True

    black_card_discarded: bool = False
    """**待处理**：有黑色牌刚进入弃牌堆（feng-guanyu 票 05；``UNTIL_BLACK_DISCARD`` 的到期信号）。

    只由 :meth:`note_discard_suits` 置真（搬牌原语的 ``Zone.DISCARD`` 分支），由引擎在
    :meth:`~sgs.engine.Engine._flush_expired_suppressions` 里清掉并解除对应失效记录。
    布尔而非计数：一次 ``_step`` 里多批黑牌入弃牌堆只解除一轮（到期与批数无关）。
    **不发 delta、不进投影**：它只是"下一步该做一次到期检查"的便签。
    """

    turn_discard_log: list[tuple[int, str]] = Field(default_factory=list)
    """**本回合**进入弃牌堆的逐牌记录：``(card_id, 原因)``，按发生序（mo-caozhi 票 01 / FW05）。

    原因只有两档（用户裁定 E4）：``"use"`` = 这张牌**作为本次使用 / 打出的牌本体或它的
    转化素材**进了弃牌堆；``"other"`` = 其余一切来源（弃置 / 重铸 / 判定牌 / 拼点 / 死亡
    清理 / 被转化打出时当素材……）。

    **为什么不读 ``MoveReason``**：使用与打出的收尾都用 ``MoveReason.USE``（
    ``move_processing_card_to_discard`` / ``move_played_card_to_discard``），只看枚举会把
    打出当成使用；而外层在结算【过河拆桥】时被拆掉的锦囊同样带 ``USE`` 之外的 reason，
    却绝不能被算成"因使用入弃"。故判据落在**帧类型 + 这张牌是不是本次的牌**上
    （``Engine._discard_cause``），与 reason 无关。

    读方只有一处：幽思境首段（E1–E4）。**同一 ``card_id`` 以最后一条为准**（E2：同回合
    多次入弃只认最后一次）。复位点 = 下一个真实回合的 ``TURN_START``（与
    ``discard_suits_this_turn`` 同一处）；额外回合单独记。**不发 delta、不进投影**：
    回放按同一串动作重跑即可重建。
    """

    def note_discard_cause(self, card_ids: Iterable[int], cause: str) -> None:
        """记下这一批牌**进入弃牌堆的原因**（:attr:`turn_discard_log` 的唯一写入口）。

        追加而非覆盖：读取时取**该卡最后一次**的条目（E2），这样"先因使用入弃、又被
        拿回来、再弃置"与反方向都不会读到陈旧的那一条。
        """
        for card_id in card_ids:
            self.turn_discard_log.append((int(card_id), cause))

    def last_discard_cause(self, card_id: int) -> str | None:
        """``card_id`` 本回合**最后一次**进弃牌堆的原因；本回合没进过 ⇒ ``None``。"""
        for entry_id, cause in reversed(self.turn_discard_log):
            if entry_id == int(card_id):
                return cause
        return None

    chouli_injected: bool = False
    """【愁醴】的四张实体牌**已注入**本局（mo-caozhi 票 01 / FW03；用户裁定 D6）。

    整局只加一组：注入点是 ``Engine._start``（= ``GAME_START``，初始手牌发完之后、第一个
    回合之前），之后**阵亡不撤牌、读档不再加**。**不发 delta、不进投影**：注入本身由
    ``Engine`` 在同一个确定性位置重跑（回放按同一条元数据重开一局即可重建）。
    """

    weiqing_records: list[tuple[int, int]] = Field(default_factory=list)
    """【维清】的**首张记录**：``(角色 uid, 实体牌 card_id)``，按登记序（mo-caozhi 票 01 / FW04）。

    每名角色**整局至多一条**（用户裁定 A1）；以 :attr:`Player.uid` 为键（座位交换后仍认得出
    是谁），值恒为实体牌 id。登记点是**整次使用结算完成**时（``RESOLVE_AFTER_END``）——
    由引擎写、与技能是否有效无关（A2：无技能 / 失效 / 已失去时照常记，恢复或后获可查旧记录、
    无追补）。**不替换同名牌、不因牌离开弃牌堆而删**（A4：使用者阵亡仍保留）。
    **不进记录流**：回放按同一串动作重跑即可重建；读取方（【维清】②的选项面与网页徽标）
    只读当前状态。
    """

    def note_weiqing_record(self, uid: int, card_id: int) -> bool:
        """登记一条首张记录；``True`` = 这次**真的新增**了一条（已登记过 ⇒ ``False``）。

        "每名角色整局至多一条"的唯一判据就在这里：先到先得，后来的同人使用**不覆盖**
        （A1 / T02「同一角色再次使用不覆盖」）。
        """
        uid = int(uid)
        if any(existing == uid for existing, _ in self.weiqing_records):
            return False
        self.weiqing_records.append((uid, int(card_id)))
        return True

    def weiqing_record_of(self, uid: int) -> int | None:
        """这个角色登记的那张实体牌 id；没有记录 ⇒ ``None``。"""
        for existing, card_id in self.weiqing_records:
            if existing == int(uid):
                return card_id
        return None

    realm_seq: int = 0
    """**魔境入境序**的按局计数器（mo-realm 票 02）：每次 :meth:`Engine.enter_realm` 取一个新号。

    全局递增（跨座位可比），发出的号写进 :attr:`Player.realm_order`。常驻特效的全局单槽
    （Q2 A）读"仍在生效的魔境里序号最大的一份"。**不随任何时机复位**。
    **不发 delta、不进投影**：与 :attr:`virtual_id_seq` 同一条既有惯例——回放按同一串动作
    重跑即可重建。
    """

    virtual_id_seq: int = 0
    """**按局**的虚拟牌 id 计数器（feng-guanyu 票 03；【单骑】的"全集转化"来源无上界）。

    派生 id 的编码把来源集合折进 53 位整数（108 张档最多 7 张来源，见
    :data:`sgs.skills.virtual.MAX_VIRTUAL_SOURCES`）；"把所有同色手牌 / 所有手牌当一张牌"
    这类**来源张数无上界**的转化因此改走 :func:`sgs.skills.virtual.allocate_virtual_id`
    的**按局分配**：本字段是已发出的个数，真实 id = ``-(WIRE_INT_LIMIT - 1 - n)``，
    落在一个与派生命名空间不相交的保留带里（护栏见同函数）。

    **不发 delta、不进投影**：与 :attr:`damage_taken_ever` 同一条既有惯例——id 是机器键，
    回放按同一串动作重跑引擎即可重建（分配序 = 引擎执行序，确定性）；整局单调递增、
    没有复位点。
    """

    skill_state: dict[str, int] = Field(default_factory=dict)
    """**per-instance 技能状态**（票 07 §6 / 票 30）：实例键 → 位图（"已用次数"等）。

    实例键 = ``(owner, skill_id, source)`` 的规范文本（``skills.instance_key``）；
    位布局住 :mod:`sgs.skills.catalog`（唯一声明处）：低位是 A 族**本出牌阶段**的阶段位
    （``PHASE_PLAY_START`` 只清它们），高位是限定技的**整局已用**位（永不随阶段复位）。
    来源消失（装备离场 / 技能失去）时由 ``skills.prune_skill_state`` 清理——暂时失效不算
    来源消失；M2 的 17 条装备没有持久状态，故本字段实际恒空。
    """
    attached_skills: list[AttachedGrant] = Field(default_factory=list)
    """**附随技能**的记录表（bingshi-shi-lusu 票 01；用户 2026-12-11 口径）。

    写入唯一入口 = :meth:`~sgs.engine.game.Engine.attach_skill` / ``detach_skill``；到期
    由引擎在该座位的 ``TURN_START`` 派发点清除（:meth:`Engine._sweep_attached_skills`，
    钩子派发**之前**——「直到…回合开始」不含该回合的钩子）。解析层**每次现算**读它
    （``DerivedSkill.targets`` 的库函数 :func:`~sgs.skills.attached_holders`），故它不进
    解析缓存键；记录本身也**不进记录流**（回放按同一条技能动作重建）。

    **为什么不写进** ``Player.granted_skills``：那是"获得"（第四种技能来源，独立技能，
    获得后源失效 / 失去都不影响）。附随技能是"视为拥有"的跨座位形态，**不独立存在**——
    存在与有效性都随主技能（票面 §1.5）。
    """
    card_tags: dict[int, tuple[CardTag, ...]] = Field(default_factory=dict)
    """**牌标签**：``card_id → 该牌上的标签（按加入序）``（M6 票 09；spec D12）。

    标签是**牌**的持久事实、**与区域无关**（:class:`CardTag` 的注释）：牌从手牌进弃牌堆，
    标签不会被搬走或清掉。主键是实体牌 id（虚拟牌恒不带标签），值一律用 ``tuple`` 保序、
    不用 ``set``（同种子逐字节复现，源码纪律 §3）。

    **不进记录流**（门票 09 未分配 delta）：回放按同一条技能决策重跑即可重建；写入唯一入口
    :meth:`~sgs.engine.Engine.add_card_tag`，清除走声明触发的唯一入口
    :meth:`~sgs.engine.Engine.clear_card_tags` 与 ``skills.prune_card_tags``。
    """
    drawn_true_names: tuple[str, ...] = ()
    """**已被抽走**的武将牌真名（票 05；票 02 §4.5 E1）：从武将牌堆抽走、本局不再可抽的那部分。

    只存"抽走"这**一半**；"在场"那一半由 :func:`sgs.skills.blocked_true_names` 从座位
    派生——座位上的真名不需要存（阵亡在死亡结算收尾后自动解除），而被抽走的必须存
    （否则重入会重抽、左慈也没法解除）。

    顺序 = **抽走序**（插入序、去重），故同种子逐字节复现。**不进记录流、不发 delta**：
    没有 JSON 读者，回放按同一份决策序列重跑引擎即可重建。写入 / 释放的唯一入口是
    :meth:`~sgs.engine.Engine.note_drawn_true_name` /
    :meth:`~sgs.engine.Engine.release_drawn_true_name`。

    **没有任何初始化点**（E5）：无武将模式 ⇒ 恒空元组 ⇒ M2 基准逐字节不变；有武将的
    座位同样不写它（在场是派生出来的，见上）。
    """
    public_surface: PublicSurface = Field(default_factory=PublicSurface)
    """**有界**公开面缓冲（ai-view 票 04）：最近 K 条事实 + 按座位对的聚合计数。

    写入点只有两个（引擎侧）：``Engine.emit_delta``（变化事实）与 ``Engine.submit``
    （步骤答案）；每条都带 ``Cause`` 或显式的"引擎级"``None``。**不发 delta、不进记录流**
    （同 ``Engine.card_events`` / ``life_loss_events`` 的姿态）⇒ 47 条冻结金录像逐字节不变；
    回放重跑引擎时按同一串动作重建，故"解释可从引擎重放重建"对它是结构事实。

    票 04 只做缓冲；**把它交给 ``PlayerView`` 是票 06**（本字段今天只有引擎与测试读）。
    """

    def tags_of(self, card_id: int) -> tuple[CardTag, ...]:
        """一张牌上的全部标签（没有 = 空元组，按加入序）。"""
        return self.card_tags.get(card_id, ())

    def has_card_tag(self, card_id: int, tag_type: CardTagType) -> bool:
        """这张牌有没有某个**类型**的标签（读取方的唯一谓词）。"""
        return any(tag.tag_type is tag_type for tag in self.tags_of(card_id))


    def player(self, seat: int) -> Player:
        return self.players[seat]

    def uid_of(self, seat: int) -> int:
        """座位 → **角色 ID**（bingshi-shi-lusu 票 06）。

        座位是"位置"（可被改变座位的效果移动），uid 是"人"（本局不变）。新机制
        （事件事实 / 触发主体 / 排队）一律读 uid；既有技能仍用座位参数。
        """
        return int(self.players[seat].uid)

    def seat_of(self, uid: int) -> int | None:
        """**角色 ID** → 当前座位；找不到（已离场 / 构造错误）⇒ ``None``（fail-closed）。"""
        for player in self.players:
            if int(player.uid) == int(uid):
                return int(player.seat)
        return None

    def player_by_uid(self, uid: int) -> Player | None:
        """按**角色 ID** 取座位；找不到 ⇒ ``None``。"""
        seat = self.seat_of(uid)
        return None if seat is None else self.players[seat]

    def card(self, card_id: int) -> CardRef:
        """按 ``card_id`` 取牌面；虚拟牌（``card_id < 0``）不在 ``cards`` 里，取它即编程错误。

        负下标若被静默放行会取到牌堆末尾的另一张实体牌（Python 负索引），那会静默破坏
        "虚拟牌不参与牌守恒"这条不变量，故这里 fail-closed。
        """
        if card_id < 0:
            raise ValueError(f"牌 {card_id} 是虚拟牌，不在实体牌表里")
        return self.cards[card_id]

    def refs(self, card_ids: tuple[int, ...] | list[int]) -> tuple[CardRef, ...]:
        return tuple(self.cards[card_id] for card_id in card_ids)

    def zone(self, ref: ZoneRef) -> list[int]:
        """区域坐标 → 该区域的 ``card_id`` 列表（唯一入口，原语只经它改区域）。

        共享区（牌堆 / 弃牌堆 / 处理区）忽略座位；逐座位的区必须给出座位；武将牌上的牌区
        还必须给出**技能实例**（区键的第二维，缺了会落进"同一张表"、把两个技能的区串了）。
        区**必须先存在**（放置入口 :meth:`Engine.place_on_hero_card` 建区）——目的地不存在
        时在这里 fail-closed，而不是悄悄造一个没有技能身份的区。
        """
        if ref.zone is Zone.DECK:
            return self.deck
        if ref.zone is Zone.DISCARD:
            return self.discard
        if ref.zone is Zone.PROCESSING:
            return self.processing
        if ref.seat is None:
            raise ValueError(f"{ref.zone.value} 区按座位分装，区域坐标必须带座位")
        player = self.player(ref.seat)
        if ref.zone is Zone.HAND:
            return player.hand
        if ref.zone is Zone.EQUIP:
            return player.equip
        if ref.zone is Zone.JUDGE:
            return player.judge
        if ref.zone is Zone.HERO:
            if ref.skill_instance is None:
                raise ValueError(
                    "武将牌上的牌区按技能实例独立，区域坐标必须带 skill_instance"
                )
            zone = player.hero_cards.get(ref.skill_instance)
            if zone is None:
                raise ValueError(
                    f"座位 {ref.seat} 的武将牌上没有 {ref.skill_instance!r} 这个放置区"
                    "（先由 Engine.place_on_hero_card 建立）"
                )
            return zone.cards
        raise ValueError(f"未知区域：{ref.zone!r}")

    def hero_zone(self, seat: int, skill_instance: str) -> tuple[int, ...]:
        """座位 ``seat`` 的武将牌上、``skill_instance`` 那个区里的牌（没有该区 = 空元组）。

        读访问器（不建区、不变状态）：投影（票 19）与构造局面测试都经它读，不必知道
        ``hero_cards`` 的内部形状。
        """
        zone = self.player(seat).hero_cards.get(skill_instance)
        return () if zone is None else tuple(zone.cards)

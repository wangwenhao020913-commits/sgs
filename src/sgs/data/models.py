"""内容包的数据模型（只装身份字段）。

结构层用 pydantic v2：``frozen=True`` + ``extra="forbid"``（字段名写错必须报错，
不能静默忽略）。``颜色`` 由花色派生、``属性`` 与行为字段（使用时机 / 目标规则 /
次数限制 / 效果列表）都不在这里 —— 前者军争才引入，后者归 effects 层（票 07）。

牌实例的 ``id`` **不在这里**：数据只给牌堆清单，实例化由 state/engine 在开局时做，
所以数据文件可以有同型同花色同点数的两张牌。

M3 票 01 追加**武将面**（``Kingdom`` / ``SkillType`` / ``HeroSkill`` / ``Hero`` /
``HeroTable``）：数据文件只装"武将是什么"（id / 名称 / 势力 / 性别 / 体力上限 /
技能清单 / 版本 / 启用），技能**行为**仍住 ``skills/`` 的 Python（ADR-009）。
M7 票 11 再给零技能合成主角一条显式形状：``Hero.bare``（见该字段）。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "CARD_TAG_TYPES",
    "DEFAULT_SLOT_LIMIT",
    "CardTagClear",
    "CardTagReader",
    "CardTagSpec",
    "CardTagType",
    "CardTagVisibility",
    "Category",
    "CardType",
    "Color",
    "ContentPack",
    "Deck",
    "DeckCard",
    "DeckExpect",
    "Gender",
    "Hero",
    "HeroDealConfig",
    "HeroPick",
    "HeroSkill",
    "HeroTable",
    "Kingdom",
    "PlacementDecl",
    "PlacementReturn",
    "PlacementVisibility",
    "SkillType",
    "Suit",
    "card_tag_spec",
    "color_of_suit",
]

DEFAULT_SLOT_LIMIT = 2
"""同一 (花色,点数) 槽位的**默认**上限；``Deck.slot_limit`` 可逐档覆盖。

标准版含 EX 的 108 张档位在 ♠2 / ♣2 / ♥Q / ♦Q 四个槽位各有三张，故该档显式写 3；
基本 53 张档位沿用默认 2。它是"未声明时取几"，不是全局放宽（票 09 §3）。
"""


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Suit(str, Enum):
    """花色；颜色由它派生（heart/diamond → 红，spade/club → 黑）。"""

    HEART = "heart"
    DIAMOND = "diamond"
    SPADE = "spade"
    CLUB = "club"


class Color(str, Enum):
    """牌的**颜色**（票 12 §Q4 的取值表）：由花色派生，是【仁王盾】一类效果的判据。

    无色（``None``）在 M2 只会由**转化牌 / 虚拟牌**产生（票 30）；实体牌恒有颜色。
    真源是花色到颜色的映射（:func:`color_of_suit`），故没有第二份可漂移的数据。
    """

    RED = "red"
    BLACK = "black"


_RED_SUITS = frozenset({Suit.HEART, Suit.DIAMOND})
_BLACK_SUITS = frozenset({Suit.SPADE, Suit.CLUB})


def color_of_suit(suit: Suit | str) -> Color | None:
    """由花色派生颜色；未知花色返回 ``None``（fail-open 到"无色"，不做静默猜测）。

    接受 ``Suit`` 或它的字符串值：``CardRef.suit`` 是字符串（记录面形状），判定后果与
    装备效果都经本函数解析，故两处不会各自重抄 ``"heart"`` 字面量。
    """
    try:
        resolved = Suit(suit)
    except ValueError:
        return None
    if resolved in _RED_SUITS:
        return Color.RED
    if resolved in _BLACK_SUITS:
        return Color.BLACK
    return None  # pragma: no cover - Suit 是闭集，本条只为全函数性保留


class Gender(str, Enum):
    """角色的**性别**（票 05 §7.1 的【雌雄双股剑】判据）。

    性别在官方里是**武将牌**的事实；M2 一个武将都不落，故没有任何数据源会填它，
    字段默认 ``None`` = "未知"。装备效果里的"异性"判据因此只有在测试人为指定时成立
    （M3 加武将时由武将数据填值，接口与形状都不变）。
    """

    MALE = "male"
    FEMALE = "female"


class Kingdom(str, Enum):
    """武将的**势力**（`GLOSSARY.md`「势力」；M3 票 01 新增）。

    标准版四势力取英文值，中文只出现在渲染层：势力作用域（"其他同势力角色"）判定
    一律比枚举成员，不把中文串塞进状态。扩展的神 / 晋等按"有数据才加"进枚举——
    神势力随神关羽移动版（票 08）入表，与四势力并列为 5 大势力；魔势力随魔曹植
    （mo-caozhi 票 01 / FW01）入表，并列为第 6 个。

    ``MO``（魔）随魔曹植（mo-caozhi 票 01 / FW01）入表：它与四势力、神并列为第 6 个
    势力，**只由数据携带**（`heroes.mo.json`），引擎里没有任何按势力特判的分支——
    `skills/active.py:_CHULI_MAX_TARGETS = len(Kingdom)` 这类"闭集容量"自动跟着变。
    """

    WEI = "wei"
    SHU = "shu"
    WU = "wu"
    QUN = "qun"
    SHEN = "shen"
    MO = "mo"


class SkillType(str, Enum):
    """技能的**类型**（`GLOSSARY.md`「技能类型」；`03` §4「技能描述模型」的闭集；M3 票 01 新增）。

    闭集 = ``NORMAL``（普通技）/ ``LORD``（主公技）/ ``LIMITED``（限定技）/
    ``AWAKENING``（觉醒技）。标准版 25 名只落前两类；``LIMITED`` 从 M6 票 05（界张飞
    【替身】）、``AWAKENING`` 从 M6 票 06（界徐庶【潜心】/ 界吕蒙【勤学】）起有真实载体。
    数据侧的取值是**声明**（供界面与加载期对账）：限定技的派发判据读
    :class:`~sgs.skills.catalog.SkillDef` 上的同一个字段；觉醒技的"强制发动"也读定义上的
    ``skill_type``。类型与 ``locked``（锁定 / 非锁定）**正交**：限定 / 觉醒技仍各自可以是
    锁定或非锁定（本批两条觉醒技都是非锁定，仍受"所有非锁定技失效"覆盖）。
    """

    NORMAL = "NORMAL"
    LORD = "LORD"
    LIMITED = "LIMITED"
    AWAKENING = "AWAKENING"


class PlacementVisibility(str, Enum):
    """一个放置区的**可见性**（M6 票 10；spec D14 的三项声明之一）。

    - ``PUBLIC``：放置区公开——牌面是公开事实（界陆逊【谦逊】的武将牌上的牌是明置的，
      spec §Further Notes 第 3 条）；
    - ``HIDDEN``：只有放置技能的持有者（以及被扣牌的目标本人）可见；M6 无载体。

    取值与 :class:`CardTagVisibility` 同形是**有意的两套词汇**：标签的可见性裁的是
    "牌上的持久事实"，放置区的可见性裁的是"整个区"；两者由不同的读取方（投影的标签
    裁剪 vs 区域的牌面裁剪）消费，合并会让"某区公开、某牌上的标签隐藏"无法表达。
    """

    PUBLIC = "public"
    HIDDEN = "hidden"


class PlacementReturn(str, Enum):
    """一个放置区的**归还时机**（M6 票 10；spec D14 的三项声明之一）。

    - ``TURN_END``：当前回合结束时整批回到放置技能的持有者手里（【谦逊】"于当前回合
      结束时获得之"）；
    - ``NEVER``：不自动归还（如「田」/「权」这类留在武将牌上、由技能自己消费的牌；
      M6 无载体，只登记形状）。

    归还**给谁**不是这条声明的一部分：两项都用"放置技能的持有者"——【谦逊】的"你"就是
    持有者本人；将来有"扣在目标身上、回合末由目标获得"的载体（【破军】）时，再把收件人
    加进声明（那一票才需要它，M6 的落点不预造字段）。
    """

    TURN_END = "turn_end"
    NEVER = "never"


class PlacementDecl(_FrozenModel):
    """一个**放置类技能**在数据里的三项声明（M6 票 10；spec D14 / S8 登记表检查）。

    三项都**必写、无默认值**：缺一项是数据错误（``structure.missing``），不是"按默认
    语义补"——这正是"放置类技能必须显式想清楚三件事"的机械保证。
    """

    visibility: PlacementVisibility
    return_timing: PlacementReturn
    extra_effect: bool
    """放置之外还有没有效果（如【权计】同时 +手牌上限）。

    ``True`` 表示"搬牌只是这条技能的一部分、归还 / 后续由技能自己挂接"——引擎因此
    **不**替它做自动归还（即使 ``return_timing`` 是 ``TURN_END``），避免替一条有附加
    流程的技能抢跑。M6 唯一载体【谦逊】为 ``False``。
    """


class ChargeDecl(_FrozenModel):
    """一个**蓄力技**的 X/Y 声明（zhugejin-sp-mou 票 00；用户 2026-12-05 的三条定义）。

    - ``x`` = 获得这条技能时**播种**的点数；``y`` = 它为所在座位的**上限**贡献多少点；
    - ``cost`` = 这条技能**一次消耗**几点（同一技能内恒定；不进池键——池按座位合并）；
    - 上限与初值都是**派生量**（该座位存活蓄力技的 ``sum(y)`` / ``sum(x)``），不是存下来的常量。
    """

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    cost: int = Field(default=1, ge=1)


class HeroSkill(_FrozenModel):
    """武将牌上的一条技能**条目**：引用技能定义，不装行为。

    ``id`` 是**短 id**（如 ``hujia``）；对外的技能 id = ``hero.<武将 id>.<短 id>``
    （票 01 §Data / 票 12），由 :func:`sgs.data.hero_skill_id` 一处派生。

    条目自带的 ``skill_type`` 是数据侧的声明，加载期会与 ``skills.CATALOG`` 里那份
    定义的 ``SkillType`` 对账（**仅对启用的武将**，见 :mod:`sgs.data.loader`）；
    身份门控的规范落点仍读定义上的字段，不读这里。

    ``granted_by``（M6 票 06；sp5-pangtong-liuqi 票 03 / 势桓阶票 2026-12-23 放宽）是
    **☆ 标记**：非 ``None`` = 这条技能由同武将的某条技能（短 id）获得。☆ 技能的实例
    **只**来自"获得"来源（``Player.granted_skills``），武将牌载体不产出它
    （:func:`sgs.data.hero_card_skill_ids` 已把它排除），故未获得时"没有这个技能"
    是载体解析的结构事实。它是数据字段而不是从名字里的 "☆" 派生："由哪条技能获得"本身是
    行为事实。加载期只校验它指向同一武将技能清单里的一条技能；**不按技能类型限制**——
    觉醒技 / 限定技 / 普通技均可（用户 2026-12-23 签：势桓阶的普通技【共谋】授予
    ☆【奇策】）。"它真的会授予"由技能实施与单测保证。
    """

    id: str
    name: str
    skill_type: SkillType
    lord_skill: bool = False
    """这条技能**是不是主公技**（yijiang-2015 曹叡票 Q1 的加法；缺省 ``False``）。

    与 :attr:`skill_type` **正交**的一位：``skill_type`` 是单值闭集装不下「主公技 + 限定技」
    （首个载体 = 曹叡【兴衰】：``skill_type = "LIMITED"`` ∧ ``lord_skill = true``）。
    数据侧声明、加载期与 ``SkillDef.lord_skill`` 逐值对账（**仅对启用的武将**，与
    ``level_min`` / ``charge`` 同一姿态）；身份门控仍读定义上的字段
    （``sgs.skills.catalog:_is_lord_skill``），不读这里。
    """
    skill_id: str | None = Field(default=None, min_length=1)
    """**显式**的全限定技能 id（diy-heroes 票 04；``None`` = 缺省的短 id 派生）。

    三件事说清（spec 裁定 3 的边界：只做"复用**已登记**技能"）：

    - ``None``（缺省）= 既有派生规则 ``hero.<武将 id>.<短 id>``（:func:`sgs.data.hero_skill_id`），
      **行为一字不改**——既有武将表逐字节走原路；
    - 给了就**不看** ``id``：``id`` 仍是必填的稳定行键（``granted_by`` 指向的短 id、形状表
      与错误 ``loc`` 都读它），只是不再参与全限定 id 的派生；
    - 只允许引用 ``CATALOG`` 里**已登记**的技能，且允许指向**别的武将**（如
      ``hero.jie_guanyu.wusheng``：把【武圣】挂到一张自制武将牌上）。指向不存在的 id 是
      **数据错误**（加载期 fail-closed），不是运行期特性；条目的 ``skill_type`` 也要与
      被引用定义的 ``SkillType`` 对账。

    读取方只认 :func:`sgs.data.hero_card_skill_id` 这一处派生（载体解析 / 放置声明 / 引用闭合
    都经它，读方不各自再写一遍 ``or``）。展示面按 id 反查条目中文名读
    :func:`sgs.data.hero_skill_name` / :func:`sgs.data.hero_skill_names`——两者同样按**解析后**
    的 id 建键，不按末段撞 ``HeroSkill.id``；需要条目元数据（类型 / ☆）的按钮清单按同一条
    派生口建自己的表（票 08 A）。
    """

    granted_by: str | None = None
    level_min: int = Field(default=1, ge=0)
    """这条技能**最低等级**的数据侧声明（bingshi-shi-zhonghui 票 05；缺省 1）。

    与 :attr:`charge` 同姿态：数据侧声明、加载期与 ``skills.CATALOG`` 里那份定义的
    ``SkillDef.level_min`` 交叉核对（两半必同时成立且逐值相同，不一致即 fail-closed；
    **只对启用的武将强制**——未启用的技能还没实现也不该拦住整张表）。结构判据
    ``0 <= level_min <= level_max`` 对**所有**武将都查（含 disabled，不静默错）。
    """

    level_max: int = Field(default=1, ge=0)
    """这条技能**最高等级**的数据侧声明（缺省 1 = 不可升级）；语义见 :attr:`level_min`。"""
    charge: ChargeDecl | None = None
    """**蓄力技**的 X/Y 声明（zhugejin-sp-mou 票 00；``None`` = 不是蓄力技）。

    与 :attr:`placement` 同姿态：数据侧声明、加载期与 ``skills.CATALOG`` 里那份定义的
    ``SkillDef.charge`` 交叉核对（两半都必写，不一致即 fail-closed）。
    """

    placement: PlacementDecl | None = None
    """把牌置于武将牌上的**三项声明**（M6 票 10；``None`` = 不是放置类技能）。

    与 :attr:`skill_type` 同姿态：数据侧声明、加载期与 ``skills.CATALOG`` 交叉核对
    （代码上的 ``SkillDef.places_on_hero_card`` 是另一半）。三项缺一项是**结构错误**；
    代码与数据不一致是**语义错误**——登记表检查因此不空转。
    """

    @model_validator(mode="after")
    def _check_level_range(self) -> "HeroSkill":
        """等级区间的结构判据（bingshi-shi-zhonghui 票 05 §2）：``0 <= level_min <= level_max``。

        与 :func:`~sgs.data.loader.validate_heroes` 的"数据 ↔ 代码对账"分工不同：这里只判
        **本条数据自己**的区间（对全部武将、含 disabled——不静默错），对账那条只对启用武将
        强制（未启用武将的技能可能还没实现，不能让两边值不一致拦住整张表）。
        """
        if self.level_max < self.level_min:
            raise ValueError(
                f"技能的等级区间非法：level_max={self.level_max} < "
                f"level_min={self.level_min}（skills[*].level_min/max）"
            )
        return self


class Hero(_FrozenModel):
    """一名武将：**是什么**（身份事实），不含任何行为。

    ``version`` 区分同名武将的不同版本（标准版 / 界限突破版；ADR-006：界版数据分开存、
    MVP 不启用），本文件只有 ``"standard"``。``enabled`` 是**启用门控**：只有启用的武将
    可被发放，且其技能引用必须在 ``skills.CATALOG`` 里闭合；未启用的只做结构与唯一性校验
    （"技能还没实现"不该拦住整张表）。两个字段都**必写**——"没声明"与"声明为假"是两件事。
    """

    id: str
    name: str
    true_name: str = Field(min_length=1)
    """**真名**（M6 票 04；`GLOSSARY.md`「真名」）：同名武将不同版本共用的那个名字。

    它是**数据字段**，不从显示名派生：4 名只有界版的武将没有可剥的"界"前缀（spec
    §Further Notes 第 6 条），从 `name` 反推必然漏。标准 25 名的真名由票 12 补齐；
    票 12 起两张表都带真名，本字段因此收紧为**必写**（缺字段 / 空串都是结构错误）——
    它是真名分组与真名池的唯一分组键，静默缺一个会让真名池少一个名字。
    真名配将（先抽真名、再抽版本）与"同一真名一局只出现一版"都读这一份。
    """
    kingdom: Kingdom
    gender: Gender
    hp_max: int
    hp: int | None = None
    """**初始体力值**（lei-shenganning 票 01 的加法；缺省 ``None`` = 满体力 = ``hp_max``）。

    极少数武将的开局体力**低于**体力上限（神甘宁：上限 6、初始 3），这不是技能效果、也不是
    已结算的失去体力，而是牌面上的"初始体力值"。故它住在**武将数据**上，由
    :func:`~sgs.engine.build_initial` 的开局座位直接写进 ``Player.hp``：不压帧、不发 delta
    （初始体力不进记录流，与 ``hp_max`` 同一姿态）。

    主公的 +1 是**上限与体力各加一**（用户 2026-11-07 口径）：3/3 → 4/4、3/6 → 4/7。
    """
    skills: tuple[HeroSkill, ...]
    version: str
    """版本标记：标准版 ``"standard"`` / 界限突破·OL 口径 ``"jie-ol"``（ADR-006 的 OL 口径）/
    移动版 ``"jie-mobile"`` / 独立系列包 ``"feng"``（神话再临·风包，票 03 起）。

    版本是**数据字段**（不是从 id 前缀派生）：同一真名的标准 / 界两版是两个独立武将 id
    （spec §Further Notes 第 6 条），版本字段让"抽到哪一版"可在数据面回答。系列包（风包）
    没有同名版本问题，标记仍取包名——一个真名一局只占一个座位，判据只读 ``true_name``。
    """
    enabled: bool
    bare: bool = False
    """**显式零技能**标记（M7 票 11；票 03 §6）：``bare: true`` = "这张武将牌故意没有技能"。

    剧本的合成主角（「能人志士」一类，见 ``heroes.homebrew.json`` 的 ``nengren``）没有技能
    可列，但"零技能"不能变成加载期的默认合法形状——否则漏写 ``skills`` 的数据会被静默放行。
    故加载器把旧的"每名武将至少一个技能"放宽成**双向**判据：零技能 ⇔ ``bare: true``
    （``hero.skills_empty`` / ``hero.bare_with_skills`` 两条语义错误）。

    缺省 ``False``（既有 v1 数据一个字段都不用改）；字段本身不区分 schema 版本——版本闸门
    只决定"这份表认不认"，不按字段做第二套结构。
    """


class HeroTable(_FrozenModel):
    """一份已通过加载期校验的**武将表**（``heroes.<pack_id>.json``）。

    与内容包分开成文件、分开校验：武将面按其自己的 ``schema_version`` 升版，
    与牌堆档位 / 记录流 / 规则版本互不牵动。
    """

    schema_version: int
    pack_id: str
    heroes: tuple[Hero, ...]

    def by_id(self, hero_id: str) -> Hero | None:
        """按 id 取武将；未知 id 返回 ``None``（fail-closed 的调用方自行决定）。"""
        for hero in self.heroes:
            if hero.id == hero_id:
                return hero
        return None


class HeroPick(_FrozenModel):
    """一处**手选**：某个座位指定一名武将**版本**（M6 票 12；`GLOSSARY.md`「手选」）。

    手选无视**禁将**（玩家点名要的版本即使被划掉也照发），但它**先占真名**：同一局里
    别的座位不能再抽到这个真名的任何版本。故 ``hero`` 是版本级 id、真名由数据表派生，
    存两个字段会让"手选的是不是同一个真名"多一个可漂移的真源。
    """

    seat: int = Field(ge=0)
    hero: str = Field(min_length=1)


class HeroDealConfig(_FrozenModel):
    """**真名配将**的会话配置：禁将集合 + 手选（M6 票 12；spec D4 / D5）。

    它是"开局前做过的选择"，与种子一起冻结进**会话配置**（票 13 落到 web 侧）：不进
    记录流、不碰 header，故 47 条标准金录像逐字节不变（与 ``hero_assignments`` 同一条
    纪律）。引擎只接受并遵守它——真名池不足、手选冲突这类裁定都由
    :func:`sgs.data.deal_heroes` 在构造期 fail-closed。

    ``banned_heroes`` 的粒度是**版本**：禁掉标准刘备而留着界版，"刘备"这个真名照样能
    被抽到，只是这一局只能落到界版。``picks`` 的顺序不参与分配（座位号在条目里），
    但它是配置的一部分，故同种子同配置必然复现同一配将结果。
    """

    banned_heroes: tuple[str, ...] = ()
    picks: tuple[HeroPick, ...] = ()


class Category(str, Enum):
    """卡牌大类；M1 数据只用 ``basic``，其余枚举位随 M2 引入锦囊/装备。"""

    BASIC = "basic"
    TRICK = "trick"
    EQUIPMENT = "equipment"


class CardType(_FrozenModel):
    """牌名级定义：这张牌**是什么**。行为字段整体归 effects 层。

    ``attack_range`` / ``delayed`` 是**牌面事实**（票 09 §6）：前者是"距离 ≤ 攻击范围"
    L3 校验的取值来源、只属武器；后者是延时锦囊"置入判定区"的声明面。两者都带默认值，
    故基本 53 张档位一字不改即可通过。

    数据档里【寒冰剑】的 ``attack_range`` 以 **2** 落地。该数值的**来源类型 = 无一手源**
    （本机没有该武器牌面的一手抓取物，取社区通说；票 05 §U-2 / 票 12）：它只标注来源强度，
    引用时不得当成一手事实。
    """

    id: str
    name: str
    category: Category
    subcategory: str | None = None
    attack_range: int | None = None
    delayed: bool = False


class DeckCard(_FrozenModel):
    """牌堆里的一张牌：只写身份引用与花色点数，不重复牌名级属性。"""

    type: str
    suit: Suit
    rank: int


class DeckExpect(_FrozenModel):
    """牌堆的声明式分布期望；加载期语义校验要求它与实况相符。

    ``total`` / ``by_type`` 必写；``by_suit`` / ``by_category`` 可选，缺失即不校验
    —— 基本 53 张档位的花色分布是 13/19/7/14，写不出"每花色 27"，故不写这两项。
    三项都沿用**双向穷尽**语义：实况出现但未声明的键同样报错。
    """

    total: int
    by_type: dict[str, int]
    by_suit: dict[str, int] | None = None
    by_category: dict[str, int] | None = None


class Deck(_FrozenModel):
    """一个牌堆档位；``slot_limit`` 是**声明式分档字段**（默认 2）。

    标准版含 EX 的 108 张在 ♠2 / ♣2 / ♥Q / ♦Q 四个槽位上各有三张，故该档显式写 3；
    这是档位属性而不是全局放宽，否则基本 53 张"每槽至多两张"的机械保护会失效。
    """

    slot_limit: int = DEFAULT_SLOT_LIMIT
    expect: DeckExpect | None = None
    cards: tuple[DeckCard, ...]


class ContentPack(_FrozenModel):
    """一个已通过加载期校验的内容包（含全部牌堆档位）。"""

    schema_version: int
    pack_id: str
    deck_profile: str
    card_types: tuple[CardType, ...]
    decks: dict[str, Deck]

    @property
    def deck(self) -> Deck:
        """本内容包默认选中的牌堆档位（校验保证 ``deck_profile`` 必存在）。"""
        return self.decks[self.deck_profile]


# ---------------------------------------------------------------------------
# 牌标签的类型登记（M6 票 09；spec D12 / §标签）
# ---------------------------------------------------------------------------
#
# **标签 = 挂在*一张牌*上的持久事实**（不是座位状态、也不是帧私有标志）：
# 牌在牌堆顶也能带，故它的生存期与"牌在哪个区域"无关。每个标签实例记
# （**标签类型**、**来源实例**），类型本身在下面这张登记表里声明四项——
# 读取方 / 生存期（清除触发）/ 可见性 / 是否随来源实例消失。
#
# 登记表是**数据层**的声明面：`sgs.state.CardTag` 只装值，读取方（手牌计数、投影）
# 与清除点（引擎回合末、技能三态）都按这里的声明做事，不各写一份"哪些标签算数"的名单。
# 未登记的标签类型在 ``tests/test_tags.py`` 里判红（与 ``test_card_family_sites`` 同规格）。


class CardTagReader(str, Enum):
    """标签的**读取方**（D12 四项之一；闭集，新增读取方要先在这里登记）。

    M6 只有一处读取方：``HAND_COUNT`` = 弃牌阶段的**手牌计数**
    （``sgs.effects.hand_count``：手牌中不带"排除计数"标签的张数）。手牌**上限**
    （``sgs.effects.hand_limit``）是另一个查询，两者互不替换（spec D11）。

    ``FORBIDDEN_AS_SLASH``（feng-yujin 票 03）= **这张牌不能作为【杀】使用 / 打出**：
    读点是"这张牌能不能占据【杀】这个牌名"的两条路——原用途（``effects/actions.py`` 的
    候选闸门，含"本来就是【杀】"的那一档）与转化候选（``skills/virtual.py`` 的
    ``virtual_candidates``，含多来源；``skills/heroes.conversion_offers`` 的界面归属面）。

    ``SKILL_LOCAL``（sp1-sunshangxiang-maliang 票 01）= **没有引擎查询读它，只有赋予它的
    技能自己读**：这一类标签只服务"那条技能自己的后续结算"，故**不能**借上面两个值——
    ``HAND_COUNT`` 会把带标记的牌排除出手牌计数（马良的"自书"牌仍是普通手牌）、
    ``FORBIDDEN_AS_SLASH`` 会禁掉这张牌。它**不写技能名**：判据认事实不认名字，
    换一条技能用同一个值也成立。

    ``PUBLIC_FACE``（ai-view 票 12）= **这张牌的牌面是公开事实**（明置）。读点：
    ``sgs_web.visibility.public_face_card_ids``（记录流的下发判据，经
    ``visible_card_ids`` 的扣置腿 / ``cards_visible`` 回答）、以及引擎侧
    ``Engine._note_processing_faces``（把"处理区里牌面不公开"的集合维护进
    ``Engine.processing_concealed`` → ``PlayerView.processing_concealed``，舞台据此
    不画牌面）。它不是手牌计数 / 禁令读点：带它的牌仍是普通手牌。
    """

    HAND_COUNT = "hand_count"
    FORBIDDEN_AS_SLASH = "forbidden_as_slash"
    SKILL_LOCAL = "skill_local"
    PUBLIC_FACE = "public_face"


class CardTagClear(str, Enum):
    """标签的**生存期 / 清除触发**（D12 四项之一）。

    三个取值对应 spec §标签 点名的三类形状；清除点只有一个执行入口
    （``Engine.clear_card_tags``），各载体的触发点调它：

    - ``TURN_END``：回合末（``Engine._clear_turn_effects``）——洛神式"本回合不计入"；
    - ``LEAVE_ZONE``：该牌离开标签声明所在的那个区域时——黠慧式"在手牌期间"；
    - ``USED_OR_PLAYED``：该牌被使用或打出时——遗珠式"到被使用 / 打出为止"；
    - ``ENTER_DISCARD``：该牌**进入弃牌堆**时（feng-yujin 票 03；【定乱】的"直到进入弃牌堆"）。
      清除点在移动入口的**派发之后**（先让标签自身效果读到它，再清），逐张按移动后的落点判。

    与"是否随来源实例消失"是**两个轴**：前者按时间 / 事件到期，后者按来源技能存亡撤销。
    """

    TURN_END = "turn_end"
    LEAVE_ZONE = "leave_zone"
    USED_OR_PLAYED = "used_or_played"
    ENTER_DISCARD = "enter_discard"


class CardTagVisibility(str, Enum):
    """标签的**可见性**（D12 四项之一）：按它裁剪玩家载荷。

    - ``HIDDEN``：引擎内事实，**任何**玩家载荷（含本人）都不带；
    - ``FACE_VISIBLE``：只有**看得到这张牌牌面**的查看者收到（自己的手牌、公开区、
      观战 / 全知）；看不到牌面的人连标签都收不到。M6 三类标签用这一档；
    - ``PUBLIC``：公开事实（如明置的牌上的标记），可随载荷下发（M6 无载体）。
    """

    HIDDEN = "hidden"
    FACE_VISIBLE = "face_visible"
    PUBLIC = "public"


class CardTagType(str, Enum):
    """标签类型的**闭集**（M6 票 09；spec §标签 点名的三类形状）。

    - ``LUOSHEN_HAND``：**本回合不计入**（洛神式；M6 唯一活载体 = 界甄姬【洛神】）；
    - ``ZONE_HAND``：**在某区域（手牌）期间不计入**（黠慧式；M6 无载体，只登记形状）；
    - ``UNTIL_PLAYED``：**到被使用 / 打出为止**（遗珠式；M6 无载体，只登记形状）；
    - ``DINGLUAN``：**【定乱】牌**（feng-yujin 票 03；首个"禁令 + 进入弃牌堆 + 自身效果"
      三合一的新形状）：不能作为【杀】使用 / 打出、进入弃牌堆即清、非因使用 / 打出进弃牌堆
      时拥有者摸 1 张。活载体 = 锋·于禁【定乱】【节钺】，效果定义 = ``hero.feng_yujin.dingluan_mark``；
    - ``ZISHU``：**「自书」牌**（sp1-sunshangxiang-maliang 票 01，用户 2026-11-18 签）：
      马良【自书】①"回合外获得的牌"的**逐张标记**——在**结束阶段结束时**
      （``PHASE_FINISH_END``）由【自书】弃置；寿命 = **离开手牌即清**（``LEAVE_ZONE``，由载体在
      ``MOVE_AFTER`` 里调 ``clear_card_tags(..., cards=…)``）+ **当前回合结束后清除**
      （由载体自己的 ``TURN_AFTER_END`` 簿记钩子兑现；bug-batch-2026q6 票 13 从下一回合
      ``TURN_START`` 移来）。活载体 = ``hero.maliang.zishu``。
    - ``PUBLIC_FACE``：**明置的牌**（ai-view 票 12，用户 2026-11-24 口径）：这张牌的牌面
      是**公开事实**，交换（手牌 / 装备区 → 效果区 → 对方手牌）时效果区按它决定正面 / 背面。
      寿命 = **进入弃牌堆即清**（``ENTER_DISCARD``）——交换要**经过**处理区，故不能选
      ``LEAVE_ZONE``（那会在 ``hand → processing`` 那一刻清掉）；牌被使用 / 打出后本来就在
      公开区，进弃牌堆时随标签清除。**本票只落读写接缝**：写入方 = ``Engine.mark_card_face_public``
      （明置技能 / 界面入口另票），故 ``carrier`` 为 ``None``。
    - ``RUNWEI``：**「润微」牌**（bingshi-jie-lu-yusheng 票 01，用户 2026-12-08 签 Q5）：
      势陆郁生【润微】"以此法获得"的牌的逐张标记；寿命 = **离开手牌即清** + **本阶段结束
      即清**（两条都由载体自己的钩子兑现：``MOVE_AFTER`` / ``PHASE_PLAY_END``）。
      活载体 = ``hero.shi_lu_yusheng.runwei``。
    """

    LUOSHEN_HAND = "luoshen_hand"
    ZONE_HAND = "zone_hand"
    UNTIL_PLAYED = "until_played"
    DINGLUAN = "dingluan"
    ZISHU = "zishu"
    PUBLIC_FACE = "public_face"
    RUNWEI = "runwei"


class CardTagSpec(_FrozenModel):
    """一个标签类型的**四项声明**（D12）+ 载体锚点。

    ``carrier`` 是 M6 的活载体技能 id（无载体 = ``None``）：登记表据此回答"这一类形状
    此刻由谁生产"，``tests/test_tags.py`` 会把它与 ``CATALOG`` 对账。

    ``effect``（feng-yujin 票 03）= **标签自身效果**的定义 id（``CATALOG`` 里一条
    ``carrier = CarrierKind.CARD_TAG`` 的效果声明，**不是任何角色拥有的技能**）。
    与 ``Marker.effect`` 同姿态：实例由 ``resolve_instances`` 按牌上的标签产出
    （``SkillSourceKind.CARD_TAG``），**不随来源技能存亡 / 失效**——牌面写"直到进入弃牌堆"，
    故效果只随标签消失而消失。缺省 ``None`` = 这类标签没有自身效果。
    """

    reader: CardTagReader
    clear_trigger: CardTagClear
    visibility: CardTagVisibility
    disappears_with_source: bool
    carrier: str | None = None
    effect: str | None = None


CARD_TAG_TYPES: Mapping[CardTagType, CardTagSpec] = MappingProxyType(
    {
        # 洛神式：界甄姬【洛神】以此法获得的牌"不计入本回合的手牌上限"。回合末到期；
        # 失去 / 失效【洛神】时随来源实例一并清除（计数立刻恢复）。
        CardTagType.LUOSHEN_HAND: CardTagSpec(
            reader=CardTagReader.HAND_COUNT,
            clear_trigger=CardTagClear.TURN_END,
            visibility=CardTagVisibility.FACE_VISIBLE,
            disappears_with_source=True,
            carrier="hero.jie_zhenji.luoshen",
        ),
        # 黠慧式（M6 无载体，为后续铺路）："在手牌期间不计入"。清除触发 = 离开声明区域
        # （手牌）——它不随回合末清，也不因技能存亡撤销以外的方式消失。
        CardTagType.ZONE_HAND: CardTagSpec(
            reader=CardTagReader.HAND_COUNT,
            clear_trigger=CardTagClear.LEAVE_ZONE,
            visibility=CardTagVisibility.FACE_VISIBLE,
            disappears_with_source=True,
        ),
        # 遗珠式（M6 无载体，为后续铺路）："到被使用 / 打出为止"。清除触发 = 这张牌
        # 自己被打出 / 使用；故回合末清理**不**碰它，来源技能存亡也不撤回它
        # （第四项声明因此与上面两类相反——形状测试逐项钉住）。
        CardTagType.UNTIL_PLAYED: CardTagSpec(
            reader=CardTagReader.HAND_COUNT,
            clear_trigger=CardTagClear.USED_OR_PLAYED,
            visibility=CardTagVisibility.FACE_VISIBLE,
            disappears_with_source=False,
        ),
        # 【定乱】（feng-yujin 票 03；用户 2026-11-07 签「全部按建议」）：禁令 + 进入弃牌堆
        # 即清 + 标签自身效果三合一。可见性取 **PUBLIC**（标记与"展示"是同一动作的两面）；
        # 不随来源消失（`disappears_with_source=False`）——牌面写"直到进入弃牌堆"，
        # 于禁身死 / 失去技能都不撤回标记；效果走 `effect`（不受技能失效影响）。
        CardTagType.DINGLUAN: CardTagSpec(
            reader=CardTagReader.FORBIDDEN_AS_SLASH,
            clear_trigger=CardTagClear.ENTER_DISCARD,
            visibility=CardTagVisibility.PUBLIC,
            disappears_with_source=False,
            carrier="hero.feng_yujin.dingluan",
            effect="hero.feng_yujin.dingluan_mark",
        ),
        # 【自书】（sp1-sunshangxiang-maliang 票 01；用户 2026-11-18 签 Q5 / Q6）：
        # 逐张标记"回合外获得的牌"（写入只限本回合的 `PHASE_FINISH_END` 弃置窗口尚未来到时，
        # bug-batch-2026q6 票 12；弃置点 = `PHASE_FINISH_END`，票 02），寿命两条都由**载体
        # 自己**兑现——
        # ① 离开手牌即清：声明 `LEAVE_ZONE`，载体在 MOVE_AFTER 里按"离开自己的手牌"调
        #    `clear_card_tags(..., cards=…)`；
        # ② 当前回合结束后清除：载体自己的 TURN_AFTER_END **簿记钩子**（bug-batch-2026q6
        #    票 13 从下一回合 `TURN_START` 移来）——故 `CardTagSpec` 的"一格一条寿命"不必扩容。
        # reader 取 `SKILL_LOCAL`（无引擎读点的语义档，见上）：借 HAND_COUNT 会让这些牌
        # 不计入手牌数、借 FORBIDDEN_AS_SLASH 会禁牌——两者都是**真行为错误**。
        # 可见性 `FACE_VISIBLE`（自己的手牌上看得到小徽章，别人看不到）；随来源消失
        # （马良阵亡 / 失去或失效【自书】时标记一并清）。
        CardTagType.ZISHU: CardTagSpec(
            reader=CardTagReader.SKILL_LOCAL,
            clear_trigger=CardTagClear.LEAVE_ZONE,
            visibility=CardTagVisibility.FACE_VISIBLE,
            disappears_with_source=True,
            carrier="hero.maliang.zishu",
        ),
        # 明置（ai-view 票 12）：牌面是**公开事实**，交换经过效果区时按它画正面。
        # 寿命 = 进入弃牌堆即清：交换必须穿过 hand → processing → hand，故不能选 LEAVE_ZONE。
        # 可见性取 **HIDDEN**（不是 PUBLIC）：这条事实的读者是**可见性判据**（记录流 / 视图），
        # 显示层不需要给牌面挂徽章；而 tag_add 记录自带完整 CardRef，PUBLIC 会把一张
        # 仍在手牌里的牌的牌面直接广播出去、FACE_VISIBLE 会让它随牌面载荷出现一个没有
        # 登记显示名的徽章。事实本身仍经 tag_add / tag_remove 进**引擎**记录流（可审计、
        # 可回放重建），只是不进玩家载荷。
        # 不随来源消失：本票只落接缝（写入方 = `Engine.mark_card_face_public`），
        # 将来由明置技能写入时按技能自己的寿命另定；在这里随来源消失会连"谁也能清"都说不清。
        CardTagType.PUBLIC_FACE: CardTagSpec(
            reader=CardTagReader.PUBLIC_FACE,
            clear_trigger=CardTagClear.ENTER_DISCARD,
            visibility=CardTagVisibility.HIDDEN,
            disappears_with_source=False,
        ),
        # 「润微」牌（bingshi-jie-lu-yusheng 票 01；用户 2026-12-08 签 Q5）：
        # 势陆郁生【润微】"以此法获得"的牌——逐张标记。寿命两条都由**载体自己**兑现：
        # ① 离开手牌即清（LEAVE_ZONE，载体在 MOVE_AFTER 里按"这批牌带我的标记"清）；
        # ② 本阶段结束即清（载体自己的 PHASE_PLAY_END 钩子，先弃置我手里的、再清全场的）。
        # reader 取 `SKILL_LOCAL`（没有引擎读点，只有润微自己的钩子读）。
        # 可见性 `FACE_VISIBLE`（看得到牌面才看得到徽章，与自书同档）。
        # 随来源消失：失去 / 失效【润微】时标记一并清（与自书同姿态）。
        CardTagType.RUNWEI: CardTagSpec(
            reader=CardTagReader.SKILL_LOCAL,
            clear_trigger=CardTagClear.LEAVE_ZONE,
            visibility=CardTagVisibility.FACE_VISIBLE,
            disappears_with_source=True,
            carrier="hero.shi_lu_yusheng.runwei",
        ),
    }
)
"""标签类型登记表（唯一真源）：未登记的类型读不到声明，读取 / 写入都 fail-closed。"""


def card_tag_spec(tag_type: CardTagType) -> CardTagSpec:
    """取一个标签类型的四项声明；**未登记**时显式失败（不静默按"不排除"处理）。

    这是读取方 / 清除点 / 写入口共用的唯一访问器：登记表少一行，行为面立刻是异常而不是
    静默降级——测试的合成反例（``tests/test_tags.py``）只是把这条再钉一次。
    """
    spec = CARD_TAG_TYPES.get(tag_type)
    if spec is None:
        raise KeyError(
            f"标签类型 {tag_type!r} 未在 CARD_TAG_TYPES 登记："
            "D12 要求每个类型声明读取方 / 清除触发 / 可见性 / 是否随来源实例消失"
        )
    return spec

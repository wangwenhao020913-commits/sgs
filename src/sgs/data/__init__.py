"""声明式输入的加载与校验：内容包与规则配置。

公开接缝只在此再导出，外部不得 import 本子包的深层路径。

票 03 §6 冻结的三个名字是 ``load_content_pack`` / ``ContentPack`` / ``DataLoadError``；
此外只多两个经确认的接缝：``validate_content_pack``（坏数据的注入点，主缝进不去）、
``LoadError``（``DataLoadError.errors`` 的元素类型，供断言与展示）。
票 09 把 ``RuleConfig`` 也判在本子包（"声明式输入的加载与校验"），随票 18 的信封落地，
故公开面再增 :class:`RuleConfig` 与其进料边界 :func:`validate_rule_config`。
票 24 再增身份与模式的规则常数（:class:`Identity` / :class:`Mode` / :func:`roster_for`）：
它们与规则配置同层，都是"进料侧"的不可变事实。
**M7 票 07** 在同一处扩模式账：``Mode`` 增 ``PVE``、``Identity`` 增 ``ALLY`` / ``ENEMY``，
并新增无身份局的构成表 :data:`NO_IDENTITY_LAYOUTS` 与 PvE 那一节的模型
（:class:`PveConfig` / :class:`PveVictory` / :class:`PveVictoryKind` / :class:`SkillGrant` /
:class:`PveSeat`）——它们全部落在 ``RuleConfig`` 里、进 header，故与规则配置同层导出。
票 26 把 :class:`Suit`（枚举本就存在）纳入公开面：判定后果按花色判（【乐不思蜀】非红桃 /
【闪电】黑桃），行为层需要花色这一**牌面事实**的枚举真源来解析 ``CardRef.suit`` 的字符串，
不能各自重抄 ``"heart"`` 字面量。票 29 以同姿态把 :class:`Color` 与 :func:`color_of_suit`
纳入公开面：【仁王盾】的"黑色【杀】对你无效"要按**颜色**判，而颜色由花色派生。
票 01（M3）把**武将面**纳入公开面：:class:`Hero` / :class:`HeroSkill` / :class:`HeroTable` /
:class:`Kingdom` / :class:`SkillType` 与其加载 / 只读查询（``load_heroes`` / ``validate_heroes`` /
``hero_skill_id`` / ``hero_skill_ids``）——数据文件只装"武将是什么"，
技能行为仍住 ``skills/``（ADR-009）。
票 02（M3）再增**发放**与**启用池**两个只读面：:func:`deal_heroes`（开局按座位序决定
谁坐哪，走 ``hero`` 子流）与 :func:`enabled_hero_ids`（启用门控的只读查询）。

M6 票 12 把配将从"版本"改到"**真名**"：:func:`deal_heroes` 先抽不同真名、再抽版本，
并接受 :class:`HeroDealConfig`（禁将 + 手选，冻结在会话配置里、不进记录流）；
:func:`enabled_hero_ids` 的缺省面扩到**全部武将表的并集**（默认混合局），
:func:`hero_by_id` 是按 id 跨表取武将的同一读取面。

M6 票 02 把**牌名大类** :class:`Category` 与按 ``pack_id`` 的只读查询
:func:`card_category` 纳入公开面：【集智】的非延时锦囊与【奇才】的锦囊都按它判族
（"这张牌是锦囊吗"），而不是各自抄一份牌名白名单。

M6 票 10 增**放置区的三项声明**（:class:`PlacementDecl` / :class:`PlacementVisibility` /
:class:`PlacementReturn`）与只读查询（:func:`hero_placement_decl` /
:func:`hero_placement_decls`）：放置类技能必须在数据里显式声明可见性 / 归还时机 / 有无
附加效果（D14），加载期与代码上的 ``SkillDef.places_on_hero_card`` 双向核对。

M6 票 09 增**牌标签的类型登记**（:class:`CardTagType` / :class:`CardTagSpec` /
:data:`CARD_TAG_TYPES` / :func:`card_tag_spec`）：标签是牌上的持久事实（D12），其读取方 /
生存期 / 可见性 / 是否随来源实例消失四项由类型在数据层声明；未登记的类型读取时显式失败，
故"由标签类型声明并强制登记"落在这一层，读取方（手牌计数、投影）不各写一份名单。

diy-heroes 票 04 增**条目的显式技能引用**（:attr:`HeroSkill.skill_id`）与它的唯一读取面
:func:`hero_card_skill_id`：条目可以指向 ``CATALOG`` 里**已登记**的技能（包括**别的武将**
名下的，如自制武将复用 ``hero.jie_guanyu.wusheng``），派生仍只在数据层一处写 ``or``
（缺省 ``None`` = 既有短 id 派生，行为一字不改）。载体解析 / 放置声明 / 引用闭合都读它；
接入层的武将详情清单（``sgs_web.projection.seat_skill_display``）也从这里取，不按短 id 重拼。
**按 id 反查名字**读 :func:`hero_skill_name` / :func:`hero_skill_names`（票 08 A 收口：同样按
解析后的 id 建键，展示层 / 叙事 / 化身面不再各写一份"末段撞短 id"；按钮清单的条目元数据表
按同一派生口建键）。

**M7 票 15** 再增成长层**元层**的数据面（:class:`SkillValueTable` / :func:`load_skill_values` /
:func:`validate_skill_values` / :func:`skill_value` 与稀有度的价 / 权重常数）：仓内默认表是
**显式清单**（不在清单里 = 普通 + 禁用），价与权重不落表。它是"声明式进料"的一部分，
故与武将表同层导出——剧本 / 成长引擎只经这一个公开面取表，不 import 深层模块。

**M7 票 14** 再增**剧本库**的数据面（:class:`ScriptLibrary` 与它的实体、:func:`validate_script_library` /
:func:`load_script_library` / :func:`load_builtin_script_library`、内容指纹 :func:`script_digest` /
:func:`library_digest`）：它和内容包是两层数据（spec §7）——内容包管牌与武将面、剧本库管路线与
敌人编排，两者同住 ``files/`` 却各有自己的库头版本与错误码。**校验器是纯函数返回清单**（D30），
严格 / 宽松两条路（运行期 / 编辑器）都只是对同一份清单的处置，不另写第二份校验。

**M8 票 11** 把剧本库的 M8 新词汇也收进公开面（票 01：问号池三源
:class:`QuestionSource` / :class:`QuestionPool`、:class:`EventColumns`、
剧本级全局技能的 :class:`GlobalSkillGrant`，以及 7 个新事件效果类）；它们是
``sgs.data.scripts`` 的模型，跨子包的调用方（``script.state`` 的 ``UpgradeTroopEffect`` 等）
只经 ``sgs.data`` 浅导入——深导入扫描（``tests/test_scaffold.py``）判红的就是这条。

**M8 票 08** 再加一条**警告级**加载接缝 :func:`script_library_warnings`：它**不参与拒绝**
——``()`` 仍是"合法"，提醒是另一本账。票 25 删掉了它当时唯一的一条规则（第一列问号房
非事件源 ⇒ 改由引擎过滤），接缝保留供后续提醒级判据。
"""

from .errors import DataLoadError, LoadError
from .heroes import HeroDealError, deal_heroes
from .identities import (
    IDENTITY_LABELS,
    IDENTITY_ROSTERS,
    MODE_SITES,
    MODE_SITE_SLOTS,
    NO_IDENTITY_LAYOUTS,
    Identity,
    Mode,
    ModeSite,
    roster_for,
)
from .loader import (
    HERO_SUPPLEMENT_PACK_IDS,
    basic_card_type_names,
    card_category,
    card_type_name,
    enabled_hero_ids,
    hero_by_id,
    hero_card_skill_id,
    hero_card_skill_ids,
    hero_placement_decl,
    hero_placement_decls,
    hero_skill_id,
    hero_skill_ids,
    hero_skill_name,
    hero_skill_names,
    load_content_pack,
    load_hero_tables,
    load_heroes,
    validate_content_pack,
    validate_heroes,
)
from .models import (
    CARD_TAG_TYPES,
    CardTagClear,
    CardTagReader,
    CardTagSpec,
    CardTagType,
    CardTagVisibility,
    Category,
    Color,
    ContentPack,
    Gender,
    Hero,
    HeroDealConfig,
    HeroPick,
    HeroSkill,
    HeroTable,
    Kingdom,
    ChargeDecl,
    PlacementDecl,
    PlacementReturn,
    PlacementVisibility,
    SkillType,
    Suit,
    card_tag_spec,
    color_of_suit,
)
from .rule_config import (
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    validate_rule_config,
)
from .scripts import (
    KNOWN_SCRIPT_SCHEMA_VERSIONS,
    MAX_TEMPLATE_INITIAL_SKILLS,
    MAX_TEMPLATE_SKILLS,
    PICK_SKILL_COUNT_MAX,
    RANDOM_TAG_COUNT_MAX,
    SCRIPT_LIBRARY_FILENAME,
    SCRIPT_SCHEMA_VERSION,
    TROOP_COUNT_DELTA_MAX,
    Battle,
    CloseNodeEffect,
    CoinsEffect,
    DrawSpec,
    Edge,
    EnemyDraw,
    Event,
    EventColumns,
    EventEffect,
    EventOption,
    EventPool,
    GlobalSkill,
    GlobalSkillGrant,
    GlobalSkillRef,
    GlobalSkillSide,
    GrantRelicEffect,
    GrantSkillEffect,
    Grid,
    Layer,
    MoraleEffect,
    MoraleMaxEffect,
    Node,
    OpenConvertEffect,
    OpenReachEffect,
    PickSkillEffect,
    QuestionEntry,
    QuestionPool,
    QuestionSource,
    RandomSkills,
    RandomTagEffect,
    Requirement,
    Reward,
    Room,
    RoomClear,
    RoomKind,
    room_clear_flags,
    Scale,
    Scaling,
    Script,
    ScriptLibrary,
    Seat,
    SeatRole,
    SetBaguaSlotEffect,
    SetFlagsEffect,
    SkillPool,
    StartBattleEffect,
    TagRule,
    TagTrigger,
    Template,
    TroopCountEffect,
    UpgradeTroopEffect,
    canonical_json,
    library_digest,
    load_builtin_script_library,
    load_script_library,
    script_digest,
    script_library_warnings,
    validate_script_library,
)
from .values import (
    RARITY_PRICES,
    RARITY_WEIGHTS,
    RELIC_PRICE,
    SKILL_VALUE_PRESET_SLOTS,
    SKILL_VALUE_PRESETS_FILENAME,
    SKILL_VALUE_PRESETS_SCHEMA_VERSION,
    SKILL_VALUES_FILENAME,
    SKILL_VALUES_SCHEMA_VERSION,
    Rarity,
    SkillValue,
    SkillValueOverride,
    SkillValuePreset,
    SkillValuePresets,
    SkillValueTable,
    diff_skill_values,
    learning_pool,
    load_skill_value_presets,
    load_skill_values,
    merge_skill_values,
    save_skill_value_preset,
    skill_value,
    validate_skill_values,
)

__all__ = (
    "CARD_TAG_TYPES",
    "CardTagClear",
    "CardTagReader",
    "CardTagSpec",
    "CardTagType",
    "CardTagVisibility",
    "Category",
    "Color",
    "ContentPack",
    "DataLoadError",
    "Gender",
    "Hero",
    "HeroDealConfig",
    "HeroDealError",
    "HeroPick",
    "HeroSkill",
    "HeroTable",
    "HERO_SUPPLEMENT_PACK_IDS",
    "IDENTITY_LABELS",
    "IDENTITY_ROSTERS",
    "Identity",
    "Kingdom",
    "LoadError",
    "MODE_SITES",
    "MODE_SITE_SLOTS",
    "Mode",
    "ModeSite",
    "NO_IDENTITY_LAYOUTS",
    "PveConfig",
    "PveSeat",
    "PveVictory",
    "PveVictoryKind",
    "ChargeDecl",
    "PlacementDecl",
    "PlacementReturn",
    "PlacementVisibility",
    "RARITY_PRICES",
    "RARITY_WEIGHTS",
    "RELIC_PRICE",
    "Rarity",
    "RuleConfig",
    "SKILL_VALUE_PRESET_SLOTS",
    "SKILL_VALUE_PRESETS_FILENAME",
    "SKILL_VALUE_PRESETS_SCHEMA_VERSION",
    "SKILL_VALUES_FILENAME",
    "SKILL_VALUES_SCHEMA_VERSION",
    "SkillGrant",
    "SkillType",
    "SkillValue",
    "SkillValueOverride",
    "SkillValuePreset",
    "SkillValuePresets",
    "SkillValueTable",
    "Suit",
    "card_category",
    "card_type_name",
    "basic_card_type_names",
    "card_tag_spec",
    "color_of_suit",
    "deal_heroes",
    "diff_skill_values",
    "enabled_hero_ids",
    "hero_by_id",
    "hero_card_skill_id",
    "hero_card_skill_ids",
    "hero_placement_decl",
    "hero_placement_decls",
    "hero_skill_id",
    "hero_skill_ids",
    "hero_skill_name",
    "hero_skill_names",
    "learning_pool",
    "load_content_pack",
    "load_hero_tables",
    "load_heroes",
    "load_skill_value_presets",
    "load_skill_values",
    "merge_skill_values",
    "roster_for",
    "save_skill_value_preset",
    "skill_value",
    "validate_content_pack",
    "validate_heroes",
    "validate_rule_config",
    "validate_skill_values",
    # M7 票 14：剧本库（数据面）。库头版本 / 文件名 / 实体 / 三段门的纯校验器与两个加载路。
    # M7 票 03：模板技能预算的两张常量（主角 4 / AI 座位 6）随剧本库同层导出，
    # ``PveConfig`` 与 ``script.compile`` 都只经本公开面取它们。
    "KNOWN_SCRIPT_SCHEMA_VERSIONS",
    "MAX_TEMPLATE_INITIAL_SKILLS",
    "MAX_TEMPLATE_SKILLS",
    # M8 票 33：「X 选一」的 X 上界（数据门 + ``PickSpec.candidates`` 上限共读这一个数）。
    "PICK_SKILL_COUNT_MAX",
    "RANDOM_TAG_COUNT_MAX",
    "SCRIPT_LIBRARY_FILENAME",
    "SCRIPT_SCHEMA_VERSION",
    "TROOP_COUNT_DELTA_MAX",
    "Battle",
    "CloseNodeEffect",
    "CoinsEffect",
    "DrawSpec",
    "Edge",
    "EnemyDraw",
    "Event",
    "EventColumns",
    "EventEffect",
    "EventOption",
    "EventPool",
    "GlobalSkill",
    "GlobalSkillGrant",
    "GlobalSkillRef",
    "GlobalSkillSide",
    "GrantRelicEffect",
    "GrantSkillEffect",
    "Grid",
    "Layer",
    "MoraleEffect",
    "MoraleMaxEffect",
    "Node",
    "OpenConvertEffect",
    "OpenReachEffect",
    "PickSkillEffect",
    "QuestionEntry",
    "QuestionPool",
    "QuestionSource",
    "RandomSkills",
    "Requirement",
    "Reward",
    "Room",
    "RoomClear",
    "RoomKind",
    "room_clear_flags",
    "Scale",
    "Scaling",
    "Script",
    "ScriptLibrary",
    "Seat",
    "SeatRole",
    "SetBaguaSlotEffect",
    "SetFlagsEffect",
    "SkillPool",
    "StartBattleEffect",
    "TagRule",
    "TagTrigger",
    "Template",
    "TroopCountEffect",
    "UpgradeTroopEffect",
    "canonical_json",
    "library_digest",
    "load_builtin_script_library",
    "load_script_library",
    "script_digest",
    "script_library_warnings",
    "validate_script_library",
)

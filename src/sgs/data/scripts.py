"""剧本库：实体类型、三段校验、加载与内容指纹（M7 票 14）。

一个**库** = 剧本 / 大节 / 节点 / 边 / 房间 / 战斗 / 座位 / 敌人模板 / 技能池 / 事件 /
事件池 / 问号池（大节默认池）/ 全局副本技能（票 03 §1；问号池是 M8 票 01 新增的实体）。
它和内容包是两层数据（spec §7）：内容包管牌与武将面，
剧本库管路线与敌人编排；两者**同住** ``sgs/data/files/``（单层 glob 随包），但版本、校验器
与错误码各自独立。

四件套（票 03 §7）在本模块只落三件，第四件 ``script_mode_version`` 住存档（票 18）：

- ``script_schema_version``：**库文件头**，结构变了才动；认不出 ⇒ 版本门直接拒；
- ``script.version``：``Script`` 上的语义版本，编辑器每次保存 +1；**不用于拒绝**；
- ``script_digest``：规范化 dump 的 sha256（:func:`script_digest` / :func:`library_digest`），
  只做审计指纹与展示，**不用于拒绝**。

⚠ ``script_digest`` 不落成 ``Script`` 的字段：一个对象的指纹不能包含它自己（写入谁先谁后
都会变成自指），且票 24 的口径就是"保存时**现算**"。它因此是函数而不是数据。

**三段门**沿用 ``loader.py`` 的既有形状：版本 → 结构（pydantic，``extra="forbid"``）→
语义（手写、**全量聚合**）。区别只有一处，且是 D30 的裁定：

    ``validate_script_library`` 是**纯函数**，只**返回** ``LoadError`` 清单，不抛。
    "拒绝"是**调用方**的策略：运行期走严格（:func:`load_script_library`，有断链 ⇒ 拒，
    ``DataLoadError``），编辑器走宽松（``strict=False``，坏库照常加载，清单交给校验面板）。

把"拒绝"写进校验函数会让编辑器删完一个被引用的实体之后**再也打不开**那个库（D30 的两个
死结）。所以严格 / 宽松两条路都只是对同一份清单的处置，绝不是第二份校验。

**跨表引用一次全扫**（票 03 §6）：节点 → 房间、边 → 节点、战斗 → 模板 / 全局技能、模板 →
技能池、池 → 技能 id（∈ ``CATALOG``）、事件池 → 事件、事件选项效果 → 技能 / 遗物 id /
``start_battle`` 房间、问号池条目 → 事件池 / 战斗房 / 房间、大节 → 默认问号池、
剧本 → 剧本级全局技能、初始角色 → 武将 id（**跨全部武将表，不看 ``enabled``**）。
断链一次报完，``loc`` 指向**引用方**、``expected`` 点名被引用对象。

**战斗与座位是房间的内嵌结构**（``Room.battle`` / ``Battle.allies`` / ``Battle.enemies``）
而不是库级共享表：票 03 §1 的"被谁引用"列里没有它们，票 25 的编辑器实体清单也没有——
它们是房间的**归属**物，删房间即删战斗（D30 的归属 / 共享引用两分）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from enum import Enum
from functools import lru_cache
from importlib.resources import files
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_serializer

from .errors import DataLoadError, LoadError
from .loader import _parse_json, _structural_errors, load_hero_tables
from .models import Gender, Kingdom
from .rule_config import PveVictory, PveVictoryKind
from .values import Rarity

__all__ = [
    "KNOWN_SCRIPT_SCHEMA_VERSIONS",
    "MAX_TEMPLATE_INITIAL_SKILLS",
    "MAX_TEMPLATE_SKILLS",
    "PICK_SKILL_COUNT_MAX",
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
    "Scale",
    "Scaling",
    "Script",
    "ScriptLibrary",
    "Seat",
    "SeatRole",
    "SetFlagsEffect",
    "SkillPool",
    "StartBattleEffect",
    "Template",
    "TroopCountEffect",
    "UpgradeTroopEffect",
    "canonical_json",
    "library_digest",
    "load_builtin_script_library",
    "load_script_library",
    "room_clear_flags",
    "script_digest",
    "script_library_warnings",
    "validate_script_library",
]

SCRIPT_SCHEMA_VERSION: Final = 2
"""剧本库**当前**认得的 ``script_schema_version``（**库文件头**；认不出就报错重来，不做迁移）。

M8 票 01 把它从 1 升到 2（新种类 / 11 种事件效果 / ``Event.columns`` / 问号池实体 /
剧本级全局技能；票 30 把效果封闭集加到 13 种，不另升库头）；票 08 把内置库重写为 2 之后，版本门**只收 2**（见
:data:`KNOWN_SCRIPT_SCHEMA_VERSIONS`）：v1 文档按旧语义能过、进游戏按新语义炸，那是最坏的
一种"能加载"。
"""

KNOWN_SCRIPT_SCHEMA_VERSIONS: frozenset[int] = frozenset({SCRIPT_SCHEMA_VERSION})
"""版本门的合法值集合；与内容包 / 武将表的版本集合**分开**（三份数据各自升版）。

M8 票 08 起**只收 2**：内置库 ``scripts.huangjin.json`` 已按 schema 2 重写，v1 文档的
"battle 可挂节点 / 可标 Boss"那套语义已经不存在，留着它只会让一份 v1 库在运行期
"照着旧规则通过校验、进游戏按新规则炸"。按纪律认不出就拒，**不做迁移**（spec §11）。
用户旧库（``runs/script-library.json`` 停在 1）因此报 ``version.unknown`` 并给红字出口
「导入内置剧本重来」（编辑器端点 ``POST /api/script-library/import-builtin`` 早已存在）。
"""

SCRIPT_LIBRARY_FILENAME: Final = "scripts.huangjin.json"
"""内置剧本库的文件名（住 ``sgs/data/files/`` 单层目录：随包、不用改 ``pyproject.toml``）。"""

MAX_TEMPLATE_SKILLS: Final = 6
"""一个模板（= 一个 AI 座位）的技能预算（票 03 D7）：4 条初始 + 最多 2 条随机。

与 :data:`MAX_TEMPLATE_INITIAL_SKILLS` 一起**只住这里**：库校验、``PveConfig`` 的授予矩阵
与 ``script.compile`` 的上限都 import 它们，不在三处各写一个 6。主角是另一档——它的上限
就是 :data:`MAX_TEMPLATE_INITIAL_SKILLS`（4 条出战槽），非主角（AI 队友 / 敌人）才是本值。
"""

MAX_TEMPLATE_INITIAL_SKILLS: Final = 4
"""一个模板的初始技能条数上限（票 03 D7：0~4）；主角的出战槽同为 4 条。"""

TROOP_COUNT_DELTA_MAX: Final = 3
"""事件 ``troop_count.delta`` 的绝对值上界（M8 票 30；spec §7）。

与 :data:`sgs.script.state.TROOP_COUNT_CAP` **同一个数**，但数据层不能 import 规则层
（跨子包方向），故这里显式写一次并让两条断言（本文件的 delta 门 / 结算侧的夹取）各自读
自己那一层的常量。夹取是**结算**的显示语义；事件数据本身越界是数据错误。
"""

PICK_SKILL_COUNT_MAX: Final = 10
"""事件 ``pick_skill.count`` 的上界（M8 票 33；用户 2026-12-01「甚至 10 选 1」）。

「X 选一」的 X 值域 ``1..10``：字段上的 ``Field(ge=1, le=PICK_SKILL_COUNT_MAX)`` 是**加载器**
的门（越界拒绝，不夹取）；候选张数进 ``PickSpec``，故规则层的 ``PickSpec.candidates`` 上限
也从这里 import（与 :data:`TROOP_COUNT_DELTA_MAX` 同一条"数据层写一次、规则层读它"的姿态）。
"""

RANDOM_TAG_COUNT_MAX: Final = 10
"""事件 ``random_tag.count`` 的上界（M8 票 34；用户 2026-12-01「随机授予 / 失去 X 个标签」）。

与 :data:`PICK_SKILL_COUNT_MAX` 同值（「X 个」的一张牌桌），但它是**另一条**效果的上界，
故各自一个常量：把两个数合成一个会让"标签最多给几个"与"三选一最多几张"改一处动全身。
值域 ``1..10`` 是字段上的结构门（越界拒绝，不夹取）；库里不够 X 个标签时"有几个给几个"
是**求值**的边界语义（与 ``pick_skill`` 池子不够时同姿态）。
"""

BAGUA_SLOT_COUNT_MAX: Final = 20
"""事件 ``set_bagua_slot.count`` 的上界（script-batch-2 票 02；ADR-041）。

与 :data:`sgs.script.state.MAX_BAGUA_SLOTS` **同一个数**（背包 24 格 − 4 个出战槽），
数据层不能 import 规则层（跨子包方向），故这里显式写一次；结算侧按背包实际空格再拒
（槽位不够是**求值**的边界，不是数据错误）。
"""

Id = Annotated[str, Field(min_length=1)]
"""引用用的稳定 id：非空字符串（空 id 会让"被谁引用"失去意义）。"""

Span = tuple[int, int]
"""闭区间 ``[min, max]``（JSON 里是两元素数组；合法性在语义门里查）。"""


class _Frozen(BaseModel):
    """本模块所有实体的共同纪律：不可变、无多余字段（拼错的键当场判红）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# 闭集（票 03 §1–§3）
# ---------------------------------------------------------------------------


class RoomKind(str, Enum):
    """房间种类（**没有休整**，票 03 §1；"休整"在票 02 收口后被取消）。

    M8 票 01 加 ``elite``：可挂节点的种类 = ``story / elite / event / shop / unknown``。
    ``battle``（意外战斗）**不是**节点可挂种类——它只被问号池 / 战斗池条目（以及事件效果
    ``start_battle``）引用，挂到节点上由加载器判红（``script_library.battle_room_not_a_node``）。
    """

    STORY = "story"
    """剧情战斗：失败 = 关节点 + 扣钱扣士气（M8 的失败阶梯，票 02）。"""

    ELITE = "elite"
    """精英战（M8 票 01）：深红色的可预期强敌；``is_boss`` 的合法载体之一。"""

    BATTLE = "battle"
    """意外战斗：只活在问号池 / 战斗池里；**不许**挂节点，也不再能标 ``is_boss``。"""

    EVENT = "event"
    SHOP = "shop"
    UNKNOWN = "unknown"
    """问号房：进入时从大节默认池 / 自己的覆盖池里抽一个源并即刻揭晓。"""


class SeatRole(str, Enum):
    """座位自述（票 03 §1）。

    两侧列表只收对应的一侧：``allies`` 里只能是 ``ALLY``、``enemies`` 里只能是 ``ENEMY``。
    ``PLAYER`` 是**隐式 0 号座**（票 03 §3「主角恒为 0 号」），数据里没有它的座位条目——
    写上它是数据错误（语义门报 ``script_library.seat_role_mismatch``）。
    """

    PLAYER = "player"
    ALLY = "ally"
    ENEMY = "enemy"


class GlobalSkillSide(str, Enum):
    """副本全局技能对哪一侧生效（票 03 §1）。"""

    ALLY = "ally"
    ENEMY = "enemy"
    ALL = "all"


_PAYLOAD_BY_KIND: Mapping[RoomKind, tuple[str, ...]] = MappingProxyType(
    {
        RoomKind.STORY: ("battle",),
        RoomKind.ELITE: ("battle",),
        RoomKind.BATTLE: ("battle",),
        RoomKind.EVENT: (),
        RoomKind.SHOP: (),
        RoomKind.UNKNOWN: (),
    }
)
"""``kind`` → 必填载荷（票 03 §1）：剧情 / 精英 / 意外战斗带 ``battle``、商店三样都不带
（库存由价值表现抽）。

事件房（M8 票 19）**没有**单一的必填载荷：``event``（单个事件）与 ``event_pool``（事件池）
**恰好一个**，这一条由 :func:`_event_room_payload_errors` 判（映射表只能表达"必须带"，
表达不了"二选一"）。

问号房（``unknown``）**没有必填载荷**（M8 票 08）：``Room.pool`` 是**房间级覆盖**，
可以不写；不写就用 ``Layer.question_pool`` 的大节默认池。两条都没有才是错误，报在**节点**上
（:func:`_layer_errors` 的 ``script_library.question_pool_missing``）——房间是库级共享实体，
"它被哪个大节用、那个大节有没有默认池"只有节点这一层答得出。"""

_EVENT_ROOM_PAYLOADS: tuple[str, ...] = ("event", "event_pool")
"""事件房的两个载荷键（M8 票 19）：**恰好一个**。"""


# ---------------------------------------------------------------------------
# 小结构
# ---------------------------------------------------------------------------


class Requirement(_Frozen):
    """条件词汇（票 03 §2；M8 票 01 扩齐）：边 / 事件选项 / 副本全局技能共用同一套。

    ``flags`` = 必须具备，``not_flags`` = 必须没有；四个 ``*_min`` 是**下限**（``None`` =
    不设此条件）。空条件 = 无条件（缺省）。

    M8 的两处用法语义不变：边（``available_next``）与事件选项灰显/结算校验读同一判据；
    新增的 ``when``（副本全局技能）在**编译期**求值。``skills_min`` 数的是背包里的技能条数，
    ``troop_min`` 数的是兵的数量。
    """

    flags: tuple[Id, ...] = ()
    not_flags: tuple[Id, ...] = ()
    coins_min: int | None = Field(default=None, ge=0)
    morale_min: int | None = Field(default=None, ge=0)
    skills_min: int | None = Field(default=None, ge=0)
    troop_min: int | None = Field(default=None, ge=0)

    @model_serializer(mode="wrap")
    def _drop_unset_thresholds(self, handler: Any) -> Any:
        """**没设的阈值不进 JSON**：v1 的条件与既有编辑器 API 因此保持 ``{flags, not_flags}``。

        新增的四个下限都是可选的；把它们以 ``null`` 落盘会让每一份 v1 库 / 既有接口的
        ``requires`` 形状变宽（编辑器与存档快照都按旧形状断言）。空 = 没设，语义等价。
        """
        return {
            key: value for key, value in handler(self).items() if value is not None
        }


class Reward(_Frozen):
    """一份定值奖励（票 03 §4）：铜钱 + 三档 ``pick k`` 的次数。

    "pick k" = 从学习池按稀有度权重抽 k 张、玩家选 1 张，共弹 k 次。结算时**全队模板
    奖励累加**，再 + 房间 ``extra_reward``。
    """

    coins: int = Field(default=0, ge=0)
    pick1: int = Field(default=0, ge=0)
    pick2: int = Field(default=0, ge=0)
    pick3: int = Field(default=0, ge=0)


class Scale(_Frozen):
    """三档属性缩放的区间（票 03 §3）：``hp`` / ``draw`` / ``slash`` 各 ``[min, max]``。

    三个字段都可缺省：房间级引用按字段**覆盖**大节 ``default_scaling`` 的对应档。
    """

    hp: Span | None = None
    draw: Span | None = None
    slash: Span | None = None


class Scaling(_Frozen):
    """大节级默认曲线的一段（票 03 §3）：``from_col`` 起（含）套用这三个区间。"""

    from_col: int = Field(ge=0)
    hp: Span
    draw: Span
    slash: Span


class Grid(_Frozen):
    """大节的网格（票 03 §1–§2）：一格一节点，列 = 进度轴。"""

    rows: int = Field(ge=1)
    cols: int = Field(ge=1)


class Node(_Frozen):
    """棋盘上的一个节点：占一格、指向一个房间（票 03 §1）。"""

    id: Id
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    room: Id


class Edge(_Frozen):
    """作者画的一条边（票 03 §2）：只许 ``to.col > from.col``。

    ``from`` 是 Python 关键字，故字段名取 ``from_``、JSON 键仍是 ``from``
    （``populate_by_name`` + 序列化别名 ⇒ 磁盘上的形状与票面一字不差）。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    from_: Id = Field(alias="from")
    to: Id
    requires: Requirement = Field(default_factory=Requirement)


class QuestionSource(str, Enum):
    """问号池条目的**源**三选一（M8 spec §2）：事件池 / 战斗池 / 房间。"""

    EVENT_POOL = "event_pool"
    """事件源：引用一个 ``event_pools`` 条目，池内按 ``Event.columns`` 与已见事件过滤。"""

    BATTLE_POOL = "battle_pool"
    """战斗源：``battle_rooms`` 内联一组 ``kind == battle`` 的房间 id，均匀抽。"""

    ROOM = "room"
    """房间源：直接引用一个房间（出厂写法是商店房；它是 v1 房间池的唯一形态）。"""


class QuestionEntry(_Frozen):
    """问号池的一项（M8 票 01 把旧 ``{room, weight}`` 扩成 ``{source, weight, …}``）。

    **同一个类**同时被 ``Room.pool``（房间级覆盖）与 ``QuestionPool.entries``（大节级默认池）
    使用——覆盖与默认池共用词表。``source`` 缺省为 ``room``：v1 库（含内置库）的
    ``{"room": …, "weight": …}`` 因此照常加载。

    ``weight`` 是正整数（结构门查）；哪个引用字段必填由 ``source`` 决定（语义门查，
    :func:`_question_entry_errors`）。来源选择的优先级、以及"事件整轮不重复 / 抽完退化"
    是票 03 的抽取规则，不在数据层。
    """

    source: QuestionSource = QuestionSource.ROOM
    weight: int = Field(ge=1)
    room: Id | None = None
    """``source = room`` 时的目标房间。"""

    event_pool: Id | None = None
    """``source = event_pool`` 时的目标事件池。"""

    battle_rooms: tuple[Id, ...] = ()
    """``source = battle_pool`` 时的房间列表（条目就是房间 id，均匀抽）。"""


class RoomClear(_Frozen):
    """房间完成时的后果（票 03 §2）：v1 只设标签。

    **旧形状**（script-batch-2 票 01 收口）：``Room.on_clear`` 现在是
    ``tuple[EventEffect, ...]``，这个类只剩"加载器认得旧文档"的线框——``Room`` 的
    before 校验器把 ``{"set_flags": […]}`` 折成 ``[{"kind": "set_flags", "flags": […]} ]``，
    旧的 JSON 文档与旧的测试构造照常进得来。新数据一律写效果列表。
    """

    set_flags: tuple[Id, ...] = ()


class SkillPool(_Frozen):
    """技能池（票 03 §1）：``skills`` 是 ``CATALOG`` 里的技能 id，可混正规与副本 NPC 技能。

    同一 id **可以重复出现**（票 03 D8）：重复条目 = 更重的权重。抽取按条目加权无放回，
    结果再按 id 去重，故"重复 = 更容易刷到、抽出来仍不重复"。
    """

    id: Id
    name: str
    skills: tuple[Id, ...] = ()


class RandomSkills(_Frozen):
    """模板的随机技能抽取（票 03 §1）：从 ``pool`` 按条目无放回抽 ``count`` 条。

    重复条目 = 权重（票 03 D8）：候选先去掉该模板自己的初始技能，再按条目抽，最后按
    id 去重（同座不重复）。``count = [0, 0]`` = **固定对手**（"固定对手就是随机池为空的
    模板"，票 03 §1）。
    """

    pool: Id
    count: Span = (0, 0)


class Template(_Frozen):
    """敌人模板（票 03 §1）：敌人不是武将表记录，而是「模板 + 抽到的技能 + 属性加成」。

    技能预算（票 03 D7）：``initial_skills`` 0~4 条，``len(initial_skills) + random.count.max
    ≤`` :data:`MAX_TEMPLATE_SKILLS`（6 = 4 条初始 + 最多 2 条随机）。
    """

    id: Id
    name: str
    band: Id
    """档位：**字符串标签**（票 17 备注）；按档抽只在同 band 内抽。"""

    kingdom: Kingdom | None = None
    """势力（script-batch-2 票 01 §B）：``None`` = 未知，与「没写」同义。

    引擎侧 ``PveSeat.kingdom`` 早就在（雌雄双股剑 / 离间 / 结姻 / 肉林 / 同势力技能都读它），
    缺的只是模板这一段的编辑面与透传。**缺省 ``None``** ⇒ 内置库与旧档一个字节都不动。
    """

    gender: Gender | None = None
    """性别（同上）：``None`` = 未知。``Gender`` 只有男女两档，故"未知"落 ``None``。"""

    armor: int = Field(default=0, ge=0)
    """开局护甲（0 ~ ``sgs.state.ARMOR_CAP``）：上界在语义门 ``_template_errors`` 判。

    与 ``PveSeat.armor`` 同一个上界，但 ``sgs.data`` 不能模块级 import ``sgs.state``
    （后者反向依赖前者），故这里只留 ``ge=0``，上界由那个延迟 import 的判据兜。
    """

    hp: int = Field(ge=1)
    hp_max: int = Field(ge=1)
    initial_skills: tuple[Id, ...] = ()
    random: RandomSkills
    reward: Reward = Field(default_factory=Reward)


class Seat(_Frozen):
    """战斗里的一个座位（票 03 §1、§3）：AI 队友或敌人。

    主角**不在**这里：它是隐式 0 号座（票 03 §3），故两个列表里写 ``role: player``
    会被语义门拒。
    """

    role: SeatRole
    template: Id | None = None
    protected: bool = False
    boss: bool = False


class DrawSpec(_Frozen):
    """按档抽敌人（票 03 §3）：从同 ``band`` 的模板里无放回抽 ``count`` 个。"""

    band: Id
    count: Span


class EnemyDraw(_Frozen):
    """``enemies`` 的"按档抽"形态（票 03 §3）；固定形态是座位数组。"""

    draw: DrawSpec


class GlobalSkillGrant(_Frozen):
    """``grant`` 形态的载荷（M8 票 01，ADR-035）：该阵营**每个座位**各得一条技能。"""

    skill: Id
    """``CATALOG`` 里的技能 id（与事件 ``grant_skill`` 同一判据：语义门查）。"""


class GlobalSkill(_Frozen):
    """副本全局技能的**数据定义**（票 03 §1、§3；M8 票 01 扩成两形态）。

    - ``scale``：对 ``side`` 指定的每座缩放三档属性（M7 口径，房间级引用可逐档覆盖）；
    - ``grant``：对 ``side`` 指定的**每个座位**各授予一条技能（ADR-035）。

    ``scale`` 与 ``grant`` **恰好一个**（语义门 ``script_library.global_skill_form``）；
    ``when`` 是可选条件（与边 / 事件选项共用 :class:`Requirement`），在**编译期**逐座位求值
    （票 07）。它的 id 是**库内** id，不是 ``CATALOG`` 里的技能。
    """

    id: Id
    name: str
    side: GlobalSkillSide
    scale: Scale | None = None
    grant: GlobalSkillGrant | None = None
    when: Requirement | None = None


class GlobalSkillRef(_Frozen):
    """战斗对全局技能的引用（票 03 §3）：可带 ``scale`` 覆盖区间。"""

    skill: Id
    scale: Scale | None = None


class Battle(_Frozen):
    """一场战斗的编排（票 03 §3–§4）。

    ``enemies`` 两路都支持：固定的座位数组，或 ``{draw: {band, count}}`` 按档抽。
    """

    allies: tuple[Seat, ...] = ()
    enemies: tuple[Seat, ...] | EnemyDraw
    victory: PveVictory
    global_skills: tuple[GlobalSkillRef, ...] = ()
    extra_reward: Reward = Field(default_factory=Reward)


class CoinsEffect(_Frozen):
    """事件效果：铜钱增减（正负都行；负 = 花费）。"""

    kind: Literal["coins"]
    amount: int


class SetFlagsEffect(_Frozen):
    """事件效果：设 run 级标签（票 03 §2 的标签闭环）。"""

    kind: Literal["set_flags"]
    flags: tuple[Id, ...]


class GrantSkillEffect(_Frozen):
    """事件效果：直接给一条技能（进背包）。"""

    kind: Literal["grant_skill"]
    skill: Id


class GrantRelicEffect(_Frozen):
    """事件效果：给一件遗物（M8 票 33；用户 2026-12-01「可以是随机的，也可以是指定的」）。

    ``relic`` 写了 = **指定**那一件（语义门照旧核它在 ``CATALOG`` 里）；``None``（缺省）=
    **随机**：结算时从「已启用且尚未拥有」的遗物里均匀抽一件（走 ``script.relic:<节点>``
    子流，见 ``sgs.script.rewards``），一件都抽不出来 ⇒ 走既有的折价（:data:`RELIC_PRICE`
    铜钱）。两种形态是**同一个** ``kind``——判别只在有没有值，效果封闭集仍是 13 种。
    """

    kind: Literal["grant_relic"]
    relic: Id | None = None


class MoraleEffect(_Frozen):
    """事件效果：士气增减（M8 票 02 的跨战斗资源；负 = 损失，到 0 终局）。"""

    kind: Literal["morale"]
    delta: int


class MoraleMaxEffect(_Frozen):
    """事件效果：士气**上限**增减；上限提高时当前值同步 +delta（票 02）。"""

    kind: Literal["morale_max"]
    delta: int


class UpgradeTroopEffect(_Frozen):
    """事件效果：升级兵（M8 票 05；spec §7）。

    四个增量字段**都可选**，但至少要写一个（全空 ⇒ 语义门 ``upgrade_troop_empty`` 判红）：
    ``d_hp_max`` 体力上限、``skills`` 追加的技能 id、``d_armor`` 护甲、``d_start_hand`` 起手牌。
    累积与引擎边界（技能 6 条 / 座位加成 +9 / ``ARMOR_CAP`` / 起手 ≤4）是结算侧的事。
    """

    kind: Literal["upgrade_troop"]
    d_hp_max: int | None = None
    skills: tuple[Id, ...] = ()
    d_armor: int | None = None
    d_start_hand: int | None = None


class TroopCountEffect(_Frozen):
    """事件效果：兵数量增减（M8 票 30；spec §7；用户 2026-12-01 裁定「±N，夹在 0..3」）。

    ``delta`` 非零、``|delta| <= :data:`TROOP_COUNT_DELTA_MAX`：两条都是**数据门**（语义门
    ``script_library.troop_count_out_of_range`` 判红），不静默截断——夹到 ``0..3`` 是**结算**
    的显示语义（``count + delta`` 夹取；到 0 ⇒ ``troop = None``），不是数据可以随便写大的理由。
    没有兵时 ``delta > 0`` 用 :class:`sgs.script.state.Troop` 的初始属性新建一个兵。
    """

    kind: Literal["troop_count"]
    delta: int


class PickSkillEffect(_Frozen):
    """事件效果：**X 选一**技能（M8 票 30；票 33 把 X 变成可填）。

    ``count`` 是候选张数（``1..10``，缺省 3 = 既有的三选一）：候选在结算那一步从
    ``script.reward:<节点>:<n>`` 子流抽定（与战斗奖励**同一条流、同一套抽法**），落进
    ``pending.spec`` 的 :class:`sgs.script.state.PickSpec`——候选数**恰好** ``count``（池子不够
    时有几张给几张）；玩家在既有的战斗奖励卡上选一条后，技能进背包（已拥有 / 满包走既有
    ``_hand_over_skill`` 折价），再续跑该选项剩下的效果。

    ``count == 1`` 不是特殊流程：还是同一张卡、同一个"选一条才继续"，只是卡上只有一个按钮。
    **战斗奖励的 3 选 1 不读这里**（那是 ``Reward.pick k`` 的另一条路径）。
    """

    kind: Literal["pick_skill"]
    count: int = Field(default=3, ge=1, le=PICK_SKILL_COUNT_MAX)
    """候选张数（「X 选一」的 X）：1 ~ :data:`PICK_SKILL_COUNT_MAX`；越界由加载器拒绝。"""

    pool: Id | None = None
    """候选来源的**具名技能池**（库里的 :class:`SkillPool.id`）；``None`` = 学习池。

    给了它就只从池条目里抽（池内重复 = 权重，与模板的随机技能同一套），再减已拥有；
    不给则维持旧票的"价值表启用武将技 − 已拥有"学习池。旧库一个字节不用改。
    """

    rarity: Rarity | None = None
    """只出这一稀有度（**exact**，spec §Q3）；``None`` = 不限。

    过滤读价值表的稀有度（``skill_value``），与抽取权重同一份口径；**与 ``pool`` 是两件独立的
    事**（ADR-044）：不写 ``pool`` 时学习池也照样只出这一档。池子不足 X 时仍是"有几张给几张"
    （``min(X, N)``），一张都没有 ⇒ 空池折铜钱。
    """

    @model_serializer(mode="wrap")
    def _drop_unset_pool_filters(self, handler: Any) -> Any:
        """没写的 ``pool`` / ``rarity`` 不进 JSON：旧库与既有编辑器 API 保持 ``{kind, count}``。

        两个字段都是"可选、缺省 = 旧行为"；把它们以 ``null`` 落盘会让每一份旧事件与
        ``POST /api/script-library/events`` 的回包形状变宽（前端与既有测试按旧形状断言）。
        空 = 没设，语义等价（与 :meth:`Requirement._drop_unset_thresholds` 同一口径）。
        """
        return {
            key: value for key, value in handler(self).items() if value is not None
        }


class OpenReachEffect(_Frozen):
    """事件效果：写入一次性可达性覆盖（M8 票 04 / ADR-034；spec §3）。

    ``scope = all`` ⇒ 下一列全部节点；``random_one`` ⇒ 下一列随机一个（结算时用
    ``script.event:<节点>`` 子流抽定并进存档）。``column`` 目前只有 ``"next"`` 一个合法值。
    """

    kind: Literal["open_reach"]
    scope: Literal["all", "random_one"]
    column: Literal["next"] = "next"


class CloseNodeEffect(_Frozen):
    """事件效果：关掉一个节点（M8 票 04）：只许**同一大节内、列号更大**的节点。

    "同大节 / 更大列"由结算侧判（事件是库级实体，会被多个大节共用，列号在数据层无法判定）。
    """

    kind: Literal["close_node"]
    node: Id


class OpenConvertEffect(_Frozen):
    """事件效果：打开转化台（M8 票 06 / ADR-036）：独立 ``pending.spec``，无参数。"""

    kind: Literal["open_convert"]


class StartBattleEffect(_Frozen):
    """事件效果：事件内转战斗（M8 spec §1/§4；裁定 Q3/Q17）。

    ``battle`` 是 **``kind == battle`` 的房间 id**：它的 ``battle`` 载荷就是要打的这一场，
    输了也按那个房间的种类结算（关节点 + 扣钱扣士气，票 02）。它是 ``battle`` 房除问号池 /
    战斗池之外的第三个合法引用方——"``battle`` 不许挂节点"只管**节点**。
    """

    kind: Literal["start_battle"]
    battle: Id


class RandomTagEffect(_Frozen):
    """事件 / 标签效果：**随机授予 / 失去 X 个标签**（M8 票 34；用户 2026-12-01 追加）。

    - ``mode = grant``：从库里 ``tag_rules[].tag`` 里挑 ``count`` 个**当前没有**的挂上
      （不够就全挂）；
    - ``mode = remove``：从**当前持有且有规则**的标签里随机去掉 ``count`` 个（不够就全去）。

    抽签走 ``script.tag:<节点>``（:data:`sgs.script.rng.TAG_SUBSTREAM`，与进节点的标签求值
    同一条子流）：同 seed 同节点同结果，且不扰动任何既有子流。``count`` 的 ``1..10`` 是
    结构门（:data:`RANDOM_TAG_COUNT_MAX`）；"库里不够"是求值的边界（有几个给几个），不是
    数据错误——与 ``pick_skill`` 池子不够时的口径一致。

    它是第 14 种 ``EventEffect``，因此**事件选项**与**标签触发器**两处都能写。
    """

    kind: Literal["random_tag"]
    mode: Literal["grant", "remove"]
    count: int = Field(default=1, ge=1, le=RANDOM_TAG_COUNT_MAX)


class SetBaguaSlotEffect(_Frozen):
    """事件效果：开辟兵法槽（script-batch-2 票 02；ADR-041）。

    ``count`` 是要开辟的槽数（``1..`` :data:`BAGUA_SLOT_COUNT_MAX`，缺省 1）。槽位由结算侧
    **自动**占：从背包最后一格（索引 23）起、按 ``23, 22, …, 0`` 递减取第一个仍空着的
    **非出战槽**格号（spec §0.4 的布局：兵法槽从右下角往左上长）。今天只有孙子兵法用
    这条效果（1 个槽 ⇒ 恒为 23）；以后再有开辟遗物走同一个入口，不重复授予。

    它是第 15 种 ``EventEffect``，因此**事件选项**、**房间奖惩**与**标签触发器**三处都能写。
    """

    kind: Literal["set_bagua_slot"]
    count: int = Field(default=1, ge=1, le=BAGUA_SLOT_COUNT_MAX)


EventEffect = Annotated[
    CoinsEffect
    | SetFlagsEffect
    | GrantSkillEffect
    | GrantRelicEffect
    | MoraleEffect
    | MoraleMaxEffect
    | UpgradeTroopEffect
    | OpenReachEffect
    | CloseNodeEffect
    | OpenConvertEffect
    | StartBattleEffect
    | TroopCountEffect
    | PickSkillEffect
    | RandomTagEffect
    | SetBaguaSlotEffect,
    Field(discriminator="kind"),
]
"""效果（事件选项 ``options[].effects`` 与标签触发器 ``tag_rules[].triggers[].effects``
**同一套**）：按 ``kind`` 判别，M8 票 34 起 14 种，script-batch-2 票 02 起 **15 种**。

封闭集：加第 15 种要同时改这里、``_event_errors``（新引用 / 参数门）与
``tests/test_script_library.py::EVENT_EFFECTS``（"恰好 N 种"的机械判据）。
票 30 的两种：``troop_count{delta}``（兵数量增减，``delta != 0`` 且 ``|delta| <= 3``）与
``pick_skill{count, pool, rarity}``（X 选一，``1 <= count <= 10``，缺省 3；票 33 把 X 变成
可填，script-batch-2 票 02 加"具名技能池 + 稀有度 exact"；ADR-044 让稀有度对学习池也生效，
且同一个选项可以连写多条——见 :func:`sgs.script.settle._advance_event`）。
票 34 的 ``random_tag{mode, count}``：随机授予 / 失去 X 个标签（``1 <= count <= 10``，
缺省 1），抽签走 ``script.tag:<节点>``。
票 02 的 ``set_bagua_slot{count}``：开辟兵法槽（ADR-041），槽位由结算侧从左下往右上
自动占（``count`` 缺省 1）。
"""


class TagTrigger(_Frozen):
    """``TagRule`` 的一个触发器（M8 票 34 / ADR-037）：进什么房间、满足什么、做什么。

    - ``on``：房间种类（与 :class:`Room` 的 ``kind`` 同一个枚举；``battle`` 虽不是可挂节点
      的种类，写在这里也不会触发——没有节点会以 ``battle`` 被进入）；
    - ``requires``：整份 ``RunState`` 的条件（与边 / 事件选项**同一份** ``Requirement``，
      判据只有 :func:`sgs.script.rewards.requirement_unmet_reason` 一处）；``None`` = 无条件；
    - ``effects``：与事件选项**同一套** :data:`EventEffect`（语义门也只有一份）；
    - ``consume``：触发后移除该标签（ADR-037 的「债券-未使用 → 已使用」那两跳靠的是效果里的
      ``set_flags`` 加一条 ``consume``：一条规则一条触发，消耗与改写各写一处）。
    """

    on: RoomKind
    requires: Requirement | None = None
    effects: tuple[EventEffect, ...] = ()
    consume: bool = False


class TagRule(_Frozen):
    """库级标签规则（M8 票 34 / ADR-037）：标签的「第二个遗物」层。

    与 ``global_skills`` / ``events`` **平级**地进 :class:`ScriptLibrary` 的共享表：一条规则
    声明"哪个 flag 是一个**有规则的标签**、它长什么样、进什么房间时兑现什么"。

    - ``tag``：它监视的 ``run.flags`` 里的标签 id（稳定引用名；``Requirement.flags`` 也引用
      同一个字符串）。**同一个 tag 只许一条规则**（语义门 ``script_library.duplicate_tag``）：
      一个标签两套奖惩会让"进商店为什么扣了两次"没有唯一答案；
    - ``name`` / ``text``：显示名与**悬停说明**（作者内容，展示层只印）；
    - ``triggers``：非空（语义门 ``script_library.tag_triggers_empty``）；进节点时按**数组
      顺序**逐条判，``on`` 命中且 ``requires`` 成立才兑现。

    未登记的 ``flag`` 仍是普通的条件标签——"哪些 flag 是标签"由这张表显式声明（ADR-037
    的语义边界），故删掉规则不会让存档里的 flag 失效，只是它不再是一条**有奖惩的**标签。
    """

    id: Id
    tag: Id
    name: str
    text: str = ""
    triggers: tuple[TagTrigger, ...] = ()


class EventOption(_Frozen):
    """事件的一个选项（票 03 §1）：``requires`` 与边共用标签条件。"""

    text: str
    requires: Requirement = Field(default_factory=Requirement)
    effects: tuple[EventEffect, ...] = ()


class EventColumns(_Frozen):
    """事件自身的列范围（M8 票 01，spec §2/§4）：``{min, max}``，闭区间、含两端。

    抽取侧（票 03）按**当前节点列**过滤；``None`` = 不限列。合法性（``min <= max``）在语义门。
    """

    min: int = Field(ge=0)
    max: int = Field(ge=0)


class Event(_Frozen):
    """事件（票 03 §1）：一段文本 + 若干选项 + 抽取前置（M8 票 29）。

    ``requires`` 是**事件级**的整份 ``RunState`` 条件（与边 / 事件选项共用同一个
    :class:`Requirement`）：不满足时这条事件不进问号池的事件源候选（抽取侧过滤），
    能表达 ``Event.columns`` 表达不了的 run 级要求——如"神秘商人需要背包里至少 3 条技能"。
    """

    id: Id
    name: str
    text: str = ""
    options: tuple[EventOption, ...] = ()
    columns: EventColumns | None = None
    """只在 ``[min, max]`` 列里被抽到（如"大雾迷途不出现在倒数两列"）；``None`` = 不限。"""
    requires: Requirement | None = None
    """抽取前置（整份 ``RunState``）：不满足 ⇒ 事件源不把它当候选；``None`` = 无条件。

    判据只走 :func:`sgs.script.rewards.requirement_unmet_reason`（与事件选项灰显 / 结算
    校验**同一份**），四个下限因此不在抽取侧另写一套阈值判断。
    """


class EventPool(_Frozen):
    """事件池（票 03 §1）：房间按 id 引用。"""

    id: Id
    name: str
    events: tuple[Id, ...] = ()


class QuestionPool(_Frozen):
    """大节级默认问号池（M8 票 01，spec §2）：与 ``EventPool`` 平级的库级实体。

    ``Layer.question_pool`` 按 id 引用它；``Room.pool`` 是房间级**覆盖**（同一种条目类型，
    见 :class:`QuestionEntry`）。三源权重与"整轮去重 / 抽完退化"是票 03 的抽取规则。
    """

    id: Id
    name: str
    entries: tuple[QuestionEntry, ...] = ()


class Room(_Frozen):
    """房间（票 03 §1–§2）：``kind`` 决定它带哪一份载荷。

    - ``story`` / ``elite`` / ``battle`` ⇒ 必须有 ``battle``；
    - ``event`` ⇒ ``event``（单个事件）与 ``event_pool``（事件池）**恰好一个**（M8 票 19）；
    - ``unknown`` ⇒ 必须有非空 ``pool``（问号房的加权池）；
    - ``shop`` ⇒ 三样都不带（库存由价值表现抽）。

    ``is_boss`` 只是**房间语义**（失败即整轮结束、Boss 结算顺序），形状与普通房间同一份。
    """

    id: Id
    name: str
    kind: RoomKind
    text: str = ""
    battle: Battle | None = None
    event: Id | None = None
    """单个事件（M8 票 19）：固定剧情事件直接挂在节点上，不必为它造一个只装一条的池。"""
    event_pool: Id | None = None
    pool: tuple[QuestionEntry, ...] | None = None
    is_boss: bool = False
    on_clear: tuple[EventEffect, ...] = ()
    """房间**完成时**的无条件纯效果列表（ADR-042）：战斗房 = 胜利后，其它房 = 结算完。

    旧形状 ``{"set_flags": […]}``（含内置黄巾那 6 个房间）由下面的 before 校验器折算，
    库头因此**不升**（票 01 §C）。**整份效果列表**由 :func:`sgs.script.settle._finish`
    用事件效果的同一个执行器逐条跑（script-batch-2 票 02）；:func:`room_clear_flags`
    只剩"问号池抽空"那条兜底路径在读。
    """

    on_fail: tuple[EventEffect, ...] = ()
    """战斗房**失败时**的无条件纯效果列表（ADR-042）：只对 ``story`` / ``elite`` 有意义。

    其它房间写它是 advisory（:func:`script_library_warnings`），不是红。
    """

    @field_validator("on_clear", "on_fail", mode="before")
    @classmethod
    def _fold_the_legacy_clear_shape(cls, value: Any) -> Any:
        return _fold_room_effects(value)


def _fold_room_effects(value: Any) -> Any:
    """旧 ``{set_flags: […]}` / :class:`RoomClear` ⇒ 效果列表（**唯一**一处折算）。

    空 ``set_flags`` 折成空列表：旧文档"写完又清空"的那一格不该变成一条空效果。
    ``None``（字段没写）也折成空列表，省掉一处调用方判空。
    """
    flags: Any = None
    if isinstance(value, RoomClear):
        flags = value.set_flags
    elif isinstance(value, Mapping) and set(value) == {"set_flags"}:
        flags = value.get("set_flags") or ()
    else:
        return () if value is None else value
    folded = [{"kind": "set_flags", "flags": list(flags)}] if flags else []
    return folded


def room_clear_flags(room: Room) -> tuple[Id, ...]:
    """房间 ``on_clear`` 里的**标签**（只给"问号池抽空"那条兜底路径读）。

    正常收尾（:func:`sgs.script.settle._finish`）与战败（``_settle_defeat``）在
    script-batch-2 票 02 之后跑**整份**效果列表；``compile._complete_question_with_coins``
    仍是"就地标完成"的兜底、手头没有结算账本，故只取标签（与它文档里"同形的两步"一致）。
    """
    flags: list[Id] = []
    for effect in room.on_clear:
        if isinstance(effect, SetFlagsEffect):
            flags.extend(effect.flags)
    return tuple(flags)


class Layer(_Frozen):
    """大节（票 03 §1–§3）：网格 + 节点 + 边 + 默认缩放曲线 + 默认问号池（M8 票 01）。"""

    id: Id
    name: str
    grid: Grid
    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()
    default_scaling: tuple[Scaling, ...] = ()
    question_pool: Id | None = None
    """默认问号池（``question_pools`` 里的 id）；``Room.pool`` 存在时由房间级**覆盖**。"""


class Script(_Frozen):
    """剧本（票 03 §1）：``roster`` + 大节；大节是它**拥有**的（D30：删剧本级联删大节）。"""

    id: Id
    name: str
    version: int = Field(ge=1)
    """语义版本：编辑器每次保存 +1；**不用于拒绝**（票 03 §7）。"""

    roster: tuple[Id, ...] = ()
    """初始角色候选（3 选 1）：武将 id，**跨全部武将表、不看 ``enabled``**。"""

    layers: tuple[Layer, ...] = ()
    global_skills: tuple[GlobalSkillRef, ...] = ()
    """剧本级全局技能挂点（M8 票 01 / ADR-035）：引用库里的 ``GlobalSkill``，**叠加**在
    房间级 ``battle.global_skills`` 与大节曲线之上（编译期求值归票 07）。"""

    comment: str = ""
    """自由文本备注（作者注 / "数值占位"标记 / 列表页简介）；不影响语义与指纹之外的东西。"""


class ScriptLibrary(_Frozen):
    """一个剧本库（票 14 的进料单位）：库头 + 全部共享表 + 剧本。

    内置库与用户库**同 schema**（spec §7）：内置只是一个只读的库实例。
    """

    script_schema_version: int
    scripts: tuple[Script, ...] = ()
    rooms: tuple[Room, ...] = ()
    templates: tuple[Template, ...] = ()
    skill_pools: tuple[SkillPool, ...] = ()
    events: tuple[Event, ...] = ()
    event_pools: tuple[EventPool, ...] = ()
    question_pools: tuple[QuestionPool, ...] = ()
    """大节级默认问号池（M8 票 01，与 ``event_pools`` 平级）。"""

    global_skills: tuple[GlobalSkill, ...] = ()

    tag_rules: tuple[TagRule, ...] = ()
    """通用标签规则（M8 票 34 / ADR-037，与 ``global_skills`` 平级）：

    库里"哪些 flag 算有奖惩的标签"由这张表声明，未登记的 flag 只是普通条件标签。进节点时
    按**本表的顺序**求值（``run.tags`` 的载荷顺序也是它）。
    """


# ---------------------------------------------------------------------------
# 内容指纹（票 03 §7：审计指纹 / 展示，**不用于拒绝**）
# ---------------------------------------------------------------------------


def canonical_json(value: BaseModel | Mapping[str, Any]) -> str:
    """**规范化 dump**：键序排序、无多余空白、UTF-8 原文。

    指纹的唯一来源是这一处：``script_digest`` / ``library_digest`` 与将来任何"内容指纹"
    都调它，不各自 ``json.dumps``（否则"同内容不同指纹"迟早出现）。
    """
    payload = (
        value.model_dump(mode="json", by_alias=True)
        if isinstance(value, BaseModel)
        else value
    )
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: BaseModel) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def script_digest(script: Script) -> str:
    """一份剧本的内容指纹（``sha256:<hex>``）。

    只覆盖剧本自己的字段（roster / 大节 / 节点 / 边）。**共享表不在内**：房间 / 模板改了
    而剧本没动时，这一份剧本的指纹不变——这是有意的，``Script`` 的指纹回答"这一份剧本
    文档动过没有"，整库的内容指纹用 :func:`library_digest`。
    """
    return _digest(script)


def library_digest(library: ScriptLibrary) -> str:
    """整个库的内容指纹（含全部共享表；"另存为副本"前后比较用它）。"""
    return _digest(library)


# ---------------------------------------------------------------------------
# 三段门
# ---------------------------------------------------------------------------


def _script_version_error(file: str, parsed: Mapping[str, Any]) -> LoadError | None:
    """版本闸门：未知 / 缺失 ``script_schema_version`` 一律拒绝（fail-closed）。

    与 ``loader._version_error`` 同一判据、同一错误码家族，但键名与文案独立：剧本库的
    库头叫 ``script_schema_version``（票 03 §7），不是内容包的 ``schema_version``。
    """
    expected = f"剧本库结构版本之一：{sorted(KNOWN_SCRIPT_SCHEMA_VERSIONS)}"
    if "script_schema_version" not in parsed:
        return LoadError(
            file=file,
            loc="/script_schema_version",
            expected=expected,
            got="缺失",
            rule_id="version.missing",
        )
    value = parsed["script_schema_version"]
    if isinstance(value, bool) or not isinstance(value, int) or value not in KNOWN_SCRIPT_SCHEMA_VERSIONS:
        return LoadError(
            file=file,
            loc="/script_schema_version",
            expected=expected,
            got=repr(value),
            rule_id="version.unknown",
        )
    return None


def _library_from_mapping(file: str, parsed: Mapping[str, Any]) -> ScriptLibrary:
    """版本 → 结构两道门（两档调用方都绕不开：模型建不出来就谈不上"宽松加载"）。"""
    version_error = _script_version_error(file, parsed)
    if version_error is not None:
        raise DataLoadError([version_error])
    try:
        return ScriptLibrary.model_validate(parsed)
    except ValidationError as exc:
        raise DataLoadError(_structural_errors(file, exc)) from exc


class _Entities(NamedTuple):
    """引用目标的**一次**索引：全部 id → 实体（武将只看 id 并集，不看 ``enabled``）。"""

    rooms: dict[str, Room]
    templates: dict[str, Template]
    skill_pools: dict[str, SkillPool]
    events: dict[str, Event]
    event_pools: dict[str, EventPool]
    question_pools: dict[str, QuestionPool]
    global_skills: dict[str, GlobalSkill]
    heroes: frozenset[str]
    catalog: Mapping[str, Any]
    band_counts: dict[str, int]
    """``band`` → 同档模板数（按档抽的"无放回"够不够抽由它回答）。"""


@lru_cache(maxsize=None)
def _all_hero_ids() -> frozenset[str]:
    """跨**全部**武将表的 id 并集（票 03 §6：**不看** ``enabled``，同手选禁将的口径）。"""
    return frozenset(hero.id for table in load_hero_tables() for hero in table.heroes)


def _band_counts(templates: tuple[Template, ...]) -> dict[str, int]:
    """``band`` → 同档模板数：按档抽是**无放回**的，够不够抽要能机械回答。"""
    counts: dict[str, int] = {}
    for template in templates:
        counts[template.band] = counts.get(template.band, 0) + 1
    return counts


def _unique_index(
    errors: list[LoadError], file: str, table: str, entities: Any
) -> dict[str, Any]:
    """把一张表建成 ``id → 实体`` 的索引；重复 id 记一条（保留第一条，引用照常解析）。"""
    index: dict[str, Any] = {}
    for position, entity in enumerate(entities):
        if entity.id in index:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"/{table}/{position}/id",
                    expected=f"{table} 里唯一的 id",
                    got=entity.id,
                    rule_id="script_library.duplicate_id",
                )
            )
            continue
        index[entity.id] = entity
    return index


def _script_errors(
    file: str,
    position: int,
    script: Script,
    entities: _Entities,
) -> list[LoadError]:
    """剧本：roster（3 选 1、跨表解析、不看 enabled）+ 大节 + 剧本级全局技能挂点。"""
    base = f"/scripts/{position}"
    errors: list[LoadError] = []
    if len(script.roster) != 3:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/roster",
                expected="恰好 3 名初始角色候选（开局 3 选 1）",
                got=f"{len(script.roster)} 名",
                rule_id="script_library.roster_size",
            )
        )
    seen_heroes: dict[str, int] = {}
    for index, hero_id in enumerate(script.roster):
        if hero_id in seen_heroes:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/roster/{index}",
                    expected="同一份 roster 里不重复的武将 id",
                    got=hero_id,
                    rule_id="script_library.duplicate_reference",
                )
            )
        elif hero_id not in entities.heroes:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/roster/{index}",
                    expected="武将表里存在的武将 id（跨全部武将表，**不看** enabled）",
                    got=hero_id,
                    rule_id="script_library.unknown_hero",
                )
            )
        else:
            seen_heroes[hero_id] = index
    seen_layers: dict[str, int] = {}
    for index, layer in enumerate(script.layers):
        if layer.id in seen_layers:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/layers/{index}/id",
                    expected="同一剧本里唯一的大节 id",
                    got=layer.id,
                    rule_id="script_library.duplicate_id",
                )
            )
        else:
            seen_layers[layer.id] = index
        errors.extend(_layer_errors(file, f"{base}/layers/{index}", layer, entities))
    for index, reference in enumerate(script.global_skills):
        errors.extend(
            _global_skill_reference_errors(
                file, f"{base}/global_skills/{index}", reference, entities
            )
        )
    return errors


def _layer_errors(
    file: str, base: str, layer: Layer, entities: _Entities
) -> list[LoadError]:
    """大节：节点（网格内、一格一节点、指向房间 / 两池至少一层）+ 边（列前进、端点存在）+ 曲线。

    ``battle`` 不许挂节点（M8 票 08：版本门只收 2，票 01 的 v1 语义分岔已删——一份 v1 文档
    连模型都建不出来）。问号房"房间 pool 与大节 question_pool 两层都没有"也在这一层判红：
    房间是库级共享实体，只有节点这一层知道它被哪个大节用。
    """
    errors: list[LoadError] = []
    if (
        layer.question_pool is not None
        and layer.question_pool not in entities.question_pools
    ):
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/question_pool",
                expected="question_pools 里存在的问号池 id（大节级默认池）",
                got=layer.question_pool,
                rule_id="script_library.unknown_question_pool",
            )
        )
    node_positions: dict[str, int] = {}
    cells: dict[tuple[int, int], str] = {}
    for index, node in enumerate(layer.nodes):
        if node.id in node_positions:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/id",
                    expected="同一大节里唯一的节点 id",
                    got=node.id,
                    rule_id="script_library.duplicate_id",
                )
            )
        else:
            node_positions[node.id] = index
        if node.row >= layer.grid.rows:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/row",
                    expected=f"0 ~ {layer.grid.rows - 1}（grid.rows = {layer.grid.rows}）",
                    got=str(node.row),
                    rule_id="script_library.node_out_of_grid",
                )
            )
        if node.col >= layer.grid.cols:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/col",
                    expected=f"0 ~ {layer.grid.cols - 1}（grid.cols = {layer.grid.cols}）",
                    got=str(node.col),
                    rule_id="script_library.node_out_of_grid",
                )
            )
        cell = (node.row, node.col)
        occupied = cells.get(cell)
        if occupied is not None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}",
                    expected="一格一节点（这一格只属于一个节点）",
                    got=f"({node.row}, {node.col}) 已被 {occupied} 占用",
                    rule_id="script_library.cell_taken",
                )
            )
        else:
            cells[cell] = node.id
        if node.room not in entities.rooms:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/room",
                    expected="rooms 里存在的房间 id",
                    got=node.room,
                    rule_id="script_library.unknown_room",
                )
            )
        elif entities.rooms[node.room].kind is RoomKind.BATTLE:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/room",
                    expected=(
                        "节点可挂 story / elite / event / shop / unknown 房间"
                        "（battle 只给问号池 / 战斗池 / start_battle 引用）"
                    ),
                    got=node.room,
                    rule_id="script_library.battle_room_not_a_node",
                )
            )
        if (
            node.room in entities.rooms
            and entities.rooms[node.room].kind is RoomKind.UNKNOWN
            and entities.rooms[node.room].pool is None
            and layer.question_pool is None
        ):
            # 问号房的两层池（M8 spec §2）：``Room.pool`` 覆盖 → ``Layer.question_pool`` 默认。
            # 都缺 = 这个节点进入时无从揭晓，是**红**（运行时也会 ``script.enter.missing_question_pool``）。
            # 第一列"只抽事件"不是加载期的账（票 25：引擎在抽源前过滤，作者不必自觉）。
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/nodes/{index}/room",
                    expected="问号房写 pool，或本大节写 question_pool（两层池至少一层）",
                    got="两层都没有",
                    rule_id="script_library.question_pool_missing",
                )
            )
    seen_edges: dict[tuple[str, str], int] = {}
    for index, edge in enumerate(layer.edges):
        for field, node_id in (("from", edge.from_), ("to", edge.to)):
            if node_id not in node_positions:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/edges/{index}/{field}",
                        expected="同一大节里存在的节点 id",
                        got=node_id,
                        rule_id="script_library.unknown_node",
                    )
                )
        pair = (edge.from_, edge.to)
        if pair in seen_edges:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/edges/{index}",
                    expected="不重复的 (from, to) 连线（同一对节点只画一次）",
                    got=f"{edge.from_} → {edge.to}",
                    rule_id="script_library.duplicate_reference",
                )
            )
        else:
            seen_edges[pair] = index
        start = (
            layer.nodes[node_positions[edge.from_]]
            if edge.from_ in node_positions
            else None
        )
        end = (
            layer.nodes[node_positions[edge.to]] if edge.to in node_positions else None
        )
        if start is not None and end is not None and end.col <= start.col:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/edges/{index}/to",
                    expected="to.col > from.col（列 = 进度轴，不能回头 / 同列互连）",
                    got=f"from.col={start.col} / to.col={end.col}",
                    rule_id="script_library.edge_not_forward",
                )
            )
    previous_from_col = -1
    for index, scaling in enumerate(layer.default_scaling):
        field = f"{base}/default_scaling/{index}"
        if scaling.from_col <= previous_from_col:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{field}/from_col",
                    expected="严格升序的 from_col（继承按「最后一段 from_col ≤ 当前列」取）",
                    got=f"from_col={scaling.from_col}（前一段 {previous_from_col}）",
                    rule_id="script_library.scaling_not_ascending",
                )
            )
        previous_from_col = max(previous_from_col, scaling.from_col)
        if scaling.from_col >= layer.grid.cols:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{field}/from_col",
                    expected=f"0 ~ {layer.grid.cols - 1}（grid.cols = {layer.grid.cols}）",
                    got=str(scaling.from_col),
                    rule_id="script_library.scaling_out_of_grid",
                )
            )
        for name, span in _scale_fields(scaling):
            if span is not None and span[0] > span[1]:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{field}/{name}",
                        expected="[min, max] 且 min <= max",
                        got=f"[{span[0]}, {span[1]}]",
                        rule_id="script_library.bad_span",
                    )
                )
    return errors


def _seat_errors(
    file: str,
    base: str,
    seat: Seat,
    role: SeatRole,
    list_label: str,
    entities: _Entities,
) -> list[LoadError]:
    """座位：``role`` 与所在列表一致、必须用模板、模板必须存在。"""
    errors: list[LoadError] = []
    if seat.role is not role:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/role",
                expected=(
                    f"role = {role.value}（{list_label} 里的座位都是这一侧；"
                    "主角是隐式 0 号座）"
                ),
                got=seat.role.value,
                rule_id="script_library.seat_role_mismatch",
            )
        )
    if seat.template is None:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/template",
                expected="模板 id（AI 座位用模板：敌人不是武将表记录）",
                got="缺失",
                rule_id="script_library.seat_without_template",
            )
        )
    elif seat.template not in entities.templates:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/template",
                expected="templates 里存在的敌人模板 id",
                got=seat.template,
                rule_id="script_library.unknown_template",
            )
        )
    return errors


def _scale_fields(model: Scale | Scaling) -> Iterator[tuple[str, Span | None]]:
    """三档区间的 ``(字段名, 区间)``：清单的唯一真源是 :class:`Scale` 的字段表。

    不在两个校验器里重抄 ``hp / draw / slash``——重抄的清单迟早与模型漂开一格。
    """
    for name in Scale.model_fields:
        yield name, getattr(model, name)


def _scale_errors(
    file: str, base: str, scale: Scale, *, require_all: bool
) -> list[LoadError]:
    """三档属性区间：定义处必须齐全，引用处可以逐字段覆盖；两处都查 ``min <= max``。"""
    errors: list[LoadError] = []
    spans = tuple(_scale_fields(scale))
    missing = [name for name, span in spans if span is None]
    if require_all and missing:
        errors.append(
            LoadError(
                file=file,
                loc=base,
                expected="hp / draw / slash 三档区间齐全（副本全局技能的定义）",
                got="缺 " + "、".join(missing),
                rule_id="script_library.scale_incomplete",
            )
        )
    for name, span in spans:
        if span is not None and span[0] > span[1]:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/{name}",
                    expected="[min, max] 且 min <= max",
                    got=f"[{span[0]}, {span[1]}]",
                    rule_id="script_library.bad_span",
                )
            )
    return errors


def _battle_errors(
    file: str, base: str, battle: Battle, entities: _Entities
) -> list[LoadError]:
    """战斗：座位数与两侧数量、座位自述、胜负条件与 Boss 座位、全局技能引用。"""
    errors: list[LoadError] = []
    if len(battle.allies) > 2:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/allies",
                expected="0 ~ 2 座 AI 队友",
                got=f"{len(battle.allies)} 座",
                rule_id="script_library.ally_count",
            )
        )
    for index, seat in enumerate(battle.allies):
        errors.extend(
            _seat_errors(
                file,
                f"{base}/allies/{index}",
                seat,
                SeatRole.ALLY,
                "allies（AI 队友）",
                entities,
            )
        )
    enemies = battle.enemies
    if isinstance(enemies, EnemyDraw):
        low, high = enemies.draw.count
        enemy_span_legal = 1 <= low <= high <= 4
        if not enemy_span_legal:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/enemies/draw/count",
                    expected="1 <= min <= max <= 4（按档抽的敌人数）",
                    got=f"[{low}, {high}]",
                    rule_id="script_library.enemy_count",
                )
            )
        enemy_seats: tuple[Seat, ...] = ()
        enemy_span = (low, high)
        available = entities.band_counts.get(enemies.draw.band, 0)
        if available == 0:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/enemies/draw/band",
                    expected="至少一条敌人模板的 band",
                    got=enemies.draw.band,
                    rule_id="script_library.unknown_band",
                )
            )
        elif enemy_span_legal and high > available:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/enemies/draw/count",
                    expected=f"不超过同 band 的模板数（{available} 条）",
                    got=f"[{low}, {high}]",
                    rule_id="script_library.draw_exceeds_band",
                )
            )
    else:
        enemy_span_legal = 1 <= len(enemies) <= 4
        if not enemy_span_legal:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/enemies",
                    expected="1 ~ 4 座敌人",
                    got=f"{len(enemies)} 座",
                    rule_id="script_library.enemy_count",
                )
            )
        enemy_seats = enemies
        enemy_span = (len(enemies), len(enemies))
    for index, seat in enumerate(enemy_seats):
        errors.extend(
            _seat_errors(
                file,
                f"{base}/enemies/{index}",
                seat,
                SeatRole.ENEMY,
                "enemies（敌方）",
                entities,
            )
        )
    if len(battle.allies) <= 2 and enemy_span_legal:
        low_total = 1 + len(battle.allies) + enemy_span[0]
        high_total = 1 + len(battle.allies) + enemy_span[1]
        if low_total < 2 or high_total > 5:
            errors.append(
                LoadError(
                    file=file,
                    loc=base,
                    expected="座位总数 2 ~ 5（主角 1 + allies + enemies）",
                    got=f"{low_total}" if low_total == high_total else f"{low_total} ~ {high_total}",
                    rule_id="script_library.seat_count",
                )
            )
    boss_seats = [seat for seat in (*battle.allies, *enemy_seats) if seat.boss]
    for index, seat in enumerate(enemy_seats):
        if seat.protected:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/enemies/{index}/protected",
                    expected="受保护对象只能是一名 AI 队友（PveConfig.protected_ally 是 ALLY 座位）",
                    got="protected = true",
                    rule_id="script_library.protected_seat",
                )
            )
    protected_allies = [
        index for index, seat in enumerate(battle.allies) if seat.protected
    ]
    if len(protected_allies) > 1:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/allies",
                expected="最多一名受保护队友（逐场只有一个 protected_ally）",
                got=f"{len(protected_allies)} 名",
                rule_id="script_library.protected_seat",
            )
        )
    victory = battle.victory
    if victory.kind is PveVictoryKind.SLAY_BOSS:
        if len(boss_seats) != 1:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/victory",
                    expected="victory 是 slay_boss ⇒ 恰好一个 boss: true 的敌方座位",
                    got=f"{len(boss_seats)} 个 boss 座位",
                    rule_id="script_library.boss_seat",
                )
            )
    elif len(boss_seats) > 1:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/victory",
                expected="一场战斗最多一个 boss 座位",
                got=f"{len(boss_seats)} 个 boss 座位",
                rule_id="script_library.boss_seat",
            )
        )
    round_based = victory.kind in (
        PveVictoryKind.SURVIVE_ROUNDS,
        PveVictoryKind.ROUT_WITHIN_ROUNDS,
    )
    if round_based and (victory.rounds is None or victory.rounds < 1):
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/victory",
                expected=f"{victory.kind.value} 必须带正整数 rounds",
                got=repr(victory.rounds),
                rule_id="script_library.victory_rounds",
            )
        )
    elif not round_based and victory.rounds is not None:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/victory",
                expected=f"{victory.kind.value} 不接受 rounds",
                got=repr(victory.rounds),
                rule_id="script_library.victory_rounds",
            )
        )
    for index, reference in enumerate(battle.global_skills):
        errors.extend(
            _global_skill_reference_errors(
                file, f"{base}/global_skills/{index}", reference, entities
            )
        )
    return errors


def _question_entry_key(entry: QuestionEntry) -> str:
    """条目身份（判"同池重复"用）：``source`` + 它引用的目标，一起构成键。"""
    if entry.source is QuestionSource.EVENT_POOL:
        return f"event_pool:{entry.event_pool or ''}"
    if entry.source is QuestionSource.BATTLE_POOL:
        return "battle_pool:" + "|".join(entry.battle_rooms)
    return f"room:{entry.room or ''}"


def _question_entry_errors(
    file: str, base: str, entry: QuestionEntry, entities: _Entities
) -> list[LoadError]:
    """问号池的一行（M8 票 01）：按 ``source`` 校验它引用的**那一个**目标。

    - ``room`` ⇒ 存在的非 unknown 房间（问号池不许递归）；
    - ``event_pool`` ⇒ 存在的 ``event_pools`` 条目；
    - ``battle_pool`` ⇒ 非空、逐个存在且 ``kind == battle`` 的房间列表（条目就是房间 id）。

    未被 ``source`` 选中的引用字段不读（``extra="forbid"`` 只管拼错的键）。
    """
    errors: list[LoadError] = []
    if entry.source is QuestionSource.ROOM:
        if entry.room is None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/room",
                    expected="source = room 时必须写 room（一个房间 id）",
                    got="缺失",
                    rule_id="script_library.question_entry_source_missing",
                )
            )
        else:
            target = entities.rooms.get(entry.room)
            if target is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/room",
                        expected="rooms 里存在的房间 id",
                        got=entry.room,
                        rule_id="script_library.unknown_room",
                    )
                )
            elif target.kind is RoomKind.UNKNOWN:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/room",
                        expected="非 unknown 房间（问号池不许递归）",
                        got=entry.room,
                        rule_id="script_library.unknown_room_recursive",
                    )
                )
    elif entry.source is QuestionSource.EVENT_POOL:
        if entry.event_pool is None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/event_pool",
                    expected="source = event_pool 时必须写 event_pool（一个事件池 id）",
                    got="缺失",
                    rule_id="script_library.question_entry_source_missing",
                )
            )
        elif entry.event_pool not in entities.event_pools:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/event_pool",
                    expected="event_pools 里存在的事件池 id",
                    got=entry.event_pool,
                    rule_id="script_library.unknown_event_pool",
                )
            )
    else:
        if not entry.battle_rooms:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/battle_rooms",
                    expected="source = battle_pool 时必须写非空的 battle_rooms（房间 id 列表）",
                    got="0 项",
                    rule_id="script_library.question_entry_source_missing",
                )
            )
        for index, room_id in enumerate(entry.battle_rooms):
            target = entities.rooms.get(room_id)
            if target is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/battle_rooms/{index}",
                        expected="rooms 里存在的房间 id",
                        got=room_id,
                        rule_id="script_library.unknown_room",
                    )
                )
            elif target.kind is not RoomKind.BATTLE:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/battle_rooms/{index}",
                        expected="kind = battle 的房间（战斗池条目）",
                        got=f"{room_id}（kind={target.kind.value}）",
                        rule_id="script_library.battle_pool_not_a_battle_room",
                    )
                )
    return errors


def _question_entries_errors(
    file: str, base: str, entries: tuple[QuestionEntry, ...], entities: _Entities
) -> list[LoadError]:
    """问号池骨架（``Room.pool`` 与 ``QuestionPool.entries`` 共用同一口径）。

    非空、逐条引用（:func:`_question_entry_errors`）、同池不重复（``source + 目标`` 相同）。
    """
    errors: list[LoadError] = []
    if not entries:
        errors.append(
            LoadError(
                file=file,
                loc=base,
                expected="非空的问号池",
                got="0 项",
                rule_id="script_library.pool_empty",
            )
        )
    seen: dict[str, int] = {}
    for index, entry in enumerate(entries):
        errors.extend(_question_entry_errors(file, f"{base}/{index}", entry, entities))
        key = _question_entry_key(entry)
        if key in seen:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/{index}",
                    expected="同一问号池里不重复的 source + 目标",
                    got=f"{entry.source.value} → {key.split(':', 1)[1]}",
                    rule_id="script_library.duplicate_reference",
                )
            )
        else:
            seen[key] = index
    return errors


def _question_pool_errors(
    file: str, base: str, pool: tuple[QuestionEntry, ...], entities: _Entities
) -> list[LoadError]:
    """房间级问号池（``Room.pool``，v1 的加权房间池 / v2 的覆盖池）。"""
    return _question_entries_errors(file, base, pool, entities)


def _question_pool_entity_errors(
    file: str, position: int, pool: QuestionPool, entities: _Entities
) -> list[LoadError]:
    """大节级默认问号池（``question_pools`` 表）：与房间级池同一口径。"""
    return _question_entries_errors(
        file, f"/question_pools/{position}/entries", pool.entries, entities
    )


def _event_room_payload_errors(file: str, base: str, room: Room) -> list[LoadError]:
    """事件房的载荷门（M8 票 19）：``event`` 与 ``event_pool`` **恰好一个**。

    ``loc`` 指到**房间**而不是某个载荷键：两种写错（都写 / 都不写）都不是"某个键缺失或多余"，
    而是这一格的两形态没落地，指到具体键会让人以为删掉那个键就对了。
    """
    present = [name for name in _EVENT_ROOM_PAYLOADS if getattr(room, name) is not None]
    if len(present) == 1:
        return []
    got = "event 与 event_pool 都写了" if present else "event 与 event_pool 都没写"
    return [
        LoadError(
            file=file,
            loc=base,
            expected="事件房恰好写 event（单个事件）或 event_pool（事件池）之一",
            got=got,
            rule_id="script_library.event_room_payload",
        )
    ]


def _room_errors(
    file: str, position: int, room: Room, entities: _Entities
) -> list[LoadError]:
    """房间：``kind`` 决定载荷；``is_boss`` 只属于剧情战 / 精英战；载荷里的引用一次查完。"""
    base = f"/rooms/{position}"
    errors: list[LoadError] = []
    payloads = (
        ("battle", room.battle),
        ("event", room.event),
        ("event_pool", room.event_pool),
        ("pool", room.pool),
    )
    required = _PAYLOAD_BY_KIND[room.kind]
    for name, value in payloads:
        if name in required:
            if value is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/{name}",
                        expected=f"{room.kind.value} 房间必须带 {name} 载荷",
                        got="缺失",
                        rule_id="script_library.room_payload_missing",
                    )
                )
        elif room.kind is RoomKind.EVENT and name in _EVENT_ROOM_PAYLOADS:
            # 事件房的两个载荷由 ``_event_room_payload_errors`` 判"恰好一个"（M8 票 19）。
            continue
        elif name == "pool" and room.kind is RoomKind.UNKNOWN:
            # 问号房的 ``pool`` 是**可选覆盖**（M8 票 08）：不写就吃大节默认池，
            # "两条都没有"由节点那一层报（见 ``_layer_errors``）。
            continue
        elif value is not None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/{name}",
                    expected=f"{room.kind.value} 房间不带 {name}（载荷由 kind 决定）",
                    got="写了",
                    rule_id="script_library.room_payload_unexpected",
                )
            )
    if room.kind is RoomKind.EVENT:
        errors.extend(_event_room_payload_errors(file, base, room))
    boss_kinds = (RoomKind.STORY, RoomKind.ELITE)
    if room.is_boss and room.kind not in boss_kinds:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/is_boss",
                expected=(
                    "只有 "
                    + " / ".join(kind.value for kind in boss_kinds)
                    + " 房间可以标 is_boss"
                ),
                got=f"kind={room.kind.value}",
                rule_id="script_library.boss_room_not_a_battle",
            )
        )
    if room.battle is not None:
        errors.extend(_battle_errors(file, f"{base}/battle", room.battle, entities))
    # 完成时 / 失败时两份奖惩：**同一套**效果语义门（票 01 §C，不写第二份）。
    for slot in ("on_clear", "on_fail"):
        for effect_index, effect in enumerate(getattr(room, slot)):
            errors.extend(
                _effect_errors(file, f"{base}/{slot}/{effect_index}", effect, entities)
            )
    if room.pool is not None:
        errors.extend(_question_pool_errors(file, f"{base}/pool", room.pool, entities))
    if room.event_pool is not None and room.event_pool not in entities.event_pools:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/event_pool",
                expected="event_pools 里存在的事件池 id",
                got=room.event_pool,
                rule_id="script_library.unknown_event_pool",
            )
        )
    if room.event is not None and room.event not in entities.events:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/event",
                expected="events 里存在的事件 id",
                got=room.event,
                rule_id="script_library.unknown_event",
            )
        )
    return errors


def _template_errors(
    file: str, position: int, template: Template, entities: _Entities
) -> list[LoadError]:
    """模板：体力、初始技能（0~4、∈ ``CATALOG``、不重复）、随机抽取的池与次数。

    两条**技能预算**判据（票 03 D7）也在这里一次报完，故旧用户库在编辑器保存时就标红，
    不再等进房间才炸（``script.compile.too_many_skills``）：

    - 初始技能 0 ~ :data:`MAX_TEMPLATE_INITIAL_SKILLS` 条；
    - ``len(initial_skills) + count.max ≤`` :data:`MAX_TEMPLATE_SKILLS`；
    - ``count.max`` 的名额按**不同 id 数**（池 − 该模板初始技能）——重复条目只加权、
      不增名额（票 03 D8）。
    """
    base = f"/templates/{position}"
    errors: list[LoadError] = []
    # 护甲上界的**唯一真源**仍是引擎的 ARMOR_CAP；`sgs.state` 反向依赖本模块，
    # 故与 `PveSeat` 的判据同姿态做一次延迟 import（不在地面写一个 5）。
    from sgs.state import ARMOR_CAP

    if template.armor > ARMOR_CAP:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/armor",
                expected=f"0 ~ {ARMOR_CAP}（引擎的护甲上限 ARMOR_CAP）",
                got=str(template.armor),
                rule_id="script_library.template_armor",
            )
        )
    if template.hp > template.hp_max:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/hp",
                expected=f"不超过体力上限（hp_max = {template.hp_max}）",
                got=str(template.hp),
                rule_id="script_library.template_hp",
            )
        )
    pool = entities.skill_pools.get(template.random.pool)
    if pool is None:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/random/pool",
                expected="skill_pools 里存在的技能池 id",
                got=template.random.pool,
                rule_id="script_library.unknown_pool",
            )
        )
    low, high = template.random.count
    if not 0 <= low <= high:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/random/count",
                expected="0 <= min <= max 的两元素区间（[0, 0] = 固定对手）",
                got=f"[{low}, {high}]",
                rule_id="script_library.random_count",
            )
        )
    else:
        if pool is not None:
            available = len(set(pool.skills) - set(template.initial_skills))
            if high > available:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/random/count",
                        expected=(
                            f"不超过技能池里的**不同**技能数（{available} 条："
                            "不同 id 且排除该模板的初始技能）"
                        ),
                        got=f"[{low}, {high}]",
                        rule_id="script_library.random_count_exceeds_pool",
                    )
                )
        if len(template.initial_skills) + high > MAX_TEMPLATE_SKILLS:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/random/count",
                    expected=(
                        f"len(initial_skills) + count.max ≤ {MAX_TEMPLATE_SKILLS}"
                        "（4 条初始 + 最多 2 条随机）"
                    ),
                    got=f"{len(template.initial_skills)} + {high}",
                    rule_id="script_library.template_skill_budget",
                )
            )
    if len(template.initial_skills) > MAX_TEMPLATE_INITIAL_SKILLS:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/initial_skills",
                expected=f"0 ~ {MAX_TEMPLATE_INITIAL_SKILLS} 条初始技能",
                got=f"{len(template.initial_skills)} 条",
                rule_id="script_library.initial_skills_count",
            )
        )
    seen: dict[str, int] = {}
    for index, skill_id in enumerate(template.initial_skills):
        if skill_id not in entities.catalog:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/initial_skills/{index}",
                    expected="CATALOG 里已登记的技能 id",
                    got=skill_id,
                    rule_id="script_library.unknown_skill",
                )
            )
        elif skill_id in seen:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/initial_skills/{index}",
                    expected="同一模板里不重复的初始技能 id（重复的随机技能另有去重口径）",
                    got=skill_id,
                    rule_id="script_library.duplicate_reference",
                )
            )
        else:
            seen[skill_id] = index
    return errors


def _skill_pool_errors(
    file: str, position: int, pool: SkillPool, entities: _Entities
) -> list[LoadError]:
    """技能池：``skills`` 都要在 ``CATALOG`` 里。

    **同池重复 id 合法**（票 03 D8）：重复条目 = 该技能更重的权重（按条目加权无放回抽，
    抽出的结果再按 id 去重）。每个引用点**恰好一条** ``LoadError``（未知 id 优先，票 35
    与 :func:`_event_pool_errors` 的统一口径）。
    """
    base = f"/skill_pools/{position}"
    errors: list[LoadError] = []
    for index, skill_id in enumerate(pool.skills):
        if skill_id not in entities.catalog:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/skills/{index}",
                    expected="CATALOG 里已登记的技能 id",
                    got=skill_id,
                    rule_id="script_library.unknown_skill",
                )
            )
    return errors


def _event_errors(
    file: str, position: int, event: Event, entities: _Entities
) -> list[LoadError]:
    """事件：列范围 + 效果里的引用与参数门（M8 票 01 扩到 11 种，票 30 到 13 种，票 34 到 14 种）。

    效果逐条走**唯一那份**语义门 :func:`_effect_errors`（标签触发器读同一份）：引用一律指向
    库内实体，参数门见那个函数的说明。
    ``open_reach`` / ``close_node`` 的"下一列 / 更大列"要按**使用它的大节**判，事件是库级
    实体（一个大节里的事件可被另一个大节共用），故那两条留给结算侧（票 04），此处不查。
    """
    base = f"/events/{position}"
    errors: list[LoadError] = []
    columns = event.columns
    if columns is not None and columns.min > columns.max:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/columns",
                expected="[min, max] 且 min <= max",
                got=f"[{columns.min}, {columns.max}]",
                rule_id="script_library.bad_span",
            )
        )
    for option_index, option in enumerate(event.options):
        for effect_index, effect in enumerate(option.effects):
            errors.extend(
                _effect_errors(
                    file,
                    f"{base}/options/{option_index}/effects/{effect_index}",
                    effect,
                    entities,
                )
            )
    return errors


def _effect_errors(
    file: str, loc: str, effect: EventEffect, entities: _Entities
) -> list[LoadError]:
    """**一条**效果的语义门（事件选项与标签触发器共用这一份，M8 票 34 从 ``_event_errors`` 提出）。

    引用一律指向库内实体：``grant_skill`` / ``upgrade_troop.skills`` ⇒ ``CATALOG``、
    ``grant_relic`` ⇒ ``CATALOG`` 的遗物（``relic`` 缺省 = 随机，没有要查的 id）、
    ``start_battle`` ⇒ ``kind == battle`` 的房间。
    参数门：``upgrade_troop`` 至少一个增量、``troop_count.delta`` 非零且 ``|delta| <= 3``；
    ``pick_skill.count`` / ``random_tag.count`` 的 ``1..10`` 是**结构门**（字段上的
    ``Field(ge=1, le=...)``），不是这里查的。
    ``open_reach`` / ``close_node`` 的"下一列 / 更大列"要按**使用它的大节**判（库级实体会被
    多个大节共用），故那两条留给结算侧（票 04），此处不查。
    """
    errors: list[LoadError] = []
    if isinstance(effect, GrantSkillEffect) and effect.skill not in entities.catalog:
        errors.append(
            LoadError(
                file=file,
                loc=f"{loc}/skill",
                expected="CATALOG 里已登记的技能 id",
                got=effect.skill,
                rule_id="script_library.unknown_skill",
            )
        )
    # 票 33：``relic is None`` 是**随机**形态（结算时从未拥有的里抽），没有可查的 id；
    # 写了 id 才是"指定"，照旧核它在 CATALOG 里。
    if (
        isinstance(effect, GrantRelicEffect)
        and effect.relic is not None
        and effect.relic not in entities.catalog
    ):
        errors.append(
            LoadError(
                file=file,
                loc=f"{loc}/relic",
                expected="CATALOG 里已登记的遗物技能 id",
                got=effect.relic,
                rule_id="script_library.unknown_relic",
            )
        )
    if isinstance(effect, PickSkillEffect) and effect.pool is not None:
        # script-batch-2 票 02：具名技能池（池内重复 = 权重）；``None`` 是旧票的学习池。
        if effect.pool not in entities.skill_pools:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{loc}/pool",
                    expected="skill_pools 里存在的技能池 id",
                    got=effect.pool,
                    rule_id="script_library.unknown_pool",
                )
            )
    if isinstance(effect, UpgradeTroopEffect):
        if (
            effect.d_hp_max is None
            and not effect.skills
            and effect.d_armor is None
            and effect.d_start_hand is None
        ):
            errors.append(
                LoadError(
                    file=file,
                    loc=loc,
                    expected=(
                        "至少一个增量（d_hp_max / skills / d_armor / d_start_hand）"
                    ),
                    got="四个字段都没写",
                    rule_id="script_library.upgrade_troop_empty",
                )
            )
        for skill_index, skill_id in enumerate(effect.skills):
            if skill_id not in entities.catalog:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{loc}/skills/{skill_index}",
                        expected="CATALOG 里已登记的技能 id",
                        got=skill_id,
                        rule_id="script_library.unknown_skill",
                    )
                )
    if isinstance(effect, TroopCountEffect):
        if effect.delta == 0 or abs(effect.delta) > TROOP_COUNT_DELTA_MAX:
            errors.append(
                LoadError(
                    file=file,
                    loc=loc,
                    expected=(f"非零且 |delta| <= {TROOP_COUNT_DELTA_MAX}"),
                    got=f"delta = {effect.delta}",
                    rule_id="script_library.troop_count_out_of_range",
                )
            )
    if isinstance(effect, StartBattleEffect):
        target = entities.rooms.get(effect.battle)
        if target is None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{loc}/battle",
                    expected="rooms 里存在的房间 id",
                    got=effect.battle,
                    rule_id="script_library.unknown_room",
                )
            )
        elif target.kind is not RoomKind.BATTLE:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{loc}/battle",
                    expected="kind = battle 的房间（事件内转战斗要打的就是它的载荷）",
                    got=f"{effect.battle}（kind={target.kind.value}）",
                    rule_id="script_library.start_battle_not_a_battle_room",
                )
            )
    return errors


def _event_pool_errors(
    file: str, position: int, pool: EventPool, entities: _Entities
) -> list[LoadError]:
    """事件池：``events`` 都要存在，且同池不重复（与 :func:`_skill_pool_errors` 同一口径）。

    每个引用点**恰好一条** ``LoadError``（票 35）：未知 id 优先报"引用不存在的东西"，
    不再同时报 ``duplicate_reference``——目标都不存在时"重复"没有独立语义。两张池表
    （技能池 / 事件池）因此对同一份坏数据报同样的条数，``loc`` 各自指向自己的引用方。
    """
    base = f"/event_pools/{position}"
    errors: list[LoadError] = []
    seen: dict[str, int] = {}
    for index, event_id in enumerate(pool.events):
        if event_id not in entities.events:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/events/{index}",
                    expected="events 里存在的事件 id",
                    got=event_id,
                    rule_id="script_library.unknown_event",
                )
            )
        elif event_id in seen:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/events/{index}",
                    expected="同一事件池里不重复的事件 id",
                    got=event_id,
                    rule_id="script_library.duplicate_reference",
                )
            )
        else:
            seen[event_id] = index
    return errors


def _global_skill_reference_errors(
    file: str, base: str, reference: GlobalSkillRef, entities: _Entities
) -> list[LoadError]:
    """一条全局技能引用的三条判据（房间级与剧本级共用同一份）。

    1. 引用的 id 必须在库的 ``global_skills`` 表里（断链指向引用方）；
    2. 引用处的 ``scale`` 覆盖只对 ``scale`` 形态有意义——指着 ``grant`` 形态还写覆盖 =
       写了不生效，判红（``script_library.global_skill_scale_on_grant``）；
    3. 覆盖本身的三档区间照旧逐档查（``require_all=False``：缺的档取定义里的值）。
    """
    errors: list[LoadError] = []
    definition = entities.global_skills.get(reference.skill)
    if definition is None:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/skill",
                expected="global_skills 里存在的副本全局技能 id",
                got=reference.skill,
                rule_id="script_library.unknown_global_skill",
            )
        )
    if reference.scale is None:
        return errors
    if definition is not None and definition.grant is not None:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/scale",
                expected="只对 scale 形态写区间覆盖（grant 形态没有区间）",
                got=definition.id,
                rule_id="script_library.global_skill_scale_on_grant",
            )
        )
        return errors
    errors.extend(
        _scale_errors(file, f"{base}/scale", reference.scale, require_all=False)
    )
    return errors


def _global_skill_errors(
    file: str, position: int, skill: GlobalSkill, entities: _Entities
) -> list[LoadError]:
    """副本全局技能（M8 票 01 / ADR-035）：**两形态恰好一个**，各自再查自己的载荷。

    - ``scale``：三档区间必须齐全（M7 口径；引用处可逐档覆盖）；
    - ``grant``：``skill`` 必须在 ``CATALOG`` 里（与事件 ``grant_skill`` 同一判据）。

    ``when`` 只是条件（``Requirement``），由票 07 在编译期求值；数据层不判它的语义。
    """
    base = f"/global_skills/{position}"
    scale_form = skill.scale is not None
    grant_form = skill.grant is not None
    if scale_form == grant_form:
        return [
            LoadError(
                file=file,
                loc=base,
                expected="scale 与 grant 恰好一个（两种形态互斥）",
                got="两个都写了" if scale_form else "两个都没写",
                rule_id="script_library.global_skill_form",
            )
        ]
    if skill.scale is not None:
        return _scale_errors(file, f"{base}/scale", skill.scale, require_all=True)
    grant = skill.grant
    if grant is not None and grant.skill not in entities.catalog:
        return [
            LoadError(
                file=file,
                loc=f"{base}/grant/skill",
                expected="CATALOG 里已登记的技能 id",
                got=grant.skill,
                rule_id="script_library.unknown_skill",
            )
        ]
    return []


_TAG_EFFECTS_NEEDING_A_SETTLE_PASS: dict[str, str] = {
    "start_battle": "节点内推进，要换掉这个节点的 pending",
    "pick_skill": "节点内推进，要打开一次 X 选一",
    "open_convert": "节点内推进，要打开转化台",
    "open_reach": "写的是下一次进入才生效的覆盖（这一步的 pending 落盘会把它清掉）",
}
"""标签触发器**不能用**的效果种类（M8 票 34；理由见 :func:`_tag_rule_errors`）。

白名单之外的效果都不必在这里登记：资源类效果（铜钱 / 士气 / 标签 / 背包 / 遗物 / 兵 /
``random_tag``）在进入节点时都能如实兑现。
"""


def _tag_rule_errors(
    file: str, library: ScriptLibrary, entities: _Entities
) -> list[LoadError]:
    """``TagRule`` 的四条加载门（M8 票 34 / ADR-037；与事件同一姿态、同一个错误码家族）。

    1. ``tag`` 唯一（一个标签一套奖惩）：``script_library.duplicate_tag``；
    2. ``triggers`` 非空（空表 = 一条永不触发的规则）：``script_library.tag_triggers_empty``；
    3. 效果逐条过 :func:`_effect_errors`（**同一份**语义门，不另抄一套引用 / 参数判据）；
    4. 进入节点时兑现不了的效果判红（``script_library.tag_effect_not_allowed``）：``start_battle``
       / ``pick_skill`` / ``open_convert`` 是"节点内推进"（要换掉这个节点的 ``pending``），
       ``open_reach`` 写的是**下一次进入**才生效的覆盖——标签求值发生在 ``pending`` 生成之前、
       且在同一个节点内不会再有第二拍，写下去的效果会被结算清掉。静默接受等于让作者写的
       效果永远不生效，故按"坏效果"判红。

    ``on`` 不必另外判：它的类型就是 :class:`RoomKind`，"不是房间种类"连模型都建不出来
    （结构门 ``structure.enum``，与 ``rooms/<n>/kind`` 同一条）。
    """
    errors: list[LoadError] = []
    seen_tags: dict[str, int] = {}
    for position, rule in enumerate(library.tag_rules):
        base = f"/tag_rules/{position}"
        if rule.tag in seen_tags:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/tag",
                    expected="全库唯一的标签 id（一个标签只能有一套奖惩）",
                    got=rule.tag,
                    rule_id="script_library.duplicate_tag",
                )
            )
        else:
            seen_tags[rule.tag] = position
        if not rule.triggers:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/triggers",
                    expected="至少一个触发器（on / requires / effects / consume）",
                    got="空表",
                    rule_id="script_library.tag_triggers_empty",
                )
            )
        for trigger_index, trigger in enumerate(rule.triggers):
            for effect_index, effect in enumerate(trigger.effects):
                loc = f"{base}/triggers/{trigger_index}/effects/{effect_index}"
                errors.extend(_effect_errors(file, loc, effect, entities))
                if effect.kind in _TAG_EFFECTS_NEEDING_A_SETTLE_PASS:
                    errors.append(
                        LoadError(
                            file=file,
                            loc=loc,
                            expected=(
                                "进入节点时兑现得了的效果（铜钱 / 士气 / 标签 / 背包 / "
                                "遗物 / 兵 / random_tag）"
                            ),
                            got=f"{effect.kind}：{_TAG_EFFECTS_NEEDING_A_SETTLE_PASS[effect.kind]}",
                            rule_id="script_library.tag_effect_not_allowed",
                        )
                    )
    return errors


def _semantic_errors(file: str, library: ScriptLibrary) -> list[LoadError]:
    """结构通过之后的语义校验；**一次扫完**全部跨表引用（票 03 §6）。

    引用目标先建一次索引，再逐个引用方各扫一遍——所以断链会**一次报完**，
    且每条 ``loc`` 都指向**引用方**、``expected`` 点名被引用对象。
    """
    from sgs.skills import CATALOG

    errors: list[LoadError] = []
    entities = _Entities(
        rooms=_unique_index(errors, file, "rooms", library.rooms),
        templates=_unique_index(errors, file, "templates", library.templates),
        skill_pools=_unique_index(errors, file, "skill_pools", library.skill_pools),
        events=_unique_index(errors, file, "events", library.events),
        event_pools=_unique_index(errors, file, "event_pools", library.event_pools),
        question_pools=_unique_index(
            errors, file, "question_pools", library.question_pools
        ),
        global_skills=_unique_index(
            errors, file, "global_skills", library.global_skills
        ),
        heroes=_all_hero_ids(),
        catalog=CATALOG,
        band_counts=_band_counts(library.templates),
    )
    _unique_index(errors, file, "scripts", library.scripts)
    _unique_index(errors, file, "tag_rules", library.tag_rules)
    errors.extend(_tag_rule_errors(file, library, entities))
    for position, script in enumerate(library.scripts):
        errors.extend(_script_errors(file, position, script, entities))
    for position, room in enumerate(library.rooms):
        errors.extend(_room_errors(file, position, room, entities))
    for position, template in enumerate(library.templates):
        errors.extend(_template_errors(file, position, template, entities))
    for position, pool in enumerate(library.skill_pools):
        errors.extend(_skill_pool_errors(file, position, pool, entities))
    for position, event in enumerate(library.events):
        errors.extend(_event_errors(file, position, event, entities))
    for position, pool in enumerate(library.event_pools):
        errors.extend(_event_pool_errors(file, position, pool, entities))
    for position, pool in enumerate(library.question_pools):
        errors.extend(_question_pool_entity_errors(file, position, pool, entities))
    for position, skill in enumerate(library.global_skills):
        errors.extend(_global_skill_errors(file, position, skill, entities))
    return errors


def script_library_warnings(
    raw: str | bytes | Mapping[str, Any], *, file: str = "<memory>"
) -> tuple[LoadError, ...]:
    """加载器的**警告级**清单（与 :func:`validate_script_library` 同姿态，从不抛）。

    M8 票 25 删掉了这里唯一的一条规则 ``first_column_question_not_events``：第一列问号房
    "只抽事件"改由**引擎**在抽源前过滤（``sgs.script.compile::_revealed_spec``），作者不必
    把池写成纯事件，加载器也就不再为此提醒。接缝保留——编辑器的 ``advisories`` 栏仍从这里
    取，将来加提醒级判据只加规则、不动调用方。版本 / 结构错连模型都建不出来的库仍由
    :func:`validate_script_library` 报，不在这里重复。

    script-batch-2 票 01 起有第一条真规则：``on_fail`` 写在**不会战败**的房间上（ADR-042
    的"失败时奖惩"只对剧情战 / 精英战有意义）。它是 advisory——作者可能先写奖励再改房间
    种类，判红会把编辑器锁死。
    """
    try:
        library = _library_from_mapping(file, _parse_json(file, raw))
    except DataLoadError:
        # 连模型都建不出来：红由 validate 那边报，这里不再叠一份。
        return ()
    warnings: list[LoadError] = []
    for index, room in enumerate(library.rooms):
        if room.on_fail and room.kind not in (RoomKind.STORY, RoomKind.ELITE):
            warnings.append(
                LoadError(
                    file=file,
                    loc=f"/rooms/{index}/on_fail",
                    expected="只有剧情战 / 精英战房间会战败（on_fail 的载体）",
                    got=f"kind={room.kind.value}",
                    rule_id="script_library.room_on_fail_not_a_battle",
                )
            )
    return tuple(warnings)


def validate_script_library(
    raw: str | bytes | Mapping[str, Any], *, file: str = "<memory>"
) -> tuple[LoadError, ...]:
    """校验一份剧本库，**返回**全部 ``LoadError``（空 = 合法）。

    这是注册给运行期与编辑器的**同一个**函数（票 24 的校验面板与票 14 的严格加载同源）：
    它**从不**因为数据坏而抛——"拒绝"是调用方的策略（D30，见模块文档）。
    只有调用方写错参数（既不是 JSON 文本也不是映射）才会抛 ``TypeError``。
    """
    try:
        parsed = _parse_json(file, raw)
        library = _library_from_mapping(file, parsed)
    except DataLoadError as exc:
        return exc.errors
    return tuple(_semantic_errors(file, library))


def load_script_library(
    raw: str | bytes | Mapping[str, Any],
    *,
    file: str = "<memory>",
    strict: bool = True,
) -> ScriptLibrary:
    """加载一份剧本库。

    - ``strict=True``（缺省，**运行期**）：任何一段门的错误 ⇒ ``DataLoadError``（聚合全部）；
    - ``strict=False``（**编辑器**，票 24）：只放行语义错误——断链 / 问号池递归 / 座位数这类
      "删完引用体就会暂时不合法"的问题，否则编辑器删完东西就再也打不开库（D30）。
      版本与结构错误两档都拦：那两种状态下连模型都建不出来。
    """
    parsed = _parse_json(file, raw)
    library = _library_from_mapping(file, parsed)
    if strict:
        errors = _semantic_errors(file, library)
        if errors:
            raise DataLoadError(errors)
    return library


@lru_cache(maxsize=None)
def load_builtin_script_library() -> ScriptLibrary:
    """加载打包数据里的内置剧本库（``files/scripts.huangjin.json``）。

    纯函数式缓存：文件是**只读进料**（票 24 的"原件只读"），恒得同一份已校验的库
    （与 ``load_heroes`` / ``load_skill_values`` 同姿态）。
    """
    file = f"files/{SCRIPT_LIBRARY_FILENAME}"
    resource = files("sgs.data").joinpath("files", SCRIPT_LIBRARY_FILENAME)
    try:
        text = resource.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/",
                    expected="存在的剧本库文件",
                    got=SCRIPT_LIBRARY_FILENAME,
                    rule_id="script_library.not_found",
                )
            ]
        ) from exc
    return load_script_library(text, file=file)

"""``RunState``：一轮剧本的全部可变事实（M7 票 16；依据票 04 §1 的字段表）。

**纯数据**：无时钟、无 I/O、无派生值。``available_next`` / 入口 / 出口 / Boss 结算顺序 /
遗物与出战技能的战斗效果全部**现算**（住 :mod:`sgs.script.board` 或票 17 的编译 / 结算），
落盘只写这里的事实——落盘的派生值会变成第二份真相（票 04 §0 纪律 1）。

字段与"谁写谁读"逐字段照票 04 §1：

============================  =========================================  ==================
字段                          形状                                       谁写 / 谁读
============================  =========================================  ==================
``run_id``                    ``"<seed>-<n>"``                           建档 / 寻址与陈旧判定
``revision``                  ``int``（0 起，每次真写 +1）               存档 I/O / 乐观锁
``seed``                      ``int``（∈ [0, 2**64)）                   建档 / 审计
``script_id`` · ``_version``   ``str`` · ``int``                          建档 / 展示与审计
``script_digest``             ``str``（``sha256:…``）                    建档 / 审计，不拒绝
``roster_candidates``         ``hero_id × 3``（模型放宽到 1..3）          建档 / 展示
``chosen_hero``               ``hero_id``                                建档（玩家选）
``layer_index``               ``int``                                    节点结算 / 棋盘
``flags``                     ``[str]``                                  节点结算 / 边 ``requires``
``seen_events``               ``[event_id]``（整轮）                      进入节点 / 问号池事件源去重
``coins``                     ``int``                                    结算 / 商店、HUD
``morale``                    ``int``（0…``morale_cap``，默认 3）         结算 / HUD
``morale_cap``                ``int``（默认 4）                          事件 ``morale_max`` / HUD
``troop``                     ``null`` 或 ``{count, hp_max, start_hand,  升级 / 结算 / 编译座位
                              armor, skills[]}``
``backpack``                  ``{slots[24], equipped_slots = 前 4 格}``    结算 / 背包端点
``bagua_slots``               ``[int]``（升序去重、0…23、非出战槽）        遗物开辟 / 编译兵座 ``grants``
``relics``                    ``[skill_id × ≤6]``                        结算 / 每场开局
``node_status``               ``{"<layer_id>/<node_id>": 状态}``          结算 / 可到达集
``reach``                     ``null`` 或 ``{col, nodes[], source}``      事件 ``open_reach`` / 可到达集
``tag_events``                ``[{tag, name, text, applied[]}]``          进入节点 / 棋盘回执（票 34）
``pending``                   ``null`` 或 ``{node_id, spec}``            进入节点 / 恢复点
============================  =========================================  ==================

两条**读法**（票面没写死、本模块按下列口径钉住，见票 16 的 ``## Answer``）：

1. **``revision`` / ``layer_index`` / ``coins`` / ``flags`` / ``node_status`` 有缺省**：
   建档那一刻这些字段是"零"，显式写出来只会让建档端点重复模型默认值。
2. **模型只钉形状，不钉语义**：``chosen_hero`` 是否在候选里、``node_status`` 的键是否指向
   真实节点，都是**调用方**（建档 / 背包端点 / 加载器）的判据。这里越权判红的话，票 17 /
   19 的中间态就没法构造。例外是字段自身的定义域——背包的出战槽恒为前 4 格、
   ``morale <= morale_cap``：它们是"这个模型能不能存在"，不是"这份快照对不对"。
   背包**允许**存重复技能（模型不判唯一；票 06b）：进入战斗时由 ``script.compile`` 按
   ``(seat, id)`` 对授予去重，不在这一层加全局唯一性。

``pending.spec`` 是**该节点全部随机结果的物化**（票 04 §0 纪律 2）：进入节点时一次抽完、
节点内不再取随机。六选一见 :data:`PendingSpec` 与它上面的六个模型（四类房间 + 转化台 +
技能三选一：后两者是**节点内推进**的第二拍，产物 / 候选在结算那一步才抽，见
:mod:`sgs.script.settle`）。**事件内战斗**（M8 票 12）不另立第六种形状：它就是一场战斗，
``pending.spec`` 仍由 :class:`BattleSpec` 承载，续跑点（事件房 / 战斗房 / 选项下标 /
还没执行的效果）收在它的可选字段里；技能三选一（M8 票 30）的续跑点同理收在
:class:`PickSpec` 里。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from sgs.data import (
    EventEffect,
    Identity,
    MAX_TEMPLATE_SKILLS,
    PICK_SKILL_COUNT_MAX,
    PveConfig,
    UpgradeTroopEffect,
)
from sgs.state import ARMOR_CAP

from .errors import ScriptError

__all__ = [
    "BACKPACK_COLS",
    "BACKPACK_SLOTS",
    "BAGUA_SLOT_DIRECTION",
    "BAGUA_SLOT_START",
    "CONVERT_PICK_COUNT",
    "EQUIPPED_SLOT_COUNT",
    "EQUIPPED_SLOT_DIRECTION",
    "EQUIPPED_SLOT_START",
    "MAX_BAGUA_SLOTS",
    "MAX_RELICS",
    "MAX_ROSTER_CANDIDATES",
    "MAX_TROOP_SKILLS",
    "REWARD_OPTION_COUNT",
    "Revealed",
    "SEED_LIMIT",
    "SHOP_RELIC_OFFERS",
    "SHOP_SKILL_OFFERS",
    "TROOP_COUNT_CAP",
    "TROOP_HP_MAX_CAP",
    "TROOP_START_HAND_CAP",
    "Backpack",
    "BattleSpec",
    "ConvertSpec",
    "EventSpec",
    "NodeStatus",
    "Pending",
    "PendingSpec",
    "PickSpec",
    "ReachOverride",
    "RevealedSpec",
    "RunState",
    "ShopSpec",
    "ShopStock",
    "TagEvent",
    "Troop",
    "UnknownSpec",
    "equipped_skills",
    "held_skills",
    "progress_key",
]

BACKPACK_SLOTS: Final = 24
"""技能背包的格数（票 02 §3）：前 :data:`EQUIPPED_SLOT_COUNT` 格 = 出战槽。"""

BACKPACK_COLS: Final = 4
"""背包的列数（row-major 4 列 24 格，spec §0.4）：布局参数只住这一处。"""

EQUIPPED_SLOT_COUNT: Final = 4
"""出战槽数：武将牌上的 4 条出战技能由这几格决定（票 02 §3、§8）。"""

EQUIPPED_SLOT_START: Final = 0
"""出战槽的起点格号：左上角，从左往右、从上往下长（spec §0.4）。"""

EQUIPPED_SLOT_DIRECTION: Final = 1
"""出战槽的增长方向（+1 = 格号递增）。"""

BAGUA_SLOT_START: Final = BACKPACK_SLOTS - 1
"""兵法槽的起点格号（spec §0.4）：右下角，从右往左、从下往上长。"""

BAGUA_SLOT_DIRECTION: Final = -1
"""兵法槽的增长方向（-1 = 格号递减）。"""

MAX_BAGUA_SLOTS: Final = BACKPACK_SLOTS - EQUIPPED_SLOT_COUNT
"""兵法槽的格数上限：非出战槽的格子数（今天只有孙子兵法 1 件 ⇒ 恒为 1 个）。"""

MAX_RELICS: Final = 6
"""遗物栏上限（票 02 §5）：遗物各自独立生效、不算武将牌上的技能。"""

MAX_ROSTER_CANDIDATES: Final = 3
"""初始角色候选数（票 04 §1 的 ``×3``）：剧本库的 ``roster`` 恒为 3 名，抽样不放宽。"""

SEED_LIMIT: Final = 1 << 64
"""run seed 的值域上界（引擎边界校验 ``[0, 2**64)``，见票 03 的事实复核）。"""

SHOP_SKILL_OFFERS: Final = 6
"""商店的货架：6 个技能（票 03 §1；售完不补货）。"""

SHOP_RELIC_OFFERS: Final = 2
"""商店的货架：2 件遗物。"""

REWARD_OPTION_COUNT: Final = 3
"""一次三选一的候选张数（票 02 §3 / 票 04 §1 的 ``[[skill_id × ≤3], …]``）。"""

CONVERT_PICK_COUNT: Final = 3
"""转化台一次投入的技能条数（M8 票 06；spec §6 / ADR-036）：**3 条换 1 条**。

它是判定与校验共用的那个 3（:class:`ConvertSpec` 的 ``picks`` 上限、结算侧"恰好 3 条"的
判据都读它），不在两处各写一个 3。
"""

TROOP_COUNT_CAP: Final = 3
"""兵的数量上限（M8 票 05；spec §7 / Q8、Q12、Q13）：新局 1，最多补到 3。"""

TROOP_HP_MAX_CAP: Final = 10
"""兵的体力上限上界（M8 票 05；spec §7「座位加成 +9」）：初始 1 + 座位加成预算 9。

``PveSeat`` 的三档常驻加成本身也有 +9 的上界（``sgs.data.rule_config._MAX_SEAT_BONUS``，
``sgs.script.compile._MAX_SEAT_BONUS`` 是它的同值副本）；兵座的体力就是 ``hp_max``，
故这里把"初始 1 + 加成 9"作为它的引擎边界显式写出来。
"""

TROOP_START_HAND_CAP: Final = 4
"""兵的起手牌上界（M8 票 05；spec §7 的 ``start_hand ≤ 4``）：初始 2，最多补到 4。

4 = 全桌默认起手（``RuleConfig.starting_hand_size`` 的缺省值）：随从的起手不该超过
"一桌普通起始手牌"这条经验边界；它**不是** ``starting_hand_size`` 的值域上界（那个字段
只要求 ≥1）。
"""

MAX_TROOP_SKILLS: Final = MAX_TEMPLATE_SKILLS
"""兵能带的技能条数上界（M8 票 05；spec §7「技能 6 条」）。

兵是一个**非主角座位**，故它的技能预算与 AI 队友 / 敌人同档（``MAX_TEMPLATE_SKILLS``：
4 条初始 + 最多 2 条随机）。``compile_battle`` 走 ``grants`` 时 ``PveConfig`` 也会按同一
把尺复核，两处不各写一个 6。
"""

Id = Annotated[str, Field(min_length=1)]
"""引用用的稳定 id：非空字符串（与 ``sgs.data.scripts.Id`` 同口径，不反向依赖它）。"""


class _Frozen(BaseModel):
    """本模块所有模型的共同纪律：不可变、无多余字段（拼错的键当场判红）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class NodeStatus(str, Enum):
    """节点进度（票 04 §1）：只有"已完成 / 已关闭"两种**落地状态**。

    "当前位置"不是状态，是 :attr:`RunState.pending`——票 04 §1 的「唯一的当前」。
    """

    COMPLETED = "completed"
    """已结算（战斗胜利 / 事件走完 / 商店离开 / 问号房走完）。"""

    CLOSED = "closed"
    """非 Boss 战败 ⇒ 该节点关闭（不可重打、整轮继续、扣钱扣士气；M8 失败阶梯）。"""


def progress_key(layer_id: str, node_id: str) -> str:
    """存档进度键 ``"<layer_id>/<node_id>"``（票 03 §8.2 / 票 04 §7 的示例）。

    ``Node.id`` 是**层内**编号，故 ``node_status`` 的键与 ``pending.node_id`` 都带层前缀；
    同一个函数管两头，免得两处各拼一次前缀。
    """
    return f"{layer_id}/{node_id}"


class ReachOverride(_Frozen):
    """**一次性**可达性覆盖（M8 票 04 / ADR-034；spec §3）：目标列 + 允许进入的节点集合。

    仙人指路写"下一列全部"、大雾迷途写"下一列随机一个"——两者都只是这一份形状的两个实例。
    结算收尾与编译期"池空折钱"都会钉一条 ``nodes=()`` 的同形状事实（"这一步从 ``source``
    出发"，见 :func:`sgs.script.board.position_override`）：``nodes`` 空 = 不取代边。
    读法（:func:`sgs.script.board.available_next`）：

    - **只从 ``source`` 那个节点、只在 ``col == 它那一列 + 1`` 时**生效；对不上的覆盖整条忽略
      （进节点本已清空，这条兜的是手写 / 读档的中间态）；
    - 覆盖**取代**边（不并集），但已 ``completed`` / ``closed`` 的节点照样滤掉；
    - 过滤后为空 ⇒ 退回按边算（不是死路，票面 §3），故 ``nodes`` 允许为空；
    - **进节点即消耗**：写 ``pending`` 的那一次落盘清空它（见 :meth:`RunState.model_copy`）。
    """

    col: int = Field(ge=0)
    """目标列（下一列的列号）：只有从 ``source`` 那一列的节点出发时才生效。"""

    nodes: tuple[Id, ...] = ()
    """允许进入的节点 id（**层内** id，不是进度键；与 :class:`Node.id` 同域）。空 = 按边算。"""

    source: Id
    """写这条覆盖的节点（:func:`progress_key` 形式）：它也是"这一步从哪儿出发"的答案。

    审计与界面提示读它；棋盘读它是为了在事件 ``close_node`` 把远处节点标成 ``closed`` 之后，
    仍然认得出当前站在哪个节点（``board.current_node``）。
    """

    @model_validator(mode="after")
    def _the_nodes_are_a_set(self) -> "ReachOverride":
        """``nodes`` 是**集合**：重复条目会让棋盘把同一格画两遍（形状的事，不是语义的事）。"""
        if len(set(self.nodes)) != len(self.nodes):
            raise ValueError(f"reach.nodes 不许有重复：实得 {list(self.nodes)}")
        return self


class Troop(_Frozen):
    """**兵**：一个随从座位的跨战斗事实（M8 票 05；spec §7 / Q23、Q33、Q37）。

    兵不是货币（没有商店价、不能花），而是"下一场战斗还能多一个 ally 座位"：
    ``count`` = 还能补几次（阵亡 −1，到 0 即消失）；``hp_max`` / ``start_hand`` / ``armor`` /
    ``skills`` 是**同一个兵**的养成（升级共享，不按 count 各养一份）。字段值域就是
    "这个模型能不能存在"，引擎边界（技能 6 / 体力上限 10 / ``ARMOR_CAP`` / 起手 4）在这里
    判红；事件 ``upgrade_troop`` 的**累积**走 :meth:`RunState.apply_troop_upgrade`，
    它在构造前先给可读的中文理由（越界不静默截断）。

    **没有独立的当前体力**：兵在每场战斗里恒为满血（编译出的座位 ``hp = hp_max =
    troop.hp_max``），所以 ``hp_max`` 既是上限也是初始体力——升级抬上限，初始体力就同步
    抬同样的量。别再加一个 ``hp`` 字段：它只会变成"升级后初始体力没跟上"的第二份真相。

    缺省值 = 新局的兵（``count=1, hp_max=1, start_hand=2, armor=0, skills=()``）：
    建档层写 ``Troop()`` 即可。``RunState.troop`` 的缺省仍是 ``None``（"这一轮没有兵"）——
    M7 的存档 / 测试夹具不因为本票多出一条兵。
    """

    count: int = Field(default=1, ge=1, le=TROOP_COUNT_CAP)
    """还能补几次：阵亡 −1，到 0 ⇒ :attr:`RunState.troop` 置 ``None``（不保留 0）。"""

    hp_max: int = Field(default=1, ge=1, le=TROOP_HP_MAX_CAP)
    """每场开局满血的那个体力（``PveSeat.hp = hp_max``，不跨战斗留伤）。

    **兵没有独立的当前体力**：阵容里这一座总是「每场满血 = 上限」，所以 ``hp`` 与 ``hp_max``
    在编译出的座位上恒等（见 :func:`sgs.script.compile.compile_battle`）。``upgrade_troop`` 的
    ``d_hp_max`` 抬的是这个上限，因此初始体力同步抬同样的量——不需要（也不许）再加一个
    ``hp`` 字段：那会造出"升级之后初始体力没跟上"的第二份真相。
    """

    start_hand: int = Field(default=2, ge=1, le=TROOP_START_HAND_CAP)
    """兵座的起始手牌数（写进 ``PveSeat.starting_hand_size``）。"""

    armor: int = Field(default=0, ge=0, le=ARMOR_CAP)
    """兵座的开局护甲（写进 ``PveSeat.armor``；开局由 ``apply_armor`` 落地，不发 delta）。"""

    skills: Annotated[tuple[Id, ...], Field(max_length=MAX_TROOP_SKILLS)] = ()
    """兵座的技能（编译期走 ``PveConfig.grants``，与 AI 座位同一条授予通道）。"""

    @model_validator(mode="after")
    def _the_skills_are_a_set(self) -> "Troop":
        """技能是**集合**：重复 id 会编出 ``PveConfig`` 构造期就拒的 header（同座同 id 两次）。

        在这一层先拒，是为了让"升级时重复追加"在**升级那一步**就暴露，而不是等下一场
        编译才报一句离现场很远的错。
        """
        if len(set(self.skills)) != len(self.skills):
            raise ValueError(f"troop.skills 不许有重复：实得 {list(self.skills)}")
        return self


class Backpack(_Frozen):
    """技能背包（票 02 §3）：24 格的**按格内容**，前 4 格是出战槽。

    存"按格内容"而不是一坨列表：交换 / 移动 / 丢弃后的位置要原样恢复（票 02 追加 §1）。
    同一技能可以重复出现在多格：模型只管格子与槽（不判唯一，旧档 / 读档可能带着重复）；
    进入战斗时 ``script.compile`` 按 ``(seat, id)`` 对授予去重（票 06b）。
    """

    slots: Annotated[
        tuple[Id | None, ...],
        Field(min_length=BACKPACK_SLOTS, max_length=BACKPACK_SLOTS),
    ]
    """24 格；``None`` = 空格（格数钉死，位置才有意义）。"""

    equipped_slots: Annotated[
        tuple[int, ...],
        Field(min_length=EQUIPPED_SLOT_COUNT, max_length=EQUIPPED_SLOT_COUNT),
    ] = (0, 1, 2, 3)
    """4 个出战槽的**格号**：恒为前 4 格（票 02 §3、票 35 收紧）。"""

    @model_validator(mode="after")
    def _the_equipped_slots_are_the_front_four(self) -> "Backpack":
        """出战槽恒为**前 4 格** ``(0, 1, 2, 3)``（票 02 §3；spec「前 4 格是出战槽」）。

        UI 从不移动出战槽（票 22 M7-22c：交换 / 移动只动 ``slots``，``equipped_slots`` 不动），
        而 :func:`equipped_skills` 按 ``equipped_slots`` 的**次序**读出战技能——放行别的四格
        或换序，等于让一次写请求悄悄改掉技能的出战顺序。越界 / 重复也因此一并被这条判据拒掉。
        """
        if self.equipped_slots != (0, 1, 2, 3):
            raise ValueError(
                "出战槽恒为前 4 格 (0, 1, 2, 3)："
                f"实得 {list(self.equipped_slots)}"
            )
        return self


def equipped_skills(backpack: Backpack) -> tuple[str, ...]:
    """出战槽里**有内容**的那几条（按 ``equipped_slots`` 的次序，跳过空格）。

    它是"这一场武将牌上多出来的技能"（票 02 §2：只有出战槽里的 4 条进战斗）与
    ``PveConfig.grants`` 的**唯一**读法：编译（票 17）与 Boss 的"失去 4 条出战技能"
    都经它读，免得两处各写一份"哪几格算出战"。格子里的重复**原样列出**：按座去重是
    编译生成授予时的收口（票 06b），不在读取层做。
    """
    return tuple(
        skill_id
        for skill_id in (backpack.slots[index] for index in backpack.equipped_slots)
        if skill_id is not None
    )


def held_skills(backpack: Backpack) -> tuple[str, ...]:
    """整包里**有内容**的技能（含出战槽，按格子顺序）。

    学习池的减法（票 02 §3 的"背包 ∪ 出战"）读它：出战槽本来就在包里，所以一处就够。
    """
    return tuple(skill_id for skill_id in backpack.slots if skill_id is not None)


def bagua_skills(backpack: Backpack, bagua_slots: Sequence[int]) -> tuple[str, ...]:
    """兵法槽里的技能（按格号次序、跳过空格）。

    ADR-041 的"兵在游戏开始前获得背包里所有兵法槽的技能"只经这一处读——编译（报给兵座
    ``grants``）与将来的展示面共用同一读法，免得两处各写一份"哪些格算兵法槽"。
    """
    return tuple(
        skill_id
        for skill_id in (
            backpack.slots[slot]
            for slot in bagua_slots
            if 0 <= slot < BACKPACK_SLOTS
        )
        if skill_id is not None
    )


# ---------------------------------------------------------------------------
# pending.spec：该节点全部随机结果的物化（票 04 §1 的表，六选一）
# ---------------------------------------------------------------------------


class BattleSpec(_Frozen):
    """要打的那场战斗的物化结果（剧情 / 精英 / 意外 / Boss，以及**事件内战斗**共用一份形状）。

    ``rewards`` 的第 i 项 = 第 i 次 k 选 1 的候选（``pick k`` 累加后的总次数）；
    候选 ≤3 张（满包 / 池不足的兜底在票 17）。

    **事件内战斗**（M8 票 12 / spec §4、裁定 Q3/Q17）也是 ``kind == "battle"``：它本来就
    是一场战斗，故 ``pending.spec`` 仍由本模型承载，网页层"从 ``pending`` 起一局 PvE"的读法
    因此不用为它分叉。它比普通房间战多带一个**续跑点**（五个可选字段，全空 = 普通房间战）：

    - :attr:`node_room` / :attr:`battle`：事件房（胜利回它收尾）与那间 ``kind == battle``
      的战斗房（失败按它的种类结算）；
    - :attr:`event_id` / :attr:`option`：触发这场战斗的事件与选项下标（审计 / 界面回退）；
    - :attr:`remaining`：该选项**还没执行**的那半截效果，胜利后续跑。

    没有单列一个 ``kind == "battle"`` 的第六种 ``PendingSpec``：判别联合要求 ``kind`` 唯一，
    两个同为 ``"battle"`` 的形状会把其中一个挡在联合之外；而"事件里的战斗"在**播放**这一侧
    与"房间里的战斗"完全同形——差异只在续跑点，故把它收在本模型的可选字段里。
    """

    kind: Literal["battle"]
    battle_seed: int = Field(ge=0, lt=SEED_LIMIT)
    """该场战斗的种子（票 04 §1 改判为**存**：冻结值比每次重算更抗代码变动）。"""

    pve: PveConfig
    """冻结的 PvE 配置（座位 / 胜负 / 授予 / 全局技能都在里面，票 01 §2）。"""

    rewards: tuple[Annotated[tuple[Id, ...], Field(max_length=REWARD_OPTION_COUNT)], ...] = ()
    """逐次三选一的候选项（``[[skill_id × ≤3], …]``）。"""

    enemy_templates: tuple[Id, ...] = ()
    """本场敌方座位各自的**模板 id**（按敌方座位序）。

    它进 ``pending`` 而不是每次从房间重算：按档抽的敌人是**抽出来的**（``script.draw:<节点>``），
    结算时的"全队模板奖励累加"（票 03 §4）要能读到同一批模板。固定敌人也照填——
    两种敌人来源在结算侧只有一种读法。
    """

    boss_relic: Id | None = None
    """Boss 房结算时**自动发**的那 1 件遗物（票 02 §8）。

    ``None`` = 无货 ⇒ 结算折 :data:`sgs.data.RELIC_PRICE` 铜钱；非 Boss 房恒 ``None``。
    它在进入节点时抽定（"进入节点 = 抽完"，票 04 §0 纪律 2），结算不再取随机。
    """

    node_room: Id | None = None
    """事件内战斗的**事件房** id；``None`` = 普通房间战（这个节点自己就是那场战斗）。

    胜利后回到它收尾：跑完 :attr:`remaining`、落它的 ``on_clear``、节点 ``completed``——
    与"直接结算那个事件"的收尾（:func:`sgs.script.settle._finish`）同一条路。
    """

    battle: Id | None = None
    """事件内战斗打的**那间** ``kind == battle`` 的房间 id（``start_battle{battle}`` 的载荷）。

    失败时结算读它的 ``kind`` / ``is_boss``（票 02 的失败阶梯），**不读事件房**：事件房是
    ``event``，种类里没有可用的失败代价。
    """

    event_id: Id | None = None
    """触发这场战斗的事件 id（:attr:`option` 的下标只有配上它才有意义）。"""

    option: Annotated[int, Field(ge=0)] | None = None
    """触发这场战斗的选项下标（审计 / 界面回退到"刚才那个选项"）。"""

    remaining: tuple[EventEffect, ...] = ()
    """该选项里 ``start_battle`` **之后**的效果：开战时先不执行，胜利后续跑（失败则丢弃）。"""

    reward_offset: int = Field(default=0, ge=0)
    """本场奖励轮次在 ``script.reward:<节点>:<n>`` 里的**起始下标**（缺省 0 = 从 ``:0`` 起）。

    普通房间战恒为 0；只有"同一个事件选项里排在别的抽取之后"的事件内战斗才 > 0——同一节点
    的每一抽各占一个下标（ADR-044），故这一场的第一轮接在前面的抽取之后。
    """

    @model_validator(mode="after")
    def _the_event_origin_is_all_or_nothing(self) -> "BattleSpec":
        """续跑点**要么全空、要么全填**：半份来源认不出"回哪间房、续哪条选项"。

        这条只钉形状，不核语义（房间是否存在、是不是 ``kind == battle`` 由加载器管，票 01）。
        """
        origin = (self.node_room, self.battle, self.event_id, self.option)
        if all(value is None for value in origin):
            if self.remaining:
                raise ValueError(
                    "battle.remaining 只属于事件内战斗：node_room 为空时不许有后续效果"
                )
            return self
        if any(value is None for value in origin):
            raise ValueError(
                "事件内战斗的 node_room / battle / event_id / option 要么全填、要么全空："
                f"实得 {origin}"
            )
        return self

    @model_validator(mode="after")
    def _enemy_templates_line_up_with_the_seats(self) -> "BattleSpec":
        """填了就必须**逐座对齐**敌方座位（空 = 没填：非战斗来源的合成 spec）。

        错位一格会把奖励算到别人头上，故长度必须自证；``pve`` 的座位表与阵营表由
        ``PveConfig`` 自己保证等长，这里只补"模板数 = 敌方座位数"。
        """
        if not self.enemy_templates:
            return self
        expected = sum(
            1 for identity in self.pve.identities if identity is Identity.ENEMY
        )
        if len(self.enemy_templates) != expected:
            raise ValueError(
                f"enemy_templates 的长度必须等于敌方座位数：实得 "
                f"{len(self.enemy_templates)} vs {expected}"
            )
        return self


class EventSpec(_Frozen):
    """事件节点的物化结果（票 03 §5）：抽到的事件 + 后果里的随机。

    ``outcome_rolls`` 的键是**选项下标**、值是该选项后果的随机结果；载荷形状由票 17
    定义（本票只钉"抽完即物化、续档不重抽"这一层）。
    """

    kind: Literal["event"]
    event_id: Id
    outcome_rolls: dict[int, Any] = Field(default_factory=dict)


class ShopStock(_Frozen):
    """商店库存（票 03 §1）：6 技能 + 2 遗物，售完不补货。

    只钉**上限**：价值表里可卖的条目不足 6 / 2 时库存可以更短（"有几张给几张"，
    票 02 §3 的口径），生成目标仍是 :data:`SHOP_SKILL_OFFERS` / :data:`SHOP_RELIC_OFFERS`。
    """

    skills: Annotated[tuple[Id, ...], Field(max_length=SHOP_SKILL_OFFERS)] = ()
    relics: Annotated[tuple[Id, ...], Field(max_length=SHOP_RELIC_OFFERS)] = ()


class ShopSpec(_Frozen):
    """商店节点的物化结果（票 04 §1）：库存生成一次、进档、重进不刷新。"""

    kind: Literal["shop"]
    stock: ShopStock


class RevealedSpec(_Frozen):
    """问号房**揭晓后的内层**（票 03 §2 / 票 04 §1 的 ``revealed``）。

    票 04 §1 写的是 ``revealed:<内层 spec>``——这里多一个 ``room``：内层社区要"按内层房间
    的流程走"（票 22）、结算要按房间语义分（Boss / 剧情失败 / 文案），而内层 spec 本身
    （战斗种子 / 事件 id / 库存）**认不出**抽中的是哪个房间。故揭晓结果 = 房间 id + 物化
    spec 两件套；这是本票对字段表的**唯一一处扩展**（见票 16 ``## Answer``）。

    M8 票 03：问号池的**事件源**引用的是一个事件池，没有内层房间可记 ⇒ 这种揭晓不套
    ``UnknownSpec``，``pending.spec`` 直接就是 :class:`EventSpec`（见 :class:`UnknownSpec`）。
    """

    room: Id
    """抽中的内层房间（只能是非 ``unknown`` 房间：问号池禁止递归，票 03 §2）。"""

    spec: Annotated[
        BattleSpec | EventSpec | ShopSpec,
        Field(discriminator="kind"),
    ]
    """内层房间的物化结果（与三类房间各自的 ``pending.spec`` 同一份形状）。"""


Revealed = Annotated[BattleSpec | EventSpec | ShopSpec, Field(discriminator="kind")]
"""揭晓内层 spec 的类型别名（票 04 §1 的 ``<内层 spec>``）。"""


class UnknownSpec(_Frozen):
    """问号房（票 03 §2）：进入即揭晓，揭晓结果进档、重进不重抽。

    M8 票 03 的三源里只有 ``room`` / ``battle_pool`` 这两种揭晓有**内层房间**（房间源 → 那个
    房间；战斗源 → 被抽中的战斗房），它们照旧套这一层。事件源抽中的是**事件池**里的一条
    事件而不是房间 ⇒ 那一支的 ``pending.spec`` 直接是 :class:`EventSpec`：没有内层房间可记，
    硬填一个只会让"这个节点是哪个房间"变成假话（结算与界面都按 ``pending.spec`` 认房间）。
    """

    kind: Literal["unknown"]
    revealed: RevealedSpec


class ConvertSpec(_Frozen):
    """转化台（M8 票 06 / ADR-036；spec §6）：3 条技能换 1 条的**独立** ``pending``。

    它由事件效果 ``open_convert`` 打开，打开之后在**同一个节点**里再结算一次：事件 → 转化
    共用"节点内推进"，故 ``pending.node_id`` 不变、``spec`` 从事件那几类换成这一份。
    转化台没有房间种类，它挂在打开它的那个房间上（见 :attr:`node_room`）。

    ``picks`` 是界面**已选但还没确认**的三条（二次确认 / 续档后不必重选）：结算以
    ``SettleOrder.picks`` 为准（那是这一拍玩家按下的确认），指令没给才读这里的暂存；
    两条通道走**同一份**校验（恰好 3 条 / 都在背包里 / 不重复，见
    :func:`sgs.script.settle.settle_node`）。重复条目是"集合被写坏"，故在模型层判红。
    """

    kind: Literal["convert"]

    node_room: Id
    """打开这个转化台的**那个房间** id：结算按它解析 ``Room``、``on_clear`` 按它落。

    转化台自己没有房间种类，而"这个节点走完时算哪个房间"必须可读：``pending.spec`` 已经不是
    ``EventSpec``，认不出原房间了。多数情况下它就等于 ``node.room``；问号房揭晓出的事件房
    例外——那里按**揭晓出来的内层房间**算（与直接结算那个事件时落 ``on_clear`` 的房间一致）。
    """

    picks: Annotated[tuple[Id, ...], Field(max_length=CONVERT_PICK_COUNT)] = ()
    """界面暂存的三条投入（空 = 还没选）。**不重复**是形状的事，在这里判红。"""

    event_id: Id | None = None
    """打开这个转化台的**那条事件**（M8 票 27）。

    ``pending.spec`` 换成这一份之后就不再是 ``EventSpec``、事件 id 也认不出来了：前端「取消」
    回看原来只靠本地态 ``loot.lastEventId``，刷新 / 续档之后就丢（票面形状 7）。故开台时把
    那条事件记进档——回看面首选这里，本地态退为兜底。缺省 ``None`` = 这个形状出现之前的
    旧 v2 档（可选字段，**不升** ``script_mode_version``）。
    """

    remaining: tuple[EventEffect, ...] = ()
    """该选项里 ``open_convert`` **之后**的效果：转化台这一拍走完才续跑（ADR-044）。

    空元组 = 这条效果写在选项最后（绝大多数数据），收尾与"转化完就完成节点"逐字节一致。
    """

    option: Annotated[int, Field(ge=0)] | None = None
    """打开这个转化台的选项下标（ADR-044）。

    续跑段里若还有 ``start_battle`` / ``pick_skill``，它们要把"哪条选项开的头"带进自己的
    spec（``BattleSpec.option`` / ``PickSpec.option`` 全填或全空的形状门）；缺省 ``None`` =
    这个字段出现之前的旧档，或开台的那条事件没有选项下标。
    """

    draw_next: int = Field(default=0, ge=0)
    """续跑段里**下一次抽取**用的 ``script.reward:<节点>`` 下标（ADR-044）。

    转化台自己不抽奖励子流，故它只把前面几拍用掉的下标原样传下去；缺省 0 = 旧档 / 旧形状。
    """

    @model_serializer(mode="wrap")
    def _drop_unset_chain_fields(self, handler: Any) -> Any:
        """没写上的那三样（没有续跑段 / 选项下标未知 / 续跑抽签从 0 起）不进 JSON。

        ADR-044 加的三个可选字段走"没写就不落盘"（与 ``PickSkillEffect._drop_unset_pool_filters``
        同一口径）：写在选项最后的转化台因此保持旧档的 JSON 形状，只有真带续跑段时才多出键。
        """
        return {
            key: value
            for key, value in handler(self).items()
            if not (
                (key == "option" and value is None)
                or (key == "remaining" and not value)
                or (key == "draw_next" and not value)
            )
        }

    @model_validator(mode="after")
    def _the_picks_are_a_set(self) -> "ConvertSpec":
        """同一条技能不能投入两次：重复条目会让"拿走的"与"记录的"对不上（形状错误）。"""
        if len(set(self.picks)) != len(self.picks):
            raise ValueError(f"convert.picks 不许有重复：实得 {list(self.picks)}")
        return self


class PickSpec(_Frozen):
    """技能 **X 选一**（M8 票 30；票 33 把 X 变成 ``pick_skill.count``）。

    它由事件效果 ``pick_skill`` 打开，与转化台 / 事件内战斗共用"节点内推进"：``pending``
    还是同一个节点，``spec`` 从事件那几类换成这一份；下一次结算带 ``picks=[id]``，技能进背包
    （已拥有 / 满包 ⇒ 既有 ``_hand_over_skill`` 折价），再续跑 :attr:`remaining`、按
    :attr:`node_room` 收尾（与 :class:`BattleSpec` 的续跑点**同一份形状**，不另立状态机）。

    **候选在打开这一步冻结**（结算时抽定、进档；续档 / 刷新不重抽）：走
    ``script.reward:<节点>:<round>`` 子流，与战斗奖励**同一条流、同一套抽法**
    （:func:`sgs.script.rewards.draw_candidates` / ``clean_pool``）。``round`` 是这条子流
    的下标 = **本节点内的第几次抽取**（从 0 起；同一个事件选项里连写两个 ``pick_skill``
    时第二个是 1，见 ADR-044；同时喂给 :class:`sgs.script.settle.PickOffered.round`）。

    候选张数 = ``pick_skill.count``（1..:data:`PICK_SKILL_COUNT_MAX`）：这张表只钉**上限**，
    "恰好几张"是打开它的那一步抽出来的事实（池子不够时有几张给几张）。``count == 1`` 仍是
    同一张卡、同一条"挑一条才继续"的流程，只是卡上只有一个按钮。
    """

    kind: Literal["pick"]

    node_room: Id
    """打开这次三选一的**那个房间** id：结算按它解析 ``Room``、``on_clear`` 按它落。

    与 :class:`ConvertSpec.node_room` 同一条读法：多数情况下等于 ``node.room``；问号房揭晓出
    事件房时按**揭晓出来的内层房间**算（与直接结算那个事件时落 ``on_clear`` 的房间一致）。
    """

    candidates: Annotated[
        tuple[Id, ...], Field(max_length=PICK_SKILL_COUNT_MAX)
    ] = ()
    """候选（≤ :data:`PICK_SKILL_COUNT_MAX` = ``pick_skill.count`` 的上界；池空 ⇒ 空元组，
    结算时按规则折铜钱）。张数就是打开它的那一步抽定的 ``count``，这里不另存一份数。"""

    round: int = Field(default=0, ge=0)
    """本节点内的第几次抽取（= ``script.reward:<节点>:<n>`` 的 ``n``）；也是界面"第几轮"。"""

    event_id: Id | None = None
    """打开这次三选一的**那条事件**（审计 / 回看面；``None`` = 形状出现前的旧档）。"""

    option: Annotated[int, Field(ge=0)] | None = None
    """触发它的选项下标（审计 / 界面回退）。"""

    remaining: tuple[EventEffect, ...] = ()
    """该选项里 ``pick_skill`` **之后**的效果：选完才执行（与 :class:`BattleSpec` 同一条续跑）。"""

    @model_validator(mode="after")
    def _the_candidates_are_a_set(self) -> "PickSpec":
        """候选是**集合**：同一张卡出现两次会让"三选一"变成"二选一 + 一个重复格"。"""
        if len(set(self.candidates)) != len(self.candidates):
            raise ValueError(f"pick.candidates 不许有重复：实得 {list(self.candidates)}")
        return self


PendingSpec = Annotated[
    BattleSpec | EventSpec | ShopSpec | UnknownSpec | ConvertSpec | PickSpec,
    Field(discriminator="kind"),
]
"""``pending.spec`` 的六类形状：四类**房间**的物化结果 + 转化台 + 技能三选一。

第六类"揭晓后的内层"是 :class:`RevealedSpec`，嵌在 :class:`UnknownSpec` 里——问号池禁止
递归，故它不收 ``unknown``；转化台（:class:`ConvertSpec`）与技能三选一（:class:`PickSpec`）
同样不在揭晓的封闭集里：它们都是**节点内推进**的第二拍，不是某个房间的物化结果。"""


class Pending(_Frozen):
    """当前节点（票 04 §1）：进入时写、结算时清，也是崩溃 / 退出的恢复点。"""

    node_id: Id
    """进度键 ``"<layer_id>/<node_id>"``（与 ``node_status`` 的键同形）。"""

    spec: PendingSpec


def _require_troop_bound(
    *, field: str, label: str, value: int, low: int, high: int, unit: str
) -> None:
    """升级结果的引擎边界（M8 票 05）：越界 ⇒ 可读的 :class:`ScriptError`，不夹取。

    ``field`` 是 ``Troop`` 的字段名（进 ``loc``，调用方 / 测试靠它认是哪一格）；
    ``label`` / ``unit`` 只喂中文原因。四个边界各有各的常量，不在这里重写 5 / 6 / 10 / 4。
    """
    if low <= value <= high:
        return
    raise ScriptError(
        rule_id="script.troop.upgrade_out_of_range",
        loc=f"troop.{field}",
        reason=(
            f"upgrade_troop 把{label}推到 {value}{unit}，越出引擎边界 "
            f"[{low}, {high}]{unit}：越界判红，不静默截断"
        ),
    )


class TagEvent(_Frozen):
    """进节点时**一条标签规则刚触发过**的回执（M8 票 34 / ADR-037；棋盘载荷 ``tag_events``）。

    它不是账目，是"刚才触发了什么"的**一次性提示**：写入方只有
    :func:`sgs.script.compile.enter_node`（每次进入把上一次的回执整体换掉），读取方是网页
    载荷（票 35 的前端只印 ``applied``，不自己解释效果）。

    - ``tag``：规则监视的那个 ``run.flags`` 标签 id（与 ``TagRule.tag`` 同名同值）；
    - ``name`` / ``text``：作者写的显示名与悬停说明（从规则原样带过来，界面不必再查库）；
    - ``applied``：这次触发**实际兑现**的效果摘要（服务端算的那一份；``consume`` 也算一条，
      写作「消耗标签 <名字>」）。顺序 = 效果顺序。
    """

    tag: Id
    name: str
    text: str = ""
    applied: tuple[str, ...] = ()


class RunState(_Frozen):
    """一轮剧本的全部可变事实（字段表见模块文档）。"""

    run_id: str
    """``"<seed>-<n>"``：同一 seed 的建档序号。**不是**会话 id（票 04 §4）。"""

    revision: int = Field(default=0, ge=0)
    """0 起、**每次真写 +1**；内容没变就跳过写、不 +1（票 04 §2）。"""

    seed: int = Field(ge=0, lt=SEED_LIMIT)
    """run seed：审计 / 重算自证；续档**不用**它取随机（结果已冻结）。"""

    script_id: Id
    script_version: int = Field(ge=1)
    """``script.version``：**不参与拒绝**，只做展示与审计（票 03 §7）。"""

    script_digest: str
    """``script_digest``：审计指纹，**不参与拒绝**（票 03 §7）。"""

    roster_candidates: Annotated[
        tuple[Id, ...],
        Field(min_length=MAX_ROSTER_CANDIDATES, max_length=MAX_ROSTER_CANDIDATES),
    ]
    """建档时抽出的 3 名初始角色候选（票 04 §1 的 ``×3``：剧本库的 ``roster`` 恒为 3，
    见 ``sgs.data`` 的 ``script_library.roster_size``）。"""

    chosen_hero: Id
    """玩家选定的初始角色（整轮固定）。"""

    layer_index: int = Field(default=0, ge=0)
    """当前大节下标（进入下一大节时 +1）。"""

    flags: tuple[Id, ...] = ()
    """run 级标签：节点完成可设、边的 ``requires`` 读它（票 03 §2）。"""

    seen_events: tuple[Id, ...] = ()
    """整轮**已揭晓过**的事件 id（M8 票 03 / spec §2）：问号池的事件源按它过滤，整轮不重复。

    作用域 = **整轮**（跨大节共享，大节推进不重置它）；只记事件，不记战斗 / 商店（后两者
    本来就允许重复）。写入发生在**进入问号房**那一步，与 ``pending`` 同一次落盘——于是
    "续档不重抽"对去重同样成立。事件房自己抽的事件**不**记：去重是问号池事件源的规则，而
    "进入节点只落 pending"是票 04 的纪律（这个字段是 M8 唯一被裁定的例外）。**写入方**只在
    事件新出现时追加，故这里不会有重复条目。
    """

    coins: int = Field(default=0, ge=0)
    """铜钱（商店 / 奖励 / 失败扣 ``min(20, coins // 2)``；扣钱与折价都不让它变负）。"""

    morale: int = Field(default=3, ge=0)
    """士气（M8 票 02 / ADR-033）：新局 3，胜负与事件效果改它，归零即整轮结束。

    它是**跨战斗资源**（体力每场重置，D5）：失败阶梯每败扣 2（精英 3），胜利 +1。
    上限是 :attr:`morale_cap`——事件 ``morale_max`` 可抬高上限，当前值同步 +delta。
    """

    morale_cap: int = Field(default=4, ge=0)
    """士气上限（新局 4）：``morale`` 恒不超过它（见模型校验）。"""

    troop: Troop | None = None
    """兵（M8 票 05 / spec §7）：``None`` = 这一轮没有兵；新局由建档层写 ``Troop()``。

    缺省 ``None`` 而不是 ``Troop()``：``RunState`` 的缺省要给 M7 的旧存档 / 测试夹具留一条
    合法形状（"没有兵"），新局的兵是**建档**那一步的显式动作（与初始士气 3 的字段缺省
    不同——士气在旧档里也有值，兵是全新实体）。写入方只有三处：建档（``Troop()``）、
    战斗结算（:meth:`after_battle`）、事件 (:meth:`apply_troop_upgrade`）。
    """

    backpack: Backpack

    bagua_slots: Annotated[tuple[int, ...], Field(max_length=MAX_BAGUA_SLOTS)] = ()
    """兵法槽（ADR-041）：背包里被遗物**开辟**成兵法槽的格号（升序、``0..23``）。

    它是背包属性，不随兵存亡：兵阵亡到 ``troop = None`` 之后槽位与槽里的技能都保留。
    写入方只有两处：遗物获得时（``settle._Ledger`` 的 ``offer_relic`` / ``buy_relic`` /
    ``offer_boss_relic``，按 :data:`sgs.skills.relics.RELIC_BAGUA_SLOTS`）与事件效果
    ``set_bagua_slot``。**"兵获得兵法槽技能"不是效果，是规则**（ADR-041）：编译时读
    :func:`bagua_skills` 并进兵座 ``grants``。

    缺省空元组：新局没有兵法槽；旧档是 v2（``bagua_slots`` 不存在）⇒ 版本门拒绝续档。
    """

    relics: Annotated[tuple[Id, ...], Field(max_length=MAX_RELICS)] = ()
    """遗物栏（≤6）：每场开局按 ``grants`` 的 ``relic`` 生效（票 02 §5）。"""

    node_status: dict[Id, NodeStatus] = Field(default_factory=dict)
    """节点进度，键是 :func:`progress_key` 的形式。"""

    reach: ReachOverride | None = None
    """一次性可达性覆盖（M8 票 04 / ADR-034）：事件 ``open_reach`` 写、``available_next`` 读。

    它**不是**派生值：覆盖是"这轮允许走哪一格"的事实，边算不出来（ADR-034）。生命周期很短——
    写它的那次结算落进存档，**进入下一个节点**时清空（:meth:`model_copy` 的落盘纪律）；
    于是它永远是"从当前节点出发的下一列"，跨节点残留会变成第二份图。
    """

    tag_events: tuple[TagEvent, ...] = ()
    """这一次进入**刚触发过**的标签规则（M8 票 34 / ADR-037；空 = 没有标签开火）。

    写入方只有 :func:`sgs.script.compile.enter_node`：每次进入把上一份整体换掉，故它永远
    描述"当前这一脚进来时发生了什么"。放在 ``pending`` 之前是因为它与 ``pending`` **同一次**
    落盘（进节点 = 一件事）；它也不是派生值——"实际兑现了什么"（折了多少钱 / 抽到哪件遗物）
    只有当时那一拍知道，重放求值不会得到同一份回执。
    """

    pending: Pending | None = None
    """唯一的"当前"：非空 = 正在这个节点里（含战斗中）。"""

    def model_copy(
        self, *, update: Mapping[str, Any] | None = None, deep: bool = False
    ) -> "RunState":
        """`model_copy` 在这里多一条**落盘纪律**：写 ``pending`` 的那次一并清空 ``reach``。

        "**进节点即消耗**"（票 04 / ADR-034）不是某一条进入路径的礼貌，而是"覆盖只对下一列
        有效"的收口：所有进入路径都只写 ``pending``（``compile.enter_node`` 就是一次
        ``model_copy(update={"pending": ...})``），故把纪律放在这个共同的写入口上，免得每条
        进入路径各清一次、或漏清一次让旧覆盖偷偷生效。显式同时写 ``reach`` 的调用方不受影响
        （后写取代前写的那一方自己负责）。
        """
        changes = dict(update or {})
        if changes.get("pending") is not None and "reach" not in changes:
            changes["reach"] = None
        return super().model_copy(update=changes, deep=deep)

    def after_battle(self, *, troop_seat_alive: bool) -> "RunState":
        """战斗结算里**只管兵**的那一步（M8 票 05 / spec §7）：阵亡 ⇒ ``count −1``。

        到 0 ⇒ ``troop = None``（兵消失，不保留一条 ``count == 0`` 的死兵）；活下来则原样
        返回同一份事实（不可变，返回 ``self`` 也合法）。

        **主角阵亡不改变这条**（Q27）：本方法只读"兵那个座位死没死"，不为终局让路——
        "本场判负 / 是否整轮结束"是结算层的事，与兵的数量是两条独立的账。
        """
        if self.troop is None or troop_seat_alive:
            return self
        remaining = self.troop.count - 1
        troop = (
            None
            if remaining == 0
            else self.troop.model_copy(update={"count": remaining})
        )
        return self.model_copy(update={"troop": troop})

    def apply_troop_upgrade(self, effect: UpgradeTroopEffect) -> "RunState":
        """一次事件 ``upgrade_troop``：把四个增量**累积**到当前兵上（M8 票 05 / spec §7）。

        四个增量都可选（``None`` = 这一项不动）：体力上限 / 起手牌 / 护甲是**加**，技能是
        **追加**。累积结果必须落在引擎边界内（技能 :data:`MAX_TROOP_SKILLS` 条 / 体力上限
        :data:`TROOP_HP_MAX_CAP` / 护甲 :data:`~sgs.state.ARMOR_CAP` / 起手
        :data:`TROOP_START_HAND_CAP`）——**越界判红**，不静默截断：那说明事件数据写大了，
        静默夹取会让"升级到底加了多少"变成第二份真相。

        ``d_hp_max`` 抬的是**上限**，而兵每场满血（:attr:`Troop.hp_max`）⇒ 下一场编译出的
        兵座 ``hp == hp_max == 新上限``：初始体力同步抬同样的量，兵没有独立的当前体力字段
        可改（也不加一个）。

        没有兵时升级 = 内容错误（选项该用 ``Requirement.troop_min`` 灰显），fail-closed
        报红不静默丢弃。
        """
        troop = self.troop
        if troop is None:
            raise ScriptError(
                rule_id="script.troop.no_troop",
                loc="troop",
                reason=(
                    "当前没有兵，upgrade_troop 无处累积：写出这条效果的事件该用 "
                    "Requirement.troop_min 把选项灰显掉，而不是让一次升级悄悄消失"
                ),
            )
        hp_max = troop.hp_max + (effect.d_hp_max or 0)
        start_hand = troop.start_hand + (effect.d_start_hand or 0)
        armor = troop.armor + (effect.d_armor or 0)
        skills = troop.skills + tuple(effect.skills)
        _require_troop_bound(
            field="hp_max",
            label="体力上限",
            value=hp_max,
            low=1,
            high=TROOP_HP_MAX_CAP,
            unit="",
        )
        _require_troop_bound(
            field="start_hand",
            label="起手牌",
            value=start_hand,
            low=1,
            high=TROOP_START_HAND_CAP,
            unit="张",
        )
        _require_troop_bound(
            field="armor",
            label="护甲",
            value=armor,
            low=0,
            high=ARMOR_CAP,
            unit="点",
        )
        if len(skills) > MAX_TROOP_SKILLS:
            raise ScriptError(
                rule_id="script.troop.upgrade_out_of_range",
                loc="troop.skills",
                reason=(
                    f"upgrade_troop 把技能推到 {len(skills)} 条，超过兵座的引擎上限 "
                    f"{MAX_TROOP_SKILLS} 条（与 AI 座位同档：4 条初始 + 最多 2 条随机）："
                    "越界判红，不静默截断"
                ),
            )
        if len(set(skills)) != len(skills):
            duplicated = sorted({skill for skill in skills if skills.count(skill) > 1})
            raise ScriptError(
                rule_id="script.troop.duplicate_skill",
                loc="troop.skills",
                reason=(
                    f"upgrade_troop 重复追加了 {duplicated}：同一座位的同一个技能只许出现一次"
                    "（否则下一场编译时 PveConfig 才拒，错离现场太远）"
                ),
            )
        return self.model_copy(
            update={
                "troop": Troop(
                    count=troop.count,
                    hp_max=hp_max,
                    start_hand=start_hand,
                    armor=armor,
                    skills=skills,
                )
            }
        )

    @model_validator(mode="after")
    def _morale_never_exceeds_its_cap(self) -> "RunState":
        """士气恒不超过上限（M8 票 02 / spec §5）：**模型**判红，不靠调用方自律。

        ``model_copy(update=...)`` 不跑校验，故结算侧自己把结果夹到 ``[0, morale_cap]``；
        这一条挡的是建档 / 读档 / 手写测试摆出的越界态（UI 会把它画成 5/4）。
        """
        if self.morale > self.morale_cap:
            raise ValueError(
                f"morale 不能超过 morale_cap：实得 {self.morale} > {self.morale_cap}"
            )
        return self

    @model_validator(mode="after")
    def _bagua_slots_are_ascending_distinct_cells(self) -> "RunState":
        """兵法槽：升序、不重复、落在背包格内、**不与出战槽重叠**（spec §0.3 / §0.4）。

        槽位优先于"格子里有没有技能"——兵法槽是格子的标记，不是内容；空格子也能被开辟
        （技能放进去是之后的事，见 ``script-loadout.js`` 的拖拽）。
        """
        slots = self.bagua_slots
        if tuple(sorted(set(slots))) != slots:
            raise ValueError(f"bagua_slots 必须升序且不重复：实得 {list(slots)}")
        equipped = set(self.backpack.equipped_slots)
        for slot in slots:
            if not 0 <= slot < BACKPACK_SLOTS:
                raise ValueError(
                    f"bagua_slots 的格号越界：{slot} 不在 [0, {BACKPACK_SLOTS}) 内"
                )
            if slot in equipped:
                raise ValueError(
                    f"bagua_slots 与出战槽重叠：{slot} 已在 {list(self.backpack.equipped_slots)} 里"
                )
        return self

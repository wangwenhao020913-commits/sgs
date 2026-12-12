"""结算：奖励发落 / `pick k` / **Boss 结算顺序** / 失败阶梯与士气 / 事件改路 / 事件内战斗
（M7 票 17；M8 票 02、04、06、12）。

依据 **票 03 §4（奖励与失败）**、**票 02 §3（抽卡与兜底）、§8（Boss 顺序）、§9（失败）**、
**票 04 §3（可达性覆盖 / 关节点 / 死路终局）**。

结算**不再取随机**：该节点的一切随机在进入时已物化进 ``pending.spec``（票 04 §0 纪律 2），
这里只是"按 spec 发账"。于是"续档不重抽"是**同义反复**，而不是一条靠纪律维持的承诺。
**两处例外**都在票面上写明"在结算时抽定"：

- 事件 ``open_reach{scope="random_one"}``：用 ``script.event:<节点>`` 抽一次，结果写进存档
  （``run.reach``）；
- 转化台（``ConvertSpec``）：产物或铜钱因子用 ``script.convert:<节点>`` 抽一次
  （:data:`sgs.script.rng.CONVERT_SUBSTREAM`，M8 票 11 登记成第十条子流），结果落在
  :class:`SkillsConverted` 与 ``RunState.coins`` 里。

一次结算 = 一个 :class:`SettleResult`：**有序的事件序列** + 新的 ``RunState``（``None`` =
整轮结束）。事件序列是钉住顺序的手段——Boss 房的顺序用**事件序列**断言，不用"最终状态
相等"糊过去（票 17 的验收）。

Boss 房（``is_boss``）的顺序**钉死**（D18 / 票 02 §8）：

1. 先**失去本场 4 条出战技能**（从 run 彻底删掉；池里仍在，以后还能再抽到）——**数据关不掉**；
2. **两次三选一**（每轮 3 张候选）；
3. **1 件遗物**（无货 ⇒ 折 :data:`sgs.data.RELIC_PRICE` 铜钱）；
4. **15 铜钱**；
5. 再追加房间的 ``extra_reward``（铜钱 + 它的 ``pick k`` 轮次）。

非 Boss 战斗：**全队模板奖励累加**（敌方座位的模板；票 03 §4）+ 房间 ``extra_reward``。

失败阶梯（M8 票 02 / ADR-033；取代 M7 的两档）：

- ``is_boss`` ⇒ **整轮结束**（``run=None``，``RunEnded(reason="boss_loss")``），不发奖；
- 其余（``story`` / ``elite`` / ``battle``）⇒ 该节点 ``closed``（不可重打）、整轮继续、
  **扣 ``min(20, coins // 2)`` 铜钱**、**士气 -2（精英 -3）**，不发奖；
  士气降到 0 ⇒ 追加 ``RunEnded(reason="morale_loss")``（``run=None``）；
  士气没归零但**这一步之后没有可到达节点** ⇒ 追加 ``RunEnded(reason="no_path")``（前路断绝）。
- 顺序**固定**：关节点 → 扣钱 → 扣士气 → 判终局；事件序列按此顺序落。

主角阵亡 = 本场判负，走上面这条阶梯，不另立终局原因（spec §1 的裁定）。

**事件改路**（M8 票 04 / ADR-034；spec §3）：

- ``open_reach{scope}`` ⇒ 写一条一次性覆盖进 ``run.reach``：``all`` = 下一列全部节点、
  ``random_one`` = 下一列随机一个（``script.event:<节点>`` 子流）；**后写取代前写**。
- ``close_node{node}`` ⇒ 只许**同一大节内、列号比当前节点大**的节点（否则判红），写进
  ``node_status = closed``；已关闭节点任何进入方式都进不去（覆盖也一样）。
- 两种效果都**不**另发 :class:`SettleEvent`：它们的可见结果就是 ``RunState`` 里的
  ``reach`` / ``node_status``（审计读这两个字段，界面提示读 ``reach.source``）。

每一笔"走完 / 没走完"的结算还会**钉一条位置**进 ``reach``（``nodes=()`` = 不取代边，
``source`` = 本次结算的节点）：事件把远处节点标成 ``closed`` 之后，"最靠后已结算节点"
可能指向那个从没人站过的节点，``board.current_node`` 要靠这条 ``source`` 才认得出"这一步
从哪儿出发"（见 :func:`sgs.script.board.current_node`）。

**转化台**（M8 票 06 / ADR-036；spec §6）：事件效果 ``open_convert`` 只做"开台"——同一个
节点的 ``pending.spec`` 换成 :class:`~sgs.script.state.ConvertSpec`（``node_room`` = 打开它的
那个房间），节点**不**结算。下一次结算才校验三条投入（恰好 3 条 / 都在背包里 / 不重复 /
有拥有者势力）、把这三条从背包里拿走、再按 §6 的顺序判定：

1. 三条同势力 **且** 稀有度全同 ⇒ 先试"同势力 ∧ 恰好升一档"（两条都生效）；
2. 同势力支 ⇒ 池 = 该势力 ∧ 稀有度 ≥ 投入最高档（排除已拥有）；池空 ⇒ 退第 3 步；
3. 升一档（不限势力；最高档已是传说 ⇒ 没有这一档）；
4. 都不成立 / 池还空 ⇒ 铜钱 ``floor(Σ 稀有度价 × factor)``（下限 1）。

产物**不另立折价规则**：装得下就进包，已拥有 / 满包就走既有的 ``_hand_over_skill``
（spec §6.6）。这一笔铜钱记在 :class:`SkillsConverted.amount`，**不**另发
:class:`CoinsGained`（与 :class:`PickOffered.coins` 同一记账口径）。

**转化台可以放弃**（M8 票 36；用户 2026-12-03 裁定 A「引擎加一条出口」）：
``SettleOrder.abandon=True`` ⇒ 不校验三条、不拿任何技能、不发 :class:`SkillsConverted`，
直接走 :func:`_finish`（节点 ``completed`` / 房间 ``on_clear`` / 大节推进 / 死路终局，与
"投完三条"完全同一条收尾）。这个字段**只属于转化台**：别的 ``pending.spec`` 收到它判
``script.settle.abandon_unsupported``（那些房间拿它当"跳过"就是另一条规则）；同时给了
``picks`` 时按放弃算（``picks`` 忽略，不是坏输入）。

**进节点时的标签求值**（M8 票 34 / ADR-037；``compile.enter_node`` 调
:func:`apply_effects_now`）：``TagRule`` 的触发器效果与事件选项走**同一个**
:func:`_apply_event_effects` 执行器，所以"标签给一条技能"与"事件给一条技能"在折价 / 装包 /
满栏上没有第二种口径。差别只有两处，都来自"进入节点不是终局、也不该进不去"：

- 这一本账用 ``_Ledger(entering=True)``：士气夹在 1（不能由标签把整轮打死；终局只由结算层
  发 ``RunEnded``），花费扣光为止（不能因为付不起就永远进不了那一格）；
- 它**不**产出 :class:`SettleResult`：效果折回 ``RunState``，可读回执（``_Ledger.receipts``）
  落进 ``RunState.tag_events``，供棋盘提示"刚才触发了什么"。

随机一律走 ``script.tag:<节点>``（:data:`sgs.script.rng.TAG_SUBSTREAM`）：``random_tag`` 与
触发器里"随机给一件遗物"都在它上面取数，不借用 ``script.relic`` / ``script.event``。

**事件内战斗**（M8 票 12 / spec §4、裁定 Q3/Q17）：事件选项的 ``start_battle{battle}`` 只做
"挂起一场战斗"——同一节点的 ``pending.spec`` 换成那场战斗的 :class:`BattleSpec`（种子 / header /
各轮候选在这一步物化），并带上续跑点（事件房 ``node_room`` / 战斗房 ``battle`` / 事件与选项
下标 / ``remaining`` = 该选项还没执行的那半截效果）。它仍报 ``kind == "battle"``：**打**这一侧
与房间战同形，网页层不用为它分叉。之后按普通战斗结算：

- **赢** ⇒ 先按普通战斗发奖（模板奖励 / Boss 顺序 / 胜利士气），再回事件收尾：续跑
  ``remaining``（与直接结算事件走同一个 :func:`_apply_event_effects`，士气归零 / ``open_convert``
  照旧），最后按**事件房**的 ``on_clear`` 完成节点（:func:`_resume_event_after_battle`）；
- **输** ⇒ 按 ``spec.battle`` 那间战斗房的种类走 :func:`_settle_defeat`（``is_boss`` ⇒
  ``boss_loss``；其余关节点 + 扣钱 + 扣士气），``remaining`` **丢弃**；
- 中间态只记一个续跑点：同一选项里第二场 ``start_battle``、或 ``open_convert`` 与
  ``start_battle`` 同现，都判可读错误（"节点内推进"的下一拍只能有一个）。

**兵**（M8 票 05 的方法，票 06 接线；spec §7、Q27）：战斗结算读
``SettleOrder.troop_seat_alive``——``False`` ⇒ ``RunState.after_battle`` 扣 1、到 0 即
``troop = None``。它在**胜负两条路上**都扣（主角阵亡不抑制这条账），``None``（没报）不扣。

事件 ``troop_count{delta}``（M8 票 30）是**另一条**账：``count + delta`` 夹到 ``0..TROOP_COUNT_CAP``
（到 0 即 ``troop = None``；没有兵时加兵用 ``Troop()`` 的初始属性新建），实际变化才落一条
:class:`TroopChanged`（与 :class:`MoraleChanged` 同姿态，0 不落事件）。``delta`` 本身的
``!= 0`` / ``|delta| <= 3`` 是**数据门**（票 30 的 ``script_library.troop_count_out_of_range``），
不在结算侧静默截断。

**技能 X 选一**（M8 票 30；票 33 让 X = ``pick_skill.count``；用户 2026-12-01 裁定「打开三选一，
玩家挑一条，沿用战斗奖励那张卡」）：事件选项的 ``pick_skill`` 只做"挂起一次 X 选一"——同一
节点的 ``pending.spec`` 换成 :class:`~sgs.script.state.PickSpec`，候选在**这一步**从
``script.reward:<节点>:<round>`` 子流抽定（与战斗奖励同一条流、同一套 ``clean_pool`` /
``draw_candidates``；张数 = 那条效果的 ``count``），连同续跑点（事件房 / 事件与选项下标 /
``remaining`` = 该选项还没执行的那半截效果）写回同一个 ``pending.node_id``。
第二次结算带 ``picks=[id]``：技能走既有的 ``Ledger.pick`` / ``_hand_over_skill``（已拥有 /
满包 ⇒ 折稀有度价），再续跑 ``remaining``、按事件房收尾（与"事件内战斗胜利后续跑"共用
:func:`_advance_event`）。``picks`` 必须恰好一条（池空时按规则折
:data:`EMPTY_POOL_COINS`），数量不对 / 不在候选里 / 空选择都是可读错误。

**一个选项可以串多拍**（ADR-044）：``start_battle`` / ``pick_skill`` / ``open_convert`` 都是
**暂停点**，拍与拍按**书写顺序**走，"还没执行的那半截效果"就是续跑点（只记在 ``pending.spec``
上，不另立状态机）。每一拍各自抽签：``PickSpec.round`` / ``BattleSpec.reward_offset`` 记住本节点
已经用掉几个 ``script.reward:<节点>`` 下标，于是连写两个三选一不会抽出同一组候选。

**授予遗物的两种形态**（M8 票 33；用户 2026-12-01「可以是随机的，也可以是指定的」）：
``grant_relic{relic}`` 写了 = 指定那一件；不写 = **随机**，在结算那一拍从「已启用且尚未拥有」
里均匀抽一件（``script.relic:<节点>`` 新子流，工厂住 :func:`sgs.script.rng.relic_stream`；
算术住 :func:`sgs.script.rewards.draw_random_relic`）。一件都抽不出来（全已拥有）⇒ 走**既有**
折价 :data:`sgs.data.RELIC_PRICE` 铜钱 + :class:`RelicOffered(relic=None)`（与 Boss 那件遗物
同一条兜底）；抽到之后重复 / 满栏的既有口径不变（丢弃，不折铜钱）。

铜钱记账的口径：**整笔收支**各发一条 :class:`CoinsGained` / :class:`CoinsLost`（模板累加 /
Boss 15 / ``extra_reward`` / 事件 / 失败扣钱 / 商店付款）；**单步折价**（池空 3、重复或满包
折稀有度价、遗物无货折 10）记在那一步自己的事件里（:class:`PickOffered.coins` /
:class:`RelicOffered.coins`），不另发一条——否则同一笔钱在事件序列里出现两次。

士气记账同理：**实际**变化才发一条 :class:`MoraleChanged`（胜负 / 事件效果），0 不落事件；
事件 ``morale_max`` 改上限时，当前值同步变化量与上限本身都落回 :class:`RunState`。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sgs.data import (
    RARITY_PRICES,
    RELIC_PRICE,
    CloseNodeEffect,
    CoinsEffect,
    EventEffect,
    GrantRelicEffect,
    GrantSkillEffect,
    Layer,
    MoraleEffect,
    MoraleMaxEffect,
    Node,
    OpenConvertEffect,
    OpenReachEffect,
    PickSkillEffect,
    RandomTagEffect,
    Reward,
    Room,
    RoomKind,
    Script,
    ScriptLibrary,
    room_clear_flags,
    SetBaguaSlotEffect,
    SetFlagsEffect,
    SkillValueTable,
    StartBattleEffect,
    TroopCountEffect,
    UpgradeTroopEffect,
    skill_value,
)

from sgs.skills import RELIC_BAGUA_SLOTS

from . import lookup, rewards
from .board import (
    next_candidates,
    next_layer_index,
    position_override,
)
from .compile import materialise_spec
from .errors import ScriptError
from .rng import event_stream, relic_stream, tag_stream, uniform_sample
from .state import (
    BACKPACK_SLOTS,
    BAGUA_SLOT_DIRECTION,
    BAGUA_SLOT_START,
    CONVERT_PICK_COUNT,
    MAX_RELICS,
    Backpack,
    BattleSpec,
    ConvertSpec,
    EventSpec,
    Id,
    NodeStatus,
    Pending,
    PickSpec,
    ReachOverride,
    RunState,
    ShopSpec,
    TROOP_COUNT_CAP,
    Troop,
    UnknownSpec,
    equipped_skills,
    progress_key,
)

__all__ = [
    "BattleStarted",
    "CoinsGained",
    "CoinsLost",
    "FlagsSet",
    "LoseEquipped",
    "MoraleChanged",
    "NodeClosed",
    "PickOffered",
    "RelicOffered",
    "RelicsGained",
    "RunEnded",
    "SettleEvent",
    "SettleOrder",
    "SettleResult",
    "ShopBuyResult",
    "SkillsConverted",
    "SkillsGained",
    "TroopChanged",
    "apply_effects_now",
    "buy_shop_item",
    "settle_node",
]

CoinReason = Literal["rewards", "boss", "extra", "event", "convert"]
"""铜钱收入的来由（``convert`` = 重复持有 / 满包 / 池空这类折价）。"""

MoraleReason = Literal["victory", "defeat", "elite_defeat", "event"]
"""士气变动的来由：胜 +1、普通战败 -2、精英战败 -3、事件 ``morale{delta}`` / ``morale_max{delta}``。

``event`` 覆盖两种事件效果（上限变化时当前值的同步量也是它）：界面与审计只需要知道
"这一笔来自事件"，细节在事件文案里。
"""


class _Frozen(BaseModel):
    """本模块模型的共同纪律：不可变、无多余字段（拼错的键当场判红）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# 结算事件（一次结算 = 一条有序序列；结算弹窗与序列断言都读它）
# ---------------------------------------------------------------------------


class LoseEquipped(_Frozen):
    """Boss 房第一步：失去本场 4 条出战技能（``skills`` 可能为空）。"""

    kind: Literal["lose_equipped"] = "lose_equipped"
    skills: tuple[Id, ...]


class PickOffered(_Frozen):
    """一次 `k 选 1`（``candidates`` 空 = 池空；``chosen`` 空 = 放弃）。"""

    kind: Literal["pick"] = "pick"
    round: int
    """第几轮（整场结算内 0 起，与 ``spec.rewards`` 的下标一一对应）。"""

    candidates: tuple[Id, ...]
    chosen: Id | None
    coins: int = 0
    """这一轮折成的铜钱：池空 = 3；重复持有 / 满包 = 该技能的稀有度价；放弃 = 0。"""


class RelicOffered(_Frozen):
    """一件遗物的**结果**：``relic=None`` ⇒ 无货，折 10 铜钱（:data:`RELIC_PRICE`）。

    两个来源共用这一条：Boss 房第三步的那 1 件，以及事件 ``grant_relic`` 的**随机**形态抽不出
    任何一件时（M8 票 33；全已拥有）。后者的兜底因此与 Boss 逐字一致，不新造事件形状。
    """

    kind: Literal["relic"] = "relic"
    relic: Id | None
    coins: int = 0


class SkillsGained(_Frozen):
    """获得技能（进背包的第一个空格，即出战槽优先，票 02 §2）。"""

    kind: Literal["skills"] = "skills"
    skills: tuple[Id, ...]


class RelicsGained(_Frozen):
    """获得遗物（进遗物栏，≤6）。"""

    kind: Literal["relics"] = "relics"
    relics: tuple[Id, ...]


class FlagsSet(_Frozen):
    """设 run 级标签（房间 ``on_clear`` / 事件选项）。"""

    kind: Literal["flags"] = "flags"
    flags: tuple[Id, ...]


class CoinsGained(_Frozen):
    """一笔铜钱收入（模板累加 / Boss 15 / ``extra_reward`` / 事件 / 折价）。"""

    kind: Literal["coins"] = "coins"
    amount: int
    reason: CoinReason


class CoinsLost(_Frozen):
    """一笔铜钱支出（失败扣钱 / 事件花费 / 商店付款）。"""

    kind: Literal["coins_lost"] = "coins_lost"
    amount: int


class MoraleChanged(_Frozen):
    """一笔士气变动（M8 票 02）：``amount`` = **实际**变化量（已夹到 ``[0, morale_cap]``）。

    只在实际变化时落一条（0 不落）：胜利 +1 但已在 ``morale_cap`` 时**没有**这条事件。
    ``reason`` 区分胜负与事件（见 :data:`MoraleReason`）；士气归零时它后面紧跟
    :class:`RunEnded`（``reason="morale_loss"``）。
    """

    kind: Literal["morale"] = "morale"
    amount: int
    reason: MoraleReason


class NodeClosed(_Frozen):
    """非 Boss 战败：该节点关闭（不可重打），整轮继续。"""

    kind: Literal["node_closed"] = "node_closed"
    node_id: str


class TroopChanged(_Frozen):
    """一笔兵数量变动（M8 票 30；spec §7）：``amount`` = **实际**变化量（已夹到 ``0..3``）。

    与 :class:`MoraleChanged` 同姿态：只在实际变化时落一条（已经在 3 再加 1、没有兵再扣 1
    都**没有**这条事件）。``reason`` 目前只有 ``event``——兵数量的写入方是事件
    ``troop_count``；战斗阵亡的 ``after_battle`` 是另一条账，不经过本事件（票 05 的既有口径）。
    到 0 ⇒ ``RunState.troop`` 置 ``None``，``amount`` 报的是 ``-count``（不是 ``delta``）。
    """

    kind: Literal["troop"] = "troop"
    amount: int
    reason: Literal["event"] = "event"



class BattleStarted(_Frozen):
    """事件内战斗开打（M8 票 12 / spec §4、裁定 Q3/Q17）：节点**不**结算。

    它是"事件 → 战斗"这一拍的过渡事件：``pending.spec`` 已换成那场战斗（仍是 ``kind ==
    "battle"``，多带一个续跑点），之后由 :func:`settle_node` 按普通战斗结算。胜利的续跑与
    失败的失败阶梯各自发它们自己的事件；这一条只报"从事件转进了战斗"，供审计 / 界面读。
    """

    kind: Literal["battle_started"] = "battle_started"
    battle: Id
    """``start_battle`` 点名的那间 ``kind == battle`` 的房间 id。"""

    option: int
    """触发这场战斗的选项下标。"""


class SkillsConverted(_Frozen):
    """转化台的结果（M8 票 06 / ADR-036；spec §6）：三条投入 → 一条产物 **或** 一笔铜钱。

    ``got`` 非空 = 产物技能 id，此时 ``amount`` 是这一笔的**折价**（产物已拥有 / 背包满 ⇒
    走既有的 ``_hand_over_skill`` 折稀有度价，装得下 ⇒ 0）；``got is None`` = 走铜钱那一支，
    ``amount`` = ``floor(Σ 稀有度价 × factor)``（下限 1）。

    这一笔铜钱**不**另发 :class:`CoinsGained`：与 :class:`PickOffered.coins` 同一记账口径
    （单步折价记在那一步自己的事件里，否则同一笔钱在事件序列里出现两次）。
    """

    kind: Literal["converted"] = "converted"
    taken: tuple[Id, ...]
    """投入的三条（按玩家给的顺序；判定不一定用到顺序，但审计要能还原"换掉了什么"）。"""

    got: Id | None = None
    amount: int = 0


class RunEnded(_Frozen):
    """整轮结束（通关 / Boss 战败 / 士气归零 / 前路断绝）：调用方据此删档。

    ``story_loss`` 仍留在封闭集里给既有界面文案读，但 M8 的失败阶梯**不再产生**它：
    剧情战败与非 Boss 战败走同一条"关节点 + 扣钱 + 扣士气"的路（ADR-033），
    只有士气降到 0 才以 ``morale_loss`` 终结。``no_path`` = "这一步之后没有可到达节点"
    （M8 票 04 / Q21；M7 时期这是 :class:`~sgs.script.errors.DeadEndError`）。
    """

    kind: Literal["run_ended"] = "run_ended"
    reason: Literal["cleared", "story_loss", "boss_loss", "morale_loss", "no_path"]


SettleEvent = Annotated[
    BattleStarted
    | CoinsGained
    | CoinsLost
    | FlagsSet
    | LoseEquipped
    | MoraleChanged
    | NodeClosed
    | PickOffered
    | RelicOffered
    | RelicsGained
    | RunEnded
    | SkillsConverted
    | SkillsGained
    | TroopChanged,
    Field(discriminator="kind"),
]
"""结算事件的封闭集（按 ``kind`` 判别）：每种对应结算弹窗里的一个块。"""


class SettleOrder(_Frozen):
    """一次结算的输入：赢没赢 + 三选一的逐轮选择 + 事件选项 + 商店购买 + 转化台放弃。

    ``won`` 只对战斗房有意义（其余房间忽略）；``picks`` / ``option`` / ``purchases``
    各自只属于一种房间，**多传即拒**（结算指令的形状由房间类型决定）；``abandon`` 只属于
    转化台（别的 ``pending.spec`` 收到它判的是**另一个**规则号，见该字段的说明）。
    """

    won: bool = True
    """战斗房的胜负：由服务端从记录流 + ``solve_pve_outcome`` 判，**不接受客户端自报**。"""

    picks: tuple[Id | None, ...] = ()
    """每轮选中的技能 id（``None`` = 放弃）；短于轮次数 ⇒ 缺的那些按放弃算。"""

    option: int | None = None
    """事件选项下标（``None`` = 没选：事件节点必须选一个才谈得上结算）。"""

    purchases: tuple[Id, ...] = ()
    """商店购买清单（按顺序结算；同一件买两次 ⇒ 拒）。"""

    troop_seat_alive: bool | None = None
    """兵那个座位这一场有没有活下来（M8 票 05/06；spec §7、Q27）。

    ``None`` = 这一拍**没有战报**（事件 / 商店 / 转化台，或服务端还没判）：不扣兵——不凭猜
    扣账。战斗里由服务端按记录流判（与 ``won`` 同源）：``False`` ⇒ ``count - 1``，
    ``count`` 到 0 ⇒ ``troop = None``。

    **主角阵亡不抑制它**（Q27）：判负与扣兵是两条独立的账，故它在战败那条路上照样生效。
    """

    abandon: bool = False
    """转化台的"放弃"：开了台不想换 ⇒ 这一拍**什么也不换**，节点照常走完（M8 票 36）。

    用户 2026-12-03 实机踩到"开了台就卡在节点里"后裁定走 **A（引擎加一条出口）**。原型那张
    台子的「取消（回地图）」= "这事算了、继续走"，故收尾与"投完三条"**完全同一条**
    :func:`_finish`（节点 ``completed`` / 房间 ``on_clear`` / 大节推进 / 死路终局），而不是
    关节点（``closed`` 会把放弃变成永久损失）。代价免费，也**不**发 :class:`SkillsConverted`
    ——这一拍没有账要记。

    **只属于转化台**：别的 ``pending.spec`` 收到 ``True`` 判红
    （``script.settle.abandon_unsupported``，``loc`` = 那个 spec 的 ``kind``）——那些房间拿
    它当"跳过"就是另一条规则了，不是本字段的意思。

    与 ``picks`` 同时给 ⇒ **按放弃算**，``picks`` 忽略（界面可能先点了三条再改主意，那不是
    坏输入）；因此它**不能**用空的 ``picks`` 表达：``picks`` 空现在的语义是"没给，读
    ``pending.spec.picks`` 暂存的那三条"（见 :func:`_convert_picks`），两者必须分得开。
    """


class SettleResult(_Frozen):
    """一次结算的结果：有序事件 + 新的 run（``None`` = 整轮结束）。"""

    events: tuple[SettleEvent, ...]
    run: RunState | None
    outcome: Literal["continue", "cleared", "failed"]
    """``continue`` = 整轮继续；``cleared`` = 通关；``failed`` = 整轮失败。"""


class ShopBuyResult(_Frozen):
    """商店**单件即时购买**的结果（剧本商店票 01 / 用户 2026-12-03）。

    与 :class:`SettleResult` 的差别只有一条：**节点没有走完**——``run`` 恒非空、``pending``
    原样保留（只有铜钱 / 背包 / 遗物变），故这里没有 ``outcome``。事件与结算同一套封闭集：
    :class:`CoinsLost` + :class:`SkillsGained` / :class:`RelicsGained`。
    """

    events: tuple[SettleEvent, ...]
    run: RunState


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def settle_node(
    *,
    run: RunState,
    library: ScriptLibrary,
    value_table: SkillValueTable,
    order: SettleOrder | None = None,
) -> SettleResult:
    """结算 ``run.pending`` 里的那个节点（战斗 / 事件 / 商店 / 问号房揭晓后的内层）。

    :raises ScriptError: 没有待结算的节点 / 快照与 run 对不上 / 选项或购买不合法 /
        铜钱不够 / 结算指令与房间类型对不上。
    """
    request = SettleOrder() if order is None else order
    if run.pending is None:
        raise ScriptError(
            rule_id="script.settle.no_pending",
            loc=run.script_id,
            reason="没有待结算的节点：结算只发生在进入节点之后（票 04 §2 的 S_done）",
        )
    script = lookup.script_of(library, run.script_id)
    layer = lookup.layer_of(script, run.layer_index)
    node = lookup.pending_node_of(layer, run.pending)
    room = lookup.room_of(library, node.room)
    spec = run.pending.spec
    if isinstance(spec, UnknownSpec):
        room = lookup.room_of(library, spec.revealed.room)
        spec = spec.revealed.spec
    # 「放弃」只属于转化台（M8 票 36）：别的房间拿它当"跳过"是另一条规则，故这里判**另一个**
    # 规则号，而不是混进 ``_reject_foreign_fields`` 的 ``unexpected_choice``。位置在解包之后：
    # 问号房报的是它**揭晓出来**的那个 kind（真正在结算的是那份 spec）。
    if request.abandon and not isinstance(spec, ConvertSpec):
        raise ScriptError(
            rule_id="script.settle.abandon_unsupported",
            loc=spec.kind,
            reason=(
                f"这个节点结算的是 {spec.kind!r}，没有「放弃」这条路："
                "abandon 只属于转化台（别的房间拿它当跳过就是另一条规则）"
            ),
        )
    ledger = _Ledger(run=run, value_table=value_table)
    if isinstance(spec, BattleSpec):
        return _settle_battle(
            ledger=ledger,
            room=room,
            spec=spec,
            order=request,
            script=script,
            layer=layer,
            node=node,
            library=library,
        )
    if isinstance(spec, EventSpec):
        return _settle_event(
            ledger=ledger, spec=spec, order=request, script=script,
            layer=layer, node=node, room=room, library=library,
        )
    if isinstance(spec, ShopSpec):
        return _settle_shop(
            ledger=ledger, spec=spec, order=request, script=script,
            layer=layer, node=node, room=room, library=library,
        )
    if isinstance(spec, ConvertSpec):
        # 转化台没有房间种类：房间由 spec 自带（打开它的那个房间，含问号房揭晓出的内层房）。
        return _settle_convert(
            ledger=ledger, spec=spec, order=request, script=script,
            layer=layer, node=node, library=library,
        )
    if isinstance(spec, PickSpec):
        # 技能三选一同理：没有房间种类，收尾按打开它的那个房间（含问号房揭晓出的内层房）。
        return _settle_pick(
            ledger=ledger, spec=spec, order=request, script=script,
            layer=layer, node=node, library=library,
        )
    raise ScriptError(
        rule_id="script.settle.unknown_spec",
        loc=run.pending.node_id,
        reason=f"pending.spec 的 kind = {spec.kind!r} 不在可结算的六类里",
    )


# ---------------------------------------------------------------------------
# 战斗：胜利发奖 / 失败三态
# ---------------------------------------------------------------------------


def _settle_battle(
    *,
    ledger: "_Ledger",
    room: Room,
    spec: BattleSpec,
    order: SettleOrder,
    script: Script,
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
) -> SettleResult:
    _reject_foreign_fields(order, picks=True, troop=True)
    # 事件内战斗：``room`` 是事件房，真正**打的**那场由 spec.battle 点名（票 12）。胜利发奖与
    # 失败阶梯都读它；只有收尾回哪儿不同（胜利回事件，其余回房间）。
    battle_room = lookup.room_of(library, spec.battle) if spec.battle is not None else room
    # 兵的账先结：它在胜负两条路上都要减（Q27：主角阵亡不抑制兵的 -1），故不能写在胜利分支里。
    if order.troop_seat_alive is False:
        ledger.run = ledger.run.after_battle(troop_seat_alive=False)
    if not order.won:
        return _settle_defeat(
            ledger=ledger,
            room=battle_room,
            node=node,
            layer=layer,
            order=order,
            library=library,
        )

    battle = battle_room.battle
    assert battle is not None, "只有带 battle 载荷的房间会被编译 / 结算成一场战斗"
    if battle_room.is_boss:
        lost = equipped_skills(ledger.run.backpack)
        ledger.drop_equipped()
        ledger.events.append(LoseEquipped(skills=lost))
        mine = (rewards.BOSS_PICK_SIZE,) * rewards.BOSS_PICK_ROUNDS
        template_reward = Reward()
    else:
        template_reward = rewards.enemy_reward(
            enemy_templates=spec.enemy_templates, library=library
        )
        mine = rewards.round_sizes(template_reward)
    extra = rewards.round_sizes(battle.extra_reward)
    choices = _choices(order.picks, len(mine) + len(extra))

    index = 0
    if battle_room.is_boss:
        for _ in range(len(mine)):
            ledger.pick(index=index, candidates=_candidates(spec, index), choice=choices[index])
            index += 1
        ledger.offer_boss_relic(spec.boss_relic)
        ledger.coins_gained(rewards.BOSS_COINS, "boss")
    else:
        ledger.coins_gained(template_reward.coins, "rewards")
        for _ in range(len(mine)):
            ledger.pick(index=index, candidates=_candidates(spec, index), choice=choices[index])
            index += 1
    ledger.coins_gained(battle.extra_reward.coins, "extra")
    for _ in range(len(extra)):
        ledger.pick(index=index, candidates=_candidates(spec, index), choice=choices[index])
        index += 1

    ledger.morale_changed(1, "victory")
    if spec.node_room is not None:
        return _resume_event_after_battle(
            ledger=ledger, spec=spec, script=script, layer=layer, node=node, library=library
        )
    return _finish(
        ledger=ledger,
        script=script,
        layer=layer,
        node=node,
        room=room,
        library=library,
    )


def _candidates(spec: BattleSpec, index: int) -> tuple[Id, ...]:
    """第 ``index`` 轮的候选（spec 里更短 = 空轮 ⇒ 结算时折 3 铜钱）。"""
    if index < len(spec.rewards):
        return spec.rewards[index]
    return ()


def _choices(picks: Sequence[Id | None], rounds: int) -> tuple[Id | None, ...]:
    """把玩家给的选择补齐到轮次数（缺的按放弃算）；多给 ⇒ 拒。"""
    if len(picks) > rounds:
        raise ScriptError(
            rule_id="script.settle.too_many_picks",
            loc=f"picks[{rounds}]",
            reason=f"本场只有 {rounds} 轮 k 选 1，收到 {len(picks)} 个选择",
        )
    return tuple(picks) + (None,) * (rounds - len(picks))


def _settle_defeat(
    *,
    ledger: "_Ledger",
    room: Room,
    node: Node,
    layer: Layer,
    order: SettleOrder,
    library: ScriptLibrary,
) -> SettleResult:
    """失败阶梯（M8 票 02 / ADR-033）：Boss ⇒ 终局；其余 ⇒ 关节点 + 扣钱 + 扣士气 + 判路。

    顺序**钉死**：节点 ``closed`` → 铜钱 ``min(20, coins // 2)`` → 士气 -2（精英 -3）→
    士气 ≤0 追加 :class:`RunEnded`（``morale_loss``）→ 仍然没路则追加 ``no_path``。
    事件序列就是这条顺序，测试逐条核对。

    三条**终局出口**（Boss 败 / 士气归零 / 前路断绝）不落 ``RunState``：它们**不跑**
    ``room.on_fail``（ADR-042；script-batch-2 票 02 §B）——终局不再有"这一轮之后"的账。
    非终局的战败在判完路之后跑失败奖惩，节点照旧 ``closed``、标签照样写进 ``run.flags``。

    战败之后**从战败节点继续往前走**（M7 的"只关掉那个节点"）：当前节点钉成这个 ``closed``
    节点（``reach.source``），它的出边照旧是下一步——不是退回上一列重选。
    """
    if order.picks:
        raise ScriptError(
            rule_id="script.settle.picks_on_defeat",
            loc=progress_key(layer.id, node.id),
            reason="战败不发奖励（票 02 §9）：这一场没有 k 选 1 可选",
        )
    if room.is_boss:
        ledger.events.append(RunEnded(reason="boss_loss"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    key = progress_key(layer.id, node.id)
    ledger.status[key] = NodeStatus.CLOSED
    ledger.events.append(NodeClosed(node_id=key))
    lost = min(20, ledger.coins // 2)
    if lost:
        ledger.coins -= lost
        ledger.events.append(CoinsLost(amount=lost))
    elite = room.kind is RoomKind.ELITE
    ledger.morale_changed(-3 if elite else -2, "elite_defeat" if elite else "defeat")
    ledger.reach = position_override(layer=layer, node=node)
    if ledger.morale <= 0:
        ledger.events.append(RunEnded(reason="morale_loss"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    if not _has_next(ledger=ledger, layer=layer, node=node):
        ledger.events.append(RunEnded(reason="no_path"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    _apply_room_effects(
        ledger=ledger,
        effects=room.on_fail,
        layer=layer,
        node=node,
        library=library,
        slot="on_fail",
    )
    run = ledger.run.model_copy(
        update={
            **_pending_fields(ledger),
            "pending": None,
        }
    )
    if ledger.morale <= 0:
        # on_fail 自己把士气打到 0（事件效果不禁止负士气）：同样是终局，不落 RunState。
        ledger.events.append(RunEnded(reason="morale_loss"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    if not _has_next(ledger=ledger, layer=layer, node=node):
        ledger.events.append(RunEnded(reason="no_path"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    return SettleResult(events=tuple(ledger.events), run=run, outcome="continue")


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------


def _settle_event(
    *,
    ledger: "_Ledger",
    spec: EventSpec,
    order: SettleOrder,
    script: Script,
    layer: Layer,
    node: Node,
    room: Room,
    library: ScriptLibrary,
) -> SettleResult:
    _reject_foreign_fields(order, option=True)
    event = lookup.event_of(library, spec.event_id)
    if order.option is None:
        raise ScriptError(
            rule_id="script.settle.event_option_required",
            loc=spec.event_id,
            reason=f"事件 {spec.event_id!r} 必须选一个选项才能结算",
        )
    if not 0 <= order.option < len(event.options):
        raise ScriptError(
            rule_id="script.settle.event_option_out_of_range",
            loc=f"{spec.event_id}/options[{order.option}]",
            reason=(
                f"事件 {spec.event_id!r} 只有 {len(event.options)} 个选项："
                f"下标 {order.option} 越界"
            ),
        )
    option = event.options[order.option]
    # 条件读**整份** RunState（spec §4）：与网页载荷的灰显读同一个函数、同一份原因文案。
    # 检查在效果之前 ⇒ `ledger.run` 就是玩家做选择时的那份状态（效果还没改它）。
    unmet = rewards.requirement_unmet_reason(option.requires, ledger.run)
    if unmet is not None:
        raise ScriptError(
            rule_id="script.settle.event_option_locked",
            loc=f"{spec.event_id}/options[{order.option}]",
            reason=f"选项 {order.option} 的条件不成立：{unmet}",
        )
    return _advance_event(
        ledger=ledger,
        effects=option.effects,
        node_room=room.id,
        event_id=spec.event_id,
        option=order.option,
        script=script,
        layer=layer,
        node=node,
        library=library,
    )


def _apply_event_effects(
    *,
    ledger: "_Ledger",
    effects: Sequence[EventEffect],
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
) -> int | None:
    """依次执行一串效果；遇到"节点内推进"的下一拍**停在那里**并把它的下标交回调用方。

    它是**唯一**的效果执行器：事件选项与它之后的每一次续跑（:func:`_advance_event`）、进节点
    时的标签求值（:func:`apply_effects_now`，由 ``compile.enter_node`` 调用）与房间的完成 /
    失败奖惩（:func:`_apply_room_effects`）都走这一份，不各抄一遍"每种效果改哪本账"。

    返回值 = "下一拍"的下标（``None`` = 这一串跑完了）：``start_battle`` / ``pick_skill`` /
    ``open_convert`` 三种"节点内推进"的效果都要等下一拍（胜负 / 玩家选择 / 转化结果）出来
    才能定后面那半截效果执不执行，故停在它那里——它自己与它之后的尾巴都还没执行，调用方按
    ``effects[beat_at]`` 的具体类型分派（ADR-044：同一个选项可以串多拍，拍与拍之间按书写顺序）。
    """
    for index, effect in enumerate(effects):
        if isinstance(effect, (StartBattleEffect, PickSkillEffect, OpenConvertEffect)):
            return index
        if isinstance(effect, CoinsEffect):
            if effect.amount >= 0:
                ledger.coins_gained(effect.amount, "event")
            else:
                ledger.spend(-effect.amount)
        elif isinstance(effect, SetFlagsEffect):
            ledger.set_flags(effect.flags)
        elif isinstance(effect, GrantSkillEffect):
            ledger.offer_skill(effect.skill)
        elif isinstance(effect, GrantRelicEffect):
            # 票 33：``relic is None`` ⇒ 从未拥有的里随机抽（``script.relic:<节点>``）；
            # 写了就是指定。两者都走同一个 ``offer_relic``（重复 / 满栏的既有口径不变）。
            ledger.offer_relic(
                effect.relic, node_key=progress_key(layer.id, node.id)
            )
        elif isinstance(effect, MoraleEffect):
            ledger.morale_changed(effect.delta, "event")
        elif isinstance(effect, MoraleMaxEffect):
            ledger.morale_max_changed(effect.delta)
        elif isinstance(effect, OpenReachEffect):
            ledger.open_reach(effect.scope, layer=layer, node=node)
        elif isinstance(effect, CloseNodeEffect):
            ledger.close_node(effect.node, layer=layer, node=node)
        elif isinstance(effect, UpgradeTroopEffect):
            ledger.run = ledger.run.apply_troop_upgrade(effect)
        elif isinstance(effect, TroopCountEffect):
            ledger.troop_changed(effect.delta)
        elif isinstance(effect, RandomTagEffect):
            # 票 34：随机授予 / 失去 X 个标签（``script.tag:<节点>``）；事件与标签两处都能写。
            ledger.apply_random_tag(
                effect, library=library, node_key=progress_key(layer.id, node.id)
            )
        elif isinstance(effect, SetBaguaSlotEffect):
            # script-batch-2 票 02（ADR-041）：开辟兵法槽，槽位从背包右下角自动占。
            ledger.open_bagua_slots(effect.count)
    return None


def _advance_event(
    *,
    ledger: "_Ledger",
    effects: Sequence[EventEffect],
    node_room: Id,
    event_id: Id | None,
    option: int | None,
    script: Script,
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
    draw_index: int = 0,
) -> SettleResult:
    """事件选项的那一串效果**跑到下一个'下一拍'为止**，没有下一拍就收尾（ADR-044）。

    它是"节点内推进"的唯一续跑入口：事件选项本身（``_settle_event``）、三选一之后
    （``_settle_pick``）、事件内战斗胜利之后（``_resume_event_after_battle``）与转化台走完
    之后（``_settle_convert``）都调它，于是"同一个选项里连写多条奖惩"只有一条实现。

    ``draw_index`` = **本节点已经用掉的奖励抽取次数**（``script.reward:<节点>:<n>`` 的 ``n``）：
    三选一用它当自己的 ``round``、事件内战斗用它当奖励轮次的起始下标（每一抽各占一个下标，
    ADR-044）；转化台不抽奖励子流 ⇒ 原样传下去。

    三件事按序发生：① 先跑效果（纯效果当场落账）；② 士气被打到 0 ⇒ 终局（不续跑）；
    ③ 遇到下一拍 ⇒ 把它挂成新的 ``pending``（连同"还没执行的那半截"），否则按事件房收尾。
    """
    room = lookup.room_of(library, node_room)
    # 这一拍写下的 open_reach 属于同一个节点的"这一步"：进节点时的清空纪律不适用，故把它接过来
    # （与 _settle_convert / _settle_pick 同一条读法，否则 _finish 会钉一条空覆盖把它顶掉）。
    ledger.reach = ledger.run.reach
    beat_at = _apply_event_effects(
        ledger=ledger, effects=effects, layer=layer, node=node, library=library
    )
    if ledger.morale <= 0:
        ledger.events.append(RunEnded(reason="morale_loss"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    if beat_at is not None:
        beat = effects[beat_at]
        remaining = tuple(effects[beat_at + 1 :])
        if isinstance(beat, StartBattleEffect):
            return _start_event_battle(
                ledger=ledger,
                event_id=event_id,
                option=option,
                effect=beat,
                remaining=remaining,
                draw_index=draw_index,
                layer=layer,
                node=node,
                room=room,
                library=library,
            )
        if isinstance(beat, PickSkillEffect):
            return _start_pick(
                ledger=ledger,
                event_id=event_id,
                option=option,
                effect=beat,
                remaining=remaining,
                draw_index=draw_index,
                layer=layer,
                node=node,
                room=room,
                library=library,
            )
        return _open_convert(
            ledger=ledger,
            layer=layer,
            node=node,
            room=room,
            event_id=event_id,
            option=option,
            remaining=remaining,
            draw_index=draw_index,
        )
    return _finish(
        ledger=ledger,
        script=script,
        layer=layer,
        node=node,
        room=room,
        library=library,
    )


def apply_effects_now(
    *,
    run: RunState,
    effects: Sequence[EventEffect],
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    value_table: SkillValueTable,
    name_of: Callable[[str], str] | None = None,
) -> tuple[RunState, tuple[str, ...]]:
    """把一串效果**立刻**落到一份 run 上，返回 ``(新 run, 可读回执)``（M8 票 34）。

    调用方只有进节点时的标签求值（:func:`sgs.script.compile._apply_tag_rules`）：这里不产生
    :class:`SettleResult`、不发结算事件，只把 :func:`_apply_event_effects` 的账折回
    ``RunState``——**同一个执行器**，所以"标签给一条技能"与"事件给一条技能"在折价 / 装包 /
    满栏上的口径不可能分叉。

    这一本账用 ``entering=True``（见 :class:`_Ledger`）：士气夹在 1、花费扣光为止——进入节点
    不是终局、也不该因为资源不够而进不去。可达性覆盖**不**从这里写回：``open_reach`` 在加载
    期已被 ``script_library.tag_effect_not_allowed`` 拦住，手拼的快照到这里也 fail-closed
    （``script.tag.effect_not_applyable``），免得写一条会被结算清掉的死覆盖。

    ``name_of``：``id → 中文显示名``，只作用于回执文案（``_Ledger._name``）。名字的唯一来源
    在接入层，引擎不持有它；不传 ⇒ 回执照旧印 id。
    """
    ledger = _Ledger(
        run=run, value_table=value_table, entering=True, name_of=name_of
    )
    beat_at = _apply_event_effects(
        ledger=ledger, effects=effects, layer=layer, node=node, library=library
    )
    if beat_at is not None:
        raise ScriptError(
            rule_id="script.tag.effect_not_applyable",
            loc=progress_key(layer.id, node.id),
            reason=(
                "进节点时的标签求值兑现不了'节点内推进'的效果（start_battle / pick_skill / "
                "open_convert 要换掉这个节点的 pending）：加载器本该拦住这种写法"
                "（script_library.tag_effect_not_allowed）"
            ),
        )
    updated = ledger.run.model_copy(
        update={**_pending_fields(ledger), "reach": run.reach}
    )
    return updated, tuple(ledger.receipts)


# ---------------------------------------------------------------------------
# 事件内战斗（M8 票 12 / spec §4、裁定 Q3/Q17）
# ---------------------------------------------------------------------------


def _start_event_battle(
    *,
    ledger: "_Ledger",
    event_id: Id | None,
    option: int | None,
    effect: StartBattleEffect,
    remaining: Sequence[EventEffect],
    layer: Layer,
    node: Node,
    room: Room,
    library: ScriptLibrary,
    draw_index: int = 0,
) -> SettleResult:
    """``start_battle``：把**同一个节点**推进成"事件里的战斗"中间态（节点不结算）。

    中间态 = 那场战斗的 :class:`BattleSpec`（种子 / header / 各轮候选全在这一步物化）+ 续跑点
    （事件房 / 战斗房 / 事件与选项下标 / 还没执行的那半截效果）。它仍落在 ``pending.spec`` 上、
    ``pending.node_id`` 不变：事件 → 战斗 → 事件收尾是同一个节点的三拍。

    物化用**本次结算已经落定的账本**（前置效果可能改了铜钱 / 士气 / 背包 / 兵，编译要读到
    它们）；编译只发生在"进入节点"那一步（票 04 §2），故物化时临时把 ``pending`` 摘掉。
    战斗房不在网格上，"这场仗发生在哪里"就是**事件节点**：大节曲线按它的列取、``battle_seed``
    与敌人按它的进度键抽（同一件事在不同节点各抽各的）。

    ``draw_index``：这一场不是本节点的第一次抽取（前面已经三选一过）时，奖励轮次从这里往后接
    （它的第一轮走 ``script.reward:<节点>:<draw_index>``，ADR-044）。
    """
    battle_room = lookup.room_of(library, effect.battle)
    staged = ledger.run.model_copy(update=_pending_fields(ledger))
    inner = materialise_spec(
        run=staged.model_copy(update={"pending": None}),
        library=library,
        layer=layer,
        node=node,
        room=battle_room,
        value_table=ledger.value_table,
        reward_offset=draw_index,
    )
    assert isinstance(inner, BattleSpec), "kind == battle 的房间物化出来的是 BattleSpec"
    inner = inner.model_copy(
        update={
            "node_room": room.id,
            "battle": battle_room.id,
            "event_id": event_id,
            "option": option,
            "remaining": tuple(remaining),
        }
    )
    run = staged.model_copy(
        update={
            # 本路径**不消耗**可达性覆盖（见 RunState.model_copy 的纪律与 _open_convert 的
            # 同一条读法），同一选项若还写了 open_reach，那份覆盖要活到战斗之后；而写
            # ``pending`` 的那次落盘会清 reach，故这里必须显式再写一次。
            "reach": ledger.reach,
            "pending": Pending(node_id=progress_key(layer.id, node.id), spec=inner),
        }
    )
    ledger.events.append(BattleStarted(battle=battle_room.id, option=option))
    return SettleResult(events=tuple(ledger.events), run=run, outcome="continue")


def _start_pick(
    *,
    ledger: "_Ledger",
    event_id: Id | None,
    option: int | None,
    effect: PickSkillEffect,
    remaining: Sequence[EventEffect],
    layer: Layer,
    node: Node,
    room: Room,
    library: ScriptLibrary,
    draw_index: int = 0,
) -> SettleResult:
    """``pick_skill``：把**同一个节点**推进成一次 X 选一（节点不结算）。

    中间态 = :class:`PickSpec`：候选在**这一步**从 ``script.reward:<节点>:<draw_index>`` 抽定
    （与战斗奖励同一条子流、同一套 ``clean_pool`` / ``draw_candidates``），张数 =
    ``effect.count``（票 33 的「X 选一」；1 张也走同一条路），连同续跑点（事件房 / 事件与选项
    下标 / 还没执行的那半截效果）写回**同一个** ``pending.node_id``。

    候选池读**本次结算已经落定的账本**（前置效果可能刚给了技能 / 改了背包）：X 选一不该把
    玩家刚在同一选项里拿到的技能再抽出来一次。给了 ``effect.pool`` ⇒ 从**具名技能池**里
    抽（池内重复 = 权重，再减已拥有、按 ``effect.rarity`` 过滤）；不给 ⇒ 旧票的学习池，
    **同样按 ``effect.rarity`` 过滤**（ADR-044：稀有度与候选来源是两件独立的事）。
    写 ``pending`` 时显式带 ``reach``——与 ``_start_event_battle`` / ``_open_convert``
    同一条读法（进节点的清空纪律不适用于同一节点的后续拍）。
    """
    key = progress_key(layer.id, node.id)
    staged = ledger.run.model_copy(update=_pending_fields(ledger))
    if effect.pool is None:
        pool = rewards.rarity_pool(
            rewards.clean_pool(staged, ledger.value_table),
            value_table=ledger.value_table,
            rarity=effect.rarity,
        )
        weights = None
    else:
        skill_pool = lookup.skill_pool_of(library, effect.pool)
        pool, weights = rewards.named_pool_candidates(
            skill_pool,
            run=staged,
            value_table=ledger.value_table,
            rarity=effect.rarity,
        )
    rounds = rewards.draw_candidates(
        sizes=(effect.count,),
        pool=pool,
        value_table=ledger.value_table,
        seed=ledger.run.seed,
        node_key=key,
        weights=weights,
        index_offset=draw_index,
    )
    candidates = rounds[0] if rounds else ()
    inner = PickSpec(
        kind="pick",
        node_room=room.id,
        candidates=candidates,
        round=draw_index,
        event_id=event_id,
        option=option,
        remaining=tuple(remaining),
    )
    run = ledger.run.model_copy(
        update={
            **_pending_fields(ledger),
            "pending": Pending(node_id=key, spec=inner),
        }
    )
    return SettleResult(events=tuple(ledger.events), run=run, outcome="continue")


def _resume_event_after_battle(
    *,
    ledger: "_Ledger",
    spec: BattleSpec,
    script: Script,
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
) -> SettleResult:
    """事件内战斗**胜利** ⇒ 回事件续跑：跑剩余效果，再按事件房的 ``on_clear`` 完成节点。

    失败那条路（:func:`_settle_defeat`）不经过这里：选项后续效果**丢弃**（裁定 Q3/Q17）。

    ``draw_index`` 接在本场奖励轮次之后（``reward_offset + len(rewards)``）：同一节点的每一抽
    各占一个下标，后面若还有 ``pick_skill``，它的抽签不会和本场奖励共用字节（ADR-044）。
    """
    assert spec.node_room is not None, "走到续跑 ⇒ 续跑点已经由 _start_event_battle 填满"
    return _advance_event(
        ledger=ledger,
        effects=spec.remaining,
        node_room=spec.node_room,
        event_id=spec.event_id,
        option=spec.option,
        script=script,
        layer=layer,
        node=node,
        library=library,
        draw_index=spec.reward_offset + len(spec.rewards),
    )


# ---------------------------------------------------------------------------
# 技能三选一（M8 票 30；用户 2026-12-01 裁定「打开三选一，玩家挑一条」）
# ---------------------------------------------------------------------------


def _settle_pick(
    *,
    ledger: "_Ledger",
    spec: PickSpec,
    order: SettleOrder,
    script: Script,
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
) -> SettleResult:
    """X 选一结算：恰好挑一条 → 进背包（满包 / 已拥有折价）→ 续跑选项剩余效果 → 收尾。

    它是"事件 → X 选一"的第二拍：``pending`` 还是同一个节点，走完才落 ``completed`` /
    房间 ``on_clear`` / 大节进度——与"直接结算那个事件"的收尾完全同一条路（:func:`_advance_event`
    → :func:`_finish`）。

    候选来自战斗奖励那张卡的**同一份入料**（``candidates`` + 目录行），结算也用同一条
    ``Ledger.pick``：折空池 / 重复持有 / 满包折稀有度价三档因此与战斗奖励逐字一致。
    ``picks`` 必须**恰好一条且不能为空**（"挑一条"，不是可放弃——``count == 1`` 也一样）；
    池空（一张候选都没有）是抽签的兜底，由 ``Ledger.pick`` 折 :data:`EMPTY_POOL_COINS`，
    此时不必带选择。

    续跑时 ``draw_index = spec.round + 1``：同一个选项后面若还有 ``pick_skill`` / 事件内战斗，
    它们从下一个下标起抽（每一抽各占一个下标，ADR-044）。
    """
    _reject_foreign_fields(order, picks=True)
    # 事件那一拍若写了 open_reach，那份覆盖仍属于"这一步"：三选一与事件是同一个节点，
    # 进节点时的清空纪律不适用，故把它接过来（否则 _finish 会钉一条空覆盖把它顶掉）。
    ledger.reach = ledger.run.reach
    picks = tuple(order.picks)
    if not spec.candidates:
        stray = [pick for pick in picks if pick is not None]
        if stray:
            raise ScriptError(
                rule_id="script.settle.pick_not_offered",
                loc=f"picks[{len(picks)}]",
                reason=f"这一轮没有候选，却收到了 {stray}：池空只能按规则折铜钱",
            )
        ledger.pick(index=spec.round, candidates=(), choice=None)
    else:
        if len(picks) != 1:
            raise ScriptError(
                rule_id="script.settle.pick_count",
                loc=f"picks[{len(picks)}]",
                reason=(
                    f"三选一要**恰好挑一条**技能，收到 {len(picks)} 条"
                    "（与战斗奖励不同：这里不能放弃、也不能多选）"
                ),
            )
        choice = picks[0]
        if choice is None:
            raise ScriptError(
                rule_id="script.settle.pick_required",
                loc="picks[0]",
                reason="三选一必须挑一条：空选择不是合法指令（要放弃请走战斗奖励那张卡）",
            )
        ledger.pick(index=spec.round, candidates=spec.candidates, choice=choice)
    return _advance_event(
        ledger=ledger,
        effects=spec.remaining,
        node_room=spec.node_room,
        event_id=spec.event_id,
        option=spec.option,
        script=script,
        layer=layer,
        node=node,
        library=library,
        draw_index=spec.round + 1,
    )


# ---------------------------------------------------------------------------
# 转化台（M8 票 06 / ADR-036）
# ---------------------------------------------------------------------------


def _settle_convert(
    *,
    ledger: "_Ledger",
    spec: ConvertSpec,
    order: SettleOrder,
    script: Script,
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
) -> SettleResult:
    """转化台结算（spec §6）：校验三条投入 → 拿走 → 判定 → 产物或铜钱 → 续跑 / 节点走完。

    它是"事件 → 转化"的一拍：``pending`` 还是同一个节点，走完才落 ``completed`` / 房间
    ``on_clear`` / 大节推进——与"直接结算那个事件"的收尾完全同一条路（:func:`_advance_event`
    → :func:`_finish`）。选项在 ``open_convert`` 之后还写了效果时，这一台走完**接着跑**它们
    （ADR-044），而不是把尾巴丢掉。

    ``order.abandon`` = 开了台之后不想换（M8 票 36）：**不**校验三条、不拿任何技能、不发
    :class:`SkillsConverted`，走同一条续跑路。"放弃"与"投完三条"的收尾因此逐字段同形
    （节点状态 / 覆盖 / 大节推进 / 死路终局），不是第二条收尾路——那会造出一个永远"没走完"
    的节点。与 ``picks`` 同时给时按放弃算（``picks`` 忽略，见 :class:`SettleOrder.abandon`）。
    """
    _reject_foreign_fields(order, picks=True)
    # 事件那一拍若写了 open_reach，那份覆盖仍属于"这一步"：转化台与事件是同一个节点，
    # 进节点时的清空纪律不适用，故把它接过来（否则 _finish 会钉一条空覆盖把它顶掉）。
    # 放弃这一拍同样要接（它也要 _finish，两边的覆盖行为必须一样）。
    ledger.reach = ledger.run.reach
    if not order.abandon:
        picks = _convert_picks(ledger=ledger, spec=spec, order=order)
        ledger.convert(picks=picks, node_key=progress_key(layer.id, node.id))
    return _advance_event(
        ledger=ledger,
        effects=spec.remaining,
        node_room=spec.node_room,
        event_id=spec.event_id,
        option=spec.option,
        script=script,
        layer=layer,
        node=node,
        library=library,
        draw_index=spec.draw_next,
    )


def _convert_picks(
    *, ledger: "_Ledger", spec: ConvertSpec, order: SettleOrder
) -> tuple[Id, ...]:
    """取这一拍要投入的三条，并逐条校验（spec §6）：3 条 / 都在背包里 / 不重复 / 有势力。

    ``SettleOrder.picks`` 非空 ⇒ 它就是这一拍的显式指令（玩家按下的确认）；空 ⇒ 读
    ``pending.spec.picks``（界面此前暂存的那三条，续档后不必重选）。两条通道走**同一份**
    校验，不各写一份判据。

    判红**发生在拿走任何一条之前**：结算是一次落，校验不过时背包与 ``pending`` 一格不动。
    """
    picks = tuple(order.picks) if order.picks else tuple(spec.picks)
    if len(picks) != CONVERT_PICK_COUNT:
        raise ScriptError(
            rule_id="script.settle.convert_pick_count",
            loc=f"picks[{len(picks)}]",
            reason=(
                f"转化台要投入恰好 {CONVERT_PICK_COUNT} 条技能，收到 {len(picks)} 条："
                "3 条换 1 条（ADR-036）"
            ),
        )
    duplicated = sorted({pick for pick in picks if picks.count(pick) > 1})
    if duplicated:
        raise ScriptError(
            rule_id="script.settle.convert_duplicate_pick",
            loc=",".join(duplicated),
            reason=(
                f"同一条技能不能投入两次：{duplicated}——三条投入是三条**不同**的技能"
            ),
        )
    held = ledger.held()
    for pick in picks:
        if pick not in held:
            raise ScriptError(
                rule_id="script.settle.convert_pick_not_held",
                loc=pick,
                reason=(
                    f"{pick!r} 不在背包里：转化台只能投入自己持有的技能（当前持有 "
                    f"{len(held)} 条）"
                ),
            )
    for pick in picks:
        if rewards.skill_kingdom(pick) is None:
            raise ScriptError(
                rule_id="script.settle.convert_pick_without_kingdom",
                loc=pick,
                reason=(
                    f"{pick!r} 没有拥有者武将、也就没有势力（NPC / 装备 / 遗物技能）："
                    "转化按势力判定，这类技能不可投入（ADR-036 第 1 条）"
                ),
            )
    return picks


# ---------------------------------------------------------------------------
# 商店
# ---------------------------------------------------------------------------


def _settle_shop(
    *,
    ledger: "_Ledger",
    spec: ShopSpec,
    order: SettleOrder,
    script: Script,
    layer: Layer,
    node: Node,
    room: Room,
    library: ScriptLibrary,
) -> SettleResult:
    _reject_foreign_fields(order, purchases=True)
    bought: list[Id] = []
    for item in order.purchases:
        if item in bought:
            raise ScriptError(
                rule_id="script.settle.duplicate_purchase",
                loc=item,
                reason=f"同一件东西只买一次：{item!r} 已经在这一次的购买清单里",
            )
        if item in spec.stock.skills:
            ledger.buy_skill(item)
        elif item in spec.stock.relics:
            ledger.buy_relic(item)
        else:
            raise ScriptError(
                rule_id="script.settle.not_in_stock",
                loc=item,
                reason=f"{item!r} 不在这个商店的库存里（库存进档、售完不补货，票 03 §1）",
            )
        bought.append(item)
    return _finish(
        ledger=ledger,
        script=script,
        layer=layer,
        node=node,
        room=room,
        library=library,
    )


def buy_shop_item(
    *, run: RunState, value_table: SkillValueTable, item: Id
) -> ShopBuyResult:
    """商店里**单件即时购买**（剧本商店票 01；用户 2026-12-03 裁定"点一下立刻买"）。

    与 :func:`_settle_shop` 共用同一本账与同一条判据（:meth:`_Ledger.buy_skill` /
    :meth:`_Ledger.buy_relic`：价 / 已拥有 / 满包 / 满栏 / 钱不够都在那里判），差别只在收尾：
    这里**不调** :func:`_finish`——节点仍是 ``pending``，玩家可以接着挑下一件，
    「收摊离开」才走 :func:`settle_node`（``purchases`` 空）完成节点。

    写回只动铜钱 / 背包 / 遗物三本账：``pending`` / ``node_status`` / ``reach`` / ``flags`` /
    ``morale`` 原样保留（本库的 ``RunState.model_copy`` 只在写 ``pending`` 时清 ``reach``，
    这里不写它 ⇒ 覆盖不会被误清）。

    :raises ScriptError: 没有 pending / 不是商店 / 不在库存 / 已拥有 / 满包 / 满栏 / 钱不够。
    """
    if run.pending is None:
        raise ScriptError(
            rule_id="script.settle.no_pending",
            loc=run.script_id,
            reason="没有待结算的节点：购买只发生在进入商店之后（票 04 §2 的 S_enter）",
        )
    spec = run.pending.spec
    if isinstance(spec, UnknownSpec):
        # 问号房揭晓出商店：按**揭晓出来的那个 spec** 买（与 settle_node 同一条解包）。
        spec = spec.revealed.spec
    if not isinstance(spec, ShopSpec):
        raise ScriptError(
            rule_id="script.shop.not_a_shop",
            loc=spec.kind,
            reason=(
                f"这个节点是 {spec.kind!r}，不是商店：单件购买只属于商店"
                "（其余房间走各自的结算）"
            ),
        )
    if item not in spec.stock.skills and item not in spec.stock.relics:
        raise ScriptError(
            rule_id="script.settle.not_in_stock",
            loc=item,
            reason=f"{item!r} 不在这个商店的库存里（库存进档、售完不补货，票 03 §1）",
        )
    ledger = _Ledger(run=run, value_table=value_table)
    if item in spec.stock.skills:
        ledger.buy_skill(item)
    else:
        ledger.buy_relic(item)
    updated = run.model_copy(
        update={
            "coins": ledger.coins,
            "backpack": Backpack(
                slots=tuple(ledger.slots),
                equipped_slots=run.backpack.equipped_slots,
            ),
            "relics": tuple(ledger.relics),
        }
    )
    return ShopBuyResult(events=tuple(ledger.events), run=updated)


# ---------------------------------------------------------------------------
# 完成节点：状态 / 标签 / 大节推进 / 通关
# ---------------------------------------------------------------------------


def _pending_fields(ledger: "_Ledger") -> dict[str, Any]:
    """账本里**已经落定**的那几本账（节点没走完时也要落，M8 票 06 的转化台用它）。

    含 ``reach`` 的"搬运"：事件 ``open_reach`` 写的覆盖、或收尾钉的位置，只要已经落定就必须
    跟着这一拍进存档——否则"半路停在转化台 / 事件内战斗"的那几条路径会被
    ``RunState.model_copy`` 的"写 ``pending`` 即清 ``reach``"纪律静默清掉。三处
    ``model_copy(update=...)`` 因此只叠 ``_pending_fields(ledger)``，不再各写一次
    ``"reach": ledger.reach``。

    不含 ``node_status`` 之外的节点完成事实：节点完成 / 大节推进是 :func:`_finish` 的收尾
    动作，而"半路停在转化台"只要把副作用（铜钱 / 士气 / 背包 / 遗物 / 标签 / 关节点 /
    覆盖）写回存档，节点本身仍然是"在飞"。
    """
    return {
        "flags": tuple(ledger.flags),
        "coins": ledger.coins,
        "morale": ledger.morale,
        "morale_cap": ledger.morale_cap,
        "backpack": Backpack(
            slots=tuple(ledger.slots),
            equipped_slots=ledger.run.backpack.equipped_slots,
        ),
        "relics": tuple(ledger.relics),
        "node_status": ledger.status,
        "reach": ledger.reach,
    }


def _open_convert(
    *,
    ledger: "_Ledger",
    layer: Layer,
    node: Node,
    room: Room,
    event_id: Id | None,
    option: int | None = None,
    remaining: Sequence[EventEffect] = (),
    draw_index: int = 0,
) -> SettleResult:
    """``open_convert``：把**同一个节点**的 ``pending.spec`` 换成 :class:`ConvertSpec`。

    节点**不**结算（状态 / 房间标签 / 大节推进都还不到时候）：转化台是节点内推进的一拍，
    它的结果（产物或铜钱）由下一次 :func:`settle_node` 落。选项里其余副作用先写回存档，
    免得多读一次事件就把那些账丢掉。

    ``remaining`` / ``draw_index``：转化台**不是**选项的终点——它后面若还写了效果，走完这一台
    再从那里接着跑（ADR-044）；``draw_index`` 是续跑段下一次抽取的 ``script.reward:<节点>``
    下标（转化台自己不抽奖励子流，原样传下去）。

    ``node_room`` 记**这次事件结算实际用的那个房间**（问号房揭晓出的事件房也算，与
    ``_settle_event`` 的 ``room`` 同源，不是 ``node.room``）：转化台走完时按它落房间的
    ``on_clear``，问号房的标签因此与"直接结算那个事件"完全一致。

    ``event_id`` 记**打开这一台的那条事件**（M8 票 27）：``spec`` 换成这份之后事件 id 就
    认不出来了，而界面「取消」回看（以及刷新 / 续档之后的回看）要靠它。
    """
    key = progress_key(layer.id, node.id)
    run = ledger.run.model_copy(
        update={
            **_pending_fields(ledger),
            "pending": Pending(
                node_id=key,
                spec=ConvertSpec(
                    kind="convert",
                    node_room=room.id,
                    event_id=event_id,
                    option=option,
                    remaining=tuple(remaining),
                    draw_next=draw_index,
                ),
            ),
        }
    )
    return SettleResult(events=tuple(ledger.events), run=run, outcome="continue")


def _apply_room_effects(
    *,
    ledger: "_Ledger",
    effects: Sequence[EventEffect],
    layer: Layer,
    node: Node,
    library: ScriptLibrary,
    slot: str,
) -> None:
    """跑房间的**完成时 / 失败时**奖惩（ADR-042；script-batch-2 票 02 §B）。

    与事件选项走**同一个** :func:`_apply_event_effects`（一颗效果的执行口径只此一份）。
    房间奖惩是"无条件纯效果"：``start_battle`` / ``pick_skill`` / ``open_convert`` 这三种
    "节点内推进"的下一拍在房间这一层没有续跑点（中间态只记在 ``pending.spec`` 上），
    载荷里写了就 fail-closed——加载器的效果语义门不拦类别，故由执行口拒。

    事件选项**可以**串多拍（ADR-044），房间这一层不变：``_finish`` / ``_settle_defeat`` 的
    收尾已经在节点走完那一刻，没有"下一拍"可续。
    """
    if not effects:
        return
    beat_at = _apply_event_effects(
        ledger=ledger, effects=effects, layer=layer, node=node, library=library
    )
    if beat_at is not None:
        raise ScriptError(
            rule_id="script.settle.room_effect_not_applyable",
            loc=f"{progress_key(layer.id, node.id)}/rooms/{slot}",
            reason=(
                "房间奖惩只收无条件纯效果：start_battle / pick_skill / open_convert 是"
                "'节点内推进'的下一拍，房间这一层没有续跑点可用"
            ),
        )


def _finish(
    *,
    ledger: "_Ledger",
    script: Script,
    layer: Layer,
    node: Node,
    room: Room,
    library: ScriptLibrary,
) -> SettleResult:
    """把"这个节点走完了"一次落：``node_status`` / 房间效果 / 覆盖 / 大节推进 / 死路终局。"""
    key = progress_key(layer.id, node.id)
    ledger.status[key] = NodeStatus.COMPLETED
    _apply_room_effects(
        ledger=ledger,
        effects=room.on_clear,
        layer=layer,
        node=node,
        library=library,
        slot="on_clear",
    )
    following = next_layer_index(
        script, layer_index=ledger.run.layer_index, node_status=ledger.status
    )
    advanced = following is not None and following != ledger.run.layer_index
    # 大节推进之后旧的覆盖属于上一节（列号对不上），清掉；否则钉成本节点的位置：
    # 事件自己写的覆盖原样保留（nodes 非空），没写的钉一条空覆盖（nodes = () ⇒ 按边算）。
    if advanced:
        ledger.reach = None
    elif ledger.reach is None:
        ledger.reach = position_override(layer=layer, node=node)
    run = ledger.run.model_copy(
        update={
            **_pending_fields(ledger),
            "pending": None,
            "layer_index": ledger.run.layer_index if following is None else following,
        }
    )
    if following is None:
        ledger.events.append(RunEnded(reason="cleared"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="cleared")
    if not advanced and not _has_next(ledger=ledger, layer=layer, node=node):
        ledger.events.append(RunEnded(reason="no_path"))
        return SettleResult(events=tuple(ledger.events), run=None, outcome="failed")
    return SettleResult(events=tuple(ledger.events), run=run, outcome="continue")


def _has_next(*, ledger: "_Ledger", layer: Layer, node: Node) -> bool:
    """这一步之后还有没有可到达节点（M8 票 04 / Q21）：空集 ⇒ 结算层判 ``no_path``。

    与 :func:`sgs.script.board.available_next` 读同一套判据（覆盖优先、再按边 + 标签 +
    已结算过滤），只是这里**不抛错**——"没有路"是终局原因，不是错误。
    """
    return bool(
        next_candidates(
            layer,
            node.id,
            flags=tuple(ledger.flags),
            node_status=ledger.status,
            reach=ledger.reach,
        )
    )


# ---------------------------------------------------------------------------
# 内部：指令形状 / 账本
# ---------------------------------------------------------------------------


def _reject_foreign_fields(
    order: SettleOrder,
    *,
    picks: bool = False,
    option: bool = False,
    purchases: bool = False,
    troop: bool = False,
) -> None:
    """拒掉"这种房间没有这个字段"的输入：结算指令与房间类型必须对得上。"""
    wrong = [
        name
        for name, given, allowed in (
            ("picks", bool(order.picks), picks),
            ("option", order.option is not None, option),
            ("purchases", bool(order.purchases), purchases),
            ("troop_seat_alive", order.troop_seat_alive is not None, troop),
        )
        if given and not allowed
    ]
    if wrong:
        raise ScriptError(
            rule_id="script.settle.unexpected_choice",
            loc=",".join(wrong),
            reason=f"这个节点的结算不接受 {wrong}（房间类型决定结算指令的形状）",
        )


class _Ledger:
    """结算过程中的可变账本：铜钱 / 背包格 / 遗物 / 标签 / 事件序列。

    结算结束才用 :meth:`RunState.model_copy` 落回不可变状态——中间态不外泄，
    于是"结算到一半"这个概念只活在这一个对象里。
    """

    def __init__(
        self,
        *,
        run: RunState,
        value_table: SkillValueTable,
        entering: bool = False,
        name_of: Callable[[str], str] | None = None,
    ) -> None:
        """``entering=True`` = 这一本账是**进节点时的标签求值**用的（M8 票 34）。

        与结算那一本的两处差别都来自"进入节点不是终局、也不该进不去"：士气夹在
        ``[min(1, cap), cap]``（不能由标签把整轮打死），花费扣光为止（不能因为付不起就
        进不了这一格）。结算那一路（``entering=False``）的边界一字不动。

        ``name_of``（可选）：``id → 中文显示名``，只给**回执**用（:meth:`_name`）。名字的唯一
        来源在接入层（武将表 + ``descriptions.json``），引擎不持有它；不传 ⇒ 回执原样印 id。
        """
        self.run = run
        self.value_table = value_table
        self.entering = entering
        self.name_of = name_of
        self.slots: list[str | None] = list(run.backpack.slots)
        self.coins = run.coins
        self.morale = run.morale
        self.morale_cap = run.morale_cap
        self.relics: list[str] = list(run.relics)
        self.flags: list[str] = list(run.flags)
        self.status: dict[str, NodeStatus] = dict(run.node_status)
        # 这次结算**自己**写出的覆盖 / 位置（None = 还没有）。不从 run.reach 起手：进节点时
        # 上一份覆盖已被消耗（RunState.model_copy 的落盘纪律），故结算时唯一合法的写入方是
        # 这个节点的事件效果（open_reach）或结算收尾的位置钉（board.position_override）。
        self.reach: ReachOverride | None = None
        self.events: list[Any] = []
        self.receipts: list[str] = []
        """可读的"这一步兑现了什么"（M8 票 34 的 ``tag_events.applied``）。

        与 ``events`` 平行、按同一发生顺序追加：事件是给结算弹窗的**数据**，回执是给标签栏的
        **摘要**（含"实际"数：扣款扣光、士气夹取后的真实变化）。结算不读它。
        """

    def _name(self, ident: str) -> str:
        """回执里的一个 id：有取名函数就换中文名，没有就原样印（旧行为）。"""
        if self.name_of is None:
            return ident
        return self.name_of(ident)

    # -- 基本读写 ---------------------------------------------------------

    def held(self) -> tuple[str, ...]:
        return tuple(slot for slot in self.slots if slot is not None)

    def owns(self, skill_id: str) -> bool:
        return skill_id in self.held()

    def free_slot(self) -> int | None:
        for index, slot in enumerate(self.slots):
            if slot is None:
                return index
        return None

    def price_of(self, skill_id: str) -> int:
        return RARITY_PRICES[skill_value(self.value_table, skill_id).rarity]

    def coins_gained(self, amount: int, reason: CoinReason) -> None:
        if amount == 0:
            return
        self.coins += amount
        self.events.append(CoinsGained(amount=amount, reason=reason))
        self.receipts.append(f"铜钱 +{amount}")

    def spend(self, amount: int) -> None:
        if self.entering:
            # 进节点时的标签扣款**扣光为止**：付不起不该把"进这一格"变成一条错误
            # （那一格会永远进不去）。结算里的事件花费仍然严格拒（既有口径不变）。
            amount = min(amount, self.coins)
        if amount == 0:
            return
        if amount > self.coins:
            raise ScriptError(
                rule_id="script.settle.not_enough_coins",
                loc=f"coins={self.coins}",
                reason=f"铜钱不够：要花 {amount}，身上只有 {self.coins}",
            )
        self.coins -= amount
        self.events.append(CoinsLost(amount=amount))
        self.receipts.append(f"铜钱 -{amount}")

    # -- 士气 -------------------------------------------------------------

    def _morale_floor(self) -> int:
        """士气下界：结算 = 0（0 即终局）；进节点的标签求值 = **1**（进入不是终局转换）。

        上限为 0 的极端档（``morale_max`` 降到底）取 ``min(1, cap)``，否则会造出一份
        ``morale > morale_cap`` 的非法状态。
        """
        return min(1, self.morale_cap) if self.entering else 0

    def morale_changed(self, delta: int, reason: MoraleReason) -> None:
        """士气变动（M8 票 02）：夹到 ``[floor, morale_cap]``，**实际**变化为 0 就不落事件。

        ``amount`` 报的是实际变化量（士气 1 再 -2 ⇒ ``amount == -1``，不是 -2）：
        界面显示"士气 -1"才对得上顶栏的 0/4，审计也不必再从旧值倒推。``floor`` 通常是 0；
        标签求值那一路是 1（见 :meth:`_morale_floor`）。
        """
        target = max(self._morale_floor(), min(self.morale_cap, self.morale + delta))
        amount = target - self.morale
        if amount == 0:
            return
        self.morale = target
        self.events.append(MoraleChanged(amount=amount, reason=reason))
        self.receipts.append(f"士气 {amount:+d}")

    def morale_max_changed(self, delta: int) -> None:
        """事件 ``morale_max{delta}``（M8 票 02 / Q19/20）。

        **上限**先夹到 ``>= 0``；``delta > 0`` 时当前值**同步 +delta**，再夹到新上限；
        ``delta < 0`` 时当前值只往下夹（不跟着减，避免"降上限顺手再扣一次"）。
        只有当前值真的变了才落 :class:`MoraleChanged`（``reason="event"``）——上限本身
        由 :class:`RunState.morale_cap` 承载，不另发事件。
        """
        before = self.morale
        cap_before = self.morale_cap
        self.morale_cap = max(0, self.morale_cap + delta)
        target = self.morale + delta if delta > 0 else self.morale
        self.morale = max(self._morale_floor(), min(self.morale_cap, target))
        amount = self.morale - before
        if amount:
            self.events.append(MoraleChanged(amount=amount, reason="event"))
            self.receipts.append(f"士气 {amount:+d}")
        # 上限本身没有结算事件（它由 ``RunState.morale_cap`` 承载）；回执报**实际**变化量
        # （夹到 ``>= 0`` 之后的那个数），无变化就不落——与士气同一姿态。
        if self.morale_cap != cap_before:
            self.receipts.append(f"士气上限 {self.morale_cap - cap_before:+d}")

    # -- 兵数量（M8 票 30 / spec §7） --------------------------------------

    def troop_changed(self, delta: int) -> None:
        """事件 ``troop_count{delta}``：``count + delta`` 夹到 ``0..TROOP_COUNT_CAP``。

        与 :meth:`morale_changed` 同姿态：只有**实际**变化才落 :class:`TroopChanged`
        （已经在 3 再加 1、没有兵再扣 1 都没有这条事件）。两种边界：

        - 没有兵时加兵 ⇒ 用 :class:`Troop` 的初始属性（``hp_max=1, start_hand=2, armor=0,
          skills=()``）新建；没有兵时扣兵 ⇒ 没有可扣的，保持 ``None``；
        - 到 0 ⇒ ``troop = None``（不保留一条 ``count == 0`` 的死兵，与
          :meth:`RunState.after_battle` 同一口径）。

        ``amount`` 报的是**实际**变化量：1 个兵被 ``-3`` 打到 0 只报 ``-1``。
        """
        troop = self.run.troop
        if troop is None:
            if delta <= 0:
                return
            target = min(delta, TROOP_COUNT_CAP)
            self.run = self.run.model_copy(update={"troop": Troop(count=target)})
            self.events.append(TroopChanged(amount=target))
            self.receipts.append(f"兵 +{target}")
            return
        target = max(0, min(TROOP_COUNT_CAP, troop.count + delta))
        amount = target - troop.count
        if amount == 0:
            return
        updated = (
            None
            if target == 0
            else troop.model_copy(update={"count": target})
        )
        self.run = self.run.model_copy(update={"troop": updated})
        self.events.append(TroopChanged(amount=amount))
        self.receipts.append(f"兵 {amount:+d}")

    # -- 事件改路（M8 票 04 / ADR-034） -----------------------------------

    def open_reach(self, scope: str, *, layer: Layer, node: Node) -> None:
        """事件 ``open_reach{scope}``：写一条**一次性**覆盖（``all`` / ``random_one``）。

        ``random_one`` 的那一次抽取走 ``script.event:<节点>`` 子流（票面 §3 明说），在**结算时**
        抽定并进存档：它落在 ``run.reach.nodes`` 里，续档读的是这份已抽定的结果、不会再抽一次
        （结算只发生一次）。后写取代前写（Q35）：直接覆盖 ``self.reach``。
        """
        key = progress_key(layer.id, node.id)
        column = node.col + 1
        if column >= layer.grid.cols:
            raise ScriptError(
                rule_id="script.settle.open_reach_without_next_column",
                loc=key,
                reason=(
                    f"节点 {node.id!r} 在最后一列（col == {node.col}）："
                    "没有'下一列'可以打开（事件自身的 columns 应把这类事件挡在倒数两列之外）"
                ),
            )
        pool = tuple(
            target.id
            for target in sorted(
                (target for target in layer.nodes if target.col == column),
                key=lambda target: (target.col, target.row, target.id),
            )
        )
        picked = (
            pool
            if scope == "all"
            else uniform_sample(
                pool=pool, count=1, source=event_stream(self.run.seed, key)
            )
        )
        self.reach = ReachOverride(col=column, nodes=picked, source=key)
        self.receipts.append(
            f"开放可达 {'全部' if scope == 'all' else self._name(picked[0])}"
        )

    def close_node(self, node_id: str, *, layer: Layer, node: Node) -> None:
        """事件 ``close_node{node}``：把**同一大节内、列号更大**的节点标成 ``closed``。

        列号不够大 ⇒ 判红（Q39；事件是库级实体，列号只能在使用它的大节里判）。已完成节点也
        判红：把它改回 ``closed`` 等于凭空抹掉一条已走完的进度。
        """
        target = lookup.node_of(layer, node_id)
        key = progress_key(layer.id, target.id)
        if target.col <= node.col:
            raise ScriptError(
                rule_id="script.settle.close_node_not_forward",
                loc=key,
                reason=(
                    f"close_node 只许指向同一大节内列号更大的节点：目标 {target.id!r} 在 "
                    f"col {target.col}，事件节点 {node.id!r} 在 col {node.col}"
                ),
            )
        if self.status.get(key) is NodeStatus.COMPLETED:
            raise ScriptError(
                rule_id="script.settle.close_node_completed",
                loc=key,
                reason=f"节点 {target.id!r} 已经结算完成：关掉它等于抹掉一条已走完的进度",
            )
        self.status[key] = NodeStatus.CLOSED
        self.receipts.append(f"关闭节点 {self._name(target.id)}")

    def apply_random_tag(
        self,
        effect: RandomTagEffect,
        *,
        library: ScriptLibrary,
        node_key: str,
    ) -> None:
        """事件效果 / 标签效果 ``random_tag``（M8 票 34）：随机授予或失去 ``count`` 个标签。

        候选 = 库里 ``tag_rules[].tag`` 按**规则顺序**排列：
        ``grant`` 取当前没有的、``remove`` 取当前持有且有规则的。抽签走
        ``script.tag:<节点>``（:func:`sgs.script.rng.tag_stream`），无放回；库里不够
        ``count`` 个就有几个给几个（与 ``pick_skill`` 池子不够同姿态），一个都没有 ⇒ 什么都不做
        ——"奖了一个空"不判红也不折铜钱（标签不是商品）。
        """
        rule_tags = [rule.tag for rule in library.tag_rules]
        pool = [
            tag
            for tag in rule_tags
            if (tag not in self.flags if effect.mode == "grant" else tag in self.flags)
        ]
        picked = uniform_sample(
            pool=pool, count=effect.count, source=tag_stream(self.run.seed, node_key)
        )
        if not picked:
            return
        if effect.mode == "grant":
            self.set_flags(picked)
        else:
            self.remove_flags(picked)

    def set_flags(self, flags: Sequence[str]) -> None:
        fresh = [flag for flag in flags if flag not in self.flags]
        if not fresh:
            return
        self.flags.extend(fresh)
        self.events.append(FlagsSet(flags=tuple(fresh)))
        self.receipts.append(f"获得标签 {'、'.join(fresh)}")

    def remove_flags(self, flags: Sequence[Id]) -> tuple[Id, ...]:
        """去掉若干标签（M8 票 34 的 ``random_tag{remove}`` 与之共用同一处判据）。

        标签**没有**对应的结算事件（``FlagsSet`` 只有"设"）：结算事件的封闭集是结算弹窗的
        显示契约，删标签的可见回执落在 ``run.tags`` 与下一份载荷上。这里只记账 + 落一条
        可读摘要，供进节点时的 ``tag_events`` 读。
        """
        removed = tuple(flag for flag in flags if flag in self.flags)
        if not removed:
            return ()
        self.flags = [flag for flag in self.flags if flag not in removed]
        self.receipts.append(f"失去标签 {'、'.join(removed)}")
        return removed

    # -- 兵法槽（ADR-041）------------------------------------------------

    def open_bagua_slots(self, count: int) -> tuple[int, ...]:
        """开辟 ``count`` 个兵法槽：从背包右下角（索引 :data:`BAGUA_SLOT_START`）往左上占。

        占位只看**槽位**，不看格子里有没有技能（兵法槽是格子的标记，不是内容）；跳过
        出战槽与已有的兵法槽。槽位不够 ⇒ 可读拒绝（数据写得比背包大，不静默丢弃）。
        """
        occupied = set(self.run.bagua_slots)
        equipped = set(self.run.backpack.equipped_slots)
        order = range(BAGUA_SLOT_START, -1, BAGUA_SLOT_DIRECTION)
        opened: list[int] = []
        for _ in range(count):
            slot = next(
                (
                    index
                    for index in order
                    if index not in occupied and index not in equipped
                ),
                None,
            )
            if slot is None:
                raise ScriptError(
                    rule_id="script.settle.no_bagua_slot",
                    loc="bagua_slots",
                    reason=(
                        f"只剩 {len(occupied)} 个可用格：要开辟 {count} 个兵法槽装不下"
                        "（出战槽 4 格不参与，兵法槽从右下角往左上长）"
                    ),
                )
            occupied.add(slot)
            opened.append(slot)
        self.run = self.run.model_copy(
            update={"bagua_slots": tuple(sorted(occupied))}
        )
        self.receipts.append(
            f"开辟兵法槽 {len(opened)} 个（第 {opened[0] + 1} 格起）"
            if opened
            else "兵法槽 +0"
        )
        return tuple(opened)

    def _open_relic_bagua_slots(self, relic_id: str) -> None:
        """遗物获得时兑现它开辟的兵法槽（``relics.RELIC_BAGUA_SLOTS``；孙子兵法 = 1 个）。

        "兵获得兵法槽技能"是**规则**（ADR-041），这里只落"遗物把格子标记成兵法槽"那一半；
        槽位是背包属性，兵阵亡到 ``troop = None`` 之后照样保留。
        """
        count = RELIC_BAGUA_SLOTS.get(relic_id, 0)
        if count:
            self.open_bagua_slots(count)

    # -- 奖励落袋 ---------------------------------------------------------

    def drop_equipped(self) -> None:
        """Boss 第一步：把出战槽里的技能从 run 里**彻底删掉**（池里仍在）。"""
        for index in self.run.backpack.equipped_slots:
            self.slots[index] = None

    def pick(self, *, index: int, candidates: Sequence[Id], choice: Id | None) -> None:
        """一次 `k 选 1`：池空折 3、可放弃、重复持有 / 满包折该技能的稀有度价。"""
        if not candidates:
            self.coins += rewards.EMPTY_POOL_COINS
            self.events.append(
                PickOffered(
                    round=index, candidates=(), chosen=None, coins=rewards.EMPTY_POOL_COINS
                )
            )
            return
        if choice is None:
            self.events.append(PickOffered(round=index, candidates=tuple(candidates), chosen=None))
            return
        if choice not in candidates:
            raise ScriptError(
                rule_id="script.settle.pick_not_offered",
                loc=f"round={index}",
                reason=f"第 {index} 轮没有 {choice!r} 这张候选：可选的只有 {list(candidates)}",
            )
        coins = self._hand_over_skill(choice)
        self.events.append(
            PickOffered(round=index, candidates=tuple(candidates), chosen=choice, coins=coins)
        )

    def offer_boss_relic(self, relic: Id | None) -> None:
        """Boss 第三步：那 1 件遗物（无货 ⇒ 折 10 铜钱）。

        遗物本身由 :class:`RelicOffered` 这一条事件表达，**不**再另发
        :class:`RelicsGained`（同 :class:`PickOffered` 带 ``chosen`` 的口径）：否则同一件
        遗物在事件序列里出现两次，顺序断言会变成"数两条"。
        """
        if relic is None:
            self.coins += RELIC_PRICE
            self.events.append(RelicOffered(relic=None, coins=RELIC_PRICE))
            return
        self.relics.append(relic)
        self._open_relic_bagua_slots(relic)
        self.events.append(RelicOffered(relic=relic))

    def offer_skill(self, skill_id: str) -> None:
        """事件给的技能：进包（`SkillsGained`）；重复持有 / 满包 ⇒ 折稀有度价（票 02 §3）。"""
        coins = self._hand_over_skill(skill_id)
        if coins:
            self.events.append(CoinsGained(amount=coins, reason="convert"))
            self.receipts.append(f"铜钱 +{coins}")
            return
        self.events.append(SkillsGained(skills=(skill_id,)))
        self.receipts.append(f"获得技能 {self._name(skill_id)}")

    def take_skill(self, skill_id: str) -> None:
        """把一条技能从背包里拿走（按格子顺序取第一处）。

        前置：结算侧已经核过它在包里（:func:`_convert_picks`），故这里不判空——判空写两遍会
        让"哪一处才是真判据"变成第二份真相。
        """
        self.slots[self.slots.index(skill_id)] = None

    def convert(self, *, picks: Sequence[Id], node_key: str) -> SkillsConverted:
        """转化台（M8 票 06 / ADR-036）：拿走三条 → 判定并抽产物或折铜钱 → 落一条事件。

        判定与抽取全在 :mod:`sgs.script.rewards`（纯函数，读同一张价值表）；这里只做账：

        - 三条投入从背包里消失（``take_skill``）；
        - 产物走既有的 ``_hand_over_skill``：装得下就进第一个空格、已拥有 / 满包就折稀有度价
          （spec §6.6「不另立规则」）；
        - 铜钱支直接进 ``self.coins``，**不**另发 :class:`CoinsGained`（同
          :class:`PickOffered.coins` 的口径）。

        ``owned`` 传的是**拿走之前**的背包：三条投书本就在里面，故它们不会成为候选——转化台
        不该把玩家刚交上去的那条原样还给他。因子 / 产物都抽定之后不再重算。
        """
        owned = self.held()
        for pick in picks:
            self.take_skill(pick)
        target = rewards.convert_target(
            picks=picks,
            owned=owned,
            value_table=self.value_table,
            seed=self.run.seed,
            node_key=node_key,
        )
        if target is None:
            amount = rewards.convert_coins(
                picks=picks,
                value_table=self.value_table,
                seed=self.run.seed,
                node_key=node_key,
            )
            self.coins += amount
            event = SkillsConverted(taken=tuple(picks), got=None, amount=amount)
        else:
            event = SkillsConverted(
                taken=tuple(picks),
                got=target,
                amount=self._hand_over_skill(target),
            )
        self.events.append(event)
        return event

    def offer_relic(self, relic_id: Id | None, *, node_key: str) -> None:
        """事件给的遗物（票 33）：``relic_id`` 写了 = 指定，``None`` = 随机抽一件。

        - **随机**从「已启用且尚未拥有」里均匀抽（``script.relic:<节点>`` 新子流，工厂住
          :func:`sgs.script.rng.relic_stream`）；一件都抽不出来 ⇒ 走**既有**折价：
          :data:`RELIC_PRICE` 铜钱 + 一条 ``RelicOffered(relic=None)``（与 Boss 那件遗物同一条
          兜底，不新造"无货"的第四种结算事件）；
        - 抽到 / 指定之后仍按既有口径落袋：重复持有或遗物栏已满（:data:`MAX_RELICS`）⇒
          **丢弃**、不折铜钱（票 02 §4）。"折铜钱"只属于"一件都抽不出来"，不是"装不下"。
        """
        if relic_id is None:
            relic_id = rewards.draw_random_relic(
                owned=self.relics,
                value_table=self.value_table,
                # 这一本账的"随机遗物"属于谁：结算 = ``script.relic:<节点>``（票 33）；
                # 进节点时的标签求值 = ``script.tag:<节点>``（票 34，见 _Ledger.entering）。
                source=(
                    tag_stream(self.run.seed, node_key)
                    if self.entering
                    else relic_stream(self.run.seed, node_key)
                ),
            )
            if relic_id is None:
                self.coins += RELIC_PRICE
                self.events.append(RelicOffered(relic=None, coins=RELIC_PRICE))
                self.receipts.append(f"遗物无货，折 {RELIC_PRICE} 铜钱")
                return
        if relic_id in self.relics or len(self.relics) >= MAX_RELICS:
            return
        self.relics.append(relic_id)
        self._open_relic_bagua_slots(relic_id)
        self.events.append(RelicsGained(relics=(relic_id,)))
        self.receipts.append(f"获得遗物 {self._name(relic_id)}")

    def buy_skill(self, skill_id: str) -> None:
        if self.owns(skill_id):
            raise ScriptError(
                rule_id="script.settle.already_owned",
                loc=skill_id,
                reason=f"{skill_id!r} 已经在背包里：商店不卖已拥有（票 02 §3）",
            )
        if self.free_slot() is None:
            raise ScriptError(
                rule_id="script.settle.backpack_full",
                loc=skill_id,
                reason="背包 24 格全满：满包时商店技能置灰（票 02 §5 的护栏）",
            )
        self.spend(self.price_of(skill_id))
        self._append_skill(skill_id)
        self.events.append(SkillsGained(skills=(skill_id,)))

    def buy_relic(self, relic_id: str) -> None:
        if relic_id in self.relics:
            raise ScriptError(
                rule_id="script.settle.already_owned",
                loc=relic_id,
                reason=f"{relic_id!r} 已经在遗物栏里：商店不卖已拥有",
            )
        if len(self.relics) >= MAX_RELICS:
            raise ScriptError(
                rule_id="script.settle.relic_slots_full",
                loc=relic_id,
                reason=f"遗物栏上限 {MAX_RELICS} 件：装不下了（票 02 §6）",
            )
        self.spend(RELIC_PRICE)
        self.relics.append(relic_id)
        self._open_relic_bagua_slots(relic_id)
        self.events.append(RelicsGained(relics=(relic_id,)))

    # -- 内部 -------------------------------------------------------------

    def _hand_over_skill(self, skill_id: str) -> int:
        """收下一条技能：装得下就进背包，装不下就折成它的稀有度价、返回折到的铜钱。"""
        if self.owns(skill_id) or self.free_slot() is None:
            coins = self.price_of(skill_id)
            self.coins += coins
            return coins
        self._append_skill(skill_id)
        return 0

    def _append_skill(self, skill_id: str) -> None:
        index = self.free_slot()
        assert index is not None, "只有确认过空格才走到这里"
        assert len(self.slots) == BACKPACK_SLOTS
        self.slots[index] = skill_id

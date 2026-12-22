"""变化事件（delta）的载荷类型：一次状态变化的纯事实（票 06 §2 / §3）。

``delta_type`` 是记录流 schema 的一部分，后补会动事件版本，所以即使 M1 的骨架期只用得到
``card_move`` 也先建位。现有 25 种（M5 时 11 种）：M1 的八种（``card_move`` / ``hp_change`` /
``chained_change`` / ``wine_change`` / ``card_reveal`` / ``deck_shuffle`` /
``identity_deal`` / ``identity_reveal``）之后，``chained_change``（M5-03 横置）、
``wine_change``（M5-04 酒）与 ``card_reveal``（M5-06 火攻亮牌）都是就地追加；M6 票 04 再
追加技能三态的 ``skill_gain`` / ``skill_lose`` / ``skill_suppress``（技能获得 / 失去 /
失效），M6 票 11 追加 ``turn_change``（额外回合 / 轮次变化），M6 票 20 追加标签增删的
``tag_add`` / ``tag_remove``（spec §投影与记录流），W7 追加 ``armor_change``（护甲值：
第二条体力轴，``before`` / ``after``），shan-shenzhaoyun 票 01 追加 ``card_event``（一次
使用 / 打出的完整事实：产物 / 来源 / 技能归属，记录流 schema 随之升 4），票 02 追加
``show``（手牌 / 牌堆顶的**展示**统一成一条：``seat`` / ``cards`` / ``from_zone``；
``card_reveal`` / ``deck_reveal`` 自此**只读旧录像**、新代码不再 emit）。记录层
（``engine``）在这些模型上**继承**出带 ``seq`` / ``frame_id`` / ``depth`` 的记录子类，
从而 JSON 是平铺的。

bingshi-shi-lusu 票 04 追加 ``hand_swap``（**交换手牌**：两名角色的手牌同时离开、同时
到达的**一次**操作；载荷只有座位与张数，见 :class:`HandSwapDelta`）。它是"一次交换事件"
的公开事实，**不**替代任何 ``card_move``——交换内部的四步不落 ``card_move``。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, model_serializer

from sgs.data import CardTagType, Identity

from .models import (
    CardRef,
    MoveReason,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
    ZoneRefField,
    _FrozenModel,
)

__all__ = [
    "ArmorChangeDelta",
    "CardEventDelta",
    "CardMoveDelta",
    "CardRevealDelta",
    "CardsCreatedDelta",
    "ChainedChangeDelta",
    "ChargePointDelta",
    "DeckRevealDelta",
    "FlippedChangeDelta",
    "HandSwapDelta",
    "MarkerChangeDelta",
    "DeckShuffleDelta",
    "Delta",
    "HpChangeDelta",
    "HpMaxChangeDelta",
    "IdentityDealDelta",
    "IdentityRevealDelta",
    "PindianDelta",
    "SkillGainDelta",
    "SkillLoseDelta",
    "SkillLevelChangeDelta",
    "SkillSuppressDelta",
    "ShowEventDelta",
    "TagAddDelta",
    "TagRemoveDelta",
    "TurnChangeDelta",
    "WineChangeDelta",
]


class CardMoveDelta(_FrozenModel):
    """一批实体牌从**一个**来源区域移动到目标区域（一次操作一条）。

    ``from_zone`` / ``to_zone`` 是**区域坐标**（区种类 + 座位）：一次弃置两张不同来源的牌
    是两条 delta，故每条只有一个来源坐标。``owner`` 是**归属**——"本次移动算谁的"
    （判定牌 = 被判定者、弃置 / 使用 = 弃置者 / 使用者、摸牌 = 摸牌者、装备置入 = 持有者）；
    只有"无角色主体"的移动（如终局收尾）为 ``None``。归属 ≠ 区域坐标：判定区里的牌
    坐标带座位，但牌本身仍不为任何角色所拥有（规则 11.6）。

    ``to_top``（票 02 的落点）：这批牌进入目标区域时是**成为牌堆顶**（``True``）还是接在
    目标区尾部（缺省 ``False``）。只有进牌堆的移动才有落点——别的区没有"顶"这个位置，
    故 ``move_card`` 对其它目标区直接 ``ValueError``。有了它，"置于牌堆顶"是一次**跨区
    移动**（不是"先进牌堆尾、再同区重排"），挂起劈不开两步，记录流也自描述：重建器读
    这一条 delta 就能落到堆顶，不必再从"上一条 ``SelectOption(deck_top)``"猜。

    **缺省值不进序列化**（与 ``protocol.SelectionSpec.max_per_suit`` /
    ``StepPool.max`` 同一姿态）：``record_json`` 是唯一 canonical 序列化器、不做默认值
    过滤，若每条 ``card_move`` 都多一个 ``"to_top":false``，70 条录像的"录制 == 重放"
    会全线字节变化。故这里挂一个只在 ``True`` 时写字面段的 wrap serializer：旧文件
    （没有该字段）解析回 ``False``、再 dump 仍是同一串字节。
    """

    delta_type: Literal["card_move"] = "card_move"
    cards: tuple[CardRef, ...]
    from_zone: ZoneRefField
    to_zone: ZoneRefField
    reason: MoveReason
    owner: int | None = None
    """本次移动的归属角色；"无角色主体"时为 ``None``。"""
    to_top: bool = False
    """落点：``True`` = 成为牌堆新顶（元组顺序即自顶向下）；缺省 ``False`` = 接在区尾。"""

    @model_serializer(mode="wrap")
    def _serialize(self, handler: Any) -> Any:
        data = handler(self)
        if not data.get("to_top"):
            data.pop("to_top", None)
        return data


class SourceRef(_FrozenModel):
    """这次使用 / 打出的一张**来源实体牌**：哪张牌、从哪个区出手、归哪条转化技。

    ``from_zone`` 是**搬牌之前**的坐标：来源牌随后由使用结算搬进处理区、再进弃牌堆，
    事后 ``locate()`` 只会得到"已经搬走了"（或直接抛"不在任何区域"）。故这一格只能在
    两个入口（``Engine.start_use`` / ``Engine.play_card``）里逐张定格，delta 自身就是它
    的唯一事实。

    ``skill_id`` = 把这张牌转成产物的**那条转化技**（单源归属 = 事件级同一格）；真牌 /
    纯虚拟没有来源，自然也不在这里出现。多来源的逐张归属依赖 shan-shenzhaoyun 票 05，
    本类先按"事件级归属"填（同一条技能）。
    """

    card: CardRef
    from_zone: ZoneRefField
    skill_id: str | None


class CardEventDelta(_FrozenModel):
    """一次**使用 / 打出**的完整事实（shan-shenzhaoyun 票 01；spec §1 D1 / §2.1）。

    这是"这次使用是什么"的**唯一事实**：产物 ↔ 来源 ↔ 技能 ↔ 使用还是打出，此前散在
    ``card_move`` / 帧 / 引擎缓冲三处，回放页（``replay.load_run``）不跑引擎，缓冲那一半
    永远看不到。落进记录流之后，读者只读这一条就够。

    - ``mode`` **由入口决定**，不从 ``CardRef`` 或候选构造子推：``start_use`` = ``USE``、
      ``play_card`` = ``PLAY``。同一个产物在【万箭齐发】的转化闪里是打出、在杀 / 借刀 /
      无懈里是使用（spec D10），按牌面推会推错。
    - ``product`` = 入口收到的那个 ``CardRef``（"当成什么牌"）；虚拟牌不落任何区域，它的
      牌面事实也只在这条 delta 里（``card_id < 0`` 是虚拟判据）。
    - ``sources`` **在搬牌之前定格**（见 :class:`SourceRef`）：真牌 = 自身一张；单源转化
      = 那张来源实体牌；纯虚拟 = 空元组。牌序 = 产物 ``virtual_sources`` 的牌序。
    - ``skill_id`` = ``conversion_skill_ids`` 的**单元素**结果（真牌 / 纯虚拟 = ``None``）；
      多源（2 张）的归属依赖票 05，本票按同一条规则记，不另立分支。

    **不带表现字段**（spec §1 D8 / 既有"表现字段不进记录流"纪律）：没有文案、没有
    ``hold_ms``、没有动画参数——那些由接入层按规范现算。

    **公开事实**：使用 / 打出时来源牌面已经公开（离手 / 离区即明示），故载荷按
    ``PUBLIC`` 下发。**已知边界**：若将来有来源在**未公开**状态就被使用（蛊惑类未验明
    牌的实体来源），要在这里按查看者收口——那一天的收口点住
    ``sgs.state.projection._DELTA_PAYLOAD_RULES`` 的 ``card_event`` 一条（本票只留注释，
    不预造一条今天没人走的裁剪路径）。
    """

    delta_type: Literal["card_event"] = "card_event"
    seat: int
    mode: Literal["USE", "PLAY"]
    product: CardRef
    sources: tuple[SourceRef, ...]
    skill_id: str | None


class HandSwapDelta(_FrozenModel):
    """两名角色的手牌**一次原子交换**（bingshi-shi-lusu 票 04；引擎原语
    :meth:`~sgs.engine.Engine.exchange_hands`）。

    交换的内部仍是四步搬运（a 手牌 → 处理区、b 手牌 → 处理区、a 的手牌 → b 的手牌、
    b 的手牌 → a 的手牌），并按**两段各自同时**登记成两条操作：扣置段（双方同时失去，
    此刻双方手牌都空）与获得段（双方同时获得）各派发一次 ``MOVE_AFTER``——【连营】一类
    「失去牌后」的触发因此能在扣置段结算（用户 2026-12-12 的口径）。四步都
    **不落 ``card_move``**（票面 §1：交换不亮出任何牌面），这条 delta 是那次交换在记录流
    里**唯一**的事实。

    **只有计数，没有牌 id / 牌面 / 花色 / 点数**——这是"不泄露"的机械保证（票面 §3.3）：
    类型上就没有放 ``cards`` 的地方，任何读者都不可能从这一条里读到交换了哪几张牌。
    公开的是"谁和谁换了、各几张"：``a_lost`` = a 失去的张数 = b 获得的张数；``a_gained``
    = a 获得的张数 = b 失去的张数（``b_lost`` / ``b_gained`` 是同一份事实的另一侧）。
    两侧都空手牌 ⇒ 四个计数全 0，照落一条（「交换了但都没牌」是合法事件）。

    与 :class:`CardMoveDelta` 并列而不是复用它：一次移动只有**一个**方向与一个来源区，
    而交换是"两边同时、双向"；硬塞进 ``card_move`` 就会在载荷里带上牌 id（正是本票要
    消掉的泄露面），也会让前端把一次交换画成四条飞行。
    """

    delta_type: Literal["hand_swap"] = "hand_swap"
    a: int
    b: int
    a_lost: int
    """a 失去的张数（= b 获得的张数）。"""
    a_gained: int
    """a 获得的张数（= b 失去的张数）。"""
    b_lost: int
    b_gained: int


class HpChangeDelta(_FrozenModel):
    """体力被写成某个值（``apply_hp`` 是唯一改体力的口）。"""

    delta_type: Literal["hp_change"] = "hp_change"
    seat: int
    before: int
    after: int
    amount: int


class ArmorChangeDelta(_FrozenModel):
    """一个座位的**护甲值**被写成某个值（yijiang-2014-round2 票 07 / W7）。

    写入口唯一 = :func:`~sgs.effects.apply_armor`（经 :meth:`Engine.apply_armor_change`）。
    护甲是**第二条体力轴**：照 :class:`HpChangeDelta` 的姿态记 ``before`` / ``after``，
    且**与它分轴**——被护甲吸收的那部分伤害不进 ``hp_change``（否则体力会记成负值、回放
    与投影都对不上），伤害值本身仍是全额（``DAMAGE`` 帧的 ``amount`` 一字不改）。

    同一次伤害事件的两条 delta 同属那条 ``LIFE_DECREASE`` 帧，**护甲在前、体力在后**：
    回放（``tools/sgs_web/static/replay.js``）/ live view（``session.js``）逐条重建即可。
    护甲全吸收时这一帧**只有** ``armor_change``（没有 ``hp_change``）——挂
    ``LIFE_DECREASE_AFTER`` 的技能因此"时机照发、delta 可能没有"。

    **公开事实**（与 ``hp_change`` 同档）：护甲值画在座位卡的血条上。
    """

    delta_type: Literal["armor_change"] = "armor_change"
    seat: int
    before: int
    after: int


class ChargePointDelta(_FrozenModel):
    """一个座位的**蓄力点**被写成某个值（zhugejin-sp-mou 票 00）。

    蓄力点是**座位级计点池**（不是标记、不是牌）：初值 = 该座位存活蓄力技的 ``x`` 之和，
    上限 = ``y`` 之和（每次现算，**不存**）。写入口唯一 =
    :meth:`~sgs.engine.game.Engine.gain_charge` / :meth:`~sgs.engine.game.Engine.spend_charge`，
    两者都走 ``min(points, cap)`` 的同一条夹取判据。

    照 :class:`ArmorChangeDelta` 的姿态记 ``before`` / ``after``（绝对值），**公开事实**
    （座位卡上画「蓄力点：X/Y」）：不进记录流的询问视图（``PlayerPublic.charge_points`` 是
    ``exclude``），网页载荷由 ``sgs_web.display`` 的座位组件补下；变化本身经本 delta 进
    记录流，回放 / live view 逐条重建即可。
    """

    delta_type: Literal["charge_point"] = "charge_point"
    seat: int
    before: int
    after: int


class HpMaxChangeDelta(_FrozenModel):
    """一个座位的**体力上限**被写成某个值（M6 票 06 的觉醒技"减 1 点体力上限"）。

    与 :class:`HpChangeDelta` 并列而不是复用它：体力上限与当前体力是**两个独立事实**
    （§四 4.15 的四种数值变化事件各自建模），合并会让"减上限但体力不变"（【潜心】）
    与"上限与体力同时下调"（【勤学】在满体力时）无法区分。减上限同时须调整体力值的那
    一档由调用方另发一条 ``hp_change``（规则：减上限前体力值等于上限 ⇒ 同步调整），
    故记录流里两条 delta 并存就是完整事实。

    **公开事实**：体力上限在投影（``PlayerPublic.hp_max``）里本来就可见，故载荷原样下发，
    不进不泄露的裁剪面（与 ``hp_change`` 同档）。
    """

    delta_type: Literal["hp_max_change"] = "hp_max_change"
    seat: int
    before: int
    after: int
    amount: int


class ChainedChangeDelta(_FrozenModel):
    """一个座位的**横置**状态被写成某个值（M5-03 / 决策 D5）。

    写入口唯一：``Engine.set_chained``。铁索连环的 toggle 与属性伤害的"结算后立即重置"
    都经它发这条 delta——重置因此发生在**同一伤害事件内**（记录流里与那条
    ``hp_change`` 同帧），不另开事件帧，也不产生第二个时机。
    """

    delta_type: Literal["chained_change"] = "chained_change"
    seat: int
    chained: bool


class FlippedChangeDelta(_FrozenModel):
    """一个座位的**翻面**状态被写成某个值（本票的翻面机制）。

    写入口唯一：``Engine.set_flipped``。两处调用：技能效果把它翻到背面（【据守】），
    回合环在"回合开始前"把它翻回正面（规则集 13.2 的固定流程）。与 ``chained_change``
    同形（只记**新值**：``flipped``），因为它同样是"座位状态 + 网页座位卡读投影"。
    """

    delta_type: Literal["flipped_change"] = "flipped_change"
    seat: int
    flipped: bool


class MarkerChangeDelta(_FrozenModel):
    """一个座位身上的**标记**数量被写成某个值（票 06；用户 Q6）。

    唯一写入口 ``Engine.add_marker`` / ``Engine.remove_marker``；`count` 是**绝对值**
    （0 = 该标记已移除）。实例身份 = `(目标座位, name, source_seat, source_skill_id)`；
    同名同来源合并、异来源分列；标记是公开信息（显示在目标武将牌上），但**不进记录流**的
    投影面（``PlayerPublic.markers`` 为 ``exclude``），变化经这条 delta 下发。
    """

    delta_type: Literal["marker_change"] = "marker_change"
    seat: int
    name: str
    source_seat: int
    source_skill_id: str
    count: int


class WineChangeDelta(_FrozenModel):
    """一个座位的【酒】加伤状态被写成某个值（M5-04 / 决策 D5）。

    写入口唯一：``Engine.set_wine_active``。出牌阶段使用【酒】把它写成 ``True``；兑现给
    下一张【杀】的使用、以及回合末清理都经它写成 ``False``。与 ``chained_change`` 同形
    （只记**新值**：``active``），因为它同样是"回合内的临时状态 + 网页座位卡读投影"。

    加伤只在本回合有效，故它不会跨回合出现在记录流里；标准 108 无【酒】，故标准基准
    一条都不会出现这条 delta。
    """

    delta_type: Literal["wine_change"] = "wine_change"
    seat: int
    active: bool
    """``active`` 只记**这一次写入之后还有没有待兑现的酒**；**口数不进记录流**
    （jie-lin-batch 票 02：喝一口就一条记录，回放按同一条动作流重算 ``Player.wine_stacks``
    ⇒ 既有金录像逐字节不变）。"""


class CardRevealDelta(_FrozenModel):
    """一张**手牌**成为公开事实（M5-06 的【火攻】亮牌 / 决策 D10）。

    **只读旧录像**（shan-shenzhaoyun 票 02；spec D2）：新代码不再 emit 它，手牌展示统一落
    :class:`ShowEventDelta`（``from_zone = hand@持有者``）。保留类型只为判别联合能读回旧档。

    只揭示、不移动：亮出的牌仍留在原区（火攻亮出的手牌留在手里，不离开手牌区）。
    因此它**不是** ``card_move``——不进牌守恒的搬运记账，只回答"哪张牌此刻被公开了"。
    ``seat`` = 亮出者（手牌持有者），``card`` = 被公开的那一张。

    **不持久**：不写任何"已知"状态（手牌区不留标记），记录流里的这一条就是全部公开
    事实；未亮出的手牌一张都不在这里出现。标准 108 无【火攻】，故 47 条金录像一条都
    不会出现这条 delta。
    """

    delta_type: Literal["card_reveal"] = "card_reveal"
    seat: int
    card: CardRef


class DeckRevealDelta(_FrozenModel):
    """牌堆顶的若干张牌成为**公开事实**（bingshi-jie-lu-yusheng 票 02；势陆郁生【润微】）。

    **只读旧录像**（shan-shenzhaoyun 票 02；spec D2）：新代码不再 emit 它，牌堆顶展示统一落
    :class:`ShowEventDelta`（``from_zone = deck``）。保留类型只为判别联合能读回旧档。

    只揭示、**不移动、不动牌序**：展示的牌仍留在牌堆顶，``cards`` 按牌堆顶序。
    因此它**不是** ``card_move``——不进牌守恒的搬运记账，只回答"哪几张此刻被公开了"。
    ``seat`` = **展示者**（牌堆没有持有者，故不是"手牌持有者"；舞台按"从牌堆顶展示"画
    来源、日志写「座位 N 展示牌堆顶 …」）。

    **不持久**：不写任何"已知"状态（牌堆不留标记），记录流里的这一条就是全部公开事实。
    与 :class:`CardRevealDelta` 分开的理由：后者是"一张**手牌**"成为公开事实，舞台 / 日志
    的来源写死手牌；把牌堆顶塞进同一个类型会画成"从手牌亮出"。（票 02 起这一区分改由
    :class:`ShowEventDelta` 的 ``from_zone`` 承载。）
    """

    delta_type: Literal["deck_reveal"] = "deck_reveal"
    seat: int
    cards: tuple[CardRef, ...]


class ShowEventDelta(_FrozenModel):
    """一次**展示**：若干张牌在桌面上成为公开事实（shan-shenzhaoyun 票 02；spec §2.2 D2）。

    票 02 把此前分居两类的"公开揭示"统一成这一条：

    - ``Engine.reveal_card``（【火攻】亮牌 / 【义绝】/【攻心】/【御策】…）= 一张牌，
      ``from_zone`` = **调用那一刻**牌所在的区域（票 12 起：``hand`` / ``equip`` /
      ``judge`` 带座位，牌堆顶 / 处理区不带座位）；
    - ``Engine.reveal_cards``（"展示所有手牌"这类**一批**展示）= 该批里**每个区一条**，
      ``cards`` 带该区全部牌（hand + equip 的"展示自己所有牌"因此最多两条）；牌面没写
      "依次展示"的展示一次全给（用户 2026-12-10），逐张一条会让前端展示队列一张一张停；
    - ``Engine.reveal_deck_cards``（势陆郁生【润微】）= 牌堆顶 N 张，
      ``from_zone = deck``。

    **只揭示、不移动牌、不动牌序**：展示的牌仍留在原区，故它**不是** ``card_move``、不进
    牌守恒的搬运记账，只回答"哪几张此刻被公开了"。**亮出**（五谷 / 涉猎 / 判定牌 /
    蛊惑验明）仍是 ``card_move`` 到 ``processing``——两件事不混用（规则 §16.1 L1575–1588）。
    ``seat`` = 展示者（手牌 / 装备档 = 持有者；牌堆档 = 发起展示的座位）。

    **不持久**：不写任何"已知"状态 / 标签，记录流里的这一条就是全部公开事实。

    ``card_reveal`` / ``deck_reveal`` 两个旧类型保留在判别联合里**只为了读旧录像**：票 02
    起新代码不再 emit 它们（同一份公开事实不再有两条形状）。``from_zone`` 让读者按区
    分档（逐座位区带座位、共享区无座位），不必再靠 delta_type 分叉。
    """

    delta_type: Literal["show"] = "show"
    seat: int
    cards: tuple[CardRef, ...]
    from_zone: ZoneRefField


class PindianDelta(_FrozenModel):
    """一次**拼点**的揭晓（huo-taishici-xunyu 票 03）：拼点弹窗与结果展示的数据面。

    拼点不是使用 / 打出（规则第十二章 12.3 L1336），它的"结果"没有别的记录形态可承载：
    两条时机记录只给时点、``card_move`` 只给搬运。故这是**结果本身**的唯一公开事实：

    - ``initiator`` / ``targets`` / ``cards``：牌序 = 发起者的拼点牌在前，其余按 ``targets``
      序一一对应（1 位发起者 vs N 位被拼点者）；
    - ``won``：与 ``targets`` 对齐的布尔；**平点 = 双方都没赢**（规则 12.1 L1318–L1319 /
      12.4 L1345–L1353）⇒ 平点时 ``won`` 为假；
    - ``tied``：与 ``targets`` 对齐的**平点**位——``won`` 只有两态，平点与"输"都落
      ``won=False``；展示面要区分「都没赢」（用户 2026-11-04 的 R7 口径）就必须有这一位，
      否则前端只能拿两张牌的点数自己比一次（那会把规则的比较搬第二份到界面上）。缺省空
      元组 = 旧记录没有这个事实（按"没赢"画）；
    - ``title``：发动拼点的技能名（弹窗标题；服务端给，前端不拼）。
    - ``ranks``：与 ``cards`` 对齐的**生效点数**（tao-caocao 票 03）——"牌扣置入处理区后、
      亮出前"有技能可以调整点数（``RANK_COMPARE_PLACED`` + ``Engine.boost_pindian``），
      而牌面点数已经印在卡面上：不把生效点数给出来，弹窗就会出现"5 点输给 4 点"的错觉。
      服务端已经把规则 12.2 第 4 步的上下限（1..13）钳过；本字段只是**事实**，不参与判定。
      缺省空元组 = 旧记录没有这个事实（前端不画点数，也不猜）。

    **全场可见**（揭晓后牌面即公开事实）；揭晓前没有任何一条 delta 带这两张牌的面——
    扣置阶段它们**还留在各自手牌里**（本仓把"扣置"与"揭晓"合并在同一步做）。
    """

    delta_type: Literal["pindian"] = "pindian"
    title: str
    initiator: int
    targets: tuple[int, ...]
    cards: tuple[CardRef, ...]
    won: tuple[bool, ...]
    tied: tuple[bool, ...] = ()
    ranks: tuple[int | None, ...] = ()


class DeckShuffleDelta(_FrozenModel):
    """一次洗牌置换；``cards`` 是**洗后**自顶向下的牌堆顺序，不记洗前顺序。

    洗牌**无归属**（无角色主体）；区域引用与 ``card_move`` 同形，一并升为区域坐标。

    ``from_zone`` 区分两种洗牌（``cards`` 随之不同）：

    - ``None`` = **整副牌堆**的洗牌（开局初次洗牌，或技能发起的系统洗牌）。``cards`` 是洗后
      的整副牌堆；系统洗牌另把弃牌堆全部并入，弃牌堆因此清空；
    - ``discard`` = 摸牌途中牌堆不够时的自动重洗。``cards`` 只是洗后的**新并入段**（原牌堆
      前缀不动），由 ``draw_from_deck`` 返回。
    """

    delta_type: Literal["deck_shuffle"] = "deck_shuffle"
    cards: tuple[CardRef, ...]
    from_zone: ZoneRefField | None
    """整副牌堆洗牌为 ``None``；摸牌途中的自动重洗为 ``{"zone": "discard", "seat": null}``。"""

    to_zone: ZoneRefField


class CardsCreatedDelta(_FrozenModel):
    """一批**新实体牌**进入游戏（mo-caozhi 票 01 的【愁醴】注入）。

    牌堆模板不因某个武将改尺寸（47 条金录像的前提），故这四张是开局后**凭空出现**的：
    没有来源区域（``from_zone`` 恒空），只有牌面与落点区。它是**创建**事实、不是搬运事实，
    与 :class:`DeckShuffleDelta` 的 ``from_zone=None`` 同一档语义，但**不重排**既有牌序。

    可见性：牌面公开（牌名 / 花色 / 点数不是隐藏信息），**位置不公开**（落点区是牌堆，
    顺序不随本 delta 下发）。
    """

    delta_type: Literal["cards_created"] = "cards_created"
    cards: tuple[CardRef, ...]
    to_zone: ZoneRefField


class IdentityDealDelta(_FrozenModel):
    """一个座位被发到身份（票 13 §3）：逐座一条、落在发牌**之前**、不新增时机节点。

    身份不是牌：不进 ``cards``、不占牌守恒、与 :class:`MoveReason` 无关。
    """

    delta_type: Literal["identity_deal"] = "identity_deal"
    seat: int
    identity: Identity


class IdentityRevealDelta(_FrozenModel):
    """一个座位阵亡时亮明身份（票 25 / 决策回票 14 §5）：死亡结算内、检测之前逐座一条。

    与 :class:`IdentityDealDelta` 同形但语义不同——发放是开局**暗发**（逐座落在发牌前），
    亮明是阵亡**公开**（`DEATH_REVEAL_IDENTITY_BEFORE` 的时机 dispatch 之后）。身份不是牌：
    不进 ``cards``、不占牌守恒，与 :class:`MoveReason` 无关。
    """

    delta_type: Literal["identity_reveal"] = "identity_reveal"
    seat: int
    identity: Identity


class SkillGainDelta(_FrozenModel):
    """一个座位**获得**了一条技能实例（M6 票 04 的第四种来源）。

    技能不是牌：不进 ``cards``、不占牌守恒、与 :class:`MoveReason` 无关。``skill_id`` 是
    被授予的**技能定义 id**；来源种类恒为 ``GRANTED``（实例本身由载体解析按座位状态重建，
    故 delta 只记"谁获得了哪条"，不重复来源形状）。
    """

    delta_type: Literal["skill_gain"] = "skill_gain"
    seat: int
    skill_id: str


class SkillLoseDelta(_FrozenModel):
    """一个座位**失去**了一条技能（M6 票 04）：实例不再存在。

    与 :class:`SkillGainDelta` 同形；"失去 ≠ 失效"由两个 delta 类型分开表达
    （`GLOSSARY.md`：失效还在、失去是实例没了）。**两个写入口共用本类型**
    （shan-baozuoci 票 02 / 2026-12-19 裁定）：`Engine.lose_skill` 失去**整条技能**
    （清掉获得来的那一份 + 必要时给改不掉的载体写记号），`Engine.revoke_skill` 只失去
    "以此法获得的那一份"（左慈换化身）。两者之后都能再获得——"失去技能 ≠ 永久封禁
    技能名"。记录流不区分**作用范围**——那是写入口的语义，回放按同一条技能动作重跑即可
    重建。
    """

    delta_type: Literal["skill_lose"] = "skill_lose"
    seat: int
    skill_id: str


class SkillLevelChangeDelta(_FrozenModel):
    """一个座位的一条技能被**升降到某一级**（bingshi-shi-zhonghui 票 05；用户 Q15 = B）。

    写入口唯一 = :meth:`~sgs.engine.Engine.upgrade_skill` / ``downgrade_skill``（两者共用
    同一道 clamp）；``before`` / ``after`` 是**绝对值**，足够重建
    :attr:`~sgs.state.Player.skill_levels`（不需要另存 ``amount``）。``skill_id`` 是
    **全限定**技能 id（等级按座位 + 技能 id 存一份，武将牌实例 / 获得实例共用同一个键）。

    **公开事实**（同 ``skill_gain`` / ``skill_lose``）：技能在武将面或获得清单上明置，
    等级是技能条目上的只读字段（详情页画「N级」），故载荷原样下发、不进
    ``PlayerView`` / ``PlayerPublic``。只有真的升降时才落这一条——默认 1/1 的既有技能
    一条都不产生，47 条标准金录像逐字节不变。
    """

    delta_type: Literal["skill_level_change"] = "skill_level_change"
    seat: int
    skill_id: str
    before: int
    after: int


class SkillSuppressDelta(_FrozenModel):
    """一个座位的**失效**记录被加上 / 撤掉（M6 票 04）。

    ``skill_id`` = **施加失效的那条技能**（不是被挡住的技能）：失效率是座位级的，
    一条记录覆盖整个座位，逐技能展开会写出与规则无关的噪声。``suppressed=False`` 是
    作用域到期（回合末）那一条，使"可恢复"在记录流里可被看见。
    """

    delta_type: Literal["skill_suppress"] = "skill_suppress"
    seat: int
    skill_id: str
    suppressed: bool
    scope: SkillSuppressionScope = SkillSuppressionScope.TURN
    predicate: SkillSuppressionPredicate = SkillSuppressionPredicate.ALL_NON_LOCKED


class TagAddDelta(_FrozenModel):
    """一张**实体牌**被挂上一个标签（M6 票 20 补；spec §投影与记录流「标签增删」）。

    标签是牌上的**持久事实、与所在区域无关**（``CardTag``）：本 delta 只记"哪张牌被挂上
    哪个标签、来源实例是谁"，不移动牌、不占牌守恒（与 ``card_reveal`` 一样不是
    ``card_move``）。``tag_type`` 的**可见性**由登记表（``sgs.data.CARD_TAG_TYPES``）声明：
    ``HIDDEN`` 的下发面整条裁掉；``FACE_VISIBLE`` 只在网页载荷按牌面可见补 tags，
    记录流的**人类下发**仍不出现标签 delta（全知通道照旧；见 ``sgs_web.visibility.tag_visible``）。

    ``owner`` / ``skill_id`` = 来源实例的规范身份（与 ``CardTag`` 同形）；标签的生存期与
    清除触发也由登记表回答，故本 delta 不重复声明。
    """

    delta_type: Literal["tag_add"] = "tag_add"
    card: CardRef
    tag_type: CardTagType
    owner: int
    skill_id: str


class TagRemoveDelta(_FrozenModel):
    """一张**实体牌**的标签被清除（M6 票 20 补；spec §投影与记录流「标签增删」）。

    与 :class:`TagAddDelta` 同形：``card`` + ``tag_type`` + 来源实例。清除的三条触发都在
    记录流里落这一条——回合末（``TURN_END``）、随来源实例消失（失去 / 失效）、以及
    ``LEAVE_ZONE`` / ``USED_OR_PLAYED`` 这两个 M6 无载体的形状。**牌不动**：标签的增删
    不改变牌所在的区域，也不改变投影里公开的「手牌数」。
    """

    delta_type: Literal["tag_remove"] = "tag_remove"
    card: CardRef
    tag_type: CardTagType
    owner: int
    skill_id: str


class TurnChangeDelta(_FrozenModel):
    """一个**回合边界**的事实（M6 票 11；spec D13 / §回合与轮次）。

    "哪一回合"由既有的 ``TURN_START`` 时机回答；本 delta 只记**它读不出来的那两件事**：

    - ``extra=True``：``seat`` 的**额外回合**开始了（从待执行栈弹出并接管）。额外回合的
      ``TURN_START`` 与自然回合逐字相同，故没有这一条时"同一个座位连着两个回合"会被读成
      "进入了下一轮"（``table.js:roundNumber`` 的旧派生就是这一条）。
    - ``extra=False``：**轮次变化**——新一轮从 ``seat`` 的自然回合开始，``round`` 是新轮次。
      本轮起点座位中途阵亡时，自然指针越过它也算一圈（见 ``Engine._advance_turn``）。

    **只在有载体的对局里出现**：轮次只有「每轮限 X 次」的技能会读（M6 = 界吕蒙【博图】），
    没有读者时轮次不改变任何规则结果，故不落记录——标准 47 条金录像因此逐字节不变。

    公开事实（回合座位与轮次都在明面上），无需按可见性裁剪：载荷原样下发。
    """

    delta_type: Literal["turn_change"] = "turn_change"
    seat: int
    round: int
    extra: bool = False


Delta = Annotated[
    CardMoveDelta
    | CardEventDelta
    | HandSwapDelta
    | ArmorChangeDelta
    | ChargePointDelta
    | HpChangeDelta
    | HpMaxChangeDelta
    | ChainedChangeDelta
    | FlippedChangeDelta
    | MarkerChangeDelta
    | WineChangeDelta
    | CardRevealDelta
    | DeckRevealDelta
    | ShowEventDelta
    | PindianDelta
    | DeckShuffleDelta
    | IdentityDealDelta
    | IdentityRevealDelta
    | SkillGainDelta
    | SkillLoseDelta
    | SkillLevelChangeDelta
    | SkillSuppressDelta
    | TagAddDelta
    | TagRemoveDelta
    | TurnChangeDelta,
    Field(discriminator="delta_type"),
]

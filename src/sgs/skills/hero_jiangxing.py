r"""将星独具武将组2·星甘宁：【锦帆】①②③ 与【射却】（xing-ganning 票 03）。

牌面（用户素材 `/mnt/d/SGS_HEROS/将星独具武将组2/星甘宁/技能.txt` 逐字；OL 现行）：

    锦帆
      ①弃牌阶段开始时，你可以将任意张手牌置于你的武将牌上，称为“铃”
        （每种花色的“铃”至多各一张）。
      ②你可以将“铃”当做你的手牌使用或打出。
      ③当你的“铃”离开武将牌上时，你从牌堆中获得一张同花色的牌。

    射却
      其他角色的准备阶段，若其装备区里有牌，你可以对其使用一张【杀】（此【杀】无视防具）。

票面 = `.scratch/xing-ganning/issues/03-xing-ganning.md`（六行询问剧本已由用户 2026-12-07
签）；裁定 = `.scratch/xing-ganning/spec.md` §2 Q1A–Q7B。本模块**只写武将层**，三条落点：

| 段 | 形状 | 样板 |
|---|---|---|
| ① | 帧外时机钩子（``PHASE_DISCARD_START``）+ 单步选牌 → 置于武将牌上 | `hero.jie_luxun.qianxun` + `hero.sunquan.zhiheng` |
| ② | **无代码**：声明 ``hand_equivalent_zone=True``（框架 = 星甘宁票 01） | `src/sgs/skills/catalog.py:SkillDef.hand_equivalent_zone` |
| ③ | 钩子（``MOVE_AFTER``）+ 手写检索（``take_named_card_from_deck(suits=…)``，票 01b） | `hero.shen_zhugeliang.kuangfeng` 的强制段姿态 |
| 射却 | 钩子（``PHASE_PREPARE``）+ 一步 ``PickProvide``（"不看区域"）→ 对其使用【杀】+ 逐目标 ``Tag.ARMOR_IGNORED`` | `hero.jie_xushu.zhuhai` + `equip.green_dragon_blade` |

三段各自的边界（票面 G1–G11 / C5 / P1–P3）：

- **① 付不起不问**（G1）：手里没有合法牌（无手牌 / 四花色已占满 / 手牌花色全被占）
  ⇒ :func:`_jinfan_plan` 的 ``available=False``，连"是否发动"都不问；
- **① 同花色不可选**（C5）：**这一批**由 ``PickCards.max_per_suit=1`` 管，**已存在的**铃由
  ``exclude_cards`` 的可调用档收窄（两条合起来才等于"每种花色各一张"）；
- **③ 逐张**（Q3A）：一次搬 N 张 = N 次检索，每张按**它自己的**花色；
- **③ 有演出**（用户 2026-12-07 窗口① 第 3 条）：每真取到一张公告一次
  （``announce_skill`` ⇒ 接入层 ``skill_events`` ⇒ 前端墨字「锦帆」+ 语音），无该花色不出声；
  只 append 帧外缓冲，**不阻断 / 不延迟结算**、不改任何时长表；
- **③ 不幂等**（G7）：``take_named_card_from_deck`` 每调一次抽一次签、搬一张牌 ⇒ 帧私有
  ``jinfan_gained`` 先落再取，重入既不重取也不漏取；
- **③ 无该花色就不发生**（Q4A）：牌堆里没有该花色的牌 ⇒ ``None``（不洗牌、不取弃牌堆、
  不耗随机位、不判平局）；
- **③ 不包含失去技能 / 阵亡**（G11）：实例已不在 ⇒ 钩子不派发，模块里**不**写清区逻辑；
- **铃不是手牌**（Q1A / P3）：手牌数 / 上限 / 弃牌阶段 / 拆顺 / ``from_hand`` 全不含它
  ——本模块一个字都不碰手牌计数（``hand_equivalent_zone`` 只扩使用 / 打出的候选来源）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import (
    CarrierKind,
    check_count,
    check_targets,
)
from sgs.resolution import Tag, add_tag
from sgs.state import GameState, NamedCardRequest, Zone
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    ActivationPlan,
    Hook,
    SkillDef,
    hero_card_zone_key,
)
from .flow import FlowAnswers, PickCards, PickProvide, SkillFlow, provide_face
from .move_after import move_event, operation_steps

__all__ = [
    "JINFAN",
    "JINFAN_FLOW",
    "SHECUE",
    "SHECUE_FLOW",
    "jiangxing_activation_plans",
    "jiangxing_skill_definitions",
]

XING_GANNING = "xing_ganning"
"""星甘宁的武将 id（``heroes.jiangxing.json`` 的 ``id``）。"""

JINFAN = hero_skill_id(XING_GANNING, "jinfan")
"""【锦帆】的全限定技能 id（① 放置 + ② 手牌等价 + ③ 离开检索）。"""

SHECUE = hero_skill_id(XING_GANNING, "sheque")
"""【射却】的全限定技能 id。"""

_JINFAN_PLACED = "jinfan_placed"
"""帧私有：这一问选中的手牌已经置于武将牌上（搬牌内联挂起后续跑不重搬）。"""

_JINFAN_GAINED = "jinfan_gained"
"""帧私有：本次移动里**已经为哪几张牌检索过**（``take_named_card_from_deck`` 不幂等）。

按牌 id 记而不是按"第几张"记：一次搬两张不同花色的铃各自按自己的花色检索（Q3A），
重入时唯一要回答的是"这一张还要不要再调入口"。游标在**取牌之前**落（先例 = 骆统
【勤政】的 ``qinzheng:settled``）：取牌会内联派发「获得牌后」钩子并可能挂起，续跑读到
"已结算"就不会再抽一次签。
"""

_SHECUE_STARTED = "sheque_started"
"""帧私有：【射却】这一问已经发起过使用（重入不重复压 USE 帧）。"""


# ---------------------------------------------------------------------------
# 【锦帆】①：弃牌阶段开始时，将任意张手牌置于武将牌上，称为“铃”
# ---------------------------------------------------------------------------


def _jinfan_zone_cards(state: GameState, owner: int) -> tuple[int, ...]:
    """``owner`` 的【锦帆】放置区里的牌（区键 = ``owner:hero.xing_ganning.jinfan``）。"""
    return tuple(state.hero_zone(owner, hero_card_zone_key(owner, JINFAN)))


def _suits_already_in_zone(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """``exclude_cards`` 的可调用档：手牌里**花色已被铃占住**的那些牌 id。

    与 ``PickCards.max_per_suit=1`` 是两条互补的轴：后者管**这一批**（同一花色不能在
    这一批里出现两次），本函数管**已经存在的**铃（"每种花色的铃至多各一张"的跨批发
    那一半）。判据只读区域与牌面，不读 ``answers`` / ``frame``——但签名按 ``exclude_cards``
    的约定收四个参数（同【贯石斧】的 ``_axe_own_card``）。

    `edge-cases.md` 的 C5 口径 = **不可选**（不是"可选但无事发生"）：被排除的牌不进
    选择面、进不了 ``hi=None`` 的上限、清单与校验器也读同一份。
    """
    del frame, answers
    occupied = {state.card(card_id).suit for card_id in _jinfan_zone_cards(state, owner)}
    if not occupied:
        return ()
    return tuple(
        card_id
        for card_id in state.player(owner).hand
        if state.card(card_id).suit in occupied
    )


def _jinfan_own_phase(host: Any, frame: Any) -> bool:
    """触发条件：**自己的**弃牌阶段开始时（"弃牌阶段开始时"没写谁 ⇒ 只有自己的）。

    时机本身由 ``PHASE_DISCARD_START`` 的派发点保证；"关于我"自校读派发环写进帧的
    :data:`MATCH_OWNER_KEY`，与帧的 ``source``（= 当前回合角色）比对——缺这一条，
    别人弃牌阶段开始时每个存活实例都会被问一次。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _jinfan_plan(state: GameState, frame: Any, instance: Any) -> ActivationPlan:
    """发动形态：手里**至少有一张合法可放的牌**才问（G1：付不起 / 无收益都不问）。

    与选择面**同源**：排除判据就是 :func:`_suits_already_in_zone`（同一个函数，不另写
    一份"什么算可选"）。没有手牌 / 四花色已占满 / 手牌花色全被占 ⇒ ``available=False``。

    **强制段不归它管**：③ 的 ``MOVE_AFTER`` 钩子是 ``forced=True``（不问"是否发动"），
    而 ``ACTIVATION_PLANS`` 按**技能 id** 登记、对同一条技能的所有钩子生效。帧上带着
    ``MoveEvent`` ⇒ 这一轮是 ③ 的派发，恒 ``available=True``——否则"手牌全被占"会把
    "铃离开时检索一张"也一起挡掉（③ 与手牌无关）。

    **"自己的弃牌阶段"只判一次**：那条判据住在钩子的 ``condition``
    （:func:`_jinfan_own_phase`）。``_activation_candidates`` 先用 condition 过滤、只有
    通过的钩子才轮到本函数，故这里不再重判 ``frame.data["source"] == owner``（同一事实写
    两遍，将来改一处就会两处漂移）。
    """
    if move_event(frame) is not None:
        return ActivationPlan(optional=True, available=True)
    owner = int(instance.owner)
    excluded = set(_suits_already_in_zone(state, frame, owner, {}))
    available = any(card_id not in excluded for card_id in state.player(owner).hand)
    return ActivationPlan(optional=True, available=available)


def _jinfan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：把选中的手牌置于**自己的**武将牌上（区 = （自己, 【锦帆】实例））。

    游标 ``jinfan_placed`` 先落再搬：``place_on_hero_card`` 走 ``move_in_frame``，会内联
    派发「失去牌后」钩子并可能挂起；重入时手牌已经搬完，不能再搬第二遍（第二次会是空批，
    且会再触发一次"失去"）。取消（``Pass``）时流水线根本没到 effect ⇒ 零副作用。
    """
    if frame.data.get(_JINFAN_PLACED):
        return None
    owner = int(frame.data["skill_owner"])
    picks = tuple(int(card_id) for card_id in answers.get("card", ()))
    if not picks:
        return None
    frame.data[_JINFAN_PLACED] = True
    control = host.place_on_hero_card(
        frame,
        owner=owner,
        skill_id=JINFAN,
        holder=owner,
        cards=host.state.refs(picks),
    )
    if control == "stay":
        return "stay"
    return None


JINFAN_FLOW = SkillFlow(
    name="jinfan",
    steps=(
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=None,
            optional=True,
            key="card",
            # 「每种花色的铃至多各一张」的两半（C5）：这一批由 max_per_suit 管，
            # 已存在的铃由 exclude_cards 的可调用档管。
            max_per_suit=1,
            exclude_cards=_suits_already_in_zone,
        ),
    ),
    effect=_jinfan_effect,
)
"""【锦帆】① 的一步流水线：选任意张合法手牌（可放弃）→ 置于自己的武将牌上。"""


# ---------------------------------------------------------------------------
# 【锦帆】③：当你的“铃”离开武将牌上时，你从牌堆中获得一张同花色的牌
# ---------------------------------------------------------------------------


def _any_card_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**全部牌名**集合（"同花色"不看牌名，故牌名维度不收窄）。

    ``take_named_card_from_deck`` 的 ``names`` 是**必填**的牌名集合——入口现状只有"按牌名
    （可再按花色）收窄"这一种形态，空集合 = 没有候选，没有"仅按花色"的 ``names=None`` 档。
    本技能只按花色收窄（``suits=``，票 01b），故这里给**当前内容包**的全部牌名（去重、按
    数据序）。不手抄牌名：新牌 / 属性牌自动并入，与【扬师】的 ``_yangshi_slash_names`` 同
    姿态。**把入口收窄成"``names`` 可选"**（少建这一份 108 个名字的元组）要改
    ``Engine.take_named_card_from_deck`` 的签名与两个既有消费者，属新票，不在本修复批里做。
    """
    return tuple(dict.fromkeys(card.name for card in state.cards))


def _jinfan_zone_steps(host: Any, frame: Any, owner: int) -> tuple[Any, ...]:
    """这次派发里**离开我的【锦帆】区**的那些步骤（票 03：按**整条操作**读）。

    票 03 把"一次因果操作"的多条移动合成一次 ``MOVE_AFTER`` 派发之后，"铃离开武将牌上"
    那一步不一定是**首条**移动（丈八蛇矛的两张来源可以是一张手牌 + 一张铃，而
    ``virtual_sources`` 按 id 排序、来源区顺序与它无关）——只读 ``MoveEvent`` 的首条兼容
    字段会让③静默不触发。故这里遍历 ``operation_steps(move_event(frame))``：

    - ``from_zone.zone is Zone.HERO``——铃离开的是武将牌上；
    - ``from_zone.skill_instance == hero_card_zone_key(owner, JINFAN)``——是**这条技能**开的
      区（同座位的【谦逊】/「权」是互不相干的区）；
    - ``zone.owner == owner``——「你的铃」= **你自己放的**牌，不是宿主座位
      （规则 §十五 / `hero_card_zone_key` 的口径；区键的第一段就是放置者）。

    只有 ``from_zone`` 一侧：今天的牌面 / 实现都只把"离开"算触发（置入 / 移入铃区不触发），
    ``to_zone`` 不参与判据（与票 03 之前逐字相同）。
    """
    zone_key = hero_card_zone_key(owner, JINFAN)
    found: list[Any] = []
    for step in operation_steps(move_event(frame)):
        source = step.from_zone
        if source.zone is not Zone.HERO:
            continue
        if source.skill_instance != zone_key:
            continue
        if source.seat is None:
            continue
        zone = host.state.player(source.seat).hero_cards.get(source.skill_instance)
        if zone is not None and int(zone.owner) == owner:
            found.append(step)
    return tuple(found)


def _own_zone_left(host: Any, frame: Any) -> bool:
    """触发条件：这次派发里**任一步**的来源区就是我的【锦帆】放置区（票 03：按操作读）。

    三段判据见 :func:`_jinfan_zone_steps`（票 03 之前是"这次移动的 ``from_zone``"，
    多段操作里那只是首条移动，会漏掉铃那一步）。

    **不**包含失去技能 / 阵亡清场：那两条发生时本技能的实例已经不在（清区走上层入口），
    钩子不会被派发——这里不写第二份判据（G11）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return bool(_jinfan_zone_steps(host, frame, int(owner)))


def _jinfan_gain(host: Any, frame: Any) -> Any:
    """强制段：对**每一张**离开的铃各检索一张同花色的牌（Q3A：逐张）。

    - 花色取**那一张牌自己**的（一次搬两张不同花色 ⇒ 两次检索、两种花色）；
    - 无该花色 ⇒ 该次不发生（请求返回空元组：不洗牌、不取弃牌堆、不耗随机位、不判平局——
      G10 / Q4A）；FW02 起顺手发一条私有的「区域中指定牌不足，获取失败」（F1，只给本人看、
      不进记录流），搜索面仍是纯牌堆（``zones=(Zone.DECK,)``）；
    - 游标在取牌**之前**落；一张取完还有下一张时 ``return "stay"``，让这一次"获得牌"
      压出的子帧先结算（先例 = 骆统【勤政】逐档取牌）。

    **演出**（用户 2026-12-07 窗口① 第 3 条："触发「锦帆」摸牌时，要有演出"）：每**真取到**
    一张就调一次 :meth:`~sgs.engine.Engine.announce_skill` —— 走既有的强制段公告入口
    （``skill_activations`` ⇒ 接入层 ``skill_events`` ⇒ 前端的墨字 + 锦帆语音），
    **不新造信号、不改时长表、不阻断结算**（只 append 一条帧外缓冲）。牌堆里没有该花色时
    一声不响：公告的判据是"可见效果真的发生了"（``Hook.announce`` 的同一口径），不是
    "钩子跑过了"。
    """
    if move_event(frame) is None:
        return None
    owner = int(frame.data["skill_owner"])
    gained: list[int] = frame.data.setdefault(_JINFAN_GAINED, [])
    # **离开铃区那一（几）步的牌**，不是"这次派发的首条兼容字段"（票 03）：一次操作可以有
    # 多条移动，铃那一步可能排在后面（丈八的多源转化按来源 id 排序）。
    leaving = [
        card
        for step in _jinfan_zone_steps(host, frame, owner)
        for card in step.cards
    ]
    for index, card in enumerate(leaving):
        card_id = int(card.card_id)
        if card_id in gained:
            continue
        # 先落游标再取：入口不幂等（每次调用抽一次签、搬一张牌），重入不能重抽。
        gained.append(card_id)
        gained_cards = host.request_named_cards(
            frame,
            NamedCardRequest(
                names=_any_card_names(host.state),
                suits=(card.suit,),
                zones=(Zone.DECK,),
                to_seat=owner,
            ),
        )
        if gained_cards:
            # 真取到才算一次可见效果（无该花色 ⇒ 不出声）。墨字 / 语音由前端按事件播。
            announcer = getattr(host, "announce_skill", None)
            if announcer is not None:
                announcer(owner, JINFAN)
        if index + 1 < len(leaving):
            # 按**事件内下标**判"还有没有下一张"（与帧私有游标 ``gained`` 是两个单位：
            # 游标记的是"已检索过的牌 id"，可以跨重入累积，不能拿来跟本次事件长度比）。
            # 还有下一张 ⇒ 让「获得牌后」一类子帧先把这一次结算完（挂起可跨重入）。
            return "stay"
    return None


# ---------------------------------------------------------------------------
# 【射却】：其他角色的准备阶段，若其装备区里有牌，你可以对其使用一张【杀】
# ---------------------------------------------------------------------------


def _sheque_target(frame: Any) -> int | None:
    """这次【射却】的**目标** = 当前回合角色（"其他角色的准备阶段" ⇒ 帧的 ``source``）。"""
    source = frame.data.get("source")
    return None if source is None else int(source)


def _sheque_condition(host: Any, frame: Any) -> bool:
    """触发条件：**别人**的准备阶段 ∧ 其存活 ∧ 其装备区里有牌。

    持有者自校：``MATCH_OWNER_KEY != source``（自己的准备阶段不触发，也挡住"每个存活
    玩家的实例都被问一次"）。「若其装备区里有牌」在**触发那一刻**现算一次（C6）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = _sheque_target(frame)
    if owner is None or target is None or target == int(owner):
        return False
    if not host.state.player(target).alive:
        return False
    return bool(host.state.player(target).equip)


def _sheque_card_legal(state: GameState, owner: int, target: int, card: Any) -> bool:
    """这张牌此刻算不算【射却】的一张**合法【杀】**（候选期与提交点共用的一条判据）。

    三维缺一不可：

    - **在面里**：``card`` 是 :func:`~sgs.skills.flow.provide_face` 此刻铺得出来的一张
      （手牌 / 铃 / 单来源转化）——提交一张面里根本没有的牌（例如玩家手搓的非【杀】）
      不算合法；
    - **次数**：``check_count`` 不超额；
    - **目标**：目标在该牌的 ``check_targets`` 里（距离照常，牌面没写"无距离限制"）。

    判据只此一处：``available``（:func:`_sheque_legal_providers`）与提交复核
    （:func:`_sheque_effect`）读同一个函数，故"发得出问"与"提交得进"不可能各说一套。
    """
    slots, _card_ids = provide_face(state, owner, "slash", (Zone.HAND,))
    if not any(
        slot.card is not None and int(slot.card.card_id) == int(card.card_id)
        for slot in slots
    ):
        return False
    if check_count(state, owner, card):
        return False
    return target in check_targets(state, owner, card)


def _sheque_legal_providers(state: GameState, owner: int, target: int) -> tuple[bool, Any]:
    """面里有没有**合法**的【杀】；``(有没有, 第一个合法槽的牌面)``。

    合法 = :func:`_sheque_card_legal`（在面里 ∧ 次数不超额 ∧ 目标在 ``check_targets`` 里，
    与【诛害】同一条距离 / 次数判据）。候选面读 :func:`~sgs.skills.flow.provide_face`——
    与 ``PickProvide`` 的那一步**同一份**（手牌 / 铃 / 单来源转化，"不看区域"），故"付得起"
    与"选择面列得出来"同源（先例 = 青龙的 ``_green_dragon_plan``）。
    """
    slots, _card_ids = provide_face(state, owner, "slash", (Zone.HAND,))
    for slot in slots:
        card = slot.card
        if card is not None and _sheque_card_legal(state, owner, target, card):
            return True, card
    return False, None


def _sheque_plan(state: GameState, frame: Any, instance: Any) -> ActivationPlan:
    """发动形态：手里 / 铃里**至少有一张合法【杀】**才问（G1：付不起不发问）。"""
    owner = int(instance.owner)
    target = _sheque_target(frame)
    if target is None:
        return ActivationPlan(optional=True, available=False)
    available, _card = _sheque_legal_providers(state, owner, target)
    return ActivationPlan(optional=True, available=available)


def _sheque_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：对其使用那张【杀】，并给刚压出的 USE 帧的每个目标打 ``Tag.ARMOR_IGNORED``。

    一次真正的使用（开响应窗口、计次数、进记录流）⇒ 走 ``Engine.start_use``；目标只有
    当前回合角色一个人，不是玩家再选。

    **距离照常**（牌面没写"无距离限制"）：``PickProvide`` 的面只按牌名铺（那一步没有
    ``exclude_cards`` 那一维），故提交时用 :func:`_sheque_card_legal` 的**同一条**判据复核
    选中的那张（面里的成员 / 次数 / 目标三维都读它）；不合法 ⇒ 这一次不发起使用（不会
    "用了却打不到"）。"付不起就不发问"仍由 :func:`_sheque_plan` 在候选期挡住。

    ``Tag.ARMOR_IGNORED`` 是**逐目标**档（先例 = ``target_change.py:_benxi_ignore_armor_tag``
    / 青釭剑）：随 ``use_push_resolve`` 的 ``dict(frame.data)`` 继承进 RESOLVE 帧，
    ``steps._dodge_window`` 据此把目标身上【八卦阵】/【八阵】的"视为使用【闪】"收掉。
    """
    owner = int(frame.data["skill_owner"])
    target = _sheque_target(frame)
    picks = tuple(answers.get("card", ()))
    if not picks or target is None or frame.data.get(_SHECUE_STARTED):
        return None
    card = picks[0]
    if not _sheque_card_legal(host.state, owner, target, card):
        return None
    frame.data[_SHECUE_STARTED] = True
    use_frame = host.start_use(
        card,
        source=owner,
        targets=(target,),
        use_timing=Timing.PHASE_PREPARE,
    )
    for target_seat in tuple(use_frame.data.get("targets", ())):
        add_tag(use_frame, Tag.ARMOR_IGNORED, target=int(target_seat))
    return "stay"


SHECUE_FLOW = SkillFlow(
    name="sheque",
    steps=(
        # **用 PickProvide 而不是 PickCards**：它的实体面已经包含铃（01 票的第三个消费点）
        # 与单来源转化的虚拟【杀】，故"不看区域"由那一个原语回答，本票不另造"能铺 HERO 的
        # PickCards"（那是 02 的槽位面才需要的）。`optional=False`：取消的唯一出口是发动
        # 询问那一道（同【青龙】）。
        PickProvide(
            type_id="slash",
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            optional=False,
            key="card",
        ),
    ),
    effect=_sheque_effect,
)
"""【射却】的一步流水线：提供一张【杀】（手牌 / 铃 / 单来源转化）→ 对其使用。"""


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------


def jiangxing_activation_plans() -> dict[str, Any]:
    """将星独具族的发动形态（并入 ``catalog.ACTIVATION_PLANS``）。

    两条都要"付不起就不问"：①=手里有一张合法可放的牌、射却=手里或铃里有一张合法【杀】。
    """
    return {JINFAN: _jinfan_plan, SHECUE: _sheque_plan}


def jiangxing_skill_definitions() -> tuple[SkillDef, ...]:
    """星甘宁两条技能的 :class:`~sgs.skills.catalog.SkillDef`。

    两条都是**非锁定技**（牌面写"可以"）：发动是询问出来的。``places_on_hero_card`` 只标在
    【锦帆】上——它是本将唯一的放置类技能，数据侧的三项声明由加载期与它核对。

    ②「铃可以当手牌使用 / 打出」的**全部实现** = ``hand_equivalent_zone=True``（框架在
    星甘宁票 01 已落）：本模块不写第三个钩子、不碰手牌计数。

    ``preactivated=True``：两条的首步都是"选自己的牌 / 提供一张【杀】"，按 `shapes.md` §4
    的准入表渲得出预发动清单——① 在弃牌阶段开始时、射却在别人的准备阶段各摊一次。
    """
    return (
        SkillDef(
            skill_id=JINFAN,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.PHASE_DISCARD_START,
                    flow=JINFAN_FLOW,
                    condition=_jinfan_own_phase,
                ),
                # ③ 是**强制段**（牌面没有「可以」）：满足条件即跑，不问"是否发动"；
                # `forced=True` 不改 `locked`，故失效 / 失去时照样停摆（G11）。
                Hook(
                    Timing.MOVE_AFTER,
                    handler=_jinfan_gain,
                    forced=True,
                    condition=_own_zone_left,
                ),
            ),
            places_on_hero_card=True,
            hand_equivalent_zone=True,
            preactivated=True,
            requirement=(
                "弃牌阶段开始时，你可以将任意张手牌置于你的武将牌上，称为“铃”"
                "（每种花色的“铃”至多各一张）；你可以将“铃”当做你的手牌使用或打出；"
                "当你的“铃”离开武将牌上时，你从牌堆中获得一张同花色的牌"
            ),
            step_requirements={
                "card": "将所选手牌置于你的武将牌上（每种花色至多一张）",
            },
        ),
        SkillDef(
            skill_id=SHECUE,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.PHASE_PREPARE,
                    flow=SHECUE_FLOW,
                    condition=_sheque_condition,
                ),
            ),
            preactivated=True,
            requirement=(
                "其他角色的准备阶段，若其装备区里有牌，你可以对其使用一张【杀】"
                "（此【杀】无视防具）"
            ),
            step_requirements={
                "card": "对其使用一张【杀】（提供一张【杀】：手牌 / 铃 / 单来源转化；"
                "距离限制照常适用）",
            },
        ),
    )

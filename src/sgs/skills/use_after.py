r"""U 族：使用牌时触发（M6 票 02）——黄月英【集智】。

规则原文：§九 L1013「当你使用一张非延时类锦囊牌时，你可以摸一张牌」——**没有**"非转化"；
界版（§十九 L2120–L2121）「当你使用一张非转化的锦囊牌时，你可以摸一张牌」——**没有**
"非延时类"，另追加「若此牌为基本牌，你可以弃置此牌，令你本回合的手牌上限 +1」——本模块
经 :data:`JIE_JIZHI` 落地（M6 票 08）。故两版的牌面判据**不同**：

- **标准版**只排除**延时类**（``behavior.is_delayed``：乐不思蜀 / 闪电 / 兵粮寸断）；
  **转化锦囊照常触发**（票 02 曾把"非转化"写进标准版口径，M6 评审按 §九 L1013 订正）；
- **界版**只排除**转化牌**（``CardRef.is_virtual`` 且 ``virtual_sources`` 非空）——§十九
  L2104 的"非转化的"是它**唯一**的排除；**延时类非转化锦囊照常触发**（乐不思蜀 / 兵粮寸断
  / 闪电；M6 评审按界版牌面无"非延时类"订正）。纯虚拟牌（没有来源实体牌）**不**在排除之列：
  §十六 16.2 明写"视为使用"触发"当你使用牌时"类技能，排除词也只是"转化"。

**"此牌" = 集智摸的那一张**（spec D20）：规则书 L2124–L2125 的注记把"此牌"读成被使用的
锦囊、与前半句"使用锦囊牌"冲突（锦囊牌不是基本牌），是误读（`06`（§5「程序化约定与偏离一手」） 登记）。

牌名大类读数据文件的 :func:`sgs.data.card_category`（唯一真源），不抄牌名白名单：将来
新增锦囊时这里不需要改。

**挂点 = ``USE_ON_USE``**（L4.2）：与"使用"同一帧，先于该牌的 C 段结算，故摸到的那张
排在牌自身效果摸到的牌之前（测试钉住手牌序）。**零步流水线**：非锁定技 ⇒ 派发环先问
"是否发动"，答发动才跑 effect；摸牌在帧私有标记下只做一次（`:data:`_DRAWN_KEY`，
`CODING_STANDARDS.md` §3：同一帧里后跑的其他钩子挂起会让本回调重入）。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from sgs.data import Category, SkillType, Suit, card_category, hero_skill_id
from sgs.effects import (
    DODGE_RESPONSE_CARD,
    CarrierKind,
    DamageNature,
    behavior_for,
    is_own_play_phase,
    is_slash,
    targets_within_attack_range,
)
from sgs.resolution import Control, Frame
from sgs.state import (
    CardRef,
    FrameKind,
    GameState,
    MoveReason,
    NamedCardRequest,
    Pass,
    SelectionSpec,
    Slot,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_ACTOR_KEY,
    MATCH_OWNER_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    mark_round_skill_used,
    round_skill_uses,
)
from .flow import PickSeats, SkillFlow, zero_step_effect

__all__ = [
    "CONGTAO",
    "CONGTAO_PER_ROUND",
    "JIANYING",
    "JIANYING_FLOW",
    "JIE_JIZHI",
    "JIE_JIZHI_FLOW",
    "JIE_LEIJI",
    "JIE_LEIJI_FLOW",
    "JIZHI",
    "JIZHI_FLOW",
    "QINZHENG",
    "YAJIAO",
    "use_after_skill_definitions",
]

JIZHI = hero_skill_id("huangyueying", "jizhi")
"""黄月英【集智】的全限定技能 id。"""

JIE_JIZHI = hero_skill_id("jie_huangyueying", "jizhi")
"""界黄月英【集智】的全限定技能 id（§十九 L2120–L2121：摸一张 + 基本牌的 +1 分支）。"""

_DRAWN_KEY = "jizhi_drawn"
"""帧私有：本帧已经因【集智】摸过牌（重入不再摸；不进记录流）。"""

_JIE_DRAWN_KEY = "jie_jizhi_drawn"
"""帧私有：界【集智】本帧已经摸过那张牌。"""

_JIE_CARD_KEY = "jie_jizhi_card"
"""帧私有：界【集智】摸到的那张牌的 ``card_id``（"此牌" = 这一张，D20）。"""

_JIE_CHOICE_KEY = "jie_jizhi_choice"
"""帧私有：界【集智】"要不要弃置它换 +1"的应答（重入不重问）。"""

_JIE_DISCARDED_KEY = "jie_jizhi_discarded"
"""帧私有：这张牌已经弃置（搬牌可能内联挂起，重入不重搬）。"""

_JIE_BONUS_KEY = "jie_jizhi_bonus"
"""帧私有：+1 已经落过（搬牌挂起后的续跑不重复加）。"""

_JIE_LIMIT_BONUS = 1
"""界【集智】弃置基本牌换来的手牌上限增量。"""

_JIE_LIMIT_ASK = "jie_jizhi:limit"
"""界【集智】"是否弃置此牌换 +1"的询问标识（选项闭集 = 一个 ``discard`` + ``Pass``）。"""

_JIE_LIMIT_OPTION = "discard"
"""界【集智】那个唯一选项的取值。"""


def _jizhi_eligible(
    state: GameState,
    card: CardRef | None,
    *,
    exclude_delayed: bool,
    exclude_transformed: bool,
) -> bool:
    """这张牌算不算"使用了一张锦囊牌"（条件求值的唯一牌面判据）。

    两个开关是**两版牌面的全部差别**，各由一版传入、另一版不传：

    - ``exclude_delayed`` = §九 L1013 的"**非延时类**锦囊牌"——只标准版有；
    - ``exclude_transformed`` = §十九 L2120 的"**非转化的**锦囊牌"——只界版有。

    故标准版对转化锦囊照常触发（不排除转化）、界版对延时类非转化锦囊照常触发
    （不排除延时）。三段都不读牌名白名单：大类读内容包、延时性读行为表、转化性读虚拟牌
    来源集合。
    """
    if card is None:
        return False
    if exclude_transformed and card.is_virtual and card.virtual_sources:
        return False
    if exclude_delayed and behavior_for(card).is_delayed:
        return False
    return card_category(state.pack_id, card.type) is Category.TRICK


def _jizhi_owner_used_it(frame: Frame) -> bool:
    """触发条件的前半句：**使用者是技能持有者本人**。

    持有者读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY`（条件求值期由派发环临时写入），
    使用者读 ``frame.data["source"]``（使用帧的既有载荷）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _jizhi_condition(host: Any, frame: Frame) -> bool:
    """标准【集智】（§九 L1013）：本人使用非延时类锦囊 —— **转化锦囊照样触发**。"""
    if not _jizhi_owner_used_it(frame):
        return False
    return _jizhi_eligible(
        host.state,
        frame.data.get("card"),
        exclude_delayed=True,
        exclude_transformed=False,
    )


def _jie_jizhi_condition(host: Any, frame: Frame) -> bool:
    """界【集智】（§十九 L2120–L2121）：本人使用**非转化的**锦囊 —— 延时类照样触发。"""
    if not _jizhi_owner_used_it(frame):
        return False
    return _jizhi_eligible(
        host.state,
        frame.data.get("card"),
        exclude_delayed=False,
        exclude_transformed=True,
    )


def _jizhi(host: Any, frame: Frame) -> Control:
    """效果：摸一张牌（"是否发动"已由派发环问过）。

    帧私有 ``jizhi_drawn`` 挡住重入：同一使用帧上若另一条钩子提问挂起，``run_flow`` 会
    从头重跑 effect，没有这个守卫就会多摸。
    """
    if frame.data.get(_DRAWN_KEY):
        return None
    frame.data[_DRAWN_KEY] = True
    host.draw_for_hand(frame, frame.data["skill_owner"], 1)
    return None


# ---------------------------------------------------------------------------
# 沮授【渐营】（一将成名-2014；jushou-lusu 票 01，用户 2026-11-08 签 Q1 / Q5）
#
# 规则原文（用户 `技能.txt` 逐字；OL 一将成名官网同值，见票面 §0.1）：
#
#     渐营：当你于你的出牌阶段内使用牌时，若此牌与你本阶段使用的上一张牌点数或花色
#           相同，你可以摸一张牌。
#
# **跨事件记忆住在引擎侧**（`Player.play_phase_last_card` / `play_phase_previous_card`，
# 由 `Engine._note_play_phase_card` 在 `start_use` 入口做旋转），本模块**只读**两条事实：
#
# - **打出不算**（牌面写"使用"）：旋转只在 `start_use` 里做，`play_card` 不写；
# - **只算自己的出牌阶段**（牌面写"你的出牌阶段内"）：钩子条件再自校一次，故别人的回合里
#   使用【无懈可击】这类响应不进比较（那两张事实在阶段起点已复位，见 `_phase_play_start`）；
# - **无点数 / 无花色的牌 fail-closed**（账本 L896 的通则）：上一张是多源转化的虚拟牌
#   （【丈八蛇矛】两张手牌当【杀】）时点数花色恒无 ⇒ 比较不成立，且它作为"上一张"会让
#   **下一张**也不成立。界沮授移动版的【渐营】逐字补了"若上一张有花色则视为相同"，
#   正是"没有就不同"这条基准读法的反面证据。
# ---------------------------------------------------------------------------

JIANYING = hero_skill_id("jushou", "jianying")
"""沮授【渐营】的全限定技能 id（一将成名-2014 包）。"""

_JIANYING_DRAWN_KEY = "jianying_drawn"
"""帧私有：本帧已经因【渐营】摸过牌（重入不再摸；不进记录流）。"""


def _same_rank_or_suit(current: CardRef | None, previous: CardRef | None) -> bool:
    """「点数或花色相同」的唯一判据；任一侧缺该项信息 ⇒ 那一项**不算相同**。

    账本 L896（用户 2026-11-06 签）把"缺信息"读成 fail-closed，而不是"缺信息与缺信息
    相同"。点数与花色**各自独立**判：单源转化的虚拟牌继承来源牌的两项
    （:mod:`sgs.skills.virtual` 的 `suit=first.suit if single else None`），多源 / 纯虚拟
    恒无 ⇒ 两项都不成立。
    """
    if current is None or previous is None:
        return False
    same_rank = current.rank is not None and current.rank == previous.rank
    same_suit = (
        current.suit is not None
        and previous.suit is not None
        and current.suit == previous.suit
    )
    return same_rank or same_suit


def _jianying_condition(host: Any, frame: Frame) -> bool:
    """【渐营】的触发条件：**自己**于**自己的出牌阶段**使用，且与上一张点数或花色相同。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if not is_own_play_phase(host.state, owner):
        return False
    previous = host.state.player(owner).play_phase_previous_card
    return _same_rank_or_suit(frame.data.get("card"), previous)


def _jianying(host: Any, frame: Frame) -> Control:
    """效果：摸一张牌（"是否发动"已由派发环问过）。

    游标**先落位再摸**（界【集智】同款）：摸牌可能内联触发别人的「获得牌后 / 失去牌后」
    钩子并挂起，重入时 ``run_flow`` 会从头重跑 effect，没有这个守卫就会多摸。
    """
    if frame.data.get(_JIANYING_DRAWN_KEY):
        return None
    frame.data[_JIANYING_DRAWN_KEY] = True
    control = host.draw_for_hand(frame, frame.data["skill_owner"], 1)
    if control == "stay":
        return "stay"
    return None


JIANYING_FLOW = SkillFlow(name="jianying", steps=(), effect=zero_step_effect(_jianying))
"""【渐营】的零步流水线（形状 = `shapes.md` §2 第 1 行；样板【集智】）。"""


def _jie_jizhi(host: Any, frame: Frame) -> Control:
    """界【集智】：摸一张；若**摸到的**那张是基本牌，可以弃置它换本回合手牌上限 +1。

    三段、每段一个帧私有游标（与【刚烈】同一范式：搬牌 / 询问都可能挂起，重入必须既不
    重做也不漏做）：

    1. **摸一张**（与标准版同句）——记住摸到的牌：摸牌原语把牌追加进手牌尾，故画完之后
       的 ``hand[-1]`` 就是"此牌"（D20）。牌堆短摸 ⇒ 平局，技能到此为止；
    2. **第二个"可以"**：只有"此牌为**基本牌**"才发询问（``SELECT_OPTION``，可选 = 一条
       ``Pass``）；非基本牌连问都不问；
    3. **弃置 + 加式**：牌进弃牌堆（``DISCARD``），然后给持有者记 +1（
       :meth:`~sgs.engine.Engine.add_hand_limit_bonus`）。加式是 D9 的一次性效果 ⇒ 住座位、
       回合末过期、不随【集智】失去 / 失效撤回。
    """
    if frame.data.get(_JIE_BONUS_KEY):
        return None
    state = host.state
    owner = frame.data["skill_owner"]
    if not frame.data.get(_JIE_DRAWN_KEY):
        frame.data[_JIE_DRAWN_KEY] = True
        # 摸牌也算「获得牌」（票 24 的 Q1）：这一张可能触发别人的【清俭】并挂起（票 25
        # 的嵌套挂起）。先把"此牌 = hand[-1]"定格，再原样上抛——重入不会再摸，若这里
        # 先返回而没写 ``_JIE_CARD_KEY``，重入会 KeyError；若忽略挂起继续发问，待答询问
        # 会被那个问句覆盖。
        control = host.draw_for_hand(frame, owner, 1)
        if not control:
            return None
        frame.data[_JIE_CARD_KEY] = state.player(owner).hand[-1]
        if control == "stay":
            return "stay"
    drawn = state.card(int(frame.data[_JIE_CARD_KEY]))
    if card_category(state.pack_id, drawn.type) is not Category.BASIC:
        frame.data[_JIE_BONUS_KEY] = True
        return None
    answer = frame.data.get(_JIE_CHOICE_KEY)
    if answer is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.USE_ON_USE,
            skill_id=_JIE_LIMIT_ASK,
            options=(_JIE_LIMIT_OPTION,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 应答被取消（持有者已在窗口外阵亡）：取消不是 ``Pass``，更不是"发动"——
            # 不弃牌、不加手牌上限，整段收口（dead-actor-in-flight 票 06 / spec §1.2）。
            # **纵深防御**：今天将池里没有"持有者在本技能跑到一半时阵亡"的载体（唯一死亡时
            # 技能是【武魂】，它问的是自己的持有者）⇒ 这一支只有合成用例能走到，
            # `tests/test_hero_use_after.py::test_jie_jizhi_cancelled_ask_does_not_discard_the_drawn_card`
            # 是它唯一的可能覆盖；不要为它虚构产品载体。
            frame.data[_JIE_BONUS_KEY] = True
            return None
        frame.data[_JIE_CHOICE_KEY] = answer
    if isinstance(answer, Pass):
        frame.data[_JIE_BONUS_KEY] = True
        return None
    if not frame.data.get(_JIE_DISCARDED_KEY):
        frame.data[_JIE_DISCARDED_KEY] = True
        if (
            host.move_in_frame(
                frame,
                (drawn,),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
            == "stay"
        ):
            return "stay"
    frame.data[_JIE_BONUS_KEY] = True
    host.add_hand_limit_bonus(owner, _JIE_LIMIT_BONUS)
    return None


JIZHI_FLOW = SkillFlow(name="jizhi", steps=(), effect=zero_step_effect(_jizhi))
"""【集智】的零步流水线：[是否发动] → 摸一张牌（无步骤）。

必须是**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow`` 实例，
并拒绝"注册了但不在模块里"的流水线。
"""


JIE_JIZHI_FLOW = SkillFlow(name="jie_jizhi", steps=(), effect=zero_step_effect(_jie_jizhi))
"""界【集智】的零步流水线：[是否发动] → 摸一张 →（基本牌时）可选弃置换 +1。"""


# ---------------------------------------------------------------------------
# 界赵云【涯角】（M6 票 16）：回合外使用 / 打出手牌时亮出牌堆顶一张，按类别分叉
#
# §十九 L2101–L2104：
#
#     涯角：当你于回合外使用或打出手牌时，你可以亮出牌堆顶的一张牌，然后若这两张牌类别
#           相同，则你将之交给一名角色或放回牌堆顶；否则你可以弃置一名攻击范围内包含你的
#           其他角色区域里的一张牌，并将亮出的牌放回牌堆顶。
#
# 三段口径（`06`（§5「程序化约定与偏离一手」） 的裁定）：
#
# - **"这两张牌类别相同"** = 被使用 / 打出的那张（转化牌按**产物牌型**）与亮出的那张的
#   **大类**（基本 / 锦囊 / 装备）相同——不是牌名相同，也不是花色 / 颜色；
# - **"使用或打出手牌"** = 来源牌里有手牌。判据取引擎在使用 / 打出帧上记下的
#   ``from_hand``（``start_use`` / ``play_card`` 在牌离开手牌前写入）：装备区转化出来的
#   牌、纯虚拟牌（八卦阵的视为【闪】）都不触发；
# - **"放回牌堆顶"** = ``peek_deck`` 只看不移，故"放回"是无动作；只有"交给一名角色"与
#   "弃置一张牌"会真实搬牌。
#
# 手写多轮（同【忘隙】的姿态）：类别分叉后的步骤数不同（同类别是"给谁 / 放回"二选一，
# 不同类别是"弃不弃 → 弃谁的"），``SkillFlow`` 的静态步骤表达不了条件分支。
# ---------------------------------------------------------------------------

YAJIAO = hero_skill_id("jie_zhaoyun", "yajiao")
"""界赵云【涯角】的全限定技能 id（§十九 L2101–L2104）。"""

_YAJIAO_OPTIONS_SAME: tuple[str, ...] = ("yajiao_give", "yajiao_top")
"""类别相同：交给一名角色 / 放回牌堆顶（**必选**，牌面的"或"是两个动作，不是"可以不做"）。"""

_YAJIAO_OPTION_GIVE = "yajiao_give"

_YAJIAO_OPTION_DISCARD = "yajiao_discard"
"""类别不同：弃置一张牌（**可选**；``Pass`` = 不弃、直接放回）。"""

_YAJIAO_ASK_BRANCH = "yajiao:branch"
_YAJIAO_ASK_GIVE_SEAT = "yajiao:give_seat"
_YAJIAO_ASK_DISCARD_SEAT = "yajiao:discard_seat"
_ASK_YAJIAO_DISCARD = "hero.jie_zhaoyun.yajiao.discard"
"""手写询问位置：从目标区域里挑一张弃置（票 22 的 ``ask_selection`` owner 约定）。"""

_YAJIAO_REVEALED_KEY = "yajiao_revealed"
"""帧私有：亮出的那张牌 id（续跑不重看牌堆）。"""

_YAJIAO_BRANCH_KEY = "yajiao_branch"
"""帧私有：类别相同分支的选择（交给一名角色 / 放回牌堆顶）。"""

_YAJIAO_DISCARD_KEY = "yajiao_discard_choice"
"""帧私有：类别不同分支"弃不弃"的应答（``Pass`` → 空串）。"""

_YAJIAO_SEAT_KEY = "yajiao_seat"
"""帧私有：选中的"交给谁" / "弃谁的牌"座位。"""

_YAJIAO_GIVEN_KEY = "yajiao_given"
"""帧私有：亮出的牌已经交给目标（续跑不重搬）。"""

_YAJIAO_DISCARDED_KEY = "yajiao_discarded"
"""帧私有：目标的那张牌已经弃置（续跑不重搬）。"""


def _yajiao_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**持有者自己**于**回合外**使用 / 打出的是**手牌**。

    持有者读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY`（条件求值期由派发环写）；
    "手牌"读引擎在帧上记下的 ``from_hand``（见 :meth:`~sgs.engine.Engine.start_use`）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if not frame.data.get("from_hand"):
        return False
    return host.state.turn_seat != owner


def _yajiao_same_category(state: GameState, used: CardRef | None, revealed: CardRef) -> bool:
    """两张牌的**大类**是否相同（基本 / 锦囊 / 装备）。"""
    if used is None:
        return False
    return card_category(state.pack_id, used.type) is card_category(
        state.pack_id, revealed.type
    )


def _yajiao_discard_seats(state: GameState, owner: int) -> tuple[int, ...]:
    """能弃牌的对象：**其他存活角色**中"攻击范围内包含你"且区域里**有牌**的那些。

    "攻击范围内包含你"不能只看自己的攻击范围：攻击范围是**看的人**的属性（武器不同），
    故这里从候选座位出发，问它能否触及 ``owner``（与【借刀杀人】同一个
    :func:`~sgs.effects.targets_within_attack_range` 判据）。
    """
    return tuple(
        player.seat
        for player in state.players
        if player.alive
        and player.seat != owner
        and owner in targets_within_attack_range(state, player.seat)
        and (player.hand or player.equip or player.judge)
    )


def _yajiao_seat_options(state: GameState, seats: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(f"seat:{seat}" for seat in seats)


def _yajiao_seat(answer: Any) -> int:
    return int(str(answer.choice).split(":", 1)[1])


def _yajiao(host: Any, frame: Frame) -> Control:
    """【涯角】的提交点：亮一张 → 按类别分叉 → （同类别）交给一人 / 放回顶，（不同类别）
    可选弃一张 → 放回顶。

    每段一个帧私有游标：亮牌 / 交给 / 弃置都可能内联派发"失去牌后"等钩子而挂起，
    重入必须既不重做也不漏做。
    """
    state = host.state
    owner = frame.data["skill_owner"]
    if _YAJIAO_REVEALED_KEY not in frame.data:
        revealed = host.need_deck_cards(frame, 1)
        if revealed is None:
            # 两堆皆空 ⇒ ``both_decks_empty`` 平局并终止（R3）；不再亮牌 / 分叉询问。
            return None
        frame.data[_YAJIAO_REVEALED_KEY] = revealed[0].card_id
        # "亮出"= 公开事实（与【火攻】/界【裸衣】同一个记录面），牌本身仍留在牌堆顶。
        host.reveal_card(frame, owner, revealed[0])
    revealed = state.card(int(frame.data[_YAJIAO_REVEALED_KEY]))
    used = frame.data.get("card")
    if _yajiao_same_category(state, used, revealed):
        branch = frame.data.get(_YAJIAO_BRANCH_KEY)
        if branch is None:
            answer = host.ask_option(
                frame,
                owner,
                Timing.USE_ON_USE,
                skill_id=_YAJIAO_ASK_BRANCH,
                options=_YAJIAO_OPTIONS_SAME,
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            branch = str(answer.choice)
            frame.data[_YAJIAO_BRANCH_KEY] = branch
        if branch != _YAJIAO_OPTION_GIVE:
            return None  # 放回牌堆顶：牌本来就在顶上，无动作
        target = frame.data.get(_YAJIAO_SEAT_KEY)
        if target is None:
            seats = tuple(player.seat for player in state.players if player.alive)
            answer = host.ask_option(
                frame,
                owner,
                Timing.USE_ON_USE,
                skill_id=_YAJIAO_ASK_GIVE_SEAT,
                options=_yajiao_seat_options(state, seats),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            target = _yajiao_seat(answer)
            frame.data[_YAJIAO_SEAT_KEY] = target
        if frame.data.get(_YAJIAO_GIVEN_KEY):
            return None
        frame.data[_YAJIAO_GIVEN_KEY] = True
        control = host.move_in_frame(
            frame,
            (revealed,),
            to_zone=ZoneRef(Zone.HAND, int(target)),
            reason=MoveReason.PUT,
            owner=int(target),
            actor=owner,
        )
        return "stay" if control == "stay" else None
    choice = frame.data.get(_YAJIAO_DISCARD_KEY)
    if choice is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.USE_ON_USE,
            skill_id=f"{_YAJIAO_ASK_BRANCH}:discard",
            options=(_YAJIAO_OPTION_DISCARD,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        choice = "" if isinstance(answer, Pass) else str(answer.choice)
        frame.data[_YAJIAO_DISCARD_KEY] = choice
    if not choice:
        return None  # 不弃：亮出的牌放回牌堆顶（仍在顶上，无动作）
    target = frame.data.get(_YAJIAO_SEAT_KEY)
    if target is None:
        seats = _yajiao_discard_seats(state, owner)
        if not seats:
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.USE_ON_USE,
            skill_id=_YAJIAO_ASK_DISCARD_SEAT,
            options=_yajiao_seat_options(state, seats),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        target = _yajiao_seat(answer)
        frame.data[_YAJIAO_SEAT_KEY] = target
    if frame.data.get(_YAJIAO_DISCARDED_KEY):
        return None
    picked = host.ask_selection(
        frame,
        owner=_ASK_YAJIAO_DISCARD,
        key="yajiao:discard",
        actor=owner,
        timing=Timing.USE_ON_USE,
        spec=SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP, Zone.JUDGE), total=(1, 1), optional=False
        ),
        # 别人的手牌是隐藏槽（只有位置、没有牌面），装备 / 判定区照旧可见。
        build_face=lambda: host.selection_face(
            int(target), (Zone.HAND, Zone.EQUIP, Zone.JUDGE), reveal_hand=False
        ),
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        return None
    frame.data[_YAJIAO_DISCARDED_KEY] = True
    control = host.move_in_frame(
        frame,
        state.refs(picked),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=int(target),
        actor=owner,
    )
    return "stay" if control == "stay" else None


def _yajiao_hooks() -> tuple[Hook, Hook]:
    """【涯角】的两条挂接（使用 / 打出），共用同一条条件与同一份手写回调。"""
    return (
        Hook(Timing.USE_ON_USE, condition=_yajiao_condition, handler=_yajiao),
        Hook(Timing.PLAY_ON_PLAY, condition=_yajiao_condition, handler=_yajiao),
    )


# ---------------------------------------------------------------------------
# 韬·刘备【从讨】（自制包）：攻击范围内的其他角色成为【杀】的目标时，观看牌堆顶两张
# ---------------------------------------------------------------------------

CONGTAO = hero_skill_id("tao_liubei", "congtao")
"""韬·刘备【从讨】的全限定技能 id。

牌面（用户 `技能.txt`）：**每轮限2次**，当你攻击范围内的其它角色成为【杀】的目标时，
你可以观看牌堆顶 2 张牌，将其中一张交给【杀】的使用者，另一张加入弃牌堆或放回牌堆顶。

两处与既有技能不同源的读法（用户 2026-10-31 裁定）：

- **逐目标触发**："…其它角色成为【杀】的目标时"是 C2 的逐目标派发，多目标【杀】里每个
  在范围内的目标各触发一次（受每轮 2 次封顶）；
- **刘备自己用【杀】也算**："其它角色"约束的是**成为目标的那一个**，不约束使用者 ⇒
  此时"交给【杀】的使用者"= 交给自己（账本 L791「交给一名角色含自己」的同向口径）。
"""

CONGTAO_COUNT = 2
"""【从讨】观看的张数（牌面"牌堆顶2张牌"）。"""

CONGTAO_PER_ROUND = 2
"""【从讨】每轮次数上限（牌面"每轮限2次"；「轮」读账本 L754 的引擎状态口径）。"""

_CONGTAO_OPTION_DISCARD = "congtao_discard"
_CONGTAO_OPTION_DECK_TOP = "congtao_deck_top"
_CONGTAO_OPTIONS: tuple[str, ...] = (_CONGTAO_OPTION_DISCARD, _CONGTAO_OPTION_DECK_TOP)
"""另一张的去处：置入弃牌堆 / 放回牌堆顶（两项恒可执行、**不可放弃**——牌面没有第二个
"可以"，发动之后两张牌都必须有去向）。"""

_ASK_CONGTAO_PICK = "hero.tao_liubei.congtao.pick"
"""手写询问位置：【从讨】从观看的两张里选一张交出去的那次 ``ask_selection``。"""


def _congtao_keys(trigger: int) -> tuple[str, str, str, str]:
    """**这一次触发**（这一次成为目标的那名角色）的四条帧私有键。

    逐目标派发意味着同一个 USE 帧里可以有多次【从讨】（多目标【杀】）：观看、已交出的牌、
    另一张的去处这三个游标都必须带上这次触发的座位，否则第二次触发会读到第一次的缓存
    （不重看牌堆、不重给牌）。与【遗计】按伤害点号分桶同一个理由。
    """
    return (
        f"congtao:{trigger}:seen",
        f"congtao:{trigger}:given",
        f"congtao:{trigger}:leftover",
        f"congtao:{trigger}:done",
    )


def _congtao_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**这一次成为目标的别人**在我的攻击范围内、这一刀是【杀】、本轮还没用满。

    两个"这一次"分别来自派发环写的两个帧私有槽：:data:`MATCH_OWNER_KEY`（我是谁）与
    :data:`MATCH_ACTOR_KEY`（这一次落在谁身上）。缺任一条，条件就会对每个存活玩家成立
    ——与【流离】票 13 的报障同一错型。

    "付不起"的三档都在这里挡掉（``edge-cases.md`` G1）：不在攻击范围 / 本轮已满 2 次 /
    牌堆与弃牌堆一张都没有（没有可观看的牌）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    trigger = frame.data.get(MATCH_ACTOR_KEY)
    if owner is None or trigger is None or trigger == owner:
        return False
    card = frame.data.get("card")
    # 【杀】按**家族**判据（火 / 雷 / 转化 / 虚拟同族），与【流离】同一条。
    if card is None or not is_slash(behavior_for(card)):
        return False
    state = host.state
    if trigger not in targets_within_attack_range(state, owner):
        return False
    if round_skill_uses(state, owner, CONGTAO) >= CONGTAO_PER_ROUND:
        return False
    return bool(state.deck or state.discard)


def _congtao_settle(state: GameState, owner: int, frame: Frame, done_key: str) -> None:
    """【从讨】一次触发的收尾：落"本次触发已完成"位并记一次**每轮已发动**。

    计数**必须落在收尾**、不能落在"观看那一刻"：条件在每次派发前都会重跑，而挂起续跑是
    "重跑同一个步骤"——若观看时就把本轮次数 +1，续跑时条件读到``本轮已满``，这一钩子会
    不再匹配、把已经问过一半的那次触发**静默丢掉**（实机：多目标【杀】的第二张牌交不出去）。
    与限定技/觉醒技"执行完才落位"是同一条纪律。
    """
    frame.data[done_key] = True
    mark_round_skill_used(state, owner, CONGTAO)


def _congtao(host: Any, frame: Frame) -> Control:
    """【从讨】提交点：观看牌堆顶两张（仅自己可见）→ 选一张交给使用者 → 另一张二选一。

    两段搬牌各带帧内游标（``given`` / ``done``）：搬牌会内联派发"失去牌 / 获得牌"一类钩子，
    挂起后的续跑既不重做也不漏做。``deck_top`` 档**没有搬牌**——那一张本来就在牌堆顶上
    （另一张被取走之后它就是顶），与【涯角】"放回牌堆顶"同一个落点。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    trigger = int(frame.data[MATCH_ACTOR_KEY])
    user = frame.data.get("source")
    if user is None:
        return None
    seen_key, given_key, leftover_key, done_key = _congtao_keys(trigger)
    if frame.data.get(done_key):
        return None
    seen: tuple[CardRef, ...] | None = frame.data.get(seen_key)
    if seen is None:
        watched = host.need_deck_cards(frame, CONGTAO_COUNT)
        if watched is None:
            # 两堆合计不足两张 ⇒ ``both_decks_empty`` 平局并终止（R3）；不再选牌 / 给牌。
            return None
        seen = watched
        frame.data[seen_key] = seen
    if not seen:
        return None
    picked_id = frame.data.get(given_key)
    if picked_id is None:
        picked = host.ask_selection(
            frame,
            owner=_ASK_CONGTAO_PICK,
            key=f"congtao:pick:{trigger}",
            actor=owner,
            timing=Timing.USE_BECOME_TARGET,
            spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
            build_face=lambda: (
                tuple(Slot(ref=ZoneRef(Zone.HAND, owner), card=item) for item in seen),
                tuple(item.card_id for item in seen),
            ),
            revealed=seen,
        )
        if host.suspended(picked):
            return "stay"
        if not picked:
            return None
        picked_id = int(picked[0])
        frame.data[given_key] = picked_id
        control = host.move_in_frame(
            frame,
            (state.card(picked_id),),
            to_zone=ZoneRef(Zone.HAND, int(user)),
            reason=MoveReason.PUT,
            owner=int(user),
            actor=owner,
        )
        if control == "stay":
            return "stay"
    leftover = tuple(card for card in seen if card.card_id != int(picked_id))
    if not leftover:
        # 没有"另一张"：这一段就是收尾（计数在收尾处落位，见下）。
        _congtao_settle(state, owner, frame, done_key)
        return None
    rest = leftover[0]
    choice = frame.data.get(leftover_key)
    if choice is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.USE_BECOME_TARGET,
            skill_id=f"congtao:leftover:{trigger}",
            options=_CONGTAO_OPTIONS,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        choice = str(answer.choice)
        frame.data[leftover_key] = choice
    if choice == _CONGTAO_OPTION_DISCARD:
        control = host.move_in_frame(
            frame,
            (rest,),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    _congtao_settle(state, owner, frame, done_key)
    return None


# ---------------------------------------------------------------------------
# 张角移动版【雷击】（feng-zhangjiao 票 01）——触发技：使用 / 打出【闪】→ 判定 → ♠ 造伤
#
# 牌面（官方移动版张角页，逐字）：「当你使用或打出【闪】时，你可以令一名角色进行一次判定，
# 若结果为♠️，你对其造成2点雷电伤害。」
#
# 与【涯角】同一姿态：**两条钩子**（`USE_ON_USE` + `PLAY_ON_PLAY`）共用同一个条件与主体
# （牌面写「使用**或**打出」，规则 L1919 明写打出侧可发动【雷击】）。与【刚烈】同一范式：
# 判定 → 读花色 → 压 DAMAGE 子帧（判定牌回写在 `SKILL_JUDGMENT_CARD_KEY`，逐段游标续跑）。
# ---------------------------------------------------------------------------

LEIJI = hero_skill_id("zhangjiao_mobile", "leiji")
"""张角移动版【雷击】的全限定技能 id。"""

LEIJI_DAMAGE = 2
"""「2点雷电伤害」：**一个**伤害事件里的 2 点（不是两次 1 点；默认读法（三））。"""

_LEIJI_JUDGED_KEY = "leiji_judged"
"""帧私有：这一次发动已经压过判定帧（续跑不重开判定）。"""

_LEIJI_SEAT_KEY = "leiji_seat"
"""帧私有：被选中的**被判定者**（同时也是伤害目标；"其"= 该角色）。"""

_LEIJI_SUIT_KEY = "leiji_suit"
"""帧私有：判定牌的花色（判定期间读不出，回写后定格，续跑不重读）。"""

_LEIJI_DONE_KEY = "leiji_done"
"""帧私有：这次发动已经结算完（压伤害子帧之前落，出栈后重入直接收尾）。"""


def _leiji_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**持有者自己**使用 / 打出的牌是【闪】（不回看区域与"回合外"）。

    牌面没有"手牌"字样 ⇒ 【八卦阵】的虚拟【闪】、转化【闪】照常触发；
    「使用**或**打出」由两条钩子各接一半（同一张【闪】只会走其中一条）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    return card is not None and card.type == DODGE_RESPONSE_CARD


def _leiji_pool(
    host_state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """判定对象池：**全部存活角色（含张角自己）**——「一名角色」按默认读法（二）①。

    槽位恒非空（至少持有者自己活着），故不会出现"没有候选的询问"。
    """
    del frame, owner, chosen
    return tuple(player.seat for player in host_state.players if player.alive)


def _leiji_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：判定 → ♠ 则对**被判定者**造成 2 点雷电伤害（来源 = 张角、无渠道牌）。

    三段游标（同【刚烈】）：``leiji_judged`` → ``leiji_suit`` → ``leiji_done``。伤害压成
    ``DAMAGE`` 子帧（``nature = THUNDER``、``chain = False`` ⇒ 照常参与铁索传导）。
    """
    owner = frame.data["skill_owner"]
    if frame.data.get(_LEIJI_DONE_KEY):
        return None
    if not frame.data.get(_LEIJI_JUDGED_KEY):
        seat = next(iter(int(value) for value in answers.get("seat", ())), None)
        if seat is None:
            return None
        frame.data[_LEIJI_JUDGED_KEY] = True
        frame.data[_LEIJI_SEAT_KEY] = seat
        host.open_skill_judgment(frame, seat, LEIJI)
        return "stay"
    if _LEIJI_SUIT_KEY not in frame.data:
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        frame.data.pop("skill_result", None)
        frame.data[_LEIJI_SUIT_KEY] = None if judge_card is None else judge_card.suit
    if frame.data[_LEIJI_SUIT_KEY] != Suit.SPADE.value:
        frame.data[_LEIJI_DONE_KEY] = True
        return None
    frame.data[_LEIJI_DONE_KEY] = True
    target = int(frame.data[_LEIJI_SEAT_KEY])
    host.push_frame(
        FrameKind.DAMAGE,
        {
            "source": owner,
            "targets": (target,),
            # 这次伤害不是任何一张牌造成的：渠道牌恒 ``None``（不能继承那张【闪】）。
            "card": None,
            "channel": None,
            "use_timing": frame.data.get("use_timing"),
            "target": target,
            "nature": DamageNature.THUNDER,
            "chain": False,
            "amount": LEIJI_DAMAGE,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return "stay"


LEIJI_FLOW = SkillFlow(
    name="leiji",
    # 「已发动就必须选一人」：`optional=False` ⇒ 座位步**不带 `Pass`**（票 01 §1.5 的兜底行）。
    steps=(PickSeats(lo=1, hi=1, pool=_leiji_pool, optional=False, key="seat"),),
    effect=_leiji_effect,
)
"""【雷击】的一步流水线：选一名角色（含自己）→ 判定 → ♠ 造 2 点雷电伤害。"""


# ---------------------------------------------------------------------------
# 界张角移动版【雷击】（jie-feng-batch2 票 02）——目标改成**其他角色**，♣ 走第二分支
#
# 牌面（用户 `D:\\SGS_HEROS\\界限突破-风包\\界张角\\技能.txt` L12，逐字）：
#   当你使用或打出【闪】时，你可以令一名**其他**角色进行一次判定，若结果为♠️，你对其
#   造成2点雷电伤害；♣️，你回复1点体力并对其造成1点雷电伤害。
#
# 与移动版【雷击】（feng-zhangjiao 票 01）的差别（A4 的显式区分）：目标池**不含自己**；
# ♠ 仍是"一次 2 点雷电伤害"；**♣ 是第二分支**——张角先回复 1 点（满体力不回复），
# 再对被判定者造成 1 点雷电伤害；♥ / ♦ 零副作用。
# ---------------------------------------------------------------------------

JIE_LEIJI = hero_skill_id("jie_zhangjiao_mobile", "leiji")
"""界张角移动版【雷击】的全限定技能 id。"""

JIE_LEIJI_SPADE_DAMAGE = 2
"""「你对其造成2点雷电伤害」：**一个**伤害事件里的 2 点（与移动版同值）。"""

JIE_LEIJI_CLUB_DAMAGE = 1
"""♣ 分支的伤害：1 点（在回复之后）。"""

_JIE_LEIJI_JUDGED_KEY = "jie_leiji_judged"
"""帧私有：这一次发动已经压过判定帧（续跑不重开判定）。"""

_JIE_LEIJI_SEAT_KEY = "jie_leiji_seat"
"""帧私有：被选中的**被判定者**（同时也是伤害目标；"其"= 该角色）。"""

_JIE_LEIJI_SUIT_KEY = "jie_leiji_suit"
"""帧私有：判定牌的花色（判定期间读不出，回写后定格，续跑不重读）。"""

_JIE_LEIJI_RECOVERED_KEY = "jie_leiji_recovered"
"""帧私有：♣ 的回复段已经处理过（满体力没压帧也算处理过）。"""

_JIE_LEIJI_DAMAGED_KEY = "jie_leiji_damaged"
"""帧私有：这次发动的伤害段已经压过子帧（续跑不重复造伤）。"""

_JIE_LEIJI_DONE_KEY = "jie_leiji_done"
"""帧私有：这次发动已经结算完（重入直接收尾）。"""


def _jie_leiji_pool(
    host_state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """判定对象池：**其他**存活角色（「一名其他角色」⇒ 不含张角自己，账本 L776②）。"""
    del frame, chosen
    return tuple(
        player.seat
        for player in host_state.players
        if player.alive and player.seat != owner
    )


def _jie_leiji_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：判定 → 按花色分两支（♠ 2 点 / ♣ 回复 1 点 + 1 点 / ♥♦ 无效果）。"""
    owner = frame.data["skill_owner"]
    if frame.data.get(_JIE_LEIJI_DONE_KEY):
        return None
    if not frame.data.get(_JIE_LEIJI_JUDGED_KEY):
        seat = next(iter(int(value) for value in answers.get("seat", ())), None)
        if seat is None:
            return None
        frame.data[_JIE_LEIJI_JUDGED_KEY] = True
        frame.data[_JIE_LEIJI_SEAT_KEY] = seat
        host.open_skill_judgment(frame, seat, JIE_LEIJI)
        return "stay"
    if _JIE_LEIJI_SUIT_KEY not in frame.data:
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        frame.data.pop("skill_result", None)
        frame.data[_JIE_LEIJI_SUIT_KEY] = None if judge_card is None else judge_card.suit
    suit = frame.data[_JIE_LEIJI_SUIT_KEY]
    target = int(frame.data[_JIE_LEIJI_SEAT_KEY])
    if suit == Suit.CLUB.value and not frame.data.get(_JIE_LEIJI_RECOVERED_KEY):
        frame.data[_JIE_LEIJI_RECOVERED_KEY] = True
        player = host.state.player(owner)
        if player.hp < player.hp_max:
            host.push_frame(
                FrameKind.RECOVER,
                {
                    "source": owner,
                    "targets": (owner,),
                    "card": None,
                    "use_timing": frame.data.get("use_timing"),
                    "amount": 1,
                },
                timing=Timing.RECOVER_VALUE,
            )
            return "stay"
    if suit in (Suit.SPADE.value, Suit.CLUB.value) and not frame.data.get(
        _JIE_LEIJI_DAMAGED_KEY
    ):
        frame.data[_JIE_LEIJI_DAMAGED_KEY] = True
        amount = (
            JIE_LEIJI_SPADE_DAMAGE
            if suit == Suit.SPADE.value
            else JIE_LEIJI_CLUB_DAMAGE
        )
        host.push_frame(
            FrameKind.DAMAGE,
            {
                "source": owner,
                "targets": (target,),
                "card": None,
                "channel": None,
                "use_timing": frame.data.get("use_timing"),
                "target": target,
                "nature": DamageNature.THUNDER,
                "chain": False,
                "amount": amount,
            },
            timing=Timing.DAMAGE_DEAL,
        )
        return "stay"
    frame.data[_JIE_LEIJI_DONE_KEY] = True
    return None


JIE_LEIJI_FLOW = SkillFlow(
    name="jie_leiji",
    steps=(
        PickSeats(lo=1, hi=1, pool=_jie_leiji_pool, optional=False, key="seat"),
    ),
    effect=_jie_leiji_effect,
)
"""【雷击】（界版）的一步流水线：选一名**其他**角色 → 判定 → 按花色分两支。"""


def _jie_leiji_hooks() -> tuple[Hook, Hook]:
    """使用 / 打出两条钩子（条件与移动版逐字相同，流水线不同）。"""
    return (
        Hook(Timing.USE_ON_USE, condition=_leiji_condition, flow=JIE_LEIJI_FLOW),
        Hook(Timing.PLAY_ON_PLAY, condition=_leiji_condition, flow=JIE_LEIJI_FLOW),
    )


def _leiji_hooks() -> tuple[Hook, Hook]:
    """使用 / 打出两条钩子（同一条件、同一流水线；与【涯角】同形）。"""
    return (
        Hook(Timing.USE_ON_USE, condition=_leiji_condition, flow=LEIJI_FLOW),
        Hook(Timing.PLAY_ON_PLAY, condition=_leiji_condition, flow=LEIJI_FLOW),
    )


# ---------------------------------------------------------------------------
# 骆统【勤政】（shiji-zhi-luotong-chenzhen 票 01；用户 2026-11-14 一次签 Q1–Q6）
#
# 牌面（`/mnt/d/SGS_HEROS/始计篇-智包/骆统/技能.txt`，逐字）：
#   锁定技，当你使用或打出一张牌时，根据X的值（X为你本局游戏使用或打出牌的张数），
#   随机获得牌堆中一张对应的牌：3的倍数，【杀】或【闪】；5的倍数，【桃】或【酒】；
#   8的倍数，【无中生有】或【决斗】。
#
# 两件框架件由票 03 先行落地（E2：写点在**全牌入口**、随机源只许住 `engine/rng.py`）：
# X = `Player.used_or_played_ever`（两个入口各 +1、**含**当前这一张 = Q1 = A），
# 取牌 = `Engine.take_named_card_from_deck`（专用 `deck_search` 子流 = Q4 = A「均匀随机」）。
# 本模块只做业务层：两条钩子 + 档位表 + 取牌调用。
# ---------------------------------------------------------------------------

LUOTONG = "luotong"
"""骆统（吴 / 男 / 4 体力 / 始计篇-智包）的武将 id。"""

QINZHENG = hero_skill_id(LUOTONG, "qinzheng")
"""【勤政】的全限定技能 id（``hero.luotong.qinzheng``）。"""


class QinzhengTier(NamedTuple):
    """【勤政】的一档：``X % multiple == 0`` 时从牌堆取一张 ``names`` 里的牌。

    档位**有序**（3 → 5 → 8）：多档同时命中时按这个顺序逐档结算（Q2 = A 只裁"每档各拿
    1 张"，次序是验收时定下的读法，见 `06` §5.20）。
    """

    multiple: int
    names: tuple[str, ...]


_QINZHENG_FIXED_TIERS: tuple[QinzhengTier, ...] = (
    QinzhengTier(5, ("桃", "酒")),
    QinzhengTier(8, ("无中生有", "决斗")),
)
"""5 / 8 的倍数两档的**牌名集合**（牌面逐字）；3 的倍数那一档在 :func:`_qinzheng_tiers` 里
派生（【杀】按**族**判、牌名从当前内容包取）——手抄「火杀 / 雷杀」白名单就是 M5 05b
那两次错型的重演。
"""

_QINZHENG_TIERS_KEY = "qinzheng:tiers"
"""帧私有：这一次发动**命中了哪几档**（触发时按 X 现算一次，重入不重算）。

X 是**动态量、每次取值现算**（默认读法（二）⑤），但一次发动的"命中哪几档"必须定格：
挂起续跑发生在效果结算途中，重算会把"跑了一半的档位表"换成另一个。本键把命中集合
钉在触发那一刻；重入只按它续跑。
"""

_QINZHENG_SETTLED_KEY = "qinzheng:settled"
"""帧私有：命中档里**已经结算过**哪几个（重入从下一个续跑，不重复取牌）。

``take_named_card_from_deck`` **不幂等**（每调一次抽一次签、搬一张牌，见该入口的
docstring）⇒ 同一帧上再跑一遍回调绝不能重取（`CODING_STANDARDS.md` §3；先例 = 【集智】的
``_DRAWN_KEY``）。**存"哪一档已结算"而不是"取到哪张牌"**：重入时唯一要回答的是"这一档
还要不要调入口"，而"同一次搬牌不重放"由 :meth:`Engine.move_in_frame` 的 ``_OPERATION_CURSOR``
自己认（票 03 的口径 = "别重调入口"；牌面事实没有第二个读者，存它就是死数据）。
"""


def _qinzheng_tiers(state: GameState) -> tuple[QinzhengTier, ...]:
    """X 的倍数档 → 这一档能取的**牌名集合**（结算顺序 = 3 → 5 → 8）。

    3 的倍数那一档 = 【杀】**族** + 【闪】。族判据读行为表（
    :func:`~sgs.effects.is_slash`）而不是抄牌名：规则 §5.4 L587–L589（【火杀】=
    「造成火焰伤害的【杀】」；「属性【杀】在作为【杀】使用或打出时，与普通【杀】的
    作用完全相同」）⇒ 属性杀是【杀】。牌名从**当前内容包**派生（将来新增属性杀自动
    并入），与 ``tests/test_card_family_sites.py`` 立的"别只认普通【杀】"同一条纪律。
    其余两档是牌面逐字（5 的倍数 = 【桃】/【酒】；8 的倍数 = 【无中生有】/【决斗】）。
    """
    slash_names: list[str] = []
    for card in state.cards:
        if is_slash(behavior_for(card)) and card.name not in slash_names:
            slash_names.append(card.name)
    return (QinzhengTier(3, (*slash_names, "闪")), *_QINZHENG_FIXED_TIERS)


def _qinzheng_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**持有者自己**使用 / 打出的这张牌——不看区域、不看回合、不看牌名。

    牌面写「当你使用或打出一张牌时」，没有「回合 / 阶段 / 手牌 / 某牌」任何限定 ⇒
    别人的回合里响应打出的【闪】、装备区的牌、转化产物、纯虚拟牌（视为使用）全算
    （默认读法（一）④ + 账本 L965）。判据与 :func:`_leiji_condition` 同一条口径：
    **只自校 ``source == owner``**。「使用**或**打出」由两条钩子各接一半，同一张牌只会走
    其中一条（``Engine.start_use`` 与 ``:play_card`` 是互斥的两个入口）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _qinzheng(host: Any, frame: Frame) -> Any:
    """提交点：每命中一档从牌堆取一张对应牌名（3 → 5 → 8 的顺序）。

    - X = ``Player.used_or_played_ever``，**含**当前这一张（Q1 = A：写点就在两个全牌入口
      里，钩子派发时已经 +1）；
    - 多档同时命中时**每档各拿 1 张**（Q2 = A；X=15 拿 2 张、X=120 拿 3 张）；
    - 牌堆里没有对应牌名的那一档**该次不发生**（Q3 = A：请求返回空元组、不落记录、不消耗
      随机位；不洗牌堆、不取弃牌堆、不判平局）。取牌走 ``Engine.request_named_cards`` 的
      **单区**请求（``zones=(Zone.DECK,)``）——只统一"不足"的私有反馈（F1），搜索面仍是
      纯牌堆（FW02：不许给原本只查牌堆的技能加弃牌堆兜底）。

    **压子帧 = 让出**（`CODING_STANDARDS.md` §3.1）：搬牌经 :meth:`Engine.move_in_frame`
    内联派发「获得牌后」钩子（【清俭】一类），它可能提问或压子帧——而
    ``take_named_card_from_deck`` 的返回值只给牌面事实（挂起由 ``_flush_pending_move``
    接管）。故**这一档取完就让出**：``return "stay"``，剩下的档留到续跑里做，子帧先结算。
    游标在取牌**之前**落，续跑读它跳过已经结算过的档（否则同一帧会重取）。

    **公告**（bug-batch 票 06 / R5-④ / Q10）：每**成功取到**一档牌就调一次
    :meth:`~sgs.engine.Engine.announce_skill` ⇒ X=120（3 / 5 / 8 三档全命中）时公告 3 次。
    判据是"可见效果发生了"，不是"这条锁定技被派发过"：X=4 一档都不命中 ⇒ 一次都不公告。
    定位在请求**之后**且只在真取到牌时（Q3 的"该档不发生"没有可见效果）；游标已先落，
    重入跳过这一档 ⇒ 不会重复公告。
    """
    owner = int(frame.data["skill_owner"])
    tiers = _qinzheng_tiers(host.state)
    hit = frame.data.get(_QINZHENG_TIERS_KEY)
    if hit is None:
        x = host.state.player(owner).used_or_played_ever
        hit = tuple(index for index, tier in enumerate(tiers) if x % tier.multiple == 0)
        frame.data[_QINZHENG_TIERS_KEY] = hit
    settled = [int(index) for index in frame.data.get(_QINZHENG_SETTLED_KEY, ())]
    for index in hit:
        if index in settled:
            continue
        settled.append(index)
        frame.data[_QINZHENG_SETTLED_KEY] = tuple(settled)
        taken = host.request_named_cards(
            frame,
            NamedCardRequest(
                names=tiers[index].names,
                zones=(Zone.DECK,),
                to_seat=owner,
            ),
        )
        if taken:
            # 表现层专用、不进记录流（与引擎的发动缓冲同一姿态）；测试替身没有这条入口
            # 时静默跳过（判据仍由记录流 / 状态钉住）。
            announce = getattr(host, "announce_skill", None)
            if announce is not None:
                announce(owner, QINZHENG)
        if len(settled) < len(hit):
            return "stay"
    return None


def use_after_skill_definitions() -> tuple[SkillDef, ...]:
    """U 族全部技能的 :class:`~sgs.skills.catalog.SkillDef`（【勤政】是唯一 ``locked=True``
    的一条：锁定技不问"是否发动"，效果直接跑回调）。

    标准 / 界**各自一条触发条件**，因为两版牌面不同：§九 L1013 的标准版只排除延时类
    （转化锦囊照常触发），§十九 L2120–L2121 的界版只排除转化牌（延时类照常触发）：
    :func:`_jizhi_eligible` 的两个开关各传一个。提交点仍各一条零步流水线：界版只多
    "基本牌弃置换 +1"一段。

    【从讨】挂 ``USE_BECOME_TARGET``，``per_round_limit`` 置真让轮次变化进记录流
    置真让轮次变化进记录流（账本 L754 的"轮"口径只给带每轮限次的技能用）。
    """
    return (
        SkillDef(
            skill_id=CONGTAO,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.USE_BECOME_TARGET,
                    condition=_congtao_condition,
                    handler=_congtao,
                ),
            ),
            per_round_limit=True,
            # 用户 2026-12-13（jie-huo-pangde 票 01）：描述补「一名」——牌面说的是"一名角色
            # 成为目标时"，粒度 = 每名目标各一次（行为本来如此，只改描述，不动代码）。
            requirement=(
                "每轮限2次：当你攻击范围内的一名其他角色成为【杀】的目标时，可以观看牌堆顶"
                "两张牌，将其中一张交给【杀】的使用者，另一张置入弃牌堆或放回牌堆顶"
            ),
        ),
        SkillDef(
            skill_id=JIZHI,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(Hook(Timing.USE_ON_USE, condition=_jizhi_condition, flow=JIZHI_FLOW),),
            requirement="使用非延时类锦囊牌时，摸一张牌（转化锦囊也算）",
        ),
        # 沮授【渐营】（一将成名-2014；jushou-lusu 票 01）：同一时机、换判据（"上一张牌"
        # 而非牌型），比较的两侧都来自**本阶段自己的使用**（座位事实）。
        SkillDef(
            skill_id=JIANYING,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(Timing.USE_ON_USE, condition=_jianying_condition, flow=JIANYING_FLOW),
            ),
            requirement=(
                "当你于你的出牌阶段内使用与上一张点数或花色相同的牌时，你可以摸一张牌"
            ),
            # skill-display 票 04：座位常驻标签「渐营 + 本阶段上一张使用牌的点数 / 花色」。
            # 界沮授移动版那一条（`_JIE_JIANYING`）挂**同一个**登记构造器 ⇒ 两条读法一份。
            badge=BadgeKind.WINDOW,
        ),
        SkillDef(
            skill_id=JIE_JIZHI,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.USE_ON_USE,
                    condition=_jie_jizhi_condition,
                    flow=JIE_JIZHI_FLOW,
                ),
            ),
            requirement=(
                "使用非转化的锦囊牌时摸一张牌（延时类也算）；若此牌为基本牌，你可以弃置"
                "此牌，令你本回合的手牌上限 +1"
            ),
        ),
        SkillDef(
            skill_id=YAJIAO,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=_yajiao_hooks(),
            requirement=(
                "当你于回合外使用或打出手牌时，可以亮出牌堆顶一张牌：类别相同则交给一名"
                "角色或放回牌堆顶；否则可以弃置一名攻击范围内包含你的其他角色区域里的一张"
                "牌，并将亮出的牌放回牌堆顶"
            ),
        ),
        # 张角移动版【雷击】（feng-zhangjiao 票 01）：使用 / 打出【闪】→ 判定 → ♠ 2 点雷电。
        SkillDef(
            skill_id=LEIJI,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=_leiji_hooks(),
            requirement=(
                "当你使用或打出【闪】时，你可以令一名角色进行一次判定，若结果为♠️，"
                "你对其造成2点雷电伤害"
            ),
            step_requirements={"seat": "选择一名角色进行判定"},
        ),
        # 界张角移动版【雷击】（jie-feng-batch2 票 02）：目标 = 其他角色；♠ 2 点 / ♣ 回复 1 + 1 点。
        SkillDef(
            skill_id=JIE_LEIJI,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=_jie_leiji_hooks(),
            requirement=(
                "当你使用或打出【闪】时，你可以令一名其他角色进行一次判定，若结果为♠️，"
                "你对其造成2点雷电伤害；♣️，你回复1点体力并对其造成1点雷电伤害。"
            ),
            step_requirements={"seat": "选择一名其他角色进行判定"},
        ),
        # 骆统【勤政】（shiji-zhi-luotong-chenzhen 票 01）：锁定技 + 使用 / 打出双钩子——
        # 整局张数 X 的 3 / 5 / 8 倍数各取一张对应牌名的牌（X 与取牌都来自框架票 03）。
        SkillDef(
            skill_id=QINZHENG,
            # 牌面写「锁定技」⇒ 不问"是否发动"，派发环的 forced 分支直接跑回调
            # （`shapes.md` §2 第 1 行的锁定技变体注：效果与零步同形、不必造 `SkillFlow`）。
            locked=True,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                # 两条触发钩子都是**簿记段**（bug-batch 票 06 / R5）：它们只负责"按 X 取牌"
                # 这件事本身，没有可发动的形态 ⇒ 标 `bookkeeping=True`（候选级静默，也不
                # 撑起任何顺序面）。**公告**由 handler 按"成功取到一档"调 `announce_skill`
                # 现数（Q10 = 飘多次），不由候选级公告代替。
                Hook(
                    Timing.USE_ON_USE,
                    condition=_qinzheng_condition,
                    handler=_qinzheng,
                    forced=True,
                    bookkeeping=True,
                ),
                Hook(
                    Timing.PLAY_ON_PLAY,
                    condition=_qinzheng_condition,
                    handler=_qinzheng,
                    forced=True,
                    bookkeeping=True,
                ),
            ),
            requirement=(
                "锁定技，当你使用或打出一张牌时，根据X的值（X为你本局游戏使用或打出"
                "牌的张数），随机获得牌堆中一张对应的牌：3的倍数，【杀】或【闪】；"
                "5的倍数，【桃】或【酒】；8的倍数，【无中生有】或【决斗】。"
            ),
            # skill-display 票 03：座位卡上常驻「勤政 X」（X = 本局使用 / 打出张数）。
            # 声明只带"哪一档组件"，数据由投影侧登记表直读 ``Player.used_or_played_ever``。
            badge=BadgeKind.WINDOW,
        ),
    )

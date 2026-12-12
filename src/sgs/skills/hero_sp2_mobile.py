"""SP武将组2·移动版：诸葛恪移动版（sp2-zhugeke 票 01）的【傲才】【黩武】。

牌面（素材盘 `D:\\SGS_HEROS\\SP武将组2\\诸葛恪\\技能.txt` = 移动版 WIKI「经典」技能栏，逐字）：

    傲才：你的回合外，当你需要使用或打出基本牌时，你可以观看牌堆顶的两张牌，
          并可以使用或打出其中的基本牌。
    黩武：出牌阶段，你可以选择你攻击范围内的一名其他角色并弃置X张牌（X为该角色的体力值），
          对其造成1点伤害。若其因此进入濒死状态，此次濒死结算结束后，你失去1点体力
          且你本回合不能再发动此技能。

读法 / 形状 / 边界的完整推导见 `.scratch/sp2-zhugeke/issues/01-zhugeke.md`（用户 2026-12-17
签 Q1–Q9）。两处与"常见印象"不同的落点：

- **傲才 = 提供者**（`shapes.md` §1 第 5 种原语）：它在**九扇"需要基本牌"窗口**里各给一次
  机会；观看取自 `need_deck_cards`（两堆不足 ⇒ 平局），选择面是**亮牌弹窗**（`ZoneRef(DECK)`
  槽 + `revealed`，只下发应答者）。**不用** `SkillDef.deck_top`：那是"常驻可见 / 可当手牌用"，
  与「当你需要时」逐次授予的**观看**（`GLOSSARY.md`「观看牌堆顶」）不是一回事。
- **黩武 = A 族 + 手写段机**：`PickSeats` 进流水线（首步恒非空），**恰好 X 张**只能手写
  （`PickCards.lo/hi` 是静态 int）；"因此进入濒死状态"读**事件来历**（`proximate_cause`
  的最近伤害必须是我压的这一帧，且中间那帧 `LIFE_DECREASE` 带 damage 键 ⇒ 排除【绝情】的
  改写）；"本回合不能再发动" = **单技能失效**（`SkillSuppressionPredicate.SELF`），不是
  "本回合已用位"（用户 Q5）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    satisfies_required,
    targets_within_attack_range,
)
from sgs.resolution import Control, Frame
from sgs.state import (
    LIFE_DECREASE_DAMAGE_KEY,
    FrameKind,
    GameState,
    MoveReason,
    SelectionSpec,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
    Slot,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .active import ActiveSkill, _activation_handler, _can_offer
from .catalog import (
    MATCH_OWNER_KEY,
    Hook,
    ProviderWindows,
    SkillDef,
)
from .flow import FlowAnswers, PickSeats, SkillFlow

__all__ = [
    "AOCAI",
    "AOCAI_PROVIDER_WINDOWS",
    "DUWU",
    "DUWU_ACTIVATION",
    "DUWU_FLOW",
    "ZHUGECE",
    "aocai_provider",
    "zhugeke_skill_definitions",
]

ZHUGECE = "zhugeke_mobile"
"""诸葛恪**移动版**的武将 id（``heroes.sp2_mobile.json``；吴 / 男 / 3 体力）。"""

AOCAI = hero_skill_id(ZHUGECE, "aocai")
"""【傲才】的全限定技能 id。"""

DUWU = hero_skill_id(ZHUGECE, "duwu")
"""【黩武】的全限定技能 id。"""

_AOCAI_REQUIREMENT = (
    "你的回合外，当你需要使用或打出基本牌时，你可以观看牌堆顶的两张牌，"
    "并可以使用或打出其中的基本牌。"
)

_DUWU_REQUIREMENT = (
    "出牌阶段，你可以选择你攻击范围内的一名其他角色并弃置X张牌（X为该角色的体力值），"
    "对其造成1点伤害。若其因此进入濒死状态，此次濒死结算结束后，你失去1点体力"
    "且你本回合不能再发动此技能。"
)

AOCAI_WATCH_COUNT = 2
"""观看牌堆顶的张数（移动版恒 2；OL 现行多一个"无手牌 ⇒ 四张"的档，Q1 不实现）。"""

# ---------------------------------------------------------------------------
# 傲才：需要牌窗口的提供者
# ---------------------------------------------------------------------------

_ASK_AOCAI_CARD = "hero.zhugeke_mobile.aocai.card"
"""询问位置（手写回调的 :data:`~sgs.skills.flow.AskIdentity`）：观看后的「用其中的哪一张」。"""

_AOCAI_STAGE = "aocai_stage"
"""帧私有：提供者段机的游标（`watch` → `pick` → 收尾）。"""

_AOCAI_SEQ = "aocai_seq"
"""帧私有：本帧里已经展开过几次（**一次展开 = 一次需要牌事件**）。

外层窗口的帧会被多次需要牌事件共用（【无双】的第二张【闪】、多目标【万箭】的逐个目标），
故观看缓存与询问名都按它分桶——否则第二次会读到第一次的答案 / 面。
"""

_AOCAI_WATCHED = "aocai_watched"
"""帧私有：这一次观看的牌（**首跑定格**：`need_deck_cards` 会消耗随机数、还可能重洗）。"""

AOCAI_PROVIDER_WINDOWS = ProviderWindows(
    # 九扇 = 登记表里 `providers=True` 且**要的是基本牌**的窗口。不参与：
    # `nullify`（无懈可击不是基本牌）、`lord_request.*`（登记表 `providers=False`——
    # 求助子窗口不让外部提供者参与，构造期就会被 `ProviderWindows` 拒）。
    keys=(
        "dodge",
        "arrow_barrage",
        "peach",
        "barbarian_invasion",
        "duel",
        "borrowed_sword",
        "luanwu",
        "taoxin",
        "mou_taoxin",
    ),
    can_pay=lambda state, ctx, required: _aocai_can_pay(state, ctx, required),
)
"""【傲才】的提供者窗口声明（账本 §5.66）。

**候选不按牌堆顶的内容收窄**（用户 Q6）：只要不是持有者的回合、这扇窗口要的是基本牌、
两堆还有牌，就列出来 —— 否则按钮的出现 / 消失会把"牌堆顶有没有能用的基本牌"这条隐藏
信息漏给玩家与 AI（`docs/agents/ai-adaptation.md` §3.2）。
"""


def _aocai_can_pay(state: GameState, ctx: ModifierContext, required: str) -> bool:
    """付得起吗：**我的回合外** ∧ 窗口要的是**基本牌** ∧ 两堆还有牌。

    "付得起"在这里没有代价（观看不搬牌），这三条是**合法性**而不是收益判断：
    没有牌可看时开一次询问只会立刻判平局（`need_deck_cards` 的 R3 口径），故不列出来。
    """
    if ctx.owner != ctx.subject:
        return False
    turn_seat = state.turn_seat
    if turn_seat is not None and int(turn_seat) == int(ctx.subject):
        return False
    if card_category(state.pack_id, required) is not Category.BASIC:
        return False
    return bool(state.deck or state.discard)


def _aocai_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``CANDIDATES`` 回调：需要牌时列出一条裸 ``ActivateSkill``（共用件负责三条共有纪律）。"""
    return AOCAI_PROVIDER_WINDOWS.offers(state, ctx, current)


def _aocai_card_serves(
    card: Any, required: str, *, actor: int, dying: int | None
) -> bool:
    """这张牌能不能充当本窗口要的那张牌（牌名闸门 = `satisfies_required` 唯一判据）。

    唯一的放宽与真牌候选同源：求桃窗口里**濒死者本人**的【酒】也算（【酒】声明
    `TargetRule.near_death_self_only`；`effects.actions._peach` 读同一格）。
    """
    if satisfies_required(card, required):
        return True
    return (
        required == "peach"
        and dying is not None
        and int(actor) == int(dying)
        and behavior_for(card).target_rule.near_death_self_only
    )


def _aocai_face(
    host: Any, watched: tuple[Any, ...], required: str, *, actor: int, dying: int | None
) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """观看牌的选择面：只有**能用的**那几张进面（牌堆槽，`revealed` 负责让应答者看见牌面）。"""
    usable = [
        card
        for card in watched
        if _aocai_card_serves(card, required, actor=actor, dying=dying)
    ]
    return (
        tuple(Slot(ref=ZoneRef(Zone.DECK), card=card) for card in usable),
        tuple(int(card.card_id) for card in usable),
    )


def _aocai_dying_seat(frame: Frame) -> int | None:
    """本窗口的濒死者（求桃窗口的承载帧 = `NEAR_DEATH` 帧；其余窗口没有）。"""
    if frame.kind is FrameKind.NEAR_DEATH:
        target = frame.data.get("target")
        return None if target is None else int(target)
    return None


def aocai_provider(host: Any, frame: Frame, actor: int, timing: Timing) -> Control:
    """提供者受理：观看牌堆顶两张 → 选中其中一张能用的基本牌 → 交给窗口。

    两段都用帧内游标（`CODING_STANDARDS.md` §3）：观看**首跑定格**（`need_deck_cards` 可能
    重洗牌堆、消耗随机数），选择面由 `ask_selection` 自己按 `(owner, key)` 缓存 —— 重入既
    不看第二次、也不重问。没有能用的牌 / 答「放弃」⇒ `provider_give_up`（`satisfied=False`，
    一张牌都不动，窗口继续问真牌 / 转化）——这正是"用了不亏"的实现面。

    **一次展开 = 一次需要牌事件**：提供者在**外层窗口的帧**上跑（`_dodge_window` /
    `_peach` / `_respond` 共用同一个 RESOLVE 帧），而同一个帧里可以有**多次**需要牌事件
    （【无双】的两张【闪】、多目标【万箭】的逐个目标）。故游标与询问键都带一个**展开序号**：
    上一次收尾（``done``）之后再进来 = 新事件，清掉观看缓存、序号 +1 —— 否则第二次会读到
    第一次的答案（`ask_selection` 的帧内缓存）并把同一个 `card_id` 再交付一遍。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入）。
    from .lord_request import provider_deliver, provider_give_up, provider_required

    required = provider_required(frame)
    dying = _aocai_dying_seat(frame)
    stage = str(frame.data.get(_AOCAI_STAGE, "watch"))
    if stage == "done":
        # 上一次展开已收尾 ⇒ 这是**新的一次需要牌事件**：清缓存、序号 +1。
        frame.data.pop(_AOCAI_STAGE, None)
        frame.data.pop(_AOCAI_WATCHED, None)
        sequence = int(frame.data.get(_AOCAI_SEQ, 0)) + 1
        frame.data[_AOCAI_SEQ] = sequence
        stage = "watch"
    sequence = int(frame.data.get(_AOCAI_SEQ, 1))

    if stage == "watch":
        watched = frame.data.get(_AOCAI_WATCHED)
        if watched is None:
            cards = host.need_deck_cards(frame, AOCAI_WATCH_COUNT)
            if cards is None:
                # 两堆合计不足 ⇒ 平局已判（R3），这一问不再发生。
                provider_give_up(frame)
                return None
            watched = tuple(cards)
            frame.data[_AOCAI_WATCHED] = watched
        face = _aocai_face(
            host, tuple(watched), required, actor=int(actor), dying=dying
        )
        # 两张里一张能用的都没有时**照样弹观看面**（用户 2026-12-17 窗口 ①）」：两张牌面照旧
        # 下发到 `revealed`，但**选择面为空**（`face=((), ())`）⇒ 两张都点不动、候选里只有
        # `Pass`（右端「放弃」）。这与"根本不发询问"是两种观感：玩家要看得见自己看了什么。
        picked = host.ask_selection(
            frame,
            owner=_ASK_AOCAI_CARD,
            # 询问名带展开序号：同一帧的第二次展开不能用第一次的答案 / 面。
            key=f"aocai:card:{sequence}",
            actor=int(actor),
            timing=timing,
            spec=SelectionSpec(zones=(Zone.DECK,), total=(1, 1), optional=True),
            build_face=(None if not face[1] else (lambda: face)),
            face=((), ()) if not face[1] else None,
            revealed=tuple(watched),
            skill_id=AOCAI,
            ask_when_empty=not face[1],
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked) or not picked:
            frame.data[_AOCAI_STAGE] = "done"
            provider_give_up(frame)
            return None
        frame.data[_AOCAI_STAGE] = "done"
        provider_deliver(frame, host.state.card(int(picked[0])))
        return None

    # 已经收过尾（重复派发 / 第二次展开）：不再出售任何东西。
    provider_give_up(frame)
    return None


# ---------------------------------------------------------------------------
# 黩武：A 族主动技（选座位 → 恰好 X 张牌的代价 → 1 点伤害 → 濒死分支）
# ---------------------------------------------------------------------------

_ASK_DUWU_CARD = "hero.zhugeke_mobile.duwu.card"
"""询问位置：代价的「弃置X张牌」。"""

_DUWU_PICKED = "duwu_picked"
"""帧私有：这次代价选中的牌（重入不重问）。"""

_DUWU_PAID = "duwu_paid"
"""帧私有：代价已经搬走。"""

_DUWU_DAMAGE_PUSHED = "duwu_damage_pushed"
"""帧私有：伤害帧已经压出。"""

_DUWU_MARK = "duwu_of"
"""**伤害帧**上的帧私有标：这一帧是哪个座位的黩武造成的（「因此」的归因锚点）。"""

_DUWU_AFTER_DONE = "duwu_after_done"
"""帧私有（濒死帧）：濒死分支已经收过尾（重入不重结算）。"""


def _duwu_card_count(state: GameState, owner: int) -> int:
    """代价的支付面张数：手牌 + 装备区（默认读法（一）②③；判定区不参与）。"""
    player = state.player(owner)
    return len(player.hand) + len(player.equip)


def _duwu_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池：攻击范围内的一名**其他存活**角色 ∧ `其体力值 ≤ 我的牌数`（X 是代价）。

    用户注 1：「黩武的X是cost，牌不足X时无法发动」⇒ 付不起的目标**不进池**（不是选了
    之后再取消）。体力 0 的存活角色（"不屈"一类，今天无载体）⇒ X = 0 = 「0 张不是合法
    动作」⇒ 同样不进池（与账本 L1379「0 体力不能发动」同姿态）。
    """
    del frame, chosen
    affordable = _duwu_card_count(state, owner)
    return tuple(
        seat
        for seat in targets_within_attack_range(state, owner)
        if seat != owner
        and 1 <= int(state.player(seat).hp) <= affordable
    )


def _duwu_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：自己的出牌阶段 ∧ 攻击范围内至少一名**付得起**的其他存活角色。

    次数位不走 `once_per_phase`：黩武**不是**每回合一次的技能（只在"因此进入濒死"之后
    失效），故这里显式不读阶段位（用户 Q5）。
    """
    from sgs.state import ActivateSkill  # 局部 import：与 A 族声明同源

    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _duwu_targets(state, None, int(ctx.owner), ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _duwu_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：选目标（流水线第 1 步已答）→ 弃置恰好 X 张 → 造成 1 点伤害。

    段游标：`_DUWU_PICKED`（选牌只问一次）/ `_DUWU_PAID`（搬牌只做一次）/ `_DUWU_DAMAGE_PUSHED`
    （伤害帧只压一次）。搬牌会内联派发"失去牌后"（【连营】/【枭姬】一类会提问）并挂起，
    重入既不重问也不重搬（`edge-cases.md` G7）。
    """
    state = host.state
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not seats:
        return None
    target = seats[0]
    if not state.player(owner).alive:
        return None

    picked = frame.data.get(_DUWU_PICKED)
    if picked is None:
        x = int(state.player(target).hp)
        if x <= 0:
            return None
        face = host.selection_face(owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True)
        if not face[1]:
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_DUWU_CARD,
            key=f"duwu:card:{target}",
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP), total=(x, x), optional=True
            ),
            build_face=lambda: face,
            skill_id=DUWU,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer) or not answer:
            # 取消 = 整条作废、零副作用（候选层已保证"付得起"，这里是成本步的通用兜底）。
            return None
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[_DUWU_PICKED] = picked

    if not frame.data.get(_DUWU_PAID):
        control = host.move_in_frame(
            frame,
            state.refs(tuple(picked)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_DUWU_PAID] = True

    if frame.data.get(_DUWU_DAMAGE_PUSHED):
        return None
    if not state.player(owner).alive or not state.player(target).alive:
        return None
    damage = host.push_frame(
        FrameKind.DAMAGE,
        {
            "source": owner,
            "targets": (target,),
            "card": None,
            "use_timing": frame.data.get("use_timing"),
            "target": target,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    # 「因此」的归因锚点：只有**这一帧**带标。被别的技能在本帧 `DAMAGE_DEAL` 里插入的
    # 另一次伤害是另一帧（不带标）⇒ 那一幕濒死不算（用户注 2）。
    damage.data[_DUWU_MARK] = owner
    frame.data[_DUWU_DAMAGE_PUSHED] = True
    return "stay"


def _duwu_caused_the_dying(host: Any, frame: Frame, owner: int) -> bool:
    """这一幕濒死是不是**我这一帧伤害**造成的（用户注 2；账本 §5.66 / §5.67）。

    两条判据：
    1. **最近的同类祖先事件**（`proximate_cause`）必须是打了 `_DUWU_MARK` 的伤害帧
       —— 别的技能在本帧 `DAMAGE_DEAL` 里插入的另一次伤害是更近的伤害帧，故不算；
    2. 中间那帧 `LIFE_DECREASE` 必须带 :data:`~sgs.state.LIFE_DECREASE_DAMAGE_KEY`
       —— 被【绝情】改写成"失去体力"的那条不带它，故也不算。
    """
    damage = host.proximate_cause(frame, FrameKind.DAMAGE)
    if damage is None or int(damage.data.get(_DUWU_MARK, -1)) != owner:
        return False
    life = host.proximate_cause(frame, FrameKind.LIFE_DECREASE)
    if life is None or not life.data.get(LIFE_DECREASE_DAMAGE_KEY):
        return False
    return True


def _duwu_near_death(host: Any, frame: Frame) -> Control:
    """「此次濒死结算结束后」：失去 1 点体力，且**此技能本回合失效**（强制段，不问）。

    与【拒降】/【绝境】的差别只有一处：移动版**没有**「且被救回」，故**不读** `hp > 0`
    —— 目标没救回（阵亡）这一支照样发生（`near_death_after` 先派发时机、后压 `DEATH` 帧）。

    **不 `return "stay"`**：这一时机上还挂着别人的钩子（【拒降】/【绝境】），挂起重入会让
    它们重跑一次。代价与失效在同一趟里落，失去体力那一帧随后结算（可观测差异为零：两者
    互不读取）。
    """
    if frame.data.get(_DUWU_AFTER_DONE):
        return None
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    owner = int(owner)
    if not _duwu_caused_the_dying(host, frame, owner):
        return None
    frame.data[_DUWU_AFTER_DONE] = True
    if not host.state.player(owner).alive:
        return None
    host.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": owner, "source": None, "amount": 1},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    # 「本回合不能再发动此技能」= **单技能失效**（不是本回合已用位）：解析层结构事实，
    # 回合末由 `_clear_turn_effects` 恢复；只挡黩武自己（同座位的傲才不受影响）。
    host.suppress_skills(
        owner,
        DUWU,
        # 承载帧是濒死帧：失效的「施加者」= 黩武自己（`SELF` 档）。
        predicate=SkillSuppressionPredicate.SELF,
        scope=SkillSuppressionScope.TURN,
        frame=frame,
    )
    return None


DUWU_FLOW = SkillFlow(
    name="duwu",
    steps=(
        PickSeats(
            lo=1,
            hi=1,
            pool=_duwu_targets,
            key="seat",
            # 代价在下一步（手写）：取消 = 零副作用，不是"选了目标就必须弃"。
            optional=True,
        ),
    ),
    effect=_duwu_effect,
    # 不是"每回合一次"：失效由技能自己落（濒死分支），不靠阶段位。
    once_per_phase=False,
)
"""【黩武】的流水线：① 选一名付得起的目标 → （手写）弃 X 张 → 1 点伤害 → 濒死分支。"""

_DUWU_DECL = ActiveSkill(
    ZHUGECE,
    "duwu",
    _duwu_offers,
    flow=DUWU_FLOW,
    requirement=_DUWU_REQUIREMENT,
    step_requirements={
        # SELECT_OPTION 读 skill_id 冒号后那段（`duwu:seat` ⇒ `seat`）、
        # SELECT_CARDS 恒读 `card`。
        "seat": "选择你攻击范围内的一名其他角色",
        "card": "弃置X张牌（X为该角色的体力值）",
    },
)
"""【黩武】的 A 族声明（不翻预发动：第二步的张数由第一步现算，清单画不出）。"""

DUWU_ACTIVATION = _activation_handler(_DUWU_DECL)
"""【黩武】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""

_AOCAI_DEF = SkillDef(
    skill_id=AOCAI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _aocai_offers),),
    requirement=_AOCAI_REQUIREMENT,
)
"""【傲才】的声明：一条 ``CANDIDATES``（提供者入口），没有流水线、没有钩子。"""

_DUWU_DEF = SkillDef(
    skill_id=DUWU,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _duwu_offers),),
    requirement=_DUWU_REQUIREMENT,
    step_requirements=dict(_DUWU_DECL.step_requirements or {}),
    # 声明级**发动**流水线：A 族的 `flow` 由 `ACTIVE_SKILLS` 派生，本声明不在那张表里，
    # 故必须挂在定义上才会进 `preactivation.FLOWS`（清单 / 校验 / 预览三条路共用）。
    flow=DUWU_FLOW,
    hooks=(
        Hook(
            Timing.NEAR_DEATH_AFTER,
            _duwu_near_death,
            # 牌面没有「可以」⇒ 强制段（不问"是否发动"）；它不是簿记（真有可见效果：
            # 失去体力 + 本回合失效），故不声明 `bookkeeping`。
            forced=True,
            announce=True,
        ),
    ),
)
"""【黩武】的 ``SkillDef``（与 A 族同一份候选挂点；声明主体仍住 ``_DUWU_DECL``）。"""

ZHUGECE_SKILL_DEFS: tuple[SkillDef, ...] = (_AOCAI_DEF, _DUWU_DEF)
"""诸葛恪移动版的两条技能定义。"""


def zhugeke_skill_definitions() -> tuple[SkillDef, ...]:
    """诸葛恪移动版的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return ZHUGECE_SKILL_DEFS

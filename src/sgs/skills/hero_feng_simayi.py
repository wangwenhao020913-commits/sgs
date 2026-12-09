"""自制包·锋·司马懿（feng-simayi 票 01）：【鹰视】/【锋藏】/【覆朝】/☆【威临】。

数据面住 ``heroes.homebrew.json``（``pack_id = homebrew``）。本模块只有**钩子族**的三条定义
（【鹰视】【锋藏】【覆朝】）；【威临】是 A 族主动技，声明住 :mod:`sgs.skills.active`
（``ActiveSkill("feng_simayi", "weilin", …)``），发动主体与候选住本模块（``active.py`` 只在
A 族那一份里做**惰性 import**，避免 import 期成环）。

牌面（用户 `D:\\SGS_HEROS\\自制包\\锋·司马懿\\技能.txt`，逐字）：

    锋•司马懿 4/4 魏
    【鹰视】：
    ①一级：牌堆顶的牌对你始终可见
      二级：牌堆顶的牌对你始终可见，你可如手牌般使用或打出这张牌
      三级：牌堆顶的两张牌对你始终可见，你可如手牌般使用或打出这些牌
    ②当你受到伤害后，可以失去一点体力上限并升级此技能
    【锋藏】：
    ①每轮开始时，你可以翻面并升级“鹰视”，若如此做，你下次翻面时降级“鹰视”
    ②每轮结束时，若你本轮未使用/打出过手牌，你可以回复1点体力，然后若你有可降级的技能，
      你可以增加一点体力上限并降级你的一个随机技能
    【覆朝】：觉醒技，回合开始时，若你未受伤且受到过伤害且翻面过且体力值为全场最少，
      你失去“锋藏”，然后增加一点体力上限并回复一点体力，然后获得技能“威临”
    ☆威临：限定技，出牌阶段内，你可以选择至多3名其他角色，将牌堆顶等量张牌依次分配给
      这些角色，当这些角色以此法获得牌时，须选择：1.展示自己所有牌，然后将相同颜色的
      所有牌交给你；2.翻面并失去一点体力

用户 2026-12-07 的逐条裁定（Q1–Q22）住 ``.scratch/feng-simayi/issues/01-feng-simayi.md`` §0.5。
本模块只实现**已签的口径**，不另立读法：

- 鹰视①：牌堆顶 N 张**常驻可见**（``SkillDef.deck_top``，票 02 的框架）且可"如手牌般使用 /
  打出"；用掉的那张**从牌堆顶离场、不入手牌**、**不算**使用手牌（Q1 = A）；
- 鹰视②：受到伤害后（逐事件）可失去 1 点体力上限并升级（``DAMAGE_AFTER_TAKE``）；
  **满级照样给候选**（用户 2026-12-07 裁定：减上限不是纯减益，可用来压血 / 维持满血以觉醒，
  此时"升级"零变化、上限照付）；
- 锋藏①：每轮开始时可**翻面（toggle）并升级鹰视**，并武装"下次翻面时降级鹰视"——
  **不含**① 这一次翻面（Q8 = A），含"回合开始前规则性翻回正面"；满级**照样给候选**（Q7）；
- 锋藏②：每轮结束时（``Timing.ROUND_END``，票 03 的框架）两段"可以"：回复 1 点；然后若
  有可降级技能（**当前 level > level_min**，**失效中的也算**，Q6）⇒ 上限 +1 并**随机**
  降级一个（``Engine.random_skill``）；
- 「本轮未使用 / 打出过手牌」按 **Q5 = 技能侧记录**：住本技能的 per-instance 位段，技能
  失效 / 失去 ⇒ 不记录、到时也不发动；
- 覆朝：``TURN_START`` 觉醒（强制），四条件合取（「全场最少」= 存活角色、**并列都算**，
  Q12；「未受伤」= 当前满血，Q13；「翻面过」= 本局至少一次翻面事件，Q14；判定时点 Q15）；
- 威临：用户 Q11 的六步交互（复选座位 → 逐张选牌 → 选人 → 已分配置灰 → 自动提交 →
  逐张交出并**立刻插入**二选一），锚点 = 收到的那张牌、区域 = 手牌 + 装备区（Q9 / Q10）；
  **一人一张的严格配对**（用户 2026-12-07 报障）：牌与座位都不许重复选，已分配过的牌置灰、
  已经拿到牌的角色不再出现在"交给谁"的池里（每一问带序号 ``weilin:assign:<n>``，
  否则 ``ask_seats`` 的帧内答案缓存会让第 2 张牌直接读回第 1 问的答案）。

演出（用户 2026-12-07 追加，同日收口）：使用鹰视牌时 / 鹰视②发动时 / 锋藏①②发动时 / 覆朝觉醒
成功时 / 威临发动时 / 威临令他人二选一之后——**每一处恰好一条**（用户报障"演出两遍"）。

两条通道**只能选一条**，两个都写就是同一次发动飘两遍：

- **可选段**（鹰视②/锋藏①/威临这种"是否发动"经应答的）：接入层从记录流里那条已接受的
  ``ActivateSkill`` 派生一次（``skill_events_after`` 通道 ①）⇒ 声明面**不写** ``Hook.announce``、
  handler 也**不调** ``announce_skill``；
- **强制段**（锋藏②/覆朝觉醒/鹰视牌的纯表现段）：记录流里没有应答 ⇒ 由 handler 在效果真的
  跑完时调 ``announce_skill``（分支级演出），声明面因此**不写** ``Hook.announce``。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import CarrierKind, deck_top_cards
from sgs.skills.catalog import (
    MATCH_OWNER_KEY,
    Hook,
    SkillDef,
    instance_key,
    limited_skill_used,
    mark_limited_skill_used,
    resolve_instances,
    skill_level,
    state_change,
)
from sgs.state import (
    FlippedChangeDelta,
    FrameKind,
    GameState,
    MoveReason,
    SelectionSpec,
    Slot,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

__all__ = [
    "FENG_SIMAYI",
    "YINGSHI",
    "FENGZANG",
    "FUCHAO",
    "WEILIN",
    "feng_simayi_skill_definitions",
    "weilin_offers",
    "weilin_effect",
    "weilin_seat_pool",
]

FENG_SIMAYI = "feng_simayi"
"""锋·司马懿的武将 id（``heroes.homebrew.json`` 的 ``id``）。"""

YINGSHI = hero_skill_id(FENG_SIMAYI, "yingshi")
FENGZANG = hero_skill_id(FENG_SIMAYI, "fengzang")
FUCHAO = hero_skill_id(FENG_SIMAYI, "fuchao")
WEILIN = hero_skill_id(FENG_SIMAYI, "weilin")
"""四条技能的全限定 id（【威临】是 ☆ 技能：数据侧 ``granted_by = fuchao``）。"""

# ---------------------------------------------------------------------------
# 【鹰视】①：牌堆顶可见 / 可用张数（SkillDef.deck_top 的解析器；票 02 的框架）
# ---------------------------------------------------------------------------

YINGSHI_SHAPE: dict[int, tuple[int, int]] = {1: (1, 0), 2: (1, 1), 3: (2, 2)}
"""等级 → ``(可见张数, 可用张数)``（牌面逐字：一级 1/0、二级 1/1、三级 2/2）。"""


def _yingshi_deck_top(state: GameState, seat: int) -> tuple[int, int]:
    """【鹰视】让牌堆顶的几张对我可见 / 可当手牌用——按**当前等级**现算。

    读口由框架取**存活实例**的最大值（失效 / 失去 ⇒ 不调用），故本函数只回答张数；
    纯函数、无副作用（它会被候选生成 / 投影 / AI 视图反复调用）。
    """
    return YINGSHI_SHAPE.get(skill_level(state, seat, YINGSHI), (0, 0))


# ---------------------------------------------------------------------------
# 小工具：per-instance 位段（与《迂难》同姿态：Q5 / Q15 的"技能侧记录"）
#
# **位分配**（``skill_state`` 是**全仓共用**的一个 ``int`` 字段，位段是稀缺资源；
# 总表住 :mod:`sgs.skills.hero_bingshi_shi` 的模块 docstring，既有位段到 101 为止）：
#
# | 位段 | 用途 | 复位点 |
# |---|---|---|
# | 102 | 锋藏「下次翻面时降级」已武装（``_FZ_PENDING``） | 下次翻面消费 / 失去技能 |
# | 103 | ① 自己那一下翻面已排队（``_FZ_OWN_FLIP``） | 认领后作废 |
# | 104 | ① 自己翻到的**面**（``_FZ_OWN_VALUE``） | 同上 |
# | 105..114 | 锋藏②「本轮用 / 打出过手牌」的 ``round + 1`` | 自清（按轮号比） |
# | 115 | 覆朝「本局翻面过」（``_FC_FLIPPED_EVER``） | 整局（实例消失才清） |
#
# **为什么从 102 起、不能图省事用小位**（2026-12-07 用户实机报障）：位 0..5 是 A 族阶段位 /
# 限定技整局位 / 觉醒位 / 每回合已用位，6..22 是【仁德】/【势斩】/【黄天】的座位段，
# 其余到 101 也各有主人；而 :func:`~sgs.skills.catalog.reset_phase_skill_state` 会在**每个**
# 出牌阶段开始时把 :data:`~sgs.skills.catalog._PHASE_STATE_MASK`（= 0..2 + 6..22 + 32..35 +
# 48..50）里的位**对全部实例键**清一遍。锋藏原先占了位 0..2 与 8..17：任意一名角色进入
# 出牌阶段就把"下次翻面降级"和"本轮用手牌"的记录抹掉 ⇒ ① 翻面后永远不降级、② 误判没用手牌。
# 现在三段都落在掩码之外，且 ``reset_turn_skill_state`` / 空段复位一个都碰不到它们。
# ---------------------------------------------------------------------------


def _state_key(state: GameState, seat: int, skill_id: str) -> str | None:
    """``seat`` 的 ``skill_id`` 实例键；没有这条实例 ⇒ ``None``。

    用 ``include_suppressed=True`` 找键：**失效 ≠ 失去**——失效期间不该记录，但恢复后同一份
    位要接着读（与《迂难》的 ``_yunan_state_key`` 同一口径）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            return instance_key(instance)
    return None


def _bits(state: GameState, seat: int, skill_id: str) -> int:
    key = _state_key(state, seat, skill_id)
    if key is None:
        return 0
    return int(state.skill_state.get(key, 0))


def _write_bits(
    state: GameState,
    seat: int,
    skill_id: str,
    *,
    set_mask: int = 0,
    clear_mask: int = 0,
) -> None:
    key = _state_key(state, seat, skill_id)
    if key is None:
        return
    value = int(state.skill_state.get(key, 0))
    state.skill_state[key] = (value & ~clear_mask) | set_mask


def _write_field(
    state: GameState, seat: int, skill_id: str, shift: int, width: int, field: int
) -> None:
    """把位段 ``[shift, shift+width)`` 写成 ``field``（其余位不动）。"""
    key = _state_key(state, seat, skill_id)
    if key is None:
        return
    value = int(state.skill_state.get(key, 0))
    mask = ((1 << width) - 1) << shift
    state.skill_state[key] = (value & ~mask) | ((int(field) << shift) & mask)


def _read_field(state: GameState, seat: int, skill_id: str, shift: int, width: int) -> int:
    return (_bits(state, seat, skill_id) >> shift) & ((1 << width) - 1)


# ---------------------------------------------------------------------------
# 【鹰视】②：受到伤害后，可失去 1 点体力上限并升级
# ---------------------------------------------------------------------------

_YS_PAID = "yingshi_paid"
_YS_UPGRADED = "yingshi_upgraded"


def _yingshi_condition(host: Any, frame: Any) -> bool:
    """**我**受到伤害（``DAMAGE_AFTER_TAKE`` 的 target = 持有者）——**满级照样给候选**。

    用户 2026-12-07 裁定（报障 ⑥）：满级（3 级）也必须能发动——"减少体力上限不是纯减益，
    可以帮助我们维持满血、控制血量全场最低以觉醒（【覆朝】）"。故这里**不判等级**：
    ``upgrade_skill`` 在满级时零变化（:meth:`Engine._shift_skill_level` 的 clamp），
    而"失去 1 点体力上限"照付——这是玩家自己换的收益，不是框架要替他挡的"无收益动作"。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return int(frame.data.get("target", -1)) == int(owner)


def _yingshi_after_damage(host: Any, frame: Any) -> Any:
    """失去 1 点体力上限（``MAXLIFE`` 帧）→ 升级 1 级 → 公告。

    两段各一个帧内游标：上限归 0 会直接死亡（``MAXLIFE`` 帧的 0 档），搬牌 / 上限帧
    都可能挂起，重入既不重做也不漏做。
    """
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_YS_PAID):
        frame.data[_YS_PAID] = True
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
    if not frame.data.get(_YS_UPGRADED):
        frame.data[_YS_UPGRADED] = True
        host.upgrade_skill(frame, owner, YINGSHI, 1)
    # **不在这里公告**（用户 2026-12-07 报障：演出两遍）：这一支是**可选段**，接入层已从
    # 记录流里那条已接受的 ``ActivateSkill`` 派生了一次演出（``skill_events_after`` 通道 ①）。
    return None


def _yingshi_use_announce(host: Any, frame: Any) -> None:
    """『使用鹰视牌时』的演出：从牌堆顶用掉一张（``announce_only`` 的纯表现段）。"""
    owner = int(frame.data["skill_owner"])
    host.announce_skill(
        owner, YINGSHI, tuple(int(seat) for seat in frame.data.get("targets") or ())
    )
    return None


def _yingshi_use_announce_condition(host: Any, frame: Any) -> bool:
    """这一张确实是**牌堆顶可见的那几张之一**（不是普通手牌）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    card = frame.data.get("card")
    if owner is None or card is None:
        return False
    return int(card.card_id) in deck_top_cards(host.state, int(owner))


# ---------------------------------------------------------------------------
# 【锋藏】：每轮开始 / 每轮结束 / 翻面监听 / 本轮手牌簿记
# ---------------------------------------------------------------------------

_FZ_PENDING = 1 << 102
"""「下次翻面时降级鹰视」已武装（等下一次翻面事件）；位 102，见文件头的位分配表。"""

_FZ_OWN_FLIP = 1 << 103
"""① 自己那一下翻面已排队：它**不算**"下次翻面"（Q8 = A），按**值**认领就作废。

实机报障（用户 2026-12-07）：原来"消费**第一个**翻面事件"不看方向——① 自己那一下的
事件若因故晚到 / 被吞，下一次真正的翻面就会被当成"自己的"吃掉，降级永不触发。现在
配上 :data:`_FZ_OWN_VALUE` 按**① 翻到哪一面**认领：值对得上才吃掉，对不上就是"下次翻面"
（**翻过来 / 翻过去都算**，正是牌面的"下次翻面时"）。"""

_FZ_OWN_VALUE = 1 << 104
"""① 自己那一下翻到的面：置位 = 翻成背面朝上；清位 = 翻成正面朝上。"""

_FZ_HAND_SHIFT = 105
_FZ_HAND_WIDTH = 10
"""位段：**本轮**使用 / 打出过手牌时的 ``round + 1``（0 = 本轮没有）。"""


def _fengzang_arm(state: GameState, owner: int, flipped_value: bool) -> None:
    """武装"下次翻面降级"，并记下 **① 自己翻到了哪一面**（按值认领自己那一下）。"""
    _write_bits(
        state,
        owner,
        FENGZANG,
        set_mask=_FZ_PENDING | _FZ_OWN_FLIP | (_FZ_OWN_VALUE if flipped_value else 0),
        clear_mask=0 if flipped_value else _FZ_OWN_VALUE,
    )


def _fengzang_pending(state: GameState, owner: int) -> bool:
    return bool(_bits(state, owner, FENGZANG) & _FZ_PENDING)


def _fengzang_note_hand_use(host: Any, frame: Any) -> None:
    """簿记段：本轮用 / 打出过**手牌**（Q5：技能侧记录；失效 / 失去 ⇒ 不记录）。"""
    owner = int(frame.data["skill_owner"])
    _write_field(
        host.state,
        owner,
        FENGZANG,
        _FZ_HAND_SHIFT,
        _FZ_HAND_WIDTH,
        int(host.state.round) + 1,
    )
    return None


def _fengzang_hand_use_condition(host: Any, frame: Any) -> bool:
    """这一次使用 / 打出的是**手牌**（牌堆顶那几张不算，Q1 = A）。

    派发点在 ``USE_CHOOSE_TARGET``（L4.1，牌还在手里）与 ``PLAY_ON_PLAY``：两处都读**当时
    是否真在手里的实体牌**——用掉牌堆顶那张时它不在手里，故不记；转化牌按**来源牌**判
    （与 ``_uses_hand_card`` 同一口径）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    card = frame.data.get("card")
    if owner is None or card is None:
        return False
    hand = set(host.state.player(int(owner)).hand)
    sources = card.virtual_sources if getattr(card, "is_virtual", False) else (card.card_id,)
    return any(int(card_id) in hand for card_id in sources)


def _fengzang_used_hand_this_round(state: GameState, owner: int) -> bool:
    """本轮是否使用 / 打出过**手牌**（位段 = 发生时的 ``round + 1``；0 = 没有）。"""
    return _read_field(
        state, owner, FENGZANG, _FZ_HAND_SHIFT, _FZ_HAND_WIDTH
    ) == int(state.round) + 1


def _fengzang_round_start_condition(host: Any, frame: Any) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and bool(host.state.player(int(owner)).alive)


def _fengzang_round_start(host: Any, frame: Any) -> Any:
    """①：翻面（toggle）→ 升级鹰视 → 武装"下次翻面降级" → 公告。

    用户口径（Q7 / Q8）：**满级照样给候选**（允许白翻一回合）；① 自己这一下翻面**不算**
    "下次翻面"——排队事件随后由 ``STATE_FLIPPED`` 派发，靠 ``_FZ_OWN_FLIP`` 吃掉它。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    new_value = not state.player(owner).flipped
    host.set_flipped(frame, owner, new_value)
    host.upgrade_skill(frame, owner, YINGSHI, 1)
    _fengzang_arm(state, owner, new_value)
    # **不在这里公告**（用户 2026-12-07 报障：演出两遍）：① 是可选段，接入层已从已接受的
    # ``ActivateSkill`` 派生一次演出。
    return None


def _fengzang_flip_condition(host: Any, frame: Any) -> bool:
    """翻面事件发生在持有者身上，且武装位还在。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    change = state_change(frame)
    if owner is None or not isinstance(change, FlippedChangeDelta):
        return False
    if int(change.seat) != int(owner):
        return False
    return bool(_bits(host.state, int(owner), FENGZANG) & (_FZ_PENDING | _FZ_OWN_FLIP))


def _fengzang_on_flip(host: Any, frame: Any) -> None:
    """翻面监听（强制簿记段）：① 自己那一下作废；**下一次**翻面 ⇒ 降级鹰视 + 公告。"""
    owner = int(frame.data["skill_owner"])
    state = host.state
    bits = _bits(state, owner, FENGZANG)
    if bits & _FZ_OWN_FLIP:
        change = state_change(frame)
        own_down = bool(bits & _FZ_OWN_VALUE)
        if bool(getattr(change, "flipped", own_down)) == own_down:
            # 值对得上 = ① 自己那一下（不算"下次"）；对不上 = 真正的下一次翻面，往下走。
            _write_bits(state, owner, FENGZANG, clear_mask=_FZ_OWN_FLIP | _FZ_OWN_VALUE)
            return None
    if bits & _FZ_PENDING:
        _write_bits(state, owner, FENGZANG, clear_mask=_FZ_PENDING)
        host.downgrade_skill(frame, owner, YINGSHI, 1)
        host.announce_skill(owner, FENGZANG)
    return None


_FZ_HEALED = "fengzang_healed"
_FZ_RAISED = "fengzang_raised"
_FZ_DOWNGRADED = "fengzang_downgraded"


def _fengzang_round_end_condition(host: Any, frame: Any) -> bool:
    """② 的总前提：**本轮**没有使用 / 打出过手牌（Q5 的技能侧记录）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return not _fengzang_used_hand_this_round(host.state, int(owner))


_FZ_HEAL_Q = "恢复体力"
_FZ_HEAL_NO = "不恢复"
_FZ_RAISE_Q = "增加体力上限并降级"
_FZ_RAISE_NO = "跳过"


def _fengzang_round_end(host: Any, frame: Any) -> Any:
    """② 每轮结束：**一次发动、两个分明的小问**（用户 2026-12-07 报障）。

    引擎把同一技能、同一时机上的多条可选钩子收成**一次**"是否发动"面（一个文案），
    故"回血"与"上限 +1 并降级"若各挂一条钩子，玩家看到的是同一个问题、两段效果一起跑。
    这里改成**一条钩子 + 两个小问**，每个小问用中文选项当按钮文本：

    1. 「回复1点体力 / 不回复」；
    2. **只在有可降级技能时**问：「增加1点体力上限并降级一个随机技能 / 不增加」。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    if "fengzang_heal_choice" not in frame.data:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{FENGZANG}:heal",
            options=(_FZ_HEAL_Q, _FZ_HEAL_NO),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
            # 不按已接受的动作读 ``answer.choice``，整段收口。
            return None
        frame.data["fengzang_heal_choice"] = str(answer.choice)
    if frame.data["fengzang_heal_choice"] == _FZ_HEAL_Q and not frame.data.get(_FZ_HEALED):
        frame.data[_FZ_HEALED] = True
        host.push_frame(
            FrameKind.RECOVER,
            {"source": owner, "targets": (owner,), "card": None, "amount": 1},
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    if _downgradable_skills(state, owner):
        if "fengzang_raise_choice" not in frame.data:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=f"{FENGZANG}:raise",
                options=(_FZ_RAISE_Q, _FZ_RAISE_NO),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                # 同上一问：取消不是 Pass / 空选，不加上限、不降级（dead-actor-in-flight 票 01）。
                return None
            frame.data["fengzang_raise_choice"] = str(answer.choice)
        if frame.data["fengzang_raise_choice"] == _FZ_RAISE_Q:
            return _fengzang_downgrade(host, frame)
    host.announce_skill(owner, FENGZANG)
    return None


def _fengzang_heal(host: Any, frame: Any) -> Any:
    """② 第 1 段：回复 1 点体力（满血时回 0，仍可发动——G2 允许浪费）。"""
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_FZ_HEALED):
        frame.data[_FZ_HEALED] = True
        host.push_frame(
            FrameKind.RECOVER,
            {"source": owner, "targets": (owner,), "card": None, "amount": 1},
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    host.announce_skill(owner, FENGZANG)
    return None


def _downgradable_skills(state: GameState, seat: int) -> tuple[str, ...]:
    """可降级的技能：**当前 level > level_min** 的实例（Q6；**失效中的也算**）。

    顺序 = 解析序（确定性 —— ``random_skill`` 的候选顺序不能进随机序列）。
    """
    out: list[str] = []
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner != seat:
            continue
        definition = instance.definition
        if getattr(definition, "level_max", 1) <= getattr(definition, "level_min", 1):
            continue
        if skill_level(state, seat, instance.skill_id) > int(definition.level_min):
            out.append(instance.skill_id)
    return tuple(out)


def _fengzang_downgrade(host: Any, frame: Any) -> Any:
    """② 第 2 段：上限 +1（``MAXLIFE`` 帧）→ **随机**降级一个技能 → 公告。

    **先确认池子非空**（用户 2026-12-07 报障，Q6 的收口）：可降级 = **当前等级 > 最低等级**，
    而最低等级是 **1** ⇒ 只有一级【鹰视】时这一段**整个不发动**（不加上限、不抽随机、不公告）。
    条件函数已经在候选阶段挡了一次，这里再挡一次：条件在派发那一刻求值，handler 可能在
    挂起续跑里晚一拍才跑（同轮里鹰视被降回 1 级 / 失去），那时只按条件放行会**白加上限**。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    if not _downgradable_skills(state, owner):
        return None
    if not frame.data.get(_FZ_RAISED):
        frame.data[_FZ_RAISED] = True
        host.raise_hp_max(owner, 1)
        return "stay"
    if not frame.data.get(_FZ_DOWNGRADED):
        frame.data[_FZ_DOWNGRADED] = True
        chosen = frame.data.get("fengzang_skill")
        if chosen is None:
            # 「随机」由引擎的唯一随机入口抽（重入不重抽：先落帧私有，再降级）。
            chosen = host.random_skill(_downgradable_skills(state, owner))
            frame.data["fengzang_skill"] = chosen
        if chosen is not None:
            host.downgrade_skill(frame, owner, str(chosen), 1)
    host.announce_skill(owner, FENGZANG)
    return None


def _fengzang_downgrade_condition(host: Any, frame: Any) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if _fengzang_used_hand_this_round(host.state, int(owner)):
        return False
    return bool(_downgradable_skills(host.state, int(owner)))


# ---------------------------------------------------------------------------
# 【覆朝】：觉醒（TURN_START，强制）
# ---------------------------------------------------------------------------

_FC_FLIPPED_EVER = 1 << 115
"""「翻面过」：本局至少一次翻面**事件**（Q14；含"回合开始前规则性翻回正面"）。

位 115（见文件头的位分配表）：**整局**作用域，任何相位 / 回合复位都碰不到它——原先放在
位 0（A 族阶段位）会被每个出牌阶段开始时的 `reset_phase_skill_state` 抹掉。"""

_FC_LOST = "fuchao_lost"
_FC_MAX = "fuchao_max"
_FC_HEAL = "fuchao_heal"
_FC_GRANT = "fuchao_grant"


def _fuchao_flip_note(host: Any, frame: Any) -> None:
    """簿记段：记录「翻面过」（Q15 补充："记录在技能侧，技能被无效 / 失去就记录不到"）。"""
    owner = int(frame.data["skill_owner"])
    _write_bits(host.state, owner, FUCHAO, set_mask=_FC_FLIPPED_EVER)
    return None


def _fuchao_condition(host: Any, frame: Any) -> bool:
    """回合开始时，四条件合取（Q12–Q15 的签字口径）。

    - 时机：**自己**的回合开始时（``TURN_START`` 的 ``source`` = 当前回合角色）；
    - 「未受伤」= 当前体力 == 体力上限（Q13 = A）；
    - 「受到过伤害」= ``Player.damage_taken_ever``（引擎既有座位事实）；
    - 「翻面过」= 本技能位段（Q14 = A：本局至少一次翻面事件）；
    - 「体力值为全场最少」= 存活角色里的最小值、**并列都算**（Q12）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if frame.data.get("source") != int(owner):
        return False
    state = host.state
    player = state.player(int(owner))
    if not player.alive or player.hp != player.hp_max:
        return False
    if not player.damage_taken_ever:
        return False
    if not (_bits(state, int(owner), FUCHAO) & _FC_FLIPPED_EVER):
        return False
    lowest = min(state.player(seat).hp for seat in range(len(state.players)) if state.player(seat).alive)
    return player.hp == lowest


def _fuchao_awaken(host: Any, frame: Any) -> Any:
    """觉醒：失去【锋藏】→ 上限 +1 → 回复 1 点 → 获得 ☆【威临】→ 公告。"""
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_FC_LOST):
        frame.data[_FC_LOST] = True
        host.lose_skill(owner, FENGZANG, frame=frame)
    if not frame.data.get(_FC_MAX):
        frame.data[_FC_MAX] = True
        host.raise_hp_max(owner, 1)
        return "stay"
    if not frame.data.get(_FC_HEAL):
        frame.data[_FC_HEAL] = True
        host.push_frame(
            FrameKind.RECOVER,
            {"source": owner, "targets": (owner,), "card": None, "amount": 1},
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    if not frame.data.get(_FC_GRANT):
        frame.data[_FC_GRANT] = True
        host.grant_skill(owner, WEILIN, frame=frame)
    host.announce_skill(owner, FUCHAO)
    return None


# ---------------------------------------------------------------------------
# ☆【威临】：限定技（A 族；声明住 active.py，本模块给候选 + 发动主体）
# ---------------------------------------------------------------------------

_WEILIN_SEATS = "weilin_seats"
"""已选座位（用户 Q11 第 1 步；提交 = 视为发动）。"""

_WEILIN_SEEN = "weilin_seen"
"""牌堆顶的 N 张（``need_deck_cards`` 的观看结果；一次发动内固定）。"""

_WEILIN_ASSIGN = "weilin_assign"
"""已分配：``((card_id, seat), …)``（分配序 = 交出序，Q21 第 1 点 = A）。"""

_WEILIN_PICKING = "weilin_picking"
"""正在分配的那一张（先落帧私有，再问座位——重入不重问）。"""

_WEILIN_GIVEN = "weilin_given"
"""已交出的序号（交出 + 立刻插二选一，Q21 第 2 点）。"""

_WEILIN_CHOICE = "weilin_choice"
"""当前收牌者的二选一答案（一收一个游标）。"""

_WEILIN_GROUPS = "weilin_groups"
"""帧私有：选项①要交出的牌，按**来源区**分组的定格清单（``((ZoneRef, (card_id, …)), …)``）。

手牌 + 装备区是两个区，``move_card`` 只认同一个来源区域 ⇒ 分组逐条搬（用户 2026-12-07
报障：选了①却没交出牌）。定格 = "展示自己所有牌"指的是**那一刻**的牌。
"""

_WEILIN_MOVED = "weilin_moved"
"""帧私有：上面那组分群里**已经搬完**的组数（挂起续跑游标）。"""

_WEILIN_DONE = "weilin_done"
"""当前收牌者的二选一已经结算完（交出下一张）。"""

_WEILIN_OPTIONS: tuple[str, ...] = ("交牌", "翻面")
"""用户 Q11 第 6 步的二选一：1. 展示所有牌、把同色牌交给你；2. 翻面并失去 1 点体力。"""

_ASK_WEILIN_PICK = "hero.feng_simayi.weilin.pick"
"""**询问位置**（``ask_selection`` 的 ``owner=``）：分配循环里"选一张交给谁"的那一步。

`test_ask_points.py` 要求每个 ``ask_selection`` 调用点的 ``owner=`` 静态解析到模块级
``_ASK_*`` **字符串字面量**常量（询问位置逐处唯一，且与 ``key`` 是两件事）。**这里原本写的是
内联的 ``f"{WEILIN}:pick"``**——机制上完全正确（每一轮的身份由 ``key=weilin:pick:<n>``
承担，见用法处那段说明），但那个机械闸只认常量名 ⇒ 2026-12-08 按用户"顺手做掉"提成常量。
``owner`` 只是**帧内缓存**的分桶键（不进记录流、不上界面），故值从
``hero.feng_simayi.weilin:pick`` 变成本常量**不改任何可观测行为**。
"""


def _weilin_can_activate(state: GameState, owner: int) -> bool:
    if limited_skill_used(state, owner, WEILIN):
        return False
    others = [seat for seat in range(len(state.players)) if seat != owner and state.player(seat).alive]
    if not others:
        return False
    return bool(state.deck or state.discard)


def weilin_offers(state: GameState, ctx: Any, current: Any) -> Any:
    """【威临】的候选（骨架恒一条；选座 / 分配 / 交付全在发动后的手写段里问）。

    判据与「发动」两件事分住两处：这里只回答"**此刻能不能点**"（限定技未用 ∧ 有别的存活
    角色 ∧ 牌堆 / 弃牌堆非空），点下去之后的每一步都在 :func:`weilin_effect` 里问。
    """
    from sgs.effects import CandidateScope
    from sgs.state import ActivateSkill

    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    if getattr(ctx, "scope", None) is not CandidateScope.PLAY:
        return current
    if not _weilin_can_activate(state, int(ctx.subject)):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def weilin_seat_pool(state: GameState, owner: int) -> tuple[int, ...]:
    """第 1 步的座位池：**其他存活角色**（「至多 3 名」的上限由流水线步骤声明）。"""
    return tuple(
        seat for seat in range(len(state.players)) if seat != int(owner) and state.player(seat).alive
    )


def _weilin_assign_step(host: Any, frame: Any, owner: int) -> Any:
    """分配循环的一步：选牌（已分配的**置灰**）→ 选人（一人一张，Q20 = A）。

    返回 ``"stay"`` = 挂起；``None`` = 分配完成（或这一问没有合法应答）。
    """
    state = host.state
    seats: tuple[int, ...] = tuple(frame.data[_WEILIN_SEATS])
    seen: tuple[Any, ...] = tuple(frame.data[_WEILIN_SEEN])
    assigned: tuple[tuple[int, int], ...] = tuple(frame.data.get(_WEILIN_ASSIGN, ()))
    used_cards = {int(card_id) for card_id, _seat in assigned}
    used_seats = {int(seat) for _card_id, seat in assigned}
    remaining = tuple(card for card in seen if int(card.card_id) not in used_cards)
    if not remaining:
        return None
    # ---- 选一张（面里铺**全部** N 张，已分配的由 spec.exclude_cards 置灰）------------
    picking = frame.data.get(_WEILIN_PICKING)
    if picking is None:
        banned = tuple(sorted(used_cards))
        spec = SelectionSpec(
            zones=(Zone.HAND,),
            total=(1, 1),
            optional=False,
            exclude_cards=banned or None,
        )
        face_cards = seen
        picked = host.ask_selection(
            frame,
            owner=_ASK_WEILIN_PICK,
            key=f"weilin:pick:{len(assigned)}",
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=spec,
            build_face=lambda: (
                tuple(Slot(ref=ZoneRef(Zone.HAND, owner), card=card) for card in face_cards),
                tuple(int(card.card_id) for card in face_cards),
            ),
            revealed=face_cards,
            skill_id=WEILIN,
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked):
            # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
            # 停止分配（不索引 ``picked[0]``，也不派生交出段）。
            return None
        if not picked:
            return None
        picking = int(picked[0])
        frame.data[_WEILIN_PICKING] = picking
    # ---- 交给谁（只能选还没拿到的座位）----------------------------------------------
    target_pool = tuple(seat for seat in seats if seat not in used_seats)
    if not target_pool:
        return None
    # **每一问都要自己的身份**（用户 2026-12-07 报障：同一角色被分到多张牌）。
    # ``ask_seats`` 的答案按 ``(skill_id, actor, 派发范围)`` 帧内缓存（``_option_answer_key``），
    # 而分配循环里每一次问的都是同一个 ``WEILIN``、同一个 actor、同一个时机 ⇒ 第 2 张牌起
    # 直接读回第 1 问的答案（连问都不问），于是所有牌都落到第一个座位上，且那个缓存答案
    # **绕过了本次 pool 的成员校验**。末尾的 ``:<序号>`` 是缓存键（投影的 ``_step_wording``
    # 会剥掉它，文案仍归 ``assign`` 那一条）。
    answer = host.ask_seats(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=f"{WEILIN}:assign:{len(assigned)}",
        pool=target_pool,
        lo=1,
        hi=1,
        optional=False,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
        # 不分配、不派生交出段。
        return None
    if not answer:
        return None
    if int(answer[0]) not in target_pool:
        # fail-closed 兜底：答案必须落在这一问的池里（一人一张，Q20 = A）。上面那条缓存键
        # 修正之后正常不会走到这里；留着是为了"答案绕过了本问的池"这类回归不许静默成
        # "同一角色拿两张"。
        return None
    frame.data[_WEILIN_ASSIGN] = (*assigned, (int(picking), int(answer[0])))
    frame.data.pop(_WEILIN_PICKING, None)
    return "stay" if len(frame.data[_WEILIN_ASSIGN]) < len(seen) else None


def _weilin_choice_for(host: Any, frame: Any, seat: int, anchor: Any) -> Any:
    """二选一（一收一个；不可放弃）：1. 展示所有牌、同色牌交给你；2. 翻面 + 失去 1 体力。"""
    state = host.state
    player = state.player(seat)
    if _WEILIN_CHOICE not in frame.data:
        answer = host.ask_option(
            frame,
            seat,
            Timing.PHASE_PLAY_IDLE,
            skill_id=WEILIN,
            options=_WEILIN_OPTIONS,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 = 该座位的这一问没有发生（dead-actor-in-flight 票 01）：不读
            # ``answer.choice``、不翻面、不失体力。
            return None
        frame.data[_WEILIN_CHOICE] = str(answer.choice)
    if not frame.data.get(_WEILIN_DONE):
        if frame.data[_WEILIN_CHOICE] == _WEILIN_OPTIONS[1]:
            # 选项 2：翻面并失去 1 点体力（失去体力走 LIFE_DECREASE 帧，不是伤害）。
            if not frame.data.get("weilin_flipped"):
                frame.data["weilin_flipped"] = True
                host.set_flipped(frame, seat, not player.flipped)
                return "stay"
            if not frame.data.get("weilin_hp"):
                frame.data["weilin_hp"] = True
                host.push_frame(
                    FrameKind.LIFE_DECREASE,
                    {"target": seat, "source": None, "amount": 1},
                    timing=Timing.LIFE_DECREASE_BEFORE,
                )
                return "stay"
            frame.data[_WEILIN_DONE] = True
            return None
        # 选项 1：展示自己所有牌（手牌 + 装备区），把与**收到的那张**同色的牌交给发动者。
        # **强制**（用户 2026-12-07 报障：选了①却没有交出牌）。
        revealed_away = frame.data.get("weilin_reveal")
        if not revealed_away:
            frame.data["weilin_reveal"] = True
            # 牌面是「展示自己所有牌」、没写"依次展示" ⇒ 一次全展示：手牌 / 装备区各一条
            # `show`，各带该区全部牌（来源区不同，`Engine.reveal_cards` 按区分组）。
            host.reveal_cards(frame, seat, state.refs((*player.hand, *player.equip)))
        # 要交的牌在**首次进入**时定格（手牌 + 装备区两个区），并按**来源区**分组：
        # ``move_card`` 只认同一个来源区域，手牌 + 装备区混在一批里会抛
        # ``一次 move_card 只能有一个来源区域``（报障的根因）。分组 + 游标住帧私有，
        # 与 ``Engine._move_virtual_sources`` / 主公弃牌同一姿态：每组各一条 ``card_move``，
        # 挂起续跑不重搬（尚未前进的那组由 ``_OPERATION_CURSOR`` 挡掉）。
        groups = frame.data.get(_WEILIN_GROUPS)
        if groups is None:
            found: list[tuple[ZoneRef, tuple[int, ...]]] = []
            for source_ref in (ZoneRef(Zone.HAND, seat), ZoneRef(Zone.EQUIP, seat)):
                ids = tuple(
                    int(card_id)
                    for card_id in state.zone(source_ref)
                    if state.card(card_id).color is not None
                    and state.card(card_id).color == anchor.color
                )
                if ids:
                    found.append((source_ref, ids))
            groups = tuple(found)
            frame.data[_WEILIN_GROUPS] = groups
        given_to = int(frame.data["source"])
        moved = int(frame.data.get(_WEILIN_MOVED, 0))
        while moved < len(groups):
            _source_ref, card_ids = groups[moved]
            control = host.move_in_frame(
                frame,
                state.refs(card_ids),
                to_zone=ZoneRef(Zone.HAND, given_to),
                reason=MoveReason.PUT,
                owner=given_to,
                actor=seat,
            )
            if control == "stay":
                return "stay"
            moved += 1
            frame.data[_WEILIN_MOVED] = moved
        frame.data[_WEILIN_DONE] = True
        return None
    return None


def weilin_effect(host: Any, frame: Any, answers: Any) -> Any:
    """【威临】的提交点（用户 Q11 的六步；每个挂起点都有帧内游标）。

    1. **座位步由流水线问**（`PickSeats(1..3, 其他存活角色)`；提交 = 视为发动，落限定技已用位）；
    2. 观看牌堆顶 N 张（N = 角色数；不够 ⇒ 先补足，两堆都空判平局）；
    3. 逐张分配：选一张（已分配的**置灰**）→ 在已选座位里点一名（分配了但**还没给出**）；
    4. 全部选完 = 自动提交（本地答案就是全部答案，无额外提交键）；
    5. 按**分配序**逐个交出；
    6. 每交出一张，那一名收牌者**立刻**二选一：展示所有牌并把同色牌交给你 / 翻面并失去 1 体力。
    """
    owner = int(frame.data["source"])
    state = host.state
    if _WEILIN_SEATS not in frame.data:
        seats = tuple(int(seat) for seat in answers["seat"])
        if not seats:
            return None
        frame.data[_WEILIN_SEATS] = seats
        frame.data[_WEILIN_ASSIGN] = ()
        mark_limited_skill_used(state, owner, WEILIN)
        # **发动**这一下不公告：接入层已从已接受的 ``ActivateSkill`` 派生一次（含目标座位）。
        # 逐张交出时的分支演出仍走下面 ``announce_skill(owner, WEILIN, (seat,))``。
    if _WEILIN_SEEN not in frame.data:
        watched = host.need_deck_cards(frame, len(tuple(frame.data[_WEILIN_SEATS])))
        if watched is None:
            return None
        frame.data[_WEILIN_SEEN] = tuple(watched)
        if not watched:
            return None
    # ---- 分配阶段 -----------------------------------------------------------------
    if len(tuple(frame.data.get(_WEILIN_ASSIGN, ()))) < len(tuple(frame.data[_WEILIN_SEEN])):
        if _weilin_assign_step(host, frame, owner) == "stay":
            return "stay"
    # ---- 交出 + 立刻插二选一 -------------------------------------------------------
    assigned: tuple[tuple[int, int], ...] = tuple(frame.data.get(_WEILIN_ASSIGN, ()))
    given = int(frame.data.get(_WEILIN_GIVEN, 0))
    while given < len(assigned):
        card_id, seat = assigned[given]
        if not frame.data.get("weilin_handed"):
            frame.data["weilin_handed"] = True
            control = host.move_in_frame(
                frame,
                (state.card(card_id),),
                to_zone=ZoneRef(Zone.HAND, seat),
                reason=MoveReason.PUT,
                owner=seat,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        if _weilin_choice_for(host, frame, seat, state.card(card_id)) == "stay":
            return "stay"
        host.announce_skill(owner, WEILIN, (seat,))
        given += 1
        frame.data[_WEILIN_GIVEN] = given
        frame.data.pop("weilin_handed", None)
        frame.data.pop(_WEILIN_CHOICE, None)
        frame.data.pop(_WEILIN_DONE, None)
        frame.data.pop("weilin_reveal", None)
        frame.data.pop(_WEILIN_GROUPS, None)
        frame.data.pop(_WEILIN_MOVED, None)
        frame.data.pop("weilin_flipped", None)
        frame.data.pop("weilin_hp", None)
        if given < len(assigned):
            # 挂起一轮：下一个 `_step` 继续交出下一张（同一次发动里多个"交出"事件）。
            return "stay"
    return None


# ---------------------------------------------------------------------------
# 定义
# ---------------------------------------------------------------------------


def feng_simayi_skill_definitions() -> tuple[SkillDef, ...]:
    """锋·司马懿的**钩子族**三条定义（【威临】是 A 族，声明住 :mod:`sgs.skills.active`）。"""
    return (
        SkillDef(
            skill_id=YINGSHI,
            locked=False,
            carrier=CarrierKind.HERO,
            level_min=1,
            level_max=3,
            deck_top=_yingshi_deck_top,
            hooks=(
                # 受到伤害后：可失去 1 点体力上限并升级（逐事件一次）。
                # **不写 `announce`、handler 也不公告**（用户 2026-12-07 报障：演出两遍）：
                # 这一支是**可选段**，它的公告由记录流里已接受的 ``ActivateSkill`` 派生
                # （接入层 ``skill_events_after`` 的通道 ①），再写一处就是两条事件。
                Hook(
                    Timing.DAMAGE_AFTER_TAKE,
                    condition=_yingshi_condition,
                    handler=_yingshi_after_damage,
                ),
                # 「使用鹰视牌时」的演出：纯表现段（不改变任何结算）。
                # 强制段 ⇒ 走 handler 的 ``announce_skill``（带目标），故**不写 `announce`**
                # ——两处都写会各产一条事件（同上）。
                Hook(
                    Timing.USE_ON_USE,
                    handler=_yingshi_use_announce,
                    condition=_yingshi_use_announce_condition,
                    forced=True,
                    announce_only=True,
                ),
            ),
            requirement="受到伤害后，你可以失去1点体力上限并升级【鹰视】",
        ),
        SkillDef(
            skill_id=FENGZANG,
            locked=False,
            carrier=CarrierKind.HERO,
            hooks=(
                # ① 每轮开始：翻面 + 升级鹰视 + 武装"下次翻面降级"。
                # 可选段 ⇒ 公告由已接受的 ``ActivateSkill`` 派生（不再写 `announce`、
                # handler 也不公告；用户 2026-12-07 报障：两遍演出）。
                Hook(
                    Timing.ROUND_START,
                    condition=_fengzang_round_start_condition,
                    handler=_fengzang_round_start,
                ),
                # 翻面监听（强制簿记段）：① 自己那一下作废，下一次翻面 ⇒ 降级。
                Hook(
                    Timing.STATE_FLIPPED,
                    condition=_fengzang_flip_condition,
                    handler=_fengzang_on_flip,
                    forced=True,
                    bookkeeping=True,
                ),
                # 「本轮没有使用 / 打出手牌」的簿记（Q5：技能侧记录）。
                Hook(
                    Timing.USE_CHOOSE_TARGET,
                    condition=_fengzang_hand_use_condition,
                    handler=_fengzang_note_hand_use,
                    forced=True,
                    bookkeeping=True,
                ),
                Hook(
                    Timing.PLAY_ON_PLAY,
                    condition=_fengzang_hand_use_condition,
                    handler=_fengzang_note_hand_use,
                    forced=True,
                    bookkeeping=True,
                ),
                # ② 每轮结束：**不问"是否发动"**（forced）——直接问两段的"做 / 不做"。
                # 用户 2026-12-07 报障：可选钩子会先发一次"是否发动该技能？"，再问"是否回血 /
                # 是否上限+降级"，重复了；而"下次翻面时降级"是**强制**的，翻面回来那一刻却
                # 看到那条"是否发动"，会被读成"降级在问我要不要"。
                # 强制段 ⇒ 演出由 handler 在**效果真的跑完**时公告（分支级），故这里**不写**
                # `announce`：两处都写会各产一条事件（用户 2026-12-07 报障：演出两遍）。
                Hook(
                    Timing.ROUND_END,
                    condition=_fengzang_round_end_condition,
                    handler=_fengzang_round_end,
                    forced=True,
                ),
            ),
            # 这条 `requirement` 只服务**唯一的那次"是否发动"**（每轮开始的①）；
            # 每轮结束的两问各走 `step_requirements`（键 = ``<skill_id>:<段名>`` 冒号后那段），
            # 故每一问的标题只描述**当前这一问**的效果。
            requirement="每轮开始时，你可以翻面并升级【鹰视】（若如此做，你下次翻面时降级【鹰视】）",
            step_requirements={
                "heal": "是否恢复1点体力？",
                "raise": "是否增加1点体力上限并降级一个随机技能？",
            },
        ),
        SkillDef(
            skill_id=FUCHAO,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.AWAKENING,
            hooks=(
                # 「翻面过」的簿记（Q15 补充：技能侧记录）。
                Hook(
                    Timing.STATE_FLIPPED,
                    condition=_fuchao_flip_condition,
                    handler=_fuchao_flip_note,
                    forced=True,
                    bookkeeping=True,
                ),
                # 觉醒本体（强制，不问是否发动）。
                # 强制段 ⇒ 演出由 handler 在觉醒真的跑完时公告，故这里**不写** `announce`
                # （两处都写会各产一条事件；用户 2026-12-07 报障：演出两遍）。
                Hook(
                    Timing.TURN_START,
                    condition=_fuchao_condition,
                    handler=_fuchao_awaken,
                ),
            ),
            requirement=(
                "觉醒技：回合开始时，若你未受伤且受到过伤害且翻面过且体力值为全场最少，"
                "你失去【锋藏】，然后增加一点体力上限并回复一点体力，然后获得技能【威临】"
            ),
        ),
    )


def _fuchao_flip_condition(host: Any, frame: Any) -> bool:
    """翻面事件发生在持有者身上（簿记段的判据；与锋藏的监听互不干扰）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    change = state_change(frame)
    if owner is None or not isinstance(change, FlippedChangeDelta):
        return False
    return int(change.seat) == int(owner)

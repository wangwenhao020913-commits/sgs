r"""兵势篇-势包武将技能（``bingshi_shi`` 包；bingshi-shi-zhonghui 票 09 起）。

本模块只装**兵势篇-势包**的非 A 族武将技能声明；族级原语（钩子 / 步骤流水线 / 修饰器 /
纯虚拟牌）一律复用既有实现，不新增机制。

**模块内的技能归属**（一条技能住哪一族，就住那个模块）：

- 势钟会【肆恣】= A 族，住 :mod:`sgs.skills.active`（出牌阶段主动技的候选 / 发动主体 /
  手写询问都归那一族；同一条声明上还挂着三条帧外钩子、一个卡牌级加伤修饰器与座位标签）；
- 势钟会【挟志】= 本模块（锁定技：三条体力变化钩子 + ``COUNT_LIMIT`` 修饰器；票 10）；
- 势钟会【迂难】+【克昌】= 本模块（觉醒 / 势力变更 / 授予或升级 / 主公技两级；票 11）。

**``skill_state`` 位段分配（势钟会的技能共用；``int`` 无位宽上限，先例 = 章武 72 起）**

既有位段到 **85** 为止（``hero_mou_gong_zhi._ZHANGWU_COUNT_SHIFT`` = 82..85 出【杀】次数）。
势钟会从 **86** 起往后排，各条技能**不得**重叠（**102 起**已被自制包·锋·司马懿占用，
见下表最后一行——新技能从它之后接）：

| 技能 | 位段 | 用途 |
|---|---|---|
| 【肆恣】（票 09，常量住 :mod:`sgs.skills.active`） | 86..88 / 89..91 / 92 / 93..100 | 剩余回合 / X / 额外分支 / 本回合用杀座位集 |
| 【迂难】（票 11，常量住本模块） | 101 | 本轮已有角色死亡（``DEATH_AFTER`` 簿记 / ``ROUND_START`` 复位） |
| 【挟志】（票 10） | **不占**位段 | 永久加成住**座位字段** ``Player.xiezhi_slash_bonus``（+ 既有 ``permanent_hand_limit_bonus``）：Q10A 要求「失去技能也不清」，而 per-instance ``skill_state`` 会随实例失效 / 丢失 ⇒ 不能住那里 |
| 自制包·锋·司马懿（feng-simayi 票 01，常量住 :mod:`sgs.skills.hero_feng_simayi`） | 102 / 103 / 104 / 105..114 / 115 | 【锋藏】"下次翻面降级"武装 / ① 自己那一下翻面已排队 / ① 翻到的面 / ② 本轮用 · 打出过手牌的 ``round + 1``；【覆朝】本局"翻面过" |

**位段不许落进共用复位掩码**（用户 2026-12-07 实机报障，锋·司马懿【锋藏】）：``skill_state``
是全仓共用的一个 ``int``，位 0..5 是 A 族阶段位 / 限定技整局位 / 觉醒位 / 每回合已用位、位 23 是
觉醒条件位、6..22 与 24..101 各有主人；而 :func:`sgs.skills.catalog.reset_phase_skill_state`
在**每个**出牌阶段开始时把 ``_PHASE_STATE_MASK``（0..2 + 6..22 + 32..35 + 48..50）里的位
**对全部实例键**清一遍、:func:`~sgs.skills.catalog.reset_turn_skill_state` 在回合末清
``_TURN_USED``。把作用域跨出牌阶段 / 跨回合的位放进这几个掩码里，就会"任意一名角色进入
出牌阶段"时被静默抹掉——现象是"该发动的没发动"，且 2 人局单测常常看不出来（他的回合紧跟着
轮开始，抢在别人进阶段之前）。新位一律从 **102** 起往后排，并登记到上表。

【克昌】的等级**不占**位段：它走票 05 的通用等级（``Player.skill_levels``，缺键 = 1）。
位段的读法口径与其余技能一致：键 = :func:`sgs.skills.catalog.instance_key`（按存活实例找
键时用 ``include_suppressed=True``——失效 ≠ 失去，暂停期结束要接着读）；【迂难】那一段
**不进** ``_PHASE_STATE_MASK`` / ``_TURN_USED``（它的复位点是 ``ROUND_START``，不复位）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Kingdom, SkillType, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    is_slash,
)
from sgs.resolution import Tag, add_tag
from sgs.state import (
    LIFE_DECREASE_HP_LOSS_KEY,
    MAXLIFE_HP_LOSS_KEY,
    GameState,
)
from sgs.timing import Timing

from .awakening import awakening_skill_verdict
from .catalog import (
    MATCH_OWNER_KEY,
    RECOVERED_AMOUNT_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    awakening_skill_awakened,
    instance_key,
    resolve_instances,
    skill_level,
)

__all__ = [
    "KECHANG",
    "SHI_ZHONGHUI",
    "XIEZHI",
    "YUNAN",
    "bingshi_shi_skill_definitions",
    "xiezhi_slash_bonus",
]

SHI_ZHONGHUI = "shi_zhonghui"
"""势钟会的武将 id（数据面 = ``heroes.bingshi_shi.json``；真名钟会，与标 / 界钟会同真名）。"""

XIEZHI = hero_skill_id(SHI_ZHONGHUI, "xiezhi")
"""势钟会【挟志】的全限定技能 id（锁定技；票 10）。"""

YUNAN = hero_skill_id(SHI_ZHONGHUI, "yunan")
"""势钟会【迂难】的全限定技能 id（觉醒技；票 11 的第一条）。"""

KECHANG = hero_skill_id(SHI_ZHONGHUI, "kechang")
"""势钟会【克昌】的全限定技能 id（主公技 / 锁定技；1/2 级 = 票 05 的首个可升级载体）。"""

_YUNAN_ROUND_DEATH_SHIFT = 101
"""「本轮已有角色死亡」位在 per-instance ``skill_state`` 里的起始位（**整轮**）。

复位点是 ``ROUND_START``（Q13A），故放高位、且**不**进 A 族的阶段复位段
（``_PHASE_STATE_MASK`` / ``_TURN_USED``）——那些位每个出牌阶段 / 回合末都会被清。
"""

_YUNAN_ROUND_DEATH = 1 << _YUNAN_ROUND_DEATH_SHIFT

_YUNAN_STAGE = "yunan_stage"
"""帧私有：迂难效果走到第几段（0 = 还没变更势力；1 = 势力已变、还欠授予 / 升级）。

本效果**不提问、不压帧**，故正常情况下一次跑完；游标只作重入防御（与【潜心】的
``_QIANXUE_REDUCED`` 同姿态：先落位、再动副作用）。
"""

_YUNAN_REQUIREMENT = (
    "觉醒技，当你令一名角色进入濒死状态时，若本轮已有角色死亡，你将势力变更为“群”"
    "并获得技能“克昌”(若你已有此技能则改为升级此技能)"
)
"""【迂难】的询问剧本原文（票面 §5；不问，只作规则说明）。"""

_KECHANG_REQUIREMENT = (
    "主公技，锁定技，群势力角色使用【杀】无距离限制；你使用的【杀】不可被响应（2级新增）"
)
"""【克昌】的询问剧本原文（票面 §5 的两行合成一句；不问，只作规则说明）。"""

_XIEZHI_REQUIREMENT = (
    "锁定技，当你的体力值变化后，你获得X点蓄力点(X为本次变化的值)。"
    "若你会因此获得超额蓄力点，你的手牌上限与使用【杀】的次数永久+1"
)
"""【挟志】的询问剧本原文（票面 §5 逐字；锁定技不问，只作规则说明）。"""


# ---------------------------------------------------------------------------
# 势钟会【挟志】：锁定技（Q7–Q11；票 10）
#
#     挟志
#       锁定技，当你的体力值变化后，你获得X点蓄力点(X为本次变化的值)。若你会因此获得
#       超额蓄力点，你的手牌上限与使用【杀】的次数永久+1。
#
# 形状 = `shapes.md` §2「钩子 + 修饰器」+「纯修饰器（COUNT_LIMIT）」+ 状态位：
#
# - **四类体力变化**（Q7 A）：受到伤害 / 失去体力 ⇒ `LIFE_DECREASE_AFTER`（读帧私有
#   `LIFE_DECREASE_HP_LOSS_KEY`：护甲全吸收 = 0 ⇒ 不触发）；回复 ⇒ `RECOVER_AFTER`
#   （读 `RECOVERED_AMOUNT_KEY`，被上限夹过）；上限减少导致的夹取 ⇒
#   `MAXLIFE_DECREASE_AFTER`（票 06 的派发点；读 `MAXLIFE_HP_LOSS_KEY`，0 / 缺键 ⇒ 不触发）；
# - **逐事件**（Q8 A）：`LIFE_DECREASE_AFTER` 用 `per_point=False`，一次 2 点伤害只跑第 0 点，
#   获得 2 点；
# - **总量溢出**（Q9 A）：`当前点数 + X > 上限` 在 `gain_charge` **之前**算一次（含满池全溢出）；
#   +1 各一次、不按溢出点数叠加；
# - **永久加成**（Q10 A）：手牌上限走既有 `add_permanent_hand_limit_bonus`；出杀次数住
#   `Player.xiezhi_slash_bonus`（座位字段，永久、不发 delta、不进视图、失去技能不清），
#   由本技能的 `COUNT_LIMIT` 修饰器读出 ⇒ **字段永久、效果随技能**；
# - **表现**（票 10 窗口 2，用户原文「挟志生效时补上语音」，同窗口修正为墨字 + 语音两者）：
#   三条钩子在 `_xiezhi_gain` 里**真实结算之后**落一条公告（`Engine.announce_skill` ⇒
#   `ink=True`、目标空）；护甲全吸收 / 回复 0 点 / 没夹到体力 / 没有蓄力点池 ⇒ 一条都没有；
# - 失效 / 失去：钩子与修饰器随实例失效（暂停 / 不再生效），字段保留。
# ---------------------------------------------------------------------------


def _xiezhi_owner(frame: Any) -> int | None:
    """本帧的挟志持有者（回调前由派发环写 `skill_owner`；条件期写 `hook_owner`）。"""
    owner = frame.data.get("skill_owner")
    if owner is None:
        owner = frame.data.get(MATCH_OWNER_KEY)
    return None if owner is None else int(owner)


def _announce_xiezhi(host: Any, owner: int) -> None:
    """挟志**真的生效**时公告一次（墨字 + 语音）；测试替身没有入口时静默跳过。

    帧外只增缓冲（``Engine.announce_skill`` ⇒ ``skill_activations``，``ink=True``）：不进
    记录流、不进帧私有数据、不消耗随机数 ⇒ 金录像逐字节不变。与【迂难】的
    :func:`_announce_yunan` /【肆恣】的 ``_sizi_announce`` 同一姿态（handler 按"效果真的
    发生了"现落，不走 ``Hook.announce`` 的声明面）。

    ``targets`` 留空：挟志只作用在持有者**自己**身上，没有任何"被指定的目标"——前端
    ``drawTargetLines`` 反正会跳过发动者自己，写 ``(owner,)`` 只会多一条画不出来的线
    （与【迂难】觉醒的空目标同一读法）。
    """
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, XIEZHI)


def _xiezhi_gain(host: Any, frame: Any, owner: int, amount: int) -> None:
    """三条钩子共用的加式：获得 ``amount`` 点蓄力点；**总量溢出**则永久加成各 +1。

    Q9A：溢出 = ``当前点数 + X > 上限``，**在 ``gain_charge`` 之前**按总量算一次（满池也
    成立）；永久加成只 +1、不随溢出点数叠加。池不存在 / 上限 0 ⇒ 获得 0 点、也不触发
    永久加成（票面 §2：没有蓄力技就没有"获得蓄力点"这件事）——**也不公告**。

    公告点（票 10 窗口 2）在**真实结算之后**：获得 / 溢出有一件真的发生了才落一条
    （``_announce_xiezhi``）。放在 ``gain_charge`` 之后还有一层用意：它已把蓄力点 delta
    写进记录流，条目 ``seq`` 因此落在那条 delta 上 ⇒ 墨字 / 语音与点数上涨同步。
    """
    pool = host.charge_pool(owner)
    if pool is None or int(pool.cap) <= 0:
        return None
    gain = int(amount)
    overflow = max(0, int(pool.points) + gain - int(pool.cap))
    host.gain_charge(frame, owner, gain)
    if overflow > 0:
        host.add_permanent_hand_limit_bonus(owner, 1)
        host.state.player(owner).xiezhi_slash_bonus += 1
    _announce_xiezhi(host, owner)
    return None


def _xiezhi_hp_loss_condition(host: Any, frame: Any) -> bool:
    """受到伤害 / 失去体力后：体力**真的降了**（护甲全吸收 ⇒ 0 ⇒ 不触发，Q11A）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None or int(target) != int(owner):
        return False
    return int(frame.data.get(LIFE_DECREASE_HP_LOSS_KEY, 0)) > 0


def _xiezhi_hp_loss(host: Any, frame: Any) -> None:
    """`LIFE_DECREASE_AFTER`：X = 本次**实际**体力损失（不是伤害的 amount）。"""
    owner = _xiezhi_owner(frame)
    if owner is None:
        return None
    return _xiezhi_gain(
        host, frame, owner, int(frame.data.get(LIFE_DECREASE_HP_LOSS_KEY, 0))
    )


def _xiezhi_recover_condition(host: Any, frame: Any) -> bool:
    """回复体力后：回复者 = 持有者，且**真的回复了 ≥1 点**（满体力 0 点不算，Q11A）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    targets = tuple(frame.data.get("targets") or ())
    if owner is None or not targets or int(targets[0]) != int(owner):
        return False
    return int(frame.data.get(RECOVERED_AMOUNT_KEY, 0)) > 0


def _xiezhi_recover(host: Any, frame: Any) -> None:
    """`RECOVER_AFTER`：X = 被体力上限夹过的**实际**回复量。"""
    owner = _xiezhi_owner(frame)
    if owner is None:
        return None
    return _xiezhi_gain(
        host, frame, owner, int(frame.data.get(RECOVERED_AMOUNT_KEY, 0))
    )


def _xiezhi_maxlife_condition(host: Any, frame: Any) -> bool:
    """体力上限减少后：被减上限的是持有者，且这次夹取**真的降了体力**（票 06 的键）。

    0 档（上限减到 0）不写 `MAXLIFE_HP_LOSS_KEY` ⇒ 读不到即不触发；0 键（上限降了、体力
    没被夹）同样不触发——"体力值变化后"看的是体力，不是上限。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None or int(target) != int(owner):
        return False
    return int(frame.data.get(MAXLIFE_HP_LOSS_KEY, 0)) > 0


def _xiezhi_maxlife(host: Any, frame: Any) -> None:
    """`MAXLIFE_DECREASE_AFTER`：X = 上限减少导致的体力夹取量（Q7A）。"""
    owner = _xiezhi_owner(frame)
    if owner is None:
        return None
    return _xiezhi_gain(
        host, frame, owner, int(frame.data.get(MAXLIFE_HP_LOSS_KEY, 0))
    )


def _xiezhi_count_limit(state: GameState, ctx: Any, current: Any) -> Any:
    """`COUNT_LIMIT`：出【杀】次数 + `Player.xiezhi_slash_bonus`（样板 = 章武）。

    `None` = 无次数限制 ⇒ 原样放过；只对【杀】族加；只给**持有者本人**加（`ctx.owner` =
    本修饰器实例的持有者，`ctx.subject` = 本次使用者）。加成 ≤ 0 ⇒ 链值不变。
    """
    if current is None or ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    bonus = int(state.player(ctx.subject).xiezhi_slash_bonus)
    return current if bonus <= 0 else int(current) + bonus


def xiezhi_slash_bonus(state: GameState, seat: int) -> int:
    """挟志累计的「出【杀】次数永久 +N」的**公开读口**（座位标签 / 接入层用）。

    与章武的 `zhangwu_slash_count` 同姿态：接入层经 `sgs.skills` 公开入口取用，不深导
    `sgs.state` / 技能模块（`tests/test_dod_m4.py`）。
    """
    return int(state.player(int(seat)).xiezhi_slash_bonus)


_XIEZHI = SkillDef(
    skill_id=XIEZHI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # Q8A：逐事件 —— `per_point=False` ⇒ 一次 2 点伤害只跑第 0 点、获得 2 点。
        Hook(
            Timing.LIFE_DECREASE_AFTER,
            handler=_xiezhi_hp_loss,
            condition=_xiezhi_hp_loss_condition,
            forced=True,
            per_point=False,
        ),
        Hook(
            Timing.RECOVER_AFTER,
            handler=_xiezhi_recover,
            condition=_xiezhi_recover_condition,
            forced=True,
        ),
        Hook(
            Timing.MAXLIFE_DECREASE_AFTER,
            handler=_xiezhi_maxlife,
            condition=_xiezhi_maxlife_condition,
            forced=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, _xiezhi_count_limit),),
    badge=BadgeKind.WINDOW,
    requirement=_XIEZHI_REQUIREMENT,
)
"""【挟志】= 三条 `forced` 体力变化钩子 + `COUNT_LIMIT` 修饰器 + 座位标签（锁定技，不问；
每次真实体力变化公告一次墨字 + 语音，见 :func:`_announce_xiezhi`）。"""


# ---------------------------------------------------------------------------
# 势钟会【迂难】：觉醒技（Q12–Q14）
#
#     迂难
#       觉醒技，当你令一名角色进入濒死状态时，若本轮已有角色死亡，你将势力变更为“群”
#       并获得技能“克昌”(若你已有此技能则改为升级此技能)。
#
# 形状 = 觉醒技（``Timing.NEAR_DEATH_ENTER`` 的**首个觉醒载体**）+ 本轮死亡位
# （``DEATH_AFTER`` 簿记 + ``ROUND_START`` 复位）+ ``set_kingdom`` + ``grant_skill`` /
# ``upgrade_skill``。**不减体力上限**：类型只要求"强制 / 一次"，牌面没有减上限那一句
# （与钻研 / 勤学 / 破势 / 天翊四条既有觉醒不同，是牌面差异不是形状差异）。
# ---------------------------------------------------------------------------


def _yunan_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【迂难】实例键；没有这条技能 ⇒ ``None``。

    用 ``include_suppressed=True`` 找键：**失效 ≠ 失去**（暂停期结束要接着读同一份位）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == YUNAN:
            return instance_key(instance)
    return None


def _yunan_write(
    state: GameState, seat: int, *, set_mask: int = 0, clear_mask: int = 0
) -> None:
    """按位写一次（先清 ``clear_mask``、再或上 ``set_mask``；实例不在 ⇒ 零动作）。"""
    key = _yunan_state_key(state, seat)
    if key is None:
        return
    value = int(state.skill_state.get(key, 0))
    state.skill_state[key] = (value & ~int(clear_mask)) | int(set_mask)


def _yunan_round_death(state: GameState, seat: int) -> bool:
    """本轮是否已有角色死亡（Q13A 的位；只读面，测试与条件共用）。"""
    key = _yunan_state_key(state, seat)
    if key is None:
        return False
    return bool(int(state.skill_state.get(key, 0)) & _YUNAN_ROUND_DEATH)


def _yunan_note_round_death(state: GameState, seat: int) -> None:
    """置「本轮已有角色死亡」位（``DEATH_AFTER`` 簿记段的唯一写口）。"""
    _yunan_write(state, seat, set_mask=_YUNAN_ROUND_DEATH)


def _yunan_clear_round_death(state: GameState, seat: int) -> None:
    """清「本轮已有角色死亡」位（``ROUND_START`` 的唯一清口）。"""
    _yunan_write(state, seat, clear_mask=_YUNAN_ROUND_DEATH)


def _yunan_condition(host: Any, frame: Any) -> bool:
    """【迂难】的触发条件（§十九 L2130 形态；Q12B / Q14A 的用户裁定）。

    三段，缺一不可：

    1. **时机**（"当你令一名角色进入濒死状态时"）：由 :func:`awakening_skill_verdict`
       恒判——它读 ``source``、缺省回退 ``damage_source``（票 07）。**本函数不读
       ``damage_source``**：Q12B 的「只认伤害」由那条回退自然成立，抄第二份判据会让
       "时机先于辉逝旁路"的纪律失效。
    2. **在飞 / 辉逝**：verdict 的 ``True`` 旁路——在飞不重算条件（本效果不挂起，纯防御），
       辉逝"条件视为满足"（牌面条件 = 本轮已有角色死亡）。
    3. **觉醒条件**（"若本轮已有角色死亡"）：未觉醒 ∧ 本轮死亡位。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    verdict = awakening_skill_verdict(host, frame, YUNAN)
    if verdict is False:
        return False
    if verdict is True:
        return True
    if awakening_skill_awakened(host.state, int(owner), YUNAN):
        return False
    return _yunan_round_death(host.state, int(owner))


def _announce_yunan(host: Any, owner: int) -> None:
    """觉醒**真的提交**时公告一次（墨字 + 语音）；测试替身没有入口时静默跳过。

    帧外只增缓冲（``Engine.announce_skill`` ⇒ ``skill_activations``）：不进记录流、不进
    帧私有数据、不消耗随机数 ⇒ 金录像逐字节不变。与【肆恣】的 ``_sizi_announce`` 同一
    姿态（handler 按"效果真的发生了"现落，不走 ``Hook.announce`` 的声明面）。
    """
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, YUNAN)


def _yunan_effect(host: Any, frame: Any) -> Any:
    """提交点：势力 → 群 → 已有克昌则升级，否则获得（帧内游标 ``yunan_stage``）。

    两段都**不问、不压帧**（`set_kingdom` / `grant_skill` / `upgrade_skill` 都是即时写口），
    故游标只作重入防御。授予口自己挡已阵亡者（``grant_skill`` 返回 ``False``），升级口
    要求实例仍在（已阵亡者没有存活实例 ⇒ ``False``）——**死者什么也不获得**。

    第一段提交（势力真的变更）时公告一次——见 :func:`_announce_yunan`；重入不重播。
    """
    owner = frame.data.get("skill_owner")
    if owner is None:
        owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    owner = int(owner)
    stage = int(frame.data.get(_YUNAN_STAGE, 0))
    if stage == 0:
        frame.data[_YUNAN_STAGE] = 1
        host.set_kingdom(owner, Kingdom.QUN)
        _announce_yunan(host, owner)
        stage = 1
    if stage == 1:
        frame.data[_YUNAN_STAGE] = 2
        if _has_skill(host.state, owner, KECHANG):
            host.upgrade_skill(frame, owner, KECHANG, 1)
        else:
            host.grant_skill(owner, KECHANG, frame=frame)
    return None


def _has_skill(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` 是否**有**这条技能（失效 ≠ 失去：失效的也算有 —— 失效的克昌照样能升级）。"""
    return any(
        instance.owner == seat and instance.skill_id == skill_id
        for instance in resolve_instances(state, include_suppressed=True)
    )


def _yunan_any_death(host: Any, frame: Any) -> bool:
    """``DEATH_AFTER`` 簿记段的归属自校：只往**自己**的实例位上记。

    牌面写「本轮已有角色死亡」——**谁**死都算（含别人）；这一条件因此不是"关于死者"，
    而是"关于我"：位上记的是持有者这一份实例的整轮事实，实例不在（失去 / 已阵亡不出
    实例）就无处可记。换成别人当持有者时它没有迂难实例 ⇒ 假。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return _yunan_state_key(host.state, int(owner)) is not None


def _yunan_note_death(host: Any, frame: Any) -> None:
    """簿记段：本轮已有角色死亡（``bookkeeping=True`` ⇒ 不落觉醒位、不公告）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    _yunan_note_round_death(host.state, int(owner))
    return None


def _yunan_reset_round(host: Any, frame: Any) -> None:
    """``ROUND_START``：清位（Q13A；额外回合不推进轮次 ⇒ 位保留）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    _yunan_clear_round_death(host.state, int(owner))
    return None


# ---------------------------------------------------------------------------
# 势钟会【克昌】：主公技 / 锁定技（Q15–Q18）
#
#     克昌
#       主公技，锁定技，群势力角色使用【杀】无距离限制；你使用的【杀】不可被响应。
#
# 1 级 = ``TARGET_RANGE_EXEMPT``（Q17A：跳过距离 + 攻击范围，求值点在 ③④⑤ 之前）；
# 2 级 = 再加 ``USE_AFTER_DESIGNATE_TARGET`` + ``Tag.UNRESPONSIVE``（全场档，只向后，
# Q16A：触发觉醒的那张【杀】的【闪】窗口已经过去）。**不声明 ``badge``**（Q18）：
# 2 级只由票 05 的详情「N级」徽标显示。
# ---------------------------------------------------------------------------


def _kechang_range(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_RANGE_EXEMPT``：「**群势力角色**使用【杀】无距离限制」。

    读 ``ctx.subject``（本次使用的**使用者**），**不**读 ``ctx.owner``（克昌的持有者）：
    牌面写的是「群势力角色」，故别的群势力角色同样享受（全局修饰器由
    ``apply_modifiers`` 对全部实例逐条跑）。豁免集合语义**只许加**；求值点在
    ``check_targets`` 的 ②，被放行的座位随后照常过延时封印 / 附加谓词 / ``TARGET_POOL``。
    """
    if ctx.card is None or not is_slash(behavior_for(ctx.card)):
        return current
    if state.player(ctx.subject).kingdom is not Kingdom.QUN:
        return current
    return (*current, *(player.seat for player in state.players))


def _kechang_unresponsive_condition(host: Any, frame: Any) -> bool:
    """2 级「你使用的【杀】不可被响应」：持有者本人使用的【杀】∧ 等级 ≥ 2。

    ``source`` = 本次使用的使用者；等级读票 05 的唯一读口（缺键 = 1）。未升级 ⇒ 不打
    标签；不是持有者用的 / 不是【杀】（含虚拟 / 转化【杀】）⇒ 不打标签。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return skill_level(host.state, int(owner), KECHANG) >= 2


def _kechang_unresponsive(host: Any, frame: Any) -> None:
    """给本次使用打**全场档**不可响应（样板 = 界黄盖【诈降】；不传 ``target``）。"""
    del host
    add_tag(frame, Tag.UNRESPONSIVE)


_YUNAN = SkillDef(
    skill_id=YUNAN,
    # ``locked=False``：觉醒技的"强制"由 ``SkillType.AWAKENING`` 承担，``locked`` 是
    # "锁定技"这一规则类型（同时被"所有非锁定技失效"读取），两者**正交**。
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.AWAKENING,
    hooks=(
        Hook(
            Timing.NEAR_DEATH_ENTER,
            handler=_yunan_effect,
            condition=_yunan_condition,
        ),
        # Q13A 的簿记段：任何角色死亡都置位（``bookkeeping`` ⇒ 不落觉醒位、不公告）。
        Hook(
            Timing.DEATH_AFTER,
            handler=_yunan_note_death,
            condition=_yunan_any_death,
            forced=True,
            bookkeeping=True,
        ),
        Hook(
            Timing.ROUND_START,
            handler=_yunan_reset_round,
            forced=True,
            bookkeeping=True,
        ),
    ),
    requirement=_YUNAN_REQUIREMENT,
)
"""【迂难】= ``NEAR_DEATH_ENTER`` 的觉醒段 + 两条簿记钩子（本轮死亡位）。"""

_KECHANG = SkillDef(
    skill_id=KECHANG,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LORD,
    level_min=1,
    level_max=2,
    hooks=(
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            handler=_kechang_unresponsive,
            condition=_kechang_unresponsive_condition,
            forced=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _kechang_range),),
    requirement=_KECHANG_REQUIREMENT,
)
"""【克昌】= 1 级「无距离限制」修饰器 + 2 级的不可响应强制段（**无**座位标签，Q18）。"""


def bingshi_shi_skill_definitions() -> tuple[SkillDef, ...]:
    """兵势篇-势包的非 A 族技能定义（票 10 / 11：挟志 + 迂难 + 克昌）。

    【肆恣】是 A 族，定义由 :func:`sgs.skills.active.active_skill_definitions` 产出，
    不在这张表里（一条技能只有一份 ``SkillDef``；两张表最后都并进同一个 ``CATALOG``）。
    """
    return (_XIEZHI, _YUNAN, _KECHANG)

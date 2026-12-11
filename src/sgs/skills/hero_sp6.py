r"""SP武将组6 的武将技能：麹义【伏骑】【骄恣】（sp6-quyi 票 01）。

**牌面权威** = 用户素材 ``D:\SGS_HEROS\SP武将组6\麹义\技能.txt`` 逐字（= 三国杀 OL WIKI
「伏骑」页 2025-06-02 的经典 / 统率两版；**移动版官网**作「锁定技，在你使用牌时，某其他角色
到你的距离为1，则他不能使用或打出牌响应你使用的牌」——平台差异已由用户 2026-12-12 裁定
**取 OL、不实现移动版**，账本 §5.65）：

    伏骑　锁定技，当你使用【杀】或普通锦囊牌指定目标后，与你距离为1的其他角色不能响应此牌。
    骄恣　锁定技，当你造成或受到伤害时，若你的手牌数为全场唯一最多，此伤害+1。

用户 2026-12-12 签的口径（票面 ``.scratch/sp6-quyi/issues/01-quyi.md`` §0.2 Q1–Q9）：

- **Q3 = 「不可响应」的完整定义**（否定第 ④ 层，账本 L1218 的「响应 = 用一张牌回应」）：
  被封的座位**在这张牌的整个结算里**不能 ① 出【闪】、② 出【无懈可击】、③ 出【决斗】/
  【南蛮入侵】要的【杀】、④ 出【万箭齐发】要的【闪】、⑤ 借刀杀人的"使用【杀】"（⇒ 直接交出
  武器牌）。濒死求【桃】/【酒】、改判不是"响应这张牌"，不受影响。**全场档**（【问计】/
  界【离间】/【诈降】/【克昌】）对每个座位都成立 ⇒ 连"别人替你无懈"也没有；
  **逐座位档**（本模块的伏骑）只封被封的那几个座位，其他角色照常可以无懈。
- **Q4 = 逐座位档的引擎读法**（用户签字后落的共享改动，见 `steps.resolve_before_effect` /
  `steps._collected_response_window` / `ops.resolve_duel` / `ops._resist_or_damage` /
  `ops.resolve_borrowed_sword`）：同一枚 :data:`~sgs.resolution.Tag.UNRESPONSIVE`，
  **带 `target=` 读**时"这个座位不能响应这一次使用"，不带时"整次使用谁都不响应"。
- **Q5 = 距离方向**：`distance(目标, 麹义)` —— "目标到我"（规则 §4.1 的公式主客互换），
  坐骑与技能修正都走共享 :func:`~sgs.effects.distance`，**攻击范围不参与**（规则 §4.2）。
  故麹义自己装备 +1 坐骑、对方没有 −1 坐骑时，对方到麹义的距离 = 2 ⇒ 伏骑不成立、对方可响应。
- **Q6 / Q8 = 骄恣的加伤与公告**：`DAMAGE_DEAL` / `DAMAGE_TAKE` **各判一次手牌数、各 +1**，
  互不冲突、无次数上限；**铁索传导帧的造成伤害侧照加**（= 账本 L1404 驭雳① 的"触发式加值"，
  不是 `DAMAGE_DEAL_AMOUNT` 那种烘进传导基数的静态加成）。三处触发各公告一次（墨字 + 语音）。
- **Q7 = 「手牌数为全场唯一最多」**：只看存活角色、**严格大于**（并列不算）——沿用皇甫嵩
  【史计】的 :func:`~sgs.skills.hero_yan._shiji_unique_max` 口径（同一条谓词，此处自带一份，
  避免跨模块 import 私有名）。

形状（`shapes.md` §2）：两条都是**锁定技 + 强制段**（第 73 / 110–111 行注 + 第 113–119 行的
「逐条钩子的不问」），零询问面、零步骤：

- 伏骑 = `USE_AFTER_DESIGNATE_TARGET` 钩子 + **帧标签**（逐座位档；账本 L1100 / L1101）。
  条件里就带"至少一个目标距离为 1" ⇒ 空触发不飘字（Q8）。
- 骄恣 = `DAMAGE_DEAL` / `DAMAGE_TAKE` 两条 `forced` 钩子写 ``frame.data["amount"]``，
  样板 = 神马超【驭雳】①（`hero_shiji_yong.py:_yuli_deal`）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind, behavior_for, distance, is_slash
from sgs.resolution import Control, Frame, Tag, add_tag
from sgs.state import GameState
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY, Hook, SkillDef

__all__ = [
    "FUQI",
    "JIAOZI",
    "QUYI",
    "quyi_skill_definitions",
]

QUYI = "quyi"
"""麹义的武将 id（数据表 ``heroes.sp6.json``；群 / 男 / 4 体力）。"""

FUQI = hero_skill_id(QUYI, "fuqi")
"""【伏骑】的全限定技能 id（锁定技）。"""

JIAOZI = hero_skill_id(QUYI, "jiaozi")
"""【骄恣】的全限定技能 id（锁定技）。"""

_FUQI_REQUIREMENT = (
    "锁定技，当你使用【杀】或普通锦囊牌指定目标后，与你距离为1的其他角色不能响应此牌。"
)

_JIAOZI_REQUIREMENT = (
    "锁定技，当你造成或受到伤害时，若你的手牌数为全场唯一最多，此伤害+1。"
)


# ---------------------------------------------------------------------------
# 伏骑：使用【杀】/普通锦囊牌指定目标后 → 逐座位打"不可响应"
# ---------------------------------------------------------------------------


def _fuqi_card_qualifies(state: GameState, card: Any) -> bool:
    """这张牌是不是伏骑认的牌型：**【杀】族 ∪ 普通锦囊**（延时锦囊不算）。

    【杀】族按共享判据 :func:`~sgs.effects.is_slash`（火【杀】/ 雷【杀】/ 转化 / 虚拟【杀】
    同族）；"普通锦囊"= 内容包的大类 ``trick`` ∧ 行为表 ``is_delayed`` 为假——与【集智】判
    "非延时锦囊"同一对读口（`src/sgs/skills/use_after.py:_jizhi_card_ok`），不认牌名白名单。
    """
    behavior = behavior_for(card)
    if is_slash(behavior):
        return True
    if behavior.is_delayed:
        return False
    return card_category(state.pack_id, card.type) is Category.TRICK


def _fuqi_targets(
    state: GameState, owner: int, targets: tuple[int, ...]
) -> tuple[int, ...]:
    """本次使用已指定的目标里，**到麹义的距离恰为 1** 的那些（不含他自己）。

    「与你距离为1的其他角色」= **该角色计算与你的距离**（用户注 1 / Q5）：主客与规则 §4.1
    的"你到目标"公式互换，故读 ``distance(state, 目标, 麹义)``——对方装备 −1 坐骑会把它减到
    1，麹义自己装备 +1 坐骑会把它抬到 2。攻击范围（武器）不参与（规则 §4.2）。
    """
    return tuple(
        int(target)
        for target in targets
        if int(target) != owner and distance(state, int(target), owner) == 1
    )


def _fuqi_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我**使用的【杀】/普通锦囊 ∧ 至少一个目标到我的距离为 1。

    持有者自校照【克昌】/【驭雳】的写法（``MATCH_OWNER_KEY`` + ``frame.data["source"]``）。
    把"有没有合格目标"并进条件（而不是只在 handler 里判）有两个后果，都是 Q8 要的：
    空触发**不公告**（`announce` 只在这条条件为真时生效）、也不进"同档多段"的合并面。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not _fuqi_card_qualifies(host.state, card):
        return False
    targets = tuple(frame.data.get("targets", ()))
    return bool(_fuqi_targets(host.state, int(owner), targets))


def _fuqi_effect(host: Any, frame: Frame) -> Control:
    """给合格目标逐个打 :data:`~sgs.resolution.Tag.UNRESPONSIVE`（**逐座位档**）。

    一次使用只派发一次「指定目标后」（`shapes-registry.md` §3.1），故在这里一次性把整张
    目标表判完；标签按 ``(目标座位, 标签)`` 存（`UseTags.target_tags`），随本次使用结束
    结构性消失——不搬牌、不提问，不会挂起。
    """
    owner = int(frame.data["skill_owner"])
    for target in _fuqi_targets(
        host.state, owner, tuple(frame.data.get("targets", ()))
    ):
        add_tag(frame, Tag.UNRESPONSIVE, target=target)
    return None


# ---------------------------------------------------------------------------
# 骄恣：造成 / 受到伤害时，手牌数为全场唯一最多 ⇒ 本次伤害 +1
# ---------------------------------------------------------------------------

_JIAOZI_DEAL_DONE = "jiaozi_deal_done"
"""帧私有：本次伤害事件的"造成伤害时"那一侧已经处理过（重入不重加）。"""

_JIAOZI_TAKE_DONE = "jiaozi_take_done"
"""帧私有：本次伤害事件的"受到伤害时"那一侧已经处理过（重入不重加）。"""


def _jiaozi_hand_counts(state: GameState) -> dict[int, int]:
    """存活座位的手牌数（死者不计——规则「已死亡角色不再计入」。"""
    return {player.seat: len(player.hand) for player in state.players if player.alive}


def _jiaozi_unique_max(state: GameState, owner: int) -> bool:
    """``owner`` 的手牌数是否为**全场唯一最多**（严格大于其余每名存活角色）。

    与皇甫嵩【史计】的 :func:`~sgs.skills.hero_yan._shiji_unique_max` 逐字同一条谓词
    （Q7：并列最多**不算**）；那边是模块私有名，这里自带一份，注释指回它。
    """
    counts = _jiaozi_hand_counts(state)
    mine = counts.get(owner, 0)
    return all(counts[seat] < mine for seat in counts if seat != owner)


def _jiaozi_deal_condition(host: Any, frame: Frame) -> bool:
    """「造成伤害时」：**我造成的**伤害 ∧ 我的手牌数为全场唯一最多。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return _jiaozi_unique_max(host.state, int(owner))


def _jiaozi_take_condition(host: Any, frame: Frame) -> bool:
    """「受到伤害时」：**我受到的**伤害 ∧ 我的手牌数为全场唯一最多。

    无来源的伤害（【闪电】一类）同样算——牌面只写"受到伤害时"，不要求有来源。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    return _jiaozi_unique_max(host.state, int(owner))


def _jiaozi_deal(host: Any, frame: Frame) -> Control:
    """造成侧：本次伤害值 +1（写在 ``frame.data["amount"]`` 上，**含铁索传导帧**）。

    为什么是钩子写 ``amount`` 而不是 ``DAMAGE_DEAL_AMOUNT`` 修饰器：那个挂点只在
    ``chain=False`` 的源头帧派发（`modifiers.damage_amount` 的 ``if not chain:``），而用户
    注 2 要求"传导出去的那一次也是你造成的伤害、各 +1"（1 → 3 → 4）。同一条口径的既有载体
    是神马超【驭雳】①（账本 L1404："按'触发式加值'更正"），本函数与它逐字同形。

    ``amount`` 在数值定稿那一步成为修饰器链的 ``base``（【酒】/【裸衣】一类加法照旧叠加），
    故与既有 +N 的次序无关（账本 L1252⑥）。
    """
    if frame.data.get(_JIAOZI_DEAL_DONE):
        return None
    frame.data[_JIAOZI_DEAL_DONE] = True
    frame.data["amount"] = int(frame.data.get("amount", 0)) + 1
    return None


def _jiaozi_take(host: Any, frame: Frame) -> Control:
    """受到侧：本次伤害值 +1（与造成侧**各判各的**，自伤时两侧都成立 ⇒ +2）。"""
    if frame.data.get(_JIAOZI_TAKE_DONE):
        return None
    frame.data[_JIAOZI_TAKE_DONE] = True
    frame.data["amount"] = int(frame.data.get("amount", 0)) + 1
    return None


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------

_FUQI = SkillDef(
    skill_id=FUQI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 锁定 + 强制：不问"是否发动"、条件成立即跑（Q8 的自动触发）。`announce` 只在
        # 条件为真（至少一个目标距离 1）时生效 ⇒ 空触发不飘字。
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            handler=_fuqi_effect,
            condition=_fuqi_condition,
            forced=True,
            announce=True,
        ),
    ),
    requirement=_FUQI_REQUIREMENT,
)

_JIAOZI = SkillDef(
    skill_id=JIAOZI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 两条强制段各公告一次（Q6 / Q8：每次触发都要墨字 + 语音）。强制段默认静默，故
        # 必须显式 `announce=True`（账本 L1406 的反例）。
        Hook(
            Timing.DAMAGE_DEAL,
            handler=_jiaozi_deal,
            condition=_jiaozi_deal_condition,
            forced=True,
            announce=True,
        ),
        Hook(
            Timing.DAMAGE_TAKE,
            handler=_jiaozi_take,
            condition=_jiaozi_take_condition,
            forced=True,
            announce=True,
        ),
    ),
    requirement=_JIAOZI_REQUIREMENT,
)


def quyi_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组6·麹义的两条技能定义（都是锁定 + 强制段，无流水线）。"""
    return (_FUQI, _JIAOZI)

"""奖励的算术（M7 票 17；票 03 §4 / 票 02 §3、§4）：累加 / 轮次 / 候选 / 价格。

三件事各自只有**一处**定义，编译（进入节点时抽候选）与结算（发奖时算账）都读它：

1. **累加**：战斗奖励 = 全队模板奖励逐项相加（铜钱 + 三类 ``pick k`` 次数）+ 房间
   ``extra_reward``（票 03 §4）。"全队" = **本场的敌方座位**——队友模板的奖励不是战利品；
2. **轮次**：``pick k`` = 一次"抽 k 张选 1"，字段的**值**是这种轮次的次数，于是
   ``pick1: 2, pick3: 1`` ⇒ 三轮：两轮各 1 张候选、一轮 3 张（小的在前，顺序稳定）。
   轮次序列就是 ``BattleSpec.rewards`` 的长度，也是 ``script.reward:<节点>:<n>`` 的 ``n``；
3. **价格**：技能 = 它的稀有度价（:data:`sgs.data.RARITY_PRICES`，商店价 = 满包折价，
   一张表两用）；遗物 = :data:`sgs.data.RELIC_PRICE`。**不**在别处再写一份价。

抽取权重同源（:data:`sgs.data.RARITY_WEIGHTS` 的 60/25/12/3）：稀有度只影响抽取与铜钱，
不影响战斗数值（票 02 §4）。

**转化台的算术**（M8 票 06 / ADR-036；spec §6）也住这里，与奖励共用同一张价值表：

- **势力**是技能 id 的**拥有者武将**的事实（:func:`skill_kingdom`）：不按中文名、也不按 id
  前缀判（马术 / 枭姬 / 攻心 都跨势力）；
- **稀有度阶梯**（:data:`RARITY_LADDER`）是"升一档"的唯一实现处——四档此前只有枚举顺序与
  价表，ADR-036 要求把阶梯语义写明白；
- 池（:func:`convert_pool`）、判定（:func:`convert_target`）、铜钱（:func:`convert_coins`）与
  界面预览（:func:`convert_coin_range`）各只有一处定义，结算只做账、不重算规则；
- 子流 ``script.convert:<节点>`` 的**工厂住** :func:`sgs.script.rng.convert_stream`（M8 票 11
  收口）：本模块只调用它，不再自己拼名字。

**随机遗物**（M8 票 33；用户 2026-12-01「可以是随机的，也可以是指定的」）也住这里：
:func:`draw_random_relic` 从 :func:`unowned_relics`（「已启用且尚未拥有」，三处抽遗物共用的
候选口）里均匀抽一件，子流 = ``script.relic:<节点>``（工厂住
:func:`sgs.script.rng.relic_stream`）。与 ``script.reward:<节点>:<n>``（战斗奖励，Boss 那件
遗物排在里面）和 ``script.event:<节点>``（事件抽取 / ``open_reach.random_one``）**分开**：
同一节点里的三拍各拿各的字节，审计时分得清哪一抽属于哪一拍。

**条件判据**（M8 票 14 / spec §4）也住这里：:func:`requirement_unmet_reason` 读**整份**
``RunState``，是事件选项灰显、结算校验与副本全局技能 ``when`` 共用的唯一一份；边仍只读
``flags`` / ``not_flags``（:func:`sgs.script.board.requirement_met`）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from functools import lru_cache
from types import MappingProxyType
from typing import Final

from sgs.data import (
    RELIC_PRICE,
    RARITY_PRICES,
    RARITY_WEIGHTS,
    Kingdom,
    Requirement,
    Reward,
    Rarity,
    Room,
    ScriptLibrary,
    SkillPool,
    SkillValueTable,
    hero_card_skill_id,
    learning_pool,
    load_hero_tables,
    skill_value,
)

from sgs.engine import RandomSource

from . import lookup
from .board import requirement_met
from .errors import ScriptError
from .rng import (
    convert_stream,
    reward_stream,
    shop_stream,
    uniform_sample,
    weighted_sample,
)
from .state import Id, RunState, SHOP_RELIC_OFFERS, SHOP_SKILL_OFFERS, equipped_skills, held_skills

__all__ = [
    "BOSS_COINS",
    "BOSS_PICK_ROUNDS",
    "BOSS_PICK_SIZE",
    "CONVERT_COIN_FLOOR",
    "CONVERT_FACTOR_TAPS",
    "EMPTY_POOL_COINS",
    "RARITY_LADDER",
    "accumulate",
    "battle_rounds",
    "clean_pool",
    "convert_coin_range",
    "convert_coins",
    "convert_factor",
    "convert_pool",
    "convert_target",
    "draw_boss_relic",
    "draw_candidates",
    "draw_random_relic",
    "enemy_reward",
    "named_pool_candidates",
    "rarity_pool",
    "round_sizes",
    "requirement_unmet_reason",
    "shop_stock",
    "skill_kingdom",
    "skill_price",
    "unowned_relics",
]

BOSS_PICK_ROUNDS: Final = 2
"""Boss 房的固定"两次三选一"（票 02 §8）：规则常数，数据关不掉。"""

BOSS_PICK_SIZE: Final = 3
"""Boss 房那两次的候选张数：三选一。"""

BOSS_COINS: Final = 15
"""Boss 房固定的 15 铜钱（票 02 §5 / §8）。"""

EMPTY_POOL_COINS: Final = RARITY_PRICES[Rarity.COMMON]
"""学习池空 ⇒ 这三铜钱（票 02 §3：按普通档价折）。"""


def accumulate(*rewards: Reward) -> Reward:
    """逐项相加（铜钱与三类 ``pick k`` 次数），票 03 §4 的"全队模板奖励累加"。"""
    return Reward(
        coins=sum(reward.coins for reward in rewards),
        pick1=sum(reward.pick1 for reward in rewards),
        pick2=sum(reward.pick2 for reward in rewards),
        pick3=sum(reward.pick3 for reward in rewards),
    )


def round_sizes(reward: Reward) -> tuple[int, ...]:
    """一个 ``Reward`` 的 k 选 1 轮次序列（每项 = 这一轮最多几张候选）。

    ``pick k`` 的**值**是轮次次数（票 03 §4 的字段语义）：``pick1: 2`` = 两轮各 1 张。
    小的在前（``pick1`` → ``pick2`` → ``pick3``），于是轮次与 ``script.reward:<节点>:<n>``
    的 ``n`` 一一对应、与模板书写顺序无关。
    """
    return (1,) * reward.pick1 + (2,) * reward.pick2 + (3,) * reward.pick3


def enemy_reward(*, enemy_templates: Sequence[str], library: ScriptLibrary) -> Reward:
    """本场敌方座位的模板奖励累加（队友模板的奖励不计：那不是战利品）。"""
    return accumulate(
        *(lookup.template_of(library, template_id).reward for template_id in enemy_templates)
    )


def battle_rounds(
    *, room: Room, enemy_templates: Sequence[str], library: ScriptLibrary
) -> tuple[int, ...]:
    """一场战斗结算时的 k 选 1 轮次序列（每项 = 候选张数）。

    - **Boss 房**：固定两次三选一（规则），**不**累加模板奖励（票 02 §8「Boss 战不另给
      标准奖励」），之后才是房间的 ``extra_reward``；
    - **非 Boss**：先累加敌方模板，再追加 ``extra_reward``。
    """
    battle = room.battle
    if battle is None:
        raise ScriptError(
            rule_id="script.rewards.not_a_battle_room",
            loc=room.id,
            reason=f"房间 {room.id!r} 没有 battle 载荷：算不出一场战斗的奖励",
        )
    sizes = (
        (BOSS_PICK_SIZE,) * BOSS_PICK_ROUNDS
        if room.is_boss
        else round_sizes(enemy_reward(enemy_templates=enemy_templates, library=library))
    )
    return tuple(sizes) + round_sizes(battle.extra_reward)


def clean_pool(run: RunState, value_table: SkillValueTable) -> tuple[str, ...]:
    """学习池 = 价值表里已启用的武将技能 − 已拥有（背包 ∪ 出战；票 02 §3）。"""
    return learning_pool(
        value_table,
        backpack=held_skills(run.backpack),
        equipped=equipped_skills(run.backpack),
    )


def draw_candidates(
    *,
    sizes: Sequence[int],
    pool: Sequence[str],
    value_table: SkillValueTable,
    seed: int,
    node_key: str,
    weights: Mapping[str, int] | None = None,
    index_offset: int = 0,
) -> tuple[tuple[Id, ...], ...]:
    """按轮次抽候选：第 ``n`` 轮走 ``script.reward:<节点>:<n + index_offset>``，**整场跨轮不放回**。

    跨轮不放回是票 17 的读法：票 02 §3 的"三张互不相同"管一轮，这里连跨轮也不重复，
    于是玩家不会在第二轮又看到上一轮放弃掉的那张（"重复技能折铜钱"那条兜底因此
    只服务于事件 / 商店这类奖励）。池子不够 ⇒ 后面几轮**有几张给几张**（可以是空轮，
    空轮在结算时折 :data:`EMPTY_POOL_COINS`）。

    ``weights`` 缺省（``None``）⇒ 按稀有度权重（60/25/12/3）抽，是旧票的口径；
    给了一张表 ⇒ 按它抽（``pick_skill`` 的**具名技能池**：池内重复 = 权重，spec §Q3），
    ``0`` / 缺项与 :func:`sgs.script.rng.weighted_sample` 同一条读法（永不抽中）。

    ``index_offset``：此次抽取在**本节点**里的起始下标。普通房间战恒为 0；同一个事件选项里
    前面已经抽过（连写两个 ``pick_skill`` / 先三选一后转战斗）时由调用方传已用掉的下标，
    于是"每一抽各占一个下标"（ADR-044）——不传就会出现两抽共用同一段随机数。
    """
    remaining = list(pool)
    rounds: list[tuple[Id, ...]] = []
    for index, size in enumerate(sizes):
        if weights is None:
            round_weights = {
                skill_id: RARITY_WEIGHTS[skill_value(value_table, skill_id).rarity]
                for skill_id in remaining
            }
        else:
            round_weights = {skill_id: weights.get(skill_id, 0) for skill_id in remaining}
        drawn = weighted_sample(
            pool=remaining,
            weights=round_weights,
            count=min(size, len(remaining)),
            source=reward_stream(seed, node_key, index + index_offset),
        )
        for skill_id in drawn:
            remaining.remove(skill_id)
        rounds.append(drawn)
    return tuple(rounds)


def rarity_pool(
    pool: Iterable[str], *, value_table: SkillValueTable, rarity: Rarity | None
) -> tuple[Id, ...]:
    """按**恰好**这一档过滤一串技能 id（``rarity is None`` ⇒ 原样返回，顺序保持）。

    ``pick_skill.rarity`` 的 two 个来源**共用这一处**（ADR-044）：具名技能池与学习池都按
    同一份价值表判档，池子不足 X 时仍是"有几张给几张"（由 :func:`draw_candidates` 的
    ``min(size, len(remaining))`` 兜住），一张都没有 ⇒ 空池折铜钱。
    """
    if rarity is None:
        return tuple(pool)
    return tuple(
        skill_id
        for skill_id in pool
        if skill_value(value_table, skill_id).rarity is rarity
    )


def named_pool_candidates(
    skill_pool: SkillPool,
    *,
    run: RunState,
    value_table: SkillValueTable,
    rarity: Rarity | None = None,
) -> tuple[tuple[Id, ...], dict[str, int]]:
    """``pick_skill.pool`` 的候选与权重（script-batch-2 票 02 §A）。

    与模板的随机技能同一套读法：池里**重复的 id = 更重的权重**（条目序保留首次出现的位置），
    再减已拥有（背包 ∪ 出战，:func:`held_skills` 一处读全），按 ``rarity`` 过滤（``exact``，
    :func:`rarity_pool`），最后排掉**载体是 NPC** 的技能（与学习池同一条"永不进池"纪律：
    池子是作者显式清单，但 ``npc.*`` 只授敌方座位）。
    返回的权重表只含留下来的候选；池子不足 X 张时由 :func:`draw_candidates` 的
    ``min(size, len(remaining))`` 兜住（有几张给几张）。
    """
    from sgs.skills import npc_skill_ids

    order: dict[str, int] = {}
    for skill_id in skill_pool.skills:
        order[skill_id] = order.get(skill_id, 0) + 1
    held = set(held_skills(run.backpack))
    npc_ids = npc_skill_ids()
    candidates = rarity_pool(
        (
            skill_id
            for skill_id in order
            if skill_id not in held and skill_id not in npc_ids
        ),
        value_table=value_table,
        rarity=rarity,
    )
    return candidates, {skill_id: order[skill_id] for skill_id in candidates}


def draw_boss_relic(
    *,
    run: RunState,
    value_table: SkillValueTable,
    seed: int,
    node_key: str,
    index: int,
) -> Id | None:
    """Boss 那 1 件遗物：从「已启用且未拥有」里均匀抽一件；无货 ⇒ ``None``。

    它排在**奖励序列的下一个** ``script.reward:<节点>:<n>``（``index`` = 技能轮数）：
    票 03 §5 的流表里没有"Boss 遗物"这一条，而它就属于这一场的奖励；票 33 补的
    ``script.relic:<节点>`` 是**事件随机给遗物**那条，与这里不是一回事（不共用字节）。
    """
    picked = uniform_sample(
        pool=unowned_relics(owned=run.relics, value_table=value_table),
        count=1,
        source=reward_stream(seed, node_key, index),
    )
    return picked[0] if picked else None


def unowned_relics(
    *, owned: Sequence[Id], value_table: SkillValueTable
) -> tuple[Id, ...]:
    """「已启用且**尚未拥有**」的遗物 id（按价值表的表序）：抽遗物的三处共用这一份候选口。

    三处 = 商店库存 / Boss 那 1 件 / 事件 ``grant_relic`` 的随机形态。``owned`` 读**调用方
    手上那一份清单**而不是 ``run.relics``：结算中途可能刚给过一件（同一选项里两个
    ``grant_relic``），从账本读才不会把同一件再抽出来一次。
    """
    return tuple(
        relic_id
        for relic_id, enabled in value_table.relics.items()
        if enabled and relic_id not in owned
    )


def draw_random_relic(
    *, owned: Sequence[Id], value_table: SkillValueTable, source: RandomSource
) -> Id | None:
    """事件 ``grant_relic`` **不写** ``relic`` 时：从未拥有的里均匀抽一件；无货 ⇒ ``None``。

    流由调用方给（``RandomSource``，不传名字）：结算走 ``script.relic:<节点>``
    （``rng.relic_stream``，M8 票 33 的第十一条）——战斗奖励的 ``script.reward:<节点>:<n>``
    与事件抽取 ``script.event:<节点>`` 各拿各的字节，同一节点里"随机给遗物"不会扰动它们；
    进节点时的**标签求值**走 ``script.tag:<节点>``（``rng.tag_stream``，M8 票 34）——那条流
    属于标签层，一抽都不借用事件 / 遗物流。两处都只拿工厂派生的 ``RandomSource``。

    ``None``（遗物全已拥有）的兜底不在这里做账：结算侧按既有折价（:data:`sgs.data.RELIC_PRICE`
    铜钱）落一条 ``RelicOffered(relic=None)``，与 Boss 那件遗物同一条规则。
    """
    picked = uniform_sample(
        pool=unowned_relics(owned=owned, value_table=value_table),
        count=1,
        source=source,
    )
    return picked[0] if picked else None


def shop_stock(
    *, run: RunState, value_table: SkillValueTable, seed: int, node_key: str
) -> tuple[tuple[Id, ...], tuple[Id, ...]]:
    """商店库存 = **6 技能 + 2 遗物**（票 03 §1）：一次抽完、售完不补货。

    技能走同一套稀有度权重（票 02 §4「商店库存用同一套权重抽 6 技能」）且**不卖已拥有**；
    遗物没有稀有度（票 02 §4），从「已启用且未拥有」里均匀抽。表里的货不足 ⇒ 有几张给几张。
    """
    stream = shop_stream(seed, node_key)
    pool = clean_pool(run, value_table)
    weights = {
        skill_id: RARITY_WEIGHTS[skill_value(value_table, skill_id).rarity]
        for skill_id in pool
    }
    skills = weighted_sample(
        pool=pool, weights=weights, count=SHOP_SKILL_OFFERS, source=stream
    )
    relics = uniform_sample(
        pool=unowned_relics(owned=run.relics, value_table=value_table),
        count=SHOP_RELIC_OFFERS,
        source=stream,
    )
    return skills, relics


def skill_price(value_table: SkillValueTable, skill_id: str) -> int:
    """一条技能的铜钱价：**它的稀有度价**（商店价 = 满包折价，票 02 §4）。"""
    return RARITY_PRICES[skill_value(value_table, skill_id).rarity]


# ---------------------------------------------------------------------------
# 条件判据（M8 票 14 / spec §4「条件在两处用同一判据」）
# ---------------------------------------------------------------------------


def requirement_unmet_reason(requirement: Requirement, run: RunState) -> str | None:
    """整份 ``RunState`` 上的条件判据：不成立时返回**可读原因**，成立返回 ``None``。

    这是事件选项**灰显**与**结算校验**共用的唯一判据（spec §4）：结算报错与网页载荷的
    灰显原因都调它，于是两处不可能判出不同结论；文案也只有这一份（前端只负责印出来）。
    副本全局技能的编译期条件（:func:`sgs.script.compile._when_holds`）同样读它——四个下限
    因此只有一处实现。

    边（``available_next``）**仍只读** ``flags`` / ``not_flags``
    （:func:`sgs.script.board.requirement_met`）：spec §4 的口径只扩事件选项与
    ``GlobalSkill.when``，边不进这张表。

    四个下限都是 run 级事实：``coins`` / ``morale`` / 背包里的技能条数
    （:func:`sgs.script.state.held_skills`，含出战槽）/ 兵的数量（没有兵 = 0）。
    多个条件同时不成立时逐条报出、用「；」连接，玩家一次就能看全还差什么。
    """
    reasons: list[str] = []
    if not requirement_met(requirement, run.flags):
        held = frozenset(run.flags)
        # 旗标那一半的**判据**已经由 requirement_met 给出；这里只把缺口写成一句话。
        reasons.extend(f"缺标签 {flag}" for flag in requirement.flags if flag not in held)
        reasons.extend(
            f"不能有标签 {flag}" for flag in requirement.not_flags if flag in held
        )
    if requirement.coins_min is not None and run.coins < requirement.coins_min:
        reasons.append(f"缺 {requirement.coins_min - run.coins} 枚铜钱")
    if requirement.morale_min is not None and run.morale < requirement.morale_min:
        reasons.append(f"缺 {requirement.morale_min - run.morale} 点士气")
    if requirement.skills_min is not None:
        missing = requirement.skills_min - len(held_skills(run.backpack))
        if missing > 0:
            reasons.append(f"缺 {missing} 条技能")
    if requirement.troop_min is not None:
        count = 0 if run.troop is None else run.troop.count
        if count < requirement.troop_min:
            reasons.append(f"缺 {requirement.troop_min - count} 名兵")
    return "；".join(reasons) or None


# ---------------------------------------------------------------------------
# 转化台（M8 票 06 / ADR-036；spec §6）
# ---------------------------------------------------------------------------

RARITY_LADDER: Final = (
    Rarity.COMMON,
    Rarity.RARE,
    Rarity.EPIC,
    Rarity.LEGENDARY,
)
"""稀有度的**阶梯**（从低到高）：ADR-036 要的那个"升一档"语义的唯一实现处。

此前四档只有枚举顺序与价表（:data:`sgs.data.RARITY_PRICES`）；价表回答"值多少铜钱"，
阶梯回答"升一档是哪一档"，两者不是一回事（价不是等差的）。加第五档时三张常数表一起改。
"""

CONVERT_FACTOR_TAPS: Final = ((1, 2), (3, 4), (1, 1), (5, 4))
"""铜钱因子的四个档（spec §6.5 的 ``factor ∈ [0.5, 1.25]``，取 0.25 的等距四档）。

用 ``(分子, 分母)`` 而不是浮点：铜钱是整数账，``floor(Σ × factor)`` 必须精确——
``15 × 0.75`` 在浮点里是 ``11.249999…``，取整会掉成 11 之外的东西。
"""

CONVERT_COIN_FLOOR: Final = 1
"""铜钱支的下限（spec §6.5「下限 1」）：折得再便宜也至少给 1。"""


@lru_cache(maxsize=None)
def _skill_kingdoms() -> Mapping[str, Kingdom]:
    """``技能 id → 拥有者武将的势力``（全量反向表；进程级缓存，与 :func:`load_hero_tables` 同姿态）。

    同一技能被多张武将牌引用时取**先出现**的那张（自制武将复用既有技能会这样）：表的顺序是
    ``load_hero_tables`` 的声明序 + 文件内顺序，稳定可复现。
    """
    found: dict[str, Kingdom] = {}
    for table in load_hero_tables():
        for hero in table.heroes:
            for skill in hero.skills:
                found.setdefault(hero_card_skill_id(hero, skill), hero.kingdom)
    return MappingProxyType(found)


def skill_kingdom(skill_id: str) -> Kingdom | None:
    """技能 id 的**拥有者武将**的势力（spec §6.1：不按中文名、也不按 id 前缀判）。

    NPC / 装备 / 遗物 / 未知 id 没有拥有者武将 ⇒ ``None``：这类技能不可投入转化台
    （结算侧按它判红，见 ``settle._convert_picks``）。
    """
    return _skill_kingdoms().get(skill_id)


def _rarity_rank(rarity: Rarity) -> int:
    """稀有度在 :data:`RARITY_LADDER` 里的位置（0 起）；比较与"升一档"都读它。"""
    return RARITY_LADDER.index(rarity)


def _next_rarity(rarity: Rarity) -> Rarity | None:
    """再上一档；已是最高档（传说）⇒ ``None``（"没有更高档"是事实，不是错误）。"""
    rank = _rarity_rank(rarity) + 1
    return RARITY_LADDER[rank] if rank < len(RARITY_LADDER) else None


def convert_pool(
    *,
    value_table: SkillValueTable,
    kingdom: Kingdom | None = None,
    rarity_min: Rarity | None = None,
    rarity_exact: Rarity | None = None,
    exclude: Iterable[str] = (),
) -> tuple[Id, ...]:
    """转化台的候选池（spec §6.3/§6.4）：已启用 ∧ 势力 ∧ 稀有度 ∧ 未在 ``exclude`` 里。

    三个筛选各有出处：``rarity_min`` = "稀有度 ≥ 投入最高档"（同势力支）、``rarity_exact`` =
    "恰好升一档"（稀有度支 / 叠加支）、``kingdom=None`` = 不限势力。

    ``exclude`` 是"已拥有"：同势力支按 spec §6.3 **排除已拥有**；升一档那一支按 §6.4 的
    字面**不**排除（池子只有"哪一档"，没有"你手里有没有"这条），于是产物可以是已拥有的一条，
    由结算侧既有的满包折价（``_hand_over_skill``）接手——那正是 §6.6 要的那条路，也是
    "产物已拥有 ⇒ 折价"在正常流程里唯一可达的形状。

    返回**表内顺序**（与 :meth:`SkillValueTable.enabled_skill_ids` 同序），抽取是否均匀归
    :func:`sgs.script.rng.uniform_sample`，本函数不取随机。
    """
    skipped = frozenset(exclude)
    return tuple(
        skill_id
        for skill_id in value_table.enabled_skill_ids()
        if skill_id not in skipped
        and (kingdom is None or skill_kingdom(skill_id) is kingdom)
        and (
            rarity_min is None
            or _rarity_rank(skill_value(value_table, skill_id).rarity)
            >= _rarity_rank(rarity_min)
        )
        and (
            rarity_exact is None
            or skill_value(value_table, skill_id).rarity is rarity_exact
        )
    )


def convert_target(
    *,
    picks: Sequence[str],
    owned: Iterable[str],
    value_table: SkillValueTable,
    seed: int,
    node_key: str,
) -> Id | None:
    """转化台的判定（spec §6 的 2 → 3 → 4），返回产物技能 id；``None`` = 走铜钱那一支。

    顺序固定：

    1. **三条同势力且稀有度全同** ⇒ 先试"同势力 ∧ 恰好升一档"（两条都生效，不二选一）；
    2. **同势力支** ⇒ 池 = 该势力 ∧ 稀有度 ≥ 投入最高档（排除已拥有）；
    3. **池空 / 只满足稀有度全同** ⇒ 升一档（不限势力，见 :func:`convert_pool` 的 ``exclude``
       口径）；
    4. 都不成立或池还空 ⇒ ``None``。

    三条同势力且最高档已是传说时，"升一档"没有档可退 ⇒ 由第 2 步的同势力池接手（
    spec §6.4「已是传说 ⇒ 退同势力」）；势力与稀有度**都**不齐 ⇒ 直接 ``None``：这时
    "退同势力"没有唯一的势力可用，硬挑一个就是编规则（见票 06 的 ``## Answer``）。

    ``owned`` 是判定那一刻**已拥有**的技能（结算侧传的是投入**之前**的背包：三条投入本就在
    背包里，故它们不会成为候选）。
    """
    owned = tuple(owned)
    kingdoms = tuple(skill_kingdom(pick) for pick in picks)
    rarities = tuple(skill_value(value_table, pick).rarity for pick in picks)
    same_kingdom = None not in kingdoms and len(set(kingdoms)) == 1
    same_rarity = len(set(rarities)) == 1
    top = max(rarities, key=_rarity_rank)
    up = _next_rarity(top)
    stream = convert_stream(seed, node_key)

    if same_kingdom and same_rarity and up is not None:
        pool = convert_pool(
            value_table=value_table,
            kingdom=kingdoms[0],
            rarity_exact=up,
            exclude=owned,
        )
        if pool:
            return uniform_sample(pool=pool, count=1, source=stream)[0]
    if same_kingdom:
        pool = convert_pool(
            value_table=value_table,
            kingdom=kingdoms[0],
            rarity_min=top,
            exclude=owned,
        )
        if pool:
            return uniform_sample(pool=pool, count=1, source=stream)[0]
    if (same_kingdom or same_rarity) and up is not None:
        pool = convert_pool(value_table=value_table, rarity_exact=up)
        if pool:
            return uniform_sample(pool=pool, count=1, source=stream)[0]
    return None


def convert_factor(*, seed: int, node_key: str) -> tuple[int, int]:
    """铜钱因子：``script.convert:<节点>`` 的第一抽从四档里均匀取一档，返回 ``(分子, 分母)``。

    一次结算只走一支（要么抽产物、要么折铜钱），故这个流在同一次结算里只有一处消耗；
    因子抽定之后不再重算——它落在 ``SkillsConverted.amount`` 与 ``RunState.coins`` 里
    （"进存档"，spec §6.5），续档不会再抽一次。
    """
    stream = convert_stream(seed, node_key)
    return CONVERT_FACTOR_TAPS[stream.randbelow(len(CONVERT_FACTOR_TAPS))]


def _convert_price(*, picks: Iterable[str], value_table: SkillValueTable) -> int:
    """Σ 稀有度价（spec §6.5 的 Σ RARITY_PRICES）：一张价表两用，不另写价。"""
    return sum(
        RARITY_PRICES[skill_value(value_table, pick).rarity] for pick in picks
    )


def convert_coins(
    *,
    picks: Iterable[str],
    value_table: SkillValueTable,
    seed: int,
    node_key: str,
) -> int:
    """铜钱支：``max(下限 1, floor(Σ 稀有度价 × factor))``（spec §6.5）。"""
    picks = tuple(picks)
    numerator, denominator = convert_factor(seed=seed, node_key=node_key)
    return max(
        CONVERT_COIN_FLOOR,
        _convert_price(picks=picks, value_table=value_table) * numerator // denominator,
    )


def convert_coin_range(
    *, picks: Iterable[str], value_table: SkillValueTable
) -> tuple[int, int]:
    """界面预览的铜钱区间：``floor(Σ×0.5) ~ floor(Σ×1.25)``（spec §6.5，下限 1）。

    它是**预览**（票 09 的槽下文案），与 :func:`convert_coins` 读同一份 Σ：预览给区间、
    结算才定档——两者共用这一段算术，预览不会与结算漂开。

    两端**从 :data:`CONVERT_FACTOR_TAPS` 现取**（最小 / 最大那一档），不另写 ``// 2`` /
    ``* 5 // 4``：四档里增删一档时，预览跟着表走，不会和 :func:`convert_factor` 各自一套。
    """
    total = _convert_price(picks=tuple(picks), value_table=value_table)
    low = min(CONVERT_FACTOR_TAPS, key=lambda tap: Fraction(*tap))
    high = max(CONVERT_FACTOR_TAPS, key=lambda tap: Fraction(*tap))
    return (
        max(CONVERT_COIN_FLOOR, total * low[0] // low[1]),
        max(CONVERT_COIN_FLOOR, total * high[0] // high[1]),
    )

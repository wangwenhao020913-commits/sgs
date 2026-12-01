"""剧本模式的**十二条子流**与两个取数工具（M7 票 17；票 03 §5 的表 / M8 票 11、33、34）。

随机**只**走 ``RandomSource(seed).substream("<用途>")``（``src/sgs/engine/rng.py``）：
派生是名字的纯函数，与创建顺序无关、不消耗根流，故**新增名字不扰动既有序列**。

十二条名字**一个不多一个不少**，字面量只住本模块（与 ``engine/rng.py`` 的
``*_SUBSTREAM`` 同一纪律：调用方拿工厂，不拿名字）：

===========================  ================================================
子流名                       用途
===========================  ================================================
``script.roster``            初始角色候选取 3
``script.bonus:<n>``         「能人志士」类主角的赠送选技（n = 0,1,…）
``script.battle:<节点>``     该场战斗的种子 + 副本全局技能的三档属性缩放
``script.enemy:<节点>:<座位>``  模板的随机技能抽取
``script.draw:<节点>``       按档抽敌人
``script.event:<节点>``      事件池抽事件（后果里的随机也从这里取）
``script.convert:<节点>``    转化台在**结算时**的那一次抽取（产物 **或** 铜钱因子）
``script.relic:<节点>``      事件效果 ``grant_relic`` 的**随机**那一抽（从未拥有的里抽）
``script.reward:<节点>:<n>`` 第 n 次 k 选 1 的候选抽取（Boss 那 1 件遗物排在最后）
``script.unknown:<节点>``    问号房揭晓
``script.shop:<节点>``       商店库存
``script.tag:<节点>``        进节点的标签求值 + 事件效果 ``random_tag``
===========================  ================================================

第十条是 M8 票 11 补登的：票 06 的转化因子原先在 ``rewards.py`` 里直拼
``"script.convert"`` 字面量，绕开了"名字只住本模块、调用方拿工厂"的纪律。它是**独立的一条**
（不复用 ``script.event``）：转化台的产物与铜钱因子是两回事，复用事件流会让"同一节点里事件
抽了事件"与"转化抽了产物"共用字节，审计时分不清哪一抽属于哪一拍。

第十一条是 M8 票 33 补登的：事件 ``grant_relic`` 不写 ``relic`` 时从未拥有的遗物里随机抽。
它**不复用** ``script.reward:<节点>:<n>``（那条流的 ``n`` 是战斗奖励的轮次；Boss 那 1 件
遗物就排在它后面），也不复用 ``script.event:<节点>``（同一节点里事件抽取 / ``open_reach``
的 ``random_one`` 已经在那条流上）：三件事共用一个字节序列，审计时分不清哪一抽属于哪一拍。
同一节点里"随机给遗物"与"战斗奖励 / 事件抽取"因此各拿各的字节、互不扰动。

第十二条是 M8 票 34 补登的（ADR-037）：进节点时按 ``TagRule`` 求值（效果里的随机，如
``grant_relic`` 的随机形态）与事件效果 ``random_tag`` 的抽签。它们**同属一拍**——同一次进入
里"标签给了一件遗物"与"标签随机换了 X 个标签"都记在 ``script.tag:<节点>`` 上；与
``script.relic`` / ``script.event`` 分开仍是审计判据（"这一抽属于标签层"）。

**没有 ``script.map:*``**：路线是作者编排的网格，不是随机结果（票 03 §0）。

``<节点>`` = :func:`sgs.script.progress_key` 的进度键 ``"<layer_id>/<node_id>"``（与
``pending.node_id`` 同形）：``Node.id`` 是**层内**编号，两层各有 ``n1`` 是常态，用进度键
才让每条子流在整轮里唯一。

``<座位>`` = **PveConfig 的绝对座位号**（0 号恒为主角；不按友 / 敌各自重编号），
这样"哪条子流属于哪个座位"在 header 里只有一种读法。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from sgs.engine import RandomSource

__all__ = [
    "CONVERT_SUBSTREAM",
    "RELIC_SUBSTREAM",
    "SCRIPT_SUBSTREAMS",
    "TAG_SUBSTREAM",
    "battle_stream",
    "bonus_stream",
    "convert_stream",
    "draw_stream",
    "enemy_stream",
    "event_stream",
    "relic_stream",
    "reward_stream",
    "roster_stream",
    "shop_stream",
    "tag_stream",
    "uniform_sample",
    "unknown_stream",
    "weighted_sample",
]

ROSTER_SUBSTREAM: Final = "script.roster"
"""初始角色候选取 3（票 03 §5）。"""

BONUS_SUBSTREAM: Final = "script.bonus"
"""「能人志士」类主角的赠送选技；``n`` 是第几次赠送。"""

BATTLE_SUBSTREAM: Final = "script.battle"
"""该场战斗的种子（``randbelow(2**64)``），之后是副本全局技能的三档缩放。"""

ENEMY_SUBSTREAM: Final = "script.enemy"
"""某个敌方 / 友方座位的模板随机技能抽取。"""

DRAW_SUBSTREAM: Final = "script.draw"
"""按档抽敌人（同 ``band`` 内无放回）。"""

EVENT_SUBSTREAM: Final = "script.event"
"""事件池抽事件 + 后果里的随机。"""

CONVERT_SUBSTREAM: Final = "script.convert"
"""转化台在结算时抽产物 / 铜钱因子（M8 票 06 / 票 11；spec §6.5）。"""

RELIC_SUBSTREAM: Final = "script.relic"
"""事件效果 ``grant_relic`` 的**随机**那一抽（M8 票 33）：从未拥有的遗物里均匀抽一件。"""

REWARD_SUBSTREAM: Final = "script.reward"
"""第 ``n`` 次 k 选 1 的候选抽取。"""

UNKNOWN_SUBSTREAM: Final = "script.unknown"
"""问号房揭晓（从加权池里抽一个房间）。"""

SHOP_SUBSTREAM: Final = "script.shop"
"""商店库存（6 技能 + 2 遗物）。"""

TAG_SUBSTREAM: Final = "script.tag"
"""进节点的 ``TagRule`` 求值 + 事件效果 ``random_tag``（M8 票 34 / ADR-037）。"""

SCRIPT_SUBSTREAMS: Final = (
    "script.roster",
    "script.bonus:<n>",
    "script.battle:<节点>",
    "script.enemy:<节点>:<座位>",
    "script.draw:<节点>",
    "script.event:<节点>",
    "script.convert:<节点>",
    "script.relic:<节点>",
    "script.reward:<节点>:<n>",
    "script.unknown:<节点>",
    "script.shop:<节点>",
    "script.tag:<节点>",
)
"""十二条名字的**冻结清单**（票 03 §5 的表 + M8 票 11 / 33 / 34）：测试拿它核"一个不多一个不少"。"""


def roster_stream(seed: int) -> RandomSource:
    """``script.roster``：初始角色候选取 3（票 03 §5）。"""
    return RandomSource(seed).substream(ROSTER_SUBSTREAM)


def bonus_stream(seed: int, n: int) -> RandomSource:
    """``script.bonus:<n>``：第 ``n`` 次赠送选技。"""
    return RandomSource(seed).substream(f"{BONUS_SUBSTREAM}:{_index(n, 'n')}")


def battle_stream(seed: int, node_id: str) -> RandomSource:
    """``script.battle:<节点>``：这一场的种子与副本全局技能的缩放。"""
    return RandomSource(seed).substream(f"{BATTLE_SUBSTREAM}:{_node(node_id)}")


def enemy_stream(seed: int, node_id: str, seat: int) -> RandomSource:
    """``script.enemy:<节点>:<座位>``：该座位的模板随机技能。"""
    return RandomSource(seed).substream(
        f"{ENEMY_SUBSTREAM}:{_node(node_id)}:{_index(seat, '座位')}"
    )


def draw_stream(seed: int, node_id: str) -> RandomSource:
    """``script.draw:<节点>``：按档抽敌人。"""
    return RandomSource(seed).substream(f"{DRAW_SUBSTREAM}:{_node(node_id)}")


def event_stream(seed: int, node_id: str) -> RandomSource:
    """``script.event:<节点>``：抽事件 + 后果里的随机。"""
    return RandomSource(seed).substream(f"{EVENT_SUBSTREAM}:{_node(node_id)}")


def convert_stream(seed: int, node_id: str) -> RandomSource:
    """``script.convert:<节点>``：转化台在结算时的那一次抽取（产物 **或** 铜钱因子）。

    M8 票 06 的判定 / 铜钱算术住 :mod:`sgs.script.rewards`，这里只给流：调用方（``rewards``）
    拿工厂，不拿名字（与其余九条同一纪律）。
    """
    return RandomSource(seed).substream(f"{CONVERT_SUBSTREAM}:{_node(node_id)}")


def reward_stream(seed: int, node_id: str, n: int) -> RandomSource:
    """``script.reward:<节点>:<n>``：第 ``n`` 次 k 选 1 的候选（``n`` 从 0 起）。"""
    return RandomSource(seed).substream(
        f"{REWARD_SUBSTREAM}:{_node(node_id)}:{_index(n, 'n')}"
    )


def relic_stream(seed: int, node_id: str) -> RandomSource:
    """``script.relic:<节点>``：事件 ``grant_relic`` 随机那一抽（从未拥有的遗物里挑）。

    M8 票 33 的第十一条。与 ``reward_stream`` 分开是**审计**判据（模块文档）：战斗奖励的
    轮次与"事件随机给遗物"是同一节点里的两拍，共用字节就分不清哪一抽属于哪一拍。
    """
    return RandomSource(seed).substream(f"{RELIC_SUBSTREAM}:{_node(node_id)}")


def unknown_stream(seed: int, node_id: str) -> RandomSource:
    """``script.unknown:<节点>``：问号房揭晓。"""
    return RandomSource(seed).substream(f"{UNKNOWN_SUBSTREAM}:{_node(node_id)}")


def shop_stream(seed: int, node_id: str) -> RandomSource:
    """``script.shop:<节点>``：商店库存。"""
    return RandomSource(seed).substream(f"{SHOP_SUBSTREAM}:{_node(node_id)}")


def tag_stream(seed: int, node_id: str) -> RandomSource:
    """``script.tag:<节点>``：进节点的标签求值 + 事件效果 ``random_tag``（M8 票 34）。

    ADR-037 只开这一条流：``TagRule`` 触发器效果里**唯一**那种随机（``grant_relic`` 不写
    ``relic`` 时的"随机给一件遗物"）与 ``random_tag`` 的抽签都在它上面按"进节点的一次求值"
    顺序取数——同 seed 同节点同结果，且不复用 ``script.relic:<节点>``（两者可能在同一节点
    各抽一次，共用字节就分不清哪一抽）。
    """
    return RandomSource(seed).substream(f"{TAG_SUBSTREAM}:{_node(node_id)}")


def uniform_sample(
    *, pool: Sequence[str], count: int, source: RandomSource
) -> tuple[str, ...]:
    """从 ``pool`` 里**无放回**均匀抽 ``count`` 个（不够就有几个给几个）。

    均匀抽用于"同档模板"与"技能池"这两处（票 03 §3 / §1：没有权重的条目）。
    逐张 ``randbelow(剩余张数)``，抽走的立刻从队列里去掉 ⇒ 结果里没有重复。
    """
    remaining = list(pool)
    picked: list[str] = []
    while remaining and len(picked) < count:
        picked.append(remaining.pop(source.randbelow(len(remaining))))
    return tuple(picked)


def weighted_sample(
    *,
    pool: Sequence[str],
    weights: Mapping[str, int],
    count: int,
    source: RandomSource,
) -> tuple[str, ...]:
    """从 ``pool`` 里**按权重无放回**抽 ``count`` 个（票 02 §4 的 60/25/12/3）。

    ``weights`` 缺项或为 ``0`` 的条目**永不抽中**（"禁用"的一种表达）；总权重为 0 ⇒
    提前收手（返回已抽到的）。逐张"累计权重轮盘 + 抽走即移除"，故结果里没有重复，
    且抽取权重是**剩余池**的口径（不放回）。
    """
    remaining = list(pool)
    picked: list[str] = []
    while remaining and len(picked) < count:
        wheel = [weights.get(item, 0) for item in remaining]
        total = sum(wheel)
        if total <= 0:
            break
        roll = source.randbelow(total)
        cursor = 0
        for index, weight in enumerate(wheel):
            cursor += weight
            if roll < cursor:
                picked.append(remaining.pop(index))
                break
    return tuple(picked)


def _node(node_id: str) -> str:
    """子流名里的 ``<节点>``：非空（进度键 ``"<layer_id>/<node_id>"``）。"""
    if not isinstance(node_id, str) or not node_id:
        raise ValueError(f"子流名里的节点必须是进度键形式的非空字符串，得到 {node_id!r}")
    return node_id


def _index(value: int, label: str) -> str:
    """子流名里的序号 / 座位号：非负整数（bool 不算整数）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"子流名里的{label}必须是非负整数，得到 {value!r}")
    return str(value)

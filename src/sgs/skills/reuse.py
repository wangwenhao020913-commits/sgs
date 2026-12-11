"""复用登记表 —— 复用快速通道的机读真源（``docs/agents/skill-authoring.md`` §3.4）。

**它回答两件事**：这条技能的结算实现**从仓里哪一条来的**、**它属于哪一档**。档位决定票面
要写多少（§3.4 的八项免写）与验收窗口的单位（A / C 一批一窗、B 一将一窗）。

**它不是机制**：不进记录流、不参与结算、不改任何一次派发——它只喂三处：参数化回归
（``tests/test_skill_reuse.py``）、收口工具、评审。所以表里加一行不会动一条金录像。

**谁能写它**：技能票。§3.4 的「复用表」就是它的票面形态，**没登记的复用 = 票面不完整**；
反过来，登记了但跟源技能形状对不上，``tests/test_skill_reuse.py`` 当场红。

**存量不回填**（用户 2026-12-16 裁定 Q15）：只有孙策 / 界孙策那批 7 条作为初始样本在表里，
更早的同源对各自已有测试，不靠这张表兜。
"""

from __future__ import annotations

from dataclasses import dataclass

REUSE_TIER = "复用"
"""A 档：同一条段机 / 同一个工厂 / 同一组钩子与接缝，差异只有全限定 id 与文案。"""

TWEAK_TIER = "小改"
"""B 档：同一条段机，差异还包括参数 / 条件 / 授予表 / 锁定位——``note`` 必须逐字写清。"""

SAME_TEXT_TIER = "同文对"
"""C 档：标版与界版**逐字同文**、行为相同，只有归属武将不同。"""

TIERS = (REUSE_TIER, TWEAK_TIER, SAME_TEXT_TIER)
"""三档按"改动面从小到大"排；表里的 ``tier`` 只许取这三个值之一。"""


@dataclass(frozen=True)
class Reuse:
    """一条复用登记：``source`` 是钱从哪来，``tier`` 是这次动了多少，``note`` 只有 B 档必填。"""

    source: str
    tier: str
    note: str = ""


REUSE: dict[str, Reuse] = {
    # ---- 神话再临-山包·孙策 / 界限突破-山包·界孙策（shanbao-sunce 票 01 / 02 回填） ----
    # 这两批 10 条技能里 8 条是"本体复用"（票面原话），下面 7 条是其中带新 id 的。
    # 【激昂】标版本身是这条链的源头（见下方 ``hero.jie_sunce.jiang``），故不登记。
    "hero.sunce.yingzi": Reuse("hero.zhouyu.yingzi", REUSE_TIER),
    "hero.sunce.yinghun": Reuse("hero.sunjian_mobile.yinghun", REUSE_TIER),
    "hero.jie_sunce.jiang": Reuse("hero.sunce.jiang", SAME_TEXT_TIER),
    "hero.jie_sunce.zhiba": Reuse(
        "hero.sunce.zhiba",
        SAME_TEXT_TIER,
        note="「若你已觉醒」读界魂姿（`_ZHIBA_HUNZI` 一条字典项不同），其余共用",
    ),
    "hero.jie_sunce.yinghun": Reuse("hero.sunce.yinghun", SAME_TEXT_TIER),
    "hero.jie_sunce.yingzi": Reuse("hero.jie_zhouyu.yingzi", REUSE_TIER),
    "hero.jie_sunce.hunzi": Reuse(
        "hero.sunce.hunzi",
        TWEAK_TIER,
        note="条件「体力值为1」→「体力值小于3」；授予表换界版英姿 / 英魂；文案一句",
    ),
    # ---- SP武将组12·王元姬的两条 ☆ 派生（sp12-wangyuanji 票 01） ----
    # 【谦冲】① 的「视为拥有」把两条别人家的锁定 / 触发技搬到王元姬身上：**逐字同文、
    # 同一个回调 / 同一个工厂**，差异只有全限定 id（与数据侧 `granted_by`）。
    "hero.wangyuanji.weimu": Reuse("hero.jiaxu_mobile.weimu", SAME_TEXT_TIER),
    "hero.wangyuanji.mingzhe": Reuse("hero.zhugejin.mingzhe", SAME_TEXT_TIER),
}
"""新技能 id → 源技能 id / 档位 / （B 档必填的）差异。"""

__all__ = [
    "REUSE",
    "REUSE_TIER",
    "Reuse",
    "SAME_TEXT_TIER",
    "TIERS",
    "TWEAK_TIER",
]

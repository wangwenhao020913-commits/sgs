"""复用登记表 —— 复用快速通道的机读真源（``docs/agents/skill-authoring.md`` §3.4）。

**它回答两件事**：这条技能的结算实现**从仓里哪一条来的**、**它属于哪一档**。档位决定票面
要写多少（§3.4 的八项免写）与验收窗口的单位（A / C 一批一窗、B 一将一窗）。

**多源（组合复用）**：一条登记可以引用**多段**来源——主体段（``source``）+ 机制段 1..N
（``parts``）。每段必须落在**一个可解析的源码符号**上（``Part.anchor`` = ``<仓内路径>:<符号>``，
``tests/test_skill_reuse.py`` 逐段核）；没有落点的"参考某条技能" = 注释，表里不收。多源
**只许「小改」**（A / C 的免签建立在"差异只有 id 与文案"上），且 ``parts`` 非空时
``parts[0].source`` 必须等于 ``source``——主体段也要写清借的是本体哪几行。存量 9 条是单源
形态（``parts`` 为空），一字未改。

**它不是机制**：不进记录流、不参与结算、不改任何一次派发——它只喂四处：参数化回归
（``tests/test_skill_reuse.py``）、文档漂移审计（``tests/test_skill_authoring_docs.py``）、
sp12 的文案锚（``tests/test_hero_sp12.py``）、相似技能工具（``tools/similar_skills.py``）。
（``tools/hero_add_closeout.py`` **不** import 它。）所以表里加一行不会动一条金录像。

**谁能写它**：技能票。§3.4 的「复用表」就是它的票面形态，**没登记的复用 = 票面不完整**；
反过来，登记了但跟源技能形状对不上（或 ``parts`` / ``anchor`` 坏了），
``tests/test_skill_reuse.py`` 当场红。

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
class Part:
    """多源登记里的一段：``source`` 是这一段从哪来，``anchor`` 是**借的是哪几行**。

    ``anchor`` 的写法固定为 ``<仓内路径>:<符号>``（如
    ``src/sgs/skills/active.py:_gave_to``）：路径相对仓根，符号要能在该文件里解析成
    def / class / 赋值 / import。**没有落点的条目 = 注释**——缺原语就去开框架票，
    这张表不解决"原语缺失"（``docs/agents/skill-authoring.md`` §3.4「组合复用」）。
    """

    source: str
    anchor: str
    note: str = ""


@dataclass(frozen=True)
class Reuse:
    """一条复用登记：``source`` 是钱从哪来，``tier`` 是这次动了多少，``note`` 只有 B 档必填。

    ``parts`` 是多源的**机制段**（空 = 单源，存量形态）：非空时它是"主体段 + 机制段 1..N"的
    完整列表，``parts[0]`` 即主体段，且 ``parts[0].source`` 必须等于 ``source``。
    """

    source: str
    tier: str
    note: str = ""
    parts: tuple[Part, ...] = ()


REUSE: dict[str, Reuse] = {
    # ---- 神话再临-山包·孙策 / 界限突破-山包·界孙策（shanbao-sunce 票 01 / 02 回填） ----
    # 这两批 10 条技能里 8 条是"本体复用"（票面原话），下面 7 条是其中带新 id 的。
    # 【激昂】标版本身是这条链的源头（见下方 ``hero.jie_sunce.jiang``），故不登记。
    # ---- 一将成名-2011·移动版 / 界一将成名-2011·移动版：曹植 / 界曹植【落英】----
    # （yijiang-2011-caozhi 票 01 / 02；用户 2026-12-16 签 G1/G2 + 「剧本签认」）
    # 标 / 界**逐字同文**（「当其他角色的♣️牌因判定或弃置而置入弃牌堆时，你可以获得之。」），
    # 行为、读法、边界全部继承票 01（触发一次、从这一批里获得任意张）⇒ C 档同文对，不签。
    "hero.jie_caozhi_mobile.luoying": Reuse(
        "hero.caozhi_mobile.luoying", SAME_TEXT_TIER
    ),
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
    # ---- 界限突破-火包·界典韦移动版【强袭】（jie-huo-dianwei 票 02） ----
    # **首个真实多源登记**（§3.4「组合复用（多源 B 档）」）：主体段 = 典韦移动版【强袭】的
    # **同一个段机**（`_qiangxi_effect` 现在按 frame 的 `skill_id` 读 `_QIANGXI_VARIANTS`，
    # 两版共用）；机制段 = 界刘备【仁德】的逐目标记账。差异逐字见 `note`。
    "hero.jie_dianwei_mobile.qiangxi": Reuse(
        "hero.dianwei_mobile.qiangxi",
        TWEAK_TIER,
        note=(
            "次数「出牌阶段限一次」→「出牌阶段对每名角色限一次」（不落 `_USED`，改记逐目标"
            "位段 `_GIVEN_TO_MASK`）；目标池再收窄掉本出牌阶段已被指定过的座位；弃武器的"
            "死路判据同步收窄（弃后仍须有没打过的目标）；文案按素材逐字"
        ),
        parts=(
            Part(
                "hero.dianwei_mobile.qiangxi",
                "src/sgs/skills/active.py:_qiangxi_effect",
                "借：代价二选一 →（弃武器才选牌）→ 选目标 → 付代价 → 1 点伤害的提交点次序；"
                "不照搬「出牌阶段限一次」那一条 `_USED` 闸",
            ),
            Part(
                "hero.dianwei_mobile.qiangxi",
                "src/sgs/skills/active.py:_qiangxi_options",
                "借：代价选项的收窄（没有可弃的武器牌 ⇒ 那一项不出现，不置灰）",
            ),
            Part(
                "hero.dianwei_mobile.qiangxi",
                "src/sgs/skills/active.py:_qiangxi_discardable_weapons",
                "借：\"弃了也够不着人\"的死路判据；界版把\"够不着\"换成\"没打过\"",
            ),
            Part(
                "hero.jie_liubei.rende",
                "src/sgs/skills/active.py:_gave_to",
                "借：逐目标记账的读口（本阶段已指定过的座位集合）",
            ),
            Part(
                "hero.jie_liubei.rende",
                "src/sgs/skills/active.py:_mark_gave_to",
                "借：同一写口（提交点落位；键是实例键 ⇒ 与两种仁德各写各的位，不撞号）",
            ),
            Part(
                "hero.jie_liubei.rende",
                "src/sgs/skills/catalog.py:_GIVEN_TO_MASK",
                "借：位段定义（作用域 = 本出牌阶段，与 A 族阶段位同一复位点）；不新开位段",
            ),
        ),
    ),
    # ---- 界限突破-火包·界庞德移动版【马术】（jie-huo-pangde 票 01） ----
    # 第五条同形实例：牌面与文案逐字相同、**同一个** `_mashu_distance` 回调，差异只有
    # 全限定 id ⇒ A 档（不签）。`requirement` 也逐字相同。
    "hero.jie_pangde_mobile.mashu": Reuse("hero.pangde_mobile.mashu", REUSE_TIER),
    # ---- 界限突破-林包·界曹丕移动版（jie-lin-batch 票 01；用户 2026-12-13 签） ----
    # 【颂威】A 档：同一条 `JUDGE_CARD_AFTER_EFFECT` 钩子 / 同一个 `SONGWEI_FLOW` /
    # 同一个 `_songwei_plan`，差异只有全限定 id 与文案（「其」→「该角色」）。
    "hero.jie_caopi_mobile.songwei": Reuse("hero.caopi_mobile.songwei", REUSE_TIER),
    # 【行殇】B 档（多源）：主体 = 曹丕移动版的搬牌体；机制段 = 【暴虐】的 RECOVER 帧。
    "hero.jie_caopi_mobile.xingshang": Reuse(
        "hero.caopi_mobile.xingshang",
        TWEAK_TIER,
        note=(
            "新增一步二选一（获得其所有牌 / 回复1点体力）；触发条件从「死者两区非空」放宽为"
            "「死者不是自己 ∧ 终局未判定 ∧ 两项里至少一项有收益」（两项都无收益时连问都不发）；"
            "文案按素材逐字"
        ),
        parts=(
            Part(
                "hero.caopi_mobile.xingshang",
                "src/sgs/skills/death_after.py:_xingshang",
                "借：两区定格 + 逐区一条 card_move + 不派发「失去牌后」+ 终局闸与三个帧私有游标",
            ),
            Part(
                "hero.dongzhuo_mobile.baonue",
                "src/sgs/skills/lord_request.py:_baonue_effect",
                "借：RECOVER 帧回复 1 点（满体力不压零变化帧）",
            ),
        ),
    ),
    # 【放逐】B 档（四源多源）：主体 = 曹丕移动版的选座 / 翻面 / 摸 X / X 定格；机制段 =
    # 【反间】的「选项交给目标答」、【英魂】的目标自选弃置（跨区分组）、【崩坏】的失体力帧。
    "hero.jie_caopi_mobile.fangzhu": Reuse(
        "hero.caopi_mobile.fangzhu",
        TWEAK_TIER,
        note=(
            "选项由**目标**答（`PickOption(actor=目标)`，选项步不进预发动清单）；选项 1 改成"
            "「先摸 X 张、后翻面」（移动版是先翻后摸）；选项 2 = 目标弃置 X 张（手牌 + 装备；"
            "**不足 X 张时该选项置灰不可选**，用户 2026-12-13 改判）后失去 1 点体力；文案按素材逐字"
        ),
        parts=(
            Part(
                "hero.caopi_mobile.fangzhu",
                "src/sgs/skills/damage_after.py:_fangzhu_effect",
                "借：X 发动时定格 + 翻面 toggle + 摸牌游标；不照搬次序（先翻后摸 → 先摸后翻）",
            ),
            Part(
                "hero.zhouyu.fanjian",
                "src/sgs/skills/active.py:FANJIAN_FLOW",
                "借：`PickOption(actor=<前一步选中的座位>)`——把选项步交给别人答的那一段",
            ),
            Part(
                "hero.sunjian_mobile.yinghun",
                "src/sgs/skills/hero_lin.py:_yinghun_effect",
                "借：目标自选弃置 + 按来源区分组逐组搬（`move_in_frame` 一次一个来源区）",
            ),
            Part(
                "hero.dongzhuo_mobile.bengkuai",
                "src/sgs/skills/hero_lin.py:_bengkuai_effect",
                "借：失去体力 = 压 LIFE_DECREASE 帧（无来源、不兜底）",
            ),
        ),
    ),
    # ---- 界限突破-林包·界董卓移动版（jie-lin-batch 票 02；用户 2026-12-13 签） ----
    # 【酒池】B 档（多源）：主体 = 董卓移动版的同一条单源转化；机制段 = 【黩武】的单技能失效
    # （②「本回合崩坏失效」）。
    "hero.jie_dongzhuo_mobile.jiuchi": Reuse(
        "hero.dongzhuo_mobile.jiuchi",
        TWEAK_TIER,
        note=(
            "新增 ②「当你使用【酒】【杀】造成伤害后，本回合『崩坏』失效」= `DAMAGE_AFTER_DEAL` "
            "强制钩子（判据 = 伤害帧 `deal_bonus > 0`）；转化的源区 / 产物 / 濒死自救（PEACH 档）"
            "与移动版逐条相同；文案按素材逐字"
        ),
        parts=(
            Part(
                "hero.dongzhuo_mobile.jiuchi",
                "src/sgs/skills/heroes.py:CONVERSION_SKILLS",
                "借：黑桃手牌 →【酒】的单源转化（含 `CandidateScope.PEACH` 的濒死自救与产物闸门）",
            ),
            Part(
                "hero.zhugeke_mobile.duwu",
                "src/sgs/engine/game.py:suppress_skills",
                "借：单技能失效（`predicate=SELF` + `scope=TURN`，回合末自动恢复）",
            ),
        ),
    ),
    # 【肉林】/【崩坏】/【暴虐】A 档：同一个回调 / 同一条声明，只差全限定 id 与文案。
    "hero.jie_dongzhuo_mobile.roulin": Reuse("hero.dongzhuo_mobile.roulin", REUSE_TIER),
    "hero.jie_dongzhuo_mobile.bengkuai": Reuse("hero.dongzhuo_mobile.bengkuai", REUSE_TIER),
    "hero.jie_dongzhuo_mobile.baonue": Reuse("hero.dongzhuo_mobile.baonue", REUSE_TIER),
}
"""新技能 id → 源技能 id / 档位 / （B 档必填的）差异。"""

__all__ = [
    "Part",
    "REUSE",
    "REUSE_TIER",
    "Reuse",
    "SAME_TEXT_TIER",
    "TIERS",
    "TWEAK_TIER",
]

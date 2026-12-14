"""强制段的**亮字名单**（skills-voice 票 01）：这张表决定"哪些强制段要亮墨字"。

背景（``.scratch/skills-voice/spec.md`` §2 / §5）：引擎的发动缓冲
(:attr:`~sgs.engine.game.Engine.skill_activations`) 今天只在
:attr:`~sgs.skills.catalog.Hook.announce` 显式声明时写一条——全仓只有 6 条这么写，
于是 **28 条"真的跑过"的强制段一条事件都不产**（矢北 / 狂骨 / 掠影 / 莺舞 / 界英姿 /
青釭剑 …）。用户 2026-12-04 裁定：这 28 条**全部亮字**（有素材的同时出声）。

为什么是**名单**而不是"把缺省翻成 True"：翻缺省会连带改变未来新增强制段的表现，而这张票
只想收拾已知的 28 条；名单也让"以后关掉某一条"变成删一行。名单里的每一条都必须真实存在
（``tests/test_skill_activations.py`` 机械核对），防止拼错 id 静默失效。

**它不是规则事实**：一个读者都没有（规则层不看），只影响表现层（墨字）。
"""

from __future__ import annotations

from typing import Final

__all__ = ["INK_FORCED", "forced_ink"]

INK_FORCED: Final[frozenset[str]] = frozenset(
    {
        # 装备（无武将块，墨字会被演出层丢弃；留着是为了口径完整）
        "equip.qinggang_sword",
        "equip.silver_lion",
        # 武将强制段：每一条都在"真的跑了"时才进这张表（名单 = 表现策展，不是触发判据）
        "hero.dongzhuo_mobile.bengkuai",  # 崩坏
        # yijiang-2011-caozhi 票 02：界曹植【成章】（觉醒是一次可见转变；公告藏在 `zero_step_effect` 的闭包里，静态审计看不见，故按名单声明）。
        "hero.jie_caozhi_mobile.chengzhang",  # 成章
        "hero.feng_guanyu.yiyun",  # 义云
        "hero.jie_huanggai.zhaxiang",  # 诈降
        "hero.jie_huaxiong.yaowu",  # 耀武
        "hero.jie_jushou_mobile.shibei",  # 矢北（界沮授移动版）
        "hero.jie_xusheng_mobile.pojun_return",  # 破军（归还段）
        "hero.jie_zhouyu.yingzi",  # 英姿
        "hero.jushou.shibei",  # 矢北（沮授）
        "hero.maliang.zishu",  # 自书
        "hero.mou_liucheng.lveying",  # 掠影
        "hero.mou_liucheng.yingwu",  # 莺舞
        "hero.pangtong_sp.zhanji",  # 展骥
        # 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）：天涛是**锁定阶段体**（不问即跑）、
        # 回天② 是**强制致死段**（每轮开始时"发动过就死"）——两条都在"真的跑了"时亮字。
        "hero.shen_jiangwei.tiantao",  # 天涛
        "hero.shen_jiangwei.huitian",  # 回天（② 每轮开始时的死亡）
        # 自制包·锋·关羽（homebrew-voice-awakened 票 05）：觉醒技的强制段（条件满足不问即跑）
        # 本来一条事件都不产 ⇒【心汉】的三条台词永远是哑的。用户 2026-12-07 签"觉醒那句要出声"。
        "hero.feng_guanyu.xinhan",  # 心汉（觉醒）
        "hero.qunying_luxun.lianying",  # 连营（「锋势」陆逊）
        "hero.shen_ganning.jieying_mark",  # 劫营（「营」标记段）
        "hero.shen_guanyu_mobile.wuhun",  # 武魂
        "hero.tao_caocao.hongzhi",  # 鸿志
        "hero.weiyan.kuanggu",  # 狂骨
        "hero.wuming.tiancheng",  # 天成
        # SP武将组12·王元姬（sp12-wangyuanji 票 01）：【尚俭】是锁定技 + **强制摸牌**、
        # 没有任何询问面（用户 2026-12-16 签 Q3）⇒ 墨字是它"真的跑了"的唯一信号。
        "hero.wangyuanji.shangjian",  # 尚俭
        "hero.wuyi.benxi",  # 奔袭
        "hero.xusheng_mobile.pojun_return",  # 破军（归还段）
        "hero.zhangchunhua_mobile.jueqing",  # 绝情
        "hero.zhujun.houfeng_mark",  # 厚俸（奖励段）
        "hero.zuoci.huashen",  # 化身
        # jie-shan-batch 票 04：界左慈【化身】同形（① 游戏开始 + ② 回合开始 / 结束都是
        # 强制段、一条事件都不产）—— 不登记就永远是哑的（台词素材盘上有 化身 1/2）。
        "hero.jie_zuoci.huashen",  # 化身（界左慈）
        # 谋攻篇-能包·谋姜维【挑衅】②（mou-jiangwei 票 01）：弃牌阶段弃置牌后**自动**获得蓄力点
        # 的强制段（牌面没有「可以」）——用户 2026-12-08 窗口口径：「增加蓄力点时播放墨字语音」。
        # ①（出牌阶段的主动段）本来就由发动记录亮字，同一个 id 进名单不影响它。
        "hero.mou_jiangwei.taoxin",
        # 觉醒技（script-batch-2 票 05）：12 条觉醒技里 6 条一条事件都不产——觉醒技是强制段，
        # 派发环默认静默（`Hook.announce` 缺省 False），于是台词素材再全也不出声。用户
        # 2026-12-09 裁定这 6 条全部亮字；语音由接入层按技能原主 + 技能中文名查
        # `voice/<觉醒技>/`（【潜心】那条素材随本票搬进仓）。另外 6 条在自己的 effect 里
        # 手调 `announce_skill`（心汉 / 自立×2 / 志继·姜维 / 覆朝 / 迂难），**不进**这张名单
        # ——否则同一次觉醒会飘两遍（派发环一条 + effect 一条）。
        "hero.jie_lvmeng.qinxue",  # 勤学（觉醒）
        "hero.jie_xushu.qianxue",  # 潜心（觉醒）
        "hero.lukang_mobile.poshi",  # 破势（觉醒）
        "hero.mou_jiangwei.zhiji",  # 志继（谋姜维觉醒）
        "hero.shen_guojia.tianyi",  # 天翊（觉醒）
        "hero.sunshangxiang_sp.fanxiang",  # 返乡（觉醒）
        # SP武将组12·赵统赵广（sp12-zhaotong-zhaoguang 票 01）：【龙渊】是觉醒技（强制段、
        # 不出示询问），台词素材 `赵统赵广_龙渊_1/2.mp3` 已在素材盘 ⇒ 进名单才出声。
        "hero.zhaotong_zhaoguang.longyuan",  # 龙渊（觉醒）
        # 非武将（无武将块，同上）
        "npc.wrath",  # 嗜血
        "relic.extra_start_hand",  # 起始手牌+1
    }
)
"""强制段的全限定技能 id（用户 2026-12-04 终裁：首名单 28 条全部亮字；整军改挂新锚点；
2026-12-07 追加锋·关羽【心汉】；2026-12-09 追加 6 条觉醒技，现 37 条）。"""


def forced_ink(skill_id: str) -> bool:
    """这条技能的强制段要不要亮墨字（名单外一律 ``False``，不猜）。"""
    return str(skill_id) in INK_FORCED

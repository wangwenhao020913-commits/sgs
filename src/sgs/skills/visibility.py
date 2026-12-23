"""可见性表：每一步答案在公开面上的处置（ai-view 票 05；spec §2.4）。

**只登记边界，不登记语义**：值回答"答案值进不进公开面、以哪一种形态进"，不回答
"这一步意味着什么"（语义由权重学，不手写；见 spec §2.3）。闭集三值见
:class:`StepVisibility`。

这张表为什么住在这里、而不是塞进 ``catalog.py``：``SkillDef`` 的各族构造器分散在
二十多个模块里，把逐技能的行写回各构造器等于让"边界"跟着"执行结构"走；而
``SkillFlow`` 也不收它（执行结构与事实面结构随不同原因变化，绑死会让每次改动互相牵扯）。
于是：

- **唯一真源** = 本模块的两张表（技能步骤 / 卡牌解析步骤）；
- **合并点** = ``catalog.CATALOG`` 的字典推导（``step_visibility`` 字段的唯一生产者）；
- **将来的读取方** = 票 06 的投影；本票只登记边界并让**未登记的新步骤**判红。

两道断言（``tests/test_visibility_table.py``，票档门禁）：

1. ``FLOWS`` 里每条流水线的每个叶子步骤都必须登记；
2. 登记的每个键都必须在该技能的某条流水线里真实存在——**不静默落默认**。

行的派生与核对由 ``tools/dump_public_surface.py`` 完成：它从各 ``SkillFlow`` / ``Hook``
派生出 ``(技能, 步骤名, kind, 默认可见性)`` 给人确认默认值 / 改例外，而不是让人从零
枚举一百多条技能。**默认值不参与运行期**：表里每一行都是显式登记的。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import TypeAlias

__all__ = [
    "CARD_RESOLUTION_VISIBILITY",
    "STEP_VISIBILITY",
    "StepVisibility",
]


class StepVisibility(str, Enum):
    """一步**答案**在公开面上的处置（闭集三值；spec §2.4）。

    - ``PUBLIC``：这一步的答案公开（选目标 / 选选项 / 弃置一张牌 / 亮出一张牌，如
      【离间】的 ``user`` / ``victim``、制衡的 ``card``）；
    - ``HIDDEN``：不公开（观星的摆放、选牌时的扣置、【蛊惑】扣置的是哪一张、手牌交到
      别人手里，牌面仍在隐藏区）；
    - ``CLAIM``：公开面只装**声称值**，真值永不进视图（【蛊惑】声明的牌名）。

    **键 = 步骤名，不是步序**：界【离间】与标准【离间】的选择次序相反、三个键一字不改；
    按第几步索引会当场错位。
    """

    PUBLIC = "PUBLIC"
    HIDDEN = "HIDDEN"
    CLAIM = "CLAIM"


StepVisibilityTable: TypeAlias = Mapping[str, Mapping[str, StepVisibility]]
"""``(技能 id / card:<牌名>) -> 步骤名 -> 值``（本模块两张表的共同形状）。"""


STEP_VISIBILITY: StepVisibilityTable = {
    "equip.axe": {"card": StepVisibility.PUBLIC},
    "equip.green_dragon_blade": {"card": StepVisibility.PUBLIC},
    "equip.qilin_bow": {"card": StepVisibility.PUBLIC},
    # doudizhu 票 07：地主【飞扬】的两步都是"弃置进弃牌堆"（代价 2 张手牌 / 效果 1 张
    # 判定区牌）⇒ 公开。步骤键是声明里的 `cost` / `judge`，不是手抄的牌名。
    "mode.doudizhu.feiyang": {
        "cost": StepVisibility.PUBLIC,
        "judge": StepVisibility.PUBLIC,
    },
    # shan-caiwenji 票 03：蔡文姬【悲歌】的成本步（弃置一张自己的牌，进弃牌堆 ⇒ 公开）。
    # **只登记流水线叶子步骤**：♣ 分支的 `discard`（伤害来源弃两张）是**手写询问**、不在
    # `SkillFlow` 里，登记了就是"幽灵登记"（`tests/test_visibility_table.py` 第 2 条）。
    "hero.caiwenji.bange": {"card": StepVisibility.PUBLIC},
    # jie-shan-batch 票 01：界蔡文姬【悲歌】的成本步（同标版：只登记流水线叶子 `card`；
    # ♣ 的 `discard` 是手写询问、不登）。
    "hero.jie_caiwenji.bange": {"card": StepVisibility.PUBLIC},
    "hero.caopi_mobile.fangzhu": {"seat": StepVisibility.PUBLIC},
    # jie-lin-batch 票 01：界曹丕移动版 —— 放逐的座位步 + 目标选项步（都公开）、行殇的
    # 二选一（公开）。选项步的应答者是**目标**，可见性与移动版【放逐】的座位步同档。
    "hero.jie_caopi_mobile.fangzhu": {
        "seat": StepVisibility.PUBLIC,
        "option": StepVisibility.PUBLIC,
    },
    "hero.jie_caopi_mobile.xingshang": {"option": StepVisibility.PUBLIC},
    # jie-lin-batch 票 02：界董卓移动版【崩坏】（与移动版同一份段机 ⇒ 同一格可见性）。
    "hero.jie_dongzhuo_mobile.bengkuai": {"option": StepVisibility.PUBLIC},
    "hero.caozhen_mobile.sidi": {"card": StepVisibility.PUBLIC},
    # 背水批·票 01：陈武董袭【毅烈】（选项步，闭集恒公开）/【奋命】（座位步，公开）。
    "hero.chenwu_dongxi.yilie": {"option": StepVisibility.PUBLIC},
    "hero.chenwu_dongxi.fenming": {"seat": StepVisibility.PUBLIC},
    # yijiang-2011-chengong-masu 票 01：陈宫【明策】——选中的那张牌随"交给"进接收者手牌，
    # 身份不公开（与【仁德】的同形成本步同一条：HIDDEN）；接收者是座位事实 ⇒ PUBLIC。
    "hero.chengong.mingce": {
        "card": StepVisibility.HIDDEN,
        "receiver": StepVisibility.PUBLIC,
    },
    # yijiang-2011-chengong-masu 票 02：马谡【散谣】——弃进弃牌堆（公开），目标座位公开。
    "hero.masu.sanyao": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    # yijiang-2013-manchong-caochong 票 01：满宠两条——【峻刑】弃进弃牌堆（公开）/ 目标座位
    # 公开；【御策】展示的那张牌落 card_reveal（公开事实，牌不离开手牌）。
    "hero.manchong.junxing": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.manchong.yuce": {"card": StepVisibility.PUBLIC},
    # 同票 02：曹冲【仁心】——弃置一张装备牌（进弃牌堆，公开）。
    "hero.caochong.renxin": {"card": StepVisibility.PUBLIC},
    # xiuli-qiankun-1 票 02：孙茹【影箭】——唯一的一步是"这张虚拟【杀】打谁"，座位事实
    # 本来就在牌桌上公开（与【突袭】/【散谣】的座位步同一条口径）。
    "hero.sunru.yingjian": {"seat": StepVisibility.PUBLIC},
    "hero.chenqun.dingpin": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.chenzhen.shameng": {
        "card1": StepVisibility.PUBLIC,
        "card2": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.daqiao.liuli": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.dianwei_mobile.qiangxi": {"option": StepVisibility.PUBLIC},
    # 界典韦移动版【强袭】（jie-huo-dianwei 票 02）：与标版**同一份段机**的代价选项步
    # （选「失去体力」还是「弃一张武器牌」是公开选择）。目标 / 选牌两步是手写的，不在叶子步骤里。
    "hero.jie_dianwei_mobile.qiangxi": {"option": StepVisibility.PUBLIC},
    "hero.diaochan.lijian": {
        "card": StepVisibility.PUBLIC,
        "user": StepVisibility.PUBLIC,
        "victim": StepVisibility.PUBLIC,
    },
    "hero.dongzhuo_mobile.bengkuai": {"option": StepVisibility.PUBLIC},
    # sp10-zhangyi 票 01：张翼【执义】——选项步是**公开选择**（二选一）。牌名 / 座位两步
    # 是手写的（不在流水线的叶子步骤里；`dump_public_surface` 的派生集合只收叶子步骤），
    # 走缺省 = 不裁剪。
    "hero.zhangyi.zhiyi": {"option": StepVisibility.PUBLIC},
    # sp12-wangyuanji 票 01：王元姬【谦冲】② ——本阶段所选牌的大类是**公开声明**
    # （座位标签「<类型>：无次数距离限制」就画在武将块上，人人看得见）⇒ PUBLIC。
    "hero.wangyuanji.qianchong": {"type": StepVisibility.PUBLIC},
    "hero.feng_guanyu.danqi": {"choice": StepVisibility.PUBLIC},
    # feng-simayi 票 01：☆【威临】的座位步（至多 3 名其他存活角色，公开选择）。
    "hero.feng_simayi.weilin": {"seat": StepVisibility.PUBLIC},
    # sp2-zhugeke 票 01：诸葛恪移动版【黩武】的座位步——目标座位在牌桌上本来就公开
    # （与【散谣】/【影箭】的座位步同一条口径）。手写的"弃置X张牌"那一步**不在表里**：
    # 它不是流水线步骤（`STEP_VISIBILITY` 只收 `SkillFlow` 的叶子步骤）。
    "hero.zhugeke_mobile.duwu": {"seat": StepVisibility.PUBLIC},
    "hero.feng_yujin.jieyue": {
        "give": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.guyong.shenxing": {"card": StepVisibility.PUBLIC},
    "hero.haozhao.zhengku": {"seat": StepVisibility.PUBLIC},
    "hero.huatuo.qingnang": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_caozhen_mobile.sidi": {
        # 谁被「司敌」是公开标记；**预测他会打谁**只有曹真自己知道（用户 Q6）。
        "first": StepVisibility.PUBLIC,
        "target": StepVisibility.HIDDEN,
    },
    "hero.jie_chenqun_mobile.dingpin": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_daqiao.guose": {
        "card": StepVisibility.PUBLIC,
        "option": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_daqiao.liuli": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_diaochan.lijian": {
        "card": StepVisibility.PUBLIC,
        "user": StepVisibility.PUBLIC,
        "victim": StepVisibility.PUBLIC,
    },
    "hero.jie_gongsunzan.qiaomeng": {"card": StepVisibility.HIDDEN},
    "hero.jie_guojia.yiji": {
        # bug-batch 2026q4 票 03：预发动清单 = 选项 + 两轮「选牌 → 选人」。
        # 「交给别人 / 留给自己」是**公开**的发动形态（复合动作的 ``choices`` 首项，
        # 且分配结果本来就是公开的牌移动）；手牌交给别人时牌面仍在隐藏区（与标准
        # 【遗计】的"手牌交到别人手里"同一条口径）；收件人公开。
        "give_mode": StepVisibility.PUBLIC,
        "give1": StepVisibility.HIDDEN,
        "seat1": StepVisibility.PUBLIC,
        "give2": StepVisibility.HIDDEN,
        "seat2": StepVisibility.PUBLIC,
    },
    "hero.jie_guanyu.yijue": {
        "card": StepVisibility.PUBLIC,
        "cost": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_guyong_mobile.shenxing": {"card": StepVisibility.PUBLIC},
    "hero.jie_huanggai.kurou": {"card": StepVisibility.PUBLIC},
    "hero.jie_huatuo.chuli": {"seat": StepVisibility.PUBLIC},
    "hero.jie_huaxiong.shizhan": {"seat": StepVisibility.PUBLIC},
    "hero.jie_jushou_mobile.jianying": {
        "card": StepVisibility.PUBLIC,
        "name": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_lidian.xunxun": {"cards": StepVisibility.HIDDEN},
    "hero.jie_liubei.jijiang": {"seat": StepVisibility.PUBLIC},
    "hero.jie_liubei.rende": {
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    # sp3-caiwenji 票 01：SP蔡文姬【默识】的"选一张手牌"步——牌仍在手牌区（使用前），
    # 与界【仁德】的 `card` 同一档 HIDDEN。第二张那一问是手写的，不在叶子步骤里。
    "hero.caiwenji_sp.moshi": {"card": StepVisibility.HIDDEN},
    # 谋刘备【仁德】（mou-gong-zhi-mouliubei 票 01）：两档预发动。
    # `mode` / `seat` 是公开选择；`card` 是"交出去的那几张"，与标 / 界【仁德】同一档 HIDDEN
    # （牌进的是目标手牌）。
    "hero.mou_liubei.rende": {
        "mode": StepVisibility.PUBLIC,
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_lvbu.liyu": {"card": StepVisibility.HIDDEN},
    "hero.jie_lvmeng.gongxin": {"seat": StepVisibility.PUBLIC},
    "hero.jie_simayi.fankui": {"card": StepVisibility.HIDDEN},
    "hero.jie_sunquan.zhiheng": {"card": StepVisibility.PUBLIC},
    "hero.jie_sunshangxiang.jieyin": {
        "card": StepVisibility.PUBLIC,
        "option": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_weiyan_mobile.qimou": {"option": StepVisibility.PUBLIC},
    "hero.jie_wuyi_mobile.benxi": {"card": StepVisibility.PUBLIC},
    "hero.jie_xiahoudun.qingjian": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_xushu.jianyan": {"type": StepVisibility.PUBLIC},
    "hero.jie_xushu.zhuhai": {"card": StepVisibility.PUBLIC},
    "hero.jie_zhangjiao_mobile.huangtian": {"card": StepVisibility.HIDDEN},
    "hero.jie_zhangjiao_mobile.leiji": {"seat": StepVisibility.PUBLIC},
    "hero.jie_zhangliao.tuxi": {"seat": StepVisibility.PUBLIC},
    "hero.jie_zhouyu.fanjian": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_zhugeliang.guanxing": {"cards": StepVisibility.HIDDEN},
    "hero.liubei.jijiang": {"seat": StepVisibility.PUBLIC},
    "hero.liubei.rende": {
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.liuqi.wenji": {
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.liuyan.limu": {"card": StepVisibility.PUBLIC},
    # sp8-luzhi 票 01：鲁芝【卫境】主动档的唯一一步是"这张虚拟【杀】打谁"——座位事实
    # 本来就在牌桌上公开（与【影箭】/【突袭】的座位步同一条口径）。
    "hero.lu_zhi.weijing": {"seat": StepVisibility.PUBLIC},
    "hero.lu_su_mobile.dimeng": {
        "first": StepVisibility.PUBLIC,
        "second": StepVisibility.PUBLIC,
    },
    # bingshi-shi-lusu 票 03：势鲁肃【缔盟】——两次选座都是公开事实（与移动版同形）。
    "hero.shi_lusu.dimeng": {
        "first": StepVisibility.PUBLIC,
        "second": StepVisibility.PUBLIC,
    },
    "hero.lukang_mobile.duanyan": {"column": StepVisibility.PUBLIC},
    "hero.lukang_mobile.huairou": {"card": StepVisibility.PUBLIC},
    "hero.maliang.yingyuan": {"seat": StepVisibility.PUBLIC},
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】的一步座位（选 1–2 名其他角色）——公开。
    "hero.zhugejin.hongyuan": {"seat": StepVisibility.PUBLIC},
    # sp1-fuwan-dingfeng 票 02：丁奉两条都在**牌桌上点人/点牌**，答案本就公开。
    # 【短兵】= 一步座位（追加的额外目标）；【奋迅】= 弃一张牌 + 一名其他角色。
    "hero.dingfeng.duanbing": {"seat": StepVisibility.PUBLIC},
    "hero.dingfeng.fenxun": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    # zhugejin-sp-mou 票 02：谋诸葛瑾。弘援两条子句各自先问"是否发动"（公开选择）、① 再选
    # 座位（公开）；明哲锁定技不问发动、只选一名角色（公开）。
    "hero.mou_zhugejin.hongyuan": {
        "activate_gain": StepVisibility.PUBLIC,
        "activate_loss": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.mou_zhugejin.mingzhe": {"seat": StepVisibility.PUBLIC},
    # 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）：
    # 【突袭】选的是**本次获得的牌**、随后置入弃牌堆（去向公开）⇒ PUBLIC；
    # 【登锋】的三步都公开——选人是座位事实，选项是闭集，选中的是目标**装备区**里的牌
    # （公开区，随后进其手牌，去向也公开）。
    "hero.mou_zhangliao.tuxi": {"card": StepVisibility.PUBLIC},
    "hero.mou_zhangliao.dengfeng": {
        "seat": StepVisibility.PUBLIC,
        "option": StepVisibility.PUBLIC,
        "card": StepVisibility.PUBLIC,
    },
    # 谋攻篇-能包·谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）：【武圣】② 的选人是座位
    # 事实（公开）。①的转化产物是"手牌当【杀】"，清单里的来源牌本身就是手牌 ⇒ 由
    # `CARD_RESOLUTION_VISIBILITY` 一类的既有口径管，不在这里重复登记。
    "hero.mou_guanyu.wusheng": {"seat": StepVisibility.PUBLIC},
    "hero.mayunlu.fengpo": {"option": StepVisibility.PUBLIC},
    "hero.pangde_mobile.mengjin": {"card": StepVisibility.PUBLIC},
    "hero.pangtong_sp.guolun": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.panjun.guanwei": {"card": StepVisibility.PUBLIC},
    "hero.qunying_luxun.qianxun": {
        "card": StepVisibility.PUBLIC,
        "cost": StepVisibility.PUBLIC,
        "effect": StepVisibility.PUBLIC,
        "equip": StepVisibility.PUBLIC,
        "product": StepVisibility.PUBLIC,
        "to": StepVisibility.PUBLIC,
        "type": StepVisibility.PUBLIC,
    },
    "hero.qunying_niheng.kuangcai": {
        "declaration": StepVisibility.PUBLIC,
        "value": StepVisibility.PUBLIC,
    },
    "hero.qunying_niheng.shejian": {"cost": StepVisibility.PUBLIC},
    "hero.shen_ganning.jieying": {"seat": StepVisibility.PUBLIC},
    "hero.shen_ganning.poxi": {"seat": StepVisibility.PUBLIC},
    # huangfusong 票 01 / 03：讨乱 / 整军的选项步都是**公开**的（选项 id 与文本都上屏）。
    "hero.huangfusong.taoluan": {"choice": StepVisibility.PUBLIC},
    "hero.huangfusong.zhengjun": {"choice": StepVisibility.PUBLIC},
    # zhujun 票 01：佯解的座位步（拼点对象）与厚俸的选项步（朱儁替受赠者挑的那一项）都
    # 是公开的——选的不是牌，桌上看得见。
    "hero.zhujun.houfeng": {"choice": StepVisibility.PUBLIC},
    "hero.zhujun.yanjie": {"seat": StepVisibility.PUBLIC},
    # shiji-yan-jiangqin 票 01：尚义的两步都是公开的——弃进弃牌堆的牌 / 选中的目标座位
    # （观看段与拿牌段是手写询问，不是 ``FlowStep``，按边界不进这张表）。
    "hero.jiangqin.shangyi": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    # shiji-yong-shenmachao 票 01：神马超【寂灭】的座位步选的是"挨伤害的那名角色"（含自己），
    # 选的是人、不是牌 ⇒ 公开。（【霆威】的几问都是**手写段机**的答案，不是 ``FlowStep``，
    # 按 ai-view 票 05 / 06 的边界不进这张表。）
    "hero.shen_machao.jimie": {"seat": StepVisibility.PUBLIC},
    "hero.shen_lvmeng_mobile.gongxin": {"seat": StepVisibility.PUBLIC},
    "hero.shen_zhouyu_mobile.qinyin": {"option": StepVisibility.PUBLIC},
    "hero.shen_zhugeliang.dawu": {"card": StepVisibility.HIDDEN},
    "hero.shen_zhugeliang.kuangfeng": {
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.shen_zhugeliang.qixing": {"cards": StepVisibility.HIDDEN},
    # bingshi-jie-lu-yusheng 票 01：势陆郁生——润微的张数选择（展示张数由亮牌本身成为公开
    # 事实）/ 霜怀的两项（防止此伤害 / 从弃牌堆取【桃】，选哪一项公开）。
    "hero.shi_lu_yusheng.runwei": {"count": StepVisibility.PUBLIC},
    "hero.shi_lu_yusheng.shuanghuai": {"choice": StepVisibility.PUBLIC},
    "hero.shi_zhaoyun.wuyi": {"seat": StepVisibility.PUBLIC},
    "hero.simayi.fankui": {"card": StepVisibility.HIDDEN},
    "hero.sunjian_mobile.yinghun": {
        "option": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    # shanbao-sunce 票 01 / 02：孙策 ☆【英魂】与界孙策 ☆【英魂】与孙坚移动版**同文同段机**
    # （同一条 `YINGHUN_FLOW`），故可见性同两行——选的人公开、选哪一项公开。
    "hero.sunce.yinghun": {
        "option": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.jie_sunce.yinghun": {
        "option": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.sunquan.zhiheng": {"card": StepVisibility.PUBLIC},
    "hero.sunshangxiang.jieyin": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.sunshangxiang_sp.liangzhu": {"option": StepVisibility.PUBLIC},
    "hero.taishici.tianyi": {"seat": StepVisibility.PUBLIC},
    "hero.tao_liubei.yiqi": {"type": StepVisibility.PUBLIC},
    "hero.xiahouyuan.shensu": {"items": StepVisibility.PUBLIC},
    # sp1-xiahouba 票 01：夏侯霸的两条流水线步骤。
    # ☆神速与夏侯渊【神速】逐字同形 ⇒ 选项步（items）同档 PUBLIC；
    # ☆挑衅的座位步选的是"被挑衅的人"（公开目标）⇒ PUBLIC。
    "hero.xiahouba.shensu": {"items": StepVisibility.PUBLIC},
    "hero.xiahouba.taoxin": {"seat": StepVisibility.PUBLIC},
    # shanbao-jiangwei 票 01：神话再临-山包·姜维的两条流水线步骤。
    # 【挑衅】的座位步选的是"被挑衅的人"（公开目标）⇒ PUBLIC（与夏侯霸 ☆挑衅同档）；
    # ☆【观星】的排列步看的是**牌堆顶的牌**（只有持有者看得到）⇒ HIDDEN
    # （与诸葛亮 / 界诸葛亮【观星】同档）。
    "hero.jiangwei.taoxin": {"seat": StepVisibility.PUBLIC},
    "hero.jiangwei.guanxing": {"cards": StepVisibility.HIDDEN},
    # jie-shan-batch 票 03：界姜维【挑衅】的座位步 + ☆【观星】的排列步（与标版同档）。
    "hero.jie_jiangwei.taoxin": {"seat": StepVisibility.PUBLIC},
    "hero.jie_jiangwei.guanxing": {"cards": StepVisibility.HIDDEN},
    # mou-jiangwei 票 01：谋姜维【挑衅】① 的座位步选的是**其他角色**（公开目标）⇒ PUBLIC。
    "hero.mou_jiangwei.taoxin": {"seat": StepVisibility.PUBLIC},
    # xing-ganning 票 03：星甘宁两条。
    # 【锦帆】① 选的是**自己的手牌**，但选完就置于**公开放置区**（Q5A / Q7=B）⇒ 答案随
    # 放置一起公开（与【制衡】/【青囊】的"选自己的手牌、结果公开"同一条口径）；
    # 【射却】提供一张【杀】并立即对其使用 ⇒ 与【诛害】同档。
    "hero.xing_ganning.jinfan": {"card": StepVisibility.PUBLIC},
    "hero.xing_ganning.sheque": {"card": StepVisibility.PUBLIC},
    "hero.xunyu.jieming": {"seat": StepVisibility.PUBLIC},
    "hero.xunyu.quhu": {"seat": StepVisibility.PUBLIC},
    "hero.yuji_mobile.guohuo": {
        "card": StepVisibility.HIDDEN,
        "name": StepVisibility.CLAIM,
    },
    "hero.zhangjiao_mobile.huangtian": {"card": StepVisibility.HIDDEN},
    "hero.zhangjiao_mobile.leiji": {"seat": StepVisibility.PUBLIC},
    "hero.zhangliao.tuxi": {"seat": StepVisibility.PUBLIC},
    "hero.zhangxiu.congjian": {
        "card": StepVisibility.HIDDEN,
        "seat": StepVisibility.PUBLIC,
    },
    "hero.zhangxiu.xiongluan": {"seat": StepVisibility.PUBLIC},
    "hero.zhouyu.fanjian": {
        "card": StepVisibility.PUBLIC,
        "seat": StepVisibility.PUBLIC,
        "suit": StepVisibility.PUBLIC,
    },
    "hero.zhugeliang.guanxing": {"cards": StepVisibility.HIDDEN},
    # yijiang-2012-zhonghui 票 01：钟会【权计】/ ☆【排异】都是**零步**流水线（两问都住
    # effect、由技能自己手写，选牌面只有 `heroPick` 弹窗渲得出来），故两条都不在本表。
    "hero.zhugezhan.zuilun": {"cards": StepVisibility.HIDDEN},
    "hero.zuoci.huashen": {"skill": StepVisibility.PUBLIC},
    # mo-caozhi 票 01：魔曹植【黍离】的成本步（弃一张手牌 / 装备，进弃牌堆 ⇒ 公开）。
    # 【黍离】的"选一项"与【维清】②的两问都是**手写手写段机**（住 effect），不是 `FlowStep`
    # ⇒ 不在本表（与钟会【权计】/【排异】同一条口径）。
    "hero.mo_caozhi.shuli": {"cost": StepVisibility.PUBLIC},
    # yijiang-2015-caorui 票 01：曹叡【恢拓】/【明鉴】的唯一流水线步骤都是**选座位**——
    # 目标座位本来就在牌桌上公开（与【突袭】/【影箭】同一条口径）。【兴衰】是零步流水线
    # （逐座询问住 effect、手写段机不在本表），故它不出现。
    "hero.caorui.huituo": {"seat": StepVisibility.PUBLIC},
    "hero.caorui.mingjian": {"seat": StepVisibility.PUBLIC},
    # 一将成名-2012·荀攸【奇策】（2026-12-23）：唯一流水线叶子步骤是「声明牌名」——
    # 使用了哪张普通锦囊是公开事实；目标 / 借刀指定是 effect 里的手写询问，不在本表。
    "hero.xunyou.qice": {"name": StepVisibility.PUBLIC},
    # 兵势篇-节包·势桓阶（2026-12-23）：【共谋】的目标座位是牌桌上的公开选择；
    # ☆【奇策】与荀攸同一条流水线，唯一的叶子步骤同为「声明牌名」（公开）。
    # 【正朔】是零步流水线（逐座弃牌 / 洗牌 / 摸牌全住 effect），故不出现。
    "hero.shi_huanjie.gongmou": {"seat": StepVisibility.PUBLIC},
    "hero.shi_huanjie.qice": {"name": StepVisibility.PUBLIC},
}
"""``skill_id -> 步骤名 -> 值``（票 05 的**技能侧**表；只收 ``SkillFlow`` 的叶子步骤）。

键 = 步骤名（``FlowStep.key``，也即 `step_requirements` 的**清单键**）；一行一条**边界**。
注意两者**不是逐条一一对应**：投影的逐步文案对 ``SELECT_CARDS`` 恒读 ``card``、并会为
手写问补键 / 合并键（例：锋·于禁【节钺】的可见性键是 ``seat`` / ``give``，文案表另有
``card`` / ``choice``）。**不要**按文案键反查可见性。

**本表只覆盖 ``SkillFlow`` 步骤**：没有流式步骤的技能不出现。手写段机的答案（【蛊惑】的
``target`` / ``designation``、【佐幸】的 ``name`` / ``target`` / ``designation`` 一类）不是
``FlowStep``，不在本表；它们的公开面边界是票 06 投影时的另一条读法（票面两道断言只约束
``FLOWS`` 派生出来的键，不静默落默认）。

**不与步序绑定**：同一技能的多条流水线（不同时机 / 按状态切换）共用这一行；重复的步骤名
在派生时必须落到同一个键（``jie_zhangjiao_mobile.leiji`` 的 ``seat`` 出现在两条流水线里，
值相同）。
"""


CARD_RESOLUTION_VISIBILITY: StepVisibilityTable = {
    "card:dismantlement": {"pick": StepVisibility.PUBLIC},
    "card:snatch": {"pick": StepVisibility.PUBLIC},
    "card:barbarian_invasion": {"target": StepVisibility.PUBLIC},
    "card:arrow_barrage": {"target": StepVisibility.PUBLIC},
    "card:peach_garden": {"target": StepVisibility.PUBLIC},
    "card:harvest": {"target": StepVisibility.PUBLIC},
    "card:iron_chain": {"target": StepVisibility.PUBLIC},
}
"""``card:<牌名> -> 解析步骤名 -> 值``（**卡牌侧**的表；用户 2026-11-23 裁定的追加要求）。

卡牌不是技能、没有 ``SkillFlow``，但它们的结算同样有"要玩家作答 / 逐目标生效"的步骤：

- ``pick``：区域选牌（【过河拆桥】"拿走哪一张 / 哪个区"、【顺手牵羊】同形）——答案公开；
- ``target``：**每个目标一条效果**（南蛮 / 万箭 / 桃园 / 五谷 / 铁索）。表里的一行是
  **模式**，不是一条聚合的 AoE：脚手架按 ``--players N`` 把它展开成 **N 行**（每个座位
  一格，主公那一格也是其中一行），一局 N 个目标因此有 N 条可归因效果（票 04 的公开面
  缓冲按目标记事实）。实际哪几格是目标由目标规则决定，本表只管"这些格里的效果公开"。

**拆分依据是行为表**（``CARD_BEHAVIORS``）：逐目标 = 目标规则可给出 >1 个目标；``pick`` =
效果里调了脚手架里 ``CARD_ZONE_PICK_OPS`` 登记的选牌原语。脚手架按同一份派生打印，登记与
派生双向核对（未登记即红、幽灵登记即红）；**新增区选原语时要在那张表登记**
（与 ``ENGINE_LEVEL_FACT_CLASSES`` 同一纪律），否则它不会出现在派生里。其它卡牌提问
（火攻的亮牌 / 弃牌、借刀的响应…）不在本表——本表只覆盖追加要求点名的两类。

这**不违反**票面"不登记引擎级事件"那一条：那条约束的是 ``STEP_VISIBILITY``（技能步骤
表）——卡牌解析事实无起因、由票 04 的封闭清单管，不会混进技能表；本表是用户追加要求
点名要的**卡牌解析**边界，单独一张、单独核对。
"""


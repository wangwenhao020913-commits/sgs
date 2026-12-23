"""武将总表：25 名标准 + 界版已到达条目的数据断言与登记（票 12；M6 P0 三票收口 16 → 25）。

本文件只装**跨技能**的登记事实（逐技能的构造局面单测按族住各自文件）：

- ``CATALOG`` 的规模与分区：装备 22 + 武将 77 = **99 条**，且武将那半恰是数据文件里
  全部启用武将的技能清单（``heroes.standard.json`` + ``heroes.jie.json`` 是名单的唯一真源）；
- **同一 owner 同一时机只有一条技能**（票 12 §要做什么 3）：这是 R5-Q1「同一时点多技能
  自选顺序不建」的落地依据——将来加武将时这条断言先变红，逼出一次重新裁定；
- 25 名的 ``gender`` / ``kingdom`` / ``hp_max`` 与规则文档第九章逐项一致（表驱动，
  期望值是**手抄的独立真源**，不是从数据文件回读）；
- **P0 收口**（M6 票 03）：标准 25 名全部启用，启用池恰是这 25 名（没有"落选"了）。

**测试函数名的历史口径**：带 ``sixteen`` / ``twenty_nine`` 的名字是 M3 收口时的节点名，
被 ``tests/test_dod_m3.py`` 的 DoD 绑定（node id 必须继续存在）；M6 P0 只改函数体里的
数字，不重命名（M3 DoD 记的是 M3 当时的事实）。
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from types import MappingProxyType
from typing import Any

from sgs.data import (
    Color,
    Gender,
    Kingdom,
    SkillType,
    Suit,
    enabled_hero_ids,
    hero_skill_id,
    load_content_pack,
    load_heroes,
)
from sgs.effects import DamageNature, ModifierPoint
from sgs.engine import DRAW_COUNT, Engine
from sgs.skills import CATALOG, PROVIDERS, flow_for
from sgs.skills.catalog import MATCH_ACTOR_KEY, MATCH_OWNER_KEY, RECOVERED_AMOUNT_KEY
from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent
from sgs.state import (
    FlippedChangeDelta,
    LIFE_DECREASE_HP_LOSS_KEY,
    MAXLIFE_HP_LOSS_KEY,
    HeroCardZone,
    CardRef,
    EndPhase,
    FrameKind,
    GameState,
    Marker,
    MoveReason,
    Pass,
    Phase,
    SelectOption,
    SelectOptions,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import DISPATCH_WHITELIST, Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
HEROES = load_heroes()
JIE_HEROES = load_heroes("jie")
"""界标准的第一份数据（M6 票 04 起陆续到达）：与 ``HEROES`` **分开存**、同一套校验。"""

JIE_MOBILE_HEROES = load_heroes("jie_mobile")
"""**移动版**那一份（M6 票 04 起）：与 OL 系列**版本并存**，同一真名可以各持一版。

显示名按"OL 不加后缀、移动版加「移动版」"命名（用户裁定），真名共用（`曹仁`），
版本字段是 ``jie-mobile``。"""

FENG_HEROES = load_heroes("feng")
FENG_MOBILE_HEROES = load_heroes("feng_mobile")
"""**神话再临·风包**那一份（票 03 起）：独立系列包，版本字段 ``feng``（黄忠 / 烈弓）。"""

HUO_MOBILE_HEROES = load_heroes("huo_mobile")
"""**神话再临·火包的移动版**那一份（huo-dianwei-mobile 票 01 起）：移动版独立成表，
版本字段 ``huo-mobile``，显示名加「移动版」后缀（典韦移动版 / 强袭）。"""

HUO_HEROES = load_heroes("huo")
"""**神话再临·火包的 OL 版**那一份（huo-shenzhugeliang 票 01 起）：独立系列包，版本字段
``huo``，显示名不加后缀（神诸葛亮 / 七星 / 狂风 / 大雾）。"""

LEI_MOBILE_HEROES = load_heroes("lei_mobile")
"""**神话再临·雷包的移动版**那一份（lukang-mobile 票 01 起）：独立表、版本字段
``lei-mobile``，显示名加「移动版」后缀（陆抗移动版 / 决堰 / 破势 / ☆怀柔）。"""

HOMEBREW_HEROES = load_heroes("homebrew")
"""**自制包**那一份（韬·刘备自制版）：独立系列包，版本字段 ``homebrew``，真名「刘备」
（与标准版同名 ⇒ 同一局仍只出一个）。"""

LEI_HEROES = load_heroes("lei")
"""**神话再临·雷包**那一份（lei-batch 票 01 起）：独立系列包，版本字段 ``lei``，
显示名不加版本后缀（郝昭 / 镇骨；后续张绣 / 诸葛瞻逐票追加）。"""

JIE_FENG_MOBILE_HEROES = load_heroes("jie_feng_mobile")
"""**界限突破-风包的移动版**那一份（jie-feng-batch 票 01 起）：移动版独立成表，
版本字段 ``jie-feng-mobile``、显示名加「移动版」后缀（界黄忠移动版 / 烈弓）。"""

LIN_MOBILE_HEROES = load_heroes("lin_mobile")
"""**神话再临·林包的移动版**那一份（lin-batch 票 01 起）：移动版独立成表，版本字段
``lin-mobile``、显示名加「移动版」后缀（神曹操移动版 / 归心 / 飞影）。"""

YIJIANG_2014_HEROES = load_heroes("yijiang_2014")
"""**一将成名-2014** 那一份（jushou-lusu 票 01 起）：独立系列包（不是标准版的另一版本、
也不是移动版），版本字段 ``yijiang-2014``、显示名**不加**版本后缀（沮授 / 渐营 / 矢北）。"""

SP5_HEROES = load_heroes("sp5")
"""**SP武将组5** 那一份（sp5-mayunlu-panjun 票 01 起）：独立系列包（OL 的 SP 武将按组
分包），版本字段 ``sp5``、显示名**不加**版本后缀（马云騄 / 凤魄 / 马术；潘濬 / 观微 / 公清）。"""

SP8_HEROES = load_heroes("sp8")
"""**SP武将组8** 那一份（sp8-liuyan 票 01 起）：与 ``sp5`` 同一姿态（独立系列包、单项表、
版本字段 ``sp8``、显示名不加后缀）；首个载体 = 刘焉【图射】【立牧】。"""

SP12_HEROES = load_heroes("sp12")
"""**SP武将组12** 那一份（sp12-wangyuanji 票 01 起）：与 ``sp5`` / ``sp8`` 同一姿态（独立
系列包、单独一表、版本字段 ``sp12``、显示名不加后缀）；首个载体 = 王元姬【谦冲】【尚俭】
+ 两条视为拥有的 ☆ 派生（【帷幕】【明哲】）。"""

SP3_HEROES = load_heroes("sp3")
"""**SP武将组3** 那一份（sp3-caiwenji 票 01 起）：与 ``sp1`` / ``sp5`` / ``sp8`` / ``sp10`` /
``sp12`` 同一姿态（独立系列包、单独一表、版本字段 ``sp3``、显示名不加后缀）；首个载体 =
SP蔡文姬（陈情 / 默识）。"""

SP10_HEROES = load_heroes("sp10")
"""**SP武将组10** 那一份（sp10-zhangyi 票 01 起）：与 ``sp1`` / ``sp5`` / ``sp8`` / ``sp12``
同一姿态（独立系列包、单独一表、版本字段 ``sp10``、显示名不加后缀）；首个载体 = 张翼
【执义】。"""

SP6_HEROES = load_heroes("sp6")
"""**SP武将组6** 那一份（sp6-quyi 票 01 起）：与 ``sp1`` / ``sp5`` / ``sp8`` / ``sp10`` /
``sp12`` 同一姿态（独立系列包、单独一表、版本字段 ``sp6``、显示名不加后缀）；首个载体 =
麹义【伏骑】【骄恣】。"""

SP2_MOBILE_HEROES = load_heroes("sp2_mobile")
"""**SP武将组2·移动版** 那一份（sp2-zhugeke 票 01 起）：与 ``huo_mobile`` / ``lin_mobile``
同一姿态（移动版独立成表、版本字段 ``sp2-mobile``、显示名加「移动版」后缀）；首个载体 =
诸葛恪移动版【傲才】【黩武】。"""

SP1_HEROES = load_heroes("sp1")
"""**SP武将组1** 那一份（sp1-sunshangxiang-maliang 票 01 起）：与 ``sp5`` / ``sp8`` 同一姿态
（独立系列包、单独一表、版本字段 ``sp1``、显示名不加版本后缀）；首个载体 = 马良
【自书】【应援】（票 02 追加 SP孙尚香）。"""

YIJIANG_2014_MOBILE_HEROES = load_heroes("yijiang_2014_mobile")
"""**一将成名-2014·移动版** 那一份（yijiang-2014-round3 票 03 起）：与 ``jie_mobile`` /
``feng_mobile`` 同一姿态（独立移动版表、版本字段 ``yijiang-2014-mobile``、显示名加「移动版」
后缀）；首个载体 = 曹真移动版【司敌】（用户 2026-11-17 签 A1 = 移动版）。"""

SHAN_HEROES = load_heroes("shan")
"""**神话再临·山包**那一份（shan-baozuoci 票 04 起）：独立系列包，版本字段 ``shan``、
显示名**不加**版本后缀（左慈 / 化身 / 新生）。"""

JIE_YIJIANG_2011_MOBILE_HEROES = load_heroes("jie_yijiang_2011_mobile")
"""**界一将成名-2011·移动版** 那一份（yijiang-2011-xusheng-chunhua 票 03 起）：界 + 系列包 +
移动版三者叠加 ⇒ 版本字段 ``jie-yijiang-2011-mobile``、显示名加「移动版」后缀（界徐盛移动版）。"""

YIJIANG_2011_HEROES = load_heroes("yijiang_2011")
"""**一将成名-2011·OL 表**（yijiang-2011-chengong-masu 票 01 新建）：版本字段
``yijiang-2011``、显示名不加后缀（陈宫）；与移动版表并存。"""

YIJIANG_2011_MOBILE_HEROES = load_heroes("yijiang_2011_mobile")
"""**一将成名-2011·移动版** 那一份（yijiang-2011-xusheng-chunhua 票 01 起）：与
``yijiang_2014_mobile`` 同一姿态（独立移动版表、版本字段 ``yijiang-2011-mobile``、显示名加
「移动版」后缀）；首个载体 = 徐盛移动版【破军】（用户 2026-11-20 签 = 移动版文本）。"""

BINGSHI_JIE_HEROES = load_heroes("bingshi_jie")
"""**兵势篇-节包**那一份（bingshi-jie 票 01 起）：独立系列包，版本字段 ``bingshi-jie``、
显示名用系列前缀「势赵云」（真名赵云，与标准 / 界赵云版本并存）。"""

BINGSHI_SHI_HEROES = load_heroes("bingshi_shi")
"""**兵势篇-势包**那一份（bingshi-shi-zhonghui 票 12 起）：独立系列包，版本字段
``bingshi-shi``、显示名用系列前缀「势钟会」（真名钟会，与一将成名-2012 / 界版并存）。"""

BINGSHI_SHI_ENABLED = tuple(
    hero.id for hero in BINGSHI_SHI_HEROES.heroes if hero.enabled
)
"""**兵势篇-势包**的启用名册（票 12 启用后 = 势钟会一名）。"""

BINGSHI_QI_HEROES = load_heroes("bingshi_qi")
"""**兵势篇-奇包**那一份（bingshi-qi-dengai 票 01 起）：独立系列包，版本字段
``bingshi-qi``、显示名用系列前缀「势邓艾」（真名邓艾，与标准 / 界邓艾版本并存）。"""

BINGSHI_QI_ENABLED = tuple(
    hero.id for hero in BINGSHI_QI_HEROES.heroes if hero.enabled
)
"""**兵势篇-奇包**的启用名册（势邓艾一名）。"""

JIANGXING_HEROES = load_heroes("jiangxing")
"""**将星独具武将组2** 那一份（xing-ganning 票 03 起）：独立系列包，版本字段 ``jiangxing``、
显示名不带版本后缀（星甘宁，真名甘宁——与标准 / 界甘宁版本并存）。"""

JIANGXING_ENABLED = tuple(
    hero.id for hero in JIANGXING_HEROES.heroes if hero.enabled
)
"""**将星独具武将组2** 的启用名册（星甘宁一名，【锦帆】/【射却】）。"""

QUNYING_HEROES = load_heroes("qunying")
"""**群英包**那一份（qunying 票 01 起）：网友 DIY 系列合包，版本字段 ``qunying``、显示名带
书名号前缀「「锋势」陆逊」（真名陆逊，与标准 / 界陆逊版本并存；用户 2026-11-21 签 Q1–Q3）。"""

MOU_GONG_TONG_HEROES = load_heroes("mou_gong_tong")
"""**谋攻篇-同包**那一份（mou-gong-tong 票 01 起）：独立系列包，版本字段 ``mou-gong-tong``、
显示名用系列前缀「谋刘赪」（真名刘赪，本仓首条刘赪）。"""

SHIJI_YAN_HEROES = load_heroes("shiji_yan")
SHIJI_YAN_ENABLED = tuple(hero.id for hero in SHIJI_YAN_HEROES.heroes if hero.enabled)
"""**始计篇-严包**那一份（huangfusong 票 01）：新包，版本字段 ``shiji-yan``、
显示名不加后缀（皇甫嵩）。"""

SHIJI_YONG_HEROES = load_heroes("shiji_yong")
SHIJI_YONG_ENABLED = tuple(hero.id for hero in SHIJI_YONG_HEROES.heroes if hero.enabled)
"""**始计篇-勇包**那一份（shiji-yong-shenmachao 票 01）：新包，版本字段 ``shiji-yong``、
显示名不加后缀（神马超）。"""

MOU_GONG_ZHI_HEROES = load_heroes("mou_gong_zhi")
MOU_GONG_NENG_HEROES = load_heroes("mou_gong_neng")
MOU_GONG_ZHI_ENABLED = tuple(
    hero.id for hero in MOU_GONG_ZHI_HEROES.heroes if hero.enabled
)
"""**谋攻篇-知包**那一份（背水批·票 02 新建）：新包，版本字段 ``mou-gong-zhi``、
显示名不加后缀（谋田豫）。本批只声明【震袭】；【扬师】随票 03 追加。"""

MOU_GONG_NENG_ENABLED = tuple(
    hero.id for hero in MOU_GONG_NENG_HEROES.heroes if hero.enabled
)
"""**谋攻篇-能包**那一份（zhugejin-sp-mou 票 02 新建）：新包，版本字段 ``mou-gong-neng``、
显示名不加后缀（谋诸葛瑾）。三条技能同票落地。"""

SHIJI_ZHI_HEROES = load_heroes("shiji_zhi")
"""**始计篇-智包**那一份（shiji-zhi 票 01 起）：独立系列包，版本字段 ``shiji-zhi``、
显示名**不加**版本后缀（神郭嘉 / 慧识 / 辉逝 / 天翊 / 佐幸）。"""

JIE_YIJIANG_2014_MOBILE_HEROES = load_heroes("jie_yijiang_2014_mobile")
"""**界一将成名-2014·移动版**那一份（jie-yijiang-2014-mobile 票 01 起）：界 + 系列包 +
移动版三者叠加 ⇒ 版本字段 ``jie-yijiang-2014-mobile``、显示名加「移动版」后缀
（界陈群移动版 / 定品）。"""

XIULI_HEROES = load_heroes("xiuli")
"""**袖里乾坤-武将组1**那一份（xiuli-qiankun-1 票 01 起）：独立系列包，版本字段
``xiuli``、显示名**不加**版本后缀（凌操；孙茹 / 留赞按票 02 / 03 追加）。"""

JIE_HUO_MOBILE_HEROES = load_heroes("jie_huo_mobile")
"""**界限突破-火包·移动版**那一份（caochun-jie-wolong 票 02 起）：界 + 火包 + 移动版三者
叠加 ⇒ 版本字段 ``jie-huo-mobile``、显示名加「移动版」后缀（界卧龙诸葛移动版）。"""

JIE_LIN_MOBILE_HEROES = load_heroes("jie_lin_mobile")
"""**界限突破-林包·移动版**那一份（jie-lin-batch 票 01 起）：界 + 林包 + 移动版三者叠加 ⇒
版本字段 ``jie-lin-mobile``、显示名加「移动版」后缀（界曹丕移动版；界董卓按票 02 追加）。"""

MO_HEROES = load_heroes("mo")
"""**魔**那一份（mo-caozhi 票 01 起）：魔势力独立表，版本字段 ``mo``、显示名「魔曹植」
（真名曹植，与标准 / 移动版 / 界版并存）。"""

MO_ENABLED = tuple(hero.id for hero in MO_HEROES.heroes if hero.enabled)
"""**魔**的启用名册（魔曹植一名，【维清】/【式微】/【黍离】）。"""

JIE_YIJIANG_2012_HEROES = load_heroes("jie_yijiang_2012")
"""**界一将成名-2012**那一份（yijiang-2012-zhonghui 票 02 起）：界版独立表，版本字段
``jie-yijiang-2012``、显示名带「界」前缀（界钟会）。"""

YIJIANG_2012_HEROES = load_heroes("yijiang_2012")
"""**一将成名-2012**那一份（yijiang-2012-zhonghui 票 01 起）：独立系列包，版本字段
``yijiang-2012``、显示名**不加**版本后缀（钟会）。"""

YIJIANG_2013_HEROES = load_heroes("yijiang_2013")
"""**一将成名-2013**那一份（yijiang-2013-manchong-caochong 票 01 起）：独立系列包，版本字段
``yijiang-2013``、显示名**不加**版本后缀（满宠；曹冲按票 02 追加）。"""

YIJIANG_2015_HEROES = load_heroes("yijiang_2015")
"""**一将成名-2015**那一份（yijiang-2015-caorui 票 01 起）：独立系列包，版本字段
``yijiang-2015``、显示名**不加**版本后缀（曹叡：恢拓 / 明鉴 / 兴衰）。"""

# 25 名启用武将（票 12 §落地表的 16 行 + M6 票 01 的魏三名 + 票 02 的魏/蜀三名 +
# 票 03 的吴三名 —— P0 收口：整张标准表全开）。
ENABLED = (
    "caocao",
    "simayi",
    "xiahoudun",
    "zhangliao",
    "xuchu",
    "guojia",
    "zhenji",
    "liubei",
    "guanyu",
    "zhangfei",
    "zhaoyun",
    "machao",
    "zhugeliang",
    "huangyueying",
    "sunquan",
    "ganning",
    "lvmeng",
    "huanggai",
    "zhouyu",
    "luxun",
    "daqiao",
    "sunshangxiang",
    "huatuo",
    "lvbu",
    "diaochan",
)

# 落选 0 名（M6 票 03 的 P0 收口：标准 25 名全部启用）。
DISABLED: tuple[str, ...] = ()

# 界标准已到达的武将（M6 票 04 起逐票追加；本票只有界关羽 / 界马超，且两名都启用）。
JIE_ENABLED = tuple(hero.id for hero in JIE_HEROES.heroes if hero.enabled)

JIE_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_MOBILE_HEROES.heroes if hero.enabled
)

FENG_ENABLED = tuple(hero.id for hero in FENG_HEROES.heroes if hero.enabled)
FENG_MOBILE_ENABLED = tuple(
    hero.id for hero in FENG_MOBILE_HEROES.heroes if hero.enabled
)
HUO_MOBILE_ENABLED = tuple(
    hero.id for hero in HUO_MOBILE_HEROES.heroes if hero.enabled
)
HUO_ENABLED = tuple(hero.id for hero in HUO_HEROES.heroes if hero.enabled)
HOMEBREW_ENABLED = tuple(hero.id for hero in HOMEBREW_HEROES.heroes if hero.enabled)
LEI_ENABLED = tuple(hero.id for hero in LEI_HEROES.heroes if hero.enabled)
LEI_MOBILE_ENABLED = tuple(hero.id for hero in LEI_MOBILE_HEROES.heroes if hero.enabled)
JIE_FENG_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_FENG_MOBILE_HEROES.heroes if hero.enabled
)
LIN_MOBILE_ENABLED = tuple(
    hero.id for hero in LIN_MOBILE_HEROES.heroes if hero.enabled
)
YIJIANG_2014_ENABLED = tuple(
    hero.id for hero in YIJIANG_2014_HEROES.heroes if hero.enabled
)
JIE_YIJIANG_2014_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_YIJIANG_2014_MOBILE_HEROES.heroes if hero.enabled
)
SP5_ENABLED = tuple(hero.id for hero in SP5_HEROES.heroes if hero.enabled)
SP8_ENABLED = tuple(hero.id for hero in SP8_HEROES.heroes if hero.enabled)
SP12_ENABLED = tuple(hero.id for hero in SP12_HEROES.heroes if hero.enabled)
SP10_ENABLED = tuple(hero.id for hero in SP10_HEROES.heroes if hero.enabled)
SP3_ENABLED = tuple(hero.id for hero in SP3_HEROES.heroes if hero.enabled)
SP6_ENABLED = tuple(hero.id for hero in SP6_HEROES.heroes if hero.enabled)
SP2_MOBILE_ENABLED = tuple(
    hero.id for hero in SP2_MOBILE_HEROES.heroes if hero.enabled
)
SP1_ENABLED = tuple(hero.id for hero in SP1_HEROES.heroes if hero.enabled)
YIJIANG_2014_MOBILE_ENABLED = tuple(
    hero.id for hero in YIJIANG_2014_MOBILE_HEROES.heroes if hero.enabled
)
SHAN_ENABLED = tuple(hero.id for hero in SHAN_HEROES.heroes if hero.enabled)
SHIJI_ZHI_ENABLED = tuple(
    hero.id for hero in SHIJI_ZHI_HEROES.heroes if hero.enabled
)

BINGSHI_JIE_ENABLED = tuple(
    hero.id for hero in BINGSHI_JIE_HEROES.heroes if hero.enabled
)

YIJIANG_2011_ENABLED = tuple(
    hero.id for hero in YIJIANG_2011_HEROES.heroes if hero.enabled
)

YIJIANG_2011_MOBILE_ENABLED = tuple(
    hero.id for hero in YIJIANG_2011_MOBILE_HEROES.heroes if hero.enabled
)

JIE_YIJIANG_2011_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_YIJIANG_2011_MOBILE_HEROES.heroes if hero.enabled
)

XIULI_ENABLED = tuple(hero.id for hero in XIULI_HEROES.heroes if hero.enabled)
YIJIANG_2012_ENABLED = tuple(
    hero.id for hero in YIJIANG_2012_HEROES.heroes if hero.enabled
)
JIE_YIJIANG_2012_ENABLED = tuple(
    hero.id for hero in JIE_YIJIANG_2012_HEROES.heroes if hero.enabled
)
YIJIANG_2013_ENABLED = tuple(
    hero.id for hero in YIJIANG_2013_HEROES.heroes if hero.enabled
)
YIJIANG_2015_ENABLED = tuple(
    hero.id for hero in YIJIANG_2015_HEROES.heroes if hero.enabled
)
JIE_HUO_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_HUO_MOBILE_HEROES.heroes if hero.enabled
)
JIE_LIN_MOBILE_ENABLED = tuple(
    hero.id for hero in JIE_LIN_MOBILE_HEROES.heroes if hero.enabled
)
"""**袖里乾坤-武将组1**那一份（xiuli-qiankun-1 票 01 新建）：版本字段 ``xiuli``、
显示名不加后缀（凌操）。"""

MOU_GONG_TONG_ENABLED = tuple(
    hero.id for hero in MOU_GONG_TONG_HEROES.heroes if hero.enabled
)

QUNYING_ENABLED = tuple(hero.id for hero in QUNYING_HEROES.heroes if hero.enabled)

# 规则文档第九章 933–1054 行的逐项事实（手抄的真源）：id → (势力, 性别, 体力上限)。
_HERO_STATS = {
    "caocao": (Kingdom.WEI, Gender.MALE, 4),
    "simayi": (Kingdom.WEI, Gender.MALE, 3),
    "guojia": (Kingdom.WEI, Gender.MALE, 3),
    "liubei": (Kingdom.SHU, Gender.MALE, 4),
    "guanyu": (Kingdom.SHU, Gender.MALE, 4),
    "zhaoyun": (Kingdom.SHU, Gender.MALE, 4),
    "machao": (Kingdom.SHU, Gender.MALE, 4),
    "zhugeliang": (Kingdom.SHU, Gender.MALE, 3),
    "sunquan": (Kingdom.WU, Gender.MALE, 4),
    "zhouyu": (Kingdom.WU, Gender.MALE, 3),
    "luxun": (Kingdom.WU, Gender.MALE, 3),
    "daqiao": (Kingdom.WU, Gender.FEMALE, 3),
    "sunshangxiang": (Kingdom.WU, Gender.FEMALE, 3),
    "huatuo": (Kingdom.QUN, Gender.MALE, 3),
    "lvbu": (Kingdom.QUN, Gender.MALE, 4),
    "diaochan": (Kingdom.QUN, Gender.FEMALE, 3),
    # P0 补齐的另外 9 名同样逐项核对（结构存在即为它们负责）。
    "xiahoudun": (Kingdom.WEI, Gender.MALE, 4),
    "zhangliao": (Kingdom.WEI, Gender.MALE, 4),
    "xuchu": (Kingdom.WEI, Gender.MALE, 4),
    "zhangfei": (Kingdom.SHU, Gender.MALE, 4),
    "huangyueying": (Kingdom.SHU, Gender.FEMALE, 3),
    "ganning": (Kingdom.WU, Gender.MALE, 4),
    "lvmeng": (Kingdom.WU, Gender.MALE, 4),
    "huanggai": (Kingdom.WU, Gender.MALE, 4),
    "zhenji": (Kingdom.WEI, Gender.FEMALE, 3),
}

PLAYABLE = ("slash", "peach", "dodge")


# ---------------------------------------------------------------------------
# ① CATALOG 的一分为二（装备 22 + 武将 66 = 88）
# ---------------------------------------------------------------------------


def test_the_catalog_holds_twenty_two_equipment_and_twenty_nine_hero_skills():
    """验收 1：``CATALOG`` = **88** 条（22 装备 + 66 武将），且两半由 ``carrier`` 分区。

    M5-01a 补 5 条军争装备技能占位（白银狮子 / 藤甲 / 古锭刀 / 朱雀羽扇 / 骅骝）；
    M6 票 01 把武将那半 29 → 32（【刚烈】/【突袭】/【裸衣】），票 02 → 37
    （【洛神】/【倾国】/【咆哮】/【集智】/【奇才】），票 03 → 40
    （【奇袭】/【克己】/【苦肉】 = P0 收口），票 04 → 44（界关羽【武圣】/【义绝】、
    界马超【马术】/【铁骑】 = 首份界版数据），票 05 → 46（界张飞【咆哮】/【替身】 =
    首个**限定技**载体），票 06 → 52（界徐庶【诛害】/【潜心】/☆【荐言】、
    界吕蒙【克己】/【勤学】/☆【攻心】 = 首个**觉醒技**与首个 ☆ 派生技能载体），
    票 07 起 56（界甘宁【奇袭】/【奋威】、界貂蝉【离间】/【闭月】 = 首个**限定技**否定载体
    与首个"不可响应"载体），票 08 起 62（界周瑜【英姿】/【反间】、界夏侯惇【刚烈】/【清俭】、
    界黄月英【集智】/【奇才】 = **手牌上限双轴**与**事件帧无效**的首批载体），
    票 09 起 64（界甄姬【洛神】/【倾国】 = 首个**牌标签**载体），票 10 起 66
    （界陆逊【谦逊】/【连营】 = 首个**武将牌上的牌区**载体），票 11 起 67
    （界吕蒙【博图】 = 首个**额外回合 / 轮次**载体），票 14 起 73
    （界曹操【奸雄】/【护驾】、界司马懿【反馈】/【鬼才】、界张辽【突袭】、
    界许褚【裸衣】 = 首个**决定者 ≠ 受益者**的钩子与跨回合伤害加成），
    票 15 起 77（界郭嘉【天妒】/【遗计】、界李典【恂恂】/【忘隙】 = 首个**双向
    逐点触发**的伤害后技能与固定切分的摸牌阶段排列），票 16 起 83（界刘备
    【仁德】/【激将】、界赵云【龙胆】/【涯角】、界诸葛亮【观星】/【空城】 = 首个
    "每名角色限一次 + 视为使用基本牌"的给牌技、首个"尾部紧凑段"虚拟牌与首个
    "结束阶段再次观星"的双时机排列技能）。huo-wolong-yanliang 票 01 起 164
    （火包·OL 卧龙诸葛【八阵】/【火计】/【看破】 = 首个"锁定技只往别人的【闪】窗口里
    补一条候选"的载体，也是转化族在**无懈的收集式窗口**里的首个载体），票 02 起 165
    （火包·OL 颜良文丑【双雄】 = 首个"阶段体自己开判定、再把判定结果的颜色交给一条
    ``CANDIDATES`` 修饰器"的载体）。
    函数名沿用 M3 的节点名（``test_dod_m3`` 的 DoD 绑定），数字以函数体为准。
    """
    equipment = [d for d in CATALOG.values() if d.carrier.value == "EQUIPMENT"]
    heroes = [d for d in CATALOG.values() if d.carrier.value == "HERO"]

    # lin-batch2 票 03：林包移动版·贾诩移动版三条（完杀 / 乱武 / 帷幕）⇒ 185 → 188、
    # 武将技 161 → 164（装备 22 不变）。
    # jushou-lusu 票 01：一将成名-2014·沮授两条（渐营 / 矢北）⇒ 188 → 190、武将技 164 → 166。
    # jushou-lusu 票 02：林包移动版·鲁肃两条（好施 / 缔盟）⇒ 190 → 192、武将技 166 → 168。
    # jie-feng-batch2 票 01：界夏侯渊移动版【神速】⇒ 192 → 193、武将技 168 → 169。
    # jie-feng-batch2 票 02：界张角移动版三条（雷击 / 鬼道 / 黄天）⇒ 193 → 196、武将技 169 → 172。
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】⇒ 196 → 197、武将技 172 → 173；
    # 票 02：界顾雍移动版【慎行】⇒ 197 → 198、武将技 173 → 174。
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】⇒ 198 → 199、武将技 174 → 175
    # （【法恩】C1 摘出 ⇒ 本将只带一条技能入池）。
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】⇒ 199 → 200、武将技 175 → 176
    # （【秉壹】C3 摘出 ⇒ 本将只带一条技能入池）。
    # yijiang-2014 票 09（W5b）：同一个顾雍补【秉壹】⇒ 200 → 201、武将技 176 → 177
    # （座位多选面落地后解锁；数据行同一条武将，启用版本 / 真名都不变）。
    # yijiang-2014 票 08（W4b）：同一个陈群补【法恩】（状态位写入口解封后）⇒ 201 → 202、
    # 武将技 177 → 178（数据行同一条武将，启用版本 / 真名都不变）。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版两条（渐营 / 矢北）⇒ 202 → 204、
    # 武将技 178 → 180（装备 22 不变：本票两条都是武将技）。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版补【法恩】⇒ 204 → 205、武将技 180 → 181
    # （数据行同一条武将，启用版本 / 真名都不变；装备 22 不变）。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版补【秉壹】⇒ 205 → 206、武将技 181 → 182
    # （同样只加技能、不加武将：启用版本 98 / 真名 64 都不变，装备 22 不变）。
    # sp5-mayunlu-panjun 票 01 / 02：SP武将组5 两将四技 ⇒ 206 → 210、武将技 182 → 186
    # （启用版本 98 → 100、真名 64 → 66；装备 22 不变）。
    # sp5-pangtong-liuqi 票 01 / 02：SP庞统两将五技 ⇒ 210 → 215、武将技 186 → 191
    # （启用版本 100 → 102、真名 66 → 67：庞统真名已在池、刘琦是新的；装备 22 不变）。
    # shan-baozuoci 票 04：山包·左慈两技 ⇒ 215 → 217、武将技 191 → 193
    # （启用版本 102 → 103、真名 67 → 68：左慈是新的；装备 22 不变）。
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】⇒ 221 → 222、武将技 197 → 198
    # （启用版本 104 → 105、真名 69 → 70：陈震是新真名；装备 22 不变）。
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】⇒ 222 → 223、武将技 198 → 199
    # （启用版本 105 → 106、真名 70 → 71：骆统是新真名；装备 22 不变）。
    # bingshi-jie 票 01：兵势篇-节包·势赵云两条（武翊 / 摧锋）⇒ 232 → 234、
    # 武将技 208 → 210（装备 22 不变）。
    # m7-script-mode 票 26：**遗物** 6 条（`carrier = RELIC`，`relic.*`）⇒ 236 → 242；
    # 武将技 212 不变（遗物不在武将那半），装备 22 不变。
    # m7-script-mode 票 27：**NPC 技能** 4 条（`carrier = NPC`，`npc.*`）⇒ 242 → 246；
    # 武将技 212 / 装备 22 都不变（NPC 技能只授敌方座位，不在武将那半）。
    # mou-gong-tong 票 01：谋攻篇-同包·谋刘赪两条（掠影 / 莺舞）⇒ 255 → 257、
    # 武将技 219 → 221（装备 22 不变）。
    # zhujun 票 01 / 02：朱儁三技（武将技 228 → 231）+ 整肃的两条**标记自身效果**
    # （`carrier = MARKER`，不在武将那半）⇒ 264 → 269；装备 22 不变。
    # 背水批·票 02 / 03：谋田豫两条（震袭 / 扬师）⇒ 275 → 276（武将技 237 → 238）。
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1·凌操【独进】⇒ 284 → 285（武将技 246 → 247）；
    # 装备 22 不变。票 03：留赞【奋音】⇒ 285 → 286（武将技 248 → 249）。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】（锁定技 + 三个修饰器、无流水线）
    # ⇒ 288 → 289（武将技 250 → 251）；装备 22 不变。
    # zhugejin-sp-mou 票 01：SP武将组1·诸葛瑾【弘援】/【明哲】（缓释按 D1① 摘出、不入表）
    # ⇒ 297 → 299（武将技 259 → 261）；装备 22 不变。
    # zhugejin-sp-mou 票 05：诸葛瑾【缓释】⇒ 299 → 300（武将技 261 → 262）；装备 22 不变。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】/【激将】⇒ 303 → 305（武将技 265 → 267，
    # 章武摘出、不入表）；票 03：【章武】随框架件 F1 / F2 收编 ⇒ 305 → 306（武将技 267 → 268）。
    # bingshi-shi-zhonghui 票 12：势包·势钟会启用，四条技能进表 ⇒ 312 → 316
    # （武将技 274 → 278；装备 22 不变）。
    # xing-ganning 票 03：将星独具武将组2·星甘宁两条（锦帆 / 射却）⇒ 316 → 318、
    # 武将技 278 → 280（装备 22 不变）。
    # sp1-xiahouba 票 01：SP武将组1·夏侯霸四条（豹变 + ☆挑衅 / ☆咆哮 / ☆神速）⇒ 326 → 330
    # （武将技 288 → 292；装备 22 不变）。
    # mou-gong-neng-zhangliao-guanyu 票 01：谋攻篇-能包·谋张辽两条（突袭 / 登锋）
    # ⇒ 336 → 338（武将技 297 → 299；装备 22 不变）；票 04：谋关羽两条 ⇒ 338 → 340
    # （武将技 299 → 301）；shan-shenzhaoyun 票 08a：神赵云两条（绝境 / 龙魂）⇒ 345 → 347
    # （武将技 306 → 308；装备 22 不变）。
    # script-batch-2 票 02：孙子兵法遗物 ⇒ 347 → 348（武将技 308 不变；遗物 6 → 7）。
    # sp10-zhangyi 票 01：张翼【执义】⇒ 367 → 368（武将技 327 → 328；装备 22 不变）。
    # sp6-quyi 票 01：麹义【伏骑】/【骄恣】⇒ 368 → 370（武将技 328 → 330；装备 22 不变）。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】⇒ 377 → 378（武将技 337 → 338；装备 22 不变）。
    # sp8-luzhi 票 01：SP武将组8·鲁芝【清忠】/【卫境】⇒ 378 → 380（武将技 338 → 340）。
    # jie-huo-pangde 票 01：界庞德移动版【马术】/【鞬出】⇒ 380 → 382（武将技 340 → 342）。
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】⇒ 382 → 383（武将技 342 → 343）。
    # jie-shan-batch 票 01：界蔡文姬两条（悲歌 / 断肠）⇒ 400 → 402（武将技 360 → 362；装备 22 不变）。
    # jie-shan-batch 票 02：界邓艾三条（屯田 / 凿险 / 急袭）⇒ 402 → 405（武将技 362 → 365）。
    # jie-shan-batch 票 03：界姜维三条（挑衅 / 志继 / 观星）⇒ 405 → 408（武将技 365 → 368）。
    # jie-shan-batch 票 04：界左慈两条（化身 / 新生）⇒ 408 → 410（武将技 368 → 370）。
    # mo-guanyu 票 01 / 03：魔·关羽四条技能 + 鸷烈境标记效果定义 ⇒ 410 → 415
    # （武将技 370 → 374；装备 22 不变）。
    # mo-realm 票 02：魔曹植「幽思境」的**魔境效果定义**（`carrier = REALM`，不在武将那半）
    # ⇒ 415 → 416；装备 22 / 武将技 374 都不变（鸷烈境同时从 MARKER 改载体为 REALM）。
    # doudizhu 票 07：地主专属的两条模式规则技能（飞扬 / 跋扈，`carrier = MODE`，不在武将
    # 那半）⇒ 421 → 423；装备 22 / 武将技 377 都不变。
    # bingshi-qi-dengai 票 01：势邓艾三条 ⇒ 423 → 426；武将那半 377 → 380。
    # 一将成名-2012·荀攸两条（奇策 / 智愚）⇒ 426 → 428；武将那半 380 → 382。
    # 兵势篇-节包·势桓阶三条（共谋 / 正朔 / ☆奇策）⇒ 428 → 431；武将那半 382 → 385。
    assert len(CATALOG) == 433
    assert len(equipment) == 22, "装备不变：本票加的是武将技"
    assert len(heroes) == 387
    assert len([d for d in CATALOG.values() if d.carrier.value == "MODE"]) == 2


def test_the_hero_half_of_the_catalog_is_exactly_the_enabled_hero_sheet():
    """武将那半 = 全部启用武将的技能清单 + 附随技能定义（数据文件是唯一真源）。

    **附随技能**（bingshi-shi-lusu 票 03）的定义也在 ``CATALOG`` 里、载体也是 ``HERO``，
    但它不是武将牌上的技能（由主技能的 ``derived_skills`` 产生）——故它**单独加进
    ``expected``**、不混进"武将面"。判据 = 被某条定义以 ``targets`` 非空派生（与
    ``DerivedSkill`` 的语义同源，不手抄 id）。
    """
    attached = {
        declaration.skill_id
        for definition in CATALOG.values()
        for declaration in definition.derived_skills
        if declaration.targets is not None
    }
    expected = {
        f"hero.{hero.id}.{skill.id}"
        for table in (
            HEROES,
            JIE_HEROES,
            JIE_MOBILE_HEROES,
            FENG_HEROES,
            FENG_MOBILE_HEROES,
            HUO_MOBILE_HEROES,
            HUO_HEROES,
            HOMEBREW_HEROES,
            LEI_HEROES,
            LEI_MOBILE_HEROES,
            JIE_FENG_MOBILE_HEROES,
            LIN_MOBILE_HEROES,
            YIJIANG_2014_HEROES,
            JIE_YIJIANG_2014_MOBILE_HEROES,
            SP5_HEROES,
            SP8_HEROES,
            SP12_HEROES,
            SP10_HEROES,
            # sp3-caiwenji 票 01：SP武将组3·SP蔡文姬（陈情 / 默识）。
            SP3_HEROES,
            SP6_HEROES,
            SP2_MOBILE_HEROES,
            SP1_HEROES,
            YIJIANG_2014_MOBILE_HEROES,
            SHAN_HEROES,
            SHIJI_ZHI_HEROES,
            BINGSHI_JIE_HEROES,
            QUNYING_HEROES,
            YIJIANG_2011_MOBILE_HEROES,
            JIE_YIJIANG_2011_MOBILE_HEROES,
            MOU_GONG_TONG_HEROES,
            SHIJI_YAN_HEROES,
            SHIJI_YONG_HEROES,
            MOU_GONG_ZHI_HEROES,
            MOU_GONG_NENG_HEROES,
            YIJIANG_2011_HEROES,
            XIULI_HEROES,
            JIE_HUO_MOBILE_HEROES,
            JIE_LIN_MOBILE_HEROES,
            YIJIANG_2013_HEROES,
            # yijiang-2015-caorui 票 01：一将成名-2015（曹叡：恢拓 / 明鉴 / 兴衰）。
            YIJIANG_2015_HEROES,
            YIJIANG_2012_HEROES,
            JIE_YIJIANG_2012_HEROES,
            # bingshi-shi-zhonghui 票 12：势包·势钟会启用后进默认池（四条技能）。
            BINGSHI_SHI_HEROES,
            # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾（屯田 / 凿险 / 急袭）。
            BINGSHI_QI_HEROES,
            # xing-ganning 票 03：将星独具武将组2·星甘宁（两条技能）。
            JIANGXING_HEROES,
            # mo-caozhi 票 01：魔势力·魔曹植（维清 / 式微 / 黍离）。
            MO_HEROES,
        )
        for hero in table.heroes
        if hero.enabled
        for skill in hero.skills
    } | attached
    actual = {d.skill_id for d in CATALOG.values() if d.carrier.value == "HERO"}

    assert actual == expected
    # jushou-lusu 票 01：沮授两条 ⇒ 164 → 166；票 02：鲁肃两条 ⇒ 166 → 168。
    # jie-feng-batch2 票 01：界夏侯渊移动版【神速】⇒ 168 → 169；票 02：界张角移动版三条 ⇒ 169 → 172。
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】⇒ 172 → 173；票 02：界顾雍移动版 ⇒ 174。
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】⇒ 174 → 175。
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】⇒ 175 → 176；票 09 补【秉壹】⇒ 177。
    # yijiang-2014 票 08（W4b）：同一个陈群补【法恩】⇒ 177 → 178。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版两条 ⇒ 178 → 180。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版补【法恩】⇒ 180 → 181。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版补【秉壹】⇒ 181 → 182。
    # sp5-mayunlu-panjun 票 01 / 02：SP武将组5 四技 ⇒ 182 → 186。
    # sp5-pangtong-liuqi 票 01 / 02：SP庞统三技 + 刘琦两技 ⇒ 186 → 191。
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】⇒ 197 → 198。
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】⇒ 198 → 199。
    # sp8-liuyan 票 01：刘焉【图射】/【立牧】⇒ 199 → 201。
    # bingshi-jie 票 01：势赵云两条 ⇒ 208 → 210。
    # mou-gong-tong 票 01：谋刘赪两条 ⇒ 219 → 221。
    # zhujun 票 01：朱儁三技（佯解 / 拒降 / 厚俸）⇒ 228 → 231。
    # 背水批·票 02：谋田豫【震袭】⇒ 231 → 232；票 03：同将补【扬师】⇒ 232 → 233。
    # xiuli-qiankun-1 票 01：凌操【独进】⇒ 246 → 247；票 02：孙茹【影箭】/【释衅】⇒ 247 → 249。
    # 票 03：留赞【奋音】⇒ 249 → 250。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 250 → 251。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】/【明哲】⇒ 259 → 261（缓释摘出、不入表）。
    # zhugejin-sp-mou 票 05：诸葛瑾【缓释】（能力位）⇒ 261 → 262。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】/【激将】⇒ 265 → 267（章武摘出、不入表）。
    # 票 03：【章武】随框架件 F1 / F2 收编 ⇒ 267 → 268。
    # bingshi-shi-zhonghui 票 12：势钟会四条 ⇒ 274 → 278。
    # xing-ganning 票 03：星甘宁两条 ⇒ 278 → 280。
    # sp1-xiahouba 票 01：夏侯霸四条 ⇒ 288 → 292。
    # mou-gong-neng-zhangliao-guanyu 票 01：谋张辽两条 ⇒ 297 → 299；
    # 票 04：谋关羽两条 ⇒ 299 → 301；shan-shenzhaoyun 票 08a：神赵云两条 ⇒ 306 → 308。
    # sp10-zhangyi 票 01：张翼【执义】⇒ 327 → 328。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】⇒ 337 → 338。
    # sp8-luzhi 票 01：SP武将组8·鲁芝【清忠】/【卫境】⇒ 338 → 340。
    # jie-huo-pangde 票 01：界庞德移动版【马术】/【鞬出】⇒ 340 → 342。
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】⇒ 342 → 343。
    # jie-lin-batch 票 01 / 02：界曹丕移动版三条 + 界董卓移动版四条 ⇒ 343 → 350。
    # jie-shan-batch 票 01：界蔡文姬两条 ⇒ 360 → 362；票 02：界邓艾三条 ⇒ 362 → 365；
    # 票 03：界姜维三条 ⇒ 365 → 368；票 04：界左慈两条 ⇒ 368 → 370。
    # mo-guanyu 票 01 / 03：魔·关羽四条 ⇒ 370 → 374。
    # 兵势篇-节包·势桓阶三条（共谋 / 正朔 / ☆奇策）⇒ 382 → 385。
    assert len(expected) == 387


def test_every_hero_skill_id_is_fully_qualified():
    enabled = (
        set(ENABLED)
        | set(JIE_ENABLED)
        | set(JIE_MOBILE_ENABLED)
        | set(FENG_ENABLED)
        | set(FENG_MOBILE_ENABLED)
        | set(HUO_MOBILE_ENABLED)
        | set(HUO_ENABLED)
        | set(HOMEBREW_ENABLED)
        | set(LEI_ENABLED)
        | set(LEI_MOBILE_ENABLED)
        | set(JIE_FENG_MOBILE_ENABLED)
        | set(LIN_MOBILE_ENABLED)
        | set(YIJIANG_2014_ENABLED)
        | set(YIJIANG_2014_MOBILE_ENABLED)
        | set(JIE_YIJIANG_2014_MOBILE_ENABLED)
        | set(SP5_ENABLED)
        | set(SP8_ENABLED)
        | set(SP12_ENABLED)
        | set(SP10_ENABLED)
        | set(SP3_ENABLED)
        | set(SP6_ENABLED)
        # sp2-zhugeke 票 01：SP武将组2·移动版·诸葛恪移动版。
        | set(SP2_MOBILE_ENABLED)
        | set(SP1_ENABLED)
        | set(SHAN_ENABLED)
        | set(SHIJI_ZHI_ENABLED)
        | set(BINGSHI_JIE_ENABLED)
        | set(MOU_GONG_TONG_ENABLED)
        | set(QUNYING_ENABLED)
        | set(SHIJI_YAN_ENABLED)
        | set(SHIJI_YONG_ENABLED)
        | set(MOU_GONG_ZHI_ENABLED)
        | set(MOU_GONG_NENG_ENABLED)
        | set(YIJIANG_2011_ENABLED)
        | set(YIJIANG_2011_MOBILE_ENABLED)
        | set(JIE_YIJIANG_2011_MOBILE_ENABLED)
        | set(XIULI_ENABLED)
        | set(JIE_HUO_MOBILE_ENABLED)
        | set(JIE_LIN_MOBILE_ENABLED)
        | set(YIJIANG_2013_ENABLED)
        # yijiang-2015-caorui 票 01：一将成名-2015（曹叡）。
        | set(YIJIANG_2015_ENABLED)
        | set(YIJIANG_2012_ENABLED)
        | set(JIE_YIJIANG_2012_ENABLED)
        # bingshi-shi-zhonghui 票 12：势包·势钟会启用（四条技能的武将 id 必须进这份名册）。
        | set(BINGSHI_SHI_ENABLED)
        # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾。
        | set(BINGSHI_QI_ENABLED)
        # xing-ganning 票 03：将星独具武将组2·星甘宁。
        | set(JIANGXING_ENABLED)
        # mo-caozhi 票 01：魔势力·魔曹植。
        | set(MO_ENABLED)
    )
    for definition in CATALOG.values():
        if definition.carrier.value != "HERO":
            continue
        parts = definition.skill_id.split(".")
        assert parts[0] == "hero"
        assert parts[1] in enabled, "技能 id 的武将在启用名单里"
        assert len(parts) == 3


# ---------------------------------------------------------------------------
# ② 同一 owner 同一时机只有一条技能（R5-Q1 的落地依据）
# ---------------------------------------------------------------------------


_SAME_TIMING_ALLOWED: frozenset[str] = frozenset(
    {
        # shanbao-sunce 票 02：界孙策【魂姿】（觉醒技 = **强制段**）与 ☆【英魂】
        # （「你可以…」= **可选段**）同挂 `PHASE_PREPARE`。次序已有裁定：账本 L1361
        # 「同档内强制段先于可选项」——派发环先把强制段跑完、再给可选项出面，两条互不
        # 消费对方的答案，不是"两条并列的可选段抢先手"（同形先例 = 山包·姜维【志继】+
        # ☆【观星】、标孙策【魂姿】+☆【英魂】；那两张表还没并进本条的扫描列表）。
        "jie_sunce:PHASE_PREPARE",
        # jie-shan-batch 票 03：界姜维【志继】（觉醒 = 强制段）+ ☆【观星】（可选段）同挂
        # PHASE_PREPARE（山包·姜维那张表没并进本条的扫描列表；界姜维进 `jie` 表 ⇒ 必须登记）。
        "jie_jiangwei:PHASE_PREPARE",
    }
)
"""同一时机上挂着**两条技能**、但次序**已有账本裁定**的组合（`<武将 id>:<时机>`）。

空集之外新增条目 = 一次重新裁定：理由必须指到账本行或票号，不能只写"没问题"。
"""


def test_the_enabled_heroes_have_no_two_skills_on_the_same_timing():
    """验收 2：25 名里不存在同一 owner 同一时机的两条技能。

    判据 = 该武将的每条技能定义的 ``hooks`` 的时机集合两两不交；主公技与普通技同样
    受此约束（它们同住一张武将牌）。将来加武将时这条断言先变红。
    """
    duplicated: dict[str, list[str]] = defaultdict(list)
    for hero in (
        *HEROES.heroes,
        *JIE_HEROES.heroes,
        *JIE_MOBILE_HEROES.heroes,
        *FENG_HEROES.heroes,
        *FENG_MOBILE_HEROES.heroes,
        *HUO_MOBILE_HEROES.heroes,
        *JIE_FENG_MOBILE_HEROES.heroes,
        *LIN_MOBILE_HEROES.heroes,
        *YIJIANG_2014_HEROES.heroes,
        *YIJIANG_2014_MOBILE_HEROES.heroes,
        *JIE_YIJIANG_2014_MOBILE_HEROES.heroes,
        *YIJIANG_2011_MOBILE_HEROES.heroes,
        *JIE_YIJIANG_2011_MOBILE_HEROES.heroes,
        *YIJIANG_2013_HEROES.heroes,
        *YIJIANG_2015_HEROES.heroes,
        *YIJIANG_2012_HEROES.heroes,
        *JIE_YIJIANG_2012_HEROES.heroes,
    ):
        if hero.id not in (
            set(ENABLED)
            | set(JIE_ENABLED)
            | set(JIE_MOBILE_ENABLED)
            | set(FENG_ENABLED)
            | set(FENG_MOBILE_ENABLED)
            | set(HUO_MOBILE_ENABLED)
            | set(JIE_FENG_MOBILE_ENABLED)
            | set(LIN_MOBILE_ENABLED)
            | set(YIJIANG_2014_ENABLED)
            | set(JIE_YIJIANG_2014_MOBILE_ENABLED)
        ):
            continue
        by_timing: dict[Timing, list[str]] = defaultdict(list)
        for skill in hero.skills:
            definition = CATALOG[f"hero.{hero.id}.{skill.id}"]
            for hook in definition.hooks:
                by_timing[hook.timing].append(skill.id)
        for timing, owners in by_timing.items():
            # 判据是"**两条技能**同一时机"（同一张武将牌上的两段彼此独立的机制）：
            # 一条技能自己在一个时机上挂两条钩子是另一回事——**界【激将】**就是这种
            # （yijiang-2014-round2 票 20：② 的收益段与机械锁的解锁观测同一时机，
            # 两者互不消费对方的答案），故按技能 id 去重后再判。
            key = f"{hero.id}:{timing.value}"
            if len(set(owners)) > 1 and key not in _SAME_TIMING_ALLOWED:
                duplicated[key] = list(dict.fromkeys(owners))

    assert not duplicated, (
        "同一时机上挂着**两条不同的技能**时必须有重新裁定"
        f"（同一条技能的多个钩子不算：{dict(duplicated)}）"
    )


# ---------------------------------------------------------------------------
# ③ 25 名的 gender / kingdom / hp_max 与第九章一致
# ---------------------------------------------------------------------------


def test_every_hero_matches_the_rule_book_stats():
    """验收 4：表驱动逐名核对（期望值是手抄的独立真源，不从数据文件回读）。"""
    assert set(_HERO_STATS) == {hero.id for hero in HEROES.heroes}
    for hero in HEROES.heroes:
        kingdom, gender, hp_max = _HERO_STATS[hero.id]
        assert (hero.kingdom, hero.gender, hero.hp_max) == (kingdom, gender, hp_max), hero.id


# ---------------------------------------------------------------------------
# ④ 启用门控：25 名全开（P0 收口）
# ---------------------------------------------------------------------------


def test_the_enabled_pool_is_exactly_the_sixteen_and_the_rest_stay_dark():
    """验收 5：启用池 = **25** 名（M6 票 03 的 P0 收口："另外几名的启停"这一档消失了）。

    函数名沿用 M3 的节点名（``test_dod_m3`` 的 DoD 绑定），数字以函数体为准。启用字段
    仍是唯一判据（不是"数据里存在即启用"）：读回的门控行为由
    :func:`test_enabled_hero_ids_reads_the_table_enablement`（``tests/test_hero_dealing.py``）
    用一张只开一名的合成表继续钉住。
    """
    ids = enabled_hero_ids(HEROES)

    assert set(ids) == set(ENABLED) == {hero.id for hero in HEROES.heroes}
    assert len(ids) == 25
    assert DISABLED == (), "P0 收口后没有落选武将"
    assert all(HEROES.by_id(hero_id).enabled for hero_id in ENABLED)


def test_a_hero_skill_missing_from_the_catalog_never_produces_an_instance(monkeypatch):
    """技能不在 ``CATALOG`` 里 ⇒ 连构造局面都产不出实例（原"未启用武将"的判据）。

    P0 收口后 25 名全部启用，"未启用 ⇒ 无实例"这一档不再有真实载体；它当时真正依赖的
    机制是**技能定义缺席**（``resolve_instances`` 只查 ``CATALOG``，不看 ``enabled``——
    启用门控在**发放**侧，见 ``test_the_enabled_pool_feeds_a_real_deal_without_the_hero_substream``）。
    故这里用 monkeypatch 拿掉甘宁的【奇袭】定义，断言同一判据仍然成立。
    """
    from sgs.skills import catalog as catalog_module
    from sgs.skills import resolve_instances

    without_qixi = {
        skill_id: definition
        for skill_id, definition in catalog_module.CATALOG.items()
        if skill_id != "hero.ganning.qixi"
    }
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(without_qixi))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="ganning"), SeatSpec(hero="lvmeng")],
    )

    owned = {instance.skill_id for instance in resolve_instances(state)}
    assert "hero.ganning.qixi" not in owned, "缺定义 ⇒ 不产出实例"
    assert "hero.lvmeng.keji" in owned, "同一局面里别人的已登记技能照常产出"


def test_the_enabled_pool_feeds_a_real_deal_without_the_hero_substream():
    """``hero_pool=()`` = 数据文件的启用池 ⇒ 真发牌取到 25 名里的两名。"""
    from sgs.data import deal_heroes
    from sgs.engine import RandomSource

    dealt = deal_heroes(
        seat_count=2,
        stream=RandomSource(1).substream("hero"),
        hero_pool=(),
        table=HEROES,
    )

    assert dealt is not None
    assert len(set(dealt)) == 2
    assert set(dealt) <= set(ENABLED)

    # 启用门控的**发放侧**判据：合成一张只开第一名的表，启用池随之收缩到一名。
    only_first = HEROES.model_copy(
        update={
            "heroes": (
                HEROES.heroes[0].model_copy(update={"enabled": True}),
                *(
                    hero.model_copy(update={"enabled": False})
                    for hero in HEROES.heroes[1:]
                ),
            )
        }
    )
    shrunk = deal_heroes(
        seat_count=1,
        stream=RandomSource(1).substream("hero"),
        hero_pool=(),
        table=only_first,
    )
    assert shrunk == (HEROES.heroes[0].id,), "禁用其它武将后启用池只剩第一名"


# ---------------------------------------------------------------------------
# ⑤ 性别接线：真实对局里 ``Player.gender`` 由武将数据填值
# ---------------------------------------------------------------------------


def test_a_real_game_fills_every_seat_gender_from_its_hero():
    """票 04 的遗留议题在此收口：性别随武将数据填进 ``Player``。"""
    from sgs.data import RuleConfig
    from sgs.engine import build_initial

    state, _ = build_initial(
        seed=3,
        rule_config=RuleConfig(player_count=4),
        pack=PACK,
        heroes=("diaochan", "zhouyu", "daqiao", "lvbu"),
    )

    assert [player.gender for player in state.players] == [
        Gender.FEMALE,
        Gender.MALE,
        Gender.FEMALE,
        Gender.MALE,
    ]
    assert [player.gender for player in state.players] == [
        HEROES.by_id(player.hero).gender for player in state.players
    ]


# ---------------------------------------------------------------------------
# ⑥ 时机面纪律：本批不新解封枚举位
# ---------------------------------------------------------------------------


def test_the_four_new_skills_only_use_dispatched_timings():
    """票 12 只「照表登记」：四条新技能的钩子时机都已在派发白名单里（不新解封枚举位）。"""
    for skill_id in (
        "hero.machao.mashu",
        "hero.daqiao.liuli",
        "hero.zhouyu.yingzi",
        "hero.diaochan.biyue",
    ):
        definition = CATALOG[skill_id]
        for hook in definition.hooks:
            assert hook.timing in DISPATCH_WHITELIST, (skill_id, hook.timing)
        assert definition.seams == (), f"{skill_id} 不该带帧内接缝"


# ---------------------------------------------------------------------------
# 共用脚本参与者与推进器（与票 10 的手写推进同形，已收进 ``support``）
# ---------------------------------------------------------------------------

_PASS = PassPlayer()


def _run(engine, players, stop):
    return run_queries(engine, players, stop)


def _drawn(engine) -> bool:
    """阶段体的**结算后**判据：时机记录在派发**之前**落（票 10 的帧外阶段体），
    故推进器要用「钩子已经跑完」这个更晚的事实当停止条件——摸牌阶段看基础摸牌、
    结束阶段看下一回合的 ``TURN_AFTER_END``。"""
    return any(
        record.kind == "timing" and record.timing is Timing.PHASE_DRAW_END
        for record in engine.records
    )


def _after(engine, timing: Timing) -> bool:
    """``timing`` 之后**再过一条**同帧记录才停：用于"钩子已跑完"的观察点。"""
    if not ran_timing(engine, timing):
        return False
    if timing is Timing.PHASE_DRAW:
        return _drawn(engine)
    return ran_timing(engine, Timing.TURN_AFTER_END)


class _PhaseBodyPlayer:
    """阶段体技能的脚本玩家：是否发动 + 其余最小应答。"""

    def __init__(self, *, skill_id: str, activate: bool) -> None:
        self.skill_id = skill_id
        self.activate = activate
        self.queries = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == self.skill_id:
            self.queries.append(query)
            if not self.activate:
                return next(a for a in query.legal_actions if isinstance(a, Pass))
            return next(a for a in query.legal_actions if a.kind == "ActivateSkill")
        if query.kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        return query.legal_actions[0]


# ---------------------------------------------------------------------------
# ⑦ 周瑜【英姿】：摸牌阶段多摸一张（锁定：非锁定，问一次）
# ---------------------------------------------------------------------------


def test_yingzi_draws_one_extra_card_in_the_draw_phase():
    deck = tuple(range(10, 20))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhouyu"), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _PhaseBodyPlayer(skill_id="hero.zhouyu.yingzi", activate=True)

    _run(engine, [player, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert len(player.queries) == 1, "问一次「是否发动」"
    assert len(engine.state.player(0).hand) == DRAW_COUNT + 1
    assert list(engine.state.player(0).hand) == list(deck[: DRAW_COUNT + 1])


def test_declining_yingzi_leaves_the_draw_phase_at_two_cards():
    deck = tuple(range(10, 20))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhouyu"), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _PhaseBodyPlayer(skill_id="hero.zhouyu.yingzi", activate=False)

    _run(engine, [player, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert len(player.queries) == 1
    assert list(engine.state.player(0).hand) == list(deck[:DRAW_COUNT])


# ---------------------------------------------------------------------------
# ⑧ 貂蝉【闭月】：结束阶段摸一张
# ---------------------------------------------------------------------------


def test_biyue_draws_one_card_in_the_finish_phase():
    """结束阶段摸一张：摸到的正是牌堆顶。

    摸牌阶段的 2 张在弃牌阶段被弃掉（4 + 2 > 体力上限 4），故结束时手里是
    「原来的 4 张 + 结束阶段摸的第 3 张」。
    """
    deck = tuple(range(10, 30))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4, hero="diaochan", hand=tuple(range(50, 54))), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _PhaseBodyPlayer(skill_id="hero.diaochan.biyue", activate=True)

    _run(engine, [player, _PASS], lambda e: _after(e, Timing.PHASE_FINISH))

    assert len(player.queries) == 1, "结束阶段问一次「是否发动」"
    assert engine.state.player(0).hp_max == 4
    assert sorted(engine.state.player(0).hand) == sorted([*range(50, 54), deck[2]])
    assert [engine.state.card(card_id).card_id for card_id in engine.state.discard] == list(
        deck[:2]
    )


def test_declining_biyue_leaves_the_hand_alone():
    deck = tuple(range(10, 30))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4, hero="diaochan", hand=tuple(range(50, 54))), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _PhaseBodyPlayer(skill_id="hero.diaochan.biyue", activate=False)

    _run(engine, [player, _PASS], lambda e: _after(e, Timing.PHASE_FINISH))

    assert len(player.queries) == 1
    assert sorted(engine.state.player(0).hand) == list(range(50, 54)), "不发动 ⇒ 一张都不摸"


# ---------------------------------------------------------------------------
# ⑨ 张辽【突袭】：摸牌阶段放弃摸牌，改为获得至多两名其他角色各一张手牌（M6 票 01）
#
# 官方 §九 L964–966。形态 = 阶段体（``PHASE_DRAW``）+ 一步座位询问（``PickSeats``，
# 1–2 名、可少选）+ 不摸牌（引擎的摸牌张数被技能改写成 0）。
# ---------------------------------------------------------------------------

TUXI = "hero.zhangliao.tuxi"
LUOYI = "hero.xuchu.luoyi"


class _TuxiPlayer:
    """【突袭】的脚本玩家：按 ``seats`` 依次选人，选完用 ``Pass`` 收「至多两名」。"""

    def __init__(self, *, seats: tuple[int, ...] = (), activate: bool = True) -> None:
        self._seats = list(seats)
        self.activate = activate
        self.queries: list = []
        self.options: list = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == TUXI:
            self.queries.append(query)
            if self.activate:
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == "SELECT_OPTIONS" and str(query.skill_id).startswith("tuxi:"):
            # table-ux-overhaul 票 13：座位多选一次问齐 —— ``seats`` 一次性提交成集合。
            self.options.append(query)
            choices = tuple(
                f"seat:{seat}" for seat in self._seats if f"seat:{seat}" in query.options
            )
            self._seats.clear()
            if choices:
                return SelectOptions(
                    choices=choices, answers_seq=query.seq
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]
        if query.kind == "PLAY_PHASE":
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        return query.legal_actions[0]


def _tuxi_deck(*hands: tuple[int, ...]) -> tuple[int, ...]:
    used = {card_id for hand in hands for card_id in hand}
    return tuple(index for index in range(len(PACK.deck.cards)) if index not in used)


def test_tuxi_takes_one_hidden_hand_card_from_up_to_two_others_instead_of_drawing():
    """发动 ⇒ 牌堆一张不动，两名角色各少一张手牌、张辽多两张。"""
    dodges = cards_of_type(PACK, "dodge")
    hand_a, hand_b = dodges[0], dodges[1]
    deck = _tuxi_deck((hand_a,), (hand_b,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhangliao"),
            SeatSpec(hand=(hand_a,)),
            SeatSpec(hand=(hand_b,)),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _TuxiPlayer(seats=(1, 2))

    _run(engine, [player, _PASS, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert len(player.queries) == 1, "摸牌阶段问一次「是否发动」"
    assert len(player.options) == 1, "至多两名 ⇒ **一次**问齐（座位多选）"
    assert "seat:1" in player.options[0].options and "seat:2" in player.options[0].options
    assert player.options[0].max_selected == 2, "「至多两名」的上限由引擎给"
    assert sorted(engine.state.player(0).hand) == sorted([hand_a, hand_b])
    assert engine.state.player(1).hand == []
    assert engine.state.player(2).hand == []
    assert list(engine.state.deck) == list(deck), "放弃摸牌 ⇒ 牌堆一张都没少"


def test_tuxi_can_take_from_only_one_character():
    """「至多两名」⇒ 选一名后放弃，仍算发动（牌堆照样不摸）。"""
    dodges = cards_of_type(PACK, "dodge")
    hand_a, hand_b = dodges[0], dodges[1]
    deck = _tuxi_deck((hand_a,), (hand_b,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhangliao"),
            SeatSpec(hand=(hand_a,)),
            SeatSpec(hand=(hand_b,)),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _TuxiPlayer(seats=(1,))

    _run(engine, [player, _PASS, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert len(player.options) == 1, "一次问齐：只选一名（可少选）"
    assert sorted(engine.state.player(0).hand) == [hand_a]
    assert engine.state.player(1).hand == []
    assert engine.state.player(2).hand == [hand_b], "没被选中的人手牌不动"
    assert list(engine.state.deck) == list(deck)


def test_declining_tuxi_draws_two_cards():
    dodges = cards_of_type(PACK, "dodge")
    hand_a, hand_b = dodges[0], dodges[1]
    deck = _tuxi_deck((hand_a,), (hand_b,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhangliao"),
            SeatSpec(hand=(hand_a,)),
            SeatSpec(hand=(hand_b,)),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _TuxiPlayer(activate=False)

    _run(engine, [player, _PASS, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert len(player.queries) == 1
    assert player.options == []
    assert list(engine.state.player(0).hand) == list(deck[:DRAW_COUNT])
    assert engine.state.player(1).hand == [hand_a]
    assert engine.state.player(2).hand == [hand_b]


def test_tuxi_is_not_offered_when_no_other_character_has_hand_cards():
    """没有可拿的手牌 ⇒ 该实例连"是否发动"都不问（正常摸两张）。"""
    deck = tuple(range(10, 30))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhangliao"), SeatSpec(), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _TuxiPlayer(seats=())

    _run(engine, [player, _PASS, _PASS], lambda e: _after(e, Timing.PHASE_DRAW))

    assert player.queries == []
    assert list(engine.state.player(0).hand) == list(deck[:DRAW_COUNT])


# ---------------------------------------------------------------------------
# ⑩ 许褚【裸衣】：摸牌阶段少摸一张；若如此做，本回合【杀】/【决斗】伤害 +1
#
# 官方 §九 L968–970。形态 = 阶段体（``PHASE_DRAW``，把摸牌张数改写成 1 并落本回合
# 状态）+ ``DAMAGE_DEAL_AMOUNT`` 修饰器（来源侧）+ 回合末清理。
# ---------------------------------------------------------------------------


class _LuoyiPlayer:
    """【裸衣】的脚本玩家：第一次「是否发动」同意；出牌阶段用第一张指向座位 1 的收益牌。"""

    def __init__(self, *, activate: bool = True, card_type: str = "slash") -> None:
        self.activations_left = 1 if activate else 0
        self.card_type = card_type
        self.queries: list = []
        self.cards_used = 0

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == LUOYI:
            self.queries.append(query)
            if self.activations_left:
                self.activations_left -= 1
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if (
                    isinstance(action, UseCard)
                    and action.card.type == self.card_type
                    and action.targets == (1,)
                ):
                    self.cards_used += 1
                    return action
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        if query.kind == "DODGE":
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        return query.legal_actions[0]


def _turn_ends(engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
    )


def test_luoyi_draws_one_fewer_and_this_turns_slash_deals_one_more():
    slash = cards_of_type(PACK, "slash")[0]
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index != slash)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="xuchu", hand=(slash,)), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _LuoyiPlayer()

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert len(player.queries) == 1
    assert engine.state.player(0).hand == [deck[0]], "少摸一张 ⇒ 只摸到牌堆顶第 1 张"
    assert engine.state.player(1).hp == 2, "本回合的【杀】基础 1 点 + 【裸衣】1 点"
    assert player.cards_used == 1


def test_luoyi_also_adds_one_to_this_turns_duel_damage():
    """规则写的是「【杀】或【决斗】」：决斗造成的伤害同样 +1（付 1 张换 2 点）。"""
    duel = cards_of_type(PACK, "duel")[0]
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index != duel)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="xuchu", hand=(duel,)), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _LuoyiPlayer(card_type="duel")

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert player.cards_used == 1
    assert engine.state.player(1).hp == 2, "【决斗】基础 1 点 + 【裸衣】1 点"
    assert engine.state.player(0).hp == 4, "许褚自己不受伤"


def test_declining_luoyi_draws_two_and_the_slash_deals_one():
    slash = cards_of_type(PACK, "slash")[0]
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index != slash)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="xuchu", hand=(slash,)), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _LuoyiPlayer(activate=False)

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert len(player.queries) == 1
    assert list(engine.state.player(0).hand) == list(deck[:DRAW_COUNT])
    assert engine.state.player(1).hp == 3, "不发动 ⇒ 【杀】只有基础 1 点"


def test_the_luoyi_bonus_is_gone_after_the_turn_ends():
    """+1 的作用域 = **本回合结束**：下个自己的回合再用【杀】，伤害回到 1 点。"""
    slash_ids = cards_of_type(PACK, "slash")
    first, second = slash_ids[0], slash_ids[1]
    non_slash = [
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.type != "slash" and index not in (first, second)
    ]
    deck = (non_slash[0], non_slash[1], non_slash[2], second, *non_slash[3:], slash_ids[2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="xuchu", hand=(first,)), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _LuoyiPlayer()

    _run(engine, [player, _PASS], lambda e: _turn_ends(e) >= 3)

    # 回合 1：裸衣 + 【杀】= 2 点；回合 2 是对手的空过；回合 3 的【杀】= 1 点。
    assert player.cards_used == 2
    assert engine.state.player(1).hp == 1, "回合结束 +1 消失，第三回合的【杀】只造成 1 点"
    assert engine.state.player(0).hand == [non_slash[0], non_slash[3]], (
        "回合 3 正常摸两张（无【裸衣】），用掉一张【杀】"
    )


# ---------------------------------------------------------------------------
# ⑪ 吕蒙【克己】（M6 票 03）：出牌阶段内未使用 / 打出过【杀】⇒ 可以跳过弃牌阶段
#
# §九 L1027–1028。形态 = 阶段体（``PHASE_DISCARD_START``，非锁定 ⇒ 问"是否发动"）+
# 座位级事实"本回合出牌阶段内是否用过 / 打出过【杀】"（引擎在 ``start_use`` /
# ``play_card`` 写、``_phase_play_start`` 复位）+ ``Engine.skip_discard_phase``。
# 判据只从外部观测：弃牌阶段的 ``SKILL_ACTIVATION`` 询问、DISCARD 询问、手牌最终张数。
# ---------------------------------------------------------------------------

KEJI = "hero.lvmeng.keji"


class _KejiPlayer:
    """【克己】脚本：可选先用一张【杀】，再决定是否发动克己，其余最小应答。"""

    def __init__(self, *, use_slash: bool = False, activate: bool = True) -> None:
        self.use_slash = use_slash
        self.activate = activate
        self.slash_used = False
        self.keji_queries: list = []
        self.discard_queries: list = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == KEJI:
            self.keji_queries.append(query)
            if self.activate:
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == "PLAY_PHASE":
            if self.use_slash and not self.slash_used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.type == "slash"
                        and action.targets == (1,)
                    ):
                        self.slash_used = True
                        return action
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        if query.kind == "DISCARD":
            self.discard_queries.append(query)
        if query.kind == "DODGE":
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        return query.legal_actions[0]


def _keji_state():
    """4 血吕蒙、起手 4 张（摸牌阶段后 6 张 > 上限 4）——不跳过就要弃 2 张。"""
    dodges = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]
    hand = (slash, *dodges[:3])
    deck = _keji_deck(hand)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4, hand=hand, hero="lvmeng"), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )
    return state, hand, deck


def _keji_deck(hand: tuple[int, ...]) -> tuple[int, ...]:
    used = set(hand)
    return tuple(index for index in range(len(PACK.deck.cards)) if index not in used)


def test_keji_skips_the_discard_phase_when_no_slash_was_used():
    """正面：本回合没用过【杀】⇒ 弃牌阶段开始问一次，发动后一张都不弃、直接到结束阶段。"""
    state, hand, deck = _keji_state()
    engine = Engine.from_state(state, seed=7)
    player = _KejiPlayer(activate=True)

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert len(player.keji_queries) == 1, "弃牌阶段开始时问一次「是否发动」"
    assert player.discard_queries == [], "跳过弃牌阶段 ⇒ 不发 DISCARD 询问"
    assert sorted(engine.state.player(0).hand) == sorted((*hand, *deck[:2])), (
        "6 张手牌全部保留（正常弃牌阶段会弃到体力上限 4）"
    )


def test_declining_keji_still_runs_the_discard_phase():
    """反例（可选性）：同样没用过【杀】，放弃发动 ⇒ 照常弃到体力上限。"""
    state, hand, deck = _keji_state()
    engine = Engine.from_state(state, seed=7)
    player = _KejiPlayer(activate=False)

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert len(player.keji_queries) == 1
    assert len(player.discard_queries) == 1, "不发动 ⇒ 正常弃牌询问"
    assert len(engine.state.player(0).hand) == 4, "弃到体力上限"


def test_keji_is_not_offered_after_using_a_slash_in_the_play_phase():
    """反例（条件）：本回合出牌阶段用过【杀】⇒ 连「是否发动」都不问，照常弃牌。"""
    state, hand, deck = _keji_state()
    engine = Engine.from_state(state, seed=7)
    player = _KejiPlayer(use_slash=True, activate=True)

    _run(engine, [player, _PASS], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert player.slash_used, "本局确实用过一张【杀】"
    assert player.keji_queries == [], "用过【杀】⇒ 克己不可发动（连询问都不发）"
    assert len(player.discard_queries) == 1
    assert len(engine.state.player(0).hand) == 4


SKILL_FILES: dict[str, str] = {
    # 魏
    "hero.caocao.jianxiong": "test_hero_damage_after.py",
    "hero.caocao.hujia": "test_hero_lord.py",
    "hero.simayi.fankui": "test_hero_damage_after.py",
    "hero.simayi.guicai": "test_hero_rejudge.py",
    "hero.xiahoudun.ganglie": "test_hero_damage_after.py",
    "hero.zhangliao.tuxi": "test_hero_catalog.py",
    "hero.xuchu.luoyi": "test_hero_catalog.py",
    "hero.guojia.tiandu": "test_hero_rejudge.py",
    "hero.guojia.yiji": "test_hero_damage_after.py",
    "hero.zhenji.luoshen": "test_hero_judgment_loop.py",
    "hero.zhenji.qingguo": "test_hero_transform.py",
    # yijiang-2012-zhonghui 票 01：钟会三条（权计 / 自立 / 排异）。
    "hero.zhong_hui.quanji": "test_hero_yijiang_2012.py",
    "hero.zhong_hui.zili": "test_hero_yijiang_2012.py",
    "hero.zhong_hui.paiyi": "test_hero_yijiang_2012.py",
    # 一将成名-2012·荀攸两条（奇策 / 智愚）。
    "hero.xunyou.qice": "test_hero_yijiang_2012.py",
    "hero.xunyou.zhiyu": "test_hero_yijiang_2012.py",
    # 同票 02：界钟会三条（界包的独立单测文件）。
    "hero.jie_zhong_hui.quanji": "test_hero_jie_yijiang_2012.py",
    "hero.jie_zhong_hui.zili": "test_hero_jie_yijiang_2012.py",
    "hero.jie_zhong_hui.paiyi": "test_hero_jie_yijiang_2012.py",
    # yijiang-2013-manchong-caochong 票 01：满宠两条（峻刑 / 御策）。
    "hero.manchong.junxing": "test_hero_yijiang_2013.py",
    "hero.manchong.yuce": "test_hero_yijiang_2013.py",
    "hero.caochong.chengxiang": "test_hero_yijiang_2013.py",
    "hero.caochong.renxin": "test_hero_yijiang_2013.py",
    # yijiang-2015-caorui 票 01：一将成名-2015·曹叡三条（恢拓 / 明鉴 / 兴衰）。
    "hero.caorui.huituo": "test_hero_yijiang_2015.py",
    "hero.caorui.mingjian": "test_hero_yijiang_2015.py",
    "hero.caorui.xingshuai": "test_hero_yijiang_2015.py",
    # 蜀
    "hero.liubei.rende": "test_hero_active.py",
    "hero.liubei.jijiang": "test_hero_lord.py",
    "hero.guanyu.wusheng": "test_hero_transform.py",
    "hero.zhangfei.paoxiao": "test_hero_limits.py",
    "hero.zhaoyun.longdan": "test_hero_transform.py",
    "hero.machao.mashu": "test_hero_target_change.py",
    "hero.machao.tieqi": "test_hero_response_window.py",
    "hero.zhugeliang.guanxing": "test_hero_arrange.py",
    # 火包 OL（神诸葛亮）：三条技能共用一支测试文件
    "hero.shen_zhugeliang.qixing": "test_hero_huo.py",
    "hero.taishici.tianyi": "test_hero_huo.py",
    "hero.xunyu.quhu": "test_hero_huo.py",
    "hero.xunyu.jieming": "test_hero_huo.py",
    # 界限突破-林包·移动版（jie-lin-batch 票 01）：界曹丕移动版三条。
    "hero.jie_caopi_mobile.xingshang": "test_hero_lin.py",
    "hero.jie_caopi_mobile.fangzhu": "test_hero_lin.py",
    "hero.jie_caopi_mobile.songwei": "test_hero_lin.py",
    # 界限突破-林包·移动版（jie-lin-batch 票 02）：界董卓移动版四条。
    "hero.jie_dongzhuo_mobile.jiuchi": "test_hero_lin.py",
    "hero.jie_dongzhuo_mobile.roulin": "test_hero_lin.py",
    "hero.jie_dongzhuo_mobile.bengkuai": "test_hero_lin.py",
    "hero.jie_dongzhuo_mobile.baonue": "test_hero_lin.py",
    "hero.shen_zhugeliang.kuangfeng": "test_hero_huo.py",
    "hero.shen_zhugeliang.dawu": "test_hero_huo.py",
    "hero.zhugeliang.kongcheng": "test_hero_target_pool.py",
    "hero.huangyueying.jizhi": "test_hero_use_after.py",
    "hero.huangyueying.qicai": "test_hero_limits.py",
    # 吴
    "hero.sunquan.zhiheng": "test_hero_active.py",
    "hero.sunquan.jiuyuan": "test_hero_lord.py",
    "hero.ganning.qixi": "test_hero_transform.py",
    "hero.lvmeng.keji": "test_hero_catalog.py",
    "hero.huanggai.kurou": "test_hero_active.py",
    "hero.zhouyu.yingzi": "test_hero_catalog.py",
    "hero.zhouyu.fanjian": "test_hero_active.py",
    "hero.luxun.qianxun": "test_hero_target_pool.py",
    "hero.luxun.lianying": "test_hero_move_after.py",
    "hero.daqiao.guose": "test_hero_transform.py",
    "hero.daqiao.liuli": "test_hero_target_change.py",
    "hero.sunshangxiang.jieyin": "test_hero_active.py",
    "hero.sunshangxiang.xiaoji": "test_hero_move_after.py",
    # 群
    "hero.huatuo.jijiu": "test_hero_transform.py",
    "hero.huatuo.qingnang": "test_hero_active.py",
    "hero.lvbu.wushuang": "test_hero_response_window.py",
    "hero.diaochan.lijian": "test_hero_active.py",
    "hero.diaochan.biyue": "test_hero_catalog.py",
    # 本票：移动版界曹仁【据守】
    "hero.jie_caoren_mobile.jushou": "test_hero_feng.py",
    # 票 03：风包黄忠【烈弓】
    "hero.huangzhong.liegong": "test_hero_feng.py",
    # 票 04 / 票 06：风包移动版神关羽【武神】/【武魂】
    "hero.shen_guanyu_mobile.wushen": "test_hero_feng.py",
    "hero.shen_guanyu_mobile.wuhun": "test_hero_feng.py",
    # 票 01：风包移动版神吕蒙【涉猎】/【攻心】
    "hero.shen_lvmeng_mobile.shelie": "test_hero_feng.py",
    "hero.shen_lvmeng_mobile.gongxin": "test_hero_feng.py",
    # 界标准（M6 票 04 起）
    "hero.jie_guanyu.wusheng": "test_hero_jie.py",
    "hero.jie_guanyu.yijue": "test_hero_jie.py",
    # shanbao-sunce 票 02：界孙策五条（族级单测住 tests/test_hero_shan.py，与本票同文件）。
    "hero.jie_sunce.jiang": "test_hero_shan.py",
    "hero.jie_sunce.hunzi": "test_hero_shan.py",
    "hero.jie_sunce.zhiba": "test_hero_shan.py",
    "hero.jie_sunce.yingzi": "test_hero_shan.py",
    "hero.jie_sunce.yinghun": "test_hero_shan.py",
    # jie-shan-batch 票 01：界蔡文姬两条（悲歌 B 档小改 / 断肠 C 档同文对）。
    "hero.jie_caiwenji.bange": "test_hero_shan.py",
    "hero.jie_caiwenji.duanchang": "test_hero_shan.py",
    # jie-shan-batch 票 02：界邓艾三条（屯田 B 档小改 / 凿险 B 档小改 / ☆急袭 C 档同文对）。
    "hero.jie_dengai.tuntian": "test_hero_shan.py",
    "hero.jie_dengai.zaoxian": "test_hero_shan.py",
    "hero.jie_dengai.jixi": "test_hero_shan.py",
    # jie-shan-batch 票 03：界姜维三条（挑衅 B 档小改 / 志继 B 档小改 / ☆观星 C 档同文对）。
    "hero.jie_jiangwei.taoxin": "test_hero_shan.py",
    "hero.jie_jiangwei.zhiji": "test_hero_shan.py",
    "hero.jie_jiangwei.guanxing": "test_hero_shan.py",
    # jie-shan-batch 票 04：界左慈两条（化身 B 档小改 / 新生 C 档同文对）。
    "hero.jie_zuoci.huashen": "test_hero_shan.py",
    "hero.jie_zuoci.xinsheng": "test_hero_shan.py",
    "hero.jie_machao.mashu": "test_hero_jie.py",
    "hero.jie_machao.tieqi": "test_hero_jie.py",
    "hero.jie_zhangfei.paoxiao": "test_hero_jie.py",
    "hero.jie_zhangfei.tishen": "test_hero_jie.py",
    # M6 票 07：否定分类四层 + 界甘宁 / 界貂蝉（族级单测文件按票收）
    "hero.jie_ganning.qixi": "test_hero_jie_negation.py",
    "hero.jie_ganning.fenwei": "test_hero_jie_negation.py",
    "hero.jie_diaochan.lijian": "test_hero_jie_negation.py",
    "hero.jie_diaochan.biyue": "test_hero_jie_negation.py",
    # M6 票 06：觉醒技 + ☆ 派生技能 + 界徐庶【诛害】/ 界吕蒙【克己】
    "hero.jie_xushu.zhuhai": "test_hero_jie.py",
    "hero.jie_xushu.qianxue": "test_hero_jie.py",
    "hero.jie_xushu.jianyan": "test_hero_jie.py",
    "hero.jie_lvmeng.keji": "test_hero_catalog.py",
    "hero.jie_lvmeng.qinxue": "test_hero_jie.py",
    "hero.jie_lvmeng.gongxin": "test_hero_jie.py",
    # M6 票 11：额外回合 + 轮次 + 界吕蒙【博图】
    "hero.jie_lvmeng.botu": "test_hero_extra_turn.py",
    # M6 票 09：标签骨架 + 界甄姬【洛神】/【倾国】
    "hero.jie_zhenji.luoshen": "test_tags.py",
    "hero.jie_zhenji.qingguo": "test_tags.py",
    # M6 票 10：武将牌上的牌区 + 界陆逊【谦逊】/【连营】
    "hero.jie_luxun.qianxun": "test_hero_card_zone.py",
    "hero.jie_luxun.lianying": "test_hero_card_zone.py",
    # M6 票 14：界·魏 A（曹操 / 司马懿 / 张辽 / 许褚）
    "hero.jie_caocao.jianxiong": "test_hero_jie_wei.py",
    "hero.jie_caocao.hujia": "test_hero_jie_wei.py",
    "hero.jie_simayi.fankui": "test_hero_jie_wei.py",
    "hero.jie_simayi.guicai": "test_hero_jie_wei.py",
    # feng-zhangjiao 票 01：张角移动版三条（同一张票、同一个测试文件）
    "hero.zhangjiao_mobile.leiji": "test_hero_feng.py",
    "hero.zhangjiao_mobile.guidao": "test_hero_feng.py",
    "hero.zhangjiao_mobile.huangtian": "test_hero_feng.py",
    # huo-dianwei-mobile 票 01：火包移动版典韦【强袭】（新包 → 新测试文件）
    "hero.dianwei_mobile.qiangxi": "test_hero_huo.py",
    # jie-huo-dianwei 票 02：界火包·界典韦移动版【强袭】（同一份表、同一个测试文件）
    "hero.jie_dianwei_mobile.qiangxi": "test_hero_huo.py",
    # jie-huo-pangde 票 01：界火包·界庞德移动版【马术】/【鞬出】
    "hero.jie_pangde_mobile.mashu": "test_hero_huo.py",
    "hero.jie_pangde_mobile.jianding": "test_hero_huo.py",
    # jie-huo-yanliang 票 01：界火包·界颜良文丑移动版【双雄】
    "hero.jie_yanliang_wenchou_mobile.shuangxiong": "test_hero_huo.py",
    # huo-mobile-batch 票 01：火包移动版庞德【马术】/【猛进】
    "hero.pangde_mobile.mashu": "test_hero_huo.py",
    "hero.pangde_mobile.mengjin": "test_hero_huo.py",
    # huo-mobile-batch 票 02：火包移动版庞统【连环】/【涅槃】
    "hero.pangtong_mobile.lianhuan": "test_hero_huo.py",
    "hero.pangtong_mobile.niepan": "test_hero_huo.py",
    "hero.shen_zhouyu_mobile.qinyin": "test_hero_huo.py",
    "hero.shen_zhouyu_mobile.yeyan": "test_hero_huo.py",
    # huo-mobile-batch 票 03：火包移动版袁绍【乱击】/【血裔】
    "hero.yuanshao_mobile.luanji": "test_hero_huo.py",
    "hero.yuanshao_mobile.xueyi": "test_hero_huo.py",
    "hero.jie_zhangliao.tuxi": "test_hero_jie_wei.py",
    "hero.jie_xuchu.luoyi": "test_hero_jie_wei.py",
    # M6 票 15：界·魏 B（郭嘉 / 李典）
    "hero.jie_guojia.tiandu": "test_hero_jie_wei_b.py",
    "hero.jie_guojia.yiji": "test_hero_jie_wei_b.py",
    "hero.jie_lidian.xunxun": "test_hero_jie_wei_b.py",
    "hero.jie_lidian.wangxi": "test_hero_jie_wei_b.py",
    # M6 票 16：界·蜀（刘备 / 赵云 / 诸葛亮）
    "hero.jie_liubei.rende": "test_hero_jie_shu.py",
    "hero.jie_liubei.jijiang": "test_hero_jie_shu.py",
    "hero.jie_zhaoyun.longdan": "test_hero_jie_shu.py",
    "hero.jie_zhaoyun.yajiao": "test_hero_jie_shu.py",
    "hero.jie_zhugeliang.guanxing": "test_hero_jie_shu.py",
    "hero.jie_zhugeliang.kongcheng": "test_hero_jie_shu.py",
    # M6 票 17：界·吴（孙权 / 黄盖 / 大乔 / 孙尚香）
    "hero.jie_sunquan.zhiheng": "test_hero_jie_wu.py",
    "hero.jie_sunquan.jiuyuan": "test_hero_jie_wu.py",
    "hero.jie_huanggai.kurou": "test_hero_jie_wu.py",
    "hero.jie_huanggai.zhaxiang": "test_hero_jie_wu.py",
    "hero.jie_daqiao.guose": "test_hero_jie_wu.py",
    "hero.jie_daqiao.liuli": "test_hero_jie_wu.py",
    "hero.jie_sunshangxiang.jieyin": "test_hero_jie_wu.py",
    "hero.jie_sunshangxiang.xiaoji": "test_hero_jie_wu.py",
    # M6 票 08：手牌上限双轴 + 界周瑜 / 界夏侯惇 / 界黄月英
    "hero.jie_zhouyu.yingzi": "test_hero_jie_hand_limit.py",
    "hero.jie_zhouyu.fanjian": "test_hero_jie_hand_limit.py",
    "hero.jie_xiahoudun.ganglie": "test_hero_jie_hand_limit.py",
    "hero.jie_xiahoudun.qingjian": "test_hero_jie_hand_limit.py",
    "hero.jie_huangyueying.jizhi": "test_hero_jie_hand_limit.py",
    "hero.jie_huangyueying.qicai": "test_hero_jie_hand_limit.py",
    # M6 票 18：界·群（华佗 / 吕布 / 华雄 / 公孙瓒）
    "hero.jie_huatuo.jijiu": "test_hero_jie_qun.py",
    "hero.jie_huatuo.chuli": "test_hero_jie_qun.py",
    "hero.jie_lvbu.wushuang": "test_hero_jie_qun.py",
    "hero.jie_lvbu.liyu": "test_hero_jie_qun.py",
    "hero.jie_huaxiong.yaowu": "test_hero_jie_qun.py",
    "hero.jie_huaxiong.shizhan": "test_hero_jie_qun.py",
    "hero.jie_gongsunzan.qiaomeng": "test_hero_jie_qun.py",
    "hero.jie_gongsunzan.yicong": "test_hero_jie_qun.py",
    # 风包魏延【狂骨】（feng-weiyan 票 01）：锁定技，造伤后逐点回复。
    "hero.weiyan.kuanggu": "test_hero_feng.py",
    "hero.xiahouyuan.shensu": "test_hero_feng.py",
    "hero.jie_xiahouyuan_mobile.shensu": "test_hero_jie_feng.py",
    # jie-feng-batch2 票 02：界张角移动版三条
    "hero.jie_zhangjiao_mobile.leiji": "test_hero_jie_feng.py",
    "hero.jie_zhangjiao_mobile.guidao": "test_hero_jie_feng.py",
    "hero.jie_zhangjiao_mobile.huangtian": "test_hero_jie_feng.py",
    "hero.yuji_mobile.guohuo": "test_hero_feng.py",
    # 界限突破-风包·移动版（jie-feng-batch 票 01）：界黄忠移动版【烈弓】。
    "hero.jie_huangzhong_mobile.liegong": "test_hero_jie_feng.py",
    # jie-feng-batch 票 02：界魏延移动版【狂骨】【奇谋】。
    "hero.jie_weiyan_mobile.kuanggu": "test_hero_jie_feng.py",
    "hero.jie_weiyan_mobile.qimou": "test_hero_jie_feng.py",
    # huo-wolong-yanliang 票 01：火包·OL 卧龙诸葛（八阵 / 火计 / 看破）。
    "hero.wolong_zhugeliang.bazhen": "test_hero_huo.py",
    "hero.wolong_zhugeliang.huoji": "test_hero_huo.py",
    "hero.wolong_zhugeliang.kanpo": "test_hero_huo.py",
    "hero.yanliang_wenchou.shuangxiong": "test_hero_huo.py",
    # mou-gong-tong 票 01：谋攻篇-同包·谋刘赪【掠影】【莺舞】（新包 → 新测试文件）。
    "hero.mou_liucheng.lveying": "test_hero_mou_gong_tong.py",
    "hero.mou_liucheng.yingwu": "test_hero_mou_gong_tong.py",
    # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）的两条技能同住这个测试文件。
    "hero.mou_xiahoudun.ganglie": "test_hero_mou_gong_tong.py",
    "hero.mou_xiahoudun.qingjian": "test_hero_mou_gong_tong.py",
    # qunying 票 01：群英包·「锋势」陆逊【谦逊】【连营】（新包 → 新测试文件）。
    "hero.qunying_luxun.qianxun": "test_hero_qunying.py",
    "hero.qunying_luxun.lianying": "test_hero_qunying.py",
    # shiji-yong-shenmachao 票 01：始计篇-勇包·神马超（新包 → 新测试文件）。
    "hero.shen_machao.yuli": "test_hero_shiji_yong.py",
    "hero.shen_machao.tingwei": "test_hero_shiji_yong.py",
    "hero.shen_machao.jimie": "test_hero_shiji_yong.py",
    # 背水批·票 01：始计篇-勇包·陈武董袭（同一份包级单测文件）。
    "hero.chenwu_dongxi.yilie": "test_hero_shiji_yong.py",
    "hero.chenwu_dongxi.fenming": "test_hero_shiji_yong.py",
    # 背水批·票 02：谋攻篇-知包·谋田豫（新包 → 新测试文件）；票 03 补【扬师】。
    "hero.mou_tianyu.zhenxi": "test_hero_mou_gong_zhi.py",
    "hero.mou_liubei.rende": "test_hero_mou_gong_zhi.py",
    "hero.mou_liubei.jijiang": "test_hero_mou_gong_zhi.py",
    "hero.mou_liubei.zhangwu": "test_hero_mou_gong_zhi.py",
    "hero.mou_tianyu.yangshi": "test_hero_mou_gong_zhi.py",
    # huangfusong 票 01：始计篇-严包·皇甫嵩（新包 → 新测试文件）。
    "hero.huangfusong.taoluan": "test_hero_yan.py",
    "hero.huangfusong.shiji": "test_hero_yan.py",
    "hero.huangfusong.zhengjun": "test_hero_yan.py",
    # zhujun 票 01：朱儁三技（同一份族级单测文件）。
    "hero.zhujun.yanjie": "test_hero_yan.py",
    "hero.zhujun.jujiang": "test_hero_yan.py",
    "hero.zhujun.houfeng": "test_hero_yan.py",
    # shiji-yan-shenjiangwei 票 01：神姜维四技（星魂 / 天涛 / 神霈 / ☆回天）同住本包测试文件。
    "hero.shen_jiangwei.xinghun": "test_hero_yan.py",
    "hero.shen_jiangwei.tiantao": "test_hero_yan.py",
    "hero.shen_jiangwei.shenpei": "test_hero_yan.py",
    "hero.shen_jiangwei.huitian": "test_hero_yan.py",
    # shiji-yan-jiangqin 票 01：蒋钦两技（尚义 / 俭衣）同住本包测试文件。
    "hero.jiangqin.shangyi": "test_hero_yan.py",
    "hero.jiangqin.jianyi": "test_hero_yan.py",
    # qunying 票 05：群英包·「锋势」祢衡【舌剑】【狂才】（同一份族级单测文件）。
    "hero.qunying_niheng.shejian": "test_hero_qunying.py",
    "hero.qunying_niheng.kuangcai": "test_hero_qunying.py",
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1·凌操【独进】（新包 → 新测试文件）。
    "hero.lingcao.dujin": "test_hero_xiuli.py",
    # 票 03：留赞【奋音】（同一份族级单测文件）。
    "hero.liuzan.fenyin": "test_hero_xiuli.py",
    "hero.caochun.shanjia": "test_hero_xiuli.py",
    "hero.jie_wolong_zhugeliang_mobile.bazhen": "test_hero_huo.py",
    "hero.jie_wolong_zhugeliang_mobile.huoji": "test_hero_huo.py",
    "hero.jie_wolong_zhugeliang_mobile.kanpo": "test_hero_huo.py",
    # xiuli-qiankun-1 票 02：孙茹两条（同一份族级单测文件）。
    "hero.sunru.yingjian": "test_hero_xiuli.py",
    "hero.sunru.shixin": "test_hero_xiuli.py",
    # bingshi-shi-zhonghui 票 12：兵势篇-势包·势钟会四条（同一份族级单测文件）。
    "hero.shi_zhonghui.sizi": "test_hero_bingshi_shi.py",
    "hero.shi_zhonghui.xiezhi": "test_hero_bingshi_shi.py",
    "hero.shi_zhonghui.yunan": "test_hero_bingshi_shi.py",
    "hero.shi_zhonghui.kechang": "test_hero_bingshi_shi.py",
    # bingshi-shi-lusu 票 03：势鲁肃【好施】/【缔盟】。
    "hero.shi_lusu.haoshi": "test_hero_bingshi_lusu.py",
    "hero.shi_lusu.dimeng": "test_hero_bingshi_lusu.py",
    # bingshi-jie：势赵云 / 势陆郁生（势桓阶 2026-12-23 进包时一并补齐本包在 SKILL_FILES
    # 的登记缺口；此前本包不在下方 `skills` 表集里，三条武将该测试没有覆盖到）。
    "hero.shi_zhaoyun.wuyi": "test_hero_bingshi_jie.py",
    "hero.shi_zhaoyun.cuifeng": "test_hero_bingshi_jie.py",
    "hero.shi_lu_yusheng.runwei": "test_hero_bingshi_jie.py",
    "hero.shi_lu_yusheng.shuanghuai": "test_hero_bingshi_jie.py",
    "hero.shi_huanjie.gongmou": "test_hero_bingshi_jie.py",
    "hero.shi_huanjie.zhengshuo": "test_hero_bingshi_jie.py",
    "hero.shi_huanjie.qice": "test_hero_bingshi_jie.py",
    # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾三条（同一份族级单测文件）。
    "hero.shi_dengai.tuntian": "test_hero_bingshi_qi.py",
    "hero.shi_dengai.zaoxian": "test_hero_bingshi_qi.py",
    "hero.shi_dengai.jixi": "test_hero_bingshi_qi.py",
    # xing-ganning 票 03：将星独具武将组2·星甘宁【锦帆】【射却】（新包 → 新测试文件）。
    "hero.xing_ganning.jinfan": "test_hero_jiangxing.py",
    "hero.xing_ganning.sheque": "test_hero_jiangxing.py",
    # mou-gongsunzan 票 01：谋攻篇-能包的五条技能一次补齐（本包 2026-12-08 才接进这张表；
    # 首张牌谋诸葛瑾的三条此前一直缺登记，见上面表集里的注）。
    "hero.mou_zhugejin.huanshi": "test_hero_mou_gong_neng.py",
    "hero.mou_zhugejin.hongyuan": "test_hero_mou_gong_neng.py",
    "hero.mou_zhugejin.mingzhe": "test_hero_mou_gong_neng.py",
    "hero.mou_gongsunzan.yicong": "test_hero_mou_gong_neng.py",
    "hero.mou_gongsunzan.qiaomeng": "test_hero_mou_gong_neng.py",
    "hero.mou_zhangliao.tuxi": "test_hero_mou_gong_neng.py",
    "hero.mou_zhangliao.dengfeng": "test_hero_mou_gong_neng.py",
    "hero.mou_guanyu.wusheng": "test_hero_mou_gong_neng.py",
    "hero.mou_guanyu.yijue": "test_hero_mou_gong_neng.py",
    # mou-jiangwei 票 01：谋姜维两条（【挑衅】住 A 族 `active.py`、【志继】住
    # `hero_mou_gong_neng.py`，单测都在同一个文件）。
    "hero.mou_jiangwei.taoxin": "test_hero_mou_gong_neng.py",
    "hero.mou_jiangwei.zhiji": "test_hero_mou_gong_neng.py",
    # mo-caozhi 票 01：魔曹植三条（单测与引擎事实都在同一个文件里）。
    "hero.mo_caozhi.weiqing": "test_hero_mo_caozhi.py",
    "hero.mo_caozhi.shiwei": "test_hero_mo_caozhi.py",
    "hero.mo_caozhi.shuli": "test_hero_mo_caozhi.py",
}
"""启用技能 → **点名它的族级单测文件**（票 14 §1 的机械覆盖表；M6 票 01 加 3 条、
票 02 加 5 条、票 03 加 3 条、票 04 加 4 条界将技能、票 05 加界张飞 2 条、票 06 加界徐庶 /
界吕蒙 6 条、票 07 加界甘宁 / 界貂蝉 4 条、票 08 加界周瑜 / 界夏侯惇 / 界黄月英 6 条、
票 09 加界甄姬 2 条、票 10 加界陆逊 2 条、票 11 加界吕蒙【博图】1 条、
票 14 加界·魏 A 6 条、票 15 加界·魏 B 4 条、票 16 加界·蜀 6 条；
jie-feng-batch 票 01 加界黄忠移动版 1 条）。"""


def test_every_enabled_hero_skill_is_named_by_a_family_test_file():
    """**每条启用技能都至少被一条族级单测点名**（票 14 §1 / 票 12 §要做什么 3 的机械补全）。"""
    skills = {
        hero_skill_id(hero.id, skill.id)
        for table in (
            HEROES,
            JIE_HEROES,
            JIE_MOBILE_HEROES,
            FENG_HEROES,
            FENG_MOBILE_HEROES,
            HUO_MOBILE_HEROES,
            HUO_HEROES,
            JIE_FENG_MOBILE_HEROES,
            MOU_GONG_TONG_HEROES,
            QUNYING_HEROES,
            SHIJI_YAN_HEROES,
            SHIJI_YONG_HEROES,
            MOU_GONG_ZHI_HEROES,
            XIULI_HEROES,
            JIE_HUO_MOBILE_HEROES,
            JIE_LIN_MOBILE_HEROES,
            YIJIANG_2013_HEROES,
            # yijiang-2015-caorui 票 01：一将成名-2015（曹叡：恢拓 / 明鉴 / 兴衰）。
            YIJIANG_2015_HEROES,
            YIJIANG_2012_HEROES,
            JIE_YIJIANG_2012_HEROES,
            # bingshi-shi-zhonghui 票 12：势包·势钟会启用后进默认池（四条技能）。
            BINGSHI_SHI_HEROES,
            # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾（屯田 / 凿险 / 急袭）。
            BINGSHI_QI_HEROES,
            # bingshi-jie：势赵云 / 势陆郁生 / 势桓阶（本包此前漏在这张覆盖表之外，
            # 2026-12-23 与 SKILL_FILES 一起补齐）。
            BINGSHI_JIE_HEROES,
            # xing-ganning 票 03：将星独具武将组2·星甘宁（两条技能）。
            JIANGXING_HEROES,
            # mo-caozhi 票 01：魔势力·魔曹植（维清 / 式微 / 黍离）。
            MO_HEROES,
            # mou-gongsunzan 票 01：谋攻篇-能包（zhugejin-sp-mou 票 02 建的包，当时没接进
            # 这张表 ⇒ 谋诸葛瑾三条也一直缺登记；本票按用户 2026-12-08「顺手做掉」一次补齐）。
            MOU_GONG_NENG_HEROES,
        )
        for hero in table.heroes
        if hero.enabled
        for skill in hero.skills
    }

    assert set(SKILL_FILES) == skills, "覆盖表必须恰等于全部启用武将的技能"

    tests_dir = Path(__file__).resolve().parent
    unnamed = sorted(
        skill_id
        for skill_id, filename in SKILL_FILES.items()
        if skill_id.rsplit(".", 1)[1]
        not in (tests_dir / filename).read_text(encoding="utf-8")
    )

    assert not unnamed, "这些技能登记了测试文件、但短 id 没出现在文件里：" + "；".join(unnamed)


# ---------------------------------------------------------------------------
# ⑤ 钩子条件的**持有者自校**：表驱动机械检查（票 13 §要做什么 4）
#
# 报障两例（【反馈】【流离】）同根因：``Hook.condition`` 在条件求值期读不到持有者
# （``skill_owner`` 要到回调前才写），于是"关于我"的判据退化成"关于任何人"——派发环会给
# **每个存活玩家**的实例求条件，缺这一判据 = 任何人触发。这条检查让**同型的第三例再也
# 进不来**：正表逐条给出"持有者是自己"的合成帧（条件为真），再把持有者换成别人、断言为假；
# 覆盖断言要求 正表 ∪ 豁免表 == ``CATALOG`` 里**全部**带条件的钩子（机械发现，不手抄名单）。
# ---------------------------------------------------------------------------

ME = 1
"""合成帧里的**技能持有者**（"我"）。"""

OTHER = 2
"""合成帧里的**别人**——把 ``MATCH_OWNER_KEY`` 换成它，就得到"持有者在别人身上"。"""

_PROBE_PROCESSING_SLASH = cards_of_type(PACK, "slash")[0]
_PROBE_RED_SLASH = next(
    card_id
    for card_id, card in enumerate(PACK.deck.cards)
    if card.type == "slash" and card.suit in ("heart", "diamond")
)
"""一张**红色【杀】**（shanbao-sunce 票 01：【激昂】的「红色【杀】」正面对照）。"""
_PROBE_CHANNEL_SLASH = cards_of_type(PACK, "slash")[1]
_PROBE_SOURCE_CARD = cards_of_type(PACK, "peach")[0]
_PROBE_DODGE_CARD = cards_of_type(PACK, "dodge")[0]
"""界【护驾】②的正面探针要一张【闪】牌面（"其他魏势力角色使用 / 打出【闪】"那一侧）。"""
_PROBE_SPADES = tuple(
    card_id
    for card_id, card in enumerate(PACK.deck.cards)
    if card.suit == "spade"
)[:2]
"""两张 ♠（E2 之后【龙魂】的正面对照要"来源满足它自己的来源谓词"：同花色两张、
产品 ♠→【无懈可击】）。"""
_PROBE_TRICK_CARD = cards_of_type(PACK, "dismantlement")[0]
"""【集智】的正面探针要一张**非延时类锦囊**牌面（命中"使用者是我 + 牌面合格"那一侧）。

与上面三张同属**合成局面用到的牌 id**（牌堆档位固定，模块级算一次）。"""

_MO_GUANYU_PROBE_SLASH = CardRef(
    card_id=-101,
    type="slash",
    name="杀",
    virtual_sources=(_PROBE_SOURCE_CARD,),
)
"""魔·关羽【武魔】探针：一张由 `_PROBE_SOURCE_CARD` 转出的虚拟【杀】。"""


class _HookFrame:
    """只带 ``data`` 的最小帧：``Hook.condition`` 的输入面就是 ``frame.data``（+ ``host.state``）。

    ``kind``（sp1-sunshangxiang-maliang 票 01 的报障修复）：【应援】的条件还要判"承载帧是不是
    **USE 帧**"（`MoveReason.USE` 由使用与打出共用）⇒ 最小帧也要能带帧类型，缺省 ``None``
    （既有条件不读它）。

    ``origin``（jie-huo-yanliang 票 01）：界【双雄】的两条钩子条件读**帧来历链**
    （"这一帧是不是在某张【决斗】的子树里"）⇒ 最小帧也要能带上一级；配套读口 =
    :meth:`_HookHost.proximate_cause`（与引擎同一走法）。
    """

    def __init__(self, *, kind: Any = None, origin: Any = None, **data: Any) -> None:
        self.kind = kind
        self.origin = origin
        self.data = data


class _HookHost:
    """只带 ``state`` 的最小宿主：条件里唯一用到的宿主面。

    ``outcome_decided``（lin-batch2 票 01）：【行殇】的条件要读**终局位**——那个事实只挂在
    引擎上（`Engine.pending_outcome`），`ACTIVATION_PLANS` 的构造器拿不到，故只能写在
    `condition` 里（票面 Q3 的实现代价）。合成宿主恒报"未判胜"，让正面对照成立。
    """

    def __init__(self, state: GameState) -> None:
        self.state = state

    def outcome_decided(self) -> bool:
        return False

    def proximate_cause(self, frame: Any, kind: Any) -> Any:
        """帧来历链上**最近的同类祖先**（与 :meth:`Engine.proximate_cause` 同一走法）。

        界【双雄】（jie-huo-yanliang 票 01）的钩子条件要判"这一帧是不是在某张【决斗】的
        子树里"⇒ 最小帧也得有一条 ``origin`` 链（``_HookFrame.origin``）。既有条件不读它。
        """
        current = getattr(frame, "origin", None)
        while current is not None:
            if current.kind is kind:
                return current
            current = getattr(current, "origin", None)
        return None

    def draw_phase_count(self) -> int:
        """本阶段计划摸几张——合成宿主按**额定** 2 张报（没有引擎的 ``_turn_data``）。

        只有「少摸」类技能的代价闸读它（诸葛瑾【弘援】）；真玄机里这个值由
        :meth:`~sgs.engine.Engine.draw_phase_count` 回答，探针只做"关于我"的正反对照。
        """
        return 2

    def charge_pool(self, seat: int):
        """蓄力点池（zhugejin-sp-mou 票 02 的弘援 / 明哲条件读它）：转发到技能层的目录查询。"""
        from sgs.skills import charge_capability

        return charge_capability(self.state, seat)


def _congtao_probe_state() -> GameState:
    """【从讨】的正面对照需要两件事：**五座环**（座位 0 在 ME 的攻击范围内、却不在座位 2
    的攻击范围内——这样"持有者换成别人"那一步才会翻假），以及一个非空牌堆（条件要求
    "有牌可观看"）。"""
    slash = cards_of_type(PACK, "slash")[0]
    deck = tuple(
        card_id for card_id in range(len(PACK.deck.cards)) if card_id != slash
    )
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=deck,
    )


_JIE_SHX_DUEL_SOURCE = next(
    card_id
    for card_id, card in enumerate(PACK.deck.cards)
    if card.type == "slash" and card.suit in (Suit.SPADE, Suit.CLUB)
)
"""界【双雄】探针：**决斗的来源实体牌**（黑；探针局面的颜色位记的是红）。"""

_JIE_SHX_PLAYED = next(
    card_id
    for card_id, card in enumerate(PACK.deck.cards)
    if card.type == "slash"
    and card.suit in (Suit.SPADE, Suit.CLUB)
    and card_id != _JIE_SHX_DUEL_SOURCE
)
"""界【双雄】探针：对方在【决斗】里打出的那张【杀】（探针局面里直接放进弃牌堆）。"""

_JIE_SHX_DUEL_CARD = CardRef(
    card_id=-7,
    type="duel",
    name="决斗",
    suit="club",
    rank=1,
    virtual_sources=(_JIE_SHX_DUEL_SOURCE,),
)
"""界【双雄】探针：**转化出来的那张虚拟【决斗】**（单来源 = 那张黑牌，故归属判据成立）。"""

_JIE_SHX_PLAYED_REF = CardRef(
    card_id=_JIE_SHX_PLAYED, type="slash", name="杀", suit="spade", rank=7
)
"""界【双雄】探针：对方打出的【杀】的帧载荷（``PLAY_ON_PLAY`` 的 ``card``）。"""

_JIE_SHX_DUEL_USE = _HookFrame(
    kind=FrameKind.USE,
    card=_JIE_SHX_DUEL_CARD,
    source=ME,
    targets=(OTHER,),
)
"""界【双雄】探针：那次使用的 USE 帧（两条钩子都靠 ``proximate_cause`` 找到它）。"""

_JIE_SHX_DUEL_USE.data["jie_shuangxiong_plays"] = [(_JIE_SHX_PLAYED,)]
"""界【双雄】探针：对方已经打出的那一张【杀】（`PLAY_ON_PLAY` 簿记段的落点）。"""


def _probe_state() -> GameState:
    """合成局面：座位 0 手里有牌（【反馈】的**伤害来源**）、座位 1 **已受伤**（【潜心】的
    "若你已受伤"）、座位 2 本回合造成过伤害（【诛害】）、处理区有一张【杀】（【奸雄】的渠道牌）。

    座位 1（ME）的手牌保持为空 —— 【连营】的正面对照要"移动后手牌为空"。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_PROBE_SOURCE_CARD,)), SeatSpec(hp=3), SeatSpec()],
        processing=(_PROBE_PROCESSING_SLASH,),
    )
    # 【诛害】的判据是座位级"本回合造成过伤害"事实（合成局面直接置位）。
    state.player(OTHER).damage_dealt_this_turn = True
    return state


def _zhengsu_mark_probe_state(effect_id: str, index: int = 1) -> GameState:
    """整肃**标记自身效果**的正面对照局面（zhujun 票 02 §4）：轮到我 ∧ 这一项任务**已成功 /
    已失败**（按 ``index`` 选：0 = 失败即清的簿记段，1 = 奖励段）。

    只留被测的那一枚挂在 ME 上，任务 = **变阵**，授予者分别取两条来源技能；``turn_seat``
    设成 ME ⇒ 两个分支的持有者自校都成立。
    """
    from sgs.skills.zhengsu import (
        HOUFENG,
        ZHENGJUN,
        ZHENGSU_LABELS,
        note_use,
        new_marker,
        succeeded,
    )

    state = _probe_state()
    state.turn_seat = ME
    source = HOUFENG if effect_id == "hero.zhujun.houfeng_mark" else ZHENGJUN
    kind = "zhengjun:bianzhen"
    marker = new_marker(kind, source_seat=ME, source_skill_id=source)
    assert marker.name == ZHENGSU_LABELS[kind]
    state.player(ME).markers = (marker,)
    if index == 1:
        spades = [i for i, card in enumerate(PACK.deck.cards) if card.suit is Suit.SPADE][:2]
        for card_id in spades:
            note_use(state.player(ME), PACK.deck.cards[card_id])
        assert succeeded(state.player(ME).markers[0]), "正面侧：这一项真的成功了"
    else:
        assert not succeeded(state.player(ME).markers[0]), "失败侧：这一项确实没成功"
    return state


def _qunying_probe_state() -> GameState:
    """群英包·「锋势」陆逊【连营】的正面探针局面（qunying 票 01）。

    ME 是「锋势」陆逊，且**手牌 / 体力 / 装备区 / 判定区四者都 = 2**（三条 ``MOVE_AFTER``
    条件同时成立）；两个「下一张牌」待生效位已置、使用序号已越过置位那一刻（兑现钩子也
    成立）。三组判据读的是**移动之后**的状态，故合成帧只需把移动载荷指向"我的手牌离开"。
    """
    hand = tuple(cards_of_type(PACK, "dodge")[:2])
    weapon = cards_of_type(PACK, "qinggang_sword")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    judge = (
        cards_of_type(PACK, "indulgence")[0],
        cards_of_type(PACK, "lightning")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(),
            SeatSpec(
                hero="qunying_luxun",
                hp=2,
                hp_max=4,
                hand=hand,
                equip=(weapon, armor),
                judge=judge,
            ),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand, weapon, armor, *judge),
    )
    player = state.player(ME)
    player.lianying_unlimited_after = 0
    player.lianying_chain_after = 0
    player.used_or_played_ever = 1
    return state


def _niheng_probe_state() -> GameState:
    """群英包·「锋势」祢衡【舌剑】的正面探针局面（qunying 票 05）。

    两条带条件的强制钩子（``USE_AFTER_BECOME_TARGET`` 打「无视防具」标签 /
    ``RESOLVE_AFTER_END`` 清标记）读同一个条件："本次使用的 source 是持有者 ∧ 本次的牌 id
    == 座位标记里的那一张"。探针帧把 ``source`` 与 ``card`` 指向 ME，这里只把**座位标记**
    写成同一张牌；持有者换成别人后两半同时翻假。
    """
    state = _probe_state()
    state.player(ME).shejian_slash_card = int(_PROBE_PROCESSING_SLASH)
    return state


def _mou_gong_tong_probe_state() -> GameState:
    """谋刘赪【掠影】【莺舞】的正面探针局面（mou-gong-tong 票 01）。

    - **我**（座位 ME）是谋刘赪 ⇒ 两条技能实例都在（「拥有技能『掠影』」那一半成立）；
    - **我的**出牌阶段 ⇒ ② 的阶段闸门成立；
    - 我身上有 **2 个「椎」** ⇒ ① 的"不小于 2"成立。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="mou_liucheng"), SeatSpec()],
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    state.player(ME).markers = (
        Marker(
            name="椎",
            source_seat=ME,
            source_skill_id="hero.mou_liucheng.lveying",
            count=2,
        ),
    )
    return state


def _pojun_probe_state() -> GameState:
    """【破军】两条带条件钩子的正面对照局面（yijiang-2011-xusheng-chunhua 票 01）。

    - 本体（``USE_AFTER_DESIGNATE_TARGET``）：**我的出牌阶段**（``phase = PLAY`` ∧
      ``turn_seat = ME``）+ 帧上带一张【杀】+ 目标座位 0 有牌 ⇒ 成立；持有者换成座位 2 后
      ``turn_seat`` / ``source`` 都对不上 ⇒ 假；
    - 归还段（``TURN_END``）：**我**武将牌上有这条技能的待还牌 ⇒ 成立；换成座位 2 后他的区
      是空的 ⇒ 假。帧里显式带 ``running_skill``（真派发时由派发环写）。
    """
    from sgs.skills.catalog import hero_card_zone_key
    from sgs.state import HeroCardZone

    pojun = "hero.xusheng_mobile.pojun"
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_PROBE_SOURCE_CARD,)), SeatSpec(), SeatSpec()],
        processing=(_PROBE_PROCESSING_SLASH,),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    for skill_id in (pojun, "hero.jie_xusheng_mobile.pojun"):
        zone = hero_card_zone_key(ME, skill_id)
        state.player(ME).hero_cards[zone] = HeroCardZone(
            skill_id=skill_id, owner=ME, cards=[_PROBE_PROCESSING_SLASH]
        )
    return state


def _wuyi_probe_state() -> GameState:
    """【武翊】④ 的正面对照：四个牌名都解锁（X = 4）∧ 手牌数不是 4。

    ④ 的条件读两条座位事实（``wuyi_names`` 的长度、手牌数），基础局面两者都不满足 ⇒
    这里把四个牌名补进**每个座位**（持有者换成座位 2 后仍然解锁 ⇒ 负断言的"假"只能来自
    "这次移动不关我"，不是"没解锁"这种假绿）。
    """
    state = _probe_state()
    for player in state.players:
        player.wuyi_names = ("slash", "dodge", "peach", "wine")
    return state


def _sidi_probe_state() -> GameState:
    """【司敌】的正面对照：**座位 0 是当前回合角色**（= 别人的出牌阶段）。

    - ①（``USE_ON_USE``）：帧的 ``source`` = ME（自己用【闪】）⇒ 成立；持有者换成座位 2 后
      ``source != 2`` 且 ``turn_seat(0) != 2`` ⇒ 假；
    - ②（``PHASE_PLAY_START``）：``turn_seat = 0`` ≠ 持有者、帧 ``source = 0``、ME 的「司敌」区
      有牌 ⇒ 成立；换成座位 2 后他的区是空的 ⇒ 假。
    """
    from sgs.skills.catalog import hero_card_zone_key

    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    key = hero_card_zone_key(ME, "hero.caozhen_mobile.sidi")
    state.player(ME).hero_cards[key] = HeroCardZone(
        skill_id="hero.caozhen_mobile.sidi", owner=ME, cards=[dodge]
    )
    return state


def _jie_benxi_probe_state() -> GameState:
    """界吴懿【奔袭】的正面对照：座位 1（ME）**手里有一张牌**可弃。

    ① 的条件只读两件事：这一问是不是"我的出牌阶段开始"、我有没有可弃的牌
    （手牌 ∪ 装备区非空）——`_probe_state()` 里 ME 的手牌恒为空 ⇒ 这里补一张。
    """
    state = _probe_state()
    state.player(ME).hand.append(_PROBE_TRICK_CARD)
    return state


def _jie_sidi_probe_state() -> GameState:
    """界曹真【司敌】的正面对照：座位 1（ME）已经预测了**座位 0**。

    ② 的条件读"这张牌的使用者在我（持有者）的预测表里"，故合成局面必须真有一条预测
    （正向）；持有者换成座位 2 时它的预测表是空的 ⇒ 负断言成立。
    """
    state = _probe_state()
    state.player(ME).sidi_marks = {0: OTHER}
    return state


def _own_turn_probe_state() -> GameState:
    """sp5-pangtong-liuqi：展骥 / 问计 / 屯江 的正面对照都要求"**这是我的回合**的某个阶段"。

    座位 0 手里有牌（问计的"交得出来"对象）、座位 2 也有牌；``turn_seat = ME`` ⇒ 把持有者
    换成座位 2 后三条判据全部翻假（展骥的落点不是他、问计/屯江的回合不是他）。
    【问计】的第二个钩子还要"这次使用的牌名在禁令集合里"——直接把 ``wenji_names`` 置成
    这张【杀】的牌型（其余两条技能不读它）。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hp=3),
            SeatSpec(hand=(_PROBE_PROCESSING_SLASH,)),
        ],
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    state.player(ME).wenji_names = ("slash",)
    return state


def _benxi_probe_state() -> GameState:
    """【奔袭】② 的正面对照：**我的回合**、对每个其他存活座位的距离都是 1。

    三座环里 ME（座位 1）到座位 0 / 2 的座位距离都是 1；``turn_seat = ME`` 是条件的第二半
    （把持有者换成座位 2 后，「我的回合」与 ``source`` 两半同时翻假）。
    """
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(), SeatSpec()],
        turn_seat=ME,
        phase=Phase.PLAY,
    )


def _bengkuai_probe_state() -> GameState:
    """【崩坏】的正面对照：**别人比我低**（ME 3 体力、座位 2 是 2 体力）。

    "不是全场体力值最低"的反向判据 = **存在**其他存活角色 `hp < 我`；默认探针局面里
    ME 3 / 其余 4 全 ⇒ 我反而是最低，条件为假，故另给一个"有人严格更低"的局面。
    """
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hp=3),
            SeatSpec(hp=2),
        ],
    )


def _bingyi_probe_state() -> GameState:
    """【秉壹】的正面对照需要"我手上有牌"（0 张手牌不给入口 ⇒ 条件为假）。

    默认探针局面里 ME（座位 1）的手牌**故意为空**（【连营】要"移动后手牌为空"），
    故另给一份：ME 两张手牌（【秉壹】的"展示所有手牌"要真的有牌可亮）。
    """
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hand=tuple(cards_of_type(PACK, "dodge")[:2])),
            SeatSpec(),
        ],
    )


def _baonue_probe_state() -> GameState:
    """【暴虐】的正面对照：伤害来源（座位 0）与 ME 同为**群**势力，座位 2 是魏。

    持有者换成座位 2（OTHER）后 `same_kingdom(帧来源, 持有者)` 翻假 ⇒ 负断言成立。
    """
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(kingdom=Kingdom.QUN),
            SeatSpec(kingdom=Kingdom.QUN),
            SeatSpec(kingdom=Kingdom.WEI),
        ],
    )


def _qinxue_probe_state() -> GameState:
    """【勤学】的正面对照需要"手牌数减体力值 ≥ 2"：ME 体力 1、三张手牌 ⇒ 2。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hp=1, hand=tuple(cards_of_type(PACK, "dodge")[:3])),
            SeatSpec(),
        ],
        processing=(_PROBE_PROCESSING_SLASH,),
    )


def _qianxun_probe_state() -> GameState:
    """【谦逊】的正面对照需要"手里有牌"：ME 拿一张手牌（其余条件由合成帧给）。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hp=3, hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(),
        ],
        processing=(_PROBE_PROCESSING_SLASH,),
    )


def _shen_zhugeliang_probe_state() -> GameState:
    """神诸葛亮的正面对照：ME 有手牌，且武将牌上有一个**非空的「星」区**（区按实例键建）。

    【七星】② 的条件要"有星也有手牌"；【狂风】/【大雾】的条件只要"这一步是问我的"。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hp=3, hand=(_PROBE_SOURCE_CARD,)), SeatSpec()],
    )
    from sgs.skills.catalog import hero_card_zone_key

    star_cards = list(cards_of_type(PACK, "peach")[1:3])
    key = hero_card_zone_key(ME, "hero.shen_zhugeliang.qixing")
    state.player(ME).hero_cards[key] = HeroCardZone(skill_id="hero.shen_zhugeliang.qixing", owner=ME, cards=star_cards)
    return state


def _changyi_probe_state() -> GameState:
    """【倡义】的正面对照：**双方都有手牌**，且"这一次的回合角色"是座位 2。

    ``PHASE_PLAY_END`` 那条钩子的条件要"回合角色 ≠ 持有者"，故帧的 ``source`` = 座位 2：
    持有者是 ME 时条件成立；把持有者换成座位 2 就变成"自己回合的出牌阶段结束时"⇒ 假。
    """
    hand = tuple(cards_of_type(PACK, "dodge")[:2])
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(hand[0],)), SeatSpec(hand=(hand[1],))],
    )


def _congjian_probe_state() -> GameState:
    """【从谏】的正面对照：ME 手里有牌（"付得起"这一半），另有两名存活角色当"其他目标"。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hand=(_PROBE_TRICK_CARD,)),
            SeatSpec(),
        ],
        processing=(_PROBE_PROCESSING_SLASH,),
    )


def _zhengku_probe_state() -> GameState:
    """【镇骨】的正面对照：座位 1（ME）身上有一枚**来源是 ME** 的「镇骨」欠账。

    结算钩子的条件读的是标记记账（"这笔欠账是不是来源是我的"）——持有者换成座位 2 之后，
    场上没有任何"来源是座位 2"的欠账 ⇒ 条件必须翻假。
    """
    state = _probe_state()
    state.player(ME).markers = (
        Marker(
            name="镇骨",
            source_seat=ME,
            source_skill_id="hero.haozhao.zhengku",
            count=2,
        ),
    )
    return state


def _hujia_probe_state() -> GameState:
    """界【护驾】②的正面对照：ME（座位 1）与【闪】的使用者（座位 0）都是**魏**势力。

    座位 2 没有势力 ⇒ ``three`` 的负面对照里"持有者换成别人"必然不同势力，条件恒假
    （这正是"关于我"的判据：把持有者挪走，②就不该成立）。
    """
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(kingdom=Kingdom.WEI),
            SeatSpec(hp=3, kingdom=Kingdom.WEI),
            SeatSpec(),
        ],
    )


def _jiuyuan_probe_state() -> GameState:
    """界【救援】的正面对照：ME（座位 1）是**主公**，正在回复的吴势力角色是座位 0。

    ME 与座位 0 同属吴；座位 0 在自己的回合（``turn_seat = 0``）且体力 3 ≥ ME 的 2。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, kingdom=Kingdom.WU),
            SeatSpec(hp=2, kingdom=Kingdom.WU),
            SeatSpec(hp=4),
        ],
        turn_seat=0,
    )
    return state


def _zhaxiang_probe_state() -> GameState:
    """界【诈降】的正面对照：ME 的"本阶段"效果已生效、渠道牌是**红色**【杀】。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(_PROBE_SOURCE_CARD,)), SeatSpec(hp=3), SeatSpec()],
        processing=(_PROBE_PROCESSING_SLASH,),
    )
    state.player(ME).zhaxiang_active = True
    return state


def _liegong_probe_state() -> GameState:
    """【烈弓】的正面对照：ME（座位 1，体力 3）在自己的**出牌阶段**，目标座位 0 只有 1 张手牌。

    1 ≥ 3 不成立、1 ≤ 攻击范围 1 成立 ⇒ 条件为真；把持有者换成别人后 ``source != owner``，
    条件必须为假（"关于我"的判据）。
    """
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
            SeatSpec(hp=3),
            SeatSpec(),
        ],
        turn_seat=ME,
        phase=Phase.PLAY,
    )


def _jijiang_probe_state() -> GameState:
    """界【激将】②的正面对照：ME（座位 1）与【杀】的打出者（座位 0）都是**蜀**势力。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(kingdom=Kingdom.SHU),
            SeatSpec(hp=3, kingdom=Kingdom.SHU),
            SeatSpec(),
        ],
    )


def _dingluan_probe_state() -> GameState:
    """【定乱】的正面对照：持有者（ME）的**武将牌上真有**这条技能，且场上有可展示的牌。

    票 07 起【定乱】非共享 ⇒ 条件自校"``MATCH_OWNER_KEY`` 是定乱实例的持有者"；ROUND_START
    帧不带"这一次问谁"这个事实，故正 / 反两侧只由检查改写 ``MATCH_OWNER_KEY`` 来翻。
    """
    state = _probe_state()
    state.player(ME).hero = "feng_yujin"
    return state


def _haoshi_probe_state() -> GameState:
    """【好施】的正面对照：条件 = **我的**摸牌阶段（阶段体帧的 ``source`` 是我）。默认探针
    局面没有回合角色（``turn_seat = None``），故另给一份"座位 1 = ME 是当前回合角色"的局面。"""
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hp=3), SeatSpec()],
        turn_seat=ME,
        phase=Phase.DRAW,
    )


def _jianying_probe_state() -> GameState:
    """【渐营】的正面对照：【渐营】的条件读**座位事实**（本阶段上一张使用的牌），故合成
    局面必须①是 **ME 自己的出牌阶段**、②``play_phase_previous_card`` 已落一张与帧载荷
    同花色的牌（默认探针局面两者都不成立）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hp=3), SeatSpec()],
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    state.player(ME).play_phase_previous_card = state.card(_PROBE_CHANNEL_SLASH)
    return state


def _zishu_probe_state() -> GameState:
    """【自书】的正面对照局面（sp1-sunshangxiang-maliang 票 01）。

    三件都要：① **回合角色不是我**（座位 0；① 的"其他角色的回合"半边）；
    ② **我手里有一张带「自书」标记的牌**（`TURN_END` 弃置 / `TURN_START` 清扫的正面对照）；
    ③ 座位 0 存活（`TURN_END` 的"回合角色存活"守卫）。
    """
    from sgs.data import CardTagType
    from sgs.state import CardTag

    hand = cards_of_type(PACK, "peach")[:1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=hand), SeatSpec()],
        turn_seat=0,
    )
    state.card_tags[hand[0]] = (
        CardTag(
            tag_type=CardTagType.ZISHU,
            owner=ME,
            skill_id="hero.maliang.zishu",
        ),
    )
    return state


def _sunshangxiang_sp_probe_state() -> GameState:
    """SP孙尚香的正面对照局面（sp1-sunshangxiang-maliang 票 02）。

    【返乡】：**我的**准备阶段（`turn_seat = ME`）+ 座位 0 已受伤 + 我对他用过良助②
    （`skill_state` 的位段，读法是 :func:`sgs.skills.hero_sp1.liangzhu_used_on`）。
    ☆【枭姬】与标准版同一份移动载荷，不需要额外状态。
    """
    hand = cards_of_type(PACK, "peach")[:1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2),
            SeatSpec(hero="sunshangxiang_sp", hand=hand),
            SeatSpec(),
        ],
        turn_seat=ME,
        phase=Phase.PREPARE,
    )
    from sgs.skills.catalog import instance_key, resolve_instances
    from sgs.skills.hero_sp1 import LIANGZHU, _LIANGZHU_SHIFT

    for instance in resolve_instances(state):
        if instance.owner == ME and instance.skill_id == LIANGZHU:
            state.skill_state[instance_key(instance)] = 1 << (_LIANGZHU_SHIFT + 0)
    return state


def _yingyuan_probe_state() -> GameState:
    """【应援】的正面对照局面：**我的回合** + 场上有其他存活角色 + 该牌名还没发动过。"""
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(), SeatSpec()],
        turn_seat=ME,
        phase=Phase.PLAY,
    )


def _zhugejin_hongyuan_probe_state() -> GameState:
    """【弘援】的正面对照：**我的摸牌阶段** + 至少一名其他存活角色（摸牌数由合成宿主报 2）。"""
    state = _probe_state()
    state.turn_seat = ME
    state.phase = Phase.DRAW
    return state


def _zhugejin_mingzhe_probe_state() -> GameState:
    """【明哲】的正面对照：**回合外**（当前回合角色 = 座位 0）+ ME（座位 1）手里一张红牌。"""
    red = next(card for card in _probe_state().cards if card.color is Color.RED)
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(red.card_id,)), SeatSpec()],
    )


def _mou_zhugejin_probe_state() -> GameState:
    """谋诸葛瑾（季 02）的正面对照：ME（座位 1）持有三条技能、蓄力点 1 点、回合外。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="mou_zhugejin"), SeatSpec()],
        turn_seat=0,
    )
    state.player(ME).charge_points = 1
    return state


def _danqi_probe_state() -> GameState:
    """【单骑】的正面对照：ME（座位 1）手里**至少一张有色手牌**、目标（座位 0）合法。"""
    black = next(card.card_id for card in _probe_state().cards if card.color is Color.BLACK)
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(black,)), SeatSpec()],
    )


def _yiyun_probe_state() -> GameState:
    """【义云】的正面对照：ME（座位 1）持有义云（锁定技实例在解析里）。"""
    return build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="feng_guanyu"), SeatSpec()],
    )


def _xinhan_probe_state() -> GameState:
    """【心汉】的正面对照：ME 持有心汉，且累计计数已达 6（觉醒条件成立）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="feng_guanyu"), SeatSpec()],
    )
    state.player(ME).xinhan_damage_points = 6
    return state


def _probe_state_for(skill_id: str, index: int = 0) -> GameState:
    """逐技能的正面对照局面（默认同一份；条件里有额外状态前提的单独给）。

    ``index`` = 这是本技能第几条带条件钩子的探针：极少数技能的两条钩子要求的**体力一侧**
    相反（【义从】降侧落在 ≤2、升侧落在 >2），同一个局面不可能让两条都成立。
    """
    if skill_id == "hero.mo_guanyu.xianwei":
        from sgs.skills.hero_mo_guanyu import XIONG_MARK, XIONG_SOURCE

        state = _probe_state()
        state.player(ME).markers = (
            Marker(
                name=XIONG_MARK,
                source_seat=ME,
                source_skill_id=XIONG_SOURCE,
                count=1,
            ),
        )
        return state
    if skill_id == "hero.mo_guanyu.wumo":
        from sgs.skills.hero_mo_guanyu import WUMO, XIONG_MARK, XIONG_SOURCE

        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(),
                SeatSpec(hero="mo_guanyu", hand=(_PROBE_SOURCE_CARD,)),
                SeatSpec(),
            ],
            deck=deck_excluding(PACK, _PROBE_SOURCE_CARD),
            turn_seat=ME,
        )
        state.player(ME).skill_levels[WUMO] = 4
        state.player(ME).markers = (
            Marker(
                name=XIONG_MARK,
                source_seat=ME,
                source_skill_id=XIONG_SOURCE,
                count=1,
            ),
        )
        return state
    if skill_id == "hero.mo_guanyu.zhelie":
        # mo-realm 票 02：鸷烈境的判据是**引擎魔境槽**（旧标记已删）⇒ 探针把 ME 摆进鸷烈境。
        from sgs.skills.hero_mo_guanyu import MO_ZHELIE

        state = _probe_state()
        state.player(ME).realm_id = MO_ZHELIE
        state.player(ME).realm_order = 1
        return state
    if skill_id == "hero.mo_caozhi.yousijing":
        # mo-realm 票 02：幽思境的回合末收益是 REALM 效果的一条强制钩子；条件是"此刻真有
        # 牌可取"（空批静默）⇒ 探针把 ME 摆进幽思境，并在弃牌堆放一张**非因使用入弃**的
        # 普通锦囊（`turn_discard_log` 写 cause）。
        from sgs.data import Category, card_category
        from sgs.skills.hero_mo_caozhi import MO_YOUSIJING

        state = _probe_state()
        state.player(ME).realm_id = MO_YOUSIJING
        state.player(ME).realm_order = 1
        trick = next(
            card_id
            for card_id, card in enumerate(state.cards)
            if card_category(PACK.pack_id, card.type) is Category.TRICK
        )
        state.discard = [trick]
        state.note_discard_cause((trick,), "other")
        return state
    if skill_id == "hero.caiwenji_sp.moshi":
        # sp3-caiwenji 票 01：正面对照要 ME 真持有 SP蔡文姬（记录位段写进实例）、手里有牌、
        # 本回合出牌阶段记录到【杀】、且这一问来自自己的结束阶段（source = ME）。
        from sgs.skills import hero_sp3

        used = {_PROBE_SOURCE_CARD, _PROBE_PROCESSING_SLASH}
        hand_card = next(
            card_id for card_id in cards_of_type(PACK, "dodge") if card_id not in used
        )
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
                SeatSpec(hero="caiwenji_sp", hand=(hand_card,)),
                SeatSpec(),
            ],
            processing=(_PROBE_PROCESSING_SLASH,),
            turn_seat=ME,
        )
        hero_sp3._write(
            state,
            ME,
            hero_sp3.MOSHI,
            set_mask=hero_sp3._set_slot(0, 0, hero_sp3._MOSHI_TYPE_INDEX["slash"]),
        )
        return state
    if skill_id == "hero.jie_yanliang_wenchou_mobile.shuangxiong":
        # jie-huo-yanliang 票 01：颜色住**实例位段**（实例必须真挂在 ME 上才写得进去），
        # "对方打出的那张【杀】"要还在弃牌堆（`DAMAGE_AFTER_TAKE` 的候选判据读它）。
        from sgs.skills.phase_body import _jie_shuangxiong_set_color

        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec(hero="jie_yanliang_wenchou_mobile"), SeatSpec()],
            discard=(_JIE_SHX_PLAYED,),
            turn_seat=ME,
        )
        _jie_shuangxiong_set_color(state, ME, Color.RED)
        return state
    if skill_id in (
        "hero.caozhi_mobile.jiushi",
        "hero.jie_caozhi_mobile.jiushi",
        "hero.jie_caozhi_mobile.chengzhang",
    ):
        # yijiang-2011-caozhi 票 01 / 02：【酒诗】② 的正面对照要"我**背面朝上**"；
        # 界【酒诗】的「当你翻面时」监听要"已升到 2 级"（`skill_level` 只读字典，缺实例也答
        # 得出 2）。【成章】的同一条分支不再需要别的：它的条件只读计数 + 觉醒位。
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec(), SeatSpec()],
            turn_seat=ME,
        )
        state.player(ME).flipped = True
        state.player(ME).skill_levels["hero.jie_caozhi_mobile.jiushi"] = 2
        state.player(ME).caozhi_damage_points = 7
        return state
    if skill_id in ("hero.mou_guanyu.wusheng", "hero.mou_guanyu.yijue"):
        # mou-gong-neng-zhangliao-guanyu 票 04：两条的正面对照都要"我在自己的回合里"；
        # 【义绝】的两条钩子还要**技能实例真的挂在 ME 上**（"本局已触发" / "本回合取消"
        # 两枚座位掩码读 `skill_state`，没有实例时掩码写不进去），故合成局面直接让 ME 持有
        # 谋关羽；【武圣】② 另要"已经选定了一个人"（座位字段），【义绝】的取消钩子还要
        # 本回合的取消位已落（`index == 1` 那条钩子）。
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
                SeatSpec(hero="mou_guanyu"),
                SeatSpec(),
            ],
            processing=(_PROBE_PROCESSING_SLASH,),
            turn_seat=ME,
        )
        if skill_id == "hero.mou_guanyu.wusheng":
            state.player(ME).mou_wusheng_target = 0
        elif index == 1:
            from sgs.skills.hero_mou_gong_neng import _yijue_mark_cancel

            _yijue_mark_cancel(state, ME, 0)
        return state

    if skill_id in ("hero.dengai.zaoxian", "hero.jie_dengai.zaoxian"):
        # shan-dengai 票 01：【凿险】的正面对照 = 「田」≥ 3。田是真区域，直接摆三个区条目。
        # jie-shan-batch 票 02：界邓艾读界版自己的田区（`owner:hero.jie_dengai.tuntian`）。
        from sgs.state import HeroCardZone

        is_jie = skill_id == "hero.jie_dengai.zaoxian"
        hero = "jie_dengai" if is_jie else "dengai"
        tuntian = "hero.jie_dengai.tuntian" if is_jie else "hero.dengai.tuntian"
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec(hero=hero), SeatSpec()],
            deck=deck_excluding(PACK),
            turn_seat=ME,
        )
        fields = cards_of_type(PACK, "peach")[:3]
        state.player(ME).hero_cards[f"1:{tuntian}"] = HeroCardZone(
            skill_id=tuntian, owner=ME, cards=list(fields)
        )
        return state

    if skill_id == "hero.quyi.jiaozi":
        # sp6-quyi 票 01：【骄恣】的正面对照要"我的手牌数为全场唯一最多"——默认局面里
        # ME 手牌为空、座位 0 有一张（并列不是唯一最多）⇒ 单独给一份"我比谁都多"的局面。
        return build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec(hand=(_PROBE_SOURCE_CARD,)), SeatSpec()],
        )

    if skill_id == "hero.lu_zhi.qingzhong":
        # sp8-luzhi 票 01：【清忠】第 2 条钩子（阶段末交换）还要"本阶段已发动"位——没有实例
        # 写不进去 ⇒ 合成局面让 ME 持有鲁芝，`index == 1` 时先落那一位（bit 202）。
        from sgs.skills.hero_sp8 import _mark_qingzhong_pending

        state = _probe_state()
        state.player(ME).hero = "lu_zhi"
        if index == 1:
            _mark_qingzhong_pending(state, ME, pending=True)
        return state

    if skill_id == "hero.wangyuanji.shangjian":
        # sp12-wangyuanji 票 01：【尚俭】的条件读"本回合已失去的牌数"（per-instance 位段），
        # 没有实例时写不进去 ⇒ 合成局面让 ME 持有王元姬，并先记 2 张（体力 3 ⇒ 成立）。
        from sgs.skills.hero_sp12 import SHANGJIAN, _SHANGJIAN_LOST_SHIFT, _write

        state = _probe_state()
        state.player(ME).hero = "wangyuanji"
        _write(state, ME, SHANGJIAN, set_mask=2 << _SHANGJIAN_LOST_SHIFT)
        return state

    if skill_id == "hero.zhangyi.zhiyi":
        # sp10-zhangyi 票 01：【执义】的条件读"本回合用过 / 打出过的基本牌名"（per-instance
        # 位段），没有实例时写不进去 ⇒ 合成局面让 ME 持有张翼，并先记一张【杀】（位 0）。
        from sgs.skills.hero_sp10 import ZHIYI, _ZHIYI_BASIC_SHIFT, _write

        state = _probe_state()
        state.player(ME).hero = "zhangyi"
        _write(state, ME, ZHIYI, set_mask=1 << _ZHIYI_BASIC_SHIFT)
        return state

    if skill_id == "hero.zhaotong_zhaoguang.yizan":
        # sp12-zhaotong-zhaoguang 票 01：【翊赞】的计数条件要"这张虚拟牌归属翊赞"——
        # 归属读 `conversion_skill_ids`，不是只看实例 ⇒ ME 必须真的持有赵统赵广，且来源牌
        # 要满足它的来源谓词（两张、≥1 张基本牌）。合成局面把两张放进**处理区**
        # （`source_available` 把使用中的来源算在内），帧里的虚拟牌直接用这两个 id。
        state = _probe_state()
        state.player(ME).hero = "zhaotong_zhaoguang"
        state.processing = [_PROBE_PROCESSING_SLASH, _PROBE_SOURCE_CARD]
        return state

    if skill_id == "hero.zhaotong_zhaoguang.longyuan":
        # 同上：【龙渊】的条件读本局【翊赞】发动次数（per-instance 位段，饱和 3）。
        from sgs.skills.hero_sp12 import YIZAN, _YIZAN_COUNT_SHIFT, _write

        state = _probe_state()
        state.player(ME).hero = "zhaotong_zhaoguang"
        _write(state, ME, YIZAN, set_mask=3 << _YIZAN_COUNT_SHIFT)
        return state

    if skill_id in ("hero.shen_zhaoyun.juejing", "hero.shen_zhaoyun.longhun"):
        # shan-shenzhaoyun 票 08a：ME 要真的持有神赵云（【龙魂】的归属判据读
        # `conversion_skill_ids` 的存活实例；【绝境】的濒死条件只要 `hp > 0`）。
        state = _probe_state()
        state.player(ME).hero = "shen_zhaoyun"
        if skill_id == "hero.shen_zhaoyun.longhun":
            # E2（sp12-zhaotong-zhaoguang 票 02）：归属多了来源谓词 ⇒ 探针的两张 ♠
            # 必须"此刻还算它的来源"（放进处理区 = 使用中的来源）。
            state.processing = list(_PROBE_SPADES)
        return state

    if skill_id == "hero.sunce.yinghun":
        # shanbao-sunce 票 01：☆【英魂】的正面对照要 ME **已受伤**（`hp < hp_max`）。
        state = _probe_state()
        state.player(ME).hero = "sunce"
        state.player(ME).hp = 2
        return state

    if skill_id == "hero.jie_sunce.hunzi":
        # shanbao-sunce 票 02：界孙策【魂姿】「体力值小于3」——2 点即满足（不夹下限）。
        state = _probe_state()
        state.player(ME).hero = "jie_sunce"
        state.player(ME).hp = 2
        return state

    if skill_id == "hero.jie_sunce.yinghun":
        state = _probe_state()
        state.player(ME).hero = "jie_sunce"
        state.player(ME).hp = 2
        return state

    if skill_id == "hero.sunce.hunzi":
        # shanbao-sunce 票 01：标孙策【魂姿】的觉醒条件是「体力值为1」；正面对照要让
        # ME 真的持有孙策且体力 1（时机那一半由 ``source = ME`` 的合成帧给）。
        state = _probe_state()
        state.player(ME).hero = "sunce"
        state.player(ME).hp = 1
        return state

    if skill_id in ("hero.mou_zhangliao.tuxi", "hero.mou_zhangliao.dengfeng"):
        # mou-gong-neng-zhangliao-guanyu 票 01：两条技能的条件都要求"**我**是当前回合角色"
        # （【突袭】的「你的回合内」/【登锋】的"自己的准备阶段"读的是帧 source）⇒ 合成局面把
        # 回合交给 ME。
        state = _probe_state()
        state.turn_seat = ME
        return state

    if skill_id == "hero.mou_jiangwei.beifa":
        # mou-jiangwei 票 01：「北伐」的到期清扫 = 当前回合角色是**某枚标记的来源** ⇒ 合成
        # 局面在 ME 身上挂一枚来源 = ME 的北伐，并把回合交给 ME。
        from sgs.skills.hero_mou_gong_neng import BEIFA_EFFECT, BEIFA_MARK

        state = _probe_state()
        state.player(ME).markers = (
            *state.player(ME).markers,
            Marker(
                name=BEIFA_MARK,
                source_seat=ME,
                source_skill_id="hero.mou_jiangwei.zhiji",
                count=1,
                effect=BEIFA_EFFECT,
            ),
        )
        state.turn_seat = ME
        return state

    if skill_id == "hero.mou_jiangwei.zhiji":
        # mou-jiangwei 票 01：【志继】的条件是「本局挑衅累计选过 ≥ 4 人次」⇒ 合成局面直接置位
        # （基准局面的计数是 0）。
        state = _probe_state()
        state.player(ME).taoxin_selected_ever = 4
        return state

    if skill_id in ("hero.mou_gongsunzan.yicong", "hero.mou_gongsunzan.qiaomeng"):
        # mou-gongsunzan 票 01：【义从】的条件要"付得起 1 点蓄力"（合成局面不跑 `_start`，
        # 播种不会发生 ⇒ 直接给 1 点）；【趫猛】的前置"若你拥有技能义从"要那**一个**实例
        # （两张武将技同在 ME 的武将牌上，故一次都给）。
        state = _probe_state()
        state.player(ME).hero = "mou_gongsunzan"
        state.player(ME).charge_points = 1
        return state

    if skill_id == "hero.shi_zhonghui.yunan":
        from sgs.skills.hero_bingshi_shi import _yunan_note_round_death

        # bingshi-shi-zhonghui 票 11：【迂难】的两条钩子。
        # - ① `NEAR_DEATH_ENTER`：时机 = 濒死的 ``damage_source`` 是我（觉醒条件"本轮已有
        #   角色死亡"在合成局面上直接置位）；
        # - ② `DEATH_AFTER` 簿记段：只往**自己**的实例位上记 ⇒ 我必须有这条技能（武将牌）。
        state = _probe_state()
        state.player(ME).hero = "shi_zhonghui"
        if index == 0:
            _yunan_note_round_death(state, ME)
        return state

    if skill_id == "hero.shi_zhonghui.kechang":
        # 票 11：【克昌】2 级「你使用的【杀】不可被响应」的等级读通用读口（缺键 = 1）；
        # 合成局面直接写 2 级（武将牌在非主公身份下没有主公技实例，但等级键是座位事实）。
        state = _probe_state()
        state.player(ME).hero = "shi_zhonghui"
        state.player(ME).skill_levels["hero.shi_zhonghui.kechang"] = 2
        return state

    if skill_id == "hero.jie_zhong_hui.quanji" and index == 0:
        # 同票 02：界【权计】的第一个触发面是「出牌阶段结束时，手牌数 > 体力值」⇒ ME 的手牌
        # 要比体力多（基准局面 ME 的手牌刻意是空的）。
        state = _probe_state()
        player = state.player(ME)
        player.hand = list(cards_of_type(PACK, "dodge")[: player.hp + 1])
        return state

    if skill_id == "hero.jie_zhong_hui.zili":
        # 同票 02：界【自立】的条件读**界**的【权计】区 ⇒ 塞三张。
        from sgs.skills.hero_yijiang_2012 import JIE_ZHONGHUI_QUANJI, quanji_zone_key
        from sgs.state import HeroCardZone

        state = _probe_state()
        key = quanji_zone_key(ME, JIE_ZHONGHUI_QUANJI)
        state.player(ME).hero_cards[key] = HeroCardZone(
            skill_id=JIE_ZHONGHUI_QUANJI,
            owner=ME,
            cards=list(cards_of_type(PACK, "dodge")[:3]),
        )
        return state

    if skill_id == "hero.zhong_hui.zili":
        # yijiang-2012-zhonghui 票 01：【自立】的觉醒条件是「权」的数量 ≥ 3 ⇒ 给 ME 的
        # 【权计】区塞三张（区是状态，构造局面允许直接写）。
        from sgs.skills.hero_yijiang_2012 import ZHONGHUI_QUANJI, quanji_zone_key
        from sgs.state import HeroCardZone

        state = _probe_state()
        key = quanji_zone_key(ME, ZHONGHUI_QUANJI)
        state.player(ME).hero_cards[key] = HeroCardZone(
            skill_id=ZHONGHUI_QUANJI,
            owner=ME,
            cards=list(cards_of_type(PACK, "dodge")[:3]),
        )
        return state

    if skill_id == "hero.manchong.yuce":
        # yijiang-2013-manchong-caochong 票 01：御策的正面要求「我手里有牌可展示」——
        # 基准局面 ME 的手牌是空的（留给【连营】负面对照），这里单独补一张。
        state = _probe_state()
        state.player(ME).hand = [cards_of_type(PACK, "dodge")[0]]
        return state

    if skill_id == "hero.mou_liubei.jijiang":
        # mou-gong-zhi-mouliubei 票 01：两条带条件钩子各一份正面局面。
        from sgs.data import Identity
        from sgs.skills.hero_mou_gong_zhi import jijiang_mou_mark_skip

        state = _probe_state()
        if index == 0:
            # ① 出牌阶段结束时：座位 0 是**其他蜀势力角色**、体力 ≥ ME、攻击范围含 ME
            # ⇒ 目标池非空。
            state.player(0).kingdom = Kingdom.SHU
            state.player(0).hp = 4
            return state
        # ② 回合开始时：ME 就是谋刘备，且欠着一次"跳过出牌阶段"。
        state.player(ME).hero = "mou_liubei"
        state.player(ME).identity = Identity.LORD
        jijiang_mou_mark_skip(state, ME, ME)
        return state
    if skill_id == "hero.mou_liubei.zhangwu":
        # mou-gong-zhi-mouliubei 票 03：② 的正面要求"死者是我的仁德受益者"（① 只要 killer
        # 是我，不依赖记录）。
        from sgs.skills.hero_mou_gong_zhi import zhangwu_record_recipient

        state = _probe_state()
        state.player(ME).hero = "mou_liubei"
        zhangwu_record_recipient(state, ME, OTHER)
        return state
    if skill_id == "hero.mou_zhugejin.hongyuan":
        return _mou_zhugejin_probe_state()
    if skill_id == "hero.mou_zhugejin.mingzhe":
        return _mou_zhugejin_probe_state()
    if skill_id == "hero.zhugejin.hongyuan":
        return _zhugejin_hongyuan_probe_state()
    if skill_id == "hero.zhugejin.mingzhe":
        return _zhugejin_mingzhe_probe_state()
    if skill_id == "hero.jie_gongsunzan.yicong":
        # bug-batch-2026q4 票 07：钩子顺序 = LIFE_DECREASE_AFTER（降侧）/ RECOVER_AFTER（升侧），
        # 正面对照分别用"这一帧刚降到 2"与"这一帧刚回到 3"的一端。
        state = _probe_state()
        state.player(ME).hp = 2 if index == 0 else 3
        return state
    if skill_id == "hero.feng_guanyu.danqi":
        return _danqi_probe_state()
    if skill_id == "hero.feng_guanyu.yiyun":
        return _yiyun_probe_state()
    if skill_id == "hero.feng_guanyu.xinhan":
        return _xinhan_probe_state()
    if skill_id in (
        "hero.xusheng_mobile.pojun",
        "hero.xusheng_mobile.pojun_return",
        # 票 03：界徐盛的两条同形（② 没有条件钩子 ⇒ 不在探针表里）。
        "hero.jie_xusheng_mobile.pojun",
        "hero.jie_xusheng_mobile.pojun_return",
    ):
        return _pojun_probe_state()
    if skill_id == "hero.liuzan.fenyin":
        return _fenyin_probe_state()
    if skill_id == "hero.huangfusong.zhengjun":
        # 整军**只剩**出牌阶段开始的那条条件钩子（结算段已挪到标记自身效果）⇒ 只要"轮到我"。
        state = _probe_state()
        state.turn_seat = ME
        return state
    if skill_id in ("hero.huangfusong.zhengjun_mark", "hero.zhujun.houfeng_mark"):
        # 两条整肃的**标记自身效果**：每条带条件的钩子各一帧。
        # skills-voice 票 02 起整军那一份有**三**条（顺序 = 声明序）：
        #   ``index=0`` = 整军判定公告（条件只要"轮到我 ∧ 这枚标记还在" ⇒ 成功侧即可成立）
        #   ``index=1`` = **失败即清**的簿记段（条件要"这一项已经失败"）
        #   ``index=2`` = 奖励段（条件要"这一项没失败"）
        # 厚俸那一份仍是两条（失败即清 / 奖励段），``index`` 原样对应。
        if skill_id == "hero.huangfusong.zhengjun_mark":
            return _zhengsu_mark_probe_state(skill_id, (0, 0, 1)[index])
        return _zhengsu_mark_probe_state(skill_id, index)
    # ---- skills-voice 票 02：8 条"纯修饰器 + 只公告钩子"的正面对照局面 ----
    if skill_id in ("hero.lvbu.wushuang", "hero.jie_lvbu.wushuang"):
        # 条件 = 这一问的响应张数真的变成两张（**回调自己**回答）⇒ 只要"我用【杀】指定了目标"。
        return _probe_state()
    if skill_id in ("hero.dongzhuo_mobile.roulin", "hero.jie_dongzhuo_mobile.roulin"):
        # 条件 = **另一侧是女性** ⇒ 座位 0（目标）给女性；持有者（ME）仍是座位 1。
        return build_state(
            pack=PACK,
            seats=[SeatSpec(gender=Gender.FEMALE), SeatSpec(), SeatSpec()],
        )
    if skill_id == "hero.panjun.gongqing":
        # 条件 = 挨打的是潘濬（ME）∧ 来源攻击范围 ≠ 3 ∧ 数额真的被改。
        # 默认局面里座位 0 没有武器（攻击范围 1），帧上给 2 点伤害 ⇒ 封顶真的生效。
        return _probe_state()
    if skill_id == "hero.sunquan.jiuyuan":
        # 条件 = **其他同势力**角色对孙权用【桃】⇒ 两边都要有势力（既有局面直接给吴）。
        return _jiuyuan_probe_state()
    if skill_id == "hero.zhangfei.paoxiao":
        # 条件 = 自己使用【杀】族（与界张飞【咆哮】同一条谓词对象）。
        return _probe_state()
    if skill_id in ("hero.zhugeliang.kongcheng", "hero.jie_zhugeliang.kongcheng"):
        # 条件 = 这次移动从**我的手牌区**搬走牌 ∧ 我此刻手牌为空。
        # ``_probe_state()`` 的 ME 手牌为空（既有注释：为【连营】的正面对照而留空）⇒
        # "非空 → 空"的边沿在这一帧上成立。
        return _probe_state()
    if skill_id == "hero.huangfusong.shiji":
        # huangfusong 票 01：势击的触发前提里有"目标手牌非空"（观看的前置条件）⇒ 给目标
        # 一张牌，其余沿用默认局面（ME 手牌为空 ⇒ 不是唯一最大）。
        state = _probe_state()
        state.player(OTHER).hand = [_PROBE_SOURCE_CARD]
        return state
    if skill_id == "hero.shi_zhaoyun.wuyi":
        return _wuyi_probe_state()
    if skill_id == "hero.caozhen_mobile.sidi":
        return _sidi_probe_state()
    if skill_id == "hero.jie_caozhen_mobile.sidi":
        return _jie_sidi_probe_state()
    if skill_id in ("hero.mou_liucheng.lveying", "hero.mou_liucheng.yingwu"):
        return _mou_gong_tong_probe_state()
    if skill_id == "hero.qunying_luxun.lianying":
        return _qunying_probe_state()
    if skill_id == "hero.qunying_niheng.shejian":
        return _niheng_probe_state()
    if skill_id == "hero.jie_wuyi_mobile.benxi":
        return _jie_benxi_probe_state()
    if skill_id == "hero.jie_liubei.jijiang":
        return _jijiang_probe_state()
    if skill_id == "hero.jie_lvmeng.qinxue":
        return _qinxue_probe_state()
    if skill_id == "hero.jie_luxun.qianxun":
        return _qianxun_probe_state()
    if skill_id == "hero.jie_caocao.hujia":
        return _hujia_probe_state()
    if skill_id == "hero.wuyi.benxi":
        return _benxi_probe_state()
    if skill_id == "hero.jie_sunquan.jiuyuan":
        return _jiuyuan_probe_state()
    if skill_id == "hero.tao_liubei.congtao":
        return _congtao_probe_state()
    if skill_id in ("hero.jushou.jianying", "hero.jie_jushou_mobile.jianying"):
        # 界【渐营】的 ① 与 OL 版**逐字同句**、复用同一个条件对象 ⇒ 同一份正面局面。
        return _jianying_probe_state()
    if skill_id in (
        "hero.sunshangxiang_sp.fanxiang",
        "hero.sunshangxiang_sp.xiaoji",
    ):
        return _sunshangxiang_sp_probe_state()
    if skill_id == "hero.maliang.zishu":
        return _zishu_probe_state()
    if skill_id == "hero.maliang.yingyuan":
        return _yingyuan_probe_state()
    if skill_id == "hero.lu_su_mobile.haoshi":
        return _haoshi_probe_state()
    if skill_id == "hero.huangzhong.liegong":
        return _liegong_probe_state()
    if skill_id == "hero.zuoci.huashen":
        # shan-baozuoci 票 04：化身② 的两条条件钩子只自校"自己的回合"（库空由流水线的
        # 空候选兜掉），故正面局面不需要化身牌，只要帧的 ``source`` 是持有者。
        return _probe_state()
    if skill_id == "hero.zuoci.xinsheng":
        # 新生 = 受伤者自校 + "有【化身】"这个牌面前提：正面局面必须先给 ME 一条化身实例。
        state = _probe_state()
        state.player(ME).granted_skills.append("hero.zuoci.huashen")
        return state
    if skill_id == "hero.jie_zuoci.huashen":
        # jie-shan-batch 票 04：与标版同形（条件只自校"自己的回合"）。
        return _probe_state()
    if skill_id == "hero.jie_zuoci.xinsheng":
        # 界版新生认的是**本版**化身（`hero.jie_zuoci.huashen`）。
        state = _probe_state()
        state.player(ME).granted_skills.append("hero.jie_zuoci.huashen")
        return state
    if skill_id == "hero.jie_huangzhong_mobile.liegong":
        # 界烈弓的两条条件钩子：① 触发（"我用【杀】指定了目标"）；② RESOLVE_AFTER_END 清扫
        # （条件读座位上的「本次使用」记账 ⇒ 正面局面里必须先记一笔）。
        state = _probe_state()
        state.player(ME).liegong_bonus = (_PROBE_CHANNEL_SLASH, (0,))
        return state
    if skill_id == "hero.mayunlu.fengpo":
        # 凤魄的两条条件钩子：① 触发（"我用【杀】指定了唯一其他目标"）；② RESOLVE_AFTER_END
        # 清扫（条件读「本次使用」的记账 ⇒ 正面局面里必须先记一笔）。
        state = _probe_state()
        state.player(ME).fengpo_bonus = (_PROBE_CHANNEL_SLASH, 1)
        return state
    if skill_id in (
        "hero.pangtong_sp.zhanji",
        "hero.liuqi.wenji",
        "hero.liuqi.tunjiang",
    ):
        # sp5-pangtong-liuqi：三条都要"这是我的回合 / 我的出牌阶段"，另给一份局面。
        return _own_turn_probe_state()
    if skill_id == "hero.jie_huanggai.zhaxiang":
        return _zhaxiang_probe_state()
    if skill_id == "hero.haozhao.zhengku":
        return _zhengku_probe_state()
    if skill_id == "hero.zhangxiu.congjian":
        return _congjian_probe_state()
    if skill_id in ("hero.dongzhuo_mobile.bengkuai", "hero.jie_dongzhuo_mobile.bengkuai"):
        return _bengkuai_probe_state()
    if skill_id in ("hero.dongzhuo_mobile.baonue", "hero.jie_dongzhuo_mobile.baonue"):
        return _baonue_probe_state()
    if skill_id in ("hero.guyong.bingyi", "hero.jie_guyong_mobile.bingyi"):
        # 两版共用同一个条件对象（票 13）⇒ 同一份正面局面（"我手上有牌"）。
        return _bingyi_probe_state()
    if skill_id == "hero.tao_caocao.changyi":
        return _changyi_probe_state()
    if skill_id.startswith("hero.shen_zhugeliang."):
        return _shen_zhugeliang_probe_state()
    if skill_id == "hero.shen_ganning.jieying":
        # ②「营在我身上」、③「营在回合角色身上」⇒ 两枚标记各就各位（①的"场上无营"
        # 读局面、放在回调里，故不影响本对照）。
        state = _probe_state()
        ying = Marker(
            name="营",
            source_seat=ME,
            source_skill_id="hero.shen_ganning.jieying",
            count=1,
            effect="hero.shen_ganning.jieying_mark",
        )
        state.player(ME).markers = (ying,)
        state.player(0).markers = (ying,)
        return state
    if skill_id == "hero.feng_yujin.dingluan":
        return _dingluan_probe_state()
    if skill_id == "hero.shen_guojia.tianyi":
        # 正面对照：所有存活角色本局都受到过伤害（整局座位事实，框架票 03）。
        state = _probe_state()
        for player in state.players:
            player.damage_taken_ever = True
        return state
    if skill_id == "hero.lukang_mobile.poshi":
        # 正面对照：ME 体力 1（条件「或体力值为1」成立；装备栏不必全封）。
        return build_state(
            pack=PACK,
            seats=[SeatSpec(hand=(_PROBE_SOURCE_CARD,)), SeatSpec(hp=1), SeatSpec()],
            processing=(_PROBE_PROCESSING_SLASH,),
        )
    if skill_id == "hero.chengong.zhichi":
        # bug-batch 2026q5 票 10：第二条钩子（每次取消）要求「智迟已挂上」；第一条
        # （受伤后触发）不看这一位 ⇒ 同一个局面能同时作两条的正面对照。
        state = _probe_state()
        state.player(ME).zhichi_active = True
        return state
    if skill_id == "hero.xing_ganning.jinfan":
        # xing-ganning 票 03：③ 的「我的铃离开」要求同技能同持有者的区**真实存在**
        # （``zone.owner`` 那一维从区对象读）⇒ 给 ME 建一个空区；① 的"自己的弃牌阶段"
        # 只用帧的 ``source``，同一份局面即可。
        from sgs.skills.catalog import hero_card_zone_key
        from sgs.state import HeroCardZone

        state = _probe_state()
        key = hero_card_zone_key(ME, "hero.xing_ganning.jinfan")
        state.player(ME).hero_cards[key] = HeroCardZone(
            skill_id="hero.xing_ganning.jinfan", owner=ME, cards=[]
        )
        return state
    if skill_id == "hero.xing_ganning.sheque":
        # 「若其装备区里有牌」⇒ 当前回合角色（座位 2 = OTHER）的装备区给一张。
        state = _probe_state()
        state.player(OTHER).equip.append(cards_of_type(PACK, "eight_diagrams")[0])
        return state
    if skill_id == "hero.caorui.xingshuai":
        # yijiang-2015-caorui 票 01：兴衰的条件读「进入濒死的是我 ∧ 场上还有**其他同魏**的
        # 存活角色」⇒ 给 ME 与座位 0 都发上魏势力（默认合成局面的势力是 None）。
        state = _probe_state()
        state.player(ME).kingdom = Kingdom.WEI
        state.player(0).kingdom = Kingdom.WEI
        return state
    if skill_id == "hero.caorui.mingjian_mark":
        # 明鉴标记自身效果：条件是「轮到我（`source` = 持有者）∧ 我身上有「明鉴」标记」。
        from sgs.skills import MINGJIAN, MINGJIAN_MARK, MINGJIAN_MARK_EFFECT

        state = _probe_state()
        state.player(ME).markers = (
            Marker(
                name=MINGJIAN_MARK,
                source_seat=ME,
                source_skill_id=MINGJIAN,
                count=1,
                effect=MINGJIAN_MARK_EFFECT,
            ),
        )
        return state
    if skill_id == "hero.shi_dengai.tuntian":
        # bingshi-qi-dengai 票 01：势邓艾【屯田】③ 的正面对照——ME 持势邓艾、0/0 的池
        # （points == cap）⇒ 满。MOVE_AFTER 那一支不看局面。
        return build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
                SeatSpec(hero="shi_dengai", hp=3),
                SeatSpec(),
            ],
            processing=(_PROBE_PROCESSING_SLASH,),
        )
    if skill_id == "hero.shi_dengai.jixi":
        # 急袭 TURN_END 的正面对照：本回合 ME 用牌指定过座位 0；当前回合角色 ME 手里有牌、
        # 座位 0 也有牌（顺手牵羊的合法目标）。USE_ON_USE 那一支不看局面。
        from sgs.skills import hero_bingshi_qi as qi

        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(_PROBE_SOURCE_CARD,)),
                SeatSpec(hero="shi_dengai", hand=(_PROBE_DODGE_CARD,)),
                SeatSpec(),
            ],
            turn_seat=ME,
        )
        qi._jixi_note_use(
            _HookHost(state),
            _HookFrame(skill_owner=ME, targets=(0,)),
        )
        return state
    if skill_id == "mode.doudizhu.feiyang":
        # doudizhu 票 07：飞扬的正面对照要三条状态事实同时成立——**轮到我**（帧 source =
        # 持有者 ME）、判定区有牌、手牌 ≥ 2（本回合未用由 `_probe_state` 的新局保证）。
        hand = tuple(cards_of_type(PACK, "dodge")[:2])
        judge = cards_of_type(PACK, "indulgence")[0]
        return build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec(hand=hand, judge=(judge,)), SeatSpec()],
            deck=deck_excluding(PACK, *hand, judge),
            turn_seat=ME,
        )
    return _probe_state()


def _fenyin_probe_state() -> GameState:
    """【奋音】的正面对照局面（xiuli-qiankun-1 票 03）。

    三件事缺一不可：**ME 是留赞**（否则实例不在 ⇒ 记录恒空）、**轮到我**（``turn_seat == ME``，
    两条簿记钩子与判定钩子都自校"自己的回合"）、**记录已有一笔红色**（判定钩子要"上一张"）。
    """
    from sgs.skills.hero_xiuli import _FENYIN_RED, _write_fenyin_code

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="liuzan", hp=4), SeatSpec()],
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    _write_fenyin_code(state, ME, _FENYIN_RED)
    return state


def _owner_probes(state: GameState) -> dict[str, _HookFrame]:
    """技能 id → **"持有者是自己"**的合成帧（条件必须为真的那一侧）。

    帧里的 ``target`` / ``targets`` / ``source`` / 移动载荷都指向**别人**（座位 0 / 座位 1），
    只有 ``MATCH_OWNER_KEY`` 由检查本身按 ME / OTHER 改写。逐条的"我"分别是：
    受伤者（【奸雄】【遗计】【刚烈】【矢北】）、受伤者 + 拿来源牌的持有者（【反馈】）、
    本次【杀】的目标（【流离】）、刚失去最后一张手牌 / 装备的失主（【连营】【枭姬】）。
    """
    # 票 04：判据读**操作末态**，是**逐张**的（``lost_cards``）⇒ 探针也带一张真牌面
    # （空批是构造不出来的局面：``move_card`` 至少要搬一张）。牌面无关紧要，用一张【杀】。
    move_lianying = MoveEvent(
        cards=(CardRef(card_id=0, type="slash", name="杀", suit="spade", rank=7),),
        from_zone=ZoneRef(Zone.HAND, ME),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    # 票 23：【枭姬】逐张触发，触发次数 = 这批牌的张数，故探针必须带一张真牌面
    # （空批是构造不出来的局面：``move_card`` 至少要搬一张）。
    move_xiaoji = MoveEvent(
        cards=(
            CardRef(card_id=0, type="crossbow", name="诸葛连弩", suit="club", rank=1),
        ),
        from_zone=ZoneRef(Zone.EQUIP, ME),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    # M5-05a：装备技能也有"关于我"的时机钩子（白银狮子只认**它自己**离开装备区）。
    # 合成一张牌面即可——条件只读 ``move.cards`` 的牌名 id 与 ``from_zone``，不查牌堆。
    move_silver_lion = MoveEvent(
        cards=(
            CardRef(card_id=0, type="silver_lion", name="白银狮子", suit="spade", rank=1),
        ),
        from_zone=ZoneRef(Zone.EQUIP, ME),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.LOSE,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    # M6 票 10：界陆逊的两条条件钩子（【谦逊】生效时唯一目标 + 【连营】失去最后手牌）。
    move_lianying_jie = MoveEvent(
        cards=(
            CardRef(card_id=0, type="slash", name="杀", suit="spade", rank=7),
        ),
        from_zone=ZoneRef(Zone.HAND, ME),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    # yijiang-2011-xusheng-chunhua 票 02：张春华【伤逝】① 的正面载荷 = **我的手牌**离开
    # （去向弃牌堆）。与【连营】的载荷同形，但判据不同：伤逝只认手牌区（装备区不算）。
    move_shangshi = MoveEvent(
        cards=(
            CardRef(card_id=0, type="peach", name="桃", suit="heart", rank=7),
        ),
        from_zone=ZoneRef(Zone.HAND, ME),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    return {
        # shan-shenzhaoyun 票 08a：神赵云的两条带条件钩子。
        #  - 【绝境】两条濒死钩子：帧的 ``target`` 是我（脱离那条另要 hp > 0，ME 的合成
        #    局面体力 3）；
        #  - 【龙魂】`USE_ON_USE`：帧的 ``source`` 是我 + 产物是**两张黑牌**转出的【闪】。
        "hero.shen_zhaoyun.juejing": (_HookFrame(target=ME), _HookFrame(target=ME)),
        "hero.shen_zhaoyun.longhun": (
            _HookFrame(
                source=ME,
                card=CardRef(
                    card_id=-1,
                    type="nullify",
                    name="无懈可击",
                    virtual_sources=_PROBE_SPADES,
                ),
            ),
        ),
        # shanbao-sunce 票 01：孙策三条带条件钩子。
        #  - 【激昂】使用侧「**我**使用的牌」= 帧的 ``source`` 是持有者 ∧ 渠道牌是【决斗】/
        #    红【杀】；成为侧「这一次的目标是我」= ``MATCH_ACTOR_KEY`` 是持有者。
        #  - 【魂姿】觉醒：时机 = 帧的 ``source`` 是持有者（"自己的准备阶段"），条件 = 体力。
        #  - 【制霸】获牌：这一次拼点是制霸发起的、目标是我、**发起者没赢**。
        "hero.sunce.jiang": (
            _HookFrame(source=ME, card=state.card(_PROBE_RED_SLASH)),
            _HookFrame(**{MATCH_ACTOR_KEY: ME}, card=state.card(_PROBE_RED_SLASH)),
        ),
        "hero.sunce.hunzi": (_HookFrame(source=ME),),
        # ☆【英魂】（与孙坚移动版同一条条件）：时机 = 帧的 ``source`` 是持有者，条件 =
        # 已受伤 ∧ 场上有其他存活角色（正面对照局面给 ME 受伤，见 ``_probe_state_for``）。
        "hero.sunce.yinghun": (_HookFrame(source=ME),),
        # shanbao-sunce 票 02：界孙策的同四条（段机共用，条件闭包各一份）。
        "hero.jie_sunce.jiang": (
            _HookFrame(source=ME, card=state.card(_PROBE_RED_SLASH)),
            _HookFrame(**{MATCH_ACTOR_KEY: ME}, card=state.card(_PROBE_RED_SLASH)),
        ),
        "hero.jie_sunce.hunzi": (_HookFrame(source=ME),),
        "hero.jie_sunce.yinghun": (_HookFrame(source=ME),),
        "hero.jie_sunce.zhiba": (
            _HookFrame(
                skill_id="hero.jie_sunce.zhiba",
                targets=(ME,),
                rank_compare_results=((ME, False),),
            ),
        ),
        "hero.sunce.zhiba": (
            _HookFrame(
                skill_id="hero.sunce.zhiba",
                targets=(ME,),
                rank_compare_results=((ME, False),),
            ),
        ),
        # shiji-yong-shenmachao 票 01：神马超的带条件钩子。
        #  - 【驭雳】① 造成伤害时（帧的 ``source`` 是持有者）；② 受到雷电伤害时（帧的
        #    ``target`` 是持有者，且帧上的属性是雷电）。
        #  - 【霆威】「**我使用的**【杀】指定目标后」（``source`` 是持有者，牌族是【杀】）。
        "hero.shen_machao.yuli": (
            _HookFrame(source=ME),
            _HookFrame(target=ME, nature=DamageNature.THUNDER),
        ),
        # sp6-quyi 票 01：麹义【伏骑】（我用的【杀】/普通锦囊 ∧ 目标到我的距离为 1）/
        # 【骄恣】（我造成 / 我受到 ∧ 我的手牌数为全场唯一最多）。
        "hero.quyi.fuqi": (
            _HookFrame(
                source=ME,
                card=CardRef(
                    card_id=_PROBE_PROCESSING_SLASH,
                    type="slash",
                    name="杀",
                    suit="spade",
                    rank=7,
                ),
                targets=(OTHER,),
            ),
        ),
        "hero.quyi.jiaozi": (_HookFrame(source=ME), _HookFrame(target=ME)),
        "hero.shen_machao.tingwei": (
            _HookFrame(
                source=ME,
                card=_probe_state().card(cards_of_type(PACK, "slash")[0]),
            ),
        ),
        # shan-baozuoci 票 04：左慈的两条条件钩子。
        #  - 化身② 两条（TURN_START / TURN_END）：正面对照 = 帧的 ``source`` 是持有者；
        #  - 新生一条（DAMAGE_AFTER_TAKE）：正面对照 = 帧的 ``target`` 是持有者。
        "hero.zuoci.huashen": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        "hero.zuoci.xinsheng": (_HookFrame(target=ME),),
        # jie-shan-batch 票 04：界左慈两条同形（化身② 两条 = source 是持有者；新生 = target
        # 是持有者且"有本版化身" —— 正面局面见 `_probe_state_for`）。
        "hero.jie_zuoci.huashen": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        "hero.jie_zuoci.xinsheng": (_HookFrame(target=ME),),
        # shan-caiwenji 票 03：蔡文姬【断肠】「当你死亡时」——正面对照 = 死的是持有者
        # （``target`` = ME）∧ 有一个存活的 ``killer``（座位 0）；把``hook_owner`` 换成
        # 座位 2 后 ``target`` 就不再是"我" ⇒ 条件假。【悲歌】的条件**不关于持有者**
        # ⇒ 在豁免表里（`EXEMPT_OWNER_SELF_CHECK`），不在这张正表。
        "hero.caiwenji.duanchang": (_HookFrame(target=ME, killer=0),),
        # jie-shan-batch 票 01：界蔡文姬【断肠】同形（正面对照 = 死的是持有者 ∧ killer 存活）。
        "hero.jie_caiwenji.duanchang": (_HookFrame(target=ME, killer=0),),
        # yijiang-2013-manchong-caochong 票 01：满宠【御策】——受伤者是我（target=ME）、来源是
        # 座位 0（存活）、我手里有牌可展示（正面对照局面见 ``_probe_state_for``）。
        "hero.manchong.yuce": (_HookFrame(target=ME, source=0),),
        # 票 02：曹冲【称象】——受伤者是我（target=ME），其余条件只看牌堆。
        "hero.caochong.chengxiang": (_HookFrame(target=ME),),
        # sp3-caiwenji 票 01：SP蔡文姬【默识】——正面对照：记录里有【杀】、手里有牌、这一问
        # 来自**自己的**结束阶段（source = 我）。
        "hero.caiwenji_sp.moshi": (_HookFrame(source=ME),),
        # yijiang-2011-caozhi 票 01 / 02：曹植【酒诗】② = 受伤者是我（target=ME，且局面里我
        # 背面朝上）；界【酒诗】再多一条「当你翻面时」的强制监听（帧里带 `state_change`，
        # 换的座位是我；已升到 2 级见 `_probe_state_for`）。【落英】的条件不关于持有者
        # ⇒ 在豁免表里（与谋【清俭】同一姿态）。
        "hero.caozhi_mobile.jiushi": (_HookFrame(target=ME),),
        "hero.jie_caozhi_mobile.jiushi": (
            _HookFrame(target=ME),
            _HookFrame(state_change=FlippedChangeDelta(seat=ME, flipped=True)),
        ),
        # yijiang-2014-round3 票 03：曹真移动版【司敌】的两条钩子——
        # ① 使用【闪】（source = 持有者）；② 别人的出牌阶段开始（source = 当前回合角色）。
        "hero.caozhen_mobile.sidi": (
            _HookFrame(
                source=ME,
                card=_probe_state().card(cards_of_type(PACK, "dodge")[0]),
            ),
            _HookFrame(source=0),
        ),
        # jie-yijiang-2014-wuyi-caozhen 票 01：界吴懿【奔袭】①（出牌阶段开始时的条件钩子）。
        "hero.jie_wuyi_mobile.benxi": (_HookFrame(source=ME),),
        # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】的两条钩子——
        # ① 使用非延时锦囊牌结算完毕后（source = 持有者、牌面是普通锦囊）；
        # ② 别人的牌指定目标后（source = 我预测过的那个座位）。
        # ② 的帧还要带**牌面**：2026-11-21 起条件要求"不是延时锦囊"（延时锦囊不是锚点）。
        "hero.jie_caozhen_mobile.sidi": (
            _HookFrame(source=ME, card=state.card(_PROBE_TRICK_CARD)),
            _HookFrame(source=0, card=state.card(_PROBE_TRICK_CARD)),
        ),
        # sp1-fuwan-dingfeng 票 02：丁奉【短兵】——「**我**使用的【杀】指定目标时」∧ 至少有一名
        # "距离 1、尚不是目标"的合法座位（合成局面：座位 0 与 ME 相邻、且不在本次目标里）。
        "hero.dingfeng.duanbing": (
            _HookFrame(
                source=ME,
                card=_probe_state().card(_PROBE_PROCESSING_SLASH),
                targets=(OTHER,),
            ),
        ),
        # 票 02 / 04：丁奉【奋迅】的回合末簿记段——条件 = 帧的 ``source``（= 回合角色）是持有者。
        "hero.dingfeng.fenxun": (_HookFrame(source=ME),),
        # sp1-fuwan-dingfeng 票 01：伏完【谋溃】——「**我**使用的【杀】指定目标后」，
        # 帧的 ``source`` 是持有者、渠道牌是【杀】族；持有者换成座位 2 后 source 对不上 ⇒ 假。
        "hero.fuwan.moukui": (
            _HookFrame(
                source=ME,
                card=_probe_state().card(_PROBE_PROCESSING_SLASH),
                targets=(OTHER,),
            ),
        ),
        # mou-gong-tong 票 01：谋刘赪两条（② 指定目标时 / ① 结算结束后）。两帧都是
        # "我使用的牌 + 目标在别人身上"；持有者换成座位 2 后 `source`（= 我）对不上 ⇒ 假。
        "hero.mou_liucheng.lveying": (
            _HookFrame(source=ME, card=state.card(_PROBE_PROCESSING_SLASH), targets=(OTHER,)),
            _HookFrame(source=ME, card=state.card(_PROBE_PROCESSING_SLASH), targets=(OTHER,)),
        ),
        # jie-huo-pangde 票 01：界庞德移动版【鞬出】——与【谋溃】同一个判据（「**我**使用的
        # 【杀】指定目标后」）：帧的 ``source`` 是持有者、渠道牌是【杀】族；持有者换成座位 2
        # 后 ``source`` 对不上 ⇒ 假。
        "hero.jie_pangde_mobile.jianding": (
            _HookFrame(
                source=ME,
                card=_probe_state().card(_PROBE_PROCESSING_SLASH),
                targets=(OTHER,),
            ),
        ),
        # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】的三条带条件钩子都读**帧来历链**
        # （PLAY_ON_PLAY 记下"对方在双雄【决斗】里打出的【杀】"、DAMAGE_AFTER_TAKE 拿回来、
        # TURN_END 清颜色）。探针因此给"帧 + 它的 USE 祖先"两级；颜色住实例位段，正面局面见
        # `_probe_state_for`。持有者换成座位 2 后：没有实例 ⇒ 读不到颜色 ⇒ 三条都假。
        "hero.jie_yanliang_wenchou_mobile.shuangxiong": (
            _HookFrame(
                kind=FrameKind.PLAY,
                card=_JIE_SHX_PLAYED_REF,
                source=OTHER,
                origin=_JIE_SHX_DUEL_USE,
            ),
            _HookFrame(
                kind=FrameKind.DAMAGE,
                card=_JIE_SHX_DUEL_CARD,
                source=OTHER,
                target=ME,
                targets=(ME,),
                origin=_JIE_SHX_DUEL_USE,
            ),
            _HookFrame(kind=Timing.TURN_END, source=ME),
        ),
        "hero.mou_liucheng.yingwu": (
            _HookFrame(source=ME, card=state.card(_PROBE_TRICK_CARD), targets=(OTHER,)),
            _HookFrame(source=ME, card=state.card(_PROBE_TRICK_CARD), targets=(OTHER,)),
        ),
        # 背水批·票 01：陈武董袭【毅烈】——出牌阶段开始时的钩子，条件 = 帧的 source
        # （= 当前回合角色）就是持有者；换成座位 2 当持有者后 source 对不上 ⇒ 假。
        "hero.chenwu_dongxi.yilie": (_HookFrame(source=ME),),
        # zhugejin-sp-mou 票 02：谋诸葛瑾【弘援】两条子句（① 获得 / ② 别人失去）。
        # 正面帧都带 2 张牌（"一次性至少两张"）；持有者换成座位 2 后，① 的"获得"不再是
        # 它、② 的"失去方"也不是它，且池也不在它身上 ⇒ 两条都假。
        # mou-gong-zhi-mouliubei 票 01：谋刘备两条——【仁德】① 阶段起点（帧 source 是我）；
        # 【激将】① 出牌阶段结束（source 是我 + 有合格盟友）、② 回合开始（欠着跳过）。
        "hero.mou_liubei.rende": (_HookFrame(source=ME),),
        "hero.mou_liubei.jijiang": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        # mou-gong-zhi-mouliubei 票 03：谋刘备【章武】两条带条件钩子——①「杀死角色后」
        # （帧私有的 killer 是我）、②「受益者死亡后」（死者在我的记录里，正面局面见
        # `_probe_state_for`）。持有者换成座位 2 后：① killer 对不上、② 它的记录是空 ⇒ 都假。
        # mo-caozhi 票 01：【式微】的条件读"这一次移动里真有♣进我的**手牌**"⇒ 探针带一张
        # ♣牌、目的地是我自己的手牌区（`gained_cards` 的判据 = 进手牌区）。
        "hero.mo_caozhi.shiwei": (_HookFrame(
            **{
                MOVE_EVENT_KEY: MoveEvent(
                    cards=(
                        CardRef(card_id=0, type="chouli", name="愁醴", suit="club", rank=7),
                    ),
                    from_zone=ZoneRef(Zone.DISCARD, None),
                    to_zone=ZoneRef(Zone.HAND, ME),
                    reason=MoveReason.PUT,
                    owner=ME,
                    after_holder=None,
                    actor=ME,
                )
            }
        ),),
        "hero.mou_liubei.zhangwu": (
            _HookFrame(killer=ME),
            _HookFrame(target=OTHER),
        ),
        "hero.mou_zhugejin.hongyuan": (
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(
                            CardRef(
                                card_id=0, type="slash", name="杀", suit="spade", rank=7
                            ),
                            CardRef(
                                card_id=1, type="slash", name="杀", suit="club", rank=8
                            ),
                        ),
                        from_zone=ZoneRef(Zone.HAND, 0),
                        to_zone=ZoneRef(Zone.HAND, ME),
                        reason=MoveReason.PUT,
                        owner=ME,
                        after_holder=None,
                        actor=0,
                    )
                }
            ),
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(
                            CardRef(
                                card_id=0, type="slash", name="杀", suit="spade", rank=7
                            ),
                            CardRef(
                                card_id=1, type="slash", name="杀", suit="club", rank=8
                            ),
                        ),
                        from_zone=ZoneRef(Zone.HAND, 0),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=0,
                        after_holder=None,
                        actor=0,
                    )
                }
            ),
        ),
        # 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）：
        # 【突袭】两条带条件钩子——① `MOVE_AFTER`：这次移动**进的是我的手牌**（正面载荷 =
        # 牌堆 → 我的手牌，牌面 = 一张【杀】；`state.turn_seat` 由 `_probe_state_for` 交给
        # ME），持有者换成座位 2 后「你的回合内」与"进的是谁的手牌"都对不上 ⇒ 假；
        # ② `TURN_START` 簿记段：条件只读"当前回合是不是我" ⇒ 正面对照空帧即可。
        "hero.mou_zhangliao.tuxi": (
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(
                            CardRef(
                                card_id=0, type="slash", name="杀", suit="spade", rank=7
                            ),
                        ),
                        from_zone=ZoneRef(Zone.DECK),
                        to_zone=ZoneRef(Zone.HAND, ME),
                        reason=MoveReason.DRAW,
                        owner=ME,
                        after_holder=ME,
                        actor=ME,
                    )
                }
            ),
            _HookFrame(),
        ),
        # 【登锋】的条件 = 「**我的**准备阶段」（帧 source = 当前回合角色）⇒ 换成座位 2 后假。
        "hero.mou_zhangliao.dengfeng": (_HookFrame(source=ME),),
        # 谋关羽【武圣】（票 04）：① 出牌阶段开始的选人（帧 source = 当前回合角色）；② B2
        # 「使用时」的计数（source = 我、牌是【杀】、目标含已选定的座位）；③ 指定其为目标后
        # 的摸两张（同一帧形状）。换成座位 2 后三条都因 source / 回合不匹配而假。
        "hero.mou_guanyu.wusheng": (
            _HookFrame(source=ME),
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_PROCESSING_SLASH),
                targets=(0,),
            ),
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_PROCESSING_SLASH),
                targets=(0,),
            ),
        ),
        # 【义绝】三条带条件钩子：① 受到伤害时（我造成的、目标会进濒死：最终伤害 4 ≥ 体力 4）；
        # ② 本回合指定其为目标时（取消位已落）；③ 回合结束时清取消位（只读"当前回合是不是我"）。
        "hero.mou_guanyu.yijue": (
            _HookFrame(source=ME, target=0, amount=4),
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_PROCESSING_SLASH),
                targets=(0,),
            ),
            _HookFrame(),
        ),
        # 谋诸葛瑾【明哲】：回合外失去牌（帧的 from_zone 是我的手牌）。持有者换成座位 2 后
        # "失去的是不是它"对不上 ⇒ 假。
        "hero.mou_zhugejin.mingzhe": (
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(
                            CardRef(
                                card_id=0, type="slash", name="杀", suit="spade", rank=7
                            ),
                        ),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.USE,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                }
            ),
        ),
        # 背水批·票 02：谋田豫【震袭】——我用的【杀】指定目标后，且目标里有一个**动得了**
        # 的（座位 0 手里有牌 ⇒ 选项① 可执行）；换成座位 2 当持有者后 source 对不上 ⇒ 假。
        "hero.mou_tianyu.zhenxi": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_PROCESSING_SLASH),
                targets=(0,),
            ),
        ),
        # 背水批·票 03：谋田豫【扬师】——「当你**受到伤害后**」：正面对照 = 帧的 ``target``
        # 是持有者（伤害后技能的共同前提，先例 =【驭雳】② /【新生】）；换成座位 2 当持有者后
        # ``MATCH_OWNER_KEY`` 与 ``target`` 对不上 ⇒ 假。
        "hero.mou_tianyu.yangshi": (_HookFrame(target=ME),),
        # 每条技能一个**元组**：本技能的每条带条件钩子各一帧（【勤学】两个时机两条）。
        "hero.jie_luxun.qianxun": (
            _HookFrame(
                card=state.card(_PROBE_TRICK_CARD),
                targets=(ME,),
                cursor=0,
                source=0,
            ),
        ),
        "hero.jie_luxun.lianying": (
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying_jie}),
        ),
        # shan-dengai 票 01：神话再临-山包·邓艾——
        # 【屯田】「当你于回合外失去牌时」= 这次操作里**我**失去牌（载荷里的失主 = 我）；
        # 【凿险】「准备阶段」= 阶段体帧的 ``source`` = 我（田 ≥ 3 由 `_probe_state_for` 摆）。
        "hero.dengai.tuntian": (
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
        ),
        "hero.dengai.zaoxian": (_HookFrame(source=ME),),
        # jie-shan-batch 票 02：界邓艾【屯田】/【凿险】同形（同一个移动载荷 / 正面对照 = source=ME）。
        "hero.jie_dengai.tuntian": (
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
        ),
        "hero.jie_dengai.zaoxian": (_HookFrame(source=ME),),
        # qunying 票 01：群英包·「锋势」陆逊【连营】——三条 ``MOVE_AFTER`` 条件（我的手牌
        # 张数变了 + 与体力 / 装备区 / 判定区三组相等判据）+ 一条兑现钩子（`source` = 我，
        # 且待生效位的序号已越过）。正面帧都指向"我的手牌离开"；持有者换成座位 2 后三组
        # 判据读的是别人的手牌、兑现钩子的 `source` 也对不上 ⇒ 全部为假。
        "hero.qunying_luxun.lianying": (
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
            _HookFrame(source=ME, targets=(OTHER,)),
        ),
        "hero.caocao.jianxiong": (
            _HookFrame(target=ME, source=0, card=state.card(_PROBE_PROCESSING_SLASH)),
        ),
        "hero.simayi.fankui": (_HookFrame(target=ME, source=0),),
        "hero.guojia.yiji": (_HookFrame(target=ME),),
        # yijiang-2012-zhonghui 票 01：钟会【权计】= 这次伤害打在我身上（target = 我）；
        # 【自立】= 我的准备阶段（阶段体帧的 source = 我）+ 三张「权」（正面局面见
        # :func:`_probe_state_for`）。
        "hero.zhong_hui.quanji": (_HookFrame(target=ME),),
        "hero.zhong_hui.zili": (_HookFrame(source=ME),),
        # 一将成名-2012·荀攸【智愚】= 这次伤害打在我身上（target = 我）。
        "hero.xunyou.zhiyu": (_HookFrame(target=ME),),
        # shanbao-jiangwei 票 01：姜维【志继】= 我的准备阶段（阶段体帧的 source = 我）+ 手牌
        # 为空（基准局面 ME 的手牌刻意是空的 ⇒ 正面帧直接成立）。
        "hero.jiangwei.zhiji": (_HookFrame(source=ME),),
        # jie-shan-batch 票 03：界姜维【志继】同形（我的准备阶段 + 手牌为空）。
        "hero.jie_jiangwei.zhiji": (_HookFrame(source=ME),),
        # mou-jiangwei 票 01：谋姜维【挑衅】② = 我的弃牌阶段（阶段体帧的 source = 我）且本阶段
        # 弃置过牌；【志继】= 我的准备阶段 + 本局挑衅累计 ≥ 4 人次（正面局面见
        # `_probe_state_for`）；「北伐」= 到期清扫（当前回合角色 == 某枚标记的来源）。
        "hero.mou_jiangwei.taoxin": (
            _HookFrame(source=ME, discard_phase_hand_discards=2),
        ),
        "hero.mou_jiangwei.zhiji": (_HookFrame(source=ME),),
        "hero.mou_jiangwei.beifa": (_HookFrame(source=ME),),
        # 同票 02：界【权计】两个带条件的钩子（① 出牌阶段结束时 = 我的阶段 ∧ 手牌多于体力；
        # ② 受伤后 = 打在我身上），界【自立】= 我的准备阶段 + 三张「权」（正面局面见
        # :func:`_probe_state_for`）。
        "hero.jie_zhong_hui.quanji": (
            _HookFrame(source=ME),
            _HookFrame(target=ME),
        ),
        "hero.jie_zhong_hui.zili": (_HookFrame(source=ME),),
        # jushou-lusu 票 02【好施】：阶段体帧的 source 是我（我的摸牌阶段）。
        "hero.lu_su_mobile.haoshi": (_HookFrame(source=ME),),
        # jushou-lusu 票 01【渐营】：使用牌帧的 source 是我、且这道条件还要读座位事实
        # （本阶段上一张牌）——正面局面见 :func:`_jianying_probe_state`。
        "hero.jushou.jianying": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # yijiang-2014-round2 票 01（W3）界【渐营】①：同一个条件对象、同一份正面局面。
        "hero.jie_jushou_mobile.jianying": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # M6 票 02【集智】：使用牌帧的 source 是我、牌面是非延时类锦囊。
        "hero.huangyueying.jizhi": (
            _HookFrame(source=ME, card=state.card(_PROBE_TRICK_CARD)),
        ),
        # sp8-liuyan 票 01【图射】：使用帧的 source 是我、产物是**非装备牌**、至少一个目标，
        # 且**我的手牌没有基本牌**（合成局面的 ME 手牌恒为空）。换成别人当持有者 ⇒ 假。
        "hero.liuyan.tushe": (
            _HookFrame(
                source=ME,
                targets=(OTHER,),
                card=state.card(_PROBE_TRICK_CARD),
            ),
        ),
        # sp8-luzhi 票 01【清忠】：两条钩子都自校"这是我的出牌阶段"（阶段体帧的 source =
        # 我）；第 2 条（阶段末交换）另要"本阶段已发动"位（`_probe_state_for` 落位，ME 持有
        # 鲁芝）。持有者换成座位 2 ⇒ source 对不上 ⇒ 两条都为假。
        "hero.lu_zhi.qingzhong": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        # M6 票 01【刚烈】：受伤的是我、伤害来源是座位 0（活着、不是自己）。
        "hero.xiahoudun.ganglie": (_HookFrame(target=ME, source=0),),
        # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）【刚烈】：与标准版同形——受伤的是我、
        # 伤害来源是座位 0（活着、不是自己）。
        "hero.mou_xiahoudun.ganglie": (_HookFrame(target=ME, source=0),),
        "hero.daqiao.liuli": (
            _HookFrame(
                source=0, actor=ME, targets=(ME,), card=state.card(_PROBE_CHANNEL_SLASH)
            ),
        ),
        "hero.luxun.lianying": (_HookFrame(**{MOVE_EVENT_KEY: move_lianying}),),
        "hero.sunshangxiang.xiaoji": (_HookFrame(**{MOVE_EVENT_KEY: move_xiaoji}),),
        # zhugejin-sp-mou 票 01：诸葛瑾两条——【弘援】的条件只读"轮到我的摸牌阶段 + 付得起"，
        # 【明哲】读本次移动的载荷（回合外 ∧ 红色牌 ∧ 原因 = 弃置）。
        "hero.zhugejin.hongyuan": (_HookFrame(),),
        # 2026-12-16 收口：明哲改成三条腿（使用 / 打出 / 弃置），故三个带条件钩子各一帧。
        # 前两帧 = 从手牌用出 / 打出一张红色牌（`from_hand` 是「失去」的准入）；第三帧 =
        # 别人拆掉我的红色牌（弃置形态的失去）。
        "hero.zhugejin.mingzhe": (
            _HookFrame(
                source=ME,
                **{
                    "from_hand": True,
                    "card": state.card(
                        next(
                            card.card_id
                            for card in _probe_state().cards
                            if card.color is Color.RED
                        )
                    ),
                },
            ),
            _HookFrame(
                source=ME,
                **{
                    "from_hand": True,
                    "card": state.card(
                        next(
                            card.card_id
                            for card in _probe_state().cards
                            if card.color is Color.RED
                        )
                    ),
                },
            ),
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.refs(
                            (next(
                                card.card_id
                                for card in _probe_state().cards
                                if card.color is Color.RED
                            ),)
                        )[0],),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                }
            ),
        ),
        # sp12-wangyuanji 票 01：王元姬三条带条件的钩子。
        # - 【谦冲】② = **我的**出牌阶段开始（帧的 source 是我）∧ ① 不成立（基准局面 ME
        #   没有装备 ⇒ 空集不算"均为"）；持有者换成座位 2 后 source 对不上 ⇒ 假。
        # - 【尚俭】= 本回合失去 2 张 ≤ 体力 3（正面局面见 :func:`_probe_state_for`）；
        #   持有者换成座位 2 后读的是别人的位段（0 张）⇒ 假。
        # - ☆【明哲】= 与 SP诸葛瑾【明哲】**同一个条件对象**：本次移动在回合外失去红色牌。
        "hero.wangyuanji.qianchong": (_HookFrame(source=ME),),
        "hero.wangyuanji.shangjian": (_HookFrame(),),
        # sp10-zhangyi 票 01：张翼【执义】= 本回合用过一张基本牌（正面局面见
        # :func:`_probe_state_for`）；条件**故意不自校 source == owner**（任一角色的结束
        # 阶段），但持有者换成座位 2 后读的是别人的位段（0）⇒ 假。
        "hero.zhangyi.zhiyi": (_HookFrame(),),
        "hero.wangyuanji.mingzhe": (
            _HookFrame(
                source=ME,
                **{
                    "from_hand": True,
                    "card": state.card(
                        next(
                            card.card_id
                            for card in _probe_state().cards
                            if card.color is Color.RED
                        )
                    ),
                },
            ),
            _HookFrame(
                source=ME,
                **{
                    "from_hand": True,
                    "card": state.card(
                        next(
                            card.card_id
                            for card in _probe_state().cards
                            if card.color is Color.RED
                        )
                    ),
                },
            ),
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.refs(
                            (next(
                                card.card_id
                                for card in _probe_state().cards
                                if card.color is Color.RED
                            ),)
                        )[0],),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                }
            ),
        ),
        # huo-mobile-batch 票 02：庞统移动版【涅槃】——濒死的是我（NEAR_DEATH 帧的 target）。
        "hero.pangtong_mobile.niepan": (_HookFrame(target=ME),),
        # lukang-mobile 票 01：陆抗移动版【破势】——**我的**准备阶段（帧的 source 是我）。
        "hero.lukang_mobile.poshi": (_HookFrame(source=ME),),
        # shiji-zhi 票 01：神郭嘉【天翊】——**我的**准备阶段（帧的 source 是我）；
        # 额外状态前提（所有存活角色受过伤害）见 :func:`_tianyi_probe_state` 一类局面。
        "hero.shen_guojia.tianyi": (_HookFrame(source=ME),),
        # huo-taishici-xunyu 票 02：荀彧【节命】——受伤的是我（逐点触发的 B 族同形）。
        "hero.xunyu.jieming": (_HookFrame(target=ME),),
        # sp12-zhaotong-zhaoguang 票 01：赵统赵广【翊赞】的两条计数钩子（使用 / 打出）——
        # 帧的 source 是我、card 是一张"两张来源里至少一张基本牌"的虚拟【杀】（归属读
        # `conversion_skill_ids`；正面对照的局面见 `_probe_state_for`）。
        "hero.zhaotong_zhaoguang.yizan": (
            _HookFrame(
                source=ME,
                card=CardRef(
                    card_id=-1,
                    type="slash",
                    name="杀",
                    virtual_sources=(
                        _PROBE_PROCESSING_SLASH,
                        _PROBE_SOURCE_CARD,
                    ),
                ),
            ),
            _HookFrame(
                source=ME,
                card=CardRef(
                    card_id=-1,
                    type="slash",
                    name="杀",
                    virtual_sources=(
                        _PROBE_PROCESSING_SLASH,
                        _PROBE_SOURCE_CARD,
                    ),
                ),
            ),
        ),
        # 【龙渊】= **我的**准备阶段（帧的 source 是我）∧ 本局已发动 3 次【翊赞】。
        "hero.zhaotong_zhaoguang.longyuan": (_HookFrame(source=ME),),
        # huo-shenzhouyu-mobile 票 01/03：神周瑜移动版【琴音】——帧的 source 是我（我的
        # 弃牌阶段）、本阶段弃置了 2 张手牌。
        "hero.shen_zhouyu_mobile.qinyin": (
            _HookFrame(source=ME, discard_phase_hand_discards=2),
        ),
        "equip.silver_lion": (_HookFrame(**{MOVE_EVENT_KEY: move_silver_lion}),),
        # yijiang-2014-round2 票 25：青釭剑的 USE_AFTER_DESIGNATE_TARGET 钩子（「无视防具」的
        # 候选面那一半）——正面对照 = 帧的 source 是持有者、渠道牌是【杀】；持有者换成别人后
        # 条件必须翻假（"关于我"）。
        "equip.qinggang_sword": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        # sp1-sunshangxiang-maliang 票 02：SP孙尚香。【返乡】= 我的准备阶段（帧的 source 是我）
        # ⇒ 换成别人当持有者后 `_awakening_verdict` 的时机半边翻假；☆【枭姬】与标准版
        # 同一份"失去自己的装备"载荷。
        "hero.sunshangxiang_sp.fanxiang": (_HookFrame(source=ME),),
        "hero.sunshangxiang_sp.xiaoji": (_HookFrame(**{MOVE_EVENT_KEY: move_xiaoji}),),
        # sp1-sunshangxiang-maliang 票 01：马良【自书】的三条条件钩子各一帧——
        # ① `MOVE_AFTER`（这次移动"关于我"：我获得牌 / 牌离开我的手牌）；
        # ② `TURN_END`（其他角色的回合结束 ∧ 回合角色存活 ∧ 我有带标记的牌）；
        # ③ `TURN_START`（簿记清扫：我名下还有带标记的牌）。
        "hero.maliang.zishu": (
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(
                            CardRef(
                                card_id=_PROBE_SOURCE_CARD,
                                type="peach",
                                name="桃",
                                suit="heart",
                                rank=3,
                            ),
                        ),
                        from_zone=ZoneRef(Zone.DECK),
                        to_zone=ZoneRef(Zone.HAND, ME),
                        reason=MoveReason.DRAW,
                        owner=ME,
                        after_holder=ME,
                        actor=ME,
                    )
                }
            ),
            _HookFrame(source=0),
            _HookFrame(source=0),
        ),
        # qunying 票 05：【舌剑】的两条强制钩子（成为目标后打标签 / 结算结束后清标记）共用
        # 同一个条件：本次使用的 source 是持有者 ∧ 本次的牌 id == 座位标记里的那一张。
        "hero.qunying_niheng.shejian": (
            _HookFrame(source=ME, card=state.card(_PROBE_PROCESSING_SLASH)),
            _HookFrame(source=ME, card=state.card(_PROBE_PROCESSING_SLASH)),
        ),
        # 【应援】：这一次使用的牌刚进弃牌堆（`reason=USE`）、回合角色是我、**承载帧是 USE 帧**
        # （打出走 PLAY 帧 ⇒ 别人的响应不算）。
        "hero.maliang.yingyuan": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.card(_PROBE_CHANNEL_SLASH),),
                        from_zone=ZoneRef(Zone.PROCESSING),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.USE,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                },
            ),
        ),
        # yijiang-2014-round3 票 01：吴懿【奔袭】② 的 USE_AFTER_DESIGNATE_TARGET 钩子（同一
        # 帧标签的武将版）——正面对照 = 帧的 source 是持有者 + **我的回合** + 所有其他座位
        # 距离为 1（见 ``_benxi_probe_state``）；持有者换成别人后两半同时翻假。
        "hero.wuyi.benxi": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH), targets=(0,)),
        ),
        # M6 票 08：界【集智】的正面帧与标准版同形（使用者是我 + 非延时类锦囊），但两版
        # **条件已按牌面分开**（标准版排除延时类、界版排除转化牌；M6 评审订正），此处只核
        # "关于我"；
        # 【清俭】的正面帧 = 一次"处理区 → 我的手牌"的获得（ME 是获得者）；
        # 界【刚烈】与标准版同形（受伤的是我、来源是座位 0）。
        "hero.jie_huangyueying.jizhi": (
            _HookFrame(source=ME, card=state.card(_PROBE_TRICK_CARD)),
        ),
        "hero.jie_xiahoudun.qingjian": (
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        # 票 04：获得的判据逐张（``gained_cards``）⇒ 探针带一张真牌面
                        # （空批是构造不出来的局面：``move_card`` 至少要搬一张）。
                        cards=(CardRef(card_id=0, type="slash", name="杀", suit="spade", rank=7),),
                        from_zone=ZoneRef(Zone.PROCESSING),
                        to_zone=ZoneRef(Zone.HAND, ME),
                        reason=MoveReason.PUT,
                        owner=ME,
                        after_holder=ME,
                        actor=ME,
                    )
                }
            ),
        ),
        "hero.jie_xiahoudun.ganglie": (_HookFrame(target=ME, source=0),),
        # M6 票 06：觉醒技与【诛害】的持有者自校。
        # - 【潜心】：伤害来源 = 我（归属）∧ 我已受伤（基础局面 ME 3/4）；
        # - 【勤学】：阶段体帧的 source = 我（两条挂接共用同一条条件）；
        # - 【诛害】：当前回合角色是**别人**（source=2）且其本回合造成过伤害。
        "hero.jie_xushu.qianxue": (_HookFrame(source=ME),),
        "hero.jie_lvmeng.qinxue": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        "hero.jie_xushu.zhuhai": (_HookFrame(source=OTHER),),
        # 神诸葛亮（huo-shenzhugeliang 票 01）：三条都是"这一步是问我的"（阶段体帧的
        # source = 当前回合角色），【七星】另有"有星也有手牌"的状态前提。
        "hero.shen_zhugeliang.qixing": (_HookFrame(source=ME),),
        # 狂风 / 大雾 各有**两条**带条件钩子：结束阶段（自己的）与到期清扫（自己的回合开始）。
        "hero.shen_zhugeliang.kuangfeng": (_HookFrame(source=ME), _HookFrame(source=ME)),
        "hero.shen_zhugeliang.dawu": (_HookFrame(source=ME), _HookFrame(source=ME)),
        # 自制包·韬·刘备自制版【从讨】：这一次成为目标的是座位 0（在 ME 的攻击范围内，
        # 但**不在**座位 2 的攻击范围内 ⇒ 持有者换人后条件必须翻假）。逐目标的"这一次"
        # 由派发环写进 MATCH_ACTOR_KEY，持有者由检查本身改写。
        # M6 票 14：界·魏 A 的三条条件钩子。
        # - 界【奸雄】：与标准版同一条条件（受伤的是我 + 渠道牌还在处理区）；
        # - 界【反馈】：与标准版同一条条件（受伤的是我 + 来源有牌）；
        # - 界【护驾】②：两条挂接（使用 / 打出【闪】）共用同一条条件——我 = 主公，
        #   【闪】的使用者是座位 0（同为魏势力、不是当前回合角色）。
        "hero.jie_caocao.jianxiong": (
            _HookFrame(target=ME, source=0, card=state.card(_PROBE_PROCESSING_SLASH)),
        ),
        "hero.jie_simayi.fankui": (_HookFrame(target=ME, source=0),),
        "hero.tao_liubei.congtao": (
            _HookFrame(
                **{MATCH_ACTOR_KEY: 0},
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
                source=0,
            ),
        ),
        # lei-batch 票 01：郝昭【镇骨】——两条条件钩子都自校"这一步的回合角色是谁"：
        # 发起 = 我的结束阶段；结算 = 我 / 目标的回合末（记账在标记上：持有者换人后，
        # 场上没有"来源是他"的欠账 ⇒ 必须翻假）。
        "hero.haozhao.zhengku": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        # lei-batch 票 02：张绣【从谏】——条件自校"这一步问的是我"（MATCH_OWNER_KEY == actor），
        # 牌是一张**普通锦囊**（过河拆桥，非延时）、目标两个（含我）。
        "hero.zhangxiu.congjian": (
            _HookFrame(
                **{MATCH_ACTOR_KEY: ME},
                source=0,
                targets=(ME, 0),
                card=state.card(_PROBE_TRICK_CARD),
            ),
        ),
        # lei-batch 票 03：诸葛瞻【罪论】（自己的结束阶段）/【父荫】（这一次的目标是我，
        # 牌是一张【杀】；正面对照的手牌数 0 ≤ 使用者 1）。
        "hero.zhugezhan.zuilun": (_HookFrame(source=ME),),
        # 自制包·韬·曹操：两条技能的**四条**带条件钩子。
        # - 【鸿志】的 ①/② 都自校"这一回合是我的"，② 另外要"场上没有【倡义】"（合成局面
        #   没有武将牌载体 ⇒ 场上确实没有，见 ``_probe_state``）；
        # - 【倡义】的触发窗口自校"回合角色不是我"（帧 source = 座位 2），
        #   段 2（点数 +X）自校"这一次拼点里有我"（发起者 = ME）。
        "hero.tao_caocao.hongzhi": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        "hero.tao_caocao.changyi": (
            _HookFrame(source=OTHER),
            _HookFrame(initiator=ME, targets=(0,)),
        ),
        "hero.zhugezhan.fuyin": (
            _HookFrame(
                **{MATCH_ACTOR_KEY: ME},
                source=0,
                card=state.card(_PROBE_CHANNEL_SLASH),
            ),
        ),
        "hero.jie_caocao.hujia": (
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=0),
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=0),
        ),
        # feng-zhangjiao 票 01：张角移动版【雷击】= 使用 / 打出两条同条件钩子，
        # 「我是谁」读 `source`（那张【闪】的使用者）、牌面必须是一张【闪】。
        "hero.zhangjiao_mobile.leiji": (
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=ME),
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=ME),
        ),
        # jie-feng-batch2 票 02：界张角移动版【雷击】= 同形的两条条件钩子。
        "hero.jie_zhangjiao_mobile.leiji": (
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=ME),
            _HookFrame(card=state.card(_PROBE_DODGE_CARD), source=ME),
        ),
        # M6 票 15：界·魏 B 的两条条件钩子。
        # - 界【遗计】：与标准版**同一条**条件（受伤的是我）；
        # - 界【忘隙】：两条挂接各一条条件，且**两侧的"我是谁"相反**——
        #   造成侧：我 = 来源（座位 ME）、受伤者是座位 0；受到侧：我 = 受伤者、来源是座位 0。
        "hero.jie_guojia.yiji": (_HookFrame(target=ME),),
        "hero.jie_lidian.wangxi": (
            _HookFrame(target=0, source=ME),
            _HookFrame(target=ME, source=0),
        ),
        # M6 票 16：界·蜀的两条条件钩子。
        # - 界【激将】②：两条挂接（使用 / 打出【杀】）共用同一条条件——我 = 主公，
        #   【杀】的打出者是座位 0（同为蜀势力、不是当前回合角色）。
        # - 界【涯角】：使用 / 打出的牌是**手牌**、且不是我自己的回合（两段挂接同一条条件）。
        "hero.jie_liubei.jijiang": (
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=0),
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=0),
            # yijiang-2014-round2 票 20 的三条**解锁钩子**（机械锁）：①「持有者使用 /
            # 打出【杀】」×2（牌名判族 + 来源 = 持有者）②「持有者自己的新出牌阶段开始」。
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME),
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME),
            _HookFrame(source=ME),
        ),
        # 标准【激将】没有 ② 的收益段，只有同一组三条解锁钩子（票 20）。
        "hero.liubei.jijiang": (
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME),
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME),
            _HookFrame(source=ME),
        ),
        "hero.jie_zhaoyun.yajiao": (
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME, from_hand=True),
            _HookFrame(card=state.card(_PROBE_CHANNEL_SLASH), source=ME, from_hand=True),
        ),
        # M6 票 17：界·吴的四条条件钩子（界流离 / 界枭姬各复用标准版同一条条件）。
        # - 界【救援】：ME = 主公（技能持有者），帧目标 = 正在回复的座位 0；
        # - 界【流离】：与标准【流离】同一条条件（本次【杀】的目标是 ME）；
        # - 界【枭姬】：与标准【枭姬】同一条条件（ME 失去装备区里的一张牌）；
        # - 界【诈降】：两条挂接——失去体力的是 ME（LIFE_DECREASE_AFTER）/ 红色【杀】的
        #   使用者是 ME 且本阶段效果已生效（USE_AFTER_DESIGNATE_TARGET）。
        "hero.jie_sunquan.jiuyuan": (_HookFrame(targets=(0,)),),
        # 票 03：风包【烈弓】——自己的出牌阶段使用【杀】指定了座位 0（其 1 张手牌 ≤ 攻击范围 1）。
        "hero.huangzhong.liegong": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        "hero.jie_daqiao.liuli": (
            _HookFrame(
                source=0, actor=ME, targets=(ME,), card=state.card(_PROBE_CHANNEL_SLASH)
            ),
        ),
        "hero.jie_sunshangxiang.xiaoji": (_HookFrame(**{MOVE_EVENT_KEY: move_xiaoji}),),
        "hero.jie_huanggai.zhaxiang": (
            _HookFrame(target=ME, amount=1),
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # M6 票 18：界·群的三条条件钩子。
        # - 界【利驭】/ 界【趫猛】：我用【杀】对座位 0（有牌可拿）造成伤害；
        # - 界【耀武】：受伤的是我，渠道牌是一张【杀】。
        "hero.jie_lvbu.liyu": (
            _HookFrame(
                source=ME, target=0, card=state.card(_PROBE_CHANNEL_SLASH)
            ),
        ),
        "hero.jie_gongsunzan.qiaomeng": (
            _HookFrame(
                source=ME, target=0, card=state.card(_PROBE_CHANNEL_SLASH)
            ),
        ),
        "hero.jie_huaxiong.yaowu": (
            _HookFrame(target=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # 风包魏延【狂骨】（feng-weiyan 票 01）：两条钩子共用"这次伤害由我造成"这条判据——
        # ① 受伤害时定格距离；② 造成伤害后逐点回复（探针帧因此带上定格值）。
        "hero.weiyan.kuanggu": (
            _HookFrame(source=ME, target=0),
            _HookFrame(source=ME, target=0, kuanggu_distance=1),
        ),
        # m7-script-mode 票 27：NPC 技能里唯一的条件钩子（Boss 的「造成伤害后回复 1 点」）。
        # 判据与【狂骨】② 的"这次伤害由我造成"同形（source == 持有者 ∧ 有受伤者），故探针
        # 帧同形：把持有者换成别人 ⇒ 条件翻假（不加条件就会"任何人造成伤害、Boss 都回血"）。
        "npc.wrath": (_HookFrame(source=ME, target=0),),
        # jie-feng-batch 票 01：界黄忠移动版【烈弓】的两条条件钩子——
        # ① 使用【杀】指定目标后（我 = 使用者）；② RESOLVE_AFTER_END 清扫（我 = 记账的座位）。
        "hero.jie_huangzhong_mobile.liegong": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # sp5-pangtong-liuqi 票 01 / 02：四条带条件钩子。
        # 展骥 = 摸牌事件（落点 = 自己的手牌、原因是 DRAW、局面是我的出牌阶段）；
        # 问计 = ① 我的出牌阶段开始 ② 我使用的牌名在禁令集合里；
        # 屯江 = 我的结束阶段且两条回合事实都未置位。
        "hero.pangtong_sp.zhanji": (
            _HookFrame(
                source=ME,
                move_event=MoveEvent(
                    cards=(state.card(_PROBE_CHANNEL_SLASH),),
                    from_zone=ZoneRef(Zone.DECK),
                    to_zone=ZoneRef(Zone.HAND, ME),
                    reason=MoveReason.DRAW,
                    owner=ME,
                    after_holder=ME,
                    actor=ME,
                ),
            ),
        ),
        "hero.liuqi.wenji": (
            _HookFrame(source=ME),
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        "hero.liuqi.tunjiang": (_HookFrame(source=ME),),
        # sp5-mayunlu-panjun 票 01：凤魄 = 触发（唯一目标 ⇒ targets 是**别人**）+ 清扫
        # （记账指向这张牌、source 是我）。
        "hero.mayunlu.fengpo": (
            _HookFrame(
                source=ME,
                targets=(0,),
                card=state.card(_PROBE_CHANNEL_SLASH),
            ),
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # jie-feng-batch 票 02：界魏延移动版【狂骨】的两条钩子——① 受伤害时定格距离；
        # ② 造成伤害后逐点询问（探针帧带上定格值 1）。
        "hero.jie_weiyan_mobile.kuanggu": (
            _HookFrame(source=ME, target=0),
            _HookFrame(source=ME, target=0, jie_kuanggu_mobile_distance=1),
        ),
        # 票 04 / 票 06：神关羽【武魂】的两条条件（逐点受伤后 / 死亡时）；朱雀羽扇的新触发
        # 条件（自己使用普通【杀】）。探针的"我"分别是受伤者 / 死者 / 使用者。
        "hero.shen_guanyu_mobile.wuhun": (
            _HookFrame(target=ME, source=0),
            _HookFrame(target=ME),
        ),
        "equip.vermilion_feather_fan": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # lei-shenganning 票 01：神甘宁【劫营】的三条钩子各一条"关于我"的判据——
        # ① 我的回合开始；② 我的结束阶段；③ 别人的回合结束时（回合角色带着**我放的**营）。
        "hero.shen_ganning.jieying": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
            _HookFrame(source=0),
        ),
        # 「营」的**标记自身效果**：只有持有者自己的摸牌阶段才多摸一张。
        "hero.shen_ganning.jieying_mark": (_HookFrame(source=ME),),
        # yijiang-2011-chengong-masu 票 01：陈宫【智迟】——"受伤的是持有者"；"于回合外"由
        # 探针局面（没有回合角色）满足，故只带 target=ME。
        # bug-batch 2026q5 票 10：第二条是「每次取消」的只公告钩子——条件读"这一张牌会被
        # 智迟判无效"，探针帧因此要给**牌**（普通【杀】）与当前目标；局面里挂了智迟。
        "hero.chengong.zhichi": (
            _HookFrame(target=ME),
            _HookFrame(source=0, targets=(ME,), card=_probe_state().card(_PROBE_CHANNEL_SLASH)),
        ),
        # yijiang-2011-chengong-masu 票 02：马谡【制蛮】——"造成伤害的是持有者"且受伤者不是
        # 自己（探针局面没有"已防止"标签）。
        "hero.masu.zhiman": (
            _HookFrame(source=ME, target=0),
        ),
        # xiuli-qiankun-1 票 01：凌操【独进】= 阶段体钩子，条件读"这一步的回合角色是我"
        # （阶段体帧的 ``source`` = 当前回合角色）；默认探针局面 ``turn_seat`` 为空 ⇒ 另给
        # 一份"轮到我"的局面（与【好施】同一个姿态）。
        "hero.lingcao.dujin": (
            _HookFrame(source=ME),
        ),
        # xiuli-qiankun-1 票 02：孙茹【影箭】= 阶段体钩子（"这一步的回合角色是我" ∧ 目标池非空）；
        # 【释衅】= 打在我身上的火焰伤害（帧的 ``target`` / ``nature``）。
        "hero.sunru.yingjian": (
            _HookFrame(source=ME),
        ),
        "hero.sunru.shixin": (
            _HookFrame(target=ME, nature=DamageNature.FIRE),
        ),
        # xiuli-qiankun-1 票 03：留赞【奋音】的三条带条件钩子——"我的回合开始"（清记录）/
        # "我的回合内我使用牌"（记颜色）/ "颜色不同"（是否发动；探针局面先落一笔红色记录）。
        "hero.liuzan.fenyin": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
            _HookFrame(
                source=ME,
                card=_probe_state().card(
                    next(
                        index
                        for index, card in enumerate(PACK.deck.cards)
                        if card.suit is not None and card.suit.value in ("spade", "club")
                    )
                ),
            ),
        ),
        # yijiang-2011-xusheng-chunhua 票 01：徐盛移动版【破军】的钩子自校"这次【杀】是我用的"
        # （``source == 持有者``）+ 出牌阶段归属；归还段自校"待还的区在我身上"（``owner`` 读
        # 标记持有者）。两帧的正面对照局面见 :func:`_pojun_probe_state`。
        "hero.xusheng_mobile.pojun": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        "hero.xusheng_mobile.pojun_return": (
            _HookFrame(source=ME, running_skill="hero.xusheng_mobile.pojun"),
        ),
        # 票 03：界徐盛版同形（条件对象按技能 id 闭包 ⇒ 各自一条）。
        "hero.jie_xusheng_mobile.pojun": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        "hero.jie_xusheng_mobile.pojun_return": (
            _HookFrame(source=ME, running_skill="hero.jie_xusheng_mobile.pojun"),
        ),
        # yijiang-2011-xusheng-chunhua 票 02：张春华移动版的两条技能。
        # - 【绝情】只有一个判据："这次伤害**我**即将造成"（帧的 ``source`` 是我）；
        # - 【伤逝】四条时机的"关于我"各不相同，故四帧分开写：① 我的手牌离开（连带**移动
        #   之后**手牌数 < X，合成局面里 ME 已受伤 1 点、手牌为空 ⇒ 0 < 1）；② 扣的是我的
        #   体力**且帧私有 ``hp_loss`` > 0**（护甲全吸收的帧不算）；③ 回复体力后；④ 加体力
        #   上限后。持有者换成 OTHER 时四条读到的都是"不是我的"⇒ 假（不是"没满足 X"造成的
        #   假绿：改用 OTHER 时 X 与手牌数都没变）。
        "hero.zhangchunhua_mobile.jueqing": (_HookFrame(source=ME),),
        "hero.zhangchunhua_mobile.shangshi": (
            _HookFrame(**{MOVE_EVENT_KEY: move_shangshi}),
            _HookFrame(target=ME, **{LIFE_DECREASE_HP_LOSS_KEY: 1}),
            _HookFrame(target=ME),
            _HookFrame(target=ME),
        ),
        # feng-yujin 票 07：【定乱】从共享技改成**非共享**（B2）⇒ 条件自校持有者
        # （`MATCH_OWNER_KEY` 必须真是定乱实例的持有者）。ROUND_START 帧没有"这一次问谁"
        # 这个事实（非共享技不写 `ASK_SEAT_KEY`），故探针帧只靠检查本身改写的
        # `MATCH_OWNER_KEY` 判正 / 反两侧。
        "hero.feng_yujin.dingluan": (_HookFrame(),),
        # lin-batch 票 01：神曹操移动版【归心】——B 族同一条 `_hurt_owner` 判据（受伤的是
        # 我）。**Q1 = B** 只影响"全场无牌也照发问"，不影响"谁挨打"这一道自校。
        "hero.shen_caocao_mobile.guixin": (_HookFrame(target=ME),),
        # lin-batch 票 02：孙坚移动版【英魂】——**我的**准备阶段（帧的 source 是我）∧ 我已
        # 受伤（基础局面 ME 3/4）∧ 场上有其他存活角色（三座）。
        "hero.sunjian_mobile.yinghun": (_HookFrame(source=ME),),
        # lin-batch2 票 01：曹丕移动版【放逐】——B 族同一条 `_hurt_owner`（受伤的是我）∧
        # 场上有其他存活角色（三座，ME = 座位 1 ⇒ 池 = {0, 2} 非空）。
        "hero.caopi_mobile.fangzhu": (_HookFrame(target=ME, source=0),),
        # jie-lin-batch 票 01：界曹丕移动版【放逐】——与移动版同一条 `_hurt_owner`
        # 触发条件（只有效果形状不同）⇒ 同一条探针。
        "hero.jie_caopi_mobile.fangzhu": (_HookFrame(target=ME, source=0),),
        # lin-batch2 票 02：董卓移动版的两条带条件钩子。
        # - 【崩坏】：**我的**结束阶段（阶段体帧的 source = 我）∧ 场上有体力值**严格更低**的
        #   存活角色（探针局面：ME 3 / 座位 2 = 2）；持有者换成座位 2 后 source 对不上。
        # - 【暴虐】：伤害来源是座位 0（群势力、不是我）∧ 与我同势力（探针局面 ME = 群、
        #   座位 2 = 魏 ⇒ 持有者换成别人后判据翻假）。
        "hero.dongzhuo_mobile.bengkuai": (_HookFrame(source=ME),),
        "hero.dongzhuo_mobile.baonue": (_HookFrame(source=0),),
        # jie-lin-batch 票 02：界董卓的三条（与移动版同一条件对象 ⇒ 同一组探针）。
        "hero.jie_dongzhuo_mobile.bengkuai": (_HookFrame(source=ME),),
        "hero.jie_dongzhuo_mobile.baonue": (_HookFrame(source=0),),
        # 酒池②：受【酒】影响的【杀】造成伤害 = 伤害帧带 `deal_bonus`、来源是我。
        "hero.jie_dongzhuo_mobile.jiuchi": (
            _HookFrame(
                kind=FrameKind.DAMAGE,
                source=ME,
                target=0,
                amount=1,
                deal_bonus=1,
            ),
        ),
        # yijiang-2014 票 09：顾雍【秉壹】——**我的**结束阶段（阶段体帧的 source = 我）∧
        # 我有手牌（0 张不给入口，Q3 = A）。正面局面见 :func:`_bingyi_probe_state`；
        # 持有者换成座位 2 后 source 与持有者对不上 ⇒ 条件翻假。
        "hero.guyong.bingyi": (_HookFrame(source=ME),),
        # yijiang-2014-round2 票 13（P4）：界顾雍移动版的【秉壹】与 OL 版**同一个条件对象**
        # ⇒ 同一帧、同一份正面局面（差别只在 effect 里的「均相同」判据）。
        "hero.jie_guyong_mobile.bingyi": (_HookFrame(source=ME),),
        # yijiang-2014-round2 票 12（P3）【矢北】OL / 界两版的受伤那一支：条件是**归属**——
        # 受伤的是我（`_hurt_owner`，与【耀武】/【刚烈】/【归心】等同一条判据）。两版共用
        # 同一个条件对象；界版的 `GAME_START`（发 3 点护甲）没有 condition，故各只有一帧。
        # 用户 2026-11-09 实机报障："当你受到伤害后"漏了自校 ⇒ 别人挨打沮授也回血。
        "hero.jushou.shibei": (_HookFrame(target=ME),),
        "hero.jie_jushou_mobile.shibei": (_HookFrame(target=ME),),
        # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】的两条钩子（使用 / 打出）共用
        # 同一个条件对象 —— 判据只有"这张牌是**我**使用 / 打出的"（不看区域 / 回合 / 牌名），
        # 故两帧同形：``source`` 是我、带一张牌面。
        "hero.luotong.qinzheng": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # bingshi-jie 票 01：势赵云【武翊】的三条带条件钩子各一帧——
        # ① X 的计数（使用 / 打出）：`source` 是我 ∧ `from_hand` ∧ 牌面是基本牌；
        # ② ④ 的回填（`MOVE_AFTER`）：这次移动动过**我的**手牌 ∧ X = 4（见
        # ``_wuyi_probe_state``）∧ 手牌数不是 4（基础局面 ME 手牌为空）。
        "hero.shi_zhaoyun.wuyi": (
            _HookFrame(
                source=ME, card=state.card(_PROBE_CHANNEL_SLASH), from_hand=True
            ),
            _HookFrame(
                source=ME, card=state.card(_PROBE_CHANNEL_SLASH), from_hand=True
            ),
            _HookFrame(
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        # 票 04：失去 / 获得都逐张判 ⇒ 探针带一张真牌面
                        # （空批是构造不出来的局面：``move_card`` 至少要搬一张）。
                        cards=(CardRef(card_id=0, type="slash", name="杀", suit="spade", rank=7),),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                }
            ),
        ),
        # feng-guanyu 票 01：锋·关羽的三条技能、五条带条件钩子。
        #  - 【单骑】PHASE_PREPARE：frame.source = 目标（别人）、ME 手里有有色手牌、目标合法；
        #  - 【义云】DAMAGE_DEAL：frame.source = 造成伤害的我（每回合限一次由 skill_state 位判）；
        #  - 【心汉】三条：觉醒（我的准备阶段 + 累计 ≥ 6）、造伤簿记、回复簿记。
        "hero.feng_guanyu.danqi": (_HookFrame(source=0),),
        "hero.feng_guanyu.yiyun": (_HookFrame(source=ME),),
        "hero.feng_guanyu.xinhan": (
            _HookFrame(source=ME),
            _HookFrame(source=ME, amount=1),
            _HookFrame(targets=(ME,), recovered_amount=1),
        ),
        # bug-batch-2026q4 票 06：界张飞【咆哮】② 的 `DAMAGE_AFTER_TAKE` 消费钩子补了
        # 条件自校（来源 = 持有者 ∧ 渠道牌是【杀】族；旧实现没有 `condition` ⇒ 任何角色
        # 受到伤害都建候选、都写一条发动事实）。正面对照 = 自己的【杀】造成 1 点伤害；
        # 把持有者换成座位 2 后 `source` 对不上 ⇒ 条件翻假。
        #
        # 票 07 / R6 再加一条 `USE_ON_USE` 只公告钩子（自己使用【杀】族 ⇒ 播一次）；
        # 钩子顺序 = USE_ON_USE / DAMAGE_AFTER_TAKE，故探针第一帧是**使用帧**。
        "hero.jie_zhangfei.paoxiao": (
            _HookFrame(
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
            ),
            _HookFrame(
                source=ME,
                amount=1,
                channel=state.card(_PROBE_CHANNEL_SLASH),
            ),
        ),
        # bug-batch-2026q4 票 07 / R6：界公孙瓒【义从】的两条只公告钩子（体力跨过 2）。
        # 钩子顺序 = LIFE_DECREASE_AFTER（降侧）/ RECOVER_AFTER（升侧）；两帧的"我"都是
        # 受事件的座位，正面局面见 :func:`_probe_state_for` 的体力一侧。
        "hero.jie_gongsunzan.yicong": (
            _HookFrame(target=ME, amount=1),
            _HookFrame(targets=(ME,), recovered_amount=1),
        ),
        # huangfusong 票 01：皇甫嵩【势击】的 ``DAMAGE_DEAL`` 条件钩子——"我"造成属性伤害、
        # 目标不是自己。正面局面由 :func:`_probe_state_for` 的"目标手牌非空"一侧给出。
        "hero.huangfusong.shiji": (
            _HookFrame(source=ME, target=OTHER, nature=DamageNature.FIRE),
        ),
        # huangfusong 票 03 / zhujun 票 02：皇甫嵩【整军】**只剩**出牌阶段开始那条条件钩子
        # （结算段搬到了标记自身效果 `hero.huangfusong.zhengjun_mark`）；判据是"轮到我"。
        "hero.huangfusong.zhengjun": (_HookFrame(),),
        # zhujun 票 02 / 第 1 窗：整肃的两条**标记自身效果**各有一条（厚俸）或两条（整军）
        # 带条件的钩子 + skills-voice 票 02 给整军加的**判定公告**那一条（排第一）：
        # ① 整军判定公告（条件 = 轮到我 ∧ 这枚标记还在 ⇒ 成功 / 失败两支都成立）；
        # ② 失败即清的簿记段（条件 = 轮到我 ∧ 这一项**已经失败**）；
        # ③ 奖励段（条件 = 轮到我 ∧ 这一项**没失败**）。
        # 正面局面见 :func:`_zhengsu_mark_probe_state`（``index`` 选失败 / 成功那一侧）。
        "hero.huangfusong.zhengjun_mark": (
            _HookFrame(),
            _HookFrame(),
            _HookFrame(),
        ),
        "hero.zhujun.houfeng_mark": (_HookFrame(), _HookFrame()),
        # shiji-yan-shenjiangwei 票 01：神姜维的两条带条件钩子。
        #  - 【神霈】两条（簿记段 + 可放弃段）共用同一个条件「**我**进入了濒死」——
        #    正面帧 = 濒死者（``target``）是我；持有者换成座位 2 后 target 对不上 ⇒ 假。
        #  - ☆【回天】①：「一名体力值大于你的其他角色回合结束时」——帧的 ``source``
        #    （回合结束者）= 座位 0（不是 ME，且 4 > 3 的体力）、持有者换成座位 2 时
        #    4 > 4 不成立 ⇒ 假。
        "hero.shen_jiangwei.shenpei": (
            _HookFrame(target=ME),
            _HookFrame(target=ME),
        ),
        "hero.shen_jiangwei.huitian": (_HookFrame(source=0),),
        # ------------------------------------------------------------------
        # skills-voice 票 02：8 条**纯修饰器**技能的"只公告钩子"（每条恰好一条带条件钩子）。
        # 谓词一律把"这一帧将要传给修饰器的事实"喂给**同一个回调**（或同一句区域判据），
        # 故正面帧只要摆出"修饰器真的生效"的那一侧；持有者换成别人（座位 2）时必须翻假。
        # ------------------------------------------------------------------
        # 【无双】/ 界【无双】：我用的【杀】族 ⇒ 目标的【闪】窗口要两张
        # （`_wushuang_announces_response_count`）。
        "hero.lvbu.wushuang": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        "hero.jie_lvbu.wushuang": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        # 【肉林】：另一侧是**女性**（正面局面把座位 0 设成女性）。
        "hero.dongzhuo_mobile.roulin": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        # jie-lin-batch 票 02：界董卓【肉林】与移动版同一个公告条件 ⇒ 同一帧。
        "hero.jie_dongzhuo_mobile.roulin": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
                targets=(0,),
            ),
        ),
        # 【公清】：我挨打、来源攻击范围 1（< 3）且伤害 2 点 ⇒ 封顶真的把它压成 1。
        "hero.panjun.gongqing": (
            _HookFrame(
                kind=FrameKind.DAMAGE,
                source=0,
                target=ME,
                amount=2,
                channel=state.card(_PROBE_CHANNEL_SLASH),
                nature=None,
            ),
        ),
        # 【救援】：其他吴势力角色对孙权（ME）用【桃】。
        "hero.sunquan.jiuyuan": (
            _HookFrame(
                kind=FrameKind.RECOVER,
                source=0,
                targets=(ME,),
                card=state.card(_PROBE_SOURCE_CARD),
            ),
        ),
        # 【咆哮】（标准张飞）：自己使用【杀】族。
        "hero.zhangfei.paoxiao": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
            ),
        ),
        # 夏侯霸 ☆【咆哮】（sp1-xiahouba 票 01）：与张飞【咆哮】共用同一个只公告谓词
        # （`_paoxiao_announces_own_slash`）⇒ 同一帧形状。
        "hero.xiahouba.paoxiao": (
            _HookFrame(
                kind=FrameKind.USE,
                source=ME,
                card=state.card(_PROBE_CHANNEL_SLASH),
            ),
        ),
        # 【空城】/ 界【空城】：这次移动从 ME 的手牌区搬走 ≥1 张 ∧ ME 此刻手牌为空
        # （``_probe_state()`` 的 ME 手牌本来就空 ⇒ 一搬就是"非空 → 空"的边沿）。
        "hero.zhugeliang.kongcheng": (
            _HookFrame(
                kind=FrameKind.RESOLVE,
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.card(_PROBE_CHANNEL_SLASH),),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                },
            ),
        ),
        "hero.jie_zhugeliang.kongcheng": (
            _HookFrame(
                kind=FrameKind.RESOLVE,
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.card(_PROBE_CHANNEL_SLASH),),
                        from_zone=ZoneRef(Zone.HAND, ME),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                },
            ),
        ),
        # bingshi-shi-zhonghui 票 11：势钟会【迂难】/【克昌】。
        # - 【迂难】① 觉醒段：濒死帧没有 `source`，标准判定的时机回退读 `damage_source`
        #   （= ME，Q12B / 票 07），觉醒条件"本轮已有角色死亡"的正面局面见
        #   :func:`_probe_state_for`；② `DEATH_AFTER` 簿记段：任何角色死亡都记，但只往
        #   **自己**的实例位上记（任何角色死都记，但换成没这条技能的座位 2 就无处可记 ⇒ 假）。
        # - 【克昌】2 级：本次使用的 source 是我 ∧ 牌是【杀】∧ 等级 ≥ 2（正面局面写 2 级）。
        "hero.shi_zhonghui.yunan": (
            _HookFrame(damage_source=ME),
            _HookFrame(target=OTHER),
        ),
        "hero.shi_zhonghui.kechang": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH)),
        ),
        # bingshi-shi-zhonghui 票 10：势钟会【挟志】的三条体力变化钩子（Q7–Q11）都
        # **自校持有者**——目标 / 回复者必须是持有者本人；帧私有的实际变化量 > 0。
        #  ① `LIFE_DECREASE_AFTER`：受伤 / 失去体力的是我（护甲全吸收 = 0 不触发）；
        #  ② `RECOVER_AFTER`：回复的是我，且真的回复了 ≥1 点；
        #  ③ `MAXLIFE_DECREASE_AFTER`：被减上限的是我，且体力被夹掉了 ≥1 点。
        "hero.shi_zhonghui.xiezhi": (
            _HookFrame(target=ME, **{LIFE_DECREASE_HP_LOSS_KEY: 1}),
            _HookFrame(targets=(ME,), **{RECOVERED_AMOUNT_KEY: 1}),
            _HookFrame(target=ME, **{MAXLIFE_HP_LOSS_KEY: 1}),
        ),
    # xing-ganning 票 03：星甘宁两条。
        # - 【锦帆】① `PHASE_DISCARD_START`：条件 = "这一帧的 source 是我"；
        # - 【锦帆】③ `MOVE_AFTER`：条件 = "离开的是**我**的【锦帆】区"（区由
        #   :func:`_probe_state_for` 建在 ME 身上）——帧里的 ``from_zone`` 用 ME 的区键。
        # - 【射却】`PHASE_PREPARE`：条件 = "当前回合角色是别人 ∧ 其装备区里有牌"。
        "hero.xing_ganning.jinfan": (
            _HookFrame(source=ME),
            _HookFrame(
                kind=FrameKind.RESOLVE,
                **{
                    MOVE_EVENT_KEY: MoveEvent(
                        cards=(state.card(_PROBE_CHANNEL_SLASH),),
                        from_zone=ZoneRef(
                            Zone.HERO,
                            ME,
                            "1:hero.xing_ganning.jinfan",
                        ),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=ME,
                        after_holder=None,
                        actor=ME,
                    )
                },
            ),
        ),
        "hero.xing_ganning.sheque": (_HookFrame(source=OTHER),),
        # mou-gongsunzan 票 01：谋公孙瓒两条。
        # - 【义从】`ROUND_START`：条件 = "这一问的持有者是我" ∧ 我还活着 ∧ 付得起 1 点蓄力
        #   （合成宿主的 `charge_pool` 转发给 `charge_capability`，故 :func:`_probe_state_for`
        #   把武将牌与 1 点蓄力都摆好）；
        # - 【趫猛】`DAMAGE_AFTER_DEAL`：条件 = "我用【杀】造伤（source 是我、card 是【杀】、
        #   target 是别人）∧ 我拥有【义从】"。
        "hero.mou_gongsunzan.yicong": (_HookFrame(),),
        "hero.mou_gongsunzan.qiaomeng": (
            _HookFrame(source=ME, card=state.card(_PROBE_CHANNEL_SLASH), target=OTHER),
        ),
        # mo-guanyu 票 01 / 03：四条技能 + 鸷烈境的标记自身效果。
        # 毒侵：使用 / 打出的 `source` 是我；陷围：别人的回合末（`source = OTHER`）∧ 我有凶；
        # 武魔：三条件各对应「使用时归属 / 结束摸牌旗标 / 造成伤害时（等级 4 + 我有凶）」；
        # 凶变：自己的出牌阶段末 / 失去最后手牌 / 自己进入濒死；
        # 鸷烈境：有标记时的回合末 / 死亡退境 / 带 `zhelie_use` 旗标的 USE 祖先的伤害。
        "hero.mo_guanyu.duqin": (
            _HookFrame(source=ME),
            _HookFrame(source=ME),
        ),
        "hero.mo_guanyu.xianwei": (_HookFrame(source=OTHER),),
        "hero.mo_guanyu.wumo": (
            _HookFrame(source=ME, card=_MO_GUANYU_PROBE_SLASH),
            _HookFrame(source=ME, wumo_draw_pending=True),
            _HookFrame(
                source=ME,
                card=_MO_GUANYU_PROBE_SLASH,
                amount=1,
                chain=False,
                target=OTHER,
            ),
        ),
        "hero.mo_guanyu.xiongbian": (
            _HookFrame(source=ME),
            _HookFrame(**{MOVE_EVENT_KEY: move_lianying}),
            _HookFrame(target=ME),
        ),
        "hero.mo_guanyu.zhelie": (
            _HookFrame(),
            _HookFrame(
                kind=FrameKind.DAMAGE,
                amount=1,
                origin=_HookFrame(
                    kind=FrameKind.USE,
                    source=ME,
                    zhelie_use=True,
                ),
            ),
        ),
        # mo-realm 票 02：「幽思境」的回合末收益（`carrier=REALM`，页面上不进武将面）。
        # 条件 = 拥有者活着 ∧ 此刻真有牌可取（空批静默）。
        "hero.mo_caozhi.yousijing": (_HookFrame(),),
        # yijiang-2015-caorui 票 01：曹叡三条 + 两条标记自身效果。
        #  恢拓：`DAMAGE_AFTER_TAKE`，条件 = 挨打的是**我**；
        #  兴衰：`NEAR_DEATH_ENTER`，条件 = 进入濒死的是**我** ∧ 还有别的魏势力角色；
        #  兴衰标记：`NEAR_DEATH_AFTER`，条件 = 这次濒死的是**我** ∧ 本帧记着「是」的座位；
        #  明鉴标记：`TURN_END`，条件 = 当前回合就是我 ∧ 我身上有「明鉴」标记。
        "hero.caorui.huituo": (_HookFrame(target=ME),),
        "hero.caorui.xingshuai": (_HookFrame(target=ME),),
        "hero.caorui.xingshuai_mark": (
            _HookFrame(target=ME, **{"xingshuai_yes": (OTHER,)}),
        ),
        "hero.caorui.mingjian_mark": (_HookFrame(source=ME),),
        # doudizhu 票 07：地主【飞扬】的条件 = 帧的 source（= 当前回合角色）是持有者 ∧
        # 判定区有牌 ∧ 手牌 ≥ 2 ∧ 本回合未用（正面局面见 :func:`_probe_state_for`）。
        # 持有者换成座位 2 后 source 对不上 ⇒ 假。
        "mode.doudizhu.feiyang": (_HookFrame(source=ME),),
        # doudizhu 票 07 评审修复：【跋扈】① 的条件 = 帧的 source（= 当前回合角色）是
        # 持有者（「**你的**准备阶段」）；持有者换成座位 2 后 source 对不上 ⇒ 假。
        "mode.doudizhu.bahu": (_HookFrame(source=ME),),
        # bingshi-qi-dengai 票 01：势邓艾【屯田】两条条件钩子 / 【急袭】两条条件钩子。
        "hero.shi_dengai.tuntian": (
            _HookFrame(**{MOVE_EVENT_KEY: move_shangshi}),
            _HookFrame(source=ME),
        ),
        "hero.shi_dengai.jixi": (
            _HookFrame(source=ME, targets=(0,)),
            _HookFrame(source=ME),
        ),
        # 兵势篇-节包·势桓阶【共谋】：条件 = 帧的 source（= 当前回合角色）是持有者 ∧
        # 场上有其他存活角色（"自己的准备阶段，你可以与一名其他角色…"）。正面局面由
        # `_probe_state()` 的 4 座给出；持有者换成 OTHER 后 source 对不上 ⇒ 假。
        "hero.shi_huanjie.gongmou": (_HookFrame(source=ME),),
    }


EXEMPT_OWNER_SELF_CHECK: dict[str, str] = {
    # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【落英】的 `MOVE_AFTER` 条件写的是
    # 「**别的角色**的♣牌因判定 / 弃置落进弃牌堆」——不关于持有者（每个持有者都该被问，
    # 换一个持有者同一次移动照样成立），与谋【清俭】同姿态；正 / 反面见
    # `tests/test_hero_yijiang_2011.py::test_luoying_collects_other_seats_club_cards_of_judge_or_discard_only`。
    "hero.caozhi_mobile.luoying": (
        "条件关于**牌的归属角色**（≠ 我）、不关于持有者本人：换一个持有者，同一次移动照样该问；"
        "逐支的正 / 反面见 tests/test_hero_yijiang_2011.py 的 _luoying_cards 用例。"
    ),
    "hero.jie_caozhi_mobile.luoying": (
        "同曹植【落英】（同文对、同一组回调）。"
    ),
    # 界曹植【成章】的觉醒条件由 `awakening_skill_verdict` 自校时机（阶段体帧的 `source` =
    # 回合角色）+ 觉醒位 + 累计点数，合成探针帧表达不了准备阶段体帧；正对照见
    # `tests/test_hero_yijiang_2011.py::test_chengzhang_awakenes_at_prepare_phase_and_upgrades_jiushi`
    # 与 `::test_chengzhang_does_not_awaken_below_the_threshold`。
    "hero.jie_caozhi_mobile.chengzhang": (
        "觉醒技的条件走 awakening_skill_verdict（自校时机）+ 觉醒位 + 累计点数；"
        "正 / 反面见票 02 的两条成章用例。"
    ),
    "hero.mou_xiahoudun.qingjian": (
        "mou-xiahoudun 票 01（用户 2026-12-08 签）【清俭】的 `MOVE_AFTER` 条件写的是"
        "『**某个角色**的恰好一张牌被弃置』∧ 本轮额度未用——不关于持有者；持有者身份只决定"
        "额度记在谁那一格的技能侧（换成别的持有者，同一次弃置照样该问另一个持有者）。"
        "正 / 反面见 `tests/test_hero_mou_gong_tong.py`（弃一张触发 / 弃两张不触发 / "
        "每轮每名角色一次）"
    ),
    "hero.jiangqin.jianyi": (
        "shiji-yan-jiangqin 票 01（用户 2026-12-23 签）【俭衣】：`MOVE_AFTER` 簿记条件只问"
        "『有防具牌进弃牌堆』——不关于持有者（每个持有者都要为**自己**记一次，同【落英】/谋【清俭】）；"
        "`TURN_END` 条件自校『不是自己的回合』（`MATCH_OWNER_KEY` 与 `state.turn_seat` 比较）。"
        "正 / 反面见 tests/test_hero_yan.py 的 `test_jianyi_does_not_trigger_on_its_own_turn_end`"
        " / `test_jianyi_takes_an_armor_card_discarded_this_turn_at_another_turns_end`。"
    ),
    "hero.shi_lu_yusheng.runwei": (
        "bingshi-jie-lu-yusheng 票 01（用户 2026-12-08 签 Q4 = 严格）【润微】的 `MOVE_AFTER`"
        "钩子记的是**任何座位**的「进手牌」（本回合获得过牌的座位掩码，含摸牌）+ 任何座位上"
        "带我的「润微」标记的牌离手——自校持有者就看不见别人的获得 / 离手，与【摧锋】的"
        "`PLAY_ON_PLAY` 计数钩子同一类『不关于我』。同一技能里另一条带条件钩子"
        "（`PHASE_PLAY_END` 的『我的阶段末』）**是**自校持有者的，正 / 反两面见 "
        "`_owner_probes` 的 `hero.shi_lu_yusheng.runwei` 探针"
    ),
    "hero.shi_lu_yusheng.shuanghuai": (
        "bingshi-jie-lu-yusheng 票 01【霜怀】：「当与你距离1以内的**其他角色**受到伤害时」"
        "与【仁心】/【行殇】逐字同形——条件写的是『挨打者 ≠ 我自己』与『距离 ≤ 1』；把持有者"
        "换成别人时**距离判据也跟着变**（机械探针无法同时满足『我是持有者 ⇒ 真』与"
        "『换成别人 ⇒ 假』），与【仁心】同一类。逐条的正 / 反断言在 "
        "`tests/test_hero_bingshi_jie.py`（距离 2 不触发 / 自己受伤不触发）"
    ),    "hero.shi_zhaoyun.cuifeng": (
        "bingshi-jie 票 01（用户 2026-11-18 签 Q7）【摧锋】的 X = 「本回合**所有人**打出【杀】"
        "的次数」：那条 `PLAY_ON_PLAY` 计数钩子的条件**只能**关于这张牌（是不是【杀】族），"
        "自校持有者就看不见别人的打出、技能直接失效——与【奋威】/【定乱】同一类『不关于我』。"
        "同一技能里另外两条带条件钩子（`TURN_END` 的发动、`RESOLVE_AFTER_END` 的清账）**是**"
        "自校持有者的，处置见 `tests/test_hero_bingshi_jie.py` 的两条专测"
        "（自己回合末不提供候选 / 别人的记账不清我的渠道牌）"
    ),
    "hero.shi_zhonghui.sizi": (
        "bingshi-shi-zhonghui 票 09（用户 2026-12-06 裁 Q4 / Q5）【肆恣】的 `USE_ON_USE` 计数"
        "钩子记的是「**本回合**使用过【杀】的角色」——效果 2/3 的面写「所有角色 / 一名角色」，"
        "自校持有者就看不见别人的【杀】、两条效果全失效（与【摧锋】的 `PLAY_ON_PLAY` 计数同一类"
        "『不关于我』；该计数也不因窗口未开而停，记的是回合级事实）。同一技能里另一条带条件钩子"
        "（`TURN_END` 的结算）**是**自校持有者的（`_sizi_active(owner)` + 持有者存活），"
        "正 / 反两面见 `tests/test_hero_bingshi_shi.py` 的 "
        "`test_sizi_draws_two_at_every_turn_end_including_own` / "
        "`test_sizi_suspension_pauses_the_effect`；机械探针在这里给不出『正面对照』"
        "（同一局里只有一个座位的武将牌带这条技能，把持有者换成座位 2 时那份窗口不存在）"
    ),
    "hero.jie_ganning.fenwei": (
        "M6 票 07：触发条件关于**这张牌**（锦囊 ∧ ≥2 个目标），不关于持有者——"
        "任何角色使用的多目标锦囊都要问界甘宁；没有『我』可自校（与『关于我』的钩子正交）"
    ),
    "hero.feng_yujin.dingluan_mark": (
        "feng-yujin 票 01：【定乱】牌的**标签自身效果**——触发条件关于『这批牌身上有没有我的"
        "标签』（MoveEvent + 牌标签），『拥有者』由移动的来源区回答；没有『我』可自校"
    ),
    "hero.caopi_mobile.xingshang": (
        "lin-batch2 票 01（Q6 = A）【行殇】：「当**其他角色**死亡时」是关于**别人**的死——"
        "条件写的是『死者 ≠ 我自己』（MATCH_OWNER_KEY 对 target），把持有者换成别人后"
        "仍然成立；这正是豁免表存在的形态（与【奋威】/【定乱】同一类『不关于我』）"
    ),
    "hero.jie_caopi_mobile.xingshang": (
        "jie-lin-batch 票 01【行殇】（界版）：条件写的是『死者 ≠ 我自己 ∧ 终局未判定 ∧ 至少"
        "一项有收益』——关于**别人**的死，不关于持有者；把持有者换成别人后仍成立（与移动版"
        "【行殇】`hero.caopi_mobile.xingshang` 同一类『不关于我』）"
    ),
    "hero.chenqun.faen": (
        "yijiang-2014-round2 票 10（P1）【法恩】：触发条件是**方向**——这一次 `STATE_CHAINED`"
        "是「未横置 → 横置」而不是**重置**（`change.chained is True`；牌面写「横置**后**」，"
        "重置不是横置，用户 2026-11-09 实机报障）。条件关于『这次变化』、不关于持有者："
        "任何角色被横置都要问陈群，把持有者换成别人后条件仍然成立，没有『我』可自校"
        "（与【奋威】/【定乱】/【行殇】同一类「不关于我」）"
    ),
    "hero.pangtong_sp.songsang": (
        "sp5-pangtong-liuqi 票 01（Q10 = 照【行殇】加 ``outcome_decided`` 闸）【送丧】："
        "「当**其他角色**死亡时」与【行殇】逐字同形——条件写的是『死者 ≠ 我自己』，"
        "把持有者换成别人后仍然成立（任何持有限定技座位的玩家都要响应别人死亡，没有『我』"
        "可自校）；这一格与【行殇】/【法恩】同一类『不关于我』"
    ),
    "hero.caochong.renxin": (
        "yijiang-2013-manchong-caochong 票 02【仁心】：「当**其他角色**受到伤害时」与【行殇】/"
        "【送丧】逐字同形——条件写的是『挨打者 ≠ 我自己』（`MATCH_OWNER_KEY` 对 `target`）与"
        "『其体力值为 1』，把持有者换成别人后仍然成立（任何有装备牌的玩家都要响应**别人**的"
        "受伤）；没有『我』可自校"
    ),
    "hero.zhujun.jujiang": (
        "zhujun 票 01 / 04【拒降】：「当**其他角色**脱离濒死状态时」与【行殇】/【送丧】逐字"
        "同形——条件写的是『濒死者 ≠ 我自己』（`MATCH_OWNER_KEY` 对 `target`）与『体力 > 0"
        "（真的脱离了）』，把持有者换成别人后仍然成立（任何持有限定技座位的玩家都要响应"
        "**别人**的濒死）；没有『我』可自校（与【行殇】/【送丧】同一类『不关于我』）"
    ),
    "hero.zhujun.houfeng": (
        "zhujun 票 01【厚俸】：「一名角色的出牌阶段开始时，若其在你攻击范围内」——条件"
        "关于**开始出牌阶段的那名角色**（他 ≠ 我 ∧ 他在我的攻击范围内），不关于持有者："
        "换成别人当持有者后，只要那名角色落在新持有者的攻击范围里就仍然成立，没有『我』"
        "可自校（与【良助】/【观微】同一类）。持有者只决定『谁挑整肃 / 谁领奖励』，"
        "每轮限一次的计数走 `round_skill_uses`（实例键），都不改写条件的真假"
    ),
    "hero.panjun.guanwei": (
        "sp5-mayunlu-panjun 票 02【观微】：触发条件关于**当前回合角色的出牌阶段末尾**"
        "（其本回合用过的牌同花色、≥2 张），不关于持有者——任何角色的出牌阶段结束都要问"
        "潘濬；持有者只决定「谁弃牌」，没有『我』可自校（与【行殇】/【法恩】同一类）"
    ),
    "hero.sunshangxiang_sp.liangzhu": (
        "sp1-sunshangxiang-maliang 票 02【良助】：「当**一名角色**于**其**出牌阶段内回复体力后」"
        "——条件关于**回复者**（帧的 `targets[0]`）在他的出牌阶段、且这次真的回复了 ≥1 点，"
        "**不关于持有者**：任何人（含 SP孙尚香自己）回复都要问孙尚香，把持有者换成别人后条件"
        "仍然成立，没有『我』可自校（与【观微】/【行殇】同一类『不关于我』）"
    ),
    "hero.jie_chenqun_mobile.faen": (
        "yijiang-2014-round2 票 11（P2）界陈群移动版【法恩】：牌面与 OL 陈群【法恩】**逐字"
        "相同** ⇒ 两条 `Hook` 与方向判据都是**同一组对象**（`condition is` 判据直指票 10 的"
        "`_faen_chain_is_set`），故豁免理由与上一格**同源**：条件关于『这次变化的方向』、"
        "不关于持有者，换成别人当持有者后条件仍然成立，没有『我』可自校。条目单独登记是按"
        "机械闸的键（技能 id）走——每个带条件的技能各一格，不是第二份理由"
    ),
    "hero.feng_simayi.yingshi": (
        "feng-simayi 票 01（用户 2026-12-07 签 Q1）【鹰视】的两条条件都是**每个座位各自的"
        "实例事实**：②「这张伤害打的是不是**我**」读 `hook_owner` 与帧 `target`，①的演出段"
        "读「这张牌是不是**我**的牌堆顶那几张」。把持有者换成别人在真实派发里不会出现——那"
        "等于换成**别人的实例**，`deck_top_cards` 读的也是那个座位的可见面（他通常一张都"
        "看不见）。逐条正 / 反断言在 `tests/test_hero_feng_simayi.py`"
    ),
    "hero.feng_simayi.fengzang": (
        "feng-simayi 票 01【锋藏】的条件全是**本技能自己的 per-instance 位段**（本轮是否用过"
        "手牌 / 是否武装『下次翻面』）与『这次翻面的是不是我』；派发环按座位环逐个问、读的是"
        "**那个实例主人**的位段。换成别人当持有者 = 换成别人的位段（通常是 0），不构成"
        "『不关于我』的漏判。翻面降级 / 两段轮结束的正反断言见 `tests/test_hero_feng_simayi.py`"
    ),
    "hero.feng_simayi.fuchao": (
        "feng-simayi 票 01【覆朝】的条件是觉醒四条件的合取（未受伤 / 受过伤 / 翻面过 / 全场"
        "最少）、『翻面过』住在**本技能自己的位段**；换成别人当持有者等于换成别人的觉醒实例。"
        "四条件的逐条正 / 反断言（含并列最少）见 `tests/test_hero_feng_simayi.py`"
    ),
    "hero.caiwenji_sp.chenqing": (
        "sp3-caiwenji 票 01（用户 2026-12-14 签）【陈情】的条件 = 「**任何角色**进入濒死」∧"
        "本轮额度未用——不关于持有者（换一个持有者，同一次濒死照样该问另一个持有者）；"
        "持有者身份只决定「是否发动」问谁。正 / 反面见 "
        "tests/test_hero_sp3.py::test_chenqing_fires_for_another_characters_near_death_and_can_save_it"
        "（濒死的是座位 1、持有者是座位 2）。"
    ),
    "hero.caiwenji.bange": (
        "shan-caiwenji 票 03（用户 2026-12-19 签）【悲歌】的 `DAMAGE_AFTER_TAKE` 条件 = "
        "「伤害的渠道牌是【杀】族」∧「自己有牌可弃」——关于**这张伤害牌的牌族**与**全场任何"
        "角色的受伤**（「一名角色」含自己），不关于持有者；持有者身份只决定成本步问谁。"
        "换成别人当持有者后条件照样成立（任何有牌的玩家都要响应别人的【杀】伤害），"
        "没有『我』可自校（与【仁心】/【霜怀】同一类『不关于我』）。正 / 反两面见 "
        "`tests/test_hero_shan.py`（`【杀】族受伤触发` / 锦囊伤害不触发 / 自己挨打也触发）"
    ),
    "hero.jie_caiwenji.bange": (
        "jie-shan-batch 票 01（用户 2026-12-15 签「同意」）界蔡文姬【悲歌】的条件与标版"
        "**同一条**（`_bange_condition` 两版共用）：「伤害的渠道牌是【杀】族」∧「自己有牌可弃」"
        "——关于这张伤害牌的牌族与全场任何角色的受伤，不关于持有者；持有者身份只决定成本步问谁。"
        "正 / 反两面见 `tests/test_hero_shan.py` 的 `test_jie_bange_*`（`【杀】族受伤触发` / "
        "锦囊伤害不触发 / 自己挨打也触发）"
    ),
}
"""**豁免表**：技能 id → "为什么它的条件不需要持有者判据"。

姿态照 `tests/test_fuzz.py:OVER_CAP_BY_DESIGN`：例外必须显式列名 + 写明理由，覆盖断言会核
"正表 ∪ 这张表 == 全部带条件的钩子"，故新增一条同型钩子时逼你二选一（写探针 / 登记豁免）。
M6 票 07 起不再为空：【奋威】的条件是"这张牌"的属性，不是"我"的属性（见上表理由）。
yijiang-2014-round2 票 10 加【法恩】：条件是"往哪个方向变"，同样不是"我"的属性。
票 11 加界陈群移动版【法恩】：与 OL 那一格**同一组判据对象**（牌面逐字相同），按技能 id
各登记一格是机械闸的口径，不是第二份理由。
"""


def _conditional_hook_skills() -> set[str]:
    """``CATALOG`` 里**带条件**的钩子所属的技能 id（机械发现，不手抄名单）。"""
    return {
        skill_id
        for skill_id, definition in CATALOG.items()
        for hook in definition.hooks
        if hook.condition is not None
    }


def test_the_owner_self_check_exemption_table_holds_only_reviewed_entries() -> None:
    """豁免表**只许登记经过裁定的"不关于我"条件**：每条都必须是真实带条件钩子 + 写明理由。

    票 07 起第一条合法例外是【奋威】（条件关于"这张牌"）。这条挡住"顺手往例外里塞一条"
    而没人看见：增删条目都要同步这条断言。
    """
    assert set(EXEMPT_OWNER_SELF_CHECK) == {
        "hero.sunshangxiang_sp.liangzhu",
        "hero.jie_ganning.fenwei",
        "hero.feng_yujin.dingluan_mark",
        "hero.caopi_mobile.xingshang",
        "hero.chenqun.faen",
        "hero.jie_chenqun_mobile.faen",
        "hero.pangtong_sp.songsang",
        "hero.panjun.guanwei",
        # jie-lin-batch 票 01：界曹丕移动版【行殇】（与移动版同形，理由见上表）。
        "hero.jie_caopi_mobile.xingshang",
        # bingshi-jie 票 01：势赵云【摧锋】的 `PLAY_ON_PLAY` 计数钩子（全场打出【杀】）。
        "hero.shi_zhaoyun.cuifeng",
        # bingshi-shi-zhonghui 票 09：势钟会【肆恣】的 `USE_ON_USE` 计数钩子（全场**使用**【杀】）。
        "hero.shi_zhonghui.sizi",
        # bingshi-jie-lu-yusheng 票 01：势陆郁生【润微】的全场获得掩码 / 标记离手；【霜怀】的
        # 「其他角色受到伤害」（与【仁心】同形）。理由见 :data:`EXEMPT_OWNER_SELF_CHECK`。
        "hero.shi_lu_yusheng.runwei",
        "hero.shi_lu_yusheng.shuanghuai",
        # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【落英】的条件关于"**别的角色**的♣牌
        # 被判定 / 弃置"，不关于持有者；【成章】的觉醒条件走 awakening_skill_verdict。
        "hero.caozhi_mobile.luoying",
        "hero.jie_caozhi_mobile.luoying",
        "hero.jie_caozhi_mobile.chengzhang",
        # mou-xiahoudun 票 01：谋夏侯惇【清俭】的条件是"**某个角色**的恰好一张牌被弃置" +
        # 本轮额度未用——不关于持有者；持有者身份只决定额度记在哪一格的技能侧。
        "hero.mou_xiahoudun.qingjian",
        # zhujun 票 01：拒降 / 厚俸的条件都关于**别人**（脱离濒死的那个 / 开始出牌阶段的那
        # 个），不关于持有者（理由见 :data:`EXEMPT_OWNER_SELF_CHECK`）。
        # yijiang-2013-manchong-caochong 票 02：曹冲【仁心】同理（挨打的是别人）。
        "hero.caochong.renxin",
        "hero.zhujun.jujiang",
        "hero.zhujun.houfeng",
        # feng-simayi 票 01：锋·司马懿【鹰视】/【锋藏】/【覆朝】的条件是**每个座位各自的
        # 实例事实**（我的牌堆顶 / 我的本轮手牌簿记 / 我的翻面位 / 我的觉醒条件）——派发环
        # 按座位环逐个问、读的是**那个实例主人**的位段；把 `hook_owner` 换成别人在真实派发里
        # 不会出现（那等于换成别人的实例，读的也是别人的位）。逐条的正 / 反断言在
        # `tests/test_hero_feng_simayi.py`（受伤升级 / 觉醒四条件 / 分配二选一）。
        "hero.feng_simayi.yingshi",
        "hero.feng_simayi.fengzang",
        "hero.feng_simayi.fuchao",
        # shan-caiwenji 票 03：蔡文姬【悲歌】的条件关于**这张伤害牌的牌族**与**全场任何角色
        # 的受伤**（「一名角色」含自己），不关于持有者（理由见 :data:`EXEMPT_OWNER_SELF_CHECK`）。
        "hero.caiwenji.bange",
        # jie-shan-batch 票 01：界蔡文姬【悲歌】（与标版同一条条件函数、同样不关于持有者）。
        "hero.jie_caiwenji.bange",
        # sp3-caiwenji 票 01：SP蔡文姬【陈情】（条件关于**任何角色**的濒死）。
        "hero.caiwenji_sp.chenqing",
        # shiji-yan-jiangqin 票 01：蒋钦【俭衣】的 MOVE_AFTER 簿记条件关于"有防具牌进弃牌堆"
        # （不关于持有者）；TURN_END 条件自校「不是自己的回合」。理由见上表。
        "hero.jiangqin.jianyi",
    }, "豁免表增删必须同步本条（只许登记经过裁定的『不关于我』条件）"
    for skill_id, reason in EXEMPT_OWNER_SELF_CHECK.items():
        assert reason.strip(), f"{skill_id} 的豁免理由不能为空"
        assert skill_id in CATALOG, f"{skill_id} 不在 CATALOG 里"
        assert any(hook.condition is not None for hook in CATALOG[skill_id].hooks), (
            f"{skill_id} 没有带条件的钩子，不该出现在豁免表"
        )


def test_every_conditional_hook_goes_false_when_the_owner_is_someone_else() -> None:
    """**"关于我"的钩子条件必须自校持有者**（票 13 §要做什么 4 的机械检查）。

    逐条：先证明"我是持有者"时条件为真（正面对照，防"恒假的假绿"），再把
    ``frame.data[MATCH_OWNER_KEY]`` 换成**别人**（座位 2）⇒ 条件必须为假。
    覆盖断言 = 正表 ∪ 豁免表 恰等于全部带条件的钩子：漏写一条同型钩子的探针就红。
    """
    probes = _owner_probes(_probe_state())
    discovered = _conditional_hook_skills()

    assert discovered == set(probes) | set(EXEMPT_OWNER_SELF_CHECK), (
        "有带条件的钩子既不在正表、也不在豁免表里（漏写探针）："
        f"{sorted(discovered - set(probes) - set(EXEMPT_OWNER_SELF_CHECK))}"
    )

    for skill_id, frames in probes.items():
        hooks = [hook for hook in CATALOG[skill_id].hooks if hook.condition is not None]
        assert len(hooks) == len(frames), (
            f"{skill_id} 的带条件钩子 {len(hooks)} 条，探针给了 {len(frames)} 帧"
            "（每条带条件钩子都要有一段正 / 反断言）"
        )
        for index, (hook, frame) in enumerate(zip(hooks, frames)):
            host = _HookHost(_probe_state_for(skill_id, index))
            condition = hook.condition

            frame.data[MATCH_OWNER_KEY] = ME
            assert condition(host, frame) is True, (
                f"{skill_id}：持有者是自己时条件必须成立（正面对照，否则负断言是假绿）"
            )
            frame.data[MATCH_OWNER_KEY] = OTHER
            assert condition(host, frame) is False, (
                f"{skill_id}：持有者换成别人后条件仍成立 ⇒ 触发条件没自校持有者"
            )


def test_the_kuanggu_distance_snapshots_are_forced_bookkeeping_hooks() -> None:
    """票 15：两版【狂骨】的 ``DAMAGE_TAKE`` 距离快照只是簿记，不算一次发动。

    快照仍要跑（写帧私有距离，供 ``DAMAGE_AFTER_DEAL`` 读），所以必须
    ``forced=True``（``bookkeeping`` 的形状约束：强制的 handler 段）；真正的回复 / 询问段
    不标簿记，否则连那一次发动 / 公告都会被吞掉。
    """
    for skill_id in ("hero.weiyan.kuanggu", "hero.jie_weiyan_mobile.kuanggu"):
        hooks = CATALOG[skill_id].hooks
        snapshots = [hook for hook in hooks if hook.timing is Timing.DAMAGE_TAKE]
        assert len(snapshots) == 1, f"{skill_id} 应恰有一条 DAMAGE_TAKE 快照钩子"
        snapshot = snapshots[0]
        assert snapshot.forced is True, f"{skill_id} 的距离快照不问是否发动"
        assert snapshot.bookkeeping is True, (
            f"{skill_id} 的距离快照只写帧私有状态 ⇒ 必须声明 bookkeeping=True"
            "（不进『先结哪一条』的面，也不写发动事实）"
        )
        assert snapshot.condition is not None, f"{skill_id} 的快照仍按『这次伤害由我造成』过滤"
        deals = [hook for hook in hooks if hook.timing is Timing.DAMAGE_AFTER_DEAL]
        assert deals and all(hook.bookkeeping is False for hook in deals), (
            f"{skill_id} 的造伤后段是真效果，不许标成簿记"
        )


# ---------------------------------------------------------------------------
# W6-01：零步技能登记成**模块级** ``SkillFlow``，且仍走旧候选路径
# ---------------------------------------------------------------------------

# ``ZERO_STEP_SKILL_IDS`` 由 ``SKILL_SHAPE`` 派生（定义在下面那张表之后，W6-07 / 评审 J7）：
# 手抄第二份名单只会与形态表漂移，而"零步技能"本来就等于 ``SKILL_SHAPE`` 里那一格。


def test_the_seven_zero_step_skills_are_registered_flows_with_no_steps():
    """19 条零步技能（M6 票 01 加【裸衣】、票 02 加【集智】、票 03 加【克己】/【苦肉】、
    票 06 加界【克己】、票 07 加界【闭月】、票 10 加界【谦逊】、票 11 加界【博图】、
    票 14 加界【奸雄】/界【裸衣】）：
    ``flow_for`` 非空、``steps == ()``、``preactivated`` 仍 ``False``。

    这条钉的是 W6-01 的**执行路径统一**判据（spec §7）：迁移只把 ``Hook(handler=…)``
    换成 ``Hook(flow=…)``，不翻预发动开关（Q5=A）——界面 / 候选 / 记录流因此一行不改。
    ``flow_for`` 读 :data:`~sgs.skills.preactivation.FLOWS`（由 ``CATALOG`` 的钩子派生），
    故"非 ``None``"同时证明该流水线已被某条 ``Hook`` 登记（不是模块级死常量）。
    """
    for skill_id in ZERO_STEP_SKILL_IDS:
        flow = flow_for(skill_id)
        assert flow is not None, f"{skill_id} 没有登记流水线（W6-01 迁移漏了？）"
        assert flow.steps == (), f"{skill_id} 是零步技能，流水线不该有步骤"
        assert CATALOG[skill_id].preactivated is False, (
            f"{skill_id} 只统一执行路径，不翻预发动（spec Q5=A）"
        )


# ---------------------------------------------------------------------------
# W6-04：68 条技能的**形态**分类（静态表 + 全量覆盖）
#
# 形态是**读法**：`SkillDef` 上没有 shape 字段，也不该有。形态由既有声明读出来
# （`locked` / `hooks` / `modifiers` / `seams` / `flow_for` / `deck_arrange` /
# `rejudge_capable`），这张表把那次阅读机械化钉住：新增 / 删除技能时先缺键 / 多键变红，
# 逼出一次重新分类。**不要**把这张表与 `SKILL_FILES` 混用——后者是 32 条启用技能 →
# 点名它的族级单测文件（票 14），语义不同。
# ---------------------------------------------------------------------------

SKILL_SHAPE: dict[str, str] = {
    # yijiang-2012-zhonghui 票 01：一将成名-2012·钟会三条——
    # 【权计】= 受伤后钩子（`per_point`）+ **零步**流水线（"摸一张 → 问一张手牌 → 放上武将
    # 牌"的段机住 effect：那一步的候选依赖刚摸的牌，清单渲不出来）⇒ 机械判据落「零步技能」
    # （与【奸雄】【闭月】同格）；
    # 【自立】= 觉醒技（准备阶段钩子 + 零步流水线）⇒ 「觉醒技」；
    # ☆【排异】= A 族主动技，但流水线是**零步**（两问都住 effect：武将牌上的牌只有
    # `heroPick` 弹窗渲得出来）⇒ 机械判据落「零步技能」（与【业炎】【乱武】【慧识】同格）。
    # mou-gong-neng-zhangliao-guanyu 票 01：谋张辽【突袭】（`MOVE_AFTER` 钩子 + 一步选牌
    # 流水线 + 手写选座）与【登锋】（`PHASE_PREPARE` 钩子 + 三步流水线）⇒ 都是「触发技能」。
    "hero.mou_zhangliao.tuxi": "触发技能",
    "hero.mou_zhangliao.dengfeng": "触发技能",
    # 谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）：【武圣】是**转化**（声明了
    # `virtual_type_ids`）⇒ 落「转化技」格（与【双雄】同姿态：转化是主格，阶段钩子只是
    # 它的执行形状）；【义绝】= 锁定技 + 三条强制钩子、没有流水线 ⇒ 按类型单列「锁定技」格。
    "hero.mou_guanyu.wusheng": "转化技",
    "hero.mou_guanyu.yijue": "锁定技",
    # sp6-quyi 票 01：SP武将组6·麹义两条（都是锁定技、零询问面、无流水线）。
    "hero.quyi.fuqi": "锁定技",
    "hero.quyi.jiaozi": "锁定技",
    # sp2-zhugeke 票 01：SP武将组2·移动版·诸葛恪移动版两条——
    # 【傲才】= 需要牌窗口的**提供者**（只有一条 `CANDIDATES`，没有流水线 / 钩子）⇒ 与
    # 【八卦阵】同格「候选提供者」；【黩武】= A 族流水线（座位步）+ `NEAR_DEATH_AFTER`
    # 强制钩子 ⇒ 与【武翊】/【舌剑】同格「触发技能」。
    "hero.zhugeke_mobile.aocai": "候选提供者",
    "hero.zhugeke_mobile.duwu": "触发技能",
    "hero.zhong_hui.quanji": "零步技能",
    "hero.zhong_hui.zili": "觉醒技",
    "hero.zhong_hui.paiyi": "零步技能",
    # 界一将成名-2012·界钟会（同票 02）：【权计】两个触发面（出牌阶段结束时 / 受伤后）+
    # 零步流水线 ⇒ 「零步技能」；【自立】⇒ 「觉醒技」；☆【排异】⇒ 「零步技能」。
    "hero.jie_zhong_hui.quanji": "零步技能",
    "hero.jie_zhong_hui.zili": "觉醒技",
    "hero.jie_zhong_hui.paiyi": "零步技能",
    # 一将成名-2012·荀攸：奇策 = A 族主动技 + 一步牌名流水线；智愚 = DAMAGE_AFTER_TAKE
    # 钩子 + **零步**流水线（摸牌 → 展示 → 弃牌全在 effect 里手写）⇒ 零步技能格。
    "hero.xunyou.qice": "主动技能",
    "hero.xunyou.zhiyu": "零步技能",
    # huangfusong 票 01：皇甫嵩【讨乱】= 一条 ``Hook(JUDGE_CARD_EFFECT)`` + 一步选项流水线
    # ⇒ 「触发技能」；【势击】= 一条 ``Hook(DAMAGE_DEAL)`` + **零步**流水线 ⇒ 「零步技能」。
    "hero.huangfusong.taoluan": "触发技能",
    "hero.huangfusong.shiji": "零步技能",
    # 【整军】= 两条钩子（出牌阶段开始 / 弃牌阶段结束）+ 一步选项流水线 ⇒ 「触发技能」。
    "hero.huangfusong.zhengjun": "触发技能",
    # zhujun 票 02：整肃的两条**标记自身效果**（`carrier = MARKER`、手写强制钩子、无流水线）
    # ⇒ 「多轮技能」格（与界徐盛【破军】的归还段同一形态）。
    "hero.huangfusong.zhengjun_mark": "多轮技能",
    # shiji-yong-shenmachao 票 01：神马超三条——【驭雳】= 锁定技 + 两个强制钩子（无流水线）
    # ⇒ 按**类型**列「锁定技」格；【霆威】= 钩子 + **零步**流水线（段机住 effect）⇒ 「零步
    # 技能」（与界马超【铁骑】同一格）；【寂灭】= 钩子 + 一步座位流水线 ⇒ 「触发技能」。
    "hero.shen_machao.yuli": "锁定技",
    "hero.shen_machao.tingwei": "零步技能",
    "hero.shen_machao.jimie": "触发技能",
    # 背水批·票 01：陈武董袭两条——【毅烈】= 钩子（出牌阶段开始时）+ 一步选项流水线
    # （关键词「背水」的首个载体）⇒ 「触发技能」；【奋命】= A 族主动技（一步座位流水线）。
    "hero.chenwu_dongxi.yilie": "触发技能",
    "hero.chenwu_dongxi.fenming": "主动技能",
    # 背水批·票 02：谋田豫【震袭】= 钩子 + **零步**流水线（段机住 effect）⇒ 「零步技能」
    # （与【霆威】同一格）；票 03 的【扬师】= 锁定技 + 强制伤害后钩子（无流水线）⇒「锁定技」格
    # （与【耀武】同一格）。
    "hero.mou_tianyu.zhenxi": "零步技能",
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】= A 族主动技（两档预发动 + 阶段起点强制钩子 + 提供者）
    # ⇒ 与标 / 界【仁德】同格「主动技能」；【激将】= 钩子 + 手写段机 ⇒「触发技能」。
    "hero.mou_liubei.rende": "触发技能",
    "hero.mou_liubei.jijiang": "多轮技能",
    # 票 03：【章武】= 锁定技 + 两条 `DEATH_AFTER` 强制钩子 + 三个连续型修饰器 + **声明了
    # `virtual_type_ids`**（颜色句的转化半）⇒ 按机械判据落「转化技」格（与【武神】同姿态：
    # 锁定 + 转化并存时，一技一格取转化那一格）。
    "hero.mou_liubei.zhangwu": "转化技",
    "hero.mou_tianyu.yangshi": "锁定技",
    "hero.zhujun.houfeng_mark": "多轮技能",
    # zhujun 票 01：朱儁三技——【佯解】= A 族主动技（一步座位流水线、无钩子）；
    # 【拒降】= 钩子 + 零步流水线；【厚俸】= 出牌阶段开始钩子 + 一步选项流水线。
    "hero.zhujun.yanjie": "主动技能",
    # yijiang-2011-chengong-masu 票 01：陈宫【明策】（A 族 + 两步预发动流水线、无钩子）/
    # 【智迟】（锁定技 + 伤害后强制钩子 + EFFECTIVENESS 修饰器，无流水线）。
    "hero.chengong.mingce": "主动技能",
    "hero.chengong.zhichi": "锁定技",
    # yijiang-2011-chengong-masu 票 02：马谡【散谣】（A 族 + 两步流水线）/【制蛮】（手写
    # 伤害时钩子、无流水线 ⇒ 多轮技能格）。
    "hero.masu.sanyao": "主动技能",
    # yijiang-2011-caozhi 票 01 / 02（用户 2026-12-16 签 G1–G12）：曹植移动版 / 界曹植移动版。
    # 【落英】= 手写 `MOVE_AFTER` 钩子（无流水线、一次触发选任意张）⇒ 「多轮技能」格；
    # 【酒诗】= A 族主动入口 + ② 钩子 + 濒死提供者（零步流水线）⇒ 与【傲才】同格
    # 「候选提供者」（`providers` 那一轮扣掉 flow-backed 主动技与「触发技能」，本技能
    # 的 steps 是 () ⇒ 不命中那两条）；【成章】= 觉醒技。
    "hero.caozhi_mobile.luoying": "多轮技能",
    "hero.jie_caozhi_mobile.luoying": "多轮技能",
    "hero.caozhi_mobile.jiushi": "候选提供者",
    "hero.jie_caozhi_mobile.jiushi": "候选提供者",
    "hero.jie_caozhi_mobile.chengzhang": "觉醒技",
    "hero.masu.zhiman": "多轮技能",
    "hero.zhujun.jujiang": "零步技能",
    "hero.zhujun.houfeng": "触发技能",
    # shiji-yan-shenjiangwei 票 01：神姜维四技。
    #  - 【星魂】= A 族主动技 + `deck_arrange`（两行交换规格）⇒ 按**排列规格**列「排列技能」
    #    格（机械谓词 = `definition.deck_arrange is not None`；它的流水线是零步，故下面那条
    #    "零步技能"的机械谓词要把"带排列规格"的扣掉，一格一技）；
    #  - 【天涛】= 锁定技 + 结束阶段阶段体（零步流水线，不问是否发动）⇒ 按**类型**列「锁定技」；
    #  - 【神霈】= 限定技 + 濒死两条钩子（簿记段 + 零步流水线）⇒ 「零步技能」；
    #  - ☆【回天】= 两条帧外钩子（`TURN_END` 零步流水线 + `ROUND_START` 强制致死）⇒ 「零步技能」。
    "hero.shen_jiangwei.xinghun": "排列技能",
    "hero.shen_jiangwei.tiantao": "锁定技",
    "hero.shen_jiangwei.shenpei": "零步技能",
    "hero.shen_jiangwei.huitian": "零步技能",
    # shiji-yan-jiangqin 票 01：蒋钦两技。
    #  - 【尚义】= A 族主动技 + 两步流水线（弃牌 → 选座）⇒ 「主动技能」；
    #  - 【俭衣】= 锁定技 + TURN_END 强制钩子 + MOVE_AFTER 簿记钩子（无流水线）⇒ 「锁定技」。
    "hero.jiangqin.shangyi": "主动技能",
    "hero.jiangqin.jianyi": "锁定技",
    # 主动技能 6（出牌阶段主动发动：有 SkillFlow、无钩子 / 接缝）
    "hero.sunquan.zhiheng": "主动技能",
    "hero.huanggai.kurou": "零步技能",
    "hero.liubei.rende": "主动技能",
    "hero.zhouyu.fanjian": "主动技能",
    "hero.huatuo.qingnang": "主动技能",
    "hero.diaochan.lijian": "主动技能",
    "hero.sunshangxiang.jieyin": "主动技能",
    "hero.jie_guanyu.yijue": "主动技能",
    # huo-taishici-xunyu 票 01：太史慈【天义】是"选目标 → 拼点 → 落位"的主动技
    "hero.taishici.tianyi": "主动技能",
    # huo-taishici-xunyu 票 02：荀彧【驱虎】= 主动技；【节命】= 逐点触发的钩子 + 座位步
    "hero.xunyu.quhu": "主动技能",
    "hero.xunyu.jieming": "触发技能",
    # M6 票 08：界【反间】是两步主动技（手牌 → 目标；提交点里目标二选一）
    "hero.jie_zhouyu.fanjian": "主动技能",
    # M6 票 16：界【仁德】是两步主动技（给任意张 → 本阶段未给过的角色），另有
    # 提交点里的"视为使用一张基本牌"后续询问。
    "hero.jie_liubei.rende": "主动技能",
    # M6 票 10：界【谦逊】= 零步（生效时把所有手牌置于武将牌上）
    "hero.jie_luxun.qianxun": "零步技能",
    # M6 票 06 的两条 ☆ 派生技能（觉醒后才存在的出牌阶段主动技）
    "hero.jie_xushu.jianyan": "主动技能",
    "hero.jie_lvmeng.gongxin": "主动技能",
    # 触发技能 6（钩子 / 接缝驱动的非零步流水线；M6 票 01 的【突袭】是阶段体 + 座位步）
    "hero.simayi.fankui": "触发技能",
    "hero.daqiao.liuli": "触发技能",
    "hero.zhangliao.tuxi": "触发技能",
    "hero.huangyueying.jizhi": "零步技能",
    # M6 票 08：界【集智】= 零步（摸一张 + 提交点里的可选弃置）
    "hero.jie_huangyueying.jizhi": "零步技能",
    # M6 票 08：界【清俭】= 触发技能（MOVE_AFTER 钩子 + 两步流水线）
    "hero.jie_xiahoudun.qingjian": "触发技能",
    # bug-batch 2026q4 票 03：界【遗计】从手写多轮改成**预发动流水线**（伤害后钩子 +
    # 选项 / 两轮「选牌 → 选人」）⇒ 落「触发技能」格（钩子 + 非零步流水线）。
    "hero.jie_guojia.yiji": "触发技能",
    # M6 票 14：界【反馈】共用【反馈】的一步流水线；界【突袭】是阶段体 + 座位步
    "hero.jie_simayi.fankui": "触发技能",
    "hero.jie_zhangliao.tuxi": "触发技能",
    "equip.green_dragon_blade": "触发技能",
    "equip.axe": "触发技能",
    "equip.qilin_bow": "触发技能",
    # feng-xiahouyuan 票 01：夏侯渊【神速】= 帧外时机（回合开始时）钩子 + 一步选项
    "hero.xiahouyuan.shensu": "触发技能",
    # jie-feng-batch2 票 01：界版是**零步流水线**（多选面住在 effect 里），故落「零步技能」格。
    "hero.jie_xiahouyuan_mobile.shensu": "零步技能",
    # jie-feng-batch2 票 02：界张角三条（雷击 = 触发；鬼道 = 能力位；黄天 = 主动）。
    "hero.jie_zhangjiao_mobile.leiji": "触发技能",
    "hero.jie_zhangjiao_mobile.guidao": "能力位",
    "hero.jie_zhangjiao_mobile.huangtian": "主动技能",
    # sp8-liuyan 票 01：刘焉【图射】（`USE_AFTER_DESIGNATE_TARGET` 钩子 + 零步流水线）。
    "hero.liuyan.tushe": "零步技能",
    # sp8-liuyan 票 04：【立牧】从"零步 + 手写选牌"改成**一步选牌**（方片牌的花色白名单）
    # ⇒ A 族 + 非空流水线 = 「主动技能」（与【国色】同一次统一）。
    "hero.liuyan.limu": "主动技能",
    # sp8-luzhi 票 01：鲁芝【清忠】（两个帧外时机钩子 + 零步流水线）⇒ 「零步技能」格；
    # 【卫境】（A 族 + 一条座位步流水线 + 提供者面）⇒ 机械谓词落「主动技能」格
    # （提供者只扣 `flow-backed` 之外的，见 `test_every_shape_has_the_documented_count_and_members`）。
    "hero.lu_zhi.qingzhong": "零步技能",
    "hero.lu_zhi.weijing": "主动技能",
    # sp12-wangyuanji 票 01：王元姬四条——
    # 【谦冲】= 锁定技（派生源 + 「出牌阶段开始时」的选项步 + 两条修饰器）⇒ 「锁定技」格
    # （与【崩坏】同一姿态：锁定 + 非空流水线，锁定按**类型**单列一格）；
    # 【尚俭】= 锁定技（三条钩子、没有流水线）⇒ 「锁定技」格；
    # ☆【帷幕】= 锁定技（纯 `TARGET_POOL` 修饰器）⇒ 「锁定技」格；
    # ☆【明哲】= D 族【明哲】的 `MoveAfterSkill` 零步流水线（`steps=()`）⇒ 「零步技能」格。
    "hero.wangyuanji.qianchong": "锁定技",
    "hero.wangyuanji.shangjian": "锁定技",
    "hero.wangyuanji.weimu": "锁定技",
    "hero.wangyuanji.mingzhe": "零步技能",
    # bingshi-jie 票 01：势赵云【武翊】= A 族 + 一条座位步流水线，但同一条声明还带三条
    # 强制钩子（计数 / 手牌回填）⇒ 机械谓词与界【渐营】同形，落「触发技能」格（一格一技）。
    "hero.shi_zhaoyun.wuyi": "触发技能",
    # 【摧锋】= 四条钩子 + **零步**流水线（目标由回合角色定死，没有步骤）⇒ 「零步技能」格。
    "hero.shi_zhaoyun.cuifeng": "零步技能",
    # bingshi-jie-lu-yusheng 票 01：势陆郁生【润微】= A 族 + 一条张数步流水线，但同一条声明
    # 还带三条钩子（获得掩码 / 阶段末 / 回合初）⇒ 与【武翊】同形，落「触发技能」格。
    "hero.shi_lu_yusheng.runwei": "触发技能",
    # 【霜怀】= `DAMAGE_TAKE` 钩子 + 一步选项流水线 ⇒ 「触发技能」格。
    "hero.shi_lu_yusheng.shuanghuai": "触发技能",
    # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾三条——
    # 【屯田】= A 族蓄力技、**零步**流水线 + 两条强制钩子（失去牌 / 回合开始）⇒ 零步格；
    # 【凿险】= 锁定技 + 消耗蓄力点接缝、没有流水线 ⇒ 锁定技格；
    # 【急袭】= TURN_END 触发 + **零步**流水线 + USE_ON_USE 簿记钩子 ⇒ 零步格。
    "hero.shi_dengai.tuntian": "零步技能",
    "hero.shi_dengai.zaoxian": "锁定技",
    "hero.shi_dengai.jixi": "零步技能",
    # 零步技能 12（SkillFlow(steps=())；执行路径统一，preactivated 不翻）
    "hero.luxun.lianying": "零步技能",
    "hero.sunshangxiang.xiaoji": "零步技能",
    "hero.caocao.jianxiong": "零步技能",
    "hero.guojia.tiandu": "零步技能",
    "hero.lvmeng.keji": "零步技能",
    "hero.zhouyu.yingzi": "零步技能",
    "hero.diaochan.biyue": "零步技能",
    "hero.machao.tieqi": "零步技能",
    "hero.xuchu.luoyi": "零步技能",
    "hero.jie_zhangfei.tishen": "零步技能",
    "hero.jie_lvmeng.keji": "零步技能",
    # M6 票 11：界【博图】是**回合结束时**的零步技（压一个额外回合进待执行栈）
    "hero.jie_lvmeng.botu": "零步技能",
    # M6 票 14：界【奸雄】（拿牌 + 摸一张）与界【裸衣】（亮三张 → 拿 → 跨回合 +1）零步
    "hero.jie_caocao.jianxiong": "零步技能",
    "hero.jie_xuchu.luoyi": "零步技能",
    # M6 票 15：界【天妒】与标准版共用同一条零步流水线；界【忘隙】是手写回调
    #（摸两张 → 从这两张里挑一张交给该角色），按"手写钩子"归「多轮技能」格。
    "hero.jie_guojia.tiandu": "零步技能",
    "hero.jie_lidian.wangxi": "多轮技能",
    # M6 票 16：界【涯角】是手写的"亮牌 → 类别分叉 → 给谁 / 弃谁的"多轮（无 SkillFlow）。
    "hero.jie_zhaoyun.yajiao": "多轮技能",
    # 排列技能 2（deck_arrange + Arrange 步；M6 票 15 加固定切分 2 / 2 的【恂恂】）
    "hero.zhugeliang.guanxing": "排列技能",
    "hero.jie_lidian.xunxun": "排列技能",
    # 火包 OL：七星用两行交换的排列面（deck_arrange + Arrange 步），狂风 / 大雾是带流水线
    # 的触发技（阶段体时机 + 两条强制钩子）。
    "hero.shen_zhugeliang.qixing": "排列技能",
    "hero.shen_zhugeliang.kuangfeng": "触发技能",
    "hero.shen_zhugeliang.dawu": "触发技能",
    # M6 票 16：界【观星】张数按存活数 3 / 5，且准备 / 结束两个时机各挂一条同名的排列流。
    "hero.jie_zhugeliang.guanxing": "排列技能",
    # M6 票 17：界·吴。界制衡（单步清单）/ 界苦肉（一步成本）/ 界结姻（目标步 + 提交点手写
    # 询问）都是主动技能；界流离（钩子 + 两步清单）是触发技能；界救援 / 界国色 / 界枭姬
    # 是零步技能；界诈降是锁定技（两条钩子 + 两个修饰器）。
    "hero.jie_sunquan.zhiheng": "主动技能",
    # qunying 票 01：群英包·「锋势」陆逊。【谦逊】= A 族 + 流水线（票 03b 起三步：选代价 →
    # 选效果 → FlowBranch 的作用②两步）+ 提交点段机；【连营】= 锁定技 + 三条 MOVE_AFTER
    # 强制钩子 + 兑现钩子 + 两个修饰器（同界【诈降】那格）。
    "hero.qunying_luxun.qianxun": "主动技能",
    "hero.qunying_luxun.lianying": "锁定技",
    # qunying 票 05：群英包·「锋势」祢衡。【舌剑】= A 族流水线（一步选牌）+ 两条强制钩子
    # （成为目标后打「无视防具」标签 / 使用结算结束后清标记）+ 一个提供者与一条跨座位
    # `CANDIDATES` ⇒ 机械谓词（非空流水线 + 钩子）落**触发技能**格（同界【渐营】/【武翊】）；
    # 【狂才】= `PHASE_FINISH` 钩子 + 两步选项流水线（声明项 → 声明值）+ 手写主体。
    "hero.qunying_niheng.shejian": "触发技能",
    "hero.qunying_niheng.kuangcai": "触发技能",
    "hero.jie_sunquan.jiuyuan": "零步技能",
    "hero.jie_huanggai.kurou": "主动技能",
    "hero.jie_huanggai.zhaxiang": "锁定技",
    # sp8-liuyan 票 04：【国色】从"零步 + 手写问答"改成**三步**（选项 → 方块牌 → 目标）
    # ⇒ 「主动技能」；与【立牧】同一次统一到预发动入口。
    "hero.jie_daqiao.guose": "主动技能",
    "hero.jie_daqiao.liuli": "触发技能",
    "hero.jie_sunshangxiang.jieyin": "主动技能",
    "hero.jie_sunshangxiang.xiaoji": "零步技能",
    # M6 票 18：界华佗【除疠】（座位步 + 提交点里逐名选牌）/ 界华雄【势斩】（一步座位 +
    # 次数由提交点自己数）都是主动技能；界吕布【利驭】/ 界公孙瓒【趫猛】是"钩子 + 一步
    # 选牌流水线"的触发技能；界吕布【无双】/ 界华雄【耀武】/ 界公孙瓒【义从】是锁定技；
    # 界华佗【急救】与标准版逐字相同（同一条转化声明）。
    "hero.jie_huatuo.chuli": "主动技能",
    "hero.jie_huaxiong.shizhan": "主动技能",
    "hero.jie_lvbu.liyu": "触发技能",
    "hero.jie_gongsunzan.qiaomeng": "触发技能",
    "hero.jie_lvbu.wushuang": "锁定技",
    "hero.jie_huaxiong.yaowu": "锁定技",
    # 风包魏延【狂骨】（feng-weiyan 票 01）：锁定 + 造伤后逐点 + 手写回调（无 SkillFlow）。
    "hero.weiyan.kuanggu": "锁定技",
    "hero.jie_gongsunzan.yicong": "锁定技",
    "hero.jie_huatuo.jijiu": "转化技",
    # 多轮技能 12（手写帧内游标循环；flow_for is None；M6 票 01 的【刚烈】= 判定 → 选项 → 选牌，
    # 票 02 的【洛神】= 可重复判定循环；票 15 的界【遗计】曾在此格，bug-batch 2026q4 票 03
    # 起迁成预发动流水线 ⇒ 移入「触发技能」格）
    "hero.guojia.yiji": "多轮技能",
    "hero.xiahoudun.ganglie": "多轮技能",
    # M6 票 08：界【刚烈】是判定 → 红 / 黑分叉的手写多轮（与标准版整句重写）
    "hero.jie_xiahoudun.ganglie": "多轮技能",
    "hero.zhenji.luoshen": "多轮技能",
    # M6 票 09：界【洛神】与标准版共用同一条手写多轮循环（差别只在获得牌的标签）
    "hero.jie_zhenji.luoshen": "多轮技能",
    "hero.jie_machao.tieqi": "多轮技能",
    # M6 票 10：界【连营】= 手写的逐座选人循环（X 名角色各摸一张）
    "hero.jie_luxun.lianying": "多轮技能",
    # M6 票 06：觉醒族的【诛害】是"其他角色的结束阶段"的触发技（目标在帧里给定）
    "hero.jie_xushu.zhuhai": "触发技能",
    # M6 票 06 的两条觉醒技（强制发动 + 一次性转变）
    "hero.jie_xushu.qianxue": "觉醒技",
    "hero.jie_lvmeng.qinxue": "觉醒技",
    # M6 票 07：界甘宁 / 界貂蝉
    "hero.jie_ganning.qixi": "转化技",
    "hero.jie_ganning.fenwei": "多轮技能",
    "hero.jie_diaochan.lijian": "主动技能",
    "hero.jie_diaochan.biyue": "零步技能",
    "equip.ice_sword": "多轮技能",
    "equip.double_sword": "多轮技能",
    # huo-wolong-yanliang 票 01：火包·OL 卧龙诸葛
    #   八阵 = 锁定技（"视为装备"是连续型条件，只往别人的【闪】窗口补候选，没有询问）；
    #   火计 / 看破 = 转化声明（单源、`CANDIDATES` 注入，没有"是否发动"那一问）。
    "hero.wolong_zhugeliang.bazhen": "锁定技",
    "hero.wolong_zhugeliang.huoji": "转化技",
    "hero.wolong_zhugeliang.kanpo": "转化技",
    # 双雄 = 阶段体（`PHASE_DRAW`）+ 一条 `CANDIDATES`（本回合的颜色转化）；机械判据按
    # "声明了 `virtual_type_ids`"落「转化技」格（与【连环】同一姿态：转化那一半与钩子共存）。
    "hero.yanliang_wenchou.shuangxiong": "转化技",
    # jie-huo-yanliang 票 01：界版的机械判据同形（阶段体 + `virtual_type_ids=("duel",)` +
    # 两条新钩子）⇒ 仍落「转化技」格（转化是主格，触发段只是它的一条随身钩子）。
    "hero.jie_yanliang_wenchou_mobile.shuangxiong": "转化技",
    # lin-batch 票 03：神话再临·林包·移动版徐晃【断粮】= 单源转化（`CANDIDATES`）+ ② 的
    # `DISTANCE_LIMIT` 修饰器（额定距离 1 → 2，同一张武将牌上的连续型效果）。
    "hero.xuhuang_mobile.duanliang": "转化技",
    # 锁定技 22（locked=True，含带目标池 / 修饰器的锁定技；M5-01a 的 4 件军争装备占位）
    "equip.crossbow": "锁定技",
    "equip.qinggang_sword": "锁定技",
    "equip.renwang_shield": "锁定技",
    "equip.chitu": "锁定技",
    "equip.jueying": "锁定技",
    "equip.dilu": "锁定技",
    "equip.zhuahuang_feidian": "锁定技",
    "equip.dawan": "锁定技",
    "equip.zixing": "锁定技",
    "equip.silver_lion": "锁定技",
    "equip.vine_armor": "锁定技",
    "equip.ancient_scimitar": "锁定技",
    "equip.hualiu": "锁定技",
    "hero.zhugeliang.kongcheng": "锁定技",
    # M6 票 16：界【空城】与标准版逐字相同（同一个目标池谓词）。
    "hero.jie_zhugeliang.kongcheng": "锁定技",
    "hero.luxun.qianxun": "锁定技",
    # yijiang-2014-round3 票 01：一将成名-2014 吴懿【奔袭】（锁定技 + 五条纯修饰器、零询问）
    "hero.wuyi.benxi": "锁定技",
    # yijiang-2014-round3 票 03：曹真移动版【司敌】——机械谓词取的是 `flow_for` 的第一条
    # （① 的零步流水线）⇒ 归「零步技能」格；② 的一步流水线（选一张「司敌」牌）是同一
    # 声明上的第二个入口，不改变这一格的机械读法。
    "hero.caozhen_mobile.sidi": "零步技能",
    "hero.lvbu.wushuang": "锁定技",
    "hero.sunquan.jiuyuan": "锁定技",
    "hero.machao.mashu": "锁定技",
    "hero.jie_machao.mashu": "锁定技",
    "hero.zhangfei.paoxiao": "锁定技",
    "hero.jie_zhangfei.paoxiao": "锁定技",
    "hero.huangyueying.qicai": "锁定技",
    # M6 票 08：界【英姿】/ 界【奇才】都是锁定技（牌面写"锁定技"）
    "hero.jie_zhouyu.yingzi": "锁定技",
    "hero.jie_huangyueying.qicai": "锁定技",
    # 转化技 7（virtual_type_ids 的 CANDIDATES）
    "hero.guanyu.wusheng": "转化技",
    "hero.zhaoyun.longdan": "转化技",
    # M6 票 16：界【龙胆】沿用标准版两条声明并追加 酒↔桃 两向（同一技能 id）。
    "hero.jie_zhaoyun.longdan": "转化技",
    "hero.daqiao.guose": "转化技",
    "hero.huatuo.jijiu": "转化技",
    "hero.zhenji.qingguo": "转化技",
    "hero.ganning.qixi": "转化技",
    # M6 票 09：界【倾国】与标准版逐字相同（同一条 ConversionSkill 声明）
    "hero.jie_zhenji.qingguo": "转化技",
    "hero.jie_guanyu.wusheng": "转化技",
    "equip.serpent_spear": "转化技",
    "equip.vermilion_feather_fan": "零步技能",
    # 票 04：神关羽【武神】= 锁定转化（红桃手牌当普通【杀】）；【武魂】= 锁定触发（标记 / 死亡时）
    "hero.shen_guanyu_mobile.wushen": "转化技",
    "hero.shen_guanyu_mobile.wuhun": "锁定技",
    # 票 01：神吕蒙移动版【涉猎】= 阶段体零步（亮五张 + 手写选牌）；【攻心】= 主动技
    # （与界吕蒙 ☆攻心共用同一条流水线）
    "hero.shen_lvmeng_mobile.shelie": "零步技能",
    "hero.shen_lvmeng_mobile.gongxin": "主动技能",
    # 自制包·韬·刘备自制版【义起】= 主动技能（A 族第一条限定技；观看步 + 类型步）
    "hero.tao_liubei.yiqi": "主动技能",
    # 能力位 2（rejudge_capable，没有对持有者的询问）；M6 票 14 加界【鬼才】
    "hero.simayi.guicai": "能力位",
    # feng-zhangjiao 票 01：张角移动版 = 触发技（雷击）/ 能力位（鬼道）/ 主动技能（黄天，
    # 主公技的跨座位注入 —— 候选进**别座位**的出牌阶段）
    "hero.zhangjiao_mobile.leiji": "触发技能",
    "hero.zhangjiao_mobile.guidao": "能力位",
    "hero.zhangjiao_mobile.huangtian": "主动技能",
    # huo-dianwei-mobile 票 01：火包移动版典韦【强袭】= 一步选项步 + 手写主体（主动技能格）
    "hero.dianwei_mobile.qiangxi": "主动技能",
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】——与标版**同一个段机**（一步选项步 + 手写
    # 主体，只换逐目标记账）⇒ 与源技能同格「主动技能」。
    "hero.jie_dianwei_mobile.qiangxi": "主动技能",
    # jie-huo-pangde 票 01：界庞德移动版【马术】= 纯修饰器（锁定技格）；【鞬出】= 逐目标
    # **手写**段机（无流水线：帧标签 + 搬牌），与【谋溃】同格「多轮技能」。
    "hero.jie_pangde_mobile.mashu": "锁定技",
    "hero.jie_pangde_mobile.jianding": "多轮技能",
    # huo-mobile-batch 票 01：火包移动版庞德【马术】= 纯修饰器（锁定技格）；
    # 【猛进】= 一步选牌流水线 + 接缝（触发技能格）
    "hero.pangde_mobile.mashu": "锁定技",
    "hero.pangde_mobile.mengjin": "触发技能",
    # huo-mobile-batch 票 02：庞统【连环】= 单源转化（转化技格）；
    # 【涅槃】= 零步流水线（限定技 + 濒死钩子，按"零步技能"格）
    "hero.pangtong_mobile.lianhuan": "转化技",
    "hero.pangtong_mobile.niepan": "零步技能",
    # huo-mobile-batch 票 03：袁绍【乱击】= 两张同花色手牌的转化（转化技格）；
    # 【血裔】= 纯修饰器 + 锁定（锁定技格）
    "hero.yuanshao_mobile.luanji": "转化技",
    "hero.yuanshao_mobile.xueyi": "锁定技",
    "hero.jie_simayi.guicai": "能力位",
    # zhugejin-sp-mou 票 05：诸葛瑾【缓释】= 改判窗口的 SUBJECT 档（无钩子 / 无流水线）
    "hero.zhugejin.huanshi": "能力位",
    # zhugejin-sp-mou 票 02：谋诸葛瑾（缓释 = 能力位 / 弘援 = 触发 / 明哲 = 锁定）。
    "hero.mou_zhugejin.huanshi": "能力位",
    "hero.mou_zhugejin.hongyuan": "触发技能",
    "hero.mou_zhugejin.mingzhe": "锁定技",
    # 本票：移动版界【曹仁】据守 = 阶段体零步（摸三张）+ 翻面，非锁定 ⇒ 零步技能格
    "hero.jie_caoren_mobile.jushou": "零步技能",
    # 票 03：风包黄忠【烈弓】= 零步流水线（只问「是否发动」）+ 逐目标帧标签
    "hero.huangzhong.liegong": "零步技能",
    # jie-feng-batch 票 01：界黄忠移动版【烈弓】= 零步流水线 + TARGET_POOL / 加伤修饰器
    "hero.jie_huangzhong_mobile.liegong": "零步技能",
    # jie-feng-batch 票 02：界魏延移动版【狂骨】= 手写钩子（逐点询问 + 二选一，无流��线）；
    # 【奇谋】= A 族限定技 + 单步选项（中文 X）⇒ 主动技能格。
    "hero.jie_weiyan_mobile.kuanggu": "多轮技能",
    "hero.jie_weiyan_mobile.qimou": "主动技能",
    # 自制包·韬·刘备自制版【从讨】= 手写钩子（逐目标 + 私密观看 + 二选一，无流水线）
    "hero.tao_liubei.congtao": "多轮技能",
    # wuming 票 01：无名自制版【天成】= L0（游戏开始时）锁定技：手写 3 次展示循环 +
    # 逐询问展示载荷（武将牌 / 置灰 / 具体 X）；``locked=True`` ⇒ 归「锁定技」格。
    "hero.wuming.tiancheng": "锁定技",
    # huo-shenzhouyu-mobile 票 01：神周瑜移动版【琴音】= 帧外时机（弃牌阶段结束时）+
    # 单步选项 + 手写主体（触发技能格）；【业炎】= 限定技 + 零步流水线 + 计数式分配弹窗
    # （主动技能格）。
    "hero.shen_zhouyu_mobile.qinyin": "触发技能",
    "hero.shen_zhouyu_mobile.yeyan": "零步技能",
    # lei-batch 票 01：郝昭【镇骨】= 结束阶段发起（一步选人流水线）+ 回合结束时强制结算，
    # 有 ``SkillFlow``、有钩子、``deck_arrange`` 为空 ⇒ 触发技能格。
    "hero.haozhao.zhengku": "触发技能",
    # 候选生成器 1（TARGET_POOL + TARGET_COUNT，从不发「是否发动」）
    "equip.halberd": "候选生成器",
    # 候选提供者 3（CANDIDATES + 势力求助窗口 / 引擎回退）；M6 票 14 加界【护驾】
    # （它另带②的两条零步钩子，但"候选提供者"是它在本表里的归类——见 zero_step 的排除）
    "hero.caocao.hujia": "候选提供者",
    "hero.jie_caocao.hujia": "候选提供者",
    "equip.eight_diagrams": "候选提供者",
    # yijiang-2014-round2 票 20：标准 / 界【激将】多了出牌阶段主动**使用【杀】**的声明级
    # 流水线（`SkillDef.flow`：选目标 → 求助窗口 → 主公使用）⇒ 机械谓词「非空流水线 + 钩子」
    # 让它们落进**触发技能**格；①的求助窗口（`PROVIDERS`）只是同一份声明的第二条入口，
    # 与界【渐营】/【蛊惑】同一条互斥纪律（一格一技）。
    "hero.liubei.jijiang": "触发技能",
    "hero.jie_liubei.jijiang": "触发技能",
    # 风包·移动版于吉【蛊惑】：出牌阶段入口自 `04` 票 §3 起是**两步流水线**（选牌 → 声明，
    # 用户 2026-11-02 的 Q3A 裁定）⇒ 归「主动技能」格。它的**逐座位质疑**仍是段机里的手写
    # 循环（流水线语言没有循环步骤），但那一半住在 `SkillFlow.effect` 里，不是"手写钩子"
    # ⇒ 不进「多轮技能」格。原来的「手写主动技」一格因此**消失**（它唯一的成员就是这条）。
    "hero.yuji_mobile.guohuo": "主动技能",
    # lei-batch 票 02：张绣【雄乱】= A 族限定技 + 预发动（一步选人流水线、无钩子）⇒ 主动技能格；
    # 【从谏】= 成为目标时的钩子 + 两步流水线（选牌 → 座位）⇒ 触发技能格。
    "hero.zhangxiu.xiongluan": "主动技能",
    "hero.zhangxiu.congjian": "触发技能",
    # lei-batch 票 03：诸葛瞻【罪论】= 排列规格（deck_arrange）+ 一步流水线 ⇒ 排列技能格；
    # 【父荫】= 锁定技（不问发动、目标级无效）。
    "hero.zhugezhan.zuilun": "排列技能",
    "hero.zhugezhan.fuyin": "锁定技",
    # tao-caocao 票 01：自制包·韬·曹操【鸿志】= 锁定技（两条帧外时机钩子、不问发动、无流水线）；
    # 【倡义】= 帧外时机钩子 + 手写段机（拼点 → 授予 → 二选一，没有 ``SkillFlow``）⇒ 多轮技能格。
    "hero.tao_caocao.hongzhi": "锁定技",
    "hero.tao_caocao.changyi": "多轮技能",
    # lei-shenganning 票 01：神甘宁【魄袭】= A 族主动技 + 手写主体（观看 + 四色选牌）；
    # 【劫营】= 三条钩子 + 一步选座流水线（触发技能）；`jieying_mark` 是**标记自身效果**
    # 的定义（`carrier = MARKER`，手写钩子 + 两个修饰器、无流水线）⇒ 多轮技能格。
    "hero.shen_ganning.poxi": "主动技能",
    "hero.shen_ganning.jieying": "触发技能",
    "hero.shen_ganning.jieying_mark": "多轮技能",
    # yijiang-2011-xusheng-chunhua 票 01：徐盛移动版【破军】= 使用并指定目标后的钩子 +
    # **零步**流水线（选牌住在效果里：上限 = 目标体力值 ∧ 它的牌数，``PickCards.hi`` 是
    # 常量表达不了）⇒ 零步技能格；它的**归还段**（`carrier = MARKER`、手写 TURN_END 强制钩子、
    # 无流水线）⇒ 多轮技能格（与「营」同一姿态）。
    "hero.xusheng_mobile.pojun": "零步技能",
    "hero.xusheng_mobile.pojun_return": "多轮技能",
    # yijiang-2011-xusheng-chunhua 票 03：界徐盛移动版【破军】= 同一份代码的另一版（① 钩子 +
    # 零步流水线、② 是 `DAMAGE_DEAL_AMOUNT` 修饰器）⇒ 零步技能格；归还段与徐盛版同形 ⇒ 多轮格。
    "hero.jie_xusheng_mobile.pojun": "零步技能",
    "hero.jie_xusheng_mobile.pojun_return": "多轮技能",
    # yijiang-2011-xusheng-chunhua 票 02：张春华移动版【绝情】= 锁定技（``locked=True``，
    # 挂「伤害结算开始前」的强制段、无流水线）⇒ 锁定技格；【伤逝】= 四个时机各一条钩子、
    # 共用**同一条零步流水线**（「是否发动」→ 摸至 X 张）⇒ 零步技能格（同【枭姬】）。
    "hero.zhangchunhua_mobile.jueqing": "锁定技",
    "hero.zhangchunhua_mobile.shangshi": "零步技能",
    # mou-gongsunzan 票 01：谋公孙瓒【义从】（轮首钩子 + 手写三问：X / 一项 / 置「扈」，
    # 无 SkillFlow）/【趫猛】（造伤后钩子 + 手写二选一 + 选牌面，无 SkillFlow）⇒「多轮技能」格。
    "hero.mou_gongsunzan.yicong": "多轮技能",
    "hero.mou_gongsunzan.qiaomeng": "多轮技能",
    # feng-yujin 票 01：自制包·锋·于禁【节钺】= A 族主动技（两步流水线 + 手写二选一）；
    # 【定乱】= 帧外时机（ROUND_START）上的可选技（票 07 起**非共享**：只问持有者）、
    # 手写主体（无 SkillFlow）⇒ 多轮格；
    # 「【定乱】牌」的标签自身效果 = 手写 MOVE_AFTER 钩子（CarrierKind.CARD_TAG）⇒ 多轮格。
    "hero.feng_yujin.jieyue": "主动技能",
    "hero.feng_yujin.dingluan": "多轮技能",
    "hero.feng_yujin.dingluan_mark": "多轮技能",
    # lukang-mobile 票 01：陆抗移动版【决堰】= A 族主动技（单步选装备栏 + 三条本阶段/本回合
    # 效果）；☆【怀柔】= A 族主动技 + 预发动（选自己的 1 张装备牌 → 重铸）；
    # 【破势】= 觉醒技（准备阶段强制 + 零步流水线）。
    "hero.lukang_mobile.duanyan": "主动技能",
    "hero.lukang_mobile.huairou": "主动技能",
    "hero.lukang_mobile.poshi": "觉醒技",
    # bug-batch-2026q5 票 08：【谦节】= 锁定技 + 三个写前 / 资格挂点
    # （CHAIN_PREVENT / TARGET_POOL / PINDIAN_TARGET），无流水线、无询问。
    "hero.lukang_mobile.qianjie": "锁定技",
    # lin-batch 票 01：神曹操移动版【归心】= 手写钩子（逐点 + 逐座位变长循环，无流水线）
    # ⇒ 多轮技能格；【飞影】= 纯修饰器 + 锁定（客体侧 DISTANCE +1）⇒ 锁定技格。
    "hero.shen_caocao_mobile.guixin": "多轮技能",
    "hero.shen_caocao_mobile.feiying": "锁定技",
    # lin-batch 票 02：孙坚移动版【英魂】= 准备阶段钩子 + 座位 / 选项两步流水线、主体手写
    # ⇒ 触发技能格（有 ``SkillFlow`` ⇒ 步骤语言内）。
    "hero.sunjian_mobile.yinghun": "触发技能",
    # lin-batch2 票 01：曹丕移动版【行殇】= `DEATH_ON` 钩子 + 零步流水线（主体手写搬牌）
    # ⇒ 零步技能格（`shapes.md` §2 第 44 行）；
    # 【放逐】= 受伤后钩子 + 单步选座流水线（触发技能格）；
    # 【颂威】= 判定族的零步流水线（主公技；闸门在 `ACTIVATION_PLANS` 的 `available` 里，
    # 与【天妒】同档）⇒ 零步技能格。
    "hero.caopi_mobile.xingshang": "零步技能",
    "hero.caopi_mobile.fangzhu": "触发技能",
    "hero.caopi_mobile.songwei": "零步技能",
    # jie-lin-batch 票 01：界曹丕三条 —— 行殇（一步二选一）与放逐（座位 → 目标选项）都以
    # **非空**流水线入「触发技能」格；颂威是零步（只剩「是否发动」）。
    "hero.jie_caopi_mobile.xingshang": "触发技能",
    "hero.jie_caopi_mobile.fangzhu": "触发技能",
    "hero.jie_caopi_mobile.songwei": "零步技能",
    # lin-batch2 票 02：董卓移动版四条——【酒池】= 单源转化声明（步骤语言外）；
    # 【肉林】= 纯修饰器 + 锁定（锁定技格）；【崩坏】= 结束阶段钩子 + 单步选项 + 锁定
    # （按类型归「锁定技」格，与界【英姿】/【英魂】的互斥纪律同一姿态）；【暴虐】=
    # `DAMAGE_AFTER_DEAL` 零步流水线（零步技能格）。
    "hero.dongzhuo_mobile.jiuchi": "转化技",
    "hero.dongzhuo_mobile.roulin": "锁定技",
    "hero.dongzhuo_mobile.bengkuai": "锁定技",
    "hero.dongzhuo_mobile.baonue": "零步技能",
    # jie-lin-batch 票 02：界董卓四条 —— 酒池是转化（产物【酒】、`virtual_type_ids` 在场 ⇒
    # 即便带了钩子也按"转化技"归格，与【双雄】同一条互斥纪律）；肉林 / 崩坏是锁定技；
    # 暴虐是零步（`DAMAGE_AFTER_DEAL` + 零步流水线）。
    "hero.jie_dongzhuo_mobile.jiuchi": "转化技",
    "hero.jie_dongzhuo_mobile.roulin": "锁定技",
    "hero.jie_dongzhuo_mobile.bengkuai": "锁定技",
    "hero.jie_dongzhuo_mobile.baonue": "零步技能",
    # lin-batch2 票 03：贾诩移动版三条——【乱武】= A 族限定技 + **零步**流水线（手写逐座位
    # 循环全部住 `effect` 里，与【业炎】同形）⇒ 机械判据落在「零步技能」格（票面写的
    # 「主动技能 +1」是分析期的读法，机械谓词按 `_flow_steps == ()` 归零步格）；
    # 【完杀】= 纯修饰器（`CANDIDATES(PEACH)` 删候选、无流水线）与【帷幕】= 纯修饰器
    # （`TARGET_POOL` 剔除自己）⇒ 两条都按类型归「锁定技」格。
    "hero.jiaxu_mobile.wansha": "锁定技",
    "hero.jiaxu_mobile.luanwu": "零步技能",
    "hero.jiaxu_mobile.weimu": "锁定技",
    # jushou-lusu 票 01：一将成名-2014·沮授【渐营】（`USE_ON_USE` + 零步流水线，非锁定）
    # ⇒ 零步技能；【矢北】（锁定技 + 受伤后钩子、无流水线）⇒ 锁定技。
    "hero.jushou.jianying": "零步技能",
    "hero.jushou.shibei": "锁定技",
    # jushou-lusu 票 02：林包移动版·鲁肃【好施】（`PHASE_DRAW` + 零步流水线，座位问 / 交牌问
    # 都住 effect）⇒ 零步技能；【缔盟】（A 族 + 两步 `PickSeats` 流水线 + 手写主体）⇒ 主动技能。
    "hero.lu_su_mobile.haoshi": "零步技能",
    "hero.lu_su_mobile.dimeng": "主动技能",
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】（A 族 + 两步
    # `PickCards` → `PickSeats` 流水线，判定与三分支住 effect；非锁定、无钩子 / 接缝 /
    # 修饰器）⇒ 主动技能。
    "hero.jie_chenqun_mobile.dingpin": "主动技能",
    # yijiang-2014-round2 票 11（P2）：界陈群移动版【法恩】（`STATE_FLIPPED` /
    # `STATE_CHAINED` 两条状态位钩子 + **零步流水线**，回调与 OL 陈群【法恩】同一组对象；
    # 非锁定 ⇒ 机械判据落在「零步技能」格）。
    "hero.jie_chenqun_mobile.faen": "零步技能",
    # jie-yijiang-2014-mobile 票 02：界顾雍移动版【慎行】（A 族 + 单步 `PickCards` 流水线，
    # 同色 / 异色的两段摸牌住 effect；非锁定、无钩子 / 接缝 / 修饰器）⇒ 主动技能。
    "hero.jie_guyong_mobile.shenxing": "主动技能",
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】（A 族 + 两步 `PickCards` → `PickSeats`
    # 流水线，判定与黑 / 红两分支住 effect；非锁定、无钩子 / 接缝 / 修饰器）⇒ 主动技能。
    # 【法恩】C1 摘出 ⇒ 本将只有这一行。
    "hero.chenqun.dingpin": "主动技能",
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】（A 族 + 单步 `PickCards` 流水线，
    # 弃两张 → 恒摸一张住 effect；非锁定、无钩子 / 接缝 / 修饰器）⇒ 主动技能。
    # 【秉壹】原随 C3（座位多选面）摘出，票 09 解锁后是下面那一行。
    "hero.guyong.shenxing": "主动技能",
    # yijiang-2014 票 09：顾雍【秉壹】（`PHASE_FINISH` 阶段体 + **零步流水线**，展示 /
    # 判颜色 / 座位多选 / 逐座位摸牌全住 effect ⇒ 机械判据落在「零步技能」格；
    # 座位步是**手写**的，不是 `PickSeats` 步——条件不成立时展示必须已经发生）。
    "hero.guyong.bingyi": "零步技能",
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版【秉壹】= 同一条阶段体 + 同一份手写主体
    # （各自一份零步流水线；条件多「或类别」一支）⇒ 与 OL 那一行同一格。
    "hero.jie_guyong_mobile.bingyi": "零步技能",
    # yijiang-2014 票 08（W4b）：陈群【法恩】（`STATE_FLIPPED` / `STATE_CHAINED` 两条钩子 +
    # **零步流水线**，摸一张住 effect；非锁定、无修饰器 / 接缝）⇒ 零步技能格。
    "hero.chenqun.faen": "零步技能",
    # yijiang-2014-round2 票 01（W3）：界沮授移动版【渐营】= `USE_ON_USE` 钩子 + **非空**的
    # A 族流水线（选牌 → 牌名），非锁定 ⇒ 机械谓词落在「触发技能」格：
    # `_flow_backed_active_ids()` 要求"没有钩子"，`triggered` 正好收"有钩子 + 非空流水线 +
    # 非锁定"（裁定票 06 的 F2 预告的就是这条读法）。【矢北】= 锁定技 + 开局护甲 / 受伤后
    # 两条钩子、无流水线 ⇒ 锁定技格。
    "hero.jie_jushou_mobile.jianying": "触发技能",
    "hero.jie_jushou_mobile.shibei": "锁定技",    # sp5-mayunlu-panjun 票 01 / 02：SP武将组5 四条技能（与数据表 heroes.sp5.json 对齐）。
    "hero.mayunlu.fengpo": "触发技能",
    "hero.mayunlu.mashu": "锁定技",
    "hero.panjun.guanwei": "触发技能",
    "hero.panjun.gongqing": "锁定技",
    # sp5-pangtong-liuqi 票 01 / 02：五技逐一归类（判据 = `_triggered_ids` /
    # `_flow_backed_active_ids` / 零步 / 锁定四个机械谓词，不是手写印象）。
    "hero.pangtong_sp.guolun": "主动技能",
    "hero.pangtong_sp.songsang": "零步技能",
    "hero.pangtong_sp.zhanji": "锁定技",
    "hero.liuqi.wenji": "触发技能",
    "hero.liuqi.tunjiang": "零步技能",
    # shan-baozuoci 票 04：左慈两技（化身 = 三条钩子 + 一条选项流水线；新生 = 逐点钩子）。
    "hero.zuoci.huashen": "触发技能",
    "hero.zuoci.xinsheng": "零步技能",
    # jie-shan-batch 票 04：界左慈两条都是**零步**流水线（化身 = 三条钩子 + 两条零步
    # 流水线、段机全住 effect 手写；新生 = 逐点钩子 + 零步）—— 与标版 化身 不同格：
    # 「触发技能」格要求**非空**流水线，而界版的二阶询问必须手写（见 `zuoci.py` 的
    # `_JIE_HUASHEN_CHOICE` 注释：流水线步骤的短 id 询问会被投影挂上标版化身的外观组件）。
    "hero.jie_zuoci.huashen": "零步技能",
    "hero.jie_zuoci.xinsheng": "零步技能",
    # shiji-zhi 票 01：神郭嘉四条。三条 A 族主动技是**零步流水线**（段机住 effect），
    # 机械形态落在「零步技能」格（与【苦肉】同一条判据）；【天翊】按类型单列「觉醒技」格。
    "hero.shen_guojia.huishi": "零步技能",
    "hero.shen_guojia.hui_shi": "零步技能",
    "hero.shen_guojia.zuoxing": "零步技能",
    "hero.shen_guojia.tianyi": "觉醒技",
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】= A 族 + **三步流水线**（选牌 → 选牌 →
    # 选座）⇒ 落「主动技能」格。
    "hero.chenzhen.shameng": "主动技能",
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】= **锁定技 + 使用 / 打出两条钩子**、
    # 无流水线（效果直接在回调里）⇒ 按锁定技单列一格（与界沮授移动版【矢北】同判据）。
    "hero.luotong.qinzheng": "锁定技",
    # sp1-sunshangxiang-maliang 票 01：马良两条。【自书】= 锁定技 + 四条钩子（`MOVE_AFTER` ×3 /
    # `TURN_END` / `TURN_START` 簿记）、**无流水线** ⇒ 落「锁定技」格（与【展骥】【勤政】同一
    # 判据：`locked=True` 且 `flow_for` 为空）；【应援】= `MOVE_AFTER` 钩子 + 一步选座流水线
    # ⇒ 「触发技能」格。
    "hero.maliang.zishu": "锁定技",
    "hero.maliang.yingyuan": "触发技能",
    # zhugejin-sp-mou 票 01：诸葛瑾两条。【弘援】= `PHASE_DRAW` 钩子 + 一步选座流水线 ⇒
    # 「触发技能」；【明哲】= D 族 `MoveAfterSkill` 的零步流水线（逐张触发）⇒ 「零步技能」。
    "hero.zhugejin.hongyuan": "触发技能",
    "hero.zhugejin.mingzhe": "零步技能",
    # sp1-sunshangxiang-maliang 票 02：SP孙尚香三条。【良助】= 帧外时机钩子（`RECOVER_AFTER`）
    # + 一步选项流水线 ⇒ 「触发技能」；【返乡】= 觉醒技（零步流水线，按类型单列）；☆【枭姬】=
    # 「零步技能」（与标准 / 界同一条流水线）。
    "hero.sunshangxiang_sp.liangzhu": "触发技能",
    "hero.sunshangxiang_sp.fanxiang": "觉醒技",
    "hero.sunshangxiang_sp.xiaoji": "零步技能",
    # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】= 两条钩子（① RESOLVE_AFTER_END 的两步
    # 座位流水线 + ② USE_AFTER_DESIGNATE_TARGET 的强制段），无修饰器 / 无接缝 ⇒ 触发技能。
    "hero.jie_caozhen_mobile.sidi": "触发技能",
    # jie-yijiang-2014-wuyi-caozhen 票 01：界吴懿移动版【奔袭】= PHASE_PLAY_START 钩子 + 单步
    # 流水线（弃任意张）+ 三条修饰器 + 三条强制段 ⇒ 触发技能。
    "hero.jie_wuyi_mobile.benxi": "触发技能",
    # sp1-fuwan-dingfeng 票 01：伏完【谋溃】= `USE_AFTER_DESIGNATE_TARGET` 钩子（逐目标段机
    # 住在 handler 里）+ `SLASH_CANCELED` 接缝；无修饰器、**无流水线** ⇒ 与界【铁骑】/
    # 界【奋威】同一格「多轮技能」（手写钩子、`flow_for is None`）。
    "hero.fuwan.moukui": "多轮技能",
    # sp1-fuwan-dingfeng 票 02：丁奉两条都是「触发技能」——【短兵】= `USE_DESIGNATE_TARGET`
    # 钩子 + 单步座位流水线；【奋迅】= A 族两步流水线，但另带一条 `TURN_END` 簿记段 + 一个
    # `DISTANCE_OVERRIDE` ⇒ 按机械谓词（有非空流水线 ∧ 有钩子）与界【渐营】同一格。
    "hero.dingfeng.duanbing": "触发技能",
    "hero.dingfeng.fenxun": "触发技能",
    # m7-script-mode 票 26：**遗物**六条（`carrier = RELIC`）。六条里只有「起始手牌 +1」
    # 有钩子（`GAME_START` 锁定技，零询问），其余五条是纯修饰器；全部 `locked=True`、
    # 无流水线 ⇒ 机械谓词落「锁定技」格（与【马术】【血裔】同一条判据）。
    "relic.damage_dealt": "锁定技",
    "relic.distance": "锁定技",
    "relic.extra_draw": "锁定技",
    "relic.extra_start_hand": "锁定技",
    "relic.hand_limit": "锁定技",
    "relic.peach_heal": "锁定技",
    # script-batch-2 票 02：孙子兵法（`carrier = RELIC`，锁定、无钩子 / 修饰器 / 流水线）
    # ⇒ 与其余遗物同一格。
    "relic.sunzi_bingfa": "锁定技",
    # m7-script-mode 票 27：**NPC 技能**四条（`carrier = NPC`，只授敌方座位）。四条都
    # `locked=True`、无流水线：三条纯修饰器（加伤 / 减伤 / 距离）+ 一条造伤后钩子
    # （`DAMAGE_AFTER_DEAL` + RECOVER 子帧）⇒ 机械谓词全落「锁定技」格（与遗物同一条判据）。
    "npc.fury": "锁定技",
    "npc.guard": "锁定技",
    "npc.swift": "锁定技",
    "npc.wrath": "锁定技",
    # shanbao-sunce 票 01：神话再临-山包·孙策五条。形态按机械谓词读（见 :func:`_triggered_ids`
    # / `zero_step` 判据）：【激昂】（零步流水线 + 两条钩子）与 ☆【英姿】（阶段体零步）落
    # 「零步技能」；☆【英魂】（两步流水线 + 准备阶段钩子）落「触发技能」；【魂姿】（觉醒技）
    # 按类型单列「觉醒技」；【制霸】（A 族注入 + **零步**流水线 + 一条
    # `RANK_COMPARE_RESULT_AFTER` 钩子）的流水线是零步 ⇒ 也落「零步技能」
    # （与界【渐营】的"非空流水线 + 钩子"不是同一格）。
    "hero.sunce.jiang": "零步技能",
    "hero.sunce.hunzi": "觉醒技",
    "hero.sunce.zhiba": "零步技能",
    "hero.sunce.yingzi": "零步技能",
    "hero.sunce.yinghun": "触发技能",
    # shanbao-sunce 票 02：界孙策五条（与标版同形：激昂 / 制霸 零步、魂姿 觉醒、英魂 触发；
    # ☆【英姿】是**锁定技** ⇒ 按类型单列「锁定技」格，与界周瑜【英姿】同一条互斥纪律）。
    "hero.jie_sunce.jiang": "零步技能",
    "hero.jie_sunce.hunzi": "觉醒技",
    "hero.jie_sunce.zhiba": "零步技能",
    "hero.jie_sunce.yingzi": "锁定技",
    "hero.jie_sunce.yinghun": "触发技能",
    # feng-guanyu 票 01：锋·关羽三条——【单骑】是别人的准备阶段的钩子 + 选项步（触发技能）；
    # 【义云】锁定技 + 零步流水线（按类型归锁定技格）；【心汉】觉醒技 + 零步流水线（觉醒技格）。
    "hero.feng_guanyu.danqi": "触发技能",
    "hero.feng_guanyu.yiyun": "锁定技",
    "hero.feng_guanyu.xinhan": "觉醒技",
    # mou-gong-tong 票 01：谋攻篇-同包·谋刘赪两条（掠影 / 莺舞）= 各两个**强制**钩子 +
    # **没有流水线**（段机住 handler：① 要"移去 → 摸牌 → 再问一句"，而流水线的步骤只能
    # 在效果**之前**问）⇒ 机械谓词 `flow_for is None` + 钩子带 handler，落「多轮技能」格
    # （与【镇骨】【从讨】同一条判据：手写段机、无流水线）。
    "hero.mou_liucheng.lveying": "多轮技能",
    "hero.mou_liucheng.yingwu": "多轮技能",
    # 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】= `DAMAGE_AFTER_TAKE` 上的手写段机
    # （逐事件 + 链式续跑、没有流水线）⇒「多轮技能」（与标准【刚烈】同格）；
    # 【清俭】= `MOVE_AFTER` 上的手写回调（零询问、没有流水线）⇒「触发技能」。
    "hero.mou_xiahoudun.ganglie": "多轮技能",
    "hero.mou_xiahoudun.qingjian": "多轮技能",
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1·凌操【独进】= 一条 `PHASE_DRAW` 钩子 +
    # 零步流水线（效果只改基础摸牌数，不选牌 / 不选人）⇒ 「零步技能」格。
    "hero.lingcao.dujin": "零步技能",
    # 票 03：留赞【奋音】= `USE_ON_USE` 钩子 + 零步流水线（两条簿记钩子不撑面）⇒ 同格。
    "hero.liuzan.fenyin": "零步技能",
    # 袖里乾坤-武将组2·曹纯【缮甲】（caochun-jie-wolong 票 01）：A 族主动技 + **零步**
    # 流水线（摸三 / 弃 X / 两个条件效果全住 effect）⇒ 与【乱武】【涅槃】同格。
    "hero.caochun.shanjia": "零步技能",
    # caochun-jie-wolong 票 02：界卧龙诸葛移动版三条——【八阵】锁定技（与标准版同一回调）⇒
    # 「锁定技」格；【火计】/【看破】= 单源转化（源区含装备区）⇒「转化技」格。
    "hero.jie_wolong_zhugeliang_mobile.bazhen": "锁定技",
    "hero.jie_wolong_zhugeliang_mobile.huoji": "转化技",
    "hero.jie_wolong_zhugeliang_mobile.kanpo": "转化技",
    # xiuli-qiankun-1 票 02：孙茹【影箭】= `PHASE_PREPARE` 钩子 + **一步座位**流水线 ⇒
    # 「触发技能」格；【释衅】= 锁定技 + 一条 `DAMAGE_TAKE` 强制钩子、**没有流水线** ⇒
    # 「锁定技」格（与【驭雳】② 同一条判据：手写强制段、无流水线）。
    "hero.sunru.yingjian": "触发技能",
    "hero.sunru.shixin": "锁定技",
    # yijiang-2013-manchong-caochong 票 01：满宠【峻刑】= A 族两步流水线、无钩子 ⇒「主动技能」；
    # 【御策】= `DAMAGE_AFTER_TAKE` 钩子 + 一步展示流水线 ⇒「触发技能」。
    "hero.manchong.junxing": "主动技能",
    "hero.manchong.yuce": "触发技能",
    # 同票 02：曹冲【称象】= 受伤后钩子 + **零步**流水线（手写多选面住 effect）⇒「零步技能」；
    # 【仁心】= `DAMAGE_TAKE` 钩子 + 一步装备牌流水线 ⇒「触发技能」。
    "hero.caochong.chengxiang": "零步技能",
    "hero.caochong.renxin": "触发技能",
    # bingshi-shi-zhonghui 票 12：兵势篇-势包·势钟会四条（09/10/11 的定义，启用后进表）。
    # 【肆恣】= A 族蓄力技 + **零步**流水线（问 X / 付点数 / 落窗口全住 effect，另带三条帧外
    # 钩子与卡牌级加伤）⇒ 与【霆威】【独进】同格「零步技能」；【挟志】= 锁定技 + 三条强制
    # 体力变化钩子 + `COUNT_LIMIT` 修饰器（无流水线）⇒「锁定技」；【迂难】= `AWAKENING` 类型
    # （濒死进入的觉醒段 + 本轮死亡位两条簿记钩子）⇒「觉醒技」；【克昌】= 主公技 / 锁定技
    # （1 级距离豁免修饰器 + 2 级不可响应强制段，无流水线）⇒「锁定技」。
    "hero.shi_zhonghui.sizi": "零步技能",
    "hero.shi_zhonghui.xiezhi": "锁定技",
    "hero.shi_zhonghui.yunan": "觉醒技",
    "hero.shi_zhonghui.kechang": "锁定技",
    # xing-ganning 票 03：将星独具武将组2·星甘宁两条。
    # 【锦帆】= 帧外时机（弃牌阶段开始）钩子 + 单步选牌流水线，外加一条 `MOVE_AFTER` 强制段 ⇒
    # 「触发技能」；【射却】= `PHASE_PREPARE` 钩子 + 一步 `PickProvide` 流水线 ⇒ 同格。
    "hero.xing_ganning.jinfan": "触发技能",
    "hero.xing_ganning.sheque": "触发技能",
    # feng-simayi 票 01：锋·司马懿四条。【鹰视】= 两条钩子（受到伤害后 / 使用牌时的纯表现段）
    # + 牌堆顶的可见 / 可用声明（`SkillDef.deck_top`）、无流水线 ⇒ 机械谓词落「多轮技能」格
    # （触发技能要求**非空流水线**）；【锋藏】= 六条钩子、无流水线 ⇒ 同格；
    # 【覆朝】按 `skill_type = AWAKENING` 归「觉醒技」（强制段 + 一条翻面簿记）；
    # ☆【威临】= A 族主动技：座位步走流水线（`PickSeats` 1..3），分配 / 交付 / 二选一住
    # `effect`（用户 Q11 的六步交互）⇒「主动技能」。
    "hero.feng_simayi.yingshi": "多轮技能",
    "hero.feng_simayi.fengzang": "多轮技能",
    "hero.feng_simayi.fuchao": "觉醒技",
    "hero.feng_simayi.weilin": "主动技能",
    # sp1-xiahouba 票 01：SP武将组1·夏侯霸四条。
    # 【豹变】= 锁定技 + 派生技能声明（无流水线）⇒「锁定技」；☆【咆哮】= 锁定技 +
    # `COUNT_LIMIT` + 只公告钩子（无流水线）⇒「锁定技」；☆【挑衅】= A 族 + 一步座位流水线
    # （无钩子）⇒「主动技能」；☆【神速】= `TURN_START` 阶段体钩子 + 一步选项流水线 ⇒
    # 「触发技能」（与夏侯渊【神速】同一格）。
    "hero.xiahouba.baobian": "锁定技",
    "hero.xiahouba.taoxin": "主动技能",
    "hero.xiahouba.paoxiao": "锁定技",
    "hero.xiahouba.shensu": "触发技能",
    # shanbao-jiangwei 票 01：神话再临-山包·姜维三条——【挑衅】= A 族 + 一步座位流水线
    # （无钩子）⇒「主动技能」（与夏侯霸 ☆【挑衅】同一格）；【志继】= 觉醒技（准备阶段钩子
    # + 零步流水线）⇒「觉醒技」（与【自立】同格）；☆【观星】= 单步 `Arrange` 流水线
    # ⇒「排列技能」（与诸葛亮【观星】同格）。
    "hero.jiangwei.taoxin": "主动技能",
    # mou-jiangwei 票 01：谋攻篇-能包·谋姜维——【挑衅】= A 族 + 一步座位流水线 **且带钩子**
    # （② 弃牌阶段的强制段）⇒ 机械谓词落「触发技能」（与界【渐营】同一格）；【志继】= 觉醒技；
    # 「北伐」= 标记自身效果（`carrier = MARKER`、手写钩子 + 一个 `TARGET_POOL` 修饰器、
    # 无流水线）⇒「多轮技能」（与「营」「整肃」同一格）。
    "hero.mou_jiangwei.taoxin": "触发技能",
    "hero.mou_jiangwei.zhiji": "觉醒技",
    "hero.mou_jiangwei.beifa": "多轮技能",
    "hero.jiangwei.zhiji": "觉醒技",
    "hero.jiangwei.guanxing": "排列技能",
    # jie-shan-batch 票 03：界姜维三条（与标版同格：主动 / 觉醒 / 排列）。
    "hero.jie_jiangwei.taoxin": "主动技能",
    "hero.jie_jiangwei.zhiji": "觉醒技",
    "hero.jie_jiangwei.guanxing": "排列技能",
    # shan-shenzhaoyun 票 08a：神话再临-山包·神赵云两条——【绝境】= 锁定技 + 手牌上限
    # 持续加式 + 两条濒死钩子（无流水线）⇒「锁定技」；【龙魂】= 声明了 `virtual_type_ids`
    # 的散装转化（1–2 张、产物按花色现算）⇒「转化技」（与【章武】【乱击】同姿态）。
    "hero.shen_zhaoyun.juejing": "锁定技",
    "hero.shen_zhaoyun.longhun": "转化技",
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【翊赞】= 转化声明（可变张数 + 多产物），
    # 【龙渊】= 觉醒技（准备阶段零步流水线）。
    "hero.zhaotong_zhaoguang.yizan": "转化技",
    "hero.zhaotong_zhaoguang.longyuan": "觉醒技",
    # bingshi-shi-lusu 票 03：势鲁肃——【好施】= 结束阶段零步阶段体 + 一条附随技能声明
    # （座位问住在 effect 里）⇒「零步技能」；附随【好施】= 零步强制 `MOVE_AFTER` 钩子 +
    # `borrowed_hand` 声明 ⇒ 同一格（它不是武将面上的技能，但仍是一条独立 SkillDef）；
    # 【缔盟】= A 族 + 两次座位流水线（预发动）⇒「主动技能」。
    "hero.shi_lusu.haoshi": "零步技能",
    "hero.shi_lusu.haoshi_attached": "零步技能",
    "hero.shi_lusu.dimeng": "主动技能",
    # sp10-zhangyi 票 01：张翼【执义】= 锁定技 + 三条簿记钩子 + 一条结束阶段流水线
    # （选项 → 牌名；形态表按**类型**归「锁定技」格，与【崩坏】/【勤政】同一姿态）。
    "hero.zhangyi.zhiyi": "锁定技",
    # shan-caiwenji 票 03：神话再临-山包·蔡文姬两条——
    # 【悲歌】= `DAMAGE_AFTER_TAKE` 钩子 + 一步选牌流水线（判定与四花色住 effect）⇒
    # 「触发技能」（与【御策】/【仁心】同格）；【断肠】= 锁定技 + 零询问纯 handler
    # （无流水线）⇒ 形态表按**类型**归「锁定技」格（与【武魂】② /【狂骨】同姿态）。
    "hero.caiwenji.bange": "触发技能",
    # sp3-caiwenji 票 01：SP蔡文姬【陈情】= 濒死钩子 + **零步**流水线（段机全在 effect）；
    # 【默识】= 三条钩子 + 一步选牌流水线 ⇒ 机械谓词分别落「零步技能」与「触发技能」。
    "hero.caiwenji_sp.chenqing": "零步技能",
    "hero.caiwenji_sp.moshi": "触发技能",
    "hero.caiwenji.duanchang": "锁定技",
    # jie-shan-batch 票 01：界蔡文姬两条（悲歌 = 钩子 + 一步选牌流水线 ⇒ 触发技能；
    # 断肠 = 锁定技 + 零询问纯 handler ⇒ 锁定技；与标版同格）。
    "hero.jie_caiwenji.bange": "触发技能",
    "hero.jie_caiwenji.duanchang": "锁定技",
    # shan-dengai 票 01：神话再临-山包·邓艾三条——
    # 【屯田】= `MOVE_AFTER` 钩子 + **零步**流水线（判定与放置住 effect）+ 放置声明 +
    # 距离修饰器 ⇒ 「零步技能」（形态表按**流水线形状**归格，与【明哲】/【连营】/【排异】
    # 同一格；修饰器不改形态）；
    # 【凿险】= 觉醒技（准备阶段零步流水线）⇒ 「觉醒技」；
    # ☆【急袭】= A 族零步流水线（选田 / 选目标 / 使用全在 effect，手写三问）⇒ 「零步技能」
    # （同姿态 = ☆【排异】）。
    "hero.dengai.tuntian": "零步技能",
    "hero.dengai.zaoxian": "觉醒技",
    "hero.dengai.jixi": "零步技能",
    # jie-shan-batch 票 02：界邓艾三条（与标版同格：零步 / 觉醒 / 零步）。
    "hero.jie_dengai.tuntian": "零步技能",
    "hero.jie_dengai.zaoxian": "觉醒技",
    "hero.jie_dengai.jixi": "零步技能",
    # mo-caozhi 票 01：魔曹植三条——
    # 【维清】= 两条强制钩子（STATE_FLIPPED / RESOLVE_AFTER_END）+ 一条 CANDIDATES 修饰器 +
    # **零步**流水线（两问都住 effect：记录选项要带牌面、第二问依赖第一问）⇒ 「零步技能」
    # （同姿态 = ☆【排异】/【权计】）；
    # 【式微】= 锁定技 + 一条强制 `MOVE_AFTER` 钩子（无流水线）⇒ 形态表按**类型**归
    # 「锁定技」格（与【屯田】以外的锁定技同一姿态）；
    # 【黍离】= A 族 + 一步选牌流水线（成本牌）+ 手写效果体（弃 → 现算两项 → 问一项）⇒
    # 「主动技能」（同姿态 =【制衡】/【缔盟】）。
    "hero.mo_caozhi.weiqing": "零步技能",
    "hero.mo_caozhi.shiwei": "锁定技",
    "hero.mo_caozhi.shuli": "主动技能",
    # mo-guanyu 票 01 / 03：自制包·魔·关羽。【毒侵】【陷围】【凶变】= 锁定技 + 手写钩子、
    # 无流水线 ⇒「锁定技」；【武魔】= 声明了 `virtual_type_ids` 的散装转化（手牌 / 装备各
    # 三种产物的闭集）⇒「转化技」（与谋武圣同姿态）；鸷烈境 = `carrier = MARKER` 的标记
    # 自身效果（手写强制钩子、无流水线）⇒「多轮技能」（与整肃标记 / 北伐同一格）。
    "hero.mo_guanyu.duqin": "锁定技",
    "hero.mo_guanyu.xianwei": "锁定技",
    "hero.mo_guanyu.wumo": "转化技",
    "hero.mo_guanyu.xiongbian": "锁定技",
    "hero.mo_guanyu.zhelie": "多轮技能",
    # mo-realm 票 02：「幽思境」的**魔境效果定义**（`carrier=REALM`：一条强制 `TURN_END`
    # 钩子、无流水线）⇒ 与鸷烈境 / 整肃标记同一格「多轮技能」。
    "hero.mo_caozhi.yousijing": "多轮技能",
    # yijiang-2015-caorui 票 01：一将成名-2015·曹叡三条 + 两条标记自身效果。
    # 【恢拓】= `DAMAGE_AFTER_TAKE` 钩子 + 一步选座流水线 ⇒「触发技能」；
    # 【明鉴】= A 族 + 一步选座流水线（无钩子）⇒「主动技能」；
    # 【兴衰】= 主公技 + 限定技 + `NEAR_DEATH_ENTER` 钩子 + 零步流水线 ⇒「零步技能」；
    # 两条 `carrier=MARKER` 的标记自身效果（[明鉴] 下个回合的两条修饰器 + 到期清扫、
    # [兴衰] 的 `NEAR_DEATH_AFTER` 延时受害，都是手写强制钩子、无流水线）⇒「多轮技能」。
    "hero.caorui.huituo": "触发技能",
    "hero.caorui.mingjian": "主动技能",
    "hero.caorui.xingshuai": "零步技能",
    "hero.caorui.mingjian_mark": "多轮技能",
    "hero.caorui.xingshuai_mark": "多轮技能",
    # doudizhu 票 07：地主专属的两条模式规则技能（`carrier = MODE`，不在任何武将牌上）。
    # 【飞扬】= 非锁定 + `PHASE_JUDGE` 钩子 + 两步流水线 ⇒「触发技能」；
    # 【跋扈】= 锁定技 + 准备阶段强制钩子 + 静态 `COUNT_LIMIT` 修饰器（无流水线）⇒「锁定技」。
    "mode.doudizhu.feiyang": "触发技能",
    "mode.doudizhu.bahu": "锁定技",
    # 兵势篇-节包·势桓阶（xunyou-shi-huanjie 票，2026-12-23）：
    # 【共谋】= 准备阶段钩子 + 一步座位流水线 ⇒「触发技能」；
    # 【正朔】= A 族限定技 + 零步流水线（点按钮即提交）⇒「零步技能」；
    # ☆【奇策】= A 族 + 一步牌名流水线、预发动 ⇒「主动技能」。
    "hero.shi_huanjie.gongmou": "触发技能",
    "hero.shi_huanjie.zhengshuo": "零步技能",
    "hero.shi_huanjie.qice": "主动技能",
}
"""173 条技能 → 形态（W6-04，spec §4.4）：**读法**，不是代码字段。

`SkillDef` 上没有 shape 字段，也不该有：形态是从既有声明读出来的归类（`locked` /
`skill_type` / `hooks` / `modifiers` / `seams` / `flow_for` / `deck_arrange` /
`rejudge_capable`），不是第二份真源。这张表把那次阅读**机械化钉住**：新增 / 删除技能时先缺键 / 多键变红，逼出一次
重新分类；改表 = 重新裁定形态。

**不要**把这张表与 `SKILL_FILES` 混用：后者是 32 条启用技能 → 点名它的族级单测文件
（票 14 的机械覆盖表），语义完全不同。
"""

SHAPE_COUNTS: dict[str, int] = {
    # feng-zhangjiao 票 01：张角移动版三条 ⇒ 主动技能 20 → 21（黄天）、触发技能 14 → 15
    # （雷击，两条钩子同一条流水线）、能力位 2 → 3（鬼道）。
    # huo-dianwei-mobile 票 01：火包移动版典韦【强袭】⇒ 主动技能 21 → 22。
    # huo-mobile-batch 票 01：庞德【马术】+【猛进】⇒ 锁定技 31 → 32、触发技能 15 → 16。
    # huo-taishici-xunyu 票 01：太史慈【天义】⇒ 主动技能 22 → 23。
    # lei-batch 票 01：郝昭【镇骨】⇒ 触发技能 20 → 21。
    # jie-feng-batch 票 01：界黄忠移动版【烈弓】⇒ 零步技能 29 → 30。
    # lei-shenganning 票 01：神甘宁【魄袭】⇒ 主动技能 26 → 27；【劫营】（三条钩子、
    # 一步选座流水线）⇒ 触发技能 22 → 23；「营」的**标记自身效果**（`carrier = MARKER`，
    # 手写钩子 + 两个修饰器、没有流水线）⇒ 多轮技能 16 → 17。
    # jushou-lusu 票 02：鲁肃【缔盟】（A 族 + 两步座位流水线）⇒ 主动技能 30 → 31。
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】⇒ 主动技能 32 → 33；
    # 票 02：界顾雍移动版【慎行】⇒ 33 → 34。
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】⇒ 主动技能 34 → 35。
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】⇒ 主动技能 35 → 36。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版【渐营】是"钩子 + 非空流水线"的 A 族技能
    # ⇒ 机械谓词落在**触发技能**格（主动技能因此**不加**）⇒ 26 → 27。
    # sp5-pangtong-liuqi 票 01：SP庞统【过论】（A 族 + 两步流水线、无钩子）⇒ 36 → 37。
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】（A 族 + 三步流水线、无钩子）⇒ 37 → 38。
    # sp8-liuyan 票 04：刘焉【立牧】（一步选牌）/ 界大乔【国色】（三步：选项 → 方块牌 → 目标）
    # 从零步改成有步骤的预发动流水线 ⇒ 38 → 40。
    # qunying 票 01：群英包·「锋势」陆逊【谦逊】（A 族 + 流水线、无钩子）⇒ 40 → 41；
    # 票 03b 只把流水线从 1 步改成 3 步（仍是"主动技能"格）⇒ 计数不变。
    # zhujun 票 01：朱儁【佯解】（A 族 + 一步座位流水线、无钩子）⇒ 41 → 42。
    # 背水批·票 01：陈武董袭【奋命】（A 族 + 一步座位流水线）⇒ 42 → 43。
    # yijiang-2011-chengong-masu 票 01：陈宫【明策】（A 族 + 两步预发动流水线、无钩子）
    # ⇒ 43 → 44；票 02：马谡【散谣】（A 族 + 两步预发动流水线、无钩子）⇒ 44 → 45。
    # yijiang-2013-manchong-caochong 票 01：满宠【峻刑】（A 族 + 两步流水线、无钩子）⇒ 45 → 46。
    # feng-simayi 票 01：☆【威临】（A 族 + 座位步流水线、无钩子）⇒ 46 → 47。
    # sp1-xiahouba 票 01：夏侯霸 ☆【挑衅】⇒ 47 → 48。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】（与标版同一段机）⇒ 主动技能 50 → 51。
    # jie-shan-batch 票 03：界姜维【挑衅】（A 族 + 一步座位流水线）⇒ 53 → 54。
    # yijiang-2015-caorui 票 01：曹叡【明鉴】（A 族 + 一步座位流水线、无钩子）⇒ 54 → 55。
    # 兵势篇-节包·势桓阶 ☆【奇策】（A 族 + 一步牌名流水线、预发动）⇒ 56 → 57。
    # shiji-yan-jiangqin 票 01：蒋钦【尚义】⇒ 主动技能 57 → 58；【俭衣】⇒ 锁定技 96 → 97。
    "主动技能": 58,
    # yijiang-2014-round2 票 20：标准 / 界【激将】从「候选提供者」移进「触发技能」
    # （声明级 `flow`：出牌阶段主动使用【杀】的入口）⇒ 27 → 29；候选提供者 5 → 3。
    # sp5-mayunlu-panjun 票 01 / 02：凤魄 / 观微（钩子 + 非空流水线）⇒ 29 → 31。
    # sp5-pangtong-liuqi 票 02：刘琦【问计】（`PHASE_PLAY_START` 钩子 + 两步流水线）
    # ⇒ 31 → 32。
    # shan-baozuoci 票 04：左慈【化身】（三条钩子 + 一条选项流水线）/【新生】（逐点钩子）
    # ⇒ 32 → 34。
    # sp1-sunshangxiang-maliang 票 01：马良【应援】（`MOVE_AFTER` 钩子 + 一步选座流水线）
    # ⇒ 33 → 34；票 02：SP孙尚香【良助】（`RECOVER_AFTER` 钩子 + 一步选项流水线）⇒ 34 → 35。
    # bingshi-jie 票 01：势赵云【武翊】（A 族 + 座位步流水线 + 三条强制钩子）⇒ 35 → 36。
    # jie-yijiang-2014-wuyi-caozhen 票 03：界曹真【司敌】①（`RESOLVE_AFTER_END` 钩子 +
    # 两步座位流水线）⇒ 36 → 37；票 01 界吴懿【奔袭】（`PHASE_PLAY_START` 钩子 + 单步选牌）
    # ⇒ 37 → 38。
    # feng-guanyu 票 01：锋·关羽【单骑】（别人的准备阶段钩子 + 选项步）⇒ 38 → 39。
    # qunying 票 05：群英包·「锋势」祢衡【舌剑】（A 族流水线 + 两条强制钩子）⇒ 39 → 40；
    # 【狂才】（结束阶段钩子 + 两步选项流水线）⇒ 40 → 41。
    # bug-batch 2026q4 票 03：界【遗计】（受伤后钩子 + 五步预发动流水线）⇒ 41 → 42。
    # zhujun 票 01：朱儁【厚俸】（出牌阶段开始钩子 + 一步选项流水线）⇒ 44 → 45。
    # shiji-yong-shenmachao 票 01：神马超【寂灭】（出牌阶段结束时钩子 + 一步座位流水线）
    # ⇒ 45 → 46。
    # 背水批·票 01：陈武董袭【毅烈】（出牌阶段开始钩子 + 一步选项流水线）⇒ 46 → 47。
    # xiuli-qiankun-1 票 02：孙茹【影箭】（准备阶段钩子 + 一步座位流水线）⇒ 47 → 48。
    # yijiang-2013-manchong-caochong 票 01：满宠【御策】（`DAMAGE_AFTER_TAKE` 钩子 + 一步
    # 展示流水线）⇒ 48 → 49；票 02：曹冲【仁心】（`DAMAGE_TAKE` 钩子 + 一步装备牌流水线）⇒ 49 → 50。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】（`PHASE_DRAW` 钩子 + 一步选座流水线）⇒ 50 → 51。
    # xing-ganning 票 03：星甘宁【锦帆】（弃牌阶段开始钩子 + 单步选牌，另带一条强制
    # `MOVE_AFTER` 段）/【射却】（准备阶段钩子 + 一步 `PickProvide`）⇒ 53 → 55。
    # sp1-xiahouba 票 01：夏侯霸 ☆【神速】⇒ 57 → 58。
    # sp2-zhugeke 票 01：诸葛恪移动版【黩武】（A 族座位步流水线 + `NEAR_DEATH_AFTER` 强制段）
    # ⇒ 65 → 66。
    # shan-caiwenji 票 03：蔡文姬【悲歌】（`DAMAGE_AFTER_TAKE` 钩子 + 一步选牌流水线）
    # ⇒ 66 → 67。
    # jie-shan-batch 票 01：界蔡文姬【悲歌】（同形，另起 flow `jie_bange`）⇒ 70 → 71。
    # yijiang-2015-caorui 票 01：曹叡【恢拓】（`DAMAGE_AFTER_TAKE` 钩子 + 一步选座流水线）
    # ⇒ 71 → 72。
    # doudizhu 票 07：地主【飞扬】（非锁定 + `PHASE_JUDGE` 钩子 + 两步流水线）⇒ 触发技能
    # 72 → 73（两条模式规则技能的另一条【跋扈】落「锁定技」格）。
    # 兵势篇-节包·势桓阶【共谋】（准备阶段钩子 + 一步座位流水线）⇒ 73 → 74。
    "触发技能": 74,
    # lin-batch2 票 02：董卓移动版【暴虐】（`DAMAGE_AFTER_DEAL` 零步流水线）⇒ 32 → 33。
    # lin-batch2 票 03：贾诩移动版【乱武】（A 族限定技 + 零步流水线，与【业炎】同格）
    # ⇒ 33 → 34。
    # jushou-lusu 票 01：沮授【渐营】（`USE_ON_USE` 零步流水线）⇒ 零步技能 34 → 35。
    # jushou-lusu 票 02：鲁肃【好施】（`PHASE_DRAW` 零步流水线）⇒ 35 → 36。
    # yijiang-2014 票 09：顾雍【秉壹】（`PHASE_FINISH` 零步流水线 + 手写座位多选面）
    # ⇒ 37 → 38。
    # yijiang-2014 票 08（W4b）：陈群【法恩】（两条状态位钩子 + 零步流水线）⇒ 38 → 39。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版【法恩】（同一份零步流水线，第二条
    # `CATALOG` 条目）⇒ 39 → 40。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版【秉壹】（`PHASE_FINISH` + 各自的零步
    # 流水线，手写主体与 OL 顾雍【秉壹】同一份）⇒ 40 → 41。
    # sp5-pangtong-liuqi 票 01 / 02：送丧（`DEATH_ON` + 零步）、展骥（锁定 + 零步→锁定格）、
    # 屯江（`PHASE_FINISH` + 零步）⇒ 41 → 43。
    # shan-baozuoci 票 04：左慈【新生】（逐点钩子 + 零步流水线）⇒ 43 → 44。
    # shiji-zhi 票 01：神郭嘉【慧识】/【辉逝】/☆【佐幸】是零步主动技（A 族骨架 + 手写
    # 段机）⇒ 44 → 47。
    # sp8-liuyan 票 01：刘焉【图射】（钩子 + 零步流水线）/【立牧】（A 族 + 零步流水线，
    # 选牌 / 使用 / 回复手写在提交点，与界【国色】同形）⇒ 47 → 49。
    # sp8-liuyan 票 04：【立牧】与界【国色】都改成**有步骤**的预发动流水线 ⇒ 两条从
    # 「零步技能」挪到「主动技能」⇒ 零步 49 → 47、主动 38 → 40。
    # sp1-sunshangxiang-maliang 票 02：SP孙尚香 ☆【枭姬】（零步流水线，第三条同形声明）
    # ⇒ 48 → 49。
    # bingshi-jie 票 01：势赵云【摧锋】（四条钩子 + 零步流水线）⇒ 49 → 50。
    # yijiang-2011-xusheng-chunhua 票 01：徐盛移动版【破军】（钩子 + 零步流水线）⇒ 50 → 51；
    # 票 03：界徐盛移动版【破军】（同形）⇒ 51 → 52。
    # 票 02：张春华移动版【伤逝】（四条时机钩子共用一条零步流水线）⇒ 52 → 53。
    # zhujun 票 01：朱儁【拒降】（濒死结算结束后钩子 + 零步流水线）⇒ 54 → 55。
    # shiji-yong-shenmachao 票 01：神马超【霆威】（钩子 + 零步流水线，段机住 effect）
    # ⇒ 55 → 56。
    # 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）：【神霈】/ ☆【回天】两条零步
    # ⇒ 57 → 59；【星魂】带 `deck_arrange` ⇒ 排到「排列技能」格 5 → 6。
    # xiuli-qiankun-1 票 01：凌操【独进】（`PHASE_DRAW` 钩子 + 零步流水线）⇒ 59 → 60。
    # 票 03：留赞【奋音】（`USE_ON_USE` 零步流水线 + 两条簿记钩子）⇒ 60 → 61。
    # yijiang-2013-manchong-caochong 票 02：曹冲【称象】（受伤后钩子 + 零步流水线，手写多选面
    # 住 effect）⇒ 62 → 63。
    # zhugejin-sp-mou 票 01：诸葛瑾【明哲】（D 族零步流水线）⇒ 63 → 64。
    # bingshi-shi-zhonghui 票 12：势钟会【肆恣】（A 族 + 零步流水线）⇒ 68 → 69。
    # sp12-wangyuanji 票 01：王元姬 ☆【明哲】（D 族零步流水线）⇒ 76 → 77。
    # jie-shan-batch 票 02：界邓艾【屯田】/ ☆【急袭】（都是零步流水线）⇒ 84 → 86。
    # jie-shan-batch 票 04：界左慈【化身】（两条零步流水线 + 手写主体）/【新生】（零步流水线）
    # ⇒ 86 → 88。
    # yijiang-2015-caorui 票 01：曹叡【兴衰】（`NEAR_DEATH_ENTER` 钩子 + 零步流水线 +
    # 逐座询问住 effect）⇒ 88 → 89。
    # bingshi-qi-dengai 票 01：势邓艾【屯田】/【急袭】（零步流水线 + 钩子）⇒ 89 → 91。
    # 兵势篇-节包·势桓阶【正朔】（A 族限定技 + 零步流水线）⇒ 92 → 93；同门的【共谋】/
    # ☆【奇策】另有非空步骤，分别落「触发技能」/「主动技能」。
    "零步技能": 93,
    # jie-shan-batch 票 03：界姜维 ☆【观星】（单步 Arrange 流水线）⇒ 7 → 8。
    "排列技能": 8,
    # tao-caocao 票 01：韬·曹操【鸿志】⇒ 锁定技 35 → 36；【倡义】（无流水线的钩子段机）
    # ⇒ 多轮技能 14 → 15。
    # huo-wolong-yanliang 票 01：卧龙诸葛【八阵】（锁定技 + 候选生成器）⇒ 锁定技 36 → 37；
    # 【火计】【看破】两条转化声明 ⇒ 转化技 15 → 17。
    # lin-batch 票 01：神曹操移动版【归心】（手写逐座位循环、无流水线）⇒ 多轮技能 19 → 20；
    # 【飞影】（锁定技 + 纯修饰器）⇒ 锁定技 37 → 38。
    # lin-batch 票 02：孙坚移动版【英魂】（准备阶段钩子 + 两步流水线）⇒ 触发技能 23 → 24。
    # lin-batch 票 03：徐晃移动版【断粮】（单源转化声明 + 距离修饰器）⇒ 转化技 18 → 19。
    # lin-batch2 票 01：曹丕移动版【行殇】（`DEATH_ON` + 零步流水线）与【颂威】（判定族
    # 零步流水线）⇒ 零步技能 30 → 32；【放逐】（受伤后钩子 + 单步选座流水线）⇒ 触发技能
    # 24 → 25。
    # lin-batch2 票 02：董卓移动版【暴虐】（零步流水线）⇒ 零步技能 32 → 33；【肉林】/
    # 【崩坏】（锁定技）⇒ 锁定技 38 → 40；【酒池】（单源转化）⇒ 转化技 19 → 20。
    # yijiang-2011-xusheng-chunhua 票 01：徐盛【破军】的**归还段**（标记载体的手写
    # TURN_END 强制钩子、无流水线）⇒ 20 → 21；票 03：界徐盛版的归还段 ⇒ 21 → 22。
    # mou-gong-tong 票 01：谋刘赪【掠影】【莺舞】（手写段机、无流水线）⇒ 22 → 24。
    # bug-batch 2026q4 票 03：界【遗计】迁预发动流水线（移入「触发技能」格）⇒ 24 → 23。
    # zhujun 票 02：整肃的两条**标记自身效果**（标记载体、手写强制钩子、无流水线）
    # ⇒ 23 → 25。
    # yijiang-2011-chengong-masu 票 02：马谡【制蛮】（手写伤害时钩子、无流水线）⇒ 25 → 26。
    # feng-simayi 票 01：【鹰视】/【锋藏】（钩子族、无流水线）⇒ 27 → 29。
    # mou-gongsunzan 票 01：谋公孙瓒【义从】/【趫猛】（钩子族、手写询问、无流水线）⇒ 29 → 31。
    # sp1-fuwan-dingfeng 票 01：伏完【谋溃】（逐目标手写钩子 + 被【闪】抵消的强制接缝、
    # 无流水线）⇒ 32 → 33。
    # jie-huo-pangde 票 01：界庞德移动版【鞬出】（逐目标手写钩子：帧标签 + 搬牌，无流水线，
    # 与【谋溃】同格）⇒ 33 → 34。
    # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【落英】（手写 MOVE_AFTER 钩子）⇒ 36 → 38。
    # mo-guanyu 票 01 / 03：鸷烈境标记自身效果 ⇒ 38 → 39。
    # mo-realm 票 02：魔曹植「幽思境」的魔境效果定义（REALM、手写强制钩子）⇒ 39 → 40。
    # yijiang-2015-caorui 票 01：曹叡两枚**标记自身效果**（明鉴的下个回合加成 / 兴衰的
    # `NEAR_DEATH_AFTER` 延时受害，都是标记载体 + 手写强制钩子、无流水线）⇒ 40 → 42。
    "多轮技能": 42,
    # lin-batch2 票 03：贾诩移动版【完杀】/【帷幕】（两条纯修饰器）⇒ 锁定技 40 → 42。
    # jushou-lusu 票 01：沮授【矢北】（锁定技 + 受伤后钩子、无流水线）⇒ 锁定技 42 → 43。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版【矢北】（锁定技 + 开局护甲 / 受伤后
    # 两条钩子、无流水线）⇒ 43 → 44。
    # sp5-mayunlu-panjun 票 01 / 02：马术 / 公清（纯修饰器）⇒ 44 → 46。
    # sp5-pangtong-liuqi 票 01 / 02：展骥（锁定 + 帧标签钩子）⇒ 46 → 47。
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】（锁定 + 使用 / 打出双钩子、无流水线）
    # ⇒ 47 → 48。
    # yijiang-2014-round3 票 01：吴懿【奔袭】（锁定 + 五条纯修饰器、零询问、无流水线）
    # ⇒ 48 → 49。
    # sp1-sunshangxiang-maliang 票 01：马良【自书】（锁定技 + 钩子、无流水线）⇒ 49 → 50。
    # m7-script-mode 票 26：遗物六条（全部锁定：一条 GAME_START 钩子 + 五条纯修饰器）
    # ⇒ 50 → 56。
    # m7-script-mode 票 27：NPC 技能四条（全部锁定：三条纯修饰器 + 一条造伤后钩子）
    # ⇒ 56 → 60。
    # yijiang-2011-xusheng-chunhua 票 02：张春华移动版【绝情】（锁定 + 「伤害结算开始前」
    # 的整段改写段、无流水线）⇒ 60 → 61。
    # feng-guanyu 票 01：锋·关羽【义云】（锁定技 + 零步流水线）⇒ 61 → 62。
    # qunying 票 01：群英包·「锋势」陆逊【连营】（锁定技 + 三条 MOVE_AFTER 强制钩子 +
    # 兑现钩子 + 两个修饰器）⇒ 62 → 63。
    # shiji-yong-shenmachao 票 01：神马超【驭雳】（锁定技 + 两条强制伤害钩子、无流水线）
    # ⇒ 63 → 64。
    # 背水批·票 03：谋田豫【扬师】（锁定技 + 一条强制伤害后钩子、无流水线）⇒ 64 → 65。
    # 同票：【天涛】= 锁定技 + 结束阶段阶段体（零步流水线、不问）⇒ 65 → 66。
    # yijiang-2011-chengong-masu 票 01：陈宫【智迟】（锁定技 + 一条伤害后强制钩子 +
    # EFFECTIVENESS 修饰器，无流水线）⇒ 66 → 67。
    # xiuli-qiankun-1 票 02：孙茹【释衅】（锁定技 + 一条伤害时强制钩子 + `PREVENTED`，
    # 无流水线）⇒ 67 → 68。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】（锁定技 + 三个写前 / 资格挂点，无流水线）
    # ⇒ 68 → 69。
    # mou-gong-zhi-mouliubei 票 03：谋刘备【章武】声明了 `virtual_type_ids`（颜色句的转化半）
    # ⇒ 按机械判据落「转化技」格，**不进**本格（与【武神】同姿态）。
    # bingshi-shi-zhonghui 票 12：势钟会【挟志】/【克昌】（锁定技、无流水线）⇒ 71 → 73。
    # sp1-xiahouba 票 01：夏侯霸【豹变】/ ☆【咆哮】⇒ 73 → 75。
    # shan-shenzhaoyun 票 08a：神赵云【绝境】（锁定技、无流水线）⇒ 76 → 77。
    # sp12-wangyuanji 票 01：王元姬【谦冲】/【尚俭】/ ☆【帷幕】三条锁定技 ⇒ 79 → 82。
    # sp10-zhangyi 票 01：张翼【执义】（锁定技 + 结束阶段流水线）⇒ 82 → 83。
    # sp6-quyi 票 01：麹义【伏骑】/【骄恣】（锁定技、无流水线）⇒ 83 → 85。
    # shan-caiwenji 票 03：蔡文姬【断肠】（锁定技 + 零询问纯 handler，无流水线）⇒ 85 → 86。
    # jie-huo-pangde 票 01：界庞德移动版【马术】（纯修饰器、无流水线）⇒ 86 → 87。
    # jie-shan-batch 票 01：界蔡文姬【断肠】（同形 handler）⇒ 90 → 91。
    # mo-guanyu 票 01 / 03：毒侵 / 陷围 / 凶变 ⇒ 91 → 94。
    # doudizhu 票 07：地主【跋扈】（锁定技 + 准备阶段强制钩子 + 静态 `COUNT_LIMIT` 修饰器、
    # 无流水线）⇒ 94 → 95。
    # bingshi-qi-dengai 票 01：势邓艾【凿险】（锁定 + 消耗蓄力点接缝、无流水线）⇒ 95 → 96。
    "锁定技": 97,
    # mou-gong-zhi-mouliubei 票 03：谋刘备【章武】声明了 `virtual_type_ids`（颜色句的转化半，
    # 逐张当雷 / 火【杀】）⇒ 22 → 23（锁定技因此仍是 71，与【武神】同姿态）。
    # shan-shenzhaoyun 票 08a：神赵云【龙魂】（散装转化）⇒ 24 → 25。
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【翊赞】（可变张数 + 多产物的散装转化）⇒ 25 → 26。
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】（与标版同姿态）⇒ 26 → 27。
    # mo-guanyu 票 01：武魔（三产物散装转化）⇒ 28 → 29。
    "转化技": 29,
    # zhugejin-sp-mou 票 05：诸葛瑾【缓释】⇒ 4 → 5。
    "能力位": 6,
    "候选生成器": 1,
    # sp2-zhugeke 票 01：诸葛恪移动版【傲才】（九扇要牌窗口的提供者、无流水线 / 钩子）⇒ 3 → 4。
    # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【酒诗】（濒死求桃窗口的提供者 + A 族主动档；
    # 零步流水线 ⇒ 不命中「主动技能」/「触发技能」两条机械谓词）⇒ 4 → 6。
    "候选提供者": 6,
    # shiji-zhi 票 01：神郭嘉【天翊】（觉醒技 + 零步流水线）⇒ 3 → 4。
    # sp1-sunshangxiang-maliang 票 02：SP孙尚香【返乡】⇒ 4 → 5。
    # feng-guanyu 票 01：锋·关羽【心汉】（觉醒技 + 零步流水线）⇒ 5 → 6。
    # bingshi-shi-zhonghui 票 12：势钟会【迂难】（觉醒技、NEAR_DEATH_ENTER 首个载体）⇒ 8 → 9。
    # feng-simayi 票 01：【覆朝】（觉醒技）⇒ 9 → 10。
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【龙渊】（准备阶段零步流水线）⇒ 14 → 15。
    # shan-dengai 票 01：神话再临-山包·邓艾三条 ⇒ 触发技能 +1（屯田）、觉醒技 +1（凿险）、
    # 主动技能 +1（☆急袭）。
    # yijiang-2011-caozhi 票 02：界曹植【成章】⇒ 16 → 17。
    # jie-shan-batch 票 02：界邓艾【凿险】（觉醒技）⇒ 17 → 18。
    # jie-shan-batch 票 03：界姜维【志继】（觉醒技）⇒ 18 → 19。
    "觉醒技": 19,
    # shanbao-sunce 票 01：神话再临-山包·孙策五条 ⇒ 零步技能 +3（激昂 / 制霸 / ☆英姿）、
    # 触发技能 +1（☆英魂）、觉醒技 +1（魂姿）——分类理由见 :data:`SKILL_SHAPE` 尾注。
    # shanbao-sunce 票 02：界孙策五条 ⇒ 零步技能 +2（激昂 / 制霸）、触发技能 +1（英魂）、
    # 觉醒技 +1（魂姿）、锁定技 +1（☆英姿 = 锁定 + 手牌上限替换式）。
}
"""每格的条数（spec §4.4；M6 票 18 后
17 + 13 + 26 + 3 + 13 + 30 + 13 + 2 + 1 + 5 + 2 = 125）。

票 03 的三条：**苦肉**是零步主动技（裸发动，无步骤 ⇒ 机械形态落在「零步技能」格）；
**克己**是阶段体零步技（同格）；**奇袭**是单源转化（转化技格）。票 04 的四条：**义绝**
是三步主动技（主动技能格）；**武圣**（界）是转化技；**马术**（界）是锁定技；**铁骑**（界）
是逐目标手写的多段钩子（多轮技能格）。票 05 的两条：**替身**是阶段体零步技（零步技能格），
**咆哮**（界）是锁定技（锁定技格）。票 06 的六条：**荐言** / **攻心**是两个 ☆ 主动技
（主动技能格）；**诛害**是结束阶段触发技（触发技能格）；**克己**（界）是阶段体零步技
（零步技能格）；**潜心** / **勤学**按 `skill_type = AWAKENING` 单列「觉醒技」格——
它们不是锁定技（不并进 ``locked``），"强制发动"由派发环按类型判。票 07 的四条：
**奇袭**（界）是转化技（与标准甘宁共用一行声明）；**奋威**是手写的"逐目标选无效"循环
（多轮技能格）；**离间**（界）是三步主动技（主动技能格）；**闭月**（界）是零步阶段体
（零步技能格）。票 08 的六条：**反间**（界）是两步主动技（主动技能格）；**集智**（界）
是零步（零步技能格）；**清俭**是 MOVE_AFTER 钩子 + 两步流水线（触发技能格）；**刚烈**
（界）是手写多轮（多轮技能格）；**英姿**（界）/ **奇才**（界）是锁定技。票 09 的两条：
**洛神**（界）与标准版共用同一条手写多轮循环（多轮技能格）；**倾国**（界）与标准版共用
同一条转化声明（转化技格）。票 11 的一条：**博图**是回合结束时触发的零步技（零步技能格）。
票 10 的两条：**谦逊**是生效时触发的零步技（零步技能格，
放置区的三项声明在数据里）；**连营**（界）是逐座选人的手写多轮（多轮技能格）。票 14 的
六条：**奸雄**（界，拿牌 + 摸一张）/ **裸衣**（界，亮三张 → 拿 → 跨回合 +1）是零步；
**反馈**（界，共用标准版的一步选牌流水线）/ **突袭**（界，阶段体 + 座位步）是触发技能；
**鬼才**（界）是能力位；**护驾**（界）是候选提供者（①）且另带②的两条零步钩子——
它按"候选提供者单列"归格，零步判据因此**排除**提供者（与"锁定技 / 觉醒技单列"同一条
互斥纪律）。锁定技牌面写
"锁定技"，故即使英姿带一条零步阶段体流水线也按**类型**归「锁定技」格（零步格因此
**互斥纪律）。锁定技牌面写
"锁定技"，故即使英姿带一条零步阶段体流水线也按**类型**归「锁定技」格（零步格因此
**排除**锁定技，见 :func:`test_every_shape_has_the_documented_count_and_members`)。
票 15 的四条：**天妒**（界，与标准版共用零步流水线）/ **忘隙**（手写回调，多轮格）与
标准版两张同格；**恂恂**是固定切分 2 / 2 的排列技能（排列格）；**遗计**（界）是手写的
"摸两张 → 逐张选择收牌人"多轮（多轮格）。"""

STEP_LANGUAGE_SHAPES: frozenset[str] = frozenset(
    {"主动技能", "触发技能", "零步技能", "排列技能", "觉醒技"}
)
"""在步骤语言内的五个形态（票 12 后 183 条 = 46 + 53 + 69 + 6 + 9）。觉醒技通常也走
``SkillFlow``（【潜心】零步、【勤学】一步选项）；首个例外 = 【迂难】（票 11：`NEAR_DEATH_ENTER`
觉醒段 + 两条簿记钩子，效果即时、全程不问 ⇒ 无流水线），边界判据里显式对齐。"""

IN_STEP_LANGUAGE: frozenset[str] = frozenset(
    skill_id
    for skill_id, shape in SKILL_SHAPE.items()
    if shape in STEP_LANGUAGE_SHAPES
)
"""在步骤语言内（票 12 后 183）：**派生**自 :data:`SKILL_SHAPE` 的五个步骤语言形态。

W6-07 / 评审 J7：这里原先手抄了 19 个 id，与 `SKILL_SHAPE` 是同一份事实的两份拷贝——
形态表一改，第二份名单就悄悄过期。现在它只是那张表的一个投影；真正的判据留在
:func:`test_the_step_language_boundary_is_exactly_the_flow_backed_skills`（"内 == 有
`flow_for`"，扣除"觉醒技但无流水线"那一类），不是这行的规模。
"""

OUTSIDE_STEP_LANGUAGE: frozenset[str] = frozenset(SKILL_SHAPE) - IN_STEP_LANGUAGE
"""不在步骤语言内（票 12 后 133）：多轮 27 + 锁定 73 + 转化 23 + 能力位 6 + 候选生成器 1 +
候选提供者 3。

同样**派生**（:data:`SKILL_SHAPE` 减 :data:`IN_STEP_LANGUAGE`）；133 这个数由
`SHAPE_COUNTS` 的其余六格加出来，测试里另有一条规模断言。
"""

ZERO_STEP_SKILL_IDS: tuple[str, ...] = tuple(
    skill_id for skill_id, shape in SKILL_SHAPE.items() if shape == "零步技能"
)
"""W6-01 的零步技能（spec §4.1）：连营 / 枭姬 / 奸雄 / 天妒 / 英姿 / 闭月 / 铁骑，
M6 票 01 加【裸衣】、票 02 加【集智】、票 03 加【克己】/【苦肉】、票 06 加界【克己】、
票 07 加界【闭月】、票 10 加界【谦逊】、票 11 加界【博图】、票 14 加界【奸雄】/界【裸衣】、
票 15 加界【天妒】、票 03 加风包【烈弓】（共 25 条；觉醒技【潜心】虽有零步流水线，
按类型单列「觉醒技」格，不在此列）。

W6-07 / 评审 J7：**派生**自 :data:`SKILL_SHAPE` 的「零步技能」那一格（原先手抄 7 个 id）。"""


def _shape_members(shape: str) -> frozenset[str]:
    """某个形态在静态表里的技能集合。"""
    return frozenset(
        skill_id for skill_id, assigned in SKILL_SHAPE.items() if assigned == shape
    )


def _flow_steps(skill_id: str):
    """``flow_for`` 的步骤元组；没有流水线 ⇒ ``None``（零步技能是 ``()``，不是 ``None``）。"""
    flow = flow_for(skill_id)
    return None if flow is None else flow.steps


def _flow_backed_active_ids() -> frozenset[str]:
    """机械读出的「主动技能」格：有**非空**流水线、没有钩子 / 接缝。

    两处读它（一处形态、一处边界），免得同一条谓词抄两遍就悄悄漂移：
    :func:`test_every_shape_has_the_documented_count_and_members` 的逐格核对，与
    :func:`test_the_step_language_boundary_is_exactly_the_flow_backed_skills` 的
    "提供者里谁按主动技列格"（移动版于吉【蛊惑】同时有出牌阶段的流水线与提供者入口）。
    """
    return frozenset(
        skill_id
        for skill_id, definition in CATALOG.items()
        if (_steps := _flow_steps(skill_id)) is not None
        and _steps != ()
        and not definition.hooks
        and not definition.seams
    )


# ---------------------------------------------------------------------------
# W6 / F2（yijiang-2014-round2 票 06）：A 族声明也能带钩子
# ---------------------------------------------------------------------------


def _triggered_ids() -> frozenset[str]:
    """机械读出的「触发技能」格：**非空**流水线 + 钩子 / 接缝（觉醒 / 排列 / 锁定各单列）。

    与 :func:`_flow_backed_active_ids` 同形、同为两处读取：形态逐格核对，以及"提供者里谁
    已经被别的格认领"。后者的第二个消费者是界【渐营】（yijiang-2014-round2 票 17）：
    ① 的钩子 + ② 的两步流水线让它进「触发技能」格，而它同时登记了 ② 的**提供者**入口
    （`PROVIDERS` 里有它，与【蛊惑】同姿态）——本表**一格一技**，故这里按同一条互斥纪律
    把它从「候选提供者」那一格扣掉（界【护驾】的 ② 钩子是**零步**、不命中"非空流水线"，
    仍按「候选提供者」列格）。标准 / 界【激将】（yijiang-2014-round2 票 20）同理：出牌阶段
    主动使用【杀】的声明级流水线让它们进了本格，候选提供者那一格因此扣掉它们。

    **转化那一半带非空流水线的**同样扣掉（mou-gong-neng-zhangliao-guanyu 票 04：谋关羽
    【武圣】= `CANDIDATES` 三产物 + 出牌阶段开头的座位步流水线）——与锁定 / 觉醒 / 排列
    同一条"一格一技"互斥纪律：转化是主格（【双雄】姿态），非空流水线只是它的执行形状。
    与「锁定技」那条排除同形：`virtual_type_ids` 一旦声明，本格就不认领它。
    """
    return frozenset(
        skill_id
        for skill_id, definition in CATALOG.items()
        if (_steps := _flow_steps(skill_id)) is not None
        and _steps != ()
        and (definition.hooks or definition.seams)
        and definition.deck_arrange is None
        and definition.skill_type is not SkillType.AWAKENING
        and not definition.locked
        and not definition.virtual_type_ids
    )


def test_an_active_declaration_can_carry_hooks_and_a_flow_in_one_definition(monkeypatch):
    """``ActiveSkill.hooks`` 由声明透传进**同一条** ``SkillDef``（缺省空 ⇒ A 族既有声明零改动）。

    为什么必须住进**同一条**声明：``CATALOG`` 是 ``{skill_id: definition}`` 的字典推导，
    同 id 的后者**静默覆盖**前者——下面用两条同 id 的定义把这条语义钉出来；一条声明同时带
    钩子与 A 族流水线（界【渐营】的 ① + ②）才让两半都留下。
    """
    from sgs.skills import active as active_module
    from sgs.skills.active import ActiveSkill, active_skill_definitions
    from sgs.skills.catalog import CarrierKind, Hook, SkillDef
    from sgs.skills.flow import PickCards, SkillFlow
    from sgs.skills.preactivation import _build_flows

    def _noop(host, frame):
        del host, frame
        return None

    def _effect(host, frame, answers):
        del host, frame, answers
        return None

    hook = Hook(Timing.PHASE_DRAW, handler=_noop)
    flow = SkillFlow(
        name="w6_f2_probe",
        steps=(PickCards(zones=(Zone.HAND,), lo=1, hi=1),),
        effect=_effect,
    )
    declaration = ActiveSkill(
        "w6_probe",
        "f2",
        lambda state, context, current: current,
        flow=flow,
        hooks=(hook,),
        requirement="探针：一条声明同时带钩子与 A 族流水线",
    )
    monkeypatch.setattr(active_module, "ACTIVE_SKILLS", (declaration,))

    (definition,) = active_skill_definitions()

    assert definition.skill_id == "hero.w6_probe.f2"
    assert definition.hooks == (hook,), "缺失 F2 时这里恒为 ()（透传就是那 1 行）"
    assert [modifier.point for modifier in definition.modifiers] == [
        ModifierPoint.CANDIDATES
    ], "A 族的候选挂点仍在这一份定义上"
    flows = _build_flows(active=(declaration,), catalog={definition.skill_id: definition})
    assert flows[definition.skill_id] == ((None, flow),), "同一份声明的非空流水线照样登记"

    hooks_only = SkillDef(
        skill_id=definition.skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(hook,),
    )
    # CATALOG 的合并姿态是 `{skill_id: definition}` 的字典推导：同 id 的**后者胜**。
    split = {item.skill_id: item for item in (definition, hooks_only)}
    assert split[definition.skill_id] is hooks_only
    assert split[definition.skill_id].modifiers == (), (
        "拆成两条同 id 的声明 ⇒ 后者整条覆盖前者（这里 A 族候选挂点消失）；F2 就是修这个"
    )


def test_the_skill_shape_table_covers_the_catalog_exactly_once() -> None:
    """168 条恰好一形态：键 = ``CATALOG`` 的键、值 = 11 个形态闭集之一。"""
    assert set(SKILL_SHAPE) == set(CATALOG)
    # lin-batch2 票 03：三条新技能进 CATALOG / SKILL_SHAPE ⇒ 185 → 188。
    # jushou-lusu 票 01：沮授两条 ⇒ 188 → 190；票 02：鲁肃两条 ⇒ 190 → 192。
    # jie-feng-batch2 票 01：界夏侯渊移动版【神速】⇒ 192 → 193；票 02：界张角三条 ⇒ 193 → 196。
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】⇒ 196 → 197；票 02：界顾雍移动版 ⇒ 198。
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】⇒ 198 → 199。
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】⇒ 199 → 200；票 09 补【秉壹】⇒ 201。
    # yijiang-2014 票 08（W4b）：陈群【法恩】（零步流水线）⇒ 201 → 202。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版两条（渐营 / 矢北）⇒ 202 → 204。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版【法恩】（零步技能）⇒ 204 → 205。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版【秉壹】（零步技能）⇒ 205 → 206。
    # sp5-mayunlu-panjun 票 01 / 02：SP武将组5 四技（触发 2 / 锁定 2）⇒ 206 → 210。
    # sp5-pangtong-liuqi 票 01 / 02：五技（主动 1 / 触发 1 / 零步 2 / 锁定 1）⇒ 210 → 215。
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】⇒ 221 → 222（主动技能 37 → 38）。
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】⇒ 222 → 223（锁定技 47 → 48）。
    # bingshi-jie 票 01：势赵云两条（武翊 / 摧锋）⇒ 232 → 234。
    # m7-script-mode 票 26：遗物六条（锁定技格）⇒ 236 → 242。
    # m7-script-mode 票 27：NPC 技能四条（全部锁定、无流水线 ⇒ 锁定技格）⇒ 242 → 246。
    # 背水批·票 02 / 03：谋田豫两条（震袭 / 扬师）⇒ 275 → 276（武将技 237 → 238）。
    # xiuli-qiankun-1 票 01：凌操【独进】（零步技能）⇒ 284 → 285。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】（锁定技）⇒ 288 → 289。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】（触发）/【明哲】（零步）⇒ 297 → 299。
    # zhugejin-sp-mou 票 05：诸葛瑾【缓释】（能力位）⇒ 299 → 300。
    # mou-gong-zhi-mouliubei 票 03：谋刘备【章武】（锁定技 + 两条 `DEATH_AFTER` 强制钩子 +
    # 三个修饰器，无流水线）⇒ 305 → 306。
    # bingshi-shi-zhonghui 票 12：势钟会四条（零步 1 / 锁定 2 / 觉醒 1）⇒ 312 → 316。
    # xing-ganning 票 03：星甘宁两条（都是「触发技能」）⇒ 316 → 318。
    # shan-shenzhaoyun 票 08a：神赵云两条（绝境 / 龙魂）⇒ 345 → 347。
    # script-batch-2 票 02：孙子兵法（锁定技）⇒ 347 → 348。
    # sp10-zhangyi 票 01：张翼【执义】（锁定技）⇒ 367 → 368。
    # sp6-quyi 票 01：麹义【伏骑】/【骄恣】（都是锁定技）⇒ 368 → 370。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】（主动技能）⇒ 377 → 378。
    # sp8-luzhi 票 01：鲁芝【清忠】（触发）/【卫境】（主动）⇒ 378 → 380。
    # jie-huo-pangde 票 01：界庞德移动版【马术】（锁定技）/【鞬出】（触发技能）⇒ 380 → 382。
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】（转化技）⇒ 382 → 383。
    # jie-shan-batch 票 01：界蔡文姬两条 ⇒ 400 → 402（形态表按 CATALOG 逐条覆盖）；
    # 票 02：界邓艾三条 ⇒ 402 → 405；票 03：界姜维三条 ⇒ 405 → 408；
    # 票 04：界左慈两条 ⇒ 408 → 410；mo-guanyu 票 01 / 03：魔·关羽四条 + 鸷烈境标记效果
    # 定义 ⇒ 410 → 415；mo-realm 票 02：魔曹植「幽思境」的魔境效果定义（REALM）⇒ 415 → 416。
    # doudizhu 票 07：地主两条模式规则技能（飞扬 / 跋扈）⇒ 421 → 423。
    # 兵势篇-节包·势桓阶三条（共谋 / 正朔 / ☆奇策）⇒ 428 → 431。
    assert len(SKILL_SHAPE) == len(CATALOG) == 433
    assert set(SKILL_SHAPE.values()) == set(SHAPE_COUNTS)
    assert len(SHAPE_COUNTS) == 11, (
        "原来 12 格；「手写主动技」那一格随票 04 §3 的预发动改造**消失**"
        "（它唯一的成员【蛊惑】归「主动技能」）"
    )
    assert all(SKILL_SHAPE.values()), "表里没有空形态"


def test_every_shape_has_the_documented_count_and_members() -> None:
    """逐格核条数，并用既有声明复核能机械读出的形态（读法不是手抄愿望）。"""
    actual_counts = {shape: len(_shape_members(shape)) for shape in SHAPE_COUNTS}
    assert actual_counts == SHAPE_COUNTS

    def skills(predicate) -> frozenset[str]:
        return frozenset(
            skill_id
            for skill_id, definition in CATALOG.items()
            if predicate(definition)
        )

    awakening = skills(lambda definition: definition.skill_type is SkillType.AWAKENING)
    # 觉醒技按**类型**单列一格；两条觉醒技都有流水线（零步 / 一步），故从"零步 / 触发"
    # 两个机械谓词里排除，避免一条技能落进两格。
    active = _flow_backed_active_ids()
    # lin-batch2 票 02：**锁定技按类型单列一格**（与 :data:`zero_step` 同一条互斥纪律）。
    # 董卓移动版【崩坏】是第一条"锁定 + 非空流水线 + 带钩子"的技能（界【英姿】也锁定，
    # 但它的流水线是零步 ⇒ 本来就落在零步谓词之外），不扣掉它就会同时进「触发技能」格。
    triggered = _triggered_ids()
    # 「主动技能」这一格要在 providers 之前定格：移动版于吉【蛊惑】**同时**是有流水线的
    # 主动技与提供者（出牌阶段入口 + "需要牌时"的提供者），而本表一格一技，取它更根本的
    # 那一格——发动主体是那条两步流水线（提供者只是它的第二个入口）。故 providers 这里
    # 扣掉 flow-backed 的主动技（与"锁定技 / 觉醒技单列"同一条互斥纪律）。
    # 界【渐营】（yijiang-2014-round2 票 17）同理：① 的钩子 + ② 的两步流水线让它按
    # 「触发技能」列格，② 的提供者入口是第二条路 ⇒ 也从 providers 扣掉（`_triggered_ids`）。
    providers = (
        frozenset(PROVIDERS) | {"equip.eight_diagrams"}
    ) - active - triggered
    zero_step = frozenset(
        skill_id
        for skill_id in CATALOG
        # 锁定技按**类型**单列一格（界【英姿】带一条零步阶段体流水线也是锁定技），
        # 故零步格排除锁定技——与"觉醒技单列"同一条互斥纪律。
        # 同理：候选提供者（界【护驾】）带 ② 的零步钩子，仍按"提供者"单列一格。
        # huo-wolong-yanliang 票 02：【双雄】是"零步阶段体 + 转化那一半"的第一条——
        # 它同时满足"零步"与"声明了 virtual_type_ids"两条机械判据，而本表一格一技：
        # 取**转化**那一格（与【连环】同姿态——转化是它的主格，零步只是执行形状）。
        if _flow_steps(skill_id) == ()
        and skill_id not in awakening
        and skill_id not in providers
        and not CATALOG[skill_id].locked
        and not CATALOG[skill_id].virtual_type_ids
        # shiji-yan-shenjiangwei 票 01：【星魂】= 零步流水线 + `deck_arrange` —— 本表一格一技，
        # 取「排列技能」那一格（与"锁定 / 觉醒 / 提供者单列"同一条互斥纪律）。
        and CATALOG[skill_id].deck_arrange is None
    )
    arranged = skills(lambda definition: definition.deck_arrange is not None)
    locked = skills(
        lambda definition: definition.locked and not definition.virtual_type_ids
    )
    conversion = skills(lambda definition: bool(definition.virtual_type_ids))
    ability = skills(
        lambda definition: definition.rejudge_capable
        and not definition.hooks
        and not definition.modifiers
        and not definition.seams
    )
    generator = skills(
        lambda definition: {modifier.point for modifier in definition.modifiers}
        == {ModifierPoint.TARGET_POOL, ModifierPoint.TARGET_COUNT}
    )
    assert _shape_members("主动技能") == active
    assert _shape_members("触发技能") == triggered
    assert _shape_members("零步技能") == zero_step
    assert _shape_members("排列技能") == arranged
    assert _shape_members("锁定技") == locked
    assert _shape_members("觉醒技") == awakening
    assert _shape_members("转化技") == conversion
    assert _shape_members("能力位") == ability
    assert _shape_members("候选生成器") == generator
    assert _shape_members("候选提供者") == providers
    assert set(PROVIDERS) == {
        "hero.caocao.hujia",
        "hero.jie_caocao.hujia",
        "hero.liubei.jijiang",
        "hero.jie_liubei.jijiang",
        # M6 票 01：**非主公技**的提供者（移动版于吉【蛊惑】的"需要牌时"入口）——
        # `PROVIDERS` 由 `register_provider` 在 `catalog.py` 末尾并入，不是靠主公技枚举。
        "hero.yuji_mobile.guohuo",
        # sp2-zhugeke 票 01：诸葛恪移动版【傲才】（九扇"要基本牌"窗口的提供者；无流水线
        # ⇒ 形态表按「候选提供者」单列一格，与【八卦阵】同格）。
        "hero.zhugeke_mobile.aocai",
        # yijiang-2014-round2 票 17：界【渐营】② 接入票 16 登记表里的全部要牌窗口
        # （求桃 / 借刀 / 南蛮 / 万箭 / 决斗 / 乱武 / 护驾 / 激将）。它也带 ① 的钩子 ⇒
        # 形态表按「触发技能」列格（提供者入口只是同一份声明的第二条路）。
        "hero.jie_jushou_mobile.jianying",
        # bingshi-jie 票 01：势赵云【武翊】① 的"视为使用一张【闪】"（`dodge` 窗口）。
        # 它同时是 A 族（出牌阶段视为使用【杀】）+ 三条钩子 ⇒ 形态表按「触发技能」列格。
        "hero.shi_zhaoyun.wuyi",
        # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】③ 的被动入口（七扇"要基本牌"窗口）。
        # 它同时是 A 族（两档预发动流水线）+ ① 的阶段起点钩子 ⇒ 形态表按「触发技能」列格。
        "hero.mou_liubei.rende",
        # qunying 票 05：群英包·「锋势」祢衡【舌剑】——两条路共用一份回调：
        # ① 借刀 / 乱武（自己付牌，只在自己出牌阶段内）；② 【闪】窗口里由**这张【杀】的目标**
        # 付牌（跨座位，候选追加走本技能自己的 `CANDIDATES`）。同样按「触发技能」列格。
        "hero.qunying_niheng.shejian",
        # sp8-luzhi 票 01：鲁芝【卫境】（五扇 USE 窗口的提供者 + A 族主动档）。它没有钩子 /
        # 接缝 ⇒ `providers` 那一轮被 `active`（flow-backed 主动技）扣掉，形态表按「主动技能」
        # 列格；提供者入口只是同一份声明的第二条路（与【蛊惑】同姿态）。
        "hero.lu_zhi.weijing",
        # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【酒诗】① 的濒死求桃窗口（产物 = 纯虚拟
        # 【酒】，自救）。同一条声明的另一半是 A 族主动入口（零步流水线）⇒ 形态表按
        # 「候选提供者」列格（steps 是 () ⇒ 不进「主动技能」/「触发技能」两格）。
        "hero.caozhi_mobile.jiushi",
        "hero.jie_caozhi_mobile.jiushi",
    }

    multi_round = _shape_members("多轮技能")
    # yijiang-2011-xusheng-chunhua 票 01：徐盛【破军】的归还段（标记载体、手写钩子）⇒ 21。
    # bug-batch 2026q4 票 03：界【遗计】迁预发动流水线（移出本格）⇒ 24 → 23。
    # zhujun 票 02：整肃的两条标记自身效果（手写强制钩子、无流水线）⇒ 23 → 25。
    # yijiang-2011-chengong-masu 票 02：马谡【制蛮】（手写伤害时钩子、无流水线）⇒ 25 → 26。
    # feng-simayi 票 01：锋·司马懿【鹰视】/【锋藏】（手写钩子、无流水线）⇒ 27 → 29。
    # mou-gongsunzan 票 01：谋公孙瓒【义从】/【趫猛】（手写钩子、无流水线）⇒ 29 → 31。
    # mou-jiangwei 票 01：谋姜维「北伐」（标记自身效果：手写到期钩子 + 一个 `TARGET_POOL`）⇒ 32。
    # sp1-fuwan-dingfeng 票 01：伏完【谋溃】（逐目标手写钩子 + 被【闪】抵消的强制接缝、
    # 无流水线）⇒ 32 → 33。
    # jie-huo-pangde 票 01：界庞德移动版【鞬出】（逐目标手写钩子、无流水线）⇒ 33 → 34。
    # yijiang-2011-caozhi 票 01 / 02：曹植 / 界曹植【落英】（手写钩子、无流水线）⇒ 38。
    # mo-guanyu 票 01 / 03：鸷烈境标记效果（`carrier=MARKER` 的手写钩子）⇒ 38 → 39。
    # mo-realm 票 02：魔曹植「幽思境」的魔境效果定义（`carrier=REALM` 的手写钩子）⇒ 39 → 40。
    # yijiang-2015-caorui 票 01：曹叡的两条**标记自身效果**（[明鉴] 的到期清扫钩子 /
    # [兴衰] 的 `NEAR_DEATH_AFTER` 延时受害，都是 `carrier=MARKER` 的手写钩子）⇒ 40 → 42。
    assert len(multi_round) == 42
    assert all(_flow_steps(skill_id) is None for skill_id in multi_round)
    assert all(
        any(hook.handler is not None for hook in CATALOG[skill_id].hooks)
        for skill_id in multi_round
    ), "多轮技能都保持手写钩子（flow_for is None）"


def test_the_halberd_declares_target_pool_and_target_count_only() -> None:
    """W7-01：【方天画戟】的声明 = ``TARGET_POOL``（空操作）+ ``TARGET_COUNT``（+2）。

    不再有 ``CANDIDATES`` 回调——枚举型追加换成"查询期修正最大目标数"，否则两套会生成
    重复候选（W7 spec §0 第 3 条 / S1）。这条把声明形状本身钉住，形态分类由
    :func:`test_every_shape_has_the_documented_count_and_members` 的谓词复核。

    ``TARGET_POOL`` 是**有意的空操作**（W7 spec §3.2 的"合法性同标准"明写落点），
    W7-03 / D6 复核后保留；它不是靠本测试自证——行为面由
    :func:`test_halberd_target_pool_is_unchanged_by_the_modifier`（池与是否装备方天无关）
    与 :func:`test_halberd_extra_targets_also_read_the_filtered_pool` 两条真行为断言钉住，
    本测试只钉**声明形状**（G2 的形态表同样要求它同时具备这两个点）。
    """
    definition = CATALOG["equip.halberd"]

    assert {modifier.point for modifier in definition.modifiers} == {
        ModifierPoint.TARGET_POOL,
        ModifierPoint.TARGET_COUNT,
    }
    assert not definition.hooks and not definition.seams and not definition.locked


def _modifier_carriers(point: ModifierPoint) -> set[str]:
    """声明了这个挂点的全部技能 id（读 ``CATALOG`` 的修饰器表）。"""
    return {
        skill_id
        for skill_id, definition in CATALOG.items()
        if any(modifier.point is point for modifier in definition.modifiers)
    }


def test_the_target_pool_point_only_carries_legality_add_and_remove() -> None:
    """票 03 的结构性纪律：``TARGET_POOL`` 只做**合法性增删**，不再承担"放宽距离"。

    分工（票 03 spec §1 #2）：

    - 「无距离限制」= ② 的 ``TARGET_RANGE_EXEMPT``（求值在 ③④⑤ **之前**，只让被距离挡掉
      的座位**重新走进**后面的判据）；
    - ``TARGET_POOL`` = ⑤ 的合法性增删。回调**不许**新增池成员——那等于在 ④⑤ 之后复活
      已被判非法的座位（【雄乱】复活【借刀杀人】/拆顺/【乐不思蜀】/【空城】的整类缺陷）。

    这条把**当前的全部消费者**钉成显式名单（名单本身就是"该拦 / 不该拦"的登记）：
    新增一条要同时想清楚它属于哪一半，并证明新增的成员已通过 ③④。行为面的层次由
    ``tests/test_hero_lei.py::test_the_range_exempt_hook_is_evaluated_before_the_target_filters``
    用合成修饰器钉住；本测试只钉**声明形状**。
    """
    assert _modifier_carriers(ModifierPoint.TARGET_POOL) == {
        # 空操作：额外目标与额定目标的合法性检测标准相同（W7-01，行为由方天的两条断言钉）
        "equip.halberd",
        # 下面四条都是"删自己"的"不能成为目标"：
        "hero.zhugeliang.kongcheng",  # 无手牌时不能成为【杀】/【决斗】的目标
        "hero.jie_zhugeliang.kongcheng",
        "hero.luxun.qianxun",  # 不能成为【顺手牵羊】/【乐不思蜀】的目标
        "hero.jiaxu_mobile.weimu",  # 不能成为黑色锦囊牌的目标
        "hero.wangyuanji.weimu",  # 同上（王元姬 ☆【帷幕】由【谦冲】① 视为拥有）
        "hero.lukang_mobile.qianjie",  # 不能成为延时锦囊牌的目标（bug-batch-2026q5 票 08）
        # 「北伐」（mou-jiangwei 票 01）：持标者使用牌时只能指定**该枚标记的来源**或自己
        # （剔除语义；D1-3 / D1-8 / D1-9 见 `06` 账本）。不是"放宽距离"那一半。
        "hero.mou_jiangwei.beifa",
        # 谋关羽【武圣】③（mou-gong-neng-zhangliao-guanyu 票 04）：「你对其使用三张【杀】后，
        # 其不再成为你使用【杀】指定的目标」= 纯**剔除**（hold 该座位），不复活任何被 ③④
        # 挡掉的座位；放宽距离在下面那份名单里（② 的同一个技能、另一个挂点）。
        "hero.mou_guanyu.wusheng",
    }, "TARGET_POOL 只许放合法性增删；'放宽距离'请挂 TARGET_RANGE_EXEMPT"


def test_the_range_exempt_point_carries_the_six_no_distance_consumers() -> None:
    """票 03 的迁移面：五条**修饰器形态**的"无距离限制"技能 + 界武圣② / 武神②。

    【神速】是第六个消费者，但它的豁免由**调用方声明**（``check_targets(...,
    distance_exempt=True)``：那张纯虚拟【杀】不经过常规候选生成），故它没有修饰器、不在这
    份名单里——行为由 ``tests/test_hero_feng.py`` 的神速组钉住。

    界武圣② / 武神② 不在票面的六条名单里，但它们是同一个缺陷类（旧落点
    ``TARGET_POOL`` 并集）⇒ 票面第 3 条"``TARGET_POOL`` 只留合法性增删"要求一并迁移。

    bingshi-shi-zhonghui 票 11 追加势钟会【克昌】1 级（**群势力角色**使用【杀】无距离
    限制，读 ``ctx.subject``）：它是"无距离限制"的同一形状，故挂本挂点；名单总数 / 测试名
    里的"六"由票 12 的统一收口改（本票只落消费者本体）。
    """
    assert _modifier_carriers(ModifierPoint.TARGET_RANGE_EXEMPT) == {
        "hero.taishici.tianyi",  # 【天义】赢 ⇒ 使用【杀】无距离限制
        "hero.zhangxiu.xiongluan",  # 【雄乱】对雄乱目标
        "hero.lukang_mobile.duanyan",  # 【决堰】两个坐骑栏 ⇒ 使用**牌**无距离限制
        "hero.jie_huanggai.zhaxiang",  # 界【诈降】红色【杀】
        "hero.jie_huangzhong_mobile.liegong",  # 界【烈弓】① 距 ≤ 点数
        "hero.jie_guanyu.wusheng",  # 界【武圣】② 方块【杀】
        "hero.shen_guanyu_mobile.wushen",  # 【武神】② 红桃【杀】
        "hero.liuyan.limu",  # 【立牧】② 判定区有牌时对攻击范围内的其他角色无距离（R1）
        "hero.shi_zhaoyun.wuyi",  # 【武翊】③ X ≥ 3 ⇒ 使用基本牌无距离限制（追加全部存活座位）
        "hero.qunying_luxun.lianying",  # 【连营】① 下一张牌无距离限制（qunying 票 01）
        "hero.caochun.shanjia",  # 【缮甲】"你此阶段使用牌无距离限制"（caochun-jie-wolong 票 01）
        # bingshi-shi-zhonghui 票 11：势钟会【克昌】1 级——**群势力角色**（含别人）使用
        # 【杀】无距离限制，读 `ctx.subject` 而不是持有者（Q17A）。
        "hero.shi_zhonghui.kechang",
        # mou-gong-neng-zhangliao-guanyu 票 04：谋关羽【武圣】②「你对其使用【杀】无距离
        # 无次数限制」（选定主公里以外的其他角色后、直至此阶段结束）——距离半边挂本挂点，
        # 次数半边挂 `COUNT_EXEMPT`；③ 的"不再成为目标"是剔除，住 `TARGET_POOL`。
        "hero.mou_guanyu.wusheng",
        # sp12-wangyuanji 票 01：王元姬【谦冲】②「本阶段使用此类型的牌无距离限制」
        # （Q1 = 本阶段；整桌存活座位追加进豁免集，按牌的大类判）。
        "hero.wangyuanji.qianchong",
        # mo-guanyu 票 01：魔·关羽【武魔】二级「你以此法使用的【杀】无距离限制」。
        "hero.mo_guanyu.wumo",
    }


def test_the_step_language_boundary_is_exactly_the_flow_backed_skills() -> None:
    """91 在内 / 83 在外（174 条）：两侧集合显式，且与「有没有 ``SkillFlow``」逐条同源。"""
    inside = frozenset(
        skill_id
        for skill_id, shape in SKILL_SHAPE.items()
        if shape in STEP_LANGUAGE_SHAPES
    )
    outside = frozenset(SKILL_SHAPE) - inside

    # 两侧集合是 ``SKILL_SHAPE`` 的投影（W6-07 / 评审 J7：不再手抄第二份名单）……
    assert inside == IN_STEP_LANGUAGE
    assert outside == OUTSIDE_STEP_LANGUAGE
    # ……真正的判据是它们与**执行路径**逐条同源（形态表若把一条没有 flow 的技能划进来，这里红）。
    # lin-batch2 票 01：曹丕移动版【行殇】/【颂威】（零步）+【放逐】（触发）⇒ 内 92 → 95。
    # lin-batch2 票 02：董卓移动版【暴虐】（零步）⇒ 内 95 → 96；【酒池】（转化）/
    # 【肉林】/【崩坏】（锁定）⇒ 外 86 → 89。
    # lin-batch2 票 03：贾诩移动版【乱武】（零步流水线）⇒ 内 96 → 97；【完杀】/
    # 【帷幕】（纯修饰器、无流水线）⇒ 外 89 → 91。
    # jushou-lusu 票 01：沮授【渐营】（零步流水线）⇒ 内 97 → 98；【矢北】（锁定、无 flow）
    # ⇒ 外 91 → 92。票 02：鲁肃【好施】（零步）/【缔盟】（主动）各一条流水线 ⇒ 内 98 → 100。
    # jie-yijiang-2014-mobile 票 01：界陈群移动版【定品】（两步流水线）⇒ 内 103 → 104；
    # 票 02：界顾雍移动版【慎行】（单步流水线）⇒ 内 104 → 105。
    # yijiang-2014 票 02：一将成名-2014·陈群【定品】（两步流水线）⇒ 内 105 → 106。
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】（单步流水线）⇒ 内 106 → 107。
    # yijiang-2014 票 09：顾雍【秉壹】（零步流水线，形态归「零步技能」）⇒ 内 107 → 108。
    # yijiang-2014 票 08（W4b）：陈群【法恩】（零步流水线，形态归「零步技能」）⇒ 内 108 → 109。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版【渐营】（A 族两步流水线，形态归
    # 「触发技能」）⇒ 内 109 → 110；【矢北】（锁定技、无 flow）⇒ 外 93 → 94。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版【法恩】（零步流水线）⇒ 内 110 → 111。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版【秉壹】（零步流水线）⇒ 内 111 → 112。
    # yijiang-2014-round2 票 20：标准 / 界【激将】带声明级流水线 ⇒ 内 112 → 114、外 94 → 92。
    # sp5-mayunlu-panjun 票 01 / 02：凤魄 / 观微（触发技能，有流水线）⇒ 内 114 → 116；
    # 马术 / 公清（锁定技，纯修饰器）⇒ 外 92 → 94。
    # sp5-pangtong-liuqi 票 01 / 02：过论（主动）/ 问计（触发）/ 送丧 / 屯江（零步）都是
    # 步骤语言形态 ⇒ 内 116 → 120；展骥是锁定技 ⇒ 外 94 → 95。
    # shan-baozuoci 票 04：左慈【化身】（一条选项流水线）/【新生】（零步）都在步骤语言内
    # ⇒ 内 120 → 122（外 95 不变）。
    # shiji-zhi-luotong-chenzhen 票 02：陈震【歃盟】（A 族三步流水线）⇒ 内 126 → 127。
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】（锁定技、无 flow，效果在回调里）
    # ⇒ 外 95 → 96。
    # bingshi-jie 票 01：势赵云【武翊】（触发技能）/【摧锋】（零步技能）⇒ 内 134 → 136。
    # m7-script-mode 票 26：遗物六条都没有流水线（一条 GAME_START 钩子 + 五条纯修饰器）
    # ⇒ 步骤语言外 98 → 104（内 138 不变）。
    # m7-script-mode 票 27：NPC 技能四条同样没有流水线（三条纯修饰器 + 一条造伤后钩子）
    # ⇒ 步骤语言外 104 → 108（内 138 不变）。
    # yijiang-2011-xusheng-chunhua 票 01：徐盛移动版【破军】（零步流水线）⇒ 内 138 → 139；
    # 它的归还段（标记载体、手写钩子、无流水线）⇒ 外 108 → 109。票 03：界徐盛版同形一对
    # ⇒ 内 139 → 140、外 109 → 110。
    # mou-gong-tong 票 01：谋刘赪【掠影】【莺舞】（手写段机、无流水线）⇒ 外 112 → 114。
    # qunying 票 05：群英包·「锋势」祢衡【舌剑】（A 族一步流水线）/【狂才】（两步选项流水线）
    # ⇒ 内 144 → 146（外 115 不变）。
    # bug-batch 2026q4 票 03：界【遗计】从手写多轮迁成预发动流水线 ⇒ 内 146 → 147、
    # 外 115 → 114（同一技能只是从「多轮技能」格移到「触发技能」格）。
    # huangfusong 票 01：皇甫嵩【讨乱】（触发技能）/【势击】（零步技能）各一条流水线
    # ⇒ 内 147 → 149（外 114 不变）；票 03 的【整军】（触发技能）⇒ 内 149 → 150。
    # zhujun 票 01 / 02：内 +3（佯解 / 拒降 / 厚俸，三条都有流水线）、外 +2（整肃的两条
    # 标记自身效果 = 手写强制钩子、无流水线）⇒ 150 / 114 → 153 / 116。
    # shiji-yong-shenmachao 票 01：内 +2（神马超【霆威】零步流水线 /【寂灭】一步座位流水线）、
    # 外 +1（【驭雳】= 两个强制钩子、无流水线）⇒ 153 / 116 → 155 / 117。
    # 背水批·票 01：内 +2（陈武董袭【毅烈】一步选项流水线 /【奋命】一步座位流水线）⇒ 157 / 117。
    # 背水批·票 02：内 +1（谋田豫【震袭】零步流水线）⇒ 158 / 117。
    # 背水批·票 03：外 +1（谋田豫【扬师】锁定技 + 强制钩子、无流水线）⇒ 158 / 118。
    # yijiang-2011-chengong-masu 票 01：内 +1（陈宫【明策】两步预发动流水线）、
    # 外 +1（陈宫【智迟】锁定技 + 强制钩子、无流水线）⇒ 159 / 119 → 162 / 120
    # （中间两批各 +1 / +1 已记在上面的历史注释里）。
    # xiuli-qiankun-1 票 01：内 +1（凌操【独进】零步流水线）⇒ 163 / 121 → 164 / 121。
    # 票 02：内 +1（孙茹【影箭】一步座位流水线）、外 +1（【释衅】锁定技 + 强制钩子、无流水线）
    # ⇒ 164 / 121 → 165 / 122；票 03：内 +1（留赞【奋音】零步流水线）⇒ 165 / 122 → 166 / 122。
    # bug-batch-2026q5 票 08：外 +1（陆抗移动版【谦节】锁定技 + 三个修饰器、无流水线）
    # ⇒ 166 / 122 → 166 / 123。
    # caochun-jie-wolong 票 01：曹纯【缮甲】（零步流水线）⇒ 内 166 → 167。
    # 票 02：界卧龙诸葛移动版三条都不在步骤语言里（八阵锁定 / 火计·看破转化）⇒ 外 123 → 126。
    # yijiang-2013-manchong-caochong 票 01：满宠【峻刑】（主动技能）/【御策】（触发技能）都带
    # 流水线 ⇒ 内 167 → 169（外 126 不变）；票 02：曹冲【称象】（零步）/【仁心】（触发）也在
    # 步骤语言内 ⇒ 内 169 → 171。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】（一步选座）/【明哲】（零步）都在步骤语言内
    # ⇒ 内 171 → 173（外 126 不变）；票 05：诸葛瑾【缓释】（能力位、无流水线）⇒ 外 126 → 127。
    # zhugejin-sp-mou 票 02：谋诸葛瑾【弘援】（触发技能、有流水线）⇒ 内 +1（173 → 174）；
    # 【明哲】（锁定技、按格单列）与【缓释】（能力位、无流水线）⇒ 外 +2（127 → 129）。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】（两档预发动流水线）⇒ 内 174 → 175；
    # 【激将】（钩子 + 手写段机、无流水线）⇒ 外 129 → 130。
    # 票 03：【章武】（锁定技 + 两条强制钩子 + 三个修饰器、无流水线）⇒ 外 130 → 131。
    # bingshi-shi-zhonghui 票 12：势钟会【肆恣】（零步）/【迂难】（觉醒）在步骤语言内 ⇒ 内 +2；
    # 【挟志】/【克昌】（锁定技、无流水线）在步骤语言外 ⇒ 外 +2。
    # xing-ganning 票 03：星甘宁【锦帆】/【射却】各带一条流水线 ⇒ 内 183 → 185（外 133 不变）。
    # feng-simayi 票 01：【覆朝】（觉醒技）/ ☆【威临】（主动技、带座位步流水线）落在步骤语言内
    # ⇒ 内 185 → 187；【鹰视】/【锋藏】没有流水线（形态按机械谓词落「多轮技能」）⇒ 外 133 → 135。
    # mou-gong-neng-zhangliao-guanyu 票 04：谋关羽【武圣】（转化技）/【义绝】（锁定技）都按
    # 形态表单列在步骤语言外 ⇒ 内 198 不变、外 140 → 142。
    # sp12-wangyuanji 票 01：王元姬 ☆【明哲】（零步流水线）在步骤语言内 ⇒ 内 212 → 213；
    # 【谦冲】/【尚俭】/ ☆【帷幕】按形态表单列（锁定技 / 纯修饰器）⇒ 外 149 → 152。
    # shan-caiwenji 票 03：蔡文姬【悲歌】（一步流水线）在步骤语言内 ⇒ 内 215 → 216；
    # 【断肠】（锁定技、纯 handler）在步骤语言外 ⇒ 外 157 → 158。
    # shan-dengai 票 01：邓艾三条都带流水线（屯田 / 凿险 / 急袭 都是**零步**）⇒ 内 216 → 219。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】带一步流水线 ⇒ 内 219 → 220。
    # sp8-luzhi 票 01：鲁芝【清忠】（零步流水线）/【卫境】（一步座位流水线）都在步骤语言内
    # ⇒ 内 220 → 222。
    # yijiang-2011-caozhi 票 02：界曹植【成章】（觉醒技、零步流水线）在步骤语言内 ⇒ 内 226 → 227。
    # mo-caozhi 票 01：魔曹植【维清】（零步流水线）/【黍离】（一步流水线）在步骤语言内
    # ⇒ 内 227 → 229；【式微】（锁定技、无流水线）在外 ⇒ 外 168 → 169。
    # jie-shan-batch 票 01：界蔡文姬【悲歌】（一步流水线）在步骤语言内 ⇒ 内 231 → 232；
    # 票 02：界邓艾三条都带流水线（屯田 / 凿险 / 急袭 都是零步）⇒ 内 232 → 235；
    # 票 03：界姜维三条都带流水线（挑衅一步座位 / 志继零步 / 观星一步排列）⇒ 内 235 → 238。
    # 票 04：界左慈两条都带零步流水线（化身两条 / 新生一条）⇒ 内 238 → 240。
    # doudizhu 票 07：地主【飞扬】（`PHASE_JUDGE` 钩子 + 两步流水线）在步骤语言内 ⇒
    # 内 243 → 244。
    # bingshi-qi-dengai 票 01：势邓艾【屯田】/【急袭】（零步流水线）⇒ 内 244 → 246；
    # 【凿险】（锁定、无流水线）⇒ 外 179 → 180。
    # 兵势篇-节包·势桓阶【共谋】/【正朔】/ ☆【奇策】三条都带流水线 ⇒ 内 248 → 251；
    # 外 180 不变。
    assert len(inside) == 252
    # shan-shenzhaoyun 票 08a：神赵云两条都没有流水线（绝境 = 锁定钩子 + 修饰器；
    # 龙魂 = 散装转化）⇒ 步骤语言外 145 → 147。
    # script-batch-2 票 02：孙子兵法（无流水线）⇒ 外 147 → 148。
    # sp10-zhangyi 票 01：张翼【执义】按形态表单列（锁定技 + 流水线）⇒ 外 153 → 154。
    # sp6-quyi 票 01：麹义【伏骑】/【骄恣】（锁定技、无流水线）⇒ 外 154 → 156。
    # shan-caiwenji 票 03：蔡文姬【断肠】（锁定技、无流水线）⇒ 外 157 → 158。
    # jie-huo-pangde 票 01：界庞德移动版【马术】（纯修饰器）/【鞬出】（手写钩子、无流水线）
    # 都在步骤语言外 ⇒ 外 158 → 160。
    # jie-huo-yanliang 票 01：界颜良文丑移动版【双雄】是"转化那一半带流水线"的姿态（与标版
    # 同一条互斥纪律）⇒ 仍在步骤语言外 ⇒ 外 160 → 161。
    # yijiang-2011-caozhi 票 01 / 02：【落英】×2（无流水线）在步骤语言外 ⇒ 外 164 → 166；
    # 【成章】在内（上一行）⇒ 375 条总数里 227 内 / 168 外…按表核对：外 = 395 − 227 = 168，
    # 其中新增的两条落在 164 → 166（另两处随本批其它票调整）。
    # jie-shan-batch 票 01：界蔡文姬【断肠】（锁定技、无流水线）在步骤语言外 ⇒ 外 169 → 170。
    # mo-guanyu 票 01 / 03：魔·关羽三条锁定 + 武魔转化 + 鸷烈境标记效果在步骤语言外
    # ⇒ 外 170 → 175。mo-realm 票 02：幽思境魔境效果（无流水线）⇒ 外 175 → 176。
    # doudizhu 票 07：地主【跋扈】（锁定技 + 静态 `COUNT_LIMIT` 修饰器、无流水线）⇒
    # 外 178 → 179。
    assert len(outside) == 181
    assert inside.isdisjoint(outside)
    assert inside | outside == set(CATALOG)
    # 与**执行路径**逐条同源（形态表若把一条没有 flow 的技能划进来，这里红）。判据要扣掉
    # **锁定技**：M6 票 08 的界【英姿】带一条零步阶段体流水线，但按技能类型归「锁定技」格
    # （与觉醒技单列同一姿态）——"有没有 flow"不再是划分步骤语言内外的充分条件。
    locked = {skill_id for skill_id in CATALOG if CATALOG[skill_id].locked}
    # "提供者"这一格只收**按提供者单列**的那些：同时有主动技流水线的（【蛊惑】）归「主动
    # 技能」格、同时按「触发技能」列格的（界【渐营】：① 的钩子 + ② 的提供者入口）同理，
    # 故这里先扣掉它们——否则一条 inside 的技能会同时被当成 outside 的证据。
    providers = (
        frozenset(PROVIDERS) | {"equip.eight_diagrams"}
    ) - _flow_backed_active_ids() - _triggered_ids()
    flow_backed = {
        skill_id for skill_id in CATALOG if flow_for(skill_id) is not None
    }
    # 候选提供者（界【护驾】带 ② 的零步钩子）也排除——与锁定技同一条"按格单列"。
    # **转化那一半带流水线的**同样排除（huo-wolong-yanliang 票 02：【双雄】= 零步阶段体 +
    # `CANDIDATES`，形态表按"转化"单列一格）——与锁定技 / 提供者同一条互斥纪律。
    conversions = {
        skill_id for skill_id in CATALOG if CATALOG[skill_id].virtual_type_ids
    }
    # bingshi-shi-zhonghui 票 11 / 12：【迂难】是首个**纯钩子**觉醒技（`NEAR_DEATH_ENTER`
    # 的觉醒段 + 两条簿记钩子，效果即时写势力 / 授予，全程不问 ⇒ 没有 `SkillFlow`）。
    # 形态表按**类型**把它列进「觉醒技」格（`_shape_members("觉醒技") == awakening` 仍成立），
    # 而步骤语言是**执行路径**：没有流水线就不在步骤语言内。故这条边界显式按"觉醒技但
    # 无流水线"对齐；`inside` / `outside` 的字面量仍是**形态投影**（`pool_census` 按同一
    # 口径重算），免得把两张人签表改成 flow 派生。
    hook_only_awakenings = {
        skill_id
        for skill_id in CATALOG
        if CATALOG[skill_id].skill_type is SkillType.AWAKENING
        and flow_for(skill_id) is None
    }
    assert (
        flow_backed - locked - providers - conversions
        == inside - hook_only_awakenings
    )
    assert (
        (
            {skill_id for skill_id in CATALOG if flow_for(skill_id) is None}
            - hook_only_awakenings
        )
        | (flow_backed & (locked | providers | conversions))
    ) == outside
    assert ZERO_STEP_SKILL_IDS and set(ZERO_STEP_SKILL_IDS) <= inside


# ---------------------------------------------------------------------------
# 标记自身效果（lei-shenganning 票 94）
#
# 用户 2026-11-07 裁定："这个是标记本身的效果……所以就算劫营这个技能失效了，依然享受以上所说的
# 3 种加成。营标记的寿命：标记来源角色阵亡 / 标记来源角色的【劫营】失去（被无效不影响，营标记还在）"。
# 判据 = 标记带 `effect` ⇒ 以 `MARKER` 载体产出实例（**永不受失效影响**）；来源失去该技能时
# 按寿命策略移除。
# ---------------------------------------------------------------------------


def _marker_effect_catalog(monkeypatch, effect_id: str = "test.marker_effect"):
    """往 CATALOG 里塞一条**标记效果定义**（只为证明载体会被解析，不承载真实机制）。"""
    from sgs.effects import CarrierKind, Modifier, ModifierPoint
    from sgs.skills import catalog as catalog_module
    from sgs.skills.catalog import SkillDef

    def handler(state, ctx, current):
        return current

    fake = SkillDef(
        skill_id=effect_id,
        locked=False,
        carrier=CarrierKind.HERO,
        modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, handler),),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, effect_id: fake}),
    )
    return effect_id


def _marker(effect: str | None, *, name: str = "营"):
    return Marker(
        name=name,
        source_seat=0,
        source_skill_id="hero.shen_ganning.jieying",
        count=1,
        effect=effect,
    )


def test_a_marker_carries_its_own_effect_and_suppression_does_not_stop_it(monkeypatch):
    from sgs.skills import resolve_instances
    from sgs.skills.catalog import SkillSourceKind

    effect_id = _marker_effect_catalog(monkeypatch)
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    state.player(1).markers = (_marker(effect_id),)

    instances = [item for item in resolve_instances(state) if item.skill_id == effect_id]
    assert len(instances) == 1, "标记带 effect ⇒ 产出**恰好一条**实例"
    assert instances[0].owner == 1, "实例的 owner = 标记**持有者**（不是来源）"
    assert instances[0].source.kind is SkillSourceKind.MARKER
    assert instances[0].source.skill_id == "hero.shen_ganning.jieying", (
        "来源记『放置这枚标记的那条技能』"
    )

    engine = Engine.from_state(state, seed=1)
    engine.suppress_skills(1, "hero.anyone.applying")
    assert engine.state.player(1).markers == state.player(1).markers, (
        "失效**不动标记**（用户：被无效不影响，营标记还在）"
    )
    assert any(item.skill_id == effect_id for item in resolve_instances(engine.state)), (
        "失效也**不停标记效果**（用户：就算劫营失效，依然享受加成）"
    )


def test_losing_the_source_skill_removes_every_marker_it_produced(monkeypatch):
    """失去技能 ⇒ **它产生的全部标记**移除（2018 口径；shan-baozuoci 票 01）。

    旧版只移除"声明了寿命策略"的那些、留一条当对照——那条对照现在应当是**同一技能**的
    标记也一并消失，而**别的技能**产生的标记不动。
    """
    from sgs.skills import resolve_instances

    effect_id = _marker_effect_catalog(monkeypatch)
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    state.player(1).markers = (
        _marker(effect_id),
        _marker(None, name="测试·同一技能的另一枚"),
        Marker(
            name="测试·别的技能的标记",
            source_seat=0,
            source_skill_id="hero.anyone.other",
            count=1,
        ),
    )
    engine = Engine.from_state(state, seed=1)
    # 失去必须是**真的**失去：先让座位 0 拥有【结营】（2026-12-19 裁定后，`lose_skill`
    # 对"没人拥有"的技能是零副作用，见 shan-caiwenji 票 01 §2.2 第 5 步）。
    assert engine.grant_skill(0, "hero.shen_ganning.jieying") is True

    engine.lose_skill(0, "hero.shen_ganning.jieying")

    names = tuple(marker.name for marker in engine.state.player(1).markers)
    assert names == ("测试·别的技能的标记",), f"只移除这条技能产生的标记；实得 {names}"
    assert not [item for item in resolve_instances(engine.state) if item.skill_id == effect_id], (
        "标记没了 ⇒ 它的效果实例也没了"
    )
    removed = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "marker_change"
    ]
    assert [(record.name, record.count) for record in removed] == [
        ("营", 0),
        ("测试·同一技能的另一枚", 0),
    ], "移除走唯一写入口 ⇒ 照常落一条 marker_change（绝对值 0）"

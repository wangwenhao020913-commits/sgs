"""内容包的定位、解析与加载期校验。

校验顺序固定为 **版本 → 结构 → 语义**：

1. 版本：未知 ``schema_version`` 立即拒绝，**不**继续做结构校验 ——
   这样旧/新档错配报的是"版本不符"，而不是一堆误导性的字段错误。
2. 结构：pydantic v2，``extra="forbid"``；全部错误一次报完。
3. 语义：手写检查，在结构通过之后跑（结构没过时字段本身还不可信）。

任何一层不过都抛 :class:`~sgs.data.DataLoadError`，**绝不返回部分数据**。

语义层里有两条**跨层校验**（票 09 §7 的 #9/#10）：牌名 ↔ 行为表双向覆盖、
行为表里的 ``CallOp`` 操作名 ∈ ``OPS`` 注册表；以及装备牌名 ⇒ 技能表里有对应的
``equip.<牌名 id>``（票 09 §7 的 #8）。它们是"行为留在代码、数据与代码不漂移"的
机械保证——故加载器**跨层调用** ``sgs.effects`` 与 ``sgs.skills`` 的只读查询。
两个导入都放在函数体内：``sgs.state`` 反向依赖 ``sgs.data``，模块级导入会成环。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from functools import lru_cache
from importlib.resources import files
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError

from .errors import DataLoadError, LoadError
from .models import (
    Category,
    CardType,
    ContentPack,
    Deck,
    Hero,
    HeroSkill,
    HeroTable,
    PlacementDecl,
    SkillType,
)

__all__ = [
    "DEFAULT_PACK_ID",
    "HERO_SKILL_PREFIX",
    "HERO_SUPPLEMENT_PACK_IDS",
    "KNOWN_HEROES_SCHEMA_VERSIONS",
    "KNOWN_SCHEMA_VERSIONS",
    "card_category",
    "enabled_hero_ids",
    "hero_by_id",
    "hero_card_skill_id",
    "hero_card_skill_ids",
    "hero_placement_decl",
    "hero_placement_decls",
    "hero_skill_id",
    "hero_skill_ids",
    "hero_skill_name",
    "hero_skill_names",
    "load_content_pack",
    "load_hero_tables",
    "load_heroes",
    "validate_content_pack",
    "validate_heroes",
]

KNOWN_SCHEMA_VERSIONS: frozenset[int] = frozenset({2})
"""加载器认得的**数据模型**版本；与事件 schema 版本、规则版本是三件事。

升 2 的判据落在"旧加载器读新文件"：``Deck.slot_limit`` / ``CardType.attack_range`` /
``CardType.delayed`` / ``DeckExpect.by_suit`` / ``by_category`` 在旧代码的
``extra="forbid"`` 下是结构错误——这正是该由版本号先拦下的情形（票 09 §7）。
"""

KNOWN_HEROES_SCHEMA_VERSIONS: frozenset[int] = frozenset({1, 2})
"""武将表（``heroes.<pack_id>.json``）认得的版本集合（票 01；M7 票 11 升 2）。

与 ``KNOWN_SCHEMA_VERSIONS`` **分开**：武将表是新文件、独立升版，牌堆侧的改动不该
牵动它，反之亦然。首版取 1；**v2 只加了一条数据形状**——`Hero.bare`（零技能合成主角的
显式声明，票 11 / 票 03 §6）。认 `{1,2}` 而不是"{2}"：既有 v1 表继续可读，字段本身不按
版本分叉（`bare` 缺省 ``False``，v1 数据一个字段都不用改）。
"""

DEFAULT_PACK_ID = "standard"

HERO_SUPPLEMENT_PACK_IDS: tuple[str, ...] = (
    "jie",
    "jie_mobile",
    "feng",
    "feng_mobile",
    "huo_mobile",
    "huo",
    "homebrew",
    "lei",
    "lei_mobile",
    "jie_feng_mobile",
    "lin_mobile",
    "yijiang_2014",
    # yijiang-2014-round3 票 03：一将成名-2014 的**移动版**独立表（曹真移动版）。
    # 追加在既有包之后 ⇒ 既有包的并集位置不变、固定种子配将结果不动。
    "yijiang_2014_mobile",
    "jie_yijiang_2014_mobile",
    "sp5",
    "shan",
    "shiji_zhi",
    "sp8",
    # sp1-sunshangxiang-maliang 票 01：SP武将组1（马良）。追加在**末位** ⇒ 既有包的并集
    # 位置不变、固定种子配将结果不动。
    "sp1",
    # bingshi-jie 票 01：兵势篇-节包（势赵云）。追加在**末位** ⇒ 既有包的并集位置不变、
    # 固定种子配将结果不动（同 sp1 的先例）。
    "bingshi_jie",
    # yijiang-2011-xusheng-chunhua 票 01：一将成名-2011 的**移动版**独立表（徐盛移动版）。
    # 追加在既有包之后 ⇒ 既有包的并集位置不变、固定种子配将结果不动。
    "yijiang_2011_mobile",
    # yijiang-2011-xusheng-chunhua 票 03：界一将成名-2011 的**移动版**独立表（界徐盛移动版）。
    "jie_yijiang_2011_mobile",
    # mou-gong-tong 票 01：谋攻篇-同包（谋刘赪）。追加在**末位** ⇒ 既有包的并集位置不变、
    # 固定种子配将结果不动（同 sp1 / bingshi_jie 的先例）。
    "mou_gong_tong",
    # qunying 票 01：群英包（「锋势」陆逊）。网友 DIY 系列合包，**不按前缀分类**（用户
    # 2026-11-21 签 Q2）；追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动。
    "qunying",
    # huangfusong 票 01：始计篇-严包（皇甫嵩）。**新包**，追加在**末位** ⇒ 既有包的并集
    # 位置不变、固定种子配将结果不动（同 sp1 / bingshi_jie / qunying 的先例）。
    "shiji_yan",
    # shiji-yong-shenmachao 票 01：始计篇-勇包（神马超）。**新包**，同样追加在**末位** ⇒
    # 既有包的并集位置不变、固定种子配将结果不动（同 sp1 / bingshi_jie / shiji_yan 的先例）。
    "shiji_yong",
    # 背水批·票 02：谋攻篇-知包（谋田豫）。**新包**，同样追加在**末位** ⇒ 既有包的
    # 并集位置不变、固定种子配将结果不动（同上几条先例）。票 02 只声明【震袭】；
    # 【扬师】命中 E2（`attack_range()` 无座位级加式）本来摘出到票 03，票 03 落地后
    # 两条技能都在（`attack_range()` 的座位级加式 + 新的写入口）。
    "mou_gong_zhi",
    # yijiang-2011-chengong-masu 票 01：一将成名-2011 的 **OL 表**（陈宫 / 马谡）。
    # 新包，追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动（同前几条先例）。
    "yijiang_2011",
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1 的 **OL 表**（凌操；孙茹 / 留赞按票 02 / 03
    # 逐票追加）。**新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果
    # 不动（同前几条先例）。
    "xiuli",
    # caochun-jie-wolong 票 02：界限突破-火包·**移动版**独立表（界卧龙诸葛移动版，3 条技能）。
    # 文本取自移动版产品线（与 OL 的 4 条版不同）⇒ 单开一表、版本字段 `jie-huo-mobile`、
    # 显示名带「移动版」后缀（与 jie_feng_mobile / jie_yijiang_2014_mobile 同一纪律）。
    # 同样追加在**末位** ⇒ 既有包的并集位置不变。
    "jie_huo_mobile",
    # yijiang-2013-manchong-caochong 票 01：一将成名-2013 的 **OL 表**（满宠；曹冲按票 02
    # 追加）。**新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动
    # （同 sp1 / bingshi_jie / xiuli 的先例）。
    "yijiang_2013",
    # zhugejin-sp-mou 票 02：谋攻篇-**能**包（谋诸葛瑾；谋刘赪 / 谋田豫已各占一包）。
    # **新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动。
    "mou_gong_neng",
    # yijiang-2012-zhonghui 票 01：一将成名-2012 的 **OL 表**（钟会【权计】【自立】☆【排异】）。
    # **新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动
    # （同 sp1 / bingshi_jie / xiuli / yijiang_2013 的先例）。
    "yijiang_2012",
    # yijiang-2012-zhonghui 票 02：**界**一将成名-2012 的 OL 表（界钟会）。新包，追加在末位
    # ⇒ 既有包的并集位置不变、固定种子配将结果不动（同前几条先例）。
    "jie_yijiang_2012",
    # bingshi-shi-zhonghui 票 08：兵势篇-势包的**新包**（势钟会；四条技能的定义住 09/10/11，
    # 故先 enabled:false，12 才启用）。同样追加在**末位** ⇒ 既有包的并集位置不变、
    # 固定种子配将结果不动（同 sp1 / bingshi_jie / jie_yijiang_2012 的先例）。
    "bingshi_shi",
    # xing-ganning 票 03：将星独具武将组2（星甘宁【锦帆】/【射却】）。**新包**，同样追加在
    # **末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动（同前几条先例）。
    "jiangxing",
    # sp12-wangyuanji 票 01：SP武将组12（王元姬【谦冲】【尚俭】+ 两条 ☆ 派生）。**新包**，
    # 同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动（同 sp1 / sp5 /
    # sp8 的先例；SP 其余组仍各开一表）。
    "sp12",
    # sp10-zhangyi 票 01：SP武将组10（张翼【执义】）。**新包**，同样追加在**末位** ⇒ 既有
    # 包的并集位置不变、固定种子配将结果不动（同 sp1 / sp5 / sp8 / sp12 的先例）。
    "sp10",
    # sp6-quyi 票 01：SP武将组6（麹义【伏骑】【骄恣】）。**新包**，同样追加在**末位** ⇒
    # 既有包的并集位置不变、固定种子配将结果不动（同 sp1 / sp5 / sp8 / sp10 / sp12 的先例）。
    "sp6",
    # sp2-zhugeke 票 01：SP武将组2 的**移动版**独立表（诸葛恪移动版【傲才】【黩武】）。
    # **新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动（同 sp1 /
    # sp5 / sp6 / sp8 / sp10 / sp12 的先例）。SP 组的移动版另开一表（与 huo_mobile /
    # lin_mobile 同一纪律：版本并存、显示名加「移动版」后缀）。
    "sp2_mobile",
    # jie-lin-batch 票 01：界限突破-林包·**移动版**独立表（界曹丕移动版；界董卓按票 02
    # 追加）。文本取自移动版产品线（与 OL 的界董卓是两套）⇒ 单开一表、版本字段
    # `jie-lin-mobile`、显示名带「移动版」后缀（与 jie_feng_mobile / jie_huo_mobile 同一
    # 纪律）。同样追加在**末位** ⇒ 既有包的并集位置不变。
    "jie_lin_mobile",
    # mo-caozhi 票 01：魔势力·魔曹植（新包 `heroes.mo.json`）。追加在**末位** ⇒ 既有包的
    # 并集位置不变、固定种子配将结果不动（同 sp1 / qunying / shiji_yan 的先例）。
    "mo",
    # sp3-caiwenji 票 01：SP武将组3（SP蔡文姬【陈情】【默识】）。**新包**，同样追加在
    # **末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动（同 sp1 / sp5 / sp8 /
    # sp10 / sp12 的先例）。
    "sp3",
    # yijiang-2015 曹叡票 01：一将成名-2015 的 **OL 表**（曹叡【恢拓】【明鉴】【兴衰】）。
    # **新包**，同样追加在**末位** ⇒ 既有包的并集位置不变、固定种子配将结果不动
    # （同 sp1 / sp3 / yijiang_2013 的先例）。
    "yijiang_2015",
    # bingshi-qi-dengai 票 01：兵势篇-奇包的**新包**（势邓艾）。同样追加在**末位** ⇒
    # 既有包的并集位置不变、固定种子配将结果不动（同 sp1 / bingshi_jie / bingshi_shi 的先例）。
    "bingshi_qi",
)
"""与内容包表并行装载的**扩展武将包**（M6 票 04：界标准独立成一份数据）。

界标准 29 名与标准 25 名**分开存**（ADR-006 的"分开存"这次真落），故
``files/heroes.jie.json`` 是独立的一份 :class:`~sgs.data.models.HeroTable`，**不是**
内容包（内容包管牌堆与牌名，武将包管武将面）。它由 :func:`load_hero_tables` 与内容包
自己的表一起交给读取面：载体解析按同一个武将 id 查全部表，故界将能被构造局面直接发放。
后续界将票只往这个文件追加条目（真名配将与默认将池属于票 12：票 12 起启用池 / 默认
将池是**两张表的并集**，配将再按真名分组）。

``jie_mobile`` 是**移动版**那一份（``files/heroes.jie_mobile.json``）：与 OL 系列
**版本并存**——同一真名可以有 OL 版与移动版两条记录，版本字段分别是 ``jie-ol`` 与
``jie-mobile``，显示名按"OL 不加后缀、移动版加「移动版」"命名（用户裁定）。所以扩展包
不是"一个版本"，而是"每个版本一份表"；读取面（:func:`load_hero_tables`）按声明序并起来，
缺表时才报错。

``feng`` 是**神话再临·风包**那一份（``files/heroes.feng.json``，票 03 起）：它既不是标准版
的"另一版本"、也不是移动版，而是一个**独立的系列包**——故单独一表、版本标记取 ``"feng"``。
风包武将逐名追加到这张表；与界标准 / 移动版同一读取面（同一道三段校验、同一个默认将池）。

``huo_mobile`` 是**神话再临·火包的移动版**那一份（``files/heroes.huo_mobile.json``，
huo-dianwei-mobile 票 01 起）：与 ``feng_mobile`` 同一姿态——移动版独立成表、版本标记取
``"huo-mobile"``、显示名加「移动版」后缀。火包武将逐个追加到这张表；将来做 **OL 火包**
时另开 ``files/heroes.huo.json``（版本标记 ``"huo"``），两表并存、同真名可各持一版
（用户裁定「移动版与 OL 系列版本并存」）。

``homebrew`` 是**自制包**那一份（``files/heroes.homebrew.json``）：同样是一个独立系列包，
版本标记取 ``"homebrew"``，显示名不带任何版本后缀（自制武将自带「韬·」系列前缀）。首个载体
是韬·刘备自制版（真名刘备，与标准版同名 ⇒ 同一局仍只出一个）。

``lin_mobile`` 是**神话再临·林包的移动版**那一份（``files/heroes.lin_mobile.json``，
lin-batch 票 01 起）：与 ``lei_mobile`` / ``feng_mobile`` 同一姿态——移动版独立成表、
版本标记取 ``"lin-mobile"``、显示名加「移动版」后缀、真名与 OL 版共用（神曹操移动版 /
真名「神曹操」，两条技能【归心】【飞影】）。林将逐个追加到这张表；将来做 **OL 林包**时
另开 ``files/heroes.lin.json``（版本标记 ``"lin"``），两表并存、同真名可各持一版
（用户裁定「移动版与 OL 系列版本并存」）。

``yijiang_2014`` 是**一将成名-2014** 那一份（``files/heroes.yijiang_2014.json``，
jushou-lusu 票 01 起）：与 ``feng`` 同一姿态——一个**独立系列包**（既不是标准版的另一版本、
也不是移动版），故单独一表、版本标记取 ``"yijiang-2014"``、显示名不带任何版本后缀
（首个载体 = 沮授【渐营】【矢北】）。一将成名按年份分包，``yijiang_2011`` / ``2012`` /
``2013`` 将来各自另开一表，与 ``yijiang_2014`` 平行。

``sp5`` 是**SP武将组5** 那一份（``files/heroes.sp5.json``，sp5-mayunlu-panjun 票 01 起）：
与 ``feng`` / ``lei`` / ``yijiang_2014`` 同一姿态——一个**独立的系列包**（OL 的 SP 武将按
组分包），故单独一表、版本标记取 ``"sp5"``、显示名不带任何版本后缀。首个载体 = 马云騄
【凤魄】【马术】、潘濬【观微】【公清】。SP 其余组将来各自另开一表（``sp4`` / ``sp6`` …），
与 ``sp5`` 平行；移动版 SP 届时另开 ``sp5-mobile`` 表（用户 2026-11 签：本批只实现 OL
文本，不加移动版后缀）。

``sp8`` 是**SP武将组8** 那一份（``files/heroes.sp8.json``，sp8-liuyan 票 01 起）：与
``sp5`` 同一姿态——独立的系列包、单独一表、版本标记 ``"sp8"``、显示名不带版本后缀。
首个载体 = 刘焉【图射】【立牧】（OL 现行文本；移动版同文）。SP 其余组仍各开一表。

``sp1`` 是**SP武将组1** 那一份（``files/heroes.sp1.json``，sp1-sunshangxiang-maliang 票 01 起）：
与 ``sp5`` / ``sp8`` 同一姿态——独立的系列包、单独一表、版本标记 ``sp1``、显示名不带版本
后缀。首个载体 = 马良【自书】【应援】（票 02 追加 SP孙尚香）；SP 其余组仍各开一表。

``sp12`` 是**SP武将组12** 那一份（``files/heroes.sp12.json``，sp12-wangyuanji 票 01 起）：
与 ``sp1`` / ``sp5`` / ``sp8`` 同一姿态——独立的系列包、单独一表、版本标记 ``sp12``、显示名
不带任何版本后缀。首个载体 = 王元姬【谦冲】【尚俭】+ 两条**视为拥有**的 ☆ 派生
（【帷幕】【明哲】，数据侧 ``granted_by: "qianchong"``，走「源技能声明了 derived_skills」
那一档放宽）。SP 其余组仍各开一表。

``jie_yijiang_2014_mobile`` 是**界一将成名-2014·移动版**那一份
（``files/heroes.jie_yijiang_2014_mobile.json``，jie-yijiang-2014-mobile 票 01 起）：
与 ``jie_feng_mobile`` 同一姿态——**界 + 系列包 + 移动版**三者叠加，故版本标记取
``"jie-yijiang-2014-mobile"``、显示名加「移动版」后缀（用户 2026-11-09 签 Q0 = B）。
判据不是"目录名带不带移动版"（用户的 ``界限突破-风包`` 也没有，落地照样是
``jie_feng_mobile``），而是**文本取自哪条产品线**：本包唯一能取到的官方页是移动版官网，
OL 无该条目（票面 §0.1）。界一将成名按年份分包，``jie_yijiang_2011`` / ``2012`` /
``2013`` 将来各自另开一表，与这一份平行。首个载体 = 界陈群【定品】。"""

HERO_SKILL_PREFIX = "hero."
"""武将技能 id 的前缀（票 01 §Data / 票 12）：``hero.<武将 id>.<短 id>``。

前缀与装备的 ``equip.`` 并列，是"两张表能双向对上、漏配能机械检出"的落点：
加载期的启用武将引用校验、派发期的载体解析都经 :func:`hero_skill_id` 一处派生。
"""

RANK_MIN = 1
RANK_MAX = 13

SUBCATEGORIES: frozenset[str] = frozenset(
    {"instant", "delayed", "weapon", "armor", "horse_offense", "horse_defense"}
)
"""``CardType.subcategory`` 的**闭集**（票 09 §7 #11）；基本牌取 ``null``。

宝物槽位属界限突破、M2 不启用，故 ``treasure`` **不在**闭集里：预留的是槽位枚举，
不是可加载的子类别。
"""

_EQUIPMENT_SKILL_PREFIX = "equip."

_EXPECTED_BY_PYDANTIC_ERROR: dict[str, str] = {
    "missing": "必填字段",
    "extra_forbidden": "无多余字段",
    "enum": "枚举取值之一",
    "string_type": "字符串",
    "string_too_short": "非空字符串",
    "int_type": "整数",
    "int_parsing": "可解析为整数的值",
    "bool_type": "布尔值",
    "none_required": "null",
    "model_type": "对象",
    "dict_type": "对象",
    "list_type": "数组",
    "tuple_type": "数组",
    "too_short": "非空集合",
    "frozen_instance": "不可变对象（不允许赋值）",
}


def _json_pointer(loc: tuple[Any, ...]) -> str:
    if not loc:
        return "/"
    return "/" + "/".join(str(part) for part in loc)


def _structural_errors(file: str, exc: ValidationError) -> list[LoadError]:
    errors: list[LoadError] = []
    for detail in exc.errors():
        error_type = detail["type"]
        errors.append(
            LoadError(
                file=file,
                loc=_json_pointer(tuple(detail["loc"])),
                # 未登记的 pydantic 错误码也照实带出，避免"静默归到通用文案"。
                expected=_EXPECTED_BY_PYDANTIC_ERROR.get(
                    error_type, f"符合模型约束（{error_type}）"
                ),
                got="缺失" if error_type == "missing" else repr(detail.get("input")),
                rule_id=f"structure.{error_type}",
            )
        )
    return errors


def _parse_json(file: str, raw: str | bytes | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/",
                    expected="合法 JSON",
                    got=f"{exc.msg}（行 {exc.lineno} 列 {exc.colno}）",
                    rule_id="structure.invalid_json",
                )
            ]
        ) from exc
    if not isinstance(parsed, Mapping):
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/",
                    expected="JSON 对象",
                    got=type(parsed).__name__,
                    rule_id="structure.root_type",
                )
            ]
        )
    return parsed


def _version_error(
    file: str,
    parsed: Mapping[str, Any],
    *,
    known: frozenset[int] = KNOWN_SCHEMA_VERSIONS,
) -> LoadError | None:
    """版本闸门：未知 / 缺失 ``schema_version`` 一律拒绝（fail-closed）。

    ``known`` 让武将表（``heroes.<pack_id>.json``）复用同一条判据而不共用版本集合。
    """
    if "schema_version" not in parsed:
        return LoadError(
            file=file,
            loc="/schema_version",
            expected=f"数据模型版本之一：{sorted(known)}",
            got="缺失",
            rule_id="version.missing",
        )
    value = parsed["schema_version"]
    if isinstance(value, bool) or not isinstance(value, int) or value not in known:
        return LoadError(
            file=file,
            loc="/schema_version",
            expected=f"数据模型版本之一：{sorted(known)}",
            got=repr(value),
            rule_id="version.unknown",
        )
    return None


def _semantic_errors(file: str, pack: ContentPack) -> list[LoadError]:
    """结构通过之后的语义校验；一次收集全部问题。"""
    errors: list[LoadError] = []

    if not pack.card_types:
        errors.append(
            LoadError(
                file=file,
                loc="/card_types",
                expected="非空的牌名级定义列表",
                got="0 条",
                rule_id="card_types.empty",
            )
        )

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for index, card_type in enumerate(pack.card_types):
        if card_type.id in seen_ids:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"/card_types/{index}/id",
                    expected="全局唯一的牌名 id",
                    got=repr(card_type.id),
                    rule_id="card_types.duplicate_id",
                )
            )
        seen_ids.add(card_type.id)
        if card_type.name in seen_names:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"/card_types/{index}/name",
                    expected="全局唯一的牌名",
                    got=repr(card_type.name),
                    rule_id="card_types.duplicate_name",
                )
            )
        seen_names.add(card_type.name)

    errors.extend(_card_type_errors(file, pack.card_types, pack_id=pack.pack_id))

    if pack.deck_profile not in pack.decks:
        errors.append(
            LoadError(
                file=file,
                loc="/deck_profile",
                expected=f"decks 中存在的档位之一：{sorted(pack.decks)}",
                got=repr(pack.deck_profile),
                rule_id="decks.unknown_profile",
            )
        )

    card_types = {card_type.id: card_type for card_type in pack.card_types}
    for profile, deck in pack.decks.items():
        base = f"/decks/{profile}"
        errors.extend(_deck_errors(file, base, deck, card_types))

    return errors


def _card_type_errors(
    file: str, card_types: tuple[CardType, ...], *, pack_id: str
) -> list[LoadError]:
    """牌名级语义校验：子类别闭集、延时自洽、武器范围、装备技能、行为表覆盖、op 引用。

    行为表是**代码侧的全集**（``CARD_BEHAVIORS`` 覆盖标准版全表），故"双向覆盖"拆成两半：

    - ``card_type.behavior_missing``：本包声明的牌名没有行为 —— **所有包**都查，
      否则该包根本执行不了；
    - ``card_type.behavior_orphan``：行为表里有、本包牌名表里没有 —— **只对标准包**查。
      标准包的 ``card_types`` 就是行为表要一一对应的那个全集；部分包（测试里的最小
      内容包）只是**借用**标准行为表的一个子集，此时表外的条目不是孤儿。

    两条跨层只读查询在函数体内导入（``sgs.state`` 反向依赖 ``sgs.data``，模块级导入会成环）。
    """
    from sgs.effects import CARD_BEHAVIORS, OPS, CallOp
    from sgs.skills import equipment_skill_ids

    errors: list[LoadError] = []
    behaviors, ops = CARD_BEHAVIORS, OPS
    skill_ids = equipment_skill_ids()
    known_ids = {card_type.id for card_type in card_types}
    if not card_types:
        # 空牌名表是单点根因（已由 card_types.empty 报出）：再逐条报孤儿只会淹没它。
        return errors

    for index, card_type in enumerate(card_types):
        base = f"/card_types/{index}"

        if card_type.category is Category.BASIC:
            if card_type.subcategory is not None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/subcategory",
                        expected="null（基本牌没有子类别）",
                        got=repr(card_type.subcategory),
                        rule_id="card_type.unknown_subcategory",
                    )
                )
        elif card_type.subcategory is None or card_type.subcategory not in SUBCATEGORIES:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/subcategory",
                    expected=f"子类别闭集之一：{sorted(SUBCATEGORIES)}",
                    got=repr(card_type.subcategory),
                    rule_id="card_type.unknown_subcategory",
                )
            )

        expected_delayed = (
            card_type.category is Category.TRICK and card_type.subcategory == "delayed"
        )
        if card_type.delayed != expected_delayed:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/delayed",
                    expected=str(expected_delayed),
                    got=str(card_type.delayed),
                    rule_id="card_type.delayed_mismatch",
                )
            )

        if card_type.subcategory == "weapon":
            if card_type.attack_range is None or card_type.attack_range < 1:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/attack_range",
                        expected="≥ 1 的整数（武器必有攻击范围）",
                        got=repr(card_type.attack_range),
                        rule_id="card_type.weapon_range_required",
                    )
                )
        elif card_type.attack_range is not None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/attack_range",
                    expected="null（攻击范围只属武器）",
                    got=repr(card_type.attack_range),
                    rule_id="card_type.range_only_for_weapon",
                )
            )

        if (
            card_type.category is Category.EQUIPMENT
            and f"{_EQUIPMENT_SKILL_PREFIX}{card_type.id}" not in skill_ids
        ):
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/id",
                    expected=f"技能表里存在 {_EQUIPMENT_SKILL_PREFIX}{card_type.id}（装备必有技能）",
                    got=repr(card_type.id),
                    rule_id="card_type.equipment_skill_missing",
                )
            )

        behavior = behaviors.get(card_type.id)
        if behavior is None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/id",
                    expected="行为表中有对应条目",
                    got=repr(card_type.id),
                    rule_id="card_type.behavior_missing",
                )
            )
            continue
        for step in behavior.effects:
            if isinstance(step, CallOp) and step.op not in ops:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/id",
                        expected=f"OPS 注册表中的操作名：{sorted(ops)}",
                        got=repr(step.op),
                        rule_id="card_type.unknown_op",
                    )
                )

    # 反向：标准包的行为表里若有、牌名表里没有的条目，也是"不相符"
    # （防行为表长出孤儿）；部分包借用标准行为表的子集，不在此列。
    if pack_id == DEFAULT_PACK_ID:
        for orphan in sorted(card_id for card_id in behaviors if card_id not in known_ids):
            errors.append(
                LoadError(
                    file=file,
                    loc="/card_types",
                    expected="行为表的每个条目都有对应牌名",
                    got=repr(orphan),
                    rule_id="card_type.behavior_orphan",
                )
            )

    return errors


def _deck_errors(
    file: str, base: str, deck: Deck, card_types: Mapping[str, CardType]
) -> list[LoadError]:
    errors: list[LoadError] = []
    slot_counts: dict[tuple[str, int], int] = {}
    slot_limit = deck.slot_limit

    for index, card in enumerate(deck.cards):
        # 牌名引用只在有定义可查时才逐张判定：card_types 为空是单点根因，已由
        # card_types.empty 报出；再逐张报"引用不存在"只会用 53 条噪声淹没它。
        if card_types and card.type not in card_types:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/cards/{index}/type",
                    expected="card_types 中存在的牌名 id",
                    got=repr(card.type),
                    rule_id="deck.unknown_type",
                )
            )
        if not RANK_MIN <= card.rank <= RANK_MAX:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/cards/{index}/rank",
                    expected=f"{RANK_MIN}–{RANK_MAX} 的整数",
                    got=repr(card.rank),
                    rule_id="deck.rank_range",
                )
            )

        slot = (card.suit.value, card.rank)
        slot_counts[slot] = slot_counts.get(slot, 0) + 1
        if slot_counts[slot] == slot_limit + 1:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/cards/{index}",
                    expected=f"同一 (花色,点数) 槽位至多 {slot_limit} 张",
                    got=f"{slot_counts[slot]} 张",
                    rule_id="deck.slot_limit",
                )
            )

    if deck.expect is not None:
        errors.extend(_deck_expect_errors(file, base, deck, card_types))

    return errors


def _deck_expect_errors(
    file: str, base: str, deck: Deck, card_types: Mapping[str, CardType]
) -> list[LoadError]:
    """``expect`` 的双向穷尽核对：总数、按牌名、按花色、按类别。"""
    errors: list[LoadError] = []
    expect = deck.expect
    assert expect is not None  # 调用方已判

    actual_total = len(deck.cards)
    if expect.total != actual_total:
        errors.append(
            LoadError(
                file=file,
                loc=f"{base}/expect/total",
                expected=str(expect.total),
                got=str(actual_total),
                rule_id="deck.expect_total",
            )
        )

    dimensions = (
        (
            "type",
            "牌名",
            expect.by_type,
            Counter(card.type for card in deck.cards),
            "deck.expect_by_type",
        ),
        (
            "suit",
            "花色",
            expect.by_suit,
            Counter(card.suit.value for card in deck.cards),
            "deck.expect_by_suit",
        ),
        (
            "category",
            "类别",
            expect.by_category,
            Counter(
                card_types[card.type].category.value
                for card in deck.cards
                if card.type in card_types
            ),
            "deck.expect_by_category",
        ),
    )
    for key, label, declared, actual_counts, rule_id in dimensions:
        if declared is None:
            continue
        for declared_key, declared_count in declared.items():
            actual = actual_counts.get(declared_key, 0)
            if declared_count != actual:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/expect/by_{key}/{declared_key}",
                        expected=str(declared_count),
                        got=str(actual),
                        rule_id=rule_id,
                    )
                )
        if not declared:
            continue
        # 反向：实况出现但期望没声明的键，也是"不相符"。
        for actual_key, actual in actual_counts.items():
            if actual_key not in declared:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/expect/by_{key}/{actual_key}",
                        expected=f"0（期望未声明该{label}）",
                        got=str(actual),
                        rule_id=rule_id,
                    )
                )

    return errors


def validate_content_pack(
    raw: str | bytes | Mapping[str, Any], *, file: str = "<memory>"
) -> ContentPack:
    """校验一份内容包数据；不过则抛 :class:`DataLoadError`（聚合全部错误）。"""
    parsed = _parse_json(file, raw)

    # ① 版本先行：未知即拒，不再报字段错误。
    version_error = _version_error(file, parsed)
    if version_error is not None:
        raise DataLoadError([version_error])

    # ② 结构。
    try:
        pack = ContentPack.model_validate(parsed)
    except ValidationError as exc:
        raise DataLoadError(_structural_errors(file, exc)) from exc

    # ③ 语义。结构没过时不跑（字段本身还不可信），故这里是独立的一层。
    semantic_errors = _semantic_errors(file, pack)
    if semantic_errors:
        raise DataLoadError(semantic_errors)
    return pack


def load_content_pack(
    pack_id: str = DEFAULT_PACK_ID, *, deck_profile: str | None = None
) -> ContentPack:
    """加载打包数据里的内容包（显式调用，import 期零副作用）。

    ``deck_profile`` 缺省用包自带的默认档；显式给出时返回一份把 ``deck_profile``
    改写成该档的副本（**全部档位都已校验**，这里只做选择）。未知档位 fail-closed，
    报与数据层同一条 ``decks.unknown_profile``。
    """
    file = f"files/{pack_id}.json"
    resource = files("sgs.data").joinpath("files", f"{pack_id}.json")
    try:
        text = resource.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/",
                    expected="存在的内容包文件",
                    got=pack_id,
                    rule_id="pack.not_found",
                )
            ]
        ) from exc
    pack = validate_content_pack(text, file=file)

    if deck_profile is None or deck_profile == pack.deck_profile:
        return pack
    if deck_profile not in pack.decks:
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/deck_profile",
                    expected=f"decks 中存在的档位之一：{sorted(pack.decks)}",
                    got=repr(deck_profile),
                    rule_id="decks.unknown_profile",
                )
            ]
        )
    return pack.model_copy(update={"deck_profile": deck_profile})


@lru_cache(maxsize=None)
def _card_category_table(pack_id: str) -> Mapping[str, Category]:
    """``pack_id`` 的 ``card_type_id → 大类`` 只读表（按包缓存；``load_content_pack`` 本身也是缓存的）。"""
    pack = load_content_pack(pack_id)
    return MappingProxyType(
        {card_type.id: card_type.category for card_type in pack.card_types}
    )


@lru_cache(maxsize=None)
def _card_type_name_table(pack_id: str) -> Mapping[str, str]:
    """``pack_id`` 的 ``card_type_id → 牌名`` 只读表（按包缓存）。"""
    pack = load_content_pack(pack_id)
    return MappingProxyType({card_type.id: card_type.name for card_type in pack.card_types})


def card_type_name(pack_id: str, type_id: str) -> str | None:
    """``pack_id`` 内容包里 ``type_id`` 这张牌的**显示名**（未知牌名返回 ``None``）。

    牌名是**数据文件**的事实（`CardType.name`），与牌堆档位无关：标准 108 档里没有
    【酒】的实体牌，但 ``card_types`` 里仍有 ``wine / 酒``。虚拟牌 / 转化牌在没有实体牌
    可读时用这一处取名字（sp12-zhaotong-zhaoguang 票 01：无实体的产物牌面不能回落到
    英文 id）。
    """
    return _card_type_name_table(pack_id).get(type_id)


@lru_cache(maxsize=None)
def basic_card_type_names(pack_id: str) -> tuple[str, ...]:
    """``pack_id`` 内容包里**全部基本牌名 id**（按数据文件顺序；与牌堆档位无关）。

    标准 108 档也返回六种（杀 / 闪 / 桃 / 火杀 / 雷杀 / 酒）——"档位里有没有实体牌"是
    另一个问题（`decks[...]`），虚拟产物不需要实体牌（转化牌本来就不进牌堆）。
    """
    pack = load_content_pack(pack_id)
    return tuple(
        card_type.id
        for card_type in pack.card_types
        if card_type.category is Category.BASIC
    )


def card_category(pack_id: str, type_id: str) -> Category | None:
    """``pack_id`` 内容包里 ``type_id`` 这张牌的**大类**；未知牌名返回 ``None``（M6 票 02）。

    牌名大类（``basic`` / ``trick`` / ``equipment``）是**数据文件**的事实（`03` §2「卡牌数据模型」），
    而运行期只有"这张牌是锦囊吗"这一个读取方（【集智】的非延时锦囊 / 【奇才】的锦囊）：
    两者都拿 ``CardRef.type`` 来问，故这里按 ``pack_id`` 建一张只读表。

    缓存只按 ``pack_id`` 分桶：``card_types`` 与 ``deck_profile`` 无关（档位只改牌堆组成）。
    查不到牌名**不抛错**——fail-closed 返回 ``None``，调用方按"不是锦囊"处理（虚拟牌 /
    未来新增牌名漏配时是"不发动"，不是崩）。
    """
    return _card_category_table(pack_id).get(type_id)


# ---------------------------------------------------------------------------
# 武将表：``heroes.<pack_id>.json`` 的定位、三段校验与只读查询（票 01）
# ---------------------------------------------------------------------------


def hero_skill_id(hero_id: str, skill_id: str) -> str:
    """武将技能 id 的**唯一派生处**：``hero.<武将 id>.<短 id>``（票 01 §Data）。

    加载期的引用校验与派发期的载体解析都走这里，故前缀不会在两处各抄一遍。
    """
    return f"{HERO_SKILL_PREFIX}{hero_id}.{skill_id}"


def hero_card_skill_id(hero: Hero, skill: HeroSkill) -> str:
    """条目**解析后**的全限定技能 id（diy-heroes 票 04 的**唯一**派生口）。

    - ``skill.skill_id`` 非空 = **显式引用** ``CATALOG`` 里已登记的技能；允许指向**别的
      武将**（自制武将复用 ``hero.jie_guanyu.wusheng``），故不再拼 ``hero.<本武将>``；
    - 为空 = 既有缺省派生 ``hero.<武将 id>.<短 id>``（:func:`hero_skill_id`）：**行为一字
      不改**，既有武将表逐字节走原路。

    ``or`` 只写在**这一处**：引用闭合 / 放置声明 / 载体解析（:func:`hero_skill_ids` /
    :func:`hero_card_skill_ids`）都读它，不各自再写一遍。它只回答"这一行指向哪条技能"，
    **不判断存在性**——"指向不存在的 id"是数据错误，由 :func:`validate_heroes` fail-closed。
    """
    return skill.skill_id or hero_skill_id(hero.id, skill.id)


def hero_skill_names(hero: Hero) -> Mapping[str, str]:
    """这张武将牌上「**解析后**的全限定技能 id → 条目中文名」（名字表的唯一构造口）。

    与 :func:`hero_card_skill_id` 同一条键：显式 ``skill_id`` 的条目按**被引用的 id** 建键，
    故按 id 反查名字的读取方（展示层 / 叙事 / 化身面）不必各写一份"末段撞 ``HeroSkill.id``"
    （diy-heroes 票 08 A：行键 ``my_wusheng`` → ``hero.jie_guanyu.wusheng``，反查到的必须是
    「武圣」，不是 ``my_wusheng``）。
    """
    return {hero_card_skill_id(hero, skill): skill.name for skill in hero.skills}


def hero_skill_name(hero: Hero, skill_id: str) -> str:
    """``skill_id`` 在这张武将牌上的中文名；查不到 ⇒ 短 id（既有兜底）。

    单条读取口，实现只经 :func:`hero_skill_names`；化身选项文本 / 标记来源 / 化身外观行都读它。
    """
    return hero_skill_names(hero).get(skill_id) or skill_id.rsplit(".", 1)[-1] or skill_id


def _hero_semantic_errors(file: str, table: HeroTable) -> list[LoadError]:
    """武将表的语义校验：结构 / 唯一性（全体）+ 技能引用（**仅启用的武将**）。

    条件化是本票的核心（票 01 §Data #3；`03` §7「内容包与版本」的启用门控）：数据文件装全
    25 名，不因"还没实现"而砍表；
    ``enabled`` 的武将才要求 ``hero.<id>.<skill>`` 在 ``skills.CATALOG`` 里闭合，
    未启用的只做结构、唯一性与"零技能 ⇒ ``bare``"校验（M7 票 11；两条零技能判据见
    ``hero.skills_empty`` / ``hero.bare_with_skills``）。``CATALOG`` 在函数体内导入——
    与 :func:`_card_type_errors` 同姿态，避免 ``data ↔ skills`` 的模块级环。
    """
    from sgs.skills import CATALOG

    errors: list[LoadError] = []

    if not table.heroes:
        errors.append(
            LoadError(
                file=file,
                loc="/heroes",
                expected="非空的武将列表",
                got="0 条",
                rule_id="heroes.empty",
            )
        )

    seen_ids: set[str] = set()
    seen_versions: dict[tuple[str, str], int] = {}
    """（真名, 版本）→ 首次出现的条目下标：同一真名的同一版本只许有一条记录。"""
    for index, hero in enumerate(table.heroes):
        base = f"/heroes/{index}"

        # M6 票 12：真名是配将的分组键。同一真名的**同一版本**出现两条记录时，"这一版是
        # 哪名武将"就不再唯一；跨表的同一真名（标准关羽 / 界关羽）是不同版本，不受限。
        version_key = (hero.true_name, hero.version)
        first_index = seen_versions.get(version_key)
        if first_index is not None:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/true_name",
                    expected=(
                        f"同一真名的同一版本只出现一次（真名「{hero.true_name}」/ 版本 "
                        f"{hero.version!r} 已在 /heroes/{first_index} 出现）"
                    ),
                    got=repr(hero.true_name),
                    rule_id="heroes.duplicate_true_name_version",
                )
            )
        else:
            seen_versions[version_key] = index

        if hero.id in seen_ids:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/id",
                    expected="全局唯一的武将 id",
                    got=repr(hero.id),
                    rule_id="heroes.duplicate_id",
                )
            )
        seen_ids.add(hero.id)

        if hero.hp_max < 1:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/hp_max",
                    expected="正整数（体力上限）",
                    got=repr(hero.hp_max),
                    rule_id="hero.hp_max_range",
                )
            )

        # 初始体力值（lei-shenganning 票 01）：可缺省（= 满体力），写了就必须是 1..上限 的整数
        # ——否则开局就造出一个"体力 > 上限"或"开局即濒死"的座位。
        if hero.hp is not None and not 1 <= hero.hp <= hero.hp_max:
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/hp",
                    expected="1..hp_max 的整数（初始体力值；缺省 = 满体力）",
                    got=repr(hero.hp),
                    rule_id="hero.hp_range",
                )
            )

        if not hero.skills and not hero.bare:
            # M7 票 11（票 03 §6）：剧本的合成主角可以零技能，但必须**显式**声明
            # ``bare: true``——"漏写 skills"与"故意没有技能"是两件事，不能靠放宽校验区分。
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/skills",
                    expected=(
                        "至少一个技能；故意零技能的合成主角必须声明 bare: true"
                    ),
                    got="0 条",
                    rule_id="hero.skills_empty",
                )
            )

        if hero.skills and hero.bare:
            # 反向的自洽判据（与 ``CardType.delayed`` 同一姿态）：``bare`` 声明"零技能"，
            # 与技能清单并存只会让这个字段退化成注释；将来"给裸将挂技能"的笔误在这里红。
            errors.append(
                LoadError(
                    file=file,
                    loc=f"{base}/bare",
                    expected="false（bare 表示故意零技能，不能再列技能）",
                    got=repr(hero.bare),
                    rule_id="hero.bare_with_skills",
                )
            )

        seen_skills: set[str] = set()
        seen_resolved: dict[str, str] = {}
        """解析后的全限定技能 id → 首次出现的短 id（显式引用与缺省派生撞车用）。"""
        for skill_index, skill in enumerate(hero.skills):
            full_id = hero_card_skill_id(hero, skill)
            if skill.id in seen_skills:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/id",
                        expected="同一武将内唯一的技能 id",
                        got=repr(skill.id),
                        rule_id="hero.skill_duplicate_id",
                    )
                )
            seen_skills.add(skill.id)

            # diy-heroes 票 04：既有那条比的是**短 id**；显式引用能把两条不同的短 id 解析到
            # 同一条已登记技能上，故再核一次**解析后**的 id。判据只在**同一武将内**——跨武将
            # 复用同一条技能正是本票要开的门（两张牌各有一份【武圣】），不是撞车。
            # 短 id 相同时既有那条已报过，不重复报（否则既有断言会多出一条）。
            first_short_id = seen_resolved.get(full_id)
            if first_short_id is None:
                seen_resolved[full_id] = skill.id
            elif first_short_id != skill.id:
                errors.append(
                    LoadError(
                        file=file,
                        loc=(
                            f"{base}/skills/{skill_index}/skill_id"
                            if skill.skill_id is not None
                            else f"{base}/skills/{skill_index}/id"
                        ),
                        expected=(
                            f"同一武将内解析后唯一的技能 id（{full_id} 已由短 id "
                            f"{first_short_id!r} 的条目解析到）"
                        ),
                        got=repr(full_id),
                        rule_id="heroes.skill_id_duplicate",
                    )
                )

            if not hero.enabled:
                continue
            definition = CATALOG.get(full_id)
            if definition is None:
                # 显式 skill_id（diy-heroes 票 04）指向不存在的技能：它不是"暂未实现"，
                # 而是**数据错误**——显式引用的全部卖点就是"引用 CATALOG 里已有的定义"。
                # 缺省派生沿用旧 rule_id（既有红行的指纹），显式引用另开一条。
                if skill.skill_id is None:
                    errors.append(
                        LoadError(
                            file=file,
                            loc=f"{base}/skills/{skill_index}/id",
                            expected=f"技能表里存在 {full_id}（已启用武将的技能引用必须闭合）",
                            got=repr(skill.id),
                            rule_id="hero.skill_missing",
                        )
                    )
                else:
                    errors.append(
                        LoadError(
                            file=file,
                            loc=f"{base}/skills/{skill_index}/skill_id",
                            expected=(
                                f"技能表里存在 {skill.skill_id}"
                                "（显式 skill_id 只能引用已登记的技能）"
                            ),
                            got=repr(skill.skill_id),
                            rule_id="heroes.skill_id_not_found",
                        )
                    )
                continue
            # 数据声明 ↔ 定义对账：被引用定义的 SkillType 必须等于条目声明的 skill_type。
            # 只对**显式引用**查——缺省派生的条目是既有数据，历来只查闭合；给它们加新判据
            # 会改既有数据的通过面（本票不做，见票面 §1.3）。
            if skill.skill_id is not None and definition.skill_type is not skill.skill_type:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/skill_type",
                        expected=(
                            f"{full_id} 的技能类型是 {definition.skill_type.value}"
                            "（数据声明与技能定义对账）"
                        ),
                        got=skill.skill_type.value,
                        rule_id="heroes.skill_id_type_mismatch",
                    )
                )
            # M6 票 10：放置类技能的三项声明（可见性 / 归还时机 / 附加效果）在**数据**里，
            # "这条技能会往武将牌上放牌"在**代码**里（SkillDef.places_on_hero_card）。
            # 两半必须同时成立：代码标了而数据没写 ⇒ 放置区没人负责归还；数据写了而代码
            # 没标 ⇒ 声明了一条不存在的机制。两项都 fail-closed（D14 / S8 登记表检查）。
            if definition.places_on_hero_card and skill.placement is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}",
                        expected="placement：可见性 / 归还时机 / 有无附加效果三项声明",
                        got="缺失",
                        rule_id="heroes.placement_missing",
                    )
                )
            elif skill.placement is not None and not definition.places_on_hero_card:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/placement",
                        expected=f"{full_id} 是登记在案的放置类技能（SkillDef.places_on_hero_card）",
                        got="声明了放置、技能定义没有登记",
                        rule_id="heroes.placement_not_registered",
                    )
                )
            # zhugejin-sp-mou 票 00：蓄力技的 X/Y 同样是**两半**——数据条目写 ``charge``、
            # 技能定义写 ``SkillDef.charge``。两半必须同时成立且逐值相同：代码标了而数据
            # 没写 ⇒ 这张武将牌上的蓄力技没有 X/Y 可显示；数据写了而代码没标 ⇒ 声明了一条
            # 不存在的机制。都与放置那两档同一条 fail-closed 纪律。
            if definition.charge is not None and skill.charge is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}",
                        expected=f"{full_id} 的 charge 声明（x / y / cost）",
                        got="缺失",
                        rule_id="heroes.charge_missing",
                    )
                )
            elif skill.charge is not None and definition.charge is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/charge",
                        expected=f"{full_id} 是登记在案的蓄力技（SkillDef.charge）",
                        got="声明了蓄力技、技能定义没有登记",
                        rule_id="heroes.charge_not_registered",
                    )
                )
            elif (
                skill.charge is not None
                and definition.charge is not None
                and skill.charge != definition.charge
            ):
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/charge",
                        expected=(
                            "与 SkillDef.charge 逐值相同："
                            f"x={definition.charge.x} / y={definition.charge.y} / "
                            f"cost={definition.charge.cost}"
                        ),
                        got=(
                            f"x={skill.charge.x} / y={skill.charge.y} / "
                            f"cost={skill.charge.cost}"
                        ),
                        rule_id="heroes.charge_mismatch",
                    )
                )
            # bingshi-shi-zhonghui 票 05：技能等级同样是**两半**——数据条目写
            # ``level_min`` / ``level_max``（缺省 1/1），技能定义写
            # ``SkillDef.level_min`` / ``level_max``。两半逐值对账，与 ``charge`` 同一姿态；
            # 缺省值相等 ⇒ 既有数据一个字段都不用改。**只对启用的武将**强制（disabled 的
            # 武将技能可能还没实现，不能因两半不一致拦住整张表）；区间结构
            # ``0 <= level_min <= level_max`` 由 ``HeroSkill`` 的模型校验对全部武将查。
            declared_levels = (skill.level_min, skill.level_max)
            definition_levels = (definition.level_min, definition.level_max)
            if declared_levels != definition_levels:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/level_min",
                        expected=(
                            "与 SkillDef 逐值相同（skills[*].level_min/max）："
                            f"level_min={definition_levels[0]} / "
                            f"level_max={definition_levels[1]}"
                        ),
                        got=(
                            f"level_min={declared_levels[0]} / "
                            f"level_max={declared_levels[1]}"
                        ),
                        rule_id="heroes.level_mismatch",
                    )
                )
            # yijiang-2015 曹叡票 Q1：**主公技**是与 ``skill_type`` 正交的一格（一条技能可以
            # 既是限定技又是主公技）。数据条目写 ``lord_skill``（缺省 False）、技能定义写
            # ``SkillDef.lord_skill``，两半逐值对账（与 ``level_min`` 同一姿态：只在启用武将
            # 的那个循环里查）。缺省值相等 ⇒ 既有数据一个字段都不用改。
            if bool(skill.lord_skill) != bool(definition.lord_skill):
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/lord_skill",
                        expected=(
                            "与 SkillDef.lord_skill 逐值相同："
                            f"{'true' if definition.lord_skill else 'false'}"
                        ),
                        got="true" if skill.lord_skill else "false",
                        rule_id="heroes.lord_skill_mismatch",
                    )
                )

        # M6 票 06：☆ 的 ``granted_by`` 必须指向**同一武将**的一条**一次性的技能**
        # （觉醒技**或**限定技；sp5-pangtong-liuqi 票 03 用户 2026-11-12 签）。判据是
        # "一次性转变"，不是类型名：SP庞统【送丧】是限定技，它授予 ☆【展骥】。
        # 与技能引用闭合分开核对：被指向的技能本身就在这份清单里，故不依赖"该技能已在
        # ``CATALOG`` 里闭合"（那条只对启用的武将查）。
        declared = {skill.id: skill for skill in hero.skills}
        for skill_index, skill in enumerate(hero.skills):
            if skill.granted_by is None:
                continue
            target = declared.get(skill.granted_by)
            if target is None:
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/granted_by",
                        expected="同一武将技能清单里的一条觉醒技或限定技短 id",
                        got=repr(skill.granted_by),
                        rule_id="heroes.granted_by_unknown",
                    )
                )
            elif (
                target.skill_type not in (SkillType.AWAKENING, SkillType.LIMITED)
                and not _grants_as_derived(hero, target, skill)
            ):
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"{base}/skills/{skill_index}/granted_by",
                        expected=(
                            f"「{skill.granted_by}」是觉醒技或限定技，"
                            "或它的技能定义声明 derived_skills 包含本技能"
                            "（☆ 只能由一次性技能 / 视为拥有获得）"
                        ),
                        got=target.skill_type.value,
                        # rule_id 保持旧名（既有红行的指纹；语义已放宽成"一次性技能 / 派生"，
                        # 改名会让既有断言与文档引用一起失效——票 03 §4.1 的裁定）。
                        rule_id="heroes.granted_by_not_awakening",
                    )
                )

    # 放置声明跨**武将**的一致性（票 08 B）：同一解析 id 上两份不同的 ``placement`` 会让
    # `hero_placement_decls` 的全局表后写覆盖先写，引擎于是用 A 的归还时机返回 B 的牌。
    # 单表这里查一次（loc 精确到第二条）；**跨表**的同一条判据在 `hero_placement_decls`。
    errors.extend(_placement_conflict_errors(((file, table),)))
    return errors


def _grants_as_derived(hero: Hero, target: HeroSkill, skill: HeroSkill) -> bool:
    """``target`` 的技能定义是否把它声明为**派生技能**（夏侯霸票 02）。

    判据 = 定义上的 ``SkillDef.derived_skills`` 里有一条 ``skill_id`` 等于本技能的解析后 id
    ——"豹变视为拥有 ☆挑衅"就是这一条。它把 ☆ 的 ``granted_by`` 从"只能指向一次性技能"
    放宽成"一次性技能**或**显式派生"；目标定义不在 ``CATALOG`` 时 fail-closed（非一次性
    技能照旧报 ``heroes.granted_by_not_awakening``）。

    ``CATALOG`` 在函数体内导入（与 :func:`validate_heroes` 同一条惰性导入，避免
    ``sgs.skills`` ↔ ``sgs.data`` 的模块级环）。
    """
    from sgs.skills import CATALOG

    definition = CATALOG.get(hero_card_skill_id(hero, target))
    if definition is None:
        return False
    dependent_id = hero_card_skill_id(hero, skill)
    return any(
        declaration.skill_id == dependent_id
        for declaration in definition.derived_skills
    )


def _placement_conflict_errors(
    sources: Sequence[tuple[str, HeroTable]],
) -> list[LoadError]:
    """同一解析后技能 id 上出现**不同**的放置声明 ⇒ fail-closed（``heroes.placement_conflict``）。

    ``hero_placement_decls`` 按解析后的 id 建全局表：同一技能被两张牌各声明一次、而声明不同
    时，后一份会静默覆盖前一份。**相同**的两份（照抄）不算冲突——跨武将复用同一条技能正是
    diy-heroes 票 04 要开的门（与 ``heroes.skill_id_duplicate`` 只管**同一武将内**同一条判据）。

    消息里点名**两个来源**：``expected`` 里是首次声明者（武将 id · 条目短 id + 声明内容），
    ``got`` 里是这次的声明者；``loc`` 指向第二处的 ``placement``。
    """
    first: dict[str, tuple[PlacementDecl, str, str]] = {}
    errors: list[LoadError] = []
    for file, table in sources:
        for hero_index, hero in enumerate(table.heroes):
            for skill_index, skill in enumerate(hero.skills):
                if skill.placement is None:
                    continue
                full_id = hero_card_skill_id(hero, skill)
                seen = first.get(full_id)
                if seen is None:
                    first[full_id] = (skill.placement, hero.id, skill.id)
                    continue
                if seen[0] == skill.placement:
                    continue
                errors.append(
                    LoadError(
                        file=file,
                        loc=f"/heroes/{hero_index}/skills/{skill_index}/placement",
                        expected=(
                            f"{full_id} 的放置声明在全部武将牌上一致"
                            f"（{seen[1]}·{seen[2]} 已声明 {_placement_text(seen[0])}）"
                        ),
                        got=f"{hero.id}·{skill.id} 声明了 {_placement_text(skill.placement)}",
                        rule_id="heroes.placement_conflict",
                    )
                )
    return errors


def _placement_text(decl: PlacementDecl) -> str:
    """一份放置声明的可读形状（报错里给两份声明做对照）。"""
    return (
        f"visibility={decl.visibility.value} / "
        f"return_timing={decl.return_timing.value} / "
        f"extra_effect={decl.extra_effect}"
    )


def validate_heroes(raw: str | bytes | Mapping[str, Any], *, file: str = "<memory>") -> HeroTable:
    """校验一份武将表数据；不过则抛 :class:`DataLoadError`（聚合全部错误）。

    与 :func:`validate_content_pack` 同姿态的**三段**：版本 → 结构 → 语义，
    任何一层不过都不返回部分数据。
    """
    parsed = _parse_json(file, raw)

    version_error = _version_error(file, parsed, known=KNOWN_HEROES_SCHEMA_VERSIONS)
    if version_error is not None:
        raise DataLoadError([version_error])

    try:
        table = HeroTable.model_validate(parsed)
    except ValidationError as exc:
        raise DataLoadError(_structural_errors(file, exc)) from exc

    semantic_errors = _hero_semantic_errors(file, table)
    if semantic_errors:
        raise DataLoadError(semantic_errors)
    return table


@lru_cache(maxsize=None)
def load_heroes(pack_id: str = DEFAULT_PACK_ID) -> HeroTable:
    """加载打包数据里的武将表（``files/heroes.<pack_id>.json``）。

    纯函数式缓存：文件是**只读进料**，同 ``pack_id`` 恒得同一张已校验的表，
    故派发热路径可以反复取用而不重读磁盘。缺文件 fail-closed，报 ``heroes.not_found``。
    """
    file = f"files/heroes.{pack_id}.json"
    resource = files("sgs.data").joinpath("files", f"heroes.{pack_id}.json")
    try:
        text = resource.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise DataLoadError(
            [
                LoadError(
                    file=file,
                    loc="/",
                    expected="存在的武将表文件",
                    got=pack_id,
                    rule_id="heroes.not_found",
                )
            ]
        ) from exc
    return validate_heroes(text, file=file)


def load_hero_tables(pack_id: str = DEFAULT_PACK_ID) -> tuple[HeroTable, ...]:
    """``pack_id`` 的武将表**连同扩展武将包**（M6 票 04）：``(标准表, 界版表, …)``。

    顺序 = :data:`HERO_SUPPLEMENT_PACK_IDS` 的声明序；每一份都各自走三段校验并各自缓存
    （与 :func:`load_heroes` 同姿态）。这是"分开存、同一读取面"的唯一定义处：
    :func:`hero_skill_ids` 读它，不在调用方各拼一份表名。
    """
    return tuple(
        load_heroes(table_pack_id)
        for table_pack_id in dict.fromkeys((pack_id, *HERO_SUPPLEMENT_PACK_IDS))
    )


def hero_by_id(hero_id: str, *, pack_id: str = DEFAULT_PACK_ID) -> Hero | None:
    """按 id 跨**全部**武将表取武将（M6 票 12；M6 票 04 的"分开存、同一读取面"）。

    配将的缺省将池是标准版 + 界版的并集，故开局初始化不能再只查内容包那张表：
    ``build_initial`` 按抽到的 id 找武将数据（体力 / 势力 / 性别 / 真名）时走这里。
    与 :func:`hero_skill_ids` 同姿态——未知 id 返回 ``None``，调用方 fail-closed。
    """
    for table in load_hero_tables(pack_id):
        hero = table.by_id(hero_id)
        if hero is not None:
            return hero
    return None


def hero_skill_ids(hero_id: str, *, pack_id: str = DEFAULT_PACK_ID) -> tuple[str, ...]:
    """某武将的**全限定技能 id**（``hero.<武将 id>.<短 id>``，按数据文件里的顺序）。

    查表面 = :func:`load_hero_tables`（内容包的表 + 扩展武将包的表）：界版武将与标准版
    走同一道载体解析，故"两名界将可用"不需要第二份查找路径。
    未知 ``hero_id`` 返回空元组：调用方（载体解析）与"装备牌查不到技能定义即跳过"
    同姿态，不因一处未知引用把整局打断；数据侧的"漏配"由加载期校验负责拦。
    """
    for table in load_hero_tables(pack_id):
        hero = table.by_id(hero_id)
        if hero is not None:
            return tuple(hero_card_skill_id(hero, skill) for skill in hero.skills)
    return ()


@lru_cache(maxsize=None)
def hero_placement_decls(pack_id: str = DEFAULT_PACK_ID) -> Mapping[str, PlacementDecl]:
    """**放置三项声明**的唯一读取面（M6 票 10；spec D14 / S8）。

    返回 ``全限定技能 id → PlacementDecl``（只含**声明了** ``placement`` 的条目）。
    引擎的"当前回合结束时整批归还"按它取 ``return_timing`` / ``extra_effect``；测试的
    登记表检查按它核"每个 ``SkillDef.places_on_hero_card`` 都有一份声明"。

    **跨武将冲突 fail-closed**（票 08 B）：这张表按解析后的 id 建键，同一技能被两张牌各声明
    一次而声明不同时，后写会静默覆盖先写——故建表前先核一遍，冲突即抛
    ``heroes.placement_conflict``（消息点名两个来源）。同一张表里的冲突在 ``validate_heroes``
    就先红（loc 精确到条目），这里是**跨表**那一半（DIY 包复用既有放置技能时最容易漏）。
    """
    tables = load_hero_tables(pack_id)
    conflicts = _placement_conflict_errors(
        tuple((f"files/heroes.{table.pack_id}.json", table) for table in tables)
    )
    if conflicts:
        raise DataLoadError(conflicts)

    found: dict[str, PlacementDecl] = {}
    for table in tables:
        for hero in table.heroes:
            for skill in hero.skills:
                if skill.placement is not None:
                    found[hero_card_skill_id(hero, skill)] = skill.placement
    return MappingProxyType(found)


def hero_placement_decl(
    skill_id: str, *, pack_id: str = DEFAULT_PACK_ID
) -> PlacementDecl | None:
    """一条技能的三项声明；不是放置类技能（或数据里没有它）返回 ``None``。"""
    return hero_placement_decls(pack_id).get(skill_id)


@lru_cache(maxsize=None)
def hero_card_skill_ids(hero_id: str, *, pack_id: str = DEFAULT_PACK_ID) -> tuple[str, ...]:
    """某武将**武将牌上**（非 ☆）的全限定技能 id，按数据文件里的顺序（M6 票 06）。

    与 :func:`hero_skill_ids` 的差别只有一处：**排除 ``granted_by`` 非空的 ☆ 条目**。
    载体解析的武将牌那一路读本函数——☆ 技能的实例只来自"获得"来源
    （``Player.granted_skills``），武将牌不产出它，故未觉醒时"没有这个技能"是结构事实，
    不靠条件在派发期挡。``hero_skill_ids`` 仍回答"这名武将总共带哪些技能"（加载期闭合
    校验与界面清单读它），两者共用同一份数据、不各抄一份名单。

    **纯函数 + 进程级缓存**（票 16）：返回值只依赖 ``(hero_id, pack_id)``，而武将表由
    :func:`load_heroes` 缓存、进程内不变，故 ``lru_cache`` 零语义风险——它是载体解析的
    最热读取面（每局上万次），命中时省掉"遍历武将表 + 重建 tuple"。
    """
    for table in load_hero_tables(pack_id):
        hero = table.by_id(hero_id)
        if hero is not None:
            return tuple(
                hero_card_skill_id(hero, skill)
                for skill in hero.skills
                if skill.granted_by is None
            )
    return ()


def enabled_hero_ids(
    table: HeroTable | None = None, *, pack_id: str = DEFAULT_PACK_ID
) -> tuple[str, ...]:
    """**已启用**武将的 id（按数据文件顺序）；缺省读**全部**武将表（M6 票 12）。

    这是启用门控的**只读面**：发放段用它当"本局可发的武将池"的缺省来源，而
    :func:`validate_heroes` 用同一份 ``enabled`` 字段做条件化引用校验——两处读同一字段，
    不各抄一份名单。

    ``table`` 入参让"派生"这条判据能对一份注入的表单独验证（仍只读那一张表）；不给时
    读 :func:`load_hero_tables` 的**并集**（内容包表 + 扩展武将包）——票 12 起默认将池
    是标准版与界版的全部启用版本（spec D19 的混合局），只读内容包那张表会让界将永远发
    不出来。顺序 = 表的声明序、表内 = 数据文件顺序，故并集也是确定的。
    """
    tables = load_hero_tables(pack_id) if table is None else (table,)
    return tuple(hero.id for source in tables for hero in source.heroes if hero.enabled)

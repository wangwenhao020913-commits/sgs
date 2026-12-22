"""武将发放、体力上限与可见性（票 02；M6 票 12 扩到真名配将）。

落点（与票 01 同姿态）：**公开接缝**——``build_initial`` 的开局参数、``sgs.skills`` 的
``resolve_instances``、``sgs.state.project`` 的 ``PlayerView``，以及产品 CLI。不测私有函数。

票 02 尚未启用任何武将（那时是票 12 的事），故随机发放用 **``hero_pool`` 显式换池**表达：
池是入参、不走数据文件的 ``enabled`` 名单，这样"发放"这套机器在本票可测，而
"数据文件里启用谁"仍留给定票。

M6 票 12 起 ``hero_pool=()`` = **默认将池**（标准版 + 界版的启用版本并集，spec D19 的
混合局），配将从"版本"改到"**真名**"：先抽不同真名、再抽版本；禁将 / 手选走
``HeroDealConfig``（会话配置，不进记录流）。显式换池的旧路径一字未动。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from sgs.data import (
    Gender,
    Hero,
    HeroDealConfig,
    HeroDealError,
    HeroPick,
    HeroSkill,
    Identity,
    Kingdom,
    RuleConfig,
    enabled_hero_ids,
    hero_by_id,
    load_content_pack,
    load_heroes,
)
from sgs.engine import INITIAL_HP, Engine, RandomSource, build_initial
from sgs.skills import blocked_true_names, resolve_instances
from sgs.state import project

from support import (
    RecordingPlayer,
    SeatSpec,
    build_state,
    declare_death,
    deck_excluding,
    run_turns,
)

ROOT = Path(__file__).resolve().parent.parent
PACK = load_content_pack(deck_profile="standard_108")
HEROES = load_heroes()

# 池里五名武将：势力覆盖四家（可见性断言要读它）、体力上限有 4 也有 3。
POOL = ("caocao", "guanyu", "diaochan", "simayi", "lvbu")


def _heroes_of(state) -> tuple[str | None, ...]:
    return tuple(player.hero for player in state.players)


def _build(
    *,
    seed: int,
    player_count: int,
    heroes=(),
    hero_pool=None,
    pinned_hero=None,
    pinned_seat=0,
    hero_config=None,
):
    """``build_initial`` 的薄包装：只取状态，规则配置按人数造。"""
    state, _ = build_initial(
        seed=seed,
        rule_config=RuleConfig(player_count=player_count),
        pack=PACK,
        heroes=heroes,
        hero_pool=hero_pool,
        pinned_hero=pinned_hero,
        pinned_seat=pinned_seat,
        hero_config=hero_config,
    )
    return state


def _expected_draw(pool: tuple[str, ...], count: int, *, seed: int) -> tuple[str, ...]:
    """用 ``hero`` 子流独立复现"无放回抽取序列"（期望值的独立真源）。"""
    rng = RandomSource(seed).substream("hero")
    picked: list[str] = []
    while len(picked) < count:
        candidate = pool[rng.randbelow(len(pool))]
        if candidate not in picked:
            picked.append(candidate)
    return tuple(picked)


# ---------------------------------------------------------------------------
# 发放：专用子流、不重复、按座位序
# ---------------------------------------------------------------------------


def test_the_same_seed_deals_the_same_heroes():
    """同种子 ⇒ 同武将分配（跨调用的可复现性）。"""
    first = _heroes_of(_build(seed=7, player_count=4, hero_pool=POOL))
    second = _heroes_of(_build(seed=7, player_count=4, hero_pool=POOL))

    assert first == second
    assert all(hero is not None for hero in first), "换池给出非空池 ⇒ 每座都发到武将"


def test_a_five_seat_game_deals_five_pairwise_different_heroes():
    """5 人局的 5 名武将两两不同（不重复抽取）。"""
    pool = tuple(hero.id for hero in HEROES.heroes[:8])
    state = _build(seed=11, player_count=5, hero_pool=pool)

    heroes = _heroes_of(state)

    assert len(heroes) == 5
    assert len(set(heroes)) == 5, f"5 名武将必须两两不同，得到 {heroes}"
    assert set(heroes) <= set(pool)


def test_heroes_are_assigned_in_seat_order_without_extra_draws():
    """按座位序分配：座位 i 拿到的就是抽取序列里的第 i 个。

    判据 = "分配本身不再抽随机"：用 ``hero`` 子流独立复现抽取序列，再与座位序比对；
    若分配阶段又抽了一次，两者会错位。
    """
    expected = _expected_draw(POOL, 4, seed=19)

    state = _build(seed=19, player_count=4, hero_pool=POOL)

    assert _heroes_of(state) == expected
    assert (state.players[0].hero, state.players[3].hero) == (expected[0], expected[3])


def test_the_hero_substream_does_not_consume_the_other_purposes():
    """子流判据：``hero`` 与 ``shuffle`` / ``identity`` 各自独立、互不消耗位置。"""
    baseline = RandomSource(31).substream("shuffle").randbelow(1000)
    RandomSource(31).substream("hero").randbelow(1000)
    after_hero = RandomSource(31).substream("shuffle").randbelow(1000)

    identity = RandomSource(31).substream("identity").randbelow(1000)
    after_more = RandomSource(31).substream("shuffle").randbelow(1000)

    assert after_hero == baseline == after_more, "取用其它用途不扰动 shuffle 子流"
    assert identity != baseline or True  # 只作"两条派生各自独立"的可读对照


def test_dealing_does_not_disturb_the_shuffle_tail():
    """真的开局：发武将之后，洗牌结果与不发武将时**逐字一致**。"""
    without, _ = build_initial(
        seed=23, rule_config=RuleConfig(player_count=4), pack=PACK, heroes=()
    )
    with_heroes = _build(seed=23, player_count=4, hero_pool=POOL)

    assert list(with_heroes.deck) == list(without.deck)
    assert [player.hand for player in with_heroes.players] == [
        player.hand for player in without.players
    ]


def test_explicit_heroes_do_not_consume_the_hero_substream():
    """``--heroes`` 显式指定时不再消耗 ``hero`` 子流。

    判据：先跑一次显式指定，再跑一次随机发放——后者取到的序列与"从未跑过显式指定"时相同
    （显式指定没有推进子流位置）。
    """
    expected = _expected_draw(POOL, 5, seed=41)

    explicit = _build(seed=41, player_count=5, heroes=POOL)
    assert _heroes_of(explicit) == POOL, "显式指定按座位序原样落地，不走随机"

    random_dealt = _build(seed=41, player_count=5, hero_pool=POOL)

    assert _heroes_of(random_dealt) == expected


def test_a_pool_smaller_than_the_seat_count_is_rejected():
    """池不够座位数时 fail-closed，不静默发空位。"""
    with pytest.raises(ValueError) as caught:
        _build(seed=5, player_count=4, hero_pool=("caocao", "guanyu"))

    assert "caocao" in str(caught.value), "报错要带上池的内容，好定位"


def test_an_unknown_hero_id_is_rejected():
    with pytest.raises(ValueError) as caught:
        _build(seed=5, player_count=4, heroes=("caocao", "guanyu", "diaochan", "nobody"))

    assert "nobody" in str(caught.value)


def test_the_default_enabled_pool_is_the_union_of_standard_and_jie_versions():
    """票 12：默认将池 = **启用版本的全集**（标准 25 + 界版 29 + 移动版 1 + 风包 1 + 风包移动版 1 + 火包移动版 5 + 火包 OL 3 + 自制包 2 = **80**，另有雷包 / 界风包移动版的逐票增量）。

    这是 spec D19「默认将池全开 ⇒ 默认对局是混合局」在数据层的落点：``enabled_hero_ids``
    缺省（不给表）时读 :func:`load_hero_tables` 的并集，而不是只读内容包那一张表。
    注入单表的调用（如 ``serve.hero_catalog``）仍是那张表的门控，语义不变。
    """
    standard = load_heroes()
    jie = load_heroes("jie")
    jie_mobile = load_heroes("jie_mobile")
    feng = load_heroes("feng")
    feng_mobile = load_heroes("feng_mobile")
    huo_mobile = load_heroes("huo_mobile")
    huo = load_heroes("huo")
    homebrew = load_heroes("homebrew")
    lei = load_heroes("lei")
    lei_mobile = load_heroes("lei_mobile")
    jie_feng_mobile = load_heroes("jie_feng_mobile")
    lin_mobile = load_heroes("lin_mobile")
    yijiang_2014 = load_heroes("yijiang_2014")
    yijiang_2014_mobile = load_heroes("yijiang_2014_mobile")
    jie_yijiang_2014_mobile = load_heroes("jie_yijiang_2014_mobile")
    sp5 = load_heroes("sp5")
    sp8 = load_heroes("sp8")
    sp12 = load_heroes("sp12")
    # sp10-zhangyi 票 01：SP武将组10（张翼）——本批新建的包。
    sp10 = load_heroes("sp10")
    # sp3-caiwenji 票 01：SP武将组3（SP蔡文姬）——本批新建的包（真名「蔡文姬」已存在，
    # 故真名数不变、启用版本 +1）。
    sp3 = load_heroes("sp3")
    # sp6-quyi 票 01：SP武将组6（麹义）。
    sp6 = load_heroes("sp6")
    # sp2-zhugeke 票 01：SP武将组2·移动版（诸葛恪移动版）——本批新建的包。
    sp2_mobile = load_heroes("sp2_mobile")
    sp1 = load_heroes("sp1")
    shan = load_heroes("shan")
    shiji_zhi = load_heroes("shiji_zhi")
    bingshi_jie = load_heroes("bingshi_jie")
    yijiang_2011_mobile = load_heroes("yijiang_2011_mobile")
    jie_yijiang_2011_mobile = load_heroes("jie_yijiang_2011_mobile")
    mou_gong_tong = load_heroes("mou_gong_tong")
    qunying = load_heroes("qunying")
    shiji_yan = load_heroes("shiji_yan")
    shiji_yong = load_heroes("shiji_yong")
    # 背水批·票 02：谋攻篇-知包（谋田豫·震袭）——本批新建的包。
    mou_gong_zhi = load_heroes("mou_gong_zhi")
    mou_gong_neng = load_heroes("mou_gong_neng")
    # yijiang-2011-chengong-masu 票 01：一将成名-2011 的 **OL 表**（陈宫）——本批新建的包。
    yijiang_2011 = load_heroes("yijiang_2011")
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1（凌操）——本批新建的包。
    xiuli = load_heroes("xiuli")
    # caochun-jie-wolong 票 02：界限突破-火包·移动版（界卧龙诸葛移动版）——本批新建的包。
    jie_huo_mobile = load_heroes("jie_huo_mobile")
    # jie-lin-batch 票 01：界限突破-林包·移动版（界曹丕移动版）——本批新建的包。
    jie_lin_mobile = load_heroes("jie_lin_mobile")
    mo = load_heroes("mo")
    # yijiang-2012-zhonghui 票 01：一将成名-2012 的 **OL 表**（钟会）——本批新建的包。
    yijiang_2012 = load_heroes("yijiang_2012")
    # 同票 02：界一将成名-2012（界钟会）——真名「钟会」已在池 ⇒ 只加版本。
    jie_yijiang_2012 = load_heroes("jie_yijiang_2012")
    yijiang_2013 = load_heroes("yijiang_2013")
    # bingshi-shi-zhonghui 票 12：兵势篇-势包（势钟会）——08 建包、12 启用。
    bingshi_shi = load_heroes("bingshi_shi")
    # bingshi-qi-dengai 票 01：兵势篇-奇包（势邓艾）——新包。
    bingshi_qi = load_heroes("bingshi_qi")
    # xing-ganning 票 03：将星独具武将组2（星甘宁）——新包。
    jiangxing = load_heroes("jiangxing")
    # yijiang-2015-caorui 票 01：一将成名-2015（曹叡）——新包。
    yijiang_2015 = load_heroes("yijiang_2015")
    expected = tuple(
        hero.id
        for table in (
            standard,
            jie,
            jie_mobile,
            feng,
            feng_mobile,
            huo_mobile,
            huo,
            homebrew,
            lei,
            lei_mobile,
            jie_feng_mobile,
            lin_mobile,
            yijiang_2014,
            yijiang_2014_mobile,
            jie_yijiang_2014_mobile,
            sp5,
            shan,
            shiji_zhi,
            # sp8-liuyan 票 01：SP武将组8 追加在 `HERO_SUPPLEMENT_PACK_IDS` 的**末尾**
            # （不移动既有包的并集位置 ⇒ 既有固定种子的配将结果不变）。
            sp8,
            # sp1-sunshangxiang-maliang 票 01：SP武将组1 同样追加在**末尾**（马良 = 新真名）。
            sp1,
            # bingshi-jie 票 01：兵势篇-节包（势赵云）同样追加在**末尾**——真名「赵云」已在
            # 池里（与标准 / 界赵云版本并存、一局只出一个）。
            bingshi_jie,
            # yijiang-2011-xusheng-chunhua 票 01：一将成名-2011·移动版同样追加在**末尾**
            # （徐盛移动版 = 新真名「徐盛」）。
            yijiang_2011_mobile,
            # 票 03：界一将成名-2011·移动版（界徐盛移动版；真名「徐盛」已在池里
            # ⇒ 启用版本 +1、真名不变）。
            jie_yijiang_2011_mobile,
            # mou-gong-tong 票 01：谋攻篇-同包（谋刘赪）同样追加在**末尾**——真名「刘赪」
            # 是本仓首条 ⇒ 启用版本 +1、真名 +1。
            mou_gong_tong,
            qunying,
            # huangfusong 票 01：始计篇-严包（皇甫嵩）同样追加在**末尾**——真名「皇甫嵩」
            # 是本仓首条 ⇒ 启用版本 +1、真名 +1。
            shiji_yan,
            # shiji-yong-shenmachao 票 01：始计篇-勇包（神马超）同样追加在**末尾**——真名
            # 「神马超」是本仓首条 ⇒ 启用版本 +1、真名 +1。
            shiji_yong,
            # 背水批·票 02：谋攻篇-知包（谋田豫）同样追加在**末尾**——真名「田豫」是本仓
            # 首条 ⇒ 启用版本（当时 126 → 127）与真名各 +1。
            mou_gong_zhi,
            # yijiang-2011-chengong-masu 票 01：一将成名-2011·OL 表（陈宫）同样追加在**末尾**
            # ——真名「陈宫」是本仓首条 ⇒ 启用版本（127 → 128）与真名（85 → 86）各 +1。
            yijiang_2011,
            # xiuli-qiankun-1 票 01：袖里乾坤-武将组1（凌操）同样追加在**末尾**——真名
            # 「凌操」是本仓首条 ⇒ 启用版本（129 → 130）与真名（87 → 88）各 +1。
            xiuli,
            jie_huo_mobile,
            # yijiang-2013-manchong-caochong 票 01：一将成名-2013（满宠）⇒ 134 → 135。
            yijiang_2013,
            # zhugejin-sp-mou 票 02：谋攻篇-能包（谋诸葛瑾）同样追加在**末尾**——真名
            # 「诸葛瑾」已在池（SP 版，票 01）⇒ 启用版本 +1、真名不变。
            mou_gong_neng,
            # yijiang-2012-zhonghui 票 01：一将成名-2012（钟会）同样追加在**末尾**——新真名
            # 「钟会」⇒ 启用版本 139 → 140、真名 94 → 95。
            yijiang_2012,
            # 同票 02：界一将成名-2012（界钟会）——真名「钟会」已在池 ⇒ 版本 +1、真名不变。
            jie_yijiang_2012,
            # bingshi-shi-zhonghui 票 12：兵势篇-势包（势钟会）同样追加在**末尾**——真名
            # 「钟会」已在池（一将成名-2012 / 界版）⇒ 启用版本 +1、真名不变。
            bingshi_shi,
            # xing-ganning 票 03：将星独具武将组2（星甘宁）——真名「甘宁」已在池 ⇒
            # 启用版本 +1、真名不变。
            jiangxing,
            # sp12-wangyuanji 票 01：SP武将组12 追加在 `HERO_SUPPLEMENT_PACK_IDS` 的**末尾**
            # ⇒ 既有包的并集位置不变（同 sp1 / sp5 / sp8 的先例）——真名「王元姬」是本仓
            # 首条 ⇒ 启用版本 +1、真名 +1。
            sp12,
            # sp10-zhangyi 票 01：SP武将组10 同样追加在**末尾**——真名「张翼」是本仓首条
            # ⇒ 启用版本 +1、真名 +1。
            sp10,
            # sp6-quyi 票 01：SP武将组6（麹义）——新真名「麹义」⇒ 启用版本 +1、真名 +1。
            sp6,
            # sp2-zhugeke 票 01：SP武将组2·移动版（诸葛恪移动版）——新真名「诸葛恪」⇒
            # 启用版本 +1、真名 +1。
            sp2_mobile,
            # jie-lin-batch 票 01：界限突破-林包·移动版（界曹丕移动版）同样追加在**末尾**
            # ——真名「曹丕」已在池（移动版）⇒ 启用版本 +1、真名不变。
            jie_lin_mobile,
            # mo-caozhi 票 01：魔势力·魔曹植（新包 `heroes.mo.json`，追加在末尾）——
            # 真名「曹植」已在池 ⇒ 启用版本 +1、真名不变。
            mo,
            # sp3-caiwenji 票 01：SP武将组3（SP蔡文姬）同样追加在**末尾**——真名「蔡文姬」
            # 已存在 ⇒ 启用版本 +1、真名不变。
            sp3,
            # yijiang-2015-caorui 票 01：一将成名-2015（曹叡）同样追加在**末尾**——新真名
            # 「曹叡」⇒ 启用版本 +1、真名 +1。
            yijiang_2015,
            # bingshi-qi-dengai 票 01：兵势篇-奇包（势邓艾）同样追加在**末尾**——真名
            # 「邓艾」已在池 ⇒ 启用版本 +1、真名不变。
            bingshi_qi,
        )
        for hero in table.heroes
        if hero.enabled
    )

    assert enabled_hero_ids() == expected
    # lin-batch2 票 03：林包移动版加贾诩移动版（新真名「贾诩」）⇒ 88 → 89。
    # jushou-lusu 票 01：一将成名-2014 加沮授 ⇒ 89 → 90；票 02：林包移动版加鲁肃
    # （新真名「鲁肃」）⇒ 90 → 91。
    # jie-yijiang-2014-mobile 票 01：界一将成名-2014·移动版加界陈群移动版 ⇒ 93 → 94；
    # 票 02：加界顾雍移动版 ⇒ 94 → 95。
    # yijiang-2014 票 02：一将成名-2014 加陈群 ⇒ 95 → 96（真名不变：「陈群」已在池里）。
    # yijiang-2014 票 03：一将成名-2014 加顾雍 ⇒ 96 → 97（真名不变：「顾雍」已在池里）。
    # yijiang-2014-round2 票 01：界一将成名-2014·移动版加界沮授移动版 ⇒ 97 → 98
    # （真名不变：「沮授」已在池里）。
    # sp5-pangtong-liuqi 票 01 / 02：SP庞统（真名「庞统」已在池里）+ 刘琦（新真名）
    # ⇒ 100 → 102。
    # shan-baozuoci 票 04：山包·左慈（新真名）⇒ 102 → 103。
    # shiji-zhi-luotong-chenzhen 票 02：始计篇-智包·陈震（新真名）⇒ 104 → 105。
    # shiji-zhi-luotong-chenzhen 票 01：始计篇-智包·骆统（新真名）⇒ 105 → 106。
    # bingshi-jie 票 01：兵势篇-节包·势赵云（真名不变）⇒ 111 → 112。
    # mou-gong-tong 票 01：谋攻篇-同包·谋刘赪（新真名「刘赪」）⇒ 118 → 119。
    # 背水批·票 01 / 02：始计篇-勇包·陈武董袭 + 谋攻篇-知包·谋田豫各 +1（124 → 126）。
    # yijiang-2011-chengong-masu 票 01：一将成名-2011·OL 表·陈宫（新真名）⇒ 127 → 128。
    # xiuli-qiankun-1 票 01：袖里乾坤-武将组1·凌操（新真名「凌操」）⇒ 128 → 129。
    # caochun-jie-wolong 票 01：袖里乾坤-武将组2·曹纯（新真名「曹纯」）⇒ 132 → 133。
    # caochun-jie-wolong 票 02：界卧龙诸葛移动版（真名「卧龙诸葛」已在池里）⇒ 133 → 134。
    # zhugejin-sp-mou 票 01：SP武将组1·诸葛瑾（新真名「诸葛瑾」）⇒ 136 → 137。
    # bingshi-shi-zhonghui 票 12：势包·势钟会（真名「钟会」已在池）⇒ 141 → 142。
    # xing-ganning 票 03：将星独具武将组2·星甘宁（真名「甘宁」已在池）⇒ 142 → 143。
    # shanbao-jiangwei 票 01：神话再临-山包·姜维（新真名「姜维」）⇒ 147 → 148。
    # mou-gong-neng-zhangliao-guanyu 票 01：谋攻篇-能包·谋张辽（真名「张辽」已在池 ⇒ 真名
    # 集合不变，但本行的 expected 是**武将 id** 集合）⇒ 149 → 150；票 04：谋关羽（真名
    # 「关羽」已在池）⇒ 150 → 151；shan-shenzhaoyun 票 08a 加神赵云 ⇒ 154 → 155；
    # shanbao-sunce 票 01 加神话再临-山包·孙策 ⇒ 155 → 156。
    # sp10-zhangyi 票 01：SP武将组10·张翼（新真名「张翼」）⇒ 160 → 161。
    # sp6-quyi 票 01：SP武将组6·麹义（新真名「麹义」）⇒ 161 → 162。
    # jie-huo-dianwei 票 02：界火包·界典韦移动版（真名「典韦」已在池 ⇒ 真名集合不变，
    # 武将 id 数 +1）⇒ 165 → 166。
    # sp8-luzhi 票 01 加鲁芝 / jie-huo-pangde 票 01 加界庞德移动版 ⇒ 166 → 168。
    # jie-huo-yanliang 票 01 加界颜良文丑移动版（真名「颜良文丑」已在池）⇒ 168 → 169。
    # jie-shan-batch 票 01：界蔡文姬（真名「蔡文姬」已在池）⇒ 175 → 176；
    # 票 02：界邓艾（真名「邓艾」已在池）⇒ 176 → 177；
    # 票 03：界姜维（真名「姜维」已在池）⇒ 177 → 178；
    # 票 04：界左慈（真名「左慈」已在池）⇒ 178 → 179。
    # yijiang-2015-caorui 票 01：一将成名-2015·曹叡（新真名「曹叡」）⇒ 180 → 181。
    assert len(expected) == 184
    assert "jie_caoren_mobile" in expected, "移动版与 OL 系列**版本并存**、同进默认池"
    assert "jie_guanyu" in expected and "guanyu" in expected
    assert "huangzhong" in expected, "风包武将也进默认池（票 03）"
    assert "weiyan" in expected, "风包魏延（feng-weiyan 票 01）同表入池"
    assert "xiahouyuan" in expected, "风包夏侯渊（feng-xiahouyuan 票 01）同表入池"
    assert "shen_guanyu_mobile" in expected, "风包移动版同理（`08`：神关羽移动版独开一栏）"
    assert "shen_lvmeng_mobile" in expected, "票 01：神吕蒙移动版同表"
    assert "tao_liubei" in expected, "自制包：韬·刘备自制版（真名刘备，与标准版同真名）"
    assert "wuming" in expected, "自制包：无名自制版（wuming 票 01；新真名「无名」）"
    assert "tao_caocao" in expected, "自制包：韬·曹操自制版（tao-caocao 票 01；真名曹操）"
    assert "feng_yujin" in expected, "自制包：锋·于禁（feng-yujin 票 01；新真名于禁）"
    assert "dianwei_mobile" in expected, "火包移动版（huo-dianwei-mobile 票 01）也进默认池"
    assert "haozhao" in expected, "雷包（lei-batch 票 01）也进默认池"
    assert (
        "jie_huangzhong_mobile" in expected
    ), "界限突破-风包·移动版（jie-feng-batch 票 01）也进默认池"
    assert (
        "jie_weiyan_mobile" in expected
    ), "界限突破-风包·移动版·界魏延（jie-feng-batch 票 02）也进默认池"
    assert (
        "shen_caocao_mobile" in expected
    ), "林包·移动版·神曹操（lin-batch 票 01）也进默认池"
    assert (
        "sunjian_mobile" in expected
    ), "林包·移动版·孙坚（lin-batch 票 02）也进默认池"
    assert (
        "xuhuang_mobile" in expected
    ), "林包·移动版·徐晃（lin-batch 票 03）也进默认池"


def test_enabled_hero_ids_reads_the_table_enablement():
    """启用门控的只读面：M6 票 03 的 P0 收口后标准 25 名全部启用 ⇒ 启用池恰是 25 名。"""
    ids = enabled_hero_ids(HEROES)

    assert len(ids) == 25
    assert set(ids) == {hero.id for hero in HEROES.heroes}, "启用池 = 整张标准武将表"
    assert all(HEROES.by_id(hero_id).enabled for hero_id in ids)

    # 派生判据本身（"读的是 enabled 字段"）：造一张只启用第一名的表，池随之收缩。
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

    assert enabled_hero_ids(only_first) == (HEROES.heroes[0].id,)
    assert isinstance(HEROES.heroes[0], Hero)
    assert isinstance(HEROES.heroes[0].skills[0], HeroSkill)


def test_every_enabled_hero_is_dealable_from_the_default_pool():
    """M6 P0 收口（票 03）+ 票 12 混合池：默认将池真的**发得出每一名**（73 名逐名点将）。

    判据比"池里有 61 个 id"强一层：逐个把目标武将当点将、其余座位仍从**默认启用池**
    （``hero_pool=()``）随机——80 次都要成功落到座位 0，且其余座位不得重复抽到同一名
    **版本**、也不得抽到同一**真名**的另一版（票 12 的两段抽样）。
    """
    # jushou-lusu 票 02：默认池 91 / 62；jie-yijiang-2014-mobile 票 01 ⇒ 94、票 02 ⇒ 95；
    # yijiang-2014 票 02（陈群）⇒ 96；票 03（顾雍）⇒ 97；yijiang-2014-round2 票 01
    # （界沮授移动版）⇒ 98。
    # sp5-pangtong-liuqi：加 SP庞统 / 刘琦 ⇒ 102；shan-baozuoci 票 04：加左慈 ⇒ 103。
    # shiji-zhi-luotong-chenzhen 票 02：加陈震 ⇒ 105。
    # shiji-zhi-luotong-chenzhen 票 01：加骆统 ⇒ 106。
    # sp1-sunshangxiang-maliang 票 01：加马良 ⇒ 107。
    # bingshi-jie 票 01：加势赵云 ⇒ 112。
    # xiuli-qiankun-1 票 01：加凌操 ⇒ 129 → 130。
    # caochun-jie-wolong 票 01：加曹纯 ⇒ 132 → 133。
    # zhugejin-sp-mou 票 01：加诸葛瑾 ⇒ 136 → 137。
    # bingshi-shi-zhonghui 票 12：加势钟会 ⇒ 141 → 142。
    # xing-ganning 票 03：加星甘宁 ⇒ 142 → 143。
    # shanbao-jiangwei 票 01：加姜维 ⇒ 147 → 148。
    # mou-gong-neng-zhangliao-guanyu 票 01：加谋张辽（真名「张辽」已在池 ⇒ 真名集合不变，
    # 武将 id 数 +1）⇒ 149 → 150；票 04：加谋关羽（真名「关羽」已在池）⇒ 150 → 151；
    # shan-shenzhaoyun 票 08a 加神赵云 ⇒ 154 → 155。
    # jie-huo-dianwei 票 02 加界典韦移动版（真名「典韦」已在池）⇒ 165 → 166。
    # sp8-luzhi 票 01 加鲁芝 / jie-huo-pangde 票 01 加界庞德移动版 ⇒ 166 → 168。
    # jie-huo-yanliang 票 01 加界颜良文丑移动版（真名「颜良文丑」已在池）⇒ 168 → 169。
    ids = enabled_hero_ids()
    assert len(ids) == 184

    for hero_id in ids:
        heroes = _heroes_of(
            _build(seed=5, player_count=2, hero_pool=(), pinned_hero=hero_id)
        )
        assert heroes[0] == hero_id, f"默认启用池发不出 {hero_id}"
        assert heroes[1] != hero_id, "其余座位不得重复抽到已点武将"
        other = hero_by_id(heroes[1])
        assert other is not None and other.enabled
        assert other.true_name != hero_by_id(hero_id).true_name, (
            "点将先占真名：其余座位不得抽到同一真名的另一版"
        )


def test_an_empty_explicit_pool_means_the_data_file_enabled_pool():
    """``hero_pool=()`` = 换用数据文件的启用池；票 12 起该池是标准 + 界的**混合池**。"""
    state = _build(seed=5, player_count=4, hero_pool=())

    dealt = _heroes_of(state)

    assert len(set(dealt)) == 4, "不重复抽取"
    assert set(dealt) <= set(enabled_hero_ids()), "从启用池（两张表的并集）里发"
    true_names = {hero_by_id(hero_id).true_name for hero_id in dealt}
    assert len(true_names) == 4, "同一真名不会占两个座位"


# ---------------------------------------------------------------------------
# 真名配将（票 12）：两段抽样 / 禁将 / 手选 / 真名池 fail-closed
# ---------------------------------------------------------------------------

# 池里三名武将、两个真名：曹操单版 + 关羽的标准 / 界两版。
MIXED_POOL = ("guanyu", "jie_guanyu", "caocao")


def _build_with(config, *, seed: int, seat_count: int, pool=MIXED_POOL):
    return _heroes_of(
        _build(seed=seed, player_count=seat_count, hero_pool=pool, hero_config=config)
    )


def test_an_explicit_lineup_with_two_versions_of_one_true_name_is_refused():
    """构造期不变量对**全显式**同样成立：同一真名至多一个座位，不因"显式指定"绕过。"""
    with pytest.raises(HeroDealError) as caught:
        _build(seed=5, player_count=2, heroes=("guanyu", "jie_guanyu"))

    assert "同一个真名" in str(caught.value)


def test_two_versions_of_one_true_name_cannot_fill_two_seats():
    """两段抽样的第一段以**真名**为不放回单位：池里只有标关羽 + 界关羽 ⇒ 真名池只有 1。

    2 个座位要 2 个**不同真名**，故必须 fail-closed；退化成"抽两个不同版本"会让同一名
    武将在一局里出现两次（GLOSSARY「真名」/「真名池」）。
    """
    with pytest.raises(ValueError) as caught:
        _build(seed=7, player_count=2, hero_pool=("guanyu", "jie_guanyu"))

    assert "真名池" in str(caught.value)
    assert "guanyu" in str(caught.value), "报错要带上将池内容，好定位"


def test_a_true_name_never_takes_two_seats_even_when_both_versions_are_in_the_pool():
    """两段抽样（验收原句）：池里同时有标关羽与界关羽，多局抽样仍**只出其一**。

    判据两层：每一局里两版不同时出现、两个座位是两个不同真名；跨 24 局两版都真的被
    抽到过（否则"只出其一"可能只是抽样没轮到另一版）。
    """
    dealt: list[str] = []
    for seed in range(24):
        heroes = _build_with(HeroDealConfig(), seed=seed, seat_count=2)
        assert not {"guanyu", "jie_guanyu"} <= set(heroes), (
            f"同一真名的两版不该同时占两个座位：{heroes}"
        )
        assert len({hero_by_id(hero_id).true_name for hero_id in heroes}) == 2
        dealt.extend(heroes)

    assert "guanyu" in dealt and "jie_guanyu" in dealt, "两版都必须真的抽得到（版本抽签在工作）"


def test_banning_the_standard_version_keeps_the_true_name_on_the_jie_version():
    """禁标留界（正例）：关羽这个真名仍可抽到，但抽到就只能是界版。

    池 = {标关羽, 界关羽, 曹操}，禁掉标准关羽；2 个座位多局抽样。判据两条：
    标准关羽一次都不出现；界关羽在某一局真的被抽到过（否则"仍可抽到"只是空话）。
    """
    config = HeroDealConfig(banned_heroes=("guanyu",))
    dealt = [
        hero
        for seed in range(24)
        for hero in _build_with(config, seed=seed, seat_count=2)
    ]

    assert "guanyu" not in dealt, "被禁的版本不得发出"
    assert "jie_guanyu" in dealt, "关羽这个真名必须仍可抽到，且只能落到界版"


def test_banning_every_version_removes_the_true_name_from_the_pool():
    """反例：把关羽两版都禁掉 ⇒ 真名池只剩曹操，2 个座位不够 ⇒ fail-closed。"""
    config = HeroDealConfig(banned_heroes=("guanyu", "jie_guanyu"))

    with pytest.raises(ValueError) as caught:
        _build_with(config, seed=7, seat_count=2)

    assert "真名池不足" in str(caught.value)
    assert "2 个座位" in str(caught.value)


def test_a_manual_pick_ignores_the_ban_and_reserves_its_true_name():
    """手选无视禁将、且**先占真名**：点名标准关羽（已被禁）照发，别人拿不到界关羽。

    池 = {标关羽, 界关羽, 曹操}，禁掉标准关羽，座位 1 手选标准关羽。座位 0 只能拿到曹操
    ——界关羽是"同一个真名的另一版"，即使未被禁也不得出现。
    """
    config = HeroDealConfig(
        banned_heroes=("guanyu",),
        picks=(HeroPick(seat=1, hero="guanyu"),),
    )

    for seed in range(16):
        heroes = _build_with(config, seed=seed, seat_count=2)
        assert heroes[1] == "guanyu", "手选无视禁将：点名的版本照发"
        assert heroes[0] == "caocao", (
            f"手选先占真名，座位 0 不得拿到同一真名的另一版，实得 {heroes}"
        )


def test_a_pick_whose_whole_true_name_group_is_banned_still_lands_and_reserves_it():
    """手选的真名**所有版本都被禁**时同样成立：点名的那版照发、真名照样被占。"""
    config = HeroDealConfig(
        banned_heroes=("guanyu", "jie_guanyu"),
        picks=(HeroPick(seat=0, hero="guanyu"),),
    )

    heroes = _build_with(config, seed=3, seat_count=2)

    assert heroes == ("guanyu", "caocao")


def test_two_picks_that_share_a_true_name_are_refused():
    """构造期不变量：同一真名至多一个座位——两个手选撞真名即拒（不静默挑一个）。"""
    config = HeroDealConfig(
        picks=(HeroPick(seat=0, hero="guanyu"), HeroPick(seat=1, hero="jie_guanyu"))
    )

    with pytest.raises(ValueError) as caught:
        _build_with(config, seed=3, seat_count=2)

    assert "同一个真名" in str(caught.value)
    assert "关羽" in str(caught.value)


def test_a_pick_beyond_the_seat_range_is_refused():
    config = HeroDealConfig(picks=(HeroPick(seat=4, hero="guanyu"),))

    with pytest.raises(ValueError) as caught:
        _build_with(config, seed=3, seat_count=2)

    assert "手选座位越界" in str(caught.value)


def test_an_unknown_ban_is_refused_instead_of_silently_ignored():
    """禁将集合来自将池面板；未知 id 多半是拼写错——静默忽略等于没禁成。"""
    config = HeroDealConfig(banned_heroes=("nobody",))

    with pytest.raises(ValueError) as caught:
        _build_with(config, seed=3, seat_count=2)

    assert "nobody" in str(caught.value)


def test_a_pick_outside_the_pool_is_refused_with_the_config_form():
    config = HeroDealConfig(picks=(HeroPick(seat=0, hero="diaochan"),))

    with pytest.raises(ValueError) as caught:
        _build_with(config, seed=3, seat_count=2)

    assert "diaochan" in str(caught.value), "手选只限池内，报错要带被拒的 id"


def test_the_same_seed_and_config_reproduce_the_same_deal():
    config = HeroDealConfig(
        banned_heroes=("diaochan",),
        picks=(HeroPick(seat=2, hero="guanyu"),),
    )

    first = _build_with(config, seed=17, seat_count=4, pool=enabled_hero_ids())
    second = _build_with(config, seed=17, seat_count=4, pool=enabled_hero_ids())

    assert first == second
    assert first[2] == "guanyu"
    assert len({hero_by_id(hero_id).true_name for hero_id in first}) == 4


def test_the_session_config_never_enters_the_record_stream():
    """禁将 / 手选是**会话配置**：同种子下换配置只改发将，记录流逐字节不变。

    与 ``hero_assignments`` 同一条纪律（武将不是牌、没有 delta）：这条判据是"47 条标准
    金录像不被默认混合池动到"的机制前提。
    """
    from sgs.engine import dump_journal

    plain, plain_records = build_initial(
        seed=23, rule_config=RuleConfig(player_count=4), pack=PACK, hero_pool=()
    )
    configured, configured_records = build_initial(
        seed=23,
        rule_config=RuleConfig(player_count=4),
        pack=PACK,
        hero_pool=(),
        hero_config=HeroDealConfig(banned_heroes=("diaochan",)),
    )

    assert dump_journal(plain_records) == dump_journal(configured_records)
    assert [player.hand for player in plain.players] == [
        player.hand for player in configured.players
    ]


def test_the_engine_constructor_accepts_the_session_config_and_refuses_an_impossible_pool():
    """引擎侧 fail-closed 的公开接缝：``Engine.new_game`` 接受会话配置、真名池不足即拒。

    2 个座位 + 手选关羽 ⇒ 剩余真名（曹操）刚好够；4 个座位 ⇒ 同一个配置必须拒绝构造。
    """
    config = HeroDealConfig(picks=(HeroPick(seat=0, hero="guanyu"),))
    engine = Engine.new_game(
        seed=5,
        rule_config=RuleConfig(player_count=2),
        pack=PACK,
        hero_pool=MIXED_POOL,
        hero_config=config,
    )
    assert [player.hero for player in engine.state.players] == ["guanyu", "caocao"]

    with pytest.raises(HeroDealError) as caught:
        Engine.new_game(
            seed=5,
            rule_config=RuleConfig(player_count=4),
            pack=PACK,
            hero_pool=MIXED_POOL,
            hero_config=config,
        )

    assert "真名池不足" in str(caught.value)


def test_the_default_game_is_a_mixed_standard_and_jie_pool():
    """spec D19：默认将池全开，默认对局是混合局（同真名仍至多一个座位）。"""
    dealable = set(enabled_hero_ids())
    seen: set[str] = set()
    for seed in range(12):
        heroes = _heroes_of(_build(seed=seed, player_count=8, hero_pool=()))
        assert len(set(heroes)) == 8
        assert set(heroes) <= dealable
        assert len({hero_by_id(hero_id).true_name for hero_id in heroes}) == 8
        seen.update(heroes)

    assert any(hero_id.startswith("jie_") for hero_id in seen), "默认局必须真能发出界版"


# ---------------------------------------------------------------------------
# 点将（票 19）：预指派一个座位 + 其余从**去掉它的池**里随机
# ---------------------------------------------------------------------------


def test_a_picked_hero_lands_on_its_seat_and_never_reaches_the_others():
    """点将 = 座位 0 指定；其余座位从**去掉该武将后的池**里随机——不得再抽到他/她。"""
    heroes = _heroes_of(_build(seed=13, player_count=5, hero_pool=POOL, pinned_hero="diaochan"))

    assert heroes[0] == "diaochan", "点将的武将必须落在座位 0"
    assert "diaochan" not in heroes[1:], "本局其它座位不得拿到我已点的武将"
    assert len(set(heroes)) == 5, "其余座位仍是无放回随机"
    assert set(heroes) <= set(POOL), "不得发出池外的武将"


def test_the_other_seats_are_dealt_from_the_pool_without_the_pick():
    """独立真源：其余座位 = 在 ``池 − 点将`` 上跑同一套无放回抽取（不引入新的随机源）。"""
    rest = tuple(hero for hero in POOL if hero != "simayi")
    expected = ("simayi",) + _expected_draw(rest, 4, seed=17)

    heroes = _heroes_of(_build(seed=17, player_count=5, hero_pool=POOL, pinned_hero="simayi"))

    assert heroes == expected


def test_the_pick_can_be_moved_off_the_first_seat():
    """预指派是"座位 × 武将"两件事：人类座位不是 0 时点将也得落在**他那张椅子**上。"""
    heroes = _heroes_of(
        _build(seed=13, player_count=5, hero_pool=POOL, pinned_hero="guanyu", pinned_seat=3)
    )

    assert heroes[3] == "guanyu"
    assert "guanyu" not in heroes[:3] + heroes[4:]


def test_the_same_seed_and_the_same_pick_deal_the_same_heroes():
    first = _heroes_of(_build(seed=17, player_count=5, hero_pool=POOL, pinned_hero="simayi"))
    second = _heroes_of(_build(seed=17, player_count=5, hero_pool=POOL, pinned_hero="simayi"))
    other = _heroes_of(_build(seed=17, player_count=5, hero_pool=POOL, pinned_hero="lvbu"))

    assert first == second, "同 seed + 同点将 ⇒ 同一份发将结果"
    assert first != other, "换一名点将 ⇒ 结果随之改变（不是常量）"


def test_a_pick_works_against_the_data_file_enabled_pool():
    """``hero_pool=()``（启用池）下点将同样成立。"""
    heroes = _heroes_of(_build(seed=23, player_count=4, hero_pool=(), pinned_hero="liubei"))

    assert heroes[0] == "liubei"
    assert "liubei" not in heroes[1:]


def test_an_unknown_pick_is_refused_instead_of_falling_back_to_random():
    with pytest.raises(ValueError) as caught:
        _build(seed=5, player_count=4, hero_pool=POOL, pinned_hero="nobody")

    assert "nobody" in str(caught.value), "未知 id 要 fail-closed，不得静默退回随机"


def test_a_pick_outside_the_pool_is_refused():
    """池里没有这名武将 ⇒ 报错（"自由选一名"只限池内）。"""
    pool = ("caocao", "guanyu", "diaochan", "simayi", "lvbu")
    with pytest.raises(ValueError) as caught:
        _build(seed=5, player_count=4, hero_pool=pool, pinned_hero="zhouyu")

    assert "zhouyu" in str(caught.value)


def test_a_pick_needs_a_pool_to_deal_the_other_seats():
    """无武将模式（``hero_pool=None``）下没有池可发其余座位 ⇒ 报错。"""
    with pytest.raises(ValueError):
        _build(seed=5, player_count=4, hero_pool=None, pinned_hero="caocao")


def test_a_pick_and_a_full_explicit_lineup_are_mutually_exclusive():
    """全显式与部分预指派是两种互斥语义，同时给 = 配置非法。"""
    with pytest.raises(ValueError):
        _build(
            seed=5,
            player_count=4,
            heroes=("caocao", "guanyu", "diaochan", "simayi"),
            pinned_hero="caocao",
        )


def test_a_pick_beyond_the_seat_range_is_refused():
    with pytest.raises(ValueError):
        _build(seed=5, player_count=4, hero_pool=POOL, pinned_hero="caocao", pinned_seat=4)


def test_no_pick_keeps_the_random_path_untouched():
    """开关关着（不点将）⇒ 与引入点将之前**逐字节一致**：仍是纯随机那一份。"""
    plain = _heroes_of(_build(seed=29, player_count=5, hero_pool=POOL))
    explicit_none = _heroes_of(_build(seed=29, player_count=5, hero_pool=POOL, pinned_hero=None))

    assert plain == explicit_none == _expected_draw(POOL, 5, seed=29)


# ---------------------------------------------------------------------------
# 体力上限：读武将数据；主公 +1 的既有初始化段不动
# ---------------------------------------------------------------------------


def test_hp_max_comes_from_the_hero_data():
    explicit = ("caocao", "guanyu", "diaochan", "simayi")
    state = _build(seed=3, player_count=4, heroes=explicit)

    assert [player.hp_max for player in state.players] == [
        HEROES.by_id(hero).hp_max + (1 if player.identity is Identity.LORD else 0)
        for player, hero in zip(state.players, explicit, strict=True)
    ]
    assert [player.hp for player in state.players] == [player.hp_max for player in state.players]


def test_the_lord_gets_plus_one_on_top_of_the_hero_hp_max():
    """主公 +1 落在既有初始化段（`03`（§3「武将数据模型」））；哪一座是主公由 ``identity`` 决定，不预设座位。"""
    explicit = ("caocao", "guanyu", "diaochan", "lvbu")
    state, _ = build_initial(
        seed=3,
        rule_config=RuleConfig(player_count=4),
        pack=PACK,
        heroes=explicit,
    )

    lord = next(player for player in state.players if player.identity is Identity.LORD)
    others = [player for player in state.players if player.identity is not Identity.LORD]

    assert lord.hp_max == HEROES.by_id(lord.hero).hp_max + 1, "主公在武将体力上限之上 +1"
    assert lord.hp == lord.hp_max
    assert [player.hp_max for player in others] == [
        HEROES.by_id(player.hero).hp_max for player in others
    ]


def test_no_heroes_falls_back_to_the_engine_constant():
    """无武将模式：体力上限回落到 ``INITIAL_HP``，主公 +1 的既有初始化段照旧生效。"""
    state, _ = build_initial(
        seed=3, rule_config=RuleConfig(player_count=4), pack=PACK, heroes=()
    )

    expected = {
        INITIAL_HP + (1 if player.identity is Identity.LORD else 0) for player in state.players
    }
    assert {player.hp_max for player in state.players} == expected
    assert {player.hero for player in state.players} == {None}
    assert {player.kingdom for player in state.players} == {None}


def test_a_two_seat_game_deals_two_heroes_without_identities_or_lord_skills():
    """2 人局走同一条路径；无身份 ⇒ 主公技整类不存在。

    本票尚未登记武将技能定义（票 12），故"非主公的护驾不产出"这条门控本身由票 01 的
    注入式测试钉住；这里补的是**本票新增的前提**：无身份局真的没有主公，
    于是门控对 2 人局同样成立。
    """
    state = _build(seed=13, player_count=2, hero_pool=("caocao", "simayi", "guanyu"))

    dealt = [hero for hero in _heroes_of(state) if hero is not None]

    assert len(dealt) == 2
    assert all(player.identity is None for player in state.players), "无身份局没有主公"
    assert not [
        instance
        for instance in resolve_instances(state)
        if instance.skill_id == "hero.caocao.hujia"
    ], "无主公 ⇒ 主公技实例数为 0（票 01 的门控自动成立）"


# ---------------------------------------------------------------------------
# 可见性：武将 id 与势力是公开信息
# ---------------------------------------------------------------------------


def test_another_players_hero_and_kingdom_are_visible():
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="caocao", kingdom=Kingdom.WEI),
            SeatSpec(
                hp=3,
                hp_max=3,
                hand=(0, 1),
                identity=Identity.REBEL,
                hero="diaochan",
                kingdom=Kingdom.QUN,
            ),
        ],
    )

    view = project(state, 0)
    other = view.players[1]

    assert other.hero == "diaochan"
    assert other.kingdom is Kingdom.QUN
    assert other.hand_count == 2, "手牌只给数量"
    assert other.identity is None, "别人的身份仍不可见（过滤逻辑一字不改）"
    assert view.self_hand == state.refs(state.player(0).hand)


def test_the_owner_sees_their_own_identity_and_the_view_has_no_extra_players_fields():
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(identity=Identity.LORD, hero="caocao", kingdom=Kingdom.WEI),
            SeatSpec(),
        ],
    )

    view = project(state, 0)

    assert view.players[0].identity is Identity.LORD
    assert "hero" in type(view.players[0]).model_fields
    assert "opponent_hand" not in type(view).model_fields


def test_undealt_hero_means_not_dealt_not_hidden():
    """``hero = None`` 专指"未发放武将"，与"暗置武将"不是一回事（票 02 §可见性 9）。"""
    never_dealt = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()])
    view = project(never_dealt, 0)

    assert [player.hero for player in view.players] == [None, None]
    assert [player.kingdom for player in view.players] == [None, None]


def test_the_new_visibility_fields_do_not_change_the_serialized_journal():
    """无武将模式下记录流逐字节不变：两条新字段**不进序列化**（票 02 §验收 5/6）。

    判据不重跑一局：直接投影一个人为局面，``model_dump(mode="json")`` 的键集必须与
    M2 的公开面**恰好相等**（既有基准磁带的形状由此被钉住）。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec(hand=(0, 1))])
    public = project(state, 0).players[1]
    dumped = public.model_dump(mode="json")

    assert "hero" not in dumped and "kingdom" not in dumped
    assert set(dumped) == {
        "seat",
        "hp",
        "hp_max",
        "hand_count",
        "alive",
        "equip",
        "judge",
        "identity",
    }, "新增的公开字段不得落进记录流的序列化形态"
    assert public.hero is None and public.kingdom is None, "字段本身仍在模型上可读"


def test_the_gender_field_is_filled_from_the_hero_data():
    """票 02 留的独立议题由票 12 收口：真实对局里性别由武将数据填值（不再是独立事项）。

    票 02 时这条断言说的是"只有人为局面能给性别"；票 12 把 ``gender=hero.gender`` 接进
    ``_initial_player``，故现在断言**数据驱动**：发到女武将的座位性别就是女。
    """
    explicit = ("diaochan", "zhouyu", "daqiao", "lvbu")
    state = _build(seed=3, player_count=4, heroes=explicit)

    assert [player.gender for player in state.players] == [
        HEROES.by_id(hero).gender for hero in explicit
    ]
    assert [player.gender for player in state.players] == [
        Gender.FEMALE,
        Gender.MALE,
        Gender.FEMALE,
        Gender.MALE,
    ]


# ---------------------------------------------------------------------------
# 武将牌真名屏蔽集合（票 05；票 02 §4.5 E1–E5）
# ---------------------------------------------------------------------------


def _two_seat_state(*heroes: str):
    """两人无身份局；``heroes`` 按座位序给（缺省 = 两座都不发武将）。"""
    lineup = heroes if heroes else (None, None)
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hero=hero) for hero in lineup],
        deck=deck_excluding(PACK),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )


def test_the_drawn_true_names_are_stored_in_draw_order_and_released_only_on_request():
    """E1 / E3：**抽走**那一半存进状态——抽走序、去重、引擎活动不自动清空。"""
    state = _two_seat_state()
    engine = Engine.from_state(state, seed=7)

    assert state.drawn_true_names == (), "GameState 的默认值 = 空元组（没有初始化点）"
    assert engine.note_drawn_true_name("刘备") is True
    assert engine.note_drawn_true_name("曹操") is True
    assert state.drawn_true_names == ("刘备", "曹操"), "顺序 = 抽走序（插入序、确定性）"
    assert engine.note_drawn_true_name("刘备") is False
    assert state.drawn_true_names == ("刘备", "曹操"), "同一真名不重复占位"
    assert "刘备" in blocked_true_names(state), "抽到的真名立刻进屏蔽集合"

    # 引擎真的跑一个回合也不清它：这个集合没有复位点（不是"本回合"作用域）。
    run_turns(engine, [RecordingPlayer(), RecordingPlayer()], turns=1)
    assert state.drawn_true_names == ("刘备", "曹操")
    assert "刘备" in blocked_true_names(state), "释放之前一直含"

    assert engine.release_drawn_true_name("刘备") is True
    assert state.drawn_true_names == ("曹操",)
    assert "刘备" not in blocked_true_names(state), "释放后立刻可抽"
    # 释放过的真名可以再次被抽到（重入 / 左慈重置那类流程的前提）。
    assert engine.note_drawn_true_name("刘备") is True
    assert state.drawn_true_names == ("曹操", "刘备")


def test_releasing_a_name_that_is_not_drawn_is_a_no_op_that_emits_nothing():
    """E3 的幂等面：不存在的名字返回 ``False``，状态与记录流一个字节都不动。"""
    state = _two_seat_state()
    engine = Engine.from_state(state, seed=7)
    before = engine.records

    assert engine.release_drawn_true_name("刘备") is False
    assert engine.release_drawn_true_name("刘备") is False, "重复释放仍是空操作"

    assert state.drawn_true_names == ()
    assert engine.records == before, "两个写入口都不进记录流、不发 delta"

    engine.note_drawn_true_name("刘备")
    engine.release_drawn_true_name("刘备")
    assert engine.records == before, "记录流在写入 / 释放前后逐条相同"


def test_the_blocked_true_names_are_the_drawn_half_plus_the_seated_half():
    """E2 / E5：在场那一半**派生**——发到座位的武将不进 ``drawn_true_names``。"""
    state = _build(seed=7, player_count=4, hero_pool=POOL)

    assert state.drawn_true_names == (), "在场武将不写进存储字段（没有初始化点）"
    assert blocked_true_names(state) == {
        hero_by_id(player.hero).true_name for player in state.players
    }

    Engine.from_state(state, seed=7).note_drawn_true_name("刘备")
    assert "刘备" in blocked_true_names(state), "抽走的一半与派生的一半并集"
    assert blocked_true_names(state) == {
        hero_by_id(player.hero).true_name for player in state.players
    } | {"刘备"}


def test_a_game_without_heroes_blocks_nobody():
    """E5：无武将模式 ⇒ 空集合（M2 基准因此逐字节不变）。"""
    state = _two_seat_state()

    assert state.drawn_true_names == ()
    assert blocked_true_names(state) == frozenset()


def test_the_blocked_true_name_of_a_seat_is_the_data_true_name_not_the_hero_id():
    """E2 与 §4.5「不新增实现」：真名经数据层取——同一真名的各版本共用一个屏蔽位。"""
    state = _two_seat_state("jie_guanyu", "diaochan")

    blocked = blocked_true_names(state)

    assert blocked == {"关羽", "貂蝉"}
    assert "jie_guanyu" not in blocked


def test_a_dead_hero_stays_blocked_until_the_death_settlement_closes_the_window():
    """E2 / 用户第四轮第 3 条：阵亡在**死亡结算收尾**才解除，不在死亡入口就解除。"""
    state = _two_seat_state("guanyu", "diaochan")
    engine = Engine.from_state(state, seed=7)
    dying = state.player(1)
    assert "貂蝉" in blocked_true_names(state)

    declare_death(engine, 1)
    assert dying.alive is False
    # 走进死亡结算的「阵亡时」窗口（步数上限只为防死循环：窗口没开 = 用例前提失效）。
    for _ in range(32):
        if dying.death_time_skills_active:
            break
        engine._step()
    else:
        pytest.fail("死亡结算没有打开技能窗口，本用例的前提不成立")
    assert "貂蝉" in blocked_true_names(state), "死亡入口与结算窗口内仍占着武将牌"

    while not engine.finished:
        engine._step()
    assert dying.death_time_skills_active is False
    assert "貂蝉" not in blocked_true_names(state), "死亡结算收尾后才解除"


# ---------------------------------------------------------------------------
# 跨 PYTHONHASHSEED 的确定性（挂到 tests/test_determinism.py 的口径）
# ---------------------------------------------------------------------------


_PROBE = textwrap.dedent(
    """
    import json
    import sys

    from sgs.data import RuleConfig, load_content_pack, load_heroes
    from sgs.engine import build_initial

    seed = int(sys.argv[1])
    pool = tuple(hero.id for hero in load_heroes().heroes[:8])
    state, _ = build_initial(
        seed=seed,
        rule_config=RuleConfig(player_count=5),
        pack=load_content_pack(deck_profile="standard_108"),
        hero_pool=pool,
    )
    assignment = [
        {
            "seat": player.seat,
            "hero": player.hero,
            "kingdom": player.kingdom.value if player.kingdom else None,
            "hp_max": player.hp_max,
        }
        for player in state.players
    ]
    sys.stdout.write(
        json.dumps(assignment, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )
    """
)


def _probe_assignment(hash_seed: str) -> bytes:
    env = dict(os.environ, PYTHONHASHSEED=hash_seed)
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, "17"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.encode("utf-8")


def test_the_hero_assignment_is_byte_identical_across_python_hash_seeds():
    first = _probe_assignment("0")
    second = _probe_assignment("1")

    assert first, "探针必须产出一份非空的分配"
    assert first == second, "同种子的武将分配在两个 PYTHONHASHSEED 下不是逐字节一致"

"""展示契约（U1-04）：把引擎 / 投影事实翻成**界面字段**的纯函数。

纪律（`04` §4 / D10）：

- 这里只做**表现层派生**，不读 DOM、不读录像、不裁决规则；输入是已经过滤好的
  :class:`~sgs.state.CardRef` / :class:`~sgs.state.PlayerPublic` / :class:`~sgs.state.Query`。
- 卡面的 ``display_name`` / ``attribute`` / ``kind`` / ``source_cards`` / ``description``
  与提示条的 ``text`` / ``default_action`` / ``default_label`` 都从这里出；前端不再另抄
  一份 "火杀 / 雷杀叫杀" 的映射（读取口 = ``static/core.js: cardName``）。
- 身份标签（``主公 / 忠臣 / 反贼 / 内奸``，PvE 的 ``友 / 敌``，斗地主变体的 ``民 / 主``）也在这里
  **唯一**映射一次（:func:`identity_label`）；投影里的 ``PlayerPublic.identity`` 仍是过滤后的
  枚举值（不可见时 ``None``）。
- 武将块的**名称 / 势力**（U1-02）：``hero_name`` 从武将表翻一次（引擎只给 id），
  ``kingdom`` / ``kingdom_label`` 取公开的 ``PlayerPublic.kingdom`` 再映射成中文；两者都
  不进记录流，只在网页载荷里出现。
- **花色标签**（U2-08 / D10）：``SUIT_LABELS`` 是中文名 + 符号 + 红黑的**唯一**映射表，
  ``option_labels`` 把它派生成询问载荷（只对全是花色的选项闭集）。前端的花色按钮只读
  这份下发值，不再抄第二份中文表；颜色仍读引擎的 :func:`sgs.data.color_of_suit`。
- **描述全文**（U1-04b）住在 :mod:`sgs_web.descriptions`（内容文件
  ``descriptions.json``），这里只按牌名 id 查一次并并入 ``description``；文案本身
  不抄进本模块，更不进引擎 / 记录流。
- **消费节奏**：``display_name`` / ``attribute`` / ``kind`` / ``source_cards`` /
  ``description`` 由 U1-02 / U1-07 的卡面读取（U1-07 读虚拟 / 转化牌的角标、颜色与
  来源牌悬停）；``prompt_display`` 归 U1-03（提示条）。本模块先把契约发出去，
  不在前端提前造表现。
- **处理区显示产物**（U1-07）：``decorate_snapshot(virtual_cards=...)`` 把正在结算的
  虚拟 / 转化牌并入 ``processing`` —— 转化牌的来源实体牌被替换成产物，纯虚拟牌在它
  结算期间直接出现；引擎的 ``state.processing`` 与记录流都不动（历史照旧进事件流）。

**不塞进** :mod:`sgs_web.projection`：投影负责"哪些事实可见"，本模块负责"可见事实怎么显示"。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any

from sgs.data import (
    IDENTITY_LABELS,
    GlobalSkill,
    GlobalSkillSide,
    Hero,
    HeroTable,
    Identity,
    PveConfig,
    Suit,
    color_of_suit,
    hero_by_id,
    hero_skill_name,
    hero_skill_names,
)
from sgs.effects import DistanceBonus
from sgs.skills import CATALOG
from sgs.state import CardRef, EndPhase, HeroCardRef, Pass, PlayerPublic, Query, SelectCards

from .descriptions import DESCRIPTIONS_PATH, card_description, skill_description
from .timeout import fallback_action

__all__ = [
    "CARD_ATTRIBUTES",
    "CARD_KINDS",
    "DOUDIZHU_IDENTITY_LABELS",
    "KINGDOM_LABELS",
    "NON_HERO_SKILL_NAMES",
    "RANK_TEXT",
    "SUIT_LABELS",
    "card_display",
    "card_lookup_from_query",
    "card_payload",
    "catalog_skill_name",
    "decorate_pending",
    "decorate_snapshot",
    "global_skill_desc",
    "hero_card_display",
    "hero_in_tables",
    "hidden_guohuo_payload",
    "identity_label",
    "non_hero_skill_name",
    "option_details",
    "pve_seat_display",
    "prompt_display",
    "script_skill_names",
    "seat_display",
    "suit_labels",
    "timeout_notice",
]

CARD_KINDS: tuple[str, ...] = ("normal", "virtual", "transformed")
"""牌面的三种展示种类（稳定报文值；读取口落在 U1-02 / U1-07 的卡面）。"""

CARD_ATTRIBUTES: tuple[str, ...] = ("普通", "火焰", "雷电")
"""牌面的属性（中文展示值；U1-02 的卡面据此分色）。"""

KINGDOM_LABELS: dict[str, str] = {
    "wei": "魏",
    "shu": "蜀",
    "wu": "吴",
    "qun": "群",
    "shen": "神",
    # mo-caozhi 票 01 / FW01：魔势力（用户裁定 F6；紫色 `#783FA4` 在 `static/style.css`）。
    "mo": "魔",
}
"""势力枚举值 → 中文展示值（`GLOSSARY.md`「势力」：中文只出现在渲染层）。"""

DOUDIZHU_IDENTITY_LABELS: Mapping[Identity, str] = MappingProxyType(
    {Identity.ALLY: "民", Identity.ENEMY: "主"}
)
"""斗地主变体（doudizhu 票 10 / spec §2.6 / Q11）的身份**显示**映射：农民（友）→「民」、
地主（敌）→「主」。

身份**值域**与记录流不变（`identity_deal` 照发 ``ally`` / ``enemy``）：这只是
:func:`identity_label` 在 ``variant == "doudizhu"`` 这一档的中文映射。前端回放页没有
构建步骤，`static/replay.js:DOUDIZHU_IDENTITY_LABELS` 是它的显示副本，
`tests/test_web_static.py` 把两者逐字比对防漂移。
"""

_SUIT_TEXT: dict[Suit, tuple[str, str]] = {
    Suit.HEART: ("红桃", "♥"),
    Suit.DIAMOND: ("方块", "♦"),
    Suit.SPADE: ("黑桃", "♠"),
    Suit.CLUB: ("梅花", "♣"),
}
"""花色的中文名 + 符号（U2-08 / D10）：**唯一**的映射表，颜色不在这里抄。"""


def _suit_label(suit: Suit) -> dict[str, str]:
    """一类花色的展示字段；颜色读引擎的 :func:`sgs.data.color_of_suit`（同一份真源）。"""
    name, symbol = _SUIT_TEXT[suit]
    color = color_of_suit(suit)
    if color is None:  # pragma: no cover - Suit 是闭集，本条只为全函数性保留
        raise ValueError(f"花色 {suit!r} 没有颜色")
    return {"name": name, "symbol": symbol, "color": color.value}


SUIT_LABELS: dict[str, dict[str, str]] = {
    suit.value: _suit_label(suit) for suit in Suit
}
"""四类花色的展示契约（U2-08 / D10）：``{花色值: {name, symbol, color}}``。

颜色（``red`` / ``black``）与卡面的 ``CardRef.color`` 同一套字符串；中文名与符号只
在这里写一次，前端的花色按钮**只读**这份下发值，不另抄第二份表。
"""

RANK_TEXT: dict[int, str] = {
    1: "A",
    2: "2",
    3: "3",
    4: "4",
    5: "5",
    6: "6",
    7: "7",
    8: "8",
    9: "9",
    10: "10",
    11: "J",
    12: "Q",
    13: "K",
}
"""点数（1–13）→ 牌面文字（qunying 票 05 的加法；首个消费者 =「舌剑」的座位标签）。

规则 §12.2 L1325：A = 1、2–10 按牌面数字、J = 11、Q = 12、K = 13。前端卡面另有一份
同样的表（``card-view.js:RANK_LABELS``，画卡面角标用）；本表是**服务端文字**那一份
（座位标签 / 文案要在这里拼成整句，不把卡面渲染搬过来）。两表都只是"牌面文字"，值与规则同源。
"""


def suit_labels(options: Any) -> dict[str, dict[str, str]] | None:
    """一**组选项值**若全是花色，返回它们的展示标签；否则 ``None``（fail-closed）。

    这是询问载荷 ``option_labels`` 的唯一派生点（票 08）：花色是第一个会被复用的枚举
    模板，将来【杀】的类型 / 锦囊牌名同样从这里出标签。选项闭集里只要有一个不是已知
    花色就整组不翻（不给出半份标签让前端去补），非 ``SELECT_OPTION``（没有
    ``options``）也返回 ``None``。返回值是副本，调用方改它不会污染 :data:`SUIT_LABELS`。
    """
    if not options:
        return None
    labels: dict[str, dict[str, str]] = {}
    for option in options:
        label = SUIT_LABELS.get(option) if isinstance(option, str) else None
        if label is None:
            return None
        labels[option] = dict(label)
    return labels


_SLASH_TYPES = frozenset({"slash", "fire_slash", "thunder_slash"})
"""都显示成「杀」的牌名 id：普通杀 / 火杀 / 雷杀。"""

_FIRE_TYPES = frozenset({"fire_slash", "fire_attack"})
"""**火焰伤害**的牌名 id：火杀（军争）与火攻（锦囊）。

这是**展示事实**（这张牌造成的伤害是火焰），不是规则分支：引擎的属性仍由
``CardBehavior`` / ``ops`` 声明，展示层只把同一事实翻成界面用的 ``attribute``。
``narrative._damage_class`` 读的就是渠道牌的这份 ``attribute``——火攻的伤害帧
渠道牌是【火攻】本体、传导伤害帧沿用源伤害的渠道牌（M5-03 裁定），两条因此都取得到色。
"""

_THUNDER_TYPES = frozenset({"thunder_slash", "lightning"})
"""**雷电伤害**的牌名 id：雷杀（军争）与闪电（标准包延时锦囊）。

与 :data:`_FIRE_TYPES` 同一姿态：只翻展示事实。既有的【闪电】伤害（3 点雷电）
由此从"普通白"回到雷电色，不回归。
"""


def card_display(
    card: CardRef, *, lookup: Mapping[int, CardRef] | None = None
) -> dict[str, Any]:
    """一张牌的展示字段：``display_name`` / ``attribute`` / ``kind`` / ``source_cards`` /
    ``description``。

    ``display_name``：普通杀、火杀、雷杀**都**是「杀」；其余牌用内容包给的牌名。
    ``attribute``：普通 / 火焰 / 雷电（中文展示值）。
    ``kind``：``normal``（实体牌）/ ``virtual``（无实体来源的虚拟牌）/
    ``transformed``（带 ``virtual_sources`` 的转化牌）。
    ``source_cards``：转化牌的来源实体牌（完整牌面 + 展示字段）；纯虚拟牌为空列表。
    ``description``：按 ``card.type`` 查 :mod:`sgs_web.descriptions` 的全文；缺条目时是
    显式的「暂无描述」，不返回空串。
    没有 ``lookup``（409 里附带的裸询问拿不到引擎）时只给空来源，**不猜**。
    """
    if card.is_virtual:
        kind = "transformed" if card.virtual_sources else "virtual"
    else:
        kind = "normal"
    if card.type in _FIRE_TYPES:
        attribute = "火焰"
    elif card.type in _THUNDER_TYPES:
        attribute = "雷电"
    else:
        attribute = "普通"
    sources: list[dict[str, Any]] = []
    if kind == "transformed" and lookup is not None:
        for source_id in card.virtual_sources:
            source = lookup.get(int(source_id))
            if source is not None:
                sources.append(card_payload(source, lookup=lookup))
    return {
        "display_name": "杀" if card.type in _SLASH_TYPES else card.name,
        "attribute": attribute,
        "kind": kind,
        "source_cards": sources,
        "description": card_description(card.type),
    }


def card_payload(
    card: CardRef, *, lookup: Mapping[int, CardRef] | None = None
) -> dict[str, Any]:
    """一张牌的完整卡面事实 + 展示字段（转化牌来源 / 处理区产物共用）。

    产物自己也要带 ``source_cards``（悬停要看全部来源），故 ``lookup`` 必须继续传下去；
    来源恒为实体牌，递归只走一层。
    """
    payload = card.model_dump(mode="json")
    payload.update(card_display(card, lookup=lookup))
    return payload


def hidden_guohuo_payload(
    card_id: int, declared_type: str, *, lookup: Mapping[int, CardRef] | None
) -> dict[str, Any]:
    """**未验明**的扣置牌要画的牌面：只给"声明的牌名"，花色 / 点数一概不给。

    【蛊惑】的扣置牌在验明之前是哪一张还不是公开事实（详见
    :func:`sgs_web.projection.concealed_guohuo_cards`）。这里把它画成一张"**待验明**"的
    虚拟牌：

    - 牌名 / 属性 / 描述都取**声明的那张牌**——声明本身是公开事实（`card_display` 也只按
      ``type`` 算这三样），与真牌同一条展示契约；
    - ``suit`` / ``rank`` / ``color`` **置空**：来源牌的花色会泄露真假（♥ 判据决定这张牌
      作不作废），故连花色也不给；
    - ``concealed=True`` 是**只读标记**，前端据此不画花色点数角标（缺字段时本来就画不出），
      并知道这是一张还没验明的牌。
    """
    name = declared_type
    for card in (lookup or {}).values():
        if card.type == declared_type:
            name = card.name
            break
    shown = CardRef(card_id=-abs(card_id) - 1, type=declared_type, name=name)
    payload = shown.model_dump(mode="json")
    payload.update(card_display(shown, lookup=lookup))
    payload["card_id"] = card_id
    payload["concealed"] = True
    return payload


def _processing_display(
    cards: Any,
    *,
    lookup: Mapping[int, CardRef] | None,
    virtual_cards: tuple[CardRef, ...] | list[CardRef],
    concealed: Mapping[int, str] | None = None,
    concealed_processing: Iterable[int] = (),
) -> list[Any]:
    """处理区要画的牌：**正在结算的虚拟 / 转化牌**顶掉它们的来源实体牌。

    ``cards`` 是 ``PlayerView.processing`` 的序列化形态（引擎只把**实体牌**放进区域）；
    转化牌的来源牌正在处理区时，界面要画的是产物（U1-07 / spec §2.5），故按
    ``virtual_sources`` 把来源整组换成那张虚拟牌。纯虚拟牌没有来源、从不进区域，
    在它结算期间直接追加进处理区。同一个来源组只换一次；来源不齐（已有一张离场）
    就不换，避免把半组来源错画成产物。

    ``concealed``（UI1/UI2 + 用户 2026-11-02 口径）：未验明的【蛊惑】扣置牌**对谁都**
    画成"声明的牌名"（:func:`hidden_guohuo_payload`）——**扣置者自己也算"谁"**。
    舞台只回答"这张牌现在**对场上公开的是什么**"，答案在验明那一刻变一次，与查看者无关。
    扣置者本来就认识那张牌，画两套只会让同一张牌在舞台与事件流里各说一套。

    ``concealed_processing``（ai-view 票 12）：处理区里**牌面不公开**的牌 id
    （``PlayerView.processing_concealed`` / 引擎按移动形状维护）。它们**整张不画**——
    没有可公开的牌名（与蛊惑的"声明牌名"不同），牌面 / 花色 / 点数一个都不给；
    张数与牌背由记录流的扣置移动（``cards=[]`` + ``card_count``）表达。蛊惑的声明牌名
    优先于这一档（先判 ``concealed``）：那张牌虽然也不公开，但"声明成什么"是公开事实。
    """
    if not isinstance(cards, list):
        return cards
    by_id = {
        int(card["card_id"]): index
        for index, card in enumerate(cards)
        if isinstance(card, dict) and "card_id" in card
    }
    replacements: dict[int, dict[str, Any]] = {}
    covered: set[int] = set()
    extras: list[dict[str, Any]] = []
    for virtual in virtual_cards:
        sources = tuple(int(source) for source in virtual.virtual_sources)
        if not sources:
            extras.append(card_payload(virtual, lookup=lookup))
            continue
        if not all(source in by_id for source in sources) or any(
            source in covered for source in sources
        ):
            continue
        replacements[min(by_id[source] for source in sources)] = card_payload(
            virtual, lookup=lookup
        )
        covered.update(sources)
    hidden_faces = {int(card_id) for card_id in concealed_processing}
    out: list[Any] = []
    for index, card in enumerate(cards):
        hidden = None
        card_id = int(card.get("card_id", 0)) if isinstance(card, dict) else 0
        if isinstance(card, dict) and concealed:
            declared = concealed.get(card_id)
            if declared is not None:
                hidden = hidden_guohuo_payload(card_id, declared, lookup=lookup)
        if hidden is not None:
            out.append(hidden)
            continue
        if card_id in hidden_faces:
            # 票 12：扣置进处理区的牌——舞台上连牌面都不画（不造占位假牌）。
            continue
        replacement = replacements.get(index)
        if replacement is not None:
            out.append(replacement)
        if isinstance(card, dict) and int(card.get("card_id", 0)) in covered:
            continue
        out.append(_extend_card_dict(card, lookup=lookup))
    out.extend(extras)
    return out


def identity_label(identity: Identity | None, pve: PveConfig | None = None) -> str | None:
    """身份 → 中文标签的**唯一**翻译点（身份局四值 / PvE 友 敌 / 斗地主变体 民 主）。

    ``pve.variant == "doudizhu"`` 时 ``ALLY → "民"``、``ENEMY → "主"``（spec §2.6 / Q11：
    农民 = 友、地主 = 敌，界面显示 民 / 主）；其余模式（普通 PvE 的 友 / 敌、身份局的
    主公 / 忠臣 / 反贼 / 内奸）照 :data:`sgs.data.IDENTITY_LABELS`。``pve is None``（身份局
    或没有 PvE 配置的合成调用点）拿到的就是旧答案。

    **三处都走这一份**：座位徽标（:func:`seat_display` 的 ``identity_label``）、PvE 阵营
    显示（:func:`pve_seat_display` 的 ``side_label``）、终局重算（`sgs_web.projection` 在
    ``engine.finished`` 之后覆盖 ``identity_label`` 的那一段）——分抄一份就会在终局 / 回放
    闪回 友 / 敌。
    """
    if identity is None:
        return None
    if pve is not None and pve.variant == "doudizhu":
        label = DOUDIZHU_IDENTITY_LABELS.get(identity)
        if label is not None:
            return label
    return IDENTITY_LABELS.get(identity)


def pve_seat_display(
    player: PlayerPublic, pve: PveConfig | None = None
) -> dict[str, Any]:
    """**剧本战斗（PvE）**的座位显示字段（M7 票 23）：友 / 敌 + 模板名 + 副本全局技能标签。

    三处显示全部由**数据**决定（没有 ``pve`` / 座位表为空 / 座位越界 ⇒ 空值），不在这里
    写"是不是剧本局"的模式分支——同一份派生对身份局照样跑，只是拿不到东西：

    - ``side`` / ``side_label``：PvE 开局身份即公开（票 01 §3），所以座位卡可以直接写
      「友」/「敌」（斗地主变体按 :func:`identity_label` 的同一映射写「民」/「主」，票 10）；
      身份局四值落在这两格之外 ⇒ ``None``（座位卡仍走 ``identity_label``）。
    - ``template_name``：**合成武将**（``PveSeat.hero is None``）的名字只有 ``PveSeat.name``
      （模板名，票 10）。它不进 ``hero_name``——"这张座位上没有武将牌"是引擎事实；界面读
      不到 ``hero_name`` 时按这个键兜底（`static/seat-view.js: heroNameOf`）。
    - ``global_skill``：副本全局技能标签 = **来源**（``GLOBAL``：剧本层对指定侧的三档属性
      缩放，票 03 §3）+ ``side``（对谁生效）+ **三档物化数值**（``hp_max`` / ``draw`` /
      ``slash``）。数值原样读 ``PveSeat`` 的三个常驻加成分量（``sgs.skills.``
      ``seat_persistent_bonus`` 的同一批字段），三档全 0 的座位**不挂标签**（没有效果可写）。
      技能**显示名**不在 header 里（票 17 的编译只把区间物化成数值，不保留引用 id）⇒
      标签给来源类别，不编技能名。

    本票的面只加显示：不发 delta、不改任何选择面、不进记录流（票面「零新增 view」）。
    """
    identity = player.identity
    side = identity.value if identity in (Identity.ALLY, Identity.ENEMY) else None
    side_label = identity_label(identity, pve) if side is not None else None
    spec = None
    if pve is not None and 0 <= player.seat < len(pve.seats):
        spec = pve.seats[player.seat]
    template_name = (
        spec.name if spec is not None and spec.hero is None and spec.name else None
    )
    global_skill = None
    if spec is not None:
        scale = {
            "hp_max": spec.hp_max_bonus,
            "draw": spec.draw_bonus,
            "slash": spec.slash_damage_bonus,
        }
        if any(scale.values()):
            global_skill = {
                "source": "global",
                "source_label": "副本全局技能",
                "side": side,
                "side_label": side_label,
                "scale": scale,
            }
    return {
        "side": side,
        "side_label": side_label,
        "template_name": template_name,
        "global_skill": global_skill,
    }


def seat_display(
    player: PlayerPublic,
    *,
    heroes: HeroTable | Sequence[HeroTable] | None = None,
    players: Sequence[PlayerPublic] | None = None,
    distance_bonus: DistanceBonus | None = None,
    pve: PveConfig | None = None,
) -> dict[str, Any]:
    """座位卡的展示字段：横置 / 酒 / **护甲** / **全局距离增减** + 身份标签 + 武将名称 / 势力。

    ``chained`` / ``wine_active`` / ``armor`` 来自投影（U1-04 起是 ``PlayerPublic`` 字段；
    ``armor`` 是 W7 的第二条体力轴，投影里 ``exclude`` ⇒ 只从这里补进网页载荷）；
    网页载荷里的身份标签由这里统一给出，前端可优先读它；旧的 ``identityLabel`` 仅作
    回放 / 合成载荷兜底。

    ``distance_bonus``（yijiang-2014-round2 票 26）：**投影现算**的双向距离增减
    （:class:`sgs.effects.DistanceBonus`：``attack`` ≤ 0 归攻马槽、``defense`` ≥ 0 归防马槽，
    两侧不互相抵消），不是 ``PlayerPublic`` 字段——与 ``armor`` 同姿态只补进网页载荷；
    缺省 / 两个 0 = 前端两个坐骑槽都不加读数（DOM 与引入前同形）。

    ``hero_name`` / ``kingdom`` / ``kingdom_label``（U1-02）：引擎只给武将 id
    （``PlayerPublic.hero``）与势力枚举；``heroes`` 是武将表——**可以是多张**（M6 票 19：
    标准表 + 界版包），引擎配将的默认池是两者的并集，只查一张表会让界将退回引擎 id。
    缺表 / 未发放武将时给 ``None``（界面退回「（无武将）」）。
    """
    hero = hero_in_tables(heroes, player.hero)
    kingdom = player.kingdom.value if player.kingdom is not None else None
    bonus = distance_bonus if distance_bonus is not None else DistanceBonus()
    return {
        "chained": bool(player.chained),
        "flipped": bool(player.flipped),
        "wine_active": bool(player.wine_active),
        # W7 的第二条体力轴：座位卡在血条右侧画护甲段（0 = 一段都不画，DOM 与旧版逐字节同形）。
        "armor": int(player.armor),
        # 票 26：坐骑区的双向距离增减读数（两侧各为 0 时前端不画节点）。
        "distance_bonus": {
            "attack": int(bonus.attack),
            "defense": int(bonus.defense),
        },
        "identity_label": identity_label(player.identity, pve),
        "hero_name": hero.name if hero is not None else None,
        "kingdom": kingdom,
        "kingdom_label": KINGDOM_LABELS.get(kingdom) if kingdom is not None else None,
        "markers": [
            _marker_payload(marker, players=players, heroes=heroes)
            for marker in tuple(player.markers)
            if _marker_drawn_as_chip(marker)
        ],
        # M7 票 23：剧本战斗的三处显示（友 / 敌、模板名、副本全局技能标签）。身份局 /
        # 不带座位表的老 PvE 局拿到四个空值——数据决定显示，不在这里判模式。
        **pve_seat_display(player, pve),
    }


def _marker_drawn_as_chip(marker: Any) -> bool:
    """这枚标记要不要在座位上画**标记 chip**（zhujun 票 02 §2.5 的通用过滤规则）。

    判据只有一条、且**不认技能名**：**效果定义自己声明了座位标签（``SkillDef.badge``）**的
    标记由标签面显示（``players[].hero_tags``，见 ``projection.BADGE_PROVIDERS``），不再
    画标记 chip —— 否则「整肃-擂进」会在同一个座位上出现两次（一次 tag、一次 marker）。

    营 / 创 / 梦魇一类既有标记的效果定义**没有** ``badge`` ⇒ 照旧画 chip，载荷一个字不变。
    ``CATALOG`` 里查不到这条效果定义也照旧画（fail-open：宁可多一个 chip，也不要静默吞掉
    一枚没人声明的标记）。
    """
    from sgs.skills import CATALOG

    effect = getattr(marker, "effect", None)
    if not effect:
        return True
    definition = CATALOG.get(effect)
    return definition is None or definition.badge is None


def _marker_payload(
    marker: Any,
    *,
    players: Sequence[PlayerPublic] | None,
    heroes: HeroTable | Sequence[HeroTable] | None,
) -> dict[str, Any]:
    """一条标记的**展示项**（票 06；用户 Q6）。

    文本 = 名称 + 数量（前端画 `名称×数量`）；悬停 = 来源（座位 + 武将 + 技能名）+
    效果说明（有才加）。来源座位可能不是当前座位，``players`` 是同一份投影的座位列表；
    技能名从武将表按**解析后的**全限定 id 反查 ``HeroSkill.name``（票 07：条目可能带显式
    ``skill_id``，``marker.source_skill_id`` 是**实例** id，别拿末段去撞 ``HeroSkill.id``），
    找不到退回短 id。
    """
    source_hero_id = None
    if players is not None and 0 <= marker.source_seat < len(players):
        source_hero_id = players[marker.source_seat].hero
    hero = hero_in_tables(heroes, source_hero_id)
    hero_name = hero.name if hero is not None else (source_hero_id or "无武将")
    skill_name = (
        hero_skill_name(hero, marker.source_skill_id)
        if hero is not None
        else marker.source_skill_id.rsplit(".", 1)[-1]
    )
    source_label = f"座位 {marker.source_seat + 1} {hero_name}·{skill_name}"
    return {
        "name": marker.name,
        "count": marker.count,
        "max_count": marker.max_count,
        "source_seat": marker.source_seat,
        "source_skill_id": marker.source_skill_id,
        "source_label": source_label,
        "description": marker.description,
    }


def hero_in_tables(
    heroes: HeroTable | Sequence[HeroTable] | None, hero_id: str | None
) -> Hero | None:
    """按武将 id 在**一张或多张**武将表里取武将；取不到返回 ``None``（不编名字）。

    单一读取面（M6 票 19）：默认池是标准 + 界版的并集，故"id → 武将"的解析必须能跨表。
    接受单张表（既有调用方 / 测试）或表的序列；``None`` / 未发放武将一律 ``None``。
    """
    if heroes is None or not hero_id:
        return None
    tables = (heroes,) if isinstance(heroes, HeroTable) else tuple(heroes)
    for table in tables:
        hero = table.by_id(hero_id)
        if hero is not None:
            return hero
    return None


# ---------------------------------------------------------------------------
# 非武将技能的**显示名**（M8 票 07；spec §10「显示名真源」）
# ---------------------------------------------------------------------------
#
# 遗物（6 条）与模式技能（斗地主 飞扬 / 跋扈，doudizhu 票 08）今天只有一句 ``requirement``
# 牌面文案，没有名字；副本全局技能的名字则是剧本库实体自己的 ``GlobalSkill.name``。这份
# 短名表住**内容文件** ``descriptions.json`` 的 ``skill_names`` 段（与 ``skills`` 段同一个
# 文件），**不写进价值表**：价值表只管价格与启用，写进去就是第二份真相（spec §10）。
# ``skills`` 段仍是描述全文（``desc``），``skill_names`` 只放给人看的短名——两段各司其职，
# 互不覆盖。
#
# **加载纪律**：``descriptions.json`` 的加载器住 :mod:`sgs_web.descriptions`（``skills`` /
# ``cards`` 两张表）。``skill_names`` 是**新增的第三张表**，本模块是它唯一的读取方，故这一
# 小段严格校验写在这里；``descriptions.py`` 下次改动时把它并进那个加载器（两处读同一个文件、
# 各自校验自己那张表，内容仍只有一份）。


def _load_skill_names() -> Mapping[str, str]:
    """读 ``descriptions.json`` 的 ``skill_names`` 段（``{技能 id: 短名}``），加载期严格校验。"""
    try:
        document = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:  # pragma: no cover - 文件由本仓提供
        raise ValueError(f"读不到非武将技能显示名表：{DESCRIPTIONS_PATH}") from error
    table = document.get("skill_names")
    if not isinstance(table, dict) or not table:
        raise ValueError(
            f"{DESCRIPTIONS_PATH.name} 缺 skill_names 表（或它不是非空对象）"
        )
    names: dict[str, str] = {}
    for skill_id, name in table.items():
        if not isinstance(skill_id, str) or not skill_id:
            raise ValueError(f"{DESCRIPTIONS_PATH.name}:skill_names 的键必须是非空字符串：{skill_id!r}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"{DESCRIPTIONS_PATH.name}:skill_names.{skill_id} 的显示名必须是非空字符串"
            )
        names[skill_id] = name
    return MappingProxyType(names)


NON_HERO_SKILL_NAMES: Mapping[str, str] = _load_skill_names()
"""非武将技能的**显示短名**表（6 条遗物 → 主题名，M8 票 07；模式技能 → 飞扬 / 跋扈，doudizhu 票 08）。

表**由 ``descriptions.json:skill_names`` 派生**（:func:`_load_skill_names` 只读那一段，这里不
另编名字）。它覆盖遗物与 ``CarrierKind.MODE`` 的模式技能（``mode.doudizhu.*``）：**副本全局技能**
的名字不住这里——那是剧本库实体自己的 ``GlobalSkill.name``（作者内容），由
:func:`script_skill_names` 并进来。前端 / 端点的读取口是那个函数，不是本表。
"""


def non_hero_skill_name(skill_id: str | None) -> str | None:
    """非武将技能的显示短名；表里没有 ⇒ ``None``（调用方自己退回 :func:`catalog_skill_name`）。

    带合成键的 id（``relic.extra_start_hand:drawn``）只看冒号前那一段——与
    :func:`~sgs_web.projection._skill_display_name` 同一个读法。
    """
    if not isinstance(skill_id, str) or not skill_id:
        return None
    return NON_HERO_SKILL_NAMES.get(skill_id.split(":", 1)[0])


def script_skill_names(global_skills: Iterable[GlobalSkill] = ()) -> dict[str, str]:
    """**技能目录端点**要下发的非武将技能显示名表：6 条遗物 + 模式技能 + 每一条副本全局技能。

    ``{id: 显示名}``。全局技能的名字原样读 ``GlobalSkill.name``（作者内容、唯一真源），
    本函数不编名字、不按 id 造短名；遗物 / 模式技能名来自 :data:`NON_HERO_SKILL_NAMES`。
    **不读价值表**（价格与启用是另一份真源）。两个来源都没有"启用 / 禁用"概念，故这里也不筛。
    """
    names = dict(NON_HERO_SKILL_NAMES)
    for skill in global_skills:
        names[str(skill.id)] = skill.name
    return names


def catalog_skill_name(skill_id: str) -> str | None:
    """技能 id → ``CATALOG`` 那条定义上的**显示文本**（名称的统一兜底；未知 id ⇒ ``None``）。

    M7 票 34：武将表 / 装备牌名 / 合成定义都查不到的 id——遗物 ``relic.*``、NPC ``npc.*``，
    以及**将来任何新来源**——一律走这一条。判据只是 "id 在 ``CATALOG`` 里"，**不认前缀**
    （前缀是命名约定，不是唯一真源）。

    ``SkillDef`` 的形状是冻结的（本票不许加字段 ⇒ 它没有独立的 ``name``），它上面唯一的
    人话字段是 :attr:`~sgs.skills.catalog.SkillDef.requirement`（与技能定义同处写的牌面
    文案）；遗物 / NPC 技能的中文显示名就从这里取，**不另抄一份映射表**（抄了会随文案漂移）。
    查不到定义、或定义没有文案 ⇒ ``None``：调用方退回 id 原文，既有 fail-soft 不变。

    合成键（``relic.extra_start_hand:drawn``）的冒号分段由调用方先剥好——本函数只认完整 id。
    """
    definition = CATALOG.get(skill_id)
    if definition is None:
        return None
    return definition.requirement or None


_GLOBAL_SKILL_SIDES: Mapping[GlobalSkillSide, str] = MappingProxyType(
    {
        GlobalSkillSide.ALLY: "友方全体",
        GlobalSkillSide.ENEMY: "敌方全体",
        GlobalSkillSide.ALL: "双方",
    }
)
"""副本全局技能「对谁生效」的中文说法（票 28 的说明文案里只此一份）。"""

_GLOBAL_SKILL_SCALE_FIELDS: tuple[tuple[str, str], ...] = (
    ("hp", "体力"),
    ("draw", "摸牌"),
    ("slash", "杀"),
)
"""``Scale`` 的三档字段 → 说明里的中文名；次序 = ``Scale.model_fields``（票面 hp→draw→slash）。"""


def _global_skill_signed(value: int) -> str:
    """带符号的增量：正数写 ``+N``，负数写 ``−N``（U+2212，与仓里既有文案一致）。"""
    return f"+{value}" if value >= 0 else f"−{abs(value)}"


def _global_skill_span_text(span: tuple[int, int]) -> str:
    """一个 ``[min, max]`` 区间的说明：相等 ⇒ ``+N``；不等 ⇒ ``+N~M``（票面写法）。

    正区间只给下端写 ``+``（``+1~3``）；两端都为负时各写 ``−``（``−3~−1``），否则
    ``−2~1`` 会被读成「负二到正一」。负号用 U+2212。
    """
    low, high = int(span[0]), int(span[1])
    if low == high:
        return _global_skill_signed(low)
    if high < 0:
        return f"{_global_skill_signed(low)}~{_global_skill_signed(high)}"
    return f"{_global_skill_signed(low)}~{high}"


def _global_skill_grant_name(skill_id: str) -> str:
    """``grant`` 形态里的技能显示名：走既有的武将技能名 / 遗物短名 / ``CATALOG`` 兜底。

    与 :func:`~sgs_web.script_runs._skill_label` 同一个读法（合成键只看冒号前、武将技能
    按 ``hero.<id>.<skill>`` 反查）；这里不另写文案表。
    """
    head = skill_id.split(":", 1)[0]
    pieces = head.split(".")
    if len(pieces) >= 3 and pieces[0] == "hero":
        hero = hero_by_id(pieces[1])
        if hero is not None:
            return hero_skill_name(hero, head)
    return non_hero_skill_name(head) or catalog_skill_name(head) or head


def _global_skill_when_text(when: Any) -> str:
    """``GlobalSkill.when`` → 「铜钱 ≥ 30、背包 ≥ 3 条技能」这句条件（不含括号）。"""
    parts: list[str] = []
    for flag in getattr(when, "flags", ()) or ():
        parts.append(f"有标签 {flag}")
    for flag in getattr(when, "not_flags", ()) or ():
        parts.append(f"没有标签 {flag}")
    if when.coins_min is not None:
        parts.append(f"铜钱 ≥ {when.coins_min}")
    if when.morale_min is not None:
        parts.append(f"士气 ≥ {when.morale_min}")
    if when.skills_min is not None:
        parts.append(f"背包 ≥ {when.skills_min} 条技能")
    if when.troop_min is not None:
        parts.append(f"兵 ≥ {when.troop_min}")
    return "、".join(parts)


def global_skill_desc(skill: GlobalSkill) -> str:
    """一条副本全局技能的**说明文案**（M8 票 28；服务端唯一真源，前端只印）。

    由库实体**算**出来，不另写一张文案表：

    - 生效侧：``ally`` ⇒「友方全体」、``enemy`` ⇒「敌方全体」、``all`` ⇒「双方」；
    - ``scale``：只列**非零**的增量（``hp`` ⇒ 体力、``draw`` ⇒ 摸牌、``slash`` ⇒ 杀），
      区间相等 ⇒「+N」、不等 ⇒「+N~M」；三项全零 ⇒「无数值改动」；负数用 ``−``；
    - ``grant``：写「获得【<技能显示名>】」（显示名走 :func:`_global_skill_grant_name`）；
    - ``when`` 非空：追加「（…时生效）」；``flags`` / ``not_flags`` 直接印 id。

    例：``敌方全体：体力 +1~2、摸牌 +0~1、杀 +1~3``；
    ``友方全体：摸牌 +1（士气 ≥ 3 时生效）``。
    """
    label = _GLOBAL_SKILL_SIDES[skill.side]
    if skill.grant is not None:
        effect = f"获得【{_global_skill_grant_name(skill.grant.skill)}】"
    else:
        assert skill.scale is not None, "语义门保证 scale / grant 恰好一个"
        items: list[str] = []
        for field, text in _GLOBAL_SKILL_SCALE_FIELDS:
            span = getattr(skill.scale, field)
            if span is None:
                continue
            low, high = int(span[0]), int(span[1])
            if low == 0 and high == 0:
                continue
            items.append(f"{text} {_global_skill_span_text(span)}")
        effect = "、".join(items) if items else "无数值改动"
    description = f"{label}：{effect}"
    when_text = "" if skill.when is None else _global_skill_when_text(skill.when)
    if when_text:
        # 数字与汉字之间留一格（「士气 ≥ 3 时生效」）；id 结尾直接接「时生效」（票面两句）。
        gap = " " if when_text[-1].isdigit() else ""
        description += f"（{when_text}{gap}时生效）"
    return description


def hero_card_display(
    heroes: HeroTable | Sequence[HeroTable] | None, card: HeroCardRef | None
) -> dict[str, Any] | None:
    """一次询问**展示的武将牌**的展示字段（票 07；票 02 §4.2 B4）：服务端派生。

    引擎只给"是哪张 + 第几张 / 共几张"（:class:`~sgs.state.HeroCardRef`），势力 / 名称 /
    体力上限是数据表的公开事实，在这里补齐——前端不查表、也不抄第二份武将数据。

    ``card is None``（这一问不展示武将牌）⇒ ``None``，调用方**不加**这个键（既有询问载荷
    逐字节不变）。``card.hero_id is None``（池子抽空的那一次）⇒ 只有 n-of-m，武将块三要素
    全是 ``None``（界面只画"第 k/m 张"与效果行）。未知 id 与"没有武将牌"同形：不编名字。

    读取方 = :func:`sgs_web.projection.pending_payload` 的 ``hero_card`` 键（UI 票 08）。
    """
    if card is None:
        return None
    hero = hero_in_tables(heroes, card.hero_id)
    kingdom = hero.kingdom.value if hero is not None else None
    return {
        "hero_id": card.hero_id,
        "index": card.index,
        "total": card.total,
        "name": hero.name if hero is not None else None,
        "kingdom": kingdom,
        "kingdom_label": KINGDOM_LABELS.get(kingdom) if kingdom is not None else None,
        "hp_max": hero.hp_max if hero is not None else None,
    }


def option_details(
    query: Query,
    *,
    heroes: HeroTable | Sequence[HeroTable] | None = None,
    descriptions: Mapping[str, str] | None = None,
) -> list[dict[str, Any]] | None:
    """``SELECT_OPTION`` 的**每一行选项**（票 07；票 02 §4.2 B4）：服务端派生、不按查看者裁剪。

    一行 = ``{choice, text, description, skill_id, disabled}``，与 ``query.options`` **同序**
    （置灰项保留原位）。三件事实各有唯一真源：

    - 技能行（选项 id 在**这张武将牌**的技能清单里）：``text`` = 数据表的 ``HeroSkill.name``，
      ``description`` = ``descriptions.json`` 的**原文、不截断**，``skill_id`` = 该 id；
    - 非技能行（技能自己的效果，如"增加 1 点体力上限…摸 X 张牌"）：``text`` = 引擎随询问
      给的文本（X 这类动态数字只有引擎算得出来），``description`` / ``skill_id`` 为 ``None``；
    - ``disabled``：引擎随询问给的置灰标记（不在 ``legal_actions`` 里）。

    ``descriptions``（zhujun 票 03）= 技能声明上的 :attr:`~sgs.skills.SkillDef.
    option_descriptions`：**声明了描述的那一行**（键 = 选项 id）取它当 ``description``，并把
    ``text`` **留空**——中文名仍只住 ``options.js:OPTION_LABELS``（前端回落到
    ``optionText(row.choice, pending)``），后端不抄第二份。缺省 ``None`` ⇒ 每行逐字节同前。

    ``query`` 没有 ``options``（不是选项询问）⇒ ``None``——调用方按"新字段在用时才加键"
    的判据决定加不加，既有询问载荷因此逐字节不变。``heroes`` 给的是武将表（M6 票 19 起可
    多张）；``None`` 时技能行退化成"用选项 id 当文本"，不会编名字。
    """
    options = getattr(query, "options", None)
    if options is None:
        return None
    card = getattr(query, "hero_card", None)
    hero = hero_in_tables(heroes, card.hero_id) if card is not None else None
    # 票 08 A：名字表由数据层的唯一构造口给（显式 skill_id 按**被引用**的 id 建键），
    # 选项 id 本身就来自 hero_card_skill_ids，两边同源。
    names = hero_skill_names(hero) if hero is not None else {}
    texts = dict(getattr(query, "option_texts", None) or {})
    disabled = frozenset(getattr(query, "disabled", None) or ())
    declared = dict(descriptions or {})
    rows: list[dict[str, Any]] = []
    for choice in options:
        explained = declared.get(choice) if isinstance(choice, str) else None
        skill_name = names.get(choice) if isinstance(choice, str) else None
        if explained is not None:
            rows.append(
                {
                    "choice": choice,
                    "text": "",
                    "description": explained,
                    "skill_id": None,
                    "disabled": choice in disabled,
                }
            )
            continue
        rows.append(
            {
                "choice": choice,
                "text": texts.get(choice) or skill_name or choice,
                "description": (
                    skill_description(choice) if skill_name is not None else None
                ),
                "skill_id": choice if skill_name is not None else None,
                "disabled": choice in disabled,
            }
        )
    return rows


def prompt_display(query: Query) -> dict[str, Any]:
    """提示条契约：询问文本 + 服务端超时默认动作 + 给人看的默认动作说明。

    默认动作的真源仍是 :func:`sgs_web.timeout.fallback_action`（``Pass`` → ``EndPhase`` →
    ``legal_actions[0]``）；这里只把它序列化成前端可直接显示的
    形状，不自己重新选。没有候选是引擎不该出现的状态：与 ``fallback_action`` 一致直接抛，
    **不**编一个 ``None`` 默认动作把契约打成半截；调用方（``decorate_pending``）对损坏报文
    显式下发 ``prompt_display = None``。

    **旧【遗计】"交给谁"文案特判已退役**（bug-batch 2026q4 票 03）：界【遗计】迁到预发动后
    没有"超时把剩下的牌交给自己"这一问（见 :mod:`sgs_web.timeout` 的模块注释）。选牌步
    仍按亮牌说"第一张亮牌"（纯展示）。

    **【观星】排列的文案特判**（U2-07 / spec D9.3）：排列到时限不是服务端取第一项，而是
    **前端自动提交当前排列**（`answer.js:maybeAutoSubmitArrange`，本仓「前端不代答」的唯一
    例外）。文案因此说"按当前排列提交"；服务端的 ``fallback_action`` 仍是 ``ArrangeCards``
    候选里的第一条，契约本身不改。
    """
    default = fallback_action(query)
    if str(getattr(query, "kind", "")) == "ARRANGE":
        label = "超时将按当前排列提交"
    elif (
        isinstance(default, SelectCards)
        and str(getattr(query, "kind", "")) == "SELECT_CARDS"
        and getattr(query, "revealed", ())
    ):
        label = "超时将自动选择第一张亮牌"
    elif isinstance(default, Pass):
        label = "超时将自动放弃"
    elif isinstance(default, EndPhase):
        label = "超时将自动结束出牌阶段"
    else:
        label = "超时将自动选择第一项"
    return {
        "text": query.prompt,
        "default_action": default.model_dump(mode="json"),
        "default_label": label,
    }


def timeout_notice(default_label: str) -> str:
    """**超时代答的告知文案**（bug-batch 票 05 / R13）：``default_label`` → "已代为…"。

    输入就是 :func:`prompt_display` 的 ``default_label``——文案只有一份，这里只换首段：
    "超时将自动结束出牌阶段" → "已代为结束出牌阶段"、"超时将自动放弃" → "已代为放弃"、
    "超时将按当前排列提交" → "已代为按当前排列提交"。认不出的形状原样退回（不猜、不拼
    第二份动词表）；空值给一句通用的"已代为应答"（服务端超时永远有一个确定性动作）。
    """
    text = str(default_label or "").strip()
    for prefix in ("超时将自动", "超时将"):
        if text.startswith(prefix):
            return f"已代为{text[len(prefix):]}"
    return text or "已代为应答"


def _extend_card_dict(
    card: dict[str, Any], *, lookup: Mapping[int, CardRef] | None = None
) -> dict[str, Any]:
    """把展示字段并进一份**已序列化**的牌面 dict；幂等（已有 ``display_name`` 即原样返回）。"""
    if not isinstance(card, dict) or "display_name" in card:
        return card
    model = CardRef.model_validate(card)
    return {**card, **card_display(model, lookup=lookup)}


def _extend_card_list(
    cards: Any, *, lookup: Mapping[int, CardRef] | None = None
) -> list[Any]:
    if not isinstance(cards, list):
        return cards
    return [_extend_card_dict(card, lookup=lookup) for card in cards]


def card_lookup_from_query(query: Query) -> dict[int, CardRef]:
    """从**裸 Query**（409 里附带的现状）收集 ``card_id → CardRef``。

    409 拿不到 ``Session.engine``，但询问自己带着视角 / 授予牌面 / 选择面槽位 / 候选牌；
    转化牌的来源牌通常就在这些位置。只收询问里已经出现的牌，不额外读引擎、不越权。
    """
    cards: dict[int, CardRef] = {}

    def add(card: CardRef | None) -> None:
        if card is not None:
            cards[card.card_id] = card

    for card in query.view.self_hand:
        add(card)
    for player in query.view.players:
        for card in (*player.equip, *player.judge):
            add(card)
    for card in query.revealed:
        add(card)
    for slot in getattr(query, "slots", ()) or ():
        add(slot.card)
    for action in query.legal_actions:
        add(getattr(action, "card", None))
        for card in getattr(action, "cards", ()) or ():
            add(card)
    return cards


def decorate_snapshot(
    payload: dict[str, Any],
    players: tuple[PlayerPublic, ...] | list[PlayerPublic],
    *,
    lookup: Mapping[int, CardRef] | None = None,
    heroes: Sequence[HeroTable] | None = None,
    virtual_cards: tuple[CardRef, ...] | list[CardRef] = (),
    concealed: Mapping[int, str] | None = None,
    concealed_processing: Iterable[int] = (),
    distance_bonuses: Mapping[int, DistanceBonus] | None = None,
    pve: PveConfig | None = None,
) -> dict[str, Any]:
    """给一份 ``PlayerView`` 的 JSON 形态补展示字段（原地改，返回同一个 dict）。

    ``players`` 与载荷里的 ``players`` 同序（投影按座位序输出）；座位字段由
    :func:`seat_display` 给出，卡面字段由 :func:`card_display` 给出。``heroes``
    是武将表（U1-02 的 ``hero_name`` 要用；M6 票 19 起是**多张表**——标准 + 界版包，
    与配将池同源），缺省时名称留空、界面退回 id。
    ``virtual_cards`` 是**当前正在结算**的虚拟 / 转化牌（U1-07）：``processing``
    按它换成产物（见 :func:`_processing_display`），其余区域只补展示字段。
    ``concealed`` 是**未验明**的【蛊惑】扣置牌（:func:`sgs_web.projection.concealed_guohuo_cards`）：
    ``processing`` 里那几张改画"声明的牌名"（对谁都不给源牌牌面）。
    ``concealed_processing``（票 12）是处理区里**牌面不公开**的牌 id
    （``PlayerView.processing_concealed``）：舞台整张不画（不伪造牌面），张数由记录流表达；
    与 ``concealed`` 重叠时后者优先（声明的牌名是公开事实）。
    ``distance_bonuses``（票 26）是**按座位现算**的双向距离增减（缺省/缺座 = 两侧 0）：
    由投影层调 :func:`sgs.effects.distance_bonus` 后传进来，展示层不自己读引擎状态。
    ``pve``（M7 票 23）是 header 里的 PvE 配置：有它才派生出剧本战斗的三处显示
    （:func:`pve_seat_display`）；身份局传 ``None``，座位载荷与引入前逐字同形。
    """
    for key in ("self_hand", "discard"):
        payload[key] = _extend_card_list(payload.get(key), lookup=lookup)
    payload["processing"] = _processing_display(
        payload.get("processing"),
        lookup=lookup,
        virtual_cards=virtual_cards,
        concealed=concealed,
        concealed_processing=concealed_processing,
    )
    seated = payload.get("players")
    if isinstance(seated, list):
        for player_payload, player in zip(seated, players, strict=True):
            for key in ("equip", "judge"):
                player_payload[key] = _extend_card_list(
                    player_payload.get(key), lookup=lookup
                )
            player_payload.update(
                seat_display(
                    player,
                    heroes=heroes,
                    players=players,
                    # 票 26：缺席省 = 两侧 0（合成载荷 / 旧调用点不画读数）。
                    distance_bonus=(distance_bonuses or {}).get(
                        player.seat, DistanceBonus()
                    ),
                    pve=pve,
                )
            )
    return payload


def decorate_pending(
    payload: dict[str, Any],
    query: Query,
    *,
    lookup: Mapping[int, CardRef] | None = None,
    heroes: Sequence[HeroTable] | None = None,
    virtual_cards: tuple[CardRef, ...] | list[CardRef] = (),
    concealed: Mapping[int, str] | None = None,
    distance_bonuses: Mapping[int, DistanceBonus] | None = None,
    pve: PveConfig | None = None,
) -> dict[str, Any]:
    """给一份 ``pending_payload`` 补展示字段（询问里的所有牌面 + 内嵌视角 + 提示条）。

    ``distance_bonuses`` 与 :func:`decorate_snapshot` 同义（票 26）：内嵌视角里的座位卡
    用同一份现算读数，不因"这扇询问嵌在别处"退回 0。``pve`` 同理（M7 票 23）：嵌在询问
    里的那份视角也要画得出友 / 敌与模板名。
    """
    for entry in (payload.get("candidate_index") or {}).values():
        if isinstance(entry, dict):
            entry["card"] = _extend_card_dict(entry.get("card"), lookup=lookup)
    # `legal_actions` **不装饰**：界面会把选中的候选**原样**回传，而 Action 模型
    # `extra="forbid"`——多出的 display_* 键会让提交变成 400。展示字段只挂在只读载体
    # （候选索引 / 选择面 / 授予的牌面 / 视角）上；候选文案由前端按 card_id 从
    # `candidate_index` 取展示名（见 `static/core.js: cardName`）。
    for slot in payload.get("slots") or []:
        if isinstance(slot, dict) and isinstance(slot.get("card"), dict):
            slot["card"] = _extend_card_dict(slot["card"], lookup=lookup)
    payload["revealed"] = _extend_card_list(payload.get("revealed"), lookup=lookup)
    view = payload.get("view")
    if isinstance(view, dict):
        decorate_snapshot(
            view,
            query.view.players,
            lookup=lookup,
            heroes=heroes,
            virtual_cards=virtual_cards,
            concealed=concealed,
            # 票 12：内嵌视角同样不给扣置进处理区的牌面（同一份
            # `PlayerView.processing_concealed`；蛊惑的声明牌名仍优先）。
            concealed_processing=getattr(query.view, "processing_concealed", ()),
            distance_bonuses=distance_bonuses,
            pve=pve,
        )
    # 没有候选是引擎不该出现的状态；显式给 None，不让展示派生抛异常，也不伪造默认动作。
    payload["prompt_display"] = prompt_display(query) if query.legal_actions else None
    return payload

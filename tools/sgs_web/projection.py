"""可见面：**唯一**的过滤点（ADR-012 / 地图 D8）。

两条口径，别混：

1. **给人类座位的状态快照** = 既有纯函数 :func:`sgs.state.project` 的输出。
   本模块**不**自己从 ``engine.state`` 拼字段（那就是第二份真源的雏形），也不缓存。
2. **记录流的下发** = 引擎记录流本身是**全知**的（``cli.py`` 的 docstring 自己写着），
   所以逐条过 :func:`visible_record`：
   - ``query`` 记录**不带** ``view`` 与 ``legal_actions``：非人类座位的询问带的是**别人的视角**，
     而人类座位的候选在"当前挂起"那一条里单独给（前端只需要能点的那一份）；
   - ``card_move`` 的牌面按**区域可见性**裁剪（M5-09c / spec §6 A3）：公开区照常可见，
     隐藏区（牌堆 / 手牌）只给数量（``cards`` 抹空 + ``card_count``）。判据与叙事同源，
     见 :mod:`sgs_web.visibility`；
   - ``deck_shuffle`` 的整副洗后牌序只给数量（``card_count``）；``identity_deal`` 的开局
     暗发只放行本人 / 主公（其余 ``identity: null``，亮明 / 阵亡走 ``identity_reveal``）；
   - ``action`` 记录是**公开事实**的只有 `kind` / `answers_seq` / `accepted`：**具体选了什么**
     只对人类座位自己的那条应答展开（U4-06 / spec D13）；展开时另补接入层展示表的中文技能名
     ``skill_name``；
   - ``timing`` / 其余 ``delta`` / ``frame`` / ``game_end`` 原样下发。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, TypeAlias, cast

from sgs.data import (
    CardTagType,
    hero_by_id,
    hero_card_skill_id,
    hero_skill_id,
    load_content_pack,
    load_hero_tables,
)
from sgs.effects import (
    DistanceBonus,
    behavior_for,
    borrowed_hand_groups,
    deck_top_cards,
    deck_top_playable_cards,
    distance_bonus,
    hand_limit,
    is_own_play_phase,
    responder_role,
    response_count,
)
from sgs.engine import record_json
from sgs.skills import (
    MO_YOUSIJING,
    MO_ZHELIE,
    MO_WEIQING,
    MO_SHIWEI,
    JIE_CAOZHI_CHENGZHANG,
    DUANCHANG,
    DUANCHANG_MARKER,
    JIE_DUANCHANG,
    JIJIANG_MOU,
    MOU_YIJUE,
    QIANCHONG,
    SHANGJIAN,
    SIZI,
    WANGYUANJI_MINGZHE,
    WANGYUANJI_WEIMU,
    XIEZHI,
    ZHANGWU,
    jijiang_mou_pending_seats_of,
    mo_shiwei_progress,
    qianchong_chosen_type,
    shangjian_lost_count,
    xiezhi_slash_bonus,
    zhangwu_colours,
    zhangwu_slash_count,
    CATALOG,
    charge_capability,
    FREE_SPLIT,
    AppearanceKind,
    JIE_LUOSHEN,
    JIE_TIEQI,
    LORD_SKILL_IDS,
    LUOSHEN,
    SEAT_PREFIX,
    YIJUE,
    YIYUN,
    fenyin_record,
    moshi_recorded_names,
    shanjia_discard_count,
    skill_level,
    yizan_activation_count,
    YIZAN,
    ModifierPoint,
    SkillSourceKind,
    BadgeScope,
    yiyun_recorded_suits,
    yijue_recorded_seats,
    avatar_skill_rows,
    awakening_skill_awakened,
    conversion_offers_by_source,
    conversion_skill_ids,
    current_avatar_skill,
    skill_name_on,
    is_forced_conversion,
    is_public_hero_zone,
    limited_skill_used,
    lord_skill_allowed,
    resolve_instances,
    seat_awakened,
    skill_level,
    skill_used_this_turn,
)
from sgs.state import (
    CardRef,
    DiscardCards,
    FrameKind,
    MoveReason,
    Query,
    QueryKind,
    Reforge,
    SelectOptionQuery,
    SelectOptionsQuery,
    WindowCause,
    Zone,
    project,
)
from sgs.timing import Timing

from .descriptions import (
    DESCRIPTION_FALLBACK,
    display_skill_description,
    display_skill_levels,
    display_term_description,
    skill_description,
    term_segments,
)
from .display import (
    RANK_TEXT,
    SUIT_LABELS,
    card_display,
    card_lookup_from_query,
    card_payload,
    catalog_skill_name,
    decorate_pending,
    decorate_snapshot,
    hero_card_display,
    hero_in_tables,
    hidden_guohuo_payload,
    identity_label,
    non_hero_skill_name,
    option_details,
    suit_labels,
)
from .session import Session
from .visibility import (
    cards_visible,
    deck_cards_visible,
    hero_zone_skill_id,
    identity_visible,
    is_reveal_move,
    public_face_card_ids,
    tag_visible,
    visible_card_ids,
)

__all__ = [
    "APPEARANCE_BUILDERS",
    "HARVEST_REQUIREMENT",
    "PAYLOAD_CHANNELS",
    "PAYLOAD_KEYS",
    "SKILL_DYNAMIC_FIELDS",
    "PayloadKey",
    "display_fact_values",
    "build_skills",
    "candidate_index",
    "card_events_after",
    "concealed_by_later_reveal",
    "concealed_guohuo_cards",
    "damage_events_after",
    "damage_prevented_events_after",
    "decorate_records_card_tags",
    "harvest_state",
    "issued_manifest",
    "live_tag_deltas_after",
    "notices_after",
    "option_seats",
    "option_source",
    "pending_payload",
    "STAGE_CAPTION_CLASSES",
    "decorate_records_captions",
    "decorate_records_designations",
    "decorate_records_holds",
    "decorate_records_swap_faces",
    "processing_entry_faces",
    "window_has_processing_legs",
    "query_context",
    "seat_hero_zones",
    "seat_skill_display",
    "serialize_record",
    "setup_snapshot",
    "skill_events_after",
    "snapshot_processing_captions",
    "stage_caption",
    "virtual_index",
    "visible_record",
    "visible_snapshot",
]

HARVEST_REQUIREMENT = "从亮出的牌里选一张获得"
"""【五谷丰登】取牌这一步的「需要做什么」（U2-11 / D10）。

公开处理区的正确口径：亮出的牌**牌面可见**，因此不是「隐藏区域的槽位只有位置」，
也不是通用的「请从选择面里选择一张牌」。`_card_window_requirement` 与询问载荷的
``harvest.hint`` 读同一个常量——前端只显示，不抄第二份文案。
"""

_DEFAULT_ACTIVATE_SKILLS: frozenset[str] = frozenset(
    {hero_skill_id("jie_jushou_mobile", "jianying")}
)
"""「是否发动」询问**默认 = 发动**的技能（yijiang-2014-round2 票 15；用户 2026-11-09 逐字）。

**opt-in 单技能**：登记在这里的技能，其 ``SKILL_ACTIVATION`` 载荷才带
``pending.default_choice = "activate"``；不在表里的「是否发动」（苦肉 / 洛神 / …）**连键都
不发**（不是发 ``None``）⇒ 其余询问的载荷逐字节不变，前端照旧默认提交 ``Pass``。

**为什么是投影层的登记表，而不是技能声明上的开关**（票面 §4 的路线 B 原话是"开关住
``use_after.py`` 的 ``JIE_JIANYING`` 声明处"）：那条技能 ① 的声明实际住在
``sgs/skills/active.py::_JIE_JIANYING``（``use_after.py`` 里只有 OL 沮授的 ``JIANYING``），
而它复用的零步流水线 :data:`~sgs.skills.use_after.JIANYING_FLOW` 与 OL 那一版是**同一个
对象**——开关加在 flow / Hook 上会连带把 OL 沮授也改掉，违反"只改这条技能"。投影按
**全限定技能 id** 认技能，与 ``judgment_reveal`` 段读 :data:`~sgs.skills.LUOSHEN` /
:data:`~sgs.skills.JIE_LUOSHEN` 是同一姿态（展示层认 id，引擎不认）。

取名 **default_choice**（前端键）而不是 `default_action`：候选仍是 ``legal_actions`` 里的
那一条，界面不另造 Action——"默认"只是**选中**哪条候选，不是第二种提交形状。
"""

_TWO_STAGE_ACTIVATION_SKILLS: frozenset[str] = frozenset(
    {hero_skill_id("jie_guojia", "yiji")}
)
"""**两段式**「是否发动」的技能：第一问没有清单，故那一问要按"提交 = 发动"画。

bug-batch 2026q4 票 12：界郭嘉【遗计】的摸两张从"询问之前"挪到"接受之后"，于是它的
「是否发动」被拆成两问 —— **第一问不带清单**（清单的牌池要等摸牌发生后才铺得出），
**第二问才带**四步分配清单。第一问若什么都不带，界面按 `preactivation.js:preactivatedSkill`
会把它认成"清单为空的被动入口"（只能放弃）⇒ 玩家点不到"发动"。故这一问按
:data:`_DEFAULT_ACTIVATE_SKILLS` 的界【渐营】① 同一形态下发 ``default_choice``。

**只对没有清单的那一问生效**：第二问带清单，照旧走预发动入口（提交 = 填完清单的复合动作，
不是那条裸 ``ActivateSkill``）——否则「提交」会送出一条没有 picks / choices 的激活应答。
"""


def _card_lookup(state: Any) -> dict[int, Any]:
    """``card_id → CardRef``：展示层解析转化牌来源牌的唯一查找表。"""
    return {card.card_id: card for card in state.cards}


def _active_virtual_cards(engine: Any) -> tuple[Any, ...]:
    """正在结算的虚拟 / 转化牌（U1-07）：结算栈里带 ``card`` 的帧，去重后按压栈序。

    这些牌**从不进任何区域**（``CardRef.is_virtual``），故 ``state.processing`` 里只有
    转化牌的来源实体牌；展示层要画产物，就必须从结算栈拿这一份。读的是公开的栈载荷
    （``Frame.data["card"]``），不改记录流、不新增真源。
    """
    out: list[Any] = []
    seen: set[int] = set()
    for frame in engine.stack.frames:
        card = frame.data.get("card")
        if card is None or not card.is_virtual or card.card_id in seen:
            continue
        seen.add(card.card_id)
        out.append(card)
    return tuple(out)


def concealed_guohuo_cards(engine: Any) -> dict[int, str]:
    """**未验明**的【蛊惑】扣置牌：``源牌 id → 声明的牌型 id``。

    【蛊惑】的扣置是"**背面朝上**放进处理区"的：验明（``Engine.reveal_card``）之前，
    这张牌是哪张**还不属于公开事实**。而处理区是**全局公开区**（`sgs_web/visibility.py`
    的区域判据），不特别处理就会把源牌牌面下发给所有人 —— 那等于当场告诉所有人真假
    （用户实机报障 2026-11-02）。故展示层读结算栈上技能写下的公开事实：

    - ``guohuo_source``（扣置段）：处理区里那一张是哪张实体牌；
    - ``guohuo_name``（声明段）：它**被声明成**什么牌 —— 这是可以公开的那部分；
    - ``guohuo_revealed``（验明段）：``True`` = 已经亮过，牌面从此公开。

    验明之后本函数不再返回这一张，于是"公开"照旧从 ``show``（旧档 ``card_reveal``）
    那一刻开始。

    **"谁扣的"不再是这份判据的输入**（用户 2026-11-02 口径）：舞台与事件流对**任何人**
    （含扣置者自己）都只公开"声明的牌名"，故这里只回答"这张牌验明了没有、它被声明成
    什么牌"，没有第二个消费者需要记扣置者的座位。
    """
    out: dict[int, str] = {}
    for frame in engine.stack.frames:
        data = frame.data
        source = data.get("guohuo_source")
        declared = data.get("guohuo_name")
        if source is None or declared is None:
            continue
        if data.get("guohuo_revealed"):
            continue
        out[int(source)] = str(declared)
    return out


def concealed_by_later_reveal(records: Iterable[object], state: Any = None) -> dict[int, str]:
    """**本批记录里**"先进了处理区、之后才被公开亮出"的牌：``源牌 id → ""``。

    :func:`concealed_guohuo_cards` 读的是**当下**的结算栈，只回答"现在还挂在栈上的未验明牌"。
    但记录流是**回看**：一次**没有目标步**的【蛊惑】（无中生有 / 万箭齐发一类）会在同一批
    记录里走完"扣置 → 质疑 → 验明 → 结算 / 作废"，等这批记录下发时栈上早已不剩什么，
    扣置那条 ``card_move`` 于是带着**源牌牌面**直接下发；前端把它画进"处理中"的舞台格，
    看起来就像"验明之前就亮了源牌"（用户实机报障 2026-11-02 §2 的残留：有目标步时人会停在
    目标询问上、那一批记录赶在验明之前下发，所以只有"不用指定目标"的牌看得出来）。

    这里按**记录自己的次序**回答同一件事：先进处理区、后被亮出的那张牌，在那条搬牌记录里
    就是"还没验明"的。判定不认技能 id（任何"处理区里的牌被公开亮出"都符合），故不会给别
    的技能添特例。

    值 = **声明的牌型 id**（能解出来时）：这批记录里就有扣置者自己的复合动作
    （`ActivateSkill.picks / .choices`），`choices[0]` 是声明的**显示名**，按牌名反查牌型
    （与 `_guohuo_declaration_table` 同一张底表）。解不出来（旧形态 / 记录不全）⇒ ``""``
    —— 那时只回答"要不要掩码"，画家退回"只给张数"。
    """
    # 声明的牌型：**扣置者自己提交的复合动作**就在这批记录里（`ActivateSkill` 的
    # `picks` = 扣置的那张、`choices[0]` = 声明的**显示名**）。有 `state` 时按牌名反查
    # 牌型 id（与 `_guohuo_declaration_table` 同一张底表）；查不到 ⇒ 不猜，退回"只给张数"。
    declared: dict[int, str] = {}
    if state is not None:
        type_of_name = {card.name: card.type for card in state.cards}
        for record in records:
            action = getattr(record, "action", None)
            picks = getattr(action, "picks", ()) or ()
            choices = getattr(action, "choices", ()) or ()
            if not picks or not choices:
                continue
            type_id = type_of_name.get(str(choices[0]))
            if type_id is None:
                continue
            for card_id in picks:
                declared[int(card_id)] = type_id
    revealed_at: dict[int, int] = {}
    for record in records:
        delta_type = getattr(record, "delta_type", None)
        seq = getattr(record, "seq", None)
        if not isinstance(seq, int):
            continue
        if delta_type == "card_reveal":
            # 旧录像（票 02 前）：一条一张。
            card = getattr(record, "card", None)
            cards = () if card is None else (card,)
        elif delta_type == "show":
            # 票 02：展示统一成一条（手牌 1 张 / 牌堆顶 N 张）。
            cards = tuple(getattr(record, "cards", ()) or ())
        else:
            continue
        for card in cards:
            revealed_at[int(card.card_id)] = seq
    out: dict[int, str] = {}
    for record in records:
        if getattr(record, "delta_type", None) != "card_move":
            continue
        # 只认**扣置**那一串形状：手牌 → 处理区、原因 ``LOSE``。普通使用是 ``USE``、
        # 判定 / 摸牌走的是别的区域 —— 它们都是公开事实，不能被这条掩码顺手抹掉
        # （`tests/test_m5_no_leak.py` 的逐类判据会红）。
        from_zone = getattr(record, "from_zone", None)
        to_zone = getattr(record, "to_zone", None)
        seq = getattr(record, "seq", None)
        if (
            from_zone is None
            or from_zone.zone is not Zone.HAND
            or to_zone is None
            or to_zone.zone is not Zone.PROCESSING
            or getattr(record, "reason", None) is not MoveReason.LOSE
            or not isinstance(seq, int)
        ):
            continue
        for card in getattr(record, "cards", ()) or ():
            card_id = int(card.card_id)
            revealed = revealed_at.get(card_id)
            if revealed is not None and seq < revealed:
                out[card_id] = declared.get(card_id, "")
    return out


def processing_entry_faces(records: Iterable[object], state: Any = None) -> dict[int, bool]:
    """每张牌**最近一次进处理区**时，牌面是否公开（ai-view 票 12 的交换规则用）。

    一条 ``card_move`` 的牌面公开性不再只按区域回答：**扣置**那一腿
    ``(HAND → PROCESSING, LOSE)`` 进去的牌是"背面朝上"的，而处理区是公开区。故取牌
    **进处理区那一刻**的公开性：

    - 来源是**手牌**且原因是 ``LOSE`` ⇒ 读持久公开事实（``PUBLIC_FACE`` 标签，
      :func:`sgs_web.visibility.public_face_card_ids`）；
    - 其余入口（装备 / 判定区 / 牌堆亮牌 / 使用）都是公开事实 ⇒ ``True``。

    **一次性 ``show``（旧档 ``card_reveal``）在进区之前不算公开事实**（票面的口径：明置是
    持久逐牌事实，展示不是）：一张被【展示】过的手牌再进处理区仍是普通的"扣置"。但牌
    **已经在处理区里**被亮出 / 标成明置时，它的牌面从那一刻起公开（引擎侧
    ``Engine.processing_concealed`` 与叙事侧 `_Narrator` 在同一时刻做同一件事）——回手腿
    因此照发，四处的"当前公开性"同一个答案。

    值 = ``card_id → 是否公开``，键随最近一次入口**覆盖**（同一张牌可能被多次搬进处理区）。
    这个表只回答"这条回手腿该不该给牌面"：``visible_card_ids`` 对
    ``(PROCESSING → HAND, PUT)`` 读它，五谷那种"牌堆亮出 → 取走"的牌在这里是 ``True``，
    不会被误掩。

    只读记录流 + ``state`` 的标签表：不写状态、不进记录。``records`` 是引擎记录模型
    （``state`` / 回放都可以给）；``state`` 缺失时持久事实按空集（fail-closed）。
    与叙事侧（:mod:`sgs_web.narrative`）的增量维护同一条规则——那边逐条喂记录，这边
    一次扫完，判据都是"入口形状 + 持久事实"，不各写一套。

    ``records`` 里的 ``tag_add`` / ``tag_remove`` 会按**记录次序**重放（``state`` 给的是
    **当前**标签表，直接拿来做"进区那一刻"的答案会把**之后**才标成明置的牌也算公开）：
    有标签事件的牌先退回"无事实"，再逐条加减。
    """
    records = tuple(records)
    public = set(public_face_card_ids(state))
    wanted = CardTagType.PUBLIC_FACE.value
    tagged: set[int] = set()
    for record in records:
        if getattr(record, "delta_type", None) not in ("tag_add", "tag_remove"):
            continue
        if str(getattr(getattr(record, "tag_type", None), "value", "")) != wanted:
            continue
        card = getattr(record, "card", None)
        if card is not None:
            tagged.add(int(card.card_id))
    public -= tagged
    faces: dict[int, bool] = {}
    for record in records:
        delta_type = getattr(record, "delta_type", None)
        if delta_type in ("tag_add", "tag_remove"):
            if str(getattr(getattr(record, "tag_type", None), "value", "")) != wanted:
                continue
            card = getattr(record, "card", None)
            if card is None:
                continue
            card_id = int(card.card_id)
            if delta_type == "tag_add":
                public.add(card_id)
                # 在处理区里被标成明置 ⇒ 牌面从这一刻起公开（与引擎 / 叙事同一时刻）。
                if card_id in faces:
                    faces[card_id] = True
            else:
                public.discard(card_id)
            continue
        if delta_type in ("card_reveal", "show"):
            if delta_type == "card_reveal":
                # 旧录像（票 02 前）：一条一张。
                card = getattr(record, "card", None)
                cards = () if card is None else (card,)
            else:
                cards = tuple(getattr(record, "cards", ()) or ())
            for card in cards:
                if int(card.card_id) in faces:
                    # 处理区里被展示（【蛊惑】验明）：此刻起公开；进区**之前**的展示
                    # 不会制造这里面的键，故不改变"交换前是否公开"。
                    faces[int(card.card_id)] = True
            continue
        if delta_type != "card_move":
            continue
        to_zone = getattr(record, "to_zone", None)
        if to_zone is None or to_zone.zone is not Zone.PROCESSING:
            continue
        from_zone = getattr(record, "from_zone", None)
        concealed_entry = (
            from_zone is not None
            and from_zone.zone is Zone.HAND
            and getattr(record, "reason", None) is MoveReason.LOSE
        )
        for card in getattr(record, "cards", ()) or ():
            card_id = int(card.card_id)
            faces[card_id] = (not concealed_entry) or card_id in public
    return faces


def window_has_processing_legs(records: Iterable[object]) -> bool:
    """这一批记录里有没有**交换的两条腿**（票 12；``serve.view`` 据此决定算不算公开性表）。

    判据只看移动形状，不认技能 id：

    - ``(HAND → PROCESSING, LOSE)``：扣置 / 交换的第一腿；
    - ``(PROCESSING → HAND)``：回手腿（含五谷那种公开的"取走"——它的表值全是公开，
      算一次表即可，不做第二套区域规则）。

    没有这两类移动的窗口（绝大多数）一次全量扫描都不做。
    """
    for record in records:
        if getattr(record, "delta_type", None) != "card_move":
            continue
        from_zone = getattr(record, "from_zone", None)
        to_zone = getattr(record, "to_zone", None)
        if from_zone is None or to_zone is None:
            continue
        if from_zone.zone is Zone.PROCESSING and to_zone.zone is Zone.HAND:
            return True
        if (
            from_zone.zone is Zone.HAND
            and to_zone.zone is Zone.PROCESSING
            and getattr(record, "reason", None) is MoveReason.LOSE
        ):
            return True
    return False


def _concealed_hidden(
    raw: Mapping[str, Any],
    viewer: int | None,
    concealed: Mapping[int, str] | None,
) -> bool | None:
    """这条记录里的牌面是不是**未验明的【蛊惑】扣置牌**（是 ⇒ 不下发牌面）。

    只有一条"移动的牌**全部**是未验明的扣置牌"时才算隐藏；混合移动（扣置牌与别的牌
    同批）照旧按区域判据下发——那种批次里本仓还不会出现，宁少判一档也不改既有口径。
    ``viewer is None``（全知通道）不裁。

    **扣置者自己也不放行**（用户 2026-11-02 口径，与舞台
    :func:`sgs_web.display._processing_display` 同一处口径）：事件的"这条移动搬的是哪些牌"
    在验明之前对场上就只公开到张数，扣置者本来就认识那张牌，给他另开一档只会让同一件事
    在舞台与事件流里各说一套。``viewer`` 仍参与判据，但只回答"是不是全知通道"。
    """
    if not concealed or viewer is None:
        return None
    cards = raw.get("cards")
    if not cards:
        return None
    ids: list[int] = []
    for card in cards:
        if not isinstance(card, dict) or "card_id" not in card:
            return None
        card_id = int(card["card_id"])
        if concealed.get(card_id) is None:
            return None
        ids.append(card_id)
    return bool(ids)


def _transform_products(
    query: Query,
    *,
    lookup: dict[int, Any] | None = None,
    state: Any | None = None,
    owner: int | None = None,
) -> list[dict[str, Any]]:
    """转化清单的**产物索引**（U1-07）：正在这次询问里的全部产物牌面。

    清单只描述"选哪些来源牌"，不含产物牌名；界面要写「将以【杀】使用」、也要知道产物
    是红 / 黑 / 无，必须读这份展示派生。数据只来自**本次询问内部的转化候选**
    （``Query.transform_actions``）——它们已经从 ``legal_actions`` 收回，不会重新打开
    "手牌直接点一下就当【杀】"的老路径。

    ``forced``（报障 2026-10-31）：这份产物是不是**强制转化**（‘只能’型，如【武神】）
    转出来的。手牌区只把 ``forced=True`` 的产物画成默认牌面（点它进转化清单）；
    ‘可以’型（武圣 / 龙胆 / 国色 / 急救 / 丈八 / 羽扇）的产物**仍下发**（预发动提示要读
    牌名 / 颜色），但 ``forced=False`` —— 源牌保持原样，转化只走技能预发动。判据读
    声明 :attr:`~sgs.skills.heroes.ConversionSkill.forced`（**不是** ``locked``）；
    拿不到引擎（409 的裸 ``Query``）时降级为 ``False``（fail-closed，不画产物）。

    按产物 ``card_id`` 去重（同一来源组 / 同一目标类型只出现一次）。界面按选中来源
    牌组匹配（与 `session.js:sourceGroupKey` 同一份分组规则）；若同一组来源牌能产出
    两张不同产物（多转化技重叠），界面 fail-closed、不猜名字。查看者不是询问者时
    调用方传空列表（不把别人的转化方向带出去）。
    """
    out: dict[int, dict[str, Any]] = {}
    for action in getattr(query, "transform_actions", ()) or ():
        card = getattr(action, "card", None)
        if card is None or not card.is_virtual or not card.virtual_sources:
            continue
        if card.card_id in out:
            continue
        payload = card_payload(card, lookup=lookup)
        payload["forced"] = bool(
            state is not None
            and owner is not None
            and is_forced_conversion(state, owner, card)
        )
        out[card.card_id] = payload
    return list(out.values())


SKILL_STATES: tuple[str, ...] = ("active", "suppressed", "lost")
"""技能在详情里的**三态**（M6 票 19；稳定报文值）。

- ``active``：技能在武将牌上、且参与解析；
- ``suppressed``：**失效**——实例还在（武将牌上看得见），但被座位级谓词挡在解析之外，
  作用域到期即恢复（`GLOSSARY.md`「技能失效」）：界面要画"有但被挡住"；
- ``lost``：**失去**——实例不再存在（载体现为不成立），但武将面的技能清单一字未动
  （规则 15.2 / 「技能失去」）：界面要画"没了"。**不是永久封禁**：获得同一 id（别的曹操
  再授予【倡义】）会擦掉记号、这一个条目回到 ``active``。
"""


def _skill_entry(
    definition: Any,
    name: str,
    *,
    skill_type: str | None = None,
    star: bool = False,
    state: str = "active",
    game_state: Any | None = None,
    seat: int | None = None,
    overlay: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """技能条目的**公共只读键**（可操作清单 / 详情清单共用，避免两边各抄一份）。

    ``star``（M6 票 06 / 票 19）：这条技能是 **☆ 技能**（觉醒后由某条觉醒技获得）；
    ``state``：见 :data:`SKILL_STATES`。两个键都是**公开事实**（武将牌上的技能是明置的），
    不含当前询问 / 手牌，故可对任意座位下发。

    ``description``（hero-portraits 票 05）：**给人看的裁切版**（``display_skill_description``，
    「本仓实现 / 本仓裁定…」及其后全部在服务端截掉）。详情清单与可操作清单共用这一条
    ——首页右栏（``serve.hero_catalog``）早就读同一个函数，"首页裁切 / 详情全文"的历史差异
    到此为止；前端零正则、零第二份裁切规则。

    **等级**（bingshi-shi-zhonghui 票 05；用户 2026-12-06 Q15 = B）：``game_state`` /
    ``seat`` 给定时，**只有** ``level_max > 1`` 的技能才加 ``level`` / ``level_max`` 两个键
    （值由 :func:`sgs.skills.skill_level` 现算，缺键 = 1）。默认 1/1 的既有技能因此载荷逐
    字节不变；等级是**公开事实**（技能明置、等级画在详情技能行上），可对任意座位下发。
    两处清单（:func:`seat_skill_display` / :func:`build_skills`）必须**同源**——都走本函数，
    不许各算一份。

    **文案与分段**（skill-detail-ux 票 03 / spec §2.4、§3）：``overlay`` =
    技能文案覆盖层（:meth:`GameRegistry.skill_text_overlay` 挂在会话上的那一份；缺省
    ``None`` = 纯基础文案）。三件事由服务端一次给全，前端按 ``level`` 选、零解析：

    - ``description`` = **默认完整描述**（覆盖层优先、基础文案裁「本仓」注记）；
    - ``description_segments`` = 它的术语分段（形状与 ``/api/heroes`` 共用一份：
      ``[{"kind": "text" | "term", "text": …}]``，术语段另带 ``description``）；
    - ``levels`` / ``level_segments`` = 覆盖层里的逐级文案与它的分段（**只在有值时出现**
      ——1 级技能与没被编辑过的技能载荷逐字节不变，向后兼容）。
    """
    if state not in SKILL_STATES:  # pragma: no cover - 闭集，防御性守卫
        raise ValueError(f"未知的技能状态 {state!r}（可选 {SKILL_STATES}）")
    description = display_skill_description(definition.skill_id, overlay)
    entry = {
        "skill_id": definition.skill_id,
        "name": name,
        "skill_type": skill_type
        or getattr(definition.skill_type, "value", str(definition.skill_type)),
        "locked": bool(definition.locked),
        "carrier": getattr(definition.carrier, "value", str(definition.carrier)),
        "star": bool(star),
        "state": state,
        "description": description,
        "description_segments": term_segments(description, overlay),
    }
    levels = display_skill_levels(definition.skill_id, overlay)
    if levels:
        entry["levels"] = levels
        entry["level_segments"] = {
            key: term_segments(text, overlay) for key, text in levels.items()
        }
    if game_state is not None and seat is not None and int(definition.level_max) > 1:
        entry["level"] = skill_level(game_state, int(seat), definition.skill_id)
        entry["level_max"] = int(definition.level_max)
    return entry


def _session_skill_overlay(session: Any) -> Mapping[str, Any] | None:
    """会话自带的技能文案覆盖层（skill-detail-ux 票 03）。

    覆盖层由 ``serve.GameRegistry`` 在建局时挂在会话上（``session.skill_text_overlay``）——
    **同一条载荷构造器**既喂载荷（``visible_snapshot`` / ``build_skills``）也喂逐步骤显示
    事实（``Session.sample_display``），两边因此不会各说各的。库层直接构造的会话 /
    合成夹具（``SimpleNamespace``）没有这一格 ⇒ ``None`` = 纯基础文案。
    """
    overlay = getattr(session, "skill_text_overlay", None)
    return overlay if isinstance(overlay, Mapping) else None


def _card_tag_payloads(state: Any, card_id: Any, viewer: int | None) -> list[dict[str, str]]:
    """一张**牌面可见**的牌上的标签；``label`` 取来源技能的展示名（不写死中文）。"""
    try:
        card_id = int(card_id)
    except (TypeError, ValueError):
        return []
    if card_id < 0:  # 虚拟牌从不持久存在，也就没有牌标签
        return []
    out: list[dict[str, str]] = []
    for tag in state.tags_of(card_id):
        if not tag_visible(tag.tag_type.value, viewer, face_visible=True):
            continue
        out.append(
            {
                "skill_id": tag.skill_id,
                "label": _skill_display_name(state, tag.skill_id) or tag.skill_id,
            }
        )
    return out


def _decorate_card_tags(card: Any, state: Any, viewer: int | None) -> None:
    """给一份**已确认牌面可见**的卡面 dict 补 ``tags``；没有标签不造空键。"""
    if not isinstance(card, dict) or "card_id" not in card:
        return
    tags = _card_tag_payloads(state, card.get("card_id"), viewer)
    if tags:
        card["tags"] = tags


def _decorate_snapshot_card_tags(
    payload: dict[str, Any], state: Any, viewer: int | None
) -> None:
    """快照里所有**已下发的牌面**补标签（隐藏区的牌本来就不在载荷里）。"""
    for key in ("self_hand", "discard", "processing"):
        for card in payload.get(key) or []:
            _decorate_card_tags(card, state, viewer)
    for player in payload.get("players") or []:
        for key in ("equip", "judge"):
            for card in player.get(key) or []:
                _decorate_card_tags(card, state, viewer)
        for zone in player.get("hero_zones") or []:
            for card in zone.get("cards") or []:
                _decorate_card_tags(card, state, viewer)


def _decorate_judge_product(
    card: Any, virtual: Mapping[int, Any], lookup: Mapping[int, Any]
) -> None:
    """一张**在判定区里代表转化牌**的实体牌 → 产物面（快照 / 记录两条路共用这一份）。

    判定区只装实体牌，产物在 ``state.virtual_judge`` 里（写方只有两处：
    :meth:`~sgs.engine.Engine.move_used_card_to_judge_zone` 的"转化延时锦囊落判定区"，
    与【谦逊】判定区 → 判定区的搬牌后重记）。写三组键：

    - 牌面改成**产物**的：``name`` / ``display_name`` / ``suit`` / ``rank`` / ``color``
      （花色 / 点数由 :func:`~sgs.skills.virtual.transformed_card` 继承来源牌，规则 §16.3，
      这里不另算）；
    - ``converted: True``：前端据此画「转」角标（``card-view.js:cardKind``）；
    - ``source``：**源实体牌的完整牌面**（悬停画它），无源牌 ⇒ ``None``。

    **展示事实也换成产物的**（bug-batch 2026q5 票 09b / R10）：``type`` / ``slot`` /
    ``attack_range`` / ``attribute`` / ``description``。实体牌是装备时，这五格原样留着会让
    每一个**按实体牌类型画**的读取方把【乐不思蜀】画成装备牌——
    ``card-view.js:cardCategory`` 先读 ``slot`` ⇒ 「装」朱印 + 装备顶边色，
    ``cardArtNode`` 按 ``type`` 取插图 ⇒ 诸葛连弩的图，``cardTypeLine`` 写「武器 · 范围 1」。
    用户报障「装备牌当【乐不思蜀】先出现在装备区、再到判定区」就是这一条（引擎与 live view
    都没有把牌放进装备区；票面 09 的诊断见 ``.scratch/bug-batch-2026q5/issues/09-product-first.md``）。
    判定区渲染本身**零改动**：``converted`` 仍然是唯一的"这是产物"判据，悬停仍画 ``source``。

    ``kind`` 仍描述**那张实体牌**（``normal``）：它是"身份键之外这张牌是不是虚拟牌"的
    既有读者面（`test_a_judge_zone_product_is_displayed_during_record_playback` 钉住），
    显示种类由 ``converted`` 单独回答。

    **没有映射就一个键都不加**：没有转化牌的判定区载荷逐字节不变（[G1]）。``card_id``
    不变——选面、牌标签、动画都按它认牌。
    """
    if not isinstance(card, dict) or card.get("card_id") is None:
        return
    product = virtual.get(int(card["card_id"]))
    if product is None:
        return
    face = product.model_dump(mode="json")
    card.update(
        {
            "name": face["name"],
            "display_name": card_display(product)["display_name"],
            "suit": face["suit"],
            "rank": face["rank"],
            "color": face["color"],
            "converted": True,
            # 展示事实（票 09b）：类别 / 插图 / 底行 / 描述都必须是**产物**的，
            # 否则一张方块装备牌当的【乐不思蜀】会被画成那张装备牌。
            "type": face["type"],
            "slot": face["slot"],
            "attack_range": face["attack_range"],
            "attribute": card_display(product)["attribute"],
            "description": card_display(product)["description"],
        }
    )
    sources = tuple(getattr(product, "virtual_sources", ()) or ())
    source = lookup.get(int(sources[0])) if sources else None
    card["source"] = (
        card_payload(source, lookup=lookup) if source is not None else None
    )


def _decorate_judge_products(
    payload: dict[str, Any], state: Any, lookup: Mapping[int, Any]
) -> None:
    """判定区里的**转化牌按产物显示**（qunying 票 02 §2.2）。

    引擎里 :attr:`~sgs.state.GameState.virtual_judge` 只记"判定区那张实体牌 → 产物"的映射
     （写方见 :func:`_decorate_judge_product`）；产物自己的 ``virtual_sources`` 才是
     **来源实体牌 id**（纯虚拟产物为空）。故真源就是这个映射，键的构造在
     :func:`_decorate_judge_product`（**记录**那条路读的是同一份，不复制逻辑）：
    牌面 / ``converted`` / ``source`` 三组，``card_id`` 不变。

    **只改网页载荷**（同 ``hero_tags`` / ``hand_limit`` 的口径：整份快照每帧从状态现算，
    不缓存、不新增 delta / 刷新通道）：不进 ``PlayerView`` / ``PlayerPublic``，``legal_actions``
    与记录流一个字节都不动。**身份键 ``card_id`` 不变**——选面（``publicZonePickFace`` 按
    ``card_id`` 找面内位置）、牌标签、落位动画都按它认牌。

    键只在有映射时出现：没有转化牌的判定区载荷**逐字节不变**（[G1]，既有金录像 / UI 冒烟
    依赖这一点）。``type`` / ``kind`` / ``description`` 等键仍描述那张**实体牌**（它确实是
    实体牌，"此槽显示的是产物"这一事实由 ``converted`` 单独给）。
    """
    virtual = getattr(state, "virtual_judge", None) or {}
    if not virtual:
        return
    for player in payload.get("players") or []:
        for card in player.get("judge") or []:
            _decorate_judge_product(card, virtual, lookup)


def _decorate_pending_card_tags(
    payload: dict[str, Any], state: Any, viewer: int | None
) -> None:
    """询问载荷里所有**已下发的牌面**补标签；``legal_actions`` 不碰。"""
    for entry in (payload.get("candidate_index") or {}).values():
        if isinstance(entry, dict):
            _decorate_card_tags(entry.get("card"), state, viewer)
    for slot in payload.get("slots") or []:
        if isinstance(slot, dict):
            _decorate_card_tags(slot.get("card"), state, viewer)
    for key in ("revealed", "transform_products"):
        for card in payload.get(key) or []:
            _decorate_card_tags(card, state, viewer)
    reveal = payload.get("reveal")
    if isinstance(reveal, dict):
        _decorate_card_tags(reveal.get("card"), state, viewer)
    judgment = payload.get("judgment_reveal")
    if isinstance(judgment, dict):
        _decorate_card_tags(judgment.get("card"), state, viewer)
        for card in judgment.get("cards") or []:
            _decorate_card_tags(card, state, viewer)
    harvest = payload.get("harvest")
    if isinstance(harvest, dict):
        _decorate_card_tags(harvest.get("card"), state, viewer)
        for card in harvest.get("revealed") or []:
            _decorate_card_tags(card, state, viewer)
    view = payload.get("view")
    if isinstance(view, dict):
        _decorate_snapshot_card_tags(view, state, viewer)


def _visible_card_ids(payload: Mapping[str, Any]) -> set[int]:
    """一份快照里**已经下发牌面**的牌 id（标签可见性的现成判据）。"""
    ids: set[int] = set()
    for key in ("self_hand", "discard", "processing"):
        for card in payload.get(key) or []:
            if isinstance(card, Mapping) and card.get("card_id") is not None:
                ids.add(int(card["card_id"]))
    for player in payload.get("players") or []:
        if not isinstance(player, Mapping):
            continue
        for key in ("equip", "judge"):
            for card in player.get(key) or []:
                if isinstance(card, Mapping) and card.get("card_id") is not None:
                    ids.add(int(card["card_id"]))
        for zone in player.get("hero_zones") or []:
            if not isinstance(zone, Mapping):
                continue
            for card in zone.get("cards") or []:
                if isinstance(card, Mapping) and card.get("card_id") is not None:
                    ids.add(int(card["card_id"]))
    return ids


STAGE_CAPTION_CLASSES: Final[tuple[str, ...]] = (
    "hero",
    "skill",
    "card",
    "card-fire",
    "card-thunder",
    "act",
)
"""舞台题名的**分段类名闭集**（stage-caption 票 02；跨线契约）。

与 ``narrative.NARRATIVE_SEGMENT_CLASSES`` 同姿态但**不是**同一张表：题名是牌面排版，
叙事是事件流排版，两处配色各自演进。新增一段 = 前端 ``.stage-caption .caption-<cls>``
与 ``tests/support/ui_smoke.mjs`` 的 ``captionClasses`` 同批改。
"""

_CAPTION_TARGET_MAX = 1
"""题名只在**恰好一个**目标时写出「对 X」（用户 2026-11-26 裁定：0 或多目标写「使用」）。"""


def _caption_zone(ref: Any) -> tuple[str | None, int | None]:
    """记录里的区域坐标 →（区名, 座位）；缺字段 / 形状异常一律 ``(None, None)``。"""
    if not isinstance(ref, Mapping):
        return None, None
    zone = ref.get("zone")
    seat = ref.get("seat")
    return (str(zone) if zone is not None else None, None if seat is None else int(seat))


def _seat_true_name(state: Any, heroes: Any, seat: int | None) -> str:
    """座位 → 武将**真名**（用户 2026-11-26 裁定 Q2 B）。

    真名住在 ``Hero.true_name``（``data/models.py:268``），**不从显示名剥前缀**：显示名
    「界貂蝉」剥出来的「貂蝉」有 4 名只有界版的武将没有可剥的"界"（spec §Further Notes 6）。
    取不到（无武将模式 / 老录像缺名册）⇒ ``座位N``，与叙事现有的退化写法一致。
    """
    if seat is None:
        return ""
    if state is not None:
        try:
            hero_id = state.player(int(seat)).hero
        except Exception:  # noqa: BLE001 - 座位越界按"无武将"处理，不编名字
            hero_id = None
        hero = hero_in_tables(heroes, hero_id)
        if hero is not None and hero.true_name:
            return hero.true_name
    return f"座位{int(seat)}"


def _cause_card_segment(card: Any) -> tuple[str, str] | None:
    """起因是**牌**时的（文本, 类名）：牌名走 ``display_name``，属性色沿用火 / 雷红蓝。"""
    if card is None:
        return None
    display = card_display(card)
    name = display.get("display_name") or display.get("name") or ""
    if not name:
        return None
    attribute = display.get("attribute")
    if attribute == "火焰":
        return (str(name), "card-fire")
    if attribute == "雷电":
        return (str(name), "card-thunder")
    return (str(name), "card")


def _cause_skill_segment(state: Any, skill_id: str | None) -> tuple[str, str] | None:
    """起因是**技能**时的（文本, 类名）——中文名走 ``_skill_display_name``，前端不建表。"""
    if not skill_id:
        return None
    name = _skill_display_name(state, skill_id) or skill_id
    return (str(name), "skill")


def stage_caption(
    record: Mapping[str, Any] | None,
    cause: Any = None,
    *,
    state: Any = None,
    heroes: Any = None,
) -> list[dict[str, str]] | None:
    """一条牌移动 / 亮牌 → **舞台题名**分段数组（stage-caption 票 02 的唯一生成器）。

    判据表见 ``.scratch/stage-caption/decisions.md`` §二（封闭集，13 行）。**只读事实**：
    记录里的 ``reason`` / ``from_zone`` / ``to_zone`` / ``owner`` / ``seat``，加上引擎侧
    ``StageCause``（技能实例 / 起因牌 / 目标 / 承载帧 kind——记录流里都没有这几样）。

    返回 ``[{text, cls}, …]``（``cls ∈ STAGE_CAPTION_CLASSES``），``None`` = 这一条**不出题名**
    （进手牌 / 装备区 / 判定区 / 武将牌上的移动，以及使用 / 判定牌落弃牌堆那一类"只淡出"）。
    """
    if not isinstance(record, Mapping):
        return None
    frame_kind = getattr(cause, "frame_kind", None)
    skill_id = getattr(cause, "skill_id", None)
    cause_card = getattr(cause, "card", None)
    targets = tuple(getattr(cause, "targets", ()) or ())
    delta_type = record.get("delta_type")

    if delta_type in ("card_reveal", "deck_reveal", "show"):
        return _assemble_caption(
            state=state,
            heroes=heroes,
            subject=record.get("seat"),
            verb="展示",
            skill_id=skill_id,
            cause_card=cause_card,
        )
    if delta_type != "card_move":
        return None

    reason = record.get("reason")
    from_zone, from_seat = _caption_zone(record.get("from_zone"))
    to_zone, _ = _caption_zone(record.get("to_zone"))
    owner = record.get("owner")
    owner = None if owner is None else int(owner)

    if to_zone == "processing":
        if reason == "USE":
            if frame_kind == "PLAY":
                return _assemble_caption(
                    state=state, heroes=heroes, subject=owner, verb="打出"
                )
            single = (
                targets[:_CAPTION_TARGET_MAX]
                if len(targets) <= _CAPTION_TARGET_MAX
                else ()
            )
            target = single[0] if single and single[0] != owner else None
            return _assemble_caption(
                state=state,
                heroes=heroes,
                subject=owner,
                verb="使用",
                skill_id=skill_id,
                target=target,
            )
        if reason == "JUDGE":
            return _assemble_caption(
                state=state,
                heroes=heroes,
                subject=owner,
                verb="改判" if frame_kind == "REJUDGE" else "判定",
                skill_id=skill_id,
                cause_card=None if frame_kind == "REJUDGE" else cause_card,
            )
        if reason == "PUT":
            return _assemble_caption(
                state=state,
                heroes=heroes,
                subject=owner,
                verb="亮出",
                skill_id=skill_id,
                cause_card=cause_card,
            )
        if reason == "LOSE":
            if from_zone == "judge":
                # 延时锦囊从判定区进处理区 = **它自己要判定**（`_move_judge_card_to_processing`）：
                # 主体是判定区的座位（被判定者；`owner` 这里是 `None`——判定区的牌不为任何人拥有）。
                # 题名只写「曹操判定」：**起因牌那一段属于判定牌**（下一张从牌堆亮出来的那张，
                # 用户 2026-11-26 逐字："延时类锦囊牌……改为『曹操判定』"）。
                return _assemble_caption(
                    state=state,
                    heroes=heroes,
                    subject=from_seat,
                    verb="判定",
                )
            # 扣置（背面）：用户 2026-11-26 裁定的回退案——`于吉蛊惑`（真名 + 技能名，无动词）。
            if skill_id:
                return _assemble_caption(
                    state=state, heroes=heroes, subject=owner, verb=None, skill_id=skill_id
                )
            return _assemble_caption(
                state=state, heroes=heroes, subject=owner, verb="扣置"
            )
        if reason == "PINDIAN":
            return _assemble_caption(
                state=state, heroes=heroes, subject=owner, verb="拼点"
            )
        return None

    if to_zone != "discard":
        return None

    if reason == "REFORGE":
        return _assemble_caption(
            state=state, heroes=heroes, subject=owner, verb="重铸"
        )
    if reason in ("DISCARD", "LOSE"):
        if from_seat is not None and owner is not None and from_seat != owner:
            # 拆 / 顺 / 拿走：牌从**别人的**区域离开 ⇒ 被弃置（叙事同一口径）。
            return _assemble_caption(
                state=state, heroes=heroes, subject=from_seat, verb="被弃置"
            )
        if owner is None:
            return _assemble_caption(
                state=state,
                heroes=heroes,
                subject=None,
                verb="置入弃牌堆",
                skill_id=skill_id,
            )
        # LOSE 且来源区就是本人 ⇒ 装备顶替 / 死亡清场一类：**不是**弃置（GLOSSARY「弃牌」）。
        verb = "失去装备" if reason == "LOSE" else "弃置"
        return _assemble_caption(
            state=state,
            heroes=heroes,
            subject=owner,
            verb=verb,
            skill_id=skill_id if reason == "DISCARD" else None,
        )
    if reason == "PUT":
        return _assemble_caption(
            state=state,
            heroes=heroes,
            subject=None,
            verb="置入弃牌堆",
            skill_id=skill_id,
        )
    return None


def _assemble_caption(
    *,
    state: Any,
    heroes: Any,
    subject: int | None,
    verb: str | None,
    skill_id: str | None = None,
    cause_card: Any = None,
    target: int | None = None,
) -> list[dict[str, str]] | None:
    """按（主体, 起因, 动作, 对目标）拼分段；**起因技能优先于起因牌**（用户 2026-11-26 裁定）。

    段与段之间不加空白：渲染与换行都是前端的事（中文题名靠字号与标点分词，不靠空格）。
    """
    segments: list[dict[str, str]] = []
    if subject is not None:
        name = _seat_true_name(state, heroes, subject)
        if name:
            segments.append({"text": name, "cls": "hero"})
    cause_segment = _cause_skill_segment(state, skill_id) or _cause_card_segment(cause_card)
    if cause_segment is not None:
        segments.append({"text": cause_segment[0], "cls": cause_segment[1]})
    if verb:
        target_name = (
            _seat_true_name(state, heroes, target) if target is not None else ""
        )
        if target is not None and target_name:
            segments.append({"text": "对", "cls": "act"})
            segments.append({"text": target_name, "cls": "hero"})
        else:
            segments.append({"text": verb, "cls": "act"})
    elif target is not None:
        target_name = _seat_true_name(state, heroes, target)
        if target_name:
            segments.append({"text": "对", "cls": "act"})
            segments.append({"text": target_name, "cls": "hero"})
    return segments or None


def decorate_records_captions(
    records: list[dict[str, Any]],
    causes: Iterable[Any],
    *,
    state: Any = None,
    heroes: Any = None,
) -> None:
    """给网页 ``records`` 里**牌面已下发**的牌补 ``caption``（stage-caption 票 02）。

    与 :func:`decorate_records_card_tags` 同姿态：只改网页载荷，不改牌的位置 / 数量，也不
    改记录类型；引擎记录流一个字节都不动。``caption`` **缺席** = 这一条不出题名（前端不编）。
    """
    by_seq = {int(getattr(cause, "seq", -1)): cause for cause in causes}
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "delta":
            continue
        delta_type = record.get("delta_type")
        if delta_type not in ("card_move", "card_reveal", "show"):
            continue
        cause = by_seq.get(int(record.get("seq") or -1))
        caption = stage_caption(record, cause, state=state, heroes=heroes)
        if not caption:
            continue
        if delta_type in ("card_move", "show"):
            # 一条记录可带多张牌（card_move / show）；票 02 起展示也是 ``cards``。
            for card in record.get("cards") or []:
                if isinstance(card, dict):
                    card["caption"] = caption
        else:
            card = record.get("card")
            if isinstance(card, dict):
                card["caption"] = caption


def decorate_records_designations(
    records: list[dict[str, Any]],
    engine_records: Iterable[Any],
) -> None:
    """给网页 ``records`` 里的 ``USE_DESIGNATE_TARGET`` 时机补 ``designations``（票 12）。

    借刀杀人的 A→B 线：``UseCard(targets=(A,), designations=(B,))`` 把**附带指定**只写进
    动作记录与帧私有 ``data``，时机记录本身只有 ``targets``（``journal.TimingRecord`` 不动
    ⇒ 金录像零变更，用户裁定 R13）。故这里照 :func:`decorate_records_captions` 的姿态读
    **未裁剪**的引擎记录（非本人应答的 ``action`` 在网页载荷里只剩 ``{kind, answers_seq}``，
    附带指定读不到），记住最近一条 accepted ``UseCard`` 的 ``designations``，贴在**紧随其后**
    的那条 ``USE_DESIGNATE_TARGET`` 上；嵌套的第二次使用（借刀逼出的【杀】）由它自己的动作
    记录覆盖，因此拿到的是空表而不是上一条的 B（前端据此只画两条线）。

    只改网页载荷：引擎记录流一个字节都不动，也没有第二种读取口径。
    """
    by_seq: dict[int, list[int]] = {}
    pending: tuple[int, ...] = ()
    for record in engine_records:
        kind = _action_field(record, "kind")
        if kind == "action":
            if _action_field(record, "accepted") is not True:
                continue
            action = _action_field(record, "action")
            if _action_field(action, "kind") != "UseCard":
                continue
            pending = tuple(
                int(seat) for seat in (_action_field(action, "designations") or ())
            )
        elif (
            kind == "timing"
            and _action_field(record, "timing") == "USE_DESIGNATE_TARGET"
        ):
            seq = _action_field(record, "seq")
            if isinstance(seq, int):
                by_seq[seq] = list(pending)
    if not by_seq:
        return
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("kind") != "timing":
            continue
        if record.get("timing") != "USE_DESIGNATE_TARGET":
            continue
        designations = by_seq.get(record.get("seq"))
        if designations is not None:
            record["designations"] = designations


def decorate_records_holds(records: list[dict[str, Any]]) -> None:
    """给网页 ``records`` 里的**展示 / 亮出**贴 ``hold_ms = 500 × (N + 1)``（票 07 / spec D8）。

    ``hold_ms`` 是**播放参数**，与 ``tags`` / ``caption`` / ``designations`` 同一条纪律：
    只改这一份网页载荷，不进记录流、不进引擎、不写录像——引擎 / AI 永不 sleep，播放层按
    ``hold_ms × hold_rate`` 决定"这条记录在台上停多久才处理下一条"。

    判据（唯一一份，形状判据住 :func:`sgs_web.visibility.is_reveal_move`）：

    - ``show``（火攻 1 张 / 润微牌堆顶 N 张）⇒ 停；
    - ``card_move`` 且 ``to_zone == processing`` 且 ``reason != USE``（五谷 / 涉猎 / 判定牌 /
      判定区 / 蛊惑验明 = **亮出**）⇒ 停；
    - 其余记录（含使用 / 打出的 hand → processing、牌堆 → 手牌、弃置……）**一个键都不加**。

    N = 这条记录要显示的张数：牌面已下发的照数 ``cards``；被裁成张数的（隐藏 / 扣置 /
    交换的混合移动）加 ``card_count``；【蛊惑】的声明牌面（``cards`` 全是 ``concealed``）
    本身已是全部张数，不重复相加。N = 0（没有可显示的牌）时也不贴键。

    **两条读取路径共用这一处计算**：实时视图（``serve.GameRegistry.view``）与回放
    （``replay.load_run``）。回放页因此与实时局同一个停留时长，不必在前端另算一次。
    """
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "delta":
            continue
        delta_type = record.get("delta_type")
        if delta_type != "show" and not is_reveal_move(record):
            continue
        count = _display_card_count(record)
        if count <= 0:
            continue
        record["hold_ms"] = 500 * (count + 1)


def decorate_records_swap_faces(
    records: list[dict[str, Any]],
    faces: Mapping[int, tuple[tuple[int, ...], tuple[int, ...]]],
    *,
    viewer: int | None,
    state: Any = None,
) -> None:
    """给网页 ``records`` 里的 ``hand_swap`` 贴**查看者自己的**换出 / 换入牌面（票 04 的动画）。

    ``faces`` = :attr:`sgs.engine.Engine.hand_swap_faces`（``seq -> (a 的牌, b 的牌)``，引擎
    侧只增缓冲，不进记录流）。**按查看者裁**，这是本函数存在的唯一理由：

    - ``viewer`` 是交换的 **a** ⇒ ``swap_out`` = a 交出的那几张、``swap_in`` = b 交出的那几张；
    - ``viewer`` 是 **b** ⇒ 两侧对调；
    - 其他人 / 没有查看者 ⇒ **一个键都不加**（两个方向都只能画牌背，与"不泄露"一致）。

    牌面走与手牌同一份卡面契约（``card_payload``）：前端拿 ``swap_out`` 画自己的**名牌**
    飞出、拿 ``swap_in`` 在落地那一刻把对方进来的牌翻成正面。只改这份网页载荷——引擎记录
    流一个字节都不动（``hand_swap`` 里仍然只有计数）。
    """
    if viewer is None or state is None or not faces:
        return
    seat = int(viewer)
    lookup = _card_lookup(state)
    for record in records:
        if not isinstance(record, dict) or record.get("delta_type") != "hand_swap":
            continue
        seq = record.get("seq")
        if not isinstance(seq, int):
            continue
        entry = faces.get(int(seq))
        if entry is None:
            continue
        a_cards, b_cards = entry
        if seat == record.get("a"):
            out_ids, in_ids = a_cards, b_cards
        elif seat == record.get("b"):
            out_ids, in_ids = b_cards, a_cards
        else:
            continue
        record["swap_out"] = [
            card_payload(state.card(int(card_id)), lookup=lookup) for card_id in out_ids
        ]
        record["swap_in"] = [
            card_payload(state.card(int(card_id)), lookup=lookup) for card_id in in_ids
        ]


def _display_card_count(record: Mapping[str, Any]) -> int:
    """这条记录的**显示张数**（``cards`` + 被裁成张数的 ``card_count``；声明牌面不重复加）。"""
    cards = [card for card in record.get("cards") or () if isinstance(card, Mapping)]
    declared = bool(cards) and all(card.get("concealed") is True for card in cards)
    hidden = 0
    if not declared:
        try:
            hidden = max(0, int(record.get("card_count") or 0))
        except (TypeError, ValueError):
            hidden = 0
    return len(cards) + hidden


def snapshot_processing_captions(
    cards: Iterable[dict[str, Any]],
    causes_of: Any,
    *,
    state: Any = None,
    heroes: Any = None,
) -> None:
    """给 ``snapshot.processing`` 的牌补 ``caption``（stage-caption 票 02 的快照路径）。

    刷新 / 断线重连后补出来的牌**没有产生它的那条记录**：按牌号回头问引擎
    （``Engine.stage_cause_of``），题名因此不丢。产物牌（转化 / 虚拟）按它的来源牌号回查——
    判据是 ``virtual_sources``，不是牌名。
    """
    for card in cards:
        if not isinstance(card, dict):
            continue
        ids = [card.get("card_id")]
        ids.extend(card.get("virtual_sources") or ())
        cause = None
        for card_id in ids:
            if card_id is None:
                continue
            cause = causes_of(int(card_id))
            if cause is not None:
                break
        if cause is None:
            continue
        # 快照项没有"产生它的那条记录"：用**移动本身**的形状 + 起因戳直接拼题名。
        caption = _snapshot_caption(cause, state=state, heroes=heroes)
        if caption:
            card["caption"] = caption


def _snapshot_caption(
    cause: Any, *, state: Any = None, heroes: Any = None
) -> list[dict[str, str]] | None:
    """快照补项的题名：把**起因戳合成一条最小记录**，走与增量路径**同一个**生成器。

    刷新 / 重连后补出来的牌没有产生它的那条记录，但起因戳里已经带着移动的样貌
    （``reason`` / 出入区 / 主体 / 承载帧 kind）——因此不需要第二份动词表：合成
    ``{delta_type, reason, from_zone, to_zone, owner, seat}`` 喂给 :func:`stage_caption` 即可。
    单源是这一条能成立的唯一理由（两份表迟早会漂）。
    """
    if cause is None:
        return None
    from_zone = getattr(cause, "from_zone", None)
    to_zone = getattr(cause, "to_zone", None)
    owner = getattr(cause, "owner", None)
    if from_zone is None and to_zone is None:
        # 展示（票 02 起是 ``show``）：起因戳只有主体（记录里的 ``seat``）；老档的
        # ``card_reveal`` 也走这一支（:func:`stage_caption` 两者同款）。
        record: dict[str, Any] = {"delta_type": "show", "seat": owner}
    else:
        record = {
            "delta_type": "card_move",
            "reason": getattr(cause, "reason", None),
            "from_zone": {"zone": from_zone, "seat": getattr(cause, "from_seat", None)},
            "to_zone": {"zone": to_zone},
            "owner": owner,
        }
    return stage_caption(record, cause, state=state, heroes=heroes)


def decorate_records_card_tags(
    records: list[dict[str, Any]], state: Any, viewer: int | None
) -> None:
    """给人类 ``records`` 里**已下发牌面**的牌补标签 + **判定区产物面**（只改网页载荷）。

    ``tag_add`` / ``tag_remove`` 本身仍被 :func:`visible_record` 裁掉；但一次
    ``card_move`` 可能把带标签的牌搬进手牌 / 弃牌堆，前端逐事件追加这份牌面时
    需要标签跟着牌走。这里只补 ``tags``，不改牌的位置 / 数量，也不改记录类型。

    **判定区产物**（bug-batch 票 01 / R9 / ADR-032）：同一趟里也给 ``card_move`` /
    ``card_reveal`` 中**在判定区里代表转化牌**的实体牌补 ``converted`` / 产物牌面 /
    ``source``——构造与快照的 :func:`_decorate_judge_products` **同一份**
    （:func:`_decorate_judge_product`，不复制逻辑）。此前只有快照补，回放期读的是记录流派生
    的 live view ⇒ 判定槽画源实体牌、没有「转」。真源仍是 ``state.virtual_judge``：映射已被
    清掉的牌（批末已离开判定区）这里补不到，下一次 ``commitView`` 的快照会收敛；**放置那一
    批的回放期因此是正确的**（映射随那次移动一起写下）。
    """
    virtual = getattr(state, "virtual_judge", None) or {}
    lookup = _card_lookup(state) if virtual else {}
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "delta":
            continue
        delta_type = record.get("delta_type")
        if delta_type == "card_move":
            for card in record.get("cards") or []:
                _decorate_card_tags(card, state, viewer)
                _decorate_judge_product(card, virtual, lookup)
        elif delta_type == "card_reveal":
            card = record.get("card")
            _decorate_card_tags(card, state, viewer)
            _decorate_judge_product(card, virtual, lookup)
        elif delta_type in ("show", "deck_reveal"):
            for card in record.get("cards") or []:
                _decorate_card_tags(card, state, viewer)
                _decorate_judge_product(card, virtual, lookup)


def _live_record_value(record: Any, name: str, default: Any = None) -> Any:
    """模型 / 已序列化 dict 两种形状读同一个字段。"""
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def live_tag_deltas_after(
    records: Iterable[Any],
    *,
    after: int,
    state: Any,
    snapshot: Mapping[str, Any],
    viewer: int | None,
) -> list[dict[str, Any]]:
    """把人类记录流里被裁掉的**可见牌标签增删**转成展示用的 live delta。

    只服务网页载荷的逐事件 live view（``live_deltas``），**不进入** ``records``：
    人类记录流里的 ``tag_add`` / ``tag_remove`` 保持原样裁掉。每条载荷带服务端
    从技能目录派生的 ``tag.label``，前端不建技能 id → 中文名表。

    可见性复用**快照里已经下发的牌面**：``snapshot`` 里没有的牌（他人手牌 / 牌堆）
    连 live delta 都不发；``FACE_VISIBLE`` 因此不会从这条旁路泄露牌面或标签名。
    顺序按记录 ``seq``，由前端与同批记录一起逐事件消费。
    """
    visible = _visible_card_ids(snapshot)
    out: list[dict[str, Any]] = []
    for record in records:
        if _live_record_value(record, "kind") != "delta":
            continue
        seq = _live_record_value(record, "seq")
        if not isinstance(seq, int) or seq <= after:
            continue
        delta_type = _live_record_value(record, "delta_type")
        if delta_type not in ("tag_add", "tag_remove"):
            continue
        card = _live_record_value(record, "card")
        card_id = (
            card.get("card_id")
            if isinstance(card, Mapping)
            else getattr(card, "card_id", None)
        )
        if card_id is None or int(card_id) not in visible:
            continue
        tag_type = _live_record_value(record, "tag_type")
        tag_type_value = getattr(tag_type, "value", tag_type)
        if not tag_visible(tag_type_value, viewer, face_visible=True):
            continue
        skill_id = str(_live_record_value(record, "skill_id"))
        out.append(
            {
                "kind": "delta",
                "delta_type": str(delta_type),
                "seq": int(seq),
                "card_id": int(card_id),
                "tag": {
                    "skill_id": skill_id,
                    "label": _skill_display_name(state, skill_id) or skill_id,
                },
            }
        )
    return out


def _seat_distance_bonuses(state: Any) -> dict[int, DistanceBonus]:
    """每个座位的**双向距离增减**（yijiang-2014-round2 票 26）。

    **只读现算**：直接调 :func:`sgs.effects.distance_bonus`（主体侧 / 客体侧分别结算，
    按符号分进攻马 / 防马两槽，不互相抵消），不读 ``PlayerPublic``、不写状态、不进记录流。
    座位卡读数的唯一真源就在这里——``display.seat_display`` 只是把它抄进网页载荷。
    """
    return {player.seat: distance_bonus(state, player.seat) for player in state.players}


def distance_fact_inputs(state: Any) -> tuple[Any, ...]:
    """距离读数的**廉价脏签名**：可能改变 ``DISTANCE`` 管道结果的状态位（bug-batch 票 01 / R10）。

    只回答"距离输入**可能**变了"——它不是 `distance()`、也不是 `distance_bonus()`：整桌现算
    这两样 ≈0.3 ms，这里只是逐座位读几格状态（≈10 µs 量级），`Session.sample_display` 在
    ``cadence="change"`` 那一档用它决定**要不要**现算。

    覆盖面 = 今天全部 ``ModifierPoint.DISTANCE`` 回调读到的状态位。``distance_bonus`` 的两趟
    查询各把一个座位槽换成 ``DISTANCE_NO_TARGET``，故回调只读 ``ctx.owner`` / 座位自己的事实：

    - **装备区**（坐骑 `chitu` / `jueying` 一类，``_mount_distance``）——换马 / 拿马；
    - **体力值**（界【义从】②的 ``hp <= 2`` 阈值）；
    - **遗物栏**（PvE 的「距离 −1」，``_distance_shortened``）；
    - **本回合用过的牌花色序**（【奔袭】①的 X = 本回合已用牌数，读 ``turn_card_suits``）；
    - 两条本回合计数位（【奇谋】``qimou_distance_x`` / 界【奔袭】``jie_benxi_x``）；
    - **存活**（座位环 / 距离下限的前提）；
    - **解析出来的实例集合**（获得 / 失去技能、化身换技、牌标签载体带进来的修饰器）。

    新增一条 ``DISTANCE`` 回调读到**别的**状态位时，把它加进这里，否则那条读数会漏刷一次
    （`tests/test_web.py::test_the_distance_bonus_fact_lands_on_the_record_that_changed_it`
    钉的是换马这一条；`tests/test_web.py` 的 `test_every_distance_modifier_only_indexes_its_own_owner`
    是同一组回调的静态闸门）。
    """
    return (
        tuple(
            (
                player.seat,
                bool(player.alive),
                int(player.hp),
                tuple(int(card_id) for card_id in player.equip),
                tuple(player.relics),
                tuple(player.turn_card_suits),
                int(player.qimou_distance_x),
                int(player.jie_benxi_x),
            )
            for player in state.players
        ),
        tuple(
            (int(instance.owner), str(instance.skill_id))
            for instance in resolve_instances(state)
        ),
    )


_DISTANCE_FACT_KEY: Final[str] = "distance_bonus"
"""按变化采样的那一条显示事实（脏签名只在 `Session.sample_display` 里比对）。"""


def _distance_fact_signature(session: Session) -> tuple[Any, ...]:
    """距离表的**廉价脏签名**（整桌距离输入，≈10 µs；变了才现算整张表）。"""
    return distance_fact_inputs(session.engine.state)


def _skills_fact(session: Session, seat: int, shared: dict[str, Any] | None = None) -> Any:
    """人类座位的**技能清单**（视为拥有的派生技能随体力 / 来源状态增减的那一格）。

    **不**在每步采样里白付 `build_skills`（≈3.3 ms）：它只在
    :func:`_skills_fact_signature` 变了之后才被调用一次（见 `PayloadKey.signature`）。
    """
    del shared
    return build_skills(session, seat)


def _skills_fact_signature(session: Session) -> tuple[tuple[str, bool], ...]:
    """本人技能清单的**三态**：``[(skill_id, 是否失效), …]``（≈20 µs；解析是内容键缓存）。

    它回答的是 `build_skills` 里**前端拼不出来**的那几格变没变，而不是"派生技能变没变"：
    派生的增减（视为拥有随体力 / 来源状态出现）与**效力的增减**（`Player.suppressed_skills`
    的增删，含回合末到期清理）都没有"技能清单变了吗"的 delta——`skill_suppress` 是**批首
    装终态**那一档（`session.js:adoptSkillLists`），批内这一步只有这条 fact 能把新值送到
    前端。旧签名只回答"本人**派生**技能 id 集变了吗" ⇒ 【铁骑】失效在批内既不出现、
    回合末解除了也不消失（用户 2026-12-16 实机报障：红色禁止图标留到下一次响应）。

    判据与 `build_skills` **同源**：解析两次（含 / 不含失效）再作差 = 那一格 ``state``。
    非失效的增删（`skill_gain` / `skill_lose`）本来就走 delta 通道，这里顺带也覆盖它们
    ——同一次重建、不多花成本，且"清单变没变"从此只有一个答案。

    **等级 / 觉醒 / 限定已用不进这个签名**（skill-detail-ux 票 03）：那三格由
    :func:`_skill_dynamics_fact` 的**每步**事实（``skills.dynamics``）覆盖——这里若也认它们，
    等于每变一次 level 就重算整份 `build_skills`（票面成本红线）。两个答案不冲突：签名变 ⇒
    这里重发的整份清单是**当时现算**的（带当时的 level / awakened / limited_used），不会把
    新值盖成旧值；签名不变的那几拍由 `skills.dynamics` 逐格写回。
    """
    state = session.engine.state
    seat = int(session.human_seat)
    resolved = {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == seat
    }
    return tuple(
        sorted(
            (instance.skill_id, instance.skill_id not in resolved)
            for instance in resolve_instances(state, include_suppressed=True)
            if instance.owner == seat
        )
    )


def visible_snapshot(session: Session) -> dict[str, Any]:
    """人类座位的**玩家视角**快照（每次现算、不缓存）。

    这是 ``tests/test_web.py`` 的"不泄露"判据盯住的那个对象：对手只有 ``hand_count``、
    身份只出现"本人 / 主公 / 已阵亡 / ``identity_visible`` 为真"四种可见情形、牌堆只有
    数量无顺序。``hand_limit``（票 09 的手牌读数上限）也在这里，但它是**允许字段**：
    只由公开事实派生，与 ``hand_count`` 同级，不含隐藏牌面信息。``sealed_zones``
    （lei 票 05 的被废除区域）也是**允许字段**：它是公开区事实（谁的哪个区被废除了），
    取值原样取自 ``PlayerPublic``，界面据此画红色禁止角标。
    """
    state = session.engine.state
    view = project(
        state,
        session.human_seat,
        # 票 12：处理区里**扣置**进去的牌（交换 / 蛊惑）由引擎按移动形状维护；
        # 舞台据此不给牌面（蛊惑的"声明牌名"另有 `concealed` 一档，优先于本档）。
        concealed_processing=getattr(session.engine, "processing_concealed", ()),
    )
    payload = view.model_dump(mode="json")
    # U1-04 展示契约：牌面色 / 属性 / 种类 / 来源牌 + 座位身份标签。派生在 display.py，
    # 投影只负责"哪些可见"；下发的仍然是**同一份可见快照**，不新增真源。
    # U1-02：武将块要名称 / 势力，引擎只给 id —— 武将表由接入层传进去，界面不自己翻。
    lookup = _card_lookup(state)
    decorate_snapshot(
        payload,
        view.players,
        lookup=lookup,
        heroes=load_hero_tables(session.pack.pack_id),
        virtual_cards=_active_virtual_cards(session.engine),
        # UI1/UI2：验明之前的【蛊惑】扣置牌**不给牌面**（处理区是全局公开区，这里按
        # "它不是公开事实"处理），舞台改画**声明的牌名**。
        concealed=concealed_guohuo_cards(session.engine),
        # 票 12：交换 / 扣置进处理区的牌同样不给牌面——`PlayerView.processing_concealed`
        # 是引擎侧按移动形状维护的同一份事实；蛊惑的"声明牌名"优先（上面那条先判）。
        concealed_processing=view.processing_concealed,
        # 票 26：座位卡的全局距离增减（现算、只读；0 时前端不画节点）。
        distance_bonuses=_seat_distance_bonuses(state),
        # M7 票 23：剧本战斗的三处显示（友 / 敌、模板名、副本全局技能标签）由 header 里的
        # `PveConfig` 派生；身份局传 None，座位载荷与引入前逐字同形。
        pve=_session_pve(session),
    )
    # U1-06：武将详情对**任意**座位可开，故每个座位都带一份只读技能清单
    # （武将牌 + 装备区 + 虚拟装备）。它与顶层的 `skills`（可操作清单）不同源：
    # 顶层带 `available` / `ui.convert_sources`，读的是**查看者当前询问与手牌**。
    # skill-display 票 01：登记表标签**每帧算一次**（`resolve_instances` 只解析一次），
    # 再逐座位下发——不在座位环里重复解析，也不让每条标签各读一遍存活实例。
    # stage-caption 票 02：舞台题名的**快照路径**——刷新 / 断线重连后由
    # `snapshot.processing` 补出来的牌没有产生它的那条记录，按牌号回问引擎。
    snapshot_processing_captions(
        payload.get("processing") or (),
        session.engine.stage_cause_of,
        state=state,
        heroes=load_hero_tables(session.pack.pack_id),
    )
    badge_tags = _badge_tags(state)
    for player_payload, player in zip(payload["players"], view.players, strict=True):
        player_payload["skills"] = seat_skill_display(session, player.seat)
        # M6 票 19 / 用户口径：武将牌上的牌区——**标签全体可见、牌只给宿主**；
        # 未登记区同一默认（标签退回技能 id），可见性只在服务端裁。
        player_payload["hero_zones"] = seat_hero_zones(
            session, player.seat, viewer=session.human_seat
        )
        # feng-simayi 票 02：牌堆顶的**自见**组件（武将块一行 + 额外手牌区）。与 hero_zones
        # 同姿态：可见性只在服务端裁（非持有者拿 null，牌面根本不下发）。
        player_payload["deck_top"] = seat_deck_top(
            session, player.seat, viewer=session.human_seat
        )
        # bingshi-shi-lusu 票 02：借来的手牌（附随技能的持有者如手牌般使用 / 打出**来源座位**
        # 的手牌）。与 deck_top 同一自见姿态：非持有者拿 null，牌面根本不下发。
        player_payload["borrowed_hand"] = seat_borrowed_hand(
            session, player.seat, viewer=session.human_seat
        )
        # B：武将块上的状态标签（手牌上限加式 + 登记表产物）。纯网页显示字段，不进 PlayerView。
        player_payload["hero_tags"] = seat_hero_tags(
            state, player.seat, badges=badge_tags.get(int(player.seat), ())
        )
        # zhugejin-sp-mou 票 00：蓄力点「X/Y」——上限是派生量（存活蓄力技的 sum(y)），
        # 没有蓄力技时给 None（前端不画那格）。与 `hand_limit` 同姿态只补进网页载荷。
        player_payload["charge"] = _charge_fact(session, player.seat, {})
        # 票 09：手牌读数「手牌：张数/上限」。上限是**派生量**（体力值 → 替换链 → 加式），
        # 前端不自己算（那会是第二份真源）⇒ 与 `hero_tags` 同姿态只补进**网页载荷**：
        # 不进 `PlayerPublic` / `PlayerView`（AI 读面要登记读点表，记录流也不该多字节）。
        player_payload["hand_limit"] = hand_limit(state, state.player(player.seat))
        # lei 票 05：被废除（封印）的区域。`PlayerPublic.sealed_zones` 是**公开事实**但
        # `exclude=True`（不进记录流）⇒ 与 `hero_zones` / `hand_limit` 同姿态在这里补进
        # 网页载荷；值**原样**取自投影（不重算、不另造名单），座位卡据此叠红色禁止角标。
        player_payload["sealed_zones"] = list(player.sealed_zones)
        # homebrew-voice-awakened 票 03：这张武将牌本局觉醒过没有（明置事实）。与 `hand_limit`
        # 同姿态只补进网页载荷——阵亡台词按它选 `觉醒前` / `觉醒后`，不拿"势力是不是蜀"或
        # `skills[].awakened`（后者只在技能 delta 时刷新，觉醒不增删技能 ⇒ 回放期会是旧值）去猜。
        player_payload["awakened"] = _awakened_fact(session, player.seat, {})
    # 终局亮身份（用户 2026-11-23 直接提）：身份在对局期是隐藏信息，**引擎 `finished` 之后**
    # 才补进这份网页载荷——`project()` 的可见性、记录流与 `identity_deal` / `identity_reveal`
    # 的逐条亮身份一字不动（47 条金录像与回放因此零字节变化），局中仍然一个未知座位都不露。
    # 座位卡的身份徽标本来就按 `identity` 渲染，故这一条**前端零改动**；标签与既有那条同源
    # （`display.identity_label`：身份局四值 + PvE 友 / 敌 + 斗地主变体的 民 / 主），不另抄
    # 一份中文映射——**斗地主变体也要罩**（doudizhu 票 10 / spec §2.6）：这一支在 PvE 终局
    # 同样生效，若只查 `IDENTITY_LABELS` 会把活牌桌的 主 / 民 在终局闪回 友 / 敌。
    if getattr(session.engine, "finished", False):
        pve = _session_pve(session)
        for player_payload, engine_player in zip(
            payload["players"], state.players, strict=True
        ):
            identity = engine_player.identity
            player_payload["identity"] = (
                None if identity is None else getattr(identity, "value", identity)
            )
            # 查不到（未知身份）就**不动**已有的标签（fail-soft：不把已有标签抹成 None）。
            label = identity_label(identity, pve)
            if label is not None:
                player_payload["identity_label"] = label
    # qunying 票 02：判定区里的**转化牌按产物显示**（每帧从 `state.virtual_judge` 现算，
    # 与 `hero_tags` 同姿态只补进网页载荷；没有转化牌的座位一个键都不加）。
    _decorate_judge_products(payload, state, lookup)
    # 牌面标签：只给**已下发的牌面**补 tags；隐藏区的牌不在载荷里，故连标签也没有。
    _decorate_snapshot_card_tags(payload, state, session.human_seat)
    # M6 票 19：顶栏的轮次 / 额外回合提示。轮次自票 11 起是引擎事实（额外回合不推进
    # 自然指针），但 ``PlayerView`` 里**没有**它——加进去会改 47 条金录像的记录字节
    # （票 11 已核）。故与技能清单同姿态：只在本函数里补进**网页载荷**，记录流不动。
    payload["round"] = int(state.round)
    payload["turn_extra"] = bool(state.turn_extra)
    # M7 票 23：**只读遗物列表**（本票唯一的投影增量）。`Player.relics` 是公开事实但
    # `PlayerView` 里没有它（AI 读面不许长行、记录流也不该多字节），故与 `round` 同姿态
    # 只补进网页载荷；名字走既有的 `_skill_display_name`（查不到原样印 id，不编名字）。
    payload["relics"] = _relic_display(state, session.human_seat)
    return payload


def _session_pve(session: Any) -> PveConfig | None:
    """会话的 PvE 配置（header 里的 ``RuleConfig.pve``）；没有会话配置 ⇒ ``None``。

    合成会话（单测里的 ``SimpleNamespace(engine=..., human_seat=..., pack=...)``）没有
    ``rule_config``：与身份局同形——三处显示全空。这是 fail-closed 的缺省，不是按模式猜。
    """
    return getattr(getattr(session, "rule_config", None), "pve", None)


def _relic_display(state: Any, seat: int) -> list[dict[str, Any]]:
    """人类座位的**遗物栏**（M7 票 23）：只读显示行 ``[{id, name}]``。

    ``Player.relics`` 是开局由 ``PveConfig.grants`` 写进座位的**公开事实**（票 09；遗物就是
    技能，但住独立遗物栏），引擎状态里一直有它、网页载荷此前没有通道。这里只读、不派发
    任何写入；标准局 / 没有遗物的座位给空表（不是 ``None``——"没有遗物"是一个显示事实）。

    名字复用 :func:`_skill_display_name`（``equip.<牌名 id>`` 取牌名、武将技能取中文名），
    它查不到时返回 ``None`` ⇒ 原样印 id（弹窗 / 棋盘那一侧同一条兜底）。
    """
    player = state.player(seat)
    return [
        {"id": relic, "name": _skill_display_name(state, relic) or relic}
        for relic in player.relics
    ]


_SETUP_EMPTY_ZONES: tuple[str, ...] = ("equip", "judge", "hero_zones")
"""开局底稿里**必然空着**的牌区键（座位载荷里三者的形状都是列表）。"""


def setup_snapshot(session: Session) -> dict[str, Any]:
    """**开局底稿**：发牌前那一帧的权威快照（table-ux-overhaul 票 14 / spec §2 Q7）。

    为什么需要它：建局响应止于"游戏开始时"（``Session.drive`` 的 L0 边界），前端要逐条
    从**发牌前**演起。此前这份骨架是前端从 post-init 快照**倒推**出来的
    （``session.js:openingLiveView`` 把 ``hp`` 写成 ``hp_max ?? hp``、``hp_max`` / ``armor``
    / ``markers`` 原样继承）——载荷只给终值，界面就只能从记录猜规则。现在改成服务端下发：
    底稿里的每一个字都由引擎状态导出，前端只显示。

    **调用时机是契约的一半**：只能在 ``_start``（``GAME_START`` 派发）**之前**调。此刻
    ``engine.state`` 是 ``build_initial`` 的产物——座位 / 武将 / 技能 / 体力上限 / 护甲 /
    标记都是开局事实，而「游戏开始时」的钩子（【天成】改上限、摸牌）**还没跑**。
    ``Session.__init__`` 因此在 ``drive()`` 之前把它冻结成 ``Session.setup``。

    与 :func:`visible_snapshot` 同一份过滤口径（座位 / 武将 / 技能 / 标记 / 手牌上限 /
    封印区都直接读它），只把"发牌前还没发生"的那几格按住：

    - ``hand_count = 0`` 与 ``self_hand = []``：起始手牌是这条记录流的第一批 ``card_move``
      演的，底稿必须从"一张都没有"起；
    - ``hp = hp_max``：发牌前满体力。**不读此刻的 ``hp``**——它只是碰巧也满；
    - ``identity / identity_label = None``：身份由 ``identity_deal`` 逐条亮（本人 / 主公
      可见、其余 ``null``，与 :func:`~sgs.state.project` 的可见性同源）。底稿先给 = t0
      就把全场身份摆上桌，那才是泄露；
    - ``deck_count = 0``：牌堆张数由第一条 ``deck_shuffle`` 记录写回（``applyLiveDelta``
      的 ``from_zone = null`` 分支）；
    - ``discard`` / ``processing`` / 三个牌区 / ``phase`` / ``turn_seat`` / ``turn_extra``：
      发牌前一律空 / 假（无身份局与身份局同形）；
    - ``round = 1``：``_start`` 之前引擎的 ``state.round`` 还是 0（它由 ``_start`` 写 1），
      而底稿是"第一轮即将开始"那一帧——写 1，与随后第一条 ``turn_change`` 一致。

    **不进记录流**（不是 ``JournalRecord``，不是 delta），只随 ``after < 0`` 的那份视图下发；
    回放（记录流单独喂引擎）因此逐字节不受影响。
    """
    snapshot = visible_snapshot(session)
    for player in snapshot["players"]:
        player["hand_count"] = 0
        player["hp"] = player["hp_max"]
        player["identity"] = None
        player["identity_label"] = None
        for zone in _SETUP_EMPTY_ZONES:
            player[zone] = []
    snapshot["self_hand"] = []
    snapshot["discard"] = []
    snapshot["processing"] = []
    snapshot["deck_count"] = 0
    snapshot["phase"] = None
    snapshot["turn_seat"] = None
    snapshot["turn_extra"] = False
    snapshot["round"] = 1
    return snapshot


def seat_hero_zones(
    session: Session, seat: int, *, viewer: int | None
) -> list[dict[str, Any]]:
    """一个座位**武将牌上的牌区**（M6 票 19 / spec §区域；2026-10 用户口径修订）。

    口径：

    - 区键 = （座位, 技能实例）。座位 = 武将牌的主人（**可跨座位**：牌可以扣在别人身上），
      技能实例 = 放置技能的持有者 + 技能 id；`Player.hero_cards` 的键已经是规范文本。
    - **标签全体可见**：每个非空区都下发 ``skill_id`` / ``skill_name`` / ``owner``；
      未登记区没有中文名时退回 ``skill_id``（fail-visible，不猜名字）。
    - **牌默认只有宿主可见**：``cards`` 只在 ``viewer == seat``（宿主）或 ``viewer is None``
      （全知通道）时填；非宿主拿到空数组——不是把牌发给客户端再用 CSS 藏。
    - **公开的手牌等价区是那条默认的唯一开口**（Q5A / Q7 = B；星甘宁票 02）：声明了
      ``hand_equivalent_zone`` 的技能开的区，非宿主也拿得到 ``cards``。判据只有一处
      :func:`sgs.skills.is_public_hero_zone`（静态声明事实），**不读**
      ``PlacementDecl.visibility``——界陆逊【谦逊】的数据里写着 ``public``，但它没有声明
      手牌等价 ⇒ 仍只给宿主（``test_qianxun_zone_stays_host_only`` 钉住这条反面）。
    - ``hand_equivalent: true`` 只为**声明过的区**下发（前端据此把它画进额外手牌区）；它是
      服务端结论的原样转发，不是第二份判据。其余区不带这个键。
    - **只画有牌的区**：空区在引擎里是合法且被保留的（规则 15.2：失去技能不影响区），
      但界面不需要一行空框。
    - 牌面走**同一份卡面契约**（``display.card_payload``）：牌名 / 属性 / 描述与别处一致。
    - 这些牌不在手牌区，故公开的 ``hand_count`` 不因它们变化（票面验收）。
    """
    state = session.engine.state
    player = state.player(seat)
    lookup = _card_lookup(state)
    host_view = viewer is None or int(viewer) == int(seat)
    out: list[dict[str, Any]] = []
    for zone in player.hero_cards.values():
        if not zone.cards:
            continue
        public_zone = is_public_hero_zone(zone.skill_id)
        cards: list[dict[str, Any]] = []
        if host_view or public_zone:
            for card_id in zone.cards:
                try:
                    card = state.card(card_id)
                except (KeyError, IndexError):  # pragma: no cover - 牌守恒由引擎保证
                    continue
                card_payload_dict = card_payload(card, lookup=lookup)
                _decorate_card_tags(card_payload_dict, state, viewer)
                cards.append(card_payload_dict)
        entry: dict[str, Any] = {
            "skill_id": zone.skill_id,
            "skill_name": (
                _skill_display_name(state, zone.skill_id) or zone.skill_id
            ),
            "owner": int(zone.owner),
            "count": len(zone.cards),
            "cards": cards,
        }
        if public_zone:
            entry["hand_equivalent"] = True
        out.append(entry)
    return out


def seat_deck_top(
    session: Session, seat: int, *, viewer: int | None
) -> dict[str, Any] | None:
    """一个座位**对我可见的牌堆顶**（feng-simayi 票 02；自见组件，与「舌剑」公开标签不同）。

    口径（用户 2026-12-07 Q2 / Q22 签字）：

    - **只发给持有者**：``viewer != seat`` ⇒ ``None``（键仍下发、值为 ``null``——前端据此
      不画；不是"发过去再用 CSS 藏"，牌面根本不出服务端）。
    - 形状与 :func:`seat_hero_zones` 的区条目同构（``skill_id`` / ``skill_name`` / ``count`` /
      ``cards`` / ``hand_equivalent``），前端因此复用同一套行 / 悬停预览 / 额外手牌区渲染；
    - ``hand_equivalent`` 只在**可用张数 > 0** 时为真（一级只有"看得见"，不进额外手牌区）；
    - 牌面走同一份 :func:`card_payload` 契约（牌名 / 花色点数 / 描述）；
    - 牌堆空 / 没有载体 ⇒ ``None``（不画一行空框）。
    """
    if viewer is not None and int(viewer) != int(seat):
        return None
    state = session.engine.state
    cards = deck_top_cards(state, seat)
    if not cards:
        return None
    playable = len(deck_top_playable_cards(state, seat))
    skill_id = ""
    for instance in resolve_instances(state):
        if instance.owner != seat:
            continue
        if getattr(instance.definition, "deck_top", None) is None:
            continue
        skill_id = instance.skill_id
        break
    if not skill_id:
        return None
    lookup = _card_lookup(state)
    faces: list[dict[str, Any]] = []
    for card_id in cards:
        try:
            card = state.card(card_id)
        except (KeyError, IndexError):  # pragma: no cover - 牌守恒由引擎保证
            continue
        payload = card_payload(card, lookup=lookup)
        _decorate_card_tags(payload, state, viewer)
        faces.append(payload)
    entry: dict[str, Any] = {
        "skill_id": skill_id,
        "skill_name": _skill_display_name(state, skill_id) or skill_id,
        "count": len(cards),
        "cards": faces,
    }
    if playable > 0:
        entry["hand_equivalent"] = True
    return entry


def seat_borrowed_hand(
    session: Session, seat: int, *, viewer: int | None
) -> list[dict[str, Any]] | None:
    """一个座位**能如手牌般使用 / 打出**的别的座位的手牌（bingshi-shi-lusu 票 02；自见组件）。

    口径（用户 2026-12-11 签的「可做成鹰视那样的额外手牌区」）：

    - **只发给持有者**：``viewer != seat`` ⇒ ``None``（键仍下发、值为 ``null``——前端据此
      不画；牌面根本不出服务端）。与 :func:`seat_deck_top` 同一姿态；
    - **逐来源一条**（列表）：每条的 ``source`` = 来源座位、``skill_id`` / ``skill_name`` =
      开口的附随技能（显示名取**来源技能**，与 01 的 ``seat_skill_display`` 同一口径）、
      ``count`` / ``cards`` 与 ``hero_zones`` / ``deck_top`` 同构，前端因此复用同一套
      额外手牌区渲染；``hand_equivalent`` 恒真（这些牌本来就是"如手牌般"的来源）；
    - 牌面走同一份 :func:`card_payload` 契约；
    - 没有载体 / 来源手牌空 ⇒ ``None``（不画一行空框）。

    分组唯一真源 = :func:`~sgs.effects.borrowed_hand_groups`（存活实例 + 来源存活 + 去重）：
    本函数只把牌 id 换成牌面，不另写一份"谁能借"的判据。
    """
    if viewer is not None and int(viewer) != int(seat):
        return None
    state = session.engine.state
    groups = borrowed_hand_groups(state, seat)
    if not groups:
        return None
    lookup = _card_lookup(state)
    entries: list[dict[str, Any]] = []
    for source, skill_id, source_skill_id, card_ids in groups:
        faces: list[dict[str, Any]] = []
        for card_id in card_ids:
            try:
                card = state.card(card_id)
            except (KeyError, IndexError):  # pragma: no cover - 牌守恒由引擎保证
                continue
            payload = card_payload(card, lookup=lookup)
            _decorate_card_tags(payload, state, viewer)
            faces.append(payload)
        if not faces:  # pragma: no cover - 分组本身已经过滤空组
            continue
        # 显示名取**来源技能**（与 01 的 `seat_skill_display` / `build_skills` 同一口径）；
        # 来源座位名一并下发，前端标签直接拼「技能名·来源武将」，不必自己翻武将表。
        display_id = source_skill_id or skill_id
        entries.append(
            {
                "skill_id": skill_id,
                "skill_name": _skill_display_name(state, display_id) or display_id,
                "source": int(source),
                "source_name": _seat_name(state, int(source)),
                "count": len(faces),
                "cards": faces,
                "hand_equivalent": True,
            }
        )
    return entries or None


def _jijiang_mou_skip_badges(
    state: Any, instances: Iterable[Any]
) -> dict[int, dict[str, Any]]:
    """谋刘备【激将】选项 2 的座位标签（**整桌一次**）：哪些座位欠着一次出牌阶段跳过。

    用户 Q9 要的组件，画在**被令的那个座位**上（不在刘备自己头上）。判据一字不改地取技能
    侧的座位位段（:func:`~sgs.skills.hero_mou_gong_zhi.jijiang_mou_pending_seats_of`），
    投影不按技能名猜、也不自己存一份。**载荷只有** ``{"tag": "skip_play_phase",
    "label": "跳过出牌阶段"}``（布尔类状态只写一句话，不带 ``parts``）；没有欠账 ⇒ 空表
    ⇒ 一条不画。

    这一档叫 ``BadgeScope.TABLE``，因为它回答的是**整桌的一个问句**（"哪些座位欠着"），
    而不是每座位一个问句：``instances`` 由 :func:`_badge_tags` 已经解析好（每个存活持有者
    一条），所以每次采样只读一遍位段、只算一遍 ``instance_key``。旧写法是 ``ANY_SEAT`` +
    构造器里"遍历全部座位各问一次"——8 座位 × 8 候选持有者 = 每采样 64 次全桌实例解析，
    哪怕本局根本没人拥有【激将】（8 人局实测 66 次/采样，占一次采样解析数的 97%）。

    **不能改成 ``SELF``**：那档把标签画在**持有者自己**的座位上，被令的角色就看不见它了；
    位段是唯一判据，持有者只是"从谁身上读位段"。同一个座位被两个持有者各欠一次也仍然只画
    一条（``setdefault``：标签是布尔事实，不是计数）。
    """
    out: dict[int, dict[str, Any]] = {}
    for instance in instances:
        for seat in jijiang_mou_pending_seats_of(state, instance):
            out.setdefault(int(seat), {"tag": "skip_play_phase", "label": "跳过出牌阶段"})
    return out


_ZHANGWU_COLOUR_LABELS = {"black": "黑", "red": "红"}
_ZHANGWU_PRODUCT_LABELS = {"black": "雷【杀】", "red": "火【杀】"}


def _zhangwu_slash_count_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """谋刘备【章武】② 的「出【杀】次数永久+N」（mou-gong-zhi-mouliubei 票 03 / 用户 Q11 + Q7ⓐ）。

    判据取**技能侧计数**（:func:`~sgs.skills.hero_mou_gong_zhi.zhangwu_slash_count`），投影
    不按技能名猜、也不自己存一份。N = 0 ⇒ ``None``（不画；与「攻击距离永久+N」同姿态），
    `SELF` 档的实例闸兜住"失去章武"。
    """
    bonus = zhangwu_slash_count(state, seat)
    if bonus <= 0:
        return None
    return {"tag": "zhangwu_slash_count", "label": f"出【杀】次数永久+{bonus}"}


def _zhangwu_colour_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """谋刘备【章武】② 的颜色句：**已锁成【杀】的颜色**（用户 Q7ⓐ：要组件）。

    一个都没选过 ⇒ ``None``；两色都选过 ⇒ 一句里并列两段（各自 = 该色手牌能当成的【杀】）。
    颜色可重复选（用户 Q6），但标签只表达"选过的颜色"（重复选不改变这一句）。
    """
    colours = zhangwu_colours(state, seat)
    if not colours:
        return None
    parts = [
        f"{_ZHANGWU_COLOUR_LABELS[colour]}手牌→{_ZHANGWU_PRODUCT_LABELS[colour]}"
        for colour in ("black", "red")
        if colour in colours
    ]
    return {"tag": "zhangwu_colour", "label": "章武：" + "/".join(parts)}


def _luoyi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【裸衣】的座位标签（skill-display 票 01 的**迁移产物**；标准 / 界两版共用一份）。
    判据一字不改地取既有读口——``Player.luoyi_active``（标准版："本回合"，回合末清）或
    ``Player.luoyi_until_next_turn``（界版："直到你的下个回合开始"）——两个作用域字段同一条
    标签；不给【杀】/【决斗】逐张画"伤害+1"。

    **载荷一字不改**：``{"tag": "luoyi", "label": "裸衣"}``，没有 ``parts``（不需要逐段上色，
    按 Q14″A 只在要上色时才带它）。
    """
    player = state.player(seat)
    if not (
        getattr(player, "luoyi_active", False)
        or getattr(player, "luoyi_until_next_turn", False)
    ):
        return None
    return {"tag": "luoyi", "label": "裸衣"}


def _zhichi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """陈宫【智迟】的座位标签（yijiang-2011-chengong-masu 票 01；用户点名要组件）。

    判据一字不改地取引擎座位字段 ``Player.zhichi_active``（"本回合【杀】/普通锦囊对它
    无效"是否生效；写入 = 【智迟】的伤害后强制钩子，清理 = 回合末 ``_clear_turn_effects``）。
    投影**只取不判**、不按技能名猜。**载荷只有** ``{"tag": "zhichi", "label": "智迟"}``
    （布尔类状态按 Q7⑥ 只写技能名、不带 ``parts``）；未生效 ⇒ ``None`` ⇒ 整条不画，
    "失去 / 失效"由 ``BadgeScope.SELF`` 的实例闸兜住。
    """
    if not getattr(state.player(seat), "zhichi_active", False):
        return None
    return {"tag": "zhichi", "label": "智迟"}


def _wuyi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """势赵云【武翊】的座位标签 = **本局从手牌使用 / 打出的基本牌牌名数**（bingshi-jie 票 01）。

    用户原话（2026-11，逐字）：「需要一个组件，显示（武翊X），X为拥有此技能后从手牌使用
    或打出的基本牌名称数」。判据一字不改地取既有读口 ``Player.wuyi_names``（技能层自己的
    计数钩子写的座位事实；去重、整局累计、属性【杀】并入【杀】，见 `models.py` 的字段注）。
    投影**不数数**、不按技能 id 猜。

    **X = 0 也返回**——与【勤政】同一条 fail-closed 例外：它是玩家要看的分母（"还差几个
    牌名"到第 2/3/4 档）。

    **载荷只有 ``{"tag", "label"}``**：纯数字、没有逐段上色的需求 ⇒ 不带 ``parts``。
    """
    return {
        "tag": "wuyi",
        "label": f"武翊 {len(state.player(seat).wuyi_names)}",
    }


def _qinzheng_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """骆统【勤政】的座位标签 = **本局**「使用 / 打出」张数（skill-display 票 03）。

    判据一字不改地取既有读口 ``Player.used_or_played_ever``（框架票 03 的框架件：两个写点
    :meth:`sgs.engine.Engine.start_use` / :meth:`sgs.engine.Engine.play_card` 互斥 ⇒ 一次
    动作恰好 +1；作用域 = 整局、没有复位点）。投影**不数数**、不按技能 id 猜。

    **X = 0 也返回**——spec §4 的 fail-closed **唯一例外**：它是玩家全程要看见的分母
    （"还差几张"到下一个 3 / 5 / 8 档），故这里没有"值不存在"的判据。

    **载荷只有 ``{"tag", "label"}``**：纯数字、没有逐段上色的需求 ⇒ 不带 ``parts``
    （Q14″A：只有需要上色时才出现）。
    """
    return {
        "tag": "qinzheng",
        "label": f"勤政 {state.player(seat).used_or_played_ever}",
    }


def _longyuan_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """赵统赵广【龙渊】的座位标签 = 本局已发动【翊赞】的次数（N/3；升级后「已觉醒」）。

    用户 2026-12-12 签 Q4（「龙渊：N/3」，升级后「已觉醒」）。唯一读口 = 技能侧
    :func:`sgs.skills.yizan_activation_count`（饱和 3 的 per-instance 位段）+ 等级读口
    :func:`sgs.skills.skill_level`；投影**不数数、不按技能 id 猜**。

    **N = 0 也返回**——与【勤政】/【武翊】/【缮甲】同一条 fail-closed 例外：它是玩家要看的
    分母（「还差几次觉醒」）。载荷只有 ``{"tag", "label"}``：纯数字、无逐段上色需求。
    """
    level = int(skill_level(state, seat, YIZAN))
    if level >= 2:
        return {"tag": "longyuan", "label": "龙渊：已觉醒"}
    return {
        "tag": "longyuan",
        "label": f"龙渊：{min(3, yizan_activation_count(state, seat))}/3",
    }


def _chengzhang_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """界曹植【成章】的座位标签 = **本局**「造成 + 受到」的伤害点数之和（「成章：N」）。

    用户 2026-12-16 G10 点名要这个组件（票 02 §3）。唯一读口 = ``Player.caozhi_damage_points``
    （【成章】自己的两条簿记钩子累加，`sgs.skills.hero_yijiang_2011`），投影**不数数**、
    不按技能 id 猜，也不在觉醒前后换文案（觉醒前后都常驻显示进度）。

    **N = 0 也返回**——与【勤政】/【武翊】/【龙渊】/【缮甲】同一条 fail-closed 例外：
    它是玩家要看的进度分母（「还差几点觉醒」）。载荷只有 ``{"tag", "label"}``。
    """
    return {
        "tag": "chengzhang",
        "label": f"成章：{int(state.player(seat).caozhi_damage_points)}",
    }


def _shanjia_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """曹纯【缮甲】的座位标签 = **此刻发动需要弃置的张数**（caochun-jie-wolong 票 01）。

    用户口径逐字：「例如"缮甲：2"，表示缮甲需要弃置2张牌（不足则全弃）」⇒ X = max(0,
    3 − 本局该座位装备区里失去过的牌数)。唯一读口 = 技能侧
    :func:`sgs.skills.shanjia_discard_count`（它读 ``Player.lost_equipment_ever``，框架票 00）；
    投影**不数数、不按技能 id 猜**。

    **X = 0 也返回**——与【勤政】/【武翊】同一条 fail-closed 例外：它是玩家全程要看见的
    分母（「还差几张到 X=0」）。载荷只有 ``{"tag", "label"}``：纯数字、无逐段上色需求。
    """
    return {
        "tag": "shanjia",
        "label": f"缮甲：{shanjia_discard_count(state, seat)}",
    }


def _jianying_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【渐营】的座位标签 = **本阶段上一张使用牌**的点数 / 花色（skill-display 票 04）。

    两版（OL 沮授 / 界沮授移动版）共用这一个构造器：读法逐字相同——都是"本阶段自己使用
    的最后一张牌"（Q7① 的用户原话「当我每用一张牌，就立刻更新为这张牌的点数、花色」）。

    三处判据，全部**取引擎既有读口**、投影只取不判：

    - **读哪一格**：``Player.play_phase_last_card``，不是钩子比较用的
      ``play_phase_previous_card``。玩家要看的是"下一次使用时的比较基准"，即最后一张；
      技能的**比较**仍读"上一张"（那一半不归显示管）。
    - **什么时候画**：只在**自己的出牌阶段**里（:func:`sgs.effects.is_own_play_phase`）——
      与引擎写这一格的判据（:meth:`sgs.engine.Engine._note_play_phase_card`）**是同一个**。
      故"出牌阶段结束 ⇒ 标签消失"是**派生**出来的：那一格在引擎侧活到下一次自己的出牌
      阶段起点，这里**没有清除事件**（spec §2 第 2 条 / A12）。
    - **缺项 fail-closed**（Q7①）：有花色无点数 ⇒ ``渐营 ♥``；有点数无花色 ⇒ ``渐营 7``；
      两样都缺（多源转化 / 纯虚拟牌）⇒ 只有 ``渐营``。``parts`` **只在花色存在时**出现
      ——花色要上色、点数从来不上色（Q14″A：只在需要上色时带）。符号与红黑取
      :data:`sgs_web.display.SUIT_LABELS`（**唯一**映射），``parts`` 的拼接恒等于 ``label``
      （前端有 ``parts`` 时只画 ``parts``，再画一遍 ``label`` 就会翻倍）。
    """
    if not is_own_play_phase(state, seat):
        return None
    card = state.player(seat).play_phase_last_card
    if card is None:
        return None
    suit = SUIT_LABELS.get(card.suit) if card.suit is not None else None
    face = ""
    if suit is not None:
        face += suit["symbol"]
    if card.rank is not None:
        face += str(card.rank)
    payload: dict[str, Any] = {
        "tag": "jianying",
        "label": f"渐营 {face}" if face else "渐营",
    }
    if suit is not None:
        parts: list[dict[str, Any]] = [
            {"text": "渐营 "},
            {"text": suit["symbol"], "tone": suit["color"]},
        ]
        if card.rank is not None:
            parts.append({"text": str(card.rank)})
        payload["parts"] = parts
    return payload


def _fenyin_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【奋音】的座位标签 = **本回合上一张使用牌的颜色**（xiuli-qiankun-1 票 03；用户点名）。

    四档文案（用户 2026-12-04 逐字）：「奋音：红色 / 黑色 / 无色 / 无（本回合还没使用过牌）」。

    - **读哪一格**：技能实例位段（:func:`sgs.skills.hero_xiuli.fenyin_label`）——它是
      **唯一真源**，投影只取不判、不另存一份。
    - **什么时候画**：只在**持有者的本回合**里（``state.turn_seat == seat``）——牌面写的是
      "本回合"，别的回合里这一格不属于他（引擎侧在**自己的回合开始**清空记录，故这里不在
      自己回合时连"上一回合的残留"都不画）。
    - **无色与红黑是三个值**（用户 R3 = 值语义）：``无色`` 单独一档，不与"无"混用。
    - ``parts`` 只在红 / 黑时出现（要上色），拼接恒等于 ``label``。
    """
    if state.turn_seat != seat:
        return None
    record = fenyin_record(state, seat)
    words = {"none": "无", "red": "红色", "black": "黑色", "colorless": "无色"}
    text = words[record]
    payload: dict[str, Any] = {"tag": "fenyin", "label": f"奋音：{text}"}
    tone = {"red": "red", "black": "black"}.get(record)
    if tone is not None:
        payload["parts"] = [{"text": "奋音："}, {"text": text, "tone": tone}]
    return payload


def _moshi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """SP蔡文姬【默识】的座位标签 = 本回合出牌阶段记录到的第一 / 第二张**基本牌 / 普通锦囊牌**
    的牌名（sp3-caiwenji 票 01；用户点名要组件，格式逐字：「默识1：杀；默识2：铁索连环」）。

    - **读哪一格**：技能侧唯一读口 :func:`sgs.skills.moshi_recorded_names`（两槽 × 6 bit 的
      实例位段）——投影只取不判、不另存一份；牌名的中文由数据层 ``card_type_name`` 给。
    - **什么时候画**：记录非空才画；只记到一张 ⇒ 只画「默识1：…」；两张都空 ⇒ **不画**
      （与【博图】同一条 fail-closed）。
    - **作用域**：记录住「本回合出牌阶段」，`TURN_START` 清零 ⇒ 标签只在持有者自己的回合
      里非空；`SELF` 档的实例闸兜住"失效 / 失去技能 ⇒ 不画"。
    - **公开**：记录的是**使用过**的牌（已离手、公开），故标签公开、无需按查看者裁剪。
    """
    names = moshi_recorded_names(state, seat)
    if not names:
        return None
    label = "；".join(f"默识{index + 1}：{name}" for index, name in enumerate(names))
    return {"tag": "moshi", "label": label}


def _botu_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """界吕蒙【博图】的座位标签 = **本回合置入弃牌堆的牌出现过的花色**（skill-display 票 05）。

    五条口径，全部**取引擎既有读口**、投影只取不判（spec §2 第 1 条 / A3）：

    - **读哪一格**：``GameState.discard_suits_this_turn``——已经**去重、按首次出现序**，
      写入点在搬牌原语（:func:`sgs.effects.move_card` 的 ``Zone.DISCARD`` 分支）、作用域 =
      一个回合（``TURN_START`` 复位，**含额外回合**）。投影**不数数**、不按技能 id 猜。
    - **全场级、不分座位**：牌面写的是"本回合置入弃牌堆的牌"，不限来源（对手丢弃、判定牌、
      阵亡清区……都算，`06`（§5「程序化约定与偏离一手」）的裁定），故取值不看 ``seat``
      ——它只决定"画在哪"。
    - **空集不画**：fail-closed（spec §2 第 4 条），不画 ``博图`` 空壳。
    - **顺序 = 引擎存储序（首次出现序）**：这里**不排序**（下一行就是那条注释）。排序会让
      界面与服务端就"哪一色先出现"说两种话，并且会动到【博图】的判据
      （:func:`sgs.skills.phase_body._botu_available` 的 ``len(...) < len(_SUITS)``）之外的
      读取方——去重的纪律属于引擎写点，不属于投影。
    - **上色**：每个花色一段 ``parts``，符号 / 红黑取
      :data:`sgs_web.display.SUIT_LABELS`（**唯一**映射；``projection.py`` 里没有第二份
      花色表），``tone`` 只可能是 ``red`` / ``black``。``parts`` 的拼接恒等于 ``label``
      （前端有 ``parts`` 时只画 ``parts``，再画一遍 ``label`` 就会翻倍；Q14′）。
    """
    # ``seat`` 只决定"画在哪"（``BadgeScope.SELF`` 的持有人）：值是**全场级**事实。
    del seat
    suits = state.discard_suits_this_turn
    if not suits:
        return None
    # ⚠️ 顺序 = 引擎存储序（首次出现序），**不要**在这里排序：见 docstring 的第四条。
    parts: list[dict[str, Any]] = [{"text": "博图 "}]
    for suit in suits:
        face = SUIT_LABELS.get(suit)
        if face is None:
            # fail-closed（spec §2 第 4 条）：任一花色没有展示契约 ⇒ 整条标签不出现。
            # 不许悄悄跳过那一色——``parts`` / ``label`` 就再也对不上引擎的存储序。
            return None
        parts.append({"text": face["symbol"], "tone": face["color"]})
    return {
        "tag": "botu",
        "label": "".join(part["text"] for part in parts),
        "parts": parts,
    }


_FUYIN_SKILL_ID = "hero.zhugezhan.fuyin"
"""诸葛瞻【父荫】的 skill id（skill-display 票 06）：登记表的键与构造器的读口共用这一份。

与 ``hero_lei.FUYIN`` 是同一个值，但接入层只许 import ``sgs.skills`` 这个公开子包入口
（M4 第一纪律，不得深导入 ``sgs.skills.hero_lei``）⇒ 在这里写一次、只写一次。
"""


def _fuyin_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """诸葛瞻【父荫】的座位标签 = 本回合**还没发动过**时写「父荫」（skill-display 票 06）。

    两条判据，一条在这里、一条在框架：

    - **本回合没发动过**：读引擎既有读口 :func:`sgs.skills.skill_used_this_turn`（per-instance
      的「本回合已用」位）。写点 = ``fuyin_effect`` 的 ``mark_skill_used_this_turn``
      （触发即落位），清除点 = 回合末 ``_clear_turn_effects`` → ``reset_turn_skill_state``。
      投影**只取不判**、不新增清除事件：标签随每次投影重算（spec §2 第 2 条 / A12）。
    - **技能有效**：由 ``BadgeScope.SELF`` 的实例闸统一兜住（``_badge_tags`` 只在
      ``resolve_instances`` 里真有 ``(seat, FUYIN)`` 时才调本构造器）⇒ 失效 / 失去时根本
      走不到这里。**不**把"锁定技今天不会被失效"当判据（Q7④：用户已明说以后会有让锁定技
      失效的效果），也不在这里重判一次。

    载荷按 Q7⑥ **只写技能名**：``{"tag": "fuyin", "label": "父荫"}``，没有 ``parts``
    （布尔类标签没有要上色的段；Q14″A：``parts`` 只在需要上色时出现）。
    """
    if skill_used_this_turn(state, seat, _FUYIN_SKILL_ID):
        return None
    return {"tag": "fuyin", "label": "父荫"}


_LIANYING_SKILL_ID = "hero.qunying_luxun.lianying"
"""群英包·「锋势」陆逊【连营】的 skill id（qunying 票 01；用户 Q16 点名要座位标签）。

与 ``sgs.skills.hero_qunying.LIANYING`` 是同一个值，但接入层只许 import ``sgs.skills``
这个公开子包入口（M4 第一纪律）⇒ 与 ``_FUYIN_SKILL_ID`` 同姿态：在这里写一次、只写一次。
"""


def _lianying_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【连营】的座位标签 = 「连营下一张牌：无限制 / 横置目标 / 无」（用户 2026-11-21 签 Q16）。

    读两个座位态字段（``Player.lianying_unlimited_after`` / ``lianying_chain_after``；
    ``-1`` = 没有待生效位），**只取不判**：投影每帧现算、没有清除事件，状态位一清标签就变。
    **恒显**（含"无"）：牌面那两句是"下一张牌"的加成，玩家看不到它就不知道自己手上还有
    一次"越过上限"的额度——用户点名要"都没有则显示「连营下一张牌：无」"。
    """
    player = state.player(seat)
    parts: list[str] = []
    if int(player.lianying_unlimited_after) >= 0:
        parts.append("无限制")
    if int(player.lianying_chain_after) >= 0:
        parts.append("横置目标")
    return {
        "tag": "lianying",
        "label": f"连营下一张牌：{'、'.join(parts) if parts else '无'}",
    }


def _shejian_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【舌剑】的座位标签 = 「舌剑：点数花色牌名」（qunying 票 05；用户 2026-11-22 签 Q2–Q4）。

    牌面：「**你的出牌阶段内**，牌堆顶的牌对所有角色可见」。用户 2026-11-22 的第二轮裁定：
    **只在祢衡自己的出牌阶段里画**（"牌堆顶的牌只是在祢衡的出牌阶段公开，所以这个组件在
    其他阶段都应该不显示"）——故判据 = :func:`~sgs.effects.is_own_play_phase`（回合角色是
    持有者 ∧ 阶段是出牌阶段，与引擎"自己的出牌阶段"同一份谓词）。`BadgeScope.SELF` 的实例闸
    另外保证"技能失去 / 失效 ⇒ 构造器不被调用"；牌堆空 ⇒ 也不画（没有"牌堆顶"可画）。

    Q3 裁定带**点数**（"点数严格大于牌堆顶"是代价的判据，看不到点数就没法决定）；Q4 裁定
    附带**悬浮卡面预览** ⇒ 载荷多带一个 ``card``（与 `heroZoneRows` 的卡面同一份契约，
    前端 `seat-view.js:fillHeroTags` 见到它就挂 `showCardPreview`）。

    ``parts`` 逐段上色：技能名一段（默认色）+ 点数一段 + 花色符号一段（红 / 黑，取
    :data:`SUIT_LABELS` 的唯一映射）+ 牌名一段；``parts`` 的文本拼接恒等于 ``label``。
    """
    if not is_own_play_phase(state, int(seat)):
        return None
    if not state.deck:
        return None
    card = state.card(state.deck[0])
    parts: list[dict[str, Any]] = [{"text": "舌剑："}]
    if card.rank is not None:
        parts.append({"text": RANK_TEXT.get(int(card.rank), str(int(card.rank)))})
    face = SUIT_LABELS.get(card.suit) if card.suit is not None else None
    if face is not None:
        parts.append({"text": face["symbol"], "tone": face["color"]})
    parts.append({"text": card.name})
    return {
        "tag": "shejian",
        "label": "".join(part["text"] for part in parts),
        "parts": parts,
        # 悬浮卡面预览（Q4）：与武将牌上的牌区同一条卡面契约（牌名 / 花色点数 / 描述）。
        "card": card_payload(card, lookup=_card_lookup(state)),
    }


_XIONGLUAN_SKILL_ID = "hero.zhangxiu.xiongluan"
"""张绣【雄乱】的 skill id（skill-display 票 07）：登记表的键与构造器的判据共用这一份。

与 ``sgs.skills.active.XIONGLUAN`` 是同一个值，但接入层只许 import ``sgs.skills`` 这个公开
子包入口（M4 第一纪律，不得深导入 ``sgs.skills.active``；那枚常量今天没有从包入口重导出）
⇒ 与 :data:`_FUYIN_SKILL_ID` 同姿态：在这里写一次、只写一次。
"""


def _prohibition_badge(
    state: Any, seat: int, skill_id: str, tag: str, label: str
) -> dict[str, Any] | None:
    """【雄乱】/【义绝】共用的判据：座位 ``seat`` 的禁令来源里有 ``skill_id`` 就画一块标签。

    **唯一判据**（Q8/Q12a 用户裁定）：两条技能的"其不能使用或打出手牌"命中的是同一格
    ``Player.hand_card_prohibition_sources``（票 00），故它们同时命中一个座位时两个标签
    并列；那一格由 ``Engine.add_hand_card_prohibition`` 写入（雄乱的写点 =
    ``_xiongluan_effect``、义绝 = ``_yijue_effect`` 的**黑色分支**）、由回合末
    ``_clear_turn_effects`` 清空 ⇒ 标签随每次投影重算，"回合结束 ⇒ 消失"是**派生**出来的，
    没有清除事件、没有新 delta（spec §2 第 2 条 / A12）。

    ``ANY_SEAT`` 档**没有**实例闸：``seat`` 是"要画的座位"而不是"谁的技能"（两条技能的
    持有者都是**别人**）⇒ 这里**不看** ``resolve_instances``、也不看技能是否失效（禁令是
    引擎侧已经落下的公开事实，谁施加的不影响"这个座位不能用手牌"）。

    载荷按 Q7⑥ **只写技能名**：``{"tag": tag, "label": label}``，没有 ``parts``
    （布尔类标签没有要上色的段；Q14″A：``parts`` 只在需要上色时出现）。
    """
    if skill_id in state.player(seat).hand_card_prohibition_sources:
        return {"tag": tag, "label": label}
    return None


def _xiongluan_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """张绣【雄乱】的座位标签 = **目标**座位的「雄乱」（skill-display 票 07）。

    判据见 :func:`_prohibition_badge`（读引擎既有读口，spec §2 第 1 条：投影只取不判）。

    两处**故意的读法**：

    - **绑禁令、不绑 ``xiongluan_target``**（Q8/Q12a 用户裁定）：【义绝】与【雄乱】走同一条
      判据（两条"其不能使用或打出手牌"本来就是同一格），故它们同时命中一个座位时两个标签
      能并列；绑 ``xiongluan_target`` 会让两条技能各走一条判据。
    - **画在目标身上，不在持有者身上**：本票是 ``ANY_SEAT``（对**每个座位**各调一次），
      ``seat`` 是"要画的座位"而不是"谁的技能"——雄乱的技能持有者是**别人**。

    载荷按 Q7⑥ **只写技能名**：``{"tag": "xiongluan", "label": "雄乱"}``，没有 ``parts``
    （布尔类标签没有要上色的段；Q14″A：``parts`` 只在需要上色时出现）。
    """
    return _prohibition_badge(state, seat, _XIONGLUAN_SKILL_ID, "xiongluan", "雄乱")


def _yijue_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """界关羽【义绝】的座位标签 = **目标**座位的「义绝」（skill-display 票 08）。

    判据见 :func:`_prohibition_badge`（读引擎既有读口，spec §2 第 1 条：投影只取不判）。

    三处**故意的读法**：

    - **只绑禁令、不绑另两条记录**（Q8/Q12a 用户裁定）：黑色分支一次落三条座位级记录
      （``suppressed_skills`` / ``hand_card_prohibition_sources`` /
      ``heart_slash_bonus_against``），显示**只认禁令**——三条各判一次会让一个座位堆三块，
      而 Q7⑥ 要的是只写技能名的一行。与 :func:`_xiongluan_badge` 同判据（两条"其不能使用
      或打出手牌"本来就是同一格）：同时命中一个座位时两个标签并列。
    - **红色分支不画**：红分支没有本回合持续状态（"令其回复 1 点体力"是一次性结算）⇒ 禁令
      来源为空 ⇒ 本构造器返回 ``None``，自然不画（A6 的后半句）。
    - **画在目标身上，不在持有者身上**：本票是 ``ANY_SEAT``（对**每个座位**各调一次），
      ``seat`` 是"要画的座位"而不是"谁的技能"——义绝的技能持有者是**别人**。

    载荷按 Q7⑥ **只写技能名**：``{"tag": "yijue", "label": "义绝"}``，没有 ``parts``
    （布尔类标签没有要上色的段；Q14″A：``parts`` 只在需要上色时出现）。
    """
    return _prohibition_badge(state, seat, YIJUE, "yijue", "义绝")


def _jie_tieqi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """界马超【铁骑】的座位标签 = **目标**座位的「铁骑」（skill-display 票 09）。

    一条判据，读引擎既有读口（spec §2 第 1 条：投影只取不判）：

    - **生效中**：``Player.suppressed_skills`` 里有 ``skill_id == `` :data:`sgs.skills.JIE_TIEQI`
      的那条记录就画。记录由 :meth:`sgs.engine.Engine.suppress_skills` 写入（铁骑自己的写点 =
      ``_jie_tieqi`` 的"令其本回合所有非锁定技失效"那一段）、由回合末 ``_clear_turn_effects``
      清空 ⇒ 标签随每次投影重算，"回合结束 ⇒ 消失"是**派生**出来的，没有清除事件、没有新
      delta（spec §2 第 2 条 / A12）。

    三处**故意的读法**：

    - **精确匹配 ``skill_id``，不按谓词扫**（票面 §4 的 ⚠️ / spec §2 第 1 条）：义绝的黑色分支
      也落一条**同形**记录（``scope=TURN`` / ``predicate=ALL_NON_LOCKED``）——若写成"任意
      ``ALL_NON_LOCKED`` 记录都算"，义绝就会点亮「铁骑」，**将来**任何新的失效技能也会。
      逐条记录比较 ``record.skill_id`` 是唯一能把两条技能分开的判据（记录里的 ``skill_id``
      = **施加失效的那条技能**，见 :class:`sgs.state.SkillSuppression`）。
    - **只挂界马超**（Q11 用户裁定）：标准马超【铁骑】只写帧标签
      :data:`~sgs.resolution.Tag.UNRESPONSIVE`、不写座位级失效记录，故它没有本构造器
      （`tests/test_web.py::test_the_standard_tieqi_leaves_no_badge` 钉住）。
    - **画在目标身上，不在持有者身上**：本票是 ``ANY_SEAT``（对**每个座位**各调一次），
      ``seat`` 是"要画的座位"而不是"谁的技能"——铁骑的技能持有者是**别人**，故这里与
      ``_fuyin_badge``（``SELF`` 档）不同：**不看** ``resolve_instances``、也不看技能是否
      失效（失效是引擎侧已经落下的公开事实，谁施加的不影响"这个座位被封印了"）。

    载荷按 Q7⑥ **只写技能名**：``{"tag": "tieqi", "label": "铁骑"}``，没有 ``parts``
    （布尔类标签没有要上色的段；Q14″A：``parts`` 只在需要上色时出现）。
    """
    if any(
        record.skill_id == JIE_TIEQI
        for record in state.player(seat).suppressed_skills
    ):
        return {"tag": "tieqi", "label": "铁骑"}
    return None


def _yiyun_suits_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """锋·关羽【义云】的座位标签 = **记录的花色**（feng-guanyu 票 07；用户点名"需要组件"）。

    判据取引擎侧公开读口 :func:`sgs.skills.yiyun_recorded_suits`（技能实例私有的 4 位
    花色位段；投影**只取不判**，不按技能 id 现算）。三条口径：

    - **公开**：记录来自公开的"展示所有手牌"，``hero_tags`` 对每个观战者一致；
    - **空记录不画**：用户 2026-11-20 裁（fail-closed，照【博图】的"空集不画"）；
    - **逐段上色**：每个花色一段 ``parts``，符号 / 红黑取 :data:`sgs_web.display.SUIT_LABELS`
      （唯一映射），``parts`` 的拼接恒等于 ``label``（前端有 ``parts`` 时只画 ``parts``）。

    顺序 = 引擎读口的**规范花色序**（位图没有"首次出现序"；规则只读"哪些花色"，不读次序）。
    与【博图】/【渐营】同一形状，只是值住在技能实例里（获得 / 失去义云时清空）。
    """
    suits = yiyun_recorded_suits(state, seat)
    if not suits:
        return None
    parts: list[dict[str, Any]] = [{"text": "义云 "}]
    for suit in suits:
        face = SUIT_LABELS.get(suit)
        if face is None:  # pragma: no cover - 四色都有展示契约
            return None
        parts.append({"text": face["symbol"], "tone": face["color"]})
    return {
        "tag": "yiyun",
        "label": "".join(part["text"] for part in parts),
        "parts": parts,
    }


def _yiyun_suppress_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """锋·关羽【义云】的**第二条**标签 = 被【丙】失效的**目标**座位的「义云」。

    用户 2026-11-20 追加口径：「被“义云”影响时，也要像“义绝”那样显示」。判据与
    :func:`_jie_tieqi_badge` 同一格：``Player.suppressed_skills`` 里**精确匹配义云的 id**
    （不按 ``ALL_NON_LOCKED`` 扫——那会把【义绝】也点亮）。生效期 = 丙的作用域
    （到黑牌入弃牌堆或回合末），失效记录一解，下一次投影自然不画（派生式，无清除事件）。
    载荷只有技能名：``{"tag": "yiyun_suppress", "label": "义云"}``（布尔类没有 ``parts``）。
    """
    if any(
        record.skill_id == YIYUN
        for record in state.player(seat).suppressed_skills
    ):
        return {"tag": "yiyun_suppress", "label": "义云"}
    return None


def _zhengsu_badge_for(effect_id: str) -> Callable[[Any, int], dict[str, Any] | None]:
    """整肃的「整肃-<名>」标签构造器（按**效果定义 id** 闭包；zhujun 票 02 §2.5）。

    任务的载体从"座位上的两个字段"换成了**标记**：一位**授予者**一条效果定义
    （``hero.huangfusong.zhengjun_mark`` / ``hero.zhujun.houfeng_mark``），故构造器按
    ``Marker.effect`` 找该座位上那一枚——一枚整肃一枚标签，两枚就是两条 chip（用户：
    「武将牌上也是有两个整肃组件」），授予者身上没有（标记不在它的座位上）。

    标签文本 = ``Marker.name``（``整肃-<任务名>``）；``description`` = 该任务的规则效果
    （``Marker.description``，也就是 ``ZHENGSU_DESCRIPTIONS`` 那一句；括号里的用户说明不
    上界面）。任务不在（没发动 / 已结算 / 回合末清掉）⇒ 不画。

    可见性 = **公开**：整肃是"派发的任务"，桌上看得见；载荷只带 ``label`` 与纯文本
    ``description``，不带牌面、不进记录流。**进度不上界面**（``Marker.payload`` 不进这里）。

    这道 ``SELF`` 实例闸读的是**效果定义**的 id（``resolve_instances`` 给标记实例的
    ``skill_id`` 就是它）⇒ "技能失效 ⇒ 标签不画"对标记同样成立，且"标记被清 ⇒ 实例不在
    ⇒ 不画"是结构事实。
    """

    def builder(state: Any, seat: int) -> dict[str, Any] | None:
        # 走 `sgs.skills` 的公开读口（`test_dod_m4` 只许子包入口，不许深层导入）。
        from sgs.skills import zhengsu_impossible

        for marker in state.player(seat).markers:
            if marker.effect != effect_id:
                continue
            if zhengsu_impossible(marker):
                # 用户 2026-12-02 第 2 窗：「标签还应该在使用牌后判定消失」——这一项**已经
                # 不可能成功**时当场不画（变阵用了第二种花色 / 擂进点数链断了 / 鸣止出现
                # 重复花色），不等回合末。判据只读标记的 payload，故它在每一次使用 / 弃置
                # 之后的投影里现算。
                return None
            return {
                "tag": "zhengsu",
                "label": marker.name,
                "description": marker.description or "",
            }
        return None

    return builder


def _sizi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """势钟会【肆恣】的座位标签「肆恣 X」（bingshi-shi-zhonghui 票 09；用户 Q18 点名要）。

    X = **剩余回合数**（发动时 = 选定的蓄力点数，每个回合末 -1）；额外分支（发动时
    ``X > 体力``，Q2 A）成立时后缀「（额外）」。判据一字不改地取技能侧的公开读口
    :func:`sgs.skills.sizi_window`（``skill_state`` 的 per-instance 位段），投影**不重算
    位段**、也不按技能 id 猜。

    **未激活 ⇒ 不画**（``None``）：与【裸衣】/【智迟】同一档——窗口不在就没有这条 chip。
    可见性 = **公开**：回合数由公开的蓄力点消耗推出，载荷只有 ``{tag, label}``（没有
    ``parts``，不需要逐段上色；也没有 ``description``）。失效期间由 ``SELF`` 档的实例闸
    兜住（实例不进 ``resolve_instances`` ⇒ 构造器不被调用），恢复后原样画回来。
    """
    from sgs.skills import sizi_window

    remaining, extra = sizi_window(state, int(seat))
    if remaining <= 0:
        return None
    return {
        "tag": "sizi",
        "label": f"肆恣 {remaining}" + ("（额外）" if extra else ""),
    }


# ---------------------------------------------------------------------------
# 座位标签「魔境」（mo-realm 票 02：**一处**引擎魔境读口）
#
# 旧口径有两条互相独立的标签：「幽思境」读 `Player.in_realm` 布尔（ANY_SEAT 档）、
# 「鸷烈境」挂 `hero.mo_guanyu.zhelie` 的 MARKER 实例（SELF 档）。mo-realm 票 02 起魔境是
# **引擎级状态**（`Player.realm_id` + `realm_order`）：一个座位同时只有一种魔境，两个读数口
# 合成**一条统一标签** `{tag: "realm", label: 魔境名, description: 术语解释, realm_id,
# realm_order}`——带 id 与入境序号，给常驻层的全局单槽挑"最近仍在生效"的那一份（前端票 05）。
#
# **落座位档 = `SELF`**：标签登记表按**魔境效果 id** 登记（`hero.mo_guanyu.zhelie` /
# `hero.mo_caozhi.yousijing`，两条都是 `carrier=REALM`），`SELF` 的实例闸 = 那个座位的
# 魔境槽上真是这一种（`resolve_instances` 按 `Player.realm_id` 产出）⇒ 两种魔境**互斥地**
# 画在拥有者座位上，谁都不靠布尔 / 标记实例。`description` 取 `descriptions.json` 的
# `terms`（按魔境名查），**不手抄进投影**——前端 `seat-view.js:fillHeroTags` 只给带
# `description` 的标签挂主题浮层宿主。
#
# **术语解释缓存**：`("player", "hero_tags")` 是 `cadence="step"` 的显示事实（每步每座位采
# 一次），名字只有两个 ⇒ 按名字缓存成模块级常量，采样里不重进术语表 / 正则裁切。
#
# **刻意读法（票 04）**：取的是**基础**术语表，不叠加 `session.skill_text_overlay`（票 02
# 的运行时编辑）：overlay 要进 `BADGE_PROVIDERS` 的构造器签名（三十多个只有
# `(state, seat)` 的构造器会被一起惊动），而 step 档要求这一步便宜。开局页改过的术语解释
# 在描述分段（`term_segments` 走 `display_term_description(…, overlay)`）里照常生效，
# 武将块标签的悬停仍给基础文案。整肃任务标签自带 `Marker.description`，不在这条通道里。
# ---------------------------------------------------------------------------

_REALM_TAG: Final[str] = "realm"
"""魔境标签的 `tag`（mo-realm 票 02：`in_realm` / `zhelie` 两条旧 tag 合并成这一条）。"""

_REALM_TERM_DESCRIPTIONS: dict[str, str] = {}
"""魔境名 → 术语解释（按名字缓存；与 :data:`_REALM_TAG` 同一处读口）。"""


def _realm_term_description(name: str) -> str:
    """魔境名 ⇒ 术语表里那条悬停解释（基础术语表，读法见上一段；缺条目走显式兜底）。"""
    cached = _REALM_TERM_DESCRIPTIONS.get(name)
    if cached is None:
        cached = display_term_description(name)
        _REALM_TERM_DESCRIPTIONS[name] = cached
    return cached


def _realm_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """「魔境」的座位标签（mo-realm 票 02；**幽思境 / 鸷烈境共用的唯一构造器**）。

    判据 = 引擎魔境槽 :attr:`Player.realm_id`（不再是 `in_realm` 布尔、也不再是标记实例）。
    登记在 `BADGE_PROVIDERS` 的两条魔境效果 id 下、`SELF` 档：实例闸由
    `resolve_instances` 的 `REALM` 实例兜住（槽上是这一种魔境才有它那条实例）。

    载荷 = ``{"tag": "realm", "label": 魔境名, "description": 术语解释, "realm_id":
    魔境效果 id, "realm_order": 入境序号}``。`realm_id` / `realm_order` 是**常驻层选"最近
    仍在生效"的那一份**所需的契约（全局单槽，用户裁定 Q2 A）；今天只有幽思境有画面，切换
    逻辑在前端票 05。
    """
    player = state.player(int(seat))
    realm_id = getattr(player, "realm_id", None)
    if not realm_id:
        return None
    label = _skill_display_name(state, str(realm_id)) or str(realm_id)
    return {
        "tag": _REALM_TAG,
        "label": label,
        "description": _realm_term_description(label),
        "realm_id": str(realm_id),
        "realm_order": int(getattr(player, "realm_order", 0) or 0),
    }


def _mou_yijue_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """谋关羽【义绝】的座位标签「义绝：N」+ 悬浮列出记录过的名字
    （mou-gong-neng-zhangliao-guanyu 票 04；用户 2026-12-08 窗口 1 点名要组件）。

    N = **整局**已经防止过濒死伤害的角色数（这些角色此后不会再触发义绝，也因此在
    本回合结束前不能再被谋关羽以牌指定）。判据一字不改地取技能侧的公开读口
    :func:`sgs.skills.yijue_recorded_seats`：投影**不重算位段**，也不按技能 id 猜。

    **N = 0 ⇒ 不画**（``None``）：与【肆恣】/【章武】的"未激活不画"同一档；``SELF`` 档的
    实例闸兜住"失去 / 失效 ⇒ 不画"。名字按座位现取（``_seat_name``），没有武将时退成
    ``N号位``——与 ``_seat_label`` 同一口径，不编名字。
    """
    seats = yijue_recorded_seats(state, int(seat))
    if not seats:
        return None
    names = []
    for target in seats:
        name = _seat_name(state, int(target))
        names.append(f"{name}（{target}号位）" if name else f"{target}号位")
    return {
        "tag": "义绝",
        "label": f"义绝：{len(seats)}",
        "description": "已防止过濒死伤害（义绝不再对其生效）：" + "、".join(names),
    }


def _xiezhi_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """势钟会【挟志】的座位标签「挟志：出杀次数 +N」（bingshi-shi-zhonghui 票 10 / Q18）。

    N = 累计的**永久**「使用【杀】的次数」加成（``Player.xiezhi_slash_bonus``，每次总量溢出
    各 +1）。判据一字不改地取技能侧的公开读口 :func:`sgs.skills.xiezhi_slash_bonus`，投影
    **不重算**、也不按技能 id 猜。

    **N = 0 ⇒ 不画**（``None``）：与【章武】的「出【杀】次数永久+N」同一档（fail-closed；
    它不是【勤政】/【武翊】那种"含 0 的分母"）。可见性 = **公开**：N 由公开的体力变化推出，
    载荷只有 ``{tag, label}``。手牌上限那半**不在这里画**——既有的通用派生量
    「手牌上限永久+N」（``seat_hero_tags`` 的第一段）已经覆盖，重复画会让同一事实出现两次。
    失效 / 失去由 ``SELF`` 档的实例闸兜住（实例不进 ``resolve_instances`` ⇒ 不画）。
    """
    bonus = xiezhi_slash_bonus(state, int(seat))
    if bonus <= 0:
        return None
    return {"tag": "xiezhi", "label": f"挟志：出杀次数 +{bonus}"}


def _qianchong_derived_badge(
    skill_id: str, tag: str, label: str
) -> Callable[[Any, int], dict[str, Any] | None]:
    """【谦冲】① 的派生标签「谦冲：<技能名>」（sp12-wangyuanji 票 01；用户点名的组件 1）。

    判据 = 解析层里**本座位**那条派生实例在不在（``SkillSourceKind.DERIVED``）：派生层每次
    解析现算，装备区一变它就在 / 不在 ⇒ 投影**只取不判**、不重算颜色（颜色判据只有
    `sgs.skills.hero_sp12` 一份）。``SELF`` 档的实例闸再兜住"失去【谦冲】⇒ 两条都不画"。

    「谦冲：帷幕」/「谦冲：明哲」两条**可以同时出现**（出牌阶段中途把装备区从"空 / 双色"
    换成单色）：它们是两条独立的派生实例，各画一条 chip。
    """

    def builder(state: Any, seat: int) -> dict[str, Any] | None:
        for instance in resolve_instances(state):
            if (
                instance.owner == int(seat)
                and instance.skill_id == skill_id
                and instance.source.kind is SkillSourceKind.DERIVED
            ):
                return {"tag": tag, "label": label}
        return None

    return builder


def _qianchong_type_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【谦冲】② 的座位标签「<类型>：无次数距离限制」（用户点名的组件 2）。

    判据 = 技能侧公开读口 :func:`sgs.skills.qianchong_chosen_type`（本阶段所选大类的位段）：
    未选 / 本阶段已经结束 ⇒ ``None``（不画）。本阶段结束的**下一步**就会消失——`hero_tags`
    走的是既有的 ``fact``（``cadence="step"``）通道，不需要新通道、也不等下一次 commit。
    """
    label = qianchong_chosen_type(state, int(seat))
    if label is None:
        return None
    return {"tag": "qianchong_type", "label": f"{label}：无次数距离限制"}


def _duanchang_badge_for(
    skill_id: str,
) -> Callable[[Any, int], dict[str, Any] | None]:
    """蔡文姬【断肠】的座位标签 「断肠」 = **击杀者**座位上的一枚常驻 chip
    （shan-caiwenji 票 03；用户 Q4 / Q5 裁定；jie-shan-batch 票 01 起标 / 界各一份）。

    判据 = **引擎侧已经落下的标记事实**（``Player.markers`` 里 ``name ==「断肠」`` 且
    ``source_skill_id`` = **本版**断肠 id）：投影**只取不判**，不按技能 id 现算、也不重跑
    "谁失去了什么"。标签是技能结算时贴上去的（``Engine.add_marker``，无 ``effect``），
    寿命由引擎的标记清理给——``source_seat`` 记的是**击杀者自己**，故它一直留到他阵亡。

    三处故意的读法：

    - **``ANY_SEAT``**：技能的持有者是**蔡文姬**，而标签画在**别人**（击杀者）的座位上
       ⇒ 这一档"对每个座位各问一次"，画不画由本构造器判（这一档没有实例闸，也不该有：
       「断肠」标签是公开事实，蔡文姬已经阵亡、实例早就不在解析里了）。
    - **不判存活**：``hero_tags`` 照画（阵亡座位的武将块仍渲染），标签随阵亡的标记清理消失。
    - **空态 ⇒ ``None``**：没有那枚标记就不画（fail-closed，不画空壳）。

    载荷按 Q7⑥ **只写技能名**：``{"tag": "duanchang", "label": "断肠", "description": …}``
    （``description`` = 标记上那句纯文本，悬浮说明用）；没有 ``parts``（布尔类标签没有要
    上色的段）。
    """

    def builder(state: Any, seat: int) -> dict[str, Any] | None:
        for marker in state.player(seat).markers:
            if marker.name == DUANCHANG_MARKER and marker.source_skill_id == skill_id:
                return {
                    "tag": "duanchang",
                    "label": "断肠",
                    "description": marker.description or "",
                }
        return None

    return builder


def _shangjian_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【尚俭】的座位标签「尚俭：N」（sp12-wangyuanji 票 01；用户点名的组件 3）。

    N = **本回合**该座位失去的牌数（技能侧公开读口
    :func:`sgs.skills.shangjian_lost_count`）。**恒显**（含 N = 0）：用户 2026-12-16 点名
    「表现为『尚俭：0』（本回合失去 0 张牌）」——它是"这次结束阶段能摸几张"的分母，与
    【缮甲】/【勤政】同一档。失去技能 / 阵亡由 ``SELF`` 档的实例闸兜住（不画）。
    """
    return {
        "tag": "shangjian",
        "label": f"尚俭：{shangjian_lost_count(state, int(seat))}",
    }


# ---------------------------------------------------------------------------
# 魔·魔曹植（mo-caozhi 票 01 / FW04 / FW05）：四种座位标签
#
# 用户口径（票面 §2.4 / §验收窗口 面 1–2）：
#
#   维清：N        已记录的「本局首张普通锦囊」张数，悬浮显示那 N 张牌面（多牌预览）
#   式微：X/7      本局累计获得的♣张数（三段进度位，满 7 清零并入境）
#   幽思境         角色独立状态（真实翻面才退，不随【式微】失去而消失）
#   维清：♣无限     本回合使用♣牌无距离和次数限制（回合末清）
# ---------------------------------------------------------------------------

_MO_SHIWEI_THRESHOLD = 7
"""【式微】满七张入境（牌面「累计获得七张♣牌」）。分母只服务显示，判据在技能侧。"""


def _mo_weiqing_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【维清】②的记录数 + **多牌预览**（mo-caozhi 票 01 / FW04；用户 T23）。

    N = ``GameState.weiqing_records`` 的长度（引擎在「整次使用结算完成」时登记，
    **首张用完离开弃牌堆也保留**）⇒ 这是"历史记录"的读数，不是"此刻还能取几张"。
    能取不能取是一条**规则判据**（在武将牌上的记录不可取，A3 / T04），住技能侧
    :func:`sgs.skills.hero_mo_caozhi._weiqing_entries`——投影不复制它（spec §2 第 1 条
    "投影只取不判"）。

    载荷带 ``cards``（每条记录指向的实体牌面，与 `heroZoneRows` 同一份卡面契约）：
    前端 `seat-view.js:fillHeroTags` 见到它就挂 `showCardPreview(cards)`（多张并排）。
    只有一条记录时**同时**带旧的单牌字段 ``card``（T23：多牌预览兼容旧单牌字段）。
    """
    del seat
    records = getattr(state, "weiqing_records", ())
    if not records:
        return None
    lookup = _card_lookup(state)
    cards = [card_payload(state.card(int(card_id)), lookup=lookup) for _uid, card_id in records]
    payload: dict[str, Any] = {
        "tag": "weiqing",
        "label": f"维清：{len(records)}",
        "cards": cards,
    }
    if len(cards) == 1:
        payload["card"] = cards[0]
    return payload


def _mo_shiwei_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【式微】的累积进度「式微：X/7」（mo-caozhi 票 01 / FW05）。

    唯一读口 = :func:`sgs.skills.mo_shiwei_progress`（三段进度位住技能实例的
    ``skill_state``；失去技能即归零，境内暂停累计但**保留进度**）。``SELF`` 的实例闸兜住
    "技能不在 / 失效 ⇒ 不画"，故这里不判。

    **X = 0 也画**：与【成章】/【缮甲】/【勤政】同一条 fail-closed 例外——它是玩家要看的
    分母（"还差几张入境"）。
    """
    progress = mo_shiwei_progress(state, int(seat))
    return {"tag": "shiwei", "label": f"式微：{int(progress)}/{_MO_SHIWEI_THRESHOLD}"}


def _mo_weiqing_club_badge(state: Any, seat: int) -> dict[str, Any] | None:
    """【维清】②后半的「维清：♣无限」（mo-caozhi 票 01 / FW04）。

    读 ``Player.club_use_exempt``（本回合持续标签：回合末由 ``_clear_turn_effects`` 清，
    **失效 / 失去技能不撤销**——用户裁定 A5）⇒ ``SELF`` 的实例闸在这里只是"画在哪"，
    事实本身由引擎持有。
    """
    if not state.player(int(seat)).club_use_exempt:
        return None
    return {"tag": "weiqing_club", "label": "维清：♣无限"}


BadgeBuilder: TypeAlias = Callable[[Any, int], dict[str, Any] | None]
"""``SELF`` / ``ANY_SEAT`` 档的构造器：``(state, seat) -> payload | None``。"""

TableBadgeBuilder: TypeAlias = Callable[[Any, tuple[Any, ...]], dict[int, dict[str, Any]]]
"""``TABLE`` 档的构造器：``(state, 本技能的存活实例) -> {seat: payload}``（空表 = 不画）。"""

BADGE_PROVIDERS: Mapping[
    str,
    tuple[tuple[BadgeScope, BadgeBuilder | TableBadgeBuilder], ...],
] = MappingProxyType(
    {
        # 标准 / 界【裸衣】两版是**同一种事实的两种字段**（作用域不同）⇒ 同一个构造器。
        # huangfusong 票 03 / zhujun 票 02：整肃的「整肃-<名>」标签。键 = **标记自身效果**
        # 的定义 id（不是授予技能）：标签画在**标记持有者**的座位上，一枚整肃一条 chip；
        # 授予者身上没有（整军 = 皇甫嵩给自己、厚俸 = 朱儁给皇甫嵩）。
        "hero.huangfusong.zhengjun_mark": (
            (BadgeScope.SELF, _zhengsu_badge_for("hero.huangfusong.zhengjun_mark")),
        ),
        "hero.zhujun.houfeng_mark": (
            (BadgeScope.SELF, _zhengsu_badge_for("hero.zhujun.houfeng_mark")),
        ),
        # 袖里乾坤-武将组2·曹纯【缮甲】（caochun-jie-wolong 票 01）：读整局装备区失牌数，
        # 恒显（含 X = 0）——它是"下一次发动要弃几张"的分母。
        "hero.caochun.shanjia": ((BadgeScope.SELF, _shanjia_badge),),
        # SP武将组12·赵统赵广（sp12-zhaotong-zhaoguang 票 01）：【龙渊】的觉醒进度
        # 「龙渊：N/3」（升级后「已觉醒」）。
        "hero.zhaotong_zhaoguang.longyuan": ((BadgeScope.SELF, _longyuan_badge),),
        "hero.xuchu.luoyi": ((BadgeScope.SELF, _luoyi_badge),),
        "hero.jie_xuchu.luoyi": ((BadgeScope.SELF, _luoyi_badge),),
        # 一将成名-2011·OL：陈宫【智迟】（yijiang-2011-chengong-masu 票 01；用户点名要组件）。
        # 读 ``Player.zhichi_active``，未生效 / 失效由 ``SELF`` 的实例闸兜住（不画）。
        "hero.chengong.zhichi": ((BadgeScope.SELF, _zhichi_badge),),
        # 界一将成名-2011·移动版·界曹植【成章】（yijiang-2011-caozhi 票 02；G10 点名要组件）：
        # 「成章：N」（N = 本局造成 + 受到伤害点数之和，恒显含 0）。觉醒只在 `_AWAKENED` 位上
        # 落位、不删实例 ⇒ `SELF` 档的实例闸在觉醒前后都放行，标签常驻。
        JIE_CAOZHI_CHENGZHANG: ((BadgeScope.SELF, _chengzhang_badge),),
        # 【勤政】恒显（含 X = 0）：读整局张数，没有"值不存在"的形态。
        "hero.luotong.qinzheng": ((BadgeScope.SELF, _qinzheng_badge),),
        # 势赵云【武翊】（bingshi-jie 票 01）：读 ``Player.wuyi_names`` 的去重牌名数，
        # 同样恒显（含 X = 0）——它是"还差几个牌名"的进度分母。
        "hero.shi_zhaoyun.wuyi": ((BadgeScope.SELF, _wuyi_badge),),
        # 【渐营】两版都挂（spec §5 第 04 行 / Q11）：同一个构造器、同一个座位字段。
        "hero.jushou.jianying": ((BadgeScope.SELF, _jianying_badge),),
        "hero.jie_jushou_mobile.jianying": ((BadgeScope.SELF, _jianying_badge),),
        # 袖里乾坤-武将组1·留赞【奋音】（xiuli-qiankun-1 票 03）：本回合上一张使用牌的**颜色**，
        # 四档（红 / 黑 / 无色 / 无）。数据住技能实例位段（用户 R4 = 技能侧记录）。
        "hero.liuzan.fenyin": ((BadgeScope.SELF, _fenyin_badge),),
        # SP武将组3·SP蔡文姬【默识】（sp3-caiwenji 票 01；用户点名要组件）：本回合出牌阶段
        # 记录到的第一 / 第二张基本牌 / 普通锦囊牌的牌名 ⇒「默识1：杀；默识2：铁索连环」。
        "hero.caiwenji_sp.moshi": ((BadgeScope.SELF, _moshi_badge),),
        # 【博图】只有界吕蒙一版（spec §5 第 05 行）：读**全场级**的本回合弃牌花色。
        "hero.jie_lvmeng.botu": ((BadgeScope.SELF, _botu_badge),),
        # 【父荫】"本回合未发动 ∧ 有效"（spec §5 第 06 行 / Q7④）：发动位在这里读，
        # "有效"由 ``SELF`` 档的实例闸兜住（失效 / 失去 ⇒ 实例不在解析里 ⇒ 不调构造器）。
        _FUYIN_SKILL_ID: ((BadgeScope.SELF, _fuyin_badge),),
        # 【雄乱】"生效期间画在**目标**身上"（spec §5 第 07 行 / Q8 / Q12a）⇒ ``ANY_SEAT``：
        # 每个座位各问一次，"生效中"由构造器自己从禁令来源判（这一档没有实例闸）。
        # 谋攻篇-知包·谋刘备【激将】（mou-gong-zhi-mouliubei 票 01）：**欠一次跳过**画在
        # 被令的那个座位上（用户 Q9 点名要组件）。判据 = 激将实例的 `skill_state` 座位位段
        # ⇒**整桌的一个问句**（`TABLE`：一次读遍位段、得出全部目标座位）。旧写法登记成
        # `ANY_SEAT`、构造器里"遍历全部座位各问一次"，8 人局每采样 64 次全桌实例解析。
        JIJIANG_MOU: ((BadgeScope.TABLE, _jijiang_mou_skip_badges),),
        # 谋攻篇-知包·谋刘备【章武】（mou-gong-zhi-mouliubei 票 03 / 用户 Q7ⓐ）：**两张**自己座位
        # 上的标签——「出【杀】次数永久+N」（N = 0 不画）与「章武：<色>手牌→<雷/火>【杀】」
        # （一个颜色都没选过不画）。`SELF` 档的实例闸兜住"失去章武"。
        ZHANGWU: (
            (BadgeScope.SELF, _zhangwu_slash_count_badge),
            (BadgeScope.SELF, _zhangwu_colour_badge),
        ),
        # 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09；用户 Q18）：自己座位上的
        # 「肆恣 X」（X = 剩余回合；额外分支加「（额外）」），未激活不画。判据 = 技能侧的
        # `sizi_window`（public 读口），`SELF` 档的实例闸兜住 "失效 / 失去 ⇒ 不画"。
        SIZI: ((BadgeScope.SELF, _sizi_badge),),
        # 谋攻篇-能包·谋关羽【义绝】（mou-gong-neng-zhangliao-guanyu 票 04；用户 2026-12-08
        # 窗口 1 点名要组件）：「义绝：N」（N = 整局已记录的人数），悬浮列出这些名字。
        # 判据 = 技能侧的 `yijue_recorded_seats`（整局位段，public 读口）；N = 0 不画。
        MOU_YIJUE: ((BadgeScope.SELF, _mou_yijue_badge),),
        # mo-guanyu 票 03 / 04 + mo-realm 票 02：「鸷烈境」是拥有者座位上的常驻状态。
        # 判据不再是标记实例：魔境效果定义 `hero.mo_guanyu.zhelie`（`carrier=REALM`）的
        # 实例由引擎魔境槽产出 ⇒ `SELF` 实例闸 = "这个座位的魔境是鸷烈境"。
        MO_ZHELIE: ((BadgeScope.SELF, _realm_badge),),
        # mo-realm 票 02：「幽思境」同一个构造器（一处引擎魔境读口，两条登记）。
        # 旧写法是挂在【式微】上的 `ANY_SEAT` + 读 `Player.in_realm` 布尔，已删。
        MO_YOUSIJING: ((BadgeScope.SELF, _realm_badge),),
        # 兵势篇-势包·势钟会【挟志】（bingshi-shi-zhonghui 票 10 / Q18）：自己座位上的
        # 「挟志：出杀次数 +N」（N = 累计永久加成；N=0 不画）。手牌上限那半由既有的通用
        # 派生量「手牌上限永久+N」画一次，**不重复登记**。判据 = 技能侧的
        # `xiezhi_slash_bonus`（public 读口），`SELF` 档的实例闸兜住"失效 / 失去 ⇒ 不画"。
        XIEZHI: ((BadgeScope.SELF, _xiezhi_badge),),
        _XIONGLUAN_SKILL_ID: ((BadgeScope.ANY_SEAT, _xiongluan_badge),),
        # 【义绝】同一条纪律（spec §5 第 08 行 / Q8 / Q12a）⇒ 与【雄乱】**同一个判据**（禁令
        # 来源里有这条 id），故两条同时命中一个座位时两个标签并列；红色分支没有持续状态
        # ⇒ 自然不画（A6 的后半句）。
        YIJUE: ((BadgeScope.ANY_SEAT, _yijue_badge),),
        # 【铁骑】同样画在**目标**身上（spec §5 第 09 行 / Q8″），但判据是另一格：失效记录
        # （``Player.suppressed_skills``）里**精确匹配本技能的 id**——不按 ``ALL_NON_LOCKED``
        # 扫（票面 §4 的 ⚠️：那会让义绝、以及将来任何失效技能点亮「铁骑」）。只有界马超这
        # 一版登记（Q11：标准【铁骑】写帧标签、不写座位级失效记录）。
        JIE_TIEQI: ((BadgeScope.ANY_SEAT, _jie_tieqi_badge),),
        # 锋·关羽【义云】（feng-guanyu 票 07）：**一条技能两个显示面**——自己座位画记录的花色
        # （``SELF``，实例闸 = 失去义云即不画），被【丙】失效的目标座位画「义云」（``ANY_SEAT``，
        # 判据 = 失效记录里**精确匹配义云 id**，照【铁骑】；不按 ``ALL_NON_LOCKED`` 扫）。
        "hero.feng_guanyu.yiyun": (
            (BadgeScope.SELF, _yiyun_suits_badge),
            (BadgeScope.ANY_SEAT, _yiyun_suppress_badge),
        ),
        # 群英包·「锋势」陆逊【连营】（qunying 票 01 / Q16）：两条「下一张牌」待生效位。
        _LIANYING_SKILL_ID: ((BadgeScope.SELF, _lianying_badge),),
        # 群英包·「锋势」祢衡【舌剑】（qunying 票 05 / Q2–Q4）：牌堆顶的牌对所有人可见
        # （常驻 + 带点数 + 悬浮卡面预览）。
        "hero.qunying_niheng.shejian": ((BadgeScope.SELF, _shejian_badge),),
        # SP武将组12·王元姬（sp12-wangyuanji 票 01；用户点名**三个组件**）：
        # ① 两条"视为拥有"各一条「谦冲：帷幕 / 谦冲：明哲」（派生实例在不在 = 装备区颜色）；
        # ② 本阶段所选大类「<类型>：无次数距离限制」（本阶段结束时当场消失）；
        # ③ 「尚俭：N」（本回合失去牌数，恒显含 0）。三条都画在**自己**座位上。
        QIANCHONG: (
            (
                BadgeScope.SELF,
                _qianchong_derived_badge(
                    WANGYUANJI_WEIMU, "qianchong_weimu", "谦冲：帷幕"
                ),
            ),
            (
                BadgeScope.SELF,
                _qianchong_derived_badge(
                    WANGYUANJI_MINGZHE, "qianchong_mingzhe", "谦冲：明哲"
                ),
            ),
            (BadgeScope.SELF, _qianchong_type_badge),
        ),
        SHANGJIAN: ((BadgeScope.SELF, _shangjian_badge),),
        # 神话再临-山包·蔡文姬【断肠】（shan-caiwenji 票 03；用户 Q4 / Q5）：标签画在
        # **击杀者**座位上（技能的持有者蔡文姬已经阵亡）⇒ ``ANY_SEAT``，画不画由构造器读
        # 引擎侧的标记事实判。同一枚事实的**无效果标记**那一半走 marker 行（`markerRows`），
        # 两条通道并列显示。
        DUANCHANG: ((BadgeScope.ANY_SEAT, _duanchang_badge_for(DUANCHANG)),),
        # jie-shan-batch 票 01：界蔡文姬【断肠】（C 档同文对）——标签画在击杀者座位上，
        # 判据读的是界版自己的 ``source_skill_id``（两个 provider 各认各的标记）。
        JIE_DUANCHANG: ((BadgeScope.ANY_SEAT, _duanchang_badge_for(JIE_DUANCHANG)),),
        # 魔·魔曹植（mo-caozhi 票 01 / FW04 / FW05）：四种标签。
        # ① 维清：N（记录张数 + 多牌预览）；② 维清：♣无限（本回合♣豁免）；
        # ③ 式微：X/7（累计进度，恒显含 0）；④ 幽思境（角色独立状态 ⇒ ANY_SEAT，
        # 不挂技能实例）。
        MO_WEIQING: (
            (BadgeScope.SELF, _mo_weiqing_badge),
            (BadgeScope.SELF, _mo_weiqing_club_badge),
        ),
        MO_SHIWEI: ((BadgeScope.SELF, _mo_shiwei_badge),),
    }
)
"""skill id → ``(落座位档, 数据构造器)``（唯一登记处；skill-display 票 01）。

与 :data:`APPEARANCE_BUILDERS` **同一姿态、不同的键**：外观组件按 **kind** 索引（一个
kind 一条构造器），标签登记表按 **skill id** 索引（与 ``catalog.ACTIVATION_PLANS`` 同姿态：
注册表按 skill id 索引允许，**派发逻辑里不许出现技能 id 名单**）——因为同一个 kind 下
每条技能取数的读口各不相同，而"哪条技能带标签"是各技能自己的声明
（:attr:`~sgs.skills.SkillDef.badge`）。

值是**一组** ``(落座位档, 数据构造器)``——一条技能可以画**多条**标签（锋·关羽【义云】
首次用到：自己座位画记录的花色、目标座位画失效标记）；只有一条时写 1 元组。

构造器签名 ``(state, seat) -> dict | None``：``state`` = ``GameState``、``seat`` = 要画的
**座位**。返回 ``{"tag", "label"}``（需要逐段上色时才带 ``parts``、需要悬停说明时才带
纯文本 ``description``；``label`` 恒为纯文本），
``None`` = 这条标签此刻不画（fail-closed：值不存在就整条不出现，不画空壳）。
``BadgeScope.TABLE`` 档的签名不同：``(state, 本技能的存活实例) -> {seat: payload}``——
一次算出整桌的目标座位（:data:`TableBadgeBuilder`）。

``BadgeScope`` 决定**问谁**（见 :func:`_badge_tags`）；``tests/test_web.py`` 按闭集核
"键集 == 所有 ``SkillDef.badge is not None`` 的 skill id"——漏登与幽灵登记都判红。
"""


def _badge_tags(state: Any) -> dict[int, list[dict[str, Any]]]:
    """**每个座位**该画的登记表标签（skill-display 票 01）；每帧调一次，不缓存。

    ``BadgeScope`` 决定**问谁**：

    - ``SELF``：只对 ``(seat, skill_id)`` 真在 :func:`sgs.skills.resolve_instances` 里的座位
      调构造器（缺省 ``include_suppressed=False``）。这道**实例闸**是"技能失效 / 失去 ⇒
      标签自动不画"的唯一判据，也是 06 票【父荫】要的"有效"判据——**不**按技能 id 猜。
    - ``ANY_SEAT``：对每个座位各调一次（【雄乱】/【义绝】/【铁骑】画在目标身上），画不画由
      构造器自己读引擎既有读口决定（这一档**不能**按"有没有持有者"整档跳过：【断肠】的标签
      落在击杀者身上，而它的持有者此时已经阵亡、实例早就不在解析里）。
    - ``TABLE``：**整桌一次**：把本技能的存活实例（上面那一份解析结果里按 skill id 切出来）
      整个交给构造器，构造器返回 ``{seat: payload}``。用于"一次查询就能得出全部目标座位"的
      判据（【激将】的带座号位段）；写成 ``ANY_SEAT`` 就是每座位重查一遍全桌，8 人局每次
      采样 64 次实例解析（见 `BadgeScope.TABLE` 的文档）。

    ``resolve_instances`` 每次快照只解析一次（三个档共用这一份，``SELF`` 的实例闸与
    ``TABLE`` 的输入是同一份结果）。

    值形状 = ``座位号 → [{"tag", "label", "parts"?}, …]``；顺序 = 登记表的迭代序（同一座位
    有多条标签时次序稳定）。
    """
    resolved = resolve_instances(state)
    held = {(instance.owner, instance.skill_id) for instance in resolved}
    out: dict[int, list[dict[str, Any]]] = {}
    for skill_id, specs in BADGE_PROVIDERS.items():
        for scope, builder in specs:
            if scope is BadgeScope.TABLE:
                instances = tuple(
                    instance for instance in resolved if instance.skill_id == skill_id
                )
                table = cast(TableBadgeBuilder, builder)(state, instances)
                for seat, payload in table.items():
                    out.setdefault(int(seat), []).append(payload)
                continue
            for player in state.players:
                seat = int(player.seat)
                if scope is BadgeScope.SELF and (seat, skill_id) not in held:
                    continue
                payload = cast(BadgeBuilder, builder)(state, seat)
                if payload is None:
                    continue
                out.setdefault(seat, []).append(payload)
    return out


def seat_hero_tags(
    state: Any, seat: int, *, badges: Iterable[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """一个座位武将块上的**状态标签**（B；纯显示层，不进 ``PlayerView`` / 记录流）。

    两段，次序固定：

    1. **通用派生量**先放，三条并列（票 03 起），次序 = 临时 → 永久手牌 → 永久攻击：
       - ``Player.hand_limit_bonus`` 非 0 ⇒ 「手牌上限+N」（既有的临时档，一字不改）；
       - ``Player.permanent_hand_limit_bonus`` 非 0 ⇒ 「手牌上限永久+N」；
       - ``Player.attack_range_bonus`` 非 0 ⇒ 「攻击距离永久+N」。
       三条都不属于任何一条技能（多种效果都能改这两个量）⇒ 留在原处，走在登记表产物之前；
       判据只读座位字段、不查 ``CATALOG``（与「手牌上限+N」同一条通道）。
    2. 再接**登记表产物**（:data:`BADGE_PROVIDERS`）：每个座位的那几条由
       :func:`_badge_tags` 统一算好、由调用方**逐座位**传进来（``badges``）——快照里只有
       一次 ``resolve_instances``，不按座位重解。不传就现算一份（直接调用本函数的人得到
       同样的结果，只是多解析一次）。

    标签只带 ``tag`` / ``label``（需要逐段上色时另带 ``parts``，需要悬浮说明时另带纯文本
    ``description``——huangfusong 票 03 的「整肃-擂进」是第一位消费者；skill-detail-ux
    票 04 起术语标签「幽思境」/「鸷烈境」也带术语表解释，取自 ``descriptions.json``），
    不把效果文案抄到每张牌上。
    """
    player = state.player(seat)
    tags: list[dict[str, Any]] = []
    bonus = int(getattr(player, "hand_limit_bonus", 0) or 0)
    if bonus:
        tags.append({"tag": "hand_limit_bonus", "label": f"手牌上限{bonus:+d}"})
    permanent_limit = int(getattr(player, "permanent_hand_limit_bonus", 0) or 0)
    if permanent_limit:
        tags.append(
            {
                "tag": "hand_limit_permanent_bonus",
                "label": f"手牌上限永久{permanent_limit:+d}",
            }
        )
    range_bonus = int(getattr(player, "attack_range_bonus", 0) or 0)
    if range_bonus:
        tags.append(
            {
                "tag": "attack_range_permanent_bonus",
                "label": f"攻击距离永久{range_bonus:+d}",
            }
        )
    if badges is None:
        badges = _badge_tags(state).get(int(seat), ())
    tags.extend(badges)
    return tags


def seat_skill_display(session: Session, seat: int) -> list[dict[str, Any]]:
    """一个座位**详情模态**的只读技能清单（U1-06）。

    口径（spec §3.2「详情里的装备技能 = 当前装备区 + 虚拟装备」）：

    - **武将技能**读公开武将面（``Hero.skills``），**不**经 ``resolve_instances``——
      后者只解析**存活实例**（死者不能发动技能），而阵亡武将的详情仍要开得出来；
      主公技照旧按 ``player.identity`` 门控（非主公的武将牌上没有它）。
    - **☆ 技能**（``HeroSkill.granted_by`` 非空）**获得 / 视为拥有后才出现**：它的实例
      来自"获得"（``Player.granted_skills``）或"派生"（``SkillSourceKind.DERIVED``），
      未获得时武将牌上根本没有它——这不是"有但不生效"，故这里按解析序（含失效的实例）
      决定列不列，而不是把武将面的全铺出来。
    - **附随技能**（bingshi-shi-lusu 票 01）同样在这里补列：它由主技能挂到**这个座位**
      身上（``DERIVED`` 实例带 ``source_skill_id``），既不在武将面、也不在
      ``granted_skills`` 里；名字取**来源技能**的显示名，另带 ``source`` /
      ``source_label``（「来自势鲁肃的好施」）。同座位旧档（夏侯霸 ☆）已被武将面那一支
      收进 ``seen``，不会重复。
    - **三态**（M6 票 19）：``lost`` = 在 ``Player.lost_skills`` 里（武将面不删，故仍列；
      这枚记号**不是封禁**——``grant_skill`` 获得同一 id 时擦掉它，条目回到 ``active``）；
      ``suppressed`` = 实例还在、但被座位级失效记录挡在解析之外（锁定技不受影响）——
      判据与引擎同源：``resolve_instances`` 解析两次（含 / 不含失效）再作差。
      **``lost`` 只对"武将牌上原有"的技能生效**：``Player.granted_skills`` 里的**外来**技能
      失去之后整条不列（用户 2026-11-06 验收口径——留一行划掉的名字会让人以为武将牌丢了
      个技能，而它从来没写在牌上）。
    - **装备技能** = 装备区里的实体牌（``equip.<牌名 id>``）+ ``virtual_equipment``
      的虚拟授予（不占牌守恒，如【八阵】）。顺序 = 武将技能 → 获得（☆）→ 实体装备 →
      虚拟装备 → 附随技能 → 模式规则技能。
    - **模式规则技能**（``GLOBAL`` 来源，doudizhu 票 09 / spec §1.3 «在地主的技能清单 /
      详情里出现»）：``Player.global_skills`` 里的地主席技能（飞扬 / 跋扈）不挂任何武将牌、
      也不在 ``granted_skills`` 里，前面几段都列不到——从解析层（含失效的实例）补列，
      与 ``build_skills`` 所列同一批 ``GLOBAL`` 实例（名字走 ``_skill_display_name``）。
    - **只读展示**：不带 ``available`` / ``preactivated`` / ``ui.convert_sources``；
      那三样会读出当前询问与本人手牌，给到别的座位就是暗置信息。``ui.passive``
      是技能定义上的公开类别，详情用它标「被动技」。
    """
    state = session.engine.state
    player = state.player(seat)
    overlay = _session_skill_overlay(session)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    resolved = {instance.skill_id for instance in resolve_instances(state) if instance.owner == seat}
    # 含失效的实例**只解析一次**：下面既要用它的 id 集判三态，也要用它的实例补列附随技能。
    with_suppressed_instances = tuple(
        instance
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == seat
    )
    with_suppressed = {instance.skill_id for instance in with_suppressed_instances}
    suppressed = with_suppressed - resolved
    lost = set(player.lost_skills)
    granted = set(player.granted_skills)

    def state_of(skill_id: str) -> str:
        if skill_id in lost:
            return "lost"
        if skill_id in suppressed:
            return "suppressed"
        return "active"

    def add(
        definition: Any, name: str | None, *, star: bool = False
    ) -> dict[str, Any] | None:
        if definition is None or name is None or definition.skill_id in seen:
            return None
        seen.add(definition.skill_id)
        entry = _skill_entry(
            definition,
            name,
            star=star,
            state=state_of(definition.skill_id),
            game_state=state,
            seat=seat,
            overlay=overlay,
        )
        entry["ui"] = {"passive": _is_passive_skill(definition)}
        # 限定 / 觉醒的整局状态：与 `build_skills` 同一份引擎只读口、同一组键名。详情窗
        # 也要能回答「这条限定技用过没有 / 这条觉醒技觉醒没有」——两条都是明置事实，
        # 放进只读清单不泄露手牌或当前询问。
        if entry["skill_type"] == "LIMITED":
            entry["limited_used"] = limited_skill_used(state, seat, definition.skill_id)
        elif entry["skill_type"] == "AWAKENING":
            entry["awakened"] = awakening_skill_awakened(
                state, seat, definition.skill_id
            )
        out.append(entry)
        return entry

    hero = hero_by_id(player.hero, pack_id=state.pack_id) if player.hero else None
    if hero is not None:
        for skill in hero.skills:
            # diy-heroes 票 04：条目可能带显式 skill_id（引用别的武将名下已登记的技能），
            # 故派生走数据层唯一读取口，不在这里按短 id 重拼一遍。
            skill_id = hero_card_skill_id(hero, skill)
            definition = CATALOG.get(skill_id)
            if definition is None:
                continue
            if skill_id in LORD_SKILL_IDS and not lord_skill_allowed(
                player.identity, skill_id
            ):
                continue
            # ☆ 技能只来自"获得 / 视为拥有"：未获得时武将牌上没有它（载体解析的结构事实）。
            # 派生技能（``DERIVED``，夏侯霸票 02）不在 `granted_skills` 里，但它在解析序里
            # ——`with_suppressed` 有它（含被单独失效的）就列出来；A 被失效 / 失去时
            # 派生层不产出它，这里自然也不列（= 失去）。
            if (
                skill.granted_by is not None
                and skill_id not in granted
                and skill_id not in with_suppressed
            ):
                continue
            add(definition, skill.name, star=skill.granted_by is not None)
    # 武将面之外的**获得**技能（如将来"获得别人的技能"）：名字只能从数据表反查。
    for skill_id in player.granted_skills:
        if skill_id in seen:
            continue
        if skill_id in lost:
            # **外来**技能失去之后整条不列（用户 2026-11-06 验收口径）：它的武将牌上
            # 从来没有这一条，"划掉 + 失去标签"只该留给**牌上原有**的技能（上面那一支，
            # 如【义起】失去【从讨】）。两者读同一条 ``Player.lost_skills``，区分只在
            # "武将面上有没有这个条目"。
            continue
        definition = CATALOG.get(skill_id)
        if definition is None:
            continue
        short = skill_id.rsplit(".", 1)[-1]
        star = bool(
            hero is not None
            and any(
                hero_card_skill_id(hero, skill) == skill_id
                and skill.granted_by is not None
                for skill in hero.skills
            )
        )
        add(definition, _skill_display_name(state, skill_id) or short, star=star)
    for card_id in player.equip:
        card = state.card(card_id)
        add(CATALOG.get(f"equip.{card.type}"), _card_type_name(state, card.type))
    for grant in player.virtual_equipment:
        definition = CATALOG.get(grant)
        if definition is None:
            continue
        type_id = (
            definition.skill_id[len("equip.") :]
            if definition.skill_id.startswith("equip.")
            else None
        )
        add(definition, _card_type_name(state, type_id) if type_id else definition.skill_id)
    # **附随技能**（bingshi-shi-lusu 票 01）：主技能挂到**这个座位**身上的镜像。它既不在
    # 武将面、也不在 ``granted_skills`` 里，故前面几段都列不到——只从解析层补列
    # ``owner == seat`` 的 ``DERIVED`` 实例。名字取**来源技能**的显示名（好施的 B 在目标
    # 这里仍叫「好施」），并标出来源（「来自势鲁肃的好施」）；同座位旧档（夏侯霸 ☆）已被
    # 上面武将面那一支加进 ``seen``，这里自然跳过。
    for instance in with_suppressed_instances:
        if instance.source.kind is not SkillSourceKind.DERIVED:
            continue
        source_skill_id = instance.source.source_skill_id
        if source_skill_id is None:
            continue  # 同座位派生：名字 / ☆ 标记都归武将面那一支
        if instance.skill_id in granted or instance.skill_id in seen:
            continue
        source_name = _skill_display_name(state, source_skill_id)
        name = source_name or _skill_display_name(state, instance.skill_id)
        entry = add(instance.definition, name)
        if entry is None:
            continue
        source_owner = instance.source.source_owner
        owner_name = (
            _seat_name(state, source_owner) if source_owner is not None else None
        )
        entry["source"] = {
            "seat": source_owner,
            "skill_id": source_skill_id,
            "name": source_name,
        }
        if owner_name and source_name:
            entry["source_label"] = f"来自{owner_name}的{source_name}"
    # **模式规则技能**（`GLOBAL` 来源，doudizhu 票 09 / spec §1.3）：`Player.global_skills`
    # 里的地主席技能不挂武将牌、也不在 `granted_skills` 里，前面几段都列不到——从解析层
    # （含失效的实例）补列，与 `build_skills` 所列同一批 `GLOBAL` 实例。今天唯一的
    # 生产者 = 地主的飞扬 / 跋扈；没有 global 授予的局这一段零动作。
    for instance in with_suppressed_instances:
        if instance.source.kind is not SkillSourceKind.GLOBAL:
            continue
        if instance.skill_id in seen:
            continue
        add(instance.definition, _skill_display_name(state, instance.skill_id))
    return out


def build_skills(session: Session, seat: int) -> list[dict[str, Any]]:
    """``seat`` 的**技能清单**（刀 4）：名称 / 类型 / 是否锁定 / **此刻是否可用**。

    三件事必须说清，否则这条清单是编的：

    - **谁的技能**：技能实例由 ``sgs.skills.resolve_instances`` 解析，它已经含身份门控
      （非主公的武将牌上**没有**主公技），故"有的技能"不是前端猜的；
    - **什么类型**：``locked`` 是官方"牌面有没有『可以』"的逐字判据，中文名与
      ``skill_type`` 取自**武将面数据**（`HeroSkill.name` / `.skill_type`）；"获得"来的
      技能（载体 ``GRANTED``，如【义起】授予的【武圣】【咆哮】）在**本人**武将面上没有
      条目，名字按目录反查（:func:`_skill_display_name`，与详情页同一份）；W4-fix-3 起
      ``ui.passive`` 另标"触发技"（有钩子 / 接缝且无主动入口，见
      :func:`_is_passive_skill`）——**不改** ``skill_type`` 的语义；
    - **此刻能不能用**：`available` = 当前挂起的询问里有没有针对这个技能的
      ``ActivateSkill`` 候选。**不去问引擎"这个技能满不满足条件"**——那是第二条真源。

    清单还保留 ``state = suppressed`` 的非锁定技：实例仍在武将牌上，只是被座位级失效
    记录挡在解析之外。它不可发动、也不给转化来源，但界面要在按钮上画"有但被挡住"
    （禁止图标）——不能让它整条消失。``lost`` 是另一种语义（实例不再存在），仍不列。
    **附随技能**（bingshi-shi-lusu 票 01）由解析层直接列在这里（``owner == seat`` 的
    ``DERIVED`` 实例）：名字取来源技能、另带 ``source`` / ``source_label``——它不占
    武将面，也不在 ``granted_skills`` 里，故上面两条通道都列不到它。
    只列 ``seat`` 自己的实例（带可用性 / 转化来源）；武将详情用的**公开只读**
    清单是 :func:`seat_skill_display`——它按武将牌 + 装备区给所有座位，不含可用性，
    故不会把当前询问或本人手牌带给别人。
    """
    state = session.engine.state
    pending = session.pending
    overlay = _session_skill_overlay(session)
    actions = tuple(pending.legal_actions) if pending is not None else ()
    offered = {
        action.skill_id
        for action in actions
        if action.kind == "ActivateSkill"
    }
    # W4-1：**预发动清单也是可用性的一份**。已翻到预发动的技能不再有骨架候选，可用性
    # 只剩 ``PLAY_PHASE.preactivations``（主动入口）与 ``SKILL_ACTIVATION.preactivation``
    # （被动入口）——两者都从询问里读，不另问引擎"满不满足条件"。
    # W4-fix-2：转化技的候选已从 ``legal_actions`` 收回，可用性同样由转化清单
    # （``transform_preactivations``）回答。
    if pending is not None:
        offered.update((getattr(pending, "preactivations", None) or {}).keys())
        offered.update((getattr(pending, "transform_preactivations", None) or {}).keys())
        if getattr(pending, "preactivation", ()):
            offered.add(str(getattr(pending, "skill_id", "")))
    hand = tuple(state.player(seat).hand)
    virtual = _virtual_index(pending, state, owner=seat) if pending is not None else {}
    hero_id = state.players[seat].hero
    names: dict[str, tuple[str, str, bool]] = {}
    if hero_id is not None:
        hero = hero_by_id(hero_id, pack_id=state.pack_id)
        if hero is not None:
            # 票 08 A：键 = 条目的**解析后**全限定 id（数据层唯一派生口），不是短 id ——
            # 显式 skill_id 的行键与目标技能末段可以不同，按末段撞会查不到名字 / ☆ 标记。
            # 第三项 = ☆ 标记（M6 票 19：觉醒后出现的技能在按钮上也标出来）。
            names = {
                hero_card_skill_id(hero, skill): (
                    skill.name,
                    getattr(skill.skill_type, "value", str(skill.skill_type)),
                    skill.granted_by is not None,
                )
                for skill in hero.skills
            }

    # 失效 = 含失效解析时还在、正常解析时不在（与 `seat_skill_display` 同一判据）：
    # 不能只拿正常解析的结果遍历，否则被【铁骑】封锁的技能会从按钮区整条消失。
    resolved_ids = {
        instance.skill_id for instance in resolve_instances(state) if instance.owner == seat
    }
    out: list[dict[str, Any]] = []
    asked_here = pending is not None and int(getattr(pending, "actor", -1)) == seat
    instances = resolve_instances(state, include_suppressed=True)
    # **我本人**有的技能 id（含失效的实例：它还在武将牌上，只是被挡住）。跨座位准入用它把
    # "候选由谁解释"定下来（bug-batch 票 01 / R12）：候选生成口给"需要牌"的提供者追加
    # ``ActivateSkill`` 时要求 ``ctx.owner == ctx.subject``（`ProviderWindows.offers`），
    # 故"我有一条同 id 的实例"⇒ 这条候选已被**我的**实例解释，别人的同 id 实例不是它的
    # 来源（两张【八卦阵】分属两人时旧的 `skill_id in offered` 判断会把别人那条也列出来）。
    own_ids = {instance.skill_id for instance in instances if instance.owner == seat}
    # 清单按 `(owner, skill_id)` 去重（R12）：跨座位的同 id 实例因此不会被折叠掉、也不会
    # 重复出现；条目带 `owner`，界面 / 之后的读取方按它认"这是谁的实例"。
    seen: set[tuple[int, str]] = set()
    for instance in instances:
        if instance.source.kind in (
            SkillSourceKind.MARKER,
            SkillSourceKind.CARD_TAG,
            SkillSourceKind.REALM,
        ):
            # **标记自身效果**不是技能（lei-shenganning 票 01）：它由 ``Marker.effect`` 指向
            # 一条效果定义，持有者并没有"学会"任何东西——列进按钮区就会出现一个
            # 点不动的幻影技能（名字还只能是短 id）。效果本身照常生效（实例由
            # ``resolve_instances`` 产出，钩子 / 修饰器读它），这里只把它挡在**技能清单**
            # 这一面之外。``seat_skill_display`` 走的是武将面 / 装备区，本来就看不到它。
            # **魔境效果**（mo-realm 票 02，同一条姿态）：魔境是引擎级状态、不是武将牌上的
            # 技能 ⇒ 不列进按钮区（今天靠 `SELF` 的魔境标签显示）。
            continue
        cross_seat = instance.owner != seat
        definition = instance.definition
        # 跨座位授予（feng-zhangjiao 票 01：张角【黄天】——别的座位的技能、此刻发给我）。
        # 两条准入，缺一不列，**其余别人的技能一条都不列**（否则每个座位都会看到全场技能）：
        #   ① 这一问是问我、且候选里真有**我的**实例 ⇒ 列出来（可点亮）。"有我的实例"是
        #      R12 补上的那一半（bug-batch 票 01）：候选已被我本人那条解释时，别人的同 id
        #      实例不是它的来源（两张【八卦阵】分属两人 ⇒ 旧判断会多出一个同 id 按钮）；
        #      反之我一条都没有 ⇒ 这条候选只可能来自跨座位授予（【黄天】），照列；
        #   ② **主公技授予同势力座位**：同势力的座位**恒列**（`available` 照旧读候选，
        #      没有可交的牌 ⇒ 画灰）。用户实机报障（2026-11-02 验收）：手里没有
        #      【闪】/【闪电】时这条技能整条消失，玩家看不出"技能在、只是我这会儿没牌可交"。
        #      它不是信息泄露：主公技在武将面公开，且这些座位本来就是它的合法发动者。
        lord_grant = (
            cross_seat
            # 判据读 `LORD_SKILL_IDS`（= `catalog.lord_skill_ids()` 的 import 期快照）：它由
            # `_is_lord_skill` 派生——`skill_type is LORD` **或**正交位 `SkillDef.lord_skill`
            # （yijiang-2015 曹叡票 Q1：【兴衰】是 `LIMITED` 的主公技）。
            and instance.skill_id in LORD_SKILL_IDS
            and state.player(seat).kingdom is not None
            and state.player(seat).kingdom is state.player(instance.owner).kingdom
        )
        if cross_seat and not (
            lord_grant
            or (
                asked_here
                and instance.skill_id in offered
                and instance.skill_id not in own_ids
            )
        ):
            continue
        # R12：清单按 `(owner, skill_id)` 去重（`resolve_instances` 已按同一对字段去重，这里
        # 是**清单**自己的一道兜底：将来换解析入口也不会把同一条画成两个按钮）。
        mark = (int(instance.owner), str(instance.skill_id))
        if mark in seen:
            continue
        seen.add(mark)
        suppressed = (not cross_seat) and instance.skill_id not in resolved_ids
        name, skill_type, star = names.get(
            instance.skill_id,
            (None, getattr(definition.skill_type, "value", str(definition.skill_type)), False),
        )
        if name is None and definition.skill_id.startswith("equip."):
            # 装备技能没有**武将面**的名字：中文名取它所依附的**装备牌名**
            # （``equip.crossbow`` → 诸葛连弩）。装备与武将技能同列，界面据 ``carrier``
            # 分别标注（报障：装备技能此前整条被略去）。
            name = _card_type_name(state, definition.skill_id[len("equip.") :])
        source_skill_id = (
            instance.source.source_skill_id
            if instance.source.kind is SkillSourceKind.DERIVED
            else None
        )
        if name is None and source_skill_id is not None:
            # **附随技能**（bingshi-shi-lusu 票 01）：B 是独立 id、不在武将面 / 数据表的
            # 短名表里；显示名取**来源技能**（好施的 B 在目标这里仍叫「好施」）。
            name = _skill_display_name(state, source_skill_id)
        if name is None:
            # **获得**来的技能没有**本人**武将牌可查：``names`` 只索引持有者的武将面
            # （解析后 id → 名字），而"获得别人的技能"（韬·刘备【义起】授予的 ☆【武圣】
            # /【咆哮】）的 id 根本不在那张表里。此前这里直接 ``continue``，于是
            # 授予之后按钮区一条都不出现（武将详情页看得见，因为那边走的是
            # :func:`seat_skill_display` 的 ``_skill_display_name`` 反查）——用户实机
            # 报障：义起发动后没有【武圣】【咆哮】，两条都点不到。
            name = _skill_display_name(state, instance.skill_id)
        if name is None:
            continue
        entry = _skill_entry(
            definition,
            name,
            skill_type=skill_type,
            star=star,
            state="suppressed" if suppressed else "active",
            # 等级跟着**实例持有者**走（票 05 的「每座位一份」）：跨座位授予的【黄天】在
            # 同势力座位的按钮区照列，但"这条技能几级"问的是持有者那份状态。
            game_state=state,
            seat=int(instance.owner),
            overlay=overlay,
        )
        ui = _skill_ui(definition, actions, hand, virtual)
        if suppressed:
            # 失效时没有任何入口：转化来源也不能画（否则按钮看起来还能点）。
            ui["convert_sources"] = []
        entry.update(
            {
                # R12：**这是谁的实例**（本人 / 跨座位授予的别人实例）。去重键的另一半，
                # 界面按它认"点的是谁的技能"；它不是隐藏信息（技能在武将面 / 装备区公开）。
                "owner": int(instance.owner),
                "available": False if suppressed else definition.skill_id in offered,
                # W4-2：这条技能是否已翻到预发动。界面据此**只**走清单入口（不再把骨架
                # 候选画成"发动技能 XXX"选项）；它是声明上的开关，不是第二条合法性判据。
                "preactivated": False if suppressed else bool(definition.preactivated),
                # 界面怎么摆这个技能：转化来源牌（【龙胆】）。**纯表现层派生**，只读候选与
                # 实例声明，不参与任何合法性判定。
                "ui": ui,
            }
        )
        if source_skill_id is not None:
            # **附随技能**的来源标注（bingshi-shi-lusu 票 01）：「来自势鲁肃的好施」。
            # 与详情页 `seat_skill_display` 同一组键；技能名取来源技能，效果好坏的"你"也指
            # 来源持有者。不泄露任何暗置信息（技能与来源都在武将面上公开）。
            source_owner = instance.source.source_owner
            owner_name = (
                _seat_name(state, source_owner) if source_owner is not None else None
            )
            source_name = _skill_display_name(state, source_skill_id)
            entry["source"] = {
                "seat": source_owner,
                "skill_id": source_skill_id,
                "name": source_name,
            }
            if owner_name and source_name:
                entry["source_label"] = f"来自{owner_name}的{source_name}"
        if not cross_seat:
            appearance = _appearance_entry(state, seat, definition, suppressed=suppressed)
            if appearance is not None:
                entry["appearance"] = appearance
        # 限定 / 觉醒的**整局状态**（2026-12-04 牌桌 UI 套件）：两条都是公开事实（限定技
        # 用过之后武将牌旁边会留记录、觉醒是明置的），且**不是**"此刻能不能发动"（那由
        # `available` 回答）。界面据它们画「已用 / 未用」「已觉醒 / 未觉醒」，不再从
        # 「这条技能还在不在清单里」猜（觉醒技整局都在清单里，限定技用完也还在）。
        # 判据只走引擎的两个只读口（`include_suppressed=True`：失效 ≠ 没用过 / 没觉醒）。
        if entry["skill_type"] == "LIMITED":
            entry["limited_used"] = limited_skill_used(
                state, int(instance.owner), str(instance.skill_id)
            )
        elif entry["skill_type"] == "AWAKENING":
            entry["awakened"] = awakening_skill_awakened(
                state, int(instance.owner), str(instance.skill_id)
            )
        out.append(entry)
    # U1-06：按钮区顺序 = 武将技能在前、装备技能在后；同组内沿用原来的
    # （锁定 / 被动靠后、id 稳定）键，故既有读取口不会因排序改动而漂。
    # R12：清单现在可能同时有"别人的同 id 实例"（跨座位授予）⇒ `owner` 进排序键，顺序仍全序。
    out.sort(
        key=lambda item: (
            item["carrier"] != "HERO",
            item["locked"],
            item["skill_id"],
            item["owner"],
        )
    )
    return out


# ---------------------------------------------------------------------------
# 技能外观组件（shan-baozuoci 票 05）：声明面 = `SkillDef.appearance`，数据面 = 自见载荷
# ---------------------------------------------------------------------------


def _avatar_appearance(
    state: Any, owner: int, *, selectable: Iterable[str] | None = None
) -> dict[str, Any]:
    """**化身**组件的数据（票 05 §3）：第一行 = 手里每一张化身牌，第二行 = 该牌的技能 + 全文。

    数据全部来自**技能自己写好的状态**（:attr:`~sgs.state.Player.avatar_cards`）+ 数据表，
    这里只负责装成显示用的形状，不判断任何"能不能选"：

    - ``cards[*].skills`` 列出该牌**非 ☆** 的全部技能（☆ 觉醒前不在武将牌上，列出来是幽灵）；
    - ``eligible`` = 该技能**合格**（无标签 / 锁定）——不合格的照旧列出、由界面画灰
      （用户 2026-11-13 的 Q4，与【天成】的 ``disabled`` 同一姿态）；
    - ``current`` = 当前视为拥有的那条（``null`` = 还没选过 / 已失去）；
    - ``selectable`` = **本次询问**真正可点的技能集合（只在发动面上给）：它等于询问自己的
      选项闭集，故前端不必再猜"合格 ∩ 本次候选"。

    合格判据与引擎的候选面共用 :func:`sgs.skills.zuoci.avatar_skill_rows` 一处，前端零派生。
    """
    held = tuple(getattr(state.player(owner), "avatar_cards", ()) or ())
    current_skill = current_avatar_skill(state, owner)
    current_hero: str | None = None
    cards: list[dict[str, Any]] = []
    for hero_id in held:
        hero = hero_by_id(hero_id, pack_id=state.pack_id)
        if hero is None:  # pragma: no cover - 数据面缺牌（不可能：化身牌来自武将表）
            continue
        rows = [
            {
                "skill_id": skill_id,
                "name": skill_name_on(hero, skill_id),
                "text": skill_description(skill_id),
                "eligible": eligible,
                "selected": skill_id == current_skill,
            }
            for skill_id, eligible in avatar_skill_rows(hero_id, pack_id=state.pack_id)
        ]
        if any(row["selected"] for row in rows):
            current_hero = hero_id
        cards.append(
            {
                "hero_id": hero.id,
                "name": hero.name,
                "skills": rows,
            }
        )
    payload: dict[str, Any] = {
        "kind": AppearanceKind.AVATAR.value,
        "cards": cards,
        "current": (
            None
            if current_skill is None
            else {"hero_id": current_hero, "skill_id": current_skill}
        ),
    }
    if selectable is not None:
        payload["selectable"] = list(dict.fromkeys(str(item) for item in selectable))
    return payload




APPEARANCE_BUILDERS: Mapping[AppearanceKind, Any] = MappingProxyType(
    {AppearanceKind.AVATAR: _avatar_appearance}
)
"""外观组件种类 → 它的**数据构造器**（唯一登记处；票 05）。

签名 ``(state, owner, *, selectable=None) -> dict``：``state`` = ``GameState``、``owner`` =
技能持有者（**自见载荷**：只对本人构造）。加一个 :class:`~sgs.skills.AppearanceKind` 成员
必须同票在这里加一行，`tests/test_web.py` 按闭集核（漏登即红）。"""


def _appearance_entry(
    state: Any, seat: int, definition: Any, *, suppressed: bool
) -> dict[str, Any] | None:
    """技能按钮上的 ``appearance``（只读面）；``None`` = 这条技能不带这个键。

    三条都满足才给：声明了组件、**没失效**（失效时没有入口，与 ``ui.convert_sources``
    同一姿态）、且手里真有可显示的数据（用户 Q3：没有化身牌 ⇒ 不开弹窗，按钮也不出现
    ——判据在这里判一次，界面不另判）。
    """
    kind = getattr(definition, "appearance", None)
    if kind is None or suppressed:
        return None
    # 数据面读的是**这一座位**的库（化身牌住 `Player.avatar_cards`）⇒ 只对自己的实例挂。
    # 跨座位授予（主公技授予同势力座位）的技能此刻列在别的人身上，它的库不是我的；
    # 挂上去画出来的是"我的"库，等于把别人的技能画成我的外观组件（fail-closed 不给）。
    payload = _appearance_payload(state, seat, kind)
    if payload is None or not payload.get("cards"):
        return None
    return payload


def _appearance_payload(
    state: Any, owner: int, kind: AppearanceKind, *, selectable: Iterable[str] | None = None
) -> dict[str, Any] | None:
    """任意 kind 的数据构造口（``APPEARANCE_BUILDERS`` 的**唯一**读取面）；未登记 ⇒ ``None``。

    两处消费（只读面 :func:`_appearance_entry` / 发动面 :func:`pending_payload`）都走这里，
    "查表 + 缺登即无"只写一次。
    """
    builder = APPEARANCE_BUILDERS.get(kind)
    return None if builder is None else builder(state, owner, selectable=selectable)


def _appearance_kind_of_query(query: Query) -> AppearanceKind | None:
    """这条询问是不是某条**带外观组件**的技能发出来的（是 ⇒ 它的 kind）。

    判据只读**声明**（``query.skill_id`` → ``SkillDef.appearance``），不按选项值 / 技能 id
    名单猜——与 ``isShowHeroCardStep`` 读 ``hero_card`` 形状同一条纪律。``skill_id`` 带步骤
    后缀（① ``hero.zuoci.huashen:start``、② 流水线步 ``huashen:skill``），故走
    :func:`_definition_of` 的短 id 反查（它不需要状态，只查目录）。

    因此**不需要引擎**也能判"这条询问是不是自见面"：抹载荷（非持有者那一路）照样跑得动，
    只有**构造**数据时才要 ``state``（化身库住座位状态里，拿不到就 fail-closed）。

    **多选面也认**（jie-shan-batch 票 04；界左慈【化身】② 选项 2 的 `SELECT_OPTIONS`
    询问里，选项 id 就是化身牌的武将名）：判据同一条（只在上面多认一种询问形状），
    它负责的只是**抹载荷**那一半——**挂载荷**仍只给单选面（`pending_payload` 里按
    `isinstance(query, SelectOptionQuery)` 判），否则多选载荷会被塞一份用不上的
    `appearance`。标版左慈今天没有任何 `SELECT_OPTIONS` 询问 ⇒ 既有载荷零变化。
    """
    if not isinstance(query, (SelectOptionQuery, SelectOptionsQuery)):
        return None
    skill_id = getattr(query, "skill_id", None)
    if not skill_id:
        return None
    definition = _definition_of(None, str(skill_id))
    return None if definition is None else getattr(definition, "appearance", None)


def _is_passive_skill(definition: Any) -> bool:
    """这条技能是不是**触发技（被动）**（W4-fix-3）：界面徽标据此写"被动技"。

    判据只看**声明面**的两件事：

    1. 有触发时机——``hooks``（时机钩子）或 ``seams``（帧内接缝）；
    2. **没有主动入口**——没有 :data:`~sgs.skills.ModifierPoint.CANDIDATES` 修饰器
       （引擎靠它把技能自己挂进候选，界面据此画"发动技能"）。

    刻意**不读** :attr:`SkillDef.skill_type`：那是 ``NORMAL`` / ``LORD`` 的身份门控闭集
    （主公技派生等别的东西都读它），不能借它表达"这一条是不是触发技"。【流离】是
    ``locked=False`` + 一个 ``USE_BECOME_TARGET`` 钩子的触发技，旧实现按
    "``skill_type == NORMAL`` ⇒ 主动技"一律标成主动（用户实机报障）。

    锁定技（``locked=True``）不在这里判：界面早已把锁定一律画成"锁定技 / 被动"。
    """
    if not (definition.hooks or definition.seams):
        return False
    return not any(
        modifier.point is ModifierPoint.CANDIDATES for modifier in definition.modifiers
    )


def _skill_ui(
    definition: Any,
    actions: tuple[Any, ...],
    hand: tuple[int, ...],
    virtual: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """一条技能的**界面提示**：它此刻要求玩家怎么点。

    ``convert_sources``：本技能此刻能转化为虚拟牌的**来源手牌 id**（【龙胆】的
    "一张【闪】当【杀】"）。转牌没有 ``ActivateSkill`` 候选，界面据这份来源清单
    让技能按钮点得动、并只高亮可转化的手牌。

    ``passive``（W4-fix-3）：这条技能是**触发技**（见 :func:`_is_passive_skill`）。
    界面徽标读它写"被动技"——判据住在这里而不是 ``SkillDef.skill_type`` 里，因为后者
    是身份门控的闭集、还要服务别的派生。

    W4-2 删掉了 ``manual`` / ``pick_cards`` / ``pick_seats``：A 族六条主动技全部走
    **预发动清单**，候选恒为"是否发动"的裸骨架（不再带 ``picks`` / ``choices``），故
    "多选手牌 → 点一位在场角色"的手选模式**没有生产者**（票 05 起就只剩遗留路径）。
    预发动清单本身由询问字段下发（``preactivations`` / ``preactivation``），不在这里。
    """
    del actions, hand  # 手选模式删除后，界面提示只剩 requirement 与转化来源
    skill_id = definition.skill_id
    return {
        "requirement": definition.requirement or "",
        "passive": _is_passive_skill(definition),
        "convert_sources": sorted(
            int(source)
            for source, aliases in virtual.items()
            if any(skill_id in alias["skill_ids"] for alias in aliases)
        ),
    }


def _query_summary(query: Query) -> dict[str, Any]:
    """询问的**公开摘要**：不带视角、不带候选（候选只随"当前挂起"给）。"""
    return {
        "seq": query.seq,
        "actor": query.actor,
        "kind": query.kind,
        "timing": query.timing.value,
        "prompt": query.prompt,
    }


# ---------------------------------------------------------------------------
# 询问窗口的"谁对谁做了什么"
# ---------------------------------------------------------------------------


def _seat_name(state: Any, seat: int) -> str | None:
    """座位上的武将中文名（没发武将 / 未知武将 ⇒ ``None``，不编名字）。"""
    hero_id = state.player(seat).hero
    if hero_id:
        hero = hero_by_id(hero_id, pack_id=state.pack_id)
        if hero is not None and hero.name:
            return hero.name
    return None


def _seat_label(state: Any, seat: int) -> str:
    """座位的中文人话："0号位郭嘉"（没发武将时退化成"0号位"）。"""
    name = _seat_name(state, seat)
    return f"{seat}号位{name}" if name else f"{seat}号位"


def _card_type_name(state: Any, type_id: str) -> str | None:
    """牌名 id → 中文牌名（装备技能的 ``skill_id`` 是 ``equip.<牌名 id>``）。"""
    for card_type in load_content_pack(state.pack_id).card_types:
        if card_type.id == type_id:
            return card_type.name
    return None


def _skill_hero_name(state: Any, skill_id: str) -> str | None:
    """技能 id → **技能原主**的显示名（skills-voice：借来的技能按原主找语音）。

    ``hero.guanyu.wusheng`` ⇒ ``关羽``——左慈【化身】借来的技能**仍带原主命名空间**，所以
    一个座位上的武将名不够用：台词素材在**原主**目录下（``关羽/…/voice/武圣/``）。

    装备（``equip.*``）/ 遗物 / NPC / 合成键（``yiji:give:0:0``）⇒ ``None``：调用方让前端
    回退到"座位上的武将"。
    """
    head = str(skill_id).split(":", 1)[0]
    parts = head.split(".")
    if len(parts) < 3 or parts[0] != "hero":
        return None
    hero = hero_by_id(parts[1], pack_id=state.pack_id)
    name = getattr(hero, "name", None) if hero is not None else None
    return str(name) if name else None


_VOICE_ONLY_SKILL_NAMES: Final[Mapping[str, str]] = MappingProxyType(
    {
        # mo-caozhi 票 01 / FW05：「幽思境」不是武将技能（角色独立状态），但它的台词素材住在
        # `voice/幽思境/`。引擎用这条**纯语音** id 公告"某人入境了"，接入层把它映射成中文名
        # ⇒ 前端按中文名查到那一组台词。它不进 `skills` 清单、不进记录流。
        "hero.mo_caozhi.yousijing": "幽思境",
        # §3.4：魔曹植本人使用【愁醴】时的专属台词（`voice/愁醴/`；别的角色用它按【酒】的声音，
        # 那一档走通用卡牌语音表，不经这里）。
        "hero.mo_caozhi.chouli": "愁醴",
    }
)
"""只出声、不出墨字的**语音类别** id → 显示名（没有 `SkillDef` 的伪技能）。"""


def _skill_display_name(state: Any, skill_id: str) -> str | None:
    """技能 id → 中文技能名。

    两种形态都要认：命名空间 id（``hero.guojia.yiji``）与**合成键**
    （``yiji:give:0:0``——用冒号把点号/轮号拼进缓存键）。前者带武将 id、可直接定位；
    后者只留短 id，按短 id 在**全部**武将技能里查。``equip.<牌名 id>`` 取牌名。

    **合成定义**（「标签自身效果」这类不在武将表技能清单里的定义，命名 ``<来源>_mark``）
    按**来源技能**的中文名取：``hero.feng_yujin.dingluan_mark`` ⇒ 「定乱」、
    ``hero.shen_ganning.jieying_mark`` ⇒ 「劫营」（用户 2026-11-07 报障：原先退回整串 id）。

    **统一兜底**（M7 票 34）：上面几条路都查不到的 id（遗物 ``relic.*``、NPC ``npc.*``，
    以及将来任何新来源）按 ``CATALOG`` 那条定义的显示文本取名（
    :func:`~sgs_web.display.catalog_skill_name`）——判据只是 "id 在 ``CATALOG`` 里"，
    **不按前缀特判**；查不到定义 / 定义没有文案仍返回 ``None``（调用方原样印 id，既有
    fail-soft 不变）。标准局里这些 id 不会出现 ⇒ 身份局载荷逐字节不变。
    """
    head = skill_id.split(":", 1)[0]
    alias = _VOICE_ONLY_SKILL_NAMES.get(head)
    if alias is not None:
        return alias
    if head.startswith("equip."):
        card_name = _card_type_name(state, head[len("equip.") :])
        return card_name if card_name is not None else catalog_skill_name(head)
    parts = head.split(".")
    short = parts[-1]
    heroes = load_hero_tables(state.pack_id)
    if len(parts) >= 3 and parts[0] == "hero":
        hero = hero_by_id(parts[1], pack_id=state.pack_id)
        pool = (hero,) if hero is not None else ()
    else:
        pool = tuple(hero for table in heroes for hero in table.heroes)

    def lookup(name: str) -> str | None:
        for hero in pool:
            if hero is None:
                continue
            for skill in hero.skills:
                if skill.id == name:
                    return skill.name
        return None

    name = lookup(short)
    if name is None:
        # **合成定义**的后缀表（zhujun 票 03 §6.1）：标记自身效果按 ``_mark``、界徐盛
        # 【破军】的归还段按 ``_return`` 回查来源技能的中文名（用户 2026-12-02 报障：
        # 同一时机面上原先印出整串 ``hero.xusheng_mobile.pojun_return``）。判据仍是"去掉
        # 后缀后能查到该武将的一条技能"，不按前缀特判。
        for suffix in ("_mark", "_return"):
            if short.endswith(suffix):
                name = lookup(short[: -len(suffix)])
                if name is not None:
                    break
    if name is not None:
        return name
    # M8 票 07 / 13：非武将技能（6 条遗物）走显示短名表；`CATALOG` 的 `requirement` 那句
    # 仍是最后的兜底（NPC / 装备 / 将来任何新来源），行为与 M7 票 34 一致。
    return non_hero_skill_name(head) or catalog_skill_name(head)


def _frame_targets(data: dict[str, Any]) -> list[int]:
    """帧载荷里的**当前目标**：``targets[cursor]``；多目标结算逐目标取一个。"""
    targets = tuple(data.get("targets", ()))
    if not targets:
        return []
    cursor = data.get("cursor")
    if isinstance(cursor, int) and 0 <= cursor < len(targets):
        return [int(targets[cursor])]
    return [int(seat) for seat in targets]


def _context_targets(query: Query, data: dict[str, Any]) -> list[int]:
    """这次询问针对的座位：询问自带的 ``target`` / ``dying`` 优先，否则读栈顶帧的当前目标。

    "当前目标"用 ``RESOLVE`` 帧的 ``cursor`` 取——多目标锦囊逐目标结算时，
    询问窗口的人话应当是"对**这个**目标"，而不是把全部目标列一遍。
    """
    target = getattr(query, "target", None)
    if target is not None:
        return [int(target)]
    dying = getattr(query, "dying", None)
    if dying is not None:
        return [int(dying)]
    return _frame_targets(data)


def _nullified_frame(engine: Any, data: dict[str, Any]) -> dict[str, Any]:
    """顺着帧私有 ``cancel_target`` 找到**被无懈的那一层**帧载荷。

    无懈自身的 ``RESOLVE`` 帧 ``targets = ()``，"当前目标"退回 ``source``（= 无懈使用者），
    于是嵌套无懈窗口会写成"1号位对1号位使用无懈可击"（看起来像自己无懈自己）。
    无懈的载荷里记着它指向哪一层的哪个目标（``cancel_target``），故这里原地回溯——
    嵌套多层的无懈会一路跳到最外层那张**牌**。找不到父帧时返回原载荷（fail-soft，不编话）。
    """
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    seen: set[int] = set()
    while getattr(data.get("card"), "type", None) == "nullify":
        cancel = data.get("cancel_target")
        if not isinstance(cancel, tuple) or len(cancel) != 2:
            return data
        parent_id = cancel[0]
        if parent_id in seen:
            return data
        seen.add(parent_id)
        parent = next((frame for frame in frames if frame.frame_id == parent_id), None)
        if parent is None:
            return data
        data = parent.data
    return data


def _distribution_payload(engine: Any, query: Query | None) -> dict[str, Any] | None:
    """``DISTRIBUTE`` 询问的**展示事实**：每个可分配座位的人话标签 + 两个上限。

    字段：``seats`` = ``[{"seat", "name", "label", "max"}]``（座位升序，与候选枚举同序）、
    ``max_total`` / ``per_seat_max``。上限本身也在询问模型里（同一份真源），这里重复下发
    只为让界面读一处；非 ``DISTRIBUTE`` 的询问返回 ``None``（键恒在，读取方契约）。
    """
    if query is None or getattr(query, "kind", None) != QueryKind.DISTRIBUTE.value:
        return None
    state = engine.state
    per_seat = int(getattr(query, "per_seat_max", 3))
    seats = tuple(getattr(query, "seats", ()) or ())
    return {
        "max_total": int(getattr(query, "max_total", 3)),
        "per_seat_max": per_seat,
        "seats": [
            {
                "seat": int(seat),
                "name": _seat_name(state, int(seat)),
                "label": _seat_label(state, int(seat)),
                "max": per_seat,
            }
            for seat in seats
        ],
    }


def option_seats(query: Query) -> dict[str, int]:
    """``SELECT_OPTION`` 里形如 ``seat:N`` 的选项 → 座位；其余询问 / 选项一律空 dict。

    界面据此把座位画成**可点的**（【遗计】的"交给谁"），省得玩家去读 ``选项：seat:3``
    这种报文串。解析放在服务端、前端只读数据——"界面不裁决规则"这条纪律因此不受影响。
    前缀读 :data:`sgs.skills.SEAT_PREFIX`（W6-06b：接入层的单一真源，不在这里抄字面量）。
    """
    options = getattr(query, "options", None)
    if options is None:
        return {}
    out: dict[str, int] = {}
    for option in options:
        if isinstance(option, str) and option.startswith(SEAT_PREFIX):
            try:
                out[option] = int(option.removeprefix(SEAT_PREFIX))
            except ValueError:
                continue
    return out


def option_source(engine: Any, query: Query | None) -> dict[str, Any] | None:
    """``SELECT_OPTION`` 的"这项令谁做"的**展示事实**（M5-bugfix：雌雄双股剑）。

    一次性选项步（当前唯一生产者 = ``equip.double_sword``）的应答者是**目标**，而
    「令……摸一张牌」里的"……"是**这次使用的来源**（雌雄的持有者）。前端不能按"谁的回合 /
    谁用了【杀】"去推（那是第二份规则），故由投影从结算栈顶帧的 ``source`` 派生：
    ``{"seat": N, "name": <武将名或 None>}``。

    只给**装备技能的** ``SELECT_OPTION``（``skill_id`` 以 ``equip.`` 开头）——其余
    ``SELECT_OPTION``（花色 / 遗计的交给谁）的"来源"没有这项展示语义。取不到引擎
    （409 里的裸 ``Query``）或栈顶帧没有 ``source`` ⇒ ``None``（界面退回不带来源的旧文案）。

    纯派生、只读公开事实：不进记录流，不参与合法性判定。
    """
    if query is None or str(getattr(query, "kind", "")) != "SELECT_OPTION":
        return None
    skill_id = getattr(query, "skill_id", None)
    if not isinstance(skill_id, str) or not skill_id.startswith("equip."):
        return None
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    data: dict[str, Any] = frames[-1].data if frames else {}
    source = data.get("source")
    if source is None:
        return None
    seat = int(source)
    return {"seat": seat, "name": _seat_name(engine.state, seat)}


def _event_context(engine: Any, query: Query | None) -> dict[str, Any] | None:
    """这次询问**正在发生什么**的人话："0号位郭嘉对0号位郭嘉使用遗计"。

    数据来源只有**公开事实**：询问本身（``kind`` / ``skill_id`` / ``target`` / ``dying`` /
    ``revealed``）与结算栈顶帧的载荷（``source`` / ``card`` / ``targets`` / ``cursor`` /
    ``running_skill``）。它是**表现层**的派生，不参与
    任何合法性判定，也不新增真源——帧与询问都是引擎已经下发的对象。

    两种询问分叉：

    - **技能询问**（带 ``skill_id``）没有"使用的牌"：名字来自技能面，作用者是技能持有者
      （= 询问的 ``actor``），目标也是他自己（【遗计】这类"对自己生效"的直读）。
      装备技能例外：作用者 / 目标是那次**使用**的（读栈顶帧）。
    - **观看型选牌**（``SELECT_CARDS`` 且询问带了 ``revealed`` 授予，如【遗计】选哪张）：
      名字取栈顶帧的 **``running_skill``**（谁在跑这个回调），而不是造成伤害的那张牌。
    - **牌询问**：名字来自栈顶帧的牌面，作用者是帧的 ``source``，目标是当前目标。

    濒死求桃没有"使用的牌"，退化成"谁对谁造成了伤害"。都取不到时返回 ``None``
    （界面据此不画这一行，而不是编一句假话）。
    """
    if query is None:
        return None
    state = engine.state
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    data: dict[str, Any] = frames[-1].data if frames else {}

    skill_id = getattr(query, "skill_id", None)
    if skill_id is None and getattr(query, "revealed", ()):
        # 观看型选牌：牌面是**当前回调**授予的，名字该读"谁在跑"（【遗计】），
        # 而不是造成伤害的那张牌（那会写成"对郭嘉使用杀"）。
        skill_id = data.get("running_skill")
    if skill_id is None and str(getattr(query, "kind", "")) == "SELECT_CARDS":
        # 手写选牌面（称象 / 刚烈 / 御策……）：询问本身没有 ``skill_id``，但栈顶帧的
        # ``running_skill`` 就是正在跑的那条技能——名字读它，**不读**造成伤害 / 被使用的
        # 那张牌（用户 2026-12-05 报障：【称象】窗口左上角写成了那张【杀】）。只认武将
        # 技能：装备技与纯卡牌窗口保持牌名（那是"这张牌在问"的正确表述）。
        candidate = _skill_of_query(engine, query, data)
        if (
            candidate is not None
            and candidate.startswith("hero.")
            and _skill_display_name(state, candidate)
        ):
            # 名字解析不到（例如标记自身效果这类不在武将表里的 hero.* 定义）⇒ 不回退成技能名，
            # 保持原来那条"这张牌在问"的牌名口径（否则整个 context 会变成 None）。
            skill_id = candidate
    if skill_id is not None:
        skill_id = str(skill_id)
        name = _skill_display_name(state, skill_id)
        if skill_id.startswith("equip."):
            source = data.get("source", query.actor)
            targets = _context_targets(query, data)
        else:
            source = query.actor
            targets = []
        if not targets:
            targets = [int(query.actor)]
    else:
        # 无懈窗口的"目标"是**被无懈的那张牌**（报障：不能写成"自己"）。
        # 顶层帧若本身就是一张【无懈可击】，它的 targets 为空、"当前目标"退回使用者，
        # 直读会写成"1号位对1号位使用无懈可击"；顺着 cancel_target 回溯到被无懈的牌。
        if (
            getattr(query, "cause", None) is WindowCause.NULLIFY
            and getattr(data.get("card"), "type", None) == "nullify"
        ):
            origin = _nullified_frame(engine, data)
            origin_card = origin.get("card")
            origin_name = getattr(origin_card, "name", None)
            origin_source = origin.get("source")
            origin_targets = _frame_targets(origin)
            if origin_name is not None and origin_source is not None:
                nullifier = data.get("source")
                head = (
                    f"{_seat_label(state, int(nullifier))}使用【无懈可击】"
                    if nullifier is not None
                    else "使用【无懈可击】"
                )
                source_label = _seat_label(state, int(origin_source))
                if origin_targets:
                    target_labels = "、".join(_seat_label(state, seat) for seat in origin_targets)
                    held = f"{source_label}对{target_labels}使用的【{origin_name}】"
                else:
                    held = f"{source_label}使用的【{origin_name}】"
                return {
                    "actor": int(nullifier) if nullifier is not None else int(origin_source),
                    "name": "无懈可击",
                    "targets": [int(seat) for seat in origin_targets],
                    "label": f"{head}（抵消 {held}）",
                }
        name = getattr(data.get("card"), "name", None)
        source = data.get("source", query.actor)
        targets = _context_targets(query, data)

    if name is None:
        # 濒死求桃这类"没有使用的牌"的窗口：退化成"谁对谁造成了伤害"。
        damage_source = data.get("damage_source")
        if damage_source is not None and getattr(query, "dying", None) is not None:
            targets = [int(query.dying)]
            return {
                "actor": int(damage_source),
                "name": None,
                "targets": targets,
                "label": (
                    f"{_seat_label(state, int(damage_source))}"
                    f"对{_seat_label(state, int(query.dying))}造成伤害"
                ),
            }
        return None
    if source is None:
        # 判定路径的 ``RESOLVE`` 帧**没有使用者**（``source=None``，由 ``_phase_judge`` 压出），
        # 但"被判定者"就在 ``targets`` 里。不点名他，界面只画一条通用提示——玩家看见处理区
        # 一张【乐不思蜀】和另一名角色判定区里的另一张，就会以为在问**别人的**牌。
        if targets and data.get("use_timing") is Timing.PHASE_JUDGE:
            who = "、".join(_seat_label(state, int(seat)) for seat in targets)
            return {
                "actor": int(targets[0]),
                "name": name,
                "targets": [int(seat) for seat in targets],
                "label": f"{who}判定{name}（判定开始前）",
            }
        return None

    source_label = _seat_label(state, int(source))
    target_labels = [_seat_label(state, seat) for seat in targets]
    label = (
        f"{source_label}对{'、'.join(target_labels)}使用{name}"
        if target_labels
        else f"{source_label}使用{name}"
    )
    return {
        "actor": int(source),
        "name": name,
        "targets": [int(seat) for seat in targets],
        "label": label,
    }


# ---------------------------------------------------------------------------
# "需要做什么"（item 4）：技能文案取自 SkillDef.requirement；卡牌窗口走表现层表
# ---------------------------------------------------------------------------


def _definition_of(state: Any, skill_id: str):
    """技能 id → :class:`~sgs.skills.catalog.SkillDef`；合成键（``yiji:give:0:0``）走短 id。"""
    head = skill_id.split(":", 1)[0]
    definition = CATALOG.get(head)
    if definition is not None:
        return definition
    short = head.rsplit(".", 1)[-1]
    for candidate in CATALOG.values():
        if candidate.skill_id.rsplit(".", 1)[-1] == short:
            return candidate
    return None


def _skill_of_query(engine: Any, query: Query, data: dict[str, Any]) -> str | None:
    """这次询问归**哪条技能**（按可靠度依次）：帧上的**全限定 id** → 询问自带的短 id →
    **阶段体**里正在跑的技能（【观星】）。

    **票 05 的修正**：询问的 ``skill_id`` 是短 id（``<短>:<步骤>``），而目录里同一短 id
    可能有多版（76 组 / 169 条：SP·谋·标·界·群英），按短 id 扫目录只能"取第一个"——
    于是谋诸葛瑾的【弘援】会显示成 SP【弘援】的文案、界【连营】会显示成标【连营】的。

    取序：

    1. 询问自带**全限定** id（``SKILL_ACTIVATION`` 一类，``hero.x.y``）⇒ 它就是权威；
    2. ``query.ask_skill``——引擎在**提问那一刻**定格的归属（票 05 的加格；被动钩子跑在
       主动技帧里、或挂起续跑把帧键还原之后，只有这一格还认得主人）；
    3. 旧录像兜底：帧上的 ``running_skill`` / ``suspended_skill`` / ``SKILL`` 帧的
       ``skill_id``——都没有才按询问的短 id 猜（与改造前同档）。
    """
    raw = str(getattr(query, "skill_id", "") or "")
    if raw and "." in raw.split(":", 1)[0]:
        return raw
    ask_skill = getattr(query, "ask_skill", None)
    if ask_skill:
        return str(ask_skill)
    if data.get("running_skill"):
        return str(data["running_skill"])
    # 挂起中的「失去牌后」：`running_skill` 已被 `move_in_frame` 还原，答案在另一个槽
    # （bingshi-jie 票 01；样本 = 【武翊】④ 在重铸 / 弃牌阶段里的那一问）。
    if data.get("suspended_skill"):
        return str(data["suspended_skill"])
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    if frames and getattr(frames[-1], "kind", None) is FrameKind.SKILL and data.get("skill_id"):
        return str(data["skill_id"])
    skill_id = getattr(query, "skill_id", None)
    if skill_id:
        return str(skill_id)
    phase_body = getattr(engine, "phase_body_skill", None)
    if callable(phase_body):
        running = phase_body()
        if running:
            return str(running)
    # 帧外派发（弃牌阶段的弃置 / 摸牌的「失去牌后」）：承载帧不在栈上，挂起的临时帧住在
    # 引擎的 `_move_pending` 里（bingshi-jie 票 01 的加法）——【武翊】④ 的选牌文案就靠它。
    pending_dispatch = getattr(engine, "pending_dispatch_skill", None)
    if callable(pending_dispatch):
        running = pending_dispatch()
        if running:
            return str(running)
    return None


def _need_text(verb: str, card_name: str, need: int) -> str:
    """"需要打出一张 X / 连续两张 X"的人话；数量 > 1 时补"依次、打一张再问一次"。"""
    if need > 1:
        done = "打完" if verb == "打出" else f"{verb}完"
        return f"需要{verb}{need}张{card_name}（依次{verb}两张，每{done}一张再询问一次）"
    return f"需要{verb}{card_name}"


def _count_needed(engine: Any, query: Query, data: dict[str, Any]) -> int:
    """本窗口需要几张：唯一真源 :func:`sgs.effects.response_count`（【无双】= 2）。

    ``role``（票 23）与引擎侧同一口径：**应答者就是这张牌指定的目标**时标 ``TARGET``。
    【无双】②（【决斗】）只给"被决斗的一方"加张数，故这一位不能省——省掉会把"吕布被
    【决斗】"那一半的界面文档写成"需要打出【杀】"，与结算（两张）不一致。
    """
    source = data.get("source")
    if source is None:
        return 1
    # 两个座位事实与引擎同形（票 23）：``target`` = 这张牌**指定的目标**（载荷的
    # ``targets[0]``），``role`` = 这一问的响应者（询问的 ``target``，缺省问的人）是不是
    # 那个目标。【无双】②改的是"吕布的对手"每轮的张数，故界面必须和结算读同一对事实，
    # 否则"吕布被【决斗】"时文案会写成吕布要两张。
    responder = getattr(query, "target", None)
    if responder is None:
        responder = getattr(query, "actor", None)
    targets = tuple(int(seat) for seat in (data.get("targets") or ()))
    designated = targets[0] if targets else None
    return int(
        response_count(
            engine.state,
            source=source,
            card=data.get("card"),
            target=designated,
            role=responder_role(responder, designated),
        )
    )


def _rejudge_requirement(engine: Any, query: Query) -> str:
    """改判窗口的"需要做什么"：读**应答座位**当前活着的改判技能定义（不写死一句）。

    标准【鬼才】"用一张**手牌**"（§九 L958）、界【鬼才】"用**一张牌**"（§十九 L2037）、
    张角【鬼道】"用一张**黑色**牌替换"（feng-zhangjiao 票 02）
    ——两版文案不同，而界面按"本窗口文案 == 该技能声明的 ``requirement``"认领那个只说明
    入口（`tools/sgs_web/static/table.js:rejudgeWindowEntry`），写死会让界版对不上。
    找不到定义（构造局面 / 事件外的预览）时退回标准版文案，与 M5 起的既有字符串逐字相同。

    **只服务普通档**（``chooser = SELF`` ∧ 空 ``sources``）的那一问 ``RESPOND``：
    ``SUBJECT`` / ``DECK_TOP`` 扩展档不发这一问，它的逐步文案由窗口发出的
    ``SELECT_OPTION`` / ``SELECT_CARDS`` 自带的 ``skill_id`` 走 :func:`query_context`
    的通用技能路径（zhugejin-sp-mou 票 03）。"别人手牌 + 有牌面"那一面必须在询问上带
    ``revealed``（引擎侧由 ``_rejudge_window`` 授予）：前端按"``SELECT_CARDS`` + 授予牌面"
    开亮牌弹窗，缺它就落到 ``modal.js:isUnknownZoneStep`` 的盲挑背面模板。
    """
    fallback = "用一张手牌，代替此判定牌"
    actor = int(getattr(query, "actor", -1))
    for instance in resolve_instances(engine.state):
        if instance.owner == actor and instance.definition.rejudge_capable:
            return instance.definition.requirement or fallback
    return fallback


def _card_window_requirement(engine: Any, query: Query, data: dict[str, Any]) -> str | None:
    """**不带技能归属**的窗口的"需要做什么"（表现层表；不新增真源）。"""
    kind = str(getattr(query, "kind", ""))
    if kind == "PLAY_PHASE":
        return "使用一张牌（或发动技能），或结束出牌阶段"
    if kind == "DISCARD":
        return f"弃置 {getattr(query, 'count', 0)} 张手牌"
    if kind == "DODGE":
        return _need_text("使用", "【闪】", _count_needed(engine, query, data))
    if kind == "PEACH":
        dying = getattr(query, "dying", None)
        # 会问【酒】时不能只写【桃】（bug-batch-2026q5 票 06）：濒死者**自己**手里有【酒】
        # 时，求桃窗的候选里带着"用【酒】自救"（`near_death_self_only`），文案照实收。
        # 判据只看候选（公开事实），不按技能 / 牌堆猜。
        wine = any(
            getattr(action, "kind", None) == "UseCard"
            and getattr(getattr(action, "card", None), "type", None) == "wine"
            for action in (getattr(query, "legal_actions", ()) or ())
        )
        if dying is None:
            return "使用【桃】或【酒】" if wine else "使用【桃】"
        return (
            f"使用【桃】或【酒】救回 {dying} 号位"
            if wine
            else f"使用【桃】救回 {dying} 号位"
        )
    if kind == "ARRANGE":
        return "排列这些牌：给出顺序与前几张置于牌堆顶"
    if kind == "SELECT_CARDS":
        card_type = getattr(data.get("card"), "type", None)
        if card_type in ("dismantlement", "snatch"):
            return "选择目标区域里的一张牌"
        if card_type == "harvest":
            return HARVEST_REQUIREMENT
        if card_type == "fire_attack":
            # M5-08a：火攻的两步各有自己的问法（亮牌是公开动作；弃牌可选）。
            if data.get("revealed") is not None:
                return "弃一张与亮出的牌同花色的手牌，造成 1 点火焰伤害，或放弃"
            return "从自己的手牌里亮出一张（公开）"
        return "从选择面里选择要交出的牌"
    if kind == "RESPOND":
        cause = getattr(query, "cause", None)
        if cause is WindowCause.NULLIFY:
            return "需要使用【无懈可击】"
        if cause is WindowCause.DUEL:
            return _need_text("打出", "【杀】", _count_needed(engine, query, data))
        if cause is WindowCause.BARBARIAN_INVASION:
            return "需要打出【杀】，否则受到使用者 1 点伤害"
        if cause is WindowCause.ARROW_BARRAGE:
            return "需要打出【闪】，否则受到使用者 1 点伤害"
        if cause is WindowCause.BORROWED_SWORD:
            # W5-02b：窗口的目标**固定为使用者指定的 Bn**。主源 = 结算帧的
            # ``designations``（写入面：``UseCard.designations`` 随 USE → RESOLVE 继承）；
            # 候选带 ``targets`` 只作回退（409 附带的裸 Query 拿不到栈）。转化候选已从
            # ``legal_actions`` 收回，若只读候选，持刀者只有【龙胆】等 a 时 Bn 会写不出来。
            fixed = sorted({int(seat) for seat in (data.get("designations") or ())})
            if not fixed:
                fixed = sorted(
                    {
                        int(target)
                        for action in query.legal_actions
                        for target in (getattr(action, "targets", None) or ())
                    }
                )
            if len(fixed) == 1:
                return f"对 {fixed[0]} 号位使用【杀】，或交出武器"
            return "对合法目标使用【杀】，或交出武器"
        if cause is WindowCause.LORD_REQUEST:
            required = getattr(query, "required", None)
            card = {"slash": "【杀】", "dodge": "【闪】"}.get(required, "一张牌")
            return f"需要打出{card}"
        if cause is WindowCause.REJUDGE:
            return _rejudge_requirement(engine, query)
        if cause is WindowCause.LUANWU:
            # 贾诩移动版【乱武】（lin-batch2 票 03）：选项 1 = 窗口里的「使用【杀】」候选，
            # 选项 2 = `Pass`（按钮文案由 `pending.js:alternativeLabel` 写成「失去1点体力」）。
            # 文案 = 牌面逐字（移动版官网「除非…否则失去1点体力」的同一句话，票面 §2 询问剧本）；
            # 与借刀的「对 Bn 使用【杀】，或交出武器」同一个分支位，只是不写具体座位。
            return "对距离最近的另一名角色使用【杀】，或失去1点体力"
        if cause is WindowCause.XIANWEI:
            # mo-guanyu 票 03：陷围的强制用杀窗口（`mandatory=True`，没有 Pass）。
            return "陷围：请对该回合角色使用一张无距离限制的【杀】"
        if cause is WindowCause.ZHELIE:
            # mo-guanyu 票 03：鸷烈境②的强制用杀窗口（`mandatory=True`，没有 Pass）。
            return "鸷烈境：请使用一张【杀】"
        if cause is WindowCause.WUMO_CHASE:
            # mo-guanyu 票 01 追补（用户 2026-12-15）：武魔三级的追杀窗口（固定目标 =
            # 被【闪】抵消的那一个；mandatory=True，确认追杀之后没有 Pass）。
            fixed = sorted(
                {
                    int(target)
                    for action in query.legal_actions
                    for target in (getattr(action, "targets", None) or ())
                }
            )
            if len(fixed) == 1:
                return f"武魔：请对 {fixed[0]} 号位再使用一张【杀】"
            return "武魔：请对原目标再使用一张【杀】"
    return None




def _skill_hints(state: Any, query: Query) -> list[dict[str, str]]:
    """这条窗口里**被提供**的技能（主动技 / 提供者 / 转化技）及其文案。

    来源只有**候选与选择面槽位**里的公开事实：``ActivateSkill`` 候选自带 ``skill_id``；
    转化技的候选是虚拟牌（不带技能归属），故按
    :func:`~sgs.skills.heroes.conversion_offers` 的**来源**逐张对回技能（票 14），
    不在声明表里的虚拟牌退回 :attr:`SkillDef.virtual_type_ids` 的牌名匹配。
    """
    actor = int(query.actor)
    hints: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(skill_id: str) -> None:
        definition = _definition_of(state, skill_id.split(":", 1)[0])
        if definition is None or not definition.requirement or definition.skill_id in seen:
            return
        seen.add(definition.skill_id)
        hints.append(
            {
                "skill_id": definition.skill_id,
                "name": _skill_display_name(state, definition.skill_id) or definition.skill_id,
                "requirement": definition.requirement,
            }
        )

    for action in query.legal_actions:
        if getattr(action, "kind", None) == "ActivateSkill":
            add(str(action.skill_id))
    # W4-fix-2：转化技的候选已从 ``legal_actions`` 收回，技能文案改由**清单**的键给出
    # （与"可用性 = 清单"同一真源；不再靠候选里的虚拟牌反推）。
    for skill_id in getattr(query, "transform_preactivations", None) or {}:
        add(str(skill_id))
    # 收**候选与选择面槽位**两处的虚拟牌（票 14）："提供一张 B"的虚拟 B 只在后者上，
    # 不收它这条窗口就列不出【龙胆】/【武圣】的文案。归属按
    # :func:`~sgs.skills.heroes.conversion_offers` **逐张核对来源**（需要【杀】只归【闪】、
    # 需要【闪】只归【杀】）；不在声明表里的虚拟牌（【八卦阵】"视为使用【闪】"等）
    # 退回按牌名匹配。
    for card in _virtual_cards(query):
        if not card.is_virtual:
            continue
        source = int(card.virtual_sources[0]) if len(card.virtual_sources) == 1 else None
        attributed = (
            set(conversion_offers_by_source(state, actor, card.type).get(source, ()))
            if source is not None
            else set()
        )
        if attributed:
            for skill_id in attributed:
                add(skill_id)
            continue
        for instance in resolve_instances(state):
            if instance.owner != actor:
                continue
            definition = instance.definition
            if definition.virtual_type_ids and card.type in definition.virtual_type_ids:
                add(definition.skill_id)
    return hints


def _step_wording(steps: Any, step: str) -> str | None:
    """步骤名 → 逐步文案；名字里的**序号段**（末尾的 ``:<数字>``，可多段）先剥掉再查。

    执行器给"同一步问多次"补序号只为答案缓存不撞车（``seat:0`` / ``seat:1``，见
    :func:`~sgs.skills.flow._flow_option_id`），文案仍归那一步。【遗计】的"给谁"步更进一层：
    它的 ``skill_id`` 是手写的 ``yiji:give:<点号>:<轮号>``（票 05 的逐轮缓存键，两个数字段
    都必须留 —— 否则同一伤害点的第 2 轮会读回第 1 轮的答案）。故按**循环**剥末尾的数字段，
    单段（``seat:0``）与多段（``give:0:1``）走同一条判据。
    """
    found = steps.get(step)
    while found is None:
        stem, colon, index = step.rpartition(":")
        if not colon or not index.isdigit():
            break
        step = stem
        found = steps.get(step)
    return found


def _timed_requirement(definition: Any, query: Query) -> str | None:
    """**逐时机**的"需要做什么"（jie-huo-yanliang 票 01）；取不到 ⇒ ``None``。

    判据只读询问自带的 ``timing``（:class:`~sgs.state.protocol._QueryBase` 的字段，**不新增
    协议字段**）：同一句牌面里两段效果的技能（界颜良文丑【双雄】：摸牌阶段展示取牌 / 受到
    此【决斗】伤害后获得【杀】）两问各自要一句自己的问法。查不到键 / 没有这张表 ⇒ 退回
    一句话的 :attr:`~sgs.skills.catalog.SkillDef.requirement`（旧技能一字不改）。分步文案
    （:func:`_step_requirement`）仍优先于本表。
    """
    table = getattr(definition, "timed_requirements", None)
    if not table:
        return None
    timing = getattr(query, "timing", None)
    if timing is None:
        return None
    return table.get(timing)


def _step_requirement(definition: Any, query: Query) -> str | None:
    """**多步技能**逐步的"需要做什么"（票 01）；取不到 ⇒ ``None``（退回一句话的文案）。

    键的取法只读询问里已有的标识，**不动询问协议**（故 Golden Replay 一行不改）：

    - ``SELECT_OPTION``：询问自带 ``skill_id`` 形如 ``lijian:user`` ⇒ 键 = 冒号后那段
      （末尾的序号段先剥掉，见 :func:`_step_wording`）；
    - ``SELECT_CARDS``：技能的那一步选牌 ⇒ 键 = ``"card"``。这一问归**哪条技能**已由
      :func:`_skill_of_query` 判过（询问 ``skill_id`` → 帧 ``running_skill`` → ``SKILL``
      帧 → 阶段体，与 ``SELECT_OPTION`` **同一条判据**），传进来的 ``definition`` 就是它，
      故这里**不再另读帧键**。

    旧判据读 ``frame.data["skill_id"]`` 并要求它等于 ``definition.skill_id``；而**被动帧
    （DAMAGE / USE）从不写这个键**——全仓只有 SKILL 帧与 JUDGE 帧写它，派发环写的是
    ``running_skill``。于是【流离】成本 / 【青龙】/【贯石斧】/【麒麟弓】/【寒冰剑】/
    【雌雄】/【遗计】的逐步文案在生产路径上**全部退回一句话 summary**（票 12 §1）。
    真会话回归见 ``tests/test_web.py::test_a_real_session_reaches_the_yiji_card_step_wording``。
    """
    steps = getattr(definition, "step_requirements", None)
    if not steps:
        return None
    raw = getattr(query, "skill_id", None)
    if raw:
        _head, sep, step = str(raw).partition(":")
        if sep:
            wording = _step_wording(steps, step)
            if wording is not None:
                return wording
    # 选牌步的兜底键是声明面的 ``"card"``；**先**按询问 id 的步骤段查（票 05 的修正：
    # 旧实现拿到分段就直接返回 None，``haoshi:give`` 这类手写键连 ``"card"`` 都到不了）。
    if getattr(query, "kind", None) == "SELECT_CARDS":
        return steps.get("card")
    return None


def _fire_attack_step(engine: Any, query: Query) -> dict[str, Any] | None:
    """【火攻】的两步选牌（M5-08a 的界面读取方，纯展示派生）。

    引擎侧（M5-06）把亮牌与同花色弃牌都表达成普通的 ``SELECT_CARDS``；界面要把它们
    分别走**亮牌模板**与**牌桌点手牌**，故这里只读结算栈顶帧 + 询问本身，派生出：

    - ``{"step": "reveal"}``：目标选**自己**的 1 张手牌亮出（``reveal_hand=True``）；
    - ``{"step": "discard", "revealed": CardRef, "target": seat}``：使用者看到亮出的那一张，
      可弃一张同花色手牌（或放弃）。

    不是火攻的选牌步 / 帧已不在 / 应答者不是这一步该问的人 ⇒ ``None``（fail-closed）。
    只读公开事实（帧载荷 + 询问），不裁决规则、不改记录流。
    """
    if str(getattr(query, "kind", "")) != "SELECT_CARDS":
        return None
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    if not frames:
        return None
    data = frames[-1].data
    if getattr(data.get("card"), "type", None) != "fire_attack":
        return None
    spec = getattr(query, "spec", None)
    zones = tuple(getattr(spec, "zones", ()) or ())
    if zones != (Zone.HAND,):
        return None
    targets = tuple(data.get("targets", ()) or ())
    cursor = int(data.get("cursor", 0) or 0)
    if not 0 <= cursor < len(targets):
        return None
    target = int(targets[cursor])
    if data.get("revealed") is None:
        if int(query.actor) != target:
            return None
        return {"step": "reveal", "target": target}
    if int(query.actor) != int(data.get("source", -1)):
        return None
    return {
        "step": "discard",
        "target": target,
        "revealed": engine.state.card(int(data["revealed"])),
    }


def _own_hand_face(query: Query) -> bool:
    """这一步的选择面是不是**应答者自己的手牌**（每一槽都是 ``ref.seat == actor`` 的手牌）。

    票 09 / spec §1 #12：自己的手牌对本人**天然可见**（``view.self_hand`` 已有同一批牌面），
    所以它不是"观看授予"（``revealed`` 那一档的语义 = 发给应答者的**额外**牌面）。投影原先在
    【火攻】亮牌步把己方手牌槽位抄进 ``payload["revealed"]`` ⇒ ``dialog="reveal"`` ⇒
    前端 ``modal.js:isRevealStep`` 短路 ``candidates.js:isOwnZonePick`` ⇒ 亮牌弹窗。

    判据与前端 ``candidates.js:isOwnZonePick`` 的**形状**同源（`SELECT_CARDS` ∧ 槽位全在
    应答者自己的手牌区）：引擎的真实槽位可见性和前端判据必须是同一份事实，不是两份。
    空槽位 / 取不到应答者 ⇒ ``False``（fail-open 到既有的「授予」路径，不因守卫吞掉别的面）。
    """
    slots = tuple(getattr(query, "slots", ()) or ())
    if not slots or getattr(query, "actor", None) is None:
        return False
    actor = int(query.actor)
    for slot in slots:
        ref = getattr(slot, "ref", None)
        if ref is None or getattr(ref, "seat", None) is None:
            return False
        if int(ref.seat) != actor or ref.zone is not Zone.HAND:
            return False
    return True


def _activation_face_names(
    session: Any, query: Query
) -> dict[str, dict[str, Any]] | None:
    """「选一条发动」那一面**每一行的中文名 + 描述**（zhujun 票 05）。

    这一面的行来自 ``legal_actions`` 里的 ``ActivateSkill``，而候选的 id **不一定**是武将
    面上的技能：标记自身效果（``*_mark``）与合成段（破军归还的 ``*_return``）都不在
    ``build_skills`` 的清单里——那边刻意跳过 ``MARKER`` / ``CARD_TAG`` 载体的实例，免得长出
    一个点不动的幻影技能按钮（lei-shenganning 票 01）。于是界面只能退回 skill id 原文
    （用户 2026-12-02 实机报障：整军 / 厚俸 / 破军那几行全是英文）。

    名字走**同一份** :func:`_skill_display_name`（详情页 / 舞台题名 / 标签同一源），描述走
    :func:`~sgs_web.descriptions.display_skill_description` 的**裁切版**（``本仓实现 /
    本仓裁定…`` 注记及其后全部截掉——用户 2026-12-13 实机报障：排队选项里漏出了实现注记；
    ``skill_catalog.py`` 的「界面零截断」口径同样不许在这里破例，缺省不带）。只在**多候选
    面**下发（单候选面走直提态，读的是 ``view.skills`` 与 ``skillActionName``）⇒ 既有载荷
    不多一个键。

    不含任何隐藏事实：技能 id 本来就在同一份 ``legal_actions`` 里，名字与描述是公开文案。
    """
    if str(getattr(query, "kind", "")) != "SKILL_ACTIVATION":
        return None
    ids = [
        str(action.skill_id)
        for action in query.legal_actions
        if str(getattr(action, "kind", "")) == "ActivateSkill"
    ]
    if len(ids) < 2:
        return None
    state = session.engine.state if isinstance(session, Session) else None
    if state is None:
        return None
    out: dict[str, dict[str, Any]] = {}
    for skill_id in dict.fromkeys(ids):
        name = _skill_display_name(state, skill_id)
        if not name:
            continue
        description = display_skill_description(skill_id)
        if description == DESCRIPTION_FALLBACK:
            description = None
        out[skill_id] = {"name": name, "description": description}
    return out or None


def _option_descriptions_of(query: Query) -> Mapping[str, str] | None:
    """这一问**声明的选项解释**（``SkillDef.option_descriptions``）；用不上 ⇒ ``None``。

    只认 ``SELECT_OPTION``：键 = 询问自带的 ``skill_id``（流水线步骤形如
    ``zhengjun:choice``），按 :func:`_definition_of` 的短 id 反查拿到定义；**当且仅当**
    本次 ``query.options`` 里至少一项在这张表里才返回（否则返回 ``None``，载荷不加键）。
    """
    if str(getattr(query, "kind", "")) != "SELECT_OPTION":
        return None
    raw = getattr(query, "skill_id", None)
    if not raw:
        return None
    definition = _definition_of(None, str(raw))
    table = getattr(definition, "option_descriptions", None)
    if not table:
        return None
    options = getattr(query, "options", ()) or ()
    if not any(isinstance(option, str) and option in table for option in options):
        return None
    return table


def query_context(engine: Any, query: Query | None) -> dict[str, Any] | None:
    """这次询问的两行人话：**正在发生什么**（``label``）+ **需要做什么**（``requirement``）。

    ``requirement`` 的落点分三档：

    1. 询问能归属到技能（``skill_id`` / 帧 ``running_skill`` / ``SKILL`` 帧 / 阶段体）⇒
       读该技能定义上写死的 :attr:`~sgs.skills.catalog.SkillDef.requirement`（与技能代码同处）；
    2. 否则走**表现层**的卡牌窗口表（张数读唯一真源 :func:`sgs.effects.response_count`）；
    3. ``skill_hints`` 另列这条窗口里**被提供**的技能（主动技 / 提供者 / 转化技）的文案。

    纯派生、只读公开事实；不参与合法性判定。两个都取不到时返回 ``None``（界面不画）。
    """
    if query is None:
        return None
    state = engine.state
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    data: dict[str, Any] = frames[-1].data if frames else {}

    base = _event_context(engine, query)
    skill_id = _skill_of_query(engine, query, data)
    definition = _definition_of(state, skill_id) if skill_id is not None else None
    requirement = definition.requirement if definition is not None else None
    if definition is not None:
        # 逐时机文案：同一技能的两段效果各问各的（jie-huo-yanliang 票 01；界【双雄】）。
        requirement = _timed_requirement(definition, query) or requirement
        # 分步技能：这一步的问法优先于一句话的 summary（票 01）。
        requirement = _step_requirement(definition, query) or requirement
    if requirement is None:
        requirement = _card_window_requirement(engine, query, data)
    hints = _skill_hints(state, query)
    if definition is not None:
        hints = [hint for hint in hints if hint["skill_id"] != definition.skill_id]

    if base is None and requirement is None and not hints:
        return None
    if base is None:
        base = {"actor": int(query.actor), "name": None, "targets": [], "label": None}
    base["requirement"] = requirement
    base["skill_hints"] = hints
    return base


def virtual_index(query: Query, state: Any | None = None) -> dict[str, list[dict[str, Any]]]:
    """转化候选的**来源牌索引**：``"<实体来源牌 id>": [{"card_id": <虚拟牌 id>, "skill_ids": [...]}]``。

    【龙胆】这类转化技的候选里带的 ``card`` 是**虚拟牌**（``card_id < 0``），而界面手牌区
    渲染的是**实体牌**（``card_id > 0``）。不建这份索引，玩家点【闪】时界面按实体 id
    查不到候选，【闪】就被画成"用不出"（报障 4 的原样）。

    只收**单来源**转化（源头只有一张实体牌）：这是标准版【武圣】【龙胆】【国色】【急救】
    的形状；多来源（【丈八蛇矛】的两张手牌当【杀】）需要"先选几张"的第二维，留给它自己
    的界面改造，不在本轮射程。

    **``skill_ids`` 按声明的源谓词逐张核对**（票 14）：旧实现按 ``SkillDef.virtual_type_ids``
    的**牌名并集**归属，而【龙胆】两个方向共用一个技能 id（``("dodge", "slash")``）⇒ 两个
    方向分不开、"点龙胆后所有手牌都亮"（用户实机）。现在读
    :func:`~sgs.skills.heroes.conversion_offers`（目标牌名 + 该声明的区域 / 牌面 / 时机
    谓词）：需要【杀】时只归【闪】、需要【闪】时只归【杀】。拿不到引擎（409 里附带的裸
    ``Query``）时退回牌名匹配——谓词需要 ``state``。

    ``SELECT_CARDS`` 的**"提供一张 B"面**（票 14）没有 ``action.card``，虚拟 B 全在
    ``query.slots`` 里，故两个来源都要收：缺了后者，【青龙】追问时【龙胆】/【武圣】的
    技能按钮就点不亮（"待答期间技能栏仍可点"这条验收会红）。
    """
    return _virtual_index(query, state, owner=int(query.actor))


def _virtual_index(
    query: Query, state: Any | None, *, owner: int
) -> dict[str, list[dict[str, Any]]]:
    """``virtual_index`` 的实现：``owner`` 显式传入（技能清单按**查看者**算，不是询问者）。"""
    typed: list[tuple[str, frozenset[str]]] = []
    if state is not None:
        for instance in resolve_instances(state):
            if instance.owner != owner:
                continue
            definition = instance.definition
            if definition.virtual_type_ids:
                typed.append((definition.skill_id, frozenset(definition.virtual_type_ids)))

    def offerers(card: Any) -> list[str]:
        if state is None:
            return [skill_id for skill_id, types in typed if card.type in types]
        # 与清单 / 校验器 / 引擎的转化归属**同一份**判据：`conversion_skill_ids` 覆盖
        # H 族声明表**与** bespoke 转化（【武魔】这类只在 SkillDef 上声明
        # `virtual_type_ids` + `virtual_source_filter` 的技能）。旧实现只读 H 族表，
        # 武魔的别名因此 skill_ids 恒空 ⇒ 提供面（【青龙】追问）上连技能按钮都点不亮。
        return list(conversion_skill_ids(state, owner, card))

    out: dict[str, list[dict[str, Any]]] = {}
    for card in _virtual_cards(query):
        if not card.is_virtual or len(card.virtual_sources) != 1:
            continue
        bucket = out.setdefault(str(int(card.virtual_sources[0])), [])
        if not any(item["card_id"] == card.card_id for item in bucket):
            bucket.append({"card_id": card.card_id, "skill_ids": offerers(card)})
    return out


def _virtual_cards(query: Query) -> list[Any]:
    """这次询问里的全部牌面：候选带的 ``card`` 与**选择面槽位**上的牌（票 14）。

    "提供一张 B"的虚拟 B 只出现在后者的 ``slots[].card`` 上（``SELECT_CARDS`` 的候选
    只带面内位置），故两个来源都要读——顺序固定（候选在前、槽位在后）以保证可复现。

    **弃牌询问直接给空表**：``_discard`` 的候选全是 ``DiscardCards``（没有 ``card``），
    它也没有 ``slots``，故上面两个来源一个都读不出东西——而那份候选是
    ``C(可弃池, count)`` 的全枚举（20 张手牌 4,845 条），每次视图会被本函数扫三遍
    （``build_skills`` / ``virtual_index`` / ``_skill_hints`` 各一遍）⇒ 只读出空表。
    这不是"按询问种类猜规则"，是那两个来源在 DISCARD 上恒空的事实（hand-stack 票 05 把
    线上候选换成骨架之后，连"能不能扫"都不该发生）。
    """
    if str(getattr(query, "kind", "")) == "DISCARD":
        return []
    cards: list[Any] = []
    for action in query.legal_actions:
        card = getattr(action, "card", None)
        if card is not None:
            cards.append(card)
    for slot in getattr(query, "slots", ()) or ():
        if slot.card is not None:
            cards.append(slot.card)
    return cards


def candidate_index(query: Query) -> dict[str, dict[str, Any]]:
    """按牌聚合的**候选索引**——界面据它高亮"能点谁"，据它判定提交**可否**。

    它是**合法行动集合**的索引，不是第二份合法性：每个 ``pool`` 里的座位、每组 ``combos``
    里的组合，都能在同一张牌的候选里找到对应的一条。故"候选与校验同源"不因下发形状变化而改变，
    可由一条断言机械钉死（`tests/test_web.py`）。

    三件事刻意不做：

    - **不裁决规则**：不读距离 / 攻击范围 / 花色 / 体力 / 存活；只把候选里有的事实聚合起来。
      唯一读行为表的地方是 ``self_only``（见下），它转发的是**牌自己声明的目标规则**，不是
      这里判出来的合法性。
    - **不重排**：``pool`` 与 ``combos`` 保持候选的**首次出现顺序**（候选本身由引擎稳定排序）。
    - **不收无牌的候选**：``SelectOption`` / ``ActivateSkill`` 不是"牌 → 目标"，不进索引。

    ``min_targets`` / ``max_targets`` 是**这张牌这次使用**要选几个目标，**由候选组合派生**
    （【杀】额定 1；【方天画戟】等 ``TARGET_COUNT`` 修饰器成立时可放宽到 ``1..max``；
    【南蛮入侵】类等于池大小），界面据此说"还要选 N 个"。

    ``self_only`` = **这张牌这次使用的目标由牌自己的规则钉死为使用者本人**——牌行为表的
    ``TargetRule.self_only``（【无中生有】/【桃】/【酒】/装备牌/【闪电】）**且**候选组合里的
    每个座位都恰好是 ``query.actor``。界面用它决定"不画座位高亮"（目标没有可选的余地）。

    它是**转发的事实**，不是第二份合法性；反过来，**池只有一个座位不等于自用牌**：
    【帷幕】把黑色 1–2 目标锦囊的池削到只剩使用者时 ``pool == [actor]``、``min == max == 1``，
    形状与【无中生有】逐字相同，但规则不是自用牌 ⇒ ``False``（座位仍要画成可指定）。
    濒死求桃是另一半：规则 ``self_only`` 为真，候选目标却是濒死者（可能不是使用者）⇒ ``False``。

    **重铸不参与目标聚合**（M5-08b / D6）：``Reforge`` 是独立 Action、不是 ``UseCard`` 的
    变体，它没有目标。索引仍为它保留**这张牌的条目**（手牌因此可点、重铸入口读
    ``legal_actions`` 是否出现该 Action），但**不贡献** ``combos`` / ``pool``——否则 0 目标
    会被当成一条合法的「使用」组合（min_targets 变 0、界面显示"目标已选好"）。
    """
    grouped: dict[str, dict[str, Any]] = {}
    if str(getattr(query, "kind", "")) == "DISCARD":
        # 弃牌候选全是 ``DiscardCards``（没有 ``card``）⇒ 索引恒空（与下面的循环同结论），
        # 但那份候选是 C(可弃池, count) 的全枚举：不短路就是每个视图白扫 4,845–10,626 条。
        return grouped
    for action in query.legal_actions:
        card = getattr(action, "card", None)
        if card is None:
            continue
        entry = grouped.get(str(card.card_id))
        if entry is None:
            entry = {
                "card": card.model_dump(mode="json"),
                "pool": [],
                "combos": [],
                "_sizes": set(),
                # 牌自己声明的目标规则（不是按池形状推的）：决定 `self_only` 的那一半。
                "_self_only_rule": bool(behavior_for(card).target_rule.self_only),
            }
            grouped[str(card.card_id)] = entry
        # 重铸：只保留"这张牌可点"的条目，不把它的空目标并进使用组合。
        if isinstance(action, Reforge):
            continue
        combo = tuple(getattr(action, "targets", ()))
        if combo not in entry["combos"]:
            entry["combos"].append(combo)
        entry["_sizes"].add(len(combo))
        for seat in combo:
            if seat not in entry["pool"]:
                entry["pool"].append(seat)

    actor = getattr(query, "actor", None)
    for entry in grouped.values():
        sizes = entry.pop("_sizes")
        rule_self_only = entry.pop("_self_only_rule")
        entry["min_targets"] = min(sizes) if sizes else 0
        entry["max_targets"] = max(sizes) if sizes else 0
        entry["self_only"] = bool(
            rule_self_only
            and entry["combos"]
            and actor is not None
            and all(seat == actor for combo in entry["combos"] for seat in combo)
        )
        entry["combos"] = [list(combo) for combo in entry["combos"]]
    return grouped


def _mask_watched_faces(payload: dict[str, Any]) -> None:
    """把**观看来的牌面**从一份不归本座位的载荷里抹掉（票 15；`CODING_STANDARDS.md` §1 读取方）。

    ``SELECT_CARDS`` 的 ``slots[].card`` 与询问的 ``revealed`` 是**授予本次应答者观看**的
    牌面（【遗计】看牌堆顶两张、将来【观星】看牌堆顶若干）。引擎侧它们不进任何 ``PlayerView``、
    不落带牌面的 delta；接入层这条"当前挂起"的载荷因此也必须只在**该询问的挂起者就是查看者**
    （人类座位）时才带牌面——否则任何一次"查看者不是挂起者"的下发都会把别人观看的牌面直接
    送出去。查看者缺失（裸 ``Query`` 且调用方没声明）按**不是挂起者**处理（fail-closed）。

    公开事实（谁在看、有几个位置）保留：``slots`` 仍按**位置**下发（``card=None``），
    与 :func:`~sgs.state.project` 对隐藏区域的"只有位置"是同一形状。

    **处理区是公开的**（U2-11 / D4）：五谷亮在 ``processing`` 区，牌面对所有人生效，故
    ``ref.zone == processing`` 的槽位**不抹**——五谷取牌这一步在"AI 目标应答"时也会被
    下发（亮牌模板要看得出剩什么），抹掉就只剩位置了。其余区域（手牌 / 装备 / 判定）照旧
    按查看者归属收口；``revealed`` 仍整份抹掉（它是【遗计】这类**观看授予**，不是公开区）。
    """
    slots = payload.get("slots")
    if isinstance(slots, list):
        masked: list[Any] = []
        for slot in slots:
            ref = slot.get("ref") if isinstance(slot, dict) else None
            public_processing = isinstance(ref, dict) and ref.get("zone") == Zone.PROCESSING.value
            masked.append(slot if public_processing else (
                {**slot, "card": None} if isinstance(slot, dict) else slot
            ))
        payload["slots"] = masked
    payload["revealed"] = []


def _mask_private_ask(payload: dict[str, Any]) -> None:
    """把一份**自见询问**的**内容**整份抹掉（shan-baozuoci 票 05）。

    化身①/② 的选项闭集就是"手里那几张化身牌的合格技能"——**选项 id 本身**（
    ``hero.dianwei_mobile.qiangxi``）就点名了别人的化身牌。化身牌只有自己可见（用户
    2026-11-13）⇒ 查看者不是挂起者时，这条询问只留"谁在被问、什么时机"的框：

    - ``appearance`` / ``option_details`` / ``option_texts``：显示面（牌名 / 技能名 / 全文）；
    - ``options`` / ``legal_actions`` / ``candidate_index`` / ``virtual_index``：候选面
      （选项 id 逐条点名化身牌）；
    - ``prompt_display``：提示条契约里带着**超时默认动作**，同样是那条选项 id。

    与 :func:`_mask_watched_faces` / :func:`_mask_foreign_preactivations` 同一条纪律：
    fail-closed、只抹**内容**、不抹"这一步存在"这件公开事实（``kind`` / ``actor`` /
    ``seq`` / ``prompt`` / ``context`` 留着）。界面侧本来也不渲染别人的询问面
    （``pending.js:renderPending`` 的"等待其他座位响应…"分支早退）。
    """
    payload.pop("appearance", None)
    payload.pop("option_details", None)
    payload.pop("prompt_display", None)
    payload["option_texts"] = {}
    payload["options"] = []
    payload["legal_actions"] = []
    payload["candidate_index"] = {}
    payload["virtual_index"] = {}


def _steps_payload(steps: Any) -> list[dict[str, Any]]:
    """预发动清单 → JSON 形状（``Step`` 的字段原样；读取方 = ``app.js`` 的清单渲染）。"""
    return [step.model_dump(mode="json") for step in steps]


def _preactivation_payload(manifests: Any) -> dict[str, list[dict[str, Any]]]:
    """``键 → 清单`` → JSON 形状；保持询问里的顺序（引擎已按键排序）。

    键的两种来源：技能清单 = 技能 id；附带指定清单（W5-02b）= **卡牌类型 id**
    （``card.type``，如 ``borrowed_sword``）。接入层只转发，不解释键。
    """
    return {key: _steps_payload(steps) for key, steps in manifests.items()}


def issued_manifest(query: Any, skill_id: str) -> tuple[Any, ...] | None:
    """这次询问**已经下发**给 ``skill_id`` 的那份预发动清单（票 11 的预览端点唯一的取法）。

    顺序与 ``engine._validate_structured`` 的成员判定同源（"清单发过没有"与"复合动作收不收"
    不能各说一套）：逐候选清单 → 主动入口表 → 转化清单，最后是单份清单（键 = 询问自己的
    ``skill_id``）。返回 ``None`` = 这次询问没有给它下发过清单（预览请求该被拒）。

    预览**不重渲**清单：重渲要枚举全部前序组合（那正是本票要退役的开销），而玩家看到的
    就是这一份——读它才是"预览 = 所见即所得"。
    """
    if not isinstance(skill_id, str) or not skill_id:
        return None
    for attribute in (
        "activation_preactivations",
        "preactivations",
        "transform_preactivations",
    ):
        manifests = getattr(query, attribute, None) or {}
        steps = manifests.get(skill_id)
        if steps:
            return tuple(steps)
    if getattr(query, "skill_id", None) == skill_id:
        steps = getattr(query, "preactivation", ()) or ()
        if steps:
            return tuple(steps)
    return None


def _preview_supported(query: Any) -> bool:
    """这一问的清单能不能走**步骤预览**（票 11）：这一问下发的**每一份**清单都有流水线才行。

    判据与 :func:`issued_manifest` 同源（预览端点自己也会再核一次"这一问有没有那份清单"），
    只是这里只回答"值不值得让前端去问"：没有流水线的技能（转化清单的【丈八蛇矛】/【龙胆】
    一类、借刀的附带指定清单）根本没有池回调可现算，声明能力只会让界面白问一次并落到
    fail-closed 的提示上。

    **`preview` 是"这一问"级别的开关，而前端把它用在每一份清单上**（`preactivation.js`
    的 `preactivationPreviewEnabled(pending)`）：所以这里是 **all** 而不是 any——只要这一问
    里还挂着一份没有流水线的清单（例：出牌阶段同时有【武翊】的清单与【丈八蛇矛】的转化
    清单），整问都不声明，界面照旧读各步的静态池。曾经写成 any ⇒ 点【丈八蛇矛】就发一次
    预览、端点按"没有预发动清单"拒掉、界面落到「取不到候选，请重试」（用户 2026-11-18
    实机报障）。

    **转化清单（``transform_preactivations``）一律不算**，即使这条技能的 id 另有一条流水线：
    转化清单由**转化提供者**现算（来源组 → 产物 → 目标），不是 ``SkillFlow`` 渲染出来的，
    预览端点拿 ``Step.order`` 回指流水线只会指到别的步骤。谋关羽【武圣】是第一条"转化清单
    + 出牌阶段开头的座位步流水线"同 id 并存的技能：``flow_for`` 会返回那条座位流水线，
    于是整问声明了 ``preview``，玩家一点转化清单就落到「取不到候选，请重试」（用户
    2026-12-08 窗口 1 实机报障）。判据按**清单来源**（这张表本身）而不是按技能 id。
    """
    from sgs.skills import flow_for

    if getattr(query, "transform_preactivations", None):
        return False
    timing = getattr(query, "timing", None)
    issued: list[str] = []
    for attribute in (
        "activation_preactivations",
        "preactivations",
    ):
        for skill_id, steps in (getattr(query, attribute, None) or {}).items():
            if steps:
                issued.append(str(skill_id))
    single = getattr(query, "preactivation", ()) or ()
    if single:
        issued.append(str(getattr(query, "skill_id", "")))
    return bool(issued) and all(flow_for(skill_id, timing) is not None for skill_id in issued)


def _mask_foreign_preactivations(payload: dict[str, Any]) -> None:
    """查看者不是询问者时，抹掉清单里**属于询问者**的牌面（W4-1；与观看私密同一条纪律）。

    覆盖技能清单（``preactivations``）、附带指定清单（``card_preactivations``，W5-02b）、
    单份清单（``preactivation``）与**逐候选**清单（``activation_preactivations``，票 02）
    四份载体。清单的选牌步
    候选用的是**实体牌 id**（本人手牌的 id）——把整份清单原样发给别人就等于泄露手牌。
    这里按步类型收窄：

    - 选牌步（``zones`` 非空）⇒ 候选清空（区 / 张数这些**公开形状**保留）；
    - 选座位 / 选项步 ⇒ ``when`` 里的前序答案（可能含被选中的牌 id）清空，候选（公开的
      ``seat:N`` / 选项文本）并成一行保留。

    ``Step.groups``（huo-mobile-batch 票 10 的合法来源组合）与 ``pool[*].options``
    **同一条泄露面**：每个元素都是询问者手里的实体牌 id。故两步**都**整格抹掉（不是置空
    数组——缺省 / 空在读取方那里的语义是"每个组合都合法"；非询问者没有可提交的清单，
    用最省的那一档即可）。

    这条只在**非询问者**路径上生效；产品调用点（``Session`` 的 ``human_seat`` 就是询问者）
    不受影响。与 :func:`_mask_watched_faces` 同姿态：fail-closed（查看者缺失即按非询问者）。
    """

    def mask(steps: list[dict[str, Any]]) -> None:
        for step in steps:
            # 先抹来源组合（只可能出现在选牌步上，但漏一条分支就是一条泄露面）。
            step.pop("groups", None)
            if step.get("zones"):
                # 票 12：选牌步的 ``disabled`` 与 ``options`` 是**同一条泄露面**（源牌级
                # 置灰的那些 id 同样来自询问者的手牌 / 装备），故一起清空。
                step["pool"] = [
                    {**entry, "options": [], "disabled": []}
                    for entry in (step.get("pool") or [])
                ]
                continue
            options: list[Any] = []
            disabled: list[Any] = []
            row_max: int | None = None
            for entry in step.get("pool") or []:
                for option in entry.get("options") or []:
                    if option not in options:
                        options.append(option)
                for blocked in entry.get("disabled") or []:
                    if blocked not in disabled:
                        disabled.append(blocked)
                if isinstance(entry.get("max"), int):
                    row_max = entry["max"] if row_max is None else max(row_max, entry["max"])
            masked_row: dict[str, Any] = {"when": [], "options": options}
            if row_max is not None:
                # 逐来源上限是公开形状（来源已抹掉 ⇒ 只能取各行最大，与 Step.max 同量级）。
                masked_row["max"] = row_max
            if disabled:
                # 置灰项也是**公开形状**（哪些名字此刻用不了，不含前序牌的任何信息）：
                # 合并成一行后取并集——宁可多画几个灰的，也不要把"点了必被拒"的名字
                # 画成可点的（与 `_assign_activation` 的 fail-closed 同向）。
                masked_row["disabled"] = disabled
            step["pool"] = [masked_row]

    for steps in (payload.get("preactivations") or {}).values():
        mask(steps)
    for steps in (payload.get("card_preactivations") or {}).values():
        mask(steps)
    for steps in (payload.get("activation_preactivations") or {}).values():
        mask(steps)
    mask(payload.get("preactivation") or [])


def _declared_arrange_count(declared: Any, state: Any, frame: Any) -> tuple[bool, int | None]:
    """声明的排列张数 → ``(是否可判定, 声明值)``（W6-07；评审 SPEC-a 的 fail-closed 补齐）。

    ``DeckTopArrange.count`` 有两档：``int``（定数）与 ``(state, frame) -> int``（观星 =
    ``min(存活数, 5)``）。旧实现只比 ``isinstance(declared, int)``，于是**唯一消费者**观星的
    张数走的是可调用档 ⇒ "声明与实际牌数对不上"那条分支在生产里**从未被执行过**（测试靠
    monkeypatch 一个 int 才走到）。

    可调用档要拿**当前局面 + 当前帧**求值，才能与本次实际牌数比较：``state`` 是引擎状态，
    ``frame`` 就是本函数已经读的栈顶帧（与 ``_skill_of_query`` 读的是同一帧）。排列询问
    来自**阶段体**，此时结算栈可以**是空的**（阶段体帧不压栈）⇒ ``frame`` 允许为 ``None``，
    由声明自己决定用不用它（观星的 ``_guanxing_count`` 只读 ``state``）。求值抛异常
    （声明硬读帧上下文 / 写错）按"判定不了"处理 —— 投影宁可不给规格，也不猜一个。
    """
    if isinstance(declared, int):
        return True, int(declared)
    if declared is None or not callable(declared):
        return False, None
    try:
        return True, int(declared(state, frame))
    except Exception:  # noqa: BLE001 —— 声明回调的异常一律折算成"判定不了"，不冒到 HTTP 层
        return False, None


def _arrange_spec(
    engine: Any, query: Query, revealed: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """``ARRANGE`` 询问的**排列规格**（W6-03；spec §4.3 / S2）。

    询问体只带被授予的牌面：``ArrangeContext.count`` / ``split`` 由 ``_build_query``
    丢掉（不进记录流），故界面要的张数 / 切分只能由**投影**读
    :attr:`~sgs.skills.catalog.SkillDef.deck_arrange` —— 与 ``Arrange`` 步引用**同一个**
    :class:`~sgs.skills.flow.DeckTopArrange` 对象（一份声明，不是两份）。技能归属走
    :func:`_skill_of_query` 的**阶段体**先例（与【观星】的 ``requirement`` 同一条判据：
    阶段体帧不压栈，读 ``Engine.phase_body_skill()``），不另翻栈帧。

    返回 ``{count, split}``：``count`` = 本次实际张数（``revealed`` 的长度）；``split`` =
    :data:`~sgs.skills.FREE_SPLIT`（线上取值 ``"free"``）或 ``{"top": int, "bottom": int}``。
    牌面**不在这里重发**（W6-07 / 评审 J9）：它已经在同一份载荷的 ``revealed`` 里，前端读
    那一份；同一张列表序列化两次只会让"哪一份是真源"变含混。

    **fail-closed**（S2）：拿不到引擎（409 的裸 ``Query``）/ 技能归属 / 排列规格、``fixed``
    的形状不完整或 ``top + bottom != count``、声明张数（**含可调用档**）与实际牌数对不上
    ⇒ ``None``。前端据此画"排列不可用，请刷新"，而不是从候选里猜一个规格。
    """
    if engine is None or str(getattr(query, "kind", "")) != "ARRANGE":
        return None
    if not revealed:
        # 不是询问者（或裸 Query 且调用方没声明查看者）⇒ 没有牌面就没有可摆的排列面。
        return None
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    frame = frames[-1] if frames else None
    if frame is None:
        # 帧外时机（`GAME_START` / `PHASE_DRAW_END` / `PHASE_FINISH` …）：帧住在
        # `_turn_data`、不在结算栈上。声明回调（张数 / 切分 / 牌面）读帧私有事实
        # （谁在放牌），故这里要把它取回来——否则规格恒为 None、界面 fail-closed。
        provider = getattr(engine, "phase_body_frame", None)
        if callable(provider):
            frame = provider()
    data = frame.data if frame is not None else {}
    skill_id = _skill_of_query(engine, query, data)
    definition = _definition_of(engine.state, skill_id) if skill_id is not None else None
    spec = getattr(definition, "deck_arrange", None) if definition is not None else None
    if spec is None:
        return None
    count = len(revealed)
    known, declared = _declared_arrange_count(getattr(spec, "count", None), engine.state, frame)
    if not known or declared != count:
        # 声明张数不可判定，或与实际发到的牌数不同 ⇒ 规格对不上，不拿它猜。
        return None
    if hasattr(spec, "top_of"):
        # **两行交换**（huo-shenzhugeliang 票 02；首个载体 = 神诸葛亮【七星】）：两行是
        # 具名的（「星」/「手牌」），切分点由声明的 ``top`` 现算，答案由界面构造
        # （``enumerate=False``）且行内不可调序（``reorder=False``）。
        try:
            top = int(spec.top_of(engine.state, frame))
        except Exception:  # noqa: BLE001 —— 声明回调异常一律折算成"判定不了"
            return None
        if not 0 <= top <= count:
            return None
        return {
            "count": count,
            "split": {"top": top, "bottom": count - top},
            "rows": {"top": spec.top_label, "bottom": spec.bottom_label},
            "enumerate": bool(spec.enumerate_candidates),
            "reorder": bool(spec.reorder),
            "startsOnTop": bool(getattr(spec, "starts_on_top", False)),
        }
    split_spec = getattr(spec, "split", None)
    split: str | dict[str, int]
    if split_spec == FREE_SPLIT:
        split = FREE_SPLIT
    else:
        top = getattr(split_spec, "top", None)
        bottom = getattr(split_spec, "bottom", None)
        if not isinstance(top, int) or not isinstance(bottom, int):
            return None
        if top < 0 or bottom < 0 or top + bottom != count:
            # 固定切分的两行必须恰好排完这几张牌（评审 J6）；声明与实际张数对不上就不下发。
            return None
        split = {"top": top, "bottom": bottom}
    return {"count": count, "split": split}


def _harvest_resolve_frame(engine: Any) -> Any:
    """结算栈上**最内层**的【五谷丰登】``RESOLVE`` 帧；没有就 ``None``。

    五谷的逐目标取牌是一个 ``RESOLVE`` 帧 + 游标（票 27），目标之间只推进 ``cursor``；
    无懈用**帧上叠帧**的方式结算（票 11 §2），故搜索整条栈而不是只看栈顶——被问无懈时
    栈顶是那张【无懈可击】的 ``USE`` / ``RESOLVE`` 帧，五谷帧在它下面。
    """
    frames = getattr(getattr(engine, "stack", None), "frames", ()) or ()
    for frame in reversed(frames):
        if getattr(frame, "kind", None) is not FrameKind.RESOLVE:
            continue
        card = frame.data.get("card")
        if getattr(card, "type", None) == "harvest":
            return frame
    return None


def _harvest_revealed_ids(engine: Any, frames: list[Any], frame: Any) -> tuple[int, ...]:
    """本次五谷**亮出的全部牌**，按亮牌顺序（``card_id`` 元组）。

    帧私有 ``revealed`` 每取走一张就缩短一次（``pick_harvest`` 写回），故它只够表达"还剩
    什么"，**不是**完整集合、更保不住位置。完整集合从**记录流**里取：亮牌是一条
    ``deck → processing`` 的 ``card_move``（B5 的 ``reveal_harvest`` 发出），``cards``
    的顺序就是亮牌顺序。拿不到记录时退回同一 ``USE`` 帧的 ``revealed``（它不缩短）；
    再拿不到才用结算帧当前那份（fail-soft，至少不编牌）。
    """
    use_frame = None
    at = next((index for index, candidate in enumerate(frames) if candidate is frame), None)
    if at is not None:
        for candidate in reversed(frames[:at]):
            if getattr(candidate, "kind", None) is FrameKind.USE:
                use_frame = candidate
                break
    use_frame_id = use_frame.frame_id if use_frame is not None else None
    ids: list[int] = []
    for record in getattr(engine, "records", ()) or ():
        if getattr(record, "kind", None) != "delta":
            continue
        if getattr(record, "delta_type", None) != "card_move":
            continue
        if use_frame_id is not None and record.frame_id != use_frame_id:
            continue
        from_zone = getattr(record.from_zone, "zone", None)
        to_zone = getattr(record.to_zone, "zone", None)
        if from_zone is not Zone.DECK or to_zone is not Zone.PROCESSING:
            continue
        ids.extend(int(card.card_id) for card in record.cards)
    if ids:
        return tuple(ids)
    if use_frame is not None:
        return tuple(int(cid) for cid in use_frame.data.get("revealed", ()))
    return tuple(int(cid) for cid in frame.data.get("revealed", ()))


def _harvest_taken(engine: Any, frame: Any, revealed: tuple[int, ...]) -> dict[int, int]:
    """``card_id → 拿牌者座位``：折叠本帧里记录过的 ``processing → hand`` 移动。

    ``pick_harvest`` 的搬牌落在五谷的 ``RESOLVE`` 帧（``move_in_frame`` 用帧 id 记账），
    故只收 ``frame_id == 本帧`` 的 ``card_move``。取到的牌一定在亮牌集合里；其余移动
    （无懈进弃牌堆、结算完弃余牌）不是"被拿走"，不收。
    """
    known = set(revealed)
    taken: dict[int, int] = {}
    for record in getattr(engine, "records", ()) or ():
        if getattr(record, "kind", None) != "delta":
            continue
        if getattr(record, "delta_type", None) != "card_move":
            continue
        if getattr(record, "frame_id", None) != frame.frame_id:
            continue
        if getattr(record.from_zone, "zone", None) is not Zone.PROCESSING:
            continue
        if getattr(record.to_zone, "zone", None) is not Zone.HAND:
            continue
        seat = getattr(record.to_zone, "seat", None)
        if seat is None:
            seat = getattr(record, "owner", None)
        if seat is None:
            continue
        for card in record.cards:
            card_id = int(card.card_id)
            if card_id in known and card_id not in taken:
                taken[card_id] = int(seat)
    return taken


def _harvest_facts(
    engine: Any,
    frames: list[Any],
    frame: Any,
    cache: dict[str, Any] | None,
) -> tuple[tuple[int, ...], dict[int, int]]:
    """亮牌集合 + 获得者表（两次**全记录扫描**）的缓存版（table-ux-overhaul 票 18）。

    五谷状态现在挂在**每一次视图下发**上（`view.harvest`），而轮询是最热的入口：不缓存
    就是每拍两次全记录扫描。两件事实都只由「记录条数 + 五谷帧 id」决定——
    ``pick_harvest`` 的搬牌与帧数据的改写都发生在同一条 ``card_move`` 记录里（记录只增），
    故同一个键 ⇒ 同一个结果。缓存只存这两件**中间事实**，不存载荷本身：调用方每次仍拿到
    新造的 dict，查看者标签（`_decorate_card_tags`）不会跨次残留。

    ``cache`` 由会话持有（``Session.harvest_cache``），`view` 与 `pending` 两处派生共用；
    ``None`` = 不缓存（单测 / 探针直接调 :func:`harvest_state` 时）。
    """
    records = getattr(engine, "records", ()) or ()
    key = (len(records), getattr(frame, "frame_id", None))
    if cache is not None and cache.get("key") == key:
        return cache["revealed"], cache["taken"]
    revealed = _harvest_revealed_ids(engine, frames, frame)
    taken = _harvest_taken(engine, frame, revealed) if revealed else {}
    if cache is not None:
        cache["key"] = key
        cache["revealed"] = revealed
        cache["taken"] = taken
    return revealed, taken


def harvest_state(engine: Any, *, cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """【五谷丰登】结算的**服务端派生状态**（U2-11 / D10）：只读公开事实，进询问载荷。

    数据源只有两处：

    - **结算栈**上那个五谷 ``RESOLVE`` 帧：``targets``（取牌顺序）、``cursor``（当前目标）、
      ``canceled``（当前目标刚被无懈）、``source`` / ``card``；
    - **记录流**：亮牌那条 ``deck → processing`` 的 ``card_move``（完整集合 + 亮牌顺序）与
      每次取牌的 ``processing → hand`` 移动（``card_id → 座位``）。

    ``cache`` = 那两次全记录扫描的**按键缓存**（票 18；见 :func:`_harvest_facts`）。键只由
    记录条数与五谷帧决定，故"没有新记录的空转轮询"不重扫整条流。

    它**不改记录流、不进金录像**：字段只在下发时现算，引擎的帧 / delta / 查询一个字节不动。

    状态口径（D4 / D10）：

    - ``pending``：还没轮到；
    - ``current``：``cursor`` 指到的目标（本轮正在取牌 / 正在被问无懈）；
    - ``taken``：已取走一张牌，``card`` 是那张牌的 id；
    - ``invalid``：**最终没拿到牌**——被无懈且未被反无懈救回，或这一步被跳过。反无懈救回
      的目标会照常被问、照常拿到牌，故天然落在 ``taken``；判定只读"这个目标处理完了没有"
      与"记录里有没有它的 ``processing → hand`` 移动"，不解析无懈链。
    - 每个目标另带 ``cancelled`` / ``reason`` 两个**保留位**：将来"先被指定、后被取消"
      （如界甘宁【奋威】）由生产者置 ``cancelled``，界面按同一种红显示；标准包没有该技能，
      故现在恒为 ``false`` / ``null``。

    取不到五谷帧 / 一张亮牌都没有 ⇒ ``None``（界面据此不开亮牌弹窗）。
    """
    frame = _harvest_resolve_frame(engine)
    if frame is None:
        return None
    frames = list(getattr(getattr(engine, "stack", None), "frames", ()) or ())
    revealed, taken = _harvest_facts(engine, frames, frame, cache)
    if not revealed:
        return None
    state = getattr(engine, "state", None)
    lookup = _card_lookup(state) if state is not None else {}
    card = frame.data.get("card")
    card_face = card_payload(card, lookup=lookup) if card is not None else None

    revealed_payload: list[dict[str, Any]] = []
    for card_id in revealed:
        model = lookup.get(card_id)
        if model is None:
            continue
        entry = card_payload(model, lookup=lookup)
        entry["taken_by"] = taken.get(card_id)
        revealed_payload.append(entry)

    target_seats = tuple(int(seat) for seat in frame.data.get("targets", ()))
    cursor = frame.data.get("cursor")
    if not isinstance(cursor, int):
        cursor = 0
    current_canceled = bool(frame.data.get("canceled"))
    taken_by_seat: dict[int, int] = {}
    for card_id, seat in taken.items():
        taken_by_seat.setdefault(seat, card_id)
    targets_payload: list[dict[str, Any]] = []
    for index, seat in enumerate(target_seats):
        card_id = taken_by_seat.get(seat)
        if index < cursor:
            status = "taken" if card_id is not None else "invalid"
        elif index == cursor:
            status = "invalid" if current_canceled else "current"
        else:
            status = "pending"
        targets_payload.append(
            {
                "seat": seat,
                "status": status,
                "card": card_id,
                "cancelled": False,
                "reason": None,
            }
        )
    current = target_seats[cursor] if 0 <= cursor < len(target_seats) else None
    source = frame.data.get("source")
    return {
        "active": True,
        "key": f"harvest:{frame.frame_id}:{getattr(card, 'card_id', '')}:{source}",
        "title": getattr(card, "name", None) or "五谷丰登",
        "hint": HARVEST_REQUIREMENT,
        "source": int(source) if source is not None else None,
        "card": card_face,
        "revealed": revealed_payload,
        "targets": targets_payload,
        "current": current,
    }


def session_harvest_state(session: Session) -> dict[str, Any] | None:
    """五谷结算的**视图级**派生状态（table-ux-overhaul 票 18 / 服务端 D 方案）。

    与 `pending_payload` 里的 ``harvest`` **同一份**派生（:func:`harvest_state`，同一份
    `Session.harvest_cache`），只是不再挂在某一次询问上：会话的 ``view`` 每次下发都带它
    （键恒在，结算结束 ⇒ ``None``）。客户端因此每次视图提交都能读到"谁拿走了哪张 / 目标条
    四态 / 当前目标"，不必等**下一条恰好带 harvest 的询问**——五谷整段结算里只有一部分
    目标会真的变成一条 pending。

    牌面标签与询问载荷同一条口径（``_decorate_card_tags``：牌面已公开 ⇒ 带标签），亮牌是
    公开处理区，故不按"是不是应答者"收口。返回值是**新造的 dict**：缓存只存中间事实
    （见 :func:`_harvest_facts`），标签不会跨次残留。
    """
    harvest = harvest_state(session.engine, cache=getattr(session, "harvest_cache", None))
    if harvest is None:
        return None
    state = getattr(session.engine, "state", None)
    _decorate_card_tags(harvest.get("card"), state, session.human_seat)
    for card in harvest.get("revealed") or []:
        _decorate_card_tags(card, state, session.human_seat)
    return harvest


_LUOSHEN_REPEAT_PREFIX = "luoshen:repeat:"


def _record_enum_text(value: Any) -> str:
    """记录里的枚举 / 字符串统一成文本（``MoveReason.JUDGE`` → ``"JUDGE"``）。"""
    return str(getattr(value, "value", value) or "")


def _record_judge_card(record: Any) -> CardRef | None:
    """一条 ``card_move`` 是不是"判定牌进处理区"；是则返回那张判定牌。"""
    if getattr(record, "kind", None) != "delta":
        return None
    if getattr(record, "delta_type", None) != "card_move":
        return None
    if _record_enum_text(getattr(record, "reason", None)).upper() != "JUDGE":
        return None
    to_zone = getattr(record, "to_zone", None)
    if _record_enum_text(getattr(to_zone, "zone", None)).lower() != "processing":
        return None
    cards = tuple(getattr(record, "cards", ()) or ())
    return cards[0] if len(cards) == 1 else None


def _judge_cards(records: Iterable[Any], after_seq: int, before_seq: int) -> list[CardRef]:
    """一段记录流里按 seq 排序的全部判定牌（``card_move(reason=JUDGE, to=processing)``）。"""
    found: list[tuple[int, CardRef]] = []
    for record in records:
        seq = int(getattr(record, "seq", -1) or -1)
        if seq <= after_seq or seq >= before_seq:
            continue
        card = _record_judge_card(record)
        if card is not None:
            found.append((seq, card))
    found.sort(key=lambda pair: pair[0])
    return [card for _seq, card in found]


def _judgment_card_payload(engine: Any, card: CardRef, lookup: Mapping[int, CardRef] | None) -> dict[str, Any]:
    try:
        ref = engine.state.card(int(card.card_id))
    except Exception:  # noqa: BLE001 - 展示派生 fail-visible：牌表缺项时用记录里的 CardRef
        ref = card
    return card_payload(ref, lookup=lookup)


def judgment_reveal_state(
    engine: Any,
    query: Query,
    lookup: Mapping[int, CardRef] | None,
) -> dict[str, Any] | None:
    """A1：洛神连续判定的**纯显示层派生**（不进记录流 / 06 / 金录像）。

    读取的都只是服务端已有事实：记录流里的 ``SKILL_ACTIVATION`` 询问（本次循环的起点）、
    ``SELECT_OPTION`` 继续询问、以及 ``card_move(reason=JUDGE, to=processing)`` 的判定牌。

    - 继续询问 ⇒ ``{chain_key, cards, final: False}``：``cards`` = **本次循环从第一张到
      当前这张**的全部判定牌（按判定顺序，前一张不丢）；
      ``chain_key = judge-loop:<activation seq>``，同一轮循环内不变；
    - 循环结束（红牌 / 放弃）后的**第一条同座位询问** ⇒ ``{chain_key, cards, final: True}``：
      ``cards`` 仍含本次循环的全部判定牌（红牌终止时含红牌）；前端据此关闭弹窗；
      ``final`` 的语义就是"循环已结束、请关窗"，不表示"还属于循环"；
    - 没有下一份 pending（局终 / 死亡 / 换会话）⇒ 本字段不出现，前端在 ``pending == null``
      或 ``viewStartsNewSession`` 时关窗（`syncDialog` 的既有生命周期，不新增定时器）。

    取不到激活询问 / 判定牌时返回 ``None``（fail-closed，不猜链）。
    """
    records = tuple(getattr(engine, "records", ()) or ())
    current_seq = int(getattr(query, "seq", -1) or -1)
    if current_seq < 0:
        return None

    activation_seq: int | None = None
    for record in records:
        if getattr(record, "kind", None) != "query":
            continue
        seq = int(getattr(record, "seq", -1) or -1)
        if seq > current_seq:
            continue
        inner = getattr(record, "query", None)
        if inner is None or str(getattr(inner, "kind", "")) != "SKILL_ACTIVATION":
            continue
        if str(getattr(inner, "skill_id", "")) in (LUOSHEN, JIE_LUOSHEN):
            activation_seq = seq
    if activation_seq is None:
        return None

    last_continue: int | None = None
    for record in records:
        if getattr(record, "kind", None) != "query":
            continue
        seq = int(getattr(record, "seq", -1) or -1)
        if seq <= activation_seq or seq > current_seq:
            continue
        inner = getattr(record, "query", None)
        if inner is None:
            continue
        if str(getattr(inner, "skill_id", "")).startswith(_LUOSHEN_REPEAT_PREFIX):
            last_continue = seq

    chain_key = f"judge-loop:{activation_seq}"
    if str(getattr(query, "skill_id", "")).startswith(_LUOSHEN_REPEAT_PREFIX):
        cards = _judge_cards(records, activation_seq, current_seq)
        if not cards:
            return None
        return {
            "chain_key": chain_key,
            "cards": [_judgment_card_payload(engine, card, lookup) for card in cards],
            "final": False,
        }

    if last_continue is None:
        return None
    actor = int(getattr(query, "actor", -1) or -1)
    first_after: int | None = None
    for record in records:
        if getattr(record, "kind", None) != "query":
            continue
        seq = int(getattr(record, "seq", -1) or -1)
        if seq <= last_continue:
            continue
        inner = getattr(record, "query", None)
        if inner is None or int(getattr(inner, "actor", -1) or -1) != actor:
            continue
        first_after = seq
        break
    if first_after != current_seq:
        return None
    cards = _judge_cards(records, activation_seq, current_seq)
    if not cards:
        return None
    return {
        "chain_key": chain_key,
        "cards": [_judgment_card_payload(engine, card, lookup) for card in cards],
        "final": True,
    }


def _two_row_watch_face(query: Query) -> bool:
    """这一步是不是**两行观看手牌**的选牌面（lei-shenganning 票 93 的框架面）。

    判据只读**询问形状**，不认技能 id：

    - ``SELECT_CARDS`` ∧ ``spec.max_per_suit`` 有值（"每种花色至多一张"这条约束是面自己的
      声明，不是技能名）；
    - 槽位**恰好跨两个座位**，且其中一个是询问者自己 ⇒ 上行 = 对方手牌、下行 = 自己的手牌；
      只有一手（目标 0 手牌，票面说"不该出现"）⇒ 不套本模板、整面 fallback（§3 B1）；
    - 槽位为空 = 凑不出四色的**空选择面**（引擎 ``ask_when_empty=True``）：整副被观看的手牌
      仍在 ``revealed`` 里，仍开这个模板，只有「放弃」一个出口。**空面的 ``revealed`` 约定
      只含上行（被观看角色）那一手**——正常面的 ``revealed`` 才是两副手牌的并集（观看授予）。

    判据跑在 ``_mask_watched_faces`` **之前**读原始询问：``revealed`` 是授予应答者的观看
    通道，非应答者的载荷里已被抹空；但"这一步是两行观看面"是**公开形状**（哪两个座位的手牌
    在面里、要不要四色），非应答者也要按两行画位置（票面 §3 B4）。牌面本身仍只由
    ``_mask_watched_faces`` 决定，本函数不碰任何牌面。

    与前端 :func:`modal.js:isWatchTwoRowsStep` 读的是**同一形状**、但读取面不同：这里拿到
    未抹的询问（``revealed`` 恒在），前端拿到的是抹后的载荷（非应答者的 ``revealed`` 为空，
    只能靠服务端下发的 ``dialog`` 标记补上"这是观看面"的证据）。
    """
    if str(getattr(query, "kind", "")) != "SELECT_CARDS":
        return False
    spec = getattr(query, "spec", None)
    if spec is None or not getattr(spec, "max_per_suit", None):
        return False
    if not getattr(query, "revealed", ()):
        return False
    slots = getattr(query, "slots", ()) or ()
    if not slots:
        return True
    seats: set[int] = set()
    for slot in slots:
        ref = getattr(slot, "ref", None)
        if ref is None or getattr(ref, "seat", None) is None:
            return False
        seats.add(int(ref.seat))
    if len(seats) != 2:
        return False
    return int(query.actor) in seats


def _discard_pickable(query: Query) -> list[int] | None:
    """弃牌询问的**可弃池**：候选（``DiscardCards``）里出现过的全部 ``card_id``（升序）。

    数据来源是**候选生成期**那份池：``effects.actions._discard`` 从
    ``counts_toward_hand`` 的牌里**全枚举** ``C(池, count)`` ⇒ ``count >= 1`` 且
    ``len(池) >= count`` 时，每个池成员必然出现在至少一条候选里，于是"候选里出现过的
    牌"就是那份池。投影只做集合化（**转发**），不重算 ``counts_toward_hand``，
    也不改 ``DiscardQuery``（记录流 / 金录像 / ``_AI_READ_POINTS`` 一个字节不动）。

    读的是**询问模型**的 ``legal_actions``（不是下发用的 ``payload`` 那一份）：票 05 会把
    线上的 DISCARD 候选换成一副骨架，逐条集合那时读不到了，``pickable`` 必须在此之前
    定下来（票 05 只重排下发，不碰询问模型）。
    """
    pool: set[int] = set()
    for action in query.legal_actions:
        if getattr(action, "kind", "") != "DiscardCards":
            continue
        for card in getattr(action, "cards", ()):
            pool.add(int(card.card_id))
    return sorted(pool) if pool else None


def _pending_model(query: Query) -> Query:
    """要序列化的那份询问：``DISCARD`` 换成**骨架版**（hand-stack 票 05 的线上形态）。

    弃牌的线上候选只有一条空 ``cards`` 的骨架（集合由界面按手牌拼）——可询问模型里的
    ``legal_actions`` 是 ``C(可弃池, count)`` 的**全枚举**（20 张弃 16 = 4,845 条，每条
    16 个 CardRef）。旧写法先把全枚举 dump 成 dict（``query.model_dump`` 认一次 +
    逐条 ``action.model_dump`` 又一次），随后整份换成骨架扔掉 ⇒ 20 张手牌时一次
    ``pending_payload`` 白烧 ≈1.7 s；而它在**每个视图**（含 2 秒一次的轮询）都要算一遍。

    换成骨架版**再序列化**：形状 / 键序 / 缺省值仍由 ``sgs.state`` 的冻结模型生成
    （不手写字典），输出与"dump 完再换成骨架"逐字节相同，只是不再造那几千份中间 dict。
    询问模型 / 记录流 / 金录像一个字节不动（改的只是**下发**那一份）。
    """

    if str(getattr(query, "kind", "")) != "DISCARD":
        return query
    return query.model_copy(
        update={"legal_actions": (DiscardCards(cards=(), answers_seq=query.seq),)}
    )


def pending_payload(
    session: Session | Query | None, *, human_seat: int | None = None
) -> dict[str, Any] | None:
    """一次询问的**可应答形态**——带候选、带询问者自己的视角（前端只 pick，不自己拼 Action）。

    收 ``Session``（取它的当前挂起，查看者 = 它的 ``human_seat``）、``Query``（409 里附带的
    现状，查看者得由调用方用 ``human_seat`` 声明）或 ``None``（无挂起）。

    ``legal_actions`` 保留（既有测试、超时兜底与"提交必须原样取自候选"的自我核对都读它），
    ``candidate_index`` 是本轮新增的**索引形状**：界面用它手选目标，不再逐条铺候选按钮。

    **观看私密（票 15，评审 finding ①）**：这份载荷只有在**查看者就是挂起者**时才带
    ``slots[].card`` / ``revealed``（见 :func:`_mask_watched_faces`）。查看者的真源分两条：

    - 收 ``Session`` ⇒ 它的 ``human_seat``（唯一的会话级真源，``human_seat`` 参数忽略）；
    - 收裸 ``Query``（409 里附带的那份现状）⇒ 只能由 ``human_seat`` 声明——**没声明就抹掉**
      （fail-closed）。旧签发把裸 ``Query`` 当"构造时本就只为人类座位"原样放行，而
      `serve.py` 的 409 分支传的正是裸 ``Query`` ⇒ 两张观看牌面随 409 直接下发（稳定复现见
      `tests/test_web.py::test_the_409_path_does_not_hand_the_watched_faces_to_a_query_without_a_viewer`）。
      现在 :class:`~sgs_web.session.StaleAnswer` 自己带着 ``human_seat``，那条路径照样判得出归属。
    """
    if session is None:
        return None
    if isinstance(session, Session):
        query = session.pending
        viewer: int | None = int(session.human_seat)
    else:
        query = session
        viewer = None if human_seat is None else int(human_seat)
    if query is None:
        return None
    payload = _pending_model(query).model_dump(mode="json")
    foreign = viewer is None or int(query.actor) != viewer
    if foreign:
        _mask_watched_faces(payload)
    if str(getattr(query, "kind", "")) != "DISCARD":
        payload["legal_actions"] = [
            action.model_dump(mode="json") for action in query.legal_actions
        ]
    payload["candidate_index"] = candidate_index(query)
    # **弃牌询问的可弃池**（hand-stack 票 02，spec §3.3 / §2 Q10）：``pending.pickable`` =
    # 候选生成期那份池（``effects.actions._discard`` 的 ``counts_toward_hand`` 过滤），投影
    # **原样转发**——界面据此把池外的牌画常规置灰、拒绝收进 ``state.picks``（今天点了池外的
    # 牌只会得到"这个组合不在合法候选里"）。只对 ``DISCARD``、且只在**查看者就是应答者**时
    # 出现：**键的缺席是保证**（与 ``structural`` / ``preview`` / ``pick_preview`` 同一姿态）
    # ——其余询问、别人的面、合成 / 旧载荷都不带它，前端 fail-closed 退回今天的行为。
    # 它是**网页载荷字段**、不是 ``Query`` 模型字段 ⇒ 不进记录流、金录像逐字节不变。
    # 派生自询问模型的候选、且排在下发重排之前（票 05 会换掉 ``payload`` 里的骨架）。
    if str(getattr(query, "kind", "")) == "DISCARD" and not foreign:
        pickable = _discard_pickable(query)
        if pickable is not None:
            payload["pickable"] = pickable
    # 次序即语义（bug-batch 票 13）：`ordered` 与 `structural` 同一姿态（`exclude=True`），
    # `model_dump` 不带它 ⇒ 接入层显式下发。**只在真的时候加键**（缺省询问的载荷逐键不变）。
    # 读方 = `pending.js:seatMultiChoices`：按 `state.selectedTargets` 的点击序输出 `seat:N`。
    if getattr(query, "ordered", False):
        payload["ordered"] = True
    # 预发动清单（W4-1）：**不进记录流**（询问字段 ``exclude``），故接入层显式下发。
    # 主动入口 = 技能 id → 清单；被动入口 = 单份清单。没有时给空值，键恒在（读取方契约）。
    # 载荷键与**询问模型字段**同名（``preactivations`` / ``preactivation``，读取方 = app.js）：
    # W5-00 把两族拼写统一到正确写法，改键仍要两头一起改。
    # W4-3：转化技的清单是**本地入口**（确认 = 普通候选，不是复合动作），但载体同一个键：
    # 界面按技能声明上的 ``preactivated`` 分辨"复合动作 / 本地入口"，读取方因此只有一处。
    manifests = dict(getattr(query, "preactivations", None) or {})
    manifests.update(getattr(query, "transform_preactivations", None) or {})
    payload["preactivations"] = _preactivation_payload(manifests)
    # 附带指定的**牌名清单**（W5-02b 借刀）：主动入口的第三种载体，键 = ``card.type``
    # （如 ``borrowed_sword``）。界面点手牌时按这张表进入两步清单，再拼
    # ``UseCard(card, targets=(A,), designations=(Bn,))``；接入层**不重算**池 / 合法性。
    payload["card_preactivations"] = _preactivation_payload(
        getattr(query, "card_preactivations", None) or {}
    )
    payload["preactivation"] = _steps_payload(getattr(query, "preactivation", ()) or ())
    # **逐候选**的预发动清单（票 01 的 ``SkillActivationQuery.activation_preactivations``；
    # 票 02 的读取面 = ``preactivation.js:preactivationManifest``）：同一时机有 N 条技能
    # 候选时，每条候选各有自己的一份清单，界面按**选中的那条**取；单候选面上它与上面的
    # ``preactivation`` 同源（旧面一字不变）。同样是 ``exclude=True`` 的本地面 ⇒ 接入层
    # 显式下发；键恒在（没有清单时给空表），读取方不必先判键存在。
    payload["activation_preactivations"] = _preactivation_payload(
        getattr(query, "activation_preactivations", None) or {}
    )
    # **自动展开**（qunying 票 11）：前一个事件结算完、下一个事件待选时，引擎点名这条技能
    # （``PlayPhaseQuery.auto_start``，``exclude=True`` 的本地面）⇒ 界面渲染时直接摊开它的
    # 清单，玩家不必再点一次技能按钮。**键的缺席是保证**：其余技能 / 其余询问的载荷逐字节
    # 不变（与 ``preview`` / ``default_choice`` / ``structural`` 同一姿态），读取方
    # = ``preactivation.js:autoStartPreativation``，由 ``pending.js:renderPending`` 调用。
    auto_start = tuple(getattr(query, "auto_start", ()) or ())
    if auto_start:
        payload["auto_start"] = list(auto_start)
    # **步骤预览的可用声明**（table-ux-overhaul 票 11）：这一问有"有流水线的清单"才带
    # ``"preview": true``——即 ``POST …/preview`` 对这一问真能算。前端据此决定"每次选择
    # 变化问一次后端"；**键的缺席是保证**：合成载荷 / 没有流水线的转化清单 / 旧载荷都不带
    # 它，界面照旧读清单里的静态池（与 ``structural`` / ``default_choice`` 同一姿态）。
    if _preview_supported(query):
        payload["preview"] = True
    # **选牌预览的可用声明**（table-ux-overhaul 票 15）：``SELECT_CARDS`` 且查看者就是应答者
    # 时带 ``"pick_preview": true``——``POST …/preview`` 的选牌那一档对这一问真能算
    # （端点的判据与这里同源：kind + actor）。前端据此在**自家手牌面**上每次选牌问一次
    # "哪些槽位还点得动"；**键的缺席是保证**：合成载荷 / 别人的面 / 旧载荷都不带它，界面
    # 照旧只按面形状渲染（与 ``preview`` / ``structural`` 同一姿态）。
    # 它是**网页载荷**字段、不是 ``Query`` 模型字段 ⇒ 不进记录流、金录像逐字节不变。
    if str(getattr(query, "kind", "")) == "SELECT_CARDS" and not foreign:
        payload["pick_preview"] = True
    # 「是否发动」的**默认候选**（yijiang-2014-round2 票 15 / 路线 B）：投影按
    # :data:`_DEFAULT_ACTIVATE_SKILLS` 登记表下发；前端 ``answer.js:buildAction`` 在玩家
    # 没选任何候选时据此返回候选里那条 ``ActivateSkill``。**只有登记过的技能才带这个键**
    # ——其余「是否发动」（苦肉 / 洛神 / …）载荷逐字节不变（键的缺席就是那个保证）。
    # **两段式**（bug-batch 2026q4 票 12）的第一问同理，但只限**没有清单**的那一问：
    # 第二问带清单，须走预发动入口（提交 = 复合动作）。
    skill_id_now = str(getattr(query, "skill_id", ""))
    has_manifest = bool(
        getattr(query, "preactivation", ())
        or getattr(query, "activation_preactivations", None)
    )
    if str(getattr(query, "kind", "")) == "SKILL_ACTIVATION" and (
        skill_id_now in _DEFAULT_ACTIVATE_SKILLS
        or (skill_id_now in _TWO_STAGE_ACTIVATION_SKILLS and not has_manifest)
    ):
        payload["default_choice"] = "activate"
    # **弃牌候选的线上骨架**（hand-stack 票 05，spec §2 Q5 / §4）：``_discard`` 的
    # ``C(可弃池, count)`` 全枚举**只**服务询问模型 / 记录流 / 金录像 / AI 读的那一份；
    # 线上换成**一条空 cards 的骨架**，集合由界面按 ``snapshot.self_hand`` 的九键
    # ``bareCardRef`` 拼出，服务端在收答案时按**成员判定**裁决（`submit` 没给
    # DiscardCards 开结构旁路）。骨架由**模型**生成，不手写字典——形状 / 键序 / 缺省值
    # 都归 ``sgs.state`` 那一份冻结模型。
    # **什么时候换成骨架 = 序列化之前**（:func:`_pending_model`）：先 dump 全枚举再换，
    # 等于把几千条候选 dump 出来就扔掉（20 张手牌一次 ≈1.7 s，每个视图都付）。
    # 这条排在 ``pickable`` 之后：票 02 的池从**询问模型**的候选派生，不受下发换骨架影响。
    if foreign:
        _mask_foreign_preactivations(payload)
    # **不枚举档**多选（yijiang-2014-round2 票 21）：询问上的 ``structural`` 是 ``exclude=True``
    # 的本地面（不进记录流 / 金录像），前端看不到它；投影显式下发一个 ``structural: true``
    # 让 ``answer.js`` 知道"候选只有骨架、集合由界面自己拼"。与 ``default_choice`` 同一姿态：
    # **只有这一档才带这个键**，其余多选面（界神速）的载荷逐字节不变（键的缺席就是那个保证）。
    # hand-stack 票 05 把同一档扩到 **DISCARD**：候选也只有一副骨架，集合由界面按手牌拼；
    # 其余询问的键缺席不变。
    if (
        str(getattr(query, "kind", "")) == "SELECT_OPTIONS"
        and bool(getattr(query, "structural", False))
    ) or str(getattr(query, "kind", "")) == "DISCARD":
        payload["structural"] = True
    # 询问窗口的"谁对谁做了什么"：从**结算栈顶帧 + 询问本身**派生的表现层事实。
    # 只有拿得到 ``Session``（= 拿得到引擎）时才算；409 里附带的那份现状（裸 ``Query``）为 None。
    payload["context"] = (
        query_context(session.engine, query) if isinstance(session, Session) else None
    )
    # 排列规格（W6-03 / S2）：``ARRANGE`` 询问只带牌面，张数 / 切分由投影读
    # ``SkillDef.deck_arrange``（与 ``Arrange`` 步同一对象）。只有收 ``Session`` 才拿得到
    # 引擎；409 里附带的裸 ``Query`` ⇒ ``None``（fail-closed，前端画"排列不可用"）。
    # 与 ``context`` 同姿态：派生数据**不进记录流**，既有 Golden Replay 一行不改。
    # W6-07：牌面**不在这里重发**——前端读同一份载荷的 ``revealed``（评审 J9）。
    payload["arrange"] = (
        _arrange_spec(session.engine, query, payload.get("revealed") or [])
        if isinstance(session, Session)
        else None
    )
    # 计数式分配（huo-shenzhouyu-mobile 票 05；首个载体 = 神周瑜【业炎】）：
    # 询问模型已带 ``seats`` / ``max_total`` / ``per_seat_max``（公开事实），这里只补
    # **展示事实**（座位的人话标签）。与 ``option_seats`` 同姿态：派生、不进记录流；
    # 取不到引擎（409 里的裸 ``Query``）⇒ ``None``，界面 fail-closed 画"分配不可用"。
    payload["distribution"] = (
        _distribution_payload(session.engine, query)
        if isinstance(session, Session)
        else None
    )
    payload["option_seats"] = option_seats(query)
    # M5-bugfix（雌雄双股剑）：一次性选项步的**来源**展示事实（`{"seat", "name"}`）。键恒在
    # （读取方契约）；只对装备技能的一次性选项有值，其余为 None（界面不画来源文案）。
    # 与 `context` 同姿态：派生数据不进记录流 / 金录像。
    payload["option_source"] = (
        option_source(session.engine, query) if isinstance(session, Session) else None
    )
    # M5-08a（D10 / §5.1.4）：【火攻】的两步选牌。读取方 = 亮牌模板 / 牌桌点手牌：
    #   - 亮牌步：牌桌直选（票 09 / spec §1 #12）——槽位全是应答者**自己的手牌**，
    #     牌面本来就在 `view.self_hand` 里，故**不**授予 ``revealed``（见 :func:`_own_hand_face`）；
    #     授予一旦为空，下面的 ``dialog`` 派生自然给 ``null``，界面走既有的 own-hand-pick。
    #   - 弃牌步：``reveal`` = 已经公开的那一张（使用者据此在中央舞台看到亮牌）。
    # 两步的牌面都只在本座位载荷里；别人的载荷由既有的 ``_mask_watched_faces`` 抹掉。
    fire_attack = _fire_attack_step(session.engine, query) if isinstance(session, Session) else None
    payload["reveal"] = None
    if (
        fire_attack is not None
        and not foreign
        and fire_attack["step"] == "reveal"
        and not _own_hand_face(query)
    ):
        payload["revealed"] = [
            slot.card.model_dump(mode="json")
            for slot in query.slots
            if getattr(slot, "card", None) is not None
        ]

    # U2-08（D10）：花色是**会被复用的枚举模板**，中文名 / 符号 / 红黑由服务端派生一次；
    # 选项闭集里只要不全是花色就是 ``None``（界面据此决定画选择型弹窗还是小选项组）。
    # 与 ``option_seats`` 分开两个键：一个回答"这是谁"，一个回答"这项怎么显示"。
    payload["option_labels"] = suit_labels(getattr(query, "options", ()) or ())
    # U2-11（D4 / D10）：【五谷丰登】结算的服务端派生状态（亮牌 + taken_by + 目标条 + 当前
    # 目标）。只读结算栈与记录流，**不进**记录流 / 金录像。这是**公开处理区**的事实，故不按
    # 查看者收口：AI 目标拿牌时，人类屏幕上的亮牌弹窗也要显示同一份状态。取不到引擎
    # （409 里附带的裸 ``Query``）⇒ ``None``（键恒在，前端 fail-closed 不开窗）。
    # 票 18 起与视图级 ``view.harvest`` 走**同一个口**（同一份派生 + 同一份扫描缓存）。
    payload["harvest"] = (
        session_harvest_state(session) if isinstance(session, Session) else None
    )
    # U2-12（D3 / D10）：**观看牌面**的选牌步 = 亮牌弹窗。判据读**形状**而不是技能 id：
    # ``SELECT_CARDS`` 且这一问带着**授予的牌面**（``revealed`` 非空，票 15 的私密观看通道）。
    # 当前唯一生产者是【遗计】的牌堆顶两张；将来同形状的观看技能自动套同一模板。
    #
    # 票 93：**两行观看手牌**（上行对方手牌 / 下行自己手牌、四色各一张）是同一通道上的
    # 另一种面。标记按**原始询问**算（见 :func:`_two_row_watch_face`），先于 ``revealed``
    # 的抹除：形状是公开事实，非应答者也要按两行画位置。
    if _two_row_watch_face(query):
        payload["dialog"] = "watchTwoRows"
        # 不另下发 `rows`：`slots` 已经是唯一真源（`ref.seat` 分两行即可），再序列化一份
        # 同一组牌面会让"哪一份是真源"变含混（与 `_arrange_spec` 不重发 `revealed` 同一条）。
    else:
        # 其余情况**只在查看者就是挂起者**时给（上面 :func:`_mask_watched_faces` 已把别人的
        # ``revealed`` 抹空，故这里读的是抹后的载荷）：它不是牌面数据，也不必发给他人的
        # 屏幕——别人的那一份连"这一步是私密亮牌"都不需要知道。取不到查看者（409 裸
        # ``Query`` 且没声明）同样为 ``None``（fail-closed）。键恒在；**不进记录流 / 金录像**
        # （纯派生展示字段）。
        payload["dialog"] = (
            "reveal"
            if str(query.kind) == "SELECT_CARDS" and payload.get("revealed")
            else None
        )
    # A1：洛神连续判定的显示层派生（`{chain_key, card, final}`）。只从记录流 / 引擎已有
    # 事实派生，**不进记录流 / 06 / 金录像**；查看者不是挂起者时为 None（fail-closed）。
    # 字段键恒在（读取方契约），无循环时为 None。
    payload["judgment_reveal"] = None
    # 这一步是不是"提供一张 B"（票 14）：非空 = B 的牌名 id。字段在记录流里被 ``exclude``，
    # 故**不进** Golden Replay 的字节；界面靠它把这一类选择面**就地**铺到本人的可见区域上。
    payload["provide_type"] = getattr(query, "provide_type", None)
    # 转化候选的**来源手牌**索引（【龙胆】：点【闪】要能命中"当【杀】"的那条候选）。
    # 拿不到引擎（409 里附带的裸 ``Query``）时仍下发来源 → 虚拟牌的别名，只是 ``skill_ids`` 为空。
    payload["virtual_index"] = _virtual_index(
        query,
        session.engine.state if isinstance(session, Session) else None,
        owner=int(query.actor),
    )
    # U1-04 展示契约：询问里的每张牌（候选 / 候选索引 / 选择面 / 授予的牌面）+ 内嵌视角
    # + 提示条（文本 / 超时默认动作）。裸 ``Query``（409）拿不到引擎 ⇒ 来源牌留空，不猜。
    # 来源牌查找表只在**查看者就是询问者**时给：409 的裸 Query 从询问自己已出现的牌里找
    # （拿不到引擎），Session 走引擎牌表；查看者不是询问者时 fail-closed，别借 `source_cards`
    # 把别人的隐藏手牌带出来。
    same_viewer = viewer is not None and int(query.actor) == int(viewer)
    if not same_viewer:
        lookup = None
    elif isinstance(session, Session):
        lookup = _card_lookup(session.engine.state)
    else:
        lookup = card_lookup_from_query(query)
    if isinstance(session, Session) and same_viewer:
        payload["judgment_reveal"] = judgment_reveal_state(
            session.engine, query, lookup
        )
    # 弃牌步的公开亮牌：只发给使用者本人（他是这一步的应答者）；牌来自帧载荷，不进记录流。
    if (
        fire_attack is not None
        and fire_attack["step"] == "discard"
        and not foreign
        and lookup is not None
    ):
        payload["reveal"] = {
            "seat": int(fire_attack["target"]),
            "card": card_payload(fire_attack["revealed"], lookup=lookup),
        }
    # U1-02：内嵌视角里的座位也要武将名称 / 势力；裸 Query（409）拿不到包，传 None。
    heroes = load_hero_tables(session.pack.pack_id) if isinstance(session, Session) else None
    # 票 07（票 02 §4.2 B4）：**展示武将牌**的询问——武将块（势力 / 名称 / 体力上限）、
    # 每条选项的显示文本 / 技能描述（descriptions.json 原文、不截断）/ 置灰标记，全部
    # 服务端派生、**不按查看者裁剪**（武将牌是公开事实，第二轮 R6）。
    #
    # 只有在**新字段真的在用**时才加键：既有询问载荷（雌雄双股剑 / 遗计"交给谁"等）
    # 因此逐字节不变。裸 Query（409）拿不到会话的包，但武将牌堆的缺省池就是**全部**武将
    # 表（``enabled_hero_ids()`` 的读法），故照样派生得出来——界面不会因 409 而丢名字。
    hero_tables = heroes if heroes is not None else load_hero_tables()
    shown_hero = getattr(query, "hero_card", None)
    if shown_hero is not None:
        payload["hero_card"] = hero_card_display(hero_tables, shown_hero)
    # zhujun 票 03：技能声明了 ``option_descriptions`` 的选项步 ⇒ 每行带**规则解释**（整肃
    # 三选一）。判据是"本次 ``query.options`` 里至少一项在**这张表**里"，故非整肃的选项步
    # （【义起】的类型三选一、【蛊惑】的牌名）载荷逐字节不变。
    described = _option_descriptions_of(query)
    if str(query.kind) == "SELECT_OPTION" and (
        shown_hero is not None
        or getattr(query, "disabled", ())
        or getattr(query, "option_texts", None)
        or bool(described)
    ):
        payload["option_details"] = option_details(
            query, heroes=hero_tables, descriptions=described or None
        )
    # 「选一条发动」那一面：候选的中文名（标记自身效果 / 合成段不在 `view.skills` 里）。
    # 键的缺席保证：单候选面（直提态）与其它询问的载荷一个字节都不变。
    face_names = _activation_face_names(session, query)
    if face_names:
        payload["activation_names"] = face_names
    # 技能外观组件（shan-baozuoci 票 05）：**自见载荷**。数据由技能自己写进状态
    # （化身库 = `Player.avatar_cards`），组件只负责显示；判据读**声明**
    # （`query.skill_id` → `SkillDef.appearance`），不按技能 id / 选项值猜。
    #
    # 化身牌只有自己可见（用户 2026-11-13）⇒ 与观看牌面同一条纪律：只有**挂起者就是
    # 查看者**时才构造 / 下发。别人收到的是抹过的载荷——连 `option_details` /
    # `option_texts` 一起抹（那些文本是"武将名·技能名"，逐条点名了别人的化身牌）。
    appearance_kind = _appearance_kind_of_query(query)
    # 挂载荷只给**单选面**（jie-shan-batch 票 04：`SELECT_OPTIONS` 也命中
    # `_appearance_kind_of_query` —— 那是为了**抹载荷**那一半；多选面（界左慈【化身】②
    # 选项 2 的「移去哪些化身牌」）没有技能行可点，多塞一份 `appearance` 只会误导）。
    if (
        appearance_kind is not None
        and isinstance(query, SelectOptionQuery)
        and not foreign
        and isinstance(session, Session)
    ):
        entry = _appearance_payload(
            session.engine.state,
            int(query.actor),
            appearance_kind,
            selectable=tuple(
                action.choice
                for action in query.legal_actions
                if getattr(action, "kind", None) == "SelectOption"
            ),
        )
        if entry is not None:
            payload["appearance"] = entry
    # U1-07：转化清单的产物索引（全部产物牌面）。清单本身只说"选哪些来源牌"，
    # 界面要写「将以【X】使用」只能读这份派生；不是查看者的询问 ⇒ 空列表（fail-closed）。
    payload["transform_products"] = (
        _transform_products(
            query,
            lookup=lookup,
            state=session.engine.state if isinstance(session, Session) else None,
            owner=int(query.actor),
        )
        if same_viewer
        else []
    )
    decorate_pending(
        payload,
        query,
        lookup=lookup,
        heroes=heroes,
        virtual_cards=(
            _active_virtual_cards(session.engine) if isinstance(session, Session) else ()
        ),
        # UI1/UI2：内嵌视角里的处理区同样不给未验明的扣置牌牌面。
        concealed=(
            concealed_guohuo_cards(session.engine) if isinstance(session, Session) else None
        ),
        # 票 26：内嵌视角的座位卡也要读数（同一份现算；裸 Query 没有引擎 ⇒ 缺省 0）。
        distance_bonuses=(
            _seat_distance_bonuses(session.engine.state)
            if isinstance(session, Session)
            else None
        ),
        # M7 票 23：嵌在询问里的座位卡同样要画友 / 敌与模板名（裸 Query 没有 header ⇒ None）。
        pve=_session_pve(session) if isinstance(session, Session) else None,
    )
    if isinstance(session, Session) and same_viewer:
        # 只给**自己的**询问载荷补标签；foreign（409 里附带的别人的现状）连标签也不带。
        _decorate_pending_card_tags(payload, session.engine.state, viewer)
    if foreign and appearance_kind is not None:
        # 自见询问：查看者不是挂起者 ⇒ **内容整份不发**（见 :func:`_mask_private_ask`）。
        # 放在最后是因为 `prompt_display` 由 `decorate_pending` 补进来。
        _mask_private_ask(payload)
    return payload


def query_actor_map(records: Iterable[object]) -> dict[int, int]:
    """记录流里的 ``query.seq → query.actor``（应答者的唯一真源）。

    ``ActionRecord`` 自己**不带座位**：一次应答是谁做的，看它的 ``answers_seq`` 指向的
    那次 ``query``（记录流里已下发的公开事实）。``serve.GameRegistry.view`` 拿这张表判断
    一条 action 是不是查看者自己的；``skill_events_after`` 用同一判据给派生事件找座位。

    ``records`` 可以是引擎记录模型，也可以是已序列化的 JSON（录像 / 合成夹具）。这里只读
    ``seq`` / ``query.actor`` 两个字段，**不**把整条询问（含候选 / 视角）序列化一遍——
    ``GameRegistry.view`` 每次取增量都会调它，整条序列化会把一次刷新放大成几十毫秒。
    """
    actors: dict[int, int] = {}
    for record in records:
        if isinstance(record, Mapping):
            if record.get("kind") != "query":
                continue
            query = record.get("query")
            seq = record.get("seq")
            actor = query.get("actor") if isinstance(query, Mapping) else None
        else:
            if getattr(record, "kind", None) != "query":
                continue
            query = getattr(record, "query", None)
            seq = getattr(record, "seq", None)
            actor = getattr(query, "actor", None)
        if isinstance(seq, int) and isinstance(actor, int):
            actors[seq] = actor
    return actors


def _record_payload(record: object) -> dict[str, Any]:
    """一条记录 → JSON-ready dict（票 01：**直接** ``model_dump``，不做 JSON 文本往返）。

    旧实现在这里 ``json.loads(record_json(record))``：``record_json`` 自己就是
    ``model_dump + json.dumps``，于是每条记录白白多出一次序列化 + 一次解析——``view()``
    每次下发都会走这条路径（一局 6612 条记录实测 128 ms）。形状与 ``record_json`` 逐键
    相同（``mode="json"`` 已经把枚举 / 元组都翻成 JSON 值），故下标方一个字不用改。

    非 pydantic 记录（旧夹具 / 第三方对象）保留文本往返兜底：它们没有 ``model_dump``。
    """
    dump = getattr(record, "model_dump", None)
    if callable(dump):
        payload = dump(mode="json")
        if isinstance(payload, dict):
            return payload
    return json.loads(record_json(record))


def _decorate_hero_zone_refs(record: dict[str, Any]) -> None:
    """给 ``card_move`` 的 HERO 一侧区域引用盖一记**显示事实**（星甘宁票 02）。

    ``"hand_equivalent": true`` = 这个区里是"可以当手牌使用 / 打出"的牌（前端据此画进
    额外手牌区）。判据只有一处 :func:`sgs.skills.is_public_hero_zone`（静态声明事实），
    与 :func:`seat_hero_zones` 的那一行同一个谓词、同一份结论——不是第二份判据。

    为什么要随**记录**下发：回放期 live view 是按记录逐条长出来的，空区不进快照
    （投影只给有牌的区）⇒ 首张牌放上来那一条记录是这一批里唯一的"这个区存在"的事实。
    快照侧同一个键由 :func:`seat_hero_zones` 给出；两条通道必须同源，否则这一批里
    额外手牌区看不见它、要等下一份快照才出现。

    只改**网页下发的那份** ``raw``（引擎记录流与金录像零字节变化）；非 HERO 的区、
    未登记的技能、界陆逊【谦逊】（数据里写着 ``public`` 但没有声明手牌等价）一律不加键。
    """
    for side in ("from_zone", "to_zone"):
        ref = record.get(side)
        if not isinstance(ref, dict) or ref.get("zone") != "hero":
            continue
        skill_id = hero_zone_skill_id(ref.get("skill_instance"))
        if skill_id is not None and is_public_hero_zone(skill_id):
            ref["hand_equivalent"] = True


def _record_last_seq(records: Iterable[object]) -> int | None:
    """记录流里最大的 ``seq``（``header`` 没有 ``seq``，不参与）。

    派生通道的"与记录对齐"上界。只读属性，**不**做 ``model_dump`` / JSON 往返——记录是
    pydantic 对象或已序列化的 dict，``getattr`` / ``.get`` 就够（票 01）。
    """
    last_seq: int | None = None
    for record in records:
        if isinstance(record, Mapping):
            seq = record.get("seq")
        else:
            seq = getattr(record, "seq", None)
        if isinstance(seq, int) and (last_seq is None or seq > last_seq):
            last_seq = seq
    return last_seq


def _action_field(action: object, name: str) -> Any:
    """记录 / 动作里的一个字段（记录模型 / 已序列化 JSON 同一份读法）；没有就是 ``None``。"""
    if isinstance(action, Mapping):
        return action.get(name)
    return getattr(action, name, None)


def visible_record(
    record: object,
    *,
    viewer: int | None = None,
    query_actors: Mapping[int, int] | None = None,
    state: Any = None,
    concealed: Mapping[int, str] | None = None,
    exchange_faces: Mapping[int, bool] | None = None,
) -> dict[str, Any] | None:
    """把一条记录转成**查看者可下发**的 JSON；``None`` = 这一条不下发。

    ``viewer`` = 人类座位（``serve.GameRegistry.view`` 传 ``session.human_seat``）；
    ``None`` = 没有查看者 / 全知——**不裁剪**（内部调用与测试需要原始记录）。

    ``query_actors`` = :func:`query_actor_map` 的结果（``query.seq → actor``）。有它才判得出
    一条 ``action`` 是不是查看者自己的：**只有自己的应答展开** ``card`` / ``choices`` /
    ``picks`` / ``targets`` / ``skill_id`` 等细节；别人的仍裁成 ``{kind, answers_seq}``。
    没有映射（或映射里查不到）时 fail-closed：按别人的应答裁剪。``state`` 只在展开自己的
    ``ActivateSkill`` 时用来补 :func:`_skill_display_name` 的中文名 ``skill_name``。

    ``card_move`` 的牌面按 spec §6 A3 的**区域可见性**脱敏（M5-09c）：公开区
    （弃牌堆 / 处理区 / 装备区 / 判定区）照常下发牌面；隐藏区（牌堆 / 手牌）之间的移动，
    除查看者自己的手牌 / 自己经手的移动外，``cards`` 抹成空列表并补 ``card_count``，
    让界面仍能说"移动了几张"。判据与事件流（``sgs_web.narrative``）共用
    :func:`sgs_web.visibility.visible_card_ids`——一处规则，两个下发口。

    **交换（ai-view 票 12）**：``(HAND → PROCESSING, LOSE)`` 与
    ``(PROCESSING → HAND, PUT)`` 两条腿由 :func:`visible_card_ids` 的交换规则回答——
    ``state`` 提供**持久公开事实**（``PUBLIC_FACE`` 标签），``exchange_faces``
    （:func:`processing_entry_faces`，由 ``serve.view`` 按本次窗口需要算一次）提供"每张牌进处理区
    那一刻是否公开"，用来裁回手腿（非公开的牌对第三方只给张数）。

    M5 retro 补齐另两条 A3 面（同住 :mod:`sgs_web.visibility`）：

    - ``deck_shuffle`` 的 ``cards`` 是**整副洗后牌序**：人类查看者只收 ``card_count``，
      牌序与牌面一个都不下发（全知通道照旧）；
    - ``identity_deal`` 是**开局暗发**：只有本人与主公的身份可见，其余置 ``null``；
      "已亮明 / 阵亡"由公开的 ``identity_reveal`` 承载，故不需要回读引擎状态。

    **只过滤这一份下发**：引擎记录流保持全信息（回放 / 裁判需要），本函数不写任何状态、
    不改 schema、不碰金录像。``show``（票 02 前是 ``card_reveal``）是公开事实，额外补展示字段。
    """
    kind = getattr(record, "kind", None)
    if kind == "query":
        return {"kind": "query", "seq": record.seq, "query": _query_summary(record.query)}
    # 票 01：直接取模型的 JSON 形态（不再走 `json.dumps + json.loads` 的文本往返）。
    raw = _record_payload(record)
    if kind == "delta":
        delta_type = raw.get("delta_type")
        if delta_type == "card_move":
            # 星甘宁票 02：武将牌上的牌区的**显示事实**随记录下发。回放期 live view 是按记录
            # 逐条长出来的（`session.js:applyLiveDelta`），空区不进快照 ⇒ 首张牌放上来那一条
            # 必须自带"这个区是手牌等价的"，否则这一批里额外手牌区看不见它（要等 commit）。
            # 判据只有一处 `is_public_hero_zone`；`PlacementDecl.visibility` 仍不读。
            _decorate_hero_zone_refs(raw)
        if delta_type == "card_reveal":
            # M5-08a：亮牌是公开事实，中央舞台按**同一份卡面契约**画它（牌名 / 属性 / 描述）。
            # 只补展示字段，不移动、不写任何「已知」状态。旧录像（票 02 前）走这一支。
            card = raw.get("card")
            if isinstance(card, dict):
                raw["card"] = card_payload(CardRef.model_validate(card))
        elif delta_type == "show":
            # 票 02：展示统一成一条（火攻 1 张手牌 / 润微牌堆顶 N 张）。两档都按同一份卡面
            # 契约下发并带标签（展开牌堆里的牌也可能挂着标签）；没有 state 时不猜、不造空键。
            cards = raw.get("cards")
            if isinstance(cards, list):
                lookup = _card_lookup(state) if state is not None else None
                upgraded = []
                for card in cards:
                    if not isinstance(card, dict):
                        upgraded.append(card)
                        continue
                    payload = card_payload(CardRef.model_validate(card), lookup=lookup)
                    if state is not None:
                        _decorate_card_tags(payload, state, viewer)
                    upgraded.append(payload)
                raw["cards"] = upgraded
        elif delta_type == "deck_reveal":
            # bingshi-jie-lu-yusheng 票 02：牌堆顶的公开展示是公开事实（不移动、不动牌序）。
            # 每张牌按同一份卡面契约下发；牌上**有标签**时一并带上（标签本身可能挂在
            # 牌堆里的牌上）。没有 state（裸询问 / 单测）时不猜、不造空键。
            cards = raw.get("cards")
            if isinstance(cards, list):
                lookup = _card_lookup(state) if state is not None else None
                upgraded: list[Any] = []
                for card in cards:
                    if not isinstance(card, dict):
                        upgraded.append(card)
                        continue
                    payload = card_payload(CardRef.model_validate(card), lookup=lookup)
                    if state is not None:
                        _decorate_card_tags(payload, state, viewer)
                    upgraded.append(payload)
                raw["cards"] = upgraded
        elif delta_type == "pindian":
            # 拼点揭晓是公开事实（huo-taishici-xunyu 票 03 / 04）：两张牌按**正常卡面**
            # 下发——补展示字段（牌名 / 属性 / 转化来源 / 描述），牌上**有标签**时一并带上。
            # 拼点弹窗因此与手牌 / 舞台 / 亮牌共用同一个 `cardFaceNode`，不另起一套牌面。
            cards = raw.get("cards")
            if isinstance(cards, list):
                lookup = _card_lookup(state) if state is not None else None
                upgraded: list[Any] = []
                for card in cards:
                    if not isinstance(card, dict):
                        upgraded.append(card)
                        continue
                    payload = card_payload(CardRef.model_validate(card), lookup=lookup)
                    # 标签要读引擎状态；没有 state（裸询问 / 单测）时不猜、不造空键。
                    if state is not None:
                        _decorate_card_tags(payload, state, viewer)
                    upgraded.append(payload)
                raw["cards"] = upgraded
        elif delta_type == "card_move" and raw.get("cards"):
            hidden_seats = _concealed_hidden(raw, viewer, concealed)
            if hidden_seats is not None:
                # UI1/UI2：这张牌是**未验明**的【蛊惑】扣置牌 ⇒ **源牌牌面不下发**。
                # 画**声明的牌名**（无花色点数 + `concealed` 标记）——声明本身是公开事实，
                # 舞台与事件流因此照旧是"于吉把牌当【无中生有】扣置"这条故事线；解不出
                # 声明的牌型（旧形态记录）时退回"只给张数"。
                total = len(raw["cards"])
                lookup = _card_lookup(state) if state is not None else None
                shown = [
                    hidden_guohuo_payload(
                        int(card["card_id"]), concealed[int(card["card_id"])], lookup=lookup
                    )
                    if concealed.get(int(card["card_id"]))
                    else None
                    for card in raw["cards"]
                    if isinstance(card, dict) and "card_id" in card
                ]
                raw["cards"] = [entry for entry in shown if entry is not None]
                # 票 12：声明的牌面照旧带上 `card_count`（既有下发形状 / 字节不变）；
                # 前端 `liveMoveCount` 对"全部是声明牌"的这一档只数 `cards`，不与
                # `card_count` 相加（同一批牌不数两倍）。
                raw["card_count"] = total
            else:
                # 票 12：交换的两条腿可以**逐牌**回答（一手牌里可能混着明置的与普通的），
                # 故这里先取"这一条里哪些牌脸可见"，再决定下发形态：
                # - 一张都不可见 ⇒ ``cards=[]`` + ``card_count``（隐藏区 / 普通手牌）；
                # - 全部可见 ⇒ 整份卡面（公开区 / 自己的 / 明置的）；
                # - 部分可见 ⇒ **可见的照发 + ``card_count`` = 被扣置的张数**。前端
                #   ``liveMoveCount`` 把两格相加（互斥只在全隐藏档成立），飞行层按
                #   ``cards`` 之后的下标画牌背。
                visible_ids = visible_card_ids(
                    raw, viewer, state=state, exchange_faces=exchange_faces
                )
                total = len(raw["cards"])
                if not visible_ids:
                    # M5-09c：隐藏区的牌面不下发，只给张数——界面 / 事件流仍能说
                    # "移动了几张"。票 12 的扣置 / 交换也落这一档。
                    raw["card_count"] = total
                    raw["cards"] = []
                else:
                    # 公开区的移动牌也要**完整的卡面契约**（display_name / attribute /
                    # kind / source_cards / description）。舞台是拿 card_move 建舞台项的：
                    # 只给裸 CardRef 时它只能读数据名（"火杀""雷杀"两个字、没有属性 ⇒
                    # 画成黑色），同一张牌在手牌里是蓝的、在台上是黑的（用户实机报障
                    # 2026-10-31）。
                    lookup = _card_lookup(state) if state is not None else None
                    shown = set(visible_ids)
                    upgraded = [
                        card_payload(CardRef.model_validate(card), lookup=lookup)
                        if isinstance(card, dict)
                        else card
                        for card in raw["cards"]
                        if isinstance(card, dict) and int(card.get("card_id", 0)) in shown
                    ]
                    raw["cards"] = upgraded
                    if len(upgraded) < total:
                        raw["card_count"] = total - len(upgraded)
        elif delta_type == "deck_shuffle" and raw.get("cards"):
            # A3：牌堆只给数量。整副洗后牌序是引擎 / 回放的全知事实，不是人类载荷。
            if not deck_cards_visible(viewer):
                raw["card_count"] = len(raw["cards"])
                raw["cards"] = []
        elif delta_type == "identity_deal":
            # A3：开局暗发。本人 / 主公可见，其余置空；亮明 / 阵亡走 identity_reveal。
            if not identity_visible(raw, viewer):
                raw["identity"] = None
        elif delta_type in ("tag_add", "tag_remove"):
            # spec §投影与记录流：标签的可见性由**标签类型**的登记表回答。记录流这条通道
            # 不传 ``face_visible``，故 FACE_VISIBLE 的标签 delta 仍整条裁掉；网页展示
            # 载荷另由 ``_card_tag_payloads`` 按牌面可见补 tags。手牌数两条都不改。
            if not tag_visible(raw.get("tag_type"), viewer):
                return None
    if kind == "timing" and raw.get("cards"):
        # 时机记录带的牌面也是**公开事实**（这次使用 / 判定亮出的那张牌）。补同一份展示
        # 契约（display_name / attribute / kind / source_cards / description）——不补的话
        # 舞台只能读记录里的数据名（"火杀""雷杀"两个字、没有属性 ⇒ 画成黑色），
        # 而卡面契约要求"单字【杀】+ 属性色"（用户实机报障 2026-10-31）。
        lookup = _card_lookup(state) if state is not None else None
        raw["cards"] = [
            card_payload(CardRef.model_validate(card), lookup=lookup)
            if isinstance(card, dict)
            else card
            for card in raw["cards"]
        ]
    if kind == "action":
        # 公开事实：谁应答了、被接受与否；**具体选了什么**只对人类座位自己的应答展开
        # （spec D13）。``ActionRecord`` 不带座位 ⇒ 座位取 ``answers_seq`` 指向的询问 actor；
        # 查不到 / 不是查看者 ⇒ fail-closed，保持 `{kind, answers_seq}`。
        action = raw.get("action")
        if isinstance(action, dict):
            actor = (query_actors or {}).get(action.get("answers_seq"))
            own = (
                viewer is not None
                and actor is not None
                and int(actor) == int(viewer)
            )
            if viewer is not None and not own:
                raw["action"] = {
                    "kind": action.get("kind"),
                    "answers_seq": action.get("answers_seq"),
                }
            elif own and state is not None and action.get("kind") == "ActivateSkill":
                # 技能名与技能飘字同源（接入层展示表）；查不到就不加键，前端退回
                # `view.skills` 再退回 skill_id（fail-visible，不猜名字）。
                name = _skill_display_name(state, str(action.get("skill_id") or ""))
                if name:
                    action["skill_name"] = name
    return raw


def serialize_record(
    record: object,
    *,
    viewer: int | None = None,
    query_actors: Mapping[int, int] | None = None,
    state: Any = None,
    concealed: Mapping[int, str] | None = None,
    exchange_faces: Mapping[int, bool] | None = None,
) -> dict[str, Any] | None:
    """``visible_record`` 的别名，名字更贴近"序列化"的调用点。"""
    return visible_record(
        record,
        viewer=viewer,
        query_actors=query_actors,
        state=state,
        concealed=concealed,
        exchange_faces=exchange_faces,
    )


_REALM_FLAVOURED_SKILLS: Final[frozenset[str]] = frozenset(
    {
        # mo-caozhi 票 01 / §4.4：「幽思境」是**角色状态**，素材把这三条技能的台词按状态分成
        # `voice/<技能>/`（入境前）与 `voice/<技能>/境内/` 两层。故在**事件下发**时按座位
        # 当时的状态补变体目录——引擎的 `announce_skill` 只给"谁跑了哪条技能"，
        # 状态→分组的映射住这一张表（与 `_VOICE_ONLY_SKILL_NAMES` 同一姿态）。
        "hero.mo_caozhi.weiqing",
        "hero.mo_caozhi.shiwei",
        "hero.mo_caozhi.shuli",
    }
)
"""台词按「幽思境」分组的技能（`voice/<技能>/境内/`）。"""


def _realm_variant_of(state: Any, seat: Any) -> str | None:
    """这个座位**此刻**在不在「幽思境」里（在 ⇒ 台词走 ``境内`` 分组；否则 ``None``）。

    判据读**引擎魔境槽**（:attr:`Player.realm_id`，mo-realm 票 02）：魔境是引擎级状态，
    `in_realm` 布尔已删。
    """
    players = getattr(state, "players", ()) if state is not None else ()
    if not players or seat is None:
        return None
    try:
        return "境内" if state.player(int(seat)).realm_id == MO_YOUSIJING else None
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def skill_events_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    activations: Iterable[Any] | None = None,
    query_actors: Mapping[int, int] | None = None,
    queue_face_queries: Iterable[int] = (),
    target_hints: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    """从**未裁剪**的记录流派生技能发动事件（spec D8.2）：``seq > after`` 的那几条。

    判据是"**这一次技能真的发动了**"这条公共事实，两个来源合成**同一条**通道：

    1. **记录流**：已接受（``accepted === true``）且动作**点名了技能**的记录
       （动作里有非空 ``skill_id``）。今天有两种载体——``ActivateSkill``（主动 / 触发 /
       阶段体 / 提供者，载荷被 ``records`` 的 action 裁剪藏掉了，这里补回来）与
       ``SubstituteJudgeCard``（改判的【鬼才】/【鬼道】）。判据**不按动作种类打表**：
       将来的动作只要点名技能就自动进来。使用牌 / 打出牌 / 选牌不点名技能 ⇒ 一条都不产。
    2. **引擎的发动缓冲** ``Engine.skill_activations``（lei 票 06）：**记录面没有技能归属**
       的两类技能由引擎在"真的跑了"的那一刻记账——**锁定技**（派发环直接跑 handler，
       没有"是否发动"询问）与**转化技**（确认被解析成普通 ``UseCard`` / ``PlayCard``）。
       这条同样是"谁真的跑了"，不是按技能名打表；修饰器-only 技能从不经过派发环，故不会
       被记到（它们没有独立的"发动瞬间"）。
    修饰器（``ModifierPoint``）那类纯规则 / 数值修饰因此**天然**不产事件。

    ``queue_face_queries``（用户 2026-12-13）= **多候选面（排队面）** 的询问 ``seq``。
    这种面上点中的技能还能在自己的流程里问"是否发动"并取消 ⇒ 记录流那条已接受的
    ``ActivateSkill`` 是**点选**，不是"发动"：整条跳过，改由引擎在效果真的开跑时补记的
    那一条（``activations``）出事件。取消掉的那次因此一条都不出（"确认发动、真的成交了
    才出行"）。

    ``target_hints``（2026-12-15 手感批；用户口径「**指定了座位的技能就有线**」）= 引擎的
    ``Engine.skill_target_hints`` 只增缓冲：一次发动**在流水线里**点选的座位（``PickSeats``
    步骤的答案）。记录流那条事件的 ``targets`` 只读 ``ActivateSkill.choices`` —— 只有
    **一次交齐**（预发动清单 / 复合提交）才带座位，逐步问出来的座位在那儿根本没有（别人的
    ``SelectOption`` 应答还被裁掉了具体选项，见 ``visible_record`` 的 action 裁剪）。
    故这里把那条提示并进**它对应的记录流事件**（同 ``skill_id``、同 ``seat`` 优先、且提示
    序号不早于事件；先到的先配，一条提示只配一次）—— **一条发动仍然只出一条事件**，只是
    ``targets`` 从空变成这次点选的那些座位。缺省空元组 ⇒ 只喂静态 jsonl 录像的读取方
    行为逐字不变（旧录像没有这条缓冲）。

    - ``seat`` = **发动者座位**。记录流里取**应答那次询问的 actor**（``ActionRecord`` 不
      自带座位，但它的 ``answers_seq`` 指向产生它的那次 ``query`` 记录——记录流已下发的
      公开事实）；缓冲里由引擎按下发时就记下的技能持有者给。
    - ``targets`` = 这次发动**指定 / 作用的目标**（``seat:`` 前缀的选项按出现顺序；转化技
      取解析后动作自己的 ``targets``）；没有指定目标的发动（制衡 / 装备技 / 锁定技）是空
      列表——前端只飘名 + 白光，不画线。
    - ``name`` = 接入层展示表的中文名（与 ``build_skills`` / 叙事同源）；查不到时退回
      ``skill_id``，不让前端自建映射。

    ``records`` 可以是引擎记录模型，也可以是已序列化的 JSON（录像 / 合成夹具），两种
    形状走同一份派生。**不使用** ``picks``（那是成本牌），技能与目标都是公开事实，
    不需要按查看者过滤。

    ``activations`` 缺省 ``None``：**只喂静态 jsonl 录像**的读取方（不重跑引擎）因此只少
    这一路表现（锁定技 / 转化技不飘字），记录流那一路照旧——这是缓冲**不进记录流**的必然
    边界。活会话传引擎的只增缓冲（**允许多条同号**：同一次发动里 handler 公告多次 ⇒
    一条一条发，Q10 = 飘多次；"效果开跑"的那条兜底公告由引擎在 handler 自己公告时撤掉，
    所以同一次发动不会两条）。

    ``query_actors`` = 调用方**已经算好**的应答者表（``Session.window().query_actors``）。
    缺省时从传入的 ``records`` 现算（单测 / 静态录像的用法）；``serve.view`` 传全量表，
    因为本批 ``tail`` 里只有 ``seq > after`` 的记录、而应答指向的询问可能更早。
    """
    queue_faces = frozenset(int(seq) for seq in queue_face_queries)
    # 技能目标线的落点：引擎按 (seat, skill_id) 记的流水线选座（只增缓冲）。先按 seq 排好，
    # 配对时用「已用」位图保证一条提示只配一次（同一次发动不会重复出两条事件）。
    hints = sorted(
        (hint for hint in target_hints or () if isinstance(getattr(hint, "seq", None), int)),
        key=lambda hint: int(hint.seq),
    )
    hint_used = [False] * len(hints)

    def _take_hint(event_seat: Any, skill_id: str, seq: int) -> int | None:
        """给一条记录流事件找**它这次发动**的流水线座位提示（同技能、序号不早于它）。

        同座位的优先（共享技 / 同一技能被两个座位各跑一次时靠它分开）；找不到同座位就退回
        最早的**同技能**提示。找不到 ⇒ ``None``（这条发动没在流水线里点过座位）。
        """
        fallback: int | None = None
        for index, hint in enumerate(hints):
            if hint_used[index]:
                continue
            if str(getattr(hint, "skill_id", "")) != skill_id:
                continue
            if int(hint.seq) < seq:
                continue
            if fallback is None:
                fallback = index
            if event_seat is not None and getattr(hint, "seat", None) == event_seat:
                hint_used[index] = True
                return index
        if fallback is not None:
            hint_used[fallback] = True
        return fallback

    if query_actors is None:
        # 应答者映射与 `GameRegistry.view` 共用同一份实现（记录模型 / 已序列化 JSON 都吃）。
        # 先落成 list：`records` 可能是**一次性迭代器**（生成器），映射那一趟会把它耗掉。
        records = list(records)
        query_actors = query_actor_map(records)
    events: list[dict[str, Any]] = []
    for raw in records:
        # 票 01：记录模型直接读属性，**不**做 JSON 文本往返（旧实现在这里
        # `json.loads(record_json(raw))`，四条派生通道因此把整条记录流序列化两遍）。
        if isinstance(raw, Mapping):
            kind = raw.get("kind")
            seq = raw.get("seq")
            accepted = raw.get("accepted")
            action = raw.get("action")
        else:
            kind = getattr(raw, "kind", None)
            seq = getattr(raw, "seq", None)
            accepted = getattr(raw, "accepted", None)
            action = getattr(raw, "action", None)
        if kind == "query":
            continue
        if kind != "action" or not accepted:
            continue
        # 判据 = "这条已接受的动作**点名了技能**"（不按动作种类打表）：`ActivateSkill` 与
        # `SubstituteJudgeCard` 今天都满足；使用牌 / 打出牌 / 选牌没有这个键。
        skill_id = _action_field(action, "skill_id")
        if not str(skill_id or ""):
            continue
        if not isinstance(seq, int) or seq <= after:
            continue
        skill_id = str(skill_id)
        answers_seq = _action_field(action, "answers_seq")
        event_seat = query_actors.get(answers_seq)
        # 流水线里点选的座位（逐步问出来的那种）：先配掉——排队面上被跳过的那条也是
        # **它的这一次**发动，提示不能留给后面同技能的事件。
        hint_index = _take_hint(event_seat, skill_id, seq)
        # 排队面上点中的技能还能取消 ⇒ 点选不是发动（效果真开跑时由缓冲补记）。
        if isinstance(answers_seq, int) and answers_seq in queue_faces:
            continue
        targets: list[int] = []
        for choice in _action_field(action, "choices") or ():
            if not isinstance(choice, str) or not choice.startswith(SEAT_PREFIX):
                continue
            try:
                targets.append(int(choice[len(SEAT_PREFIX) :]))
            except ValueError:
                continue
        if not targets and hint_index is not None:
            # 一次交齐的提交（choices 里有 seat:）与流水线问答两条来源取并集顺序里的前者：
            # choices 有就用它（既有行为），没有才用流水线那条提示。
            targets = [int(target) for target in getattr(hints[hint_index], "targets", ())]
        event: dict[str, Any] = {
            "seq": seq,
            "seat": event_seat,
            "skill_id": skill_id,
            "name": _skill_display_name(state, skill_id) or skill_id,
            "targets": targets,
        }
        hero = _skill_hero_name(state, skill_id)
        if hero is not None:
            event["hero"] = hero
        # 「幽思境」里 ⇒ 这三条技能的台词走 `境内` 分组（记录流那一路没有帧，故在这里按
        # 座位**当时**的状态补；`BadgeScope` 那类展示判据不读它）。
        if skill_id in _REALM_FLAVOURED_SKILLS:
            realm_variant = _realm_variant_of(state, event.get("seat"))
            if realm_variant is not None:
                event["variant"] = realm_variant
        events.append(event)
    # 引擎的发动缓冲（记录面没有技能归属的那两类 + 排队面上点中的那一支）：座位是"跑这条
    # 技能的人"，seq 是引擎写账那一刻的最后一条记录，两条通道因此可以按同一套回放游标合成
    # 一条队列。一次发动里 handler 公告多次（勤政三档）**照样**一条一条发（Q10 = 飘多次）；
    # "效果开跑"的兜底公告由引擎在 handler 自己公告时撤掉，所以这里不再按发动号合并。
    for activation in activations or ():
        seq = getattr(activation, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        skill_id = str(getattr(activation, "skill_id", "") or "")
        if not skill_id:
            continue
        variant = getattr(activation, "variant", None)
        payload: dict[str, Any] = {
            "seq": seq,
            "seat": getattr(activation, "seat", None),
            "skill_id": skill_id,
            "name": _skill_display_name(state, skill_id) or skill_id,
            "targets": [int(target) for target in getattr(activation, "targets", ())],
        }
        # 技能**原主**（借来的技能按原主找语音；装备 / 遗物 / 合成键没有原主 ⇒ 不带这个键）。
        hero = _skill_hero_name(state, skill_id)
        if hero is not None:
            payload["hero"] = hero
        # skills-voice 票 03：台词变体目录（今天的唯一载体 = 【整军】的「成功 / 失败」）。
        # **只在有变体时才带这个键**——记录流那一路（上面）不带它，既有载荷因此逐字节不变；
        # 前端按"键在不在"决定去 `voice/<技能>/<变体>/` 还是 `voice/<技能>/`。
        if variant is not None:
            payload["variant"] = str(variant)
        elif skill_id in _REALM_FLAVOURED_SKILLS:
            realm_variant = _realm_variant_of(state, payload.get("seat"))
            if realm_variant is not None:
                payload["variant"] = realm_variant
        # 「只出声、不出墨字」那一条（mo-caozhi 票 01 / §4.5）：引擎的 `SkillActivation.ink`
        # 缺省 True，故**只在 False 时带这个键**——既有载荷一个字节都不变；前端
        # `effects.js:playSkillEvent` 读 `event.ink === false` 关掉亮字 / 白光 / 目标线，
        # 语音照播（幽思境入境那一句就是这一档）。
        if getattr(activation, "ink", True) is False:
            payload["ink"] = False
        events.append(payload)
    # 两路按记录序号合并（稳定排序：同 seq 保持"记录流在前"的既有次序）。
    events.sort(key=lambda event: event["seq"])
    return events


def damage_events_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    events: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    """从**未裁剪**的记录流派生伤害事实（damage-fx 票 02 / spec §Solution 2）：``seq > after``
    的那几条。

    判据、游标、去重口径**与** :func:`skill_events_after` 完全一致，不另造一套：

    - 事实来源是引擎的只增缓冲 ``Engine.damage_events``（票 01）——``HpChangeDelta`` 只有
      ``seat / before / after / amount``，来源与属性那两样记录面根本没有，而剑光要从
      "来源那张武将牌"飞到"中剑那张武将牌"；
    - ``seq`` 是引擎在伤害数值定稿那一刻取的最后一条记录序号，故与 ``records`` 共用同一个
      ``after`` 游标：``seq > after`` 才下发，轮询因此不会重复下发；
    - ``records`` 只用来定**这批的上界**（"与记录对齐"）：事件只在它的锚点记录已经进了这批
      时才下发，超出上界的留到下一次轮询——那时 ``after`` 仍小于它的 ``seq``，``seq > after``
      照成立，一条都不会丢。**传本批（``seq > after`` 的尾部窗口）就够**（票 01）：
      ``serve.view`` 传 ``Session.window().tail``；尾部非空时上界与整条流逐条相同，尾部为空
      时本批本来就没有可下发的事件；
    - ``state`` 只用来**夹座位**（``target`` / ``source`` 必须落在本局座位里）：越界条目是坏
      数据，宁可不下发也不让前端拿它去量一张不存在的武将牌。

    **不按视角过滤**：伤害是**公开事实**（血条本来就公开），与技能名同一档。``amount`` 是
    服务端算好的**全额**（护甲吸收的部分不减），前端不自己算、不自己减。

    ``events`` 缺省为空：**只喂静态 jsonl 录像**的读取方（不重跑引擎）因此只少这一路表现
    （没有剑光），记录流那一路照旧——这是缓冲**不进记录流**的必然边界，不是错误。
    """
    # 票 01：上界只读属性（`_record_last_seq`），不再把整条记录流做 JSON 文本往返。
    last_seq = _record_last_seq(records)
    seat_count = len(getattr(state, "players", ()) or ())
    out: list[dict[str, Any]] = []
    for event in events or ():
        seq = getattr(event, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        if last_seq is not None and seq > last_seq:
            continue
        target = getattr(event, "target", None)
        amount = getattr(event, "amount", None)
        if target is None or amount is None:
            continue
        source = getattr(event, "source", None)
        source = None if source is None else int(source)
        target = int(target)
        if seat_count and not (
            0 <= target < seat_count and (source is None or 0 <= source < seat_count)
        ):
            continue
        nature = getattr(event, "nature", None)
        out.append(
            {
                "seq": seq,
                "source": source,
                "target": target,
                "amount": int(amount),
                # `DamageNature` 是 str 枚举：读它的 `.value`；缺声明（拼点类帧）保持 `None`，
                # 与"无属性"同义——按什么档播是前端的事，投影层不替它判。
                "nature": None if nature is None else str(getattr(nature, "value", nature)),
            }
        )
    # 同一批里多条伤害事件按记录序号排：前端"逐条播、相邻错开 120ms"（spec §演出口径）。
    out.sort(key=lambda event: event["seq"])
    return out


def damage_prevented_events_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    events: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    """从**未裁剪**的记录流派生**免疫伤害事实**（immune-fx 票 02）：``seq > after`` 的那几条。

    判据、游标、去重口径**与** :func:`damage_events_after` 完全一致，不另造一套：

    - 事实来源是引擎的只增缓冲 ``Engine.damage_prevented_events``（票 01）——被免疫的伤害在
      记录流里**什么都不留**（没有 ``hp_change``、没有 ``damage_events``），只表现为"缺一条
      记录"；"这一下挡下来了"这条正向事实只能从这里读；
    - ``seq`` 是引擎在伤害数值定稿那一刻取的最后一条记录序号，故与 ``records`` 共用同一个
      ``after`` 游标：``seq > after`` 才下发，轮询因此不会重复下发；超出本批上界的留到下一次
      轮询（那时 ``after`` 仍小于它的 ``seq``），一条都不会丢；
    - ``state`` 只用来**夹座位**（``target`` / ``source`` 必须落在本局座位里）：越界条目是坏
      数据，宁可不下发。

    **不按视角过滤**：一次伤害被免疫是**公开事实**（看不见剑光就是没打中），与技能名同一档。
    形状**刻意只有三格** ``{seq, source, target}``：不区分技能、不带伤害值 / 属性——所有免疫
    播同一个画面（用户裁定 Q4 / Q6）；``source`` 可能是 ``None``（无来源伤害），前端**不猜来源**。

    ``events`` 缺省为空：**只喂静态 jsonl 录像**的读取方（不重跑引擎）因此只少这一路表现
    ——这是缓冲**不进记录流**的必然边界，不是错误。
    """
    last_seq = _record_last_seq(records)
    seat_count = len(getattr(state, "players", ()) or ())
    out: list[dict[str, Any]] = []
    for event in events or ():
        seq = getattr(event, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        if last_seq is not None and seq > last_seq:
            continue
        target = getattr(event, "target", None)
        if target is None:
            continue
        source = getattr(event, "source", None)
        source = None if source is None else int(source)
        target = int(target)
        if seat_count and not (
            0 <= target < seat_count and (source is None or 0 <= source < seat_count)
        ):
            continue
        out.append({"seq": seq, "source": source, "target": target})
    # 同一批里多条按记录序号排：前端"逐条播"（与伤害 / 失去体力两条通道同一口径）。
    out.sort(key=lambda item: item["seq"])
    return out


def notices_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    notices: Iterable[Any] = (),
    viewer: int | None = None,
) -> list[dict[str, Any]]:
    """从引擎的**私有**反馈缓冲派生「区域中指定牌不足」提示（mo-caozhi 票 01 / FW02 / F1）。

    与 :func:`damage_events_after` 同一套游标口径（事实来源 = 引擎只增缓冲
    ``Engine.card_notices``，``seq > after`` 才下发、``seq`` 超出本批上界就留到下一次轮询），
    但**多一道按观察视角的过滤**——这是它与其余五条派生通道唯一的实质差别：

    - **服务端过滤，不广播**：只下发 ``seat == viewer`` 的那几条；``viewer is None``（没有
      人类查看者 / 全知内部通道）⇒ **一条都不发**。这条提示是"应得却没得到"的私有反馈，
      旁观者看不到牌不够这件事；
    - ``notice_id`` 是**请求级**唯一号：客户端按它去重（同一批里重复下发 / 轮询重叠都不会
      闪两次），服务端仍按 ``seq`` 游标节流；
    - ``state`` 只用来**夹座位**（``seat`` 必须落在本局座位里）：越界条目是坏数据，宁可不下发。

    形状 ``{seq, notice_id, seat, wanted, taken, zones}``：文案（F1「区域中指定牌不足，
    获取失败」）由前端按这条事实给，引擎与投影都不写 UI 文案。

    ``notices`` 缺省为空：只喂静态 jsonl 录像的读取方（不重跑引擎）因此只少这一路提示——
    这是缓冲**不进记录流**的必然边界，不是错误。
    """
    if viewer is None:
        # 没有查看者 = 没有任何"应得者"要看：私有通道宁可什么都不发，也不退化成广播。
        return []
    viewer_seat = int(viewer)
    last_seq = _record_last_seq(records)
    seat_count = len(getattr(state, "players", ()) or ())
    out: list[dict[str, Any]] = []
    for notice in notices or ():
        seq = getattr(notice, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        if last_seq is not None and seq > last_seq:
            continue
        seat = getattr(notice, "seat", None)
        if seat is None:
            continue
        seat = int(seat)
        if seat_count and not 0 <= seat < seat_count:
            continue
        if seat != viewer_seat:
            continue
        wanted = getattr(notice, "wanted", None)
        taken = getattr(notice, "taken", None)
        if wanted is None or taken is None:
            continue
        out.append(
            {
                "seq": seq,
                "notice_id": int(getattr(notice, "notice_id", 0) or 0),
                "seat": seat,
                "wanted": int(wanted),
                "taken": int(taken),
                "zones": [str(zone) for zone in getattr(notice, "zones", ())],
            }
        )
    out.sort(key=lambda item: (item["seq"], item["notice_id"]))
    return out


def life_loss_events_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    events: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    """从**未裁剪**的记录流派生失去体力事实（vital-fx 票 01 / spec §Solution 1）：``seq > after``
    的那几条。

    判据、游标、去重口径**与** :func:`damage_events_after` 完全一致，只换事实来源与条目形状：

    - 事实来源是引擎的只增缓冲 ``Engine.life_loss_events``——记录面分不出「失去体力」与
      「受到伤害」：两者都落 ``FrameKind.LIFE_DECREASE`` / ``hp_change``，唯一判据是帧私有的
      ``LIFE_DECREASE_DAMAGE_KEY``，而那个键**不进记录流**；护甲全吸收的伤害又连一条
      ``hp_change`` 都没有；
    - ``seq`` 是引擎在体力写入那一刻取的最后一条记录序号，故与 ``records`` 共用同一个
      ``after`` 游标：``seq > after`` 才下发，轮询因此不会重复下发；
    - ``records`` 只用来定**这批的上界**（"与记录对齐"）：事件只在它的锚点记录已经进了这批
      时才下发，超出上界的留到下一次轮询——那时 ``after`` 仍小于它的 ``seq``，``seq > after``
      照成立，一条都不会丢。**传本批（``seq > after`` 的尾部窗口）就够**（票 01）：
      ``serve.view`` 传 ``Session.window().tail``；尾部非空时上界与整条流逐条相同，尾部为空
      时本批本来就没有可下发的事件；
    - ``state`` 只用来**夹座位**（``seat`` 必须落在本局座位里）：越界条目是坏数据，宁可不下发
      也不让前端拿它去量一张不存在的武将牌。

    **不按视角过滤**：体力是**公开事实**（血条本来就公开），与伤害同一档。失去体力**没有
    来源、没有属性**（不走伤害修正链、不能被护甲吸收），故条目只有 ``seq / seat / amount``；
    ``amount`` 是服务端算好的**真实掉血**（``before - after``），前端不自己算。

    ``events`` 缺省为空：**只喂静态 jsonl 录像**的读取方（不重跑引擎）因此只少这一路表现
    （没有墨），记录流那一路照旧——这是缓冲**不进记录流**的必然边界，不是错误。
    """
    # 票 01：上界只读属性（`_record_last_seq`），不再把整条记录流做 JSON 文本往返。
    last_seq = _record_last_seq(records)
    seat_count = len(getattr(state, "players", ()) or ())
    out: list[dict[str, Any]] = []
    for event in events or ():
        seq = getattr(event, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        if last_seq is not None and seq > last_seq:
            continue
        seat = getattr(event, "seat", None)
        amount = getattr(event, "amount", None)
        if seat is None or amount is None:
            continue
        seat = int(seat)
        if seat_count and not 0 <= seat < seat_count:
            continue
        out.append({"seq": seq, "seat": seat, "amount": int(amount)})
    # 同一批里多条失去体力按记录序号排：前端"逐条播、相邻错开 120ms"（spec §演出口径）。
    out.sort(key=lambda event: event["seq"])
    return out


def card_events_after(
    records: Iterable[object],
    *,
    after: int,
    state: Any,
    events: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    """从**未裁剪**的记录流派生卡牌使用 / 打出事实（chain-death-voices 票 03）：``seq > after``
    的那几条。

    判据、游标、去重口径**与** :func:`damage_events_after` 完全一致，只换事实来源：

    - 事实来源是引擎的只增缓冲 ``Engine.card_events``——记录流里一次使用只有
      ``card_move(reason=USE)``，而"这次**当成什么牌**用掉"（转化 / 纯虚拟的产物牌型）与
      "使用者是男是女"这两样事实记录面根本没有，猜不出来；
    - ``seq`` 是引擎在帧压栈之后取的最后一条记录序号，故与 ``records`` 共用同一个
      ``after`` 游标：``seq > after`` 才下发，轮询因此不会重复出声；
    - ``records`` 只用来定**这批的上界**（"与记录对齐"）：事件只在它的锚点记录已经进了这批
      时才下发，超出上界的留到下一次轮询。**传本批（``seq > after`` 的尾部窗口）就够**
      （票 01）：``serve.view`` 传 ``Session.window().tail``；尾部非空时上界与整条流逐条
      相同，尾部为空时本批本来就没有可下发的事件；
    - ``state`` 只用来**夹座位**（``seat`` 必须落在本局座位里）：越界条目是坏数据，宁可不下发
      也不让前端拿它去查一个不存在的座位。

    **不按视角过滤**：使用 / 打出是**公开事实**（牌本来就明置），与伤害同一档。
    ``card_type`` / ``card_name`` 原样透传**产物**（转化 / 纯虚拟是"当成什么牌"）；
    ``gender`` 原样透传使用者性别，``None``（无武将模式）不替前端回落。

    ``events`` 缺省为空：**只喂静态 jsonl 录像**的读取方（不重跑引擎）因此只少这一路表现
    （没有卡牌语音），记录流那一路照旧——这是缓冲**不进记录流**的必然边界，不是错误。
    """
    # 票 01：上界只读属性（`_record_last_seq`），不再把整条记录流做 JSON 文本往返。
    last_seq = _record_last_seq(records)
    seat_count = len(getattr(state, "players", ()) or ())
    out: list[dict[str, Any]] = []
    for event in events or ():
        seq = getattr(event, "seq", None)
        if not isinstance(seq, int) or seq <= after:
            continue
        if last_seq is not None and seq > last_seq:
            continue
        # 专用台词接管的那一条（mo-caozhi 票 01：魔曹植用【愁醴】）⇒ 不播通用卡牌语音。
        # 这条通道**只服务语音**，故整条不下发即可；专属台词由 `skill_events` 那一句
        # （`ink: false`）负责。别的角色用【愁醴】仍走通用表（表里映射到【酒】的声音）。
        if getattr(event, "voice", True) is False:
            continue
        seat = getattr(event, "seat", None)
        if seat is None:
            continue
        seat = int(seat)
        if seat_count and not 0 <= seat < seat_count:
            continue
        card_type = getattr(event, "card_type", None)
        if not card_type:
            continue
        gender = getattr(event, "gender", None)
        payload: dict[str, Any] = {
            "seq": seq,
            "seat": seat,
            "card_type": str(card_type),
            "card_name": str(getattr(event, "card_name", "") or ""),
            # `Gender` 是 str 枚举：读它的 `.value`；无武将模式保持 `None`（前端回落 male）。
            "gender": None if gender is None else str(getattr(gender, "value", gender)),
            "virtual": bool(getattr(event, "virtual", False)),
        }
        # bug-batch 2026q5 票 09 / R9：**纯虚拟牌**的牌面（`CardUseEvent.card`）。记录流
        # 里没有任何一格能带它（帧不记私有 data、纯虚拟牌没有 `card_move`），前端据这一格
        # 在**这条 seq** 上合成舞台项 + 飞行。转化牌不带（`card=None`，走既有产物映射）。
        # 牌面走同一份卡面契约（`display.card_payload`）：`kind` 由 `card_display` 给
        # `"virtual"`；纯虚拟牌没有来源实体牌，`lookup` 不必传。
        card = getattr(event, "card", None)
        if card is not None:
            payload["card"] = card_payload(card)
        out.append(payload)
    # 同一批里多条按记录序号排：前端按回放游标逐条放，不攒播（语音可重叠）。
    out.sort(key=lambda event: event["seq"])
    return out


# ---------------------------------------------------------------------------
# 网页载荷的刷新通道登记表（ui-live-refresh 票 02）
#
# 背景（2026-11-21 用户报障）：网页载荷里有一部分字段是**服务端每帧现算的显示字段**
# （`visible_snapshot` / `build_skills` 在投影之外补的那一批，以及 `sealed_zones` 这类
# `exclude=True` 的公开事实）。它们**不进记录流、没有 delta**，所以：
#
#   - 回放期（`applyLiveDelta` 逐事件派生）拿不到新值；
#   - 空转期（`viewFingerprint`）如果没有登记，也判不出"变了"；
#
# 结果就是"整批播完、`commitView` 换整份权威视图"之前它一直是旧值——一批 = 一整个 AI 回合，
# 用户看到的是"要等到下一次询问才更新"。
#
# 这张表把**每一条载荷键**的刷新通道声明出来（一张表、一个闭集、零散落）：
#
#   - ``delta``：已经由记录流逐事件派生（`applyLiveDelta` / 批首 `adoptSkillLists`）；
#   - ``fact``：**显示事实**——`display_fact_values` 逐步骤采样、随视图下发 `display_facts`，
#     前端按 key 通用写入（本票新增的通道）；
#   - ``static``：局内不随状态变化（座位号 / 武将名 / 势力 / PvE 座位表 / 开局底稿）；
#   - ``own``：自带通道（五谷亮牌 `harvest`、询问 `pending`、传输字段）；
#   - ``commit-only``：明确允许"只在 commit 刷新"，必须写理由（今天为空）。
#
# `tests/test_web.py::test_every_web_payload_key_declares_its_refresh_channel` 拿**真会话
# 的真载荷**逐键核：多一个载荷键而这里没登记 ⇒ 红。新增显示组件的流程因此从"记得补四条
# 手写清单"变成"往这张表加一行"，漏不掉。
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PayloadKey:
    """一条网页载荷键的刷新通道声明（见本节标题的说明）。

    ``channels`` 取值在 :data:`PAYLOAD_CHANNELS` 闭集里；声明了 ``fact`` 的键必须给
    ``build``（签名 ``(session, seat) -> Any``，``seat`` 只对座位级键有意义）。
    """

    level: str
    channels: tuple[str, ...]
    why: str
    build: Callable[..., Any] | None = None
    signature: Callable[[Any], Any] | None = None
    """``change`` 档的**廉价脏签名**（`Session.sample_display(cadence="change")` 比对它）。

    只有 ``cadence="change"`` 的键需要：签名没变 ⇒ 这一拍不调 ``build``（值本来也不会变）。
    签名必须是**纯函数 + 便宜**（今天的两个：`distance_fact_inputs` 的整桌距离输入、
    `_skills_fact_signature` 的"本人技能清单的三态"——派生技能的增减**与失效的增删**都
    不发 delta，故两者都由这一条回答）。缺省 ``None`` = 每次都算。
    """
    cadence: str = "step"
    """采样节奏（只对 ``fact`` 有意义的键）——三档，**包含关系** ``step ⊆ change ⊆ view``：

    - ``step``：**每一步**采一次（`Session.drive` 的 `stop_when` 每 `_step` 一次）——批内就
      更新，成本必须便宜；
    - ``change``：也是每步一次，但采之前先用**廉价脏签名**问一句"输入可能变了吗"，变了才现算
      （bug-batch 票 01 的 `distance_bonus`：整桌距离表 ≈0.3 ms，不能白付 × 批长）；
      脏签名由键自己给（今天只有 :func:`distance_fact_inputs`，`Session.sample_display`
      比对前后两份）；
    - ``view``：只在**每次响应**（`view()` / 驱动收尾）采一次——给"算一次要几百微秒、
      又判断不出输入变没变"的键。批内允许按批粒度刷新。
    """


PAYLOAD_CHANNELS: Final[frozenset[str]] = frozenset(
    {"delta", "fact", "static", "own", "commit-only"}
)
"""刷新通道的闭集（写错一个词 = 门禁红，不是静默失效）。"""


def _sealed_zones_fact(session: Session, seat: int, shared: dict[str, Any]) -> list[str]:
    """被废除（封印）的槽：`Player.sealed_zones` 照搬，**原样**（不重算、不另造名单）。"""
    del shared
    return list(session.engine.state.player(seat).sealed_zones)


def _hero_tags_fact(session: Session, seat: int, shared: dict[str, Any]) -> list[dict[str, Any]]:
    """武将块上的状态标签（与 `visible_snapshot` 的 `seat_hero_tags` 同一个构造器）。

    `badges` 由采样器**整桌算一次**再逐座位传进来（`_badge_tags` 里套着
    `resolve_instances` 与全部登记构造函数，按座位重算一遍是纯浪费）。
    """
    badges = shared.get("badges") or {}
    return seat_hero_tags(session.engine.state, seat, badges=badges.get(seat, ()))


def _hand_limit_fact(session: Session, seat: int, shared: dict[str, Any]) -> int:
    """手牌上限（派生量；`visible_snapshot` 由 `hand_limit` 补下）。"""
    del shared
    state = session.engine.state
    return hand_limit(state, state.player(seat))


def _deck_top_fact(
    session: Session, seat: int, shared: dict[str, Any]
) -> dict[str, Any] | None:
    """牌堆顶的**自见**组件（feng-simayi 票 02；与 `seat_deck_top` 同一个构造器）。

    逐座位采样：只有持有者拿到那份（``viewer = human_seat``），其余座位恒 ``None`` ——
    "牌堆顶的牌对你始终可见"是**只对他**的信息，不是公开面。
    """
    del shared
    return seat_deck_top(session, seat, viewer=session.human_seat)


def _borrowed_hand_fact(
    session: Session, seat: int, shared: dict[str, Any]
) -> list[dict[str, Any]] | None:
    """借来的手牌的自见组件（bingshi-shi-lusu 票 02；与 `seat_borrowed_hand` 同一个构造器）。

    逐座位采样：只有持有者拿到那份（``viewer = human_seat``），其余座位恒 ``None`` ——
    "能如手牌般用谁的手牌"是**只对他**的信息，不是公开面。
    """
    del shared
    return seat_borrowed_hand(session, seat, viewer=session.human_seat)


def _awakened_fact(session: Session, seat: int, shared: dict[str, Any]) -> bool:
    """这张武将牌本局**觉醒过没有**（homebrew-voice-awakened 票 03）。

    判据只走引擎只读口 `sgs.skills.seat_awakened`（任一觉醒技的 `_AWAKENED` 位），
    `visible_snapshot` 与显示事实共用这一份——前端拿它选阵亡台词的 `觉醒前` / `觉醒后`
    变体（`sfx-skill-voice.js`）。**觉醒是明置事实**，进逐座位载荷不泄露任何暗置信息。
    """
    del shared
    return seat_awakened(session.engine.state, seat)


def _charge_fact(
    session: Session, seat: int, shared: dict[str, Any]
) -> dict[str, int] | None:
    """蓄力点：点数 + **派生的上限**（zhugejin-sp-mou 票 00；没有蓄力技 ⇒ ``None``）。

    上限是 ``sum(y)``（``sgs.skills.charge_capability`` 现算），不是存下来的字段；上限为 0
    时给 ``None`` ⇒ 座位卡**不画**那格（用户定义 2：「若没有则不显示」）。
    """
    del shared
    pool = charge_capability(session.engine.state, seat)
    if pool is None or pool.cap <= 0:
        return None
    return {"points": int(pool.points), "cap": int(pool.cap)}


def _distance_bonus_fact(session: Session, seat: int, shared: dict[str, Any]) -> dict[str, int]:
    """坐骑槽的双向距离增减（与 `seat_display` 同一份派生，两侧不互相抵消）。

    值取自采样器**整桌算一次**的那张表（单座位现算要 50 µs 量级）。
    """
    bonuses = shared.get("bonuses") or {}
    bonus = bonuses.get(seat) or DistanceBonus()
    return {"attack": int(bonus.attack), "defense": int(bonus.defense)}


def _appearance_fact(session: Session, seat: int, shared: dict[str, Any]) -> dict[str, Any]:
    """``seat`` 的技能外观组件，**逐技能现算**（键 = `skill_id`，值 = 外观载荷）。

    只收带了组件的技能；前端按这张表**整份替换**外观面，故"技能失去 / 化身库空了"表现为
    这张表里没它了 → 前端把那一条 `appearance` 删掉。构造器就是 `build_skills` 里那一份
    （`_appearance_entry` → `APPEARANCE_BUILDERS`），不是第二份真源。

    **不调 `build_skills`**（ui-live-refresh 修复 1）：它是"每次响应一次"的量级（实测中局
    ≈3.3 ms/次——`_virtual_index`、牌名反查、技能全文都在里面），放进每步采样里直接把一次
    操作拖成 3.9 ms/步、一个 300 步的批变成 1.2 s。这里只走 `resolve_instances`（内容键
    缓存，≈10 µs）筛出**带 `appearance` 声明**的本人实例，再调同一个 `_appearance_entry`。
    """
    state = session.engine.state
    if "appearance_instances" in shared:
        instances, suppressed_ids = shared["appearance_instances"], shared["suppressed_ids"]
    else:
        instances = tuple(
            instance
            for instance in resolve_instances(state, include_suppressed=True)
            if instance.owner == seat
            and getattr(instance.definition, "appearance", None) is not None
            # 标记 / 标签载体不是"学会的技能"（与 `build_skills` 同一条准入）。
            and instance.source.kind
            not in (SkillSourceKind.MARKER, SkillSourceKind.CARD_TAG)
        )
        suppressed_ids = {
            instance.skill_id
            for instance in resolve_instances(state)
            if instance.owner == seat
        }
    out: dict[str, Any] = {}
    for instance in instances:
        appearance = _appearance_entry(
            state,
            seat,
            instance.definition,
            suppressed=instance.skill_id not in suppressed_ids,
        )
        if appearance is not None:
            out[str(instance.skill_id)] = appearance
    return out


SKILL_DYNAMIC_FIELDS: Final[tuple[str, ...]] = (
    "level",
    "awakened",
    "limited_used",
    "state",
)
"""技能条目的**动态字段**名单（skill-detail-ux 票 03）：只由 ``skills.dynamics`` 逐步骤
事实在自己那条记录上写回——``adoptSkillLists``（批首装终态）**不**抄这四格。

与 ``static/session.js`` 的同名常量是**同一份名单的两端**：服务端这边只读位段采它们，
前端那边只拿它拦"批末值提前写进来"。加一格必须两边一起加
（``tests/test_web_static.py::test_the_skill_dynamic_field_list_agrees_with_the_client`` 核）。
"""


def _skill_dynamics_fact(
    session: Session, seat: int, shared: dict[str, Any]
) -> list[dict[str, Any]]:
    """**每步轻采样**的技能动态字段（skill-detail-ux 票 03 / spec §2.5）。

    要解决的是「同一批里变化的那几格要等下一次询问（commit）才刷新」：技能条目的
    ``level`` / ``awakened`` / ``limited_used`` / ``state`` 在 ``view.skills`` 只随
    ``("view","skills")`` 的**三态脏签名**（id + 是否失效）刷新、在 ``players[].skills``
    干脆就是 delta-only（``skill_gain`` / ``skill_lose``），等级 / 觉醒 / 限定已用没有任何
    delta ⇒ 批内那一步只能停在旧值上。

    值 = **所有座位**的条目动态字段，一行一条：

    ``[{"seat": 0, "skill_id": "hero.…", "fields": {"level": 2, "state": "active"}}, …]``

    - ``fields`` 里只有**该条目真有的那几格**（与两处清单同源）：``state`` 恒有；
      ``level`` 只在 ``level_max > 1`` 时；``limited_used`` / ``awakened`` 只在 LIMITED /
      AWAKENING 技能上——与 :func:`_skill_entry` + 两处清单补的那几格逐键同名；
    - ``seat`` / ``skill_id`` 是**配对键**：前端按它写回 ``view.skills[]``（条目带 ``owner``）
      与 ``players[].skills[]``（按座位选那份清单）的**既有条目**，不新增载荷键。

    **成本**（票面红线：不许每步重建 ``build_skills``，≈3.3 ms/次 × 批长）：这里只读缓存
    位段——``resolve_instances``（内容键缓存）解析两次（含 / 不含失效）作差得 ``state``，
    再逐技能调引擎的三个只读口 ``skill_level`` / ``awakening_skill_awakened`` /
    ``limited_skill_used``（后两个只对 LIMITED / AWAKENING 技能调，那两族在池里很少）。
    标记 / 标签载体不是技能（与 ``build_skills`` 同一条准入），不列。

    两处清单里还可能列出 ``Player.lost_skills`` 里的技能（武将面的技能清单一字未动、
    实例已经不在）⇒ ``lost`` 也进这张表（判据与 ``seat_skill_display.state_of`` 同序：
    ``lost`` > ``suppressed`` > ``active``）。
    """
    del seat, shared
    state = session.engine.state
    live: dict[int, set[str]] = {}
    for instance in resolve_instances(state):
        live.setdefault(int(instance.owner), set()).add(str(instance.skill_id))
    listed: dict[int, set[str]] = {}
    for instance in resolve_instances(state, include_suppressed=True):
        # 标记 / 标签载体不是"学会的技能"（与 `build_skills` 同一条准入）。
        if instance.source.kind in (SkillSourceKind.MARKER, SkillSourceKind.CARD_TAG):
            continue
        listed.setdefault(int(instance.owner), set()).add(str(instance.skill_id))
    rows: list[dict[str, Any]] = []
    for player in state.players:
        owner = int(player.seat)
        lost = {str(skill_id) for skill_id in player.lost_skills}
        for skill_id in sorted(listed.get(owner, set()) | lost):
            fields: dict[str, Any] = {
                "state": (
                    "lost"
                    if skill_id in lost
                    else ("active" if skill_id in live.get(owner, set()) else "suppressed")
                )
            }
            definition = CATALOG.get(skill_id)
            if definition is not None:
                if int(getattr(definition, "level_max", 1)) > 1:
                    fields["level"] = skill_level(state, owner, skill_id)
                skill_type = getattr(
                    definition.skill_type, "value", str(definition.skill_type)
                )
                if skill_type == "LIMITED":
                    fields["limited_used"] = limited_skill_used(state, owner, skill_id)
                elif skill_type == "AWAKENING":
                    fields["awakened"] = awakening_skill_awakened(
                        state, owner, skill_id
                    )
            rows.append({"seat": owner, "skill_id": skill_id, "fields": fields})
    return rows


PAYLOAD_KEYS: Mapping[tuple[str, str], PayloadKey] = MappingProxyType(
    {
        # ---- 视图级（`view()` 的响应体）----
        ("view", "session_id"): PayloadKey("view", ("own",), "传输：会话身份"),
        ("view", "seed"): PayloadKey("view", ("own",), "传输：开局种子"),
        ("view", "player_count"): PayloadKey("view", ("own",), "传输：人数"),
        ("view", "human_seat"): PayloadKey("view", ("own",), "传输：本人座位"),
        ("view", "heroes"): PayloadKey("view", ("own",), "传输：逐座位武将 id（开局冻结）"),
        ("view", "deck_profile"): PayloadKey("view", ("own",), "传输：牌堆档位（开局冻结）"),
        ("view", "timeout_seconds"): PayloadKey("view", ("own",), "传输：思考时限"),
        ("view", "pending_since"): PayloadKey("view", ("own",), "传输：询问时刻（倒计时锚点）"),
        ("view", "finished"): PayloadKey("view", ("own",), "传输：终局标记"),
        ("view", "cursor"): PayloadKey("view", ("own",), "传输：记录游标"),
        ("view", "log_seq"): PayloadKey("view", ("own",), "传输：侧车日志游标"),
        ("view", "snapshot"): PayloadKey("view", ("own",), "容器：内容逐键登记在 snapshot 层"),
        ("view", "skills"): PayloadKey(
            "view",
            ("delta", "fact"),
            "技能清单：增删 / 可用性走 skill_gain / skill_lose 批首装终态；**视为拥有**的"
            "派生技能与**失效**（铁骑一类）都没有「清单变了吗」的 delta ⇒ 另走 fact"
            "（脏签名 = 本人技能清单的三态，变了才现算）",
            build=_skills_fact,
            signature=_skills_fact_signature,
            cadence="change",
        ),
        ("view", "pending"): PayloadKey(
            "view", ("own",), "自带通道：`pollIsIdle` 比询问序号，新询问走 commitView"
        ),
        ("view", "harvest"): PayloadKey(
            "view", ("own",), "自带通道：`applyIdleHarvest` → `repaintRevealFromHarvest`"
        ),
        ("view", "records"): PayloadKey("view", ("own",), "传输：本批记录（回放流）"),
        ("view", "live_deltas"): PayloadKey("view", ("own",), "传输：记录流外的标签增删"),
        ("view", "narrative"): PayloadKey("view", ("own",), "传输：叙事增量"),
        ("view", "skill_events"): PayloadKey("view", ("own",), "传输：技能演出事实"),
        ("view", "damage_events"): PayloadKey("view", ("own",), "传输：伤害演出事实"),
        ("view", "card_events"): PayloadKey("view", ("own",), "传输：卡牌语音事实"),
        ("view", "life_loss_events"): PayloadKey("view", ("own",), "传输：失去体力演出事实"),
        ("view", "prevented_events"): PayloadKey("view", ("own",), "传输：免疫伤害演出事实"),
        ("view", "notices"): PayloadKey(
            "view",
            ("own",),
            "**私有**瞬时提示（区域中指定牌不足）：服务端按查看者座位过滤，客户端按 "
            "`notice_id` 去重后立即显示、2 秒渐淡；不与记录回放对齐（没有舞台动作）",
        ),
        ("view", "display_facts"): PayloadKey("view", ("own",), "本票的显示事实通道（自身）"),
        ("view", "display_seq"): PayloadKey("view", ("own",), "本票的显示事实游标（自身）"),
        ("view", "session_log"): PayloadKey("view", ("own",), "传输：侧车日志增量"),
        ("view", "setup"): PayloadKey(
            "view", ("static",), "开局底稿：只在 after < 0 那一份里下发，局内不再变"
        ),
        # ---- 快照级（`snapshot` 内部）----
        ("snapshot", "seat"): PayloadKey("snapshot", ("static",), "本人座位"),
        ("snapshot", "turn_seat"): PayloadKey("snapshot", ("delta",), "`TURN_*` 时机"),
        ("snapshot", "phase"): PayloadKey("snapshot", ("delta",), "`PHASE_*` 时机"),
        ("snapshot", "deck_count"): PayloadKey(
            "snapshot", ("delta",), "`card_move` / `deck_shuffle`"
        ),
        ("snapshot", "self_hand"): PayloadKey("snapshot", ("delta",), "`card_move` 的手牌面"),
        ("snapshot", "discard"): PayloadKey("snapshot", ("delta",), "`card_move` 的弃牌堆"),
        ("snapshot", "processing"): PayloadKey(
            "snapshot", ("delta",), "舞台另由 `applyEffectDelta` 派生（表体不读它）"
        ),
        ("snapshot", "players"): PayloadKey(
            "snapshot", ("own",), "容器：逐座位键登记在 player 层"
        ),
        ("snapshot", "round"): PayloadKey("snapshot", ("delta",), "`turn_change` 的轮次"),
        ("snapshot", "turn_extra"): PayloadKey(
            "snapshot", ("delta",), "`turn_change` 的额外回合"
        ),
        ("snapshot", "relics"): PayloadKey(
            "snapshot",
            ("fact",),
            "遗物栏（开局冻结；显示事实通道统一兜住，不给它留例外）",
            build=lambda session, seat, shared: _relic_display(session.engine.state, seat),
        ),
        # ---- 座位级（`players[*]`）----
        ("player", "seat"): PayloadKey("player", ("static",), "座位号"),
        ("player", "hp"): PayloadKey("player", ("delta",), "`hp_change`"),
        ("player", "hp_max"): PayloadKey("player", ("delta",), "`hp_max_change`"),
        ("player", "armor"): PayloadKey("player", ("delta",), "`armor_change`"),
        ("player", "hand_count"): PayloadKey("player", ("delta",), "`card_move` 的张数"),
        ("player", "alive"): PayloadKey("player", ("delta",), "`DEATH_BEFORE_START`"),
        ("player", "equip"): PayloadKey("player", ("delta",), "`card_move` 的装备区"),
        ("player", "judge"): PayloadKey("player", ("delta",), "`card_move` 的判定区"),
        ("player", "chained"): PayloadKey("player", ("delta",), "`chained_change`"),
        ("player", "flipped"): PayloadKey("player", ("delta",), "`flipped_change`"),
        ("player", "wine_active"): PayloadKey("player", ("delta",), "`wine_change`"),
        ("player", "identity"): PayloadKey(
            "player", ("delta",), "`identity_deal` / `identity_reveal`"
        ),
        ("player", "identity_label"): PayloadKey(
            "player", ("delta",), "与 `identity` 同一条 delta 一起翻"
        ),
        ("player", "markers"): PayloadKey(
            "player",
            ("delta",),
            "`marker_change`（数量 / 增删）；来源与说明文案由下一次快照补齐",
        ),
        ("player", "hero_zones"): PayloadKey("player", ("delta",), "`card_move` 的 hero 一侧"),
        ("player", "skills"): PayloadKey(
            "player",
            ("delta",),
            "技能清单结构（有没有 / 是否失效）：`skill_gain` / `skill_lose` / `skill_suppress`"
            "批首装终态；条目的**动态字段**（level / awakened / limited_used / state）另走"
            "`skills.dynamics` 每步事实（skill-detail-ux 票 03）",
        ),
        ("player", "sealed_zones"): PayloadKey(
            "player",
            ("fact",),
            "被废除（封印）的槽：`abolish_slots` / `restore_slots` 明确不发 delta",
            build=_sealed_zones_fact,
        ),
        ("player", "hero_tags"): PayloadKey(
            "player",
            ("fact",),
            "武将块上的状态标签：派生式（每帧现算、没有清除事件）",
            build=_hero_tags_fact,
        ),
        ("player", "deck_top"): PayloadKey(
            "player",
            ("fact",),
            "牌堆顶的自见组件（feng-simayi 票 02）：派生式（每帧现算、没有清除事件）",
            build=_deck_top_fact,
        ),
        ("player", "borrowed_hand"): PayloadKey(
            "player",
            ("fact",),
            "借来的手牌的自见组件（bingshi-shi-lusu 票 02）：派生式（每帧现算、没有清除事件）",
            build=_borrowed_hand_fact,
        ),
        ("player", "charge"): PayloadKey(
            "player",
            ("fact",),
            "蓄力点：点数 + 派生的上限（没有蓄力技 ⇒ null，组件不画）",
            build=_charge_fact,
            cadence="step",
        ),
        ("player", "hand_limit"): PayloadKey(
            "player",
            ("fact",),
            "手牌上限：体力值 → 替换链 → 加式的派生量",
            build=_hand_limit_fact,
        ),
        ("player", "distance_bonus"): PayloadKey(
            "player",
            ("fact",),
            "坐骑槽的双向距离增减：投影现算，不是 `PlayerPublic` 字段",
            build=_distance_bonus_fact,
            # 整桌现算 ≈0.3 ms：每步都付不值当，先用廉价脏签名（`distance_fact_inputs`）
            # 判"输入可能变了吗"，变了才现算（bug-batch 票 01 / R10）。
            signature=_distance_fact_signature,
            cadence="change",
        ),
        ("player", "awakened"): PayloadKey(
            "player",
            ("fact",),
            "这张武将牌本局觉醒过没有（阵亡台词的觉醒前 / 觉醒后变体据此选）",
            build=_awakened_fact,
            # **每步都采**（不是 `view` 档）：口径是"觉醒那一刻就翻"，因为觉醒与阵亡可能落在
            # **同一批**记录里（AI 连着跑完一个回合才把控制权交回来）——按批采的话事实会挂到
            # 批尾，回放到死亡那一步还是旧值，觉醒后的阵亡就会念成觉醒前。成本只有一次
            # `resolve_instances`（内容键缓存）＋ 逐实例读一个位，与 `hero_tags` 同档。
            cadence="step",
        ),
        ("player", "hero_name"): PayloadKey(
            "player",
            ("static",),
            "武将中文名（`hero` 的翻译，局内不变；载荷里没有 `hero` 这一格）",
        ),
        ("player", "kingdom"): PayloadKey("player", ("static",), "势力（局内不变）"),
        ("player", "kingdom_label"): PayloadKey("player", ("static",), "势力的中文标签"),
        ("player", "side"): PayloadKey("player", ("static",), "PvE 友 / 敌（开局冻结）"),
        ("player", "side_label"): PayloadKey("player", ("static",), "PvE 友 / 敌的中文标签"),
        ("player", "template_name"): PayloadKey(
            "player", ("static",), "PvE 敌人模板名（开局冻结）"
        ),
        ("player", "global_skill"): PayloadKey("player", ("static",), "PvE 副本全局技能标签"),
        # ---- 技能条目级（`skills[*]`）----
        ("skill", "appearance"): PayloadKey(
            "skill",
            ("fact",),
            "技能外观组件（化身）：数据由技能自己写，`gain_avatar_cards` 不进记录流",
            build=_appearance_fact,
        ),
        # ---- 技能条目的**动态字段**（跨座位；写回 `view.skills[]` / `players[].skills[]`）----
        ("skills", "dynamics"): PayloadKey(
            "skills",
            ("fact",),
            "技能条目的动态字段（level / awakened / limited_used / state）：逐座位读引擎的"
            "缓存只读口（`skill_level` / `awakening_skill_awakened` / `limited_skill_used` +"
            "解析两次作差），**不**每步重建 `build_skills`；前端按 (seat, skill_id) 写回两处"
            "清单的**既有条目**，不新增载荷键（故也没有 delta / 静态通道）",
            build=_skill_dynamics_fact,
            cadence="step",
        ),
    }
)
"""网页载荷**每一条键**的刷新通道（唯一登记处；ui-live-refresh 票 02）。

改载荷先来这里：新键 → 加一行；显示字段（无 delta）→ ``channels=("fact",)`` 并给
``build``；已有 delta 的 → ``("delta",)``；局内不变的 → ``("static",)``。
门禁用**真载荷**逐键核（``tests/test_web.py``），漏登记直接红。"""


CADENCE_ORDER: Final[Mapping[str, int]] = MappingProxyType(
    {"step": 0, "change": 1, "view": 2}
)
"""采样档的**包含关系**：`step ⊆ change ⊆ view`（`display_fact_values` 的过滤判据）。

一次采样采"档位 ≤ 本次档"的全部键，故前进一档只会**多**采、不会少采。
"""


def display_fact_values(
    session: Session,
    *,
    cadence: str = "view",
    dirty: frozenset[str] | None = None,
) -> list[tuple[str, int | None, str, Any]]:
    """一次**显示事实**采样：``[(level, seat, key, value), …]``（ui-live-refresh 票 02）。

    采样面 = :data:`PAYLOAD_KEYS` 里声明了 ``fact`` 的键；座位级逐座位给一份，其余用本人
    座位。只读、不写状态、不进记录流。**与载荷同一个构造器**：``tests/test_web.py`` 核
    "采样值 == 载荷值"，两张真源不许漂开。

    ``cadence`` = 这一次采的是哪一档（:data:`CADENCE_ORDER` 的包含关系）：

    - ``"step"``：只采 ``cadence="step"`` 的键（驱动每步一次，必须便宜）；
    - ``"change"``：采 ``step`` + ``change`` 两档。``change`` 档的键由调用方先做**廉价脏
      签名**判断，把"这一拍该现算的键"放进 ``dirty``，没变的整份跳过（bug-batch 票 01 /
      R10；泛化见 :attr:`PayloadKey.signature`）；
    - ``"view"``：采全部（每次响应一次）。

    ``dirty`` 只作用于**声明了** :attr:`PayloadKey.signature` 的 ``change`` 键：
    ``None`` = 调用方不筛（测试 / 采全档）；否则键不在 ``dirty`` 里就整份跳过
    （值没变 ⇒ `Session.sample_display` 也不会追加，所以"少一条"与"值相同"是同一件事）。

    **成本纪律（ui-live-refresh 修复 1）**：这一步在 `Engine.run` 的循环里，每 `_step` 一次
    ——一笔 300 步的批会被它乘 300 倍。故本函数只做"共享中间量算一次、键逐个取"：

    - `_badge_tags`（内含 `resolve_instances` + 全部标签构造函数）整桌一次；
    - 距离表整桌一次，且**只在本档包含 `distance_bonus` 时**才算（它 ≈0.3 ms）；
    - 外观组件走定向构造器（`resolve_instances` 是内容键缓存，≈10 µs），**不调**
      `build_skills`（≈3.3 ms/次）。

    实测（5 人局中局，单步）：修复前 3.94 ms → 修复后 ≈0.1–0.15 ms。
    """
    if cadence not in CADENCE_ORDER:  # pragma: no cover - 闭集，防调用方写错档名
        raise ValueError(f"未知的采样档 {cadence!r}（可选 {sorted(CADENCE_ORDER)}）")
    limit = CADENCE_ORDER[cadence]
    state = session.engine.state
    seats = range(len(state.players))
    wanted = [
        (level, key, spec)
        for (level, key), spec in PAYLOAD_KEYS.items()
        if spec.build is not None
        and "fact" in spec.channels
        and CADENCE_ORDER[spec.cadence] <= limit
    ]
    if dirty is not None:
        wanted = [
            entry
            for entry in wanted
            if entry[2].signature is None or entry[1] in dirty
        ]
    shared: dict[str, Any] = {}
    keys = {key for _level, key, _spec in wanted}
    if "hero_tags" in keys:
        shared["badges"] = _badge_tags(state)
    if _DISTANCE_FACT_KEY in keys:
        shared["bonuses"] = _seat_distance_bonuses(state)
    out: list[tuple[str, int | None, str, Any]] = []
    for level, key, spec in wanted:
        if level == "player":
            for seat in seats:
                out.append((level, seat, key, spec.build(session, seat, shared)))
        else:
            out.append((level, None, key, spec.build(session, session.human_seat, shared)))
    return out

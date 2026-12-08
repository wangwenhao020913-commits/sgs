"""牌事件 ``card_event`` 进记录流（shan-shenzhaoyun 票 01；spec §1 D1 / D11 / §2.1）。

口径（票面「要做什么」逐字）：

- 每次**使用**（``Engine.start_use``）/ **打出**（``Engine.play_card``）⇒ 恰好一条
  ``card_event``：``seat`` / ``mode``（``USE`` / ``PLAY``）/ ``product`` /
  ``sources`` / ``skill_id``；
- ``mode`` 由**入口**决定（``start_use`` = USE、``play_card`` = PLAY），不从
  ``CardRef`` 或候选构造子推；
- ``sources`` 在**搬牌之前**定格：``from_zone`` = 离开前的区；纯虚拟 = ``()``；
  真牌 = 自身一张、``from_zone`` = 出手前所在区；
- 单源转化的 ``skill_id`` = 转化技（多源（2 张）的归属依赖票 05，本票不断言）；
- 记录流顺序：``card_event`` 与本次 ``USE`` / ``PLAY`` 的帧 push 记录**相邻**（``seq``
  连续 = ``push.seq + 1``）；
- 旧记录（schema 2 / 3）照常 ``read_journal``；schema 4 是本票的新版本（D11）。

读取方断言走**真实产出路径**（``CODING_STANDARDS.md`` §6）：真引擎入口 → ``Engine.records``
→ ``read_journal``；转化 / 纯虚拟走真构造器（``transformed_card`` / ``pure_virtual_card``），
不在这里另造一个虚拟 ``CardRef``。
"""

from __future__ import annotations

import json

from sgs.data import Gender, load_content_pack
from sgs.engine import (
    EVENT_SCHEMA_VERSION,
    SUPPORTED_EVENT_VERSIONS,
    CardEventRecord,
    Engine,
    read_journal,
)
from sgs.skills.virtual import pure_virtual_card, transformed_card
from sgs.state import FrameKind, Zone, ZoneRef
from sgs.timing import Timing

from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    play_standard,
)

PACK = load_content_pack(deck_profile="standard_108")
SLASH = cards_of_type(PACK, "slash")[0]
"""一张实体【杀】：真使用 / 打出链的产物。"""

WUSHENG = "hero.guanyu.wusheng"
"""【武圣】的全限定技能 id（关羽的武将牌技能；单源转化的归属断言读这个**字面量**）。"""


def _engine(seats, *, hand=None, seed: int = 11) -> tuple[Engine, object]:
    """人为局面 + 真引擎（``turn_seat=0``，座位 0 是使用者）。"""
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *([hand] if hand is not None else [])),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=seed), state


def _card_events(engine: Engine) -> list[CardEventRecord]:
    """记录流里全部 ``card_event``（按发生序）。"""
    return [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "card_event"
    ]


def _red_card_of_type(type_id: str) -> int:
    """该牌名里第一张**红色**实体牌（【武圣】的源筛选是"红色牌 ⇒ 【杀】"）。"""
    for card_id in cards_of_type(PACK, type_id):
        if PACK.deck.cards[card_id].suit in ("heart", "diamond"):
            return card_id
    raise AssertionError(f"标准 108 档里没有红色【{type_id}】；夹具挑错了牌名")


# ---------------------------------------------------------------------------
# 真使用 / 真打出：一条 card_event，mode 由入口决定
# ---------------------------------------------------------------------------


def test_a_real_card_use_records_one_card_event_with_its_source_zone() -> None:
    """真牌使用：``mode=USE``、``sources`` 一张（自身）、``from_zone`` = 出手前所在区。"""
    engine, state = _engine(
        [SeatSpec(hand=(SLASH,), gender=Gender.MALE), SeatSpec(hp=4)], hand=SLASH
    )
    assert state.card(SLASH).type == "slash", "前置：这是一张实体【杀】"

    engine.start_use(state.card(SLASH), source=0, targets=(1,))

    events = _card_events(engine)
    assert len(events) == 1, "一次使用 ⇒ 恰好一条 card_event（不逐点、不重复）"
    event = events[0]
    assert isinstance(event, CardEventRecord)
    assert (event.seat, event.mode, event.skill_id) == (0, "USE", None)
    assert event.product == state.card(SLASH), "真牌的产物就是这张牌本身"
    assert len(event.sources) == 1, "真牌只有一个来源：自身"
    source = event.sources[0]
    assert source.card == state.card(SLASH)
    assert source.from_zone == ZoneRef(Zone.HAND, 0), "出手前在手牌区（座位 0）"
    assert source.skill_id is None, "真牌不是任何转化技转出来的"


def test_a_play_card_records_mode_play_and_the_same_source_zone() -> None:
    """打出（``play_card``）：另一个入口 ⇒ ``mode=PLAY``；来源区同样在搬牌前定格。"""
    engine, state = _engine(
        [SeatSpec(hand=(SLASH,), gender=Gender.MALE), SeatSpec(hp=4)], hand=SLASH
    )

    engine.play_card(state.card(SLASH), source=0, timing=Timing.PLAY_DECLARE)

    events = _card_events(engine)
    assert len(events) == 1, "一次打出一条"
    event = events[0]
    assert event.mode == "PLAY", "mode 由入口决定：play_card = 打出"
    assert event.seat == 0 and event.skill_id is None
    assert len(event.sources) == 1
    assert event.sources[0].from_zone == ZoneRef(Zone.HAND, 0)
    assert event.product == state.card(SLASH)


# ---------------------------------------------------------------------------
# 单源转化 / 纯虚拟：sources 与 skill_id 的四种形态（spec §2.1）
# ---------------------------------------------------------------------------


def test_a_single_source_conversion_attributes_the_source_to_its_skill() -> None:
    """【武圣】红牌当【杀】：``sources`` 一张、``skill_id`` = 武圣、``product`` 是虚拟牌。"""
    red = _red_card_of_type("peach")
    engine, state = _engine(
        [SeatSpec(hand=(red,), hero="guanyu"), SeatSpec()], hand=red
    )
    assert state.card(red).type == "peach" and state.card(red).color == "red"
    product = transformed_card(state, (red,), "slash")
    assert product.is_virtual and product.type == "slash"
    assert product.virtual_sources == (red,), "前置：构造器记下了来源实体牌"

    engine.start_use(product, source=0, targets=(1,))

    events = _card_events(engine)
    assert len(events) == 1
    event = events[0]
    assert event.mode == "USE", "转化牌走的是使用链（start_use）"
    assert event.skill_id == WUSHENG, "单源转化的归属 = conversion_skill_ids 的单元素结果"
    assert event.product == product, "product 是虚拟产物，不是来源实体牌"
    assert len(event.sources) == 1
    source = event.sources[0]
    assert source.card.card_id == red, "来源是那张红色实体牌"
    assert source.from_zone == ZoneRef(Zone.HAND, 0), "搬牌之前的区是手牌"
    assert source.skill_id == WUSHENG, "来源那一格也带同一条转化技（单源归属）"


def test_a_pure_virtual_card_has_no_sources_and_no_skill() -> None:
    """【八卦阵】视为【闪】：``sources == ()``、``skill_id is None``（没有来源就没有归属）。"""
    engine, state = _engine([SeatSpec(gender=Gender.FEMALE), SeatSpec(hp=4)])
    product = pure_virtual_card(state, "dodge")
    assert product.is_virtual and product.virtual_sources == ()

    engine.start_use(product, source=0, targets=())

    events = _card_events(engine)
    assert len(events) == 1
    event = events[0]
    assert event.sources == (), "纯虚拟牌没有来源实体牌"
    assert event.skill_id is None, "视为使用不是转化技：没有技能归属"
    assert event.product == product
    assert event.product.type == "dodge" and event.product.card_id < 0


# ---------------------------------------------------------------------------
# 记录流顺序：与本帧的 push 记录相邻
# ---------------------------------------------------------------------------


def test_the_card_event_follows_its_use_frame_record_with_a_contiguous_seq() -> None:
    """``card_event`` 与 ``USE`` 的帧 push 记录**相邻**：``seq = push.seq + 1``、同帧。"""
    engine, state = _engine(
        [SeatSpec(hand=(SLASH,), gender=Gender.MALE), SeatSpec(hp=4)], hand=SLASH
    )

    frame = engine.start_use(state.card(SLASH), source=0, targets=(1,))

    pushes = [
        record
        for record in engine.records
        if record.kind == "frame" and record.op == "push" and record.frame_id == frame.frame_id
    ]
    assert len(pushes) == 1, "一次使用只压一帧"
    push = pushes[0]
    assert push.frame_kind is FrameKind.USE
    event = _card_events(engine)[0]
    assert event.seq == push.seq + 1, "锚点紧跟帧 push 记录（中间不许插别的记录）"
    assert event.frame_id == frame.frame_id and event.depth == push.depth


def test_the_card_event_follows_its_play_frame_record_with_a_contiguous_seq() -> None:
    """打出同理：``card_event`` 紧跟在 ``PLAY`` 帧的 push 记录之后。"""
    engine, state = _engine(
        [SeatSpec(hand=(SLASH,), gender=Gender.MALE), SeatSpec(hp=4)], hand=SLASH
    )

    frame = engine.play_card(state.card(SLASH), source=0, timing=Timing.PLAY_DECLARE)

    push = next(
        record
        for record in engine.records
        if record.kind == "frame" and record.op == "push" and record.frame_id == frame.frame_id
    )
    assert push.frame_kind is FrameKind.PLAY
    event = _card_events(engine)[0]
    assert event.seq == push.seq + 1
    assert event.frame_id == frame.frame_id and event.depth == push.depth


def test_every_use_or_play_in_a_whole_game_lands_exactly_one_card_event() -> None:
    """整局逐条数：每个 ``USE`` / ``PLAY`` 的帧 push 恰配一条 ``card_event``，且 ``mode`` 对齐。

    这是票面「每张被使用 / 打出的牌**恰一条**」的合成用例判据：不只看一次入口，而是把
    一整局真跑完（随机驱动），按记录流把"帧"与"牌事件"一一对账。
    """
    engine = play_standard(seed=7)
    records = engine.records
    uses = [
        record
        for record in records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind in (FrameKind.USE, FrameKind.PLAY)
    ]
    events = _card_events(engine)

    assert uses, "前置：这一局确实发生了使用 / 打出"
    assert len(events) == len(uses), (
        f"使用 / 打出的帧有 {len(uses)} 个，card_event 有 {len(events)} 条——"
        "必须一一对应（多一条 / 少一条都是错）"
    )
    for push, event in zip(uses, events):
        assert event.seq == push.seq + 1, "每条 card_event 紧跟它自己的帧 push 记录"
        assert event.frame_id == push.frame_id
        expected = "USE" if push.frame_kind is FrameKind.USE else "PLAY"
        assert event.mode == expected, f"mode 与窗口不一致：{push.frame_kind} ⇒ {event.mode}"


# ---------------------------------------------------------------------------
# 版本：schema 4 是本票的新版本；2 / 3 的旧记录照常读
# ---------------------------------------------------------------------------


def test_the_event_schema_is_four_and_still_reads_the_older_ones() -> None:
    """D11：3 → 4（加 4、保留 2 / 3）。"""
    assert EVENT_SCHEMA_VERSION == 4
    assert SUPPORTED_EVENT_VERSIONS == frozenset({2, 3, 4})


def _journal_text_with_version(version: int) -> str:
    """一条**真**记录流，首行改写成旧档形状；``card_event`` 行删掉（旧档不可能有它）。"""
    lines = play_standard(seed=7).journal().splitlines()
    header = json.loads(lines[0])
    header["event_schema_version"] = version
    if version == 2:
        # v2 的 header 没有 ``mode`` / ``pve`` 两个键（M7 票 07）；缺省值把它们补回来。
        header["rule_config"].pop("mode", None)
        header["rule_config"].pop("pve", None)
    body = [
        line
        for line in lines[1:]
        if json.loads(line).get("delta_type") != "card_event"
    ]
    canonical = json.dumps(
        header, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return "\n".join([canonical, *body]) + "\n"


def test_old_journals_with_schema_two_and_three_still_read(tmp_path) -> None:
    """旧录像（schema 2 / 3）照常 ``read_journal``：版本号原样保留，记录照常解析。"""
    for version in (2, 3):
        path = tmp_path / f"v{version}.jsonl"
        path.write_text(_journal_text_with_version(version), encoding="utf-8")

        records = read_journal(path)

        header = records[0]
        assert header.event_schema_version == version, "文件里写的是几就报几（不静默改写）"
        assert header.rule_config.player_count == 2
        assert records[1].kind in {"timing", "delta", "frame", "query"}, "旧档照常解析"
        assert all(
            not (record.kind == "delta" and record.delta_type == "card_event")
            for record in records
        ), "前置：旧档里没有本票的新 delta（判据不是空转）"

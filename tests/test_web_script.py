"""剧本模式的**端点专测**（M7 票 19）：存档 I/O、三态、revision 409、战斗会话与删档。

落点与口径（[票 04 §5、§7]、票 19 的验收）：

- 全部请求走**真的** ``sgs_web.serve._Handler``（进程内假 socket，与 ``tests/test_web.py``
  的同名帮手同一条缝）：解析、路由、状态码与 JSON 都是产品代码给出的；
- 进料是一份**手搓**剧本库（``tests/support/script_mode.py`` 的共享表 + 本文件补的两个
  短战斗房）：不读内置剧本——它随票 28 变，且本票判的是接线不是内容；
- 两场战斗都设计成**两轮内自然终局**（``survive_rounds(1)`` 胜 / ``rout_within_rounds(1)``
  败），由 ``fallback_action`` 代答人类座位：结算的胜负仍由服务端从 ``game_end`` 读。

``runs/`` 里的文件名是本文件钉住的协议：``script-save.json`` + ``.bak`` + ``.tmp``。
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    RELIC_PRICE,
    SKILL_VALUE_PRESET_SLOTS,
    Battle,
    CloseNodeEffect,
    CoinsEffect,
    Event,
    EventOption,
    EventPool,
    GlobalSkillRef,
    GrantRelicEffect,
    Grid,
    Kingdom,
    Layer,
    Node,
    OpenConvertEffect,
    OpenReachEffect,
    PickSkillEffect,
    PveVictory,
    PveVictoryKind,
    QuestionEntry,
    QuestionPool,
    QuestionSource,
    Rarity,
    Requirement,
    Room,
    RoomClear,
    RoomKind,
    Script,
    ScriptLibrary,
    Seat,
    SeatRole,
    SetFlagsEffect,
    SkillValueOverride,
    SkillValuePreset,
    StartBattleEffect,
    TagRule,
    TagTrigger,
    hero_by_id,
    hero_skill_name,
    load_skill_values,
    save_skill_value_preset,
)
from sgs.script import SCRIPT_MODE_VERSION, skill_price  # noqa: E402
from sgs_web.session import Session  # noqa: E402
from sgs_web.timeout import fallback_action  # noqa: E402

from support import script_mode  # noqa: E402


# ---------------------------------------------------------------------------
# 进料：两个剧本——``probe``（两节，够摆棋盘 / 摘要）与 ``clearable``（一格商店 = 通关）
# ---------------------------------------------------------------------------


def _story_room(
    *,
    id: str,
    name: str,
    victory: PveVictory,
    kind: RoomKind = RoomKind.STORY,
) -> Room:
    """1v1 剧情 / 精英战斗房：``victory`` 决定它两轮内是胜还是败。

    ``kind = ELITE`` 时只改失败代价（士气 −3，spec §1），所以失败阶梯的票共用这一个进料。
    """
    return Room(
        id=id,
        name=name,
        kind=kind,
        battle=Battle(
            enemies=(Seat(role=SeatRole.ENEMY, template="tpl.grunt"),),
            victory=victory,
        ),
    )


def _layer_w1() -> Layer:
    """第一节：三个入口（胜 / 败两间战斗房 + 事件）都通向商店出口。"""
    return Layer(
        id="w1",
        name="交战",
        grid=Grid(rows=3, cols=2),
        nodes=(
            Node(id="win", row=0, col=0, room="room.probe"),
            Node(id="lose", row=1, col=0, room="room.timeout"),
            Node(id="event", row=2, col=0, room="room.event.village"),
            Node(id="exit", row=0, col=1, room="room.shop"),
        ),
        edges=(
            script_mode.edge("win", "exit"),
            script_mode.edge("lose", "exit"),
            script_mode.edge("event", "exit"),
        ),
    )


def _layer_w2() -> Layer:
    """第二节：一格的商店（既是入口又是出口）。"""
    return Layer(
        id="w2",
        name="收尾",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="shop", row=0, col=0, room="room.shop"),),
        edges=(),
    )


def _layer_clearable() -> Layer:
    """只有一个商店格的一节：结算它就结算整轮（``next_layer_index`` ⇒ ``None``）。"""
    return Layer(
        id="c1",
        name="独节",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="shop", row=0, col=0, room="room.shop"),),
        edges=(),
    )


def _layer_reveal() -> Layer:
    """问号房揭晓：入口（商店）→ 问号房（揭晓事件房）→ 出口，一条直线。"""
    return Layer(
        id="v1",
        name="揭晓",
        grid=Grid(rows=1, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="unknown", row=0, col=1, room="room.unknown"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "unknown"),
            script_mode.edge("unknown", "exit"),
        ),
    )


ROSTER = ("nengren", "jie_liubei", "jie_guanyu")


# ---------------------------------------------------------------------------
# M8 票 13 的进料：失败阶梯 / 覆盖 / 事件内战斗 / 两栏名字各一条大节
# ---------------------------------------------------------------------------


def _layer_ladder() -> Layer:
    """M8 失败阶梯：事件（+2 铜钱）→ 剧情战败 → 精英战败 → 出口。

    ``story_lose`` 的 −2 让士气 3 → 1（存档仍在）；``elite_lose`` 的 −3 让 1 → 0
    ⇒ 整轮结束。铜钱按 ``min(20, coins // 2)`` 逐败扣：2 → 1 → 0。
    """
    return Layer(
        id="k1",
        name="阶梯",
        grid=Grid(rows=3, cols=4),
        nodes=(
            Node(id="event", row=0, col=0, room="room.event.village"),
            Node(id="story_lose", row=0, col=1, room="room.timeout"),
            Node(id="elite_lose", row=1, col=2, room="room.elite.timeout"),
            Node(id="exit", row=0, col=3, room="room.shop"),
        ),
        edges=(
            script_mode.edge("event", "story_lose"),
            script_mode.edge("story_lose", "elite_lose"),
            script_mode.edge("elite_lose", "exit"),
        ),
    )


def _layer_names() -> Layer:
    """两栏名字：入口事件给一件遗物；剧本级挂两条全局技能（没有战斗，编译一个字节不动）。"""
    return Layer(
        id="n1",
        name="名字",
        grid=Grid(rows=1, cols=2),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.event.relic"),
            Node(id="exit", row=0, col=1, room="room.shop"),
        ),
        edges=(script_mode.edge("entry", "exit"),),
    )


def _layer_reach() -> Layer:
    """可达性覆盖：事件只画一条边到 ``b1``，第二列还有 ``b2`` / ``b3`` 两个**没有入边**的格子。

    ``b3`` 被同一拍的 ``close_node`` 关掉：覆盖（仙人指路 = 下一列全部）之后下一格必须是
    ``b1`` + ``b2``，``b3`` 不可进；当前节点仍是写覆盖的 ``entry``（``b3`` 列更靠后，
    不能当"当前"）。
    """
    return Layer(
        id="r1",
        name="覆盖",
        grid=Grid(rows=3, cols=2),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.event.reach"),
            Node(id="b1", row=0, col=1, room="room.shop"),
            Node(id="b2", row=1, col=1, room="room.shop"),
            Node(id="b3", row=2, col=1, room="room.shop"),
        ),
        edges=(script_mode.edge("entry", "b1"),),
    )


def _layer_fight() -> Layer:
    """事件内战斗：入口事件里的选项 ``start_battle`` 转进 ``room.inner.win``。"""
    return Layer(
        id="f1",
        name="事件战斗",
        grid=Grid(rows=1, cols=2),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.event.fight"),
            Node(id="exit", row=0, col=1, room="room.shop"),
        ),
        edges=(script_mode.edge("entry", "exit"),),
    )


def _layer_three_sources() -> Layer:
    """M8 票 24：一个问号房，池里三种源各一条（事件池 / 战斗房 ×2 / 房间）。

    问号房在 ``col = 1``（入口在第 0 列）：第一列由引擎只抽事件（票 25），三源都出现的
    回归只能摆在非第一列。
    """
    return Layer(
        id="q1",
        name="三源",
        grid=Grid(rows=1, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="unknown", row=0, col=1, room="room.unknown.three"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "unknown"),
            script_mode.edge("unknown", "exit"),
        ),
    )


def _layer_question_event() -> Layer:
    """M8 票 26：问号房的池是 **``event_pool`` 源**（抽中的是裸 ``EventSpec``）+ 一间事件房。

    问号房只挂一条只含一条事件的事件池 ⇒ 抽中的必然是 ``ev.village``，不用碰种子。
    第二列的 ``event`` 是事件房（整池两条）——用来钉"事件房仍是整池，不重复加"。
    """
    return Layer(
        id="e1",
        name="事件池问号",
        grid=Grid(rows=2, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="unknown", row=0, col=1, room="room.unknown.events"),
            Node(id="event", row=1, col=1, room="room.event"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "unknown"),
            script_mode.edge("entry", "event"),
            script_mode.edge("unknown", "exit"),
            script_mode.edge("event", "exit"),
        ),
    )


def _battle_room(*, id: str, name: str, victory: PveVictory) -> Room:
    """``kind == battle`` 的"意外战斗"房：只许问号池 / 战斗池 / ``start_battle`` 引用。"""
    return Room(
        id=id,
        name=name,
        kind=RoomKind.BATTLE,
        battle=Battle(
            enemies=(Seat(role=SeatRole.ENEMY, template="tpl.grunt"),),
            victory=victory,
        ),
    )


def _event_rooms() -> tuple[Room, ...]:
    """M8 票 13 的三间事件房（覆盖 / 遗物 / 事件内战斗）。"""
    return (
        Room(
            id="room.event.reach",
            name="云开见路",
            kind=RoomKind.EVENT,
            event_pool="ep.reach",
        ),
        Room(
            id="room.event.relic",
            name="路边的匣子",
            kind=RoomKind.EVENT,
            event_pool="ep.relic",
        ),
        Room(
            id="room.event.fight",
            name="黑气化人",
            kind=RoomKind.EVENT,
            event_pool="ep.fight",
            on_clear=RoomClear(set_flags=("flag.fight_done",)),
        ),
    )


def _three_source_rooms() -> tuple[Room, ...]:
    """M8 票 24：三源问号房——一条事件池源、一条两条战斗房的战斗源、一条房间源。"""
    return (
        Room(
            id="room.unknown.three",
            name="三源问号",
            kind=RoomKind.UNKNOWN,
            pool=(
                QuestionEntry(
                    source=QuestionSource.EVENT_POOL, weight=7, event_pool="ep.three"
                ),
                QuestionEntry(
                    source=QuestionSource.BATTLE_POOL,
                    weight=2,
                    battle_rooms=("room.inner.win", "room.inner.hold"),
                ),
                QuestionEntry(
                    source=QuestionSource.ROOM, weight=1, room="room.shop"
                ),
            ),
        ),
    )


def _question_event_rooms() -> tuple[Room, ...]:
    """M8 票 26：问号房的池只有一条 ``event_pool`` 源（指向单条事件的 ``ep.village``）。

    票 03 的读法：事件源抽中一条事件、**不套内层房间** ⇒ ``pending.spec`` 是裸
    :class:`sgs.script.EventSpec`，问号房自己没有 ``event_pool``。
    """
    return (
        Room(
            id="room.unknown.events",
            name="问号房（揭晓事件池）",
            kind=RoomKind.UNKNOWN,
            pool=(
                QuestionEntry(
                    source=QuestionSource.EVENT_POOL,
                    weight=1,
                    event_pool="ep.village",
                ),
            ),
        ),
    )


# ---------------------------------------------------------------------------
# M8 票 27 的进料：事件面的 7 种形状（神秘商人 = 单个 ``event``，票 19 的写法）
# ---------------------------------------------------------------------------


def _layer_face_event() -> Layer:
    """形状 2 / 7：入口商店 → **事件房 + 单个 ``event``**（神秘商人）→ 出口。"""
    return Layer(
        id="fe1",
        name="事件面：单条事件",
        grid=Grid(rows=1, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="merchant", row=0, col=1, room="room.merchant"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "merchant"),
            script_mode.edge("merchant", "exit"),
        ),
    )


def _layer_face_question() -> Layer:
    """形状 4：问号房自己的池 = 一条 ``event_pool`` 源（``ep.one`` 有**两条**事件）。"""
    return Layer(
        id="fq1",
        name="事件面：事件池问号",
        grid=Grid(rows=1, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="unknown", row=0, col=1, room="room.unknown.face"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "unknown"),
            script_mode.edge("unknown", "exit"),
        ),
    )


def _layer_face_default() -> Layer:
    """形状 5：问号房**不写** ``pool``，吃大节的默认池（同样是 ``event_pool`` 源）。"""
    return Layer(
        id="fq2",
        name="事件面：大节默认池",
        grid=Grid(rows=1, cols=3),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="unknown", row=0, col=1, room="room.unknown.default"),
            Node(id="exit", row=0, col=2, room="room.shop"),
        ),
        edges=(
            script_mode.edge("entry", "unknown"),
            script_mode.edge("unknown", "exit"),
        ),
        question_pool="qp.face",
    )


def _face_rooms() -> tuple[Room, ...]:
    """M8 票 27 的三间房：单条事件的事件房 + 两种"事件从池里来"的问号房。"""
    return (
        Room(
            id="room.merchant",
            name="神秘商人",
            kind=RoomKind.EVENT,
            event="ev.merchant",
        ),
        Room(
            id="room.unknown.face",
            name="问号房（事件池）",
            kind=RoomKind.UNKNOWN,
            pool=(
                QuestionEntry(
                    source=QuestionSource.EVENT_POOL, weight=1, event_pool="ep.one"
                ),
            ),
        ),
        Room(
            id="room.unknown.default",
            name="问号房（大节默认池）",
            kind=RoomKind.UNKNOWN,
        ),
    )


def _face_question_pools() -> tuple[QuestionPool, ...]:
    """大节默认池（票 08 的 ``Layer.question_pool``）：一条事件池源。"""
    return (
        QuestionPool(
            id="qp.face",
            name="大节默认事件池",
            entries=(
                QuestionEntry(
                    source=QuestionSource.EVENT_POOL, weight=1, event_pool="ep.one"
                ),
            ),
        ),
    )


def _face_events() -> tuple[Event, ...]:
    """神秘商人（M8 票 19 的"单条事件"写法）：离开 / 打开转化台 / 三选一技能（票 30）。"""
    return (
        Event(
            id="ev.merchant",
            name="神秘商人",
            text="一个挑着担子的商人拦住去路，担子里的东西看不清。",
            options=(
                EventOption(text="离开", effects=(CoinsEffect(kind="coins", amount=0),)),
                EventOption(
                    text="打开转化台",
                    effects=(OpenConvertEffect(kind="open_convert"),),
                ),
                EventOption(
                    text="挑一条技能",
                    effects=(
                        PickSkillEffect(kind="pick_skill"),
                        CoinsEffect(kind="coins", amount=3),
                    ),
                ),
            ),
        ),
    )


def _extra_events() -> tuple[Event, ...]:
    """M8 票 13 的三条事件：仙人指路（覆盖 + 关节点）/ 给遗物 / 转战斗。"""
    return (
        Event(
            id="ev.reach",
            name="仙人指路",
            text="云开处露出一条路。",
            options=(
                EventOption(
                    text="走",
                    effects=(
                        OpenReachEffect(kind="open_reach", scope="all"),
                        CloseNodeEffect(kind="close_node", node="b3"),
                    ),
                ),
                EventOption(
                    # 票 14：四个下限都设成新局**够不着**的值，好让载荷同时验
                    # "四个字段下发了"与"灰显原因是服务端算的"。
                    text="再等等",
                    requires=Requirement(
                        flags=("flag.not_yet",),
                        coins_min=999,
                        morale_min=4,
                        skills_min=3,
                        troop_min=2,
                    ),
                    effects=(CoinsEffect(kind="coins", amount=1),),
                ),
            ),
        ),
        Event(
            id="ev.relic",
            name="路边的匣子",
            text="匣子里躺着一卷书。",
            options=(
                EventOption(
                    text="收起",
                    effects=(
                        GrantRelicEffect(kind="grant_relic", relic="relic.extra_draw"),
                    ),
                ),
            ),
        ),
        Event(
            id="ev.fight",
            name="黑气化人",
            text="黑气凝成一具人形。",
            options=(
                EventOption(
                    text="迎战",
                    effects=(
                        StartBattleEffect(kind="start_battle", battle="room.inner.win"),
                        CoinsEffect(kind="coins", amount=3),
                    ),
                ),
            ),
        ),
    )


def _extra_event_pools() -> tuple[EventPool, ...]:
    return (
        EventPool(id="ep.reach", name="指路", events=("ev.reach",)),
        EventPool(id="ep.relic", name="匣子", events=("ev.relic",)),
        EventPool(id="ep.fight", name="黑气", events=("ev.fight",)),
        EventPool(id="ep.three", name="三源事件池", events=("ev.reach", "ev.relic")),
    )


def _layer_tags() -> Layer:
    """M8 票 34：入口事件发两张券 → 下一格商店把它们兑现（宝券消耗 / 收据留着）。

    新局 ``flags`` 恒空，而标签是 ``run.flags`` 里的事实 ⇒ 载荷专测得先由一条事件把标签
    发出来，再进下一格让标签层开火。
    """
    return Layer(
        id="t1",
        name="标签",
        grid=Grid(rows=1, cols=2),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.event.tags"),
            Node(id="shop", row=0, col=1, room="room.shop"),
        ),
        edges=(script_mode.edge("entry", "shop"),),
    )


def _tag_rooms() -> tuple[Room, ...]:
    """发券处：一个只有单条事件的事件房（票 19 的写法）。"""
    return (
        Room(
            id="room.event.tags",
            name="发券处",
            kind=RoomKind.EVENT,
            event="ev.tags",
        ),
    )


def _tag_events() -> tuple[Event, ...]:
    """一次性发两张券：「宝券」（进商店消耗）与「收据」（进商店 +2、不消耗）。"""
    return (
        Event(
            id="ev.tags",
            name="领券",
            text="柜台上有两张券。",
            options=(
                EventOption(
                    text="都收下",
                    effects=(
                        SetFlagsEffect(
                            kind="set_flags",
                            flags=("flag.baoquan", "flag.receipt"),
                        ),
                    ),
                ),
            ),
        ),
    )


def _tag_rules() -> tuple[TagRule, ...]:
    """两条库级标签规则：顺序 = 载荷里 ``run.tags`` 的顺序（规则顺序）。"""
    return (
        TagRule(
            id="tag.baoquan",
            tag="flag.baoquan",
            name="宝券",
            text="进入商店时消耗：随机获得一件商品",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(GrantRelicEffect(kind="grant_relic"),),
                    consume=True,
                ),
            ),
        ),
        TagRule(
            id="tag.receipt",
            tag="flag.receipt",
            name="收据",
            text="进入商店 +2 铜钱",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=2),),
                ),
            ),
        ),
    )


def library() -> ScriptLibrary:
    """过得了票 14 整份校验器的库：共享表沿用 ``support.script_mode``，剧本换成本文件的。"""
    return ScriptLibrary(
        script_schema_version=2,
        scripts=(
            Script(
                id="probe", name="探针剧本", version=1, roster=ROSTER,
                layers=(_layer_w1(), _layer_w2()),
            ),
            Script(
                id="clearable", name="一格商店", version=1, roster=ROSTER,
                layers=(_layer_clearable(),),
            ),
            Script(
                id="reveal", name="揭晓剧本", version=1, roster=ROSTER,
                layers=(_layer_reveal(),),
            ),
            Script(
                id="ladder", name="失败阶梯", version=1, roster=ROSTER,
                layers=(_layer_ladder(),),
            ),
            Script(
                id="names", name="两栏名字", version=1, roster=ROSTER,
                layers=(_layer_names(),),
                global_skills=(
                    GlobalSkillRef(skill="gs.enemy"),
                    GlobalSkillRef(skill="gs.ally"),
                ),
            ),
            Script(
                id="reach", name="可达性覆盖", version=1, roster=ROSTER,
                layers=(_layer_reach(),),
            ),
            Script(
                id="fight", name="事件内战斗", version=1, roster=ROSTER,
                layers=(_layer_fight(),),
            ),
            Script(
                id="three", name="三源问号", version=1, roster=ROSTER,
                layers=(_layer_three_sources(),),
            ),
            Script(
                id="question_event", name="事件池问号", version=1, roster=ROSTER,
                layers=(_layer_question_event(),),
            ),
            Script(
                id="face_event", name="事件面：单条事件", version=1, roster=ROSTER,
                layers=(_layer_face_event(),),
            ),
            Script(
                id="face_question", name="事件面：事件池问号", version=1, roster=ROSTER,
                layers=(_layer_face_question(),),
            ),
            Script(
                id="face_default", name="事件面：大节默认池", version=1, roster=ROSTER,
                layers=(_layer_face_default(),),
            ),
            Script(
                id="tags", name="标签", version=1, roster=ROSTER,
                layers=(_layer_tags(),),
            ),
        ),
        rooms=(
            *script_mode.rooms(),
            *(_event_rooms()),
            *_three_source_rooms(),
            *_question_event_rooms(),
            *_face_rooms(),
            *_tag_rooms(),
            _story_room(
                id="room.probe",
                name="守到天亮",
                victory=PveVictory(kind=PveVictoryKind.SURVIVE_ROUNDS, rounds=1),
            ),
            _story_room(
                id="room.timeout",
                name="限时清剿",
                victory=PveVictory(kind=PveVictoryKind.ROUT_WITHIN_ROUNDS, rounds=1),
            ),
            _story_room(
                id="room.elite.timeout",
                name="精英限时清剿",
                kind=RoomKind.ELITE,
                victory=PveVictory(kind=PveVictoryKind.ROUT_WITHIN_ROUNDS, rounds=1),
            ),
            _battle_room(
                id="room.inner.win",
                name="林间伏击",
                victory=PveVictory(kind=PveVictoryKind.SURVIVE_ROUNDS, rounds=1),
            ),
            _battle_room(
                id="room.inner.hold",
                name="死守隘口",
                victory=PveVictory(kind=PveVictoryKind.SURVIVE_ROUNDS, rounds=1),
            ),
        ),
        templates=script_mode.templates(),
        skill_pools=script_mode.skill_pools(),
        events=(*script_mode.events(), *_extra_events(), *_face_events(), *_tag_events()),
        event_pools=(*script_mode.event_pools(), *_extra_event_pools()),
        question_pools=_face_question_pools(),
        global_skills=script_mode.global_skills(),
        tag_rules=_tag_rules(),
    )


SEED = 0x5EED_2026
"""建档用的固定种子（``run_id`` = ``<seed>-<n>``，两处都读它）。"""


# ---------------------------------------------------------------------------
# 进程内的真处理器（与 tests/test_web.py 的同名帮手同一条缝）
# ---------------------------------------------------------------------------


def _handler_socket(raw: bytes):
    import io as _io

    class _Buffer(_io.BytesIO):
        def close(self):  # handler.finish() 会关流；响应还要读，故忽略关闭
            pass

    class _Socket:
        def __init__(self, payload: bytes) -> None:
            self._reader = _Buffer(payload)
            self._writer = _Buffer()

        def makefile(self, mode, *args, **kwargs):  # noqa: ANN002, ANN003 - 基类签名
            return self._reader if "r" in mode else self._writer

        def sendall(self, data: bytes) -> None:
            self._writer.write(data)

    return _Socket(raw)


def call(registry, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """把一条请求交给**真的** ``serve._Handler``；返回 ``(状态码, JSON)``。"""
    from sgs_web.serve import _Handler

    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    head = f"{method} {path} HTTP/1.1\r\nHost: test\r\n"
    if payload:
        head += (
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n"
        )
    raw = (head + "\r\n").encode("ascii") + payload
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry})
    socket = _handler_socket(raw)
    handler_cls(socket, ("127.0.0.1", 0), None)
    response = socket._writer.getvalue()
    header, _, response_body = response.partition(b"\r\n\r\n")
    status = int(header.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


@pytest.fixture()
def runs_dir(tmp_path: Path) -> Path:
    """一个装着本文件剧本库的 ``runs/``（用户库优先于内置库）。"""
    directory = tmp_path / "runs"
    directory.mkdir()
    (directory / "script-library.json").write_text(
        json.dumps(library().model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )
    return directory


@pytest.fixture()
def registry(runs_dir: Path):
    from sgs_web.serve import GameRegistry

    return GameRegistry(runs_dir=runs_dir)


def save_path(runs_dir: Path) -> Path:
    return runs_dir / "script-save.json"


def backup_path(runs_dir: Path) -> Path:
    return runs_dir / "script-save.json.bak"


def create(registry, **overrides) -> tuple[int, dict]:
    body = {"script_id": "probe", "chosen_hero": "jie_liubei", "seed": SEED}
    body.update(overrides)
    return call(registry, "POST", "/api/script-runs", body)


def entered(registry, run_id: str, node_id: str, revision: int) -> tuple[int, dict]:
    return call(
        registry,
        "POST",
        f"/api/script-runs/{run_id}/nodes/{node_id}",
        {"expected_revision": revision},
    )


def settled(registry, run_id: str, revision: int, **body) -> tuple[int, dict]:
    payload = {"expected_revision": revision, **body}
    return call(registry, "POST", f"/api/script-runs/{run_id}/settle", payload)


def drive_to_the_end(session: Session, *, limit: int = 400) -> None:
    """用超时代答档把人类座位答完（引擎终局的判据仍由记录流决定）。"""
    for _ in range(limit):
        if session.finished:
            return
        pending = session.pending
        if pending is None:
            session.drive()
        else:
            session.submit_answer(fallback_action(pending))
    raise AssertionError("400 次驱动仍未终局")


def _from_create(registry, **overrides) -> dict:
    status, body = create(registry, **overrides)
    assert status == 200, body
    return body


# ---------------------------------------------------------------------------
# A. 三态 GET + 两次 rename + 恢复
# ---------------------------------------------------------------------------


def test_the_save_endpoint_is_missing_before_any_run(registry, runs_dir: Path) -> None:
    status, body = call(registry, "GET", "/api/script-save")

    assert status == 200
    assert body["status"] == "missing"
    assert body["run_id"] is None and body["revision"] is None and body["summary"] is None
    assert body["reason"] == ""
    assert body["bak_available"] is False
    assert body["value_table_locked"] is False
    assert not save_path(runs_dir).exists(), "GET 不落盘"


def test_creating_a_run_writes_s0_at_revision_zero(registry, runs_dir: Path) -> None:
    status, body = create(registry)

    assert status == 200, body
    assert body["run_id"] == f"{SEED}-1"
    assert body["revision"] == 0
    assert body["pending"] is None
    assert body["save"]["status"] == "ok"

    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["script_mode_version"] == SCRIPT_MODE_VERSION == 3
    assert saved["saved_at"] == body["save"]["saved_at"]
    assert saved["run"]["run_id"] == f"{SEED}-1"
    assert saved["run"]["revision"] == 0
    assert saved["run"]["chosen_hero"] == "jie_liubei"
    assert saved["run"]["roster_candidates"] == list(ROSTER)
    assert saved["script_snapshot"]["scripts"][0]["id"] == "probe", "快照 = 整份库"
    assert saved["value_table"]["schema_version"] == 1
    assert not backup_path(runs_dir).exists(), "第一次写没有可轮换的旧档"


def test_the_save_endpoint_summarises_the_run_for_the_lobby(registry) -> None:
    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", created["revision"])[0] == 200

    status, body = call(registry, "GET", "/api/script-save")

    assert status == 200
    assert body["status"] == "ok"
    assert body["run_id"] == created["run_id"]
    assert body["revision"] == 1
    assert body["saved_at"]
    assert body["summary"] == {
        "script_id": "probe",
        "script_name": "探针剧本",
        "layer_index": 0,
        "layer_count": 2,
        "settled_nodes": 0,
        "coins": 0,
        # M8 票 13：摘要也带跨战斗资源（与棋盘 ``run`` 块同一份投影）。
        "morale": 3,
        "morale_cap": 4,
        "troop": {
            "count": 1,
            "hp_max": 1,
            "start_hand": 2,
            "armor": 0,
            "skills": [],
        },
        "seen_event_count": 0,
    }
    assert body["bak_available"] is True, "进入节点这一次真写把 S₀ 轮换成了 .bak"
    assert body["bak_saved_at"]
    assert body["value_table_locked"] is True


def test_a_second_write_rotates_the_main_file_into_the_backup(registry, runs_dir: Path) -> None:
    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", 0)[0] == 200

    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    backup = json.loads(backup_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["run"]["revision"] == 1
    assert saved["run"]["pending"]["node_id"] == "w1/event"
    assert backup["run"]["revision"] == 0, "旧档整份轮换成 .bak"
    assert backup["run"]["pending"] is None
    assert not save_path(runs_dir).with_name("script-save.json.tmp").exists()


def test_a_missing_main_with_the_backup_is_broken_and_recoverable(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", 0)[0] == 200
    # 手工造「两次 rename 之间被杀」：主档被搬走、新档还没落位。
    os.replace(save_path(runs_dir), backup_path(runs_dir))
    assert not save_path(runs_dir).exists() and backup_path(runs_dir).exists()

    status, body = call(registry, "GET", "/api/script-save")

    assert status == 200
    assert body["status"] == "broken", "主档缺失 + .bak 在 = 可恢复的中断，不是无存档"
    assert body["reason"]
    assert body["bak_available"] is True
    assert body["bak_saved_at"]
    assert body["run_id"] is None and body["revision"] is None
    assert not save_path(runs_dir).exists(), "GET 不修档（恢复是显式动作）"

    status, restored = call(registry, "POST", "/api/script-save/restore")

    assert status == 200, restored
    assert restored["save"]["status"] == "ok"
    assert restored["revision"] == 1, "恢复 = 写回 .bak 的原字节，不改 revision"
    assert save_path(runs_dir).read_bytes() == backup_path(runs_dir).read_bytes()
    assert call(registry, "GET", "/api/script-save")[1]["status"] == "ok"

    status, refused = call(registry, "POST", "/api/script-save/restore")
    assert status == 409, refused
    # 主档可用时恢复 = 静默丢弃它
    assert "恢复" in refused["error"]


def test_a_broken_main_is_reported_and_never_rewritten(registry, runs_dir: Path) -> None:
    created = _from_create(registry)
    save_path(runs_dir).write_text("{ not json", encoding="utf-8")
    before = save_path(runs_dir).read_bytes()

    status, body = call(registry, "GET", "/api/script-save")
    assert status == 200
    assert body["status"] == "broken" and body["status"] != "missing"
    assert "structure.invalid_json" in body["reason"]
    assert body["bak_available"] is False
    assert save_path(runs_dir).read_bytes() == before, "坏档不被静默重写"

    status, conflict = call(registry, "GET", f"/api/script-runs/{created['run_id']}")
    assert status == 409, conflict
    assert conflict["status"] == "broken", "409 的体带当前状态（坏档没有 revision）"
    assert conflict["reason"]

    status, refused = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 0, "slots": [None] * 24},
    )
    assert status == 409, refused
    assert save_path(runs_dir).read_bytes() == before


# ---------------------------------------------------------------------------
# B. 建档 / 恢复 / 读棋盘 / 404
# ---------------------------------------------------------------------------


def test_the_roster_endpoint_lists_the_authored_candidates(registry, runs_dir: Path) -> None:
    status, body = call(registry, "POST", "/api/script-roster", {})

    assert status == 200
    assert [entry["id"] for entry in body["scripts"]] == [
        "probe",
        "clearable",
        "reveal",
        "ladder",
        "names",
        "reach",
        "fight",
        "three",
        "question_event",
        "face_event",
        "face_question",
        "face_default",
        "tags",
    ]
    for entry in body["scripts"]:
        assert entry["roster_candidates"] == list(ROSTER)
    assert body["script_id"] is None and body["roster_candidates"] == []

    status, picked = call(registry, "POST", "/api/script-roster", {"script_id": "probe"})
    assert status == 200
    assert picked["script_id"] == "probe"
    assert picked["roster_candidates"] == list(ROSTER)
    assert not save_path(runs_dir).exists(), "3 选 1 期间不落盘（票 04 §2 时机 1）"


def test_creating_a_run_refuses_an_unknown_script_or_hero(registry, runs_dir: Path) -> None:
    status, body = create(registry, script_id="nope")
    assert status == 400 and "nope" in body["error"]
    assert not save_path(runs_dir).exists()

    status, body = create(registry, chosen_hero="hero.not_in_roster")
    assert status == 400 and "hero.not_in_roster" in body["error"]
    assert not save_path(runs_dir).exists()


def test_creating_a_run_over_an_existing_save_needs_its_revision(
    registry, runs_dir: Path
) -> None:
    first = _from_create(registry)
    before = save_path(runs_dir).read_bytes()

    status, conflict = call(
        registry, "POST", "/api/script-runs", {"script_id": "probe", "chosen_hero": "nengren"}
    )
    assert status == 409, conflict
    assert conflict["revision"] == 0, "409 带当前 revision"
    assert conflict["summary"]["script_name"] == "探针剧本"
    assert save_path(runs_dir).read_bytes() == before, "被拒时文件不变"

    status, second = create(registry, chosen_hero="nengren", expected_revision=0)
    assert status == 200, second
    assert second["run_id"] == f"{SEED}-2", "同一 seed 的建档序号 +1"
    assert second["revision"] == 0
    assert first["run_id"] != second["run_id"]


def test_the_board_view_lists_the_layer_its_edges_and_the_available_nodes(registry) -> None:
    created = _from_create(registry)
    status, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")

    assert status == 200, board
    assert board["run_id"] == created["run_id"] and board["revision"] == 0
    assert board["script"]["id"] == "probe"
    assert board["script"]["name"] == "探针剧本"
    assert board["script"]["version"] == 1
    assert board["script"]["digest"].startswith("sha256:")
    assert board["layer"] == {
        "id": "w1",
        "name": "交战",
        "index": 0,
        "count": 2,
        "rows": 3,
        "cols": 2,
    }
    assert board["available_next"] == ["win", "lose", "event"]
    assert board["board_error"] is None
    assert board["pending"] is None
    assert [node["id"] for node in board["nodes"]] == ["win", "lose", "event", "exit"]
    assert board["nodes"][0]["status"] is None
    assert board["nodes"][0]["available"] is True
    assert board["nodes"][3]["available"] is False
    assert [(edge["from"], edge["to"]) for edge in board["edges"]] == [
        ("win", "exit"),
        ("lose", "exit"),
        ("event", "exit"),
    ]
    assert board["run"]["chosen_hero"] == "jie_liubei"
    assert board["run"]["coins"] == 0 and board["run"]["layer_index"] == 0
    assert board["run"]["backpack"]["slots"] == [None] * 24
    assert board["save"]["status"] == "ok"

    status, resumed = call(
        registry, "POST", f"/api/script-runs/{created['run_id']}/resume", {}
    )
    assert status == 200 and resumed["revision"] == 0, "继续 = 读档回棋盘"


def test_the_board_carries_enough_room_detail_for_the_hover_card(registry) -> None:
    created = _from_create(registry)
    _, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")

    by_id = {node["id"]: node for node in board["nodes"]}
    event = by_id["event"]["room"]
    assert event["kind"] == "event"
    assert event["events"][0]["id"] == "ev.village"
    assert event["events"][0]["options"][0]["text"] == "收下"

    battle = by_id["win"]["room"]["battle"]
    assert battle["allies"] == []
    assert battle["enemies"]["kind"] == "fixed"
    assert battle["enemies"]["seats"][0]["template"] == "tpl.grunt"
    assert battle["victory"] == {"kind": "survive_rounds", "rounds": 1}
    assert [item["id"] for item in battle["templates"]] == ["tpl.grunt"]
    assert battle["templates"][0]["name"] == "黄巾力士"
    assert battle["templates"][0]["hp"] == 3


# ---------------------------------------------------------------------------
# M8 票 14：事件选项的条件读整份 RunState（四个下限 + 灰显原因，只读投影）
# ---------------------------------------------------------------------------


def test_event_options_carry_the_four_thresholds_and_the_server_grey_reason(
    registry,
) -> None:
    """M8 票 14 / spec §4：选项的 ``requires`` 下发四个下限，灰显原因由**服务端**算。

    载荷形状（只读投影）：

    - ``requires`` 与 ``Requirement`` 的 JSON 同名（``flags`` / ``not_flags`` + 四个下限；
      没设的阈值不出现——与 ``Requirement`` 的序列化是同一份）；
    - ``disabled`` / ``disabled_reason`` 是服务端按当前 ``RunState`` 算好的灰显与原因，
      前端只印、不重算条件（读取方由 ``test_web_static`` 的静态断言钉住）。
    """
    created = _from_create(registry, script_id="reach")
    status, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")
    assert status == 200, board
    room = next(
        node["room"]
        for node in board["nodes"]
        if node["room"]["id"] == "room.event.reach"
    )
    options = room["events"][0]["options"]

    assert options[0]["disabled"] is False and options[0]["disabled_reason"] == "", (
        "没有条件的选项不灰显"
    )
    gated = options[1]
    assert gated["requires"] == {
        "flags": ["flag.not_yet"],
        "not_flags": [],
        "coins_min": 999,
        "morale_min": 4,
        "skills_min": 3,
        "troop_min": 2,
    }, gated["requires"]
    assert gated["disabled"] is True
    reason = gated["disabled_reason"]
    assert "缺 3 条技能" in reason, reason
    assert "缺 999 枚铜钱" in reason, reason
    assert "缺 1 点士气" in reason, reason
    assert "缺 1 名兵" in reason, reason
    assert "缺标签 flag.not_yet" in reason, reason


# ---------------------------------------------------------------------------
# M8 票 13：棋盘摘要 / 整备面的跨战斗资源与两栏显示名（只读投影）
# ---------------------------------------------------------------------------


def _board_of(registry, **overrides) -> dict:
    """建一轮并取回棋盘体（GET 只读；``overrides`` 透传给建档）。"""
    created = _from_create(registry, **overrides)
    status, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")
    assert status == 200, board
    return board


def test_a_new_run_carries_morale_troop_and_the_two_display_name_columns(registry) -> None:
    """M8 票 13：摘要 / 整备面读的那一份载荷带上跨战斗资源与两栏**名字**。

    判据是只读投影：士气 / 兵 / 已见事件计数来自 ``RunState``；遗物与剧本级全局技能各一栏、
    **只有名字**（名字真源 = ``sgs_web.display``，不是价值表）。新局同时建出一个兵
    （``Troop()``：count 1 / hp_max 1 / 起手 2 / 护甲 0），旧档另走版本拒绝路径。
    """
    board = _board_of(registry, script_id="names")
    run = board["run"]

    assert (run["morale"], run["morale_cap"]) == (3, 4), "新局士气 3 / 上限 4（spec §5）"
    assert run["troop"] == {
        "count": 1,
        "hp_max": 1,
        "start_hand": 2,
        "armor": 0,
        "skills": [],
    }, "新局建兵 = Troop() 的缺省（spec §7）"
    assert run["seen_event_count"] == 0, "还没揭晓过问号事件"
    assert run["relic_names"] == [], "遗物栏空着"
    assert run["global_skill_names"] == ["黄巾之众（敌）", "汉室气运（友）"], (
        "剧本级全局技能按剧本里的引用顺序各占一栏、只给名字"
    )
    # 摘要（开局页 / 冲突体）也带这三个跨战斗资源，开局页不必先开棋盘。
    summary = board["save"]["summary"]
    assert (summary["morale"], summary["morale_cap"]) == (3, 4)
    assert summary["troop"]["count"] == 1 and summary["seen_event_count"] == 0

    # 事件给一件遗物 ⇒ 那一栏换成它的**短名**（票 07 的显示名真源，不是 requirement 那句）。
    entered_body = entered(registry, board["run_id"], "entry", board["revision"])[1]
    status, done = settled(
        registry, board["run_id"], entered_body["revision"], option=0
    )
    assert status == 200, done
    after = done["board"]["run"]
    assert after["relics"] == ["relic.extra_draw"]
    assert after["bagua_slots"] == [], (
        "棋盘体下发兵法槽（整备面按它画「兵法」签；这一局没有开槽遗物）"
    )
    assert after["relic_names"] == ["太平要术"], (
        "遗物栏显示 display.non_hero_skill_name 的短名（6 条遗物各一个主题名）"
    )
    assert after["seen_event_count"] == 0, (
        "事件房自己抽的事件不记 seen_events——整轮去重只属于问号池事件源（票 03）"
    )


def test_the_board_payload_carries_global_skill_descriptions_in_script_order(
    registry,
) -> None:
    """M8 票 28：棋盘体同时下发 ``global_skills``（id / name / desc）与旧的名字列。

    两条判据：① 顺序 = ``Script.global_skills``，且 ``global_skills[i].name`` 与
    ``global_skill_names[i]`` 一一对应（同源同序，前端两处读哪一份都不会错位）；
    ② 说明是服务端按库实体算的那句（不是前端第二份文案）。棋盘右侧仍只读名字列
    （spec §10 不放宽）。
    """
    board = _board_of(registry, script_id="names")
    run = board["run"]

    rows = run["global_skills"]
    assert [row["id"] for row in rows] == ["gs.enemy", "gs.ally"], (
        "顺序 = 剧本里的引用顺序（与 global_skill_names 同序）"
    )
    assert [row["name"] for row in rows] == run["global_skill_names"] == [
        "黄巾之众（敌）",
        "汉室气运（友）",
    ], "两份同源同长：旧名字列保留，新行只多一个说明"
    assert [row["desc"] for row in rows] == [
        "敌方全体：体力 +1~2、摸牌 +0~1、杀 +1~3",
        "友方全体：体力 +2、摸牌 +1",
    ], "说明由 display.global_skill_desc 从库实体算出（非零项 / 区间 / 生效侧）"


def test_the_board_takes_the_next_nodes_from_the_reach_override(registry) -> None:
    """M8 票 04 的覆盖要在**载荷侧**生效（票 13 接线）。

    仙人指路（``open_reach{scope=all}``）之后，棋盘给出的下一格来自覆盖而不是边：
    ``b2`` 没有任何入边，也必须可走；同一拍 ``close_node`` 关掉的 ``b3`` 一个方式都进不去
    （``available`` 为假）。当前节点仍认「这一步从哪儿出发」（``reach.source``）——
    ``b3`` 列更靠后，不能把"当前"指到一个从没人站过的格子上。
    """
    created = _from_create(registry, script_id="reach")
    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    status, done = settled(registry, created["run_id"], entry["revision"], option=0)
    assert status == 200, done
    board = done["board"]

    assert board["available_next"] == ["b1", "b2"], (
        "覆盖取代边：b2 没有入边也要出现在下一格里（顺序 = (col, row, id)）"
    )
    by_id = {node["id"]: node for node in board["nodes"]}
    assert by_id["b3"]["status"] == "closed", "close_node 关掉了 b3"
    assert by_id["b3"]["available"] is False, "已关闭节点不进可到达集（任何进入方式）"
    assert by_id["b1"]["available"] is True and by_id["b2"]["available"] is True
    assert by_id["entry"]["current"] is True, "当前节点 = 写这条覆盖的那个节点"
    assert by_id["b3"]["current"] is False, (
        "b3 在下一列且更靠后，但它不是当前：覆盖的 source 才是「这一步从哪儿出发」"
    )


# ---------------------------------------------------------------------------
# 票 22：整备面 / 三选一 / 商店要用的**目录行**（名字 + 单价，服务端下发）
# ---------------------------------------------------------------------------


def _catalog_board(
    registry, *, script_id: str = "probe", slots: list[str | None] | None = None
) -> dict:
    """建一轮（无 pending）并把背包摆成 ``slots``；回棋盘体。"""
    created = _from_create(registry, script_id=script_id)
    if slots is None:
        return call(registry, "GET", f"/api/script-runs/{created['run_id']}")[1]
    status, board = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": created["revision"], "slots": slots},
    )
    assert status == 200, board
    return board


def test_the_board_carries_a_name_and_a_server_price_for_every_row_it_shows(
    registry,
) -> None:
    """票 22 的备注「铜钱 / 价格 / 折价数字一律服务端下发」：棋盘体带一份**目录行**。

    判据是**独立真源**：单价由 :func:`sgs.script.skill_price` 读**档内价值表**现算（默认表
    全普通 ⇒ 3），名字由 :func:`sgs.data.hero_skill_name` 给出。前端不按稀有度自己乘价。
    """
    slots: list[str | None] = [None] * 24
    slots[0] = script_mode.SKILL_A
    slots[1] = script_mode.SKILL_B
    board = _catalog_board(registry, script_id="clearable", slots=slots)
    base = load_skill_values()
    row = board["catalog"][script_mode.SKILL_A]
    hero = hero_by_id(script_mode.SKILL_A.split(".")[1])
    assert hero is not None
    assert {key: row[key] for key in ("name", "kind", "rarity", "price")} == {
        "name": hero_skill_name(hero, script_mode.SKILL_A),
        "kind": "skill",
        "rarity": "common",
        "price": 3,
    }, "整备面的 24 格读这一份：名字 + 稀有度 + 单价都来自服务端"
    assert row["desc"] and "本仓" not in row["desc"], (
        "展示文案也是服务端给的（ui-one-screen 票 01：裁好的，前端零正则）"
    )
    assert row["owner"] == hero.name, (
        "拥有者也是服务端下发的：整备面 / 三选一的卡面与技能价值表画同一套 UI"
        "（名字 + 灰字拥有者 + 售价），拥有者的唯一来源是武将表"
    )
    assert board["catalog"][script_mode.SKILL_B]["price"] == skill_price(
        base, script_mode.SKILL_B
    )
    assert "hero.zhangfei.paoxiao" not in board["catalog"], "这一屏没显示的行不下发"

    # 商店：库存里的每一件都要有行（价格 / 名字由服务端算），前端只显示。
    shop = entered(registry, board["run_id"], "shop", board["revision"])[1]
    stock = shop["pending"]["spec"]["stock"]["skills"]
    assert len(stock) == 6, "默认表全启用 ⇒ 商店 6 技能"
    for skill_id in stock:
        assert shop["catalog"][skill_id]["price"] == skill_price(base, skill_id)
        assert shop["catalog"][skill_id]["kind"] == "skill"
        assert shop["catalog"][skill_id]["name"], "名字不许留空"


def test_a_relic_catalog_row_names_the_relic_from_its_display_name() -> None:
    """M8 票 07 / 13：``relic.*`` 在棋盘体目录行里的名字 = **遗物显示名**（不是 id / 不是文案句）。

    整备面遗物栏 / 三选一 / 商店 / 事件后果都读这一份目录行（`script-loadout.js:scriptItemRow`）。
    名字的真源是 ``sgs_web.display.non_hero_skill_name``（``descriptions.json`` 的
    ``skill_names`` 段：六条遗物各一个主题短名，棋盘右栏只放得下名字）；那句 ``requirement``
    牌面文案仍在 ``desc`` 里（展示全文，ui-one-screen 票 01 的裁切口）。
    """
    from sgs.data import RELIC_PRICE, load_skill_values
    from sgs_web.script_runs import _catalog_item

    table = load_skill_values()
    row = _catalog_item(table, "relic.extra_draw")
    assert row is not None
    assert {key: row[key] for key in ("name", "kind", "rarity", "price")} == {
        "name": "太平要术",
        "kind": "relic",
        "rarity": None,
        "price": RELIC_PRICE,
    }
    assert row["desc"].startswith("遗物："), (
        "desc 仍是描述全文（与显示名分家；requirement 句 / 描述表各住各的）"
    )
    assert row["owner"] == "", "遗物没有拥有者（卡面因此不画那一行；空串不是编一个名字）"
    assert _catalog_item(table, "relic.hand_limit")["name"] == "木牛流马"


def test_the_catalog_descriptions_are_trimmed_at_the_repo_note() -> None:
    """ui-one-screen 票 01（spec §8 R7）：目录行的 ``desc`` = 原文按「本仓」注记裁过的文本。

    浮层与技能全文读服务端这一份，前端零正则、零第二份文案来源。三半都要断：会被裁的、
    原样保留的、以及描述表里查不到的兜底（**显式文案**，不是空串）。
    """
    from sgs.data import load_skill_values
    from sgs_web.descriptions import DESCRIPTION_FALLBACK, display_skill_description
    from sgs_web.script_runs import _catalog_item

    table = load_skill_values()
    raw = json.loads(
        (REPO_ROOT / "tools" / "sgs_web" / "descriptions.json").read_text(encoding="utf-8")
    )["skills"]

    # 会被裁：刘备【仁德】的正文后跟「本仓实现：…」注记。
    trimmed_id = "hero.liubei.rende"
    trimmed = _catalog_item(table, trimmed_id)
    assert trimmed is not None
    assert "本仓" not in trimmed["desc"]
    assert trimmed["desc"] == raw[trimmed_id][: raw[trimmed_id].index("本仓")]
    assert trimmed["desc"].endswith("你回复 1 点体力。"), "裁到注记前那句，后面的注记不上屏"

    # 原样保留：马超【马术】没有注记 ⇒ 与内容文件原文逐字节相同。
    kept_id = "hero.machao.mashu"
    kept = _catalog_item(table, kept_id)
    assert kept is not None
    assert kept["desc"] == raw[kept_id]

    # 兜底：票面写「遗物没有条目」，但 HEAD 的六件真遗物都有文案；故兜底用一件
    # **价值表里有、描述表里没有**的遗物钉住。
    probe = table.model_copy(update={"relics": {"relic.probe_undescribed": True}})
    fallback = _catalog_item(probe, "relic.probe_undescribed")
    assert fallback is not None and fallback["kind"] == "relic"
    assert fallback["desc"] == DESCRIPTION_FALLBACK, "查不到条目 ⇒ 显式「暂无描述」，不是空串"

    # 真遗物行走同一条读取口：拿它自己的文案（不按 ``relic.`` 前缀特判）。
    relic = _catalog_item(table, "relic.extra_draw")
    assert relic is not None
    assert relic["desc"] == raw["relic.extra_draw"]

    # 合成键（技能帧拼出来的 ``yiji:give:0:0``）不做前缀猜测：查不到就是同一兜底。
    assert display_skill_description("yiji:give:0:0") == DESCRIPTION_FALLBACK


def test_the_description_trim_rule_is_implemented_once() -> None:
    """ui-one-screen 票 01：裁切规则**只有一份** Python 实现，且只住在 ``descriptions.py``。

    前端零正则（spec §8 R7）的前提是服务端也只有这一个口：视图层（``serve.py`` /
    ``script_runs.py``）只调 :func:`sgs_web.descriptions.display_skill_description`，
    不自己写标记正则，也不抄一份标记文本。
    """
    from sgs_web.descriptions import NOTE_TRIM_RE, trimmed_description

    web_root = REPO_ROOT / "tools" / "sgs_web"
    marker = r"本仓[^：]*："
    owners = sorted(
        path.name for path in web_root.glob("*.py") if marker in path.read_text(encoding="utf-8")
    )
    assert owners == ["descriptions.py"], (
        f"裁切规则只能有一份实现（`descriptions.py`）；实际出现在：{owners}"
    )
    assert NOTE_TRIM_RE.pattern == marker
    for name in ("serve.py", "script_runs.py"):
        source = (web_root / name).read_text(encoding="utf-8")
        assert marker not in source, f"{name} 不许自己写裁切规则（只调 descriptions 的口）"
        assert "NOTE_TRIM_RE" not in source
        assert "def trimmed_description" not in source
        assert "display_skill_description" in source, (
            f"{name} 要经 descriptions 的展示口取裁过的文本"
        )
    # 括号没闭合的那条标记（`本仓实现（口径 = **移动版**：`）是 `[^：]*` 的判据：
    # 按括号配对写的正则会漏掉它，故这里用一条**未闭合**的样例钉住规则形状。
    assert trimmed_description("正文。本仓实现（口径 = **移动版**：注记里还有：别的冒号") == "正文。"
    assert trimmed_description("没有标记的正文。") == "没有标记的正文。"


def test_an_entered_question_room_carries_the_revealed_inner_room(registry) -> None:
    """票 22「问号揭晓：揭晓后按内层房间的流程走」——内层房间的面必须下发给前端。

    ``pending.spec.revealed`` 只有 ``room``（id）+ 内层 spec（票 16），**认不出**房间的
    名字 / 文案 / 事件选项；故待结算的问号节点在自己的 ``room`` 上多一个 ``revealed``
    （与 ``_room`` 同形的整份房间面）。揭晓本身由服务端在进入时写档，重进不重抽。
    """
    created = _from_create(registry, script_id="reveal")
    first = entered(registry, created["run_id"], "entry", created["revision"])[1]
    assert settled(registry, first["run_id"], first["revision"], purchases=[])[0] == 200
    board = entered(registry, first["run_id"], "unknown", first["revision"] + 1)[1]
    spec = board["pending"]["spec"]
    assert spec["kind"] == "unknown"
    node = next(item for item in board["nodes"] if item["id"] == "unknown")
    revealed = node["room"]["revealed"]
    assert revealed["id"] == spec["revealed"]["room"]
    assert revealed["kind"] == "event"
    assert [event["id"] for event in revealed["events"]] == ["ev.village", "ev.ambush"], (
        "内层事件房的事件与选项要能画出来（前端不猜文案）"
    )
    assert (revealed["events"][0]["options"][0]["text"]) == "收下"
    assert "revealed" not in next(
        item for item in board["nodes"] if item["id"] == "exit"
    )["room"], "只有待结算的那个问号节点带内层面"
    # 内层房间的事件后果也要能显示名字（揭晓后按它的流程走 ⇒ 同一份目录）。
    grant = next(
        effect["skill"]
        for effect in revealed["events"][0]["options"][1]["effects"]
        if effect["kind"] == "grant_skill"
    )
    assert board["catalog"][grant]["kind"] == "skill"
    assert board["catalog"][grant]["price"] == skill_price(load_skill_values(), grant)


def test_the_board_projects_all_three_question_sources_into_readable_rows(
    registry,
) -> None:
    """M8 票 24：问号池的三源条目在棋盘载荷里各投影成**前端读得懂的行**。

    与 ``compile._revealed_spec`` 同一套语义（票 17 的三源）：``room`` 源 = 那一间房的
    kind / name；``battle_pool`` 源 = ``battle_rooms`` 里**逐房间各一行**（kind 取房间的
    kind，权重沿用条目）；``event_pool`` 源 = 一行**描述池子**（``room: None``、
    name = 池名、另带事件 id 列表与池 id）。前端 ``script-board.js`` 只读 name / weight，
    故事件池那一行照样印成「三源事件池（权重 7）」。
    """
    created = _from_create(registry, script_id="three")
    status, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")
    assert status == 200, board

    room = next(node["room"] for node in board["nodes"] if node["id"] == "unknown")
    assert room["kind"] == "unknown"
    assert room["pool"] == [
        {
            "room": None,
            "weight": 7,
            "kind": "event_pool",
            "name": "三源事件池",
            "event_pool": "ep.three",
            "event_ids": ["ev.reach", "ev.relic"],
        },
        {
            "room": "room.inner.win",
            "weight": 2,
            "kind": "battle",
            "name": "林间伏击",
        },
        {
            "room": "room.inner.hold",
            "weight": 2,
            "kind": "battle",
            "name": "死守隘口",
        },
        {
            "room": "room.shop",
            "weight": 1,
            "kind": "shop",
            "name": "行商",
        },
    ]


def test_a_question_room_drawing_an_event_pool_lists_the_pending_event(registry) -> None:
    """M8 票 26：问号房抽中**事件池**的事件 ⇒ 当前房间的 ``events`` 要带出那一条。

    票 03 的读法：``event_pool`` 源抽中的是**裸** ``EventSpec``（没有内层房间），问号房
    自己又没有 ``event_pool`` ⇒ 载荷的 ``events`` 只按 ``room.event_pool`` 投影就是空数组，
    前端 ``scriptFaceEvent()`` 在 ``room.events`` 里按 ``spec.event_id`` 找不到，印出
    "房间里没有这次抽出的事件"（用户 2026-12-01 实机）。真源是 ``pending.spec.event_id``。
    """
    created = _from_create(registry, script_id="question_event")
    first = entered(registry, created["run_id"], "entry", created["revision"])[1]
    assert settled(registry, first["run_id"], first["revision"], purchases=[])[0] == 200
    board = entered(registry, first["run_id"], "unknown", first["revision"] + 1)[1]

    spec = board["pending"]["spec"]
    assert spec["kind"] == "event", "事件池源抽中的是裸事件 spec（票 03）"
    assert spec["event_id"] == "ev.village"
    room = next(node["room"] for node in board["nodes"] if node["id"] == "unknown")
    assert room["kind"] == "unknown"
    assert [event["id"] for event in room["events"]] == [spec["event_id"]], (
        "问号房自己的 events 要含 pending 抽中的那一条（否则事件面画不出来）"
    )
    drawn = room["events"][0]
    assert drawn["text"] == "村民捧出铜钱。"
    assert [option["text"] for option in drawn["options"]] == [
        "收下",
        "帮他们修寨",
        "重金修缮",
    ]


def test_a_room_source_question_room_keeps_its_events_on_the_inner_room(registry) -> None:
    """票 26 的回归钉子：v1 房间源（揭晓成事件房）行为不变——事件来自内层房间、不重复加。"""
    created = _from_create(registry, script_id="reveal")
    first = entered(registry, created["run_id"], "entry", created["revision"])[1]
    assert settled(registry, first["run_id"], first["revision"], purchases=[])[0] == 200
    board = entered(registry, first["run_id"], "unknown", first["revision"] + 1)[1]

    assert board["pending"]["spec"]["kind"] == "unknown"
    room = next(node["room"] for node in board["nodes"] if node["id"] == "unknown")
    assert room["events"] == [], "揭晓成内层房间的问号房自己不带事件"
    revealed = room["revealed"]
    assert revealed["kind"] == "event"
    assert [event["id"] for event in revealed["events"]] == ["ev.village", "ev.ambush"]


def test_an_event_room_still_lists_the_whole_pool_once(registry) -> None:
    """票 26 的回归钉子：事件房的 ``events`` 依旧是整池、抽中的那一条只出现一次。"""
    created = _from_create(registry, script_id="question_event")
    first = entered(registry, created["run_id"], "entry", created["revision"])[1]
    assert settled(registry, first["run_id"], first["revision"], purchases=[])[0] == 200
    board = entered(registry, first["run_id"], "event", first["revision"] + 1)[1]

    spec = board["pending"]["spec"]
    assert spec["kind"] == "event"
    room = next(node["room"] for node in board["nodes"] if node["id"] == "event")
    assert room["kind"] == "event"
    assert [event["id"] for event in room["events"]] == ["ev.village", "ev.ambush"], (
        "事件房列整池，抽中的那一条不另加一份"
    )
    assert [event["id"] for event in room["events"]].count(spec["event_id"]) == 1


# ---------------------------------------------------------------------------
# M8 票 27：事件面「彻查」——7 种房间 / pending 形状一条表驱动
# ---------------------------------------------------------------------------

FACE_AUDIT_SHAPES = (
    ("1 事件房 + event_pool（整池）", "event_room_pool"),
    ("2 事件房 + 单个 event", "event_room_single"),
    ("3 问号房 + 房间源（揭晓成事件房）", "question_room_source"),
    ("4 问号房 + 事件池源", "question_event_pool"),
    ("5 问号房 + 大节默认池（事件池源）", "question_layer_default"),
    ("6 事件内战斗打赢、回事件收尾", "event_battle_win"),
    ("7 事件 → 转化台之后「取消」回看", "event_convert"),
)
"""票面表格的 7 种形状：``(人读的标签, 进料代号)``；每条都要过同一组断言。"""

_ALL_EVENT_IDS = (
    "ev.village",
    "ev.ambush",
    "ev.reach",
    "ev.relic",
    "ev.fight",
    "ev.merchant",
)
"""这个库里的全部事件 id（``forbidden`` 的补集从这里取：不在应列集合里的都不许出现）。"""


def _room_of(board: dict, node_id: str) -> dict:
    """待结算/进过的那个节点在载荷里的房间面（前端 ``scriptLoadoutRoom`` 读的就是它）。"""
    return next(node["room"] for node in board["nodes"] if node["id"] == node_id)


def _enter_after_entry(registry, script_id: str, node_id: str) -> tuple[str, dict]:
    """进 ``entry``（商店）结算掉，再进 ``node_id``：返回 ``(run_id, 那一拍的棋盘体)``。"""
    created = _from_create(registry, script_id=script_id)
    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    done = settled(registry, entry["run_id"], entry["revision"], purchases=[])[1]
    board = entered(registry, entry["run_id"], node_id, done["board"]["revision"])[1]
    return created["run_id"], board


def _face_audit_case(
    registry, shape: str
) -> tuple[dict, dict, str, list[str], list[str]]:
    """跑完一种形状的进料，返回 ``(棋盘, 事件面读的房间, 该显示的事件 id, 应列 ids, 禁列 ids)``。

    ``drawn`` 一律取**前端真会读的那个字段**（``pending.spec.event_id`` / 揭晓内层的
    ``revealed.spec.event_id``），不是测试自己另算一份——这样断言的是"读取方读得到"。
    """
    if shape == "event_room_pool":
        # ``question_event`` 的第二个节点就是 ``room.event``（``ep.one`` 整池两条）。
        _, board = _enter_after_entry(registry, "question_event", "event")
        return (
            board,
            _room_of(board, "event"),
            board["pending"]["spec"]["event_id"],
            ["ev.village", "ev.ambush"],
            ["ev.reach", "ev.relic", "ev.fight", "ev.merchant"],
        )
    if shape == "event_room_single":
        _, board = _enter_after_entry(registry, "face_event", "merchant")
        drawn = board["pending"]["spec"]["event_id"]
        return (
            board,
            _room_of(board, "merchant"),
            drawn,
            ["ev.merchant"],
            ["ev.village", "ev.ambush", "ev.reach", "ev.relic", "ev.fight"],
        )
    if shape == "question_room_source":
        created = _from_create(registry, script_id="reveal")
        first = entered(registry, created["run_id"], "entry", created["revision"])[1]
        done = settled(registry, first["run_id"], first["revision"], purchases=[])[1]
        board = entered(
            registry, first["run_id"], "unknown", done["board"]["revision"]
        )[1]
        spec = board["pending"]["spec"]
        assert spec["kind"] == "unknown"
        return (
            board,
            _room_of(board, "unknown")["revealed"],
            spec["revealed"]["spec"]["event_id"],
            ["ev.village", "ev.ambush"],
            ["ev.reach", "ev.relic", "ev.fight", "ev.merchant"],
        )
    if shape in ("question_event_pool", "question_layer_default"):
        script_id = "face_question" if shape == "question_event_pool" else "face_default"
        _, board = _enter_after_entry(registry, script_id, "unknown")
        drawn = board["pending"]["spec"]["event_id"]
        other = "ev.ambush" if drawn == "ev.village" else "ev.village"
        return (
            board,
            _room_of(board, "unknown"),
            drawn,
            [drawn],
            [other, "ev.reach", "ev.relic", "ev.fight", "ev.merchant"],
        )
    if shape == "event_battle_win":
        created = _from_create(registry, script_id="fight")
        entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
        started = settled(registry, entry["run_id"], entry["revision"], option=0)[1]
        # 中间态（pending = 那场战斗）：事件房自己的 events 也要带着这条事件（回看面的底）。
        assert [event["id"] for event in _room_of(started["board"], "entry")["events"]] == [
            "ev.fight"
        ], "事件内战斗进行中，事件房的事件仍在"
        session = registry.get(started["board"]["session_id"])
        drive_to_the_end(session)
        done = settled(
            registry,
            entry["run_id"],
            started["board"]["revision"],
            session_id=started["board"]["session_id"],
            picks=[],
        )[1]
        assert done["board"]["pending"] is None, "打赢 ⇒ 回事件收尾并走完节点（票 12）"
        return (
            done["board"],
            _room_of(done["board"], "entry"),
            "ev.fight",
            ["ev.fight"],
            ["ev.village", "ev.ambush", "ev.reach", "ev.relic", "ev.merchant"],
        )
    assert shape == "event_convert", shape
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    assert board["pending"]["spec"]["event_id"] == "ev.merchant", "前置：抽中的是神秘商人"
    opened = settled(registry, run_id, board["revision"], option=1)[1]["board"]
    spec = opened["pending"]["spec"]
    assert spec["kind"] == "convert", "选项 1 是 open_convert ⇒ 同一个节点的第二拍"
    return (
        opened,
        _room_of(opened, "merchant"),
        spec["event_id"],
        ["ev.merchant"],
        ["ev.village", "ev.ambush", "ev.reach", "ev.relic", "ev.fight"],
    )


@pytest.mark.parametrize(("label", "shape"), FACE_AUDIT_SHAPES)
def test_every_pending_shape_puts_the_event_its_face_reads_on_that_room(
    registry, label: str, shape: str
) -> None:
    """M8 票 27：事件面在 ``room.events`` 里按 event_id 找那条事件——7 种形状一个都不能丢。

    每条形状都断言三件事：**不丢**（前端会读的那个 ``event_id`` 在房间里）、**不多**
    （该房间只列它自己的 / 这一拍的事件，``ids == expected``）、**不漏**（其余事件
    ——包括同一池里没抽中的那条——一条都不出现）。以后新增房间 / pending 形状时，这里
    先红，不再靠人记得"去查一遍所有房间"。
    """
    board, room, drawn, expected, forbidden = _face_audit_case(registry, shape)
    ids = [event["id"] for event in room["events"]]

    assert drawn in ids, f"{label}：事件面要显示 {drawn!r}，房间 events 里却没有"
    assert ids == expected, f"{label}：房间 events = {ids}，应恰好是 {expected}"
    assert ids.count(drawn) == 1, f"{label}：抽中的那条只出现一次（并集要去重）"
    for event_id in forbidden:
        assert event_id not in ids, f"{label}：{event_id!r} 不该出现在这个房间"
    assert set(ids) <= set(_ALL_EVENT_IDS)
    # 事件全文 / 选项也要随载荷带出（前端只印，不猜文案）。
    shown = next(event for event in room["events"] if event["id"] == drawn)
    assert shown["text"], f"{label}：事件正文没下发"


def test_the_mystery_merchant_room_draws_the_event_its_option_list_needs(registry) -> None:
    """用户 2026-12-01 实机：「神秘商人：房间里没有这次抽出的事件」。

    神秘商人 = 事件房 + **单个** ``event``（票 19 的写法）。旧 ``_room`` 只按
    ``room.event_pool`` 投影 ⇒ ``events`` 是空数组，前端 ``scriptFaceEvent()`` 在空列表里
    找不到 ``pending.spec.event_id``，于是印出"房间里没有这次抽出的事件"。
    """
    _, board = _enter_after_entry(registry, "face_event", "merchant")
    spec = board["pending"]["spec"]
    assert (spec["kind"], spec["event_id"]) == ("event", "ev.merchant")

    room = _room_of(board, "merchant")
    assert [event["id"] for event in room["events"]] == ["ev.merchant"]
    merchant = room["events"][0]
    assert merchant["name"] == "神秘商人"
    assert merchant["text"] == "一个挑着担子的商人拦住去路，担子里的东西看不清。"
    assert [option["text"] for option in merchant["options"]] == [
        "离开",
        "打开转化台",
        "挑一条技能",
    ]


def test_opening_the_convert_face_keeps_the_event_on_the_spec_and_the_save(
    registry, runs_dir: Path
) -> None:
    """M8 票 27 形状 7：转化台开着时「取消」回看只靠服务端记着的那条事件。

    开台之后 ``pending.spec`` 已是 ``ConvertSpec``（票 06）：事件 id 只活在前端本地态
    ``loot.lastEventId`` 的旧写法在**刷新 / 续档**之后回看不了。故 ``event_id`` 要
    （1）进 ``pending.spec``（前端回看面首选它）、（2）真的写进存档（读盘核，不信回包）。
    """
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    assert board["pending"]["spec"]["event_id"] == "ev.merchant"

    opened = settled(registry, run_id, board["revision"], option=1)[1]["board"]

    spec = opened["pending"]["spec"]
    assert spec["kind"] == "convert"
    assert spec["event_id"] == "ev.merchant", "打开转化台的那条事件要进 spec（刷新后回看靠它）"
    room = _room_of(opened, "merchant")
    assert [event["id"] for event in room["events"]] == ["ev.merchant"], (
        "房间自己的单条事件与这一拍的事件并集后只出现一次"
    )
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["run"]["pending"]["spec"]["event_id"] == "ev.merchant", (
        "字段要真的落盘：续档 / 刷新之后前端拿到的就是这份"
    )


def test_settling_the_convert_face_with_abandon_completes_the_node_and_takes_nothing(
    registry, runs_dir: Path
) -> None:
    """M8 票 36：转化台的「放弃」= ``POST …/settle {abandon: true}`` ⇒ 200、节点走完。

    用户 2026-12-03 实机裁定 A（引擎加一条出口）：开了台不想换、或背包凑不出三条有势力的
    技能，也要出得去。什么也没换 ⇒ 背包逐格相同、铜钱不变、事件里没有 ``converted``；
    节点照常走完（``completed`` + 房间 ``on_clear`` + 大节推进），与"投完三条"同一条收尾路。
    """
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    opened = settled(registry, run_id, board["revision"], option=1)[1]["board"]
    assert opened["pending"]["spec"]["kind"] == "convert"

    status, body = settled(registry, run_id, opened["revision"], abandon=True)

    assert status == 200, body
    final = body["board"]
    assert final["pending"] is None, "放弃要把节点走完，不是把台子关在这儿"
    assert final["run"]["node_status"]["fe1/merchant"] == "completed"
    assert final["run"]["backpack"]["slots"] == opened["run"]["backpack"]["slots"], (
        "投入前后的格子逐格相同：一条都没拿走"
    )
    assert final["run"]["coins"] == opened["run"]["coins"], "放弃免费"
    assert body["events"] == [], "放弃这一拍没有账要记（不发 SkillsConverted）"
    assert final["available_next"] == ["exit"]
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["run"]["pending"] is None, "走完的节点要真的落盘（刷新 / 续档看到的就是这份）"


def test_abandon_on_another_rooms_settle_carries_the_engines_own_400(registry) -> None:
    """``abandon`` 只属于转化台：打到事件房 ⇒ 400，且是**引擎那句原话**（rule_id / loc）。

    网页层只透传，不复写"哪些房间认 abandon"这条判据（见 ``_settle_order``）——所以这里
    断言的是引擎的规则号与 ``loc``，不是一句网页层自己拼的话。
    """
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    assert board["pending"]["spec"]["kind"] == "event"

    status, body = settled(registry, run_id, board["revision"], abandon=True)

    assert status == 400, body
    assert body["rule_id"] == "script.settle.abandon_unsupported"
    assert body["loc"] == "event"
    assert "abandon 只属于转化台" in body["error"]


def test_a_non_boolean_abandon_is_read_as_not_given(registry) -> None:
    """``abandon`` 只认 JSON 布尔（``true``）：写成字符串 ``"true"`` ⇒ **当没给**。

    于是这一拍按"没放弃"结算：转化台没给够三条就走既有的 ``convert_pick_count`` 原话，
    而不是网页层另造一句"abandon 必须是布尔"（票面 Q2：一个字段一个意思，别的房间不受影响）。
    """
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    opened = settled(registry, run_id, board["revision"], option=1)[1]["board"]

    status, body = settled(registry, run_id, opened["revision"], abandon="true")

    assert status == 400, body
    assert body["rule_id"] == "script.settle.convert_pick_count"
    assert "3" in body["error"], "既有那句原话（收到 0 条）"


def test_abandon_on_a_battle_settle_is_a_400_and_keeps_the_session(
    registry, runs_dir: Path
) -> None:
    """战斗节点同样只是透传：引擎判红 ⇒ 400，这一场战斗**不作废**（还能照常结算）。

    ``_settle_order`` 的两条分支都填 ``abandon``，故"只有转化台认它"这一条判据在战斗这条
    路上也落在引擎手里（网页层不复制，也不静默吞掉一个写错的字段）。
    """
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)

    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
        abandon=True,
    )

    assert status == 400, body
    assert body["rule_id"] == "script.settle.abandon_unsupported"
    assert body["loc"] == "battle"
    assert registry.get(entered_body["session_id"]) is session, (
        "判红不动这一场：句柄还在，客户端可以照常再发一次正常结算"
    )
    assert not list(runs_dir.glob("*.meta.json")), "判红也不落录像（这一场还没结算）"


def test_a_v1_single_source_question_pool_keeps_its_old_row_shape(registry) -> None:
    """票 24 的回归钉子：v1 单源（``source`` 缺省 = ``room``）的行一个键都不多、不改名。"""
    board = _board_of(registry, script_id="reveal")
    room = next(node["room"] for node in board["nodes"] if node["id"] == "unknown")
    assert room["pool"] == [
        {"room": "room.event", "weight": 1, "kind": "event", "name": "村庄"}
    ]


def test_a_question_entry_pointing_at_a_deleted_event_pool_reads_as_a_row(
    registry, monkeypatch
) -> None:
    """池被删了 ⇒ 200 + 一行可读说明，不把过期快照变成 500（票 24 的防线条）。

    这种快照过不了存档校验（``script_library.unknown_event_pool``）：正常读档会先判
    ``broken``，所以编辑期已经拦住了。运行期只剩"快照比库旧/被手改"这一种可能，
    本用例在**读档那一缝**注入那份过期快照，再走真端点——投影这一层不该抛。
    """
    created = _from_create(registry, script_id="three")
    view = registry.script.save_view()
    assert view.save is not None
    snapshot = view.save.script_snapshot
    stale_snapshot = snapshot.model_copy(
        update={
            "event_pools": tuple(
                pool for pool in snapshot.event_pools if pool.id != "ep.three"
            )
        }
    )
    stale = replace(
        view,
        save=view.save.model_copy(update={"script_snapshot": stale_snapshot}),
    )
    monkeypatch.setattr(registry.script, "save_view", lambda: stale)

    status, board = call(registry, "GET", f"/api/script-runs/{created['run_id']}")

    assert status == 200, board
    room = next(node["room"] for node in board["nodes"] if node["id"] == "unknown")
    row = room["pool"][0]
    assert row["room"] is None
    assert row["weight"] == 7
    assert row["kind"] == "event_pool"
    assert row["event_pool"] == "ep.three"
    assert row["name"] == "（引用不存在的事件池 ep.three）", row["name"]
    assert row["event_ids"] == []
    # 其余两源照旧投影：一条坏引用不拖垮整张棋盘。
    assert [item["room"] for item in room["pool"][1:]] == [
        "room.inner.win",
        "room.inner.hold",
        "room.shop",
    ]


def test_the_catalog_price_reads_the_frozen_table_not_the_local_preset(
    registry, runs_dir: Path
) -> None:
    """价读**档内**冻结表：建完档再改本地预设（把那条抬成传说）⇒ 本轮价格不动。

    新的一轮（按本地预设建）价格才是 30——两半都要断，否则"一直发 3"也能绿。
    """
    base = load_skill_values()
    slots: list[str | None] = [None] * 24
    slots[0] = script_mode.SKILL_A
    frozen = _catalog_board(registry, slots=slots)
    assert frozen["catalog"][script_mode.SKILL_A]["price"] == 3

    save_skill_value_preset(
        slot=0,
        preset=SkillValuePreset(
            skills={script_mode.SKILL_A: SkillValueOverride(rarity=Rarity.LEGENDARY)}
        ),
        path=runs_dir / "skill-value-presets.json",
        base=base,
    )
    still = call(
        registry, "GET", f"/api/script-runs/{frozen['run_id']}"
    )[1]
    assert still["catalog"][script_mode.SKILL_A]["price"] == 3, (
        "档内价值表冻结（票 04 §6）：本地预设只影响新的一轮"
    )
    assert still["catalog"][script_mode.SKILL_A]["rarity"] == "common"

    # 删档（解锁）后新开一轮 ⇒ 按本地预设：传说 30。
    assert call(
        registry, "DELETE", f"/api/script-save?expected_revision={still['revision']}"
    )[0] == 200
    fresh_slots: list[str | None] = [None] * 24
    fresh_slots[0] = script_mode.SKILL_A
    fresh = _catalog_board(registry, slots=fresh_slots)
    assert fresh["catalog"][script_mode.SKILL_A]["price"] == 30
    assert fresh["catalog"][script_mode.SKILL_A]["rarity"] == "legendary"


def test_the_run_keeps_its_own_snapshot_when_the_library_changes(registry, runs_dir: Path) -> None:
    """快照自足：run 进行中改用户库，棋盘与后续节点内容不变（票 03 §7 / 票 04 §7.9）。"""
    created = _from_create(registry)
    _, before = call(registry, "GET", f"/api/script-runs/{created['run_id']}")
    rewritten = library()
    rewritten = rewritten.model_copy(
        update={"scripts": tuple(script for script in rewritten.scripts if script.id != "probe")}
    )
    (runs_dir / "script-library.json").write_text(
        json.dumps(rewritten.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8"
    )

    status, after = call(registry, "GET", f"/api/script-runs/{created['run_id']}")

    assert status == 200, after
    assert after["nodes"] == before["nodes"] and after["edges"] == before["edges"]
    assert after["script"]["name"] == "探针剧本", "本轮读的是档内快照，不是用户库"


def test_the_session_id_never_enters_the_save(registry, runs_dir: Path) -> None:
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    assert entered_body["session_id"]

    text = save_path(runs_dir).read_text(encoding="utf-8")
    assert entered_body["session_id"] not in text, "会话 id 只是内存句柄（重启从 s1 编号）"


def test_an_unknown_run_id_is_a_404_on_every_run_endpoint(registry) -> None:
    assert call(registry, "GET", "/api/script-runs/123-9")[0] == 404
    assert call(registry, "POST", "/api/script-runs/123-9/resume", {})[0] == 404
    assert call(registry, "POST", "/api/script-runs/123-9/suspend", {})[0] == 404
    assert settled(registry, "123-9", 0)[0] == 404
    assert entered(registry, "123-9", "event", 0)[0] == 404
    assert (
        call(
            registry,
            "PUT",
            "/api/script-runs/123-9/backpack",
            {"expected_revision": 0, "slots": [None] * 24},
        )[0]
        == 404
    )


# ---------------------------------------------------------------------------
# C. 进入节点：S_enter + 不重抽 + 409
# ---------------------------------------------------------------------------


def test_entering_a_node_writes_s_enter_and_returns_the_materialised_face(registry) -> None:
    created = _from_create(registry)
    status, body = entered(registry, created["run_id"], "event", created["revision"])

    assert status == 200, body
    assert body["revision"] == 1
    assert body["pending"]["node_id"] == "w1/event"
    assert body["pending"]["spec"]["kind"] == "event"
    assert body["pending"]["spec"]["event_id"] == "ev.village", "单事件池：抽到的就是它"
    assert body["available_next"] == [], "节点内没有下一步可选"
    assert body["session_id"] is None, "非战斗房不起会话"
    assert call(registry, "GET", "/api/script-save")[1]["revision"] == 1


def test_entering_the_same_node_again_never_redraws(registry, runs_dir: Path) -> None:
    created = _from_create(registry)
    first = entered(registry, created["run_id"], "event", created["revision"])[1]
    before = save_path(runs_dir).read_bytes()

    status, second = entered(registry, created["run_id"], "event", first["revision"])

    assert status == 200, second
    assert second["pending"]["spec"] == first["pending"]["spec"]
    assert second["revision"] == first["revision"], "内容没变 ⇒ 跳过写、不 +1"
    assert save_path(runs_dir).read_bytes() == before


def test_entering_an_unreachable_node_is_a_400_and_changes_nothing(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    before = save_path(runs_dir).read_bytes()

    status, body = entered(registry, created["run_id"], "exit", created["revision"])

    assert status == 400, body
    assert body["rule_id"] == "script.enter.unreachable_node"
    assert "win" in body["error"]
    assert save_path(runs_dir).read_bytes() == before, "写失败 ⇒ 不起会话、不留半个节点"


def test_a_stale_revision_is_a_409_and_the_file_stays_untouched(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", created["revision"])[0] == 200
    before = save_path(runs_dir).read_bytes()

    status, conflict = call(
        registry,
        "POST",
        f"/api/script-runs/{created['run_id']}/nodes/event",
        {"expected_revision": 0},
    )

    assert status == 409, conflict
    assert conflict["revision"] == 1
    assert conflict["summary"]["settled_nodes"] == 0
    assert save_path(runs_dir).read_bytes() == before, "409 不写文件"

    status, retried = entered(registry, created["run_id"], "event", 1)
    assert status == 200 and retried["revision"] == 1


# ---------------------------------------------------------------------------
# D. 结算：S_done / 删档三路 / 胜负由服务端判
# ---------------------------------------------------------------------------


def test_settling_an_event_node_writes_s_done_and_returns_to_the_board(registry) -> None:
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "event", created["revision"])[1]

    status, body = settled(registry, created["run_id"], entered_body["revision"], option=0)

    assert status == 200, body
    assert body["outcome"] == "continue"
    assert body["board"]["pending"] is None
    assert body["board"]["run"]["coins"] == 2, "ev.village 的「收下」+2 铜钱"
    assert body["board"]["run"]["node_status"] == {"w1/event": "completed"}
    assert body["board"]["run"]["flags"] == ["flag.event_done"], "房间 on_clear 的标签"
    assert body["board"]["available_next"] == ["exit"]
    assert body["save"]["status"] == "ok" and body["board"]["revision"] == 2


def test_a_pick_skill_option_returns_the_candidates_and_the_pick_completes_the_event(
    registry,
) -> None:
    """M8 票 30 的真端点：``pick_skill`` 回包带候选；选一条后节点推回事件收尾 / 完成。

    候选必须进棋盘载荷（前端画**战斗奖励那张**三选一卡要用它 + ``catalog`` 的目录行）；
    第二次 ``settle {picks:[id]}`` 才能续跑选项剩下的效果并完成节点。
    """
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    assert board["pending"]["spec"]["event_id"] == "ev.merchant"

    status, opened = settled(registry, run_id, board["revision"], option=2)

    assert status == 200, opened
    pick_board = opened["board"]
    spec = pick_board["pending"]["spec"]
    assert spec["kind"] == "pick", "三选一挂起：节点还在 pending 里（没结算）"
    assert (spec["node_room"], spec["event_id"], spec["option"]) == (
        "room.merchant",
        "ev.merchant",
        2,
    )
    candidates = spec["candidates"]
    assert 0 < len(candidates) <= 3, "三张候选（或池空时 0 张）"
    assert all(candidate in pick_board["catalog"] for candidate in candidates), (
        "候选的目录行也要下发：三选一卡的卡面数据"
    )
    # 事件面在挂起期间仍读得到那条事件（与转化台的同一条读法）。
    assert [event["id"] for event in _room_of(pick_board, "merchant")["events"]] == [
        "ev.merchant"
    ]

    status, done = settled(
        registry,
        run_id,
        pick_board["revision"],
        picks=[candidates[0]],
    )

    assert status == 200, done
    final = done["board"]
    assert final["pending"] is None, "选完回事件收尾"
    assert final["run"]["node_status"]["fe1/merchant"] == "completed"
    assert candidates[0] in final["run"]["backpack"]["slots"], "技能进背包"
    assert final["run"]["coins"] == 3, "pick 之后的 +3 铜钱在第二次结算里续跑"
    assert [event["kind"] for event in done["events"]] == ["pick", "coins"], (
        "三选一的结果 → 选项剩余效果（这个房间没有 on_clear 标签）"
    )
    assert done["events"][0]["chosen"] == candidates[0]
    assert final["available_next"] == ["exit"]


def test_two_pick_skills_in_one_option_chain_through_the_real_endpoints(
    tmp_path: Path,
) -> None:
    """ADR-044 真端点：一个选项连写两条 ``pick_skill`` ⇒ 两次 settle 各弹一张卡。

    第二次回包的 ``PickSpec.round`` 是 1（同一节点第 2 抽，不与第 1 抽共用随机），候选里没有
    刚拿到的那条；第二次 settle 才把节点走完。用户的「百般武艺」就是这个形状。
    """
    from sgs_web.serve import GameRegistry

    base = library()
    event = next(item for item in base.events if item.id == "ev.merchant")
    options = tuple(
        option.model_copy(
            update={
                "effects": (
                    PickSkillEffect(kind="pick_skill"),
                    PickSkillEffect(kind="pick_skill"),
                    CoinsEffect(kind="coins", amount=3),
                )
            }
        )
        if index == 2
        else option
        for index, option in enumerate(event.options)
    )
    chained = event.model_copy(update={"options": options})
    patched = base.model_copy(
        update={
            "events": tuple(
                chained if item.id == event.id else item for item in base.events
            )
        }
    )
    directory = tmp_path / "runs"
    directory.mkdir()
    (directory / "script-library.json").write_text(
        json.dumps(patched.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8"
    )
    registry = GameRegistry(runs_dir=directory)

    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    status, opened = settled(registry, run_id, board["revision"], option=2)

    assert status == 200, opened
    first = opened["board"]["pending"]["spec"]
    assert first["kind"] == "pick" and first["round"] == 0
    first_candidates = first["candidates"]
    assert 0 < len(first_candidates) <= 3

    status, chained_board = settled(
        registry, run_id, opened["board"]["revision"], picks=[first_candidates[0]]
    )

    assert status == 200, chained_board
    spec = chained_board["board"]["pending"]["spec"]
    assert spec["kind"] == "pick", "还有第二条 pick_skill：节点仍在 pending 里"
    assert spec["round"] == 1, "本节点第 2 抽"
    assert first_candidates[0] not in spec["candidates"], "刚拿到的那条不再被抽出来"
    assert [event["kind"] for event in chained_board["events"]] == ["pick"], (
        "第一抽只报它自己那一条（第二条 pick 与尾巴都还没执行）"
    )

    status, done = settled(
        registry, run_id, chained_board["board"]["revision"], picks=[spec["candidates"][0]]
    )

    assert status == 200, done
    final = done["board"]
    assert final["pending"] is None, "两抽走完 ⇒ 节点收尾"
    assert final["run"]["node_status"]["fe1/merchant"] == "completed"
    assert [event["kind"] for event in done["events"]] == ["pick", "coins"], (
        "第二抽 → 选项尾巴的 +3 铜钱"
    )


def test_the_board_ships_the_player_facing_copy_for_every_effect(registry) -> None:
    """ADR-044 / Q6=A：事件选项的每条后果在**真载荷**里都带服务端渲染的 `text`。

    判据走真实产出路径（`_room` → `_event` → 棋盘体）：每个 effect 都有 `text`，且**不等于**
    它的英文 `kind`——文案只有一份、住在服务端（名字 / 房名只有那一层拿得到）。
    """
    _run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    assert board["pending"]["spec"]["event_id"] == "ev.merchant"
    room = _room_of(board, "merchant")
    event = next(item for item in room["events"] if item["id"] == "ev.merchant")

    texts = []
    for option in event["options"]:
        for effect in option["effects"]:
            assert effect.get("text"), f"每条后果都要有服务端文案：{effect}"
            assert effect["text"] != effect["kind"], (
                f"文案不许退回英文 kind：{effect}"
            )
            texts.append(effect["text"])

    assert "技能 3 选一" in texts, f"三选一那句按「技能 X 选一」写：{texts}"
    assert "打开转化台" in texts, texts


def test_upgrade_troop_keeps_its_hover_lines_and_the_pick_chip_names_the_rarity() -> None:
    """`effect_text`：升级兵的 chip 只写「升级兵」、细项逐行给；稀有度写进「（史诗）技能 3 选一」。

    悬浮框读的就是这些行（`data-effect-detail`），所以"一行一项"是这一层的输出约定。
    """
    from sgs.data import PickSkillEffect, Rarity, UpgradeTroopEffect
    from sgs_web.effect_text import effect_text

    library = script_mode.library()
    run = script_mode.run_state()

    text, details = effect_text(
        UpgradeTroopEffect(
            kind="upgrade_troop", d_hp_max=1, d_armor=-2, skills=(script_mode.SKILL_A,)
        ),
        library=library,
        run=run,
    )
    assert text == "升级兵", "chip 只留名字（细项进悬浮框）"
    assert details == ("体力上限 +1", "护甲 −2", "追加技能【仁德】"), (
        f"一行一项、空项不写、技能按中文名：{details}"
    )

    pick, pick_details = effect_text(
        PickSkillEffect(kind="pick_skill", count=3, rarity=Rarity.EPIC),
        library=library,
        run=run,
    )
    assert (pick, pick_details) == ("（史诗）技能 3 选一", ())
    plain, _ = effect_text(
        PickSkillEffect(kind="pick_skill", count=1), library=library, run=run
    )
    assert plain == "技能 1 选一", "不设稀有度就没有前缀；X 照写进句子"


def test_a_pick_skill_settle_refuses_a_pick_count_other_than_one(registry) -> None:
    """真端点也吃同一份校验：不选 / 多选 → 400 + 可读的 ``rule_id``。"""
    run_id, board = _enter_after_entry(registry, "face_event", "merchant")
    opened = settled(registry, run_id, board["revision"], option=2)[1]["board"]

    status, body = settled(registry, run_id, opened["revision"], picks=[])

    assert status == 400
    assert body["rule_id"] == "script.settle.pick_count"


def test_settling_a_battle_judges_the_outcome_from_the_record_stream(
    registry, runs_dir: Path
) -> None:
    """客户端自报的 ``won`` 不作数：胜负从这一局的 ``game_end`` 读。"""
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    assert entered_body["session_id"], "战斗节点要回会话 id"
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)
    assert session.engine.records[-1].kind == "game_end"

    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
        won=False,
        picks=[],
    )

    assert status == 200, body
    assert body["outcome"] == "continue", "服务端判胜 ⇒ 客户端的 won=False 被忽略"
    assert body["board"]["run"]["node_status"]["w1/win"] == "completed"
    assert [event["kind"] for event in body["events"]][:1] == ["coins"]
    assert body["events"][0]["reason"] == "rewards", "全队模板奖励累加（tpl.grunt +2）"
    with pytest.raises(KeyError):
        registry.get(entered_body["session_id"])
    assert len(list(runs_dir.glob("*.meta.json"))) == 1, "打完的战斗照常留一份录像"


def _troop_seat(session) -> int:
    """兵座的下标 = 座位表**最后一个**（``compile_battle`` 把它追加在所有座位之后）。"""
    seats = session.rule_config.pve.seats
    assert seats[-1].name == "兵", "兵座追加在座位表末尾（spec §7 / compile_battle）"
    return len(seats) - 1


def test_a_fallen_troop_seat_costs_the_troop_on_settle(registry) -> None:
    """兵阵亡接线（spec §7 / Q27）：服务端从这一场的**记录流**判兵座死没死。

    这条战斗（种子钉住）里兵座被打到 0 体力；结算时 ``SettleOrder.troop_seat_alive=False``
    ⇒ ``RunState.after_battle`` 扣 1 ⇒ count 0 ⇒ 兵消失（不保留一条 count == 0 的死兵）。
    判据取自记录流里该座位的 ``hp_change``，不是客户端自报、也不是界面的读数。
    """
    created = _from_create(registry)
    assert created["run"]["troop"]["count"] == 1, "前置：新局带 1 个兵"
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)

    assert _troop_seat(session) == len(session.rule_config.pve.seats) - 1
    assert session.engine.records[-1].side == "ally", "这一场是友方胜（种子钉住）"
    seat = _troop_seat(session)
    hp_changes = [
        record
        for record in session.records()
        if getattr(record, "delta_type", None) == "hp_change" and record.seat == seat
    ]
    assert [record.after for record in hp_changes] == [0], (
        "前置：记录流里兵座被打到 0（服务端读的就是这一条）"
    )

    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
        picks=[],
    )
    assert status == 200, body
    assert body["outcome"] == "continue", "赢下来的这一场照常继续（扣兵与胜负是两条账）"
    assert body["board"]["run"]["troop"] is None, "兵座阵亡 ⇒ count 1 → 0 ⇒ troop 置 None"


def test_a_surviving_troop_seat_keeps_the_troop(registry) -> None:
    """反向半：兵座没挨打（记录流里一条 ``hp_change`` 都没有）⇒ 不扣兵（``None`` 也不扣）。

    种子 = 27（script-batch-2 票 04 之后，剧本战斗固定 160 档 ⇒ 旧种子 9 这一场兵座会阵亡，
    反向半就没有载体了；27 在这一档下整场不碰兵座）。
    """
    created = _from_create(registry, seed=27)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)

    seat = _troop_seat(session)
    assert session.engine.state.players[seat].alive is True
    assert not [
        record
        for record in session.records()
        if getattr(record, "delta_type", None) == "hp_change" and record.seat == seat
    ], "前置：这一场兵座没掉过体力"

    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
        picks=[],
    )
    assert status == 200, body
    assert body["board"]["run"]["troop"] == {
        "count": 1,
        "hp_max": 1,
        "start_hand": 2,
        "armor": 0,
        "skills": [],
    }, "没阵亡 ⇒ 兵原样留着"


def test_an_event_battle_opens_a_session_and_resumes_the_event_on_a_win(registry) -> None:
    """事件内战斗（M8 票 12 的中间态；票 13 接线）：不新起一条并行的状态机。

    结算带 ``start_battle`` 的事件选项 ⇒ ``pending.spec`` 换成那场战斗（票 12 的中间态，仍
    ``kind == "battle"``），并**当场回 session_id**（与进战斗节点同一条 ``_start_battle``）；
    赢回来 ⇒ 交回事件续跑 ``remaining``、落事件房的 ``on_clear``、节点 completed。
    """
    created = _from_create(registry, script_id="fight")
    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    assert entry["pending"]["spec"]["event_id"] == "ev.fight", "前置：抽到的是转战斗的那条事件"

    status, started = settled(registry, created["run_id"], entry["revision"], option=0)
    assert status == 200, started
    assert started["events"] == [
        {"kind": "battle_started", "battle": "room.inner.win", "option": 0}
    ], "这一拍只报「从事件转进了战斗」，节点不结算"
    spec = started["board"]["pending"]["spec"]
    assert spec["kind"] == "battle", "「打」这一侧与房间战同形：网页层不为它分叉"
    assert (spec["node_room"], spec["battle"], spec["event_id"], spec["option"]) == (
        "room.event.fight",
        "room.inner.win",
        "ev.fight",
        0,
    ), "续跑点全填（回哪间事件房 / 打哪间战斗房 / 哪条事件的哪个选项）"
    assert [effect["kind"] for effect in spec["remaining"]] == ["coins"], (
        "start_battle 之后的那半截效果先不执行，等胜负（输则丢弃）"
    )
    session_id = started["board"]["session_id"]
    assert session_id, "事件内战斗也要起会话（否则网页层没法打这一场）"

    session = registry.get(session_id)
    drive_to_the_end(session)
    assert session.engine.records[-1].side == "ally", "这一场是友方胜（survive_rounds(1)）"

    status, done = settled(
        registry,
        created["run_id"],
        started["board"]["revision"],
        session_id=session_id,
        picks=[],
    )
    assert status == 200, done
    board = done["board"]
    assert board["pending"] is None, "赢回来 ⇒ 事件收尾，不留 pending"
    assert board["run"]["node_status"]["f1/entry"] == "completed"
    assert board["run"]["flags"] == ["flag.fight_done"], "事件房的 on_clear 照落"
    assert board["run"]["coins"] == 2 + 3, "模板奖励 +2，续跑的 remaining +3"
    assert board["available_next"] == ["exit"], "校验通过 ⇒ 同一节点走完，下一格是出口"
    with pytest.raises(KeyError):
        registry.get(session_id)


def test_the_event_battle_replies_route_the_client_to_the_table_and_back_to_the_event_face(
    registry,
) -> None:
    """事件内战斗的两份回包就是客户端路线的**全部判据**（M8 票 16：前端不另存状态机）。

    - 事件选项的结算回包 `board.session_id` 非空（票 13 的当场起会话）⇒ 与进战斗节点
      **同一条** `scriptBattleEnter` 换到牌桌；
    - 打完那一拍的回包 `session_id` 为空、`pending` 不是战斗 ⇒ 结果弹窗的「回棋盘」落在
      事件面 / 棋盘，**不会**再长出一个「结算（三选一）」的房间战面（那条路只属于房间战）。

    这里只走真端点：客户端那两处分支按票面「不能断言的保持最小且显眼」处理，不在这里
    假装能模拟浏览器。
    """
    created = _from_create(registry, script_id="fight")
    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    status, started = settled(registry, created["run_id"], entry["revision"], option=0)
    assert status == 200, started
    opened = started["board"]
    assert opened["session_id"], "第一份回包必须带会话：客户端据此换牌桌"
    spec = opened["pending"]["spec"]
    assert spec["kind"] == "battle"
    assert spec["node_room"] == "room.event.fight", (
        "事件里的战斗只有这个字段与房间战不同（客户端按它选收尾那条路）"
    )

    session = registry.get(opened["session_id"])
    drive_to_the_end(session)
    status, done = settled(
        registry,
        created["run_id"],
        opened["revision"],
        session_id=opened["session_id"],
        picks=[],
    )
    assert status == 200, done
    board = done["board"]
    assert board["session_id"] is None, "打完回来的回包不再带会话：这一场已经从牌桌收走"
    assert board["pending"] is None or board["pending"]["spec"]["kind"] != "battle", (
        "回包停在事件面 / 棋盘，不是「待结算的房间战」"
    )
    assert board["run"]["node_status"]["f1/entry"] == "completed"


def _defeat(registry, board: dict, node_id: str) -> dict:
    """进 ``node_id``、把那一场打到敌军胜、再结算（胜负仍由服务端从记录流判）。

    ``won=True`` 是**故意**的客户端自报：服务端不看它（与票 04 §3.4 同一条纪律）。
    """
    entered_body = entered(registry, board["run_id"], node_id, board["revision"])[1]
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)
    end = session.engine.records[-1]
    assert end.kind == "game_end" and end.side == "enemy", f"{node_id}：这一场是敌军胜"
    status, body = settled(
        registry,
        board["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
        won=True,
        picks=[],
    )
    assert status == 200, body
    return body


def test_a_story_defeat_ends_the_run_and_deletes_both_files(
    registry, runs_dir: Path
) -> None:
    """M8 失败阶梯（ADR-033）：**这一条把 M7 的「剧情战败 = 整轮结束并删两份文件」改写掉**。

    剧情战败 ⇒ **只关掉那个节点** + 扣 ``min(20, coins // 2)`` + 士气 −2，存档仍在；
    精英战败的 −3 把士气打到 0 才整轮结束（``morale_loss``）并删两份文件。
    顺序钉死：关节点 → 扣钱 → 扣士气 → 判终局（spec §1）。

    函数名沿用 M7 那一版（票 06 / 票 11 的 ``## Answer`` 引用的就是这个名字）；
    它断的东西反过来：**战败本身不删档**，只有士气归零那一半才删。
    """
    created = _from_create(registry, script_id="ladder")
    event = entered(registry, created["run_id"], "event", created["revision"])[1]
    with_coins = settled(registry, created["run_id"], event["revision"], option=0)[1]
    assert with_coins["board"]["run"]["coins"] == 2, "前置：ev.village 的「收下」+2 铜钱"

    defeated = _defeat(registry, with_coins["board"], "story_lose")
    assert defeated["outcome"] == "continue", "剧情战败不再整轮结束（M8 阶梯）"
    assert defeated["events"] == [
        {"kind": "node_closed", "node_id": "k1/story_lose"},
        {"kind": "coins_lost", "amount": 1},
        {"kind": "morale", "amount": -2, "reason": "defeat"},
    ], "先关节点、再扣钱、再扣士气（每条都要落在事件序列里）"
    board = defeated["board"]
    assert board["run"]["node_status"] == {
        "k1/event": "completed",
        "k1/story_lose": "closed",
    }, "战败 = 那一格关闭（不可重打），不是整轮结束"
    assert (board["run"]["coins"], board["run"]["morale"]) == (1, 1)
    assert board["available_next"] == ["elite_lose"], "战败之后仍从战败节点往前走"
    assert board["save"]["status"] == "ok", "存档仍在"
    assert save_path(runs_dir).exists() and backup_path(runs_dir).exists(), (
        "只有士气归零 / Boss 败 / 无路才删档"
    )

    elite = _defeat(registry, board, "elite_lose")
    assert elite["outcome"] == "failed", "精英战 −3 ⇒ 士气 1 → 0 ⇒ 整轮结束（spec §5）"
    assert elite["events"] == [
        {"kind": "node_closed", "node_id": "k1/elite_lose"},
        # ``amount`` 记的是**实际**变化量（1 → 0，夹在 0 上；声明值是 -3）。
        {"kind": "morale", "amount": -1, "reason": "elite_defeat"},
        {"kind": "run_ended", "reason": "morale_loss"},
    ], "铜钱 1 // 2 = 0 ⇒ 没有扣钱那一条；士气归零追加终局"
    assert elite["board"] is None
    assert elite["save"]["status"] == "missing"
    assert not save_path(runs_dir).exists(), "士气归零 ⇒ 删主档"
    assert not backup_path(runs_dir).exists(), "连 .bak 一起删"
    assert call(registry, "GET", "/api/script-save")[1]["status"] == "missing"


def test_the_last_exit_node_clears_the_run_and_deletes_the_save(registry, runs_dir: Path) -> None:
    created = _from_create(registry, script_id="clearable")
    shop = entered(registry, created["run_id"], "shop", created["revision"])[1]
    assert shop["layer"]["id"] == "c1" and shop["pending"]["spec"]["kind"] == "shop"

    status, cleared = settled(registry, created["run_id"], shop["revision"], purchases=[])

    assert status == 200, cleared
    assert cleared["outcome"] == "cleared"
    assert cleared["board"] is None
    assert cleared["save"]["status"] == "missing"
    assert not save_path(runs_dir).exists()
    assert not backup_path(runs_dir).exists()
    assert call(registry, "GET", "/api/script-save")[1]["status"] == "missing"


# ---------------------------------------------------------------------------
# 剧本商店票 01：单件即时购买（POST …/purchase）
# ---------------------------------------------------------------------------


def purchased(registry, run_id: str, revision: int, item: str) -> tuple[int, dict]:
    return call(
        registry,
        "POST",
        f"/api/script-runs/{run_id}/purchase",
        {"expected_revision": revision, "item": item},
    )


def _shop_with_coins(registry) -> dict:
    """走到**买得起一件技能**的商店：事件内战斗 +3 文，打完进 ``exit`` 商店（``fight`` 剧本）。

    新局铜钱恒 0，而商店最便宜的一件是稀有度价（默认表 3）——所以走一条真实的挣钱路：
    ``ev.fight`` 的「迎战」带 ``start_battle`` + 3 文，打完照 ``remaining`` 续跑。
    """
    created = _from_create(registry, script_id="fight")
    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    started = settled(registry, entry["run_id"], entry["revision"], option=0)[1]
    session_id = started["board"]["session_id"]
    assert session_id, started
    drive_to_the_end(registry.get(session_id))
    done = settled(
        registry,
        entry["run_id"],
        started["board"]["revision"],
        session_id=session_id,
        picks=[],
    )[1]
    assert done["board"]["pending"] is None, "事件内战斗打完，事件续跑并走完"
    shop = entered(registry, entry["run_id"], "exit", done["board"]["revision"])[1]
    assert shop["pending"]["spec"]["kind"] == "shop"
    assert shop["run"]["coins"] >= 3, "至少买得起一件普通技能"
    return shop


def test_a_shop_item_is_bought_one_at_a_time_and_the_node_stays_pending(
    registry, runs_dir: Path
) -> None:
    """点一下立刻买：扣钱 / 入包，节点仍 ``pending``；第二件用回包的新 revision。

    「收摊」仍是既有的 ``settle``（空 ``purchases``）完成节点：``probe`` 剧本的 ``exit`` 商店
    后面还有第二节，所以收摊之后棋盘还在（``continue``），与整轮结束那条分开断言。
    """
    shop = _shop_with_coins(registry)
    stock = shop["pending"]["spec"]["stock"]
    skill = stock["skills"][0]
    price = shop["catalog"][skill]["price"]
    coins = shop["run"]["coins"]

    status, bought = purchased(registry, shop["run_id"], shop["revision"], skill)

    assert status == 200, bought
    assert bought["item"] == skill
    assert bought["board"]["run"]["coins"] == coins - price
    assert skill in bought["board"]["run"]["backpack"]["slots"]
    assert bought["board"]["pending"]["spec"]["kind"] == "shop", "节点仍在：可以接着买"
    assert bought["board"]["pending"]["spec"]["stock"] == stock, "库存不动（售完不补货）"
    assert bought["board"]["revision"] == bought["save"]["revision"] == shop["revision"] + 1
    assert [event["kind"] for event in bought["events"]] == ["coins_lost", "skills"]
    assert bought["events"][0]["amount"] == price
    assert bought["board"]["catalog"][skill]["price"] == price, "目录行照旧下发（前端不编价）"
    assert save_path(runs_dir).exists(), "购买是 S_enter 的中间态：不删档"

    relic = stock["relics"][0]
    status, again = purchased(
        registry, bought["run_id"], bought["board"]["revision"], relic
    )
    # 遗物 10 文 > 剩下的钱：服务端仍按钱不够拒（这里是护栏；前端会先按货担余额拦）。
    assert status == 400, again
    assert again["rule_id"] == "script.settle.not_enough_coins"

    status, done = settled(
        registry, bought["run_id"], bought["board"]["revision"], purchases=[]
    )
    assert status == 200, done
    # ``fight`` 剧本的出口商店就是最后一格：收摊 ⇒ 整轮通关、删档（与 ``clearable`` 同一条收尾）。
    assert done["outcome"] == "cleared" and done["board"] is None
    assert done["save"]["status"] == "missing"
    assert not save_path(runs_dir).exists()


def test_the_purchase_endpoint_checks_the_item_the_stock_and_the_revision(registry) -> None:
    created = _from_create(registry, script_id="clearable")
    shop = entered(registry, created["run_id"], "shop", created["revision"])[1]
    skill = shop["pending"]["spec"]["stock"]["skills"][0]

    status, body = purchased(registry, shop["run_id"], shop["revision"] - 1, skill)
    assert status == 409, body
    assert body["error"]

    for bad in (None, "", 3, []):
        status, body = call(
            registry,
            "POST",
            f"/api/script-runs/{shop['run_id']}/purchase",
            {"expected_revision": shop["revision"], "item": bad},
        )
        assert status == 400, (bad, body)

    status, body = purchased(
        registry, shop["run_id"], shop["revision"], "hero.nobody.no_such_skill"
    )
    assert status == 400, body
    assert body["rule_id"] == "script.settle.not_in_stock"

    status, body = purchased(registry, shop["run_id"], shop["revision"], skill)
    assert status == 400, body
    assert body["rule_id"] == "script.settle.not_enough_coins", (
        "新局 0 文：扣钱判据在引擎的账本里，网页层不预判"
    )

    status, body = purchased(registry, "nope-0", shop["revision"], skill)
    assert status == 404, body

    # 一次一件：多给的数组不是这一端点的形状（前端逐件串行发）。
    status, body = call(
        registry,
        "POST",
        f"/api/script-runs/{shop['run_id']}/purchase",
        {"expected_revision": shop["revision"], "items": [skill]},
    )
    assert status == 400, body


def test_settling_without_a_pending_node_or_an_unfinished_battle_is_a_400(registry) -> None:
    created = _from_create(registry)
    status, body = settled(registry, created["run_id"], 0)
    assert status == 400 and "pending" in body["error"].lower(), body

    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id=entered_body["session_id"],
    )
    assert status == 400, body
    assert "终局" in body["error"] or "结束" in body["error"]


def test_settling_with_an_unknown_session_is_a_404(registry) -> None:
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]

    status, body = settled(
        registry,
        created["run_id"],
        entered_body["revision"],
        session_id="s999",
    )

    assert status == 404, body


# ---------------------------------------------------------------------------
# E. 背包：立即写、幂等、形状护栏
# ---------------------------------------------------------------------------


def test_the_backpack_endpoint_writes_immediately_and_is_idempotent(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    slots = list(created["run"]["backpack"]["slots"])
    slots[0] = "hero.liubei.rende"
    slots[5] = "hero.guanyu.wusheng"

    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 0, "slots": slots},
    )
    assert status == 200, body
    assert body["revision"] == 1
    assert body["run"]["backpack"]["slots"] == slots
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["run"]["backpack"]["slots"] == slots, "立即写"

    status, again = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 1, "slots": slots, "equipped_slots": [0, 1, 2, 3]},
    )
    assert status == 200 and again["revision"] == 1, "同内容 ⇒ 不写真、不 +1"


def test_the_backpack_endpoint_writes_duplicates_and_keeps_them_editable(
    registry, runs_dir: Path
) -> None:
    """含重复技能的旧档 / 客户端状态仍可交换、移动、丢弃并立即落盘（票 06a）。"""
    created = _from_create(registry)
    duplicate = [None] * 24
    duplicate[0] = duplicate[1] = "hero.liubei.rende"
    duplicate[5] = "hero.guanyu.wusheng"

    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 0, "slots": duplicate},
    )
    assert status == 200, body
    assert body["revision"] == 1
    assert body["run"]["backpack"]["slots"] == duplicate
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["run"]["backpack"]["slots"] == duplicate, "含重复也立即落盘"

    status, again = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 1, "slots": duplicate, "equipped_slots": [0, 1, 2, 3]},
    )
    assert status == 200 and again["revision"] == 1, "重复状态下同内容 PUT 仍幂等"

    swapped = list(duplicate)
    swapped[1], swapped[5] = swapped[5], swapped[1]
    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 1, "slots": swapped},
    )
    assert status == 200 and body["revision"] == 2, body
    assert body["run"]["backpack"]["slots"] == swapped
    assert (
        json.loads(save_path(runs_dir).read_text(encoding="utf-8"))["run"]["backpack"][
            "slots"
        ]
        == swapped
    ), "交换含重复副本也立即落盘"

    moved = list(swapped)
    moved[9] = moved[5]
    moved[5] = None
    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 2, "slots": moved},
    )
    assert status == 200 and body["revision"] == 3, body
    assert body["run"]["backpack"]["slots"] == moved
    assert (
        json.loads(save_path(runs_dir).read_text(encoding="utf-8"))["run"]["backpack"][
            "slots"
        ]
        == moved
    ), "移动含重复副本也立即落盘"

    discarded = list(moved)
    discarded[9] = None
    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 3, "slots": discarded},
    )
    assert status == 200 and body["revision"] == 4, body
    assert body["run"]["backpack"]["slots"] == discarded
    assert (
        json.loads(save_path(runs_dir).read_text(encoding="utf-8"))["run"]["backpack"][
            "slots"
        ]
        == discarded
    ), "丢弃重复副本也立即落盘"


def test_the_backpack_endpoint_refuses_edits_inside_a_node(registry) -> None:
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "event", created["revision"])[1]
    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": entered_body["revision"], "slots": [None] * 24},
    )
    assert status == 400 and "节点" in body["error"], body


def test_the_backpack_endpoint_refuses_equipped_slots_that_are_not_the_front_four(
    registry,
) -> None:
    """出战槽恒为**前 4 格**（spec「24 格、其中前 4 格是出战槽」；票 35 收紧）。

    UI 从不移动出战槽（票 22 M7-22c），故服务端直接拒掉别的四格 / 换序：``equipped_skills``
    按 ``equipped_slots`` 的次序读出战技能，放行任意四格等于让写请求悄悄改技能的出战顺序。
    """
    created = _from_create(registry)
    slots = list(created["run"]["backpack"]["slots"])
    slots[0] = "hero.liubei.rende"

    for equipped in ([1, 2, 3, 4], [3, 2, 1, 0]):
        status, body = call(
            registry,
            "PUT",
            f"/api/script-runs/{created['run_id']}/backpack",
            {"expected_revision": 0, "slots": slots, "equipped_slots": equipped},
        )
        assert status == 400 and "出战槽" in body["error"], (equipped, status, body)
        assert json.loads(save_path(registry.runs_dir).read_text(encoding="utf-8"))[
            "run"
        ]["revision"] == 0, "被拒的写请求不改档"

    # 格子数不对（3 格）仍按模型既有的形状门拒（这里只判状态码，判据归 test_script_state）。
    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 0, "slots": slots, "equipped_slots": [0, 1, 2]},
    )
    assert status == 400, body

    status, body = call(
        registry,
        "PUT",
        f"/api/script-runs/{created['run_id']}/backpack",
        {"expected_revision": 0, "slots": slots, "equipped_slots": [0, 1, 2, 3]},
    )
    assert status == 200, body
    assert body["revision"] == 1 and body["run"]["backpack"]["equipped_slots"] == [0, 1, 2, 3]


# ---------------------------------------------------------------------------
# F. 退出即作废（suspend / 僵尸会话）
# ---------------------------------------------------------------------------


def test_suspending_inside_a_battle_abandons_the_session_without_a_replay(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    session = registry.get(entered_body["session_id"])
    session.timeouts = 0
    # 打到终局但**一次都没取增量**（还没落盘）：作废后它也不许再落盘。
    drive_to_the_end(session)
    assert session.finished and list(runs_dir.glob("*.meta.json")) == []
    before = save_path(runs_dir).read_bytes()

    status, body = call(
        registry, "POST", f"/api/script-runs/{created['run_id']}/suspend", {}
    )

    assert status == 200, body
    assert body["suspended"] is True
    assert save_path(runs_dir).read_bytes() == before, "suspend 不写档"
    # 旧会话：404 + 不再被推进（timeouts 不增长）。
    assert call(registry, "GET", f"/api/sessions/{entered_body['session_id']}")[0] == 404
    assert call(
        registry,
        "POST",
        f"/api/sessions/{entered_body['session_id']}/answer",
        {"action": {"kind": "pass", "answers_seq": 0}},
    )[0] == 404
    assert session.timeouts == 0
    # 被放弃的战斗不产生录像：迟到的 GET（另一标签 / 在途请求）也推不动它。
    assert registry.save_if_finished(session) is None
    assert list(runs_dir.glob("*.meta.json")) == []
    assert list(runs_dir.glob("*.jsonl")) == []


def test_suspending_on_the_board_is_a_no_op(registry, runs_dir: Path) -> None:
    created = _from_create(registry)
    before = save_path(runs_dir).read_bytes()

    status, body = call(
        registry, "POST", f"/api/script-runs/{created['run_id']}/suspend", {}
    )

    assert status == 200 and body["suspended"] is False
    assert save_path(runs_dir).read_bytes() == before
    assert registry.sessions == {}


def test_entering_a_battle_again_reuses_the_spec_and_replaces_the_zombie(registry) -> None:
    created = _from_create(registry)
    first = entered(registry, created["run_id"], "win", created["revision"])[1]
    second = entered(registry, created["run_id"], "win", first["revision"])[1]

    assert second["revision"] == first["revision"], "同一节点再进一次不重抽、不写档"
    assert second["pending"]["spec"] == first["pending"]["spec"]
    assert second["session_id"] != first["session_id"], "同一个 run 同时最多一个战斗会话"
    assert call(registry, "GET", f"/api/sessions/{first['session_id']}")[0] == 404
    assert call(registry, "GET", f"/api/sessions/{second['session_id']}")[0] == 200

    status, resumed = call(
        registry, "POST", f"/api/script-runs/{created['run_id']}/resume", {}
    )
    assert status == 200 and resumed["revision"] == second["revision"]
    assert call(registry, "GET", f"/api/sessions/{second['session_id']}")[0] == 404, (
        "「继续」也按 run_id 作废未结算的会话（同一 run 同时最多一个）"
    )


def test_a_finished_script_battle_replays_from_its_sidecar_meta(registry, runs_dir: Path) -> None:
    """打完的剧本战斗仍是一局普通录像：侧车 meta 里的 ``rule_config`` 够重建同一场。

    PvE 的座位表在 header 里（``rule_config.pve.seats``），侧车的 ``heroes`` 对 AI 座位
    恒为 ``None``——重建时两条路互斥，故 ``engine_from_meta`` 只走座位表这一条。
    """
    from sgs.engine import dump_journal
    from sgs_web.replay import list_runs, load_run, replay_journal

    created = _from_create(registry)
    entered_body = entered(registry, created["run_id"], "win", created["revision"])[1]
    session = registry.get(entered_body["session_id"])
    drive_to_the_end(session)
    assert registry.save_if_finished(session) is not None

    names = [entry["name"] for entry in list_runs(runs_dir)]
    assert len(names) == 1, "打完的战斗照常落一份录像"
    payload = load_run(runs_dir, names[0])
    assert payload["meta"]["rule_config"]["pve"]["seats"][1]["name"] == "黄巾力士"
    replayed = replay_journal(payload["meta"])
    assert dump_journal(replayed) == dump_journal(session.records())


# ---------------------------------------------------------------------------
# G. 放弃存档 / 恢复
# ---------------------------------------------------------------------------


def test_discarding_the_save_deletes_both_files_and_unlocks_the_value_table(
    registry, runs_dir: Path
) -> None:
    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", created["revision"])[0] == 200
    assert save_path(runs_dir).exists() and backup_path(runs_dir).exists()
    assert call(registry, "GET", "/api/script-save")[1]["value_table_locked"] is True

    status, body = call(registry, "DELETE", "/api/script-save?expected_revision=1")

    assert status == 200, body
    assert body["save"]["status"] == "missing"
    assert not save_path(runs_dir).exists() and not backup_path(runs_dir).exists()
    assert call(registry, "GET", "/api/script-save")[1]["status"] == "missing"
    assert call(registry, "GET", "/api/script-save")[1]["value_table_locked"] is False


def test_discarding_refuses_a_stale_revision_and_a_missing_save(
    registry, runs_dir: Path
) -> None:
    assert call(registry, "DELETE", "/api/script-save")[0] == 404

    created = _from_create(registry)
    assert entered(registry, created["run_id"], "event", created["revision"])[0] == 200
    before = save_path(runs_dir).read_bytes()

    status, conflict = call(registry, "DELETE", "/api/script-save?expected_revision=0")
    assert status == 409, conflict
    assert conflict["revision"] == 1
    assert save_path(runs_dir).read_bytes() == before


def test_a_broken_save_can_still_be_discarded(registry, runs_dir: Path) -> None:
    _from_create(registry)
    save_path(runs_dir).write_text("{ not json", encoding="utf-8")

    status, body = call(registry, "DELETE", "/api/script-save")

    assert status == 200, body
    assert body["save"]["status"] == "missing"
    assert not save_path(runs_dir).exists()


def test_an_old_user_library_is_a_400_and_the_builtin_clone_recovers(
    registry, runs_dir: Path
) -> None:
    """spec §11 / 票 08 的出口：旧用户库（schema 1）**报错不静默**，且能一键克隆内置库重来。

    运行期读库是严格档：旧库的 400 点名库头版本那一格（``loc`` + 稳定 ``rule_id``）；
    ``POST /api/script-library/import-builtin`` 把只读内置库克隆成用户库（旧库连模型都建不出来，
    故这条出口不要 ``expected_revision``），之后新局照常可建。红字与按钮的版式归票 09；
    这一条只钉端点真的救得回来。
    """
    (runs_dir / "script-library.json").write_text(
        json.dumps(
            library()
            .model_copy(update={"script_schema_version": 1})
            .model_dump(mode="json"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    status, body = create(registry)
    assert status == 400, body
    assert "/script_schema_version" in body["error"], "红字要指到库头版本那一格（loc）"
    assert "version.unknown" in body["error"], "稳定 rule_id：日志 / 报 issue 用它"
    assert not save_path(runs_dir).exists(), "400 不落盘"

    status, recovered = call(
        registry, "POST", "/api/script-library/import-builtin", {}
    )
    assert status == 200, recovered
    assert recovered["library"]["script_schema_version"] == 2
    assert [script["id"] for script in recovered["library"]["scripts"]] == ["huangjin"]
    assert recovered["errors"] == []

    status, board = create(registry, script_id="huangjin")
    assert status == 200, board
    assert board["script"]["id"] == "huangjin"
    assert board["save"]["status"] == "ok"


# ---------------------------------------------------------------------------
# H. 锁表：有档时本地预设改了也不影响本轮；删档后按本地预设
# ---------------------------------------------------------------------------


def _disable_every_skill(runs_dir: Path) -> None:
    base = load_skill_values()
    save_skill_value_preset(
        slot=0,
        preset=SkillValuePreset(
            skills={
                skill_id: SkillValueOverride(enabled=False)
                for skill_id in base.enabled_skill_ids()
            }
        ),
        path=runs_dir / "skill-value-presets.json",
        base=base,
    )


def test_a_frozen_value_table_wins_over_the_local_preset(registry, runs_dir: Path) -> None:
    _disable_every_skill(runs_dir)
    created = _from_create(registry, script_id="clearable")
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert all(not row["enabled"] for row in saved["value_table"]["skills"].values())

    # 进入商店：库存现算自**档内**的 value_table ⇒ 一条可卖技能都没有。
    shop = entered(registry, created["run_id"], "shop", created["revision"])[1]
    assert shop["pending"]["spec"]["kind"] == "shop"
    assert shop["pending"]["spec"]["stock"]["skills"] == [], "档内表全禁用 ⇒ 商店无货"

    # 改本地预设（改成空 = 默认表），本轮不受影响。
    save_skill_value_preset(
        slot=0,
        preset=SkillValuePreset(),
        path=runs_dir / "skill-value-presets.json",
        base=load_skill_values(),
    )
    after = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert after["value_table"] == saved["value_table"], "档内价值表不随本地预设漂移"

    # 删档后按本地预设：新开一轮的表回到默认（全启用），商店有货。
    assert call(registry, "DELETE", f"/api/script-save?expected_revision={shop['revision']}")[0] == 200
    reopened = _from_create(registry, script_id="clearable", seed=SEED + 1)
    fresh = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert any(row["enabled"] for row in fresh["value_table"]["skills"].values())
    assert reopened["run_id"] == f"{SEED + 1}-1"
    restocked = entered(registry, reopened["run_id"], "shop", reopened["revision"])[1]
    assert restocked["pending"]["spec"]["stock"]["skills"], "本地预设恢复 ⇒ 商店有货"


# ---------------------------------------------------------------------------
# 技能目录端点（M7 票 01）：HTTP 形状 / 只读 / 未知路径照旧 404
# ---------------------------------------------------------------------------


def test_the_skill_catalog_endpoint_is_a_read_only_json_get(registry, runs_dir: Path) -> None:
    """`GET /api/skill-catalog` = 200 + `{"skills": [...]}`，且一个字节都不写盘。

    目录内容（条数 / 集合 / desc）归 ``tests/test_web_skill_catalog.py``；这里只钉
    **HTTP 形状**与"新增这一条路由没有把未知路径吞掉"：未知的剧本资源仍走 404。
    """
    before = sorted(path.name for path in runs_dir.iterdir())

    status, body = call(registry, "GET", "/api/skill-catalog")
    assert status == 200
    assert sorted(body) == ["non_hero_skill_names", "skills"], (
        "回包两个键：武将技能行 + 非武将技能显示名（M8 票 13；JSON 键序由序列化定）"
    )
    # 250 = 246 + yijiang-2011-chengong-masu 票 01 的两条（陈宫）+ 票 02 的两条（马谡）。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 254 → 255。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】/【明哲】⇒ 263 → 265；
    # 票 05：诸葛瑾【缓释】⇒ 265 → 266；票 02：谋诸葛瑾三条 ⇒ 266 → 269。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】/【激将】⇒ 269 → 271；
    # 票 03：【章武】收编 ⇒ 271 → 272。
    # yijiang-2012-zhonghui 票 01 / 02：钟会【权计】/【自立】/☆【排异】+ 界钟会三条 ⇒ 272 → 278。
    # bingshi-shi-zhonghui 票 12：势钟会【肆恣】/【挟志】/【迂难】/【克昌】⇒ 278 → 282。
    assert isinstance(body["skills"], list)  # 条数不写字面量（加将不返工）
    # 条数台账：背水批 238 → 242（陈武董袭 2 + 谋田豫 2），shiji-yan-shenjiangwei 票 01
    # 神姜维四条（星魂 / 天涛 / 神霈 / 回天）⇒ 242 → **246**。两条都是"上一轮只跑了
    # content / engine 档、web 档没跑到"留下的陈旧数，本轮对齐到实测。
    assert all(isinstance(row, dict) and row.get("id") for row in body["skills"])
    assert sorted(path.name for path in runs_dir.iterdir()) == before, "GET 不许写盘"
    assert not list(runs_dir.rglob("*.tmp")), "GET 不许留下临时文件"

    assert call(registry, "GET", "/api/script-library/no-such-table")[0] == 404, (
        "新增技能目录路由之后，未知路径仍必须是 404（不许变成兜底）"
    )


# ---------------------------------------------------------------------------
# I. 技能价值表编辑面（M7 票 02）：GET /api/script-values + POST …/preset
#    GET 的形状 / 槽位切换 / POST 只落差异 + active / 锁表 409 / 非法载荷 400。
# ---------------------------------------------------------------------------


def _value_table_body(payload: dict) -> dict:
    """GET 载荷 → POST 认的**全量生效表**（skills 逐条 enabled/rarity + relics 逐条 enabled）。"""
    return {
        "skills": {
            row["id"]: {"enabled": row["enabled"], "rarity": row["rarity"]}
            for row in payload["rows"]
        },
        "relics": {row["id"]: row["enabled"] for row in payload["relics"]},
    }


def _presets_path(runs_dir: Path) -> Path:
    return runs_dir / "skill-value-presets.json"


def test_the_values_endpoint_returns_the_merged_table_for_the_active_slot(
    registry, runs_dir: Path
) -> None:
    """GET 形状：5 槽摘要 + 308 行武将技能 + 7 条遗物 + 服务端价 / 权重常数。"""
    status, body = call(registry, "GET", "/api/script-values")

    assert status == 200
    assert body["slot_count"] == SKILL_VALUE_PRESET_SLOTS == 5
    assert body["active"] == 0
    assert body["locked"] is False
    assert [slot["index"] for slot in body["slots"]] == [0, 1, 2, 3, 4]
    assert [slot["differences"] for slot in body["slots"]] == [0] * 5
    assert [slot["active"] for slot in body["slots"]] == [True, False, False, False, False]

    base = load_skill_values()
    table = registry.script.value_table()
    # 条数台账：234 → 238（背水批 4 条）→ **242**（神姜维四条，shiji-yan-shenjiangwei 票 01）
    # → **244**（一将成名-2011·陈宫【明策】【智迟】，票 01）→ **246**（同包·马谡，票 02）。
    # 与上面技能目录同一个未同步点：上一轮只跑了 content / engine 档，web 档没跑到。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 250 → 251。
    # zhugejin-sp-mou 票 01：诸葛瑾两条 ⇒ 259 → 261；票 05：缓释 ⇒ 261 → 262。
    # mou-gong-zhi-mouliubei 票 01：谋刘备两条 ⇒ 265 → 267；票 03：【章武】⇒ 267 → 268。
    # yijiang-2012-zhonghui 票 01 / 02：钟会三条 + 界钟会三条 ⇒ 268 → 274。
    # bingshi-shi-zhonghui 票 12：势钟会四条进了出厂价值表（同 test_script_growth 的清单）
    # ⇒ 274 → 278；星甘宁【锦帆】【射却】⇒ 278 → **280**。
    # script-batch-2 票 06：补 20 条漏登记的武将技（288 → **308**，与武将牌上已实现技能收齐）。
    # 2026-12-12（用户「所有新技能加入 PvE」）：孙策 5 / 界孙策 5 / 势鲁肃 2 / 王元姬 4 /
    # 赵统赵广 2 / 张翼 1 / 麹义 2 一并入池 ⇒ 308 → **329**（= 武将牌上已实现技能的全体）。
    # 2026-12-13（用户「所有新技能加入 PvE」第二批）：蔡文姬 2 / 邓艾 3 / 鲁芝 2 / 曹植移动版 2 /
    # 界曹植移动版 3 / 界典韦 1 / 界庞德 2 / 界颜良文丑 1 / 诸葛恪移动版 2 / 界曹丕 3 /
    # 界董卓 4 / 魔曹植 3 ⇒ 329 → **357**（仍 = 武将牌上已实现技能的全体）。
    # sp3-caiwenji 票 01：SP蔡文姬【陈情】【默识】入池 ⇒ 357 → **359**。
    # 2026-12-16（用户「过，把新技能都加入 PvE」第四批）：界蔡文姬 2 / 界邓艾 3 /
    # 界姜维 3 / 界左慈 2 / 魔·关羽 4 ⇒ 359 → **373**（仍 = 武将牌上已实现技能的全体）。
    assert len(body["rows"]) == 373
    assert {row["id"] for row in body["rows"]} == set(base.skills), (
        "行 id 集合 = 价值表 skills 段（与 load_skill_values() 对账）"
    )
    for row in body["rows"]:
        assert row["name"] and row["owner"] and row["desc"], f"行缺少服务端拼装字段：{row}"
        assert "本仓" not in row["desc"], "desc 必须是服务端裁过的（不含「本仓」注记）"
        assert row["kingdom"] in {kingdom.value for kingdom in Kingdom}
        assert row["enabled"] is True and row["rarity"] == "common"
        assert row["price"] == skill_price(table, row["id"]), (
            f"{row['id']} 的价必须由服务端的 skill_price 现算：{row}"
        )

    assert len(body["relics"]) == 7
    assert {row["id"] for row in body["relics"]} == set(base.relics)
    for row in body["relics"]:
        assert row["name"] and row["desc"] and "本仓" not in row["desc"]
        assert row["enabled"] is True
        assert row["price"] == RELIC_PRICE

    assert body["prices"] == {"common": 3, "rare": 6, "epic": 15, "legendary": 30}
    assert body["weights"] == {"common": 60, "rare": 25, "epic": 12, "legendary": 3}
    assert not _presets_path(runs_dir).exists(), "GET 不许写盘"


def test_switching_value_slots_reads_that_slots_merged_table(
    registry, runs_dir: Path
) -> None:
    """`?slot=k` 读第 k 槽的合并表；缺省 = active；别的槽仍是默认表。"""
    base = load_skill_values()
    ids = sorted(base.skills)
    save_skill_value_preset(
        slot=3,
        preset=SkillValuePreset(
            skills={
                ids[0]: SkillValueOverride(enabled=False),
                ids[1]: SkillValueOverride(rarity=Rarity.LEGENDARY),
            }
        ),
        path=_presets_path(runs_dir),
        base=base,
        active=3,
    )

    status, body = call(registry, "GET", "/api/script-values?slot=3")

    assert status == 200
    assert body["active"] == 3
    assert body["slots"][3] == {"index": 3, "differences": 2, "active": True}
    rows = {row["id"]: row for row in body["rows"]}
    assert rows[ids[0]]["enabled"] is False
    assert rows[ids[1]]["rarity"] == "legendary"
    assert rows[ids[1]]["price"] == 30, "价由稀有度现算（传说 30）"

    default = call(registry, "GET", "/api/script-values")[1]
    assert default["active"] == 3, "缺省 slot = active"
    assert {row["id"]: row for row in default["rows"]}[ids[0]]["enabled"] is False

    other = call(registry, "GET", "/api/script-values?slot=0")[1]
    assert {row["id"]: row for row in other["rows"]}[ids[0]]["enabled"] is True, (
        "第 0 槽没有差异 ⇒ 合并结果 = 默认表"
    )


def test_an_out_of_range_or_non_integer_slot_is_a_400(registry) -> None:
    for query in ("?slot=-1", "?slot=5", "?slot=abc", "?slot=1.0"):
        status, body = call(registry, "GET", f"/api/script-values{query}")
        assert status == 400, f"{query} 应回 400：{body}"


def test_posting_a_preset_saves_only_the_differences_and_moves_active(
    registry, runs_dir: Path
) -> None:
    """POST：全量生效表进 → 只落差异 + active = 槽；回包与 GET 同形；新一轮按它冻结。"""
    before = call(registry, "GET", "/api/script-values")[1]
    base = load_skill_values()
    ids = sorted(base.skills)
    relic_id = sorted(base.relics)[0]
    table = _value_table_body(before)
    table["skills"][ids[0]] = {"enabled": False, "rarity": "common"}
    table["skills"][ids[1]]["rarity"] = "legendary"
    table["relics"][relic_id] = False

    status, body = call(
        registry, "POST", "/api/script-values/preset", {"slot": 2, "table": table}
    )

    assert status == 200, body
    assert set(body) == set(before), "回包与 GET 同形"
    assert body["active"] == 2
    assert body["slots"][2] == {"index": 2, "differences": 3, "active": True}
    rows = {row["id"]: row for row in body["rows"]}
    assert rows[ids[0]]["enabled"] is False
    assert rows[ids[1]]["rarity"] == "legendary"
    assert {row["id"]: row for row in body["relics"]}[relic_id]["enabled"] is False

    raw = json.loads(_presets_path(runs_dir).read_text(encoding="utf-8"))
    assert raw["active"] == 2
    assert raw["slots"][2]["skills"] == {
        ids[0]: {"enabled": False},
        ids[1]: {"rarity": "legendary"},
    }, "文件里只许出现差异（没有与默认表相同的条目）"
    assert raw["slots"][2]["relics"] == {relic_id: False}

    effective = registry.script.value_table()
    assert effective.skills[ids[0]].enabled is False
    assert effective.skills[ids[1]].rarity is Rarity.LEGENDARY
    assert effective.relics[relic_id] is False

    created = _from_create(registry)
    saved = json.loads(save_path(runs_dir).read_text(encoding="utf-8"))
    assert saved["value_table"]["skills"][ids[1]]["rarity"] == "legendary", (
        "新开一轮的 value_table() 跟着 active 槽走"
    )
    assert created["run_id"]


def test_a_frozen_value_table_refuses_posts_without_touching_the_file(
    registry, runs_dir: Path
) -> None:
    """存档存在 ⇒ POST 409 + `value_table_locked`；GET 照旧可读；删档后 POST 恢复。"""
    created = _from_create(registry)
    status, before = call(registry, "GET", "/api/script-values")
    assert status == 200 and before["locked"] is True
    assert not _presets_path(runs_dir).exists()

    table = _value_table_body(before)
    first = sorted(table["skills"])[0]
    table["skills"][first]["enabled"] = False

    status, conflict = call(
        registry, "POST", "/api/script-values/preset", {"slot": 1, "table": table}
    )

    assert status == 409, conflict
    assert conflict["value_table_locked"] is True
    assert not _presets_path(runs_dir).exists(), "锁表时一个字节都不许写"

    assert call(
        registry, "DELETE", f"/api/script-save?expected_revision={created['revision']}"
    )[0] == 200
    assert call(registry, "GET", "/api/script-values")[1]["locked"] is False

    status, saved = call(
        registry, "POST", "/api/script-values/preset", {"slot": 1, "table": table}
    )
    assert status == 200, saved
    assert saved["active"] == 1
    assert _presets_path(runs_dir).exists()


def test_unknown_ids_and_illegal_rarities_are_400_and_nothing_is_written(
    registry, runs_dir: Path
) -> None:
    """载荷校验（未知 id / 非法稀有度 / 越界槽）一律 400，且不落盘。"""
    good = _value_table_body(call(registry, "GET", "/api/script-values")[1])
    presets = _presets_path(runs_dir)

    unknown_skill = json.loads(json.dumps(good))
    unknown_skill["skills"]["hero.nobody.no_such_skill"] = {
        "enabled": False,
        "rarity": "common",
    }
    status, body = call(
        registry, "POST", "/api/script-values/preset", {"slot": 0, "table": unknown_skill}
    )
    assert status == 400 and "hero.nobody.no_such_skill" in body["error"]

    unknown_relic = json.loads(json.dumps(good))
    unknown_relic["relics"]["relic.no_such_relic"] = True
    status, _ = call(
        registry, "POST", "/api/script-values/preset", {"slot": 0, "table": unknown_relic}
    )
    assert status == 400

    bad_rarity = json.loads(json.dumps(good))
    first = next(iter(bad_rarity["skills"]))
    bad_rarity["skills"][first]["rarity"] = "mythic"
    status, _ = call(
        registry, "POST", "/api/script-values/preset", {"slot": 0, "table": bad_rarity}
    )
    assert status == 400

    status, _ = call(
        registry, "POST", "/api/script-values/preset", {"slot": 7, "table": good}
    )
    assert status == 400

    assert not presets.exists(), "被拒的保存不得留下文件"


# ---------------------------------------------------------------------------
# M8 票 34：载荷 ``run.tags`` 与进节点的 ``tag_events``（ADR-037）
#
# 与 ``run.relics`` 同姿态的**只读投影**：只下发"当前真的持有、且有规则"的标签，未获得的标签
# 一条都不漏；顺序 = 库里的规则顺序。``tag_events`` 是"刚才触发了什么"的一次性回执，前端只印
# 服务端给的 ``applied``（票 35 的标签栏与提示行读这两个键）。
# ---------------------------------------------------------------------------


def test_the_board_carries_the_held_tags_and_the_entry_receipts(registry) -> None:
    """进商店那一拍：``run.tags`` 只列留下的标签，``tag_events`` 给两条触发回执。"""
    created = _from_create(registry, script_id="tags")
    fresh = call(registry, "GET", f"/api/script-runs/{created['run_id']}")[1]
    assert fresh["run"]["tags"] == [], "新局没有标签"
    assert fresh["tag_events"] == [], "还没进过任何节点：没有回执"

    entry = entered(registry, created["run_id"], "entry", created["revision"])[1]
    done = settled(registry, entry["run_id"], entry["revision"], option=0)[1]
    board = entered(
        registry, entry["run_id"], "shop", done["board"]["revision"]
    )[1]

    # 规则顺序 = 宝券在前、收据在后；宝券被消耗（所以不在标签栏里），收据留着。
    assert board["run"]["tags"] == [
        {"id": "tag.receipt", "name": "收据", "text": "进入商店 +2 铜钱"}
    ], "只列当前持有的标签（未获得 / 已消耗的不出现）"
    assert board["run"]["coins"] == 2

    events = board["tag_events"]
    assert [row["tag"] for row in events] == ["flag.baoquan", "flag.receipt"]
    assert all(set(row) == {"tag", "name", "text", "applied"} for row in events), (
        f"回执的形状固定四个键：{events}"
    )
    assert events[0]["name"] == "宝券"
    assert events[0]["text"] == "进入商店时消耗：随机获得一件商品"
    # ADR-044（Q7）：回执里的名字由接入层的取名口给（`effect_text.name_of`），不再印 id——
    # 引擎只负责"这一拍兑现了什么"，靠 `enter_node(name_of=…)` 把名字注入。
    assert events[0]["applied"] == [
        "获得遗物 神行符",
        "消耗标签 宝券",
    ], "applied 是服务端算的摘要（含实际抽到的那件遗物与消耗，名字不印 id）"
    assert board["run"]["relics"] == ["relic.distance"], "存档里仍然是稳定 id"
    assert events[1]["applied"] == ["铜钱 +2"], "不消耗的标签只报它兑现了什么"

    # 整备面 / 摘要读的是同一份载荷的 ``run`` 块（前端不另算一份标签栏）。
    assert board["save"]["summary"]["script_id"] == "tags"


def test_a_board_without_any_fired_tag_reports_an_empty_receipt(registry) -> None:
    """没开火的进入（新局 / 没有标签的房间）⇒ ``tag_events`` 是空表，不是缺键。"""
    board = _board_of(registry, script_id="probe")

    assert board["tag_events"] == []
    assert board["run"]["tags"] == []
